"""Animals: lifecycle transitions, pending-task skips, tag generation."""

import re
import secrets
from datetime import date, timedelta
from typing import NamedTuple

from sqlalchemy import Select, and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    BREEDING_READY_BUCKETS,
    Animal,
    AnimalStatus,
    Bucket,
    BucketMove,
    PurchaseBatch,
    Task,
    TaskCategory,
    TaskStatus,
)
from ..models.lifecycle import (
    LEGAL_BUCKET_TRANSITIONS,
    TransitionContext,
    TransitionFacts,
)
from ..models.species import GOAT_PROFILE
from ..schemas.common import (
    ILLEGAL_MOVE_REASON,
    MOVEMENT_RESTRICTED_REASON,
    ErrorParams,
)
from ..utils import utcnow


def canonicalize_breed(value: str) -> str:
    """Trim and case-normalize a breed name ("" when nothing remains).

    Breed is free text for the odd crossbred purchase, but "Osmanabadi",
    " osmanabadi" and "OSMANABADI" must not fragment the pure-line views —
    and the ck_animals_breed_nonempty CHECK rejects the blank result of
    normalizing whitespace-only input at the database layer too.
    """
    return " ".join(value.split()).title()


def _bucket_sex_error(sex: str | None, to_bucket: str) -> str | None:
    """The pen's sex guard: why an animal of ``sex`` may not enter ``to_bucket``."""
    if to_bucket == Bucket.MALE_KIDS.value and sex != "M":
        return "Only male animals may enter MALE_KIDS"
    if to_bucket == Bucket.FOUNDATION.value and sex != "F":
        # animals-01 / UI decision 7: FOUNDATION is the doelings' pen
        # (purchased doelings of 6-7 months, own female kids). A fertile male
        # there risks matings below the service gate and eats the doeling
        # ration, so no male newly enters it in any context, an override
        # included. A male an older release put there is not moved (he may be
        # a planned sire): he stays until the owner moves him on to MALE_KIDS
        # or BREEDING, so ck_animals_bucket_sex can only take FOUNDATION after
        # that clean-up (docs/deployment.md).
        return "Only female animals may enter FOUNDATION"
    if to_bucket == Bucket.FEMALE_KIDS.value and sex != "F":
        return "Only female animals may enter FEMALE_KIDS"
    if to_bucket == Bucket.RESTING.value and sex != "F":
        return "Only female animals may enter RESTING"
    if (
        to_bucket
        in {
            Bucket.PREGNANCY_EARLY.value,
            Bucket.PREGNANCY_LATE.value,
            Bucket.DELIVERY.value,
        }
        and sex != "F"
    ):
        return f"Only female animals may enter {to_bucket}"
    return None


_BUCKET_ORDER = {bucket.value: index for index, bucket in enumerate(Bucket)}


def manual_move_targets(animal: Animal) -> list[str]:
    """The pens a manual move can take ``animal`` to from its current pen.

    frontend-02: the ILLEGAL_MOVE refusal lists them. Read straight from
    LEGAL_BUCKET_TRANSITIONS (animals-01's edges included) and filtered by
    the pens' sex guards, in the Bucket enum's order. Factual gates the move
    checks afterwards (the breeding age and weight, the rest-and-flush
    window, a live pregnancy) are not applied: they refuse with their own
    sentence.
    """
    return sorted(
        (
            target
            for (source, target), contexts in LEGAL_BUCKET_TRANSITIONS.items()
            if source == animal.current_bucket
            and "manual" in contexts
            and _bucket_sex_error(animal.sex, target) is None
        ),
        key=lambda target: _BUCKET_ORDER.get(target, len(_BUCKET_ORDER)),
    )


class TransitionRefusal(NamedTuple):
    """Why a lifecycle move is blocked: the English sentence, and for the
    refusals a client can explain (frontend-02) the reason code and params."""

    detail: str
    reason: str | None = None
    params: ErrorParams | None = None


def bucket_transition_error(
    animal: Animal,
    to_bucket: str,
    *,
    context: TransitionContext = "manual",
    # Required: the old `or today()` fallback evaluated the deployment-default timezone, not the
    # farm's business calendar. Every caller already passes the farm-resolved date.
    reference_date: date,
    facts: TransitionFacts | None = None,
    resting_since: date | None = None,
    allow_restricted_reclassification: bool = False,
) -> str | None:
    """Return the model-level reason a lifecycle move must be blocked
    (bucket_transition_refusal's English sentence)."""
    refusal = bucket_transition_refusal(
        animal,
        to_bucket,
        context=context,
        reference_date=reference_date,
        facts=facts,
        resting_since=resting_since,
        allow_restricted_reclassification=allow_restricted_reclassification,
    )
    return refusal.detail if refusal is not None else None


def bucket_transition_refusal(
    animal: Animal,
    to_bucket: str,
    *,
    context: TransitionContext = "manual",
    reference_date: date,
    facts: TransitionFacts | None = None,
    resting_since: date | None = None,
    allow_restricted_reclassification: bool = False,
) -> TransitionRefusal | None:
    """Return the model-level reason a lifecycle move must be blocked.

    The checks are deliberately factual rather than clinical: manual moves
    cannot override a hold/restriction or impossible sex mapping. Authoritative
    reproductive workflows must opt in explicitly when they reclassify an
    animal without clearing the physical movement hold.

    ``resting_since`` is the effective_date of the doe's latest RESTING
    BucketMove, mirroring how ``facts`` threads SQL-derived state into this
    pure sync guard (the bucket_moves relationship is not loaded on the
    request-path animal rows). ``None`` leaves the flush window unproven and
    therefore unenforced — callers that can reach RESTING → BREEDING must
    supply it.
    """
    if animal.status != AnimalStatus.ACTIVE.value:
        return TransitionRefusal(
            f"{animal.tag_number} is {animal.status.lower()} — cannot move buckets"
        )
    if (
        animal.movement_restricted or animal.suspected_scheduled_disease
    ) and not allow_restricted_reclassification:
        return TransitionRefusal(
            f"{animal.tag_number} has a recorded movement restriction or disease hold",
            MOVEMENT_RESTRICTED_REASON,
        )
    if animal.current_bucket == to_bucket:
        return None
    if sex_error := _bucket_sex_error(animal.sex, to_bucket):
        return TransitionRefusal(sex_error)
    if context == "history_override":
        return None
    allowed_contexts = LEGAL_BUCKET_TRANSITIONS.get((animal.current_bucket, to_bucket))
    if allowed_contexts is None or context not in allowed_contexts:
        return TransitionRefusal(
            (
                f"Illegal lifecycle transition {animal.current_bucket} → {to_bucket}; "
                "use the required breeding, health, kidding or quarantine workflow"
            ),
            ILLEGAL_MOVE_REASON,
            {
                "from": animal.current_bucket,
                "to": to_bucket,
                "allowed": manual_move_targets(animal),
            },
        )
    when = reference_date
    if to_bucket == Bucket.BREEDING.value:
        profile = GOAT_PROFILE
        if animal.sex == "F":
            if (
                animal.current_bucket == Bucket.RESTING.value
                and resting_since is not None
                and (when - resting_since).days < profile.min_rest_flush_days
            ):
                # RESTING is the dry-off + flush window: the ration switches to
                # the flush mix only at min_rest_flush_days, so a same-day
                # re-service breeds a doe whose body condition has not been
                # prepared. The VWP already holds the first 14 days post-kidding;
                # this closes the flush gap after it. Only "manual" and
                # "breeding" contexts reach here (history_override returned
                # above), and RESTING → BREEDING is the sole legal RESTING exit.
                earliest = resting_since + timedelta(days=profile.min_rest_flush_days)
                return TransitionRefusal(
                    f"{animal.tag_number} has been in RESTING for "
                    f"{max((when - resting_since).days, 0)} of the "
                    f"{profile.min_rest_flush_days}-day rest-and-flush window "
                    f"before re-entering BREEDING — earliest re-entry is "
                    f"{earliest.isoformat()}"
                )
            if facts is None:
                eligible = animal.is_breeding_eligible_on(when)
            else:
                latest_weight_kg, is_currently_pregnant = facts
                age = animal.age_months_on(when)
                eligible = bool(
                    animal.status == AnimalStatus.ACTIVE.value
                    and not animal.movement_restricted
                    and not animal.suspected_scheduled_disease
                    and animal.current_bucket in {*BREEDING_READY_BUCKETS, "BREEDING"}
                    and age is not None
                    and age >= profile.min_breeding_age_months
                    and latest_weight_kg is not None
                    and latest_weight_kg >= profile.min_breeding_weight_kg
                    and not is_currently_pregnant
                )
            if not eligible:
                return TransitionRefusal(f"{animal.tag_number} is not eligible to enter BREEDING")
        # A mature buck must be able to graduate from MALE_KIDS into the
        # candidate bucket; actual breeding selection separately requires
        # current_bucket FOUNDATION/BREEDING via is_buck_eligible_on().
        if animal.sex == "M":
            if facts is None:
                ready = animal.is_buck_ready_on(when)
            else:
                latest_weight_kg, _is_currently_pregnant = facts
                age = animal.age_months_on(when)
                ready = bool(
                    animal.status == AnimalStatus.ACTIVE.value
                    and not animal.movement_restricted
                    and not animal.suspected_scheduled_disease
                    and age is not None
                    and age >= profile.min_sire_breeding_age_months
                    and latest_weight_kg is not None
                    and latest_weight_kg >= profile.min_sire_breeding_weight_kg
                )
            if not ready:
                return TransitionRefusal(f"{animal.tag_number} is not eligible to enter BREEDING")
    return None


def require_bucket_transition(
    animal: Animal,
    to_bucket: str,
    *,
    context: TransitionContext = "manual",
    reference_date: date,
    facts: TransitionFacts | None = None,
    resting_since: date | None = None,
    allow_restricted_reclassification: bool = False,
) -> None:
    if error := bucket_transition_error(
        animal,
        to_bucket,
        context=context,
        reference_date=reference_date,
        facts=facts,
        resting_since=resting_since,
        allow_restricted_reclassification=allow_restricted_reclassification,
    ):
        raise ValueError(error)


def move_animal(
    db: AsyncSession,
    animal: Animal,
    to_bucket: str,
    reason: str = "",
    created_by_id: int | None = None,
    *,
    context: TransitionContext = "manual",
    reference_date: date,
    facts: TransitionFacts | None = None,
    resting_since: date | None = None,
    allow_restricted_reclassification: bool = False,
) -> None:
    """Record a BucketMove and update the animal's current bucket.
    Non-ACTIVE (sold/dead/culled) animals never move — they are out of the
    herd lifecycle, so task side effects and forged posts must not relocate
    them. (Synchronous: only session-state mutation, no I/O.)"""
    if animal.status != AnimalStatus.ACTIVE.value:
        return
    if (
        animal.movement_restricted or animal.suspected_scheduled_disease
    ) and not allow_restricted_reclassification:
        return
    if animal.current_bucket == to_bucket:
        return
    require_bucket_transition(
        animal,
        to_bucket,
        context=context,
        reference_date=reference_date,
        facts=facts,
        resting_since=resting_since,
        allow_restricted_reclassification=allow_restricted_reclassification,
    )
    db.add(
        BucketMove(
            animal_id=animal.id,
            from_bucket=animal.current_bucket,
            to_bucket=to_bucket,
            effective_date=reference_date,
            reason=reason or None,
            created_by_id=created_by_id,
        )
    )
    animal.current_bucket = to_bucket


async def _skip_locked_pending_tasks(
    db: AsyncSession, candidates: Select[tuple[int]], reason: str
) -> int:
    """Skip the finite, already-locked pending-task set ``candidates`` selects.

    Materialize the locked ID set before UPDATE. Embedding a FOR-UPDATE/LIMIT
    select directly inside the UPDATE predicate lets PostgreSQL rescan it as
    rows change and can update beyond the apparent limit — precisely the
    unbounded request work these helpers prevent.
    """
    candidate_ids = list((await db.execute(candidates)).scalars())
    if not candidate_ids:
        return 0
    skipped = await db.execute(
        update(Task)
        .where(Task.id.in_(candidate_ids), Task.status == TaskStatus.PENDING.value)
        .values(
            status=TaskStatus.SKIPPED.value,
            skipped_by_id=None,
            skipped_at=utcnow(),
            skip_reason=reason[:255],
            verification_note=None,
            rejected_by_id=None,
            rejected_at=None,
        )
        .returning(Task.id)
    )
    return len(skipped.scalars().all())


async def skip_pending_tasks_for_animal(
    db: AsyncSession,
    farm_id: int,
    animal_id: int,
    reason: str = "Animal removed from active lifecycle",
    *,
    batch_size: int = 500,
) -> int:
    """Cancel an animal's pending tasks (death/sale/cull): a dead or sold
    animal must not keep generating work (vaccines, moves, kidding due)."""
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    return await _skip_locked_pending_tasks(
        db,
        select(Task.id)
        .where(
            Task.farm_id == farm_id,
            Task.animal_id == animal_id,
            Task.status == TaskStatus.PENDING.value,
        )
        # Match the online partial cleanup index
        # (animal_id, id) WHERE status='PENDING'. A global id order
        # can force PostgreSQL to scan/sort the entire pending cohort
        # before returning this bounded worker batch.
        .order_by(Task.animal_id, Task.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True),
        reason,
    )


# Skip reason of a protocol duty the empty-batch sweep closes while kids born
# in quarantine to the batch's departed animals still sit out the 45 days
# (breeding-01). The release (services/tasks._guard_quarantine_release)
# accepts such a prerequisite: nobody is left to dose.
ORPHANED_QUARANTINE_KIDS_SKIP_REASON = (
    "No bought animal of this batch is left in the herd; only kids born in quarantine remain"
)


def born_in_quarantine_clause(animal: type[Animal] = Animal) -> ColumnElement[bool]:
    """``animal`` was born in QUARANTINE and has never left it (breeding-01).

    Only a kidding sets ``dam_id``, and it records the newborn's birth move
    (``from_bucket`` NULL) into the bucket it is born in. A kid born to a doe
    in her purchase quarantine therefore has no other move into QUARANTINE.
    Any later move in (an owner's history override that isolates a farm-born
    grower in the quarantine pen, or a kid taken out and brought back) makes
    it an ordinary quarantined animal: fed the quarantine ration and moved
    like one, never a newborn waiting on its dam's batch release.
    """
    moved_in_later = (
        select(BucketMove.id)
        .where(
            BucketMove.animal_id == animal.id,
            BucketMove.to_bucket == Bucket.QUARANTINE.value,
            BucketMove.from_bucket.is_not(None),
        )
        .exists()
    )
    return and_(
        animal.current_bucket == Bucket.QUARANTINE.value,
        animal.dam_id.is_not(None),
        ~moved_in_later,
    )


def quarantine_kids_of_batch_clause(purchase_batch_id: int) -> ColumnElement[bool]:
    """ACTIVE kids born in quarantine to a batch's animals (breeding-01).

    They belong to no batch (a newborn is no purchase, and batch-scoped
    protocol doses must never reach it), but they sit out the 45 days with
    their dam and leave quarantine only through her batch's release. A
    farm-born animal put into quarantine later is none of them
    (born_in_quarantine_clause), even when its dam was bought.
    """
    batch_animal = select(Animal.id).where(Animal.purchase_batch_id == purchase_batch_id)
    return and_(
        Animal.status == AnimalStatus.ACTIVE.value,
        Animal.purchase_batch_id.is_(None),
        Animal.dam_id.in_(batch_animal),
        born_in_quarantine_clause(),
    )


def pending_batch_release_clause(
    farm_id: int | InstrumentedAttribute[int],
    purchase_batch_id: int | InstrumentedAttribute[int | None],
) -> ColumnElement[bool]:
    """The purchase batch's day-45 release duty is still PENDING (breeding-01).

    The release is the batch's one generated BUCKET_MOVE duty
    (models.quarantine_schedule); services.tasks.complete_task treats every
    batch-linked BUCKET_MOVE as it. Pass ``Animal.farm_id`` and
    ``Animal.purchase_batch_id`` to correlate it with an outer animal query.
    """
    return (
        select(Task.id)
        .where(
            Task.farm_id == farm_id,
            Task.purchase_batch_id == purchase_batch_id,
            Task.category == TaskCategory.BUCKET_MOVE.value,
            Task.status == TaskStatus.PENDING.value,
        )
        .exists()
    )


async def pending_batch_release_date(
    db: AsyncSession, farm_id: int, purchase_batch_id: int
) -> date | None:
    """The due date of the purchase batch's pending day-45 release duty, or
    None when no release is pending (frontend-02: the IN_QUARANTINE refusal
    names it). A plain read: it takes no task lock."""
    due: date | None = (
        await db.execute(
            select(func.min(Task.due_date)).where(
                Task.farm_id == farm_id,
                Task.purchase_batch_id == purchase_batch_id,
                Task.category == TaskCategory.BUCKET_MOVE.value,
                Task.status == TaskStatus.PENDING.value,
            )
        )
    ).scalar_one_or_none()
    return due


class AwaitsQuarantineReleaseError(ValueError):
    """A refusal whose cause is a dam waiting for her purchase batch's pending
    quarantine release (breeding-fu-02): the release must come first. The API
    answers it as a lifecycle conflict with the reason
    AWAITS_QUARANTINE_RELEASE, so a client names the release in the worker's
    language; any other caller treats it as the ValueError it is."""


async def awaits_batch_release(db: AsyncSession, animal: Animal) -> bool:
    """Is ``animal`` sitting out its purchase batch's quarantine (breeding-01)?

    True for an animal in QUARANTINE whose purchase batch's day-45 release is
    still pending: that release, and nothing else, moves it and any kids born
    to it there on (services.tasks._quarantine_release_targets). A home-bred
    doe, or a bought one released long ago, that the owner put into the
    quarantine pen by a history override (say to isolate a suspected
    mastitis) is not: no release will ever come for her, so her kidding,
    weaning and postpartum duties keep their ordinary rules.

    The caller holds the animal's row lock. The release takes that lock
    before it can close, so the PENDING read cannot go stale under it.
    """
    if animal.current_bucket != Bucket.QUARANTINE.value or animal.purchase_batch_id is None:
        return False
    return bool(
        (
            await db.execute(
                select(pending_batch_release_clause(animal.farm_id, animal.purchase_batch_id))
            )
        ).scalar_one()
    )


async def skip_pending_tasks_for_empty_batch(
    db: AsyncSession,
    farm_id: int,
    purchase_batch_id: int,
    reason: str = "Purchase batch has no animals left in the herd",
    *,
    batch_size: int = 500,
) -> int:
    """Cancel a purchase batch's protocol duties once its herd is gone.

    The 45-day quarantine series is linked to the batch, not to an animal
    (``Task.animal_id`` is NULL), so neither ``skip_pending_tasks_for_animal``
    nor the background sweeper — both keyed on ``animal_id`` — can ever reach
    it. When every animal of a batch was sold or died the duties stayed PENDING
    forever: permanently overdue on the dashboard, uncompletable (the linked
    health form rejects a batch with no active quarantine animals) and
    unskippable (a generated batch duty refuses a manual skip).

    Locking the batch row serializes the "was that the last animal?" decision,
    so two simultaneous retirements cannot each observe the other's animal as
    still active and leave the duties behind. Lock order is animal → batch →
    task. Unlike the bounded animal-task sweeper, this path deliberately waits
    for a contended protocol task: linked completion paths acquire the batch's
    active animals before the task, so a final-animal holder is already ahead
    of them in that order. The tradeoff is a bounded request delay while a
    direct task lock is held, rather than silently stranding the duty forever.
    """
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    batch_id = (
        await db.execute(
            select(PurchaseBatch.id)
            .where(PurchaseBatch.id == purchase_batch_id, PurchaseBatch.farm_id == farm_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if batch_id is None:
        return 0
    still_active = (
        await db.execute(
            select(Animal.id)
            .where(
                Animal.farm_id == farm_id,
                Animal.purchase_batch_id == batch_id,
                Animal.status == AnimalStatus.ACTIVE.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if still_active is not None:
        return 0
    # breeding-01: kids born in quarantine to the batch's animals still sit
    # out the 45 days and leave only through the release. Nobody is left to
    # take the protocol's doses, so those close; the release stays.
    kids_waiting = (
        await db.execute(
            select(Animal.id)
            .where(Animal.farm_id == farm_id, quarantine_kids_of_batch_clause(batch_id))
            .limit(1)
        )
    ).scalar_one_or_none()
    if kids_waiting is not None:
        return await _skip_locked_pending_tasks(
            db,
            select(Task.id)
            .where(
                Task.farm_id == farm_id,
                Task.purchase_batch_id == batch_id,
                Task.status == TaskStatus.PENDING.value,
                Task.category != TaskCategory.BUCKET_MOVE.value,
            )
            .order_by(Task.id)
            .limit(batch_size)
            .with_for_update(),
            ORPHANED_QUARANTINE_KIDS_SKIP_REASON,
        )
    return await _skip_locked_pending_tasks(
        db,
        select(Task.id)
        .where(
            Task.farm_id == farm_id,
            Task.purchase_batch_id == batch_id,
            Task.status == TaskStatus.PENDING.value,
        )
        .order_by(Task.id)
        .limit(batch_size)
        # Unlike animal-linked residue, batch duties have no background
        # sweeper that can revisit a row skipped because another transaction
        # held its lock. Wait for every fixed-size protocol row here: otherwise
        # retiring the batch's final animal can commit while one duty remains
        # permanently PENDING and uncompletable. All API task transitions lock
        # affected animals before their Task row, so the final-animal holder is
        # ahead of them in the canonical animal -> task order; waiting here does
        # not introduce the inverse edge that SKIP LOCKED was meant to avoid.
        .with_for_update(),
        reason,
    )


async def skip_inactive_animal_tasks_batch(db: AsyncSession, *, batch_size: int) -> int:
    """Skip one finite global batch left after high-cardinality retirements.

    The animal status change is authoritative immediately. Request paths hide
    and refuse stale pending duties linked to inactive animals; this worker
    converges their stored status without making the retirement request lock or
    rewrite an attacker-controlled number of Task rows.
    """
    if not 1 <= batch_size <= 10_000:
        raise ValueError("batch_size must be between 1 and 10000")
    return await _skip_locked_pending_tasks(
        db,
        select(Task.id)
        .join(Animal, Animal.id == Task.animal_id)
        .where(
            Task.status == TaskStatus.PENDING.value,
            Animal.status != AnimalStatus.ACTIVE.value,
        )
        .order_by(Task.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True, of=Task),
        "Animal removed from active lifecycle",
    )


# Placeholder tag scheme until RFID scanning is introduced; manual tags are
# still accepted — this only fills in tags the user leaves blank.
TAG_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # digits+uppercase minus 0/O/1/I

# ui-bug-05: a purchase batch numbers the goats it creates B{batch id}-{NN}
# (B12-01, B12-02 …; services.purchases). Batch ids are predictable, so a
# lower-privilege animal creator could pre-claim B{next batch}-01; manual tag
# entry therefore never takes this shape, in any case. The batch itself also
# skips any number a legacy row already holds.
BATCH_TAG_SHAPE = re.compile(r"B([0-9]+)-([0-9]+)", re.IGNORECASE)
# Pinned wording: the frontend maps it to the worker's language
# (lib/server-error-phrases.ts).
TAG_RESERVED_DETAIL = "Tags like B12-01 are reserved for purchase batches"


def is_reserved_batch_tag(tag: str) -> bool:
    """True when a manually entered tag has a purchase batch's B12-01 shape."""
    return BATCH_TAG_SHAPE.fullmatch(tag.strip()) is not None


async def _tag_exists(db: AsyncSession, farm_id: int, tag: str) -> bool:
    """Existence probe against uq_animal_tag_per_farm: scanning the
    farm's whole tag column per insert was O(herd size) rows per write."""
    result = await db.execute(
        select(Animal.id).where(Animal.farm_id == farm_id, Animal.tag_number == tag)
    )
    return result.scalar_one_or_none() is not None


async def generate_unique_tag(db: AsyncSession, farm_id: int, attempts: int = 10) -> str:
    """Random ``G-XXXXX`` tag, unique within the farm; retries on collision."""
    for _ in range(attempts):
        tag = "G-" + "".join(secrets.choice(TAG_ALPHABET) for _ in range(5))
        if not await _tag_exists(db, farm_id, tag):
            return tag
    raise RuntimeError("could not generate a unique tag")  # practically unreachable
