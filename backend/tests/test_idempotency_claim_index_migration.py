"""Revision f6b8d0a2c4e9: the idempotency claim-limit index (platform-01).

It only builds ix_idempotency_records_actor_created (farm_id, actor_id,
created_at) INCLUDE (expires_at); no row is read or rewritten, and the
downgrade drops it and leaves every record as it was. It builds inside the
migration's transaction, never in an autocommit block: a CONCURRENTLY build
would commit the run's earlier revisions before env.py grants the runtime
logins, and a failed grant could no longer roll the release back (ops-01;
test_ops_01_independent's failed-grant test crosses this revision).
"""

import asyncio
import os
import re
import subprocess
import sys
from datetime import timedelta
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import asyncpg
import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, insert, select, text

from app.db import get_engine, get_sessionmaker
from app.models import Farm, IdempotencyRecord
from app.utils import utcnow

from .conftest import BACKEND_DIR, TEST_DIRECT_URL, owner_with_farm

REVISION = "f6b8d0a2c4e9"
PARENT = "e7b9d1f3a5c8"
INDEX = "ix_idempotency_records_actor_created"
MIGRATION = (
    Path(BACKEND_DIR) / "alembic" / "versions" / f"{REVISION}_idempotency_actor_claim_index.py"
)


async def _alembic(*args: str) -> None:
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=os.environ.copy(),
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


async def _index_definition() -> str | None:
    connection = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        definition = await connection.fetchval(
            """
            SELECT pg_get_indexdef(c.oid)
            FROM pg_class AS c
            JOIN pg_index AS i ON i.indexrelid = c.oid
            WHERE c.relname = $1 AND i.indisvalid AND i.indisready AND i.indislive
            """,
            INDEX,
        )
    finally:
        await connection.close()
    return None if definition is None else " ".join(str(definition).lower().split())


def test_the_revision_chains_onto_the_previous_head_and_is_restorable() -> None:
    script = ScriptDirectory(str(Path(BACKEND_DIR) / "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert script.get_revision(REVISION).down_revision == PARENT
    restore_floor = Path(BACKEND_DIR) / "scripts" / "restore_floor.sh"
    listed = re.findall(r'^\s+"([0-9a-f]{12})"$', restore_floor.read_text(), flags=re.MULTILINE)
    start = listed.index(PARENT)
    assert listed[start : start + 2] == [PARENT, REVISION]
    allowed = subprocess.run(
        ["bash", str(restore_floor), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


def test_the_index_builds_inside_the_runs_transaction() -> None:
    migration = MIGRATION.read_text(encoding="utf-8")
    # No autocommit block and no CONCURRENTLY: the index commits, or rolls
    # back, with every other revision of the run and the runtime grants.
    assert "autocommit_block" not in migration.split('"""', 2)[2]
    assert "CONCURRENTLY" not in migration.split('"""', 2)[2]
    assert "op.create_index(" in migration
    assert 'postgresql_include=["expires_at"]' in migration
    assert "op.drop_index(INDEX_NAME, table_name=TABLE_NAME)" in migration
    # An index only: no data statement of any kind.
    for statement in ("op.execute", "UPDATE ", "DELETE ", "INSERT ", "ALTER TABLE"):
        assert statement not in migration, statement


def _migrate(connection: Connection, direction: str) -> None:
    spec = spec_from_file_location("idempotency_actor_claim_index", MIGRATION)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _has_index(connection: Connection) -> bool:
    return bool(
        connection.execute(
            text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{INDEX}"}
        ).scalar_one()
    )


async def test_a_rolled_back_run_leaves_the_index_as_it_was() -> None:
    """Transactional DDL in both directions: whatever fails later in the same
    run (a runtime grant, a later revision) undoes this revision too."""
    async with get_engine().connect() as connection:
        await connection.begin()
        try:
            assert await connection.run_sync(_has_index)
            await connection.run_sync(_migrate, "downgrade")
            assert not await connection.run_sync(_has_index)
            await connection.run_sync(_migrate, "upgrade")
            assert await connection.run_sync(_has_index)
            await connection.run_sync(_migrate, "downgrade")
            assert not await connection.run_sync(_has_index)
        finally:
            await connection.rollback()
        # Nothing done inside the transaction outlives its rollback.
        assert await connection.run_sync(_has_index)
        await connection.rollback()


async def test_upgrade_builds_the_index_and_downgrade_drops_only_it(
    client: httpx.AsyncClient,
) -> None:
    assert await _index_definition() == (
        f"create index {INDEX} on public.idempotency_records using btree "
        "(farm_id, actor_id, created_at) include (expires_at)"
    )
    owner = await owner_with_farm(client, email="claim-index-migration@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        now = utcnow()
        await db.execute(
            insert(IdempotencyRecord),
            [
                {
                    "farm_id": farm_id,
                    "actor_id": farm.owner_id,
                    "operation": "claim.index.migration",
                    "key_digest": sha256(str(index).encode()).hexdigest(),
                    "request_hash": "0" * 64,
                    "response_status": 201,
                    "response_body": {"kept": index},
                    "created_at": now - timedelta(hours=index),
                    "completed_at": now - timedelta(hours=index),
                    "expires_at": now - timedelta(hours=index) + timedelta(days=7),
                }
                for index in range(3)
            ],
        )
        await db.commit()

    async def records() -> list[tuple[str, object]]:
        async with get_sessionmaker()() as db:
            rows = await db.execute(
                select(IdempotencyRecord.key_digest, IdempotencyRecord.response_body).order_by(
                    IdempotencyRecord.id
                )
            )
            return [(key, body) for key, body in rows.tuples()]

    before = await records()
    await get_engine().dispose()
    await _alembic("downgrade", PARENT)
    assert await _index_definition() is None
    assert await records() == before
    await get_engine().dispose()
    await _alembic("upgrade", "head")
    assert await _index_definition() is not None
    assert await records() == before
