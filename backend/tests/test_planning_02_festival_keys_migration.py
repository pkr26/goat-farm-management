"""Revision e3a5c7e9b1d4 (planning-02): the rollback path for the two new
sales keys.

planning-02 adds sales.festival_min_age_months and sales.festival_uplift_scope
to every simulation document. A document stored before them has no such keys
and reads the defaults (12 months, males) on its next load, so the upgrade has
nothing to rewrite. Every document this release saves carries both keys, and
the previous release's models forbid unknown keys: without the downgrade a
rollback would refuse every scenario and plan saved since. The downgrade
removes the two keys from every row of simulation_scenarios and planner_plans
and touches nothing else (the festival hold stays as saved: any whole number
0-12 is a valid hold for the previous release too).

The DB-level test runs the revision inside one connection transaction that is
rolled back; the suite's per-test TRUNCATE cleans up.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from app.db import get_engine
from app.simulation.assumptions import SimulationAssumptions
from tests.conftest import BACKEND_DIR, owner_with_farm

REVISION = "e3a5c7e9b1d4"
PARENT = "b8d0f2a4c6e1"
MIGRATION = BACKEND_DIR / "alembic" / "versions" / f"{REVISION}_festival_age_scope_keys.py"
KEYS = ("festival_min_age_months", "festival_uplift_scope")
TABLES = ("simulation_scenarios", "planner_plans")


def _load() -> ModuleType:
    spec = spec_from_file_location("festival_age_scope_keys", MIGRATION)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _migrate(connection: Connection, direction: str) -> None:
    migration = _load()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def test_the_revision_chains_onto_planning_01_and_is_restorable() -> None:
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


def _document(**sales: Any) -> dict[str, Any]:
    document = SimulationAssumptions().model_dump(mode="json")
    for key in KEYS:
        del document["sales"][key]
    document["sales"].update(sales)
    return document


CASES: dict[str, dict[str, Any]] = {
    # Stored by an older release: neither key.
    "older": _document(festival_hold_months=2),
    # Saved by this release with the defaults.
    "defaults": _document(festival_min_age_months=12, festival_uplift_scope="males"),
    # The owner's own choices, with a long hold.
    "own": _document(
        festival_min_age_months=0, festival_uplift_scope="all", festival_hold_months=7
    ),
    # One key only (a hand-written payload).
    "one_key": _document(festival_uplift_scope="all"),
}


def _rows(connection: Connection, table: str) -> dict[str, tuple[dict[str, Any], int]]:
    rows = connection.execute(text(f"SELECT name, assumptions::text, revision FROM {table}"))
    return {str(name): (json.loads(document), int(rev)) for name, document, rev in rows}


async def test_upgrade_rewrites_nothing_and_downgrade_strips_both_keys(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="festival-age-scope@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            for name, document in CASES.items():
                for table in TABLES:
                    planner = table == "planner_plans"
                    columns = "farm_id, name, notes, assumptions, revision" + (
                        ", start_year_month, targets" if planner else ""
                    )
                    values = ":farm, :name, '', CAST(:doc AS jsonb), 3" + (
                        ", '2026-08', '[]'::jsonb" if planner else ""
                    )
                    await connection.execute(
                        text(f"INSERT INTO {table} ({columns}) VALUES ({values})"),
                        {"farm": farm_id, "name": name, "doc": json.dumps(document)},
                    )
            before = {table: await connection.run_sync(_rows, table) for table in TABLES}
            await connection.run_sync(_migrate, "upgrade")
            for table in TABLES:
                assert await connection.run_sync(_rows, table) == before[table], table

            # Every stored document still loads, the older one with the
            # defaults: it re-prices under the age gate on its next run.
            older = SimulationAssumptions.model_validate(before["simulation_scenarios"]["older"][0])
            assert older.sales.festival_min_age_months == 12
            assert older.sales.festival_uplift_scope == "males"

            await connection.run_sync(_migrate, "downgrade")
            for table in TABLES:
                rows = await connection.run_sync(_rows, table)
                for name, document in CASES.items():
                    stripped = copy.deepcopy(document)
                    for key in KEYS:
                        stripped["sales"].pop(key, None)
                    stored, rev = rows[name]
                    # Only the two keys go; the hold and every other value
                    # stay as saved, and so does the revision.
                    assert stored == stripped, (table, name)
                    assert rev == 3, (table, name)
            # A second downgrade pass finds nothing left to strip.
            after = {table: await connection.run_sync(_rows, table) for table in TABLES}
            await connection.run_sync(_migrate, "downgrade")
            for table in TABLES:
                assert await connection.run_sync(_rows, table) == after[table], table
        finally:
            await transaction.rollback()


def test_the_revision_renders_offline() -> None:
    """``alembic downgrade --sql`` over just this revision emits the strip for
    both tables without a database; the upgrade renders no statement."""
    env = os.environ.copy()
    for direction, arguments in (
        ("upgrade", [f"{PARENT}:{REVISION}"]),
        ("downgrade", [f"{REVISION}:{PARENT}"]),
    ):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", direction, "--sql", *arguments],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        for table in TABLES:
            assert (f"UPDATE {table}" in result.stdout) == (direction == "downgrade"), (
                direction,
                table,
            )
        if direction == "downgrade":
            assert "#- '{sales,festival_min_age_months}'" in result.stdout
            assert "#- '{sales,festival_uplift_scope}'" in result.stdout
