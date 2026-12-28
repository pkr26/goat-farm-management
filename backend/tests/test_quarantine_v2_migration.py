"""quarantine-v2 round A: revision e7a9c1d3f5b8 (the protocol anchor, the
seller's dose facts and the goat's own age).

It chains on the live head before it, is on the restore floor and the
migrations page, adds the columns and CHECKs the models declare, keeps a
seller's dose flags fixed once written, widens both deferral-reason CHECKs
by the two new reasons, and downgrades (dropping the new reasons' rows, which
it logs) and upgrades again in one transaction.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import get_engine
from app.models import DeferralReason
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_unrecorded_service import buy_batch

BACKEND_DIR = Path(__file__).resolve().parent.parent
MIGRATION_FILE = "e7a9c1d3f5b8_quarantine_v2_protocol.py"


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("quarantine_v2_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


@asynccontextmanager
async def _rolled_back() -> AsyncIterator[AsyncConnection]:
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


async def _columns(connection: AsyncConnection, table: str) -> set[str]:
    rows = await connection.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :table"),
        {"table": table},
    )
    return {str(row[0]) for row in rows}


async def _refused(connection: AsyncConnection, sql: str, needle: str, **params: object) -> None:
    savepoint = await connection.begin_nested()
    with pytest.raises(DBAPIError) as caught:
        await connection.execute(text(sql), params)
    await savepoint.rollback()
    assert needle in str(caught.value), caught.value


def test_the_revision_chains_on_the_live_head_and_is_registered() -> None:
    module = _migration()
    assert module.revision == "e7a9c1d3f5b8"
    assert module.down_revision == "c9e1a3b5d7f0"
    new = (DeferralReason.QUARANTINE_DRENCH_SPACING.value, DeferralReason.RELEASED_TODAY.value)
    assert tuple(module.NEW_REASONS) == new
    assert tuple(reason.value for reason in DeferralReason) == (*module.EARLIER_REASONS, *new)
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert '"e7a9c1d3f5b8"' in floor
    assert floor.index('"c9e1a3b5d7f0"') < floor.index('"e7a9c1d3f5b8"')
    docs = (BACKEND_DIR.parent / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert "(`e7a9c1d3f5b8`)" in docs


async def test_the_checks_hold_and_a_round_trip_keeps_the_schema(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, animals = await buy_batch(client, owner, today() - timedelta(days=40), count=1)
    async with _rolled_back() as connection:
        assert {"protocol_anchor_date", "hs_in_protocol"} <= await _columns(
            connection, "purchase_batches"
        )
        assert {"given_before_purchase", "seller_card_seen"} <= await _columns(
            connection, "health_events"
        )
        assert "own_age_recorded_on" in await _columns(connection, "animals")
        # The anchor is the purchase date or up to 3 days after it.
        await _refused(
            connection,
            "UPDATE purchase_batches SET protocol_anchor_date = date + 4 WHERE id = :id",
            "ck_purchase_batches_protocol_anchor",
            id=batch_id,
        )
        await connection.execute(
            text("UPDATE purchase_batches SET protocol_anchor_date = date + 3 WHERE id = :id"),
            {"id": batch_id},
        )
        # A seller's dose: one animal's vaccine or drench, never batch-linked,
        # never costed; 'card seen' only with it.
        insert = (
            "INSERT INTO health_events (farm_id, animal_id, purchase_batch_id, date, type, "
            "given_before_purchase, seller_card_seen, cost, suspected_scheduled_disease, "
            "created_at) VALUES (:farm, :animal, :batch, CURRENT_DATE - 30, :type, :seller, "
            ":card, :cost, false, now()) RETURNING id"
        )
        await _refused(
            connection,
            insert,
            "ck_health_events_given_before_purchase",
            farm=farm_id,
            animal=animals[0],
            batch=batch_id,
            type="VACCINE",
            seller=True,
            card=False,
            cost=None,
        )
        await _refused(
            connection,
            insert,
            "ck_health_events_seller_card_seen",
            farm=farm_id,
            animal=animals[0],
            batch=None,
            type="VACCINE",
            seller=False,
            card=True,
            cost=None,
        )
        event_id = (
            await connection.execute(
                text(insert),
                {
                    "farm": farm_id,
                    "animal": animals[0],
                    "batch": None,
                    "type": "VACCINE",
                    "seller": True,
                    "card": True,
                    "cost": None,
                },
            )
        ).scalar_one()
        # The flags are the record's own facts: fixed once written.
        await _refused(
            connection,
            "UPDATE health_events SET seller_card_seen = false WHERE id = :id",
            "seller-dose flags are written once",
            id=event_id,
        )
        # A deferral row may carry a new reason.
        reasons = await connection.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname IN ('ck_vaccine_deferrals_reason', "
                "'ck_health_events_deferral_reasons')"
            )
        )
        for (definition,) in reasons:
            for reason in ("QUARANTINE_DRENCH_SPACING", "RELEASED_TODAY"):
                assert reason in str(definition), definition
        caplog.set_level(logging.INFO)
        await connection.run_sync(_apply, "downgrade")
        assert "protocol_anchor_date" not in await _columns(connection, "purchase_batches")
        assert "given_before_purchase" not in await _columns(connection, "health_events")
        assert "own_age_recorded_on" not in await _columns(connection, "animals")
        await connection.run_sync(_apply, "upgrade")
        assert {"protocol_anchor_date", "hs_in_protocol"} <= await _columns(
            connection, "purchase_batches"
        )
        assert "own_age_recorded_on" in await _columns(connection, "animals")
