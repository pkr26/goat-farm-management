"""Feeding."""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Date as SqlDate
from sqlalchemy import Numeric, and_, case, cast, delete, exists, func, or_, select, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from ..models import (
    SHIFT_SPLIT,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketDefinition,
    BucketFeedSetting,
    BucketFeedSettingHistory,
    BucketMove,
    BucketRationChange,
    Farm,
    FeedFinishedStock,
    FeedingRecord,
    FeedingShift,
    FeedInventory,
    FeedRecipe,
    FeedRecipeLine,
    IngredientCategory,
    KiddingRecord,
    Sex,
    Transaction,
    TransactionCategory,
    TransactionType,
    WeightRecord,
)
from ..models.feed_rules import (
    AMOUNT_CLASS_DELIVERY_GESTATION_DAY,
    BUCK_BREEDING_SUPPLEMENT_KG,
    BUCKET_DMI_PCT_BW,
    BUCKET_PRIMARY_RECIPE,
    CREEP_BANDS,
    DEPENDENT_KID_MAX_AGE_DAYS,
    DRY_ROUGHAGE,
    DRY_ROUGHAGE_DM_FRACTION,
    DRY_ROUGHAGE_INGREDIENT,
    GOAT_BUCKET_KG_PER_HEAD,
    MALE_KIDS_STEP_UP_DAYS,
    OVERDUE_CREEP_BAND,
    PREGNANT_OR_LACTATING_DOE_BUCKETS,
    RECIPE_DISPLAY,
    SEEDED_RECIPE_DM_FRACTION,
    SHIFT_TIMES,
    WEANING_OVERDUE_NOTE,
    acidifier_acknowledgement_required,
    as_fed_at_equal_dm,
    creep_band_label,
    dm_scaled_as_fed_kg,
    recipe_dm_fraction,
    recipe_for_context,
)
from ..models.species import GOAT_PROFILE
from ..utils import DEFAULT_BUSINESS_TIMEZONE, MONEY_QUANTUM, money, today, utcnow
from .animals import born_in_quarantine_clause
from .feed_reorder import sync_feed_reorder_duty

KG_QUANTUM = Decimal("0.001")
MAX_LEDGER_AMOUNT = Decimal("1000000000.00")


def _positive_kg(value: float, label: str) -> float:
    """Return a finite positive quantity at the stock ledger's 0.001 kg precision."""
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be a positive finite number")
    rounded = Decimal(str(value)).quantize(KG_QUANTUM, rounding=ROUND_HALF_UP)
    if rounded <= 0:
        raise ValueError(f"{label} must be at least 0.001 kg after rounding")
    return float(rounded)


def _allocate_recipe_grams(weights: list[Decimal], total_grams: int) -> list[int]:
    """Apportion a finished batch as whole ingredient grams.

    Hamilton/largest-remainder allocation prevents independent line rounding
    from consuming more or less ingredient than the finished stock credited.
    Every configured positive ingredient must receive at least one gram. A
    batch whose ordinary apportionment leaves any ingredient at zero is rejected instead
    of silently distorting the recipe to force a representable mix.
    """
    if total_grams < len(weights):
        raise ValueError("Batch is too small to account for every ingredient at 0.001 kg precision")
    total_weight = sum(weights, Decimal(0))
    exact = [Decimal(total_grams) * weight / total_weight for weight in weights]
    allocated = [int(share.to_integral_value(rounding=ROUND_FLOOR)) for share in exact]
    unallocated = total_grams - sum(allocated)
    ranked = sorted(
        range(len(weights)),
        # An exactly tied residual gram goes to a zero-floor line first. This
        # has the same Hamilton rounding error as the canonical tie-break but
        # avoids rejecting a representable recipe merely because its smallest
        # ingredient sorts after an already-positive line.
        key=lambda index: (
            -(exact[index] - Decimal(allocated[index])),
            allocated[index] != 0,
            index,
        ),
    )
    for index in ranked[:unallocated]:
        allocated[index] += 1

    if any(grams == 0 for grams in allocated):
        raise ValueError("Batch is too small to account for every ingredient at 0.001 kg precision")

    return allocated


def _restock_money(qty_kg: float, price_per_kg: float | None) -> tuple[Decimal, Decimal] | None:
    """Validate and derive the exact unit price and total before any write."""
    if price_per_kg is None:
        return None
    if not math.isfinite(price_per_kg) or price_per_kg < 0:
        raise ValueError("Price must be a non-negative finite number")
    raw_price = Decimal(str(price_per_kg))
    if raw_price > MAX_LEDGER_AMOUNT:
        raise ValueError("Price cannot exceed ₹1,000,000,000.00 per kg")
    exact_price = money(raw_price)
    if raw_price > 0 and exact_price < MONEY_QUANTUM:
        raise ValueError("A positive price must round to at least ₹0.01 per kg")

    total_cost = money(Decimal(str(qty_kg)) * exact_price)
    if raw_price > 0 and total_cost < MONEY_QUANTUM:
        raise ValueError("A positive-price restock must total at least ₹0.01 after rounding")
    if total_cost > MAX_LEDGER_AMOUNT:
        raise ValueError("Restock cost cannot exceed ₹1,000,000,000.00")
    return exact_price, total_cost


def _shift_quantities(daily_kg: float) -> dict[FeedingShift, float]:
    """Allocate whole grams by the configured shift percentages.

    Independent rounding can lose or invent feed for tiny rations. Largest-
    remainder allocation preserves the exact displayed daily total and keeps
    the configured 40/20/40 proportions as close as gram precision
    allows, with enum order as the deterministic tie-breaker.
    """
    total_units = int(
        (Decimal(str(daily_kg)) / KG_QUANTUM).to_integral_value(rounding=ROUND_HALF_UP)
    )
    weighted = [
        (shift, total_units * int(Decimal(str(pct)) * 100)) for shift, pct in SHIFT_SPLIT.items()
    ]
    allocated = {shift: numerator // 100 for shift, numerator in weighted}
    missing = total_units - sum(allocated.values())
    ranked = sorted(
        enumerate(weighted),
        key=lambda item: (-(item[1][1] % 100), item[0]),
    )
    for _index, (shift, _numerator) in ranked[:missing]:
        allocated[shift] += 1
    return {shift: float(Decimal(units) * KG_QUANTUM) for shift, units in allocated.items()}


def recipe_for_animal(
    animal: Animal,
    ref: date | None = None,
    timezone_name: str = DEFAULT_BUSINESS_TIMEZONE,
    *,
    bucket_days: int | None = None,
    is_dependent_kid: bool = False,
    late_pregnant_or_nursing: bool = False,
) -> str:
    """Which TMR recipe applies to this animal today (SPEC allocation rules).

    Pure python (stays synchronous); only tests call it, the live plan being
    the SQL twin in ``feeding_plan_with_rations``. Callers may provide
    SQL-derived ``bucket_days``; otherwise date-sensitive buckets read the
    animal's loaded bucket history. ``is_dependent_kid`` marks an unweaned
    kid still with its dam in RECOVERY, or a young kid born in QUARANTINE
    that has never left it: its ration is the CREEP line, not an adult TMR
    or the arrival stover. ``late_pregnant_or_nursing`` marks a QUARANTINE
    doe at gestation day 100 or more of an open pregnancy, or nursing kids
    born there: she eats LACTATING_60_40 once the arrival rest days (dry
    stover only) are over. Neither flag is derived here: the caller reads
    the animal's kids and pregnancy. In MALE_KIDS the step-up
    (decision-7-extras) reads the latest bucket move: a real move in
    (``from_bucket`` set) starts it, an import's own first placement (or no
    recorded move) does not."""
    ref = ref or today(timezone_name)
    bucket = animal.current_bucket
    if bucket in (Bucket.QUARANTINE.value, Bucket.RESTING.value, Bucket.MALE_KIDS.value):
        bucket_days = (
            animal.days_in_current_bucket_on(ref, timezone_name)
            if bucket_days is None
            else bucket_days
        )
    latest_move = animal.last_bucket_move
    return recipe_for_context(
        bucket,
        animal.effective_dob,
        ref,
        bucket_days or 0,
        is_dependent_kid=is_dependent_kid,
        late_pregnant_or_nursing=late_pregnant_or_nursing,
        moved_in=latest_move is not None and latest_move.from_bucket is not None,
    )


def _grams(value: Decimal) -> float:
    return float(value.quantize(KG_QUANTUM, rounding=ROUND_HALF_UP))


async def get_daily_kg_per_head(db: AsyncSession, farm_id: int, bucket_code: str) -> float:
    override_result = await db.execute(
        select(BucketFeedSetting).where(
            BucketFeedSetting.farm_id == farm_id, BucketFeedSetting.bucket == bucket_code
        )
    )
    override = override_result.scalars().first()
    if override:
        return override.daily_kg_per_head
    definition_result = await db.execute(
        select(BucketDefinition).where(BucketDefinition.code == bucket_code)
    )
    definition = definition_result.scalars().first()
    return definition.daily_kg_per_head if definition else 1.2


# A concurrent writer can win the first insert or remove the row between the
# probe and the write; each retry re-reads the committed row under lock.
_SETTING_WRITE_ATTEMPTS = 3


def _setting_kg(kg: float) -> Decimal:
    """A ration as stored: whole grams (NUMERIC(15, 3), half up)."""
    return Decimal(str(kg)).quantize(KG_QUANTUM, rounding=ROUND_HALF_UP)


async def set_daily_kg_per_head(
    db: AsyncSession,
    farm_id: int,
    bucket_code: str,
    kg: float,
    *,
    actor_id: int | None = None,
) -> bool:
    """Fix the bucket's per-head daily ration (kg as fed) for its adult lines.

    Attributed to ``actor_id``. A real change also appends a SET history row;
    re-saving the stored value changes nothing (no history row, and the
    attribution of the last real change is kept). Returns whether the stored
    value changed.

    Concurrency: the existing row is locked (FOR UPDATE) so the history's
    ``previous_kg`` is the value actually replaced. A first save inserts
    with ON CONFLICT DO NOTHING — never an IntegrityError 500 on
    uq_feed_setting_per_bucket. If a concurrent first save won, that insert
    waited for the winner to commit and the retry updates the winner's row
    under lock, recording its value as the previous one.
    """
    new_kg = _setting_kg(kg)
    scope = (BucketFeedSetting.farm_id == farm_id, BucketFeedSetting.bucket == bucket_code)
    for _attempt in range(_SETTING_WRITE_ATTEMPTS):
        current = (
            await db.execute(
                select(BucketFeedSetting)
                .where(*scope)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        previous_kg: Decimal | None = None
        if current is not None:
            previous_kg = _setting_kg(current.daily_kg_per_head)
            if previous_kg == new_kg:
                return False
            current.daily_kg_per_head = float(new_kg)
            current.updated_by_id = actor_id
            current.updated_at = utcnow()
        else:
            inserted = (
                await db.execute(
                    pg_insert(BucketFeedSetting)
                    .values(
                        farm_id=farm_id,
                        bucket=bucket_code,
                        daily_kg_per_head=float(new_kg),
                        updated_by_id=actor_id,
                        updated_at=utcnow(),
                    )
                    .on_conflict_do_nothing(constraint="uq_feed_setting_per_bucket")
                    .returning(BucketFeedSetting.id)
                )
            ).scalar_one_or_none()
            if inserted is None:
                continue
        db.add(
            BucketFeedSettingHistory(
                farm_id=farm_id,
                bucket=bucket_code,
                previous_kg=None if previous_kg is None else float(previous_kg),
                new_kg=float(new_kg),
                reason=BucketRationChange.SET.value,
                changed_by_id=actor_id,
            )
        )
        await db.flush()
        return True
    raise RuntimeError(f"Could not save the {bucket_code} ration: concurrent writers kept racing")


async def clear_daily_kg_per_head(
    db: AsyncSession, farm_id: int, bucket_code: str, *, actor_id: int | None = None
) -> bool:
    """Return the bucket to the automatic ration (RESET, attributed).

    One DELETE ... RETURNING both locks and removes the row, so two concurrent
    resets record one RESET: the loser finds nothing. Returns False when the
    bucket had no farm setting."""
    cleared = (
        await db.execute(
            delete(BucketFeedSetting)
            .where(BucketFeedSetting.farm_id == farm_id, BucketFeedSetting.bucket == bucket_code)
            .returning(BucketFeedSetting.daily_kg_per_head)
        )
    ).scalar_one_or_none()
    if cleared is None:
        return False
    db.add(
        BucketFeedSettingHistory(
            farm_id=farm_id,
            bucket=bucket_code,
            previous_kg=float(_setting_kg(cleared)),
            new_kg=None,
            reason=BucketRationChange.RESET.value,
            changed_by_id=actor_id,
        )
    )
    await db.flush()
    return True


async def feeding_plan(
    db: AsyncSession, farm: Farm, ref: date | None = None
) -> list[dict[str, Any]]:
    """Today's plan lines (see ``feeding_plan_with_rations``)."""
    lines, _rations = await feeding_plan_with_rations(db, farm, ref)
    return lines


async def feeding_plan_with_rations(
    db: AsyncSession, farm: Farm, ref: date | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Today's plan: one line per (bucket, recipe, creep band, breeding sex,
    MALE_KIDS step-up, amount class) with headcount, per-head kg as fed and
    the 40/20/40 shift split; and the farm's ration settings, one row per
    bucket that has a fixed setting or an archived value to restore, whether
    or not it has animals today (a bucket with no animals has no line, yet
    its setting must stay resettable).

    feeding-fu-05: a QUARANTINE doe on LACTATING_60_40 (nursing kids born
    there, or at gestation day 100 or more) is fed her amount class's ration
    on a line of its own, segment AMOUNT_CLASS: RECOVERY when nursing,
    DELIVERY from gestation day 135, PREGNANCY_LATE otherwise. The line takes
    that pen's seeded amount, dry-matter intake, clamp anchor and farm
    setting (a fixed QUARANTINE ration does not apply to it); it is not
    editable, since its ration is edited on that pen. The QUARANTINE
    dry-stover line counts its late-pregnant does (``late_pregnant_heads``).

    The AUTOMATIC ration is planned on a dry-matter basis. When any animal on
    a line at least weaning_days old (or of unknown age) is weighed, the
    line's mean latest weight over those animals x the bucket's DMI% gives kg
    of dry matter per head, divided by the line recipe's DM fraction to give
    kg as fed, clamped to [0.5x, 2x] the seeded default purely as a guard
    against implausible weights. A younger kid on an adult line (an orphan,
    or one whose dam has left RECOVERY) is billed as a head but does not
    price the line, as before feeding-01. An unweighed line gets the seeded
    default converted to the line's recipe at equal dry matter.

    A farm setting for the bucket FIXES the per-head amount (kg as fed) of
    its adult lines — segments ALL, FEMALE and STEP_UP, weighed or not, and
    the AMOUNT_CLASS lines of its class in QUARANTINE —
    and the BREEDING buck line is that amount plus its supplement, added once.
    Creep lines never read it: they follow the age ramp. Every line reports
    whether it is editable (ALL/FEMALE/STEP_UP only), where its amount came
    from, the automatic amount, its dry matter per head, its recipe's DM %
    and, when weighed, its dry-matter target. A bucket whose setting was archived
    by the feeding-02 migration, and not acted on since, offers the archived
    value for restore."""
    ref = ref or today(farm.timezone)
    # A correlated LATERAL LIMIT 1 reads at most the latest movement per active
    # animal. The previous selectinload hydrated every historical BucketMove,
    # so memory and wire volume grew with the farm's lifetime movement count.
    latest_move = (
        select(BucketMove.effective_date, BucketMove.from_bucket)
        .where(BucketMove.animal_id == Animal.id)
        .order_by(BucketMove.moved_at.desc(), BucketMove.id.desc())
        .limit(1)
        .correlate(Animal)
        .lateral("latest_bucket_move")
    )
    # Date-bounded latest weighing, same LATERAL LIMIT 1 idiom the buckets
    # board and breeding candidates use. The birth-weight fallback is
    # deliberately NOT applied: only real scale readings scale a ration, and
    # animals without one simply drop out of their plan line's mean.
    latest_weight = (
        select(WeightRecord.weight_kg)
        .where(WeightRecord.animal_id == Animal.id, WeightRecord.date <= ref)
        .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
        .limit(1)
        .correlate(Animal)
        .lateral("latest_weight_record")
    )
    created_date = cast(
        func.timezone(farm.timezone, func.timezone("UTC", Animal.created_at)),
        SqlDate,
    )
    bucket_started_date = func.coalesce(latest_move.c.effective_date, created_date)
    bucket_days = func.greatest(ref - bucket_started_date, 0)
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    age_days = func.coalesce(ref - effective_dob, 999)
    bucket = Animal.current_bucket
    # A dependent kid (goat farms): still with its dam — the dam is ACTIVE
    # and herself in RECOVERY in this same plan — and provably younger than
    # DEPENDENT_KID_MAX_AGE_DAYS (the doe first-service age). The bound is
    # NOT the day-60 weaning age: a kid whose weaning duty is late, or a weak
    # kid held back, is still with its dam and stays on creep (the overdue
    # band below) until it actually leaves RECOVERY, instead of being billed
    # the doe's lactating TMR. Everything else in RECOVERY — the doe, an
    # imported adult placed there, or a farm-born doe who kidded while her
    # own dam is concurrently in RECOVERY (she is at least ~15 months old) —
    # is billed as an adult: a lactating dam must never get the kid's creep
    # line. Unknown DOB (age 999) reads as an adult.
    weaning_days = GOAT_PROFILE.weaning_days
    dam_animal = aliased(Animal)
    is_dependent_kid = and_(
        Animal.dam_id.is_not(None),
        age_days < DEPENDENT_KID_MAX_AGE_DAYS,
        exists(
            select(1).where(
                dam_animal.id == Animal.dam_id,
                dam_animal.farm_id == farm.id,
                dam_animal.status == AnimalStatus.ACTIVE.value,
                dam_animal.current_bucket == Bucket.RECOVERY.value,
            )
        ),
    )
    # breeding-01: a doe bought in kid can be late in pregnancy, or kid,
    # during her 45-day quarantine. A young kid born there that has never
    # left it (born_in_quarantine_clause) is on creep with or without its
    # dam, never on the adult ration or the arrival stover. A farm-born
    # animal put into quarantine later (an owner's override, say to isolate
    # a coughing grower) is no such kid: it gets the quarantine ration, as
    # before. A doe nursing kids born there, or at gestation day 100 or
    # later of an open pregnancy, gets the late-pregnancy and lactation
    # ration once the arrival rest days are over (recipe_for_context twin),
    # at her amount class's rate (feeding-fu-05, amount_class below).
    quarantine_kid = and_(born_in_quarantine_clause(), age_days < DEPENDENT_KID_MAX_AGE_DAYS)
    nursing_kid = aliased(Animal)
    nursing_in_quarantine = exists(
        select(1).where(
            nursing_kid.dam_id == Animal.id,
            nursing_kid.farm_id == farm.id,
            nursing_kid.status == AnimalStatus.ACTIVE.value,
            born_in_quarantine_clause(nursing_kid),
            func.coalesce(
                ref - func.coalesce(nursing_kid.date_of_birth, nursing_kid.estimated_dob), 999
            )
            < DEPENDENT_KID_MAX_AGE_DAYS,
        )
    )
    open_pregnancy_scope = (
        BreedingRecord.farm_id == farm.id,
        BreedingRecord.doe_id == Animal.id,
        BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
        KiddingRecord.id.is_(None),
    )
    late_pregnancy = exists(
        select(1)
        .select_from(BreedingRecord)
        .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
        .where(
            *open_pregnancy_scope,
            BreedingRecord.breeding_date <= ref - timedelta(days=GOAT_PROFILE.pregnancy_late_day),
        )
    )
    # feeding-fu-05: the gestation day on ``ref`` of her latest open
    # pregnancy (the same confirmed, unkidded records late_pregnancy reads;
    # an estimated service date counts), NULL without one. Read only for a
    # QUARANTINE doe on the 60:40 (the amount class below).
    open_service_date = (
        select(BreedingRecord.breeding_date)
        .select_from(BreedingRecord)
        .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
        .where(*open_pregnancy_scope, BreedingRecord.breeding_date <= ref)
        .order_by(BreedingRecord.breeding_date.desc(), BreedingRecord.id.desc())
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    gestation_day = ref - open_service_date
    # decision-7-extras (UI decision 7): a male over 90 days old MOVED INTO
    # MALE_KIDS (the latest move came from a bucket: the day-45 release, the
    # FOUNDATION clean-up move, a late or orphan weaning) eats the
    # frame-builder 60:40 for his first MALE_KIDS_STEP_UP_DAYS days there
    # before the 50:50 finisher. An import's own first placement (from no
    # bucket) is no move in: a grower entered at go-live is already on the
    # finisher. The pure twin is models.feed_rules.male_kids_step_up.
    step_up = and_(
        bucket == Bucket.MALE_KIDS.value,
        latest_move.c.from_bucket.is_not(None),
        bucket_days < MALE_KIDS_STEP_UP_DAYS,
        age_days > 90,
    )
    recipe_code = case(
        (
            (bucket == Bucket.QUARANTINE.value) & quarantine_kid,
            "CREEP",
        ),
        (
            (bucket == Bucket.QUARANTINE.value) & (bucket_days < 3),
            DRY_ROUGHAGE,
        ),
        (
            (bucket == Bucket.QUARANTINE.value) & or_(late_pregnancy, nursing_in_quarantine),
            "LACTATING_60_40",
        ),
        (bucket == Bucket.QUARANTINE.value, "MAINTENANCE_75_25"),
        (
            (bucket == Bucket.RECOVERY.value) & is_dependent_kid,
            "CREEP",
        ),
        (
            bucket.in_(
                (
                    Bucket.FOUNDATION.value,
                    Bucket.FEMALE_KIDS.value,
                    Bucket.PREGNANCY_LATE.value,
                    Bucket.RECOVERY.value,
                    Bucket.DELIVERY.value,
                )
            ),
            "LACTATING_60_40",
        ),
        (
            bucket.in_((Bucket.BREEDING.value, Bucket.PREGNANCY_EARLY.value)),
            "MAINTENANCE_75_25",
        ),
        (
            (bucket == Bucket.RESTING.value) & (bucket_days >= 10),
            "FLUSH_70_30",
        ),
        (bucket == Bucket.RESTING.value, "MAINTENANCE_75_25"),
        (
            (bucket == Bucket.MALE_KIDS.value) & (age_days <= 90),
            "LACTATING_60_40",
        ),
        (step_up, "LACTATING_60_40"),
        (bucket == Bucket.MALE_KIDS.value, "FATTENING_50_50"),
        else_="MAINTENANCE_75_25",
    )
    # Creep age band, generated from the same CREEP_BANDS table as the pure
    # creep_daily_kg twin in models.feed_rules (creep_band_label(lo) returns
    # exactly the label of the band starting at lo). Past weaning age a CREEP
    # row (always a kid with its dam, below the dependent-kid bound) takes the
    # terminal overdue band, the twin's creep_band_for(age, with_dam=True).
    # NULL on every non-CREEP row so ordinary buckets never split by age, and
    # NULL on a CREEP row below creep_start_days — a milk-fed kid produces no
    # creep line at all.
    overdue_band_label, overdue_band_kg = OVERDUE_CREEP_BAND
    band_by_age = case(
        *[
            (age_days.between(band_start, band_end), creep_band_label(band_start))
            for band_start, band_end, _kg in CREEP_BANDS
        ],
        (age_days > weaning_days, overdue_band_label),
        else_=None,
    )
    creep_band = case((recipe_code == "CREEP", band_by_age), else_=None)
    # feeding-fu-05: the amount class of a QUARANTINE doe on the 60:40 — the
    # pen whose amount, intake and farm setting she is fed: RECOVERY when
    # nursing kids born there, DELIVERY from the DELIVERY move's gestation
    # day (135), PREGNANCY_LATE from day 100. NULL on every other row, so the
    # stover days, the kids' creep and every other pen keep their own amount.
    # A CASE evaluates its WHENs in order, so the recipe CASE and its EXISTS
    # probes are evaluated again only for QUARANTINE rows. The pure twin is
    # models.feed_rules.amount_class_for.
    amount_class = case(
        (bucket != Bucket.QUARANTINE.value, None),
        (recipe_code != "LACTATING_60_40", None),
        (nursing_in_quarantine, Bucket.RECOVERY.value),
        (gestation_day >= AMOUNT_CLASS_DELIVERY_GESTATION_DAY, Bucket.DELIVERY.value),
        (late_pregnancy, Bucket.PREGNANCY_LATE.value),
        else_=None,
    )
    # D2: a doe at gestation day 100 or more still on the arrival rest days'
    # dry stover (Q14 leaves those days the vet's call). Counted on that line.
    late_pregnant_rest = case(
        (bucket != Bucket.QUARANTINE.value, False),
        (recipe_code != DRY_ROUGHAGE, False),
        else_=late_pregnancy,
    )
    # Sex splits the BREEDING bucket only: bucks carry the mating-season
    # supplement, so they need their own line. Every other bucket ignores
    # sex (empty string groups both together, as before).
    breeding_sex = case((bucket == Bucket.BREEDING.value, Animal.sex), else_="")
    contexts = (
        select(
            bucket.label("bucket"),
            recipe_code.label("recipe_code"),
            creep_band.label("creep_band"),
            breeding_sex.label("breeding_sex"),
            # The step-up males price their own line: averaged with the
            # 61-90-day home kids on the same 60:40, 25 kg bought males and
            # 14 kg kids would under-feed the males and over-feed the kids.
            func.coalesce(step_up, False).label("step_up"),
            # feeding-fu-05: a classed doe prices and is billed on her own
            # line, never averaged with the quarantine maintenance does.
            amount_class.label("amount_class"),
            func.coalesce(late_pregnant_rest, False).label("late_pregnant_rest"),
            latest_weight.c.weight_kg.label("weight_kg"),
            age_days.label("age_days"),
        )
        # select_from pins the join chain's left side: with two correlated
        # LATERALs SQLAlchemy cannot infer which FROM each join attaches to.
        .select_from(Animal)
        .outerjoin(latest_move, true())
        .outerjoin(latest_weight, true())
        .where(Animal.farm_id == farm.id, Animal.status == AnimalStatus.ACTIVE.value)
        .subquery("feeding_contexts")
    )
    groups = (
        await db.execute(
            select(
                contexts.c.bucket,
                contexts.c.recipe_code,
                contexts.c.creep_band,
                contexts.c.breeding_sex,
                contexts.c.step_up,
                contexts.c.amount_class,
                func.count().label("heads"),
                # D2: the late-pregnant does on the QUARANTINE stover line,
                # in the same GROUP BY (no extra line, no amount change).
                func.count().filter(contexts.c.late_pregnant_rest).label("late_pregnant_heads"),
                # The line's OWN mean latest weight, over the animals that
                # have a weighing (avg skips NULLs; NULL when none is
                # weighed). It is grouped by exactly the classification that
                # puts an animal on the line, so a creep kid never prices
                # its dam's TMR and the BREEDING bucks never price the does.
                # A kid younger than weaning age that is NOT on a creep line
                # (an orphan, or one whose dam has left RECOVERY) eats from
                # an adult line and is billed as a head there, but its
                # weight must not drag the line's ration down: the FILTER
                # keeps the pre-feeding-01 rule, animals at least
                # weaning_days old (unknown age reads 999, a presumptive
                # adult). Computed here rather than by a second bucket-wide
                # query so the movement LATERAL stays in exactly one
                # statement.
                func.avg(contexts.c.weight_kg)
                .filter(contexts.c.age_days >= weaning_days)
                .label("mean_weight"),
            )
            # A dependent kid younger than the creep start is milk-fed: its
            # CREEP row carries no band and must not surface as a line (nor
            # fall through to the dam's lactating TMR).
            .where(or_(contexts.c.recipe_code != "CREEP", contexts.c.creep_band.is_not(None)))
            .group_by(
                contexts.c.bucket,
                contexts.c.recipe_code,
                contexts.c.creep_band,
                contexts.c.breeding_sex,
                contexts.c.step_up,
                contexts.c.amount_class,
            )
            .order_by(contexts.c.bucket, contexts.c.recipe_code)
        )
    ).all()
    # Creep line kg per band label, from the same table the SQL CASE used.
    creep_kg_by_band = {
        creep_band_label(band_start): kg for band_start, _band_end, kg in CREEP_BANDS
    }
    creep_kg_by_band[overdue_band_label] = overdue_band_kg

    # Each configured recipe's dry-matter fraction, from its as-fed lines in
    # one query. The virtual quarantine ration is the dry stover alone; a
    # recipe missing from the catalog falls back to its seeded composition.
    recipe_line_rows = (
        await db.execute(
            select(FeedRecipe.code, FeedRecipeLine.kg_per_100kg, FeedRecipeLine.category).join(
                FeedRecipeLine, FeedRecipeLine.recipe_id == FeedRecipe.id
            )
        )
    ).all()
    lines_by_recipe: dict[str, list[tuple[float, str]]] = {}
    for code, kg_per_100kg, category in recipe_line_rows:
        lines_by_recipe.setdefault(code, []).append((kg_per_100kg, category))
    dm_by_recipe: dict[str, Decimal] = dict(SEEDED_RECIPE_DM_FRACTION)
    dm_by_recipe.update(
        {code: recipe_dm_fraction(recipe_lines) for code, recipe_lines in lines_by_recipe.items()}
    )
    dm_by_recipe[DRY_ROUGHAGE] = DRY_ROUGHAGE_DM_FRACTION

    # Bulk queries above, then the seeded definitions and the farm's
    # settings — joined in Python, no per-bucket awaits.
    definitions = list((await db.execute(select(BucketDefinition))).scalars())
    order = {d.code: d.sort_order for d in definitions}
    seeded_kg_by_bucket: dict[str, float] = dict(GOAT_BUCKET_KG_PER_HEAD)
    seeded_kg_by_bucket.update({d.code: d.daily_kg_per_head for d in definitions})
    settings_result = await db.execute(
        select(BucketFeedSetting).where(BucketFeedSetting.farm_id == farm.id)
    )
    setting_by_bucket = {setting.bucket: setting for setting in settings_result.scalars()}
    # Each bucket's latest ration change, in insertion (id) order: the
    # migration's archive rows are stamped by the database clock and later
    # changes by the app's, so the timestamps alone could misorder them. A
    # LEGACY_RESET that is still the latest (the farm has neither re-fixed nor
    # reset that bucket since the feeding-02 migration archived it) is
    # offered back for restore.
    latest_changes = (
        await db.execute(
            select(
                BucketFeedSettingHistory.bucket,
                BucketFeedSettingHistory.reason,
                BucketFeedSettingHistory.previous_kg,
                BucketFeedSettingHistory.changed_at,
            )
            .where(BucketFeedSettingHistory.farm_id == farm.id)
            .distinct(BucketFeedSettingHistory.bucket)
            .order_by(BucketFeedSettingHistory.bucket, BucketFeedSettingHistory.id.desc())
        )
    ).all()
    archived_by_bucket = {
        change_bucket: (previous_kg, changed_at)
        for change_bucket, reason, previous_kg, changed_at in latest_changes
        if reason == BucketRationChange.LEGACY_RESET.value
        and previous_kg is not None
        and change_bucket not in setting_by_bucket
    }
    lines = []
    for (
        bucket_code,
        recipe_code,
        band,
        sex,
        stepping_up,
        line_class,
        heads,
        late_heads,
        line_mean,
    ) in sorted(
        groups,
        # The ALL line before the step-up line of the same ration, and before
        # the amount-class lines of the same ration (in board order).
        key=lambda row: (
            order.get(row[0], 99),
            row[1],
            row[3] or "",
            bool(row[4]),
            -1 if row[5] is None else order.get(row[5], 99),
        ),
    ):
        note: str | None = None
        weaning_overdue = False
        mean_weight_kg: float | None = None
        dmi_target: Decimal | None = None
        line_dm = dm_by_recipe.get(recipe_code)
        is_buck_line = bucket_code == Bucket.BREEDING.value and sex == Sex.M.value
        # feeding-fu-05: the pen whose rate this line is fed — its amount
        # class for a classed quarantine doe, else its own bucket.
        rate_bucket = line_class or bucket_code
        # Only bucket-rate (adult) lines follow a farm setting; the buck line
        # follows it too, with its supplement on top. A classed line follows
        # its class pen's setting, never QUARANTINE's.
        setting = setting_by_bucket.get(rate_bucket) if recipe_code != "CREEP" else None
        archived = archived_by_bucket.get(rate_bucket) if recipe_code != "CREEP" else None
        if recipe_code == "CREEP":
            # Creep is a per-kid allowance stepped up by age band (the pure
            # creep_daily_kg twin reads the same table), not a bucket rate,
            # and is never weight-scaled.
            kg_per_head = creep_kg_by_band[band]
            basis = "flat"
            if band == overdue_band_label:
                # Kids past weaning age still with their dam: the weaning duty
                # is late (or weak kids are held back). Say so on the line.
                weaning_overdue = True
                note = WEANING_OVERDUE_NOTE
        else:
            # The seeded default is kg as fed of the bucket's primary
            # recipe; another recipe the bucket is fed (quarantine stover,
            # the RESTING flush, the frame-builder kids' 60:40) carries the
            # same dry matter, so it is re-expressed in that recipe's kg.
            # Every bucket has a seeded default (GOAT_BUCKET_KG_PER_HEAD): a
            # missing one is a loud error, never a silent made-up amount.
            # A classed quarantine doe (feeding-fu-05) takes her class pen's
            # default, intake and clamp anchor; every class's primary recipe
            # is the 60:40 she eats, so there is nothing to convert.
            seeded_kg = seeded_kg_by_bucket[rate_bucket]
            primary_dm = dm_by_recipe.get(BUCKET_PRIMARY_RECIPE.get(rate_bucket, recipe_code))
            seeded_anchor: Decimal = Decimal(str(seeded_kg))
            seeded_line_kg = seeded_kg
            if line_dm is not None and primary_dm is not None and primary_dm != line_dm:
                seeded_anchor = seeded_anchor * primary_dm / line_dm
                seeded_line_kg = as_fed_at_equal_dm(seeded_kg, primary_dm, line_dm)
            dmi_pct = BUCKET_DMI_PCT_BW.get(rate_bucket)
            if line_mean is not None and dmi_pct is not None and line_dm is not None:
                # At least one animal on the line is weighed: dry matter from
                # its mean weight, converted to this recipe's kg as fed. The
                # clamp is anchored on the seeded default, never on a farm
                # setting: it only guards the automatic amount against an
                # implausible scale reading.
                mean_weight_kg = float(line_mean)
                kg_per_head = dm_scaled_as_fed_kg(mean_weight_kg, dmi_pct, line_dm, seeded_anchor)
                dmi_target = Decimal(str(mean_weight_kg)) * Decimal(str(dmi_pct)) / Decimal(100)
                basis = "weight"
            else:
                kg_per_head = seeded_line_kg
                basis = "flat"
        automatic_kg_per_head = kg_per_head
        if setting is not None:
            # The farm fixed this bucket's adult amount, as typed (kg as fed
            # of whichever recipe the line is on). The weighed facts above
            # stay reported, so a fixed amount below the line's dry-matter
            # need can be flagged.
            kg_per_head = setting.daily_kg_per_head
            basis = "flat"
        supplement_kg: float | None = None
        if is_buck_line:
            # Breeding-season condition supplement for the bucks, on top of
            # whatever the bucket resolved to (automatic or fixed) — once.
            supplement_kg = BUCK_BREEDING_SUPPLEMENT_KG
            supplement = Decimal(str(BUCK_BREEDING_SUPPLEMENT_KG))
            kg_per_head = float(Decimal(str(kg_per_head)) + supplement)
            automatic_kg_per_head = float(Decimal(str(automatic_kg_per_head)) + supplement)
            note = f"includes {BUCK_BREEDING_SUPPLEMENT_KG:g} kg breeding-season supplement"
        daily_kg = float(
            (Decimal(heads) * Decimal(str(kg_per_head))).quantize(
                KG_QUANTUM, rounding=ROUND_HALF_UP
            )
        )
        shift_quantities = _shift_quantities(daily_kg)
        if bucket_code == Bucket.BREEDING.value and sex == Sex.F.value:
            segment = "FEMALE"
            segment_identity = "sex:F"
        elif is_buck_line:
            segment = "MALE"
            segment_identity = "sex:M"
        elif line_class is not None:
            # feeding-fu-05: a quarantined doe nursing or late in pregnancy,
            # fed her class pen's amount. Same ration (allocation) as any
            # other QUARANTINE 60:40 line; edited on the class pen.
            segment = "AMOUNT_CLASS"
            segment_identity = f"class:{line_class}"
        elif recipe_code == "CREEP":
            segment = "CREEP_BAND"
            segment_identity = f"creep:{band}"
        elif stepping_up:
            # decision-7-extras: the males moved in, on their first
            # MALE_KIDS_STEP_UP_DAYS days of 60:40. Dispensing still knows
            # the ration by bucket and recipe, so allocation_id is shared
            # with the ALL line of the same ration.
            segment = "STEP_UP"
            segment_identity = "stepup"
        else:
            segment = "ALL"
            segment_identity = "all"
        allocation_id = f"{bucket_code}:{recipe_code}"
        lines.append(
            {
                "line_id": f"{allocation_id}:{segment_identity}",
                "allocation_id": allocation_id,
                "segment": segment,
                "bucket": bucket_code,
                "recipe_code": recipe_code,
                "recipe_name": RECIPE_DISPLAY.get(recipe_code, recipe_code),
                "heads": heads,
                "kg_per_head": kg_per_head,
                "daily_kg": daily_kg,
                "shifts": [
                    {
                        "shift": shift.value,
                        "pct": int(pct * 100),
                        "kg": shift_quantities[shift],
                        "time": SHIFT_TIMES[shift.value],
                    }
                    for shift, pct in SHIFT_SPLIT.items()
                ],
                "creep_band": band if recipe_code == "CREEP" else None,
                "basis": basis,
                "mean_weight_kg": mean_weight_kg,
                "note": note,
                "dm_kg_per_head": (
                    _grams(Decimal(str(kg_per_head)) * line_dm) if line_dm is not None else None
                ),
                "recipe_dm_pct": (
                    float((line_dm * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                    if line_dm is not None
                    else None
                ),
                "dmi_target_kg_per_head": _grams(dmi_target) if dmi_target is not None else None,
                "weaning_overdue": weaning_overdue,
                # Only a bucket-rate line can be edited: a creep line shows the
                # age-ramp allowance and the buck line the base + supplement,
                # neither of which is the bucket's setting. The step-up line
                # follows the bucket's setting like the ALL lines. An
                # amount-class line follows its class pen's setting, which is
                # edited on that pen. Its setting and archived fields below
                # describe that pen's ration.
                "editable": segment in ("ALL", "FEMALE", "STEP_UP"),
                "amount_class": line_class,
                # D2: only the QUARANTINE dry-stover line, and only when it
                # holds a doe at gestation day 100 or more.
                "late_pregnant_heads": (
                    late_heads
                    if bucket_code == Bucket.QUARANTINE.value
                    and recipe_code == DRY_ROUGHAGE
                    and late_heads
                    else None
                ),
                "setting_source": "override" if setting is not None else "default",
                "setting_kg_per_head": (setting.daily_kg_per_head if setting is not None else None),
                "setting_updated_at": setting.updated_at if setting is not None else None,
                "automatic_kg_per_head": automatic_kg_per_head,
                "supplement_kg": supplement_kg,
                "archived_setting_kg_per_head": archived[0] if archived is not None else None,
                "archived_setting_at": archived[1] if archived is not None else None,
            }
        )
    # Every bucket the farm has fixed, or whose archived legacy value is still
    # on offer — with or without animals today, in board order — so a fixed
    # ration of an empty bucket (or of a buck-only one) can still be reset or
    # restored. ``default_kg_per_head`` is what an unweighed head of the
    # bucket gets on the automatic ration (kg as fed of its primary recipe).
    rations = [
        {
            "bucket": bucket_code,
            "setting_kg_per_head": (
                setting_by_bucket[bucket_code].daily_kg_per_head
                if bucket_code in setting_by_bucket
                else None
            ),
            "setting_updated_at": (
                setting_by_bucket[bucket_code].updated_at
                if bucket_code in setting_by_bucket
                else None
            ),
            "archived_setting_kg_per_head": (
                archived_by_bucket[bucket_code][0] if bucket_code in archived_by_bucket else None
            ),
            "archived_setting_at": (
                archived_by_bucket[bucket_code][1] if bucket_code in archived_by_bucket else None
            ),
            "default_kg_per_head": seeded_kg_by_bucket[bucket_code],
            "supplement_kg": (
                BUCK_BREEDING_SUPPLEMENT_KG if bucket_code == Bucket.BREEDING.value else None
            ),
        }
        for bucket_code in sorted(
            {*setting_by_bucket, *archived_by_bucket},
            key=lambda code: (order.get(code, 99), code),
        )
    ]
    return lines, rations


class InsufficientFeedError(Exception):
    """Stock is short. ``shortages`` are the English lines of the detail.

    A dispense refused for short ready-mixed stock also names the recipe and
    the kg needed and on hand (frontend-02, UI-017), so the API can send the
    FEED_SHORTAGE reason a client translates; the ingredient shortages of a
    mix and of the direct-fed dry roughage leave them None.
    """

    def __init__(
        self,
        shortages: list[str],
        *,
        recipe_code: str | None = None,
        needed_kg: Decimal | None = None,
        available_kg: Decimal | None = None,
    ):
        self.shortages = shortages
        self.recipe_code = recipe_code
        self.needed_kg = needed_kg
        self.available_kg = available_kg
        super().__init__("; ".join(shortages))


# One fixed sentence (no interpolation) so clients can localize it byte-exact.
ACIDIFIER_FOR_DOES_DETAIL = (
    "This ration contains ammonium chloride (a urine acidifier for male kids) and this "
    "bucket can hold pregnant or lactating does, who must not be fed it. If it was really "
    "fed, record it again with acidifier_acknowledged set to true."
)


class AcidifierForDoesError(Exception):
    """A urinary-acidifier recipe recorded for a bucket that may hold a
    pregnant or lactating doe, without the explicit acknowledgement."""

    def __init__(self) -> None:
        super().__init__(ACIDIFIER_FOR_DOES_DETAIL)


async def require_acidifier_acknowledgement(
    db: AsyncSession, bucket: str, recipe_code: str | None, *, acknowledged: bool
) -> None:
    """Refuse (AcidifierForDoesError) recording ``recipe_code`` as fed to
    ``bucket`` when its configured lines carry a urinary acidifier and the
    bucket may hold a pregnant or lactating doe, unless ``acknowledged``.

    The rule (models.feed_rules.acidifier_acknowledgement_required) reads
    the recipe's lines, never its code. Only a doe bucket costs the lines
    query; the virtual dry-roughage ration has no lines."""
    if acknowledged or not recipe_code or recipe_code == DRY_ROUGHAGE:
        return
    if bucket not in PREGNANT_OR_LACTATING_DOE_BUCKETS:
        return
    ingredients = (
        await db.execute(
            select(FeedRecipeLine.ingredient)
            .join(FeedRecipe, FeedRecipe.id == FeedRecipeLine.recipe_id)
            .where(FeedRecipe.code == recipe_code)
        )
    ).scalars()
    if acidifier_acknowledgement_required(bucket, ingredients):
        raise AcidifierForDoesError()


async def mix_feed_batch(
    db: AsyncSession, farm: Farm, recipe_code: str, batch_kg: float
) -> FeedRecipe:
    """Mix a batch: decrement inventory per recipe lines. Refuses (no writes)
    if any ingredient is insufficient."""
    recipe_result = await db.execute(
        select(FeedRecipe)
        .options(selectinload(FeedRecipe.lines))
        .where(FeedRecipe.code == recipe_code)
    )
    recipe = recipe_result.scalars().first()
    if recipe is None:
        raise ValueError(f"Unknown recipe {recipe_code}")
    batch_kg = _positive_kg(batch_kg, "Batch size")
    if not recipe.lines:
        raise ValueError(f"Recipe {recipe_code} has no ingredients")
    if any(not math.isfinite(line.kg_per_100kg) or line.kg_per_100kg <= 0 for line in recipe.lines):
        raise ValueError(f"Recipe {recipe_code} has an invalid ingredient quantity")
    # Inventory is one balance per ingredient. Aggregate duplicate configured
    # lines before apportionment so an insignificant duplicate does not create
    # an artificial one-gram minimum or a false tiny-batch rejection.
    weights_by_ingredient: dict[str, Decimal] = {}
    for line in sorted(recipe.lines, key=lambda recipe_line: recipe_line.ingredient):
        weights_by_ingredient[line.ingredient] = weights_by_ingredient.get(
            line.ingredient, Decimal(0)
        ) + Decimal(str(line.kg_per_100kg))
    recipe_total = sum(weights_by_ingredient.values(), Decimal(0))
    if abs(recipe_total - Decimal(100)) > Decimal("0.000001"):
        raise ValueError(
            f"Recipe {recipe_code} must total exactly 100 kg per 100 kg batch; "
            f"configured total is {recipe_total:g} kg"
        )

    total_grams = int(Decimal(str(batch_kg)) / KG_QUANTUM)
    allocated_grams = _allocate_recipe_grams(list(weights_by_ingredient.values()), total_grams)
    grams_by_ingredient = dict(zip(weights_by_ingredient, allocated_grams, strict=True))

    shortages = []
    planned: list[tuple[FeedInventory | None, Decimal]] = []
    # Lock stock rows in a canonical order (ingredient name), not the recipe's
    # line order: two recipes sharing ingredients in different orders would
    # otherwise invert the FOR UPDATE order and deadlock under concurrent mixes.
    for ingredient, grams in grams_by_ingredient.items():
        needed = Decimal(grams) * KG_QUANTUM
        # FOR UPDATE: concurrent mixes/restocks serialize on the stock row —
        # the loser re-reads the committed balance instead of a lost update.
        item_result = await db.execute(
            select(FeedInventory)
            .where(FeedInventory.farm_id == farm.id, FeedInventory.ingredient == ingredient)
            .with_for_update()
        )
        item = item_result.scalars().first()
        on_hand = Decimal(str(item.qty_on_hand)) if item else Decimal(0)
        if on_hand < needed:
            shortages.append(f"{ingredient}: need {needed:.3f} kg, have {on_hand:.3f} kg")
        planned.append((item, needed))

    if shortages:
        raise InsufficientFeedError(shortages)

    for item, needed in planned:
        if item:
            item.qty_on_hand = float(
                (Decimal(str(item.qty_on_hand)) - needed).quantize(
                    KG_QUANTUM, rounding=ROUND_HALF_UP
                )
            )
    # Upsert the ready-feed balance in the same transaction as ingredient
    # consumption. Concurrent mixes add to the committed balance rather than
    # overwriting one another.
    finished_insert = pg_insert(FeedFinishedStock).values(
        farm_id=farm.id,
        recipe_code=recipe.code,
        qty_on_hand=batch_kg,
    )
    await db.execute(
        finished_insert.on_conflict_do_update(
            constraint="uq_finished_feed_farm_recipe",
            set_={
                "qty_on_hand": func.round(
                    cast(
                        FeedFinishedStock.qty_on_hand + finished_insert.excluded.qty_on_hand,
                        Numeric,
                    ),
                    3,
                )
            },
        )
    )
    await db.flush()
    # Mixing consumed ingredient stock: keep the grouped reorder duty in step.
    await sync_feed_reorder_duty(db, farm.id, today(farm.timezone), timezone_name=farm.timezone)
    return recipe


async def add_feed_stock(
    db: AsyncSession,
    farm: Farm,
    item: FeedInventory,
    qty_kg: float,
    price_per_kg: float | None,
    created_by_id: int | None = None,
) -> None:
    """Purchase stock: increase qty, update last price, book a FEED expense."""
    qty_kg = _positive_kg(qty_kg, "Quantity")
    restock_money = _restock_money(qty_kg, price_per_kg)

    # All derived-value validation above deliberately precedes mutation. API
    # callers therefore receive a deterministic 400 without relying on a DB
    # CHECK/NUMERIC overflow to roll the transaction back.
    item.qty_on_hand = float(
        (Decimal(str(item.qty_on_hand)) + Decimal(str(qty_kg))).quantize(
            KG_QUANTUM, rounding=ROUND_HALF_UP
        )
    )
    # `is not None`: an explicit ₹0/kg is a real price (books a ₹0 expense and
    # zeroes the last price), not "no price given" — same rule as
    # create_purchase_batch's explicit-₹0 handling.
    if restock_money is not None:
        exact_price, total_cost = restock_money
        item.last_purchase_price_per_kg = exact_price
        purchase = Transaction(
            farm_id=farm.id,
            date=today(farm.timezone),
            type=TransactionType.EXPENSE.value,
            category=TransactionCategory.FEED.value,
            amount=total_cost,
            notes=(
                f"Feed purchase: {qty_kg:.3f} kg {item.ingredient} "
                f"@ ₹{exact_price:.2f}/kg = ₹{total_cost:.2f}"
            ),
            created_by_id=created_by_id,
        )
        db.add(purchase)
        # Provenance, as HEALTH_EVENT/PURCHASE_BATCH already record it: without
        # it the finance UI presents this system-generated expense as a hand
        # -typed "Manual entry". A restock persists no row of its own — it only
        # moves the running FeedInventory balance — and that row's id repeats on
        # every restock, which the partial unique index over the ACTIVE source
        # pair (farm_id, source_type, source_id) would reject the second time.
        # The ledger row is therefore its own source: unique by construction,
        # and an audited correction still inherits the pair once the original is
        # voided. Provenance is set after the insert because the source-pair
        # CHECK forbids a half-populated pair and the stable id is not yet known.
        await db.flush()
        purchase.source_type = "FEED_PURCHASE"
        purchase.source_id = purchase.id
        purchase.feed_inventory_id = item.id
        purchase.feed_quantity_kg = Decimal(str(qty_kg)).quantize(
            KG_QUANTUM, rounding=ROUND_HALF_UP
        )
        purchase.feed_unit_price_per_kg = exact_price
    await db.flush()
    # A delivery may lift the item above its alert level: update the count,
    # or close the grouped reorder duty when nothing is low any more.
    await sync_feed_reorder_duty(db, farm.id, today(farm.timezone), timezone_name=farm.timezone)


async def record_dispensing(
    db: AsyncSession,
    farm: Farm,
    bucket: str,
    shift: str,
    recipe_code: str | None,
    qty_kg: float,
    dispense_date: date,
    created_by_id: int | None = None,
    *,
    acidifier_acknowledged: bool = False,
) -> FeedingRecord:
    """Record feed actually given to a bucket on a shift, debiting its stock.

    A urinary-acidifier recipe (ammonium chloride in its lines) for a bucket
    that may hold a pregnant or lactating doe is refused with
    AcidifierForDoesError before any write, unless ``acidifier_acknowledged``:
    the record must still be able to say what was really given, but only
    after a deliberate confirmation."""
    qty_kg = _positive_kg(qty_kg, "Quantity")
    requested = Decimal(str(qty_kg))
    await require_acidifier_acknowledgement(
        db, bucket, recipe_code, acknowledged=acidifier_acknowledged
    )
    # The quarantine roughage instruction is direct-fed rather than mixed,
    # but it is still real stock. Lock and debit the canonical seeded dry
    # stover row in the same transaction as the dispensing record.
    if recipe_code == DRY_ROUGHAGE:
        dry_ingredient = DRY_ROUGHAGE_INGREDIENT
        inventory_result = await db.execute(
            select(FeedInventory)
            .where(
                FeedInventory.farm_id == farm.id,
                FeedInventory.ingredient == dry_ingredient,
            )
            .with_for_update()
        )
        inventory = inventory_result.scalar_one_or_none()
        available = (
            Decimal(str(inventory.qty_on_hand)).quantize(KG_QUANTUM, rounding=ROUND_HALF_UP)
            if inventory
            else Decimal(0)
        )
        if inventory is None or available < requested:
            raise InsufficientFeedError(
                [f"{dry_ingredient}: need {requested:.3f} kg, have {available:.3f} kg"]
            )
        inventory.qty_on_hand = float(
            (available - requested).quantize(KG_QUANTUM, rounding=ROUND_HALF_UP)
        )
    # Real recipes must first be mixed, then are debited from finished stock.
    elif recipe_code:
        stock_result = await db.execute(
            select(FeedFinishedStock)
            .where(
                FeedFinishedStock.farm_id == farm.id,
                FeedFinishedStock.recipe_code == recipe_code,
            )
            .with_for_update()
        )
        stock = stock_result.scalar_one_or_none()
        available = (
            Decimal(str(stock.qty_on_hand)).quantize(KG_QUANTUM, rounding=ROUND_HALF_UP)
            if stock
            else Decimal(0)
        )
        if stock is None or available < requested:
            raise InsufficientFeedError(
                [f"{recipe_code}: need {requested:.3f} kg ready feed, have {available:.3f} kg"],
                recipe_code=recipe_code,
                needed_kg=requested,
                available_kg=available,
            )
        stock.qty_on_hand = float(
            (available - requested).quantize(KG_QUANTUM, rounding=ROUND_HALF_UP)
        )
    record = FeedingRecord(
        farm_id=farm.id,
        date=dispense_date,
        shift=shift,
        bucket=bucket,
        recipe_code=recipe_code or None,
        qty_kg=qty_kg,
        created_by_id=created_by_id,
    )
    db.add(record)
    await db.flush()
    if recipe_code == DRY_ROUGHAGE:
        # Dry roughage is the one dispense that debits ingredient stock.
        await sync_feed_reorder_duty(db, farm.id, today(farm.timezone), timezone_name=farm.timezone)
    return record


@dataclass(frozen=True)
class DispensingReplacement:
    """What was really fed instead of a cancelled entry (ui-bug-04)."""

    bucket: str
    shift: str
    recipe_code: str
    qty_kg: float
    acidifier_acknowledged: bool = False


async def _lock_dispensing_stock(
    db: AsyncSession, farm: Farm, recipe_codes: set[str | None]
) -> tuple[dict[str, FeedFinishedStock], FeedInventory | None]:
    """Lock every stock row a cancel-and-replace touches, in one canonical
    order: the dry-stover inventory row first, then the ready-mix rows by
    recipe code. mix_feed_batch locks inventory rows before the ready-mix row
    and record_dispensing locks a single row, so this order cannot invert
    against either, nor against another cancel-and-replace (A for B against
    B for A)."""
    stover: FeedInventory | None = None
    if DRY_ROUGHAGE in recipe_codes:
        stover = (
            await db.execute(
                select(FeedInventory)
                .where(
                    FeedInventory.farm_id == farm.id,
                    FeedInventory.ingredient == DRY_ROUGHAGE_INGREDIENT,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
    ready: dict[str, FeedFinishedStock] = {}
    for code in sorted(code for code in recipe_codes if code and code != DRY_ROUGHAGE):
        stock = (
            await db.execute(
                select(FeedFinishedStock)
                .where(
                    FeedFinishedStock.farm_id == farm.id,
                    FeedFinishedStock.recipe_code == code,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if stock is not None:
            ready[code] = stock
    return ready, stover


async def void_dispensing(
    db: AsyncSession,
    farm: Farm,
    record: FeedingRecord,
    *,
    voided_by_id: int,
    reason: str,
    replacement: DispensingReplacement | None = None,
) -> tuple[FeedingRecord | None, float]:
    """Cancel one active dispensing record, already locked FOR UPDATE by the
    caller, and optionally record what was really fed instead.

    Returns exactly the stock the record debited (record_dispensing's debit:
    the ready mix of its recipe, or the dry-stover inventory row for the
    dry-roughage ration; a legacy record without a recipe debited nothing),
    then records the replacement for the record's own date through
    record_dispensing, whose shortage and acidifier refusals propagate
    unchanged so the caller's rollback undoes the whole cancel. Finally stamps
    the void (time, actor, reason, replacement). Returns the replacement and
    the kg returned to stock."""
    if record.voided_at is not None:
        raise ValueError("Feeding record is already cancelled")
    restored = Decimal(str(record.qty_kg)).quantize(KG_QUANTUM, rounding=ROUND_HALF_UP)
    codes: set[str | None] = {record.recipe_code}
    if replacement is not None:
        codes.add(replacement.recipe_code)
    ready, stover = await _lock_dispensing_stock(db, farm, codes)

    if record.recipe_code == DRY_ROUGHAGE:
        if stover is None:
            # The seeded row the dispense debited cannot be deleted; recreate
            # it rather than lose the returned stover.
            stover = FeedInventory(
                farm_id=farm.id,
                ingredient=DRY_ROUGHAGE_INGREDIENT,
                category=IngredientCategory.ROUGHAGE_DRY.value,
                unit="kg",
                qty_on_hand=0.0,
            )
            db.add(stover)
        stover.qty_on_hand = float(
            (Decimal(str(stover.qty_on_hand or 0)) + restored).quantize(
                KG_QUANTUM, rounding=ROUND_HALF_UP
            )
        )
    elif record.recipe_code:
        stock = ready.get(record.recipe_code)
        if stock is None:
            stock = FeedFinishedStock(
                farm_id=farm.id, recipe_code=record.recipe_code, qty_on_hand=0.0
            )
            db.add(stock)
        stock.qty_on_hand = float(
            (Decimal(str(stock.qty_on_hand or 0)) + restored).quantize(
                KG_QUANTUM, rounding=ROUND_HALF_UP
            )
        )
    else:
        restored = Decimal(0)
    await db.flush()

    new_record: FeedingRecord | None = None
    if replacement is not None:
        new_record = await record_dispensing(
            db,
            farm,
            replacement.bucket,
            replacement.shift,
            replacement.recipe_code,
            replacement.qty_kg,
            record.date,
            created_by_id=voided_by_id,
            acidifier_acknowledged=replacement.acidifier_acknowledged,
        )

    record.voided_at = utcnow()
    record.voided_by_id = voided_by_id
    record.void_reason = reason
    record.replaced_by_id = new_record.id if new_record is not None else None
    await db.flush()
    if DRY_ROUGHAGE in codes:
        # The cancel returned (and a replacement may have debited) dry stover.
        await sync_feed_reorder_duty(db, farm.id, today(farm.timezone), timezone_name=farm.timezone)
    return new_record, float(restored)
