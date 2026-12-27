"""cadence-jan27: no January CCPP round and no January drench round.

The owner's research register of 18 December 2026
(docs/clinical-decisions-2026-12.md) decided both January herd rounds away:

* CAL-CCPP and Q5. No CCPP vaccine is licensed or sold in India, so the
  1 January CCPP round was a duty nobody could do, and it listed every
  animal, newborns included. The round is removed. Its key ``ccpp_round``
  stays in ``CADENCE_HERD_ROUND_KEYS`` (``RETIRED_HERD_ROUND_KEYS``), so
  retention keeps the rows a farm holds as the record of the rounds that
  ran. A May CCPP round comes only on a farm that enables CCPP
  (herd-vaccines-02-conditional).
* Q8 and CAL-DEWORMING. No calendar drenching: the 1 January whole-herd
  deworming round is removed. health-08-worm-checks made the June round a
  worm check, with the August, October and February pre-kidding checks
  (tests/test_health_08_worm_checks.py).
* Q7. With no CCPP round, a purchase batch in quarantine over January is
  never asked for CCPP at its release: no open round asks it and the
  release issues no catch-up (hfu-02 has no CCPP source round).

Business dates are pinned through ``FarmCalendar``: ``today`` in every
loaded app module, so the purchase, the protocol records, the release and
the cadence sweep agree on the farm's day.
"""

from __future__ import annotations

import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app import utils as app_utils
from app.models import TaskStatus
from app.services.cadence import (
    _CALENDAR_ROUNDS,
    CADENCE_HERD_ROUND_KEYS,
    RETIRED_HERD_ROUND_KEYS,
    calendar_round_day,
)
from app.services.screening.s3 import ScreeningStorage

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    herd_health_rounds,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
)
from .test_health_01_independent import freeze_retention_clock, run_retention, seed_task
from .test_hfu_02_release_rounds import batch_animals, catch_up_rounds, required_components
from .test_hfu_13_release_catch_up import FarmCalendar, release_batch
from .type_helpers import json_int

_REAL_TODAY = app_utils.today
NEW_YEAR = date(2027, 1, 1)
# The scenario of Q7: a batch bought on 20 December, its quarantine running
# over 1 January, released on its day 45 (2 February).
BOUGHT = date(2026, 12, 20)
RELEASED = BOUGHT + timedelta(days=44)
DIAGNOSTIC = Path(__file__).resolve().parents[1] / "scripts" / "diagnose_suppressed_herd_rounds.sql"


@pytest.fixture(name="calendar")
def farm_calendar(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
    """Pin ``today`` in every loaded app module (``client`` builds the app)."""
    del client
    pinned = FarmCalendar(NEW_YEAR)
    for name, module in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if getattr(module, "today", None) is _REAL_TODAY:
            monkeypatch.setattr(module, "today", pinned.today)
    return pinned


async def herd_round_components(farm_id: int) -> dict[int, list[str]]:
    """Every herd-level health round on the farm and the vaccines it asks."""
    return {
        task.id: await required_components(task.id) for task in await herd_health_rounds(farm_id)
    }


def test_the_calendar_has_no_january_round_and_keeps_the_ccpp_key() -> None:
    """CAL-CCPP: the month-1 CCPP entry is gone and 'ccpp_round' is kept,
    explicitly, as a series retention protects. CAL-DEWORMING: the worm
    checks run in June, August and October, the pre-kidding check in
    February (health-08-worm-checks re-baseline: June only before it)."""
    months: dict[str, set[int]] = {}
    for month, _category, title_key, _title in _CALENDAR_ROUNDS:
        months.setdefault(title_key, set()).add(month)
    assert all(1 not in series for series in months.values()), months
    assert "ccpp_round" not in months
    assert months["deworming_round"] == {6, 8, 10}
    assert months["prekidding_worm_check"] == {2}
    assert frozenset({"ccpp_round"}) == RETIRED_HERD_ROUND_KEYS
    assert RETIRED_HERD_ROUND_KEYS <= CADENCE_HERD_ROUND_KEYS
    assert not RETIRED_HERD_ROUND_KEYS & set(months)


async def test_1_january_puts_no_ccpp_and_no_drench_round_on_the_board(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Q5 and Q8 on their first affected day. An adult doe and a kid born on
    28 December: the old 1 January CCPP and deworming rounds listed both,
    the four-day-old kid included. Now no round asks anyone for CCPP or a
    drench, however often the sweep runs that day."""
    calendar.day = NEW_YEAR
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "J27-DOE", date_of_birth="2024-02-10")
    kid = json_int(
        (await make_animal(client, headers, "J27-KID", date_of_birth="2026-12-28"))["id"]
    )
    # Stock since July 2026: no round of an earlier month is backfilled.
    await age_farm_creation(farm_id, date(2026, 7, 1))
    await age_animal_introduction(farm_id, date(2026, 7, 1))

    await run_ensure(farm_id)
    await run_ensure(farm_id)

    assert await herd_rounds(farm_id, "ccpp_round") == []
    assert await herd_rounds(farm_id, "deworming_round") == []
    asked = await herd_round_components(farm_id)
    assert asked, "the sweep issued no round at all"
    for task_id, components in asked.items():
        assert not {"CCPP", "Deworming"} & set(components), (task_id, components)
        assert kid not in await round_target_ids(task_id), task_id


async def test_no_later_sweep_backfills_a_january_round(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """A month the sweep missed is issued late, due at the month's end, while
    it is still the series' current cycle. January has no series now, so a
    herd standing since 2025 gets no overdue January CCPP or drench round in
    September; every vaccination series is backfilled as before.
    health-08-worm-checks re-baseline: a worm check is issued in its own month
    only, so the June check is not issued late either.
    herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox rounds are the
    15 December series rounds, so their latest occurrence on 14 September
    2026 is 15 December 2025, issued late (due 31 December 2025); there is
    no November Goat Pox round and no anniversary PPR round."""
    calendar.day = date(2026, 9, 14)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "J27-LATE")
    await age_farm_creation(farm_id, date(2025, 1, 1))
    await age_animal_introduction(farm_id, date(2025, 1, 1))

    await run_ensure(farm_id)

    issued = sorted(
        (task.title_key or "", str(task.title_args.get("month")), task.due_date)
        for task in await herd_health_rounds(farm_id)
    )
    assert issued == [
        ("et_hs_premonsoon_round", "May", date(2026, 5, 31)),
        ("fmd_vaccination_round", "March", date(2026, 3, 31)),
        ("fmd_vaccination_round", "September", date(2026, 9, 14)),
        ("goat_pox_round", "December", date(2025, 12, 31)),
        ("ppr_vaccination_round", "December", date(2025, 12, 31)),
    ]


async def test_the_june_deworming_round_still_comes_and_january_is_never_backfilled(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The June round is untouched (health-08-worm-checks turns it into a
    worm check), and the sweep that issues it does not backfill the January
    round it no longer has."""
    calendar.day = date(2027, 6, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "J27-JUNE")
    await age_farm_creation(farm_id, date(2026, 7, 1))
    await age_animal_introduction(farm_id, date(2026, 7, 1))

    await run_ensure(farm_id)

    (june,) = await herd_rounds(farm_id, "deworming_round")
    assert (june.title_args["month"], june.title_args["year"], june.due_date) == (
        "June",
        2027,
        date(2027, 6, 1),
    )
    assert await required_components(june.id) == ["Deworming"]
    assert await herd_rounds(farm_id, "ccpp_round") == []


async def test_retention_keeps_a_ccpp_round_as_history(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The register keeps the key for history: a herd-level CCPP round that
    ran before the removal outlives the 400-day terminal purge like every
    herd round series (its targets, coverage and exclusions cascade with
    it), and goes at the 1,200-day cadence horizon. A key-less herd duty of
    the same age is purged at 400 days, as before."""
    headers = await owner_with_farm(client, email="j27-retention@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    now = datetime(2029, 6, 15, 12, 0)
    kept_at = now - timedelta(days=401)
    expired_at = now - timedelta(days=1201)
    args = {"month": "January", "year": 2026, "due_date": "2026-01-01"}
    kept = await seed_task(
        farm_id,
        category="VACCINE",
        title="CCPP round (2026)",
        due_date=kept_at.date(),
        status=TaskStatus.DONE.value,
        title_key="ccpp_round",
        title_args=args,
        finished_at=kept_at,
    )
    expired = await seed_task(
        farm_id,
        category="VACCINE",
        title="CCPP round (2025)",
        due_date=expired_at.date(),
        status=TaskStatus.SKIPPED.value,
        title_key="ccpp_round",
        title_args=args,
        finished_at=expired_at,
    )
    unkeyed = await seed_task(
        farm_id,
        category="VACCINE",
        title="CCPP camp (2026)",
        due_date=kept_at.date(),
        status=TaskStatus.DONE.value,
        finished_at=kept_at,
    )
    freeze_retention_clock(monkeypatch, now)
    # Retention runs here never contact object storage.
    monkeypatch.setattr(ScreeningStorage, "delete_permanently", lambda _storage, _keys: None)

    await run_retention()

    left = {task.id for task in await farm_tasks(farm_id)}
    assert kept in left
    assert expired not in left
    assert unkeyed not in left


async def test_q7_a_batch_quarantined_over_january_is_never_asked_for_ccpp(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Q7: released batches get no CCPP by default, because no CCPP round
    runs. A herd stocked on 1 December, a batch bought on 20 December and
    the sweep on its usual days through the quarantine: no CCPP round on
    1 January, and on day 45 the release lists the batch in no round that
    asks for CCPP and issues no catch-up for it."""
    calendar.day = BOUGHT
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "J27-HERD-1")
    await make_animal(client, headers, "J27-HERD-2")
    await age_farm_creation(farm_id, date(2026, 12, 1))
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    batch_id = await purchase_batch(client, headers, BOUGHT)
    arrivals = await batch_animals(batch_id)
    assert len(arrivals) == 3

    for day in (BOUGHT, NEW_YEAR, date(2027, 1, 15), date(2027, 2, 1)):
        calendar.day = day
        await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "ccpp_round") == []

    await release_batch(client, headers, calendar, farm_id, batch_id, RELEASED)
    await run_ensure(farm_id)

    assert await catch_up_rounds(farm_id) == []
    joined = 0
    for task_id, components in (await herd_round_components(farm_id)).items():
        assert "CCPP" not in components, (task_id, components)
        joined += bool(set(arrivals) & set(await round_target_ids(task_id)))
    # The release did join the herd's open rounds (the PPR round at least).
    assert joined >= 1


def test_the_suppressed_round_diagnostic_lists_the_cadence_calendar() -> None:
    """backend/scripts/diagnose_suppressed_herd_rounds.sql says its rules
    mirror cadence.py: its series are the calendar's own (month, category,
    title key), so it never predicts a January CCPP or drench round the
    sweep will not create. herd-vaccines-01-cadence re-baseline: each series
    also states its day (calendar_round_day: the 15th for the December
    rounds)."""
    sql = DIAGNOSTIC.read_text(encoding="utf-8")
    block = re.search(
        r"series \(round_month, round_day, category, title_key\) AS \(\s*VALUES(.*?)\n\)",
        sql,
        re.S,
    )
    assert block is not None, "the diagnostic's series list moved"
    stated = {
        (int(month), int(day), category, title_key)
        for month, day, category, title_key in re.findall(
            r"\((\d+), (\d+), '([A-Z_]+)', '([a-z_]+)'\)", block.group(1)
        )
    }
    calendar = {
        (month, calendar_round_day(title_key, month), category.value, title_key)
        for month, category, title_key, _t in _CALENDAR_ROUNDS
    }
    assert stated == calendar


def test_the_retention_page_states_the_calendar_without_january() -> None:
    """docs/data-retention.md lists the calendar series the sweep reads and
    counts the rounds they add a year; both follow _CALENDAR_ROUNDS, with no
    January round, and ccpp_round is named as a series kept for history."""
    page = (DIAGNOSTIC.parents[2] / "docs" / "data-retention.md").read_text(encoding="utf-8")
    row = next(line for line in page.splitlines() if line.startswith("| Calendar rounds:"))
    assert "Jan" not in row and "CCPP" not in row, row
    flat = " ".join(page.split())
    rounds = len(_CALENDAR_ROUNDS)
    # herd-vaccines-01-cadence re-baseline: no anniversary PPR round, and a
    # farm's first rounds come only before its first 15 December rounds.
    assert (
        f"These rounds add {rounds} duties per farm per year: {rounds} calendar rounds. "
        "A farm's first PPR and Goat Pox rounds come only before its first 15 December "
        "rounds." in flat
    )
    assert "`ccpp_round` (the January CCPP round, which the cadence no longer issues" in flat
