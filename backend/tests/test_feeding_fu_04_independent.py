"""feeding-fu-04, independent verification (tester round 1).

Item 8 end to end: a recipe line whose ammonium chloride carries an
invisible format character (Unicode category Cf) is flagged in the recipe
catalog and refused for a doe bucket without the acknowledgement, through
the API, not only in the pure matcher. More Cf characters than the
implementer's set (bidi marks, the Mongolian vowel separator, an
interlinear annotation anchor, a full-width name), and names that must stay
unflagged.

Item 4's copy ("No animal 60 days or older has been weighed here yet") is
tied to the plan's real boundary: a weighed 59-day kid leaves its line
unweighed, a weighed 60-day kid weighs it.

Invisible characters are written as escapes, never as literal characters.
"""

from __future__ import annotations

import unicodedata
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text

from app.db import get_sessionmaker
from app.models import FeedingRecord, WeightRecord
from app.models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    is_urinary_acidifier_ingredient,
    recipe_has_urinary_acidifier,
)
from app.models.species import GOAT_PROFILE
from app.seed import FEED_RECIPES
from app.services.feeding import ACIDIFIER_FOR_DOES_DETAIL
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import _orm_animal, dispense, get_plan, mix_ready
from .type_helpers import JsonObject, json_objects

SEEDED_LINES = {code: list(lines) for code, _name, _desc, lines in FEED_RECIPES}

SOFT_HYPHEN = "\u00ad"
ZERO_WIDTH_SPACE = "\u200b"
ZERO_WIDTH_JOINER = "\u200d"
LEFT_TO_RIGHT_MARK = "\u200e"
RIGHT_TO_LEFT_MARK = "\u200f"
LEFT_TO_RIGHT_EMBEDDING = "\u202a"
POP_DIRECTIONAL_FORMATTING = "\u202c"
WORD_JOINER = "\u2060"
FUNCTION_APPLICATION = "\u2061"
INVISIBLE_SEPARATOR = "\u2063"
MONGOLIAN_VOWEL_SEPARATOR = "\u180e"
ARABIC_LETTER_MARK = "\u061c"
INTERLINEAR_ANNOTATION_ANCHOR = "\ufff9"
BYTE_ORDER_MARK = "\ufeff"


# ---------------------------------------------------------------------------
# Pure matcher: more Cf characters, and the fold order (NFKC, then Cf)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ingredient",
    [
        f"Ammo{LEFT_TO_RIGHT_MARK}nium chloride",
        f"Ammonium chlo{RIGHT_TO_LEFT_MARK}ride (feed grade)",
        f"{LEFT_TO_RIGHT_EMBEDDING}Ammonium chloride{POP_DIRECTIONAL_FORMATTING}",
        f"Ammonium{FUNCTION_APPLICATION}chloride",
        f"Ammo{INVISIBLE_SEPARATOR}nium chloride",
        f"Ammo{MONGOLIAN_VOWEL_SEPARATOR}nium chloride",
        f"Ammonium chl{ARABIC_LETTER_MARK}oride",
        f"Ammonium chl{INTERLINEAR_ANNOTATION_ANCHOR}oride",
        # Several in one word, and at both ends.
        f"{BYTE_ORDER_MARK}A{SOFT_HYPHEN}m{ZERO_WIDTH_SPACE}m{ZERO_WIDTH_JOINER}onium "
        f"chlo{SOFT_HYPHEN}ride{WORD_JOINER}",
        # Full-width letters (NFKC folds them) with a soft hyphen inside.
        f"\uff21\uff4d\uff4d\uff4f{SOFT_HYPHEN}\uff4e\uff49\uff55\uff4d "
        "\uff43\uff48\uff4c\uff4f\uff52\uff49\uff44\uff45",
        # The formula with a subscript 4 and a zero-width joiner inside it.
        f"NH{ZERO_WIDTH_JOINER}\u2084Cl",
        f"N{SOFT_HYPHEN}H4 Cl",
        # The seeded name with a soft hyphen at every syllable break.
        "Am\u00admo\u00adni\u00adum chlo\u00adride (feed grade)",
    ],
)
def test_more_format_characters_do_not_hide_ammonium_chloride(ingredient: str) -> None:
    assert is_urinary_acidifier_ingredient(ingredient)


@pytest.mark.parametrize(
    "ingredient",
    [
        f"Ammonium{SOFT_HYPHEN} sulphate",
        f"Mono{ZERO_WIDTH_SPACE}ammonium phosphate",
        f"Sodium chlo{SOFT_HYPHEN}ride",
        f"Calcium{LEFT_TO_RIGHT_MARK} chloride",
        f"Ammo{SOFT_HYPHEN}nia solution",
        f"NH4{ZERO_WIDTH_JOINER}NO3",
        f"Mineral mixture{BYTE_ORDER_MARK}",
        "",
    ],
)
def test_format_characters_flag_nothing_that_is_not_ammonium_chloride(ingredient: str) -> None:
    assert not is_urinary_acidifier_ingredient(ingredient)


def test_every_seeded_recipe_keeps_its_flag() -> None:
    """The strip changes nothing for the names the farm actually has."""
    flagged = sorted(
        code
        for code, lines in SEEDED_LINES.items()
        if recipe_has_urinary_acidifier(line[0] for line in lines)
    )
    assert flagged == ["FATTENING_50_50"]
    assert is_urinary_acidifier_ingredient(AMMONIUM_CHLORIDE_INGREDIENT)


# ---------------------------------------------------------------------------
# End to end: the catalog flag and the dispense refusal
# ---------------------------------------------------------------------------
async def _rewrite_recipe(code: str, lines: list[tuple[str, float, str]]) -> None:
    async with get_sessionmaker()() as db:
        recipe_id = (
            await db.execute(text("SELECT id FROM feed_recipes WHERE code = :code"), {"code": code})
        ).scalar_one()
        await db.execute(
            text("DELETE FROM feed_recipe_lines WHERE recipe_id = :id"), {"id": recipe_id}
        )
        for ingredient, kg, category in lines:
            await db.execute(
                text(
                    "INSERT INTO feed_recipe_lines (recipe_id, ingredient, kg_per_100kg, category)"
                    " VALUES (:id, :ingredient, :kg, :category)"
                ),
                {"id": recipe_id, "ingredient": ingredient, "kg": kg, "category": category},
            )
        await db.commit()


async def _feeding_rows() -> list[tuple[str, str | None, float]]:
    async with get_sessionmaker()() as db:
        rows = (await db.execute(select(FeedingRecord).order_by(FeedingRecord.id))).scalars()
        return [(row.bucket, row.recipe_code, float(row.qty_kg)) for row in rows]


async def _flags(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, object]:
    response = await client.get("/api/feeding/recipes", headers=headers)
    assert response.status_code == 200, response.text
    return {
        str(recipe["code"]): recipe["urinary_acidifier"]
        for recipe in json_objects(response.json()["recipes"])
    }


@pytest.mark.parametrize(
    ("spelling", "bucket"),
    [
        (f"Ammo{SOFT_HYPHEN}nium chloride (feed grade)", "RECOVERY"),
        (f"{BYTE_ORDER_MARK}NH{ZERO_WIDTH_SPACE}4Cl", "PREGNANCY_LATE"),
        (f"Ammonium{WORD_JOINER}chloride", "BREEDING"),
        (f"Ammo{LEFT_TO_RIGHT_MARK}nium chloride", "DELIVERY"),
    ],
)
async def test_a_creep_line_with_a_hidden_format_character_is_flagged_and_refused_for_does(
    client: httpx.AsyncClient, spelling: str, bucket: str
) -> None:
    """Before the fix the line read as "ammo nium chloride": no catalog flag,
    no refusal, so the kids' creep laced with the acidifier went to does
    without a word. Now the catalog flags it, the doe bucket is refused
    without the acknowledgement (nothing is written), and the acknowledged
    entry records once."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "CREEP", batch_kg=20.0)
    creep = list(SEEDED_LINES["CREEP"])
    first_ingredient, first_kg, first_category = creep[0]
    creep[0] = (first_ingredient, first_kg - 0.5, first_category)
    creep.append((spelling, 0.5, "CONCENTRATE"))
    await _rewrite_recipe("CREEP", creep)

    flags = await _flags(client, headers)
    assert flags["CREEP"] is True
    assert flags["LACTATING_60_40"] is False

    refused = await dispense(client, headers, bucket=bucket, recipe_code="CREEP", qty_kg=1.0)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    assert await _feeding_rows() == []

    recorded = await dispense(
        client,
        headers,
        bucket=bucket,
        recipe_code="CREEP",
        qty_kg=1.0,
        acidifier_acknowledged=True,
    )
    assert recorded.status_code == 201, recorded.text
    assert await _feeding_rows() == [(bucket, "CREEP", 1.0)]


async def test_the_hidden_acidifier_is_not_refused_for_male_kids(
    client: httpx.AsyncClient,
) -> None:
    """The male finisher's own pen never needs the acknowledgement: the
    strip widens the doe guard, not the set of buckets it applies to."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "CREEP", batch_kg=20.0)
    creep = list(SEEDED_LINES["CREEP"])
    creep.append((f"Ammo{SOFT_HYPHEN}nium chloride (feed grade)", 0.5, "CONCENTRATE"))
    await _rewrite_recipe("CREEP", creep)

    recorded = await dispense(client, headers, bucket="MALE_KIDS", recipe_code="CREEP", qty_kg=1.0)
    assert recorded.status_code == 201, recorded.text
    assert await _feeding_rows() == [("MALE_KIDS", "CREEP", 1.0)]


async def test_a_look_alike_with_a_hidden_character_stays_unflagged(
    client: httpx.AsyncClient,
) -> None:
    """Sodium chloride with a soft hyphen is salt: no flag, no refusal."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "CREEP", batch_kg=20.0)
    creep = list(SEEDED_LINES["CREEP"])
    creep.append((f"Sodium chlo{SOFT_HYPHEN}ride", 0.5, "CONCENTRATE"))
    await _rewrite_recipe("CREEP", creep)

    assert (await _flags(client, headers))["CREEP"] is False
    recorded = await dispense(client, headers, bucket="RECOVERY", recipe_code="CREEP", qty_kg=1.0)
    assert recorded.status_code == 201, recorded.text


# ---------------------------------------------------------------------------
# Item 4: the boundary the status copy names
# ---------------------------------------------------------------------------
def _lines(plan: JsonObject, bucket: str) -> list[JsonObject]:
    return [line for line in json_objects(plan["lines"]) if line["bucket"] == bucket]


@pytest.mark.parametrize(
    ("age_days", "weighed"),
    [
        (GOAT_PROFILE.weaning_days - 5, False),
        (GOAT_PROFILE.weaning_days - 1, False),
        (GOAT_PROFILE.weaning_days, True),
        (GOAT_PROFILE.weaning_days + 1, True),
    ],
)
async def test_a_kid_weighed_in_male_kids_weighs_its_line_only_from_60_days(
    client: httpx.AsyncClient, age_days: int, weighed: bool
) -> None:
    """The copy says 'No animal 60 days or older has been weighed here yet':
    a weighed male kid moved early into Male kids leaves every line there
    unweighed below 60 days and weighs it from 60 days."""
    assert GOAT_PROFILE.weaning_days == 60
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        kid = _orm_animal(farm_id, f"MK-{age_days}", sex="M", bucket="MALE_KIDS", dob_days=age_days)
        db.add(kid)
        await db.commit()
        db.add(
            WeightRecord(
                farm_id=farm_id, animal_id=kid.id, date=today() - timedelta(days=1), weight_kg=11.5
            )
        )
        await db.commit()

    lines = _lines(await get_plan(client, headers), "MALE_KIDS")
    assert sum(int(str(line["heads"])) for line in lines) == 1
    means = [line["mean_weight_kg"] for line in lines]
    if weighed:
        assert means == [pytest.approx(11.5)]
    else:
        assert means == [None]


# ---------------------------------------------------------------------------
# Round 2: the correction path, and the docstring precondition
# ---------------------------------------------------------------------------
async def _voided_ids() -> list[int]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(FeedingRecord.id)
                .where(FeedingRecord.voided_at.is_not(None))
                .order_by(FeedingRecord.id)
            )
        ).scalars()
        return list(rows)


@pytest.mark.parametrize(
    "spelling",
    [
        f"Ammo{SOFT_HYPHEN}nium chloride (feed grade)",
        f"NH{ZERO_WIDTH_JOINER}4Cl",
    ],
)
async def test_a_correction_into_a_doe_pen_is_refused_for_the_hidden_acidifier(
    client: httpx.AsyncClient, spelling: str
) -> None:
    """Correct (void + replacement) is the other way a ration reaches a pen:
    a male-kid entry corrected to Recovery with the Cf-hidden acidifier creep
    is refused without the acknowledgement and leaves the entry as it was;
    the acknowledged correction cancels it and records the replacement."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "CREEP", batch_kg=20.0)
    creep = list(SEEDED_LINES["CREEP"])
    creep.append((spelling, 0.5, "CONCENTRATE"))
    await _rewrite_recipe("CREEP", creep)

    original = await dispense(client, headers, bucket="MALE_KIDS", recipe_code="CREEP", qty_kg=1.0)
    assert original.status_code == 201, original.text
    original_id = int(original.json()["id"])
    replacement: dict[str, object] = {
        "bucket": "RECOVERY",
        "shift": "MORNING",
        "recipe_code": "CREEP",
        "qty_kg": 1.0,
    }

    refused = await client.post(
        f"/api/feeding/records/{original_id}/void",
        json={"reason": "Wrong pen", "replacement": replacement},
        headers=headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    assert await _voided_ids() == []
    assert await _feeding_rows() == [("MALE_KIDS", "CREEP", 1.0)]

    corrected = await client.post(
        f"/api/feeding/records/{original_id}/void",
        json={
            "reason": "Wrong pen",
            "replacement": replacement | {"acidifier_acknowledged": True},
        },
        headers=headers,
    )
    assert corrected.status_code == 200, corrected.text
    assert await _voided_ids() == [original_id]
    assert await _feeding_rows() == [("MALE_KIDS", "CREEP", 1.0), ("RECOVERY", "CREEP", 1.0)]


def test_the_matcher_states_the_fixed_ingredient_list_precondition() -> None:
    """Spec item 8: a future recipe editor must pick the acidifier from a
    fixed list, never take it as typed text. The docstring says so."""
    doc = " ".join((is_urinary_acidifier_ingredient.__doc__ or "").split())
    assert "fixed ingredient list" in doc
    assert "AMMONIUM_CHLORIDE_INGREDIENT" in doc
    assert "category Cf" in doc


def test_this_file_spells_invisible_characters_as_escapes() -> None:
    """Every invisible character above is an escape: no character of this
    file's source is a Unicode format character (category Cf)."""
    source = Path(__file__).read_text(encoding="utf-8")
    hidden = sorted({f"U+{ord(char):04X}" for char in source if unicodedata.category(char) == "Cf"})
    assert hidden == []
