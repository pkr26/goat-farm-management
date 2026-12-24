"""Inner isolation canaries for tests-speed-01 (TM-43, TM-45).

Never collected by a normal run: the name matches neither test_*.py nor
*_test.py. tests/test_harness_isolation_canaries.py runs this module in two
nested pytest children (levers at their defaults, and every lever off) and
reads their junit results. The cases run in file order in a fresh process:

- the first database test of the process sees the post-reset state (TM-45);
- case_a dirties every channel (the app object, the API, a raw connection it
  leaves open, a write from another thread's event loop) and then fails;
- case_c dirties them in a fixture and errors in setup;
- case_e leaves a lock-holding connection, so its teardown reset times out;
- case_b, case_d and case_g prove the next test still starts clean.

The database-state helpers here are also used by the outer canary pairs.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from typing import Any

import asyncpg
import httpx
import pytest
from starlette.types import ASGIApp, Receive, Scope, Send

from app.main import create_app

from .conftest import TEST_DIRECT_URL, TEST_URL, owner_with_farm, register

# The tables seed_reference_data fills after every reset. The outer canary
# derives the same set from the live database (tables non-empty after a reset).
REFERENCE_TABLES = frozenset(
    {"bucket_definitions", "feed_recipes", "feed_recipe_lines", "vaccine_templates"}
)

_LEAKED: dict[str, asyncpg.Connection[asyncpg.Record]] = {}
_SNAPSHOT: dict[str, Any] = {}


# --- database state helpers (also used by the outer canaries) ---------------------------------


async def metadata_tables(conn: asyncpg.Connection[asyncpg.Record]) -> list[str]:
    from app.db import Base

    names = [t.name for t in Base.metadata.sorted_tables]
    present = {
        r["relname"]
        for r in await conn.fetch(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')"
        )
    }
    missing = [n for n in names if n not in present]
    assert not missing, f"metadata tables missing from the database: {missing}"
    return names


async def row_counts(conn: asyncpg.Connection[asyncpg.Record]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name in await metadata_tables(conn):
        counts[name] = int(await conn.fetchval(f'SELECT count(*) FROM "{name}"'))
    return counts


async def heap_sizes(conn: asyncpg.Connection[asyncpg.Record]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for name in await metadata_tables(conn):
        sizes[name] = int(await conn.fetchval("SELECT pg_relation_size($1::regclass)", name))
    return sizes


async def sequences(conn: asyncpg.Connection[asyncpg.Record]) -> dict[str, dict[str, Any]]:
    """Every sequence in the application schema with its state and owner."""
    rows = await conn.fetch(
        """
        SELECT s.relname AS seq, ps.start_value, t.relname AS owner_table,
               a.attname AS owner_column
        FROM pg_class s
        JOIN pg_namespace n ON n.oid = s.relnamespace
        JOIN pg_sequences ps ON ps.schemaname = n.nspname AND ps.sequencename = s.relname
        LEFT JOIN pg_depend d ON d.objid = s.oid AND d.classid = 'pg_class'::regclass
             AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
        LEFT JOIN pg_class t ON t.oid = d.refobjid
        LEFT JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
        WHERE s.relkind = 'S' AND n.nspname = current_schema()
        ORDER BY s.relname
        """
    )
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        state = await conn.fetchrow(f'SELECT last_value, is_called FROM "{row["seq"]}"')
        assert state is not None
        result[row["seq"]] = {
            "start": int(row["start_value"]),
            "last_value": int(state["last_value"]),
            "is_called": bool(state["is_called"]),
            "owner": (row["owner_table"], row["owner_column"]) if row["owner_table"] else None,
        }
    return result


async def reference_rows(
    conn: asyncpg.Connection[asyncpg.Record],
) -> dict[str, list[tuple[str, str]]]:
    """Reference rows with their physical (ctid) order."""
    snapshot: dict[str, list[tuple[str, str]]] = {}
    for name in sorted(REFERENCE_TABLES):
        rows = await conn.fetch(
            f'SELECT ctid::text AS ctid, to_jsonb(t)::text AS row FROM "{name}" t ORDER BY ctid'
        )
        snapshot[name] = [(r["ctid"], r["row"]) for r in rows]
    return snapshot


async def assert_post_reset_state(conn: asyncpg.Connection[asyncpg.Record]) -> None:
    """Every table outside the reference set is empty and every tenant
    sequence is at its start state (TRUNCATE ... RESTART IDENTITY)."""
    counts = await row_counts(conn)
    dirty = {name: n for name, n in counts.items() if name not in REFERENCE_TABLES and n}
    assert dirty == {}, f"rows left from an earlier test or session setup: {dirty}"
    empty_reference = sorted(name for name in REFERENCE_TABLES if not counts[name])
    assert empty_reference == [], f"reference tables not seeded: {empty_reference}"
    tables = set(counts)
    for name, state in (await sequences(conn)).items():
        owner = state["owner"]
        assert owner is not None and owner[0] in tables, (
            f"sequence {name} is owned by no metadata column; TRUNCATE ... RESTART IDENTITY "
            "would not reset it"
        )
        if owner[0] in REFERENCE_TABLES:
            continue
        assert state["is_called"] is False, (name, state)
        assert state["last_value"] == state["start"], (name, state)


async def raw_connection() -> asyncpg.Connection[asyncpg.Record]:
    return await asyncpg.connect(TEST_DIRECT_URL)


def issue_fixed_token() -> str:
    from app.security import issue_token

    return issue_token(
        11,
        "access",
        900,
        jti="tests-speed-01-canary",
        issued_at=datetime(2026, 1, 1, 6, 0, tzinfo=UTC),
        expires_at=datetime(2026, 1, 1, 7, 0, tzinfo=UTC),
    )


def _never_used_dependency() -> None:
    """A dependency key no route uses; overriding it changes no answer."""


class _PassThrough:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


def dirty_the_app(client: httpx.AsyncClient, marker: str) -> None:
    """Before the client's first request: an override, a route, app.state and
    a middleware left on the very app object the test was given."""
    transport = client._transport
    assert isinstance(transport, httpx.ASGITransport)
    app: Any = transport.app
    app.dependency_overrides[_never_used_dependency] = lambda: None
    app.add_api_route("/__canary", lambda: {"marker": marker})
    app.state.canary = marker
    app.add_middleware(_PassThrough)


async def assert_clean_app(client: httpx.AsyncClient) -> None:
    transport = client._transport
    assert isinstance(transport, httpx.ASGITransport)
    app: Any = transport.app
    assert app.dependency_overrides == {}
    assert not hasattr(app.state, "canary")
    assert (await client.get("/__canary")).status_code == 404
    fresh = create_app()
    assert [m.cls for m in app.user_middleware] == [m.cls for m in fresh.user_middleware]


def write_from_another_loop(sql: str) -> None:
    """Commit a write from another thread's event loop with its own engine."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    errors: list[BaseException] = []

    def body() -> None:
        async def run() -> None:
            engine = create_async_engine(TEST_URL)
            try:
                async with engine.begin() as connection:
                    await connection.execute(text(sql))
            finally:
                await engine.dispose()

        try:
            asyncio.run(run())
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=body, name="tests-speed-01-canary-writer")
    thread.start()
    thread.join(60)
    assert not thread.is_alive(), "the cross-loop writer did not finish"
    assert not errors, errors


async def _assert_clean_everything(client: httpx.AsyncClient) -> None:
    conn = await raw_connection()
    try:
        await assert_post_reset_state(conn)
        assert await reference_rows(conn) == _SNAPSHOT["reference"]
        ref_sequences = {
            name: state
            for name, state in (await sequences(conn)).items()
            if state["owner"] and state["owner"][0] in REFERENCE_TABLES
        }
        assert ref_sequences == _SNAPSHOT["sequences"]
    finally:
        await conn.close()
    await assert_clean_app(client)
    assert issue_fixed_token() == issue_fixed_token()


# --- the cases, in file order ------------------------------------------------------------------


async def test_first_test_sees_post_reset_state() -> None:
    conn = await raw_connection()
    try:
        await assert_post_reset_state(conn)
    finally:
        await conn.close()


async def test_snapshot() -> None:
    conn = await raw_connection()
    try:
        _SNAPSHOT["reference"] = await reference_rows(conn)
        _SNAPSHOT["sequences"] = {
            name: state
            for name, state in (await sequences(conn)).items()
            if state["owner"] and state["owner"][0] in REFERENCE_TABLES
        }
    finally:
        await conn.close()


async def test_case_a(client: httpx.AsyncClient) -> None:
    dirty_the_app(client, "a")
    await owner_with_farm(client, "canary-a@farm.in")
    conn = await raw_connection()
    _LEAKED["case_a"] = conn  # left open and idle until case_f
    await conn.execute(
        "INSERT INTO users (id, email, password_hash) VALUES (987654, 'raw-a@farm.in', 'x')"
    )
    await conn.execute("SELECT setval('users_id_seq', 2147483646)")
    await conn.execute(
        "UPDATE bucket_definitions SET name = name "
        "WHERE id = (SELECT min(id) FROM bucket_definitions)"
    )
    write_from_another_loop(
        "INSERT INTO security_events (event, summary) VALUES ('canary.a', 'cross-loop write')"
    )
    raise AssertionError("case_a fails on purpose after dirtying every channel")


async def test_case_b(client: httpx.AsyncClient) -> None:
    await _assert_clean_everything(client)


@pytest.fixture
async def dirty_then_fail(client: httpx.AsyncClient) -> None:
    dirty_the_app(client, "c")
    await register(client, "canary-c@farm.in")
    conn = await raw_connection()
    try:
        await conn.execute(
            "INSERT INTO consumed_mfa_challenges (jti, expires_at) VALUES ('canary-c', now())"
        )
    finally:
        await conn.close()
    raise RuntimeError("case_c's fixture errors in setup on purpose")


async def test_case_c(dirty_then_fail: None) -> None:
    raise AssertionError("never reached: the fixture errors first")


async def test_case_d(client: httpx.AsyncClient) -> None:
    await _assert_clean_everything(client)


async def test_case_e() -> None:
    conn = await raw_connection()
    _LEAKED["case_e"] = conn
    transaction = conn.transaction()
    await transaction.start()
    await conn.execute("LOCK TABLE users IN ACCESS SHARE MODE")
    # Passes; the reset after it waits on this lock and fails with 55P03.


async def test_case_f(client: httpx.AsyncClient) -> None:
    await register(client, "canary-f@farm.in")
    for name in ("case_a", "case_e"):
        conn = _LEAKED.pop(name)
        await conn.close()


async def test_case_g(client: httpx.AsyncClient) -> None:
    await _assert_clean_everything(client)
