#!/usr/bin/env python3
"""Release open herd rounds from purchase-batch animals still in quarantine.

Before health-02 a herd vaccination/deworming round snapshotted every ACTIVE
animal, including a purchase batch's animals on their 45-day quarantine.
Their batch protocol already schedules day-4 deworming, day-10 PPR, day-20
ET+TT, day-30 Goat Pox and day-40 FMD, so such a round asked the crew to give
a second live-vaccine or anthelmintic course within days, or to exclude each
arrival by hand. New rounds no longer target them; round targets and
exclusions are append-only, so this one-off script settles the open rounds
created before the fix. Run it only with the farm owner's consent: every
change it records is attributed to the farm owner.

An exclusion is permanent (an excluded animal can never be re-added or dosed
through that round), so the script only records one where the protocol
really settles the round for the arrival: every required component is a
programme the protocol gives as a complete course. That is a protocol
programme whose template has no booster interval (PPR and deworming as
seeded). Every other round is left untouched and reported as ``manual``
for the owner to decide by hand:

* CCPP and HS: the protocol never gives them, so the arrivals still need the
  round's dose after release;
* FMD, ET and Goat Pox: the protocol gives a single priming dose whose
  booster falls due 3.5 weeks later (the date on the per-animal schedule).
  Whether such a dose covers a round depends on the day the arrival joins
  it, before or after that booster date (see precredit_recent_coverage), so
  it never settles the round permanently; a round declared before the
  protocol dose existed credits nothing, and the owner gives the booster
  through it only on or after that date. Whether Goat Pox needs that
  booster is the vet's call.

For each PENDING herd round that has a declared cohort:

* the quarantine targets are snapshot members not yet excluded that are
  ACTIVE, in QUARANTINE with a purchase batch, and still missing a required
  component. A member an operator added on purpose (with an inclusion
  reason) is never touched;
* a round with a component the protocol does not settle is ``manual``;
* a round not due yet is reported and left unchanged, like the API's
  due-date fence on exclusions;
* when every open member is a quarantine target, the round is skipped with
  the reason ``SKIP_REASON`` (the batch protocol covers the whole cohort);
* otherwise each quarantine target gets an exclusion with the reason
  ``EXCLUSION_REASON``; when that leaves nothing to record, the round is
  completed, exactly as the exclusion route completes it.

Dry-run by default (nothing is written); ``--apply`` records the changes, one
transaction per round, in the canonical FARM -> ANIMAL(id) -> TASK lock order.
The farm scope is always explicit: ``--farm-id`` (repeatable) or
``--all-farms``:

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
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import and_, exists, func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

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
from app.services.health_rounds import round_is_complete  # noqa: E402
from app.services.tasks import (  # noqa: E402
    complete_task,
    lock_manual_task_queue,
    skip_task,
)
from app.utils import today  # noqa: E402

EXCLUSION_REASON = (
    "In purchase-batch quarantine: the batch quarantine protocol schedules this "
    "animal's vaccines and deworming (health-02 repair, approved by the farm owner)"
)
SKIP_REASON = (
    "Every round member was in purchase-batch quarantine; the batch quarantine "
    "protocol covers them (health-02 repair, approved by the farm owner)"
)


@dataclass
class RepairTotals:
    rounds_scanned: int = 0
    rounds_skipped: int = 0
    rounds_with_exclusions: int = 0
    rounds_completed: int = 0
    rounds_not_due: int = 0
    rounds_manual: int = 0
    animals_excluded: int = 0


@dataclass(frozen=True)
class RoundPlan:
    farm_id: int
    task_id: int
    action: str  # "skip", "exclude", "not-due", "manual" or "none"
    quarantine_targets: tuple[int, ...]
    open_targets: int
    # Required components the protocol does not settle (a "manual" round).
    unsettled: tuple[str, ...] = ()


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


async def _quarantine_targets(db: AsyncSession, round_: HealthRound) -> list[int]:
    """Snapshot members in batch quarantine that still miss a component.

    Only members the snapshot declared: an operator's explicit addition
    (added_by/inclusion_reason, which the schema sets together) is a
    deliberate decision the repair never reverses.
    """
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
    rows = await db.execute(
        select(HealthRoundTarget.animal_id)
        .join(
            Animal,
            and_(Animal.id == HealthRoundTarget.animal_id, Animal.farm_id == round_.farm_id),
        )
        .where(
            HealthRoundTarget.task_id == round_.task_id,
            HealthRoundTarget.inclusion_reason.is_(None),
            Animal.status == AnimalStatus.ACTIVE.value,
            Animal.current_bucket == Bucket.QUARANTINE.value,
            Animal.purchase_batch_id.is_not(None),
            ~exists().where(
                HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
            ),
            covered_units < len(round_.required_components),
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
                .where(
                    HealthRoundTarget.task_id == task_id,
                    ~exists().where(
                        HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                        HealthRoundExclusion.animal_id == HealthRoundTarget.animal_id,
                    ),
                )
            )
        ).scalar_one()
    )


async def _plan_round(
    db: AsyncSession, farm: Farm, task: Task, settled: frozenset[str]
) -> RoundPlan:
    round_ = await db.get(HealthRound, task.id)
    if round_ is None or task.status != TaskStatus.PENDING.value:
        return RoundPlan(farm.id, task.id, "none", (), 0)
    quarantine = tuple(await _quarantine_targets(db, round_))
    open_targets = await _open_target_count(db, task.id)
    unsettled = tuple(
        component for component in round_.required_components if component not in settled
    )
    if not quarantine:
        action = "none"
    elif unsettled:
        action = "manual"
    elif task.due_date > today(farm.timezone):
        action = "not-due"
    elif len(quarantine) == open_targets:
        action = "skip"
    else:
        action = "exclude"
    return RoundPlan(farm.id, task.id, action, quarantine, open_targets, unsettled)


async def _repair_round(
    db: AsyncSession, farm_id: int, task_id: int, *, apply: bool, settled: frozenset[str]
) -> tuple[RoundPlan, bool]:
    """Plan (and with ``apply`` record) one round; returns (plan, completed)."""
    farm = await db.get(Farm, farm_id)
    if farm is None:  # pragma: no cover - FK boundary
        return RoundPlan(farm_id, task_id, "none", (), 0), False
    if not apply:
        task = await db.get(Task, task_id)
        if task is None:  # pragma: no cover - purged between listing and planning
            return RoundPlan(farm_id, task_id, "none", (), 0), False
        return await _plan_round(db, farm, task, settled), False
    # Canonical FARM -> ANIMAL(id) -> TASK order, as the round-change route.
    await lock_manual_task_queue(db, farm)
    round_ = await db.get(HealthRound, task_id)
    candidates = await _quarantine_targets(db, round_) if round_ is not None else []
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
    if task is None:  # pragma: no cover - purged between listing and locking
        return RoundPlan(farm_id, task_id, "none", (), 0), False
    # Decide again under the locks: a release or a recorded dose may have
    # landed since the candidates were read.
    plan = await _plan_round(db, farm, task, settled)
    if plan.action not in ("skip", "exclude"):
        return plan, False
    owner = await db.get(User, farm.owner_id)
    if owner is None:  # pragma: no cover - FK boundary (ON DELETE RESTRICT)
        raise RuntimeError(f"farm {farm.id} has no owner account")
    if plan.action == "skip":
        await skip_task(db, task, owner, SKIP_REASON)
        return plan, False
    for animal_id in plan.quarantine_targets:
        db.add(
            HealthRoundExclusion(
                farm_id=farm.id,
                task_id=task.id,
                animal_id=animal_id,
                reason=EXCLUSION_REASON,
                recorded_by_id=owner.id,
            )
        )
    await db.flush()
    round_ = await db.get(HealthRound, task_id)
    if round_ is not None and await round_is_complete(db, round_):
        await complete_task(db, task, owner)
        return plan, True
    return plan, False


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
            plan, completed = await _repair_round(
                db, farm_id, task_id, apply=apply, settled=settled
            )
            if apply:
                await db.commit()
            else:
                await db.rollback()
        totals.rounds_scanned += 1
        if plan.action == "skip":
            totals.rounds_skipped += 1
        elif plan.action == "exclude":
            totals.rounds_with_exclusions += 1
            totals.animals_excluded += len(plan.quarantine_targets)
        elif plan.action == "not-due":
            totals.rounds_not_due += 1
        elif plan.action == "manual":
            totals.rounds_manual += 1
        totals.rounds_completed += int(completed)
        if plan.action != "none":
            line = (
                f"farm={plan.farm_id} task={plan.task_id} action={plan.action} "
                f"quarantine_targets={len(plan.quarantine_targets)} "
                f"open_targets={plan.open_targets} completed={completed}"
            )
            if plan.unsettled:
                line += f' not_settled_by_protocol="{"; ".join(plan.unsettled)}"'
            emit(line)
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
            "Settle open herd rounds that still target purchase-batch animals in "
            "quarantine (dry-run unless --apply)."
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
        help="record the exclusions/skips; without this flag nothing is written",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        totals = asyncio.run(_run(apply=args.apply, farm_ids=args.farm_ids))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Round quarantine repair did not start: {exc}", file=sys.stderr)
        return 2
    mode = "applied" if args.apply else "dry-run"
    print(
        f"Round quarantine repair {mode}: rounds_scanned={totals.rounds_scanned} "
        f"skipped={totals.rounds_skipped} with_exclusions={totals.rounds_with_exclusions} "
        f"animals_excluded={totals.animals_excluded} completed={totals.rounds_completed} "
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
    if not args.apply and (totals.rounds_skipped or totals.rounds_with_exclusions):
        print(
            "Dry-run only: nothing was written. With the farm owner's consent, re-run "
            "with --apply to record these changes.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
