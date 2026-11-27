#!/usr/bin/env python3
"""Read-only go-live report of the vaccinations the duty board will miss or repeat.

The young-stock course (services/young_stock.py) puts farm-born kids' first
doses and every lone dose's booster on the duty board as monthly kids' and
booster rounds. It decides who they list from the doses recorded in the app,
so on a farm that has just started keeping health records it can, through no
fault of the rules themselves:

1. **Miss a grower.** A kids' round takes an animal up to
   ``COHORT_CATCH_UP_DAYS`` (120) after its first-dose date. A grower already
   past that when records begin, with no recorded dose, is in no kids' round:
   its next ask is the next whole-herd round of the vaccine (ET on 1 May, FMD
   on 1 March or 1 September, Goat Pox on 1 November, PPR on the farm's PPR
   anniversary). A male born on 10 February 2026 with no ET dose (4-month date
   10 June) is past November 2026's window (from 4 July) and would get no ET
   until the 1 May 2027 ET + HS round, on the finisher ration all the while.
2. **Repeat a dose given off-app.** The first sweep's kids' rounds list every
   grower up to about 7 months old with no recorded valid dose, including
   those vaccinated before records began.
3. **Boost adults.** A booster round lists any animal with exactly one valid
   dose of FMD, Goat Pox or ET, of any age, so the first dose recorded in the
   app (the September FMD round, say) puts every adult in a booster round
   (docs/clinical-signoff.md, Q2).

This script lists each case per farm, in three sections, using the course's
own rule expressions (so it can never disagree with the sweep):

1. **Missed by the kids' course.** ACTIVE, round-eligible animals
   (round_eligibility_clause: batch quarantine arrivals follow their
   protocol) with a known birth date, no valid dose of a course programme
   (lacks_valid_dose) and no open round still asking for it
   (owed_by_another_round_clause), whose first-dose date either falls before
   this month's catch-up window or falls in this month's window only while
   this month's kids' round of that age is already on the board without
   them. The sweep fixes a round's list when it issues it, and nothing adds
   to it later, so a kid registered after the sweep, excluded from the
   round, or left in a round that was skipped or closed is asked by no
   kids' round either. Each line names the next whole-herd round that gives
   the programme: the cadence calendar's next occurrence
   (cadence._CALENDAR_ROUNDS), this month's when the sweep has not issued it
   yet, or the farm's next PPR anniversary; ``add_to`` names this month's
   kids' round of that age while it is open and does not list the animal.
2. **The next sweep's kids' rounds will list.** First doses due in this or
   next month's window with no valid dose recorded, and the round that asks
   for them (``round``): the open round that asks now (``series`` when it is
   not a kids' round), else this month's kids' round while the sweep has not
   issued it yet, else next month's. Record any dose given off-app first,
   with its real date, or the round asks for it again.
3. **Booster rounds this month or next.** Animals with exactly one valid dose
   whose booster date falls in this or next month's window (_booster_due),
   and the round that asks or will ask for the booster, by the same rule as
   section 2. ``round=none`` when none will: the booster date is in this
   month's window only and this month's booster round, already issued, does
   not ask for it (the dose was recorded after the sweep, say); the line
   then names the next herd round and, while it is open, this month's
   booster round to add the animal to (``add_to``). An animal older than
   12 months is flagged ``adult``.

What to do with each line is in docs/field-workflows.md ("Going live with
health records"); run it after the hfu-05 repair
(``scripts/repair_round_quarantine_targets.py``) and after the first cadence
sweep of the upgraded release. Dates are each farm's business date.

It never writes: every connection opens with ``default_transaction_read_only``
and every transaction is ``READ ONLY``, so it can also run against a replica.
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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Row, and_, case, exists, false, or_, select, text, true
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
    HealthRoundTarget,
    Task,
    TaskCategory,
    TaskStatus,
)

# The cadence calendar and the course's own rule expressions, reused so the
# report reads exactly what the sweep decides by (no second month table).
from app.services.cadence import (  # noqa: E402
    _CALENDAR_ROUNDS,
    _INTERVAL_FORWARD_DEDUPE_DAYS,
    _PPR_TITLE_KEY,
    _PPR_TITLE_TEMPLATE,
    _herd_round_occurrence_exists,
)
from app.services.health import template_names_for_task  # noqa: E402
from app.services.health_rounds import (  # noqa: E402
    _round_still_asks,
    owed_by_another_round_clause,
    round_eligibility_clause,
)
from app.services.young_stock import (  # noqa: E402
    MONTH_NAMES,
    CourseProgramme,
    CourseStep,
    _booster_due,
    _dob,
    _first_dose_due,
    _months_after,
    _valid_dose,
    booster_date,
    cohort_window,
    course_steps,
    lacks_valid_dose,
    load_course,
    month_anchor,
    young_stock_round_identity,
)
from app.utils import add_months, today  # noqa: E402

# Section 3 flags an animal older than this as an adult: its lone recorded
# dose is most likely its first in the app, not its first ever.
ADULT_AGE_MONTHS = 12

SECTION_MISSED = "1. Missed by the kids' course"
SECTION_FIRST_DOSES = "2. The next sweep's kids' rounds will list"
SECTION_BOOSTERS = "3. Booster rounds this month or next"


@dataclass(frozen=True)
class NextHerdRound:
    """The next whole-herd round that gives a programme."""

    on: date
    title_key: str
    # This month's occurrence (or the PPR anniversary) is due and not issued
    # yet: the next cadence sweep issues it, due that day.
    next_sweep: bool = False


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
    # reason asks for the dose (its recorded doses are credited).
    add_to: date | None = None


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


@dataclass(frozen=True)
class BoosterDue:
    """Section 3: a lone valid dose whose booster date is in this or next
    month's window, and the round that asks or will ask for the booster.

    ``round_month`` is None when no round will: the booster date is in this
    month's window only, this month's booster round is already on the board
    and does not ask for it (the dose was recorded after the sweep, say), and
    no other open round does. ``next_round`` and ``add_to`` then say what can.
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


@dataclass(frozen=True)
class FarmGaps:
    """One farm's report on its business date ``day``."""

    farm_id: int
    day: date
    missed: tuple[MissedDose, ...]
    first_doses: tuple[FirstDoseDue, ...]
    boosters: tuple[BoosterDue, ...]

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
    """Make the session's transaction READ ONLY before its first query."""
    await db.execute(text("SET TRANSACTION READ ONLY"))


def _age_months(dob: date, day: date) -> int:
    """Whole months from ``dob`` to ``day`` (month-end clamped, like add_months)."""
    months = (day.year - dob.year) * 12 + day.month - dob.month
    if months > 0 and add_months(dob, months) > day:
        months -= 1
    return max(months, 0)


def _is_adult(dob: date | None, day: date) -> bool:
    return dob is not None and add_months(dob, ADULT_AGE_MONTHS) < day


def _month_label(anchor: date) -> str:
    return f"{MONTH_NAMES[anchor.month - 1]} {anchor.year}"


def _in_window(due_on: date, anchor: date) -> bool:
    """``due_on`` is in the cohort window of ``anchor``'s month's rounds."""
    window_start, window_end = cohort_window(anchor)
    return window_start <= due_on <= window_end


def _programmes_of(title: str, category: TaskCategory) -> tuple[str, ...]:
    """The programmes a cadence round with this title asks for, exactly as
    its snapshot declares them (programme_components_for_task)."""
    return template_names_for_task(title, category.value)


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
        .lateral()
    )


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
    category: TaskCategory,
    title_key: str,
) -> NextHerdRound:
    """The series' next occurrence: this month's while the sweep has not
    issued it yet (it then issues it due that day), else the next 1st of
    the series' month after this month."""
    if day.month == round_month and not await _herd_round_occurrence_exists(
        db, farm_id, category=category, title_key=title_key, occurrence=month_anchor(day)
    ):
        return NextHerdRound(day, title_key, next_sweep=True)
    year = day.year if round_month > day.month else day.year + 1
    return NextHerdRound(date(year, round_month, 1), title_key)


async def _ppr_occurrence(db: AsyncSession, farm_id: int, day: date) -> NextHerdRound:
    """The farm's next annual PPR round, by cadence._ensure_ppr_round's rule:
    12 calendar months after the latest PPR round (any status), or the next
    sweep when there is none or that anniversary has come."""
    latest_due = (
        await db.execute(
            select(Task.due_date)
            .where(
                Task.farm_id == farm_id,
                Task.category == TaskCategory.VACCINE.value,
                Task.title_key == _PPR_TITLE_KEY,
                Task.due_date <= day + timedelta(days=_INTERVAL_FORWARD_DEDUPE_DAYS),
            )
            .order_by(Task.due_date.desc(), Task.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest_due is not None and add_months(latest_due, 12) > day:
        return NextHerdRound(add_months(latest_due, 12), _PPR_TITLE_KEY)
    return NextHerdRound(day, _PPR_TITLE_KEY, next_sweep=True)


async def next_herd_rounds(
    db: AsyncSession, farm_id: int, day: date, programmes: Sequence[str]
) -> dict[str, NextHerdRound]:
    """The next whole-herd round that gives each programme on ``day``.

    The seasonal rounds are cadence._CALENDAR_ROUNDS, each mapped to its
    programmes by its own title (so ET comes from the ET + HS round); PPR
    is the farm's anniversary round. A programme no herd round gives is
    missing from the result.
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

    for round_month, category, title_key, title_template in _CALENDAR_ROUNDS:
        if category != TaskCategory.VACCINE:
            continue
        title = title_template.format(month=MONTH_NAMES[round_month - 1], year=day.year)
        names = [name for name in _programmes_of(title, category) if name in wanted]
        if not names:
            continue
        keep(
            names,
            await _calendar_occurrence(
                db, farm_id, day, round_month=round_month, category=category, title_key=title_key
            ),
        )
    ppr_names = [
        name
        for name in _programmes_of(_PPR_TITLE_TEMPLATE.format(year=day.year), TaskCategory.VACCINE)
        if name in wanted
    ]
    if ppr_names:
        keep(ppr_names, await _ppr_occurrence(db, farm_id, day))
    return found


async def missed_by_the_course(
    db: AsyncSession,
    farm_id: int,
    day: date,
    course: Sequence[CourseProgramme],
    *,
    issued: dict[CourseStep, IssuedRound],
    next_rounds: dict[str, NextHerdRound],
) -> list[MissedDose]:
    """Section 1, one set-based statement per course programme.

    A first dose no open round asks for (owed_by_another_round_clause) and
    no kids' round will: its date is before this month's catch-up window, or
    it is in this month's window only while this month's kids' round of that
    age is already on the board without asking it (registered after the
    sweep, excluded, or the round skipped or closed), so neither this
    month's round nor next month's takes it.
    """
    this_month = month_anchor(day)
    next_month = add_months(this_month, 1)
    window_start = cohort_window(this_month)[0]
    found: list[MissedDose] = []
    for programme in course:
        age = programme.first_dose_age_months
        this_round = issued.get(_first_dose_step(course, programme))
        first_dose_on = _months_after(age)
        no_kids_round = or_(
            first_dose_on < window_start,
            and_(_first_dose_due(age, this_month), ~_first_dose_due(age, next_month))
            if this_round is not None
            else false(),
        )
        rows = await db.execute(
            select(
                Animal.id,
                Animal.tag_number,
                Animal.current_bucket,
                _dob().label("dob"),
                first_dose_on.label("first_dose_on"),
                _listed_by(this_round).label("listed"),
            ).where(
                round_eligibility_clause(farm_id),
                _dob().is_not(None),
                no_kids_round,
                lacks_valid_dose(programme, day),
                ~owed_by_another_round_clause(
                    programme.name, exclude_task_id=None, young_stock_only=False, since=None
                ),
            )
        )
        found.extend(
            MissedDose(
                animal_id=int(row.id),
                tag=str(row.tag_number),
                bucket=str(row.current_bucket),
                programme=programme.name,
                first_dose_on=row.first_dose_on,
                age_months=_age_months(row.dob, day),
                adult=_is_adult(row.dob, day),
                next_round=next_rounds.get(programme.name),
                add_to=_add_to(this_round, bool(row.listed), this_month),
            )
            for row in rows.all()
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
    """
    this_month = month_anchor(day)
    next_month = add_months(this_month, 1)
    found: list[FirstDoseDue] = []
    for programme in course:
        age = programme.first_dose_age_months
        step = _first_dose_step(course, programme)
        this_round = issued.get(step)
        due_this = _first_dose_due(age, this_month)
        due_next = _first_dose_due(age, next_month)
        asking = _asking_round(programme, step.title_key)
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
            )
            .select_from(Animal)
            .outerjoin(asking, true())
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

    _booster_due holds only for an animal with exactly one valid dose, so
    the join on that dose yields one row per animal. The round is the open
    round asking for the booster now, else this month's booster round at the
    next sweep while it is not on the board yet, else next month's when the
    booster date is in its window; otherwise none (``round_month`` None).
    """
    this_month = month_anchor(day)
    next_month = add_months(this_month, 1)
    found: list[BoosterDue] = []
    for programme in course:
        if not programme.booster_days:
            continue
        step = _booster_step(programme)
        this_round = issued.get(step)
        asking = _asking_round(programme, step.title_key)
        rows = await db.execute(
            select(
                Animal.id,
                Animal.tag_number,
                Animal.current_bucket,
                _dob().label("dob"),
                HealthEvent.date.label("dose_on"),
                booster_date(HealthEvent, programme).label("booster_on"),
                asking.c.task_id.label("ask_task_id"),
                asking.c.due_on.label("ask_due_on"),
                asking.c.title_key.label("ask_title_key"),
                _listed_by(this_round).label("listed"),
            )
            .select_from(Animal)
            .join(HealthEvent, _valid_dose(HealthEvent, programme, day))
            .outerjoin(asking, true())
            .where(
                round_eligibility_clause(farm_id),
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
            if row.ask_task_id is not None:
                round_month, series, asked_by = _asked_by(row, step.title_key)
            elif this_round is None and _in_window(row.booster_on, this_month):
                round_month = this_month
            elif _in_window(row.booster_on, next_month):
                round_month = next_month
            else:
                round_month = None
                next_round = next_rounds.get(programme.name)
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
                    age_months=_age_months(row.dob, day) if row.dob is not None else None,
                    adult=_is_adult(row.dob, day),
                    series=series,
                    asked_by=asked_by,
                    next_round=next_round,
                    add_to=add_to,
                )
            )
    return found


def _by_animal[T: (MissedDose, FirstDoseDue, BoosterDue)](
    items: Sequence[T], course: Sequence[CourseProgramme]
) -> tuple[T, ...]:
    """Each animal's lines together, in tag order, its programmes in course order."""
    order = {programme.name: index for index, programme in enumerate(course)}
    return tuple(sorted(items, key=lambda item: (item.tag, item.animal_id, order[item.programme])))


async def farm_gaps(
    db: AsyncSession, farm_id: int, day: date, course: Sequence[CourseProgramme]
) -> FarmGaps:
    issued = await issued_rounds(db, farm_id, day, course)
    next_rounds = await next_herd_rounds(db, farm_id, day, [p.name for p in course])
    missed = await missed_by_the_course(
        db, farm_id, day, course, issued=issued, next_rounds=next_rounds
    )
    first_doses = await first_doses_due(db, farm_id, day, course, issued=issued)
    boosters = await boosters_due(db, farm_id, day, course, issued=issued, next_rounds=next_rounds)
    return FarmGaps(
        farm_id=farm_id,
        day=day,
        missed=_by_animal(missed, course),
        first_doses=_by_animal(first_doses, course),
        boosters=_by_animal(boosters, course),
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


def lines(gaps: FarmGaps) -> list[str]:
    """The printed report of one farm."""
    out = [
        f"farm={gaps.farm_id} farm_date={gaps.day.isoformat()} "
        f"this_month={_q(_month_label(gaps.this_month))} "
        f"next_month={_q(_month_label(gaps.next_month))} "
        f"catch_up_from={gaps.catch_up_from.isoformat()}",
        f"  {SECTION_MISSED}: {len(gaps.missed)}",
    ]
    for missed in gaps.missed:
        line = (
            f"    {_animal(missed.tag, missed.bucket, missed.programme)} "
            f"first_dose={missed.first_dose_on.isoformat()} age_months={missed.age_months}"
            f"{_unasked(missed.next_round, missed.add_to)}"
        )
        if missed.adult:
            line += " adult"
        out.append(line)
    out.append(f"  {SECTION_FIRST_DOSES}: {len(gaps.first_doses)}")
    out.extend(
        f"    {_animal(due.tag, due.bucket, due.programme)} "
        f"first_dose={due.first_dose_on.isoformat()} age_months={due.age_months}"
        f"{_round(due.round_month, due.series)}"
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
        if booster.adult:
            line += " adult"
        out.append(line)
    return out


async def report(
    sessions: async_sessionmaker[AsyncSession],
    *,
    farm_ids: list[int] | None = None,
    as_of: date | None = None,
    emit: Callable[[str], None] = print,
) -> list[FarmGaps]:
    """Report every farm in ``farm_ids`` (every farm when ``None``).

    Each farm is read in its own READ ONLY transaction on its business date
    (``as_of`` pins that date for every farm instead). A requested farm id
    that does not exist is reported as such.
    """
    async with sessions() as db:
        await _read_only(db)
        course = await load_course(db)
        query = select(Farm.id, Farm.timezone).order_by(Farm.id)
        if farm_ids is not None:
            query = query.where(Farm.id.in_(farm_ids))
        farms = [(int(farm_id), str(zone)) for farm_id, zone in (await db.execute(query)).all()]
        await db.rollback()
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
    return reports


async def _run(*, farm_ids: list[int] | None) -> list[FarmGaps]:
    engine = _engine_for(get_migration_settings())
    sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        return await report(sessions, farm_ids=farm_ids)
    finally:
        await engine.dispose()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "List the vaccinations the duty board will miss or repeat after go-live: "
            "growers past the kids' catch-up with no recorded dose, kids the next kids' "
            "rounds will ask, and lone doses due a booster (read-only)."
        )
    )
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "--farm-id",
        type=int,
        action="append",
        dest="farm_ids",
        metavar="ID",
        help="report this farm (repeatable)",
    )
    scope.add_argument("--all-farms", action="store_true", help="report every farm")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        reports = asyncio.run(_run(farm_ids=args.farm_ids))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Vaccination gap report did not start: {exc}", file=sys.stderr)
        return 2
    missed = sum(len(gaps.missed) for gaps in reports)
    first_doses = sum(len(gaps.first_doses) for gaps in reports)
    boosters = sum(len(gaps.boosters) for gaps in reports)
    unasked = sum(1 for gaps in reports for b in gaps.boosters if b.round_month is None)
    adults = sum(
        1 for gaps in reports for b in gaps.boosters if b.adult and b.round_month is not None
    )
    print(
        f"Vaccination gap report (read-only): farms={len(reports)} missed={missed} "
        f"first_doses_due={first_doses} boosters_due={boosters} adult_boosters={adults}"
    )
    if missed:
        print(
            f"{missed} first dose(s) no round asks for and no kids' round will: for each, "
            "record a dose already given with its real date, or add the animal with a "
            "reason to this month's kids' first-vaccinations round of that age (add_to= "
            "names it while it is open; its recorded doses are credited), or vaccinate it "
            "as the vet advises. Otherwise the next herd round shown is its first ask.",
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
            "while it is open), or give the booster as the vet advises and record it. "
            "Otherwise the next herd round shown is its first ask.",
            file=sys.stderr,
        )
    if adults:
        print(
            f"{adults} adult(s) in a booster round: their only recorded dose is most likely "
            "their first in the app. Record a known earlier dose with its real date, or the "
            "booster round asks for a second dose (docs/clinical-signoff.md, Q2).",
            file=sys.stderr,
        )
    print("Nothing was written.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
