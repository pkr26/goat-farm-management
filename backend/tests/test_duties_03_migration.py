"""duties-03: the data revision e4b6d8f0a2c5.

Two repairs for farms seeded before this release:

* every live Farm Manager role (code MANAGER) that holds tasks.view gains
  tasks.view_all ("See the whole team's duties"), the supervisory view the
  preset now carries (UI-003). Never a Cleaner Manager, never a custom role.
* the duties a non-owner created with nobody assigned (each became an
  owner-only to-do the creator never saw again, be-tasks-2) go back to the
  creator: PENDING manual duties with no role and no worker, created by
  someone other than the owner who still holds an active membership in a
  live role that can see and complete duties. Every other row stays as it is.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, select, text, update

from app.db import get_engine, get_sessionmaker
from app.models import FarmMembership, Role, Task, User
from app.utils import today, utcnow

from .conftest import BACKEND_DIR, create_farm, owner_with_farm
from .test_tasks_extended import make_custom_role, role_id, worker_headers
from .test_ui_bug_03_feeding_rations import OLD_MANAGER, _alembic, _direct

REVISION = "e4b6d8f0a2c5"
PARENT = "d6a8c0e2f4b7"
MIGRATION_FILE = "e4b6d8f0a2c5_team_duties_view_all.py"
GRANT = "tasks.view_all"

RoleRow = tuple[str | None, list[str], int, bool]
TaskRow = tuple[int | None, int | None]


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("duties_03_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _roles(connection: Connection) -> dict[int, RoleRow]:
    out: dict[int, RoleRow] = {}
    for role_key, code, permissions, revision, tombstoned in connection.execute(
        text("SELECT id, code, permissions, revision, deleted_at IS NOT NULL FROM roles")
    ):
        decoded = json.loads(permissions) if isinstance(permissions, str) else permissions
        out[int(role_key)] = (code, list(decoded), int(revision), bool(tombstoned))
    return out


def _tasks(connection: Connection) -> dict[int, TaskRow]:
    return {
        int(task_id): (role, user)
        for task_id, role, user in connection.execute(
            text("SELECT id, assigned_role_id, assigned_user_id FROM tasks")
        )
    }


def _set_permissions(connection: Connection, role_key: int, permissions: list[str]) -> None:
    connection.execute(
        text("UPDATE roles SET permissions = CAST(:p AS jsonb) WHERE id = :id"),
        {"p": json.dumps(permissions), "id": role_key},
    )


def _count(connection: Connection) -> int:
    return int(connection.execute(text(_load_migration().COUNT_SQL)).scalar_one())


def _documented_count(connection: Connection) -> int:
    """The rehearsal query docs/deployment.md gives the operator."""
    doc = (BACKEND_DIR.parent / "docs" / "deployment.md").read_text()
    section = doc.split("### Duties nobody could see (duties-03)", 1)[1]
    query = section.split("```sql", 1)[1].split("```", 1)[0]
    return int(connection.execute(text(query.strip().rstrip(";"))).scalar_one())


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@pytest.fixture()
def migration_log() -> Iterator[_Records]:
    logger = logging.getLogger("alembic.runtime.migration")
    handler = _Records()
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)


async def _hidden_duty(
    farm_id: int,
    title: str,
    created_by_id: int | None,
    *,
    status: str = "PENDING",
    auto_generated: bool = False,
    assigned_role_id: int | None = None,
) -> int:
    """A duty row as the pre-fix API stored it (it now refuses the shape)."""
    extras: dict[str, object] = {}
    if status == "DONE":
        extras["completed_at"] = utcnow()
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=today() - timedelta(days=2),
            status=status,
            category="OTHER",
            auto_generated=auto_generated,
            assigned_role_id=assigned_role_id,
            assigned_user_id=None,
            created_by_id=created_by_id,
            **extras,
        )
        db.add(task)
        await db.commit()
        return task.id


def test_the_revision_chains_onto_the_current_head() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    assert migration.GRANT == GRANT
    assert migration.PRESET == "MANAGER"
    # A later revision may follow it (breeding-04's f2a4c6e8b0d3 does): it
    # stays in the single head's history.
    script = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}


async def test_the_upgrade_grants_managers_and_hands_hidden_duties_back(
    client: httpx.AsyncClient, migration_log: _Records
) -> None:
    owner = await owner_with_farm(client, "d03-mig-owner@farm.in", farm_name="Old Farm")
    farm_id = int(owner["X-Farm-Id"])
    other_farm = int((await create_farm(client, owner, "Second Farm"))["X-Farm-Id"])
    fresh_farm = int((await create_farm(client, owner, "Fresh Farm"))["X-Farm-Id"])
    _manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03-mig-mgr@farm.in")
    _paused, paused_id = await worker_headers(client, owner, "MANAGER", "d03-mig-paused@farm.in")
    _gone, gone_id = await worker_headers(client, owner, "MANAGER", "d03-mig-gone@farm.in")
    _cm, cm_id = await worker_headers(client, owner, "CLEANER_MANAGER", "d03-mig-cm@farm.in")
    planner_role = await make_custom_role(
        client, owner, "Planner (no complete)", ["tasks.view", "tasks.create"]
    )
    retired_role = await make_custom_role(
        client, owner, "Retired crew lead", ["tasks.view", "tasks.create", "tasks.complete"]
    )
    for email, rid in (
        ("d03-mig-plan@farm.in", planner_role),
        ("d03-mig-ret@farm.in", retired_role),
    ):
        response = await client.post(
            "/api/team/workers",
            json={"name": "Lead", "email": email, "password": "workerpass123", "role_id": rid},
            headers=owner,
        )
        assert response.status_code == 201, response.text
    async with get_sessionmaker()() as db:
        planner_id = (
            await db.execute(select(User.id).where(User.email == "d03-mig-plan@farm.in"))
        ).scalar_one()
        retired_id = (
            await db.execute(select(User.id).where(User.email == "d03-mig-ret@farm.in"))
        ).scalar_one()
        owner_id = (
            await db.execute(select(User.id).where(User.email == "d03-mig-owner@farm.in"))
        ).scalar_one()
        await db.execute(
            update(FarmMembership)
            .where(FarmMembership.farm_id == farm_id, FarmMembership.user_id == paused_id)
            .values(is_active=False)
        )
        await db.execute(
            update(User)
            .where(User.id == gone_id)
            .values(deleted_at=utcnow(), name=None, email=f"deleted-{gone_id}@deleted.invalid")
        )
        await db.execute(update(Role).where(Role.id == retired_role).values(deleted_at=utcnow()))
        await db.commit()
    manager_role = await role_id(client, owner, "MANAGER")
    cleaner_role = await role_id(client, owner, "CLEANER")

    repaired = await _hidden_duty(farm_id, "Fix water trough float", manager_id)
    cm_repaired = await _hidden_duty(farm_id, "Lime the drain", cm_id)
    untouched = {
        "owner_todo": await _hidden_duty(farm_id, "Call the bank", owner_id),
        "done": await _hidden_duty(farm_id, "Old done duty", manager_id, status="DONE"),
        "generated": await _hidden_duty(farm_id, "Generated", manager_id, auto_generated=True),
        "paused": await _hidden_duty(farm_id, "Paused creator", paused_id),
        "deleted": await _hidden_duty(farm_id, "Deleted creator", gone_id),
        "no_complete": await _hidden_duty(farm_id, "Planner duty", planner_id),
        "retired_role": await _hidden_duty(farm_id, "Retired role duty", retired_id),
        "assigned": await _hidden_duty(
            farm_id, "Already routed", manager_id, assigned_role_id=cleaner_role
        ),
        "nobody": await _hidden_duty(farm_id, "Creator unknown", None),
        # The manager is a member of the first farm only.
        "other_farm": await _hidden_duty(other_farm, "Other farm duty", manager_id),
    }

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    "default_MANAGER": manager_role,
                    "stripped_MANAGER": _role_of(sync, other_farm, "MANAGER"),
                    "cleaner_manager": _role_of(sync, farm_id, "CLEANER_MANAGER"),
                    "fresh_MANAGER": _role_of(sync, fresh_farm, "MANAGER"),
                }
                # A farm seeded before this release.
                _set_permissions(sync, ids["default_MANAGER"], OLD_MANAGER)
                # An owner-edited Manager with no duty board at all.
                _set_permissions(
                    sync,
                    ids["stripped_MANAGER"],
                    [code for code in OLD_MANAGER if not code.startswith("tasks.")],
                )
                return ids

            ids = await connection.run_sync(arrange)
            roles_before = await connection.run_sync(_roles)
            tasks_before = await connection.run_sync(_tasks)
            # Both rehearsal queries count exactly the rows the upgrade repairs.
            assert await connection.run_sync(_count) == 2
            assert await connection.run_sync(_documented_count) == 2

            await connection.run_sync(_run, "upgrade")
            roles_after = await connection.run_sync(_roles)
            tasks_after = await connection.run_sync(_tasks)

            code, permissions, revision, tombstoned = roles_before[ids["default_MANAGER"]]
            assert roles_after[ids["default_MANAGER"]] == (
                code,
                [*permissions, GRANT],
                revision + 1,
                tombstoned,
            )
            changed_roles = {ids["default_MANAGER"]}
            assert {k: v for k, v in roles_after.items() if k not in changed_roles} == {
                k: v for k, v in roles_before.items() if k not in changed_roles
            }
            # The fresh farm's Manager was seeded with it; nobody else holds it.
            assert GRANT in roles_after[ids["fresh_MANAGER"]][1]
            assert GRANT not in roles_after[ids["stripped_MANAGER"]][1]
            assert GRANT not in roles_after[ids["cleaner_manager"]][1]
            for role_code, perms, _rev, _tomb in roles_after.values():
                if GRANT in perms:
                    assert role_code == "MANAGER"
                assert len(perms) == len(set(perms))

            cm_role = ids["cleaner_manager"]
            assert tasks_after[repaired] == (manager_role, manager_id)
            assert tasks_after[cm_repaired] == (cm_role, cm_id)
            repaired_rows = {repaired, cm_repaired}
            assert {k: v for k, v in tasks_after.items() if k not in repaired_rows} == {
                k: v for k, v in tasks_before.items() if k not in repaired_rows
            }
            for key in untouched:
                assert tasks_after[untouched[key]] == tasks_before[untouched[key]], key

            report = "\n".join(migration_log.messages)
            assert "granted tasks.view_all to 1 live MANAGER role(s)" in report
            assert "handed 2 hidden duty(ies) back to their creators" in report
            # Pending manual duties of a non-owner creator the repair cannot
            # reach are listed for the owner (paused, deleted, no complete,
            # retired role, other farm).
            assert "5 hidden duty(ies) stay with the owner" in report
            for key in ("paused", "deleted", "no_complete", "retired_role", "other_farm"):
                assert f"task id={untouched[key]} " in report, key
            for key in ("owner_todo", "done", "generated", "assigned", "nobody"):
                assert f"task id={untouched[key]} " not in report, key
            assert await connection.run_sync(_count) == 0

            # A rerun is a no-op: no second revision bump, no further rows.
            migration_log.messages.clear()
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_roles) == roles_after
            assert await connection.run_sync(_tasks) == tasks_after
            rerun = "\n".join(migration_log.messages)
            assert "granted tasks.view_all to 0 live MANAGER role(s)" in rerun
            assert "handed 0 hidden duty(ies) back to their creators" in rerun

            # The downgrade takes tasks.view_all out of every role that holds
            # it (the older catalog has no such code), one revision bump each,
            # and leaves the handed-back duties with their creators.
            await connection.run_sync(_run, "downgrade")
            roles_down = await connection.run_sync(_roles)
            carriers = {k for k, v in roles_after.items() if GRANT in v[1]}
            assert carriers >= {ids["default_MANAGER"], ids["fresh_MANAGER"]}
            for role_key, (rc, perms, rev, tomb) in roles_after.items():
                if role_key in carriers:
                    assert roles_down[role_key] == (
                        rc,
                        [p for p in perms if p != GRANT],
                        rev + 1,
                        tomb,
                    ), role_key
                else:
                    assert roles_down[role_key] == roles_after[role_key], role_key
            assert roles_down[ids["default_MANAGER"]][1] == roles_before[ids["default_MANAGER"]][1]
            assert await connection.run_sync(_tasks) == tasks_after

            # And the upgrade applies again after a rollback.
            await connection.run_sync(_run, "upgrade")
            again = await connection.run_sync(_roles)
            assert GRANT in again[ids["default_MANAGER"]][1]
            assert await connection.run_sync(_tasks) == tasks_after
        finally:
            await transaction.rollback()


def _role_of(connection: Connection, farm_id: int, code: str) -> int:
    return int(
        connection.execute(
            text("SELECT id FROM roles WHERE farm_id = :farm AND code = :code"),
            {"farm": farm_id, "code": code},
        ).scalar_one()
    )


async def test_through_alembic_the_manager_sees_his_hidden_duty_and_the_team(
    client: httpx.AsyncClient,
) -> None:
    """On a farm seeded before this release: before the upgrade the Manager's
    own unassigned duty and the Cleaner's overdue duty are both invisible to
    him; after it, both are on his board."""
    owner = await owner_with_farm(client, "d03-e2e-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03-e2e-mgr@farm.in")
    cleaner_role = await role_id(client, owner, "CLEANER")
    team_duty = await client.post(
        "/api/tasks",
        json={
            "title": "Scrub the kidding pens",
            "due_date": (today() - timedelta(days=2)).isoformat(),
            "category": "CLEANING",
            "assigned_role_id": cleaner_role,
        },
        headers=owner,
    )
    assert team_duty.status_code == 201, team_duty.text
    hidden = await _hidden_duty(farm_id, "Fix water trough float", manager_id)

    async def board_ids() -> set[int]:
        response = await client.get("/api/tasks", headers=manager)
        assert response.status_code == 200, response.text
        body = response.json()
        return {row["id"] for tab in ("today", "overdue", "upcoming") for row in body[tab]}

    await get_engine().dispose()
    try:
        await _alembic("downgrade", PARENT)
        stored = await _direct(
            "SELECT permissions::text AS p FROM roles WHERE farm_id = $1 AND code = 'MANAGER'",
            farm_id,
        )
        assert GRANT not in json.loads(stored[0]["p"])
        await get_engine().dispose()
        assert await board_ids() == set()
        await get_engine().dispose()

        await _alembic("upgrade", "head")
        version = await _direct("SELECT version_num FROM alembic_version")
        heads = ScriptDirectory(str(BACKEND_DIR / "alembic")).get_heads()
        assert [row["version_num"] for row in version] == heads
        assert await board_ids() == {team_duty.json()["id"], hidden}
    finally:
        await get_engine().dispose()
        await _alembic("upgrade", "head")
        await get_engine().dispose()


def test_restore_floor_knows_the_new_revision() -> None:
    import subprocess

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr
