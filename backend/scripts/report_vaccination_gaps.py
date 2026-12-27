#!/usr/bin/env python3
"""Read-only go-live report of the vaccinations the duty board will miss or repeat.

The young-stock course (services/young_stock.py) puts farm-born kids' first
doses and every lone dose's booster on the duty board as monthly kids' and
booster rounds. It decides who they list from the doses recorded in the app,
so on a farm that has just started keeping health records it can, through no
fault of the rules themselves:

1. **Miss a grower.** A kids' round takes an animal up to
   ``COHORT_CATCH_UP_DAYS`` (240 since hfu-08, about eight months) after its
   first-dose date. A grower already past that when records begin, with no
   recorded dose, is in no kids' round: its next ask is the next whole-herd
   round of the vaccine (ET on 1 May, FMD on 1 March or 1 September, PPR and
   Goat Pox on 15 December; before a farm's first 15 December round, its
   first PPR and Goat Pox rounds at the next 1st or 15th: the 15th in
   February, June, August and October, none from 17 November). A male born
   on 10 December 2025 with no ET dose (2-month date 10 February 2026) is
   past November 2026's window (from 6 March) and would get no ET until the
   1 May 2027 ET round.
2. **Repeat a dose given off-app.** The first sweep's kids' rounds list every
   grower up to about 12 months old (about 10 for ET) with no recorded valid
   dose, including those vaccinated before records began.
3. **Boost adults.** A booster round lists any animal whose FMD or ET course
   is unboosted (one valid dose, once doses less than 14 days apart merge;
   Goat Pox has no booster since health-07), of any age, so the first dose
   recorded in the app (the September FMD round, say) puts every adult in a
   booster round, as the register decided for unknown history
   (docs/clinical-signoff.md, Q2).
4. **Miss a booster.** A booster round takes an unboosted course only while
   its booster date is in the round's window (from 240 days before the 1st).
   A single dose recorded with an older real date (a grower's ET given more
   than eight months ago, recorded at go-live) is asked for its booster by
   no round until the next whole-herd round of the vaccine.

Since herd-round-deferrals-and-spacing a round's unit the one deferral rule
left out (a deferral row) or that a person excluded with kind OTHER is
settled on that round and owed: the farm's next owed-dose round (the 1st or
the 15th, services/cadence) asks it, and until that round is issued the
report shows it as a gap, as a dose no open round asks (the shared
owed_by_another_round_clause and _round_still_asks are settled-aware).

This script lists each case per farm, in four sections, using the course's
own rule expressions (so it can never disagree with the sweep), with the
farm's early courses loaded as the sweep's rounds load them
(young_stock.with_early_courses: a dose below the valid window counts
exactly when the animal's schedule page counts it). The course is
the CORE programmes with a first-dose age (young_stock.load_course, health-07),
so, like an animal's schedule page, the report never lists a CONDITIONAL,
TRIGGERED or ADVISORY programme (HS, CCPP, anthrax, tetanus, deworming, the
coccidiosis drench, black quarter, Johne's), and never asks for a dose the page
shows as not needed:

1. **Missed by the kids' course.** ACTIVE, round-eligible animals
   (round_eligibility_clause: batch quarantine arrivals follow their
   protocol) with a known or estimated birth date, no valid dose of a course
   programme
   (lacks_valid_dose) and no open round still asking for it
   (owed_by_another_round_clause), whose first-dose date either falls before
   this month's catch-up window or falls in this month's window only while
   this month's kids' round of that age is already on the board without
   them. The sweep fixes a round's list when it issues it, and nothing adds
   to it later, so a kid registered after the sweep, excluded from the
   round, or left in a round that was skipped or closed is asked by no
   kids' round either. Each line names the next whole-herd round that gives
   the programme: the cadence calendar's next occurrence
   (cadence._CALENDAR_ROUNDS, on its series day: cadence.calendar_round_day),
   this month's when the sweep has not issued it yet, or for PPR and Goat
   Pox, before the farm's first 15 December round, its next first round
   (cadence.next_first_round_day), unless the first rounds hold the animal
   (health_rounds.first_round_hold_clause: her latest first-round listing is
   on a round nobody skipped, or a person's 'Not eligible' or 'No dose owed'
   about her dose still stands; no later first round lists her), whose next
   herd round is then the 15 December one. Its ``excluded_from`` names the
   decision's round only while that round is open or due in this month's
   catch-up window (_excluding_round); an older decision still holds her.
   ``add_to`` names this month's kids' round of that age while it is open
   and does not list the animal, except for an adult (older than 12 months,
   flagged ``adult``: it waits for that herd round unless the vet says
   otherwise) and an animal a round excluded (``excluded_from``, below) from
   any vaccine that kids' round
   would ask it for. Added to a kids' round, an animal is asked for every
   vaccine of the round it has no valid dose of (FMD, PPR and Goat Pox at 4
   months), not only the line's, so an animal excluded from Goat Pox gets
   no ``add_to`` on its FMD line either. The header counts the adults, and
   the growers' lines come first.
2. **First doses due this month or next, and the round that asks.** First
   doses due in this or next month's window with no valid dose recorded,
   and the round that asks for them (``round``): the open round that asks
   now (``series`` when it is not a kids' round, the PPR herd round say),
   else this month's kids' round while the sweep has not issued it yet,
   else next month's. Record any dose given off-app first, with its real
   date, or the round asks for it again. A kids' round that excluded the
   animal leaves the round that asks to be another one still listing it (a
   herd round, for a kid in its last catch-up month or a grower on a round
   opened before the upgrade): the line then names the hold as well
   (``excluded_from``, below), so nobody doses it before the vet decides.
   The go-live repair's own exclusions (a kid too young for a herd round,
   a batch arrival its protocol doses) are no hold and are not named here.
3. **Booster rounds this month or next.** Animals whose course is unboosted
   (hfu-08: one valid dose once doses less than 14 days apart merge) and
   whose booster date falls in this or next month's window (_booster_due),
   and the round that asks or will ask for the booster, by the same rule as
   section 2. ``round=none`` when none will: the booster date is in this
   month's window only and this month's booster round, already issued, does
   not ask for it (the dose was recorded after the sweep, the animal was
   excluded, or the round was skipped); the line then names the next herd
   round and, while it is open, this month's booster round to add the
   animal to (``add_to``, not for an animal excluded on purpose). An animal
   older than 12 months is flagged ``adult``, one with no birth date
   ``age_unknown``.
4. **Single doses past the booster rounds.** Animals with an unboosted course
   of a boosted programme whose booster date is before this month's
   catch-up window (``catch_up_from`` in the farm's header), and no open
   round still asking for the booster. Every later window starts later
   still, so no booster round will ask: each line names the next whole-herd
   round that gives the programme. Animals of known age older than 12
   months are counted, not listed (docs/clinical-signoff.md, Q2).

A line of any section also names the latest herd-level round of the
programme that lists the animal and excluded it on purpose, with a reason
(late pregnancy, sick on the day): ``excluded_from`` (its month),
``excluded_series`` and ``excluded_reason``. The round counts while it is
open, and once closed (done, the usual end of a worked round, or skipped)
while it is due on or after this month's catch-up window (``catch_up_from``): a
round closes when the last animal it asks is covered or excluded, and the
vet's decision does not lapse with it. Adding such an animal to another
round would override that decision, so the line offers none. A section-1
line that would otherwise offer a kids' round that also asks a vaccine the
animal lacks and was so excluded from (its FMD line, when it was excluded
from Goat Pox) offers none either, and names that exclusion and the
vaccine (``excluded_vaccine``).

What to do with each line is in docs/field-workflows.md ("Going live with
health records"); run it after the hfu-05 repair
(``scripts/repair_round_quarantine_targets.py``) and after the first cadence
sweep of the upgraded release. Dates are each farm's business date.

It never writes: every connection opens with ``default_transaction_read_only``
and every transaction is ``REPEATABLE READ, READ ONLY``, so each farm's
sections are read from one snapshot (a sweep committing meanwhile is seen by
none of them or, on a re-run, all), and it can also run against a replica.
The farm scope is always explicit: ``--farm-id`` (repeatable) or
``--all-farms``:

    cd backend
    .venv/bin/python scripts/report_vaccination_gaps.py --farm-id 7

In the production Compose topology, borrow the one-shot ``migrate`` service:

    docker compose --env-file /secure/goatfarm.production.env \\
      -f docker-compose.production.yml run --rm --no-deps migrate \\
      python scripts/report_vaccination_gaps.py --farm-id 7
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import asyncpg
from sqlalchemy import Row, and_, case, exists, false, literal, or_, select, text, true
from sqlalchemy.exc import DBAPIError, InterfaceError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import LateralFromClause

# This is backend/ when run from a checkout and /app when copied into the
# production image, so the same command works in either operational context.
BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import MigrationSettings, get_migration_settings  # noqa: E402
from app.db import database_ssl_connect_arg  # noqa: E402
from app.models import (  # noqa: E402
    Animal,
    Farm,
    HealthEvent,
    HealthRound,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    TaskCategory,
    TaskStatus,
    live_health_event,
)

# The cadence calendar and the course's own rule expressions, reused so the
# report reads exactly what the sweep decides by (no second month table).
from app.services.cadence import (  # noqa: E402
    _CALENDAR_ROUNDS,
    _herd_round_occurrence_exists,
    calendar_round_day,
    next_first_round_day,
)
from app.services.health_rounds import (  # noqa: E402
    FirstRound,
    _round_still_asks,
    first_round_hold_clause,
    owed_by_another_round_clause,
    round_eligibility_clause,
)
from app.services.herd_series import (  # noqa: E402
    FIRST_ROUND_KEYS,
    WHOLE_HERD_SERIES,
    series_round_programme,
)
from app.services.young_stock import (  # noqa: E402
    MONTH_NAMES,
    YOUNG_STOCK_COURSE_PROGRAMMES,
    CourseProgramme,
    CourseStep,
    _booster_due,
    _dob,
    _first_dose_due,
    _months_after,
    cohort_window,
    course_booster_date,
    course_first_dose,
    course_steps,
    course_unboosted,
    lacks_valid_dose,
    load_course,
    month_anchor,
    with_early_courses,
    young_stock_round_identity,
)
from app.utils import add_months, today  # noqa: E402

# An animal older than this is flagged as an adult: it most likely had the
# vaccine before the app, so a lone recorded dose is most likely its first in
# the app, not its first ever, and a missing one is most likely only
# unrecorded. Its lines offer no kids' round to add it to.
ADULT_AGE_MONTHS = 12

SECTION_MISSED = "1. Missed by the kids' course"
SECTION_FIRST_DOSES = "2. First doses due this month or next, and the round that asks"
SECTION_BOOSTERS = "3. Booster rounds this month or next"
SECTION_PAST_BOOSTERS = "4. Single doses past the booster rounds"

# A farm id as the database stores it: a positive int4.
_MAX_INT4 = 2**31 - 1
# How the go-live repair's own exclusion reasons end
# (repair_round_quarantine_targets.py: AGE_GATE_REASON, a kid too young for
# a herd round; EXCLUSION_REASON, a batch arrival its protocol doses). They
# are no vet's hold on the vaccine: section 2 leaves them out, because its
# line names a round that asks and says to keep a hold there too, and an
# age-gated kid's first doses are exactly what its kids' round asks.
REPAIR_REASON_SUFFIX = "repair, approved by the farm owner)"

# A connection or query failure ends in one line, not a traceback: asyncpg
# raises its own errors while connecting (a missing database, a refused
# password), SQLAlchemy wraps those of a running statement, and raises its
# own (a pool timeout) outside DBAPIError.
_RUN_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    RuntimeError,
    DBAPIError,
    InterfaceError,
    SQLAlchemyError,
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
)


@dataclass(frozen=True)
class NextHerdRound:
    """The next whole-herd round that gives a programme."""

    on: date
    title_key: str
    # This month's occurrence (or today's first PPR or Goat Pox round) is
    # due and not issued yet: the next cadence sweep issues it, due that day.
    next_sweep: bool = False


@dataclass(frozen=True)
class ExcludedFrom:
    """The latest herd-level round of a programme that lists the animal and
    excluded it, on purpose and with a reason (late pregnancy, sick on the
    day): open, or closed (done or skipped) and due on or after this month's
    catch-up window (_excluding_round). The animal stays as it is unless the
    vet says otherwise: adding it to another round would override that
    decision."""

    task_id: int
    # The round's due month.
    month: date
    # Its title key ("manual" for a round declared by hand).
    series: str
    reason: str
    # The vaccine the animal was excluded from: the line's own or, on a
    # section-1 line, another vaccine of the kids' round add_to would name.
    programme: str


@dataclass(frozen=True)
class IssuedRound:
    """This month's young-stock round of one course step, on the board in any status."""

    task_id: int
    pending: bool


@dataclass(frozen=True)
class MissedDose:
    """Section 1: a first dose no round asks for and no kids' round will."""

    animal_id: int
    tag: str
    bucket: str
    programme: str
    first_dose_on: date
    age_months: int
    adult: bool
    next_round: NextHerdRound | None
    # This month's kids' round of the programme's first-dose age while it is
    # open and does not list the animal: adding the animal to it with a
    # reason asks for the dose, and for every other vaccine of the round it
    # has no valid dose of (its recorded doses are credited). None for an
    # adult, and for an animal excluded (``excluded``) from the programme
    # or from another vaccine of that round it has no valid dose of.
    add_to: date | None = None
    # The programme's own exclusion; else, only where it withholds add_to,
    # the exclusion from another vaccine of that kids' round.
    excluded: ExcludedFrom | None = None


@dataclass(frozen=True)
class FirstDoseDue:
    """Section 2: a first dose an open round asks for, or a round still to be
    issued (this month's at the next sweep, or next month's) will."""

    animal_id: int
    tag: str
    bucket: str
    programme: str
    first_dose_on: date
    age_months: int
    # The month of that round: the asking round's due month, else the month
    # of the kids' round that will list it.
    round_month: date
    # The asking round's series when it is not a kids' first-dose round
    # (the PPR herd round, say).
    series: str | None = None
    # The open round that asks for the dose now; None while the round that
    # will is still to be issued.
    asked_by: int | None = None
    # The latest round of the programme that excluded the animal on purpose
    # (_excluding_round): a kids' round's hold while a herd round still asks,
    # say. The asking round never excluded it (_round_still_asks).
    excluded: ExcludedFrom | None = None


@dataclass(frozen=True)
class BoosterDue:
    """Section 3: a lone valid dose whose booster date is in this or next
    month's window, and the round that asks or will ask for the booster.

    ``round_month`` is None when no round will: the booster date is in this
    month's window only, this month's booster round is already on the board
    and does not ask for it (the dose was recorded after the sweep, the
    animal was excluded, or the round was skipped), and no other open round
    does. ``next_round`` and ``add_to`` then say what can; ``add_to`` is None
    for an animal a round of the programme excluded (``excluded``).
    """

    animal_id: int
    tag: str
    bucket: str
    programme: str
    dose_on: date
    booster_on: date
    round_month: date | None
    # None when the animal has no recorded birth date.
    age_months: int | None
    adult: bool
    series: str | None = None
    asked_by: int | None = None
    next_round: NextHerdRound | None = None
    add_to: date | None = None
    excluded: ExcludedFrom | None = None


@dataclass(frozen=True)
class PastBooster:
    """Section 4: a lone valid dose whose booster date is before this month's
    catch-up window, and no open round still asks for the booster. Every
    later window starts later still, so no booster round will ask for it:
    ``next_round`` is its first ask."""

    animal_id: int
    tag: str
    bucket: str
    programme: str
    dose_on: date
    booster_on: date
    # None when the animal has no recorded birth date.
    age_months: int | None
    adult: bool
    next_round: NextHerdRound | None
    excluded: ExcludedFrom | None = None


@dataclass(frozen=True)
class FarmGaps:
    """One farm's report on its business date ``day``."""

    farm_id: int
    day: date
    missed: tuple[MissedDose, ...]
    first_doses: tuple[FirstDoseDue, ...]
    boosters: tuple[BoosterDue, ...]
    past_boosters: tuple[PastBooster, ...] = ()

    @property
    def this_month(self) -> date:
        return month_anchor(self.day)

    @property
    def next_month(self) -> date:
        return add_months(self.this_month, 1)

    @property
    def catch_up_from(self) -> date:
        return cohort_window(self.this_month)[0]


def _engine_for(settings: MigrationSettings) -> AsyncEngine:
    """The repair script's engine (alembic/env.py's: the privileged URL plus
    wire TLS), with every transaction read-only."""
    return create_async_engine(
        settings.migration_database_url or settings.database_url,
        connect_args={
            "ssl": database_ssl_connect_arg(settings),
            "server_settings": {
                "statement_timeout": str(settings.migration_statement_timeout_ms),
                "default_transaction_read_only": "on",
            },
        },
    )


async def _read_only(db: AsyncSession) -> None:
    """Make the session's transaction one READ ONLY snapshot before its first query.

    Under REPEATABLE READ every statement of the transaction sees the
    database as of its first query, so a farm's sections (and the rounds
    they name) cannot disagree because a sweep committed between them.
    """
    await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))


def _age_months(dob: date, day: date) -> int:
    """Whole months from ``dob`` to ``day`` (month-end clamped, like add_months)."""
    months = (day.year - dob.year) * 12 + day.month - dob.month
    if months > 0 and add_months(dob, months) > day:
        months -= 1
    return max(months, 0)


def _is_adult(dob: date | None, day: date) -> bool:
    return dob is not None and add_months(dob, ADULT_AGE_MONTHS) < day


def _age_months_or_none(dob: date | None, day: date) -> int | None:
    return None if dob is None else _age_months(dob, day)


def _month_label(anchor: date) -> str:
    return f"{MONTH_NAMES[anchor.month - 1]} {anchor.year}"


def _in_window(due_on: date, anchor: date) -> bool:
    """``due_on`` is in the cohort window of ``anchor``'s month's rounds."""
    window_start, window_end = cohort_window(anchor)
    return window_start <= due_on <= window_end


def _first_dose_step(course: Sequence[CourseProgramme], programme: CourseProgramme) -> CourseStep:
    """The course step (one kids' round a month) that gives ``programme``'s first dose."""
    return next(
        step
        for step in course_steps(course)
        if step.kind == "first_dose" and programme in step.programmes
    )


def _booster_step(programme: CourseProgramme) -> CourseStep:
    return CourseStep("booster", (programme,))


async def issued_rounds(
    db: AsyncSession, farm_id: int, day: date, course: Sequence[CourseProgramme]
) -> dict[CourseStep, IssuedRound]:
    """This month's young-stock rounds already on the board, by course step.

    The sweep issues each step's round once a month (cadence's
    _young_stock_occurrence_exists: the server-owned identity, any status)
    and snapshots its list then; only an explicit addition ("Add an animal
    to this round") puts an animal on it later. An animal due this month
    that it does not list is therefore asked by no kids' round of this
    month, while a step with no round yet is issued, with the animal on it,
    by the next sweep. One indexed probe per step.
    """
    anchor = month_anchor(day)
    found: dict[CourseStep, IssuedRound] = {}
    for step in course_steps(course):
        row = (
            await db.execute(
                select(Task.id, Task.status)
                .where(Task.farm_id == farm_id, *young_stock_round_identity(step, anchor))
                .order_by(Task.id)
                .limit(1)
            )
        ).first()
        if row is not None:
            found[step] = IssuedRound(int(row.id), row.status == TaskStatus.PENDING.value)
    return found


def _asking_round(programme: CourseProgramme, kind_key: str) -> LateralFromClause:
    """The open round that asks the animal for ``programme`` now, if any.

    The rounds owed_by_another_round_clause counts (a PENDING, snapshotted
    herd-level round that lists the animal, has not excluded it, declares
    the programme and holds no coverage of it), the line's own kind of kids'
    round first, then the earliest due. Correlated to ``Animal``; join it
    LEFT OUTER ON true. (The explicit joins repeat _round_still_asks's own
    conditions, so SQLAlchemy's FROM linter sees the tables joined.)
    """
    target = aliased(HealthRoundTarget)
    round_ = aliased(HealthRound)
    task = aliased(Task)
    return (
        select(
            task.id.label("task_id"),
            task.due_date.label("due_on"),
            task.title_key.label("title_key"),
        )
        .select_from(target)
        .join(round_, round_.task_id == target.task_id)
        .join(task, task.id == target.task_id)
        .where(
            target.animal_id == Animal.id,
            target.farm_id == Animal.farm_id,
            *_round_still_asks(programme.name, target, round_, task),
        )
        .order_by(case((task.title_key == kind_key, 0), else_=1), task.due_date, task.id)
        .limit(1)
        .lateral("asking")
    )


def _excluding_round(
    programme: CourseProgramme,
    *,
    since: date,
    name: str = "excluding",
    holds_only: bool = False,
) -> LateralFromClause:
    """The latest herd-level round that excluded the animal from ``programme``, if any.

    A round with no animal or purchase batch of its own whose snapshot
    declares the programme (required_components) and holds a
    HealthRoundExclusion for the animal: PENDING, or closed (DONE, VERIFIED
    or SKIPPED) and due on or after ``since`` (this month's catch-up window
    start). A round closes when the last animal it asks is covered or
    excluded (the exclusion itself can close it), and a part-worked round
    can be skipped, so the vet's decision outlives the round's status; the
    bound keeps an old decision from hiding a dose for good. An exclusion
    exists only for a target the round lists (its foreign key is the
    target's), with a reason and an accountable author. Latest by due date,
    then id. ``holds_only`` leaves out the go-live repair's own exclusions
    (REPAIR_REASON_SUFFIX). Correlated to ``Animal``; join it LEFT OUTER ON
    true.
    """
    exclusion = aliased(HealthRoundExclusion)
    round_ = aliased(HealthRound)
    task = aliased(Task)
    holds: list[ColumnElement[bool]] = (
        [~exclusion.reason.endswith(REPAIR_REASON_SUFFIX, autoescape=True)] if holds_only else []
    )
    return (
        select(
            task.id.label("task_id"),
            task.due_date.label("due_on"),
            task.title_key.label("title_key"),
            exclusion.reason.label("reason"),
        )
        .select_from(exclusion)
        .join(
            round_,
            and_(round_.task_id == exclusion.task_id, round_.farm_id == exclusion.farm_id),
        )
        .join(task, and_(task.id == exclusion.task_id, task.farm_id == exclusion.farm_id))
        .where(
            exclusion.animal_id == Animal.id,
            exclusion.farm_id == Animal.farm_id,
            or_(task.status == TaskStatus.PENDING.value, task.due_date >= since),
            task.animal_id.is_(None),
            task.purchase_batch_id.is_(None),
            round_.required_components.contains([programme.name]),
            *holds,
        )
        .order_by(task.due_date.desc(), task.id.desc())
        .limit(1)
        .lateral(name)
    )


def _excluded_columns(
    excluding: LateralFromClause, prefix: str = "excl"
) -> list[ColumnElement[Any]]:
    return [
        excluding.c.task_id.label(f"{prefix}_task_id"),
        excluding.c.due_on.label(f"{prefix}_due_on"),
        excluding.c.title_key.label(f"{prefix}_title_key"),
        excluding.c.reason.label(f"{prefix}_reason"),
    ]


def _excluded(row: Row[Any], programme: str, prefix: str = "excl") -> ExcludedFrom | None:
    """The row's excluding round of ``programme`` (_excluding_round), if any."""
    values = row._mapping
    if values[f"{prefix}_task_id"] is None:
        return None
    return ExcludedFrom(
        task_id=int(values[f"{prefix}_task_id"]),
        month=month_anchor(values[f"{prefix}_due_on"]),
        series=values[f"{prefix}_title_key"] or "manual",
        reason=str(values[f"{prefix}_reason"]),
        programme=programme,
    )


def _sibling_exclusions(
    step: CourseStep, programme: CourseProgramme, day: date, since: date
) -> tuple[list[CourseProgramme], list[ColumnElement[Any]], list[LateralFromClause]]:
    """For a section-1 line, the step's other vaccines, and per vaccine its
    excluding round (_excluding_round) and whether the animal lacks a valid
    dose of it: the kids' round of ``step`` asks an added animal for exactly
    the vaccines it lacks (precredit_course_coverage credits the others)."""
    siblings = [other for other in step.programmes if other.name != programme.name]
    columns: list[ColumnElement[Any]] = []
    laterals: list[LateralFromClause] = []
    for index, sibling in enumerate(siblings):
        lateral = _excluding_round(sibling, since=since, name=f"sibling_excluding_{index}")
        laterals.append(lateral)
        columns.extend(_excluded_columns(lateral, f"sib{index}"))
        columns.append(lacks_valid_dose(sibling, day).label(f"sib{index}_lacks"))
    return siblings, columns, laterals


def _held_back_by(row: Row[Any], siblings: Sequence[CourseProgramme]) -> ExcludedFrom | None:
    """The latest exclusion (due date, then id; course order on a tie) from
    another vaccine of the line's kids' round that the animal lacks, if any:
    added to that round, the animal would be asked for it."""
    values = row._mapping
    held: ExcludedFrom | None = None
    latest: tuple[date, int] | None = None
    for index, sibling in enumerate(siblings):
        prefix = f"sib{index}"
        if not values[f"{prefix}_lacks"] or values[f"{prefix}_task_id"] is None:
            continue
        key = (values[f"{prefix}_due_on"], int(values[f"{prefix}_task_id"]))
        if latest is None or key > latest:
            held, latest = _excluded(row, sibling.name, prefix), key
    return held


def _listed_by(issued: IssuedRound | None) -> ColumnElement[bool]:
    """The animal is on ``issued``'s list (excluded or not)."""
    if issued is None:
        return false()
    return exists().where(
        HealthRoundTarget.task_id == issued.task_id,
        HealthRoundTarget.animal_id == Animal.id,
    )


def _add_to(issued: IssuedRound | None, listed: bool, this_month: date) -> date | None:
    """This month's round, when it is open and an animal not on its list can
    be added to it by hand (an animal already listed cannot be added again)."""
    if issued is None or not issued.pending or listed:
        return None
    return this_month


def _asked_by(row: Row[Any], kind_key: str) -> tuple[date, str | None, int]:
    """The asking round's month, its series (None for the line's own kind of
    kids' round), and its task id."""
    series = None if row.ask_title_key == kind_key else (row.ask_title_key or "manual")
    return month_anchor(row.ask_due_on), series, int(row.ask_task_id)


async def _calendar_occurrence(
    db: AsyncSession,
    farm_id: int,
    day: date,
    *,
    round_month: int,
    round_day: int,
    category: TaskCategory,
    title_key: str,
) -> NextHerdRound:
    """The series' next occurrence: this month's once its day has come
    (cadence.calendar_round_day: the 15th for the December PPR and Goat Pox
    rounds) while the sweep has not issued it yet (it then issues it due that
    day), else the series' next (month, day) after ``day``."""
    if (
        day.month == round_month
        and day.day >= round_day
        and not await _herd_round_occurrence_exists(
            db, farm_id, category=category, title_key=title_key, occurrence=month_anchor(day)
        )
    ):
        return NextHerdRound(day, title_key, next_sweep=True)
    year = day.year if (round_month, round_day) > (day.month, day.day) else day.year + 1
    return NextHerdRound(date(year, round_month, round_day), title_key)


async def _herd_row_exists(db: AsyncSession, farm_id: int, title_key: str, **args: str) -> bool:
    """A herd-level VACCINE row of ``title_key`` (with these title_args), any status."""
    query = select(Task.id).where(
        Task.farm_id == farm_id,
        Task.category == TaskCategory.VACCINE.value,
        Task.animal_id.is_(None),
        Task.purchase_batch_id.is_(None),
        Task.title_key == title_key,
        *(Task.title_args[name].as_string() == value for name, value in args.items()),
    )
    return (await db.execute(query.limit(1))).scalar_one_or_none() is not None


async def _first_round_occurrence(
    db: AsyncSession, farm_id: int, day: date, programme: str
) -> NextHerdRound | None:
    """The farm's next first round of ``programme`` (herd-vaccines-01-cadence:
    cadence._ensure_first_rounds' rule): None once the farm holds its
    15 December round of it (any status) or when the 15 December round comes
    first; today's while today is a first-round session whose round the
    sweep has not issued yet, else the next session's
    (cadence.next_first_round_day)."""
    series_key = WHOLE_HERD_SERIES[programme].round_key
    if series_key is None or await _herd_row_exists(db, farm_id, series_key):
        return None
    key = FIRST_ROUND_KEYS[programme]
    on = next_first_round_day(day, programme)
    if on == day:
        if not await _herd_row_exists(db, farm_id, key, session=day.isoformat()):
            return NextHerdRound(day, key, next_sweep=True)
        on = next_first_round_day(day + timedelta(days=1), programme)
    return None if on is None else NextHerdRound(on, key)


async def next_herd_rounds(
    db: AsyncSession,
    farm_id: int,
    day: date,
    programmes: Sequence[str],
    *,
    first_rounds: bool = True,
) -> dict[str, NextHerdRound]:
    """The next whole-herd round that gives each programme on ``day``.

    The seasonal rounds are cadence._CALENDAR_ROUNDS, each mapped to its one
    programme by its series key (herd_series.series_round_programme: ET from
    the May ET round), on its series day (cadence.calendar_round_day). PPR
    and Goat Pox, before the farm's first 15 December round of each, also
    have its next first round (_first_round_occurrence), which comes first
    unless the 15 December round is nearer; ``first_rounds=False`` leaves
    the first rounds out (the series round alone, for an animal the first
    rounds hold: _on_first_round). A programme no herd round gives is missing
    from the result.
    """
    wanted = set(programmes)
    found: dict[str, NextHerdRound] = {}

    def keep(names: Sequence[str], occurrence: NextHerdRound) -> None:
        for name in names:
            if name not in wanted:
                continue
            current = found.get(name)
            if current is None or (occurrence.on, occurrence.title_key) < (
                current.on,
                current.title_key,
            ):
                found[name] = occurrence

    for round_month, category, title_key, _title_template in _CALENDAR_ROUNDS:
        if category != TaskCategory.VACCINE:
            continue
        programme = series_round_programme(title_key)
        if programme is None or programme not in wanted:
            continue
        keep(
            [programme],
            await _calendar_occurrence(
                db,
                farm_id,
                day,
                round_month=round_month,
                round_day=calendar_round_day(title_key, round_month),
                category=category,
                title_key=title_key,
            ),
        )
    for programme in FIRST_ROUND_KEYS:
        if not first_rounds or programme not in wanted:
            continue
        first = await _first_round_occurrence(db, farm_id, day, programme)
        if first is not None:
            keep([programme], first)
    return found


def _on_first_round(programme: str) -> ColumnElement[bool]:
    """The first rounds hold the animal for ``programme``: no later first
    round lists it (health_rounds.first_round_hold_clause, the cohort's own
    rule: her latest first-round listing is on a round nobody skipped, or a
    person's 'Not eligible' or 'No dose owed' about her dose still stands),
    so its next herd round for the programme is the 15 December one. Never
    for a programme without first rounds."""
    key = FIRST_ROUND_KEYS.get(programme)
    if key is None:
        return literal(False)
    return first_round_hold_clause(FirstRound(programme, key), exclude_task_id=None)


async def missed_by_the_course(
    db: AsyncSession,
    farm_id: int,
    day: date,
    course: Sequence[CourseProgramme],
    *,
    issued: dict[CourseStep, IssuedRound],
    next_rounds: dict[str, NextHerdRound],
    series_rounds: dict[str, NextHerdRound] | None = None,
) -> list[MissedDose]:
    """Section 1, one set-based statement per course programme.

    A first dose no open round asks for (owed_by_another_round_clause) and
    no kids' round will: its date is before this month's catch-up window, or
    it is in this month's window only while this month's kids' round of that
    age is already on the board without asking it (registered after the
    sweep, excluded, or the round skipped or closed), so neither this
    month's round nor next month's takes it.

    Added to a kids' round, an animal is asked for every vaccine of the
    round it lacks, so ``add_to`` is never set for an adult (ahead of the
    vet's call), nor for an animal a round excluded (_excluding_round) from
    the programme or from another vaccine of that kids' round it lacks
    (against that decision). ``excluded`` names the programme's own
    exclusion; else, where it is what withholds ``add_to``, the other
    vaccine's.

    ``next_round`` is the programme's next herd round, except that an
    animal the first rounds hold (_on_first_round) gets the programme's next
    15 December round (``series_rounds``: no later first round lists it);
    its ``excluded`` names the holding decision only inside this month's
    catch-up window (_excluding_round).
    """
    this_month = month_anchor(day)
    next_month = add_months(this_month, 1)
    window_start = cohort_window(this_month)[0]
    found: list[MissedDose] = []
    for programme in course:
        age = programme.first_dose_age_months
        step = _first_dose_step(course, programme)
        this_round = issued.get(step)
        first_dose_on = _months_after(age)
        no_kids_round = or_(
            first_dose_on < window_start,
            and_(_first_dose_due(age, this_month), ~_first_dose_due(age, next_month))
            if this_round is not None
            else false(),
        )
        excluding = _excluding_round(programme, since=window_start)
        siblings, sibling_columns, sibling_laterals = _sibling_exclusions(
            step, programme, day, window_start
        )
        query = (
            select(
                Animal.id,
                Animal.tag_number,
                Animal.current_bucket,
                _dob().label("dob"),
                first_dose_on.label("first_dose_on"),
                _listed_by(this_round).label("listed"),
                _on_first_round(programme.name).label("on_first_round"),
                *_excluded_columns(excluding),
                *sibling_columns,
            )
            .select_from(Animal)
            .outerjoin(excluding, true())
        )
        for lateral in sibling_laterals:
            query = query.outerjoin(lateral, true())
        rows = await db.execute(
            query.where(
                round_eligibility_clause(farm_id),
                _dob().is_not(None),
                no_kids_round,
                lacks_valid_dose(programme, day),
                ~owed_by_another_round_clause(
                    programme.name, exclude_task_id=None, young_stock_only=False, since=None
                ),
            )
        )
        for row in rows.all():
            adult = _is_adult(row.dob, day)
            excluded = _excluded(row, programme.name)
            add_to = (
                None
                if adult or excluded is not None
                else _add_to(this_round, bool(row.listed), this_month)
            )
            if add_to is not None:
                excluded = _held_back_by(row, siblings)
                if excluded is not None:
                    add_to = None
            next_round = next_rounds.get(programme.name)
            if (
                next_round is not None
                and next_round.title_key == FIRST_ROUND_KEYS.get(programme.name)
                and row.on_first_round
            ):
                next_round = (series_rounds or {}).get(programme.name)
            found.append(
                MissedDose(
                    animal_id=int(row.id),
                    tag=str(row.tag_number),
                    bucket=str(row.current_bucket),
                    programme=programme.name,
                    first_dose_on=row.first_dose_on,
                    age_months=_age_months(row.dob, day),
                    adult=adult,
                    next_round=next_round,
                    add_to=add_to,
                    excluded=excluded,
                )
            )
    return found


async def first_doses_due(
    db: AsyncSession,
    farm_id: int,
    day: date,
    course: Sequence[CourseProgramme],
    *,
    issued: dict[CourseStep, IssuedRound],
) -> list[FirstDoseDue]:
    """Section 2, one set-based statement per course programme.

    A first dose due in this or next month's window with no valid dose, and
    the round that asks for it: an open round now (its month), else this
    month's kids' round at the next sweep while it is not on the board yet,
    else next month's. A dose no round asks for or will is section 1's.

    ``excluded`` names a round of the programme that excluded the animal on
    purpose (_excluding_round, from this month's catch-up window start, as
    in the other sections). The asking round is never that round, so the
    line then names a round that still asks for a dose another round held
    back: a kids' round's vet hold while a herd round lists the animal (a
    kid in its last catch-up month, a grower on a round opened before the
    upgrade), or a round that will list it again. The go-live repair's own
    exclusions are no hold (``holds_only``): a kid it left out of a herd
    round for its age is asked for that dose by its kids' round, which is
    right, and the line must not tell anyone to exclude it there too.
    """
    this_month = month_anchor(day)
    next_month = add_months(this_month, 1)
    window_start = cohort_window(this_month)[0]
    found: list[FirstDoseDue] = []
    for programme in course:
        age = programme.first_dose_age_months
        step = _first_dose_step(course, programme)
        this_round = issued.get(step)
        due_this = _first_dose_due(age, this_month)
        due_next = _first_dose_due(age, next_month)
        asking = _asking_round(programme, step.title_key)
        excluding = _excluding_round(programme, since=window_start, holds_only=True)
        still_to_issue = due_next if this_round is not None else or_(due_this, due_next)
        rows = await db.execute(
            select(
                Animal.id,
                Animal.tag_number,
                Animal.current_bucket,
                _dob().label("dob"),
                _months_after(age).label("first_dose_on"),
                asking.c.task_id.label("ask_task_id"),
                asking.c.due_on.label("ask_due_on"),
                asking.c.title_key.label("ask_title_key"),
                *_excluded_columns(excluding),
            )
            .select_from(Animal)
            .outerjoin(asking, true())
            .outerjoin(excluding, true())
            .where(
                round_eligibility_clause(farm_id),
                or_(due_this, due_next),
                lacks_valid_dose(programme, day),
                or_(asking.c.task_id.is_not(None), still_to_issue),
            )
        )
        for row in rows.all():
            series: str | None = None
            asked_by: int | None = None
            if row.ask_task_id is not None:
                round_month, series, asked_by = _asked_by(row, step.title_key)
            elif this_round is None and _in_window(row.first_dose_on, this_month):
                round_month = this_month
            else:
                round_month = next_month
            found.append(
                FirstDoseDue(
                    animal_id=int(row.id),
                    tag=str(row.tag_number),
                    bucket=str(row.current_bucket),
                    programme=programme.name,
                    first_dose_on=row.first_dose_on,
                    age_months=_age_months(row.dob, day),
                    round_month=round_month,
                    series=series,
                    asked_by=asked_by,
                    excluded=_excluded(row, programme.name),
                )
            )
    return found


async def boosters_due(
    db: AsyncSession,
    farm_id: int,
    day: date,
    course: Sequence[CourseProgramme],
    *,
    issued: dict[CourseStep, IssuedRound],
    next_rounds: dict[str, NextHerdRound],
) -> list[BoosterDue]:
    """Section 3, one set-based statement per boosted course programme.

    _booster_due holds only for an animal whose course is unboosted (hfu-08:
    its valid doses less than 14 days apart are one dose), so the join on
    that course's first valid dose (course_first_dose) yields one row per
    animal, with the course's booster date (course_booster_date). The round is the open
    round asking for the booster now, else this month's booster round at the
    next sweep while it is not on the board yet, else next month's when the
    booster date is in its window; otherwise none (``round_month`` None),
    and ``add_to`` names this month's open booster round unless a round of
    the programme excluded the animal (_excluding_round). A booster round
    asks only its own programme, so no other vaccine's exclusion bears on it.
    """
    this_month = month_anchor(day)
    next_month = add_months(this_month, 1)
    window_start = cohort_window(this_month)[0]
    found: list[BoosterDue] = []
    for programme in course:
        if not programme.booster_days:
            continue
        step = _booster_step(programme)
        this_round = issued.get(step)
        asking = _asking_round(programme, step.title_key)
        excluding = _excluding_round(programme, since=window_start)
        rows = await db.execute(
            select(
                Animal.id,
                Animal.tag_number,
                Animal.current_bucket,
                _dob().label("dob"),
                HealthEvent.date.label("dose_on"),
                course_booster_date(HealthEvent.date, programme, day).label("booster_on"),
                asking.c.task_id.label("ask_task_id"),
                asking.c.due_on.label("ask_due_on"),
                asking.c.title_key.label("ask_title_key"),
                _listed_by(this_round).label("listed"),
                *_excluded_columns(excluding),
            )
            .select_from(Animal)
            .join(HealthEvent, course_first_dose(HealthEvent, programme, day))
            .outerjoin(asking, true())
            .outerjoin(excluding, true())
            .where(
                round_eligibility_clause(farm_id),
                live_health_event(),
                or_(
                    _booster_due(programme, this_month, day),
                    _booster_due(programme, next_month, day),
                ),
            )
        )
        for row in rows.all():
            round_month: date | None
            series: str | None = None
            asked_by: int | None = None
            next_round: NextHerdRound | None = None
            add_to: date | None = None
            excluded = _excluded(row, programme.name)
            if row.ask_task_id is not None:
                round_month, series, asked_by = _asked_by(row, step.title_key)
            elif this_round is None and _in_window(row.booster_on, this_month):
                round_month = this_month
            elif _in_window(row.booster_on, next_month):
                round_month = next_month
            else:
                round_month = None
                next_round = next_rounds.get(programme.name)
                if excluded is None:
                    add_to = _add_to(this_round, bool(row.listed), this_month)
            found.append(
                BoosterDue(
                    animal_id=int(row.id),
                    tag=str(row.tag_number),
                    bucket=str(row.current_bucket),
                    programme=programme.name,
                    dose_on=row.dose_on,
                    booster_on=row.booster_on,
                    round_month=round_month,
                    age_months=_age_months_or_none(row.dob, day),
                    adult=_is_adult(row.dob, day),
                    series=series,
                    asked_by=asked_by,
                    next_round=next_round,
                    add_to=add_to,
                    excluded=excluded,
                )
            )
    return found


async def past_boosters(
    db: AsyncSession,
    farm_id: int,
    day: date,
    course: Sequence[CourseProgramme],
    *,
    next_rounds: dict[str, NextHerdRound],
) -> list[PastBooster]:
    """Section 4, one set-based statement per boosted course programme.

    The animal's unboosted course of the programme (its first valid dose and
    no valid dose 14 or more days after it, as in _booster_due) has its
    booster date (course_booster_date) before this month's catch-up window,
    and no open round still asks the animal for the programme
    (owed_by_another_round_clause). Every later month's window starts later
    still, so no booster round will ever list it: its first ask is the next
    whole-herd round of the programme. A booster date in this or next
    month's window is section 3's.
    """
    window_start = cohort_window(month_anchor(day))[0]
    found: list[PastBooster] = []
    for programme in course:
        if not programme.booster_days:
            continue
        excluding = _excluding_round(programme, since=window_start)
        booster_on = course_booster_date(HealthEvent.date, programme, day)
        rows = await db.execute(
            select(
                Animal.id,
                Animal.tag_number,
                Animal.current_bucket,
                _dob().label("dob"),
                HealthEvent.date.label("dose_on"),
                booster_on.label("booster_on"),
                *_excluded_columns(excluding),
            )
            .select_from(Animal)
            .join(HealthEvent, course_first_dose(HealthEvent, programme, day))
            .outerjoin(excluding, true())
            .where(
                round_eligibility_clause(farm_id),
                live_health_event(),
                course_unboosted(HealthEvent, programme, day),
                booster_on < window_start,
                ~owed_by_another_round_clause(
                    programme.name, exclude_task_id=None, young_stock_only=False, since=None
                ),
            )
        )
        found.extend(
            PastBooster(
                animal_id=int(row.id),
                tag=str(row.tag_number),
                bucket=str(row.current_bucket),
                programme=programme.name,
                dose_on=row.dose_on,
                booster_on=row.booster_on,
                age_months=_age_months_or_none(row.dob, day),
                adult=_is_adult(row.dob, day),
                next_round=next_rounds.get(programme.name),
                excluded=_excluded(row, programme.name),
            )
            for row in rows.all()
        )
    return found


def _by_animal[T: (MissedDose, FirstDoseDue, BoosterDue, PastBooster)](
    items: Sequence[T], course: Sequence[CourseProgramme]
) -> tuple[T, ...]:
    """Each animal's lines together, in tag order, its programmes in course order."""
    order = {programme.name: index for index, programme in enumerate(course)}
    return tuple(sorted(items, key=lambda item: (item.tag, item.animal_id, order[item.programme])))


def _growers_first(items: tuple[MissedDose, ...]) -> tuple[MissedDose, ...]:
    """Section 1's lines with the adults' after the growers' (a stable sort)."""
    return tuple(sorted(items, key=lambda item: item.adult))


async def farm_gaps(
    db: AsyncSession, farm_id: int, day: date, course: Sequence[CourseProgramme]
) -> FarmGaps:
    # The farm's early courses (hfu-08 verification round 1): the report
    # reads a dose below the valid window as the schedule page does.
    course = await with_early_courses(db, farm_id, course)
    issued = await issued_rounds(db, farm_id, day, course)
    names = [p.name for p in course]
    next_rounds = await next_herd_rounds(db, farm_id, day, names)
    series_rounds = await next_herd_rounds(db, farm_id, day, names, first_rounds=False)
    missed = await missed_by_the_course(
        db,
        farm_id,
        day,
        course,
        issued=issued,
        next_rounds=next_rounds,
        series_rounds=series_rounds,
    )
    first_doses = await first_doses_due(db, farm_id, day, course, issued=issued)
    boosters = await boosters_due(db, farm_id, day, course, issued=issued, next_rounds=next_rounds)
    past = await past_boosters(db, farm_id, day, course, next_rounds=next_rounds)
    return FarmGaps(
        farm_id=farm_id,
        day=day,
        missed=_growers_first(_by_animal(missed, course)),
        first_doses=_by_animal(first_doses, course),
        boosters=_by_animal(boosters, course),
        past_boosters=_by_animal(past, course),
    )


def _q(value: str) -> str:
    """A double-quoted value (tags and programme names may hold spaces)."""
    return json.dumps(value, ensure_ascii=False)


def _animal(tag: str, bucket: str, programme: str) -> str:
    return f"tag={_q(tag)} bucket={bucket} programme={_q(programme)}"


def _unasked(next_round: NextHerdRound | None, add_to: date | None) -> str:
    """What can still ask for a dose no round asks for: the next herd round
    that gives it and, while it is open, this month's round to add it to."""
    if next_round is None:
        text = " next_herd_round=none"
    else:
        text = f" next_herd_round={next_round.on.isoformat()} series={next_round.title_key}"
        if next_round.next_sweep:
            text += " next_sweep=True"
    if add_to is not None:
        text += f" add_to={_q(_month_label(add_to))}"
    return text


def _round(round_month: date, series: str | None) -> str:
    text = f" round={_q(_month_label(round_month))}"
    return text if series is None else f"{text} series={series}"


def _excluded_text(excluded: ExcludedFrom | None, programme: str) -> str:
    """The round that excluded the animal on purpose, its series and why;
    and the vaccine, when it is not the line's ``programme``. The series has
    its own key: ``series=`` on the same line is the next herd round's or
    the asking round's."""
    if excluded is None:
        return ""
    text = (
        f" excluded_from={_q(_month_label(excluded.month))} "
        f"excluded_series={excluded.series} excluded_reason={_q(excluded.reason)}"
    )
    if excluded.programme != programme:
        text += f" excluded_vaccine={_q(excluded.programme)}"
    return text


def _age_flag(adult: bool, age_months: int | None) -> str:
    if adult:
        return " adult"
    return " age_unknown" if age_months is None else ""


def _adult_animals(items: Sequence[MissedDose | PastBooster]) -> int:
    return len({item.animal_id for item in items if item.adult})


def _adult_doses(items: Sequence[PastBooster]) -> int:
    """Section 4 counts doses (one line per animal and vaccine), so its
    header counts the adults' doses, not the adults."""
    return sum(1 for item in items if item.adult)


def _adult_doses_line(items: Sequence[PastBooster]) -> str | None:
    """Section 4's one line for the adults' doses, counted by programme."""
    adults = [item for item in items if item.adult]
    if not adults:
        return None
    counts = Counter(item.programme for item in adults)
    order = {name: index for index, name in enumerate(YOUNG_STOCK_COURSE_PROGRAMMES)}
    by_programme = ", ".join(
        f"{name}: {counts[name]}"
        for name in sorted(counts, key=lambda name: (order.get(name, len(order)), name))
    )
    return (
        f"    adults: {_adult_animals(adults)} ({by_programme}), not listed: their only "
        "recorded dose is most likely their first in the app; an unboosted course is "
        "boosted at every age, so they get the booster too (docs/clinical-signoff.md, Q2)"
    )


def lines(gaps: FarmGaps) -> list[str]:
    """The printed report of one farm."""
    out = [
        f"farm={gaps.farm_id} farm_date={gaps.day.isoformat()} "
        f"this_month={_q(_month_label(gaps.this_month))} "
        f"next_month={_q(_month_label(gaps.next_month))} "
        f"catch_up_from={gaps.catch_up_from.isoformat()}",
        f"  {SECTION_MISSED}: {len(gaps.missed)} (adults: {_adult_animals(gaps.missed)})",
    ]
    out.extend(
        f"    {_animal(missed.tag, missed.bucket, missed.programme)} "
        f"first_dose={missed.first_dose_on.isoformat()} age_months={missed.age_months}"
        f"{_unasked(missed.next_round, missed.add_to)}"
        f"{_excluded_text(missed.excluded, missed.programme)}"
        f"{_age_flag(missed.adult, missed.age_months)}"
        for missed in gaps.missed
    )
    out.append(f"  {SECTION_FIRST_DOSES}: {len(gaps.first_doses)}")
    out.extend(
        f"    {_animal(due.tag, due.bucket, due.programme)} "
        f"first_dose={due.first_dose_on.isoformat()} age_months={due.age_months}"
        f"{_round(due.round_month, due.series)}"
        f"{_excluded_text(due.excluded, due.programme)}"
        for due in gaps.first_doses
    )
    out.append(f"  {SECTION_BOOSTERS}: {len(gaps.boosters)}")
    for booster in gaps.boosters:
        age = "unknown" if booster.age_months is None else str(booster.age_months)
        line = (
            f"    {_animal(booster.tag, booster.bucket, booster.programme)} "
            f"dose={booster.dose_on.isoformat()} booster={booster.booster_on.isoformat()} "
            f"age_months={age}"
        )
        if booster.round_month is None:
            line += f" round=none{_unasked(booster.next_round, booster.add_to)}"
        else:
            line += _round(booster.round_month, booster.series)
        line += _excluded_text(booster.excluded, booster.programme)
        line += _age_flag(booster.adult, booster.age_months)
        out.append(line)
    out.append(
        f"  {SECTION_PAST_BOOSTERS}: {len(gaps.past_boosters)} "
        f"(adult doses: {_adult_doses(gaps.past_boosters)})"
    )
    for past in gaps.past_boosters:
        if past.adult:
            continue
        age = "unknown" if past.age_months is None else str(past.age_months)
        out.append(
            f"    {_animal(past.tag, past.bucket, past.programme)} "
            f"dose={past.dose_on.isoformat()} booster={past.booster_on.isoformat()} "
            f"age_months={age}{_unasked(past.next_round, None)}"
            f"{_excluded_text(past.excluded, past.programme)}"
            f"{_age_flag(past.adult, past.age_months)}"
        )
    adults_line = _adult_doses_line(gaps.past_boosters)
    if adults_line is not None:
        out.append(adults_line)
    return out


async def report(
    sessions: async_sessionmaker[AsyncSession],
    *,
    farm_ids: list[int] | None = None,
    as_of: date | None = None,
    emit: Callable[[str], None] = print,
    reported: list[FarmGaps] | None = None,
    listed: list[int] | None = None,
) -> list[FarmGaps]:
    """Report every farm in ``farm_ids`` (every farm when ``None``).

    Each farm is read in its own REPEATABLE READ, READ ONLY transaction (one
    snapshot for all its sections) on its business date (``as_of`` pins that
    date for every farm instead). A requested farm id that does not exist is
    reported as such. ``reported``, when given, receives each farm's report
    as soon as it is printed, and ``listed`` the ids of the farms to report
    once the farm listing has finished (main() says how far a failed run
    got).
    """
    async with sessions() as db:
        await _read_only(db)
        course = await load_course(db)
        query = select(Farm.id, Farm.timezone).order_by(Farm.id)
        if farm_ids is not None:
            query = query.where(Farm.id.in_(farm_ids))
        farms = [(int(farm_id), str(zone)) for farm_id, zone in (await db.execute(query)).all()]
        await db.rollback()
    if listed is not None:
        listed.extend(farm_id for farm_id, _zone in farms)
    for missing in sorted(set(farm_ids or ()) - {farm_id for farm_id, _zone in farms}):
        emit(f"farm={missing} not found")
    reports: list[FarmGaps] = []
    for farm_id, zone in farms:
        async with sessions() as db:
            await _read_only(db)
            gaps = await farm_gaps(db, farm_id, as_of or today(zone), course)
            await db.rollback()
        reports.append(gaps)
        for line in lines(gaps):
            emit(line)
        if reported is not None:
            reported.append(gaps)
    return reports


async def _run(
    *,
    farm_ids: list[int] | None,
    reported: list[FarmGaps] | None = None,
    listed: list[int] | None = None,
) -> list[FarmGaps]:
    engine = _engine_for(get_migration_settings())
    sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        return await report(sessions, farm_ids=farm_ids, reported=reported, listed=listed)
    finally:
        await engine.dispose()


def _farm_id(value: str) -> int:
    """A farm id as the database stores it: a positive int4."""
    try:
        farm_id = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid farm id: {value!r}") from None
    if not 1 <= farm_id <= _MAX_INT4:
        raise argparse.ArgumentTypeError(f"farm id must be between 1 and {_MAX_INT4}: {value}")
    return farm_id


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "List the vaccinations the duty board will miss or repeat after go-live: "
            "growers past the kids' catch-up with no recorded dose, first doses due this "
            "or next month and the round that asks, lone doses due a booster, and lone "
            "doses past the booster rounds (read-only)."
        )
    )
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "--farm-id",
        type=_farm_id,
        action="append",
        dest="farm_ids",
        metavar="ID",
        help="report this farm (repeatable)",
    )
    scope.add_argument("--all-farms", action="store_true", help="report every farm")
    return parser.parse_args(argv)


def _excluded_lines(reports: Sequence[FarmGaps]) -> int:
    """The printed lines that name an excluding round (excluded_from=)."""
    printed: list[MissedDose | FirstDoseDue | BoosterDue | PastBooster] = []
    for gaps in reports:
        printed.extend(gaps.missed)
        printed.extend(gaps.first_doses)
        printed.extend(gaps.boosters)
        printed.extend(past for past in gaps.past_boosters if not past.adult)
    return sum(1 for item in printed if item.excluded is not None)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    reported: list[FarmGaps] = []
    listed: list[int] = []
    try:
        reports = asyncio.run(_run(farm_ids=args.farm_ids, reported=reported, listed=listed))
    except _RUN_ERRORS as exc:
        if reported:
            print(
                f"Vaccination gap report stopped after {len(reported)} farm(s): {exc}; "
                "nothing was written; run it again",
                file=sys.stderr,
            )
        elif listed:
            # The farms were listed, and the first farm's read failed.
            print(
                f"Vaccination gap report stopped before the first farm's report: {exc}; "
                "nothing was written; run it again",
                file=sys.stderr,
            )
        else:
            print(f"Vaccination gap report did not start: {exc}", file=sys.stderr)
        return 2
    missed = sum(len(gaps.missed) for gaps in reports)
    first_doses = sum(len(gaps.first_doses) for gaps in reports)
    boosters = sum(len(gaps.boosters) for gaps in reports)
    past = sum(len(gaps.past_boosters) for gaps in reports)
    unasked = sum(1 for gaps in reports for b in gaps.boosters if b.round_month is None)
    # An animal with no birth date may be an adult: it is counted as one.
    adults = sum(
        1
        for gaps in reports
        for b in gaps.boosters
        if (b.adult or b.age_months is None) and b.round_month is not None
    )
    past_adults = sum(1 for gaps in reports for p in gaps.past_boosters if p.adult)
    excluded = _excluded_lines(reports)
    print(
        f"Vaccination gap report (read-only): farms={len(reports)} missed={missed} "
        f"first_doses_due={first_doses} boosters_due={boosters} adult_boosters={adults} "
        f"past_boosters={past}"
    )
    if missed:
        print(
            f"{missed} first dose(s) no round asks for and no kids' round will: for each, "
            "record a dose already given with its real date, or vaccinate it as the vet "
            "advises. A grower's or kid's line with add_to= can instead be added, with a "
            "reason, to the kids' first-vaccinations round add_to= names (its recorded doses "
            "are credited); that round then asks it for every vaccine of the round it has no "
            "record of, not only this one. A line marked adult waits for its next_herd_round "
            "unless the vet says otherwise. Otherwise the next herd round shown is its first "
            "ask.",
            file=sys.stderr,
        )
    if excluded:
        print(
            f"{excluded} line(s) with excluded_from=: a round of that vaccine (still open, or "
            "closed and due on or after catch_up_from) left the animal out on purpose "
            "(excluded_series= is that round's series, excluded_reason= says why; "
            "excluded_vaccine= names the vaccine when it is another one the kids' round would "
            "also ask). It stays as it is unless the vet says otherwise: do not add it to "
            "another round. On a line with round= (not round=none), that round still asks: "
            "ask the vet before the crew works it, and if the hold stands, exclude the animal "
            "from that round too with the same reason (an exclusion leaves it out of every "
            "vaccine that round asks: first record through the round any other the vet still "
            "wants given). A reason "
            "ending 'repair, approved by the farm owner)' was recorded by the go-live repair, "
            "not by the vet (section 2 never shows one).",
            file=sys.stderr,
        )
    if first_doses:
        print(
            f"{first_doses} first dose(s) an open round asks for or this or next month's "
            "kids' round will (round=): record any dose given before the app, with its "
            "real date, before the crew works the round, or the animal is vaccinated again.",
            file=sys.stderr,
        )
    if unasked:
        print(
            f"{unasked} booster(s) no round asks for and no booster round will (round=none): "
            "add the animal with a reason to this month's booster round (add_to= names it "
            "while it is open; a line with excluded_from= has none), or give the booster as "
            "the vet advises and record it. Otherwise the next herd round shown is its first "
            "ask.",
            file=sys.stderr,
        )
    if adults:
        print(
            f"{adults} adult(s) in a booster round (an animal with no birth date counted as "
            "one, age_unknown): their only recorded dose is most likely their first in the "
            "app. Record a known earlier dose with its real date, or the booster round asks "
            "for a second dose (docs/clinical-signoff.md, Q2).",
            file=sys.stderr,
        )
    if past:
        advice = (
            f"{past} single dose(s) past the booster rounds (section 4): the booster date is "
            "before this month's catch-up window, so no booster round will ask for it and "
            "the next herd round shown is its first ask. Give the booster now (one dose "
            "alone does not protect), except to a doe within 14 days of kidding, before or "
            "after it, and record it when given."
        )
        if past_adults:
            advice += (
                f" Adults' doses among them: {past_adults}, counted but not listed "
                "(docs/clinical-signoff.md, Q2)."
            )
        print(advice, file=sys.stderr)
    print("Nothing was written.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
