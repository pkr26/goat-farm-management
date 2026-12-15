"""Independent tests for planning-17 (be-simulation-economics-6): past 12
months a male's live weight runs in a straight line from the MALE yearling
weight (the heaviest 0-12 month weight x (1 + young_male_weight_premium)) to
the adult buck weight, never above the buck and never falling back to it.

The finding: weight_at_age already ran a line from the yearling weight toward
the BUCK's adult weight, and male_weight_at_age multiplied that line by
(1 + premium) again. On the defaults (25.6 kg yearling, 10% premium, 35 kg
buck, adult at 24 months) a 23-month male priced at 37.64 kg, then the curve
fell back to 35 kg at 24 months: a 23-month sale earned more per head than a
24-month one, and a Bakrid hold that carried males past 20 months sold them
heavier than a mature buck.

These tests use their own oracle: the expected curve is rebuilt with exact
rational arithmetic (fractions.Fraction of the binary floats the schema
holds), never by calling the code under test. Engine runs go end to end
through POST /api/simulation/run on a males-only herd (no does, no bucks, no
mortality, flat prices, no festival uplift), so each sold head's kilograms are
its revenue divided by the row's own meat price. February 2051 lies past the
embedded Bakrid calendar, so an explicit festival list is the user's own.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Sequence
from datetime import timedelta
from fractions import Fraction
from itertools import pairwise
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

import app.api._run_limits as run_limits
from app.db import get_sessionmaker
from app.models import (
    Animal,
    BreedingRecord,
    Farm,
    KiddingRecord,
    KidEntry,
    PlannerPlan,
    SimulationScenario,
    WeightRecord,
)
from app.simulation.assumptions import GrowthAssumptions, SimulationAssumptions
from app.simulation.defaults import PRESET_FACTORIES, System, get_preset
from app.simulation.engine import male_weight_at_age, weight_at_age
from app.utils import add_months, today

from .conftest import owner_with_farm
from .type_helpers import JsonObject, json_object, json_objects

BASE_PRICE = 400.0
START = "2051-02"
DEFAULT_BUCK = 35.0
# The default stall-fed yearling (weight_by_age_months[12]).
DEFAULT_YEARLING = 25.6

_SYSTEMS: tuple[System, ...] = ("stall_fed", "semi_intensive")


@pytest.fixture(autouse=True)
def _fresh_run_budget() -> Iterator[None]:
    """Several tests below run a dozen simulations; start each from an empty
    in-process run budget so no other test's spend leaks in."""
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()
    yield
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()


# --- the oracle ---------------------------------------------------------------


def _expected_male_kg(growth: GrowthAssumptions, age: int) -> Fraction:
    """The intended male curve, in exact arithmetic.

    Ages up to 12: the table weight (the birth weight at age 0 or below) times
    (1 + premium), exactly as before planning-17. From 12 months: a straight
    line from the male yearling (max(table) x (1 + premium)) to the buck,
    reached at adult_weight_age_months, and never above the buck."""
    premium = 1 + Fraction(growth.young_male_weight_premium)
    buck = Fraction(growth.adult_weight_buck_kg)
    adult_age = growth.adult_weight_age_months
    if age >= adult_age:
        return buck
    table = growth.weight_by_age_months
    if age <= 12:
        base = growth.birth_weight_kg if age <= 0 else table[age]
        return min(Fraction(base) * premium, buck)
    male_yearling = Fraction(max(table)) * premium
    line = male_yearling + Fraction(age - 12, adult_age - 12) * (buck - male_yearling)
    return min(line, buck)


def _pre_fix_male_kg(growth: GrowthAssumptions, age: int) -> float:
    """The formula the finding names (the female line toward the BUCK's
    weight, times 1 + premium again below the adult age), for comparison."""
    weight = weight_at_age(age, growth, growth.adult_weight_buck_kg)
    if age < growth.adult_weight_age_months:
        return weight * (1.0 + growth.young_male_weight_premium)
    return weight


def _growth(
    curve: Sequence[float],
    *,
    premium: float,
    adult_age: int,
    buck: float,
    doe: float | None = None,
) -> GrowthAssumptions:
    return GrowthAssumptions(
        birth_weight_kg=curve[0],
        weight_by_age_months=list(curve),
        young_male_weight_premium=premium,
        adult_weight_age_months=adult_age,
        adult_weight_buck_kg=buck,
        adult_weight_doe_kg=doe if doe is not None else max(curve),
    )


# Curves: the two shipped regimes, a curve that plateaus well before 12
# months, and a steep one from a heavy breed.
_STALL = list(GrowthAssumptions().weight_by_age_months)
_SEMI = list(GrowthAssumptions(growth_regime="semi_intensive").weight_by_age_months)
_PLATEAU = [3.0, 5.0, 7.0, 9.0, 11.0, 13.0, 15.0, 17.0, 19.0, 20.0, 20.0, 20.0, 20.0]
_STEEP = [3.5 + 3.1 * month for month in range(13)]


def _grid() -> list[tuple[str, GrowthAssumptions]]:
    cases: list[tuple[str, GrowthAssumptions]] = []
    for curve_name, curve in (
        ("stall", _STALL),
        ("semi", _SEMI),
        ("plateau", _PLATEAU),
        ("steep", _STEEP),
    ):
        for premium in (0.0, 0.05, 0.1, 0.25, 0.5):
            male_yearling = max(curve) * (1.0 + premium)
            for adult_age in (13, 14, 24, 60, 120):
                for buck_name, buck in (
                    ("at-floor", male_yearling),
                    ("just-over", male_yearling + 0.01),
                    ("heavy", male_yearling + 15.0),
                ):
                    label = f"{curve_name}-p{premium}-adult{adult_age}-{buck_name}"
                    cases.append(
                        (label, _growth(curve, premium=premium, adult_age=adult_age, buck=buck))
                    )
    return cases


_GRID = _grid()


# --- the curve ----------------------------------------------------------------


@pytest.mark.parametrize(("label", "growth"), _GRID, ids=[case[0] for case in _GRID])
def test_the_male_curve_is_the_exact_line_from_the_male_yearling_to_the_buck(
    label: str, growth: GrowthAssumptions
) -> None:
    """Every case is admitted by the schema; from age -2 to well past the
    adult age the male weight equals the exact-arithmetic oracle, never falls
    month on month, never passes the buck, and is exactly the buck from the
    adult age on."""
    SimulationAssumptions(growth=growth)
    buck = growth.adult_weight_buck_kg
    ages = range(-2, growth.adult_weight_age_months + 25)
    weights = [male_weight_at_age(age, growth, buck) for age in ages]
    for age, weight in zip(ages, weights, strict=True):
        assert weight == pytest.approx(float(_expected_male_kg(growth, age)), rel=1e-12), (
            label,
            age,
        )
        assert weight <= buck, (label, age, weight)
    for age, (earlier, later) in zip(ages[1:], pairwise(weights), strict=True):
        assert later >= earlier, (label, age, earlier, later)
    for age in range(growth.adult_weight_age_months, growth.adult_weight_age_months + 25):
        assert male_weight_at_age(age, growth, buck) == buck, (label, age)


def test_with_no_premium_the_male_curve_is_bit_identical_to_the_pre_fix_curve() -> None:
    """With a zero premium nothing was counted twice, so nothing may move: the
    male curve is the female-shaped line toward the buck at every age."""
    for curve in (_STALL, _SEMI, _PLATEAU, _STEEP):
        for adult_age in (13, 24, 120):
            growth = _growth(curve, premium=0.0, adult_age=adult_age, buck=max(curve) + 9.5)
            for age in range(-1, adult_age + 12):
                assert male_weight_at_age(
                    age, growth, growth.adult_weight_buck_kg
                ) == _pre_fix_male_kg(growth, age), (curve, adult_age, age)


def test_males_to_12_months_keep_the_pre_fix_weights_on_every_preset() -> None:
    """The fix is past 12 months only: kids, weaners and growers to 12 months
    weigh exactly what they did (table x 1.1) on every breed and system."""
    for name in sorted(PRESET_FACTORIES):
        for system in _SYSTEMS:
            growth = get_preset(name, system).growth
            for age in range(-1, 13):
                assert male_weight_at_age(
                    age, growth, growth.adult_weight_buck_kg
                ) == _pre_fix_male_kg(growth, age), (name, system, age)


def test_no_preset_male_is_lighter_than_a_female_or_heavier_than_its_buck() -> None:
    """Every preset's buck is at least its doe, so at every age 0-48 a male
    weighs at least a female contemporary (the premium never turns into a
    deficit past 12 months), and never more than the preset's own buck."""
    for name in sorted(PRESET_FACTORIES):
        for system in _SYSTEMS:
            growth = get_preset(name, system).growth
            buck = growth.adult_weight_buck_kg
            doe = growth.adult_weight_doe_kg
            assert buck >= doe, (name, system)
            for age in range(49):
                male = male_weight_at_age(age, growth, buck)
                female = weight_at_age(age, growth, doe)
                assert male >= female, (name, system, age, male, female)
                assert male <= buck, (name, system, age, male)


def test_the_finding_probe_ages_12_to_25_on_the_defaults() -> None:
    """The finding's probe re-derived: the male yearling is 25.6 x 1.1 =
    28.16 kg and gains (35 - 28.16) / 12 = 0.57 kg a month to 35 kg at 24
    months. The pre-fix curve passed the 35 kg buck at 20 months (35.05 kg)
    and read 37.64 kg at 23 months before falling back to 35 kg at 24."""
    growth = GrowthAssumptions()
    expected = [28.16 + 0.57 * (age - 12) for age in range(12, 24)] + [35.0, 35.0]
    actual = [male_weight_at_age(age, growth, DEFAULT_BUCK) for age in range(12, 26)]
    assert actual == pytest.approx(expected, abs=1e-9)
    pre_fix = [_pre_fix_male_kg(growth, age) for age in range(12, 26)]
    assert pre_fix[8] == pytest.approx(35.05, abs=0.005)  # 20 months, over the buck
    assert pre_fix[11] == pytest.approx(37.64, abs=0.005)  # 23 months
    # Every age from 13 to 23 now weighs less than the pre-fix double count,
    # and the same at 12 and from 24 on.
    for age, now, before in zip(range(12, 26), actual, pre_fix, strict=True):
        if 13 <= age <= 23:
            assert now < before, age
        else:
            assert now == pytest.approx(before, rel=1e-12), age


def test_a_male_at_age_zero_or_below_is_the_birth_weight_plus_the_premium() -> None:
    growth = GrowthAssumptions()
    for age in (-5, -1, 0):
        assert male_weight_at_age(age, growth, DEFAULT_BUCK) == pytest.approx(2.5 * 1.1)


def test_an_adult_age_of_13_steps_straight_from_the_male_yearling_to_the_buck() -> None:
    growth = _growth(_STALL, premium=0.1, adult_age=13, buck=30.0)
    assert male_weight_at_age(12, growth, 30.0) == pytest.approx(28.16)
    assert male_weight_at_age(13, growth, 30.0) == 30.0
    assert male_weight_at_age(40, growth, 30.0) == 30.0


# --- the schema rule ----------------------------------------------------------


def _admitted(**growth: Any) -> bool:
    try:
        SimulationAssumptions.model_validate_json(json.dumps({"growth": growth}))
    except ValidationError:
        return False
    return True


def test_the_buck_floor_has_only_a_milligram_of_slack() -> None:
    """The default male yearling is 28.160000000000004 kg in binary floating
    point. 28.16 typed is admitted, and so is anything within a milligram of
    the floor; two milligrams under is refused."""
    assert _admitted(adult_weight_buck_kg=28.16)
    assert _admitted(adult_weight_buck_kg=25.6 * 1.1)
    assert _admitted(adult_weight_buck_kg=28.1599991)
    assert not _admitted(adult_weight_buck_kg=28.159998)
    assert not _admitted(adult_weight_buck_kg=28.15)
    # The rule the finding asked for, not the old one: a buck between the
    # female yearling (25.6 kg) and the male yearling is now refused.
    assert not _admitted(adult_weight_buck_kg=27.0)
    assert not _admitted(adult_weight_buck_kg=DEFAULT_YEARLING)


@pytest.mark.parametrize(
    ("premium", "regime", "floor", "under"),
    [
        (0.0, "stall_fed", 25.6, 25.59),
        (0.25, "stall_fed", 32.0, 31.99),
        (0.5, "stall_fed", 38.4, 38.39),
        (0.1, "semi_intensive", 21.56, 21.55),
        (0.5, "semi_intensive", 29.4, 29.39),
    ],
)
def test_the_buck_floor_follows_the_premium_and_the_growth_regime(
    premium: float, regime: str, floor: float, under: float
) -> None:
    """The floor is the regime's own 12-month weight (25.6 kg stall-fed,
    19.6 kg semi-intensive) x (1 + premium); the figure typed to two decimals
    is admitted and a hundredth under it is refused."""
    base: dict[str, Any] = {"growth_regime": regime, "young_male_weight_premium": premium}
    assert _admitted(**base, adult_weight_buck_kg=floor)
    assert not _admitted(**base, adult_weight_buck_kg=under)


def test_the_doe_floor_does_not_take_the_young_male_premium() -> None:
    """Only the buck carries the premium: a doe at the 25.6 kg yearling is
    still admitted at the highest premium, and a doe under it still is not."""
    assert _admitted(
        young_male_weight_premium=0.5, adult_weight_buck_kg=40.0, adult_weight_doe_kg=25.6
    )
    assert not _admitted(
        young_male_weight_premium=0.5, adult_weight_buck_kg=40.0, adult_weight_doe_kg=25.59
    )


def test_the_refusal_names_the_buck_field_and_the_floor() -> None:
    with pytest.raises(ValidationError) as excinfo:
        SimulationAssumptions.model_validate_json(
            json.dumps({"growth": {"young_male_weight_premium": 0.4}})
        )
    message = str(excinfo.value)
    assert "adult_weight_buck_kg" in message
    assert "35.84" in message  # 25.6 x 1.4
    assert "young_male_weight_premium" in message


# --- end to end through the run endpoint ---------------------------------------


def _payload(
    events: list[dict[str, Any]],
    *,
    sale_age: int,
    festival: list[int] | None = None,
    hold: int = 0,
    regime: str = "stall_fed",
    horizon: int = 12,
) -> dict[str, Any]:
    return {
        "meta": {"horizon_months": horizon, "start_year_month": START},
        "herd": {"does": 0, "bucks": 0, "auto_purchase_bucks": False},
        "growth": {"growth_regime": regime, "sale_age_months": sale_age},
        "reproduction": {"conception_rate": 0.0},
        "mortality": {"kid_pre_weaning": 0.0, "kid_post_weaning": 0.0, "grower": 0.0, "adult": 0.0},
        "culling": {"doe_cull_rate_annual": 0.0, "buck_rotation_years": 10},
        "sales": {
            "meat_price_per_kg": BASE_PRICE,
            "festival_sale_months": festival if festival is not None else [],
            # An explicit null anchor marks the list as the user's own (planning-01),
            # even [10], which is also the 2026-08 preset's first Bakrid month.
            "festival_months_anchor": None,
            "festival_hold_months": hold,
            "eid_price_uplift": 0.0,
            "monthly_meat_price_multipliers": [1.0] * 12,
            "annual_livestock_price_growth_rate": 0.0,
        },
        "events": events,
    }


def _finishers(month: int, count: float, sale_age: int) -> dict[str, Any]:
    """Males bought one month short of the sale age finish in that month."""
    return {
        "month": month,
        "kind": "purchase",
        "animal_class": "male_grower",
        "count": count,
        "age_months": sale_age - 1,
    }


async def _run(
    client: httpx.AsyncClient, headers: dict[str, str], payload: dict[str, Any]
) -> JsonObject:
    resp = await client.post("/api/simulation/run", json={"assumptions": payload}, headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _sold(body: JsonObject) -> list[tuple[int, float, float]]:
    """(month, head, kg a head) for every month that sold young stock."""
    out: list[tuple[int, float, float]] = []
    for row in json_objects(body["months"]):
        if row["sales_head"]:
            kg = row["sales_revenue"] / row["sales_head"] / row["meat_price_per_kg"]
            out.append((row["month"], row["sales_head"], kg))
    return out


@pytest.mark.parametrize("regime", ["stall_fed", "semi_intensive"])
async def test_the_run_endpoint_prices_sale_ages_12_to_24_on_a_rising_line_under_the_buck(
    client: httpx.AsyncClient, regime: str
) -> None:
    """The sale-age axis the optimizer searches (sale age <= 24): one run per
    sale age, five males each, sold in the purchase month. Each head sells at
    the oracle's weight, the kilograms rise strictly with every month of age,
    and no sale age outweighs the 35 kg buck (pre-fix: 37.64 kg at 23 months,
    then 35 kg at 24)."""
    headers = await owner_with_farm(client)
    growth = SimulationAssumptions.model_validate_json(
        json.dumps({"growth": {"growth_regime": regime}})
    ).growth
    per_head: list[float] = []
    for sale_age in range(12, 25):
        body = await _run(
            client,
            headers,
            _payload([_finishers(1, 5.0, sale_age)], sale_age=sale_age, regime=regime),
        )
        assert body["model_version"] == "3.8.0"  # 3.8.0 since planning-02
        sold = _sold(body)
        assert [month for month, _, _ in sold] == [1], (sale_age, sold)
        assert sold[0][1] == pytest.approx(5.0)
        kg = sold[0][2]
        assert kg == pytest.approx(float(_expected_male_kg(growth, sale_age)), rel=1e-9), sale_age
        assert kg <= DEFAULT_BUCK + 1e-9, sale_age
        per_head.append(kg)
    assert all(later > earlier for earlier, later in pairwise(per_head)), per_head
    assert per_head[-1] == pytest.approx(DEFAULT_BUCK)


async def test_the_run_endpoint_never_sells_a_longer_bakrid_hold_lighter(
    client: httpx.AsyncClient,
) -> None:
    """The festival-hold axis (hold <= 12): yearling finishers (sale age 13)
    finish in month 1 and are held 0..11 months for a festival in month
    1 + hold, so they sell at 13..24 months. The kilograms a head never fall
    as the hold grows; pre-fix a 10-month hold sold at 37.64 kg and an
    11-month hold at 35 kg."""
    headers = await owner_with_farm(client)
    growth = GrowthAssumptions()
    per_head: list[float] = []
    for hold in range(12):
        festival = [1 + hold] if hold else []
        body = await _run(
            client,
            headers,
            _payload([_finishers(1, 4.0, 13)], sale_age=13, festival=festival, hold=hold),
        )
        sold = _sold(body)
        assert [month for month, _, _ in sold] == [1 + hold], (hold, sold)
        kg = sold[0][2]
        assert kg == pytest.approx(float(_expected_male_kg(growth, 13 + hold)), rel=1e-9), hold
        assert kg <= DEFAULT_BUCK + 1e-9
        per_head.append(kg)
    assert all(later > earlier for earlier, later in pairwise(per_head)), per_head
    assert per_head[-1] == pytest.approx(DEFAULT_BUCK)


async def test_the_run_endpoint_holds_a_24_month_male_at_the_buck_weight_for_a_year(
    client: httpx.AsyncClient,
) -> None:
    """The longest reach: sale age 24 with a 12-month hold carries males to 36
    months. Past the adult age they weigh the buck, every month, so the
    festival sale is exactly the 35 kg buck (no rise, no fall)."""
    headers = await owner_with_farm(client)
    body = await _run(
        client,
        headers,
        _payload([_finishers(1, 3.0, 24)], sale_age=24, festival=[13], hold=12, horizon=14),
    )
    sold = _sold(body)
    assert [month for month, _, _ in sold] == [13]
    assert sold[0][2] == pytest.approx(DEFAULT_BUCK, rel=1e-12)


async def test_a_grower_chain_from_13_to_24_months_is_bought_fed_insured_and_sold_on_the_line(
    client: httpx.AsyncClient,
) -> None:
    """Not a festival pen this time: the grower chain itself (sale age 24).
    Ten 13-month males bought in month 1 are priced at the line's 13-month
    weight (28.16 + 0.57 = 28.73 kg, so 10 x 28.73 x 400 = 114,920), stand
    one month older at each month end (insured at 14..23 months), eat a
    grower ration that grows with that weight, and sell at the 35 kg buck in
    month 11. Pre-fix the 23-month pen was insured at 37.64 kg a head."""
    headers = await owner_with_farm(client)
    growth = GrowthAssumptions()
    payload = _payload(
        [
            {
                "month": 1,
                "kind": "purchase",
                "animal_class": "male_grower",
                "count": 10.0,
                "age_months": 13,
            }
        ],
        sale_age=24,
    )
    body = await _run(client, headers, payload)
    months = json_objects(body["months"])
    insurance_rate = (
        SimulationAssumptions.model_validate_json(
            json.dumps(payload)
        ).costs.insurance_pct_stock_value_annual
        / 12.0
    )
    assert months[0]["purchase_cost"] == pytest.approx(10 * 28.73 * BASE_PRICE, rel=1e-12)
    insured = [row["insurance_cost"] / (insurance_rate * BASE_PRICE) / 10.0 for row in months[:10]]
    expected = [float(_expected_male_kg(growth, 13 + month)) for month in range(1, 11)]
    assert insured == pytest.approx(expected, rel=1e-9)
    assert max(insured) < DEFAULT_BUCK
    concentrate = [row["feed_concentrate_kg"] for row in months[:10]]
    for month in range(10):
        assert concentrate[month] / concentrate[0] == pytest.approx(
            expected[month] / expected[0], rel=1e-9
        ), month
    ((sold_month, sold_head, sold_kg),) = _sold(body)
    assert sold_month == 11
    assert sold_head == pytest.approx(10.0)
    assert sold_kg == pytest.approx(DEFAULT_BUCK, rel=1e-12)


async def test_the_run_endpoint_refuses_a_buck_under_the_male_yearling_on_every_entry(
    client: httpx.AsyncClient,
) -> None:
    """The ad-hoc run, a scenario save, a planner run and a planner save all
    answer 422 for a 28.15 kg buck under the 28.16 kg male yearling, and all
    admit the 28.16 kg buck."""
    headers = await owner_with_farm(client)
    too_light = _payload([], sale_age=9)
    too_light["growth"]["adult_weight_buck_kg"] = 28.15
    at_floor = _payload([], sale_age=9)
    at_floor["growth"]["adult_weight_buck_kg"] = 28.16
    for doc in (too_light, at_floor):
        # The Planner works a requirement chain backward only with a
        # conception rate above zero (no does are bred either way).
        doc["reproduction"]["conception_rate"] = 0.85
    targets = [{"year_month": "2051-11", "animal_class": "male_grower", "count": 4.0}]

    async def post(url: str, body: dict[str, Any]) -> httpx.Response:
        return await client.post(url, json=body, headers=headers)

    for doc, status in ((too_light, 422), (at_floor, 200)):
        resp = await post("/api/simulation/run", {"assumptions": doc})
        assert resp.status_code == status, resp.text
        resp = await post("/api/planner/plan", {"assumptions": doc, "targets": targets})
        assert resp.status_code == status, resp.text
        name = f"buck {doc['growth']['adult_weight_buck_kg']}"
        resp = await post("/api/simulation/scenarios", {"name": name, "assumptions": doc})
        assert resp.status_code == (201 if status == 200 else 422), resp.text
        resp = await post(
            "/api/planner/plans",
            {"name": name, "start_year_month": START, "targets": targets, "assumptions": doc},
        )
        assert resp.status_code == (201 if status == 200 else 422), resp.text
        if status == 422:
            assert "adult_weight_buck_kg" in resp.text
    listed = json_objects(
        json_object((await client.get("/api/simulation/scenarios", headers=headers)).json())[
            "items"
        ]
    )
    assert [(item["name"], item["valid"]) for item in listed] == [("buck 28.16", True)]


# --- documents saved before the rule ------------------------------------------


def _pre_fix_document(buck: float = 27.0) -> dict[str, Any]:
    """A complete document the pre-fix schema admitted: its 27 kg buck clears
    the 25.6 kg yearling but not the 28.16 kg male yearling."""
    document = json_object(json.loads(SimulationAssumptions().model_dump_json()))
    document["growth"]["adult_weight_buck_kg"] = buck
    return document


async def test_a_scenario_saved_before_the_rule_is_flagged_not_a_500_and_can_be_repaired(
    client: httpx.AsyncClient,
) -> None:
    """The plan's stated risk: a saved scenario whose buck sits between the
    yearling and the male yearling stops validating. It must stay listed
    (valid=False, with a reason), answer 422 on open, run and compare (never
    500), and take a repaired document through PATCH."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        legacy = SimulationScenario(
            farm_id=farm_id,
            name="Pre-fix heavy goat",
            notes="",
            assumptions=json.dumps(_pre_fix_document()),
        )
        db.add(legacy)
        await db.commit()
        legacy_id = legacy.id
    good = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Current", "assumptions": _pre_fix_document(buck=35.0)},
        headers=headers,
    )
    assert good.status_code == 201, good.text

    listed = await client.get("/api/simulation/scenarios", headers=headers)
    assert listed.status_code == 200, listed.text
    items = {item["name"]: item for item in json_objects(json_object(listed.json())["items"])}
    assert items["Pre-fix heavy goat"]["valid"] is False
    assert items["Pre-fix heavy goat"]["assumptions"] is None
    assert "no longer validate" in items["Pre-fix heavy goat"]["validation_error"]
    assert items["Current"]["valid"] is True

    one = await client.get(f"/api/simulation/scenarios/{legacy_id}", headers=headers)
    assert one.status_code == 422, one.text
    run = await client.post(f"/api/simulation/scenarios/{legacy_id}/run", headers=headers)
    assert run.status_code == 422, run.text
    compare = await client.get(
        "/api/simulation/scenarios/compare", params={"ids": str(legacy_id)}, headers=headers
    )
    assert compare.status_code == 422, compare.text

    repaired = await client.patch(
        f"/api/simulation/scenarios/{legacy_id}",
        json={"expected_revision": 1, "assumptions": _pre_fix_document(buck=28.16)},
        headers=headers,
    )
    assert repaired.status_code == 200, repaired.text
    assert json_object(repaired.json())["valid"] is True
    run = await client.post(f"/api/simulation/scenarios/{legacy_id}/run", headers=headers)
    assert run.status_code == 200, run.text


async def test_a_plan_saved_before_the_rule_is_flagged_not_a_500(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    document = _pre_fix_document()
    async with get_sessionmaker()() as db:
        plan = PlannerPlan(
            farm_id=farm_id,
            name="Pre-fix Bakrid plan",
            notes="",
            start_year_month=document["meta"]["start_year_month"],
            targets=json.dumps(
                [{"year_month": "2027-05", "animal_class": "male_grower", "count": 6.0}]
            ),
            assumptions=json.dumps(document),
        )
        db.add(plan)
        await db.commit()
        plan_id = plan.id
    listed = await client.get("/api/planner/plans", headers=headers)
    assert listed.status_code == 200, listed.text
    (item,) = json_objects(json_object(listed.json())["items"])
    assert item["id"] == plan_id
    assert item["valid"] is False
    assert "no longer validate" in item["validation_error"]
    one = await client.get(f"/api/planner/plans/{plan_id}", headers=headers)
    assert one.status_code == 422, one.text


# --- the farm calibration -------------------------------------------------------


# (tag, sex, age in months or None for an undated adult, latest weight in kg)
type _Weighed = tuple[str, str, int | None, float]


async def _add_weighed(farm_id: int, rows: Sequence[_Weighed]) -> None:
    """Each animal with one weight record dated the farm's today. Rows are
    written straight to the database, so a weight the API would refuse but
    the weight_records CHECK (0, 1000] admits can stand in for a legacy or
    mis-keyed record."""
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        reference = today(farm.timezone)
        for tag, sex, age, weight in rows:
            dob = add_months(reference, -age) if age is not None else None
            animal = Animal(
                farm_id=farm_id,
                tag_number=tag,
                sex=sex,
                source="PURCHASED",
                current_bucket="FOUNDATION",
                date_of_birth=dob,
                purchase_date=dob if dob is not None else reference - timedelta(days=60),
                status="ACTIVE",
            )
            db.add(animal)
            await db.flush()
            db.add(
                WeightRecord(farm_id=farm_id, animal_id=animal.id, date=reference, weight_kg=weight)
            )
        await db.commit()


async def _calibrate(
    client: httpx.AsyncClient, headers: dict[str, str], system: System = "stall_fed"
) -> httpx.Response:
    return await client.get(
        "/api/simulation/calibration", params={"system": system}, headers=headers
    )


def _young_stock(yearling_kg: float, sex: str = "F", prefix: str = "Y") -> list[_Weighed]:
    """Five weighed young animals at 3, 6 and 12 months; the farm's curve then
    reads 12, 20 and ``yearling_kg`` kg at those ages."""
    return [
        (f"{prefix}-1", sex, 3, 12.0),
        (f"{prefix}-2", sex, 3, 12.0),
        (f"{prefix}-3", sex, 6, 20.0),
        (f"{prefix}-4", sex, 6, 20.0),
        (f"{prefix}-5", sex, 12, yearling_kg),
    ]


def _assert_curve_is_sound(body: JsonObject) -> SimulationAssumptions:
    assumptions = SimulationAssumptions.model_validate(body["assumptions"])
    growth = assumptions.growth
    buck = growth.adult_weight_buck_kg
    weights = [male_weight_at_age(age, growth, buck) for age in range(49)]
    assert all(later >= earlier for earlier, later in pairwise(weights)), weights
    assert max(weights) <= buck
    paths = [row["path"] for row in json_objects(body["evidence"])]
    assert paths.count("growth.adult_weight_buck_kg") <= 1, paths
    return assumptions


def _evidence(body: JsonObject, path: str) -> JsonObject | None:
    rows = [row for row in json_objects(body["evidence"]) if row["path"] == path]
    return rows[0] if rows else None


async def test_calibration_with_mis_keyed_heavy_yearlings_still_answers(
    client: httpx.AsyncClient,
) -> None:
    """Three yearlings carry DB-legal but absurd 950 kg weights (the
    weight_records CHECK admits up to 1000 kg; the calibration's own curve
    clamp exists because 'a single decimal-point slip must not 500 every later
    calibration'). Before planning-17 the endpoint answered 200, lifting the
    buck to the 950 kg yearling. The male-yearling floor is 950 x 1.1 =
    1045 kg, over the schema's 1000 kg ceiling: whatever the calibration does
    with it, it must still answer with a document its own schema admits."""
    headers = await owner_with_farm(client)
    await _add_weighed(
        int(headers["X-Farm-Id"]),
        [
            ("SLIP-1", "F", 3, 12.0),
            ("SLIP-2", "F", 6, 20.0),
            ("SLIP-3", "F", 12, 950.0),
            ("SLIP-4", "F", 12, 950.0),
            ("SLIP-5", "F", 12, 950.0),
        ],
    )
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    assumptions = _assert_curve_is_sound(json_object(resp.json()))
    assert assumptions.growth.adult_weight_buck_kg <= 1000.0


@pytest.mark.parametrize("system", _SYSTEMS)
async def test_calibration_lifts_the_buck_only_when_the_young_stock_outgrows_it(
    client: httpx.AsyncClient, system: System
) -> None:
    """A farm whose yearlings weigh 30 kg (male yearling 33 kg) keeps the
    preset's 35 kg buck with no buck evidence line; once its yearlings weigh
    33 kg (male yearling 36.3 kg) the buck is lifted to exactly that, in
    either production system."""
    light = await owner_with_farm(client, email="light@farm.in", farm_name="Light Farm")
    await _add_weighed(int(light["X-Farm-Id"]), _young_stock(30.0))
    resp = await _calibrate(client, light, system)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assumptions = _assert_curve_is_sound(body)
    assert max(assumptions.growth.weight_by_age_months) == 30.0
    assert assumptions.growth.adult_weight_buck_kg == DEFAULT_BUCK
    assert _evidence(body, "growth.adult_weight_buck_kg") is None

    heavy = await owner_with_farm(client, email="heavy@farm.in", farm_name="Heavy Farm")
    await _add_weighed(int(heavy["X-Farm-Id"]), _young_stock(33.0))
    resp = await _calibrate(client, heavy, system)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assumptions = _assert_curve_is_sound(body)
    assert assumptions.growth.adult_weight_buck_kg == pytest.approx(33.0 * 1.1, rel=1e-12)
    line = _evidence(body, "growth.adult_weight_buck_kg")
    assert line is not None
    assert line["previous_value"] == DEFAULT_BUCK
    assert line["calibrated_value"] == pytest.approx(36.3, rel=1e-12)
    assert line["method"].startswith("Raised to the heaviest calibrated yearling weight plus")


async def test_calibration_reads_only_its_own_farms_young_stock(
    client: httpx.AsyncClient,
) -> None:
    """Tenancy: another farm's heavy yearlings never lift this farm's buck."""
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other Farm")
    await _add_weighed(int(other["X-Farm-Id"]), _young_stock(40.0))
    mine = await owner_with_farm(client, email="mine@farm.in", farm_name="My Farm")
    await _add_weighed(int(mine["X-Farm-Id"]), _young_stock(26.0, prefix="M"))
    resp = await _calibrate(client, mine)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assumptions = _assert_curve_is_sound(body)
    assert max(assumptions.growth.weight_by_age_months) == 26.0
    assert assumptions.growth.adult_weight_buck_kg == DEFAULT_BUCK


async def test_calibration_keeps_a_buck_median_that_sits_exactly_on_the_floor(
    client: httpx.AsyncClient,
) -> None:
    """32 kg yearlings make the floor 32 x 1.1 = 35.2 kg (an exact binary
    match for 35.2). Three adult bucks weighed at exactly 35.2 kg are not
    under it, so the median stands as recorded, under the median method."""
    headers = await owner_with_farm(client)
    bucks: list[_Weighed] = [(f"SIRE-{index}", "M", None, 35.2) for index in range(3)]
    await _add_weighed(int(headers["X-Farm-Id"]), _young_stock(32.0) + bucks)
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assumptions = _assert_curve_is_sound(body)
    assert assumptions.growth.adult_weight_buck_kg == 35.2
    line = _evidence(body, "growth.adult_weight_buck_kg")
    assert line is not None
    assert line["method"] == "Median latest adult weight per animal"
    assert line["calibrated_value"] == 35.2
    assert line["sample_size"] == 3


async def test_calibration_lifts_a_buck_median_a_hair_under_the_floor_and_says_so(
    client: httpx.AsyncClient,
) -> None:
    """Three bucks at 35.19 kg, 10 g under the 35.2 kg floor: the buck becomes
    35.2 kg on one evidence line naming the floor, from the preset's 35 kg."""
    headers = await owner_with_farm(client)
    bucks: list[_Weighed] = [(f"SIRE-{index}", "M", None, 35.19) for index in range(3)]
    await _add_weighed(int(headers["X-Farm-Id"]), _young_stock(32.0) + bucks)
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assumptions = _assert_curve_is_sound(body)
    assert assumptions.growth.adult_weight_buck_kg == pytest.approx(35.2, rel=1e-12)
    line = _evidence(body, "growth.adult_weight_buck_kg")
    assert line is not None
    assert line["previous_value"] == DEFAULT_BUCK
    assert line["calibrated_value"] == pytest.approx(35.2, rel=1e-12)
    assert line["sample_size"] == 3
    assert line["method"] != "Median latest adult weight per animal"


async def test_calibration_from_male_only_young_stock_is_consistent_and_repeatable(
    client: httpx.AsyncClient,
) -> None:
    """A meat farm that weighs only its male kids: the calibrated curve is
    those weights, the buck is lifted to their yearling x 1.1, the document
    validates, and asking twice gives the same answer (a read, not a write)."""
    headers = await owner_with_farm(client)
    await _add_weighed(int(headers["X-Farm-Id"]), _young_stock(34.0, sex="M"))
    first = await _calibrate(client, headers)
    second = await _calibrate(client, headers)
    assert first.status_code == second.status_code == 200, first.text
    assert first.json() == second.json()
    body = json_object(first.json())
    assumptions = _assert_curve_is_sound(body)
    assert assumptions.growth.adult_weight_buck_kg == pytest.approx(34.0 * 1.1, rel=1e-12)
    # The doe's floor is the plain yearling: lifted from 33 kg to 34 kg.
    assert assumptions.growth.adult_weight_doe_kg == 34.0


# --- round 2: the 1000 kg ceiling on the buck's floor, end to end ---------------
#
# The round-1 repair caps the adult buck's floor (the male yearling weight) at
# the 1000 kg ceiling every live weight carries (MAX_WEIGHT_KG), so that a
# mis-keyed record the weight_records CHECK (0, 1000] or the kid_entries CHECK
# [0, 1000] admits can no longer make 'Use farm records' build a document its
# own schema refuses. These tests take that region through the engine, the
# refusal text, the risk and optimizer passes and the calibration's amend path,
# with expected values derived by hand below (never from the code under test).

# The calibration's evidence method when it lifts the buck to the male
# yearling (services/simulation_calibration.py). The frontend maps this exact
# sentence to Telugu (lib/simulation-evidence-text.ts), so it is pinned whole.
_FLOOR_METHOD = (
    "Raised to the heaviest calibrated yearling weight plus the young-male weight premium, "
    "so an adult male never weighs less than a young male"
)
_MEDIAN_METHOD = "Median latest adult weight per animal"
_CEILING_KG = 1000.0

# A rising curve whose male weights (x 1.1) pass the 1000 kg ceiling from 11
# months: 930 x 1.1 = 1023 and 950 x 1.1 = 1045. The schema admits it only with
# the buck on the cap (1000 kg); before the round-1 repair it refused every
# buck, and before planning-17 it priced males of 11-23 months above the buck.
_CAPPED_CURVE = [2.5, 50.0, 100.0, 200.0, 300.0, 400.0, 600.0, 700.0, 800.0, 880.0, 905.0]
_CAPPED_CURVE += [930.0, 950.0]


def _capped_growth(sale_age: int) -> dict[str, Any]:
    return {
        "growth_regime": "stall_fed",
        "sale_age_months": sale_age,
        "birth_weight_kg": _CAPPED_CURVE[0],
        "weight_by_age_months": list(_CAPPED_CURVE),
        "adult_weight_doe_kg": 950.0,
        "adult_weight_buck_kg": _CEILING_KG,
        "young_male_weight_premium": 0.1,
    }


async def test_r2_a_capped_document_prices_every_male_sale_at_or_under_the_buck(
    client: httpx.AsyncClient,
) -> None:
    """Sale ages 7 to 24 on the capped curve, five males bought a month short
    of each sale age. By hand (premium 0.1, buck 1000 kg):
    7 months 700 x 1.1 = 770 kg; 8: 800 x 1.1 = 880; 9: 880 x 1.1 = 968;
    10: 905 x 1.1 = 995.5; 11: 930 x 1.1 = 1023 -> held at the 1000 kg buck;
    12: 950 x 1.1 = 1045 -> 1000; 13-23: the line from the capped male yearling
    (1000 kg) to the 1000 kg buck, so 1000; 24 (adult): the buck, 1000.
    Every head sells at that weight, the kilograms never fall with age and
    never pass the buck."""
    headers = await owner_with_farm(client)
    expected = {7: 770.0, 8: 880.0, 9: 968.0, 10: 995.5}
    per_head: list[float] = []
    for sale_age in range(7, 25):
        payload = _payload([_finishers(1, 5.0, sale_age)], sale_age=sale_age)
        payload["growth"] = _capped_growth(sale_age)
        body = await _run(client, headers, payload)
        sold = _sold(body)
        assert [month for month, _, _ in sold] == [1], (sale_age, sold)
        assert sold[0][1] == pytest.approx(5.0)
        kg = sold[0][2]
        assert kg == pytest.approx(expected.get(sale_age, _CEILING_KG), rel=1e-9), sale_age
        assert kg <= _CEILING_KG * (1 + 1e-12), (sale_age, kg)
        per_head.append(kg)
    assert all(later >= earlier for earlier, later in pairwise(per_head)), per_head


# (curve's 12-month weight, premium, the figure a refusal must name). The figure
# is the floor min(yearling x (1 + premium), 1000) rounded UP to the hundredth,
# so it is always admitted when typed:
#   26.37 x 1.13 = 29.7981 -> 29.8
#   25.61234 x 1.1 = 28.173574 -> 28.18
#   31.33 x 1.17 = 36.6561 -> 36.66
#   19.6 x 1.5 = 29.4 (29.400000000000002 in binary) -> 29.4
#   909.09 x 1.1 = 999.999 (under the cap) -> 1000
#   909.1 x 1.1 = 1000.01 -> capped at 1000
#   666.67 x 1.5 = 1000.005 -> capped at 1000
#   700 x 1.5 = 1050 -> capped at 1000
#   1000 x 1.0 = 1000 -> 1000
_NAMED_FLOORS: list[tuple[float, float, str]] = [
    (26.37, 0.13, "29.8"),
    (25.61234, 0.1, "28.18"),
    (31.33, 0.17, "36.66"),
    (19.6, 0.5, "29.4"),
    (909.09, 0.1, "1000"),
    (909.1, 0.1, "1000"),
    (666.67, 0.5, "1000"),
    (700.0, 0.5, "1000"),
    (1000.0, 0.0, "1000"),
]
_NAMED_FLOOR_PATTERN = re.compile(r"young-male yearling weight \(([0-9.]+)\)")


def _rising_to(yearling: float) -> list[float]:
    """13 non-decreasing weights from 2.5 kg at birth to ``yearling`` at 12."""
    return [round(2.5 + (yearling - 2.5) * month / 12, 4) for month in range(12)] + [yearling]


@pytest.mark.parametrize(("yearling", "premium", "named"), _NAMED_FLOORS)
async def test_r2_every_floor_the_run_endpoint_names_is_admitted_when_typed(
    client: httpx.AsyncClient, yearling: float, premium: float, named: str
) -> None:
    """A 1 kg buck is refused with the floor figure in the message; posting
    exactly that figure as the buck is admitted, and a hundredth under it is
    refused again, naming the same figure. The figure is never above the buck
    field's own 1000 kg ceiling."""
    headers = await owner_with_farm(client)
    curve = _rising_to(yearling)

    async def post(buck: float) -> httpx.Response:
        payload = _payload([], sale_age=9)
        payload["growth"].update(
            birth_weight_kg=curve[0],
            weight_by_age_months=curve,
            adult_weight_doe_kg=yearling,
            adult_weight_buck_kg=buck,
            young_male_weight_premium=premium,
        )
        return await client.post(
            "/api/simulation/run", json={"assumptions": payload}, headers=headers
        )

    refused = await post(1.0)
    assert refused.status_code == 422, refused.text
    assert "adult_weight_buck_kg" in refused.text
    match = _NAMED_FLOOR_PATTERN.search(refused.text)
    assert match is not None, refused.text
    assert match.group(1) == named, refused.text
    figure = float(named)
    assert figure <= _CEILING_KG
    admitted = await post(figure)
    assert admitted.status_code == 200, admitted.text[:600]
    under = await post(round(figure - 0.01, 2))
    assert under.status_code == 422, under.text[:600]
    again = _NAMED_FLOOR_PATTERN.search(under.text)
    assert again is not None and again.group(1) == named, under.text


async def test_r2_the_1000_kg_record_ceiling_calibrates_and_runs_risk_and_optimizer_passes(
    client: httpx.AsyncClient,
) -> None:
    """Three yearlings recorded at exactly 1000 kg (the weight_records CHECK's
    own maximum) beside 12 and 20 kg young stock. The curve tops out at 1000
    kg, so the doe is lifted to 1000 kg, and the male yearling 1000 x 1.1 =
    1100 kg is capped at 1000 kg: one buck line from the preset's 35 kg naming
    the floor. That document must take every pass the Simulation page and the
    Planner offer: a run with Monte Carlo, sensitivity and the optimizer, and a
    plan with risk runs."""
    headers = await owner_with_farm(client)
    await _add_weighed(
        int(headers["X-Farm-Id"]),
        [
            ("TOP-1", "F", 3, 12.0),
            ("TOP-2", "F", 6, 20.0),
            ("TOP-3", "F", 12, 1000.0),
            ("TOP-4", "M", 12, 1000.0),
            ("TOP-5", "F", 12, 1000.0),
        ],
    )
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_curve_is_sound(body).growth
    assert max(growth.weight_by_age_months) == _CEILING_KG
    assert growth.adult_weight_doe_kg == _CEILING_KG
    assert growth.adult_weight_buck_kg == _CEILING_KG
    line = _evidence(body, "growth.adult_weight_buck_kg")
    assert line is not None
    assert line["previous_value"] == DEFAULT_BUCK
    assert line["calibrated_value"] == _CEILING_KG
    assert line["method"] == _FLOOR_METHOD

    document = json_object(body["assumptions"])
    document["meta"]["horizon_months"] = 24
    run = await client.post(
        "/api/simulation/run",
        json={
            "assumptions": document,
            "monte_carlo": True,
            "sensitivity": True,
            "optimization": True,
        },
        headers=headers,
    )
    assert run.status_code == 200, run.text[:800]
    result = json_object(run.json())
    assert result["executed_assumptions"]["growth"] == body["assumptions"]["growth"]
    start = document["meta"]["start_year_month"]
    year, month = (int(part) for part in start.split("-"))
    target = f"{year + 1}-{month:02d}"
    plan = await client.post(
        "/api/planner/plan",
        json={
            "assumptions": document,
            "targets": [{"year_month": target, "animal_class": "male_grower", "count": 4.0}],
            "close_gaps": True,
            "risk_runs": 5,
        },
        headers=headers,
    )
    assert plan.status_code == 200, plan.text[:800]


async def _add_live_born_kids(farm_id: int, birth_weight_kg: float, count: int = 5) -> None:
    """``count`` confirmed herd services, each with a kidding 120 days ago and
    one live-born kid whose birth weight was keyed as ``birth_weight_kg`` (the
    kid_entries CHECK admits 0-1000 kg); no weight records. The same rows as
    test_mutation38_simulation_calibration_growth_observations_v1 builds."""
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        reference = today(farm.timezone)
        birth = reference - timedelta(days=120)
        sire = Animal(
            farm_id=farm_id,
            tag_number="KB-SIRE",
            sex="M",
            source="BORN",
            current_bucket="BREEDING",
            date_of_birth=reference - timedelta(days=1000),
            status="ACTIVE",
        )
        db.add(sire)
        await db.flush()
        for index in range(count):
            dam = Animal(
                farm_id=farm_id,
                tag_number=f"KB-DAM-{index}",
                sex="F",
                source="BORN",
                current_bucket="FOUNDATION",
                date_of_birth=reference - timedelta(days=1000),
                status="ACTIVE",
            )
            db.add(dam)
            await db.flush()
            bred_on = birth - timedelta(days=150)
            service = BreedingRecord(
                farm_id=farm_id,
                doe_id=dam.id,
                buck_id=sire.id,
                breeding_date=bred_on,
                ultrasound_date=bred_on + timedelta(days=32),
                ultrasound_result_date=bred_on + timedelta(days=32),
                ultrasound_done=True,
                pregnant=True,
                outcome="CONFIRMED_PREGNANT",
                expected_kidding_date=bred_on + timedelta(days=150),
            )
            db.add(service)
            await db.flush()
            kidding = KiddingRecord(
                farm_id=farm_id, doe_id=dam.id, date=birth, breeding_record_id=service.id
            )
            db.add(kidding)
            await db.flush()
            kid = Animal(
                farm_id=farm_id,
                tag_number=f"KB-KID-{index}",
                sex="M",
                source="BORN",
                current_bucket="FOUNDATION",
                date_of_birth=birth,
                status="ACTIVE",
            )
            db.add(kid)
            await db.flush()
            db.add(
                KidEntry(
                    farm_id=farm_id,
                    kidding_record_id=kidding.id,
                    animal_id=kid.id,
                    sex="M",
                    status="ALIVE",
                    birth_weight=birth_weight_kg,
                )
            )
        await db.commit()


async def test_r2_weighed_bucks_then_heavy_birth_weights_amend_one_buck_line_onto_the_cap(
    client: httpx.AsyncClient,
) -> None:
    """Three adult bucks weighed 990 kg and five live-born kids keyed 950 kg.
    The weighed bucks' median runs first, against the preset curve (male
    yearling 25.6 x 1.1 = 28.16 kg), so it stands at 990 kg as a median. The
    birth-weight step then lifts age zero, and with it every later age, to
    950 kg; the male yearling becomes 950 x 1.1 = 1045 kg, capped at 1000 kg,
    over the 990 kg median. The calibration must amend that one buck line to
    the 1000 kg floor (not add a second), keep the weighed bucks as its
    sample, and answer with a document that runs."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _add_weighed(farm_id, [(f"HEAVY-SIRE-{index}", "M", None, 990.0) for index in range(3)])
    await _add_live_born_kids(farm_id, 950.0)
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_curve_is_sound(body).growth
    assert growth.birth_weight_kg == 950.0
    assert growth.weight_by_age_months == [950.0] * 13
    assert growth.adult_weight_doe_kg == 950.0
    assert growth.adult_weight_buck_kg == _CEILING_KG
    bucks = [
        row
        for row in json_objects(body["evidence"])
        if row["path"] == "growth.adult_weight_buck_kg"
    ]
    assert len(bucks) == 1, bucks
    (buck_line,) = bucks
    assert buck_line["previous_value"] == DEFAULT_BUCK
    assert buck_line["calibrated_value"] == _CEILING_KG
    assert buck_line["sample_size"] == 3
    assert buck_line["method"] == _FLOOR_METHOD
    curve_line = _evidence(body, "growth.weight_by_age_months")
    assert curve_line is not None
    assert curve_line["calibrated_value"] == growth.weight_by_age_months
    birth_line = _evidence(body, "growth.birth_weight_kg")
    assert birth_line is not None
    assert birth_line["calibrated_value"] == 950.0

    document = json_object(body["assumptions"])
    document["meta"]["horizon_months"] = 24
    run = await client.post("/api/simulation/run", json={"assumptions": document}, headers=headers)
    assert run.status_code == 200, run.text[:800]


async def test_r2_weighed_bucks_on_the_cap_are_kept_as_a_median_after_a_heavy_birth_lift(
    client: httpx.AsyncClient,
) -> None:
    """The neighbour of the case above: bucks weighed at exactly 1000 kg. The
    birth-weight lift makes the floor min(950 x 1.1, 1000) = 1000 kg, which
    the 1000 kg median already meets, so the buck line stays the median."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _add_weighed(farm_id, [(f"TOP-SIRE-{index}", "M", None, 1000.0) for index in range(3)])
    await _add_live_born_kids(farm_id, 950.0)
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_curve_is_sound(body).growth
    assert growth.adult_weight_buck_kg == _CEILING_KG
    buck_line = _evidence(body, "growth.adult_weight_buck_kg")
    assert buck_line is not None
    assert buck_line["method"] == _MEDIAN_METHOD
    assert buck_line["calibrated_value"] == _CEILING_KG
    assert buck_line["sample_size"] == 3


async def test_r2_a_pre_rule_plan_gives_422_on_the_dpr_and_is_repaired_by_patch(
    client: httpx.AsyncClient,
) -> None:
    """A plan saved before planning-17 with a 27 kg buck (between the 25.6 kg
    yearling and the 28.16 kg male yearling). The bank document (DPR) answers
    422, never 500; a rename commits and reports the plan invalid; a PATCH with
    the buck at the 28.16 kg floor repairs it, and the DPR then downloads."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    document = _pre_fix_document()
    async with get_sessionmaker()() as db:
        plan = PlannerPlan(
            farm_id=farm_id,
            name="Pre-fix yearling-plus plan",
            notes="",
            start_year_month=document["meta"]["start_year_month"],
            targets=json.dumps(
                [{"year_month": "2027-05", "animal_class": "male_grower", "count": 6.0}]
            ),
            assumptions=json.dumps(document),
        )
        db.add(plan)
        await db.commit()
        plan_id = plan.id
    dpr = await client.get(f"/api/planner/plans/{plan_id}/dpr", headers=headers)
    assert dpr.status_code == 422, dpr.text
    renamed = await client.patch(
        f"/api/planner/plans/{plan_id}",
        json={"expected_revision": 1, "name": "Pre-fix plan, renamed"},
        headers=headers,
    )
    assert renamed.status_code == 200, renamed.text
    renamed_body = json_object(renamed.json())
    assert renamed_body["valid"] is False
    assert renamed_body["name"] == "Pre-fix plan, renamed"
    repaired = await client.patch(
        f"/api/planner/plans/{plan_id}",
        json={
            "expected_revision": renamed_body["revision"],
            "assumptions": _pre_fix_document(buck=28.16),
        },
        headers=headers,
    )
    assert repaired.status_code == 200, repaired.text
    assert json_object(repaired.json())["valid"] is True
    dpr = await client.get(f"/api/planner/plans/{plan_id}/dpr", headers=headers)
    assert dpr.status_code == 200, dpr.text[:600]


async def test_r2_comparing_a_valid_scenario_with_a_pre_rule_one_is_a_422(
    client: httpx.AsyncClient,
) -> None:
    """Compare re-runs every id it is given; one pre-rule scenario among valid
    ones must make the whole compare a 422 naming that scenario, not a 500."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        legacy = SimulationScenario(
            farm_id=farm_id,
            name="Pre-fix Qurbani group",
            notes="",
            assumptions=json.dumps(_pre_fix_document()),
        )
        db.add(legacy)
        await db.commit()
        legacy_id = legacy.id
    good = await client.post(
        "/api/simulation/scenarios",
        json={"name": "Today", "assumptions": _pre_fix_document(buck=35.0)},
        headers=headers,
    )
    assert good.status_code == 201, good.text
    good_id = json_object(good.json())["id"]
    compare = await client.get(
        "/api/simulation/scenarios/compare",
        params={"ids": f"{good_id},{legacy_id}"},
        headers=headers,
    )
    assert compare.status_code == 422, compare.text
    assert "Pre-fix Qurbani group" in compare.text
    alone = await client.get(
        "/api/simulation/scenarios/compare", params={"ids": str(good_id)}, headers=headers
    )
    assert alone.status_code == 200, alone.text[:600]
