"""Cross-domain private helpers shared by the services submodules."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    QUARANTINE_PROTOCOL_TITLE_KEYS,
    Animal,
    BreedingRecord,
    KiddingRecord,
    PurchaseBatch,
    QuarantineTaskSpec,
    Role,
    Task,
    TaskCategory,
    TaskStatus,
)
from ..permissions import task_role_codes

# Rest length after a doe's litter is weaned (or her no-survivor postpartum
# recovery ends) before the next service: 30 RESTING days covers the
# min-rest/flush window (GOAT_PROFILE.min_rest_flush_days) with margin, so
# the re-breeding prompt lands when she is biologically ready to return to
# the breeding pen.
REBREED_AFTER_RESTING_DAYS = 30


def _clear_task_rejection(task: Task) -> None:
    """Clear rejection metadata when a task leaves its returned-to-PENDING state."""
    task.verification_note = None
    task.rejected_by_id = None
    task.rejected_at = None


async def _pending_tasks_for(
    db: AsyncSession, farm_id: int, for_update: bool = False, **filters: object
) -> list[Task]:
    stmt = select(Task).where(Task.farm_id == farm_id, Task.status == TaskStatus.PENDING.value)
    for key, value in filters.items():
        stmt = stmt.where(getattr(Task, key) == value)
    if for_update:
        # SELECT ... FOR UPDATE serializes against concurrent completions on
        # the same rows (PostgreSQL re-checks the WHERE after the lock wait,
        # so a task flipped non-PENDING meanwhile drops out of the result).
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def _default_role_id_for_category(
    db: AsyncSession, farm_id: int, category: str
) -> int | None:
    """Map a task category to the farm's preset role (MOVER/VET/...), if seeded.

    task_role_codes returns the candidates in priority order; the first
    candidate with a live seeded role wins.
    """
    codes = task_role_codes(category)
    if not codes:
        return None
    result = await db.execute(
        select(Role).where(
            Role.farm_id == farm_id,
            Role.code.in_(codes),
            Role.deleted_at.is_(None),
        )
    )
    # uq_roles_farm_preset_code makes each candidate's cardinality exactly
    # zero-or-one; grouping by code just maps the rows for the priority walk
    # below (first live candidate wins).
    roles_by_code = {role.code: role for role in result.scalars().all()}
    for code in codes:
        role = roles_by_code.get(code)
        if role is not None:
            return role.id
    return None


async def _add_task(
    db: AsyncSession,
    farm_id: int,
    title: str,
    due_date: date,
    category: TaskCategory,
    *,
    animal_id: int | None = None,
    breeding_record_id: int | None = None,
    title_key: str | None = None,
    title_args: dict[str, object] | None = None,
) -> Task:
    """Add one generated duty; ``title_key``/``title_args`` are the client's
    localization contract while ``title`` stays the English fallback.

    It never links a purchase batch: Task.purchase_batch_id marks a step of
    the batch's quarantine protocol, and only _add_protocol_task writes it.
    A duty that is about a batch names it in its title_args (medicine-fu-01
    repair). Everything after the category is keyword-only, so no call can
    shift a positional id into another link."""
    task = Task(
        farm_id=farm_id,
        title=title,
        title_key=title_key,
        title_args=dict(title_args) if title_args is not None else {},
        due_date=due_date,
        category=category.value,
        animal_id=animal_id,
        breeding_record_id=breeding_record_id,
        auto_generated=True,
        assigned_role_id=await _default_role_id_for_category(db, farm_id, category.value),
    )
    db.add(task)
    return task


class ProtocolLinkError(RuntimeError):
    """A duty that is not a step of the batch's quarantine protocol was about
    to carry the batch link (a programming error, never a user's refusal: it
    is no ValueError, which routes turn into a 409)."""


async def _add_protocol_task(
    db: AsyncSession, batch: PurchaseBatch, spec: QuarantineTaskSpec
) -> Task:
    """Add one step of ``batch``'s quarantine protocol (models.quarantine_schedule)
    linked to the batch: the one writer of Task.purchase_batch_id.

    The link is what the day-45 release takes as a prerequisite
    (services.tasks._guard_quarantine_release), what api.tasks.skip refuses
    to skip while anybody of the batch is in quarantine, what
    batch_protocol_state compares with the schedule (the owner's correction
    and health-09's reopen) and what close_quarantine_protocol_if_unoccupied
    closes; api.purchases lists the linked rows as the batch's schedule.
    Refused (ProtocolLinkError): a title_key outside
    QUARANTINE_PROTOCOL_TITLE_KEYS, or a spec built for another batch."""
    if spec["title_key"] not in QUARANTINE_PROTOCOL_TITLE_KEYS:
        raise ProtocolLinkError(
            f"{spec['title_key']!r} is not a quarantine protocol step: name the batch "
            "in title_args instead of linking it"
        )
    if spec["title_args"].get("batch_id") != batch.id:
        raise ProtocolLinkError(
            f"this protocol step was built for batch {spec['title_args'].get('batch_id')!r}, "
            f"not batch {batch.id}"
        )
    task = await _add_task(
        db,
        batch.farm_id,
        spec["title"],
        spec["due_date"],
        TaskCategory(spec["category"]),
        title_key=spec["title_key"],
        title_args=spec["title_args"],
    )
    task.purchase_batch_id = batch.id
    return task


async def add_rebreed_duty(db: AsyncSession, farm_id: int, doe: Animal, due: date) -> Task:
    """The re-breeding prompt itself."""
    return await _add_task(
        db,
        farm_id,
        f"Re-breed {doe.tag_number} (resting complete — flush window done)",
        due,
        TaskCategory.REBREED,
        animal_id=doe.id,
        title_key="rebreed",
        title_args={"tag": doe.tag_number, "due_date": due.isoformat()},
    )


async def _schedule_rebreed(db: AsyncSession, farm_id: int, doe: Animal, due: date) -> None:
    """(Re-)date the doe's re-breeding prompt once her rest begins.

    quarantine-v2 round B, repair 5: a doe that may not be bred (the one exit
    rule, services/exits) gets no prompt, and an open one of hers is dropped;
    services/rebreed gives it back once she may.

    Every RESTING entry that starts a rest — weaning, the no-survivor
    postpartum recovery, and a recorded abortion — funnels here. Dedupe is
    the manual ON-conFLICT equivalent: a still-PENDING REBREED duty for the
    doe is re-dated in place (row-locked like replan_dam_after_last_kid_death's
    reuse) rather than growing a second parallel prompt, so however many
    paths schedule the rest, exactly one re-breeding duty is ever open.
    Replay safety comes from complete_task's non-PENDING no-op: a re-completed
    weaning/postpartum duty never reaches this insert twice. Like every other
    generated duty there is no creator attribution — the linked weaning or
    postpartum row is the audit trail."""
    # Sessions run autoflush=False: persist any pending inserts (a prior
    # _schedule_rebreed in this same transaction) so the dedupe SELECT below
    # sees them — the same flush-before-lookup spawn_next_occurrence needs.
    await db.flush()
    existing = (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == farm_id,
                Task.animal_id == doe.id,
                Task.category == TaskCategory.REBREED.value,
                Task.status == TaskStatus.PENDING.value,
            )
            .with_for_update()
            .order_by(Task.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    from .exits import breeding_problem

    if await breeding_problem(db, doe) is not None:
        if existing is not None:
            from .quarantine_steps import system_skip
            from .rebreed import HELD_SKIP_REASON

            system_skip(existing, HELD_SKIP_REASON)
        return
    if existing is None:
        await add_rebreed_duty(db, farm_id, doe, due)
    else:
        existing.due_date = due
        # Keep the localized render in step with the re-date: clients translate title_key with
        # title_args, so the args must carry the new due date exactly like the fresh-insert path
        # above — a stale arg would render the old date forever.
        existing.title_args = {**existing.title_args, "due_date": due.isoformat()}


async def _load_doe(db: AsyncSession, br: BreedingRecord) -> Animal:
    """``br.doe``, loaded explicitly (async sessions forbid implicit lazy loads).
    doe_id is a non-nullable FK, so a missing row means corrupt data."""
    doe = await db.get(Animal, br.doe_id)
    if doe is None:
        raise ValueError(f"Breeding record {br.id} references missing doe {br.doe_id}")
    return doe


async def _kidding_record_of(db: AsyncSession, br: BreedingRecord) -> KiddingRecord | None:
    """``br.kidding_record`` (one-to-one), loaded explicitly (async sessions
    forbid implicit lazy loads)."""
    result = await db.execute(
        select(KiddingRecord).where(KiddingRecord.breeding_record_id == br.id)
    )
    return result.scalars().first()
