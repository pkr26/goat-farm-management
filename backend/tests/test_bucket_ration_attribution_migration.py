"""Migration c5e7a9b1d3f4: bucket ration attribution, history, legacy archive.

Every pre-existing bucket_feed_settings row was saved through the per-line
Edit dialog (creep allowances, the buck line's supplemented amount, weighed
pre-fills) under the old meaning, where a setting only fed unweighed lines.
Under the new meaning (a fixed amount for every adult line) a creep-derived
0.25 kg Recovery value would starve lactating does outright, so the upgrade
archives every row into bucket_feed_setting_history as LEGACY_RESET and
deletes it. The downgrade restores the archived values the farm has not
acted on since, then drops the new table and columns.
"""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, inspect, text

from app.db import get_engine
from tests.conftest import owner_with_farm

MIGRATION = "c5e7a9b1d3f4_bucket_ration_attribution.py"


def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("bucket_ration_attribution", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _settings(connection: Connection) -> dict[tuple[int, str], float]:
    rows = connection.execute(
        text("SELECT farm_id, bucket, daily_kg_per_head FROM bucket_feed_settings")
    )
    return {(farm_id, bucket): float(kg) for farm_id, bucket, kg in rows}


def _history(connection: Connection) -> list[tuple[Any, ...]]:
    rows = connection.execute(
        text(
            "SELECT farm_id, bucket, previous_kg, new_kg, reason, changed_by_id "
            "FROM bucket_feed_setting_history ORDER BY farm_id, bucket, id"
        )
    )
    return [
        (
            farm_id,
            bucket,
            None if previous is None else float(previous),
            None if new is None else float(new),
            reason,
            actor,
        )
        for farm_id, bucket, previous, new, reason, actor in rows
    ]


def _schema(connection: Connection) -> tuple[set[str], set[str], set[str]]:
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    columns = {column["name"] for column in inspector.get_columns("bucket_feed_settings")}
    triggers = {
        row[0]
        for row in connection.execute(
            text(
                "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN "
                "('bucket_feed_settings'::regclass)"
            )
        )
    }
    return tables, columns, triggers


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return int(me.json()["id"])


async def test_legacy_overrides_are_archived_and_restored(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="mig-a@farm.in", farm_name="A")
    owner_b = await owner_with_farm(client, email="mig-b@farm.in", farm_name="B")
    farm_a = int(owner_a["X-Farm-Id"])
    farm_b = int(owner_b["X-Farm-Id"])
    owner_a_id = await _user_id(client, owner_a)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            # Back to the pre-revision schema: no attribution, no history.
            await connection.run_sync(_migration, "downgrade")
            tables, columns, triggers = await connection.run_sync(_schema)
            assert "bucket_feed_setting_history" not in tables
            assert {"updated_by_id", "updated_at"}.isdisjoint(columns)
            assert not any("farm_actor" in name for name in triggers)

            # A deployed database: settings saved through the per-line Edit —
            # a creep-derived Recovery value, the buck line's supplemented
            # amount, and an ordinary one on another farm.
            legacy = {
                (farm_a, "RECOVERY"): 0.25,
                (farm_a, "BREEDING"): 2.0,
                (farm_b, "FOUNDATION"): 1.2,
            }
            for (farm_id, bucket), kg in legacy.items():
                await connection.execute(
                    text(
                        "INSERT INTO bucket_feed_settings (farm_id, bucket, daily_kg_per_head) "
                        "VALUES (:farm_id, :bucket, :kg)"
                    ),
                    {"farm_id": farm_id, "bucket": bucket, "kg": kg},
                )

            await connection.run_sync(_migration, "upgrade")
            tables, columns, triggers = await connection.run_sync(_schema)
            assert "bucket_feed_setting_history" in tables
            assert {"updated_by_id", "updated_at"} <= columns
            assert {
                "trg_bucket_feed_settings_farm_actor_insert",
                "trg_bucket_feed_settings_farm_actor_update",
            } <= triggers
            # Every override is archived exactly, unattributed, and cleared.
            assert await connection.run_sync(_settings) == {}
            assert await connection.run_sync(_history) == [
                (farm_a, "BREEDING", 2.0, None, "LEGACY_RESET", None),
                (farm_a, "RECOVERY", 0.25, None, "LEGACY_RESET", None),
                (farm_b, "FOUNDATION", 1.2, None, "LEGACY_RESET", None),
            ]

            # After the release the farms act: A deliberately fixes BREEDING
            # at 1.6 kg; B fixes FOUNDATION and then resets it to automatic.
            await connection.execute(
                text(
                    "INSERT INTO bucket_feed_settings "
                    "(farm_id, bucket, daily_kg_per_head, updated_by_id) "
                    "VALUES (:farm_id, 'BREEDING', 1.6, :actor)"
                ),
                {"farm_id": farm_a, "actor": owner_a_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO bucket_feed_setting_history "
                    "(farm_id, bucket, previous_kg, new_kg, reason, changed_by_id) VALUES "
                    "(:farm_a, 'BREEDING', NULL, 1.6, 'SET', :actor), "
                    "(:farm_b, 'FOUNDATION', NULL, 1.1, 'SET', NULL), "
                    "(:farm_b, 'FOUNDATION', 1.1, NULL, 'RESET', NULL)"
                ),
                {"farm_a": farm_a, "farm_b": farm_b, "actor": owner_a_id},
            )

            # The downgrade restores only what the farm has not acted on
            # since: A's Recovery value. A's new BREEDING choice is kept, and
            # B's explicit reset to automatic is honoured.
            await connection.run_sync(_migration, "downgrade")
            assert await connection.run_sync(_settings) == {
                (farm_a, "RECOVERY"): 0.25,
                (farm_a, "BREEDING"): 1.6,
            }
            tables, columns, _triggers = await connection.run_sync(_schema)
            assert "bucket_feed_setting_history" not in tables
            assert {"updated_by_id", "updated_at"}.isdisjoint(columns)

            # An untouched round trip is exact in both directions.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_settings) == {}
            assert len(await connection.run_sync(_history)) == 2
            await connection.run_sync(_migration, "downgrade")
            assert await connection.run_sync(_settings) == {
                (farm_a, "RECOVERY"): 0.25,
                (farm_a, "BREEDING"): 1.6,
            }
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_settings) == {}
        finally:
            await transaction.rollback()


async def test_upgrade_on_a_database_without_overrides_is_a_schema_only_change(
    client: httpx.AsyncClient,
) -> None:
    await owner_with_farm(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_migration, "downgrade")
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_settings) == {}
            assert await connection.run_sync(_history) == []
        finally:
            await transaction.rollback()
