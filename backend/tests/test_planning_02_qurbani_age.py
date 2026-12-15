"""planning-02 (domain-osmanabadi-telangana-9): the Bakrid premium, the
festival hold and the narrative follow the animal, not the month.

Under the Hanafi rule most Telangana buyers follow, a Qurbani goat must have
completed one year, and buyers check for two permanent incisors. The engine
used to fold the +35% Bakrid uplift into the month's single meat price, so
every young-stock sale in a festival month took it: 9-month finishers, males
held 1-2 months to 10-11 months, surplus doelings. Adult cull bucks, who do
qualify, never did. Now:

- ``sales.festival_min_age_months`` (default 12) and
  ``sales.festival_uplift_scope`` ('males': young males at or above the
  minimum age plus cull bucks; 'all' adds surplus females and cull does)
  decide, per head, whether a festival-month sale takes the festival price;
- the festival hold keeps a male only when he reaches the minimum age by the
  festival month (sale age + months to the festival >= minimum age), and the
  default hold is 5 months, so a 9-month finisher sells at 12-14 months;
- an ordered male-grower sale in a festival month (a Planner Bakrid target)
  takes the held pen first, at the ages it reaches that month;
- each month records ``festival_sales_head`` (head sold in a festival month
  that qualify for the festival price) and ``base_meat_price_per_kg`` (the
  month's price without the uplift); ``meat_price_per_kg`` keeps its meaning
  as the festival-inclusive price.

The toy runs hold nothing but the animals they name: no births, every
mortality rate zero and flat prices (no seasonality, no growth), starting in
February 2051, past the embedded Bakrid calendar, so each explicit festival
list is the user's own and is kept as written. The base price is the
document's ₹370/kg and the festival price ₹370 x 1.35 = ₹499.50/kg.
"""

import json
from typing import Any, Literal

import pytest
from pydantic import ValidationError

from app.simulation import SimulationAssumptions, run_simulation
from app.simulation.assumptions import OptimizationAssumptions, SalesAssumptions
from app.simulation.engine import MODEL_VERSION, male_weight_at_age
from app.simulation.market import active_festival_months, meat_price_for_month
from app.simulation.planner import SaleTarget, build_plan_report
from app.simulation.results import SimulationResult

BASE = 370.0
FESTIVAL = 370.0 * 1.35  # ₹499.50/kg
SALE_AGE = 9


def _toy(
    events: list[dict[str, Any]],
    *,
    festival_months: list[int] | None,
    hold: int = 5,
    horizon: int = 12,
    sales: dict[str, Any] | None = None,
    herd: dict[str, Any] | None = None,
    culling: dict[str, Any] | None = None,
) -> SimulationAssumptions:
    payload: dict[str, Any] = {
        "meta": {"horizon_months": horizon, "start_year_month": "2051-02"},
        "herd": {
            "does": 0,
            "bucks": 0,
            "auto_purchase_bucks": False,
            "foundation_flock_state": "open",
            **(herd or {}),
        },
        "growth": {"sale_age_months": SALE_AGE},
        "reproduction": {"conception_rate": 0.0},
        "mortality": {
            "kid_pre_weaning": 0.0,
            "kid_post_weaning": 0.0,
            "grower": 0.0,
            "adult": 0.0,
        },
        "culling": {"doe_cull_rate_annual": 0.0, "buck_rotation_years": 10, **(culling or {})},
        "sales": {
            "festival_sale_months": festival_months,
            "festival_hold_months": hold,
            "eid_price_uplift": 0.35,
            "monthly_meat_price_multipliers": [1.0] * 12,
            "annual_livestock_price_growth_rate": 0.0,
            **(sales or {}),
        },
        "events": events,
    }
    a = SimulationAssumptions.model_validate_json(json.dumps(payload))
    assert a.sales.festival_sale_months == festival_months
    return a


def _buy(month: int, count: float, age: int) -> dict[str, Any]:
    return {
        "month": month,
        "kind": "purchase",
        "animal_class": "male_grower",
        "count": count,
        "age_months": age,
    }


def _kg(age: int, a: SimulationAssumptions) -> float:
    return male_weight_at_age(age, a.growth, a.growth.adult_weight_buck_kg)


def _sale_months(result: SimulationResult) -> list[int]:
    return [row.month for row in result.months if row.sales_head]


# ---------------------------------------------------------------------------
# The schema: two new sales fields, a longer default hold, a wider search
# ---------------------------------------------------------------------------
def test_the_new_fields_default_to_the_hanafi_rule_and_a_five_month_hold() -> None:
    sales = SalesAssumptions()
    assert sales.festival_min_age_months == 12
    assert sales.festival_uplift_scope == "males"
    # A 9-month finisher held 3-5 months is 12-14 months old at Bakrid: the
    # researched 12-15-month Qurbani group.
    assert sales.festival_hold_months == 5
    assert OptimizationAssumptions().festival_hold_radius_months == 2
    assert MODEL_VERSION == "3.8.0"


@pytest.mark.parametrize(
    "update",
    [
        {"festival_min_age_months": -1},
        {"festival_min_age_months": 25},
        {"festival_min_age_months": 12.5},
        {"festival_uplift_scope": "females"},
        {"festival_uplift_scope": "MALES"},
    ],
)
def test_the_new_fields_refuse_values_outside_their_domain(update: dict[str, Any]) -> None:
    document = SimulationAssumptions().model_dump(mode="json")
    document["sales"].update(update)
    with pytest.raises(ValidationError):
        SimulationAssumptions.model_validate_json(json.dumps(document))


def test_a_stored_document_without_the_new_keys_loads_with_the_defaults() -> None:
    """Saved scenarios and plans carry no such keys: they re-price under the
    age gate on their next run (no data migration; see the release note)."""
    document = SimulationAssumptions().model_dump(mode="json")
    del document["sales"]["festival_min_age_months"]
    del document["sales"]["festival_uplift_scope"]
    document["sales"]["festival_hold_months"] = 2  # what every older save stored
    loaded = SimulationAssumptions.model_validate_json(json.dumps(document))
    assert loaded.sales.festival_min_age_months == 12
    assert loaded.sales.festival_uplift_scope == "males"
    assert loaded.sales.festival_hold_months == 2  # a stored hold is the owner's, kept


# ---------------------------------------------------------------------------
# The shared rules in market.py
# ---------------------------------------------------------------------------
def test_one_festival_rule_and_one_eligibility_rule_serve_every_caller() -> None:
    from app.simulation.market import festival_price_applies, is_festival_month

    sales = SalesAssumptions(festival_sale_months=[4], eid_month=0)
    assert is_festival_month(sales, simulation_month=4, calendar_month=5)
    assert not is_festival_month(sales, simulation_month=5, calendar_month=6)
    legacy = SalesAssumptions(festival_sale_months=None, eid_month=10)
    assert is_festival_month(legacy, simulation_month=3, calendar_month=10)
    assert not is_festival_month(legacy, simulation_month=4, calendar_month=11)

    # The festival-inclusive price and the base price come from one function.
    festival = meat_price_for_month(sales, simulation_month=4, calendar_month=5)
    base = meat_price_for_month(sales, simulation_month=4, calendar_month=5, apply_festival=False)
    assert festival == pytest.approx(base * 1.35, rel=1e-12)
    outside = meat_price_for_month(sales, simulation_month=5, calendar_month=6)
    assert outside == meat_price_for_month(
        sales, simulation_month=5, calendar_month=6, apply_festival=False
    )

    males = SalesAssumptions()
    assert festival_price_applies(males, male=True, age_months=12)
    assert not festival_price_applies(males, male=True, age_months=11)
    assert not festival_price_applies(males, male=False, age_months=13)
    # An adult cull (no age) is past the minimum: a cull buck qualifies, a
    # cull doe only when the scope is 'all'.
    assert festival_price_applies(males, male=True, age_months=None)
    assert not festival_price_applies(males, male=False, age_months=None)
    everyone = SalesAssumptions(festival_uplift_scope="all", festival_min_age_months=0)
    assert festival_price_applies(everyone, male=False, age_months=0)
    assert festival_price_applies(everyone, male=True, age_months=None)


# ---------------------------------------------------------------------------
# Young males: graduation, the hold rule, held males
# ---------------------------------------------------------------------------
def test_a_nine_month_male_finishing_in_a_festival_month_sells_at_the_base_price() -> None:
    """Ten males bought at age 8 in month 1 graduate at the sale age of 9 in
    month 1, a festival month. At 9 months no Qurbani buyer takes them, so
    they sell at the base ₹370/kg, and their purchase in the same festival
    month is valued at the base price too (an 8-month male)."""
    a = _toy([_buy(1, 10.0, SALE_AGE - 1)], festival_months=[1])
    result = run_simulation(a, with_break_even=False)
    month = result.months[0]
    assert month.meat_price_per_kg == pytest.approx(FESTIVAL)
    assert month.base_meat_price_per_kg == pytest.approx(BASE)
    assert month.sales_head == pytest.approx(10.0)
    # 10 x 24.42 kg x ₹370 = ₹90,354 (the pre-fix engine booked ₹499.50/kg).
    assert month.sales_revenue == pytest.approx(10.0 * _kg(9, a) * BASE, rel=1e-12)
    assert month.sales_revenue == pytest.approx(90_354.0, rel=1e-12)
    assert month.festival_sales_head == 0.0
    # 10 x 22.88 kg x ₹370 = ₹84,656 for the 8-month purchase.
    assert month.purchase_cost == pytest.approx(10.0 * _kg(8, a) * BASE, rel=1e-12)


def test_a_male_held_to_twelve_months_sells_at_the_festival_price() -> None:
    """Graduating at 9 in month 1 with the festival three months ahead
    (month 4), the males reach 12 by the festival: 9 + 3 >= 12, inside the
    5-month hold. Held (and fed) in months 1-3 at ages 9-11, they age to 12
    with the festival month and sell at 28.16 kg x ₹499.50."""
    a = _toy([_buy(1, 10.0, SALE_AGE - 1)], festival_months=[4])
    result = run_simulation(a, with_break_even=False)
    assert _sale_months(result) == [4]
    month = result.months[3]
    assert month.sales_head == pytest.approx(10.0)
    assert month.sales_revenue == pytest.approx(10.0 * _kg(12, a) * FESTIVAL, rel=1e-12)
    assert month.sales_revenue == pytest.approx(10.0 * 28.16 * 499.5, rel=1e-12)
    assert month.festival_sales_head == pytest.approx(10.0)
    assert month.base_meat_price_per_kg == pytest.approx(BASE)
    assert month.meat_price_per_kg == pytest.approx(FESTIVAL)
    # The purchase in month 1 (no festival) is priced at the base price.
    assert result.months[0].purchase_cost == pytest.approx(10.0 * _kg(8, a) * BASE, rel=1e-12)


@pytest.mark.parametrize("festival", [2, 3], ids=["10-months-at-bakrid", "11-months-at-bakrid"])
def test_the_hold_skips_a_male_who_cannot_reach_twelve_by_the_festival(festival: int) -> None:
    """A festival one or two months after the finish finds the males 10 or 11
    months old: too young for Qurbani. The pre-fix engine held them (the
    window was all it checked) and booked the festival price; now they sell
    the month they finish, at the base price, and save the extra feed."""
    a = _toy([_buy(1, 10.0, SALE_AGE - 1)], festival_months=[festival])
    result = run_simulation(a, with_break_even=False)
    assert _sale_months(result) == [1]
    assert result.months[0].sales_revenue == pytest.approx(10.0 * _kg(9, a) * BASE, rel=1e-12)
    assert sum(row.festival_sales_head for row in result.months) == 0.0


def test_the_hold_follows_the_configured_minimum_age_and_window() -> None:
    # A farm whose buyers take 11-month males lowers the minimum: 9 + 2 >= 11.
    young_buyers = _toy(
        [_buy(1, 10.0, SALE_AGE - 1)], festival_months=[3], sales={"festival_min_age_months": 11}
    )
    held = run_simulation(young_buyers, with_break_even=False)
    assert _sale_months(held) == [3]
    assert held.months[2].sales_revenue == pytest.approx(
        10.0 * _kg(11, young_buyers) * FESTIVAL, rel=1e-12
    )
    assert held.months[2].festival_sales_head == pytest.approx(10.0)
    # The window still bounds the hold: 6 months to the festival > 5.
    far = _toy([_buy(1, 10.0, SALE_AGE - 1)], festival_months=[7])
    assert _sale_months(run_simulation(far, with_break_even=False)) == [1]
    # And a 2-month hold can never carry a 9-month finisher to 12.
    short = _toy([_buy(1, 10.0, SALE_AGE - 1)], festival_months=[4], hold=2)
    assert _sale_months(run_simulation(short, with_break_even=False)) == [1]


def test_min_age_zero_with_scope_all_reproduces_the_old_young_stock_prices() -> None:
    """``festival_min_age_months=0`` with ``festival_uplift_scope='all'`` gives
    every young-stock sale in a festival month the festival price and holds
    every male the window reaches, as model 3.7.0 did. The pinned figures are
    3.7.0's own annual meat revenue for the default reference unit (50 does,
    2 bucks, Aug 2026 start) at a 2- and a 5-month hold, read from that
    engine before this change; the young-stock side is unchanged to the last
    rounding, so they hold to 1e-12. (Culls are not part of the old
    behaviour: under 'all' a cull doe sold in a festival month now takes
    the uplift too, so only the meat line is compared.)"""
    pre_fix = {
        2: [
            103544.8617487956,
            707894.9635581864,
            676754.7508375257,
            626127.550436625,
            620846.4421848465,
            735363.6355006666,
            824668.3749342948,
            820840.9469624627,
            839548.9307868602,
            871767.7784402475,
        ],
        5: [
            103544.8617487956,
            758921.5937655572,
            731414.7601821012,
            677705.6690067726,
            673158.5636013661,
            797589.9771015373,
            887346.2636261577,
            894005.3259850657,
            916570.164702888,
            949604.1445355193,
        ],
    }
    for hold, meat in pre_fix.items():
        a = SimulationAssumptions()
        a.sales.festival_hold_months = hold
        a.sales.festival_min_age_months = 0
        a.sales.festival_uplift_scope = "all"
        result = run_simulation(a, with_break_even=False)
        assert [row.meat_revenue for row in result.annual_pl] == pytest.approx(meat, rel=1e-12)


def test_every_festival_month_sale_takes_the_full_uplift_only_when_every_animal_qualifies() -> None:
    """The structural form of the same promise on the default unit: with the
    uplift at 0 the run sells the same animals in the same months (the hold
    rule never reads the uplift), so each festival month's meat revenue
    under min age 0 and scope 'all' is exactly 1.35 times it. Under the
    default rule only the eligible share of a festival month's sales takes
    it, so the ratio falls between 1 and 1.35."""

    def run(**sales: Any) -> SimulationResult:
        a = SimulationAssumptions()
        for name, value in sales.items():
            setattr(a.sales, name, value)
        return run_simulation(a, with_break_even=False)

    festival = active_festival_months(SimulationAssumptions())
    legacy = run(festival_min_age_months=0, festival_uplift_scope="all")
    legacy_flat = run(festival_min_age_months=0, festival_uplift_scope="all", eid_price_uplift=0.0)
    gated = run()
    gated_flat = run(eid_price_uplift=0.0)
    ratios = []
    for month in festival:
        old, old_flat = legacy.months[month - 1], legacy_flat.months[month - 1]
        if old_flat.sales_revenue > 0.0:
            assert old.sales_revenue / old_flat.sales_revenue == pytest.approx(1.35, rel=1e-12)
            assert old.festival_sales_head == pytest.approx(old.sales_head + old.culls_head)
        new, new_flat = gated.months[month - 1], gated_flat.months[month - 1]
        if new_flat.sales_revenue > 0.0:
            ratios.append(new.sales_revenue / new_flat.sales_revenue)
    assert ratios and all(1.0 <= ratio <= 1.35 + 1e-12 for ratio in ratios)
    assert any(ratio > 1.0 for ratio in ratios)  # the held 12-14-month males
    assert any(ratio < 1.35 - 1e-9 for ratio in ratios)  # 9-month finishers, doelings


# ---------------------------------------------------------------------------
# Culls follow the scope
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("scope", "festival", "buck_uplift", "doe_uplift", "festival_head"),
    [
        ("males", [1], 1.35, 1.0, 1.0),
        ("all", [1], 1.35, 1.35, 2.0),
        ("males", [2], 1.0, 1.0, 0.0),
    ],
    ids=["males-scope", "all-scope", "no-festival"],
)
def test_a_cull_buck_takes_the_uplift_under_males_and_a_cull_doe_only_under_all(
    scope: str, festival: list[int], buck_uplift: float, doe_uplift: float, festival_head: float
) -> None:
    """An ordered sale of one adult buck and one adult doe in month 1: a
    spent buck is well past a year and qualifies for Qurbani, so in a
    festival month he takes the uplift on the cull price (₹240/kg x 35 kg x
    1.35 = ₹11,340); a cull doe (₹220/kg x 33 kg = ₹7,260) takes it only
    under 'all'. The pre-fix engine never uplifted a cull."""
    a = _toy(
        [
            {"month": 1, "kind": "sale", "animal_class": "buck", "count": 1.0},
            {"month": 1, "kind": "sale", "animal_class": "doe", "count": 1.0},
        ],
        festival_months=festival,
        herd={"does": 1, "bucks": 1},
        sales={"festival_uplift_scope": scope},
    )
    result = run_simulation(a, with_break_even=False)
    month = result.months[0]
    fills = {fill.animal_class: fill for fill in month.event_fills}
    assert fills["buck"].price_per_head == pytest.approx(240.0 * 35.0 * buck_uplift, rel=1e-12)
    assert fills["doe"].price_per_head == pytest.approx(220.0 * 33.0 * doe_uplift, rel=1e-12)
    assert month.culls_head == pytest.approx(2.0)
    assert month.cull_revenue == pytest.approx(
        240.0 * 35.0 * buck_uplift + 220.0 * 33.0 * doe_uplift, rel=1e-12
    )
    assert month.festival_sales_head == pytest.approx(festival_head)


@pytest.mark.parametrize(("scope", "uplift"), [("males", 1.0), ("all", 1.35)])
def test_the_rate_cull_of_does_in_a_festival_month_follows_the_scope(
    scope: str, uplift: float
) -> None:
    """Rate culls start in month 13; with month 13 a festival month they
    take the uplift only under 'all'. No buck, so no service and no
    repeat-breeder cull: the month's culls are the rate cull alone."""
    a = _toy(
        [],
        festival_months=[13],
        horizon=13,
        herd={"does": 10},
        culling={"doe_cull_rate_annual": 0.2},
        sales={"festival_uplift_scope": scope},
    )
    month = run_simulation(a, with_break_even=False).months[12]
    assert month.culls_head > 0.0
    assert month.cull_revenue == pytest.approx(month.culls_head * 220.0 * 33.0 * uplift, rel=1e-12)
    assert month.festival_sales_head == pytest.approx(month.culls_head if uplift > 1.0 else 0.0)


def test_the_buck_rotation_cull_in_a_festival_month_takes_the_uplift() -> None:
    """A one-year rotation culls the standing battery in month 12; month 12 is
    the festival, so both spent bucks sell at ₹240 x 35 kg x 1.35."""
    a = _toy(
        [],
        festival_months=[12],
        herd={"bucks": 2, "auto_purchase_bucks": True},
        culling={"buck_rotation_years": 1},
    )
    month = run_simulation(a, with_break_even=False).months[11]
    assert month.culls_head == pytest.approx(2.0)
    assert month.cull_revenue == pytest.approx(2.0 * 240.0 * 35.0 * 1.35, rel=1e-12)
    assert month.festival_sales_head == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# Ordered sales in a festival month take the held pen first
# ---------------------------------------------------------------------------
def test_an_ordered_male_grower_sale_in_a_festival_month_takes_the_held_pen_first() -> None:
    """Ten males finish at 9 in month 1 and are held for the month-4 festival
    (12 by then). In month 4 five more growers (7 months old) are bought and
    six male growers are ordered sold. The order takes the held pen first, at
    the age it reaches in the festival month (12) and the festival price,
    exactly what the festival sale of the pen books for the other four; the
    younger chain is left to finish in month 6 at the base price. The pre-fix
    engine drew the chain first and sold 7-month males into the order."""
    a = _toy(
        [
            _buy(1, 10.0, SALE_AGE - 1),
            _buy(4, 5.0, 7),
            {"month": 4, "kind": "sale", "animal_class": "male_grower", "count": 6.0},
        ],
        festival_months=[4],
    )
    result = run_simulation(a, with_break_even=False)
    month = result.months[3]
    fill = next(fill for fill in month.event_fills if fill.kind == "sale")
    assert fill.filled == pytest.approx(6.0)
    assert fill.price_per_head == pytest.approx(_kg(12, a) * FESTIVAL, rel=1e-12)
    # Six by the order and the other four by the festival sale of the pen.
    assert month.sales_head == pytest.approx(10.0)
    assert month.sales_revenue == pytest.approx(10.0 * _kg(12, a) * FESTIVAL, rel=1e-12)
    assert month.festival_sales_head == pytest.approx(10.0)
    # The five bought at 7 in month 4 age to 8 that month and finish at 9 in
    # month 5, with no festival ahead: base price.
    assert _sale_months(result) == [4, 5]
    assert result.months[4].sales_head == pytest.approx(5.0)
    assert result.months[4].sales_revenue == pytest.approx(5.0 * _kg(9, a) * BASE, rel=1e-12)


def test_outside_a_festival_month_an_ordered_sale_still_takes_the_chain_first() -> None:
    """Between the finish and the festival the held males are kept for it: an
    order in month 2 takes the chain (bought at 7 that month) first and only
    then the pen, at the pen's start-of-month age and the base price."""
    a = _toy(
        [
            _buy(1, 10.0, SALE_AGE - 1),
            _buy(2, 2.0, 7),
            {"month": 2, "kind": "sale", "animal_class": "male_grower", "count": 4.0},
        ],
        festival_months=[4],
    )
    month = run_simulation(a, with_break_even=False).months[1]
    fill = next(fill for fill in month.event_fills if fill.kind == "sale")
    assert fill.filled == pytest.approx(4.0)
    # Two chain males at 7 and two held males at 9 (their age at the start
    # of month 2), all at the base price.
    assert fill.price_per_head == pytest.approx(
        (2.0 * _kg(7, a) + 2.0 * _kg(9, a)) / 4.0 * BASE, rel=1e-12
    )
    assert month.festival_sales_head == 0.0


def test_a_planner_bakrid_target_fills_from_eligible_held_males_at_the_festival_price() -> None:
    """The Planner turns a sale target into an ordered sale: a male-grower
    target in the Bakrid month fills from the males held to Qurbani age and
    is priced like the festival sale of the pen."""
    a = _toy([_buy(1, 10.0, SALE_AGE - 1)], festival_months=[4])
    report = build_plan_report(
        a,
        [SaleTarget(month=4, animal_class="male_grower", count=8.0)],
        close_gaps_enabled=False,
    )
    fill = report.before.targets[0]
    assert fill.met
    assert fill.filled == pytest.approx(8.0)
    assert fill.price_per_head == pytest.approx(_kg(12, a) * FESTIVAL, rel=1e-12)
    assert fill.revenue == pytest.approx(8.0 * _kg(12, a) * FESTIVAL, rel=1e-12)


# ---------------------------------------------------------------------------
# What a run reports
# ---------------------------------------------------------------------------
def test_each_month_records_the_base_price_and_the_head_sold_at_the_festival_price() -> None:
    a = SimulationAssumptions()
    result = run_simulation(a, with_break_even=False)
    festival = set(active_festival_months(a))
    for row in result.months:
        # The engine fills the base price on every row it builds.
        assert row.base_meat_price_per_kg is not None
        if row.month in festival:
            assert row.meat_price_per_kg == pytest.approx(
                row.base_meat_price_per_kg * 1.35, rel=1e-12
            )
        else:
            assert row.meat_price_per_kg == row.base_meat_price_per_kg
            assert row.festival_sales_head == 0.0
    # The default 5-month hold carries 9-month finishers to 12-14 months, so
    # the reference unit does sell Qurbani-age males at Bakrid.
    assert sum(result.months[month - 1].festival_sales_head for month in festival) > 0.0


_NO_ELIGIBLE = (
    "Bakrid pricing is on, but none of the animals it applies to (males at least 12 months "
    "old) sells in a festival month, so the premium adds nothing to this plan."
)
_SHORT_HOLD = (
    "A festival hold of 2 month(s) holds no male: males finishing at 9 months need a hold of "
    "at least 3 months to be 12 months old at the festival."
)


def test_a_run_that_sells_no_qualifying_animal_at_bakrid_says_so() -> None:
    """Every saved scenario stored the old 2-month hold, which can no longer
    carry a 9-month finisher to 12: such a run books no Bakrid premium on
    young stock, and the run's warnings (and the report's risks) say why."""
    old_hold = SimulationAssumptions()
    old_hold.sales.festival_hold_months = 2
    result = run_simulation(old_hold, with_break_even=False)
    assert sum(row.festival_sales_head for row in result.months) == 0.0
    assert _NO_ELIGIBLE in result.warnings
    assert _SHORT_HOLD in result.warnings
    risks = next(section for section in result.narrative_report if section.key == "risks")
    assert _NO_ELIGIBLE in risks.paragraphs and _SHORT_HOLD in risks.paragraphs

    default = run_simulation(SimulationAssumptions(), with_break_even=False)
    assert _NO_ELIGIBLE not in default.warnings
    assert not any("holds no male" in warning for warning in default.warnings)
    # No festival at all: nothing to warn about.
    none = SimulationAssumptions()
    none.sales.festival_sale_months = []
    none.sales.festival_hold_months = 2
    quiet = run_simulation(none, with_break_even=False)
    assert not any("Bakrid pricing is on" in warning for warning in quiet.warnings)
    assert not any("holds no male" in warning for warning in quiet.warnings)


def test_the_report_counts_only_the_head_sold_at_the_bakrid_price() -> None:
    a = SimulationAssumptions()
    result = run_simulation(a, with_break_even=False)
    revenue = next(section for section in result.narrative_report if section.key == "revenue_mix")
    festival = active_festival_months(a)
    head = sum(result.months[month - 1].festival_sales_head for month in festival)
    all_head = sum(result.months[month - 1].sales_head for month in festival)
    assert 0.0 < head < all_head  # 9-month finishers in festival months do not count
    sentence = next(p for p in revenue.paragraphs if p.startswith("Bakrid pricing"))
    assert sentence.startswith(
        "Bakrid pricing (+35% on the base rate) applies in May 2027 (month 10), "
    )
    assert sentence.endswith(
        f" to males at least 12 months old; {head:.0f} such head sell inside them."
    )
    assert revenue.figures["festival_sales_head"] == pytest.approx(head)
    assert revenue.figures["festival_min_age_months"] == 12.0
    assert revenue.figures["festival_uplift_scope"] == "males"

    old_hold = SimulationAssumptions()
    old_hold.sales.festival_hold_months = 2
    old = run_simulation(old_hold, with_break_even=False)
    revenue = next(section for section in old.narrative_report if section.key == "revenue_mix")
    sentence = next(p for p in revenue.paragraphs if p.startswith("Bakrid pricing"))
    assert sentence.endswith(
        " to males at least 12 months old, but no such animal sells in those months — timing "
        "sales into the festival is the single largest pricing lever available."
    )


@pytest.mark.parametrize(
    ("scope", "minimum", "phrase"),
    [
        ("all", 12, "animals at least 12 months old"),
        ("males", 0, "males of any age"),
        ("all", 0, "animals of any age"),
        ("males", 1, "males at least 1 month old"),
    ],
)
def test_the_report_names_who_the_bakrid_price_applies_to(
    scope: Literal["males", "all"], minimum: int, phrase: str
) -> None:
    a = SimulationAssumptions()
    a.sales.festival_uplift_scope = scope
    a.sales.festival_min_age_months = minimum
    result = run_simulation(a, with_break_even=False)
    revenue = next(section for section in result.narrative_report if section.key == "revenue_mix")
    sentence = next(p for p in revenue.paragraphs if p.startswith("Bakrid pricing"))
    assert f" to {phrase}; " in sentence
