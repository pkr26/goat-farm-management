"""The re-breeding prompt of a doe that may not be bred now (quarantine-v2
round B, repair 5; design 7).

A doe's rest ends with a REBREED duty 30 days after it began
(services/_common._schedule_rebreed). One the exit rule refuses
(services/exits: a bar, an open case, a test not finished, a shed mate's case)
gets none, and an open one of hers is dropped. Its date is never stored: it is
worked out from the day her rest began, so once nothing refuses her any more and
she still rests, the prompt returns on that day, or today when it has passed.
Her rest begins the day she entered RESTING; a bought doe that lost her
pregnancy in quarantine rests from the loss, in the shed and in FOUNDATION after
her release (services/breeding: she never enters RESTING).
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Animal,
    AnimalStatus,
    BreedingRecord,
    Bucket,
    BucketMove,
    Task,
    TaskCategory,
    TaskStatus,
)
from ._common import REBREED_AFTER_RESTING_DAYS, add_rebreed_duty
from .exits import breeding_problems
from .quarantine_steps import free_goats, system_skip

if TYPE_CHECKING:
    from .quarantine_settle import Settled

HELD_SKIP_REASON = "She may not be bred now: the prompt returns once she may"


async def settle_rebreeds(
    db: AsyncSession, farm_id: int, *, day: date, animal_ids: Collection[int], out: Settled
) -> None:
    """Drop the open prompt of each of these does that may not be bred; give it
    back to one that still rests and now may."""
    ids = sorted(set(animal_ids))
    does = {
        doe.id: doe
        for doe in (
            await db.execute(
                select(Animal).where(
                    Animal.farm_id == farm_id,
                    Animal.id.in_(ids or [0]),
                    Animal.sex == "F",
                    Animal.status == AnimalStatus.ACTIVE.value,
                )
            )
        ).scalars()
    }
    waiting: dict[int, Task] = {
        int(task.animal_id or 0): task
        for task in (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.animal_id.in_(sorted(does) or [0]),
                    Task.category == TaskCategory.REBREED.value,
                    Task.status == TaskStatus.PENDING.value,
                )
                .order_by(Task.id)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    }
    since = await _rest_began(db, farm_id, list(does.values()))
    resting = set(since)
    if not waiting and not resting:
        return
    judged = [does[doe_id] for doe_id in sorted(resting | set(waiting))]
    refused = await breeding_problems(db, farm_id, judged)
    for doe_id, task in sorted(waiting.items()):
        if doe_id in refused:
            system_skip(task, HELD_SKIP_REASON)
            out.closed.append(task.id)
    back = sorted(resting - set(waiting) - set(refused))
    if not back:
        await db.flush()
        return
    answered = await _answered_since(db, farm_id, {doe_id: since[doe_id] for doe_id in back})
    free = await free_goats(db, farm_id, back)
    for doe_id in back:
        if doe_id in answered or doe_id not in free:
            continue
        due = max(since[doe_id] + timedelta(days=REBREED_AFTER_RESTING_DAYS), day)
        made = await add_rebreed_duty(db, farm_id, does[doe_id], due)
        await db.flush()
        out.created.append(made.id)
    await db.flush()


async def _rest_began(db: AsyncSession, farm_id: int, does: list[Animal]) -> dict[int, date]:
    """Each of these does that is resting, and since when."""
    in_pen = [doe.id for doe in does if doe.current_bucket == Bucket.RESTING.value]
    bought = {
        doe.id
        for doe in does
        if doe.purchase_batch_id is not None
        and doe.current_bucket in (Bucket.QUARANTINE.value, Bucket.FOUNDATION.value)
    }
    if not in_pen and not bought:
        return {}
    entered = {
        int(animal_id): on
        for animal_id, on in (
            await db.execute(
                select(BucketMove.animal_id, func.max(BucketMove.effective_date))
                .where(
                    BucketMove.farm_id == farm_id,
                    BucketMove.animal_id.in_([*in_pen, *sorted(bought)]),
                    BucketMove.to_bucket == Bucket.RESTING.value,
                )
                .group_by(BucketMove.animal_id)
            )
        ).all()
    }
    began = {doe_id: entered[doe_id] for doe_id in in_pen if doe_id in entered}
    if bought:
        lost = await db.execute(
            select(BreedingRecord.doe_id, func.max(BreedingRecord.loss_date))
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.doe_id.in_(sorted(bought)),
                BreedingRecord.loss_date.is_not(None),
            )
            .group_by(BreedingRecord.doe_id)
        )
        for doe_id, on in lost.all():
            # A loss in the herd's pens moved her to RESTING that day.
            if on is not None and on > entered.get(int(doe_id), date.min):
                began[int(doe_id)] = on
    return began


async def _answered_since(db: AsyncSession, farm_id: int, since: dict[int, date]) -> set[int]:
    """The does whose prompt of this rest was answered: done, skipped by a
    person, closed for another reason than this rule's, held by another
    request, or served since."""
    rested = list(since) or [0]
    found = {
        int(animal_id or 0)
        for animal_id, due, status, by, reason in (
            await db.execute(
                select(
                    Task.animal_id,
                    Task.due_date,
                    Task.status,
                    Task.skipped_by_id,
                    Task.skip_reason,
                ).where(
                    Task.farm_id == farm_id,
                    Task.animal_id.in_(rested),
                    Task.category == TaskCategory.REBREED.value,
                )
            )
        ).all()
        if due >= since[int(animal_id or 0)]
        and not (status == TaskStatus.SKIPPED.value and by is None and reason == HELD_SKIP_REASON)
    }
    served = (
        await db.execute(
            select(BreedingRecord.doe_id, func.max(BreedingRecord.breeding_date))
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.doe_id.in_(rested),
                or_(
                    BreedingRecord.service_date_estimated.is_(False),
                    BreedingRecord.outcome != "UNASSESSED",
                ),
            )
            .group_by(BreedingRecord.doe_id)
        )
    ).all()
    return found | {int(doe_id) for doe_id, on in served if on >= since[int(doe_id)]}


__all__ = ["HELD_SKIP_REASON", "settle_rebreeds"]
