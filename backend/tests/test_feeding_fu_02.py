"""feeding-fu-02: latent guards left from the feeding follow-ups.

1. GET /api/feeding/recipes rounded a recipe's Ca:P half up to two decimals,
   so a true 1.995-1.999 was served as 2.0 and the recipes page (which can
   only floor what it receives) showed "Ca:P 2:1" against the 2:1 floor of
   the male finisher. The API now truncates to 0.01 (never rounds up).
2. The urinary-acidifier check folded only case and whitespace, so a recipe
   line spelled "Ammonium-chloride", "ammonium_chloride (feed grade)" or
   "NH4Cl" was not an acidifier: no doe-pen warning and no 422 for a doe
   bucket. Punctuation now folds to spaces and the formula is accepted.
3. The plan's seeded per-head default is indexed directly: every bucket has
   one, so a missing bucket is a loud error instead of a silent 1.2 kg.
"""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from app.api import feeding as feeding_api
from app.db import get_sessionmaker
from app.models import Bucket, FeedRecipe, FeedRecipeLine
from app.models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    GOAT_BUCKET_KG_PER_HEAD,
    LIMESTONE_INGREDIENT,
    RecipeMinerals,
    is_urinary_acidifier_ingredient,
    recipe_has_urinary_acidifier,
    recipe_minerals,
)
from app.seed import FEED_RECIPES
from app.services.feeding import ACIDIFIER_FOR_DOES_DETAIL

from .conftest import owner_with_farm
from .test_feeding_extended import dispense, mix_ready
from .test_feeding_followups import _rewrite_recipe
from .type_helpers import JsonObject, json_objects


async def _recipes(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, JsonObject]:
    resp = await client.get("/api/feeding/recipes", headers=headers)
    assert resp.status_code == 200, resp.text
    return {recipe["code"]: recipe for recipe in json_objects(resp.json()["recipes"])}


# ---------------------------------------------------------------------------
# 1. Ca:P is never rounded up on the API
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("true_ratio", "served"),
    [
        ("1.996", 1.99),
        ("1.999", 1.99),
        ("1.995", 1.99),
        ("1.9949", 1.99),
        ("2", 2.0),
        ("2.0099", 2.0),
        ("2.2031753", 2.2),
        ("1.2174237", 1.21),
    ],
)
async def test_the_ca_p_ratio_is_truncated_to_two_decimals_never_rounded_up(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    true_ratio: str,
    served: float,
) -> None:
    headers = await owner_with_farm(client)

    def fixed_ratio(lines: object) -> RecipeMinerals:
        ratio = Decimal(true_ratio)
        return RecipeMinerals(ca_pct=ratio, p_pct=Decimal(1), cp_pct=Decimal(10), ca_p_ratio=ratio)

    monkeypatch.setattr(feeding_api, "recipe_minerals", fixed_ratio)
    recipes = await _recipes(client, headers)
    assert {code: recipe["ca_p_ratio"] for code, recipe in recipes.items()} == {
        code: served for code, _name, _description, _lines in FEED_RECIPES
    }


async def test_a_recipe_just_under_two_to_one_is_not_served_as_two_to_one(
    client: httpx.AsyncClient,
) -> None:
    """A real recipe (no stub): maize 69.5 + limestone 1 + salt 29.5 is
    1.9972:1 by the book values. Half-up served it as 2.0, which the page
    shows as "Ca:P 2:1" — the male finisher's floor, which it is not."""
    headers = await owner_with_farm(client)
    lines = [("Crushed maize", 69.5), (LIMESTONE_INGREDIENT, 1.0), ("Salt", 29.5)]
    minerals = recipe_minerals(lines)
    assert minerals is not None
    assert Decimal("1.995") < minerals.ca_p_ratio < Decimal("2")
    async with get_sessionmaker()() as db:
        recipe = FeedRecipe(code="NEAR_TWO", name="Near two", description=None)
        recipe.lines = [
            FeedRecipeLine(ingredient=ingredient, kg_per_100kg=kg, category="CONCENTRATE")
            for ingredient, kg in lines
        ]
        db.add(recipe)
        await db.commit()
    served = (await _recipes(client, headers))["NEAR_TWO"]
    assert served["ca_p_ratio"] == 1.99
    # Dry matter and salt keep their half-up rounding.
    assert served["salt_pct"] == 29.5


# ---------------------------------------------------------------------------
# 2. Spelling drift of ammonium chloride is still an acidifier
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ingredient",
    [
        AMMONIUM_CHLORIDE_INGREDIENT,
        "Ammonium chloride",
        "ammonium  Chloride",
        "AMMONIUM CHLORIDE",
        "Ammonium chloride (technical)",
        "Ammonium-chloride",
        "ammonium-chloride, feed grade",
        "ammonium_chloride (feed grade)",
        "Ammonium.chloride",
        "Ammonium\tchloride",
        "Ammoniumchloride",
        "NH4Cl",
        "nh4cl",
        "NH4 Cl",
        "NH4-Cl (feed grade)",
        "NH₄Cl",
        "Feed-grade NH4Cl",
    ],
)
def test_every_spelling_of_ammonium_chloride_is_a_urinary_acidifier(ingredient: str) -> None:
    assert is_urinary_acidifier_ingredient(ingredient)
    assert recipe_has_urinary_acidifier(["Crushed maize", ingredient, "Salt"])


@pytest.mark.parametrize(
    "ingredient",
    [
        "Ammonium sulphate",
        "Salt",
        "Sodium chloride",
        "Potassium chloride",
        LIMESTONE_INGREDIENT,
        "Mineral mix",
        "Crushed maize",
        "",
        "   ",
        "---",
    ],
)
def test_other_ingredients_are_not_urinary_acidifiers(ingredient: str) -> None:
    assert not is_urinary_acidifier_ingredient(ingredient)


@pytest.mark.parametrize(
    "spelling", ["NH4Cl", "Ammonium-chloride", "ammonium_chloride (feed grade)"]
)
async def test_a_doe_bucket_dispense_of_a_drifted_spelling_needs_the_acknowledgement(
    client: httpx.AsyncClient, spelling: str
) -> None:
    """The failure scenario: the lactating mix configured with the acidifier
    under another spelling was recorded for late-pregnant does with no
    warning. Now the catalog flags it and the API refuses it without the
    acknowledgement."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "LACTATING_60_40", batch_kg=50.0)
    lines = {code: lines for code, _n, _d, lines in FEED_RECIPES}
    lactating = list(lines["LACTATING_60_40"])
    lactating[2] = (lactating[2][0], lactating[2][1] - 0.5, lactating[2][2])
    lactating.append((spelling, 0.5, "CONCENTRATE"))
    await _rewrite_recipe("LACTATING_60_40", lactating)

    assert (await _recipes(client, headers))["LACTATING_60_40"]["urinary_acidifier"] is True
    refused = await dispense(
        client, headers, bucket="PREGNANCY_LATE", recipe_code="LACTATING_60_40", qty_kg=1.0
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    acknowledged = await dispense(
        client,
        headers,
        bucket="PREGNANCY_LATE",
        recipe_code="LACTATING_60_40",
        qty_kg=1.0,
        acidifier_acknowledged=True,
    )
    assert acknowledged.status_code == 201, acknowledged.text


# ---------------------------------------------------------------------------
# 3. Every bucket has a seeded default, so the direct index never fails
# ---------------------------------------------------------------------------
def test_every_bucket_has_a_seeded_per_head_default() -> None:
    assert set(GOAT_BUCKET_KG_PER_HEAD) == {bucket.value for bucket in Bucket}
    assert all(kg > 0 for kg in GOAT_BUCKET_KG_PER_HEAD.values())
