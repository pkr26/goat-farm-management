"""Bounded dashboard query helpers."""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Date,
    ScalarSelect,
    Select,
    and_,
    case,
    cast,
    false,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from ..models import (
    MEAT_SALE_AGE_MONTHS,
    MEAT_SALE_WEIGHT_KG,
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Bucket,
    BucketMove,
    Farm,
    HealthEvent,
    KiddingRecord,
    WeightRecord,
    live_health_event,
)
from ..models.species import GOAT_PROFILE
from ..simulation.assumptions import DEFAULT_FESTIVAL_HOLD_MONTHS, QURBANI_MIN_AGE_MONTHS
from ..simulation.market import bakrid_occurrences  # read-only calendar import
from ..utils import add_months, business_date, today
from ._common import REBREED_AFTER_RESTING_DAYS
from .bars import (
    open_investigation_clause,
    slaughter_only_clause,
)

# The Bakrid advice (planning-02). Qurbani buyers take a goat only once it has
# completed a year (the Hanafi rule most Telangana buyers follow), so the
# advice counts the meat-pen males who will be at least that old on Bakrid day
# and, apart, those who reach the 9-month finish by then but will still be
# too young. A male of 24 months or more is an adult, not a finisher. The
# advice is given only in the DEFAULT_FESTIVAL_HOLD_MONTHS (5) calendar months
# before Bakrid (bakrid_advice_festival), so it never asks the owner to wait
# more than that from today: two weeks after a Bakrid the next one is about
# 11.5 months away, and a male of Qurbani age on that day would otherwise be
# kept for up to a year.
BAKRID_ADVICE_MAX_AGE_MONTHS = 24


def next_bakrid_date(reference: date) -> date | None:
    """First Bakrid (Eid al-Adha) date strictly after ``reference``.

    The embedded calendar (simulation/market.py) is month-resolution and
    verified through 2032; beyond its last year there is no honest next date.
    """
    for occurrence in bakrid_occurrences():
        candidate = occurrence.observed_on
        if candidate > reference:
            return candidate
    return None


def bakrid_advice_festival(reference: date) -> date | None:
    """The Bakrid the dashboard's advice is for on ``reference``, or None.

    The advice opens ``DEFAULT_FESTIVAL_HOLD_MONTHS`` calendar months before
    the next Bakrid (the projection's default festival hold, read at call
    time) and runs to the day before it, so no counted male is asked to wait
    more than that from today. Earlier in the year, or past the calendar's
    last date, there is no advice.
    """
    festival = next_bakrid_date(reference)
    if festival is None or reference < add_months(festival, -DEFAULT_FESTIVAL_HOLD_MONTHS):
        return None
    return festival


def bakrid_advice_males() -> ColumnElement[bool]:
    """The males the Bakrid advice looks at, on any farm (callers add theirs).

    ACTIVE, male, with a known (or estimated) date of birth, not in the
    BREEDING pen and not kept as a sire (``retain_as_sire``,
    decision-7-extras); no castration is recorded, so every male is taken to
    be intact. A male in QUARANTINE counts: a batch bought for the festival
    is out by Bakrid.

    One definition with ``of_qurbani_age``: the advice counts these males,
    and the Bakrid guard's lot is the same males of Qurbani age
    (``services/bakrid_guard.qurbani_cohort``, register CAL-BAKRID), so the
    two cannot drift.
    """
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    return and_(
        Animal.status == AnimalStatus.ACTIVE.value,
        Animal.sex == "M",
        Animal.retain_as_sire.is_(False),
        Animal.current_bucket != Bucket.BREEDING.value,
        effective_dob.is_not(None),
    )


def never_sold_live(animal_id: Any) -> ColumnElement[bool]:
    """The goat (correlated) is refused every live sale (api/animals
    _slaughter_exit_rule; R40, R45): a live slaughter-only bar, or an open
    brucellosis case."""
    return or_(slaughter_only_clause(animal_id), open_investigation_clause(animal_id))


def of_qurbani_age(festival: date) -> ColumnElement[bool]:
    """Born to be of Qurbani age on Bakrid day ``festival``.

    At least ``QURBANI_MIN_AGE_MONTHS`` (12) and under
    ``BAKRID_ADVICE_MAX_AGE_MONTHS`` (24) months old on the day. The age
    edges are calendar dates (``utils.add_months``, which clamps to the
    month's end), compared with the date of birth (or the estimated one) in
    SQL: a male born exactly 12 months before Bakrid is 12 on the day, one
    born exactly 24 months before is an adult. Both constants are read when
    the clause is built, so the advice and the Bakrid guard follow a change
    together.
    """
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    return and_(
        effective_dob <= add_months(festival, -QURBANI_MIN_AGE_MONTHS),
        effective_dob > add_months(festival, -BAKRID_ADVICE_MAX_AGE_MONTHS),
    )


def withdrawal_clear_on(festival: date, *, dosed_before: date | None = None) -> ColumnElement[bool]:
    """No live record holds the animal from sale on Bakrid day ``festival``.

    medicine-register (register CAL-BAKRID A): a male whose medicine
    withdrawal still runs on Bakrid day leaves that Bakrid's lot, so the
    dashboard's Qurbani count and the Bakrid guard's lot
    (services/bakrid_guard.qurbani_cohort) both read this clause: a
    correlated NOT EXISTS over the animal's live records with
    ``withdrawal_until`` on or after the festival. ``dosed_before`` keeps
    only records whose dose day, coalesce(dosed_on, date), is before it (the
    guard passes the festival's catch-up day). hfu-09: a voided record holds
    nothing.
    """
    conditions: list[ColumnElement[bool]] = [
        HealthEvent.farm_id == Animal.farm_id,
        HealthEvent.animal_id == Animal.id,
        HealthEvent.withdrawal_until >= festival,
    ]
    if dosed_before is not None:
        conditions.append(func.coalesce(HealthEvent.dosed_on, HealthEvent.date) < dosed_before)
    held = select(HealthEvent.id).where(*conditions, live_health_event()).correlate(Animal).exists()
    clause: ColumnElement[bool] = ~held
    return clause


async def bakrid_hold_advisory(db: AsyncSession, farm: Farm) -> dict[str, Any] | None:
    """The next Bakrid's sale advice for the farm's finishing males.

    A male counts when he is ACTIVE, has a known (or estimated) date of birth,
    is not in the BREEDING pen and is not kept as a sire (``retain_as_sire``,
    decision-7-extras); no castration is recorded, so every male is taken to
    be intact (``bakrid_advice_males``). One the app never sells live
    (``never_sold_live``) is left out. On Bakrid day he is either

    - of Qurbani age: at least ``QURBANI_MIN_AGE_MONTHS`` (12) and under
      ``BAKRID_ADVICE_MAX_AGE_MONTHS`` (24) months old (``of_qurbani_age``).
      A Qurbani buyer takes him, so he is worth selling in the 1-3 weeks
      before the festival; or
    - too young: past the meat-sale window's upper age (9 months) but under
      12. Holding him for the festival earns no premium, so he is sold when
      ready.

    The age edges are calendar dates (``utils.add_months``, which clamps to
    the month's end), compared with the date of birth in SQL: a male born
    exactly 12 months before Bakrid is 12 on the day. The males of Qurbani
    age are also the Bakrid guard's lot (``services/bakrid_guard``).

    The advice, either key, is given only from ``add_months(festival,
    -DEFAULT_FESTIVAL_HOLD_MONTHS)`` to the day before the festival
    (``bakrid_advice_festival``), so no counted male waits more than the
    projection's default festival hold from today. Earlier in the year it is
    None and the market-ready sale suggestions stand alone. A male the
    projection would hold (finishing within the hold before Bakrid, 12 or
    more on the day) is counted by the time the window opens.

    Returns ``{"key": "bakrid_hold", "args": {"count", "festival_date",
    "min_age_months", "too_young_count"}}`` when a male is of Qurbani age,
    ``{"key": "bakrid_too_young", "args": {"count", "festival_date",
    "min_age_months"}}`` when only too-young males finish by Bakrid (a key an
    older client ignores, never reading it as the old 'hold' advice), and
    None when neither, before the window opens, or when the calendar has no
    next date.
    """
    reference_date = today(farm.timezone)
    festival = bakrid_advice_festival(reference_date)
    if festival is None:
        return None
    qurbani_born_by = add_months(festival, -QURBANI_MIN_AGE_MONTHS)
    finished_born_by = add_months(festival, -MEAT_SALE_AGE_MONTHS[1])
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    too_young = and_(effective_dob > qurbani_born_by, effective_dob <= finished_born_by)
    eligible_count, too_young_count = (
        await db.execute(
            select(
                # medicine-register: a male still withdrawing on Bakrid day
                # is not of the lot (the guard's qurbani_cohort reads the
                # same clause).
                func.count(Animal.id).filter(
                    and_(of_qurbani_age(festival), withdrawal_clear_on(festival))
                ),
                func.count(Animal.id).filter(too_young),
            ).where(
                Animal.farm_id == farm.id,
                bakrid_advice_males(),
                # quarantine-v2 round B, repair 4: a male kept for slaughter
                # only, or whose brucellosis case is open, is never sold live.
                # The Bakrid guard's lot (qurbani_cohort) keeps him: a case
                # that closes negative leaves him clear to sell on the day.
                never_sold_live(Animal.id).is_(False),
            )
        )
    ).one()
    if eligible_count:
        return {
            "key": "bakrid_hold",
            "args": {
                "count": int(eligible_count),
                "festival_date": festival.isoformat(),
                "min_age_months": QURBANI_MIN_AGE_MONTHS,
                "too_young_count": int(too_young_count),
            },
        }
    if too_young_count:
        return {
            "key": "bakrid_too_young",
            "args": {
                "count": int(too_young_count),
                "festival_date": festival.isoformat(),
                "min_age_months": QURBANI_MIN_AGE_MONTHS,
            },
        }
    return None


def market_ready_male_conditions(
    *,
    sex: ColumnElement[str] | InstrumentedAttribute[str],
    retain_as_sire: ColumnElement[bool] | InstrumentedAttribute[bool],
    bucket: ColumnElement[str] | InstrumentedAttribute[str],
    effective_dob: ColumnElement[date],
    weight_as_of: ColumnElement[float],
    has_active_withdrawal: ColumnElement[bool],
    reference_date: date,
) -> ColumnElement[bool]:
    """The goat SPEC's male-kid exit on ``reference_date``, over the caller's
    columns: a male, not kept as a sire, in MALE_KIDS, at least the meat-sale
    age (``MEAT_SALE_AGE_MONTHS[0]``) with a known or estimated birth date,
    weighing at least ``MEAT_SALE_WEIGHT_KG[0]`` by his weight as of the day,
    and with no medicine withdrawal running. One definition for the
    dashboard's sale suggestions (ready_to_move_suggestions and
    market_ready_male_clause) and, with no withdrawal input, the FMD sale
    stock (fmd_sale_stock_clause: register CAL-BAKRID E, CAL-FMD (5))."""
    return and_(
        sex == "M",
        retain_as_sire.is_(False),
        bucket == Bucket.MALE_KIDS.value,
        effective_dob.is_not(None),
        effective_dob <= add_months(reference_date, -MEAT_SALE_AGE_MONTHS[0]),
        weight_as_of >= MEAT_SALE_WEIGHT_KG[0],
        has_active_withdrawal.is_(False),
    )


def market_ready_male_clause(
    reference_date: date, *, bucket: ColumnElement[str] | InstrumentedAttribute[str]
) -> ColumnElement[bool]:
    """The dashboard's market rule (market_ready_male_conditions) for the
    correlated ``Animal`` as of ``reference_date``: his pen that day
    (``bucket``, the caller's expression), his latest weighing on or before
    it (else his birth weight once born), and a live record dosed on or
    before it whose withdrawal still runs that day (hfu-09: a voided record
    holds nothing). On the farm's today with his current pen it is exactly
    the suggestion's rule: 'can he be sold today?'."""
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    withdrawing = (
        select(HealthEvent.id)
        .where(
            HealthEvent.farm_id == Animal.farm_id,
            HealthEvent.animal_id == Animal.id,
            func.coalesce(HealthEvent.dosed_on, HealthEvent.date) <= reference_date,
            HealthEvent.withdrawal_until >= reference_date,
            live_health_event(),
        )
        .correlate(Animal)
        .exists()
    )
    return _market_male_clause(
        reference_date, bucket=bucket, effective_dob=effective_dob, withdrawing=withdrawing
    )


def fmd_sale_stock_clause(
    reference_date: date, *, bucket: ColumnElement[str] | InstrumentedAttribute[str]
) -> ColumnElement[bool]:
    """The FMD sale stock for the correlated ``Animal`` on ``reference_date``
    (register CAL-BAKRID E: 'MALE_KIDS, 8 months or older, 24 kg or more, not
    retained', meaning a sale expected within 60 days): a male, not kept as a
    sire, in the caller's pen expression ``bucket`` == MALE_KIDS, his birth
    date known (or estimated) and 8 months or older, and his weight as of the
    day (the same latest-weight rule) 24 kg or more.

    market_ready_male_conditions with no withdrawal input: the dashboard's
    'no active withdrawal' clause is its sell-now filter ('can he be sold
    today?'), not 'is a sale expected within 60 days?'. The market-ready FMD
    deferral reads the withdrawals itself (vaccine_deferrals.in_sale_stream:
    only one that rules out any sale within the hold takes him out)."""
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    return _market_male_clause(
        reference_date, bucket=bucket, effective_dob=effective_dob, withdrawing=false()
    )


def _market_male_clause(
    reference_date: date,
    *,
    bucket: ColumnElement[str] | InstrumentedAttribute[str],
    effective_dob: ColumnElement[date],
    withdrawing: ColumnElement[bool],
) -> ColumnElement[bool]:
    latest_weight = (
        select(WeightRecord.weight_kg)
        .where(
            WeightRecord.animal_id == Animal.id,
            WeightRecord.farm_id == Animal.farm_id,
            WeightRecord.date <= reference_date,
        )
        .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    birth_weight = case((effective_dob <= reference_date, Animal.birth_weight), else_=None)
    return market_ready_male_conditions(
        sex=Animal.sex,
        retain_as_sire=Animal.retain_as_sire,
        bucket=bucket,
        effective_dob=effective_dob,
        weight_as_of=func.coalesce(latest_weight, birth_weight),
        has_active_withdrawal=withdrawing,
        reference_date=reference_date,
    )


def _age_months(dob: date | None, reference_date: date) -> int | None:
    if dob is None:
        return None
    months = (reference_date.year - dob.year) * 12 + (reference_date.month - dob.month)
    if reference_date.day < dob.day:
        months -= 1
    return max(months, 0)


def _exact_total(base: Select[Any]) -> ScalarSelect[int]:
    """The preview's full-result count, computed inside the preview statement.

    Same shape as ``api.dashboard._exact_total`` (kept local — the service
    layer must not import the API layer). ``func.count().over()`` yields the
    same number, but an unpartitioned window aggregate must drain its whole
    input before the LIMIT can emit anything, and the
    ``dashboard_animal_context`` subquery below carries five correlated
    scalar subqueries per row — every dashboard load would pay them for every
    ACTIVE animal, not just the bounded preview. An uncorrelated scalar
    subquery is evaluated once, keeps the total exact and in the same round
    trip, and leaves the preview itself bounded by its own LIMIT.
    """
    return select(func.count()).select_from(base.order_by(None).subquery()).scalar_subquery()


async def ready_to_move_suggestions(
    db: AsyncSession,
    farm: Farm,
    *,
    limit: int,
    include_breeding: bool,
) -> tuple[list[dict[str, Any]], int]:
    """Return a deterministic suggestion preview plus its exact SQL count.

    Only scalar animal context and each history's latest relevant row cross
    the database boundary. The former implementation hydrated every active
    animal with every weight, bucket move, breeding and kidding row before it
    could decide whether even one suggestion existed.

    ``include_breeding`` is mandatory and keyword-only for the same reason
    ``_shared.animal_out`` demands ``permissions``: a suggestion to move a doe
    into BREEDING restates ``is_breeding_ready``, and one to move her on
    through gestation restates ``is_currently_pregnant`` down to the day, so a
    caller without ``breeding.view`` must not receive either. The rule is
    applied in SQL so the returned count matches the returned rows. Selling a
    grown male kid is an age/weight judgement carrying no breeding fact and
    stays visible.
    """
    # Imported here: exits reads the round service, which reads this one.
    from .exits import breeding_exposed, live_sale_refused_clause, may_breed_clause

    reference_date = today(farm.timezone)
    effective_dob = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    latest_weight_as_of = (
        select(WeightRecord.weight_kg)
        .where(
            WeightRecord.animal_id == Animal.id,
            WeightRecord.date <= reference_date,
        )
        .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    birth_weight_as_of = case(
        (effective_dob <= reference_date, Animal.birth_weight),
        else_=None,
    )
    latest_move = (
        select(BucketMove.effective_date)
        .where(BucketMove.animal_id == Animal.id)
        .order_by(BucketMove.moved_at.desc(), BucketMove.id.desc())
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    # A confirmed pregnancy ceases to be open as soon as its kidding row is
    # recorded. Ordering matches the prior Python max(breeding_date, id).
    latest_open_pregnancy = (
        select(BreedingRecord.breeding_date)
        .outerjoin(KiddingRecord, KiddingRecord.breeding_record_id == BreedingRecord.id)
        .where(
            BreedingRecord.farm_id == farm.id,
            BreedingRecord.doe_id == Animal.id,
            BreedingRecord.outcome == BreedingOutcome.CONFIRMED_PREGNANT.value,
            KiddingRecord.id.is_(None),
        )
        .order_by(BreedingRecord.breeding_date.desc(), BreedingRecord.id.desc())
        .limit(1)
        .correlate(Animal)
        .scalar_subquery()
    )
    active_withdrawal = (
        select(HealthEvent.id)
        .where(
            HealthEvent.farm_id == farm.id,
            HealthEvent.animal_id == Animal.id,
            HealthEvent.withdrawal_until >= reference_date,
            # hfu-09: a voided record holds nothing.
            live_health_event(),
        )
        .correlate(Animal)
        .exists()
    )
    context = (
        select(
            Animal.id.label("animal_id"),
            Animal.tag_number,
            Animal.name,
            Animal.sex,
            Animal.current_bucket,
            Animal.created_at,
            Animal.movement_restricted,
            Animal.suspected_scheduled_disease,
            Animal.retain_as_sire,
            effective_dob.label("effective_dob"),
            func.coalesce(latest_weight_as_of, birth_weight_as_of).label("latest_weight_as_of"),
            latest_move.label("latest_effective_date"),
            latest_open_pregnancy.label("open_pregnancy_date"),
            active_withdrawal.label("has_active_withdrawal"),
            # quarantine-v2 round B, repair 5 (IR30): the one exit rule, the same
            # clauses the breeding candidates and the write paths apply.
            may_breed_clause(await breeding_exposed(db, farm.id)).label("may_breed"),
            live_sale_refused_clause(Animal.id, Animal.farm_id).label("sale_refused"),
        )
        .where(Animal.farm_id == farm.id, Animal.status == AnimalStatus.ACTIVE.value)
        .subquery("dashboard_animal_context")
    )

    # Biology thresholds mirror every write path's GOAT_PROFILE (12 mo/22 kg
    # breeding, gestation day 100/135; goats move to the kidding pen ~2 weeks
    # out, 150−15=135).
    profile = GOAT_PROFILE
    age_cutoff = add_months(reference_date, -profile.min_breeding_age_months)
    breeding_weight = profile.min_breeding_weight_kg
    pregnancy_late_day = profile.pregnancy_late_day
    due_window_day = profile.gestation_days - profile.prepartum_move_lead_days
    created_local_date = cast(
        func.timezone(
            farm.timezone,
            func.timezone("UTC", context.c.created_at),
        ),
        Date,
    )
    bucket_started_local_date = func.coalesce(
        context.c.latest_effective_date,
        created_local_date,
    )
    # RESTING→BREEDING readiness: the dry-off + flush program. Single-sourced with the REBREED
    # duty's rest window so the board's "ready" hint and the scheduled re-breeding prompt can never
    # disagree.
    resting_ready = bucket_started_local_date <= reference_date - timedelta(
        days=REBREED_AFTER_RESTING_DAYS
    )
    sire_rule = and_(
        context.c.sex == "M",
        context.c.retain_as_sire.is_(True),
        context.c.current_bucket.in_([Bucket.MALE_KIDS.value, Bucket.FOUNDATION.value]),
        context.c.effective_dob.is_not(None),
        context.c.effective_dob
        <= add_months(reference_date, -profile.min_sire_breeding_age_months),
        context.c.latest_weight_as_of >= profile.min_sire_breeding_weight_kg,
        context.c.may_breed.is_(True),
    )
    breeding_rules = [
        and_(
            context.c.sex == "F",
            context.c.may_breed.is_(True),
            context.c.current_bucket.in_([Bucket.FOUNDATION.value, Bucket.FEMALE_KIDS.value]),
            context.c.effective_dob.is_not(None),
            context.c.effective_dob <= age_cutoff,
            context.c.latest_weight_as_of >= breeding_weight,
            context.c.open_pregnancy_date.is_(None),
        ),
        and_(
            context.c.sex == "F",
            context.c.may_breed.is_(True),
            context.c.current_bucket == Bucket.RESTING.value,
            resting_ready,
            context.c.effective_dob.is_not(None),
            context.c.effective_dob <= age_cutoff,
            context.c.latest_weight_as_of >= breeding_weight,
            context.c.open_pregnancy_date.is_(None),
        ),
        and_(
            context.c.current_bucket == Bucket.PREGNANCY_EARLY.value,
            context.c.open_pregnancy_date <= reference_date - timedelta(days=pregnancy_late_day),
        ),
        and_(
            context.c.current_bucket == Bucket.PREGNANCY_LATE.value,
            context.c.open_pregnancy_date <= reference_date - timedelta(days=due_window_day),
        ),
        # decision-7-extras: a male kept for breeding, at the sire age and
        # weight (GOAT_PROFILE, the same gate a service checks), goes on to
        # BREEDING by the manual MALE_KIDS -> BREEDING (or legacy
        # FOUNDATION -> BREEDING) move.
        sire_rule,
    ]
    # The meat-market rule is the goat SPEC's male-kid exit.
    # Single-sourced from MEAT_SALE_* and dated weight (latest_weight_as_of),
    # so a future-dated typo cannot inflate a market-ready suggestion. A male
    # kept for breeding (decision-7-extras) is never suggested for sale, nor
    # one every live sale would refuse: a slaughter-only goat, an open case, a
    # disease test not finished (services/exits); a meat-only one may be sold.
    market_rule = and_(
        market_ready_male_conditions(
            sex=context.c.sex,
            retain_as_sire=context.c.retain_as_sire,
            bucket=context.c.current_bucket,
            effective_dob=context.c.effective_dob,
            weight_as_of=context.c.latest_weight_as_of,
            has_active_withdrawal=context.c.has_active_withdrawal,
            reference_date=reference_date,
        ),
        context.c.sale_refused.is_(False),
    )
    qualifies = and_(
        # Suggestions must never contradict the authoritative write paths:
        # every lifecycle move and sale is blocked while either safety hold
        # is active, regardless of which transition rule would otherwise fit.
        context.c.movement_restricted.is_(False),
        context.c.suspected_scheduled_disease.is_(False),
        or_(*breeding_rules, market_rule) if include_breeding else market_rule,
    )
    candidates = select(context).where(qualifies)
    rows = (
        await db.execute(
            candidates.add_columns(_exact_total(candidates).label("suggestions_total"))
            .order_by(context.c.tag_number, context.c.animal_id)
            .limit(limit)
        )
    ).all()

    suggestions: list[dict[str, Any]] = []
    for row in rows:
        bucket = row.current_bucket
        if row.sex == "M" and row.retain_as_sire:
            # Only the sire rule admits a retained male (the market rule
            # leaves him out, and every doe rule needs a female).
            target = Bucket.BREEDING.value
            reason = (
                f"Kept for breeding: sire-ready (≥{profile.min_sire_breeding_age_months} mo, "
                f"≥{profile.min_sire_breeding_weight_kg:.0f} kg)"
            )
        elif bucket in (Bucket.FOUNDATION.value, Bucket.FEMALE_KIDS.value):
            target = Bucket.BREEDING.value
            reason = (
                f"Breeding-ready (≥{profile.min_breeding_age_months} mo, "
                f"≥{profile.min_breeding_weight_kg:.0f} kg)"
            )
        elif bucket == Bucket.RESTING.value:
            started_at = row.latest_effective_date
            started_date = (
                started_at
                if started_at is not None
                else business_date(row.created_at, farm.timezone)
            )
            bucket_days = max(
                (reference_date - started_date).days,
                0,
            )
            target = Bucket.BREEDING.value
            reason = f"{bucket_days} days resting (flush done)"
        elif bucket == Bucket.PREGNANCY_EARLY.value:
            gestation_day = (reference_date - row.open_pregnancy_date).days
            target = Bucket.PREGNANCY_LATE.value
            reason = f"Gestation day {gestation_day} (≥{pregnancy_late_day})"
        elif bucket == Bucket.PREGNANCY_LATE.value:
            gestation_day = (reference_date - row.open_pregnancy_date).days
            target = Bucket.DELIVERY.value
            reason = f"Gestation day {gestation_day} (≥{due_window_day}, due soon)"
        else:
            age = _age_months(row.effective_dob, reference_date)
            target = "SELL"
            reason = (
                f"{age} mo, {row.latest_weight_as_of:.1f} kg — market ready "
                f"(window {MEAT_SALE_AGE_MONTHS[0]}–{MEAT_SALE_AGE_MONTHS[1]} mo, "
                f"{MEAT_SALE_WEIGHT_KG[0]:.0f}–{MEAT_SALE_WEIGHT_KG[1]:.0f} kg)"
            )
        suggestions.append(
            {
                "animal": {
                    "id": row.animal_id,
                    "tag_number": row.tag_number,
                    "name": row.name,
                },
                "to": target,
                "reason": reason,
            }
        )
    return suggestions, int(rows[0].suggestions_total) if rows else 0
