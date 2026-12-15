"""Derive simulation assumptions from audited operational farm records."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from math import ceil, exp
from statistics import median
from typing import Literal

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Animal,
    AnimalStatus,
    BreedingOutcome,
    BreedingRecord,
    Farm,
    FeedInventory,
    KiddingRecord,
    KidEntry,
    Transaction,
    WeightRecord,
)
from ..models.helpers import herd_recorded_service_clause
from ..schemas.simulation import CalibrationEvidence, FarmCalibrationOut
from ..simulation.assumptions import (
    MAX_MONEY,
    MAX_WEIGHT_KG,
    GrowthAssumptions,
    SimulationAssumptions,
    _normalized_seasonality,
    male_yearling_weight_kg,
)
from ..simulation.defaults import System, get_preset
from ..simulation.engine import labour_units_for
from ..simulation.feed import DAYS_PER_MONTH
from ..simulation.market import BAKRID_DATES_BY_YEAR, festival_price_applies
from ..utils import add_months, today


def _is_bakrid_month(observed: date) -> bool:
    """Whether a sale date's (year, month) contains Bakrid per the embedded
    lunar calendar — used to deflate festival-premium observations back to the
    plain market level the engine's uplift will re-apply."""
    return any(
        month == observed.month for month, _day in BAKRID_DATES_BY_YEAR.get(observed.year, ())
    )


type CalibrationValue = int | float | list[float]
_MAX_HISTORY_ROWS = 20_000
_SALE_WEIGHT_FALLBACK_MAX_DAYS = 30

# The evidence method when the adult buck is lifted to the male yearling
# weight (planning-17). The frontend maps this exact sentence to its Telugu
# (lib/simulation-evidence-text.ts), so change both together.
_MALE_ADULT_WEIGHT_FLOOR_METHOD = (
    "Raised to the heaviest calibrated yearling weight plus the young-male weight premium, "
    "so an adult male never weighs less than a young male"
)


# The evidence methods for the meat and cull prices. The frontend maps these
# exact sentences to its Telugu (lib/simulation-evidence-text.ts), so change
# both together. planning-02: the premium is stripped only from the sales the
# projection re-applies it to.
_SALE_PRICE_METHOD = (
    "Median sale amount divided by latest pre-sale recorded live weight, scaled by the mean "
    "of the fitted seasonal curve when available (Bakrid-month sales of the animals the "
    "Bakrid price applies to deflated to the plain market level when festival pricing will "
    "re-apply the premium)"
)
_CULL_PRICE_METHOD = (
    "Median cull sale amount divided by latest pre-sale live weight (Bakrid-month culls the "
    "Bakrid price applies to deflated to the plain market level when festival pricing will "
    "re-apply the premium)"
)


def _adult_weight_floor(growth: GrowthAssumptions, field_name: str) -> float:
    """The lightest adult weight the schema admits for ``field_name``
    (SimulationAssumptions._adult_weight_above_yearling): the doe clears the
    heaviest 0-12 month weight, the buck the male yearling weight, which adds
    the young-male premium because the male curve runs from it to the buck.

    Neither floor ever exceeds MAX_WEIGHT_KG: every curve point is a WeightKg,
    and male_yearling_weight_kg caps the buck's floor there. Lifting an adult
    weight to its floor therefore always gives a weight the schema accepts,
    whatever rows the weight_records and kid_entries CHECKs (up to 1000 kg)
    admit. That guarantee, not a tighter clamp on the curve, is what keeps
    one mis-keyed record from turning 'Use farm records' into a 500 on every
    later call, so do not clamp the curve or the buck a second time here."""
    if field_name == "adult_weight_buck_kg":
        return male_yearling_weight_kg(growth)
    return max(growth.weight_by_age_months)


def _age_months(dob: date | None, reference: date) -> int | None:
    if dob is None:
        return None
    months = (reference.year - dob.year) * 12 + reference.month - dob.month
    if reference.day < dob.day:
        months -= 1
    return max(0, months)


def _confidence(
    sample_size: int, *, medium: int = 10, high: int = 30
) -> Literal["low", "medium", "high"]:
    if sample_size >= high:
        return "high"
    if sample_size >= medium:
        return "medium"
    return "low"


def _as_float(value: Decimal | float | int) -> float:
    return float(value)


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _months_between(start: date, end: date) -> float:
    """Fractional months from ``start`` to ``end`` (0 when the span is empty)."""
    if end <= start:
        return 0.0
    return (end - start).days / 30.44  # same convention as the engine's DAYS_PER_MONTH


def _class_boundary(dob: date, age_months: int) -> date:
    """Age-class boundary in the SAME 30.44-day convention the exposure
    lengths are measured in.

    ``add_months`` clamps to calendar month ends, so a February-born animal's
    "3-month" boundary landed 2-3 days off the 3 x 30.44-day count the
    denominator divides by — a per-class annualized mortality bias of up to
    ~±2% in edge months. Deriving every boundary from DAYS_PER_MONTH keeps
    windows and denominators in one convention.
    """
    return dob + timedelta(days=round(age_months * DAYS_PER_MONTH))


def _annual_fraction_from_exposure(
    deaths: int, animal_months: float, *, period_months: float = 12.0
) -> float:
    """Mortality fraction over the requested phase from animal-month exposure.

    Dividing a multi-year death count by a point-in-time headcount is only
    valid when the population is stationary and every member was observed for
    the whole window. Neither holds here: a transient class such as "grower"
    (ages 6-11 months) is emptied by the animals aging out of it, so survivors
    end up counted in a later class while their deaths stay in this one. Rates
    of several hundred percent came out of that mismatch. Exposure time is the
    standard fix: ``deaths / animal-years`` is an incidence rate, and
    ``1 - exp(-rate)`` converts it to the requested fraction: three months
    for post-weaning, twelve months for adult/grower assumptions.
    """
    if deaths <= 0 or animal_months <= 0.0:
        return 0.0
    rate = deaths / (animal_months / period_months)
    return 1.0 - exp(-rate)


def _isotonic_fit(points: list[tuple[int, float]]) -> list[tuple[int, float]]:
    """Pool-adjacent-violators fit forcing a nondecreasing weight sequence.

    A plain forward ``max`` would ratchet every dip up to the running maximum,
    letting one high outlier dominate every later age. PAVA instead replaces
    each decreasing run with its mean, so a noisy pair is averaged rather than
    one of them being discarded.
    """
    blocks: list[tuple[float, int, list[int]]] = []  # (total, count, ages)
    for age, value in points:
        blocks.append((value, 1, [age]))
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            total_b, count_b, ages_b = blocks.pop()
            total_a, count_a, ages_a = blocks.pop()
            blocks.append((total_a + total_b, count_a + count_b, ages_a + ages_b))
    return [(age, total / count) for total, count, ages in blocks for age in ages]


# How far a farm's own measurements may stretch or shrink the preset's shape outside the observed
# age range. The rescale multiplies the *whole* tail, so leaving it unbounded let a single mis-keyed
# weight ("250" for 25.0 kg) push derived points past the schema ceiling and turn every later
# calibration request into a 500. A 4x band still lets a genuinely heavier or lighter flock reshape
# the preset well beyond breed variation.
_CURVE_RESCALE_BAND = (0.25, 4.0)


def _curve_rescale(observed_weight: float, preset_weight: float) -> float:
    """Bounded ratio used to extend the preset's shape past the observations."""
    return _clamp(observed_weight / preset_weight, *_CURVE_RESCALE_BAND)


def _curve_from_observations(
    observed: dict[int, float],
    preset: list[float],
) -> list[float]:
    """Build a 0..12 month weight curve that actually honours the farm's data.

    The previous implementation wrote the observed medians into a copy of the
    breed preset and then took a forward ``max`` over the whole mixed array.
    Because the unobserved slots still held preset weights, a farm whose stock
    is smaller than the preset had every one of its own measurements ratcheted
    back up to the preset value it sat next to — the endpoint returned the
    preset and labelled it as the farm's evidence.

    Here the isotonic fit runs over the observed ages only. Those fitted points
    are then honoured exactly; ages between them are linearly interpolated, and
    ages outside them keep the preset's *shape* rescaled to meet the nearest
    fitted point, so the curve stays continuous and nondecreasing without any
    preset weight surviving as if it were a measurement.
    """
    fitted = _isotonic_fit(sorted(observed.items()))
    if not fitted:
        return list(preset)
    lookup = dict(fitted)
    ages = [age for age, _ in fitted]
    first_age, last_age = ages[0], ages[-1]
    curve: list[float] = []
    for age in range(len(preset)):
        if age in lookup:
            curve.append(lookup[age])
        elif age < first_age:
            # Preset shape rescaled so it lands exactly on the first fitted
            # point. WeightKg is gt=0, so the denominator is never zero.
            curve.append(preset[age] * _curve_rescale(lookup[first_age], preset[first_age]))
        elif age > last_age:
            curve.append(preset[age] * _curve_rescale(lookup[last_age], preset[last_age]))
        else:
            lower = max(a for a in ages if a < age)
            upper = min(a for a in ages if a > age)
            span = upper - lower
            curve.append(lookup[lower] + (lookup[upper] - lookup[lower]) * (age - lower) / span)
    # Interpolating between nondecreasing anchors and rescaling a nondecreasing
    # preset are both monotone, so this only absorbs float noise.
    for index in range(1, len(curve)):
        curve[index] = max(curve[index], curve[index - 1])
    # The observed anchors themselves are only bounded by the weight_records
    # CHECK (0, 1000]; a legal-but-mistyped value could still land a rescaled
    # tail point above the assumption schema's own ceiling, and the endpoint
    # turns that ValidationError into a 500. Keep the result inside the domain
    # the model accepts.
    return [min(value, float(MAX_WEIGHT_KG)) for value in curve]


async def calibrate_farm_assumptions(
    db: AsyncSession,
    farm: Farm,
    *,
    breed: str,
    system: System,
    lookback_months: int,
) -> FarmCalibrationOut:
    """Return a complete preset overlaid with evidence-backed farm estimates."""
    reference_date = today(farm.timezone)
    period_start = add_months(reference_date, -lookback_months)
    preset = get_preset(breed, system).model_copy(deep=True)
    preset.meta.start_year_month = reference_date.strftime("%Y-%m")
    # The preset fills the Bakrid calendar for its own default start and
    # records that start in festival_months_anchor; the calibrated run starts
    # today. Validating again derives the lunar months for today's start (the
    # one rule every start-month move shares, planning-01), or the uplift
    # keeps firing on the preset's months (observed as festival indices
    # landing months away from any actual Bakrid).
    assumptions = SimulationAssumptions.model_validate(preset.model_dump())
    evidence: list[CalibrationEvidence] = []
    warnings: list[str] = []

    def record(
        path: str,
        previous: CalibrationValue,
        calibrated: CalibrationValue,
        sample_size: int,
        method: str,
        source: str,
        *,
        medium: int = 10,
        high: int = 30,
    ) -> None:
        evidence.append(
            CalibrationEvidence(
                path=path,
                previous_value=previous,
                calibrated_value=calibrated,
                sample_size=sample_size,
                confidence=_confidence(sample_size, medium=medium, high=high),
                method=method,
                source=source,
                period_start=period_start,
                period_end=reference_date,
            )
        )

    # Exact live-herd state stays aggregate in SQL, so a large tenant does not
    # need every animal materialized merely to establish opening balances.
    effective_dob_expr = func.coalesce(Animal.date_of_birth, Animal.estimated_dob)
    age_months = (
        (reference_date.year - func.extract("year", effective_dob_expr)) * 12
        + reference_date.month
        - func.extract("month", effective_dob_expr)
        - case(
            (func.extract("day", effective_dob_expr) > reference_date.day, 1),
            else_=0,
        )
    )
    female = Animal.sex == "F"
    male = Animal.sex == "M"
    known_age = effective_dob_expr.is_not(None)
    doe_adult_age = assumptions.reproduction.age_at_first_breeding_months

    def cohort_count(predicate: ColumnElement[bool], label: str) -> ColumnElement[int]:
        return func.count(Animal.id).filter(predicate).label(label)

    counts_row = (
        await db.execute(
            select(
                cohort_count(female & (~known_age | (age_months >= doe_adult_age)), "does"),
                cohort_count(male & (~known_age | (age_months >= 12)), "bucks"),
                cohort_count(female & known_age & (age_months < 3), "f_kids"),
                cohort_count(
                    female & known_age & (age_months >= 3) & (age_months < 6),
                    "f_weaners",
                ),
                cohort_count(
                    female & known_age & (age_months >= 6) & (age_months < doe_adult_age),
                    "f_growers",
                ),
                cohort_count(male & known_age & (age_months < 3), "m_kids"),
                cohort_count(
                    male & known_age & (age_months >= 3) & (age_months < 6),
                    "m_weaners",
                ),
                cohort_count(
                    male & known_age & (age_months >= 6) & (age_months < 12),
                    "m_growers",
                ),
            ).where(
                Animal.farm_id == farm.id,
                Animal.status == AnimalStatus.ACTIVE.value,
            )
        )
    ).one()
    counts = {key: int(value) for key, value in counts_row._mapping.items()}
    current_head = sum(counts.values())

    # Historical rows are bounded and ordered by their latest economic/life
    # event. Active animals remain in the sample as mortality exposure.
    animal_rows = (
        await db.execute(
            select(
                Animal.id,
                Animal.sex,
                Animal.date_of_birth,
                Animal.estimated_dob,
                Animal.status,
                Animal.status_date,
                Animal.purchase_date,
                Animal.purchase_price,
                Animal.sale_price,
                Animal.sale_weight_kg,
            )
            .where(
                Animal.farm_id == farm.id,
                or_(
                    Animal.status == AnimalStatus.ACTIVE.value,
                    Animal.purchase_date.between(period_start, reference_date),
                    Animal.status_date.between(period_start, reference_date),
                ),
            )
            .order_by(
                func.coalesce(
                    Animal.status_date,
                    Animal.purchase_date,
                    Animal.date_of_birth,
                    Animal.estimated_dob,
                ).desc(),
                Animal.id.desc(),
            )
            .limit(_MAX_HISTORY_ROWS + 1)
        )
    ).all()
    if len(animal_rows) > _MAX_HISTORY_ROWS:
        animal_rows = animal_rows[:_MAX_HISTORY_ROWS]
        warnings.append(
            f"Animal-history calibration used the {_MAX_HISTORY_ROWS:,} most recent rows; "
            "current herd counts remain exact."
        )
    count_mapping = {
        "does": "does",
        "bucks": "bucks",
        "f_kids": "female_kids",
        "f_weaners": "female_weaners",
        "f_growers": "female_growers",
        "m_kids": "male_kids",
        "m_weaners": "male_weaners",
        "m_growers": "male_growers",
    }
    for source_key, target_key in count_mapping.items():
        count_previous = int(getattr(assumptions.herd, target_key))
        count_calibrated = counts[source_key]
        setattr(assumptions.herd, target_key, count_calibrated)
        record(
            f"herd.{target_key}",
            count_previous,
            count_calibrated,
            current_head,
            "Exact ACTIVE-animal cohort count on the reference date",
            "animals",
            medium=1,
            high=1,
        )
    # The observed flock is an opening balance, not evidence of the farmer's
    # permanent expansion ceiling. Preserve the preset plan unless the live doe
    # count already exceeds it; otherwise calibrating a 2-doe farm would force
    # every future female replacement to be sold forever.
    assumptions.herd.max_breeding_does = max(
        assumptions.herd.max_breeding_does,
        counts["does"],
    )
    if not current_head:
        warnings.append("No active animals were found; herd counts were calibrated to zero.")

    weight_rows = (
        await db.execute(
            select(
                WeightRecord.animal_id,
                WeightRecord.date,
                WeightRecord.weight_kg,
                Animal.sex,
                Animal.date_of_birth,
                Animal.estimated_dob,
            )
            .join(Animal, Animal.id == WeightRecord.animal_id)
            .where(
                Animal.farm_id == farm.id,
                WeightRecord.date >= period_start,
                WeightRecord.date <= reference_date,
            )
            .order_by(WeightRecord.date.desc(), WeightRecord.id.desc())
            .limit(_MAX_HISTORY_ROWS + 1)
        )
    ).all()
    if len(weight_rows) > _MAX_HISTORY_ROWS:
        weight_rows = weight_rows[:_MAX_HISTORY_ROWS]
        warnings.append(f"Weight calibration used the {_MAX_HISTORY_ROWS:,} most recent records.")
    weights_by_age: dict[int, list[float]] = defaultdict(list)
    latest_weight: dict[int, tuple[date, float, str, date | None]] = {}
    weight_history: dict[int, list[tuple[date, float]]] = defaultdict(list)
    for weight_row in weight_rows:
        dob = weight_row.date_of_birth or weight_row.estimated_dob
        age = _age_months(dob, weight_row.date)
        weight = float(weight_row.weight_kg)
        if age is not None and 0 <= age <= 12:
            weights_by_age[age].append(weight)
        weight_history[weight_row.animal_id].append((weight_row.date, weight))
        if weight_row.animal_id not in latest_weight:
            latest_weight[weight_row.animal_id] = (
                weight_row.date,
                weight,
                weight_row.sex,
                dob,
            )

    observed_curve_points = sum(len(values) for values in weights_by_age.values())
    if observed_curve_points >= 5 and len(weights_by_age) >= 3:
        previous_curve = list(assumptions.growth.weight_by_age_months)
        curve = _curve_from_observations(
            {age: median(values) for age, values in weights_by_age.items()},
            previous_curve,
        )
        assumptions.growth.weight_by_age_months = curve
        assumptions.growth.birth_weight_kg = curve[0]
        record(
            "growth.weight_by_age_months",
            previous_curve,
            curve,
            observed_curve_points,
            "Median recorded weight per age-month, isotonic-fitted; unobserved ages "
            "interpolated between fitted points and the preset shape rescaled outside them",
            "weight_records",
        )

    latest_adult_weights: dict[str, list[float]] = {"F": [], "M": []}
    for measured_on, weight, sex, dob in latest_weight.values():
        age = _age_months(dob, measured_on)
        if age is None or age >= 24:
            latest_adult_weights[sex].append(weight)
    for sex, field_name in (("F", "adult_weight_doe_kg"), ("M", "adult_weight_buck_kg")):
        values = latest_adult_weights[sex]
        if len(values) >= 3:
            adult_previous = float(getattr(assumptions.growth, field_name))
            adult_median = median(values)
            adult_floor = _adult_weight_floor(assumptions.growth, field_name)
            adult_calibrated = max(adult_floor, adult_median)
            setattr(assumptions.growth, field_name, adult_calibrated)
            # Weighed bucks lighter than the farm's own male yearling cannot
            # stand as the adult weight (the male curve would fall back to
            # them); the line names the floor instead of a 'median' it is not.
            record(
                f"growth.{field_name}",
                adult_previous,
                adult_calibrated,
                len(values),
                _MALE_ADULT_WEIGHT_FLOOR_METHOD
                if field_name == "adult_weight_buck_kg" and adult_median < adult_floor
                else "Median latest adult weight per animal",
                "weight_records",
            )

    breeding_rows = (
        await db.execute(
            select(BreedingRecord.outcome, BreedingRecord.breeding_date)
            .where(
                BreedingRecord.farm_id == farm.id,
                BreedingRecord.breeding_date >= period_start,
                BreedingRecord.breeding_date <= reference_date,
                # breeding-01: a pregnancy recorded from an off-farm or
                # estimated service is born confirmed; it says nothing about
                # how often the herd's own services take.
                herd_recorded_service_clause(),
            )
            .order_by(BreedingRecord.breeding_date.desc())
            .limit(_MAX_HISTORY_ROWS + 1)
        )
    ).all()
    if len(breeding_rows) > _MAX_HISTORY_ROWS:
        breeding_rows = breeding_rows[:_MAX_HISTORY_ROWS]
        warnings.append(
            f"Reproduction calibration used the {_MAX_HISTORY_ROWS:,} most recent services."
        )
    assessed = [
        breeding_row
        for breeding_row in breeding_rows
        if breeding_row.outcome
        in {
            BreedingOutcome.CONFIRMED_PREGNANT.value,
            BreedingOutcome.FAILED.value,
            BreedingOutcome.ABORTED.value,
        }
    ]
    if len(assessed) >= 5:
        conceived = sum(
            breeding_row.outcome
            in {
                BreedingOutcome.CONFIRMED_PREGNANT.value,
                BreedingOutcome.ABORTED.value,
            }
            for breeding_row in assessed
        )
        conception_previous = assumptions.reproduction.conception_rate
        conception_calibrated = conceived / len(assessed)
        assumptions.reproduction.conception_rate = conception_calibrated
        # The farm's own observed rate is a herd average that already embeds
        # its parity mix; keeping the literature parity table on top would
        # double-count the maiden/late-parity drag. Flatten it.
        conception_parity_previous = list(
            assumptions.reproduction.parity_multipliers.conception_rate
        )
        assumptions.reproduction.parity_multipliers.conception_rate = [1.0]
        record(
            "reproduction.conception_rate",
            conception_previous,
            conception_calibrated,
            len(assessed),
            "Pregnant-or-aborted services divided by assessed services",
            "breeding_records",
        )
        record(
            "reproduction.parity_multipliers.conception_rate",
            conception_parity_previous,
            [1.0],
            len(assessed),
            (
                "Flatten conception parity only because the observed herd rate "
                "already embeds its parity mix"
            ),
            "breeding_records",
        )

    kidding_rows = (
        await db.execute(
            select(
                KiddingRecord.id,
                KiddingRecord.doe_id,
                KiddingRecord.date,
                BreedingRecord.breeding_date,
                herd_recorded_service_clause().label("observed_service"),
                KidEntry.sex,
                KidEntry.status,
                KidEntry.birth_weight,
                KidEntry.mortality_reported_at,
                Animal.status.label("linked_status"),
                Animal.status_date.label("linked_status_date"),
            )
            .join(
                BreedingRecord,
                BreedingRecord.id == KiddingRecord.breeding_record_id,
            )
            .join(KidEntry, KidEntry.kidding_record_id == KiddingRecord.id)
            .outerjoin(Animal, Animal.id == KidEntry.animal_id)
            .where(
                KiddingRecord.farm_id == farm.id,
                KiddingRecord.date >= period_start,
                KiddingRecord.date <= reference_date,
            )
            .order_by(KiddingRecord.date.desc(), KiddingRecord.id.desc())
            .limit(_MAX_HISTORY_ROWS + 1)
        )
    ).all()
    if len(kidding_rows) > _MAX_HISTORY_ROWS:
        kidding_rows = kidding_rows[:_MAX_HISTORY_ROWS]
        warnings.append(
            f"Kidding calibration used the {_MAX_HISTORY_ROWS:,} most recent kid records."
        )
    kids_by_kidding: dict[int, list[object]] = defaultdict(list)
    kidding_meta: dict[int, tuple[date, date]] = {}
    for kid_row in kidding_rows:
        kids_by_kidding[kid_row.id].append(kid_row)
        # breeding-01: litters of an estimated-date pregnancy count, but its
        # breeding-to-kidding interval is a guess, not a gestation length.
        if kid_row.observed_service:
            kidding_meta[kid_row.id] = (kid_row.date, kid_row.breeding_date)
    if len(kids_by_kidding) >= 5:
        litter_sizes = [len(kids) for kids in kids_by_kidding.values()]
        litter_previous = assumptions.reproduction.litter_size
        litter_calibrated = _clamp(sum(litter_sizes) / len(litter_sizes), 0.5, 4.0)
        assumptions.reproduction.litter_size = litter_calibrated
        # Same parity note as the conception calibration above: the observed
        # mean litter is already parity-blended; a second parity layer would
        # double-count it.
        litter_parity_previous = list(assumptions.reproduction.parity_multipliers.litter_size)
        assumptions.reproduction.parity_multipliers.litter_size = [1.0]
        record(
            "reproduction.litter_size",
            litter_previous,
            litter_calibrated,
            len(litter_sizes),
            "Mean total kids recorded per kidding",
            "kidding_records/kid_entries",
        )
        record(
            "reproduction.parity_multipliers.litter_size",
            litter_parity_previous,
            [1.0],
            len(litter_sizes),
            (
                "Flatten litter-size parity only because the observed herd mean "
                "already embeds its parity mix"
            ),
            "kidding_records/kid_entries",
        )
        gestation_days = [(kidding - breeding).days for kidding, breeding in kidding_meta.values()]
        # Goat plausibility window (planned ~150 days, recorded band 100-200).
        valid_gestations = [days for days in gestation_days if 90 <= days <= 220]
        # breeding-fu-02: the litters gate counts estimated-date kiddings too,
        # so it says nothing about how many observed intervals there are. A
        # gestation needs its own five, like every other calibrated figure:
        # one observed service among four estimated ones is no herd gestation.
        if len(valid_gestations) >= 5:
            previous_gestation = assumptions.reproduction.gestation_months
            calibrated_gestation = min(7, max(1, round(median(valid_gestations) / 30.44)))
            assumptions.reproduction.gestation_months = calibrated_gestation
            record(
                "reproduction.gestation_months",
                previous_gestation,
                calibrated_gestation,
                len(valid_gestations),
                "Median breeding-to-kidding interval rounded to model months",
                "breeding_records/kidding_records",
            )
    kid_count = len(kidding_rows)
    # Stillborn kids weigh far less than live-born ones, so including them
    # drags the median down under a method string that promises live-born.
    recorded_birth_weights = [
        float(kid_row.birth_weight)
        for kid_row in kidding_rows
        if kid_row.status != "STILLBORN"
        and kid_row.birth_weight is not None
        and kid_row.birth_weight > 0.0
    ]
    if len(recorded_birth_weights) >= 5:
        previous_birth_weight = assumptions.growth.birth_weight_kg
        calibrated_birth_weight = median(recorded_birth_weights)
        previous_curve = list(assumptions.growth.weight_by_age_months)
        curve = list(previous_curve)
        curve[0] = calibrated_birth_weight
        for index in range(1, len(curve)):
            curve[index] = max(curve[index], curve[index - 1])
        assumptions.growth.birth_weight_kg = calibrated_birth_weight
        assumptions.growth.weight_by_age_months = curve
        curve_evidence = next(
            (item for item in evidence if item.path == "growth.weight_by_age_months"), None
        )
        if curve_evidence is not None:
            curve_evidence.calibrated_value = curve
            curve_evidence.method += "; age zero set from median recorded birth weight"
            curve_evidence.source += "/kid_entries"
        elif curve != previous_curve:
            # Without the growth-curve branch there is no row to amend, yet the
            # forward max above can still lift later ages. Record that change
            # rather than mutating the returned curve with no stated basis.
            record(
                "growth.weight_by_age_months",
                previous_curve,
                curve,
                len(recorded_birth_weights),
                "Age zero set from median recorded live-born birth weight, "
                "later ages raised only where the curve would otherwise decrease",
                "kid_entries",
            )
        record(
            "growth.birth_weight_kg",
            previous_birth_weight,
            calibrated_birth_weight,
            len(recorded_birth_weights),
            "Median recorded live-born kid birth weight",
            "kid_entries",
        )
    if kid_count >= 10:
        stillborn = sum(kid_row.status == "STILLBORN" for kid_row in kidding_rows)
        alive_rows = [kid_row for kid_row in kidding_rows if kid_row.status != "STILLBORN"]
        female_alive = sum(kid_row.sex == "F" for kid_row in alive_rows)
        previous_stillbirth = assumptions.reproduction.stillbirth_rate
        # ReproductionAssumptions.stillbirth_rate is le=0.5. An unclamped ratio
        # from a disease year sailed past that ceiling and made the final
        # model_validate — and therefore the whole endpoint — fail.
        observed_stillbirth = stillborn / kid_count
        assumptions.reproduction.stillbirth_rate = min(0.5, observed_stillbirth)
        if observed_stillbirth > 0.5:
            warnings.append(
                f"Observed stillbirth rate {observed_stillbirth:.0%} exceeds the model "
                "ceiling of 50%; it was capped at 50%."
            )
        record(
            "reproduction.stillbirth_rate",
            previous_stillbirth,
            assumptions.reproduction.stillbirth_rate,
            kid_count,
            "Stillborn kid entries divided by all kid entries, capped at the model ceiling",
            "kid_entries",
        )
        if alive_rows:
            previous_sex_ratio = assumptions.reproduction.sex_ratio_female
            assumptions.reproduction.sex_ratio_female = female_alive / len(alive_rows)
            record(
                "reproduction.sex_ratio_female",
                previous_sex_ratio,
                assumptions.reproduction.sex_ratio_female,
                len(alive_rows),
                "Female live-born entries divided by all live-born entries",
                "kid_entries",
            )
        # A kid born last month cannot yet have died of anything in months two
        # or three of its pre-weaning life. Counting it in the denominator
        # dilutes the rate, so only kiddings old enough to have completed the
        # exposure are eligible.
        weaned_rows = [
            row
            for row in alive_rows
            if _class_boundary(row.date, 3) <= reference_date
            and not (
                row.linked_status in {AnimalStatus.SOLD.value, AnimalStatus.CULLED.value}
                and row.linked_status_date is not None
                and row.linked_status_date < _class_boundary(row.date, 3)
            )
        ]
        if weaned_rows:
            died = sum(
                (
                    kid_row.linked_status == AnimalStatus.DEAD.value
                    and kid_row.linked_status_date is not None
                    and kid_row.date
                    <= kid_row.linked_status_date
                    < _class_boundary(kid_row.date, 3)
                )
                or (
                    kid_row.linked_status_date is None
                    and kid_row.status == "DIED"
                    and kid_row.mortality_reported_at is not None
                    and kid_row.date
                    <= kid_row.mortality_reported_at
                    < _class_boundary(kid_row.date, 3)
                )
                for kid_row in weaned_rows
            )
            previous_kid_mortality = assumptions.mortality.kid_pre_weaning
            # The engine consumes kid_pre_weaning as a WHOLE-PHASE rate: the
            # pre-wean class removes exactly this fraction of each crop
            # (engine.py phase_monthly_mortality_rate). Write the observed
            # phase fraction directly — annualizing it (1-(1-x)^(12/3))
            # inflated a 10% observed loss into a 34% modelled loss (3.4x).
            calibrated_kid_mortality = min(0.9, died / len(weaned_rows))
            assumptions.mortality.kid_pre_weaning = calibrated_kid_mortality
            record(
                "mortality.kid_pre_weaning",
                previous_kid_mortality,
                assumptions.mortality.kid_pre_weaning,
                len(weaned_rows),
                "Live-born kid deaths in the model's first three 30.44-day months, "
                "from linked animal "
                "death dates (birth-entry report date only when no linked exit date exists), "
                "divided by births old enough to have completed that phase, excluding earlier "
                "sales/culls; each kid counts once",
                "kid_entries/animals",
            )

    # Class mortality is measured as deaths per animal-month at risk. Counting heads instead put
    # survivors in whatever class they had aged into by the reference date while their class-mates'
    # deaths stayed behind, so the two transient classes (post-weaning kid, grower) could report a
    # death count larger than the population it was divided by. Exposure accumulates in DAYS over
    # 30.44-day class boundaries and converts to animal-months once at the end, keeping boundaries
    # and denominator in a single convention.
    mortality_exposure_days: dict[str, float] = defaultdict(float)
    mortality_animals: dict[str, int] = defaultdict(int)
    mortality_deaths: dict[str, int] = defaultdict(int)
    # (class, first age-month inclusive, last age-month exclusive; None = open)
    _CLASSES: tuple[tuple[str, int, int | None], ...] = (
        ("kid_post_weaning", 3, 6),
        ("grower", 6, 12),
        ("adult", 12, None),
    )
    for mortality_row in animal_rows:
        dob = mortality_row.date_of_birth or mortality_row.estimated_dob
        died_in_window = (
            mortality_row.status == AnimalStatus.DEAD.value
            and mortality_row.status_date is not None
            and period_start <= mortality_row.status_date <= reference_date
        )
        # An animal stops being at risk when it leaves the herd; an ACTIVE one
        # is at risk right up to the reference date.
        left_on = (
            mortality_row.status_date
            if mortality_row.status != AnimalStatus.ACTIVE.value
            and mortality_row.status_date is not None
            else reference_date
        )
        observed_end = min(reference_date, left_on)
        if dob is None:
            # Unknown age counts as adult for the whole observed span, matching
            # the herd-snapshot convention used above. The open-ended span has
            # no class boundary to honor, so it is measured directly in days.
            exposure_start = max(period_start, mortality_row.purchase_date or period_start)
            days = (observed_end - exposure_start).days if observed_end > exposure_start else 0
            if days > 0:
                mortality_exposure_days["adult"] += days
                mortality_animals["adult"] += 1
                if died_in_window:
                    mortality_deaths["adult"] += 1
            continue
        for group, from_age, to_age in _CLASSES:
            class_start = _class_boundary(dob, from_age)
            class_end = _class_boundary(dob, to_age) if to_age is not None else observed_end
            overlap_days = (
                min(observed_end, class_end)
                - max(
                    period_start,
                    mortality_row.purchase_date or period_start,
                    class_start,
                )
            ).days
            if overlap_days <= 0:
                continue
            mortality_exposure_days[group] += overlap_days
            mortality_animals[group] += 1
            if died_in_window and class_start <= mortality_row.status_date < (
                _class_boundary(dob, to_age) if to_age is not None else date.max
            ):
                mortality_deaths[group] += 1
    for group, field_name in (
        ("adult", "adult"),
        ("grower", "grower"),
        ("kid_post_weaning", "kid_post_weaning"),
    ):
        exposure_months = mortality_exposure_days[group] / DAYS_PER_MONTH
        # Twelve animal-months is one animal-year: below that a single death
        # implies an absurd rate, so it is not evidence of anything.
        if exposure_months >= 12.0 and mortality_animals[group] >= 10:
            mortality_previous = float(getattr(assumptions.mortality, field_name))
            mortality_calibrated = min(
                0.9,
                _annual_fraction_from_exposure(
                    mortality_deaths[group],
                    exposure_months,
                    period_months=3.0 if group == "kid_post_weaning" else 12.0,
                ),
            )
            setattr(assumptions.mortality, field_name, mortality_calibrated)
            record(
                f"mortality.{field_name}",
                mortality_previous,
                mortality_calibrated,
                mortality_animals[group],
                (
                    "Deaths per animal-month at risk, converted to the whole three-month "
                    "post-weaning phase probability"
                    if group == "kid_post_weaning"
                    else "Deaths per animal-month at risk in the class, converted to an annual rate"
                ),
                "animals",
            )

    female_purchase_prices: list[float] = []
    male_purchase_prices: list[float] = []
    sale_prices_per_kg: list[tuple[date, float]] = []
    cull_doe_prices_per_kg: list[float] = []
    cull_buck_prices_per_kg: list[float] = []
    fallback_sale_weights = 0
    excluded_sale_weights = 0
    # Observed Bakrid-month prices already embed the festival premium the
    # engine will re-apply through festival_sale_months — deflate those
    # observations back to the plain market level before deriving the base
    # prices and the seasonal curve, or the premium counts twice. Only when
    # the run will actually apply festival pricing (a preset carrying an
    # explicit empty festival list would never re-add the premium — deflating
    # it there just biased the base price down ~26% on Bakrid-month
    # observations for nothing), and only for the sales the engine re-applies
    # it to (planning-02, market.festival_price_applies): a 9-month male or a
    # doeling sold in the Bakrid month never earned the premium and the
    # projection will not add it back, while a cull buck sold then did and
    # will. A sale with no recorded age keeps the deflation it always had
    # (the lower, safer base for a lender's projection).
    festival_active = bool(assumptions.sales.festival_sale_months) or (
        assumptions.sales.eid_month > 0
    )
    festival_deflator = 1.0 / (1.0 + assumptions.sales.eid_price_uplift)

    def _deflated(sold_on: date, price: float, *, male: bool, age_months: int | None) -> float:
        if (
            festival_active
            and _is_bakrid_month(sold_on)
            and festival_price_applies(assumptions.sales, male=male, age_months=age_months)
        ):
            return price * festival_deflator
        return price

    for pricing_row in animal_rows:
        if (
            pricing_row.purchase_price is not None
            and pricing_row.purchase_date is not None
            and period_start <= pricing_row.purchase_date <= reference_date
        ):
            purchase_age = _age_months(
                pricing_row.date_of_birth or pricing_row.estimated_dob,
                pricing_row.purchase_date,
            )
            adult_age = (
                assumptions.reproduction.age_at_first_breeding_months
                if pricing_row.sex == "F"
                else 12
            )
            # Adult foundation-stock prices must not be diluted by kid or
            # weaner purchases. Unknown-age purchases follow the operational
            # snapshot convention and count as adults.
            if purchase_age is None or purchase_age >= adult_age:
                target = female_purchase_prices if pricing_row.sex == "F" else male_purchase_prices
                target.append(_as_float(pricing_row.purchase_price))
        if (
            pricing_row.sale_price is None
            or pricing_row.status_date is None
            or not period_start <= pricing_row.status_date <= reference_date
        ):
            continue
        measured = (
            _as_float(pricing_row.sale_weight_kg)
            if pricing_row.sale_weight_kg is not None
            else None
        )
        if measured is None:
            measured = next(
                (
                    weight
                    for measured_on, weight in weight_history.get(pricing_row.id, [])
                    if 0
                    <= (pricing_row.status_date - measured_on).days
                    <= _SALE_WEIGHT_FALLBACK_MAX_DAYS
                ),
                None,
            )
            if measured is not None:
                fallback_sale_weights += 1
        if measured is None or measured <= 0.0:
            excluded_sale_weights += 1
            continue
        unit_price = _as_float(pricing_row.sale_price) / measured
        sold_on = pricing_row.status_date
        male = pricing_row.sex == "M"
        # cull_candidate is a live worklist flag and is cleared at every
        # terminal transition. CULLED is the durable disposition fact. A cull
        # is an adult (no age: past the minimum), a sale is priced at the
        # animal's age that day.
        if pricing_row.status == AnimalStatus.CULLED.value and not male:
            cull_doe_prices_per_kg.append(
                _deflated(sold_on, unit_price, male=False, age_months=None)
            )
        elif pricing_row.status == AnimalStatus.CULLED.value:
            cull_buck_prices_per_kg.append(
                _deflated(sold_on, unit_price, male=True, age_months=None)
            )
        else:
            age_at_sale = _age_months(
                pricing_row.date_of_birth or pricing_row.estimated_dob, sold_on
            )
            sale_prices_per_kg.append(
                (sold_on, _deflated(sold_on, unit_price, male=male, age_months=age_at_sale))
            )

    if fallback_sale_weights:
        warnings.append(
            f"{fallback_sale_weights} sale-price observations used an estimated exit weight "
            f"from a routine weighing within {_SALE_WEIGHT_FALLBACK_MAX_DAYS} days before sale."
        )
    if excluded_sale_weights:
        warnings.append(
            f"{excluded_sale_weights} sale-price observations were excluded: no recorded "
            f"sale weight or routine weighing within {_SALE_WEIGHT_FALLBACK_MAX_DAYS} days."
        )

    for values, field_name in (
        (female_purchase_prices, "doe_purchase_price"),
        (male_purchase_prices, "buck_purchase_price"),
    ):
        if len(values) >= 3:
            purchase_previous = float(getattr(assumptions.herd, field_name))
            purchase_calibrated = min(MAX_MONEY, median(values))
            setattr(assumptions.herd, field_name, purchase_calibrated)
            record(
                f"herd.{field_name}",
                purchase_previous,
                purchase_calibrated,
                len(values),
                "Median recorded per-head purchase price",
                "animals",
            )
    if len(sale_prices_per_kg) >= 5:
        sale_previous = assumptions.sales.meat_price_per_kg
        # Already deflated where the premium will be re-applied (above).
        deflated_prices = sale_prices_per_kg
        sale_calibrated = min(MAX_MONEY, median([price for _sold_on, price in deflated_prices]))
        by_month: dict[int, list[float]] = defaultdict(list)
        for sold_on, price in deflated_prices:
            by_month[sold_on.month].append(price)
        if len(sale_prices_per_kg) >= 12 and len(by_month) >= 4 and sale_calibrated > 0.0:
            previous_curve = list(assumptions.sales.monthly_meat_price_multipliers)
            raw_curve = [
                median(by_month[month]) / sale_calibrated if month in by_month else 1.0
                for month in range(1, 13)
            ]
            # Renormalise to mean exactly 1.0: the base price is the annual
            # mean, and a curve averaging 0.9 silently redefines it as a
            # peak-month price (the same fix the schema default factory makes).
            clamped_curve = [_clamp(value, 0.25, 4.0) for value in raw_curve]
            seasonal_mean = sum(clamped_curve) / 12.0
            curve = _normalized_seasonality(clamped_curve)
            # Transfer the normalization scale into the base, preserving the
            # fitted (clamped) monthly levels rather than lowering every price.
            sale_calibrated = min(MAX_MONEY, sale_calibrated * seasonal_mean)
            assumptions.sales.monthly_meat_price_multipliers = curve
            record(
                "sales.monthly_meat_price_multipliers",
                previous_curve,
                curve,
                len(sale_prices_per_kg),
                "Calendar-month median live-weight price divided by overall median "
                "(festival-deflated, ratios clamped to 0.25–4, normalized to mean 1.0 "
                "with the scale transferred to the base price)",
                "animals/weight_records",
            )
        assumptions.sales.meat_price_per_kg = sale_calibrated
        record(
            "sales.meat_price_per_kg",
            sale_previous,
            sale_calibrated,
            len(sale_prices_per_kg),
            _SALE_PRICE_METHOD,
            "animals/weight_records",
        )
    for values, field_name in (
        (cull_doe_prices_per_kg, "cull_doe_price_per_kg"),
        (cull_buck_prices_per_kg, "cull_buck_price_per_kg"),
    ):
        if len(values) >= 3:
            cull_previous = float(getattr(assumptions.sales, field_name))
            cull_calibrated = min(MAX_MONEY, median(values))
            setattr(assumptions.sales, field_name, cull_calibrated)
            record(
                f"sales.{field_name}",
                cull_previous,
                cull_calibrated,
                len(values),
                _CULL_PRICE_METHOD,
                "animals/weight_records",
            )

    # Complete-window aggregates keep both numerators and evidence counts exact
    # without transferring an unbounded ledger (income never consumes a row quota).
    structured_feed = (
        FeedInventory.category.is_not(None)
        & Transaction.feed_quantity_kg.is_not(None)
        & Transaction.feed_unit_price_per_kg.is_not(None)
    )
    expense_rows = (
        await db.execute(
            select(
                Transaction.category,
                FeedInventory.category.label("feed_category"),
                func.min(Transaction.date).label("first_expense"),
                func.sum(Transaction.amount).label("amount"),
                func.count(Transaction.id).label("expense_count"),
                func.sum(Transaction.feed_quantity_kg)
                .filter(structured_feed)
                .label("feed_quantity"),
                func.sum(Transaction.feed_quantity_kg * Transaction.feed_unit_price_per_kg)
                .filter(structured_feed)
                .label("feed_spend"),
                func.count(Transaction.id).filter(structured_feed).label("feed_count"),
            )
            .outerjoin(FeedInventory, FeedInventory.id == Transaction.feed_inventory_id)
            .where(
                Transaction.farm_id == farm.id,
                Transaction.date >= period_start,
                Transaction.date <= reference_date,
                Transaction.voided_at.is_(None),
                Transaction.type == "EXPENSE",
            )
            .group_by(Transaction.category, FeedInventory.category)
        )
    ).all()
    true_first_expense = min((row.first_expense for row in expense_rows), default=None)
    feed_spend: dict[str, float] = defaultdict(float)
    feed_quantity: dict[str, float] = defaultdict(float)
    feed_samples: dict[str, int] = defaultdict(int)
    category_expense: dict[str, float] = defaultdict(float)
    category_samples: dict[str, int] = defaultdict(int)
    for row in expense_rows:
        category_expense[row.category] += _as_float(row.amount)
        category_samples[row.category] += row.expense_count
        if row.feed_category is not None and row.feed_count:
            feed_quantity[row.feed_category] += _as_float(row.feed_quantity)
            feed_spend[row.feed_category] += _as_float(row.feed_spend)
            feed_samples[row.feed_category] += row.feed_count
    for feed_category, field_name in (
        ("ROUGHAGE_WET", "purchased_green_price_per_kg"),
        ("ROUGHAGE_DRY", "dry_price_per_kg"),
        ("CONCENTRATE", "concentrate_price_per_kg"),
    ):
        quantity = feed_quantity[feed_category]
        if quantity > 0.0:
            feed_previous = float(getattr(assumptions.feed, field_name))
            feed_calibrated = min(MAX_MONEY, feed_spend[feed_category] / quantity)
            setattr(assumptions.feed, field_name, feed_calibrated)
            sample_size = feed_samples[feed_category]
            record(
                f"feed.{field_name}",
                feed_previous,
                feed_calibrated,
                sample_size,
                "Quantity-weighted structured feed purchase unit price",
                "transactions/feed_inventory",
            )

    # A per-month cost must be divided by the months the ledger actually
    # covers, not by the window the caller happened to ask for. A six-month-old
    # farm queried with the default lookback_months=24 had every recurring cost
    # reported at a quarter of its real level, which is the direction that makes
    # an unviable project look financeable. The span reads the full-window
    # minimum above, from the same complete expense window as the numerator.
    if true_first_expense is not None:
        # ceil(), not round()+1: the +1 counted the first month inclusive, which over-counted by a
        # full month at exact whole-month spans (a 12.0-month ledger divided by 13 understated every
        # recurring cost by ~8%) and at halves that round up. Ceil already treats any elapsed
        # fraction as one more covered month and the max() keeps a same-month ledger at one month.
        observed_months = max(1, ceil(_months_between(true_first_expense, reference_date)))
        cost_months = min(lookback_months, observed_months)
    else:
        cost_months = lookback_months
    if cost_months < lookback_months:
        warnings.append(
            f"Recurring costs were averaged over the {cost_months} month(s) of ledger "
            f"history that exist, not the {lookback_months} month(s) requested."
        )
    cost_basis = f"divided by the {cost_months} month(s) of ledger history"

    labour_total = category_expense["LABOUR"]
    if labour_total > 0.0:
        labour_previous = assumptions.costs.labour_per_month
        # ``labour_per_month`` is a PER-ATTENDANT wage: the engine books
        # ``labour_units_for(does, ...) * labour_per_month`` — half-unit
        # attendants scaling with ADULT breeding females (TNAU/NABARD norm is
        # one worker per ~50 does *with progeny*), zero units for family
        # labour or an empty flock. The ledger only knows the farm's whole
        # labour bill, so it must be split across the attendants the engine's
        # OWN basis implies — via the shared helper, so the two cannot drift.
        # Dividing by whole attendants halved the modelled bill of every
        # flock the engine books at half units (P2-4).
        adult_females = counts["does"]
        labour_units = labour_units_for(
            adult_females,
            bool(assumptions.costs.family_labour),
            assumptions.costs.labour_per_head_threshold,
        )
        if labour_units <= 0.0:
            # Zero implied attendants (family labour or no does): the engine
            # books no cash labour whatever the wage, so no wage can be
            # inferred from the bill. Keep the configured wage and say so
            # instead of silently zeroing or dividing by zero.
            sample_size = category_samples["LABOUR"]
            record(
                "costs.labour_per_month",
                labour_previous,
                labour_previous,
                sample_size,
                (
                    f"Labour expense of {labour_total:.0f} was NOT spread onto a per-attendant "
                    f"wage: with {adult_females} adult female(s) the engine's labour basis "
                    f"implies 0 paid attendant units, so the configured wage was left unchanged."
                ),
                "transactions",
            )
        else:
            labour_calibrated = min(MAX_MONEY, labour_total / cost_months / labour_units)
            assumptions.costs.labour_per_month = labour_calibrated
            sample_size = category_samples["LABOUR"]
            record(
                "costs.labour_per_month",
                labour_previous,
                labour_calibrated,
                sample_size,
                (
                    f"Total labour expense {cost_basis}, then split across the "
                    f"{labour_units} attendant unit(s) implied by {adult_females} adult "
                    f"female(s) (the engine's labour basis, matching one worker per "
                    f"~{assumptions.costs.labour_per_head_threshold} does with progeny)"
                ),
                "transactions",
            )
    vet_total = category_expense["VET"] + category_expense["MEDICINE"]
    if vet_total > 0.0 and current_head > 0:
        vet_previous = assumptions.costs.vet_per_animal_per_year
        vet_calibrated = min(MAX_MONEY, vet_total * 12.0 / cost_months / current_head)
        assumptions.costs.vet_per_animal_per_year = vet_calibrated
        sample_size = category_samples["VET"] + category_samples["MEDICINE"]
        record(
            "costs.vet_per_animal_per_year",
            vet_previous,
            vet_calibrated,
            sample_size,
            f"Vet and medicine spend {cost_basis}, annualized and divided by active head",
            "transactions/animals",
        )
    misc_total = category_expense["OTHER"]
    if misc_total > 0.0:
        misc_previous = assumptions.costs.misc_overhead_per_month
        misc_calibrated = min(MAX_MONEY, misc_total / cost_months)
        assumptions.costs.misc_overhead_per_month = misc_calibrated
        sample_size = category_samples["OTHER"]
        record(
            "costs.misc_overhead_per_month",
            misc_previous,
            misc_calibrated,
            sample_size,
            f"Total other operating expense {cost_basis}",
            "transactions",
        )

    # SimulationAssumptions._adult_weight_above_yearling requires the adult doe
    # to be at least the heaviest point of the 0-12 month curve, and the adult
    # buck at least the male yearling weight: that point plus the young-male
    # premium, capped at MAX_WEIGHT_KG (planning-17). Several branches above
    # can raise that curve, and the adult weights are only recalibrated when
    # three animals aged 24 months or more carry a weight record — a young
    # herd tripped the validator and the whole endpoint failed (it answers 500
    # for a calibrated set its own schema refuses). Reconcile once, here,
    # after every curve mutation. Each floor is itself an admissible weight
    # (_adult_weight_floor), so the lift below always validates, also when a
    # mis-keyed record has put the curve near the 1000 kg ceiling.
    for field_name in ("adult_weight_doe_kg", "adult_weight_buck_kg"):
        floor = _adult_weight_floor(assumptions.growth, field_name)
        raised_from = float(getattr(assumptions.growth, field_name))
        if raised_from >= floor:
            continue
        setattr(assumptions.growth, field_name, floor)
        path = f"growth.{field_name}"
        if field_name == "adult_weight_doe_kg":
            record(
                path,
                raised_from,
                floor,
                observed_curve_points,
                "Raised to the heaviest calibrated yearling weight; the breed preset's "
                "adult weight was below the growth this farm actually records",
                "weight_records",
            )
            continue
        earlier = next((item for item in evidence if item.path == path), None)
        if earlier is not None:
            # The weighed bucks' median above already reported the buck, and a
            # later curve change (the birth-weight step) lifted its floor:
            # amend that line rather than list the field twice (the evidence
            # table keys its rows by path).
            earlier.calibrated_value = floor
            earlier.method = _MALE_ADULT_WEIGHT_FLOOR_METHOD
            continue
        record(
            path,
            raised_from,
            floor,
            observed_curve_points,
            _MALE_ADULT_WEIGHT_FLOOR_METHOD,
            "weight_records",
        )

    covered_groups = {item.path.split(".", maxsplit=1)[0] for item in evidence}
    target_groups = {"herd", "growth", "reproduction", "mortality", "sales", "feed", "costs"}
    missing_groups = sorted(target_groups - covered_groups)
    if missing_groups:
        warnings.append(
            "No sufficient farm evidence for: "
            + ", ".join(missing_groups)
            + "; preset values remain."
        )
    low_confidence = sum(item.confidence == "low" for item in evidence)
    if low_confidence:
        warnings.append(
            f"{low_confidence} calibrated input(s) have low confidence; "
            "review them before lending or investment decisions."
        )

    validated = SimulationAssumptions.model_validate(assumptions.model_dump())
    return FarmCalibrationOut(
        assumptions=validated,
        evidence=evidence,
        warnings=warnings,
        coverage_score=len(covered_groups & target_groups) / len(target_groups),
        reference_date=reference_date,
        lookback_months=lookback_months,
    )
