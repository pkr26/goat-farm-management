"""Deterministic monthly sex-age-structured cohort engine (GBADs/CIRAD-EcoRum style).

All animal counts are expected values (floats); nothing is rounded inside the
loop. The female pipeline is::

    f_kid -> f_weaner -> f_grower (6 m .. first-breeding age-1)
    -> open does -> pregnant (gestation months) -> lactating -> open ...

Males follow f/m kid -> weaner -> grower and are sold for meat at
``growth.sale_age_months``. Breeding-age female growers are retained into the
doe pool at ``herd.female_retention_fraction`` (subject to
``herd.max_breeding_does``); the surplus is sold as meat.

Documented model approximations:
- Foundation does are mixed-age adults (ages spread uniformly over the herd's
  ``foundation_doe_age_min/max_months`` window, default 18-42: a young proven
  flock); with ``herd.foundation_flock_state="mixed"`` (the default) they are
  also spread uniformly across the reproductive cycle, while ``"open"`` starts
  them all open and ready to breed in month 1. Initial kids/weaners/growers
  are placed mid-class (age 1 / 4 / mid-grower). Adult does bought later via
  scheduled events first spend ``purchased_doe_settling_months`` in a settling
  pool (fed, insured, mortal, but not served).
- Scheduled herd events (``SimulationAssumptions.events``) are applied at the
  start of their month, before aging/breeding/mortality. Purchased animals
  are placed mid-class like foundation stock, unless the event carries an
  explicit ``age_months`` — then young stock enters its class's age chain at
  the matching slot (and is valued at that age's live weight). Event
  purchases are operating cost in that month (they never join the project
  cost); adult event sales are booked at cull value, young-stock sales at
  live-weight meat value, unless an explicit ``price_per_head`` is given.
- Conception is constrained by the available sire service capacity
  (``bucks * buck_doe_ratio``). A zero-buck herd cannot conceive, and an
  undersupplied battery serves a proportional share of ready does. Open does
  carry a per-attempt service counter: a doe failing
  ``reproduction.max_services_before_cull`` consecutive services is culled as
  a repeat breeder (0 disables the policy).
- Weaning: the kid CLASS spans ages 0-2 months versus the operational
  system's day-60 wean task — a documented monthly-resolution approximation
  (the young-stock cohort arithmetic keeps its 3-slot kid / 3-slot weaner
  structure). The DOE's post-kidding pool, however, follows the SPEC:
  ``lactation_months`` (default 2, or 3 under the 90-day weaning policy) is
  her weaning-to-rebreed interval (GOAT_PROFILE.weaning_days = 60 plus the
  14-day voluntary waiting period, rounded to months), so the kidding cycle
  is gestation 5 + lactation 2 + open 1 ≈ 8 months, inside the published
  Osmanabadi kidding interval of 232-297 days. Parity structure: litter size
  and conception are scaled by doe-age-weighted
  ``reproduction.parity_multipliers`` (maiden does ~0.85/0.92 of mature,
  late-parity decline), so kid supply reflects the herd's age mix; all-ones
  tables reproduce the flat model.
- Breeding-stock capitalization: does/bucks BOUGHT during the projection
  (scheduled events and automatic sire restocking) are capitalized on a
  breeding-livestock asset account and depreciated straight-line over
  ``costs.breeding_stock_useful_life_months`` (cash outlay still hits the
  purchase month; EBITDA excludes the purchase, while EBIT/PBT/tax deduct
  depreciation and the carrying value derecognized on exits; the residual
  book value of surviving vintages is an explicit terminal-value
  component, while the livestock line carries the closing herd's value above
  book so the total recovers exactly the closing market value).
- Weaning is modelled at month 3 (the kid class spans ages 0-2) versus the
  operational system's day-60 wean task — a documented monthly-resolution
  approximation; the default meat sale age is 9 months (Navipet marketing).
  Kid and weaner mortality are whole-phase rates spread over their three
  monthly slots; grower and adult mortality are annual rates compounded
  monthly. Young males carry ``growth.young_male_weight_premium`` over the
  female curve to 12 months, then grow in a straight line from that male
  yearling weight to the adult buck weight, which they never pass (see
  ``male_weight_at_age``); with ``sales.festival_hold_months`` > 0, males finishing
  within that window before a festival month, who will be at least
  ``sales.festival_min_age_months`` old by it, are held and sold in the
  festival month.
- Festival (Bakrid) pricing follows the animal, not the month: in a festival
  month an animal takes the festival-inclusive price only when
  ``market.festival_price_applies`` holds (old enough for Qurbani, and within
  ``sales.festival_uplift_scope``); every other sale that month is priced at
  the month's base price. A cull buck takes the uplift on the cull price; a
  cull doe only under the 'all' scope. Adult culls count as past the minimum
  age.
- The optional surplus-milk side-line (``sales.milk_sale_litres_per_doe_day``)
  credits the lactating-doe pool at a flat daily rate for its lactation
  window; Osmanabadi does yield 0.5-1.5 kg/day, so a farm can sell the
  surplus above the kids' needs without any dairy machinery.
- Shed/equipment capacity follows ``costs.capacity_basis`` and defaults to the
  projected physical peak plus a configurable reserve.
- Cull removals (rate-based and max-age) are taken proportionally from all doe
  reproductive pools; doe ages are tracked in a parallel cohort array whose
  total always equals the pooled doe count.
- Working capital is ``working_capital_months`` x the average monthly opex of
  simulation year 1 (excluding scheduled event purchases).
- Straight-line depreciation, optional tax-loss carry-forward and recoverable
  terminal livestock/facility/working-capital values are explicit. When the
  loan term outlives the horizon, the balance still owed is charged in the
  final month as extra principal; DSCR excludes that balloon (a refinancing
  event, not an operating-coverage failure).
"""

import hashlib
import json
import math
from dataclasses import dataclass, field
from functools import cached_property

from ..models.species import GOAT_PROFILE
from .assumptions import (
    MAX_MONEY,
    GrowthAssumptions,
    HerdEventAssumptions,
    SimulationAssumptions,
    male_yearling_weight_kg,
)
from .feed import DAYS_PER_MONTH, class_feed, combine_feed
from .finance import (
    AmortizationRow,
    IRRAssessment,
    amortization_schedule,
    assess_irr,
    bcr,
    mirr,
    npv,
    payback_month,
)
from .market import (
    active_festival_months,
    annual_growth_multiplier,
    cultivated_green_supply_kg_dm_for_month,
    feed_prices_for_month,
    festival_coverage_last_year,
    festival_eligibility_phrase,
    festival_month_labels,
    festival_price_applies,
    is_festival_month,
    meat_price_for_month,
    other_revenue_growth,
)
from .results import (
    AmortizationRowModel,
    AnnualPLRow,
    EventFill,
    FeedSummary,
    MonthlyRow,
    ProjectCostBreakdown,
    SimulationResult,
    TerminalValueBreakdown,
    ViabilityMetrics,
)
from .shocks import MonthlyShockPath
from .subsidy import (
    NLM_POLICY_SOURCE,
    NLM_POLICY_VERSION,
    NLM_SUBSIDY_FRACTION,
    nlm_unit_subsidy_cap,
)
from .vocabulary import GOAT_NOUNS, SpeciesNouns

# 3.1.0: repeat-breeder cull default on (parity with GOAT_PROFILE), parity-
# structured reproduction, breeding-stock capitalization, SPEC-aligned kidding
# cycle (lactation_months 3 -> 2), half-unit/family labour, deseasonalized
# insurance valuation, Telangana selling-cost defaults, extended Bakrid
# calendar with coverage warnings, Monte Carlo confidence intervals and
# within-run annual price variation.
# 3.2.0: Osmanabadi husbandry-standards release — adult buck weight 42 -> 35 kg
# (NBAGR/TNAU breed standard) and the breed_price_premium_pct toggle (folded
# once into meat_price_per_kg, never re-applied on a round trip; default 0 is
# bit-identical to the 3.1.0 baseline).
# 3.3.0: goat-meat-only release — the dairy/buffalo machinery (sexed-semen AI
# policy, lactation curves, fat pricing, male-calf-at-birth sales, AI service
# capacity, dry-off culling) is deleted; surplus-milk sales are a flat
# per-lactating-doe line. Doe first-breeding 10 -> 12 months (Osmanabadi field
# puberty ~11.5 months), growth_regime (stall_fed/semi_intensive CIRG field
# curve), weaning_days policy (60/90), per-class water demand in the resource
# plan, and the NLM 50% capital-subsidy toggle.
# 3.5.0: festival-month provenance (planning-01). sales.festival_months_anchor
# records the start month an auto Bakrid list was derived for, and validation
# derives it again for the run's own start month and horizon. A stored or
# re-anchored document whose list was worked out for another start month
# (the 2026-08 preset under the Planner's current month) now prices Bakrid in
# the real Bakrid months instead of 3+ months late, so its figures change.
# The narrative names festival months by calendar month and a user's own list
# gets its own warning.
# 3.6.0: festival-hold ageing (planning-04). Males held for a festival age
# with the festival month before they are sold, so a d-month hold is priced
# at sale_age + d (it was sale_age + d - 1: a one-month hold ate a month of
# grower ration for no weight). Every run whose festival hold fires sells its
# held males heavier, so meat revenue, selling cost, NPV and the optimizer's
# festival-hold axis move. Step-0 ordered sales keep the start-of-month age.
# 3.7.0: male weights past 12 months (planning-17). A male carries the
# young-male premium over the table to 12 months, then grows in a straight line
# from that male yearling weight to the adult buck weight and never passes it.
# The premium used to multiply a line that already ran to the buck's weight,
# so males of 13-23 months were priced 1-9% heavy (on the defaults a 23-month
# male weighed 37.6 kg against the 35 kg mature buck, and the curve fell back
# to 35 kg at 24 months; it now reads 34.4 kg). Every run that sells, feeds,
# insures or values a male of 13-23 months moves: sale ages of 13 or more,
# festival holds that carry males past 12 months, and the optimizer candidates
# that reach them. A run whose males all go by 12 months is unchanged: the
# default run (sale age 9, hold 2) and every breed preset's run are
# bit-identical, while the default optimizer's candidates that hold 11-month
# finishers for 3 months (to 12-14 months) sell them lighter.
# 3.8.0: Qurbani age (planning-02). The Bakrid uplift is paid per animal, not
# per month: in a festival month only animals at least
# sales.festival_min_age_months old (12, the Hanafi rule) and within
# sales.festival_uplift_scope ('males': young males plus cull bucks; 'all'
# adds surplus females and cull does) take the festival price, every other
# sale that month the base price, and young-stock purchases are valued by the
# same rule. The festival hold keeps a male only if he reaches that age by the
# festival, its default rises from 2 to 5 months (a 9-month finisher sells at
# 12-14 months) and the optimizer's hold radius from 1 to 2. In a festival
# month an ordered male-grower sale (a Planner Bakrid target) takes the held
# pen first, priced like the festival sale of the pen. Each month records
# festival_sales_head and base_meat_price_per_kg, and a run warns when the
# premium reaches no animal. Every run with a festival month moves: 9-11-month
# males and doelings lose the uplift, cull bucks gain it, and saved scenarios
# (which stored the old 2-month hold, now inert) lose their young-stock Bakrid
# revenue until the hold is raised (see the decision record in
# assumptions.py).
MODEL_VERSION = "3.8.0"


def monthly_mortality_rate(annual_fraction: float) -> float:
    """Convert an annual mortality fraction to a monthly compounding rate."""
    # NOTE: math.pow (not ``**``) keeps the return type float under mypy 2.x,
    # which infers float ** float as Any inside function bodies.
    return 1.0 - math.pow(1.0 - annual_fraction, 1.0 / 12.0)


def phase_monthly_mortality_rate(phase_fraction: float, phase_months: int) -> float:
    """Convert a whole-phase mortality fraction to the monthly rate that
    removes exactly ``phase_fraction`` over ``phase_months`` exposures.

    Kid and weaner mortality are quoted per crop in the literature (5-15%
    pre-weaning stall-fed); converting them as annual rates made a documented
    10% remove only 2.6% of a 3-month kid class.
    """
    if phase_months <= 0:
        return 0.0
    return 1.0 - math.pow(1.0 - phase_fraction, 1.0 / phase_months)


def weight_at_age(age_months: int, growth: GrowthAssumptions, adult_weight_kg: float) -> float:
    """Live weight (kg) at a given age: table for 0-12 m, then a linear approach
    to the adult weight, reached at ``growth.adult_weight_age_months``."""
    table = growth.weight_by_age_months
    if age_months <= 0:
        return growth.birth_weight_kg
    adult_age = growth.adult_weight_age_months
    if age_months >= adult_age:
        return adult_weight_kg
    if age_months < len(table):
        return table[age_months]
    frac = (age_months - 12) / (adult_age - 12)
    return table[12] + frac * (adult_weight_kg - table[12])


def male_weight_at_age(age_months: int, growth: GrowthAssumptions, adult_weight_kg: float) -> float:
    """Live weight (kg) of a male at a given age.

    To 12 months a male carries the documented young-male weight premium over
    the table (males run ~10-20% heavier in goats). From 12 months he grows in
    a straight line from that male yearling weight to the adult weight,
    reached at ``growth.adult_weight_age_months``, with no second premium, and
    adult bucks weigh their explicit adult weight. No male weighs more than the
    adult he grows into. (planning-17: the premium used to multiply the
    female line, which already ran to the BUCK's adult weight, so a 23-month
    male outweighed a mature buck by 7.5% and the curve fell back at 24.)
    """
    adult_age = growth.adult_weight_age_months
    if age_months >= adult_age:
        return adult_weight_kg
    if age_months < len(growth.weight_by_age_months):
        weight = weight_at_age(age_months, growth, adult_weight_kg) * (
            1.0 + growth.young_male_weight_premium
        )
    else:
        yearling = male_yearling_weight_kg(growth)
        frac = (age_months - 12) / (adult_age - 12)
        weight = yearling + frac * (adult_weight_kg - yearling)
    # The schema keeps the adult buck at least as heavy as the male yearling
    # (SimulationAssumptions._adult_weight_above_yearling, to within its
    # float slack), so for a valid document this absorbs that slack. Where a
    # mis-keyed record has pushed the male yearling to the MAX_WEIGHT_KG cap
    # (male_yearling_weight_kg), the table x premium to 12 months can pass the
    # buck, and this also holds every male at the buck.
    return min(weight, adult_weight_kg)


@dataclass
class _BreedingVintage:
    """Surviving acquisition cost, age-partitioned for exact maximum-age exits.

    All other removals use the cohort model's proportional allocation, separately
    for does and bucks. Opening stock and homebred replacements have no in-run
    capitalized basis. Dispositions occur before the current month's depreciation.
    """

    month: int
    kind: str
    cost_by_age: list[float]

    def remove_fraction(self, fraction: float, month: int, life: int) -> float:
        fraction = min(1.0, max(0.0, fraction))
        if fraction == 0.0:
            return 0.0
        disposed_cost = sum(self.cost_by_age) * fraction
        self.cost_by_age = [cost * (1.0 - fraction) for cost in self.cost_by_age]
        return disposed_cost * max(0.0, 1.0 - (month - self.month) / life)


@dataclass
class _MonthRecord:
    """Raw monthly values before debt service is known (filled in pass 2)."""

    month: int
    calendar_month: int
    f_kids: float
    f_weaners: float
    f_growers: float
    open_does: float
    pregnant_does: float
    lactating_does: float
    m_kids: float
    m_weaners: float
    m_growers: float
    bucks: float
    total_herd: float
    births: float
    deaths: float
    sales_head: float
    sales_revenue: float
    meat_price_per_kg: float
    # The month's price without the Bakrid uplift (equal to meat_price_per_kg
    # outside festival months), and the head sold this month that qualified
    # for the festival price (planning-02).
    base_meat_price_per_kg: float
    festival_sales_head: float
    culls_head: float
    cull_revenue: float
    milk_revenue: float
    manure_revenue: float
    purchases_head: float
    # Young-stock purchase cash only (trading animals: kids/weaners/growers
    # bought via scheduled events); breeding doe/buck purchases are carried
    # separately in ``breeding_capex`` because they are capitalized.
    purchase_cost: float
    # Cash spent buying breeding does/bucks this month (scheduled events plus
    # automatic sire restocking). Capitalized on the breeding-livestock asset
    # account; the CASH flow sees it in this month, EBITDA/tax do not.
    breeding_capex: float
    feed_green_kg: float
    feed_homegrown_green_kg: float
    feed_purchased_green_kg: float
    feed_dry_kg: float
    feed_concentrate_kg: float
    feed_cost: float
    vet_cost: float
    labour_cost: float
    insurance_cost: float
    misc_cost: float
    selling_cost: float
    fodder_surplus_kg: float
    fodder_stock_kg_dm: float
    fodder_waste_kg_dm: float
    water_litres: float  # the herd's water demand this month
    stock_value: float
    events: list[str] = field(default_factory=list)
    event_fills: list[EventFill] = field(default_factory=list)

    @property
    def revenue(self) -> float:
        return self.sales_revenue + self.cull_revenue + self.milk_revenue + self.manure_revenue

    @property
    def opex(self) -> float:
        """CASH operating cost excluding debt service (includes young-stock
        and capitalized breeding purchases — both are cash out the door this
        month)."""
        return (
            self.feed_cost
            + self.vet_cost
            + self.labour_cost
            + self.insurance_cost
            + self.misc_cost
            + self.selling_cost
            + self.purchase_cost
            + self.breeding_capex
        )


@dataclass
class _CoreResult:
    """Everything a deterministic run produces; consumed by the public wrapper
    and by the Monte Carlo / sensitivity drivers."""

    records: list[_MonthRecord]
    months: list[MonthlyRow]
    annual_pl: list[AnnualPLRow]
    amortization: list[AmortizationRow]
    feed_summary: FeedSummary
    project_cost: float
    shed_cost: float
    equipment_cost: float
    stock_cost: float
    working_capital: float
    capacity_places: float
    projected_peak_head: float
    terminal_value_breakdown: TerminalValueBreakdown
    loan_amount: float
    subsidy_amount: float
    subsidy_estimate_amount: float | None
    subsidy_status: str
    subsidy_cap: float | None
    equity: float
    npv: float
    # The monthly cash-flow series IRR is solved from. Stored rather than
    # solved eagerly: Monte Carlo (up to 2000 passes), the break-even search
    # (52) and the sensitivity tornado (17) all read only ``npv``, and IRR is
    # by far the most expensive metric here. Computing it on demand keeps it
    # off every one of those hot paths.
    cash_flows: list[float]
    discount_times: list[float]
    mirr: float | None
    bcr: float | None
    dscr_per_year: list[float]
    avg_dscr: float | None
    min_dscr: float | None
    payback_month: int | None
    terminal_value: float
    tax_total: float
    accounting_profit_total: float
    minimum_cash_balance: float
    minimum_cash_month: int
    additional_working_capital_required: float
    operating_margin: float | None

    @cached_property
    def irr_assessment(self) -> IRRAssessment:
        return assess_irr(self.cash_flows, self.discount_times)

    @property
    def irr(self) -> float | None:
        assessment = self.irr_assessment
        return assessment.roots[0] if assessment.status == "unique" else None


def _scale(values: list[float], factor: float) -> list[float]:
    return [v * factor for v in values]


# Event-sale classes booked as adult disposals (cull pricing); the rest are
# young-stock meat sales.
_EVENT_ADULT_CLASSES = ("doe", "buck")


def _draw(pool: list[float], requested: float) -> float:
    """Remove up to ``requested`` head proportionally across an age pool
    (in place) and return how many were actually taken."""
    available = sum(pool)
    take = min(requested, available)
    if take > 0.0:
        factor = 1.0 - take / available
        pool[:] = [v * factor for v in pool]
    return take


def _pool_avg_weight(
    pool: list[float],
    base_age: int,
    growth: GrowthAssumptions,
    adult_weight_kg: float,
    fallback_age: int,
    *,
    male: bool = False,
) -> float:
    """Mean live weight of an age-indexed pool, for pricing a proportional draw.

    ``_draw`` removes head proportionally across every age slot, so a draw's
    mean weight is the pool's mean weight. Pricing it at one hard-coded
    mid-class age was only ever right for freshly *placed* stock: a pool filled
    organically by promotions has whatever distribution the run produced, and a
    grower chain spans up to 24 monthly slots. ``pool`` is indexed from
    ``base_age``; an empty pool has no composition to average, so it keeps the
    placement age (nothing is drawn from it anyway). ``male`` prices each
    slot on the male curve (male_weight_at_age): the young-male premium to 12
    months, then the line to the buck.
    """
    weight_fn = male_weight_at_age if male else weight_at_age
    total = sum(pool)
    if total <= 0.0:
        return weight_fn(fallback_age, growth, adult_weight_kg)
    return (
        sum(
            count * weight_fn(base_age + offset, growth, adult_weight_kg)
            for offset, count in enumerate(pool)
        )
        / total
    )


def _ceil_head_ratio(heads: float, heads_per_unit: int) -> int:
    """Whole units needed for an expected (fractional) animal population.

    Cohort arithmetic repeatedly partitions and recombines floats.  An exact
    policy boundary such as 50 does can consequently arrive as
    ``50.00000000000001``; applying ``ceil`` directly to 2.0000000000000004
    buys a phantom third buck.  Snap only values within a few machine ULPs of
    an integer, preserving ordinary fractional demand (50.01 still needs 3).
    """
    ratio = heads / heads_per_unit
    nearest = round(ratio)
    if abs(ratio - nearest) <= 8 * math.ulp(ratio):
        return nearest
    return math.ceil(ratio)


def labour_units_for(adult_females: float, family_labour: bool, heads_per_worker: int) -> float:
    """Paid attendant units the engine books for ``adult_females`` does.

    Attendants come in HALF units (ceil(2 x does / threshold) / 2, floored at
    half a unit for any non-empty flock); family labour and an empty flock
    book zero cash labour.  The calibration splitter must divide the ledger's
    whole labour bill by the SAME unit count the engine multiplies by, or the
    modelled bill drifts from the actual one by the ratio of the two bases.
    """
    if adult_females <= 0:
        return 0.0
    if family_labour:
        return 0.0
    return max(0.5, _ceil_head_ratio(2.0 * adult_females, heads_per_worker) / 2.0)


def _run_core(
    a: SimulationAssumptions,
    shock_path: MonthlyShockPath | None = None,
    nouns: SpeciesNouns | None = None,
) -> _CoreResult:
    r = a.reproduction
    mort = a.mortality
    cull = a.culling
    g = a.growth
    sales = a.sales
    feed = a.feed
    costs = a.costs
    fin = a.finance
    shocks = shock_path or MonthlyShockPath.neutral(a.meta.horizon_months)
    if nouns is None:
        nouns = GOAT_NOUNS

    afb = r.age_at_first_breeding_months
    sale_age = g.sale_age_months
    doe_w = g.adult_weight_doe_kg
    buck_w = g.adult_weight_buck_kg

    # Open-ready does partitioned by failed services this breeding attempt:
    # svc[i] holds does with i consecutive failures. With
    # ``max_services_before_cull`` set, a failure from the last bucket is a
    # repeat-breeder cull. A single bucket with the policy off reproduces the
    # legacy scalar pool.
    n_service_buckets = max(r.max_services_before_cull, 1)

    # --- initial cohorts (foundation stock placed mid-class, see module docstring)
    f_kid = [0.0, float(a.herd.female_kids), 0.0]  # ages 0..2
    f_weaner = [0.0, float(a.herd.female_weaners), 0.0]  # ages 3..5
    f_grower = [0.0] * (afb - 6)  # ages 6..afb-1
    if f_grower:
        f_grower[len(f_grower) // 2] = float(a.herd.female_growers)
        f_boundary_grower = 0.0
    else:
        # afb == 6: the grower chain is empty, so a starting female grower is
        # already at its graduation boundary. Keep that inventory separate
        # until month-1 graduation: parking it in the last weaner slot made a
        # scheduled weaner sale consume growers while a scheduled grower sale
        # saw an empty pool and sold nothing.
        f_boundary_grower = float(a.herd.female_growers)
    m_kid = [0.0, float(a.herd.male_kids), 0.0]
    m_weaner = [0.0, float(a.herd.male_weaners), 0.0]
    m_grower = [0.0] * (sale_age - 6)  # ages 6..sale_age-1
    if m_grower:
        m_grower[len(m_grower) // 2] = float(a.herd.male_growers)
        m_boundary_grower = 0.0
    else:
        # sale_age == 6: same empty-chain boundary. The male is already at sale
        # age and is sold during month-1 graduation unless an ordered grower
        # event removes him first.
        m_boundary_grower = float(a.herd.male_growers)

    open_waiting = [0.0] * r.months_open_before_breeding
    svc = [0.0] * n_service_buckets
    svc[0] = float(a.herd.does)
    # Bought-in adult does spend their settling months here before service
    # (transport stress, new ration, pecking order — see HerdAssumptions).
    settling = [0.0] * a.herd.purchased_doe_settling_months
    preg = [0.0] * r.gestation_months
    lact = [0.0] * r.lactation_months
    # Males held for a festival sale: age (months) -> head. They keep
    # growing, eat the grower ration and face grower mortality.
    held_males: dict[int, float] = {}
    if a.herd.foundation_flock_state == "mixed" and a.herd.does > 0:
        # Realistic purchased flock: does spread uniformly across the whole
        # reproductive cycle (open-ready slot + waiting + gestation + lactation
        # slots), so kiddings and sales are spread from month 1 instead of
        # arriving as one synchronized wave.
        n_slots = 1 + len(open_waiting) + len(preg) + len(lact)
        per_slot = float(a.herd.does) / n_slots
        svc = [0.0] * n_service_buckets
        svc[0] = per_slot
        open_waiting = [per_slot] * len(open_waiting)
        preg = [per_slot] * len(preg)
        lact = [per_slot] * len(lact)
    # Parallel doe age cohorts (all breeding does). Foundation does are spread
    # uniformly over ages 24..60 months (a purchased flock is mixed-age); this
    # avoids an artificial mass max-age cull when a synchronized cohort would
    # otherwise cross max_doe_age_months together.
    doe_ages = [0.0] * (cull.max_doe_age_months + 1)

    # --- parity structure (reproduction.parity_multipliers) ----------------
    # The doe pools are not parity-partitioned, but the parallel doe-age
    # ledger is: weighting the parity table over that ledger applies the
    # maiden/late-parity structure as the cohort-expected multiplier, exactly
    # how every other rate in this float-cohort engine is applied. Parity of a
    # doe aged a: 1 + (a - afb) // cycle (a maiden doe is parity 1; the last
    # table entry extends to every later parity).
    parity_litter_table = r.parity_multipliers.litter_size
    parity_conception_table = r.parity_multipliers.conception_rate
    kidding_cycle_months = max(
        1, r.gestation_months + r.lactation_months + r.months_open_before_breeding
    )

    def _parity_weighted(table: list[float]) -> float:
        total = sum(doe_ages)
        if total <= 0.0:
            return 1.0
        last = len(table) - 1
        weighted = 0.0
        for age, count in enumerate(doe_ages):
            if count <= 0.0:
                continue
            index = min(max(0, (age - afb) // kidding_cycle_months), last)
            weighted += count * table[index]
        return weighted / total

    # Breeding-livestock asset account: surviving acquisition-cost vintages of
    # does/bucks bought during the run, depreciated straight-line over
    # costs.breeding_stock_useful_life_months. Foundation stock stays in the
    # month-0 project cost as before; only in-run purchases capitalize.
    breeding_vintages: list[_BreedingVintage] = []
    breeding_life = costs.breeding_stock_useful_life_months
    breeding_depreciation = [0.0] * a.meta.horizon_months
    breeding_disposal_cost = [0.0] * a.meta.horizon_months

    def _capitalize(month: int, kind: str, cost: float) -> None:
        if cost <= 0.0:
            return
        if kind == "doe":
            age_ceiling = max(cull.max_doe_age_months - 12, 0)
            low = min(a.herd.foundation_doe_age_min_months, age_ceiling)
            high = max(low, min(a.herd.foundation_doe_age_max_months, age_ceiling))
            ages = [0.0] * len(doe_ages)
            for age in range(low, high + 1):
                ages[age] = cost / (high - low + 1)
        else:
            ages = [cost]
        breeding_vintages.append(_BreedingVintage(month, kind, ages))

    def _dispose_fraction(kind: str, fraction: float, *, before_month: int | None = None) -> None:
        for vintage in breeding_vintages:
            if vintage.kind == kind and (before_month is None or vintage.month < before_month):
                breeding_disposal_cost[month - 1] += vintage.remove_fraction(
                    fraction, month, breeding_life
                )

    def _add_purchased_does(count: float) -> None:
        """Spread bought-in adult does over the mixed-age range, like foundation stock.

        A purchased doe is a proven adult, not a maiden that has just cleared
        the grower chain. Writing her to ``doe_ages[afb]`` gave every scheduled
        purchase the full ``max_doe_age_months - afb`` of breeding life ahead
        of it — five years at the defaults — and made a restocking event look far
        more productive than buying real animals is.
        """
        if count <= 0.0:
            return
        age_ceiling = max(cull.max_doe_age_months - 12, 0)
        span_lo = min(a.herd.foundation_doe_age_min_months, age_ceiling)
        span_hi = max(span_lo, min(a.herd.foundation_doe_age_max_months, age_ceiling))
        # Defense past the schema floor: never spread over an empty range.
        slots = list(range(span_lo, span_hi + 1)) or [span_lo]
        per_slot = count / len(slots)
        for age in slots:
            doe_ages[age] += per_slot

    _add_purchased_does(float(a.herd.does))
    bucks = float(a.herd.bucks)

    def _physical_head() -> float:
        """Heads physically present at the current intra-month boundary.

        ``_MonthRecord.total_herd`` is an end-of-month balance after mortality,
        culling and sales.  Capacity has to cover animals while they are still
        present, including ordered start-of-month events, newborns and sires
        procured before service.
        """
        return (
            sum(f_kid)
            + sum(m_kid)
            + sum(f_weaner)
            + sum(m_weaner)
            + sum(f_grower)
            + sum(m_grower)
            + f_boundary_grower
            + m_boundary_grower
            + sum(held_males.values())
            + sum(svc)
            + sum(open_waiting)
            + sum(settling)
            + sum(preg)
            + sum(lact)
            + bucks
        )

    physical_peak_head = _physical_head()

    # Same annual -> monthly compounding converter as the mortality classes:
    # twelve months of it remove exactly doe_cull_rate_annual of the pool.
    monthly_cull_rate = monthly_mortality_rate(cull.doe_cull_rate_annual)

    start_month = int(a.meta.start_year_month.split("-")[1])
    # Derived from the placement index, never from the class bounds: a grower
    # chain covering ages 6..L-1 is filled at index len//2, i.e. age
    # 6 + (L-6)//2. Computing the valuation age as (6+L-1)//2 instead put it a
    # month lower for every even-length chain — which includes both schema
    # defaults — so opening and event-purchased growers were charged for a
    # lighter animal than the one the engine actually stocked.
    f_grower_mid_age = 6 + (afb - 6) // 2
    m_grower_mid_age = 6 + (sale_age - 6) // 2

    def _calendar_month_of(simulation_month: int) -> int:
        return (start_month - 1 + (simulation_month - 1)) % 12 + 1

    # Whether the Bakrid uplift is active in each simulation month, by the
    # same rule meat_price_for_month applies (market.is_festival_month), read
    # once for the horizon plus the hold rule's 12-month look-ahead (Monte
    # Carlo and the break-even search run this loop thousands of times).
    festival_flags = [
        is_festival_month(
            sales,
            simulation_month=simulation_month,
            calendar_month=_calendar_month_of(simulation_month),
        )
        for simulation_month in range(a.meta.horizon_months + 13)
    ]

    def _is_festival_month(simulation_month: int) -> bool:
        return festival_flags[simulation_month]

    def _months_until_next_festival(from_month: int) -> int:
        """1-based months from ``from_month`` to the next festival month, or a
        large sentinel when none is near (used by the hold-for-festival rule)."""
        for delta in range(0, 13):
            if _is_festival_month(from_month + delta):
                return delta
        return 10**9

    records: list[_MonthRecord] = []
    fodder_stock_kg_dm = feed.initial_fodder_stock_kg_dm

    # Scheduled herd events grouped by simulation month (schema guarantees
    # month <= horizon).
    events_by_month: dict[int, list[HerdEventAssumptions]] = {}
    for event in a.events:
        events_by_month.setdefault(event.month, []).append(event)

    # Unconditional binding for _cull_does's nonlocal accumulators (the loop
    # resets them monthly; the declaration needs a definite enclosing-scope
    # binding at definition time).
    culls_head = cull_revenue = festival_head = 0.0

    def _cull_does(
        count: float, cull_price: float, *, age_exit: bool = False, festival: bool = False
    ) -> None:
        """Remove ``count`` breeding does, proportionally across the doe state
        pools. The parallel ``doe_ages`` ledger is NOT touched: every caller
        owns its own age accounting (the max-age caller has already shifted
        the overflow cohort out, the rate-cull caller scales the ledger by the
        same factor it passed in) — scaling here as well double-deflated the
        ledger by (P-X)*X/P on every max-age cull and under-culled later waves.

        The animals leave now and cull head/revenue book this month.
        ``cull_price`` is the month's cull-doe sale price (the Bakrid uplift
        included when it applies to cull does); ``festival`` counts the culled
        head as sold at the festival price.
        """
        nonlocal svc, open_waiting, settling, preg, lact
        nonlocal culls_head, cull_revenue, festival_head
        if count <= 0.0:
            return
        pool_total = sum(svc) + sum(open_waiting) + sum(settling) + sum(preg) + sum(lact)
        if pool_total <= 0.0:
            return
        # Never remove (or book) more head than the pools actually hold: a
        # stale age ledger could otherwise ask for a larger cull than the
        # live pool, wiping the pools while crediting phantom head.
        count = min(count, pool_total)
        factor = max(0.0, 1.0 - count / pool_total)
        if not age_exit:
            _dispose_fraction("doe", 1.0 - factor)
        svc = _scale(svc, factor)
        open_waiting = _scale(open_waiting, factor)
        settling = _scale(settling, factor)
        preg = _scale(preg, factor)
        lact = _scale(lact, factor)
        culls_head += count
        cull_revenue += count * cull_price * doe_w
        if festival:
            festival_head += count

    # Bound before the month loop sets them at the start of every month: the
    # pricing helpers below read the current month's festival flag and prices.
    festival_month = False
    meat_price = base_price = 0.0

    def _young_qualifies(age: int, *, male: bool) -> bool:
        """Whether a young animal aged ``age`` in this month takes the festival
        price: a festival month, and old enough and within the scope for a
        Qurbani buyer (market.festival_price_applies, planning-02)."""
        return festival_month and festival_price_applies(sales, male=male, age_months=age)

    def _young_price(age: int, *, male: bool) -> float:
        """₹/kg live weight for a young animal aged ``age`` sold or bought this
        month: the festival-inclusive price when the uplift applies to it, the
        month's base price otherwise (the same number outside festivals)."""
        return meat_price if _young_qualifies(age, male=male) else base_price

    def _pool_draw_terms(
        pool: list[float], base_age: int, fallback_age: int, *, male: bool
    ) -> tuple[float, float]:
        """₹ per head, and the share of head that qualify for the festival
        price, of a proportional draw from an age pool (``pool[i]`` holds the
        head aged ``base_age + i``; ``_draw`` takes every slot pro rata).

        Outside a festival month this is the pool's average weight at the one
        base price, exactly the pre-planning-02 arithmetic. In a festival month
        each slot is priced by ``_young_price``, so a pool that spans the
        Qurbani age is paid the uplift only on its qualifying slots. An empty
        pool has no composition and is quoted at ``fallback_age``."""
        adult_w = buck_w if male else doe_w
        if not festival_month:
            return (
                _pool_avg_weight(pool, base_age, g, adult_w, fallback_age, male=male) * base_price,
                0.0,
            )
        weight_fn = male_weight_at_age if male else weight_at_age
        total = sum(pool)
        if total <= 0.0:
            return (
                weight_fn(fallback_age, g, adult_w) * _young_price(fallback_age, male=male),
                1.0 if _young_qualifies(fallback_age, male=male) else 0.0,
            )
        festival_kg = base_kg = festival_heads = 0.0
        for offset, count in enumerate(pool):
            kg = count * weight_fn(base_age + offset, g, adult_w)
            if _young_qualifies(base_age + offset, male=male):
                festival_kg += kg
                festival_heads += count
            else:
                base_kg += kg
        return (
            festival_kg / total * meat_price + base_kg / total * base_price,
            festival_heads / total,
        )

    for month in range(1, a.meta.horizon_months + 1):
        shock_index = month - 1
        calendar_month = (start_month - 1 + (month - 1)) % 12 + 1
        births = deaths = 0.0
        sales_head = sales_revenue = 0.0
        culls_head = cull_revenue = 0.0
        # Head sold this month that qualify for the festival price (planning-02).
        festival_head = 0.0
        purchases_head = purchase_cost = 0.0
        breeding_capex_month = 0.0
        event_log: list[str] = []
        event_fills: list[EventFill] = []
        # Settling does age forward *before* this month's purchases land, so a
        # doe bought in month N with a 1-month settle first accepts service in
        # month N+1 — never the month she arrived.
        if settling:
            settling_out = settling[-1]
            settling = [0.0, *settling[:-1]]
            svc[0] += settling_out
        # Bucks bought via a scheduled event this month, tracked separately so
        # the rotation cull below (step 6) can spare them — see that step.
        bucks_purchased_this_month = 0.0
        # Calendar seasonality, nominal escalation, explicit lunar-festival
        # months and Monte Carlo market shocks all meet in one auditable price.
        # In a festival month it carries the Bakrid uplift, which is paid only
        # for the animals it applies to (_young_price); every other sale that
        # month takes the base price. Outside festival months the two are the
        # same number (planning-02).
        festival_month = _is_festival_month(month)
        meat_price = meat_price_for_month(
            sales,
            simulation_month=month,
            calendar_month=calendar_month,
            shock_multiplier=shocks.meat_price[shock_index],
        )
        base_price = (
            meat_price_for_month(
                sales,
                simulation_month=month,
                calendar_month=calendar_month,
                shock_multiplier=shocks.meat_price[shock_index],
                apply_festival=False,
            )
            if festival_month
            else meat_price
        )
        livestock_growth = other_revenue_growth(sales, month)
        # Cull prices ride the same market risk as meat prices: a crash that
        # only marked down finished stock left spent animals unrealistically
        # insulated (cull realizations are a material revenue line).
        meat_market_shock = shocks.meat_price[shock_index]
        cull_doe_price = sales.cull_doe_price_per_kg * livestock_growth * meat_market_shock
        cull_buck_price = sales.cull_buck_price_per_kg * livestock_growth * meat_market_shock
        # A spent buck is an adult male a Qurbani buyer takes: sold in a
        # festival month he gets the cull price plus the Bakrid uplift. A cull
        # doe does only under the 'all' scope (planning-02).
        cull_buck_festival = festival_month and festival_price_applies(
            sales, male=True, age_months=None
        )
        cull_doe_festival = festival_month and festival_price_applies(
            sales, male=False, age_months=None
        )
        if cull_buck_festival:
            cull_buck_price *= 1.0 + sales.eid_price_uplift
        if cull_doe_festival:
            cull_doe_price *= 1.0 + sales.eid_price_uplift
        doe_purchase_price = a.herd.doe_purchase_price * livestock_growth
        buck_purchase_price = a.herd.buck_purchase_price * livestock_growth

        # Shock multipliers operate on biological rates and are clamped below
        # one before conversion to monthly survival rates. Kid and weaner
        # rates are whole-phase (3-month class) fractions: the phase converter
        # makes a documented 10% pre-weaning loss remove 10% of the crop,
        # where the annual converter realized only 2.6%.
        kid_mortality_shock = shocks.kid_mortality[shock_index]
        adult_mortality_shock = shocks.adult_mortality[shock_index]
        s_kid = 1.0 - phase_monthly_mortality_rate(
            min(0.999999, mort.kid_pre_weaning * kid_mortality_shock), 3
        )
        s_weaner = 1.0 - phase_monthly_mortality_rate(
            min(0.999999, mort.kid_post_weaning * kid_mortality_shock), 3
        )
        s_grower = 1.0 - monthly_mortality_rate(min(0.999999, mort.grower * adult_mortality_shock))
        s_adult = 1.0 - monthly_mortality_rate(min(0.999999, mort.adult * adult_mortality_shock))

        # --- 0. scheduled herd events (user-programmed purchases/sales) -----
        # Applied at the start of the month, before aging/breeding/mortality,
        # so purchased animals face this month's mortality like newborns do.
        # Purchases are opex (never project cost); adult sales are booked as
        # culls, young-stock sales as meat sales.
        for event in events_by_month.get(month, ()):
            label = nouns.event_label(event.animal_class)
            if event.kind == "purchase":
                n = event.count
                if event.animal_class == "doe":
                    # A bought-in doe settles before her first service; she
                    # eats, ages and faces mortality like any adult from day
                    # one, but cannot conceive while settling.
                    if settling:
                        settling[0] += n
                    else:
                        svc[0] += n
                    _add_purchased_does(n)
                    default_price = doe_purchase_price
                elif event.animal_class == "buck":
                    bucks += n
                    bucks_purchased_this_month += n
                    default_price = buck_purchase_price
                # Young stock is valued at its live weight and the price an
                # animal of its age and sex sells at this month: in a festival
                # month the festival price only when the Bakrid uplift applies
                # to it (planning-02), the base price otherwise.
                elif event.animal_class == "female_kid":
                    age = event.age_months if event.age_months is not None else 1
                    f_kid[age] += n  # mid-class (age 1) unless an arrival age is given
                    default_price = weight_at_age(age, g, doe_w) * _young_price(age, male=False)
                elif event.animal_class == "male_kid":
                    age = event.age_months if event.age_months is not None else 1
                    m_kid[age] += n
                    default_price = male_weight_at_age(age, g, buck_w) * _young_price(
                        age, male=True
                    )
                elif event.animal_class == "female_weaner":
                    age = event.age_months if event.age_months is not None else 4
                    f_weaner[age - 3] += n  # mid-class (age 4) unless an arrival age is given
                    default_price = weight_at_age(age, g, doe_w) * _young_price(age, male=False)
                elif event.animal_class == "male_weaner":
                    age = event.age_months if event.age_months is not None else 4
                    m_weaner[age - 3] += n
                    default_price = male_weight_at_age(age, g, buck_w) * _young_price(
                        age, male=True
                    )
                elif event.animal_class == "female_grower":
                    if f_grower:
                        age = event.age_months if event.age_months is not None else f_grower_mid_age
                        default_price = weight_at_age(age, g, doe_w) * _young_price(age, male=False)
                        f_grower[age - 6] += n  # mid-class unless an arrival age is given
                    else:
                        # afb == 6: keep the animal at the graduation boundary.
                        # She must still pass through the configured retention
                        # fraction and breeding-doe cap, exactly like the
                        # one-slot afb == 7 chain.
                        default_price = weight_at_age(afb, g, doe_w) * _young_price(afb, male=False)
                        f_boundary_grower += n
                else:  # male_grower
                    if m_grower:
                        age = event.age_months if event.age_months is not None else m_grower_mid_age
                        default_price = male_weight_at_age(age, g, buck_w) * _young_price(
                            age, male=True
                        )
                        m_grower[age - 6] += n  # mid-class unless an arrival age is given
                    else:
                        # sale_age == 6: this is market-ready stock. Keep it at
                        # the explicit graduation boundary so a later ordered
                        # grower sale can address it; otherwise normal
                        # graduation sells it this month. Value both sides at
                        # the same sale-age weight.
                        default_price = male_weight_at_age(sale_age, g, buck_w) * _young_price(
                            sale_age, male=True
                        )
                        m_boundary_grower += n
                price = event.price_per_head if event.price_per_head is not None else default_price
                purchases_head += n
                # Breeding animals capitalize on the asset account (cash in
                # the purchase month, P&L via depreciation); young stock is
                # trading inventory and stays an operating cost.
                if event.animal_class in _EVENT_ADULT_CLASSES:
                    breeding_capex_month += n * price
                    _capitalize(month, event.animal_class, n * price)
                else:
                    purchase_cost += n * price
                event_fills.append(
                    EventFill(
                        month=month,
                        kind="purchase",
                        animal_class=event.animal_class,
                        requested=n,
                        filled=n,
                        shortfall=0.0,
                        price_per_head=price,
                        revenue=n * price,
                    )
                )
                event_log.append(
                    f"Purchased {n:g} {label} at ₹{price:,.0f}/head (₹{n * price:,.0f})"
                )
            else:  # sale
                requested = event.count
                # Head of this sale that qualify for the festival price (old
                # enough, within the scope), whatever price the event states.
                qualifying = 0.0
                if event.animal_class == "doe":
                    available = sum(svc) + sum(open_waiting) + sum(settling) + sum(preg) + sum(lact)
                    take = min(requested, available)
                    if take > 0.0:
                        factor = 1.0 - take / available
                        _dispose_fraction("doe", take / available)
                        svc = _scale(svc, factor)
                        open_waiting = _scale(open_waiting, factor)
                        settling = _scale(settling, factor)
                        preg = _scale(preg, factor)
                        lact = _scale(lact, factor)
                        doe_ages = _scale(doe_ages, factor)
                    default_price = cull_doe_price * doe_w
                    qualifying = take if cull_doe_festival else 0.0
                elif event.animal_class == "buck":
                    take = min(requested, bucks)
                    if bucks > 0.0:
                        _dispose_fraction("buck", take / bucks)
                        bucks_purchased_this_month *= 1.0 - take / bucks
                    bucks -= take
                    default_price = cull_buck_price * buck_w
                    qualifying = take if cull_buck_festival else 0.0
                elif event.animal_class == "female_kid":
                    default_price, share = _pool_draw_terms(f_kid, 0, 1, male=False)
                    take = _draw(f_kid, requested)
                    qualifying = take * share
                elif event.animal_class == "male_kid":
                    default_price, share = _pool_draw_terms(m_kid, 0, 1, male=True)
                    take = _draw(m_kid, requested)
                    qualifying = take * share
                elif event.animal_class == "female_weaner":
                    default_price, share = _pool_draw_terms(f_weaner, 3, 4, male=False)
                    take = _draw(f_weaner, requested)
                    qualifying = take * share
                elif event.animal_class == "male_weaner":
                    default_price, share = _pool_draw_terms(m_weaner, 3, 4, male=True)
                    take = _draw(m_weaner, requested)
                    qualifying = take * share
                elif event.animal_class == "female_grower":
                    # Empty-chain boundary stock (afb == 6) stands at the graduation boundary, so
                    # the no-composition fallback must price it at the graduation weight — the same
                    # weight the purchase path above and month-1 graduation apply — never at a
                    # mid-class placement age.
                    default_price, share = _pool_draw_terms(
                        f_grower, 6, f_grower_mid_age if f_grower else afb, male=False
                    )
                    if f_grower:
                        take = _draw(f_grower, requested)
                    else:
                        take = min(requested, f_boundary_grower)
                        f_boundary_grower -= take
                    qualifying = take * share
                elif festival_month:  # male_grower, in a festival month
                    # The festival holding pen exists to be sold at the
                    # festival: an ordered grower sale this month (a Planner
                    # Bakrid target) takes it FIRST, then the chain (and the
                    # boundary stock when the chain is empty). The pen is
                    # priced at the ages it reaches this month, exactly as the
                    # step-1 festival sale below prices the rest of it, so an
                    # order for the pen books what the festival sale would
                    # have (planning-02); the younger chain is priced per age.
                    take = value = 0.0
                    if held_males:
                        held_total = sum(held_males.values())
                        held_take = min(requested, held_total)
                        if held_take > 0.0:
                            festival_kg = base_kg = festival_heads = 0.0
                            for age, count in held_males.items():
                                kg = count * male_weight_at_age(age + 1, g, buck_w)
                                if _young_qualifies(age + 1, male=True):
                                    festival_kg += kg
                                    festival_heads += count
                                else:
                                    base_kg += kg
                            value += held_take * (
                                festival_kg / held_total * meat_price
                                + base_kg / held_total * base_price
                            )
                            qualifying += held_take * festival_heads / held_total
                            held_factor = 1.0 - held_take / held_total
                            held_males = {
                                age: count * held_factor for age, count in held_males.items()
                            }
                            take += held_take
                    # Same graduation-boundary fallback for the sale_age == 6 empty chain.
                    chain_price, share = _pool_draw_terms(
                        m_grower, 6, m_grower_mid_age if m_grower else sale_age, male=True
                    )
                    if take < requested:
                        if m_grower:
                            chain_take = _draw(m_grower, requested - take)
                        else:
                            chain_take = min(requested - take, m_boundary_grower)
                            m_boundary_grower -= chain_take
                        value += chain_take * chain_price
                        qualifying += chain_take * share
                        take += chain_take
                    default_price = value / take if take > 0.0 else chain_price
                else:  # male_grower
                    # Same graduation-boundary fallback for the sale_age == 6 empty chain.
                    avg_kg = _pool_avg_weight(
                        m_grower,
                        6,
                        g,
                        buck_w,
                        m_grower_mid_age if m_grower else sale_age,
                        male=True,
                    )
                    if m_grower:
                        take = _draw(m_grower, requested)
                    else:
                        take = min(requested, m_boundary_grower)
                        m_boundary_grower -= take
                    # Held-for-festival males are the same class of animal: an
                    # ordered grower sale outside the festival month draws
                    # them after the chain (and after the boundary stock when
                    # the chain is empty — a sale_age of 6 leaves the chain
                    # empty but the holding pen full), keeping them for the
                    # festival while younger stock can fill the order.
                    extra = 0.0
                    held_avg_kg = 0.0
                    if take < requested and held_males:
                        remaining = requested - take
                        held_total = sum(held_males.values())
                        extra = min(remaining, held_total)
                        if extra > 0.0:
                            # The draw is pro-rata across the pen's ages, so
                            # the heads that leave carry the pen's
                            # head-weighted average weight — the same per-age
                            # pricing the festival-month liquidation applies
                            # in step 1 below, at the ages the pen started the
                            # month with (step-0 events run before the
                            # month's ageing, like the chain draws above).
                            held_avg_kg = (
                                sum(
                                    count * male_weight_at_age(age, g, buck_w)
                                    for age, count in held_males.items()
                                )
                                / held_total
                            )
                            held_factor = 1.0 - extra / held_total
                            held_males = {
                                age: count * held_factor for age, count in held_males.items()
                            }
                            take += extra
                    # Price what actually changed hands: the chain/boundary
                    # draw at the chain-average weight, the held draw at the
                    # holding pen's own (older, heavier) average. Pricing the
                    # whole fill at the chain average under-booked an all-held
                    # draw by the full age gap — ~21% in the audit repro,
                    # where a mid-chain 21 kg figure priced age-9 heads that
                    # truly weighed ~26 kg. Outside a festival month the base
                    # price is the month's only price.
                    if extra > 0.0:
                        default_price = (
                            ((take - extra) * avg_kg + extra * held_avg_kg) / take * base_price
                        )
                    else:
                        default_price = avg_kg * base_price
                price = event.price_per_head if event.price_per_head is not None else default_price
                revenue = take * price
                festival_head += qualifying
                if event.animal_class in _EVENT_ADULT_CLASSES:
                    culls_head += take
                    cull_revenue += revenue
                else:
                    sales_head += take
                    sales_revenue += revenue
                event_fills.append(
                    EventFill(
                        month=month,
                        kind="sale",
                        animal_class=event.animal_class,
                        requested=requested,
                        filled=take,
                        shortfall=max(0.0, requested - take),
                        price_per_head=price,
                        revenue=revenue,
                    )
                )
                note = f"Sold {take:g} {label} at ₹{price:,.0f}/head (₹{revenue:,.0f})"
                if take < requested:
                    note += f" — only {take:g} of {requested:g} available"
                event_log.append(note)

            # Events are ordered.  Capture every boundary so a purchase followed
            # by a same-month sale still funds the places occupied between them.
            physical_peak_head = max(physical_peak_head, _physical_head())

        # --- 1. young-stock aging and graduations ---------------------------
        # Held cohorts age with the month first; outside the festival month
        # they eat and risk death like any grower (mortality is applied in
        # step 5 alongside the grower pools, the ration in step 7).
        held_males = {age + 1: count for age, count in held_males.items()}
        # Festival month: everything held for the festival is sold now, at the
        # age each cohort has reached THIS month and the festival-inclusive
        # price: the same "age with the month, then sell" rule the grower
        # chain's graduation below uses. Selling before ageing (pre-3.6.0)
        # credited a d-month hold only d-1 months of growth for d months of
        # grower ration, so a one-month hold looked like feed for nothing
        # (planning-04). The hold rule below keeps only males who reach the
        # Qurbani age by the festival, so the pen takes the festival price;
        # a cohort that does not qualify is priced at the base price
        # (_young_price, planning-02). Step-0 ordered sales keep the
        # start-of-month convention outside the festival month; in it they
        # take the pen first at these same ages and prices.
        if held_males and festival_month:
            for age, count in held_males.items():
                sales_head += count
                sales_revenue += (
                    count * male_weight_at_age(age, g, buck_w) * _young_price(age, male=True)
                )
                if _young_qualifies(age, male=True):
                    festival_head += count
            held_males = {}

        f_kid_out = f_kid[2]
        f_kid = [0.0, f_kid[0], f_kid[1]]
        f_wea_out = f_weaner[2]
        f_weaner = [f_kid_out, f_weaner[0], f_weaner[1]]
        if f_grower:
            f_gro_out = f_grower[-1]
            f_grower = [f_wea_out, *f_grower[:-1]]
        else:
            f_gro_out = f_wea_out + f_boundary_grower
            f_boundary_grower = 0.0

        m_kid_out = m_kid[2]
        m_kid = [0.0, m_kid[0], m_kid[1]]
        m_wea_out = m_weaner[2]
        m_weaner = [m_kid_out, m_weaner[0], m_weaner[1]]
        if m_grower:
            m_gro_out = m_grower[-1]
            m_grower = [m_wea_out, *m_grower[:-1]]
        else:
            m_gro_out = m_wea_out + m_boundary_grower
            m_boundary_grower = 0.0

        # Breeding-age females: retained fraction joins the doe pool (subject to
        # the cap), the surplus is sold as meat at the first-breeding-age weight.
        # Settling does are deliberately outside ``does_before``: like every
        # event purchase they bypass the retention cap when they land, and the
        # cap re-asserts itself at the next graduation.
        does_before = sum(svc) + sum(open_waiting) + sum(preg) + sum(lact)
        retained = f_gro_out * a.herd.female_retention_fraction
        if a.herd.max_breeding_does > 0:
            retained = min(retained, max(0.0, a.herd.max_breeding_does - does_before))
        f_surplus_sold = f_gro_out - retained
        svc[0] += retained
        doe_ages[afb] += retained
        if f_surplus_sold > 0.0:
            sales_head += f_surplus_sold
            sales_revenue += (
                f_surplus_sold * weight_at_age(afb, g, doe_w) * _young_price(afb, male=False)
            )
            if _young_qualifies(afb, male=False):
                festival_head += f_surplus_sold

        # Males exit the grower chain at sale age. With festival holding on,
        # a male finishing within the hold window of a festival month is held
        # (growing, eating, mortal) and sold in the festival month instead —
        # Telangana herds are managed to finish into Bakrid — but only if he
        # will be old enough for a Qurbani buyer by then: his age in the
        # festival month is sale_age + the months to it (planning-02). A male
        # who cannot reach festival_min_age_months by the festival sells now,
        # at the base price, instead of eating 1-2 extra months of feed for a
        # premium no buyer pays for him.
        if m_gro_out > 0.0:
            months_to_festival = _months_until_next_festival(month)
            if (
                sales.festival_hold_months > 0
                and not festival_month
                and 1 <= months_to_festival <= sales.festival_hold_months
                and festival_price_applies(
                    sales, male=True, age_months=sale_age + months_to_festival
                )
            ):
                held_males[sale_age] = held_males.get(sale_age, 0.0) + m_gro_out
            else:
                sales_head += m_gro_out
                sales_revenue += (
                    m_gro_out
                    * male_weight_at_age(sale_age, g, buck_w)
                    * _young_price(sale_age, male=True)
                )
                if _young_qualifies(sale_age, male=True):
                    festival_head += m_gro_out

        # --- 2. lactation progression; open does become ready again ---------
        lact_out = lact[-1]
        lact = [0.0, *lact[:-1]]
        if open_waiting:
            waiting_out = open_waiting[-1]
            open_waiting = [lact_out, *open_waiting[:-1]]
            svc[0] += waiting_out
        else:
            svc[0] += lact_out

        # --- 3. pregnancy progression and kidding ---------------------------
        kidding_does = preg[-1]
        preg = [0.0, *preg[:-1]]
        if kidding_does > 0.0:
            # Species biology, matching the ops write path's litter caps
            # (services.kidding → SpeciesProfile.max_litter_size): Osmanabadi
            # goats litter up to quadruplets. The projection must never
            # accept litters the farm's own recording would reject, so the
            # cap reads the same profile constant rather than a copy.
            max_litter = float(GOAT_PROFILE.max_litter_size)
            effective_litter_size = min(
                max_litter,
                r.litter_size
                * shocks.litter_size[shock_index]
                # Parity structure: the kidding herd's age-weighted litter
                # multiplier (maiden does ~0.85 of mature, late-parity decline
                # — see ParityMultipliers). An all-ones table is a no-op.
                * _parity_weighted(parity_litter_table),
            )
            born = kidding_does * effective_litter_size * (1.0 - r.stillbirth_rate)
            births += born
            f_born = born * r.sex_ratio_female
            f_kid[0] += f_born
            m_kid[0] += born - f_born
            lact[0] += kidding_does

        # --- 4. breeding of ready open does ---------------------------------
        # Automatic sire procurement is a pre-service policy. Buying the needed
        # bucks after breeding made an under-supplied flock lose a full cycle
        # even though the same month's accounts said replacement sires arrived.
        # The headcount carries a deliberate one-month-early conservative
        # bias: it spans the standing doe herd, not just the does conceiving
        # this month, so a sire lands no later than — and often a month or a
        # full cycle before — his first true service month (a settling doe
        # joins the count the month she graduates, via the month-start shift
        # at the top of the loop). The rotation restaff in step 6 applies the
        # same bias and goes one further, counting settling does outright.
        does_now = sum(svc) + sum(open_waiting) + sum(preg) + sum(lact)
        needed_bucks = _ceil_head_ratio(does_now, cull.buck_doe_ratio) if does_now > 0.0 else 0
        if a.herd.auto_purchase_bucks and bucks < needed_bucks:
            buy = needed_bucks - bucks
            purchases_head += buy
            breeding_capex_month += buy * buck_purchase_price
            _capitalize(month, "buck", buy * buck_purchase_price)
            bucks += buy
            bucks_purchased_this_month += buy

        # One buck can serve only the configured number of ready does. This
        # turns the buck:doe ratio into a biological constraint rather than a
        # purchase-policy annotation. Service capacity is shared
        # proportionally across the failed-service buckets; each bucket
        # conceives at the parity-weighted rate.
        ready_total = sum(svc)
        # Pre-service breeding-pool size, for proportional doe-age-ledger scaling when repeat
        # breeders are culled below. The denominator must span every live doe (lactating does
        # included — they rejoin the service pool after weaning): omitting sum(lact) over-deflated
        # the age ledger on every repeat-breeder cull and under-fired ~4% of max-age culls at
        # defaults.
        breeding_pool_before = (
            ready_total + sum(open_waiting) + sum(settling) + sum(preg) + sum(lact)
        )
        service_capacity = bucks * cull.buck_doe_ratio
        served_total = min(ready_total, service_capacity)
        base_conception = min(
            1.0,
            r.conception_rate
            * shocks.conception[shock_index]
            # Parity structure on the service side: maiden does conceive below
            # the mature rate; the multiplier is weighted over the doe-age
            # ledger exactly like the litter multiplier above.
            * _parity_weighted(parity_conception_table),
        )
        new_svc = [0.0] * n_service_buckets
        conceived = 0.0
        repeat_culls = 0.0
        if served_total > 0.0 and ready_total > 0.0:
            service_share = served_total / ready_total
            for bucket, count in enumerate(svc):
                if count <= 0.0:
                    continue
                served = count * service_share
                unserved = count - served
                bucket_conceived = served * base_conception
                failed = served - bucket_conceived
                conceived += bucket_conceived
                if bucket + 1 < n_service_buckets:
                    new_svc[bucket + 1] += failed
                elif r.max_services_before_cull > 0:
                    # Failed the final permitted service: repeat breeder.
                    repeat_culls += failed
                else:
                    new_svc[bucket] += failed
                # Does the battery could not serve stay ready in their bucket:
                # an unserved doe neither conceived, nor failed a service, nor
                # was culled — silently dropping her broke the mass-balance
                # identity for every undersupplied sire battery.
                new_svc[bucket] += unserved
        else:
            # Nobody was served (zero service capacity): the pool stands as is.
            new_svc = svc
        svc = new_svc
        if conceived > 0.0:
            preg[0] += conceived
        if repeat_culls > 0.0:
            # Repeat breeders already left the service buckets in this step;
            # only book the cull. Calling _cull_does here would remove them
            # from the waiting/pregnant pools a second time — a monthly head
            # leak that hollowed out gestation and collapsed kiddings. The
            # parallel doe_ages ledger must lose them too: leaving the age
            # cohorts untouched inflated the ledger so later max-age overflows
            # exceeded the live pool and wiped it via _cull_does's clamp.
            breeding_total_before = breeding_pool_before
            if breeding_total_before > 0.0:
                _dispose_fraction("doe", repeat_culls / breeding_total_before)
                doe_ages = _scale(doe_ages, max(0.0, 1.0 - repeat_culls / breeding_total_before))
            culls_head += repeat_culls
            cull_revenue += repeat_culls * cull_doe_price * doe_w
            if cull_doe_festival:
                festival_head += repeat_culls

        # Births and pre-service sire purchases both happen before mortality.
        # The end-of-month row cannot reconstruct this physical high-water mark.
        physical_peak_head = max(physical_peak_head, _physical_head())

        # --- 5. mortality (all classes, including this month's newborns) -----
        pre = sum(f_kid) + sum(m_kid)
        f_kid, m_kid = _scale(f_kid, s_kid), _scale(m_kid, s_kid)
        deaths += pre - sum(f_kid) - sum(m_kid)

        pre = sum(f_weaner) + sum(m_weaner)
        f_weaner, m_weaner = _scale(f_weaner, s_weaner), _scale(m_weaner, s_weaner)
        deaths += pre - sum(f_weaner) - sum(m_weaner)

        pre = sum(f_grower) + sum(m_grower) + sum(held_males.values())
        f_grower, m_grower = _scale(f_grower, s_grower), _scale(m_grower, s_grower)
        held_males = {age: count * s_grower for age, count in held_males.items()}
        deaths += pre - sum(f_grower) - sum(m_grower) - sum(held_males.values())

        # Doe pools and the parallel doe_ages array represent the same animals,
        # so only the pools (+ settling does + bucks) enter the death count.
        pre = sum(svc) + sum(open_waiting) + sum(settling) + sum(preg) + sum(lact) + bucks
        svc = _scale(svc, s_adult)
        open_waiting = _scale(open_waiting, s_adult)
        settling = _scale(settling, s_adult)
        preg = _scale(preg, s_adult)
        lact = _scale(lact, s_adult)
        bucks *= s_adult
        bucks_purchased_this_month *= s_adult
        doe_ages = _scale(doe_ages, s_adult)
        remaining_does_after_mortality = (
            sum(svc) + sum(open_waiting) + sum(settling) + sum(preg) + sum(lact)
        )
        # Accepted expected-head floats can round to zero while their larger
        # acquisition basis survives. Extinction removes the remaining basis
        # before depreciation; otherwise the usual proportional loss applies.
        _dispose_fraction("doe", 1.0 if remaining_does_after_mortality == 0.0 else 1.0 - s_adult)
        _dispose_fraction("buck", 1.0 if bucks == 0.0 else 1.0 - s_adult)
        deaths += pre - (remaining_does_after_mortality + bucks)

        # --- 6. culling and buck management ---------------------------------
        # Max-age cull: does aging past max_doe_age_months leave the herd.
        overflow = doe_ages[-1]
        doe_ages = [0.0, *doe_ages[:-1]]
        for vintage in breeding_vintages:
            if vintage.kind == "doe":
                expired_cost = vintage.cost_by_age[-1]
                breeding_disposal_cost[month - 1] += expired_cost * max(
                    0.0, 1.0 - (month - vintage.month) / breeding_life
                )
                vintage.cost_by_age = [0.0, *vintage.cost_by_age[:-1]]
        if overflow > 0.0:
            _cull_does(overflow, cull_doe_price, age_exit=True, festival=cull_doe_festival)

        # Rate-based doe cull, applied from month 13 (foundation-year grace).
        # The annual fraction compounds monthly like every other annual rate in
        # the model (a plain rate/12 removed only 18.3% of the does for a
        # documented 20% policy, and 64.8% for a "cull everything" 1.0). The
        # doe-ages ledger scales by the same factor (the cull base and the
        # ledger describe the same animals).
        if month >= 13:
            does_now = sum(svc) + sum(open_waiting) + sum(settling) + sum(preg) + sum(lact)
            _cull_does(does_now * monthly_cull_rate, cull_doe_price, festival=cull_doe_festival)
            doe_ages = _scale(doe_ages, 1.0 - monthly_cull_rate)

        # Buck rotation: cull the standing sire battery, then re-staff per
        # ratio. Cull-then-restaff is one atomic policy — the wholesale cull
        # is only safe because the auto-purchase below rebuys sires the same
        # month. With auto_purchase_bucks disabled there is no automatic
        # replacement path (sires are the user's to manage via scheduled
        # events), and since conception is gated on ``bucks > 0`` (step 4),
        # firing the cull half alone would silently sterilize the projected
        # herd for the rest of the horizon. Skip the rotation instead and
        # keep the battery.
        # A buck bought via a scheduled event *this* month is fresh stock,
        # not a sire due for rotation — exclude it from the cull pool so the
        # user's explicit purchase isn't destroyed the same month it lands.
        if (
            a.herd.auto_purchase_bucks
            and bucks > 0.0
            and month % (cull.buck_rotation_years * 12) == 0
        ):
            cull_pool = max(0.0, bucks - bucks_purchased_this_month)
            _dispose_fraction("buck", 1.0, before_month=month)
            culls_head += cull_pool
            cull_revenue += cull_pool * cull_buck_price * buck_w
            if cull_buck_festival:
                festival_head += cull_pool
            bucks -= cull_pool
        # Restaff headcount: unlike the step-4 pre-service count above, this
        # one includes settling does even though they cannot be served until
        # they graduate — their sire is bought up to a month early. That is
        # the deliberate conservative bias of the rotation cull: the battery
        # is culled wholesale here, so a doe graduating next month must never
        # find it a buck short (an early buck costs one month of upkeep; a
        # late one costs a whole breeding cycle).
        does_now = sum(svc) + sum(open_waiting) + sum(settling) + sum(preg) + sum(lact)
        needed_bucks = _ceil_head_ratio(does_now, cull.buck_doe_ratio) if does_now > 0.0 else 0
        if a.herd.auto_purchase_bucks and bucks < needed_bucks:
            buy = needed_bucks - bucks
            purchases_head += buy
            breeding_capex_month += buy * buck_purchase_price
            _capitalize(month, "buck", buy * buck_purchase_price)
            bucks += buy

        physical_peak_head = max(physical_peak_head, _physical_head())

        breeding_depreciation[month - 1] = sum(
            sum(vintage.cost_by_age) / breeding_life
            for vintage in breeding_vintages
            if month - vintage.month < breeding_life
        )
        # Fully written-off vintages have no remaining account to track.
        breeding_vintages[:] = [
            vintage
            for vintage in breeding_vintages
            if month - vintage.month + 1 < breeding_life and sum(vintage.cost_by_age) > 0.0
        ]

        # --- 7. feed, opex and revenue accounting ---------------------------
        # Settling does are open does for every account: maintenance ration,
        # manure, insurance value and the head count. Only service is denied.
        open_total = sum(svc) + sum(open_waiting) + sum(settling)
        preg_total = sum(preg)
        lact_total = sum(lact)
        f_kid_total, m_kid_total = sum(f_kid), sum(m_kid)
        f_wea_total, m_wea_total = sum(f_weaner), sum(m_weaner)
        f_gro_total, m_gro_total = sum(f_grower), sum(m_grower)
        held_total = sum(held_males.values())
        total_herd = (
            f_kid_total
            + m_kid_total
            + f_wea_total
            + m_wea_total
            + f_gro_total
            + m_gro_total
            + held_total
            + open_total
            + preg_total
            + lact_total
            + bucks
        )

        feed_total = combine_feed(
            [
                *[
                    class_feed(
                        f_count,
                        weight_at_age(age, g, doe_w),
                        feed.dmi_kid_creep,
                        feed.concentrate_share_kid_creep,
                        feed,
                    )
                    for age, f_count in enumerate(f_kid)
                ],
                *[
                    class_feed(
                        m_count,
                        male_weight_at_age(age, g, buck_w),
                        feed.dmi_kid_creep,
                        feed.concentrate_share_kid_creep,
                        feed,
                    )
                    for age, m_count in enumerate(m_kid)
                ],
                *[
                    class_feed(
                        f_count,
                        weight_at_age(age, g, doe_w),
                        feed.dmi_weaner,
                        feed.concentrate_share_weaner,
                        feed,
                    )
                    for age, f_count in enumerate(f_weaner, start=3)
                ],
                *[
                    class_feed(
                        m_count,
                        male_weight_at_age(age, g, buck_w),
                        feed.dmi_weaner,
                        feed.concentrate_share_weaner,
                        feed,
                    )
                    for age, m_count in enumerate(m_weaner, start=3)
                ],
                *[
                    class_feed(
                        count,
                        weight_at_age(age, g, doe_w),
                        feed.dmi_grower,
                        feed.concentrate_share_grower,
                        feed,
                    )
                    for age, count in enumerate(f_grower, start=6)
                ],
                *[
                    class_feed(
                        count,
                        male_weight_at_age(age, g, buck_w),
                        feed.dmi_grower,
                        feed.concentrate_share_grower,
                        feed,
                    )
                    for age, count in enumerate(m_grower, start=6)
                ],
                class_feed(
                    open_total,
                    doe_w,
                    feed.dmi_doe_maintenance,
                    feed.concentrate_share_doe_maintenance,
                    feed,
                ),
                class_feed(
                    preg_total,
                    doe_w,
                    feed.dmi_doe_pregnant,
                    feed.concentrate_share_doe_pregnant,
                    feed,
                ),
                class_feed(
                    lact_total,
                    doe_w,
                    feed.dmi_doe_lactating,
                    feed.concentrate_share_doe_lactating,
                    feed,
                ),
                class_feed(bucks, buck_w, feed.dmi_buck, feed.concentrate_share_buck, feed),
                *[
                    # Held-for-festival males eat the grower ration while they
                    # finish into the festival month.
                    class_feed(
                        count,
                        male_weight_at_age(age, g, buck_w),
                        feed.dmi_grower,
                        feed.concentrate_share_grower,
                        feed,
                    )
                    for age, count in held_males.items()
                ],
            ]
        )

        # Physical fodder balance: opening stored DM loses quality, this month's
        # seasonally distributed production arrives, demand consumes home-grown
        # DM first, and only the real shortfall is purchased at market price.
        storage_loss_kg_dm = fodder_stock_kg_dm * feed.fodder_storage_loss_fraction_monthly
        usable_opening_stock = fodder_stock_kg_dm - storage_loss_kg_dm
        # Degenerate-input exception: a herd with ZERO dry-matter requirement (an empty farm — dm_kg
        # is the PRE-grazing total, so a fully-grazing herd still counts) grows nothing: no crop, so
        # no cultivation supply, no stock fill, no storage overflow and no "surplus" from a fodder
        # program that would exist for no one. With any animals at all the requirement is positive
        # and the acreage-has-a-downside rule below is untouched. Without this gate the empty run
        # cost nothing (08-L8's money fix) yet still reported stock/waste/surplus flows from a
        # default-acreage crop nothing was growing to sell or spoil.
        cultivated_supply_kg_dm = (
            cultivated_green_supply_kg_dm_for_month(
                feed,
                calendar_month,
                yield_multiplier=shocks.fodder_yield[shock_index],
            )
            if feed_total.dm_kg > 0.0
            else 0.0
        )
        available_homegrown_kg_dm = usable_opening_stock + cultivated_supply_kg_dm
        homegrown_green_kg_dm = min(feed_total.green_dm_kg, available_homegrown_kg_dm)
        purchased_green_kg_dm = max(0.0, feed_total.green_dm_kg - homegrown_green_kg_dm)
        unused_homegrown_kg_dm = max(0.0, available_homegrown_kg_dm - homegrown_green_kg_dm)
        fodder_stock_kg_dm = min(unused_homegrown_kg_dm, feed.fodder_storage_capacity_kg_dm)
        fodder_waste_kg_dm = storage_loss_kg_dm + max(
            0.0, unused_homegrown_kg_dm - feed.fodder_storage_capacity_kg_dm
        )
        # This month's own production balance. Including the opening carry-over
        # made the figure the running stock level rather than a surplus, so it
        # compounded every month and contradicted the field's documented
        # meaning; the carry-over is published separately as fodder_stock_kg_dm.
        fodder_surplus = cultivated_supply_kg_dm - feed_total.green_dm_kg
        homegrown_green_kg = homegrown_green_kg_dm / feed.green_dm_pct
        purchased_green_kg = purchased_green_kg_dm / feed.green_dm_pct
        cultivated_green_kg = cultivated_supply_kg_dm / feed.green_dm_pct
        home_green_price, purchased_green_price, dry_price, concentrate_price = (
            feed_prices_for_month(
                feed,
                simulation_month=month,
                calendar_month=calendar_month,
                shock_multiplier=shocks.feed_price[shock_index],
            )
        )
        # Home-grown fodder is charged on what is GROWN, not on what is eaten:
        # green_price_per_kg is a cultivation cost, and seed, irrigation and
        # labour are spent on the whole crop whether or not the herd gets to it.
        # Costing it per kg consumed made storage spoilage and every tonne above
        # storage capacity free, so adding acreage could never cost anything and
        # the acreage decision had no downside to weigh. The empty-herd case is
        # handled at the supply gate above (08-L8): nothing grown, nothing
        # charged.
        cultivation_cost = cultivated_green_kg * home_green_price
        feed_cost = (
            cultivation_cost
            + purchased_green_kg * purchased_green_price
            + feed_total.dry_kg * dry_price
            + feed_total.concentrate_kg * concentrate_price
        )

        # Surplus-milk side-line (meat mode): the lactating-doe pool sells a
        # flat daily surplus for its lactation window. No lactation curve, no
        # fat accounting — kids drink first, and the price escalates with the
        # livestock market like the other secondary revenue lines.
        milk_litres_month = (
            lact_total
            * sales.milk_sale_litres_per_doe_day
            * DAYS_PER_MONTH
            * (shocks.milk_yield[shock_index] if shocks.milk_yield else 1.0)
        )
        milk_revenue = (
            milk_litres_month
            * sales.milk_price_per_litre
            * livestock_growth
            * (shocks.milk_price[shock_index] if shocks.milk_price else 1.0)
        )
        # Water demand for the resource plan: per-class daily litres over the
        # month (see FeedAssumptions for the Deccan summer calibration).
        water_litres_month = (
            (f_kid_total + m_kid_total) * feed.water_litres_kid_per_day
            + (f_wea_total + m_wea_total) * feed.water_litres_weaner_per_day
            + (f_gro_total + m_gro_total + held_total) * feed.water_litres_grower_per_day
            + (open_total + preg_total) * feed.water_litres_doe_per_day
            + lact_total * feed.water_litres_lactating_doe_per_day
            + bucks * feed.water_litres_buck_per_day
        ) * DAYS_PER_MONTH
        # Manure and insurance cover every adult doe on the place.
        all_does_now = does_now
        manure_revenue = (
            (all_does_now + bucks)
            * sales.manure_income_per_adult_per_year
            * livestock_growth
            / 12.0
        )
        operating_cost_growth = (
            annual_growth_multiplier(costs.operating_cost_growth_rate_annual, month)
            * shocks.operating_cost[shock_index]
        )
        vet_cost = total_herd * costs.vet_per_animal_per_year / 12.0 * operating_cost_growth
        # Labour scales with ADULT breeding females, not standing head: the
        # cited TNAU/NABARD norm is one worker per ~50 does *with progeny* —
        # kids and growers add fractionally to workload. Charging the full
        # threshold per standing head tripled the flagship 50+2 unit's labour
        # bill and made the default preset a guaranteed-rejection model.
        # Attendants come in HALF units: a 3-doe hobby flock books a
        # half-time attendant at ₹7,000/month, not a full ₹14,000 hire —
        # the old whole-labourer floor made small flocks uninsurable-on-
        # paper. With ``costs.family_labour`` the cash line is zero (the
        # family works the flock); the narrative report discloses the
        # market wage forgone. labour_units_for is the shared basis the
        # ledger calibration splits by.
        labour_units = labour_units_for(
            all_does_now, bool(costs.family_labour), costs.labour_per_head_threshold
        )
        labour_cost = labour_units * costs.labour_per_month * operating_cost_growth
        young_value_kg = (
            sum(f_count * weight_at_age(age, g, doe_w) for age, f_count in enumerate(f_kid))
            + sum(m_count * male_weight_at_age(age, g, buck_w) for age, m_count in enumerate(m_kid))
            + sum(
                f_count * weight_at_age(age, g, doe_w)
                for age, f_count in enumerate(f_weaner, start=3)
            )
            + sum(
                m_count * male_weight_at_age(age, g, buck_w)
                for age, m_count in enumerate(m_weaner, start=3)
            )
            + sum(
                count * weight_at_age(age, g, doe_w) for age, count in enumerate(f_grower, start=6)
            )
            + sum(
                count * male_weight_at_age(age, g, buck_w)
                for age, count in enumerate(m_grower, start=6)
            )
            + sum(count * male_weight_at_age(age, g, buck_w) for age, count in held_males.items())
        )
        # Young stock is valued at the DESEASONALIZED, non-festival base price
        # (base ₹/kg x nominal growth only): insurance premiums are written on
        # the animal's steady value, so the Bakrid spike and monthly mandi
        # seasonality must not inflate the insured value — pricing the uplift
        # in made festival-month premiums jump ~35% for an identical herd.
        # The same deseasonalized value carries into the terminal stock_value
        # (a conservative closing valuation).
        base_meat_value_price = sales.meat_price_per_kg * livestock_growth
        stock_value = (
            all_does_now * doe_purchase_price
            + bucks * buck_purchase_price
            + young_value_kg * base_meat_value_price
        )
        insurance_cost = stock_value * costs.insurance_pct_stock_value_annual / 12.0
        selling_cost = (sales_revenue + cull_revenue) * sales.selling_cost_fraction + (
            (sales_head + culls_head) * sales.transport_cost_per_head * operating_cost_growth
        )

        records.append(
            _MonthRecord(
                month=month,
                calendar_month=calendar_month,
                f_kids=f_kid_total,
                f_weaners=f_wea_total,
                f_growers=f_gro_total,
                open_does=open_total,
                pregnant_does=preg_total,
                lactating_does=lact_total,
                m_kids=m_kid_total,
                m_weaners=m_wea_total,
                m_growers=m_gro_total,
                bucks=bucks,
                total_herd=total_herd,
                births=births,
                # Physically non-negative; each block's "pre - post" is float
                # association noise (~1e-15) when a mortality rate is exactly
                # zero, and the sign of that noise is pool-shape dependent.
                # The mass-balance identity (total_herd = prev + births +
                # purchases - deaths - sales - culls) remains exact, so a real
                # leak still fails it loudly.
                deaths=max(deaths, 0.0),
                sales_head=sales_head,
                sales_revenue=sales_revenue,
                meat_price_per_kg=meat_price,
                base_meat_price_per_kg=base_price,
                festival_sales_head=festival_head,
                culls_head=culls_head,
                cull_revenue=cull_revenue,
                milk_revenue=milk_revenue,
                manure_revenue=manure_revenue,
                purchases_head=purchases_head,
                purchase_cost=purchase_cost,
                breeding_capex=breeding_capex_month,
                feed_green_kg=feed_total.green_kg,
                feed_homegrown_green_kg=homegrown_green_kg,
                feed_purchased_green_kg=purchased_green_kg,
                feed_dry_kg=feed_total.dry_kg,
                feed_concentrate_kg=feed_total.concentrate_kg,
                feed_cost=feed_cost,
                vet_cost=vet_cost,
                labour_cost=labour_cost,
                insurance_cost=insurance_cost,
                misc_cost=costs.misc_overhead_per_month * operating_cost_growth,
                selling_cost=selling_cost,
                fodder_surplus_kg=fodder_surplus,
                fodder_stock_kg_dm=fodder_stock_kg_dm,
                fodder_waste_kg_dm=fodder_waste_kg_dm,
                water_litres=water_litres_month,
                stock_value=stock_value,
                events=event_log,
                event_fills=event_fills,
            )
        )

    # --- pass 2: capacity, accounts, financing, cash and metrics -------------
    horizon = a.meta.horizon_months
    year1 = records[:12]
    avg_monthly_opex = sum(
        rec.feed_cost
        + rec.vet_cost
        + rec.labour_cost
        + rec.insurance_cost
        + rec.misc_cost
        + rec.selling_cost
        for rec in year1
    ) / len(year1)

    opening_head = float(
        a.herd.does
        + a.herd.bucks
        + a.herd.female_kids
        + a.herd.male_kids
        + a.herd.female_weaners
        + a.herd.male_weaners
        + a.herd.female_growers
        + a.herd.male_growers
    )
    projected_peak_head = max(opening_head, physical_peak_head)
    if costs.capacity_basis == "planned":
        capacity_places = float(costs.planned_capacity_head)
    elif costs.capacity_basis == "opening_herd":
        capacity_places = opening_head * (1.0 + costs.capacity_buffer_fraction)
    else:
        capacity_places = projected_peak_head * (1.0 + costs.capacity_buffer_fraction)
    shed_cost = capacity_places * costs.shed_cost_per_animal_place
    equipment_cost = capacity_places * costs.equipment_cost_per_animal
    if fin.initial_stock_cost > 0.0:
        stock_cost = fin.initial_stock_cost
    else:
        young_kg = (
            float(a.herd.female_kids) * weight_at_age(1, g, doe_w)
            + float(a.herd.male_kids) * male_weight_at_age(1, g, buck_w)
            + float(a.herd.female_weaners) * weight_at_age(4, g, doe_w)
            + float(a.herd.male_weaners) * male_weight_at_age(4, g, buck_w)
            + float(a.herd.female_growers) * weight_at_age(f_grower_mid_age, g, doe_w)
            + float(a.herd.male_growers) * male_weight_at_age(m_grower_mid_age, g, buck_w)
        )
        stock_cost = (
            a.herd.does * a.herd.doe_purchase_price
            + a.herd.bucks * a.herd.buck_purchase_price
            + young_kg * sales.meat_price_per_kg
        )
    working_capital = fin.working_capital_months * avg_monthly_opex
    project_cost = shed_cost + equipment_cost + stock_cost + working_capital
    loan_amount = fin.loan_fraction_of_project_cost * project_cost
    subsidy_estimate_amount: float | None = None
    subsidy_cap: float | None = None
    subsidy_receipts: dict[int, float] = {}
    if fin.nlm_subsidy:
        # Unit size is declared breeding stock, not every purchase/replacement
        # ever made in a run. A planned qualifying subset may be supplied
        # explicitly; young purchases never automatically establish eligibility.
        unit_females = fin.nlm_unit_females if fin.nlm_unit_females is not None else a.herd.does
        unit_males = fin.nlm_unit_males if fin.nlm_unit_males is not None else a.herd.bucks
        subsidy_cap = nlm_unit_subsidy_cap(unit_females, unit_males)
        if subsidy_cap is None:
            subsidy_status = "unsupported_unit"
        elif subsidy_cap == 0.0:
            subsidy_status = "ineligible"
            subsidy_estimate_amount = 0.0
        elif fin.nlm_eligible_capital_cost is None:
            subsidy_status = "eligible_cost_unknown"
        else:
            subsidy_estimate_amount = min(
                subsidy_cap, NLM_SUBSIDY_FRACTION * fin.nlm_eligible_capital_cost
            )
            subsidy_status = "estimate_only"
        if fin.nlm_approved_subsidy_amount is not None:
            approved = fin.nlm_approved_subsidy_amount
            if subsidy_estimate_amount is None or approved > subsidy_estimate_amount:
                raise ValueError("Approved NLM award exceeds the supported eligible-cost/unit cap")
            subsidy_status = "approved_unscheduled"
            for receipt in fin.nlm_subsidy_receipts:
                if receipt.month <= horizon:
                    subsidy_receipts[receipt.month] = (
                        subsidy_receipts.get(receipt.month, 0.0) + receipt.amount
                    )
            if fin.nlm_subsidy_receipts:
                subsidy_status = "approved_scheduled"
        subsidy_amount = sum(subsidy_receipts.values())
        # No future estimate/award cancels the cash needed before its receipt.
        # The selected loan funds the opening project; grants arrive later and
        # contribute to dated liquidity/NPV. Loan servicing stays explicit.
        equity = project_cost - loan_amount
    else:
        subsidy_amount = min(
            fin.subsidy_fraction * project_cost, max(0.0, project_cost - loan_amount)
        )
        subsidy_status = "custom_upfront" if subsidy_amount > 0.0 else "disabled"
        equity = project_cost - loan_amount - subsidy_amount

    schedule = amortization_schedule(
        loan_amount, fin.interest_rate_annual, fin.loan_term_months, fin.moratorium_months
    )
    terminal_balance = schedule[horizon - 1].closing_balance if horizon < len(schedule) else 0.0

    shed_monthly_depreciation = (
        shed_cost * (1.0 - costs.shed_residual_fraction) / (costs.shed_useful_life_years * 12)
    )
    equipment_monthly_depreciation = (
        equipment_cost
        * (1.0 - costs.equipment_residual_fraction)
        / (costs.equipment_useful_life_years * 12)
    )
    depreciation_by_month = [
        (shed_monthly_depreciation if month <= costs.shed_useful_life_years * 12 else 0.0)
        + (
            equipment_monthly_depreciation
            if month <= costs.equipment_useful_life_years * 12
            else 0.0
        )
        for month in range(1, horizon + 1)
    ]
    # Only surviving acquisition basis depreciates; exits have already
    # derecognized the remaining carrying amount in their actual month.
    depreciation_by_month = [
        facilities + breeding
        for facilities, breeding in zip(depreciation_by_month, breeding_depreciation, strict=True)
    ]
    breeding_book_residual = sum(
        sum(vintage.cost_by_age) * max(0.0, 1.0 - (horizon - vintage.month + 1) / breeding_life)
        for vintage in breeding_vintages
    )
    accumulated_shed_depreciation = min(
        shed_cost * (1.0 - costs.shed_residual_fraction),
        shed_monthly_depreciation * horizon,
    )
    accumulated_equipment_depreciation = min(
        equipment_cost * (1.0 - costs.equipment_residual_fraction),
        equipment_monthly_depreciation * horizon,
    )
    terminal_breakdown = TerminalValueBreakdown(
        livestock=(
            # Closing herd value ABOVE the capitalized breeding book: young
            # stock at the deseasonalized base price plus the disposal
            # gain/(loss) on the capitalized breeding animals. Together with
            # the breeding_stock line below this recovers exactly the closing
            # herd's value — the capitalization changes the accounting split,
            # not the terminal cash.
            (records[-1].stock_value - breeding_book_residual)
            * fin.terminal_livestock_realization_fraction
            if fin.include_terminal_value
            else 0.0
        ),
        shed=(
            (shed_cost - accumulated_shed_depreciation) * fin.terminal_asset_realization_fraction
            if fin.include_terminal_value
            else 0.0
        ),
        equipment=(
            (equipment_cost - accumulated_equipment_depreciation)
            * fin.terminal_asset_realization_fraction
            if fin.include_terminal_value
            else 0.0
        ),
        working_capital=(
            working_capital * fin.terminal_working_capital_recovery_fraction
            if fin.include_terminal_value
            else 0.0
        ),
        breeding_stock=(
            breeding_book_residual * fin.terminal_livestock_realization_fraction
            if fin.include_terminal_value
            else 0.0
        ),
        total=0.0,
    )
    terminal_breakdown.total = (
        terminal_breakdown.livestock
        + terminal_breakdown.shed
        + terminal_breakdown.equipment
        + terminal_breakdown.working_capital
        + terminal_breakdown.breeding_stock
    )

    # Tax is assessed at the end of each 12-month block (the final block may be
    # shorter). Losses offset later taxable profits when carry-forward is on.
    tax_by_month = [0.0] * horizon
    loss_pool = 0.0
    for start in range(0, horizon, 12):
        raw_block = records[start : start + 12]
        block_interest = sum(
            schedule[record.month - 1].interest
            for record in raw_block
            if record.month <= len(schedule)
        )
        block_depreciation = sum(depreciation_by_month[start : start + len(raw_block)])
        # P&L view of operating cost: cash opex minus the capitalized breeding
        # purchases (their P&L cost arrives through ``block_depreciation``
        # above), so taxable profit sees the straight-line expense, not the
        # lumpy purchase month.
        taxable_profit = (
            sum(record.revenue - record.opex + record.breeding_capex for record in raw_block)
            - block_interest
            - block_depreciation
            - sum(breeding_disposal_cost[start : start + len(raw_block)])
        )
        if taxable_profit <= 0.0:
            if fin.tax_loss_carryforward:
                loss_pool += -taxable_profit
            taxable_after_losses = 0.0
        else:
            loss_used = min(loss_pool, taxable_profit) if fin.tax_loss_carryforward else 0.0
            loss_pool -= loss_used
            taxable_after_losses = taxable_profit - loss_used
        tax_by_month[start + len(raw_block) - 1] = taxable_after_losses * fin.income_tax_rate

    months: list[MonthlyRow] = []
    cumulative = -equity
    cash_balance = working_capital
    for rec in records:
        debt_service = schedule[rec.month - 1].payment if rec.month <= len(schedule) else 0.0
        if rec.month == horizon:
            debt_service += terminal_balance
        tax = tax_by_month[rec.month - 1]
        terminal_value = terminal_breakdown.total if rec.month == horizon else 0.0
        subsidy_receipt = subsidy_receipts.get(rec.month, 0.0)
        net_cash = rec.revenue + terminal_value + subsidy_receipt - rec.opex - debt_service - tax
        cumulative += net_cash
        # The opening liquidity balance already contains the funded working-
        # capital reserve. Its terminal recovery belongs in investor cash flow,
        # but adding it here would count the same reserve twice.
        liquidity_cash = net_cash - (
            terminal_breakdown.working_capital if rec.month == horizon else 0.0
        )
        cash_balance += liquidity_cash
        months.append(
            MonthlyRow(
                month=rec.month,
                calendar_month=rec.calendar_month,
                f_kids=rec.f_kids,
                f_weaners=rec.f_weaners,
                f_growers=rec.f_growers,
                open_does=rec.open_does,
                pregnant_does=rec.pregnant_does,
                lactating_does=rec.lactating_does,
                m_kids=rec.m_kids,
                m_weaners=rec.m_weaners,
                m_growers=rec.m_growers,
                bucks=rec.bucks,
                total_herd=rec.total_herd,
                births=rec.births,
                deaths=rec.deaths,
                sales_head=rec.sales_head,
                sales_revenue=rec.sales_revenue,
                meat_price_per_kg=rec.meat_price_per_kg,
                base_meat_price_per_kg=rec.base_meat_price_per_kg,
                festival_sales_head=rec.festival_sales_head,
                culls_head=rec.culls_head,
                cull_revenue=rec.cull_revenue,
                milk_revenue=rec.milk_revenue,
                manure_revenue=rec.manure_revenue,
                purchases_head=rec.purchases_head,
                purchase_cost=rec.purchase_cost,
                breeding_stock_capex=rec.breeding_capex,
                breeding_stock_disposal_cost=breeding_disposal_cost[rec.month - 1],
                feed_green_kg=rec.feed_green_kg,
                feed_homegrown_green_kg=rec.feed_homegrown_green_kg,
                feed_purchased_green_kg=rec.feed_purchased_green_kg,
                feed_dry_kg=rec.feed_dry_kg,
                feed_concentrate_kg=rec.feed_concentrate_kg,
                feed_cost=rec.feed_cost,
                vet_cost=rec.vet_cost,
                labour_cost=rec.labour_cost,
                insurance_cost=rec.insurance_cost,
                misc_cost=rec.misc_cost,
                selling_cost=rec.selling_cost,
                depreciation=depreciation_by_month[rec.month - 1],
                tax=tax,
                terminal_value=terminal_value,
                debt_service=debt_service,
                net_cash_flow=net_cash,
                subsidy_receipt=subsidy_receipt,
                cumulative_cash_flow=cumulative,
                cash_balance=cash_balance,
                fodder_surplus_kg=rec.fodder_surplus_kg,
                fodder_stock_kg_dm=rec.fodder_stock_kg_dm,
                fodder_waste_kg_dm=rec.fodder_waste_kg_dm,
                water_litres=rec.water_litres,
                events=rec.events,
                event_fills=rec.event_fills,
            )
        )

    annual_pl: list[AnnualPLRow] = []
    for start in range(0, horizon, 12):
        block = months[start : start + 12]
        year = start // 12 + 1
        interest = sum(schedule[m.month - 1].interest for m in block if m.month <= len(schedule))
        principal = sum(schedule[m.month - 1].principal for m in block if m.month <= len(schedule))
        if terminal_balance > 0.0 and block[-1].month == horizon:
            principal += terminal_balance
        meat = sum(m.sales_revenue for m in block)
        cull_rev = sum(m.cull_revenue for m in block)
        milk = sum(m.milk_revenue for m in block)
        manure = sum(m.manure_revenue for m in block)
        feed_cost = sum(m.feed_cost for m in block)
        vet = sum(m.vet_cost for m in block)
        labour = sum(m.labour_cost for m in block)
        insurance = sum(m.insurance_cost for m in block)
        misc = sum(m.misc_cost for m in block)
        selling = sum(m.selling_cost for m in block)
        purchases = sum(m.purchase_cost for m in block)
        breeding_capex = sum(m.breeding_stock_capex for m in block)
        debt = sum(m.debt_service for m in block)
        depreciation = sum(m.depreciation for m in block)
        disposal_cost = sum(m.breeding_stock_disposal_cost for m in block)
        tax = sum(m.tax for m in block)
        terminal_value = sum(m.terminal_value for m in block)
        total_revenue = meat + cull_rev + milk + manure
        # total_opex carries only the OPERATING cost (young-stock trading
        # purchases included; capitalized breeding purchases excluded — they
        # flow through the depreciation line). Cash costs are total_opex +
        # breeding_stock_capex, which is what net_cash_flow nets against.
        total_opex = feed_cost + vet + labour + insurance + misc + selling + purchases
        ebitda = total_revenue - total_opex
        ebit = ebitda - depreciation - disposal_cost
        profit_before_tax = ebit - interest
        net_cash = sum(m.net_cash_flow for m in block)
        annual_pl.append(
            AnnualPLRow(
                year=year,
                meat_revenue=meat,
                cull_revenue=cull_rev,
                milk_revenue=milk,
                manure_revenue=manure,
                total_revenue=total_revenue,
                feed_cost=feed_cost,
                vet_cost=vet,
                labour_cost=labour,
                insurance_cost=insurance,
                misc_cost=misc,
                selling_cost=selling,
                stock_purchases=purchases,
                breeding_stock_capex=breeding_capex,
                breeding_stock_disposal_cost=disposal_cost,
                total_opex=total_opex,
                ebitda=ebitda,
                depreciation=depreciation,
                ebit=ebit,
                interest=interest,
                profit_before_tax=profit_before_tax,
                tax=tax,
                profit_after_tax=profit_before_tax - tax,
                principal=principal,
                debt_service=debt,
                terminal_value=terminal_value,
                net_cash_flow=net_cash,
                subsidy_receipt=sum(m.subsidy_receipt for m in block),
            )
        )

    # Discount the cash flows when they actually occur. The biological and
    # financing engine is monthly; pushing every receipt and payment to each
    # year-end materially overstates NPV for loss-making early months. Ordinary
    # IRR retains annual appraisal blocks because its exact multiple-root solver
    # is designed for the bounded <=21-term project series; monthly MIRR remains
    # the unambiguous timing-accurate return measure.
    discount_times = [0.0, *[month.month / 12.0 for month in months]]
    cash_flows = [-equity, *[month.net_cash_flow for month in months]]
    benefit_flows = [
        0.0,
        *[
            month.sales_revenue
            + month.cull_revenue
            + month.milk_revenue
            + month.manure_revenue
            + month.terminal_value
            + month.subsidy_receipt
            for month in months
        ],
    ]
    cost_flows = [
        equity,
        *[
            month.feed_cost
            + month.vet_cost
            + month.labour_cost
            + month.insurance_cost
            + month.misc_cost
            + month.selling_cost
            + month.purchase_cost
            + month.breeding_stock_capex
            + month.debt_service
            + month.tax
            for month in months
        ],
    ]

    # DSCR measures operating coverage of debt service. When the loan term
    # outlives the horizon, the closing balance charged in the final month is
    # a refinancing event, not an operating failure — including it collapsed
    # the final year's ratio (0.9 → 0.2 in a term-180 run) and overstated
    # prob_dscr_below_one. The balloon stays in debt service, cash flow and
    # NPV; DSCR alone excludes it.
    horizon_year = (horizon + 11) // 12

    def _operating_debt_service(row: AnnualPLRow) -> float:
        debt = row.debt_service
        if row.year == horizon_year:
            debt -= terminal_balance
        return max(debt, 0.0)

    def _operating_principal(row: AnnualPLRow) -> float:
        principal = row.principal
        if row.year == horizon_year:
            principal -= terminal_balance
        return max(principal, 0.0)

    dscr_per_year = []
    for row in annual_pl:
        op_debt = _operating_debt_service(row)
        dscr_per_year.append(((row.ebitda - row.tax) / op_debt) if op_debt > 0.0 else 0.0)
    # Both DSCR summaries span principal-repaying years only: a moratorium
    # year is interest-only with structurally near-zero sales (first animals
    # sell ~month 10+), so its ratio is negative by construction on EVERY
    # candidate — including them made the optimizer infeasible on its own
    # defaults and degenerated prob_dscr_below_one to 1.00. avg_dscr follows
    # the NABARD average-coverage criterion over the operating repayment
    # period. Same precedent as the balloon exclusion above: measurement,
    # not forgiveness — the interest still sits in debt service, cash flow
    # and NPV. The filter tests OPERATING principal, mirroring
    # _operating_debt_service above: the P&L row's ``principal`` carries the
    # terminal balance added for reporting (see the annual block), so testing
    # the raw figure re-admitted a fully moratorium interest-only year as a
    # "repaying" year — its structurally negative ratio was the only value in
    # avg/min DSCR under a 12/13/12 horizon/term/moratorium combo (avg=min=
    # -2.00) where this comment already promised None.
    repaying_dscr = [
        value
        for value, row in zip(dscr_per_year, annual_pl, strict=True)
        if row.debt_service > 0.0 and _operating_principal(row) > 0.0
    ]
    # No repaying year inside the horizon (e.g. a 12-month toy under a
    # 12-month moratorium): there is no operating repayment period to
    # measure, so both summaries are None rather than an interest-only
    # number that reads as coverage. The interest still sits in debt
    # service, cash flow and NPV.
    min_dscr = min(repaying_dscr) if repaying_dscr else None
    avg_dscr = sum(repaying_dscr) / len(repaying_dscr) if repaying_dscr else None
    cum_series = [-equity, *[month.cumulative_cash_flow for month in months]]

    n_years = len(annual_pl)
    annual_green = [
        sum(m.feed_green_kg for m in months[y * 12 : (y + 1) * 12]) for y in range(n_years)
    ]
    annual_homegrown_green = [
        sum(m.feed_homegrown_green_kg for m in months[y * 12 : (y + 1) * 12])
        for y in range(n_years)
    ]
    annual_purchased_green = [
        sum(m.feed_purchased_green_kg for m in months[y * 12 : (y + 1) * 12])
        for y in range(n_years)
    ]
    annual_dry = [sum(m.feed_dry_kg for m in months[y * 12 : (y + 1) * 12]) for y in range(n_years)]
    annual_conc = [
        sum(m.feed_concentrate_kg for m in months[y * 12 : (y + 1) * 12]) for y in range(n_years)
    ]
    annual_feed_cost = [
        sum(m.feed_cost for m in months[y * 12 : (y + 1) * 12]) for y in range(n_years)
    ]
    annual_fodder_waste = [
        sum(m.fodder_waste_kg_dm for m in months[y * 12 : (y + 1) * 12]) for y in range(n_years)
    ]
    annual_water = [
        sum(m.water_litres for m in months[y * 12 : (y + 1) * 12]) for y in range(n_years)
    ]
    peak_water_litres_per_day = (
        max(month.water_litres for month in months) / DAYS_PER_MONTH if months else 0.0
    )
    avg_annual_green_dm = (
        sum(green_kg * feed.green_dm_pct for green_kg in annual_green) * 12.0 / len(months)
        if months
        else 0.0
    )
    land_acres = avg_annual_green_dm / (feed.fodder_yield_t_dm_per_acre_year * 1000.0)
    minimum_cash_month, minimum_cash_balance = min(
        [(0, working_capital), *((month.month, month.cash_balance) for month in months)],
        key=lambda item: item[1],
    )
    total_revenue_all = sum(row.total_revenue for row in annual_pl)
    total_ebitda = sum(row.ebitda for row in annual_pl)

    return _CoreResult(
        records=records,
        months=months,
        annual_pl=annual_pl,
        amortization=schedule,
        feed_summary=FeedSummary(
            annual_green_kg=annual_green,
            annual_homegrown_green_kg=annual_homegrown_green,
            annual_purchased_green_kg=annual_purchased_green,
            annual_dry_kg=annual_dry,
            annual_concentrate_kg=annual_conc,
            annual_feed_cost=annual_feed_cost,
            annual_fodder_waste_kg_dm=annual_fodder_waste,
            land_requirement_acres=land_acres,
            fodder_deficit_months=sum(1 for month in months if month.feed_purchased_green_kg > 0.0),
            peak_fodder_stock_kg_dm=max(
                (month.fodder_stock_kg_dm for month in months), default=0.0
            ),
            annual_water_litres=annual_water,
            peak_water_litres_per_day=peak_water_litres_per_day,
        ),
        project_cost=project_cost,
        shed_cost=shed_cost,
        equipment_cost=equipment_cost,
        stock_cost=stock_cost,
        working_capital=working_capital,
        capacity_places=capacity_places,
        projected_peak_head=projected_peak_head,
        terminal_value_breakdown=terminal_breakdown,
        loan_amount=loan_amount,
        subsidy_amount=subsidy_amount,
        subsidy_estimate_amount=subsidy_estimate_amount,
        subsidy_status=subsidy_status,
        subsidy_cap=subsidy_cap,
        equity=equity,
        npv=npv(fin.discount_rate_annual, cash_flows, discount_times),
        # The same monthly series NPV, BCR and MIRR use. Solving IRR on
        # year-end lumped blocks while NPV discounted the real monthly timing
        # let one response say the project clears the hurdle rate and misses it
        # at the same time.
        cash_flows=cash_flows,
        discount_times=discount_times,
        mirr=mirr(
            cash_flows,
            discount_times,
            fin.interest_rate_annual,
            fin.reinvestment_rate_annual,
        ),
        bcr=bcr(fin.discount_rate_annual, benefit_flows, cost_flows, discount_times),
        dscr_per_year=dscr_per_year,
        avg_dscr=avg_dscr,
        min_dscr=min_dscr,
        payback_month=payback_month(cum_series),
        terminal_value=terminal_breakdown.total,
        tax_total=sum(row.tax for row in annual_pl),
        accounting_profit_total=sum(row.profit_after_tax for row in annual_pl),
        minimum_cash_balance=minimum_cash_balance,
        minimum_cash_month=minimum_cash_month,
        additional_working_capital_required=max(0.0, -minimum_cash_balance),
        operating_margin=(total_ebitda / total_revenue_all if total_revenue_all > 0.0 else None),
    )


# Pass-count exports for the admission-control budget: api.simulation._run_cost must derive its
# per-analysis pass counts from these, so a future tuning of the loop (or a new analysis block)
# cannot silently under-price admission. BREAK_EVEN_PASSES counts full engine evaluations inside
# break_even_meat_price: the two endpoint probes plus the bisection steps.
BREAK_EVEN_BISECTION_STEPS = 50
BREAK_EVEN_PASSES = 2 + BREAK_EVEN_BISECTION_STEPS


def break_even_meat_price(a: SimulationAssumptions) -> float | None:
    """Meat price (₹/kg) at which NPV = 0, by bisection on the price.

    Only the meat price is scaled (cull/milk/manure prices are held at base).
    Returns ``None`` when the public schema's maximum price cannot lift NPV to
    zero, and 0.0 when NPV is already non-negative with meat revenue zeroed.
    """
    # Never report a break-even value the public assumptions schema would
    # reject. At the price ceiling, a still-negative project has no usable
    # meat-price-only break-even under this model.
    upper_price = float(MAX_MONEY)

    def npv_at(price: float) -> float:
        variant = a.model_copy(deep=True)
        variant.sales.meat_price_per_kg = price
        return _run_core(variant).npv

    if npv_at(0.0) >= 0.0:
        return 0.0
    if npv_at(upper_price) < 0.0:
        return None
    lo, hi = 0.0, upper_price
    # Monotonicity assumption: bisection is only guaranteed to find THE crossing while NPV is
    # nondecreasing in meat price. Practically it is — a higher meat price lifts sales, cull and
    # young-stock insurance value together, and every executed configuration has been monotone — but
    # a future revenue line that falls as meat prices rise (e.g. a substitution effect) could make
    # the profile non-monotone, in which case this loop may return a non-minimal crossing. 50
    # halvings of the schema ceiling give ~₹1e-6/kg precision, ample for the reported figure.
    for _ in range(BREAK_EVEN_BISECTION_STEPS):
        mid = (lo + hi) / 2.0
        if npv_at(mid) >= 0.0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2.0


def run_simulation(
    assumptions: SimulationAssumptions,
    *,
    with_break_even: bool = True,
    with_monte_carlo: bool = False,
    with_sensitivity: bool = False,
    with_optimization: bool = False,
    nouns: SpeciesNouns | None = None,
) -> SimulationResult:
    """Run the deterministic simulation and assemble the full result model.

    ``nouns`` supplies the species vocabulary for every human-readable string
    the result carries (narrative report, monthly event log). The product is
    goat-only, so this defaults to — and in practice always is — the goat
    set."""
    if nouns is None:
        nouns = GOAT_NOUNS
    # Programmatic callers mutate copies attribute-by-attribute
    # (model_copy + assignment), which bypasses every model validator — an
    # incoherent variant (say loan + subsidy > 1, i.e. negative equity) then
    # ran to completion with garbage metrics. Revalidating the whole document
    # once per public run is nanoseconds against a 120-month engine pass.
    assumptions = SimulationAssumptions.model_validate(assumptions.model_dump())
    core = _run_core(assumptions, nouns=nouns)
    metrics = ViabilityMetrics(
        project_cost=core.project_cost,
        loan_amount=core.loan_amount,
        subsidy_amount=core.subsidy_amount,
        subsidy_estimate_amount=core.subsidy_estimate_amount,
        subsidy_status=core.subsidy_status,
        subsidy_cap=core.subsidy_cap,
        subsidy_policy_version=NLM_POLICY_VERSION if assumptions.finance.nlm_subsidy else None,
        subsidy_policy_source=NLM_POLICY_SOURCE if assumptions.finance.nlm_subsidy else None,
        equity=core.equity,
        npv=core.npv,
        irr=core.irr,
        irr_status=core.irr_assessment.status,
        irr_solver_domain=(
            "Annual rates [-0.99, 10.0]; one-sign-change series or exact isolation of <=24 "
            "nonzero terms with rational period denominator <=120; otherwise indeterminate"
        ),
        mirr=core.mirr,
        bcr=core.bcr,
        dscr_per_year=core.dscr_per_year,
        avg_dscr=core.avg_dscr,
        min_dscr=core.min_dscr,
        payback_month=core.payback_month,
        break_even_meat_price_per_kg=(
            break_even_meat_price(assumptions) if with_break_even else None
        ),
        peak_capacity_head=core.capacity_places,
        terminal_value=core.terminal_value,
        tax_total=core.tax_total,
        accounting_profit_total=core.accounting_profit_total,
        minimum_cash_balance=core.minimum_cash_balance,
        minimum_cash_month=core.minimum_cash_month,
        additional_working_capital_required=core.additional_working_capital_required,
        operating_margin=core.operating_margin,
    )
    assumptions_payload = json.dumps(
        assumptions.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    # Festival-calendar coverage caveat: a horizon ending past the last year
    # of the embedded Bakrid table silently drops the uplift from every
    # trailing month (see market.bakrid_festival_months), which reads as a
    # no-Bakrid world for those years. Surface it whenever festival pricing is
    # active (explicit lunar months or the legacy recurring Gregorian month).
    warnings: list[str] = []
    if assumptions.finance.nlm_subsidy:
        warnings.append(
            "NLM estimates are conditional policy calculations, not applicant approval. "
            "Only explicitly supplied approved installments are booked, on their scheduled "
            "months; arrange up-front/bridge funding until those receipts arrive. Eligible "
            "costs exclude working capital, personal vehicles and land purchase/rent/lease."
        )
        if core.subsidy_status == "unsupported_unit":
            warnings.append(
                "NLM unit is outside the exact published bands; no subsidy is estimated."
            )
    if core.irr_assessment.status == "indeterminate":
        warnings.append(
            "Ordinary IRR uniqueness is unproven in this solver domain; use NPV and MIRR."
        )
    sales = assumptions.sales
    months = sales.festival_sale_months
    festival_pricing_active = bool(months) or months is None
    # The embedded Bakrid calendar priced this run: an auto list derived for
    # this start month (festival_months_anchor), or an auto-fill that found no
    # Bakrid inside the calendar's coverage (None, legacy eid_month off). A
    # list the user set is NOT the embedded calendar, so it gets its own
    # caveat instead of the projection one (planning-01).
    uses_embedded_calendar = sales.festival_date_overrides is None and (
        sales.festival_months_anchor is not None or (months is None and sales.eid_month == 0)
    )
    if festival_pricing_active:
        if sales.festival_date_overrides is not None:
            warnings.append(
                "Festival dates are explicit user overrides; source: "
                + (sales.festival_date_source or "not supplied / not independently verified")
            )
        elif uses_embedded_calendar:
            warnings.append(
                "Embedded future festival dates are projections requiring local confirmation; "
                "moon sighting can change the sale month near a month boundary. "
                "2039 has both January and December occurrences."
            )
        elif months:
            # The user's own months count from the start month: name the
            # calendar months they land on, so a moved start month is noticed.
            warnings.append(
                "Custom festival months are tied to "
                + ", ".join(festival_month_labels(assumptions.meta.start_year_month, months))
                + "; re-check them after moving the start month."
            )
    if uses_embedded_calendar:
        start_year = int(assumptions.meta.start_year_month[:4])
        start_month_number = int(assumptions.meta.start_year_month[5:7])
        final_year = start_year + (
            (start_month_number - 1 + assumptions.meta.horizon_months - 1) // 12
        )
        last_covered_year = festival_coverage_last_year()
        if final_year > last_covered_year:
            warnings.append(
                f"Festival calendar covers through {last_covered_year}; months beyond "
                f"that carry no Bakrid uplift."
            )
    # planning-02: the premium is paid only for animals old enough for a
    # Qurbani buyer. A plan whose festival months sell none of them books no
    # Bakrid premium at all, which the bare month list hides; and a hold too
    # short to carry a finisher to that age (every scenario saved before this
    # release stored the old 2-month default) holds nobody.
    if active_festival_months(assumptions) and sales.eid_price_uplift > 0.0:
        if sum(row.festival_sales_head for row in core.months) <= 0.0:
            warnings.append(
                "Bakrid pricing is on, but none of the animals it applies to ("
                + festival_eligibility_phrase(sales)
                + ") sells in a festival month, so the premium adds nothing to this plan."
            )
        sale_age = assumptions.growth.sale_age_months
        needed = sales.festival_min_age_months - sale_age
        if 0 < sales.festival_hold_months < needed <= 12:
            warnings.append(
                f"A festival hold of {sales.festival_hold_months} month(s) holds no male: "
                f"males finishing at {sale_age} months need a hold of at least {needed} months "
                f"to be {sales.festival_min_age_months} months old at the festival."
            )
    result = SimulationResult(
        months=core.months,
        annual_pl=core.annual_pl,
        metrics=metrics,
        amortization=[
            AmortizationRowModel(
                month=row.month,
                opening_balance=row.opening_balance,
                payment=row.payment,
                interest=row.interest,
                principal=row.principal,
                closing_balance=row.closing_balance,
            )
            for row in core.amortization
        ],
        feed_summary=core.feed_summary,
        project_cost_breakdown=ProjectCostBreakdown(
            shed_cost=core.shed_cost,
            equipment_cost=core.equipment_cost,
            stock_cost=core.stock_cost,
            working_capital=core.working_capital,
            capacity_places=core.capacity_places,
            capacity_basis=assumptions.costs.capacity_basis,
            projected_peak_head=core.projected_peak_head,
        ),
        terminal_value_breakdown=core.terminal_value_breakdown,
        model_version=MODEL_VERSION,
        assumptions_fingerprint=hashlib.sha256(assumptions_payload).hexdigest(),
        executed_assumptions=assumptions.model_copy(deep=True),
        warnings=warnings,
    )
    if with_monte_carlo or with_sensitivity or with_optimization:
        from .montecarlo import run_monte_carlo, run_sensitivity

        if with_monte_carlo:
            result.monte_carlo = run_monte_carlo(assumptions)
        if with_sensitivity:
            result.sensitivity = run_sensitivity(assumptions)
        if with_optimization:
            from .optimization import run_optimization

            result.optimization = run_optimization(assumptions)
    # Explanations are built last so the risk section can see MC/sensitivity.
    from .explain import build_metric_explanations, build_narrative_report

    result.metric_explanations = build_metric_explanations(
        assumptions, result, break_even_computed=with_break_even, nouns=nouns
    )
    result.narrative_report = build_narrative_report(assumptions, result, nouns=nouns)
    return result
