"""planning-02 (domain-osmanabadi-telangana-9), independent verification.

Under the Hanafi rule most Telangana buyers follow, a Qurbani goat must have
completed one year. The finding: the dashboard told the owner in March 2027
to hold 25 males born mid-June to mid-August 2026 for Bakrid on 17 May 2027
(they are 9-11 months old on the day, and Qurbani buyers turn them away),
and the projection booked the +35% Bakrid premium on such cohorts, and on
surplus doelings, every year while adult cull bucks, who do qualify, got
none.

These tests are written apart from the implementer's own
(test_planning_02_*.py) and aim at what those leave out:

- the hold rule at every distance from the festival (1-6 months), sale ages
  at and past the minimum, the legacy calendar-month path, surplus doelings
  under each scope, kid/weaner classes, mixed-age pools, oversized orders,
  stated event prices and the sale-age-6 boundary stock;
- a run without festivals is untouched by the new settings, and every
  month's new records stay consistent on the reference unit;
- the dashboard advice end to end for the finding's own herd, tenancy,
  estimated birth dates, departed males, repeat reads, and how far ahead of
  the festival it asks the owner to keep a male;
- the rollback path chained through planning-01's own downgrade, with rows
  that must not be touched;
- the API: run payloads, bounds, and a scenario stored by an older release.

The toy runs hold only the animals they name: no births, every mortality
rate zero, flat prices (no seasonality, no growth), starting in February
2051, past the embedded Bakrid calendar, so an explicit festival list is the
user's own and is kept as written (simulation month m is calendar month
m + 1). The base price is ₹370/kg and the festival price ₹370 x 1.35.
"""

from __future__ import annotations

import calendar
import copy
import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, tzinfo
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text

from app.db import get_engine, get_sessionmaker
from app.models import Animal, Farm, WeightRecord
from app.services.dashboard import bakrid_advice_festival, bakrid_hold_advisory
from app.simulation import SimulationAssumptions, run_simulation
from app.simulation.engine import male_weight_at_age, weight_at_age
from app.simulation.market import active_festival_months, bakrid_occurrences
from app.simulation.planner import SaleTarget, build_plan_report
from app.simulation.results import EventFill, MonthlyRow, SimulationResult

from .conftest import BACKEND_DIR, owner_with_farm, provisioned_worker_login

BASE = 370.0
UPLIFT = 0.35
FESTIVAL = BASE * (1.0 + UPLIFT)  # ₹499.50/kg


# ---------------------------------------------------------------------------
# Toy engine runs
# ---------------------------------------------------------------------------
def _toy(
    events: list[dict[str, Any]],
    *,
    festival_months: list[int] | None,
    hold: int = 5,
    horizon: int = 12,
    sales: dict[str, Any] | None = None,
    herd: dict[str, Any] | None = None,
    growth: dict[str, Any] | None = None,
    reproduction: dict[str, Any] | None = None,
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
        "growth": {"sale_age_months": 9, **(growth or {})},
        "reproduction": {"conception_rate": 0.0, **(reproduction or {})},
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
            "eid_price_uplift": UPLIFT,
            "monthly_meat_price_multipliers": [1.0] * 12,
            "annual_livestock_price_growth_rate": 0.0,
            **(sales or {}),
        },
        "events": events,
    }
    a = SimulationAssumptions.model_validate_json(json.dumps(payload))
    assert a.sales.festival_sale_months == festival_months
    return a


def _buy(month: int, count: float, age: int, animal_class: str = "male_grower") -> dict[str, Any]:
    return {
        "month": month,
        "kind": "purchase",
        "animal_class": animal_class,
        "count": count,
        "age_months": age,
    }


def _sell(month: int, animal_class: str, count: float, **extra: Any) -> dict[str, Any]:
    return {"month": month, "kind": "sale", "animal_class": animal_class, "count": count, **extra}


def _run(a: SimulationAssumptions) -> SimulationResult:
    return run_simulation(a, with_break_even=False)


def _male_kg(age: int, a: SimulationAssumptions) -> float:
    return male_weight_at_age(age, a.growth, a.growth.adult_weight_buck_kg)


def _female_kg(age: int, a: SimulationAssumptions) -> float:
    return weight_at_age(age, a.growth, a.growth.adult_weight_doe_kg)


def _sale_months(result: SimulationResult) -> list[int]:
    return [row.month for row in result.months if row.sales_head > 0.0]


def _fills(row: MonthlyRow, kind: str) -> list[EventFill]:
    return [fill for fill in row.event_fills if fill.kind == kind]


@pytest.mark.parametrize(
    ("months_ahead", "held"),
    [(1, False), (2, False), (3, True), (4, True), (5, True), (6, False)],
    ids=lambda value: str(value),
)
def test_a_nine_month_finisher_is_held_only_to_reach_twelve_inside_the_window(
    months_ahead: int, held: bool
) -> None:
    """Ten males finish at 9 in month 1. With the festival 1-2 months on they
    would be 10-11 at Bakrid: no Qurbani buyer takes them, so they sell at
    finish at the base price (the pre-fix engine held them for a premium
    nobody pays). 3-5 months on they are 12-14 at Bakrid and are held and
    sold there at the festival price, each at his own festival-month weight
    (planning-17's weights past 12 months). 6 months on is past the default
    5-month hold."""
    festival = 1 + months_ahead
    a = _toy([_buy(1, 10.0, 8)], festival_months=[festival])
    result = _run(a)
    if held:
        assert _sale_months(result) == [festival]
        row = result.months[festival - 1]
        assert row.sales_head == pytest.approx(10.0)
        assert row.sales_revenue == pytest.approx(
            10.0 * _male_kg(9 + months_ahead, a) * FESTIVAL, rel=1e-12
        )
        assert row.festival_sales_head == pytest.approx(10.0)
    else:
        assert _sale_months(result) == [1]
        row = result.months[0]
        assert row.sales_revenue == pytest.approx(10.0 * _male_kg(9, a) * BASE, rel=1e-12)
        assert sum(r.festival_sales_head for r in result.months) == 0.0
    # The animals are sold once, whatever the month.
    assert sum(r.sales_head for r in result.months) == pytest.approx(10.0)


def test_a_finisher_at_or_past_the_minimum_age_takes_the_festival_price() -> None:
    """A sale age of 12 meets the Qurbani age at finish: a male finishing in
    the festival month takes the festival price there. Under a 13-month
    minimum the same male sells at finish at the base price, and a festival
    one month later holds him to 13. A sale age of 11 is held one month to
    reach 12."""
    at_twelve = _toy([_buy(1, 10.0, 11)], festival_months=[1], growth={"sale_age_months": 12})
    row = _run(at_twelve).months[0]
    assert row.sales_revenue == pytest.approx(10.0 * _male_kg(12, at_twelve) * FESTIVAL, rel=1e-12)
    assert row.festival_sales_head == pytest.approx(10.0)

    older_buyers = {"festival_min_age_months": 13}
    too_young = _toy(
        [_buy(1, 10.0, 11)],
        festival_months=[1],
        growth={"sale_age_months": 12},
        sales=older_buyers,
    )
    row = _run(too_young).months[0]
    assert row.sales_revenue == pytest.approx(10.0 * _male_kg(12, too_young) * BASE, rel=1e-12)
    assert row.festival_sales_head == 0.0

    held = _toy(
        [_buy(1, 10.0, 11)],
        festival_months=[2],
        growth={"sale_age_months": 12},
        sales=older_buyers,
    )
    result = _run(held)
    assert _sale_months(result) == [2]
    assert result.months[1].sales_revenue == pytest.approx(
        10.0 * _male_kg(13, held) * FESTIVAL, rel=1e-12
    )

    eleven = _toy([_buy(1, 10.0, 10)], festival_months=[2], growth={"sale_age_months": 11})
    result = _run(eleven)
    assert _sale_months(result) == [2]
    assert result.months[1].sales_revenue == pytest.approx(
        10.0 * _male_kg(12, eleven) * FESTIVAL, rel=1e-12
    )
    assert result.months[1].festival_sales_head == pytest.approx(10.0)


def test_the_legacy_calendar_month_festival_follows_the_same_age_gate() -> None:
    """With no explicit list, the legacy recurring ``eid_month`` decides the
    festival month (May = simulation month 4 of a February start). The hold
    and the price follow the same Qurbani age as an explicit list."""
    held = _toy([_buy(1, 10.0, 8)], festival_months=None, sales={"eid_month": 5})
    result = _run(held)
    assert _sale_months(result) == [4]
    assert result.months[3].calendar_month == 5
    assert result.months[3].sales_revenue == pytest.approx(
        10.0 * _male_kg(12, held) * FESTIVAL, rel=1e-12
    )
    assert result.months[3].festival_sales_head == pytest.approx(10.0)

    young = _toy([_buy(2, 10.0, 8)], festival_months=None, sales={"eid_month": 5})
    result = _run(young)
    assert _sale_months(result) == [2]
    assert result.months[1].sales_revenue == pytest.approx(
        10.0 * _male_kg(9, young) * BASE, rel=1e-12
    )
    assert sum(row.festival_sales_head for row in result.months) == 0.0


@pytest.mark.parametrize(
    ("scope", "first_breeding", "minimum", "festival_price"),
    [
        ("males", 12, 12, False),
        ("all", 12, 12, True),
        ("all", 11, 12, False),
        ("all", 11, 11, True),
    ],
    ids=["males-scope", "all-at-12", "all-but-too-young", "all-lowered-minimum"],
)
def test_surplus_doelings_follow_the_scope_and_the_minimum_age(
    scope: str, first_breeding: int, minimum: int, festival_price: bool
) -> None:
    """Ten doelings reach the first-breeding age in a festival month with no
    place kept for them (retention 0), so all ten are sold as surplus. Under
    'males' they never take the premium; under 'all' they take it only when
    the first-breeding age reaches the minimum age."""
    a = _toy(
        [_buy(1, 10.0, first_breeding - 1, "female_grower")],
        festival_months=[1],
        herd={"female_retention_fraction": 0.0},
        sales={"festival_uplift_scope": scope, "festival_min_age_months": minimum},
        reproduction={"age_at_first_breeding_months": first_breeding},
    )
    row = _run(a).months[0]
    price = FESTIVAL if festival_price else BASE
    assert row.sales_head == pytest.approx(10.0)
    assert row.sales_revenue == pytest.approx(
        10.0 * _female_kg(first_breeding, a) * price, rel=1e-12
    )
    assert row.festival_sales_head == pytest.approx(10.0 if festival_price else 0.0)


def test_a_mixed_age_pool_pays_the_premium_only_on_its_qualifying_ages() -> None:
    """Four doelings of 7 months and six of 10 are bought in a festival month
    under 'all' with an 8-month minimum: the purchases are valued at the base
    and the festival price by age. An order for five draws the pool pro rata
    (two of 7, three of 10): the price per head blends the two prices by
    weight, and three of the five head count as festival-priced."""
    a = _toy(
        [
            _buy(1, 4.0, 7, "female_grower"),
            _buy(1, 6.0, 10, "female_grower"),
            _sell(1, "female_grower", 5.0),
        ],
        festival_months=[1],
        sales={"festival_uplift_scope": "all", "festival_min_age_months": 8},
    )
    row = _run(a).months[0]
    young_kg, old_kg = _female_kg(7, a), _female_kg(10, a)
    bought = _fills(row, "purchase")
    assert bought[0].price_per_head == pytest.approx(young_kg * BASE, rel=1e-12)
    assert bought[1].price_per_head == pytest.approx(old_kg * FESTIVAL, rel=1e-12)
    (sale,) = _fills(row, "sale")
    assert sale.filled == pytest.approx(5.0)
    assert sale.price_per_head == pytest.approx(
        (4.0 * young_kg * BASE + 6.0 * old_kg * FESTIVAL) / 10.0, rel=1e-12
    )
    assert row.festival_sales_head == pytest.approx(3.0)


@pytest.mark.parametrize(
    ("minimum", "scope", "male_price", "female_price", "festival_head"),
    [
        (12, "males", BASE, BASE, 0.0),
        (0, "males", FESTIVAL, BASE, 4.0),
        (0, "all", FESTIVAL, FESTIVAL, 8.0),
    ],
    ids=["default", "any-age-males", "any-age-all"],
)
def test_kids_and_weaners_bought_and_sold_in_a_festival_month(
    minimum: int, scope: str, male_price: float, female_price: float, festival_head: float
) -> None:
    """Kids (1 month) and weaners (4 months) are never of Qurbani age under
    the default rule: their festival-month purchases and sales take the base
    price. Lowering the minimum to 0 pays the premium on the classes the
    scope covers, as the pre-fix engine did for every young animal."""
    classes = ("male_kid", "female_kid", "male_weaner", "female_weaner")
    ages = {"kid": 1, "weaner": 4}
    events = [_buy(1, 5.0, ages[c.split("_")[1]], c) for c in classes]
    events += [_sell(1, c, 2.0) for c in classes]
    a = _toy(
        events,
        festival_months=[1],
        sales={"festival_min_age_months": minimum, "festival_uplift_scope": scope},
    )
    row = _run(a).months[0]
    for fill in row.event_fills:
        male = fill.animal_class.startswith("male")
        age = ages[fill.animal_class.split("_")[1]]
        kg = _male_kg(age, a) if male else _female_kg(age, a)
        expected = kg * (male_price if male else female_price)
        assert fill.filled == pytest.approx(5.0 if fill.kind == "purchase" else 2.0)
        assert fill.price_per_head == pytest.approx(expected, rel=1e-12), (
            fill.kind,
            fill.animal_class,
        )
    assert row.festival_sales_head == pytest.approx(festival_head)


def test_an_order_bigger_than_pen_and_chain_in_a_festival_month_sells_each_animal_once() -> None:
    """Ten males are held for the month-4 festival (12 by then) and four
    7-month growers are bought that month. An order for 100 male growers takes
    the ten held (festival price, at their festival-month weight) and the
    four young ones (base price), and reports the shortfall; nothing is left
    to be sold again later, and no head is created or lost."""
    a = _toy(
        [_buy(1, 10.0, 8), _buy(4, 4.0, 7), _sell(4, "male_grower", 100.0)],
        festival_months=[4],
    )
    result = _run(a)
    row = result.months[3]
    (sale,) = _fills(row, "sale")
    assert sale.filled == pytest.approx(14.0)
    assert sale.shortfall == pytest.approx(86.0)
    assert sale.price_per_head == pytest.approx(
        (10.0 * _male_kg(12, a) * FESTIVAL + 4.0 * _male_kg(7, a) * BASE) / 14.0, rel=1e-12
    )
    assert row.sales_head == pytest.approx(14.0)
    assert row.festival_sales_head == pytest.approx(10.0)
    assert all(later.sales_head == 0.0 for later in result.months[4:])
    assert sum(r.sales_head for r in result.months) == pytest.approx(14.0)
    assert result.months[-1].total_herd == pytest.approx(0.0, abs=1e-9)


def test_a_stated_price_on_a_festival_month_order_still_counts_the_qualifying_head() -> None:
    """An order with its own price per head books that price, but the head it
    takes from the held pen are still Qurbani-age males sold at Bakrid: they
    count toward the head the narrative reports, with the four the pen's own
    festival sale takes."""
    a = _toy(
        [_buy(1, 10.0, 8), _sell(4, "male_grower", 6.0, price_per_head=1000.0)],
        festival_months=[4],
    )
    row = _run(a).months[3]
    (sale,) = _fills(row, "sale")
    assert sale.filled == pytest.approx(6.0)
    assert sale.price_per_head == pytest.approx(1000.0)
    assert row.sales_revenue == pytest.approx(
        6.0 * 1000.0 + 4.0 * _male_kg(12, a) * FESTIVAL, rel=1e-12
    )
    assert row.festival_sales_head == pytest.approx(10.0)


def test_sale_age_six_boundary_stock_fills_a_festival_order_after_the_held_pen() -> None:
    """At a sale age of 6 the grower chain is empty and bought growers stand
    at the graduation boundary. Weaners finishing at 6 in month 1 are held
    six months to 12 for the month-7 festival (hold 6). In month 7 four
    6-month growers are bought and twelve male growers ordered: the order
    takes the ten held first (festival price), then two boundary males
    (6 months, base price); the other two finish that month at 6, too young
    for the premium."""
    a = _toy(
        [
            _buy(1, 10.0, 5, "male_weaner"),
            _buy(7, 4.0, 6),
            _sell(7, "male_grower", 12.0),
        ],
        festival_months=[7],
        hold=6,
        growth={"sale_age_months": 6},
    )
    result = _run(a)
    assert _sale_months(result) == [7]
    row = result.months[6]
    (sale,) = _fills(row, "sale")
    assert sale.filled == pytest.approx(12.0)
    assert sale.price_per_head == pytest.approx(
        (10.0 * _male_kg(12, a) * FESTIVAL + 2.0 * _male_kg(6, a) * BASE) / 12.0, rel=1e-12
    )
    assert row.sales_head == pytest.approx(14.0)
    assert row.sales_revenue == pytest.approx(
        12.0 * sale.price_per_head + 2.0 * _male_kg(6, a) * BASE, rel=1e-12
    )
    assert row.festival_sales_head == pytest.approx(10.0)


def test_a_run_without_festivals_is_untouched_by_the_new_settings() -> None:
    """With festival pricing off (an explicit empty list) the minimum age,
    the scope and the hold have nothing to act on: every monthly figure and
    every metric is identical whatever they are set to."""

    def run(**sales: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        a = SimulationAssumptions()
        a.sales.festival_sale_months = []
        for name, value in sales.items():
            setattr(a.sales, name, value)
        result = _run(a)
        return (
            [row.model_dump(mode="json") for row in result.months],
            result.metrics.model_dump(mode="json"),
        )

    reference_rows, reference_metrics = run()
    assert all(row["festival_sales_head"] == 0.0 for row in reference_rows)
    assert all(row["base_meat_price_per_kg"] == row["meat_price_per_kg"] for row in reference_rows)
    for variant in (
        {"festival_min_age_months": 0, "festival_uplift_scope": "all"},
        {"festival_min_age_months": 24},
        {"festival_hold_months": 2},
        {"festival_hold_months": 0},
        {"festival_hold_months": 12, "festival_uplift_scope": "all"},
    ):
        rows, metrics = run(**variant)
        assert rows == reference_rows, variant
        assert metrics == reference_metrics, variant


@pytest.mark.parametrize(
    "sales",
    [
        {},
        {"festival_uplift_scope": "all"},
        {"festival_min_age_months": 0},
        {"festival_min_age_months": 0, "festival_uplift_scope": "all"},
        {"festival_min_age_months": 24, "festival_uplift_scope": "all"},
        {"festival_hold_months": 0},
        {"festival_hold_months": 12},
    ],
    ids=lambda sales: ",".join(f"{k}={v}" for k, v in sales.items()) or "defaults",
)
def test_every_month_of_the_reference_unit_reports_consistent_festival_figures(
    sales: dict[str, Any],
) -> None:
    """On the reference unit, under each rule: the base price is the
    festival-inclusive price without the uplift in a festival month and the
    same price elsewhere; head sold at the festival price only appear in
    festival months and never outnumber the head sold or culled that month."""
    a = SimulationAssumptions()
    for name, value in sales.items():
        setattr(a.sales, name, value)
    result = _run(a)
    festival = set(active_festival_months(a))
    assert festival
    for row in result.months:
        assert row.base_meat_price_per_kg is not None
        if row.month in festival:
            assert row.meat_price_per_kg == pytest.approx(
                row.base_meat_price_per_kg * (1.0 + a.sales.eid_price_uplift), rel=1e-12
            )
        else:
            assert row.meat_price_per_kg == row.base_meat_price_per_kg
            assert row.festival_sales_head == 0.0
        assert row.festival_sales_head >= 0.0
        assert row.festival_sales_head <= row.sales_head + row.culls_head + 1e-9


def test_the_short_hold_warning_names_the_hold_each_sale_age_needs() -> None:
    """A finisher of 6 months needs a 6-month hold to reach 12 at Bakrid, so
    the default 5-month hold holds nobody and the run says so; a deliberate
    0 (sell at finish) and a sale age already at the minimum draw no such
    warning."""

    def warnings(sale_age: int, hold: int) -> list[str]:
        a = SimulationAssumptions()
        a.growth.sale_age_months = sale_age
        a.sales.festival_hold_months = hold
        return _run(a).warnings

    assert (
        "A festival hold of 5 month(s) holds no male: males finishing at 6 months need a "
        "hold of at least 6 months to be 12 months old at the festival."
    ) in warnings(6, 5)
    assert not any("holds no male" in warning for warning in warnings(6, 0))
    assert not any("holds no male" in warning for warning in warnings(6, 6))
    assert not any("holds no male" in warning for warning in warnings(12, 1))


@pytest.mark.parametrize(
    ("hold", "price_age", "price"),
    [(2, 7, BASE), (5, 12, FESTIVAL)],
    ids=["saved-plan-2-month-hold", "default-5-month-hold"],
)
def test_a_planner_bakrid_target_is_priced_by_the_age_of_the_males_it_takes(
    hold: int, price_age: int, price: float
) -> None:
    """Ten males finish at 9 in month 1, three months before the month-4
    Bakrid, and six 6-month growers are bought in month 3. A plan saved
    before this release keeps the 2-month hold, which cannot carry a 9-month
    finisher to 12: the ten sell at finish, and a Bakrid target of five male
    growers fills from the chain's 7-month males at the base price (the
    pre-fix engine paid them the festival price). At the 5-month default the
    ten are held to 12 and the target takes them at the festival price."""
    a = _toy([_buy(1, 10.0, 8), _buy(3, 6.0, 6)], festival_months=[4], hold=hold)
    report = build_plan_report(
        a,
        [SaleTarget(month=4, animal_class="male_grower", count=5.0)],
        close_gaps_enabled=False,
    )
    fill = report.before.targets[0]
    assert fill.met
    assert fill.filled == pytest.approx(5.0)
    assert fill.price_per_head == pytest.approx(_male_kg(price_age, a) * price, rel=1e-12)
    assert fill.revenue == pytest.approx(5.0 * _male_kg(price_age, a) * price, rel=1e-12)


# ---------------------------------------------------------------------------
# The dashboard advice
# ---------------------------------------------------------------------------
def _freeze(monkeypatch: pytest.MonkeyPatch, frozen: date) -> None:
    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setattr("app.services.dashboard.today", frozen_today)


def _male(farm_id: int, tag: str, born: date | None, **fields: Any) -> Animal:
    values: dict[str, Any] = {
        "farm_id": farm_id,
        "tag_number": tag,
        "sex": "M",
        "status": "ACTIVE",
        "source": "PURCHASED",
        "current_bucket": "MALE_KIDS",
        "date_of_birth": born,
    }
    values.update(fields)
    return Animal(**values)


async def _store(rows: Sequence[Animal | WeightRecord]) -> None:
    async with get_sessionmaker()() as db:
        db.add_all(rows)
        await db.commit()


async def _advice(farm_id: int) -> dict[str, Any] | None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await bakrid_hold_advisory(db, farm)


async def test_the_findings_march_2027_herd_is_never_told_to_hold_for_bakrid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The finding's own herd, end to end through the dashboard: in March 2027
    the owner has 25 males born mid-June to mid-August 2026. On Bakrid (17
    May 2027) they are 9-11 months old. The dashboard no longer says to hold
    them: it says they are too young for Qurbani buyers, under its own key."""
    _freeze(monkeypatch, date(2027, 3, 15))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = [date(2026, 6, 15 + (day % 15)) for day in range(10)]
    born += [date(2026, 7, 1 + day) for day in range(10)]
    born += [date(2026, 8, 11 + day) for day in range(5)]
    assert len(born) == 25 and min(born) == date(2026, 6, 15) and max(born) == date(2026, 8, 15)
    await _store([_male(farm_id, f"JA-{index:02d}", day) for index, day in enumerate(born)])

    response = await client.get("/api/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["advisory"] == {
        "key": "bakrid_too_young",
        "args": {"count": 25, "festival_date": "2027-05-17", "min_age_months": 12},
    }


async def test_an_estimated_birth_date_counts_and_departed_males_do_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bought male with only an estimated birth date is aged by it. Males
    already sold, dead or culled are not in the advice."""
    _freeze(monkeypatch, date(2027, 3, 15))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(
        [
            _male(farm_id, "EST-Q", None, estimated_dob=date(2026, 3, 1)),
            _male(farm_id, "EST-Y", None, estimated_dob=date(2026, 7, 1)),
            _male(farm_id, "SOLD", date(2026, 3, 1), status="SOLD", status_date=date(2027, 3, 1)),
            _male(farm_id, "DEAD", date(2026, 3, 1), status="DEAD", status_date=date(2027, 3, 1)),
            _male(
                farm_id, "CULLED", date(2026, 3, 1), status="CULLED", status_date=date(2027, 3, 1)
            ),
        ]
    )
    assert await _advice(farm_id) == {
        "key": "bakrid_hold",
        "args": {
            "count": 1,
            "festival_date": "2027-05-17",
            "min_age_months": 12,
            "too_young_count": 1,
        },
    }


async def test_another_farms_males_never_reach_the_advice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, date(2027, 3, 15))
    ours = await owner_with_farm(client)
    theirs = await owner_with_farm(client, email="neighbour@farm.in", farm_name="Beta Farm")
    our_farm, their_farm = int(ours["X-Farm-Id"]), int(theirs["X-Farm-Id"])
    await _store(
        [
            _male(their_farm, "THEIR-Q", date(2026, 3, 1)),
            _male(their_farm, "THEIR-Y", date(2026, 7, 1)),
            _male(our_farm, "OUR-Q", date(2026, 4, 1)),
        ]
    )
    assert await _advice(our_farm) == {
        "key": "bakrid_hold",
        "args": {
            "count": 1,
            "festival_date": "2027-05-17",
            "min_age_months": 12,
            "too_young_count": 0,
        },
    }
    response = await client.get("/api/dashboard", headers=theirs)
    assert response.status_code == 200, response.text
    assert response.json()["advisory"]["args"] == {
        "count": 1,
        "festival_date": "2027-05-17",
        "min_age_months": 12,
        "too_young_count": 1,
    }


async def test_reading_the_advice_twice_gives_the_same_answer_and_writes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch, date(2027, 3, 15))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store([_male(farm_id, "Q-1", date(2026, 4, 1)), _male(farm_id, "Y-1", date(2026, 7, 1))])

    async def snapshot() -> list[tuple[Any, ...]]:
        async with get_sessionmaker()() as db:
            rows = await db.execute(
                select(Animal.id, Animal.status, Animal.current_bucket, Animal.retain_as_sire)
                .where(Animal.farm_id == farm_id)
                .order_by(Animal.id)
            )
            return [tuple(row) for row in rows.all()]

    before = await snapshot()
    first = await _advice(farm_id)
    second = await _advice(farm_id)
    assert first == second
    assert first is not None and first["key"] == "bakrid_hold"
    assert await snapshot() == before


async def test_a_male_of_qurbani_age_within_the_hold_window_is_counted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 1 January 2027 Bakrid (17 May 2027) is four and a half months away.
    A male finishing at 9 months in mid-January is 13 on the day: selling
    him to a Qurbani buyer in the weeks before the festival means a hold of
    about four months, inside the projection's 5-month festival hold."""
    _freeze(monkeypatch, date(2027, 1, 1))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store([_male(farm_id, "Q-NEAR", date(2026, 4, 10))])
    advice = await _advice(farm_id)
    assert advice is not None
    assert advice["key"] == "bakrid_hold"
    assert advice["args"]["count"] == 1
    assert advice["args"]["festival_date"] == "2027-05-17"


async def test_a_male_ready_now_is_not_told_to_wait_eleven_months_for_bakrid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two weeks after Bakrid 2027 the next one is 5 May 2028, eleven months
    away. A male born 20 August 2026 finished at 9 months in May 2027 and
    weighs 26 kg: the same dashboard suggests selling him now (market ready,
    8-9 months, 24-28 kg). On 5 May 2028 he will be 20 months old, so the
    Bakrid advice counts him as 'of Qurbani age' and tells the owner to sell
    him 'in the 1-3 weeks before the festival': to keep feeding a finished
    male for eleven more months. The projection this change tunes holds a
    finisher at most 5 months (sales.festival_hold_months), and its decision
    record (assumptions.py) says longer holds carry yearlings past the
    researched 12-15-month Qurbani group on a ration the model may
    under-cost; the finding objected to 1-2 extra months of feed and risk.
    Before the change the advice never reached a male more than 2 months
    past his finish. The dashboard must not ask for the year-long hold."""
    _freeze(monkeypatch, date(2027, 6, 1))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    male = _male(farm_id, "READY-NOW", date(2026, 8, 20))
    await _store([male])
    await _store(
        [WeightRecord(farm_id=farm_id, animal_id=male.id, date=date(2027, 5, 28), weight_kg=26.0)]
    )

    response = await client.get("/api/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    # The app's own sale rule calls him market ready today.
    assert [(s["animal"]["tag_number"], s["to"]) for s in body["suggestions"]] == [
        ("READY-NOW", "SELL")
    ]
    advice = body["advisory"]
    assert advice is None or advice["key"] != "bakrid_hold", advice


# ---------------------------------------------------------------------------
# The rollback path
# ---------------------------------------------------------------------------
PLANNING_01 = BACKEND_DIR / "alembic" / "versions" / "b8d0f2a4c6e1_festival_months_provenance.py"
PLANNING_02 = BACKEND_DIR / "alembic" / "versions" / "e3a5c7e9b1d4_festival_age_scope_keys.py"
NEW_KEYS = ("festival_min_age_months", "festival_uplift_scope")


def _module(path: Any, name: str) -> ModuleType:
    spec = spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, path: Any, direction: str) -> None:
    module = _module(path, f"independent_{path.stem}")
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _stored(connection: Connection, table: str) -> dict[str, dict[str, Any]]:
    rows = connection.execute(text(f"SELECT name, assumptions::text FROM {table}"))
    return {str(name): json.loads(document) for name, document in rows}


async def test_the_rollback_strips_only_the_new_keys_then_planning_01_strips_its_own(
    client: httpx.AsyncClient,
) -> None:
    """A rollback past planning-01 runs this release's downgrade and then
    planning-01's. Rows from two farms carry this release's two keys beside
    planning-01's anchor; a hand-written row carries the same key names
    outside ``sales`` (not this release's keys) and one carries no sales
    group at all. This release's downgrade removes its two keys from every
    farm's rows and nothing else; planning-01's then removes the anchor; the
    look-alike keys and the sales-less row are never touched; and a re-run
    upgrade rewrites nothing."""
    ours = await owner_with_farm(client, email="rollback-a@farm.in")
    theirs = await owner_with_farm(client, email="rollback-b@farm.in", farm_name="Beta Farm")
    saved = SimulationAssumptions().model_dump(mode="json")
    assert saved["sales"]["festival_months_anchor"] is not None
    assert all(key in saved["sales"] for key in NEW_KEYS)
    lookalike = copy.deepcopy(saved)
    for key in NEW_KEYS:
        del lookalike["sales"][key]
    lookalike["festival_min_age_months"] = 12
    lookalike["meta"]["festival_uplift_scope"] = "males"
    no_sales = {"meta": {"horizon_months": 120}}
    documents = {
        "ours": (int(ours["X-Farm-Id"]), saved),
        "theirs": (int(theirs["X-Farm-Id"]), saved),
        "lookalike": (int(ours["X-Farm-Id"]), lookalike),
        "no-sales": (int(ours["X-Farm-Id"]), no_sales),
    }
    tables = ("simulation_scenarios", "planner_plans")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            for name, (farm_id, document) in documents.items():
                for table in tables:
                    planner = table == "planner_plans"
                    columns = "farm_id, name, notes, assumptions" + (
                        ", start_year_month, targets" if planner else ""
                    )
                    values = ":farm, :name, '', CAST(:doc AS jsonb)" + (
                        ", '2026-08', '[]'::jsonb" if planner else ""
                    )
                    await connection.execute(
                        text(f"INSERT INTO {table} ({columns}) VALUES ({values})"),
                        {"farm": farm_id, "name": name, "doc": json.dumps(document)},
                    )

            await connection.run_sync(_apply, PLANNING_02, "downgrade")
            for table in tables:
                stored = await connection.run_sync(_stored, table)
                for name in ("ours", "theirs"):
                    expected = copy.deepcopy(saved)
                    for key in NEW_KEYS:
                        del expected["sales"][key]
                    assert stored[name] == expected, (table, name)
                    # planning-01's anchor is still there for its own downgrade.
                    assert stored[name]["sales"]["festival_months_anchor"] is not None
                assert stored["lookalike"] == lookalike, table
                assert stored["no-sales"] == no_sales, table

            await connection.run_sync(_apply, PLANNING_01, "downgrade")
            for table in tables:
                stored = await connection.run_sync(_stored, table)
                for name in ("ours", "theirs"):
                    assert "festival_months_anchor" not in stored[name]["sales"]
                    assert not any(key in stored[name]["sales"] for key in NEW_KEYS)
                assert stored["lookalike"]["festival_min_age_months"] == 12
                assert stored["lookalike"]["meta"]["festival_uplift_scope"] == "males"
                assert stored["no-sales"] == no_sales, table

            before = {table: await connection.run_sync(_stored, table) for table in tables}
            await connection.run_sync(_apply, PLANNING_02, "upgrade")
            for table in tables:
                assert await connection.run_sync(_stored, table) == before[table], table
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# The API
# ---------------------------------------------------------------------------
async def test_a_run_takes_the_new_settings_and_reports_the_new_monthly_figures(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    assumptions = SimulationAssumptions().model_dump(mode="json")
    assumptions["sales"]["festival_min_age_months"] = 0
    assumptions["sales"]["festival_uplift_scope"] = "all"
    response = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    sales = body["executed_assumptions"]["sales"]
    assert sales["festival_min_age_months"] == 0
    assert sales["festival_uplift_scope"] == "all"
    festival = set(sales["festival_sale_months"])
    assert festival
    for row in body["months"]:
        assert row["base_meat_price_per_kg"] is not None
        if row["month"] in festival:
            # Every animal of any age takes the premium under 'all' at 0.
            assert row["festival_sales_head"] == pytest.approx(
                row["sales_head"] + row["culls_head"], abs=1e-9
            )
        else:
            assert row["festival_sales_head"] == 0.0

    for bad in ({"festival_min_age_months": 25}, {"festival_uplift_scope": "females"}):
        refused = SimulationAssumptions().model_dump(mode="json")
        refused["sales"].update(bad)
        response = await client.post(
            "/api/simulation/run", json={"assumptions": refused}, headers=headers
        )
        assert response.status_code == 422, (bad, response.text)


async def test_a_scenario_saved_by_an_older_release_reprices_under_the_age_gate(
    client: httpx.AsyncClient,
) -> None:
    """A scenario stored before this release has neither key and the old
    2-month hold. Opened and run now, it reads the Hanafi default (12
    months, males), keeps its own hold, books no young-stock Bakrid premium
    (a 2-month hold carries no 9-month finisher to 12) and says why."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    document = SimulationAssumptions().model_dump(mode="json")
    for key in NEW_KEYS:
        del document["sales"][key]
    document["sales"]["festival_hold_months"] = 2
    async with get_sessionmaker()() as db:
        scenario_id = (
            await db.execute(
                text(
                    "INSERT INTO simulation_scenarios (farm_id, name, notes, assumptions) "
                    "VALUES (:farm, 'Saved last year', '', CAST(:doc AS jsonb)) RETURNING id"
                ),
                {"farm": farm_id, "doc": json.dumps(document)},
            )
        ).scalar_one()
        await db.commit()

    opened = await client.get(f"/api/simulation/scenarios/{scenario_id}", headers=headers)
    assert opened.status_code == 200, opened.text
    sales = opened.json()["assumptions"]["sales"]
    assert sales["festival_min_age_months"] == 12
    assert sales["festival_uplift_scope"] == "males"
    assert sales["festival_hold_months"] == 2

    run = await client.post(f"/api/simulation/scenarios/{scenario_id}/run", headers=headers)
    assert run.status_code == 200, run.text
    body = run.json()
    assert sum(row["festival_sales_head"] for row in body["months"]) == 0.0
    assert (
        "A festival hold of 2 month(s) holds no male: males finishing at 9 months need a "
        "hold of at least 3 months to be 12 months old at the festival."
    ) in body["warnings"]
    assert any(
        warning.startswith("Bakrid pricing is on, but none of the animals it applies to")
        for warning in body["warnings"]
    )


# ---------------------------------------------------------------------------
# Round 2: the advice window (the planning-02 repair)
# ---------------------------------------------------------------------------
# The repair gives the dashboard's Bakrid advice only from 5 calendar months
# before Bakrid to the day before it. These tests hold that rule against a
# first-principles count (calendar arithmetic written apart from
# app.utils.add_months, ages as completed months) on every day of three
# stretches of the calendar, through the API across a Bakrid, for members
# with and without animals.view, at the farm's local midnight, and they hold
# the owner-facing claims in docs/domain.md and docs/migrations.md against
# the code for every Bakrid in the embedded calendar.
WINDOW_MONTHS = 5  # written out: the projection's default festival hold
DOCS_DIR = BACKEND_DIR.parent / "docs"


def _months_before(day: date, months: int) -> date:
    """``day`` moved back ``months`` calendar months, clamped to that month's
    last day (written apart from app.utils.add_months)."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _completed_months(born: date, on: date) -> int:
    months = (on.year - born.year) * 12 + on.month - born.month
    return months - 1 if on.day < born.day else months


def _festivals() -> list[date]:
    return [occurrence.observed_on for occurrence in bakrid_occurrences()]


def _hold_advice(count: int, festival: date, young: int) -> dict[str, Any]:
    return {
        "key": "bakrid_hold",
        "args": {
            "count": count,
            "festival_date": festival.isoformat(),
            "min_age_months": 12,
            "too_young_count": young,
        },
    }


def _expected_advice(day: date, births: Sequence[date]) -> dict[str, Any] | None:
    """The advice on ``day`` for the counted males born on ``births``: nothing
    before the window of the next Bakrid opens (or past the calendar),
    otherwise the males 12-23 months old on Bakrid day, and apart those 9-11
    months old."""
    festival = next((each for each in _festivals() if each > day), None)
    if festival is None or day < _months_before(festival, WINDOW_MONTHS):
        return None
    ages = [_completed_months(born, festival) for born in births]
    of_age = sum(12 <= age < 24 for age in ages)
    young = sum(9 <= age < 12 for age in ages)
    if of_age:
        return _hold_advice(of_age, festival, young)
    if young:
        return {
            "key": "bakrid_too_young",
            "args": {
                "count": young,
                "festival_date": festival.isoformat(),
                "min_age_months": 12,
            },
        }
    return None


_STRETCHES = {
    # Before the 2027 window to inside the 2028 one, the long gap between.
    "2027-then-2028": (date(2026, 12, 1), date(2028, 5, 10)),
    # The year with two Bakrids (2039-01-05 and 2039-12-26).
    "2039-twice": (date(2038, 7, 20), date(2040, 1, 5)),
    # The calendar's last Bakrid (2050-08-28), then no next date.
    "calendar-end": (date(2050, 3, 1), date(2050, 9, 30)),
}


@pytest.mark.parametrize(("first", "last"), list(_STRETCHES.values()), ids=list(_STRETCHES))
async def test_every_day_of_the_advice_matches_a_first_principles_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, first: date, last: date
) -> None:
    """Every day from ``first`` to ``last``, the service gives exactly the
    first-principles advice. The herd holds a male born on each side of
    every age edge (24, 12 and 9 months before each Bakrid whose window
    falls in the stretch), males born on the first and the last day of a
    month inside each band, a male with only an estimated birth date, and
    the animals the advice must never
    count: a doe, a kept sire, a BREEDING-pen buck, sold, dead and undated
    males, and another farm's male, all of Qurbani age. On every day the
    advice is given, Bakrid is at most 153 days (5 calendar months) away."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    theirs = await owner_with_farm(client, email="r2-neighbour@farm.in", farm_name="Beta Farm")
    their_farm = int(theirs["X-Farm-Id"])
    festivals = [
        each
        for each in _festivals()
        if each > first and _months_before(each, WINDOW_MONTHS) <= last
    ]
    assert festivals
    births: set[date] = set()
    for festival in festivals:
        for months in (9, 12, 24):
            edge = _months_before(festival, months)
            births.update(edge + timedelta(days=shift) for shift in (-1, 0, 1))
        for months in (10, 13, 14, 18, 23):
            born = _months_before(festival, months)
            month_end = calendar.monthrange(born.year, born.month)[1]
            births.update({born.replace(day=1), born.replace(day=month_end)})
    estimated = _months_before(festivals[0], 14) + timedelta(days=3)
    counted = [*sorted(births), estimated]
    of_age = _months_before(festivals[0], 13)
    rows: list[Animal | WeightRecord] = [
        _male(farm_id, f"R2-{index:03d}", born) for index, born in enumerate(sorted(births))
    ]
    rows += [
        _male(farm_id, "R2-EST", None, estimated_dob=estimated),
        _male(farm_id, "R2-DOE", of_age, sex="F", current_bucket="FEMALE_KIDS"),
        _male(farm_id, "R2-SIRE", of_age, retain_as_sire=True),
        _male(farm_id, "R2-BUCK", of_age, current_bucket="BREEDING"),
        _male(farm_id, "R2-SOLD", of_age, status="SOLD", status_date=first),
        _male(farm_id, "R2-DEAD", of_age, status="DEAD", status_date=first),
        _male(farm_id, "R2-UNDATED", None),
        _male(their_farm, "R2-THEIRS", of_age),
    ]
    await _store(rows)

    current = [first]

    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return current[0]

    monkeypatch.setattr("app.services.dashboard.today", frozen_today)
    advised = silent = 0
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        day = first
        while day <= last:
            current[0] = day
            expected = _expected_advice(day, counted)
            assert await bakrid_hold_advisory(db, farm) == expected, day
            if expected is None:
                silent += 1
            else:
                advised += 1
                festival = date.fromisoformat(expected["args"]["festival_date"])
                assert 1 <= (festival - day).days <= 153, day
            day += timedelta(days=1)
    # Both sides of the window were reached.
    assert advised > 0 and silent > 0


async def test_through_the_api_the_advice_ends_on_bakrid_day_and_returns_for_the_next(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/dashboard for one herd from the day before the 2027 window to
    the opening of the 2028 one. K5 (born 2026-03-01, 26 kg from 2026-11-01)
    is market ready the whole time and 14 months old on Bakrid 2027; YOUNG
    (born 2026-07-01, 25 kg from 2027-04-01) is 10 on Bakrid 2027 and 22 on
    Bakrid 2028. The sale suggestions never change with the window; the
    advice appears on the opening day, is still there the day before Bakrid,
    is gone on Bakrid day and through the gap, and comes back for 2028
    without K5 (26 months on that day: an adult, not a finisher)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    k5 = _male(farm_id, "R2-K5", date(2026, 3, 1))
    young = _male(farm_id, "R2-YOUNG", date(2026, 7, 1))
    await _store([k5, young])
    await _store(
        [
            WeightRecord(farm_id=farm_id, animal_id=k5.id, date=date(2026, 11, 1), weight_kg=26.0),
            WeightRecord(
                farm_id=farm_id, animal_id=young.id, date=date(2027, 4, 1), weight_kg=25.0
            ),
        ]
    )
    bakrid_2027 = _hold_advice(1, date(2027, 5, 17), 1)
    bakrid_2028 = _hold_advice(1, date(2028, 5, 5), 0)
    both = [("R2-K5", "SELL"), ("R2-YOUNG", "SELL")]
    for day, suggestions, advice in (
        (date(2026, 12, 16), [("R2-K5", "SELL")], None),
        (date(2026, 12, 17), [("R2-K5", "SELL")], bakrid_2027),
        (date(2027, 5, 16), both, bakrid_2027),
        (date(2027, 5, 17), both, None),
        (date(2027, 12, 4), both, None),
        (date(2027, 12, 5), both, bakrid_2028),
    ):
        _freeze(monkeypatch, day)
        response = await client.get("/api/dashboard", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert [(s["animal"]["tag_number"], s["to"]) for s in body["suggestions"]] == (
            suggestions
        ), day
        assert body["advisory"] == advice, day


async def _member(
    client: httpx.AsyncClient, owner: dict[str, str], name: str, permissions: list[str]
) -> dict[str, str]:
    role = await client.post(
        "/api/team/roles", json={"name": name, "permissions": permissions}, headers=owner
    )
    assert role.status_code == 201, role.text
    email = f"{name.lower().replace(' ', '-')}@farm.in"
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": name,
            "email": email,
            "password": "workerpass123",
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    member, _ = await provisioned_worker_login(client, email, "workerpass123")
    return member | {"X-Farm-Id": owner["X-Farm-Id"]}


async def test_a_member_who_may_view_animals_gets_the_owners_window_and_others_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window is the farm's, whoever reads the dashboard: a member with
    animals.view gets exactly the owner's advice on the opening day and
    nothing the day before; a dashboard-only member gets nothing either day."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _store(
        [_male(farm_id, "R2-Q", date(2026, 4, 1)), _male(farm_id, "R2-Y", date(2026, 7, 1))]
    )
    viewer = await _member(client, owner, "Herd Viewer", ["dashboard.view", "animals.view"])
    glance = await _member(client, owner, "Dashboard Glance", ["dashboard.view"])
    for day, expected in (
        (date(2026, 12, 16), None),
        (date(2026, 12, 17), _hold_advice(1, date(2027, 5, 17), 1)),
    ):
        _freeze(monkeypatch, day)
        for who, headers, want in (
            ("owner", owner, expected),
            ("viewer", viewer, expected),
            ("glance", glance, None),
        ):
            response = await client.get("/api/dashboard", headers=headers)
            assert response.status_code == 200, (who, response.text)
            assert response.json()["advisory"] == want, (who, day)


class _Clock:
    """Stands in for app.utils.datetime: ``now`` is one fixed instant."""

    def __init__(self, instant: datetime) -> None:
        self.instant = instant

    def now(self, tz: tzinfo | None = None) -> datetime:
        return self.instant.astimezone(tz) if tz is not None else self.instant


async def test_the_window_opens_at_the_farms_local_midnight(
    client: httpx.AsyncClient,
) -> None:
    """The window is counted in the farm's own days (Asia/Kolkata, UTC+5:30),
    not the server's: at 23:59:59 on 16 December 2026 farm time (18:29:59
    UTC) there is no advice; one second later, 00:00 on the 17th farm time
    while it is still the 16th in UTC, the 2027 window is open."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store([_male(farm_id, "R2-IST", date(2026, 4, 1))])
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        assert farm.timezone == "Asia/Kolkata"
        for instant, expected in (
            (datetime(2026, 12, 16, 18, 29, 59, tzinfo=UTC), None),
            (datetime(2026, 12, 16, 18, 30, tzinfo=UTC), _hold_advice(1, date(2027, 5, 17), 0)),
        ):
            with pytest.MonkeyPatch.context() as clock:
                clock.setattr("app.utils.datetime", _Clock(instant))
                advice = await bakrid_hold_advisory(db, farm)
            assert advice == expected, instant


def _squashed(name: str) -> str:
    return re.sub(r"\s+", " ", (DOCS_DIR / name).read_text(encoding="utf-8"))


def test_the_docs_claims_about_the_sell_only_stretch_hold_for_every_bakrid() -> None:
    """docs/domain.md and the owner's release note in docs/migrations.md say
    that before the advice opens, a market-ready male of Qurbani age shows
    only on the sale suggestions, 'one who will be 13–14 months old, whom the
    projection would keep for Bakrid, for up to about two months', and that
    for Bakrid on 17 May 2027 the advice opens on 17 December 2026.

    Checked against the code for every Bakrid in the embedded calendar. The
    projection (sale age 9, the default 5-month hold, minimum age 12) keeps
    the males who finish 3-5 months before Bakrid's month, by month index:
    those born 12-14 months before it. Of those, the ones of Qurbani age on
    the day (the others get the too-young notice, never 'keep') reach the
    sale rule's 8 months either after the advice opens, or before it only
    when they will be 13 or 14 on the day, and never more than about two
    months (at most 62 days) before."""
    domain = _squashed("domain.md")
    migrations = _squashed("migrations.md")
    assert (
        "one who will be 13–14 months old, whom the projection would keep for Bakrid, "
        "for up to about two months" in domain
    )
    assert (
        "one who will be 13-14 months old, whom the projection would keep for Bakrid, "
        "for up to about two months" in migrations
    )
    assert "for Bakrid on 17 May 2027 it opens on 17 December 2026" in migrations
    assert bakrid_advice_festival(date(2026, 12, 16)) is None
    assert bakrid_advice_festival(date(2026, 12, 17)) == date(2027, 5, 17)

    longest = 0
    ages_waiting: set[int] = set()
    for festival in _festivals():
        opens = _months_before(festival, WINDOW_MONTHS)
        assert bakrid_advice_festival(opens) == festival, festival
        assert bakrid_advice_festival(opens - timedelta(days=1)) is None, festival
        for months in (12, 13, 14):
            year, month = divmod(festival.year * 12 + festival.month - 1 - months, 12)
            month += 1
            for day in range(1, calendar.monthrange(year, month)[1] + 1):
                born = date(year, month, day)
                age = _completed_months(born, festival)
                if age < 12:
                    continue
                ready = born + timedelta(days=230)
                while _completed_months(born, ready) < 8:
                    ready += timedelta(days=1)
                wait = (opens - ready).days
                if wait > 0:
                    ages_waiting.add(age)
                    longest = max(longest, wait)
    assert ages_waiting == {13, 14}
    assert 31 < longest <= 62
