"""Farm-born kids' primary vaccination course as monthly cohort rounds (health-03).

The seeded VaccineTemplates carry each programme's first-dose age and its
booster interval. Before health-03 they fed only the read-only per-animal
schedule page, so a kid got whatever whole-herd round happened to fall next:
FMD at two months with no booster, its first ET dose at about ten months, PPR
whenever the farm's PPR round came round, and a purchased animal's single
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
  period (from EKD-13 through kidding + 13, register Q2, Q4) is listed like
  any member and deferred by the one deferral rule
  (herd-round-deferrals-and-spacing: services/vaccine_deferrals
  QUIET_PERIOD, which also counts a PENDING service and an abortion): her
  booster is owed at the first 1st or 15th session after kidding + 14.
  Before hfu-03 a vet-dated lone dose entered no booster round, and before
  hfu-08 any second valid dose, however soon after the first, ended the
  booster.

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
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Literal, assert_never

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
    HealthEvent,
    HealthEventType,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    ProgrammeTier,
    Task,
    TaskCategory,
    VaccineTemplate,
    counted_dose_clause,
    live_health_event,
)
from ..models.species import GOAT_PROFILE
from ..utils import add_months
from .bakrid_guard import (
    bakrid_catch_up_day,
    festival_hold_bakrid,
    qurbani_cohort,
    vaccine_hold_bakrid,
)
from .dashboard import fmd_sale_stock_clause
from .health import DATED_REPEAT_MIN_DAYS as DATED_REPEAT_MIN_DAYS
from .health import (
    DATED_REPEAT_PROGRAMMES,
    DEWORM_GAP_PROGRAMMES,
    ET_PROTOCOL_AUTHORITIES,
    ET_TEMPLATE,
    YOUNG_STOCK_BOOSTER_ROUND_KEY,
    YOUNG_STOCK_FIRST_DOSE_ROUND_KEY,
    YOUNG_STOCK_SECOND_DOSE_ROUND_KEY,
    DatedRepeat,
    DatedRepeatInputs,
    _booster_interval,
    counted_schedule_doses,
    dose_template_names,
    et_dam_protection,
    load_dated_repeat_inputs,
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
# A doe's vaccine quiet period: from this many days before her expected
# kidding date to POSTPARTUM_VACCINE_DELAY_DAYS after kidding (register Q2 and
# Q4: no vaccine from EKD-14 to kidding + 14; EKD-14 and kidding + 14 are
# dosing days; the Telangana AHD officer's "2-3 weeks before and after
# delivery", at its lower end). The one deferral rule (herd-round-deferrals-
# and-spacing, services/vaccine_deferrals QUIET_PERIOD) puts it on every
# vaccine list, the booster rounds included.
NEAR_TERM_VACCINE_QUIET_DAYS = 14
POSTPARTUM_VACCINE_DELAY_DAYS = 14
# dated-repeats-and-young-stock-guards (register KNOWN-GAP, Q2; owner research
# follow-up R27): the latest a doe is planned to kid after her expected date
# (GOAT_PROFILE's planning window, 145-155 days, around its 150-day mean:
# Osmanabadi gestation about 145-155 days, ILRI DAGRIS 148.9). An open service
# with no kidding or loss recorded keeps her quiet through EKD +
# KIDDING_LATEST_AFTER_EKD_DAYS + POSTPARTUM_VACCINE_DELAY_DAYS - 1 (EKD + 18:
# her latest planned kidding plus the 14-day postpartum quiet), never to
# breeding-05's 200-day recording cap; the Kidding page's overdue list asks for
# her kidding or loss from EKD (ui-bug-08). Her live vaccines keep the
# possible-pregnancy rules (services/vaccine_deferrals) to the cap.
KIDDING_LATEST_AFTER_EKD_DAYS = (
    GOAT_PROFILE.parturition_window_days[1] - GOAT_PROFILE.gestation_days
)
# hfu-16: the shortest vet next-due gap the record route takes without
# next_due_short_acknowledged, for a programme without a booster interval,
# and the least it ever is.
NEXT_DUE_SHORT_GAP_FLOOR_DAYS = 14
# dated-repeats-and-young-stock-guards (register Q6, H08-GAP): in the worm-check
# months a kids' step holding a DEWORM_GAP_PROGRAMMES programme (FMD, PPR,
# Goat Pox) is given from the 10th. The 10th is 7 days after the kid pens'
# drench-by day (the 3rd), which meets H08-GAP's 7-day soft rule for them, and
# 5 days after the other pens' (the 5th): an older goat on that list drenched
# on the 4th or 5th shows the soft warning (owner item R41; the Telangana V&AH
# guide allows the 4th to 28th day after deworming). DEWORM_TO_VACCINE_PLAN_DAYS
# (15) is for planning the whole-herd rounds. The ET steps stay on the 1st:
# clostridial toxoids are exempt from the drench gap, and a 10 February ET dose
# would push its booster to April. The cohort window stays counted from the
# 1st (a round on the 10th asks what is due by the 8th). tests pin the months
# to the cadence's worm checks.
KIDS_ROUND_GIVE_FROM_DAY = 10
KIDS_ROUND_GIVE_FROM_MONTHS: frozenset[int] = frozenset({2, 6, 8, 10})
# Register Q6, Q17 and the kid programme's 7-month row: a PPR or Goat Pox dose
# given under JUVENILE_DOSE_MAX_AGE_MONTHS (maternal PPR antibody can last to
# 6 months, Balamurugan 2012) is repeated at JUVENILE_SECOND_DOSE_AGE_MONTHS by
# the kids' second-dose step, never in June to September (the PPR label's
# monsoon line is followed where it costs nothing: the first dose already
# protects): those months' kids wait for October's round, from the 10th.
# health_rounds re-imports the juvenile age for the herd credit (register Q1).
JUVENILE_DOSE_MAX_AGE_MONTHS = 6
JUVENILE_SECOND_DOSE_AGE_MONTHS = 7
JUVENILE_SECOND_DOSE_BLOCKED_MONTHS: frozenset[int] = frozenset({6, 7, 8, 9})
# No second live PPR or Goat Pox dose is asked sooner than this many days after
# the kid's latest live dose, PPR or goat pox, either one (owner research
# follow-up R35: CDC, four weeks between two live parenteral vaccines not given
# the same day; the register gives no floor): the second-dose step lists a kid
# only once both can be given in one handling (repair 1). A split handling is
# warned, never refused (health_rounds.spacing_doses_near, live_doses_near;
# owner research item R38).
JUVENILE_SECOND_DOSE_MIN_GAP_DAYS = 28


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
    # dated-repeats-and-young-stock-guards: a PPR or Goat Pox dose given young
    # is repeated at 7 months (VaccineTemplate.juvenile_revaccination).
    juvenile_revaccination: bool = False
    # The farm's dated-repeat inputs (with_dated_repeats) for a programme with
    # dated repeats (has_dated_repeats: FMD, ET). None until loaded: a booster
    # and repeat cohort then refuses to build (_dated_repeats_of). Not part of
    # the programme's identity.
    dated_repeats: DatedRepeatInputs | None = field(default=None, compare=False, repr=False)

    @property
    def dose_ids(self) -> tuple[int, ...]:
        return self.dose_template_ids or (self.template_id,)

    @property
    def has_early_course(self) -> bool:
        """An inactivated programme with a booster (FMD, ET): a dose below
        its valid window can count as an early course's
        (services/vaccine_course.early_course_dose_counts)."""
        return self.name not in LIVE_VACCINE_PROGRAMMES and bool(self.booster_days)

    @property
    def has_dated_repeats(self) -> bool:
        """A boosted programme whose booster and repeat round also asks the
        dated repeats of a completed course (register KNOWN-GAP: FMD, ET)."""
        return self.name in DATED_REPEAT_PROGRAMMES and bool(self.booster_days)


# dated-repeats-and-young-stock-guards: the second PPR and Goat Pox dose at 7
# months is its own step. Every branch on a step's kind is exhaustive
# (assert_never): no kind falls through to another kind's meaning.
CourseStepKind = Literal["first_dose", "booster", "second_dose"]


@dataclass(frozen=True)
class CourseStep:
    """One kind of young-stock round: the first doses due at one age, one
    programme's booster and repeat round, or the juvenile second dose."""

    kind: CourseStepKind
    programmes: tuple[CourseProgramme, ...]

    @property
    def title_key(self) -> str:
        match self.kind:
            case "first_dose":
                return YOUNG_STOCK_FIRST_DOSE_ROUND_KEY
            case "booster":
                return YOUNG_STOCK_BOOSTER_ROUND_KEY
            case "second_dose":
                return YOUNG_STOCK_SECOND_DOSE_ROUND_KEY
            case _:
                assert_never(self.kind)

    @property
    def components(self) -> tuple[str, ...]:
        return tuple(programme.name for programme in self.programmes)

    @property
    def age_months(self) -> int:
        match self.kind:
            case "first_dose" | "booster":
                return self.programmes[0].first_dose_age_months
            case "second_dose":
                return JUVENILE_SECOND_DOSE_AGE_MONTHS
            case _:
                assert_never(self.kind)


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
                VaccineTemplate.juvenile_revaccination,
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
                juvenile_revaccination=bool(row.juvenile_revaccination),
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


async def with_dated_repeats(
    db: AsyncSession,
    farm_id: int,
    course: Sequence[CourseProgramme],
    *,
    names: Collection[str] | None = None,
) -> tuple[CourseProgramme, ...]:
    """``course`` with the farm's dated repeats loaded
    (dated-repeats-and-young-stock-guards): every programme with dated
    repeats (has_dated_repeats: FMD, ET; only those ``names`` lists, when
    given) carries the farm's DatedRepeatInputs, read once
    (health.load_dated_repeat_inputs: a fixed number of statements). The
    booster and repeat cohort and its credit read each animal's dated repeat
    from it as of their day, by the one rule (health.dated_repeat_of), so the
    rounds ask the date the schedule page shows; SQL never re-derives it."""
    wanted = [
        programme
        for programme in course
        if programme.has_dated_repeats and (names is None or programme.name in names)
    ]
    if not wanted:
        return tuple(course)
    inputs = await load_dated_repeat_inputs(db, farm_id)
    loaded = {programme.name for programme in wanted}
    return tuple(
        replace(programme, dated_repeats=inputs) if programme.name in loaded else programme
        for programme in course
    )


def course_steps(course: Sequence[CourseProgramme]) -> list[CourseStep]:
    """First-dose steps by ascending age, then one booster and repeat step
    per boosted programme, then the juvenile second-dose step of the
    programmes a young dose of is repeated (PPR and Goat Pox as seeded):
    as seeded [first_dose 2: ET], [first_dose 4: FMD, PPR, Goat Pox],
    [booster: FMD], [booster: ET], [second_dose 7: PPR, Goat Pox]."""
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
    juvenile = tuple(programme for programme in course if programme.juvenile_revaccination)
    if juvenile:
        steps.append(CourseStep("second_dose", juvenile))
    return steps


def step_asking(
    course: Sequence[CourseProgramme], programme: CourseProgramme, kind: CourseStepKind
) -> CourseStep:
    """The step of ``kind`` that asks ``programme`` (the course's own step,
    or the programme alone when the course has none of that kind for it):
    what next_month_round_takes reads its round day from."""
    for step in course_steps(course):
        if step.kind == kind and programme.name in step.components:
            return replace(
                step,
                programmes=tuple(
                    programme if item.name == programme.name else item for item in step.programmes
                ),
            )
    return CourseStep(kind, (programme,))


def step_has_gap_programme(step: CourseStep) -> bool:
    """The step asks a programme a drench is kept apart from
    (DEWORM_GAP_PROGRAMMES: FMD, PPR, Goat Pox, HS, CCPP)."""
    return any(name in DEWORM_GAP_PROGRAMMES for name in step.components)


def give_from_day(step: CourseStep, anchor: date) -> date:
    """The first day ``step``'s round of ``anchor``'s month is given
    (register Q6, H08-GAP): the 10th in a worm-check month
    (KIDS_ROUND_GIVE_FROM_MONTHS) for a step holding a DEWORM_GAP_PROGRAMMES
    programme, else the 1st. The cadence issues the round on its first
    sweep from that day, due and snapshotted that day."""
    if anchor.month in KIDS_ROUND_GIVE_FROM_MONTHS and step_has_gap_programme(step):
        return anchor.replace(day=KIDS_ROUND_GIVE_FROM_DAY)
    return anchor


def round_day_of(step: CourseStep, anchor: date, snapshot_day: date) -> date:
    """The day ``step``'s round of ``anchor``'s month judges its floors on:
    its give-from day, or the snapshot's when later (a round declared late
    in the month)."""
    return max(give_from_day(step, anchor), snapshot_day)


def kids_fmd_round_day(day: date) -> date:
    """The next month's kids' FMD round day after ``day``'s month (the 1st,
    or the 10th in a worm-check month): the day a kid listed for an ET step
    this month is given its FMD (register Q6: 'a kid listed for an ET step in
    a month gets its FMD the next month')."""
    next_anchor = add_months(month_anchor(day), 1)
    if next_anchor.month in KIDS_ROUND_GIVE_FROM_MONTHS:
        return next_anchor.replace(day=KIDS_ROUND_GIVE_FROM_DAY)
    return next_anchor


def second_dose_issued_in(month: int) -> bool:
    """A second-dose round may be issued in ``month`` (never June to
    September: JUVENILE_SECOND_DOSE_BLOCKED_MONTHS)."""
    return month not in JUVENILE_SECOND_DOSE_BLOCKED_MONTHS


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
    elif title_key == YOUNG_STOCK_SECOND_DOSE_ROUND_KEY:
        # Strict: every component is a programme a young dose of is
        # repeated, as the course's own step lists them.
        if not all(programme.juvenile_revaccination for programme in programmes):
            return None
        step = CourseStep("second_dose", programmes)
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
    # quarantine-v2 (R9 (3)): a seller's uncarded vaccine is history only.
    return and_(or_(*reads), live_health_event(event), counted_dose_clause(event))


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
    booster (hfu-16). dated-repeats-and-young-stock-guards: a date stored
    with an ET protocol authority is the protocol's, never a booster date
    (health.vet_next_due): a void that leaves a stamped course unboosted asks
    its booster from the surviving first dose plus the interval."""
    vet = aliased(HealthEvent, name="course_vet_dose")
    return (
        select(vet.next_due_date)
        .where(
            _course_dose_from(vet, programme, snapshot_day, first_day, counted_as_dose),
            live_health_event(vet),
            vet.next_due_date.is_not(None),
            vet.next_due_authority.not_in(sorted(ET_PROTOCOL_AUTHORITIES)),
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


def _booster_due(
    programme: CourseProgramme,
    anchor: date,
    snapshot_day: date,
    round_day: date | None = None,
) -> ColumnElement[bool]:
    """The animal's course of ``programme`` is unboosted and its booster
    date (course_booster_date) falls in ``anchor``'s cohort window.

    The round's day (the later of ``anchor`` and ``snapshot_day``) is at
    least ``BOOSTER_COUNT_MIN_DAYS`` after the course's first dose: a booster
    on a vet's or farm-protocol date is never asked before day 14 (a computed
    one, 28 days after the dose, is first asked on day 21: the window ends 7
    days after the 1st). A doe in her vaccine quiet period is a member like
    any other (herd-round-deferrals-and-spacing, R13): the one deferral rule
    (services/vaccine_deferrals QUIET_PERIOD) writes her row at the snapshot
    or the refresh, and her booster is owed at the first 1st or 15th session
    after kidding + 14 (services/health_rounds.owed_doses).

    A programme without a booster interval (PPR) has no booster round, so no
    booster is ever due. ``round_day``: the round's day when the caller knows
    it (round_day_of: from the 10th for FMD in a worm-check month); else the
    later of ``anchor`` and ``snapshot_day``.
    """
    if not programme.booster_days:
        return false()
    window_start, window_end = cohort_window(anchor)
    round_day = max(anchor, snapshot_day) if round_day is None else round_day
    first = aliased(HealthEvent, name="course_first_dose")
    booster_on = course_booster_date(first.date, programme, snapshot_day)
    clause: ColumnElement[bool] = (
        exists()
        .where(
            course_first_dose(first, programme, snapshot_day),
            course_unboosted(first, programme, snapshot_day),
            live_health_event(first),
            booster_on >= window_start,
            booster_on <= window_end,
            first.date <= round_day - timedelta(days=BOOSTER_COUNT_MIN_DAYS),
        )
        .correlate_except(first)
    )
    return clause


def _dated_repeats_of(programme: CourseProgramme) -> DatedRepeatInputs:
    """The programme's loaded dated-repeat inputs. Raises ValueError when they
    were not loaded (with_dated_repeats): a booster and repeat cohort that
    forgot them would otherwise ask no dated repeat, silently."""
    if programme.dated_repeats is None:
        raise ValueError(
            f"{programme.name}: load the farm's dated repeats (with_dated_repeats) first"
        )
    return programme.dated_repeats


def _hold_in_week(start: date) -> date | None:
    """The Bakrid whose 28-day no-vaccine hold (bakrid_guard.vaccine_hold_bakrid,
    any vaccine but FMD) is open on some day of the round week from ``start``
    (``start`` to ``start`` + COHORT_LEAD_DAYS), or None. A hold lasts at
    least 35 days, so the week's two ends decide it exactly."""
    return vaccine_hold_bakrid(start, fmd=False) or vaccine_hold_bakrid(
        start + timedelta(days=COHORT_LEAD_DAYS), fmd=False
    )


@dataclass(frozen=True)
class PullForward:
    """A Bakrid lot's ET pulled forward into this month's round (register
    KNOWN-GAP 'ET pulled forward', CAL-BAKRID): ``festival``, and the last
    due date a round inside its 28-day hold would list (``last_due``)."""

    festival: date
    last_due: date


def et_pull_forward(round_day: date) -> PullForward | None:
    """This month's ET round is the last clear round before a Bakrid's
    28-day hold (register KNOWN-GAP, CAL-BAKRID; owner sign-off R2, R31):
    its round week (``round_day`` to the lead's end) is clear of every hold,
    and next month's round week falls inside the hold of Bakrid F. Then this
    month's ET booster and repeat round also lists F's lot males whose ET
    repeat or booster falls due after this month's window and up to the last
    due date a round inside F's hold would list (its last month's 1st plus
    COHORT_LEAD_DAYS), given early, from 15 days after the latest dose. None
    otherwise. 2027 (Bakrid 17 May, hold from 19 April): April; 2028 (about 5
    May, hold from 7 April): March. FMD is never pulled forward (its 60-day
    hold is the oil vaccine's blemish rule)."""
    if _hold_in_week(round_day) is not None:
        return None
    next_anchor = add_months(month_anchor(round_day), 1)
    festival = _hold_in_week(next_anchor)
    if festival is None:
        return None
    last_held_day = bakrid_catch_up_day(festival) - timedelta(days=1)
    return PullForward(festival, month_anchor(last_held_day) + timedelta(days=COHORT_LEAD_DAYS))


def _repeat_listed(
    inputs: DatedRepeatInputs, animal_id: int, repeat: DatedRepeat, round_day: date
) -> bool:
    """A dated repeat its round may list: never sooner than
    DATED_REPEAT_MIN_DAYS after the latest dose (so the record route's
    inclusive ET repeat guard never refuses a listed animal), and an
    unstamped protocol date only while the animal is in its protocol group
    now (a stamped one is asked once whatever the pen: owner sign-off R20;
    a vet's date in every group)."""
    if repeat.latest_dose > round_day - timedelta(days=DATED_REPEAT_MIN_DAYS):
        return False
    if repeat.kind == "protocol" and not repeat.stamped:
        return inputs.group_now(animal_id) == repeat.group
    return True


def _repeat_due(
    programme: CourseProgramme, anchor: date, snapshot_day: date, round_day: date
) -> ColumnElement[bool]:
    """The animal's boosted course of ``programme`` carries a dated repeat
    (health.dated_repeat_of: the vet's date on its latest dose group, or for
    ET the farm protocol's, as of ``snapshot_day``) in ``anchor``'s cohort
    window (register KNOWN-GAP): a vet's date by the 8th is that month's, a
    later one the next month's; a protocol date is a 1st, so its own month's
    round lists it. Listed only per _repeat_listed. The ids are computed in
    Python from the loaded inputs (with_dated_repeats) and bound as one
    array (_id_in)."""
    if not programme.has_dated_repeats:
        return false()
    inputs = _dated_repeats_of(programme)
    window_start, window_end = cohort_window(anchor)
    ids = frozenset(
        animal_id
        for animal_id, repeat in inputs.repeats(programme.name, snapshot_day).items()
        if window_start <= repeat.due <= window_end
        and _repeat_listed(inputs, animal_id, repeat, round_day)
    )
    return _id_in(Animal.id, ids) if ids else false()


def _pull_forward_due(
    programme: CourseProgramme, anchor: date, snapshot_day: date, round_day: date
) -> ColumnElement[bool]:
    """An ET dose of a Bakrid lot male pulled into this month's round
    (et_pull_forward): his dated ET repeat (vet's or protocol's, as of
    ``snapshot_day``) or his unboosted course's booster date (computed or
    vet-set, course_booster_date) falls after this month's window and up to
    the last due date a round inside the festival's hold would list, and the
    round's day is at least DATED_REPEAT_MIN_DAYS after his latest dose (a
    booster: after his first dose). He is in the festival's lot
    (bakrid_guard.qurbani_cohort). A first ET dose under 15 days before this
    round has no ask before the hold (the named gap, R32): the deferral rule
    then owes it on the catch-up day."""
    if programme.name != ET_TEMPLATE or not programme.booster_days:
        return false()
    pulled = et_pull_forward(round_day)
    if pulled is None:
        return false()
    _window_start, window_end = cohort_window(anchor)
    inputs = _dated_repeats_of(programme)
    ids = frozenset(
        animal_id
        for animal_id, repeat in inputs.repeats(programme.name, snapshot_day).items()
        if window_end < repeat.due <= pulled.last_due
        and _repeat_listed(inputs, animal_id, repeat, round_day)
    )
    repeat_pulled: ColumnElement[bool] = _id_in(Animal.id, ids) if ids else false()
    first = aliased(HealthEvent, name="pulled_first_dose")
    booster_on = course_booster_date(first.date, programme, snapshot_day)
    booster_pulled = (
        exists()
        .where(
            course_first_dose(first, programme, snapshot_day),
            course_unboosted(first, programme, snapshot_day),
            live_health_event(first),
            booster_on > window_end,
            booster_on <= pulled.last_due,
            first.date <= round_day - timedelta(days=DATED_REPEAT_MIN_DAYS),
        )
        .correlate_except(first)
    )
    return and_(or_(repeat_pulled, booster_pulled), qurbani_cohort(pulled.festival))


def booster_or_repeat_due(
    programme: CourseProgramme, anchor: date, snapshot_day: date, round_day: date
) -> ColumnElement[bool]:
    """The booster and repeat round of ``programme`` for ``anchor``'s month
    asks the animal (register KNOWN-GAP, Q2): its unboosted course's booster
    (_booster_due), a Bakrid lot male's ET pulled forward
    (_pull_forward_due), or its boosted course's dated repeat (_repeat_due)."""
    return or_(
        _booster_due(programme, anchor, snapshot_day, round_day),
        _pull_forward_due(programme, anchor, snapshot_day, round_day),
        _repeat_due(programme, anchor, snapshot_day, round_day),
    )


def _juvenile_dose_cutoff() -> ColumnElement[date]:
    """The effective birth date plus JUVENILE_DOSE_MAX_AGE_MONTHS."""
    return _months_after(JUVENILE_DOSE_MAX_AGE_MONTHS)


def _second_dose_programme_due(
    programme: CourseProgramme, snapshot_day: date
) -> ColumnElement[bool]:
    """The animal owes its second dose of ``programme`` (register Q6, Q17):
    a valid dose given under JUVENILE_DOSE_MAX_AGE_MONTHS and none at or
    after that age, on or before ``snapshot_day``. The 28-day floor is the
    step's (_second_dose_gap_clear), over both live vaccines."""
    young = aliased(HealthEvent, name="juvenile_dose")
    adult = aliased(HealthEvent, name="adult_dose")
    return and_(
        exists()
        .where(
            _valid_dose(young, programme, snapshot_day),
            young.date < _juvenile_dose_cutoff(),
        )
        .correlate_except(young),
        ~exists()
        .where(
            _valid_dose(adult, programme, snapshot_day),
            adult.date >= _juvenile_dose_cutoff(),
        )
        .correlate_except(adult),
    )


def _second_dose_gap_clear(
    step: CourseStep, snapshot_day: date, round_day: date
) -> ColumnElement[bool]:
    """Repair 1 (R35, R38): no valid dose of any of the step's live vaccines
    (PPR, Goat Pox) dated in the JUVENILE_SECOND_DOSE_MIN_GAP_DAYS - 1 days
    before ``round_day``, as of ``snapshot_day``: the kid's latest live dose,
    either one, is at least 28 days before the round's day, so both can be
    given in one handling (CDC: two live vaccines not given the same day at
    least four weeks apart). The cohort and its next-month mirror read it."""
    floor = round_day - timedelta(days=JUVENILE_SECOND_DOSE_MIN_GAP_DAYS)
    clauses: list[ColumnElement[bool]] = []
    for index, programme in enumerate(step.programmes):
        recent = aliased(HealthEvent, name=f"recent_live_dose_{index}")
        clauses.append(
            ~exists()
            .where(_valid_dose(recent, programme, snapshot_day), recent.date > floor)
            .correlate_except(recent)
        )
    return and_(*clauses)


def market_ready_for_second_dose(round_day: date) -> ColumnElement[bool]:
    """A market-ready male the second-dose step leaves out on ``round_day``
    (register Q6, Q17 and the kid programme's 7-month row: 'market-ready
    males skip unless held for Bakrid'): the FMD sale stock's four conditions
    (dashboard.fmd_sale_stock_clause: MALE_KIDS, 8 months or older, 24 kg or
    more, not kept as a sire), unless he is in the lot of the Bakrid the
    projection holds males for that day (bakrid_guard.festival_hold_bakrid).
    No dose is owed for the skip: he is sold before a second dose matters."""
    # An unknown weight reads as not market-ready (the clause is NULL then):
    # the round is the one that asks him, never an unknown skip.
    clause: ColumnElement[bool] = func.coalesce(
        fmd_sale_stock_clause(round_day, bucket=Animal.current_bucket), false()
    )
    festival = festival_hold_bakrid(round_day)
    if festival is not None:
        return and_(clause, ~qurbani_cohort(festival))
    return clause


def _second_dose_due(
    step: CourseStep,
    anchor: date,
    snapshot_day: date,
    round_day: date,
    still_needed: Callable[[CourseProgramme], ColumnElement[bool]],
) -> ColumnElement[bool]:
    """The juvenile second-dose step's cohort (register Q6, Q17): a known or
    estimated birth date whose JUVENILE_SECOND_DOSE_AGE_MONTHS date falls in
    ``anchor``'s cohort window, not a market-ready male
    (market_ready_for_second_dose), the kid's latest live dose, PPR or goat
    pox, either one, at least JUVENILE_SECOND_DOSE_MIN_GAP_DAYS before the
    round's day (_second_dose_gap_clear, repair 1: R35; CDC four weeks
    between live vaccines not given the same day; a split handling is
    warned, R38), and some programme of the step owed its second dose
    (_second_dose_programme_due) that ``still_needed`` leaves to this round.
    No round in June to September. A kid missing one of the step's vaccines
    is asked its first dose of it here too (the round asks every component
    its credit does not cover)."""
    if not second_dose_issued_in(anchor.month):
        return false()
    window_start, window_end = cohort_window(anchor)
    milestone = _months_after(JUVENILE_SECOND_DOSE_AGE_MONTHS)
    return and_(
        _dob().is_not(None),
        milestone >= window_start,
        milestone <= window_end,
        ~market_ready_for_second_dose(round_day),
        _second_dose_gap_clear(step, snapshot_day, round_day),
        or_(
            *(
                and_(
                    _second_dose_programme_due(programme, snapshot_day),
                    still_needed(programme),
                )
                for programme in step.programmes
            )
        ),
    )


def next_month_round_takes(
    step: CourseStep, programme: CourseProgramme, snapshot_day: date
) -> ColumnElement[bool]:
    """Next month's round of ``step`` would ask this animal for ``programme``.

    Next month is the month after ``snapshot_day``'s, judged on its round
    day (give_from_day: the 10th in a worm-check month for a step holding
    FMD, PPR or Goat Pox). By kind:

    * first_dose: the animal lacks a valid dose and its first-dose date
      falls in next month's cohort window;
    * booster (the booster and repeat round): booster_or_repeat_due next
      month, its booster (on a round day at least 14 days after the course's
      first dose, _booster_due), a dated repeat (from 15 days after the
      latest dose, _repeat_due) or a Bakrid lot male's pulled-forward ET;
    * second_dose: _second_dose_programme_due, with the step's 28-day floor
      after the kid's latest live dose, PPR or goat pox, either one, on next
      month's round day (_second_dose_gap_clear, repair 1: R35, R38),
      unless next month is June to September (never: no round) or he is
      market-ready then.

    A doe in her quiet period, a Bakrid lot male in his hold or a goat the
    one deferral rule holds back is a member (the rule's row owes the dose:
    services/vaccine_deferrals), so they are not mirrored here.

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
    next_round_day = give_from_day(step, next_anchor)
    match step.kind:
        case "booster":
            return booster_or_repeat_due(programme, next_anchor, snapshot_day, next_round_day)
        case "second_dose":
            if not second_dose_issued_in(next_anchor.month):
                return false()
            window_start, window_end = cohort_window(next_anchor)
            milestone = _months_after(JUVENILE_SECOND_DOSE_AGE_MONTHS)
            return and_(
                _dob().is_not(None),
                milestone >= window_start,
                milestone <= window_end,
                ~market_ready_for_second_dose(next_round_day),
                _second_dose_gap_clear(step, snapshot_day, next_round_day),
                _second_dose_programme_due(programme, snapshot_day),
            )
        case "first_dose":
            return and_(
                _first_dose_due(programme.first_dose_age_months, next_anchor),
                lacks_valid_dose(programme, snapshot_day),
            )
        case _:
            assert_never(step.kind)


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
    it, see services/health_rounds.py): a booster and repeat round its
    booster, its dated repeat or its pulled-forward ET
    (booster_or_repeat_due); a first-dose round any first dose it still
    lacks; the second-dose round its second PPR or Goat Pox dose
    (_second_dose_due). The doses it already has are credited at the
    snapshot. Floors are judged on the round's day (round_day_of).
    """
    round_day = round_day_of(step, anchor, snapshot_day)
    match step.kind:
        case "booster":
            programme = step.programmes[0]
            return and_(
                booster_or_repeat_due(programme, anchor, snapshot_day, round_day),
                still_needed(programme),
            )
        case "second_dose":
            return _second_dose_due(step, anchor, snapshot_day, round_day, still_needed)
        case "first_dose":
            return and_(
                _first_dose_due(step.age_months, anchor),
                or_(
                    *(
                        and_(lacks_valid_dose(programme, snapshot_day), still_needed(programme))
                        for programme in step.programmes
                    )
                ),
            )
        case _:
            assert_never(step.kind)


async def precredit_course_coverage(
    db: AsyncSession,
    round_: HealthRound,
    step: CourseStep,
    snapshot_day: date,
    *,
    category: str,
    credited_at: datetime,
    animal_ids: Sequence[int] | None = None,
    anchor: date | None = None,
) -> None:
    """Credit what each target already has, by the course's own dose rules.

    A first-dose round credits a component with the target's latest valid
    dose of it (a department-camp PPR dose after the minimum age, say): the
    round asks only for the first doses still missing, and the booster is
    the booster round's business. A booster and repeat round credits the
    target's latest valid dose when it boosts the course (comes at least 14
    days after an earlier valid dose) and its group's dated repeat is not
    owed (dated-repeats-and-young-stock-guards, register KNOWN-GAP: the
    dated dose never credits its own repeat; _course_credit_conditions), so
    an explicitly added animal that was already boosted, or dosed on its
    repeat, is not asked again. The second-dose round credits a component
    with a valid dose given at 6 months or older (or of an animal of unknown
    age), or (repair 1, R35, R38) one given within the last
    JUVENILE_SECOND_DOSE_MIN_GAP_DAYS: a kid that had its second dose is not
    asked again, a hand-added kid is not asked a live dose under four weeks
    after her last one, and one missing a vaccine is asked its first dose of
    it.

    A booster round also credits a lone valid dose whose booster date is
    more than ``COHORT_LEAD_DAYS`` after ``snapshot_day``: the round asks
    for a booster from that lead before its date, the lead its own cohort
    window takes, and never earlier (unless the round pulls a Bakrid lot
    male's ET booster forward: et_pull_forward). This is the course's form of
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

    ``anchor``: the round's month (its YoungStockRound anchor; the month of
    ``snapshot_day`` when not given), which decides a pull-forward. A booster
    and repeat round reads the dated repeats its programmes carry
    (with_dated_repeats) and refuses without them. Coverage points at the
    real event. Set based, one INSERT ... SELECT per component.
    """
    member_filter = [HealthEvent.animal_id.in_(list(animal_ids))] if animal_ids is not None else []
    for programme in step.programmes:
        conditions = _course_credit_conditions(
            programme, step, snapshot_day, anchor=anchor or month_anchor(snapshot_day)
        )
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


def _repeat_owed(
    programme: CourseProgramme, step: CourseStep, snapshot_day: date, anchor: date
) -> ColumnElement[bool]:
    """The animal's dated repeat of ``programme`` the booster and repeat
    round asks as of ``snapshot_day``: due by its lead (on or before
    ``snapshot_day`` plus COHORT_LEAD_DAYS), or pulled forward into the round
    (et_pull_forward over the round's day), which only a male of that
    festival's lot is (qurbani_cohort, as _pull_forward_due lists him). The
    ids are computed in Python from the loaded inputs and bound once."""
    if not programme.has_dated_repeats:
        return false()
    inputs = _dated_repeats_of(programme)
    asked_until = snapshot_day + timedelta(days=COHORT_LEAD_DAYS)
    round_day = round_day_of(step, anchor, snapshot_day)
    pulled = et_pull_forward(round_day) if programme.name == ET_TEMPLATE else None
    repeats = inputs.repeats(programme.name, snapshot_day)
    due_ids = frozenset(
        animal_id for animal_id, repeat in repeats.items() if repeat.due <= asked_until
    )
    pulled_ids = (
        frozenset(
            animal_id
            for animal_id, repeat in repeats.items()
            if asked_until < repeat.due <= pulled.last_due
        )
        if pulled is not None
        else frozenset()
    )
    owed: list[ColumnElement[bool]] = []
    if due_ids:
        owed.append(_id_in(Animal.id, due_ids))
    if pulled is not None and pulled_ids:
        owed.append(and_(_id_in(Animal.id, pulled_ids), qurbani_cohort(pulled.festival)))
    return or_(*owed) if owed else false()


def _course_credit_conditions(
    programme: CourseProgramme,
    step: CourseStep,
    snapshot_day: date,
    *,
    anchor: date,
    counted_as_dose: Sequence[int] = (),
) -> list[ColumnElement[bool]]:
    """precredit_course_coverage's dose rule over the outer ``HealthEvent``
    (joined to its ``Animal``), as of ``snapshot_day``, by the step's kind:

    * first_dose: a valid live dose (_valid_dose); DISTINCT ON takes the
      latest.
    * booster (the booster and repeat round): only the animal's latest valid
      dose on or before ``snapshot_day`` (ties by id) can credit. It credits
      when it boosts the course (at least ``BOOSTER_COUNT_MIN_DAYS`` after
      an earlier valid dose, hfu-08) and its dated repeat is not owed: owed
      means its group's dated repeat (health.dated_repeat_of, the same date
      the cohort reads) falls by the round's lead or is pulled forward
      (_repeat_owed), and the dose is at least DATED_REPEAT_MIN_DAYS
      old, so the dated dose never credits its own repeat while a dose given
      while the round is open (judged as of its own day) does. It also
      credits a dose of an unboosted course whose booster date
      (course_booster_date) is beyond the round's lead and not pulled
      forward, or whose first dose is less than 14 days before
      ``snapshot_day`` (the course's booster is never asked before day 14).
    * second_dose: a valid dose given at JUVENILE_DOSE_MAX_AGE_MONTHS or
      older, or of an animal of unknown age, or (repair 1, R35, R38) one
      dated within JUVENILE_SECOND_DOSE_MIN_GAP_DAYS of ``snapshot_day``: a
      component's own latest live dose under four weeks old is never asked
      again (a hand-added target; the cohort's floor keeps every member
      clear of it).

    One definition for the credit and for its read-only twin
    (course_credited_dose_ids), which alone passes ``counted_as_dose``."""
    conditions: list[ColumnElement[bool]] = [
        _valid_dose(HealthEvent, programme, snapshot_day, counted_as_dose=counted_as_dose),
        live_health_event(),
    ]
    match step.kind:
        case "first_dose":
            pass
        case "second_dose":
            conditions.append(
                or_(
                    _dob().is_(None),
                    HealthEvent.date >= _juvenile_dose_cutoff(),
                    # Repair 1 (R35, R38): a dose of the component itself within
                    # the floor's 28 days is credited, never asked again: a
                    # hand-added target is not given a live dose under four
                    # weeks after her last one (a cohort member never meets it).
                    HealthEvent.date
                    > snapshot_day - timedelta(days=JUVENILE_SECOND_DOSE_MIN_GAP_DAYS),
                )
            )
        case "booster":
            asked_from = snapshot_day + timedelta(days=COHORT_LEAD_DAYS)
            later = aliased(HealthEvent, name="later_valid_dose")
            prior = aliased(HealthEvent, name="boosted_prior_dose")
            first = aliased(HealthEvent, name="course_first_dose")
            repeat_owed: ColumnElement[bool] = and_(
                _repeat_owed(programme, step, snapshot_day, anchor),
                HealthEvent.date <= snapshot_day - timedelta(days=DATED_REPEAT_MIN_DAYS),
            )
            booster_on = course_booster_date(
                first.date, programme, snapshot_day, counted_as_dose=counted_as_dose
            )
            pulled = (
                et_pull_forward(round_day_of(step, anchor, snapshot_day))
                if programme.name == ET_TEMPLATE
                else None
            )
            # A Bakrid lot male's unboosted ET booster pulled into this round
            # is asked, not credited as 'not yet due'.
            booster_pulled: ColumnElement[bool] = (
                and_(booster_on <= pulled.last_due, qurbani_cohort(pulled.festival))
                if pulled is not None
                else false()
            )
            conditions.append(
                and_(
                    # Only the latest valid dose credits (the schedule reads
                    # the course from its latest dose group).
                    ~exists()
                    .where(
                        _valid_dose(
                            later, programme, snapshot_day, counted_as_dose=counted_as_dose
                        ),
                        tuple_(later.date, later.id) > tuple_(HealthEvent.date, HealthEvent.id),
                    )
                    .correlate_except(later),
                    or_(
                        # Boosted (a dose days after the first is no booster)
                        # and its dated repeat not owed.
                        and_(
                            exists()
                            .where(
                                _valid_dose(
                                    prior, programme, snapshot_day, counted_as_dose=counted_as_dose
                                ),
                                prior.date
                                <= _days_after(HealthEvent.date, -BOOSTER_COUNT_MIN_DAYS),
                            )
                            .correlate_except(prior),
                            ~repeat_owed,
                        ),
                        # A dose of a course whose booster date (or vet-set
                        # next-due date) is beyond the round's lead and not
                        # pulled forward, or whose first dose is under 14
                        # days old.
                        exists()
                        .where(
                            course_first_dose(
                                first, programme, snapshot_day, counted_as_dose=counted_as_dose
                            ),
                            course_unboosted(
                                first, programme, snapshot_day, counted_as_dose=counted_as_dose
                            ),
                            live_health_event(first),
                            or_(
                                and_(booster_on > asked_from, ~booster_pulled),
                                first.date > snapshot_day - timedelta(days=BOOSTER_COUNT_MIN_DAYS),
                            ),
                        )
                        .correlate_except(first),
                    ),
                )
            )
        case _:
            assert_never(step.kind)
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
    anchor: date | None = None,
) -> set[int]:
    """Which of ``event_ids`` the young-stock round's own pre-credit
    (precredit_course_coverage) admits as ``component``'s dose as of
    ``snapshot_day``, read without crediting (hfu-09: a void re-checks the
    credit a voided earlier dose may have primed). ``counted_as_dose``: see
    _valid_dose; ``anchor``: the round's month (precredit_course_coverage)."""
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
                programme,
                step,
                snapshot_day,
                anchor=anchor or month_anchor(snapshot_day),
                counted_as_dose=counted_as_dose,
            ),
            live_health_event(),
        )
    )
    return {int(event_id) for event_id in rows.scalars()}
