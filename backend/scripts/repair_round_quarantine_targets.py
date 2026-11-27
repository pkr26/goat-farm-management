#!/usr/bin/env python3
"""Repair the open herd rounds declared before the health-02 and health-03 fixes.

Before health-02 a herd vaccination/deworming round snapshotted every ACTIVE
animal and credited nothing. The fixed snapshot (ensure_round_snapshot)
returns an existing round unchanged, so those rules never reach a round
declared before the upgrade, and round targets and exclusions are
append-only. Such a round may still:

* ask a purchase batch, released after its protocol doses, for those doses
  again: a PPR round declared on the batch's arrival day asks for a second
  live PPR dose, because doses recorded before the upgrade were never
  credited (credit_open_rounds credits only doses recorded since);
* list kids below the round's first-dose age (FMD, PPR and Goat Pox 3
  months, ET + HS 4 months), so dosing the list gives an under-age live dose
  that the kids' course repeats at the first-dose age;
* list a purchase batch's animals still in quarantine, whose 45-day protocol
  gives their vaccines and deworming;
* stay open forever for a target that has since died or been sold.

This one-off script settles them. Run it only with the farm owner's consent:
every exclusion, skip and completion it records is attributed to the farm
owner. For each PENDING herd round that has a declared cohort, in one
transaction, it runs these passes in order:

1. **Left the herd.** A target whose animal is no longer ACTIVE (DEAD, SOLD,
   CULLED) and still lacks a required component gets an exclusion with the
   reason ``DEPARTED_REASON``. A target that was dosed before it left keeps
   its recorded dose.
2. **Credit.** The round's own pre-credit rule (precredit_round_coverage:
   the recent-dose window, or the kids' course rule for a young-stock
   round), measured on the farm's business date, credits the doses already
   recorded for its open targets, exactly as an explicit addition is
   credited today. Additive only; each coverage row points at the real
   health event. A booster programme's lone dose (the protocol's single FMD,
   ET+TT or Goat Pox dose) counts only while its booster date is still
   ahead; from that date the round's dose is the booster. A round whose duty
   no longer names a programme is not credited.
3. **Batch quarantine** (health-02, unchanged). An exclusion is permanent
   (an excluded animal can never be re-added or dosed through that round),
   so this pass only records one where the protocol really settles the
   round for the arrival: every required component is a programme the
   protocol gives as a complete course. That is a protocol programme whose
   template has no booster interval (PPR and deworming as seeded). Every
   other round is left untouched and reported as ``manual`` for the owner to
   decide by hand:

   * CCPP and HS: the protocol never gives them, so the arrivals still need
     the round's dose after release;
   * FMD, ET and Goat Pox: the protocol gives a single priming dose whose
     booster falls due 3.5 weeks later (the date on the per-animal
     schedule). Once the arrival is released the round gives that booster on
     or after its date; while the booster date is still ahead, pass 2
     credits the priming dose. Whether Goat Pox needs that booster is the
     vet's call.

   The quarantine targets are members not yet excluded that are ACTIVE, in
   QUARANTINE with a purchase batch, and still missing a required component.
   When every open member is one, the round is skipped with the reason
   ``SKIP_REASON`` (the batch protocol covers the whole cohort); otherwise
   each gets an exclusion with the reason ``EXCLUSION_REASON``.
4. **Age gate** (health-03). In a VACCINE round whose programmes gate by
   age (a course programme: FMD, PPR, Goat Pox 3 months; ET + HS 4 months,
   ET's age), a target with a known birth date younger than that age that
   still lacks a required component gets an exclusion with the reason
   ``AGE_GATE_REASON``: the kids' first-dose round of that age lists it. The
   CCPP and deworming rounds keep every age, as the fixed snapshot does.
5. **Completion.** When nothing is left to record, the round is completed,
   exactly as the exclusion route completes it.

A target an operator added on purpose (with an inclusion reason) is never
excluded, whatever its status, age or bucket: that attributed decision is
the owner's to revisit. One that has since left the herd is reported
(``departed_added_by_hand``) so the owner can exclude it on the round panel.
Pass 2 credits its recorded doses like any target's, as the addition route
does.

A round not due yet is left unchanged, like the API's due-date fence on
exclusions and linked evidence (it cannot be worked before its due date
either); it is reported with ``not_due=True`` and what the repair would
record today. Run the repair again on or after its due date. Closed (DONE or
SKIPPED) rounds are history and are never touched.

Dry-run by default: each round's passes run under the same locks as
``--apply`` and are then rolled back, so the report is exactly what
``--apply`` would record at that moment and nothing is written. One line is
printed per round that would change, or that needs the owner's decision.
``--apply`` records the changes, one transaction per round, in the canonical
FARM queue -> ANIMAL(id) -> TASK lock order, deciding again under those
locks. Re-running it is a no-op. The farm scope is always explicit:
``--farm-id`` (repeatable) or ``--all-farms``:

    cd backend
    .venv/bin/python scripts/repair_round_quarantine_targets.py --farm-id 7
    .venv/bin/python scripts/repair_round_quarantine_targets.py --farm-id 7 --apply

In the production Compose topology, borrow the one-shot ``migrate`` service:

    docker compose --env-file /secure/goatfarm.production.env \\
      -f docker-compose.production.yml run --rm --no-deps migrate \\
      python scripts/repair_round_quarantine_targets.py --farm-id 7
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sqlalchemy import and_, exists, func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.sql.elements import ColumnElement

# This is backend/ when run from a checkout and /app when copied into the
# production image, so the same command works in either operational context.
BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import MigrationSettings, get_migration_settings  # noqa: E402
from app.db import database_ssl_connect_arg  # noqa: E402
from app.models import (  # noqa: E402
    QUARANTINE_PROTOCOL,
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    VaccineTemplate,
)
from app.services.health import template_names_for_task  # noqa: E402
from app.services.health_rounds import (  # noqa: E402
    is_herd_round,
    precredit_round_coverage,
    round_cohort_for_task,
    round_is_complete,
)
from app.services.tasks import (  # noqa: E402
    complete_task,
    lock_manual_task_queue,
    skip_task,
)
from app.services.young_stock import below_first_dose_age  # noqa: E402
from app.utils import today, utcnow  # noqa: E402

EXCLUSION_REASON = (
    "In purchase-batch quarantine: the batch quarantine protocol schedules this "
    "animal's vaccines and deworming (health-02 repair, approved by the farm owner)"
)
SKIP_REASON = (
    "Every round member was in purchase-batch quarantine; the batch quarantine "
    "protocol covers them (health-02 repair, approved by the farm owner)"
)
# {status} is the animal's status in lower case: dead, sold or culled.
DEPARTED_REASON = "Left the herd ({status}) before this repair (approved by the farm owner)"
AGE_GATE_REASON = (
    "Below the first-dose age: the kids' vaccination rounds give this dose "
    "(health-03 repair, approved by the farm owner)"
)


@dataclass
class RepairTotals:
    """What the run recorded (``--apply``) or would record (dry-run).

    Rounds not due yet record nothing and count only in ``rounds_not_due``.
    ``rounds_skipped``, ``rounds_with_exclusions`` and ``animals_excluded``
    are the batch quarantine pass's.
    """

    rounds_scanned: int = 0
    rounds_changed: int = 0
    coverage_credited: int = 0
    departed_excluded: int = 0
    rounds_skipped: int = 0
    rounds_with_exclusions: int = 0
    animals_excluded: int = 0
    age_gate_excluded: int = 0
    rounds_completed: int = 0
    rounds_not_due: int = 0
    rounds_manual: int = 0
    rounds_departed_added_by_hand: int = 0


@dataclass(frozen=True)
class RoundPlan:
    """The batch quarantine pass's decision for one round."""

    farm_id: int
    task_id: int
    action: str  # "skip", "exclude", "not-due", "manual" or "none"
    quarantine_targets: tuple[int, ...]
    open_targets: int
    # Required components the protocol does not settle (a "manual" round).
    unsettled: tuple[str, ...] = ()


@dataclass
class RoundRepair:
    """Everything the passes record (or would record) in one round."""

    farm_id: int
    task_id: int
    not_due: bool = False
    credited: int = 0
    departed: tuple[int, ...] = ()
    quarantine: RoundPlan | None = None
    age_gate: tuple[int, ...] = ()
    completes: bool = False
    # Targets added by hand with a reason that have since left the herd: the
    # repair never excludes them, so the owner decides.
    departed_added_by_hand: int = 0

    @property
    def quarantine_action(self) -> str:
        return self.quarantine.action if self.quarantine is not None else "none"

    @property
    def quarantine_excluded(self) -> int:
        if self.quarantine is None or self.quarantine.action != "exclude":
            return 0
        return len(self.quarantine.quarantine_targets)

    @property
    def changes(self) -> bool:
        """The passes record something in this round (were it due)."""
        return bool(
            self.credited
            or self.departed
            or self.age_gate
            or self.completes
            or self.quarantine_action in ("skip", "exclude")
        )

    @property
    def reportable(self) -> bool:
        return (
            self.changes
            or self.quarantine_action in ("manual", "not-due")
            or self.departed_added_by_hand > 0
        )

    def line(self) -> str:
        quarantine_targets = len(self.quarantine.quarantine_targets) if self.quarantine else 0
        line = (
            f"farm={self.farm_id} task={self.task_id} credited={self.credited} "
            f"departed_excluded={len(self.departed)} quarantine={self.quarantine_action} "
            f"quarantine_targets={quarantine_targets} "
            f"quarantine_excluded={self.quarantine_excluded} "
            f"age_gate_excluded={len(self.age_gate)} completes={self.completes}"
        )
        if self.departed_added_by_hand:
            line += f" departed_added_by_hand={self.departed_added_by_hand}"
        if self.not_due:
            line += " not_due=True"
        if self.quarantine is not None and self.quarantine.action == "manual":
            line += f' not_settled_by_protocol="{"; ".join(self.quarantine.unsettled)}"'
        return line


def _engine_for(settings: MigrationSettings) -> AsyncEngine:
    """Mirror alembic/env.py's engine: the privileged URL plus wire TLS."""
    return create_async_engine(
        settings.migration_database_url or settings.database_url,
        connect_args={
            "ssl": database_ssl_connect_arg(settings),
            "server_settings": {"statement_timeout": str(settings.migration_statement_timeout_ms)},
        },
    )


async def protocol_settled_components(db: AsyncSession) -> frozenset[str]:
    """Programmes the batch quarantine protocol gives as a complete course.

    The protocol's vaccine/deworming duties map to their templates exactly as
    the duties themselves are recorded; a template with a booster interval is
    left out, because the protocol's single dose only primes it.
    """
    protocol = {
        name
        for _offset, category, title in QUARANTINE_PROTOCOL
        if category in (TaskCategory.VACCINE, TaskCategory.DEWORMING)
        for name in template_names_for_task(title, category.value)
    }
    rows = await db.execute(
        select(VaccineTemplate.name).where(
            VaccineTemplate.name.in_(sorted(protocol)),
            VaccineTemplate.booster_weeks.is_(None),
        )
    )
    return frozenset(rows.scalars())


async def _open_round_ids(db: AsyncSession, farm_ids: list[int] | None) -> list[tuple[int, int]]:
    """(farm_id, task_id) of every PENDING herd round with a declared cohort."""
    query = (
        select(Task.farm_id, Task.id)
        .join(
            HealthRound, and_(HealthRound.task_id == Task.id, HealthRound.farm_id == Task.farm_id)
        )
        .where(
            Task.status == TaskStatus.PENDING.value,
            Task.category.in_((TaskCategory.VACCINE.value, TaskCategory.DEWORMING.value)),
            Task.animal_id.is_(None),
            Task.purchase_batch_id.is_(None),
        )
        .order_by(Task.farm_id, Task.id)
    )
    if farm_ids:
        query = query.where(Task.farm_id.in_(farm_ids))
    return [(int(farm_id), int(task_id)) for farm_id, task_id in (await db.execute(query)).all()]


def _not_excluded() -> ColumnElement[bool]:
    return ~exists().where(
        HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
        HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
    )


def _missing_a_component(round_: HealthRound) -> ColumnElement[bool]:
    """The target still lacks coverage of at least one required component."""
    covered_units = (
        select(func.count())
        .select_from(HealthRoundCoverage)
        .where(
            HealthRoundCoverage.task_id == HealthRoundTarget.task_id,
            HealthRoundCoverage.animal_id == HealthRoundTarget.animal_id,
            HealthRoundCoverage.component.in_(round_.required_components),
        )
        .scalar_subquery()
    )
    return covered_units < len(round_.required_components)


def _with_animal(round_: HealthRound) -> ColumnElement[bool]:
    return and_(Animal.id == HealthRoundTarget.animal_id, Animal.farm_id == round_.farm_id)


async def _unfinished_targets(db: AsyncSession, round_: HealthRound) -> list[int]:
    """Members not excluded that still lack a component: every animal a pass
    can touch (the lock set), in ascending id."""
    rows = await db.execute(
        select(HealthRoundTarget.animal_id)
        .where(
            HealthRoundTarget.task_id == round_.task_id,
            _not_excluded(),
            _missing_a_component(round_),
        )
        .order_by(HealthRoundTarget.animal_id)
    )
    return [int(animal_id) for animal_id in rows.scalars()]


async def _departed_targets(
    db: AsyncSession, round_: HealthRound, *, added_by_hand: bool
) -> list[tuple[int, str]]:
    """(animal id, status) of the open members that are no longer ACTIVE.

    ``added_by_hand`` picks the operator's explicit additions (reported,
    never excluded) instead of the snapshot's members.
    """
    addition = (
        HealthRoundTarget.inclusion_reason.is_not(None)
        if added_by_hand
        else HealthRoundTarget.inclusion_reason.is_(None)
    )
    rows = await db.execute(
        select(HealthRoundTarget.animal_id, Animal.status)
        .join(Animal, _with_animal(round_))
        .where(
            HealthRoundTarget.task_id == round_.task_id,
            addition,
            Animal.status != AnimalStatus.ACTIVE.value,
            _not_excluded(),
            _missing_a_component(round_),
        )
        .order_by(HealthRoundTarget.animal_id)
    )
    return [(int(animal_id), str(status)) for animal_id, status in rows.all()]


async def _quarantine_targets(db: AsyncSession, round_: HealthRound) -> list[int]:
    """Snapshot members in batch quarantine that still miss a component.

    Only members the snapshot declared: an operator's explicit addition
    (added_by/inclusion_reason, which the schema sets together) is a
    deliberate decision the repair never reverses.
    """
    rows = await db.execute(
        select(HealthRoundTarget.animal_id)
        .join(Animal, _with_animal(round_))
        .where(
            HealthRoundTarget.task_id == round_.task_id,
            HealthRoundTarget.inclusion_reason.is_(None),
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.current_bucket == Bucket.QUARANTINE.value,
            Animal.purchase_batch_id.is_not(None),
            _not_excluded(),
            _missing_a_component(round_),
        )
        .order_by(HealthRoundTarget.animal_id)
    )
    return [int(animal_id) for animal_id in rows.scalars()]


async def _below_first_dose_age_targets(
    db: AsyncSession, round_: HealthRound, min_age_months: int, day: date
) -> list[int]:
    """Snapshot members with a known birth date younger than the round's
    first-dose age on ``day`` that still miss a component."""
    rows = await db.execute(
        select(HealthRoundTarget.animal_id)
        .join(Animal, _with_animal(round_))
        .where(
            HealthRoundTarget.task_id == round_.task_id,
            HealthRoundTarget.inclusion_reason.is_(None),
            Animal.status == AnimalStatus.ACTIVE.value,
            below_first_dose_age(min_age_months, day),
            _not_excluded(),
            _missing_a_component(round_),
        )
        .order_by(HealthRoundTarget.animal_id)
    )
    return [int(animal_id) for animal_id in rows.scalars()]


async def _open_target_count(db: AsyncSession, task_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(HealthRoundTarget)
                .where(HealthRoundTarget.task_id == task_id, _not_excluded())
            )
        ).scalar_one()
    )


async def _coverage_count(db: AsyncSession, task_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(HealthRoundCoverage)
                .where(HealthRoundCoverage.task_id == task_id)
            )
        ).scalar_one()
    )


async def _plan_round(
    db: AsyncSession,
    farm: Farm,
    task: Task,
    round_: HealthRound,
    settled: frozenset[str],
    day: date,
) -> RoundPlan:
    """The batch quarantine pass's decision (health-02)."""
    quarantine = tuple(await _quarantine_targets(db, round_))
    open_targets = await _open_target_count(db, task.id)
    unsettled = tuple(
        component for component in round_.required_components if component not in settled
    )
    if not quarantine:
        action = "none"
    elif unsettled:
        action = "manual"
    elif task.due_date > day:
        action = "not-due"
    elif len(quarantine) == open_targets:
        action = "skip"
    else:
        action = "exclude"
    return RoundPlan(farm.id, task.id, action, quarantine, open_targets, unsettled)


def _exclude(
    db: AsyncSession, round_: HealthRound, animal_ids: Collection[int], reason: str, owner: User
) -> None:
    for animal_id in animal_ids:
        db.add(
            HealthRoundExclusion(
                farm_id=round_.farm_id,
                task_id=round_.task_id,
                animal_id=animal_id,
                reason=reason,
                recorded_by_id=owner.id,
            )
        )


async def _run_passes(
    db: AsyncSession,
    farm: Farm,
    task: Task,
    round_: HealthRound,
    owner: User,
    *,
    day: date,
    settled: frozenset[str],
    locked: frozenset[int],
) -> RoundRepair:
    """Record the five passes in order; the caller keeps or rolls them back.

    Every animal a pass touches is one the caller locked (``locked``): the
    targets not excluded that still lack a component, read under the farm's
    manual-duty queue mutex, which every target addition also takes, so the
    set can only shrink before the passes run.
    """
    repair = RoundRepair(farm.id, task.id, not_due=task.due_date > day)
    repair.departed_added_by_hand = len(await _departed_targets(db, round_, added_by_hand=True))

    # 1. Targets that left the herd.
    departed = [
        (animal_id, status)
        for animal_id, status in await _departed_targets(db, round_, added_by_hand=False)
        if animal_id in locked
    ]
    for animal_id, status in departed:
        _exclude(db, round_, (animal_id,), DEPARTED_REASON.format(status=status.lower()), owner)
    await db.flush()
    repair.departed = tuple(animal_id for animal_id, _status in departed)

    # 2. Credit the doses already recorded, by the round's own rule.
    cohort = await round_cohort_for_task(db, task)
    if cohort.components:
        uncovered = [
            animal_id for animal_id in await _unfinished_targets(db, round_) if animal_id in locked
        ]
        if uncovered:
            before = await _coverage_count(db, task.id)
            await precredit_round_coverage(
                db,
                cohort,
                round_,
                task.category,
                day,
                credited_at=utcnow(),
                animal_ids=uncovered,
            )
            repair.credited = await _coverage_count(db, task.id) - before

    # 3. Batch quarantine (health-02).
    plan = await _plan_round(db, farm, task, round_, settled, day)
    if not locked.issuperset(plan.quarantine_targets):
        # Unreachable while every target addition takes the queue mutex;
        # never exclude an animal whose row this transaction did not lock.
        plan = RoundPlan(farm.id, task.id, "none", (), plan.open_targets)
    repair.quarantine = plan
    if plan.action == "skip":
        await skip_task(db, task, owner, SKIP_REASON)
        return repair
    if plan.action == "exclude":
        _exclude(db, round_, plan.quarantine_targets, EXCLUSION_REASON, owner)
        await db.flush()

    # 4. Kids below the first-dose age (health-03).
    if task.category == TaskCategory.VACCINE.value and cohort.min_age_months:
        kids = [
            animal_id
            for animal_id in await _below_first_dose_age_targets(
                db, round_, cohort.min_age_months, day
            )
            if animal_id in locked
        ]
        _exclude(db, round_, kids, AGE_GATE_REASON, owner)
        await db.flush()
        repair.age_gate = tuple(kids)

    # 5. Nothing left to record: complete, as the exclusion route does.
    if await round_is_complete(db, round_):
        await complete_task(db, task, owner)
        repair.completes = True
    return repair


async def _repair_round(
    db: AsyncSession, farm_id: int, task_id: int, *, apply: bool, settled: frozenset[str]
) -> RoundRepair:
    """Run the passes for one round, keeping them only with ``apply`` on a due round."""
    farm = await db.get(Farm, farm_id)
    if farm is None:  # pragma: no cover - FK boundary
        return RoundRepair(farm_id, task_id)
    # Canonical FARM queue -> ANIMAL(id) -> TASK order, as the round-change
    # route. Dry-run takes the same locks: its report is what --apply records.
    await lock_manual_task_queue(db, farm)
    round_ = await db.get(HealthRound, task_id)
    candidates = await _unfinished_targets(db, round_) if round_ is not None else []
    if candidates:
        await db.execute(
            select(Animal.id)
            .where(Animal.farm_id == farm.id, Animal.id.in_(candidates))
            .order_by(Animal.id)
            .with_for_update()
        )
    task = (
        await db.execute(
            select(Task)
            .where(Task.id == task_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if (
        task is None
        or round_ is None
        or task.status != TaskStatus.PENDING.value
        or not is_herd_round(task)
    ):
        # Purged, closed or changed since the listing: nothing to repair.
        return RoundRepair(farm_id, task_id)
    owner = await db.get(User, farm.owner_id)
    if owner is None:  # pragma: no cover - FK boundary (ON DELETE RESTRICT)
        raise RuntimeError(f"farm {farm.id} has no owner account")
    # Decide again under the locks: a release, a death or a recorded dose may
    # have landed since the round was listed.
    savepoint = await db.begin_nested()
    repair = await _run_passes(
        db,
        farm,
        task,
        round_,
        owner,
        day=today(farm.timezone),
        settled=settled,
        locked=frozenset(candidates),
    )
    if apply and not repair.not_due:
        await savepoint.commit()
    else:
        await savepoint.rollback()
    return repair


def _count(totals: RepairTotals, repair: RoundRepair) -> None:
    totals.rounds_scanned += 1
    totals.rounds_manual += int(repair.quarantine_action == "manual")
    totals.rounds_departed_added_by_hand += int(repair.departed_added_by_hand > 0)
    if repair.not_due:
        totals.rounds_not_due += int(repair.changes or repair.quarantine_action == "not-due")
        return
    totals.rounds_changed += int(repair.changes)
    totals.coverage_credited += repair.credited
    totals.departed_excluded += len(repair.departed)
    totals.rounds_skipped += int(repair.quarantine_action == "skip")
    totals.rounds_with_exclusions += int(repair.quarantine_action == "exclude")
    totals.animals_excluded += repair.quarantine_excluded
    totals.age_gate_excluded += len(repair.age_gate)
    totals.rounds_completed += int(repair.completes)


async def repair(
    sessions: async_sessionmaker[AsyncSession],
    *,
    apply: bool,
    farm_ids: list[int] | None = None,
    emit: Callable[[str], None] = print,
) -> RepairTotals:
    """Report (dry-run) or record the repair; one transaction per round."""
    totals = RepairTotals()
    async with sessions() as db:
        settled = await protocol_settled_components(db)
        rounds = await _open_round_ids(db, farm_ids)
        await db.rollback()
    for farm_id, task_id in rounds:
        async with sessions() as db:
            result = await _repair_round(db, farm_id, task_id, apply=apply, settled=settled)
            if apply:
                await db.commit()
            else:
                await db.rollback()
        _count(totals, result)
        if result.reportable:
            emit(result.line())
    return totals


async def _run(*, apply: bool, farm_ids: list[int] | None) -> RepairTotals:
    engine = _engine_for(get_migration_settings())
    sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        return await repair(sessions, apply=apply, farm_ids=farm_ids)
    finally:
        await engine.dispose()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Settle the open herd rounds declared before the health-02/health-03 "
            "fixes: credit recorded doses, and exclude targets that left the herd, "
            "batch quarantine arrivals and kids below the first-dose age "
            "(dry-run unless --apply)."
        )
    )
    # Every exclusion is recorded as approved by the farm owner, so the farm
    # scope is never implied: name the farm(s), or ask for all of them.
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "--farm-id",
        type=int,
        action="append",
        dest="farm_ids",
        metavar="ID",
        help="repair this farm (repeatable)",
    )
    scope.add_argument(
        "--all-farms",
        action="store_true",
        help="repair every farm (each farm's owner must have agreed)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="record the credits, exclusions, skips and completions; "
        "without this flag nothing is written",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        totals = asyncio.run(_run(apply=args.apply, farm_ids=args.farm_ids))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Herd round repair did not start: {exc}", file=sys.stderr)
        return 2
    mode = "applied" if args.apply else "dry-run"
    print(
        f"Herd round repair {mode}: rounds_scanned={totals.rounds_scanned} "
        f"changed={totals.rounds_changed} credited={totals.coverage_credited} "
        f"departed_excluded={totals.departed_excluded} "
        f"quarantine_excluded={totals.animals_excluded} "
        f"quarantine_skipped={totals.rounds_skipped} "
        f"age_gate_excluded={totals.age_gate_excluded} completed={totals.rounds_completed} "
        f"not_due={totals.rounds_not_due} manual={totals.rounds_manual}"
    )
    if totals.rounds_manual:
        print(
            f"{totals.rounds_manual} round(s) need a manual decision and were left unchanged: "
            "the quarantine protocol never gives CCPP or HS, and gives only a priming dose "
            "of FMD, ET and Goat Pox, so those arrivals may still need the round's dose "
            "after release. Exclude them by hand with a reason, or dose them through the "
            "round once released; give an FMD, ET or Goat Pox booster only on or after the "
            "booster date on the animal's vaccination schedule.",
            file=sys.stderr,
        )
    if totals.rounds_departed_added_by_hand:
        print(
            f"{totals.rounds_departed_added_by_hand} round(s) still list an animal that left "
            "the herd but was added by hand with a reason. The repair never changes a "
            "hand-made addition: exclude it on the round panel if the round should close.",
            file=sys.stderr,
        )
    if totals.rounds_not_due:
        print(
            f"{totals.rounds_not_due} round(s) are not due yet and were left unchanged "
            "(not_due=True shows what the repair would record today). Run the repair again "
            "on or after their due date, before the crew works them.",
            file=sys.stderr,
        )
    if not args.apply and totals.rounds_changed:
        print(
            "Dry-run only: nothing was written. With the farm owner's consent, re-run "
            "with --apply to record these changes.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
