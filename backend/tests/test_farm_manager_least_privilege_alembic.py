"""Through the real Alembic CLI (ui-bug-01, M21).

The API from this release reads role_preset_changes, so a rollback repins the
previous image before `alembic downgrade` (docs/deployment.md). This test
follows that order: while the database is below a4c6e8f0b2d5 it makes no
team API call, only direct SQL.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

import asyncpg
import httpx

from app.db import get_engine
from tests.conftest import BACKEND_DIR, TEST_DIRECT_URL, owner_with_farm
from tests.role_change_helpers import (
    OLD_DUTIES03,
    OLD_MANAGER,
    PARENT,
    PLAN_AND_MONEY,
    give_back,
    team,
    worker,
)


async def _alembic(*args: str) -> str:
    env = os.environ.copy()
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


async def _direct(statement: str, *args: object) -> list[asyncpg.Record]:
    connection = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        return list(await connection.fetch(statement, *args))
    finally:
        await connection.close()


async def test_m21_up_down_up_through_the_cli_with_no_team_api_below_the_new_schema(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "cli-manager@farm.in")
    await get_engine().dispose()
    try:
        await _alembic("downgrade", PARENT)
        [table] = await _direct("SELECT to_regclass('role_preset_changes') AS t")
        assert table["t"] is None
        await _direct(
            "UPDATE roles SET permissions = $1::jsonb, description = $2 "
            "WHERE farm_id = $3 AND code = 'MANAGER'",
            json.dumps(OLD_MANAGER),
            OLD_DUTIES03,
            farm_id,
        )
        await _alembic("upgrade", "head")

        [notice] = (await team(client, owner))["role_changes"]
        assert notice["missing_permissions"] == PLAN_AND_MONEY
        assert (await client.get("/api/finance", headers=manager)).status_code == 403
        await get_engine().dispose()

        output = await _alembic("downgrade", PARENT)
        assert "nobody had answered it" in output
        [row] = await _direct(
            "SELECT permissions::text AS p, description FROM roles "
            "WHERE farm_id = $1 AND code = 'MANAGER'",
            farm_id,
        )
        assert json.loads(row["p"]) == OLD_MANAGER
        assert row["description"] == OLD_DUTIES03
        [table] = await _direct("SELECT to_regclass('role_preset_changes') AS t")
        assert table["t"] is None

        await _alembic("upgrade", "head")
        [fresh] = (await team(client, owner))["role_changes"]
        assert fresh["missing_permissions"] == PLAN_AND_MONEY
        given = await give_back(client, owner, fresh)
        assert given.status_code == 200, given.text
        assert (await client.get("/api/finance", headers=manager)).status_code == 200
    finally:
        await get_engine().dispose()
        await _alembic("upgrade", "head")
        await get_engine().dispose()
