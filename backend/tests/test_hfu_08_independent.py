"""hfu-08 independent tests (verification round 1).

Register Q1, Q2, Q4, Q6 and H07-VALUES, decided 18 December 2026. These
tests were written without the implementer's reasoning and aim at what the
implementer's own files leave out:

* the set-based herd credit (precredit_recent_coverage) and its pure twin
  (herd_window_credit over load_dose_evidence, the path a void catch-up and
  a closed round's judgement take) agree with each other and with the
  register for a matrix of real dose histories: month ends and leap years,
  doses on the boundary days, near-duplicate chains, vet dates on either
  dose of a pair, dated repeats, juvenile doses for kids born on a month
  end, and the pre-kidding ET + TT dose;
* a vet-set next-due date between whole-herd rounds is still asked by
  some round (the dated-repeat rule and the duty it relies on);
* the young-stock booster cohort (course_unboosted, course_booster_date,
  the day-21 and day-14 floors) on boundary days, and a repeated sweep;
* the catch-up window is 240 days on its exact edges;
* a herd round lists a kid whose only asking kids' round is stale;
* the void path re-checks a credit a voided near-duplicate held, and a
  voided pre-kidding dose uncovers the May round's ET;
* the early course: the 14-42-day dated booster, and the dam test;
* the go-live gap report reads the same unboosted course.

Verification round 2 (the repaired dated-repeat rule and the exact early
course, young_stock.with_early_courses) adds, at the end of the file:

* a dose given while a round is open covers that round whatever booster or
  repeat date the vet wrote on it (credit_open_rounds), as before hfu-08;
* the set-based herd credit and its pure twin agree for several hundred
  seeded random histories around every boundary of the repaired rule
  (the floor, the recent-dose clause, the reach day, lone doses, juvenile
  doses), on the series days and on two days between them;
* an FMD early course recorded by its text only (unlinked) counts in the
  kids' rounds exactly as the kid's schedule counts it;
* voiding a kid's early-course primary through the API puts the kid back in
  its 2-month ET round, as its schedule then shows.

Verification round 3 (the round's own dose and the juvenile rule's vet date,
the round-2 repair) adds, after those:

* the juvenile rule with a vet date, and the round's own dose, on month-end
  and leap-day birthdays (6 and 7 months clamped to the month's end), an
  estimated birth date and Goat Pox: the set-based credit, its pure twin
  and the register agree on each boundary day;
* a manual round started days after its due date counts the doses given
  since its due date that are recorded after it starts, and a dose given on
  the start day before it starts;
* an animal added to an open round is credited with the dose it was given
  that day, whatever its vet date, and one dosed after joining is covered;
* voiding the round's own dose asks for the dose again: the open round
  lists the goat again, and a closed round's void issues a catch-up;
* the sweep on the round's day credits the dose given that morning once,
  however often the sweep runs.

Every business date is pinned (snapshots by an explicit day, the sweep by
freeze_business_date or tests/business_day.pin_business_day) and every dose
has a fixed date; the random histories come from a fixed seed.
"""

from __future__ import annotations

import random
import runpy
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import and_, exists, select, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    VaccineTemplate,
)
from app.services.health import load_dose_evidence, vaccination_schedule_for_animal
from app.services.health_rounds import (
    dated_repeat_floor,
    earliest_reaching_dose_day,
    herd_anchor_credit,
    herd_window_credit,
    reach_threshold,
)
from app.services.herd_series import next_whole_herd_round_date

from .business_day import pin_business_day
from .conftest import owner_with_farm
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_target_ids,
    run_ensure,
)
from .test_health_event_void import close_round, declared_round, vaccine, voided_ok
from .test_hfu_02_release_rounds import ET_HS_TITLE, PPR_TITLE, coverage, herd_round, task_row
from .test_young_stock_course import make_kid, seed_dose
from .type_helpers import Headers, json_int

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"
FMD_TITLE = "FMD vaccination round ({year}) — listed animals only"
GOAT_POX_TITLE = "Goat Pox round ({year})"
ADULT_DOB = "2022-01-01"
GAP_REPORT = str(Path(__file__).resolve().parents[1] / "scripts" / "report_vaccination_gaps.py")


# ---------------------------------------------------------------------------
# The series: edges of next_whole_herd_round_date
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("programme", "after", "repeat", "expected"),
    [
        # The last day of a year looks into the next one.
        ("FMD", date(2026, 12, 31), 6, date(2027, 3, 1)),
        ("Enterotoxaemia (ET)", date(2026, 12, 31), 12, date(2027, 5, 1)),
        ("PPR", date(2026, 12, 31), 36, date(2027, 12, 15)),
        # The day before a series date looks to that date; the date itself
        # looks to the following one.
        ("FMD", date(2026, 8, 31), 6, date(2026, 9, 1)),
        ("FMD", date(2026, 9, 1), 6, date(2027, 3, 1)),
        ("PPR", date(2026, 12, 14), 36, date(2026, 12, 15)),
        ("Goat Pox", date(2026, 12, 15), 36, date(2027, 12, 15)),
        ("Enterotoxaemia (ET)", date(2026, 4, 30), 12, date(2026, 5, 1)),
        # A leap day.
        ("FMD", date(2028, 2, 29), 6, date(2028, 3, 1)),
        # No series on the farm: one repeat interval, month-end clamped.
        ("Tetanus (TT)", date(2026, 8, 31), 12, date(2027, 8, 31)),
        ("Haemorrhagic Septicaemia (HS)", date(2027, 1, 31), 1, date(2027, 2, 28)),
        # Neither a series nor a repeat interval: nothing.
        ("Black Quarter", date(2026, 6, 1), None, None),
        ("Black Quarter", date(2026, 6, 1), 0, None),
    ],
)
def test_next_whole_herd_round_date_edges(
    programme: str, after: date, repeat: float | None, expected: date | None
) -> None:
    assert next_whole_herd_round_date(programme, after, repeat) == expected


def test_the_reach_threshold_is_the_next_series_date_less_28_days() -> None:
    # 1 March: 1 September less 28 days. 1 September: 1 March less 28 days
    # (a common year and a leap year).
    assert reach_threshold("FMD", date(2026, 3, 1), 6) == date(2026, 8, 4)
    assert reach_threshold("FMD", date(2026, 9, 1), 6) == date(2027, 2, 1)
    assert reach_threshold("FMD", date(2027, 9, 1), 6) == date(2028, 2, 2)
    assert reach_threshold(ET, date(2026, 5, 1), 12) == date(2027, 4, 3)
    assert reach_threshold("PPR", date(2026, 12, 15), 36) == date(2027, 11, 17)
    # The November Goat Pox round of the current cadence looks to the coming
    # 15 December (herd-vaccines-01-cadence moves the round there).
    assert reach_threshold("Goat Pox", date(2026, 11, 1), 36) == date(2026, 11, 17)
    assert reach_threshold(PRE_KIDDING, date(2026, 5, 1), None) is None


# ---------------------------------------------------------------------------
# The herd credit: set-based rule == pure twin == register, per history
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Given:
    """One recorded dose: its programme, date and vet-set next-due date."""

    template: str
    on: date
    vet: date | None = None


@dataclass(frozen=True)
class History:
    """One animal's doses (in recording order) and the register's verdict:
    the index of the dose the round credits, or None (the round asks)."""

    label: str
    doses: tuple[Given, ...]
    credited: int | None
    born: date | None = None
    estimated: bool = False
    # No birth date recorded at all (otherwise ``born`` None is an adult).
    no_birth_date: bool = False


def g(template: str, on: date, vet: date | None = None) -> Given:
    return Given(template, on, vet)


def fmd(on: date, vet: date | None = None) -> Given:
    return g("FMD", on, vet)


def et(on: date, vet: date | None = None) -> Given:
    return g(ET, on, vet)


def ppr(on: date, vet: date | None = None) -> Given:
    return g("PPR", on, vet)


D = date

# The 1 March 2026 FMD round: next round 1 September, threshold 4 August, so a
# dose's repeat date (dose + 6 months) reaches it from a dose of 4 February.
MARCH_FMD: tuple[History, ...] = (
    History("lone-on-the-reach-day", (fmd(D(2026, 2, 4)),), 0),
    History("lone-a-day-short", (fmd(D(2026, 2, 3)),), None),
    History("boosted-on-the-reach-day", (fmd(D(2025, 12, 1)), fmd(D(2026, 2, 4))), 1),
    History("boosted-a-day-short", (fmd(D(2025, 12, 1)), fmd(D(2026, 2, 3))), None),
    # 13 days apart: one dose dated 22 January, booster 19 February, passed.
    History("pair-13-days-is-one-lone-dose", (fmd(D(2026, 1, 22)), fmd(D(2026, 2, 4))), None),
    # 14 days apart: a completed course; the latest dose reaches.
    History("pair-14-days-is-boosted", (fmd(D(2026, 1, 21)), fmd(D(2026, 2, 4))), 1),
    # A chain of 13-day steps ending on 3 February: however the chain is
    # grouped, its latest group is dated no later than 3 February, which
    # does not reach.
    History(
        "chain-of-13-day-steps",
        (fmd(D(2026, 1, 8)), fmd(D(2026, 1, 21)), fmd(D(2026, 2, 3))),
        None,
    ),
    # A completed course, then a near-duplicate pair whose first reaches.
    History(
        "boosted-then-near-pair",
        (fmd(D(2025, 9, 1)), fmd(D(2026, 2, 10)), fmd(D(2026, 2, 15))),
        2,
    ),
    # A completed course, then a pair whose first does not reach.
    History(
        "boosted-then-pair-dated-short",
        (fmd(D(2025, 10, 1)), fmd(D(2026, 1, 30)), fmd(D(2026, 2, 6))),
        None,
    ),
    # A lone dose with a vet's booster date after the round, and on it.
    History("lone-vet-booster-ahead", (fmd(D(2026, 2, 10), D(2026, 3, 20)),), 0),
    History("lone-vet-booster-on-the-day", (fmd(D(2026, 2, 10), D(2026, 3, 1)),), None),
    # A vet's booster date ahead does not excuse a dose that does not reach.
    History("lone-vet-ahead-not-reaching", (fmd(D(2026, 1, 20), D(2026, 3, 10)),), None),
    # A dated repeat on a completed course: the vet's date is the dose's due
    # date. One that reaches the next round less 28 days (4 August) is
    # credited, although the dose itself (1 October + 6 months) would not
    # reach; one due within 28 days of the round (29 March) is asked now. A
    # date between the two is asked too: no duty asks a dated repeat on its
    # date yet, so the date must reach the next round less 28 days
    # (verification round 1; see the tests below).
    History("dated-repeat-reaching", (fmd(D(2025, 9, 1)), fmd(D(2025, 10, 1), D(2026, 8, 5))), 1),
    History(
        "dated-repeat-29-march", (fmd(D(2025, 9, 1)), fmd(D(2025, 10, 1), D(2026, 3, 29))), None
    ),
    # The vet's date sits on the earlier dose of the latest pair: it is the
    # pair's date, as the schedule reads it.
    History(
        "vet-date-on-the-pairs-first-dose",
        (fmd(D(2025, 9, 1)), fmd(D(2026, 2, 10), D(2026, 9, 30)), fmd(D(2026, 2, 15))),
        2,
    ),
    History(
        "passed-vet-date-on-the-pairs-first-dose",
        (fmd(D(2025, 9, 1)), fmd(D(2026, 2, 10), D(2026, 2, 28)), fmd(D(2026, 2, 15))),
        None,
    ),
    # A vet date on an older dose outside the latest group is not read.
    History(
        "vet-date-outside-the-group",
        (fmd(D(2025, 9, 1), D(2025, 12, 1)), fmd(D(2026, 2, 10))),
        1,
    ),
    # A dose dated after the snapshot is not evidence the snapshot had.
    History("later-dose-ignored", (fmd(D(2026, 2, 10)), fmd(D(2026, 3, 5))), 0),
    # A lone dose given on the round's own day: its booster (29 March) is
    # ahead, so the round leaves it to the April booster round.
    History("lone-dose-on-the-round-day", (fmd(D(2026, 3, 1)),), 0),
    # Two entries the same day: the newer is the one cited.
    History("same-day-twins", (fmd(D(2026, 2, 10)), fmd(D(2026, 2, 10))), 1),
)

# The 1 September 2026 FMD round: next round 1 March 2027, threshold
# 1 February 2027, so doses from 1 August reach.
SEPTEMBER_FMD: tuple[History, ...] = (
    History("sept-boosted-1-august", (fmd(D(2026, 3, 1)), fmd(D(2026, 8, 1))), 1),
    History("sept-boosted-31-july", (fmd(D(2026, 3, 1)), fmd(D(2026, 7, 31))), None),
    # A lone dose of 2 August reaches, but its booster (30 August) has passed.
    History("sept-lone-2-august", (fmd(D(2026, 8, 2)),), None),
    History("sept-lone-5-august", (fmd(D(2026, 8, 5)),), 0),
    # Every adult dosed at the March round is asked again in September.
    History("sept-march-round-dose", (fmd(D(2025, 9, 1)), fmd(D(2026, 3, 1))), None),
)

# The 1 May 2026 ET + HS round: next ET round 1 May 2027, threshold 3 April
# 2027, so ET doses from 3 April 2026 reach. The pre-kidding ET + TT dose is
# an ET dose (register Q4); a tetanus dose is not.
MAY_ET: tuple[History, ...] = (
    History("et-boosted-3-april", (et(D(2025, 9, 1)), et(D(2026, 4, 3))), 1),
    History("et-boosted-2-april", (et(D(2025, 9, 1)), et(D(2026, 4, 2))), None),
    History("et-2-november-is-the-d1-case", (et(D(2025, 9, 1)), et(D(2025, 11, 2))), None),
    History(
        "pre-kidding-after-an-et-course",
        (et(D(2025, 3, 1)), et(D(2025, 3, 29)), g(PRE_KIDDING, D(2026, 4, 10))),
        2,
    ),
    History("lone-pre-kidding-booster-ahead", (g(PRE_KIDDING, D(2026, 4, 10)),), 0),
    History(
        "pre-kidding-pair-15-days",
        (g(PRE_KIDDING, D(2026, 3, 26)), g(PRE_KIDDING, D(2026, 4, 10))),
        1,
    ),
    History(
        "pre-kidding-then-et-5-days-later-dated-on-the-first",
        (g(PRE_KIDDING, D(2026, 3, 20)), et(D(2026, 3, 25))),
        None,
    ),
    History("tetanus-is-no-et-dose", (g(TT, D(2026, 4, 10)),), None),
    History(
        "tetanus-after-an-old-et-course",
        (et(D(2025, 3, 1)), et(D(2025, 3, 29)), g(TT, D(2026, 4, 10))),
        None,
    ),
)

# The 15 December 2026 PPR round: next round 15 December 2027, threshold
# 17 November 2027, so adult doses from 17 November 2024 reach. A dose given
# under 6 months is credited only while the animal is under 7 months.
DECEMBER_PPR: tuple[History, ...] = (
    History("ppr-adult-17-november-2024", (ppr(D(2024, 11, 17)),), 0),
    History("ppr-adult-16-november-2024", (ppr(D(2024, 11, 16)),), None),
    History("ppr-no-birth-date-on-record", (ppr(D(2026, 8, 1)),), 0, no_birth_date=True),
    # Born 31 March 2026: 6 months is 30 September (month end clamped).
    History("ppr-juvenile-day-before-6-months", (ppr(D(2026, 9, 29)),), None, born=D(2026, 3, 31)),
    History("ppr-6-months-to-the-day", (ppr(D(2026, 9, 30)),), 0, born=D(2026, 3, 31)),
    # Born 16 May 2026: 7 months on 16 December, so on 15 December the kid is
    # still under 7 months and its juvenile dose counts.
    History("ppr-juvenile-under-7-months", (ppr(D(2026, 9, 20)),), 0, born=D(2026, 5, 16)),
    History("ppr-juvenile-7-months-to-the-day", (ppr(D(2026, 9, 20)),), None, born=D(2026, 5, 15)),
    # An estimated birth date counts like a recorded one.
    History(
        "ppr-juvenile-estimated-birth",
        (ppr(D(2026, 7, 1)),),
        None,
        born=D(2026, 2, 1),
        estimated=True,
    ),
    # A juvenile dose and a near-duplicate after 6 months: one dose, dated on
    # the juvenile first.
    History(
        "ppr-juvenile-pair-dated-on-the-first",
        (ppr(D(2026, 7, 5)), ppr(D(2026, 7, 15))),
        None,
        born=D(2026, 1, 10),
    ),
    # A juvenile dose and an adult dose a month later: the adult dose counts.
    History(
        "ppr-juvenile-then-adult",
        (ppr(D(2026, 6, 20)), ppr(D(2026, 8, 1))),
        1,
        born=D(2026, 1, 10),
    ),
    # A dated repeat that reaches the next round less 28 days (17 November
    # 2027) is credited; one due within 28 days of the round is asked now.
    History("ppr-dated-repeat-reaching", (ppr(D(2025, 12, 1), D(2027, 11, 17)),), 0),
    History("ppr-dated-repeat-12-january", (ppr(D(2025, 12, 1), D(2027, 1, 12)),), None),
)

# The 1 November 2026 Goat Pox round (current cadence): it looks to the
# coming 15 December, threshold 17 November 2026, doses from 17 November 2023.
NOVEMBER_GOAT_POX: tuple[History, ...] = (
    History("pox-17-november-2023", (g("Goat Pox", D(2023, 11, 17)),), 0),
    History("pox-16-november-2023", (g("Goat Pox", D(2023, 11, 16)),), None),
    History("pox-ppr-is-no-pox-dose", (ppr(D(2026, 10, 1)),), None),
)


@dataclass(frozen=True)
class Round:
    programme: str
    title: str
    title_key: str
    day: date
    title_args: dict[str, object] | None = None


ROUNDS: dict[str, tuple[Round, tuple[History, ...]]] = {
    "march-fmd": (
        Round(
            "FMD",
            FMD_TITLE,
            "fmd_vaccination_round",
            D(2026, 3, 1),
            {"year": 2026, "month": "March", "due_date": "2026-03-01"},
        ),
        MARCH_FMD,
    ),
    "september-fmd": (
        Round(
            "FMD",
            FMD_TITLE,
            "fmd_vaccination_round",
            D(2026, 9, 1),
            {"year": 2026, "month": "September", "due_date": "2026-09-01"},
        ),
        SEPTEMBER_FMD,
    ),
    "may-et": (
        Round(
            ET,
            ET_HS_TITLE,
            "et_hs_premonsoon_round",
            D(2026, 5, 1),
            {"year": 2026, "month": "May", "due_date": "2026-05-01"},
        ),
        MAY_ET,
    ),
    "december-ppr": (
        Round(
            "PPR",
            PPR_TITLE,
            "ppr_vaccination_round",
            D(2026, 12, 15),
            {"year": 2026, "due_date": "2026-12-15"},
        ),
        DECEMBER_PPR,
    ),
    "november-goat-pox": (
        Round(
            "Goat Pox",
            GOAT_POX_TITLE,
            "goat_pox_round",
            D(2026, 11, 1),
            {"year": 2026, "month": "November", "due_date": "2026-11-01"},
        ),
        NOVEMBER_GOAT_POX,
    ),
}


async def animal_for(
    client: httpx.AsyncClient, headers: Headers, history: History, index: int
) -> int:
    tag = f"H{index:02d}-{history.label[:20]}"
    if history.no_birth_date:
        return json_int((await make_animal(client, headers, tag))["id"])
    if history.born is None:
        return json_int((await make_animal(client, headers, tag, estimated_dob=ADULT_DOB))["id"])
    if history.estimated:
        return json_int(
            (await make_animal(client, headers, tag, estimated_dob=history.born.isoformat()))["id"]
        )
    return json_int((await make_kid(client, headers, tag, sex="F", born=history.born))["id"])


async def pure_credits(
    farm_id: int, programme: str, animal_ids: Sequence[int], day: date
) -> dict[int, int | None]:
    """The pure twin over the schedule's own evidence loader, as a void
    catch-up and a closed round's judgement read it."""
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == programme))
        ).scalar_one()
        animals = {
            animal.id: animal
            for animal in (
                await db.execute(select(Animal).where(Animal.id.in_(list(animal_ids))))
            ).scalars()
        }
        evidence = await load_dose_evidence(db, farm_id, list(animal_ids), [template], upto=day)
        return {
            animal_id: herd_window_credit(
                template,
                evidence.get(animal_id, {}).get(template.id),
                day,
                dob=animals[animal_id].effective_dob,
            )
            for animal_id in animal_ids
        }


@pytest.mark.parametrize("round_name", sorted(ROUNDS))
async def test_the_herd_credit_and_its_pure_twin_follow_the_register_for_each_history(
    client: httpx.AsyncClient, round_name: str
) -> None:
    round_spec, histories = ROUNDS[round_name]
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    animals: dict[str, int] = {}
    dose_ids: dict[str, list[int]] = {}
    for index, history in enumerate(histories):
        animal_id = await animal_for(client, headers, history, index)
        animals[history.label] = animal_id
        dose_ids[history.label] = [
            await seed_dose(farm_id, animal_id, given.template, given.on, next_due=given.vet)
            for given in history.doses
        ]
    task_id = await herd_round(
        farm_id,
        title_key=round_spec.title_key,
        title=round_spec.title,
        snapshot_day=round_spec.day,
        title_args=round_spec.title_args,
    )
    sql = await coverage(task_id)
    pure = await pure_credits(farm_id, round_spec.programme, list(animals.values()), round_spec.day)
    wrong: list[str] = []
    for history in histories:
        animal_id = animals[history.label]
        expected = None if history.credited is None else dose_ids[history.label][history.credited]
        got_sql = sql.get((animal_id, round_spec.programme))
        got_pure = pure[animal_id]
        if (got_sql, got_pure) != (expected, expected):
            wrong.append(f"{history.label}: expected {expected}, sql {got_sql}, pure {got_pure}")
    assert not wrong, "\n".join(wrong)


# ---------------------------------------------------------------------------
# A vet-dated repeat between whole-herd rounds is never left unasked
# ---------------------------------------------------------------------------
async def swept_farm(
    client: httpx.AsyncClient, email: str = "owner@farm.in"
) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def sweep(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    freeze_business_date(monkeypatch, day)
    await run_ensure(farm_id)


async def rounds_asking(farm_id: int, animal_id: int, component: str) -> list[tuple[str, date]]:
    """The PENDING herd-level rounds that list ``animal_id`` and still ask it
    for ``component``: a target with no coverage of it and no exclusion."""
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(Task.title_key, Task.due_date, HealthRound.required_components)
            .join(HealthRound, HealthRound.task_id == Task.id)
            .join(
                HealthRoundTarget,
                and_(
                    HealthRoundTarget.task_id == Task.id,
                    HealthRoundTarget.animal_id == animal_id,
                ),
            )
            .where(
                Task.farm_id == farm_id,
                Task.status == "PENDING",
                Task.animal_id.is_(None),
                Task.purchase_batch_id.is_(None),
                ~exists().where(
                    HealthRoundCoverage.task_id == Task.id,
                    HealthRoundCoverage.animal_id == animal_id,
                    HealthRoundCoverage.component == component,
                ),
                ~exists().where(
                    HealthRoundExclusion.task_id == Task.id,
                    HealthRoundExclusion.animal_id == animal_id,
                ),
            )
            .order_by(Task.due_date, Task.id)
        )
        return [
            (str(key), due) for key, due, components in rows.all() if component in list(components)
        ]


async def test_a_vet_dated_et_repeat_between_may_rounds_is_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q1 (hfu-08 spec, 'Dated-repeat credit'): a dated repeat is
    credited while its date is more than 28 days after the round only once
    the dated-repeat duty (dated-repeats-and-young-stock-guards) asks for it
    on its date; until that duty exists the reach test applies to the date.

    A completed ET course whose latest dose (1 August 2025) carries the
    vet's yearly next-due date, 1 August 2026. The 1 May 2026 round looks to
    1 May 2027: 1 August 2026 does not reach 3 April 2027, so either the May
    round asks for ET or some duty asks for it by 1 September 2026. Before
    hfu-08 the May round asked (the dose was older than half the repeat).
    If the May round credits the vet's date and nothing asks on it, the
    animal goes from August 2025 to May 2027, 21 months, without ET while
    her schedule shows ET overdue from 1 August 2026."""
    headers, farm_id = await swept_farm(client)
    goat = json_int(
        (await make_animal(client, headers, "ET-VET-YEAR", estimated_dob=ADULT_DOB))["id"]
    )
    plain = json_int(
        (await make_animal(client, headers, "ET-PLAIN", estimated_dob=ADULT_DOB))["id"]
    )
    for animal_id, vet in ((goat, D(2026, 8, 1)), (plain, None)):
        await seed_dose(farm_id, animal_id, ET, D(2025, 7, 1))
        await seed_dose(farm_id, animal_id, ET, D(2025, 8, 1), next_due=vet)
    asked: dict[int, list[tuple[str, date]]] = {goat: [], plain: []}
    for day in (D(2026, 5, 1), D(2026, 6, 1), D(2026, 7, 1), D(2026, 8, 1), D(2026, 9, 1)):
        await sweep(monkeypatch, farm_id, day)
        for animal_id in asked:
            asked[animal_id] += await rounds_asking(farm_id, animal_id, ET)
    # The control, the same doses with no vet date, is asked by the May round.
    assert ("et_hs_premonsoon_round", D(2026, 5, 1)) in asked[plain]
    assert asked[goat], (
        "no round asks the goat for ET between 1 May and 1 September 2026, although her "
        "vet-set repeat fell due on 1 August 2026 and the next ET round is 1 May 2027"
    )


async def test_a_vet_dated_fmd_repeat_between_fmd_rounds_is_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The FMD form of the case above: a completed FMD course whose latest
    dose (1 April 2026) carries the vet's 6-month next-due date, 1 October
    2026. The 1 September 2026 round looks to 1 March 2027 (threshold
    1 February 2027): 1 October does not reach it, so the September round
    asks or a duty asks by 1 November. Before hfu-08 the September round
    asked (a dose older than 3 months). Credited by the vet's date with
    nothing asking on it, the goat gets no FMD from April 2026 to March
    2027, 11 months, where the register allows 6 months and 28 days."""
    headers, farm_id = await swept_farm(client)
    goat = json_int(
        (await make_animal(client, headers, "FMD-VET-6M", estimated_dob=ADULT_DOB))["id"]
    )
    plain = json_int(
        (await make_animal(client, headers, "FMD-PLAIN", estimated_dob=ADULT_DOB))["id"]
    )
    for animal_id, vet in ((goat, D(2026, 10, 1)), (plain, None)):
        await seed_dose(farm_id, animal_id, "FMD", D(2026, 3, 1))
        await seed_dose(farm_id, animal_id, "FMD", D(2026, 4, 1), next_due=vet)
    asked: dict[int, list[tuple[str, date]]] = {goat: [], plain: []}
    for day in (D(2026, 9, 1), D(2026, 10, 1), D(2026, 11, 1)):
        await sweep(monkeypatch, farm_id, day)
        for animal_id in asked:
            asked[animal_id] += await rounds_asking(farm_id, animal_id, "FMD")
    assert ("fmd_vaccination_round", D(2026, 9, 1)) in asked[plain]
    assert asked[goat], (
        "no round asks the goat for FMD between 1 September and 1 November 2026, although "
        "her vet-set repeat fell due on 1 October 2026 and the next FMD round is 1 March 2027"
    )


# ---------------------------------------------------------------------------
# The booster cohort: course_unboosted, its booster date and the floors
# ---------------------------------------------------------------------------
BOOSTER_KEY = "young_stock_booster_round"
FIRST_DOSE_KEY = "young_stock_first_dose_round"
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


async def month_round_targets(
    farm_id: int, title_key: str, components: list[str], anchor: date
) -> set[int]:
    """The targets of ``anchor``'s month round of the course step (empty
    when the sweep declared none: nobody was due)."""
    rounds = [
        task
        for task in await herd_rounds(farm_id, title_key)
        if isinstance(task.title_args, dict)
        and task.title_args.get("components") == components
        and task.title_args.get("month") == MONTHS[anchor.month - 1]
        and str(task.title_args.get("year")) == str(anchor.year)
    ]
    assert len(rounds) <= 1, rounds
    return set(await round_target_ids(rounds[0].id)) if rounds else set()


async def test_the_booster_cohort_reads_an_unboosted_course_by_its_first_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q2 and H07-VALUES: doses under 14 days apart are one dose,
    the earliest, and its booster is due 28 days after that first dose (a
    vet-set date on either dose replaces it); a dose 14 days after the first
    completes the course. A computed booster is first asked on day 21, a
    vet-dated one never before day 14."""
    headers, farm_id = await swept_farm(client)

    async def goat(tag: str) -> int:
        return json_int((await make_animal(client, headers, tag, estimated_dob=ADULT_DOB))["id"])

    pair_13 = await goat("ET-PAIR-13")  # 3 and 16 November: booster 1 December
    vet_second = await goat("ET-VET-2ND")  # 3 and 10 November, vet's 20 December on the 2nd
    vet_first = await goat("ET-VET-1ST")  # 3 November with the vet's 20 December, then 10 Nov
    boosted = await goat("ET-14")  # 3 and 17 November: a course
    day_21 = await goat("FMD-DAY-21")  # 10 November: booster 8 December, asked on day 21
    day_20 = await goat("FMD-DAY-20")  # 11 November: booster 9 December, past the 8th
    vet_day_14 = await goat("FMD-VET-14")  # 17 November with the vet's 25 November
    vet_day_13 = await goat("FMD-VET-13")  # 18 November with the vet's 25 November
    await seed_dose(farm_id, pair_13, ET, D(2026, 11, 3))
    await seed_dose(farm_id, pair_13, ET, D(2026, 11, 16))
    await seed_dose(farm_id, vet_second, ET, D(2026, 11, 3))
    await seed_dose(farm_id, vet_second, ET, D(2026, 11, 10), next_due=D(2026, 12, 20))
    await seed_dose(farm_id, vet_first, ET, D(2026, 11, 3), next_due=D(2026, 12, 20))
    await seed_dose(farm_id, vet_first, ET, D(2026, 11, 10))
    await seed_dose(farm_id, boosted, ET, D(2026, 11, 3))
    await seed_dose(farm_id, boosted, ET, D(2026, 11, 17))
    await seed_dose(farm_id, day_21, "FMD", D(2026, 11, 10))
    await seed_dose(farm_id, day_20, "FMD", D(2026, 11, 11))
    await seed_dose(farm_id, vet_day_14, "FMD", D(2026, 11, 17), next_due=D(2026, 11, 25))
    await seed_dose(farm_id, vet_day_13, "FMD", D(2026, 11, 18), next_due=D(2026, 11, 25))

    december = D(2026, 12, 1)
    await sweep(monkeypatch, farm_id, december)
    # The sweep runs every few minutes: a second pass declares nothing twice
    # (month_round_targets asserts one round per step and month).
    await sweep(monkeypatch, farm_id, december)
    et_december = await month_round_targets(farm_id, BOOSTER_KEY, [ET], december)
    fmd_december = await month_round_targets(farm_id, BOOSTER_KEY, ["FMD"], december)
    assert pair_13 in et_december  # 3 November + 28 days, not 16 November + 28
    assert et_december.isdisjoint({vet_second, vet_first, boosted})
    assert day_21 in fmd_december and vet_day_14 in fmd_december
    assert fmd_december.isdisjoint({day_20, vet_day_13})

    january = D(2027, 1, 1)
    await sweep(monkeypatch, farm_id, january)
    et_january = await month_round_targets(farm_id, BOOSTER_KEY, [ET], january)
    fmd_january = await month_round_targets(farm_id, BOOSTER_KEY, ["FMD"], january)
    assert {vet_second, vet_first} <= et_january
    assert boosted not in et_january
    assert {day_20, vet_day_13} <= fmd_january


async def test_the_catch_up_window_is_240_days_to_the_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q6: COHORT_CATCH_UP_DAYS 240. December 2026's window opens on
    5 April 2026 (1 December less 240 days), for first doses and boosters."""
    headers, farm_id = await swept_farm(client)

    async def kid(tag: str, born: date) -> int:
        return json_int((await make_kid(client, headers, tag, sex="F", born=born))["id"])

    et_edge = await kid("CU-ET-EDGE", D(2026, 2, 5))  # 2 months on 5 April
    et_past = await kid("CU-ET-PAST", D(2026, 2, 4))  # 2 months on 4 April
    four_edge = await kid("CU-4M-EDGE", D(2025, 12, 5))  # 4 months on 5 April
    four_past = await kid("CU-4M-PAST", D(2025, 12, 4))  # 4 months on 4 April
    adult_edge = json_int(
        (await make_animal(client, headers, "CU-BOOST-EDGE", estimated_dob=ADULT_DOB))["id"]
    )
    adult_past = json_int(
        (await make_animal(client, headers, "CU-BOOST-PAST", estimated_dob=ADULT_DOB))["id"]
    )
    # Lone FMD doses whose booster dates are 5 and 4 April.
    await seed_dose(farm_id, adult_edge, "FMD", D(2026, 3, 8))
    await seed_dose(farm_id, adult_past, "FMD", D(2026, 3, 7))
    # The older kids already have their ET course, so only the 4-month step
    # is in question for them.
    for older in (four_edge, four_past):
        await seed_dose(farm_id, older, ET, D(2026, 2, 5))
        await seed_dose(farm_id, older, ET, D(2026, 3, 5))
    december = D(2026, 12, 1)
    await sweep(monkeypatch, farm_id, december)
    et_round = await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], december)
    four_round = await month_round_targets(
        farm_id, FIRST_DOSE_KEY, ["FMD", "PPR", "Goat Pox"], december
    )
    fmd_boosters = await month_round_targets(farm_id, BOOSTER_KEY, ["FMD"], december)
    assert et_edge in et_round and et_past not in et_round
    assert four_edge in four_round and four_past not in four_round
    assert adult_edge in fmd_boosters and adult_past not in fmd_boosters


# ---------------------------------------------------------------------------
# A herd round defers to the kids' course only while a current round asks
# ---------------------------------------------------------------------------
async def test_a_herd_round_lists_a_kid_whose_only_asking_kids_round_is_stale(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-08's RoundCohort change: with the 240-day catch-up a kid stays in
    next month's window for months after its own kids' round. A kid listed
    by March's 4-month round, still open in September (overdue), is asked by
    no later kids' round (each defers to the open one), so the September FMD
    round lists it. A kid listed by August's round (last month's, still
    current) is left to the course as before."""
    headers, farm_id = await swept_farm(client)
    stale = json_int(
        (await make_kid(client, headers, "STALE-4M", sex="F", born=D(2025, 11, 1)))["id"]
    )
    current = json_int(
        (await make_kid(client, headers, "CURRENT-4M", sex="F", born=D(2026, 4, 1)))["id"]
    )
    # Both kids had their ET course, so only the 4-month vaccines are owed.
    # dated-repeats-and-young-stock-guards re-baseline: the ET booster carries
    # the vet's yearly date, so no farm-protocol ET repeat lists them (and
    # holds their FMD) in these months.
    for kid_id, born in ((stale, D(2025, 11, 1)), (current, D(2026, 4, 1))):
        await seed_dose(farm_id, kid_id, ET, born + timedelta(days=61))
        await seed_dose(
            farm_id, kid_id, ET, born + timedelta(days=90), next_due=born + timedelta(days=455)
        )
    four = ["FMD", "PPR", "Goat Pox"]
    march = D(2026, 3, 1)
    await sweep(monkeypatch, farm_id, march)
    assert stale in await month_round_targets(farm_id, FIRST_DOSE_KEY, four, march)
    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # the June and August 4-month rounds come on the 10th.
    for month in range(4, 9):
        await sweep(monkeypatch, farm_id, D(2026, month, 1))
        if month in (6, 8):
            await sweep(monkeypatch, farm_id, D(2026, month, 10))
    assert current in await month_round_targets(farm_id, FIRST_DOSE_KEY, four, D(2026, 8, 1))
    september = D(2026, 9, 1)
    await sweep(monkeypatch, farm_id, september)
    (fmd_round,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.due_date == september
    ]
    listed = set(await round_target_ids(fmd_round.id))
    assert stale in listed
    assert current not in listed
    # Someone still asks each kid for FMD.
    assert await rounds_asking(farm_id, stale, "FMD")
    assert await rounds_asking(farm_id, current, "FMD")


# ---------------------------------------------------------------------------
# The void path reads the reach rule (health_void twins)
# ---------------------------------------------------------------------------
async def test_voiding_a_ppr_dose_whose_vet_date_held_its_twins_credit_asks_again(
    client: httpx.AsyncClient,
) -> None:
    """A PPR dose and a near-duplicate 9 days later: one dose, read with the
    vet-set date on the first (1 January 2028, beyond 15 December 2026 + 28
    days), so the 15 December 2026 round credits the pair, citing the later
    entry. Voiding the first entry leaves the later one alone: 10 November
    2024 + 36 months does not reach 17 November 2027, so the open round must
    ask again although the credit it held cites a live record (health_void
    _primed_credits re-checks a programme without a booster since hfu-08)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    goat = json_int((await make_animal(client, headers, "PPR-PAIR", estimated_dob=ADULT_DOB))["id"])
    first = await seed_dose(farm_id, goat, "PPR", D(2024, 11, 1), next_due=D(2028, 1, 1))
    later = await seed_dose(farm_id, goat, "PPR", D(2024, 11, 10))
    task_id = await declared_round(
        farm_id,
        title=PPR_TITLE,
        title_key="ppr_vaccination_round",
        on=D(2026, 12, 15),
        title_args={"year": 2026, "due_date": "2026-12-15"},
    )
    assert (await coverage(task_id))[(goat, "PPR")] == later
    await voided_ok(client, headers, first, reason="Entered on the wrong goat")
    assert (goat, "PPR") not in await coverage(task_id)
    assert await rounds_asking(farm_id, goat, "PPR")


async def test_voiding_the_pre_kidding_dose_that_covered_the_may_round_asks_her_for_et(
    client: httpx.AsyncClient,
) -> None:
    """Register Q4: the pre-kidding ET + TT dose is her ET dose, so the May
    round credits it; once it is voided her older ET course (March 2025)
    does not reach the next May round, so the open round asks her again."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = json_int((await make_animal(client, headers, "PK-VOID", estimated_dob=ADULT_DOB))["id"])
    await seed_dose(farm_id, doe, ET, D(2025, 3, 1))
    await seed_dose(farm_id, doe, ET, D(2025, 3, 29))
    pre_kidding = await seed_dose(farm_id, doe, PRE_KIDDING, D(2026, 4, 15))
    task_id = await declared_round(
        farm_id,
        title=ET_HS_TITLE,
        title_key="et_hs_premonsoon_round",
        on=D(2026, 5, 1),
        title_args={"year": 2026, "month": "May", "due_date": "2026-05-01"},
    )
    assert (await coverage(task_id))[(doe, ET)] == pre_kidding
    await voided_ok(client, headers, pre_kidding, reason="Given to another doe")
    assert (doe, ET) not in await coverage(task_id)
    assert await rounds_asking(farm_id, doe, ET)


# ---------------------------------------------------------------------------
# The early course in the kids' rounds: the 14-42-day dated booster
# ---------------------------------------------------------------------------
async def test_an_early_course_counts_only_with_a_dated_booster_14_to_42_days_later(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register H07-VALUES (2): a dose below the valid window counts as the
    primary of an inactivated course (FMD, ET) only when it carries a next-
    due date 14 to 42 days after it, and for ET only when the dam was not
    protected or is not recorded. Kids born 20 June 2026 with no dam on
    record: a day-7 ET dose (27 June) counts with a dated booster on day 14
    or 42 after it and not on day 13 or 43, so only the latter are in
    September's 2-month ET round; an FMD dose at 2.5 months (5 September)
    likewise, so November's 4-month round credits its FMD or asks it."""
    headers, farm_id = await swept_farm(client)
    born = D(2026, 6, 20)

    async def kid(tag: str) -> int:
        return json_int((await make_kid(client, headers, tag, sex="F", born=born))["id"])

    et_dose, fmd_dose = D(2026, 6, 27), D(2026, 9, 5)
    et_kids = {gap: await kid(f"EARLY-ET-{gap}") for gap in (13, 14, 42, 43)}
    fmd_kids = {gap: await kid(f"EARLY-FMD-{gap}") for gap in (13, 14, 42, 43)}
    for gap, kid_id in et_kids.items():
        await seed_dose(farm_id, kid_id, ET, et_dose, next_due=et_dose + timedelta(days=gap))
    for gap, kid_id in fmd_kids.items():
        await seed_dose(farm_id, kid_id, "FMD", fmd_dose, next_due=fmd_dose + timedelta(days=gap))

    september = D(2026, 9, 1)
    await sweep(monkeypatch, farm_id, september)
    et_round = await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], september)
    assert {et_kids[13], et_kids[43]} <= et_round
    assert et_round.isdisjoint({et_kids[14], et_kids[42]})

    november = D(2026, 11, 1)
    await sweep(monkeypatch, farm_id, november)
    four = ["FMD", "PPR", "Goat Pox"]
    (four_round,) = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE_KEY)
        if isinstance(task.title_args, dict)
        and task.title_args.get("components") == four
        and task.title_args.get("month") == "November"
    ]
    assert set(fmd_kids.values()) <= set(await round_target_ids(four_round.id))
    credits = await coverage(four_round.id)
    assert (fmd_kids[14], "FMD") in credits and (fmd_kids[42], "FMD") in credits
    assert (fmd_kids[13], "FMD") not in credits and (fmd_kids[43], "FMD") not in credits


# ---------------------------------------------------------------------------
# The go-live gap report reads the same unboosted course
# ---------------------------------------------------------------------------
async def test_the_gap_report_lists_each_unboosted_course_once_from_its_first_dose(
    client: httpx.AsyncClient,
) -> None:
    """backend/scripts/report_vaccination_gaps.py sections 3 and 4 use the
    course's own rule (course_first_dose, course_unboosted,
    course_booster_date): a near-duplicate pair is one row, dated on its
    first dose, with the booster date from that dose or the vet's date on
    either entry; a course boosted 14 days after its first dose is in
    neither section."""
    script = runpy.run_path(GAP_REPORT, run_name="report_vaccination_gaps_hfu_08_independent")
    headers, farm_id = await swept_farm(client)

    async def grower(tag: str) -> int:
        return json_int((await make_animal(client, headers, tag, estimated_dob="2025-06-01"))["id"])

    pair = await grower("GAP-PAIR")
    pair_vet = await grower("GAP-PAIR-VET")
    old_pair = await grower("GAP-OLD-PAIR")
    boosted = await grower("GAP-BOOSTED")
    await seed_dose(farm_id, pair, "FMD", D(2026, 11, 2))
    await seed_dose(farm_id, pair, "FMD", D(2026, 11, 8))
    await seed_dose(farm_id, pair_vet, "FMD", D(2026, 11, 2))
    await seed_dose(farm_id, pair_vet, "FMD", D(2026, 11, 8), next_due=D(2026, 12, 5))
    await seed_dose(farm_id, old_pair, "FMD", D(2026, 1, 1))
    await seed_dose(farm_id, old_pair, "FMD", D(2026, 1, 5))
    await seed_dose(farm_id, boosted, "FMD", D(2026, 1, 1))
    await seed_dose(farm_id, boosted, "FMD", D(2026, 1, 15))
    printed: list[str] = []
    (gaps,) = await script["report"](
        get_sessionmaker(), farm_ids=[farm_id], as_of=D(2026, 11, 25), emit=printed.append
    )
    due = [(item.animal_id, item.dose_on, item.booster_on) for item in gaps.boosters]
    past = [(item.animal_id, item.dose_on, item.booster_on) for item in gaps.past_boosters]
    assert sorted(row for row in due if row[0] in {pair, pair_vet}) == sorted(
        [(pair, D(2026, 11, 2), D(2026, 11, 30)), (pair_vet, D(2026, 11, 2), D(2026, 12, 5))]
    )
    assert [row for row in past if row[0] == old_pair] == [
        (old_pair, D(2026, 1, 1), D(2026, 1, 29))
    ]
    assert boosted not in {row[0] for row in due + past}


async def test_a_dam_protected_by_a_tetanus_linked_et_tt_vial_leaves_her_kid_its_2_month_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q6 and H07-VALUES (2): a first-week ET dose counts as an
    early course only for a kid whose dam did not protect it (no ET-
    containing dose 14-56 days before kidding that followed an earlier one
    by 14 days) or has no dam recorded. Here the dam had ET 50 days before
    kidding and an ET + TT vial 30 days before it, recorded under "Tetanus
    (TT)" with the target "ET + TT" (docs/field-workflows.md: a target
    naming both counts for both). Her kid's schedule reads her as protected,
    flags its day-7 dose as given too young and shows ET overdue from the
    2-month date, so the September 2-month round must ask it. Before hfu-08
    the kids' rounds never counted a day-7 dose and asked it."""
    headers, farm_id = await swept_farm(client)
    born = D(2026, 6, 20)
    dam = json_int((await make_animal(client, headers, "DAM-TT-ET", estimated_dob=ADULT_DOB))["id"])
    await seed_dose(farm_id, dam, ET, born - timedelta(days=50))
    await vaccine(
        client,
        headers,
        dam,
        born - timedelta(days=30),
        target="ET + TT",
        template=TT,
        product="ET + TT vial",
    )
    kid = json_int((await make_kid(client, headers, "KID-OF-TT-DAM", sex="F", born=born))["id"])
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == kid).values(dam_id=dam))
        await db.commit()
    await seed_dose(farm_id, kid, ET, born + timedelta(days=7), next_due=born + timedelta(days=35))
    september = D(2026, 9, 1)
    monkeypatch.setattr("app.services.health.today", lambda *_args, **_kwargs: september)
    read = await client.get(f"/api/health/schedule/{kid}", headers=headers)
    assert read.status_code == 200, read.text
    (row,) = [row for row in read.json()["rows"] if row["template_name"] == ET]
    assert (row["status"], row["below_min_age_dose"]) == ("OVERDUE", True)
    await sweep(monkeypatch, farm_id, september)
    assert kid in await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], september), (
        "the 2-month ET round leaves out a kid whose schedule shows ET overdue: the kids' "
        "course reads its dam as unprotected (her ET + TT vial is linked to Tetanus) and "
        "counts the day-7 dose as an early course"
    )


# ===========================================================================
# Verification round 2
# ===========================================================================
FMD_KEY = "fmd_vaccination_round"
ET_HS_KEY = "et_hs_premonsoon_round"
SEPTEMBER = D(2026, 9, 1)


def round_args(day: date, *, with_month: bool = True) -> dict[str, object]:
    """A cadence round's title_args for ``day``."""
    args: dict[str, object] = {"year": day.year, "due_date": day.isoformat()}
    if with_month:
        args["month"] = MONTHS[day.month - 1]
    return args


async def anchor_credits(
    farm_id: int, programme: str, animal_ids: Sequence[int], anchor: date
) -> dict[int, int | None]:
    """herd_anchor_credit over the schedule's evidence loader: the dose a
    herd round that took each animal in on ``anchor`` counts (the pure twin
    of an open round's re-credit, services/health_void)."""
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == programme))
        ).scalar_one()
        animals = {
            animal.id: animal
            for animal in (
                await db.execute(select(Animal).where(Animal.id.in_(list(animal_ids))))
            ).scalars()
        }
        evidence = await load_dose_evidence(
            db, farm_id, list(animal_ids), [template], upto=date.max
        )
        return {
            animal_id: herd_anchor_credit(
                template,
                evidence.get(animal_id, {}).get(template.id),
                anchor,
                dob=animals[animal_id].effective_dob,
            )
            for animal_id in animal_ids
        }


# ---------------------------------------------------------------------------
# A dose given while its round is open is the dose that round asked for
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("programme", "round_key", "round_title", "round_day", "dose_day"),
    [
        ("FMD", FMD_KEY, FMD_TITLE, D(2026, 3, 1), D(2026, 3, 5)),
        (ET, ET_HS_KEY, ET_HS_TITLE, D(2026, 5, 1), D(2026, 5, 6)),
    ],
    ids=["march-fmd", "may-et"],
)
async def test_a_dose_given_while_its_round_is_open_covers_it_whatever_date_the_vet_set(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    programme: str,
    round_key: str,
    round_title: str,
    round_day: date,
    dose_day: date,
) -> None:
    """credit_open_rounds (services/health_rounds): however a dose is
    recorded (on its own by the vet, at a camp, through another round),
    each open round that lists the animal re-applies its rule as of the
    dose's day, because "a dose given since the round was declared is the
    dose it asks for" (its docstring); dated_repeat_credited says so too:
    "the dose the round asked for covers it, whatever shorter date the vet
    wrote on it".

    Five adults whose FMD (ET) course of March 2024 has lapsed: the 1 March
    (1 May) 2026 round lists each of them. Days later the farm vet restarts
    each goat's course on its own, recording the dose with the booster date
    the vet wants: 21, 28 or 29 days later, the 6-month date, or none. The
    21- and 28-day dates are ordinary entries (the record route asks no
    confirmation from 21 days for FMD or ET, hfu-16). Each of these doses is
    the dose the round asked for, so the round covers every goat and stops
    listing it, as it did before hfu-08 (a vet date after the dose's day).
    A round that keeps listing a goat dosed that week tells the crew to give
    it the same vaccine again.

    The pure twin of an open round's re-credit (herd_anchor_credit: "the
    newest dose given after that day, the dose the round asked for", which
    a void reads for a closed round) already credits every one of these
    doses; the set-based open-round credit must agree with it."""
    pin_business_day(monkeypatch, dose_day)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    gaps: tuple[int | None, ...] = (21, 28, 29, 182, None)
    goats: dict[int | None, int] = {}
    for gap in gaps:
        goat = json_int(
            (await make_animal(client, headers, f"RESTART-{gap}", estimated_dob=ADULT_DOB))["id"]
        )
        await seed_dose(farm_id, goat, programme, D(2024, 3, 1))
        await seed_dose(farm_id, goat, programme, D(2024, 3, 29))
        goats[gap] = goat
    task_id = await declared_round(
        farm_id,
        title=round_title,
        title_key=round_key,
        on=round_day,
        title_args=round_args(round_day),
    )
    assert set(goats.values()) <= set(await round_target_ids(task_id))
    before = await coverage(task_id)
    assert all((goat, programme) not in before for goat in goats.values())
    doses: dict[int | None, int] = {}
    for gap, goat in goats.items():
        extra: dict[str, str] = (
            {}
            if gap is None
            else {
                "next_due_date": (dose_day + timedelta(days=gap)).isoformat(),
                "next_due_authority": "Farm vet: course restarted",
            }
        )
        doses[gap] = await vaccine(
            client, headers, goat, dose_day, target=programme, template=programme, **extra
        )
    # The pure twin, as of the day the round took them in.
    anchored = await anchor_credits(farm_id, programme, list(goats.values()), round_day)
    assert {gap: anchored[goat] for gap, goat in goats.items()} == doses
    after = await coverage(task_id)
    still_asked = {
        gap: await rounds_asking(farm_id, goat, programme)
        for gap, goat in goats.items()
        if after.get((goat, programme)) != doses[gap]
    }
    assert not still_asked, (
        f"the open {programme} round still asks goats dosed on {dose_day} for {programme} "
        f"(by the vet's booster gap in days): {still_asked}"
    )


# ---------------------------------------------------------------------------
# The set-based credit and its pure twin agree on random histories
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RandomRound:
    """A herd round snapshotted on ``day`` and the template values it reads."""

    label: str
    programme: str
    title: str
    title_key: str
    day: date
    repeat_months: int
    booster: bool
    juvenile: bool
    with_month: bool = True


RANDOM_ROUNDS: tuple[RandomRound, ...] = (
    RandomRound("march-fmd", "FMD", FMD_TITLE, FMD_KEY, D(2026, 3, 1), 6, True, False),
    RandomRound("september-fmd", "FMD", FMD_TITLE, FMD_KEY, D(2026, 9, 1), 6, True, False),
    # Rounds between series dates (a round started by hand): on 15 February
    # the next series round is 1 March, whose reach day is before S, so the
    # floor is S + 29 days; on 15 June it is the reach day (4 August).
    RandomRound("mid-february-fmd", "FMD", FMD_TITLE, FMD_KEY, D(2026, 2, 15), 6, True, False),
    RandomRound("mid-june-fmd", "FMD", FMD_TITLE, FMD_KEY, D(2026, 6, 15), 6, True, False),
    RandomRound("may-et", ET, ET_HS_TITLE, ET_HS_KEY, D(2026, 5, 1), 12, True, False),
    RandomRound(
        "december-ppr",
        "PPR",
        PPR_TITLE,
        "ppr_vaccination_round",
        D(2026, 12, 15),
        36,
        False,
        True,
        with_month=False,
    ),
    RandomRound(
        "november-goat-pox",
        "Goat Pox",
        GOAT_POX_TITLE,
        "goat_pox_round",
        D(2026, 11, 1),
        36,
        False,
        True,
    ),
)
RANDOM_HISTORIES = 40


def _days(day: date, offset: int) -> date:
    return day + timedelta(days=offset)


def random_history(rng: random.Random, spec: RandomRound, threshold: date, index: int) -> History:
    """One seeded history, dense around the repaired rule's boundaries: the
    latest group's first dose on or about the reach day, 28 days before S, a
    near-duplicate's edge or S itself; a lone dose, a completed course, a
    near-duplicate pair or both; for ET sometimes a pre-kidding ET + TT
    dose; and a vet date (on the latest dose, the group's first or an older
    one) on or about the floor, S + 28 days, the reach day or a booster's
    21 and 28 days, or anywhere up to 1,200 days on. For PPR and Goat Pox a
    third of the animals are kids aged 6 to 8 months."""
    day = spec.day
    reach_day = earliest_reaching_dose_day(threshold, spec.repeat_months)
    floor = dated_repeat_floor(day, threshold)
    born = _days(day, -rng.randint(190, 250)) if spec.juvenile and rng.random() < 0.35 else None
    if born is not None:
        first = _days(day, -rng.randint(0, 90))
    else:
        first = rng.choice(
            (
                _days(reach_day, -1),
                reach_day,
                _days(reach_day, 1),
                _days(day, -29),
                _days(day, -28),
                _days(day, -27),
                _days(day, -13),
                day,
                _days(day, -rng.randint(0, 900)),
            )
        )
    first = min(first, day)
    shape = rng.choice(("lone", "boosted", "boosted", "near-pair", "boosted-near-pair"))
    if born is not None and shape.startswith("boosted"):
        shape = "lone"  # a kid's older dose would come before its birth
    dates: list[date] = []
    if shape.startswith("boosted"):
        dates.append(_days(first, -rng.randint(14, 400)))
    dates.append(first)
    if shape.endswith("near-pair"):
        dates.append(_days(first, rng.randint(1, 13)))
    templates = [spec.programme] * len(dates)
    if spec.programme == ET and rng.random() < 0.25:
        templates[rng.randrange(len(dates))] = PRE_KIDDING
    vets: list[date | None] = [None] * len(dates)
    if rng.random() < 0.6:
        carrier = rng.randrange(len(dates))
        carried = dates[carrier]
        vet = rng.choice(
            (
                _days(floor, -1),
                floor,
                _days(floor, 1),
                _days(day, 27),
                _days(day, 28),
                _days(day, 29),
                _days(threshold, -1),
                threshold,
                _days(carried, 21),
                _days(carried, 28),
                _days(carried, rng.randint(14, 1200)),
            )
        )
        vets[carrier] = vet if vet > carried else _days(carried, 1)
    return History(
        f"{spec.label}-{index}",
        tuple(
            g(template, on, vet) for template, on, vet in zip(templates, dates, vets, strict=True)
        ),
        None,
        born=born,
    )


@pytest.mark.parametrize("spec", RANDOM_ROUNDS, ids=[spec.label for spec in RANDOM_ROUNDS])
async def test_random_histories_get_the_same_credit_from_the_sql_rule_and_its_pure_twin(
    client: httpx.AsyncClient, spec: RandomRound
) -> None:
    """Invariant I4 of the round-1 repair: the set-based credit
    (precredit_recent_coverage over _recent_dose_conditions, the snapshot's
    rule) and its pure twin (herd_window_credit over load_dose_evidence, the
    rule a void catch-up and a closed round's judgement read) credit the
    same dose for every history, dated repeats on both sides of
    dated_repeat_floor and of the recent-dose clause included. Forty seeded
    random histories per round (a fixed seed: the same histories every run),
    compared for every animal the round lists; both verdicts occur."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == spec.programme))
        ).scalar_one()
    assert template.repeat_months == spec.repeat_months
    assert bool(template.booster_weeks) is spec.booster
    assert template.juvenile_revaccination is spec.juvenile
    threshold = reach_threshold(spec.programme, spec.day, template.repeat_months)
    assert threshold is not None
    rng = random.Random(f"hfu-08 verification round 2 / {spec.label}")
    histories = [random_history(rng, spec, threshold, index) for index in range(RANDOM_HISTORIES)]
    animals: dict[str, int] = {}
    for index, history in enumerate(histories):
        animal_id = await animal_for(client, headers, history, index)
        animals[history.label] = animal_id
        for given in history.doses:
            await seed_dose(farm_id, animal_id, given.template, given.on, next_due=given.vet)
    task_id = await herd_round(
        farm_id,
        title_key=spec.title_key,
        title=spec.title,
        snapshot_day=spec.day,
        title_args=round_args(spec.day, with_month=spec.with_month),
    )
    listed = set(await round_target_ids(task_id))
    sql = await coverage(task_id)
    pure = await pure_credits(farm_id, spec.programme, list(animals.values()), spec.day)
    wrong: list[str] = []
    compared = credited = 0
    for history in histories:
        animal_id = animals[history.label]
        if animal_id not in listed:
            continue
        compared += 1
        got_sql = sql.get((animal_id, spec.programme))
        credited += got_sql is not None
        if got_sql != pure[animal_id]:
            doses = ", ".join(
                f"{given.template} {given.on}" + (f" (vet {given.vet})" if given.vet else "")
                for given in history.doses
            )
            wrong.append(
                f"{history.label} born {history.born}: {doses}; sql {got_sql}, "
                f"pure {pure[animal_id]}"
            )
    assert not wrong, "\n".join(wrong)
    assert compared >= RANDOM_HISTORIES * 3 // 4, (compared, len(histories))
    assert 0 < credited < compared


# ---------------------------------------------------------------------------
# The exact early course: an FMD course recorded by its text only
# ---------------------------------------------------------------------------
async def unlinked_vaccine(
    farm_id: int,
    animal_id: int,
    on: date,
    *,
    target: str | None,
    product: str | None,
    next_due: date | None,
    recorded: str | None = None,
) -> int:
    """A VACCINE record linked to no template (an imported or legacy row),
    read on the schedule page by its recorded programme name, else by its
    text. A next-due date needs a recorded name (ck_health_events_next_due_
    provenance)."""
    async with get_sessionmaker()() as db:
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type="VACCINE",
            disease_target=target,
            product_name=product,
            schedule_template_name=recorded,
            schedule_template_id=None,
            next_due_date=next_due,
            next_due_authority="Farm vet" if next_due is not None else None,
        )
        db.add(event)
        await db.commit()
        return event.id


async def schedule_row(animal_id: int, programme: str) -> dict[str, object]:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        (row,) = [
            row
            for row in await vaccination_schedule_for_animal(db, animal)
            if row["template"].name == programme
        ]
        return dict(row)


async def test_a_text_only_fmd_early_course_counts_in_the_kids_rounds_as_on_its_schedule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register H07-VALUES (2): an FMD dose below the valid window (4 months
    less 14 days) is an early course's primary when it carries a dated
    booster 14 to 42 days later; FMD has no dam condition. The round-1
    repair makes the kids' rounds count exactly what the kid's schedule
    counts, of any linkage (young_stock.with_early_courses): "a text-only
    early FMD dose is also read as the schedule reads it".

    Kids born 20 June 2026, each with an FMD dose on 5 September (2.5
    months) carrying the vet's 3 October booster date: one linked to FMD,
    one an unlinked (legacy) record with the recorded name FMD (product
    Raksha Ovac), and one unlinked record naming FMD in its target with no
    booster date (no early course). On
    1 October the schedule counts the first two and the October FMD booster
    round lists exactly those two; the November 4-month round lists all
    three (they lack PPR and Goat Pox) and credits FMD with the dose the
    schedule counts, and only for the first two."""
    headers, farm_id = await swept_farm(client)
    born = D(2026, 6, 20)
    dose_on, booster_on = D(2026, 9, 5), D(2026, 10, 3)

    async def kid(tag: str) -> int:
        return json_int((await make_kid(client, headers, tag, sex="F", born=born))["id"])

    linked, text_only, undated = (
        await kid("FMD-LINKED"),
        await kid("FMD-TEXT"),
        await kid("FMD-UNDATED"),
    )
    doses = {
        linked: await seed_dose(farm_id, linked, "FMD", dose_on, next_due=booster_on),
        text_only: await unlinked_vaccine(
            farm_id,
            text_only,
            dose_on,
            target="FMD",
            product="Raksha Ovac",
            next_due=booster_on,
            recorded="FMD",
        ),
        undated: await unlinked_vaccine(
            farm_id, undated, dose_on, target="FMD", product="Raksha Ovac", next_due=None
        ),
    }
    october = D(2026, 10, 1)
    pin_business_day(monkeypatch, october)
    rows = {animal: await schedule_row(animal, "FMD") for animal in doses}
    assert rows[linked]["latest_dose_id"] == doses[linked]
    assert rows[text_only]["latest_dose_id"] == doses[text_only]
    assert rows[text_only]["next_due"] == booster_on
    assert rows[undated]["latest_dose_id"] is None
    assert rows[undated]["below_min_age_dose"] is True
    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # October is a worm-check month, so its FMD booster round comes on the
    # 10th (the window is still counted from the 1st).
    pin_business_day(monkeypatch, D(2026, 10, 10))
    await run_ensure(farm_id)
    # The sweep runs every few minutes: a second pass, which loads the early
    # courses again, declares nothing twice (month_round_targets asserts one
    # round per step and month).
    await run_ensure(farm_id)
    fmd_boosters = await month_round_targets(farm_id, BOOSTER_KEY, ["FMD"], october)
    assert {linked, text_only} <= fmd_boosters, "the booster round skips an early FMD course"
    assert undated not in fmd_boosters
    november = D(2026, 11, 1)
    pin_business_day(monkeypatch, november)
    await run_ensure(farm_id)
    four = ["FMD", "PPR", "Goat Pox"]
    (four_round,) = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE_KEY)
        if isinstance(task.title_args, dict)
        and task.title_args.get("components") == four
        and task.title_args.get("month") == "November"
    ]
    assert set(doses) <= set(await round_target_ids(four_round.id))
    credits = await coverage(four_round.id)
    assert credits.get((linked, "FMD")) == doses[linked]
    assert credits.get((text_only, "FMD")) == doses[text_only]
    assert (undated, "FMD") not in credits


# ---------------------------------------------------------------------------
# The exact early course after a void of the kid's own primary
# ---------------------------------------------------------------------------
async def test_voiding_a_kids_early_course_primary_puts_it_back_in_its_2_month_et_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register H07-VALUES (2) and hfu-09: a voided record is no dose. Two
    kids born 20 June 2026 with no dam recorded each had a day-7 ET dose
    (27 June) carrying the vet's day-35 booster date, and that booster on
    25 July: a completed early course, so neither is in September's 2-month
    ET round. The first kid's day-7 dose is voided on 30 July (entered on
    the wrong kid). Its day-35 dose, given below the valid window with no
    early primary before it, no longer counts: the kid's schedule shows ET
    overdue from 2 months with a dose given too young, and the 2-month round
    must list it. The second kid keeps its course and is left out."""
    headers, farm_id = await swept_farm(client)
    born = D(2026, 6, 20)
    voided_kid = json_int(
        (await make_kid(client, headers, "EARLY-VOIDED", sex="F", born=born))["id"]
    )
    kept_kid = json_int((await make_kid(client, headers, "EARLY-KEPT", sex="F", born=born))["id"])
    primaries: dict[int, int] = {}
    boosters: dict[int, int] = {}
    for kid in (voided_kid, kept_kid):
        primaries[kid] = await seed_dose(
            farm_id, kid, ET, born + timedelta(days=7), next_due=born + timedelta(days=35)
        )
        boosters[kid] = await seed_dose(farm_id, kid, ET, born + timedelta(days=35))
    pin_business_day(monkeypatch, D(2026, 7, 30))
    await voided_ok(client, headers, primaries[voided_kid], reason="Entered on the wrong kid")
    pin_business_day(monkeypatch, SEPTEMBER)
    voided_row = await schedule_row(voided_kid, ET)
    kept_row = await schedule_row(kept_kid, ET)
    assert (
        voided_row["status"],
        voided_row["latest_dose_id"],
        voided_row["below_min_age_dose"],
    ) == (
        "OVERDUE",
        None,
        True,
    )
    assert kept_row["latest_dose_id"] == boosters[kept_kid]
    await run_ensure(farm_id)
    first = await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], SEPTEMBER)
    assert voided_kid in first, (
        "the 2-month ET round leaves out a kid whose only early-course primary was voided"
    )
    assert kept_kid not in first


# ===========================================================================
# Verification round 3
# ===========================================================================
PPR_KEY = "ppr_vaccination_round"
GOAT_POX_KEY = "goat_pox_round"


def pox(on: date, vet: date | None = None) -> Given:
    return g("Goat Pox", on, vet)


def ppr_round(day: date) -> Round:
    """A PPR round snapshotted on ``day`` (the anniversary round's args)."""
    return Round("PPR", PPR_TITLE, PPR_KEY, day, round_args(day, with_month=False))


def pox_round(day: date) -> Round:
    return Round("Goat Pox", GOAT_POX_TITLE, GOAT_POX_KEY, day, round_args(day))


# Birthdays whose 6- and 7-month days are clamped to a month's end, and a
# leap day: add_months and the set-based credit's make_interval must agree.
JUL_31 = D(2026, 7, 31)  # 4 months 30 Nov; 6 months 31 Jan 2027; 7 months 28 Feb 2027
AUG_31 = D(2025, 8, 31)  # 4 months 31 Dec; 6 months 28 Feb 2026; 7 months 31 Mar 2026
JAN_31 = D(2026, 1, 31)  # 4 months 31 May; 6 months 31 Jul 2026; 7 months 31 Aug 2026
LEAP = D(2024, 2, 29)  # 4 months 29 Jun; 6 months 29 Aug 2024; 7 months 29 Sep 2024

# Register Q1 and Q6 ("PPR/pox doses given under 6 months only while the
# animal is under 7 months"; "second PPR + pox at 7 months for a first dose
# under 6 months") and the round-2 repair: a juvenile dose's vet-set date
# counts while it is after S, never by the dated-repeat floor, and a latest
# dose dated on S itself is the round's own dose, whatever its date. An adult
# dose (from 6 months to the day) keeps the dated-repeat rule: on a manual
# PPR round between series days its floor is the coming 15 December's reach
# day (the next 15 December less 28 days).
JUVENILE_ROUNDS: dict[str, tuple[Round, tuple[History, ...]]] = {
    # 27 February 2027: T 17 November 2027; S - 28 is 30 January.
    "ppr-27-feb-2027": (
        ppr_round(D(2027, 2, 27)),
        (
            History("jul31-vet-on-7-months", (ppr(D(2026, 11, 30), D(2027, 2, 28)),), 0, JUL_31),
            History(
                "jul31-vet-on-the-round-day", (ppr(D(2026, 11, 30), D(2027, 2, 27)),), None, JUL_31
            ),
            History("jul31-no-vet", (ppr(D(2026, 11, 30)),), 0, JUL_31),
            History("jul31-last-juvenile-day", (ppr(D(2027, 1, 30), D(2027, 2, 28)),), 0, JUL_31),
            # 31 January is 6 months to the day: an adult dose, whose vet date
            # within 28 days of the round is asked (not the floor, not from
            # the 28 days before S with a date over 28 days ahead).
            History(
                "jul31-6-months-is-adult", (ppr(D(2027, 1, 31), D(2027, 2, 28)),), None, JUL_31
            ),
            # A juvenile dose and a near-duplicate after 6 months: one dose
            # dated on the juvenile first, the vet's date on the second.
            History(
                "jul31-pair-on-juvenile-first",
                (ppr(D(2027, 1, 25)), ppr(D(2027, 2, 5), D(2027, 2, 28))),
                1,
                JUL_31,
            ),
            History("jul31-own-dose-short-date", (ppr(D(2027, 2, 27), D(2027, 3, 13)),), 0, JUL_31),
            History("adult-own-dose-short-date", (ppr(D(2027, 2, 27), D(2027, 3, 13)),), 0),
            History("adult-day-before-short-date", (ppr(D(2027, 2, 26), D(2027, 3, 13)),), None),
        ),
    ),
    # 28 February 2027: the JUL_31 kids are 7 months; S - 28 is 31 January.
    "ppr-28-feb-2027": (
        ppr_round(D(2027, 2, 28)),
        (
            History("jul31-at-7-months", (ppr(D(2026, 11, 30), D(2027, 3, 31)),), None, JUL_31),
            History("jul31-at-7-months-no-vet", (ppr(D(2026, 11, 30)),), None, JUL_31),
            History("jul31-adult-on-the-floor", (ppr(D(2027, 1, 31), D(2027, 11, 17)),), 0, JUL_31),
            # A day short of the floor, but first dosed exactly 28 days before
            # S, its own repeat reaching and its date more than 28 days ahead.
            History(
                "jul31-adult-28-days-before", (ppr(D(2027, 1, 31), D(2027, 11, 16)),), 0, JUL_31
            ),
            History("adult-29-days-before", (ppr(D(2027, 1, 30), D(2027, 11, 16)),), None),
        ),
    ),
    # 30 March 2026: T 17 November 2026; the AUG_31 kids turn 7 months on
    # 31 March, and 27 February is their last juvenile day.
    "ppr-30-mar-2026": (
        ppr_round(D(2026, 3, 30)),
        (
            History("aug31-juvenile-27-feb", (ppr(D(2026, 2, 27), D(2026, 3, 31)),), 0, AUG_31),
            History("aug31-adult-28-feb", (ppr(D(2026, 2, 28), D(2026, 3, 31)),), None, AUG_31),
            History("aug31-juvenile-no-vet", (ppr(D(2026, 1, 15)),), 0, AUG_31),
            History("aug31-own-dose", (ppr(D(2026, 3, 30), D(2026, 4, 9)),), 0, AUG_31),
        ),
    ),
    "ppr-31-mar-2026": (
        ppr_round(D(2026, 3, 31)),
        (
            History("aug31-at-7-months", (ppr(D(2026, 2, 27), D(2026, 4, 30)),), None, AUG_31),
            History("aug31-adult-no-vet", (ppr(D(2026, 2, 28)),), 0, AUG_31),
        ),
    ),
    # Goat Pox, estimated birth dates: 1 August 2026 looks to 15 December
    # 2026 (T 17 November 2026); 30 July is the last juvenile day.
    "pox-1-aug-2026": (
        pox_round(D(2026, 8, 1)),
        (
            History(
                "jan31-pox-vet-7-months",
                (pox(D(2026, 6, 30), D(2026, 8, 31)),),
                0,
                JAN_31,
                estimated=True,
            ),
            History(
                "jan31-pox-last-juvenile-day",
                (pox(D(2026, 7, 30), D(2026, 8, 5)),),
                0,
                JAN_31,
                estimated=True,
            ),
            History(
                "jan31-pox-6-months-is-adult",
                (pox(D(2026, 7, 31), D(2026, 8, 5)),),
                None,
                JAN_31,
                estimated=True,
            ),
            History(
                "jan31-pox-vet-date-passed",
                (pox(D(2026, 6, 30), D(2026, 7, 31)),),
                None,
                JAN_31,
                estimated=True,
            ),
        ),
    ),
    "pox-31-aug-2026": (
        pox_round(D(2026, 8, 31)),
        (
            History(
                "jan31-pox-at-7-months",
                (pox(D(2026, 6, 30), D(2026, 9, 30)),),
                None,
                JAN_31,
                estimated=True,
            ),
            History("jan31-pox-adult-no-vet", (pox(D(2026, 7, 31)),), 0, JAN_31, estimated=True),
        ),
    ),
    # A leap-day birthday: 6 months 29 August, 7 months 29 September 2024;
    # 28 September 2024 looks to 15 December 2024 (T 17 November 2024).
    "ppr-28-sep-2024": (
        ppr_round(D(2024, 9, 28)),
        (
            History("leap-juvenile-28-aug", (ppr(D(2024, 8, 28), D(2024, 9, 29)),), 0, LEAP),
            History("leap-juvenile-no-vet", (ppr(D(2024, 7, 10)),), 0, LEAP),
            History("leap-adult-29-aug", (ppr(D(2024, 8, 29), D(2024, 9, 29)),), None, LEAP),
        ),
    ),
    "ppr-29-sep-2024": (
        ppr_round(D(2024, 9, 29)),
        (
            History("leap-at-7-months", (ppr(D(2024, 8, 28), D(2024, 10, 29)),), None, LEAP),
            History("leap-adult-no-vet", (ppr(D(2024, 8, 29)),), 0, LEAP),
        ),
    ),
}


@pytest.mark.parametrize("round_name", sorted(JUVENILE_ROUNDS))
async def test_juvenile_dates_and_own_doses_on_month_end_birthdays_match_in_both_twins(
    client: httpx.AsyncClient, round_name: str
) -> None:
    """The round-2 repair's two new branches on their boundary days. Every
    animal is a target of the round (past the 4-month age gate, with a
    valid dose, so the kids' course does not take it), and the snapshot's
    set-based credit (_recent_dose_conditions), its pure twin
    (herd_window_credit over load_dose_evidence, the void's rule) and the
    register name the same dose, or none."""
    round_spec, histories = JUVENILE_ROUNDS[round_name]
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    animals: dict[str, int] = {}
    dose_ids: dict[str, list[int]] = {}
    for index, history in enumerate(histories):
        animal_id = await animal_for(client, headers, history, index)
        animals[history.label] = animal_id
        dose_ids[history.label] = [
            await seed_dose(farm_id, animal_id, given.template, given.on, next_due=given.vet)
            for given in history.doses
        ]
    task_id = await herd_round(
        farm_id,
        title_key=round_spec.title_key,
        title=round_spec.title,
        snapshot_day=round_spec.day,
        title_args=round_spec.title_args,
    )
    listed = set(await round_target_ids(task_id))
    missing = sorted(label for label, animal_id in animals.items() if animal_id not in listed)
    assert not missing, f"the {round_name} round does not list {missing}"
    sql = await coverage(task_id)
    pure = await pure_credits(farm_id, round_spec.programme, list(animals.values()), round_spec.day)
    wrong: list[str] = []
    for history in histories:
        animal_id = animals[history.label]
        expected = None if history.credited is None else dose_ids[history.label][history.credited]
        got_sql = sql.get((animal_id, round_spec.programme))
        if (got_sql, pure[animal_id]) != (expected, expected):
            wrong.append(
                f"{history.label}: expected {expected}, sql {got_sql}, pure {pure[animal_id]}"
            )
    assert not wrong, "\n".join(wrong)


# ---------------------------------------------------------------------------
# A manual round started after its due date
# ---------------------------------------------------------------------------
async def lapsed_buck(client: httpx.AsyncClient, headers: Headers, farm_id: int, tag: str) -> int:
    """An adult breeding buck whose FMD course of March 2024 has lapsed."""
    buck = json_int(
        (await make_animal(client, headers, tag, sex="M", estimated_dob=ADULT_DOB))["id"]
    )
    await seed_dose(farm_id, buck, "FMD", D(2024, 3, 1))
    await seed_dose(farm_id, buck, "FMD", D(2024, 3, 29))
    return buck


async def unstarted_fmd_round(farm_id: int, due: date) -> int:
    """A PENDING whole-herd FMD round due on ``due`` that nobody has started
    yet: no cohort is declared until POST /api/health/rounds/{id}/start."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=FMD_TITLE.format(year=due.year),
            title_key=FMD_KEY,
            title_args=round_args(due),
            due_date=due,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        return task.id


def vet_date(day: date, gap: int) -> dict[str, str]:
    """The farm vet's booster date ``gap`` days after a dose of ``day``
    (from 21 days the record route asks no confirmation for FMD, hfu-16)."""
    return {
        "next_due_date": (day + timedelta(days=gap)).isoformat(),
        "next_due_authority": "Farm vet: course restarted",
    }


async def test_a_round_started_after_its_due_date_counts_the_doses_recorded_after_it_starts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manual FMD round due on 1 March 2026 is started on 4 March (the
    start route refuses only a round not yet due). The farm vet restarts
    lapsed courses with a booster date 21 or 28 days on. A dose given since
    the round's due date and recorded after the start is the dose the round
    asked for (credit_open_rounds judges it as of the later of its day and
    the due date: its own day), whatever date the vet wrote on it; so is a
    dose given on the start day and recorded before the start (the round's
    own dose at the snapshot). An undated dose from the 28 days before is
    credited by the reach rule, and a buck with no recent dose is asked."""
    due, start = D(2026, 3, 1), D(2026, 3, 4)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    start_day = await lapsed_buck(client, headers, farm_id, "LATE-START-DAY")
    due_day = await lapsed_buck(client, headers, farm_id, "LATE-DUE-DAY")
    between = await lapsed_buck(client, headers, farm_id, "LATE-BETWEEN-28")
    undated = await lapsed_buck(client, headers, farm_id, "LATE-UNDATED")
    unvaccinated = await lapsed_buck(client, headers, farm_id, "LATE-NONE")
    task_id = await unstarted_fmd_round(farm_id, due)
    pin_business_day(monkeypatch, start)
    doses = {
        start_day: await vaccine(
            client, headers, start_day, start, target="FMD", template="FMD", **vet_date(start, 21)
        ),
        undated: await vaccine(
            client, headers, undated, D(2026, 2, 20), target="FMD", template="FMD"
        ),
    }
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    listed = set(await round_target_ids(task_id))
    assert {start_day, due_day, between, undated, unvaccinated} <= listed
    doses[due_day] = await vaccine(
        client, headers, due_day, due, target="FMD", template="FMD", **vet_date(due, 21)
    )
    doses[between] = await vaccine(
        client,
        headers,
        between,
        D(2026, 3, 2),
        target="FMD",
        template="FMD",
        **vet_date(D(2026, 3, 2), 28),
    )
    covered = await coverage(task_id)
    wrong = {
        buck: covered.get((buck, "FMD"))
        for buck, dose_id in doses.items()
        if covered.get((buck, "FMD")) != dose_id
    }
    assert not wrong, f"the late-started round still asks goats dosed since its due date: {wrong}"
    assert (unvaccinated, "FMD") not in covered
    assert await rounds_asking(farm_id, unvaccinated, "FMD") == [(FMD_KEY, due)]
    for buck in doses:
        assert await rounds_asking(farm_id, buck, "FMD") == []


# ---------------------------------------------------------------------------
# An animal added to an open round, credited as of the day it joins
# ---------------------------------------------------------------------------
async def test_an_added_animal_is_credited_with_the_dose_given_the_day_it_joins(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit addition is credited like a snapshot member, as of the
    day it joins (health-02). The 1 March 2026 FMD round lists one buck. On
    5 March two more bucks are registered and added. One had his lapsed
    course restarted by the vet that morning, with a 21-day booster date:
    that is the round's own dose on the day he joins (round-2 repair), so
    he is covered. The other had no recent dose: he is asked, and once the
    vet doses him that day (a 28-day booster date) the round covers him
    too and asks nobody but the first buck."""
    round_day, join_day = D(2026, 3, 1), D(2026, 3, 5)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    member = await lapsed_buck(client, headers, farm_id, "ADD-MEMBER")
    task_id = await declared_round(
        farm_id, title=FMD_TITLE, title_key=FMD_KEY, on=round_day, title_args=round_args(round_day)
    )
    pin_business_day(monkeypatch, join_day)
    dosed = await lapsed_buck(client, headers, farm_id, "ADD-DOSED")
    later = await lapsed_buck(client, headers, farm_id, "ADD-LATER")
    morning = await vaccine(
        client, headers, dosed, join_day, target="FMD", template="FMD", **vet_date(join_day, 21)
    )
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [dosed, later], "reason": "Bought on 5 March"},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    covered = await coverage(task_id)
    assert covered.get((dosed, "FMD")) == morning
    assert (later, "FMD") not in covered
    afternoon = await vaccine(
        client, headers, later, join_day, target="FMD", template="FMD", **vet_date(join_day, 28)
    )
    covered = await coverage(task_id)
    assert covered.get((later, "FMD")) == afternoon
    assert await rounds_asking(farm_id, dosed, "FMD") == []
    assert await rounds_asking(farm_id, later, "FMD") == []
    assert await rounds_asking(farm_id, member, "FMD") == [(FMD_KEY, round_day)]


# ---------------------------------------------------------------------------
# Voiding the round's own dose asks for it again
# ---------------------------------------------------------------------------
async def test_voiding_the_rounds_own_dose_asks_for_the_dose_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round's own dose counts whatever its date only while it is a live
    record (hfu-09: a voided record is no dose). On two farms a 1 March 2026
    FMD round lists two lapsed bucks; the first has a restart dose of
    24 February with the vet's 17 March date, which the snapshot does not
    credit (a dated repeat within 28 days of the round). On 3 March the
    crew doses him (the round's own dose: covered). On the second farm the
    other buck is dosed too, which closes that round. On 4 March the first
    buck's 3 March record is voided on each farm, entered on the wrong goat:

    * the open round asks him again: his remaining 24 February dose is
      judged as at the snapshot;
    * the closed round stays closed, and the void issues a catch-up that
      lists him for FMD."""
    round_day = D(2026, 3, 1)
    farms: dict[str, tuple[Headers, int, int, int, int]] = {}
    for label in ("open", "closed"):
        headers = await owner_with_farm(client, f"{label}@farm.in", f"{label.title()} Farm")
        farm_id = int(headers["X-Farm-Id"])
        first = await lapsed_buck(client, headers, farm_id, f"OWN-{label.upper()}-1")
        second = await lapsed_buck(client, headers, farm_id, f"OWN-{label.upper()}-2")
        await seed_dose(farm_id, first, "FMD", D(2026, 2, 24), next_due=D(2026, 3, 17))
        task_id = await declared_round(
            farm_id,
            title=FMD_TITLE,
            title_key=FMD_KEY,
            on=round_day,
            title_args=round_args(round_day),
        )
        assert {first, second} <= set(await round_target_ids(task_id))
        assert (first, "FMD") not in await coverage(task_id)
        farms[label] = (headers, farm_id, task_id, first, second)
    pin_business_day(monkeypatch, D(2026, 3, 3))
    own: dict[str, int] = {}
    for label, (headers, _farm_id, task_id, first, second) in farms.items():
        own[label] = await vaccine(
            client, headers, first, D(2026, 3, 3), target="FMD", template="FMD"
        )
        assert (await coverage(task_id)).get((first, "FMD")) == own[label]
        if label == "closed":
            await vaccine(client, headers, second, D(2026, 3, 3), target="FMD", template="FMD")
            if (await task_row(task_id)).status == "PENDING":
                await close_round(task_id)
            assert (await task_row(task_id)).status == "DONE"
    pin_business_day(monkeypatch, D(2026, 3, 4))
    headers, farm_id, task_id, first, _second = farms["open"]
    await voided_ok(client, headers, own["open"], reason="Entered on the wrong goat")
    assert (first, "FMD") not in await coverage(task_id)
    assert await rounds_asking(farm_id, first, "FMD") == [(FMD_KEY, round_day)]
    headers, farm_id, task_id, first, _second = farms["closed"]
    await voided_ok(client, headers, own["closed"], reason="Entered on the wrong goat")
    assert (await task_row(task_id)).status == "DONE"
    assert await rounds_asking(farm_id, first, "FMD") == [
        ("health_record_void_catch_up_round", D(2026, 3, 4))
    ]


# ---------------------------------------------------------------------------
# The sweep on the round's day: the morning's dose, credited once
# ---------------------------------------------------------------------------
async def test_the_sweep_on_the_rounds_day_credits_that_mornings_dose_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cadence declares the March FMD round at its first sweep on 1 March
    2026, snapshotting the herd that moment. A buck the vet dosed that
    morning, before the sweep, with a 21-day booster date, is the round's
    own dose (round-2 repair: the same as if it were recorded after the
    sweep), and a buck with no recent dose is asked. The sweep runs every
    few minutes: a second pass declares no second round and leaves the
    credit as it was."""
    headers, farm_id = await swept_farm(client)
    morning = await lapsed_buck(client, headers, farm_id, "SWEEP-MORNING")
    unvaccinated = await lapsed_buck(client, headers, farm_id, "SWEEP-NONE")
    march = D(2026, 3, 1)
    pin_business_day(monkeypatch, march)
    dose_id = await vaccine(
        client, headers, morning, march, target="FMD", template="FMD", **vet_date(march, 21)
    )
    for _ in range(2):
        await sweep(monkeypatch, farm_id, march)
        fmd_rounds = [
            task
            for task in await herd_rounds(farm_id, FMD_KEY)
            if isinstance(task.title_args, dict) and task.title_args.get("month") == "March"
        ]
        assert len(fmd_rounds) == 1, fmd_rounds
        (fmd_round,) = fmd_rounds
        assert {morning, unvaccinated} <= set(await round_target_ids(fmd_round.id))
        assert (await coverage(fmd_round.id)) == {(morning, "FMD"): dose_id}
    assert await rounds_asking(farm_id, morning, "FMD") == []
    assert await rounds_asking(farm_id, unvaccinated, "FMD") == [(FMD_KEY, march)]
