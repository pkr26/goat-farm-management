"""The quarantine shed's tick re-treat (quarantine-v2 round B, repair 7; R60,
medicine-fu-01 R19).

A FAILED tick recheck orders the same treatment again, now, with the farm's next
tick drug. In the quarantine shed that treatment is the shed's own skin course
(services/quarantine_wants): its duty asks it again, for the goats whose last
treatment the ticks survived, less those somebody left out, and says which drug
failed and which to use. So there is no second duty beside it: one dip owed is
asked once, by one duty.

Only where no skin course reaches those goats (ticks counted on a load whose
arrival check found none, or a finding voided or cleared since) does the
re-treat duty of medicine-fu-01 (``tick_retreat``) ask it. The settle step makes
it, closes it when the shed's own duty takes over, and names on it the goats left
out of the shed's treatment: they stay out of this one too. What a person decided
about the failed check (the duty done or skipped, or the owner's skip of the
shed's own) is not asked again.

The pens of goats that left the shed keep their own re-treat duties
(services/tick_checks).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Bucket, Task, TaskStatus, TickCheck
from ..models.helpers import left_out_words
from ..utils import utcnow
from .quarantine_facts import HORIZON_DAYS, Facts
from .quarantine_steps import ANSWERED_CLOSURE, LEFT_OUT_CLOSURE, system_skip
from .quarantine_wants import Decisions, shed_courses, standing_word, survived_last
from .tick_checks import (
    TICK_CHECK_VOIDED_REASON,
    TICK_RECHECK_VOIDED_REASON,
    TICK_RETREAT_KEY,
    add_retreat_duty,
    retreat_words,
)

if TYPE_CHECKING:
    from .quarantine_settle import Settled

SHED_ASKS_SKIP_REASON = "The quarantine shed's own skin treatment duty asks for it"
ASKED_ALREADY_SKIP_REASON = "The quarantine shed's other tick re-treat duty asks for it"
_MOOT = (TICK_CHECK_VOIDED_REASON, TICK_RECHECK_VOIDED_REASON)
_FINISHED = (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)
# A failed check that owes the shed a dip, its open duty if it has one, and the
# goats left out of it.
type Asked = tuple[TickCheck, Task | None, list[dict[str, object]]]


async def settle_shed_retreats(
    db: AsyncSession, facts: Facts, decided: Decisions, out: Settled, *, sweep: bool
) -> None:
    """Make the shed's open ``tick_retreat`` duties say exactly what no duty of its
    skin course asks."""
    if facts.tick_failure is None:
        return
    checks = await _failed_checks(db, facts)
    if not checks:
        return
    duties, held = await _duties(db, facts.farm_id, [check.id for check in checks])
    courses = shed_courses(facts, decided)
    skipped = decided.answered.get(("skin", None), set())
    asked: list[Asked] = []
    for check in checks:
        if check.id in held:
            continue
        mine = [task for task in duties if (task.title_args or {}).get("check_id") == check.id]
        duty = next((task for task in mine if task.status == TaskStatus.PENDING.value), None)
        mates = _mates(facts, check)
        owed = {
            goat
            for goat in mates
            if (lost := survived_last(facts, goat)) is not None and lost.check_id == check.id
        }
        if owed & set(courses) or (duty is None and f"tick:{check.id}" in skipped):
            _close(duty, SHED_ASKS_SKIP_REASON, out)
            continue
        if not owed:
            dipped = [
                goat
                for goat in mates
                if any(dose.check_id == check.id for dose in facts.failed_dips.get(goat, ()))
            ]
            if duty is not None and dipped and sweep:
                _given_since(facts, duty, dipped, out)
            continue
        left = _left_out(facts, decided, mates)
        if {int(str(row["animal_id"])) for row in left} >= owed:
            if duty is not None:
                duty.title_args = {**(duty.title_args or {}), "closure": LEFT_OUT_CLOSURE}
            _close(duty, left_out_words(left, owed), out)
        elif duty is not None or not any(_decided(task, check) for task in mine):
            asked.append((check, duty, left))
    for check, duty, left in _one_for_each_place(asked, out):
        alive_on = check.counted_on or facts.day
        if duty is None:
            made = await add_retreat_duty(
                db,
                facts.farm_id,
                check,
                check.bucket,
                check.purchase_batch_id,
                facts.tick_drug,
                on=alive_on,
                due=facts.day,
                left_out=left,
            )
            out.created.append(made.id)
            continue
        title, args = retreat_words(
            check,
            check.bucket,
            check.purchase_batch_id,
            facts.tick_drug,
            alive_on,
            left_out=left,
        )
        if (duty.title, duty.title_args) != (title, args):
            duty.title, duty.title_args = title, args
            out.changed += 1
    await db.flush()


def _close(duty: Task | None, reason: str, out: Settled) -> None:
    if duty is not None:
        system_skip(duty, reason)
        out.closed.append(duty.id)


def _one_for_each_place(asked: Sequence[Asked], out: Settled) -> list[Asked]:
    """Two failed checks may owe the shed the same dip (its goats treated days
    apart, or one load recorded by its batch): one duty asks it. The whole pen's
    stands for every batch in it; of several for one place, the open one stays,
    else the latest check's."""
    whole = [item for item in asked if item[0].purchase_batch_id is None]
    places: dict[int | None, list[Asked]] = {}
    for item in whole or asked:
        places.setdefault(item[0].purchase_batch_id, []).append(item)
    kept = [
        next((item for item in items if item[1] is not None), items[-1])
        for items in places.values()
    ]
    for item in asked:
        if item not in kept:
            _close(item[1], ASKED_ALREADY_SKIP_REASON, out)
    return kept


async def _failed_checks(db: AsyncSession, facts: Facts) -> list[TickCheck]:
    """The live failed checks of the quarantine pen, or of a batch, whose goats may
    still be in the shed."""
    return list(
        (
            await db.execute(
                select(TickCheck)
                .where(
                    TickCheck.farm_id == facts.farm_id,
                    TickCheck.result == "FAILED",
                    TickCheck.voided_at.is_(None),
                    TickCheck.counted_on >= facts.day - timedelta(days=HORIZON_DAYS),
                    or_(
                        TickCheck.bucket == Bucket.QUARANTINE.value,
                        TickCheck.purchase_batch_id.is_not(None),
                    ),
                )
                .order_by(TickCheck.id)
            )
        ).scalars()
    )


async def _duties(
    db: AsyncSession, farm_id: int, check_ids: Collection[int]
) -> tuple[list[Task], set[int]]:
    """The shed's or a batch's re-treat duties of these checks, and the checks whose
    open one another request holds (left to the next settle)."""
    where = (
        Task.farm_id == farm_id,
        Task.title_key == TICK_RETREAT_KEY,
        Task.title_args["check_id"].as_integer().in_(sorted(check_ids)),
        or_(
            Task.title_args["bucket"].as_string() == Bucket.QUARANTINE.value,
            Task.title_args.has_key("batch"),
        ),
    )
    rows = list((await db.execute(select(Task).where(*where).order_by(Task.id))).scalars())
    waiting = [task.id for task in rows if task.status == TaskStatus.PENDING.value]
    mine: set[int] = set()
    if waiting:
        mine = set(
            (
                await db.execute(
                    select(Task.id)
                    .where(Task.id.in_(waiting), Task.status == TaskStatus.PENDING.value)
                    .order_by(Task.id)
                    .with_for_update(skip_locked=True)
                )
            ).scalars()
        )
    held = {
        int((task.title_args or {})["check_id"])
        for task in rows
        if task.id in waiting and task.id not in mine
    }
    return rows, held


def _mates(facts: Facts, check: TickCheck) -> list[int]:
    """The goats in the shed the re-treat is for: every one of the pen's check; of
    a batch's, its own and the kids born there to them."""
    if check.purchase_batch_id is None:
        return sorted(facts.present)
    return [
        goat
        for goat in sorted(facts.present)
        if (home := facts.home_of(goat)) is not None and home.id == check.purchase_batch_id
    ]


def _left_out(facts: Facts, decided: Decisions, goats: Sequence[int]) -> list[dict[str, object]]:
    """Those of them somebody left out of the shed's skin treatment, for good or
    until a later day, with the reason."""
    rows: list[dict[str, object]] = []
    for goat in goats:
        said = standing_word(facts, goat, decided.left_out.get(("skin", goat), ()))
        if said is None or said.on is None:
            continue
        if said.again_on is not None and said.again_on <= facts.day:
            continue
        row: dict[str, object] = {
            "animal_id": goat,
            "tag": facts.animals[goat].tag_number[:50],
            "reason": said.reason,
            "on": said.on.isoformat(),
        }
        if said.again_on is not None:
            row["again_on"] = said.again_on.isoformat()
        rows.append(row)
    return rows


def _given_since(facts: Facts, duty: Task, goats: Sequence[int], out: Settled) -> None:
    """Every goat of the failed treatment still in the shed (``goats``) was treated
    since: like the shed's own treatments, it waits for the crew's Done, and the
    next day's sweep closes it (never one a manager sent back)."""
    last = max((dose.day for goat in goats for dose in facts.acaricide.get(goat, ())), default=None)
    if last is None or last >= facts.day or duty.rejected_at is not None:
        return
    duty.status = TaskStatus.DONE.value
    duty.completed_by_id = None
    duty.completed_at = utcnow()
    duty.title_args = {**(duty.title_args or {}), "closure": ANSWERED_CLOSURE}
    out.closed.append(duty.id)


def _decided(task: Task, check: TickCheck) -> bool:
    """A person did or skipped it since the check's standing verdict (a skip by the
    void of an earlier one decides nothing)."""
    if task.status in _FINISHED:
        at, by = task.completed_at, (task.title_args or {}).get("closure") is None
    elif task.status == TaskStatus.SKIPPED.value:
        at, by = task.skipped_at, task.skipped_by_id is not None and task.skip_reason not in _MOOT
    else:
        return False
    return by and at is not None and check.rechecked_at is not None and at >= check.rechecked_at


__all__ = [
    "ASKED_ALREADY_SKIP_REASON",
    "SHED_ASKS_SKIP_REASON",
    "settle_shed_retreats",
]
