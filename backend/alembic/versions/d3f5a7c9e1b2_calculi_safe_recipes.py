"""urinary-stone-safe, salted feed recipes (limestone, salt, ammonium chloride)

Revision ID: d3f5a7c9e1b2
Revises: c5e7a9b1d3f4
Create Date: 2026-11-25 00:00:00.000000+00:00

Every intact male kid eats LACTATING_60_40 from day 61 to 90 and
FATTENING_50_50 from day 91 to sale. Both were built on maize, DDGS, mustard
cake and rice bran (DORB) with no limestone, salt or urine acidifier, for a
book-value calcium:phosphorus of about 0.9:1 against the 2:1 or more that
prevents phosphatic urinary stones; FLUSH_70_30 and CREEP had no salt
either. app/seed.py now seeds the reformulated recipes (the additives replace
concentrate kg for kg, so each recipe still totals 100 kg with the same
roughage:concentrate split and dry matter):

- FATTENING_50_50: maize 17.5 -> 23, DDGS 10 -> 5, soya DOC 7.5 -> 10, DORB
  removed, + limestone 1.5, salt 1.0, ammonium chloride 0.5 (males only).
- LACTATING_60_40: DORB 4 -> 2, + limestone 1.0, salt 1.0 (no ammonium
  chloride: late-pregnant and nursing does eat it).
- FLUSH_70_30: DORB 5.1 -> 3.6, + limestone 0.5, salt 1.0.
- CREEP: maize 60 -> 59, DDGS 9 -> 8, + limestone 1.5, salt 0.5.

seed_reference_data inserts ON CONFLICT DO NOTHING, so already-seeded
databases need this explicit data migration. Each recipe is rewritten all or
nothing, and only while its current lines are EXACTLY the old seeded set
(ingredient, kg per 100 kg and category, as a multiset); a hand-tuned recipe
is skipped with a logged warning. A database whose reference data was never
seeded has no recipe rows and is left alone (the seed inserts the new
recipes). MAINTENANCE_75_25 is not touched.

The downgrade applies the inverse guard: only a recipe still exactly at the
new seeded set goes back to the old one.

Farm inventory rows for the two new ingredients are not created here: the
post-readiness legacy repair (app.seed.repair_legacy_farms_batch) adds them
at 0 kg. Ready-mixed finished stock keeps its old formula and can still be
dispensed; feeding records are history and are not touched.
"""

import logging
from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa

from alembic import op

revision: str = "d3f5a7c9e1b2"
down_revision: str | Sequence[str] | None = "c5e7a9b1d3f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
_GREEN = "Super Napier green fodder"
_STOVER = "Dry jowar stover"
_LIMESTONE = "Limestone (feed-grade calcite)"
_AMMONIUM_CHLORIDE = "Ammonium chloride (feed grade)"
_WET = "ROUGHAGE_WET"
_DRY = "ROUGHAGE_DRY"
_CONC = "CONCENTRATE"

Line = tuple[str, str, str]  # (ingredient, kg per 100 kg, category)

OLD_LINES: dict[str, tuple[Line, ...]] = {
    "FATTENING_50_50": (
        (_GREEN, "30", _WET),
        (_STOVER, "20", _DRY),
        ("Crushed maize", "17.5", _CONC),
        ("Maize DDGS", "10", _CONC),
        ("Soya DOC", "7.5", _CONC),
        ("Mustard DOC", "7.5", _CONC),
        ("DORB", "6", _CONC),
        ("Mineral mix", "1.5", _CONC),
    ),
    "LACTATING_60_40": (
        (_GREEN, "36", _WET),
        (_STOVER, "24", _DRY),
        ("Crushed maize", "14", _CONC),
        ("Maize DDGS", "4.8", _CONC),
        ("Soya DOC", "6", _CONC),
        ("Mustard DOC", "10", _CONC),
        ("DORB", "4", _CONC),
        ("Mineral mix", "1.2", _CONC),
    ),
    "FLUSH_70_30": (
        (_GREEN, "42", _WET),
        (_STOVER, "28", _DRY),
        ("Crushed maize", "10.5", _CONC),
        ("Maize DDGS", "4.5", _CONC),
        ("Soya DOC", "4.5", _CONC),
        ("Mustard DOC", "4.5", _CONC),
        ("DORB", "5.1", _CONC),
        ("Mineral mix", "0.9", _CONC),
    ),
    "CREEP": (
        ("Crushed maize", "60", _CONC),
        ("Soya DOC", "30", _CONC),
        ("Maize DDGS", "9", _CONC),
        ("Mineral mix", "1", _CONC),
    ),
}

NEW_LINES: dict[str, tuple[Line, ...]] = {
    "FATTENING_50_50": (
        (_GREEN, "30", _WET),
        (_STOVER, "20", _DRY),
        ("Crushed maize", "23", _CONC),
        ("Maize DDGS", "5", _CONC),
        ("Soya DOC", "10", _CONC),
        ("Mustard DOC", "7.5", _CONC),
        ("Mineral mix", "1.5", _CONC),
        (_LIMESTONE, "1.5", _CONC),
        ("Salt", "1", _CONC),
        (_AMMONIUM_CHLORIDE, "0.5", _CONC),
    ),
    "LACTATING_60_40": (
        (_GREEN, "36", _WET),
        (_STOVER, "24", _DRY),
        ("Crushed maize", "14", _CONC),
        ("Maize DDGS", "4.8", _CONC),
        ("Soya DOC", "6", _CONC),
        ("Mustard DOC", "10", _CONC),
        ("DORB", "2", _CONC),
        ("Mineral mix", "1.2", _CONC),
        (_LIMESTONE, "1", _CONC),
        ("Salt", "1", _CONC),
    ),
    "FLUSH_70_30": (
        (_GREEN, "42", _WET),
        (_STOVER, "28", _DRY),
        ("Crushed maize", "10.5", _CONC),
        ("Maize DDGS", "4.5", _CONC),
        ("Soya DOC", "4.5", _CONC),
        ("Mustard DOC", "4.5", _CONC),
        ("DORB", "3.6", _CONC),
        ("Mineral mix", "0.9", _CONC),
        (_LIMESTONE, "0.5", _CONC),
        ("Salt", "1", _CONC),
    ),
    "CREEP": (
        ("Crushed maize", "59", _CONC),
        ("Soya DOC", "30", _CONC),
        ("Maize DDGS", "8", _CONC),
        ("Mineral mix", "1", _CONC),
        (_LIMESTONE, "1.5", _CONC),
        ("Salt", "0.5", _CONC),
    ),
}

_RECIPE_ID = sa.text("SELECT id FROM feed_recipes WHERE code = :code FOR UPDATE")
_RECIPE_LINES = sa.text(
    "SELECT ingredient, kg_per_100kg, category FROM feed_recipe_lines WHERE recipe_id = :recipe_id"
)
_DELETE_LINES = sa.text("DELETE FROM feed_recipe_lines WHERE recipe_id = :recipe_id")
_INSERT_LINE = sa.text(
    "INSERT INTO feed_recipe_lines (recipe_id, ingredient, kg_per_100kg, category) "
    "VALUES (:recipe_id, :ingredient, CAST(:kg AS numeric), :category)"
)


def _multiset(lines: Sequence[tuple[str, object, str]]) -> list[tuple[str, Decimal, str]]:
    """Order-free identity of a line set. Decimal compares numerically, so
    numeric(15, 6) 17.500000 equals the literal 17.5; duplicates count."""
    return sorted((ingredient, Decimal(str(kg)), category) for ingredient, kg, category in lines)


def _rewrite(
    expected: dict[str, tuple[Line, ...]], target: dict[str, tuple[Line, ...]], direction: str
) -> None:
    bind = op.get_bind()
    for code in sorted(expected):
        recipe_id = bind.execute(_RECIPE_ID, {"code": code}).scalar_one_or_none()
        if recipe_id is None:
            continue  # reference data never seeded: the seed brings the new recipe
        current = _multiset(
            [tuple(row) for row in bind.execute(_RECIPE_LINES, {"recipe_id": recipe_id})]
        )
        if current == _multiset(target[code]):
            continue  # already there: a fresh install, or a re-run
        if current != _multiset(expected[code]):
            logger.warning(
                "feed recipe %s skipped on %s: its lines are not the seeded set "
                "(hand-tuned?); reformulate it by hand",
                code,
                direction,
            )
            continue
        bind.execute(_DELETE_LINES, {"recipe_id": recipe_id})
        for ingredient, kg, category in target[code]:
            bind.execute(
                _INSERT_LINE,
                {"recipe_id": recipe_id, "ingredient": ingredient, "kg": kg, "category": category},
            )


def upgrade() -> None:
    _rewrite(OLD_LINES, NEW_LINES, "upgrade")


def downgrade() -> None:
    _rewrite(NEW_LINES, OLD_LINES, "downgrade")
