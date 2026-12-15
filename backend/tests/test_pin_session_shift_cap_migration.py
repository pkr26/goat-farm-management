"""Data revision c6e8a0b2d4f7: live PIN refresh sessions are capped at one shift.

security-07 (fe-worker-offline-1). The API now issues a PIN refresh session
for 12 hours (worker_pin_refresh_ttl_seconds) instead of the 14-day refresh
TTL. A tablet whose End shift never reached the server before this release
still holds a PIN family that lives up to 14 days, so the revision caps every
live PIN row at 12 hours from the upgrade. Revoked rows, rows already inside
12 hours and password rows are never touched; a rerun changes nothing; the
downgrade changes nothing either (a shorter expiry is valid under every
release, and lengthening it again would reopen the hole).

The module-level tests run the revision's functions inside one connection
transaction that is rolled back; the suite's per-test TRUNCATE cleans up.
"""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from app.db import get_engine
from tests.conftest import BACKEND_DIR, owner_with_farm

MIGRATION = "c6e8a0b2d4f7_pin_session_shift_cap.py"
FOURTEEN_DAYS = timedelta(days=14)
SHIFT = timedelta(hours=12)


def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("pin_session_shift_cap", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.revision == "c6e8a0b2d4f7"
    assert migration.down_revision == "b5d7f9a1c3e6"
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def test_the_revision_chains_onto_the_ui_bug_01_data_revision() -> None:
    script = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert "c6e8a0b2d4f7" in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert script.get_revision("c6e8a0b2d4f7").down_revision == "b5d7f9a1c3e6"
    restore_floor = BACKEND_DIR / "scripts" / "restore_floor.sh"
    listed = re.findall(r'^\s+"([0-9a-f]{12})"$', restore_floor.read_text(), flags=re.MULTILINE)
    start = listed.index("b5d7f9a1c3e6")
    assert listed[start : start + 2] == ["b5d7f9a1c3e6", "c6e8a0b2d4f7"]
    allowed = subprocess.run(
        ["bash", str(restore_floor), "c6e8a0b2d4f7"], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


def _expiries(connection: Connection) -> dict[int, datetime]:
    rows = connection.execute(text("SELECT id, expires_at FROM refresh_sessions ORDER BY id"))
    return {int(row_id): expires_at for row_id, expires_at in rows}


async def _pin_worker(client: httpx.AsyncClient, owner: dict[str, str]) -> tuple[int, int]:
    role = await client.post(
        "/api/team/roles",
        json={"name": "Shift cap role", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Shift Worker",
            "email": "shift-cap-worker@farm.in",
            "role_id": role.json()["id"],
            "pin": "4321",
        },
        headers={**owner, "Idempotency-Key": "create-shift-cap-worker"},
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"]), int(owner["X-Farm-Id"])


async def _worker_login(client: httpx.AsyncClient, farm_id: int, membership_id: int) -> None:
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": "4321"},
    )
    assert login.status_code == 200, login.text


async def test_live_pin_sessions_are_capped_at_one_shift(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="shift-cap-owner@farm.in")
    membership_id, farm_id = await _pin_worker(client, owner)
    for _ in range(3):
        await _worker_login(client, farm_id, membership_id)

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            now = (await connection.execute(text("SELECT timezone('UTC', now())"))).scalar_one()
            pin_ids = [
                row_id
                for (row_id,) in await connection.execute(
                    text("SELECT id FROM refresh_sessions WHERE session_origin = 'PIN' ORDER BY id")
                )
            ]
            password_ids = [
                row_id
                for (row_id,) in await connection.execute(
                    text(
                        "SELECT id FROM refresh_sessions WHERE session_origin = 'PASSWORD' "
                        "ORDER BY id"
                    )
                )
            ]
            assert len(pin_ids) == 3 and password_ids
            live_long, revoked_long, already_short = pin_ids
            # A pre-release deployment: PIN families issued for 14 days.
            await connection.execute(
                text("UPDATE refresh_sessions SET expires_at = :at WHERE id IN (:a, :b)"),
                {"at": now + FOURTEEN_DAYS, "a": live_long, "b": revoked_long},
            )
            await connection.execute(
                text("UPDATE refresh_sessions SET revoked_at = :now WHERE id = :id"),
                {"now": now, "id": revoked_long},
            )
            await connection.execute(
                text("UPDATE refresh_sessions SET expires_at = :at WHERE id = :id"),
                {"at": now + timedelta(hours=1), "id": already_short},
            )
            await connection.execute(
                text(
                    "UPDATE refresh_sessions SET expires_at = :at WHERE session_origin = 'PASSWORD'"
                ),
                {"at": now + FOURTEEN_DAYS},
            )
            before = await connection.run_sync(_expiries)

            await connection.run_sync(_migration, "upgrade")
            after = await connection.run_sync(_expiries)
            assert after[live_long] == now + SHIFT
            changed = {row_id for row_id in before if before[row_id] != after[row_id]}
            assert changed == {live_long}
            for row_id in password_ids:
                assert after[row_id] == now + FOURTEEN_DAYS
            assert after[revoked_long] == now + FOURTEEN_DAYS
            assert after[already_short] == now + timedelta(hours=1)

            # A rerun is a no-op.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_expiries) == after

            # The downgrade leaves the shorter expiry in place.
            await connection.run_sync(_migration, "downgrade")
            assert await connection.run_sync(_expiries) == after
            # And upgrading again still changes nothing.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_expiries) == after
        finally:
            await transaction.rollback()
