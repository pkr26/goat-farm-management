"""planning-17, remediation: the adult buck's floor never passes the buck's
own 1000 kg ceiling.

planning-17 made the adult buck's floor the MALE yearling weight: the
heaviest 0-12 month weight x (1 + young_male_weight_premium). Every curve
point is a WeightKg (at most MAX_WEIGHT_KG = 1000 kg) and so is the buck, but
the product is not: a 950 kg curve at the default 10% premium asks for a
1045 kg buck, and no buck within its own 1000 kg bound can meet that. The
farm calibration lifts the buck to its floor, so one mis-keyed record (the
weight_records CHECK admits (0, 1000] kg, kid_entries [0, 1000] kg) made
every later 'Use farm records' answer 500.

The floor is now capped where it is defined (male_yearling_weight_kg) at
MAX_WEIGHT_KG. The cap binds only above MAX_WEIGHT_KG / (1 + premium) (909.09
kg at 10%, 666.67 kg at 50%), so no preset and no plausible farm moves. These
tests pin the closure property (lifting the buck to its floor always gives a
document the schema admits), every data path that reaches the floor, the
float edge at the ceiling, the figure the 422 names, and every entry point
that must take the calibration's answer.

Derivations used below:
- 950 x 1.1 = 1045 kg > 1000 kg, so the buck lands on the 1000 kg cap;
- 925 x 1.1 = 1017.5 kg > 1000 kg (the reviewer's 9.25 kg kid keyed 925);
- 909.10 x 1.1 = 1000.01 kg (just over); 909.09 x 1.1 = 999.999 kg (under);
- 1000 / 1.34 x 1.34 = 1000.0000000000001 in binary floating point, one ulp
  over the ceiling.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator, Sequence
from datetime import timedelta
from itertools import pairwise
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

import app.api._run_limits as run_limits
import app.services.simulation_calibration as calibration
from app.db import get_sessionmaker
from app.models import Animal, BreedingRecord, Farm, KiddingRecord, KidEntry, WeightRecord
from app.simulation.assumptions import (
    MAX_WEIGHT_KG,
    GrowthAssumptions,
    SimulationAssumptions,
    male_yearling_weight_kg,
)
from app.simulation.defaults import BREED_PRESETS, PRESET_FACTORIES, System, get_preset
from app.simulation.engine import MODEL_VERSION, male_weight_at_age, weight_at_age
from app.utils import add_months, today

from .conftest import owner_with_farm
from .type_helpers import JsonObject, json_object, json_objects

FLOOR_METHOD = calibration._MALE_ADULT_WEIGHT_FLOOR_METHOD
MEDIAN_METHOD = "Median latest adult weight per animal"
CEILING_KG = float(MAX_WEIGHT_KG)
# Every Osmanabadi preset's adult buck (both systems).
PRESET_BUCK = 35.0

_SYSTEMS: tuple[System, ...] = ("stall_fed", "semi_intensive")


@pytest.fixture(autouse=True)
def _fresh_run_budget() -> Iterator[None]:
    """Several tests below run simulations and plans; start each from an
    empty in-process run budget so no other test's spend leaks in."""
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()
    yield
    run_limits._run_budget.clear()
    run_limits._farm_run_locks.clear()


# --- helpers (copied from test_planning_17_independent.py) ---------------------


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


def _mis_keyed_yearlings(yearling_kg: float) -> list[_Weighed]:
    """The tester's rows: a 3-month and a 6-month female weighed 12 and 20 kg,
    and three 12-month females whose weights were keyed as ``yearling_kg``.
    The calibrated curve then reads 12, 20 and ``yearling_kg`` kg at 3, 6 and
    12 months, and its heaviest point is ``yearling_kg``."""
    return [
        ("SLIP-1", "F", 3, 12.0),
        ("SLIP-2", "F", 6, 20.0),
        ("SLIP-3", "F", 12, yearling_kg),
        ("SLIP-4", "F", 12, yearling_kg),
        ("SLIP-5", "F", 12, yearling_kg),
    ]


def _young_stock(yearling_kg: float) -> list[_Weighed]:
    """Five weighed young females: 12 and 12 kg at 3 months, 20 and 20 kg at 6
    months, and one at 12 months weighing ``yearling_kg``."""
    return [
        ("Y-1", "F", 3, 12.0),
        ("Y-2", "F", 3, 12.0),
        ("Y-3", "F", 6, 20.0),
        ("Y-4", "F", 6, 20.0),
        ("Y-5", "F", 12, yearling_kg),
    ]


async def _calibrate(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    breed: str | None = None,
    system: System = "stall_fed",
) -> httpx.Response:
    params: dict[str, str] = {"system": system}
    if breed is not None:
        params["breed"] = breed
    return await client.get("/api/simulation/calibration", params=params, headers=headers)


def _rows(body: JsonObject, path: str) -> list[JsonObject]:
    return [row for row in json_objects(body["evidence"]) if row["path"] == path]


def _assert_sound_document(body: JsonObject) -> SimulationAssumptions:
    """The calibration's answer is a document its own schema admits, with
    the birth weight at age zero and every growth weight within 1000 kg; its
    male curve over 0-60 months never falls and never passes the buck; the
    buck appears on at most one evidence line; and the evidence lines for the
    curve, the birth weight and the buck carry the returned values."""
    assumptions = SimulationAssumptions.model_validate(body["assumptions"])
    growth = assumptions.growth
    buck = growth.adult_weight_buck_kg
    assert growth.birth_weight_kg == growth.weight_by_age_months[0]
    weights = [
        growth.birth_weight_kg,
        growth.adult_weight_doe_kg,
        buck,
        *growth.weight_by_age_months,
    ]
    assert all(weight <= CEILING_KG for weight in weights), weights
    males = [male_weight_at_age(age, growth, buck) for age in range(61)]
    assert all(later >= earlier for earlier, later in pairwise(males)), males
    assert max(males) <= buck
    paths = [row["path"] for row in json_objects(body["evidence"])]
    assert paths.count("growth.adult_weight_buck_kg") <= 1, paths
    returned: tuple[tuple[str, float | list[float]], ...] = (
        ("growth.weight_by_age_months", growth.weight_by_age_months),
        ("growth.birth_weight_kg", growth.birth_weight_kg),
        ("growth.adult_weight_buck_kg", buck),
    )
    for path, value in returned:
        for row in _rows(body, path):
            assert row["calibrated_value"] == value, (path, row)
    return assumptions


def _months_after(year_month: str, months: int) -> str:
    year, month = (int(part) for part in year_month.split("-"))
    index = year * 12 + month - 1 + months
    return f"{index // 12}-{index % 12 + 1:02d}"


# --- the farm calibration --------------------------------------------------------


@pytest.mark.parametrize("system", _SYSTEMS)
async def test_mis_keyed_950_kg_yearlings_calibrate_repeatably_and_the_answer_runs_and_plans(
    client: httpx.AsyncClient, system: System
) -> None:
    """(B1b) The tester's rows (three 12-month females keyed 950 kg) in either
    production system. 950 x 1.1 = 1045 kg > 1000 kg, so the buck lands on the
    1000 kg cap: one buck line from the preset's 35 kg naming the floor, over
    the five curve observations. The doe's floor is the plain 950 kg yearling.
    Asked twice, the calibration answers the same; its document runs and
    plans unchanged (horizon 24, one target a year after the start)."""
    headers = await owner_with_farm(client)
    await _add_weighed(int(headers["X-Farm-Id"]), _mis_keyed_yearlings(950.0))
    first = await _calibrate(client, headers, system=system)
    second = await _calibrate(client, headers, system=system)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json() == second.json()
    body = json_object(first.json())
    growth = _assert_sound_document(body).growth
    assert growth.adult_weight_buck_kg == 1000.0
    assert growth.adult_weight_doe_kg == 950.0
    assert max(growth.weight_by_age_months) == 950.0
    (buck_line,) = _rows(body, "growth.adult_weight_buck_kg")
    assert buck_line["previous_value"] == PRESET_BUCK
    assert buck_line["calibrated_value"] == 1000.0
    assert buck_line["sample_size"] == 5
    assert buck_line["method"] == FLOOR_METHOD
    (curve_line,) = _rows(body, "growth.weight_by_age_months")
    assert curve_line["calibrated_value"] == growth.weight_by_age_months

    document = json_object(body["assumptions"])
    document["meta"]["horizon_months"] = 24
    run = await client.post("/api/simulation/run", json={"assumptions": document}, headers=headers)
    assert run.status_code == 200, run.text[:800]
    target_month = _months_after(document["meta"]["start_year_month"], 12)
    plan = await client.post(
        "/api/planner/plan",
        json={
            "assumptions": document,
            "targets": [{"year_month": target_month, "animal_class": "male_grower", "count": 4.0}],
            "close_gaps": True,
            "risk_runs": 0,
        },
        headers=headers,
    )
    assert plan.status_code == 200, plan.text[:800]


async def test_a_kid_keyed_925_kg_without_its_decimal_point_still_calibrates(
    client: httpx.AsyncClient,
) -> None:
    """(B2, the reviewer's probe) Kids weighed today: born today at 2.5 and
    2.6 kg, a month ago at 4.4 and 4.6 kg, and one two-month kid at 9.25 kg
    keyed as 925.0. The curve reads the medians 2.55 and 4.5 kg, then 925 kg:
    the rescaled preset tail is lifted to 925 kg by the forward max. The doe
    lands on the 925 kg yearling; 925 x 1.1 = 1017.5 kg > 1000 kg, so the buck
    lands on the 1000 kg cap."""
    headers = await owner_with_farm(client)
    await _add_weighed(
        int(headers["X-Farm-Id"]),
        [
            ("K0-F", "F", 0, 2.5),
            ("K0-M", "M", 0, 2.6),
            ("K1-F", "F", 1, 4.4),
            ("K1-M", "M", 1, 4.6),
            ("K2-F", "F", 2, 925.0),
        ],
    )
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_sound_document(body).growth
    assert growth.weight_by_age_months == [2.55, 4.5] + [925.0] * 11
    assert growth.adult_weight_doe_kg == 925.0
    assert growth.adult_weight_buck_kg == 1000.0
    (buck_line,) = _rows(body, "growth.adult_weight_buck_kg")
    assert buck_line["method"] == FLOOR_METHOD


async def _add_live_born_kids(farm_id: int, birth_weight_kg: float, count: int = 5) -> None:
    """``count`` herd services confirmed pregnant, each with a kidding 120
    days ago and one live-born kid whose birth weight was keyed as
    ``birth_weight_kg`` (the kid_entries CHECK admits 0-1000 kg). No weight
    records. Modelled on
    test_mutation38_simulation_calibration_growth_observations_v1."""
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        reference = today(farm.timezone)
        birth = reference - timedelta(days=120)
        sire = Animal(
            farm_id=farm_id,
            tag_number="BW-SIRE",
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
                tag_number=f"BW-DAM-{index}",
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
                tag_number=f"BW-KID-{index}",
                sex="F",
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
                    sex="F",
                    status="ALIVE",
                    birth_weight=birth_weight_kg,
                )
            )
        await db.commit()


async def test_live_born_kids_keyed_at_950_kg_still_calibrate(client: httpx.AsyncClient) -> None:
    """(B3, the birth-weight step) Five live-born kids keyed at 950 kg: age
    zero becomes their 950 kg median, and the forward max lifts every later
    age to 950 kg. The doe lands on that yearling; 950 x 1.1 = 1045 kg >
    1000 kg, so the buck lands on the 1000 kg cap on one line naming the
    floor."""
    headers = await owner_with_farm(client)
    await _add_live_born_kids(int(headers["X-Farm-Id"]), 950.0)
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_sound_document(body).growth
    assert growth.birth_weight_kg == 950.0
    assert growth.weight_by_age_months == [950.0] * 13
    assert growth.adult_weight_doe_kg == 950.0
    assert growth.adult_weight_buck_kg == 1000.0
    (buck_line,) = _rows(body, "growth.adult_weight_buck_kg")
    assert buck_line["method"] == FLOOR_METHOD
    assert buck_line["calibrated_value"] == 1000.0
    (birth_line,) = _rows(body, "growth.birth_weight_kg")
    assert birth_line["calibrated_value"] == 950.0
    (curve_line,) = _rows(body, "growth.weight_by_age_months")
    assert curve_line["calibrated_value"] == growth.weight_by_age_months


@pytest.mark.parametrize("bucks_kg", [40.0, 990.0])
async def test_weighed_bucks_under_the_capped_floor_are_lifted_to_the_cap(
    client: httpx.AsyncClient, bucks_kg: float
) -> None:
    """(B4, the weighed-buck median step) A 950 kg yearling and three adult
    bucks weighed at ``bucks_kg``. The floor is min(950 x 1.1 = 1045, 1000) =
    1000 kg, above the bucks' median, so the buck is the 1000 kg floor on one
    line naming it, over the three weighed bucks."""
    headers = await owner_with_farm(client)
    bucks: list[_Weighed] = [(f"SIRE-{index}", "M", None, bucks_kg) for index in range(3)]
    await _add_weighed(int(headers["X-Farm-Id"]), _young_stock(950.0) + bucks)
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_sound_document(body).growth
    assert growth.adult_weight_buck_kg == 1000.0
    (buck_line,) = _rows(body, "growth.adult_weight_buck_kg")
    assert buck_line["method"] == FLOOR_METHOD
    assert buck_line["sample_size"] == 3
    assert buck_line["previous_value"] == PRESET_BUCK
    assert buck_line["calibrated_value"] == 1000.0


async def test_weighed_bucks_exactly_on_the_capped_floor_keep_the_median(
    client: httpx.AsyncClient,
) -> None:
    """(B5) Three bucks weighed at 1000 kg (the weight_records maximum) over a
    950 kg yearling: the median is exactly the 1000 kg capped floor, not under
    it, so it stands under the median method."""
    headers = await owner_with_farm(client)
    bucks: list[_Weighed] = [(f"SIRE-{index}", "M", None, 1000.0) for index in range(3)]
    await _add_weighed(int(headers["X-Farm-Id"]), _young_stock(950.0) + bucks)
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_sound_document(body).growth
    assert growth.adult_weight_buck_kg == 1000.0
    (buck_line,) = _rows(body, "growth.adult_weight_buck_kg")
    assert buck_line["method"] == MEDIAN_METHOD
    assert buck_line["calibrated_value"] == 1000.0
    assert buck_line["sample_size"] == 3


@pytest.mark.parametrize("breed", sorted(PRESET_FACTORIES))
@pytest.mark.parametrize("system", _SYSTEMS)
async def test_every_breed_and_system_survives_the_950_kg_slip(
    client: httpx.AsyncClient, breed: str, system: System
) -> None:
    """(B15) The 950 kg yearling slip calibrated against every breed preset
    in both systems. Every preset uses a 10% premium, so the buck lands on
    the 1000 kg cap (950 x 1.1 = 1045 kg), the doe on the 950 kg yearling,
    and the preset's premium is left as it is."""
    headers = await owner_with_farm(client)
    await _add_weighed(int(headers["X-Farm-Id"]), _mis_keyed_yearlings(950.0))
    resp = await _calibrate(client, headers, breed=breed, system=system)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    growth = _assert_sound_document(body).growth
    assert growth.adult_weight_buck_kg == 1000.0
    assert growth.adult_weight_doe_kg == 950.0
    assert max(growth.weight_by_age_months) == 950.0
    preset_premium = get_preset(breed, system).growth.young_male_weight_premium
    assert preset_premium == 0.1
    assert growth.young_male_weight_premium == preset_premium
    (buck_line,) = _rows(body, "growth.adult_weight_buck_kg")
    assert buck_line["method"] == FLOOR_METHOD
    assert buck_line["calibrated_value"] == 1000.0
    (curve_line,) = _rows(body, "growth.weight_by_age_months")
    assert curve_line["calibrated_value"] == growth.weight_by_age_months


async def test_yearlings_just_under_the_ceiling_keep_the_plain_product(
    client: httpx.AsyncClient,
) -> None:
    """(B16a, the cap must not bind below the ceiling) 909.09 x 1.1 = 999.999
    kg (999.9990000000001 in binary floating point) is under 1000 kg: the buck
    is the plain product, as before this repair."""
    headers = await owner_with_farm(client)
    await _add_weighed(int(headers["X-Farm-Id"]), _mis_keyed_yearlings(909.09))
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    growth = _assert_sound_document(json_object(resp.json())).growth
    assert max(growth.weight_by_age_months) == 909.09
    assert growth.adult_weight_buck_kg == pytest.approx(909.09 * 1.1, rel=1e-12)
    assert growth.adult_weight_buck_kg < CEILING_KG


async def test_yearlings_just_over_the_ceiling_put_the_buck_on_the_cap(
    client: httpx.AsyncClient,
) -> None:
    """(B16b) 909.10 x 1.1 = 1000.01 kg, just over the ceiling: the buck lands
    on the 1000 kg cap, and the curve itself is not clamped (it keeps the
    farm's 909.10 kg yearling)."""
    headers = await owner_with_farm(client)
    await _add_weighed(int(headers["X-Farm-Id"]), _mis_keyed_yearlings(909.10))
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    growth = _assert_sound_document(json_object(resp.json())).growth
    assert max(growth.weight_by_age_months) == 909.10
    assert growth.adult_weight_buck_kg == 1000.0


async def test_a_34_percent_breed_premium_lands_on_the_cap_and_is_kept(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(B17) A breed whose young-male premium is 34% (1000 / 1.34 x 1.34 is
    one ulp over 1000 kg) with the 950 kg slip (950 x 1.34 = 1273 kg): the
    buck lands on the 1000 kg cap, and the repair never changes the breed's
    premium to make the numbers fit."""

    # The calibration reads its presets through its own module's name for
    # app.simulation.defaults.get_preset; only that name is replaced.
    def preset_with_a_34_percent_premium(
        breed: str, system: System = "stall_fed"
    ) -> SimulationAssumptions:
        preset = get_preset(breed, system).model_copy(deep=True)
        preset.growth.young_male_weight_premium = 0.34
        return preset

    monkeypatch.setattr(calibration, "get_preset", preset_with_a_34_percent_premium)
    headers = await owner_with_farm(client)
    await _add_weighed(int(headers["X-Farm-Id"]), _mis_keyed_yearlings(950.0))
    resp = await _calibrate(client, headers)
    assert resp.status_code == 200, resp.text
    growth = _assert_sound_document(json_object(resp.json())).growth
    assert growth.adult_weight_buck_kg == 1000.0
    assert growth.young_male_weight_premium == 0.34


# --- the closure property ---------------------------------------------------------


def _rising_curve(yearling: float) -> list[float]:
    """A nondecreasing 0-12 month curve from a 2.5 kg kid (or the yearling
    itself, when lighter) to exactly ``yearling`` at 12 months."""
    birth = min(2.5, yearling)
    curve = [birth + (yearling - birth) * month / 12 for month in range(13)]
    curve[12] = yearling
    return curve


def _closure_cases() -> list[tuple[str, list[float], float]]:
    cases: list[tuple[str, list[float], float]] = []
    yearlings = (
        25.6,
        600.0,
        909.0,
        1000 / 1.1,
        math.nextafter(1000 / 1.1, math.inf),
        909.1,
        950.0,
        1000.0,
    )
    for yearling in yearlings:
        for premium in (0.0, 0.1, 0.25, 0.5):
            cases.append((f"rising-{yearling!r}-p{premium}", _rising_curve(yearling), premium))
    # Flat curves exactly at 1000 / (1 + p) and one ulp above it: several of
    # these products land one ulp over 1000 kg in binary floating point
    # (1000 / 1.34 x 1.34 = 1000.0000000000001).
    for premium in (0.0, 0.1, 0.25, 0.34, 0.39, 0.47, 0.48, 0.5):
        at_ceiling = 1000 / (1 + premium)
        for yearling in (at_ceiling, math.nextafter(at_ceiling, math.inf)):
            if yearling <= CEILING_KG:
                cases.append((f"flat-{yearling!r}-p{premium}", [yearling] * 13, premium))
    return cases


_CLOSURE = _closure_cases()


@pytest.mark.parametrize(
    ("label", "curve", "premium"), _CLOSURE, ids=[case[0] for case in _CLOSURE]
)
def test_lifting_the_buck_to_its_floor_always_gives_an_admitted_document(
    label: str, curve: list[float], premium: float
) -> None:
    """(B6) For any curve and premium each within its own bounds, the buck's
    floor is min(yearling x (1 + premium), 1000 kg): never over the buck's own
    ceiling, also where the plain product is one ulp over it. A document with
    the doe on the yearling and the buck lifted to that floor is admitted,
    which is exactly what the farm calibration builds."""
    growth = GrowthAssumptions(
        birth_weight_kg=curve[0],
        weight_by_age_months=curve,
        young_male_weight_premium=premium,
        adult_weight_doe_kg=max(curve),
        adult_weight_buck_kg=1.0,
    )
    expected = min(max(curve) * (1.0 + premium), CEILING_KG)
    floor = male_yearling_weight_kg(growth)
    assert floor == expected, label
    assert floor <= CEILING_KG, label
    assert calibration._adult_weight_floor(growth, "adult_weight_buck_kg") == expected, label
    lifted_buck = max(1.0, floor)
    document = {
        "growth": {
            **growth.model_dump(),
            "adult_weight_doe_kg": max(curve),
            "adult_weight_buck_kg": lifted_buck,
        }
    }
    admitted = SimulationAssumptions.model_validate_json(json.dumps(document))
    assert admitted.growth.adult_weight_buck_kg == lifted_buck


# --- the schema rule where the cap binds ---------------------------------------


def _growth_document(
    curve: Sequence[float],
    *,
    premium: float,
    doe: float,
    buck: float,
    birth: float | None = None,
) -> JsonObject:
    return {
        "growth": {
            "birth_weight_kg": curve[0] if birth is None else birth,
            "weight_by_age_months": list(curve),
            "young_male_weight_premium": premium,
            "adult_weight_doe_kg": doe,
            "adult_weight_buck_kg": buck,
        }
    }


def _refusal(document: JsonObject) -> str | None:
    try:
        SimulationAssumptions.model_validate_json(json.dumps(document))
    except ValidationError as error:
        return str(error)
    return None


@pytest.mark.parametrize(
    ("curve", "premium", "doe", "lighter_buck", "raw_floor"),
    [
        # 950 x 1.1 = 1045 kg > 1000 kg.
        ([950.0] * 13, 0.1, 950.0, 999.99, "1045"),
        # 700 x 1.5 = 1050 kg > 1000 kg.
        ([700.0] * 13, 0.5, 700.0, 999.0, "1050"),
    ],
    ids=["950kg-p0.1", "700kg-p0.5"],
)
def test_where_the_cap_binds_a_1000_kg_buck_is_admitted_and_a_lighter_one_named_the_cap(
    curve: list[float], premium: float, doe: float, lighter_buck: float, raw_floor: str
) -> None:
    """(B7 a, b) Where the plain male yearling is over 1000 kg, the floor is
    the 1000 kg cap: a 1000 kg buck is admitted, and a lighter one is refused
    with a message naming the buck field and the 1000 kg figure, never the
    plain product no buck could reach."""
    assert _refusal(_growth_document(curve, premium=premium, doe=doe, buck=1000.0)) is None
    message = _refusal(_growth_document(curve, premium=premium, doe=doe, buck=lighter_buck))
    assert message is not None
    assert "adult_weight_buck_kg" in message
    assert "(1000)" in message
    assert raw_floor not in message


def test_a_light_birth_weight_under_a_heavy_curve_with_a_1000_kg_buck_is_admitted() -> None:
    """(B7 c) A 2.5 kg birth weight under 950 kg ages 1-12 (950 x 1.1 = 1045
    kg), a 1000 kg doe and a 1000 kg buck: admitted."""
    document = _growth_document(
        [2.5] + [950.0] * 12, premium=0.1, doe=1000.0, buck=1000.0, birth=2.5
    )
    assert _refusal(document) is None


def test_the_default_buck_floor_is_unchanged() -> None:
    """(B7 d) On the defaults the floor is 25.6 x 1.1 = 28.16 kg, as before:
    a 28.16 kg buck is admitted and a 28.15 kg one refused."""
    assert _refusal({"growth": {"adult_weight_buck_kg": 28.16}}) is None
    message = _refusal({"growth": {"adult_weight_buck_kg": 28.15}})
    assert message is not None
    assert "adult_weight_buck_kg" in message
    assert "(28.16)" in message


# --- the engine where the cap binds ------------------------------------------------


def test_where_the_cap_binds_the_engine_holds_every_male_at_the_buck() -> None:
    """(B8) A 950 kg curve at a 10% premium with a 950 kg doe and a 1000 kg
    buck is admitted. Males to 12 months would weigh 950 x 1.1 = 1045 kg and
    are held at the 1000 kg buck; from 12 months the line runs from the capped
    1000 kg male yearling to the 1000 kg buck. Every male weighs exactly the
    buck, none more, and the female curve (950 kg table, 950 kg doe) is
    untouched by the cap."""
    document = _growth_document([950.0] * 13, premium=0.1, doe=950.0, buck=1000.0)
    growth = SimulationAssumptions.model_validate_json(json.dumps(document)).growth
    males = [male_weight_at_age(age, growth, 1000.0) for age in range(61)]
    assert all(later >= earlier for earlier, later in pairwise(males)), males
    assert max(males) == 1000.0
    assert males == [1000.0] * 61
    females = [weight_at_age(age, growth, 950.0) for age in range(61)]
    assert females == [950.0] * 61


# --- the figure the 422 names ---------------------------------------------------


_NAMED_FLOOR = re.compile(r"young-male yearling weight \(([^)]*)\)")


def _named_floor(document: JsonObject) -> str:
    message = _refusal(document)
    assert message is not None
    assert "adult_weight_buck_kg" in message
    match = _NAMED_FLOOR.search(message)
    assert match is not None, message
    return match.group(1)


def _odd_yearling_document() -> JsonObject:
    """A 2.5 kg kid gaining 2 kg a month to 24.5 kg at 11 months, then a
    28.12344 / 1.1 kg yearling: its male yearling is 28.12344 kg."""
    yearling = 28.12344 / 1.1
    curve = [2.5 + 2.0 * month for month in range(12)] + [yearling]
    return _growth_document(curve, premium=0.1, doe=33.0, buck=28.0)


@pytest.mark.parametrize(
    ("document", "named", "never", "hundredth_under"),
    [
        # Male yearling 28.12344 kg: named 28.13, not '28.1234' (6 digits,
        # rounded down, then refused when typed).
        (_odd_yearling_document(), "28.13", "28.1234", 28.12),
        # 25.6 x 1.1234 = 28.75904 kg: named 28.76, not '28.759'.
        (
            {"growth": {"young_male_weight_premium": 0.1234, "adult_weight_buck_kg": 28.0}},
            "28.76",
            "28.759",
            28.75,
        ),
        # The defaults: 25.6 x 1.1 = 28.16 kg.
        ({"growth": {"adult_weight_buck_kg": 28.0}}, "28.16", None, 28.15),
        # 25.6 x 1.4 = 35.84 kg, over the default 35 kg buck.
        ({"growth": {"young_male_weight_premium": 0.4}}, "35.84", None, 35.83),
    ],
    ids=["yearling-28.12344", "premium-0.1234", "defaults", "premium-0.4"],
)
def test_the_refusal_names_the_floor_rounded_up_and_typing_it_is_admitted(
    document: JsonObject, named: str, never: str | None, hundredth_under: float
) -> None:
    """(B9) The 422 names the floor rounded UP to the hundredth (the figure
    the Simulation editor names), never a figure rounded down that the rule
    then refuses. Typing the named figure is admitted; a hundredth under it is
    refused."""
    figure = _named_floor(document)
    assert figure == named
    if never is not None:
        assert never not in (_refusal(document) or "")
    typed = json.loads(json.dumps(document))
    typed["growth"]["adult_weight_buck_kg"] = float(figure)
    assert _refusal(typed) is None
    typed["growth"]["adult_weight_buck_kg"] = hundredth_under
    assert _refusal(typed) is not None


# --- every entry point takes the capped document ----------------------------------


def _heavy_document(buck: float) -> JsonObject:
    """The defaults with a 950 kg curve and doe (the 950 kg slip's
    calibration), a 10% premium and the given buck. The Planner works a
    requirement chain backward only with a conception rate above zero."""
    document = json_object(json.loads(SimulationAssumptions().model_dump_json()))
    document["growth"].update(
        birth_weight_kg=950.0,
        weight_by_age_months=[950.0] * 13,
        adult_weight_doe_kg=950.0,
        adult_weight_buck_kg=buck,
        young_male_weight_premium=0.1,
    )
    document["reproduction"]["conception_rate"] = 0.85
    return document


@pytest.mark.parametrize(("buck", "admitted"), [(1000.0, True), (999.99, False)])
async def test_every_entry_point_takes_the_capped_document_and_refuses_a_lighter_buck(
    client: httpx.AsyncClient, buck: float, admitted: bool
) -> None:
    """(B10) The ad-hoc run, a planner run (target two years after the start,
    inside the default 120-month horizon), a scenario save and a plan save
    all admit the capped heavy document (950 x 1.1 = 1045 kg, so the floor is
    the 1000 kg cap) and all refuse a 999.99 kg buck, naming the buck field
    and the 1000 kg figure."""
    headers = await owner_with_farm(client)
    document = _heavy_document(buck)
    start = document["meta"]["start_year_month"]
    targets = [
        {"year_month": _months_after(start, 24), "animal_class": "male_grower", "count": 4.0}
    ]
    name = f"Heavy buck {buck}"
    requests: list[tuple[str, dict[str, Any]]] = [
        ("/api/simulation/run", {"assumptions": document}),
        ("/api/planner/plan", {"assumptions": document, "targets": targets}),
        ("/api/simulation/scenarios", {"name": name, "assumptions": document}),
        (
            "/api/planner/plans",
            {"name": name, "start_year_month": start, "targets": targets, "assumptions": document},
        ),
    ]
    responses = [await client.post(url, json=body, headers=headers) for url, body in requests]
    statuses = [response.status_code for response in responses]
    texts = [response.text[:400] for response in responses]
    if admitted:
        assert statuses == [200, 200, 201, 201], texts
        return
    assert statuses == [422, 422, 422, 422], texts
    for response in responses:
        assert "adult_weight_buck_kg" in response.text
        assert "(1000)" in response.text
        assert "1045" not in response.text


# --- guards: nothing the tree admits today moves ----------------------------------


def test_no_breed_preset_comes_near_the_cap() -> None:
    """(B11) The heaviest preset yearling is jamunapari stall-fed at 34.7 kg;
    even at the highest premium the schema admits (0.5) its male yearling is
    52.05 kg, far under 1000 kg. So the cap cannot bind on any preset at any
    premium, and on every preset male_yearling_weight_kg is exactly the
    plain product."""
    schema = GrowthAssumptions.model_json_schema()
    highest_premium = float(schema["properties"]["young_male_weight_premium"]["maximum"])
    assert highest_premium == 0.5
    heaviest = 0.0
    for breed in sorted(BREED_PRESETS):
        for system in _SYSTEMS:
            growth = get_preset(breed, system).growth
            yearling = max(growth.weight_by_age_months)
            at_highest_premium = yearling * (1.0 + highest_premium)
            assert at_highest_premium < CEILING_KG, (breed, system)
            heaviest = max(heaviest, at_highest_premium)
            assert male_yearling_weight_kg(growth) == yearling * (
                1.0 + growth.young_male_weight_premium
            ), (breed, system)
    assert heaviest == pytest.approx(52.05)


def _pre_repair_male_kg(age: int, growth: GrowthAssumptions, adult_kg: float) -> float:
    """planning-17's male curve before this repair, written out: the table
    (the birth weight at age 0 or below) x (1 + premium) to 12 months, then a
    straight line from the UNCAPPED male yearling max(table) x (1 + premium)
    to the adult weight, never above it, and the adult weight from the adult
    age. The same float operations in the same order as the engine."""
    adult_age = growth.adult_weight_age_months
    if age >= adult_age:
        return adult_kg
    table = growth.weight_by_age_months
    if age < len(table):
        base = growth.birth_weight_kg if age <= 0 else table[age]
        weight = base * (1.0 + growth.young_male_weight_premium)
    else:
        yearling = max(table) * (1.0 + growth.young_male_weight_premium)
        frac = (age - 12) / (adult_age - 12)
        weight = yearling + frac * (adult_kg - yearling)
    return min(weight, adult_kg)


def _plausible_growths() -> list[tuple[str, GrowthAssumptions]]:
    cases: list[tuple[str, GrowthAssumptions]] = []
    for breed in sorted(PRESET_FACTORIES):
        for system in _SYSTEMS:
            cases.append((f"{breed}-{system}", get_preset(breed, system).growth))
    for yearling in (10.0, 25.6, 50.0, 100.0):
        curve = _rising_curve(yearling)
        for premium in (0.0, 0.1, 0.25, 0.5):
            floor = yearling * (1.0 + premium)
            for adult_age in (13, 24, 36):
                for over_floor in (0.0, 0.01, 20.0):
                    cases.append(
                        (
                            f"y{yearling}-p{premium}-adult{adult_age}-buck+{over_floor}",
                            GrowthAssumptions(
                                birth_weight_kg=curve[0],
                                weight_by_age_months=curve,
                                young_male_weight_premium=premium,
                                adult_weight_age_months=adult_age,
                                adult_weight_doe_kg=yearling,
                                adult_weight_buck_kg=floor + over_floor,
                            ),
                        )
                    )
    return cases


def test_every_plausible_male_curve_is_bit_identical_to_before_the_repair() -> None:
    """(B12) Every preset, and plausible curves (yearling up to 100 kg,
    premium 0-0.5, adult age 13-36, buck from the floor to the floor + 20 kg):
    each document is admitted, and male weights at 0-60 months are
    bit-identical to the pre-repair formula. The model version stayed 3.7.0:
    the cap changes nothing a valid plausible document runs (3.8.0 since,
    for planning-02's Qurbani age, which changes no weight)."""
    assert MODEL_VERSION == "3.8.0"
    for label, growth in _plausible_growths():
        SimulationAssumptions(growth=growth)
        buck = growth.adult_weight_buck_kg
        for age in range(61):
            assert male_weight_at_age(age, growth, buck) == _pre_repair_male_kg(
                age, growth, buck
            ), (label, age)
