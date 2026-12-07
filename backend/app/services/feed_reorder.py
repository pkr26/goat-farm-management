"""The grouped feed reorder reminder (feeding-05, be-feeding-purchases-3).

Every farm keeps at most ONE pending ``FEED_REORDER`` duty, titled by how many
ingredients are below their alert level ("Buy feed: 3 items below their alert
level"). It routes to the Farm Manager (TASK_CATEGORY_ROLE_MAP), never to the
Feeder, and it lives with the stock:

- the cadence sweep and every stock change (receive stock, mix a batch,
  dispense or cancel dry roughage, a feed-purchase quantity correction, a
  changed alert level) call ``sync_feed_reorder_duty`` in the same
  transaction;
- the count follows the low set, and the title never freezes quantities;
- when nothing is low the pending duty closes by itself — DONE with no
  completing user, the convention of every duty the app closes on evidence
  (a herd round its coverage completes), plus a system note and its cause in
  its args (feed-reorder-fu-01): ``closure`` 'stock' when a stock change or
  the sweep found nothing low, 'alert_level' when a changed or cleared alert
  level did. Nothing being low is not stock being fine: an ingredient whose
  alert was just turned off may be at 0 kg, so neither note says the stock
  is above its level;
- a reminder the manager marked Done or Skipped himself is not issued again
  the same farm day, even while stock stays low (the next day it is).

"Low" is FeedInventory.below_reorder_level: a level is set and stock is
strictly under it. A NULL level never alerts; it is the seeded default, so a
new farm gets no reminders until the manager sets levels for what it stocks.
"""

from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Farm, FeedInventory, Task, TaskCategory, TaskStatus
from ..utils import DEFAULT_BUSINESS_TIMEZONE, utcnow
from ._common import _add_task, _clear_task_rejection

FEED_REORDER_TITLE_KEY = "feed_reorder_group"
# The retired per-ingredient reminder (category FEED, routed to the Feeder);
# migration e9c1a3b5d7f2 skipped every pending one.
LEGACY_FEED_REORDER_TITLE_KEY = "feed_reorder"
# The app's closing notes (title_args.system_note), by cause (title_args.closure).
# Clients render their own localized line from ``closure``; a row closed before
# feed-reorder-fu-01 has no closure and reads neutrally.
FEED_REORDER_AUTO_CLOSE_NOTE = "Nothing is below its alert level"
FEED_REORDER_LEVEL_CLOSE_NOTE = "Closed after an alert level was changed or turned off"
FeedReorderClosure = Literal["stock", "alert_level"]
_CLOSE_NOTES: dict[FeedReorderClosure, str] = {
    "stock": FEED_REORDER_AUTO_CLOSE_NOTE,
    "alert_level": FEED_REORDER_LEVEL_CLOSE_NOTE,
}
# Serializes every sync of one farm's reminder (sweep and request paths), so
# two concurrent restocks cannot both miss the pending row or both count the
# other's change as uncommitted. Advisory keys are global to the database.
FEED_REORDER_LOCK_NAMESPACE = 4720
# Sweep safety bound (services/cadence: every sweep query is bounded). Farms
# hold the dozen seeded ingredients; no API creates more.
_MAX_REORDER_INGREDIENTS = 100


def feed_reorder_title(count: int) -> str:
    """English fallback title (clients render taskGen.feed_reorder_group)."""
    if count == 1:
        return "Buy feed: 1 item below its alert level"
    return f"Buy feed: {count} items below their alert level"


def _farm_day_utc_bounds(reference: date, timezone_name: str) -> tuple[datetime, datetime]:
    """Naive-UTC [start, end) of the farm-local calendar day ``reference``."""
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo(DEFAULT_BUSINESS_TIMEZONE)
    start = datetime.combine(reference, time.min, tzinfo=zone)
    end = datetime.combine(reference + timedelta(days=1), time.min, tzinfo=zone)
    utc = ZoneInfo("UTC")
    return (
        start.astimezone(utc).replace(tzinfo=None),
        end.astimezone(utc).replace(tzinfo=None),
    )


async def low_stock_item_count(db: AsyncSession, farm_id: int) -> int:
    """How many of the farm's ingredients are below their alert level."""
    bounded = (
        select(FeedInventory.id)
        .where(FeedInventory.farm_id == farm_id, FeedInventory.below_reorder_level_clause())
        .limit(_MAX_REORDER_INGREDIENTS)
        .subquery()
    )
    return int((await db.execute(select(func.count()).select_from(bounded))).scalar_one())


async def _closed_by_a_person_today(
    db: AsyncSession, farm_id: int, reference: date, timezone_name: str
) -> bool:
    """Did someone mark a reminder Done or Skipped on this farm day?

    The app's own closure (stock back above the level) has no completing
    user and does not count: if stock drops again the same day, the
    manager is told again."""
    start, end = _farm_day_utc_bounds(reference, timezone_name)
    finished = case(
        (Task.status == TaskStatus.SKIPPED.value, Task.skipped_at),
        else_=Task.completed_at,
    )
    probe = (
        await db.execute(
            select(Task.id)
            .where(
                Task.farm_id == farm_id,
                Task.category == TaskCategory.FEED_REORDER.value,
                Task.title_key == FEED_REORDER_TITLE_KEY,
                or_(
                    and_(
                        Task.status == TaskStatus.SKIPPED.value,
                        Task.skipped_by_id.is_not(None),
                    ),
                    and_(
                        Task.status.in_((TaskStatus.DONE.value, TaskStatus.VERIFIED.value)),
                        Task.completed_by_id.is_not(None),
                    ),
                ),
                finished >= start,
                finished < end,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


async def sync_feed_reorder_duty(
    db: AsyncSession,
    farm_id: int,
    reference: date,
    *,
    timezone_name: str | None = None,
    closed_by: FeedReorderClosure = "stock",
) -> bool:
    """Bring the farm's one grouped reorder duty in step with its stock.

    ``reference`` is the farm's business date (the new duty's due date and
    the day a manager's own closure is honoured). Runs inside the caller's
    transaction after its stock change and never commits; returns whether it
    changed a duty. Lock order: the caller's stock rows, then the per-farm
    reminder advisory lock, then the pending duty row.

    ``closed_by`` is the cause recorded if this call closes the duty: the
    alert-level PATCH passes 'alert_level'; every stock path and the sweep
    keep the default 'stock'.
    """
    note = _CLOSE_NOTES[closed_by]
    # Sessions run autoflush=False: the caller's balance change must reach
    # the database before the count below reads it.
    await db.flush()
    await db.execute(
        select(func.pg_advisory_xact_lock(literal(FEED_REORDER_LOCK_NAMESPACE), literal(farm_id)))
    )
    count = await low_stock_item_count(db, farm_id)
    pending = (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == farm_id,
                Task.category == TaskCategory.FEED_REORDER.value,
                Task.status == TaskStatus.PENDING.value,
                Task.title_key == FEED_REORDER_TITLE_KEY,
            )
            .order_by(Task.id)
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()

    if count == 0:
        if pending is None:
            return False
        # Closed by the app on evidence: DONE, no completing user (the
        # convention of every evidence-closed duty; ck_tasks_completion_timestamp
        # needs completed_at). The note rides in title_args because a DONE row
        # may carry neither a skip reason nor a verification note.
        pending.status = TaskStatus.DONE.value
        pending.completed_by_id = None
        pending.completed_at = utcnow()
        _clear_task_rejection(pending)
        pending.title_args = {
            **(pending.title_args or {}),
            "system_note": note,
            "closure": closed_by,
        }
        await db.flush()
        return True

    if pending is not None:
        if (pending.title_args or {}).get("count") == count:
            return False
        pending.title = feed_reorder_title(count)
        pending.title_args = {**(pending.title_args or {}), "count": count}
        await db.flush()
        return True

    if timezone_name is None:
        timezone_name = (
            await db.execute(select(Farm.timezone).where(Farm.id == farm_id))
        ).scalar_one_or_none() or DEFAULT_BUSINESS_TIMEZONE
    if await _closed_by_a_person_today(db, farm_id, reference, timezone_name):
        return False
    await _add_task(
        db,
        farm_id,
        feed_reorder_title(count),
        reference,
        TaskCategory.FEED_REORDER,
        title_key=FEED_REORDER_TITLE_KEY,
        title_args={"count": count},
    )
    await db.flush()
    return True
