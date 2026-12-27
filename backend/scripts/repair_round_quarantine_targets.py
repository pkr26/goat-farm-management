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
   no longer names a programme is not credited. Outside a young-stock round
   (whose course rule already checks this), a kids' course programme's
   latest dose given before the course counts it (14 days before the
   first-dose age, by a known or estimated birth date) is no valid dose and
   is not credited, and such an under-age dose does not prime a later lone
   dose whose booster date has come.

   A whole-herd round is then credited, programme by programme, with the
   doses recorded before the upgrade that were given on or after its due
   date, by credit_open_rounds' rule for every dose recorded since (as of
   the later of the dose's date and the due date, here the dose's date;
   hfu-14). Such a dose is the round's dose even when today's window no
   longer reaches it (a primed doe's repeat FMD three months ago). A dose
   from before the due date counts only when today's window reaches it:
   its repeat date falls before the series' next round (about the due date
   plus the repeat interval), so crediting it months later could leave the
   animal overdue and unasked until that round. Only the target's latest
   dose of the programme can count, and only while the per-animal schedule
   does not show the programme due again today: a dose stays asked when its
   vet-set next-due date, its repeat date (the dose plus the repeat
   interval) or, for a booster programme's lone dose, its booster date has
   come, because the round's dose is then owed again (no booster round
   would ask for a booster older than its catch-up window, and HS has no
   booster round at all). A kids' course programme's dose given before the
   course counts it (14 days before the first-dose age) is no valid dose
   and is not credited this way either. The young-stock and quarantine
   catch-up rounds are declared by the fixed code and credited by that rule
   as each dose is recorded, so this half leaves them alone.
3. **Batch quarantine** (health-02, unchanged). An exclusion is permanent
   (an excluded animal can never be re-added or dosed through that round),
   so this pass only records one where the protocol really settles the
   round for the arrival: every required component is a programme the
   protocol gives as a complete course. That is a protocol programme whose
   template has no booster interval (PPR, Goat Pox and deworming as seeded
   since health-07). Every
   other round is left untouched and reported as ``manual`` for the owner to
   decide by hand (``KEEP_LISTED_ADVICE`` and ``BOOSTER_ONLY_ADVICE``):

   * CCPP and HS: the protocol never gives them, so the arrivals still need
     the round's dose after release. They must stay listed: the release
     never re-adds an excluded animal, and no catch-up round follows for a
     round that listed it, so an exclusion would cost them this cycle's
     dose;
   * FMD and ET: the protocol gives a single priming dose whose booster
     falls due 28 days later (the date on the per-animal schedule), and the
     young-stock booster rounds ask for that booster after release, so
     excluding the arrivals is safe. Dosing them through the round after
     release, on or after the booster date, is fine too; while the booster
     date is still ahead, pass 2 credits the priming dose. (Live Goat Pox
     has no booster since health-07: its protocol dose is the whole course.)

   The quarantine targets are members not yet excluded that are ACTIVE, in
   QUARANTINE with a purchase batch, and still missing a required component.
   When every open member is one, the round is skipped with the reason
   ``SKIP_REASON`` (the batch protocol covers the whole cohort); otherwise
   each gets an exclusion with the reason ``EXCLUSION_REASON``.
4. **Age gate** (health-03). In a VACCINE round whose programmes gate by
   age (a course programme: FMD, PPR, Goat Pox 3 months; ET + HS 4 months,
   ET's age), a target with a known or estimated birth date younger than
   that age that still lacks a required component gets an exclusion with the
   reason ``AGE_GATE_REASON``: the kids' first-dose round of that age lists
   it. The CCPP and deworming rounds keep every age, as the fixed snapshot
   does. A quarantine arrival this pass excludes no longer counts towards
   a ``manual`` round's decision.
5. **Completion.** When nothing is left to record, the round is completed,
   exactly as the exclusion route completes it.
6. **Title** (hfu-14). A round still open gets the title the fixed code
   gives it, which the SMS digest and any round without a title key show:
   a cadence calendar round or the PPR round its title key's current
   template (from its month and year), and a round from before title keys
   whose programmes gate by age has its "— all animals" replaced by
   "— listed animals only (young kids get it in the kids' rounds)", keeping
   the year the cadence's legacy occurrence probe reads. A round that also
   asks a programme the kids' rounds do not give (HS in the ET + HS round)
   names the vaccines that gate it instead: "— listed animals only (kids too
   young for ET get it in the kids' rounds)". A title is never changed in a
   way that changes the programmes the title maps to.

A target added on purpose with an inclusion reason (by hand, or by a batch
release) is never excluded, whatever its status, age or bucket: that
attributed decision is the owner's to revisit. One that has since left the
herd and still lacks a dose after pass 2 is reported
(``departed_added_by_hand``) so the owner can exclude it on the round
panel. Pass 2 credits its recorded doses like any target's, as the addition
route does.

A round not due yet is left unchanged, like the API's due-date fence on
exclusions and linked evidence (it cannot be worked before its due date
either); it is reported with ``not_due=True`` and what the repair would
record today. Run the repair again on or after its due date. Closed (DONE or
SKIPPED) rounds are history and are never touched.

Dry-run by default: each round's passes run under the same locks as
``--apply`` and are then rolled back, so the report is exactly what
``--apply`` would record at that moment and nothing is written. One line is
printed per round that would change, or that needs the owner's decision;
``--verbose`` adds, under it, the tags each pass credits or excludes (each
credit with its vaccine and the date of the dose it points at).
``--apply`` records the changes, one transaction per round, in the canonical
FARM queue -> ANIMAL(id) -> TASK lock order, deciding again under those
locks. Re-running it is a no-op, and a run that stops part-way keeps the
rounds it already applied (re-run it to continue). The farm scope is always
explicit: ``--farm-id`` (repeatable) or ``--all-farms``:

    cd backend
    .venv/bin/python scripts/repair_round_quarantine_targets.py --farm-id 7 --verbose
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
from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path

import asyncpg
from sqlalchemy import and_, exists, func, select
from sqlalchemy.exc import DBAPIError, InterfaceError, SQLAlchemyError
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
    MAX_TASK_TITLE_LENGTH,
    QUARANTINE_PROTOCOL,
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    VaccineTemplate,
    live_health_event,
)
from app.services.cadence import (  # noqa: E402
    _CALENDAR_ROUNDS,
    _MONTH_NAMES,
    _PPR_TITLE_KEY,
)
from app.services.health import _booster_interval, template_names_for_task  # noqa: E402
from app.services.health_rounds import (  # noqa: E402
    QUARANTINE_PROTOCOL_PROGRAMMES,
    RoundCohort,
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
from app.services.vaccine_course import valid_dose_tolerance_days  # noqa: E402
from app.services.young_stock import (  # noqa: E402
    CourseProgramme,
    below_first_dose_age,
    load_course,
)
from app.utils import add_months, today, utcnow  # noqa: E402

EXCLUSION_REASON = (
    "In purchase-batch quarantine: the batch quarantine protocol schedules this "
    "animal's vaccines and deworming (health-02 repair, approved by the farm owner)"
)
# A departure excluded first can leave only quarantine arrivals (R1).
SKIP_REASON = (
    "Every remaining round member was in purchase-batch quarantine; the batch quarantine "
    "protocol covers them (health-02 repair, approved by the farm owner)"
)
# {status} is the animal's status in lower case: dead, sold or culled.
DEPARTED_REASON = "Left the herd ({status}) before this repair (approved by the farm owner)"
# The kids' rounds give the course programmes only: HS on the ET + HS round
# comes with the herd's next cycle (R2).
AGE_GATE_REASON = (
    "Below the first-dose age: the kids' vaccination rounds give the course doses "
    "(health-03 repair, approved by the farm owner)"
)
# What the owner is told to do with a round left ``manual`` (D1). The same
# sentences are in docs/domain.md and docs/deployment.md (pinned by
# tests/test_repair_prefix_rounds_hfu14.py). An exclusion is permanent:
# add_released_animals_to_open_rounds adds only animals the round does not
# list, and the release's catch-up round leaves out an animal a source round
# listed, so an arrival excluded from a CCPP or ET + HS round would get no
# CCPP or HS from the app until the next cycle.
KEEP_LISTED_ADVICE = (
    "Do not exclude the arrivals from a round whose not_settled_by_protocol lists CCPP or "
    "HS (the CCPP and ET + HS rounds): an exclusion is permanent, because the release never "
    "re-adds an excluded animal and no catch-up round follows for a round that listed it. "
    "Leave them listed and dose them through the round after release."
)
BOOSTER_ONLY_ADVICE = (
    "From a round that asks them only for FMD or ET, excluding the arrivals is "
    "safe: their protocol gives the priming dose and the young-stock booster rounds ask for "
    "the booster after release. Dosing them through the round after release, on or after "
    "the booster date on the animal's vaccination schedule, is also fine."
)
# D3: the qualifier HEAD's cadence put on the FMD, PPR and ET + HS rounds,
# and the one a round without a title key gets in its place (health-03 r3:
# "— all animals" led the crew to dose whole pens, kids included).
LEGACY_ALL_ANIMALS = "— all animals"
LISTED_ANIMALS_ONLY = "— listed animals only (young kids get it in the kids' rounds)"
# health-fu-05: a round that also asks a programme the kids' rounds do not
# give (young_stock_gap: HS in the ET + HS round) names the course vaccines
# that gate it, as the keyed ET + HS template does.
LISTED_ANIMALS_GATED_BY = (
    "— listed animals only (kids too young for {vaccines} get it in the kids' rounds)"
)
_LISTED_ANIMALS_SHORT = "— listed animals only"
_MAX_INT4 = 2**31 - 1


# herd-vaccines-01-cadence deleted the anniversary PPR round: a
# ppr_vaccination_round row it issued carries a year but no month, and keeps
# this title (frozen here: the cadence no longer has it). The 15 December
# PPR round's rows carry their month and take the calendar's title.
ANNIVERSARY_PPR_TITLE = (
    "PPR annual vaccination round ({year}) — listed animals only "
    "(young kids get it in the kids' rounds)"
)


def _current_title_templates() -> dict[tuple[str, str], dict[int, str]]:
    """The cadence's current title templates: (title key, category) -> month -> template.

    A key with one template (FMD's March and September rounds share theirs)
    is formatted from its args' month and year; a key with several picks the
    one of its args' month. A month-less legacy PPR round keeps
    ANNIVERSARY_PPR_TITLE (_keyed_title).
    """
    templates: dict[tuple[str, str], dict[int, str]] = defaultdict(dict)
    for round_month, category, title_key, template in _CALENDAR_ROUNDS:
        templates[(title_key, category.value)][round_month] = template
    return dict(templates)


_CURRENT_TITLES = _current_title_templates()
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

    Rounds not due yet record nothing and count only in ``rounds_not_due``.
    ``rounds_skipped``, ``rounds_with_exclusions`` and ``animals_excluded``
    are the batch quarantine pass's. ``rounds_manual_keep_listed`` counts the
    manual rounds whose arrivals must stay listed (CCPP, HS), and
    ``rounds_applied`` the rounds whose changes ``--apply`` has committed so
    far (a run that stops part-way keeps them).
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
    rounds_manual_keep_listed: int = 0
    titles_updated: int = 0
    rounds_applied: int = 0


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
    # Those the protocol never gives (CCPP, HS): the arrivals must stay listed.
    never_given: tuple[str, ...] = ()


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
    # Targets added with a reason (by hand or at a batch release) that have
    # since left the herd: the repair never excludes them, so the owner decides.
    departed_added_by_hand: int = 0
    title_updated: bool = False
    # --verbose: the tags each pass touched, printed under the round's line.
    details: list[str] = field(default_factory=list)

    @property
    def quarantine_action(self) -> str:
        return self.quarantine.action if self.quarantine is not None else "none"

    @property
    def quarantine_excluded(self) -> int:
        if self.quarantine is None or self.quarantine.action != "exclude":
            return 0
        return len(self.quarantine.quarantine_targets)

    @property
    def keeps_arrivals_listed(self) -> bool:
        """A manual round whose arrivals must not be excluded (CCPP, HS)."""
        return self.quarantine is not None and bool(
            self.quarantine.action == "manual" and self.quarantine.never_given
        )

    @property
    def changes(self) -> bool:
        """The passes record something in this round (were it due)."""
        return bool(
            self.credited
            or self.departed
            or self.age_gate
            or self.completes
            or self.title_updated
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
        if self.title_updated:
            line += " title_updated=True"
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
    """Snapshot members with a known or estimated birth date (the date of
    birth, else the estimated one, as the fixed snapshot reads it) younger
    than the round's first-dose age on ``day`` that still miss a component."""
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


async def _coverage_units(db: AsyncSession, task_id: int) -> set[tuple[int, str]]:
    """(animal id, component) of every coverage row the round holds."""
    rows = await db.execute(
        select(HealthRoundCoverage.animal_id, HealthRoundCoverage.component).where(
            HealthRoundCoverage.task_id == task_id
        )
    )
    return {(int(animal_id), str(component)) for animal_id, component in rows.all()}


def _component_view(round_: HealthRound, component: str) -> HealthRound:
    """The round as precredit_round_coverage reads it, asking one component.

    A transient copy, never added to the session: the recent-dose pre-credit
    reads only the task, the farm and ``required_components`` (to pick the
    templates it credits), and writes coverage rows of the real round, which
    the coverage contract trigger checks against the stored one.
    """
    return HealthRound(
        task_id=round_.task_id,
        farm_id=round_.farm_id,
        snapshot_at=round_.snapshot_at,
        required_components=[component],
    )


async def _birth_dates(
    db: AsyncSession, farm_id: int, animal_ids: Collection[int]
) -> dict[int, date | None]:
    """Each animal's effective birth date: the date of birth, else the
    estimated one, as the kids' course reads it (young_stock._dob)."""
    rows = await db.execute(
        select(Animal.id, func.coalesce(Animal.date_of_birth, Animal.estimated_dob)).where(
            Animal.farm_id == farm_id, Animal.id.in_(sorted(set(animal_ids)))
        )
    )
    return {int(animal_id): dob for animal_id, dob in rows.all()}


def _valid_from(dob: date | None, programme: CourseProgramme | None) -> date | None:
    """The first day a dose of a kids' course programme counts for the course
    (young_stock._valid_dose): ``VALID_DOSE_EARLY_DAYS`` before the
    first-dose age, ``VALID_DOSE_EARLY_DAYS_LIVE`` for a live vaccine
    (health-07, services/vaccine_course). None when any dose counts (not a
    course programme, or no birth date to check)."""
    if programme is None or dob is None:
        return None
    return add_months(dob, programme.first_dose_age_months) - timedelta(
        days=valid_dose_tolerance_days(programme.name)
    )


def _schedule_next_due(
    dose_day: date,
    vet_next_due: date | None,
    *,
    primed: bool,
    interval: timedelta | None,
    repeat_months: float,
) -> date:
    """The date the per-animal schedule shows this latest dose's programme due
    again (vaccination_schedule_for_animal): the vet-set next-due date when
    the dose carries one, else a booster programme's booster date after a
    lone dose, else the repeat date."""
    if vet_next_due is not None:
        return vet_next_due
    if interval is not None and not primed:
        return dose_day + interval
    return add_months(dose_day, repeat_months)


async def _validly_dosed(
    db: AsyncSession,
    farm_id: int,
    programme: CourseProgramme,
    *,
    day: date,
    animal_ids: list[int],
    birth: dict[int, date | None],
) -> list[int]:
    """The animals whose latest dose of a kids' course programme today's
    window may credit (pass 2's first half, health-fu-05).

    precredit_recent_coverage credits a target's latest dose of the template
    with no course-validity check, and counts any earlier dose as priming
    a lone one. The course (young_stock._valid_dose) counts a dose only from
    ``VALID_DOSE_EARLY_DAYS`` before the first-dose age, so an animal is left
    out when its latest dose (on or before ``day``) is older than that, and,
    for a booster programme, when that dose had no valid dose before it, no
    vet-set next-due date, and its booster date has come: an under-age dose
    does not prime it, so the round's dose is that booster. Animals with no
    dose are left out (nothing to credit); the window, type and vet-date
    rules stay precredit_recent_coverage's.
    """
    if not animal_ids:
        return []
    doses = (
        await db.execute(
            select(HealthEvent.animal_id, HealthEvent.date, HealthEvent.next_due_date)
            .where(
                HealthEvent.farm_id == farm_id,
                HealthEvent.schedule_template_id == programme.template_id,
                HealthEvent.animal_id.in_(sorted(set(animal_ids))),
                HealthEvent.date <= day,
                # hfu-09: a voided record is no dose.
                live_health_event(),
            )
            .order_by(HealthEvent.animal_id, HealthEvent.date, HealthEvent.id)
        )
    ).all()
    history: dict[int, list[tuple[date, date | None]]] = defaultdict(list)
    for animal_id, dose_day, next_due in doses:
        history[int(animal_id)].append((dose_day, next_due))
    creditable: list[int] = []
    for animal, animal_doses in sorted(history.items()):
        *earlier, (dose_day, next_due) = animal_doses
        valid_from = _valid_from(birth.get(animal), programme)
        if valid_from is None:
            creditable.append(animal)  # no birth date to check: any dose counts
            continue
        if dose_day < valid_from:
            continue  # an under-age dose: no valid dose for the course
        primed = any(prior >= valid_from for prior, _next_due in earlier)
        if (
            programme.booster_days
            and next_due is None
            and not primed
            and dose_day + timedelta(days=programme.booster_days) <= day
        ):
            continue  # a lone valid dose whose booster has come
        creditable.append(animal)
    return creditable


async def _credit_todays_window(
    db: AsyncSession,
    cohort: RoundCohort,
    round_: HealthRound,
    category: str,
    *,
    day: date,
    animal_ids: list[int],
    credited_at: datetime,
) -> None:
    """Pass 2's first half: the round's own pre-credit on today's window.

    A young-stock round's course rule already checks each dose's validity.
    Any other round is credited component by component: a kids' course
    programme only for the animals _validly_dosed keeps (health-fu-05: an
    under-age PPR dose in today's window no longer closes a pre-fix round
    for a kid the kids' course can no longer take), every other programme
    (HS, CCPP, deworming) for every open target, as before.
    """
    if cohort.young_stock is not None:
        await precredit_round_coverage(
            db, cohort, round_, category, day, credited_at=credited_at, animal_ids=animal_ids
        )
        return
    course = {programme.name: programme for programme in await load_course(db)}
    birth = await _birth_dates(db, round_.farm_id, animal_ids)
    for name in round_.required_components:
        programme = course.get(name)
        owed = (
            animal_ids
            if programme is None
            else await _validly_dosed(
                db, round_.farm_id, programme, day=day, animal_ids=animal_ids, birth=birth
            )
        )
        if owed:
            await precredit_round_coverage(
                db,
                cohort,
                _component_view(round_, name),
                category,
                day,
                credited_at=credited_at,
                animal_ids=owed,
            )


async def _credit_doses_since_due(
    db: AsyncSession,
    cohort: RoundCohort,
    task: Task,
    round_: HealthRound,
    *,
    day: date,
    animal_ids: list[int],
    credited_at: datetime,
) -> None:
    """Pass 2's second half: credit_open_rounds' rule for doses recorded before the upgrade.

    credit_open_rounds applies the round's own rule to every dose recorded
    since the upgrade as of max(dose day, due date), on the day it is
    recorded. The repair runs months later, so it reads each target's latest
    dose of the component's template on or before ``day`` (the dose the
    per-animal schedule and the pre-credit read the programme's status
    from) and credits it only when it was given on or after the round's due
    date (``task.due_date <= dose day <= day``), by precredit_round_coverage
    as of its own date, component by component and oldest day first. Left
    asked, because the round's dose is owed again (or was never validly
    given):

    * the dose is dated before the due date: only today's window (pass 2's
      first half) credits it. Its repeat date falls before the series' next
      round (about the due date plus the repeat interval), so crediting it
      months after the due date could leave the animal overdue and unasked
      until that round; the round asks for it now instead;
    * the dose's vet-set next-due date is on or before ``day`` (the vet's
      date decides, as on the schedule page and in pass 2's own window);
    * it is a booster programme's lone dose whose booster date is on or
      before ``day``: the round's dose is then that booster, and no
      young-stock booster round asks for one older than its catch-up window
      (HS has no booster round at all);
    * its repeat date (the dose plus the template's repeat interval) is on
      or before ``day``: a dose of a round left open for a cycle can
      already be that old, and crediting it would leave an overdue animal
      unasked until the next cycle;
    * it is a kids' course programme's dose given before the course counts
      it (``VALID_DOSE_EARLY_DAYS`` before the first-dose age, from a known
      or estimated birth date): no valid dose, so the round asks for one now,
      when the kids' course may no longer reach the animal. An earlier dose
      that young does not prime the programme either.

    Only whole-herd rounds: the young-stock and quarantine catch-up rounds
    are declared by the fixed code, and credit_open_rounds has credited each
    dose recorded since by that same rule.
    """
    if not animal_ids or task.due_date > day:
        return
    if cohort.young_stock is not None or cohort.catch_up is not None:
        return
    templates = (
        await db.execute(
            select(
                VaccineTemplate.name,
                VaccineTemplate.id,
                VaccineTemplate.repeat_months,
                VaccineTemplate.booster_weeks,
            )
            .where(VaccineTemplate.name.in_(round_.required_components))
            .order_by(VaccineTemplate.name)
        )
    ).all()
    course = {programme.name: programme for programme in await load_course(db)}
    birth = await _birth_dates(db, round_.farm_id, animal_ids)
    covered = await _coverage_units(db, task.id)
    asks: dict[tuple[date, str], set[int]] = defaultdict(set)
    for name, template_id, repeat_months, booster_weeks in templates:
        if not repeat_months or repeat_months <= 0:
            continue  # the pre-credit credits no dose of such a template
        interval = _booster_interval(float(booster_weeks)) if booster_weeks else None
        owing = [animal_id for animal_id in animal_ids if (animal_id, name) not in covered]
        if not owing:
            continue
        # Every dose of the template, of any type, as the pre-credit's
        # latest-dose and prior-dose probes read them, oldest first.
        doses = (
            await db.execute(
                select(
                    HealthEvent.animal_id,
                    HealthEvent.date,
                    HealthEvent.next_due_date,
                    HealthEvent.type,
                )
                .where(
                    HealthEvent.farm_id == round_.farm_id,
                    HealthEvent.schedule_template_id == template_id,
                    HealthEvent.animal_id.in_(owing),
                    HealthEvent.date <= day,
                    live_health_event(),
                )
                .order_by(HealthEvent.animal_id, HealthEvent.date, HealthEvent.id)
            )
        ).all()
        history: dict[int, list[tuple[date, date | None, str]]] = defaultdict(list)
        for animal_id, dose_day, next_due, kind in doses:
            history[int(animal_id)].append((dose_day, next_due, str(kind)))
        for animal, animal_doses in history.items():
            *earlier, (dose_day, next_due, kind) = animal_doses
            if dose_day < task.due_date:
                continue  # before the round fell due: only today's window credits it
            if kind != task.category:
                continue  # the pre-credit never credits past a later dose of another type
            valid_from = _valid_from(birth.get(animal), course.get(name))
            if valid_from is not None and dose_day < valid_from:
                continue  # an under-age dose: the course does not count it
            primed = any(valid_from is None or prior >= valid_from for prior, _, _ in earlier)
            due_again = _schedule_next_due(
                dose_day,
                next_due,
                primed=primed,
                interval=interval,
                repeat_months=float(repeat_months),
            )
            if due_again <= day:
                continue  # owed again on the schedule: the round asks for it
            asks[(dose_day, name)].add(animal)  # max(dose day, due date)
    for (credit_day, name), owed in sorted(asks.items()):
        await precredit_round_coverage(
            db,
            cohort,
            _component_view(round_, name),
            task.category,
            credit_day,
            credited_at=credited_at,
            animal_ids=sorted(owed),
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
    never_given = tuple(
        component for component in unsettled if component not in QUARANTINE_PROTOCOL_PROGRAMMES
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
    return RoundPlan(farm.id, task.id, action, quarantine, open_targets, unsettled, never_given)


def _keyed_title(task: Task) -> str | None:
    """The current cadence title of a calendar round, from its args (a
    month-less legacy PPR round: ANNIVERSARY_PPR_TITLE)."""
    if task.title_key is None:
        return None
    by_month = _CURRENT_TITLES.get((task.title_key, task.category))
    args = task.title_args if isinstance(task.title_args, dict) else {}
    year = args.get("year")
    if by_month is None or isinstance(year, bool) or not isinstance(year, int):
        return None
    if not 1 <= year <= 9999:
        return None
    if task.title_key == _PPR_TITLE_KEY and "month" not in args:
        return ANNIVERSARY_PPR_TITLE.format(year=year)
    month = args.get("month")
    if not isinstance(month, str) or month not in _MONTH_NAMES:
        return None
    templates = set(by_month.values())
    template = (
        next(iter(templates))
        if len(templates) == 1
        else by_month.get(_MONTH_NAMES.index(month) + 1)
    )
    if template is None:
        return None
    return template.format(month=month, year=year)


def _short_programme_name(name: str) -> str:
    """A programme as a title names it: its abbreviation when the template
    name ends with one in brackets ("Enterotoxaemia (ET)" -> "ET")."""
    if name.endswith(")") and " (" in name:
        return name[name.rindex(" (") + 2 : -1]
    return name


def _listed_animals_qualifier(cohort: RoundCohort) -> str | None:
    """What replaces "— all animals" (pass 6), or None to keep the words. A
    round with a programme the kids' rounds do not give (young_stock_gap: HS
    in the ET + HS round) names the course vaccines that gate it, since young
    kids get only those in the kids' rounds; any other gated round keeps the
    general wording. A round whose every programme is outside the kids'
    course (CCPP, HS, deworming, each gated at its own first-dose age since
    health-07) names none: no kids' round gives them, so it keeps its words."""
    if not cohort.young_stock_gap:
        return LISTED_ANIMALS_ONLY
    gating = [
        _short_programme_name(name)
        for name in cohort.components
        if name not in cohort.young_stock_gap
    ]
    if not gating:
        return None
    vaccines = gating[0] if len(gating) == 1 else f"{', '.join(gating[:-1])} and {gating[-1]}"
    return LISTED_ANIMALS_GATED_BY.format(vaccines=vaccines)


def _qualified_title(task: Task, cohort: RoundCohort) -> str | None:
    """The stored title with its "— all animals" replaced by who the round
    lists (_listed_animals_qualifier), shortened to "— listed animals only"
    past the column; None when nothing gates it or it says no such thing."""
    if LEGACY_ALL_ANIMALS not in task.title or not cohort.min_age_months:
        return None
    qualifier = _listed_animals_qualifier(cohort)
    if qualifier is None:
        return None
    title = task.title.replace(LEGACY_ALL_ANIMALS, qualifier)
    if len(title) > MAX_TASK_TITLE_LENGTH:
        title = task.title.replace(LEGACY_ALL_ANIMALS, _LISTED_ANIMALS_SHORT)
    return title


def _repaired_title(task: Task, cohort: RoundCohort) -> str | None:
    """The title the fixed code gives this open round, or None to keep it (pass 6).

    A calendar or PPR round gets its title key's current template. A round
    from before title keys (title_key NULL, so every surface shows the stored
    title) whose programmes gate by age has its "— all animals" replaced by
    "— listed animals only (young kids get it in the kids' rounds)", or, for
    a round that also asks a programme the kids' rounds do not give (HS in
    the ET + HS round), "— listed animals only (kids too young for ET get it
    in the kids' rounds)"; the year stays, so the cadence's legacy occurrence
    probe still finds it. A round no course programme gates (CCPP, HS,
    deworming) keeps its words: the kids' rounds do not give those. The new
    title must fit the column and map to the same programmes the old one did.

    herd-vaccines-01-cadence: a keyed round whose key's current template
    names other programmes (an ET + HS round from before the 1 May round
    asked ET only) has its "— all animals" replaced in the same way instead,
    so it keeps its programmes.
    """
    if task.title_key is not None:
        title = _keyed_title(task)
        if title is not None and template_names_for_task(
            title, task.category
        ) != template_names_for_task(task.title, task.category):
            title = _qualified_title(task, cohort)
    else:
        title = _qualified_title(task, cohort)
    if title is None or title == task.title or len(title) > MAX_TASK_TITLE_LENGTH:
        return None
    if template_names_for_task(title, task.category) != template_names_for_task(
        task.title, task.category
    ):
        return None
    return title


async def _tags(db: AsyncSession, farm_id: int, animal_ids: Collection[int]) -> dict[int, str]:
    if not animal_ids:
        return {}
    rows = await db.execute(
        select(Animal.id, Animal.tag_number).where(
            Animal.farm_id == farm_id, Animal.id.in_(sorted(set(animal_ids)))
        )
    )
    return {int(animal_id): str(tag) for animal_id, tag in rows.all()}


async def _credited_dose_days(
    db: AsyncSession, task_id: int, units: Collection[tuple[int, str]]
) -> dict[tuple[int, str], date]:
    """The date of the dose each new coverage row points at (--verbose)."""
    if not units:
        return {}
    wanted = set(units)
    rows = await db.execute(
        select(HealthRoundCoverage.animal_id, HealthRoundCoverage.component, HealthEvent.date)
        .join(HealthEvent, HealthEvent.id == HealthRoundCoverage.health_event_id)
        .where(
            HealthRoundCoverage.task_id == task_id,
            live_health_event(),
            HealthRoundCoverage.animal_id.in_(sorted({animal_id for animal_id, _ in wanted})),
        )
    )
    return {
        (int(animal_id), str(component)): dose_day
        for animal_id, component, dose_day in rows.all()
        if (int(animal_id), str(component)) in wanted
    }


def _tag_list(tags: dict[int, str], animal_ids: Collection[int]) -> str:
    names = sorted(tags.get(animal_id, f"#{animal_id}") for animal_id in animal_ids)
    return ", ".join(names) if names else "none"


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
    verbose: bool = False,
) -> RoundRepair:
    """Record the six passes in order; the caller keeps or rolls them back.

    Every animal a pass touches is one the caller locked (``locked``): the
    targets not excluded that still lack a component, read under the farm's
    manual-duty queue mutex, which every target addition also takes, so the
    set can only shrink before the passes run.
    """
    repair = RoundRepair(farm.id, task.id, not_due=task.due_date > day)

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

    # 2. Credit the doses already recorded, by the round's own rule: on
    # today's window, then each dose given since the round fell due, as
    # credit_open_rounds counts a dose recorded since the upgrade.
    cohort = await round_cohort_for_task(db, task)
    credited: list[tuple[int, str]] = []
    if cohort.components:
        uncovered = [
            animal_id for animal_id in await _unfinished_targets(db, round_) if animal_id in locked
        ]
        if uncovered:
            before = await _coverage_units(db, task.id)
            credited_at = utcnow()
            await _credit_todays_window(
                db,
                cohort,
                round_,
                task.category,
                day=day,
                animal_ids=uncovered,
                credited_at=credited_at,
            )
            await _credit_doses_since_due(
                db,
                cohort,
                task,
                round_,
                day=day,
                animal_ids=[
                    animal_id
                    for animal_id in await _unfinished_targets(db, round_)
                    if animal_id in locked
                ],
                credited_at=credited_at,
            )
            credited = sorted((await _coverage_units(db, task.id)) - before)
            repair.credited = len(credited)

    # Added with a reason and gone since: never excluded here, so reported
    # for the owner, unless pass 2 just credited what they lacked.
    added_and_gone = [
        animal_id for animal_id, _status in await _departed_targets(db, round_, added_by_hand=True)
    ]
    repair.departed_added_by_hand = len(added_and_gone)

    # 3. Batch quarantine (health-02).
    plan = await _plan_round(db, farm, task, round_, settled, day)
    if not locked.issuperset(plan.quarantine_targets):
        # Unreachable while every target addition takes the queue mutex;
        # never exclude an animal whose row this transaction did not lock.
        plan = RoundPlan(farm.id, task.id, "none", (), plan.open_targets)
    repair.quarantine = plan
    if plan.action == "skip":
        await skip_task(db, task, owner, SKIP_REASON)
    else:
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
        if plan.action in ("manual", "not-due") and repair.age_gate:
            # An arrival the age gate just excluded is no longer the
            # owner's to decide (R4).
            gated = set(repair.age_gate)
            left = tuple(
                animal_id for animal_id in plan.quarantine_targets if animal_id not in gated
            )
            repair.quarantine = replace(
                plan, action=plan.action if left else "none", quarantine_targets=left
            )

        # 5. Nothing left to record: complete, as the exclusion route does.
        if await round_is_complete(db, round_):
            await complete_task(db, task, owner)
            repair.completes = True

    # 6. An open round's title says who to dose (hfu-14).
    old_title = task.title
    if task.status == TaskStatus.PENDING.value:
        title = _repaired_title(task, cohort)
        if title is not None:
            task.title = title
            await db.flush()
            repair.title_updated = True

    if verbose:
        quarantine = repair.quarantine
        excluded = quarantine.quarantine_targets if repair.quarantine_excluded else ()
        # The arrivals a manual (or not-due) round leaves listed, or whose
        # whole-quarantine cohort made the pass skip the round.
        listed = (
            quarantine.quarantine_targets
            if quarantine is not None and quarantine.action in ("manual", "not-due", "skip")
            else ()
        )
        listed_label = (
            "quarantine_skipped_round"
            if quarantine is not None and quarantine.action == "skip"
            else "quarantine_left_listed"
        )
        tags = await _tags(
            db,
            farm.id,
            {
                *(animal_id for animal_id, _component in credited),
                *repair.departed,
                *excluded,
                *listed,
                *repair.age_gate,
                *added_and_gone,
            },
        )
        dose_days = await _credited_dose_days(db, task.id, credited)

        def dose_day(unit: tuple[int, str]) -> str:
            found = dose_days.get(unit)
            return found.isoformat() if found is not None else "date unknown"

        units = ", ".join(
            f"{tags.get(animal_id, f'#{animal_id}')} ({component}, "
            f"{dose_day((animal_id, component))})"
            for animal_id, component in sorted(
                credited, key=lambda unit: (tags.get(unit[0], ""), unit[1])
            )
        )
        repair.details = [
            f"  credited: {units or 'none'}",
            f"  departed_excluded: {_tag_list(tags, repair.departed)}",
            f"  quarantine_excluded: {_tag_list(tags, excluded)}",
            f"  age_gate_excluded: {_tag_list(tags, repair.age_gate)}",
        ]
        if listed:
            repair.details.append(f"  {listed_label}: {_tag_list(tags, listed)}")
        if added_and_gone:
            repair.details.append(f"  departed_added_by_hand: {_tag_list(tags, added_and_gone)}")
        if repair.title_updated:
            repair.details.append(f'  title: "{old_title}" -> "{task.title}"')
    return repair


async def _repair_round(
    db: AsyncSession,
    farm_id: int,
    task_id: int,
    *,
    apply: bool,
    settled: frozenset[str],
    verbose: bool = False,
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
        verbose=verbose,
    )
    if apply and not repair.not_due:
        await savepoint.commit()
    else:
        await savepoint.rollback()
    return repair


def _count(totals: RepairTotals, repair: RoundRepair) -> None:
    totals.rounds_scanned += 1
    totals.rounds_manual += int(repair.quarantine_action == "manual")
    totals.rounds_manual_keep_listed += int(repair.keeps_arrivals_listed)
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
    totals.titles_updated += int(repair.title_updated)


async def repair(
    sessions: async_sessionmaker[AsyncSession],
    *,
    apply: bool,
    farm_ids: list[int] | None = None,
    emit: Callable[[str], None] = print,
    verbose: bool = False,
    totals: RepairTotals | None = None,
) -> RepairTotals:
    """Report (dry-run) or record the repair; one transaction per round.

    ``totals`` (a fresh one by default) is updated as each round finishes,
    so a caller whose run stops part-way can still tell how many rounds
    ``--apply`` had already committed (``rounds_applied``).
    """
    totals = totals if totals is not None else RepairTotals()
    async with sessions() as db:
        settled = await protocol_settled_components(db)
        rounds = await _open_round_ids(db, farm_ids)
        await db.rollback()
    for farm_id, task_id in rounds:
        async with sessions() as db:
            result = await _repair_round(
                db, farm_id, task_id, apply=apply, settled=settled, verbose=verbose
            )
            if apply:
                await db.commit()
            else:
                await db.rollback()
        if apply and result.changes and not result.not_due:
            totals.rounds_applied += 1
        _count(totals, result)
        if result.reportable:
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
            "Settle the open herd rounds declared before the health-02/health-03 "
            "fixes: credit recorded doses, exclude targets that left the herd, "
            "batch quarantine arrivals and kids below the first-dose age, and "
            "give open rounds their current title (dry-run unless --apply)."
        )
    )
    # Every exclusion is recorded as approved by the farm owner, so the farm
    # scope is never implied: name the farm(s), or ask for all of them.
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
        help="record the credits, exclusions, skips, completions and titles; "
        "without this flag nothing is written",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="under each round's line, list the tags each pass credits or excludes",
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
        if progress.rounds_applied:
            print(
                f"Herd round repair stopped: {exc}; rounds already applied are kept; "
                "re-run to continue",
                file=sys.stderr,
            )
        elif progress.rounds_scanned:
            print(
                f"Herd round repair stopped: {exc}; nothing was written; re-run to continue",
                file=sys.stderr,
            )
        else:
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
        f"not_due={totals.rounds_not_due} manual={totals.rounds_manual} "
        f"titles_updated={totals.titles_updated}"
    )
    if totals.rounds_manual:
        print(
            f"{totals.rounds_manual} round(s) need a manual decision about their "
            "purchase-batch arrivals, which were left listed; the other changes on their "
            "lines were recorded (--apply) or would be (dry-run). The arrivals are still in "
            "quarantine, and the quarantine protocol never gives CCPP or HS and gives only a "
            "priming dose of FMD and ET.",
            file=sys.stderr,
        )
        keep_listed = totals.rounds_manual_keep_listed
        if keep_listed:
            print(
                f"{keep_listed} of them ask for CCPP or HS. {KEEP_LISTED_ADVICE}", file=sys.stderr
            )
        booster_only = totals.rounds_manual - keep_listed
        if booster_only > 0:
            print(
                f"{booster_only} of them ask only for FMD or ET. {BOOSTER_ONLY_ADVICE}",
                file=sys.stderr,
            )
    if totals.rounds_departed_added_by_hand:
        print(
            f"{totals.rounds_departed_added_by_hand} round(s) still list an animal that left "
            "the herd but was added with a reason (by hand or at a batch release). The repair "
            "never changes such an addition: exclude it on the round panel if the round "
            "should close (--verbose lists its tag).",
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
            "with --apply to record these changes (--verbose lists the animals of each pass).",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
