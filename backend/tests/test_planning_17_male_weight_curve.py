"""planning-17 (be-simulation-economics-6): the male live-weight curve past 12
months never passes the adult buck and never falls back to it.

The finding: weight_at_age already runs a straight line from the yearling
weight (table[12]) towards the BUCK's adult weight for ages 13 to
adult_weight_age_months - 1, and male_weight_at_age multiplied that line by
(1 + young_male_weight_premium) again, so the male advantage was counted twice.
On the defaults (25.6 kg yearling, 10% premium, 35 kg buck, adult at 24
months) a 20-month male priced at 35.05 kg and a 23-month male at 37.64 kg,
then the curve dropped back to 35 kg at 24 months: a sale at 23 months earned
more per head than one at 24, and a Bakrid 'heavy goat' plan sold its males
5-7.5% heavier than a mature buck.

The fix: up to 12 months a male weighs the table weight times (1 + premium);
from 12 months he grows in a straight line from that male yearling weight to
the adult buck weight, with no second premium, and never above the adult
weight. A schema rule keeps the adult buck at least as heavy as the male
yearling, and the farm calibration raises the buck to that weight when the
farm's own young stock outgrows it, so calibration never fails with a 500.

Every expected weight below is derived by hand from the default curve:
male yearling = 25.6 x 1.10 = 28.16 kg; it gains (35 - 28.16) / 12 = 0.57 kg
a month from 12 to 24 months, so age a weighs 28.16 + 0.57 x (a - 12).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import timedelta
from itertools import pairwise
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.db import get_sessionmaker
from app.models import Animal, BreedingRecord, Farm, KiddingRecord, KidEntry, WeightRecord
from app.simulation.assumptions import GrowthAssumptions, SimulationAssumptions
from app.simulation.defaults import PRESET_FACTORIES, System, get_preset
from app.simulation.engine import male_weight_at_age, run_simulation, weight_at_age
from app.simulation.results import MonthlyRow, SimulationResult
from app.utils import add_months, today

from .conftest import owner_with_farm
from .type_helpers import json_object

BASE_PRICE = 370.0
# February 2051 lies past the embedded Bakrid calendar, so an explicit
# festival_sale_months list is the user's own and is kept as written.
START = "2051-02"
# The male yearling on the default stall-fed curve: 25.6 kg x 1.10.
MALE_YEARLING = 25.6 * 1.10
BUCK = 35.0
MONTHLY_GAIN = (BUCK - MALE_YEARLING) / 12.0  # 0.57 kg a month, 12 -> 24 months

_SYSTEMS: tuple[System, ...] = ("stall_fed", "semi_intensive")

# The method the calibration names when it lifts the adult buck to the male
# yearling weight (the frontend maps this exact sentence to Telugu).
MALE_FLOOR_METHOD = (
    "Raised to the heaviest calibrated yearling weight plus the young-male weight premium, "
    "so an adult male never weighs less than a young male"
)


def _expected_male(age: int) -> float:
    """The default male curve by hand (see the module docstring)."""
    if age >= 24:
        return BUCK
    return MALE_YEARLING + MONTHLY_GAIN * (age - 12)


# --- the curve itself -------------------------------------------------------


def test_default_male_curve_runs_from_the_male_yearling_to_the_adult_buck() -> None:
    """The finding's own probe, ages 12..25, against the hand derivation:
    28.16, 28.73, 29.30, 29.87, 30.44, 31.01, 31.58, 32.15, 32.72, 33.29,
    33.86, 34.43, 35.0, 35.0 kg. The pre-fix curve read 28.16, 29.02, ...,
    35.05 (age 20), 36.78 (age 22), 37.64 (age 23) and then 35.0 at 24."""
    g = SimulationAssumptions().growth
    assert g.weight_by_age_months[12] == 25.6
    assert g.young_male_weight_premium == 0.10
    assert g.adult_weight_buck_kg == BUCK
    assert g.adult_weight_age_months == 24
    expected = [28.16, 28.73, 29.30, 29.87, 30.44, 31.01, 31.58, 32.15, 32.72, 33.29, 33.86]
    expected += [34.43, 35.0, 35.0]
    actual = [male_weight_at_age(age, g, g.adult_weight_buck_kg) for age in range(12, 26)]
    assert actual == pytest.approx(expected, abs=1e-9)
    for age in range(12, 31):
        assert male_weight_at_age(age, g, BUCK) == pytest.approx(_expected_male(age), rel=1e-12)
    # Up to 12 months the premium still applies to the table weight, as before.
    for age in range(13):
        assert male_weight_at_age(age, g, BUCK) == pytest.approx(
            weight_at_age(age, g, BUCK) * 1.10, rel=1e-12
        )
    # Females keep their own line from the yearling weight to the adult doe.
    assert weight_at_age(18, g, g.adult_weight_doe_kg) == pytest.approx(25.6 + 0.5 * (33.0 - 25.6))


def _growth_cases() -> list[tuple[str, GrowthAssumptions]]:
    """Every breed preset in both production systems, at no premium, the
    default, a heavier premium and the largest premium its buck admits (where
    the male yearling meets the adult buck), and at early and late adult ages."""
    cases: list[tuple[str, GrowthAssumptions]] = []
    for name in sorted(PRESET_FACTORIES):
        for system in _SYSTEMS:
            base = get_preset(name, system).growth
            yearling = base.weight_by_age_months[12]
            limit = min(0.5, base.adult_weight_buck_kg / yearling - 1.0)
            for premium in sorted({0.0, 0.10, min(0.2, limit), limit}):
                for adult_age in (13, 18, 24, 36):
                    growth = base.model_copy(
                        update={
                            "young_male_weight_premium": premium,
                            "adult_weight_age_months": adult_age,
                        }
                    )
                    cases.append((f"{name}-{system}-p{premium:.3f}-adult{adult_age}", growth))
    return cases


_GROWTH_CASES = _growth_cases()


@pytest.mark.parametrize(("label", "growth"), _GROWTH_CASES, ids=[c[0] for c in _GROWTH_CASES])
def test_male_weight_never_falls_with_age_and_never_passes_the_adult_buck(
    label: str, growth: GrowthAssumptions
) -> None:
    """Ages 0-30 (and past the adult age): month on month the male never gets
    lighter, never weighs more than the adult buck, and weighs exactly the
    adult buck from the adult age on. Each case is a document the schema
    admits (the presets' bucks clear their male yearlings)."""
    SimulationAssumptions(growth=growth)  # the case is admissible
    buck = growth.adult_weight_buck_kg
    weights = [
        male_weight_at_age(age, growth, buck)
        for age in range(max(31, growth.adult_weight_age_months + 7))
    ]
    for age, (earlier, later) in enumerate(pairwise(weights), start=1):
        assert later >= earlier, (label, age, earlier, later)
    assert max(weights) <= buck, label
    assert weights[growth.adult_weight_age_months :] == [buck] * (
        len(weights) - growth.adult_weight_age_months
    )
    # Past 12 months the line starts at the male yearling with no second premium.
    yearling = growth.weight_by_age_months[12] * (1.0 + growth.young_male_weight_premium)
    adult_age = growth.adult_weight_age_months
    for age in range(13, adult_age):
        line = yearling + (age - 12) / (adult_age - 12) * (buck - yearling)
        assert weights[age] == pytest.approx(min(line, buck), rel=1e-12), (label, age)


# --- the engine: what the finding's plans sell ------------------------------


def _payload(
    events: list[dict[str, Any]],
    *,
    sale_age: int,
    festival: list[int] | None = None,
    hold: int = 0,
    horizon: int = 12,
) -> dict[str, Any]:
    """A males-only herd: no does or bucks, no mortality, flat prices and no
    festival uplift, so each head's revenue is its kilograms times the base
    price."""
    return {
        "meta": {"horizon_months": horizon, "start_year_month": START},
        "herd": {"does": 0, "bucks": 0, "auto_purchase_bucks": False},
        "growth": {"sale_age_months": sale_age},
        "reproduction": {"conception_rate": 0.0},
        "mortality": {"kid_pre_weaning": 0.0, "kid_post_weaning": 0.0, "grower": 0.0, "adult": 0.0},
        "culling": {"doe_cull_rate_annual": 0.0, "buck_rotation_years": 10},
        "sales": {
            "meat_price_per_kg": BASE_PRICE,
            "festival_sale_months": festival if festival is not None else [],
            "festival_hold_months": hold,
            "eid_price_uplift": 0.0,
            "monthly_meat_price_multipliers": [1.0] * 12,
            "annual_livestock_price_growth_rate": 0.0,
        },
        "events": events,
    }


def _finisher(month: int, count: float, sale_age: int) -> dict[str, Any]:
    """Males bought one month short of the sale age finish in that month."""
    return {
        "month": month,
        "kind": "purchase",
        "animal_class": "male_grower",
        "count": count,
        "age_months": sale_age - 1,
    }


def _run(payload: dict[str, Any]) -> tuple[SimulationAssumptions, SimulationResult]:
    a = SimulationAssumptions.model_validate_json(json.dumps(payload))
    return a, run_simulation(a, with_break_even=False)


def _kg_per_head(row: MonthlyRow) -> float:
    return row.sales_revenue / row.sales_head / row.meat_price_per_kg


def _insured_kg(a: SimulationAssumptions, row: MonthlyRow) -> float:
    """Live kg of the young stock standing at the end of ``row``'s month, read
    back from the insurance line (flat prices: the base price itself)."""
    return row.insurance_cost / (a.costs.insurance_pct_stock_value_annual / 12.0 * BASE_PRICE)


def test_a_heavy_goat_sale_age_never_outweighs_the_mature_buck_or_an_older_sale() -> None:
    """The finding's failure scenario: males sold at 22, 23 and 24 months.
    By hand: 28.16 + 0.57 x 10 = 33.86 kg, 28.16 + 0.57 x 11 = 34.43 kg and
    the adult 35.0 kg. The pre-fix engine sold them at 36.78 and 37.64 kg, so
    a 23-month sale earned more per head than a 24-month one."""
    per_head: list[float] = []
    for sale_age, kg in ((22, 33.86), (23, 34.43), (24, 35.0)):
        _, result = _run(_payload([_finisher(2, 6.0, sale_age)], sale_age=sale_age))
        sold = result.months[1]
        assert sold.sales_head == pytest.approx(6.0)
        assert _kg_per_head(sold) == pytest.approx(kg, abs=1e-9)
        assert _kg_per_head(sold) <= BUCK
        per_head.append(sold.sales_revenue / sold.sales_head)
    assert per_head == sorted(per_head)
    assert per_head[1] < per_head[2]


def test_an_18_month_finisher_held_5_months_for_bakrid_sells_under_the_buck() -> None:
    """The finding's other plan: sale age 18 and a 5-month festival hold. The
    males finish in month 2 and sell in the month-7 festival at 23 months,
    34.43 kg by hand (pre-fix 37.64 kg). While held, the insured pen weighs
    the same curve each month (ages 18..22: 31.58 .. 33.86 kg a head), never
    above the mature buck."""
    a, result = _run(_payload([_finisher(2, 8.0, 18)], sale_age=18, festival=[7], hold=5))
    assert [row.month for row in result.months if row.sales_head] == [7]
    sold = result.months[6]
    assert sold.sales_head == pytest.approx(8.0)
    assert _kg_per_head(sold) == pytest.approx(_expected_male(23), abs=1e-9)
    assert _kg_per_head(sold) == pytest.approx(34.43, abs=1e-9)
    held_kg = [_insured_kg(a, result.months[month - 1]) / 8.0 for month in range(2, 7)]
    assert held_kg == pytest.approx([_expected_male(age) for age in range(18, 23)], rel=1e-9)
    assert max(held_kg) <= BUCK


# --- the schema rule ----------------------------------------------------------


def test_a_buck_lighter_than_the_male_yearling_is_refused() -> None:
    """The adult buck must weigh at least the male yearling: the heaviest
    0-12 month weight times (1 + premium). On the default curve a 40%
    premium makes the yearling male 25.6 x 1.4 = 35.84 kg, heavier than the
    35 kg buck; a 36% premium (34.816 kg) is admitted. A buck typed at 28.15
    kg is under the default 28.16 kg male yearling."""
    with pytest.raises(ValidationError, match="adult_weight_buck_kg"):
        SimulationAssumptions(growth=GrowthAssumptions(young_male_weight_premium=0.40))
    SimulationAssumptions(growth=GrowthAssumptions(young_male_weight_premium=0.36))
    with pytest.raises(ValidationError, match="young-male yearling weight"):
        SimulationAssumptions(growth=GrowthAssumptions(adult_weight_buck_kg=28.15))


def test_a_buck_typed_at_the_male_yearling_is_admitted() -> None:
    """25.6 x 1.1 is 28.160000000000004 in floating point. An owner who types
    the 28.16 kg the editor names must not be refused over that last digit,
    and the curve then ends level at 28.16 kg instead of dipping a hair."""
    assert MALE_YEARLING != 28.16
    a = SimulationAssumptions(growth=GrowthAssumptions(adult_weight_buck_kg=28.16))
    g = a.growth
    weights = [male_weight_at_age(age, g, g.adult_weight_buck_kg) for age in range(31)]
    assert all(later >= earlier for earlier, later in pairwise(weights))
    assert max(weights) == 28.16


def test_every_breed_preset_clears_its_male_yearling() -> None:
    """No shipped preset trips the rule: the closest is Barbari stall-fed,
    whose 30 kg buck clears its 22.4 x 1.1 = 24.64 kg male yearling."""
    for name in sorted(PRESET_FACTORIES):
        for system in _SYSTEMS:
            g = get_preset(name, system).growth
            male_yearling = max(g.weight_by_age_months) * (1.0 + g.young_male_weight_premium)
            assert g.adult_weight_buck_kg >= male_yearling, (name, system)


async def test_the_run_endpoint_refuses_a_buck_under_the_male_yearling_with_a_422(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    resp = await client.get("/api/simulation/defaults", headers=headers)
    assert resp.status_code == 200, resp.text
    assumptions = json_object(resp.json())
    growth = json_object(assumptions["growth"])
    growth["young_male_weight_premium"] = 0.40
    resp = await client.post(
        "/api/simulation/run", json={"assumptions": assumptions}, headers=headers
    )
    assert resp.status_code == 422, resp.text
    assert "adult_weight_buck_kg" in resp.text


# --- the farm calibration -----------------------------------------------------


async def _calibrate(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, Any]:
    response = await client.get("/api/simulation/calibration", headers=owner)
    assert response.status_code == 200, response.text
    return json_object(response.json())


# (tag, sex, age in months or None for an undated adult, latest weight in kg)
type _Weighed = tuple[str, str, int | None, float]


async def _add_weighed_animals(farm_id: int, rows: Sequence[_Weighed]) -> None:
    """Add each animal with one weight record, dated the farm's today."""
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
                purchase_date=dob if dob is not None else reference - timedelta(days=50),
                status="ACTIVE",
            )
            db.add(animal)
            await db.flush()
            db.add(
                WeightRecord(farm_id=farm_id, animal_id=animal.id, date=reference, weight_kg=weight)
            )
        await db.commit()


# Five weighed young females at 3, 6 and 12 months: the farm's own curve then
# reads 12, 20 and 32 kg at those ages.
_HEAVY_YOUNG_STOCK: list[_Weighed] = [
    ("YS-1", "F", 3, 12.0),
    ("YS-2", "F", 3, 12.0),
    ("YS-3", "F", 6, 20.0),
    ("YS-4", "F", 6, 20.0),
    ("YS-5", "F", 12, 32.0),
]


async def test_calibration_lifts_the_buck_to_the_farms_male_yearling(
    client: httpx.AsyncClient,
) -> None:
    """The farm's yearlings weigh 32 kg, so its male yearling is 32 x 1.1 =
    35.2 kg, heavier than the preset's 35 kg buck (no adult male is weighed).
    The calibration lifts the buck to 35.2 kg with its own evidence line and
    answers 200; the doe (33 kg) already clears the 32 kg yearling. Before
    planning-17 the buck stayed at 35 kg."""
    owner = await owner_with_farm(client)
    await _add_weighed_animals(int(owner["X-Farm-Id"]), _HEAVY_YOUNG_STOCK)
    body = await _calibrate(client, owner)
    assumptions = SimulationAssumptions.model_validate(body["assumptions"])
    assert assumptions.growth.weight_by_age_months[12] == 32.0
    assert assumptions.growth.adult_weight_buck_kg == pytest.approx(32.0 * 1.1, rel=1e-12)
    assert assumptions.growth.adult_weight_doe_kg == 33.0
    paths = [row["path"] for row in body["evidence"]]
    assert len(paths) == len(set(paths))
    evidence = {row["path"]: row for row in body["evidence"]}
    buck = evidence["growth.adult_weight_buck_kg"]
    assert buck["previous_value"] == 35.0
    assert buck["calibrated_value"] == pytest.approx(35.2, rel=1e-12)
    assert buck["method"] == MALE_FLOOR_METHOD
    assert buck["sample_size"] == 5
    assert "growth.adult_weight_doe_kg" not in evidence
    g = assumptions.growth
    weights = [male_weight_at_age(age, g, g.adult_weight_buck_kg) for age in range(31)]
    assert all(later >= earlier for earlier, later in pairwise(weights))
    assert max(weights) <= g.adult_weight_buck_kg


async def test_calibration_keeps_weighed_bucks_at_least_the_male_yearling(
    client: httpx.AsyncClient,
) -> None:
    """Three undated adult males weigh 34 kg (their median), under the farm's
    35.2 kg male yearling. The buck becomes 35.2 kg on one evidence line that
    names the floor, not a 34 kg 'median' the schema would refuse and not a
    second line for the same field. Before planning-17 it read 34 kg."""
    owner = await owner_with_farm(client)
    adults: list[_Weighed] = [(f"BUCK-{index}", "M", None, 34.0) for index in range(3)]
    await _add_weighed_animals(int(owner["X-Farm-Id"]), _HEAVY_YOUNG_STOCK + adults)
    body = await _calibrate(client, owner)
    assumptions = SimulationAssumptions.model_validate(body["assumptions"])
    assert assumptions.growth.adult_weight_buck_kg == pytest.approx(35.2, rel=1e-12)
    paths = [row["path"] for row in body["evidence"]]
    assert paths.count("growth.adult_weight_buck_kg") == 1
    buck = next(row for row in body["evidence"] if row["path"] == "growth.adult_weight_buck_kg")
    assert buck["method"] == MALE_FLOOR_METHOD
    assert buck["sample_size"] == 3
    assert buck["calibrated_value"] == pytest.approx(35.2, rel=1e-12)


async def test_a_later_curve_lift_amends_the_weighed_buck_line_instead_of_adding_one(
    client: httpx.AsyncClient,
) -> None:
    """Three undated adult males weigh 34 kg, above the preset's 28.16 kg male
    yearling, so the median stands. Five live-born kids were then keyed at
    32 kg at birth (a typing slip the records allow): the birth-weight step
    lifts the whole 0-12 month curve to 32 kg, so the male yearling becomes
    35.2 kg and the buck must follow. The field keeps one evidence line, now
    naming the floor. Before planning-17 the buck stayed at 34 kg."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    adults: list[_Weighed] = [(f"SIRE-{index}", "M", None, 34.0) for index in range(3)]
    await _add_weighed_animals(farm_id, adults)
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        reference = today(farm.timezone)
        sire = Animal(
            farm_id=farm_id,
            tag_number="KEYED-SIRE",
            sex="M",
            source="BORN",
            current_bucket="BREEDING",
            date_of_birth=reference - timedelta(days=1000),
            status="ACTIVE",
        )
        db.add(sire)
        await db.flush()
        for litter in range(5):
            birth = reference - timedelta(days=40 + litter)
            doe = Animal(
                farm_id=farm_id,
                tag_number=f"KEYED-DAM-{litter}",
                sex="F",
                source="BORN",
                current_bucket="FOUNDATION",
                date_of_birth=reference - timedelta(days=1000),
                status="ACTIVE",
            )
            db.add(doe)
            await db.flush()
            bred_on = birth - timedelta(days=150)
            breeding = BreedingRecord(
                farm_id=farm_id,
                doe_id=doe.id,
                buck_id=sire.id,
                breeding_date=bred_on,
                ultrasound_date=bred_on + timedelta(days=32),
                ultrasound_result_date=bred_on + timedelta(days=32),
                ultrasound_done=True,
                pregnant=True,
                outcome="CONFIRMED_PREGNANT",
                expected_kidding_date=birth,
            )
            db.add(breeding)
            await db.flush()
            kidding = KiddingRecord(
                farm_id=farm_id, doe_id=doe.id, date=birth, breeding_record_id=breeding.id
            )
            db.add(kidding)
            await db.flush()
            db.add(
                KidEntry(
                    farm_id=farm_id,
                    kidding_record_id=kidding.id,
                    sex="F",
                    birth_weight=32.0,
                    status="ALIVE",
                )
            )
        await db.commit()
    body = await _calibrate(client, owner)
    assumptions = SimulationAssumptions.model_validate(body["assumptions"])
    assert max(assumptions.growth.weight_by_age_months) == 32.0
    assert assumptions.growth.adult_weight_buck_kg == pytest.approx(35.2, rel=1e-12)
    rows = [row for row in body["evidence"] if row["path"] == "growth.adult_weight_buck_kg"]
    assert len(rows) == 1
    assert rows[0]["previous_value"] == 35.0
    assert rows[0]["calibrated_value"] == pytest.approx(35.2, rel=1e-12)
    assert rows[0]["method"] == MALE_FLOOR_METHOD
    assert rows[0]["sample_size"] == 3


async def test_calibration_keeps_a_weighed_buck_median_above_the_male_yearling(
    client: httpx.AsyncClient,
) -> None:
    """Three adult males at 38 kg clear the 35.2 kg male yearling, so the
    median stands as recorded, under its own method."""
    owner = await owner_with_farm(client)
    adults: list[_Weighed] = [(f"BIG-{index}", "M", None, 38.0) for index in range(3)]
    await _add_weighed_animals(int(owner["X-Farm-Id"]), _HEAVY_YOUNG_STOCK + adults)
    body = await _calibrate(client, owner)
    assumptions = SimulationAssumptions.model_validate(body["assumptions"])
    assert assumptions.growth.adult_weight_buck_kg == 38.0
    buck = next(row for row in body["evidence"] if row["path"] == "growth.adult_weight_buck_kg")
    assert buck["method"] == "Median latest adult weight per animal"
