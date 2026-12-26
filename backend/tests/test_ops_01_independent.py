"""Independent tests for ops-01: runtime database privileges (be-migrations-1,
ops-backup-recovery-11).

Written by the independent tester against what the implementer's own module
(test_db_privileges.py) does not exercise:

* a census of the migrated database itself, not only Base.metadata: every
  table and every sequence at head belongs to a runtime manifest, and each
  reconciled role holds exactly its manifest on every object (least
  privilege included: no TRUNCATE, no sequence UPDATE, no worker DELETE);
* the boot checks on the other things a login can lack (a sequence, the
  revision marker, schema USAGE), the singleton lease, "nothing written";
* the screening worker's error, retry, takeover, duplicate, sweep and budget
  paths under exactly its allowlist (the implementer ran one happy cycle);
* the repair promise: a no-op ``alembic upgrade head`` restores revoked
  grants with exactly the missing statements;
* the CI split-role job's own shell steps, run here against the local
  PostgreSQL, then the restored database served as the API login;
* a failed grant rolls the whole release back with it; the backup role is
  optional because provisioning's default privileges keep the dump whole;
* a dump carrying GRANTs and default privileges for roles the new server
  lacks restores; a restore login that is not a member of the owner role is
  refused before anything is created; an old-style restore is recovered by
  the documented REASSIGN OWNED remedy;
* the provisioning script refuses unsafe names and over-privileged runtime
  logins before it creates a database; the CLI never prints a password.

Roles are cluster-wide, so every role and database here is uniquely named,
created for the test and dropped afterwards. Nothing else is touched.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import getpass
import hashlib
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import httpx
import pytest
import yaml
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine

from app import db as db_module
from app.core.config import MigrationSettings, ScreeningWorkerSettings
from app.db_privileges import (
    SEQUENCE_PRIVILEGES,
    TABLE_DML,
    VERSION_TABLE,
    WORKER_TABLES,
    MissingRuntimePrivilegesError,
    PrivilegeGap,
    RoleKind,
    apply_runtime_role_grants,
    grant_statements,
    required_table_privileges,
    runtime_privilege_report,
)
from app.models import ScreeningContentClaim, ScreeningImage, ScreeningRun
from app.services.screening.pipeline import MAX_SCREENING_ATTEMPTS, run_screening_cycle
from app.services.screening.rotation import ProviderRotation
from app.services.screening.s3 import ScreeningStorage
from app.utils import today, utcnow

from .conftest import ADMIN_URL, BACKEND_DIR, TEST_DB, TEST_URL, database_direct_url
from .conftest import owner_with_farm as _owner_with_farm
from .settings_helpers import settings_from_input
from .test_deployment_artifacts import (
    _base_env,
    _install_mock_tools,
    _log_text,
    _run_restore,
    _write_checksum,
)
from .test_screening import (
    CountingProvider,
    FakeStorage,
    _cycle_settings,
    _jpeg_bytes,
)
from .type_helpers import json_object, json_objects, json_string

REPO_ROOT = BACKEND_DIR.parent
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
PROVISION_SQL = REPO_ROOT / "ops" / "db" / "provision_roles.sql"
PRIVILEGES_CLI = BACKEND_DIR / "scripts" / "db_privileges.py"
RESTORE_SCRIPT = BACKEND_DIR / "scripts" / "restore.sh"
SMOKE_SCRIPT = REPO_ROOT / ".github" / "scripts" / "split_role_smoke.py"
# The parent of the revision that creates tablet_devices: one step down drops a
# real table, one step up creates it again, as a release does.
BEFORE_TABLET_DEVICES = "d0e2f4a6b8c1"
# The release the failed-grant test lands (it creates tablet_devices): its
# deliberately failing upgrade targets this revision, never 'head', so a later
# revision's DDL (herd-round-deferrals-and-spacing's d4f6a8c0e2b5 adds foreign
# keys to animals) cannot fail it before the grant step it tests (RI7).
TABLET_DEVICES = "e7b9d1f3a5c8"
_ADMIN = urlsplit(ADMIN_URL)
DB_HOST = _ADMIN.hostname or "localhost"
DB_PORT = _ADMIN.port or 5432
TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
ALL_SEQUENCE_PRIVILEGES = ("USAGE", "SELECT", "UPDATE")
# The split-role CI job's steps that run shell commands against PostgreSQL, in
# order. The two set-up steps before them install the backend and a client.
CI_STEPS = (
    "Provision the four logins as production does",
    "Migrate as the NOSUPERUSER owner across a release that adds tables",
    "Each runtime login checks itself",
    "Serve the API as its own login through the flows the old grants broke",
    "Back up as the read-only backup login",
    "Restore into the fresh database as the migration login's member",
    "Migrate the restored database and check every login again",
)
CI_SETUP_STEPS = ("Install backend", "Use a PostgreSQL 16 client")
# The one line of the job that only a PostgreSQL 16 client passes; locally the
# client matches the local server instead (checked before the job runs).
CI_PG16_CLIENT_CHECK = "pg_dump --version | grep -q ' 16\\.'\n"


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
def _unique(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


async def _admin(statement: str, database: str | None = None) -> None:
    url = ADMIN_URL if database is None else database_direct_url(database)
    connection = await asyncpg.connect(url)
    try:
        await connection.execute(statement)
    finally:
        await connection.close()


async def _fetch(statement: str, *args: object, database: str = TEST_DB) -> list[asyncpg.Record]:
    connection = await asyncpg.connect(database_direct_url(database))
    try:
        return list(await connection.fetch(statement, *args))
    finally:
        await connection.close()


async def _drop_roles(names: Sequence[str], databases: Sequence[str] = (TEST_DB,)) -> None:
    rows = await _fetch(
        "SELECT rolname FROM pg_roles WHERE rolname::text = ANY($1::text[])", list(names)
    )
    existing = [str(row["rolname"]) for row in rows]
    if not existing:
        return
    # One role at a time: PostgreSQL 14 fails "DROP OWNED BY a, b" when a
    # default-privileges entry of one grants to the other.
    for database in databases:
        for name in existing:
            await _admin(f'DROP OWNED BY "{name}"', database)
    for name in existing:
        await _admin(f'DROP ROLE IF EXISTS "{name}"')


async def _drop_database(name: str) -> None:
    deadline = time.monotonic() + 2400
    while True:
        await _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        [row] = await _fetch(
            "SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = $1) "
            "OR EXISTS (SELECT 1 FROM pg_stat_activity WHERE pid <> pg_backend_pid() "
            "AND state = 'active' AND query ILIKE 'CREATE DATABASE%' "
            "AND position($1 in query) > 0) AS busy",
            name,
        )
        if not row["busy"]:
            return
        assert time.monotonic() < deadline, f"database {name} could not be dropped"
        await asyncio.sleep(1)


async def _role_exists(name: str) -> bool:
    rows = await _fetch("SELECT 1 FROM pg_roles WHERE rolname::text = $1::text", name)
    return bool(rows)


async def _database_exists(name: str) -> bool:
    rows = await _fetch("SELECT 1 FROM pg_database WHERE datname::text = $1::text", name)
    return bool(rows)


async def _has_in(database: str, role: str, privilege: str, relation: str) -> bool:
    function = "has_sequence_privilege" if relation.endswith("_seq") else "has_table_privilege"
    [row] = await _fetch(
        f"SELECT {function}($1, $2, $3) AS ok",
        role,
        f"public.{relation}",
        privilege,
        database=database,
    )
    return bool(row["ok"])


async def _revision(database: str) -> str:
    [row] = await _fetch("SELECT version_num FROM alembic_version", database=database)
    return str(row["version_num"])


async def _exists_in(database: str, relation: str) -> bool:
    [row] = await _fetch("SELECT to_regclass($1) IS NOT NULL AS ok", relation, database=database)
    return bool(row["ok"])


async def _public_relations(database: str = TEST_DB) -> dict[str, str]:
    rows = await _fetch(
        "SELECT c.relname, c.relkind::text AS kind FROM pg_class AS c "
        "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')",
        database=database,
    )
    return {str(row["relname"]): str(row["kind"]) for row in rows}


async def _owners(database: str) -> set[str]:
    rows = await _fetch(
        "SELECT DISTINCT pg_get_userbyid(c.relowner) AS owner FROM pg_class AS c "
        "JOIN pg_namespace AS n ON n.oid = c.relnamespace WHERE n.nspname = 'public'",
        database=database,
    )
    return {str(row["owner"]) for row in rows}


async def _sequence_owners(database: str = TEST_DB) -> dict[str, str]:
    """Each sequence in public -> the table whose serial/identity column owns it."""
    rows = await _fetch(
        "SELECT s.relname AS sequence, t.relname AS owner FROM pg_depend AS d "
        "JOIN pg_class AS s ON s.oid = d.objid AND s.relkind = 'S' "
        "JOIN pg_class AS t ON t.oid = d.refobjid "
        "JOIN pg_namespace AS n ON n.oid = s.relnamespace AND n.nspname = 'public' "
        "WHERE d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass "
        "AND d.deptype IN ('a', 'i')",
        database=database,
    )
    return {str(row["sequence"]): str(row["owner"]) for row in rows}


@dataclass(frozen=True)
class Roles:
    api: str
    worker: str
    backup: str

    def by_kind(self) -> dict[RoleKind, str]:
        return {"api": self.api, "worker": self.worker, "backup": self.backup}

    def env(self) -> dict[str, str]:
        return {
            "GOATFARM_DB_API_ROLE": self.api,
            "GOATFARM_DB_WORKER_ROLE": self.worker,
            "GOATFARM_DB_BACKUP_ROLE": self.backup,
        }

    def all(self) -> list[str]:
        return [self.api, self.worker, self.backup]


@pytest.fixture
async def roles() -> AsyncIterator[Roles]:
    stem = _unique("gfi")
    created = Roles(api=f"{stem}_api", worker=f"{stem}_worker", backup=f"{stem}_backup")
    for name in created.all():
        await _admin(f'CREATE ROLE "{name}" NOLOGIN')
    try:
        yield created
    finally:
        await _drop_roles(created.all())


def _role_engine(role: str, url: str = TEST_URL) -> AsyncEngine:
    """Every session of this engine runs as ``role`` (SET ROLE at connect)."""
    return _create_async_engine(url, connect_args={"server_settings": {"role": role}})


async def _reconcile(roles: Roles, *kinds: RoleKind) -> list[tuple[str, ...]]:
    wanted = {kind: roles.by_kind()[kind] for kind in kinds}
    async with db_module.get_engine().begin() as connection:
        results = await connection.run_sync(lambda sync: apply_runtime_role_grants(sync, wanted))
    return [result.statements for result in results]


@asynccontextmanager
async def _app_as(role: str) -> AsyncIterator[None]:
    """Point the API's own engine (requests, lifespan) at ``role``."""
    previous = db_module._engine, db_module._sessionmaker
    engine = _role_engine(role)
    db_module._engine = engine
    db_module._sessionmaker = async_sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False
    )
    try:
        yield
    finally:
        db_module._engine, db_module._sessionmaker = previous
        await engine.dispose()


async def _gaps_as(role: str, kind: RoleKind) -> list[PrivilegeGap]:
    engine = _role_engine(role)
    try:
        async with engine.connect() as connection:
            report = await connection.run_sync(lambda sync: runtime_privilege_report(sync, kind))
    finally:
        await engine.dispose()
    return list(report.gaps)


def _without_goatfarm_settings() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not name.startswith("GOATFARM_")}


def _alembic(
    *args: str, extra: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Alembic against the suite database, as the suite's own migration login."""
    env = {
        name: value
        for name, value in os.environ.items()
        if not (name.startswith("GOATFARM_DB_") and name.endswith("_ROLE"))
    }
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    env.update(extra or {})
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def _cli(*args: str, **settings: str) -> subprocess.CompletedProcess[str]:
    env = _without_goatfarm_settings()
    env["GOATFARM_ENVIRONMENT"] = "development"
    env["GOATFARM_DB_SSLMODE"] = "disable"
    env.update(settings)
    return subprocess.run(
        [sys.executable, str(PRIVILEGES_CLI), *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _grant_counts(output: str) -> dict[str, int]:
    """'Runtime role grants: api r +3, worker w +0' -> {'r': 3, 'w': 0} (last line)."""
    lines = [line for line in output.splitlines() if line.startswith("Runtime role grants: ")]
    assert lines, output
    counts: dict[str, int] = {}
    for kind_role_count in lines[-1].split(": ", 1)[1].split(" (")[0].split(", "):
        _kind, role, count = kind_role_count.split(" ")
        counts[role] = int(count.lstrip("+"))
    return counts


# ---------------------------------------------------------------------------
# The manifest against the migrated database itself
# ---------------------------------------------------------------------------
async def test_every_table_and_sequence_at_head_is_in_a_runtime_manifest() -> None:
    """The census runs on the database the whole chain built, not on the models:
    a table a revision creates without a model, or a free-standing sequence a
    default draws from, would leave the API login without it after a release."""
    relations = await _public_relations()
    tables = {name for name, kind in relations.items() if kind != "S"}
    sequences = {name for name, kind in relations.items() if kind == "S"}
    assert len(tables) > 50 and len(sequences) > 40

    api = required_table_privileges("api")
    assert set(api) == tables, {
        "in the database, not granted to the API": sorted(tables - set(api)),
        "in the manifest, not in the database": sorted(set(api) - tables),
    }
    assert set(required_table_privileges("backup", relations)) == tables

    # Every sequence is drawn by a serial/identity column of a table the API
    # inserts into, so the API's owned-sequence discovery reaches all of them.
    owner_of = await _sequence_owners()
    assert sorted(sequences - set(owner_of)) == [], "free-standing sequences the API never gets"
    for sequence, table in owner_of.items():
        assert "INSERT" in api[table], (sequence, table)

    # Every column default that draws a sequence draws one of those.
    defaults = await _fetch(
        "SELECT c.relname AS tbl, pg_get_expr(d.adbin, d.adrelid) AS expr "
        "FROM pg_attrdef AS d JOIN pg_class AS c ON c.oid = d.adrelid "
        "JOIN pg_namespace AS n ON n.oid = c.relnamespace AND n.nspname = 'public' "
        "WHERE pg_get_expr(d.adbin, d.adrelid) LIKE 'nextval(%'"
    )
    for row in defaults:
        drawn = re.search(r"nextval\('(?:public\.)?\"?([a-z0-9_]+)\"?'", str(row["expr"]))
        assert drawn is not None, row["expr"]
        assert owner_of.get(drawn.group(1)) == row["tbl"], (row["tbl"], row["expr"])

    # This run's own additions are covered, the void columns included.
    assert {"breeding_record_audit", "role_preset_changes", "tablet_devices"} <= set(api)
    void_columns = await _fetch(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'health_events' "
        "AND column_name IN ('voided_at', 'voided_by_id', 'void_reason')"
    )
    assert len(void_columns) == 3
    assert api["health_events"] == TABLE_DML


async def test_each_reconciled_role_holds_exactly_its_manifest_on_every_object(
    roles: Roles,
) -> None:
    """Least privilege on the whole database: the API gets DML (never TRUNCATE,
    REFERENCES or TRIGGER) and may draw but not reset sequences; the worker
    gets its allowlist and the sequences of the tables it inserts into, never
    DELETE; the backup login reads everything and writes nothing."""
    await _reconcile(roles, "api", "worker", "backup")
    rows = await _fetch(
        "SELECT r.role, c.relname, c.relkind::text AS kind, p.privilege, "
        "CASE WHEN c.relkind = 'S' THEN has_sequence_privilege(r.role, c.oid, p.privilege) "
        "ELSE has_table_privilege(r.role, c.oid, p.privilege) END AS ok "
        "FROM unnest($1::text[]) AS r(role) "
        "CROSS JOIN pg_class AS c "
        "JOIN pg_namespace AS n ON n.oid = c.relnamespace AND n.nspname = 'public' "
        "CROSS JOIN unnest($2::text[]) AS p(privilege) "
        "WHERE (c.relkind IN ('r', 'p') AND p.privilege = ANY($3::text[])) "
        "OR (c.relkind = 'S' AND p.privilege = ANY($4::text[]))",
        roles.all(),
        sorted(set(TABLE_PRIVILEGES) | set(ALL_SEQUENCE_PRIVILEGES)),
        list(TABLE_PRIVILEGES),
        list(ALL_SEQUENCE_PRIVILEGES),
    )
    held: dict[str, dict[str, set[str]]] = {role: {} for role in roles.all()}
    kinds: dict[str, str] = {}
    for row in rows:
        kinds[str(row["relname"])] = str(row["kind"])
        if row["ok"]:
            held[str(row["role"])].setdefault(str(row["relname"]), set()).add(str(row["privilege"]))
    tables = sorted(name for name, kind in kinds.items() if kind != "S")
    sequences = sorted(name for name, kind in kinds.items() if kind == "S")
    owner_of = await _sequence_owners()
    worker_sequences = {
        name for name in sequences if "INSERT" in WORKER_TABLES.get(owner_of[name], ())
    }

    expected_api = {table: set(TABLE_DML) for table in tables} | {VERSION_TABLE: {"SELECT"}}
    expected_api |= {sequence: set(SEQUENCE_PRIVILEGES) for sequence in sequences}
    assert held[roles.api] == expected_api

    expected_worker = {table: set(privileges) for table, privileges in WORKER_TABLES.items()}
    expected_worker |= {sequence: set(SEQUENCE_PRIVILEGES) for sequence in worker_sequences}
    assert held[roles.worker] == expected_worker
    assert worker_sequences == {
        "screening_images_id_seq",
        "screening_runs_id_seq",
        "screening_crops_id_seq",
        "screening_findings_id_seq",
        "screening_content_claims_id_seq",
    }

    expected_backup = {name: {"SELECT"} for name in [*tables, *sequences]}
    assert held[roles.backup] == expected_backup


# ---------------------------------------------------------------------------
# Boot checks: the other things a login can lack
# ---------------------------------------------------------------------------
async def test_the_api_refuses_a_missing_sequence_or_revision_marker_and_writes_nothing(
    roles: Roles, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The boot check reaches beyond tables: a sequence the API draws ids from
    and the revision marker a backup taken as the API must carry. It refuses
    before seeding or purging anything, and gives the singleton lease back so
    the fixed process can take it at once."""
    from app import main as main_module

    await _reconcile(roles, "api")
    await _admin(f'REVOKE USAGE ON SEQUENCE public.users_id_seq FROM "{roles.api}"', TEST_DB)
    await _admin(f'REVOKE SELECT ON TABLE public.alembic_version FROM "{roles.api}"', TEST_DB)
    assert sorted(await _gaps_as(roles.api, "api"), key=lambda gap: gap.name) == [
        PrivilegeGap("table", "alembic_version", ("SELECT",)),
        PrivilegeGap("sequence", "users_id_seq", ("USAGE",)),
    ]

    lease = object()
    acquired: list[object | None] = [lease]
    released: list[object | None] = []
    calls: list[str] = []

    async def acquire(_settings: object) -> object | None:
        return acquired[0]

    async def release(token: object | None) -> None:
        released.append(token)

    async def no_seed(_db: AsyncSession) -> None:
        calls.append("seed")

    async def no_purge(_db: AsyncSession, **_kwargs: object) -> int:
        calls.append("purge")
        return 0

    monkeypatch.setattr(main_module, "validate_jwt_keypair", lambda: None)
    monkeypatch.setattr(main_module, "prime_dummy_password_hash", lambda: None)
    monkeypatch.setattr(main_module, "prime_dummy_recovery_code_hash", lambda: None)
    monkeypatch.setattr(main_module, "_acquire_production_singleton_lease", acquire)
    monkeypatch.setattr(main_module, "_release_production_singleton_lease", release)
    monkeypatch.setattr(main_module, "seed_startup", no_seed)
    monkeypatch.setattr(main_module, "purge_expired_refresh_sessions", no_purge)
    caplog.set_level(logging.CRITICAL, logger="goatfarm")
    async with _app_as(roles.api):
        with pytest.raises(MissingRuntimePrivilegesError) as refused:
            async with main_module.lifespan(main_module.create_app()):
                raise AssertionError("the API must not serve without its grants")
    message = str(refused.value)
    assert "sequence users_id_seq: USAGE" in message
    assert "table alembic_version: SELECT" in message
    assert f"GOATFARM_DB_API_ROLE={roles.api}" in message
    assert "does not exist" not in message, "a grant gap is not a missing table"
    assert calls == [], "nothing is seeded or purged before the check passes"
    assert released == [lease], "the singleton lease is given back exactly once"
    assert "sequence users_id_seq: USAGE" in " ".join(r.getMessage() for r in caplog.records)

    # The migration's reconcile issues exactly the two missing GRANTs.
    assert await _reconcile(roles, "api") == [
        (
            f'GRANT SELECT ON TABLE "public"."alembic_version" TO "{roles.api}"',
            f'GRANT USAGE ON SEQUENCE "public"."users_id_seq" TO "{roles.api}"',
        )
    ]
    acquired[0] = None
    released.clear()
    async with _app_as(roles.api), main_module.lifespan(main_module.create_app()):
        assert calls == ["seed", "purge"]
    assert released == [None]


async def test_a_login_without_schema_usage_is_refused_and_the_migration_grants_it(
    roles: Roles,
) -> None:
    """A server provisioned with USAGE on schema public revoked from PUBLIC:
    the API login can hold every table and still reach none of them. The
    boot check names the schema, and the reconcile grants USAGE on it."""
    await _reconcile(roles, "api")
    await _admin("REVOKE USAGE ON SCHEMA public FROM PUBLIC", TEST_DB)
    try:
        assert await _gaps_as(roles.api, "api") == [PrivilegeGap("schema", "public", ("USAGE",))]
        async with db_module.get_engine().connect() as connection:
            statements = await connection.run_sync(
                lambda sync: grant_statements(sync, "api", roles.api)
            )
        assert statements == [f'GRANT USAGE ON SCHEMA "public" TO "{roles.api}"']
        assert await _reconcile(roles, "api") == [tuple(statements)]
        assert await _gaps_as(roles.api, "api") == []
    finally:
        await _admin("GRANT USAGE ON SCHEMA public TO PUBLIC", TEST_DB)


async def test_the_worker_refuses_to_start_when_a_sequence_grant_is_missing(
    roles: Roles, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app import worker

    await _reconcile(roles, "worker")
    await _admin(
        f'REVOKE USAGE ON SEQUENCE public.screening_findings_id_seq FROM "{roles.worker}"',
        TEST_DB,
    )
    settings = ScreeningWorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=TEST_URL,
        screening_enabled=True,
        s3_bucket="screening",
        s3_access_key_id=SecretStr("worker-access-key"),
        s3_secret_access_key=SecretStr("worker-secret-key"),
        screening_anthropic_api_key=SecretStr("provider-key"),
    )
    engine = _role_engine(roles.worker)
    heartbeats: list[str] = []
    cycles: list[bool] = []

    async def no_cycles(*_args: object) -> int:
        cycles.append(True)
        return 0

    monkeypatch.setattr(
        worker,
        "create_sessionmaker",
        lambda _settings: async_sessionmaker(bind=engine, expire_on_commit=False),
    )
    monkeypatch.setattr(worker, "_run_cycles", no_cycles)
    monkeypatch.setattr(
        worker, "_publish_heartbeat", lambda _settings, status, **_kwargs: heartbeats.append(status)
    )
    caplog.set_level(logging.CRITICAL, logger="goatfarm.screening-worker")
    try:
        assert await worker._run_loop(asyncio.Event(), settings) == 1
    finally:
        await engine.dispose()
    assert cycles == []
    assert heartbeats[-1] == "error"
    refusal = " ".join(record.getMessage() for record in caplog.records)
    assert "sequence screening_findings_id_seq: USAGE" in refusal
    # Only what it lacks: the worker is never asked for the API's tables.
    assert "animals" not in refusal and "users" not in refusal


# ---------------------------------------------------------------------------
# The screening worker's other paths, under exactly its allowlist
# ---------------------------------------------------------------------------
async def test_worker_error_retry_takeover_duplicate_sweep_and_budget_paths_fit_the_allowlist(
    client: httpx.AsyncClient, roles: Roles
) -> None:
    """Every cycle below runs as the worker login holding only its allowlist.
    A path that needed another table (or DELETE) would fail with permission
    denied: provider outage (error run, budget reservation), the abandoned
    upload's storage probe and the zombie sweep, the error retry after
    backoff, the takeover of a stalled owner's content claim, a duplicate
    upload and a farm over its daily call budget (its photo is ingested and
    deferred, screening-01)."""
    from app.services.screening.images import normalize_image

    owner = await _owner_with_farm(client, email="ops01-worker-paths@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    day = today()
    capture = day.isoformat()
    storage = FakeStorage()
    flaky_key = f"raw/{farm_id}/{capture}/BREEDING/flaky.jpg"
    abandoned_key = f"raw/{farm_id}/{capture}/abandoned.jpg"
    zombie_key = f"raw/{farm_id}/{capture}/BREEDING/zombie.jpg"
    storage.objects[flaky_key] = _jpeg_bytes(2000, 1000)
    storage.objects[zombie_key] = _jpeg_bytes(1000, 2000)
    stale = utcnow() - dt.timedelta(hours=3)
    async with db_module.get_sessionmaker()() as db:
        db.add_all(
            [
                ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket=storage.bucket,
                    s3_key=flaky_key,
                    captured_date=day,
                    status="PENDING",
                ),
                ScreeningImage(
                    farm_id=farm_id,
                    s3_bucket=storage.bucket,
                    s3_key=abandoned_key,
                    captured_date=day,
                    status="PENDING",
                    upload_content_type="image/jpeg",
                    upload_token=f"{7:032x}",
                    created_at=stale,
                    updated_at=stale,
                ),
                ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket=storage.bucket,
                    s3_key=zombie_key,
                    captured_date=day,
                    status="PROCESSING",
                    screening_attempts=MAX_SCREENING_ATTEMPTS,
                    created_at=stale,
                    updated_at=stale,
                ),
            ]
        )
        await db.commit()

    await _reconcile(roles, "worker")
    engine = _role_engine(roles.worker)
    worker_sessions = async_sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    store = cast(ScreeningStorage, storage)
    try:
        async with worker_sessions() as db:
            first = await run_screening_cycle(
                db,
                _cycle_settings(),
                store,
                ProviderRotation([CountingProvider(name="fake", fail=True)]),
            )
        # screening-01: the abandoned form is claimed and probed (no age-only
        # sweep); its storage miss is what ends it as 'never arrived'.
        assert (first.claimed, first.errors) == (2, 1), first
        assert (first.expired_uploads, first.terminated_processing) == (1, 1), first

        # As the farm's own API would: age the errored photo past the retry
        # backoff, and register a stalled owner's re-upload and a duplicate pair.
        stuck_key = f"raw/{farm_id}/{capture}/BREEDING/stuck.jpg"
        fresh_key = f"raw/{farm_id}/{capture}/BREEDING/retry.jpg"
        twin_a = f"raw/{farm_id}/{capture}/BREEDING/twin-a.jpg"
        twin_b = f"raw/{farm_id}/{capture}/BREEDING/twin-b.jpg"
        takeover_blob = _jpeg_bytes(1200, 600)
        storage.objects[fresh_key] = takeover_blob
        storage.objects[twin_a] = storage.objects[twin_b] = _jpeg_bytes(900, 1800)
        digest = normalize_image(takeover_blob, 1_568, "image/jpeg").sha256
        async with db_module.get_sessionmaker()() as db:
            flaky = (
                await db.execute(select(ScreeningImage).where(ScreeningImage.s3_key == flaky_key))
            ).scalar_one()
            flaky.created_at -= dt.timedelta(hours=2)
            flaky.updated_at -= dt.timedelta(hours=2)
            for run in (
                await db.execute(select(ScreeningRun).where(ScreeningRun.image_id == flaky.id))
            ).scalars():
                run.created_at -= dt.timedelta(hours=2)
            stuck = ScreeningImage(
                farm_id=farm_id,
                bucket="BREEDING",
                s3_bucket=storage.bucket,
                s3_key=stuck_key,
                captured_date=day,
                status="ERROR",
                error="provider outage",
                sha256=digest,
                created_at=utcnow() - dt.timedelta(hours=2),
                updated_at=utcnow() - dt.timedelta(minutes=2),
            )
            db.add(stuck)
            await db.flush()
            db.add(ScreeningContentClaim(farm_id=farm_id, image_id=stuck.id, sha256=digest))
            db.add_all(
                [
                    ScreeningImage(
                        farm_id=farm_id,
                        bucket="BREEDING",
                        s3_bucket=storage.bucket,
                        s3_key=key,
                        captured_date=day,
                        status="PENDING",
                    )
                    for key in (fresh_key, twin_a, twin_b)
                ]
            )
            await db.commit()

        async with worker_sessions() as db:
            second = await run_screening_cycle(
                db, _cycle_settings(), store, ProviderRotation([CountingProvider(name="fake")])
            )
        assert second.errors == 0, second
        assert second.retried_errors == 1, second

        # A farm over its daily call budget: a new photo is ingested (stored and
        # sanitised, no provider call) and parked Pending (screening-01).
        late_key = f"raw/{farm_id}/{capture}/BREEDING/late.jpg"
        storage.objects[late_key] = _jpeg_bytes(1500, 1000)
        async with db_module.get_sessionmaker()() as db:
            db.add(
                ScreeningImage(
                    farm_id=farm_id,
                    bucket="BREEDING",
                    s3_bucket=storage.bucket,
                    s3_key=late_key,
                    captured_date=day,
                    status="PENDING",
                )
            )
            await db.commit()
        capped = _cycle_settings()
        capped.screening_daily_call_budget_per_farm = 1
        async with worker_sessions() as db:
            third = await run_screening_cycle(
                db, capped, store, ProviderRotation([CountingProvider(name="fake")])
            )
        assert (third.claimed, third.errors, third.budget_deferred) == (1, 0, 1), third
    finally:
        await engine.dispose()

    async with db_module.get_sessionmaker()() as db:
        images = {
            image.s3_key: image for image in (await db.execute(select(ScreeningImage))).scalars()
        }
        claim = (
            await db.execute(
                select(ScreeningContentClaim.image_id).where(ScreeningContentClaim.sha256 == digest)
            )
        ).scalar_one()
    assert images[abandoned_key].status == "SKIPPED"
    assert images[zombie_key].status == "ERROR"
    assert images[flaky_key].status == "FLAGGED"
    assert images[stuck_key].status == "SKIPPED"
    assert "superseded" in (images[stuck_key].error or "")
    assert images[fresh_key].status in {"HEALTHY", "FLAGGED"}
    assert claim == images[fresh_key].id
    twins = sorted([images[twin_a].status, images[twin_b].status])
    assert twins == ["HEALTHY", "SKIPPED"], twins
    skipped_twin = images[twin_a] if images[twin_a].status == "SKIPPED" else images[twin_b]
    assert "duplicate" in (skipped_twin.error or "")
    assert images[late_key].status == "PENDING"
    assert images[late_key].screening_attempts == 0
    assert images[late_key].error is None
    assert images[late_key].normalized_key is not None


# ---------------------------------------------------------------------------
# Alembic: the repair promise and the production refusals
# ---------------------------------------------------------------------------
async def test_a_no_op_upgrade_repairs_revoked_grants_with_exactly_the_missing_statements(
    roles: Roles,
) -> None:
    """ops-01 'Data / migration': an existing database is repaired by the next
    `alembic upgrade head` run with the role names, even with no revision
    pending, and it grants only what is missing."""
    await db_module.get_engine().dispose()
    first = _alembic("upgrade", "head", extra=roles.env())
    assert first.returncode == 0, first.stdout + first.stderr
    granted = _grant_counts(first.stdout + first.stderr)
    assert granted[roles.api] > 100 and granted[roles.worker] > 10 and granted[roles.backup] > 90

    await _admin(f'REVOKE INSERT ON TABLE public.security_events FROM "{roles.api}"', TEST_DB)
    await _admin(
        f'REVOKE USAGE ON SEQUENCE public.tablet_devices_id_seq FROM "{roles.api}"', TEST_DB
    )
    await _admin(f'REVOKE UPDATE ON TABLE public.screening_images FROM "{roles.worker}"', TEST_DB)
    await _admin(f'REVOKE SELECT ON TABLE public.alembic_version FROM "{roles.backup}"', TEST_DB)
    assert not await _has_in(TEST_DB, roles.api, "INSERT", "security_events")

    repaired = _alembic("upgrade", "head", extra=roles.env())
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert _grant_counts(repaired.stdout + repaired.stderr) == {
        roles.api: 2,
        roles.worker: 1,
        roles.backup: 1,
    }
    assert await _has_in(TEST_DB, roles.api, "INSERT", "security_events")
    assert await _has_in(TEST_DB, roles.api, "USAGE", "tablet_devices_id_seq")
    assert await _has_in(TEST_DB, roles.worker, "UPDATE", "screening_images")
    assert await _has_in(TEST_DB, roles.backup, "SELECT", "alembic_version")

    again = _alembic("upgrade", "head", extra=roles.env())
    assert again.returncode == 0, again.stdout + again.stderr
    assert set(_grant_counts(again.stdout + again.stderr).values()) == {0}


def _production_alembic(*args: str, **settings: str) -> subprocess.CompletedProcess[str]:
    env = _without_goatfarm_settings()
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "production",
            "GOATFARM_DB_SSLMODE": "verify-full",
            "GOATFARM_MIGRATION_DATABASE_URL": (
                "postgresql+asyncpg://goatfarm_migrate@db.invalid:5432/goatfarm"
            ),
        }
    )
    env.update(settings)
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def test_production_refuses_downgrades_and_partial_role_names_before_connecting() -> None:
    """The refusal covers every schema-changing command (a downgrade too) and
    names exactly the missing setting; an unresolvable host proves it comes
    before any connection. Inspection is not refused by the role rule."""
    downgrade = _production_alembic("downgrade", "-1")
    assert downgrade.returncode != 0
    assert (
        "Refusing production migration: set GOATFARM_DB_API_ROLE, GOATFARM_DB_WORKER_ROLE"
        in downgrade.stderr
    ), downgrade.stderr

    worker_only = _production_alembic("upgrade", "head", GOATFARM_DB_WORKER_ROLE="goatfarm_worker")
    assert worker_only.returncode != 0
    assert "Refusing production migration: set GOATFARM_DB_API_ROLE so every" in (
        worker_only.stderr
    ), worker_only.stderr

    unsafe = _production_alembic(
        "upgrade",
        "head",
        GOATFARM_DB_API_ROLE="goatfarm_api",
        GOATFARM_DB_WORKER_ROLE="goatfarm_api",
    )
    assert unsafe.returncode != 0
    assert "GOATFARM_DB_API_ROLE and GOATFARM_DB_WORKER_ROLE name the same role" in unsafe.stderr

    inspection = _production_alembic("current")
    assert "Refusing production migration" not in inspection.stderr


def test_offline_sql_grants_nothing_and_the_repair_shares_the_writer_lock() -> None:
    """Offline `--sql` output is applied by hand, so it must carry no GRANT
    (the docs send its operator to `db_privileges.py apply`), and that repair
    must take the same advisory lock as Alembic and restore.sh."""
    env = _without_goatfarm_settings()
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_DB_API_ROLE": "goatfarm_api",
            "GOATFARM_DB_WORKER_ROLE": "goatfarm_worker",
            "GOATFARM_DB_BACKUP_ROLE": "goatfarm_backup",
        }
    )
    rendered = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", f"{BEFORE_TABLET_DEVICES}:head", "--sql"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert rendered.returncode == 0, rendered.stderr
    assert "CREATE TABLE tablet_devices" in rendered.stdout
    assert "GRANT" not in rendered.stdout.upper()

    from app.db_privileges import RELEASE_WRITER_ADVISORY_LOCK_ID

    alembic_env = (BACKEND_DIR / "alembic" / "env.py").read_text()
    [alembic_lock] = re.findall(r"^RELEASE_WRITER_ADVISORY_LOCK_ID = (\d+)$", alembic_env, re.M)
    restore_locks = set(
        re.findall(r"pg_try_advisory_xact_lock\((\d+)\)", RESTORE_SCRIPT.read_text())
    )
    assert {int(alembic_lock), *map(int, restore_locks)} == {RELEASE_WRITER_ADVISORY_LOCK_ID}


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("db_worker_role", "Goatfarm_worker"),
        ("db_worker_role", "goatfarm-worker"),
        ("db_backup_role", 'goatfarm"backup'),
        ("db_backup_role", "goatfarm_backup\n"),
        ("db_backup_role", "a" * 64),
    ],
)
def test_migration_settings_refuse_unsafe_worker_and_backup_role_names(
    setting: str, value: str
) -> None:
    name = f"GOATFARM_{setting.upper()}"
    with pytest.raises(ValueError, match=f"{name} must be a plain lower-case"):
        settings_from_input(
            MigrationSettings,
            {"db_api_role": "goatfarm_api", "db_worker_role": "goatfarm_worker", setting: value},
            env_file=None,
        )


def test_migration_settings_refuse_one_role_for_the_worker_and_the_backup() -> None:
    with pytest.raises(
        ValueError, match="GOATFARM_DB_WORKER_ROLE and GOATFARM_DB_BACKUP_ROLE name the same"
    ):
        settings_from_input(
            MigrationSettings,
            {
                "db_api_role": "goatfarm_api",
                "db_worker_role": "goatfarm_shared",
                "db_backup_role": "goatfarm_shared",
            },
            env_file=None,
        )


# ---------------------------------------------------------------------------
# restore.sh: the owner role's edges (mocked tools, no database)
# ---------------------------------------------------------------------------
def _mock_restore(
    tmp_path: Path, owner: str | None
) -> tuple[subprocess.CompletedProcess[str], str]:
    mock_bin = _install_mock_tools(tmp_path)
    env = _base_env(tmp_path, mock_bin)
    if owner is not None:
        env["GOATFARM_RESTORE_OWNER_ROLE"] = owner
    archive = tmp_path / "goatfarm.dump"
    archive.write_bytes(b"archive")
    _write_checksum(archive)
    result = _run_restore(archive, env)
    return result, _log_text(env)


def test_restore_accepts_the_longest_plain_owner_name(tmp_path: Path) -> None:
    owner = "g" * 63
    result, log = _mock_restore(tmp_path, owner)
    assert result.returncode == 0, result.stderr
    assert f'SET LOCAL ROLE \\"{owner}\\"' in log
    assert result.stdout.strip().endswith(f"objects owned by {owner}")


def test_restore_treats_an_empty_owner_role_as_unset(tmp_path: Path) -> None:
    result, log = _mock_restore(tmp_path, "")
    assert result.returncode == 0, result.stderr
    assert "SET LOCAL ROLE" not in log
    assert result.stdout.strip().endswith("objects owned by the restoring login")


@pytest.mark.parametrize(
    "owner",
    ["g" * 64, "goatfarm_migrate\n", " goatfarm_migrate", "goatfarm-migrate", "goatfarm_mígrate"],
)
def test_restore_refuses_other_unsafe_owner_names_before_any_tool_runs(
    tmp_path: Path, owner: str
) -> None:
    result, log = _mock_restore(tmp_path, owner)
    assert result.returncode == 2
    assert "GOATFARM_RESTORE_OWNER_ROLE must be a plain lower-case role name" in result.stderr
    assert '"tool": "psql"' not in log
    assert '"tool": "pg_restore"' not in log


# ---------------------------------------------------------------------------
# The provisioning script: refusals before it creates a database
# ---------------------------------------------------------------------------
def _client_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        pytest.skip(f"{name} is not installed")
    return path


def _provision(**names: str) -> subprocess.CompletedProcess[str]:
    variables: list[str] = []
    for name, value in names.items():
        variables += ["-v", f"{name}={value}"]
    return subprocess.run(
        [
            _client_tool("psql"),
            "--no-psqlrc",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-d",
            ADMIN_URL,
            *variables,
            "-f",
            str(PROVISION_SQL),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=2400,
    )


def _provision_names(stem: str) -> dict[str, str]:
    return {
        "database": f"{stem}_test",
        "migrate_role": f"{stem}_migrate",
        "api_role": f"{stem}_api",
        "worker_role": f"{stem}_worker",
        "backup_role": f"{stem}_backup",
    }


_NOT_PLAIN = "is not a plain lower-case name"
_SHARED = "the four logins need four different names"


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("worker shares the API login", _SHARED),
        ("backup shares the migration login", _SHARED),
        ("upper case", _NOT_PLAIN),
        ("quote injection", _NOT_PLAIN),
        ("64 characters", _NOT_PLAIN),
        ("database name", _NOT_PLAIN),
    ],
)
async def test_provisioning_refuses_unsafe_or_shared_names_before_creating_anything(
    case: str, message: str
) -> None:
    names = _provision_names(_unique("gfn"))
    overrides = {
        "worker shares the API login": {"worker_role": names["api_role"]},
        "backup shares the migration login": {"backup_role": names["migrate_role"]},
        "upper case": {"api_role": "Gfp_Upper"},
        "quote injection": {"worker_role": 'x"; DROP ROLE postgres; --'},
        "64 characters": {"backup_role": "b" * 64},
        "database name": {"database": "Goat-Farm"},
    }
    names |= overrides[case]
    logins = [names[key] for key in ("migrate_role", "api_role", "worker_role", "backup_role")]
    try:
        result = await asyncio.to_thread(_provision, **names)
        assert result.returncode != 0, result.stdout
        assert message in result.stderr, result.stderr
        for login in logins:
            assert not await _role_exists(login), login
        assert not await _database_exists(names["database"])
    finally:
        await _drop_roles(logins, databases=())


async def test_provisioning_refuses_an_over_privileged_runtime_login_before_the_database() -> None:
    names = _provision_names(_unique("gfc"))
    await _admin(f'CREATE ROLE "{names["api_role"]}" LOGIN CREATEDB')
    logins = [names[key] for key in ("migrate_role", "api_role", "worker_role", "backup_role")]
    try:
        result = await asyncio.to_thread(_provision, **names)
        assert result.returncode != 0, result.stdout
        assert "has superuser, CREATEROLE, CREATEDB or BYPASSRLS rights" in result.stderr
        assert not await _database_exists(names["database"])
    finally:
        await _drop_database(names["database"])
        await _drop_roles(logins, databases=())


# ---------------------------------------------------------------------------
# The operator CLI
# ---------------------------------------------------------------------------
def test_the_cli_never_prints_a_database_password() -> None:
    secret = f"Ops01Secret{uuid4().hex}"
    urls = [
        f"postgresql+asyncpg://gfi_cli:{secret}@127.0.0.1:1/ops01_cli_test",
        f"postgresql+asyncpg://gfi_cli:{secret}@127.0.0.1:notaport/ops01_cli_test",
        f"postgresql+asyncpg://gfi_cli:{secret}@[::1/ops01_cli_test",
        f"postgresql+asyncpg://gfi_cli_nobody:{secret}@{DB_HOST}:{DB_PORT}/postgres",
    ]
    for url in urls:
        for result in (
            _cli("verify", "--kind", "api", GOATFARM_DATABASE_URL=url),
            _cli("verify", GOATFARM_MIGRATION_DATABASE_URL=url, GOATFARM_DB_API_ROLE="gfi_cli"),
            _cli("apply", GOATFARM_MIGRATION_DATABASE_URL=url, GOATFARM_DB_API_ROLE="gfi_cli"),
        ):
            assert result.returncode == 2, (url, result.stdout, result.stderr)
            assert secret not in result.stdout + result.stderr, (url, result.stderr)


def test_the_cli_refuses_a_role_without_a_kind_and_a_role_that_does_not_exist() -> None:
    no_kind = _cli("verify", "--role", "goatfarm_api", GOATFARM_MIGRATION_DATABASE_URL=TEST_URL)
    assert no_kind.returncode == 2
    assert "--role needs --kind" in no_kind.stderr

    ghost = _unique("gfm")
    missing = _cli(
        "verify", "--kind", "worker", "--role", ghost, GOATFARM_MIGRATION_DATABASE_URL=TEST_URL
    )
    assert missing.returncode == 2, missing.stdout + missing.stderr
    assert f"{ghost} names a role that does not exist" in missing.stderr


# ---------------------------------------------------------------------------
# The CI split-role job, run here, and the topology it leaves behind
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CiNames:
    stem: str

    @property
    def split_db(self) -> str:
        return f"{self.stem}_split_test"

    @property
    def restore_db(self) -> str:
        return f"{self.stem}_restore_test"

    @property
    def migrate(self) -> str:
        return f"{self.stem}_migrate"

    @property
    def roles(self) -> Roles:
        return Roles(
            api=f"{self.stem}_api", worker=f"{self.stem}_worker", backup=f"{self.stem}_backup"
        )

    @property
    def restore_login(self) -> str:
        return f"{self.stem}_restorer"

    def logins(self) -> list[str]:
        return [self.restore_login, *self.roles.all(), self.migrate]


@dataclass(frozen=True)
class CiStep:
    name: str
    returncode: int
    output: str


@dataclass
class CiTopology:
    names: CiNames
    steps: list[CiStep] = field(default_factory=list)
    extra_databases: list[str] = field(default_factory=list)
    extra_roles: list[str] = field(default_factory=list)

    def healthy(self) -> None:
        if [step.name for step in self.steps] != list(CI_STEPS) or any(
            step.returncode for step in self.steps
        ):
            pytest.fail("the CI split-role job did not run green here; see its own test")


def _ci_job() -> dict[str, object]:
    workflow = json_object(yaml.load(CI_WORKFLOW.read_text(), Loader=yaml.BaseLoader))
    return json_object(json_object(workflow["jobs"])["split-role-topology"])


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _login_url(login: str, database: str, scheme: str = "postgresql+asyncpg") -> str:
    return f"{scheme}://{login}@{DB_HOST}:{DB_PORT}/{database}"


def _run_ci_split_role_job(names: CiNames, runner_temp: Path) -> list[CiStep]:
    """Run the job's own shell steps, as GitHub runs them, against this server.

    Adapted only where the runner differs: unique names (roles are cluster
    wide), this server's address and superuser, a free port for uvicorn and a
    longer readiness wait on a loaded machine, and no PostgreSQL 16 client
    check (the caller checked the client can dump this server). The set-up
    steps (install the backend, apt-get a client) are this interpreter and
    this machine's tools.
    """
    job = _ci_job()
    steps = json_objects(job["steps"])
    runnable = [step for step in steps if "run" in step]
    assert [json_string(step["name"]) for step in runnable] == [*CI_SETUP_STEPS, *CI_STEPS]
    port = _free_port()
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("GOATFARM_", "PG"))
    }
    env.update({name: json_string(value) for name, value in json_object(job["env"]).items()})
    env.update(
        {
            "PGHOST": DB_HOST,
            "PGPORT": str(DB_PORT),
            "PGUSER": _ADMIN.username or getpass.getuser(),
            "SPLIT_DB": names.split_db,
            "RESTORE_DB": names.restore_db,
            "MIGRATE_ROLE": names.migrate,
            "API_ROLE": names.roles.api,
            "WORKER_ROLE": names.roles.worker,
            "BACKUP_ROLE": names.roles.backup,
            "RESTORE_LOGIN": names.restore_login,
            "RUNNER_TEMP": str(runner_temp),
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        }
    )
    if _ADMIN.password:
        env["PGPASSWORD"] = _ADMIN.password
    results: list[CiStep] = []
    for step in runnable[len(CI_SETUP_STEPS) :]:
        name = json_string(step["name"])
        script = json_string(step["run"])
        if name == CI_STEPS[0]:
            assert CI_PG16_CLIENT_CHECK in script
            script = script.replace(CI_PG16_CLIENT_CHECK, "")
        if name == CI_STEPS[3]:
            # A dedicated runner starts uvicorn well inside a minute; a local
            # machine running the sharded suite beside it may not.
            assert "$(seq 1 60)" in script and '"$attempt" -eq 60 ]' in script, script
            script = script.replace("$(seq 1 60)", "$(seq 1 300)").replace(
                '"$attempt" -eq 60 ]', '"$attempt" -eq 300 ]'
            )
            assert "--port 8000" in script and "http://127.0.0.1:8000/readyz" in script
            script = script.replace("8000", str(port))
        working_directory = REPO_ROOT / json_string(step.get("working-directory", "."))
        completed = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            cwd=working_directory,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=2400,
        )
        results.append(CiStep(name, completed.returncode, completed.stdout + completed.stderr))
        if completed.returncode:
            break
    return results


def _server_major() -> int:
    completed = subprocess.run(
        [_client_tool("psql"), "-X", "-At", "-d", ADMIN_URL, "-c", "SHOW server_version_num"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return int(completed.stdout.strip()) // 10000


def _client_major(tool: str) -> int:
    completed = subprocess.run(
        [_client_tool(tool), "--version"], capture_output=True, text=True, check=True, timeout=60
    )
    found = re.search(r"\)\s+(\d+)", completed.stdout)
    assert found is not None, completed.stdout
    return int(found.group(1))


def _passwordless_login_works(login: str) -> bool:
    env = {name: value for name, value in os.environ.items() if not name.startswith("PG")}
    completed = subprocess.run(
        [
            _client_tool("psql"),
            "-X",
            "-At",
            "-h",
            DB_HOST,
            "-p",
            str(DB_PORT),
            "-U",
            login,
            "-d",
            "postgres",
            "-c",
            "SELECT 1",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    return completed.returncode == 0


@pytest.fixture(scope="module")
async def ci_topology(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[CiTopology]:
    for tool in ("bash", "curl", "psql", "pg_dump", "pg_restore"):
        _client_tool(tool)
    if _client_major("pg_dump") < await asyncio.to_thread(_server_major):
        pytest.skip("pg_dump is older than the server and cannot dump it")
    probe = _unique("gfq")
    await _admin(f'CREATE ROLE "{probe}" LOGIN')
    try:
        if not await asyncio.to_thread(_passwordless_login_works, probe):
            pytest.skip("the CI job's logins need trust authentication, as CI's service has")
    finally:
        await _admin(f'DROP ROLE "{probe}"')
    topology = CiTopology(CiNames(_unique("gfci")))
    try:
        topology.steps.extend(
            await asyncio.to_thread(
                _run_ci_split_role_job,
                topology.names,
                tmp_path_factory.mktemp("ops01-ci-runner"),
            )
        )
        yield topology
    finally:
        names = topology.names
        for database in [*topology.extra_databases, names.split_db, names.restore_db]:
            await _drop_database(database)
        await _drop_roles([*topology.extra_roles, *names.logins()], databases=())


def _alembic_as_owner(
    names: CiNames, database: str, *args: str, roles: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    env = _without_goatfarm_settings()
    url = _login_url(names.migrate, database)
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_DB_SSLMODE": "disable",
            "GOATFARM_DATABASE_URL": url,
            "GOATFARM_MIGRATION_DATABASE_URL": url,
            "GOATFARM_MIGRATION_WRITES_QUIESCED": "true",
            **roles,
        }
    )
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=2400,
    )


def _pg_dump_as(login: str, database: str, archive: Path) -> subprocess.CompletedProcess[str]:
    """pg_dump with backup.sh's own flags."""
    return subprocess.run(
        [
            _client_tool("pg_dump"),
            "--format=custom",
            "--no-owner",
            "--no-password",
            f"--file={archive}",
            f"--dbname={_login_url(login, database, 'postgresql')}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def _restore_as(
    archive: Path, login: str, database: str, owner_role: str | None, temporary: Path
) -> subprocess.CompletedProcess[str]:
    temporary.mkdir(exist_ok=True)
    env = _without_goatfarm_settings()
    env.update(
        {
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_DB_SSLMODE": "disable",
            "GOATFARM_RESTORE_DATABASE_URL": _login_url(login, database),
            "GOATFARM_RESTORE_CONFIRM": database,
            "TMPDIR": str(temporary),
        }
    )
    if owner_role is not None:
        env["GOATFARM_RESTORE_OWNER_ROLE"] = owner_role
    return subprocess.run(
        ["bash", str(RESTORE_SCRIPT), str(archive)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def _render_archive(archive: Path) -> str:
    completed = subprocess.run(
        [_client_tool("pg_restore"), "--file=-", str(archive)],
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    )
    return completed.stdout


def _write_sidecar(archive: Path) -> None:
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(archive.name + ".sha256").write_text(f"{digest}  {archive.name}\n")


async def test_the_ci_split_role_job_runs_green_against_a_real_server(
    ci_topology: CiTopology,
) -> None:
    """The job is the plan's central proof and only CI can run it there. Its
    own shell steps, run here: provisioning, the NOSUPERUSER owner migrating
    across f6c0e4f8b3d1's new tables, each login checking itself, the API
    served as its login through the smoke, backup.sh as the backup login, a
    restore through a member login into the second database, and the
    post-restore migration and checks."""
    for step in ci_topology.steps:
        assert step.returncode == 0, f"{step.name}:\n{step.output[-6000:]}"
    assert [step.name for step in ci_topology.steps] == list(CI_STEPS)
    outputs = {step.name: step.output for step in ci_topology.steps}
    names = ci_topology.names
    roles = names.roles

    migrated = outputs[CI_STEPS[1]]
    runs = [line for line in migrated.splitlines() if line.startswith("Runtime role grants: ")]
    assert len(runs) == 2, migrated
    # The second run crossed the release that adds the screening budget and
    # reservation tables and granted them to the worker as it went.
    assert _grant_counts(runs[1])[roles.worker] >= 2, runs
    assert _grant_counts(runs[1])[roles.api] > 0, runs
    for kind, login in roles.by_kind().items():
        assert f"{login}: every privilege the {kind} login needs is granted" in outputs[CI_STEPS[2]]
    served = outputs[CI_STEPS[3]]
    for line in (
        "ok: create farm: 201",
        "ok: tablet PIN sign-in: 200",
        "ok: enrol a shared tablet",
    ):
        assert line in served, served
    assert "backup complete" in outputs[CI_STEPS[4]]
    assert f"objects owned by {names.migrate}" in outputs[CI_STEPS[5]]
    final = outputs[CI_STEPS[6]]
    for kind, login in roles.by_kind().items():
        assert f"{login} ({kind}): every privilege it needs is granted" in final
        assert f"{login}: every privilege the {kind} login needs is granted" in final

    for database in (names.split_db, names.restore_db):
        assert await _owners(database) == {names.migrate}, database
        assert await _has_in(database, roles.worker, "INSERT", "screening_call_reservations")
        assert not await _has_in(database, roles.worker, "SELECT", "users")
        assert not await _has_in(database, roles.backup, "INSERT", "animals")


async def test_the_restored_database_serves_the_api_login_through_the_smoke(
    ci_topology: CiTopology,
) -> None:
    """ops-backup-recovery-11: after the cutover the restored service used not
    to come up at all. Serve the API as its own login on the restored
    database and run CI's smoke there: register, farm (trigger), password
    change, PIN worker, tablet PIN sign-in and enrolment."""
    ci_topology.healthy()
    names = ci_topology.names
    port = _free_port()
    env = _without_goatfarm_settings()
    env.update(
        {
            "GOATFARM_DATABASE_URL": _login_url(names.roles.api, names.restore_db),
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_DB_SSLMODE": "disable",
            "GOATFARM_AUTH_RATE_LIMIT_ENABLED": "false",
            "GOATFARM_WORKER_ROSTER_ENABLED": "true",
        }
    )
    smoke = await asyncio.to_thread(_serve_and_smoke, env, port)
    assert smoke.returncode == 0, smoke.stdout + smoke.stderr
    assert "ok: tablet PIN sign-in: 200" in smoke.stdout


def _serve_and_smoke(env: dict[str, str], port: int) -> subprocess.CompletedProcess[str]:
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=BACKEND_DIR,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 180
        while True:
            assert server.poll() is None, server.communicate()[0]
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                assert time.monotonic() < deadline, "uvicorn never listened"
                time.sleep(0.2)
        return subprocess.run(
            [sys.executable, str(SMOKE_SCRIPT), f"http://127.0.0.1:{port}"],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    finally:
        server.terminate()
        try:
            server.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
            server.communicate()


async def test_a_failed_grant_rolls_the_release_back_and_the_backup_role_is_optional(
    ci_topology: CiTopology, tmp_path: Path
) -> None:
    """A schema change and its grants commit or roll back together: when one
    grant cannot take (a table owned by another login), the release's new
    table and revision marker roll back too. Then the release lands without
    GOATFARM_DB_BACKUP_ROLE (optional in compose) and the nightly dump, taken
    as the backup login, still reads the table the release added.

    herd-round-deferrals-and-spacing repair 1 (RI7): the failing upgrade
    targets the release it tests (TABLET_DEVICES), and the shared database
    ends at head whatever the outcome.

    matrix: HRDS-OPS01-FAILED-GRANT
    """
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    landing = script.get_revision(TABLET_DEVICES)
    assert landing is not None and landing.down_revision == BEFORE_TABLET_DEVICES
    ci_topology.healthy()
    names = ci_topology.names
    roles = names.roles
    database = names.split_db
    head = await _revision(database)
    try:
        await _failed_grant_rolls_back_then_lands(names, roles, database, head, tmp_path)
    finally:
        # RI7: the module's shared database ends at head whatever the outcome
        # (best effort; ownership is restored first, inside the steps).
        if await _revision(database) != head:
            await asyncio.to_thread(
                _alembic_as_owner, names, database, "upgrade", "head", roles=roles.env()
            )


async def _failed_grant_rolls_back_then_lands(
    names: CiNames, roles: Roles, database: str, head: str, tmp_path: Path
) -> None:
    down = await asyncio.to_thread(
        _alembic_as_owner, names, database, "downgrade", BEFORE_TABLET_DEVICES, roles=roles.env()
    )
    assert down.returncode == 0, down.stdout + down.stderr
    assert not await _exists_in(database, "public.tablet_devices")

    stray = _unique("gfz")
    await _admin(f'CREATE ROLE "{stray}" NOLOGIN')
    try:
        await _admin(f'ALTER TABLE public.animals OWNER TO "{stray}"', database)
        await _admin(f'REVOKE INSERT ON TABLE public.animals FROM "{roles.api}"', database)
        assert not await _has_in(database, roles.api, "INSERT", "animals")
        failed = await asyncio.to_thread(
            _alembic_as_owner, names, database, "upgrade", TABLET_DEVICES, roles=roles.env()
        )
        assert failed.returncode != 0, failed.stdout
        assert "Runtime role grants failed, so the whole migration was rolled back" in (
            failed.stderr
        ), failed.stderr
        # The migration login holds nothing on a table another login owns, so
        # PostgreSQL refuses the GRANT outright and names the table.
        assert "permission denied for table animals" in failed.stderr, failed.stderr
        assert await _revision(database) == BEFORE_TABLET_DEVICES
        assert not await _exists_in(database, "public.tablet_devices")
        assert not await _has_in(database, roles.api, "INSERT", "animals")
    finally:
        await _admin(f'ALTER TABLE public.animals OWNER TO "{names.migrate}"', database)
        await _drop_roles([stray], databases=(database,))

    required_only = {
        "GOATFARM_DB_API_ROLE": roles.api,
        "GOATFARM_DB_WORKER_ROLE": roles.worker,
    }
    landed = await asyncio.to_thread(
        _alembic_as_owner, names, database, "upgrade", "head", roles=required_only
    )
    assert landed.returncode == 0, landed.stdout + landed.stderr
    assert set(_grant_counts(landed.stdout + landed.stderr)) == {roles.api, roles.worker}
    assert await _revision(database) == head
    assert await _has_in(database, roles.api, "INSERT", "tablet_devices")
    assert await _has_in(database, roles.api, "INSERT", "animals")
    # Provisioning's default privileges give the backup login the new table.
    assert await _has_in(database, roles.backup, "SELECT", "tablet_devices")
    assert await _has_in(database, roles.backup, "SELECT", "tablet_devices_id_seq")
    dumped = await asyncio.to_thread(_pg_dump_as, roles.backup, database, tmp_path / "nightly.dump")
    assert dumped.returncode == 0, dumped.stderr

    settled = await asyncio.to_thread(
        _alembic_as_owner, names, database, "upgrade", "head", roles=roles.env()
    )
    assert settled.returncode == 0, settled.stdout + settled.stderr
    assert set(_grant_counts(settled.stdout + settled.stderr).values()) == {0}


async def test_foreign_grants_restore_cleanly_and_an_old_style_restore_is_recovered(
    ci_topology: CiTopology, tmp_path: Path
) -> None:
    """ops-backup-recovery-11, the rest of its failure scenario:

    1. The source carries GRANTs and default privileges for roles the new
       server lacks; the dump is taken as the backup login.
    2. A restore login that is not a member of the owner role asks to restore
       as it: refused before anything is created.
    3. The old runbook (a separate login restores as itself) still restores,
       the foreign grants no longer abort it, but that login owns everything
       and the next migration, run as the migration login, cannot proceed.
    4. The documented remedy, REASSIGN OWNED as a superuser, lets the
       migration grant the runtime logins, and every login verifies.

    herd-round-deferrals-and-spacing repair 1: it starts from the script
    head (an earlier test that left the database below head is named).

    matrix: HRDS-OPS01-FOREIGN-GRANTS
    """
    from alembic.script import ScriptDirectory

    ci_topology.healthy()
    names = ci_topology.names
    roles = names.roles
    script_head = ScriptDirectory(str(BACKEND_DIR / "alembic")).get_current_head()
    assert await _revision(names.split_db) == script_head, (
        "the split database must start at the script head: an earlier test "
        "(test_a_failed_grant_rolls_the_release_back_and_the_backup_role_is_optional) "
        "left it below head"
    )
    ghost_owner, ghost_reader = _unique("gfg"), _unique("gfr")
    restorer = _unique("gfl")
    target = f"{names.stem}_oldrunbook_test"
    ci_topology.extra_roles.extend([ghost_owner, ghost_reader, restorer])
    ci_topology.extra_databases.append(target)
    archive = tmp_path / "goatfarm-dr.dump"

    await _admin(f'CREATE ROLE "{ghost_owner}" NOLOGIN')
    await _admin(f'CREATE ROLE "{ghost_reader}" NOLOGIN')
    try:
        await _admin(
            f'ALTER DEFAULT PRIVILEGES FOR ROLE "{ghost_owner}" IN SCHEMA public '
            f'GRANT SELECT ON TABLES TO "{ghost_reader}"',
            names.split_db,
        )
        await _admin(f'GRANT SELECT ON TABLE public.farms TO "{ghost_reader}"', names.split_db)
        await _admin(
            f'GRANT SELECT ON SEQUENCE public.animals_id_seq TO "{ghost_reader}"', names.split_db
        )
        await _admin(f'GRANT USAGE ON SCHEMA public TO "{ghost_reader}"', names.split_db)
        dumped = await asyncio.to_thread(_pg_dump_as, roles.backup, names.split_db, archive)
        assert dumped.returncode == 0, dumped.stderr
    finally:
        await _drop_roles([ghost_owner, ghost_reader], databases=(names.split_db,))
    rendered = await asyncio.to_thread(_render_archive, archive)
    assert f"TO {ghost_reader};" in rendered, "the dump carries the foreign grants"
    assert f"FOR ROLE {ghost_owner}" in rendered, "and the foreign default privileges"
    await asyncio.to_thread(_write_sidecar, archive)

    await _admin(f'CREATE ROLE "{restorer}" LOGIN NOSUPERUSER')
    await _admin(f'CREATE DATABASE "{target}" OWNER "{names.migrate}"')
    await _admin(f'GRANT CREATE ON SCHEMA public TO "{restorer}"', target)

    refused = await asyncio.to_thread(
        _restore_as, archive, restorer, target, names.migrate, tmp_path / "t1"
    )
    assert refused.returncode != 0, refused.stdout
    assert "permission denied to set role" in refused.stderr, refused.stderr
    assert await _public_relations(target) == {}, "nothing was created"

    restored = await asyncio.to_thread(
        _restore_as, archive, restorer, target, None, tmp_path / "t2"
    )
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert "objects owned by the restoring login" in restored.stdout
    assert await _owners(target) == {restorer}
    head = await _revision(target)
    assert not await _fetch("SELECT 1 FROM pg_default_acl", database=target)

    blocked = await asyncio.to_thread(
        _alembic_as_owner, names, target, "upgrade", "head", roles=roles.env()
    )
    assert blocked.returncode != 0, blocked.stdout
    assert "permission denied" in blocked.stderr, blocked.stderr
    assert await _owners(target) == {restorer}
    assert not await _has_in(target, roles.api, "SELECT", "users")

    await _admin(f'REASSIGN OWNED BY "{restorer}" TO "{names.migrate}"', target)
    healed = await asyncio.to_thread(
        _alembic_as_owner, names, target, "upgrade", "head", roles=roles.env()
    )
    assert healed.returncode == 0, healed.stdout + healed.stderr
    assert all(count > 0 for count in _grant_counts(healed.stdout + healed.stderr).values())
    assert await _revision(target) == head
    assert await _owners(target) == {names.migrate}

    owner_view = await asyncio.to_thread(
        _cli,
        "verify",
        GOATFARM_MIGRATION_DATABASE_URL=_login_url(names.migrate, target),
        **roles.env(),
    )
    assert owner_view.returncode == 0, owner_view.stdout + owner_view.stderr
    for kind, login in roles.by_kind().items():
        verified = await asyncio.to_thread(
            _cli, "verify", "--kind", kind, GOATFARM_DATABASE_URL=_login_url(login, target)
        )
        assert verified.returncode == 0, verified.stdout + verified.stderr
