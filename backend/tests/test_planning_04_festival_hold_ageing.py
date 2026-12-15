"""planning-04 (be-simulation-economics-2): males held for a festival are priced
at the age they reach in the sale month.

The engine's age rule for the grower chain is "age with the month, then sell":
a male who graduates in month t was fed in month t-1 at age sale_age-1 and is
priced at the sale-age weight. The festival holding pen used to break that
rule: in the festival month it was sold BEFORE it aged, so a male held d
months ate d months of grower ration but was credited only d-1 months of
growth. A one-month hold cost a month of feed for no weight at all.

These are pure engine tests on a herd that holds nothing but the purchased
male growers: no does, no bucks, every mortality rate zero and flat prices, so
each head, kilogram and ration below can be derived by hand from the weight
curve. The start month (February 2051) lies past the embedded Bakrid calendar,
so the explicit festival_sale_months list is the user's own and is kept as
written.
"""

import json
from typing import Any

import pytest

from app.simulation.assumptions import SimulationAssumptions
from app.simulation.engine import male_weight_at_age, run_simulation
from app.simulation.feed import class_feed
from app.simulation.results import SimulationResult

SALE_AGE = 9


def _males_only(
    events: list[dict[str, Any]],
    *,
    festival_months: list[int] | None,
    hold: int,
    eid_month: int = 0,
) -> SimulationAssumptions:
    payload: dict[str, Any] = {
        "meta": {"horizon_months": 12, "start_year_month": "2051-02"},
        "herd": {"does": 0, "bucks": 0, "auto_purchase_bucks": False},
        "growth": {"sale_age_months": SALE_AGE},
        "reproduction": {"conception_rate": 0.0},
        "mortality": {
            "kid_pre_weaning": 0.0,
            "kid_post_weaning": 0.0,
            "grower": 0.0,
            "adult": 0.0,
        },
        "culling": {"doe_cull_rate_annual": 0.0, "buck_rotation_years": 10},
        "sales": {
            "festival_sale_months": festival_months,
            "festival_hold_months": hold,
            # planning-02's Qurbani age gate off (0: every male the window
            # reaches is held, as before): these tests pin how the hold ages
            # and prices the pen, which the gate does not change; holds of
            # 1-2 months would otherwise carry these 9-month finishers only to
            # 10-11 months and hold nobody (test_planning_02_qurbani_age.py
            # pins the gate).
            "festival_min_age_months": 0,
            "eid_month": eid_month,
            "monthly_meat_price_multipliers": [1.0] * 12,
            "annual_livestock_price_growth_rate": 0.0,
        },
        "events": events,
    }
    a = SimulationAssumptions.model_validate_json(json.dumps(payload))
    # An explicit list is the user's own and None stays None: the embedded
    # Bakrid calendar has no 2051 entry to derive or re-anchor.
    assert a.sales.festival_sale_months == festival_months
    assert a.sales.festival_months_anchor is None
    return a


def _buy(month: int, count: float, age: int) -> dict[str, Any]:
    return {
        "month": month,
        "kind": "purchase",
        "animal_class": "male_grower",
        "count": count,
        "age_months": age,
    }


def _kg_per_head(result: SimulationResult, month: int) -> float:
    row = result.months[month - 1]
    return row.sales_revenue / row.sales_head / row.meat_price_per_kg


@pytest.mark.parametrize(("hold", "sold_kg"), [(1, 25.85), (2, 27.06), (3, 28.16)])
def test_each_month_of_festival_hold_is_fed_and_credited_as_growth(
    hold: int, sold_kg: float
) -> None:
    """Ten males bought at age 8 in month 1 graduate at the sale age of 9 in
    month 1. With the festival ``hold`` months later and a ``hold``-month
    window they are held, fed the grower ration in months 1..hold at ages
    9..8+hold, and sold in festival month 1+hold at age 9+hold: exactly one
    month of growth for every month of feed. The pre-fix engine sold them at
    age 8+hold, one month of growth short.

    This is the audit's own probe (be-simulation-economics-2, "Probe2"). On
    the default stall-fed curve (23.5, 24.6 and 25.6 kg at 10, 11 and 12
    months) plus the 10% young-male premium, the held males weigh 25.85,
    27.06 and 28.16 kg; the pre-fix engine sold them at 24.42, 25.85 and
    27.06 kg, the weights of the month before."""
    festival = 1 + hold
    a = _males_only([_buy(1, 10.0, SALE_AGE - 1)], festival_months=[festival], hold=hold)
    result = run_simulation(a, with_break_even=False)
    g = a.growth
    buck_w = g.adult_weight_buck_kg

    # Zero mortality: all ten survive the hold and sell in the festival month.
    assert [row.month for row in result.months if row.sales_head] == [festival]
    assert result.months[festival - 1].sales_head == pytest.approx(10.0)
    assert _kg_per_head(result, festival) == pytest.approx(
        male_weight_at_age(SALE_AGE + hold, g, buck_w), rel=1e-12
    )
    assert _kg_per_head(result, festival) == pytest.approx(sold_kg, rel=1e-12)
    assert _kg_per_head(result, festival) > male_weight_at_age(SALE_AGE + hold - 1, g, buck_w)

    # The feed side of the same hold (unchanged by planning-04): the pen eats
    # the grower ration in each held month at that month's age, and nothing
    # in the festival month, when it is sold before the ration is booked.
    for month in range(1, festival):
        ration = class_feed(
            10.0,
            male_weight_at_age(SALE_AGE + month - 1, g, buck_w),
            a.feed.dmi_grower,
            a.feed.concentrate_share_grower,
            a.feed,
        )
        assert result.months[month - 1].feed_concentrate_kg == pytest.approx(
            ration.concentrate_kg, rel=1e-12
        )
    assert result.months[festival - 1].feed_concentrate_kg == pytest.approx(0.0)


def test_cohorts_of_different_ages_sold_in_one_festival_month_keep_their_own_weights() -> None:
    """Two cohorts a month apart in age, both sold in the same festival month:
    ten males finish in month 1 and are held one month, five more are bought a
    month younger and finish in the festival month itself (month 2), when
    finishing males are sold at once. The held ten are a month older and must
    be priced a month heavier; the pre-fix engine priced both cohorts at the
    sale-age weight."""
    a = _males_only(
        [_buy(1, 10.0, SALE_AGE - 1), _buy(2, 5.0, SALE_AGE - 1)],
        festival_months=[2],
        hold=1,
    )
    result = run_simulation(a, with_break_even=False)
    g = a.growth
    buck_w = g.adult_weight_buck_kg
    month2 = result.months[1]
    assert result.months[0].sales_head == pytest.approx(0.0)
    assert month2.sales_head == pytest.approx(15.0)
    assert month2.sales_revenue == pytest.approx(
        (
            10.0 * male_weight_at_age(SALE_AGE + 1, g, buck_w)
            + 5.0 * male_weight_at_age(SALE_AGE, g, buck_w)
        )
        * month2.meat_price_per_kg,
        rel=1e-12,
    )
    assert month2.sales_revenue > 15.0 * male_weight_at_age(SALE_AGE, g, buck_w) * (
        month2.meat_price_per_kg
    )


def test_an_ordered_grower_sale_in_the_festival_month_takes_the_pen_at_its_festival_age() -> None:
    """In the festival month an ordered male-grower sale takes the holding pen
    first and prices it like the festival sale of the pen: at the age it
    reaches that month (planning-02). Outside the festival month step-0
    orders keep the start-of-month convention (planning-04).

    Ten males finish in month 1 at age 9 and are held for a month-3 festival
    (hold 2). They age to 10 in month 2. In month 3 an ordered sale of four
    male growers takes four from the pen at the 11 months it reaches in the
    festival month; the other six age to 11 and the festival sale of the pen
    sells them, so all ten go at the 11-month weight and the festival price.
    (Re-baselined in planning-02: planning-04 priced the four at the 10
    months the pen started the month with, so a Planner Bakrid target booked
    a month less weight than the festival sale of the same animals.)"""
    sale = {"month": 3, "kind": "sale", "animal_class": "male_grower", "count": 4.0}
    a = _males_only([_buy(1, 10.0, SALE_AGE - 1), sale], festival_months=[3], hold=2)
    result = run_simulation(a, with_break_even=False)
    g = a.growth
    buck_w = g.adult_weight_buck_kg
    month3 = result.months[2]
    fill = next(f for f in month3.event_fills if f.kind == "sale")
    assert fill.filled == pytest.approx(4.0)
    assert fill.price_per_head == pytest.approx(
        male_weight_at_age(SALE_AGE + 2, g, buck_w) * month3.meat_price_per_kg, rel=1e-12
    )
    assert month3.sales_head == pytest.approx(10.0)
    assert month3.sales_revenue == pytest.approx(
        10.0 * male_weight_at_age(SALE_AGE + 2, g, buck_w) * month3.meat_price_per_kg,
        rel=1e-12,
    )


def test_a_pen_still_held_when_the_horizon_ends_is_valued_at_its_aged_weight() -> None:
    """A hold the horizon cuts short never reaches its festival: the pen is
    carried in the closing stock value at the age it has reached, as before
    (non-festival months were already aged correctly; this guards them).

    The legacy recurring calendar month (eid_month, February) puts the next
    festival in month 13, past the 12-month horizon. Ten males bought at age 8
    in month 10 finish at age 9 that month and are held (hold 3); they age to
    10 in month 11 and 11 in month 12, and the run closes with them valued at
    the deseasonalized base meat price. With no capitalized breeding stock the
    terminal livestock line is that closing value times the realization
    fraction."""
    a = _males_only([_buy(10, 10.0, SALE_AGE - 1)], festival_months=None, hold=3, eid_month=2)
    result = run_simulation(a, with_break_even=False)
    g = a.growth
    assert all(row.sales_head == 0.0 for row in result.months)
    assert result.months[-1].total_herd == pytest.approx(10.0)
    assert a.finance.include_terminal_value
    assert result.terminal_value_breakdown.breeding_stock == pytest.approx(0.0)
    assert result.terminal_value_breakdown.livestock == pytest.approx(
        10.0
        * male_weight_at_age(SALE_AGE + 2, g, g.adult_weight_buck_kg)
        * a.sales.meat_price_per_kg
        * a.finance.terminal_livestock_realization_fraction,
        rel=1e-12,
    )
