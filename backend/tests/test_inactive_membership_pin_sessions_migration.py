"""Data revision d0e2f4a6b8c1: an inactive membership keeps no live tablet session.

security-13 (be-team-owner-7). Deactivating a membership now revokes its PIN
refresh families. A membership deactivated before this release still holds
them: refresh and every request refuse them only while the membership stays
inactive, so reactivating it would sign the old (perhaps stolen) tablet back
in. The revision revokes exactly those rows: session_origin 'PIN', not yet
revoked, whose membership is inactive. Active memberships' PIN rows, password
rows and rows already revoked are never touched; a rerun changes nothing; the
downgrade changes nothing either (un-revoking would reopen the hole).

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

REVISION = "d0e2f4a6b8c1"
PARENT = "c6e8a0b2d4f7"
MIGRATION = f"{REVISION}_revoke_inactive_membership_pin_sessions.py"


def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("revoke_inactive_membership_pin_sessions", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def test_the_revision_chains_onto_the_pin_shift_cap_and_is_restorable() -> None:
    script = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert script.get_revision(REVISION).down_revision == PARENT
    restore_floor = BACKEND_DIR / "scripts" / "restore_floor.sh"
    listed = re.findall(r'^\s+"([0-9a-f]{12})"$', restore_floor.read_text(), flags=re.MULTILINE)
    start = listed.index(PARENT)
    assert listed[start : start + 2] == [PARENT, REVISION]
    allowed = subprocess.run(
        ["bash", str(restore_floor), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


def _revocations(connection: Connection) -> dict[int, datetime | None]:
    rows = connection.execute(text("SELECT id, revoked_at FROM refresh_sessions ORDER BY id"))
    return {int(row_id): revoked_at for row_id, revoked_at in rows}


async def _pin_worker(
    client: httpx.AsyncClient, owner: dict[str, str], email: str, pin: str
) -> int:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Tablet role {email}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={"name": "Shed Worker", "email": email, "role_id": role.json()["id"], "pin": pin},
        headers={**owner, "Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


async def _worker_login(
    client: httpx.AsyncClient, farm_id: int, membership_id: int, pin: str
) -> None:
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": pin},
    )
    assert login.status_code == 200, login.text


async def test_live_pin_rows_of_inactive_memberships_are_revoked(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13-migration-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    gone = await _pin_worker(client, owner, "s13-migration-gone@farm.in", "4321")
    working = await _pin_worker(client, owner, "s13-migration-working@farm.in", "5678")
    for _ in range(3):
        await _worker_login(client, farm_id, gone, "4321")
    # A rotated family on the inactive membership: a consumed predecessor and
    # its live successor are both revoked, like the route's own helper does.
    refreshed = await client.post("/api/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    await _worker_login(client, farm_id, working, "5678")

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            now = (await connection.execute(text("SELECT timezone('UTC', now())"))).scalar_one()
            gone_rows = [
                row_id
                for (row_id,) in await connection.execute(
                    text(
                        "SELECT id FROM refresh_sessions "
                        "WHERE session_origin = 'PIN' AND membership_id = :m ORDER BY id"
                    ),
                    {"m": gone},
                )
            ]
            working_rows = [
                row_id
                for (row_id,) in await connection.execute(
                    text(
                        "SELECT id FROM refresh_sessions "
                        "WHERE session_origin = 'PIN' AND membership_id = :m ORDER BY id"
                    ),
                    {"m": working},
                )
            ]
            password_rows = [
                row_id
                for (row_id,) in await connection.execute(
                    text("SELECT id FROM refresh_sessions WHERE session_origin = 'PASSWORD'")
                )
            ]
            assert len(gone_rows) == 4 and len(working_rows) == 1 and password_rows
            already_revoked = gone_rows[0]
            earlier = now - timedelta(days=1)
            await connection.execute(
                text("UPDATE refresh_sessions SET revoked_at = :at WHERE id = :id"),
                {"at": earlier, "id": already_revoked},
            )
            # A deactivation committed before this release: is_active only.
            await connection.execute(
                text("UPDATE farm_memberships SET is_active = false WHERE id = :m"), {"m": gone}
            )
            before = await connection.run_sync(_revocations)
            assert all(before[row_id] is None for row_id in gone_rows[1:])

            await connection.run_sync(_migration, "upgrade")
            after = await connection.run_sync(_revocations)
            changed = {row_id for row_id in before if before[row_id] != after[row_id]}
            assert changed == set(gone_rows[1:])
            for row_id in gone_rows[1:]:
                assert after[row_id] == now
            assert after[already_revoked] == earlier
            for row_id in [*working_rows, *password_rows]:
                assert after[row_id] is None

            # A rerun is a no-op.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_revocations) == after
            # The downgrade leaves the revocations in place.
            await connection.run_sync(_migration, "downgrade")
            assert await connection.run_sync(_revocations) == after
            # And upgrading again still changes nothing.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_revocations) == after
        finally:
            await transaction.rollback()


async def test_an_inactive_membership_of_another_farm_is_matched_by_its_own_farm(
    client: httpx.AsyncClient,
) -> None:
    """The join is on (farm_id, membership_id), the FK the rows carry: an
    inactive membership on farm A never revokes farm B's live tablet rows."""
    owner_a = await owner_with_farm(client, email="s13-mig-a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="s13-mig-b@farm.in", farm_name="Farm B")
    on_a = await _pin_worker(client, owner_a, "s13-mig-worker-a@farm.in", "4321")
    on_b = await _pin_worker(client, owner_b, "s13-mig-worker-b@farm.in", "5678")
    await _worker_login(client, int(owner_a["X-Farm-Id"]), on_a, "4321")
    await _worker_login(client, int(owner_b["X-Farm-Id"]), on_b, "5678")

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(
                text("UPDATE farm_memberships SET is_active = false WHERE id = :m"), {"m": on_a}
            )
            await connection.run_sync(_migration, "upgrade")
            live = {
                int(membership_id): revoked_at is None
                for membership_id, revoked_at in await connection.execute(
                    text(
                        "SELECT membership_id, revoked_at FROM refresh_sessions "
                        "WHERE session_origin = 'PIN'"
                    )
                )
            }
            assert live == {on_a: False, on_b: True}
        finally:
            await transaction.rollback()
