"""feeding-fu-04-port, independent tester round 1: spec item 8.

The acidifier name matcher drops every Unicode format character (category
Cf) after NFKC and before the case fold. Beyond the implementer's cases:

- a property sweep: a Cf character inserted at ANY position of ANY seeded
  ingredient name never changes the matcher's verdict (ammonium chloride
  stays an acidifier, nothing else becomes one);
- Cf characters the other files do not try (tag characters, invisible
  operators, the deprecated format controls, the annotation terminator),
  together with NFKC folds (full-width letters, a subscript 4);
- formula look-alikes that only touch the formula once a Cf is dropped
  (NH4ClO3, NH4Cl2, ammonium chlorate);
- the neighbours through the API: a correction OUT of a doe pen into Male
  kids with the hidden acidifier is not refused, and cancelling an
  acknowledged doe-pen entry needs no acknowledgement.

Invisible characters are written as escapes, never as literal characters.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text

from app.db import get_sessionmaker
from app.models import FeedingRecord
from app.models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    is_urinary_acidifier_ingredient,
    recipe_has_urinary_acidifier,
)
from app.seed import FEED_RECIPES
from app.services.feeding import ACIDIFIER_FOR_DOES_DETAIL

from .conftest import owner_with_farm
from .test_feeding_extended import dispense, mix_ready

SOFT_HYPHEN = "\u00ad"
ZERO_WIDTH_SPACE = "\u200b"
LEFT_TO_RIGHT_MARK = "\u200e"
INVISIBLE_TIMES = "\u2062"
INVISIBLE_PLUS = "\u2064"
INHIBIT_SYMMETRIC_SWAPPING = "\u206a"
NOMINAL_DIGIT_SHAPES = "\u206f"
ANNOTATION_TERMINATOR = "\ufffb"
BYTE_ORDER_MARK = "\ufeff"
LANGUAGE_TAG = "\U000e0001"
TAG_SPACE = "\U000e0020"
TAG_LATIN_A = "\U000e0041"

SWEEP_CHARACTERS = (SOFT_HYPHEN, ZERO_WIDTH_SPACE, LEFT_TO_RIGHT_MARK, BYTE_ORDER_MARK, TAG_SPACE)

SEEDED_INGREDIENTS = sorted(
    {line[0] for _code, _name, _desc, lines in FEED_RECIPES for line in lines}
)
SEEDED_LINES = {code: list(lines) for code, _name, _desc, lines in FEED_RECIPES}


def test_every_character_named_here_is_a_format_character() -> None:
    """The cases below test what they claim: each is category Cf."""
    for char in (
        SOFT_HYPHEN,
        ZERO_WIDTH_SPACE,
        LEFT_TO_RIGHT_MARK,
        INVISIBLE_TIMES,
        INVISIBLE_PLUS,
        INHIBIT_SYMMETRIC_SWAPPING,
        NOMINAL_DIGIT_SHAPES,
        ANNOTATION_TERMINATOR,
        BYTE_ORDER_MARK,
        LANGUAGE_TAG,
        TAG_SPACE,
        TAG_LATIN_A,
    ):
        assert unicodedata.category(char) == "Cf", f"U+{ord(char):04X}"


@pytest.mark.parametrize("ingredient", SEEDED_INGREDIENTS)
@pytest.mark.parametrize("hidden", SWEEP_CHARACTERS, ids=lambda c: f"U+{ord(c):04X}")
def test_a_format_character_anywhere_in_a_seeded_name_never_changes_its_verdict(
    ingredient: str, hidden: str
) -> None:
    """Property: for every seeded ingredient, a Cf character inserted at any
    position (before the first letter, inside a word, between words, after
    the last) gives the same verdict as the clean name."""
    expected = is_urinary_acidifier_ingredient(ingredient)
    assert expected is (ingredient == AMMONIUM_CHLORIDE_INGREDIENT)
    for position in range(len(ingredient) + 1):
        spelled = ingredient[:position] + hidden + ingredient[position:]
        assert is_urinary_acidifier_ingredient(spelled) is expected, repr(spelled)


@pytest.mark.parametrize(
    "ingredient",
    [
        f"Ammo{INVISIBLE_TIMES}nium chloride",
        f"Ammonium{INVISIBLE_PLUS}chloride",
        f"Ammonium chl{INHIBIT_SYMMETRIC_SWAPPING}oride",
        f"Ammonium chloride{NOMINAL_DIGIT_SHAPES} (feed grade)",
        f"Ammonium chlo{ANNOTATION_TERMINATOR}ride",
        # A tag sequence (an emoji-flag style suffix) glued to a word.
        f"Ammo{LANGUAGE_TAG}{TAG_LATIN_A}nium chloride",
        f"Ammonium{TAG_SPACE}chloride",
        # NFKC folds and the strip together: full-width letters, a subscript
        # 4 and a soft hyphen in the formula.
        f"\uff2e\uff28\u2084{SOFT_HYPHEN}\uff23\uff4c",
        f"N{ZERO_WIDTH_SPACE}H4{INVISIBLE_TIMES}Cl",
        f"NH4{INVISIBLE_TIMES}Cl",
        f"Ammonium chlorid{SOFT_HYPHEN}e",
    ],
)
def test_other_format_characters_do_not_hide_ammonium_chloride(ingredient: str) -> None:
    assert is_urinary_acidifier_ingredient(ingredient)
    assert recipe_has_urinary_acidifier(["Crushed maize", ingredient])


@pytest.mark.parametrize(
    "ingredient",
    [
        # Dropping the Cf joins the formula, but to another compound.
        f"NH4{ZERO_WIDTH_SPACE}ClO3",
        f"NH4{SOFT_HYPHEN}Cl2",
        f"Ammonium{ZERO_WIDTH_SPACE}chlorate",
        f"Ammonium chlo{SOFT_HYPHEN}rite",
        # The formula's letters spread over two words with only Cf between
        # the halves of another word.
        f"Calcium chlo{SOFT_HYPHEN}ride",
        f"{TAG_SPACE}{LANGUAGE_TAG}",
        f"Salt{INVISIBLE_PLUS}",
    ],
)
def test_format_characters_never_make_a_look_alike_an_acidifier(ingredient: str) -> None:
    assert not is_urinary_acidifier_ingredient(ingredient)


# ---------------------------------------------------------------------------
# Through the API: the neighbours of the refusal
# ---------------------------------------------------------------------------
async def _hide_acidifier_in_creep(spelling: str) -> None:
    creep = list(SEEDED_LINES["CREEP"])
    first_ingredient, first_kg, first_category = creep[0]
    creep[0] = (first_ingredient, first_kg - 0.5, first_category)
    creep.append((spelling, 0.5, "CONCENTRATE"))
    async with get_sessionmaker()() as db:
        recipe_id = (
            await db.execute(text("SELECT id FROM feed_recipes WHERE code = 'CREEP'"))
        ).scalar_one()
        await db.execute(
            text("DELETE FROM feed_recipe_lines WHERE recipe_id = :id"), {"id": recipe_id}
        )
        for ingredient, kg, category in creep:
            await db.execute(
                text(
                    "INSERT INTO feed_recipe_lines (recipe_id, ingredient, kg_per_100kg, category)"
                    " VALUES (:id, :ingredient, :kg, :category)"
                ),
                {"id": recipe_id, "ingredient": ingredient, "kg": kg, "category": category},
            )
        await db.commit()


async def _rows() -> list[tuple[int, str, float, bool]]:
    async with get_sessionmaker()() as db:
        rows = (await db.execute(select(FeedingRecord).order_by(FeedingRecord.id))).scalars()
        return [(row.id, row.bucket, float(row.qty_kg), row.voided_at is not None) for row in rows]


async def test_a_doe_pen_entry_corrected_into_male_kids_is_not_refused(
    client: httpx.AsyncClient,
) -> None:
    """The acknowledged doe-pen entry is corrected to the male kids' pen (it
    was really fed there): the replacement's pen decides, so no
    acknowledgement is asked and the correction saves once."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "CREEP", batch_kg=20.0)
    await _hide_acidifier_in_creep(f"Ammo{INVISIBLE_TIMES}nium chloride (feed grade)")

    refused = await dispense(client, headers, bucket="RECOVERY", recipe_code="CREEP", qty_kg=1.0)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL

    original = await dispense(
        client,
        headers,
        bucket="RECOVERY",
        recipe_code="CREEP",
        qty_kg=1.0,
        acidifier_acknowledged=True,
    )
    assert original.status_code == 201, original.text
    original_id = int(original.json()["id"])

    corrected = await client.post(
        f"/api/feeding/records/{original_id}/void",
        json={
            "reason": "Wrong pen",
            "replacement": {
                "bucket": "MALE_KIDS",
                "shift": "MORNING",
                "recipe_code": "CREEP",
                "qty_kg": 1.0,
            },
        },
        headers=headers,
    )
    assert corrected.status_code == 200, corrected.text
    rows = await _rows()
    assert [(bucket, qty, voided) for _id, bucket, qty, voided in rows] == [
        ("RECOVERY", 1.0, True),
        ("MALE_KIDS", 1.0, False),
    ]


async def test_cancelling_a_hidden_acidifier_doe_entry_needs_no_acknowledgement(
    client: httpx.AsyncClient,
) -> None:
    """Undo / 'only cancel it' sends no replacement: nothing new reaches a
    doe, so the hidden acidifier is not refused and the entry is cancelled
    once (a second cancel is the already-cancelled 409)."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "CREEP", batch_kg=20.0)
    await _hide_acidifier_in_creep(f"NH4{ZERO_WIDTH_SPACE}Cl")

    original = await dispense(
        client,
        headers,
        bucket="PREGNANCY_LATE",
        recipe_code="CREEP",
        qty_kg=2.0,
        acidifier_acknowledged=True,
    )
    assert original.status_code == 201, original.text
    original_id = int(original.json()["id"])

    cancelled = await client.post(
        f"/api/feeding/records/{original_id}/void",
        json={"reason": "Entered by mistake"},
        headers=headers,
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["replacement"] is None
    assert await _rows() == [(original_id, "PREGNANCY_LATE", 2.0, True)]

    again = await client.post(
        f"/api/feeding/records/{original_id}/void",
        json={"reason": "Entered by mistake"},
        headers=headers,
    )
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == "This feeding entry was already cancelled"
    assert await _rows() == [(original_id, "PREGNANCY_LATE", 2.0, True)]


def test_this_file_spells_invisible_characters_as_escapes() -> None:
    source = Path(__file__).read_text(encoding="utf-8")
    hidden = sorted({f"U+{ord(char):04X}" for char in source if unicodedata.category(char) == "Cf"})
    assert hidden == []
