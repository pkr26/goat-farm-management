#!/usr/bin/env python3
"""Close the quarantine protocols an owner's correction stranded before health-09.

Before health-09 (finding be-animals-1) the owner's history correction could
take a purchase batch's goats out of QUARANTINE while the batch's 45-day
protocol was untouched (a goat bought through Add animal is always a one-head
batch), and the batch's duties stayed PENDING with no way to close them: a
linked deworming or vaccine record reaches only the batch's ACTIVE animals in
QUARANTINE, the skip route refused a batch duty while the batch had any ACTIVE
animal, and the release needs every prerequisite done. They stay overdue on
the board and the dashboard until the goats leave the farm. The same happened
when the last goat still in quarantine died or was sold after another had
been taken out.

The fixed code closes a batch's protocol as soon as nobody of the batch is
left in quarantine (``close_quarantine_protocol_if_unoccupied`` in
``backend/app/services/animals.py``), but only at the next correction or
departure. This one-off script runs that same closure on every batch
stranded before the upgrade: a batch with a PENDING duty and none of its
ACTIVE animals in QUARANTINE. The closure decides again under the locks and
records exactly what the app records:

* each PENDING duty is SKIPPED by the system (no user), with the reason
  "No batch animals remain in quarantine (owner history correction)" when
  the protocol was untouched (the owner can still put a goat back: the same
  correction into QUARANTINE reopens the duties), or the same reason with
  "; its protocol had started" when some duty had been worked (never
  reopened);
* while kids born in quarantine to the batch's does still wait there
  (breeding-01), the day-45 release stays PENDING: it moves them on at day 45
  and accepts the closed duties;
* a batch with no animal left in the herd at all gets the departure reasons
  the app already used ("Purchase batch has no animals left in the herd").

Nothing else changes: no animal moves, no dose or record is written, and a
batch with an ACTIVE animal in QUARANTINE is never touched.

Dry-run by default: each batch is closed under the same locks as ``--apply``
and then rolled back, so the report is exactly what ``--apply`` would record
at that moment and nothing is written. One line is printed per batch that
would change; ``--verbose`` adds, under it, each duty it closes. ``--apply``
records the closures, one transaction per batch, in the canonical
ANIMAL(id) -> BATCH -> TASK lock order. Re-running it is a no-op, and a run
that stops part-way keeps the batches it already closed (re-run it to
continue). The farm scope is always explicit: ``--farm-id`` (repeatable) or
``--all-farms``:

    cd backend
    .venv/bin/python scripts/close_stranded_quarantine_protocols.py --farm-id 7 --verbose
    .venv/bin/python scripts/close_stranded_quarantine_protocols.py --farm-id 7 --apply

In the production Compose topology, borrow the one-shot ``migrate`` service:

    docker compose --env-file /secure/goatfarm.production.env \\
      -f docker-compose.production.yml run --rm --no-deps migrate \\
      python scripts/close_stranded_quarantine_protocols.py --farm-id 7
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import asyncpg
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.exc import DBAPIError, InterfaceError, SQLAlchemyError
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
    Animal,
    AnimalStatus,
    Bucket,
    Task,
    TaskCategory,
    TaskStatus,
)
from app.services.animals import (  # noqa: E402
    batch_animals_in_quarantine_clause,
    close_quarantine_protocol_if_unoccupied,
    quarantine_kids_of_batch_clause,
)

_MAX_INT4 = 2**31 - 1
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


@dataclass
class RepairTotals:
    """What the run recorded (``--apply``) or would record (dry-run).

    ``batches_applied`` counts the batches whose closure ``--apply`` has
    committed so far (a run that stops part-way keeps them).
    """

    batches_scanned: int = 0
    batches_closed: int = 0
    duties_closed: int = 0
    releases_kept: int = 0
    batches_applied: int = 0


@dataclass
class BatchRepair:
    """What the closure records (or would record) on one batch."""

    farm_id: int
    batch_id: int
    closed: int = 0
    reason: str | None = None
    # A kid born in quarantine still waits there: the release stays PENDING.
    release_kept: bool = False
    # The batch's goats still in the herd, all outside quarantine.
    outside: tuple[str, ...] = ()
    details: list[str] = field(default_factory=list)

    def line(self) -> str:
        line = (
            f"farm={self.farm_id} batch={self.batch_id} closed={self.closed} "
            f"release_kept={self.release_kept}"
        )
        if self.outside:
            line += f' outside_quarantine="{", ".join(self.outside)}"'
        if self.reason is not None:
            line += f' reason="{self.reason}"'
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


async def stranded_batches(db: AsyncSession, farm_ids: list[int] | None) -> list[tuple[int, int]]:
    """(farm id, batch id) of every batch with a PENDING duty and none of its
    ACTIVE animals in QUARANTINE, in farm and batch order. Read without
    locks: each batch is decided again under them."""
    pending = (
        select(Task.farm_id, Task.purchase_batch_id)
        .where(
            Task.purchase_batch_id.is_not(None),
            Task.status == TaskStatus.PENDING.value,
            ~exists().where(
                Animal.farm_id == Task.farm_id,
                Animal.purchase_batch_id == Task.purchase_batch_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.current_bucket == Bucket.QUARANTINE.value,
            ),
        )
        .distinct()
        .order_by(Task.farm_id, Task.purchase_batch_id)
    )
    if farm_ids is not None:
        pending = pending.where(Task.farm_id.in_(farm_ids))
    return [
        (int(farm_id), int(batch_id))
        for farm_id, batch_id in (await db.execute(pending)).all()
        if batch_id is not None
    ]


async def _close_batch(
    db: AsyncSession, farm_id: int, batch_id: int, *, apply: bool, verbose: bool
) -> BatchRepair:
    """Run the closure on one batch, keeping it only with ``apply``."""
    repair = BatchRepair(farm_id, batch_id)
    # Canonical ANIMAL(id) -> BATCH -> TASK order, as a correction or a
    # departure takes it: the batch's ACTIVE animals and the kids born in
    # quarantine to them first, then the closure locks the batch and its
    # duties. Dry-run takes the same locks: its report is what --apply records.
    animals = list(
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    or_(
                        and_(
                            Animal.purchase_batch_id == batch_id,
                            Animal.status == AnimalStatus.ACTIVE.value,
                        ),
                        quarantine_kids_of_batch_clause(batch_id),
                    ),
                )
                .order_by(Animal.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )
    in_quarantine = (
        await db.execute(
            select(Animal.id)
            .where(Animal.farm_id == farm_id, batch_animals_in_quarantine_clause(batch_id))
            .limit(1)
        )
    ).scalar_one_or_none()
    if in_quarantine is not None:
        # A goat came back into quarantine (or arrived) since the listing.
        return repair
    before = {
        task.id: task.title
        for task in (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.purchase_batch_id == batch_id,
                    Task.status == TaskStatus.PENDING.value,
                )
                .order_by(Task.id)
            )
        ).scalars()
    }
    savepoint = await db.begin_nested()
    repair.closed = await close_quarantine_protocol_if_unoccupied(db, farm_id, batch_id)
    rows = (
        await db.execute(
            select(Task.id, Task.status, Task.skip_reason, Task.category)
            .where(Task.farm_id == farm_id, Task.id.in_(sorted(before)))
            .order_by(Task.id)
            .execution_options(populate_existing=True)
        )
    ).all()
    for task_id, status, skip_reason, category in rows:
        if status == TaskStatus.SKIPPED.value:
            repair.reason = skip_reason
            if verbose:
                repair.details.append(f"  closed task={task_id} {before[task_id]}")
        elif category == TaskCategory.BUCKET_MOVE.value:
            repair.release_kept = True
    repair.outside = tuple(
        sorted(
            animal.tag_number
            for animal in animals
            if animal.purchase_batch_id == batch_id and animal.status == AnimalStatus.ACTIVE.value
        )
    )
    if apply:
        await savepoint.commit()
    else:
        await savepoint.rollback()
    return repair


async def repair(
    sessions: async_sessionmaker[AsyncSession],
    *,
    apply: bool,
    farm_ids: list[int] | None = None,
    emit: Callable[[str], None] = print,
    verbose: bool = False,
    totals: RepairTotals | None = None,
) -> RepairTotals:
    """Report (dry-run) or record the closures; one transaction per batch.

    ``totals`` (a fresh one by default) is updated as each batch finishes,
    so a caller whose run stops part-way can still tell how many batches
    ``--apply`` had already committed (``batches_applied``).
    """
    totals = totals if totals is not None else RepairTotals()
    async with sessions() as db:
        batches = await stranded_batches(db, farm_ids)
        await db.rollback()
    for farm_id, batch_id in batches:
        async with sessions() as db:
            result = await _close_batch(db, farm_id, batch_id, apply=apply, verbose=verbose)
            if apply:
                await db.commit()
            else:
                await db.rollback()
        totals.batches_scanned += 1
        if result.closed:
            totals.batches_closed += 1
            totals.duties_closed += result.closed
            totals.releases_kept += int(result.release_kept)
            if apply:
                totals.batches_applied += 1
            emit(result.line())
            for detail in result.details:
                emit(detail)
    return totals


async def _run(
    *,
    apply: bool,
    farm_ids: list[int] | None,
    verbose: bool = False,
    totals: RepairTotals | None = None,
) -> RepairTotals:
    engine = _engine_for(get_migration_settings())
    sessions = async_sessionmaker(engine, autoflush=False, expire_on_commit=False)
    try:
        return await repair(
            sessions, apply=apply, farm_ids=farm_ids, verbose=verbose, totals=totals
        )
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
            "Close the purchase-batch quarantine duties stranded by an owner's history "
            "correction before health-09: batches with a pending duty and none of their "
            "goats in quarantine (dry-run unless --apply)."
        )
    )
    # The closures change what the farm's board shows, so the farm scope is
    # never implied: name the farm(s), or ask for all of them.
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "--farm-id",
        type=_farm_id,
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
        help="record the closures; without this flag nothing is written",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="under each batch's line, list the duties it closes",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    progress = RepairTotals()
    try:
        totals = asyncio.run(
            _run(apply=args.apply, farm_ids=args.farm_ids, verbose=args.verbose, totals=progress)
        )
    except _RUN_ERRORS as exc:
        if progress.batches_applied:
            print(
                f"Stranded quarantine repair stopped: {exc}; batches already closed are "
                "kept; re-run to continue",
                file=sys.stderr,
            )
        elif progress.batches_scanned:
            print(
                f"Stranded quarantine repair stopped: {exc}; nothing was written; "
                "re-run to continue",
                file=sys.stderr,
            )
        else:
            print(f"Stranded quarantine repair did not start: {exc}", file=sys.stderr)
        return 2
    mode = "applied" if args.apply else "dry-run"
    print(
        f"Stranded quarantine repair {mode}: batches_scanned={totals.batches_scanned} "
        f"batches_closed={totals.batches_closed} duties_closed={totals.duties_closed} "
        f"releases_kept={totals.releases_kept}"
    )
    if totals.releases_kept:
        print(
            f"{totals.releases_kept} batch(es) keep their day-45 release for kids born in "
            "quarantine: complete it on its date, as usual, to move them on.",
            file=sys.stderr,
        )
    if not args.apply and totals.batches_closed:
        print(
            "Dry-run only: nothing was written. With the farm owner's agreement, re-run "
            "with --apply to close these duties (--verbose lists them).",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
