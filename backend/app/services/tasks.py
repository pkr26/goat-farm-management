"""Tasks / duties."""

# MAX_RECUR_DAYS lives in models.py.

from collections.abc import Collection, Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import Select, and_, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ..core.config import get_settings
from ..models import (
    GOAT_PROFILE,
    HISTORY_OVERRIDE_REASON_PREFIX,
    MAX_RECUR_DAYS,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    Farm,
    FarmMembership,
    KiddingRecord,
    KidEntry,
    PurchaseBatch,
    QuarantineReleaseDisplay,
    Role,
    Task,
    TaskCategory,
    TaskStatus,
    User,
    quarantine_release_args,
    quarantine_release_bucket,
    quarantine_release_display,
    quarantine_release_title,
    quarantine_schedule,
)
from ..permissions import TASKS_VIEW_ALL
from ..utils import business_date, today, utcnow
from ._common import (
    REBREED_AFTER_RESTING_DAYS,
    _clear_task_rejection,
    _schedule_rebreed,
)
from .animals import (
    ORPHANED_QUARANTINE_KIDS_SKIP_REASON,
    AwaitsQuarantineReleaseError,
    awaits_batch_release,
    born_in_quarantine_clause,
    bucket_transition_error,
    move_animal,
)
from .breeding import (
    PREGNANCY_LATE_MOVE_DAYS_BEFORE_EKD,
    pregnancy_bucket_for,
    schedule_remaining_pregnancy_moves,
)
from .health_rounds import add_released_animals_to_open_rounds

# Namespace for the per-farm manual-duty-queue mutex. Advisory lock keys are
# global to the database, so every acquisition of this counter must pass it.
MANUAL_TASK_QUEUE_LOCK_NAMESPACE = 4711


# breeding-fu-02: the weaning duty of a dam that kidded in her purchase
# quarantine, completed before her batch's release. The API sends it with the
# reason AWAITS_QUARANTINE_RELEASE; lib/server-error-phrases.ts pins it
# byte-exact for a path that drops the reason.
WEANING_AWAITS_QUARANTINE_RELEASE_DETAIL = (
    "The dam is waiting for her batch's quarantine release; complete the release first"
)


class ManualTaskCapacityError(ValueError):
    """The farm has no free slot in its bounded manual-duty queue."""


async def lock_manual_task_queue(db: AsyncSession, farm: Farm) -> None:
    """Take the transaction-scoped per-farm manual-duty queue mutex.

    This is deliberately an advisory lock rather than a lock on ``farms``.
    Task inserts take an FK KEY SHARE lock on that row, while animal-first
    domain writes may insert tasks after locking an Animal. A Farm row lock
    would therefore add the inverse Farm -> Animal edge and permit deadlocks.
    Keeping the primitive in the service layer also lets form-linked recurring
    duties use exactly the same mutex as the generic task routes.
    """
    await db.execute(
        select(
            func.pg_advisory_xact_lock(
                literal(MANUAL_TASK_QUEUE_LOCK_NAMESPACE),
                literal(farm.id),
            )
        )
    )


async def guard_manual_task_capacity_locked(db: AsyncSession, farm: Farm) -> None:
    """Require a free manual PENDING slot while ``lock_manual_task_queue`` is held."""
    limit = get_settings().max_pending_manual_tasks_per_farm
    bounded = (
        select(Task.id)
        .where(
            Task.farm_id == farm.id,
            Task.auto_generated.is_(False),
            Task.status == TaskStatus.PENDING.value,
        )
        .limit(limit)
        .subquery()
    )
    count = (await db.execute(select(func.count()).select_from(bounded))).scalar_one()
    if count >= limit:
        raise ManualTaskCapacityError(
            "This farm has reached its pending manual-duty limit; "
            "complete or skip existing duties first"
        )


def actionable_pending_task_predicate() -> ColumnElement[bool]:
    """A pending duty that can still be acted on through the task UI.

    Animal status workflows normally sweep their pending tasks. The bounded
    correlated EXISTS also hides legacy/out-of-process residue without joining
    or hydrating animals, while unlinked operational duties remain actionable.
    """
    active_animal = (
        select(Animal.id)
        .where(
            Animal.id == Task.animal_id,
            Animal.farm_id == Task.farm_id,
            Animal.status == AnimalStatus.ACTIVE.value,
        )
        .exists()
    )
    return and_(
        Task.status == TaskStatus.PENDING.value,
        or_(Task.animal_id.is_(None), active_animal),
    )


async def _guard_quarantine_release(
    db: AsyncSession,
    task: Task,
    locked_animals: list[Animal],
) -> list[Animal]:
    """Lock and validate a batch before its final quarantine move.

    A release is an auditable gate, not simply the passage of 45 calendar
    days: every preceding generated duty must have a completed record and no
    active animal may carry a recorded movement restriction/disease hold.
    """
    if not task.auto_generated or task.purchase_batch_id is None:
        raise ValueError("Movement side effects require an authoritative generated duty")
    batch = (
        await db.execute(
            select(PurchaseBatch).where(
                PurchaseBatch.id == task.purchase_batch_id,
                PurchaseBatch.farm_id == task.farm_id,
            )
        )
    ).scalar_one_or_none()
    if batch is None:
        raise ValueError("The quarantine release duty has no matching purchase batch")
    release_spec = next(
        (
            item
            for item in quarantine_schedule(batch)
            if item["category"] == TaskCategory.BUCKET_MOVE.value
        ),
        None,
    )
    if release_spec is None or task.due_date != release_spec["due_date"]:
        raise ValueError("The quarantine release duty does not match the recorded protocol date")

    prerequisites = list(
        (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == task.farm_id,
                    Task.purchase_batch_id == task.purchase_batch_id,
                    Task.id != task.id,
                )
                .order_by(Task.id)
                .with_for_update()
            )
        ).scalars()
    )
    # breeding-01: once no bought animal of the batch is left, the sweep
    # closes its protocol doses (nobody can be dosed) but keeps this release
    # for the kids born in quarantine; such a prerequisite is accepted.
    no_bought_animal_left = not any(
        animal.purchase_batch_id == task.purchase_batch_id
        and animal.status == AnimalStatus.ACTIVE.value
        for animal in locked_animals
    )
    incomplete = [
        item
        for item in prerequisites
        if item.status not in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value)
        and not (
            no_bought_animal_left
            and item.status == TaskStatus.SKIPPED.value
            and item.skip_reason == ORPHANED_QUARANTINE_KIDS_SKIP_REASON
        )
    ]
    if incomplete:
        raise ValueError("All recorded quarantine prerequisite tasks must be completed first")
    # The router locks every ACTIVE animal in the batch, including animals an
    # owner historically reclassified out of QUARANTINE, and every kid born in
    # quarantine to the batch's animals (breeding-01). That wider lock set
    # closes the gap where such an animal could race back into QUARANTINE after
    # the target snapshot but before the release committed, leaving it stranded
    # behind an already-DONE release duty. Only the animals actually awaiting
    # release are validated/moved here; a prior historical classification is
    # otherwise left untouched.
    animals = [
        animal for animal in locked_animals if animal.current_bucket == Bucket.QUARANTINE.value
    ]
    if any(animal.movement_restricted or animal.suspected_scheduled_disease for animal in animals):
        raise ValueError(
            "Quarantine release is blocked by a recorded movement restriction or disease hold"
        )
    return animals


QUARANTINE_RELEASE_REASON = "45-day quarantine complete"


@dataclass(frozen=True, slots=True)
class ReleaseAnimalRow:
    """The facts the day-45 release plans one animal's pen from (breeding-01,
    animals-fu-01): an Animal's columns, or the same columns read for a
    pending release duty's display. Never a row to move."""

    id: int
    tag_number: str
    sex: str
    purchase_batch_id: int | None
    dam_id: int | None
    status: str
    current_bucket: str

    @classmethod
    def of(cls, animal: Animal) -> "ReleaseAnimalRow":
        return cls(
            id=animal.id,
            tag_number=animal.tag_number,
            sex=animal.sex,
            purchase_batch_id=animal.purchase_batch_id,
            dam_id=animal.dam_id,
            status=animal.status,
            current_bucket=animal.current_bucket,
        )


@dataclass(frozen=True, slots=True)
class PlannedRelease:
    """Where the day-45 release puts one animal, and why (breeding-01)."""

    animal: ReleaseAnimalRow
    bucket: str
    reason: str
    pregnancy: BreedingRecord | None = None


class QuarantineReleaseTarget:
    """A PlannedRelease for a locked Animal the release moves."""

    __slots__ = ("animal", "bucket", "pregnancy", "reason")

    def __init__(
        self,
        animal: Animal,
        bucket: str,
        reason: str,
        pregnancy: BreedingRecord | None = None,
    ) -> None:
        self.animal = animal
        self.bucket = bucket
        self.reason = reason
        self.pregnancy = pregnancy


@dataclass(frozen=True, slots=True)
class ReleaseBreedingFacts:
    """What the release reads about bought does (breeding-01): each one's
    open pregnancy, and the does that kidded since their purchase date."""

    open_pregnancy: dict[int, BreedingRecord]
    kidded_since_purchase: frozenset[int]


async def release_breeding_facts(
    db: AsyncSession, farm_id: int, doe_ids: Collection[int]
) -> ReleaseBreedingFacts:
    """The one probe the release and its duty's display both use
    (animals-fu-01): for these bought does, an open CONFIRMED_PREGNANT
    record with no kidding (the latest one when there are several), and
    whether she kidded on or after her own purchase batch's date."""
    if not doe_ids:
        return ReleaseBreedingFacts({}, frozenset())
    open_pregnancy: dict[int, BreedingRecord] = {}
    for record in (
        await db.execute(
            select(BreedingRecord)
            .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.doe_id.in_(doe_ids),
                BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
                KiddingRecord.id.is_(None),
            )
            .order_by(BreedingRecord.id)
        )
    ).scalars():
        open_pregnancy[record.doe_id] = record
    kidded = frozenset(
        (
            await db.execute(
                select(KiddingRecord.doe_id)
                .join(
                    Animal,
                    and_(Animal.id == KiddingRecord.doe_id, Animal.farm_id == farm_id),
                )
                .join(
                    PurchaseBatch,
                    and_(
                        PurchaseBatch.id == Animal.purchase_batch_id,
                        PurchaseBatch.farm_id == farm_id,
                    ),
                )
                .where(
                    KiddingRecord.farm_id == farm_id,
                    KiddingRecord.doe_id.in_(doe_ids),
                    KiddingRecord.date >= PurchaseBatch.date,
                )
            )
        ).scalars()
    )
    return ReleaseBreedingFacts(open_pregnancy, kidded)


def _bought_does_awaiting(batch_id: int, releasing: Sequence[ReleaseAnimalRow]) -> list[int]:
    """The bought does of this batch the release moves (breeding-01)."""
    return [
        animal.id
        for animal in releasing
        if animal.sex == "F" and animal.purchase_batch_id == batch_id
    ]


def plan_quarantine_release(
    batch_id: int,
    releasing: Sequence[ReleaseAnimalRow],
    herd: Sequence[ReleaseAnimalRow],
    facts: ReleaseBreedingFacts,
    on_date: date,
) -> list[PlannedRelease]:
    """Where the batch release puts each animal awaiting it (breeding-01).

    ``releasing`` are the animals in QUARANTINE the release moves; ``herd``
    the batch's ACTIVE animals and the kids born in quarantine to them (the
    release's locked set), in which a kid's dam is looked up.

    * a bought doe with an open pregnancy: the pregnancy bucket of her
      gestation day on the release date (pregnancy_bucket_for);
    * a bought doe that kidded in quarantine: RECOVERY, where her postpartum
      and weaning duties expect her;
    * a kid born in quarantine: RECOVERY with its dam while she is ACTIVE and
      goes (or already is) there, otherwise its kid pen by sex;
    * every other bought animal by sex (animals-01 / UI decision 7): a male
      to MALE_KIDS, never among FOUNDATION's doelings; a female to
      FOUNDATION (quarantine_release_bucket).

    Pure: the release moves these targets, and the duty's display names
    them (animals-fu-01), so the two can never disagree.
    """
    targets: dict[int, PlannedRelease] = {}
    for animal in releasing:
        if animal.purchase_batch_id != batch_id:
            continue
        if animal.id in facts.kidded_since_purchase:
            targets[animal.id] = PlannedRelease(
                animal,
                Bucket.RECOVERY.value,
                f"{QUARANTINE_RELEASE_REASON} — kidded in quarantine",
            )
        elif animal.id in facts.open_pregnancy:
            pregnancy = facts.open_pregnancy[animal.id]
            gestation_day = (on_date - pregnancy.breeding_date).days
            targets[animal.id] = PlannedRelease(
                animal,
                pregnancy_bucket_for(gestation_day),
                f"{QUARANTINE_RELEASE_REASON} — pregnant, gestation day {gestation_day}",
                pregnancy,
            )
        else:
            targets[animal.id] = PlannedRelease(
                animal, quarantine_release_bucket(animal.sex), QUARANTINE_RELEASE_REASON
            )
    animals_by_id = {animal.id: animal for animal in herd}
    for animal in releasing:
        if animal.id in targets:
            continue
        dam = animals_by_id.get(animal.dam_id) if animal.dam_id is not None else None
        dam_target = targets.get(dam.id) if dam is not None else None
        dam_in_recovery = dam is not None and (
            (dam_target is not None and dam_target.bucket == Bucket.RECOVERY.value)
            or (dam_target is None and dam.current_bucket == Bucket.RECOVERY.value)
        )
        if dam is not None and dam.status == AnimalStatus.ACTIVE.value and dam_in_recovery:
            targets[animal.id] = PlannedRelease(
                animal,
                Bucket.RECOVERY.value,
                f"{QUARANTINE_RELEASE_REASON} — with its dam",
            )
        else:
            targets[animal.id] = PlannedRelease(
                animal,
                Bucket.MALE_KIDS.value if animal.sex == "M" else Bucket.FEMALE_KIDS.value,
                f"{QUARANTINE_RELEASE_REASON} — dam no longer with it, early wean",
            )
    return [targets[animal.id] for animal in releasing]


async def _quarantine_release_targets(
    db: AsyncSession,
    task: Task,
    releasing: list[Animal],
    locked_animals: list[Animal],
    on_date: date,
) -> list[QuarantineReleaseTarget]:
    """Where the batch release puts each animal awaiting it (breeding-01);
    see plan_quarantine_release."""
    batch_id = task.purchase_batch_id
    if batch_id is None:  # pragma: no cover - only batch releases reach here
        raise ValueError("The quarantine release duty has no purchase batch")
    rows = [ReleaseAnimalRow.of(animal) for animal in releasing]
    facts = await release_breeding_facts(db, task.farm_id, _bought_does_awaiting(batch_id, rows))
    animals_by_id = {animal.id: animal for animal in releasing}
    return [
        QuarantineReleaseTarget(
            animals_by_id[planned.animal.id], planned.bucket, planned.reason, planned.pregnancy
        )
        for planned in plan_quarantine_release(
            batch_id,
            rows,
            [ReleaseAnimalRow.of(animal) for animal in locked_animals],
            facts,
            on_date,
        )
    ]


def release_display_of(
    placements: Iterable[QuarantineReleaseTarget | PlannedRelease],
) -> QuarantineReleaseDisplay | None:
    """The pens and exceptions a release duty names for these placements
    (animals-fu-01): every animal it moves, the kids born in quarantine
    included, so no animal is penned by a text that does not fit it."""
    return quarantine_release_display(
        (planned.animal.tag_number, planned.bucket) for planned in placements
    )


def release_duty_display(
    task: Task, display: QuarantineReleaseDisplay | None
) -> tuple[str, dict[str, Any]]:
    """The title and title_args a duty is shown with (animals-01-fu,
    animals-fu-01).

    A PENDING day-45 release duty names where the animals its release will
    move go, read now rather than frozen at batch creation (a doe can be
    recorded pregnant or kid in quarantine, an animal can die):
    ``display`` comes from pending_release_displays, which plans the batch
    as the release does. ``title_args.destinations`` are the pens the text
    names, ``exceptions`` every animal placed elsewhere, and the English
    title says the same as far as its column allows (quarantine_release_title
    counts the rest). The duty is recognised as complete_task releases it
    (Task.is_quarantine_release_duty), so a keyless release
    generated before title keys names its pens too (the client shows a
    keyless title as written). A completed release carries the pens it used
    on its row. Any other duty, a release whose batch has nobody left in
    quarantine, or a read that loaded no display is shown as stored, so the
    client's legacy per-key default applies.
    """
    if (
        display is None
        or not task.is_quarantine_release_duty
        or task.status != TaskStatus.PENDING.value
        or task.purchase_batch_id is None
    ):
        return task.title, task.title_args
    return (
        quarantine_release_title(
            task.title,
            display["destinations"],
            batch_id=task.purchase_batch_id,
            exceptions=display["exceptions"],
        ),
        quarantine_release_args(task.title_args, display),
    )


async def pending_release_displays(
    db: AsyncSession,
    farm_id: int,
    tasks: Iterable[Task],
    farm_today: date,
) -> dict[int, QuarantineReleaseDisplay]:
    """The pens each PENDING day-45 release duty among ``tasks`` will name
    (animals-fu-01), keyed by task id: one batched read for every batch.

    The duty's batch is planned as the release would plan it on the day it
    can first be done, the later of its due date and ``farm_today`` (a
    generated duty cannot be completed before its due date): the batch's
    ACTIVE animals and the kids born in quarantine to them, the probe
    release_breeding_facts, and plan_quarantine_release. A duty whose batch
    has nobody left in quarantine gets no entry and is shown as stored.
    """
    releases = [
        task
        for task in tasks
        if task.is_quarantine_release_duty
        and task.status == TaskStatus.PENDING.value
        and task.farm_id == farm_id
    ]
    batch_ids = sorted({task.purchase_batch_id for task in releases if task.purchase_batch_id})
    if not batch_ids:
        return {}
    columns = (
        Animal.id,
        Animal.tag_number,
        Animal.sex,
        Animal.purchase_batch_id,
        Animal.dam_id,
        Animal.status,
        Animal.current_bucket,
    )
    # The release's locked set for each batch (api.tasks
    # _lock_completion_animals): its ACTIVE animals, and the ACTIVE kids
    # born in quarantine to them, which belong to no batch (their dam's).
    bought = (
        await db.execute(
            select(*columns, Animal.purchase_batch_id.label("batch_id")).where(
                Animal.farm_id == farm_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.purchase_batch_id.in_(batch_ids),
            )
        )
    ).all()
    dam = aliased(Animal)
    kids = (
        await db.execute(
            select(*columns, dam.purchase_batch_id.label("batch_id"))
            .join(dam, and_(dam.id == Animal.dam_id, dam.farm_id == Animal.farm_id))
            .where(
                Animal.farm_id == farm_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.purchase_batch_id.is_(None),
                dam.purchase_batch_id.in_(batch_ids),
                born_in_quarantine_clause(),
            )
        )
    ).all()
    herd_by_batch: dict[int, list[ReleaseAnimalRow]] = {}
    for row in sorted([*bought, *kids], key=lambda row: int(row.id)):
        herd_by_batch.setdefault(int(row.batch_id), []).append(
            ReleaseAnimalRow(
                id=row.id,
                tag_number=row.tag_number,
                sex=row.sex,
                purchase_batch_id=row.purchase_batch_id,
                dam_id=row.dam_id,
                status=row.status,
                current_bucket=row.current_bucket,
            )
        )
    releasing_by_batch = {
        batch_id: [animal for animal in herd if animal.current_bucket == Bucket.QUARANTINE.value]
        for batch_id, herd in herd_by_batch.items()
    }
    facts = await release_breeding_facts(
        db,
        farm_id,
        [
            doe_id
            for batch_id, releasing in releasing_by_batch.items()
            for doe_id in _bought_does_awaiting(batch_id, releasing)
        ],
    )
    displays: dict[int, QuarantineReleaseDisplay] = {}
    for task in releases:
        batch_id = task.purchase_batch_id
        if batch_id is None:  # pragma: no cover - a release names its batch
            continue
        releasing = releasing_by_batch.get(batch_id, [])
        display = release_display_of(
            plan_quarantine_release(
                batch_id,
                releasing,
                herd_by_batch.get(batch_id, []),
                facts,
                max(task.due_date, farm_today),
            )
        )
        if display is not None:
            displays[task.id] = display
    return displays


async def _litter_has_surviving_kid(
    db: AsyncSession, farm_id: int, kids: Sequence[KidEntry]
) -> bool:
    """Whether any kid of this litter is still in the herd.

    ``KidEntry.status`` is an immutable birth fact — selling or culling a kid
    never rewrites it — whereas ``replan_dam_after_last_kid_death`` decides the
    dam's postpartum duty from *live* herd status. Judging survivorship from
    the birth record here made the two disagree the moment a sibling left the
    herd alive: the producer skipped weaning and scheduled a postpartum duty
    that this guard could never accept, stranding the dam in RECOVERY with an
    uncompletable task. Both sides must therefore ask the same question.
    """
    # A stillborn carries no Animal row; a pre-auto-creation ALIVE row may also
    # have none, and its animal's fate is unknowable — fail closed there.
    if any(kid.animal_id is None and kid.status == "ALIVE" for kid in kids):
        return True
    animal_ids = [kid.animal_id for kid in kids if kid.animal_id is not None]
    if not animal_ids:
        return False
    survivor = (
        await db.execute(
            select(Animal.id)
            .where(
                Animal.farm_id == farm_id,
                Animal.id.in_(animal_ids),
                Animal.status == AnimalStatus.ACTIVE.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return survivor is not None


async def _linked_breeding_for_movement_task(
    db: AsyncSession, task: Task, linked_animal: Animal
) -> BreedingRecord:
    """Load the breeding record a generated animal-movement duty must carry.

    Shared provenance gate for every pregnancy-linked movement completion:
    only an auto-generated duty with its breeding link may move an animal,
    and the record must belong to this farm and this doe.
    """
    if not task.auto_generated or task.breeding_record_id is None:
        raise ValueError("Movement side effects require an authoritative generated duty")
    breeding = (
        await db.execute(
            select(BreedingRecord).where(
                BreedingRecord.id == task.breeding_record_id,
                BreedingRecord.farm_id == task.farm_id,
                BreedingRecord.doe_id == linked_animal.id,
            )
        )
    ).scalar_one_or_none()
    if breeding is None:
        raise ValueError("The movement duty has no matching breeding record")
    return breeding


async def _guard_generated_movement_task(
    db: AsyncSession,
    task: Task,
    linked_animal: Animal,
    breeding: BreedingRecord,
) -> tuple[KiddingRecord | None, list[KidEntry]]:
    """Verify that an animal-movement duty came from its recorded workflow."""
    movement_profile = GOAT_PROFILE
    kidding = (
        await db.execute(
            select(KiddingRecord).where(
                KiddingRecord.farm_id == task.farm_id,
                KiddingRecord.breeding_record_id == breeding.id,
                KiddingRecord.doe_id == linked_animal.id,
            )
        )
    ).scalar_one_or_none()
    kids: list[KidEntry] = []
    if kidding is not None:
        kids = list(
            (
                await db.execute(
                    select(KidEntry)
                    .where(
                        KidEntry.farm_id == task.farm_id,
                        KidEntry.kidding_record_id == kidding.id,
                    )
                    .order_by(KidEntry.id)
                )
            ).scalars()
        )

    if linked_animal.current_bucket == Bucket.RECOVERY.value:
        # The dam's RECOVERY exit only exists once no kid still depends on her.
        if kidding is None:
            raise ValueError("The postpartum movement duty has no eligible kidding record")
        if await _litter_has_surviving_kid(db, task.farm_id, kids):
            raise ValueError("The postpartum movement duty has no eligible kidding record")
        mortality_dates = [
            kid.mortality_reported_at for kid in kids if kid.mortality_reported_at is not None
        ]
        recovery_anchor = max([kidding.date, *mortality_dates])
        if task.due_date != recovery_anchor + timedelta(
            days=movement_profile.postpartum_recovery_days
        ):
            raise ValueError("The postpartum movement duty does not match the recovery date")
    elif (
        kidding is not None
        or breeding.outcome != BreedingOutcome.CONFIRMED_PREGNANT.value
        or breeding.expected_kidding_date is None
        or task.due_date
        != breeding.expected_kidding_date
        # Pre-kidding pen move ~2 weeks out.
        - timedelta(days=movement_profile.prepartum_move_lead_days)
    ):
        raise ValueError("The delivery movement duty does not match the recorded pregnancy")
    return kidding, kids


async def _guard_generated_weaning_task(db: AsyncSession, task: Task) -> set[int]:
    """Return this duty's litter after validating its species weaning-day
    provenance.

    ``animal_id`` identifies the dam, not the litter. New duties retain their
    breeding link; the due-date lookup remains for legacy rows created before
    that link was recorded. Returning the KidEntry animal ids prevents a stale
    duty for one kidding from weaning every RECOVERY child the doe has ever had.
    """
    if not task.auto_generated or task.animal_id is None:
        raise ValueError("Weaning side effects require an authoritative generated duty")
    weaning_profile = GOAT_PROFILE
    kidding_filters = [
        KiddingRecord.farm_id == task.farm_id,
        KiddingRecord.doe_id == task.animal_id,
        KiddingRecord.date == task.due_date - timedelta(days=weaning_profile.weaning_days),
    ]
    if task.breeding_record_id is not None:
        kidding_filters.append(KiddingRecord.breeding_record_id == task.breeding_record_id)
    kidding_id = (
        await db.execute(
            select(KiddingRecord.id).where(*kidding_filters).order_by(KiddingRecord.id).limit(1)
        )
    ).scalar_one_or_none()
    if kidding_id is None:
        raise ValueError("The weaning duty does not match a recorded kidding milestone")
    linked_ids = (
        await db.execute(
            select(KidEntry.animal_id).where(
                KidEntry.farm_id == task.farm_id,
                KidEntry.kidding_record_id == kidding_id,
                KidEntry.animal_id.is_not(None),
            )
        )
    ).scalars()
    return {animal_id for animal_id in linked_ids if animal_id is not None}


async def complete_task(
    db: AsyncSession,
    task: Task,
    user: User | None = None,
    *,
    locked_animals: list[Animal] | None = None,
    reference_date: date | None = None,
) -> Task:
    """Mark done (attributed) and apply side effects:
    - Day-45 quarantine BUCKET_MOVE (batch-linked) → release batch animals by sex
      (males to MALE_KIDS, females to FOUNDATION; breeding-01 places pregnant
      does, dams that kidded there and kids born there), freeze the pens and
      the animals placed elsewhere on the duty's title_args/title
      (animals-01-fu, animals-fu-01), list them in the open whole-herd
      rounds and catch up the CCPP/HS the herd had while they were in
      quarantine (hfu-02; the caller takes the manual-duty queue mutex first,
      as the catch-up round and a recurring round's successor are new tasks)
    - BUCKET_MOVE (animal-linked, pregnancy) → move doe to DELIVERY
    - BUCKET_MOVE (animal-linked, gestation day 100) → move doe PREGNANCY_EARLY
      to PREGNANCY_LATE (completes without moving when she is already past it)
    - BUCKET_MOVE (no-survivor kidding) → move recovered doe to RESTING
    - WEANING → kids to MALE_KIDS/FEMALE_KIDS by sex, dam to RESTING
    - a doe's RESTING exit (weaning, no-survivor postpartum) schedules her
      REBREED prompt (re-dating any pending one instead of duplicating)
    - recurring duty (recur_days) → schedule the next occurrence, recur_days
      after max(due_date, the completion work day ``reference_date``), when
      this is the series' latest occurrence (duties-01; see
      spawn_next_occurrence)

    For categories needing verification (CLEANING) DONE means "awaiting
    verification" — a tasks.verify holder turns it into VERIFIED. The review
    checks the work; it never holds back or re-dates the schedule.

    Idempotent: acting on a task that is not PENDING is a no-op, so a replayed
    completion (double submit, health form posting an old task_id) cannot
    re-apply side effects or spawn duplicate recurring occurrences.
    """
    if task.status != TaskStatus.PENDING.value:
        return task
    affected_animals = locked_animals or []
    animals_by_id = {animal.id: animal for animal in affected_animals}
    release_animals: list[Animal] | None = None
    release_targets: list[QuarantineReleaseTarget] = []
    movement_animal: Animal | None = None
    postpartum_doe: Animal | None = None
    day100_doe: Animal | None = None
    weaning_kids: list[Animal] | None = None
    weaning_doe: Animal | None = None
    weaning_doe_can_rest = False
    movement_date = reference_date
    if task.category in (TaskCategory.BUCKET_MOVE.value, TaskCategory.WEANING.value):
        # Task completion is an event on the farm's business calendar. Never
        # let move_animal's legacy/default timezone decide whether an evening
        # completion belongs to today or tomorrow for this particular farm.
        if movement_date is None:
            movement_farm = await db.get(Farm, task.farm_id)
            if movement_farm is None:  # pragma: no cover - FK boundary
                raise ValueError("The duty's farm no longer exists")
            movement_date = today(movement_farm.timezone)
        # Every movement gate below is reachable only for these two
        # categories, so the resolved (never-None) date is the one they use;
        # move_animal/reference gates now require it outright.
        resolved_movement_date = movement_date
    if task.category == TaskCategory.BUCKET_MOVE.value and task.purchase_batch_id is not None:
        if locked_animals is None:
            raise ValueError("Task completion animals were not pre-locked")
        release_animals = await _guard_quarantine_release(db, task, affected_animals)
        # breeding-01: each animal goes where it belongs (a pregnant doe by
        # gestation day, a dam that kidded here to RECOVERY with her kids, an
        # orphaned kid to its kid pen). Every move is checked before any is
        # made, so the release is all or nothing.
        release_targets = await _quarantine_release_targets(
            db, task, release_animals, affected_animals, resolved_movement_date
        )
        for planned in release_targets:
            if error := bucket_transition_error(
                planned.animal,
                planned.bucket,
                context="quarantine_release",
                reference_date=resolved_movement_date,
            ):
                raise ValueError(error)
    elif task.category == TaskCategory.BUCKET_MOVE.value:
        if locked_animals is None:
            raise ValueError("Task completion animals were not pre-locked")
        linked_animal = animals_by_id.get(task.animal_id) if task.animal_id is not None else None
        if linked_animal is None or linked_animal.farm_id != task.farm_id:
            raise ValueError("The animal linked to this movement duty is unavailable")
        movement_animal = linked_animal
        breeding = await _linked_breeding_for_movement_task(db, task, linked_animal)
        # The gestation-day-100 prompt (EKD − 50) is its own movement duty:
        # EARLY → LATE (legal only under the "manual" context), never a
        # DELIVERY/kidding shape, so it bypasses the gates below. Kidding and
        # abortion skip the row, so a PENDING one implies the pregnancy it
        # came from is still the live one.
        if (
            breeding.expected_kidding_date is not None
            and task.due_date
            == breeding.expected_kidding_date - timedelta(days=PREGNANCY_LATE_MOVE_DAYS_BEFORE_EKD)
        ):
            if breeding.outcome != BreedingOutcome.CONFIRMED_PREGNANT.value:
                raise ValueError("The day-100 movement duty does not match the recorded pregnancy")
            day100_doe = linked_animal
            # Already PREGNANCY_LATE (owner moved her manually), DELIVERY or
            # RECOVERY (she is past the step-up): the duty completes without
            # moving — never backward, never a second hop to DELIVERY.
            if linked_animal.current_bucket == Bucket.PREGNANCY_EARLY.value and (
                error := bucket_transition_error(
                    linked_animal,
                    Bucket.PREGNANCY_LATE.value,
                    context="manual",
                    reference_date=resolved_movement_date,
                )
            ):
                raise ValueError(error)
        else:
            kidding, kids = await _guard_generated_movement_task(db, task, linked_animal, breeding)
            if linked_animal.current_bucket == Bucket.RECOVERY.value:
                # The dam's RECOVERY exit only exists once no kid still depends on
                # her — mirror the gate _guard_generated_movement_task applies.
                if kidding is None or await _litter_has_surviving_kid(db, task.farm_id, kids):
                    raise ValueError("Postpartum recovery duty is invalid while a kid survives")
                if error := bucket_transition_error(
                    linked_animal,
                    Bucket.RESTING.value,
                    context="postpartum",
                    reference_date=resolved_movement_date,
                ):
                    raise ValueError(error)
                postpartum_doe = linked_animal
            elif linked_animal.current_bucket != Bucket.DELIVERY.value:
                if linked_animal.current_bucket not in (
                    Bucket.PREGNANCY_LATE.value,
                    Bucket.PREGNANCY_EARLY.value,
                ):
                    raise ValueError("The linked animal is not in a pregnancy bucket")
                if error := bucket_transition_error(
                    linked_animal,
                    Bucket.DELIVERY.value,
                    context="delivery",
                    reference_date=resolved_movement_date,
                ):
                    raise ValueError(error)
    elif task.category == TaskCategory.WEANING.value:
        if locked_animals is None:
            raise ValueError("Task completion animals were not pre-locked")
        litter_animal_ids = await _guard_generated_weaning_task(db, task)
        weaning_doe = animals_by_id.get(task.animal_id) if task.animal_id is not None else None
        if weaning_doe is None or weaning_doe.farm_id != task.farm_id:
            raise ValueError("The animal linked to this weaning duty is unavailable")
        if await awaits_batch_release(db, weaning_doe):
            # breeding-01: a dam that kidded in her purchase quarantine keeps
            # her kids there until her batch's release moves them to RECOVERY;
            # weaning before it would close this duty and move nobody,
            # stranding the litter. A home-bred or released dam the owner put
            # in the quarantine pen by override has no release coming: her
            # weaning runs as before, moving her RECOVERY kids to their pens
            # and leaving her where she is.
            raise AwaitsQuarantineReleaseError(WEANING_AWAITS_QUARANTINE_RELEASE_DETAIL)
        weaning_kids = [
            animal
            for animal in affected_animals
            if animal.id in litter_animal_ids
            and animal.dam_id == weaning_doe.id
            and animal.status == AnimalStatus.ACTIVE.value
            and animal.current_bucket == Bucket.RECOVERY.value
        ]
        # A retained older duty may be completed after the doe has another live
        # litter (supported by historical correction). Wean only the linked
        # litter and leave the dam in RECOVERY until every other *dependent*
        # kid's own milestone is complete. A farm-born adult retains dam_id and
        # can later return to RECOVERY for her own kidding; a genuine earlier
        # RECOVERY exit proves she is no longer dependent on this doe. History
        # overrides are corrections, not proof of weaning, and are excluded by
        # the same criterion used by final-kid-death replanning.
        other_recovery_ids = [
            animal.id
            for animal in affected_animals
            if animal.dam_id == weaning_doe.id
            and animal.id not in litter_animal_ids
            and animal.status == AnimalStatus.ACTIVE.value
            and animal.current_bucket == Bucket.RECOVERY.value
        ]
        other_dependent_id: int | None = None
        if other_recovery_ids:
            other_dependent_id = (
                await db.execute(
                    select(Animal.id)
                    .where(
                        Animal.id.in_(other_recovery_ids),
                        ~select(BucketMove.id)
                        .where(
                            BucketMove.animal_id == Animal.id,
                            BucketMove.from_bucket == Bucket.RECOVERY.value,
                            func.coalesce(BucketMove.reason, "").not_like(
                                f"{HISTORY_OVERRIDE_REASON_PREFIX}%"
                            ),
                        )
                        .correlate(Animal)
                        .exists(),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
        weaning_doe_can_rest = other_dependent_id is None

        def _weaning_target(animal: Animal) -> str | None:
            """Post-weaning bucket for one young animal (None → no move)."""
            return Bucket.MALE_KIDS.value if animal.sex == "M" else Bucket.FEMALE_KIDS.value

        moving_kids = [kid for kid in weaning_kids if _weaning_target(kid) is not None]
        candidates = [*moving_kids]
        # The dam is pre-flight-checked exactly when the completion can move
        # her (DELIVERY/RECOVERY → RESTING below). Dams wean out of RECOVERY
        # with their kids.
        if weaning_doe_can_rest and weaning_doe.current_bucket in (
            Bucket.DELIVERY.value,
            Bucket.RECOVERY.value,
        ):
            candidates.insert(0, weaning_doe)
        if any(
            bucket_transition_error(
                animal,
                Bucket.RESTING.value
                if animal.id == weaning_doe.id
                else (_weaning_target(animal) or animal.current_bucket),
                context="weaning",
                reference_date=resolved_movement_date,
            )
            for animal in candidates
        ):
            raise ValueError("Weaning is blocked by an animal lifecycle or movement-hold state")
    task.status = TaskStatus.DONE.value
    task.completed_by_id = user.id if user else None
    task.completed_at = utcnow()
    _clear_task_rejection(task)

    if task.category == TaskCategory.BUCKET_MOVE.value and task.purchase_batch_id is not None:
        # animals-01-fu / animals-fu-01: the duty keeps the pens its release
        # used, from the same plan the read-time title names (every animal
        # it moved, a doe bought in kid or a dam that kidded here named on
        # her own), so a DONE release names what was done once its animals
        # have left quarantine. Keyed or not: a release generated before
        # title keys moves the same way, so its title must say so too.
        display = release_display_of(release_targets)
        if display is not None and task.is_quarantine_release_duty:
            task.title_args = quarantine_release_args(task.title_args, display)
            task.title = quarantine_release_title(
                task.title,
                display["destinations"],
                batch_id=task.purchase_batch_id,
                exceptions=display["exceptions"],
            )
        for planned in release_targets:
            move_animal(
                db,
                planned.animal,
                planned.bucket,
                planned.reason,
                created_by_id=user.id if user else None,
                context="quarantine_release",
                reference_date=resolved_movement_date,
            )
            if planned.pregnancy is not None:
                # Her pen moves waited for the release; the ones still ahead
                # of her gestation day are scheduled now.
                await schedule_remaining_pregnancy_moves(
                    db, planned.pregnancy, planned.animal, resolved_movement_date
                )
        # The bought animals rejoin the herd's rounds; kids born here were
        # never outside them (a batchless animal is a round member).
        release_animals = [
            animal
            for animal in release_animals or []
            if animal.purchase_batch_id == task.purchase_batch_id
        ]
        if release_animals:
            # hfu-02: the released animals rejoin the herd's rounds — every
            # open whole-herd round lists them, and a CCPP/HS round the herd
            # had while they were in quarantine gets a catch-up round. The
            # round rules read the animals' buckets, so persist the moves
            # first. Rounds the evidence now completes close unattributed.
            await db.flush()
            for finished in await add_released_animals_to_open_rounds(
                db,
                task.farm_id,
                task.purchase_batch_id,
                [animal.id for animal in release_animals],
                resolved_movement_date,
                user,
            ):
                await complete_task(db, finished, None)

    elif (
        task.category == TaskCategory.BUCKET_MOVE.value
        and task.animal_id is not None
        and task.auto_generated
        and task.breeding_record_id is not None
    ):
        linked_animal = postpartum_doe or movement_animal
        if postpartum_doe is not None:
            move_animal(
                db,
                postpartum_doe,
                Bucket.RESTING.value,
                "Postpartum recovery complete; no surviving kids",
                created_by_id=user.id if user else None,
                context="postpartum",
                reference_date=resolved_movement_date,
            )
            # Her rest begins now; the next service prompt follows it.
            if movement_date is not None:  # always resolved for BUCKET_MOVE above
                await _schedule_rebreed(
                    db,
                    task.farm_id,
                    postpartum_doe,
                    movement_date + timedelta(days=REBREED_AFTER_RESTING_DAYS),
                )
        elif day100_doe is not None:
            # Gestation-day-100 step-up. Any bucket other than PREGNANCY_EARLY
            # (already LATE, DELIVERY, RECOVERY) completes without moving —
            # validated in the pre-flight block above.
            if day100_doe.current_bucket == Bucket.PREGNANCY_EARLY.value:
                move_animal(
                    db,
                    day100_doe,
                    Bucket.PREGNANCY_LATE.value,
                    "Gestation day 100 (ration step-up)",
                    created_by_id=user.id if user else None,
                    context="manual",
                    reference_date=resolved_movement_date,
                )
        # EARLY is accepted too: the EARLY→LATE transition is only a dashboard
        # suggestion, so a doe whose owner skipped it would otherwise see this
        # duty go green while she silently stays in PREGNANCY_EARLY.
        elif (
            linked_animal
            and linked_animal.farm_id == task.farm_id  # farm guard
            and linked_animal.current_bucket
            in (
                Bucket.PREGNANCY_LATE.value,
                Bucket.PREGNANCY_EARLY.value,
            )
        ):
            move_animal(
                db,
                linked_animal,
                Bucket.DELIVERY.value,
                "~2 weeks before due date",
                created_by_id=user.id if user else None,
                context="delivery",
                reference_date=resolved_movement_date,
            )

    elif task.category == TaskCategory.WEANING.value and task.animal_id is not None:
        doe = weaning_doe
        if doe and doe.farm_id == task.farm_id:  # farm guard
            for kid in weaning_kids or []:
                target = Bucket.MALE_KIDS.value if kid.sex == "M" else Bucket.FEMALE_KIDS.value
                move_animal(
                    db,
                    kid,
                    target,
                    f"Weaned (day {GOAT_PROFILE.weaning_days})",
                    created_by_id=user.id if user else None,
                    context="weaning",
                    reference_date=resolved_movement_date,
                )
            if weaning_doe_can_rest and doe.current_bucket in (
                Bucket.DELIVERY.value,
                Bucket.RECOVERY.value,
            ):
                move_animal(
                    db,
                    doe,
                    Bucket.RESTING.value,
                    "Kids weaned",
                    created_by_id=user.id if user else None,
                    context="weaning",
                    reference_date=resolved_movement_date,
                )
                # The dam's rest starts with the weaning; prompt the next
                # service once the flush window has run.
                if movement_date is not None:  # always resolved for WEANING above
                    await _schedule_rebreed(
                        db,
                        task.farm_id,
                        doe,
                        movement_date + timedelta(days=REBREED_AFTER_RESTING_DAYS),
                    )

    if task.recur_days:
        # Every recurring category, CLEANING included: the work was done
        # today, so tomorrow's occurrence must exist whether or not a
        # supervisor has checked it yet (duties-01: spawning only at
        # verification, dated from the verification day, turned a daily scrub
        # verified next morning into an every-other-day one). A reject that
        # reopens this occurrence cannot fork the series: a later occurrence
        # now exists, so its re-completion or skip adds nothing.
        await spawn_next_occurrence(db, task, anchor_date=reference_date)

    await db.flush()
    return task


async def resolve_personal_task_role_fallback(db: AsyncSession, task: Task) -> int | None:
    """Lazily repair one pre-D9 personal task from its retained membership."""
    if task.assigned_user_id is None or task.assigned_role_id is not None:
        return task.assigned_role_id
    role_id = (
        await db.execute(
            select(FarmMembership.role_id)
            .where(
                FarmMembership.farm_id == task.farm_id,
                FarmMembership.user_id == task.assigned_user_id,
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if role_id is None:
        raise ValueError("Personal duty has no retained membership role")
    role = (
        await db.execute(
            select(Role).where(
                Role.id == role_id,
                Role.farm_id == task.farm_id,
            )
        )
    ).scalar_one_or_none()
    if role is None:  # pragma: no cover - protected by the membership's composite FK
        raise ValueError("Personal duty's retained membership role no longer exists")
    # Keep the already-loaded relationship coherent with the repaired FK. The
    # task routers serialize their response from this same ORM instance; setting
    # only assigned_role_id returned a contradictory payload (non-null id with
    # assigned_role_name=null) until the client performed a second GET.
    task.assigned_role_id = role.id
    task.assigned_role = role
    return role.id


async def find_live_recurring_successor(db: AsyncSession, task: Task) -> Task | None:
    """Return the earliest PENDING occurrence of this task's series due after it.

    Only a LATER row can be this occurrence's successor. An earlier PENDING
    row is an older occurrence still open (sent back for rework, or legacy
    history), never the next one: counting it made a rejected occurrence
    stand in for the successor of a newer one and stall the series.
    """
    if task.recurring_series_id is None:
        return None
    return (
        await db.execute(
            select(Task)
            .where(
                Task.farm_id == task.farm_id,
                Task.recurring_series_id == task.recurring_series_id,
                Task.id != task.id,
                Task.due_date > task.due_date,
                Task.status == TaskStatus.PENDING.value,
            )
            .order_by(Task.due_date, Task.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def _series_continues_after(db: AsyncSession, task: Task) -> bool:
    """Does the series already hold an occurrence due after this one (any status)?

    "After" is by due date. A future due-date edit (duties-04 phase B) must
    not move an occurrence before a later closed occurrence of its series, or
    this rule must change: otherwise completing the moved occurrence adds no
    next one and the series stops with no notice. docs/deployment.md's
    stalled-series count lists such series (duties-fu-03)."""
    if task.recurring_series_id is None:
        return False
    later = await db.execute(
        select(Task.id)
        .where(
            Task.farm_id == task.farm_id,
            Task.recurring_series_id == task.recurring_series_id,
            Task.id != task.id,
            Task.due_date > task.due_date,
        )
        .limit(1)
    )
    return later.first() is not None


async def recurring_successor_needed(db: AsyncSession, task: Task) -> bool:
    """Would acting on this occurrence insert its series' next row?

    True when the duty recurs with a valid interval and is the latest
    occurrence of its series (no row of the series is due after it). The
    verify route asks before spending a manual-duty capacity slot: since
    duties-01 a reviewed occurrence already has its successor, so only a
    legacy occurrence completed before the fix still inserts one there.
    """
    if task.recur_days is None or not 1 <= task.recur_days <= MAX_RECUR_DAYS:
        return False
    return not await _series_continues_after(db, task)


async def spawn_next_occurrence(
    db: AsyncSession, task: Task, *, anchor_date: date | None = None
) -> Task:
    """Continue a recurring duty's series from this occurrence.

    Only the latest occurrence of a series continues it (duties-01). When the
    series already holds a row due after this one, nothing is inserted: the
    earliest later PENDING row is returned (or the task itself when every
    later row is closed). This is the anti-fork rule: an older occurrence a
    supervisor sent back, then redone or skipped, adds no second date.

    Otherwise insert the next occurrence: same assignment and category, fresh
    PENDING state, due recur_days after max(the current due_date,
    ``anchor_date``), where ``anchor_date`` is the work day the occurrence
    was completed or skipped on (the farm's business date when omitted).
    Callers serialize recurring transitions with ``lock_manual_task_queue``
    before taking Animal/Task row locks. The insert still dedupes on
    (farm_id, recurring_series_id, due_date) via uq_task_recurring_series_due
    as a backstop, so a concurrent writer that raced past the latest-row
    check cannot pile up duplicates. Two same-titled parallel series stay
    independent."""
    if task.recur_days is None or not 1 <= task.recur_days <= MAX_RECUR_DAYS:
        return task  # absurd recurrence (legacy data): don't explode date math
    if task.recurring_series_id is None:
        # Backfill legacy recurring rows lazily as well as in the migration so
        # imports/tests built directly from metadata remain safe.
        task.recurring_series_id = str(uuid4())
    # Sessions disable autoflush. Persist the caller's terminal transition
    # before looking at the rest of the series; otherwise a caller closing
    # multiple retained occurrences in one transaction can see its own
    # just-closed row through the database predicate and mistakenly treat
    # that stale version as the live successor.
    await db.flush()
    live_successor = await find_live_recurring_successor(db, task)
    if live_successor is not None:
        return live_successor
    if await _series_continues_after(db, task):
        # A newer occurrence exists and is already closed: the series went on
        # from it, not from this older one.
        return task
    # Anchor on max(due, the work day): otherwise a worker who catches up 10
    # daily-cleaning tasks after leave spawns 10 already-overdue rows in a
    # cascade, one per completion. The work day, not the day anyone reviews
    # the work, so a supervisor's delay never stretches the cadence.
    if anchor_date is None:
        farm = await db.get(Farm, task.farm_id)
        anchor_date = today(farm.timezone) if farm is not None else today()
    recurrence_anchor = max(task.due_date, anchor_date)
    if recurrence_anchor > date.max - timedelta(days=task.recur_days):
        raise ValueError("Recurring duty cannot schedule a representable next date")
    due = recurrence_anchor + timedelta(days=task.recur_days)
    assigned_role_id = task.assigned_role_id
    if task.assigned_user_id is not None and assigned_role_id is None:
        # Compatibility for a pre-D9 personal recurrence encountered before a
        # background repair pass. The retained membership is the authoritative
        # role fallback even while inactive. SHARE keeps a concurrent role
        # reassignment from changing that answer between lookup and insert.
        assigned_role_id = await resolve_personal_task_role_fallback(db, task)
        if assigned_role_id is None:  # pragma: no cover - guarded above
            raise ValueError("Personal recurring duty has no retained membership role")
    # Two overdue/rejected occurrences in the same series can be completed
    # concurrently and both anchor on the same future date. A SELECT followed
    # by ORM INSERT races at the unique constraint and turns one valid request
    # into an IntegrityError/500. Let PostgreSQL arbitrate atomically, then
    # load either this transaction's insert or the already-existing winner.
    inserted_id = (
        await db.execute(
            pg_insert(Task)
            .values(
                farm_id=task.farm_id,
                title=task.title,
                title_key=task.title_key,
                title_args=task.title_args,
                due_date=due,
                status=TaskStatus.PENDING.value,
                category=task.category,
                animal_id=task.animal_id,
                purchase_batch_id=task.purchase_batch_id,
                breeding_record_id=task.breeding_record_id,
                auto_generated=task.auto_generated,
                assigned_role_id=assigned_role_id,
                assigned_user_id=task.assigned_user_id,
                recur_days=task.recur_days,
                recurring_series_id=task.recurring_series_id,
                created_by_id=task.created_by_id,
            )
            .on_conflict_do_nothing(constraint="uq_task_recurring_series_due")
            .returning(Task.id)
        )
    ).scalar_one_or_none()
    if inserted_id is not None:
        inserted = await db.get(Task, inserted_id)
        if inserted is not None:
            return inserted
    return (
        await db.execute(
            select(Task).where(
                Task.farm_id == task.farm_id,
                Task.due_date == due,
                Task.recurring_series_id == task.recurring_series_id,
            )
        )
    ).scalar_one()


async def skip_task(
    db: AsyncSession,
    task: Task,
    user: User,
    reason: str | None = None,
    *,
    reference_date: date | None = None,
) -> Task:
    """User skips a PENDING duty → SKIPPED, attributed; a recurring duty's
    series continues from the skip day (``reference_date``, the farm's
    business date when omitted)."""
    task.status = TaskStatus.SKIPPED.value
    task.skipped_by_id = user.id
    task.skipped_at = utcnow()
    task.skip_reason = (reason or "").strip() or None
    _clear_task_rejection(task)
    if task.recur_days:
        # A skipped occurrence must not kill the series.
        await spawn_next_occurrence(db, task, anchor_date=reference_date)
    await db.flush()
    return task


async def verify_task(
    db: AsyncSession,
    task: Task,
    user: User,
    *,
    spawn_successor: bool | None = None,
) -> Task:
    """Verifier confirms a DONE duty → VERIFIED (final state).

    Verification checks the work; it does not drive the schedule. Since
    duties-01 a recurring occurrence's successor is created when the
    occurrence is first completed (or skipped), so verifying one adds
    nothing: spawn_next_occurrence finds the later row and stops. Only a
    legacy occurrence completed before that fix (latest in its series, no
    successor) still continues its series here, dated from the day the work
    was done, never the review day: a next-morning review of a daily scrub
    must not push the series a day later each time. Callers that can spawn
    must take the canonical FARM -> ANIMAL -> TASK locks first — the
    successor insert takes FK KEY SHARE on the linked animal.
    ``spawn_successor`` lets the route withhold the spawn (e.g. the linked
    animal is no longer active, so the swept series must not regrow an
    unactionable PENDING row); ``None`` means "spawn whenever the duty
    recurs".
    """
    task.status = TaskStatus.VERIFIED.value
    task.verified_by_id = user.id
    task.verified_at = utcnow()
    _clear_task_rejection(task)
    if spawn_successor is None:
        spawn_successor = task.recur_days is not None
    if task.recur_days and spawn_successor:
        work_day: date | None = None
        if task.completed_at is not None:
            farm = await db.get(Farm, task.farm_id)
            work_day = (
                business_date(task.completed_at, farm.timezone)
                if farm is not None
                else business_date(task.completed_at)
            )
        await spawn_next_occurrence(db, task, anchor_date=work_day)
    await db.flush()
    return task


async def reject_task(db: AsyncSession, task: Task, user: User, note: str) -> Task:
    """Verifier sends a DONE duty back to PENDING with a note for the worker,
    attributed. completed_by/at are kept as a record of the rejected attempt."""
    # PENDING is the exact state ck_tasks_user_assignment_has_role constrains,
    # so a pre-D9 personal duty is repaired here rather than trusting the caller
    # to have done it — spawn_next_occurrence guards its PENDING insert the same
    # way. Raises ValueError when no retained membership role remains.
    await resolve_personal_task_role_fallback(db, task)
    task.status = TaskStatus.PENDING.value
    task.verification_note = note or None
    task.rejected_by_id = user.id
    task.rejected_at = utcnow()
    await db.flush()
    return task


async def create_manual_task(
    db: AsyncSession,
    farm: Farm,
    title: str,
    due_date: date,
    category: str,
    animal_id: int | None = None,
    assigned_role_id: int | None = None,
    assigned_user_id: int | None = None,
    recur_days: int | None = None,
    created_by_id: int | None = None,
) -> Task:
    """Owner/manager-created duty (not auto-generated)."""
    task = Task(
        farm_id=farm.id,
        title=title,
        due_date=due_date,
        category=category,
        animal_id=animal_id,
        auto_generated=False,
        assigned_role_id=assigned_role_id,
        assigned_user_id=assigned_user_id,
        recur_days=recur_days,
        recurring_series_id=str(uuid4()) if recur_days else None,
        created_by_id=created_by_id,
    )
    db.add(task)
    await db.flush()
    return task


def team_duty_clause() -> ColumnElement[bool]:
    """A duty somebody on the team was given: a role, a worker, or both.

    What a ``tasks.view_all`` holder sees farm-wide (duties-03). The rest, an
    unassigned duty, is the owner's own to-do ("Only you will see this
    duty"): since duties-03 only the owner creates one.
    """
    return or_(Task.assigned_role_id.is_not(None), Task.assigned_user_id.is_not(None))


async def task_scope(
    db: AsyncSession,
    farm: Farm,
    user: User,
    *,
    perms: AbstractSet[str] | None = None,
) -> Select[tuple[Task]]:
    """Base select of tasks visible to this user on this farm.

    TWIN IMPLEMENTATION — this SQL predicate and the row-at-a-time evaluator
    ``app/api/_shared.py::visible_to`` encode ONE contract: role duties,
    personal duties, the fallback-visibility-while-assignee-unavailable
    window (the ``assignee_is_available`` EXISTS below is mirrored there as
    the assignee membership + user-tombstone lookups), and the supervisory
    team view. The engines cannot be merged without a behavioral rewrite
    (one builds sets in SQL, one evaluates a single row under optional FOR
    UPDATE pins), so ``tests/test_task_visibility_parity.py`` enumerates
    every DB-reachable task/assignee/membership/permission combination and
    fails on any disagreement. Change the contract here → change the twin
    and the parity matrix too.

    Owner sees everything. A worker sees role-only duties for their role and
    duties assigned to them personally. A named assignment falls back to its
    recorded role only after that assignee is inactive or tombstoned;
    unassigned duties stay owner-visible only.

    ``perms`` is the caller's effective permission set. With
    ``tasks.view_all`` (the Farm Manager's "See the whole team's duties",
    duties-03) and an active membership, the caller sees every duty assigned
    to a role or a worker (team_duty_clause), still not the owner's
    unassigned to-dos. Omitted (None) means the caller's OWN duties whatever
    they hold: the tablet board (GET /api/tasks?view=worker) and the morning
    SMS digest read it that way on purpose. tasks.verify and tasks.create
    never widen the scope.

    Returns the Select (query builder), not rows: callers add ordering /
    pagination and execute it themselves
    (``(await db.execute(await task_scope(...))).scalars()``).
    """
    stmt = select(Task).where(Task.farm_id == farm.id)
    if farm.owner_id == user.id:
        return stmt
    result = await db.execute(
        select(FarmMembership).where(
            FarmMembership.farm_id == farm.id,
            FarmMembership.user_id == user.id,
            FarmMembership.is_active.is_(True),
        )
    )
    membership = result.scalars().first()
    if membership is not None and perms is not None and TASKS_VIEW_ALL in perms:
        return stmt.where(team_duty_clause())
    conditions = [Task.assigned_user_id == user.id]
    if membership and membership.role_id:
        assignee_is_available = (
            select(FarmMembership.id)
            .join(User, User.id == FarmMembership.user_id)
            .where(
                FarmMembership.farm_id == Task.farm_id,
                FarmMembership.user_id == Task.assigned_user_id,
                FarmMembership.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .exists()
        )
        retained_assignee_has_viewer_role = (
            select(FarmMembership.id)
            .where(
                FarmMembership.farm_id == Task.farm_id,
                FarmMembership.user_id == Task.assigned_user_id,
                FarmMembership.role_id == membership.role_id,
            )
            .exists()
        )
        conditions.append(
            or_(
                # A genuine role duty has no named worker.
                and_(
                    Task.assigned_user_id.is_(None),
                    Task.assigned_role_id == membership.role_id,
                ),
                # Personal-duty fallback is an availability mechanism, not a
                # second simultaneous assignment. The durable assigned role
                # applies only while the named worker cannot serve it.
                and_(
                    Task.status == TaskStatus.PENDING.value,
                    Task.assigned_user_id.is_not(None),
                    ~assignee_is_available,
                    or_(
                        Task.assigned_role_id == membership.role_id,
                        and_(
                            Task.assigned_role_id.is_(None),
                            retained_assignee_has_viewer_role,
                        ),
                    ),
                ),
            )
        )
    return stmt.where(or_(*conditions))
