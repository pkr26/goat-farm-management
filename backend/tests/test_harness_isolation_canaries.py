"""tests-speed-01: every test starts from the state today's reset leaves (C2).

Canary pairs run in file order: the first test of each pair dirties the
database or the app object, the next one proves none of it is visible.

- TM-01 dirties every table group (the API, a raw connection, the reference
  rows and a tenant sequence); its partner sees empty tenant tables with no
  heap pages, start-state sequences and the original reference rows.
- TM-02 dirties over a raw asyncpg connection outside the pool.
- TM-03 leaves an override, a route, app.state and a middleware on its app.
- TM-43/TM-45/TM-15 run tests/harness_canary_cases.py (and, for the cold
  path, harness_canary_cold_cases.py) in exactly two nested pytest children:
  failing, setup-erroring, cross-loop and lock-leaking tests, and the first
  database test of a fresh process.

These canaries import no speed lever, so they hold on today's harness, with
every kept lever on, and with HERDLY_TEST_HARNESS_OFF=all.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest

from .conftest import TEST_DB, owner_with_farm
from .harness_canary_cases import (
    REFERENCE_TABLES,
    assert_clean_app,
    dirty_the_app,
    heap_sizes,
    metadata_tables,
    raw_connection,
    reference_rows,
    row_counts,
    sequences,
)

BACKEND = Path(__file__).resolve().parent.parent

# Rows for standalone tables no API flow in canary_a writes: column -> SQL.
_FALLBACK_VALUES: dict[str, dict[str, str]] = {
    "maintenance_progress": {"job_name": "'cadence'"},
    "consumed_mfa_challenges": {"jti": "'canary-tm01'", "expires_at": "now()"},
    "security_events": {"event": "'canary.tm01'", "summary": "'canary row'"},
}
_TYPE_DEFAULTS = {
    "integer": "1",
    "bigint": "1",
    "smallint": "1",
    "numeric": "0",
    "double precision": "0",
    "real": "0",
    "boolean": "false",
    "text": "'canary'",
    "character varying": "'canary'",
    "date": "current_date",
    "timestamp with time zone": "now()",
    "timestamp without time zone": "now()",
    "jsonb": "'{}'::jsonb",
    "json": "'{}'::json",
    "uuid": "gen_random_uuid()",
}


@dataclass(frozen=True)
class Groups:
    reference: frozenset[str]
    append_only: frozenset[str]
    components: tuple[tuple[str, ...], ...]  # FK-connected, in sorted_tables order


async def _append_only_tables(conn: asyncpg.Connection[asyncpg.Record]) -> set[str]:
    rows = await conn.fetch(
        """
        SELECT DISTINCT c.relname FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE NOT t.tgisinternal AND n.nspname = current_schema()
          AND (t.tgtype & 1) <> 0 AND (t.tgtype & 2) <> 0 AND (t.tgtype & 8) <> 0
        """
    )
    return {r["relname"] for r in rows}


def _components(names: list[str], excluded: set[str]) -> tuple[tuple[str, ...], ...]:
    from app.db import Base

    order = {name: i for i, name in enumerate(names)}
    parent = {name: name for name in names if name not in excluded}

    def find(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for table in Base.metadata.sorted_tables:
        if table.name not in parent:
            continue
        for fk in table.foreign_keys:
            other = fk.column.table.name
            if other in parent:
                a, b = find(table.name), find(other)
                if a != b:
                    parent[a] = b
    groups: dict[str, list[str]] = {}
    for name in parent:
        groups.setdefault(find(name), []).append(name)
    return tuple(
        sorted(
            (tuple(sorted(members, key=order.__getitem__)) for members in groups.values()),
            key=lambda g: order[g[0]],
        )
    )


@pytest.fixture(scope="module")
async def canary_baseline() -> dict[str, Any]:
    conn = await raw_connection()
    try:
        names = await metadata_tables(conn)
        append_only = await _append_only_tables(conn)
        groups = Groups(
            reference=REFERENCE_TABLES,
            append_only=frozenset(append_only),
            components=_components(names, set(REFERENCE_TABLES) | append_only),
        )
        all_sequences = await sequences(conn)
        return {
            "groups": groups,
            "reference": await reference_rows(conn),
            "reference_sequences": {
                name: state
                for name, state in all_sequences.items()
                if state["owner"] and state["owner"][0] in REFERENCE_TABLES
            },
        }
    finally:
        await conn.close()


async def _fallback_insert(conn: asyncpg.Connection[asyncpg.Record], table: str) -> None:
    columns = await conn.fetch(
        """
        SELECT column_name, data_type FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = $1
          AND is_nullable = 'NO' AND column_default IS NULL AND is_identity = 'NO'
        ORDER BY ordinal_position
        """,
        table,
    )
    values = dict(_FALLBACK_VALUES.get(table, {}))
    for column in columns:
        name, data_type = column["column_name"], column["data_type"]
        if name not in values:
            if data_type not in _TYPE_DEFAULTS:
                raise AssertionError(f"canary_a cannot fill {table}.{name} ({data_type})")
            values[name] = _TYPE_DEFAULTS[data_type]
    if values:
        cols = ", ".join(f'"{name}"' for name in values)
        await conn.execute(f'INSERT INTO "{table}" ({cols}) VALUES ({", ".join(values.values())})')
    else:
        await conn.execute(f'INSERT INTO "{table}" DEFAULT VALUES')


# --- TM-01 -------------------------------------------------------------------------------------


async def test_canary_a_fills_every_group(
    client: httpx.AsyncClient, canary_baseline: dict[str, Any]
) -> None:
    groups: Groups = canary_baseline["groups"]
    headers = await owner_with_farm(client, "canary-tm01@farm.in")
    animal = await client.post(
        "/api/animals",
        json={
            "tag_number": "CANARY-1",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "tests-speed-01 canary",
        },
        headers=headers,
    )
    assert animal.status_code == 201, animal.text
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    finance = await client.post(
        "/api/finance/new",
        json={"date": yesterday, "type": "EXPENSE", "category": "FEED", "amount": 100.0},
        headers=headers,
    )
    assert finance.status_code == 201, finance.text
    tasks = await client.get("/api/tasks", headers=headers)
    assert tasks.status_code == 200, tasks.text

    conn = await raw_connection()
    try:
        counts = await row_counts(conn)
        filled: list[str] = []
        unfillable: list[str] = []
        targets = [tuple(sorted(groups.append_only)), *groups.components]
        for group in targets:
            if any(counts[t] for t in group):
                continue
            reasons: list[str] = []
            for table in group:  # the first table a type-default row can fill
                try:
                    await _fallback_insert(conn, table)
                except (asyncpg.PostgresError, AssertionError) as exc:
                    reasons.append(f"{table}: {exc}")
                    continue
                filled.append(table)
                break
            else:
                unfillable.append(f"{group[0]} ({len(group)} tables): {reasons}")
        assert unfillable == [], f"canary_a cannot fill these table groups: {unfillable}"
        for table in sorted(groups.reference):
            # Rewrite every reference row in place: new tuple versions, new ctids.
            await conn.execute(f'UPDATE "{table}" SET id = id')
        await conn.execute("SELECT setval('animals_id_seq', 2147483646)")
        counts = await row_counts(conn)
        empty = [group[0] for group in targets if not any(counts[t] for t in group)]
        assert empty == [], f"table groups still empty: {empty} (fallbacks used: {filled})"
        rewritten = await reference_rows(conn)
        moved = [t for t in groups.reference if rewritten[t] == canary_baseline["reference"][t]]
        assert moved == [], f"reference tables not rewritten: {moved}"
    finally:
        await conn.close()


async def test_canary_b_sees_none(canary_baseline: dict[str, Any]) -> None:
    conn = await raw_connection()
    try:
        counts = await row_counts(conn)
        sizes = await heap_sizes(conn)
        dirty = {
            t: (counts[t], sizes[t])
            for t in counts
            if t not in REFERENCE_TABLES and (counts[t] or sizes[t])
        }
        assert dirty == {}, f"tables not empty after the reset (rows, heap bytes): {dirty}"
        non_empty = {t for t, n in counts.items() if n}
        assert non_empty == set(REFERENCE_TABLES), non_empty
        tables = set(counts)
        reference_sequences: dict[str, Any] = {}
        for name, state in (await sequences(conn)).items():
            owner = state["owner"]
            assert owner is not None and owner[0] in tables, (
                f"sequence {name} is owned by no metadata column; TRUNCATE ... RESTART "
                "IDENTITY would not reset it"
            )
            if owner[0] in REFERENCE_TABLES:
                reference_sequences[name] = state
            else:
                assert (state["last_value"], state["is_called"]) == (state["start"], False), (
                    name,
                    state,
                )
        assert reference_sequences == canary_baseline["reference_sequences"]
        assert await reference_rows(conn) == canary_baseline["reference"]
    finally:
        await conn.close()


# --- TM-02 -------------------------------------------------------------------------------------


async def test_raw_canary_a_writes_outside_the_pool() -> None:
    conn = await raw_connection()
    try:
        await conn.execute(
            "INSERT INTO users (id, email, password_hash) VALUES (424242, 'raw-tm02@farm.in', 'x')"
        )
        await conn.fetchval("SELECT nextval('farms_id_seq')")
        await conn.execute(
            "UPDATE vaccine_templates SET name = name "
            "WHERE id = (SELECT min(id) FROM vaccine_templates)"
        )
        async with conn.transaction():
            await conn.execute(
                "SELECT id FROM bucket_definitions ORDER BY id LIMIT 1 FOR KEY SHARE"
            )
    finally:
        await conn.close()


async def test_raw_canary_b_sees_none(canary_baseline: dict[str, Any]) -> None:
    conn = await raw_connection()
    try:
        sizes = await heap_sizes(conn)
        assert {t: s for t, s in sizes.items() if t not in REFERENCE_TABLES and s} == {}
        for name, state in (await sequences(conn)).items():
            if state["owner"] and state["owner"][0] not in REFERENCE_TABLES:
                assert (state["last_value"], state["is_called"]) == (state["start"], False), name
        assert await reference_rows(conn) == canary_baseline["reference"]
    finally:
        await conn.close()


# --- TM-03 -------------------------------------------------------------------------------------


async def test_app_canary_a_leaves_state_on_its_app(client: httpx.AsyncClient) -> None:
    dirty_the_app(client, "tm03")
    response = await client.get("/__canary")
    assert response.status_code == 200
    assert response.json() == {"marker": "tm03"}


async def test_app_canary_b_gets_a_clean_app(client: httpx.AsyncClient) -> None:
    await assert_clean_app(client)


# --- TM-43 / TM-45 / TM-15: two nested children ------------------------------------------------


def _child_database(suffix: str) -> str:
    name = f"{TEST_DB}_{suffix}"
    if len(name.encode()) <= 63:
        return name
    digest = hashlib.sha1(TEST_DB.encode(), usedforsecurity=False).hexdigest()[:6]
    return f"{TEST_DB[:44]}_{digest}_test_{suffix}"


def _child_env(database: str, **extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"PYTEST_ADDOPTS", "PYTEST_VERSION", "PYTEST_CURRENT_TEST"}
        and not k.startswith(("COV_", "HERDLY_TEST_"))
    }
    env["GOATFARM_TEST_DB"] = database
    env.update(extra)
    return env


@dataclass(frozen=True)
class Outcome:
    result: str  # passed | failed | error | skipped
    message: str
    seconds: float
    properties: dict[str, str]


def _junit(path: Path) -> dict[str, Outcome]:
    outcomes: dict[str, Outcome] = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        name = f"{case.get('classname', '').rsplit('.', 1)[-1]}::{case.get('name')}"
        result, message = "passed", ""
        for tag in ("failure", "error", "skipped"):
            element = case.find(tag)
            if element is not None:
                result = {"failure": "failed"}.get(tag, tag)
                message = f"{element.get('message', '')}\n{element.text or ''}"
                break
        properties = {
            str(prop.get("name")): str(prop.get("value")) for prop in case.iter("property")
        }
        outcomes[name] = Outcome(result, message, float(case.get("time", "0")), properties)
    return outcomes


@pytest.fixture(scope="module")
def _child_defaults(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    junit = tmp_path_factory.mktemp("child_defaults") / "d.xml"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--junitxml={junit}",
            "tests/harness_canary_cases.py",
            "tests/harness_canary_cold_cases.py",
        ],
        cwd=BACKEND,
        env=_child_env(
            _child_database("cnd"), HERDLY_TEST_COLD_MODULES="tests.harness_canary_cold_cases"
        ),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    yield {"returncode": result.returncode, "output": result.stdout + result.stderr, "junit": junit}


@pytest.fixture(scope="module")
def _child_off(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    junit = tmp_path_factory.mktemp("child_off") / "o.xml"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--junitxml={junit}",
            "tests/harness_canary_cases.py",
        ],
        cwd=BACKEND,
        env=_child_env(_child_database("cno"), HERDLY_TEST_HARNESS_OFF="all"),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    yield {"returncode": result.returncode, "output": result.stdout + result.stderr, "junit": junit}


_CASES = "harness_canary_cases::"
_COLD = "harness_canary_cold_cases::"
_TM43_EXPECTED = {
    f"{_CASES}test_snapshot": "passed",
    f"{_CASES}test_case_a": "failed",
    f"{_CASES}test_case_b": "passed",
    f"{_CASES}test_case_c": "error",
    f"{_CASES}test_case_d": "passed",
    f"{_CASES}test_case_e": "error",
    f"{_CASES}test_case_f": "passed",
    f"{_CASES}test_case_g": "passed",
}
_TM45 = f"{_CASES}test_first_test_sees_post_reset_state"
_TM15 = {
    f"{_COLD}test_cold_module_runs_on_todays_path": "passed",
    f"{_COLD}test_the_reset_after_the_cold_test_was_full": "passed",
}


def _outcomes(child: dict[str, Any]) -> dict[str, Outcome]:
    assert child["junit"].exists(), child["output"][-6000:]
    return _junit(child["junit"])


def _assert_tm43(child: dict[str, Any], cold: bool) -> None:
    outcomes = _outcomes(child)
    expected_names = {*_TM43_EXPECTED, _TM45, *(_TM15 if cold else {})}
    assert set(outcomes) == expected_names, sorted(set(outcomes) ^ expected_names)
    actual = {name: outcomes[name].result for name in _TM43_EXPECTED}
    assert actual == _TM43_EXPECTED, child["output"][-8000:]
    assert "case_a fails on purpose" in outcomes[f"{_CASES}test_case_a"].message
    case_c = outcomes[f"{_CASES}test_case_c"]
    assert "setup" in case_c.message and "errors in setup on purpose" in case_c.message
    case_e = outcomes[f"{_CASES}test_case_e"]
    assert "teardown" in case_e.message, case_e.message
    assert "55P03" in case_e.message or "LockNotAvailable" in case_e.message, case_e.message
    assert 4.5 <= case_e.seconds <= 60, case_e.seconds
    assert child["returncode"] == 1, child["output"][-4000:]


def test_nested_canaries_with_the_levers_at_their_defaults(_child_defaults: dict[str, Any]) -> None:
    """TM-43: failing, setup-erroring, cross-loop and lock-leaking tests leave
    nothing behind, with every lever at its default."""
    _assert_tm43(_child_defaults, cold=True)


def test_nested_canaries_with_every_lever_off(_child_off: dict[str, Any]) -> None:
    """TM-43 with HERDLY_TEST_HARNESS_OFF=all."""
    _assert_tm43(_child_off, cold=False)


def test_the_first_test_of_a_process_sees_the_post_reset_state(
    _child_defaults: dict[str, Any], _child_off: dict[str, Any]
) -> None:
    """TM-45: the first database test of a fresh process, in both children,
    sees no row a migration inserted and start-state tenant sequences."""
    for child in (_child_defaults, _child_off):
        outcome = _outcomes(child)[_TM45]
        assert outcome.result == "passed", outcome.message[-3000:]


def test_a_cold_module_runs_on_todays_path(_child_defaults: dict[str, Any]) -> None:
    """TM-15 (nested part): a module named in HERDLY_TEST_COLD_MODULES gets the
    original PyJWT prepare_key, its own app and a full reset after it."""
    outcomes = _outcomes(_child_defaults)
    actual = {name: outcomes[name].result for name in _TM15}
    assert actual == _TM15, {name: outcomes[name].message[-2000:] for name in _TM15}
