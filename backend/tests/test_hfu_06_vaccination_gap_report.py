"""hfu-06: the go-live vaccination gap report, checklist and upgrade notes.

backend/scripts/report_vaccination_gaps.py lists, read-only, what the duty
board will miss or repeat on a farm that has just started keeping health
records in the app:

* D1: a grower past the kids' 240-day catch-up (120 before hfu-08) with no
  recorded dose is in no kids' round; its first ask is the next whole-herd
  round (section 1, which names that round);
* D2: the kids' rounds of this and next month list every grower with no
  recorded valid dose, so a dose given off-app is asked again (section 2);
* D3: a lone recorded FMD or ET dose puts an adult in a booster round
  (section 3, flagged ``adult``; Goat Pox has no booster since health-07).

D4 is documentation: the deployment notes (retention settings, run order),
the field checklist, and the diagnostic SQL header.

The farm date is pinned to 2026-11-25 (the November window starts on
2026-03-06; on 2026-07-04 before hfu-08's 240-day catch-up, register Q2 and
Q6, and the births and doses on a window's edge moved back with it), in the
past so linked health events can be recorded. A grower past the 4-month
vaccines' catch-up is now over 12 months old on that day, an adult line;
the hfu-15 cases that need a grower's held-back line are read on
2026-11-02 (NOV_2ND), when a kid born 2025-11-03 is past it and not yet 12
months old.

health-07 re-baseline (register H07-VALUES, Q6): ET is first given at 2
months, FMD, PPR and Goat Pox at 4; FMD and ET are boosted 28 days later.

herd-vaccines-01-cadence re-baseline: there is no November Goat Pox round
and no anniversary PPR round. A farm with no 15 December round gets its
first PPR and Goat Pox rounds at a session (none from 17 November), so the
cases whose herd rounds ask in November are swept on 1 November (NOV_1ST,
read on 2 November) or 15 November (NOV_15TH, read on 25 November); a goat
the first rounds hold waits for the 15 December round.
"""

import asyncio
import os
import re
import runpy
import shlex
import subprocess
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

from app.db import get_sessionmaker
from app.services.young_stock import COHORT_CATCH_UP_DAYS

from .conftest import database_direct_url, owner_with_farm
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
_REPAIR = str(SCRIPTS / "repair_round_quarantine_targets.py")

FARM_DAY = date(2026, 11, 25)
# hfu-08: past ET's 240-day catch-up, not FMD's (2026-02-10 before).
GROWER_BORN = date(2025, 12, 10)
# hfu-08: past both catch-ups, and 13 months old on FARM_DAY.
PAST_GROWER_BORN = date(2025, 10, 10)
# hfu-08: past both catch-ups and 11 months old on NOV_2ND.
NOV_2ND = date(2026, 11, 2)
HELD_GROWER_BORN = date(2025, 11, 3)
# herd-vaccines-01-cadence: the sessions that issue a farm's first rounds,
# and the 15 December rounds' day.
NOV_1ST = date(2026, 11, 1)
NOV_15TH = date(2026, 11, 15)
DEC_15TH = date(2026, 12, 15)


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
    """A male born 2025-12-10 with no ET reached 2 months on 2026-02-10,
    before the November window (from 2026-03-06): no kids' round takes him,
    and the 1 May 2027 ET + HS round is his first ET ask.

    hfu-08 re-baseline (register Q2 and Q6: the catch-up is 240 days, not
    120). Before, the grower was born 2026-02-10 and the window opened on
    2026-07-04, and his FMD (4 months on 2026-06-10) waited for 1 March
    2027 too. A grower past the 4-month vaccines' catch-up is now over 12
    months old (test_a_grower_past_both_catch_ups_is_an_adult_line), so
    this one's FMD (4 months on 2026-04-10) is inside the window: the
    November 4-month kids' round asks him for it, section 2."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int((await make_kid(client, headers, "GROW-ET", sex="M", born=GROWER_BORN))["id"])
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, printed = await _report(script, farm_id)

    assert gaps.catch_up_from == date(2026, 3, 6)
    assert (FARM_DAY.replace(day=1) - gaps.catch_up_from).days == COHORT_CATCH_UP_DAYS
    missed = _missed(gaps)
    assert set(missed) == {(grower, ET)}
    et = missed[(grower, ET)]
    assert (et.tag, et.bucket, et.first_dose_on, et.age_months, et.adult) == (
        "GROW-ET",
        "MALE_KIDS",
        date(2026, 2, 10),
        11,
        False,
    )
    assert et.next_round == script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    (fmd,) = [item for item in gaps.first_doses if item.programme == "FMD"]
    four_month = await _round_id(farm_id, ["FMD", "PPR", "Goat Pox"])
    assert (fmd.animal_id, fmd.first_dose_on, fmd.round_month, fmd.asked_by) == (
        grower,
        date(2026, 4, 10),
        date(2026, 11, 1),
        four_month,
    )
    assert printed[0] == (
        f'farm={farm_id} farm_date=2026-11-25 this_month="November 2026" '
        'next_month="December 2026" catch_up_from=2026-03-06'
    )
    assert _section(printed, script["SECTION_MISSED"]) == [
        'tag="GROW-ET" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" first_dose=2026-02-10 '
        "age_months=11 next_herd_round=2027-05-01 series=et_hs_premonsoon_round",
    ]
    assert "  1. Missed by the kids' course: 1 (adults: 0)" in printed


async def test_a_grower_past_both_catch_ups_is_an_adult_line(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-08 (register Q2 and Q6): a male born 2025-10-10 with no dose is
    past both catch-ups (ET's 2-month date 2025-12-10, FMD's 4-month date
    2026-02-10, both before the November window from 2026-03-06), and on
    2026-11-25 he is 13 months old, an adult line: FMD waits for 1 March
    2027 and ET for 1 May 2027. The November PPR and Goat Pox herd rounds
    ask him, so those programmes are not gaps. (herd-vaccines-01-cadence:
    the farm's first PPR and Goat Pox rounds, of the 15 November session.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-OLD", sex="M", born=PAST_GROWER_BORN))["id"]
    )
    freeze_business_date(monkeypatch, NOV_15TH)
    await run_ensure(farm_id)

    gaps, _printed = await _report(script, farm_id)

    missed = _missed(gaps)
    assert set(missed) == {(grower, "FMD"), (grower, ET)}
    fmd = missed[(grower, "FMD")]
    assert (fmd.first_dose_on, fmd.age_months, fmd.adult) == (date(2026, 2, 10), 13, True)
    assert fmd.next_round == script["NextHerdRound"](date(2027, 3, 1), "fmd_vaccination_round")
    assert missed[(grower, ET)].first_dose_on == date(2025, 12, 10)
    assert missed[(grower, ET)].next_round == script["NextHerdRound"](
        date(2027, 5, 1), "et_hs_premonsoon_round"
    )


async def test_rounds_the_grower_is_excluded_from_leave_the_next_cycle(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Excluded from November's Goat Pox and PPR rounds (they no longer ask
    him), the grower's next Goat Pox round is 1 Nov 2027 (this month's is
    issued) and his next PPR round the farm's anniversary, 2027-11-25.
    (hfu-08: born PAST_GROWER_BORN, so the herd rounds list him.)
    herd-vaccines-01-cadence re-baseline: November's rounds are the farm's
    first PPR and Goat Pox rounds (15 November); no later first round lists
    a goat they list, so his next round of each is the 15 December one."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-POX", sex="M", born=PAST_GROWER_BORN))["id"]
    )
    freeze_business_date(monkeypatch, NOV_15TH)
    await run_ensure(farm_id)
    for title_key in ("goat_pox_first_round", "ppr_first_round"):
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
    assert missed[(grower, "Goat Pox")].next_round == next_round(DEC_15TH, "goat_pox_round")
    assert missed[(grower, "PPR")].next_round == next_round(DEC_15TH, "ppr_vaccination_round")
    # Read on the session itself, with the next session (1 December) inside
    # the 15 December round's 28 days, the same.
    early, _printed = await _report(script, farm_id, as_of=NOV_15TH)
    assert _missed(early)[(grower, "PPR")].next_round == next_round(
        DEC_15TH, "ppr_vaccination_round"
    )


async def test_next_herd_rounds_follow_the_cadence_calendar(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the sweep, this month's Goat Pox round and the first PPR round
    are the next sweep's; after it, the following cycle. On 10 March 2027
    with March's FMD round issued, the next FMD round is September's.
    herd-vaccines-01-cadence re-baseline: before the 15 November sweep the
    farm's first PPR and Goat Pox rounds are its next sweep's; after it,
    the 15 December rounds (no session before them is more than 28 days
    out); on 15 December, before its sweep, those are the next sweep's, and
    after it next year's."""
    script = _load()
    headers, farm_id = await _farm(client)
    # hfu-08: past both catch-ups, so the herd rounds list it.
    await make_kid(client, headers, "GROW-CAL", sex="F", born=PAST_GROWER_BORN)
    next_round = script["NextHerdRound"]
    names = ["FMD", "PPR", "Goat Pox", ET, "CCPP"]

    async def rounds_on(day: date) -> dict[str, Any]:
        async with get_sessionmaker()() as db:
            found = await script["next_herd_rounds"](db, farm_id, day, names)
            await db.rollback()
        return dict(found)

    # cadence-jan27: the calendar no longer gives CCPP (the January round is
    # gone, register CAL-CCPP), so the report names no next round for it.
    assert await rounds_on(NOV_15TH) == {
        "FMD": next_round(date(2027, 3, 1), "fmd_vaccination_round"),
        "PPR": next_round(NOV_15TH, "ppr_first_round", next_sweep=True),
        "Goat Pox": next_round(NOV_15TH, "goat_pox_first_round", next_sweep=True),
        ET: next_round(date(2027, 5, 1), "et_hs_premonsoon_round"),
    }
    freeze_business_date(monkeypatch, NOV_15TH)
    await run_ensure(farm_id)
    after = await rounds_on(NOV_15TH)
    assert after["Goat Pox"] == next_round(DEC_15TH, "goat_pox_round")
    assert after["PPR"] == next_round(DEC_15TH, "ppr_vaccination_round")
    assert (await rounds_on(DEC_15TH))["PPR"] == next_round(
        DEC_15TH, "ppr_vaccination_round", next_sweep=True
    )
    freeze_business_date(monkeypatch, DEC_15TH)
    await run_ensure(farm_id)
    after = await rounds_on(DEC_15TH)
    assert after["Goat Pox"] == next_round(date(2027, 12, 15), "goat_pox_round")
    assert after["PPR"] == next_round(date(2027, 12, 15), "ppr_vaccination_round")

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
    real date (2026-06-20, past the 2-month date), it is a valid ET dose, so
    section 1 no longer lists ET. Its booster date (+28 days, 2026-07-18)
    falls in November's window, so section 3 lists the booster. (hfu-08:
    the grower's FMD is the November 4-month round's, so section 1 is empty;
    before, it listed his FMD.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-BACK", sex="M", born=GROWER_BORN))["id"]
    )
    await seed_dose(farm_id, grower, ET, date(2026, 6, 20))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, printed = await _report(script, farm_id)

    assert set(_missed(gaps)) == set()
    (booster,) = gaps.boosters
    assert (booster.animal_id, booster.programme, booster.dose_on, booster.booster_on) == (
        grower,
        ET,
        date(2026, 6, 20),
        date(2026, 7, 18),
    )
    assert booster.round_month == date(2026, 11, 1)
    assert not booster.adult
    assert _section(printed, script["SECTION_BOOSTERS"]) == [
        'tag="GROW-BACK" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-06-20 '
        'booster=2026-07-18 age_months=11 round="November 2026"'
    ]


async def test_an_early_dose_is_no_remedy(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ET dose recorded at 5 weeks (more than 14 days before the 2-month
    age, with no dated booster to start an early course) is not a valid
    course dose: the grower stays listed."""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-EARLY", sex="M", born=GROWER_BORN))["id"]
    )
    await seed_dose(farm_id, grower, ET, date(2026, 1, 14))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, _printed = await _report(script, farm_id)

    assert (grower, ET) in _missed(gaps)
    assert gaps.boosters == ()


async def test_added_by_hand_to_the_two_month_round_the_grower_is_asked_for_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checklist's remedy: added with a reason to November's 2-month ET
    round (which a kid born 2026-07-01 put on the board), the grower is asked
    for ET there, and section 1 then drops him (an open round asks him). In
    the 4-month round his recorded FMD dose is credited and only PPR and
    Goat Pox are asked. (hfu-08: the sweep lists him on the 4-month round
    itself, his 4-month date being inside the 240-day window, so he is
    added by hand to the 2-month round only.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-ADD", sex="M", born=GROWER_BORN))["id"]
    )
    await seed_dose(farm_id, grower, "FMD", date(2026, 6, 15))
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_round = await _round_id(farm_id, [ET])
    four_months = await _round_id(farm_id, ["FMD", "PPR", "Goat Pox"])
    before, _printed = await _report(script, farm_id)
    assert (grower, ET) in _missed(before)

    reason = "Past the kids' catch-up with no ET (go-live gap report)"
    added = await client.post(
        f"/api/health/rounds/{et_round}/targets",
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
    four = await client.get(f"/api/health/rounds/{four_months}", headers=headers)
    assert four.status_code == 200, four.text
    (row,) = [target for target in four.json()["targets"] if target["animal_id"] == grower]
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
    assert "  1. Missed by the kids' course: 0 (adults: 0)" in printed


# ---------------------------------------------------------------------------
# D2: the kids' rounds of this and next month will list unrecorded first doses.
# ---------------------------------------------------------------------------
async def test_a_four_month_old_with_no_ppr_is_in_section_two(client: httpx.AsyncClient) -> None:
    """A kid born 2026-07-20 reached 2 months on 2026-09-20, inside
    November's window: November's 2-month round asks it for ET. Its 4-month
    date (2026-11-20) is after 1 Nov + 7 days, so December's 4-month round
    asks for FMD, PPR and Goat Pox. A recorded PPR dose (counted from 7 days
    before the 4-month date, health-07) takes PPR off the list."""
    script = _load()
    headers, farm_id = await _farm(client)
    kid = json_int(
        (await make_kid(client, headers, "KID-4M", sex="F", born=date(2026, 7, 20)))["id"]
    )
    dosed = json_int(
        (await make_kid(client, headers, "KID-PPR", sex="M", born=date(2026, 7, 20)))["id"]
    )
    await seed_dose(farm_id, dosed, "PPR", date(2026, 11, 15))

    gaps, printed = await _report(script, farm_id)

    due = {(item.animal_id, item.programme): item for item in gaps.first_doses}
    assert (kid, "PPR") in due
    assert (dosed, "PPR") not in due
    ppr = due[(kid, "PPR")]
    assert (ppr.first_dose_on, ppr.age_months, ppr.round_month) == (
        date(2026, 11, 20),
        4,
        date(2026, 12, 1),
    )
    assert due[(kid, ET)].round_month == date(2026, 11, 1)
    assert sorted(programme for animal, programme in due if animal == kid) == sorted(
        ["FMD", "PPR", "Goat Pox", ET]
    )
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    assert (
        'tag="KID-4M" bucket=FEMALE_KIDS programme="PPR" first_dose=2026-11-20 age_months=4 '
        'round="December 2026"'
    ) in rows
    assert (
        'tag="KID-4M" bucket=FEMALE_KIDS programme="Enterotoxaemia (ET)" first_dose=2026-09-20 '
        'age_months=4 round="November 2026"'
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
    recorded FMD: its booster date, 2026-09-29 (28 days), falls in November's window,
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
        date(2026, 9, 29),
        date(2026, 11, 1),
    )
    assert (adult.age_months, adult.adult) == (44, True)
    assert (boosters[unknown].age_months, boosters[unknown].adult) == (None, False)
    rows = _section(printed, script["SECTION_BOOSTERS"])
    assert rows == [
        'tag="DOE-FMD" bucket=FOUNDATION programme="FMD" dose=2026-09-01 booster=2026-09-29 '
        'age_months=44 round="November 2026" adult',
        'tag="DOE-NODOB" bucket=FOUNDATION programme="FMD" dose=2026-09-01 booster=2026-09-29 '
        'age_months=unknown round="November 2026" age_unknown',
    ]


async def test_a_vet_dated_lone_dose_is_listed_in_the_vets_month(client: httpx.AsyncClient) -> None:
    """The booster date is the vet-set next-due date when the dose carries
    one (hfu-03): 2026-12-05 falls in December's window only. (FMD: Goat Pox
    has no booster since health-07.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    doe = json_int(
        (await make_animal(client, headers, "DOE-VET", date_of_birth="2024-01-01"))["id"]
    )
    await seed_dose(farm_id, doe, "FMD", date(2026, 11, 2), next_due=date(2026, 12, 5))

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
    grower's real ET dose (2026-02-20, booster 2026-03-20; hfu-08:
    2026-06-20 and 2026-07-18 before the 240-day catch-up). November's ET
    booster round was issued at the sweep (for OTHER's lone dose) and does
    not list him, and December's window starts 2026-04-05: no booster round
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

    await _record_dose(client, headers, grower, ET, date(2026, 2, 20))
    await run_ensure(farm_id)  # a later sweep the same month adds nobody

    after, printed = await _report(script, farm_id)
    assert (grower, ET) not in _missed(after)
    boosters = {item.animal_id: item for item in after.boosters}
    gap = boosters[grower]
    assert (gap.booster_on, gap.round_month, gap.asked_by, gap.add_to) == (
        date(2026, 3, 20),
        None,
        None,
        NOV,
    )
    assert gap.next_round == script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    assert boosters[other].round_month == NOV
    assert _section(printed, script["SECTION_BOOSTERS"]) == [
        'tag="GROW" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-02-20 '
        "booster=2026-03-20 age_months=11 round=none next_herd_round=2027-05-01 "
        'series=et_hs_premonsoon_round add_to="November 2026"',
        'tag="OTHER" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-07-01 '
        'booster=2026-07-29 age_months=9 round="November 2026"',
    ]

    row = await _add_to_round(client, headers, et_booster, grower)
    assert row["covered_components"] == []  # asked for the booster

    added, printed = await _report(script, farm_id)
    (asked,) = [item for item in added.boosters if item.animal_id == grower]
    assert (asked.round_month, asked.asked_by, asked.add_to) == (NOV, et_booster, None)
    assert (
        'tag="GROW" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-02-20 '
        'booster=2026-03-20 age_months=11 round="November 2026"'
    ) in _section(printed, script["SECTION_BOOSTERS"])


async def test_a_booster_date_in_both_windows_goes_to_next_months_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lone ET dose recorded after the sweep, dated 2026-10-01 (booster
    2026-10-29, in November's and December's windows): November's booster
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
    assert (due.booster_on, due.round_month, due.asked_by) == (date(2026, 10, 29), DEC, None)
    assert (
        'tag="LATE" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-10-01 '
        'booster=2026-10-29 age_months=11 round="December 2026"'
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
    """A kid born 2025-12-01 (4-month date 2026-04-01, in November's window
    only; hfu-08: born 2026-03-20 before the 240-day catch-up) is excluded
    from November's 4-month round. The PPR and Goat Pox herd rounds still
    ask it, and section 2 names them; nothing asks for its FMD, and no later
    kids' round will, so FMD is a section-1 gap with March's FMD round (it
    is on the round's list, so it cannot be added again). Its ET (2-month
    date 2026-02-01, health-07) is before November's window: a section-1
    gap with the May ET + HS round.

    herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox herd rounds
    are the 15 December ones, so the case runs on 15 Dec 2026 with the kid
    born 2026-01-01 (4-month date 2026-05-01, in December's window only; its
    ET's 2-month date 2026-03-01 is before it): December's 4-month round and
    the 15 December rounds list it, and once the kids' round excludes it the
    herd rounds still ask, as before."""
    script = _load()
    headers, farm_id = await _farm(client)
    kid = json_int((await make_kid(client, headers, "EXCL", sex="F", born=date(2026, 1, 1)))["id"])
    await make_animal(client, headers, "DOE", date_of_birth="2023-01-15")
    freeze_business_date(monkeypatch, DEC_15TH)
    await run_ensure(farm_id)
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"])
    (ppr_round,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    (pox_round,) = await herd_rounds(farm_id, "goat_pox_round")
    excluded = await client.post(
        f"/api/health/rounds/{four_month}/exclusions",
        json={"animal_ids": [kid], "reason": "Lame on the day, vet to see"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text

    gaps, printed = await _report(script, farm_id, as_of=DEC_15TH)

    due = {item.programme: item for item in gaps.first_doses if item.animal_id == kid}
    assert set(due) == {"PPR", "Goat Pox"}
    assert (due["PPR"].round_month, due["PPR"].series, due["PPR"].asked_by) == (
        DEC,
        "ppr_vaccination_round",
        ppr_round.id,
    )
    assert (due["Goat Pox"].series, due["Goat Pox"].asked_by) == ("goat_pox_round", pox_round.id)
    missed = {item.programme: item for item in gaps.missed if item.animal_id == kid}
    assert set(missed) == {"FMD", ET}
    fmd = missed["FMD"]
    assert (fmd.first_dose_on, fmd.add_to) == (date(2026, 5, 1), None)
    assert fmd.next_round == script["NextHerdRound"](date(2027, 3, 1), "fmd_vaccination_round")
    et = missed[ET]
    assert (et.first_dose_on, et.add_to) == (date(2026, 3, 1), None)
    assert et.next_round == script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    # health-fu-05 D1: the line also names the kids' round's hold, so the
    # herd round that still asks is not worked before the vet decides.
    assert (
        'tag="EXCL" bucket=FEMALE_KIDS programme="PPR" first_dose=2026-05-01 age_months=11 '
        'round="December 2026" series=ppr_vaccination_round excluded_from="December 2026" '
        "excluded_series=young_stock_first_dose_round "
        'excluded_reason="Lame on the day, vet to see"'
    ) in rows


async def test_a_kid_registered_after_the_sweep_is_a_gap_until_added_to_the_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2025-12-01 registered after the November sweep (4-month
    date 2026-04-01, in November's window only; hfu-08: born 2026-03-15
    before the 240-day catch-up; its ET course recorded) is
    in no round: section 1 lists FMD, PPR and Goat Pox with November's open
    4-month round to add it to. Added there with a reason, it is asked for
    all three, and section 2 then names that round. A kid born 2026-07-01,
    also registered after the sweep, is due its 2-month ET (2026-09-01) in
    November's 2-month round: no kid was due ET at the sweep, so that round
    is not on the board yet, and the next sweep issues it with that kid on
    it."""
    script = _load()
    headers, farm_id = await _farm(client)
    on_time = json_int(
        (await make_kid(client, headers, "ON-TIME", sex="F", born=date(2026, 6, 20)))["id"]
    )
    for given in (date(2026, 8, 20), date(2026, 9, 17)):
        await seed_dose(farm_id, on_time, ET, given)
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    four_month = await _young_stock_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"])
    late = json_int(
        (await make_kid(client, headers, "LATE-KID", sex="F", born=date(2025, 12, 1)))["id"]
    )
    # dated-repeats-and-young-stock-guards re-baseline: the course's second
    # dose carries the vet's yearly date. Without it her farm-protocol ET
    # repeat (a young female's, 4 months on: 1 October, register KNOWN-GAP)
    # puts her on November's booster-and-repeat round at the next sweep, and
    # a kid listed for ET in a month gets its FMD the next month (Q6), so the
    # round she is added to would owe her FMD instead of asking it.
    await seed_dose(farm_id, late, ET, date(2026, 5, 15))
    await seed_dose(farm_id, late, ET, date(2026, 6, 12), next_due=date(2027, 6, 12))
    late_et = json_int(
        (await make_kid(client, headers, "LATE-ET", sex="M", born=date(2026, 7, 1)))["id"]
    )

    gaps, printed = await _report(script, farm_id)

    missed = {item.programme: item for item in gaps.missed if item.animal_id == late}
    assert set(missed) == {"FMD", "PPR", "Goat Pox"}
    assert {item.add_to for item in missed.values()} == {NOV}
    assert (
        'tag="LATE-KID" bucket=FEMALE_KIDS programme="FMD" first_dose=2026-04-01 age_months=11 '
        'next_herd_round=2027-03-01 series=fmd_vaccination_round add_to="November 2026"'
    ) in _section(printed, script["SECTION_MISSED"])
    (et,) = [
        item for item in gaps.first_doses if item.animal_id == late_et and item.programme == ET
    ]
    assert (et.round_month, et.asked_by) == (NOV, None)
    assert not [
        task for task in await herd_rounds(farm_id, FIRST_DOSE) if components_of(task) == [ET]
    ]
    await run_ensure(farm_id)
    et_round = await _young_stock_round(farm_id, FIRST_DOSE, [ET])
    async with get_sessionmaker()() as db:
        targets = (
            await db.execute(
                text("SELECT animal_id FROM health_round_targets WHERE task_id = :task"),
                {"task": et_round},
            )
        ).scalars()
        assert set(targets) == {late_et}

    row = await _add_to_round(client, headers, four_month, late)
    assert row["covered_components"] == []

    added, _printed = await _report(script, farm_id)
    assert not [item for item in added.missed if item.animal_id == late]
    asked = {item.programme: item for item in added.first_doses if item.animal_id == late}
    for programme in ("FMD", "PPR", "Goat Pox"):
        assert (asked[programme].round_month, asked[programme].asked_by) == (NOV, four_month)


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
    assert _section(script["lines"](gaps), script["SECTION_BOOSTERS"])[-1] == (
        'tag="U" bucket=FOUNDATION programme="Enterotoxaemia (ET)" dose=2026-06-20 '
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
    # health-fu-05 R12: the dry-run the owner consents from names the animals.
    assert ["--farm-id", "7", "--verbose"] in repair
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


# ---------------------------------------------------------------------------
# hfu-15 D1: no add_to= for an animal excluded on purpose, or for an adult.
# ---------------------------------------------------------------------------
async def _exclude(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int, reason: str
) -> None:
    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": [animal_id], "reason": reason},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text


async def test_an_animal_excluded_on_purpose_or_an_adult_is_not_offered_a_kids_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-15 D1, read on 2026-11-02 (hfu-08 re-baseline: with the 240-day
    catch-up a grower past the 4-month vaccines' catch-up is not yet 12
    months old only early in the month; on 2026-11-25 GROW-POX was born
    2026-02-10 before). DOE-POX (born 2023-01-15) and GROW-POX (born
    2025-11-03) are excluded with a reason from the open November Goat Pox herd round,
    and neither has Goat Pox recorded. November's 4-month and 2-month kids'
    rounds are open (KID-JUL, born 2026-07-01) and list neither. Adding
    either to the 4-month round would ask for FMD, PPR and Goat Pox: their
    Goat Pox lines name the exclusion instead and carry no add_to=, and so
    does the grower's FMD line, which would offer that same round (it names
    the Goat Pox exclusion with excluded_vaccine=). DOE-FMD, an adult
    excluded from nothing, gets no add_to= either and keeps
    next_herd_round=. The grower's ET line (the 2-month round asks ET only)
    keeps add_to= (the remedy test_added_by_hand_to_the_two_month_round_...
    pins). Grower lines come before adult lines, and the header counts the
    adults.

    herd-vaccines-01-cadence re-baseline: the open November Goat Pox round
    is the farm's first one (1 November session), and no later first round
    lists a goat it lists, so both excluded goats' Goat Pox lines name the
    15 December round as their next."""
    script = _load()
    headers, farm_id = await _farm(client)
    doe = json_int(
        (await make_animal(client, headers, "DOE-POX", date_of_birth="2023-01-15"))["id"]
    )
    plain = json_int(
        (await make_animal(client, headers, "DOE-FMD", date_of_birth="2023-03-01"))["id"]
    )
    grower = json_int(
        (await make_kid(client, headers, "GROW-POX", sex="M", born=HELD_GROWER_BORN))["id"]
    )
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, NOV_1ST)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, NOV_2ND)
    (pox_round,) = await herd_rounds(farm_id, "goat_pox_first_round")
    assert pox_round.due_date.replace(day=1) == NOV
    await _round_id(farm_id, ["FMD", "PPR", "Goat Pox"])
    await _round_id(farm_id, [ET])
    await _exclude(client, headers, pox_round.id, doe, "Late pregnancy")
    await _exclude(client, headers, pox_round.id, grower, "Lame on the day, vet to see")

    gaps, printed = await _report(script, farm_id, as_of=NOV_2ND)

    assert _section(printed, script["SECTION_MISSED"]) == [
        'tag="GROW-POX" bucket=MALE_KIDS programme="FMD" first_dose=2026-03-03 age_months=11 '
        "next_herd_round=2027-03-01 series=fmd_vaccination_round "
        'excluded_from="November 2026" excluded_series=goat_pox_first_round '
        'excluded_reason="Lame on the day, vet to see" excluded_vaccine="Goat Pox"',
        'tag="GROW-POX" bucket=MALE_KIDS programme="Goat Pox" first_dose=2026-03-03 '
        "age_months=11 next_herd_round=2026-12-15 series=goat_pox_round "
        'excluded_from="November 2026" excluded_series=goat_pox_first_round '
        'excluded_reason="Lame on the day, vet to see"',
        'tag="GROW-POX" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" first_dose=2026-01-03 '
        "age_months=11 next_herd_round=2027-05-01 series=et_hs_premonsoon_round "
        'add_to="November 2026"',
        'tag="DOE-FMD" bucket=FOUNDATION programme="FMD" first_dose=2023-07-01 age_months=44 '
        "next_herd_round=2027-03-01 series=fmd_vaccination_round adult",
        'tag="DOE-FMD" bucket=FOUNDATION programme="Enterotoxaemia (ET)" first_dose=2023-05-01 '
        "age_months=44 next_herd_round=2027-05-01 series=et_hs_premonsoon_round adult",
        'tag="DOE-POX" bucket=FOUNDATION programme="FMD" first_dose=2023-05-15 age_months=45 '
        "next_herd_round=2027-03-01 series=fmd_vaccination_round adult",
        'tag="DOE-POX" bucket=FOUNDATION programme="Goat Pox" first_dose=2023-05-15 '
        "age_months=45 next_herd_round=2026-12-15 series=goat_pox_round "
        'excluded_from="November 2026" excluded_series=goat_pox_first_round '
        'excluded_reason="Late pregnancy" adult',
        'tag="DOE-POX" bucket=FOUNDATION programme="Enterotoxaemia (ET)" first_dose=2023-03-15 '
        "age_months=45 next_herd_round=2027-05-01 series=et_hs_premonsoon_round adult",
    ]
    assert "  1. Missed by the kids' course: 8 (adults: 2)" in printed
    missed = _missed(gaps)
    excluded_from = script["ExcludedFrom"]
    assert (missed[(doe, "Goat Pox")].add_to, missed[(doe, "Goat Pox")].excluded) == (
        None,
        excluded_from(pox_round.id, NOV, "goat_pox_first_round", "Late pregnancy", "Goat Pox"),
    )
    lame = excluded_from(
        pox_round.id, NOV, "goat_pox_first_round", "Lame on the day, vet to see", "Goat Pox"
    )
    assert (missed[(grower, "Goat Pox")].add_to, missed[(grower, "Goat Pox")].excluded) == (
        None,
        lame,
    )
    # The FMD line would offer the 4-month round, which asks Goat Pox too.
    assert (missed[(grower, "FMD")].add_to, missed[(grower, "FMD")].excluded) == (None, lame)
    # An adult's line names no other vaccine's exclusion: it offers no round anyway.
    assert missed[(doe, "FMD")].excluded is None
    assert missed[(plain, "FMD")].add_to is None
    assert missed[(plain, "FMD")].excluded is None
    assert (missed[(grower, ET)].add_to, missed[(grower, ET)].excluded) == (NOV, None)


async def test_section_one_counts_its_adults_and_lists_the_growers_first(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-15 R1: two adults and one grower, none with FMD or ET recorded.
    The grower's lines come first although its tag sorts last, and the
    header counts the two adults. (hfu-08: the grower's FMD is the November
    4-month round's, so it has its ET line only.) (herd-vaccines-01-cadence:
    swept at the 15 November session, whose first PPR and Goat Pox rounds
    ask the adults.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    await make_animal(client, headers, "ADA", date_of_birth="2023-02-01")
    await make_animal(client, headers, "BEA", date_of_birth="2023-05-01")
    await make_kid(client, headers, "ZED", sex="M", born=GROWER_BORN)
    freeze_business_date(monkeypatch, NOV_15TH)
    await run_ensure(farm_id)

    _gaps, printed = await _report(script, farm_id)

    assert "  1. Missed by the kids' course: 5 (adults: 2)" in printed
    tags = [row.split()[0] for row in _section(printed, script["SECTION_MISSED"])]
    assert tags == ['tag="ZED"'] + ['tag="ADA"'] * 2 + ['tag="BEA"'] * 2


async def _november_fmd_round(farm_id: int) -> int:
    """A whole-herd FMD round the farm declares on 1 Nov 2026 (the calendar's
    are in March and September): since health-07 no November herd round asks
    a vaccine with a booster, so the exclusion cases below declare one."""
    return await declare_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title=FMD_TITLE_TEMPLATE.format(month="November", year=2026),
        snapshot_day=NOV,
        title_args={"year": 2026, "month": "November", "due_date": NOV.isoformat()},
    )


async def test_a_booster_line_excluded_from_an_open_round_offers_no_round_to_add_it_to(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-15 D1 in section 3. DOE-LATE is excluded ("Late pregnancy") from
    an open FMD herd round the farm declared on 1 Nov. Her FMD dose of
    2026-02-20 (booster 2026-03-20, in November's window only; hfu-08:
    2026-06-20 before the 240-day catch-up), recorded
    after the sweep, is in no booster round: November's FMD booster round,
    issued for OTHER's lone dose (booster 2026-07-29), does not list her. The
    round=none line names the exclusion and no booster round to add her to."""
    script = _load()
    headers, farm_id = await _farm(client)
    doe = json_int(
        (await make_animal(client, headers, "DOE-LATE", date_of_birth="2023-01-15"))["id"]
    )
    other = json_int(
        (await make_animal(client, headers, "OTHER", date_of_birth="2023-02-15"))["id"]
    )
    await seed_dose(farm_id, other, "FMD", date(2026, 7, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    fmd_booster = await _young_stock_round(farm_id, BOOSTER, ["FMD"])
    fmd_round = await _november_fmd_round(farm_id)
    await _exclude(client, headers, fmd_round, doe, "Late pregnancy")
    await _record_dose(client, headers, doe, "FMD", date(2026, 2, 20))

    gaps, printed = await _report(script, farm_id)

    assert (
        'tag="DOE-LATE" bucket=FOUNDATION programme="FMD" dose=2026-02-20 '
        "booster=2026-03-20 age_months=46 round=none next_herd_round=2027-03-01 "
        'series=fmd_vaccination_round excluded_from="November 2026" '
        'excluded_series=fmd_vaccination_round excluded_reason="Late pregnancy" adult'
    ) in _section(printed, script["SECTION_BOOSTERS"])
    boosters = {item.animal_id: item for item in gaps.boosters}
    late = boosters[doe]
    assert (late.booster_on, late.round_month, late.asked_by, late.add_to) == (
        date(2026, 3, 20),
        None,
        None,
        None,
    )
    assert late.excluded == script["ExcludedFrom"](
        fmd_round, NOV, "fmd_vaccination_round", "Late pregnancy", "FMD"
    )
    assert boosters[other].asked_by == fmd_booster


async def _set_due(task_id: int, due_on: date) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE tasks SET due_date = :due WHERE id = :task"),
            {"due": due_on, "task": task_id},
        )
        await db.commit()


async def test_an_exclusion_outlives_the_round_it_lets_close_until_the_catch_up_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-15 D1, remediation round 1, read on 2026-11-02 (hfu-08
    re-baseline, as in test_an_animal_excluded_on_purpose_...: GROW-POX was
    born 2026-02-10 and the window opened on 2026-07-04 before the 240-day
    catch-up). GROW-POX (born 2025-11-03, nothing
    recorded) is excluded "Lame on the day, vet to see" from the November
    Goat Pox herd round; KID-JUL opens November's 4-month kids' round
    (FMD, PPR, Goat Pox), which does not list him. The crew then records
    DOE-OTHER's Goat Pox dose, the last one the round asked, and the round
    closes (DONE). The vet's decision does not lapse with it: his Goat Pox
    line still names the exclusion and offers no round, and so does his
    FMD line, whose kids' round would ask him for Goat Pox too. His ET line
    (the 2-month round asks ET only) keeps add_to=. An open round names its
    exclusion whatever its due date; a closed one only while it is due on
    or after catch_up_from (2026-03-06), after which the lines offer the
    kids' round again. (herd-vaccines-01-cadence: the November Goat Pox
    round is the farm's first one, of the 1 November session.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "GROW-POX", sex="M", born=HELD_GROWER_BORN))["id"]
    )
    other = json_int(
        (await make_animal(client, headers, "DOE-OTHER", date_of_birth="2023-03-01"))["id"]
    )
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2026, 7, 1))
    freeze_business_date(monkeypatch, NOV_1ST)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, NOV_2ND)
    (pox_round,) = await herd_rounds(farm_id, "goat_pox_first_round")
    await _round_id(farm_id, ["FMD", "PPR", "Goat Pox"])
    lame = script["ExcludedFrom"](
        pox_round.id, NOV, "goat_pox_first_round", "Lame on the day, vet to see", "Goat Pox"
    )
    await _exclude(client, headers, pox_round.id, grower, "Lame on the day, vet to see")

    async def lines() -> dict[str, Any]:
        gaps, _printed = await _report(script, farm_id, as_of=NOV_2ND)
        return {item.programme: item for item in gaps.missed if item.animal_id == grower}

    # Still open (DOE-OTHER is asked), and due long before the window: named.
    await _set_due(pox_round.id, date(2026, 3, 5))
    open_lines = await lines()
    assert open_lines["Goat Pox"].excluded is not None
    assert open_lines["Goat Pox"].excluded.task_id == pox_round.id
    await _set_due(pox_round.id, pox_round.due_date)

    await _record_dose(client, headers, other, "Goat Pox", NOV_2ND)
    (closed,) = await herd_rounds(farm_id, "goat_pox_first_round")
    assert closed.status == "DONE"

    gaps, printed = await _report(script, farm_id, as_of=NOV_2ND)
    held = {item.programme: item for item in gaps.missed if item.animal_id == grower}
    assert set(held) == {"FMD", "Goat Pox", ET}
    assert (held["Goat Pox"].add_to, held["Goat Pox"].excluded) == (None, lame)
    assert (held["FMD"].add_to, held["FMD"].excluded) == (None, lame)
    assert (held[ET].add_to, held[ET].excluded) == (NOV, None)
    rows = [row for row in _section(printed, script["SECTION_MISSED"]) if "GROW-POX" in row]
    (fmd_row,) = [row for row in rows if 'programme="FMD"' in row]
    assert fmd_row.endswith(
        'excluded_from="November 2026" excluded_series=goat_pox_first_round '
        'excluded_reason="Lame on the day, vet to see" excluded_vaccine="Goat Pox"'
    ), fmd_row
    (pox_row,) = [row for row in rows if 'programme="Goat Pox"' in row]
    assert "excluded_vaccine=" not in pox_row and "add_to=" not in pox_row

    await _set_due(pox_round.id, date(2026, 3, 6))
    on_the_edge = await lines()
    assert on_the_edge["Goat Pox"].excluded == script["ExcludedFrom"](
        pox_round.id,
        date(2026, 3, 1),
        "goat_pox_first_round",
        "Lame on the day, vet to see",
        "Goat Pox",
    )
    assert on_the_edge["FMD"].add_to is None

    await _set_due(pox_round.id, date(2026, 3, 5))
    lapsed = await lines()
    assert (lapsed["Goat Pox"].add_to, lapsed["Goat Pox"].excluded) == (NOV, None)
    assert (lapsed["FMD"].add_to, lapsed["FMD"].excluded) == (NOV, None)


async def test_booster_lines_name_an_exclusion_that_closed_its_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-15 D1, remediation round 1, sections 3 and 4. GROW-SICK's lone
    ET dose of 2026-02-20 (booster 2026-03-20, November's window only) puts
    him alone in November's ET booster round; his exclusion ("Sick on the
    day") closes it. GROW-OLD's lone FMD dose of 2026-01-05 (booster
    2026-02-02) is past the booster rounds; an FMD herd round the farm
    declared on 1 Nov asks both, and excluding both closes it. The booster
    line still says why no round asks (round=none, the ET booster round
    named, no add_to=), and GROW-OLD's section-4 line names the FMD
    exclusion.

    hfu-08 re-baseline (register Q2: the 240-day catch-up): GROW-SICK is
    born 2025-12-01 (in his last catch-up month for FMD, so the herd round
    lists him), and GROW-OLD has no recorded birth date (a grower with a
    lone FMD dose whose booster is before the window is over 12 months
    old, an adult whose section-4 line is counted, not listed). Before,
    GROW-SICK was born 2026-02-10 and dosed 2026-07-01, and GROW-OLD born
    2026-01-01 and dosed 2026-05-05."""
    script = _load()
    headers, farm_id = await _farm(client)
    sick = json_int(
        (await make_kid(client, headers, "GROW-SICK", sex="M", born=date(2025, 12, 1)))["id"]
    )
    old = json_int((await make_animal(client, headers, "GROW-OLD", sex="M"))["id"])
    await seed_dose(farm_id, sick, ET, date(2026, 2, 20))
    await seed_dose(farm_id, old, "FMD", date(2026, 1, 5))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_booster = await _young_stock_round(farm_id, BOOSTER, [ET])
    fmd_round = await _november_fmd_round(farm_id)
    await _exclude(client, headers, et_booster, sick, "Sick on the day")
    await _exclude(client, headers, fmd_round, sick, "Sick on the day")
    await _exclude(client, headers, fmd_round, old, "Off feed, vet to see")
    closed = {task.id: task.status for task in await herd_rounds(farm_id, BOOSTER)}
    assert closed[et_booster] == "DONE"
    (fmd_closed,) = await herd_rounds(farm_id, "fmd_vaccination_round")
    assert fmd_closed.status == "DONE"

    gaps, printed = await _report(script, farm_id)

    (booster,) = [item for item in gaps.boosters if item.animal_id == sick]
    assert (booster.programme, booster.round_month, booster.add_to) == (ET, None, None)
    assert booster.excluded == script["ExcludedFrom"](
        et_booster, NOV, BOOSTER, "Sick on the day", ET
    )
    (past,) = [item for item in gaps.past_boosters if item.animal_id == old]
    assert past.excluded == script["ExcludedFrom"](
        fmd_round, NOV, "fmd_vaccination_round", "Off feed, vet to see", "FMD"
    )
    (booster_row,) = [
        row for row in _section(printed, script["SECTION_BOOSTERS"]) if "GROW-SICK" in row
    ]
    assert " round=none " in booster_row and "add_to=" not in booster_row
    assert (
        f'excluded_from="November 2026" excluded_series={BOOSTER} excluded_reason="Sick on the day"'
    ) in booster_row
    (past_row,) = [
        row for row in _section(printed, script["SECTION_PAST_BOOSTERS"]) if "GROW-OLD" in row
    ]
    assert past_row.endswith(
        'excluded_from="November 2026" excluded_series=fmd_vaccination_round '
        'excluded_reason="Off feed, vet to see" age_unknown'
    ), past_row


# ---------------------------------------------------------------------------
# hfu-15 D2: a single dose whose booster date is past every booster round.
# ---------------------------------------------------------------------------
async def test_a_single_dose_past_the_booster_rounds_is_listed_in_section_four(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GROW-PAST, born 2025-12-01, had ET on 2026-01-25 (2-month date
    2026-02-01, booster 2026-02-22). On 2026-11-25 November's window starts
    2026-03-06 and December's 2026-04-05: no booster round will list him,
    and before hfu-15 he was in no section. Section 4 lists him with the
    1 May 2027 ET + HS round. GROW-TWICE, with a second ET dose, is boosted;
    BUCK-NODOB (no birth date, lone FMD of 2026-01-02) is listed with
    age_unknown; DOE-PAST, an adult with the same lone FMD, is counted, not
    listed. Added by hand to November's ET booster round (OTHER's lone dose
    put it on the board), GROW-PAST is asked for the booster and leaves
    section 4. The report writes nothing. (hfu-08: born 2026-01-01, dosed
    2026-05-05, and the FMD of 2026-03-02, before the 240-day catch-up.)"""
    script = _load()
    headers, farm_id = await _farm(client)
    past = json_int(
        (await make_kid(client, headers, "GROW-PAST", sex="M", born=date(2025, 12, 1)))["id"]
    )
    twice = json_int(
        (await make_kid(client, headers, "GROW-TWICE", sex="M", born=date(2025, 12, 1)))["id"]
    )
    other = json_int(
        (await make_kid(client, headers, "OTHER", sex="M", born=date(2026, 2, 12)))["id"]
    )
    unknown = json_int((await make_animal(client, headers, "BUCK-NODOB", sex="M"))["id"])
    adult = json_int(
        (await make_animal(client, headers, "DOE-PAST", date_of_birth="2023-01-15"))["id"]
    )
    await seed_dose(farm_id, past, ET, date(2026, 1, 25))
    await seed_dose(farm_id, twice, ET, date(2026, 1, 25))
    await seed_dose(farm_id, twice, ET, date(2026, 2, 19))
    await seed_dose(farm_id, other, ET, date(2026, 7, 1))
    for animal_id in (unknown, adult):
        await seed_dose(farm_id, animal_id, "FMD", date(2026, 1, 2))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    et_booster = await _young_stock_round(farm_id, BOOSTER, [ET])
    before = await _fingerprint()

    gaps, printed = await _report(script, farm_id)

    assert await _fingerprint() == before
    # health-fu-05 R16: the header counts the adults' doses (DOE-PAST's FMD).
    assert "  4. Single doses past the booster rounds: 3 (adult doses: 1)" in printed
    rows = _section(printed, "4. Single doses past the booster rounds")
    assert rows[:2] == [
        'tag="BUCK-NODOB" bucket=MALE_KIDS programme="FMD" dose=2026-01-02 booster=2026-01-30 '
        "age_months=unknown next_herd_round=2027-03-01 series=fmd_vaccination_round age_unknown",
        'tag="GROW-PAST" bucket=MALE_KIDS programme="Enterotoxaemia (ET)" dose=2026-01-25 '
        "booster=2026-02-22 age_months=11 next_herd_round=2027-05-01 "
        "series=et_hs_premonsoon_round",
    ]
    (count,) = rows[2:]
    assert count.startswith("adults: 1 (FMD: 1), not listed")
    assert "docs/clinical-signoff.md, Q2" in count
    assert not [row for row in rows if 'tag="DOE-PAST"' in row]
    found = {(item.animal_id, item.programme): item for item in gaps.past_boosters}
    assert set(found) == {(past, ET), (unknown, "FMD"), (adult, "FMD")}
    grower = found[(past, ET)]
    assert (grower.dose_on, grower.booster_on, grower.age_months, grower.adult) == (
        date(2026, 1, 25),
        date(2026, 2, 22),
        11,
        False,
    )
    assert grower.next_round == script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    assert (found[(adult, "FMD")].adult, found[(unknown, "FMD")].age_months) == (True, None)
    assert {item.animal_id for item in gaps.boosters} == {other}

    row = await _add_to_round(client, headers, et_booster, past)
    assert row["covered_components"] == []  # asked for the booster

    asked, _printed = await _report(script, farm_id)
    assert (past, ET) not in {(item.animal_id, item.programme) for item in asked.past_boosters}


async def test_main_counts_section_four_and_says_what_to_do_with_each_kind_of_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """hfu-15: the summary counts section 4, the missed-lines note offers no
    round for an excluded or adult line, and lines with excluded_from= are
    to be left as they are unless the vet says otherwise."""
    script = _load()
    next_round = script["NextHerdRound"](date(2027, 5, 1), "et_hs_premonsoon_round")
    excluded = script["ExcludedFrom"](11, NOV, "goat_pox_round", "Late pregnancy", "Goat Pox")
    missed = script["MissedDose"](
        1, "G", "MALE_KIDS", "Goat Pox", date(2026, 5, 10), 9, False, next_round, None, excluded
    )
    past = script["PastBooster"](
        2, "P", "MALE_KIDS", ET, date(2026, 5, 5), date(2026, 5, 30), 10, False, next_round
    )
    old = script["PastBooster"](
        3, "D", "FOUNDATION", "FMD", date(2026, 3, 2), date(2026, 3, 27), 46, True, next_round
    )
    gaps = script["FarmGaps"](7, FARM_DAY, (missed,), (), (), (past, old))

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return [gaps]

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", "7"]) == 0
    captured = capsys.readouterr()
    assert (
        "Vaccination gap report (read-only): farms=1 missed=1 first_doses_due=0 "
        "boosters_due=0 adult_boosters=0 past_boosters=2"
    ) in captured.out
    err = _squash(captured.err)
    assert "1 line(s) with excluded_from=" in err
    assert "(still open, or closed and due on or after catch_up_from)" in err
    assert "unless the vet says otherwise" in err
    assert "waits for its next_herd_round unless the vet says otherwise" in err
    assert "2 single dose(s) past the booster rounds" in err
    assert "Adults' doses among them: 1, counted but not listed" in err
    assert "docs/clinical-signoff.md, Q2" in err


async def test_a_lone_dose_with_no_birth_date_is_flagged_and_counted_with_the_adults(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """hfu-15 R2: an animal created without a birth date whose only FMD dose
    is the September round's is in November's FMD booster round: its line
    says age_unknown, and main() counts it with the adults."""
    script = _load()
    headers, farm_id = await _farm(client)
    unknown = json_int((await make_animal(client, headers, "BUCK-NODOB", sex="M"))["id"])
    await seed_dose(farm_id, unknown, "FMD", date(2026, 9, 1))

    gaps, printed = await _report(script, farm_id)

    assert _section(printed, script["SECTION_BOOSTERS"]) == [
        'tag="BUCK-NODOB" bucket=MALE_KIDS programme="FMD" dose=2026-09-01 '
        'booster=2026-09-29 age_months=unknown round="November 2026" age_unknown'
    ]
    (booster,) = gaps.boosters
    assert (booster.animal_id, booster.age_months, booster.round_month) == (unknown, None, NOV)

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return [gaps]

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", str(farm_id)]) == 0
    captured = capsys.readouterr()
    assert "boosters_due=1 adult_boosters=1" in captured.out
    assert "1 adult(s) in a booster round" in captured.err


# ---------------------------------------------------------------------------
# hfu-15 R6, R7: one snapshot per farm; a failed start is one line.
# ---------------------------------------------------------------------------
async def test_each_farm_is_read_in_one_repeatable_read_snapshot(
    client: httpx.AsyncClient,
) -> None:
    script = _load()
    _headers, farm_id = await _farm(client)
    seen: list[tuple[str, str]] = []
    original = script["farm_gaps"]

    async def probe(db: Any, *args: Any, **kwargs: Any) -> Any:
        row = (
            await db.execute(
                text(
                    "SELECT current_setting('transaction_isolation'), "
                    "current_setting('transaction_read_only')"
                )
            )
        ).one()
        seen.append((str(row[0]), str(row[1])))
        return await original(db, *args, **kwargs)

    script["report"].__globals__["farm_gaps"] = probe
    await _report(script, farm_id)
    assert seen == [("repeatable read", "on")]


def test_a_missing_database_says_the_report_did_not_start(tmp_path: Path) -> None:
    # The suite's own server (MUTATION_TEST_ADMIN_URL), so the refusal is the
    # missing database, not a refused connection to a host the run does not use.
    missing = database_direct_url("goatfarm_hfu15_absent_database_test").replace(
        "postgresql://", "postgresql+asyncpg://", 1
    )
    env = {
        **os.environ,
        "GOATFARM_DATABASE_URL": missing,
        "GOATFARM_MIGRATION_DATABASE_URL": missing,
    }
    env.pop("GOATFARM_MIGRATION_DATABASE_URL_FILE", None)
    env.pop("GOATFARM_DATABASE_URL_FILE", None)
    result = subprocess.run(
        [sys.executable, _SCRIPT, "--farm-id", "1"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 2, result.stderr
    assert "Vaccination gap report did not start:" in result.stderr
    assert "Traceback" not in result.stderr
    assert "goatfarm_hfu15_absent_database_test" in result.stderr


@pytest.mark.parametrize("farm_id", ["0", "-3", "2147483648", "seven"])
def test_farm_id_is_a_positive_int4(farm_id: str, capsys: pytest.CaptureFixture[str]) -> None:
    parse = _load()["_parse_args"]
    with pytest.raises(SystemExit) as refused:
        parse(["--farm-id", farm_id])
    assert refused.value.code == 2
    assert "--farm-id" in capsys.readouterr().err
    assert parse(["--farm-id", "2147483647"]).farm_ids == [2147483647]


# ---------------------------------------------------------------------------
# hfu-15: the checklist and the upgrade notes.
# ---------------------------------------------------------------------------
def test_the_go_live_checklist_says_what_to_do_with_excluded_adult_and_past_booster_lines() -> None:
    flat = _squash(
        _markdown_section(
            REPO_ROOT / "docs" / "field-workflows.md", "## Going live with health records"
        )
    )
    script = _load()
    for title in (
        script["SECTION_MISSED"],
        script["SECTION_FIRST_DOSES"],
        script["SECTION_BOOSTERS"],
        script["SECTION_PAST_BOOSTERS"],
    ):
        assert f"**{title.split('. ', 1)[1]}**" in flat, title
    for sentence in (
        "A line with `excluded_from=` was excluded on purpose: do not add it to another "
        "round; ask the vet.",
        "Adding an animal to a kids' first vaccinations round asks it for every vaccine of "
        "that round it has no record of (FMD, PPR and Goat Pox at 4 months), not only the "
        "line's vaccine.",
        "An adult line waits for `next_herd_round=` unless the vet says otherwise.",
        "`next_sweep=True` means the next cadence sweep issues that herd round today",
        "or the booster round was skipped",
        # hfu-08 re-baseline (register Q2: an unboosted course is boosted at
        # every age): "ask the vet whether to give the booster now" became
        # "give the booster now".
        "give the booster now (one dose alone does not protect), except to a doe within 14 "
        "days of kidding, before or after it, and record it when given",
        # Remediation round 1: a closed round's exclusion still stands.
        "That round may still be open, or closed (done or skipped) if it was due on or after "
        "`catch_up_from=`",
    ):
        assert sentence in flat, sentence
    assert "names an open round of that vaccine" not in flat
    assert "ask the vet whether to give the booster now" not in flat
    for field in (
        "excluded_from=",
        "excluded_reason=",
        "excluded_vaccine=",
        "age_unknown",
        "catch_up_from=",
    ):
        assert f"`{field}`" in flat, field
    assert "four lists" in flat


def test_the_deployment_notes_say_how_old_the_first_sweeps_growers_are() -> None:
    notes = _squash(_markdown_section(REPO_ROOT / "docs" / "deployment.md", "## Upgrade notes"))
    # health-07: the 4-month course (ET at 2 months); hfu-08 re-baseline
    # (register Q6): plus the 240-day catch-up (8 and 6 months old before).
    assert "up to about 12 months old (about 10 for ET" in notes
    assert "up to about 12 months old (about 10 for ET" in _squash(
        (SCRIPTS / "report_vaccination_gaps.py").read_text(encoding="utf-8")
    )
    assert "Single doses past the booster rounds" in notes
    assert "excluded_from=" in notes
    assert "excluded_vaccine=" in notes
    assert "an open round of the vaccine excluded" not in notes


async def test_a_database_error_part_way_says_how_far_the_report_got(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """hfu-15 R7: a database error after the first farm's report is one
    line that says how far the run got, exit code 2, and no traceback."""
    script = _load()
    _headers, first = await _farm(client)
    second_headers = await owner_with_farm(client, "beta@farm.in", "Beta Farm")
    second = int(second_headers["X-Farm-Id"])
    original = script["farm_gaps"]

    async def fail_on_the_second(db: Any, farm_id: int, *args: Any, **kwargs: Any) -> Any:
        if farm_id == second:
            raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))
        return await original(db, farm_id, *args, **kwargs)

    monkeypatch.setitem(script["report"].__globals__, "farm_gaps", fail_on_the_second)
    argv = ["--farm-id", str(first), "--farm-id", str(second)]

    assert await asyncio.to_thread(script["main"], argv) == 2

    captured = capsys.readouterr()
    assert f"farm={first} farm_date=" in captured.out
    assert "Vaccination gap report stopped after 1 farm(s):" in captured.err
    assert "nothing was written" in captured.err
    assert "Traceback" not in captured.err
