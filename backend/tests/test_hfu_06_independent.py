"""hfu-06 independent verification: the go-live vaccination gap report.

backend/scripts/report_vaccination_gaps.py must tell the owner, read-only,
what the duty board will miss (section 1), repeat (section 2) or boost
(section 3) on a farm that has only just started recording doses. These
cases aim at what the implementer's own file does not pin:

* the report agrees with what the sweep really put on the board, across a
  year of birth dates and on both edges of each cohort window;
* the checklist's remedies done the way the checklist says, AFTER the first
  sweep: a dose backdated through the health form, an animal registered
  late; the report must not promise a round that does not list the animal;
* rounds left over from an earlier month: a pending one still asks, a
  skipped one does not;
* farm scope (two farms, one swept), each farm's own business date, repeat
  runs, and the real command-line path on a read-only connection;
* the documents' links resolve and the diagnostic still runs.

Farm dates are pinned (2026-11-25 unless stated; the November window runs
2026-03-06 to 2026-11-08, December's 2026-04-05 to 2026-12-08) and lie in the
past, so health events can be recorded through the API.

hfu-08 re-baseline (register Q2 and Q6: the catch-up is 240 days, not 120):
the windows above opened on 2026-07-04 and 2026-08-03 before, and every birth
or dose date that sat on a window's first days moved back four months with
it. A grower past the 4-month vaccines' catch-up is now about 12 months old.

health-07 re-baseline (register H07-VALUES, Q6): ET is first given at 2
months, FMD, PPR and Goat Pox at 4; FMD and ET are boosted 28 days later,
Goat Pox never; a live dose counts from 7 days before its age.

herd-vaccines-01-cadence re-baseline: there is no November Goat Pox round
and no anniversary PPR round. A farm with no 15 December round yet gets its
first PPR and Goat Pox rounds at a session (the 1st or 15th; none from
17 November to 14 December, when the 15 December round is 28 days away or
less), so the cases whose herd rounds ask in November are swept on
15 November (NOV_15) and read on 25 November.
"""

import asyncio
import os
import re
import runpy
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.config import get_migration_settings
from app.db import get_sessionmaker
from app.models import Farm, HealthRoundTarget, Task
from app.services.health import OWED_DOSE_SESSION_ROUND_KEY
from app.services.young_stock import COHORT_CATCH_UP_DAYS, cohort_window
from app.utils import add_months

from .conftest import TEST_URL, owner_with_farm
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    purchase_batch,
    run_ensure,
)
from .test_young_stock_course import BOOSTER, ET, FIRST_DOSE, components_of, make_kid, seed_dose
from .type_helpers import Headers, json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "backend" / "scripts"
_SCRIPT = str(SCRIPTS / "report_vaccination_gaps.py")

FARM_DAY = date(2026, 11, 25)
NOV = date(2026, 11, 1)
DEC = date(2026, 12, 1)
# herd-vaccines-01-cadence: the November session that issues a farm's first
# PPR and Goat Pox rounds (25 November is too close to the 15 December round).
NOV_15 = date(2026, 11, 15)
COURSE = ("FMD", "PPR", "Goat Pox", ET)
FOUR_MONTH = ["FMD", "PPR", "Goat Pox"]


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="report_vaccination_gaps_independent")


async def _report(
    script: dict[str, Any], farm_id: int, *, as_of: date = FARM_DAY
) -> tuple[Any, list[str]]:
    printed: list[str] = []
    emit: Callable[[str], None] = printed.append
    (gaps,) = await script["report"](get_sessionmaker(), farm_ids=[farm_id], as_of=as_of, emit=emit)
    return gaps, printed


async def _farm(
    client: httpx.AsyncClient, email: str = "owner@farm.in", name: str = "Alpha Farm"
) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email, name)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


def _pairs(items: Any) -> set[tuple[int, str]]:
    return {(item.animal_id, item.programme) for item in items}


def _lines_for(printed: list[str], tag: str) -> list[str]:
    return [line.strip() for line in printed if f'tag="{tag}"' in line]


async def _round(farm_id: int, title_key: str, components: list[str]) -> Task | None:
    found = [
        task for task in await herd_rounds(farm_id, title_key) if components_of(task) == components
    ]
    assert len(found) <= 1
    return found[0] if found else None


async def _targets(task_id: int) -> set[int]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundTarget.animal_id).where(HealthRoundTarget.task_id == task_id)
            )
        ).scalars()
        return {int(animal_id) for animal_id in rows}


_ASKED = text(
    """
    SELECT t.task_id
    FROM health_round_targets AS t
    JOIN health_rounds AS r ON r.task_id = t.task_id
    JOIN tasks AS k ON k.id = t.task_id
    WHERE t.animal_id = :animal
      AND k.farm_id = :farm
      AND k.status = 'PENDING'
      AND r.required_components ? :programme
      AND NOT EXISTS (
          SELECT 1 FROM health_round_exclusions AS e
          WHERE e.task_id = t.task_id AND e.animal_id = t.animal_id
      )
      AND NOT EXISTS (
          SELECT 1 FROM health_round_coverage AS c
          WHERE c.task_id = t.task_id AND c.animal_id = t.animal_id
            AND c.component = :programme
      )
      -- herd-round-deferrals-and-spacing: a unit the round deferred is
      -- settled; the round no longer asks it (it is owed elsewhere).
      AND NOT EXISTS (
          SELECT 1 FROM vaccine_deferrals AS d
          WHERE d.task_id = t.task_id AND d.animal_id = t.animal_id
            AND d.programme = :programme
      )
    """
)
# herd-round-deferrals-and-spacing: the reasons the farm's herd rounds
# deferred the animal's programme for (owed at a 1st or 15th session).
_DEFERRED = text(
    """
    SELECT d.reason
    FROM vaccine_deferrals AS d
    JOIN tasks AS k ON k.id = d.task_id
    WHERE d.animal_id = :animal AND k.farm_id = :farm AND d.programme = :programme
      AND k.animal_id IS NULL AND k.purchase_batch_id IS NULL
    """
)


async def _deferred_reasons(farm_id: int, animal_id: int, programme: str) -> set[str]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                _DEFERRED, {"animal": animal_id, "farm": farm_id, "programme": programme}
            )
        ).scalars()
        return {str(reason) for reason in rows}


async def _asking_rounds(farm_id: int, animal_id: int, programme: str) -> list[int]:
    """The open herd rounds that list the animal and still ask it for the
    programme, read straight from the round tables (not the report's clause)."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(_ASKED, {"animal": animal_id, "farm": farm_id, "programme": programme})
        ).scalars()
        return [int(task_id) for task_id in rows]


async def _record_dose(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str, on: date
) -> None:
    """A dose given before the app, recorded on the health form with its real date."""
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


# ---------------------------------------------------------------------------
# The spec scenario through the health form.
# ---------------------------------------------------------------------------
async def test_the_spec_grower_and_its_remedy_through_the_health_form(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-11-25: a male born 2025-12-10 (2026-02-10 before hfu-08's 240-day
    catch-up) with no ET is in section 1 with the 1 May 2027 ET + HS round,
    and no open round asks him for ET. Recorded on the health form with its
    real date (the checklist's first remedy, done BEFORE the sweep as step 1
    says), the dose takes him off section 1."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "SPEC-ET", sex="M", born=date(2025, 12, 10)))["id"]
    )
    dosed = json_int(
        (await make_kid(client, headers, "SPEC-DOSED", sex="M", born=date(2025, 12, 10)))["id"]
    )
    await _record_dose(client, headers, dosed, ET, date(2026, 6, 12))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, printed = await _report(script, farm_id)

    missed = {(item.animal_id, item.programme): item for item in gaps.missed}
    assert (grower, ET) in missed
    assert missed[(grower, ET)].next_round.on == date(2027, 5, 1)
    assert missed[(grower, ET)].next_round.title_key == "et_hs_premonsoon_round"
    assert await _asking_rounds(farm_id, grower, ET) == []
    assert (dosed, ET) not in missed
    assert any(
        "next_herd_round=2027-05-01 series=et_hs_premonsoon_round" in line
        for line in _lines_for(printed, "SPEC-ET")
    )
    # The recorded dose is its only ET dose: its booster (2026-07-10, 28
    # days) is in November's window and the November booster round lists him.
    (booster,) = [item for item in gaps.boosters if item.animal_id == dosed]
    assert (booster.programme, booster.booster_on, booster.round_month) == (
        ET,
        date(2026, 7, 10),
        NOV,
    )
    et_booster = await _round(farm_id, BOOSTER, [ET])
    assert et_booster is not None and dosed in await _targets(et_booster.id)


# ---------------------------------------------------------------------------
# The report agrees with the board the sweep built.
# ---------------------------------------------------------------------------
async def test_the_report_agrees_with_the_board_across_a_year_of_birth_dates(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kids born every 5 days from 2025-07-01 to 2026-10-31 (hfu-08: from
    2025-11-01 before, so that the 240-day catch-up still has kids on both
    sides of each window), all registered before the first sweep, none with
    a dose. After the sweep, for each kid and course programme:

    * section 1 lists it exactly when no open round asks for the dose and no
      later kids' round can (first-dose date before the November window);
    * section 2 lists it exactly when its first-dose date is in November's
      or December's window, and a November line is asked by an open round;
    * every pair is asked now, listed in section 1, or due in December's
      round (section 2, round=December) -- none falls through.
    """
    script = _load()
    headers, farm_id = await _farm(client)
    born = date(2025, 7, 1)
    kids: dict[int, date] = {}
    index = 0
    while born <= date(2026, 10, 31):
        kid = await make_kid(client, headers, f"Y-{index:03d}", sex="F", born=born)
        kids[json_int(kid["id"])] = born
        born += timedelta(days=5)
        index += 1
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, _printed = await _report(script, farm_id)

    missed = _pairs(gaps.missed)
    due = {(item.animal_id, item.programme): item for item in gaps.first_doses}
    nov_start, nov_end = date(2026, 3, 6), date(2026, 11, 8)
    dec_start, dec_end = date(2026, 4, 5), date(2026, 12, 8)
    assert (nov_start, nov_end) == cohort_window(NOV)
    assert (dec_start, dec_end) == cohort_window(DEC)
    for animal_id, birth in kids.items():
        for programme in COURSE:
            age = 2 if programme == ET else 4
            first = add_months(birth, age)
            asked = await _asking_rounds(farm_id, animal_id, programme)
            pair = (animal_id, programme)
            context = (birth, programme, first, asked)
            assert (pair in missed) == (first < nov_start and not asked), context
            in_window = nov_start <= first <= nov_end or dec_start <= first <= dec_end
            assert (pair in due) == in_window, context
            if pair in due and due[pair].round_month == NOV:
                assert asked, context
            if pair in due and due[pair].round_month == DEC:
                # herd-round-deferrals-and-spacing re-baseline: a kid November's
                # ET round still asks has its November FMD deferred (FMD waits 7
                # days after an ET ask, CAL-FMD): owed at a 1st or 15th session,
                # the report shows it as a gap for December's round until that
                # owed round is issued (its docstring).
                deferred = await _deferred_reasons(farm_id, animal_id, programme)
                assert nov_end < first <= dec_end or (
                    programme == "FMD" and deferred == {"FMD_CLOSTRIDIAL_SPACING"}
                ), (*context, deferred)
            if first <= dec_end:
                assert asked or pair in missed or (pair in due and due[pair].round_month == DEC), (
                    context
                )


async def test_window_edges_match_the_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ET (2 months since health-07) on each edge: first dose 2026-03-05 is
    section 1 and in no ET round; 2026-03-06 is November's (section 2) and
    the November ET round lists it; 2026-11-08 is still November's;
    2026-11-09 is December's; 2026-12-08 is December's last day; 2026-12-09
    is in neither window and in no section. (hfu-08: the first two were
    2026-07-03 and 2026-07-04 before the 240-day catch-up.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    births = {
        "E-0305": date(2026, 1, 5),
        "E-0306": date(2026, 1, 6),
        "E-1108": date(2026, 9, 8),
        "E-1109": date(2026, 9, 9),
        "E-1208": date(2026, 10, 8),
        "E-1209": date(2026, 10, 9),
    }
    ids = {
        tag: json_int((await make_kid(client, headers, tag, sex="M", born=born))["id"])
        for tag, born in births.items()
    }
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, _printed = await _report(script, farm_id)

    et_round = await _round(farm_id, FIRST_DOSE, [ET])
    assert et_round is not None
    listed = await _targets(et_round.id)
    missed = _pairs(gaps.missed)
    due = {item.animal_id: item for item in gaps.first_doses if item.programme == ET}
    assert (ids["E-0305"], ET) in missed and ids["E-0305"] not in listed
    assert ids["E-0305"] not in due
    assert (ids["E-0306"], ET) not in missed and ids["E-0306"] in listed
    assert due[ids["E-0306"]].round_month == NOV
    assert ids["E-1108"] in listed and due[ids["E-1108"]].round_month == NOV
    assert ids["E-1109"] not in listed and due[ids["E-1109"]].round_month == DEC
    assert due[ids["E-1208"]].round_month == DEC
    assert ids["E-1209"] not in due and (ids["E-1209"], ET) not in missed


async def test_booster_edges_match_the_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Section 3 against November's FMD booster round, for adults with one
    FMD dose (booster 28 days on): booster 2026-03-06 and 2026-11-08 are
    November's and listed; 2026-03-05 is in no window; 2026-11-09 and
    2026-12-08 are December's; 2026-12-09 is in neither. A second valid dose
    or an early invalid one is counted as the course counts it. (hfu-08:
    the first two were 2026-07-04 and 2026-07-03 before the 240-day
    catch-up.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    doses = {
        "B-0305": date(2026, 2, 5),
        "B-0306": date(2026, 2, 6),
        "B-1108": date(2026, 10, 11),
        "B-1109": date(2026, 10, 12),
        "B-1208": date(2026, 11, 10),
        "B-1209": date(2026, 11, 11),
    }
    ids: dict[str, int] = {}
    for tag, on in doses.items():
        ids[tag] = json_int(
            (await make_animal(client, headers, tag, date_of_birth="2023-01-15"))["id"]
        )
        await seed_dose(farm_id, ids[tag], "FMD", on)
    twice = json_int(
        (await make_animal(client, headers, "B-TWICE", date_of_birth="2023-01-15"))["id"]
    )
    await seed_dose(farm_id, twice, "FMD", date(2026, 3, 5))
    await seed_dose(farm_id, twice, "FMD", date(2026, 10, 1))
    # A dose at 2 months (more than 14 days before the 4-month age) is no
    # course dose, so the October dose is this kid's only valid one.
    early = json_int(
        (await make_kid(client, headers, "B-EARLY", sex="F", born=date(2026, 3, 1)))["id"]
    )
    await seed_dose(farm_id, early, "FMD", date(2026, 5, 1))
    await seed_dose(farm_id, early, "FMD", date(2026, 10, 1))
    # herd-round-deferrals-and-spacing re-baseline: her ET course is on record,
    # so no kids' ET round asks her ET while November's booster round asks her
    # FMD booster (the one deferral rule holds FMD 7 days after an ET ask).
    # dated-repeats-and-young-stock-guards re-baseline: the course's second
    # dose carries the vet's yearly date. Without it her farm-protocol ET
    # repeat (a young female's, 4 months on: 1 September, register
    # KNOWN-GAP) is on November's booster-and-repeat round, and a kid listed
    # for ET in a month gets its FMD the next month (Q6): December's.
    await seed_dose(farm_id, early, ET, date(2026, 4, 30))
    await seed_dose(farm_id, early, ET, date(2026, 5, 28), next_due=date(2027, 5, 28))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, _printed = await _report(script, farm_id)

    fmd = {item.animal_id: item for item in gaps.boosters if item.programme == "FMD"}
    november = await _round(farm_id, BOOSTER, ["FMD"])
    assert november is not None
    listed = await _targets(november.id)
    assert ids["B-0305"] not in fmd and ids["B-0305"] not in listed
    for tag in ("B-0306", "B-1108"):
        assert fmd[ids[tag]].round_month == NOV, tag
        assert ids[tag] in listed, tag
    for tag in ("B-1109", "B-1208"):
        assert fmd[ids[tag]].round_month == DEC, tag
        assert ids[tag] not in listed, tag
    assert ids["B-1209"] not in fmd
    assert fmd[ids["B-0306"]].booster_on == date(2026, 3, 6)
    assert fmd[ids["B-0306"]].adult
    assert twice not in fmd
    assert fmd[early].dose_on == date(2026, 10, 1) and fmd[early].round_month == NOV
    assert not fmd[early].adult
    assert early in listed


# ---------------------------------------------------------------------------
# The checklist's remedies done after the first sweep, as it says.
# ---------------------------------------------------------------------------
async def test_an_off_app_first_dose_recorded_after_the_sweep_is_not_asked_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D2's remedy, done as the checklist says (after the sweep): a kid born
    2026-06-20 is in November's 4-month round and section 2. Its FMD given
    off-app on 2026-10-25, recorded now, is credited in the round, the kid
    leaves section 2 for FMD, and its booster (2026-11-22) is December's."""
    script = _load()
    headers, farm_id = await _farm(client)
    kid = json_int(
        (await make_kid(client, headers, "OFF-APP", sex="F", born=date(2026, 6, 20)))["id"]
    )
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    four_month = await _round(farm_id, FIRST_DOSE, FOUR_MONTH)
    assert four_month is not None and kid in await _targets(four_month.id)
    before, _printed = await _report(script, farm_id)
    assert (kid, "FMD") in _pairs(before.first_doses)

    await _record_dose(client, headers, kid, "FMD", date(2026, 10, 25))

    assert await _asking_rounds(farm_id, kid, "FMD") == []
    assert await _asking_rounds(farm_id, kid, "PPR") == [four_month.id]
    after, _printed = await _report(script, farm_id)
    assert (kid, "FMD") not in _pairs(after.first_doses)
    assert (kid, "PPR") in _pairs(after.first_doses)
    (booster,) = [item for item in after.boosters if item.animal_id == kid]
    assert (booster.booster_on, booster.round_month, booster.adult) == (
        date(2026, 11, 22),
        DEC,
        False,
    )


async def test_an_adults_earlier_dose_recorded_after_the_sweep_settles_its_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D3's remedy after the sweep: the doe whose only FMD is the September
    round's (2026-09-01) is in November's FMD booster round and section 3,
    flagged adult. Her March dose, recorded now, is credited as the booster
    is (the September dose follows a valid one), and section 3 drops her."""
    script = _load()
    headers, farm_id = await _farm(client)
    doe = json_int((await make_animal(client, headers, "D3-DOE", date_of_birth="2023-03-01"))["id"])
    await seed_dose(farm_id, doe, "FMD", date(2026, 9, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    november = await _round(farm_id, BOOSTER, ["FMD"])
    assert november is not None and doe in await _targets(november.id)
    before, _printed = await _report(script, farm_id)
    (listed,) = before.boosters
    assert (listed.animal_id, listed.adult) == (doe, True)

    await _record_dose(client, headers, doe, "FMD", date(2026, 3, 2))

    assert await _asking_rounds(farm_id, doe, "FMD") == []
    after, _printed = await _report(script, farm_id)
    assert after.boosters == ()


async def test_the_adult_flag_starts_after_twelve_months(client: httpx.AsyncClient) -> None:
    """Section 3 flags an animal adult only when it is older than 12 months
    on the farm date: born 2025-11-25 it is exactly 12 months on 2026-11-25
    (not adult), born 2025-11-24 it is. Section 1 flags them alike for ET
    (hfu-08 re-baseline: for PPR, whose 4-month date is now inside the
    240-day catch-up, they are no section-1 line)."""
    script = _load()
    headers, farm_id = await _farm(client)
    twelve = json_int(
        (await make_kid(client, headers, "AGE-12", sex="F", born=date(2025, 11, 25)))["id"]
    )
    older = json_int(
        (await make_kid(client, headers, "AGE-12P", sex="F", born=date(2025, 11, 24)))["id"]
    )
    # A lone FMD dose (Goat Pox has no booster since health-07).
    for animal_id in (twelve, older):
        await seed_dose(farm_id, animal_id, "FMD", date(2026, 10, 20))

    gaps, _printed = await _report(script, farm_id)

    flags = {item.animal_id: (item.age_months, item.adult) for item in gaps.boosters}
    assert flags == {twelve: (12, False), older: (12, True)}
    missed = {(item.animal_id, item.programme): item.adult for item in gaps.missed}
    assert missed[(twelve, ET)] is False and missed[(older, ET)] is True
    assert (twelve, "PPR") not in missed and (older, "PPR") not in missed


async def test_sections_two_and_three_leave_out_quarantine_and_departed_animals(
    client: httpx.AsyncClient,
) -> None:
    """A batch arrival in quarantine with a lone recorded FMD dose follows its
    protocol and is not in section 3; a sold doe with a lone dose and a sold
    kid due its first doses are in no section either."""
    script = _load()
    headers, farm_id = await _farm(client)
    batch_id = await purchase_batch(client, headers, date(2026, 10, 1), count=1)
    sold_doe = json_int(
        (await make_animal(client, headers, "SOLD-DOE", date_of_birth="2023-01-15"))["id"]
    )
    sold_kid = json_int(
        (await make_kid(client, headers, "SOLD-KID", sex="M", born=date(2026, 7, 20)))["id"]
    )
    async with get_sessionmaker()() as db:
        (arrival,) = (
            await db.execute(
                text("SELECT id FROM animals WHERE purchase_batch_id = :batch"),
                {"batch": batch_id},
            )
        ).scalars()
        await db.execute(
            text("UPDATE animals SET status = 'SOLD', status_date = :day WHERE id IN (:a, :b)"),
            {"day": date(2026, 11, 20), "a": sold_doe, "b": sold_kid},
        )
        await db.commit()
    await seed_dose(farm_id, int(arrival), "FMD", date(2026, 10, 20))
    await seed_dose(farm_id, sold_doe, "FMD", date(2026, 10, 20))

    gaps, printed = await _report(script, farm_id)

    assert gaps.boosters == () and gaps.first_doses == () and gaps.missed == ()
    assert "  3. Booster rounds this month or next: 0" in printed


async def test_a_kid_registered_after_the_sweep_is_not_promised_to_novembers_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2025-11-15 (4-month date 2026-03-15, in November's window
    only) is registered after the November sweep, which already issued the
    4-month round (for a kid born 2026-06-20), the PPR round and the Goat Pox
    round. No round lists the late kid, and December's 4-month round cannot
    take it (its window starts 2026-04-05): it has no FMD, PPR or Goat Pox
    ask until the next whole-herd rounds. The report must not tell the owner
    that November's kids' round lists it; it must report the kid as a gap.
    (hfu-08: born 2026-03-15 before the 240-day catch-up.)
    (herd-vaccines-01-cadence: the PPR and Goat Pox rounds are the farm's
    first ones, of the 15 November session; the later sweep is on
    25 November, when no first round comes.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    await make_kid(client, headers, "ON-TIME", sex="F", born=date(2026, 6, 20))
    doe = json_int((await make_animal(client, headers, "DOE", date_of_birth="2023-01-15"))["id"])
    freeze_business_date(monkeypatch, NOV_15)
    await run_ensure(farm_id)
    four_month = await _round(farm_id, FIRST_DOSE, FOUR_MONTH)
    assert four_month is not None
    for title_key in ("ppr_first_round", "goat_pox_first_round"):
        (herd,) = await herd_rounds(farm_id, title_key)
        assert doe in await _targets(herd.id), title_key
    late = json_int(
        (await make_kid(client, headers, "LATE-KID", sex="F", born=date(2025, 11, 15)))["id"]
    )
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)  # a later sweep the same month adds nobody
    for programme in FOUR_MONTH:
        assert await _asking_rounds(farm_id, late, programme) == [], programme

    gaps, printed = await _report(script, farm_id)

    rows = _lines_for(printed, "LATE-KID")
    for programme in FOUR_MONTH:
        listed = [row for row in rows if f'programme="{programme}"' in row]
        assert listed, (programme, printed)
        promised = [row for row in listed if 'round="November 2026"' in row]
        assert not promised, promised

    # December's sweep confirms no kids' round asks it later either.
    freeze_business_date(monkeypatch, DEC)
    await run_ensure(farm_id)
    for programme in FOUR_MONTH:
        assert await _asking_rounds(farm_id, late, programme) == [], programme
    assert gaps.farm_id == farm_id


async def test_a_dose_backdated_after_the_sweep_is_not_promised_to_novembers_booster_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checklist's remedy for a section-1 line, done after the sweep as
    step 3 says: the grower born 2025-12-10 had ET on 2026-02-20, recorded
    now with its real date. Its booster date, 2026-03-20, is in November's
    window only; November's ET booster round was already issued (for
    another grower's lone dose) and does not list him, and December's
    window starts 2026-04-05. No booster round asks him; the next is the
    1 May 2027 ET + HS round. The report must not tell the owner that
    November's booster round lists him. (hfu-08: born 2026-02-10, dosed
    2026-06-20, before the 240-day catch-up.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    primed = json_int(
        (await make_kid(client, headers, "PRIMED", sex="M", born=date(2025, 12, 10)))["id"]
    )
    await seed_dose(farm_id, primed, ET, date(2026, 6, 25))
    grower = json_int(
        (await make_kid(client, headers, "BACKDATED", sex="M", born=date(2025, 12, 10)))["id"]
    )
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_booster = await _round(farm_id, BOOSTER, [ET])
    assert et_booster is not None and await _targets(et_booster.id) == {primed}
    before, _printed = await _report(script, farm_id)
    assert (grower, ET) in _pairs(before.missed)

    await _record_dose(client, headers, grower, ET, date(2026, 2, 20))
    await run_ensure(farm_id)
    assert await _asking_rounds(farm_id, grower, ET) == []

    after, printed = await _report(script, farm_id)

    rows = [row for row in _lines_for(printed, "BACKDATED") if ET in row]
    assert rows, printed
    assert not [row for row in rows if 'round="November 2026"' in row], rows

    freeze_business_date(monkeypatch, DEC)
    await run_ensure(farm_id)
    assert await _asking_rounds(farm_id, grower, ET) == []
    assert after.farm_id == farm_id


# ---------------------------------------------------------------------------
# Rounds left from an earlier month.
# ---------------------------------------------------------------------------
async def test_an_earlier_months_pending_round_still_asks_and_a_skipped_one_does_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two growers born 2025-12-15 (ET date 2026-02-15, 2 months since
    health-07: in October's window, from 2026-02-03, before November's, from
    2026-03-06; hfu-08: born 2026-04-15 before the 240-day catch-up).
    October's 2-month round lists both. Still pending in
    November, it asks them: neither is a gap. Once the owner skips it,
    November's sweep does not take them back, and both are section-1 gaps
    with the May ET + HS round as their next ask."""
    script = _load()
    headers, farm_id = await _farm(client)
    first = json_int(
        (await make_kid(client, headers, "OCT-A", sex="M", born=date(2025, 12, 15)))["id"]
    )
    second = json_int(
        (await make_kid(client, headers, "OCT-B", sex="F", born=date(2025, 12, 15)))["id"]
    )
    freeze_business_date(monkeypatch, date(2026, 10, 15))
    await run_ensure(farm_id)
    october = await _round(farm_id, FIRST_DOSE, [ET])
    assert october is not None and await _targets(october.id) == {first, second}
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    pending, _printed = await _report(script, farm_id)
    assert {(first, ET), (second, ET)}.isdisjoint(_pairs(pending.missed))

    skipped = await client.post(
        f"/api/tasks/{october.id}/skip",
        json={"reason": "ET vaccine out of stock in October"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    await run_ensure(farm_id)

    gaps, _printed = await _report(script, farm_id)
    missed = {(item.animal_id, item.programme): item for item in gaps.missed}
    for animal_id in (first, second):
        assert missed[(animal_id, ET)].next_round.on == date(2027, 5, 1)
        assert await _asking_rounds(farm_id, animal_id, ET) == []


# ---------------------------------------------------------------------------
# Farm scope, business dates, repeat runs.
# ---------------------------------------------------------------------------
async def test_each_farm_reads_only_its_own_animals_doses_and_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Alpha is swept (its Goat Pox and PPR rounds ask its grower); Beta has
    the same grower and is not. Alpha's dose and rounds never count for
    Beta: Beta's grower is a gap for every course programme and its herd
    rounds are the next sweep's; Alpha's only for FMD and ET. (hfu-08: the
    growers are born 2025-10-10, past the 240-day catch-up for FMD;
    2026-02-10 before.) (herd-vaccines-01-cadence: Alpha's Goat Pox and PPR
    rounds are its first ones, so Alpha is swept, and both farms read, on
    the 15 November session.)"""
    script = _load()
    alpha_headers, alpha = await _farm(client)
    beta_headers, beta = await _farm(client, "beta@farm.in", "Beta Farm")
    alpha_grower = json_int(
        (await make_kid(client, alpha_headers, "SAME-TAG", sex="M", born=date(2025, 10, 10)))["id"]
    )
    beta_grower = json_int(
        (await make_kid(client, beta_headers, "SAME-TAG", sex="M", born=date(2025, 10, 10)))["id"]
    )
    alpha_doe = json_int(
        (await make_animal(client, alpha_headers, "DOE-A", date_of_birth="2023-01-15"))["id"]
    )
    await seed_dose(alpha, alpha_doe, "FMD", date(2026, 9, 1))
    freeze_business_date(monkeypatch, NOV_15)
    await run_ensure(alpha)

    printed: list[str] = []
    reports = await script["report"](
        get_sessionmaker(), farm_ids=[beta, alpha], as_of=NOV_15, emit=printed.append
    )

    assert [gaps.farm_id for gaps in reports] == sorted([alpha, beta])
    by_farm = {gaps.farm_id: gaps for gaps in reports}
    assert _pairs(by_farm[alpha].missed) == {
        (alpha_grower, "FMD"),
        (alpha_grower, ET),
        (alpha_doe, ET),
    }
    assert _pairs(by_farm[beta].missed) == {(beta_grower, programme) for programme in COURSE}
    beta_next = {item.programme: item.next_round for item in by_farm[beta].missed}
    assert beta_next["Goat Pox"].next_sweep and beta_next["PPR"].next_sweep
    alpha_next = {item.programme: item.next_round for item in by_farm[alpha].missed}
    assert alpha_next[ET].on == date(2027, 5, 1)
    assert {item.animal_id for item in by_farm[alpha].boosters} == {alpha_doe}
    assert by_farm[beta].boosters == ()
    for gaps in reports:
        assert all(item.animal_id != alpha_doe for item in gaps.first_doses)
    headers_printed = [line for line in printed if line.startswith("farm=")]
    assert [line.split()[0] for line in headers_printed] == [
        f"farm={farm_id}" for farm_id in sorted([alpha, beta])
    ]


async def test_each_farm_is_read_on_its_own_business_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without --as-of every farm is read on its own date: a farm west of
    UTC still in 30 November while India is on 1 December reads November's
    window, India's farm December's."""
    script = _load()
    _alpha_headers, india = await _farm(client)
    _beta_headers, west = await _farm(client, "west@farm.in", "West Farm")
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == west).values(timezone="America/Chicago"))
        await db.commit()
    dates = {"Asia/Kolkata": DEC, "America/Chicago": date(2026, 11, 30)}
    zones: list[str] = []

    def farm_today(zone: str) -> date:
        zones.append(zone)
        return dates[zone]

    monkeypatch.setitem(script["report"].__globals__, "today", farm_today)
    printed: list[str] = []
    reports = await script["report"](
        get_sessionmaker(), farm_ids=[india, west], emit=printed.append
    )

    by_farm = {gaps.farm_id: gaps for gaps in reports}
    assert by_farm[india].day == DEC and by_farm[india].this_month == DEC
    assert by_farm[west].day == date(2026, 11, 30) and by_farm[west].this_month == NOV
    assert sorted(zones) == sorted(dates)
    assert f"farm={west} farm_date=2026-11-30" in "\n".join(printed)


async def test_repeat_runs_print_the_same_report(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report is a pure read: run twice, and again after another sweep
    the same day (which issues nothing new), it prints the same lines."""
    script = _load()
    headers, farm_id = await _farm(client)
    await make_kid(client, headers, "R-GROW", sex="M", born=date(2026, 2, 10))
    await make_kid(client, headers, "R-KID", sex="F", born=date(2026, 7, 20))
    doe = json_int((await make_animal(client, headers, "R-DOE", date_of_birth="2023-01-15"))["id"])
    await seed_dose(farm_id, doe, "Goat Pox", date(2026, 10, 20))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    _first, once = await _report(script, farm_id)
    _second, twice = await _report(script, farm_id)
    await run_ensure(farm_id)
    _third, thrice = await _report(script, farm_id)

    assert once == twice == thrice
    assert len(once) > 4


# ---------------------------------------------------------------------------
# The real command line, on its own read-only engine.
# ---------------------------------------------------------------------------
_FINGERPRINT = text(
    """
    SELECT string_agg(format('%s:%s', c.relname, x.digest), ',' ORDER BY c.relname)
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL (
        SELECT (xpath('/row/d/text()', query_to_xml(
            format('SELECT md5(coalesce(string_agg(t::text, ''|'' ORDER BY t::text), '''')) AS d '
                   'FROM %I.%I AS t', n.nspname, c.relname),
            false, true, '')))[1]::text AS digest
    ) AS x
    WHERE n.nspname = 'public' AND c.relkind = 'r'
    """
)


async def _fingerprint() -> str:
    async with get_sessionmaker()() as db:
        value = (await db.execute(_FINGERPRINT)).scalar_one()
        await db.rollback()
    return str(value)


async def test_the_command_line_reads_on_a_read_only_connection(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The script's own engine (the migration URL) opens read-only sessions:
    a write on it is refused even outside the report's SET TRANSACTION, and
    the full _run path changes no row."""
    script = _load()
    headers, farm_id = await _farm(client)
    # hfu-08: born 2025-10-10, past the 240-day catch-up for FMD and ET.
    await make_kid(client, headers, "CLI-GROW", sex="M", born=date(2025, 10, 10))
    # herd-vaccines-01-cadence: swept at the 15 November session, which
    # issues the farm's first PPR and Goat Pox rounds (they ask the grower).
    freeze_business_date(monkeypatch, NOV_15)
    await run_ensure(farm_id)
    monkeypatch.setitem(script["report"].__globals__, "today", lambda _zone: FARM_DAY)

    engine = script["_engine_for"](get_migration_settings())
    try:
        async with engine.connect() as connection:
            assert (
                await connection.execute(text("SHOW default_transaction_read_only"))
            ).scalar_one() == "on"
            with pytest.raises(DBAPIError, match="read-only transaction"):
                await connection.execute(text("UPDATE farms SET name = name"))
    finally:
        await engine.dispose()

    before = await _fingerprint()
    reports = await script["_run"](farm_ids=[farm_id])
    assert [gaps.farm_id for gaps in reports] == [farm_id]
    assert {item.programme for item in reports[0].missed} == {"FMD", ET}
    everything = await script["_run"](farm_ids=None)
    assert farm_id in {gaps.farm_id for gaps in everything}
    assert await _fingerprint() == before


async def test_the_shipped_command_runs_end_to_end_and_writes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The documented command, run as a process against this test database
    (never any other): it exits 0, prints the farm and the totals, says
    nothing was written, and no row changes. Its farm date is today's, so
    only date-independent facts are pinned: the grower's FMD and ET stay
    gaps on any later date (no FMD or ET round lists it), and an unknown
    farm id is reported."""
    assert TEST_URL.rsplit("/", 1)[-1].endswith("_test")
    headers, farm_id = await _farm(client)
    # hfu-08: born 2025-10-10, past the 240-day catch-up for FMD and ET.
    await make_kid(client, headers, "PROC-GROW", sex="M", born=date(2025, 10, 10))
    # herd-vaccines-01-cadence: swept at the 15 November session, whose
    # first PPR and Goat Pox rounds stay open and ask the grower on any
    # later date (no sweep runs after it here).
    freeze_business_date(monkeypatch, NOV_15)
    await run_ensure(farm_id)
    before = await _fingerprint()
    env = {
        **os.environ,
        "GOATFARM_DATABASE_URL": TEST_URL,
        "GOATFARM_MIGRATION_DATABASE_URL": TEST_URL,
    }
    env.pop("GOATFARM_MIGRATION_DATABASE_URL_FILE", None)
    env.pop("GOATFARM_DATABASE_URL_FILE", None)

    def run_report() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, _SCRIPT, "--farm-id", str(farm_id), "--farm-id", "2000000000"],
            cwd=REPO_ROOT / "backend",
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    done = await asyncio.to_thread(run_report)

    assert done.returncode == 0, done.stderr
    out = done.stdout.splitlines()
    assert "farm=2000000000 not found" in out
    assert any(line.startswith(f"farm={farm_id} farm_date=") for line in out), out
    assert any('tag="PROC-GROW"' in line and 'programme="FMD"' in line for line in out), out
    assert (
        "Vaccination gap report (read-only): farms=1 missed=2 first_doses_due=0 "
        "boosters_due=0 adult_boosters=0 past_boosters=0"
    ) in out
    assert "Nothing was written." in done.stderr
    assert await _fingerprint() == before


# ---------------------------------------------------------------------------
# The documents.
# ---------------------------------------------------------------------------
def _slug(heading: str) -> str:
    """GitHub's heading anchor."""
    lowered = heading.strip().lower()
    kept = re.sub(r"[^\w\- ]", "", lowered)
    return kept.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    source = path.read_text(encoding="utf-8")
    source = re.sub(r"^```.*?^```", "", source, flags=re.M | re.S)
    return {_slug(match) for match in re.findall(r"^#{1,6} (.+)$", source, re.M)}


@pytest.mark.parametrize(
    "document",
    ["field-workflows.md", "deployment.md", "data-retention.md", "domain.md"],
)
def test_every_link_in_the_changed_documents_resolves(document: str) -> None:
    docs = REPO_ROOT / "docs"
    source = (docs / document).read_text(encoding="utf-8")
    for target, anchor in re.findall(r"\]\(([\w\-./]*?\.md)?#([\w\-]+)\)", source):
        linked = docs / (target or document)
        assert linked.is_file(), (document, target)
        assert anchor in _anchors(linked), (document, target, anchor)


# ---------------------------------------------------------------------------
# Round 2: every line the report prints, checked against the board the
# sweep built and against the sweeps that follow it, on a mixed go-live farm.
# ---------------------------------------------------------------------------
_OPEN_ASKS = text(
    """
    SELECT t.animal_id, comp.value AS component, t.task_id, k.title_key, k.due_date
    FROM health_round_targets AS t
    JOIN health_rounds AS r ON r.task_id = t.task_id
    JOIN tasks AS k ON k.id = t.task_id
    CROSS JOIN LATERAL jsonb_array_elements_text(r.required_components) AS comp(value)
    WHERE k.farm_id = :farm
      AND k.status = 'PENDING'
      AND k.animal_id IS NULL
      AND k.purchase_batch_id IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM health_round_exclusions AS e
          WHERE e.task_id = t.task_id AND e.animal_id = t.animal_id
      )
      AND NOT EXISTS (
          SELECT 1 FROM health_round_coverage AS c
          WHERE c.task_id = t.task_id AND c.animal_id = t.animal_id
            AND c.component = comp.value
      )
      -- herd-round-deferrals-and-spacing: a deferred unit is settled.
      AND NOT EXISTS (
          SELECT 1 FROM vaccine_deferrals AS d
          WHERE d.task_id = t.task_id AND d.animal_id = t.animal_id
            AND d.programme = comp.value
      )
    """
)
_EXCLUSIONS = text(
    """
    SELECT e.animal_id, comp.value AS component, e.task_id, k.title_key, k.due_date, e.reason
    FROM health_round_exclusions AS e
    JOIN health_rounds AS r ON r.task_id = e.task_id
    JOIN tasks AS k ON k.id = e.task_id
    CROSS JOIN LATERAL jsonb_array_elements_text(r.required_components) AS comp(value)
    WHERE k.farm_id = :farm
      AND (k.status = 'PENDING' OR k.due_date >= :since)
      AND k.animal_id IS NULL
      AND k.purchase_batch_id IS NULL
    """
)
# health-07 (register H07-VALUES, Q6): the course ages, the boosted
# programmes and their 28-day booster, and the live vaccines' 7-day tolerance.
_AGE = {"FMD": 4, "PPR": 4, "Goat Pox": 4, ET: 2}
_BOOSTED = ("FMD", ET)
_BOOSTER_DAYS = 28
_TOLERANCE = {"FMD": 14, "PPR": 7, "Goat Pox": 7, ET: 14}
_KIDS_KEYS = (FIRST_DOSE, BOOSTER)


@dataclass(frozen=True)
class _Ask:
    task_id: int
    title_key: str | None
    due_on: date


@dataclass
class _Goat:
    """The test's own record of one animal: its birth date and every dose."""

    animal_id: int
    tag: str
    dob: date | None
    doses: list[tuple[str, date, date | None]] = field(default_factory=list)

    def valid(self, programme: str, day: date) -> list[tuple[date, date | None]]:
        floor = None if self.dob is None else add_months(self.dob, _AGE[programme])
        return [
            (on, next_due)
            for name, on, next_due in self.doses
            if name == programme
            and on <= day
            and (floor is None or on >= floor - timedelta(days=_TOLERANCE[programme]))
        ]

    def first_dose_on(self, programme: str) -> date | None:
        return None if self.dob is None else add_months(self.dob, _AGE[programme])

    def adult(self, day: date) -> bool:
        return self.dob is not None and add_months(self.dob, 12) < day


async def _open_asks(farm_id: int) -> dict[tuple[int, str], list[_Ask]]:
    """Every open herd-level round still asking each animal for each dose,
    read straight from the round tables."""
    async with get_sessionmaker()() as db:
        rows = (await db.execute(_OPEN_ASKS, {"farm": farm_id})).all()
    found: dict[tuple[int, str], list[_Ask]] = {}
    for animal_id, component, task_id, title_key, due_on in rows:
        found.setdefault((int(animal_id), str(component)), []).append(
            _Ask(int(task_id), title_key, due_on)
        )
    return found


# herd-round-deferrals-and-spacing: every pair the farm's herd rounds
# deferred for FMD-clostridial spacing (owed at a 1st or 15th session).
_SPACING_DEFERRED = text(
    """
    SELECT DISTINCT d.animal_id, d.programme
    FROM vaccine_deferrals AS d
    JOIN tasks AS k ON k.id = d.task_id
    WHERE k.farm_id = :farm AND k.animal_id IS NULL AND k.purchase_batch_id IS NULL
      AND d.reason = 'FMD_CLOSTRIDIAL_SPACING' AND d.programme = 'FMD'
    """
)


async def _spacing_deferred(farm_id: int) -> set[tuple[int, str]]:
    """The FMD doses a herd round left out while an ET round still asked the
    kid (the one deferral rule holds FMD 7 days after an ET ask, CAL-FMD).
    The report shows such a dose as a gap for the next kids' round until the
    owed-dose round is issued (its docstring); no kids' round asks it."""
    async with get_sessionmaker()() as db:
        rows = (await db.execute(_SPACING_DEFERRED, {"farm": farm_id})).all()
    return {(int(animal_id), str(programme)) for animal_id, programme in rows}


_Exclusion = tuple[int, date, str, str]


async def _exclusions(farm_id: int) -> dict[tuple[int, str], tuple[date, int, _Exclusion]]:
    """hfu-15: the latest herd-level round that excluded each animal from
    each programme (its due date and task id, by which it is the latest,
    and as the report shows it: task id, due month, series, reason), read
    straight from the round tables: open, or closed and due on or after
    November's catch-up window start (remediation round 1)."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                _EXCLUSIONS, {"farm": farm_id, "since": NOV - timedelta(days=COHORT_CATCH_UP_DAYS)}
            )
        ).all()
    latest: dict[tuple[int, str], tuple[date, int, str | None, str]] = {}
    for animal_id, component, task_id, title_key, due_on, reason in rows:
        key = (int(animal_id), str(component))
        candidate = (due_on, int(task_id), title_key, str(reason))
        if key not in latest or candidate[:2] > latest[key][:2]:
            latest[key] = candidate
    return {
        key: (due_on, task_id, (task_id, due_on.replace(day=1), title_key or "manual", reason))
        for key, (due_on, task_id, title_key, reason) in latest.items()
    }


def _shown(found: tuple[date, int, _Exclusion] | None) -> _Exclusion | None:
    return None if found is None else found[2]


def _excluded_as(item: Any) -> tuple[int, date, str, str] | None:
    excluded = item.excluded
    if excluded is None:
        return None
    return (excluded.task_id, excluded.month, excluded.series, excluded.reason)


def _held_back(
    goat: _Goat,
    programme: str,
    exclusions: dict[tuple[int, str], tuple[date, int, _Exclusion]],
    day: date,
) -> tuple[str, _Exclusion] | None:
    """hfu-15: the exclusion from another vaccine of the line's kids' round
    that the goat lacks (the round would ask it), latest by due date and
    task id, course order on a tie; with that vaccine."""
    held: tuple[date, int, str, _Exclusion] | None = None
    for other in _step_key(programme, "first_dose")[1]:
        if other == programme or goat.valid(other, day):
            continue
        found = exclusions.get((goat.animal_id, other))
        if found is not None and (held is None or found[:2] > held[:2]):
            held = (found[0], found[1], other, found[2])
    return None if held is None else (held[2], held[3])


async def _course_rounds(farm_id: int, anchor: date) -> dict[tuple[str, tuple[str, ...]], Task]:
    """One month's kids' and booster rounds, by (title_key, components)."""
    found: dict[tuple[str, tuple[str, ...]], Task] = {}
    for title_key in _KIDS_KEYS:
        for task in await herd_rounds(farm_id, title_key):
            if task.due_date.replace(day=1) == anchor:
                key = (title_key, tuple(components_of(task)))
                assert key not in found, key
                found[key] = task
    return found


def _step_key(programme: str, kind: str) -> tuple[str, tuple[str, ...]]:
    if kind == "booster":
        return (BOOSTER, (programme,))
    return (FIRST_DOSE, (ET,) if programme == ET else tuple(FOUR_MONTH))


def _in(day: date, anchor: date) -> bool:
    return anchor - timedelta(days=COHORT_CATCH_UP_DAYS) <= day <= anchor + timedelta(days=7)


async def _mixed_farm(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    first_sweep: date | None,
    *,
    skip_four_month: bool = False,
) -> tuple[Headers, int, dict[int, _Goat]]:
    """A farm going live: kids of every age and adults with and without
    doses before the first sweep, then (after the November sweep) kids
    registered late, doses recorded on the health form, and exclusions.
    With no first sweep, the farm is left as the old release served it: no
    sweep, only later registrations and recorded doses. With
    ``skip_four_month`` the owner skips November's 4-month round instead
    of excluding kids from it."""
    headers, farm_id = await _farm(client)
    goats: dict[int, _Goat] = {}

    async def add_kid(tag: str, born: date, index: int) -> _Goat:
        kid = await make_kid(client, headers, tag, sex="M" if index % 2 else "F", born=born)
        goat = _Goat(json_int(kid["id"]), tag, born)
        goats[goat.animal_id] = goat
        return goat

    async def add_adult(tag: str, born: date | None) -> _Goat:
        made = await make_animal(
            client, headers, tag, date_of_birth=None if born is None else born.isoformat()
        )
        goat = _Goat(json_int(made["id"]), tag, born)
        goats[goat.animal_id] = goat
        return goat

    async def seed(goat: _Goat, programme: str, on: date, next_due: date | None = None) -> None:
        await seed_dose(farm_id, goat.animal_id, programme, on, next_due=next_due)
        goat.doses.append((programme, on, next_due))

    seeded_until = date(2026, 10, 10)
    # hfu-08: from 2025-09-05 (2026-01-03 before), so that the 240-day
    # catch-up still leaves kids past it, as the 120-day one did.
    born, index = date(2025, 9, 5), 0
    while born <= date(2026, 9, 30):
        kid = await add_kid(f"P-{index:02d}", born, index)
        fmd_on = add_months(born, 4) + timedelta(days=2)
        et_on = add_months(born, 2) + timedelta(days=1)
        if index % 4 == 1 and fmd_on <= seeded_until:
            await seed(kid, "FMD", fmd_on)
        if index % 5 == 2 and et_on <= seeded_until:
            await seed(kid, ET, et_on)
        if index % 6 == 3 and add_months(born, 2) <= seeded_until:
            await seed(kid, "Goat Pox", add_months(born, 2))  # too early: no course dose
        if index % 7 == 4 and fmd_on + timedelta(days=30) <= seeded_until:
            await seed(kid, "FMD", fmd_on)
            await seed(kid, "FMD", fmd_on + timedelta(days=30))
        born += timedelta(days=8)
        index += 1
    await seed(await add_adult("DOE-SEP", date(2023, 2, 1)), "FMD", date(2026, 9, 1))
    await seed(await add_adult("DOE-JUN", date(2023, 3, 1)), "FMD", date(2026, 6, 20))
    await seed(await add_adult("DOE-OCT", date(2023, 4, 1)), "FMD", date(2026, 10, 5))
    await seed(
        await add_adult("DOE-VET", date(2023, 5, 1)),
        ET,
        date(2026, 10, 1),
        next_due=date(2026, 12, 5),
    )
    await seed(await add_adult("DOE-POX", date(2022, 6, 1)), "Goat Pox", date(2026, 10, 10))
    doe_none = await add_adult("DOE-NONE", date(2023, 1, 1))
    await seed(await add_adult("BUCK-NODOB", None), "FMD", date(2026, 9, 10))

    if first_sweep is not None:
        freeze_business_date(monkeypatch, first_sweep)
        await run_ensure(farm_id)
    if first_sweep is not None and first_sweep.month == 10:
        october = await _course_rounds(farm_id, date(2026, 10, 1))
        skipped = october.get((FIRST_DOSE, (ET,)))
        assert skipped is not None
        resp = await client.post(
            f"/api/tasks/{skipped.id}/skip",
            json={"reason": "ET vaccine out of stock in October"},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
    freeze_business_date(monkeypatch, FARM_DAY)
    if first_sweep is not None:
        await run_ensure(farm_id)

    # After the November sweep, as the checklist's step 3 has the owner work
    # (hfu-08: from 2025-10-05, 2026-02-02 before the 240-day catch-up).
    born, index = date(2025, 10, 5), 0
    while born <= date(2026, 9, 30):
        late = await add_kid(f"L-{index:02d}", born, index)
        # 10 days before the 4-month age: still a valid first dose (14).
        fmd_on = add_months(born, 4) - timedelta(days=10)
        if index % 3 == 0 and fmd_on <= FARM_DAY:
            await _record_dose(client, headers, late.animal_id, "FMD", fmd_on)
            late.doses.append(("FMD", fmd_on, None))
        born += timedelta(days=13)
        index += 1
    for goat in list(goats.values()):
        if not goat.tag.startswith("P-") or goat.dob is None:
            continue
        et_on = add_months(goat.dob, 2) + timedelta(days=3)
        if int(goat.tag[2:]) % 9 == 0 and not goat.valid(ET, FARM_DAY) and et_on <= FARM_DAY:
            await _record_dose(client, headers, goat.animal_id, ET, et_on)
            goat.doses.append((ET, et_on, None))
    await _record_dose(client, headers, doe_none.animal_id, "Goat Pox", date(2026, 6, 15))
    doe_none.doses.append(("Goat Pox", date(2026, 6, 15), None))
    if first_sweep is None:
        return headers, farm_id, goats
    november = await _course_rounds(farm_id, NOV)
    four_month = november[(FIRST_DOSE, tuple(FOUR_MONTH))]
    if skip_four_month:
        skipped_round = await client.post(
            f"/api/tasks/{four_month.id}/skip",
            json={"reason": "FMD vaccine not delivered this month"},
            headers=headers,
        )
        assert skipped_round.status_code == 200, skipped_round.text
    # Otherwise the two oldest kids on it (due in November's window only)
    # and the youngest (due in December's too) are excluded.
    listed = [] if skip_four_month else sorted(await _targets(four_month.id))
    for animal_id in [*listed[:2], *listed[-1:]]:
        excluded = await client.post(
            f"/api/health/rounds/{four_month.id}/exclusions",
            json={"animal_ids": [animal_id], "reason": "Off feed on the day, vet to see"},
            headers=headers,
        )
        assert excluded.status_code == 200, excluded.text
    # The open FMD booster round that lists DOE-SEP (November's, or
    # October's while it is still pending) excludes her.
    sep = next(goat for goat in goats.values() if goat.tag == "DOE-SEP")
    (fmd_booster,) = [
        ask.task_id
        for ask in (await _open_asks(farm_id)).get((sep.animal_id, "FMD"), [])
        if ask.title_key == BOOSTER
    ]
    excluded = await client.post(
        f"/api/health/rounds/{fmd_booster}/exclusions",
        json={"animal_ids": [sep.animal_id], "reason": "Heavily pregnant, vet to decide"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    # hfu-15 (remediation round 1): the November Goat Pox herd round
    # excludes the oldest grower it asks with no FMD either, so his FMD line
    # (the 4-month kids' round asks Goat Pox too) names that exclusion while
    # he is a grower; since hfu-08's 240-day catch-up he is an adult, and the
    # line names it no more (the test's held_back check).
    # herd-vaccines-01-cadence: that round is the farm's first Goat Pox
    # round (of its first sweep's session).
    (pox_round,) = await herd_rounds(farm_id, "goat_pox_first_round")
    pox_listed = await _targets(pox_round.id)
    lame = next(
        goat
        for goat in sorted(goats.values(), key=lambda goat: (goat.dob or date.min, goat.tag))
        if goat.tag.startswith("P-")
        and goat.animal_id in pox_listed
        and not goat.valid("FMD", FARM_DAY)
        and not goat.valid("Goat Pox", FARM_DAY)
    )
    excluded = await client.post(
        f"/api/health/rounds/{pox_round.id}/exclusions",
        json={"animal_ids": [lame.animal_id], "reason": "Lame on the day, vet to see"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    return headers, farm_id, goats


@pytest.mark.parametrize(
    ("first_sweep", "skip_four_month"),
    [(NOV_15, False), (date(2026, 10, 15), False), (None, False), (NOV_15, True)],
    ids=[
        "first-sweep-in-november",
        "live-since-october",
        "before-the-first-sweep",
        "november-four-month-round-skipped",
    ],
)
async def test_every_line_matches_the_board_and_the_sweeps_that_follow(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    first_sweep: date | None,
    skip_four_month: bool,
) -> None:
    """On 2026-11-25, after the sweep, late registrations, doses recorded on
    the health form and exclusions:

    * section 3 lists exactly the lone valid doses whose booster date is in
      November's or December's window, each with the round that asks for it
      (checked on the round tables), and round=none only when no round asks
      now, none does after another November sweep, and none after
      December's;
    * every unrecorded first dose due by December's window is in exactly one
      of sections 1 and 2 (or, before November's window, asked or in
      section 1), and every section-2 line names a round that asks now, or
      one the next sweep (this month's) or December's sweep issues asking
      for it;
    * section 1 is never asked by a kids' round later, add_to= names
      November's open round of that age exactly when the animal is not on
      it, and a line whose next herd round is not the next sweep's stays
      unasked."""
    script = _load()
    _headers, farm_id, goats = await _mixed_farm(
        client, monkeypatch, first_sweep, skip_four_month=skip_four_month
    )
    november = await _course_rounds(farm_id, NOV)
    targets = {key: await _targets(task.id) for key, task in november.items()}

    gaps, _printed = await _report(script, farm_id)

    asks = await _open_asks(farm_id)
    # hfu-15: the rounds that excluded an animal on purpose.
    exclusions = await _exclusions(farm_id)
    assert {
        item.animal_id
        for item in (*gaps.missed, *gaps.first_doses, *gaps.boosters, *gaps.past_boosters)
    } <= set(goats)
    missed = {(item.animal_id, item.programme): item for item in gaps.missed}
    due = {(item.animal_id, item.programme): item for item in gaps.first_doses}
    boosters = {(item.animal_id, item.programme): item for item in gaps.boosters}
    assert len(missed) == len(gaps.missed) and len(due) == len(gaps.first_doses)
    assert len(boosters) == len(gaps.boosters)

    # Section 3: exactly the lone valid doses due a booster this or next month.
    expected_boosters: dict[tuple[int, str], date] = {}
    for goat in goats.values():
        for programme in _BOOSTED:
            valid = goat.valid(programme, FARM_DAY)
            if len(valid) != 1:
                continue
            on, next_due = valid[0]
            booster_on = next_due or on + timedelta(days=_BOOSTER_DAYS)
            if _in(booster_on, NOV) or _in(booster_on, DEC):
                expected_boosters[(goat.animal_id, programme)] = booster_on
    assert {pair: item.booster_on for pair, item in boosters.items()} == expected_boosters
    # Section 4 (hfu-15): exactly the lone valid doses whose booster date is
    # before November's window and that no open round asks for.
    expected_past: dict[tuple[int, str], date] = {}
    for goat in goats.values():
        for programme in _BOOSTED:
            valid = goat.valid(programme, FARM_DAY)
            if len(valid) != 1:
                continue
            on, next_due = valid[0]
            booster_on = next_due or on + timedelta(days=_BOOSTER_DAYS)
            if booster_on < NOV - timedelta(days=COHORT_CATCH_UP_DAYS) and not asks.get(
                (goat.animal_id, programme)
            ):
                expected_past[(goat.animal_id, programme)] = booster_on
    past = {(item.animal_id, item.programme): item for item in gaps.past_boosters}
    assert len(past) == len(gaps.past_boosters)
    assert {pair: item.booster_on for pair, item in past.items()} == expected_past
    for pair, past_item in past.items():
        assert past_item.adult == goats[pair[0]].adult(FARM_DAY), (goats[pair[0]].tag, past_item)
    # Every line of sections 3 and 4 names the latest round that excluded
    # the animal from the programme, and only that one (section 1 below).
    for pair, line in [*boosters.items(), *past.items()]:
        assert _excluded_as(line) == _shown(exclusions.get(pair)), (goats[pair[0]].tag, line)
        if line.excluded is not None:
            assert line.excluded.programme == pair[1], (goats[pair[0]].tag, line)
    context: tuple[object, ...]
    for pair, item in boosters.items():
        context = (goats[pair[0]].tag, pair[1], item)
        here = asks.get(pair, [])
        if item.asked_by is not None:
            ask = next(ask for ask in here if ask.task_id == item.asked_by)
            assert item.round_month == ask.due_on.replace(day=1), context
            assert (item.series is None) == (ask.title_key == BOOSTER), context
        else:
            assert here == [], context
        if item.round_month is None:
            assert _in(item.booster_on, NOV) and not _in(item.booster_on, DEC), context
            booster_round = november.get((BOOSTER, (pair[1],)))
            assert booster_round is not None, context
            listed = pair[0] in targets[(BOOSTER, (pair[1],))]
            expected_add = (
                NOV
                if booster_round.status == "PENDING" and not listed and pair not in exclusions
                else None
            )
            assert item.add_to == expected_add, context

    # Sections 1 and 2: every unrecorded first dose due by December's window.
    dec_end = DEC + timedelta(days=7)
    nov_start = NOV - timedelta(days=COHORT_CATCH_UP_DAYS)
    for goat in goats.values():
        for programme in COURSE:
            pair = (goat.animal_id, programme)
            first = goat.first_dose_on(programme)
            context = (goat.tag, programme, first, asks.get(pair))
            if first is None or goat.valid(programme, FARM_DAY):
                assert pair not in missed and pair not in due, context
                continue
            if first > dec_end:
                assert pair not in missed and pair not in due, context
                continue
            if first < nov_start:
                assert pair not in due, context
                assert (pair in missed) == (not asks.get(pair)), context
                continue
            assert (pair in missed) != (pair in due), context
            if pair in missed:
                assert not asks.get(pair), context
                assert not _in(first, DEC), context
                assert _step_key(programme, "first_dose") in november, context
    for pair, item in due.items():
        context = (goats[pair[0]].tag, pair[1], item)
        here = asks.get(pair, [])
        if item.asked_by is not None:
            ask = next(ask for ask in here if ask.task_id == item.asked_by)
            assert item.round_month == ask.due_on.replace(day=1), context
            assert (item.series is None) == (ask.title_key == FIRST_DOSE), context
        else:
            assert here == [], context
            if item.round_month == NOV:
                assert _step_key(pair[1], "first_dose") not in november, context
            else:
                assert item.round_month == DEC and _in(item.first_dose_on, DEC), context
    for pair, item in missed.items():
        key = _step_key(pair[1], "first_dose")
        step_round = november.get(key)
        open_and_off = (
            step_round is not None
            and step_round.status == "PENDING"
            and pair[0] not in targets[key]
        )
        # hfu-15: never for an adult, nor for an animal excluded on purpose
        # from the programme or from another vaccine of that kids' round it
        # lacks; the line names the programme's own exclusion, else the one
        # that withholds add_to.
        goat = goats[pair[0]]
        offered = open_and_off and not goat.adult(FARM_DAY) and pair not in exclusions
        held = _held_back(goat, pair[1], exclusions, FARM_DAY) if offered else None
        assert item.add_to == (NOV if offered and held is None else None), (goat.tag, item)
        own = _shown(exclusions.get(pair))
        expected = held if own is None else (pair[1], own)
        named = None if item.excluded is None else (item.excluded.programme, _excluded_as(item))
        assert named == expected, (goat.tag, item)

    # Another November sweep issues the rounds section 2 and 3 promised it.
    # herd-round-deferrals-and-spacing re-baseline: except an FMD dose the
    # round defers while November's ET round asks the kid (owed at a 1st or
    # 15th session, a gap in the report until then).
    await run_ensure(farm_id)
    asks = await _open_asks(farm_id)
    spaced = await _spacing_deferred(farm_id)
    for pair, item in [*due.items(), *boosters.items()]:
        context = (goats[pair[0]].tag, pair[1], item)
        if item.round_month == NOV:
            assert asks.get(pair) or pair in spaced, context
        if item.round_month is None:
            assert not asks.get(pair), context
    for pair, item in missed.items():
        context = (goats[pair[0]].tag, pair[1], item)
        here = asks.get(pair, [])
        assert not [ask for ask in here if ask.title_key in _KIDS_KEYS], context
        if item.next_round is not None and not item.next_round.next_sweep:
            assert here == [], context

    # December's sweep asks for every dose the report gave to December, but
    # (herd-round-deferrals-and-spacing re-baseline) an FMD dose still held
    # for an ET round's ask, owed at a session.
    freeze_business_date(monkeypatch, DEC)
    await run_ensure(farm_id)
    asks = await _open_asks(farm_id)
    spaced = await _spacing_deferred(farm_id)
    for pair, item in [*due.items(), *boosters.items()]:
        context = (goats[pair[0]].tag, pair[1], item)
        if item.round_month is not None:
            assert asks.get(pair) or pair in spaced, context
        else:
            assert not asks.get(pair), context
    for pair, item in missed.items():
        context = (goats[pair[0]].tag, pair[1], item)
        here = asks.get(pair, [])
        assert not [ask for ask in here if ask.title_key in _KIDS_KEYS], context
        # herd-round-deferrals-and-spacing re-baseline: a dose a round left
        # out by hand with kind OTHER (the default) is owed: December's
        # owed-dose session asks it, a gap in the report until that round is
        # issued (its docstring). Only such a dose is asked there.
        owed = [ask for ask in here if ask.title_key == OWED_DOSE_SESSION_ROUND_KEY]
        if owed:
            assert pair in exclusions or pair in spaced, context
            here = [ask for ask in here if ask not in owed]
        if item.next_round is not None and not item.next_round.next_sweep:
            assert here == [], context
    # The mix really exercised each kind of line.
    assert gaps.past_boosters
    assert any(item.round_month == DEC for item in gaps.boosters)
    assert any(item.round_month == DEC for item in gaps.first_doses)
    assert any(goats[item.animal_id].tag.startswith("L-") for item in gaps.missed)
    if first_sweep is None:
        assert all(item.asked_by is None for item in (*gaps.first_doses, *gaps.boosters))
        assert any(item.round_month == NOV for item in gaps.first_doses)
        # herd-vaccines-01-cadence re-baseline: on 25 November no first PPR
        # or Goat Pox round can come (the 15 December round is 20 days
        # away), so no line's next herd round is the next sweep's and each
        # missed PPR or Goat Pox line names the 15 December round (before,
        # the anniversary PPR round and November's Goat Pox round were the
        # next sweep's).
        assert not any(
            item.next_round is not None and item.next_round.next_sweep for item in gaps.missed
        )
        live = [item for item in gaps.missed if item.programme in ("PPR", "Goat Pox")]
        assert live
        assert {item.next_round.on for item in live if item.next_round is not None} == {
            date(2026, 12, 15)
        }
    else:
        assert any(item.round_month is None for item in gaps.boosters)
        assert any(item.asked_by is not None for item in gaps.first_doses)
        assert any(item.add_to == NOV for item in gaps.missed)
        assert any(item.excluded is not None for item in gaps.boosters)
        assert any(item.adult and item.add_to is None for item in gaps.missed)
        held_back = [
            item
            for item in gaps.missed
            if item.excluded is not None and item.excluded.programme != item.programme
        ]
        # hfu-08 re-baseline (register Q2: the 240-day catch-up): a grower
        # past the 4-month vaccines' catch-up is over 12 months old on the
        # farm date, an adult, and no line offers an adult a round to add it
        # to, so no exclusion from another vaccine withholds one (hfu-15's
        # own tests pin that line). Before, the oldest grower on the Goat
        # Pox round was 10 months old and his FMD line named its exclusion.
        assert held_back == []


async def test_a_lone_dose_recorded_after_the_sweep_waits_for_a_booster_round_not_yet_issued(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No animal was due an ET booster at the November sweep, so November's
    ET booster round is not on the board. A grower's real ET dose of
    2026-06-25 (booster 2026-07-23, in November's window), recorded
    after the sweep, is labelled November's booster round (asked by none
    yet), and the next sweep issues that round with the grower on it."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "ET-LATE-DOSE", sex="M", born=date(2026, 2, 10)))["id"]
    )
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    assert await _round(farm_id, BOOSTER, [ET]) is None
    await _record_dose(client, headers, grower, ET, date(2026, 6, 25))

    gaps, printed = await _report(script, farm_id)

    (booster,) = [item for item in gaps.boosters if item.animal_id == grower]
    assert (booster.booster_on, booster.round_month, booster.asked_by, booster.add_to) == (
        date(2026, 7, 23),
        NOV,
        None,
        None,
    )
    assert (
        'tag="ET-LATE-DOSE" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-06-25 '
        'booster=2026-07-23 age_months=9 round="November 2026"'
    ) in [line.strip() for line in printed]
    await run_ensure(farm_id)
    issued = await _round(farm_id, BOOSTER, [ET])
    assert issued is not None and await _targets(issued.id) == {grower}
    assert await _asking_rounds(farm_id, grower, ET) == [issued.id]
    again, _printed = await _report(script, farm_id)
    (asked,) = [item for item in again.boosters if item.animal_id == grower]
    assert (asked.round_month, asked.asked_by) == (NOV, issued.id)


async def test_a_farm_with_nothing_to_report_prints_empty_sections(
    client: httpx.AsyncClient,
) -> None:
    """A farm with no animals, and one whose only stock is a purchase batch
    still in quarantine, print their header and three empty sections."""
    script = _load()
    _empty_headers, empty = await _farm(client)
    batch_headers, batch_farm = await _farm(client, "batch@farm.in", "Batch Farm")
    await purchase_batch(client, batch_headers, date(2026, 11, 10), count=3)
    printed: list[str] = []
    reports = await script["report"](
        get_sessionmaker(), farm_ids=[empty, batch_farm], as_of=FARM_DAY, emit=printed.append
    )
    assert [(gaps.missed, gaps.first_doses, gaps.boosters) for gaps in reports] == [
        ((), (), ()),
        ((), (), ()),
    ]
    for farm_id in (empty, batch_farm):
        assert (
            f'farm={farm_id} farm_date=2026-11-25 this_month="November 2026" '
            'next_month="December 2026" catch_up_from=2026-03-06'
        ) in printed
    assert printed.count("  1. Missed by the kids' course: 0 (adults: 0)") == 2
    assert printed.count("  2. First doses due this month or next, and the round that asks: 0") == 2
    assert printed.count("  3. Booster rounds this month or next: 0") == 2
    assert printed.count("  4. Single doses past the booster rounds: 0 (adult doses: 0)") == 2


async def test_the_report_across_the_year_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 2026-12-20, after December's sweep: next month is January 2027
    (window 2026-05-06 to 2027-01-08). A kid born 2026-08-15 (4-month date
    2026-12-15, January's window only) is labelled January 2027, and the
    1 January sweep lists it (its 2-month ET, 2026-10-15, is December's ET
    round's); a kid born 2025-12-20 (4-month date 2026-04-20, December's
    window only), registered after December's sweep, is a section-1 gap to
    add to December's open 4-month round, with FMD's next herd round on
    1 March 2027 (its ET, 2026-02-20, past every kids' round, can be added
    to December's open ET round too). (hfu-08: the 240-day catch-up; the
    window opened on 2026-09-03 and the late kid was born 2026-04-20
    before.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    await make_kid(client, headers, "DEC-ON-TIME", sex="F", born=date(2026, 6, 1))
    january_kid = json_int(
        (await make_kid(client, headers, "JAN-KID", sex="M", born=date(2026, 8, 15)))["id"]
    )
    day = date(2026, 12, 20)
    freeze_business_date(monkeypatch, day)
    await run_ensure(farm_id)
    december = await _course_rounds(farm_id, DEC)
    assert (FIRST_DOSE, tuple(FOUR_MONTH)) in december
    late = json_int(
        (await make_kid(client, headers, "DEC-LATE", sex="F", born=date(2025, 12, 20)))["id"]
    )

    gaps, printed = await _report(script, farm_id, as_of=day)

    assert (
        f'farm={farm_id} farm_date=2026-12-20 this_month="December 2026" '
        'next_month="January 2027" catch_up_from=2026-04-05'
    ) in printed
    due = {item.programme: item for item in gaps.first_doses if item.animal_id == january_kid}
    assert {name: item.round_month for name, item in due.items()} == {
        "FMD": date(2027, 1, 1),
        "PPR": date(2027, 1, 1),
        "Goat Pox": date(2027, 1, 1),
        ET: DEC,
    }
    assert any('tag="JAN-KID"' in line and 'round="January 2027"' in line for line in printed), (
        printed
    )
    missed = {item.programme: item for item in gaps.missed if item.animal_id == late}
    assert set(missed) == {"FMD", "PPR", "Goat Pox", ET}
    assert {item.add_to for item in missed.values()} == {DEC}
    assert missed["FMD"].next_round.on == date(2027, 3, 1)
    assert missed[ET].next_round.on == date(2027, 5, 1)
    assert any('tag="DEC-LATE"' in line and 'add_to="December 2026"' in line for line in printed)

    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    january = await _course_rounds(farm_id, date(2027, 1, 1))
    four_month = january[(FIRST_DOSE, tuple(FOUR_MONTH))]
    assert january_kid in await _targets(four_month.id)
    assert late not in await _targets(four_month.id)
