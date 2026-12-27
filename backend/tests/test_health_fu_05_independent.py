"""health-fu-05 independent verification: the go-live safety net.

These cases aim at what the implementer's file does not pin:

D1 (the gap report's section 2 names a hold another round recorded):

* a vet's hold on a herd round shows on the kids' round line of that vaccine
  only, never on the lines of the kids' round's other vaccines;
* following the report's advice (exclude the animal from each round that
  still asks, with the same reason) takes the lines out of section 2: no
  round asks any more, so section 1 names the hold and offers no round;
* the catch-up window bound: a closed round's hold counts from the window's
  first day, not the day before; an open round's hold counts however old;
* the repair's own exclusions are filtered inside the lateral, so an older
  vet's hold is still found behind a later repair exclusion;
* D2 end to end: a grower's other vaccines recorded through the kids' round
  first, then excluded over a seller's PPR with no card: the exclusion is
  allowed after partial coverage, the recorded doses stay, and the report
  then asks only for PPR, naming the hold.

Riders:

* R8 at its boundary (a dose on the course's first valid day is credited,
  the day before is not), by an estimated birth date, and with no birth date
  (any dose counts, as before); HS of an ET + HS round is still credited when
  the kid's ET doses were under age; a valid lone dose whose booster is still
  ahead, after an under-age dose, is still credited (no over-filtering);
* R5: a departed hand-added animal pass 2 covers only in part is still
  reported, and named under --verbose;
* R4: an over-long legacy ET + HS title still falls back to the short
  qualifier and keeps both programmes;
* R7 with another SQLAlchemyError; R18 after the first farm was reported;
* R20: the stuck-batch query counts only ACTIVE goats still in quarantine
  and leaves out a batch whose goats have all left it.

The report's farm date is pinned to 2026-11-25 (November's catch-up window
starts 2026-03-06; 2026-07-04 before hfu-08's 240-day catch-up, register Q2,
and the kids and rounds on its edge moved back with it); the repair's to
2026-11-28 or 2026-12-10.

herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox herd rounds come
on 15 December (no November Goat Pox round, no anniversary PPR round), so
the cases of a kid those rounds list (KID-LAST, _kid_last) run on
2026-12-15 with the kid born a month later, in December's window only.
"""

import asyncio
import re
import runpy
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError, ResourceClosedError

from app.db import get_sessionmaker
from app.models import Animal, Task
from app.models.constants import MAX_TASK_TITLE_LENGTH
from app.services.health import template_names_for_task
from app.utils import utcnow

from .conftest import owner_with_farm
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_target_ids,
    run_ensure,
)
from .test_hfu_05_independent import _cover as _cover_through_round
from .test_hfu_05_independent import (
    _coverage,
    _dose,
    _exclude_by_hand,
    _freeze,
    _owner_id,
    _purchase,
    _task,
)
from .test_hfu_05_independent import _head_round as _head_keyed_round
from .test_hfu_05_independent import _load as _load_repair
from .test_hfu_05_independent import _run as _run_repair
from .test_repair_prefix_herd_rounds import _head_round as _legacy_round
from .test_young_stock_course import FIRST_DOSE, components_of, make_kid
from .type_helpers import Headers, json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
GAP_SCRIPT = REPO_ROOT / "backend" / "scripts" / "report_vaccination_gaps.py"
REPAIR_SCRIPT = REPO_ROOT / "backend" / "scripts" / "repair_round_quarantine_targets.py"

FARM_DAY = date(2026, 11, 25)
NOV = date(2026, 11, 1)
# herd-vaccines-01-cadence: the day of the 15 December rounds, and its month.
KID_LAST_DAY = date(2026, 12, 15)
DEC = date(2026, 12, 1)
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
WEAK = "Weak, vet to see"


def _load_gaps() -> dict[str, Any]:
    return runpy.run_path(str(GAP_SCRIPT), run_name="health_fu_05_independent_gaps")


async def _report(
    script: dict[str, Any], farm_id: int, *, as_of: date = FARM_DAY
) -> tuple[Any, list[str]]:
    printed: list[str] = []
    emit: Callable[[str], None] = printed.append
    (gaps,) = await script["report"](get_sessionmaker(), farm_ids=[farm_id], as_of=as_of, emit=emit)
    return gaps, printed


async def _farm(client: httpx.AsyncClient, email: str = "owner@farm.in") -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


def _section(printed: list[str], title: str) -> list[str]:
    start = next(index for index, line in enumerate(printed) if line.startswith(f"  {title}: "))
    rows: list[str] = []
    for line in printed[start + 1 :]:
        if not line.startswith("    "):
            break
        rows.append(line.strip())
    return rows


def _rows_of(rows: list[str], tag: str) -> dict[str, str]:
    """Each row of ``tag`` by its programme."""
    found: dict[str, str] = {}
    for row in rows:
        match = re.match(rf'tag="{re.escape(tag)}" .*? programme="([^"]+)"', row)
        if match is not None:
            found[match.group(1)] = row
    return found


def _anchor(day: date) -> date:
    return day.replace(day=1)


async def _four_month_round(farm_id: int) -> int:
    (task,) = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == ["FMD", "PPR", "Goat Pox"]
    ]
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


async def _set_task_status(task_id: int, status: str) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == task_id)
            .values(status=status, completed_at=utcnow() if status == "DONE" else None)
        )
        await db.commit()


async def _kid_last(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tag: str = "KID-LAST"
) -> tuple[Headers, int, int]:
    """A kid in the last month of its 4-month catch-up (born 2025-12-06, its
    4-month date 2026-04-06 is in December's window only), so on 15 December
    2026 the December kids' round and the PPR and Goat Pox herd rounds all
    list it. Its ET (2-month date 2026-02-06, health-07) is past every
    kids' round. (hfu-08: born 2026-03-05 before the 240-day catch-up;
    herd-vaccines-01-cadence: born 2025-11-06 and swept on 2026-11-25, the
    November Goat Pox round's month, before the 15 December rounds.)"""
    headers, farm_id = await _farm(client)
    kid = json_int((await make_kid(client, headers, tag, sex="F", born=date(2025, 12, 6)))["id"])
    await make_animal(client, headers, "DOE-ADULT", date_of_birth="2023-01-15")
    freeze_business_date(monkeypatch, KID_LAST_DAY)
    await run_ensure(farm_id)
    return headers, farm_id, kid


# ---------------------------------------------------------------------------
# D1: section 2 names a hold another round recorded.
# ---------------------------------------------------------------------------
async def test_a_hold_on_the_ppr_herd_round_marks_only_the_ppr_line_of_the_kids_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mirror of the probe: the vet holds the kid back on the PPR herd
    round. The kids' round still asks it for PPR, so the PPR line names the
    herd round's hold; its FMD and Goat Pox lines name none, because the PPR
    round never asked it for those."""
    script = _load_gaps()
    headers, farm_id, kid = await _kid_last(client, monkeypatch)
    four_month = await _four_month_round(farm_id)
    (ppr_round,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert kid in await round_target_ids(ppr_round.id)
    reason = "Sick on the day, vet to see"
    await _exclude(client, headers, ppr_round.id, kid, reason)

    gaps, printed = await _report(script, farm_id, as_of=KID_LAST_DAY)

    due = {item.programme: item for item in gaps.first_doses if item.animal_id == kid}
    assert (due["PPR"].asked_by, due["PPR"].series) == (four_month, None)
    assert due["PPR"].excluded == script["ExcludedFrom"](
        ppr_round.id, _anchor(ppr_round.due_date), "ppr_vaccination_round", reason, "PPR"
    )
    assert due["FMD"].excluded is None
    assert due["Goat Pox"].excluded is None
    rows = _rows_of(_section(printed, script["SECTION_FIRST_DOSES"]), "KID-LAST")
    month = script["_month_label"](_anchor(ppr_round.due_date))
    assert rows["PPR"].endswith(
        f'round="December 2026" excluded_from="{month}" '
        f'excluded_series=ppr_vaccination_round excluded_reason="{reason}"'
    ), rows["PPR"]
    assert "excluded_from=" not in rows["FMD"]
    assert "excluded_from=" not in rows["Goat Pox"]


async def test_following_the_advice_takes_the_lines_out_of_section_two(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kid is held back on the 4-month kids' round. The report names the
    rounds that still ask; the owner, with the vet, excludes it from each of
    them with the same reason. No open round asks any more: its 4-month
    vaccines (in their last catch-up month) move to section 1 with the hold
    and no round to add it to. Its ET line was section 1's from the start
    (2-month date 2026-02-06, health-07): the next May ET round, no hold."""
    script = _load_gaps()
    headers, farm_id, kid = await _kid_last(client, monkeypatch)
    four_month = await _four_month_round(farm_id)
    await _exclude(client, headers, four_month, kid, WEAK)

    gaps, _printed = await _report(script, farm_id, as_of=KID_LAST_DAY)
    asking = {item.asked_by for item in gaps.first_doses if item.animal_id == kid}
    asking.discard(None)
    assert asking, "a herd round should still ask the kid"
    assert four_month not in asking
    for task_id in sorted(asking):
        await _exclude(client, headers, task_id, kid, WEAK)

    gaps, printed = await _report(script, farm_id, as_of=KID_LAST_DAY)

    assert [item for item in gaps.first_doses if item.animal_id == kid] == []
    missed = {item.programme: item for item in gaps.missed if item.animal_id == kid}
    assert set(missed) == {"FMD", "PPR", "Goat Pox", ET}
    held = ("FMD", "PPR", "Goat Pox")
    for name in held:
        assert missed[name].add_to is None
        assert missed[name].excluded is not None
        assert missed[name].excluded.reason == WEAK
    assert (missed[ET].add_to, missed[ET].excluded) == (None, None)
    rows = _rows_of(_section(printed, script["SECTION_MISSED"]), "KID-LAST")
    assert all("add_to=" not in rows[name] and "excluded_from=" in rows[name] for name in held), (
        rows
    )


async def test_a_closed_rounds_hold_counts_from_the_first_day_of_the_catch_up_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """November's window starts 2026-03-06 (hfu-08's 240-day catch-up;
    2026-07-04 before, and the rounds below were due a day before it, on
    it, and on 2026-06-01). A pre-fix FMD round due on 2026-03-05 and
    closed held KID-A back: too old to count. One due on 2026-03-06 and
    closed held KID-B back: it counts. One due on 2026-02-01 and still open
    held KID-C back: an open round's hold counts however old."""
    script = _load_gaps()
    headers, farm_id = await _farm(client)
    owner_id = await _owner_id(farm_id)
    kids = {
        tag: json_int((await make_kid(client, headers, tag, sex="F", born=date(2026, 4, 5)))["id"])
        for tag in ("KID-A", "KID-B", "KID-C")
    }
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    window_start = script["cohort_window"](NOV)[0]
    assert window_start == date(2026, 3, 6)
    old = await _head_keyed_round(farm_id, "FMD", [kids["KID-A"]], due=date(2026, 3, 5))
    edge = await _head_keyed_round(farm_id, "FMD", [kids["KID-B"]], due=date(2026, 3, 6))
    still_open = await _head_keyed_round(farm_id, "FMD", [kids["KID-C"]], due=date(2026, 2, 1))
    await _exclude_by_hand(farm_id, old, kids["KID-A"], WEAK, owner_id)
    await _exclude_by_hand(farm_id, edge, kids["KID-B"], WEAK, owner_id)
    await _exclude_by_hand(farm_id, still_open, kids["KID-C"], WEAK, owner_id)
    await _set_task_status(old, "DONE")
    await _set_task_status(edge, "DONE")

    gaps, printed = await _report(script, farm_id)

    due = {
        item.animal_id: item
        for item in gaps.first_doses
        if item.programme == "FMD" and item.animal_id in kids.values()
    }
    assert set(due) == set(kids.values())
    assert due[kids["KID-A"]].excluded is None
    assert due[kids["KID-B"]].excluded == script["ExcludedFrom"](
        edge, date(2026, 3, 1), "fmd_vaccination_round", WEAK, "FMD"
    )
    assert due[kids["KID-C"]].excluded == script["ExcludedFrom"](
        still_open, date(2026, 2, 1), "fmd_vaccination_round", WEAK, "FMD"
    )
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    assert "excluded_from=" not in _rows_of(rows, "KID-A")["FMD"]
    assert 'excluded_from="March 2026"' in _rows_of(rows, "KID-B")["FMD"]
    assert 'excluded_from="February 2026"' in _rows_of(rows, "KID-C")["FMD"]


async def test_a_later_repair_exclusion_does_not_hide_an_earlier_vet_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repair's own reasons are left out inside the lateral, before it
    picks the latest round: a September vet's hold is still named behind an
    October age-gate exclusion the repair recorded."""
    repair = _load_repair()
    script = _load_gaps()
    headers, farm_id = await _farm(client)
    owner_id = await _owner_id(farm_id)
    kid = json_int(
        (await make_kid(client, headers, "KID-TWO", sex="F", born=date(2026, 8, 1)))["id"]
    )
    september = await _head_keyed_round(farm_id, "FMD", [kid], due=date(2026, 9, 1))
    october = await _head_keyed_round(farm_id, "FMD", [kid], due=date(2026, 10, 1))
    await _exclude_by_hand(farm_id, september, kid, WEAK, owner_id)
    await _exclude_by_hand(farm_id, october, kid, repair["AGE_GATE_REASON"], owner_id)
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)

    gaps, printed = await _report(script, farm_id)

    (fmd,) = [
        item for item in gaps.first_doses if item.animal_id == kid and item.programme == "FMD"
    ]
    assert fmd.excluded == script["ExcludedFrom"](
        september, date(2026, 9, 1), "fmd_vaccination_round", WEAK, "FMD"
    )
    row = _rows_of(_section(printed, script["SECTION_FIRST_DOSES"]), "KID-TWO")["FMD"]
    assert row.endswith(
        'excluded_from="September 2026" excluded_series=fmd_vaccination_round '
        f'excluded_reason="{WEAK}"'
    ), row
    assert "approved by the farm owner" not in row


async def test_step_one_end_to_end_keeps_the_other_vaccines_and_flags_the_claimed_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D2 as health-fu-05's step 1 said (hfu-08's step 1, register Q2, now
    has a seller's claim with no card vaccinated, not excluded; the rounds
    still allow the exclusion, which this pins): the seller claims PPR with
    no card. FMD and Goat Pox are recorded through the kids' round first; the exclusion
    is then allowed (partial coverage is no bar), keeps those doses, and the
    kids' round asks the grower nothing more. The report asks only for PPR,
    on the herd round that still lists it, naming the kids' round's hold;
    once the owner excludes it there too, PPR is section 1's, still held."""
    script = _load_gaps()
    headers, farm_id, kid = await _kid_last(client, monkeypatch, tag="G-SELLER")
    four_month = await _four_month_round(farm_id)
    (ppr_round,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    fmd_event = await _cover_through_round(farm_id, four_month, kid, "FMD", KID_LAST_DAY)
    pox_event = await _cover_through_round(farm_id, four_month, kid, "Goat Pox", KID_LAST_DAY)
    reason = "PPR given by the seller on 2026-06-01, no card"
    await _exclude(client, headers, four_month, kid, reason)

    assert sorted(row for row in await _coverage(four_month) if row[0] == kid) == [
        (kid, "FMD", fmd_event),
        (kid, "Goat Pox", pox_event),
    ]
    progress = await client.get(f"/api/health/rounds/{four_month}", headers=headers)
    assert progress.status_code == 200, progress.text
    (row,) = [item for item in progress.json()["targets"] if item["animal_id"] == kid]
    assert row["covered_components"] == ["FMD", "Goat Pox"]
    assert row["exclusion_reason"] == reason

    gaps, printed = await _report(script, farm_id, as_of=KID_LAST_DAY)

    due = {item.programme: item for item in gaps.first_doses if item.animal_id == kid}
    # FMD and Goat Pox are recorded; ET's 2-month date (2026-02-06,
    # health-07) is past every kids' round, so ET is section 1's.
    assert set(due) == {"PPR"}
    assert (due["PPR"].asked_by, due["PPR"].series) == (ppr_round.id, "ppr_vaccination_round")
    assert due["PPR"].excluded == script["ExcludedFrom"](four_month, DEC, FIRST_DOSE, reason, "PPR")
    line = _rows_of(_section(printed, script["SECTION_FIRST_DOSES"]), "G-SELLER")["PPR"]
    assert line.endswith(
        'series=ppr_vaccination_round excluded_from="December 2026" '
        f'excluded_series={FIRST_DOSE} excluded_reason="{reason}"'
    ), line

    await _exclude(client, headers, ppr_round.id, kid, reason)
    gaps, _printed = await _report(script, farm_id, as_of=KID_LAST_DAY)

    assert [item.programme for item in gaps.first_doses if item.animal_id == kid] == []
    missed = {item.programme: item for item in gaps.missed if item.animal_id == kid}
    assert set(missed) == {"PPR", ET}
    assert missed["PPR"].add_to is None
    assert missed["PPR"].excluded is not None and missed["PPR"].excluded.reason == reason
    assert missed[ET].excluded is None


# ---------------------------------------------------------------------------
# The report's printed shape.
# ---------------------------------------------------------------------------
def test_a_section_two_line_prints_its_round_then_the_hold() -> None:
    """The hold follows the asking round on the same line; a hold of the
    line's own vaccine names no excluded_vaccine=; the header of section 4
    counts no adult dose as 0."""
    script = _load_gaps()
    hold = script["ExcludedFrom"](11, NOV, FIRST_DOSE, 'Weak, "vet" to see', "PPR")
    herd = script["FirstDoseDue"](
        1, "K-1", "FEMALE_KIDS", "PPR", date(2026, 7, 5), 7, NOV, "ppr_vaccination_round", 21, hold
    )
    kids_round = script["FirstDoseDue"](
        2, "K-2", "MALE_KIDS", "FMD", date(2026, 11, 1), 3, date(2026, 12, 1), None, None, None
    )
    gaps = script["FarmGaps"](7, FARM_DAY, (), (herd, kids_round), (), ())

    printed = script["lines"](gaps)

    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    assert rows == [
        'tag="K-1" bucket=FEMALE_KIDS programme="PPR" first_dose=2026-07-05 age_months=7 '
        'round="November 2026" series=ppr_vaccination_round excluded_from="November 2026" '
        f'excluded_series={FIRST_DOSE} excluded_reason="Weak, \\"vet\\" to see"',
        'tag="K-2" bucket=MALE_KIDS programme="FMD" first_dose=2026-11-01 age_months=3 '
        'round="December 2026"',
    ]
    assert "  4. Single doses past the booster rounds: 0 (adult doses: 0)" in printed
    assert script["_excluded_lines"]([gaps]) == 1


# ---------------------------------------------------------------------------
# R8: today's window credits no under-age dose of a kids' course programme.
# ---------------------------------------------------------------------------
async def test_the_course_validity_boundary_by_birth_date_estimate_and_none(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PPR counts for the course from 7 days before the 4-month date (a live
    vaccine, health-07). Born 2026-03-20 (4-month date 2026-07-20), a dose
    on 2026-07-13 is valid and credited; one on 2026-07-12 is not. An
    estimated birth date is read the same way. An animal with no birth date
    has any dose credited, as before. All four doses are inside today's
    18-month window (2026-11-28)."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    on_day = json_int(
        (await make_kid(client, headers, "R8-ON", sex="F", born=date(2026, 3, 20)))["id"]
    )
    day_before = json_int(
        (await make_kid(client, headers, "R8-EARLY", sex="F", born=date(2026, 3, 20)))["id"]
    )
    estimated = json_int(
        (await make_animal(client, headers, "R8-EST", estimated_dob="2026-03-20"))["id"]
    )
    no_dob = json_int((await make_animal(client, headers, "R8-NODOB"))["id"])
    on_day_dose = await _dose(farm_id, on_day, "PPR", date(2026, 7, 13))
    await _dose(farm_id, day_before, "PPR", date(2026, 7, 12))
    await _dose(farm_id, estimated, "PPR", date(2026, 7, 8))
    no_dob_dose = await _dose(farm_id, no_dob, "PPR", date(2026, 7, 8))
    task_id = await _head_keyed_round(
        farm_id, "PPR", [on_day, day_before, estimated, no_dob], due=date(2026, 6, 15)
    )
    _freeze(monkeypatch, script, date(2026, 11, 28))

    _totals, lines = await _run_repair(script, [farm_id], apply=True)

    assert lines and " credited=2 " in lines[0], lines
    assert await _coverage(task_id) == sorted(
        [(on_day, "PPR", on_day_dose), (no_dob, "PPR", no_dob_dose)]
    )
    assert (await _task(task_id)).status == "PENDING"
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["remaining_units"] == 2
    # A second run (the owner re-runs it) credits nothing more and reports nothing.
    _totals, again = await _run_repair(script, [farm_id], apply=True)
    assert again == []
    assert len(await _coverage(task_id)) == 2


async def test_hs_is_still_credited_when_the_kids_et_doses_were_under_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2026-07-01 (ET counts from 2026-08-18: 14 days before its
    2-month date since health-07) had two ET and two HS doses on 2026-08-01
    and 2026-08-15. HS is no course programme: its primed dose is credited
    as before. Both ET doses are under age (and carry no dated booster to
    start an early course): the later one is no valid dose and the earlier
    one primes nothing, so the ET + HS round still asks the kid, now nearly
    5 months old, for ET."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    kid = json_int(
        (await make_kid(client, headers, "R8-ETHS", sex="M", born=date(2026, 7, 1)))["id"]
    )
    doe = json_int((await make_animal(client, headers, "R8-ETHS-DOE"))["id"])
    for name in (ET, HS):
        await _dose(farm_id, kid, name, date(2026, 8, 1))
    await _dose(farm_id, kid, ET, date(2026, 8, 15))
    hs_dose = await _dose(farm_id, kid, HS, date(2026, 8, 15))
    task_id = await _head_keyed_round(farm_id, "ET+HS", [kid, doe], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 11, 28))

    _totals, lines = await _run_repair(script, [farm_id], apply=True)

    assert lines and " credited=1 " in lines[0] and " age_gate_excluded=0 " in lines[0], lines
    assert await _coverage(task_id) == [(kid, HS, hs_dose)]
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    (row,) = [item for item in progress.json()["targets"] if item["animal_id"] == kid]
    assert row["covered_components"] == [HS]
    assert row["exclusion_reason"] is None


async def test_a_valid_dose_after_an_under_age_one_is_still_credited(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No over-filtering. Kids born 2026-05-01 (FMD counts from 2026-08-18,
    14 days before its 4-month date since health-07), on an FMD round due
    2026-11-15 (so only today's window, 2026-11-28, can credit these doses):

    * P-LONE: FMD at six weeks, then a valid lone dose on 2026-11-10 whose
      booster date (2026-12-08, 28 days) is still ahead: credited;
    * P-PRIMED: two valid doses, 2026-09-01 and 2026-09-26: credited;
    * P-DUE: one valid lone dose on 2026-10-20, booster date 2026-11-17
      passed: not credited (the round's dose is that booster), as before.
    """
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = date(2026, 5, 1)
    lone = json_int((await make_kid(client, headers, "P-LONE", sex="M", born=born))["id"])
    primed = json_int((await make_kid(client, headers, "P-PRIMED", sex="M", born=born))["id"])
    due = json_int((await make_kid(client, headers, "P-DUE", sex="M", born=born))["id"])
    await _dose(farm_id, lone, "FMD", date(2026, 6, 12))
    lone_dose = await _dose(farm_id, lone, "FMD", date(2026, 11, 10))
    await _dose(farm_id, primed, "FMD", date(2026, 9, 1))
    primed_dose = await _dose(farm_id, primed, "FMD", date(2026, 9, 26))
    await _dose(farm_id, due, "FMD", date(2026, 10, 20))
    task_id = await _head_keyed_round(farm_id, "FMD", [lone, primed, due], due=date(2026, 11, 15))
    _freeze(monkeypatch, script, date(2026, 11, 28))

    _totals, lines = await _run_repair(script, [farm_id], apply=True)

    assert lines and " credited=2 " in lines[0], lines
    assert await _coverage(task_id) == sorted(
        [(lone, "FMD", lone_dose), (primed, "FMD", primed_dose)]
    )
    assert (await _task(task_id)).status == "PENDING"


# ---------------------------------------------------------------------------
# R5, R4: the repair's report and titles.
# ---------------------------------------------------------------------------
async def test_a_departed_hand_added_animal_covered_in_part_is_still_reported(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unkeyed ET + HS round due 2026-05-01; a doe added by hand with a
    reason had ET on 2026-04-10 and 2026-06-01, no HS, and was then sold.
    Pass 2 credits her ET (given since the round fell due), but she still
    lacks HS: she is reported, in the dry-run and with --apply, and named
    under --verbose. A sold hand-added doe with no dose at all is reported
    too."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    undosed = json_int((await make_animal(client, headers, "R5-UNDOSED"))["id"])
    part = json_int((await make_animal(client, headers, "R5-PART"))["id"])
    none = json_int((await make_animal(client, headers, "R5-NONE"))["id"])
    await _dose(farm_id, part, ET, date(2026, 4, 10))
    et_dose = await _dose(farm_id, part, ET, date(2026, 6, 1))
    task_id = await _legacy_round(
        farm_id,
        "ET + HS pre-monsoon round (2026) — all animals",
        [undosed, part, none],
        due=date(2026, 5, 1),
        added_by_hand={part: owner_id, none: owner_id},
    )
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id.in_([part, none]))
            .values(status="SOLD", status_date=date(2026, 7, 1))
        )
        await db.commit()
    _freeze(monkeypatch, script, date(2026, 12, 10))

    for apply in (False, True):
        lines: list[str] = []
        totals = await script["repair"](
            get_sessionmaker(), apply=apply, farm_ids=[farm_id], emit=lines.append, verbose=True
        )
        assert " credited=1 " in lines[0], lines
        assert " departed_added_by_hand=2" in lines[0], lines
        assert "  departed_added_by_hand: R5-NONE, R5-PART" in lines, lines
        assert f"  credited: R5-PART ({ET}, 2026-06-01)" in lines, lines
        assert totals.rounds_departed_added_by_hand == 1
    assert await _coverage(task_id) == [(part, ET, et_dose)]


async def test_an_over_long_legacy_et_hs_title_falls_back_to_the_short_qualifier(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ET wording is longer than the general one: a legacy ET + HS title
    it would push past the column falls back to "— listed animals only" and
    still maps to both programmes."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = json_int((await make_animal(client, headers, "R4-LONG"))["id"])
    head = "ET + HS pre-monsoon round (2026) — all animals; "
    pad = "give each listed goat one dose and write the pen and the day on the sheet "
    title = (head + pad * 3)[:170].rstrip()
    qualifier = script["LISTED_ANIMALS_GATED_BY"].format(vaccines="ET")
    long_title = title.replace(script["LEGACY_ALL_ANIMALS"], qualifier)
    short_title = title.replace(script["LEGACY_ALL_ANIMALS"], "— listed animals only")
    assert len(long_title) > MAX_TASK_TITLE_LENGTH >= len(short_title)
    assert template_names_for_task(title, "VACCINE") == (ET, HS)
    task_id = await _legacy_round(farm_id, title, [doe], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run_repair(script, [farm_id], apply=True)

    assert lines and lines[0].endswith(" title_updated=True"), lines
    task = await _task(task_id)
    assert task.title == short_title
    assert template_names_for_task(task.title, task.category) == (ET, HS)


# ---------------------------------------------------------------------------
# R7, R18: the run's one-line failures.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("script_path", "prefix"),
    [
        (GAP_SCRIPT, "Vaccination gap report did not start: "),
        (REPAIR_SCRIPT, "Herd round repair did not start: "),
    ],
    ids=["gaps", "repair"],
)
def test_any_sqlalchemy_error_ends_in_one_line(
    script_path: Path,
    prefix: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = runpy.run_path(str(script_path), run_name="health_fu_05_independent_errors")

    async def closing(**_kwargs: Any) -> Any:
        raise ResourceClosedError("This result object is closed.")

    monkeypatch.setitem(script["main"].__globals__, "_run", closing)
    assert script["main"](["--farm-id", "7"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.strip().splitlines()
    assert lines == [f"{prefix}This result object is closed."], lines


async def test_a_failure_on_the_second_farm_says_how_many_were_reported(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R18's neighbour: once a farm's report is printed, the stop message
    still says how many farms were reported, not that none was."""
    script = _load_gaps()
    _headers, first = await _farm(client)
    _headers, second = await _farm(client, "second-owner@farm.in")
    original = script["farm_gaps"]
    calls: list[int] = []

    async def second_fails(db: Any, farm_id: int, *args: Any, **kwargs: Any) -> Any:
        calls.append(farm_id)
        if len(calls) > 1:
            raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))
        return await original(db, farm_id, *args, **kwargs)

    monkeypatch.setitem(script["report"].__globals__, "farm_gaps", second_fails)

    code = await asyncio.to_thread(
        script["main"], ["--farm-id", str(first), "--farm-id", str(second)]
    )

    assert code == 2
    err = capsys.readouterr().err
    assert "Vaccination gap report stopped after 1 farm(s):" in err
    assert "before the first farm's report" not in err
    assert "Traceback" not in err
    assert calls == sorted([first, second])


# ---------------------------------------------------------------------------
# R20: the stuck-batch query.
# ---------------------------------------------------------------------------
async def test_the_stuck_batch_query_counts_only_active_goats_still_in_quarantine(
    client: httpx.AsyncClient,
) -> None:
    """A batch whose release was closed by hand: one goat died in
    quarantine and one was moved out by hand; only the goat still there is
    counted. A batch whose goats have all left quarantine is not listed,
    whatever its release says."""
    section = (DOCS / "deployment.md").read_text(encoding="utf-8")
    section = section.split("### Batches in quarantine with no release duty", 1)[1]
    (query,) = re.findall(r"```sql\n(.*?)```", section.split("\n### ", 1)[0], re.S)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    stuck, (dead, moved, left) = await _purchase(client, headers, date(2026, 11, 2), count=3)
    gone, gone_animals = await _purchase(client, headers, date(2026, 11, 3), count=2)
    async with get_sessionmaker()() as db:
        for batch in (stuck, gone):
            await db.execute(
                update(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.purchase_batch_id == batch,
                    Task.category == "BUCKET_MOVE",
                )
                .values(status="SKIPPED", skipped_at=utcnow(), skip_reason="Closed by hand")
            )
        await db.execute(
            update(Animal)
            .where(Animal.id == dead)
            .values(status="DEAD", status_date=date(2026, 11, 20))
        )
        await db.execute(
            update(Animal)
            .where(Animal.id.in_([moved, *gone_animals]))
            .values(current_bucket="FOUNDATION")
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        left_tag = (
            await db.execute(select(Animal.tag_number).where(Animal.id == left))
        ).scalar_one()
        await db.execute(text("SET TRANSACTION READ ONLY"))
        rows = (await db.execute(text(query))).mappings().all()
        await db.rollback()
    mine = [dict(row) for row in rows if row["farm_id"] == farm_id]
    assert mine == [
        {
            "farm_id": farm_id,
            "purchase_batch_id": stuck,
            "goats_in_quarantine": 1,
            "tags": left_tag,
        }
    ]
