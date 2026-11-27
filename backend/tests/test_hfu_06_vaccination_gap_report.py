"""hfu-06: the go-live vaccination gap report, checklist and upgrade notes.

backend/scripts/report_vaccination_gaps.py lists, read-only, what the duty
board will miss or repeat on a farm that has just started keeping health
records in the app:

* D1: a grower past the kids' 120-day catch-up with no recorded dose is in no
  kids' round; its first ask is the next whole-herd round (section 1, which
  names that round);
* D2: the kids' rounds of this and next month list every grower with no
  recorded valid dose, so a dose given off-app is asked again (section 2);
* D3: a lone recorded FMD, ET or Goat Pox dose puts an adult in a booster
  round (section 3, flagged ``adult``).

D4 is documentation: the deployment notes (retention settings, run order),
the field checklist, and the diagnostic SQL header.

The farm date is pinned to 2026-11-25 (the November window starts on
2026-07-04), in the past so linked health events can be recorded.
"""

import re
import runpy
import shlex
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import get_sessionmaker
from app.services.young_stock import COHORT_CATCH_UP_DAYS

from .conftest import owner_with_farm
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
_REPAIR = str(SCRIPTS / "repair_round_quarantine_targets.py")

FARM_DAY = date(2026, 11, 25)
GROWER_BORN = date(2026, 2, 10)


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="report_vaccination_gaps_test")


async def _report(
    script: dict[str, Any], farm_id: int, *, as_of: date = FARM_DAY
) -> tuple[Any, list[str]]:
    printed: list[str] = []
    emit: Callable[[str], None] = printed.append
    (gaps,) = await script["report"](get_sessionmaker(), farm_ids=[farm_id], as_of=as_of, emit=emit)
    return gaps, printed


async def _farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


def _missed(gaps: Any) -> dict[tuple[int, str], Any]:
    return {(item.animal_id, item.programme): item for item in gaps.missed}


def _section(printed: list[str], title: str) -> list[str]:
    """The lines printed under one section header (up to the next one)."""
    start = next(index for index, line in enumerate(printed) if line.startswith(f"  {title}: "))
    rows: list[str] = []
    for line in printed[start + 1 :]:
        if not line.startswith("    "):
            break
        rows.append(line.strip())
    return rows


async def _round_id(farm_id: int, components: list[str]) -> int:
    (task,) = [
        task for task in await herd_rounds(farm_id, FIRST_DOSE) if components_of(task) == components
    ]
    return task.id


# ---------------------------------------------------------------------------
# D1: a grower past the catch-up is listed with its next herd round.
# ---------------------------------------------------------------------------
async def test_a_grower_past_the_catch_up_is_listed_with_its_next_herd_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A male born 2026-02-10 with no ET reached 4 months on 2026-06-10,
    before the November window (from 2026-07-04): no kids' round takes him,
    and the 1 May 2027 ET + HS round is his first ET ask. FMD likewise waits
    for 1 March 2027. The November sweep's PPR and Goat Pox rounds do ask
    him, so those programmes are not gaps."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int((await make_kid(client, headers, "GROW-ET", sex="M", born=GROWER_BORN))["id"])
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, printed = await _report(script, farm_id)

    assert gaps.catch_up_from == date(2026, 7, 4)
    assert (FARM_DAY.replace(day=1) - gaps.catch_up_from).days == COHORT_CATCH_UP_DAYS
    missed = _missed(gaps)
    assert set(missed) == {(grower, "FMD"), (grower, ET)}
    et = missed[(grower, ET)]
    assert (et.tag, et.bucket, et.first_dose_on, et.age_months, et.adult) == (
        "GROW-ET",
        "MALE_KIDS",
        date(2026, 6, 10),
        9,
        False,
    )
    assert et.next_round == script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    fmd = missed[(grower, "FMD")]
    assert fmd.first_dose_on == date(2026, 5, 10)
    assert fmd.next_round == script["NextHerdRound"](date(2027, 3, 1), "fmd_vaccination_round")
    assert printed[0] == (
        f'farm={farm_id} farm_date=2026-11-25 this_month="November 2026" '
        'next_month="December 2026" catch_up_from=2026-07-04'
    )
    assert _section(printed, script["SECTION_MISSED"]) == [
        'tag="GROW-ET" bucket=MALE_KIDS programme="FMD" first_dose=2026-05-10 age_months=9 '
        "next_herd_round=2027-03-01 series=fmd_vaccination_round",
        'tag="GROW-ET" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" first_dose=2026-06-10 '
        "age_months=9 next_herd_round=2027-05-01 series=et_hs_premonsoon_round",
    ]
    assert "  1. Missed by the kids' course: 2" in printed


async def test_rounds_the_grower_is_excluded_from_leave_the_next_cycle(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Excluded from November's Goat Pox and PPR rounds (they no longer ask
    him), the grower's next Goat Pox round is 1 Nov 2027 (this month's is
    issued) and his next PPR round the farm's anniversary, 2027-11-25."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-POX", sex="M", born=GROWER_BORN))["id"]
    )
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    for title_key in ("goat_pox_round", "ppr_vaccination_round"):
        (task,) = await herd_rounds(farm_id, title_key)
        excluded = await client.post(
            f"/api/health/rounds/{task.id}/exclusions",
            json={"animal_ids": [grower], "reason": "Vet visit postponed"},
            headers=headers,
        )
        assert excluded.status_code == 200, excluded.text

    gaps, _printed = await _report(script, farm_id)

    missed = _missed(gaps)
    next_round = script["NextHerdRound"]
    assert missed[(grower, "Goat Pox")].next_round == next_round(
        date(2027, 11, 1), "goat_pox_round"
    )
    assert missed[(grower, "PPR")].next_round == next_round(
        date(2027, 11, 25), "ppr_vaccination_round"
    )


async def test_next_herd_rounds_follow_the_cadence_calendar(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the sweep, this month's Goat Pox round and the first PPR round
    are the next sweep's; after it, the following cycle. On 10 March 2027
    with March's FMD round issued, the next FMD round is September's."""
    script = _load()
    headers, farm_id = await _farm(client)
    await make_kid(client, headers, "GROW-CAL", sex="F", born=GROWER_BORN)
    next_round = script["NextHerdRound"]
    names = ["FMD", "PPR", "Goat Pox", ET, "CCPP"]

    async def rounds_on(day: date) -> dict[str, Any]:
        async with get_sessionmaker()() as db:
            found = await script["next_herd_rounds"](db, farm_id, day, names)
            await db.rollback()
        return dict(found)

    assert await rounds_on(FARM_DAY) == {
        "FMD": next_round(date(2027, 3, 1), "fmd_vaccination_round"),
        "PPR": next_round(FARM_DAY, "ppr_vaccination_round", next_sweep=True),
        "Goat Pox": next_round(FARM_DAY, "goat_pox_round", next_sweep=True),
        ET: next_round(date(2027, 5, 1), "et_hs_premonsoon_round"),
        # Not a course programme, but the calendar gives it too.
        "CCPP": next_round(date(2027, 1, 1), "ccpp_round"),
    }
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    after = await rounds_on(FARM_DAY)
    assert after["Goat Pox"] == next_round(date(2027, 11, 1), "goat_pox_round")
    assert after["PPR"] == next_round(date(2027, 11, 25), "ppr_vaccination_round")

    march = date(2027, 3, 10)
    assert (await rounds_on(march))["FMD"] == next_round(
        march, "fmd_vaccination_round", next_sweep=True
    )
    freeze_business_date(monkeypatch, march)
    await run_ensure(farm_id)
    assert (await rounds_on(march))["FMD"] == next_round(date(2027, 9, 1), "fmd_vaccination_round")


async def test_a_backdated_dose_takes_the_grower_off_the_missed_list(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The remedy for a dose given before records began: recorded with its
    real date (10 days after the 4-month date), it is a valid ET dose, so
    section 1 no longer lists ET. Its booster date (+25 days, 2026-07-07)
    falls in November's window, so section 3 lists the booster."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-BACK", sex="M", born=GROWER_BORN))["id"]
    )
    await seed_dose(farm_id, grower, ET, date(2026, 6, 20))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, printed = await _report(script, farm_id)

    assert set(_missed(gaps)) == {(grower, "FMD")}
    (booster,) = gaps.boosters
    assert (booster.animal_id, booster.programme, booster.dose_on, booster.booster_on) == (
        grower,
        ET,
        date(2026, 6, 20),
        date(2026, 7, 15),
    )
    assert booster.round_month == date(2026, 11, 1)
    assert not booster.adult
    assert _section(printed, script["SECTION_BOOSTERS"]) == [
        'tag="GROW-BACK" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-06-20 '
        'booster=2026-07-15 age_months=9 round="November 2026"'
    ]


async def test_an_early_dose_is_no_remedy(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ET dose recorded at 2 months (more than 14 days before the 4-month
    age) is not a valid course dose: the grower stays listed."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-EARLY", sex="M", born=GROWER_BORN))["id"]
    )
    await seed_dose(farm_id, grower, ET, date(2026, 4, 10))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, _printed = await _report(script, farm_id)

    assert (grower, ET) in _missed(gaps)
    assert gaps.boosters == ()


async def test_added_by_hand_to_the_four_month_round_the_grower_is_asked_for_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checklist's remedy: added with a reason to November's 4-month
    round (which a kid born 2026-07-01 put on the board), the grower is asked
    for ET there, and section 1 then drops him (an open round asks him). In
    the 3-month round his recorded FMD dose is credited and only PPR and
    Goat Pox are asked."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-ADD", sex="M", born=GROWER_BORN))["id"]
    )
    await seed_dose(farm_id, grower, "FMD", date(2026, 5, 15))
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_round = await _round_id(farm_id, [ET])
    three_months = await _round_id(farm_id, ["FMD", "PPR", "Goat Pox"])
    before, _printed = await _report(script, farm_id)
    assert (grower, ET) in _missed(before)

    reason = "Past the kids' catch-up with no ET (go-live gap report)"
    for task_id in (et_round, three_months):
        added = await client.post(
            f"/api/health/rounds/{task_id}/targets",
            json={"animal_ids": [grower], "reason": reason},
            headers=headers,
        )
        assert added.status_code == 200, added.text

    progress = await client.get(f"/api/health/rounds/{et_round}", headers=headers)
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert body["required_components"] == [ET]
    (row,) = [target for target in body["targets"] if target["animal_id"] == grower]
    assert row["covered_components"] == []
    assert row["inclusion_reason"] == reason
    assert body["remaining_units"] == 2  # the July kid and the grower
    three = await client.get(f"/api/health/rounds/{three_months}", headers=headers)
    assert three.status_code == 200, three.text
    (row,) = [target for target in three.json()["targets"] if target["animal_id"] == grower]
    assert row["covered_components"] == ["FMD"]
    assert row["earlier_dose_components"] == ["FMD"]

    after, _printed = await _report(script, farm_id)
    assert (grower, ET) not in _missed(after)


async def test_section_one_skips_quarantine_arrivals_and_unknown_birth_dates(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Batch quarantine arrivals follow their protocol and an animal with no
    birth date has no first-dose date: neither is in section 1. A sold
    grower is not either."""
    script = _load()
    headers, farm_id = await _farm(client)
    await make_animal(client, headers, "ADULT-NODOB")
    batch_id = await purchase_batch(client, headers, date(2026, 11, 20), count=2)
    sold = json_int((await make_kid(client, headers, "GROW-SOLD", sex="M", born=GROWER_BORN))["id"])
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE animals SET status = 'SOLD', status_date = :day WHERE id = :id"),
            {"day": date(2026, 11, 1), "id": sold},
        )
        # The arrivals' estimated birth dates put them past every first-dose
        # age: only their batch quarantine keeps them off the list.
        arrivals = (
            await db.execute(
                text(
                    "SELECT coalesce(date_of_birth, estimated_dob), current_bucket "
                    "FROM animals WHERE purchase_batch_id = :batch"
                ),
                {"batch": batch_id},
            )
        ).all()
        await db.commit()
    assert len(arrivals) == 2
    assert all(dob is not None and dob < date(2026, 3, 1) for dob, _bucket in arrivals)
    assert {bucket for _dob, bucket in arrivals} == {"QUARANTINE"}

    gaps, printed = await _report(script, farm_id)

    assert gaps.missed == ()
    assert "  1. Missed by the kids' course: 0" in printed


# ---------------------------------------------------------------------------
# D2: the kids' rounds of this and next month will list unrecorded first doses.
# ---------------------------------------------------------------------------
async def test_a_four_month_old_with_no_ppr_is_in_section_two(client: httpx.AsyncClient) -> None:
    """A kid born 2026-07-20 reached 3 months on 2026-10-20, inside
    November's window: November's 3-month round asks it for FMD, PPR and
    Goat Pox. Its 4-month date (2026-11-20) is after 1 Nov + 7 days, so
    December's 4-month round asks for ET. A recorded PPR dose takes PPR off
    the list."""
    script = _load()
    headers, farm_id = await _farm(client)
    kid = json_int(
        (await make_kid(client, headers, "KID-4M", sex="F", born=date(2026, 7, 20)))["id"]
    )
    dosed = json_int(
        (await make_kid(client, headers, "KID-PPR", sex="M", born=date(2026, 7, 20)))["id"]
    )
    await seed_dose(farm_id, dosed, "PPR", date(2026, 10, 25))

    gaps, printed = await _report(script, farm_id)

    due = {(item.animal_id, item.programme): item for item in gaps.first_doses}
    assert (kid, "PPR") in due
    assert (dosed, "PPR") not in due
    ppr = due[(kid, "PPR")]
    assert (ppr.first_dose_on, ppr.age_months, ppr.round_month) == (
        date(2026, 10, 20),
        4,
        date(2026, 11, 1),
    )
    assert due[(kid, ET)].round_month == date(2026, 12, 1)
    assert sorted(programme for animal, programme in due if animal == kid) == sorted(
        ["FMD", "PPR", "Goat Pox", ET]
    )
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    assert (
        'tag="KID-4M" bucket=FEMALE_KIDS programme="PPR" first_dose=2026-10-20 age_months=4 '
        'round="November 2026"'
    ) in rows
    assert (
        'tag="KID-4M" bucket=FEMALE_KIDS programme="Enterotoxaemia (ET)" first_dose=2026-11-20 '
        'age_months=4 round="December 2026"'
    ) in rows
    # Neither kid is a gap: the kids' rounds take them.
    assert gaps.missed == ()


# ---------------------------------------------------------------------------
# D3: an adult's lone recorded dose puts it in a booster round.
# ---------------------------------------------------------------------------
async def test_an_adult_whose_only_fmd_dose_is_from_september_is_in_section_three(
    client: httpx.AsyncClient,
) -> None:
    """The September 2026 FMD round's dose (2026-09-01) is the adult's only
    recorded FMD: its booster date, 2026-09-26, falls in November's window,
    so November's FMD booster round lists the doe. A doe with an earlier
    recorded dose as well is boosted and not listed; one with no birth date
    is listed with an unknown age."""
    script = _load()
    headers, farm_id = await _farm(client)
    doe = json_int(
        (await make_animal(client, headers, "DOE-FMD", date_of_birth="2023-03-01"))["id"]
    )
    primed = json_int(
        (await make_animal(client, headers, "DOE-PRIMED", date_of_birth="2022-01-10"))["id"]
    )
    unknown = json_int((await make_animal(client, headers, "DOE-NODOB"))["id"])
    for animal in (doe, primed, unknown):
        await seed_dose(farm_id, animal, "FMD", date(2026, 9, 1))
    await seed_dose(farm_id, primed, "FMD", date(2026, 3, 2))

    gaps, printed = await _report(script, farm_id)

    boosters = {item.animal_id: item for item in gaps.boosters}
    assert set(boosters) == {doe, unknown}
    adult = boosters[doe]
    assert (adult.programme, adult.dose_on, adult.booster_on, adult.round_month) == (
        "FMD",
        date(2026, 9, 1),
        date(2026, 9, 26),
        date(2026, 11, 1),
    )
    assert (adult.age_months, adult.adult) == (44, True)
    assert (boosters[unknown].age_months, boosters[unknown].adult) == (None, False)
    rows = _section(printed, script["SECTION_BOOSTERS"])
    assert rows == [
        'tag="DOE-FMD" bucket=FOUNDATION programme="FMD" dose=2026-09-01 booster=2026-09-26 '
        'age_months=44 round="November 2026" adult',
        'tag="DOE-NODOB" bucket=FOUNDATION programme="FMD" dose=2026-09-01 booster=2026-09-26 '
        'age_months=unknown round="November 2026"',
    ]


async def test_a_vet_dated_lone_dose_is_listed_in_the_vets_month(client: httpx.AsyncClient) -> None:
    """The booster date is the vet-set next-due date when the dose carries
    one (hfu-03): 2026-12-05 falls in December's window only."""
    script = _load()
    headers, farm_id = await _farm(client)
    doe = json_int(
        (await make_animal(client, headers, "DOE-VET", date_of_birth="2024-01-01"))["id"]
    )
    await seed_dose(farm_id, doe, "Goat Pox", date(2026, 11, 2), next_due=date(2026, 12, 5))

    gaps, _printed = await _report(script, farm_id)

    (booster,) = gaps.boosters
    assert (booster.booster_on, booster.round_month, booster.adult) == (
        date(2026, 12, 5),
        date(2026, 12, 1),
        True,
    )


# ---------------------------------------------------------------------------
# After the sweep: a round already on the board lists only its snapshot.
# ---------------------------------------------------------------------------
NOV = date(2026, 11, 1)
DEC = date(2026, 12, 1)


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


async def _young_stock_round(farm_id: int, title_key: str, components: list[str]) -> int:
    (task,) = [
        task for task in await herd_rounds(farm_id, title_key) if components_of(task) == components
    ]
    return task.id


async def _add_to_round(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int
) -> dict[str, Any]:
    reason = "Not on this round's list (go-live gap report)"
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [animal_id], "reason": reason},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    (row,) = [target for target in progress.json()["targets"] if target["animal_id"] == animal_id]
    assert row["inclusion_reason"] == reason
    return dict(row)


async def test_a_dose_backdated_after_the_sweep_shows_no_booster_round_until_added(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checklist's order: sweep, report, then record the section-1
    grower's real ET dose (2026-06-20, booster 2026-07-15). November's ET
    booster round was issued at the sweep (for OTHER's lone dose) and does
    not list him, and December's window starts 2026-08-03: no booster round
    will ask. Section 3 says so (round=none), names the 1 May ET + HS round
    and November's open booster round to add him to. Added there with a
    reason, he is asked for the booster, and the report names that round."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int((await make_kid(client, headers, "GROW", sex="M", born=GROWER_BORN))["id"])
    other = json_int(
        (await make_kid(client, headers, "OTHER", sex="M", born=date(2026, 2, 12)))["id"]
    )
    await seed_dose(farm_id, other, ET, date(2026, 7, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_booster = await _young_stock_round(farm_id, BOOSTER, [ET])
    before, _printed = await _report(script, farm_id)
    assert (grower, ET) in _missed(before)
    (listed,) = before.boosters
    assert (listed.animal_id, listed.round_month, listed.asked_by) == (other, NOV, et_booster)

    await _record_dose(client, headers, grower, ET, date(2026, 6, 20))
    await run_ensure(farm_id)  # a later sweep the same month adds nobody

    after, printed = await _report(script, farm_id)
    assert (grower, ET) not in _missed(after)
    boosters = {item.animal_id: item for item in after.boosters}
    gap = boosters[grower]
    assert (gap.booster_on, gap.round_month, gap.asked_by, gap.add_to) == (
        date(2026, 7, 15),
        None,
        None,
        NOV,
    )
    assert gap.next_round == script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    assert boosters[other].round_month == NOV
    assert _section(printed, script["SECTION_BOOSTERS"]) == [
        'tag="GROW" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-06-20 '
        "booster=2026-07-15 age_months=9 round=none next_herd_round=2027-05-01 "
        'series=et_hs_premonsoon_round add_to="November 2026"',
        'tag="OTHER" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-07-01 '
        'booster=2026-07-26 age_months=9 round="November 2026"',
    ]

    row = await _add_to_round(client, headers, et_booster, grower)
    assert row["covered_components"] == []  # asked for the booster

    added, printed = await _report(script, farm_id)
    (asked,) = [item for item in added.boosters if item.animal_id == grower]
    assert (asked.round_month, asked.asked_by, asked.add_to) == (NOV, et_booster, None)
    assert (
        'tag="GROW" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-06-20 '
        'booster=2026-07-15 age_months=9 round="November 2026"'
    ) in _section(printed, script["SECTION_BOOSTERS"])


async def test_a_booster_date_in_both_windows_goes_to_next_months_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lone ET dose recorded after the sweep, dated 2026-10-01 (booster
    2026-10-26, in November's and December's windows): November's booster
    round does not list him, so section 3 names December's, and December's
    sweep does list him."""
    script = _load()
    headers, farm_id = await _farm(client)
    late = json_int((await make_kid(client, headers, "LATE", sex="M", born=GROWER_BORN))["id"])
    other = json_int(
        (await make_kid(client, headers, "OTHER", sex="M", born=date(2026, 2, 12)))["id"]
    )
    await seed_dose(farm_id, other, ET, date(2026, 7, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    await _record_dose(client, headers, late, ET, date(2026, 10, 1))

    gaps, printed = await _report(script, farm_id)

    (due,) = [item for item in gaps.boosters if item.animal_id == late]
    assert (due.booster_on, due.round_month, due.asked_by) == (date(2026, 10, 26), DEC, None)
    assert (
        'tag="LATE" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-10-01 '
        'booster=2026-10-26 age_months=9 round="December 2026"'
    ) in _section(printed, script["SECTION_BOOSTERS"])
    freeze_business_date(monkeypatch, DEC)
    await run_ensure(farm_id)
    december = [
        task
        for task in await herd_rounds(farm_id, BOOSTER)
        if components_of(task) == [ET] and task.due_date >= DEC
    ]
    assert len(december) == 1
    async with get_sessionmaker()() as db:
        targets = (
            await db.execute(
                text("SELECT animal_id FROM health_round_targets WHERE task_id = :task"),
                {"task": december[0].id},
            )
        ).scalars()
        assert set(targets) == {late}


async def test_a_kid_excluded_from_its_kids_round_is_labelled_by_the_round_still_asking(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2026-04-20 (3-month date 2026-07-20, in November's window
    only) is excluded from November's 3-month round. The PPR and Goat Pox
    herd rounds still ask it, and section 2 names them; nothing asks for its
    FMD, and no later kids' round will, so FMD is a section-1 gap with
    March's FMD round (it is on the round's list, so it cannot be added
    again). Its ET (2026-08-20) is November's 4-month round's."""
    script = _load()
    headers, farm_id = await _farm(client)
    kid = json_int((await make_kid(client, headers, "EXCL", sex="F", born=date(2026, 4, 20)))["id"])
    await make_animal(client, headers, "DOE", date_of_birth="2023-01-15")
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    three_month = await _young_stock_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"])
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, [ET])
    (ppr_round,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    (pox_round,) = await herd_rounds(farm_id, "goat_pox_round")
    excluded = await client.post(
        f"/api/health/rounds/{three_month}/exclusions",
        json={"animal_ids": [kid], "reason": "Lame on the day, vet to see"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text

    gaps, printed = await _report(script, farm_id)

    due = {item.programme: item for item in gaps.first_doses if item.animal_id == kid}
    assert (due["PPR"].round_month, due["PPR"].series, due["PPR"].asked_by) == (
        NOV,
        "ppr_vaccination_round",
        ppr_round.id,
    )
    assert (due["Goat Pox"].series, due["Goat Pox"].asked_by) == ("goat_pox_round", pox_round.id)
    assert (due[ET].round_month, due[ET].series, due[ET].asked_by) == (NOV, None, four_month)
    assert "FMD" not in due
    (fmd,) = [item for item in gaps.missed if item.animal_id == kid]
    assert (fmd.programme, fmd.first_dose_on, fmd.add_to) == ("FMD", date(2026, 7, 20), None)
    assert fmd.next_round == script["NextHerdRound"](date(2027, 3, 1), "fmd_vaccination_round")
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    assert (
        'tag="EXCL" bucket=FEMALE_KIDS programme="PPR" first_dose=2026-07-20 age_months=7 '
        'round="November 2026" series=ppr_vaccination_round'
    ) in rows
    assert (
        'tag="EXCL" bucket=FEMALE_KIDS programme="Enterotoxaemia (ET)" first_dose=2026-08-20 '
        'age_months=7 round="November 2026"'
    ) in rows


async def test_a_kid_registered_after_the_sweep_is_a_gap_until_added_to_the_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2026-04-15 registered after the November sweep (3-month
    date 2026-07-15, in November's window only) is in no round: section 1
    lists FMD, PPR and Goat Pox with November's open 3-month round to add it
    to. Added there with a reason, it is asked for all three, and section 2
    then names that round. Its ET (2026-08-15) is November's 4-month round's:
    no kid was due ET at the sweep, so that round is not on the board yet,
    and the next sweep issues it with the late kid on it."""
    script = _load()
    headers, farm_id = await _farm(client)
    await make_kid(client, headers, "ON-TIME", sex="F", born=date(2026, 7, 20))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    three_month = await _young_stock_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"])
    late = json_int(
        (await make_kid(client, headers, "LATE-KID", sex="F", born=date(2026, 4, 15)))["id"]
    )

    gaps, printed = await _report(script, farm_id)

    missed = {item.programme: item for item in gaps.missed if item.animal_id == late}
    assert set(missed) == {"FMD", "PPR", "Goat Pox"}
    assert {item.add_to for item in missed.values()} == {NOV}
    assert (
        'tag="LATE-KID" bucket=FEMALE_KIDS programme="FMD" first_dose=2026-07-15 age_months=7 '
        'next_herd_round=2027-03-01 series=fmd_vaccination_round add_to="November 2026"'
    ) in _section(printed, script["SECTION_MISSED"])
    (et,) = [item for item in gaps.first_doses if item.animal_id == late]
    assert (et.programme, et.round_month, et.asked_by) == (ET, NOV, None)
    assert not [
        task for task in await herd_rounds(farm_id, FIRST_DOSE) if components_of(task) == [ET]
    ]
    await run_ensure(farm_id)
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, [ET])
    async with get_sessionmaker()() as db:
        targets = (
            await db.execute(
                text("SELECT animal_id FROM health_round_targets WHERE task_id = :task"),
                {"task": four_month},
            )
        ).scalars()
        assert set(targets) == {late}

    row = await _add_to_round(client, headers, three_month, late)
    assert row["covered_components"] == []

    added, _printed = await _report(script, farm_id)
    assert not [item for item in added.missed if item.animal_id == late]
    asked = {item.programme: item for item in added.first_doses if item.animal_id == late}
    for programme in ("FMD", "PPR", "Goat Pox"):
        assert (asked[programme].round_month, asked[programme].asked_by) == (NOV, three_month)


# ---------------------------------------------------------------------------
# It never writes.
# ---------------------------------------------------------------------------
_FINGERPRINT = """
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


async def _fingerprint() -> str:
    async with get_sessionmaker()() as db:
        value = (await db.execute(text(_FINGERPRINT))).scalar_one()
        await db.rollback()
    return str(value)


async def test_the_report_changes_no_rows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int((await make_kid(client, headers, "GROW-RO", sex="M", born=GROWER_BORN))["id"])
    await make_kid(client, headers, "KID-RO", sex="F", born=date(2026, 7, 20))
    doe = json_int((await make_animal(client, headers, "DOE-RO", date_of_birth="2023-03-01"))["id"])
    await seed_dose(farm_id, doe, "FMD", date(2026, 9, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    before = await _fingerprint()

    gaps, _printed = await _report(script, farm_id)
    everything = await script["report"](get_sessionmaker(), as_of=FARM_DAY, emit=lambda _l: None)

    assert (grower, ET) in _missed(gaps)
    assert gaps.first_doses and gaps.boosters
    assert farm_id in {item.farm_id for item in everything}
    assert await _fingerprint() == before


async def test_its_transactions_refuse_writes() -> None:
    """Every report transaction is READ ONLY, and its own engine opens each
    connection with default_transaction_read_only."""
    script = _load()
    async with get_sessionmaker()() as db:
        await script["_read_only"](db)
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await db.execute(text("UPDATE farms SET name = name"))
        await db.rollback()
    settings = SimpleNamespace(
        migration_database_url=None,
        database_url="postgresql+asyncpg://report@localhost:5432/goatfarm",
        migration_statement_timeout_ms=60_000,
        db_sslmode="disable",
        db_sslrootcert_path=None,
    )
    captured: dict[str, Any] = {}

    def fake_engine(url: str, **kwargs: Any) -> object:
        captured.update(url=url, **kwargs)
        return object()

    script["_engine_for"].__globals__["create_async_engine"] = fake_engine
    script["_engine_for"].__globals__["database_ssl_connect_arg"] = lambda _settings: False
    script["_engine_for"](settings)
    assert captured["url"] == settings.database_url
    assert captured["connect_args"]["server_settings"] == {
        "statement_timeout": "60000",
        "default_transaction_read_only": "on",
    }


async def test_an_unknown_farm_id_is_reported(client: httpx.AsyncClient) -> None:
    script = _load()
    _headers, farm_id = await _farm(client)
    printed: list[str] = []
    reports = await script["report"](
        get_sessionmaker(), farm_ids=[farm_id, 2_000_000_000], as_of=FARM_DAY, emit=printed.append
    )
    assert [gaps.farm_id for gaps in reports] == [farm_id]
    assert printed[0] == "farm=2000000000 not found"


def test_main_prints_the_totals_and_what_to_do(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load()
    next_round = script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    missed = script["MissedDose"](1, "G", "MALE_KIDS", ET, date(2026, 6, 10), 9, False, next_round)
    due = script["FirstDoseDue"](2, "K", "FEMALE_KIDS", "PPR", FARM_DAY, 4, date(2026, 11, 1))
    adult = script["BoosterDue"](
        3,
        "D",
        "FOUNDATION",
        "FMD",
        date(2026, 9, 1),
        date(2026, 9, 26),
        date(2026, 11, 1),
        44,
        True,
    )
    # A lone dose no booster round will ask for (round=none), an adult's: it
    # is counted with the unasked boosters, not as an adult in a round.
    unasked = script["BoosterDue"](
        4,
        "U",
        "FOUNDATION",
        ET,
        date(2026, 6, 20),
        date(2026, 7, 15),
        None,
        40,
        True,
        next_round=next_round,
        add_to=date(2026, 11, 1),
    )
    gaps = script["FarmGaps"](7, FARM_DAY, (missed,), (due,), (adult, unasked))

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return [gaps]

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", "7"]) == 0
    captured = capsys.readouterr()
    assert (
        "Vaccination gap report (read-only): farms=1 missed=1 first_doses_due=1 "
        "boosters_due=2 adult_boosters=1"
    ) in captured.out
    assert "1 first dose(s) no round asks for and no kids' round will" in captured.err
    assert "1 booster(s) no round asks for and no booster round will (round=none)" in (captured.err)
    assert "1 adult(s) in a booster round" in captured.err
    assert "Nothing was written." in captured.err
    assert script["lines"](gaps)[-1] == (
        '    tag="U" bucket=FOUNDATION programme="Enterotoxaemia (ET)" dose=2026-06-20 '
        "booster=2026-07-15 age_months=40 round=none next_herd_round=2027-05-01 "
        'series=et_hs_premonsoon_round add_to="November 2026" adult'
    )


def test_the_farm_scope_is_always_explicit(capsys: pytest.CaptureFixture[str]) -> None:
    parse = _load()["_parse_args"]
    assert parse(["--farm-id", "7", "--farm-id", "9"]).farm_ids == [7, 9]
    assert parse(["--all-farms"]).farm_ids is None
    for argv in ([], ["--farm-id", "7", "--all-farms"], ["--farm-id", "7", "--apply"]):
        with pytest.raises(SystemExit):
            parse(argv)
    capsys.readouterr()


def test_the_production_image_carries_the_report() -> None:
    """The documented command runs the script inside the migrate container."""
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert (
        "COPY backend/scripts/report_vaccination_gaps.py ./scripts/report_vaccination_gaps.py"
        in dockerfile
    )
    assert "!backend/scripts/report_vaccination_gaps.py" in dockerignore


# ---------------------------------------------------------------------------
# D4: the upgrade notes, the field checklist and the diagnostic header.
# ---------------------------------------------------------------------------
def _squash(value: str) -> str:
    return " ".join(value.split())


def _markdown_section(path: Path, heading: str) -> str:
    """The body of ``heading`` up to the next heading of the same or a higher level."""
    source = path.read_text(encoding="utf-8")
    level = heading.split(" ", 1)[0]
    match = re.search(
        rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{len(level)}}} |\Z)", source, re.M | re.S
    )
    assert match is not None, f"{path.name}: no {heading!r}"
    return match.group(1)


def _commands(section: str, script_name: str) -> list[list[str]]:
    """The arguments of each ``python scripts/<script_name> ...`` command in
    the section's fenced code blocks (continuation lines joined)."""
    found = []
    for block in re.findall(r"^\s*```[a-z]*\n(.*?)^\s*```", section, re.M | re.S):
        for line in block.replace("\\\n", " ").splitlines():
            if f"scripts/{script_name}" not in line:
                continue
            words = shlex.split(line)
            start = next(
                index for index, word in enumerate(words) if word.endswith(f"scripts/{script_name}")
            )
            assert words[start - 1].endswith("python"), line
            found.append(words[start + 1 :])
    return found


def test_the_deployment_notes_name_both_retention_settings_and_the_run_order() -> None:
    notes = _markdown_section(REPO_ROOT / "docs" / "deployment.md", "## Upgrade notes")
    flat = _squash(notes)
    assert "GOATFARM_RETENTION_TERMINAL_TASK_DAYS" in flat
    assert "GOATFARM_RETENTION_CADENCE_ROUND_DAYS" in flat
    assert re.search(
        r"above 1,?200.{0,200}GOATFARM_RETENTION_CADENCE_ROUND_DAYS.{0,120}refuses to boot", flat
    ), "the >1200 retention boot refusal is not explained"
    order = [
        flat.find("diagnose_suppressed_herd_rounds.sql"),
        flat.find("repair_round_quarantine_targets.py"),
        flat.find("report_vaccination_gaps.py"),
    ]
    assert -1 not in order and order == sorted(order), order
    assert f"{COHORT_CATCH_UP_DAYS}-day catch-up" in flat
    assert "field-workflows.md#going-live-with-health-records" in flat
    for argv in _commands(notes, "report_vaccination_gaps.py"):
        _load()["_parse_args"](argv)


def test_the_go_live_checklist_names_the_repair_and_the_report() -> None:
    checklist = _markdown_section(
        REPO_ROOT / "docs" / "field-workflows.md", "## Going live with health records"
    )
    flat = _squash(checklist)
    repair = _commands(checklist, "repair_round_quarantine_targets.py")
    report = _commands(checklist, "report_vaccination_gaps.py")
    assert ["--farm-id", "7"] in repair
    assert ["--farm-id", "7", "--apply"] in repair
    assert report == [["--farm-id", "7"]]
    parse_repair = runpy.run_path(_REPAIR, run_name="hfu_06_repair_args")["_parse_args"]
    for argv in repair:
        parse_repair(argv)
    script = _load()
    for argv in report:
        script["_parse_args"](argv)
    # The checklist names the report's sections as it prints them.
    for title in (script["SECTION_MISSED"], script["SECTION_FIRST_DOSES"]):
        assert title.split(". ", 1)[1] in flat, title
    assert script["SECTION_BOOSTERS"].split(". ", 1)[1] in flat
    for programme in ("FMD", "PPR", "ET", "Goat Pox", "CCPP", "HS", "deworming"):
        assert programme in flat, programme
    # The fields the remedies act on, as the report prints them, and the
    # round panel's own button for adding an animal the round does not list.
    for field in ("next_herd_round=", "add_to=", "round=none", "round=", "series="):
        assert f"`{field}`" in flat, field
    assert '"Add an animal to this round" with a reason' in flat
    assert "registered after the sweep" in flat
    assert "duties-05" in flat
    # Linked from the deployment notes and back.
    assert "deployment.md#" in flat


def test_the_diagnostic_header_warns_of_what_it_does_not_predict() -> None:
    sql = (SCRIPTS / "diagnose_suppressed_herd_rounds.sql").read_text(encoding="utf-8")
    header = _squash(" ".join(line[2:] for line in sql.split("WITH params AS", 1)[0].splitlines()))
    assert "west of UTC" in header
    assert "off-app" in header
    assert re.search(r"only stock is .{0,60}quarantine.{0,200}pre-credited", header), header


def test_the_retention_example_is_conditional() -> None:
    retention = _squash((REPO_ROOT / "docs" / "data-retention.md").read_text(encoding="utf-8"))
    assert "would have been deleted under the old 365-day default" in retention
    assert "was deleted by the sweep on 31 August 2028" not in retention
