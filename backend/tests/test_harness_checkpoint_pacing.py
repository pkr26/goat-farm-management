"""tests-speed-01: the checkpoint pacer (lever CK).

Each per-test TRUNCATE leaves its old relation files for the next checkpoint
to unlink; on PostgreSQL 14 a checkpoint's unlink phase grows faster than
linearly with that backlog, and CREATE DATABASE waits for a checkpoint. One
process at a time issues CHECKPOINT every few seconds from a background
thread so the backlog never piles up. These tests prove the pacer only ever
checkpoints (no setting, no test database), that exactly one process leads,
that a role that may not checkpoint stops it, and that it stops promptly.
"""

import asyncio
import os
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from .conftest import ADMIN_URL, TEST_DB

# A private lock key per test and process, so these pacers never contend with the suite's
# own pacer or with this file running at the same moment in another suite on the server.
_KEY_BASE = 718_204_700_000_000 + os.getpid() * 100
_TEST_KEYS = iter(range(_KEY_BASE, _KEY_BASE + 100))


# Generous bounds: with the suite's own pacer switched off (HERDLY_TEST_HARNESS_OFF), a
# checkpoint on a busy shared server can take minutes.
_BOUND_S = 600.0


def _wait_for(predicate: Callable[[], bool], timeout: float = _BOUND_S) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


async def test_a_pacer_checkpoints_and_stops_promptly() -> None:
    from tests import harness_speed

    counters: Counter[str] = Counter()
    pacer = harness_speed.CheckpointPacer(
        ADMIN_URL, interval=0.2, lock_key=next(_TEST_KEYS), counters=counters
    )
    pacer.start()
    try:
        assert await asyncio.to_thread(_wait_for, lambda: counters["checkpoints_paced"] >= 2)
        assert pacer.leader is True
        assert pacer.problem is None
    finally:
        assert await asyncio.to_thread(pacer.stop, _BOUND_S) is True
    assert not pacer.alive


async def test_exactly_one_pacer_leads_and_another_takes_over() -> None:
    from tests import harness_speed

    key = next(_TEST_KEYS)
    first_counts: Counter[str] = Counter()
    second_counts: Counter[str] = Counter()
    first = harness_speed.CheckpointPacer(
        ADMIN_URL, interval=0.2, lock_key=key, counters=first_counts
    )
    second = harness_speed.CheckpointPacer(
        ADMIN_URL, interval=0.2, lock_key=key, counters=second_counts
    )
    first.start()
    try:
        assert await asyncio.to_thread(_wait_for, lambda: first_counts["checkpoints_paced"] >= 1)
        second.start()
        assert await asyncio.to_thread(
            _wait_for, lambda: second_counts["checkpoints_deferred"] >= 2
        )
        assert first.leader is True
        assert second.leader is False
        assert second_counts["checkpoints_paced"] == 0
        assert await asyncio.to_thread(first.stop, _BOUND_S) is True
        # The leader's session closed, so its advisory lock is free for the other.
        assert await asyncio.to_thread(_wait_for, lambda: second_counts["checkpoints_paced"] >= 1)
        assert second.leader is True
    finally:
        await asyncio.to_thread(first.stop, _BOUND_S)
        await asyncio.to_thread(second.stop, _BOUND_S)


class _RefusingConnection:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def fetchval(self, sql: str, *args: object) -> bool:
        self.statements.append(sql)
        return True

    async def execute(self, sql: str) -> str:
        self.statements.append(sql)
        raise asyncpg.InsufficientPrivilegeError("must be superuser to do CHECKPOINT")

    async def close(self) -> None:
        self.statements.append("<close>")


async def test_a_role_that_may_not_checkpoint_stops_the_pacer() -> None:
    from tests import harness_speed

    conn = _RefusingConnection()
    seen: dict[str, Any] = {}

    async def connect(url: str, **kwargs: Any) -> _RefusingConnection:
        seen["url"], seen["kwargs"] = url, kwargs
        return conn

    counters: Counter[str] = Counter()
    pacer = harness_speed.CheckpointPacer(
        ADMIN_URL, interval=0.05, lock_key=next(_TEST_KEYS), counters=counters, connect=connect
    )
    pacer.start()
    assert await asyncio.to_thread(_wait_for, lambda: not pacer.alive, 30.0)
    assert counters["checkpoints_refused"] == 1
    assert counters["checkpoints_paced"] == 0
    assert pacer.problem is not None and "superuser" in pacer.problem
    assert conn.statements == ["SELECT pg_try_advisory_lock($1)", "CHECKPOINT", "<close>"]
    assert seen["url"] == ADMIN_URL
    assert seen["kwargs"] == {
        "server_settings": {"application_name": harness_speed.PACER_APPLICATION_NAME}
    }


def test_the_pacer_connects_only_to_the_maintenance_database() -> None:
    from tests import harness_speed

    assert ADMIN_URL.rsplit("/", 1)[-1].split("?")[0] != TEST_DB
    # Every SQL string the pacer can send: upper-case statements and pg_* calls.
    constants = list(harness_speed.CheckpointPacer._main.__code__.co_consts)
    statements = {c for c in constants if isinstance(c, str) and (c.isupper() or "pg_" in c)}
    assert statements == {"CHECKPOINT", "SELECT pg_try_advisory_lock($1)"}, statements


async def test_the_suite_pacer_follows_the_knobs_and_never_sits_in_a_test_database() -> None:
    from tests import harness_speed

    expected = harness_speed.KNOBS.enabled("checkpoint_pacing") and (
        "checkpoint_pacing" not in harness_speed.UNAUDITED
    )
    assert (harness_speed.PACER is not None) is expected
    conn = await asyncpg.connect(ADMIN_URL)
    try:
        rows = await conn.fetch(
            "SELECT datname FROM pg_stat_activity WHERE application_name = $1",
            harness_speed.PACER_APPLICATION_NAME,
        )
    finally:
        await conn.close()
    assert all(row["datname"] != TEST_DB for row in rows), rows


def test_start_respects_the_off_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests import harness_speed

    monkeypatch.setattr(harness_speed, "PACER", None)
    monkeypatch.setattr(
        harness_speed,
        "KNOBS",
        harness_speed.HarnessKnobs.from_env({"HERDLY_TEST_HARNESS_OFF": "checkpoint_pacing"}),
    )
    assert harness_speed.start_checkpoint_pacer(ADMIN_URL) is False
    assert harness_speed.PACER is None
