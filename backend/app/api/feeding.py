"""Feeding: today's 3-shift plan + dispensing log, recipes + allocation
reference, feed inventory (add stock / mix batch)."""

from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..audit import note_transient_security_signal
from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import FeedFinishedStock, FeedingRecord, FeedInventory, FeedRecipe
from ..models.feed_rules import (
    PREGNANT_OR_LACTATING_DOE_BUCKETS,
    recipe_dm_fraction,
    recipe_has_urinary_acidifier,
    recipe_minerals,
    recipe_salt_kg_per_100kg,
)
from ..schemas.animals import BucketStr
from ..schemas.common import (
    COMMON_ERROR_RESPONSES,
    FEED_SHORTAGE_REASON,
    MAX_INT32_ID,
    MAX_PAGE_OFFSET,
    ReasonedHTTPException,
    lifecycle_conflict,
)
from ..schemas.feeding import (
    BucketAllocationOut,
    BucketRationSettingOut,
    DispenseIn,
    DispensingAggregateOut,
    FeedingHistoryOut,
    FeedingPlanOut,
    FeedingRecordOut,
    FeedingVoidIn,
    FeedingVoidOut,
    FeedInventoryOut,
    FeedInventoryPatchIn,
    FeedRecipeOut,
    FeedSettingIn,
    FinishedFeedStockOut,
    MixIn,
    PlanLineOut,
    RecipeListOut,
    StockAddIn,
)
from ..services import (
    DRY_ROUGHAGE,
    AcidifierForDoesError,
    DispensingReplacement,
    InsufficientFeedError,
    RequiredIdempotencyKey,
    add_feed_stock,
    bucket_allocation_reference,
    clear_daily_kg_per_head,
    execute_idempotent,
    feeding_plan_with_rations,
    mix_feed_batch,
    record_dispensing,
    require_farm_not_future,
    set_daily_kg_per_head,
    sync_feed_reorder_duty,
    void_dispensing,
)
from ..utils import business_date, today

router = APIRouter(prefix="/api/feeding", tags=["feeding"], responses=COMMON_ERROR_RESPONSES)
TODAY_PLAN_RECORD_LIMIT = 200

FeedingView = Annotated[set[str], Depends(require_perm("feeding.view"))]
FeedingManage = Annotated[set[str], Depends(require_perm("feeding.manage"))]
# A pen's fixed daily ration is the manager's decision, not a crew right
# (ui-bug-03, UI-019): the FEEDER preset holds feeding.manage, never this.
FeedingRations = Annotated[set[str], Depends(require_perm("feeding.rations"))]

# 403 from POST /api/feeding/inventory/{item_id}/add when a price comes from a
# caller who cannot record money (ui-bug-03, UI-063). The frontend maps this
# byte-exact sentence (lib/server-error-phrases.ts PHRASES) to its catalog.
FEED_PRICE_NEEDS_FINANCE_DETAIL = "Only someone who records money can enter a feed price"

# 403 / 409 from POST /api/feeding/records/{record_id}/void (ui-bug-04). Fixed
# sentences: lib/server-error-phrases.ts PHRASES maps them byte-exact.
FEEDING_VOID_NOT_ALLOWED_DETAIL = (
    "Only a manager can cancel another worker's feeding entry or one from an earlier day"
)
FEEDING_ALREADY_VOIDED_DETAIL = "This feeding entry was already cancelled"


@router.get("/plan")
async def feeding_today(db: DbSession, farm: CurrentFarm, perms: FeedingView) -> FeedingPlanOut:
    """Today's plan plus the latest 200 dispensing records for today.

    ``records_total`` remains the truthful full-day count of the rows
    ``records`` windows over, cancelled entries included (they carry
    ``voided_at``). ``dispensed_totals`` sums only the entries that still
    count. Clients needing older rows use the paginated
    ``GET /api/feeding/records`` endpoint.
    ``ration_settings`` lists every bucket with a fixed farm ration or an
    archived value to restore, including buckets with no animals today.
    """
    plan_date = today(farm.timezone)
    plan, rations = await feeding_plan_with_rations(db, farm, plan_date)
    record_scope = (
        FeedingRecord.farm_id == farm.id,
        FeedingRecord.date == plan_date,
    )
    # ``records`` and ``records_total`` list every entry of the day, cancelled
    # ones included (marked by voided_at) so Today's entries can show them;
    # ``dispensed_totals``, which decides whether a shift is done, sums only
    # the entries that still count (ui-bug-04).
    records_total = (
        await db.execute(select(func.count(FeedingRecord.id)).where(*record_scope))
    ).scalar_one()
    latest_records = list(
        (
            await db.execute(
                select(FeedingRecord)
                .where(*record_scope)
                .order_by(FeedingRecord.id.desc())
                .limit(TODAY_PLAN_RECORD_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    aggregate_rows = (
        await db.execute(
            select(
                FeedingRecord.bucket,
                FeedingRecord.recipe_code,
                FeedingRecord.shift,
                func.sum(FeedingRecord.qty_kg).label("qty_kg"),
            )
            .where(*record_scope, FeedingRecord.voided_at.is_(None))
            .group_by(
                FeedingRecord.bucket,
                FeedingRecord.recipe_code,
                FeedingRecord.shift,
            )
            .order_by(
                FeedingRecord.bucket,
                FeedingRecord.recipe_code,
                FeedingRecord.shift,
            )
        )
    ).all()
    return FeedingPlanOut(
        lines=[PlanLineOut.model_validate(line) for line in plan],
        # Preserve the existing oldest→newest display order inside the bounded
        # window while selecting the newest rows efficiently in SQL.
        records=[FeedingRecordOut.model_validate(record) for record in reversed(latest_records)],
        records_total=records_total,
        records_limit=TODAY_PLAN_RECORD_LIMIT,
        dispensed_totals=[
            DispensingAggregateOut(
                bucket=bucket,
                recipe_code=recipe_code,
                shift=shift,
                qty_kg=float(
                    Decimal(str(qty_kg)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                ),
            )
            for bucket, recipe_code, shift, qty_kg in aggregate_rows
        ],
        ration_settings=[BucketRationSettingOut.model_validate(row) for row in rations],
    )


@router.post("/settings", status_code=204)
async def save_setting(
    payload: FeedSettingIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FeedingRations,
) -> None:
    """Fix the daily ration (kg as fed per head) of one bucket's animals that
    are not on creep feed.

    Requires ``feeding.rations`` (the farm manager's and the owner's;
    ``feeding.manage`` alone, the feed crew's, is refused).

    The amount replaces the automatic (dry-matter, weight-based) ration on
    every plan line of the bucket that is not creep feed — segments ALL,
    FEMALE and STEP_UP, weighed or not; in MALE_KIDS and FEMALE_KIDS that is every weaned
    kid. Breeding bucks get it plus their supplement; kid creep feed keeps
    following the age ramp. A RECOVERY, PREGNANCY_LATE or DELIVERY amount
    also fixes the QUARANTINE plan line of that amount class (segment
    AMOUNT_CLASS: quarantined does nursing or late in pregnancy), and a
    QUARANTINE amount does not reach those does. The change is attributed to the caller and
    recorded in the bucket's ration history; re-saving the current value
    changes nothing. ``DELETE /api/feeding/settings/{bucket}`` returns the
    bucket to the automatic ration.
    """
    await set_daily_kg_per_head(
        db, farm.id, payload.bucket, payload.daily_kg_per_head, actor_id=user.id
    )
    await db.commit()


@router.delete("/settings/{bucket}", status_code=204)
async def reset_setting(
    bucket: BucketStr,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FeedingRations,
) -> None:
    """Return one bucket to the automatic ration (attributed, recorded in the
    ration history). 404 when the bucket has no fixed farm ration. Requires
    ``feeding.rations``, like setting one."""
    if not await clear_daily_kg_per_head(db, farm.id, bucket, actor_id=user.id):
        raise HTTPException(status_code=404, detail="No fixed ration is set for this bucket")
    await db.commit()


def _feed_shortage_refusal(exc: InsufficientFeedError) -> HTTPException:
    """400 for a dispense the stock cannot cover, with the same English detail.

    Short ready-mixed stock also carries FEED_SHORTAGE {recipe_code,
    needed_kg, available_kg} (frontend-02, UI-017): the dispense dialog
    shows the translated sentence in place, with a way to mix more. The
    direct-fed dry roughage is short of an ingredient, not of a mix, so it
    keeps the bare detail."""
    if exc.recipe_code is None or exc.needed_kg is None or exc.available_kg is None:
        return HTTPException(status_code=400, detail=str(exc))
    return ReasonedHTTPException(
        400,
        detail=str(exc),
        reason=FEED_SHORTAGE_REASON,
        params={
            "recipe_code": exc.recipe_code,
            "needed_kg": float(exc.needed_kg),
            "available_kg": float(exc.available_kg),
        },
    )


@router.post("/dispense", status_code=201)
async def dispense(
    payload: DispenseIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FeedingManage,
    # Required: a dispense has no DB natural key (the same bucket/shift may
    # legitimately be dispensed twice), so the Idempotency-Key is the only
    # replay defense against a double stock debit.
    idempotency_key: RequiredIdempotencyKey,
) -> FeedingRecordOut:
    """Record feed actually dispensed to a bucket on a shift.

    A ration whose recipe lines carry a urinary acidifier (ammonium chloride,
    the male finisher's) is refused with 422 for any bucket that may hold a
    pregnant or lactating doe, unless ``acidifier_acknowledged`` is true: the
    record must still be able to say what was really fed, after a deliberate
    confirmation.
    """

    async def mutate() -> FeedingRecordOut:
        record_date = payload.date or today(farm.timezone)
        try:
            require_farm_not_future(record_date, farm, "dispensing date")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if record_date < business_date(farm.created_at, farm.timezone):
            # Both sides must be dates in the farm's business timezone.
            raise HTTPException(
                status_code=422,
                detail="Dispensing date cannot be before the farm was created.",
            )
        # DispenseIn declares the recipe required and trims it: a record
        # without one cannot be reconciled with the ration plan and, more
        # importantly, bypasses finished-feed stock deduction. Dry roughage
        # remains an explicit direct-fed recipe below and is debited from
        # seeded dry-stover inventory by the service.
        code = payload.recipe_code
        # Keep state-dependent validation behind the idempotency claim so a
        # replay does not re-evaluate a recipe changed after the first success.
        if code != DRY_ROUGHAGE:
            result = await db.execute(select(FeedRecipe.id).where(FeedRecipe.code == code))
            if result.scalar_one_or_none() is None:
                raise HTTPException(status_code=400, detail=f"Unknown recipe {code}")
        try:
            record = await record_dispensing(
                db,
                farm,
                payload.bucket,
                payload.shift,
                code,
                payload.qty_kg,
                record_date,
                created_by_id=user.id,
                acidifier_acknowledged=payload.acidifier_acknowledged,
            )
        except AcidifierForDoesError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except InsufficientFeedError as exc:
            raise _feed_shortage_refusal(exc) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return FeedingRecordOut.model_validate(record)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/feeding/dispense",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=FeedingRecordOut,
        mutate=mutate,
    )


@router.post("/records/{record_id}/void")
async def void_record(
    record_id: int,
    payload: FeedingVoidIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FeedingManage,
    # Required like /dispense: a cancel returns stock, and a replayed
    # correction must not record its replacement twice.
    idempotency_key: RequiredIdempotencyKey,
) -> FeedingVoidOut:
    """Cancel one dispensing entry, return the stock it debited and,
    optionally, record what was really fed instead (ui-bug-04).

    Needs ``feeding.manage``. The person who recorded the entry may cancel it
    on the farm day it is dated; the owner and anyone holding
    ``feeding.rations`` may cancel or correct any entry, any day (403
    otherwise). 404 for an entry of another farm; 409 ``LIFECYCLE_CONFLICT``
    when it is already cancelled.

    In one transaction: the entry is locked; exactly the stock it debited
    goes back (the ready mix of its recipe, or the dry-stover inventory for
    the dry-roughage ration); the ``replacement``, when given, is recorded
    for the entry's own date under every POST /dispense rule (400 when the
    ready stock is short, 422 for an acidifier ration to a doe bucket without
    ``acidifier_acknowledged``), and any refusal leaves the entry as it was;
    then the entry is stamped cancelled with the reason and its replacement.
    A cancelled entry stays in history and no longer counts toward the plan.
    Entries are never edited in place.
    """

    async def mutate() -> FeedingVoidOut:
        record: FeedingRecord | None = None
        if 1 <= record_id <= MAX_INT32_ID:
            # FOR UPDATE: a concurrent cancel of the same entry waits here and
            # then sees it cancelled (409), so its stock goes back once.
            record = (
                await db.execute(
                    select(FeedingRecord)
                    .where(FeedingRecord.id == record_id, FeedingRecord.farm_id == farm.id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
        if record is None or record.farm_id != farm.id:
            raise HTTPException(status_code=404, detail="Feeding record not found")
        own_entry_today = record.created_by_id == user.id and record.date == today(farm.timezone)
        # The owner's effective permission set holds every code.
        if not own_entry_today and "feeding.rations" not in perms:
            note_transient_security_signal("rbac.denied")
            raise HTTPException(status_code=403, detail=FEEDING_VOID_NOT_ALLOWED_DETAIL)
        if record.voided_at is not None:
            raise lifecycle_conflict(detail=FEEDING_ALREADY_VOIDED_DETAIL)
        replacement: DispensingReplacement | None = None
        if payload.replacement is not None:
            code = payload.replacement.recipe_code
            if code != DRY_ROUGHAGE:
                known = await db.execute(select(FeedRecipe.id).where(FeedRecipe.code == code))
                if known.scalar_one_or_none() is None:
                    raise HTTPException(status_code=400, detail=f"Unknown recipe {code}")
            replacement = DispensingReplacement(
                bucket=payload.replacement.bucket,
                shift=payload.replacement.shift,
                recipe_code=code,
                qty_kg=payload.replacement.qty_kg,
                acidifier_acknowledged=payload.replacement.acidifier_acknowledged,
            )
        try:
            new_record, restored_kg = await void_dispensing(
                db,
                farm,
                record,
                voided_by_id=user.id,
                reason=payload.reason,
                replacement=replacement,
            )
        except AcidifierForDoesError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except InsufficientFeedError as exc:
            raise _feed_shortage_refusal(exc) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return FeedingVoidOut(
            voided=FeedingRecordOut.model_validate(record),
            replacement=(
                FeedingRecordOut.model_validate(new_record) if new_record is not None else None
            ),
            restored_kg=restored_kg,
        )

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/feeding/records/{record_id}/void",
        payload=payload,
        path_identity={"record_id": record_id},
        success_status=200,
        response_type=FeedingVoidOut,
        mutate=mutate,
    )


@router.get("/records")
async def feeding_history(
    db: DbSession,
    farm: CurrentFarm,
    perms: FeedingView,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> FeedingHistoryOut:
    """Paginated dispensing history, including backdated records and
    cancelled entries (marked by ``voided_at``, ``void_reason`` and
    ``replaced_by_id``)."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(status_code=400, detail="date_from must be on or before date_to")
    stmt = select(FeedingRecord).where(FeedingRecord.farm_id == farm.id)
    if date_from is not None:
        stmt = stmt.where(FeedingRecord.date >= date_from)
    if date_to is not None:
        stmt = stmt.where(FeedingRecord.date <= date_to)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        await db.execute(
            stmt.order_by(FeedingRecord.date.desc(), FeedingRecord.id.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars()
    return FeedingHistoryOut(
        records=[FeedingRecordOut.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


_PCT_QUANTUM = Decimal("0.01")


def _recipe_out(recipe: FeedRecipe) -> FeedRecipeOut:
    """A recipe with its book-value dry matter, Ca:P and salt (feeding-03),
    and whether it carries a urinary acidifier, computed from its configured
    lines.

    Ca:P is truncated to 0.01, never rounded up: the male finisher's floor is
    2:1, so a true 1.995-1.999 must not be served (and shown) as 2.0."""
    out = FeedRecipeOut.model_validate(recipe)
    if not recipe.lines:
        return out
    dm = recipe_dm_fraction([(line.kg_per_100kg, line.category) for line in recipe.lines])
    amounts = [(line.ingredient, line.kg_per_100kg) for line in recipe.lines]
    minerals = recipe_minerals(amounts)
    return out.model_copy(
        update={
            "dm_pct": float((dm * 100).quantize(_PCT_QUANTUM, rounding=ROUND_HALF_UP)),
            "ca_p_ratio": (
                float(minerals.ca_p_ratio.quantize(_PCT_QUANTUM, rounding=ROUND_DOWN))
                if minerals is not None
                else None
            ),
            "salt_pct": float(
                recipe_salt_kg_per_100kg(amounts).quantize(_PCT_QUANTUM, rounding=ROUND_HALF_UP)
            ),
            "urinary_acidifier": recipe_has_urinary_acidifier(
                line.ingredient for line in recipe.lines
            ),
        }
    )


@router.get("/recipes")
async def list_recipes(db: DbSession, farm: CurrentFarm, perms: FeedingView) -> RecipeListOut:
    """All feed recipes (with lines, their book-value dry matter, Ca:P and
    salt, and the urinary-acidifier flag) + the bucket allocation reference
    table + the buckets an acidifier recipe needs an acknowledgement for."""
    result = await db.execute(
        select(FeedRecipe).options(selectinload(FeedRecipe.lines)).order_by(FeedRecipe.id)
    )
    return RecipeListOut(
        recipes=[_recipe_out(recipe) for recipe in result.scalars().all()],
        allocation=[
            BucketAllocationOut(bucket=bucket, allocation=allocation)
            for bucket, allocation in bucket_allocation_reference()
        ],
        # Every member is a Bucket value (feed_rules builds it from the enum).
        acidifier_caution_buckets=[
            cast(BucketStr, bucket) for bucket in sorted(PREGNANT_OR_LACTATING_DOE_BUCKETS)
        ],
    )


@router.get("/finished-stock")
async def list_finished_stock(
    db: DbSession, farm: CurrentFarm, perms: FeedingView
) -> list[FinishedFeedStockOut]:
    """Ready-to-dispense recipe balances created by successful mixes."""
    result = await db.execute(
        select(FeedFinishedStock, FeedRecipe.name)
        .join(FeedRecipe, FeedRecipe.code == FeedFinishedStock.recipe_code)
        .where(FeedFinishedStock.farm_id == farm.id)
        .order_by(FeedRecipe.name)
    )
    return [
        FinishedFeedStockOut(
            recipe_code=stock.recipe_code,
            recipe_name=recipe_name,
            qty_on_hand=stock.qty_on_hand,
        )
        for stock, recipe_name in result.all()
    ]


@router.post("/mix")
async def mix_batch(
    payload: MixIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FeedingManage,
    idempotency_key: RequiredIdempotencyKey,
) -> FeedRecipeOut:
    """Mix a batch of a recipe, decrementing inventory per recipe lines."""

    async def mutate() -> FeedRecipeOut:
        try:
            recipe = await mix_feed_batch(db, farm, payload.recipe_code, payload.batch_kg)
        except InsufficientFeedError as exc:
            raise HTTPException(status_code=400, detail="; ".join(exc.shortages)) from None
        except ValueError as exc:  # unknown recipe (batch_kg bounds are schema-level)
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _recipe_out(recipe)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/feeding/mix",
        payload=payload,
        path_identity={},
        success_status=200,
        response_type=FeedRecipeOut,
        mutate=mutate,
    )


@router.get("/inventory")
async def list_inventory(
    db: DbSession, farm: CurrentFarm, perms: FeedingView
) -> list[FeedInventoryOut]:
    """Feed inventory for this farm, ordered by category then ingredient."""
    result = await db.execute(
        select(FeedInventory)
        .where(FeedInventory.farm_id == farm.id)
        .order_by(FeedInventory.category, FeedInventory.ingredient)
    )
    return [FeedInventoryOut.model_validate(item) for item in result.scalars().all()]


@router.patch("/inventory/{item_id}")
async def update_inventory_item(
    item_id: int,
    payload: FeedInventoryPatchIn,
    db: DbSession,
    farm: CurrentFarm,
    perms: FeedingRations,
) -> FeedInventoryOut:
    """Set or clear one ingredient's alert level (feeding-05).

    ``reorder_level`` is in kg; ``null`` turns alerts off for the ingredient.
    While stock is below the level the ingredient is low: the stock page
    flags it, it counts toward the Farm Manager's one "Buy feed" duty and it
    is named in the feed-reorder SMS. The duty is brought in step in the
    same transaction (created, recounted, or closed when nothing is low).

    Requires ``feeding.rations`` (the Farm Manager's and the owner's; the feed
    crew's ``feeding.manage`` alone is refused with 403). 404 for an item of
    another farm. An absolute value, so it needs no Idempotency-Key.
    """
    item: FeedInventory | None = None
    if 1 <= item_id <= MAX_INT32_ID:
        # FOR UPDATE: the same row lock a restock or mix takes, so the level
        # and the balance the duty is counted from are read consistently.
        item = (
            await db.execute(
                select(FeedInventory)
                .where(FeedInventory.id == item_id, FeedInventory.farm_id == farm.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
    if item is None or item.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Feed inventory item not found")
    item.reorder_level = payload.reorder_level
    # A closure here records the cause 'alert_level' (feed-reorder-fu-01): the
    # edit, not a delivery, emptied the low set, and the ingredient whose
    # alert was turned off may still be at 0 kg.
    await sync_feed_reorder_duty(
        db,
        farm.id,
        today(farm.timezone),
        timezone_name=farm.timezone,
        closed_by="alert_level",
    )
    out = FeedInventoryOut.model_validate(item)
    await db.commit()
    return out


@router.post("/inventory/{item_id}/add")
async def add_stock(
    item_id: int,
    payload: StockAddIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FeedingManage,
    idempotency_key: RequiredIdempotencyKey,
) -> FeedInventoryOut:
    """Receive stock: bump qty on hand. With ``price_per_kg`` (₹0 included)
    also update the last price and book a FEED expense.

    Receiving needs ``feeding.manage``; a price books money, so it also needs
    ``finance.manage`` (the owner holds it implicitly). A priced request from
    anyone else is refused with 403 before anything changes, and before the
    Idempotency-Key is claimed, so the same delivery can be resent unpriced.
    """
    if payload.price_per_kg is not None and "finance.manage" not in perms:
        # Segregation of duties (ISO/IEC 27001:2022 A.5.3): whoever receives
        # the goods does not also book the payable. The owner's effective set
        # is every permission, so this refuses only workers without money
        # rights. Denied like require_perm denies: release the pinned
        # authorization rows and count the signal without writing a row per
        # attempt.
        await db.rollback()
        note_transient_security_signal("rbac.denied")
        raise HTTPException(status_code=403, detail=FEED_PRICE_NEEDS_FINANCE_DETAIL)

    async def mutate() -> FeedInventoryOut:
        if not 1 <= item_id <= MAX_INT32_ID:
            item = None
        else:
            # FOR UPDATE: a concurrent mix or restock must not overwrite this
            # read-modify-write of the balance (lost update).
            result = await db.execute(
                select(FeedInventory)
                .where(FeedInventory.id == item_id, FeedInventory.farm_id == farm.id)
                .with_for_update()
            )
            item = result.scalar_one_or_none()
        if item is None or item.farm_id != farm.id:
            raise HTTPException(status_code=404, detail="Feed inventory item not found")
        try:
            await add_feed_stock(
                db, farm, item, payload.qty_kg, payload.price_per_kg, created_by_id=user.id
            )
        except ValueError as exc:  # backstop — schema already bounds qty/price
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return FeedInventoryOut.model_validate(item)

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/feeding/inventory/{item_id}/add",
        payload=payload,
        path_identity={"item_id": item_id},
        success_status=200,
        response_type=FeedInventoryOut,
        mutate=mutate,
    )
