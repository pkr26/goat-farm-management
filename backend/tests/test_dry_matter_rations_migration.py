"""The dry-matter ration migration rewrites only rows still at the old seed."""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, text

from app.db import get_engine
from app.models.feed_rules import GOAT_BUCKET_KG_PER_HEAD
from tests.conftest import owner_with_farm

OLD_SEEDED_KG = {
    "QUARANTINE": 1.1,
    "FOUNDATION": 1.2,
    "BREEDING": 1.2,
    "PREGNANCY_EARLY": 1.2,
    "PREGNANCY_LATE": 1.4,
    "DELIVERY": 1.5,
    "RECOVERY": 1.5,
    "RESTING": 1.2,
    "MALE_KIDS": 1.0,
    "FEMALE_KIDS": 1.0,
}
NEW_SEEDED_KG = {
    "QUARANTINE": 1.25,
    "FOUNDATION": 1.05,
    "BREEDING": 1.5,
    "PREGNANCY_EARLY": 1.6,
    "PREGNANCY_LATE": 1.8,
    "DELIVERY": 1.85,
    "RECOVERY": 1.9,
    "RESTING": 1.5,
    "MALE_KIDS": 0.85,
    "FEMALE_KIDS": 0.75,
}


def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic/versions/a2d4f6b8c0e1_dry_matter_bucket_rations.py"
    spec = spec_from_file_location("dry_matter_bucket_rations", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _rates(connection: Connection) -> dict[str, float]:
    rows = connection.execute(text("SELECT code, daily_kg_per_head FROM bucket_definitions"))
    return {code: float(kg) for code, kg in rows}


def test_new_values_are_the_feed_rules_defaults() -> None:
    assert NEW_SEEDED_KG == GOAT_BUCKET_KG_PER_HEAD


async def test_dry_matter_migration_is_guarded_and_reversible(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            # A freshly seeded database already carries the new rates: the
            # upgrade is a no-op there and must not disturb them.
            assert await connection.run_sync(_rates) == NEW_SEEDED_KG
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_rates) == NEW_SEEDED_KG

            # An already-deployed database: every row at its old seeded value,
            # except one deliberately hand-tuned global rate, plus a farm
            # override that this migration must leave to feeding-02.
            for code, kg in OLD_SEEDED_KG.items():
                await connection.execute(
                    text("UPDATE bucket_definitions SET daily_kg_per_head = :kg WHERE code = :c"),
                    {"kg": kg, "c": code},
                )
            await connection.execute(
                text(
                    "UPDATE bucket_definitions SET daily_kg_per_head = 1.3 WHERE code = 'BREEDING'"
                )
            )
            await connection.execute(
                text(
                    "INSERT INTO bucket_feed_settings (farm_id, bucket, daily_kg_per_head) "
                    "VALUES (:farm_id, 'RECOVERY', 0.25)"
                ),
                {"farm_id": farm_id},
            )

            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_rates) == NEW_SEEDED_KG | {"BREEDING": 1.3}
            override = (
                await connection.execute(
                    text("SELECT daily_kg_per_head FROM bucket_feed_settings WHERE farm_id = :f"),
                    {"f": farm_id},
                )
            ).scalar_one()
            assert float(override) == 0.25

            # Re-running is idempotent.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_rates) == NEW_SEEDED_KG | {"BREEDING": 1.3}

            # Downgrade restores the old rates under the inverse guard: a row
            # retuned after the upgrade (FEMALE_KIDS 0.8) is left alone.
            await connection.execute(
                text(
                    "UPDATE bucket_definitions SET daily_kg_per_head = 0.8 "
                    "WHERE code = 'FEMALE_KIDS'"
                )
            )
            await connection.run_sync(_migration, "downgrade")
            assert await connection.run_sync(_rates) == OLD_SEEDED_KG | {
                "BREEDING": 1.3,
                "FEMALE_KIDS": 0.8,
            }

            # And the round trip comes back up.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_rates) == NEW_SEEDED_KG | {
                "BREEDING": 1.3,
                "FEMALE_KIDS": 0.8,
            }
        finally:
            await transaction.rollback()
