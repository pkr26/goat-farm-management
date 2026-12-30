"""Runtime database privileges follow every migration and are checked at boot (ops-01).

be-migrations-1: production runs separate API, screening-worker and backup
logins, but nothing granted them the tables a migration creates. The only
recipe was a one-shot ``GRANT ... ON ALL TABLES``, which PostgreSQL applies to
the tables of that moment only, so the first release that added a table broke
tablet PIN sign-in, farm creation, password changes and the nightly backup.

These tests run against the suite's real PostgreSQL. Split roles are
throwaway, uniquely named roles (NOLOGIN unless a test needs a login), created
for one test and dropped afterwards with everything granted to them. A
session runs "as" a role through the ``role`` startup parameter, which is
exactly ``SET ROLE``: privileges, trigger rights and ``current_user`` are the
role's own.
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import logging
import os
import pathlib
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import cast
from uuid import uuid4

import asyncpg
import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine

from app import db as db_module
from app import db_privileges
from app.core.config import ScreeningWorkerSettings
from app.db import Base
from app.db_privileges import (
    RELEASE_WRITER_ADVISORY_LOCK_ID,
    ROLE_KINDS,
    TABLE_DML,
    VERSION_TABLE,
    WORKER_TABLES,
    PrivilegeGap,
    RoleKind,
    apply_runtime_role_grants,
    grant_statements,
    metadata_tables,
    missing_privileges,
    required_table_privileges,
    validate_role_name,
)
from app.models import (
    ScreeningCallReservation,
    ScreeningDailyBudget,
    ScreeningFinding,
    ScreeningImage,
)
from app.services.screening.pipeline import run_screening_cycle
from app.services.screening.rotation import ProviderRotation
from app.services.screening.s3 import ScreeningStorage
from app.utils import today

from .conftest import (
    ADMIN_URL,
    BACKEND_DIR,
    OWNER_PW,
    TEST_DB,
    TEST_URL,
    database_direct_url,
    owner_with_farm,
)
from .test_screening import (
    CountingProvider,
    FakeStorage,
    _cycle_settings,
    _jpeg_bytes,
    _register_fake_objects,
)

REPO_ROOT = BACKEND_DIR.parent
PROVISION_SQL = REPO_ROOT / "ops" / "db" / "provision_roles.sql"
PRIVILEGES_CLI = BACKEND_DIR / "scripts" / "db_privileges.py"
SMOKE_SCRIPT = REPO_ROOT / ".github" / "scripts" / "split_role_smoke.py"
SCREENING_CYCLE_MODULES = (
    BACKEND_DIR / "app" / "services" / "screening" / "pipeline.py",
    BACKEND_DIR / "app" / "services" / "screening" / "budget.py",
)
# The parent of the security-02 revision that adds tablet_devices: one step
# down drops a real table, one step up creates it again, as a release does.
BEFORE_TABLET_DEVICES = "d0e2f4a6b8c1"


# ---------------------------------------------------------------------------
# Throwaway roles
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Roles:
    api: str
    worker: str
    backup: str

    def by_kind(self) -> dict[RoleKind, str]:
        return {"api": self.api, "worker": self.worker, "backup": self.backup}

    def all(self) -> list[str]:
        return [self.api, self.worker, self.backup]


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
    """Revoke everything granted to ``names`` in ``databases``, then drop them."""
    existing = [
        str(row["rolname"])
        for row in await _fetch(
            "SELECT rolname FROM pg_roles WHERE rolname = ANY($1::text[])", list(names)
        )
    ]
    if not existing:
        return
    quoted = ", ".join(f'"{name}"' for name in existing)
    for database in databases:
        await _admin(f"DROP OWNED BY {quoted}", database)
    await _admin(f"DROP ROLE {quoted}")


async def _drop_database(name: str) -> None:
    """Drop a throwaway database, waiting out a CREATE DATABASE still in flight.

    A CREATE DATABASE is invisible until it commits, so a drop issued while
    one runs finds nothing; repeat until neither the database nor its creation
    is left (bounded).
    """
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


def _unique(prefix: str = "gfp") -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


@pytest.fixture
async def roles() -> AsyncIterator[Roles]:
    stem = _unique()
    created = Roles(api=f"{stem}_api", worker=f"{stem}_worker", backup=f"{stem}_backup")
    for name in created.all():
        await _admin(f'CREATE ROLE "{name}" NOLOGIN')
    try:
        yield created
    finally:
        await _drop_roles(created.all())


def _role_engine(role: str, url: str = TEST_URL) -> AsyncEngine:
    """An engine whose every session runs as ``role`` (SET ROLE at connect)."""
    return _create_async_engine(url, connect_args={"server_settings": {"role": role}})


async def _reconcile(*kinds: RoleKind, roles: Roles) -> list[db_privileges.GrantResult]:
    wanted = {kind: roles.by_kind()[kind] for kind in kinds}
    async with db_module.get_engine().begin() as connection:
        return await connection.run_sync(lambda sync: apply_runtime_role_grants(sync, wanted))


async def _gaps(engine: AsyncEngine, kind: RoleKind) -> list[PrivilegeGap]:
    async with engine.connect() as connection:
        return await connection.run_sync(lambda sync: missing_privileges(sync, kind))


async def _has_in(database: str, role: str, privilege: str, relation: str) -> bool:
    function = "has_sequence_privilege" if relation.endswith("_seq") else "has_table_privilege"
    [row] = await _fetch(
        f"SELECT {function}($1, $2, $3) AS ok", role, relation, privilege, database=database
    )
    return bool(row["ok"])


async def _has(role: str, privilege: str, relation: str) -> bool:
    return await _has_in(TEST_DB, role, privilege, relation)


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


# ---------------------------------------------------------------------------
# The manifest
# ---------------------------------------------------------------------------
def test_the_api_manifest_is_every_model_table_plus_the_revision_marker() -> None:
    """Derived from the models: a table a release adds is granted with no list to edit."""
    api = required_table_privileges("api")
    assert set(api) == set(Base.metadata.tables) | {VERSION_TABLE}
    assert metadata_tables() == frozenset(Base.metadata.tables)
    for table in Base.metadata.tables:
        assert api[table] == TABLE_DML, table
    assert api[VERSION_TABLE] == ("SELECT",)
    # This run's own tables are covered without anyone naming them.
    assert {
        "breeding_record_audit",
        "role_preset_changes",
        "tablet_devices",
        "health_events",
        "security_events",
        "farm_owner_history",
    } <= set(api)


def test_the_worker_allowlist_is_small_and_never_reaches_accounts() -> None:
    assert set(WORKER_TABLES) <= metadata_tables()
    assert WORKER_TABLES["farms"] == ("SELECT",)
    sensitive = {
        "users",
        "farm_memberships",
        "refresh_sessions",
        "totp_recovery_codes",
        "consumed_mfa_challenges",
        "security_events",
        "tablet_devices",
        "transactions",
        "idempotency_records",
    }
    assert not sensitive & set(WORKER_TABLES)
    for table, privileges in WORKER_TABLES.items():
        assert "DELETE" not in privileges, table
        assert set(privileges) <= {"SELECT", "INSERT", "UPDATE"}, table


def test_the_worker_allowlist_covers_every_model_the_screening_cycle_touches() -> None:
    """Static half of the guard: a model the cycle imports must be allowlisted.

    The dynamic half runs a real cycle as the worker role (below).
    """
    tables_by_class = {
        mapper.class_.__name__: mapper.local_table.name
        for mapper in Base.registry.mappers
        if hasattr(mapper.local_table, "name")
    }
    used: set[str] = set()
    for module in SCREENING_CYCLE_MODULES:
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and "models" in node.module:
                used.update(alias.name for alias in node.names if alias.name in tables_by_class)
    assert {"Farm", "ScreeningImage", "ScreeningCallReservation"} <= used
    missing = sorted({tables_by_class[name] for name in used} - set(WORKER_TABLES))
    assert missing == [], f"the screening cycle uses tables the worker may not touch: {missing}"


def test_the_backup_manifest_reads_every_relation_a_dump_reads() -> None:
    backup = required_table_privileges(
        "backup", {"legacy_archive": "r", "a_view": "v", "animals_id_seq": "S"}
    )
    assert set(backup) == set(Base.metadata.tables) | {VERSION_TABLE, "legacy_archive", "a_view"}
    assert set(backup.values()) == {("SELECT",)}


@pytest.mark.parametrize(
    "name",
    [
        "",
        "GoatFarm_api",
        'goat"farm',
        "goat;farm",
        "goatfarm api",
        "goatfarm_api; DROP TABLE users",
        "1goatfarm",
        "goat-farm",
        "café",
        "a" * 64,
    ],
)
def test_role_names_must_be_plain_lower_case_identifiers(name: str) -> None:
    with pytest.raises(ValueError, match="plain lower-case PostgreSQL role name"):
        validate_role_name(name, setting="GOATFARM_DB_API_ROLE")


@pytest.mark.parametrize("name", ["goatfarm_api", "_x", "a" * 63, "r2d2"])
def test_plain_role_names_are_accepted(name: str) -> None:
    assert validate_role_name(name) == name


# ---------------------------------------------------------------------------
# Reconcile: exactly what is missing, then nothing
# ---------------------------------------------------------------------------
async def test_reconcile_grants_exactly_what_is_missing_then_nothing(roles: Roles) -> None:
    await _admin(f'GRANT SELECT ON TABLE public.animals TO "{roles.api}"', TEST_DB)
    async with db_module.get_engine().connect() as connection:
        statements = await connection.run_sync(
            lambda sync: grant_statements(sync, "api", roles.api)
        )
    by_target = {
        statement.split(" ON ", 1)[1].split(" TO ")[0]: statement for statement in statements
    }
    assert by_target['TABLE "public"."animals"'].startswith("GRANT INSERT, UPDATE, DELETE ON ")
    assert by_target['TABLE "public"."users"'].startswith("GRANT SELECT, INSERT, UPDATE, DELETE")
    assert by_target['TABLE "public"."alembic_version"'].startswith("GRANT SELECT ON ")
    assert by_target['SEQUENCE "public"."security_events_id_seq"'].startswith(
        "GRANT USAGE, SELECT ON "
    )
    assert all(statement.endswith(f' TO "{roles.api}"') for statement in statements)
    # PUBLIC already has USAGE on schema public here: nothing to grant there.
    assert not any(" ON SCHEMA " in statement for statement in statements)

    first = await _reconcile(*ROLE_KINDS, roles=roles)
    assert [result.kind for result in first] == list(ROLE_KINDS)
    assert all(result.statements for result in first)
    second = await _reconcile(*ROLE_KINDS, roles=roles)
    assert [result.statements for result in second] == [(), (), ()], "a second run issues no GRANT"

    for table in Base.metadata.tables:
        for privilege in TABLE_DML:
            assert await _has(roles.api, privilege, table), (table, privilege)
    assert await _has(roles.api, "USAGE", "tablet_devices_id_seq")

    # The worker gets its allowlist and nothing else.
    assert await _has(roles.worker, "SELECT", "farms")
    assert await _has(roles.worker, "UPDATE", "screening_images")
    assert await _has(roles.worker, "USAGE", "screening_findings_id_seq")
    assert not await _has(roles.worker, "INSERT", "farms")
    assert not await _has(roles.worker, "DELETE", "screening_findings")
    for table in ("users", "farm_memberships", "refresh_sessions", "animals", "security_events"):
        assert not await _has(roles.worker, "SELECT", table), table

    # The backup login reads every table and sequence and writes none.
    relations = await _fetch(
        "SELECT c.relname, c.relkind::text AS kind FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'S')"
    )
    assert len(relations) > 90
    for row in relations:
        assert await _has(roles.backup, "SELECT", str(row["relname"])), row["relname"]
    assert not await _has(roles.backup, "INSERT", "animals")


async def test_a_grant_that_cannot_take_is_refused_not_ignored(roles: Roles) -> None:
    """A login that does not own the objects cannot grant on them: the
    reconcile raises with the remedy instead of leaving a half-granted role."""
    grantor = _unique("gfg")
    await _admin(f'CREATE ROLE "{grantor}" NOLOGIN')
    try:
        engine = _role_engine(grantor)
        try:
            with pytest.raises(DBAPIError, match="permission denied"):
                async with engine.begin() as connection:
                    await connection.run_sync(
                        lambda sync: apply_runtime_role_grants(sync, {"api": roles.api})
                    )
        finally:
            await engine.dispose()
    finally:
        await _drop_roles([grantor])


async def test_roles_that_defeat_the_split_are_named_before_any_grant(roles: Roles) -> None:
    """Existing roles pass, with a warning for one that is a superuser, one
    that is a member of the migration login (it inherits the owner's rights)
    and one that may create objects in the schema."""
    migrate = _unique("gfo")
    boss = _unique("gfs")
    await _admin(f'CREATE ROLE "{migrate}" NOLOGIN')
    await _admin(f'CREATE ROLE "{boss}" NOLOGIN SUPERUSER')
    await _admin(f'GRANT "{migrate}" TO "{roles.api}"')
    await _admin(f'GRANT CREATE ON SCHEMA public TO "{roles.worker}"', TEST_DB)
    engine = _role_engine(migrate)
    try:
        async with engine.connect() as connection:
            warnings = await connection.run_sync(
                lambda sync: db_privileges.check_runtime_roles(
                    sync, {"api": roles.api, "worker": roles.worker, "backup": boss}
                )
            )
            assert await connection.run_sync(db_privileges.current_login) == migrate
    finally:
        await engine.dispose()
        await _admin(f'REVOKE CREATE ON SCHEMA public FROM "{roles.worker}"', TEST_DB)
        await _drop_roles([boss])
        await _admin(f'DROP ROLE "{migrate}"')
    assert any(
        f"GOATFARM_DB_API_ROLE={roles.api} is a member of the migration login {migrate}" in w
        for w in warnings
    ), warnings
    assert any(
        f"GOATFARM_DB_WORKER_ROLE={roles.worker} may create objects in schema public" in w
        for w in warnings
    ), warnings
    assert any(f"GOATFARM_DB_BACKUP_ROLE={boss} is a SUPERUSER" in w for w in warnings), warnings


async def test_the_worker_exits_nonzero_when_it_cannot_check_its_grants(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A database that cannot answer at start-up stops the worker visibly (exit
    1, failed heartbeat) instead of letting it run blind."""
    from app import worker

    settings = ScreeningWorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        screening_enabled=True,
        s3_bucket="screening",
        s3_access_key_id=SecretStr("worker-access-key"),
        s3_secret_access_key=SecretStr("worker-secret-key"),
        screening_anthropic_api_key=SecretStr("provider-key"),
    )
    heartbeats: list[tuple[str, int]] = []

    async def unreachable(_sessionmaker: object) -> tuple[str, list[PrivilegeGap]]:
        raise OSError("connection refused")

    monkeypatch.setattr(worker, "_worker_privilege_gaps", unreachable)
    monkeypatch.setattr(
        worker,
        "_publish_heartbeat",
        lambda _settings, status, **kwargs: heartbeats.append(
            (status, int(kwargs.get("consecutive_failures", 0)))
        ),
    )
    caplog.set_level(logging.ERROR, logger="goatfarm.screening-worker")
    assert await worker._run_loop(asyncio.Event(), settings) == 1
    assert heartbeats[-1] == ("error", settings.screening_worker_max_consecutive_cycle_failures)
    assert "could not check the screening worker's database privileges" in caplog.text


# ---------------------------------------------------------------------------
# The API: core flows under its own role, and the fail-closed boot check
# ---------------------------------------------------------------------------
async def test_the_api_role_serves_auth_farm_and_tablet_flows_only_with_its_grants(
    client: httpx.AsyncClient, roles: Roles
) -> None:
    """be-migrations-1's failure scenario, end to end through the real routes:
    without grants the API login answers 500; after reconcile, registration,
    farm creation (farm_owner_history trigger), change-password
    (security_events), a PIN worker's tablet sign-in and tablet enrolment work."""
    async with _app_as(roles.api):
        refused = await client.post(
            "/api/auth/register", json={"email": "split-api@farm.in", "password": OWNER_PW}
        )
        assert refused.status_code == 500

    await _reconcile("api", roles=roles)
    async with _app_as(roles.api):
        owner = await owner_with_farm(client, email="split-api@farm.in")
        changed = await client.post(
            "/api/auth/change-password",
            json={"current_password": OWNER_PW, "new_password": OWNER_PW + "-2"},
            headers={"Authorization": owner["Authorization"]},
        )
        assert changed.status_code == 200, changed.text
        owner["Authorization"] = f"Bearer {changed.json()['access_token']}"
        role = await client.post(
            "/api/team/roles",
            json={"name": "Shed tablet", "permissions": ["tasks.view", "tasks.complete"]},
            headers=owner,
        )
        assert role.status_code == 201, role.text
        worker = await client.post(
            "/api/team/workers",
            json={
                "name": "Lakshmi",
                "email": "split-pin@farm.in",
                "role_id": role.json()["id"],
                "pin": "4321",
            },
            headers={**owner, "Idempotency-Key": "split-role-worker"},
        )
        assert worker.status_code == 201, worker.text
        signed_in = await client.post(
            "/api/auth/worker-login",
            json={
                "farm_id": int(owner["X-Farm-Id"]),
                "membership_id": worker.json()["id"],
                "pin": "4321",
            },
        )
        assert signed_in.status_code == 200, signed_in.text
        tablet = await client.post("/api/team/tablets", json={}, headers=owner)
        assert tablet.status_code == 201, tablet.text

    history = await _fetch("SELECT count(*) AS n FROM farm_owner_history")
    assert history[0]["n"] >= 1
    events = await _fetch(
        "SELECT count(*) AS n FROM security_events WHERE event = 'auth.worker_pin.login_succeeded'"
    )
    assert events[0]["n"] == 1


async def test_the_api_refuses_to_boot_naming_a_revoked_table_and_privilege(
    roles: Roles, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app import main as main_module

    await _reconcile("api", roles=roles)
    await _admin(f'REVOKE INSERT ON TABLE public.security_events FROM "{roles.api}"', TEST_DB)

    engine = _role_engine(roles.api)
    try:
        gaps = await _gaps(engine, "api")
    finally:
        await engine.dispose()
    assert gaps == [PrivilegeGap("table", "security_events", ("INSERT",))]

    monkeypatch.setattr(main_module, "validate_jwt_keypair", lambda: None)
    monkeypatch.setattr(main_module, "prime_dummy_password_hash", lambda: None)
    monkeypatch.setattr(main_module, "prime_dummy_recovery_code_hash", lambda: None)
    seeded: list[bool] = []

    async def no_seed(_db: AsyncSession) -> None:
        seeded.append(True)

    monkeypatch.setattr(main_module, "seed_startup", no_seed)
    caplog.set_level(logging.CRITICAL, logger="goatfarm")
    async with _app_as(roles.api):
        with pytest.raises(RuntimeError, match="security_events: INSERT"):
            async with main_module.lifespan(main_module.create_app()):
                raise AssertionError("the API must not serve without its grants")
    assert seeded == [], "the check runs before any reference data is written"
    refusal = " ".join(record.getMessage() for record in caplog.records)
    assert "table security_events: INSERT" in refusal
    assert f"GOATFARM_DB_API_ROLE={roles.api}" in refusal

    # Granting what was missing lets the same login boot.
    await _reconcile("api", roles=roles)
    async with _app_as(roles.api), main_module.lifespan(main_module.create_app()):
        assert seeded == [True]


def test_an_unmigrated_database_is_named_as_such_not_as_a_grant_problem() -> None:
    """A missing table needs the migration, not a GRANT: the message says so."""
    gap = PrivilegeGap("table", "tablet_devices", (), absent=True)
    message = db_privileges.refusal_message("api", "goatfarm_api", [gap])
    assert message.startswith("Refusing to start the API. ")
    assert "table tablet_devices does not exist" in message
    assert "not migrated to this release" in message
    assert "GOATFARM_DB_API_ROLE" not in message
    both = db_privileges.refusal_message(
        "worker", "goatfarm_worker", [gap, PrivilegeGap("table", "farms", ("SELECT",))]
    )
    assert "not migrated to this release" in both
    assert "GOATFARM_DB_WORKER_ROLE=goatfarm_worker" in both


# ---------------------------------------------------------------------------
# The screening worker: a real cycle as its role, and its boot check
# ---------------------------------------------------------------------------
async def test_a_screening_cycle_runs_as_the_worker_role_only_with_its_allowlist(
    client: httpx.AsyncClient, roles: Roles
) -> None:
    """Claim, detection, gate, specialists, findings, content claims and the
    durable budget reservation, all under the worker login. Without the grants
    the cycle fails on its first query; with exactly the allowlist it runs."""
    owner = await owner_with_farm(client, email="split-worker@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    storage = FakeStorage()
    day = today().isoformat()
    storage.objects[f"raw/{farm_id}/{day}/herd_wide.jpg"] = _jpeg_bytes(2000, 1000)
    storage.objects[f"raw/{farm_id}/{day}/pen_tall.jpg"] = _jpeg_bytes(1000, 2000)
    async with db_module.get_sessionmaker()() as db:
        await _register_fake_objects(db, farm_id, storage)

    settings = _cycle_settings(crop_detection=True)
    engine = _role_engine(roles.worker)
    worker_sessions = async_sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with pytest.raises(DBAPIError, match="permission denied"):
            async with worker_sessions() as db:
                await run_screening_cycle(
                    db,
                    settings,
                    cast(ScreeningStorage, storage),
                    ProviderRotation([CountingProvider(name="fake")]),
                )

        await _reconcile("worker", roles=roles)
        async with worker_sessions() as db:
            summary = await run_screening_cycle(
                db,
                settings,
                cast(ScreeningStorage, storage),
                ProviderRotation([CountingProvider(name="fake")]),
            )
    finally:
        await engine.dispose()

    assert (summary.claimed, summary.errors) == (2, 0), summary
    assert summary.flagged == 1
    async with db_module.get_sessionmaker()() as db:
        statuses = set((await db.execute(select(ScreeningImage.status))).scalars())
        findings = list((await db.execute(select(ScreeningFinding))).scalars())
        budgets = list((await db.execute(select(ScreeningDailyBudget))).scalars())
        reservations = list((await db.execute(select(ScreeningCallReservation))).scalars())
    assert statuses == {"FLAGGED", "HEALTHY"}
    assert findings, "the flagged photo's findings were written by the worker login"
    assert budgets and budgets[0].reserved_calls == len(reservations) > 0


async def test_the_worker_refuses_to_start_without_its_grants(
    roles: Roles, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app import worker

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
    heartbeats: list[tuple[str, int]] = []
    cycles: list[bool] = []

    async def no_cycles(*_args: object) -> int:
        cycles.append(True)
        return 0

    monkeypatch.setattr(
        worker,
        "create_sessionmaker",
        lambda _settings: async_sessionmaker(bind=engine, expire_on_commit=False),
    )
    monkeypatch.setattr(worker, "build_provider_rotation", lambda _settings: [object()])
    monkeypatch.setattr(worker, "ProviderRotation", lambda _providers: _NamedRotation())
    monkeypatch.setattr(worker, "_run_cycles", no_cycles)
    monkeypatch.setattr(
        worker,
        "_publish_heartbeat",
        lambda _settings, status, **kwargs: heartbeats.append(
            (status, int(kwargs.get("consecutive_failures", 0)))
        ),
    )
    caplog.set_level(logging.CRITICAL, logger="goatfarm.screening-worker")
    try:
        assert await worker._run_loop(asyncio.Event(), settings) == 1
        assert cycles == [], "no cycle runs without the grants"
        assert heartbeats[-1] == ("error", settings.screening_worker_max_consecutive_cycle_failures)
        refusal = " ".join(record.getMessage() for record in caplog.records)
        assert "table screening_images: SELECT, INSERT, UPDATE" in refusal
        assert f"GOATFARM_DB_WORKER_ROLE={roles.worker}" in refusal

        await _reconcile("worker", roles=roles)
        assert await worker._run_loop(asyncio.Event(), settings) == 0
        assert cycles == [True]
    finally:
        await engine.dispose()


class _NamedRotation:
    @staticmethod
    def names() -> list[str]:
        return ["test"]

    def __iter__(self) -> Iterator[object]:
        return iter(())


async def test_a_disabled_worker_needs_no_database_at_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Screening off: the worker idles without connecting, as before."""
    from app import worker

    settings = ScreeningWorkerSettings(_env_file=None)  # type: ignore[call-arg]
    checked: list[bool] = []

    async def check(*_args: object) -> tuple[str, list[PrivilegeGap]]:
        checked.append(True)
        return "nobody", []

    stop = asyncio.Event()
    stop.set()
    monkeypatch.setattr(worker, "_worker_privilege_gaps", check)
    monkeypatch.setattr(worker, "_publish_heartbeat", lambda *_args, **_kwargs: None)
    assert await worker._run_loop(stop, settings) == 0
    assert checked == []


# ---------------------------------------------------------------------------
# Alembic: the migration that creates a table grants it, in one transaction
# ---------------------------------------------------------------------------
def _alembic(*args: str, extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("GOATFARM_DB_") or not name.endswith("_ROLE")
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
        timeout=300,
    )


def _role_settings(roles: Roles) -> dict[str, str]:
    return {
        "GOATFARM_DB_API_ROLE": roles.api,
        "GOATFARM_DB_WORKER_ROLE": roles.worker,
        "GOATFARM_DB_BACKUP_ROLE": roles.backup,
    }


async def _revision() -> str:
    [row] = await _fetch("SELECT version_num FROM alembic_version")
    return str(row["version_num"])


async def test_an_upgrade_that_adds_a_table_grants_it_to_every_runtime_role(
    roles: Roles,
) -> None:
    """be-migrations-1, reproduced and fixed through the real Alembic CLI.

    The old one-shot recipe granted the tables of its moment; the next release
    (here: tablet_devices) left the API login without them. With the role
    variables set, the same upgrade grants the new table in its own
    transaction, and a second run grants nothing.
    """
    await db_module.get_engine().dispose()
    head = await _revision()
    try:
        down = _alembic("downgrade", BEFORE_TABLET_DEVICES)
        assert down.returncode == 0, down.stdout + down.stderr
        assert (await _fetch("SELECT to_regclass('tablet_devices') AS t"))[0]["t"] is None
        # The current API would refuse to boot on this database: not migrated.
        # medicine-register's three tables (d2f4a6c8e0b3) come after
        # tablet_devices, so the same downgrade drops them too; so does
        # medicine-fu-01's three tick-check tables (a1c3e5f7b9d2), and
        # herd-round-deferrals-and-spacing's deferral rows and fitness marks
        # (d4f6a8c0e2b5), and quarantine-v2 round B's seven results tables
        # (f9b1d3e5a7c2).
        assert await _gaps(db_module.get_engine(), "api") == [
            PrivilegeGap("table", "animal_breeding_bars", (), absent=True),
            PrivilegeGap("table", "animal_test_results", (), absent=True),
            PrivilegeGap("table", "animal_test_samples", (), absent=True),
            PrivilegeGap("table", "brucellosis_investigations", (), absent=True),
            PrivilegeGap("table", "health_event_products", (), absent=True),
            PrivilegeGap("table", "medicine_product_substances", (), absent=True),
            PrivilegeGap("table", "medicine_products", (), absent=True),
            PrivilegeGap("table", "quarantine_findings", (), absent=True),
            PrivilegeGap("table", "quarantine_goat_checks", (), absent=True),
            PrivilegeGap("table", "quarantine_inspections", (), absent=True),
            PrivilegeGap("table", "tablet_devices", (), absent=True),
            PrivilegeGap("table", "tick_check_audit", (), absent=True),
            PrivilegeGap("table", "tick_check_goats", (), absent=True),
            PrivilegeGap("table", "tick_checks", (), absent=True),
            PrivilegeGap("table", "vaccine_deferrals", (), absent=True),
            PrivilegeGap("table", "vaccine_fitness_marks", (), absent=True),
        ]
        await db_module.get_engine().dispose()
        # The old .env.example recipe, applied at the previous release.
        await _admin(
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{roles.api}";'
            f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{roles.api}"',
            TEST_DB,
        )

        plain = _alembic("upgrade", "head")
        assert plain.returncode == 0, plain.stdout + plain.stderr
        assert not await _has(roles.api, "INSERT", "tablet_devices"), "the finding, reproduced"

        down = _alembic("downgrade", BEFORE_TABLET_DEVICES, extra=_role_settings(roles))
        assert down.returncode == 0, down.stdout + down.stderr
        up = _alembic("upgrade", "head", extra=_role_settings(roles))
        assert up.returncode == 0, up.stdout + up.stderr
        for privilege in TABLE_DML:
            assert await _has(roles.api, privilege, "tablet_devices"), privilege
            for table in (
                "medicine_products",
                "medicine_product_substances",
                "health_event_products",
                # medicine-fu-01: the tick checks, their goats and audit.
                "tick_checks",
                "tick_check_goats",
                "tick_check_audit",
                # herd-round-deferrals-and-spacing: the deferral rows and the
                # crew's fitness marks.
                "vaccine_deferrals",
                "vaccine_fitness_marks",
            ):
                assert await _has(roles.api, privilege, table), (privilege, table)
        assert await _has(roles.api, "USAGE", "tablet_devices_id_seq")
        assert await _has(roles.api, "USAGE", "medicine_products_id_seq")
        assert await _has(roles.api, "USAGE", "tick_checks_id_seq")
        assert await _has(roles.api, "USAGE", "tick_check_audit_id_seq")
        assert await _has(roles.api, "USAGE", "vaccine_deferrals_id_seq")
        assert await _has(roles.api, "USAGE", "vaccine_fitness_marks_id_seq")
        assert await _has(roles.backup, "SELECT", "tablet_devices")
        assert not await _has(roles.worker, "SELECT", "tablet_devices")
        assert "Runtime role grants" in up.stdout + up.stderr

        again = _alembic("upgrade", "head", extra=_role_settings(roles))
        assert again.returncode == 0, again.stdout + again.stderr
        output = again.stdout + again.stderr
        assert f"{roles.api} +0" in output and f"{roles.worker} +0" in output, output
        assert await _revision() == head
    finally:
        await db_module.get_engine().dispose()
        restored = _alembic("upgrade", "head")
        assert restored.returncode == 0, restored.stdout + restored.stderr


async def test_the_migration_refuses_unknown_or_owner_roles_before_any_schema_change(
    roles: Roles,
) -> None:
    await db_module.get_engine().dispose()
    [login] = await _fetch("SELECT current_user AS u")
    try:
        down = _alembic("downgrade", BEFORE_TABLET_DEVICES)
        assert down.returncode == 0, down.stdout + down.stderr
        missing = _unique("gfm")
        cases = {missing: f"GOATFARM_DB_API_ROLE={missing} names a role that does not exist"}
        owner = str(login["u"])
        if db_privileges.ROLE_NAME_PATTERN.fullmatch(owner):
            cases[owner] = f"GOATFARM_DB_API_ROLE={owner} is the migration login itself"
        for api_role, expected in cases.items():
            refused = _alembic(
                "upgrade", "head", extra=_role_settings(roles) | {"GOATFARM_DB_API_ROLE": api_role}
            )
            assert refused.returncode != 0, refused.stdout
            assert expected in refused.stderr, refused.stderr
            # Nothing was applied: the refusal rolled the whole upgrade back.
            assert await _revision() == BEFORE_TABLET_DEVICES
            assert (await _fetch("SELECT to_regclass('tablet_devices') AS t"))[0]["t"] is None
    finally:
        await db_module.get_engine().dispose()
        restored = _alembic("upgrade", "head")
        assert restored.returncode == 0, restored.stdout + restored.stderr


def test_inspection_commands_neither_need_nor_use_the_roles() -> None:
    """`alembic current` / `check` grant nothing and accept a missing role."""
    for command in (("current",), ("check",)):
        result = _alembic(*command, extra={"GOATFARM_DB_API_ROLE": _unique("gfm")})
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Runtime role grants" not in result.stdout + result.stderr


# ---------------------------------------------------------------------------
# Provisioning, the non-superuser owner, the CLI
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Topology:
    database: str
    migrate: str
    roles: Roles
    passwords: dict[str, str]

    def url(self, login: str, *, database: str | None = None, driver: str = "asyncpg") -> str:
        base = database_direct_url(database or self.database)
        scheme, rest = base.split("://", 1)
        host = rest.split("@", 1)[-1]
        prefix = f"postgresql+{driver}" if driver else scheme
        return f"{prefix}://{login}:{self.passwords[login]}@{host}"


def _psql(*args: str) -> subprocess.CompletedProcess[str]:
    psql = shutil.which("psql")
    if psql is None:
        pytest.skip("psql is not installed")
    # Generous: on PostgreSQL 14 CREATE DATABASE forces a checkpoint, which can
    # take many minutes on a busy shared server (a sharded local suite), and
    # killing psql meanwhile leaves the server finishing a database this test
    # no longer tracks.
    return subprocess.run(
        [psql, "--no-psqlrc", "-X", "-v", "ON_ERROR_STOP=1", *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=2400,
    )


def _provision(database: str, migrate: str, roles: Roles) -> subprocess.CompletedProcess[str]:
    return _psql(
        "-d",
        ADMIN_URL,
        "-v",
        f"database={database}",
        "-v",
        f"migrate_role={migrate}",
        "-v",
        f"api_role={roles.api}",
        "-v",
        f"worker_role={roles.worker}",
        "-v",
        f"backup_role={roles.backup}",
        "-f",
        str(PROVISION_SQL),
    )


def _owner_migration(topology: Topology, database: str | None = None) -> dict[str, str]:
    url = topology.url(topology.migrate, database=database)
    return {
        "GOATFARM_DATABASE_URL": url,
        "GOATFARM_MIGRATION_DATABASE_URL": url,
        **_role_settings(topology.roles),
    }


@pytest.fixture(scope="module")
async def topology() -> AsyncIterator[Topology]:
    """One provisioned database for the module, migrated by its NOSUPERUSER owner.

    CREATE DATABASE forces a checkpoint, which takes minutes on a busy shared
    PostgreSQL 14, so the module provisions once and its tests leave the
    database as they found it (every login holding exactly its grants).
    """
    stem = _unique("gft")
    created = Topology(
        database=f"{stem}_test",
        migrate=f"{stem}_migrate",
        roles=Roles(api=f"{stem}_api", worker=f"{stem}_worker", backup=f"{stem}_backup"),
        passwords={},
    )
    try:
        result = _provision(created.database, created.migrate, created.roles)
        assert result.returncode == 0, result.stdout + result.stderr
        for login in [created.migrate, *created.roles.all()]:
            password = secrets.token_hex(16)
            created.passwords[login] = password
            await _admin(f"ALTER ROLE \"{login}\" PASSWORD '{password}'")
        # The whole chain, run by the NOSUPERUSER owner with the role names set.
        upgrade = _alembic("upgrade", "head", extra=_owner_migration(created))
        assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr
        assert "Runtime role grants: api " in upgrade.stdout + upgrade.stderr
        yield created
    finally:
        await _drop_database(created.database)
        await _drop_roles([created.migrate, *created.roles.all()])


async def test_provisioning_creates_the_split_logins_and_an_owned_database(
    topology: Topology,
) -> None:
    [owner] = await _fetch(
        "SELECT pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname = $1",
        topology.database,
    )
    assert owner["owner"] == topology.migrate
    logins = await _fetch(
        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolcanlogin, rolbypassrls "
        "FROM pg_roles WHERE rolname = ANY($1::text[]) ORDER BY rolname",
        [topology.migrate, *topology.roles.all()],
    )
    assert len(logins) == 4
    for login in logins:
        assert login["rolcanlogin"] is True, login
        assert not any(
            login[flag] for flag in ("rolsuper", "rolcreatedb", "rolcreaterole", "rolbypassrls")
        ), login
    schema = await _fetch(
        "SELECT pg_get_userbyid(nspowner) AS owner, "
        "has_schema_privilege('public', 'public', 'CREATE') AS public_create "
        "FROM pg_namespace WHERE nspname = 'public'",
        database=topology.database,
    )
    assert schema[0]["owner"] == topology.migrate
    assert schema[0]["public_create"] is False, "runtime logins cannot create tables"
    connect = await _fetch(
        "SELECT has_database_privilege('public', $1, 'CONNECT') AS anyone, "
        "has_database_privilege($2, $1, 'CONNECT') AS api, "
        "has_database_privilege($3, $1, 'CONNECT') AS backup",
        topology.database,
        topology.roles.api,
        topology.roles.backup,
    )
    assert dict(connect[0]) == {"anyone": False, "api": True, "backup": True}

    # Re-running the script changes nothing and does not fail.
    again = _provision(topology.database, topology.migrate, topology.roles)
    assert again.returncode == 0, again.stdout + again.stderr


async def test_provisioning_refuses_a_database_owned_by_someone_else(
    topology: Topology,
) -> None:
    """Re-provisioning names another migration login: the database exists and
    is owned by the first one, so the script stops before touching it."""
    other = _unique("gfs")
    try:
        refused = _provision(topology.database, other, topology.roles)
        assert refused.returncode != 0
        assert "REASSIGN OWNED" in refused.stderr, refused.stderr
        [owner] = await _fetch(
            "SELECT pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname = $1",
            topology.database,
        )
        assert owner["owner"] == topology.migrate
    finally:
        await _drop_roles([other])


def _cli(
    *args: str, database_url: str | None = None, **settings: str
) -> subprocess.CompletedProcess[str]:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GOATFARM_")}
    env["GOATFARM_ENVIRONMENT"] = "development"
    env["GOATFARM_DB_SSLMODE"] = "disable"
    if database_url is not None:
        env["GOATFARM_DATABASE_URL"] = database_url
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


async def test_a_non_superuser_owner_migrates_and_every_login_verifies_itself(
    topology: Topology,
) -> None:
    """The split-role topology from scratch: the NOSUPERUSER owner ran the
    whole chain (the fixture), the migration granted the runtime logins, and
    each login's own boot check (the CLI's ``verify``) passes; the CLI also
    proves a login lacking a manifest fails, by name."""
    again = _alembic("upgrade", "head", extra=_owner_migration(topology))
    assert again.returncode == 0, again.stdout + again.stderr
    output = again.stdout + again.stderr
    for login in topology.roles.all():
        assert f"{login} +0" in output, output
    owners = await _fetch(
        "SELECT DISTINCT pg_get_userbyid(c.relowner) AS owner FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public'",
        database=topology.database,
    )
    assert [row["owner"] for row in owners] == [topology.migrate]

    for kind, login in topology.roles.by_kind().items():
        verified = _cli("verify", "--kind", kind, database_url=topology.url(login))
        assert verified.returncode == 0, verified.stdout + verified.stderr
        assert f"{login}: every privilege the {kind} login needs is granted" in verified.stdout

    # The backup login checks itself inside backup.sh's own environment
    # (/etc/goatfarm/backup.env), script-only knobs included.
    in_backup_env = _cli(
        "verify",
        "--kind",
        "backup",
        database_url=topology.url(topology.roles.backup),
        GOATFARM_BACKUP_KEEP="30",
        GOATFARM_RECOVERY_INVENTORY_FILE="/secure/goatfarm-recovery-unbound.json",
        GOATFARM_RECOVERY_INVENTORY_MAX_AGE_HOURS="26",
    )
    assert in_backup_env.returncode == 0, in_backup_env.stdout + in_backup_env.stderr

    wrong = _cli("verify", "--kind", "api", database_url=topology.url(topology.roles.worker))
    assert wrong.returncode == 1
    assert "table animals: SELECT, INSERT, UPDATE, DELETE" in wrong.stderr
    assert "table farms: INSERT, UPDATE, DELETE;" in wrong.stderr, "only what it lacks"
    assert f"GOATFARM_DB_API_ROLE={topology.roles.worker}" in wrong.stderr

    # As the owner, `verify` checks every configured role by name.
    owner_view = _cli(
        "verify",
        GOATFARM_MIGRATION_DATABASE_URL=topology.url(topology.migrate),
        **_role_settings(topology.roles),
    )
    assert owner_view.returncode == 0, owner_view.stdout + owner_view.stderr
    for login in topology.roles.all():
        assert login in owner_view.stdout

    # A migration run by a login that does not own the objects (the old
    # restore-as-another-login runbook) cannot grant: PostgreSQL only warns,
    # so the re-check refuses, names the gap and gives the REASSIGN remedy,
    # and the run rolls back.
    await _admin(
        f'REVOKE UPDATE ON TABLE public.screening_images FROM "{topology.roles.worker}"',
        topology.database,
    )
    not_owner = _alembic(
        "upgrade",
        "head",
        extra={
            "GOATFARM_DATABASE_URL": topology.url(topology.roles.api),
            "GOATFARM_MIGRATION_DATABASE_URL": topology.url(topology.roles.api),
            "GOATFARM_DB_WORKER_ROLE": topology.roles.worker,
        },
    )
    assert not_owner.returncode != 0, not_owner.stdout
    assert "screening_images: UPDATE" in not_owner.stderr, not_owner.stderr
    assert "REASSIGN OWNED" in not_owner.stderr
    assert not await _has_in(topology.database, topology.roles.worker, "UPDATE", "screening_images")
    # The CLI's repair refuses the same way and keeps no partial grant.
    not_owner_apply = _cli(
        "apply",
        GOATFARM_MIGRATION_DATABASE_URL=topology.url(topology.roles.api),
        GOATFARM_DB_WORKER_ROLE=topology.roles.worker,
    )
    assert not_owner_apply.returncode == 1, not_owner_apply.stdout + not_owner_apply.stderr
    assert "REASSIGN OWNED" in not_owner_apply.stderr
    assert not await _has_in(topology.database, topology.roles.worker, "UPDATE", "screening_images")

    # Out-of-band repair: a revoked privilege comes back with `apply`.
    await _admin(
        f'REVOKE INSERT ON TABLE public.security_events FROM "{topology.roles.api}"',
        topology.database,
    )
    preview = _cli(
        "apply",
        "--dry-run",
        GOATFARM_MIGRATION_DATABASE_URL=topology.url(topology.migrate),
        **_role_settings(topology.roles),
    )
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert (
        f'GRANT INSERT ON TABLE "public"."security_events" TO "{topology.roles.api}"'
        in preview.stdout
    )
    still = _cli("verify", "--kind", "api", database_url=topology.url(topology.roles.api))
    assert still.returncode == 1, "a dry run grants nothing"
    applied = _cli(
        "apply",
        GOATFARM_MIGRATION_DATABASE_URL=topology.url(topology.migrate),
        **_role_settings(topology.roles),
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    for kind, login in topology.roles.by_kind().items():
        healed = _cli("verify", "--kind", kind, database_url=topology.url(login))
        assert healed.returncode == 0, healed.stdout + healed.stderr


async def test_a_dump_granting_a_missing_role_restores_and_belongs_to_the_owner(
    topology: Topology, tmp_path: pathlib.Path
) -> None:
    """ops-backup-recovery-11 with the real tools, as the runbook's disaster
    recovery: a dump carries GRANTs to the source server's roles. On a new
    server without one of them the single-transaction restore used to abort
    ("role ... does not exist"), and a separate restore login used to own
    every object, so the next migration failed. Now the grants are dropped,
    the migration login owns everything, and the post-restore migration grants
    the runtime logins afresh."""
    pg_dump = shutil.which("pg_dump")
    if pg_dump is None or shutil.which("pg_restore") is None:
        pytest.skip("the PostgreSQL client tools are not installed")
    client = await asyncio.to_thread(
        subprocess.run, [pg_dump, "--version"], capture_output=True, text=True, check=False
    )
    [server] = await _fetch("SELECT current_setting('server_version_num')::int / 10000 AS major")
    version = re.search(r"\)\s+(\d+)", client.stdout)
    assert version is not None, client.stdout
    if int(version.group(1)) < int(server["major"]):
        pytest.skip("pg_dump is older than the server and cannot dump it")
    ghost = _unique("gfx")
    target = f"{ghost}_dr_test"
    restore_login = f"{ghost}_restore"
    await _admin(f'CREATE ROLE "{ghost}" NOLOGIN')
    try:
        # The source server granted a role the new server will not have.
        await _admin(
            f'GRANT SELECT, INSERT ON TABLE public.animals TO "{ghost}"', topology.database
        )
        archive = tmp_path / "goatfarm-dr.dump"
        dumped = await asyncio.to_thread(
            subprocess.run,
            [
                pg_dump,
                "--format=custom",
                "--no-owner",
                "--no-password",
                f"--file={archive}",
                f"--dbname={database_direct_url(topology.database)}",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
        assert dumped.returncode == 0, dumped.stderr
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_name(archive.name + ".sha256").write_text(f"{digest}  {archive.name}\n")
        await _drop_roles([ghost], databases=(topology.database,))

        # The new database, provisioned the documented way, and a restore
        # login that is a member of the migration login.
        provisioned = _provision(target, topology.migrate, topology.roles)
        assert provisioned.returncode == 0, provisioned.stdout + provisioned.stderr
        password = secrets.token_hex(16)
        await _admin(
            f"CREATE ROLE \"{restore_login}\" LOGIN NOSUPERUSER PASSWORD '{password}' "
            f'IN ROLE "{topology.migrate}"'
        )
        host = database_direct_url(target).split("://", 1)[1].split("@", 1)[-1]
        temporary = tmp_path / "restore-tmp"
        temporary.mkdir()
        env = {
            name: value for name, value in os.environ.items() if not name.startswith("GOATFARM_")
        }
        env.update(
            {
                "GOATFARM_ENVIRONMENT": "development",
                "GOATFARM_DB_SSLMODE": "disable",
                "GOATFARM_RESTORE_DATABASE_URL": (
                    f"postgresql+asyncpg://{restore_login}:{password}@{host}"
                ),
                "GOATFARM_RESTORE_CONFIRM": target,
                "GOATFARM_RESTORE_OWNER_ROLE": topology.migrate,
                "TMPDIR": str(temporary),
            }
        )
        restored = await asyncio.to_thread(
            subprocess.run,
            ["bash", str(BACKEND_DIR / "scripts" / "restore.sh"), str(archive)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
        )
        assert restored.returncode == 0, restored.stdout + restored.stderr
        assert f"objects owned by {topology.migrate}" in restored.stdout
        owners = await _fetch(
            "SELECT DISTINCT pg_get_userbyid(c.relowner) AS owner FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public'",
            database=target,
        )
        assert [row["owner"] for row in owners] == [topology.migrate]
        [source_head] = await _fetch(
            "SELECT version_num FROM alembic_version", database=topology.database
        )
        [restored_head] = await _fetch("SELECT version_num FROM alembic_version", database=target)
        assert restored_head["version_num"] == source_head["version_num"]
        # No GRANT was replayed: the runtime logins have nothing yet (only the
        # backup login reads, through the provisioned default privileges).
        assert not await _has_in(target, topology.roles.api, "SELECT", "animals")
        assert not await _has_in(target, topology.roles.worker, "SELECT", "farms")
        assert await _has_in(target, topology.roles.backup, "SELECT", "animals")

        # The runbook's next step: migrate as the owner with the role names,
        # which grants the runtime logins again; each then checks itself.
        migrated = _alembic("upgrade", "head", extra=_owner_migration(topology, target))
        assert migrated.returncode == 0, migrated.stdout + migrated.stderr
        for kind, login in topology.roles.by_kind().items():
            verified = _cli(
                "verify", "--kind", kind, database_url=topology.url(login, database=target)
            )
            assert verified.returncode == 0, verified.stdout + verified.stderr
    finally:
        await _drop_database(target)
        await _drop_roles([ghost, restore_login], databases=(topology.database,))


def _start_uvicorn(port: int, env: dict[str, str]) -> subprocess.Popen[str]:
    return subprocess.Popen(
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


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def test_the_ci_smoke_passes_against_uvicorn_served_as_the_api_login(
    topology: Topology,
) -> None:
    """CI's split-role job, its API part, run here: on the database the owner
    migrated, start the real server as the API login and run
    .github/scripts/split_role_smoke.py against it."""
    [before] = await _fetch(
        "SELECT count(*) AS n FROM farm_owner_history", database=topology.database
    )
    port = _free_port()
    env = {name: value for name, value in os.environ.items() if not name.startswith("GOATFARM_")}
    env.update(
        {
            "GOATFARM_DATABASE_URL": topology.url(topology.roles.api),
            "GOATFARM_ENVIRONMENT": "development",
            "GOATFARM_DB_SSLMODE": "disable",
            "GOATFARM_ALLOWED_HOSTS": '["127.0.0.1", "localhost"]',
            "GOATFARM_AUTH_RATE_LIMIT_ENABLED": "false",
            "GOATFARM_WORKER_ROSTER_ENABLED": "true",
        }
    )
    server = _start_uvicorn(port, env)
    try:
        deadline = time.monotonic() + 60
        while True:
            assert server.poll() is None, server.communicate()[0]
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                assert time.monotonic() < deadline, "uvicorn never listened"
                await asyncio.sleep(0.2)
        smoke = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, str(SMOKE_SCRIPT), f"http://127.0.0.1:{port}"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert smoke.returncode == 0, smoke.stdout + smoke.stderr
        assert "ok: readyz: ready" in smoke.stdout
        assert "ok: tablet PIN sign-in: 200" in smoke.stdout
        assert "ok: enrol a shared tablet: 201 (tablet_devices)" in smoke.stdout
    finally:
        server.terminate()
        try:
            server.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
            server.communicate()
    [after] = await _fetch(
        "SELECT count(*) AS n FROM farm_owner_history", database=topology.database
    )
    assert after["n"] == before["n"] + 1, "the farm was created by the API login"


async def test_apply_refuses_while_a_migration_or_restore_holds_the_writer_lock(
    topology: Topology,
) -> None:
    holder = await asyncpg.connect(topology.url(topology.migrate, driver=""))
    try:
        assert await holder.fetchval(
            "SELECT pg_try_advisory_lock($1)", RELEASE_WRITER_ADVISORY_LOCK_ID
        )
        busy = _cli(
            "apply",
            GOATFARM_MIGRATION_DATABASE_URL=topology.url(topology.migrate),
            **_role_settings(topology.roles),
        )
        assert busy.returncode == 2
        assert "another supported migration or restore writer" in busy.stderr
    finally:
        await holder.close()


def test_the_cli_refuses_a_kind_it_cannot_check() -> None:
    result = _cli("verify", "--kind", "admin", database_url=TEST_URL)
    assert result.returncode == 2
    assert "invalid choice" in result.stderr


def test_the_cli_needs_a_configured_role_to_verify_or_apply_as_owner() -> None:
    result = _cli("apply", GOATFARM_MIGRATION_DATABASE_URL=TEST_URL)
    assert result.returncode == 2
    assert "GOATFARM_DB_API_ROLE" in result.stderr
