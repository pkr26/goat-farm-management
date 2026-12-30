"""Duty engine: tabbed list (today / overdue / upcoming / awaiting
verification / completed), complete / skip / verify / reject actions, and
manual duty creation.

Port of v1 app/routers/tasks.py. Workers see only duties assigned to their
role or to them personally (the owner sees everything); only the actionable
awaiting-review queue is farm-wide for tasks.verify holders. Completed
history remains assignment-scoped. A tasks.view_all holder (the Farm Manager,
duties-03) sees and may close every duty assigned to a role or a worker,
except on the tablet board (view=worker), which stays their own. A duty
created by anyone but the owner names a role or a worker that can complete
it; an unassigned duty is the owner's own to-do. Duties whose completion
means recording data (ULTRASOUND, KIDDING_DUE, VACCINE, DEWORMING) must be
closed through their linked form, not the bare complete endpoint;
TaskOut.requires_form says so for each duty (duties-05). The
generated monthly weighing round closes only once a weight has been recorded
for it (or is skipped with a reason). Complete and skip take the device's own
time for the action (performed_at, duties-02): a tablet's saved action may
reach the server a day or more after the work, and is dated when it was done
within the bounds services/tasks.py resolve_work_time sets.
"""

from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import CurrentFarm, CurrentMembership, CurrentUser, DbSession, require_perm
from ..models import (
    VERIFICATION_REQUIRED_CATEGORIES,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    Farm,
    FarmMembership,
    Role,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    WeightRecord,
)
from ..permissions import task_role_codes
from ..schemas.common import (
    AWAITS_QUARANTINE_RELEASE_REASON,
    COMMON_ERROR_RESPONSES,
    MAX_INT32_ID,
    MAX_PAGE_OFFSET,
    SKIP_NEVER_REASON,
    SKIP_OWNER_ONLY_REASON,
    TREATMENT_RECORD_REQUIRED_REASON,
    lifecycle_conflict,
    stale_state_conflict,
    standing_quota,
)
from ..schemas.tasks import (
    ManualTaskCategoryStr,
    TaskAssigneeMemberOut,
    TaskAssigneeRoleOut,
    TaskAssigneesOut,
    TaskCompleteIn,
    TaskCompletionIn,
    TaskCreateIn,
    TaskOut,
    TaskRejectIn,
    TaskSkipIn,
    TaskSkipReasonIn,
    TaskTabsOut,
)
from ..services import (
    IdempotencyKey,
    ManualTaskCapacityError,
    actionable_pending_task_predicate,
    complete_task,
    create_manual_task,
    execute_idempotent,
    guard_manual_task_capacity_locked,
    lock_manual_task_queue,
    recurring_successor_needed,
    reject_task,
    resolve_personal_task_role_fallback,
    skip_task,
    task_scope,
    verify_task,
)
from ..services.animals import (
    AwaitsQuarantineReleaseError,
    awaits_batch_release,
    quarantine_kids_of_batch_clause,
    quarantine_occupancy_clause,
)
from ..services.kidding import DEPENDENT_KID_BUCKETS
from ..services.quarantine_steps import ANSWERED_CLOSURE, LEFT_OUT_CLOSURE, lock_quarantine
from ..services.tasks import (
    SKIP_INSTEAD_CLEARANCE,
    SKIP_INSTEAD_REPORT,
    SKIP_INSTEAD_SCHEDULED,
    SKIP_INSTEAD_TEST,
    SkipRule,
    skip_rule,
)
from ..utils import today
from ._shared import (
    TASK_LOADS,
    assignee_label,
    display_tick_drug,
    release_displays,
    task_out,
    task_requires_form,
    tasks_out,
    visible_to,
)

router = APIRouter(prefix="/api/tasks", tags=["tasks"], responses=COMMON_ERROR_RESPONSES)

# What to do instead of skipping a duty nobody may skip (SKIP_NEVER).
SKIP_NEVER_DETAILS = {
    SKIP_INSTEAD_TEST: (
        "A brucellosis or Johne's test is never skipped: take the sample, or mark the goat 'no "
        "sample today' on its form with the reason"
    ),
    SKIP_INSTEAD_CLEARANCE: (
        "The vet's look at this finding is never skipped: the vet clears the finding with a "
        "reference on the goat's quarantine page"
    ),
    SKIP_INSTEAD_REPORT: ("This written report is never skipped: send it, then mark the duty done"),
}

VIEW = Annotated[set[str], Depends(require_perm("tasks.view"))]
CREATE = Annotated[set[str], Depends(require_perm("tasks.create"))]
COMPLETE = Annotated[set[str], Depends(require_perm("tasks.complete"))]
VERIFY = Annotated[set[str], Depends(require_perm("tasks.verify"))]
TaskListView = Literal["all", "today", "overdue", "upcoming", "awaiting", "completed", "worker"]

# The monthly herd weighing round (services/cadence.py
# ``monthly_weighing_round``), and since duties-fu-03 any manual herd-level
# WEIGHING duty, closes on weights, not on a bare Done: it
# completes only once the farm holds at least one weight dated from this many
# days before the round's due date up to today (before today instead, for a
# one-off manual duty closed ahead of its due date). The lead takes a farm that
# weighs a few days before the sweep issues the round. Skipping with a reason
# stays open, so a farm with a broken scale closes the round honestly.
WEIGHING_EVIDENCE_LEAD_DAYS = 7
# 409 detail for that refusal, byte-pinned in the frontend's
# server-error-phrases.ts (serverErrors.weighingNeedsWeights).
WEIGHING_NEEDS_WEIGHTS_DETAIL = (
    "Record the weights first (animal page › Record weight), or skip this round with a reason"
)

# 400s from POST /api/tasks (duties-03), byte-pinned in the frontend's
# server-error-phrases.ts (tasks.form.assignmentRequired, .cannotComplete).
# Anyone but the owner names who does the duty: an unassigned duty is the
# owner's own to-do, so a manager's used to vanish from his board and reach
# no worker (be-tasks-2).
ASSIGNMENT_REQUIRED_DETAIL = "Choose a role or a worker for this duty"
# A role (or a worker's role) without tasks.view + tasks.complete would get a
# duty nobody it reaches can close (the read-only Auditor holds no complete).
CANNOT_COMPLETE_DETAIL = "This role cannot complete duties"
# What a role needs to see and close a duty.
DUTY_ASSIGNEE_PERMISSIONS = frozenset({"tasks.view", "tasks.complete"})
# The categories a manual duty may take (schemas.tasks.ManualTaskCategoryStr).
MANUAL_TASK_CATEGORIES: tuple[ManualTaskCategoryStr, ...] = ("FEED", "CLEANING", "OTHER")


def role_can_complete_duties(role: Role) -> bool:
    """The role's members can see and close a duty (permission_set is empty
    for a tombstoned role)."""
    return role.permission_set() >= DUTY_ASSIGNEE_PERMISSIONS


# Display enrichment loads (TASK_LOADS), task_action_url, task_requires_form,
# task_out and visible_to live in `._shared` — single source of truth shared
# with the dashboard/breeding/kidding/health routers.


async def _guard_manual_task_capacity_locked(db: AsyncSession, farm: Farm) -> None:
    """Bound outstanding manual duties while the caller holds the Farm lock.

    Creation, verification rejection, and the successor a verification of a
    legacy occurrence (completed before duties-01, with none yet) spawns can
    each add one PENDING manual row.
    Requiring their shared Farm lock before any Task lock makes the count/update
    invariant concurrency-safe and keeps recurring completion's successor
    insert on the same canonical Farm -> Animal -> Task lock path.
    """
    try:
        await guard_manual_task_capacity_locked(db, farm)
    except ManualTaskCapacityError as exc:
        raise standing_quota(
            detail=str(exc),
        ) from None


async def _lock_farm_for_recurring_transition(
    db: AsyncSession,
    farm: Farm,
    task_id: int,
) -> None:
    """Lock Farm before rows touched by a transition that can spawn a Task.

    ``recur_days`` has no mutation endpoint, so a lock-free scalar discovery is
    sufficient to decide whether the immutable series flag requires the Farm
    lock. The Task itself is reloaded and locked by the caller afterward.
    """
    if not 1 <= task_id <= MAX_INT32_ID:
        return
    recurrence = (
        await db.execute(select(Task.recur_days).where(Task.id == task_id, Task.farm_id == farm.id))
    ).one_or_none()
    if recurrence is not None and recurrence.recur_days is not None:
        await lock_manual_task_queue(db, farm)


async def _lock_queue_for_quarantine_release(
    db: AsyncSession,
    farm: Farm,
    task_id: int,
) -> None:
    """Take the manual-duty queue mutex before a batch release's animal locks.

    A release now adds tasks of its own (hfu-02): the catch-up round for the
    CCPP/HS the herd had during quarantine, and the successor of a recurring
    herd round the released animals' protocol doses complete. Like every
    task-spawning transition it takes the mutex first (FARM -> ANIMAL ->
    TASK); the mutex also serializes the release with the cadence sweep and
    with round starts, so no round is declared from the batch's pre-release
    buckets while the release runs. Category and batch link are immutable, so
    the lock-free discovery read is safe.
    """
    if not 1 <= task_id <= MAX_INT32_ID:
        return
    target = (
        await db.execute(
            select(Task.category, Task.purchase_batch_id).where(
                Task.id == task_id, Task.farm_id == farm.id
            )
        )
    ).one_or_none()
    if (
        target is not None
        and target.category == TaskCategory.BUCKET_MOVE.value
        and target.purchase_batch_id is not None
    ):
        await lock_manual_task_queue(db, farm)


async def _get_task(
    db: AsyncSession, farm: Farm, task_id: int, *, for_update: bool = False
) -> Task:
    # Ids above the int4 PK ceiling cannot exist — 404, never an asyncpg
    # int32 DataError (500).
    if not 1 <= task_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Task not found")
    stmt = select(Task).options(*TASK_LOADS).where(Task.id == task_id, Task.farm_id == farm.id)
    if for_update:
        # SELECT ... FOR UPDATE: concurrent complete/skip/verify/reject calls
        # serialize on the row — the loser re-reads the committed status and
        # fails its state check instead of re-applying the side effects
        # (bucket moves, spawned occurrences) a second time.
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()
    if task is None or task.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


async def _lock_completion_animals(
    db: AsyncSession,
    farm: Farm,
    task_id: int,
) -> list[Animal]:
    """Pre-lock every animal a completion can mutate or whose cohort must stay stable.

    The scalar task read intentionally takes no row lock; it only discovers
    the immutable target columns needed to acquire the canonical first locks.
    The caller locks and re-checks the Task afterwards. Every multi-animal
    scope uses one ordered SELECT so overlapping quarantine/weaning requests
    cannot lock the same goats in opposite orders. A batch release then takes
    one more ordered SELECT for the kids born in quarantine that a kidding
    committed while the first one waited (breeding-01).
    """
    if not 1 <= task_id <= MAX_INT32_ID:
        return []
    target = (
        await db.execute(
            select(
                Task.category,
                Task.animal_id,
                Task.purchase_batch_id,
                Task.title_key,
            ).where(Task.id == task_id, Task.farm_id == farm.id)
        )
    ).one_or_none()
    if target is None:
        return []

    batch_lock_id: int | None = None
    # quarantine-v2 round B, repair 5 (R89, IR36): the settle step runs after
    # a write to one of its own duties, and the release settles the shed first:
    # their goats and the farm's ward are held before the duty's own row.
    of_the_ward = _is_settled_duty(target.title_key) or (
        target.purchase_batch_id is not None and target.category == TaskCategory.BUCKET_MOVE.value
    )
    if of_the_ward and target.purchase_batch_id is not None:
        batch_lock_id = int(target.purchase_batch_id)
        # The batch's ACTIVE animals and, in the same ordered statement, the
        # kids born in quarantine to them (breeding-01): the release moves
        # those too, and they belong to no batch.
        animal_filter = or_(
            and_(
                Animal.purchase_batch_id == target.purchase_batch_id,
                Animal.status == AnimalStatus.ACTIVE.value,
            ),
            quarantine_kids_of_batch_clause(batch_lock_id),
        )
    elif target.category == TaskCategory.WEANING.value and target.animal_id is not None:
        # Kids await weaning in RECOVERY with the dam; the completion's
        # weaning branch moves exactly those animals, and an animal the route
        # never locked can never be moved by the completion. A litter born in
        # quarantine waits in QUARANTINE until the batch release moves it to
        # RECOVERY with the dam (breeding-01), so lock those kids too: when a
        # release holds the dam and her kids while this statement waits, its
        # snapshot still has them in QUARANTINE. Locked here, each kid row is
        # re-checked at its committed RECOVERY version once the release
        # commits, and the weaning takes the kids with their dam. Matching
        # RECOVERY alone would return the released dam without them: she
        # would rest and they would be left behind in RECOVERY. A dam still
        # awaiting her batch's release is refused by the completion, and the
        # weaning of any other dam moves only kids in RECOVERY, so a kid
        # locked in QUARANTINE is never moved.
        young_buckets = DEPENDENT_KID_BUCKETS
        animal_filter = or_(
            Animal.id == target.animal_id,
            and_(
                Animal.dam_id == target.animal_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.current_bucket.in_(young_buckets),
            ),
        )
    elif target.animal_id is not None:
        animal_filter = Animal.id == target.animal_id
    else:
        if of_the_ward:
            await lock_quarantine(db, farm.id, target.purchase_batch_id)
        return []

    locked_animals = list(
        (
            await db.execute(
                select(Animal)
                .where(Animal.farm_id == farm.id, animal_filter)
                .order_by(Animal.id)
                .with_for_update()
            )
        ).scalars()
    )

    if batch_lock_id is not None:
        # breeding-01: the statement above finds its rows in the snapshot it
        # started with. A kidding of a batch dam that held her row (kiddings
        # lock the parents first) and committed while that statement waited
        # for it hands back the dam re-checked, but never the kids it
        # inserted: the release would move her to RECOVERY and leave them in
        # QUARANTINE behind a DONE release duty. Now that every bought animal
        # of the batch is locked, no further kid of theirs can be inserted
        # (the kidding's parent lock and the kid's dam FK KEY SHARE both wait
        # for this transaction), so one more statement, with a fresh
        # snapshot, sees every kid born in quarantine to them. Rows already
        # held are re-locked at no cost and merged by id.
        late_kids = (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm.id,
                    quarantine_kids_of_batch_clause(batch_lock_id),
                )
                .order_by(Animal.id)
                .with_for_update()
            )
        ).scalars()
        by_id = {animal.id: animal for animal in locked_animals}
        by_id.update({kid.id: kid for kid in late_kids})
        locked_animals = [by_id[animal_id] for animal_id in sorted(by_id)]

    # Serialize against close_quarantine_protocol_if_unoccupied, which locks
    # animal -> batch -> tasks (ascending id). This path then locks the
    # release duty — always the HIGHEST id in the protocol series — before
    # _guard_quarantine_release locks its siblings ascending, i.e. the exact
    # inverse. The paths normally serialize on the batch's ACTIVE animals
    # first, but the closure runs precisely when nobody is left in quarantine
    # (or in the herd), so no animal row can order the pair. Taking the batch
    # row here supplies the stable shared animal -> batch -> task order even
    # at zero occupancy.
    if of_the_ward:
        await lock_quarantine(db, farm.id, target.purchase_batch_id)

    return locked_animals


def _is_settled_duty(title_key: str | None) -> bool:
    """A duty the settle step keeps: what a person decided on it is read back
    (services/quarantine_wants.read_decisions). A scheduled step of a batch's
    protocol decides nothing there, so its Done waits for no one."""
    from ..services.quarantine_wants import OWNED_KEYS
    from ..services.test_results import BRUCELLOSIS_HOME_HERD_TEST_KEY, HERD_TEST_SAMPLE_KEY

    return title_key in {
        *OWNED_KEYS,
        HERD_TEST_SAMPLE_KEY,
        BRUCELLOSIS_HOME_HERD_TEST_KEY,
    }


async def _settle_after(db: AsyncSession, farm: Farm, user: User, task: Task) -> None:
    """The one settle step, after a write to a quarantine duty (IR22): what a
    person's Done, skip or 'sent back' decided is read back from the duty. None
    of the three gives a dose or a count (their forms record those), so the
    batches' dose plans wait for the next record or sweep, as they always
    have."""
    from ..services.quarantine_facts import named_goats
    from ..services.quarantine_settle import settle_quarantine

    if not _is_settled_duty(task.title_key):
        return
    await settle_quarantine(
        db,
        farm.id,
        day=today(farm.timezone),
        actor_id=user.id,
        animal_ids=named_goats(task),
        plan="NOTHING",
    )
    # The settle step read the duties again: load what the response shows.
    await db.execute(
        select(Task)
        .options(*TASK_LOADS)
        .where(Task.id == task.id, Task.farm_id == farm.id)
        .execution_options(populate_existing=True)
    )


def _closed_as_answered(task: Task) -> bool:
    """The system closed this duty because every goat it names was seen to, or was
    left out of it with a reason (services/quarantine_settle)."""
    closure = (task.title_args or {}).get("closure")
    if task.status == TaskStatus.SKIPPED.value:
        return task.skipped_by_id is None and closure == LEFT_OUT_CLOSURE
    return (
        task.status == TaskStatus.DONE.value
        and task.completed_by_id is None
        and closure == ANSWERED_CLOSURE
    )


async def _lock_task_batch(db: AsyncSession, farm: Farm, task_id: int) -> int | None:
    """Hold a batch duty's purchase batch row before the duty's own row.

    health-09: whether a batch's protocol can be skipped depends on who is in
    QUARANTINE, and bucket membership is not monotonic: an owner's
    correction can bring a batch animal back in. Every write that moves a
    batch animal across the quarantine fence or closes the protocol (the
    correction and its re-entry, the release, close_quarantine_protocol_if_
    unoccupied) holds this row FOR UPDATE, so the skip guard reads occupancy
    under it, taken before the Task as Animal -> Batch -> Task orders it.

    Repair 5 (IR36): the batch row is taken after the farm's ward lock, like
    every quarantine write's (services/quarantine_steps.lock_quarantine), so a
    linked dose (which holds its duty, then inserts its record against this
    row) and a skip queue on the ward instead of crossing. The batch link is
    immutable, so the lock-free discovery read is safe. Returns the locked
    batch's id.
    """
    if not 1 <= task_id <= MAX_INT32_ID:
        return None
    batch_id = (
        await db.execute(
            select(Task.purchase_batch_id).where(Task.id == task_id, Task.farm_id == farm.id)
        )
    ).scalar_one_or_none()
    if batch_id is None:
        return None
    await lock_quarantine(db, farm.id, int(batch_id))
    return int(batch_id)


async def _batch_quarantine_occupied(db: AsyncSession, farm: Farm, purchase_batch_id: int) -> bool:
    """Does anyone still sit out the purchase batch's quarantine: one of its
    ACTIVE animals in QUARANTINE, or a kid born there to one of them that
    only the batch's release can move on (breeding-01)? health-09: a batch
    animal the owner's correction took out of quarantine no longer counts.
    The caller holds the batch row (_lock_task_batch)."""
    remaining = (
        await db.execute(
            select(Animal.id)
            .where(Animal.farm_id == farm.id, quarantine_occupancy_clause(purchase_batch_id))
            .limit(1)
        )
    ).scalar_one_or_none()
    return remaining is not None


def _is_herd_weighing_round(task: Task) -> bool:
    """A herd-level weighing duty (no animal, no purchase batch): the monthly
    round the cadence sweep issues, or a manual one (duties-fu-03). A manual
    duty weighing one animal is not bound to the farm's weights."""
    return (
        task.category == TaskCategory.WEIGHING.value
        and task.animal_id is None
        and task.purchase_batch_id is None
    )


async def _farm_has_round_weights(db: AsyncSession, farm: Farm, task: Task) -> bool:
    """Does the farm hold a weight dated inside the round's evidence window?

    The window runs from WEIGHING_EVIDENCE_LEAD_DAYS before the round's due
    date through the farm's today, so an overdue round takes weights recorded
    after its due date. A one-off manual duty may be closed before its due
    date (complete() fences only generated and repeating duties), so the
    window starts from the earlier of the due date and today: a duty weighed
    ten days early takes the weights of the last WEIGHING_EVIDENCE_LEAD_DAYS
    instead of an empty window no weight could ever fill. The generated round
    and repeating occurrences reach this check only once due, where the
    earlier date is the due date. This is an evidence floor (one weight), not
    a coverage check. The probe is tenant-scoped by farm_id and lock-free: no
    API route or retention pass deletes a weight record, so one seen here
    stays.
    """
    farm_today = today(farm.timezone)
    window_start = min(task.due_date, farm_today) - timedelta(days=WEIGHING_EVIDENCE_LEAD_DAYS)
    probe = (
        await db.execute(
            select(WeightRecord.id)
            .where(
                WeightRecord.farm_id == farm.id,
                WeightRecord.date >= window_start,
                WeightRecord.date <= farm_today,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


def _require_locked_linked_animal_active(task: Task, locked_animals: list[Animal]) -> None:
    """Reject direct actions on legacy pending duties for inactive animals."""
    if task.animal_id is not None and not any(
        animal.id == task.animal_id and animal.status == AnimalStatus.ACTIVE.value
        for animal in locked_animals
    ):
        # Status changes normally sweep pending duties, and task lists hide
        # any legacy residue. Re-check under the canonical Animal -> Task locks
        # so a direct/forged completion or recurring skip cannot act or spawn.
        raise lifecycle_conflict(detail="This duty's animal is no longer active")


@router.get("")
async def list_tasks(
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: VIEW,
    active_limit: Annotated[int, Query(ge=1, le=200)] = 100,
    today_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    overdue_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    upcoming_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    awaiting_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    completed_limit: Annotated[int, Query(ge=1, le=200)] = 100,
    completed_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    view: Annotated[
        TaskListView,
        Query(
            description=(
                "Rows to return. Counts for every tab are always included; "
                "worker returns only today and overdue. 'all' is the legacy compatibility mode."
            )
        ),
    ] = "all",
) -> TaskTabsOut:
    """All tab counts plus the requested deterministic row pages.

    This read-only endpoint uses recurring duties materialized by the background
    cadence sweep. ``all`` preserves the existing multi-page response for older
    clients. Interactive clients select one tab, while the worker board uses the
    two-page ``worker`` view."""
    now = today(farm.timezone)
    # The tablet board (view=worker) is always the caller's own duties, so a
    # Farm Manager or Cleaner Manager on the shed tablet never gets the whole
    # farm's. Every other view is the caller's full scope: the whole team's
    # duties for a tasks.view_all holder (duties-03).
    scoped = await task_scope(db, farm, user, perms=None if view == "worker" else perms)
    pending = scoped.where(actionable_pending_task_predicate()).options(*TASK_LOADS)

    # Only the actionable review queue is farm-wide for tasks.verify holders.
    # Historical rows retain normal assignment scope; verification authority
    # is not permission to enumerate other teams' titles, assignees or goats.
    can_verify = "tasks.verify" in perms
    awaiting_base = (
        select(Task).where(Task.farm_id == farm.id).options(*TASK_LOADS)
        if can_verify
        else scoped.options(*TASK_LOADS)
    )
    done_base = awaiting_base.where(Task.status == TaskStatus.DONE.value)

    today_query = pending.where(Task.due_date == now)
    overdue_query = pending.where(Task.due_date < now)
    upcoming_query = pending.where(Task.due_date > now)

    # One conditional aggregate replaces five serial count round trips. The
    # ordinary visibility scope supplies today/overdue/upcoming/completed. A
    # verifier's awaiting queue is intentionally farm-wide, so that one count
    # is a scalar subquery (still in this same SQL statement) only for that
    # permission shape.
    scoped_rows = scoped.order_by(None).subquery()
    columns = scoped_rows.c
    active_linked_animal = (
        select(Animal.id)
        .where(
            Animal.id == columns.animal_id,
            Animal.farm_id == columns.farm_id,
            Animal.status == AnimalStatus.ACTIVE.value,
        )
        .exists()
    )
    pending_count_filter = and_(
        columns.status == TaskStatus.PENDING.value,
        or_(columns.animal_id.is_(None), active_linked_animal),
    )
    awaiting_count_filter = and_(
        columns.status == TaskStatus.DONE.value,
        columns.category.in_(VERIFICATION_REQUIRED_CATEGORIES),
    )
    completed_count_filter = and_(
        columns.status.in_(
            [TaskStatus.DONE.value, TaskStatus.VERIFIED.value, TaskStatus.SKIPPED.value]
        ),
        or_(
            columns.status == TaskStatus.SKIPPED.value,
            columns.status == TaskStatus.VERIFIED.value,
            columns.category.notin_(VERIFICATION_REQUIRED_CATEGORIES),
        ),
    )
    awaiting_total_expression = (
        select(func.count())
        .select_from(Task)
        .where(Task.farm_id == farm.id, Task.awaiting_verification_clause())
        .scalar_subquery()
        if can_verify
        else func.count().filter(awaiting_count_filter)
    )
    counts = (
        await db.execute(
            select(
                func.count()
                .filter(and_(pending_count_filter, columns.due_date == now))
                .label("today_total"),
                func.count()
                .filter(and_(pending_count_filter, columns.due_date < now))
                .label("overdue_total"),
                func.count()
                .filter(and_(pending_count_filter, columns.due_date > now))
                .label("upcoming_total"),
                awaiting_total_expression.label("awaiting_total"),
                func.count().filter(completed_count_filter).label("completed_total"),
            ).select_from(scoped_rows)
        )
    ).one()
    today_total = int(counts.today_total)
    overdue_total = int(counts.overdue_total)
    upcoming_total = int(counts.upcoming_total)
    awaiting_total = int(counts.awaiting_total)
    completed_total = int(counts.completed_total)

    today_rows: list[Task] = []
    overdue_rows: list[Task] = []
    upcoming_rows: list[Task] = []
    awaiting: list[Task] = []
    completed: list[Task] = []
    if view in ("all", "today", "worker"):
        today_rows = list(
            (
                await db.execute(
                    today_query.order_by(Task.id).offset(today_offset).limit(active_limit)
                )
            ).scalars()
        )
    if view in ("all", "overdue", "worker"):
        overdue_rows = list(
            (
                await db.execute(
                    overdue_query.order_by(Task.due_date, Task.id)
                    .offset(overdue_offset)
                    .limit(active_limit)
                )
            ).scalars()
        )
    if view in ("all", "upcoming"):
        upcoming_rows = list(
            (
                await db.execute(
                    upcoming_query.order_by(Task.due_date, Task.id)
                    .offset(upcoming_offset)
                    .limit(active_limit)
                )
            ).scalars()
        )
    # Awaiting verification (see Task.awaiting_verification_clause) — filtered
    # in SQL, not by loading the whole DONE pile.
    awaiting_query = done_base.where(Task.awaiting_verification_clause())
    if view in ("all", "awaiting"):
        awaiting = list(
            (
                await db.execute(
                    awaiting_query.order_by(Task.completed_at.desc(), Task.id.desc())
                    .offset(awaiting_offset)
                    .limit(active_limit)
                )
            ).scalars()
        )
    # The completed-tab predicate runs in SQL BEFORE the 100-row cap: skipped
    # duties (owner sees them), duties needing no verification, and verified
    # ones — previously the newest 100 rows were filtered in Python, so a DONE
    # pile dominated by unverified CLEANING rows starved the tab.
    finished = scoped.options(*TASK_LOADS).where(
        Task.status.in_(
            [TaskStatus.DONE.value, TaskStatus.VERIFIED.value, TaskStatus.SKIPPED.value]
        ),
        or_(
            Task.status == TaskStatus.SKIPPED.value,
            Task.status == TaskStatus.VERIFIED.value,
            Task.category.notin_(VERIFICATION_REQUIRED_CATEGORIES),
        ),
    )
    # Order on the instant the row actually finished, which is what the UI
    # renders: a SKIPPED duty only carries skipped_at, and PostgreSQL sorts the
    # resulting NULL completed_at FIRST under DESC — so every bulk service-side
    # skip (sale/death sweeps, aborted pregnancies) would otherwise monopolise
    # page 1 ahead of genuinely completed work.
    finished_at = case(
        (Task.status == TaskStatus.SKIPPED.value, Task.skipped_at),
        else_=Task.completed_at,
    )
    if view in ("all", "completed"):
        completed = list(
            (
                await db.execute(
                    finished.order_by(finished_at.desc(), Task.id.desc())
                    .offset(completed_offset)
                    .limit(completed_limit)
                )
            ).scalars()
        )
    # animals-fu-01: the pending release duties on these pages name their
    # pens and exceptions from one batched read of their batches.
    releases = await release_displays(db, farm, [*today_rows, *overdue_rows, *upcoming_rows])
    # medicine-fu-01: a PENDING external-parasite check names the farm's
    # current tick drug (read once, only when one is on these pages).
    tick_drug = await display_tick_drug(db, farm, [*today_rows, *overdue_rows, *upcoming_rows])
    return TaskTabsOut(
        today=[task_out(t, releases.get(t.id), tick_drug) for t in today_rows],
        overdue=[task_out(t, releases.get(t.id), tick_drug) for t in overdue_rows],
        upcoming=[task_out(t, releases.get(t.id), tick_drug) for t in upcoming_rows],
        awaiting=[task_out(t) for t in awaiting],
        completed=[task_out(t) for t in completed],
        today_total=today_total,
        today_offset=today_offset,
        overdue_total=overdue_total,
        overdue_offset=overdue_offset,
        upcoming_total=upcoming_total,
        upcoming_offset=upcoming_offset,
        awaiting_total=awaiting_total,
        awaiting_offset=awaiting_offset,
        active_limit=active_limit,
        completed_total=completed_total,
        completed_limit=completed_limit,
        completed_offset=completed_offset,
    )


@router.get("/assignees")
async def list_task_assignees(
    db: DbSession,
    farm: CurrentFarm,
    _perms: CREATE,
) -> TaskAssigneesOut:
    """Who a new duty can be given to: the New-duty dialog's directory.

    Declared before GET /{task_id}, so 'assignees' is never read as an id.
    Every tasks.create holder reads it: the Farm Manager creates duties but
    holds no team.manage, and GET /api/team (which carries emails and
    credentials state) is behind team.manage. Live roles come with whether
    their members can complete duties; members are the active workers of a
    live role on a live account, named by assignee_label, never by email or
    phone. category_roles names the role a generated duty of each manual
    category routes to (TASK_CATEGORY_ROLE_MAP), for the dialog to preselect.
    """
    roles = list(
        (
            await db.execute(
                select(Role)
                .where(Role.farm_id == farm.id, Role.deleted_at.is_(None))
                .order_by(Role.name, Role.id)
            )
        ).scalars()
    )
    member_rows = (
        await db.execute(
            select(User, FarmMembership.role_id, Role.name)
            .join(FarmMembership, FarmMembership.user_id == User.id)
            .join(Role, Role.id == FarmMembership.role_id)
            .where(
                FarmMembership.farm_id == farm.id,
                FarmMembership.is_active.is_(True),
                User.deleted_at.is_(None),
                Role.farm_id == farm.id,
                Role.deleted_at.is_(None),
            )
            .order_by(User.name.asc().nulls_last(), User.id)
        )
    ).all()
    completing_by_code = {
        role.code: role.id for role in roles if role.code and role_can_complete_duties(role)
    }
    category_roles: dict[str, int] = {}
    for category in MANUAL_TASK_CATEGORIES:
        for code in task_role_codes(category):
            if code in completing_by_code:
                category_roles[category] = completing_by_code[code]
                break
    return TaskAssigneesOut(
        roles=[
            TaskAssigneeRoleOut(
                id=role.id,
                name=role.name,
                code=role.code,
                can_complete=role_can_complete_duties(role),
            )
            for role in roles
        ],
        members=[
            TaskAssigneeMemberOut(
                user_id=member.id,
                label=assignee_label(member) or f"Worker #{member.id}",
                role_id=member_role_id,
                role_name=role_name,
            )
            for member, member_role_id, role_name in member_rows
        ],
        category_roles=category_roles,
    )


@router.get("/{task_id}")
async def get_task(
    task_id: int,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: VIEW,
) -> TaskOut:
    """Resolve one visible farm task independently of bounded tab pages.

    A tasks.view_all holder resolves any team duty (duties-03): the deep link
    the board and the health form follow."""
    if not 1 <= task_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Task not found")
    scoped = (await task_scope(db, farm, user, perms=perms)).options(*TASK_LOADS)
    task = (await db.execute(scoped.where(Task.id == task_id))).scalar_one_or_none()
    if task is None:
        # Missing, cross-farm and assignment-inaccessible tasks deliberately
        # share one response: a deep link only resolves data already visible
        # to this caller's tasks scope.
        raise HTTPException(status_code=404, detail="Task not found")
    (out,) = await tasks_out(db, farm, [task])
    return out


@router.post("", status_code=201)
async def create_task(
    payload: TaskCreateIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: CREATE,
    idempotency_key: IdempotencyKey = None,
) -> TaskOut:
    """Create a manual duty with explicit, farm-scoped assignments.

    Assignment is operational state, not optional enrichment.  Silently
    dropping an invalid worker or role leaves an apparently successful duty
    visible only to the owner, so reject stale, inactive, and cross-farm
    references instead. For the same reason (duties-03) anyone but the owner
    names a role or a worker (400 otherwise; GET /api/tasks/assignees lists
    them), and the role, or the worker's role, must hold tasks.view and
    tasks.complete, so no duty reaches only people who cannot close it. An
    unassigned duty is the owner's own to-do.
    """

    async def mutate() -> TaskOut:
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="Title is required")
        if (
            payload.assigned_role_id is None
            and payload.assigned_user_id is None
            and farm.owner_id != user.id
        ):
            raise HTTPException(status_code=400, detail=ASSIGNMENT_REQUIRED_DETAIL)
        # Every distinct-key creation takes the farm row before counting. Two
        # requests at the boundary cannot both observe the final free slot.
        await _guard_manual_task_capacity_locked(db, farm)

        # Canonical assignment lock order is Farm -> Animal -> target
        # Membership -> User -> Role. The locks are held through the domain
        # commit, making every ACTIVE/non-tombstone/role check durable against
        # concurrent animal removal, account deletion, worker deactivation,
        # role reassignment, and role tombstoning.
        animal_id = None
        if payload.animal_id is not None and payload.animal_id <= MAX_INT32_ID:
            linked_animal = (
                await db.execute(
                    select(Animal)
                    .where(
                        Animal.id == payload.animal_id,
                        Animal.farm_id == farm.id,
                        Animal.status == AnimalStatus.ACTIVE.value,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if linked_animal is not None:
                animal_id = linked_animal.id
        if payload.animal_id is not None and animal_id is None:
            raise HTTPException(
                status_code=400, detail="Assigned animal is not active on this farm"
            )

        worker_id = None
        worker_membership = None
        if payload.assigned_user_id is not None:
            worker_membership = (
                (
                    await db.execute(
                        select(FarmMembership)
                        .where(
                            FarmMembership.farm_id == farm.id,
                            FarmMembership.user_id == payload.assigned_user_id,
                            FarmMembership.is_active.is_(True),
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
                if payload.assigned_user_id <= MAX_INT32_ID
                else None
            )
            if worker_membership is None:
                raise HTTPException(
                    status_code=400,
                    detail="Assigned worker is not an active member of this farm",
                )
            target_user = (
                await db.execute(
                    select(User)
                    .where(
                        User.id == worker_membership.user_id,
                        User.deleted_at.is_(None),
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if target_user is None:
                raise HTTPException(
                    status_code=400,
                    detail="Assigned worker is not an active member of this farm",
                )
            worker_id = worker_membership.user_id

        requested_role_id = payload.assigned_role_id
        effective_role_id = requested_role_id or (
            worker_membership.role_id if worker_membership is not None else None
        )
        role_id = None
        role: Role | None = None
        if effective_role_id is not None:
            role = (
                (
                    await db.execute(
                        select(Role)
                        .where(
                            Role.id == effective_role_id,
                            Role.farm_id == farm.id,
                            Role.deleted_at.is_(None),
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
                if effective_role_id <= MAX_INT32_ID
                else None
            )
            if role is None:
                detail = (
                    "Assigned role is not on this farm"
                    if requested_role_id is not None
                    else "Assigned worker's role is no longer active on this farm"
                )
                raise HTTPException(status_code=400, detail=detail)
            role_id = role.id

        if (
            worker_membership is not None
            and requested_role_id is not None
            and worker_membership.role_id != role_id
        ):
            raise HTTPException(
                status_code=400,
                detail="Assigned worker does not hold the assigned role",
            )
        # The role is held FOR SHARE above, so a concurrent edit of its
        # permissions serializes with this check. A worker with no role at all
        # holds no permission either.
        if (role is not None and not role_can_complete_duties(role)) or (
            worker_membership is not None and role is None
        ):
            raise HTTPException(status_code=400, detail=CANNOT_COMPLETE_DETAIL)

        try:
            task = await create_manual_task(
                db,
                farm,
                title,
                payload.due_date,
                payload.category,
                animal_id=animal_id,
                assigned_role_id=role_id,
                assigned_user_id=worker_id,
                recur_days=payload.recur_days,
                created_by_id=user.id,
            )
            # Re-fetch with TASK_LOADS while the idempotency transaction is
            # still open so its exact first response is persisted atomically.
            return task_out(await _get_task(db, farm, task.id))
        except IntegrityError:
            raise stale_state_conflict(
                detail="Task assignment changed; refresh the team list and try again",
            ) from None

    # Take the queue mutex before the idempotency claim inserts its FK to Farm,
    # so the count/create invariant inside mutate() is serialized farm-wide.
    # Replays still bypass the count/mutation after this constant lock.
    await lock_manual_task_queue(db, farm)
    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="tasks.create",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=TaskOut,
        mutate=mutate,
    )


@router.post("/{task_id}/complete")
async def complete(
    task_id: int,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    membership: CurrentMembership,
    perms: COMPLETE,
    payload: Annotated[TaskCompletionIn | None, Body()] = None,
    idempotency_key: IdempotencyKey = None,
) -> TaskOut:
    # The tablet's offline queue retries this mutation; an optional Idempotency-Key turns a retry
    # into the original response instead of a fresh 409 "not pending".
    # duties-02: the optional body carries when the work was done on the
    # device (performed_at). The server bounds it (resolve_work_time); the
    # "not due yet" fence and the weighing round's evidence window below keep
    # the server's own today.
    performed_at = payload.performed_at if payload is not None else None

    async def mutate() -> TaskOut:
        # A recurrence inserts another Task and therefore starts with FARM. The
        # remainder of the canonical order is every affected ANIMAL (ascending id)
        # -> TASK. Non-recurring transitions avoid the farm-wide lock.
        # This includes batch quarantine release and a weaning doe plus all of her
        # eligible kids, not only Task.animal_id.
        await _lock_farm_for_recurring_transition(db, farm, task_id)
        await _lock_queue_for_quarantine_release(db, farm, task_id)
        locked_animals = await _lock_completion_animals(db, farm, task_id)
        task = await _get_task(db, farm, task_id, for_update=True)
        if task.status != TaskStatus.PENDING.value:
            if _closed_as_answered(task):
                # quarantine-v2 round B, repair 5: a tablet's Done, tapped while
                # it was offline, of a duty the system closed meanwhile because
                # every goat it names was seen to: it is done, not an error.
                return task_out(task)
            raise lifecycle_conflict(detail="Task is not pending")
        _require_locked_linked_animal_active(task, locked_animals)
        try:
            await resolve_personal_task_role_fallback(db, task)
        except ValueError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        # A tasks.view_all holder may close a team duty (duties-03) and is
        # recorded as the one who did it, as the owner is.
        if not await visible_to(db, task, user, farm, membership, perms=perms, lock_assignee=True):
            raise HTTPException(status_code=403, detail="This duty is not assigned to you")
        # Form-linked duties must be closed via their form — a bare call would
        # skip recording the ultrasound/kidding/health data. task_requires_form
        # (api/_shared.py) is the one rule: TaskOut.requires_form publishes the
        # same answer, so the boards never offer a Done this refuses
        # (duties-05). It covers every well-formed row through its form link
        # and, by category, a generated row that lost its link, whose bare
        # completion would silently close a data-capture duty with no data.
        if task_requires_form(task):
            raise lifecycle_conflict(detail="Use the linked form to complete this duty")
        # quarantine-v2 round B, repair 5: a treatment step names the goats its
        # evidence asks today, so it is settled before its Done is judged; its
        # coverage says from which day each goat's next dose is good, so it
        # replaces the due-date check below.
        from ..services.test_results import TREATMENT_STEP_SUBSTANCES

        treatment_step = (task.title_key or "") in TREATMENT_STEP_SUBSTANCES
        if treatment_step:
            await _settle_after(db, farm, user, task)
            if _closed_as_answered(task):
                return task_out(task)
            if task.status != TaskStatus.PENDING.value:
                raise lifecycle_conflict(detail="Task is not pending")
        # Auto-generated duties (quarantine release, weaning, ...) and every
        # recurring occurrence unlock on their due date. A one-off manual duty may
        # still be closed early, but completing a freshly spawned recurrence early
        # must not manufacture another future PENDING row.
        if (
            not treatment_step
            and (task.auto_generated or task.recur_days is not None)
            and task.due_date > today(farm.timezone)
        ):
            raise lifecycle_conflict(detail="This duty is not due yet")
        # A herd weighing duty records weights: a bare Done with none
        # recorded would close it with weight_records unchanged, so rations,
        # the 22 kg doeling and 24 kg sale lines keep reading old weights.
        # Skip (with a reason) remains the honest close when it cannot be done.
        # The tablet answers this refusal with its own sentence (hand the
        # weigh sheet to the manager), since it has no animal pages.
        if _is_herd_weighing_round(task) and not await _farm_has_round_weights(db, farm, task):
            raise lifecycle_conflict(detail=WEIGHING_NEEDS_WEIGHTS_DETAIL)
        # quarantine-v2 round B (R58, R59, R61): a treatment step's Done needs
        # a live treatment of its drug class for every goat it lists (or her
        # recorded leave-out), so the withdrawal is set by the record.
        if treatment_step:
            from ..services.quarantine_treatments import coverage

            covered = await coverage(db, task)
            if covered.missing:
                tags = [goat.tag_number for goat in covered.missing]
                by_goat = {need.animal_id: need for need in covered.needs}
                shown = covered.missing[:10]
                raise lifecycle_conflict(
                    detail=(
                        "Record the treatment first for every goat this duty lists: "
                        + ", ".join(tags[:10])
                        + (f" +{len(tags) - 10} more" if len(tags) > 10 else "")
                    ),
                    reason=TREATMENT_RECORD_REQUIRED_REASON,
                    params={
                        "tags": tags[:10],
                        "more": max(0, len(tags) - 10),
                        # Repair 1 (IR9): each listed goat's need, aligned
                        # with tags (CLASS, INJECTION, ROUTE_UNKNOWN,
                        # REPEAT_GAP, ORGANISM), and the day doses count from.
                        "needs": [
                            by_goat[goat.id].need if goat.id in by_goat else "CLASS"
                            for goat in shown
                        ],
                        "need_from": [
                            (
                                earliest.isoformat()
                                if goat.id in by_goat
                                and (earliest := by_goat[goat.id].earliest) is not None
                                else ""
                            )
                            for goat in shown
                        ],
                    },
                )
        try:
            await complete_task(
                db,
                task,
                user,
                locked_animals=locked_animals,
                reference_date=today(farm.timezone),
                performed_at=performed_at,
            )
            await _settle_after(db, farm, user, task)
        except AwaitsQuarantineReleaseError as exc:
            # breeding-fu-02: the dam's weaning waits for her batch's release;
            # the reason lets the board and the tablet say so in the worker's
            # language.
            await db.rollback()
            raise lifecycle_conflict(
                detail=str(exc), reason=AWAITS_QUARANTINE_RELEASE_REASON
            ) from None
        except ValueError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        return task_out(task)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/tasks/{task_id}/complete",
        # A completion without a device time keeps the empty fingerprint it
        # had before duties-02, so an outbox replay saved by an older tablet
        # build still matches its committed result. With one, the time is
        # part of the request: the same key with another time is refused.
        payload=payload if payload is not None and performed_at is not None else TaskCompleteIn(),
        path_identity={"task_id": task_id},
        success_status=200,
        response_type=TaskOut,
        mutate=mutate,
    )


@router.post("/{task_id}/skip")
async def skip(
    task_id: int,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    membership: CurrentMembership,
    perms: COMPLETE,
    payload: TaskSkipIn,
    idempotency_key: IdempotencyKey = None,
) -> TaskOut:

    async def mutate() -> TaskOut:
        # A recurring skip inserts its successor and therefore starts with FARM and
        # takes FK KEY SHARE on the linked animal. Match completion/status ordering
        # (FARM -> ANIMAL -> TASK)
        # so a concurrent sale cannot hold Animal while waiting for this Task as
        # this request holds Task while waiting to insert against Animal.
        await _lock_farm_for_recurring_transition(db, farm, task_id)
        locked_animals = await _lock_completion_animals(db, farm, task_id)
        locked_batch_id = await _lock_task_batch(db, farm, task_id)
        task = await _get_task(db, farm, task_id, for_update=True)
        if task.status != TaskStatus.PENDING.value:
            raise lifecycle_conflict(detail="Task is not pending")
        _require_locked_linked_animal_active(task, locked_animals)
        try:
            await resolve_personal_task_role_fallback(db, task)
        except ValueError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        # A tasks.view_all holder may close a team duty (duties-03) and is
        # recorded as the one who did it, as the owner is.
        if not await visible_to(db, task, user, farm, membership, perms=perms, lock_assignee=True):
            raise HTTPException(status_code=403, detail="This duty is not assigned to you")
        if task.recur_days is not None and task.due_date > today(farm.timezone):
            raise lifecycle_conflict(detail="This duty is not due yet")
        # Every batch-linked generated row is an auditable quarantine gate
        # (only services._common._add_protocol_task links a duty to its batch).
        # The final release accepts only DONE/VERIFIED prerequisites (or the
        # system's own closures) and the only reopening is the owner's
        # correction of an untouched protocol, so allowing a skip here would
        # permanently deadlock a safe release. Once nobody of the batch is
        # left in quarantine there is nothing to release and no health record
        # can be written for it (a linked bulk event needs a non-empty
        # ACTIVE+QUARANTINE snapshot), so the gate would instead stay
        # permanently overdue. health-09: occupancy is ACTIVE *in QUARANTINE*,
        # which an owner's correction can raise again, so it is read under the
        # batch row taken above (never lock-free).
        # Repair 5 (design 8): services/tasks.skip_rule says who may skip what,
        # by the test a duty asks: never a brucellosis or Johne's test, the
        # vet's clearance or a report to the veterinary officer; the owner
        # alone any other duty the quarantine's evidence made (R38 (2): the
        # release accepts it and its doses stay owed).
        rule, instead = skip_rule(task.title_key, task.title_args or {})
        if task.auto_generated and rule is SkipRule.NEVER:
            scheduled = instead == SKIP_INSTEAD_SCHEDULED
            emptied = (
                scheduled
                and task.purchase_batch_id is not None
                and locked_batch_id == task.purchase_batch_id
                and not await _batch_quarantine_occupied(db, farm, task.purchase_batch_id)
            )
            if scheduled and not emptied:
                raise lifecycle_conflict(
                    detail=(
                        "Quarantine protocol duties cannot be skipped; complete the required "
                        "workflow"
                    ),
                )
            if not scheduled:
                raise lifecycle_conflict(
                    detail=SKIP_NEVER_DETAILS[instead],
                    reason=SKIP_NEVER_REASON,
                    params={"instead": instead},
                )
        if task.auto_generated and rule is SkipRule.OWNER and farm.owner_id != user.id:
            raise lifecycle_conflict(
                detail="Only the owner skips a quarantine duty, with a reason",
                reason=SKIP_OWNER_ONLY_REASON,
            )
        linked_dam = next(
            (animal for animal in locked_animals if animal.id == task.animal_id),
            None,
        )
        if (
            task.auto_generated
            and task.category in (TaskCategory.WEANING.value, TaskCategory.BUCKET_MOVE.value)
            and task.breeding_record_id is not None
            and linked_dam is not None
            and await awaits_batch_release(db, linked_dam)
        ):
            # breeding-01: a dam that kidded in her purchase quarantine. Her
            # weaning (or, with no kid left, postpartum) duty is what takes
            # her and her litter out of RECOVERY once the batch release has
            # put them there; skipping it now would strand them there for
            # good. A home-bred or released dam the owner put in the
            # quarantine pen by override has no release coming, so her duties
            # keep the ordinary skip rules below.
            raise lifecycle_conflict(
                detail=(
                    "This duty moves the dam and her kids on after their quarantine "
                    "release; complete it once they are released"
                ),
                reason=AWAITS_QUARANTINE_RELEASE_REASON,
            )
        if (
            task.auto_generated
            and task.category in (TaskCategory.WEANING.value, TaskCategory.BUCKET_MOVE.value)
            and any(animal.current_bucket == Bucket.RECOVERY.value for animal in locked_animals)
        ):
            # RECOVERY is a closed bucket: LEGAL_BUCKET_TRANSITIONS opens it only
            # for the weaning/postpartum contexts this very duty produces, and no
            # replacement duty can be created. Skipping it would strand the doe and
            # her kids there for good — out of the breeding lifecycle and on the
            # lactating ration — with no remaining API path back.
            raise lifecycle_conflict(
                detail=(
                    "This duty is the only way out of postpartum recovery; "
                    "complete it once the animals can be moved"
                ),
            )
        if task.auto_generated and task.category == TaskCategory.ULTRASOUND.value:
            # The pregnancy check closes an open service. A PENDING breeding
            # blocks re-service (uq_breeding_open_pregnancy), no dashboard
            # suggestion watches a doe idling in BREEDING, and no follow-up duty
            # is regenerated — so a skipped check leaves the doe stranded in the
            # breeding pen with no prompt to resolve her, exactly like the
            # quarantine and RECOVERY gates above. The ultrasound form accepts a
            # backdated result, so recording the scan is always the honest close.
            # The outcome read is lock-free: once terminal it never reopens, and
            # a still-active linked doe is already guaranteed by
            # _require_locked_linked_animal_active above.
            outcome = (
                await db.execute(
                    select(BreedingRecord.outcome).where(
                        BreedingRecord.id == task.breeding_record_id,
                        BreedingRecord.farm_id == farm.id,
                    )
                )
            ).scalar_one_or_none()
            if outcome == BreedingOutcome.PENDING.value:
                doe_active = any(
                    animal.id == task.animal_id and animal.status == AnimalStatus.ACTIVE.value
                    for animal in locked_animals
                )
                if doe_active:
                    raise lifecycle_conflict(
                        detail=(
                            "The pregnancy check cannot be skipped while the service is open — "
                            "record the scan result (a late date is fine) to close it"
                        ),
                    )
        try:
            # A recurring series continues from the skip day: skip_task
            # anchors on the farm's business date when no date is passed, or
            # on the day the device skipped it (duties-02, bounded there).
            await skip_task(db, task, user, payload.reason, performed_at=payload.performed_at)
            await _settle_after(db, farm, user, task)
        except ValueError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None

        return task_out(task)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/tasks/{task_id}/skip",
        # The reason alone without a device time: the fingerprint a skip had
        # before duties-02 (see complete above).
        payload=(
            payload if payload.performed_at is not None else TaskSkipReasonIn(reason=payload.reason)
        ),
        path_identity={"task_id": task_id},
        success_status=200,
        response_type=TaskOut,
        mutate=mutate,
    )


@router.post("/{task_id}/verify")
async def verify(
    task_id: int,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: VERIFY,
    idempotency_key: IdempotencyKey = None,
) -> TaskOut:
    # same tablet-offline retry story as complete/skip — an optional Idempotency-Key turns a retry
    # into the original response instead of an unrecoverable bare 409 "not awaiting verification".

    async def mutate() -> TaskOut:
        # Completion schedules a recurring duty's next occurrence (duties-01),
        # so verifying one normally adds nothing. A legacy occurrence completed
        # before that fix still has no successor and gets it here (see
        # verify_task). That insert takes FK KEY SHARE on the linked animal, so
        # this route follows the same canonical FARM -> ANIMAL -> TASK lock
        # order as complete/skip; locking the Task row first would invert
        # against animal-first writes (sales, status sweeps) and deadlock.
        await _lock_farm_for_recurring_transition(db, farm, task_id)
        locked_animals = await _lock_completion_animals(db, farm, task_id)
        task = await _get_task(db, farm, task_id, for_update=True)
        if task.status != TaskStatus.DONE.value or not task.needs_verification:
            raise lifecycle_conflict(detail="Task is not awaiting verification")
        # Two-person rule: the worker who did the duty cannot verify his own
        # work; the farm owner is exempt.
        if task.completed_by_id == user.id and farm.owner_id != user.id:
            raise lifecycle_conflict(detail="Someone else must verify this duty")
        # Completion could only act while the linked animal was ACTIVE; by review
        # time the animal may be sold/dead and its pending duties already swept.
        # Spawning then would plant a PENDING row no sweep revisits and no action
        # can close (complete/skip 409 on an inactive animal), permanently holding
        # one slot of the farm's manual-duty capacity — the series ends instead.
        spawn_successor = task.recur_days is not None and (
            task.animal_id is None
            or any(
                animal.id == task.animal_id and animal.status == AnimalStatus.ACTIVE.value
                for animal in locked_animals
            )
        )
        needs_insert = spawn_successor and await recurring_successor_needed(db, task)
        if needs_insert and not task.auto_generated:
            # Unlike completion/skip, verification does not close a PENDING row to
            # pay for the successor it spawns — the occurrence being verified is
            # already DONE — so a genuinely net-new manual PENDING row is bounded
            # exactly like creation and rejection, under the same held Farm lock.
            # An occurrence whose series already continues (every occurrence
            # completed since duties-01) inserts nothing; verifying it consumes
            # no slot and must remain possible even when the queue is full.
            await _guard_manual_task_capacity_locked(db, farm)
        try:
            await verify_task(db, task, user, spawn_successor=spawn_successor)
        except ValueError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        return task_out(task)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/tasks/{task_id}/verify",
        payload=TaskCompleteIn(),
        path_identity={"task_id": task_id},
        success_status=200,
        response_type=TaskOut,
        mutate=mutate,
    )


@router.post("/{task_id}/reject")
async def reject(
    payload: TaskRejectIn,
    task_id: int,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: VERIFY,
    idempotency_key: IdempotencyKey = None,
) -> TaskOut:
    # same tablet-offline retry story as complete/skip — an optional Idempotency-Key replays the
    # original response instead of a bare 409 once the duty is no longer awaiting verification.

    async def mutate() -> TaskOut:
        # Reject is the other transition that can add a PENDING manual duty. Take
        # Farm before Task so it serializes with create and recurring successor
        # insertion without forming a Farm/Task lock cycle.
        await lock_manual_task_queue(db, farm)
        # Match complete/skip's canonical FARM -> ANIMAL -> TASK order: reject also
        # sends the duty back to PENDING, so it needs the same re-check that the
        # linked animal is still ACTIVE or the row becomes a stranded PENDING duty
        # no list/sweep can ever reach again.
        locked_animals = await _lock_completion_animals(db, farm, task_id)
        task = await _get_task(db, farm, task_id, for_update=True)
        if task.status != TaskStatus.DONE.value or not task.needs_verification:
            raise lifecycle_conflict(detail="Task is not awaiting verification")
        _require_locked_linked_animal_active(task, locked_animals)
        # Rejection returns the duty to PENDING, which is exactly the state
        # ck_tasks_user_assignment_has_role constrains. Repair a pre-D9 personal row
        # first, like complete/skip do: without it the flush raises IntegrityError
        # and the duty can never be sent back to its worker. reject_task repeats the
        # repair for callers other than this route; resolving here maps the failure
        # to a 409 before any capacity check runs.
        try:
            await resolve_personal_task_role_fallback(db, task)
        except ValueError as exc:
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        if not task.auto_generated:
            await _guard_manual_task_capacity_locked(db, farm)
        await reject_task(db, task, user, payload.note)
        await _settle_after(db, farm, user, task)
        return task_out(task, None, await display_tick_drug(db, farm, [task]))

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/tasks/{task_id}/reject",
        payload=payload,
        path_identity={"task_id": task_id},
        success_status=200,
        response_type=TaskOut,
        mutate=mutate,
    )
