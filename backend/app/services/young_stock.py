"""Farm-born kids' primary vaccination course as monthly cohort rounds (health-03).

The seeded VaccineTemplates carry each programme's first-dose age and its
booster interval. Before health-03 they fed only the read-only per-animal
schedule page, so a kid got whatever whole-herd round happened to fall next:
FMD at two months with no booster, its first ET dose at about ten months, PPR
whenever the farm's anniversary came round, and a purchased animal's single
quarantine FMD/ET dose was never boosted.

The cadence sweep now turns the course into herd-level VACCINE rounds, once
per calendar month (the current month only, never backfilled):

* a **first-dose round** per first-dose age (health-07, register Q6: ET at 2
  months; FMD, PPR and Goat Pox together at 4 months). Its cohort is every
  round-eligible animal whose effective birth date plus that age falls no
  later than the 1st plus ``COHORT_LEAD_DAYS`` and no more than
  ``COHORT_CATCH_UP_DAYS`` before the 1st, and that still lacks a valid dose
  of at least one of the age's programmes. Doses it already has are credited
  at the snapshot.
* a **booster round** per programme with a booster interval (FMD and ET, 4
  weeks; Goat Pox, a live vaccine, has none since health-07, register Q3).
  Its cohort is every round-eligible animal, of any age and from any
  source, whose course of the programme is *unboosted* (register Q2, hfu-08:
  its valid doses, once doses less than ``BOOSTER_COUNT_MIN_DAYS`` (14) apart
  merge into the earliest, are one dose: no valid dose 14 or more days after
  the first) and whose booster date falls in the same window, purchased
  stock after its lone quarantine dose included. The booster date is the
  date the schedule page shows as next due: a vet-set next-due date on the
  course's doses (its newest) when one carries it, otherwise the first dose
  plus ``_booster_interval`` (28 days). A computed booster is therefore
  first asked 21 days after the dose (28 less the 7-day lead); a booster on
  a vet's or farm-protocol date is never asked before day 14 (the round's day
  must be at least 14 days after the first dose). A doe in her vaccine quiet
  period (``NEAR_TERM_VACCINE_QUIET_DAYS`` before her expected kidding date
  to ``POSTPARTUM_VACCINE_DELAY_DAYS`` after kidding) during the round's
  first week is left out (register Q2, Q4): a later month's round, inside
  the catch-up window, asks her. Before hfu-03 a vet-dated lone dose entered
  no booster round, and before hfu-08 any second valid dose, however soon
  after the first, ended the booster.

A dose is *valid* for the course when it was given no earlier than
``VALID_DOSE_EARLY_DAYS`` (14) before the programme's first-dose age, or
``VALID_DOSE_EARLY_DAYS_LIVE`` (7) for a live vaccine (PPR, Goat Pox): a dose
at two months is no primary FMD dose, and a camp's PPR dose at 3.5 months is
repeated at the 4-month round (services/vaccine_course, register
H07-VALUES). An animal with no recorded birth date has no age to check, so
any dose counts. Below that window the course counts a dose exactly when the
animal's schedule page counts it (hfu-08 verification round 1, register
H07-VALUES (2) and the kidding test of register Q6): an early course's
primary for an inactivated programme with a booster (FMD, ET) when it
carries a dated booster 14 to 42 days after it, and for ET only when the
dam, as the schedule reads her (health.et_dam_protection: an 'ET + TT' vial
under Tetanus, an 'ET + HS' under HS and a pre-kidding dose are ET; an
unlinked record whose text names no programme is not), did not protect the
kid; and the later doses of a course so begun. with_early_courses loads
those records from the schedule's own counting
(health.counted_schedule_doses) for every animal with an
early-course-shaped record, of any linkage, so a kid's own 'ET + TT' vial
under Tetanus is its ET dose; a programme with an early course refuses to
build its course predicates without them (_valid_dose). A pre-kidding
ET + TT dose is an ET dose (register Q4).

Readers that still read records by linkage only, and which way they err
(all pre-existing; storing each record's programmes at write time would
close them, and has no owner yet):

1. the course for an animal with no early-course-shaped record: a dose in
   the valid window typed under another template or none (read by its
   text on the schedule page) is missed, so the first-dose round asks for
   the dose again, and the booster is anchored on the next linked dose;
2. the herd credit's latest-dose and vet-date probes
   (health_rounds._dose_of_template): a later such dose is missed, so the
   credit can rest on an older linked dose and its date;
3. health.dose_gives_et (the ET repeat guard, health-fu-03): it misses a
   TT- or HS-linked 'ET + TT' dose.

The course is the CORE programmes with a first-dose age (health-07,
register H07-TIERS), in the order of ``YOUNG_STOCK_COURSE_PROGRAMMES``:
load_course reads the templates' tiers, so a CONDITIONAL programme (HS,
CCPP) never joins the kids' course or age-gates a herd round through it.
The ages are the register's values (docs/clinical-signoff.md). The cadence
issues no CCPP round since cadence-jan27 (register CAL-CCPP).

This module owns the course definition and its set-based SQL; the cadence
sweep (services/cadence.py) decides when rounds are issued and
services/health_rounds.py snapshots them and decides, programme by
programme, which open round asks an animal for a dose.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import (
    Date,
    Integer,
    and_,
    any_,
    cast,
    exists,
    false,
    func,
    insert,
    literal,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    SCHEDULE_EVENT_TYPES,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    HealthEvent,
    HealthEventType,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    KiddingRecord,
    ProgrammeTier,
    Sex,
    Task,
    TaskCategory,
    VaccineTemplate,
    live_health_event,
)
from ..utils import add_months
from .health import (
    ET_TEMPLATE,
    YOUNG_STOCK_BOOSTER_ROUND_KEY,
    YOUNG_STOCK_FIRST_DOSE_ROUND_KEY,
    _booster_interval,
    counted_schedule_doses,
    dose_template_names,
    et_dam_protection,
    load_dose_evidence,
    server_owned_components,
)
from .vaccine_course import (
    BOOSTER_COUNT_MIN_DAYS,
    BOOSTER_DATE_MAX_DAYS,
    LIVE_VACCINE_PROGRAMMES,
    valid_dose_tolerance_days,
)
from .vaccine_course import VALID_DOSE_EARLY_DAYS as VALID_DOSE_EARLY_DAYS
from .vaccine_course import VALID_DOSE_EARLY_DAYS_LIVE as VALID_DOSE_EARLY_DAYS_LIVE

# The kid course's programmes, in display order (the order of a round's
# components). Only those of them whose template is CORE and has a
# first-dose age are in the course (load_course, health-07): every reader
# goes through load_course().
YOUNG_STOCK_COURSE_PROGRAMMES: tuple[str, ...] = (
    "FMD",
    "PPR",
    "Goat Pox",
    "Enterotoxaemia (ET)",
)
# A round declared on the 1st takes animals that reach their due date within
# the following week: the next month's round would be three weeks late.
COHORT_LEAD_DAYS = 7
# How far back a missed due date is still caught up. Older animals without a
# valid dose fall to the next whole-herd round, which they are old enough for.
# Register Q6 (hfu-08): 240 days, about eight months. The ET, PPR and Goat Pox
# herd rounds are yearly: with 120 days a finisher male who missed ET at 2
# months was chased only to 6 months and then waited up to 11 months for the
# May round; with 240 ET is chased to 10 months, past the 8-9-month sale, and
# the 4-month vaccines to 12 months.
COHORT_CATCH_UP_DAYS = 240
# A booster round leaves out a doe in her vaccine quiet period: from this many
# days before her expected kidding date to POSTPARTUM_VACCINE_DELAY_DAYS after
# kidding (register Q2 and Q4: no vaccine from EKD-14 to kidding + 14; the
# Telangana AHD officer's "2-3 weeks before and after delivery", at its lower
# end), counted over the round's first COHORT_LEAD_DAYS, the days it is
# worked for. herd-round-deferrals-and-spacing puts the same window on every
# other vaccine list.
NEAR_TERM_VACCINE_QUIET_DAYS = 14
POSTPARTUM_VACCINE_DELAY_DAYS = 14
# hfu-16: the shortest vet next-due gap the record route takes without
# next_due_short_acknowledged, for a programme without a booster interval,
# and the least it ever is.
NEXT_DUE_SHORT_GAP_FLOOR_DAYS = 14


def has_booster_round(
    name: str, first_dose_age_months: float | None, booster_weeks: float | None
) -> bool:
    """A young-stock booster round asks for this programme's booster: a
    course programme with a first-dose age and a booster interval, as
    load_course and course_steps read the templates (FMD and ET as seeded;
    Goat Pox, a live vaccine, has no booster since health-07, and HS has a
    booster interval but is no course programme)."""
    return (
        name in YOUNG_STOCK_COURSE_PROGRAMMES
        and first_dose_age_months is not None
        and bool(booster_weeks)
        and _booster_interval(float(booster_weeks or 0)).days > 0
    )


def next_due_short_gap_days(booster_weeks: float | None) -> int:
    """Days after a dose before which a vet-set next-due date needs the
    vet's confirmation (hfu-16).

    A lone dose's next-due date is its booster date in the booster rounds,
    whose cohort takes booster dates up to ``COHORT_LEAD_DAYS`` after the
    1st. On the computed path a booster is therefore first asked
    ``_booster_interval`` less that lead after the dose (21 days as seeded:
    28 less 7, register Q6); a vet's date closer than that asks for the booster sooner
    than any computed one, and a date typed days after the dose (30 Nov for
    30 Dec) would have the dose repeated days later and the course counted
    complete. A programme without a booster interval (PPR, deworming, the
    pre-kidding ET + TT course 15 days apart) takes
    ``NEXT_DUE_SHORT_GAP_FLOOR_DAYS``, which is also the least the
    threshold ever is.
    """
    if not booster_weeks:
        return NEXT_DUE_SHORT_GAP_FLOOR_DAYS
    return max(
        _booster_interval(float(booster_weeks)).days - COHORT_LEAD_DAYS,
        NEXT_DUE_SHORT_GAP_FLOOR_DAYS,
    )


# title_args name the month in English (the cadence contract), whatever the
# server locale: calendar.month_name would follow LC_TIME.
MONTH_NAMES: tuple[str, ...] = (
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
_MONTH_NUMBERS = {name: number for number, name in enumerate(MONTH_NAMES, start=1)}


@dataclass(frozen=True)
class CourseProgramme:
    """One seeded programme of the kid course.

    ``dose_template_ids``: the templates whose linked records are doses of
    it (hfu-08: ET's include the pre-kidding ET + TT, register Q4); its own
    template's alone when empty.

    ``schedule_counted_dose_ids`` (hfu-08 verification round 1): for a
    programme with an early course (has_early_course), the records the
    farm's schedule pages count for it, for every animal of the farm with
    an early-course-shaped record (with_early_courses). A dose below the
    valid window counts for the course only when it is one of them. None
    until with_early_courses loaded them: such a programme's course
    predicates then refuse to build (_valid_dose).
    """

    name: str
    template_id: int
    first_dose_age_months: int
    booster_days: int | None
    dose_template_ids: tuple[int, ...] = ()
    schedule_counted_dose_ids: frozenset[int] | None = None

    @property
    def dose_ids(self) -> tuple[int, ...]:
        return self.dose_template_ids or (self.template_id,)

    @property
    def has_early_course(self) -> bool:
        """An inactivated programme with a booster (FMD, ET): a dose below
        its valid window can count as an early course's
        (services/vaccine_course.early_course_dose_counts)."""
        return self.name not in LIVE_VACCINE_PROGRAMMES and bool(self.booster_days)


CourseStepKind = Literal["first_dose", "booster"]


@dataclass(frozen=True)
class CourseStep:
    """One kind of young-stock round: the first doses due at one age, or one booster."""

    kind: CourseStepKind
    programmes: tuple[CourseProgramme, ...]

    @property
    def title_key(self) -> str:
        if self.kind == "first_dose":
            return YOUNG_STOCK_FIRST_DOSE_ROUND_KEY
        return YOUNG_STOCK_BOOSTER_ROUND_KEY

    @property
    def components(self) -> tuple[str, ...]:
        return tuple(programme.name for programme in self.programmes)

    @property
    def age_months(self) -> int:
        return self.programmes[0].first_dose_age_months


@dataclass(frozen=True)
class YoungStockRound:
    """A young-stock round's step and the month its cohort window is anchored on."""

    step: CourseStep
    anchor: date


async def load_course(db: AsyncSession) -> tuple[CourseProgramme, ...]:
    """The course programmes, in course order, from the seeded templates.

    A programme whose template is missing, is not CORE (health-07: a
    CONDITIONAL, TRIGGERED or ADVISORY programme is never given by age), or
    has no first-dose age is not part of the course (it has nothing to
    schedule from a birth date).
    """
    rows = (
        await db.execute(
            select(
                VaccineTemplate.name,
                VaccineTemplate.id,
                VaccineTemplate.first_dose_age_months,
                VaccineTemplate.booster_weeks,
            ).where(
                VaccineTemplate.name.in_(YOUNG_STOCK_COURSE_PROGRAMMES),
                VaccineTemplate.programme_tier == ProgrammeTier.CORE.value,
                VaccineTemplate.event_type == HealthEventType.VACCINE.value,
            )
        )
    ).all()
    by_name = {row.name: row for row in rows}
    # hfu-08: the templates whose records are doses of a course programme
    # (the pre-kidding ET + TT counts as ET, health.dose_template_names).
    ids_by_name = {
        str(name): int(template_id)
        for name, template_id in (
            await db.execute(
                select(VaccineTemplate.name, VaccineTemplate.id).where(
                    VaccineTemplate.name.in_(
                        sorted(
                            {
                                part
                                for name in YOUNG_STOCK_COURSE_PROGRAMMES
                                for part in dose_template_names(name)
                            }
                        )
                    )
                )
            )
        ).all()
    }
    course: list[CourseProgramme] = []
    for name in YOUNG_STOCK_COURSE_PROGRAMMES:
        row = by_name.get(name)
        if row is None or row.first_dose_age_months is None:
            continue
        booster_days = (
            _booster_interval(float(row.booster_weeks)).days if row.booster_weeks else None
        )
        course.append(
            CourseProgramme(
                name=name,
                template_id=int(row.id),
                # add_months truncates fractional months; so does the schedule.
                first_dose_age_months=int(row.first_dose_age_months),
                booster_days=booster_days or None,
                dose_template_ids=tuple(
                    sorted(
                        ids_by_name[part]
                        for part in dose_template_names(name)
                        if part in ids_by_name
                    )
                ),
            )
        )
    return tuple(course)


async def with_early_courses(
    db: AsyncSession,
    farm_id: int,
    course: Sequence[CourseProgramme],
    *,
    names: Collection[str] | None = None,
) -> tuple[CourseProgramme, ...]:
    """``course`` with the farm's early courses loaded (hfu-08 verification
    round 1): every programme with an early course (has_early_course; only
    those ``names`` lists, when given) carries schedule_counted_dose_ids.

    Register Q6 and H07-VALUES (2): below its valid window a dose counts as
    an early course's primary only with a dated booster 14 to 42 days after
    it, and for ET only when the dam did not protect the kid; the schedule
    page reads that with health.counted_schedule_doses over the animal's
    load_dose_evidence and, for ET, health.et_dam_protection (an 'ET + TT'
    vial under Tetanus, an 'ET + HS' under HS and a pre-kidding dose are ET;
    an unlinked record whose text names no programme is not). SQL cannot
    mirror that reading exactly, and the first-dose and booster cohorts
    need opposite errors, so the course reads the schedule's own result
    instead: for every ACTIVE animal of the farm with a known or estimated
    birth date and a live record, of any linkage, dated below the oldest
    early-course programme's valid window and carrying a next-due date
    ``BOOSTER_COUNT_MIN_DAYS`` to ``BOOSTER_DATE_MAX_DAYS`` days after it
    (the only shape that can begin an early course: counted_course_doses),
    the ids of every record its schedule row counts for each programme. An
    animal without such a record counts no dose below the window, on its
    schedule page as in the course. Exact within the schedule's own bound
    (LEGACY_SCHEDULE_SCAN_LIMIT records per animal).
    """
    early = [
        programme
        for programme in course
        if programme.has_early_course and (names is None or programme.name in names)
    ]
    if not early:
        return tuple(course)
    shaped = aliased(HealthEvent, name="early_course_dose")
    oldest = max(programme.first_dose_age_months for programme in early)
    candidates = list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    _dob().is_not(None),
                    exists()
                    .where(
                        shaped.animal_id == Animal.id,
                        shaped.farm_id == Animal.farm_id,
                        shaped.type.in_(SCHEDULE_EVENT_TYPES),
                        live_health_event(shaped),
                        shaped.next_due_date >= _days_after(shaped.date, BOOSTER_COUNT_MIN_DAYS),
                        shaped.next_due_date <= _days_after(shaped.date, BOOSTER_DATE_MAX_DAYS),
                        shaped.date < _months_after(oldest, -VALID_DOSE_EARLY_DAYS),
                    )
                    .correlate_except(shaped),
                )
                .order_by(Animal.id)
            )
        ).scalars()
    )
    counted: dict[str, set[int]] = {programme.name: set() for programme in early}
    if candidates:
        templates = list(
            (
                await db.execute(
                    select(VaccineTemplate).where(
                        VaccineTemplate.id.in_(sorted({p.template_id for p in early}))
                    )
                )
            ).scalars()
        )
        evidence = await load_dose_evidence(
            db, farm_id, [animal.id for animal in candidates], templates, upto=date.max
        )
        dams = (
            await et_dam_protection(
                db, farm_id, [animal for animal in candidates if animal.dam_id is not None]
            )
            if any(template.name == ET_TEMPLATE for template in templates)
            else {}
        )
        for animal in candidates:
            for template in templates:
                _ordered, doses = counted_schedule_doses(
                    template,
                    evidence.get(animal.id, {}).get(template.id),
                    animal.effective_dob,
                    dam_et_protected=dams.get(animal.id) if template.name == ET_TEMPLATE else None,
                )
                counted[template.name].update(dose.event_id for dose in doses)
    return tuple(
        replace(programme, schedule_counted_dose_ids=frozenset(counted[programme.name]))
        if programme.name in counted
        else programme
        for programme in course
    )


def course_steps(course: Sequence[CourseProgramme]) -> list[CourseStep]:
    """First-dose steps by ascending age, then one booster step per programme."""
    ages = sorted({programme.first_dose_age_months for programme in course})
    steps = [
        CourseStep(
            "first_dose",
            tuple(programme for programme in course if programme.first_dose_age_months == age),
        )
        for age in ages
    ]
    steps.extend(
        CourseStep("booster", (programme,)) for programme in course if programme.booster_days
    )
    return steps


def cohort_window(anchor: date) -> tuple[date, date]:
    """Due dates a round declared for ``anchor``'s month takes (inclusive)."""
    return (
        anchor - timedelta(days=COHORT_CATCH_UP_DAYS),
        anchor + timedelta(days=COHORT_LEAD_DAYS),
    )


def month_anchor(day: date) -> date:
    return day.replace(day=1)


def young_stock_round_identity(step: CourseStep, anchor: date) -> list[ColumnElement[bool]]:
    """The server-owned identity of ``step``'s round for ``anchor``'s month.

    A herd-level VACCINE row with the step's title_key, the month and year in
    title_args (compared as text) and exactly the step's component list
    (JSONB equality), due inside the month. Callers add the farm filter. Any
    status counts: a skipped round still stands for its month.
    """
    month_end = anchor.replace(day=calendar.monthrange(anchor.year, anchor.month)[1])
    return [
        Task.category == TaskCategory.VACCINE.value,
        Task.animal_id.is_(None),
        Task.purchase_batch_id.is_(None),
        Task.due_date >= anchor,
        Task.due_date <= month_end,
        Task.title_key == step.title_key,
        Task.title_args["year"].as_string() == str(anchor.year),
        Task.title_args["month"].as_string() == MONTH_NAMES[anchor.month - 1],
        Task.title_args["components"] == list(step.components),
    ]


def young_stock_round_of(
    course: Sequence[CourseProgramme], title_key: str | None, title_args: object
) -> YoungStockRound | None:
    """The step and anchor a young-stock round's server-owned args declare.

    ``None`` when the args do not name a current course step exactly (a
    malformed row, or a programme the vet has since changed): such a round
    cannot be snapshotted or credited by the course rules.
    """
    components = server_owned_components(title_args)
    if not components or not isinstance(title_args, dict):
        return None
    month = _MONTH_NUMBERS.get(str(title_args.get("month")))
    year = title_args.get("year")
    if month is None or not isinstance(year, int) or isinstance(year, bool):
        return None
    if not 1 <= year <= 9999:
        return None
    by_name = {programme.name: programme for programme in course}
    programmes = tuple(by_name[name] for name in components if name in by_name)
    if len(programmes) != len(components) or len(set(components)) != len(components):
        return None
    if title_key == YOUNG_STOCK_FIRST_DOSE_ROUND_KEY:
        if len({programme.first_dose_age_months for programme in programmes}) != 1:
            return None
        step = CourseStep("first_dose", programmes)
    elif title_key == YOUNG_STOCK_BOOSTER_ROUND_KEY:
        if len(programmes) != 1 or programmes[0].booster_days is None:
            return None
        step = CourseStep("booster", programmes)
    else:
        return None
    return YoungStockRound(step=step, anchor=date(year, month, 1))


# ---------------------------------------------------------------------------
# Set-based cohort SQL (correlated to ``Animal``)
# ---------------------------------------------------------------------------
def _dob() -> ColumnElement[date]:
    return func.coalesce(Animal.date_of_birth, Animal.estimated_dob)


def _months_after(months: int, days: int = 0) -> ColumnElement[date]:
    """The effective birth date plus whole months (month-end clamped, like
    add_months) and then ``days``."""
    return cast(_dob() + func.make_interval(0, months, 0, days), Date)


def below_first_dose_age(age_months: int, snapshot_day: date) -> ColumnElement[bool]:
    """A known or estimated birth date less than ``age_months`` before ``snapshot_day``."""
    return and_(_dob().is_not(None), _months_after(age_months) > snapshot_day)


def _days_after(
    day: ColumnElement[date] | InstrumentedAttribute[date], days: int
) -> ColumnElement[date]:
    """``day`` plus ``days`` (negative: before), as a date."""
    return cast(day + func.make_interval(0, 0, 0, days), Date)


def _counts_as_dose(
    event: type[HealthEvent], programme: CourseProgramme, counted_as_dose: Sequence[int]
) -> ColumnElement[bool]:
    """``event`` is a live record of a dose of ``programme``: linked to one
    of its dose templates (hfu-08: ET's include the pre-kidding ET + TT), one
    of ``counted_as_dose`` (course_credited_dose_ids only), or one the
    schedule page counts for it (schedule_counted_dose_ids, an early-course
    animal's records of any linkage: a kid's 'ET + TT' vial recorded under
    Tetanus is its ET dose)."""
    reads: list[ColumnElement[bool]] = [event.schedule_template_id.in_(programme.dose_ids)]
    if counted_as_dose:
        reads.append(event.id.in_(sorted(set(counted_as_dose))))
    if programme.schedule_counted_dose_ids:
        reads.append(_id_in(event.id, programme.schedule_counted_dose_ids))
    return and_(or_(*reads), live_health_event(event))


def _id_in(column: InstrumentedAttribute[int], ids: frozenset[int]) -> ColumnElement[bool]:
    """``column`` is one of ``ids``, bound as one integer array (= ANY): the
    course predicates repeat this test in nested subqueries, and an
    early-course farm can count many records."""
    return column == any_(literal(sorted(ids), ARRAY(Integer)))


def _valid_dose(
    event: type[HealthEvent],
    programme: CourseProgramme,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
) -> ColumnElement[bool]:
    """``event`` is the animal's own recorded dose of ``programme`` that counts.

    A voided record (hfu-09) is no dose: every course reader goes through this
    predicate (lacks_valid_dose, _booster_due, precredit_course_coverage, the
    go-live gap report), inside exists() subqueries and INSERT ... SELECT
    statements, so it applies the live filter to ``event`` itself.

    The course reads records linked to the programme's dose templates (its
    own; hfu-08: for ET also the pre-kidding ET + TT, register Q4),
    ``counted_as_dose`` (course_credited_dose_ids only: records it reads as
    doses of the programme whatever their linkage, hfu-09: a void judges a
    live same-day twin typed another way by the course's own rule), and the
    records the schedule page counts for an early-course animal
    (schedule_counted_dose_ids).

    The age window is services/vaccine_course's: from the first-dose age
    less ``VALID_DOSE_EARLY_DAYS`` (14), or ``VALID_DOSE_EARLY_DAYS_LIVE``
    (7) for a live vaccine (health-07); an animal with no birth date has no
    age to check. Below the window a dose counts exactly when the animal's
    schedule page counts it (hfu-08 verification round 1, register Q6 and
    H07-VALUES (2)): for an inactivated programme with a booster (FMD, ET),
    an early course's primary (a dated booster 14 to 42 days later; for ET
    only when the dam, as the schedule reads her, did not protect the kid)
    and that course's later doses, which with_early_courses loads from
    health.counted_schedule_doses. Raises ValueError for such a programme
    whose early courses were not loaded: a reader that forgot them would
    otherwise count no early course, silently.
    """
    if programme.has_early_course and programme.schedule_counted_dose_ids is None:
        raise ValueError(
            f"{programme.name}: load the farm's early courses (with_early_courses) first"
        )
    tolerance = valid_dose_tolerance_days(programme.name)
    counts: list[ColumnElement[bool]] = [
        _dob().is_(None),
        event.date >= _months_after(programme.first_dose_age_months, -tolerance),
    ]
    if programme.schedule_counted_dose_ids:
        counts.append(_id_in(event.id, programme.schedule_counted_dose_ids))
    return and_(
        event.animal_id == Animal.id,
        event.farm_id == Animal.farm_id,
        _counts_as_dose(event, programme, counted_as_dose),
        event.type == HealthEventType.VACCINE.value,
        live_health_event(event),
        event.date <= snapshot_day,
        or_(*counts),
    )


def lacks_valid_dose(programme: CourseProgramme, snapshot_day: date) -> ColumnElement[bool]:
    dose = aliased(HealthEvent)
    # Correlate explicitly: nested inside another EXISTS, auto-correlation
    # reaches only the immediately enclosing SELECT and would re-select the
    # animal table, comparing against every animal of the farm.
    return ~exists().where(_valid_dose(dose, programme, snapshot_day)).correlate_except(dose)


def _first_dose_due(age_months: int, anchor: date) -> ColumnElement[bool]:
    window_start, window_end = cohort_window(anchor)
    milestone = _months_after(age_months)
    return and_(_dob().is_not(None), milestone >= window_start, milestone <= window_end)


def course_first_dose(
    event: type[HealthEvent],
    programme: CourseProgramme,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
) -> ColumnElement[bool]:
    """``event`` is the animal's first valid dose of ``programme`` on or
    before ``snapshot_day`` (correlated to ``Animal``): the course's primary,
    which an unboosted course's booster date counts from."""
    earlier = aliased(HealthEvent, name="earlier_valid_dose")
    return and_(
        _valid_dose(event, programme, snapshot_day, counted_as_dose=counted_as_dose),
        ~exists()
        .where(
            _valid_dose(earlier, programme, snapshot_day, counted_as_dose=counted_as_dose),
            tuple_(earlier.date, earlier.id) < tuple_(event.date, event.id),
        )
        .correlate_except(earlier),
    )


def _course_dose_from(
    event: type[HealthEvent],
    programme: CourseProgramme,
    snapshot_day: date,
    first_day: ColumnElement[date] | InstrumentedAttribute[date],
    counted_as_dose: Sequence[int],
) -> ColumnElement[bool]:
    """``event`` is a live dose of ``programme`` on or before
    ``snapshot_day`` dated ``first_day`` or later. Once a course's first
    valid dose is given every later dose of it counts for the course (in
    the window, or after an early course's primary: _valid_dose), so the
    course helpers below read its later doses without the window test."""
    return and_(
        event.animal_id == Animal.id,
        event.farm_id == Animal.farm_id,
        _counts_as_dose(event, programme, counted_as_dose),
        event.type == HealthEventType.VACCINE.value,
        live_health_event(event),
        event.date <= snapshot_day,
        event.date >= first_day,
    )


def course_unboosted(
    first: type[HealthEvent],
    programme: CourseProgramme,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
) -> ColumnElement[bool]:
    """The course whose first valid dose is ``first`` is unboosted on
    ``snapshot_day``: no dose ``BOOSTER_COUNT_MIN_DAYS`` (14) or more after
    it (services/vaccine_course.course_boosted, register Q2 and H07-VALUES:
    doses less than 14 days apart are one dose). Before hfu-08 any second
    valid dose ended the course's booster, a dose entered twice or given
    days after the first included."""
    boosting = aliased(HealthEvent, name="boosting_dose")
    return and_(
        live_health_event(first),
        ~exists()
        .where(
            _course_dose_from(
                boosting,
                programme,
                snapshot_day,
                _days_after(first.date, BOOSTER_COUNT_MIN_DAYS),
                counted_as_dose,
            ),
            live_health_event(boosting),
        )
        .correlate_except(boosting),
    )


def course_vet_date(
    first_day: ColumnElement[date] | InstrumentedAttribute[date],
    programme: CourseProgramme,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
) -> ColumnElement[date | None]:
    """The vet-set next-due date of the newest dose of ``programme`` from
    the course's first valid dose (``first_day``) on that carries one, or
    NULL. For an unboosted course every such dose is within 14 days of the
    first, one dose, so this is the date the schedule page shows as its
    booster (hfu-16)."""
    vet = aliased(HealthEvent, name="course_vet_dose")
    return (
        select(vet.next_due_date)
        .where(
            _course_dose_from(vet, programme, snapshot_day, first_day, counted_as_dose),
            live_health_event(vet),
            vet.next_due_date.is_not(None),
        )
        .order_by(vet.date.desc(), vet.id.desc())
        .limit(1)
        .correlate_except(vet)
        .scalar_subquery()
    )


def course_booster_date(
    first_day: ColumnElement[date] | InstrumentedAttribute[date],
    programme: CourseProgramme,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
) -> ColumnElement[date]:
    """An unboosted course's booster date, as the schedule page shows it: a
    vet-set next-due date on its doses (course_vet_date, hfu-16), else its
    first dose (``first_day``) plus the booster interval."""
    return func.coalesce(
        course_vet_date(first_day, programme, snapshot_day, counted_as_dose=counted_as_dose),
        cast(first_day + func.make_interval(0, 0, 0, programme.booster_days or 0), Date),
    )


def in_vaccine_quiet_period(round_day: date) -> ColumnElement[bool]:
    """The animal is a doe in her vaccine quiet period during a round's first
    ``COHORT_LEAD_DAYS`` from ``round_day`` (correlated to ``Animal``).

    Register Q2 and Q4: no vaccine from EKD-14 to kidding + 14, that is from
    ``NEAR_TERM_VACCINE_QUIET_DAYS`` - 1 days before her expected kidding date
    through ``POSTPARTUM_VACCINE_DELAY_DAYS`` - 1 days after she kidded. A
    doe with an open pregnancy (a CONFIRMED_PREGNANT service on or before
    ``round_day`` with no kidding recorded, the pregnancies
    breeding.open_pregnancy_days reads) whose quiet period starts by the end
    of the round's first week, or one that kidded less than 14 days before
    ``round_day``.
    """
    week_end = round_day + timedelta(days=COHORT_LEAD_DAYS)
    return and_(
        Animal.sex == Sex.F.value,
        or_(
            exists().where(
                BreedingRecord.doe_id == Animal.id,
                BreedingRecord.farm_id == Animal.farm_id,
                BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
                BreedingRecord.breeding_date <= round_day,
                BreedingRecord.expected_kidding_date
                <= week_end + timedelta(days=NEAR_TERM_VACCINE_QUIET_DAYS - 1),
                ~exists().where(KiddingRecord.breeding_record_id == BreedingRecord.id),
            ),
            exists().where(
                KiddingRecord.doe_id == Animal.id,
                KiddingRecord.farm_id == Animal.farm_id,
                KiddingRecord.date <= round_day,
                KiddingRecord.date >= round_day - timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS - 1),
            ),
        ),
    )


def _booster_due(
    programme: CourseProgramme, anchor: date, snapshot_day: date
) -> ColumnElement[bool]:
    """The animal's course of ``programme`` is unboosted and its booster
    date (course_booster_date) falls in ``anchor``'s cohort window.

    The round's day (the later of ``anchor`` and ``snapshot_day``) is at
    least ``BOOSTER_COUNT_MIN_DAYS`` after the course's first dose: a booster
    on a vet's or farm-protocol date is never asked before day 14 (a computed
    one, 28 days after the dose, is first asked on day 21: the window ends 7
    days after the 1st). A doe in her vaccine quiet period over the round's
    first week (in_vaccine_quiet_period) is left out; a later round, while
    the booster date is inside its catch-up window, asks her.

    A programme without a booster interval (PPR) has no booster round, so no
    booster is ever due.
    """
    if not programme.booster_days:
        return false()
    window_start, window_end = cohort_window(anchor)
    round_day = max(anchor, snapshot_day)
    first = aliased(HealthEvent, name="course_first_dose")
    booster_on = course_booster_date(first.date, programme, snapshot_day)
    return and_(
        exists()
        .where(
            course_first_dose(first, programme, snapshot_day),
            course_unboosted(first, programme, snapshot_day),
            live_health_event(first),
            booster_on >= window_start,
            booster_on <= window_end,
            first.date <= round_day - timedelta(days=BOOSTER_COUNT_MIN_DAYS),
        )
        .correlate_except(first),
        ~in_vaccine_quiet_period(round_day),
    )


def next_month_round_takes(
    programme: CourseProgramme, kind: CourseStepKind, snapshot_day: date
) -> ColumnElement[bool]:
    """Next month's young-stock round would ask this animal for ``programme``.

    Next month is the month after ``snapshot_day``'s. ``kind`` is the dose
    in question: a first dose (the animal lacks a valid dose and its
    first-dose date falls in next month's cohort window) or a booster (its
    unboosted course's booster date, the vet-set next-due date when its
    doses carry one, falls there, on a round day at least 14 days after the
    course's first dose and outside her quiet period, see _booster_due).

    This is what makes leaving an animal out of a round for the course's
    sake safe (services/health_rounds.py, RoundCohort): a round leaves an
    animal out for a programme another open round asks for, or a
    young-stock round still to be declared will, only while next month's
    round could still take it. The round it is left to can be skipped, or
    the animal excluded from it, after this snapshot; next month's round,
    declared fresh, then asks for the dose. An animal in the last month of
    its catch-up has no such second chance, so every round that would ask
    for the dose lists it (the dose recorded in one is credited to the
    others, see credit_open_rounds). Before verification round 3 a
    whole-herd round also left out a kid only this month's kids' round could
    take, and a manager skipping that round left the kid with no PPR for a
    year.
    """
    next_anchor = add_months(month_anchor(snapshot_day), 1)
    if kind == "booster":
        return _booster_due(programme, next_anchor, snapshot_day)
    return and_(
        _first_dose_due(programme.first_dose_age_months, next_anchor),
        lacks_valid_dose(programme, snapshot_day),
    )


def step_member_clause(
    step: CourseStep,
    anchor: date,
    snapshot_day: date,
    *,
    still_needed: Callable[[CourseProgramme], ColumnElement[bool]],
) -> ColumnElement[bool]:
    """The course predicate of a young-stock round's cohort (eligibility aside).

    The animal is due the step this month and the round would ask it for at
    least one dose that ``still_needed`` leaves to this round (not already
    asked by another open round while next month's round could still take
    it, see services/health_rounds.py): a booster round its booster; a
    first-dose round any first dose it still lacks. The doses it already has
    are credited at the snapshot.
    """
    if step.kind == "booster":
        programme = step.programmes[0]
        return and_(_booster_due(programme, anchor, snapshot_day), still_needed(programme))
    return and_(
        _first_dose_due(step.age_months, anchor),
        or_(
            *(
                and_(lacks_valid_dose(programme, snapshot_day), still_needed(programme))
                for programme in step.programmes
            )
        ),
    )


async def precredit_course_coverage(
    db: AsyncSession,
    round_: HealthRound,
    step: CourseStep,
    snapshot_day: date,
    *,
    category: str,
    credited_at: datetime,
    animal_ids: Sequence[int] | None = None,
) -> None:
    """Credit what each target already has, by the course's own dose rules.

    A first-dose round credits a component with the target's latest valid
    dose of it (a department-camp PPR dose after the minimum age, say): the
    round asks only for the first doses still missing, and the booster is
    the booster round's business. A booster round credits a valid dose that
    follows an earlier valid dose, so an explicitly added animal that was
    already boosted is not asked again.

    A booster round also credits a lone valid dose whose booster date is
    more than ``COHORT_LEAD_DAYS`` after ``snapshot_day``: the round asks
    for a booster from that lead before its date, the lead its own cohort
    window takes, and never earlier. This is the course's form of
    health-02's rule for a lone dose (precredit_recent_coverage): an arrival
    released days after its quarantine FMD dose and added to an open booster
    round is not asked for its booster weeks early, a dose the schedule
    would then count as the booster, hiding the real one. The booster round
    of a later month asks for it instead (covered means not owed). A
    vet-set next-due date on the lone dose replaces the computed booster
    date, as on the schedule page and in the booster cohort (_booster_due),
    so the credit and the cohort read one booster date. A snapshot member is
    never credited this way: its booster date falls no later than the 1st
    plus the lead, and the round is snapshotted (and later credited, see
    credit_open_rounds) as of a day of its month on or after the 1st.

    Coverage points at the real event. Set based, one INSERT ... SELECT per
    component.
    """
    member_filter = [HealthEvent.animal_id.in_(list(animal_ids))] if animal_ids is not None else []
    for programme in step.programmes:
        conditions = _course_credit_conditions(programme, step.kind, snapshot_day)
        credited = (
            select(
                literal(round_.task_id),
                HealthEvent.animal_id,
                literal(programme.name),
                literal(round_.farm_id),
                HealthEvent.id,
                literal(credited_at),
            )
            .join(Animal, Animal.id == HealthEvent.animal_id)
            .join(
                HealthRoundTarget,
                and_(
                    HealthRoundTarget.task_id == round_.task_id,
                    HealthRoundTarget.animal_id == HealthEvent.animal_id,
                ),
            )
            .where(
                HealthEvent.farm_id == round_.farm_id,
                HealthEvent.type == category,
                *conditions,
                live_health_event(),
                *member_filter,
                ~exists().where(
                    HealthRoundCoverage.task_id == round_.task_id,
                    HealthRoundCoverage.animal_id == HealthEvent.animal_id,
                    HealthRoundCoverage.component == programme.name,
                ),
                ~exists().where(
                    HealthRoundExclusion.task_id == round_.task_id,
                    HealthRoundExclusion.animal_id == HealthEvent.animal_id,
                ),
            )
            .distinct(HealthEvent.animal_id)
            .order_by(HealthEvent.animal_id, HealthEvent.date.desc(), HealthEvent.id.desc())
        )
        await db.execute(
            insert(HealthRoundCoverage).from_select(
                ["task_id", "animal_id", "component", "farm_id", "health_event_id", "recorded_at"],
                credited,
                include_defaults=False,
            )
        )


def _course_credit_conditions(
    programme: CourseProgramme,
    kind: CourseStepKind,
    snapshot_day: date,
    *,
    counted_as_dose: Sequence[int] = (),
) -> list[ColumnElement[bool]]:
    """precredit_course_coverage's dose rule over the outer ``HealthEvent``
    (joined to its ``Animal``), as of ``snapshot_day``: a valid live dose
    (_valid_dose), and for a booster round a boosting dose (at least
    ``BOOSTER_COUNT_MIN_DAYS`` after an earlier valid dose, hfu-08) or a dose
    of an unboosted course whose booster date (course_booster_date) is
    beyond the round's lead, or whose first dose is less than 14 days before
    ``snapshot_day`` (the course's booster is never asked before day 14):
    see precredit_course_coverage. One definition for the credit and for its
    read-only twin (course_credited_dose_ids), which alone passes
    ``counted_as_dose``."""
    conditions: list[ColumnElement[bool]] = [
        _valid_dose(HealthEvent, programme, snapshot_day, counted_as_dose=counted_as_dose),
        live_health_event(),
    ]
    if kind == "booster":
        asked_from = snapshot_day + timedelta(days=COHORT_LEAD_DAYS)
        prior = aliased(HealthEvent, name="boosted_prior_dose")
        first = aliased(HealthEvent, name="course_first_dose")
        conditions.append(
            or_(
                # Boosted: the dose comes at least 14 days after an earlier
                # valid dose (a dose days after the first is no booster).
                exists()
                .where(
                    _valid_dose(prior, programme, snapshot_day, counted_as_dose=counted_as_dose),
                    prior.date <= _days_after(HealthEvent.date, -BOOSTER_COUNT_MIN_DAYS),
                )
                .correlate_except(prior),
                # A dose of a course whose booster date (or vet-set next-due
                # date) is beyond the round's lead, or whose first dose is
                # under 14 days old. A boosted animal's latest dose
                # qualifies above, and DISTINCT ON takes the latest
                # qualifying dose, so a first dose never stands in for a
                # booster already given.
                exists()
                .where(
                    course_first_dose(
                        first, programme, snapshot_day, counted_as_dose=counted_as_dose
                    ),
                    live_health_event(first),
                    or_(
                        course_booster_date(
                            first.date, programme, snapshot_day, counted_as_dose=counted_as_dose
                        )
                        > asked_from,
                        first.date > snapshot_day - timedelta(days=BOOSTER_COUNT_MIN_DAYS),
                    ),
                )
                .correlate_except(first),
            )
        )
    return conditions


async def course_credited_dose_ids(
    db: AsyncSession,
    round_: HealthRound,
    step: CourseStep,
    component: str,
    snapshot_day: date,
    *,
    category: str,
    event_ids: Sequence[int],
    counted_as_dose: Sequence[int] = (),
) -> set[int]:
    """Which of ``event_ids`` the young-stock round's own pre-credit
    (precredit_course_coverage) admits as ``component``'s dose as of
    ``snapshot_day``, read without crediting (hfu-09: a void re-checks the
    credit a voided earlier dose may have primed). ``counted_as_dose``: see
    _valid_dose."""
    programme = next((item for item in step.programmes if item.name == component), None)
    if programme is None or not event_ids:
        return set()
    rows = await db.execute(
        select(HealthEvent.id)
        .join(Animal, Animal.id == HealthEvent.animal_id)
        .where(
            HealthEvent.farm_id == round_.farm_id,
            HealthEvent.type == category,
            HealthEvent.id.in_(sorted(set(event_ids))),
            *_course_credit_conditions(
                programme, step.kind, snapshot_day, counted_as_dose=counted_as_dose
            ),
            live_health_event(),
        )
    )
    return {int(event_id) for event_id in rows.scalars()}
