"""Finance: transaction list with filters, add transaction, monthly P&L."""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from ..deps import CurrentFarm, CurrentUser, DbSession, require_perm
from ..models import (
    Animal,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    FeedInventory,
    HealthEvent,
    InsurancePolicy,
    InsurancePremium,
    PurchaseBatch,
    Transaction,
    TransactionType,
    live_health_event,
)
from ..schemas.common import (
    COMMON_ERROR_RESPONSES,
    CULL_NOT_PRICED_REASON,
    MAX_INT32_ID,
    MAX_PAGE_OFFSET,
    WITHDRAWAL_REASON,
    lifecycle_conflict,
)
from ..schemas.finance import (
    SYSTEM_ONLY_CATEGORIES,
    FinanceOut,
    InsuranceClaimIn,
    InsuranceListOut,
    InsurancePolicyHistoryOut,
    InsurancePolicyIn,
    InsurancePolicyOut,
    InsurancePremiumOut,
    InsuranceRenewalIn,
    InsuranceStatusStr,
    LifetimePnlOut,
    MortalityMemoOut,
    PnlRowOut,
    TransactionCategoryStr,
    TransactionCorrectionIn,
    TransactionIn,
    TransactionOut,
    TransactionTypeStr,
)
from ..services import (
    IdempotencyKey,
    RequiredIdempotencyKey,
    execute_idempotent,
    monthly_pnl,
    require_animal_event_chronology,
    require_farm_not_future,
    require_purchase_before_recorded_facts,
    require_status_after_recorded_facts,
    sync_feed_reorder_duty,
)
from ..services.exits import left_as_a_plain_cull
from ..services.finance import (
    PolicyAlreadyClaimedError,
    claim_insurance_policy,
    create_insurance_policy,
    feed_stock_value,
    lifetime_pnl,
    lock_insurance_policy,
    mortality_memo,
    renew_insurance_policy,
)
from ..services.quarantine_steps import lock_quarantine
from ..utils import add_months, money, today, utcnow
from ._shared import unique_constraint_name

router = APIRouter(prefix="/api/finance", tags=["finance"], responses=COMMON_ERROR_RESPONSES)

FinanceView = Annotated[set[str], Depends(require_perm("finance.view"))]
FinanceManage = Annotated[set[str], Depends(require_perm("finance.manage"))]

_MAX_FEED_UNIT_PRICE = Decimal("1000000000.00")


def _transaction_out(txn: Transaction) -> TransactionOut:
    """ORM → schema; `related_animal` must already be loaded (selectinload)."""
    out = TransactionOut.model_validate(txn)
    out.animal_tag = txn.related_animal.tag_number if txn.related_animal else None
    return out


async def _resolve_related_animal(
    db: DbSession, farm: CurrentFarm, animal_id: int | None
) -> tuple[int | None, str | None]:
    """Resolve an explicitly supplied ledger link or reject it.

    Silently converting a stale/foreign id to NULL acknowledges a transaction
    different from the one the operator reviewed. Unknown and cross-farm ids
    deliberately share one response so this check is not an enumeration
    oracle.
    """
    if animal_id is None:
        return None, None
    # Same int4 band as every sibling lookup: a zero/negative or above-ceiling id resolves to None
    # instead of relying on the caller's schema bounds alone.
    linked = await db.get(Animal, animal_id) if 1 <= animal_id <= MAX_INT32_ID else None
    if linked is None or linked.farm_id != farm.id:
        raise HTTPException(status_code=400, detail="Related animal is not on this farm")
    return linked.id, linked.tag_number


async def _locked_source_animal(db: DbSession, farm: CurrentFarm, animal_id: int) -> Animal:
    # Band mirrors _resolve_related_animal: a corrupt out-of-band source_id above the int4 PK
    # ceiling must answer the ordinary 409, never an asyncpg DataError 500.
    animal = (
        await db.get(Animal, animal_id, with_for_update=True)
        if 1 <= animal_id <= MAX_INT32_ID
        else None
    )
    if animal is None or animal.farm_id != farm.id:
        raise lifecycle_conflict(
            detail="The animal this transaction was booked from is no longer on this farm",
        )
    return animal


def _corrected_feed_quantity_kg(
    txn: Transaction, payload: TransactionCorrectionIn
) -> Decimal | None:
    if payload.feed_quantity_kg is None:
        return txn.feed_quantity_kg
    return Decimal(str(payload.feed_quantity_kg))


def _corrected_feed_unit_price(
    txn: Transaction, amount: Decimal, quantity_kg: Decimal | None
) -> Decimal | None:
    if quantity_kg is None or txn.feed_unit_price_per_kg is None:
        return None
    if amount == txn.amount and quantity_kg == txn.feed_quantity_kg:
        # Total cost was rounded to paise when the restock was booked; dividing
        # it back by quantity can lose the actual unit price (0.333 kg @ ₹1.00
        # stores a ₹0.33 total, whose quotient rounds to ₹0.99).
        return txn.feed_unit_price_per_kg
    unit_price = money(amount / quantity_kg)
    if amount > 0 and unit_price < Decimal("0.01"):
        raise HTTPException(
            status_code=422,
            detail="A positive corrected feed purchase must be at least ₹0.01 per kg",
        )
    if unit_price > _MAX_FEED_UNIT_PRICE:
        raise HTTPException(
            status_code=422,
            detail="Corrected feed purchase implies a price above ₹1,000,000,000.00 per kg",
        )
    return unit_price


def _latest_active_feed_purchase_stmt(farm_id: int, *criteria: Any) -> Any:
    """Newest active FEED_PURCHASE under the (date, source_id) ordering contract.

    Every consumer of "the latest purchase" must share this exact ordering:
    replacement transaction ids change, but corrections inherit their source
    pair, so date plus source_id stays deterministic even when two restocks
    share the same business date.
    """
    return (
        select(Transaction)
        .where(
            Transaction.farm_id == farm_id,
            Transaction.source_type == "FEED_PURCHASE",
            Transaction.voided_at.is_(None),
            *criteria,
        )
        .order_by(Transaction.date.desc(), Transaction.source_id.desc())
        .limit(1)
    )


async def _reconcile_feed_purchase(
    db: DbSession,
    farm: CurrentFarm,
    txn: Transaction,
    payload: TransactionCorrectionIn,
) -> tuple[int | None, str | None]:
    """Reprice the stock item's latest active, durably identified purchase.

    ``source_id`` is the stable chain id: replacement transaction ids change,
    but every audited correction inherits its source pair. Date plus that id
    therefore provides a deterministic latest-purchase ordering even when two
    restocks share the same business date.
    """
    amount = money(payload.amount)
    if (
        txn.feed_inventory_id is None
        and txn.feed_quantity_kg is None
        and txn.feed_unit_price_per_kg is None
    ):
        # Rows recorded before durable inventory/quantity provenance existed
        # never fed FeedInventory.last_purchase_price_per_kg, so correcting
        # them is a pure ledger edit with nothing to reconcile. Refusing
        # amount/date corrections here would permanently freeze every
        # pre-provenance purchase the moment the deployment upgrades.
        if payload.feed_quantity_kg is not None:
            raise HTTPException(
                status_code=422,
                detail="This feed purchase has no recorded quantity to correct",
            )
        return await _resolve_related_animal(db, farm, txn.related_animal_id)
    if txn.source_id is None:
        raise lifecycle_conflict(detail="This feed purchase has no stable source id")
    # The legacy all-null form above is supported deliberately. Any *partial*
    # provenance is corrupt data, though: with assertions disabled it used to
    # reach Decimal arithmetic or inventory updates with None and turn a
    # repairable record into a 500. Refuse the correction before touching
    # stock, preserving both the ledger and the operator's audit trail.
    if (
        txn.feed_inventory_id is None
        or txn.feed_quantity_kg is None
        or txn.feed_unit_price_per_kg is None
    ):
        raise lifecycle_conflict(
            detail="This feed purchase has incomplete inventory provenance",
        )
    corrected_qty_kg = _corrected_feed_quantity_kg(txn, payload)
    if corrected_qty_kg is None:
        # Defensive against a hand-edited ORM instance: the database
        # constraint above prevents this on normal rows, but the correction
        # path must stay deterministic even under corrupt historical data.
        raise lifecycle_conflict(
            detail="This feed purchase has incomplete inventory provenance",
        )
    quantity_changed = corrected_qty_kg != txn.feed_quantity_kg
    if amount == txn.amount and payload.date == txn.date and not quantity_changed:
        # A notes-only correction cannot move the displayed last-purchase
        # price; skip the inventory row lock and both ordering probes.
        return await _resolve_related_animal(db, farm, txn.related_animal_id)

    inventory = (
        await db.execute(
            select(FeedInventory)
            .where(
                FeedInventory.id == txn.feed_inventory_id,
                FeedInventory.farm_id == farm.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if inventory is None:
        raise lifecycle_conflict(
            detail="The feed inventory item this purchase updated no longer exists",
        )

    if quantity_changed:
        # qty_on_hand is a running total across every purchase, not just the
        # latest one, so the delta applies unconditionally — unlike the unit
        # price below, it does not depend on this purchase being the newest.
        # The complete-provenance guard above guarantees both quantities are
        # present before stock is touched.
        delta = corrected_qty_kg - txn.feed_quantity_kg
        new_qty_on_hand = Decimal(str(inventory.qty_on_hand)) + delta
        if new_qty_on_hand < 0:
            raise lifecycle_conflict(
                detail=(
                    "Correcting this purchase's quantity would drive on-hand stock "
                    "negative — some of it has already been used"
                ),
            )
        inventory.qty_on_hand = float(
            new_qty_on_hand.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        )
        # A corrected quantity moves the stock like a delivery does (feeding-05):
        # keep the grouped reorder duty's count, or its closure, in step.
        await sync_feed_reorder_duty(db, farm.id, today(farm.timezone), timezone_name=farm.timezone)

    other_latest = (
        await db.execute(
            _latest_active_feed_purchase_stmt(
                farm.id,
                Transaction.feed_inventory_id == inventory.id,
                Transaction.id != txn.id,
            )
        )
    ).scalar_one_or_none()

    corrected_unit_price = _corrected_feed_unit_price(txn, amount, corrected_qty_kg)
    if corrected_unit_price is None:
        raise lifecycle_conflict(
            detail="This feed purchase has incomplete inventory provenance",
        )

    other_key = (
        (other_latest.date, other_latest.source_id)
        if other_latest is not None and other_latest.source_id is not None
        else None
    )
    old_key = (txn.date, txn.source_id)
    corrected_key = (payload.date, txn.source_id)
    old_is_latest = other_key is None or old_key >= other_key
    corrected_is_latest = other_key is None or corrected_key >= other_key
    if not (old_is_latest or corrected_is_latest):
        # Correcting an older chain cannot change the inventory's displayed
        # last-purchase price. Its replacement still retains its own unit price.
        return await _resolve_related_animal(db, farm, txn.related_animal_id)

    if corrected_is_latest:
        latest_key = corrected_key
        latest_unit_price = corrected_unit_price
    else:
        if other_latest is None or other_key is None or other_latest.feed_unit_price_per_kg is None:
            raise lifecycle_conflict(
                detail="The latest feed purchase has incomplete inventory provenance",
            )
        latest_key = other_key
        latest_unit_price = other_latest.feed_unit_price_per_kg

    # A pre-provenance row cannot be associated with a particular inventory
    # item. If it is at least as recent as our chosen structured winner, we
    # cannot truthfully assert which purchase should supply this item's price.
    legacy_latest = (
        await db.execute(
            _latest_active_feed_purchase_stmt(
                farm.id,
                Transaction.feed_inventory_id.is_(None),
                Transaction.feed_quantity_kg.is_(None),
                Transaction.feed_unit_price_per_kg.is_(None),
            )
        )
    ).scalar_one_or_none()
    if (
        legacy_latest is not None
        and legacy_latest.source_id is not None
        and latest_key <= (legacy_latest.date, legacy_latest.source_id)
    ):
        raise lifecycle_conflict(
            detail=(
                "A legacy feed purchase may be the latest purchase for this inventory; "
                "its unit price cannot be reconciled safely"
            ),
        )
    inventory.last_purchase_price_per_kg = latest_unit_price
    return await _resolve_related_animal(db, farm, txn.related_animal_id)


async def _reconcile_source_record(
    db: DbSession,
    farm: CurrentFarm,
    txn: Transaction,
    payload: TransactionCorrectionIn,
) -> tuple[int | None, str | None] | None:
    """Keep a system-generated row and the record that produced it in step.

    A source-linked transaction is the ledger's copy of a domain event and the
    replacement inherits its ``source_type``/``source_id``, so it must stay the
    same kind of event — re-booking a sale as an expense left the animal
    profile advertising a sale price that existed nowhere in the ledger — and a
    corrected amount must reach the denormalized copy the domain record renders
    as authoritative money. Nothing else can rewrite those fields afterwards (a
    sold animal cannot change status again), so a correction that skipped them
    diverged permanently.
    """
    if txn.source_type is None or txn.source_id is None:
        return None
    if payload.type != txn.type or payload.category != txn.category:
        raise HTTPException(
            status_code=422,
            detail=(
                f"A {txn.source_type} transaction must stay {txn.type}/{txn.category}; "
                "correct its amount, date or notes instead"
            ),
        )
    amount = money(payload.amount)
    canonical_related: tuple[int | None, str | None]
    if txn.source_type == "ANIMAL_SALE":
        animal = await _locked_source_animal(db, farm, txn.source_id)
        if amount > 0 and left_as_a_plain_cull(animal):
            raise lifecycle_conflict(
                detail=(
                    f"{animal.tag_number} left the quarantine as a plain cull: no price can be "
                    "put on it now. A goat that leaves during the 45 days for money is recorded "
                    "with its price and buyer, or its licensed slaughterhouse and reference, on "
                    "the day it leaves"
                ),
                reason=CULL_NOT_PRICED_REASON,
                params={"tag": animal.tag_number},
            )
        auto_aborted = (
            await db.execute(
                select(BreedingRecord.id)
                .where(
                    BreedingRecord.farm_id == farm.id,
                    BreedingRecord.doe_id == animal.id,
                    BreedingRecord.outcome == BreedingOutcome.ABORTED.value,
                    BreedingRecord.loss_cause == "ANIMAL_STATUS_CHANGE",
                )
                .order_by(BreedingRecord.id)
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if auto_aborted is not None and payload.date != animal.status_date:
            # Pregnancy-loss attribution is an immutable audit fact at the DB
            # layer. Letting only the sale date move would split the one status
            # event into contradictory dates, so date correction is unsafe.
            raise lifecycle_conflict(
                detail=(
                    "This sale date also anchors an immutable pregnancy auto-abort; "
                    "book a compensating entry instead"
                ),
            )
        try:
            require_animal_event_chronology(animal, payload.date, "Sale date")
            await require_status_after_recorded_facts(db, animal, payload.date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        withdrawal = (
            await db.execute(
                select(func.max(HealthEvent.withdrawal_until)).where(
                    HealthEvent.farm_id == farm.id,
                    HealthEvent.animal_id == animal.id,
                    HealthEvent.withdrawal_until >= payload.date,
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
        if payload.date != animal.status_date:
            # That same status_date also dated the orphan early-wean of this
            # dam's dependent kids. Moving only the sale left those BucketMove
            # rows on the old date, so the herd history recorded the kids as
            # weaned because their dam left on a day she did not. The
            # pregnancy auto-abort above already refuses a split of exactly
            # this kind; apply the same rule instead of desynchronising.
            orphan_move = (
                await db.execute(
                    select(BucketMove.id)
                    .join(Animal, Animal.id == BucketMove.animal_id)
                    .where(
                        Animal.farm_id == farm.id,
                        Animal.dam_id == animal.id,
                        BucketMove.from_bucket == Bucket.RECOVERY.value,
                        BucketMove.effective_date == animal.status_date,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if orphan_move is not None:
                raise lifecycle_conflict(
                    detail=(
                        "This sale date also anchors the early weaning of this dam's kids; "
                        "book a compensating entry instead"
                    ),
                )
        animal.sale_price = amount
        animal.status_date = payload.date
        canonical_related = (animal.id, animal.tag_number)
    elif txn.source_type == "ANIMAL_PURCHASE":
        animal = await _locked_source_animal(db, farm, txn.source_id)
        if animal.effective_dob is not None and payload.date < animal.effective_dob:
            raise HTTPException(
                status_code=422,
                detail=f"Purchase date cannot predate {animal.tag_number}'s recorded birth date",
            )
        if animal.status_date is not None and payload.date > animal.status_date:
            raise HTTPException(
                status_code=422,
                detail=f"Purchase date cannot follow {animal.tag_number}'s terminal status date",
            )
        try:
            # hfu-16: a seller's dose recorded before the current purchase
            # date is no on-farm fact and does not freeze the purchase date.
            await require_purchase_before_recorded_facts(
                db, animal, payload.date, seller_records_bind=False
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        initial_move = (
            await db.execute(
                select(BucketMove)
                .where(BucketMove.animal_id == animal.id, BucketMove.from_bucket.is_(None))
                .order_by(BucketMove.id)
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if initial_move is not None:
            initial_move.effective_date = payload.date
        animal.purchase_price = amount
        animal.purchase_date = payload.date
        canonical_related = (animal.id, animal.tag_number)
    elif txn.source_type == "PURCHASE_BATCH":
        # A finance correction is another writer of the source record, so it
        # must preserve PurchaseBatchIn's lower date boundary. Keep this check
        # source-specific: deliberately old manual ledger entries remain valid.
        if payload.date.year < 2000:
            raise HTTPException(
                status_code=422,
                detail="Purchase batch date must be year 2000 or later",
            )
        # quarantine-v2 round B, repair 5 (IR36): the ward before any batch row.
        await lock_quarantine(db, farm.id, txn.source_id)
        batch = (
            await db.execute(
                select(PurchaseBatch)
                .where(PurchaseBatch.id == txn.source_id, PurchaseBatch.farm_id == farm.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if batch is None:
            raise lifecycle_conflict(
                detail="The purchase batch this transaction was booked from no longer exists",
            )
        allocated_count = (
            await db.execute(
                select(func.count(Animal.id)).where(
                    Animal.farm_id == farm.id,
                    Animal.purchase_batch_id == batch.id,
                )
            )
        ).scalar_one()
        if allocated_count:
            if amount != txn.amount or payload.date != txn.date:
                raise lifecycle_conflict(
                    detail=(
                        "A PURCHASE_BATCH amount and date are allocated across its animals; "
                        "book a compensating entry instead"
                    ),
                )
        else:
            # No animal ever received a per-head allocation or purchase date,
            # so this ledger-only batch can be corrected without fan-out.
            batch.total_price = amount
            batch.date = payload.date
        canonical_related = (txn.related_animal_id, None)
    elif txn.source_type == "FEED_PURCHASE":
        canonical_related = await _reconcile_feed_purchase(db, farm, txn, payload)
    else:
        # HEALTH_EVENT and any future shared sources may represent a bounded
        # submission fan-out. Notes are ledger narrative, but changing money or
        # date without a source-specific reconciler would create two versions
        # of the same event.
        if amount != txn.amount or payload.date != txn.date:
            raise lifecycle_conflict(
                detail=(
                    f"A {txn.source_type} amount and date are shared by the records it was "
                    "booked from; book a compensating entry instead"
                ),
            )
        canonical_related = await _resolve_related_animal(db, farm, txn.related_animal_id)

    canonical_id, canonical_tag = canonical_related
    if payload.related_animal_id not in (None, canonical_id):
        raise HTTPException(
            status_code=422,
            detail="A source-linked transaction cannot be moved to a different animal",
        )
    return canonical_id, canonical_tag


@router.get("")
async def list_transactions(
    db: DbSession,
    farm: CurrentFarm,
    perms: FinanceView,
    month: Annotated[
        str | None,
        Query(pattern=r"^[0-9]{4}-(?:0[1-9]|1[0-2])$"),
    ] = None,
    # Typed against the ledger's own vocabulary: an untyped str was bound
    # straight into the SQL comparison, so "?type=%00" reached the driver and
    # answered 500 instead of a validation error.
    type: TransactionTypeStr | None = None,
    category: TransactionCategoryStr | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> FinanceOut:
    """Paginated transactions with optional filters, all-time totals and a
    true rolling 12-calendar-month P&L. ``transactions_total`` always reports
    the full filtered count so clients can expose honest pagination."""
    query = (
        select(Transaction)
        .options(selectinload(Transaction.related_animal))
        .where(Transaction.farm_id == farm.id)
    )
    if month is not None:
        try:
            first = datetime.strptime(month, "%Y-%m").date()
            following_month = add_months(first, 1)
        except ValueError as exc:
            # The regex rejects malformed and empty values before the route.
            # Keep this explicit guard for a syntactically valid but
            # unrepresentable upper bound such as 9999-12.
            raise HTTPException(
                status_code=422,
                detail="month must be a representable calendar month in YYYY-MM format",
            ) from exc
        query = query.where(
            Transaction.date >= first,
            Transaction.date < following_month,
        )
    if type:
        query = query.where(Transaction.type == type)
    if category:
        query = query.where(Transaction.category == category)
    filtered_count = (
        await db.execute(select(func.count()).select_from(query.order_by(None).subquery()))
    ).scalar_one()
    result = await db.execute(
        query.order_by(Transaction.date.desc(), Transaction.id.desc()).offset(offset).limit(limit)
    )
    txns = list(result.scalars().all())

    # All-time totals exclude voided rows while the transaction list retains
    # them as an immutable audit trail.
    totals_result = await db.execute(
        select(Transaction.type, func.sum(Transaction.amount))
        .where(
            Transaction.farm_id == farm.id,
            Transaction.voided_at.is_(None),
        )
        .group_by(Transaction.type)
    )
    total_income = Decimal("0.00")
    total_expense = Decimal("0.00")
    for txn_type, total in totals_result.all():
        if txn_type == TransactionType.INCOME.value:
            total_income += total
        else:
            total_expense += total

    # Insurance premiums are append-only payment facts rather than mutable
    # ledger transactions.  Farm-level totals must include them just as the
    # per-animal lifetime P&L and monthly P&L do.
    premiums_total = (
        await db.execute(
            select(func.sum(InsurancePremium.premium)).where(InsurancePremium.farm_id == farm.id)
        )
    ).scalar_one()
    total_expense += premiums_total if premiums_total is not None else Decimal("0.00")

    pnl = await monthly_pnl(db, farm)
    # The memo's head_count/estimated_loss are clinical death figures: the
    # dashboard reports withhold DEAD/CULLED outcomes behind health.view, and
    # the finance summary must not be the side door around that gate.
    # require_perm returns the caller's FULL permission set, so the
    # finance.view check that admitted the request already says whether
    # health.view is held too — a caller without it gets null rather than a
    # memo whose only two numbers are exactly the withheld figures.
    mortality = await mortality_memo(db, farm) if "health.view" in perms else None
    return FinanceOut(
        transactions=[_transaction_out(txn) for txn in txns],
        transactions_total=filtered_count,
        limit=limit,
        offset=offset,
        total_income=float(total_income),
        total_expense=float(total_expense),
        feed_stock_value=float(await feed_stock_value(db, farm)),
        mortality_loss=(
            MortalityMemoOut.model_validate(mortality) if mortality is not None else None
        ),
        pnl=[PnlRowOut.model_validate(row) for row in pnl],
    )


@router.post("/new", status_code=201)
async def add_transaction(
    payload: TransactionIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FinanceManage,
    # Required: a manual ledger row has no DB natural key, so the
    # Idempotency-Key is the only replay defense against double-booking.
    idempotency_key: RequiredIdempotencyKey,
) -> TransactionOut:
    """Record an income/expense with an optional verified farm-animal link."""

    async def mutate() -> TransactionOut:
        try:
            require_farm_not_future(payload.date, farm, "transaction date")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        animal_pk, animal_tag = await _resolve_related_animal(db, farm, payload.related_animal_id)
        txn = Transaction(
            farm_id=farm.id,
            date=payload.date,
            type=payload.type,
            category=payload.category,
            amount=money(payload.amount),
            related_animal_id=animal_pk,
            notes=(payload.notes or "").strip() or None,
            created_by_id=user.id,
        )
        db.add(txn)
        await db.flush()
        out = TransactionOut.model_validate(txn)
        out.animal_tag = animal_tag
        return out

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/finance/new",
        payload=payload,
        path_identity={},
        success_status=201,
        response_type=TransactionOut,
        mutate=mutate,
    )


@router.post("/transactions/{transaction_id}/correct", status_code=201)
async def correct_transaction(
    transaction_id: int,
    payload: TransactionCorrectionIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FinanceManage,
    idempotency_key: IdempotencyKey = None,
) -> TransactionOut:
    """Void one ledger row and create its audited replacement atomically."""

    async def mutate() -> TransactionOut:
        try:
            require_farm_not_future(payload.date, farm, "replacement transaction date")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if not 1 <= transaction_id <= MAX_INT32_ID:
            txn = None
        else:
            txn = (
                await db.execute(
                    select(Transaction)
                    .where(Transaction.id == transaction_id, Transaction.farm_id == farm.id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
        if txn is None or txn.farm_id != farm.id:
            raise HTTPException(status_code=404, detail="Transaction not found")
        if txn.voided_at is not None:
            raise lifecycle_conflict(detail="Transaction has already been corrected")
        if payload.feed_quantity_kg is not None and txn.source_type != "FEED_PURCHASE":
            raise HTTPException(
                status_code=422,
                detail="feed_quantity_kg only applies to a feed-purchase correction",
            )
        if txn.source_type is None and payload.category in SYSTEM_ONLY_CATEGORIES:
            # The creation guard (TransactionIn._manual_row_policy) keeps
            # hand-entered rows out of the system-only categories because a
            # manual row there is indistinguishable from system-generated
            # revenue. A source-less row has no producing record, so a
            # correction re-booking it into one of those categories would
            # mint exactly the forbidden row — while source-linked rows are
            # already frozen to their producing record's type/category by
            # _reconcile_source_record.
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{payload.category} rows are generated by the animal "
                    "purchase/sale workflow and cannot be entered manually"
                ),
            )
        source_related = await _reconcile_source_record(db, farm, txn, payload)

        if source_related is None:
            animal_pk, animal_tag = await _resolve_related_animal(
                db, farm, payload.related_animal_id
            )
        else:
            animal_pk, animal_tag = source_related

        txn.voided_at = utcnow()
        txn.voided_by_id = user.id
        txn.void_reason = payload.reason.strip()
        # Flush the void first so the active-source partial unique index permits
        # the corrected replacement for a system-generated source.
        await db.flush()
        replacement_feed_unit_price = txn.feed_unit_price_per_kg
        replacement_feed_quantity_kg = txn.feed_quantity_kg
        if txn.source_type == "FEED_PURCHASE":
            replacement_feed_quantity_kg = _corrected_feed_quantity_kg(txn, payload)
            replacement_feed_unit_price = _corrected_feed_unit_price(
                txn, money(payload.amount), replacement_feed_quantity_kg
            )
        replacement = Transaction(
            farm_id=farm.id,
            date=payload.date,
            type=payload.type,
            category=payload.category,
            amount=money(payload.amount),
            related_animal_id=animal_pk,
            notes=(payload.notes or "").strip() or None,
            created_by_id=user.id,
            source_type=txn.source_type,
            source_id=txn.source_id,
            feed_inventory_id=txn.feed_inventory_id,
            feed_quantity_kg=replacement_feed_quantity_kg,
            feed_unit_price_per_kg=replacement_feed_unit_price,
            correction_of_id=txn.id,
        )
        db.add(replacement)
        await db.flush()
        out = TransactionOut.model_validate(replacement)
        out.animal_tag = animal_tag
        return out

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="POST /api/finance/transactions/{transaction_id}/correct",
        payload=payload,
        path_identity={"transaction_id": transaction_id},
        success_status=201,
        response_type=TransactionOut,
        mutate=mutate,
    )


# ---------------------------------------------------------------------------
# Insurance register
# ---------------------------------------------------------------------------


def _policy_out(policy: InsurancePolicy) -> InsurancePolicyOut:
    """ORM → schema; `animal` must already be loaded (selectinload)."""
    out = InsurancePolicyOut.model_validate(policy)
    out.animal_tag = policy.animal.tag_number if policy.animal else None
    return out


@router.get("/insurance")
async def list_insurance_policies(
    db: DbSession,
    farm: CurrentFarm,
    perms: FinanceView,
    status: InsuranceStatusStr | None = None,
    # Ids above the int4 PK ceiling cannot exist — 422 at the query gate,
    # never an asyncpg int32 DataError (500) from the bound filter below.
    animal_id: int | None = Query(default=None, ge=1, le=MAX_INT32_ID),
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> InsuranceListOut:
    """The farm's insurance register, most urgent renewal first.

    A cross-farm ``animal_id`` filter simply matches nothing (it is a filter,
    not a resource lookup), so the list cannot serve as an enumeration
    oracle. ``total`` is the full filtered count for honest pagination."""
    query = (
        select(InsurancePolicy)
        .options(selectinload(InsurancePolicy.animal))
        .where(InsurancePolicy.farm_id == farm.id)
    )
    if status is not None:
        query = query.where(InsurancePolicy.status == status)
    if animal_id is not None:
        query = query.where(InsurancePolicy.animal_id == animal_id)
    total = (
        await db.execute(select(func.count()).select_from(query.order_by(None).subquery()))
    ).scalar_one()
    policies = list(
        (
            await db.execute(
                query.order_by(InsurancePolicy.renewal_date, InsurancePolicy.id)
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return InsuranceListOut(
        policies=[_policy_out(policy) for policy in policies],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/insurance", status_code=201)
async def add_insurance_policy(
    payload: InsurancePolicyIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FinanceManage,
) -> InsurancePolicyOut:
    """Register a policy; a future renewal date queues the accountant's duty.

    The (farm, policy_number) natural key makes a double-submit a 409, so no
    Idempotency-Key is demanded here (unlike the manual ledger row)."""
    animal_id, animal_tag = await _resolve_related_animal(db, farm, payload.animal_id)
    try:
        policy = await create_insurance_policy(
            db,
            farm,
            policy_number=payload.policy_number,
            insurer=payload.insurer,
            sum_insured=Decimal(str(payload.sum_insured)),
            premium=Decimal(str(payload.premium)),
            start_date=payload.start_date,
            renewal_date=payload.renewal_date,
            animal_id=animal_id,
            notes=(payload.notes or "").strip() or None,
            created_by_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except IntegrityError as exc:
        if unique_constraint_name(exc) != "uq_insurance_policies_farm_policy_number":
            raise
        raise lifecycle_conflict(
            detail=f"Policy number {payload.policy_number} is already registered on this farm",
        ) from None
    await db.commit()
    out = InsurancePolicyOut.model_validate(policy)
    out.animal_tag = animal_tag
    return out


@router.post("/insurance/{policy_id}/renew")
async def renew_policy(
    policy_id: int,
    payload: InsuranceRenewalIn,
    response: Response,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FinanceManage,
    idempotency_key: IdempotencyKey = None,
) -> InsurancePolicyOut:
    """Move a policy's renewal horizon forward; queues the next renewal duty.

    The register is append-style: renewal keeps the row's identity and audit
    trail (compare the ledger's correct flow) instead of allowing edits. An
    optional Idempotency-Key replays a lost response, while an equal-date
    retry is a guarded no-op in the domain service and cannot double-book a
    premium or renewal duty."""

    async def mutate() -> InsurancePolicyOut:
        if not 1 <= policy_id <= MAX_INT32_ID:
            policy = None
        else:
            # Linked Animal precedes Policy, matching sale/death/cull writers.
            policy = await lock_insurance_policy(db, farm, policy_id)
        if policy is None or policy.farm_id != farm.id:
            raise HTTPException(status_code=404, detail="Insurance policy not found")
        try:
            await renew_insurance_policy(
                db,
                farm,
                policy,
                renewal_date=payload.renewal_date,
                premium=Decimal(str(payload.premium)) if payload.premium is not None else None,
                recorded_by_id=user.id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        # expire_on_commit=False keeps the row valid; the animal link is
        # loaded explicitly (async sessions forbid implicit lazy loads).
        linked = await db.get(Animal, policy.animal_id) if policy.animal_id is not None else None
        out = InsurancePolicyOut.model_validate(policy)
        out.animal_tag = (
            linked.tag_number if linked is not None and linked.farm_id == farm.id else None
        )
        return out

    return await execute_idempotent(
        db,
        http_response=response,
        key=idempotency_key,
        farm_id=farm.id,
        actor_id=user.id,
        operation="finance.insurance.renew",
        payload=payload,
        path_identity={"policy_id": policy_id},
        success_status=200,
        response_type=InsurancePolicyOut,
        mutate=mutate,
    )


@router.post("/insurance/{policy_id}/claim")
async def claim_policy(
    policy_id: int,
    payload: InsuranceClaimIn,
    db: DbSession,
    user: CurrentUser,
    farm: CurrentFarm,
    perms: FinanceManage,
) -> InsurancePolicyOut:
    """Record a claim against a policy — the register's terminal event.

    A claim is a status fact, not a money movement: any payout the insurer
    actually settles belongs in the ledger (a manual income row), never
    fabricated here. Allowed from any unclaimed status, including lapsed —
    lapse ends the cover, not the claim window."""
    if not 1 <= policy_id <= MAX_INT32_ID:
        policy = None
    else:
        policy = await lock_insurance_policy(db, farm, policy_id)
    if policy is None or policy.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Insurance policy not found")
    claim_date = payload.claim_date or today(farm.timezone)
    try:
        require_farm_not_future(claim_date, farm, "claim date")
        await claim_insurance_policy(
            db,
            farm,
            policy,
            claim_date=claim_date,
            claimed_by_id=user.id,
        )
    except PolicyAlreadyClaimedError as exc:
        raise lifecycle_conflict(detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await db.commit()
    linked = await db.get(Animal, policy.animal_id) if policy.animal_id is not None else None
    out = InsurancePolicyOut.model_validate(policy)
    out.animal_tag = linked.tag_number if linked is not None and linked.farm_id == farm.id else None
    return out


@router.get("/insurance/{policy_id}/history")
async def insurance_policy_history(
    policy_id: int,
    db: DbSession,
    farm: CurrentFarm,
    perms: FinanceView,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
    offset: Annotated[int, Query(ge=0, le=MAX_PAGE_OFFSET)] = 0,
) -> InsurancePolicyHistoryOut:
    """Expose the immutable premium and claim audit trail for one policy.

    Premium rows are append-only and every renewal mints one, so the page is
    bounded exactly like the register/ledger lists; ``total`` carries the
    full count for honest pagination."""
    if not 1 <= policy_id <= MAX_INT32_ID:
        policy = None
    else:
        policy = (
            await db.execute(
                select(InsurancePolicy)
                .options(selectinload(InsurancePolicy.animal))
                .where(InsurancePolicy.id == policy_id, InsurancePolicy.farm_id == farm.id)
            )
        ).scalar_one_or_none()
    if policy is None or policy.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Insurance policy not found")
    premium_query = select(InsurancePremium).where(
        InsurancePremium.farm_id == farm.id,
        InsurancePremium.policy_id == policy.id,
    )
    total = (
        await db.execute(select(func.count()).select_from(premium_query.subquery()))
    ).scalar_one()
    premiums = list(
        (
            await db.execute(
                premium_query.order_by(InsurancePremium.recorded_on, InsurancePremium.id)
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return InsurancePolicyHistoryOut(
        policy=_policy_out(policy),
        premiums=[InsurancePremiumOut.model_validate(premium) for premium in premiums],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/animals/{animal_id}/lifetime-pnl")
async def animal_lifetime_pnl(
    animal_id: int,
    db: DbSession,
    farm: CurrentFarm,
    perms: FinanceView,
) -> LifetimePnlOut:
    """Lifetime money in/out for one animal on this farm (zero-safe)."""
    animal = await db.get(Animal, animal_id) if 1 <= animal_id <= MAX_INT32_ID else None
    if animal is None or animal.farm_id != farm.id:
        raise HTTPException(status_code=404, detail="Animal not found")
    pnl = await lifetime_pnl(db, farm, animal)
    return LifetimePnlOut(
        animal_id=animal.id,
        tag_number=animal.tag_number,
        purchase_cost=float(pnl["purchase_cost"]),
        health_cost=float(pnl["health_cost"]),
        insurance_premiums=float(pnl["insurance_premiums"]),
        sale_income=float(pnl["sale_income"]),
        net=float(pnl["net"]),
        note=str(pnl["note"]),
    )
