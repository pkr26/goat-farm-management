"""hfu-14 independent verification: the repair of herd rounds opened before the fixes.

backend/scripts/repair_round_quarantine_targets.py now (D1) tells the owner to
keep CCPP/HS arrivals listed, (D2) credits doses given since a round fell due
by credit_open_rounds' rule, and (D3) rewrites stale "— all animals" titles,
plus the P2 riders. These cases aim at what the implementer's file does not
pin:

* D1 end to end through main() (a real run in a worker thread, so asyncio.run
  and the engine are the script's own): every manual round gets its own
  advice, and the advice holds after a real release: arrivals left listed on
  a CCPP round are still asked, and an FMD arrival excluded by hand is asked
  its booster by the young-stock booster round;
* D2 on pinned business dates: the spec's FMD scenario on 2026-12-10, an
  ET + HS May round and a CCPP January round still open at go-live,
  future-dated and hand-excluded doses, a lone HS dose whose booster has come,
  and two doses the new credit must not count (a dose from before the due
  date whose own repeat has since come, and an under-age PPR dose of a kid the
  kids' course can no longer take);
* D3: the current title of every keyed programme, untouched CCPP/Goat
  Pox/deworming titles, closed rounds keep theirs, the title length bound,
  the SMS digest of an unkeyed round, and the cadence never duplicating a
  retitled legacy round;
* riders: the ET + HS manual recount, --verbose with --apply, a real failure
  after a committed round, a database error while listing, and a second
  --apply over every new pass.
"""

import asyncio
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import InterfaceError, OperationalError

from app.db import get_sessionmaker
from app.models import Animal, FarmMembership, Task, TaskCategory
from app.services.cadence import (
    _CALENDAR_ROUNDS,
    _herd_round_occurrence_exists,
)
from app.services.health import programme_components_for_task, template_names_for_task
from app.services.health_rounds import earliest_reaching_dose_day, reach_threshold
from app.services.notifications.service import _digest_text_for_recipient
from app.services.young_stock import (
    KIDS_ROUND_GIVE_FROM_DAY,
    KIDS_ROUND_GIVE_FROM_MONTHS,
    VALID_DOSE_EARLY_DAYS,
    VALID_DOSE_EARLY_DAYS_LIVE,
)
from app.utils import add_months, today

from .conftest import owner_with_farm
from .test_cadence import (
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    make_animal,
    round_target_ids,
    run_ensure,
    work_quarantine_protocol,
)
from .test_hfu_05_independent import (
    _MONTHS,
    ET,
    HS,
    _coverage,
    _dose,
    _evidence,
    _exclude_by_hand,
    _exclusions,
    _freeze,
    _head_round,
    _line,
    _load,
    _owner_id,
    _purchase,
    _run,
    _set_status,
    _task,
)
from .test_notifications import _farm, _membership_id, _recipient
from .test_repair_prefix_herd_rounds import _head_round as _legacy_round
from .test_young_stock_course import BOOSTER, FIRST_DOSE, make_kid, seed_dose, young_stock_rounds
from .type_helpers import Headers, json_int

TITLE = " title_updated=True"
KEEP_LISTED = (
    "Do not exclude the arrivals from a round whose not_settled_by_protocol lists CCPP or "
    "HS (the CCPP and ET + HS rounds): an exclusion is permanent, because the release never "
    "re-adds an excluded animal and no catch-up round follows for a round that listed it. "
    "Leave them listed and dose them through the round after release."
)
BOOSTER_ONLY = (
    "From a round that asks them only for FMD or ET, excluding the arrivals is "
    "safe: their protocol gives the priming dose and the young-stock booster rounds ask for "
    "the booster after release."
)
LONG_QUALIFIER = "— listed animals only (young kids get it in the kids' rounds)"
SHORT_QUALIFIER = "— listed animals only"
ALL_ANIMALS = "— all animals"


async def _adult(client: httpx.AsyncClient, headers: Headers, tag: str) -> int:
    return json_int((await make_animal(client, headers, tag))["id"])


async def _main(script: dict[str, Any], argv: list[str]) -> int:
    """Run the script's real main() (its own asyncio.run and engine) in a thread."""
    result = await asyncio.to_thread(script["main"], argv)
    assert isinstance(result, int)
    return result


async def _remaining(client: httpx.AsyncClient, headers: Headers, task_id: int) -> int:
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    return json_int(progress.json()["remaining_units"])


def _current_title(title_key: str, **args: object) -> str:
    """The fixed cadence's title for a calendar round key."""
    (template,) = {
        template for _month, _category, key, template in _CALENDAR_ROUNDS if key == title_key
    }
    return template.format(**args)


async def _tags(animal_ids: list[int]) -> list[str]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(select(Animal.tag_number).where(Animal.id.in_(animal_ids)))
        return sorted(str(tag) for tag in rows.scalars())


def _squash(text: str) -> str:
    return " ".join(text.split())


# ---------------------------------------------------------------------------
# D1: the owner's advice, end to end.
# ---------------------------------------------------------------------------
async def test_main_gives_each_manual_round_its_own_advice_end_to_end(
    client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """Three HEAD rounds list a doe and a batch two days into quarantine: an
    ET + HS round and an FMD round fell due yesterday, a CCPP round falls
    due in five days. main() (dry-run, then --apply) must tell the owner to
    keep the arrivals listed on the two rounds that ask for CCPP or HS, say
    excluding is safe only for the FMD one (health-07: live Goat Pox, which
    this used, has no booster, so the protocol settles a Goat Pox round and
    the repair excludes its arrivals itself), and never exclude anyone."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-D1-DOE")
    _batch, arrivals = await _purchase(client, headers, today() - timedelta(days=2), count=2)
    et_hs = await _head_round(farm_id, "ET+HS", [doe, *arrivals], due=today() - timedelta(days=1))
    pox = await _head_round(farm_id, "FMD", [doe, *arrivals], due=today() - timedelta(days=1))
    ccpp = await _head_round(farm_id, "CCPP", [doe, *arrivals], due=today() + timedelta(days=5))
    before = await _evidence()
    old_title = (await _task(et_hs)).title

    assert await _main(script, ["--farm-id", str(farm_id)]) == 0

    out, err = capsys.readouterr()
    err = _squash(err)
    assert "manual=3" in out, out
    assert "3 round(s) need a manual decision" in err, err
    assert f"2 of them ask for CCPP or HS. {KEEP_LISTED}" in err, err
    assert f"1 of them ask only for FMD or ET. {BOOSTER_ONLY}" in err, err
    assert "Exclude them by hand" not in err
    assert "Dry-run only: nothing was written" in err
    assert await _evidence() == before
    assert (await _task(et_hs)).title == old_title

    assert await _main(script, ["--farm-id", str(farm_id), "--apply"]) == 0

    out, err = capsys.readouterr()
    assert "Herd round repair applied:" in out, out
    assert KEEP_LISTED in _squash(err)
    for task_id in (et_hs, pox, ccpp):
        assert await _exclusions(task_id) == {}, task_id
        assert (await _task(task_id)).status == "PENDING"
    # Only the open ET + HS round said "— all animals".
    assert "listed animals only" in (await _task(et_hs)).title
    assert await _evidence() == before


async def test_verbose_on_the_command_line_names_the_arrivals_and_writes_nothing(
    client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """R5 through the real main(): the owner consents from the dry-run, so
    --verbose prints the tags of the arrivals a CCPP round leaves listed."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-VCLI-DOE")
    _batch, arrivals = await _purchase(client, headers, today() - timedelta(days=2), count=2)
    task_id = await _head_round(farm_id, "CCPP", [doe, *arrivals], due=today() - timedelta(days=1))
    before = await _evidence()

    assert await _main(script, ["--farm-id", str(farm_id), "--verbose"]) == 0

    out = capsys.readouterr().out.splitlines()
    line = _line(
        farm_id,
        task_id,
        quarantine="manual",
        quarantine_targets=2,
        suffix=' not_settled_by_protocol="CCPP"',
    )
    assert line in out, out
    details = out[out.index(line) + 1 :]
    assert f"  quarantine_left_listed: {', '.join(await _tags(arrivals))}" in details
    assert "  quarantine_excluded: none" in details
    assert await _evidence() == before


async def test_arrivals_left_listed_on_a_ccpp_round_are_still_asked_after_release(
    client: httpx.AsyncClient,
) -> None:
    """KEEP_LISTED holds: the arrivals the owner leaves on a pre-fix CCPP round
    are still its targets after their real release (the protocol never gives
    CCPP), and a repair re-run after the release leaves them asked."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-KEEP-DOE")
    batch_id, arrivals = await _purchase(client, headers, today() - timedelta(days=50), count=2)
    ccpp = await _head_round(farm_id, "CCPP", [doe, *arrivals], due=today() - timedelta(days=48))

    totals, lines = await _run(script, [farm_id], apply=True)
    assert lines == [
        _line(
            farm_id,
            ccpp,
            quarantine="manual",
            quarantine_targets=2,
            suffix=' not_settled_by_protocol="CCPP"',
        )
    ]
    assert totals.rounds_manual_keep_listed == 1

    await work_quarantine_protocol(client, headers, farm_id, batch_id)

    async with get_sessionmaker()() as db:
        buckets = set(
            (
                await db.execute(select(Animal.current_bucket).where(Animal.id.in_(arrivals)))
            ).scalars()
        )
    assert buckets == {"FOUNDATION"}
    assert await _exclusions(ccpp) == {}
    assert set(arrivals) <= set(await round_target_ids(ccpp))
    assert await _remaining(client, headers, ccpp) == 3

    _totals, lines = await _run(script, [farm_id], apply=True)
    assert lines == []
    assert await _remaining(client, headers, ccpp) == 3


async def test_an_fmd_arrival_excluded_by_hand_gets_its_booster_in_quarantine(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BOOSTER_ONLY holds: the owner excludes a quarantine arrival from a
    pre-fix FMD round, and the batch's protocol gives it its FMD course.

    quarantine-v2 round A, repair 1 re-baseline (S1, S9): FMD dose 1 on day
    11 and the booster on day 39 complete the course in quarantine, so after
    the release no young-stock FMD booster round lists the arrival (v1 gave a
    lone day-40 dose, boosted by the booster round of its booster month;
    this test was
    test_an_fmd_arrival_excluded_by_hand_gets_its_booster_from_the_booster_round)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    doe = await _adult(client, headers, "H14-SAFE-DOE")
    arrival_day = today() - timedelta(days=50)
    batch_id, (arrival,) = await _purchase(client, headers, arrival_day, count=1)
    fmd = await _head_round(farm_id, "FMD", [doe, arrival], due=today() - timedelta(days=48))

    totals, _lines = await _run(script, [farm_id], apply=False)
    assert (totals.rounds_manual, totals.rounds_manual_keep_listed) == (1, 0)
    await _exclude_by_hand(farm_id, fmd, arrival, "In quarantine (hfu-14 advice)", owner_id)

    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    assert len(protocol["quarantine_fmd_vaccine"]) == len(protocol["quarantine_fmd_booster"]) == 1

    booster_day = arrival_day + timedelta(days=38)
    for month_ahead in (0, 1, 2):
        anchor = add_months(booster_day.replace(day=1), month_ahead)
        if anchor.month in KIDS_ROUND_GIVE_FROM_MONTHS:
            anchor = anchor.replace(day=KIDS_ROUND_GIVE_FROM_DAY)
        freeze_business_date(monkeypatch, anchor)
        await run_ensure(farm_id)
    for task in await young_stock_rounds(farm_id, BOOSTER):
        if task.title_args.get("components") == ["FMD"]:
            assert arrival not in await round_target_ids(task.id), task.title


# ---------------------------------------------------------------------------
# D2: doses given since the round fell due (pinned business dates).
# ---------------------------------------------------------------------------
async def test_the_spec_fmd_scenario_on_2026_12_10(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HEAD FMD round due 2026-09-01 is still open on 2026-12-10. A primed
    doe's repeat FMD was recorded off the round on 2026-09-03: credited. A doe
    whose last FMD was in March is not, and the round keeps asking her."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    primed = await _adult(client, headers, "H14-SPEC-PRIMED")
    owing = await _adult(client, headers, "H14-SPEC-OWING")
    for animal in (primed, owing):
        await _dose(farm_id, animal, "FMD", date(2026, 3, 5))
    repeat = await _dose(farm_id, primed, "FMD", date(2026, 9, 3))
    task_id = await _head_round(farm_id, "FMD", [primed, owing], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))
    before = await _evidence()

    dry, lines = await _run(script, [farm_id], apply=False)
    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert dry.coverage_credited == 1
    assert await _evidence() == before

    _applied, lines = await _run(script, [farm_id], apply=True)
    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(primed, "FMD", repeat)]
    assert (await _task(task_id)).status == "PENDING"
    assert await _remaining(client, headers, task_id) == 1


async def test_an_et_hs_may_round_open_at_go_live_is_credited_by_its_june_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ET + HS May 2026 round still open on 2026-12-10: a doe primed for both
    (2025 course) had both repeats on 2026-05-20, six months before today's
    window opens. Both halves are credited and the round closes."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    doe = await _adult(client, headers, "H14-ETHS-DOE")
    for template in (ET, HS):
        await _dose(farm_id, doe, template, date(2025, 5, 15))
    et_dose = await _dose(farm_id, doe, ET, date(2026, 5, 20))
    hs_dose = await _dose(farm_id, doe, HS, date(2026, 5, 20))
    task_id = await _head_round(farm_id, "ET+HS", [doe], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=2, completes=True)]
    assert await _coverage(task_id) == sorted([(doe, ET, et_dose), (doe, HS, hs_dose)])
    task = await _task(task_id)
    assert (task.status, task.completed_by_id) == ("DONE", owner_id)


async def test_a_ccpp_january_round_open_at_go_live_is_credited_by_a_february_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-CCPP-DOE")
    event = await _dose(farm_id, doe, "CCPP", date(2026, 2, 10))
    task_id = await _head_round(farm_id, "CCPP", [doe], due=date(2026, 1, 15))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert await _coverage(task_id) == [(doe, "CCPP", event)]


async def test_future_dated_and_hand_excluded_doses_are_never_credited(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PPR dose dated after the repair day is no evidence yet, and a doe the
    owner excluded by hand keeps her exclusion and gets no coverage row; the
    third doe's dose since the due date is credited."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    frozen = date(2026, 11, 20)
    future, excluded, dosed = [await _adult(client, headers, f"H14-FX-{i}") for i in range(3)]
    await _dose(farm_id, future, "PPR", frozen + timedelta(days=3))
    await _dose(farm_id, excluded, "PPR", frozen - timedelta(days=210))
    dosed_event = await _dose(farm_id, dosed, "PPR", frozen - timedelta(days=210))
    task_id = await _head_round(
        farm_id, "PPR", [future, excluded, dosed], due=frozen - timedelta(days=240)
    )
    await _exclude_by_hand(farm_id, task_id, excluded, "Vet: skip this doe", owner_id)
    _freeze(monkeypatch, script, frozen)

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(dosed, "PPR", dosed_event)]
    assert await _exclusions(task_id) == {excluded: ("Vet: skip this doe", owner_id)}
    assert (await _task(task_id)).status == "PENDING"


async def test_a_lone_hs_dose_whose_booster_has_come_keeps_the_round_asking(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HS has no young-stock booster round, so a first HS dose given after
    the ET + HS round fell due, whose booster date (dose + 25 days) passed
    last month, must not close the HS half: the round's HS dose is now that
    booster. The doe's primed ET repeat on the same visit is credited."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    frozen = date(2026, 12, 10)
    doe = await _adult(client, headers, "H14-HSLONE-DOE")
    await _dose(farm_id, doe, ET, date(2025, 11, 1))
    et_dose = await _dose(farm_id, doe, ET, frozen - timedelta(days=50))
    await _dose(farm_id, doe, HS, frozen - timedelta(days=50))
    task_id = await _head_round(farm_id, "ET+HS", [doe], due=frozen - timedelta(days=60))
    _freeze(monkeypatch, script, frozen)

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(doe, ET, et_dose)]
    assert await _remaining(client, headers, task_id) == 1


async def test_a_dose_from_before_the_due_date_whose_repeat_has_come_is_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HEAD FMD round due 2026-09-01 is still open on 2026-12-10. The doe's
    last FMD was her primed repeat on 2026-06-05, three months BEFORE the
    round fell due, so her 6-monthly repeat came on 2026-12-05: the round
    must keep asking her (the pre-fix script and today's window do; the
    spec's credit selects only doses dated on or after the due date).
    Crediting that June dose closes the round and leaves her with no FMD
    until the March 2027 round, nine months after her last dose."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-PREDUE-DOE")
    await _dose(farm_id, doe, "FMD", date(2025, 12, 1))
    await _dose(farm_id, doe, "FMD", date(2026, 6, 5))
    task_id = await _head_round(farm_id, "FMD", [doe], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert await _coverage(task_id) == [], "a dose whose repeat has come was credited"
    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert (await _task(task_id)).status == "PENDING"
    assert await _remaining(client, headers, task_id) == 1


async def test_an_under_age_ppr_dose_the_kids_course_can_no_longer_redo_is_not_credited(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2025-11-05 is listed by a HEAD PPR round due 2026-03-25 and
    had PPR off it on 2025-12-25, at 50 days old: no valid primary dose
    (since health-07 the course counts a live PPR dose from 7 days before its
    4-month first-dose age, 2026-02-26). On 2026-11-20 the kid is 12.5 months
    old, so the age gate keeps it on the round, today's window reaches the
    dose, and the kids' 4-month round can no longer take it (its first-dose
    date 2026-03-05 is older than the 240-day catch-up). The pre-fix script
    leaves the round asking the kid for a valid PPR dose now. Crediting the
    under-age dose closes the round and leaves the kid without a valid PPR
    dose until the next PPR round. (hfu-08 re-baseline, register Q1 and Q2:
    the kid was born 2026-02-05 and dosed 2026-03-27 before, when the
    catch-up was 120 days and today's window the 18-month half-interval;
    the window is the reach rule now, about two years and 28 days back for
    an adult dose, and a dose under 6 months is credited only until 7
    months of age.)"""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    frozen = date(2026, 11, 20)
    doe = await _adult(client, headers, "H14-UA-DOE")
    kid = json_int(
        (await make_kid(client, headers, "H14-UA-KID", sex="F", born=date(2025, 11, 5)))["id"]
    )
    doe_dose = await _dose(farm_id, doe, "PPR", date(2026, 4, 10))
    await _dose(farm_id, kid, "PPR", date(2025, 12, 25))
    task_id = await _head_round(farm_id, "PPR", [doe, kid], due=date(2026, 3, 25))

    # Precondition: no kids' round of this month asks the kid for PPR any
    # more (PPR is a 4-month dose since health-07).
    freeze_business_date(monkeypatch, frozen)
    await run_ensure(farm_id)
    for first_dose in await young_stock_rounds(farm_id, FIRST_DOSE):
        if "PPR" in (first_dose.title_args.get("components") or []):
            assert kid not in await round_target_ids(first_dose.id)
    _freeze(monkeypatch, script, frozen)

    _totals, lines = await _run(script, [farm_id], apply=True)

    coverage = await _coverage(task_id)
    assert (doe, "PPR", doe_dose) in coverage
    assert [row for row in coverage if row[0] == kid] == [], (
        "an under-age PPR dose closed the round for a kid no kids' round can take"
    )
    assert [line for line in lines if f" task={task_id} " in line] == [
        _line(farm_id, task_id, credited=1, suffix=TITLE)
    ]
    assert (await _task(task_id)).status == "PENDING"


# ---------------------------------------------------------------------------
# D3: titles.
# ---------------------------------------------------------------------------
async def test_each_keyed_programme_gets_its_current_title_or_keeps_its_own(
    client: httpx.AsyncClient,
) -> None:
    """Open HEAD rounds of every keyed programme. ET + HS and PPR said
    "— all animals" and get the fixed cadence's titles; CCPP and Goat Pox
    already carry their current titles and are not reported.
    health-08-worm-checks re-baseline: the deworming round is the worm check
    now, so HEAD's deworming title gets the worm check's too.
    herd-vaccines-01-cadence re-baseline: the cadence's May round asks ET
    only, so its template would name fewer programmes than an ET + HS round
    asks: the ET + HS round has its "— all animals" replaced instead (the
    same words its old template gave, and still ET and HS); a month-less PPR
    round, from the anniversary rule the cadence no longer has, gets the
    repair's frozen ANNIVERSARY_PPR_TITLE; and the Goat Pox round's current
    title is the 15 December template's (its month and year, and who it
    lists), so HEAD's Goat Pox round gets it too."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-KEYED-DOE")
    due = today() - timedelta(days=3)
    rounds = {
        programme: await _head_round(farm_id, programme, [doe], due=due)
        for programme in ("ET+HS", "PPR", "CCPP", "Goat Pox", "Deworming")
    }
    old = {programme: (await _task(task_id)).title for programme, task_id in rounds.items()}
    before = await _evidence()

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [
        _line(farm_id, rounds["ET+HS"], suffix=TITLE),
        _line(farm_id, rounds["PPR"], suffix=TITLE),
        _line(farm_id, rounds["Goat Pox"], suffix=TITLE),
        _line(farm_id, rounds["Deworming"], suffix=TITLE),
    ]
    assert totals.titles_updated == 4
    month = _MONTHS[due.month - 1]
    et_hs = await _task(rounds["ET+HS"])
    assert et_hs.title == (
        f"ET + HS pre-monsoon round ({due.year}) — listed animals only "
        "(kids too young for ET get it in the kids' rounds)"
    )
    ppr = await _task(rounds["PPR"])
    assert ppr.title == script["ANNIVERSARY_PPR_TITLE"].format(year=due.year)
    assert (await _task(rounds["CCPP"])).title == old["CCPP"]
    pox = await _task(rounds["Goat Pox"])
    assert pox.title == _current_title("goat_pox_round", month=month, year=due.year)
    worm_check = await _task(rounds["Deworming"])
    assert worm_check.title == _current_title("deworming_round", month=month, year=due.year)
    for programme, task_id in rounds.items():
        task = await _task(task_id)
        assert "all animals" not in task.title, programme
        assert template_names_for_task(task.title, task.category) == template_names_for_task(
            old[programme], task.category
        ), programme
        assert task.status == "PENDING"
    assert await _evidence() == before


async def test_the_farm_scope_bounds_the_new_credit_and_title_passes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--farm-id A credits and retitles farm A's round only: farm B's
    identical round keeps its title and gets no coverage."""
    script = _load()
    rounds: list[tuple[int, int, int]] = []
    for index in range(2):
        headers = await owner_with_farm(
            client, email=f"h14-scope-{index}@farm.in", farm_name=f"Scope Farm {index}"
        )
        farm_id = int(headers["X-Farm-Id"])
        doe = await _adult(client, headers, f"H14-SCOPE-{index}")
        event = await _dose(farm_id, doe, "PPR", date(2026, 4, 24))
        task_id = await _head_round(farm_id, "PPR", [doe], due=date(2026, 3, 25))
        rounds.append((farm_id, task_id, event))
    (farm_a, round_a, event_a), (_farm_b, round_b, _event_b) = rounds
    title_b = (await _task(round_b)).title
    _freeze(monkeypatch, script, date(2026, 11, 20))

    _totals, lines = await _run(script, [farm_a], apply=True)

    assert lines == [_line(farm_a, round_a, credited=1, completes=True)]
    assert len(await _coverage(round_a)) == 1
    assert (await _coverage(round_a))[0][2] == event_a
    assert await _coverage(round_b) == []
    task_b = await _task(round_b)
    assert (task_b.status, task_b.title) == ("PENDING", title_b)


async def test_a_round_the_repair_closes_keeps_its_title(
    client: httpx.AsyncClient,
) -> None:
    """A round the passes complete is history: its title is not rewritten."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-CLOSED-DOE")
    await _dose(farm_id, doe, "PPR", today() - timedelta(days=20))
    task_id = await _head_round(farm_id, "PPR", [doe], due=today() - timedelta(days=25))
    old_title = (await _task(task_id)).title

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert totals.titles_updated == 0
    task = await _task(task_id)
    assert (task.status, task.title) == ("DONE", old_title)


async def test_a_long_legacy_title_stays_within_the_column(
    client: httpx.AsyncClient,
) -> None:
    """Unkeyed FMD rounds near MAX_TASK_TITLE_LENGTH (200): the long qualifier
    when it fits exactly, the short one when only that fits, and the old title
    when neither does (never a write the column would refuse)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-LONG-DOE")
    year = today().year
    prefix = f"FMD vaccination round (September {year}) {ALL_ANIMALS}; note "

    def padded(length: int) -> str:
        return prefix + "z" * (length - len(prefix))

    grow_long = len(LONG_QUALIFIER) - len(ALL_ANIMALS)
    grow_short = len(SHORT_QUALIFIER) - len(ALL_ANIMALS)
    exact = padded(200 - grow_long)
    short = padded(200 - grow_long + 1)
    neither = padded(200 - grow_short + 1)
    due = today() - timedelta(days=3)
    exact_id = await _legacy_round(farm_id, exact, [doe], due=due)
    short_id = await _legacy_round(farm_id, short, [doe], due=due)
    neither_id = await _legacy_round(farm_id, neither, [doe], due=due)

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [
        _line(farm_id, exact_id, suffix=TITLE),
        _line(farm_id, short_id, suffix=TITLE),
    ]
    exact_title = (await _task(exact_id)).title
    assert exact_title == exact.replace(ALL_ANIMALS, LONG_QUALIFIER)
    assert len(exact_title) == 200
    short_title = (await _task(short_id)).title
    assert short_title == short.replace(ALL_ANIMALS, SHORT_QUALIFIER)
    assert (await _task(neither_id)).title == neither
    for task_id in (exact_id, short_id, neither_id):
        task = await _task(task_id)
        assert task.title_key is None
        assert str(year) in task.title
        assert template_names_for_task(task.title, "VACCINE") == ("FMD",)


async def test_an_unkeyed_round_reaches_the_sms_digest_with_its_new_words(
    client: httpx.AsyncClient,
) -> None:
    """A round from before title keys shows its stored title everywhere; the
    worker's SMS digest (title[:60]) must stop saying "all animals"."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-SMS-DOE")
    year = today().year
    title = f"PPR annual vaccination round ({year}) {ALL_ANIMALS}"
    task_id = await _legacy_round(farm_id, title, [doe], due=today() - timedelta(days=2))
    membership_id = await _membership_id(client, headers)
    async with get_sessionmaker()() as db:
        worker_id, role_id = (
            await db.execute(
                select(FarmMembership.user_id, FarmMembership.role_id).where(
                    FarmMembership.id == membership_id
                )
            )
        ).one()
        await db.execute(
            update(Task)
            .where(Task.id == task_id)
            .values(assigned_user_id=worker_id, assigned_role_id=role_id)
        )
        await db.commit()

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert (await _task(task_id)).title == title.replace(ALL_ANIMALS, LONG_QUALIFIER)
    async with get_sessionmaker()() as db:
        farm = await _farm(db, farm_id)
        recipient = await _recipient(db, farm_id, membership_id)
        body = await _digest_text_for_recipient(db, farm, recipient, today())
    assert body is not None
    assert "all animals" not in body
    assert f"PPR annual vaccination round ({year}) — listed animals only" in body


async def test_the_cadence_never_duplicates_a_retitled_legacy_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unkeyed September 2026 FMD round retitled on 2026-09-20 still stands
    for its occurrence: the cadence sweep that day declares no second FMD
    round for September."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    doe = await _adult(client, headers, "H14-CAD-DOE")
    title = (
        f"FMD vaccination round (September 2026) {ALL_ANIMALS}; "
        "close via a bucket/batch vaccine health event"
    )
    task_id = await _legacy_round(farm_id, title, [doe], due=date(2026, 9, 15))
    frozen = date(2026, 9, 20)
    _freeze(monkeypatch, script, frozen)

    _totals, lines = await _run(script, [farm_id], apply=True)
    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert LONG_QUALIFIER in (await _task(task_id)).title

    freeze_business_date(monkeypatch, frozen)
    await run_ensure(farm_id)
    fmd_rounds = [
        task
        for task in await farm_tasks(farm_id, "VACCINE")
        if task.animal_id is None
        and task.purchase_batch_id is None
        and template_names_for_task(task.title, task.category) == ("FMD",)
        and task.title_key not in (FIRST_DOSE, BOOSTER)
        and date(2026, 9, 1) <= task.due_date <= date(2026, 9, 30)
    ]
    assert [task.id for task in fmd_rounds] == [task_id]


# ---------------------------------------------------------------------------
# Riders.
# ---------------------------------------------------------------------------
async def test_an_et_hs_round_whose_only_arrival_is_a_gated_kid_is_not_manual(
    client: httpx.AsyncClient,
) -> None:
    """R4 on the ET + HS round: its only quarantine arrival is a one-month
    kid the age gate (ET's 4 months, estimated birth date) excludes, so
    nothing is left for the owner and the round is not reported manual."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-R4-DOE")
    _batch, (kid,) = await _purchase(
        client, headers, today() - timedelta(days=2), count=1, avg_age_months=1
    )
    task_id = await _head_round(farm_id, "ET+HS", [doe, kid], due=today() - timedelta(days=1))

    totals, lines = await _run(script, [farm_id], apply=False)

    assert lines == [_line(farm_id, task_id, age_gate=1, suffix=TITLE)]
    assert (totals.rounds_manual, totals.rounds_manual_keep_listed) == (0, 0)


async def test_verbose_with_apply_names_every_pass_and_records_it(
    client: httpx.AsyncClient,
) -> None:
    """R5 with --apply: a PPR round with a dead doe, a quarantine arrival (the
    protocol settles PPR), a dosed doe and an owing doe. The details name each
    pass's animals and the title change, and the changes are recorded."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    dead = await _adult(client, headers, "H14-V-DEAD")
    dosed = await _adult(client, headers, "H14-V-DOSED")
    owing = await _adult(client, headers, "H14-V-OWING")
    _batch, (arrival,) = await _purchase(client, headers, today() - timedelta(days=2), count=1)
    (arrival_tag,) = await _tags([arrival])
    await _set_status(dead, "DEAD")
    event = await _dose(farm_id, dosed, "PPR", today() - timedelta(days=20))
    task_id = await _head_round(
        farm_id, "PPR", [dead, dosed, owing, arrival], due=today() - timedelta(days=25)
    )
    old_title = (await _task(task_id)).title
    lines: list[str] = []

    await script["repair"](
        get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lines.append, verbose=True
    )

    assert lines[0] == _line(
        farm_id,
        task_id,
        credited=1,
        departed=1,
        quarantine="exclude",
        quarantine_targets=1,
        quarantine_excluded=1,
        suffix=TITLE,
    )
    new_title = (await _task(task_id)).title
    assert lines[1:] == [
        # health-fu-05 R9: each credit names its dose's date.
        f"  credited: H14-V-DOSED (PPR, {(today() - timedelta(days=20)).isoformat()})",
        "  departed_excluded: H14-V-DEAD",
        f"  quarantine_excluded: {arrival_tag}",
        "  age_gate_excluded: none",
        f'  title: "{old_title}" -> "{new_title}"',
    ]
    assert await _coverage(task_id) == [(dosed, "PPR", event)]
    assert set(await _exclusions(task_id)) == {dead, arrival}
    assert (await _exclusions(task_id))[arrival][1] == owner_id


async def test_a_real_failure_after_an_applied_round_keeps_it_and_a_rerun_continues(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R6 through the real main(): the first round is committed, the connection
    drops on the second. The owner reads that the applied round is kept, the
    exit code is 2, and a re-run applies the second round only."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-R6-DOE")
    owing = await _adult(client, headers, "H14-R6-OWING")
    event = await _dose(farm_id, doe, "PPR", today() - timedelta(days=20))
    first = await _head_round(farm_id, "PPR", [doe, owing], due=today() - timedelta(days=25))
    second = await _head_round(farm_id, "FMD", [owing], due=today() - timedelta(days=3))
    second_title = (await _task(second)).title
    original = script["main"].__globals__["_repair_round"]
    calls: list[int] = []

    async def drop_on_second(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 2:
            raise InterfaceError("SELECT 1", {}, Exception("connection was closed"))
        return await original(*args, **kwargs)

    monkeypatch.setitem(script["main"].__globals__, "_repair_round", drop_on_second)

    assert await _main(script, ["--farm-id", str(farm_id), "--apply"]) == 2

    out, err = capsys.readouterr()
    assert "Herd round repair stopped:" in err, err
    assert "rounds already applied are kept; re-run to continue" in err
    assert "did not start" not in err
    assert "Traceback" not in err
    assert "Herd round repair applied" not in out
    assert await _coverage(first) == [(doe, "PPR", event)]
    assert "listed animals only" in (await _task(first)).title
    assert (await _task(second)).title == second_title

    monkeypatch.setitem(script["main"].__globals__, "_repair_round", original)
    lines: list[str] = []
    await script["repair"](get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lines.append)
    assert lines == [_line(farm_id, second, suffix=TITLE)]


async def test_a_failure_before_any_change_says_nothing_was_written(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R6: the first round (manual CCPP) records nothing, then the database
    fails: nothing was written, so the owner is not told rounds were kept."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14-R6N-DOE")
    _batch, arrivals = await _purchase(client, headers, today() - timedelta(days=2), count=1)
    await _head_round(farm_id, "CCPP", [doe, *arrivals], due=today() - timedelta(days=1))
    await _head_round(farm_id, "FMD", [doe], due=today() - timedelta(days=3))
    original = script["main"].__globals__["_repair_round"]
    calls: list[int] = []

    async def fail_on_second(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 2:
            raise OperationalError("SELECT 1", {}, Exception("canceling statement"))
        return await original(*args, **kwargs)

    monkeypatch.setitem(script["main"].__globals__, "_repair_round", fail_on_second)
    before = await _evidence()

    assert await _main(script, ["--farm-id", str(farm_id), "--apply"]) == 2

    err = capsys.readouterr().err
    assert "Herd round repair stopped:" in err, err
    assert "nothing was written" in err
    assert "already applied" not in err
    assert await _evidence() == before


async def test_a_database_error_while_listing_says_the_repair_did_not_start(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R7: a DBAPIError before any round is scanned is one line and exit 2."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])

    async def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise OperationalError("SELECT name", {}, Exception("permission denied"))

    monkeypatch.setitem(script["main"].__globals__, "protocol_settled_components", refuse)

    assert await _main(script, ["--farm-id", str(farm_id)]) == 2

    err = capsys.readouterr().err
    assert "Herd round repair did not start:" in err, err
    assert "Traceback" not in err


async def test_a_second_apply_over_every_new_pass_changes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec test 8 across the new passes together: a since-due credit, an
    unkeyed retitle, a keyed retitle, an R4 recount and a manual CCPP round.
    The second --apply changes nothing; only the manual round is reported
    again, unchanged."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    frozen = date(2026, 12, 10)
    doe = await _adult(client, headers, "H14-TWICE-DOE")
    owing = await _adult(client, headers, "H14-TWICE-OWING")
    await _dose(farm_id, doe, "FMD", date(2026, 3, 5))
    await _dose(farm_id, doe, "FMD", date(2026, 9, 3))
    fmd = await _head_round(farm_id, "FMD", [doe, owing], due=date(2026, 9, 1))
    legacy = await _legacy_round(
        farm_id,
        f"PPR annual vaccination round (2026) {ALL_ANIMALS}",
        [owing],
        due=date(2026, 12, 1),
    )
    _batch, arrivals = await _purchase(client, headers, today() - timedelta(days=2), count=1)
    ccpp = await _head_round(farm_id, "CCPP", [owing, *arrivals], due=date(2026, 12, 1))
    _freeze(monkeypatch, script, frozen)

    first, lines = await _run(script, [farm_id], apply=True)
    manual_line = _line(
        farm_id,
        ccpp,
        quarantine="manual",
        quarantine_targets=1,
        suffix=' not_settled_by_protocol="CCPP"',
    )
    assert lines == [
        _line(farm_id, fmd, credited=1, suffix=TITLE),
        _line(farm_id, legacy, suffix=TITLE),
        manual_line,
    ]
    assert first.rounds_applied == 2
    settled = await _evidence()
    titles = [(await _task(task_id)).title for task_id in (fmd, legacy, ccpp)]

    again, lines = await _run(script, [farm_id], apply=True)

    assert lines == [manual_line]
    assert (again.rounds_changed, again.rounds_applied, again.titles_updated) == (0, 0, 0)
    assert await _evidence() == settled
    assert [(await _task(task_id)).title for task_id in (fmd, legacy, ccpp)] == titles


# ---------------------------------------------------------------------------
# Verification round 2: the remediated since-due credit (each target's latest
# dose, judged on the repair day) at its boundaries and beside its neighbours.
# ---------------------------------------------------------------------------
async def _kid(client: httpx.AsyncClient, headers: Headers, tag: str, born: date) -> int:
    return json_int((await make_kid(client, headers, tag, sex="F", born=born))["id"])


async def test_r2_the_course_counts_a_live_dose_from_exactly_seven_days_before_the_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two kids born 2026-01-10 (4-month PPR date 2026-05-10, so the course
    counts PPR, a live vaccine, from 2026-05-03 since health-07) are listed
    by a HEAD PPR round due 2026-03-01. One had PPR on 2026-05-03, the other
    a day earlier, both after the round fell due. The course's valid dose is
    credited; the dose a day too young is not, and the round keeps asking
    that kid (11 months old: past the age gate and the kids' 4-month round's
    catch-up).

    (Remediation r2: the round was due 2026-06-01, after both doses, which
    relied on crediting doses from before the due date; the spec credits only
    task.due_date <= d <= today, so the round now falls due before them.)"""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    born = date(2026, 1, 10)
    on_time = await _kid(client, headers, "H14R2-VF-ON", born)
    too_young = await _kid(client, headers, "H14R2-VF-EARLY", born)
    valid_from = add_months(born, 4) - timedelta(days=VALID_DOSE_EARLY_DAYS_LIVE)
    assert valid_from == date(2026, 5, 3)
    valid_dose = await _dose(farm_id, on_time, "PPR", valid_from)
    await _dose(farm_id, too_young, "PPR", valid_from - timedelta(days=1))
    task_id = await _head_round(farm_id, "PPR", [on_time, too_young], due=date(2026, 3, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))
    before = await _evidence()

    dry, lines = await _run(script, [farm_id], apply=False)
    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert dry.coverage_credited == 1
    assert await _evidence() == before

    _applied, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(on_time, "PPR", valid_dose)]
    assert (await _task(task_id)).status == "PENDING"
    assert await _remaining(client, headers, task_id) == 1


async def test_r2_a_dose_whose_repeat_falls_on_the_repair_day_is_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HEAD CCPP round due 2025-12-01 is still open on 2026-12-10. Both does
    had CCPP after the round fell due: one on 2025-12-10, whose yearly repeat
    falls on the repair day itself (the round's dose is due today), and one
    on 2025-12-11, whose repeat is tomorrow. The first stays asked (as the
    pre-credit asks a vet-dated dose on its date), the second is credited as
    credit_open_rounds would have credited it. (This used PPR, which repeats
    every 3 years since health-07; CCPP keeps the yearly repeat.)

    (Remediation r2: the round was due 2026-03-01, after both doses; the spec
    credits only doses dated on or after the due date.)"""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    due_today = await _adult(client, headers, "H14R2-REP-TODAY")
    due_tomorrow = await _adult(client, headers, "H14R2-REP-TOMORROW")
    await _dose(farm_id, due_today, "CCPP", date(2025, 12, 10))
    tomorrow_dose = await _dose(farm_id, due_tomorrow, "CCPP", date(2025, 12, 11))
    task_id = await _head_round(farm_id, "CCPP", [due_today, due_tomorrow], due=date(2025, 12, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert [line.removesuffix(TITLE) for line in lines] == [_line(farm_id, task_id, credited=1)]
    assert await _coverage(task_id) == [(due_tomorrow, "CCPP", tomorrow_dose)]
    assert await _remaining(client, headers, task_id) == 1


async def test_r2_a_vet_date_on_a_lone_dose_decides_instead_of_its_booster_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HEAD FMD round due 2026-09-01 is repaired on 2026-12-10 (today's
    window opens after 2026-09-10). Three bought does each had one FMD dose on
    2026-09-10, after the round fell due: the vet set the first doe's next FMD
    for 2027-01-15 and the second's for 2026-12-10; the third has no vet date
    (booster date 2026-10-05). Only the first is credited: the vet's date
    stands in for the booster date, as on the schedule. The second's vet
    date has come and the third's booster is due, so the round asks both."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    dose_day = date(2026, 9, 10)
    ahead, come, no_date = [
        await _adult(client, headers, f"H14R2-VET-{name}") for name in ("AHEAD", "COME", "NONE")
    ]
    ahead_dose = await seed_dose(farm_id, ahead, "FMD", dose_day, next_due=date(2027, 1, 15))
    await seed_dose(farm_id, come, "FMD", dose_day, next_due=date(2026, 12, 10))
    await seed_dose(farm_id, no_date, "FMD", dose_day)
    task_id = await _head_round(farm_id, "FMD", [ahead, come, no_date], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(ahead, "FMD", ahead_dose)]
    assert await _remaining(client, headers, task_id) == 2


async def test_r2_two_open_fmd_rounds_are_each_credited_by_the_dose_since_both_fell_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HEAD's March and September 2026 FMD rounds are both still open on
    2026-12-10. A primed doe's FMD on 2026-09-03 is the dose of both, as
    credit_open_rounds would have credited it to both had it been recorded
    after the upgrade. A doe whose last FMD was on 2026-03-04 is asked by
    both: her repeat came on 2026-09-04, and the dose predates the September
    round's due date."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    primed = await _adult(client, headers, "H14R2-TWO-PRIMED")
    lapsed = await _adult(client, headers, "H14R2-TWO-LAPSED")
    for animal in (primed, lapsed):
        await _dose(farm_id, animal, "FMD", date(2025, 9, 5))
    await _dose(farm_id, lapsed, "FMD", date(2026, 3, 4))
    september_dose = await _dose(farm_id, primed, "FMD", date(2026, 9, 3))
    march = await _head_round(farm_id, "FMD", [primed, lapsed], due=date(2026, 3, 1))
    september = await _head_round(farm_id, "FMD", [primed, lapsed], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [
        _line(farm_id, march, credited=1, suffix=TITLE),
        _line(farm_id, september, credited=1, suffix=TITLE),
    ]
    for task_id in (march, september):
        assert await _coverage(task_id) == [(primed, "FMD", september_dose)], task_id
        assert await _remaining(client, headers, task_id) == 1, task_id


async def test_r2_a_deworming_round_credits_no_drench_and_keeps_its_title(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HEAD June 2026 deworming round is still open on 2026-11-20. Since
    health-07 deworming has no repeat interval (register CAL-DEWORMING), so
    the repair credits no earlier drench: another doe's of 2026-05-10, before
    the round fell due, stays asked, and so does a doe's of 2026-06-20: the
    repair reads only templates with a repeat interval for doses given since
    the round fell due (a repair of pre-fix rows, left as it is by the owner's
    update of 18 December 2026). health-08-worm-checks re-baseline: the round
    gets the worm check's title (HEAD's deworming title is no longer
    current)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    since_due = await _adult(client, headers, "H14R2-DW-SINCE")
    lapsed = await _adult(client, headers, "H14R2-DW-LAPSED")
    await _dose(farm_id, since_due, "Deworming", date(2026, 6, 20))
    await _dose(farm_id, lapsed, "Deworming", date(2026, 5, 10))
    task_id = await _head_round(farm_id, "Deworming", [since_due, lapsed], due=date(2026, 6, 1))
    _freeze(monkeypatch, script, date(2026, 11, 20))

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert totals.titles_updated == 1
    assert await _coverage(task_id) == []
    task = await _task(task_id)
    assert (task.status, task.title) == (
        "PENDING",
        _current_title("deworming_round", month="June", year=2026),
    )


async def test_r2_the_course_age_rule_is_per_programme_on_the_et_hs_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2026-03-20 had ET on 2026-05-02, before the course counts
    ET (its 2-month date less 14 days since health-07: 2026-05-06), and HS on 2026-05-10 and
    2026-06-04. The HEAD ET + HS round due 2026-05-01, which fell due before
    all three doses, is open on 2026-12-10 (today's window opens 2026-06-10).
    Its HS half is credited by the kid's primed HS dose; the ET dose is no
    valid dose, so the round keeps asking the kid for ET (its kids' ET
    round's catch-up ended months ago).

    (Remediation r2: the kid was born 2025-10-01 and dosed before the due
    date; the spec credits only doses dated on or after it.)"""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    born = date(2026, 3, 20)
    kid = await _kid(client, headers, "H14R2-PP-KID", born)
    assert add_months(born, 2) - timedelta(days=VALID_DOSE_EARLY_DAYS) == date(2026, 5, 6)
    await _dose(farm_id, kid, ET, date(2026, 5, 2))
    await _dose(farm_id, kid, HS, date(2026, 5, 10))
    hs_dose = await _dose(farm_id, kid, HS, date(2026, 6, 4))
    task_id = await _head_round(farm_id, "ET+HS", [kid], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(kid, HS, hs_dose)]
    assert await _remaining(client, headers, task_id) == 1


async def test_r2_a_round_the_quarantine_pass_skips_keeps_its_title(
    client: httpx.AsyncClient,
) -> None:
    """A HEAD PPR round whose only members are a batch two days into
    quarantine is skipped by the batch quarantine pass. A skipped round is
    history: its "— all animals" title is not rewritten, and its line carries
    no title_updated."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _batch, arrivals = await _purchase(client, headers, today() - timedelta(days=2), count=2)
    task_id = await _head_round(farm_id, "PPR", arrivals, due=today() - timedelta(days=1))
    old_title = (await _task(task_id)).title
    assert ALL_ANIMALS in old_title

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, quarantine="skip", quarantine_targets=2)]
    assert totals.titles_updated == 0
    task = await _task(task_id)
    assert (task.status, task.title) == ("SKIPPED", old_title)


async def test_r2_an_animal_added_by_hand_is_credited_by_its_dose_since_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unkeyed PPR round from before title keys (due 2026-03-01, open on
    2026-12-10) lists a doe the owner added by hand with a reason. Her PPR on
    2026-04-02, since the round fell due, is credited like any target's (as
    the addition route credits), the round closes, and her hand addition is
    never excluded."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    doe = await _adult(client, headers, "H14R2-HAND-DOE")
    event = await _dose(farm_id, doe, "PPR", date(2026, 4, 2))
    task_id = await _legacy_round(
        farm_id,
        f"PPR annual vaccination round (2026) {ALL_ANIMALS}",
        [doe],
        due=date(2026, 3, 1),
        added_by_hand={doe: owner_id},
    )
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert await _coverage(task_id) == [(doe, "PPR", event)]
    assert await _exclusions(task_id) == {}
    task = await _task(task_id)
    assert (task.status, task.completed_by_id) == ("DONE", owner_id)


async def test_r2_verbose_names_the_credits_of_both_halves_of_pass_two(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5 over the new credit: on 2026-12-10 a doe on a HEAD ET + HS May round
    has a recent ET repeat (today's window credits it) and an HS repeat from
    2026-05-20 (credited as of its date, since the round fell due). The
    dry-run's details name both units, the round would close, and nothing is
    written."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14R2-VB-DOE")
    for template in (ET, HS):
        await _dose(farm_id, doe, template, date(2025, 5, 15))
    await _dose(farm_id, doe, ET, date(2026, 11, 1))
    await _dose(farm_id, doe, HS, date(2026, 5, 20))
    task_id = await _head_round(farm_id, "ET+HS", [doe], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))
    before = await _evidence()
    lines: list[str] = []

    await script["repair"](
        get_sessionmaker(), apply=False, farm_ids=[farm_id], emit=lines.append, verbose=True
    )

    assert lines == [
        _line(farm_id, task_id, credited=2, completes=True),
        f"  credited: H14R2-VB-DOE ({ET}, 2026-11-01), H14R2-VB-DOE ({HS}, 2026-05-20)",
        "  departed_excluded: none",
        "  quarantine_excluded: none",
        "  age_gate_excluded: none",
    ]
    assert await _evidence() == before


# ---------------------------------------------------------------------------
# Verification round 3: the spec's due-date fence on the since-due credit and
# where it meets today's window, the owner's go-live run through main() over
# both halves of pass 2, R4 on a round not due yet, and a legacy ET + HS
# round's retitle.
# ---------------------------------------------------------------------------
AGE_GATE = (
    "Below the first-dose age: the kids' vaccination rounds give the course doses "
    "(health-03 repair, approved by the farm owner)"
)


async def test_r3_the_since_due_credit_starts_on_the_due_date_and_meets_todays_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HEAD FMD round due 2026-07-01 is repaired on 2026-12-10, when today's
    window takes only doses from 2026-08-01. Four primed does (FMD on
    2026-03-01) had their repeat on 2026-06-30, on the due date itself, on
    2026-07-31 (the last day the window leaves out) and on 2026-08-01. The
    spec credits task.due_date <= d <= today: the last three are credited (the
    third by the since-due half alone, the fourth by today's window), and the
    doe dosed the day before the round fell due stays asked, as before the
    repair.

    hfu-08 re-baseline (register Q1): today's window is the reach rule, a
    dose whose 6-month repeat reaches the next FMD round (1 Mar 2027) less
    28 days, so from 2026-08-01; before, the 3-month half-interval took
    doses after 2026-09-10, and the round was due 2026-09-01 with the doses
    two months later. A round due on 2026-09-01 would now have every dose
    since its due date in today's window, and the fence would not show."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    days = {
        "EVE": date(2026, 6, 30),
        "DUE": date(2026, 7, 1),
        "EDGE": date(2026, 7, 31),
        "INSIDE": date(2026, 8, 1),
    }
    threshold = reach_threshold("FMD", date(2026, 12, 10), 6)
    assert threshold is not None
    assert earliest_reaching_dose_day(threshold, 6) == days["INSIDE"]
    does = {name: await _adult(client, headers, f"H14R3-FENCE-{name}") for name in days}
    repeats: dict[str, int] = {}
    for name, doe in does.items():
        await _dose(farm_id, doe, "FMD", date(2026, 3, 1))
        repeats[name] = await _dose(farm_id, doe, "FMD", days[name])
    task_id = await _head_round(farm_id, "FMD", list(does.values()), due=date(2026, 7, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))
    before = await _evidence()

    dry, lines = await _run(script, [farm_id], apply=False)

    assert lines == [_line(farm_id, task_id, credited=3, suffix=TITLE)]
    assert dry.coverage_credited == 3
    assert await _evidence() == before

    _applied, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=3, suffix=TITLE)]
    assert await _coverage(task_id) == sorted(
        (does[name], "FMD", repeats[name]) for name in ("DUE", "EDGE", "INSIDE")
    )
    assert await _remaining(client, headers, task_id) == 1


async def test_r3_two_doses_since_due_credit_the_round_with_the_latest(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A primed doe on a HEAD FMD round due 2026-09-01 had FMD on 2026-09-03
    and again on 2026-09-20 (a duplicate entry, or a camp after an off-round
    dose). On 2026-12-21 today's 3-month window opened after 2026-09-21, so
    neither was in it (since hfu-08 today's window is the reach rule, from
    2026-08-01, so both are). The coverage must point at the latest dose,
    the one the per-animal schedule reads, not the first dose since the
    round fell due."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14R3-LATEST-DOE")
    await _dose(farm_id, doe, "FMD", date(2026, 3, 5))
    await _dose(farm_id, doe, "FMD", date(2026, 9, 3))
    latest = await _dose(farm_id, doe, "FMD", date(2026, 9, 20))
    task_id = await _head_round(farm_id, "FMD", [doe], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 12, 21))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert await _coverage(task_id) == [(doe, "FMD", latest)]
    assert (await _task(task_id)).status == "DONE"


async def test_r3_the_owners_go_live_run_through_main_over_both_halves_of_pass_two(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """docs/deployment.md 'Herd rounds opened before the upgrade', end to end
    through the script's real main() on 2026-12-10. HEAD's May 2026 ET + HS
    round and September 2026 FMD round are still open. Each lists a primed doe
    (ET and HS repeated on 2026-05-12, FMD repeated on 2026-09-03), a doe
    whose last FMD (2026-06-10) predates the September round and whose repeat
    falls today, a farm-born kid of 2.7 months and two arrivals 22 days into
    quarantine.

    * The primed doe is credited on both rounds by the since-due half alone
      (today's windows open 2026-06-10 and 2026-09-10).
    * The other doe and the arrivals stay asked; the kid is age-gated.
    * The ET + HS round gets the keep-listed advice and the FMD round the
      booster-only advice.
    * Both titles change; the dry-run writes nothing, --apply records what it
      reported, and a second --apply changes nothing."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    await age_farm_creation(farm_id, date(2025, 1, 1))
    primed = await _adult(client, headers, "H14R3-GL-PRIMED")
    lapsed = await _adult(client, headers, "H14R3-GL-LAPSED")
    kid = await _kid(client, headers, "H14R3-GL-KID", date(2026, 9, 20))
    _batch, arrivals = await _purchase(client, headers, date(2026, 11, 18), count=2)
    for template in (ET, HS):
        await _dose(farm_id, primed, template, date(2025, 5, 10))
    et_dose = await _dose(farm_id, primed, ET, date(2026, 5, 12))
    hs_dose = await _dose(farm_id, primed, HS, date(2026, 5, 12))
    await _dose(farm_id, primed, "FMD", date(2026, 3, 5))
    fmd_dose = await _dose(farm_id, primed, "FMD", date(2026, 9, 3))
    await _dose(farm_id, lapsed, "FMD", date(2025, 12, 1))
    await _dose(farm_id, lapsed, "FMD", date(2026, 6, 10))
    members = [primed, lapsed, kid, *arrivals]
    et_hs = await _head_round(farm_id, "ET+HS", members, due=date(2026, 5, 1))
    fmd = await _head_round(farm_id, "FMD", members, due=date(2026, 9, 1))
    old_titles = {task_id: (await _task(task_id)).title for task_id in (et_hs, fmd)}
    _freeze(monkeypatch, script, date(2026, 12, 10))
    before = await _evidence()
    arrival_tags = ", ".join(await _tags(arrivals))
    et_hs_line = _line(
        farm_id,
        et_hs,
        credited=2,
        quarantine="manual",
        quarantine_targets=2,
        age_gate=1,
        suffix=f'{TITLE} not_settled_by_protocol="{ET}; {HS}"',
    )
    fmd_line = _line(
        farm_id,
        fmd,
        credited=1,
        quarantine="manual",
        quarantine_targets=2,
        age_gate=1,
        suffix=f'{TITLE} not_settled_by_protocol="FMD"',
    )

    assert await _main(script, ["--farm-id", str(farm_id), "--verbose"]) == 0

    out, err = capsys.readouterr()
    rows = out.splitlines()
    assert rows[rows.index(et_hs_line) + 1 : rows.index(et_hs_line) + 6] == [
        f"  credited: H14R3-GL-PRIMED ({ET}, 2026-05-12), H14R3-GL-PRIMED ({HS}, 2026-05-12)",
        "  departed_excluded: none",
        "  quarantine_excluded: none",
        "  age_gate_excluded: H14R3-GL-KID",
        f"  quarantine_left_listed: {arrival_tags}",
    ]
    assert rows[rows.index(fmd_line) + 1 : rows.index(fmd_line) + 6] == [
        "  credited: H14R3-GL-PRIMED (FMD, 2026-09-03)",
        "  departed_excluded: none",
        "  quarantine_excluded: none",
        "  age_gate_excluded: H14R3-GL-KID",
        f"  quarantine_left_listed: {arrival_tags}",
    ]
    assert (
        "Herd round repair dry-run: rounds_scanned=2 changed=2 credited=3 departed_excluded=0 "
        "quarantine_excluded=0 quarantine_skipped=0 age_gate_excluded=2 completed=0 not_due=0 "
        "manual=2 titles_updated=2"
    ) in rows
    err = _squash(err)
    assert "2 round(s) need a manual decision" in err, err
    assert f"1 of them ask for CCPP or HS. {KEEP_LISTED}" in err, err
    assert f"1 of them ask only for FMD or ET. {BOOSTER_ONLY}" in err, err
    assert "Dry-run only: nothing was written" in err
    assert await _evidence() == before
    for task_id, title in old_titles.items():
        assert (await _task(task_id)).title == title

    assert await _main(script, ["--farm-id", str(farm_id), "--apply"]) == 0

    out, _err = capsys.readouterr()
    rows = out.splitlines()
    assert [row for row in rows if row.startswith("farm=")] == [et_hs_line, fmd_line]
    assert await _coverage(et_hs) == [(primed, ET, et_dose), (primed, HS, hs_dose)]
    assert await _coverage(fmd) == [(primed, "FMD", fmd_dose)]
    for task_id in (et_hs, fmd):
        assert await _exclusions(task_id) == {kid: (AGE_GATE, owner_id)}, task_id
        task = await _task(task_id)
        assert task.status == "PENDING"
        assert ALL_ANIMALS not in task.title
        assert LONG_QUALIFIER in task.title or "kids too young for ET" in task.title
    # The lapsed doe owes ET, HS and FMD; each arrival ET, HS and FMD.
    assert await _remaining(client, headers, et_hs) == 6
    assert await _remaining(client, headers, fmd) == 3
    applied = await _evidence()

    assert await _main(script, ["--farm-id", str(farm_id), "--apply"]) == 0

    out, _err = capsys.readouterr()
    assert "changed=0 credited=0" in out, out
    assert "titles_updated=0" in out, out
    assert await _evidence() == applied


async def test_r3_a_round_not_due_yet_recounts_its_arrivals_after_the_age_gate(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R4 on the not-due path: a HEAD FMD round due 2026-12-15 is run on
    2026-12-10. It lists a doe and two arrivals bought on 2026-11-18, a kid
    of about two months (below FMD's 3-month first-dose age) and a yearling.
    Only the yearling is counted as the owner's decision, the kid is reported
    as age-gated, the round as not due, and nothing is written, even with
    --apply."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14R3-ND-DOE")
    _kids, (kid,) = await _purchase(
        client, headers, date(2026, 11, 18), count=1, avg_age_months=1.5
    )
    _yearlings, (yearling,) = await _purchase(
        client, headers, date(2026, 11, 18), count=1, avg_age_months=12
    )
    task_id = await _head_round(farm_id, "FMD", [doe, kid, yearling], due=date(2026, 12, 15))
    _freeze(monkeypatch, script, date(2026, 12, 10))
    before = await _evidence()
    old_title = (await _task(task_id)).title
    expected = _line(
        farm_id,
        task_id,
        quarantine="manual",
        quarantine_targets=1,
        age_gate=1,
        suffix=f'{TITLE} not_due=True not_settled_by_protocol="FMD"',
    )
    lines: list[str] = []

    for apply in (False, True):
        lines.clear()
        totals = await script["repair"](
            get_sessionmaker(), apply=apply, farm_ids=[farm_id], emit=lines.append, verbose=True
        )

        assert lines[0] == expected, (apply, lines)
        assert "  age_gate_excluded: " + ", ".join(await _tags([kid])) in lines
        assert "  quarantine_left_listed: " + ", ".join(await _tags([yearling])) in lines
        assert (totals.rounds_manual, totals.rounds_not_due, totals.rounds_changed) == (1, 1, 0)
        assert (totals.age_gate_excluded, totals.titles_updated, totals.rounds_applied) == (0, 0, 0)
        assert await _evidence() == before
        assert (await _task(task_id)).title == old_title


async def test_r3_a_legacy_et_hs_round_keeps_both_programmes_and_its_occurrence(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ET + HS round from before title keys ("ET + HS pre-monsoon round
    (2026) — all animals", title_key NULL, due 2026-05-01) is still open on
    2026-12-10 for an undosed doe. Its title becomes "— listed animals only
    (kids too young for ET get it in the kids' rounds)" (health-fu-05: the
    kids' rounds give ET, not HS, as the keyed title says), which every
    surface shows for an unkeyed round. It still maps to both programmes, the round still asks
    the doe for both, and the cadence's legacy probe still finds the May 2026
    occurrence, so no second ET + HS round is declared for that month."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _adult(client, headers, "H14R3-LEGACY-ETHS")
    title = f"ET + HS pre-monsoon round (2026) {ALL_ANIMALS}"
    task_id = await _legacy_round(farm_id, title, [doe], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    task = await _task(task_id)
    assert task.title == (
        "ET + HS pre-monsoon round (2026) — listed animals only "
        "(kids too young for ET get it in the kids' rounds)"
    )
    assert task.title_key is None
    assert programme_components_for_task(task) == (ET, HS)
    assert template_names_for_task(task.title, task.category) == (ET, HS)
    async with get_sessionmaker()() as db:
        assert await _herd_round_occurrence_exists(
            db,
            farm_id,
            category=TaskCategory.VACCINE,
            title_key="et_hs_premonsoon_round",
            occurrence=date(2026, 5, 1),
        )
    assert await _remaining(client, headers, task_id) == 2

    _totals, lines = await _run(script, [farm_id], apply=True)
    assert lines == []
    assert (await _task(task_id)).title == task.title


async def test_r3_a_released_batchs_protocol_doses_since_the_due_date_by_their_own_rules(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case hfu-05 set out to settle, past today's window. A batch bought
    on 2026-04-25 had its protocol worked through the API (PPR on day 10,
    2026-05-05; ET + Tetanus on day 20, 2026-05-15) and was released before
    the upgrade. HEAD's PPR and ET + HS rounds, both due 2026-05-01, list it
    and a doe. On 2026-12-10 today's windows open after 2026-06-10, so only
    the since-due half reaches the protocol doses:

    * PPR completes a course: the arrivals' protocol doses are the PPR
      round's, which must not ask them for a second live PPR dose seven
      months after the first;
    * the lone ET dose's booster fell due on 2026-06-09, so the ET + HS round
      still asks the arrivals for ET (the booster), and for HS, which the
      protocol never gives.

    quarantine-v2 round A, repair 1 re-baseline (S1, S9): PPR comes on day 11
    (2026-05-05) and ET + TT on days 4 and 25 (2026-04-28, 2026-05-19), so the
    ET course is complete: the ET + HS round credits each arrival's ET by the
    day-25 booster, given since its due date, and still asks HS."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    doe = await _adult(client, headers, "H14R3-PROT-DOE")
    batch_id, arrivals = await _purchase(client, headers, date(2026, 4, 25), count=2)
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    ppr_doses = set(protocol["quarantine_ppr_vaccine"])
    assert len(ppr_doses) == 2
    members = [doe, *arrivals]
    ppr = await _head_round(farm_id, "PPR", members, due=date(2026, 5, 1))
    et_hs = await _head_round(farm_id, "ET+HS", members, due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))
    before = await _evidence()

    _dry, lines = await _run(script, [farm_id], apply=False)
    expected = [
        _line(farm_id, ppr, credited=2, suffix=TITLE),
        _line(farm_id, et_hs, credited=2, suffix=TITLE),
    ]
    assert lines == expected
    assert await _evidence() == before

    _applied, lines = await _run(script, [farm_id], apply=True)

    assert lines == expected
    coverage = await _coverage(ppr)
    assert [(animal, component) for animal, component, _event in coverage] == [
        (animal, "PPR") for animal in arrivals
    ]
    assert {event for _animal, _component, event in coverage} == ppr_doses
    assert await _remaining(client, headers, ppr) == 1
    et_coverage = await _coverage(et_hs)
    assert [(animal, component) for animal, component, _event in et_coverage] == [
        (animal, "Enterotoxaemia (ET)") for animal in arrivals
    ]
    assert {event for _a, _c, event in et_coverage} == set(protocol["quarantine_et_booster"])
    assert await _remaining(client, headers, et_hs) == 4
