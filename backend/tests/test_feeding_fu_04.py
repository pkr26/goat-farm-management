"""feeding-fu-04 (item 8): the acidifier name matcher ignores invisible
format characters.

``is_urinary_acidifier_ingredient`` folded case, punctuation and whitespace,
but an invisible Unicode format character (category Cf: a soft hyphen pasted
from a supplier's PDF, a zero-width space or joiner from a phone keyboard, a
byte-order mark at the start of a spreadsheet cell) folded to a word break:
"Ammo<soft hyphen>nium chloride (feed grade)" read as "ammo nium chloride"
and was not an acidifier, so a doe bucket got no warning and no 422. The
matcher now drops every Cf character before folding.

Invisible characters are written as escapes, never as literal characters
(a reviewer cannot see a literal one, and an editor may drop it).
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from app.models.feed_rules import (
    is_urinary_acidifier_ingredient,
    recipe_has_urinary_acidifier,
)

SOFT_HYPHEN = "\u00ad"
ZERO_WIDTH_SPACE = "\u200b"
ZERO_WIDTH_NON_JOINER = "\u200c"
ZERO_WIDTH_JOINER = "\u200d"
WORD_JOINER = "\u2060"
BYTE_ORDER_MARK = "\ufeff"


@pytest.mark.parametrize(
    "ingredient",
    [
        # The spec's case: a soft hyphen inside "Ammonium" (U+00AD, invisible
        # unless the word breaks at the end of a line).
        f"Ammo{SOFT_HYPHEN}nium chloride (feed grade)",
        f"Ammonium chlo{SOFT_HYPHEN}ride",
        f"Ammonium{SOFT_HYPHEN} chloride",
        f"Ammo{ZERO_WIDTH_SPACE}nium chloride",
        f"Ammonium chl{ZERO_WIDTH_NON_JOINER}oride",
        f"Ammonium chl{ZERO_WIDTH_JOINER}oride",
        f"Ammonium{WORD_JOINER}chloride",
        f"{BYTE_ORDER_MARK}Ammonium chloride",
        f"NH{ZERO_WIDTH_SPACE}4Cl",
        f"NH4{SOFT_HYPHEN}Cl (feed grade)",
    ],
)
def test_an_invisible_format_character_does_not_hide_ammonium_chloride(ingredient: str) -> None:
    assert is_urinary_acidifier_ingredient(ingredient)
    assert recipe_has_urinary_acidifier(["Crushed maize", ingredient, "Salt"])


@pytest.mark.parametrize(
    "ingredient",
    [
        f"Ammo{SOFT_HYPHEN}nium sulphate",
        f"Sodium{ZERO_WIDTH_SPACE} chloride",
        f"Potassium chlo{SOFT_HYPHEN}ride",
        SOFT_HYPHEN,
        f"{ZERO_WIDTH_SPACE}{BYTE_ORDER_MARK}",
        # Dropping a format character never joins two names into the formula
        # unless they spell it: "NH4" then "ClO4" stays a perchlorate.
        f"NH4{ZERO_WIDTH_SPACE}ClO4",
    ],
)
def test_stripping_format_characters_matches_nothing_new(ingredient: str) -> None:
    assert not is_urinary_acidifier_ingredient(ingredient)


def test_this_file_spells_invisible_characters_as_escapes() -> None:
    """Every invisible character above is an escape: no character of this
    file's source is a Unicode format character (category Cf)."""
    source = Path(__file__).read_text(encoding="utf-8")
    hidden = sorted({f"U+{ord(char):04X}" for char in source if unicodedata.category(char) == "Cf"})
    assert hidden == []
