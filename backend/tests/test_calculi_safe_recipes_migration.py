"""The urinary-stone-safe recipe migration (feeding-03) is guarded per recipe.

It rewrites each of FATTENING_50_50, LACTATING_60_40, FLUSH_70_30 and CREEP
only while that recipe's lines are still exactly the old seeded set, all or
nothing; a hand-tuned recipe is skipped with a logged notice. The downgrade
applies the inverse guard. MAINTENANCE_75_25 is never touched.
"""

from __future__ import annotations

import logging
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, text

from app.db import get_engine
from app.seed import FEED_RECIPES
from tests.conftest import owner_with_farm

MIGRATION_FILE = "d3f5a7c9e1b2_calculi_safe_recipes.py"
Lines = list[tuple[str, float, str]]

GREEN = "Super Napier green fodder"
STOVER = "Dry jowar stover"
WET, DRY, CONC = "ROUGHAGE_WET", "ROUGHAGE_DRY", "CONCENTRATE"

OLD: dict[str, Lines] = {
    "FATTENING_50_50": [
        (GREEN, 30.0, WET),
        (STOVER, 20.0, DRY),
        ("Crushed maize", 17.5, CONC),
        ("Maize DDGS", 10.0, CONC),
        ("Soya DOC", 7.5, CONC),
        ("Mustard DOC", 7.5, CONC),
        ("DORB", 6.0, CONC),
        ("Mineral mix", 1.5, CONC),
    ],
    "LACTATING_60_40": [
        (GREEN, 36.0, WET),
        (STOVER, 24.0, DRY),
        ("Crushed maize", 14.0, CONC),
        ("Maize DDGS", 4.8, CONC),
        ("Soya DOC", 6.0, CONC),
        ("Mustard DOC", 10.0, CONC),
        ("DORB", 4.0, CONC),
        ("Mineral mix", 1.2, CONC),
    ],
    "FLUSH_70_30": [
        (GREEN, 42.0, WET),
        (STOVER, 28.0, DRY),
        ("Crushed maize", 10.5, CONC),
        ("Maize DDGS", 4.5, CONC),
        ("Soya DOC", 4.5, CONC),
        ("Mustard DOC", 4.5, CONC),
        ("DORB", 5.1, CONC),
        ("Mineral mix", 0.9, CONC),
    ],
    "CREEP": [
        ("Crushed maize", 60.0, CONC),
        ("Soya DOC", 30.0, CONC),
        ("Maize DDGS", 9.0, CONC),
        ("Mineral mix", 1.0, CONC),
    ],
}
SEEDED: dict[str, Lines] = {
    code: [(ingredient, float(kg), category) for ingredient, kg, category in lines]
    for code, _name, _description, lines in FEED_RECIPES
}
NEW = {code: SEEDED[code] for code in OLD}


def _canonical(lines: Lines) -> list[tuple[str, float, str]]:
    return sorted((ingredient, float(kg), category) for ingredient, kg, category in lines)


def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic/versions" / MIGRATION_FILE
    spec = spec_from_file_location("calculi_safe_recipes", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _recipes(connection: Connection) -> dict[str, list[tuple[str, float, str]]]:
    rows = connection.execute(
        text(
            "SELECT r.code, l.ingredient, l.kg_per_100kg, l.category "
            "FROM feed_recipes r JOIN feed_recipe_lines l ON l.recipe_id = r.id"
        )
    )
    recipes: dict[str, Lines] = {}
    for code, ingredient, kg, category in rows:
        recipes.setdefault(code, []).append((ingredient, float(kg), category))
    return {code: _canonical(lines) for code, lines in recipes.items()}


def _set_lines(connection: Connection, code: str, lines: Lines) -> None:
    recipe_id = connection.execute(
        text("SELECT id FROM feed_recipes WHERE code = :code"), {"code": code}
    ).scalar_one()
    connection.execute(
        text("DELETE FROM feed_recipe_lines WHERE recipe_id = :id"), {"id": recipe_id}
    )
    for ingredient, kg, category in lines:
        connection.execute(
            text(
                "INSERT INTO feed_recipe_lines (recipe_id, ingredient, kg_per_100kg, category) "
                "VALUES (:id, :ingredient, :kg, :category)"
            ),
            {"id": recipe_id, "ingredient": ingredient, "kg": kg, "category": category},
        )


def test_new_line_sets_are_the_seeded_recipes() -> None:
    """The migration's target is exactly what a fresh install seeds, and the
    old sets differ from it in every rewritten recipe."""
    path = Path(__file__).parents[1] / "alembic/versions" / MIGRATION_FILE
    spec = spec_from_file_location("calculi_safe_recipes_constants", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert set(migration.OLD_LINES) == set(migration.NEW_LINES) == set(OLD)
    for code in OLD:
        assert _canonical(
            [(i, float(kg), c) for i, kg, c in migration.NEW_LINES[code]]
        ) == _canonical(NEW[code])
        assert _canonical(
            [(i, float(kg), c) for i, kg, c in migration.OLD_LINES[code]]
        ) == _canonical(OLD[code])
        assert _canonical(OLD[code]) != _canonical(NEW[code])


async def test_recipe_migration_is_guarded_per_recipe_and_reversible(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    await owner_with_farm(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            seeded = await connection.run_sync(_recipes)
            maintenance = seeded["MAINTENANCE_75_25"]
            # A fresh install already seeds the new recipes: a no-op upgrade.
            assert {code: seeded[code] for code in OLD} == {
                code: _canonical(lines) for code, lines in NEW.items()
            }
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_recipes) == seeded

            # An already-deployed database: three recipes at the old seed,
            # FLUSH hand-tuned (DORB 5.1 -> 5.0, mineral 0.9 -> 1.0).
            for code in ("FATTENING_50_50", "LACTATING_60_40", "CREEP"):
                await connection.run_sync(_set_lines, code, OLD[code])
            tuned_flush = [
                (ingredient, {"DORB": 5.0, "Mineral mix": 1.0}.get(ingredient, kg), category)
                for ingredient, kg, category in OLD["FLUSH_70_30"]
            ]
            await connection.run_sync(_set_lines, "FLUSH_70_30", tuned_flush)

            caplog.clear()
            with caplog.at_level(logging.WARNING):
                await connection.run_sync(_migration, "upgrade")
            after = await connection.run_sync(_recipes)
            assert after["FATTENING_50_50"] == _canonical(NEW["FATTENING_50_50"])
            assert after["LACTATING_60_40"] == _canonical(NEW["LACTATING_60_40"])
            assert after["CREEP"] == _canonical(NEW["CREEP"])
            assert after["FLUSH_70_30"] == _canonical(tuned_flush)
            assert after["MAINTENANCE_75_25"] == maintenance
            skipped = [r.getMessage() for r in caplog.records if "FLUSH_70_30" in r.getMessage()]
            assert len(skipped) == 1 and "skipped" in skipped[0]
            assert not [r for r in caplog.records if "FATTENING_50_50" in r.getMessage()]

            # Re-running is idempotent.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_recipes) == after

            # Downgrade restores the old seed under the inverse guard: CREEP,
            # retuned after the upgrade, is left alone, as is the tuned FLUSH.
            tuned_creep = [
                (ingredient, {"Crushed maize": 58.9, "Salt": 0.6}.get(ingredient, kg), category)
                for ingredient, kg, category in NEW["CREEP"]
            ]
            await connection.run_sync(_set_lines, "CREEP", tuned_creep)
            await connection.run_sync(_migration, "downgrade")
            down = await connection.run_sync(_recipes)
            assert down["FATTENING_50_50"] == _canonical(OLD["FATTENING_50_50"])
            assert down["LACTATING_60_40"] == _canonical(OLD["LACTATING_60_40"])
            assert down["CREEP"] == _canonical(tuned_creep)
            assert down["FLUSH_70_30"] == _canonical(tuned_flush)
            assert down["MAINTENANCE_75_25"] == maintenance

            # And the round trip comes back up.
            await connection.run_sync(_migration, "upgrade")
            up = await connection.run_sync(_recipes)
            assert up["FATTENING_50_50"] == _canonical(NEW["FATTENING_50_50"])
            assert up["LACTATING_60_40"] == _canonical(NEW["LACTATING_60_40"])
            assert up["CREEP"] == _canonical(tuned_creep)
            assert up["FLUSH_70_30"] == _canonical(tuned_flush)
        finally:
            await transaction.rollback()


async def test_recipe_migration_skips_partial_and_duplicate_line_sets(
    client: httpx.AsyncClient,
) -> None:
    """All or nothing: an old set with one extra (duplicated) line, a line
    missing, or a line under another category is not the seeded set and is
    never rewritten piecemeal."""
    await owner_with_farm(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            duplicated = [*OLD["FATTENING_50_50"], ("DORB", 6.0, CONC)]
            missing = OLD["LACTATING_60_40"][:-1]
            # Same ingredients and kg, one line filed under another category.
            recategorised = [
                (ingredient, kg, DRY if ingredient == "Mineral mix" else category)
                for ingredient, kg, category in OLD["CREEP"]
            ]
            await connection.run_sync(_set_lines, "FATTENING_50_50", duplicated)
            await connection.run_sync(_set_lines, "LACTATING_60_40", missing)
            await connection.run_sync(_set_lines, "CREEP", recategorised)
            await connection.run_sync(_migration, "upgrade")
            after = await connection.run_sync(_recipes)
            assert after["FATTENING_50_50"] == _canonical(duplicated)
            assert after["LACTATING_60_40"] == _canonical(missing)
            assert after["CREEP"] == _canonical(recategorised)
        finally:
            await transaction.rollback()


async def test_recipe_migration_is_a_no_op_on_an_unseeded_database(
    client: httpx.AsyncClient,
) -> None:
    """Migrations run before the reference seed on a new install: with no
    recipe rows there is nothing to rewrite and nothing to insert."""
    await owner_with_farm(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(text("DELETE FROM feed_recipe_lines"))
            await connection.execute(text("DELETE FROM feed_recipes"))
            await connection.run_sync(_migration, "upgrade")
            await connection.run_sync(_migration, "downgrade")
            count = await connection.execute(text("SELECT count(*) FROM feed_recipe_lines"))
            assert count.scalar_one() == 0
        finally:
            await transaction.rollback()
