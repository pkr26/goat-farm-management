"""Recipe minerals on the API and the two new additives on the farm (feeding-03).

GET /api/feeding/recipes now reports each recipe's dry matter (the same DM
the feeding plan sizes rations on), its book-value Ca:P and its salt, so a
manager can see that the male finisher is urinary-stone safe. The new
limestone and ammonium chloride rows reach an existing farm through the
legacy repair at 0 kg, and mixing a recipe that needs them refuses with a
shortage message until they are bought.
"""

import httpx
import pytest
from sqlalchemy import delete, select

from app.db import get_sessionmaker
from app.models import FeedInventory, FeedRecipe, FeedRecipeLine
from app.models.feed_rules import AMMONIUM_CHLORIDE_INGREDIENT, LIMESTONE_INGREDIENT
from app.seed import repair_legacy_data_batch

from .conftest import owner_with_farm
from .test_feeding_extended import (
    add_stock,
    get_inventory,
    get_plan,
    inv_item,
    make_animal,
    stock_all,
)
from .type_helpers import JsonObject, json_objects

NEW_ADDITIVES = (LIMESTONE_INGREDIENT, AMMONIUM_CHLORIDE_INGREDIENT)


async def _recipes(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, JsonObject]:
    resp = await client.get("/api/feeding/recipes", headers=headers)
    assert resp.status_code == 200, resp.text
    return {recipe["code"]: recipe for recipe in json_objects(resp.json()["recipes"])}


async def test_recipes_report_dry_matter_ca_p_and_salt(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    recipes = await _recipes(client, headers)
    # DM is the feeding plan's own figure (category DM: 30 x 0.25 + 20 x 0.88
    # + 50 x 0.90 = 70.1 kg per 100 kg), unchanged by the reformulation.
    assert {code: recipe["dm_pct"] for code, recipe in recipes.items()} == {
        "FATTENING_50_50": 70.1,
        "LACTATING_60_40": 66.12,
        "MAINTENANCE_75_25": 60.15,
        "FLUSH_70_30": 62.14,
        "CREEP": 90.0,
    }
    assert {code: recipe["salt_pct"] for code, recipe in recipes.items()} == {
        "FATTENING_50_50": 1.0,
        "LACTATING_60_40": 1.0,
        "MAINTENANCE_75_25": 1.0,
        "FLUSH_70_30": 1.0,
        "CREEP": 0.5,
    }
    ca_p = {code: recipe["ca_p_ratio"] for code, recipe in recipes.items()}
    assert ca_p["FATTENING_50_50"] >= 2.0
    for code in ("LACTATING_60_40", "FLUSH_70_30", "CREEP"):
        assert ca_p[code] >= 1.5, code
    assert all(isinstance(value, float) for value in ca_p.values())


async def test_unknown_ingredient_leaves_ca_p_unknown_not_guessed(
    client: httpx.AsyncClient,
) -> None:
    """A hand-made global recipe with an ingredient that has no book value
    still reports DM and salt, but no Ca:P (never a figure that ignores a
    line)."""
    headers = await owner_with_farm(client)
    async with get_sessionmaker()() as db:
        recipe = FeedRecipe(code="LOCAL_MIX", name="Local mix", description=None)
        recipe.lines = [
            FeedRecipeLine(ingredient="Crushed maize", kg_per_100kg=59.0, category="CONCENTRATE"),
            FeedRecipeLine(
                ingredient="Cotton seed cake", kg_per_100kg=40.0, category="CONCENTRATE"
            ),
            FeedRecipeLine(ingredient="Salt", kg_per_100kg=1.0, category="CONCENTRATE"),
        ]
        db.add(recipe)
        await db.commit()
    local = (await _recipes(client, headers))["LOCAL_MIX"]
    assert local["dm_pct"] == 90.0
    assert local["salt_pct"] == 1.0
    assert local["ca_p_ratio"] is None


async def test_mix_response_carries_the_recipe_minerals(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    await stock_all(client, headers, 100.0)
    resp = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": "FATTENING_50_50", "batch_kg": 10.0},
        headers=headers | {"Idempotency-Key": "feeding-03-mix-minerals"},
    )
    assert resp.status_code == 200, resp.text
    listed = (await _recipes(client, headers))["FATTENING_50_50"]
    body = resp.json()
    for field in ("dm_pct", "ca_p_ratio", "salt_pct"):
        assert body[field] == listed[field], field


async def test_existing_farm_gets_the_additives_and_cannot_mix_without_them(
    client: httpx.AsyncClient,
) -> None:
    """A farm created before this release has no limestone or ammonium
    chloride rows. The legacy repair adds both at 0 kg (no alert level —
    feeding-05 — and no price), keeping every existing balance; mixing the finisher then
    refuses, naming both, until they are bought."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await stock_all(client, headers, 100.0)
    async with get_sessionmaker()() as db:
        await db.execute(
            delete(FeedInventory).where(
                FeedInventory.farm_id == farm_id, FeedInventory.ingredient.in_(NEW_ADDITIVES)
            )
        )
        await db.commit()
    assert not {item["ingredient"] for item in await get_inventory(client, headers)} & set(
        NEW_ADDITIVES
    )

    async with get_sessionmaker()() as db:
        await repair_legacy_data_batch(db, farm_batch_size=10, task_batch_size=10)
        await db.commit()
    async with get_sessionmaker()() as db:
        rows = {
            row.ingredient: row
            for row in (
                await db.execute(select(FeedInventory).where(FeedInventory.farm_id == farm_id))
            ).scalars()
        }
    for ingredient in NEW_ADDITIVES:
        assert rows[ingredient].category == "CONCENTRATE"
        assert rows[ingredient].qty_on_hand == 0.0
        assert rows[ingredient].reorder_level is None
        assert rows[ingredient].last_purchase_price_per_kg is None
    assert rows["Crushed maize"].qty_on_hand == 100.0  # existing balances kept

    refused = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": "FATTENING_50_50", "batch_kg": 100.0},
        headers=headers,
    )
    assert refused.status_code == 400, refused.text
    detail = refused.json()["detail"]
    assert f"{LIMESTONE_INGREDIENT}: need 1.500 kg, have 0.000 kg" in detail
    assert f"{AMMONIUM_CHLORIDE_INGREDIENT}: need 0.500 kg, have 0.000 kg" in detail
    assert (await inv_item(client, headers, "Crushed maize"))["qty_on_hand"] == 100.0

    for ingredient in NEW_ADDITIVES:
        item = await inv_item(client, headers, ingredient)
        bought = await add_stock(client, headers, item["id"], 5.0)
        assert bought.status_code == 200, bought.text
    mixed = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": "FATTENING_50_50", "batch_kg": 100.0},
        headers=headers,
    )
    assert mixed.status_code == 200, mixed.text
    assert (await inv_item(client, headers, LIMESTONE_INGREDIENT))["qty_on_hand"] == 3.5
    assert (await inv_item(client, headers, AMMONIUM_CHLORIDE_INGREDIENT))["qty_on_hand"] == 4.5
    assert (await inv_item(client, headers, "Salt"))["qty_on_hand"] == 99.0
    assert (await inv_item(client, headers, "DORB"))["qty_on_hand"] == 100.0  # no DORB now


@pytest.mark.parametrize(
    ("dob_days", "recipe"), [(80, "LACTATING_60_40"), (120, "FATTENING_50_50")]
)
async def test_male_kid_plan_amount_is_unchanged_by_the_reformulation(
    client: httpx.AsyncClient, dob_days: int, recipe: str
) -> None:
    """The additives replace concentrate kg for kg, so every recipe keeps its
    roughage:concentrate split and dry matter: the unweighed male kid's
    ration (0.85 kg of the finisher, 0.90 kg of the 60:40 at equal DM) is
    exactly what feeding-01 planned."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "MK-03", sex="M", bucket="MALE_KIDS", dob_days=dob_days)
    line = next(
        line for line in (await get_plan(client, headers))["lines"] if line["bucket"] == "MALE_KIDS"
    )
    assert line["recipe_code"] == recipe
    assert line["kg_per_head"] == (0.85 if recipe == "FATTENING_50_50" else 0.9)
    assert line["recipe_dm_pct"] == (70.1 if recipe == "FATTENING_50_50" else 66.12)
