"""Assumption model for the bio-economic herd simulation.

Every field carries a default, so ``SimulationAssumptions()`` is a complete,
valid Osmanabadi stall-fed baseline unit (50 does + 2 bucks, 120 months).
All sub-models forbid extra keys so API payloads fail loudly on typos.

Default-preset DECISION RECORD: the defaults remain the sourced stress-conservative reference
case; numeric re-baselining toward a "bankable" unit was evaluated and
REJECTED on modeling-integrity grounds. Every price/cost input is pinned to
a cited 2025-26 Telangana source, and the engine's own break-even search
shows what flipping the sign would take (model 3.8.0 figures): the unit
needs ≈₹462/kg live weight against the sourced ₹370/kg farm-gate default
(+25%), while its 10-year accounting profit is ≈ −₹1.5 lakh on a ₹2.0M
project — the enterprise operates near break-even and cannot pay a 12%
capital charge. Removing the financing layer does not rescue it (unlevered
NPV ≈ −₹9.4 lakh) and neither does the semi-intensive system (≈ −₹12.1 lakh
unlevered: slower field growth outweighs the 30% grazing discount), so only
unsourced price hikes or cost cuts would manufacture positivity — exactly the
input-tuning-to-output that model-risk standards prohibit. The reference case
therefore stays honest and the run's narrative surfaces the decision-relevant
diagnostics (break-even price vs assumed market, accounting result vs
capital charge) instead of a bare "NOT VIABLE". Do not call this shape
"the bankable/NABARD unit"; NABARD's model projects predate the 2025-26
cost base documented per-field below. (Model 3.6.0/3.7.0 read ≈₹454/kg,
≈ −₹58k, ≈ −₹8.5 lakh and ≈ −₹12.1 lakh: they booked the Bakrid premium on
9-11-month males no Qurbani buyer takes; see below.)

Qurbani-age DECISION RECORD (planning-02, model 3.8.0): the Bakrid premium is
paid only for animals a Qurbani buyer takes (sales.festival_min_age_months =
12, the Hanafi rule; sales.festival_uplift_scope = 'males': young males of
that age plus cull bucks), and the festival hold keeps only males who reach
that age by the festival. Reference-unit probe (these defaults, 120 months
from 2026-08; planning-04's hold ageing and planning-17's weights past 12
months are in, planning-11's single ration definition is not yet):

- model 3.7.0 at its 2-month hold put the premium on 9-11-month males: NPV
  −₹8.30 lakh, 10-year meat revenue ₹68.3 lakh, extra working capital
  ₹15.5 lakh. Under the age gate that hold carries no male to 12 and is
  inert: NPV −₹10.42 lakh, meat revenue ₹63.4 lakh, extra working capital
  ₹17.6 lakh. So 3.7.0 overstated meat revenue by ≈₹4.9 lakh and NPV by
  ≈₹2.1 lakh and understated the working-capital need by ≈₹2.0 lakh;
- under the gate, holds of 3, 4, 5, 6, 7 and 8 months give NPVs of −₹9.84,
  −₹9.49, −₹9.16, −₹8.79, −₹8.41 and −₹8.08 lakh: at this feed costing NPV
  keeps rising with the hold, with no interior optimum through 8 months.

The 5-month default hold is therefore a husbandry choice, not the NPV
optimum: a 9-month finisher is held 3-5 months and sold at 12-14 months, the
researched 12-15-month Qurbani group; longer holds carry yearlings past it on
a ration this model may under-cost. The optimizer's ±2-month radius searches
holds of 3-7 months around it. Re-run the probe and re-confirm both values
once planning-11 re-costs the ration (a dearer grower ration shortens the
profitable hold); the probe re-run after planning-17 is the one above.
The dashboard's Bakrid advice opens DEFAULT_FESTIVAL_HOLD_MONTHS before
Bakrid, so re-confirming the hold also re-confirms how early that advice
appears.
"""

import math
import re
from datetime import date
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..models.enums import IngredientCategory
from ..models.feed_rules import INGREDIENT_CATEGORY_DM_FRACTION

# Every numeric assumption must be finite and preserve its JSON type: NaN/inf
# would propagate through a
# run and crash JSON serialization of the result (500) — reject at 422 time.
FiniteFloat = Annotated[float, Field(strict=True, allow_inf_nan=False)]

# Head-count ceiling for starting cohorts / scheduled event counts: far above
# any real farm, small enough that cohort arithmetic can't overflow float64.
MAX_HEAD = 100_000

# Event-document ceiling shared by the schema bound on SimulationAssumptions
# and the planner's purchase-chunk budget arithmetic (RT-L8-1): one constant
# so the planner can never reject plans the schema admits, or over-admit
# plans the schema would refuse after materialization.
MAX_PLAN_EVENTS = 500

# Ceiling for the labour-scaling divisor only: float-exact (< 2**53) so the
# engine's ``total_herd / threshold`` stays finite, huge so stored scenarios
# that predate any bound keep revalidating. See CostsAssumptions.
MAX_LABOUR_PER_HEAD_THRESHOLD = 10**15

# Magnitude caps mirror schemas/common.py: finite-but-huge inputs (1e308)
# pass the NaN/inf guard yet overflow derived math (revenue = head × kg × ₹)
# into inf/NaN, which then crashes JSON serialization of the run (500).
# ₹1e9 (100 crore) for money/prices and 1000 kg for live weights are far past
# anything the domain can legitimately reach.
MAX_MONEY = 1_000_000_000
MAX_WEIGHT_KG = 1000
# A million acres / a thousand tonnes DM per acre: orders of magnitude past
# real fodder cultivation, small enough to keep area × yield products finite.
MAX_FODDER_ACRES = 1_000_000
MAX_FODDER_YIELD_T = 1000
# Agronomic floor (~10 kg DM/acre/yr): a denominator-sized yield turns the
# land requirement absurd or overflowing (1e-300 → 1e301 acres), so the bound
# is a floor, not merely > 0 (red-team RT-L8-4). Monte Carlo clamps that
# perturb this field must revalidate against this same floor.
MIN_FODDER_YIELD_T = 0.01
# Monte Carlo spread multipliers: a 100x swing is already absurd.
MAX_RISK_MULTIPLIER = 100.0
# Price/yield seasonality is deliberately bounded more tightly than an
# arbitrary Monte Carlo spread: a 10x month-to-month multiplier is already well
# beyond a useful farm-planning input while still allowing severe stress cases.
MAX_SEASONAL_MULTIPLIER = 10.0

# A live weight in kg, bounded so head × kg × ₹ products stay finite.
WeightKg = Annotated[FiniteFloat, Field(gt=0.0, le=MAX_WEIGHT_KG)]

# The age (months) a goat must have completed to be valid for Qurbani under
# the Hanafi rule most Telangana buyers follow (planning-02). The default of
# sales.festival_min_age_months, and the age the dashboard's Bakrid advice
# counts from (services/dashboard.py), so the two cannot drift.
QURBANI_MIN_AGE_MONTHS = 12

# The default festival hold (planning-02): the most months the projection
# keeps a male past his finish for a festival (sales.festival_hold_months).
# The dashboard's Bakrid advice opens this many calendar months before Bakrid
# (services/dashboard.py), so it never asks the owner to wait more than this
# many months from today for the festival.
DEFAULT_FESTIVAL_HOLD_MONTHS = 5


def _normalized_seasonality(multipliers: list[float]) -> list[float]:
    """Rescale twelve monthly multipliers so their mean is exactly 1.0.

    The base price is documented as the *annual mean* live-weight price; a
    hand-written seasonal curve whose average is 0.98 quietly re-defines it as
    a peak-month price and understates every month of the year by 2%.
    """
    mean = sum(multipliers) / len(multipliers)
    if mean <= 0.0:
        return [1.0] * 12
    return [value / mean for value in multipliers]


class _Group(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# The longest horizon a run may take (MetaAssumptions.horizon_months); a
# festival list derived for any horizon is a prefix of the chain for this one.
_MAX_HORIZON_MONTHS = 240
# The start month every preset has been built with since the first commit
# (MetaAssumptions.start_year_month, unchanged in git history). A stored list
# with no anchor key that is a prefix of this month's Bakrid chain came from a
# preset; frozen here so a later change of the default cannot re-read old
# documents.
_LEGACY_PRESET_FESTIVAL_ANCHOR = "2026-08"


def _real_year_month(value: str, field: str) -> str:
    """A calendar month the engine can place: YYYY-MM, years 1900-2200."""
    match = re.fullmatch(r"(\d{4})-(\d{2})", value)
    if (
        match is None
        or not 1 <= int(match.group(2)) <= 12
        or not 1900 <= int(match.group(1)) <= 2200
    ):
        raise ValueError(f"{field} must be a real YYYY-MM (e.g. '2026-08')")
    return value


class MetaAssumptions(_Group):
    """Run horizon and calendar anchoring."""

    horizon_months: int = Field(default=120, ge=12, le=_MAX_HORIZON_MONTHS)
    # "YYYY-MM"; simulation month 1 falls in this calendar month. It places
    # both the January-indexed seasonal price curves and the Bakrid festival
    # months (sales.festival_sale_months counts from it) on real calendar
    # months, so moving it moves every month-indexed price.
    start_year_month: str = "2026-08"

    @field_validator("start_year_month")
    @classmethod
    def _valid_year_month(cls, value: str) -> str:
        return _real_year_month(value, "start_year_month")


class HerdAssumptions(_Group):
    """Starting stock and replacement/purchase policy."""

    does: int = Field(default=50, ge=0, le=MAX_HEAD)
    bucks: int = Field(default=2, ge=0, le=MAX_HEAD)
    female_growers: int = Field(default=0, ge=0, le=MAX_HEAD)
    male_growers: int = Field(default=0, ge=0, le=MAX_HEAD)
    female_weaners: int = Field(default=0, ge=0, le=MAX_HEAD)
    male_weaners: int = Field(default=0, ge=0, le=MAX_HEAD)
    female_kids: int = Field(default=0, ge=0, le=MAX_HEAD)
    male_kids: int = Field(default=0, ge=0, le=MAX_HEAD)
    # Fraction of female growers reaching first-breeding age that are kept as
    # replacements; the rest are sold as meat. 0.60 (not the textbook 0.50):
    # with a 20% annual cull plus 5% adult mortality a 0.50 retention cannot
    # hold the doe pool flat, and the projected flock silently shrinks ~20%
    # over years 2-5 — exactly the years a lender watches. 0.60 of a ~2.8
    # female-graduates/month pipeline (~17/yr) covers the ~12.5/yr outflow.
    female_retention_fraction: FiniteFloat = Field(default=0.60, ge=0.0, le=1.0)
    # Cap on the breeding-doe pool; 0 = unlimited. Default 50 holds the flock
    # at the NABARD 50+2 unit size (model projects keep the breeding flock
    # constant and sell surplus replacements); set 0 for unconstrained growth.
    max_breeding_does: int = Field(default=50, ge=0, le=MAX_HEAD)
    # ₹. Telangana/Nizamabad 2025-26 rates: quality young Osmanabadi does
    # ₹8,000-15,000 (mandi listings ₹220-350/kg live; 14-month Nashik
    # replacement ~₹11,000); 9,500 is the conservative mid for a young proven
    # doe bought outside festival weeks.
    doe_purchase_price: FiniteFloat = Field(default=9500.0, ge=0.0, le=MAX_MONEY)
    # Pure-line Osmanabadi breeding bucks list ~₹15,000 (Raigad/Maharashtra
    # 2025); a farm-raised young sire is less, a proven one more.
    buck_purchase_price: FiniteFloat = Field(default=15000.0, ge=0.0, le=MAX_MONEY)
    # Buy a buck whenever the buck:doe ratio falls below 1:buck_doe_ratio.
    auto_purchase_bucks: bool = True
    # Age window over which foundation and later purchased adult does are
    # spread. 18-42 months (young proven, mixed ages) rather than the old
    # 24-60: a purchased flock averaging 42 months sends a rolling max-age
    # cull wave through the herd for three years, and no real buyer stocks up
    # on near-spent does. Both ends stay inside the doe-age tracking array.
    foundation_doe_age_min_months: int = Field(default=18, ge=0, le=180)
    foundation_doe_age_max_months: int = Field(default=42, ge=0, le=180)
    # A bought-in adult doe does not settle and cycle the day she lands:
    # transport stress, new ration, pecking order. She spends this many months
    # in a settling pool (maintenance feeding, adult mortality, no service)
    # before joining the ready-open pool. 0 restores same-month breeding.
    purchased_doe_settling_months: int = Field(default=1, ge=0, le=6)

    @model_validator(mode="after")
    def _foundation_age_window_is_valid(self) -> "HerdAssumptions":
        if self.foundation_doe_age_min_months > self.foundation_doe_age_max_months:
            raise ValueError(
                "foundation_doe_age_min_months must be <= foundation_doe_age_max_months"
            )
        return self

    # Foundation flock reproductive state: "mixed" spreads the starting does
    # uniformly across the reproductive cycle (realistic purchased flock —
    # some pregnant, some lactating, some open — so sales begin in year 1);
    # "open" starts every doe open and ready to breed in month 1 (clean
    # projection start, used by the golden unit tests).
    foundation_flock_state: Literal["open", "mixed"] = "mixed"


class ParityMultipliers(_Group):
    """Parity-structured (kidding-number) reproduction adjustments.

    The engine weights these over its doe-age ledger, so they apply as
    expected-value multipliers on the monthly litter size and conception
    rate. Index 0 is the first parity (maiden does), indexes 1-3 the mature
    parity-2-4 peak, and the LAST entry extends to every later parity
    (late-parity decline). Defaults are literature-anchored for Osmanabadi:
    first-parity litters ~1.4 kids vs ~1.65-1.7 mature (AICRP/NARI herd
    records) → 1.4/1.65 ≈ 0.85; pubertal does conceive ~8% below mature does
    per service; parity >= 6 does decline toward ~0.9 of mature performance.
    All-ones tables reproduce the flat (parity-free) model exactly.
    """

    litter_size: list[FiniteFloat] = Field(
        default_factory=lambda: [0.85, 1.0, 1.0, 1.0, 0.97, 0.94, 0.90],
        min_length=1,
        max_length=12,
    )
    conception_rate: list[FiniteFloat] = Field(
        default_factory=lambda: [0.92, 1.0, 1.0, 1.0, 0.98, 0.96, 0.90],
        min_length=1,
        max_length=12,
    )

    @field_validator("litter_size", "conception_rate")
    @classmethod
    def _multipliers_are_positive(cls, value: list[float]) -> list[float]:
        if any(multiplier <= 0.0 or multiplier > 2.0 for multiplier in value):
            raise ValueError("parity multipliers must be > 0 and <= 2.0")
        return value


class ReproductionAssumptions(_Group):
    """Breeding biology (monthly resolution)."""

    conception_rate: FiniteFloat = Field(
        default=0.85, ge=0.0, le=1.0
    )  # per service, ICAR herd models
    gestation_months: int = Field(default=5, ge=1, le=12)  # ~150 days goats
    # Months the doe stays in the lactating pool after kidding before her
    # rebreed wait begins — i.e. the WEANING-PLUS-REBREED interval, not a
    # saleable-milk lactation length. Default 2 aligns the projection with
    # the operational SPEC (GOAT_PROFILE.weaning_days = 60 → 2 months at
    # monthly resolution; daily_ops weans at day 60 with a 14-day VWP). The
    # old 3 modelled a 90-day weaning the farm does not practice and
    # stretched the kidding cycle to ~9-10 months against published
    # Osmanabadi kidding intervals of 232-297 days (7.7-9.8 months;
    # 5 + 2 + 1 = 8 sits inside that band). When ``weaning_days`` is 90 and
    # no explicit lactation length is given, this derives to 3.
    lactation_months: int = Field(default=2, ge=1, le=12)
    # Weaning policy: the operational day-60 wean (GOAT_PROFILE.weaning_days)
    # drives the ~8-month kidding interval above; 90 is the conservative
    # research standard (better kid thrift, longer doe recovery) and stretches
    # the cycle by a month. Setting 90 without an explicit lactation_months
    # moves that pool to 3 months so the projection honours the policy.
    weaning_days: Literal[60, 90] = 60
    # Months a doe waits after lactation before rebreeding (post-partum anoestrus).
    # 1 for Osmanabadi: published kidding intervals run 232-297 days (7.7-9.8
    # months; improved-management herds ~195 d), so a 5-month gestation + 1
    # month open + ~1 month to conceive lands the cycle at ~8-9 months —
    # the old 2-month wait pushed the interval to ~10.2 months, a kidding a
    # year, and understated offtake ~20%.
    months_open_before_breeding: int = Field(default=1, ge=0, le=12)
    litter_size: FiniteFloat = Field(default=1.6, ge=0.5, le=4.0)  # kids born per kidding
    # Fraction of births that are female under natural service (~0.5).
    sex_ratio_female: FiniteFloat = Field(default=0.5, ge=0.0, le=1.0)
    # Single-sourced with the operational breeding floor
    # (GOAT_PROFILE.min_breeding_age_months = 12): field puberty for
    # Osmanabadi is ~11.5 months and age-at-first-kidding norms run 19-20
    # months, so a 12-month first service plus the 22 kg weight gate kids a
    # maiden doe at ~17 months at the earliest.
    age_at_first_breeding_months: int = Field(default=12, ge=6, le=30)
    stillbirth_rate: FiniteFloat = Field(default=0.02, ge=0.0, le=0.5)
    # A doe whose breeding attempt fails this many consecutive services is
    # culled as a repeat breeder (the site plan's "3-service rule"). 0
    # disables — does are re-served indefinitely. Default 2 single-sources
    # the operational flag
    # (models.species.GOAT_PROFILE.failed_services_before_cull = 2: the
    # daily-ops write path flags a doe as a cull candidate after two failed
    # services), so the projection and the farm's own worklist enforce one
    # policy. Kept as a literal, not an import: app.simulation must stay
    # importable without the DB-layer models (mutmut profile); the parity is
    # pinned by tests/test_simulation_engine.py::test_repeat_cull_default_matches_species_profile.
    max_services_before_cull: int = Field(default=2, ge=0, le=12)
    # Parity (kidding-number) structure on litter size and conception rate;
    # default-on with literature-anchored multipliers. See ParityMultipliers.
    parity_multipliers: ParityMultipliers = Field(default_factory=ParityMultipliers)

    @model_validator(mode="before")
    @classmethod
    def _derive_lactation_from_weaning(cls, data: object) -> object:
        # A 90-day weaning with no explicit lactation length moves the
        # lactating pool to 3 months (90 days at monthly resolution); an
        # explicit lactation_months always wins, and a model_dump round trip
        # already carries the derived value, so this fires exactly once.
        if isinstance(data, dict) and data.get("weaning_days") == 90:
            data = {**data}
            data.setdefault("lactation_months", 3)
        return data


class MortalityAssumptions(_Group):
    """Mortality fractions per class.

    ``kid_pre_weaning`` and ``kid_post_weaning`` are WHOLE-PHASE rates: the
    fraction of a crop lost across the entire 3-month kid (0-2 m) / weaner
    (3-5 m) class, which is how the literature quotes them (5-15% pre-weaning
    stall-fed; NABARD bankable models use 15%). The engine spreads each rate
    over exactly its three monthly slots, so a documented 10% removes 10% of
    the crop — not the 2.6% an annual-rate conversion over three months
    realized. ``grower`` and ``adult`` are ANNUAL rates (compounded monthly):
    those classes have breed-dependent, open-ended durations, and survivors
    stay in them indefinitely.
    """

    kid_pre_weaning: FiniteFloat = Field(
        default=0.15, ge=0.0, le=0.9
    )  # per crop: NABARD bankable convention (field 10.9-20.4%)
    kid_post_weaning: FiniteFloat = Field(default=0.05, ge=0.0, le=0.9)  # per phase
    grower: FiniteFloat = Field(default=0.04, ge=0.0, le=0.9)  # annual
    adult: FiniteFloat = Field(default=0.05, ge=0.0, le=0.9)  # annual


class CullingAssumptions(_Group):
    """Disposal and sire-replacement policy."""

    # Annual fraction of breeding does culled; applied from simulation month 13
    # (the foundation stock gets one full year grace), NABARD/TNAU convention.
    doe_cull_rate_annual: FiniteFloat = Field(default=0.20, ge=0.0, le=1.0)
    # Floor 36, not 24: the engine spreads foundation does over ages
    # 24..min(60, max_doe_age - 12), which is an empty range below 36
    # (ZeroDivisionError mid-run). 36 keeps every schema-valid run alive.
    max_doe_age_months: int = Field(default=72, ge=36, le=180)
    buck_rotation_years: int = Field(default=3, ge=1, le=10)  # avoid inbreeding
    # Single-sourced with the operational mating policy (BUCK_DOE_RATIO = 20;
    # the write path refuses a sire's 21st open service). Published range is
    # 1:20-30 — the product states one policy everywhere.
    buck_doe_ratio: int = Field(default=20, ge=1, le=100)


# The two calibrated Osmanabadi live-weight curves (kg at ages 0..12 months).
# STALL_FED: managed stall-fed herds (ICAR-AICRP/NARI records; see
# GrowthAssumptions). SEMI_INTENSIVE: the CIRG field curve for grazing
# Osmanabadi (~6.3 kg at 3 months, ~19.6 kg at 12 months) — field flocks run
# at roughly half the stall-fed gains, so the same sale age sells a much
# lighter animal. Both start at the 2.5 kg Osmanabadi birth weight.
STALL_FED_WEIGHT_CURVE: tuple[float, ...] = (
    2.5,
    6.0,
    9.5,
    12.1,
    14.6,
    16.3,
    17.8,
    19.3,
    20.8,
    22.2,
    23.5,
    24.6,
    25.6,
)
SEMI_INTENSIVE_WEIGHT_CURVE: tuple[float, ...] = (
    2.5,
    3.8,
    5.1,
    6.3,
    8.0,
    9.7,
    11.3,
    12.9,
    14.5,
    16.1,
    17.3,
    18.5,
    19.6,
)


class GrowthAssumptions(_Group):
    """Live-weight curve and sale-age policy.

    ``weight_by_age_months`` gives live weight (kg) at ages 0..12 months; from
    month 13 the curve approaches the adult weight linearly, reaching it at
    ``adult_weight_age_months``. The default table is anchored on recorded
    field weights to 6 months (fast pre-weaning gain on dam's milk, ~3.2 kg/mo
    to ~12 kg at 3 m), then tracks the farm's commercial stall-fed finish so
    males reach the SPEC sale window (8-9 mo / 24-28 kg) on schedule.

    ``growth_regime`` selects which calibrated curve supplies the table when
    no explicit table is given: ``stall_fed`` (the managed-herd AICRP/NARI
    curve, default) or ``semi_intensive`` (the CIRG field curve of grazing
    Osmanabadi, roughly half the stall-fed gains to 3 months). Set the regime
    at construction time (or pass an explicit table); mutating the regime on
    an existing instance does not re-derive an already-materialized table.
    """

    # Which calibrated growth curve ``weight_by_age_months`` defaults to.
    # stall_fed: stall-fed managed herds (ICAR-AICRP/NARI records, 12.1 kg @
    # 3 m, ~20.8 kg @ 9 m) — the curve that finishes males into the SPEC sale
    # window. semi_intensive: CIRG field curve for grazing Osmanabadi
    # (~6.3 kg @ 3 m, ~19.6 kg @ 12 m) — field flocks grow at roughly half
    # the stall-fed rate, and a 9-month field male (~17.7 kg) is far below
    # the 24-28 kg SPEC sale window, so field-system plans should expect
    # later, lighter sales.
    growth_regime: Literal["stall_fed", "semi_intensive"] = "stall_fed"

    birth_weight_kg: WeightKg = Field(default=2.5, gt=0.0)
    # Osmanabadi breed descriptors: doe 27-36 kg (status paper ~33).
    adult_weight_doe_kg: WeightKg = Field(default=33.0, gt=0.0)
    # NBAGR/Osmanabadi descriptors 33.5-36 kg; TNAU 35-40 kg for large males.
    adult_weight_buck_kg: WeightKg = Field(default=35.0, gt=0.0)
    # Stall-fed curve anchored on recorded field weights to 6 months
    # (ICAR-AICRP/NARI: 12.1 kg @ 3 m, ~17 @ 6 m), then the farm's own
    # stall-fed finish target: the operational SPEC sells males at 8-9 months
    # / 24-28 kg, which the field-average yearling (20.5 kg) cannot reach —
    # well-managed stall-fed males are recorded ~30 kg at 12 months, and this
    # table tracks that commercial finishing so the projection prices the
    # same animal the dashboard tells the farmer to sell (male @ 9 mo =
    # 22.2 x 1.10 ≈ 24.4 kg). The semi_intensive regime substitutes the CIRG
    # field curve (SEMI_INTENSIVE_WEIGHT_CURVE) when no table is given.
    weight_by_age_months: list[WeightKg] = Field(
        default_factory=lambda: list(STALL_FED_WEIGHT_CURVE),
        min_length=13,
        # Exactly ages 0..12. Longer tables previously overrode adult weight
        # because weight_at_age consulted list length before its adult branch.
        max_length=13,
    )
    # Age at which the linear approach from the yearling weight reaches the
    # adult weight. 24 months for Osmanabadi goats.
    adult_weight_age_months: int = Field(default=24, ge=13, le=120)
    # Young males run heavier than female contemporaries (~10-20% in goats —
    # ICAR growth studies). Applied to male weights up to 12 months; from
    # there a male grows in a straight line from that heavier yearling weight
    # (male_yearling_weight_kg, capped like every live weight at
    # MAX_WEIGHT_KG) to the adult buck weight, which is set explicitly and may
    # not be lighter than the male yearling
    # (SimulationAssumptions._adult_weight_above_yearling).
    young_male_weight_premium: FiniteFloat = Field(default=0.10, ge=0.0, le=0.5)
    # Age at which surplus males are sold for meat. Must be >= 6 so males pass
    # through the grower chain (weaning at 3, grower from 6). Single-sourced
    # with the operational SPEC window (MEAT_SALE_AGE_MONTHS = 8-9 months at
    # 24-28 kg): 9 months is the stall-fed finish whose male weight (~24.4 kg
    # on the default curve) sits inside that window. The old 10 sold a month
    # past the SPEC window at a weight below its floor.
    sale_age_months: int = Field(default=9, ge=6, le=24)

    @model_validator(mode="before")
    @classmethod
    def _apply_growth_regime_curve(cls, data: object) -> object:
        # The regime selects the curve only when the caller did not pass an
        # explicit table; a model_dump round trip carries the materialized
        # table, so the derivation fires exactly once.
        if isinstance(data, dict) and data.get("growth_regime") == "semi_intensive":
            data = {**data}
            data.setdefault("weight_by_age_months", list(SEMI_INTENSIVE_WEIGHT_CURVE))
        return data

    @field_validator("weight_by_age_months")
    @classmethod
    def _weight_curve_is_nondecreasing(cls, value: list[float]) -> list[float]:
        if any(later < earlier for earlier, later in pairwise(value)):
            raise ValueError("weight_by_age_months must be nondecreasing from birth to month 12")
        return value

    @model_validator(mode="after")
    def _birth_weight_matches_curve(self) -> "GrowthAssumptions":
        if self.weight_by_age_months[0] != self.birth_weight_kg:
            raise ValueError(
                "birth_weight_kg must equal weight_by_age_months[0] "
                "(both describe age-zero live weight)"
            )
        return self


# Float slack on the adult-buck floor below. The male yearling weight is a
# product, and 25.6 x 1.1 is 28.160000000000004 in binary floating point: an
# owner who types the 28.16 kg the editor names must not be refused over the
# last digit. A milligram is far below anything a scale reads. The Simulation
# editor's own check (simulation/page.tsx) uses the same slack.
MALE_YEARLING_FLOOR_SLACK_KG = 1e-6


def male_yearling_weight_kg(growth: GrowthAssumptions) -> float:
    """A male's live weight at 12 months: the yearling weight (the heaviest
    point of the 0-12 month curve) times (1 + young_male_weight_premium),
    and, like every live weight, at most MAX_WEIGHT_KG.

    This is also the adult buck's floor. The male curve runs from here to the
    adult buck weight (engine.male_weight_at_age), so the adult buck may not
    weigh less (SimulationAssumptions._adult_weight_above_yearling), and the
    farm calibration lifts its buck to this weight when the farm's own young
    stock outgrows it (planning-17).

    The cap keeps the floor inside the buck's own WeightKg range. Every curve
    point is at most MAX_WEIGHT_KG, but the product is not (950 kg x 1.1 =
    1045 kg), and a floor above the buck's ceiling could never be met: the
    farm calibration, which lifts the buck to it, answered 500 for a single
    mis-keyed record (the weight_records CHECK admits up to 1000 kg). The cap
    binds only above MAX_WEIGHT_KG / (1 + premium), a 909.09 kg yearling at
    10% or 666.67 kg at 50%, never for a breed preset or a plausible farm.
    Where it binds, engine.male_weight_at_age holds every male at the buck.
    A caller that needs the raw product must compute it itself.
    """
    return min(
        max(growth.weight_by_age_months) * (1.0 + growth.young_male_weight_premium),
        # float(): min() with the int ceiling would hand back an int.
        float(MAX_WEIGHT_KG),
    )


def male_yearling_floor_figure_kg(floor_kg: float) -> float:
    """The adult buck's floor as a figure to type: ``floor_kg`` rounded UP to
    the hundredth, after the float slack, so a figure a refusal names is
    always accepted when typed (a figure rounded down, 28.1234 for a 28.12344
    kg floor, was then refused). The Simulation editor names the same figure
    (simulation/page.tsx)."""
    return math.ceil(floor_kg * 100 - MALE_YEARLING_FLOOR_SLACK_KG) / 100


class SalesAssumptions(_Group):
    """Market prices, seasonality and selling costs (₹).

    The twelve monthly multipliers are indexed by calendar month (January at
    index 0). ``festival_sale_months`` is indexed by simulation month instead,
    because Eid al-Adha moves through the Gregorian calendar. The legacy
    ``eid_month`` input remains supported for existing saved scenarios.
    """

    # ₹/kg live weight. Telangana 2025-26: Osmanabadi trades ₹350-550/kg in
    # Hyderabad mandis (Jiyaguda/Bowenpally trackers ₹420-490; Bakrid-season
    # ₹570-610) but the Nizamabad/Navipet rural shandy pays ₹250-350/kg for
    # 20-30 kg "cutting goats", and quality-young-male listings average
    # ≈₹386/kg (AnimStok/TradeIndia 2025-26). 370 is the farm-gate annual
    # mean for a stall-fed unit selling quality young males outside festival
    # weeks; the seasonal curve and the Bakrid uplift below carry the spikes.
    meat_price_per_kg: FiniteFloat = Field(default=370.0, ge=0.0, le=MAX_MONEY)
    # Premium-breed market toggle (e.g. Osmanabadi ₹50-100/kg premium over
    # local desi in Hyderabad mandis): fraction added to the meat price only.
    # Folded multiplicatively into meat_price_per_kg at validation time and
    # then reset to 0 — every downstream consumer (seasonality, escalation,
    # Eid uplift, Monte Carlo spread, break-even search) multiplies off the
    # base price, and resetting the toggle keeps a round-tripped saved
    # scenario from compounding the premium a second time. Cull prices are
    # deliberately excluded: they are calibrated separately from spent-animal
    # exits, not the young-male mandi tier this premium prices. 0 (default)
    # leaves every deterministic result bit-identical.
    breed_price_premium_pct: FiniteFloat = Field(default=0.0, ge=0.0, le=0.5)
    # Cull (spent) does and bucks: lower yield, older carcass. Female mandi
    # listings run ₹220-350/kg live; spent animals price near the floor.
    cull_doe_price_per_kg: FiniteFloat = Field(default=220.0, ge=0.0, le=MAX_MONEY)
    cull_buck_price_per_kg: FiniteFloat = Field(default=240.0, ge=0.0, le=MAX_MONEY)
    # January-indexed. Indian goat-market seasonality: monsoon (Jun-Sep) is
    # the demand trough (disease caution, supply glut); the Nov-Feb wedding
    # and festival window sustains the year's best non-Bakrid prices; Mar-May
    # sits at trend because the Bakrid spike is modelled separately (via
    # festival months) and must not be double-counted. Normalised so the
    # twelve multipliers average exactly 1.0 — the base price stays the
    # annual mean, not an accidental 2% under it.
    monthly_meat_price_multipliers: list[FiniteFloat] = Field(
        default_factory=lambda: _normalized_seasonality(
            [1.05, 1.00, 1.00, 1.00, 1.00, 0.93, 0.91, 0.91, 0.94, 0.99, 1.06, 1.09]
        ),
        min_length=12,
        max_length=12,
    )

    @field_validator("monthly_meat_price_multipliers")
    @classmethod
    def _user_seasonality_normalizes_to_mean_one(cls, value: list[float]) -> list[float]:
        # The default factory normalizes, but a user-supplied curve did not: a hand-written list
        # averaging 1.1 silently redefined the base price 10% above the documented annual mean. Skip
        # lists already at mean 1.0 (within float noise) so round trips stay bit-identical instead
        # of oscillating in the last ULP.
        mean = sum(value) / len(value)
        if abs(mean - 1.0) > 1e-12:
            return _normalized_seasonality(value)
        return value

    # Nominal escalation. Indian mutton/meat CPI has trended near general food
    # inflation (~5-6%/yr recent years); 4% is a conservative long-run plan
    # figure for a 10-year appraisal, paired with the same rate on feed.
    annual_livestock_price_growth_rate: FiniteFloat = Field(default=0.04, gt=-1.0, le=1.0)
    # Calendar month (1-12) in which the Bakrid price uplift applies; 0 disables it.
    eid_month: int = Field(default=0, ge=0, le=12)
    # Bakrid (Eid al-Adha) sacrificial demand: documented 30-60% live-price
    # premium in the weeks before the festival (Deonar/Jiyaguda mandi reports;
    # up to 75-100% on premium animals in some years). 0.35 is the
    # conservative mid for ordinary commercial males. It is paid for animals
    # a Qurbani buyer accepts (planning-02): an animal sold in a festival month
    # takes it only when it is at least festival_min_age_months old and within
    # festival_uplift_scope, so younger stock sells at the month's base price.
    # A cull buck sold in a festival month takes it on the cull price (he is
    # an adult male); a cull doe only under the 'all' scope.
    eid_price_uplift: FiniteFloat = Field(default=0.35, ge=0.0, le=2.0)
    # The youngest animal the Bakrid premium is paid for (planning-02). Under
    # the Hanafi rule most Telangana buyers follow, a goat must have completed
    # one year to be valid for Qurbani, and buyers check for two permanent
    # incisors (a Darul Uloom Deoband fatwa: a younger goat is not lawful even
    # if it looks healthy). Teeth are not recorded, so age stands in for them.
    # 0 pays the premium at every age (the pre-planning-02 young-stock prices
    # under the 'all' scope); a farm whose non-Qurbani buyers really pay a
    # festival premium for 10-11-month males can lower it.
    festival_min_age_months: int = Field(default=QURBANI_MIN_AGE_MONTHS, ge=0, le=24)
    # Who the premium is paid for (planning-02): 'males' (the default) is young
    # males at or above festival_min_age_months plus cull bucks, the Qurbani
    # trade; 'all' adds surplus females and cull does of that age.
    festival_uplift_scope: Literal["males", "all"] = "males"
    # Explicit 1-based simulation months are the accurate way to model a lunar
    # festival over a multi-year Gregorian forecast. ``None`` (the default) is
    # auto-filled from the embedded Bakrid calendar for meat scenarios —
    # Bakrid is the single largest price event of the year and a bare
    # default used to price the whole decade without it. An explicit empty
    # list disables the uplift; the same uplift is never applied twice in one
    # month.
    festival_sale_months: list[int] | None = Field(default=None, max_length=40)
    # Where festival_sale_months came from (planning-01). The list counts
    # months from meta.start_year_month, so a list worked out for one start
    # month names the wrong calendar months under another: the preset's
    # 2026-08 list [10, 22, ...] is May 2027, May 2028, ... but Aug 2027, Aug
    # 2028, ... (the monsoon trough) once the Planner moves the start to
    # 2026-11. A "YYYY-MM" here is the start month the embedded Bakrid
    # calendar was derived for, and the validator derives the list again
    # whenever the start month or the horizon has moved since. None means the
    # list is the user's own (kept as written), or is empty, absent or worked
    # out from festival_date_overrides. Callers never maintain it by hand: the
    # validator sets it on every validation.
    festival_months_anchor: str | None = Field(default=None, max_length=7)
    # Exact local dates override the embedded projections and legacy month
    # list. Retain supplied provenance; these dates are not independently
    # certified by the application. [] explicitly disables festival sales.
    festival_date_overrides: list[str] | None = Field(default=None, max_length=40)
    festival_date_source: str | None = Field(default=None, max_length=500)

    @field_validator("festival_months_anchor")
    @classmethod
    def _valid_festival_anchor(cls, value: str | None) -> str | None:
        return None if value is None else _real_year_month(value, "festival_months_anchor")

    @field_validator("festival_date_overrides")
    @classmethod
    def _valid_festival_dates(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(set(value)) != len(value):
            raise ValueError("festival_date_overrides must not contain duplicate dates")
        for raw in value:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                raise ValueError("festival_date_overrides must use YYYY-MM-DD")
            date.fromisoformat(raw)
        return sorted(value)

    # Males whose sale age falls up to this many months BEFORE a festival month
    # are held and sold in the festival month (Telangana practice: the herd is
    # managed so bucks finish into Bakrid), but only those who will be at least
    # festival_min_age_months old in the festival month (sale age + months to
    # the festival >= that age, planning-02): a male too young for Qurbani
    # sells the month he finishes instead of eating 1-2 extra months of feed
    # for no premium. 0 sells every male the month he finishes. Fires in
    # every festival month the list or eid_month names, even at a zero
    # eid_price_uplift (the hold does not read the uplift); held males keep
    # growing, eating the grower ration and facing grower mortality. 5
    # (planning-02; it was 2, which can no longer carry a 9-month finisher to
    # 12): a 9-month finisher is then held 3-5 months and sold at 12-14
    # months, the researched 12-15-month Qurbani group (see the decision
    # record above). Its default (DEFAULT_FESTIVAL_HOLD_MONTHS) is also how far
    # ahead of Bakrid the dashboard's Bakrid advice opens.
    festival_hold_months: int = Field(default=DEFAULT_FESTIVAL_HOLD_MONTHS, ge=0, le=12)
    # Direct selling/mandi commission on livestock revenue and per-head
    # transport/handling. Both are reported as selling cost, not netted out of
    # the observed market price, so the revenue bridge remains auditable.
    # Telangana 2025-26 defaults: shandy/mandi commission runs 2-4% of sale
    # value (0.03 mid), and hauling a batch to the Navipet Saturday market
    # (shared truck, ~5 AM loading) costs on the order of ₹100/head.
    selling_cost_fraction: FiniteFloat = Field(default=0.03, ge=0.0, le=0.5)
    transport_cost_per_head: FiniteFloat = Field(default=100.0, ge=0.0, le=MAX_MONEY)
    # Optional surplus-milk sale (meat mode). Osmanabadi is a meat breed, but
    # does genuinely yield 0.5-1.5 kg/day over their ~60-90 day lactation, so
    # a farm CAN sell the surplus above the kids' needs. This is the saleable
    # litres per lactating doe per day (0 = nothing sold, the default); the
    # engine multiplies it by the lactating-doe pool, the days in the month
    # and milk_price_per_litre. There is deliberately no lactation curve,
    # fat pricing or calf-milk accounting — this is a meat projection with a
    # small milk side-line, not a dairy model.
    milk_sale_litres_per_doe_day: FiniteFloat = Field(default=0.0, ge=0.0, le=10.0)
    # ₹/litre for the surplus-milk line (~₹30 farm-gate for goat milk sold
    # locally in Telangana).
    milk_price_per_litre: FiniteFloat = Field(default=30.0, ge=0.0, le=MAX_MONEY)
    # ₹, TNAU budgets.
    manure_income_per_adult_per_year: FiniteFloat = Field(default=900.0, ge=0.0, le=MAX_MONEY)

    @field_validator("monthly_meat_price_multipliers")
    @classmethod
    def _bounded_meat_multipliers(cls, value: list[float]) -> list[float]:
        if any(item <= 0.0 or item > MAX_SEASONAL_MULTIPLIER for item in value):
            raise ValueError(f"monthly multipliers must be > 0 and <= {MAX_SEASONAL_MULTIPLIER:g}")
        return value

    @model_validator(mode="after")
    def _fold_breed_price_premium(self) -> "SalesAssumptions":
        # Absorb the premium-breed toggle into the base meat price exactly
        # once. meat_price_per_kg is the single anchor every pricing path
        # multiplies off, so folding keeps the premium compounding coherently
        # with seasonality/escalation/Eid without touching the engine; the
        # min() clamp mirrors the Monte Carlo convention so a near-ceiling
        # price cannot cross MAX_MONEY. Resetting the toggle afterwards makes
        # re-validation of a dumped scenario a no-op (the premium is never
        # applied twice). Cull prices stay separate: they carry their own
        # spent-animal calibration and are not part of the mandi tier the
        # premium prices.
        if self.breed_price_premium_pct != 0.0:
            self.meat_price_per_kg = min(
                float(MAX_MONEY), self.meat_price_per_kg * (1.0 + self.breed_price_premium_pct)
            )
            self.breed_price_premium_pct = 0.0
        return self


_GREEN_DM_DEFAULT = float(INGREDIENT_CATEGORY_DM_FRACTION[IngredientCategory.ROUGHAGE_WET.value])
_DRY_DM_DEFAULT = float(INGREDIENT_CATEGORY_DM_FRACTION[IngredientCategory.ROUGHAGE_DRY.value])
_CONCENTRATE_DM_DEFAULT = float(
    INGREDIENT_CATEGORY_DM_FRACTION[IngredientCategory.CONCENTRATE.value]
)


class FeedAssumptions(_Group):
    """Dry-matter intake, ration split, feed prices and fodder production."""

    # DMI as a fraction of body weight, per physiological state (ICAR feeding standards).
    dmi_kid_creep: FiniteFloat = Field(default=0.015, gt=0.0, le=0.10)
    dmi_weaner: FiniteFloat = Field(default=0.03, gt=0.0, le=0.10)
    dmi_grower: FiniteFloat = Field(default=0.035, gt=0.0, le=0.10)
    dmi_doe_maintenance: FiniteFloat = Field(default=0.03, gt=0.0, le=0.10)
    dmi_doe_pregnant: FiniteFloat = Field(default=0.035, gt=0.0, le=0.10)
    # Lactating-doe DMI, dry-matter basis (ICAR/TNAU zone 3.5-4.5% BW). The
    # operational feeding plan sizes the RECOVERY ration on 4.0% BW of dry
    # matter (models.feed_rules.BUCKET_DMI_PCT_BW), converted to kg as fed of
    # the 60:40 mix through its ~66% DM; 3.8% is this herd-average model's
    # whole-lactation mean.
    dmi_doe_lactating: FiniteFloat = Field(default=0.038, gt=0.0, le=0.10)
    dmi_buck: FiniteFloat = Field(default=0.035, gt=0.0, le=0.10)
    # Per-class concentrate share of DM (ICAR feeding standards / TNAU rations);
    # the remainder is green:dry fodder in a fixed 2:1 DM ratio, so each class's
    # shares sum to 1. Creep feed is mostly concentrate; dry/maintenance does
    # get almost none.
    concentrate_share_kid_creep: FiniteFloat = Field(default=0.60, ge=0.0, le=1.0)
    concentrate_share_weaner: FiniteFloat = Field(default=0.20, ge=0.0, le=1.0)
    concentrate_share_grower: FiniteFloat = Field(default=0.20, ge=0.0, le=1.0)
    concentrate_share_doe_maintenance: FiniteFloat = Field(default=0.05, ge=0.0, le=1.0)
    concentrate_share_doe_pregnant: FiniteFloat = Field(default=0.15, ge=0.0, le=1.0)
    concentrate_share_doe_lactating: FiniteFloat = Field(default=0.20, ge=0.0, le=1.0)
    concentrate_share_buck: FiniteFloat = Field(default=0.15, ge=0.0, le=1.0)
    # DM content of each feed, as-fed basis. The defaults are the operational
    # feeding plan's own per-category DM constants (one source).
    green_dm_pct: FiniteFloat = Field(default=_GREEN_DM_DEFAULT, gt=0.0, le=1.0)
    dry_dm_pct: FiniteFloat = Field(default=_DRY_DM_DEFAULT, gt=0.0, le=1.0)
    concentrate_dm_pct: FiniteFloat = Field(default=_CONCENTRATE_DM_DEFAULT, gt=0.0, le=1.0)
    # Prices per kg as-fed (₹). ``green_price_per_kg`` is the home-grown
    # production cost; a physical shortfall is purchased at the separate market
    # price. Keeping them separate fixes the old model's economically impossible
    # result where zero acres and ample fodder land had exactly the same cost.
    green_price_per_kg: FiniteFloat = Field(default=1.0, ge=0.0, le=MAX_MONEY)
    purchased_green_price_per_kg: FiniteFloat = Field(default=2.5, ge=0.0, le=MAX_MONEY)
    dry_price_per_kg: FiniteFloat = Field(default=5.0, ge=0.0, le=MAX_MONEY)  # paddy straw ₹4-6/kg
    concentrate_price_per_kg: FiniteFloat = Field(
        default=25.0, ge=0.0, le=MAX_MONEY
    )  # commercial goat feed ₹22-28
    annual_feed_price_growth_rate: FiniteFloat = Field(default=0.04, gt=-1.0, le=1.0)
    monthly_green_price_multipliers: list[FiniteFloat] = Field(
        default_factory=lambda: [1.0] * 12,
        min_length=12,
        max_length=12,
    )
    monthly_dry_price_multipliers: list[FiniteFloat] = Field(
        default_factory=lambda: [1.0] * 12,
        min_length=12,
        max_length=12,
    )
    monthly_concentrate_price_multipliers: list[FiniteFloat] = Field(
        default_factory=lambda: [1.0] * 12,
        min_length=12,
        max_length=12,
    )
    # Fraction of total DM obtained free from grazing (0 = stall-fed, ~0.3 semi-intensive).
    grazing_dm_fraction: FiniteFloat = Field(default=0.0, ge=0.0, le=1.0)
    # Cultivated fodder: area and DM yield (6 t DM/acre/yr ≈ hybrid napier/lucerne, TNAU).
    # 3 acres covers ~two-thirds of a 50+2 doe unit's green-DM need at home
    # cost (₹1/kg vs ₹2.5/kg purchased) — the Navipet site plan grows fodder
    # and tops up; the old 0-acre default priced every green kilogram at the
    # purchased rate for a decade, which no stall-fed unit with land does.
    cultivated_fodder_acres: FiniteFloat = Field(default=3.0, ge=0.0, le=MAX_FODDER_ACRES)
    # Floor via MIN_FODDER_YIELD_T (RT-L8-4): engine division cannot tell a
    # rounding artifact from an agronomic claim, so the bound must.
    fodder_yield_t_dm_per_acre_year: FiniteFloat = Field(
        default=6.0, ge=MIN_FODDER_YIELD_T, le=MAX_FODDER_YIELD_T
    )
    # Monthly production factors (average 1.0 is a full stated annual yield).
    # They need not sum to 12: the engine normalizes them, so the annual yield
    # remains exactly the user's stated agronomic assumption.
    monthly_fodder_yield_multipliers: list[FiniteFloat] = Field(
        default_factory=lambda: [1.0] * 12,
        min_length=12,
        max_length=12,
    )
    initial_fodder_stock_kg_dm: FiniteFloat = Field(default=0.0, ge=0.0, le=MAX_MONEY)
    fodder_storage_capacity_kg_dm: FiniteFloat = Field(default=0.0, ge=0.0, le=MAX_MONEY)
    fodder_storage_loss_fraction_monthly: FiniteFloat = Field(default=0.02, ge=0.0, le=1.0)
    # Water demand (litres/head/day) by class, so the resource plan prices
    # water alongside fodder. ICAR/National Farm Innovations guidance for
    # Deccan conditions: adults 5-10 L/day, but a LACTATING doe in the
    # Telangana summer genuinely drinks 10-15 L/day — the old plans that
    # carried only fodder acreage hid the single hardest summer constraint.
    # These are planning means; the engine reports monthly litres and the
    # peak daily demand by class.
    water_litres_kid_per_day: FiniteFloat = Field(default=2.0, ge=0.0, le=50.0)
    water_litres_weaner_per_day: FiniteFloat = Field(default=4.0, ge=0.0, le=50.0)
    water_litres_grower_per_day: FiniteFloat = Field(default=6.0, ge=0.0, le=50.0)
    water_litres_doe_per_day: FiniteFloat = Field(default=8.0, ge=0.0, le=50.0)
    water_litres_lactating_doe_per_day: FiniteFloat = Field(default=12.0, ge=0.0, le=50.0)
    water_litres_buck_per_day: FiniteFloat = Field(default=9.0, ge=0.0, le=50.0)

    @field_validator(
        "monthly_green_price_multipliers",
        "monthly_dry_price_multipliers",
        "monthly_concentrate_price_multipliers",
        "monthly_fodder_yield_multipliers",
    )
    @classmethod
    def _bounded_monthly_multipliers(cls, value: list[float]) -> list[float]:
        if any(item <= 0.0 or item > MAX_SEASONAL_MULTIPLIER for item in value):
            raise ValueError(f"monthly multipliers must be > 0 and <= {MAX_SEASONAL_MULTIPLIER:g}")
        return value

    @model_validator(mode="after")
    def _initial_fodder_fits_storage(self) -> "FeedAssumptions":
        if self.initial_fodder_stock_kg_dm > self.fodder_storage_capacity_kg_dm:
            raise ValueError("initial_fodder_stock_kg_dm must be <= fodder_storage_capacity_kg_dm")
        return self


class CostsAssumptions(_Group):
    """Recurring and capital costs (₹)."""

    # Private-practice retainer + vaccines + dewormers, 2025-26 Telangana
    # rates (₹400-600/head/yr; the old ₹250 was a pre-2020 NABARD table).
    vet_per_animal_per_year: FiniteFloat = Field(default=450.0, ge=0.0, le=MAX_MONEY)
    # Telangana 2025-26 statutory floor: unskilled monthly minimum ₹14,000
    # (Zone III) to ₹16,000 (Zone I) under the state's comprehensive minimum
    # wage fixation; a full-time livestock attendant earns the floor to
    # floor+skill. The old ₹10,000 was a pre-revision NABARD table figure.
    labour_per_month: FiniteFloat = Field(default=14000.0, ge=0.0, le=MAX_MONEY)
    # One labourer per this many head; labour count scales up with herd size.
    # TNAU/NABARD stall-fed budgets staff roughly one worker per 50 goats;
    # semi-intensive herds handle more. 60 splits the difference for a
    # Navipet-style semi-intensive unit (the old 75 assumed grazing herds).
    # The bound exists only so an arbitrary-size JSON integer cannot raise
    # OverflowError in the engine's float division — this is a divisor, not a
    # herd size: values far above MAX_HEAD are meaningful ("never scale
    # labour with head count") and were accepted before any bound existed, so
    # persisted scenarios carry them. 10**15 stays float-exact (< 2**53) and
    # grandfathers every previously-runnable stored value.
    labour_per_head_threshold: int = Field(default=60, ge=1, le=MAX_LABOUR_PER_HEAD_THRESHOLD)
    # Smallholder/hobby flocks are family-run: no hired attendant is paid.
    # True zeroes the CASH labour line (IRR-style metrics keep working off
    # the actual cash flows) while the narrative report discloses the market
    # wage the family's own labour forgoes. Labour units also scale in
    # half-attendant steps (ceil(2 x does / threshold) / 2, floored at 0.5
    # for any non-empty flock): a 3-doe hobby flock books a half-time
    # attendant, not a full ₹14,000/month hire.
    family_labour: bool = False
    # Breeding does/bucks bought during the projection are capitalized and
    # depreciated straight-line over this horizon (5 years: a young proven
    # doe bought at ~18 months is culled near the 72-month max age, so her
    # breeding life is ~5 asset years — NABARD goat-unit costing treats the
    # breeding herd as a 5-year productive asset). The cash outlay still hits
    # the purchase month; only the P&L (EBITDA/tax/DSCR) spreads the cost.
    breeding_stock_useful_life_months: int = Field(default=60, ge=1, le=240)
    insurance_pct_stock_value_annual: FiniteFloat = Field(default=0.04, ge=0.0, le=0.25)
    misc_overhead_per_month: FiniteFloat = Field(default=2000.0, ge=0.0, le=MAX_MONEY)
    # Labour, vet and misc overheads escalate with general inflation. The
    # meat/milk/feed price series all grow 4-6%/yr, so a 0% default let every
    # cost line sit still for a decade while revenue compounded. 5%
    # matches the recent Indian CPI trend these lines actually track.
    operating_cost_growth_rate_annual: FiniteFloat = Field(default=0.05, gt=-1.0, le=1.0)
    # 2025-26 construction rates for a raised-floor stall-fed goat shed
    # (₹5,500-7,000/place; the old ₹4,500 was a pre-2020 NABARD unit cost).
    shed_cost_per_animal_place: FiniteFloat = Field(default=6000.0, ge=0.0, le=MAX_MONEY)
    equipment_cost_per_animal: FiniteFloat = Field(default=500.0, ge=0.0, le=MAX_MONEY)
    # Capacity can be driven by the projected physical peak (recommended), a
    # user-approved plan, or the opening herd for legacy comparisons.
    capacity_basis: Literal["projected_peak", "planned", "opening_herd"] = "projected_peak"
    planned_capacity_head: int = Field(default=0, ge=0, le=MAX_HEAD)
    capacity_buffer_fraction: FiniteFloat = Field(default=0.10, ge=0.0, le=1.0)
    shed_useful_life_years: int = Field(default=20, ge=1, le=100)
    equipment_useful_life_years: int = Field(default=7, ge=1, le=50)
    shed_residual_fraction: FiniteFloat = Field(default=0.10, ge=0.0, le=1.0)
    equipment_residual_fraction: FiniteFloat = Field(default=0.05, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _planned_capacity_is_present(self) -> "CostsAssumptions":
        if self.capacity_basis == "planned" and self.planned_capacity_head <= 0:
            raise ValueError("planned_capacity_head must be > 0 when capacity_basis is 'planned'")
        return self


class SubsidyReceipt(_Group):
    """An explicitly supplied approved installment's expected receipt date.

    Month zero is intentionally unavailable: prior financing/expenditure and
    verification milestones must be met. Timing is supplied, never guessed.
    """

    month: int = Field(ge=1, le=240)
    amount: FiniteFloat = Field(gt=0.0, le=MAX_MONEY)


class FinanceAssumptions(_Group):
    """Project financing (NABARD refinance structure)."""

    # Explicit stock cost (₹); 0 = auto-computed from starting herd counts × prices.
    initial_stock_cost: FiniteFloat = Field(default=0.0, ge=0.0, le=MAX_MONEY)
    loan_fraction_of_project_cost: FiniteFloat = Field(default=0.85, ge=0.0, le=1.0)
    interest_rate_annual: FiniteFloat = Field(default=0.11, ge=0.0, le=0.5)
    loan_term_months: int = Field(default=72, ge=1, le=180)
    # Interest-only period at the start of the loan (NABARD goat schemes: ~12 months).
    moratorium_months: int = Field(default=12, ge=0, le=60)
    # Capital subsidy as a fraction of project cost; reduces the promoter's equity.
    subsidy_fraction: FiniteFloat = Field(default=0.0, ge=0.0, le=0.9)
    # Request a versioned policy estimate. A toggle is not an approval or a
    # cash receipt: old saved scenarios remain valid but book no NLM funding.
    nlm_subsidy: bool = False
    nlm_unit_females: int | None = Field(default=None, ge=0, le=MAX_HEAD)
    nlm_unit_males: int | None = Field(default=None, ge=0, le=MAX_HEAD)
    # Explicit total of eligible capital items represented in this project.
    # Excludes working capital, land purchase/rent/lease and personal vehicles.
    # None means unknown; the model must not invent an eligible budget.
    nlm_eligible_capital_cost: FiniteFloat | None = Field(default=None, ge=0.0, le=MAX_MONEY)
    nlm_approved_subsidy_amount: FiniteFloat | None = Field(default=None, ge=0.0, le=MAX_MONEY)
    nlm_subsidy_receipts: list["SubsidyReceipt"] = Field(default_factory=list, max_length=2)
    discount_rate_annual: FiniteFloat = Field(default=0.12, ge=0.0, le=0.5)
    # Months of operating cost held as working capital inside the project
    # cost. A breeding-start unit sells its first animal around month 11-12
    # (settle, breed, 5-month gestation, 10-month growth), so the NABARD
    # convention of a full carryover year — the same 12 months as the loan
    # moratorium — is the honest default. The old 3 left a ~₹5.5 lakh Y1 cash
    # hole that only surfaced in minimum_cash_balance.
    working_capital_months: int = Field(default=12, ge=0, le=24)
    # Tax is configurable rather than hard-coded: farm/entity tax treatment is
    # jurisdiction- and structure-specific. Straight-line depreciation is used
    # for the model accounts and tax shield.
    income_tax_rate: FiniteFloat = Field(default=0.0, ge=0.0, le=0.6)
    tax_loss_carryforward: bool = True
    # A continuing-business forecast still owns livestock, facilities and the
    # working-capital reserve at its horizon. Their recoverable value prevents
    # a short forecast from pretending every closing asset disappears.
    include_terminal_value: bool = True
    terminal_livestock_realization_fraction: FiniteFloat = Field(default=0.90, ge=0.0, le=1.0)
    terminal_asset_realization_fraction: FiniteFloat = Field(default=1.0, ge=0.0, le=1.0)
    terminal_working_capital_recovery_fraction: FiniteFloat = Field(default=1.0, ge=0.0, le=1.0)
    # Used by modified IRR, which remains meaningful for cash-flow patterns
    # where ordinary IRR is ambiguous or has multiple roots.
    reinvestment_rate_annual: FiniteFloat = Field(default=0.08, ge=0.0, le=0.5)

    @model_validator(mode="after")
    def _financing_is_coherent(self) -> "FinanceAssumptions":
        # Loan + subsidy above 100% of the project cost makes the equity
        # negative — the promoter is paid to take the project, which inverts
        # every return metric (month-0 inflow, garbage IRR, instant payback).
        if self.loan_fraction_of_project_cost + self.subsidy_fraction > 1.0:
            raise ValueError(
                "loan_fraction_of_project_cost + subsidy_fraction must be <= 1.0 "
                "(equity cannot be negative)"
            )
        # A moratorium covering the whole term leaves zero EMI months: the
        # schedule pays interest only and the principal silently vanishes from
        # every cash flow.
        if self.moratorium_months >= self.loan_term_months:
            raise ValueError(
                "moratorium_months must be shorter than loan_term_months "
                "(otherwise the principal is never repaid)"
            )
        if (self.nlm_unit_females is None) != (self.nlm_unit_males is None):
            raise ValueError("Provide both NLM breeding-unit female and male counts")
        if self.nlm_approved_subsidy_amount is not None:
            if not self.nlm_subsidy or self.nlm_eligible_capital_cost is None:
                raise ValueError(
                    "An NLM approval requires the scheme and an explicit eligible budget"
                )
            if self.nlm_approved_subsidy_amount > 0.5 * self.nlm_eligible_capital_cost:
                raise ValueError("Approved NLM subsidy cannot exceed 50% of eligible capital cost")
        if self.nlm_subsidy_receipts:
            approved = self.nlm_approved_subsidy_amount
            if approved is None or approved <= 0.0:
                raise ValueError("NLM receipts require a positive approved subsidy amount")
            if sum(row.amount for row in self.nlm_subsidy_receipts) > approved + 0.005:
                raise ValueError("Scheduled NLM receipts cannot exceed the approved award")
            if any(abs(row.amount - approved / 2.0) > 0.005 for row in self.nlm_subsidy_receipts):
                raise ValueError("NLM subsidy is paid in two equal installments")
            months = [row.month for row in self.nlm_subsidy_receipts]
            if months != sorted(months):
                raise ValueError("NLM installments must be scheduled in chronological order")
        return self


class RiskVariable(_Group):
    """Triangular spread (multiplier on the base value) for one Monte Carlo variable."""

    enabled: bool = True
    low: FiniteFloat = Field(default=0.8, gt=0.0, le=MAX_RISK_MULTIPLIER)
    high: FiniteFloat = Field(default=1.2, gt=0.0, le=MAX_RISK_MULTIPLIER)

    @model_validator(mode="after")
    def _brackets_mode(self) -> "RiskVariable":
        # The Monte Carlo draws rng.triangular(low, high, 1.0) — the mode is
        # fixed at the base value, so a spread that doesn't bracket 1.0 would
        # silently draw garbage.
        if not self.low <= 1.0 <= self.high:
            raise ValueError("low and high must bracket the base multiplier 1.0")
        return self


class RiskAssumptions(_Group):
    """Monte Carlo controls and per-variable triangular spreads."""

    monte_carlo_runs: int = Field(default=500, ge=1, le=2000)
    # Bounded so the value survives a browser round-trip: OpenAPI "integer"
    # becomes a TypeScript number, and anything past 2**53 silently changes
    # when the page loads a scenario and saves it back, quietly reseeding the
    # run. 2**31-1 is well inside the exactly-representable range.
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    meat_price: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.80, high=1.20))
    # Realized price of the optional surplus-milk side-line (local goat-milk
    # sales are thin, negotiated sales, so the spread stays tight).
    milk_price: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.85, high=1.15))
    feed_price: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.90, high=1.25))
    adult_mortality: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.60, high=1.80))
    kid_mortality: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.60, high=1.60))
    litter_size: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.85, high=1.10))
    conception_rate: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.80, high=1.05))
    fodder_yield: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.65, high=1.10))
    operating_cost: RiskVariable = Field(default_factory=lambda: RiskVariable(low=0.90, high=1.20))
    # Strength of the model's documented market, climate and disease latent
    # factors. A Gaussian copula maps those correlated factors into each
    # triangular marginal without changing its low/mode/high definition.
    correlation_strength: FiniteFloat = Field(default=0.60, ge=0.0, le=0.95)
    # Within-run annual price variation: when True, each Monte Carlo run adds
    # a mean-reverting AR(1) annual shock process on log meat and purchased
    # feed prices AROUND that run's drawn level, so a single run lives through
    # good and bad price years instead of one flat multiplier for the whole
    # horizon. The persistent (between-run) and annual (within-run)
    # components split the configured triangular variance 50/50, so the
    # marginal spread of realized annual multipliers still matches the
    # configured low/mode/high risk definition. False restores the legacy
    # single whole-horizon multiplier per run.
    within_run_price_variation: bool = True
    # Mean-reversion strength of that annual price process: 0 = independent
    # annual shocks, -> 1 = the first drawn year persists. 0.3 keeps a mild
    # year-to-year hangover (a drought/feed-price year carries into the next)
    # while reverting toward the run's own level.
    price_process_rho: FiniteFloat = Field(default=0.30, ge=0.0, le=0.95)
    disease_outbreak_probability_annual: FiniteFloat = Field(default=0.10, ge=0.0, le=1.0)
    disease_outbreak_duration_months: int = Field(default=3, ge=1, le=24)
    disease_adult_mortality_multiplier: FiniteFloat = Field(default=2.0, ge=1.0, le=20.0)
    disease_kid_mortality_multiplier: FiniteFloat = Field(default=2.5, ge=1.0, le=20.0)
    disease_conception_multiplier: FiniteFloat = Field(default=0.70, gt=0.0, le=1.0)
    # FMD/LSD outbreaks cut yield 14-25% on affected farms for the episode.
    disease_milk_yield_multiplier: FiniteFloat = Field(default=0.85, gt=0.0, le=1.0)
    drought_probability_annual: FiniteFloat = Field(default=0.15, ge=0.0, le=1.0)
    drought_duration_months: int = Field(default=4, ge=1, le=24)
    drought_fodder_yield_multiplier: FiniteFloat = Field(default=0.50, gt=0.0, le=1.0)
    drought_feed_price_multiplier: FiniteFloat = Field(default=1.30, ge=1.0, le=20.0)
    market_crash_probability_annual: FiniteFloat = Field(default=0.10, ge=0.0, le=1.0)
    market_crash_duration_months: int = Field(default=3, ge=1, le=24)
    market_crash_price_multiplier: FiniteFloat = Field(default=0.75, gt=0.0, le=1.0)


class OptimizationAssumptions(_Group):
    """Bounded decision search and lender-style feasibility constraints."""

    objective: Literal["balanced", "npv", "liquidity"] = "balanced"
    max_candidates: int = Field(default=120, ge=1, le=300)
    minimum_dscr: FiniteFloat = Field(default=1.20, ge=0.0, le=10.0)
    # None = no ceiling. MAX_MONEY is a *per-input* magnitude cap; reusing it as
    # the "unconstrained" sentinel silently failed every candidate for a large
    # farm, whose derived project cost is a product of several MAX_MONEY-bounded
    # inputs and legitimately exceeds it.
    maximum_project_cost: FiniteFloat | None = Field(default=None, ge=0.0)
    maximum_funding_gap: FiniteFloat | None = Field(default=None, ge=0.0)
    doe_scale_low: FiniteFloat = Field(default=0.75, gt=0.0, le=5.0)
    doe_scale_high: FiniteFloat = Field(default=1.25, gt=0.0, le=5.0)
    doe_scale_steps: int = Field(default=3, ge=1, le=9)
    sale_age_radius_months: int = Field(default=2, ge=0, le=9)
    retention_step: FiniteFloat = Field(default=0.25, ge=0.0, le=1.0)
    loan_fraction_step: FiniteFloat = Field(default=0.15, ge=0.0, le=1.0)
    # Integer-axis radii around the submitted policy: the search also tries
    # +/- this many festival-hold months and +/- this many services on the
    # repeat-breeder cull cap (clamped to the schema bounds; 0 pins the axis).
    # Both are decisions a Navipet farmer actually makes — holding bucks into
    # Bakrid and how long to persist with a repeat-breeder doe. The hold
    # radius is 2 (planning-02; it was 1), so around the default 5-month hold
    # the search tries holds of 3-7 months: the Qurbani age gate makes a hold
    # shorter than 12 - sale age worthless, and the shape of the gain past it
    # depends on feed cost and weights past 12 months.
    festival_hold_radius_months: int = Field(default=2, ge=0, le=6)
    service_cull_radius_months: int = Field(default=1, ge=0, le=6)

    @model_validator(mode="after")
    def _range_order(self) -> "OptimizationAssumptions":
        if self.doe_scale_low > self.doe_scale_high:
            raise ValueError("doe_scale_low must be <= doe_scale_high")
        return self


class HerdEventAssumptions(_Group):
    """One scheduled herd event: a purchase or sale applied at the start of a
    simulation month (before that month's aging, breeding and mortality).

    Purchases are charged as operating cost in that month (not added to the
    project cost); sales are booked as meat/cull revenue. ``price_per_head``
    overrides the default valuation — purchases default to the class purchase
    price (adults) or live-weight meat value (young stock); sales default to
    live-weight meat value for young stock and cull value for adults.

    ``age_months`` is the arrival age of purchased young stock: it places the
    animals at the matching slot of their class's age chain (and prices them
    at that age's live weight) instead of the mid-class default — a 6-month-
    old grower has another ~6 months to the breeding gate, not ~3. ``None``
    keeps the historical mid-class placement. Adults are already aged by
    their own machinery (the foundation doe-age window), so the field is
    rejected for doe/buck events and for sales; the per-class bounds are
    validated in ``SimulationAssumptions`` (they depend on afb/sale age).
    """

    month: int = Field(ge=1)  # 1-based simulation month; <= meta.horizon_months
    kind: Literal["purchase", "sale"]
    animal_class: Literal[
        "doe",
        "buck",
        "female_kid",
        "male_kid",
        "female_weaner",
        "male_weaner",
        "female_grower",
        "male_grower",
    ]
    count: FiniteFloat = Field(gt=0.0, le=MAX_HEAD)  # head (expected-value float, like all counts)
    # ₹; None = default valuation.
    price_per_head: FiniteFloat | None = Field(default=None, ge=0.0, le=MAX_MONEY)
    # Arrival age of purchased young stock; None = mid-class placement.
    # Schema bound only — the class-specific chain bounds (kid 0-2, weaner
    # 3-5, grower 6..chain end) are cross-validated against afb/sale age.
    age_months: int | None = Field(default=None, ge=0, le=30)


def min_feasible_sale_age(a: "SimulationAssumptions") -> int:
    """Smallest ``growth.sale_age_months`` that keeps every purchase event valid.

    ``_event_age_within_class_chain`` pins male-grower arrival ages to
    ``<= sale_age - 1``.  Sensitivity and optimization mutate
    ``sale_age_months`` and re-validate the whole scenario, so a variant
    that lowers the sale age below the youngest male-grower event's age + 1
    would raise a ValidationError on a scenario the user submitted as valid.  Callers clamp their
    sale-age axes to this
    floor.
    """
    return max(
        (
            event.age_months + 1
            for event in a.events
            if event.animal_class == "male_grower" and event.age_months is not None
        ),
        default=6,
    )


# Dairy/buffalo assumption keys retired when the model went goat-meat-only
# (see SimulationAssumptions._drop_retired_dairy_fields). Kept as data, not
# scattered string literals, so the API contract change is auditable.
_RETIRED_DAIRY_FIELDS: dict[str, frozenset[str]] = {
    "reproduction": frozenset(
        {
            "sexed_semen_services",
            "sexed_female_fraction",
            "sexed_conception_multiplier",
        }
    ),
    "sales": frozenset(
        {
            "lactation_milk_litres",
            "calf_milk_litres_per_day_per_calf",
            "milk_price_per_kg_fat",
            "milk_fat_pct",
            "milk_persistency_monthly",
            "milk_curve_shape",
            "milk_peak_day",
            "monthly_milk_yield_multipliers",
            "monthly_milk_price_multipliers",
            "annual_milk_price_growth_rate",
            "male_calf_sell_at_birth_fraction",
            "male_calf_price_per_head",
        }
    ),
}


class SimulationAssumptions(_Group):
    """Full assumption set; ``SimulationAssumptions()`` is a valid default run."""

    meta: MetaAssumptions = Field(default_factory=MetaAssumptions)
    herd: HerdAssumptions = Field(default_factory=HerdAssumptions)
    reproduction: ReproductionAssumptions = Field(default_factory=ReproductionAssumptions)
    mortality: MortalityAssumptions = Field(default_factory=MortalityAssumptions)
    culling: CullingAssumptions = Field(default_factory=CullingAssumptions)
    growth: GrowthAssumptions = Field(default_factory=GrowthAssumptions)
    sales: SalesAssumptions = Field(default_factory=SalesAssumptions)
    feed: FeedAssumptions = Field(default_factory=FeedAssumptions)
    costs: CostsAssumptions = Field(default_factory=CostsAssumptions)
    finance: FinanceAssumptions = Field(default_factory=FinanceAssumptions)
    risk: RiskAssumptions = Field(default_factory=RiskAssumptions)
    optimization: OptimizationAssumptions = Field(default_factory=OptimizationAssumptions)
    # Bounded like every other list input: an unbounded events payload is an
    # unbounded work/payload vector.
    events: list[HerdEventAssumptions] = Field(default_factory=list, max_length=MAX_PLAN_EVENTS)

    @model_validator(mode="before")
    @classmethod
    def _drop_retired_dairy_fields(cls, data: object) -> object:
        # The dairy/buffalo machinery was removed from this goat-meat model
        # (model 3.3.0). Stored scenarios and older frontends still carry the
        # retired keys; strip them so those payloads keep validating instead
        # of dying on the sub-models' extra="forbid". Any OTHER unknown key
        # still fails loudly, so typo protection is unchanged.
        if not isinstance(data, dict):
            return data
        data = {**data}
        for group, retired in _RETIRED_DAIRY_FIELDS.items():
            sub = data.get(group)
            if isinstance(sub, dict):
                data[group] = {key: value for key, value in sub.items() if key not in retired}
        return data

    @model_validator(mode="after")
    def _events_within_horizon(self) -> "SimulationAssumptions":
        for event in self.events:
            if event.month > self.meta.horizon_months:
                raise ValueError(
                    f"event month {event.month} exceeds the simulation horizon "
                    f"({self.meta.horizon_months} months)"
                )
        return self

    @model_validator(mode="after")
    def _event_age_within_class_chain(self) -> "SimulationAssumptions":
        afb = self.reproduction.age_at_first_breeding_months
        sale_age = self.growth.sale_age_months
        # Inclusive age bounds of each young-stock class's engine chain. The
        # grower chains end one month short of graduation (afb / sale age);
        # when graduation is at 6 the chain is empty and the boundary stock
        # is exactly that age.
        chain_bounds = {
            "female_kid": (0, 2),
            "male_kid": (0, 2),
            "female_weaner": (3, 5),
            "male_weaner": (3, 5),
            "female_grower": (6, max(6, afb - 1)),
            "male_grower": (6, max(6, sale_age - 1)),
        }
        for event in self.events:
            if event.age_months is None:
                continue
            if event.kind != "purchase":
                raise ValueError("event age_months is only meaningful for purchases")
            bounds = chain_bounds.get(event.animal_class)
            if bounds is None:
                raise ValueError(
                    f"event age_months is only meaningful for young-stock classes, "
                    f"not {event.animal_class}"
                )
            lo, hi = bounds
            if not lo <= event.age_months <= hi:
                raise ValueError(
                    f"event age_months {event.age_months} is outside the "
                    f"{event.animal_class} chain ({lo}-{hi} months)"
                )
        return self

    def _festival_list_origin(self) -> str | None:
        """The start month a non-empty festival list was derived for, or None
        when it is the user's own.

        A list is the embedded Bakrid calendar of start month P when its
        months are the first k of P's chain (any horizon prunes a chain to a
        prefix). P is the anchor the document names; a document that names
        none (stored before planning-01, or sent by an older client) is read
        narrowly: its own start month, else 2026-08, the only start month a
        preset has ever shipped with (git history of MetaAssumptions). A
        list that matches no such P is the user's own. So is any list sent
        with an explicit null anchor, even a shortened prefix of the chain.
        """
        from .market import bakrid_festival_months

        sales = self.sales
        months = sales.festival_sale_months or []
        if "festival_months_anchor" in sales.model_fields_set:
            origins = [] if sales.festival_months_anchor is None else [sales.festival_months_anchor]
        else:
            origins = [self.meta.start_year_month, _LEGACY_PRESET_FESTIVAL_ANCHOR]
        for origin in origins:
            chain = bakrid_festival_months(origin, _MAX_HORIZON_MONTHS)
            if (
                len(set(months)) == len(months)
                and len(months) <= len(chain)
                and set(months) == set(chain[: len(months)])
            ):
                return origin
        return None

    @model_validator(mode="after")
    def _festival_months_within_horizon(self) -> "SimulationAssumptions":
        # Lazy import: market imports this module, so a top-level import
        # would be circular.
        from .market import bakrid_festival_months

        sales = self.sales
        start = self.meta.start_year_month
        horizon = self.meta.horizon_months
        if sales.festival_date_overrides is not None:
            start_year, start_month = map(int, start.split("-"))
            sales.festival_sale_months = sorted(
                {
                    (override.year - start_year) * 12 + override.month - start_month + 1
                    for override in map(date.fromisoformat, sales.festival_date_overrides)
                    if 1
                    <= (override.year - start_year) * 12 + override.month - start_month + 1
                    <= horizon
                }
            )
            sales.festival_months_anchor = None
        elif sales.festival_sale_months is None or (
            sales.festival_sale_months and self._festival_list_origin() is not None
        ):
            # The embedded Bakrid calendar, worked out for THIS start month and horizon: a None
            # list (auto-fill), or a list derived for any start month (see _festival_list_origin).
            # Every path that moves the start month (the Planner, the editor, a plan's anchor
            # PATCH, calibration) re-validates, so none of them has to remember to re-anchor, and
            # extending a shortened horizon restores the pruned months.
            # An empty calendar stays None instead of materializing []: a frozen [] would be
            # indistinguishable from the user's explicit "no festival months". Staying None keeps
            # the auto-fill live, so extending the horizon past the lunar gap re-derives the
            # festivals instead of carrying a silent nothing into the decade.
            derived = bakrid_festival_months(start, horizon)
            sales.festival_sale_months = derived or None
            sales.festival_months_anchor = start if derived else None
        else:
            # The user's own list, kept exactly as written, or the explicit [] ("no festival
            # months"). Its numbers count from this start month; moving the start month shifts
            # them (api.planner._assumptions_json_at_anchor, the simulation editor).
            sales.festival_months_anchor = None
        months = sales.festival_sale_months or []
        if len(set(months)) != len(months):
            raise ValueError("sales.festival_sale_months must not contain duplicates")
        for month in months:
            if month < 1:
                raise ValueError(
                    "sales.festival_sale_months must contain 1-based months inside the horizon"
                )
        # Months beyond the horizon are pruned, not rejected: they come from
        # the Bakrid calendar pre-filled for a 10-year horizon, and shrinking
        # the horizon to "see the first two years" must not turn the preset
        # into a 422 the user has to debug. A festival past the horizon simply
        # is not part of that plan. A None (festival-free horizon, auto-fill
        # kept live) stays None — pruning it to [] would freeze the very
        # nothing-ness the auto-fill branch above refuses to materialize.
        if self.sales.festival_sale_months is not None:
            self.sales.festival_sale_months = [
                month for month in months if month <= self.meta.horizon_months
            ]
        return self

    @model_validator(mode="after")
    def _approved_nlm_unit_is_supported(self) -> "SimulationAssumptions":
        from .subsidy import nlm_unit_subsidy_cap

        approved = self.finance.nlm_approved_subsidy_amount
        if approved is not None and approved > 0.0:
            cap = nlm_unit_subsidy_cap(
                self.finance.nlm_unit_females
                if self.finance.nlm_unit_females is not None
                else self.herd.does,
                self.finance.nlm_unit_males
                if self.finance.nlm_unit_males is not None
                else self.herd.bucks,
            )
            if cap is None or cap <= 0.0 or approved > cap:
                raise ValueError("Approved NLM amount requires a published qualifying unit and cap")
        return self

    @model_validator(mode="after")
    def _breeding_age_within_doe_lifespan(self) -> "SimulationAssumptions":
        # The engine tracks doe ages in an array of max_doe_age_months + 1
        # slots and writes every doe entering the pool at index
        # age_at_first_breeding_months — afb beyond the max age indexes out of
        # range mid-run (and a doe culled before she can first breed is a
        # broken model anyway). The per-field floors already imply this
        # (afb <= 30 < 36 <= max_doe_age); the validator pins the invariant
        # against future bound changes.
        if self.reproduction.age_at_first_breeding_months > self.culling.max_doe_age_months:
            raise ValueError(
                "reproduction.age_at_first_breeding_months must be <= culling.max_doe_age_months"
            )
        return self

    @model_validator(mode="after")
    def _adult_weight_above_yearling(self) -> "SimulationAssumptions":
        # weight_at_age linearly interpolates from weight_by_age_months[12]
        # toward the adult weight between ages 13 and adult_weight_age_months;
        # an adult weight BELOW the yearling weight yields a monotonically
        # DECREASING curve past age 12 (a 20.5 kg yearling shrinking toward a
        # lighter adult) — no crash, but every feed/sale/insurance figure for
        # that class becomes nonsensical.
        # A male's line starts from the MALE yearling weight (the yearling
        # weight plus the young-male premium; engine.male_weight_at_age), so
        # the adult buck must clear that heavier floor (planning-17): a buck
        # lighter than his own yearling made 13-23 month males heavier than a
        # mature buck. The floor carries a milligram of float slack, and it is
        # capped at MAX_WEIGHT_KG (male_yearling_weight_kg) so that a buck
        # within his own ceiling can always meet it. The refusal names the
        # floor rounded up to the hundredth, a figure that is accepted when
        # typed.
        table = self.growth.weight_by_age_months
        if len(table) > 12:
            yearling = max(table[:13])
            if self.growth.adult_weight_doe_kg < yearling:
                raise ValueError(
                    f"growth.adult_weight_doe_kg ({self.growth.adult_weight_doe_kg}) "
                    f"must be >= the max weight in weight_by_age_months[0..12] ({yearling})"
                )
            male_yearling = male_yearling_weight_kg(self.growth)
            if self.growth.adult_weight_buck_kg < male_yearling - MALE_YEARLING_FLOOR_SLACK_KG:
                raise ValueError(
                    f"growth.adult_weight_buck_kg ({self.growth.adult_weight_buck_kg}) "
                    "must be >= the young-male yearling weight "
                    f"({male_yearling_floor_figure_kg(male_yearling):g}): the max weight in "
                    "weight_by_age_months[0..12] x (1 + growth.young_male_weight_premium), "
                    f"at most {MAX_WEIGHT_KG} kg"
                )
        return self
