"""Animals module: list/filters, create, profile, bucket moves, weights, status."""

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal, TypedDict, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, literal, or_, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import (
    HISTORY_OVERRIDE_REASON_PREFIX,
    MEAT_SALE_AGE_MONTHS,
    MEAT_SALE_WEIGHT_KG,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    HealthEvent,
    KiddingRecord,
    KidEntry,
    KidStatus,
    PurchaseBatch,
    PurchasePurpose,
    Transaction,
    TransactionCategory,
    TransactionType,
    WeightRecord,
    live_health_event,
    quarantine_step_due,
)
from ..models.species import GOAT_PROFILE, credible_weight_problem
from ..schemas.animals import (
    AnimalCreateIn,
    AnimalListOut,
    AnimalOffspringOut,
    AnimalOut,
    AnimalProfileOut,
    AnimalSaleCheckOut,
    AnimalStatusStr,
    AnimalUpdateIn,
    BucketMoveOut,
    BucketStr,
    MoveIn,
    Sex,
    StatusChangeIn,
    WeightIn,
    WeightRecordOut,
)
from ..schemas.common import (
    BREEDING_BARRED_REASON,
    COMMON_ERROR_RESPONSES,
    ILLEGAL_MOVE_REASON,
    IN_QUARANTINE_REASON,
    MAX_INT32_ID,
    MAX_PAGE_OFFSET,
    MOVEMENT_RESTRICTED_REASON,
    NOT_PREGNANT_REASON,
    SLAUGHTER_ONLY_REASON,
    WEIGHT_CONFIRM_REQUIRED_REASON,
    WITHDRAWAL_REASON,
    ErrorParams,
    PostgresText,
    ReasonedHTTPException,
    lifecycle_conflict,
)
from ..schemas.health import HealthEventOut
from ..services import (
    TAG_RESERVED_DETAIL,
    IdempotencyKey,
    complete_task,
    create_purchase_batch,
    doe_has_open_breeding,
    execute_idempotent,
    generate_unique_tag,
    is_reserved_batch_tag,
    lapse_policies_for_animal,
    lock_manual_task_queue,
    mark_aborted,
    move_animal,
    place_movement_restriction,
    pregnancy_bucket_for,
    replan_dam_after_last_kid_death,
    require_animal_event_chronology,
    require_farm_not_future,
    require_purchase_before_recorded_facts,
    require_status_after_recorded_facts,
    schedule_quarantine_tasks,
    schedule_remaining_pregnancy_moves,
    skip_litter_checks_without_survivors,
    skip_pending_tasks_for_animal,
)

# Not re-exported from ``..services`` yet; imported from their modules so the
# batch-duty sweep can run beside the per-animal one and the status sweep can
# close a never-scanned service.
from ..services.animals import (
    awaits_batch_release,
    batch_protocol_state,
    bucket_transition_refusal,
    canonicalize_breed,
    close_quarantine_protocol_if_unoccupied,
    lock_batch_protocol,
    pending_batch_release_clause,
    pending_batch_release_date,
    quarantine_kids_of_batch_clause,
    reopen_untouched_protocol,
)
from ..services.breeding import PREGNANCY_PENS, mark_unassessed, pen_after_no_pregnancy
from ..services.exits import (
    BRUCELLOSIS_PENDING,
    INVESTIGATION_OPEN_CODE,
    JOHNES_PENDING,
    SLAUGHTERHOUSE_NOTE,
    breeding_refused_text,
    live_exit_problem,
)
from ..services.health_rounds import departure_may_close_recurring_round, leave_open_rounds
from ..services.medicines import (
    FMD_SALE_ADVISORY,
    fmd_blemish_dose,
    fmd_caution_until,
    sale_withdrawal_until,
)
from ..services.quarantine_settle import (
    concerns_the_quarantine,
    settle_for,
    settle_quarantine,
)
from ..services.quarantine_steps import lock_quarantine
from ..services.test_evidence import is_johnes_suspect
from ..utils import MONEY_QUANTUM, money, today
from ._shared import (
    AnimalComputedFacts,
    animal_computed_facts,
    animal_out,
    sms_safe_text,
    unique_constraint_name,
    with_event_products,
)

router = APIRouter(prefix="/api/animals", tags=["animals"], responses=COMMON_ERROR_RESPONSES)

NOT_FOUND = "Animal not found"
# decision-7-extras: the frontend maps this sentence (server-error-phrases.ts).
RETAIN_AS_SIRE_NEEDS_MALE_DETAIL = "Only a male can be kept for breeding."
PROFILE_HISTORY_DEFAULT_LIMIT = 25
PROFILE_HISTORY_MAX_LIMIT = 100
SALE_CAPABLE_STATUSES = frozenset({AnimalStatus.SOLD.value, AnimalStatus.CULLED.value})


async def _profile_computed_facts(
    db: AsyncSession,
    animal: Animal,
    reference_date: date,
    timezone_name: str,
) -> AnimalComputedFacts:
    """Current profile facts without lifetime relationship hydration."""
    return (await animal_computed_facts(db, [animal], reference_date, timezone_name))[animal.id]


async def _get_animal(
    db: AsyncSession,
    farm_id: int,
    animal_id: int,
    *,
    for_update: bool = False,
) -> Animal:
    # Ids above the int4 PK ceiling cannot exist — 404, never an asyncpg
    # int32 DataError (500).
    animal: Animal | None
    if not 1 <= animal_id <= MAX_INT32_ID:
        animal = None
    elif for_update:
        # SELECT ... FOR UPDATE: concurrent mutations (e.g. two sales) take
        # the row lock in turn — the loser re-reads the committed row and
        # fails the state check instead of double-applying side effects.
        stmt = select(Animal).where(Animal.id == animal_id, Animal.farm_id == farm_id)
        result = await db.execute(stmt.with_for_update())
        animal = result.scalar_one_or_none()
    else:
        stmt = select(Animal).where(Animal.id == animal_id, Animal.farm_id == farm_id)
        result = await db.execute(stmt)
        animal = result.scalar_one_or_none()
    if animal is None or animal.farm_id != farm_id:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return animal


async def _animal_out(
    db: AsyncSession,
    animal: Animal,
    reference_date: date,
    timezone_name: str,
    permissions: set[str],
) -> AnimalOut:
    """Serialize current facts without loading the animal's lifetime history."""
    animal_id = animal.id  # read before expire: expired attrs can't be touched
    db.expire(animal)
    result = await db.execute(select(Animal).where(Animal.id == animal_id))
    refreshed = result.scalar_one()
    computed = await _profile_computed_facts(db, refreshed, reference_date, timezone_name)
    return animal_out(
        refreshed,
        reference_date,
        timezone_name,
        permissions=permissions,
        computed=computed,
    )


async def _lock_pristine_batch_protocol_for_quarantine_reentry(
    db: AsyncSession,
    farm_id: int,
    purchase_batch_id: int,
    *,
    reopen_untouched: bool = False,
) -> None:
    """Allow a batch animal to cross the quarantine fence only before work starts.

    The caller already holds the Animal row.  Locking Batch and then its Tasks
    preserves the status/removal/release order ``Animal -> Batch -> Task`` and
    makes a concurrent protocol completion choose one deterministic outcome:
    either the move commits first and is part of that later protocol fact,
    or the fact commits first and the move is refused.

    The protocol must be exactly the generated schedule with nothing
    recorded on it (services.animals.batch_protocol_state; only
    ``expected + 1`` rows are fetched, so corrupt legacy data cannot turn this
    guard into an unbounded request). Rejected verification work is PENDING
    again but has already recorded a fact, so completion/rejection metadata
    must also remain pristine.

    health-09: with ``reopen_untouched`` (an owner's correction moving the
    animal back into QUARANTINE) a protocol the system closed while it was
    untouched, when the correction took the batch's last animal out of
    quarantine, is accepted too and its closed rows are reopened here, in
    the same transaction. Nothing else is reopened: a row skipped by a user,
    closed for another reason or once work had started keeps the animal out.
    """
    batch, tasks = await lock_batch_protocol(db, farm_id, purchase_batch_id)
    if batch is None:
        raise lifecycle_conflict(
            detail="This animal's purchase-batch quarantine protocol is unavailable.",
        )
    state = batch_protocol_state(batch, tasks)
    if state == "pristine":
        return
    if reopen_untouched and state == "closed_untouched":
        reopen_untouched_protocol(tasks)
        return
    raise lifecycle_conflict(
        detail=(
            "This animal cannot leave quarantine by override because its "
            "purchase-batch protocol has started, ended, or is incomplete."
        ),
    )


@router.get("")
async def list_animals(
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("animals.view"))],
    bucket: BucketStr | None = None,
    sex: Sex | None = None,
    status: AnimalStatusStr | None = None,
    include_all_statuses: bool = False,
    q: Annotated[PostgresText | None, Query(max_length=60)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> AnimalListOut:
    """Paginated herd register, bucket/tag ordered.

    ``q`` matches tag-number and name substrings. Numeric queries do not resolve
    an animal id here. Purchase search also matches numeric batch ids, while
    health search supports exact ``#``-prefixed animal ids."""
    stmt = select(Animal).where(Animal.farm_id == farm.id)
    if bucket is not None:
        stmt = stmt.where(Animal.current_bucket == bucket)
    if sex is not None:
        stmt = stmt.where(Animal.sex == sex)
    if status is not None:
        stmt = stmt.where(Animal.status == status)
    elif not include_all_statuses:
        # Backward-compatible API default. Clients that label a filter "All
        # statuses" must opt in explicitly instead of relying on omission.
        stmt = stmt.where(Animal.status == AnimalStatus.ACTIVE.value)
    if q and q.strip():
        # Escape LIKE wildcards: a literal "%"/"_" in the query
        # must match itself, not act as a pattern metacharacter.
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                Animal.tag_number.ilike(pattern, escape="\\"),
                Animal.name.ilike(pattern, escape="\\"),
            )
        )
    # Every request is finite, including callers that omit pagination. `total`
    # remains the full filtered count so clients can always page honestly.
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    result = await db.execute(
        stmt.order_by(Animal.current_bucket, Animal.tag_number).offset(offset).limit(limit)
    )
    reference_date = today(farm.timezone)
    page_animals = list(result.scalars())
    computed = await animal_computed_facts(db, page_animals, reference_date, farm.timezone)
    animals = [
        animal_out(
            animal,
            reference_date,
            farm.timezone,
            permissions=perms,
            computed=computed[animal.id],
        )
        for animal in page_animals
    ]
    return AnimalListOut(animals=animals, total=total, limit=limit, offset=offset)


@router.post("", status_code=201)
async def create_animal(
    payload: AnimalCreateIn,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: Annotated[set[str], Depends(require_perm("animals.create"))],
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> AnimalOut:
    """Register one animal.

    Idempotency-Key is required when a purchased-animal create books money:
    either a managed purchase with a batch, quarantine schedule, and purchase
    expense, or a historical import with a purchase price. These requests return
    422 without the header to prevent duplicate expenses after a retry.

    Creates that book no money, including births and imports without a price,
    accept keyless requests. The header is therefore conditionally required."""
    farm_date = today(farm.timezone)
    try:
        for field_name, value in (
            ("date_of_birth", payload.date_of_birth),
            ("estimated_dob", payload.estimated_dob),
            ("purchase_date", payload.purchase_date),
            ("weight_date", payload.weight_date),
        ):
            if value is not None:
                require_farm_not_future(value, farm, field_name)
        recorded_dob = payload.date_of_birth or payload.estimated_dob
        if (
            payload.purchase_date is not None
            and recorded_dob is not None
            and payload.purchase_date < recorded_dob
        ):
            raise ValueError("purchase_date cannot predate the recorded birth date")
        if (
            payload.weight_date is not None
            and recorded_dob is not None
            and payload.weight_date < recorded_dob
        ):
            raise ValueError("weight_date cannot predate the recorded birth date")
        if (
            payload.weight_date is not None
            and payload.purchase_date is not None
            and payload.weight_date < payload.purchase_date
        ):
            raise ValueError("weight_date cannot predate purchase_date")
        if (
            payload.source == "PURCHASED"
            and not (payload.historical_import_reason or "").strip()
            and payload.weight_date is not None
            and payload.weight_date < (payload.purchase_date or farm_date)
        ):
            raise ValueError("weight_date cannot predate purchase_date")
        if (
            payload.source == "PURCHASED"
            and (payload.historical_import_reason or "").strip()
            and payload.purchase_price is not None
            and payload.purchase_date is None
        ):
            # A historical import stores purchase_date verbatim while the
            # expense fell back to today, so importing an old herd with prices
            # but no dates booked the whole acquisition into the current
            # accounting period against animals carrying no purchase date.
            raise ValueError(
                "purchase_date is required when a historical import records a purchase_price"
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    # enum/date/non-negativity guards from v1 now live in AnimalCreateIn's validators.
    # A blank tag gets an auto-generated one; that retries once on a lost race.
    # Capture farm.id/user.id up front: a rollback in the retry path expires
    # every ORM object, and touching farm.id/user.id there would be a
    # forbidden sync refresh on the async session (MissingGreenlet 500
    # instead of the intended retry).
    farm_id = farm.id
    farm_timezone = farm.timezone
    user_id = user.id
    historical_import_reason = (payload.historical_import_reason or "").strip()
    if historical_import_reason and user_id != farm.owner_id:
        raise HTTPException(
            status_code=403,
            detail="Only the farm owner may import historical animal lifecycle data",
        )
    managed_purchase = payload.source == "PURCHASED" and not historical_import_reason
    # Every branch that books money, not just the managed cascade: the historical-import path
    # (owner-only) also books a real ANIMAL_PURCHASE transaction when a price is supplied, and an
    # auto-generated tag gives a keyless network retry no natural key to deduplicate on — it would
    # create a second animal and a second expense.
    books_money = managed_purchase or (
        payload.source == "PURCHASED" and payload.purchase_price is not None
    )
    # The managed-purchase cascade books procurement (batch + quarantine
    # schedule + ANIMAL_PURCHASE expense) — writes that otherwise require
    # purchases.manage. A role holding only animals.create must not be
    # able to forge ledger entries through this endpoint (RT-C-1).
    if managed_purchase and "purchases.manage" not in perms:
        raise HTTPException(
            status_code=403,
            detail=(
                "Recording a purchased animal books a purchase batch and "
                "expense and requires the purchase-management permission. "
                "Use a historical import or ask the owner."
            ),
        )
    # Money-booking mutation with no natural key: the Idempotency-Key is
    # mandatory here for the same reason it is on /api/purchases/new —
    # a keyless retry would double-book the expense (RT-C-4).
    if books_money and idempotency_key is None:
        raise HTTPException(
            status_code=422,
            detail="An Idempotency-Key header is required for purchased-animal creation.",
        )
    initial_bucket = Bucket.QUARANTINE.value if managed_purchase else payload.current_bucket
    if payload.source == "BORN" and initial_bucket == Bucket.QUARANTINE.value:
        # animals-01 (fe-livestock-4): QUARANTINE is the 45-day protocol pen
        # for bought stock, and an import owns no batch, so no protocol or
        # release duty would ever run. A home-born kid left there ate the
        # quarantine ration, could not be sold and could never reach its kid
        # pen. A goat bought earlier may still be imported mid-quarantine.
        raise HTTPException(
            status_code=422,
            detail=(
                "A born-on-farm animal never enters purchase quarantine; "
                "import it into its production bucket"
            ),
        )
    if historical_import_reason:
        # A direct import cannot fabricate a pregnancy, delivery or lactating
        # recovery state without its authoritative breeding/kidding records.
        # Import into an ordinary cohort, then record the historical domain
        # workflow so every reproductive fact remains linked and auditable.
        workflow_only_buckets = {
            Bucket.PREGNANCY_EARLY.value,
            Bucket.PREGNANCY_LATE.value,
            Bucket.DELIVERY.value,
            Bucket.RECOVERY.value,
        }
        if initial_bucket in workflow_only_buckets:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Historical animals cannot start in {initial_bucket}; "
                    "import an ordinary cohort and record the breeding/kidding workflow"
                ),
            )
        if initial_bucket == Bucket.BREEDING.value:
            dob = payload.date_of_birth or payload.estimated_dob
            age_months = None
            if dob is not None:
                age_months = (farm_date.year - dob.year) * 12 + (farm_date.month - dob.month)
                if farm_date.day < dob.day:
                    age_months -= 1
            profile = GOAT_PROFILE
            min_age = (
                profile.min_sire_breeding_age_months
                if payload.sex == "M"
                else profile.min_breeding_age_months
            )
            min_weight = (
                profile.min_sire_breeding_weight_kg
                if payload.sex == "M"
                else profile.min_breeding_weight_kg
            )
            if (
                age_months is None
                or age_months < min_age
                or payload.weight_kg is None
                or payload.weight_kg < min_weight
            ):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"Historical BREEDING entry requires age at least {min_age} months "
                        f"and entry weight at least {min_weight:g} kg"
                    ),
                )
    # Species-scaled weight bands apply on this path too: a fabricated
    # 950-kg entry weight or birth weight here coalesces into "latest
    # weight" downstream and would permanently satisfy the breeding gates —
    # the same hole the /weight, /kidding and /purchases endpoints fence.
    weight_profile = GOAT_PROFILE
    if payload.birth_weight is not None and not (
        weight_profile.birth_weight_kg_range[0]
        <= payload.birth_weight
        <= weight_profile.birth_weight_kg_range[1]
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                f"{weight_profile.young} birth weight must be between "
                f"{weight_profile.birth_weight_kg_range[0]:g} and "
                f"{weight_profile.birth_weight_kg_range[1]:g} kg — "
                f"{payload.birth_weight:g} kg is not a credible newborn weight"
            ),
        )
    if payload.weight_kg is not None and payload.weight_kg > weight_profile.max_adult_weight_kg:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Weight {payload.weight_kg:g} kg exceeds the credible adult "
                f"scale for this farm's species ({weight_profile.max_adult_weight_kg:g} kg cap)"
            ),
        )
    requested_tag = (payload.tag_number or "").strip()
    if requested_tag and is_reserved_batch_tag(requested_tag):
        # ui-bug-05: purchase batches number their goats B{batch id}-01 …,
        # and batch ids are predictable. A tag of that shape entered here
        # could pre-claim the next batch's numbers (or pass for a goat of
        # that batch), so manual entry never takes it, in any case.
        raise HTTPException(status_code=422, detail=TAG_RESERVED_DETAIL)

    async def mutate() -> AnimalOut:
        attempts = 1 if requested_tag else 2
        for attempt in range(attempts):
            tag_number = requested_tag or await generate_unique_tag(db, farm_id)
            try:
                # A savepoint keeps the durable idempotency claim alive if an
                # auto-generated tag loses its rare uniqueness race.
                async with db.begin_nested():
                    if requested_tag:
                        existing = await db.execute(
                            select(Animal.id).where(
                                Animal.farm_id == farm_id,
                                Animal.tag_number == tag_number,
                            )
                        )
                        if existing.scalar_one_or_none() is not None:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Tag '{tag_number}' already exists on this farm.",
                            )

                    purchase_batch = None
                    if managed_purchase:
                        purchase_batch = await create_purchase_batch(
                            db,
                            farm,
                            payload.purchase_date or farm_date,
                            (payload.seller_name or "").strip(),
                            1,
                            None,
                            payload.weight_kg,
                            payload.purchase_price,
                            (payload.notes or "").strip(),
                            False,
                            created_by_id=user_id,
                            sex=payload.sex,
                            purpose=payload.purpose,
                        )
                    animal = Animal(
                        farm_id=farm_id,
                        tag_number=tag_number,
                        name=(payload.name or "").strip() or None,
                        sex=payload.sex,
                        source=payload.source,
                        current_bucket=initial_bucket,
                        date_of_birth=payload.date_of_birth,
                        estimated_dob=payload.estimated_dob,
                        birth_type=payload.birth_type,
                        # Canonical form (" osmanabadi " -> "Osmanabadi") keeps
                        # the pure-line views coherent; the empty input still
                        # resolves to the species default here.
                        breed=canonicalize_breed(payload.breed) or GOAT_PROFILE.default_breed,
                        coat_color=payload.coat_color,
                        horned=payload.horned,
                        birth_weight=payload.birth_weight,
                        purchase_date=(payload.purchase_date or farm_date)
                        if managed_purchase
                        else payload.purchase_date,
                        purchase_price=money(payload.purchase_price)
                        if payload.purchase_price is not None
                        else None,
                        seller_name=(payload.seller_name or "").strip() or None,
                        purchase_batch_id=(
                            purchase_batch.id if purchase_batch is not None else None
                        ),
                        # Bought for breeding: kept as a sire from day 1.
                        retain_as_sire=payload.purpose == PurchasePurpose.BREEDING_SIRE.value,
                        # quarantine-v2 (R28): a New purchase's birth or
                        # estimated birth date is her own entry, not a batch
                        # average: her quarantine rules read it.
                        own_age_recorded_on=(
                            (payload.purchase_date or farm_date)
                            if purchase_batch is not None
                            and (
                                payload.date_of_birth is not None
                                or payload.estimated_dob is not None
                            )
                            else None
                        ),
                        notes=(payload.notes or "").strip() or None,
                        status=AnimalStatus.ACTIVE.value,
                    )
                    db.add(animal)
                    await db.flush()
                    db.add(
                        BucketMove(
                            animal_id=animal.id,
                            from_bucket=None,
                            to_bucket=initial_bucket,
                            effective_date=(
                                animal.purchase_date
                                or animal.date_of_birth
                                or animal.estimated_dob
                                or farm_date
                            ),
                            reason=(
                                f"Historical import: {historical_import_reason}"[:255]
                                if historical_import_reason
                                else (
                                    f"Purchase batch #{purchase_batch.id}"
                                    if purchase_batch is not None
                                    else "Initial entry"
                                )
                            ),
                            created_by_id=user_id,
                        )
                    )
                    if payload.weight_kg is not None and payload.weight_kg > 0:
                        cap_problem = credible_weight_problem(payload.weight_kg)
                        if cap_problem is not None:
                            raise HTTPException(status_code=422, detail=cap_problem)
                        db.add(
                            WeightRecord(
                                animal_id=animal.id,
                                date=payload.weight_date or farm_date,
                                weight_kg=payload.weight_kg,
                                notes="Entry weight",
                                created_by_id=user_id,
                            )
                        )
                    if purchase_batch is not None:
                        await schedule_quarantine_tasks(db, farm, purchase_batch)
                    elif payload.source == "PURCHASED" and payload.purchase_price is not None:
                        db.add(
                            Transaction(
                                farm_id=farm_id,
                                date=payload.purchase_date or farm_date,
                                type=TransactionType.EXPENSE.value,
                                category=TransactionCategory.ANIMAL_PURCHASE.value,
                                amount=money(payload.purchase_price),
                                related_animal_id=animal.id,
                                notes=f"Purchase of {animal.tag_number}"
                                + (f" from {animal.seller_name}" if animal.seller_name else ""),
                                created_by_id=user_id,
                                source_type="ANIMAL_PURCHASE",
                                source_id=animal.id,
                            )
                        )
                    # The session deliberately disables autoflush. Persist all
                    # entry facts before the SQL-backed serializer computes
                    # latest weight/move/provenance, otherwise an incorrect
                    # response would also be cached by durable idempotency.
                    await db.flush()
                    if initial_bucket == Bucket.QUARANTINE.value:
                        # quarantine-v2 round B, repair 5: a newcomer to the
                        # shed joins the treatments it is due.
                        await settle_quarantine(
                            db,
                            farm_id,
                            day=farm_date,
                            actor_id=user_id,
                            animal_ids=[animal.id],
                            plan="NOTHING",
                        )
                    return await _animal_out(db, animal, farm_date, farm_timezone, perms)
            except IntegrityError as exc:
                # Animal tags and tagged stillbirth records share one farm
                # namespace. The latter is enforced by a trigger-backed unique
                # violation, so it must follow the same bounded retry/error
                # path as the ordinary animals-table constraint. Otherwise a
                # committed or concurrently inserted stillborn tag escaped the
                # pre-check and surfaced as an unhandled 500.
                if unique_constraint_name(exc) not in {
                    "uq_animal_tag_per_farm",
                    "uq_stillborn_tag_farm_namespace",
                }:
                    raise
                if attempt + 1 == attempts:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Tag '{tag_number}' already exists on this farm.",
                    ) from None
        raise AssertionError("unreachable")

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm_id,
        actor_id=user_id,
        operation="POST /api/animals",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=AnimalOut,
        mutate=mutate,
    )


@router.patch("/{animal_id}")
async def update_animal(
    payload: AnimalUpdateIn,
    animal_id: int,
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("animals.create"))],
) -> AnimalOut:
    """Edit the phenotype record (coat colour / horns) of a live animal, or
    whether a male is kept for breeding.

    Only fields present in the payload are written; an explicit null clears
    the stored phenotype value back to unrecorded. ``retain_as_sire``
    (decision-7-extras) keeps a male out of the dashboard's sale suggestions
    and the Bakrid hold count, and has the dashboard suggest BREEDING at the
    sire age and weight; it is refused (422) for a female. Identity,
    provenance and lifecycle fields stay with their authoritative endpoints.
    """
    animal = await _get_animal(db, farm.id, animal_id, for_update=True)
    if animal.status != AnimalStatus.ACTIVE.value:
        raise lifecycle_conflict(detail=f"{animal.tag_number} is {animal.status.lower()}")
    supplied = payload.model_fields_set
    if "retain_as_sire" in supplied and payload.retain_as_sire and animal.sex != "M":
        raise HTTPException(status_code=422, detail=RETAIN_AS_SIRE_NEEDS_MALE_DETAIL)
    if "coat_color" in supplied:
        animal.coat_color = payload.coat_color
    if "horned" in supplied:
        animal.horned = payload.horned
    if "retain_as_sire" in supplied:
        kept_before = bool(animal.retain_as_sire)
        animal.retain_as_sire = payload.retain_as_sire
        if bool(payload.retain_as_sire) != kept_before:
            # quarantine-v2 round B (R39, R44; repair 5): a bought male kept
            # for breeding is tested first, for brucellosis and with one dung
            # PCR for Johne's, whatever his age or the day; un-ticked, he owes
            # neither (services/quarantine_wants.cohort_wants).
            await settle_for(db, farm, [animal.id], day=today(farm.timezone))
    await db.commit()
    return await _animal_out(db, animal, today(farm.timezone), farm.timezone, perms)


@router.get("/{animal_id}")
async def animal_profile(
    animal_id: int,
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("animals.view"))],
    history_limit: Annotated[int, Query(ge=1, le=PROFILE_HISTORY_MAX_LIMIT)] = (
        PROFILE_HISTORY_DEFAULT_LIMIT
    ),
    kids_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    weights_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    moves_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    health_events_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    breedings_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> AnimalProfileOut:
    animal = await _get_animal(db, farm.id, animal_id)
    reference_date = today(farm.timezone)
    computed = await _profile_computed_facts(db, animal, reference_date, farm.timezone)

    # A kid row records both parents: dam_id at birth and sire_id from the
    # breeding's buck. Match either column so a buck's profile surfaces his
    # sired offspring — breedings_where below already shows him the services,
    # and a dam-only predicate here left the resulting kids invisible.
    kids_where = (
        Animal.farm_id == farm.id,
        or_(Animal.dam_id == animal.id, Animal.sire_id == animal.id),
    )
    weights_where = WeightRecord.animal_id == animal.id
    moves_where = BucketMove.animal_id == animal.id
    health_where = (HealthEvent.farm_id == farm.id, HealthEvent.animal_id == animal.id)
    breedings_where = (
        BreedingRecord.farm_id == farm.id,
        or_(
            BreedingRecord.doe_id == animal.id,
            BreedingRecord.buck_id == animal.id,
        ),
    )
    totals = (
        await db.execute(
            select(
                select(func.count(Animal.id)).where(*kids_where).scalar_subquery(),
                select(func.count(WeightRecord.id)).where(weights_where).scalar_subquery(),
                select(func.count(BucketMove.id)).where(moves_where).scalar_subquery(),
                (
                    select(func.count(HealthEvent.id)).where(*health_where).scalar_subquery()
                    if "health.view" in perms
                    else literal(0)
                ),
                (
                    select(func.count(BreedingRecord.id)).where(*breedings_where).scalar_subquery()
                    if "breeding.view" in perms
                    else literal(0)
                ),
            )
        )
    ).one()
    kids_total, weights_total, moves_total, health_total, breedings_total = map(int, totals)

    kids_result = await db.execute(
        select(Animal)
        .where(*kids_where)
        .order_by(Animal.tag_number, Animal.id)
        .offset(kids_offset)
        .limit(history_limit)
    )
    weights_result = await db.execute(
        select(WeightRecord)
        .where(weights_where)
        .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
        .offset(weights_offset)
        .limit(history_limit)
    )
    moves_result = await db.execute(
        select(BucketMove)
        .where(moves_where)
        .order_by(BucketMove.moved_at.desc(), BucketMove.id.desc())
        .offset(moves_offset)
        .limit(history_limit)
    )
    health_events: list[HealthEventOut] = []
    if "health.view" in perms:
        health_result = await db.execute(
            select(HealthEvent)
            .where(*health_where)
            .order_by(HealthEvent.date.desc(), HealthEvent.id.desc())
            .offset(health_events_offset)
            .limit(history_limit)
        )
        health_events = await with_event_products(
            db, farm.id, [HealthEventOut.model_validate(event) for event in health_result.scalars()]
        )
    breeding_ids: list[int] = []
    if "breeding.view" in perms:
        breeding_ids = list(
            (
                await db.execute(
                    select(BreedingRecord.id)
                    .where(*breedings_where)
                    .order_by(BreedingRecord.breeding_date.desc(), BreedingRecord.id.desc())
                    .offset(breedings_offset)
                    .limit(history_limit)
                )
            ).scalars()
        )
    return AnimalProfileOut(
        animal=animal_out(
            animal,
            reference_date,
            farm.timezone,
            permissions=perms,
            computed=computed,
        ),
        kids=[AnimalOffspringOut.model_validate(kid) for kid in kids_result.scalars()],
        kids_total=kids_total,
        kids_offset=kids_offset,
        weights=[
            WeightRecordOut(
                id=weight.id,
                date=weight.date,
                weight_kg=weight.weight_kg,
                bcs=weight.bcs,
                # Weight and BCS are operational herd facts. Narrative is
                # free text and can carry clinical detail, so it follows the
                # same health.view boundary as dashboard weight narratives.
                notes=weight.notes if "health.view" in perms else None,
                created_at=weight.created_at,
            )
            for weight in weights_result.scalars()
        ],
        weights_total=weights_total,
        weights_offset=weights_offset,
        moves=[
            BucketMoveOut(
                id=move.id,
                # from_bucket/to_bucket are Mapped[str] in the ORM; writers
                # only ever store Bucket enum values (BucketStr's members) —
                # move_animal validates the transition against that same
                # vocabulary — so the cast narrows, not loosens.
                from_bucket=(
                    cast(BucketStr, move.from_bucket) if move.from_bucket is not None else None
                ),
                to_bucket=cast(BucketStr, move.to_bucket),
                # Movement coordinates are ordinary herd operations. The
                # arbitrary narrative can contain diagnoses, commercial
                # provenance, or an owner's import rationale, so it follows
                # the health.view boundary used by other profile free text.
                reason=move.reason if "health.view" in perms else None,
                effective_date=move.effective_date,
                moved_at=move.moved_at,
            )
            for move in moves_result.scalars()
        ],
        moves_total=moves_total,
        moves_offset=moves_offset,
        health_events=health_events,
        health_events_total=health_total,
        health_events_offset=health_events_offset,
        breedings=breeding_ids,
        breedings_total=breedings_total,
        breedings_offset=breedings_offset,
        history_limit=history_limit,
        # breeding-fu-02: a plain read for the page's pregnancy link; the
        # record route re-checks it under the doe's row lock.
        awaits_batch_release=await awaits_batch_release(db, animal),
        johnes_suspect="health.view" in perms and await is_johnes_suspect(db, animal),
    )


class _ReasonArgs(TypedDict, total=False):
    reason: str
    params: ErrorParams


def _in_quarantine_reason(release_date: date | None) -> _ReasonArgs:
    """frontend-02: IN_QUARANTINE with the batch release's due date. Without
    a pending release there is no date, and nothing a client could say
    beyond the family code, so no reason is sent."""
    if release_date is None:
        return {}
    return {"reason": IN_QUARANTINE_REASON, "params": {"release_date": release_date.isoformat()}}


async def _quarantine_sale_reason(db: AsyncSession, animal: Animal) -> _ReasonArgs:
    """Why a quarantine-pen animal cannot be sold (frontend-02).

    A batch animal, or a kid born in quarantine to one, sits out the batch's
    45 days: the reason names the pending release's due date. A batchless
    animal in the pen (a historical import, an owner's isolation) owns no
    release and is moved out by hand: IN_QUARANTINE without a date. A batch
    animal whose release is no longer pending gets no reason (it is stuck
    behind the guarded batch task; the family code stays the answer).
    """
    batch_id = animal.purchase_batch_id
    if batch_id is None and animal.dam_id is not None:
        dam_batch_id = (
            await db.execute(
                select(Animal.purchase_batch_id).where(
                    Animal.farm_id == animal.farm_id, Animal.id == animal.dam_id
                )
            )
        ).scalar_one_or_none()
        if (
            dam_batch_id is not None
            and (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == animal.farm_id,
                        Animal.id == animal.id,
                        quarantine_kids_of_batch_clause(dam_batch_id),
                    )
                )
            ).scalar_one_or_none()
            is not None
        ):
            batch_id = dam_batch_id
    if batch_id is None:
        return {"reason": IN_QUARANTINE_REASON}
    return _in_quarantine_reason(await pending_batch_release_date(db, animal.farm_id, batch_id))


async def _open_confirmed_pregnancy(
    db: AsyncSession, farm_id: int, doe_id: int
) -> BreedingRecord | None:
    """The doe's confirmed pregnancy with no kidding yet, if any (the latest)."""
    return (
        await db.execute(
            select(BreedingRecord)
            .where(
                BreedingRecord.farm_id == farm_id,
                BreedingRecord.doe_id == doe_id,
                BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
                ~select(KiddingRecord.id)
                .where(KiddingRecord.breeding_record_id == BreedingRecord.id)
                .exists(),
            )
            .order_by(BreedingRecord.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


@router.post("/{animal_id}/move")
async def move_bucket(
    animal_id: int,
    payload: MoveIn,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: Annotated[set[str], Depends(require_perm("animals.move"))],
) -> AnimalOut:
    # Lock the animal before checking its lifecycle state; status, move and
    # weight writes must serialize rather than append an after-the-fact move.
    animal = await _get_animal(db, farm.id, animal_id, for_update=True)
    reference_date = today(farm.timezone)
    computed = await _profile_computed_facts(db, animal, reference_date, farm.timezone)
    transition_facts = (computed.latest_weight_kg, computed.is_currently_pregnant)
    if payload.history_override and user.id != farm.owner_id:
        raise HTTPException(status_code=403, detail="Only the farm owner may override history")
    if (
        payload.to_bucket == Bucket.BREEDING.value
        and animal.current_bucket != Bucket.BREEDING.value
    ):
        # quarantine-v2 round B (R44, R72): a goat with a breeding bar or an
        # open brucellosis investigation never enters the breeding pen; the
        # tests she still misses answer after the pen-move guards below.
        await _refuse_barred_from_breeding(db, animal, bars_only=True)
    context: Literal["history_override", "manual", "orphan_weaning", "pregnancy_corrected"] = (
        "history_override" if payload.history_override else "manual"
    )
    if (
        animal.current_bucket == Bucket.QUARANTINE.value
        and payload.to_bucket != Bucket.QUARANTINE.value
        and animal.purchase_batch_id is not None
    ):
        # RT-C-3: an owner override no longer skips biosecurity sequencing
        # outright — it may move a batch animal out of quarantine only while
        # the protocol is still pristine (no work started); otherwise the
        # guarded day-45 batch task remains the only exit. The fence covers
        # every destination bucket: releasing to FOUNDATION and side-stepping
        # to BREEDING/KIDS/RESTING are the same biosecurity bypass. The check
        # locks Batch -> Tasks under the animal lock already held here.
        if not payload.history_override:
            # frontend-02: name the day the batch release is due. With no
            # release pending (an owner skipped it) there is no date to give,
            # so the refusal keeps its family code alone.
            release_date = await pending_batch_release_date(db, farm.id, animal.purchase_batch_id)
            raise lifecycle_conflict(
                detail=(
                    "Purchased quarantine animals must leave quarantine through "
                    "the guarded batch task"
                ),
                **_in_quarantine_reason(release_date),
            )
        await _lock_pristine_batch_protocol_for_quarantine_reentry(
            db, farm.id, animal.purchase_batch_id
        )
    if (
        not payload.history_override
        and animal.current_bucket == Bucket.QUARANTINE.value
        and payload.to_bucket != Bucket.QUARANTINE.value
        and animal.purchase_batch_id is None
        and animal.dam_id is not None
    ):
        # breeding-01: a kid born in quarantine to a bought doe sits out her
        # batch's 45 days and leaves with the batch's release (to RECOVERY
        # with her, or to its kid pen if she is gone). A manual move would
        # skip that biosecurity gate and leave the dam's litter split. A
        # farm-born animal put into quarantine later (an owner's override,
        # say to isolate a coughing grower) is no such kid, even when its dam
        # was bought: it leaves by hand like any batchless animal there.
        dam_batch_id = (
            await db.execute(
                select(Animal.purchase_batch_id).where(
                    Animal.farm_id == farm.id, Animal.id == animal.dam_id
                )
            )
        ).scalar_one_or_none()
        waits_for_release = (
            dam_batch_id is not None
            and (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm.id,
                        Animal.id == animal.id,
                        quarantine_kids_of_batch_clause(dam_batch_id),
                        # Only a pending release can take it out; with none
                        # left it leaves by hand like any batchless animal.
                        pending_batch_release_clause(farm.id, dam_batch_id),
                    )
                )
            ).scalar_one_or_none()
            is not None
        )
        if waits_for_release and dam_batch_id is not None:
            raise lifecycle_conflict(
                detail=(
                    "Kids born in quarantine leave it with their dam's purchase batch, "
                    "through the guarded batch task"
                ),
                **_in_quarantine_reason(
                    await pending_batch_release_date(db, farm.id, dam_batch_id)
                ),
            )
    if (
        not payload.history_override
        and animal.current_bucket == Bucket.RECOVERY.value
        and payload.to_bucket in {Bucket.MALE_KIDS.value, Bucket.FEMALE_KIDS.value}
        and animal.dam_id is not None
    ):
        # A kid can remain in RECOVERY when its dam leaves the herd while the
        # kid is under a disease hold: the automatic early-wean correctly
        # cannot move it. After an authorised clearance, permit exactly the
        # sex-matched recovery transition, but only for a real kidding-linked
        # kid whose recorded dam is now terminal. This cannot be used to forge
        # ordinary manual lifecycle moves.
        orphan_provenance = (
            await db.execute(
                select(KidEntry.id)
                .join(KiddingRecord, KidEntry.kidding_record_id == KiddingRecord.id)
                .join(Animal, KiddingRecord.doe_id == Animal.id)
                .where(
                    KidEntry.farm_id == farm.id,
                    KidEntry.animal_id == animal.id,
                    KidEntry.status == KidStatus.ALIVE.value,
                    KidEntry.sex == animal.sex,
                    KiddingRecord.farm_id == farm.id,
                    KiddingRecord.doe_id == animal.dam_id,
                    Animal.farm_id == farm.id,
                    Animal.status != AnimalStatus.ACTIVE.value,
                    # KidEntry is an immutable birth fact: an adult daughter
                    # keeps it after weaning and can later return to RECOVERY
                    # for her own kidding. A genuine prior RECOVERY exit proves
                    # this is no longer a dependent orphan. History overrides
                    # are corrections and deliberately do not prove weaning.
                    ~select(BucketMove.id)
                    .where(
                        BucketMove.animal_id == animal.id,
                        BucketMove.from_bucket == Bucket.RECOVERY.value,
                        func.coalesce(BucketMove.reason, "").not_like(
                            f"{HISTORY_OVERRIDE_REASON_PREFIX}%"
                        ),
                    )
                    .exists(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if orphan_provenance is not None:
            context = "orphan_weaning"
    if (
        not payload.history_override
        and animal.current_bucket in PREGNANCY_PENS
        and payload.to_bucket in {Bucket.FOUNDATION.value, Bucket.RESTING.value}
        and not await doe_has_open_breeding(db, farm.id, animal.id)
        and payload.to_bucket == await pen_after_no_pregnancy(db, animal)
    ):
        # quarantine-v2 round B, repair 5: her pregnancy never was (a corrected
        # scan or estimate): FOUNDATION, or RESTING after a kidding or loss.
        context = "pregnancy_corrected"
    resting_since: date | None = None
    if (
        not payload.history_override
        and animal.current_bucket == Bucket.RESTING.value
        and payload.to_bucket == Bucket.BREEDING.value
    ):
        # Flush-window residency: days since the doe's latest RESTING entry
        # (func.max over effective_date — the same bounded latest-move probe
        # the chronology service uses). The animal row carries no bucket-age
        # column and its bucket_moves relationship stays unloaded on request
        # paths, so the guard consumes this SQL-derived fact.
        resting_since = (
            await db.execute(
                select(func.max(BucketMove.effective_date)).where(
                    BucketMove.farm_id == farm.id,
                    BucketMove.animal_id == animal.id,
                    BucketMove.to_bucket == Bucket.RESTING.value,
                )
            )
        ).scalar_one_or_none()
    refusal = bucket_transition_refusal(
        animal,
        payload.to_bucket,
        context=context,
        reference_date=reference_date,
        facts=transition_facts,
        resting_since=resting_since,
        # The BREEDING-entry gate inside enforces the goat thresholds
        # (12 months / 22 kg), keeping juveniles out of the breeding
        # pool.
    )
    if refusal is not None:
        # frontend-02: a movement hold and an illegal pen move carry their
        # reason (ILLEGAL_MOVE lists the pens a manual move can reach).
        raise lifecycle_conflict(
            detail=refusal.detail, reason=refusal.reason, params=refusal.params
        )
    if (
        not payload.history_override
        and animal.sex == "F"
        and animal.current_bucket == Bucket.BREEDING.value
        and payload.to_bucket == Bucket.RESTING.value
        and await doe_has_open_breeding(db, farm.id, animal.id)
    ):
        raise lifecycle_conflict(
            detail="Resolve the doe's open breeding before moving her to RESTING",
        )
    if (
        not payload.history_override
        and payload.to_bucket in {Bucket.PREGNANCY_LATE.value, Bucket.DELIVERY.value}
        and not computed.is_currently_pregnant
    ):
        raise lifecycle_conflict(
            detail="Pregnancy movement requires a live pregnancy", reason=NOT_PREGNANT_REASON
        )
    if (
        payload.history_override
        and animal.sex == "F"
        and payload.to_bucket
        not in {
            Bucket.BREEDING.value,
            Bucket.PREGNANCY_EARLY.value,
            Bucket.PREGNANCY_LATE.value,
            Bucket.DELIVERY.value,
        }
        and (computed.is_currently_pregnant or await doe_has_open_breeding(db, farm.id, animal.id))
    ):
        # RT-DE-1/RT-C-5: the override deliberately bypasses the transition
        # matrix, but it must not strand an open service or pregnancy in a
        # bucket with no kidding/abort/ultrasound exit edge — that deadlock
        # leaves the doe on the overdue list forever. Resolve the service
        # first (negative ultrasound, abort, kidding) or sell/cull the doe.
        raise lifecycle_conflict(
            detail=(
                "This doe has an open breeding or pregnancy — a history override "
                "cannot move her out of the reproductive workflow buckets. Record "
                "the ultrasound result, abort the pregnancy, record the kidding, "
                "or exit her from the herd first."
            ),
        )
    open_pregnancy: BreedingRecord | None = None
    if (
        animal.sex == "F"
        and animal.current_bucket == Bucket.QUARANTINE.value
        and payload.to_bucket != Bucket.QUARANTINE.value
    ):
        open_pregnancy = await _open_confirmed_pregnancy(db, farm.id, animal.id)
    if payload.history_override and open_pregnancy is not None:
        # breeding-fu-01: a doe recorded pregnant in quarantine (bought in
        # kid, breeding-01) leaves it by the owner's override only for the
        # pen of her gestation day, as her batch's release would place her
        # (pregnancy_bucket_for); the pen-move duties still ahead follow
        # below. BREEDING (the override guard above admits it for an open
        # service) would strand a confirmed pregnancy there with no pen
        # moves: servable-looking, on the breeding ration, unmoved to
        # PREGNANCY_LATE or DELIVERY. A PENDING service keeps BREEDING.
        gestation_day = (reference_date - open_pregnancy.breeding_date).days
        pen = pregnancy_bucket_for(gestation_day)
        if payload.to_bucket != pen:
            raise lifecycle_conflict(
                detail=(
                    f"{animal.tag_number} is recorded pregnant (gestation day "
                    f"{gestation_day}) — an override can take her out of quarantine "
                    f"only to {pen}"
                ),
                reason=ILLEGAL_MOVE_REASON,
                params={
                    "from": animal.current_bucket,
                    "to": payload.to_bucket,
                    "allowed": [pen],
                },
            )
    if (
        payload.to_bucket == Bucket.BREEDING.value
        and animal.current_bucket != Bucket.BREEDING.value
    ):
        await _refuse_barred_from_breeding(db, animal)
    move_reason = (payload.reason or "").strip()
    if payload.history_override:
        move_reason = f"{HISTORY_OVERRIDE_REASON_PREFIX}{move_reason}"[:255]
    elif context == "orphan_weaning" and not move_reason:
        move_reason = "Dam no longer active — deferred early wean after hold clearance"
    if (
        payload.to_bucket == Bucket.QUARANTINE.value
        and animal.current_bucket != Bucket.QUARANTINE.value
        and animal.purchase_batch_id is not None
    ):
        # Only an owner's override reaches QUARANTINE (no other edge leads
        # into it). health-09: it reopens a protocol the system closed while
        # untouched, when a correction took the batch's last animal out.
        await _lock_pristine_batch_protocol_for_quarantine_reentry(
            db,
            farm.id,
            animal.purchase_batch_id,
            reopen_untouched=payload.history_override,
        )
    leaving_quarantine = (
        animal.current_bucket == Bucket.QUARANTINE.value
        and payload.to_bucket != Bucket.QUARANTINE.value
    )
    left_quarantine = animal.current_bucket == Bucket.QUARANTINE.value and payload.to_bucket in {
        Bucket.PREGNANCY_EARLY.value,
        Bucket.PREGNANCY_LATE.value,
        Bucket.DELIVERY.value,
    }
    move_animal(
        db,
        animal,
        payload.to_bucket,
        reason=move_reason,
        created_by_id=user.id,
        context=context,
        reference_date=reference_date,
        facts=transition_facts,
        resting_since=resting_since,
    )
    if left_quarantine and open_pregnancy is not None:
        # breeding-01: a doe recorded pregnant in quarantine has no pen-move
        # duties yet (her release schedules them). An owner correction that
        # takes her straight to a pregnancy bucket schedules the ones still
        # ahead, exactly as the release would.
        await schedule_remaining_pregnancy_moves(db, open_pregnancy, animal, reference_date)
    if leaving_quarantine:
        await _close_protocol_left_without_quarantine(db, farm.id, animal)
    await settle_for(db, farm, [animal.id], day=today(farm.timezone), actor_id=user.id)
    await db.commit()
    return await _animal_out(db, animal, today(farm.timezone), farm.timezone, perms)


async def _refuse_barred_from_breeding(
    db: AsyncSession, animal: Animal, *, bars_only: bool = False
) -> None:
    """409 BREEDING_BARRED: why she may not be bred (services/exits), in words
    that say what to do instead."""
    from ..services.bars import breeding_refusal

    bar = await breeding_refusal(db, animal, bars_only=bars_only)
    if bar is None:
        return
    raise lifecycle_conflict(
        detail=breeding_refused_text(animal.tag_number, bar),
        reason=BREEDING_BARRED_REASON,
        params={"tag": animal.tag_number, "bar": bar},
    )


async def _close_protocol_left_without_quarantine(
    db: AsyncSession, farm_id: int, animal: Animal
) -> None:
    """health-09 (be-animals-1): close the purchase batch's protocol an
    animal kept open, if it was the last one in quarantine.

    A batch animal leaves QUARANTINE before its release only by the owner's
    history correction (allowed while the protocol is untouched). Its
    batch's duties dose only the batch's animals in QUARANTINE, so once none
    is left they could never be worked: they close now, and the correction
    that brings one back reopens them. A kid born in quarantine keeps its
    dam's batch release open (breeding-01); taken out by a correction, it
    closes that release when nobody else waits for it, as its death would.
    The caller holds the animal's row: Animal -> Batch -> Task.
    """
    batch_id = animal.purchase_batch_id
    if batch_id is None and animal.dam_id is not None:
        batch_id = (
            await db.execute(
                select(Animal.purchase_batch_id).where(
                    Animal.farm_id == farm_id, Animal.id == animal.dam_id
                )
            )
        ).scalar_one_or_none()
    if batch_id is not None:
        await close_quarantine_protocol_if_unoccupied(db, farm_id, batch_id)


@router.post("/{animal_id}/weight", status_code=201)
async def record_weight(
    animal_id: int,
    payload: WeightIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    _perms: Annotated[set[str], Depends(require_perm("animals.weight"))],
    idempotency_key: IdempotencyKey = None,
) -> WeightRecordOut:
    async def mutate() -> WeightRecordOut:
        animal = await _get_animal(db, farm.id, animal_id, for_update=True)
        if animal.status != AnimalStatus.ACTIVE.value:
            raise HTTPException(
                status_code=400,
                detail=f"{animal.tag_number} is {animal.status.lower()} — cannot record a weight.",
            )
        # finite/positive/future-date/bcs-range guards from v1 live in
        # WeightIn's validators; the species-scaled adult cap lives here —
        # a 999 kg reading on a 30-kg doe is not data, and it would poison
        # every eligibility gate and dashboard that reads "latest weight".
        cap_problem = credible_weight_problem(payload.weight_kg)
        if cap_problem is not None:
            raise HTTPException(status_code=422, detail=cap_problem)
        record_date = payload.date or today(farm.timezone)
        try:
            require_farm_not_future(record_date, farm, "weight date")
            require_animal_event_chronology(animal, record_date, "Weight record")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        # quarantine-v2 round B, repair 1 (IR11): a goat in quarantine has
        # her day-4 drench dosed from this weight: one 3 times or a third of
        # her reference is kept only when re-weighed and confirmed.
        if not payload.weight_confirmed:
            from ..services.weights import dosing_weight_problem

            question = await dosing_weight_problem(db, animal, payload.weight_kg, record_date)
            if question is not None:
                raise ReasonedHTTPException(
                    422,
                    detail=(
                        f"{question.tag}: {question.weight_kg:g} kg is far from her reference "
                        f"of {question.reference_kg:g} kg: weigh her again and confirm"
                    ),
                    reason=WEIGHT_CONFIRM_REQUIRED_REASON,
                    params={
                        "tag": question.tag,
                        "weight": question.weight_kg,
                        "reference": question.reference_kg,
                        "reference_kind": question.reference_kind,
                    },
                )
        record = WeightRecord(
            animal_id=animal.id,
            date=record_date,
            weight_kg=payload.weight_kg,
            bcs=payload.bcs,
            notes=(payload.notes or "").strip() or None,
            created_by_id=user.id,
            weight_confirmed=payload.weight_confirmed,
        )
        db.add(record)
        await db.flush()
        return WeightRecordOut.model_validate(record)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="animals.weight.create",
        payload=payload,
        path_identity={"animal_id": animal_id},
        success_status=201,
        response_type=WeightRecordOut,
        mutate=mutate,
    )


async def _slaughter_exit_rule(
    db: AsyncSession, animal: Animal, payload: StatusChangeIn, on: date
) -> str | None:
    """quarantine-v2 round B (R40 (3), R45 (1), I15; repair 1, IR13): a
    slaughter-only goat (brucellosis or Johne's positive, a Johne's reactor,
    a CCPP carrier) is never sold live; she leaves as CULLED to a licensed
    slaughterhouse with a removal reference, or DEAD (put down). A cull is
    refused while slaughter is unlawful by her known facts (pregnant, a kid
    under 3 months, her own age under 3 months: PCA (Slaughter House) Rules
    2001 r. 3(2)), and needs the vet's certificate (the reference) where her
    pregnancy or age is unknown; a put-down needs the vet's or VO's order
    (the reference) while any such problem stands. Returns her bar's reason
    (the movement-restriction fence then admits her referenced cull:
    ``_fence_admits_cull``), or None for any other goat.

    Repair 2 (R40 (1)-(3)): a goat whose brucellosis case is open (a reactor
    or a suspect awaiting her confirmation, in quarantine or in the herd
    pens) leaves by the same rule while it is open (INVESTIGATION_OPEN): a
    zoonotic, notifiable suspect is never sold live before her tests clear
    her. Repair 3: that reason never opens the movement-restriction fence."""
    from ..services.bars import open_investigation, slaughter_lawful_refusal, slaughter_only

    bar = await slaughter_only(db, animal)
    if bar is None and await open_investigation(db, animal.farm_id, animal.id) is not None:
        bar = INVESTIGATION_OPEN_CODE
    if bar is None:
        return None

    def refuse(problem: str, detail: str) -> HTTPException:
        return lifecycle_conflict(
            detail=detail,
            reason=SLAUGHTER_ONLY_REASON,
            params={"tag": animal.tag_number, "bar": bar, "problem": problem},
        )

    if payload.new_status == AnimalStatus.SOLD.value:
        if bar == INVESTIGATION_OPEN_CODE:
            raise refuse(
                INVESTIGATION_OPEN_CODE,
                f"{animal.tag_number}'s brucellosis tests are not finished: she is never sold "
                "live until they clear her. Cull her to a licensed slaughterhouse with the "
                "reference, or record her put down",
            )
        raise refuse(
            "LIVE_SALE",
            f"{animal.tag_number} is never sold live ({bar}): cull her to a licensed "
            "slaughterhouse with the reference, or record her put down",
        )
    if payload.new_status == AnimalStatus.CULLED.value:
        if payload.cull_destination != "LICENSED_SLAUGHTERHOUSE" or not payload.removal_reference:
            raise refuse(
                "DESTINATION_REQUIRED",
                f"{animal.tag_number} leaves only to a licensed slaughterhouse ({bar}): give the "
                "destination and the DVO's or slaughterhouse's reference",
            )
        lawful = await slaughter_lawful_refusal(db, animal, on, certified=True)
        if lawful is not None:
            raise refuse(
                lawful,
                f"{animal.tag_number} cannot go for slaughter now ({lawful.lower()}): slaughter "
                "is lawful only for a goat not pregnant, with no kid under 3 months, and 3 "
                "months old or more",
            )
    if (
        payload.new_status == AnimalStatus.DEAD.value
        and payload.mortality_cause_code == "PUT_DOWN"
        and not payload.removal_reference
    ):
        lawful = await slaughter_lawful_refusal(db, animal, on)
        if lawful is not None:
            raise refuse(
                f"PUT_DOWN_{lawful}",
                f"{animal.tag_number} is put down while {lawful.lower().replace('_', ' ')} only "
                "on the vet's or veterinary officer's order: give its reference",
            )
    return bar


def _slaughter_only_conflict(
    animal: Animal, detail: str, *, bar: str, problem: str, mates: Sequence[str] = ()
) -> HTTPException:
    params: dict[str, str | int | float | list[str]] = {
        "tag": animal.tag_number,
        "bar": bar,
        "problem": problem,
    }
    if mates:
        params["mates"] = list(mates)
    return lifecycle_conflict(detail=detail, reason=SLAUGHTER_ONLY_REASON, params=params)


async def _refuse_unfinished_tests(
    db: AsyncSession, animal: Animal, on: date, *, bar: str | None = None
) -> None:
    """409 SLAUGHTER_ONLY while a disease test of hers is not finished
    (services/exits.live_exit_problem): a zoonotic, notifiable suspect is never
    sent off the farm alive on a result still to come (R40 (2) and (4), OD-19
    parts 2 and 5). BRUCELLOSIS_PENDING also names the shed mates she waits
    for; JOHNES_PENDING a result at the laboratory or a retest."""
    found = await live_exit_problem(db, animal, on)
    if found is None:
        return
    code, mates = found
    if code == JOHNES_PENDING:
        detail = (
            f"{animal.tag_number} is not sold until the Johne's tests are finished: a result is "
            "still at the lab, or a retest is due"
        )
        raise _slaughter_only_conflict(
            animal, detail, bar=bar or JOHNES_PENDING, problem=JOHNES_PENDING
        )
    raise _slaughter_only_conflict(
        animal,
        f"{animal.tag_number} is not sold until the brucellosis tests are finished: a result of "
        "hers is still at the lab, a test is still due for her, or a goat that shared the "
        "quarantine shed with her is still under investigation or confirmed positive there"
        + (f" ({', '.join(mates[:10])})" if mates else ""),
        bar=bar or BRUCELLOSIS_PENDING,
        problem=BRUCELLOSIS_PENDING,
        mates=mates,
    )


async def _meat_only_bar(db: AsyncSession, animal: Animal) -> str | None:
    """Her live meat-only bar: she may be sold, for meat."""
    from ..models.quarantine_results import MEAT_ONLY_BARS
    from ..services.bars import live_bars

    bars = (await live_bars(db, animal.farm_id, [animal.id])).get(animal.id, [])
    return next((bar.reason for bar in bars if bar.reason in MEAT_ONLY_BARS), None)


async def _refuse_unlawful_meat_sale(
    db: AsyncSession, animal: Animal, payload: StatusChangeIn, on: date, bar: str
) -> None:
    """A meat-only goat is sold for slaughter, in any pen: only while slaughter
    is lawful by her known facts, and with the vet's certificate where her
    pregnancy or age is unknown (PCA (Slaughter House) Rules 2001 r. 3(2))."""
    from ..services.bars import slaughter_lawful_refusal

    problem = await slaughter_lawful_refusal(
        db, animal, on, certified=bool(payload.removal_reference)
    )
    if problem is None:
        return
    raise _slaughter_only_conflict(
        animal,
        f"{animal.tag_number} is sold only for meat, and not now "
        f"({problem.lower().replace('_', ' ')}): give the vet's certificate reference where her "
        "pregnancy or age is not known",
        bar=bar,
        problem=problem,
    )


def _referenced_slaughter(payload: StatusChangeIn) -> bool:
    """A cull to a licensed slaughterhouse with its (or the DVO's) reference."""
    return payload.cull_destination == "LICENSED_SLAUGHTERHOUSE" and bool(payload.removal_reference)


def _culled_alive(payload: StatusChangeIn) -> bool:
    """A cull with a price or a buyer, not the referenced slaughter: she leaves
    the farm alive to a buyer, whatever it is called."""
    return (
        payload.new_status == AnimalStatus.CULLED.value
        and (bool(payload.sale_price) or bool((payload.buyer_name or "").strip()))
        and not _referenced_slaughter(payload)
    )


async def _cull_rule(db: AsyncSession, animal: Animal, payload: StatusChangeIn, on: date) -> None:
    """Repair 5 (design 7): a cull never passes what a sale refuses. One with a
    price or a buyer is a live exit, refused like SOLD (the 45-day fence too).
    A plain one is refused while a disease test of hers is at the laboratory or
    due by that day, while a shed mate's case holds her, or while she is
    meat-only and slaughter is unlawful: she goes to a licensed slaughterhouse
    with its reference, and only while slaughter is lawful, or is recorded dead
    or put down. A test due later is no reason, and the 45-day fence alone
    refuses no plain cull. Her own bar or open case answered before
    (``_slaughter_exit_rule``)."""
    from ..services.bars import slaughter_lawful_refusal

    alive = _culled_alive(payload)
    referenced = _referenced_slaughter(payload)
    in_the_shed = animal.current_bucket == Bucket.QUARANTINE.value
    found = await live_exit_problem(db, animal, on, due_only=in_the_shed or not alive)
    code, mates = found if found is not None else (None, [])
    meat_only = await _meat_only_bar(db, animal)
    if code is None and meat_only is not None:
        code = await slaughter_lawful_refusal(
            db, animal, on, certified=bool(payload.removal_reference)
        )
    if code is not None and referenced:
        lawful = await slaughter_lawful_refusal(db, animal, on, certified=True)
        if lawful is None:
            return
        raise _slaughter_only_conflict(
            animal,
            f"{animal.tag_number} cannot go for slaughter now ({lawful.lower()}): slaughter is "
            "lawful only for a goat not pregnant, with no kid under 3 months, and 3 months old "
            "or more",
            bar=code,
            problem=lawful,
        )
    if code is not None:
        raise _slaughter_only_conflict(
            animal,
            f"{animal.tag_number} may not leave the farm alive now "
            f"({code.lower().replace('_', ' ')}): send her to a licensed slaughterhouse with its "
            "reference, or record her dead or put down",
            bar=code,
            problem="DESTINATION_REQUIRED",
            mates=mates,
        )
    if alive and in_the_shed and not await _meat_only_quarantine_sale(db, animal, payload, on):
        raise lifecycle_conflict(
            detail=(
                f"{animal.tag_number} is still in the 45-day quarantine protocol — "
                "complete or skip the protocol before selling"
            ),
            **(await _quarantine_sale_reason(db, animal)),
        )


def _fence_admits_cull(exit_bar: str | None, new_status: str) -> bool:
    """I15 ('the referenced CULLED or DEAD exit despite the restriction'): the
    movement-restriction fence admits the referenced cull to a licensed
    slaughterhouse of a slaughter-only goat only (a confirmed brucellosis or
    Johne's positive, a Johne's reactor, a CCPP carrier). Her only way off
    the farm alive is that cull, which the exit rule has already bound to
    the destination and the DVO's or slaughterhouse's reference.

    Repair 3: a goat whose brucellosis case is merely open
    (INVESTIGATION_OPEN) is no such goat. Her case can still close negative,
    and she can be put down on the vet's order (a death is no movement off
    the farm), so a recorded movement restriction or scheduled-disease
    suspicion (suspected PPR, FMD or goat pox) keeps her on the farm until
    its authorised clearance: a suspected notifiable disease is never carried
    alive to a slaughterhouse."""
    return (
        new_status == AnimalStatus.CULLED.value
        and exit_bar is not None
        and exit_bar != INVESTIGATION_OPEN_CODE
    )


async def _meat_only_quarantine_sale(
    db: AsyncSession, animal: Animal, payload: StatusChangeIn, on: date
) -> bool:
    """R35 (repair 1, IR13): a goat with the EGGS_AFTER_REDRENCH bar may be
    sold for meat out of QUARANTINE after her batch's day 45 (round C: the
    cohort's): never while slaughter is unlawful by her known facts, and with
    the vet's certificate (removal_reference) where her pregnancy or age is
    unknown (409 SLAUGHTER_ONLY with the problem). False when she is no such
    goat or it is not yet day 45 (the quarantine refusal follows).

    She is a live exit out of the ward, so she also waits for the brucellosis
    and Johne's tests (``_refuse_unfinished_tests``): her own, and those of a
    goat that shared the shed with her. Her own open case never reaches here:
    every live sale of hers is refused before (_slaughter_exit_rule)."""
    from ..models.helpers import QUARANTINE_RELEASE_DAY
    from ..models.quarantine_results import BAR_EGGS_AFTER_REDRENCH
    from ..services.bars import live_bars

    if animal.purchase_batch_id is None:
        return False
    bars = (await live_bars(db, animal.farm_id, [animal.id])).get(animal.id, [])
    if not any(bar.reason == BAR_EGGS_AFTER_REDRENCH for bar in bars):
        return False
    batch = await db.get(PurchaseBatch, animal.purchase_batch_id)
    if batch is None or on <= quarantine_step_due(batch, QUARANTINE_RELEASE_DAY):
        return False
    await _refuse_unfinished_tests(db, animal, on, bar=BAR_EGGS_AFTER_REDRENCH)
    await _refuse_unlawful_meat_sale(db, animal, payload, on, BAR_EGGS_AFTER_REDRENCH)
    return True


async def _change_status_mutation(
    payload: StatusChangeIn,
    animal_id: int,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: set[str],
) -> tuple[AnimalOut, tuple[str, str] | None]:
    """Apply a terminal herd-status transition and its cascade atomically.

    Returns the serialized animal plus, when a scheduled-disease mortality
    placed a movement restriction, the (text, dedupe key) pair for the
    post-commit alert fan-out — carried out of the mutation so an idempotent
    replay never re-alerts.
    """
    restriction_alert: tuple[str, str] | None = None
    if 1 <= animal_id <= MAX_INT32_ID and await departure_may_close_recurring_round(
        db, farm.id, animal_id
    ):
        # hfu-07: leaving the herd can close a recurring herd round, which
        # spawns its next occurrence. Like every transition that adds a duty,
        # take the manual-duty queue mutex before the animal lock (FARM ->
        # ANIMAL -> TASK). A departure no recurring round waits on never
        # queues behind a cadence sweep.
        await lock_manual_task_queue(db, farm)
    animal = await _get_animal(db, farm.id, animal_id, for_update=True)
    # Only an ACTIVE animal can change status — replaying a sale on an already-SOLD animal must not
    # book a second income transaction. The row lock makes two in-flight status changes serialize on
    # this check. 409: the animal's lifecycle state, not the request shape, refuses this.
    if animal.status != AnimalStatus.ACTIVE.value:
        raise lifecycle_conflict(
            detail=f"{animal.tag_number} is already {animal.status.lower()}.",
        )
    if await concerns_the_quarantine(db, farm.id, [animal.id]):
        # quarantine-v2 round B, repair 5 (IR36): every goat's row before the
        # ward's: her kids still on her milk move with her exit (below). A goat
        # born on the farm that never was in the shed waits for no quarantine
        # write, and holds none up.
        if animal.sex == "F":
            await db.execute(
                select(Animal.id)
                .where(
                    Animal.farm_id == farm.id,
                    Animal.dam_id == animal.id,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    Animal.current_bucket == Bucket.RECOVERY.value,
                )
                .order_by(Animal.id)
                .with_for_update()
            )
        await lock_quarantine(db, farm.id, animal.purchase_batch_id)
    status_date_for_bars = payload.date or today(farm.timezone)
    exit_bar = await _slaughter_exit_rule(db, animal, payload, status_date_for_bars)
    if (
        payload.new_status in SALE_CAPABLE_STATUSES
        and (animal.movement_restricted or animal.suspected_scheduled_disease)
        and not _fence_admits_cull(exit_bar, payload.new_status)
    ):
        raise lifecycle_conflict(
            detail=(
                "Sale/cull is blocked by an active movement restriction; "
                "record an authorised health clearance first"
            ),
            reason=MOVEMENT_RESTRICTED_REASON,
        )
    status_date = payload.date or today(farm.timezone)
    try:
        require_farm_not_future(status_date, farm, "status date")
        require_animal_event_chronology(animal, status_date, "Status change")
        await require_status_after_recorded_facts(db, animal, status_date)
        if payload.mortality_reported_at is not None:
            require_farm_not_future(payload.mortality_reported_at, farm, "mortality_reported_at")
            if payload.mortality_reported_at < status_date:
                raise ValueError("mortality_reported_at cannot predate the death date")
        if payload.authority_notified_at is not None:
            require_farm_not_future(payload.authority_notified_at, farm, "authority_notified_at")
            require_animal_event_chronology(
                animal, payload.authority_notified_at, "Authority notification"
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if payload.new_status in SALE_CAPABLE_STATUSES:
        withdrawal = (
            await db.execute(
                select(func.max(HealthEvent.withdrawal_until)).where(
                    HealthEvent.farm_id == farm.id,
                    HealthEvent.animal_id == animal.id,
                    HealthEvent.withdrawal_until >= status_date,
                    # hfu-09: a voided record holds nothing.
                    live_health_event(),
                )
            )
        ).scalar_one_or_none()
        if withdrawal is not None:
            raise lifecycle_conflict(
                detail=f"Sale/cull is blocked by medicine withdrawal through {withdrawal}",
                reason=WITHDRAWAL_REASON,
                params={"until": withdrawal.isoformat()},
            )
    status_note_advisories: list[str] = []
    if payload.new_status == AnimalStatus.CULLED.value and exit_bar is None:
        await _cull_rule(db, animal, payload, status_date_for_bars)
    if payload.new_status == AnimalStatus.SOLD.value:
        # Biosecurity fence: an animal still inside the 45-day quarantine
        # protocol (possibly incubating) must not enter the food chain. A
        # cull remains possible — destroying a sick quarantined animal is a
        # legitimate disease response. quarantine-v2 round B (R35): a goat
        # still passing worm eggs after the re-drench is sold for meat out of
        # quarantine once her batch's day 45 has passed (not pregnant, no kid
        # under 3 months, no hold or withdrawal: the fences above).
        if animal.current_bucket == Bucket.QUARANTINE.value and not (
            await _meat_only_quarantine_sale(db, animal, payload, status_date_for_bars)
        ):
            raise lifecycle_conflict(
                detail=(
                    f"{animal.tag_number} is still in the 45-day quarantine protocol — "
                    "complete or skip the protocol before selling"
                ),
                **(await _quarantine_sale_reason(db, animal)),
            )
        if animal.current_bucket != Bucket.QUARANTINE.value:
            # A released goat's disease tests hold her sale too (R45 (7): a
            # pool or a stored sample read after her release; repair 5: her
            # brucellosis blood, or a test asked because of a finding, a case
            # or a shed mate), and a meat-only goat is sold only while
            # slaughter is lawful, in any pen.
            await _refuse_unfinished_tests(db, animal, status_date_for_bars)
            meat_only = await _meat_only_bar(db, animal)
            if meat_only is not None:
                await _refuse_unlawful_meat_sale(
                    db, animal, payload, status_date_for_bars, meat_only
                )
        # Meat-sale window: a male kid below the SPEC's minimum sale age
        # cannot be liquidated as meat stock — regardless of bucket, so an
        # unweaned kid still riding in RECOVERY with its dam cannot slip the
        # gate (RT-C-2). Culling remains open (injury/illness), and the owner
        # can still record the exit through a cull with notes. The gate reads
        # the effective DOB (recorded or estimated). A male with neither has
        # no provable age at all: animals are not field-editable after
        # creation, so the sale itself carries the estimate — the payload's
        # estimated_dob is stamped onto the animal and the age floor runs
        # against it. Refusing without that remedy would brick every
        # legacy no-DOB male behind a cull.
        if animal.sex == "M":
            if animal.effective_dob is None:
                if payload.estimated_dob is None:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            f"{animal.tag_number} has no birth or estimated date — the "
                            "meat-sale age floor cannot be verified. Send estimated_dob "
                            "with the sale (or record a cull instead if the animal must "
                            "leave the herd now)"
                        ),
                    )
                try:
                    if (
                        animal.purchase_date is not None
                        and payload.estimated_dob > animal.purchase_date
                    ):
                        raise ValueError(
                            "Estimated birth date cannot follow the recorded purchase date"
                        )
                    await require_purchase_before_recorded_facts(
                        db, animal, payload.estimated_dob, field_name="Estimated birth date"
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from None
                animal.estimated_dob = payload.estimated_dob
            elif payload.estimated_dob is not None:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "estimated_dob is only for animals with no birth or estimated "
                        "date on record"
                    ),
                )
            age_months = animal.age_months_on(status_date)
            if age_months is not None and age_months < MEAT_SALE_AGE_MONTHS[0]:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"{animal.tag_number} is {age_months} months old — the meat-sale "
                        f"window opens at {MEAT_SALE_AGE_MONTHS[0]} months and "
                        f"{MEAT_SALE_WEIGHT_KG[0]:.0f} kg (record a cull instead if the "
                        "animal must leave the herd now)"
                    ),
                )
            if (
                payload.sale_weight_kg is not None
                and payload.sale_weight_kg < MEAT_SALE_WEIGHT_KG[0]
            ):
                # Soft weight window: the sale still proceeds — a light male
                # may legitimately leave the herd — but the advisory keeps
                # the below-window realization auditable.
                status_note_advisories.append(
                    "sold below the "
                    f"{MEAT_SALE_WEIGHT_KG[0]:.0f}–{MEAT_SALE_WEIGHT_KG[1]:.0f} kg market window"
                )
    # medicine-register (register CAL-BAKRID D, CAL-FMD): a meat sale or cull
    # within 60 days of a live FMD vaccine dose notes the carcass-blemish
    # caution, written first so the 255-character cut never drops it. A
    # warning, never a fence; without an FMD dose the notes are as before.
    fmd_advisory = ""
    if payload.new_status in SALE_CAPABLE_STATUSES:
        fmd_dose = await fmd_blemish_dose(db, farm.id, animal.id, status_date)
        if fmd_dose is not None:
            fmd_advisory = FMD_SALE_ADVISORY.format(
                dose=fmd_dose.isoformat(), until=fmd_caution_until(fmd_dose).isoformat()
            )
    animal.status = payload.new_status
    animal.status_date = status_date
    # Advisories join the operator's own narrative with the local "—" note
    # convention; the column is String(255), so the composition is truncated
    # like the other bounded note writers.
    # quarantine-v2 round B: the exit's destination (a licensed
    # slaughterhouse) and its reference (the DVO's or slaughterhouse's, or
    # the vet's order to put her down) are kept with the exit, written first
    # so the 255-character cut never drops them (the reference is at most
    # 200 characters).
    removal_note = "; ".join(
        part
        for part in (
            SLAUGHTERHOUSE_NOTE if payload.cull_destination else "",
            f"Reference: {payload.removal_reference}" if payload.removal_reference else "",
        )
        if part
    )
    animal.status_notes = (
        " — ".join(
            part
            for part in (
                removal_note,
                fmd_advisory,
                (payload.notes or "").strip(),
                *status_note_advisories,
            )
            if part
        )[:255]
        or None
    )
    if payload.new_status == AnimalStatus.DEAD.value:
        animal.mortality_cause = (payload.mortality_cause or "").strip() or None
        animal.mortality_cause_code = payload.mortality_cause_code
        animal.disposal_method = (payload.disposal_method or "").strip() or None
        animal.necropsy_done = payload.necropsy_done
        animal.necropsy_findings = (payload.necropsy_findings or "").strip() or None
        animal.mortality_reported_at = payload.mortality_reported_at
        if payload.suspected_scheduled_disease:
            place_movement_restriction(
                db,
                animal,
                disease_target=payload.suspected_disease or "",
                restriction_reason="Scheduled-disease suspicion recorded with mortality",
                action_reference=f"Mortality status change effective {status_date.isoformat()}",
                acted_by_id=user.id,
            )
            animal.authority_notified_at = payload.authority_notified_at
            # The tag and disease string are worker-enterable free text interpolated into an SMS
            # body: URL-ish tokens are neutralized at the emit site, before the tuple reaches
            # emit_alert. A tag that was nothing but a URL falls back to the animal id so the
            # regulatory SMS keeps an identity.
            tag_label = sms_safe_text(animal.tag_number) or f"#{animal.id}"
            disease_label = sms_safe_text(payload.suspected_disease) or "scheduled disease"
            restriction_alert = (
                f"Herdly: {tag_label} placed under movement restriction "
                f"(suspected {disease_label}).",
                f"movement-restriction:{animal.id}:{animal.restriction_version}",
            )
        try:
            await replan_dam_after_last_kid_death(db, farm, animal, status_date)
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "55P03":
                raise
            await db.rollback()
            raise lifecycle_conflict(
                detail="The dam's lifecycle is changing; retry the kid death update",
            ) from None
    # new_status is never ACTIVE here: clear the cull flag and stop the
    # animal's pending tasks (a dead/sold animal must not generate work).
    animal.cull_candidate = False

    # A sold/dead/culled doe cannot carry a pregnancy to term, and she can
    # never be scanned again either: resolve BOTH kinds of open service here
    # instead of leaving them on the kidding-due / ultrasound lists forever.
    #   CONFIRMED_PREGNANT → ABORTED   (record_kidding would reject her)
    #   PENDING            → UNASSESSED (record_ultrasound_result rejects her,
    #                                    so the row had no exit at all)
    # Lock order is canonical: the animal lock above → breeding rows here →
    # task locks inside mark_aborted / mark_unassessed /
    # skip_pending_tasks_for_animal → the open herd rounds' task locks
    # (leave_open_rounds) → the purchase batch and its duties.
    if animal.sex == "F":
        open_result = await db.execute(
            select(BreedingRecord)
            .where(
                BreedingRecord.farm_id == farm.id,
                BreedingRecord.doe_id == animal.id,
                BreedingRecord.outcome.in_(
                    [
                        BreedingOutcome.PENDING.value,
                        BreedingOutcome.CONFIRMED_PREGNANT.value,
                    ]
                ),
                ~select(KiddingRecord.id)
                .where(
                    KiddingRecord.farm_id == farm.id,
                    KiddingRecord.breeding_record_id == BreedingRecord.id,
                )
                .exists(),
            )
            .order_by(BreedingRecord.id)
            .with_for_update()
        )
        for br in open_result.scalars():
            if br.outcome == BreedingOutcome.PENDING.value:
                # Never scanned: there is no pregnancy to abort, only a
                # question nobody can answer any more. Closing it as
                # UNASSESSED asserts no scan result — the record is neither a
                # conception nor a failure to conceive.
                await mark_unassessed(db, br, closed_by_id=user.id)
                continue
            try:
                await mark_aborted(
                    db,
                    br,
                    loss_date=status_date,
                    loss_cause="ANIMAL_STATUS_CHANGE",
                    loss_notes=f"Pregnancy auto-resolved when doe was marked {payload.new_status}",
                    recorded_by_id=user.id,
                    # A terminal herd-status event must remain recordable even
                    # when a legacy confirmed pregnancy has already exceeded
                    # the biological gestation window. This narrowly scoped
                    # administrative close is never exposed by /abort.
                    allow_late_administrative_close=True,
                )
            except ValueError as exc:
                # The status request and its pregnancy resolution are one
                # atomic chronology: a backdated removal cannot silently
                # predate a later recorded pregnancy confirmation.
                await db.rollback()
                raise HTTPException(status_code=422, detail=str(exc)) from None
            if br.outcome == BreedingOutcome.ABORTED.value:
                # mark_aborted calls move_animal → RESTING, but move_animal
                # short-circuits on non-ACTIVE animals (she's already
                # SOLD/DEAD/CULLED at this point). Without an explicit
                # BucketMove the auto-abort would leave no marker on the
                # animal's profile trail. from == to reflects that the
                # doe's bucket did not change — only the pregnancy ended.
                db.add(
                    BucketMove(
                        animal_id=animal.id,
                        from_bucket=animal.current_bucket,
                        to_bucket=animal.current_bucket,
                        effective_date=status_date,
                        reason=f"Pregnancy auto-aborted — doe marked {payload.new_status.lower()}",
                        created_by_id=user.id,
                    )
                )

        # Move any of this doe's kids still in RECOVERY (i.e. still on her
        # lactating recipe) into their weaning bucket — otherwise they linger
        # in RECOVERY forever, keep drawing the lactating ration and never
        # get a fresh WEANING task since hers was just skipped.
        # Move-by-sex mirrors the natural weaning transition in
        # complete_task (WEANING).
        orphans_result = await db.execute(
            select(Animal)
            .where(
                Animal.farm_id == farm.id,
                Animal.dam_id == animal.id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.current_bucket == Bucket.RECOVERY.value,
                # A farm-born adult retains dam_id and can later return to
                # RECOVERY for her own litter. Only children that have never
                # genuinely left their birth RECOVERY cohort are dependants of
                # this retiring dam; history overrides are data corrections,
                # not evidence of weaning.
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
            .order_by(Animal.id)
            .with_for_update()
        )
        orphan_reason = f"Dam marked {payload.new_status.lower()} — early wean"
        for kid in orphans_result.scalars():
            target = Bucket.MALE_KIDS.value if kid.sex == "M" else Bucket.FEMALE_KIDS.value
            move_animal(
                db,
                kid,
                target,
                orphan_reason,
                created_by_id=user.id,
                context="weaning",
                reference_date=status_date,
            )

    # A litter's early-life checks are not the dam's duties (health-03): they
    # close only when this animal was the litter's last kid in the herd.
    await skip_litter_checks_without_survivors(db, farm, animal)
    await skip_pending_tasks_for_animal(db, farm.id, animal.id)
    # hfu-07: herd-level vaccination and deworming rounds carry no animal_id,
    # so the sweep above never reaches them. The animal leaves every open
    # round that still asks it for a dose (an exclusion attributed to this
    # user), and a round with nothing left to record closes, as the exclusion
    # route closes it. Round TASK locks follow this ANIMAL lock and come
    # before the purchase-batch row below: a batch-scoped dose holding a
    # round task inserts its event against that batch row.
    for finished in await leave_open_rounds(
        db,
        farm.id,
        animal.id,
        status=payload.new_status,
        departure_day=status_date,
        user=user,
    ):
        await complete_task(db, finished, user)
    if animal.purchase_batch_id is not None:
        # The batch's 45-day protocol duties carry no animal_id, so the sweep
        # above cannot reach them; once no animal of the batch is left in
        # quarantine (health-09: the others may have been taken out by an
        # owner's correction) they are stale work nobody can complete.
        # Autoflush is disabled, so this animal's new status must reach the
        # database before the "anyone left in quarantine?" check runs.
        await db.flush()
        await close_quarantine_protocol_if_unoccupied(db, farm.id, animal.purchase_batch_id)
    elif animal.dam_id is not None and animal.current_bucket == Bucket.QUARANTINE.value:
        # breeding-01: a kid born in quarantine keeps its dam's batch release
        # open (the release moves it on). If it was the last animal waiting
        # for that release, the release has nobody left to move.
        dam_batch_id = (
            await db.execute(
                select(Animal.purchase_batch_id).where(
                    Animal.farm_id == farm.id, Animal.id == animal.dam_id
                )
            )
        ).scalar_one_or_none()
        if dam_batch_id is not None:
            await db.flush()
            await close_quarantine_protocol_if_unoccupied(db, farm.id, dam_batch_id)
    # quarantine-v2 round B, repair 5: what her departure asks of the others (a
    # brucellosis reactor's shed mates tested again 30 days later, R40 (4)) and
    # takes off the duties that named her.
    await settle_for(db, farm, [animal.id], day=today(farm.timezone), actor_id=user.id)

    if payload.new_status in SALE_CAPABLE_STATUSES:
        # Sale weight is recorded at the ledger's gram-derived precision so
        # the persisted weight and any price derived from it cannot disagree
        # by a rounding step. (SOLD-only fields; the schema rejects them for
        # CULLED/DEAD, so the None default holds there.)
        sale_weight_kg = (
            Decimal(str(payload.sale_weight_kg)).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
            if payload.sale_weight_kg is not None
            else None
        )
        sale_price: Decimal | float | None = payload.sale_price
        if (
            sale_price is None
            and sale_weight_kg is not None
            and payload.sale_price_per_kg is not None
        ):
            # Market convention: price = live weight × ₹/kg, exact-paise via
            # the money helper (decimal multiplication of already-2dp inputs,
            # then ROUND_HALF_UP to the paise quantum).
            sale_price = money(sale_weight_kg * Decimal(str(payload.sale_price_per_kg)))
            if sale_price > 1_000_000_000:
                # Same ledger ceiling the explicit sale_price field carries
                # (NonNegativeMoneyFloat); without this a forged weight ×
                # rate would surface as the CHECK constraint's 500 instead
                # of a validation error.
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "The derived sale price (weight × ₹/kg) exceeds the "
                        "₹1,000,000,000 ledger cap"
                    ),
                )
        animal.sale_price = money(sale_price) if sale_price is not None else None
        animal.sale_weight_kg = sale_weight_kg
        animal.buyer_name = (payload.buyer_name or "").strip() or None
        # A SOLD/CULLED animal always lands in the ledger. When the price is
        # omitted the row books ₹0 and says so in plain text: the asset
        # leaving the herd must be countable from the finance views, never
        # silently invisible (the off-ledger-sale hole).
        sale_note = f"Sale of {animal.tag_number}"
        # float():g renders the persisted 2-dp weight without Decimal's
        # trailing-zero padding ("25.5", not "25.50").
        if sale_weight_kg is not None and payload.sale_price_per_kg is not None:
            sale_note += f" at {float(sale_weight_kg):g} kg @ ₹{payload.sale_price_per_kg:g}/kg"
        elif sale_weight_kg is not None:
            sale_note += f" at {float(sale_weight_kg):g} kg"
        if animal.buyer_name:
            sale_note += f" to {animal.buyer_name}"
        if sale_price is None:
            sale_note += " — no price recorded (₹0 booked)"
        db.add(
            Transaction(
                farm_id=farm.id,
                date=status_date,
                type=TransactionType.INCOME.value,
                category=TransactionCategory.ANIMAL_SALE.value,
                amount=money(sale_price) if sale_price is not None else money(0),
                related_animal_id=animal.id,
                notes=sale_note,
                created_by_id=user.id,
                source_type="ANIMAL_SALE",
                source_id=animal.id,
            )
        )
    # An animal leaving the herd ends its active insurance cover: without
    # this, a policy for sold/dead stock keeps nagging the dashboard expiry
    # card forever (the register has no edit path to close it by hand).
    await lapse_policies_for_animal(db, farm, animal)
    # The session deliberately disables autoflush. Persist every status fact
    # before the SQL-backed serializer recomputes the animal's facts,
    # otherwise an incorrect response would also be cached by durable
    # idempotency (same reasoning as animal creation).
    await db.flush()
    out = await _animal_out(db, animal, today(farm.timezone), farm.timezone, perms)
    return out, restriction_alert


@router.get("/{animal_id}/sale-check")
async def sale_check(
    animal_id: int,
    db: DbSession,
    farm: CurrentFarm,
    _perms: Annotated[set[str], Depends(require_perm("animals.status"))],
    on: Annotated[date | None, Query()] = None,
) -> AnimalSaleCheckOut:
    """medicine-register: the sale facts for a sale or cull on ``on`` (the
    farm's today when omitted), for the Change status dialog. The medicine
    withdrawal the fence refuses a sale through, and the latest live FMD
    vaccine dose in the 60 days before with the day its carcass-blemish
    caution ends (a warning only). These are sale-decision facts, as the
    sale's own refusal states them: an animals.status holder reads them
    without health.view, and no health record is listed."""
    if not 1 <= animal_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Animal not found")
    animal = await _get_animal(db, farm.id, animal_id)
    day = on or today(farm.timezone)
    fmd_dose = await fmd_blemish_dose(db, farm.id, animal.id, day)
    return AnimalSaleCheckOut(
        withdrawal_until=await sale_withdrawal_until(db, farm.id, animal.id, day),
        fmd_dose_date=fmd_dose,
        fmd_caution_until=fmd_caution_until(fmd_dose) if fmd_dose is not None else None,
    )


@router.post("/{animal_id}/status")
async def change_status(
    animal_id: int,
    payload: StatusChangeIn,
    response: Response,
    db: DbSession,
    farm: CurrentFarm,
    user: CurrentUser,
    perms: Annotated[set[str], Depends(require_perm("animals.status"))],
    idempotency_key: IdempotencyKey = None,
) -> AnimalOut:
    # The SOLD/CULLED branch books a ledger transaction, so a network-lost first response must be
    # recoverable — an optional Idempotency-Key replays it instead of answering a bare 400 "already
    # sold".
    restriction_alert: tuple[str, str] | None = None

    async def mutate() -> AnimalOut:
        nonlocal restriction_alert
        out, restriction_alert = await _change_status_mutation(
            payload, animal_id, db, farm, user, perms
        )
        if restriction_alert is not None:
            from ..services.notifications.outbox import enqueue_alert

            await enqueue_alert(db, farm.id, "MOVEMENT_RESTRICTION", *restriction_alert)
        return out

    result = await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/animals/{animal_id}/status",
        payload=payload,
        path_identity={"animal_id": animal_id},
        success_status=200,
        response_type=AnimalOut,
        mutate=mutate,
    )
    if restriction_alert is not None:
        # Alert hook: a scheduled-disease restriction is the same-day regulatory signal the owner
        # opted into. Best-effort, own session — the committed mortality write must not fail on it.
        # Only a fresh mutation carries a fan-out; a replayed response never re-alerts (same
        # contract as /api/health/events).
        from ..services.notifications import emit_alert

        await emit_alert(farm.id, "MOVEMENT_RESTRICTION", *restriction_alert)
    return result
