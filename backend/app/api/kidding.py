"""Kidding: upcoming/overdue due list, history, every pregnancy awaiting its
kidding (the page's picker), one pregnancy for a deep link, record a kidding."""

from datetime import timedelta
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import (
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    KiddingRecord,
    KidEntry,
)
from ..models.species import GOAT_PROFILE
from ..schemas.breeding import BreedingRecordOut
from ..schemas.common import (
    COMMON_ERROR_RESPONSES,
    MAX_INT32_ID,
    MAX_PAGE_OFFSET,
    PostgresText,
    lifecycle_conflict,
)
from ..schemas.kidding import (
    CoccidiosisConfirmationIn,
    DamVaccineStatusStr,
    KiddingCreateIn,
    KiddingEaseStr,
    KiddingListOut,
    KiddingPregnancyListOut,
    KiddingRecordOut,
    KidEntryOut,
)
from ..services import (
    TAG_RESERVED_DETAIL,
    IdempotencyKey,
    InputShapeError,
    KidSpec,
    execute_idempotent,
    is_reserved_batch_tag,
    record_kidding,
    require_farm_not_future,
    set_litter_coccidiosis,
)
from ..services.quarantine_settle import concerns_the_quarantine, settle_quarantine
from ..services.quarantine_steps import lock_quarantine
from ..utils import today
from ._shared import breeding_out, unique_constraint_name

router = APIRouter(prefix="/api/kidding", tags=["kidding"], responses=COMMON_ERROR_RESPONSES)

NOT_FOUND = "Breeding record not found"
ALREADY_KIDDED = "This pregnancy already has a kidding record"
DUE_DEFAULT_LIMIT = 30
DUE_MAX_LIMIT = 100
# The picker's search box: a doe's tag or name (breeding candidates' bound).
PREGNANCY_SEARCH_MAX_LENGTH = 60


def _awaiting_kidding(farm_id: int) -> Select[tuple[BreedingRecord]]:
    """Confirmed pregnancies still waiting for their kidding.

    The due queues, the picker (ui-bug-08) and the deep link share this one
    definition, so every pregnancy the picker lists opens through
    GET /pregnancies/{id}, and the queues and the picker never disagree.
    """
    return (
        select(BreedingRecord)
        .join(Animal, BreedingRecord.doe_id == Animal.id)
        .outerjoin(
            KiddingRecord,
            KiddingRecord.breeding_record_id == BreedingRecord.id,
        )
        .where(
            BreedingRecord.farm_id == farm_id,
            BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
            BreedingRecord.expected_kidding_date.is_not(None),
            # Defensive: a sold/dead doe's pregnancy is auto-resolved on the
            # status change, but legacy phantom rows must never list here.
            Animal.status == AnimalStatus.ACTIVE.value,
            KiddingRecord.id.is_(None),
        )
    )


# The out-builder reads the doe, buck and kidding record: async sessions
# forbid implicit lazy loads.
_PREGNANCY_LOADS = (
    selectinload(BreedingRecord.doe),
    selectinload(BreedingRecord.buck),
    selectinload(BreedingRecord.kidding_record),
)


def _kidding_out(record: KiddingRecord) -> KiddingRecordOut:
    """Response model for a record whose kids/doe were eager-loaded (async
    sessions forbid implicit lazy loads)."""
    # KiddingRecord.ease is Mapped[str], pinned to the KiddingEase vocabulary
    # (= KiddingEaseStr's members) by ck_kidding_records_ease; the cast only
    # narrows the proven-enum str to the wire Literal.
    return KiddingRecordOut(
        id=record.id,
        doe_id=record.doe_id,
        date=record.date,
        breeding_record_id=record.breeding_record_id,
        ease=cast(KiddingEaseStr, record.ease),
        parity=record.parity,
        placenta_passed=record.placenta_passed,
        mastitis_suspected=record.mastitis_suspected,
        notes=record.notes,
        created_at=record.created_at,
        dam_et_status=cast(DamVaccineStatusStr | None, record.dam_et_status),
        dam_tt_status=cast(DamVaccineStatusStr | None, record.dam_tt_status),
        coccidiosis_confirmed_on=record.coccidiosis_confirmed_on,
        kids=[KidEntryOut.model_validate(kid) for kid in record.kids],
        doe_tag=record.doe.tag_number,
    )


@router.get("")
async def kidding_list(
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("kidding.view"))],
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    upcoming_limit: Annotated[int, Query(ge=1, le=DUE_MAX_LIMIT)] = DUE_DEFAULT_LIMIT,
    upcoming_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
    overdue_limit: Annotated[int, Query(ge=1, le=DUE_MAX_LIMIT)] = DUE_DEFAULT_LIMIT,
    overdue_offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> KiddingListOut:
    now = today(farm.timezone)
    horizon = now + timedelta(days=30)

    async def due_page(
        *date_predicates: ColumnElement[bool], page_limit: int, page_offset: int
    ) -> tuple[list[BreedingRecord], int]:
        joins = _awaiting_kidding(farm.id).where(*date_predicates)
        total = (await db.execute(select(func.count()).select_from(joins.subquery()))).scalar_one()
        rows = await db.execute(
            joins.options(*_PREGNANCY_LOADS)
            .order_by(BreedingRecord.expected_kidding_date, BreedingRecord.id)
            .offset(page_offset)
            .limit(page_limit)
        )
        return list(rows.scalars()), int(total)

    # Overdue pregnancies are not "upcoming" — each is an independent,
    # bounded SQL page rather than a Python slice of the farm's full history.
    upcoming, upcoming_total = await due_page(
        BreedingRecord.expected_kidding_date >= now,
        BreedingRecord.expected_kidding_date <= horizon,
        page_limit=upcoming_limit,
        page_offset=upcoming_offset,
    )
    overdue, overdue_total = await due_page(
        BreedingRecord.expected_kidding_date < now,
        page_limit=overdue_limit,
        page_offset=overdue_offset,
    )
    history_result = await db.execute(
        select(KiddingRecord)
        .options(selectinload(KiddingRecord.kids), selectinload(KiddingRecord.doe))
        .where(KiddingRecord.farm_id == farm.id)
        .order_by(KiddingRecord.date.desc(), KiddingRecord.id.desc())
        .offset(offset)
        .limit(limit)
    )
    total = (
        await db.execute(
            select(func.count()).select_from(KiddingRecord).where(KiddingRecord.farm_id == farm.id)
        )
    ).scalar_one()
    return KiddingListOut(
        records=[_kidding_out(r) for r in history_result.scalars()],
        upcoming=[breeding_out(r) for r in upcoming],
        upcoming_total=upcoming_total,
        upcoming_limit=upcoming_limit,
        upcoming_offset=upcoming_offset,
        overdue=[breeding_out(r) for r in overdue],
        overdue_total=overdue_total,
        overdue_limit=overdue_limit,
        overdue_offset=overdue_offset,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/pregnancies")
async def kidding_pregnancies(
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("kidding.view"))],
    q: Annotated[PostgresText | None, Query(max_length=PREGNANCY_SEARCH_MAX_LENGTH)] = None,
    limit: Annotated[int, Query(ge=1, le=DUE_MAX_LIMIT)] = DUE_DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> KiddingPregnancyListOut:
    """Every confirmed pregnancy still waiting for its kidding (ui-bug-08).

    Unlike the due queues, any expected date lists: a doe that kids early,
    before her pregnancy enters the 30-day Upcoming queue, must still be
    recordable from the Kidding page. Ordered by the expected kidding date;
    ``q`` matches the doe's tag or name as literal text. Each row resolves
    through GET /pregnancies/{id}, which the page opens the dialog from.
    """
    stmt = _awaiting_kidding(farm.id)
    needle = (q or "").strip()
    if needle:
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                Animal.tag_number.ilike(pattern, escape="\\"),
                Animal.name.ilike(pattern, escape="\\"),
            )
        )
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = await db.execute(
        stmt.options(*_PREGNANCY_LOADS)
        .order_by(BreedingRecord.expected_kidding_date, BreedingRecord.id)
        .offset(offset)
        .limit(limit)
    )
    return KiddingPregnancyListOut(
        pregnancies=[breeding_out(r) for r in rows.scalars()],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/pregnancies/{breeding_record_id}")
async def kidding_pregnancy(
    breeding_record_id: int,
    db: DbSession,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("kidding.view"))],
) -> BreedingRecordOut:
    """Resolve one live pregnancy for a task/deep-link independent of pages."""
    if not 1 <= breeding_record_id <= MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    record = (
        await db.execute(
            _awaiting_kidding(farm.id)
            .options(*_PREGNANCY_LOADS)
            .where(BreedingRecord.id == breeding_record_id)
        )
    ).scalar_one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return breeding_out(record)


@router.post("", status_code=201)
async def create_kidding(
    payload: KiddingCreateIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("kidding.manage"))],
    idempotency_key: IdempotencyKey = None,
) -> KiddingRecordOut:
    # Deterministic input-shape check: ids above the int4 PK ceiling cannot
    # exist — 404, never an asyncpg int32 DataError (500). Scalar pre-check
    # only: the locked ORM fetch below must be the first ORM load so its
    # attributes come from the post-lock read (an earlier ORM load would
    # poison the identity map). Everything state-dependent lives inside
    # mutate() so an idempotent replay never re-evaluates it.
    if payload.breeding_record_id > MAX_INT32_ID:
        raise HTTPException(status_code=404, detail=NOT_FOUND)

    async def mutate() -> KiddingRecordOut:
        row = (
            await db.execute(
                select(
                    BreedingRecord.doe_id,
                    BreedingRecord.buck_id,
                    BreedingRecord.farm_id,
                ).where(
                    BreedingRecord.id == payload.breeding_record_id,
                    BreedingRecord.farm_id == farm.id,
                )
            )
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        # Canonical lock order (all referenced animals by id → breeding → task,
        # matching create-breeding): recording a live kid inserts both dam and sire
        # FKs. Locking only the doe allowed a concurrent re-breeding request to hold
        # the lower-id buck while waiting for this doe, while this transaction then
        # waited for the buck's FK KEY SHARE lock — a deterministic deadlock. Taking
        # both parents in one ordered statement closes that cycle and also keeps the
        # existing abort-vs-kidding serialization guarantee.
        # buck_id is NULL for AI services — the semen sire is not a herd animal.
        parent_ids = sorted({row.doe_id} | ({row.buck_id} if row.buck_id is not None else set()))
        locked_parent_ids = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.farm_id == farm.id, Animal.id.in_(parent_ids))
                    .order_by(Animal.id)
                    .with_for_update()
                )
            ).scalars()
        )
        if locked_parent_ids != parent_ids:  # defensive against corrupted legacy rows
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        in_the_shed = await concerns_the_quarantine(db, farm.id, [row.doe_id])
        if in_the_shed:
            # quarantine-v2 round B, repair 5 (IR36): the ward before any of
            # its duties; what the kidding leaves it to do is settled below.
            await lock_quarantine(db, farm.id)
        result = await db.execute(
            select(BreedingRecord)
            .options(selectinload(BreedingRecord.doe), selectinload(BreedingRecord.kidding_record))
            .where(
                BreedingRecord.id == payload.breeding_record_id,
                BreedingRecord.farm_id == farm.id,
            )
            .with_for_update()
        )
        br = result.scalar_one_or_none()
        if br is None:  # pragma: no cover — the scalar pre-check found the row
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        if br.kidding_record is not None:
            raise lifecycle_conflict(detail=ALREADY_KIDDED)
        # A kidding only makes sense against an ultrasound-confirmed pregnancy — a forged request
        # against a PENDING/FAILED/ABORTED breeding is rejected. 409 like ALREADY_KIDDED above: the
        # breeding's lifecycle state, not the request shape, is what refuses this.
        if br.outcome != BreedingOutcome.CONFIRMED_PREGNANT.value:
            raise lifecycle_conflict(detail="Kidding requires a confirmed pregnancy")
        try:
            require_farm_not_future(payload.date, farm, "kidding date")
            for kid in payload.kids:
                if kid.mortality_reported_at is not None:
                    require_farm_not_future(
                        kid.mortality_reported_at, farm, "mortality_reported_at"
                    )
                    if kid.mortality_reported_at < payload.date:
                        raise ValueError("mortality_reported_at cannot predate the kidding date")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if payload.date < br.breeding_date:
            raise HTTPException(
                status_code=400, detail="Kidding date cannot be before the breeding date"
            )
        # Defense in depth: the breeding service's
        # chronology fence keeps a service from predating the dam's birth, so
        # a legal kidding cannot predate it either. A legacy/imported row
        # whose DOB was edited after the fact must not be deliverable
        # "before the dam was born" — the kid rows copy the kidding date as
        # their own DOB, so the corruption would propagate into lineage.
        doe_dob = br.doe.effective_dob
        if doe_dob is not None and payload.date < doe_dob:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Kidding date cannot be before the dam's recorded birth date "
                    f"({doe_dob.isoformat()})"
                ),
            )

        kids: list[KidSpec] = []
        explicit_tags: list[str] = []  # user-set tags; blank stays auto-generated
        # Species-banded birth weights: a kid/calf is not born at 950 kg, and
        # birth weight coalesces into "latest weight" downstream, where a
        # fabricated value would permanently satisfy the breeding weight gates.
        profile = GOAT_PROFILE
        for i, kid in enumerate(payload.kids):
            if (
                kid.birth_weight is not None
                and not profile.birth_weight_kg_range[0]
                <= kid.birth_weight
                <= profile.birth_weight_kg_range[1]
            ):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"{profile.young} birth weight must be between "
                        f"{profile.birth_weight_kg_range[0]:g} and "
                        f"{profile.birth_weight_kg_range[1]:g} kg — "
                        f"{kid.birth_weight:g} kg is not a credible newborn weight"
                    ),
                )
            tag = (kid.tag or "").strip()
            if tag:
                explicit_tags.append(tag)
            kids.append(
                {
                    "tag": tag or f"{br.doe.tag_number}-K{i + 1}",
                    "tag_is_explicit": bool(tag),
                    "sex": kid.sex,
                    "birth_weight": kid.birth_weight,
                    "status": kid.status,
                    "mortality_reported_at": kid.mortality_reported_at,
                    "colostrum_within_2h": kid.colostrum_within_2h,
                    "navel_dipped": kid.navel_dipped,
                    "dam_rejected": kid.dam_rejected,
                }
            )

        # Tags are unique per farm — reject EXPLICIT duplicates (within the request
        # or against existing animals) instead of crashing on the constraint. Blank
        # tags are not checked: the service uniquifies auto tags (D-1-K1-2), so a
        # doe's second kidding isn't blocked by her first kidding's auto tags.
        if any(is_reserved_batch_tag(tag) for tag in explicit_tags):
            # ui-bug-05: a kid's tag never takes a purchase batch's B12-01
            # shape, which would pre-claim the next batch's numbers or pass
            # the kid off as a bought goat (services.animals).
            raise HTTPException(status_code=422, detail=TAG_RESERVED_DETAIL)
        if len(set(explicit_tags)) != len(explicit_tags):
            raise HTTPException(status_code=400, detail="Duplicate kid tags")
        if explicit_tags:
            animal_clash = await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == farm.id, Animal.tag_number.in_(explicit_tags)
                )
            )
            kid_clash = await db.execute(
                select(KidEntry.id).where(
                    KidEntry.farm_id == farm.id,
                    KidEntry.tag.in_(explicit_tags),
                )
            )
            if animal_clash.first() is not None or kid_clash.first() is not None:
                raise HTTPException(status_code=400, detail="A kid tag already exists in this farm")

        # KiddingEaseStr matches models.KiddingEase exactly (incl. CAESAREAN
        # since the husbandry-standards release), so no coercion is needed.
        ease = payload.ease
        try:
            record = await record_kidding(
                db,
                farm,
                br,
                payload.date,
                ease,
                payload.notes or "",
                kids,
                placenta_passed=payload.placenta_passed,
                mastitis_suspected=payload.mastitis_suspected,
                created_by_id=user.id,
            )
            record_id = record.id
        except InputShapeError as exc:
            # A litter above the species cap, or a kidding date outside the
            # gestation window, is input-shape validation (LitterSizeError
            # subclasses InputShapeError).
            await db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except ValueError as exc:
            # Every other ValueError here is a raced lifecycle state → conflict.
            await db.rollback()
            raise lifecycle_conflict(detail=str(exc)) from None
        except IntegrityError as exc:
            # Two constraints can trip here: the breeding_record_id UNIQUE (a
            # double submit raced past the pre-check) or uq_animal_tag_per_farm
            # (a concurrent insert won an explicit kid tag, or an auto
            # <doe>-K<n> tag raced _unique_tag's pre-insert snapshot). Answer
            # each with its own pre-check's status/message, never a bare 500.
            await db.rollback()
            if unique_constraint_name(exc) in {
                "uq_animal_tag_per_farm",
                "uq_kid_entries_farm_tag",
                "uq_stillborn_tag_farm_namespace",
            }:
                raise HTTPException(
                    status_code=400, detail="A kid tag already exists in this farm"
                ) from None
            raise lifecycle_conflict(detail=ALREADY_KIDDED) from None

        if in_the_shed:
            born = (
                await db.execute(
                    select(KidEntry.animal_id).where(
                        KidEntry.farm_id == farm.id,
                        KidEntry.kidding_record_id == record_id,
                        KidEntry.animal_id.is_not(None),
                    )
                )
            ).scalars()
            await settle_quarantine(
                db,
                farm.id,
                day=today(farm.timezone),
                actor_id=user.id,
                animal_ids=[row.doe_id, *(int(kid) for kid in born if kid is not None)],
            )

        # The service adds KidEntry rows without populating record.kids in memory —
        # re-fetch with eager loads for the response.
        refreshed = await db.execute(
            select(KiddingRecord)
            .options(selectinload(KiddingRecord.kids), selectinload(KiddingRecord.doe))
            .where(KiddingRecord.id == record_id)
        )
        return _kidding_out(refreshed.scalar_one())

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/kidding",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=KiddingRecordOut,
        mutate=mutate,
    )


COCCIDIOSIS_BEFORE_KIDDING_DETAIL = "Coccidiosis cannot be confirmed before the litter was born"


@router.post("/{kidding_id}/coccidiosis")
async def confirm_litter_coccidiosis(
    kidding_id: int,
    payload: CoccidiosisConfirmationIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: Annotated[set[str], Depends(require_perm("health.manage"))],
    idempotency_key: IdempotencyKey = None,
) -> KiddingRecordOut:
    """Record that coccidiosis was confirmed in this litter (LITTER-CHECKS:
    scours with oocysts in a lab sample, or a post-mortem), or withdraw it
    with ``confirmed_on`` null. Every kid of 3 weeks to 6 months in the
    litter's pen is treated now by the scours rule. The window's other
    litters still to have their day-28 check, this year and the same window
    next year, then get toltrazuril 20 mg/kg once at that check for each kid
    up to 6 weeks and 20 kg not yet given a coccidiosis drug; a litter past 6
    weeks old keeps the sample rule. The litter's own check keeps the sample
    rule, unless its kids were under 3 weeks old on ``confirmed_on``: then it
    gets the toltrazuril too
    (services.kidding.refresh_coccidiosis_problem_window). A clinical fact:
    health.manage (the vet and the owner)."""
    if kidding_id > MAX_INT32_ID:
        raise HTTPException(status_code=404, detail="Kidding record not found")

    async def mutate() -> KiddingRecordOut:
        kidding = (
            await db.execute(
                select(KiddingRecord)
                .where(KiddingRecord.id == kidding_id, KiddingRecord.farm_id == farm.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if kidding is None:
            raise HTTPException(status_code=404, detail="Kidding record not found")
        if payload.confirmed_on is not None:
            try:
                require_farm_not_future(payload.confirmed_on, farm, "confirmed_on")
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
            if payload.confirmed_on < kidding.date:
                raise HTTPException(status_code=422, detail=COCCIDIOSIS_BEFORE_KIDDING_DETAIL)
        await set_litter_coccidiosis(
            db,
            farm.id,
            kidding,
            payload.confirmed_on,
            recorded_by_id=user.id,
            on=today(farm.timezone),
        )
        refreshed = await db.execute(
            select(KiddingRecord)
            .options(selectinload(KiddingRecord.kids), selectinload(KiddingRecord.doe))
            .where(KiddingRecord.id == kidding_id)
            .execution_options(populate_existing=True)
        )
        return _kidding_out(refreshed.scalar_one())

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/kidding/{kidding_id}/coccidiosis",
        payload=payload,
        path_identity={"kidding_id": kidding_id},
        success_status=200,
        response_type=KiddingRecordOut,
        mutate=mutate,
    )
