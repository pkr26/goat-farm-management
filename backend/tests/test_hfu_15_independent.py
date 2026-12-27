"""hfu-15 independent verification: the go-live vaccination gap report.

backend/scripts/report_vaccination_gaps.py must not lead the owner to a dose
given against a deliberate exclusion (D1), must list a single dose whose
booster date is past every booster round (D2, section 4), and carries the
P2 riders (R1-R8). These cases aim at what the implementer's own tests do
not pin:

* the remedy each line offers, followed through the API the way the
  checklist says, must not ask a vaccine an open round left the animal out
  of on purpose, whichever line offers it;
* section 4's edges: the day before and the first day of the catch-up
  window, a vet-set next-due date, an early (invalid) dose, PPR (no booster),
  animals off the herd rounds and other farms, an open round still asking
  until the animal is excluded from it, adults counted by animal and by
  vaccine;
* R6 through the script's own engine, and a dose committed between two
  sections of one farm's report;
* R7 on an error while listing the farms;
* the checklist and upgrade notes.

Farm dates are pinned to 2026-11-25 (November's catch-up window starts on
2026-03-06, December's on 2026-04-05) and lie in the past, so health events
can be recorded through the API.

hfu-08 re-baseline (register Q2 and Q6: the catch-up is 240 days, not 120;
the windows opened on 2026-07-04 and 2026-08-03 before): the births and
doses on a window's edge moved back four months with it. A grower past the
4-month vaccines' catch-up is now over 12 months old on 2026-11-25, an adult
line that is never offered a round, so the cases about a grower's held-back
line are read on 2026-11-02 (NOV_2ND), when one born 2025-11-03 is past that
catch-up and 11 months old. A grower's lone FMD dose whose booster is past
the booster rounds is an adult's too, so section 4's listed lines are ET
doses or an animal with no birth date.

herd-vaccines-01-cadence re-baseline: there is no November Goat Pox round
and no anniversary PPR round. The open herd round of a live vaccine these
cases work is the farm's first Goat Pox or PPR round (it has had no
15 December round yet), issued at a session: 1 November (NOV_1ST) for the
cases read on 2 November, 15 November (NOV_15TH) for those read on
25 November.
"""

import asyncio
import runpy
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_migration_settings
from app.db import get_sessionmaker

from .conftest import owner_with_farm
from .test_cadence import (
    FMD_TITLE_TEMPLATE,
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    purchase_batch,
    run_ensure,
)
from .test_hfu_02_independent import declare_round
from .test_young_stock_course import BOOSTER, ET, FIRST_DOSE, components_of, make_kid, seed_dose
from .type_helpers import Headers, json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "backend" / "scripts"
_SCRIPT = str(SCRIPTS / "report_vaccination_gaps.py")

FARM_DAY = date(2026, 11, 25)
NOV = date(2026, 11, 1)
# hfu-08: past ET's 240-day catch-up, not FMD's (2026-02-10 before).
GROWER_BORN = date(2025, 12, 10)
# hfu-08: past both catch-ups, and 13 months old on FARM_DAY.
PAST_GROWER_BORN = date(2025, 10, 10)
# hfu-08: past both catch-ups and 11 months old on NOV_2ND.
NOV_2ND = date(2026, 11, 2)
HELD_GROWER_BORN = date(2025, 11, 3)
# herd-vaccines-01-cadence: the sessions that issue the farm's first rounds.
NOV_1ST = date(2026, 11, 1)
NOV_15TH = date(2026, 11, 15)
FOUR_MONTH = ["FMD", "PPR", "Goat Pox"]
SECTION_ONE = "1. Missed by the kids' course"
SECTION_THREE = "3. Booster rounds this month or next"
SECTION_FOUR = "4. Single doses past the booster rounds"


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="report_vaccination_gaps_hfu15_independent")


async def _report(
    script: dict[str, Any],
    farm_id: int,
    *,
    sessions: async_sessionmaker[Any] | None = None,
    as_of: date = FARM_DAY,
) -> tuple[Any, list[str]]:
    printed: list[str] = []
    emit: Callable[[str], None] = printed.append
    (gaps,) = await script["report"](
        sessions or get_sessionmaker(), farm_ids=[farm_id], as_of=as_of, emit=emit
    )
    return gaps, printed


async def _farm(
    client: httpx.AsyncClient, email: str = "owner@farm.in", name: str = "Alpha Farm"
) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email, name)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


def _section(printed: list[str], title: str) -> list[str]:
    """The lines printed under one section header (up to the next one)."""
    start = next(index for index, line in enumerate(printed) if line.startswith(f"  {title}: "))
    rows: list[str] = []
    for line in printed[start + 1 :]:
        if not line.startswith("    "):
            break
        rows.append(line.strip())
    return rows


def _header(printed: list[str], title: str) -> str:
    return next(line for line in printed if line.startswith(f"  {title}: "))


def _lines_for(rows: list[str], tag: str) -> list[str]:
    return [row for row in rows if row.startswith(f'tag="{tag}" ')]


async def _young_stock_round(farm_id: int, title_key: str, components: list[str]) -> int:
    (task,) = [
        task for task in await herd_rounds(farm_id, title_key) if components_of(task) == components
    ]
    return task.id


async def _herd_round(farm_id: int, title_key: str) -> int:
    (task,) = await herd_rounds(farm_id, title_key)
    return task.id


async def _exclude(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int, reason: str
) -> None:
    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": [animal_id], "reason": reason},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text


async def _add_to_round(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int
) -> tuple[list[str], dict[str, Any]]:
    """Add the animal by hand, as the checklist says; the round's components
    and the new target row."""
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [animal_id], "reason": "Go-live gap report: add_to="},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    body = progress.json()
    (row,) = [target for target in body["targets"] if target["animal_id"] == animal_id]
    return [str(name) for name in body["required_components"]], dict(row)


async def _record_dose(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str, on: date
) -> None:
    resp = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "date": on.isoformat(),
            "disease_target": programme,
            "schedule_template_name": programme,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


_FINGERPRINT = text(
    """
    SELECT md5(string_agg(row_text, '|' ORDER BY row_text)) FROM (
        SELECT 'a' || a::text AS row_text FROM animals AS a
        UNION ALL SELECT 'e' || e::text FROM health_events AS e
        UNION ALL SELECT 't' || t::text FROM tasks AS t
        UNION ALL SELECT 'r' || r::text FROM health_rounds AS r
        UNION ALL SELECT 'g' || g::text FROM health_round_targets AS g
        UNION ALL SELECT 'x' || x::text FROM health_round_exclusions AS x
        UNION ALL SELECT 'c' || c::text FROM health_round_coverage AS c
    ) AS everything
    """
)


async def _fingerprint() -> str:
    async with get_sessionmaker()() as db:
        return str((await db.execute(_FINGERPRINT)).scalar_one())


# ---------------------------------------------------------------------------
# D1: following any line's add_to= never asks a vaccine the animal was
# excluded from on purpose.
# ---------------------------------------------------------------------------
# herd-vaccines-01-cadence re-baseline: the farm's first rounds (the open
# herd rounds of a live vaccine in November).
_LIVE_HERD_ROUNDS = [("Goat Pox", "goat_pox_first_round"), ("PPR", "ppr_first_round")]


async def _follow_four_month_add_to(
    client: httpx.AsyncClient,
    headers: Headers,
    gaps: Any,
    grower: int,
    four_month: int,
    excluded_programme: str,
) -> None:
    """Follow every section-1 line of ``grower`` that offers the 3-month
    kids' round, as the checklist says, and fail if the round then asks the
    vaccine an exclusion held back without any marker on the panel."""
    offering = [
        item
        for item in gaps.missed
        if item.animal_id == grower and item.add_to == NOV and item.programme in FOUR_MONTH
    ]
    if not offering:
        return
    components, row = await _add_to_round(client, headers, four_month, grower)
    asked = [name for name in components if name not in row["covered_components"]]
    warned = {ask["component"] for ask in row.get("also_asked_by", [])}
    assert excluded_programme not in asked or excluded_programme in warned, (
        f"following add_to= on the {[item.programme for item in offering]} line(s) put the "
        f"grower in November's 4-month kids' round, which now asks him for {asked} with no "
        f"warning, although the {excluded_programme} herd round excluded him on purpose "
        "('Lame on the day, vet to see')"
    )


@pytest.mark.parametrize(("excluded_programme", "title_key"), _LIVE_HERD_ROUNDS)
async def test_no_add_to_asks_a_vaccine_the_grower_was_excluded_from(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    excluded_programme: str,
    title_key: str,
) -> None:
    """Read on 2026-11-02 (hfu-08: born 2026-02-10 and read on 2026-11-25
    before the 240-day catch-up). GROW-LAME (born 2025-11-03, nothing
    recorded) is excluded "Lame on
    the day, vet to see" from the open November herd round of a live
    vaccine (Goat Pox or PPR); DOE-STILL keeps that round open. November's
    4-month kids' round (FMD, PPR, Goat Pox) is open (KID-JUL) and does not
    list him. His excluded line names the exclusion and offers no round.
    The checklist then says: on a line with add_to=, add the animal to the
    round it names. Whichever line offers the 4-month round (his FMD line
    does), following it must not ask him for the vaccine the vet held back:
    no panel would warn, since the herd round no longer asks him and so
    shows no 'also asked' marker."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-LAME", sex="M", born=HELD_GROWER_BORN))["id"]
    )
    await make_animal(client, headers, "DOE-STILL", date_of_birth="2023-01-15")
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, NOV_1ST)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, NOV_2ND)
    herd_round = await _herd_round(farm_id, title_key)
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, FOUR_MONTH)
    await _exclude(client, headers, herd_round, grower, "Lame on the day, vet to see")

    gaps, printed = await _report(script, farm_id, as_of=NOV_2ND)

    by_programme = {item.programme: item for item in gaps.missed if item.animal_id == grower}
    excluded_line = by_programme[excluded_programme]
    assert excluded_line.add_to is None
    assert excluded_line.excluded is not None
    assert excluded_line.excluded.task_id == herd_round
    assert excluded_line.excluded.reason == "Lame on the day, vet to see"
    rows = _lines_for(_section(printed, SECTION_ONE), "GROW-LAME")
    assert any(
        f'programme="{excluded_programme}"' in row
        and 'excluded_from="November 2026"' in row
        and f"series={title_key}" in row
        and 'excluded_reason="Lame on the day, vet to see"' in row
        and "add_to=" not in row
        for row in rows
    ), rows

    await _follow_four_month_add_to(client, headers, gaps, grower, four_month, excluded_programme)


@pytest.mark.parametrize(("excluded_programme", "title_key"), _LIVE_HERD_ROUNDS)
async def test_an_exclusion_that_closes_the_herd_round_still_holds_the_grower_back(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    excluded_programme: str,
    title_key: str,
) -> None:
    """The same grower, but the herd round asks nobody else (KID-JUL is
    left to the kids' rounds), as when the crew has recorded everyone else
    and the exclusion is the last thing recorded: the exclusion itself
    completes the round (DONE). Minutes after the vet held him back, the
    report must not offer the 4-month kids' round on his excluded line (or
    any other), and should still say why he was left out. (Read on
    2026-11-02, as the case above.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-LAME", sex="M", born=HELD_GROWER_BORN))["id"]
    )
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, NOV_1ST)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, NOV_2ND)
    herd_round = await _herd_round(farm_id, title_key)
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, FOUR_MONTH)
    await _exclude(client, headers, herd_round, grower, "Lame on the day, vet to see")
    (closed,) = await herd_rounds(farm_id, title_key)
    assert closed.status == "DONE"  # the exclusion completed the round

    gaps, printed = await _report(script, farm_id, as_of=NOV_2ND)

    (excluded_line,) = [
        item
        for item in gaps.missed
        if (item.animal_id, item.programme) == (grower, excluded_programme)
    ]
    assert (excluded_line.add_to, excluded_line.excluded is not None) == (None, True), (
        f"GROW-LAME's {excluded_programme} line, printed "
        f"{_lines_for(_section(printed, SECTION_ONE), 'GROW-LAME')}, offers "
        f"add_to={excluded_line.add_to} and names no exclusion, although the vet excluded him "
        f"from the {excluded_programme} herd round today (that exclusion closed the round)"
    )
    await _follow_four_month_add_to(client, headers, gaps, grower, four_month, excluded_programme)


async def test_the_spec_doe_has_no_line_that_offers_a_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The spec scenario: DOE-LATE (born 2023-01-15) is excluded with 'late
    pregnancy' from the open November Goat Pox herd round; no Goat Pox is
    recorded for her; the November 4-month kids' round is open. None of her
    lines offers a round, her Goat Pox line names the exclusion, and every
    one keeps its next herd round. DOE-EST, whose age is known only from an
    estimated birth date, is an adult too. The header counts both, the
    growers' lines come first, and a repeat run prints the same."""
    script = _load()
    headers, farm_id = await _farm(client)
    doe = json_int(
        (await make_animal(client, headers, "DOE-LATE", date_of_birth="2023-01-15"))["id"]
    )
    await make_animal(client, headers, "DOE-EST", estimated_dob="2024-06-01")
    await make_kid(client, headers, "ZZ-GROW", sex="M", born=GROWER_BORN)
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, NOV_15TH)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, FARM_DAY)
    await _young_stock_round(farm_id, FIRST_DOSE, FOUR_MONTH)
    pox_round = await _herd_round(farm_id, "goat_pox_first_round")
    await _exclude(client, headers, pox_round, doe, "late pregnancy")

    gaps, printed = await _report(script, farm_id)

    rows = _section(printed, SECTION_ONE)
    late = _lines_for(rows, "DOE-LATE")
    estimated = _lines_for(rows, "DOE-EST")
    assert late and estimated
    for row in (*late, *estimated):
        assert "add_to=" not in row, row
        assert " next_herd_round=" in row, row
        assert row.endswith(" adult"), row
    (pox,) = [row for row in late if 'programme="Goat Pox"' in row]
    assert (
        'excluded_from="November 2026" excluded_series=goat_pox_first_round '
        'excluded_reason="late pregnancy"'
    ) in pox
    assert not [row for row in late if "excluded_from=" in row and row is not pox]
    tags = [row.split()[0] for row in rows]
    first_adult = next(index for index, row in enumerate(rows) if row.endswith(" adult"))
    assert all(tag == 'tag="ZZ-GROW"' for tag in tags[:first_adult]), tags
    assert all(row.endswith(" adult") for row in rows[first_adult:]), rows
    assert _header(printed, SECTION_ONE).endswith("(adults: 2)")
    assert all(item.add_to is None for item in gaps.missed if item.adult)

    _again, reprinted = await _report(script, farm_id)
    assert reprinted == printed


async def test_an_exclusion_names_only_the_programmes_of_its_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Excluded from the PPR herd round only, a grower's PPR line names it
    and its Goat Pox line does not (the Goat Pox round still asks him, so
    there is no Goat Pox line at all). DOE-STILL keeps the round open (the
    exclusion of the last animal still asked would complete it). Once the
    owner skips the PPR round it is closed, but due on or after catch_up_from:
    skipping a round (a part-worked one can be skipped) does not withdraw
    the vet's decision about the animal, so the PPR line still names the
    exclusion and the FMD and ET lines still name none (remediation round
    1: the PENDING-only rule this case first pinned let a closed round's
    exclusion vanish, D1). (hfu-08: born PAST_GROWER_BORN, past both
    catch-ups, so the herd rounds list him; an adult line by then.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-PPR", sex="M", born=PAST_GROWER_BORN))["id"]
    )
    await make_animal(client, headers, "DOE-STILL", date_of_birth="2023-01-15")
    freeze_business_date(monkeypatch, NOV_15TH)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, FARM_DAY)
    ppr_round = await _herd_round(farm_id, "ppr_first_round")
    await _exclude(client, headers, ppr_round, grower, "Sick on the day")

    gaps, _printed = await _report(script, farm_id)
    lines = {item.programme: item for item in gaps.missed if item.animal_id == grower}
    assert set(lines) == {"FMD", "PPR", ET}
    assert lines["PPR"].excluded is not None and lines["PPR"].excluded.task_id == ppr_round
    assert lines["FMD"].excluded is None and lines[ET].excluded is None

    skipped = await client.post(
        f"/api/tasks/{ppr_round}/skip",
        json={"reason": "PPR vaccine not delivered"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text

    after, printed = await _report(script, farm_id)
    lines = {item.programme: item for item in after.missed if item.animal_id == grower}
    assert set(lines) == {"FMD", "PPR", ET}
    ppr = lines["PPR"]
    assert ppr.excluded is not None and ppr.excluded.task_id == ppr_round
    assert ppr.add_to is None
    assert lines["FMD"].excluded is None and lines[ET].excluded is None
    assert [line for line in printed if "excluded_from=" in line] == [
        line for line in printed if 'programme="PPR"' in line and 'tag="GROW-PPR"' in line
    ]


async def test_a_booster_excluded_from_its_own_booster_round_offers_no_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GROW-SICK's lone ET dose of 2026-02-20 (booster 2026-03-20, in
    November's window only; hfu-08: 2026-07-01 before the 240-day catch-up)
    puts him in November's ET booster round, from
    which he is excluded "Sick on the day" (GROW-STILL keeps it open). No
    round asks for the booster: round=none, the exclusion named (the
    booster round's series), no add_to=. An adult with a lone ET dose
    recorded after the sweep (booster in November's window only) and
    excluded from nothing keeps add_to= on her round=none line: the booster
    round asks only that one vaccine, and the adult rule is section 1's."""
    script = _load()
    headers, farm_id = await _farm(client)
    sick = json_int((await make_kid(client, headers, "GROW-SICK", sex="M", born=GROWER_BORN))["id"])
    doe = json_int(
        (await make_animal(client, headers, "DOE-LATEDOSE", date_of_birth="2023-03-01"))["id"]
    )
    still = json_int(
        (await make_kid(client, headers, "GROW-STILL", sex="M", born=GROWER_BORN))["id"]
    )
    await seed_dose(farm_id, sick, ET, date(2026, 2, 20))
    # GROW-STILL keeps the ET booster round open after GROW-SICK's exclusion.
    await seed_dose(farm_id, still, ET, date(2026, 2, 21))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_booster = await _young_stock_round(farm_id, BOOSTER, [ET])
    await _exclude(client, headers, et_booster, sick, "Sick on the day")
    # Booster 2026-03-25, November's window only (2026-06-20 before hfu-08).
    await _record_dose(client, headers, doe, ET, date(2026, 2, 25))

    gaps, printed = await _report(script, farm_id)

    boosters = {(item.animal_id, item.programme): item for item in gaps.boosters}
    held = boosters[(sick, ET)]
    assert (held.round_month, held.add_to) == (None, None)
    assert held.excluded is not None
    assert (held.excluded.task_id, held.excluded.series, held.excluded.reason) == (
        et_booster,
        BOOSTER,
        "Sick on the day",
    )
    rows = _section(printed, SECTION_THREE)
    (sick_row,) = _lines_for(rows, "GROW-SICK")
    assert " round=none " in sick_row
    assert (
        f'excluded_from="November 2026" excluded_series={BOOSTER} excluded_reason="Sick on the day"'
    ) in sick_row
    assert "add_to=" not in sick_row
    late = boosters[(doe, ET)]
    assert (late.round_month, late.add_to, late.excluded, late.adult) == (None, NOV, None, True)
    (doe_row,) = _lines_for(rows, "DOE-LATEDOSE")
    assert 'add_to="November 2026"' in doe_row and doe_row.endswith(" adult")


# ---------------------------------------------------------------------------
# D2: section 4.
# ---------------------------------------------------------------------------
async def test_section_four_starts_the_day_before_the_catch_up_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Born 2025-12-01 (ET date 2026-02-01 since health-07). EDGE-IN's lone
    ET of 2026-02-06 has its booster on 2026-03-06 (28 days), the first day
    of November's window: November's booster round asks it (section 3).
    EDGE-OUT's of 2026-02-05 has its booster on 2026-03-05: no booster round
    ever will, so it is in section 4, and in no other section. (hfu-08: born
    2026-02-01, dosed 2026-06-06 and 2026-06-05, before the 240-day
    catch-up.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    inside = json_int(
        (await make_kid(client, headers, "EDGE-IN", sex="M", born=date(2025, 12, 1)))["id"]
    )
    outside = json_int(
        (await make_kid(client, headers, "EDGE-OUT", sex="M", born=date(2025, 12, 1)))["id"]
    )
    await seed_dose(farm_id, inside, ET, date(2026, 2, 6))
    await seed_dose(farm_id, outside, ET, date(2026, 2, 5))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_booster = await _young_stock_round(farm_id, BOOSTER, [ET])

    gaps, printed = await _report(script, farm_id)

    assert gaps.catch_up_from == date(2026, 3, 6)
    boosters = {(item.animal_id, item.programme): item for item in gaps.boosters}
    assert boosters[(inside, ET)].booster_on == date(2026, 3, 6)
    assert boosters[(inside, ET)].asked_by == et_booster
    assert (outside, ET) not in boosters
    past = {(item.animal_id, item.programme): item for item in gaps.past_boosters}
    assert set(past) == {(outside, ET)}
    assert past[(outside, ET)].booster_on == date(2026, 3, 5)
    assert (outside, ET) not in {(item.animal_id, item.programme) for item in gaps.missed}
    assert _section(printed, SECTION_FOUR) == [
        'tag="EDGE-OUT" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-02-05 '
        "booster=2026-03-05 age_months=11 next_herd_round=2027-05-01 "
        "series=et_hs_premonsoon_round"
    ]
    assert _header(printed, SECTION_FOUR) == f"  {SECTION_FOUR}: 1 (adult doses: 0)"


async def test_section_four_follows_the_vets_next_due_date(
    client: httpx.AsyncClient,
) -> None:
    """Lone ET doses of 2026-02-01 (2 months, health-07) for growers born
    2025-12-01 (11 months, not adults). VET-EARLY's vet set the booster for
    2026-03-03: section 4 lists that date. VET-LATE's vet set it for
    2027-01-20: January's booster round will ask, so it is in no section.
    PLAIN's (dose + 28 days, 2026-03-01) is in section 4.

    hfu-08 re-baseline (register Q2: the 240-day catch-up): the doses were
    FMD of 2026-04-01, with the vet's 2026-05-01 and PLAIN's 2026-04-29,
    before; those booster dates are inside November's window now, and a
    grower's lone FMD dose whose booster is before it is over 12 months
    old, an adult's dose that section 4 counts but does not list."""
    script = _load()
    headers, farm_id = await _farm(client)
    early = json_int(
        (await make_kid(client, headers, "VET-EARLY", sex="F", born=date(2025, 12, 1)))["id"]
    )
    late = json_int(
        (await make_kid(client, headers, "VET-LATE", sex="F", born=date(2025, 12, 1)))["id"]
    )
    plain = json_int(
        (await make_kid(client, headers, "PLAIN", sex="F", born=date(2025, 12, 1)))["id"]
    )
    await seed_dose(farm_id, early, ET, date(2026, 2, 1), next_due=date(2026, 3, 3))
    await seed_dose(farm_id, late, ET, date(2026, 2, 1), next_due=date(2027, 1, 20))
    await seed_dose(farm_id, plain, ET, date(2026, 2, 1))

    gaps, printed = await _report(script, farm_id)

    past = {(item.animal_id, item.programme): item for item in gaps.past_boosters}
    assert {pair: item.booster_on for pair, item in past.items()} == {
        (early, ET): date(2026, 3, 3),
        (plain, ET): date(2026, 3, 1),
    }
    assert all(not item.adult and item.age_months == 11 for item in past.values())
    assert (late, ET) not in {(item.animal_id, item.programme) for item in gaps.boosters}
    rows = _section(printed, SECTION_FOUR)
    assert [row.split()[0] for row in rows] == ['tag="PLAIN"', 'tag="VET-EARLY"']
    assert "booster=2026-03-03" in rows[1]


async def test_section_four_counts_only_valid_doses_of_boosted_vaccines(
    client: httpx.AsyncClient,
) -> None:
    """EARLY-ONLY's only ET was given at 5 weeks (more than 14 days before
    its 2-month date since health-07): no valid dose, so section 1 lists
    him, not section 4. EARLY-PLUS has the same early dose and one valid
    dose (2026-02-01): exactly one valid dose, so section 4 lists that one.
    PPR-ONLY's lone PPR dose of 2026-05-20 is never in section 4: PPR has no
    booster. (hfu-08: the early dose was of 2026-03-20 and the valid one of
    2026-06-01 before the 240-day catch-up.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    early_only = json_int(
        (await make_kid(client, headers, "EARLY-ONLY", sex="M", born=GROWER_BORN))["id"]
    )
    early_plus = json_int(
        (await make_kid(client, headers, "EARLY-PLUS", sex="M", born=GROWER_BORN))["id"]
    )
    ppr_only = json_int(
        (await make_kid(client, headers, "PPR-ONLY", sex="M", born=GROWER_BORN))["id"]
    )
    for animal_id in (early_only, early_plus):
        await seed_dose(farm_id, animal_id, ET, date(2026, 1, 14))
    await seed_dose(farm_id, early_plus, ET, date(2026, 2, 1))
    await seed_dose(farm_id, ppr_only, "PPR", date(2026, 5, 20))

    gaps, _printed = await _report(script, farm_id)

    past = {(item.animal_id, item.programme): item for item in gaps.past_boosters}
    assert set(past) == {(early_plus, ET)}
    assert past[(early_plus, ET)].dose_on == date(2026, 2, 1)
    assert past[(early_plus, ET)].booster_on == date(2026, 3, 1)
    assert (early_only, ET) in {(item.animal_id, item.programme) for item in gaps.missed}
    assert not [item for item in gaps.past_boosters if item.programme == "PPR"]


async def test_section_four_leaves_out_animals_off_the_herd_rounds_and_other_farms(
    client: httpx.AsyncClient,
) -> None:
    """A sold grower and a purchase-batch arrival still in quarantine, each
    with a lone ET dose whose booster is long past, are not in section 4:
    neither is round-eligible. A grower of another farm with the same dose
    is in that farm's report only."""
    script = _load()
    headers, farm_id = await _farm(client)
    kept = json_int((await make_kid(client, headers, "KEPT", sex="M", born=GROWER_BORN))["id"])
    sold = json_int((await make_kid(client, headers, "SOLD", sex="M", born=GROWER_BORN))["id"])
    batch_id = await purchase_batch(client, headers, date(2026, 10, 1), count=1)
    other_headers, other_farm = await _farm(client, "beta@farm.in", "Beta Farm")
    neighbour = json_int(
        (await make_kid(client, other_headers, "NEIGHBOUR", sex="M", born=GROWER_BORN))["id"]
    )
    async with get_sessionmaker()() as db:
        (arrival,) = (
            await db.execute(
                text("SELECT id FROM animals WHERE purchase_batch_id = :batch"),
                {"batch": batch_id},
            )
        ).scalars()
        await db.execute(
            text("UPDATE animals SET status = 'SOLD', status_date = :day WHERE id = :sold"),
            {"day": date(2026, 11, 20), "sold": sold},
        )
        await db.commit()
    # hfu-08: booster 2026-03-01, before the 240-day window (2026-06-01 before).
    for animal_id in (kept, sold, int(arrival)):
        await seed_dose(farm_id, animal_id, ET, date(2026, 2, 1))
    await seed_dose(other_farm, neighbour, ET, date(2026, 2, 1))

    gaps, printed = await _report(script, farm_id)
    other, other_printed = await _report(script, other_farm)

    assert {(item.animal_id, item.programme) for item in gaps.past_boosters} == {(kept, ET)}
    assert {(item.animal_id, item.programme) for item in other.past_boosters} == {(neighbour, ET)}
    assert [row.split()[0] for row in _section(printed, SECTION_FOUR)] == ['tag="KEPT"']
    assert [row.split()[0] for row in _section(other_printed, SECTION_FOUR)] == ['tag="NEIGHBOUR"']


async def test_section_four_waits_while_an_open_round_asks_and_names_an_exclusion(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GROW-FMD (no recorded birth date; hfu-08 re-baseline: born 2026-01-01
    and dosed 2026-05-05 before the 240-day catch-up, and a grower with such
    a dose is now an adult, counted but not listed) had a lone FMD dose on
    2026-01-05 (booster 2026-02-02). While an open FMD herd round the farm declared on 1 Nov
    asks him he is not in section 4: that round gives the dose. Excluded
    from it ("Off feed, vet to see"), no round asks: section 4 lists him
    with the exclusion and the 1 March 2027 round. The report changes no
    row. (health-07: Goat Pox, which this used, has no booster, and no
    November herd round asks a vaccine with one, so the round is declared.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int((await make_animal(client, headers, "GROW-FMD", sex="M"))["id"])
    await seed_dose(farm_id, grower, "FMD", date(2026, 1, 5))
    # DOE-STILL keeps the FMD round open after GROW-FMD's exclusion.
    await make_animal(client, headers, "DOE-STILL", date_of_birth="2023-01-15")
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    fmd_round = await declare_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title=FMD_TITLE_TEMPLATE.format(month="November", year=2026),
        snapshot_day=NOV,
        title_args={"year": 2026, "month": "November", "due_date": NOV.isoformat()},
    )

    asked, _printed = await _report(script, farm_id)
    assert (grower, "FMD") not in {(item.animal_id, item.programme) for item in asked.past_boosters}

    await _exclude(client, headers, fmd_round, grower, "Off feed, vet to see")
    before = await _fingerprint()
    gaps, printed = await _report(script, farm_id)
    assert await _fingerprint() == before

    (line,) = [item for item in gaps.past_boosters if item.animal_id == grower]
    assert (line.programme, line.dose_on, line.booster_on) == (
        "FMD",
        date(2026, 1, 5),
        date(2026, 2, 2),
    )
    assert line.excluded is not None and line.excluded.task_id == fmd_round
    assert line.next_round == script["NextHerdRound"](date(2027, 3, 1), "fmd_vaccination_round")
    assert _lines_for(_section(printed, SECTION_FOUR), "GROW-FMD") == [
        'tag="GROW-FMD" bucket=MALE_KIDS programme="FMD" dose=2026-01-05 '
        "booster=2026-02-02 age_months=unknown next_herd_round=2027-03-01 "
        'series=fmd_vaccination_round excluded_from="November 2026" '
        'excluded_series=fmd_vaccination_round excluded_reason="Off feed, vet to see" '
        "age_unknown"
    ]


async def test_section_four_counts_adults_by_animal_and_by_vaccine(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Before any sweep (no round open): DOE-A has lone FMD and ET doses
    and DOE-B a lone FMD dose (Goat Pox has no booster since health-07),
    all with old booster dates; GROW-X a lone ET. The adults are counted,
    not listed: two animals, by vaccine in course order, and the header
    counts their three doses. main() counts every dose and the adults'
    doses among them."""
    script = _load()
    headers, farm_id = await _farm(client)
    doe_a = json_int(
        (await make_animal(client, headers, "DOE-A", date_of_birth="2022-05-01"))["id"]
    )
    doe_b = json_int(
        (await make_animal(client, headers, "DOE-B", date_of_birth="2023-08-01"))["id"]
    )
    grower = json_int((await make_kid(client, headers, "GROW-X", sex="F", born=GROWER_BORN))["id"])
    # hfu-08: booster dates before the 240-day window (DOE-A's ET of
    # 2026-05-02 and FMD of 2026-03-02, and GROW-X's ET of 2026-06-01, before).
    await seed_dose(farm_id, doe_a, ET, date(2026, 1, 2))
    await seed_dose(farm_id, doe_a, "FMD", date(2025, 11, 2))
    await seed_dose(farm_id, doe_b, "FMD", date(2025, 11, 3))
    await seed_dose(farm_id, grower, ET, date(2026, 2, 1))

    gaps, printed = await _report(script, farm_id)

    # health-fu-05 R16: the header counts doses, the adults' among them (DOE-A's
    # FMD and ET, DOE-B's FMD); the closing line counts the two adults.
    assert _header(printed, SECTION_FOUR) == f"  {SECTION_FOUR}: 4 (adult doses: 3)"
    rows = _section(printed, SECTION_FOUR)
    assert rows[0].startswith('tag="GROW-X" ')
    (count,) = rows[1:]
    assert count.startswith("adults: 2 (FMD: 2, Enterotoxaemia (ET): 1), not listed")
    assert "docs/clinical-signoff.md, Q2" in count

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return [gaps]

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", str(farm_id)]) == 0
    captured = capsys.readouterr()
    assert captured.out.rstrip().endswith("past_boosters=4")
    err = " ".join(captured.err.split())
    assert "4 single dose(s) past the booster rounds (section 4)" in err
    assert "Adults' doses among them: 3, counted but not listed" in err
    # hfu-08 re-baseline (register Q2: an unboosted course is boosted at
    # every age): "Ask the vet whether to give the booster now" before.
    assert (
        "Give the booster now (one dose alone does not protect), except to a doe within 14 "
        "days of kidding, before or after it, and record it when given."
    ) in err


# ---------------------------------------------------------------------------
# R2: age_unknown only without any birth date.
# ---------------------------------------------------------------------------
async def test_an_estimated_birth_date_is_a_known_age(client: httpx.AsyncClient) -> None:
    """EST-DOE has only an estimated birth date (2023-04-01): her lone FMD
    line in November's booster round shows her age and adult, not
    age_unknown. NODOB has neither date: age_unknown on both of its lines
    (a section-3 booster and a section-4 past dose), counted in section 4's
    header as no adult's dose, listed line by line."""
    script = _load()
    headers, farm_id = await _farm(client)
    est = json_int(
        (await make_animal(client, headers, "EST-DOE", estimated_dob="2023-04-01"))["id"]
    )
    nodob = json_int((await make_animal(client, headers, "NODOB", sex="M"))["id"])
    await seed_dose(farm_id, est, "FMD", date(2026, 9, 1))
    await seed_dose(farm_id, nodob, "FMD", date(2026, 9, 1))
    await seed_dose(farm_id, nodob, ET, date(2026, 2, 1))

    _gaps, printed = await _report(script, farm_id)

    booster_rows = _section(printed, SECTION_THREE)
    (est_row,) = _lines_for(booster_rows, "EST-DOE")
    assert "age_months=43" in est_row and est_row.endswith(" adult")
    assert "age_unknown" not in est_row
    (nodob_row,) = _lines_for(booster_rows, "NODOB")
    assert "age_months=unknown" in nodob_row and nodob_row.endswith(" age_unknown")
    (past_row,) = _lines_for(_section(printed, SECTION_FOUR), "NODOB")
    assert 'programme="Enterotoxaemia (ET)"' in past_row
    assert "age_months=unknown" in past_row and past_row.endswith(" age_unknown")
    assert _header(printed, SECTION_FOUR) == f"  {SECTION_FOUR}: 1 (adult doses: 0)"


# ---------------------------------------------------------------------------
# R6: one snapshot per farm, through the script's own engine.
# ---------------------------------------------------------------------------
async def test_the_scripts_engine_reads_each_farm_in_one_repeatable_read_snapshot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through _engine_for (the shipped engine, not the app's), each farm
    is read REPEATABLE READ and READ ONLY. A lone ET dose committed for
    LATE-DOSE (booster long past) between section 1 and section 4 of one
    farm's report is seen by neither: section 1 still lists his missing ET
    and section 4 does not list the dose, so the two cannot disagree. The
    next run sees it in section 4 only."""
    script = _load()
    headers, farm_id = await _farm(client)
    _second_headers, second = await _farm(client, "beta@farm.in", "Beta Farm")
    grower = json_int(
        (await make_kid(client, headers, "LATE-DOSE", sex="M", born=GROWER_BORN))["id"]
    )
    seen: list[tuple[int, str, str]] = []
    globals_ = script["farm_gaps"].__globals__
    original_farm_gaps = globals_["farm_gaps"]
    original_past = globals_["past_boosters"]
    committed: list[int] = []

    async def probe(db: Any, farm: int, *args: Any, **kwargs: Any) -> Any:
        row = (
            await db.execute(
                text(
                    "SELECT current_setting('transaction_isolation'), "
                    "current_setting('transaction_read_only')"
                )
            )
        ).one()
        seen.append((farm, str(row[0]), str(row[1])))
        return await original_farm_gaps(db, farm, *args, **kwargs)

    async def commit_between(db: Any, farm: int, *args: Any, **kwargs: Any) -> Any:
        if farm == farm_id and not committed:
            # hfu-08: booster 2026-03-01, before the 240-day window.
            committed.append(await seed_dose(farm_id, grower, ET, date(2026, 2, 1)))
        return await original_past(db, farm, *args, **kwargs)

    monkeypatch.setitem(globals_, "farm_gaps", probe)
    monkeypatch.setitem(globals_, "past_boosters", commit_between)
    engine = script["_engine_for"](get_migration_settings())
    try:
        sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
        reports = await script["report"](
            sessions, farm_ids=[farm_id, second], as_of=FARM_DAY, emit=lambda _line: None
        )
        assert committed
        assert seen == [
            (farm_id, "repeatable read", "on"),
            (second, "repeatable read", "on"),
        ]
        first = reports[0]
        assert (grower, ET) in {(item.animal_id, item.programme) for item in first.missed}
        assert (grower, ET) not in {
            (item.animal_id, item.programme) for item in first.past_boosters
        }

        again, _printed = await _report(script, farm_id, sessions=sessions)
    finally:
        await engine.dispose()
    assert (grower, ET) not in {(item.animal_id, item.programme) for item in again.missed}
    assert (grower, ET) in {(item.animal_id, item.programme) for item in again.past_boosters}


# ---------------------------------------------------------------------------
# R7: a database error while listing the farms is one line.
# ---------------------------------------------------------------------------
async def test_a_schema_error_while_listing_farms_says_the_report_did_not_start(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A database not migrated yet fails the first query with a
    ProgrammingError (a DBAPIError): one 'did not start' line, exit 2, no
    traceback, no farm printed."""
    script = _load()
    _headers, farm_id = await _farm(client)

    async def unmigrated(_db: Any) -> Any:
        raise ProgrammingError(
            "SELECT vaccine_templates.name", {}, Exception('relation "x" does not exist')
        )

    monkeypatch.setitem(script["report"].__globals__, "load_course", unmigrated)

    assert await asyncio.to_thread(script["main"], ["--farm-id", str(farm_id)]) == 2

    captured = capsys.readouterr()
    assert "Vaccination gap report did not start:" in captured.err
    assert "stopped after" not in captured.err
    assert "Traceback" not in captured.err
    assert "farm=" not in captured.out


@pytest.mark.parametrize("argv", [["--farm-id", "7", "--farm-id", "2147483648"], ["--farm-id", ""]])
def test_any_out_of_range_farm_id_is_refused(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    parse = _load()["_parse_args"]
    with pytest.raises(SystemExit) as refused:
        parse(argv)
    assert refused.value.code == 2
    assert "--farm-id" in capsys.readouterr().err
    assert parse(["--farm-id", "1", "--farm-id", "2147483647"]).farm_ids == [1, 2147483647]
    assert parse(["--all-farms"]).farm_ids is None


# ---------------------------------------------------------------------------
# The checklist and the upgrade notes.
# ---------------------------------------------------------------------------
def _squash(value: str) -> str:
    return " ".join(value.split())


def _markdown_section(path: Path, heading: str) -> str:
    """``heading``'s body, up to the next heading of the same or a higher level."""
    lines = path.read_text(encoding="utf-8").splitlines()
    start = lines.index(heading)
    depth = len(heading.split(" ", 1)[0])
    end = len(lines)
    for index in range(start + 1, len(lines)):
        marker = lines[index].split(" ", 1)[0]
        if marker and set(marker) == {"#"} and len(marker) <= depth:
            end = index
            break
    return "\n".join(lines[start + 1 : end])


def _step_three(flat: str) -> str:
    start = flat.index("It prints four lists for the farm")
    # Up to step 4, whatever its heading: duties-05 retitled it once the
    # tablet stopped offering "Done" on vaccination duties.
    end = flat.index("4. **", start)
    return flat[start:end]


def test_the_checklist_step_three_says_what_to_do_with_each_new_kind_of_line() -> None:
    flat = _squash(
        _markdown_section(
            REPO_ROOT / "docs" / "field-workflows.md", "## Going live with health records"
        )
    )
    step = _step_three(flat)
    for sentence in (
        "A line with `excluded_from=` was excluded on purpose: do not add it to another "
        "round; ask the vet.",
        "Adding an animal to a kids' first vaccinations round asks it for every vaccine of "
        "that round it has no record of (FMD, PPR and Goat Pox at 4 months), not only the "
        "line's vaccine.",
        "An adult line waits for `next_herd_round=` unless the vet says otherwise.",
        "`next_sweep=True` means the next cadence sweep issues that herd round today",
        "the animal was excluded, or the booster round was skipped",
        # hfu-08 re-baseline (register Q2): "ask the vet whether to give the
        # booster now" before.
        "give the booster now (one dose alone does not protect), except to a doe within 14 "
        "days of kidding, before or after it, and record it when given",
        "**First doses due this month or next, and the round that asks**",
        "**Single doses past the booster rounds**",
    ):
        assert sentence in step, sentence
    # The old blanket instruction offered the kids' round to every line.
    assert "For each line, do one of these" not in step
    assert "The next sweep's kids' rounds will list" not in flat
    assert "three lists" not in step


def test_the_upgrade_notes_and_the_script_agree_on_the_growers_age() -> None:
    notes = _squash((REPO_ROOT / "docs" / "deployment.md").read_text(encoding="utf-8"))
    source = _squash((SCRIPTS / "report_vaccination_gaps.py").read_text(encoding="utf-8"))
    # health-07: the 4-month course (ET at 2 months); hfu-08 re-baseline
    # (register Q6): plus the 240-day catch-up (8 and 6 months old before).
    for text_ in (notes, source):
        assert "up to about 12 months old (about 10 for ET" in text_
        assert "up to about 8 months old with" not in text_
        assert "up to about 8 months old)" not in text_
    assert "Single doses past the booster rounds" in notes


def test_the_missed_lines_note_never_offers_a_round_to_every_line() -> None:
    """main()'s note for section 1 no longer says to add any missed line to
    this month's kids' round; it scopes add_to= to a grower's or kid's line
    and says an adult line waits, and a separate note says an excluded line
    stays as it is."""
    source = _squash((SCRIPTS / "report_vaccination_gaps.py").read_text(encoding="utf-8"))
    assert (
        "or add the animal with a \" \"reason to this month's kids' first-vaccinations round"
        not in source
    )
    assert "or add the animal with a reason to this month's kids' first-vaccinations" not in source
    main_source = source[source.index("def main(") :]
    assert "A line marked adult waits for its next_herd_round" in main_source.replace('" "', "")
    assert "do not add it to another round" in main_source.replace('" "', "")


# ---------------------------------------------------------------------------
# Verification round 2: the remediation (closed rounds, the other vaccines of
# the kids' round) and the edges round 1 left open.
# ---------------------------------------------------------------------------
_OPEN_ASKS = text(
    """
    SELECT g.task_id FROM health_round_targets AS g
    JOIN tasks AS t ON t.id = g.task_id AND t.farm_id = g.farm_id
    JOIN health_rounds AS r ON r.task_id = g.task_id
    WHERE g.animal_id = :animal
      AND t.status = 'PENDING'
      AND t.animal_id IS NULL AND t.purchase_batch_id IS NULL
      AND r.required_components @> CAST(:component AS jsonb)
      AND NOT EXISTS (
          SELECT 1 FROM health_round_exclusions AS x
          WHERE x.task_id = g.task_id AND x.animal_id = g.animal_id
      )
      AND NOT EXISTS (
          SELECT 1 FROM health_round_coverage AS c
          WHERE c.task_id = g.task_id AND c.animal_id = g.animal_id
            AND c.component = :name
      )
    ORDER BY g.task_id
    """
)


async def _rounds_asking(animal_id: int, component: str) -> list[int]:
    """An independent read of the open rounds that still ask the animal for
    ``component`` (not the script's or the service's expressions)."""
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            _OPEN_ASKS,
            {"animal": animal_id, "component": f'["{component}"]', "name": component},
        )
        return [int(task_id) for task_id in rows.scalars()]


def _offered(gaps: Any, animal_id: int) -> dict[str, Any]:
    """The animal's section-1 lines by vaccine."""
    return {item.programme: item for item in gaps.missed if item.animal_id == animal_id}


async def test_r2_a_skipped_rounds_exclusion_holds_back_the_kids_round_that_would_ask_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read on 2026-11-02 (hfu-08: born 2026-02-10 and read on 2026-11-25
    before the 240-day catch-up). Both remediation fixes at once: GROW-COUGH
    (born 2025-11-03, nothing
    recorded) is excluded from the November PPR herd round with a Telugu
    reason that holds quotes, and the owner then skips that round (DOE-STILL
    kept it open). The 4-month kids' round (FMD, PPR, Goat Pox) and the
    2-month ET round are open and do not list him.

    * His PPR line names the skipped round's exclusion, reason intact, and
      offers nothing.
    * His FMD line offers no round either: the 4-month round would ask him
      for PPR. It names the PPR exclusion with excluded_vaccine="PPR".
    * His ET line still offers the 2-month round, and following it asks for
      ET only.
    No other open round asks him for PPR, so nothing but the report stands
    between the owner and a PPR dose against the exclusion."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-COUGH", sex="M", born=HELD_GROWER_BORN))["id"]
    )
    await make_animal(client, headers, "DOE-STILL", date_of_birth="2023-01-15")
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, NOV_1ST)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, NOV_2ND)
    ppr_round = await _herd_round(farm_id, "ppr_first_round")
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, FOUR_MONTH)
    et_round = await _young_stock_round(farm_id, FIRST_DOSE, [ET])
    reason = 'దగ్గు ఉంది, "డాక్టర్" చూడాలి'
    await _exclude(client, headers, ppr_round, grower, reason)
    skipped = await client.post(
        f"/api/tasks/{ppr_round}/skip",
        json={"reason": "PPR vaccine not delivered"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    assert await _rounds_asking(grower, "PPR") == []

    gaps, printed = await _report(script, farm_id, as_of=NOV_2ND)

    lines = _offered(gaps, grower)
    assert set(lines) == {"FMD", "PPR", ET}  # the Goat Pox herd round asks for Goat Pox
    ppr, fmd, et = lines["PPR"], lines["FMD"], lines[ET]
    assert ppr.add_to is None and ppr.excluded is not None
    assert (ppr.excluded.task_id, ppr.excluded.reason, ppr.excluded.programme) == (
        ppr_round,
        reason,
        "PPR",
    )
    assert fmd.add_to is None, "the FMD line offers the 4-month round, which asks for PPR"
    assert fmd.excluded is not None
    assert (fmd.excluded.task_id, fmd.excluded.programme) == (ppr_round, "PPR")
    assert (et.add_to, et.excluded) == (NOV, None)

    rows = _lines_for(_section(printed, SECTION_ONE), "GROW-COUGH")
    quoted = '"దగ్గు ఉంది, \\"డాక్టర్\\" చూడాలి"'
    (ppr_row,) = [row for row in rows if 'programme="PPR"' in row]
    assert (
        'excluded_from="November 2026" excluded_series=ppr_first_round '
        f"excluded_reason={quoted}" in ppr_row
    ), ppr_row
    assert "add_to=" not in ppr_row and "excluded_vaccine=" not in ppr_row
    (fmd_row,) = [row for row in rows if 'programme="FMD"' in row]
    assert "add_to=" not in fmd_row, fmd_row
    assert fmd_row.endswith(
        f'excluded_from="November 2026" excluded_series=ppr_first_round '
        f'excluded_reason={quoted} excluded_vaccine="PPR"'
    ), fmd_row
    (et_row,) = [row for row in rows if f'programme="{ET}"' in row]
    assert 'add_to="November 2026"' in et_row and "excluded_from=" not in et_row

    offering = {item.programme for item in gaps.missed if item.animal_id == grower and item.add_to}
    assert offering == {ET}
    components, row = await _add_to_round(client, headers, et_round, grower)
    assert components == [ET]
    assert "PPR" not in components
    assert await _rounds_asking(grower, "PPR") == []
    # The 4-month round, which every offered line avoided, still does not list him.
    progress = await client.get(f"/api/health/rounds/{four_month}", headers=headers)
    assert grower not in {target["animal_id"] for target in progress.json()["targets"]}
    assert row["animal_id"] == grower


async def test_r2_last_months_kids_round_exclusion_still_holds_the_grower_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GROW-OCT (born 2025-11-03, 4-month date 2026-03-03) is in October's
    4-month kids' round and is excluded from it on 2026-10-05, 'Sick, vet to
    see'; being its only member, the exclusion closes the round (DONE). By
    2 November he is past the catch-up (from 2026-03-06): November's
    4-month round (open for KID-JUL) does not list him, and no round asks him
    for FMD. October's round is due on or after catch_up_from, so his FMD
    line names it (series=young_stock_first_dose_round, the month October)
    and offers no round to add him to. (hfu-08: born 2026-02-15 and read on
    2026-11-25 before the 240-day catch-up; on 25 November he would be an
    adult now, whose lines are never offered a round.)

    dated-repeats-and-young-stock-guards re-baseline (H08-GAP): October is a
    worm-check month, whose 4-month round is given from the 10th, so it is
    issued, and he is excluded, on 2026-10-10 (2026-10-05 before)."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-OCT", sex="M", born=HELD_GROWER_BORN))["id"]
    )
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, date(2026, 10, 10))
    await run_ensure(farm_id)
    october = await _young_stock_round(farm_id, FIRST_DOSE, FOUR_MONTH)
    await _exclude(client, headers, october, grower, "Sick, vet to see")
    (closed,) = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE)
        if task.id == october and components_of(task) == FOUR_MONTH
    ]
    assert closed.status == "DONE"

    freeze_business_date(monkeypatch, NOV_2ND)
    await run_ensure(farm_id)
    november = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == FOUR_MONTH and task.id != october
    ]
    assert [task.status for task in november] == ["PENDING"]
    assert await _rounds_asking(grower, "FMD") == []

    gaps, printed = await _report(script, farm_id, as_of=NOV_2ND)

    fmd = _offered(gaps, grower)["FMD"]
    assert fmd.add_to is None, (
        "the FMD line offers November's 4-month round to a grower the vet left out of "
        "October's (the round closed when he was excluded)"
    )
    assert fmd.excluded is not None
    assert (fmd.excluded.task_id, fmd.excluded.month, fmd.excluded.series) == (
        october,
        date(2026, 10, 1),
        FIRST_DOSE,
    )
    (row,) = [
        line
        for line in _lines_for(_section(printed, SECTION_ONE), "GROW-OCT")
        if 'programme="FMD"' in line
    ]
    assert (
        f'excluded_from="October 2026" excluded_series={FIRST_DOSE} '
        'excluded_reason="Sick, vet to see"'
    ) in row
    assert "add_to=" not in row
    assert all(item.add_to is None for item in gaps.missed if item.animal_id == grower)


async def test_r2_next_sweep_true_means_the_sweep_issues_the_herd_round_today(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R3's checklist clause, end to end. Before November's first sweep,
    DOE-PPR's missing PPR (the farm has no PPR round yet) names today:
    next_herd_round=2026-11-25 next_sweep=True. The sweep then issues the
    herd round, due today, asking her: the line leaves the report.
    health-07 re-baseline: GROW-PX's lone Goat Pox dose of 2026-05-05 is the
    whole course (live Goat Pox has no booster, register Q3), so it is in no
    section, and the Goat Pox round the sweep issues credits it. (hfu-08:
    GROW-PX is born 2025-10-01, so the dose was given at 7 months; born
    2026-01-01 before, it would be a dose under 6 months, which a herd round
    credits only until 7 months of age, register Q1, and the round would ask
    him again.)

    herd-vaccines-01-cadence re-baseline: no anniversary PPR round. The
    farm has had no 15 December round, so the round today's sweep issues is
    its first PPR round, at a session: the case is read on 15 November
    (NOV_15TH), and the sweep issues the first PPR and Goat Pox rounds due
    that day."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-PX", sex="M", born=date(2025, 10, 1)))["id"]
    )
    doe = json_int(
        (await make_animal(client, headers, "DOE-PPR", date_of_birth="2023-02-01"))["id"]
    )
    await seed_dose(farm_id, grower, "Goat Pox", date(2026, 5, 5))
    freeze_business_date(monkeypatch, NOV_15TH)

    before, printed = await _report(script, farm_id, as_of=NOV_15TH)

    assert grower not in {item.animal_id for item in before.past_boosters}
    assert _lines_for(_section(printed, SECTION_FOUR), "GROW-PX") == []
    doe_ppr = _offered(before, doe)["PPR"]
    assert doe_ppr.next_round == script["NextHerdRound"](
        NOV_15TH, "ppr_first_round", next_sweep=True
    )

    await run_ensure(farm_id)
    pox_round = await _herd_round(farm_id, "goat_pox_first_round")
    ppr_round = await _herd_round(farm_id, "ppr_first_round")
    rounds = {task.id: task for task in await herd_rounds(farm_id, "goat_pox_first_round")}
    rounds.update({task.id: task for task in await herd_rounds(farm_id, "ppr_first_round")})
    assert {task.due_date for task in rounds.values()} == {NOV_15TH}
    assert await _rounds_asking(grower, "Goat Pox") == []
    assert pox_round in rounds
    assert await _rounds_asking(doe, "PPR") == [ppr_round]

    after, _printed = await _report(script, farm_id, as_of=NOV_15TH)
    assert grower not in {item.animal_id for item in after.past_boosters}
    assert "PPR" not in _offered(after, doe)


async def test_r2_the_d2_grower_through_the_api_until_the_vet_gives_the_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """D2's scenario, recorded through the health form: GROW-ET (born
    2025-12-01) had ET on 2026-01-25 (booster 2026-02-22, 28 days; hfu-08:
    born 2026-01-01 and dosed 2026-05-05 before the 240-day catch-up). After November's
    sweep no round on the board asks him for ET (an independent read of the
    rounds), and he is in section 4 only. main() counts him. The vet gives
    the booster on 2026-11-25 and it is recorded: he leaves every section."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-ET", sex="M", born=date(2025, 12, 1)))["id"]
    )
    await make_animal(client, headers, "DOE-HERD", date_of_birth="2022-06-01")
    await _record_dose(client, headers, grower, ET, date(2026, 1, 25))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    assert await _rounds_asking(grower, ET) == []

    gaps, printed = await _report(script, farm_id)

    def et_lines(report: Any) -> dict[str, list[Any]]:
        return {
            name: [item for item in items if (item.animal_id, item.programme) == (grower, ET)]
            for name, items in (
                ("missed", report.missed),
                ("first_doses", report.first_doses),
                ("boosters", report.boosters),
                ("past", report.past_boosters),
            )
        }

    found = et_lines(gaps)
    assert (len(found["missed"]), len(found["first_doses"]), len(found["boosters"])) == (0, 0, 0)
    (past,) = found["past"]
    assert (past.dose_on, past.booster_on, past.age_months, past.adult, past.excluded) == (
        date(2026, 1, 25),
        date(2026, 2, 22),
        11,
        False,
        None,
    )
    assert _lines_for(_section(printed, SECTION_FOUR), "GROW-ET") == [
        'tag="GROW-ET" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-01-25 '
        "booster=2026-02-22 age_months=11 next_herd_round=2027-05-01 "
        "series=et_hs_premonsoon_round"
    ]

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return [gaps]

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", str(farm_id)]) == 0
    captured = capsys.readouterr()
    assert "past_boosters=1" in captured.out
    assert "1 single dose(s) past the booster rounds (section 4)" in " ".join(captured.err.split())

    await _record_dose(client, headers, grower, ET, FARM_DAY)
    after, _printed = await _report(script, farm_id)
    assert et_lines(after) == {"missed": [], "first_doses": [], "boosters": [], "past": []}


async def test_r2_the_adult_rule_starts_the_day_after_twelve_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """YEAR-OLD is exactly 12 months old on 2026-11-25 (born 2025-11-25):
    not an adult, so its ET line offers November's 2-month round. OVER-YEAR
    (born 2025-11-24) is an adult: no add_to, flagged adult, and counted in
    the header. Following YEAR-OLD's ET add_to, the 2-month round asks it
    for ET only.

    hfu-08 re-baseline (register Q2: the 240-day catch-up): their 4-month
    dates (24 and 25 March 2026) are inside November's window, so November's
    4-month round lists both and only their ET lines are section 1's.
    Before, their FMD lines were too, and following YEAR-OLD's FMD add_to
    put it in the 4-month round, which asked for PPR and Goat Pox with the
    herd rounds' marker."""
    script = _load()
    headers, farm_id = await _farm(client)
    year_old = json_int(
        (await make_animal(client, headers, "YEAR-OLD", date_of_birth="2025-11-25"))["id"]
    )
    over = json_int(
        (await make_animal(client, headers, "OVER-YEAR", date_of_birth="2025-11-24"))["id"]
    )
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, FOUR_MONTH)
    et_round = await _young_stock_round(farm_id, FIRST_DOSE, [ET])
    progress = await client.get(f"/api/health/rounds/{four_month}", headers=headers)
    assert {year_old, over} <= {target["animal_id"] for target in progress.json()["targets"]}

    gaps, printed = await _report(script, farm_id)

    young = _offered(gaps, year_old)
    old = _offered(gaps, over)
    assert set(young) == set(old) == {ET}
    assert all((item.adult, item.add_to) == (False, NOV) for item in young.values())
    assert all((item.adult, item.add_to) == (True, None) for item in old.values())
    rows = _section(printed, SECTION_ONE)
    assert all(row.endswith(" adult") for row in _lines_for(rows, "OVER-YEAR"))
    assert not [row for row in _lines_for(rows, "YEAR-OLD") if row.endswith(" adult")]
    assert [row.split()[0] for row in rows] == ['tag="YEAR-OLD"', 'tag="OVER-YEAR"']
    assert _header(printed, SECTION_ONE) == f"  {SECTION_ONE}: 2 (adults: 1)"

    components, row = await _add_to_round(client, headers, et_round, year_old)
    asked = {name for name in components if name not in row["covered_components"]}
    assert asked == {ET}
