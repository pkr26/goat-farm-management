"""Independent verification of feeding-03 (domain-osmanabadi-telangana-5).

Male-kid rations risked phosphatic urinary stones: FATTENING_50_50 (every
intact male from day 91 to sale) and LACTATING_60_40 (males day 61-90) were
maize / DDGS / mustard cake / rice-bran mixes with Ca:P near 1:1 and no
limestone, salt or ammonium chloride, and a farm could not correct them.

Every expectation here is derived independently of the code under test:

- a hand-typed book-value table (typical Indian DM-basis composition, the
  conservative BIS-type Ca 20 / P 12 mineral mixture), evaluated with exact
  rationals (Fraction), not ``recipe_minerals``;
- the plan's own numbers (FATTENING Ca:P >= 2.0, the others >= 1.5, salt >=
  0.5 kg per 100 kg, ammonium chloride 0.4-0.6 kg and never in a doe ration,
  Merck's 200-350 mg/kg body weight a day for the acidifier);
- the plan's guard rules for the data migration (rewrite only an exact old
  seeded line set, all or nothing per recipe; inverse guard on downgrade),
  exercised over a realistic, already-running farm and over the historical
  float -> numeric(15, 6) storage path the old rows actually took.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import date
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from sqlalchemy import Connection, delete, select, text, update

from app.db import get_engine, get_sessionmaker
from app.models import Farm, FeedInventory, Task
from app.models.feed_rules import (
    INGREDIENT_BOOK_VALUES,
    SEEDED_RECIPE_DM_FRACTION,
    recipe_dm_fraction,
    recipe_minerals,
    recipe_salt_kg_per_100kg,
)
from app.seed import FARM_INGREDIENTS, FEED_RECIPES, repair_legacy_data_batch
from app.services.feed_reorder import sync_feed_reorder_duty
from app.services.tasks import lock_manual_task_queue

from .conftest import owner_with_farm
from .test_feeding_extended import (
    add_stock,
    dispense,
    get_inventory,
    get_plan,
    inv_item,
    make_animal,
    worker_headers,
)
from .type_helpers import JsonObject, json_objects

# ---------------------------------------------------------------------------
# Independent reference data
# ---------------------------------------------------------------------------
GREEN = "Super Napier green fodder"
STOVER = "Dry jowar stover"
LIMESTONE = "Limestone (feed-grade calcite)"
NH4CL = "Ammonium chloride (feed grade)"
SALT = "Salt"
WET, DRY, CONC = "ROUGHAGE_WET", "ROUGHAGE_DRY", "CONCENTRATE"
F = Fraction

# (DM % as fed, Ca % DM, P % DM): typical Indian composition tables
# (ICAR/NRC/Feedipedia), mineral mixture at the conservative BIS-type Ca 20 /
# P 12. Typed by hand from the plan's sources, not imported.
BOOK: dict[str, tuple[Fraction, Fraction, Fraction]] = {
    GREEN: (F(25), F("0.45"), F("0.30")),
    STOVER: (F(88), F("0.35"), F("0.12")),
    "Groundnut haulms": (F(90), F("1.30"), F("0.15")),
    "Crushed maize": (F(90), F("0.03"), F("0.30")),
    "Maize DDGS": (F(90), F("0.10"), F("0.85")),
    "Soya DOC": (F(90), F("0.35"), F("0.70")),
    "Mustard DOC": (F(90), F("0.70"), F("1.15")),
    "DORB": (F(90), F("0.15"), F("1.60")),
    "Mineral mix": (F(95), F(20), F(12)),
    LIMESTONE: (F(99), F(36), F("0.02")),
    SALT: (F(100), F(0), F(0)),
    NH4CL: (F(100), F(0), F(0)),
}
# Literature ranges (Ca % DM, P % DM) a book value must sit inside.
LITERATURE_RANGE: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    GREEN: (("0.25", "0.65"), ("0.18", "0.40")),
    STOVER: (("0.20", "0.50"), ("0.05", "0.20")),
    "Crushed maize": (("0.01", "0.06"), ("0.25", "0.36")),
    "Maize DDGS": (("0.03", "0.20"), ("0.70", "1.00")),
    "Soya DOC": (("0.25", "0.45"), ("0.60", "0.80")),
    "Mustard DOC": (("0.55", "0.90"), ("0.95", "1.25")),
    "DORB": (("0.05", "0.25"), ("1.30", "2.00")),
    LIMESTONE: (("34", "39"), ("0", "0.05")),
}
CATEGORY_DM = {WET: F(25, 100), DRY: F(88, 100), CONC: F(90, 100)}

Lines = list[tuple[str, float, str]]

# The recipes exactly as seeded since the initial commit (the audit's subject).
OLD: dict[str, Lines] = {
    "FATTENING_50_50": [
        (GREEN, 30, WET),
        (STOVER, 20, DRY),
        ("Crushed maize", 17.5, CONC),
        ("Maize DDGS", 10, CONC),
        ("Soya DOC", 7.5, CONC),
        ("Mustard DOC", 7.5, CONC),
        ("DORB", 6, CONC),
        ("Mineral mix", 1.5, CONC),
    ],
    "LACTATING_60_40": [
        (GREEN, 36, WET),
        (STOVER, 24, DRY),
        ("Crushed maize", 14, CONC),
        ("Maize DDGS", 4.8, CONC),
        ("Soya DOC", 6, CONC),
        ("Mustard DOC", 10, CONC),
        ("DORB", 4, CONC),
        ("Mineral mix", 1.2, CONC),
    ],
    "FLUSH_70_30": [
        (GREEN, 42, WET),
        (STOVER, 28, DRY),
        ("Crushed maize", 10.5, CONC),
        ("Maize DDGS", 4.5, CONC),
        ("Soya DOC", 4.5, CONC),
        ("Mustard DOC", 4.5, CONC),
        ("DORB", 5.1, CONC),
        ("Mineral mix", 0.9, CONC),
    ],
    "CREEP": [
        ("Crushed maize", 60, CONC),
        ("Soya DOC", 30, CONC),
        ("Maize DDGS", 9, CONC),
        ("Mineral mix", 1, CONC),
    ],
}
# The plan's default formulations (fix-plan-full.md, feeding-03 "Fix").
PLAN: dict[str, Lines] = {
    "FATTENING_50_50": [
        (GREEN, 30, WET),
        (STOVER, 20, DRY),
        ("Crushed maize", 23, CONC),
        ("Maize DDGS", 5, CONC),
        ("Soya DOC", 10, CONC),
        ("Mustard DOC", 7.5, CONC),
        ("Mineral mix", 1.5, CONC),
        (LIMESTONE, 1.5, CONC),
        (SALT, 1, CONC),
        (NH4CL, 0.5, CONC),
    ],
    "LACTATING_60_40": [
        (GREEN, 36, WET),
        (STOVER, 24, DRY),
        ("Crushed maize", 14, CONC),
        ("Maize DDGS", 4.8, CONC),
        ("Soya DOC", 6, CONC),
        ("Mustard DOC", 10, CONC),
        ("DORB", 2, CONC),
        ("Mineral mix", 1.2, CONC),
        (LIMESTONE, 1, CONC),
        (SALT, 1, CONC),
    ],
    "FLUSH_70_30": [
        (GREEN, 42, WET),
        (STOVER, 28, DRY),
        ("Crushed maize", 10.5, CONC),
        ("Maize DDGS", 4.5, CONC),
        ("Soya DOC", 4.5, CONC),
        ("Mustard DOC", 4.5, CONC),
        ("DORB", 3.6, CONC),
        ("Mineral mix", 0.9, CONC),
        (LIMESTONE, 0.5, CONC),
        (SALT, 1, CONC),
    ],
    "CREEP": [
        ("Crushed maize", 59, CONC),
        ("Soya DOC", 30, CONC),
        ("Maize DDGS", 8, CONC),
        ("Mineral mix", 1, CONC),
        (LIMESTONE, 1.5, CONC),
        (SALT, 0.5, CONC),
    ],
    # Unchanged by the plan (already mineral 2 + salt 1 since f2a3b4c5d6e7).
    "MAINTENANCE_75_25": [
        (GREEN, 45, WET),
        (STOVER, 30, DRY),
        ("Crushed maize", 7.5, CONC),
        ("Maize DDGS", 2.5, CONC),
        ("Soya DOC", 3, CONC),
        ("Mustard DOC", 3.75, CONC),
        ("DORB", 5.25, CONC),
        ("Mineral mix", 2, CONC),
        (SALT, 1, CONC),
    ],
}
SEEDED: dict[str, Lines] = {
    code: [(ingredient, float(kg), category) for ingredient, kg, category in lines]
    for code, _name, _description, lines in FEED_RECIPES
}
REWRITTEN = ("FATTENING_50_50", "LACTATING_60_40", "FLUSH_70_30", "CREEP")
MIGRATION_FILE = "d3f5a7c9e1b2_calculi_safe_recipes.py"


def _ca_p(lines: Lines, book: dict[str, tuple[Fraction, Fraction, Fraction]] = BOOK) -> Fraction:
    calcium = sum((F(str(kg)) * book[i][0] / 100 * book[i][1] for i, kg, _c in lines), F(0))
    phosphorus = sum((F(str(kg)) * book[i][0] / 100 * book[i][2] for i, kg, _c in lines), F(0))
    return calcium / phosphorus


def _book_dm(lines: Lines) -> Fraction:
    return sum((F(str(kg)) * BOOK[i][0] / 100 for i, kg, _c in lines), F(0))


def _category_dm_pct(lines: Lines) -> Fraction:
    total = sum((F(str(kg)) for _i, kg, _c in lines), F(0))
    return sum((F(str(kg)) * CATEGORY_DM[c] for _i, kg, c in lines), F(0)) * 100 / total


def _kg(lines: Lines, ingredient: str) -> Fraction:
    return sum((F(str(kg)) for i, kg, _c in lines if i == ingredient), F(0))


def _round2(value: Fraction) -> float:
    """Half-up to 2 decimals, as the API reports percentages."""
    scaled = value * 100
    floor = scaled.numerator // scaled.denominator
    return float(F(floor + (1 if scaled - floor >= F(1, 2) else 0), 100))


def _floor2(value: Fraction) -> float:
    """Truncated to 2 decimals, as the API reports Ca:P (feeding-fu-02: never
    rounded up, so a ratio just under the 2:1 floor never reads as 2:1)."""
    scaled = value * 100
    return float(F(scaled.numerator // scaled.denominator, 100))


def _canonical(lines: Lines) -> list[tuple[str, float, str]]:
    return sorted((ingredient, float(kg), category) for ingredient, kg, category in lines)


# ---------------------------------------------------------------------------
# Pure: the seeded formulations are the plan's, and they hold its thresholds
# ---------------------------------------------------------------------------
def test_seeded_recipes_are_exactly_the_plans_default_formulations() -> None:
    assert {code: _canonical(lines) for code, lines in SEEDED.items()} == {
        code: _canonical(lines) for code, lines in PLAN.items()
    }


@pytest.mark.parametrize("ingredient", sorted(LITERATURE_RANGE))
def test_book_values_sit_inside_literature_ranges(ingredient: str) -> None:
    book = INGREDIENT_BOOK_VALUES[ingredient]
    (ca_lo, ca_hi), (p_lo, p_hi) = LITERATURE_RANGE[ingredient]
    assert F(ca_lo) <= F(str(book.ca_pct)) <= F(ca_hi), ingredient
    assert F(p_lo) <= F(str(book.p_pct)) <= F(p_hi), ingredient
    # The mineral mixture is the conservative (lowest Ca:P) BIS-type mix.
    mix = INGREDIENT_BOOK_VALUES["Mineral mix"]
    assert F(str(mix.ca_pct)) / F(str(mix.p_pct)) <= F(20, 12)


@pytest.mark.parametrize(
    ("code", "expected_ca_p", "floor"),
    [
        # Independently recomputed (Fraction, DM basis, Ca 20 / P 12 mix).
        ("FATTENING_50_50", 2.20, F(2)),
        ("LACTATING_60_40", 1.82, F(3, 2)),
        ("FLUSH_70_30", 1.52, F(3, 2)),
        ("CREEP", 1.61, F(3, 2)),
        ("MAINTENANCE_75_25", 1.22, None),
    ],
)
def test_independent_ca_p_matches_the_implementation_and_the_plan_floors(
    code: str, expected_ca_p: float, floor: Fraction | None
) -> None:
    lines = SEEDED[code]
    mine = _ca_p(lines)
    assert _round2(mine) == expected_ca_p
    if floor is not None:
        assert mine >= floor, code
    minerals = recipe_minerals([(ingredient, kg) for ingredient, kg, _c in lines])
    assert minerals is not None
    assert abs(F(str(minerals.ca_p_ratio)) - mine) < F(1, 10**9), code


@pytest.mark.parametrize(
    ("mix_ca", "mix_p"),
    [("20", "12"), ("18", "9"), ("23", "12"), ("22", "11"), ("32", "6")],
)
def test_male_finisher_stays_calculi_safe_with_every_standard_mineral_mixture(
    mix_ca: str, mix_p: str
) -> None:
    """The farm's mineral mixture is unknown: BIS Type I/II, area-specific
    and high-calcium mixes all keep FATTENING at >= 2:1 and the kid/doe
    rations at >= 1.5:1; the old FATTENING stayed inverted with every one."""
    book = dict(BOOK) | {"Mineral mix": (F(95), F(mix_ca), F(mix_p))}
    assert _ca_p(SEEDED["FATTENING_50_50"], book) >= 2
    for code in ("LACTATING_60_40", "FLUSH_70_30", "CREEP"):
        assert _ca_p(SEEDED[code], book) >= F(3, 2), code
    if F(mix_ca) / F(mix_p) <= 2:
        assert _ca_p(OLD["FATTENING_50_50"], book) < F(3, 2)


def test_old_rations_reproduce_the_audit_measurement() -> None:
    """Calibration against the finding: FATTENING 0.86, LACTATING 0.95,
    CREEP 0.57-0.58 with the Ca 20 / P 12 mix."""
    assert _round2(_ca_p(OLD["FATTENING_50_50"])) == 0.86
    assert _round2(_ca_p(OLD["LACTATING_60_40"])) == 0.95
    assert F(57, 100) <= _ca_p(OLD["CREEP"]) < F(59, 100)


def test_male_finisher_composition_rules() -> None:
    """No DORB, DDGS at most 5, ammonium chloride 0.4-0.6 kg per 100 kg (and
    0.5-1% of dry matter), limestone 1-1.5 kg and salt about 1 kg."""
    lines = SEEDED["FATTENING_50_50"]
    assert _kg(lines, "DORB") == 0
    assert _kg(lines, "Maize DDGS") <= 5
    assert F(2, 5) <= _kg(lines, NH4CL) <= F(3, 5)
    assert F(1, 2) <= _kg(lines, NH4CL) * 100 / _book_dm(lines) <= 1
    assert 1 <= _kg(lines, LIMESTONE) <= F(3, 2)
    assert _kg(lines, SALT) >= 1


@pytest.mark.parametrize("weight_kg", [8.0, 10.0, 14.0, 17.0, 20.0, 25.0, 30.0, 40.0])
def test_ammonium_chloride_dose_at_the_dm_scaled_finisher_intake(weight_kg: float) -> None:
    """At the weighed male kid's planned intake (3.5% of body weight as dry
    matter / recipe DM, clamped 0.5-2x the 0.85 kg default, 0.05 kg grid) the
    acidifier lands inside Merck's 200-350 mg per kg body weight a day."""
    lines = SEEDED["FATTENING_50_50"]
    recipe_dm = _category_dm_pct(lines) / 100
    as_fed = F(str(weight_kg)) * F(35, 1000) / recipe_dm
    as_fed = min(max(as_fed, F(85, 200)), F(170, 100))
    steps = as_fed / F(5, 100)
    whole = steps.numerator // steps.denominator
    grid = F(whole + (1 if steps - whole >= F(1, 2) else 0)) * F(5, 100)
    mg_per_kg = grid * _kg(lines, NH4CL) / 100 * 10**6 / F(str(weight_kg))
    assert 200 <= mg_per_kg <= 350, (weight_kg, float(grid), float(mg_per_kg))


def test_every_tmr_has_salt_and_only_the_male_finisher_has_the_acidifier() -> None:
    for code, lines in SEEDED.items():
        assert _kg(lines, SALT) >= F(1, 2), code
        assert (_kg(lines, NH4CL) > 0) == (code == "FATTENING_50_50"), code
    # Limestone in every rewritten ration (MAINTENANCE awaits the vet).
    for code in REWRITTEN:
        assert _kg(SEEDED[code], LIMESTONE) > 0, code


def test_reformulation_keeps_every_recipes_dry_matter_and_split() -> None:
    """The additives replace concentrate kg for kg: roughage:concentrate and
    recipe DM are exactly what feeding-01 sized the rations on."""
    for code in REWRITTEN:
        for category in (WET, DRY, CONC):
            assert sum(kg for _i, kg, c in SEEDED[code] if c == category) == pytest.approx(
                sum(kg for _i, kg, c in OLD[code] if c == category)
            ), (code, category)
        assert _category_dm_pct(SEEDED[code]) == _category_dm_pct(OLD[code])
        dm = recipe_dm_fraction([(kg, c) for _i, kg, c in SEEDED[code]])
        assert F(str(dm)) == F(str(SEEDED_RECIPE_DM_FRACTION[code]))


def test_mineral_helpers_are_scale_free_and_refuse_partial_knowledge() -> None:
    lines = [(ingredient, kg) for ingredient, kg, _c in SEEDED["FATTENING_50_50"]]
    full = recipe_minerals(lines)
    half = recipe_minerals([(ingredient, kg / 2) for ingredient, kg in lines])
    split = recipe_minerals(
        [(ingredient, kg / 2) for ingredient, kg in lines]
        + [(ingredient, kg / 2) for ingredient, kg in lines]
    )
    assert full is not None and half is not None and split is not None
    for other in (half, split):
        assert abs(other.ca_p_ratio - full.ca_p_ratio) < 1e-12
        assert abs(other.p_pct - full.p_pct) < 1e-12
    # A 50 kg hand batch with 0.5 kg salt is still 1 kg per 100 kg.
    assert recipe_salt_kg_per_100kg([("Crushed maize", 49.5), (SALT, 0.5)]) == 1
    assert recipe_salt_kg_per_100kg([]) == 0
    # One unvalued line anywhere means no ratio, never one that ignores it.
    assert recipe_minerals([*lines, ("Cotton seed cake", 1.0)]) is None
    assert recipe_minerals([("Cotton seed cake", 1.0), *lines]) is None
    # A generator is consumed once and gives the same answer.
    from_generator = recipe_minerals(item for item in lines)
    assert from_generator is not None and from_generator.ca_p_ratio == full.ca_p_ratio


# ---------------------------------------------------------------------------
# API: GET /api/feeding/recipes composition
# ---------------------------------------------------------------------------
async def _recipes(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, JsonObject]:
    resp = await client.get("/api/feeding/recipes", headers=headers)
    assert resp.status_code == 200, resp.text
    return {recipe["code"]: recipe for recipe in json_objects(resp.json()["recipes"])}


async def test_recipes_api_composition_matches_independent_math(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    recipes = await _recipes(client, headers)
    assert set(recipes) == set(PLAN)
    for code, lines in PLAN.items():
        recipe = recipes[code]
        served = [
            (line["ingredient"], line["kg_per_100kg"], line["category"])
            for line in json_objects(recipe["lines"])
        ]
        assert _canonical(served) == _canonical(lines), code
        assert recipe["dm_pct"] == _round2(_category_dm_pct(lines)), code
        assert recipe["ca_p_ratio"] == _floor2(_ca_p(lines)), code
        assert recipe["salt_pct"] == _round2(_kg(lines, SALT)), code
    assert recipes["FATTENING_50_50"]["ca_p_ratio"] == 2.2
    assert recipes["MAINTENANCE_75_25"]["ca_p_ratio"] == 1.21


async def test_recipes_composition_is_global_and_follows_feeding_view(
    client: httpx.AsyncClient,
) -> None:
    """Recipes are global reference rows: every tenant sees the same
    composition; any role with feeding.view sees it, a role without is
    refused."""
    owner_a = await owner_with_farm(client, "a@farm.in", "Farm A")
    owner_b = await owner_with_farm(client, "b@farm.in", "Farm B")
    a = await _recipes(client, owner_a)
    assert await _recipes(client, owner_b) == a
    feeder = await worker_headers(client, owner_a, "FEEDER", "feeder@farm.in")
    viewer = await worker_headers(client, owner_a, "VIEWER", "viewer@farm.in")
    for headers in (feeder, viewer):
        assert await _recipes(client, headers) == a
    cleaner = await worker_headers(client, owner_a, "CLEANER", "cleaner@farm.in")
    denied = await client.get("/api/feeding/recipes", headers=cleaner)
    assert denied.status_code == 403, denied.text


# ---------------------------------------------------------------------------
# Mixing: each recipe debits exactly its new lines
# ---------------------------------------------------------------------------
async def _stock(
    client: httpx.AsyncClient, headers: dict[str, str], qty: float, *, skip: tuple[str, ...] = ()
) -> None:
    for item in await get_inventory(client, headers):
        if item["ingredient"] in skip:
            continue
        resp = await add_stock(client, headers, item["id"], qty)
        assert resp.status_code == 200, resp.text


async def _balances(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, float]:
    return {
        item["ingredient"]: item["qty_on_hand"] for item in await get_inventory(client, headers)
    }


async def _mix(
    client: httpx.AsyncClient, headers: dict[str, str], code: str, batch_kg: float
) -> httpx.Response:
    return await client.post(
        "/api/feeding/mix", json={"recipe_code": code, "batch_kg": batch_kg}, headers=headers
    )


@pytest.mark.parametrize("code", ["LACTATING_60_40", "FLUSH_70_30", "CREEP", "MAINTENANCE_75_25"])
async def test_doe_and_kid_rations_mix_without_ammonium_chloride(
    client: httpx.AsyncClient, code: str
) -> None:
    """A farm that never buys the acidifier can still mix every ration a doe
    or a kid eats; each debits exactly its plan lines (limestone and salt
    included) and never touches the ammonium chloride row."""
    headers = await owner_with_farm(client)
    await _stock(client, headers, 200.0, skip=(NH4CL,))
    before = await _balances(client, headers)
    assert before[NH4CL] == 0.0
    resp = await _mix(client, headers, code, 50.0)
    assert resp.status_code == 200, resp.text
    after = await _balances(client, headers)
    expected = {ingredient: kg / 2 for ingredient, kg, _c in PLAN[code]}
    for ingredient, qty in before.items():
        assert after[ingredient] == pytest.approx(qty - expected.get(ingredient, 0.0), abs=1e-9), (
            ingredient
        )
    assert after[NH4CL] == 0.0


async def test_male_finisher_mix_boundary_on_the_acidifier(client: httpx.AsyncClient) -> None:
    """A 100 kg finisher batch needs exactly 0.5 kg ammonium chloride: 0.499
    kg refuses (naming only it, writing nothing); 0.5 kg mixes to zero."""
    headers = await owner_with_farm(client)
    await _stock(client, headers, 200.0, skip=(NH4CL,))
    item = await inv_item(client, headers, NH4CL)
    assert (await add_stock(client, headers, item["id"], 0.499)).status_code == 200
    before = await _balances(client, headers)
    refused = await _mix(client, headers, "FATTENING_50_50", 100.0)
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == f"{NH4CL}: need 0.500 kg, have 0.499 kg"
    assert await _balances(client, headers) == before
    assert (await add_stock(client, headers, item["id"], 0.001)).status_code == 200
    mixed = await _mix(client, headers, "FATTENING_50_50", 100.0)
    assert mixed.status_code == 200, mixed.text
    after = await _balances(client, headers)
    assert after[NH4CL] == 0.0
    assert after[LIMESTONE] == pytest.approx(198.5)
    assert after[SALT] == pytest.approx(199.0)
    assert after["DORB"] == pytest.approx(200.0)
    assert after["Maize DDGS"] == pytest.approx(195.0)
    stock = await client.get("/api/feeding/finished-stock", headers=headers)
    assert {row["recipe_code"]: row["qty_on_hand"] for row in stock.json()} == {
        "FATTENING_50_50": 100.0
    }


async def test_additive_shortage_is_per_tenant(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, "a@farm.in", "Farm A")
    owner_b = await owner_with_farm(client, "b@farm.in", "Farm B")
    await _stock(client, owner_a, 100.0, skip=(LIMESTONE, NH4CL))
    await _stock(client, owner_b, 100.0)
    assert (await _mix(client, owner_b, "FATTENING_50_50", 100.0)).status_code == 200
    before = await _balances(client, owner_a)
    refused = await _mix(client, owner_a, "FATTENING_50_50", 100.0)
    assert refused.status_code == 400, refused.text
    detail = refused.json()["detail"]
    assert f"{LIMESTONE}: need 1.500 kg, have 0.000 kg" in detail
    assert f"{NH4CL}: need 0.500 kg, have 0.000 kg" in detail
    assert await _balances(client, owner_a) == before
    assert (await _balances(client, owner_b))[LIMESTONE] == pytest.approx(98.5)


async def test_mix_replay_returns_the_same_composition_and_debits_once(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await _stock(client, headers, 100.0)
    key = {"Idempotency-Key": "feeding-03-independent-replay"}
    first = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": "CREEP", "batch_kg": 20.0},
        headers=headers | key,
    )
    replay = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": "CREEP", "batch_kg": 20.0},
        headers=headers | key,
    )
    assert first.status_code == replay.status_code == 200, (first.text, replay.text)
    assert replay.json() == first.json()
    assert first.json()["ca_p_ratio"] == _floor2(_ca_p(PLAN["CREEP"]))
    assert first.json()["salt_pct"] == 0.5
    assert (await _balances(client, headers))[LIMESTONE] == pytest.approx(100.0 - 0.3)


# ---------------------------------------------------------------------------
# The live plan never prescribes the acidifier to a doe, a female kid or a buck
# ---------------------------------------------------------------------------
async def test_live_plan_gives_ammonium_chloride_only_to_male_kids_past_day_90(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "FK-200", sex="F", bucket="FEMALE_KIDS", dob_days=200)
    await make_animal(client, headers, "FD-300", sex="F", bucket="FOUNDATION", dob_days=300)
    await make_animal(client, headers, "BR-DOE", sex="F", bucket="BREEDING")
    await make_animal(client, headers, "BR-BUCK", sex="M", bucket="BREEDING", dob_days=800)
    await make_animal(client, headers, "PL-DOE", sex="F", bucket="PREGNANCY_LATE", dob_days=900)
    await make_animal(client, headers, "MK-60", sex="M", bucket="MALE_KIDS", dob_days=75)
    await make_animal(client, headers, "MK-150", sex="M", bucket="MALE_KIDS", dob_days=150)
    # The schema keeps a female out of the male pen, so she can never reach
    # the finisher.
    female_in_male_pen = await client.post(
        "/api/animals",
        json={
            "tag_number": "F-IN-MK",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "MALE_KIDS",
            "historical_import_reason": "feeding-03 independent check",
        },
        headers=headers,
    )
    assert female_in_male_pen.status_code == 422, female_in_male_pen.text

    recipes = await _recipes(client, headers)
    carriers = {
        code
        for code, recipe in recipes.items()
        if any(line["ingredient"] == NH4CL for line in json_objects(recipe["lines"]))
    }
    assert carriers == {"FATTENING_50_50"}
    lines = json_objects((await get_plan(client, headers))["lines"])
    fed = {(line["bucket"], line["segment"], line["recipe_code"]) for line in lines}
    assert {(b, r) for b, _s, r in fed if r in carriers} == {("MALE_KIDS", "FATTENING_50_50")}
    assert any(b == "MALE_KIDS" and r == "LACTATING_60_40" for b, _s, r in fed)
    for bucket in ("FEMALE_KIDS", "FOUNDATION", "BREEDING", "PREGNANCY_LATE"):
        assert any(b == bucket for b, _s, _r in fed), bucket


# ---------------------------------------------------------------------------
# Existing farms: the legacy repair, idempotent, and the reorder duty
# ---------------------------------------------------------------------------
async def _inventory_rows(farm_id: int) -> dict[str, tuple[str, float, float | None]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(FeedInventory).where(FeedInventory.farm_id == farm_id))
        ).scalars()
        return {row.ingredient: (row.category, row.qty_on_hand, row.reorder_level) for row in rows}


async def test_legacy_repair_adds_only_the_missing_additive_and_is_idempotent(
    client: httpx.AsyncClient,
) -> None:
    """A farm that already bought limestone (and tuned its reorder level) but
    has no ammonium chloride row gets only that row, at 0 kg; a second repair
    run finds nothing to do; a farm already holding all twelve rows is never
    claimed."""
    legacy = await owner_with_farm(client, "legacy@farm.in", "Legacy Farm")
    current = await owner_with_farm(client, "current@farm.in", "Current Farm")
    legacy_id, current_id = int(legacy["X-Farm-Id"]), int(current["X-Farm-Id"])
    limestone = await inv_item(client, legacy, LIMESTONE)
    assert (await add_stock(client, legacy, limestone["id"], 7.0)).status_code == 200
    async with get_sessionmaker()() as db:
        await db.execute(
            update(FeedInventory)
            .where(FeedInventory.farm_id == legacy_id, FeedInventory.ingredient == LIMESTONE)
            .values(reorder_level=20.0)
        )
        await db.execute(
            delete(FeedInventory).where(
                FeedInventory.farm_id == legacy_id, FeedInventory.ingredient == NH4CL
            )
        )
        await db.commit()
    current_before = await _inventory_rows(current_id)
    legacy_before = await _inventory_rows(legacy_id)
    assert NH4CL not in legacy_before

    async with get_sessionmaker()() as db:
        farms, _tasks = await repair_legacy_data_batch(db, farm_batch_size=10, task_batch_size=10)
        await db.commit()
    assert farms == 1
    legacy_after = await _inventory_rows(legacy_id)
    # feeding-05: a repaired row starts with no alert level (opt-in), like a new farm's.
    assert legacy_after[NH4CL] == (CONC, 0.0, None)
    assert legacy_after[LIMESTONE] == (CONC, 7.0, 20.0)
    assert {k: v for k, v in legacy_after.items() if k != NH4CL} == legacy_before
    assert set(legacy_after) == {ingredient for ingredient, _c in FARM_INGREDIENTS}
    assert await _inventory_rows(current_id) == current_before

    async with get_sessionmaker()() as db:
        again, _tasks = await repair_legacy_data_batch(db, farm_batch_size=10, task_batch_size=10)
        await db.commit()
    assert again == 0
    assert await _inventory_rows(legacy_id) == legacy_after


async def test_new_additive_rows_count_toward_the_grouped_reorder_duty(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _stock(client, headers, 150.0, skip=(LIMESTONE, NH4CL))
    async with get_sessionmaker()() as db:
        # feeding-05: levels are opt-in (seeded NULL); the manager sets 100 kg
        # on every row.
        await db.execute(
            update(FeedInventory)
            .where(FeedInventory.farm_id == farm_id)
            .values(reorder_level=100.0)
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(db, farm)
        await sync_feed_reorder_duty(db, farm_id, date(2026, 11, 25))
        await db.commit()
    async with get_sessionmaker()() as db:
        duties = list((await db.execute(select(Task).where(Task.farm_id == farm_id))).scalars())
    grouped = [task for task in duties if task.title_key == "feed_reorder_group"]
    # Every other row holds 150 kg, above its 100 kg level: only the two
    # additives (0 kg) are low, in one grouped duty.
    assert [(task.category, task.status, task.title_args) for task in grouped] == [
        ("FEED_REORDER", "PENDING", {"count": 2})
    ]


# ---------------------------------------------------------------------------
# The data migration over realistic pre-existing rows
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = Path(__file__).parents[1] / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("feeding_03_independent_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection: Connection, direction: str) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _set_lines_historically(connection: Connection, code: str, lines: Lines) -> None:
    """Write a recipe's lines the way an old install stored them: as float
    (double precision), later converted by c3e5a9f1d7b4's
    ``round(col::numeric, 6)``; inserted in reverse order on purpose."""
    recipe_id = connection.execute(
        text("SELECT id FROM feed_recipes WHERE code = :code"), {"code": code}
    ).scalar_one()
    connection.execute(
        text("DELETE FROM feed_recipe_lines WHERE recipe_id = :id"), {"id": recipe_id}
    )
    for ingredient, kg, category in reversed(lines):
        connection.execute(
            text(
                "INSERT INTO feed_recipe_lines (recipe_id, ingredient, kg_per_100kg, category) "
                "VALUES (:id, :ingredient, "
                "round(CAST(CAST(:kg AS double precision) AS numeric), 6), :category)"
            ),
            {"id": recipe_id, "ingredient": ingredient, "kg": float(kg), "category": category},
        )


def _recipe_lines(connection: Connection) -> dict[str, list[tuple[str, float, str]]]:
    rows = connection.execute(
        text(
            "SELECT r.code, l.ingredient, l.kg_per_100kg, l.category "
            "FROM feed_recipes r JOIN feed_recipe_lines l ON l.recipe_id = r.id"
        )
    )
    out: dict[str, Lines] = {}
    for code, ingredient, kg, category in rows:
        out.setdefault(code, []).append((ingredient, float(kg), category))
    return {code: _canonical(lines) for code, lines in out.items()}


def _farm_state(connection: Connection) -> dict[str, list[tuple[Any, ...]]]:
    """Every row the migration must leave alone."""
    queries = {
        "recipes": "SELECT id, code, name, description FROM feed_recipes ORDER BY id",
        "inventory": (
            "SELECT farm_id, ingredient, category, qty_on_hand, reorder_level, "
            "last_purchase_price_per_kg FROM feed_inventory ORDER BY farm_id, ingredient"
        ),
        "finished": (
            "SELECT farm_id, recipe_code, qty_on_hand FROM feed_finished_stock "
            "ORDER BY farm_id, recipe_code"
        ),
        "records": (
            "SELECT farm_id, date, shift, bucket, recipe_code, qty_kg FROM feeding_records "
            "ORDER BY id"
        ),
        "buckets": "SELECT code, daily_kg_per_head FROM bucket_definitions ORDER BY code",
    }
    return {
        name: [tuple(row) for row in connection.execute(text(sql))] for name, sql in queries.items()
    }


@pytest.fixture()
def migration_warnings(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    with caplog.at_level(logging.WARNING, logger="alembic.runtime.migration"):
        yield caplog


async def test_migration_over_a_running_farm_upgrade_and_downgrade(
    client: httpx.AsyncClient, migration_warnings: pytest.LogCaptureFixture
) -> None:
    """An install deployed before feeding-03: the four recipes at the old
    seed (float-era storage, any row order), a farm with no additive rows,
    stocked feed, an old-formula finisher batch on hand and a dispensing
    record. The upgrade rewrites exactly the four recipes and nothing else;
    the old ready-mix can still be fed; the next finisher batch needs the
    additives. The downgrade restores the old recipes, again touching
    nothing else."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        await db.execute(
            delete(FeedInventory).where(
                FeedInventory.farm_id == farm_id, FeedInventory.ingredient.in_((LIMESTONE, NH4CL))
            )
        )
        await db.commit()
    async with get_engine().begin() as connection:
        for code in REWRITTEN:
            await connection.run_sync(_set_lines_historically, code, OLD[code])
    await _stock(client, headers, 100.0)
    await make_animal(client, headers, "MK-150", sex="M", bucket="MALE_KIDS", dob_days=150)
    old_mix = await _mix(client, headers, "FATTENING_50_50", 40.0)
    assert old_mix.status_code == 200, old_mix.text
    assert old_mix.json()["ca_p_ratio"] == _floor2(_ca_p(OLD["FATTENING_50_50"]))
    assert old_mix.json()["salt_pct"] == 0.0
    fed = await dispense(
        client, headers, bucket="MALE_KIDS", recipe_code="FATTENING_50_50", qty_kg=10.0
    )
    assert fed.status_code == 201, fed.text

    async with get_engine().connect() as connection:
        before = await connection.run_sync(_farm_state)
        maintenance = (await connection.run_sync(_recipe_lines))["MAINTENANCE_75_25"]
    migration_warnings.clear()
    async with get_engine().begin() as connection:
        await connection.run_sync(_run, "upgrade")
    assert not migration_warnings.records
    async with get_engine().connect() as connection:
        upgraded = await connection.run_sync(_recipe_lines)
        assert await connection.run_sync(_farm_state) == before
    for code in REWRITTEN:
        assert upgraded[code] == _canonical(PLAN[code]), code
    assert upgraded["MAINTENANCE_75_25"] == maintenance

    recipes = await _recipes(client, headers)
    assert recipes["FATTENING_50_50"]["ca_p_ratio"] == 2.2
    # The old ready-mix on hand still feeds the pen.
    fed_again = await dispense(
        client, headers, bucket="MALE_KIDS", recipe_code="FATTENING_50_50", qty_kg=30.0
    )
    assert fed_again.status_code == 201, fed_again.text
    # The next batch cannot be mixed until the legacy repair and a purchase.
    refused = await _mix(client, headers, "FATTENING_50_50", 40.0)
    assert refused.status_code == 400, refused.text
    assert LIMESTONE in refused.json()["detail"] and NH4CL in refused.json()["detail"]

    async with get_engine().connect() as connection:
        before_down = await connection.run_sync(_farm_state)
    async with get_engine().begin() as connection:
        await connection.run_sync(_run, "downgrade")
    assert not migration_warnings.records
    async with get_engine().connect() as connection:
        downgraded = await connection.run_sync(_recipe_lines)
        assert await connection.run_sync(_farm_state) == before_down
    for code in REWRITTEN:
        assert downgraded[code] == _canonical(OLD[code]), code
    assert downgraded["MAINTENANCE_75_25"] == maintenance
    assert (await _recipes(client, headers))["FATTENING_50_50"]["ca_p_ratio"] == 0.86


async def test_migration_skips_near_misses_and_foreign_recipes_both_ways(
    client: httpx.AsyncClient, migration_warnings: pytest.LogCaptureFixture
) -> None:
    """Rows not in the precise old (or, going down, new) seeded state are
    left exactly as they are, with a warning naming the recipe: a line off
    by one millionth of a kg, an extra groundnut-haulm line, a farm-made
    recipe the migration does not know, and a recipe that is missing."""
    await owner_with_farm(client)
    near_miss = [
        (ingredient, 4.800001 if ingredient == "Maize DDGS" else kg, category)
        for ingredient, kg, category in OLD["LACTATING_60_40"]
    ]
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(
                text(
                    "INSERT INTO feed_recipes (code, name, description) "
                    "VALUES ('LOCAL_MIX', 'Local mix', NULL)"
                )
            )
            await connection.run_sync(_set_lines_historically, "LOCAL_MIX", OLD["FATTENING_50_50"])
            await connection.run_sync(
                _set_lines_historically, "FATTENING_50_50", OLD["FATTENING_50_50"]
            )
            await connection.run_sync(_set_lines_historically, "LACTATING_60_40", near_miss)
            await connection.run_sync(_set_lines_historically, "FLUSH_70_30", OLD["FLUSH_70_30"])
            await connection.execute(
                text(
                    "DELETE FROM feed_recipe_lines WHERE recipe_id = "
                    "(SELECT id FROM feed_recipes WHERE code = 'CREEP')"
                )
            )
            await connection.execute(text("DELETE FROM feed_recipes WHERE code = 'CREEP'"))
            before = await connection.run_sync(_recipe_lines)

            migration_warnings.clear()
            await connection.run_sync(_run, "upgrade")
            up = await connection.run_sync(_recipe_lines)
            assert up["FATTENING_50_50"] == _canonical(PLAN["FATTENING_50_50"])
            assert up["FLUSH_70_30"] == _canonical(PLAN["FLUSH_70_30"])
            assert up["LACTATING_60_40"] == before["LACTATING_60_40"]
            assert up["LOCAL_MIX"] == before["LOCAL_MIX"]
            assert up["MAINTENANCE_75_25"] == before["MAINTENANCE_75_25"]
            assert "CREEP" not in up
            messages = [record.getMessage() for record in migration_warnings.records]
            assert len(messages) == 1 and "LACTATING_60_40" in messages[0], messages

            # Going down: FLUSH gained a groundnut-haulm line after the
            # upgrade, so only FATTENING returns to the old seed.
            haulms_flush = [
                (ingredient, 41.0 if ingredient == GREEN else kg, category)
                for ingredient, kg, category in PLAN["FLUSH_70_30"]
            ] + [("Groundnut haulms", 1.0, DRY)]
            await connection.run_sync(_set_lines_historically, "FLUSH_70_30", haulms_flush)
            migration_warnings.clear()
            await connection.run_sync(_run, "downgrade")
            down = await connection.run_sync(_recipe_lines)
            assert down["FATTENING_50_50"] == _canonical(OLD["FATTENING_50_50"])
            assert down["FLUSH_70_30"] == _canonical(haulms_flush)
            assert down["LACTATING_60_40"] == before["LACTATING_60_40"]
            assert down["LOCAL_MIX"] == before["LOCAL_MIX"]
            messages = sorted(record.getMessage() for record in migration_warnings.records)
            assert len(messages) == 2, messages
            assert any("FLUSH_70_30" in m for m in messages)
            assert any("LACTATING_60_40" in m for m in messages)
        finally:
            await transaction.rollback()


async def test_migration_writes_exact_numeric_lines_and_repeats_cleanly(
    client: httpx.AsyncClient, migration_warnings: pytest.LogCaptureFixture
) -> None:
    """Each rewritten recipe totals exactly 100.000000 kg in the database
    (mixing refuses anything else), and up / up / down / down / up is the
    same as a single up."""
    await owner_with_farm(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            for code in REWRITTEN:
                await connection.run_sync(_set_lines_historically, code, OLD[code])
            await connection.run_sync(_run, "upgrade")
            once = await connection.run_sync(_recipe_lines)
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_recipe_lines) == once
            await connection.run_sync(_run, "downgrade")
            await connection.run_sync(_run, "downgrade")
            assert {
                code: lines
                for code, lines in (await connection.run_sync(_recipe_lines)).items()
                if code in REWRITTEN
            } == {code: _canonical(OLD[code]) for code in REWRITTEN}
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_recipe_lines) == once
            totals = await connection.execute(
                text(
                    "SELECT r.code, sum(l.kg_per_100kg)::text, count(*) FROM feed_recipes r "
                    "JOIN feed_recipe_lines l ON l.recipe_id = r.id GROUP BY r.code"
                )
            )
            by_code = {code: (total, count) for code, total, count in totals}
            for code in REWRITTEN:
                assert by_code[code] == ("100.000000", len(PLAN[code])), code
            assert not migration_warnings.records
        finally:
            await transaction.rollback()


@pytest.mark.parametrize("weight_kg", [None, 12.0, 20.0, 28.0])
async def test_live_finisher_line_doses_the_acidifier_inside_the_merck_band(
    client: httpx.AsyncClient, weight_kg: float | None
) -> None:
    """Through the real plan: a weighed male kid past day 90 gets 200-350 mg
    ammonium chloride per kg body weight a day from its FATTENING ration;
    an unweighed one gets the 0.85 kg default, which doses the 17 kg
    reference kid at 250 mg/kg."""
    headers = await owner_with_farm(client)
    await make_animal(
        client, headers, "MK-DOSE", sex="M", bucket="MALE_KIDS", dob_days=150, weight_kg=weight_kg
    )
    line = next(
        line
        for line in json_objects((await get_plan(client, headers))["lines"])
        if line["bucket"] == "MALE_KIDS"
    )
    assert line["recipe_code"] == "FATTENING_50_50"
    body_weight = F(17) if weight_kg is None else F(str(weight_kg))
    if weight_kg is None:
        assert line["kg_per_head"] == 0.85
    nh4cl_kg = F(str(line["kg_per_head"])) * _kg(PLAN["FATTENING_50_50"], NH4CL) / 100
    mg_per_kg = nh4cl_kg * 10**6 / body_weight
    assert 200 <= mg_per_kg <= 350, (weight_kg, line["kg_per_head"], float(mg_per_kg))
