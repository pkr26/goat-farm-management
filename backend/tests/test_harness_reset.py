"""tests-speed-01: the per-test database reset (TM-04, TM-05).

harness_speed.reset_database() runs today's _clean_tables statements verbatim:
SET lock_timeout = '5s', TRUNCATE of every metadata table RESTART IDENTITY
CASCADE, seed_reference_data and a commit, in one session from
get_sessionmaker(). A leaked lock makes it fail loudly within about 5 s
(SQLSTATE 55P03) instead of hanging, and the next reset recovers once the lock
is released.
"""

import time
from typing import Any

import asyncpg
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import Pool

from .conftest import TEST_DIRECT_URL, TEST_URL, register


def _sqlstate(exc: BaseException) -> str | None:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for attr in ("sqlstate", "pgcode"):
            value = getattr(current, attr, None)
            if isinstance(value, str):
                return value
        orig = getattr(current, "orig", None)
        current = orig if isinstance(orig, BaseException) else current.__cause__
    return None


async def test_a_leaked_lock_times_out_loudly_and_the_next_reset_recovers(
    client: Any,
) -> None:
    from tests import harness_speed

    await register(client, "lock-timeout@farm.in")
    holder = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        transaction = holder.transaction()
        await transaction.start()
        await holder.execute("LOCK TABLE users IN ACCESS SHARE MODE")
        started = time.monotonic()
        with pytest.raises(DBAPIError) as raised:
            await harness_speed.reset_database()
        elapsed = time.monotonic() - started
        assert _sqlstate(raised.value) == "55P03", raised.value
        assert 4.5 <= elapsed <= 15, elapsed
        await transaction.rollback()
        await harness_speed.reset_database()
        assert await holder.fetchval("SELECT count(*) FROM users") == 0
        assert await holder.fetchval("SELECT count(*) FROM bucket_definitions") > 0
    finally:
        await holder.close()


async def test_each_reset_makes_one_checkout_and_keeps_the_lock_timeout() -> None:
    from app import db as db_module
    from tests import harness_speed

    engine = create_async_engine(TEST_URL, pool_size=1, max_overflow=0)
    checkouts: list[int] = []

    def count(*_args: object) -> None:
        checkouts.append(1)

    previous = db_module._engine, db_module._sessionmaker
    db_module._engine = engine
    db_module._sessionmaker = async_sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False
    )
    event.listen(Pool, "checkout", count)
    try:
        for _ in range(2):
            before = len(checkouts)
            await harness_speed.reset_database()
            assert len(checkouts) == before + 1
        async with engine.connect() as connection:
            # pool_size=1: this is the very connection both resets used.
            assert (await connection.scalar(text("SHOW lock_timeout"))) == "5s"
    finally:
        event.remove(Pool, "checkout", count)
        db_module._engine, db_module._sessionmaker = previous
        await engine.dispose()


async def test_the_reset_statements_are_todays_statements() -> None:
    from app import db as db_module
    from app.db import Base
    from tests import harness_speed

    statements: list[str] = []

    def capture(
        _conn: object,
        _cursor: object,
        statement: str,
        _params: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    engine = db_module.get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        await harness_speed.reset_database()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    assert statements[0] == "SET lock_timeout = '5s'"
    assert statements[1] == f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"
    assert statements[2] == "SELECT pg_advisory_xact_lock(718204613)"
    assert any("INSERT INTO bucket_definitions" in s for s in statements[3:])
    assert any("INSERT INTO vaccine_templates" in s for s in statements[3:])
