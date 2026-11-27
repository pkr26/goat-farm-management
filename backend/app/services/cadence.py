"""Recurring husbandry cadence materialized onto the task board.

The vaccination/deworming schedule computed from ``VaccineTemplates`` is an
animal-level read model; the recurring husbandry calendar (annual PPR, FMD rounds,
pre-monsoon ET+HS, deworming sweeps, hoof trimming, spraying, shed
disinfection, weighing, feed-room routine, water checks and buck rotation)
is farm-level operational work. This module turns that calendar into actual
duties the morning of the day they are due, idempotently, from a
short-interval background sweep (``cadence_materialization_*`` settings) —
never from a request path: GET /api/tasks is read-only.

The young-stock course (health-03, services/young_stock.py) is the one part
of the template schedule put on the board: each month the sweep issues the
kids' first-dose rounds and the booster rounds as herd-level cohort rounds,
after the whole-herd rounds of the same sweep (see ensure_cadence_tasks).
"""

import calendar
import logging
from datetime import date, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    GOAT_PROFILE,
    Animal,
    AnimalStatus,
    Farm,
    FeedInventory,
    PurchaseBatch,
    Sex,
    Task,
    TaskCategory,
    TaskStatus,
)
from ..utils import DEFAULT_BUSINESS_TIMEZONE, add_months, business_date, today
from ._common import _add_task
from .health import QUARANTINE_CATCH_UP_ROUND_KEY, YOUNG_STOCK_ROUND_KEYS
from .health_rounds import (
    ensure_round_snapshot,
    farm_has_round_eligible_animals,
    round_cohort_for_task,
    round_cohort_has_members,
    round_is_complete,
)
from .tasks import complete_task, lock_manual_task_queue
from .young_stock import (
    CourseStep,
    course_steps,
    load_course,
    month_anchor,
    young_stock_round_identity,
)

_logger = logging.getLogger("goatfarm.cadence")

# Sweep safety bounds: every query this module runs is either an indexed
# LIMIT-1 existence probe or one bounded scan, because the background sweep
# walks every farm on a short interval.
_MAX_REORDER_INGREDIENTS = 100
_MAX_BUCK_SCAN = 500
_BUCK_ROTATION_LOOKBACK_DAYS = 365
# A missed seasonal round is only worth resurrecting while it is still the
# series' current cycle: an FMD gap from 18 months ago is stale history (the
# animal-level schedule has moved on), not an actionable duty.
_BACKFALL_MAX_AGE_DAYS = 365
# Interval-round dedupe probes this far AHEAD of today as well as back over
# the lookback: an operator-scheduled same-category round due next week must
# suppress today's auto round, or the board grows a duplicate pair.
_INTERVAL_FORWARD_DEDUPE_DAYS = 30
_PPR_TITLE_KEY = "ppr_vaccination_round"
# The whole-herd vaccination rounds leave kids to the young-stock course
# (health-03: below the first-dose age, or due that dose in a kids' round),
# so their titles name who to dose: the listed animals, never a whole pen.
_PPR_TITLE_TEMPLATE = (
    "PPR annual vaccination round ({year}) — listed animals only "
    "(young kids get it in the kids' rounds)"
)
# The young-stock rounds share the kids' pens with each other and with kids
# just under the age: a kids' round and a booster round are declared on the
# same 1st, so a kid the kids' round doses has "had one" dose the next day
# though its booster is weeks off. Their titles name who to dose too.
_YOUNG_STOCK_FIRST_DOSE_TITLE = (
    "Kids' first vaccinations at {age_months} months ({month} {year}): {components}"
    " — listed kids only (younger kids get theirs in a later month's round)"
)
_YOUNG_STOCK_BOOSTER_TITLE = (
    "Booster round ({month} {year}): {components} — listed animals only "
    "(their second dose is due; animals first dosed in the last few weeks are not due yet)"
)

_MONTH_NAMES = (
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

# (calendar month, task category, title key, title template). Herd-level
# rounds. A round's identity is server-owned: its title key plus the
# occurrence's ``year`` and ``month`` in title_args (see
# _herd_round_occurrence_exists). The English title also names the year
# (and, for the twice-yearly rounds, the month) for readers, but it is
# display text only — never the dedupe key. The title key + args let clients
# localize the duty while ``title`` stays the English fallback.
_CalendarRound = tuple[int, TaskCategory, str, str]
_CALENDAR_ROUNDS: tuple[_CalendarRound, ...] = (
    (
        3,
        TaskCategory.VACCINE,
        "fmd_vaccination_round",
        "FMD vaccination round ({month} {year}) — listed animals only "
        "(young kids get it in the kids' rounds); "
        "close via a bucket/batch vaccine health event",
    ),
    (
        9,
        TaskCategory.VACCINE,
        "fmd_vaccination_round",
        "FMD vaccination round ({month} {year}) — listed animals only "
        "(young kids get it in the kids' rounds); "
        "close via a bucket/batch vaccine health event",
    ),
    (
        5,
        TaskCategory.VACCINE,
        "et_hs_premonsoon_round",
        "ET + HS pre-monsoon round ({year}) — listed animals only "
        "(kids too young for ET get it in the kids' rounds)",
    ),
    (11, TaskCategory.VACCINE, "goat_pox_round", "Goat Pox round ({year})"),
    (1, TaskCategory.VACCINE, "ccpp_round", "CCPP round ({year})"),
    (
        1,
        TaskCategory.DEWORMING,
        "deworming_round",
        "Deworming round ({month} {year}) — adults; kids 1–6 months every 3 months",
    ),
    (
        6,
        TaskCategory.DEWORMING,
        "deworming_round",
        "Deworming round ({month} {year}) — adults; kids 1–6 months every 3 months",
    ),
)

# (task category, lookback days, title key, title). Interval rounds fire when
# the farm has no duty of that category due inside the window (lookback days
# behind today through _INTERVAL_FORWARD_DEDUPE_DAYS ahead of it).
_IntervalRound = tuple[TaskCategory, int, str, str]
_INTERVAL_ROUNDS: tuple[_IntervalRound, ...] = (
    (
        TaskCategory.HOOF_TRIMMING,
        182,
        "hoof_trimming_round",
        "Hoof trimming round (6-monthly) — trim all ages, heel to toe",
    ),
    (
        TaskCategory.SPRAYING,
        182,
        "ectoparasite_spray_round",
        "Ectoparasite spray/dip round (Butox/deltamethrin) — never heavily pregnant does",
    ),
    (
        TaskCategory.DISINFECTION,
        91,
        "shed_disinfection_round",
        "Shed disinfection round — disinfect + lime; extra attention to kidding pens",
    ),
    (
        TaskCategory.WEIGHING,
        30,
        "monthly_weighing_round",
        "Monthly weighing round — record weights; grow-out buckets first",
    ),
    (
        TaskCategory.FAMACHA,
        30,
        "famacha_round",
        (
            "FAMACHA scoring round — check eyelid conjunctiva color (anemia); "
            "score and treat scores 4-5"
        ),
    ),
)

# Programme identities of the herd-level vaccination/deworming rounds this
# module issues. Retention keeps herd-level rows with these keys (and their
# health-round target/coverage/exclusion evidence) past the ordinary
# terminal-task purge, until ``retention_cadence_round_days``: they are the
# only record that an occurrence already happened, so purging one re-issues
# a round the herd already received. Every new herd round series must be
# registered here, including the young-stock course rounds (health-03): they
# are the kids' vaccination evidence (targets, coverage, exclusion reasons).
# A purchase batch's quarantine catch-up round (hfu-02, issued by its
# release in services/health_rounds.py) is the batch's CCPP/HS evidence and
# the record that its catch-up was issued, so it is kept the same way.
CADENCE_HERD_ROUND_KEYS: frozenset[str] = frozenset(
    {title_key for _month, _category, title_key, _template in _CALENDAR_ROUNDS}
    | {_PPR_TITLE_KEY}
    | YOUNG_STOCK_ROUND_KEYS
    | {QUARANTINE_CATCH_UP_ROUND_KEY}
)

_DAILY_MORNING_FEED_TITLE_KEY = "morning_feed_routine"
_DAILY_MORNING_FEED_TITLE = (
    "Morning routine: sweep bunks before the 6:30 AM feeding; check and refill water troughs"
)
# Deccan summer: lactating does drink 10–15 L/day, so the troughs are checked
# on their own daily duty, not just as a line inside the feed routine.
_DAILY_WATER_CHECK_TITLE_KEY = "daily_water_check"
_DAILY_WATER_CHECK_TITLE = (
    "Water check: clean and fill all troughs morning and evening (lactating does need 10–15 L/day)"
)


def _month_bounds(reference: date) -> tuple[date, date]:
    """First and last calendar day of ``reference``'s month."""
    last_day = calendar.monthrange(reference.year, reference.month)[1]
    return reference.replace(day=1), reference.replace(day=last_day)


def _latest_occurrence(round_month: int, reference: date) -> date:
    """First day of a round series' most recent occurrence.

    Each calendar entry is a yearly series (FMD-March, FMD-September, the May
    ET+HS round, …): its latest occurrence is this year's month when it has
    already arrived, otherwise last year's.
    """
    year = reference.year if reference.month >= round_month else reference.year - 1
    return date(year, round_month, 1)


async def _task_exists(db: AsyncSession, farm_id: int, *conditions: ColumnElement[bool]) -> bool:
    """Bounded indexed existence probe for one dedupe key."""
    probe = (
        await db.execute(select(Task.id).where(Task.farm_id == farm_id, *conditions).limit(1))
    ).scalar_one_or_none()
    return probe is not None


async def _farm_has_active_animals(db: AsyncSession, farm_id: int) -> bool:
    probe = (
        await db.execute(
            select(Animal.id)
            .where(Animal.farm_id == farm_id, Animal.status == AnimalStatus.ACTIVE.value)
            .limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


async def _farm_earliest_introduction(
    db: AsyncSession, farm_id: int, timezone_name: str = DEFAULT_BUSINESS_TIMEZONE
) -> date | None:
    """Earliest farm-local date the farm provably held animals, or ``None``.

    One statement, two indexed scalar subqueries (the same sweep pass, no
    per-round probing): ``min(Animal.created_at)`` over every historical
    status — a since-sold or dead animal still proves stock stood — and
    ``min(PurchaseBatch.date)``, because a recorded batch can predate its
    animal rows when the animals are written asynchronously after the
    purchase. ``created_at`` is a naive-UTC instant while the sweep decides
    in the farm's business calendar, so it is converted with
    ``business_date`` in ``timezone_name`` (the farm's zone): an animal
    registered at 01:30 IST on 1 April is UTC 31 March, and taking the plain
    UTC date put the farm's first stock in March, handing the new herd
    March's round as an overdue duty. The batch date is already a farm date.
    """
    first_animal_at, first_batch_on = (
        await db.execute(
            select(
                select(func.min(Animal.created_at))
                .where(Animal.farm_id == farm_id)
                .scalar_subquery()
                .label("first_animal"),
                select(func.min(PurchaseBatch.date))
                .where(PurchaseBatch.farm_id == farm_id)
                .scalar_subquery()
                .label("first_batch"),
            )
        )
    ).one()
    first_animal_on = (
        business_date(first_animal_at, timezone_name) if first_animal_at is not None else None
    )
    candidates = [day for day in (first_animal_on, first_batch_on) if day is not None]
    return min(candidates) if candidates else None


async def _herd_round_occurrence_exists(
    db: AsyncSession,
    farm_id: int,
    *,
    category: TaskCategory,
    title_key: str,
    occurrence: date,
) -> bool:
    """Whether the farm already holds this herd round occurrence, in any status.

    The identity is server-owned, never free text: a herd-level row (no
    animal, no purchase batch) of the same category and programme
    ``title_key`` whose title_args name the occurrence's year and month, due
    inside that month. The args are compared as text (``->>``), never cast,
    so a malformed legacy value cannot fail the sweep. Any status counts: a
    round the farm SKIPPED still stands for its occurrence and is not
    re-issued.

    Legacy fallback: herd-level rows from before title keys existed
    (``title_key IS NULL``) keep the historical rule — same category, due in
    the month, title containing the year — which preserves pre-key history
    and restored operator rows. Per-animal duties (the pre-kidding ET+TT
    duty names the doe's tag, e.g. 'NZB-2026-014'), purchase-batch duties
    ('[Batch #2026] …') and other keyed programmes (the herd's own PPR round
    carries the year in its title) can therefore never stand in for a herd
    round: under the old substring rule any of them silently removed the
    whole herd's FMD, ET+HS, Goat Pox, CCPP or deworming round, and the late
    backfill re-ran the same probe so the round never came back.
    """
    month_start, month_end = _month_bounds(occurrence)
    return await _task_exists(
        db,
        farm_id,
        Task.category == category.value,
        Task.animal_id.is_(None),
        Task.purchase_batch_id.is_(None),
        Task.due_date >= month_start,
        Task.due_date <= month_end,
        or_(
            and_(
                Task.title_key == title_key,
                Task.title_args["year"].as_string() == str(occurrence.year),
                Task.title_args["month"].as_string() == _MONTH_NAMES[occurrence.month - 1],
            ),
            and_(
                Task.title_key.is_(None),
                Task.title.contains(str(occurrence.year), autoescape=True),
            ),
        ),
    )


async def _materialize_herd_round(
    db: AsyncSession,
    farm_id: int,
    title: str,
    due: date,
    category: TaskCategory,
    *,
    title_key: str,
    title_args: dict[str, object],
    snapshot_day: date,
) -> Task | None:
    """Add one herd-level round duty and snapshot the animals it covers.

    The single creation path for every cadence herd round (calendar, PPR
    and the young-stock course): the declared target snapshot is taken under
    the caller's per-farm sweep lock in the same transaction as the duty
    itself. Nothing is created (``None``) while the round's own cohort is
    empty — no animal outside batch quarantine (health-02), or only kids
    below its course programmes' first-dose age and animals the young-stock
    course takes care of (health-03): such a round could never be completed. A
    calendar occurrence is then picked up by the late backfill, PPR by a
    later sweep, and a young-stock step by next month's window.

    Recent qualifying doses are pre-credited at the snapshot. A round every
    target of which is already covered — a batch released after its
    protocol PPR or deworming dose, say — is closed at once, attributed to
    nobody: it anchors its occurrence (and the PPR anniversary) without
    asking the crew to dose the same animals again, and its coverage rows
    point at the real events that satisfied it. A lone priming dose of a
    booster programme (the protocol's FMD, ET+TT or Goat Pox) is credited
    only while its booster date is still ahead; from that date the round's
    dose is that animal's booster. A vet-set next-due date on the animal's
    latest dose likewise ends its credit on that date, as on the schedule
    (see precredit_recent_coverage).
    """
    # The cohort rule reads only the duty's server-owned identity, so an
    # unsaved row describes it exactly (the same rule the snapshot applies).
    planned = Task(
        farm_id=farm_id,
        title=title,
        due_date=due,
        category=category.value,
        title_key=title_key,
        title_args=dict(title_args),
    )
    if not await round_cohort_has_members(
        db, await round_cohort_for_task(db, planned), snapshot_day
    ):
        return None
    task = await _add_task(
        db, farm_id, title, due, category, title_key=title_key, title_args=title_args
    )
    await db.flush()
    round_ = await ensure_round_snapshot(db, task, snapshot_day=snapshot_day)
    if await round_is_complete(db, round_):
        await complete_task(db, task, None)
    return task


async def _ensure_calendar_rounds(
    db: AsyncSession,
    farm_id: int,
    reference: date,
    backfill_floor: date,
    *,
    round_eligible: bool = True,
) -> bool:
    """Seasonal vaccination/deworming rounds due in ``reference``'s month.

    Nothing is created while the farm has no round-eligible animal (its only
    stock is a purchase batch still in quarantine, which the batch protocol
    covers): such a round could never be completed. The occurrence is not
    lost — once animals leave quarantine, the late-backfill path below
    materializes it and pre-credits the protocol doses that complete a
    course (PPR, deworming), and a booster programme's lone protocol dose
    while its booster date is still ahead; a round declared on or after
    that date gives the released animals their booster instead. Likewise a
    round whose own cohort is empty (health-03: only kids below its course
    programmes' first-dose age, or animals the young-stock course takes care
    of) is not created yet; the late backfill issues it once someone can
    join it.

    Dedupe is the round's server-owned identity (see
    _herd_round_occurrence_exists): one herd-level row per (programme
    title_key, month, year), in any status, so a round appears once per
    occurrence across every sweep, last year's round never blocks this one,
    and no per-animal, per-batch or other-programme duty can stand in for it.

    A round whose month passed without a sweep visit is not silently dropped:
    the series' latest occurrence is materialized late (due at that month's
    end, so it surfaces as overdue) when it is still inside the backfill
    window and the farm already had animals. Rounds older than that — or from
    before the farm's first animal was introduced — stay history; one late
    round per series is ever pending, because the probe finds the late copy
    on the next load. The probe reads only task rows, so these rows must
    outlive their cycle: retention keeps CADENCE_HERD_ROUND_KEYS herd rows
    until ``retention_cadence_round_days`` (docs/data-retention.md).
    """
    if not round_eligible:
        return False
    created = False
    for round_month, category, title_key, title_template in _CALENDAR_ROUNDS:
        occurrence = _latest_occurrence(round_month, reference)
        is_current_month = (occurrence.year, occurrence.month) == (
            reference.year,
            reference.month,
        )
        _month_start, month_end = _month_bounds(occurrence)
        if not is_current_month and month_end < backfill_floor:
            continue
        if await _herd_round_occurrence_exists(
            db, farm_id, category=category, title_key=title_key, occurrence=occurrence
        ):
            continue
        month_name = _MONTH_NAMES[occurrence.month - 1]
        title = title_template.format(month=month_name, year=occurrence.year)
        due = reference if is_current_month else month_end
        materialized = await _materialize_herd_round(
            db,
            farm_id,
            title,
            due,
            category,
            title_key=title_key,
            title_args={"month": month_name, "year": occurrence.year, "due_date": due.isoformat()},
            snapshot_day=reference,
        )
        created |= materialized is not None
    return created


async def _ensure_interval_rounds(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """Husbandry rounds whose cadence is a lookback window, not a calendar month.

    Dedupe: any task of the category (any status/title) due inside the window
    — the lookback ending today, extended _INTERVAL_FORWARD_DEDUPE_DAYS ahead
    — counts as the round having been scheduled, so completed history
    suppresses regeneration for the whole interval AND an operator-scheduled
    same-category round due in the coming weeks suppresses today's auto round
    instead of becoming its duplicate.
    """
    created = False
    forward_edge = reference + timedelta(days=_INTERVAL_FORWARD_DEDUPE_DAYS)
    for category, lookback_days, title_key, title in _INTERVAL_ROUNDS:
        window_start = reference - timedelta(days=lookback_days)
        already = await _task_exists(
            db,
            farm_id,
            Task.category == category.value,
            Task.due_date >= window_start,
            Task.due_date <= forward_edge,
        )
        if already:
            continue
        await _add_task(
            db,
            farm_id,
            title,
            reference,
            category,
            title_key=title_key,
            title_args={"due_date": reference.isoformat()},
        )
        created = True
    return created


async def _ensure_ppr_round(
    db: AsyncSession, farm_id: int, reference: date, *, round_eligible: bool = True
) -> bool:
    """Materialize the app's annual PPR default independently of other vaccines.

    Vaccine-category dedupe is unsafe here because an FMD/ET/HS duty must not
    suppress PPR. The stable title key is the programme identity; any-status
    history within the annual window and an operator-scheduled copy in the
    next 30 days suppress a duplicate. Deployments still need a qualified
    local veterinary/public-health owner to approve this default cadence.

    Deferred while no animal is round-eligible: a new farm stocked only by a
    purchase batch in quarantine gets its first PPR round on the first sweep
    after release, already credited with the batch's day-10 protocol dose.
    """
    if not round_eligible:
        return False
    latest_due = (
        await db.execute(
            select(Task.due_date)
            .where(
                Task.farm_id == farm_id,
                Task.category == TaskCategory.VACCINE.value,
                Task.title_key == _PPR_TITLE_KEY,
                Task.due_date <= reference + timedelta(days=_INTERVAL_FORWARD_DEDUPE_DAYS),
            )
            .order_by(Task.due_date.desc(), Task.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    # Advance the actual prior due date instead of subtracting from today:
    # month arithmetic is not reversible at leap-day/month-end boundaries.
    # A 2024-02-29 round is therefore due again on 2025-02-28, exactly as
    # ``add_months(previous_due, 12)`` specifies, with no 365-day drift.
    if latest_due is not None and add_months(latest_due, 12) > reference:
        return False
    materialized = await _materialize_herd_round(
        db,
        farm_id,
        _PPR_TITLE_TEMPLATE.format(year=reference.year),
        reference,
        TaskCategory.VACCINE,
        title_key=_PPR_TITLE_KEY,
        title_args={"year": reference.year, "due_date": reference.isoformat()},
        snapshot_day=reference,
    )
    return materialized is not None


async def _young_stock_occurrence_exists(
    db: AsyncSession, farm_id: int, step: CourseStep, anchor: date
) -> bool:
    """Whether this month's round of one course step exists, in any status.

    The identity is server-owned, like the calendar rounds': a herd-level
    VACCINE row with the step's title_key, the month and year in title_args
    (compared as text) and exactly the step's component list (JSONB
    equality), due inside the month. A skipped round still stands for its
    month and is not re-issued.
    """
    return await _task_exists(db, farm_id, *young_stock_round_identity(step, anchor))


async def _ensure_young_stock_rounds(
    db: AsyncSession, farm_id: int, reference: date, *, round_eligible: bool = True
) -> bool:
    """This month's young-stock course rounds (services/young_stock.py).

    One round per course step and month: the first doses due at each
    first-dose age, then one booster round per boosted programme. Only the
    current month is issued, never backfilled: the cohort window already
    reaches COHORT_CATCH_UP_DAYS back, and a round is declared only when its
    cohort has a member (a step with nobody due this month creates nothing).
    Runs after the whole-herd rounds of the same sweep, so an animal a
    whole-herd round already asks for every dose a young-stock round would
    — an older kid due its ET booster in the May ET + HS round, say — is
    left out of the young-stock round instead of being asked twice; the
    whole-herd round in turn leaves out kids whose first doses fall in next
    month's young-stock window, which this month's round gives first. Either
    way only while next month's round could still take the animal back, so
    a skipped round or an exclusion never leaves it unasked
    (health_rounds.RoundCohort).
    """
    if not round_eligible:
        return False
    anchor = month_anchor(reference)
    month_name = _MONTH_NAMES[anchor.month - 1]
    created = False
    for step in course_steps(await load_course(db)):
        if await _young_stock_occurrence_exists(db, farm_id, step, anchor):
            continue
        components = list(step.components)
        title_args: dict[str, object] = {
            "components": components,
            "month": month_name,
            "year": anchor.year,
            "due_date": reference.isoformat(),
        }
        if step.kind == "first_dose":
            title_args["age_months"] = step.age_months
            title = _YOUNG_STOCK_FIRST_DOSE_TITLE.format(
                age_months=step.age_months,
                month=month_name,
                year=anchor.year,
                components=", ".join(components),
            )
        else:
            title = _YOUNG_STOCK_BOOSTER_TITLE.format(
                month=month_name, year=anchor.year, components=", ".join(components)
            )
        materialized = await _materialize_herd_round(
            db,
            farm_id,
            title,
            reference,
            TaskCategory.VACCINE,
            title_key=step.title_key,
            title_args=title_args,
            snapshot_day=reference,
        )
        created |= materialized is not None
    return created


async def _ensure_daily_feed_routine(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """The feed-room morning routine, once per business day.

    Dedupe is any-status on the stable (title_key, due date). Yesterday's
    completed routine has a different due date, so it never stops today's
    copy — but a routine already completed (or skipped) today does, where a
    PENDING-only probe would re-mint a same-day duplicate on every later
    sweep visit. The key is the server-owned title_key, never the free-text
    title: manual duties may reuse category FEED, and an operator-titled
    copy of the routine's English fallback must not suppress the auto round.
    """
    already = await _task_exists(
        db,
        farm_id,
        Task.category == TaskCategory.FEED.value,
        Task.due_date == reference,
        Task.title_key == _DAILY_MORNING_FEED_TITLE_KEY,
    )
    if already:
        return False
    await _add_task(
        db,
        farm_id,
        _DAILY_MORNING_FEED_TITLE,
        reference,
        TaskCategory.FEED,
        title_key=_DAILY_MORNING_FEED_TITLE_KEY,
        title_args={"due_date": reference.isoformat()},
    )
    return True


async def _ensure_daily_water_check(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """The twice-daily trough round, once per business day.

    Same any-status (title_key, due date) dedupe as the feed routine: today's
    completed/skipped copy must not be re-minted, yesterday's must not block
    today's — and a manually titled lookalike never suppresses the auto round.
    """
    already = await _task_exists(
        db,
        farm_id,
        Task.category == TaskCategory.WATER.value,
        Task.due_date == reference,
        Task.title_key == _DAILY_WATER_CHECK_TITLE_KEY,
    )
    if already:
        return False
    await _add_task(
        db,
        farm_id,
        _DAILY_WATER_CHECK_TITLE,
        reference,
        TaskCategory.WATER,
        title_key=_DAILY_WATER_CHECK_TITLE_KEY,
        title_args={"due_date": reference.isoformat()},
    )
    return True


async def _ensure_feed_reorders(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """One reorder duty per ingredient stock row under its reorder level.

    Dedupe is PENDING-only on the server-owned reminder identity —
    ``title_key == "feed_reorder"`` plus the ingredient in ``title_args``: a pending reminder
    already covers the purchase,
    while a completed one means the stock was replenished (and the row should
    have left the under-level set) or is due for a fresh reminder. A manually
    titled lookalike duty can no longer suppress the auto alert.
    """
    under_level = (
        (
            await db.execute(
                select(FeedInventory)
                .where(
                    FeedInventory.farm_id == farm_id,
                    FeedInventory.reorder_level.is_not(None),
                    FeedInventory.qty_on_hand < FeedInventory.reorder_level,
                )
                .order_by(FeedInventory.id)
                .limit(_MAX_REORDER_INGREDIENTS)
            )
        )
        .scalars()
        .all()
    )
    created = False
    for item in under_level:
        level = item.reorder_level
        if level is None:  # pragma: no cover - excluded by the SQL filter
            continue
        title = (
            f"Reorder {item.ingredient}: {item.qty_on_hand:.0f} kg on hand "
            f"(reorder level {level:.0f} kg)"
        )
        # Dedupe is PENDING-only on the server-owned identity of the reminder — title_key
        # "feed_reorder" plus the ingredient in title_args. The old free-text prefix match let any
        # manually titled "Reorder {ingredient}: …" duty suppress the auto alert for as long as it
        # stayed open.
        already = await _task_exists(
            db,
            farm_id,
            Task.category == TaskCategory.FEED.value,
            Task.status == TaskStatus.PENDING.value,
            Task.title_key == "feed_reorder",
            Task.title_args["ingredient"].as_string() == item.ingredient,
        )
        if already:
            continue
        await _add_task(
            db,
            farm_id,
            title,
            reference,
            TaskCategory.FEED,
            title_key="feed_reorder",
            title_args={
                "ingredient": item.ingredient,
                "qty_on_hand": float(item.qty_on_hand),
                "reorder_level": float(level),
                "due_date": reference.isoformat(),
            },
        )
        created = True
    return created


async def _ensure_buck_rotations(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """Rotate/replace reminders for aged ACTIVE bucks (inbreeding management).

    One duty per buck per 365 days (any status inside the lookback counts);
    bucks are scanned oldest-first so the bounded scan always reaches the
    rotation-relevant animals first. Each duty's FK check takes KEY SHARE on
    its buck at flush, so the duties are added in ascending animal id — the
    canonical ANIMAL(id) lock order of the lifecycle writers (health-13).
    """
    rotation_floor = reference - timedelta(days=_BUCK_ROTATION_LOOKBACK_DAYS)
    rotated_rows = (
        (
            await db.execute(
                select(Task.animal_id)
                .where(
                    Task.farm_id == farm_id,
                    Task.category == TaskCategory.BUCK_ROTATION.value,
                    Task.due_date >= rotation_floor,
                    Task.animal_id.is_not(None),
                )
                .limit(_MAX_BUCK_SCAN)
            )
        )
        .scalars()
        .all()
    )
    rotated_ids = {animal_id for animal_id in rotated_rows if animal_id is not None}
    bucks = (
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.sex == Sex.M.value,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    or_(
                        Animal.date_of_birth.is_not(None),
                        Animal.estimated_dob.is_not(None),
                    ),
                )
                .order_by(func.coalesce(Animal.date_of_birth, Animal.estimated_dob), Animal.id)
                .limit(_MAX_BUCK_SCAN)
            )
        )
        .scalars()
        .all()
    )
    due_bucks: list[tuple[Animal, int]] = []
    for buck in bucks:
        age_months = buck.age_months_on(reference)
        if age_months is None or age_months < GOAT_PROFILE.buck_rotation_age_months:
            continue
        if buck.id in rotated_ids:
            continue
        due_bucks.append((buck, age_months))
    created = False
    for buck, age_months in sorted(due_bucks, key=lambda item: item[0].id):
        await _add_task(
            db,
            farm_id,
            (
                f"Rotate/replace buck {buck.tag_number} — {age_months} months old "
                "(inbreeding management)"
            ),
            reference,
            TaskCategory.BUCK_ROTATION,
            animal_id=buck.id,
            title_key="buck_rotation",
            title_args={
                "tag": buck.tag_number,
                "age_months": age_months,
                "due_date": reference.isoformat(),
            },
        )
        created = True
    return created


async def ensure_cadence_tasks(db: AsyncSession, farm: Farm) -> None:
    """Bring the farm's recurring husbandry calendar onto the task board.

    Idempotent and safe to invoke repeatedly. The whole run is serialized by
    the same per-farm manual-duty queue advisory lock the recurrence path
    uses (``lock_manual_task_queue``), so two concurrent sweeps cannot
    double-create and a serialized second caller sees the winner's committed
    rows when re-probing. Every date decision uses the farm's business
    ``today``. A farm with no ACTIVE animals is a full no-op — there is
    nothing to dose, feed, weigh or rotate, and a newly created farm must
    not start life with a pile of overdue duties.

    Called from the background cadence sweep (and directly by tests). It
    commits only when it actually created rows, leaving a no-op sweep's
    transaction untouched.
    """
    await lock_manual_task_queue(db, farm)
    business_today = today(farm.timezone)
    if not await _farm_has_active_animals(db, farm.id):
        return
    # A round missed before the farm had any animals (or beyond one cycle
    # ago) is history, not a duty: late materialization never reaches past
    # this date. The floor is the farm's earliest animal-introduction fact —
    # first animal row or purchase batch — not merely farm creation: a farm
    # registered months before its first goat arrived otherwise materialized
    # every round since registration as "overdue", dosing a herd that never
    # stood. A farm with no introduction fact at all falls back to creation
    # (the active-animal gate above makes that path defensive only). Both
    # facts are farm-local calendar dates: created_at is naive UTC, and a
    # registration between 00:00 and 05:30 IST on the 1st is still that
    # month on the farm, not the previous one.
    creation_day = (
        business_date(farm.created_at, farm.timezone)
        if farm.created_at is not None
        else business_today
    )
    earliest_stock = await _farm_earliest_introduction(db, farm.id, farm.timezone)
    backfill_floor = max(
        business_today - timedelta(days=_BACKFALL_MAX_AGE_DAYS),
        creation_day,
        earliest_stock if earliest_stock is not None else creation_day,
    )
    # One eligibility probe per sweep (health-02): a farm whose only stock is
    # a purchase batch in quarantine gets no herd vaccination/deworming
    # round yet — the batch protocol schedules those doses, and a round with
    # no eligible member could never be completed.
    round_eligible = await farm_has_round_eligible_animals(db, farm.id)
    created = False
    created |= await _ensure_calendar_rounds(
        db, farm.id, business_today, backfill_floor, round_eligible=round_eligible
    )
    created |= await _ensure_ppr_round(db, farm.id, business_today, round_eligible=round_eligible)
    # After the whole-herd rounds: see _ensure_young_stock_rounds.
    created |= await _ensure_young_stock_rounds(
        db, farm.id, business_today, round_eligible=round_eligible
    )
    created |= await _ensure_interval_rounds(db, farm.id, business_today)
    created |= await _ensure_daily_feed_routine(db, farm.id, business_today)
    created |= await _ensure_daily_water_check(db, farm.id, business_today)
    created |= await _ensure_feed_reorders(db, farm.id, business_today)
    created |= await _ensure_buck_rotations(db, farm.id, business_today)
    if created:
        await db.flush()
        await db.commit()


async def ensure_cadence_farm_batch(
    db: AsyncSession, *, batch_size: int, after_farm_id: int = 0
) -> tuple[int, int]:
    """Materialize one bounded keyset page of farms through the cadence sweep.

    Returns ``(farms_visited, last_farm_id)`` so the caller can page the
    whole tenant list with ``after_farm_id`` and stop on a short page. Farm
    rows are deliberately NOT locked here (a Farm row lock would add the
    inverse Farm -> Animal lock-order edge); the per-farm advisory lock
    inside ``ensure_cadence_tasks`` serializes any overlap between sweeps or
    with a concurrent recurrence run.
    """
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be between 1 and 1000")
    farm_ids = list(
        (
            await db.execute(
                select(Farm.id).where(Farm.id > after_farm_id).order_by(Farm.id).limit(batch_size)
            )
        )
        .scalars()
        .all()
    )
    # A rollback expires every ORM instance. Fetch each farm afresh after the
    # previous transaction finishes, including after a poisoned earlier farm.
    for farm_id in farm_ids:
        try:
            farm = await db.get(Farm, farm_id, populate_existing=True)
            if farm is None:
                continue
            await ensure_cadence_tasks(db, farm)
            # Release the advisory lock even for a farm with no new duties.
            await db.commit()
        except Exception:
            # Roll back only this farm's work and keep advancing the cursor,
            # so a failing farm cannot starve later tenants. Return the fetched
            # count to preserve the caller's short-page completion check.
            await db.rollback()
            _logger.exception(
                "cadence materialization failed for farm_id=%s; skipping to "
                "the next farm (cursor still advances)",
                farm_id,
            )
    return len(farm_ids), (farm_ids[-1] if farm_ids else after_farm_id)
