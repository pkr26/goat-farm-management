"""Independent tests for planning-04 (be-simulation-economics-2): males held for
a festival are priced at the age they reach in the sale month.

The finding: in step 1 the engine sold the festival holding pen BEFORE it aged
it, so a male held d months ate d months of grower ration but was credited
only d-1 months of growth; a one-month hold was a month of feed for nothing,
and a held cohort sold at the same kg as a cohort a month younger finishing
in the festival month. The fix ages the pen first, then sells it: the same
"age with the month, then sell" rule the grower chain's graduation uses.
Step-0 ordered sales keep their documented start-of-month convention outside
the festival month; in it (planning-02) they take the pen first, priced like
the festival sale of the pen.

The oracle here is the weight curve itself, read through
male_weight_at_age(): every revenue below is derived by hand as heads x kg x
the row's own meat price. The herds hold nothing but bought-in males (no does,
no bucks, flat prices, zero price growth), so each head and kilogram can be
traced. The insured stock value is a second, independent window on the pen:
young stock is insured at its live weight times the deseasonalized base price
(insurance_pct / 12 of it each month), so the pen's kilograms at the end of
every month can be read back from the insurance line. February 2051 lies past
the embedded Bakrid calendar, so an explicit festival_sale_months list is the
user's own and is kept as written.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

import app.api._run_limits as run_limits
from app.simulation.assumptions import SimulationAssumptions
from app.simulation.engine import (
    male_weight_at_age,
    monthly_mortality_rate,
    run_simulation,
)
from app.simulation.feed import class_feed
from app.simulation.results import MonthlyRow, SimulationResult

from .conftest import owner_with_farm
from .type_helpers import JsonObject, json_object

BASE_PRICE = 370.0
START = "2051-02"


@pytest.fixture(autouse=True)
def _fresh_run_budget() -> Iterator[None]:
    """The API tests below run several simulations and plans; start each test
    from an empty in-process run budget so no other test's spend leaks in."""
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()
    yield
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()


def _payload(
    events: list[dict[str, Any]],
    *,
    festival: list[int] | None,
    hold: int,
    sale_age: int = 9,
    horizon: int = 12,
    grower_mortality: float = 0.0,
    uplift: float = 0.0,
    regime: str = "stall_fed",
    conception_rate: float = 0.0,
) -> dict[str, Any]:
    """A males-only herd: no does or bucks, zero mortality unless asked, flat
    monthly prices and no price growth. ``uplift`` 0 makes the festival price
    equal the base price, so a hold's revenue change is weight alone. With no
    does, ``conception_rate`` breeds nothing (the Planner only needs it above
    zero to work a requirement chain backward)."""
    return {
        "meta": {"horizon_months": horizon, "start_year_month": START},
        "herd": {"does": 0, "bucks": 0, "auto_purchase_bucks": False},
        "growth": {"growth_regime": regime, "sale_age_months": sale_age},
        "reproduction": {"conception_rate": conception_rate},
        "mortality": {
            "kid_pre_weaning": 0.0,
            "kid_post_weaning": 0.0,
            "grower": grower_mortality,
            "adult": 0.0,
        },
        "culling": {"doe_cull_rate_annual": 0.0, "buck_rotation_years": 10},
        "sales": {
            "meat_price_per_kg": BASE_PRICE,
            "festival_sale_months": festival,
            "festival_hold_months": hold,
            # planning-02's Qurbani age gate off (0: every male the window
            # reaches is held and qualifies, as before): these tests pin how
            # the hold ages and prices the pen, which the gate does not
            # change (test_planning_02_qurbani_age.py pins the gate).
            "festival_min_age_months": 0,
            "eid_price_uplift": uplift,
            "monthly_meat_price_multipliers": [1.0] * 12,
            "annual_livestock_price_growth_rate": 0.0,
        },
        "events": events,
    }


def _assumptions(payload: dict[str, Any]) -> SimulationAssumptions:
    a = SimulationAssumptions.model_validate_json(json.dumps(payload))
    # The list is the user's own: no embedded Bakrid entry exists for 2051.
    assert a.sales.festival_sale_months == payload["sales"]["festival_sale_months"]
    assert a.sales.festival_months_anchor is None
    return a


def _run(payload: dict[str, Any]) -> tuple[SimulationAssumptions, SimulationResult]:
    a = _assumptions(payload)
    return a, run_simulation(a, with_break_even=False)


def _finisher(month: int, count: float, sale_age: int) -> dict[str, Any]:
    """Males bought one month short of the sale age, so they finish (graduate)
    in the purchase month itself. With sale age 6 the grower chain is empty:
    a 5-month weaner leaves the weaner class straight into graduation."""
    if sale_age == 6:
        return {
            "month": month,
            "kind": "purchase",
            "animal_class": "male_weaner",
            "count": count,
            "age_months": 5,
        }
    return {
        "month": month,
        "kind": "purchase",
        "animal_class": "male_grower",
        "count": count,
        "age_months": sale_age - 1,
    }


def _sale(month: int, count: float) -> dict[str, Any]:
    return {"month": month, "kind": "sale", "animal_class": "male_grower", "count": count}


def _w(a: SimulationAssumptions, age: int) -> float:
    return male_weight_at_age(age, a.growth, a.growth.adult_weight_buck_kg)


def _kg_per_head(row: MonthlyRow) -> float:
    return row.sales_revenue / row.sales_head / row.meat_price_per_kg


def _insured_kg(a: SimulationAssumptions, row: MonthlyRow) -> float:
    """Live kg of the young stock standing at the end of ``row``'s month, read
    back from the insurance line (flat prices: the deseasonalized base price is
    the base meat price itself)."""
    return row.insurance_cost / (a.costs.insurance_pct_stock_value_annual / 12.0 * BASE_PRICE)


def _grower_concentrate(a: SimulationAssumptions, heads: float, age: int) -> float:
    return class_feed(
        heads,
        _w(a, age),
        a.feed.dmi_grower,
        a.feed.concentrate_share_grower,
        a.feed,
    ).concentrate_kg


# (growth regime, sale age, hold months). The cases first kept sale_age + hold
# at 19 months or less, because the young-male curve then overshot the adult
# buck from about 20 months and fell back to it at 24 (be-simulation-economics-6).
# planning-17 fixed that shape: past 12 months a male grows in a straight line
# to the buck and never passes it, so the curve rises month on month to 24
# months and the last two cases hold males to 22 and 24 months. (Before
# planning-17 the 20-month finisher held to 24 months sold lighter than at
# once: 35.0 kg against 35.05 kg.)
_GROWTH_CASES = [
    ("stall_fed", 6, 1),
    ("stall_fed", 6, 3),
    ("stall_fed", 8, 2),
    ("stall_fed", 9, 1),
    ("stall_fed", 12, 1),
    ("stall_fed", 12, 4),
    ("stall_fed", 15, 2),
    ("stall_fed", 17, 2),
    ("semi_intensive", 6, 2),
    ("semi_intensive", 9, 1),
    ("semi_intensive", 9, 3),
    ("semi_intensive", 12, 2),
    ("semi_intensive", 16, 3),
    ("stall_fed", 18, 4),
    ("stall_fed", 20, 4),
]


@pytest.mark.parametrize(("regime", "sale_age", "hold"), _GROWTH_CASES)
def test_each_held_month_is_fed_once_and_credited_once_as_growth(
    regime: str, sale_age: int, hold: int
) -> None:
    """Eight males finish in month 2. Control: no hold, so they sell in month 2
    at the sale-age weight and are never fed. Held: the festival is ``hold``
    months later, so they are fed the grower ration in months 2..1+hold at
    ages sale_age..sale_age+hold-1 and sell in the festival month at age
    sale_age+hold. With a zero festival uplift both runs sell at the same
    ₹/kg, so the hold's whole revenue gain is the growth of exactly ``hold``
    months: one month of growth per month of feed. The pre-fix engine sold the
    held pen at sale_age+hold-1 (one month short)."""
    finish = 2
    festival = finish + hold
    events = [_finisher(finish, 8.0, sale_age)]
    a, held = _run(
        _payload(events, festival=[festival], hold=hold, sale_age=sale_age, regime=regime)
    )
    _, now = _run(_payload(events, festival=[festival], hold=0, sale_age=sale_age, regime=regime))

    sold_now = now.months[finish - 1]
    assert sold_now.sales_head == pytest.approx(8.0)
    assert _kg_per_head(sold_now) == pytest.approx(_w(a, sale_age), rel=1e-12)
    assert sold_now.feed_concentrate_kg == pytest.approx(0.0)

    assert [row.month for row in held.months if row.sales_head] == [festival]
    sold_held = held.months[festival - 1]
    assert sold_held.sales_head == pytest.approx(8.0)
    assert sold_held.meat_price_per_kg == pytest.approx(sold_now.meat_price_per_kg)
    assert _kg_per_head(sold_held) == pytest.approx(_w(a, sale_age + hold), rel=1e-12)
    # Strictly heavier than an immediate sale, and heavier than the pre-fix
    # price (the weight one month earlier).
    assert _kg_per_head(sold_held) > _kg_per_head(sold_now)
    assert _kg_per_head(sold_held) > _w(a, sale_age + hold - 1)
    assert sold_held.sales_revenue - sold_now.sales_revenue == pytest.approx(
        8.0 * (_w(a, sale_age + hold) - _w(a, sale_age)) * BASE_PRICE, rel=1e-9
    )

    # Feed side: exactly ``hold`` months of grower ration, one per month of
    # growth credited, at the pen's age each month; none in the festival month.
    fed_months = [row.month for row in held.months if row.feed_concentrate_kg > 0.0]
    assert fed_months == list(range(finish, festival))
    for offset in range(hold):
        row = held.months[finish - 1 + offset]
        assert row.feed_concentrate_kg == pytest.approx(
            _grower_concentrate(a, 8.0, sale_age + offset), rel=1e-12
        )
        assert _insured_kg(a, row) == pytest.approx(8.0 * _w(a, sale_age + offset), rel=1e-9)
    assert held.months[festival - 1].total_herd == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("sale_age", "finish_month"),
    [
        # Sale age 6 leaves the grower chain empty: opening growers stand at
        # the graduation boundary and finish in month 1.
        (6, 1),
        # Sale age 9: opening growers are placed mid-chain at age 6 + 3 // 2
        # = 7, age to 8 in month 1 and finish at 9 in month 2.
        (9, 2),
    ],
    ids=["boundary-stock", "mid-chain-stock"],
)
def test_opening_male_growers_held_for_bakrid_sell_a_month_on(
    sale_age: int, finish_month: int
) -> None:
    """The opening herd's male growers (not a purchase event) reach the hold
    by the same graduation, including the sale-age-6 boundary stock that
    never enters a chain. Held one month for the next month's festival, they
    sell at the weight one month past the sale age; sold at once, at the
    sale-age weight."""
    festival = finish_month + 1

    def run(hold: int) -> tuple[SimulationAssumptions, SimulationResult]:
        payload = _payload([], festival=[festival], hold=hold, sale_age=sale_age)
        payload["herd"]["male_growers"] = 7
        return _run(payload)

    a, held = run(1)
    _, now = run(0)
    assert [row.month for row in now.months if row.sales_head] == [finish_month]
    assert _kg_per_head(now.months[finish_month - 1]) == pytest.approx(_w(a, sale_age), rel=1e-12)
    assert [row.month for row in held.months if row.sales_head] == [festival]
    sold = held.months[festival - 1]
    assert sold.sales_head == pytest.approx(7.0)
    assert _kg_per_head(sold) == pytest.approx(_w(a, sale_age + 1), rel=1e-12)
    assert held.months[finish_month - 1].feed_concentrate_kg == pytest.approx(
        _grower_concentrate(a, 7.0, sale_age), rel=1e-12
    )


def test_a_mixed_age_pen_ages_once_a_month_and_each_cohort_sells_at_its_own_age() -> None:
    """Three cohorts finish at sale age 9 in months 1, 2 and 3 and are held
    for a month-4 festival (hold 3). The insured pen must age by exactly one
    month every month (10 x w9; then 10 x w10 + 6 x w9; then 10 x w11 + 6 x w10
    + 3 x w9), and in the festival month each cohort sells at the age it has
    reached by then: 12, 11 and 10. The pre-fix engine sold them at 11, 10 and
    9, pricing the youngest cohort at the weight it finished at."""
    events = [_finisher(1, 10.0, 9), _finisher(2, 6.0, 9), _finisher(3, 3.0, 9)]
    a, result = _run(_payload(events, festival=[4], hold=3))
    months = result.months
    assert _insured_kg(a, months[0]) == pytest.approx(10.0 * _w(a, 9), rel=1e-9)
    assert _insured_kg(a, months[1]) == pytest.approx(10.0 * _w(a, 10) + 6.0 * _w(a, 9), rel=1e-9)
    assert _insured_kg(a, months[2]) == pytest.approx(
        10.0 * _w(a, 11) + 6.0 * _w(a, 10) + 3.0 * _w(a, 9), rel=1e-9
    )
    assert [row.sales_head for row in months[:4]] == pytest.approx([0.0, 0.0, 0.0, 19.0])
    festival = months[3]
    assert festival.sales_revenue == pytest.approx(
        (10.0 * _w(a, 12) + 6.0 * _w(a, 11) + 3.0 * _w(a, 10)) * festival.meat_price_per_kg,
        rel=1e-12,
    )
    # Hand-derived on the default stall-fed curve (+10% young-male premium):
    # 10 x 28.16 + 6 x 27.06 + 3 x 25.85 = 521.51 kg at ₹370 = ₹192,958.70.
    assert festival.sales_revenue == pytest.approx(192_958.70, abs=0.01)
    assert festival.total_herd == pytest.approx(0.0)
    assert _insured_kg(a, festival) == pytest.approx(0.0)


def test_an_ordered_sale_during_the_hold_draws_at_month_start_and_the_rest_age_on() -> None:
    """Ten males finish in month 1 (sale age 9) and are held for a month-4
    festival (hold 3). An ordered male-grower sale of four in month 2 finds the
    chain empty and draws the pen at the start of month 2, when it is still
    age 9 (step-0 events run before the month's ageing; unchanged by
    planning-04). The six left behind age to 10, 11 and then 12 in the
    festival month and sell at the 12-month weight; the pre-fix engine sold
    them at 11 months."""
    events = [_finisher(1, 10.0, 9), _sale(2, 4.0)]
    a, result = _run(_payload(events, festival=[4], hold=3))
    month2 = result.months[1]
    fill = next(fill for fill in month2.event_fills if fill.kind == "sale")
    assert fill.filled == pytest.approx(4.0)
    assert fill.shortfall == pytest.approx(0.0)
    assert fill.price_per_head == pytest.approx(_w(a, 9) * month2.meat_price_per_kg, rel=1e-12)
    assert month2.sales_head == pytest.approx(4.0)
    assert month2.sales_revenue == pytest.approx(4.0 * _w(a, 9) * BASE_PRICE, rel=1e-12)
    assert _insured_kg(a, month2) == pytest.approx(6.0 * _w(a, 10), rel=1e-9)
    assert _insured_kg(a, result.months[2]) == pytest.approx(6.0 * _w(a, 11), rel=1e-9)
    festival = result.months[3]
    assert festival.sales_head == pytest.approx(6.0)
    assert _kg_per_head(festival) == pytest.approx(_w(a, 12), rel=1e-12)
    assert festival.total_herd == pytest.approx(0.0)


def test_an_ordered_sale_that_empties_the_pen_in_the_festival_month_books_one_sale() -> None:
    """Ten males finish in month 1 and are held for a month-3 festival (hold
    2), aged 10 when month 3 starts. A Bakrid-month order for twelve takes all
    ten from the pen (two short) at the 11 months the pen reaches in the
    festival month and the festival-inclusive price, as the festival sale of
    the pen would have (planning-02; planning-04 priced them at the
    start-of-month 10); the liquidation that follows finds an empty pen and
    must add no heads and no rupees, however it ages it."""
    events = [_finisher(1, 10.0, 9), _sale(3, 12.0)]
    a, result = _run(_payload(events, festival=[3], hold=2, uplift=0.35))
    month3 = result.months[2]
    assert month3.meat_price_per_kg == pytest.approx(BASE_PRICE * 1.35, rel=1e-12)
    fill = next(fill for fill in month3.event_fills if fill.kind == "sale")
    assert fill.filled == pytest.approx(10.0)
    assert fill.shortfall == pytest.approx(2.0)
    assert fill.price_per_head == pytest.approx(_w(a, 11) * month3.meat_price_per_kg, rel=1e-12)
    assert month3.sales_head == pytest.approx(10.0)
    assert month3.sales_revenue == pytest.approx(fill.revenue, rel=1e-12)
    assert month3.total_herd == pytest.approx(0.0)
    assert all(row.sales_head == 0.0 for row in result.months[3:])


def test_back_to_back_festival_months_sell_the_pen_once_and_new_finishers_at_once() -> None:
    """A Bakrid that straddles two calendar months (festival months 3 and 4,
    hold 2). Ten males finish in month 1 and four in month 2: both are held.
    In month 3 the pen ages and sells (the ten at 11 months, the four at 10),
    and five males finishing in month 3 itself sell at once at the 9-month
    weight. Month 4 is a festival month too, but the pen is already empty:
    seven males finishing then sell at once at 9 months, and nothing held
    sells twice."""
    events = [
        _finisher(1, 10.0, 9),
        _finisher(2, 4.0, 9),
        _finisher(3, 5.0, 9),
        _finisher(4, 7.0, 9),
    ]
    a, result = _run(_payload(events, festival=[3, 4], hold=2, uplift=0.35))
    months = result.months
    assert months[0].sales_head == pytest.approx(0.0)
    assert months[1].sales_head == pytest.approx(0.0)
    month3, month4 = months[2], months[3]
    assert month3.sales_head == pytest.approx(19.0)
    assert month3.sales_revenue == pytest.approx(
        (10.0 * _w(a, 11) + 4.0 * _w(a, 10) + 5.0 * _w(a, 9)) * month3.meat_price_per_kg,
        rel=1e-12,
    )
    assert month4.sales_head == pytest.approx(7.0)
    assert _kg_per_head(month4) == pytest.approx(_w(a, 9), rel=1e-12)
    assert month4.total_herd == pytest.approx(0.0)
    assert sum(row.sales_head for row in months) == pytest.approx(26.0)


@pytest.mark.parametrize("hold", [1, 3])
def test_grower_mortality_is_charged_for_each_held_month_but_not_in_the_festival_month(
    hold: int,
) -> None:
    """With grower mortality on, a pen held ``hold`` months loses heads in
    each held month (step 5) but is sold in step 1 of the festival month,
    before that month's mortality: 10 x s^hold heads sell, each at the
    sale-month weight. The ageing reorder must not add or skip a month of
    mortality, and the immediate sale (hold 0) loses nobody."""
    s = 1.0 - monthly_mortality_rate(0.2)
    festival = 1 + hold
    events = [_finisher(1, 10.0, 9)]
    a, held = _run(_payload(events, festival=[festival], hold=hold, grower_mortality=0.2))
    _, now = _run(_payload(events, festival=[festival], hold=0, grower_mortality=0.2))
    assert now.months[0].sales_head == pytest.approx(10.0)
    assert now.months[0].deaths == pytest.approx(0.0)
    for month in range(1, festival):
        row = held.months[month - 1]
        assert row.deaths == pytest.approx(10.0 * s ** (month - 1) * (1.0 - s), rel=1e-9)
    sold = held.months[festival - 1]
    assert sold.deaths == pytest.approx(0.0)
    assert sold.sales_head == pytest.approx(10.0 * s**hold, rel=1e-12)
    assert sold.sales_revenue == pytest.approx(
        10.0 * s**hold * _w(a, 9 + hold) * sold.meat_price_per_kg, rel=1e-9
    )


@pytest.mark.parametrize(
    "festival_source",
    [
        {"festival_sale_months": [4, 16]},
        {"festival_date_overrides": ["2051-05-10", "2052-05-01"]},
        # No list at all: 2051 is past the embedded Bakrid table, so the
        # auto list stays empty and the legacy recurring calendar month rules.
        {"eid_month": 5},
    ],
    ids=["explicit-months", "confirmed-dates", "legacy-eid-month"],
)
def test_every_way_of_naming_the_festival_ages_the_pen_into_it_every_year(
    festival_source: dict[str, Any],
) -> None:
    """The festival month can come from the user's own month list, from
    confirmed local dates, or from the legacy recurring calendar month (May
    here: months 4 and 16 of a 2051-02 start). Whichever way it is named,
    males finishing two months ahead of it (ten in month 2, six in month 14;
    hold 2) are fed for two months and sell at the 11-month weight, in both
    years of a 24-month run."""
    payload = _payload(
        [_finisher(2, 10.0, 9), _finisher(14, 6.0, 9)],
        festival=None,
        hold=2,
        horizon=24,
        uplift=0.35,
    )
    del payload["sales"]["festival_sale_months"]
    payload["sales"].update(festival_source)
    a = SimulationAssumptions.model_validate_json(json.dumps(payload))
    result = run_simulation(a, with_break_even=False)
    sold = [row for row in result.months if row.sales_head]
    assert [(row.month, row.calendar_month) for row in sold] == [(4, 5), (16, 5)]
    for row, heads in zip(sold, (10.0, 6.0), strict=True):
        assert row.sales_head == pytest.approx(heads)
        assert row.meat_price_per_kg == pytest.approx(BASE_PRICE * 1.35, rel=1e-12)
        assert _kg_per_head(row) == pytest.approx(_w(a, 11), rel=1e-12)


def test_a_festival_in_the_final_month_sells_the_aged_pen_and_closes_empty() -> None:
    """The shortest horizon (12 months) with the festival in month 12 (hold
    2): ten males finishing in month 10 are held, age to 10 in month 11 and 11
    in month 12, and sell at the 11-month weight in the run's last month.
    Nothing is left for the closing livestock value."""
    a, result = _run(_payload([_finisher(10, 10.0, 9)], festival=[12], hold=2, horizon=12))
    assert [row.month for row in result.months if row.sales_head] == [12]
    last = result.months[-1]
    assert last.month == 12
    assert last.sales_head == pytest.approx(10.0)
    assert _kg_per_head(last) == pytest.approx(_w(a, 11), rel=1e-12)
    assert last.total_herd == pytest.approx(0.0)
    assert result.terminal_value_breakdown.livestock == pytest.approx(0.0)


def test_a_male_finishing_at_adult_age_sells_at_the_adult_weight_held_or_not() -> None:
    """The top of the sale-age range: a male finishing at 24 months is an adult
    and weighs the explicit adult buck weight whatever month he sells in, so a
    one-month hold sells at the same kilograms as an immediate sale."""
    events = [_finisher(2, 5.0, 24)]
    a, held = _run(_payload(events, festival=[3], hold=1, sale_age=24))
    _, now = _run(_payload(events, festival=[3], hold=0, sale_age=24))
    assert _kg_per_head(now.months[1]) == pytest.approx(a.growth.adult_weight_buck_kg)
    assert _kg_per_head(held.months[2]) == pytest.approx(a.growth.adult_weight_buck_kg)


def test_with_nothing_held_a_zero_uplift_festival_list_changes_no_figure() -> None:
    """The reorder only moves the holding pen. On the reference unit (does,
    kids, culls, auto-bought bucks, 36 months), a festival list with a zero
    uplift and no hold must run exactly like no festival list at all, and a
    hold with no festival in the list must hold nobody."""
    base = SimulationAssumptions()
    base.meta.horizon_months = 36
    base.sales.eid_price_uplift = 0.0

    def run(festival: list[int], hold: int) -> SimulationResult:
        variant = base.model_copy(deep=True)
        variant.sales.festival_sale_months = festival
        # The user's own list (a null anchor): kept exactly as written.
        variant.sales.festival_months_anchor = None
        variant.sales.festival_hold_months = hold
        validated = SimulationAssumptions.model_validate(variant.model_dump())
        assert validated.sales.festival_sale_months == festival
        return run_simulation(validated, with_break_even=False)

    plain = run([], 0)
    assert sum(row.sales_head for row in plain.months) > 0.0
    for other in (run([10, 22, 33], 0), run([], 2)):
        assert [row.model_dump() for row in other.months] == [
            row.model_dump() for row in plain.months
        ]
        assert other.metrics.npv == plain.metrics.npv


async def _post_json(
    client: httpx.AsyncClient, url: str, body: JsonObject, headers: dict[str, str]
) -> JsonObject:
    resp = await client.post(url, json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def test_the_run_endpoint_sells_a_one_month_bakrid_hold_a_month_heavier(
    client: httpx.AsyncClient,
) -> None:
    """End to end through POST /api/simulation/run (the audit's Probe2): ten
    males bought at 8 months finish at the sale age of 9 in month 1. With a
    month-2 festival and a one-month hold they are fed through month 1 and
    sell in month 2 at the 10-month weight (25.85 kg) and the festival price
    (+35%); without the hold they sell in month 1 at 24.42 kg. The pre-fix
    engine sold the held pen at 24.42 kg too. The same request twice answers
    the same figures."""
    headers = await owner_with_farm(client)
    events = [_finisher(1, 10.0, 9)]
    held_doc = _payload(events, festival=[2], hold=1, uplift=0.35)
    now_doc = _payload(events, festival=[2], hold=0, uplift=0.35)
    a = _assumptions(held_doc)

    held = await _post_json(client, "/api/simulation/run", {"assumptions": held_doc}, headers)
    again = await _post_json(client, "/api/simulation/run", {"assumptions": held_doc}, headers)
    now = await _post_json(client, "/api/simulation/run", {"assumptions": now_doc}, headers)
    # 3.7.0 since planning-17 (males past 12 months), 3.8.0 since planning-02
    # (the Bakrid premium only at Qurbani age); with the gate off this run is
    # unchanged.
    assert held["model_version"] == "3.8.0"
    assert held["months"] == again["months"]
    assert held["metrics"] == again["metrics"]
    assert held["executed_assumptions"]["sales"]["festival_sale_months"] == [2]

    festival = json_object(held["months"][1])
    assert festival["meat_price_per_kg"] == pytest.approx(BASE_PRICE * 1.35, rel=1e-12)
    assert held["months"][0]["sales_head"] == 0.0
    assert festival["sales_head"] == pytest.approx(10.0)
    kg_held = festival["sales_revenue"] / 10.0 / festival["meat_price_per_kg"]
    assert kg_held == pytest.approx(_w(a, 10), rel=1e-12)
    assert kg_held == pytest.approx(25.85, rel=1e-12)

    immediate = json_object(now["months"][0])
    assert immediate["sales_head"] == pytest.approx(10.0)
    kg_now = immediate["sales_revenue"] / 10.0 / immediate["meat_price_per_kg"]
    assert kg_now == pytest.approx(_w(a, 9), rel=1e-12)
    assert kg_now == pytest.approx(24.42, rel=1e-12)
    # The month of grower ration the hold costs is booked in month 1.
    assert held["months"][0]["feed_concentrate_kg"] == pytest.approx(
        _grower_concentrate(a, 10.0, 9), rel=1e-12
    )
    assert now["months"][0]["feed_concentrate_kg"] == pytest.approx(0.0)


async def test_the_planner_prices_a_bakrid_target_like_the_festival_sale_of_the_pen(
    client: httpx.AsyncClient,
) -> None:
    """POST /api/planner/plan with a Bakrid-month target. Ten males finish in
    month 1 (sale age 9) and are held for the month-3 festival (Apr 2051,
    hold 2). The target asks for four male growers in Apr 2051: the planned
    sale takes them from the pen first, at the 11 months the pen reaches in
    the festival month and the festival price, and that is the revenue the
    to-do list quotes; the six left behind age to 11 too and the festival
    sale of the pen sells them at the same weight. The planner's NPV must
    equal the run endpoint's NPV for the same document with the same ordered
    sale, whose April revenue is exactly 10 x w11 at the festival price.
    (Re-baselined in planning-02: planning-04 priced the target at the
    start-of-month 10 months, a month lighter than the same males sold by the
    festival sale.)"""
    headers = await owner_with_farm(client)
    doc = _payload([_finisher(1, 10.0, 9)], festival=[3], hold=2, uplift=0.35, conception_rate=0.8)
    a = _assumptions(doc)
    festival_price = BASE_PRICE * 1.35

    report = await _post_json(
        client,
        "/api/planner/plan",
        {
            "assumptions": doc,
            "targets": [{"year_month": "2051-04", "animal_class": "male_grower", "count": 4.0}],
            "close_gaps": False,
            "risk_runs": 0,
        },
        headers,
    )
    assert report["festival_year_months"] == ["2051-04"]
    before = json_object(report["plan"]["before"])
    fill = json_object(before["targets"][0])
    assert fill["filled"] == pytest.approx(4.0)
    assert fill["met"] is True
    assert fill["price_per_head"] == pytest.approx(_w(a, 11) * festival_price, rel=1e-12)
    assert fill["revenue"] == pytest.approx(4.0 * _w(a, 11) * festival_price, rel=1e-12)
    sell = next(action for action in report["actions"] if action["kind"] == "sell")
    assert f"Planned revenue ≈ ₹{fill['revenue']:,.0f}." in sell["detail"]
    april = next(row for row in report["stage_plan"] if row["year_month"] == "2051-04")
    assert april["sales_head"] == pytest.approx(10.0)
    assert april["total_head"] == pytest.approx(0.0)

    ordered = {**doc, "events": [*doc["events"], _sale(3, 4.0)]}
    run = await _post_json(client, "/api/simulation/run", {"assumptions": ordered}, headers)
    month3 = json_object(run["months"][2])
    assert month3["sales_head"] == pytest.approx(10.0)
    assert month3["sales_revenue"] == pytest.approx(10.0 * _w(a, 11) * festival_price, rel=1e-12)
    assert before["npv"] == pytest.approx(run["metrics"]["npv"], rel=1e-12)
