"""Breeding: records list/detail, add breeding, ultrasound result (pregnant,
not pregnant, or not sure and check again), recheck, abort, and a pregnancy
from an off-farm or unrecorded service (breeding-01)."""

import logging
from datetime import date, timedelta
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import Animal, AnimalStatus, BreedingOutcome, BreedingRecord, Farm
from ..models.species import GOAT_PROFILE
from ..schemas.animals import AnimalStatusStr, BucketStr
from ..schemas.breeding import (
    BreedingCandidateAvailabilityOut,
    BreedingCandidateListOut,
    BreedingCandidateOut,
    BreedingCreateIn,
    BreedingListOut,
    BreedingRecordOut,
    PregnancyLossIn,
    RecheckIn,
    UltrasoundIn,
    UnrecordedServicePregnancyIn,
)
from ..schemas.common import (
    AWAITS_QUARANTINE_RELEASE_REASON,
    COMMON_ERROR_RESPONSES,
    MAX_INT32_ID,
    MAX_PAGE_OFFSET,
    PostgresText,
    lifecycle_conflict,
)
from ..services import (
    BreedingChronologyError,
    IdempotencyKey,
    LitterSizeError,
    RecheckDateError,
    breeding_candidate_counts,
    breeding_candidate_page,
    breeding_weights_as_of,
    create_breeding_record,
    departed_sire_hold_placed_after,
    doe_has_open_breeding,
    execute_idempotent,
    is_breeding_candidate,
    is_buck_breeding_candidate,
    mark_aborted,
    record_ultrasound_result,
    record_unrecorded_service_pregnancy,
    require_farm_not_future,
    schedule_recheck,
    sire_in_herd_on,
)
from ..services.animals import AwaitsQuarantineReleaseError
from ..utils import today
from ._shared import breeding_out

router = APIRouter(prefix="/api/breeding", tags=["breeding"], responses=COMMON_ERROR_RESPONSES)

logger = logging.getLogger(__name__)

NOT_FOUND = "Breeding record not found"

# 400 from POST /api/breeding (breeding-02): the service is dated on or after
# the day its buck left the herd. frontend/src/lib/server-error-phrases.ts
# (SIRE_LEFT_HERD_PATTERN) matches this shape to show it in the worker's
# language, so change both together.
SIRE_LEFT_HERD_DETAIL = (
    "{tag} left the herd on {date} — only services dated before that can be recorded"
)

# 403 from POST /api/breeding/unrecorded-service (breeding-01): a manager may
# record a pregnancy only for a doe bought in kid, served before her recorded
# purchase date. A service after it, or on a doe with no purchase date, is an
# on-farm mating the herd-sire gates never saw, and naming a herd buck writes
# lineage; both are the owner's decision.
UNRECORDED_SERVICE_OWNER_ONLY_DETAIL = (
    "Only the farm owner can record this pregnancy: a manager can record one only for "
    "a doe bought already pregnant (a service before her purchase date) and with no "
    "herd buck named"
)

# History and candidate identities are independently paginated. The history
# response carries only bounded aggregate availability for managers.
BREEDING_HISTORY_DEFAULT_LIMIT = 100
BREEDING_HISTORY_MAX_LIMIT = 200
BREEDING_CANDIDATE_DEFAULT_LIMIT = 50
BREEDING_CANDIDATE_MAX_LIMIT = 100


# breeding_out lives in `._shared`.


async def _get_breeding_record(
    db: AsyncSession, farm: Farm, record_id: int, *, for_update: bool = False
) -> BreedingRecord:
    """Farm-scoped fetch with v1's `_bad_id` guard: a huge forged id must 404,
    never 500 (integer bindings overflow the int4 PK far below Python's
    unbounded int)."""
    if not 1 <= record_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    stmt = (
        select(BreedingRecord)
        .options(
            selectinload(BreedingRecord.doe),
            selectinload(BreedingRecord.buck),
            selectinload(BreedingRecord.kidding_record),
        )
        .where(BreedingRecord.id == record_id, BreedingRecord.farm_id == farm.id)
    )
    if for_update:
        # SELECT ... FOR UPDATE: concurrent ultrasound/abort/kidding calls
        # serialize on the row — the loser re-reads the committed outcome and
        # fails its state check instead of double-applying the side effects
        # (follow-up tasks, bucket moves) a second time. Same pattern as
        # api/tasks.py's _get_task.
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    br = result.scalar_one_or_none()
    if br is None or br.farm_id != farm.id:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return br


async def _lock_doe_then_breeding_record(
    db: AsyncSession, farm: Farm, record_id: int
) -> BreedingRecord:
    """Fetch the record under locks in the canonical order: ANIMAL first,
    then the breeding row (task locks come later, inside the services).
    change_status locks animal → (breeding) → tasks; taking the same order
    here is what keeps ultrasound/abort/kidding from deadlocking against a
    concurrent sale/death of the doe."""
    # Scalar pre-check only: loading the ORM row here would poison the
    # identity map with pre-lock state, and the locked fetch below must be
    # the first ORM load so its attributes come from the post-lock read.
    if not 1 <= record_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    row = (
        await db.execute(
            select(BreedingRecord.doe_id, BreedingRecord.farm_id).where(
                BreedingRecord.id == record_id,
                BreedingRecord.farm_id == farm.id,
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    await db.execute(
        select(Animal.id)
        .where(Animal.id == row.doe_id, Animal.farm_id == farm.id)
        .with_for_update()
    )
    return await _get_breeding_record(db, farm, record_id, for_update=True)


@router.get("")
async def breeding_list(
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("breeding.view"))],
    limit: Annotated[int, Query(ge=1, le=BREEDING_HISTORY_MAX_LIMIT)] = (
        BREEDING_HISTORY_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> BreedingListOut:
    where = BreedingRecord.farm_id == farm.id
    total = (
        await db.execute(select(func.count()).select_from(BreedingRecord).where(where))
    ).scalar_one()
    records_result = await db.execute(
        select(BreedingRecord)
        .options(
            selectinload(BreedingRecord.doe),
            selectinload(BreedingRecord.buck),
            selectinload(BreedingRecord.kidding_record),
        )
        .where(where)
        .order_by(BreedingRecord.breeding_date.desc(), BreedingRecord.id.desc())
        .offset(offset)
        .limit(limit)
    )
    availability = None
    if "breeding.manage" in perms:
        eligible_doe_count, eligible_buck_count = await breeding_candidate_counts(db, farm)
        availability = BreedingCandidateAvailabilityOut(
            eligible_doe_count=eligible_doe_count,
            eligible_buck_count=eligible_buck_count,
        )
    return BreedingListOut(
        records=[breeding_out(br) for br in records_result.scalars()],
        candidate_availability=availability,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/candidates")
async def breeding_candidates(
    db: DbSession,
    farm: CurrentFarm,
    _perms: Annotated[set[str], Depends(require_perm("breeding.manage"))],
    kind: Literal["doe", "buck", "pregnancy_record", "herd_sire_of_record"],
    q: Annotated[PostgresText | None, Query(max_length=60)] = None,
    limit: Annotated[int, Query(ge=1, le=BREEDING_CANDIDATE_MAX_LIMIT)] = (
        BREEDING_CANDIDATE_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    as_of: Annotated[date | None, Query()] = None,
) -> BreedingCandidateListOut:
    """Search a bounded page of animals eligible for the breeding form.

    This domain-scoped summary deliberately does not grant access to the full
    animal register. Eligibility, literal search, count, and pagination are
    evaluated in SQL; each selected row carries only its latest weight scalar.

    ``as_of`` is the service date being entered (default: the farm's today).
    Age and weight are judged on it for both kinds, and a buck's herd status
    and holds too, so a buck sold, culled or dead after that date is listed
    with ``departed_on``. A doe must still be in the herd now.
    The date is bounded to the last maximum-gestation window, which stops
    arbitrary historical scans.

    ``kind=pregnancy_record`` (breeding-01) lists the does a pregnancy from an
    off-farm or unrecorded service can be recorded for: live does with no open
    service or pregnancy in QUARANTINE (of a purchase batch), FOUNDATION,
    FEMALE_KIDS, RESTING or BREEDING, with no age or weight gate.

    ``kind=herd_sire_of_record`` (breeding-fu-01) lists the males the owner
    can name as the sire of such a pregnancy, ``as_of`` its estimated service
    date: every male born before it and in the herd on it (ACTIVE, or sold,
    culled or dead strictly after it), in any pen, with no age, weight or
    hold gate. Each row carries its ``status`` and ``departed_on``.
    """
    farm_today = today(farm.timezone)
    if as_of is not None:
        earliest = farm_today - timedelta(days=GOAT_PROFILE.max_gestation_days)
        if as_of > farm_today:
            raise HTTPException(
                status_code=422, detail="as_of cannot be in the future for this farm"
            )
        if as_of < earliest:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"as_of cannot be more than {GOAT_PROFILE.max_gestation_days} days "
                    "before the farm's today"
                ),
            )
    reference_date = as_of or farm_today
    page, total = await breeding_candidate_page(
        db,
        farm,
        kind,
        q=q,
        limit=limit,
        offset=offset,
        reference_date=reference_date,
    )
    return BreedingCandidateListOut(
        candidates=[
            BreedingCandidateOut(
                id=animal.id,
                tag_number=animal.tag_number,
                name=animal.name,
                age_months=animal.age_months_on(reference_date),
                latest_weight_kg=latest_weight_kg,
                cull_candidate=animal.cull_candidate,
                departed_on=(
                    animal.status_date if animal.status != AnimalStatus.ACTIVE.value else None
                ),
                purchase_date=animal.purchase_date,
                # CHECK-constrained to the Bucket vocabulary (ck_animals_current_bucket).
                current_bucket=cast(BucketStr, animal.current_bucket),
                # CHECK-constrained to the status vocabulary (ck_animals_status).
                status=cast(AnimalStatusStr, animal.status),
                effective_dob=animal.effective_dob,
            )
            for animal, latest_weight_kg in page
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{record_id}")
async def get_breeding_record(
    record_id: int,
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("breeding.view"))],
) -> BreedingRecordOut:
    return breeding_out(await _get_breeding_record(db, farm, record_id))


@router.post("", status_code=201)
async def create_breeding(
    payload: BreedingCreateIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("breeding.manage"))],
    idempotency_key: IdempotencyKey = None,
) -> BreedingRecordOut:
    try:
        require_farm_not_future(payload.breeding_date, farm, "breeding_date")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    # Ids above the int4 PK ceiling cannot exist — 404, never an asyncpg
    # int32 DataError (500). Both this and the farm-not-future check above
    # are deterministic input-shape checks, so they run before the
    # idempotency claim; everything state-dependent below lives inside
    # mutate() so a replay never re-evaluates (or re-fails) it.
    if payload.doe_id > MAX_INT32_ID or (
        payload.buck_id is not None and payload.buck_id > MAX_INT32_ID
    ):
        raise HTTPException(status_code=404, detail="Doe or buck not found")

    async def mutate() -> BreedingRecordOut:
        # The doe row is locked FOR UPDATE: a concurrent sale/death must
        # serialize against the breeding — the loser re-reads the committed
        # status and fails the eligibility check below instead of leaving an
        # open PENDING breeding on a non-ACTIVE doe.
        participant_ids = {payload.doe_id}
        if payload.buck_id is not None:
            participant_ids.add(payload.buck_id)
        candidate_ids = sorted(participant_ids)
        locked_ids = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.farm_id == farm.id, Animal.id.in_(candidate_ids))
                    .order_by(Animal.id)
                    .with_for_update()
                )
            ).scalars()
        )
        if locked_ids != candidate_ids:
            raise HTTPException(status_code=404, detail="Doe or buck not found")

        # Load only scalar animal rows after both are locked in canonical order.
        # Eligibility history is represented by bounded SQL facts below, so a
        # long-lived animal cannot amplify a breeding write through its lifetime
        # weight or breeding collections.
        animals = list(
            (
                await db.execute(
                    select(Animal).where(Animal.farm_id == farm.id, Animal.id.in_(candidate_ids))
                )
            ).scalars()
        )
        animals_by_id = {animal.id: animal for animal in animals}
        doe = animals_by_id[payload.doe_id]
        buck = animals_by_id.get(payload.buck_id) if payload.buck_id is not None else None
        weights = await breeding_weights_as_of(db, candidate_ids, payload.breeding_date)
        has_open_breeding = await doe_has_open_breeding(db, farm.id, doe.id)
        if (
            buck is not None
            and buck.sex == "M"
            and buck.status_date is not None
            and not sire_in_herd_on(buck, payload.breeding_date)
        ):
            # breeding-02: a buck's herd status is judged on the service date.
            # Name the date he left instead of the generic refusal, so a late
            # entry is corrected to its true date or its true sire.
            raise HTTPException(
                status_code=400,
                detail=SIRE_LEFT_HERD_DETAIL.format(
                    tag=buck.tag_number, date=buck.status_date.isoformat()
                ),
            )
        # Same eligibility rules as v1's doe/buck pickers — a forged request
        # cannot breed a male, a sold doe, or an already-pregnant doe. Targeted
        # one-doe check: no full candidate-set build per create. Natural service
        # validates the sire the same way (herd status and holds as of the
        # service date); an AI service has no herd sire.
        sire_eligible = (
            is_buck_breeding_candidate(
                buck,
                latest_weight_kg=weights.get(buck.id),
                reference_date=payload.breeding_date,
                hold_placed_after_reference=await departed_sire_hold_placed_after(
                    db, farm, buck, payload.breeding_date
                ),
            )
            if buck is not None
            else payload.method in ("AI", "AI_SEXED")
        )
        if (
            not is_breeding_candidate(
                doe,
                latest_weight_kg=weights.get(doe.id),
                has_open_breeding=has_open_breeding,
                reference_date=payload.breeding_date,
            )
            or not sire_eligible
        ):
            raise HTTPException(
                status_code=400,
                detail="Doe or buck is not eligible for breeding",
            )
        doe_tag = doe.tag_number  # capture pre-rollback: rollback expires ORM attrs
        try:
            br = await create_breeding_record(
                db,
                farm,
                doe,
                buck,
                payload.breeding_date,
                created_by_id=user.id,
                doe_latest_weight_kg=weights.get(doe.id),
                has_open_breeding=has_open_breeding,
                method=payload.method,
                semen_sire_name=payload.semen_sire_name,
                actor_is_owner=user.id == farm.owner_id,
            )
            br_id = br.id
        except BreedingChronologyError as exc:
            # A service dated before a participant's recorded birth/purchase is a deterministic
            # chronology fact about the request — 422 like every other chronology fence, not a raced
            # lifecycle conflict.
            await db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except ValueError as exc:
            # Lifecycle/biology conflict (unresolved breeding, VWP, inbreeding
            # fence, species protocol) — raced or forged request.
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        except IntegrityError:
            # A concurrent create raced the pre-check into the
            # uq_breeding_open_pregnancy partial UNIQUE (one PENDING per doe).
            await db.rollback()
            raise lifecycle_conflict(
                detail=f"{doe_tag} already has an unresolved breeding/pregnancy",
            ) from None
        # Re-fetch with eager loads: the fresh row has no relationships loaded, and
        # async sessions forbid the lazy load a response build would trigger.
        refreshed = await db.execute(
            select(BreedingRecord)
            .options(
                selectinload(BreedingRecord.doe),
                selectinload(BreedingRecord.buck),
                selectinload(BreedingRecord.kidding_record),
            )
            .where(BreedingRecord.id == br_id)
        )
        return breeding_out(refreshed.scalar_one())

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/breeding",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=BreedingRecordOut,
        mutate=mutate,
    )


@router.post("/unrecorded-service", status_code=201)
async def record_unrecorded_service(
    payload: UnrecordedServicePregnancyIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("breeding.manage"))],
    idempotency_key: IdempotencyKey = None,
) -> BreedingRecordOut:
    """Record a pregnancy from an off-farm or unrecorded service (breeding-01).

    A doe bought already in kid at the market, covered by the seller's or a
    neighbour's buck, or (owner only) found pregnant by a herd buck when an
    existing herd is onboarded. A named herd buck must have been in the herd
    on the estimated service date (409 otherwise, breeding-fu-01); the
    owner's picker lists him with ``kind=herd_sire_of_record``. The record
    starts CONFIRMED_PREGNANT on ``confirmed_on`` from the estimated service
    date, with the pre-kidding duties none of which is dated in the past;
    outside quarantine the doe moves at once to the pregnancy bucket of her
    gestation day.

    A manager (breeding.manage) may record it for a doe bought in kid: an
    estimate before her recorded purchase date, with no herd buck named.
    Anything else is the owner's decision (403) and is logged.
    """
    try:
        require_farm_not_future(payload.estimated_service_date, farm, "estimated_service_date")
        require_farm_not_future(payload.confirmed_on, farm, "confirmed_on")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if payload.doe_id > MAX_INT32_ID or (
        payload.buck_id is not None and payload.buck_id > MAX_INT32_ID
    ):
        raise HTTPException(status_code=404, detail="Doe or buck not found")

    async def mutate() -> BreedingRecordOut:
        # Doe (and buck) rows locked FOR UPDATE in ascending id order, like
        # POST /api/breeding: a concurrent sale, death or second record of
        # this doe serializes here and re-reads the committed state below.
        participant_ids = {payload.doe_id}
        if payload.buck_id is not None:
            participant_ids.add(payload.buck_id)
        candidate_ids = sorted(participant_ids)
        locked_ids = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.farm_id == farm.id, Animal.id.in_(candidate_ids))
                    .order_by(Animal.id)
                    .with_for_update()
                )
            ).scalars()
        )
        if locked_ids != candidate_ids:
            raise HTTPException(status_code=404, detail="Doe or buck not found")
        animals = {
            animal.id: animal
            for animal in (
                await db.execute(
                    select(Animal).where(Animal.farm_id == farm.id, Animal.id.in_(candidate_ids))
                )
            ).scalars()
        }
        doe = animals[payload.doe_id]
        buck = animals.get(payload.buck_id) if payload.buck_id is not None else None
        is_owner = user.id == farm.owner_id
        bought_in_kid = (
            doe.purchase_date is not None and payload.estimated_service_date < doe.purchase_date
        )
        owner_decision = buck is not None or not bought_in_kid
        if owner_decision and not is_owner:
            raise HTTPException(status_code=403, detail=UNRECORDED_SERVICE_OWNER_ONLY_DETAIL)
        doe_tag = doe.tag_number  # capture pre-rollback: rollback expires ORM attrs
        try:
            br = await record_unrecorded_service_pregnancy(
                db,
                farm,
                doe,
                buck,
                estimated_service_date=payload.estimated_service_date,
                confirmed_on=payload.confirmed_on,
                recorded_on=today(farm.timezone),
                kid_count=payload.kid_count,
                external_sire_note=payload.external_sire_note,
                external_sire_breed=payload.external_sire_breed,
                has_open_breeding=await doe_has_open_breeding(db, farm.id, doe.id),
                created_by_id=user.id,
            )
            br_id = br.id
        except (BreedingChronologyError, LitterSizeError) as exc:
            # Deterministic facts about the request's own dates and counts.
            await db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except AwaitsQuarantineReleaseError as exc:
            # breeding-fu-02: she kidded in her quarantine; a new pregnancy is
            # recorded after her batch's release.
            await db.rollback()
            raise lifecycle_conflict(
                detail=str(exc), reason=AWAITS_QUARANTINE_RELEASE_REASON
            ) from None
        except ValueError as exc:
            # The doe's lifecycle state (not a doe, not in the herd, wrong
            # bucket, an open pregnancy, her latest reproductive event).
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        except IntegrityError:
            await db.rollback()
            raise lifecycle_conflict(
                detail=f"{doe_tag} already has an unresolved breeding/pregnancy",
            ) from None
        if owner_decision:
            # Like the cull-rule override: an owner-only record that bypassed
            # the herd-sire gates leaves an auditable trail of who made it.
            logger.warning(
                "Unrecorded-service pregnancy: owner %s recorded a %s pregnancy for doe %s "
                "(farm %s) from an estimated service on %s%s",
                user.id,
                "herd-buck" if buck is not None else "post-purchase off-farm",
                doe_tag,
                farm.id,
                payload.estimated_service_date.isoformat(),
                f" by buck {buck.tag_number}" if buck is not None else "",
            )
        refreshed = await db.execute(
            select(BreedingRecord)
            .options(
                selectinload(BreedingRecord.doe),
                selectinload(BreedingRecord.buck),
                selectinload(BreedingRecord.kidding_record),
            )
            .where(BreedingRecord.id == br_id)
        )
        return breeding_out(refreshed.scalar_one())

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/breeding/unrecorded-service",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=BreedingRecordOut,
        mutate=mutate,
    )


@router.post("/{record_id}/ultrasound")
async def submit_ultrasound(
    record_id: int,
    payload: UltrasoundIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("breeding.manage"))],
) -> BreedingRecordOut:
    """Record a pregnancy check's answer.

    PREGNANT and NOT_PREGNANT (or the legacy ``pregnant`` boolean) close the
    service as before. INCONCLUSIVE ("not sure — check again", breeding-04)
    keeps it open and plans the next check exactly like POST
    /api/breeding/{id}/recheck: the current check duty closes, a new one is
    due on ``recheck_on`` (default 14 days after the scan, never after day 60
    from the service) and an audit row is written.
    """
    br = await _lock_doe_then_breeding_record(db, farm, record_id)
    _require_open_for_scan(br)
    result_date = payload.date or today(farm.timezone)
    try:
        require_farm_not_future(result_date, farm, "ultrasound date")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if payload.scan_result == "INCONCLUSIVE":
        await _schedule_recheck_or_raise(
            db,
            br,
            scan_date=result_date,
            recheck_on=payload.recheck_on,
            reason=None,
            actor_id=user.id,
        )
        await db.commit()
        return breeding_out(br)
    # UltrasoundIn rejects kid_count for a non-pregnant result before any
    # record or task state can be mutated.
    try:
        await record_ultrasound_result(
            db,
            br,
            payload.scan_result == "PREGNANT",
            payload.kid_count,
            # Legacy clients may omit the date, but every newly submitted
            # result must retain an auditable farm-local observation date.
            result_date=result_date,
            created_by_id=user.id,
        )
    except LitterSizeError as exc:
        # Detected fetuses above the farm species' biological cap is an input
        # error (422), not a raced lifecycle state — same mapping as kidding.
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError as exc:
        # Defence in depth: change_status now closes a departing doe's PENDING
        # service as UNASSESSED (caught above), so the service's own ACTIVE
        # guard only fires for a row written outside that path.
        await db.rollback()
        raise lifecycle_conflict(detail=str(exc)) from None
    await db.commit()
    return breeding_out(br)


def _require_open_for_scan(br: BreedingRecord) -> None:
    """409 unless the service still waits for its pregnancy check.

    Re-checked under the row lock, so a raced double submit serializes: the
    loser re-reads the committed outcome and lands here.
    """
    if br.outcome == BreedingOutcome.UNASSESSED.value:
        # The doe left the herd before her check, so the sale/death closed
        # this service as unassessable. Name the real reason instead of
        # claiming a result that was never recorded.
        raise lifecycle_conflict(
            detail=(
                f"{br.doe.tag_number} is {br.doe.status.lower()} — "
                "cannot record an ultrasound result"
            ),
        )
    if br.outcome != BreedingOutcome.PENDING.value:
        # Result already recorded — no replays (the service would no-op anyway).
        raise lifecycle_conflict(detail="Ultrasound result already recorded")


async def _schedule_recheck_or_raise(
    db: AsyncSession,
    br: BreedingRecord,
    *,
    scan_date: date,
    recheck_on: date | None,
    reason: str | None,
    actor_id: int,
) -> None:
    try:
        await schedule_recheck(
            db,
            br,
            scan_date=scan_date,
            recheck_on=recheck_on,
            reason=reason,
            actor_id=actor_id,
        )
    except RecheckDateError as exc:
        # The request's own dates outside the recheck window.
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError as exc:
        # The record's state: a doe that left the herd, or a replayed or
        # out-of-order "not sure" for a scan already answered.
        await db.rollback()
        raise lifecycle_conflict(detail=str(exc)) from None


@router.post("/{record_id}/recheck")
async def schedule_pregnancy_recheck(
    record_id: int,
    payload: RecheckIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("breeding.manage"))],
) -> BreedingRecordOut:
    """A pregnancy check that could not tell: check again later (breeding-04).

    For a service still waiting for its check (PENDING). The current
    pregnancy-check duty closes DONE, a new one is due on ``recheck_on``
    (default 14 days after the scan ``date``, never after day 60 from the
    service), the planned check date moves to it, and a RECHECK_SCHEDULED
    audit row keeps the date it replaced and the reason. The service stays
    PENDING: nothing counts as a failed service and the doe stays where she
    is. 409 for a service already answered, a doe no longer in the herd, or a
    scan date not after the last recheck's; 422 for dates outside the window:
    a scan before the first planned check (day 32, which is itself the next
    look) or from day 60, or a check-again day not after the scan or past
    day 60.
    """
    br = await _lock_doe_then_breeding_record(db, farm, record_id)
    _require_open_for_scan(br)
    scan_date = payload.date or today(farm.timezone)
    try:
        require_farm_not_future(scan_date, farm, "scan date")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await _schedule_recheck_or_raise(
        db,
        br,
        scan_date=scan_date,
        recheck_on=payload.recheck_on,
        reason=payload.reason,
        actor_id=user.id,
    )
    await db.commit()
    return breeding_out(br)


@router.post("/{record_id}/abort")
async def abort_pregnancy(
    record_id: int,
    payload: PregnancyLossIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("breeding.manage"))],
) -> BreedingRecordOut:
    br = await _lock_doe_then_breeding_record(db, farm, record_id)
    if br.outcome != BreedingOutcome.CONFIRMED_PREGNANT.value or br.kidding_record is not None:
        # mark_aborted no-ops here — surface the rejection, never a fake success.
        # Re-checked under the row lock: a raced double-abort (or a kidding
        # that committed while we waited) re-reads and lands here.
        raise lifecycle_conflict(
            detail="Only a confirmed pregnancy without a kidding record can be aborted",
        )
    try:
        require_farm_not_future(payload.loss_date, farm, "pregnancy loss date")
        await mark_aborted(
            db,
            br,
            loss_date=payload.loss_date,
            loss_cause=payload.cause,
            loss_notes=payload.notes,
            recorded_by_id=user.id,
        )
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await db.commit()
    return breeding_out(br)
