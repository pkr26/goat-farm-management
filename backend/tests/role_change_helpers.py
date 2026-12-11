"""Shared fixtures for the ui-bug-01 tests (Farm Manager loses Plan and Money).

Frozen literals of the historical Farm Manager bundles and texts, the two
revisions' files, and helpers that run the data revision's module functions
inside a caller's connection (rolled back by the module-level tests,
committed by the API tests), read roles, records and events back, and drive
the Team page's API the way the page does.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, text

from app.db import get_engine
from tests.conftest import provisioned_worker_login

VERSIONS = Path(__file__).parents[1] / "alembic" / "versions"
REVISION = "b5d7f9a1c3e6"
SCHEMA_REVISION = "a4c6e8f0b2d5"
# The single head this change chained onto (hfu-09's port).
PARENT = "f1a3c5e7b9d2"
MIGRATION_FILE = "b5d7f9a1c3e6_farm_manager_least_privilege.py"
SCHEMA_FILE = "a4c6e8f0b2d5_role_preset_changes.py"
EVENT = "team.role.preset_migrated"
SETTLED_EVENT = "team.role.change_notice_settled"
KIND = "manager_plan_and_money"
WORKER_PW = "workerpass123"
PLAN_AND_MONEY = ["finance.view", "simulation.view"]
RETIRED = ["milk.view", "milk.manage", "milk.quality"]

# The 26-code MANAGER preset every unedited era holds since 424858f3be22 and
# e4b6d8f0a2c5 (frozen here, in the preset's order before ui-bug-01).
OLD_MANAGER = [
    "dashboard.view",
    "animals.view",
    "animals.create",
    "animals.move",
    "animals.weight",
    "animals.status",
    "buckets.view",
    "breeding.view",
    "breeding.manage",
    "kidding.view",
    "kidding.manage",
    "health.view",
    "health.manage",
    "purchases.view",
    "purchases.manage",
    "feeding.view",
    "feeding.manage",
    "feeding.rations",
    "tasks.view",
    "tasks.view_all",
    "tasks.create",
    "tasks.complete",
    "tasks.verify",
    "finance.view",
    "simulation.view",
    "reports.view",
]
NEW_MANAGER = [code for code in OLD_MANAGER if code not in PLAN_AND_MONEY]
# The goat-era bundle as 896a6201 seeded it, then the two grants appended.
GOAT_ERA_SEEDED = [c for c in OLD_MANAGER if c not in {"feeding.rations", "tasks.view_all"}]
GOAT_ERA_NOW = [*GOAT_ERA_SEEDED, "feeding.rations", "tasks.view_all"]
# The ui-bug-03 era (c588da66): feeding.rations in place, tasks.view_all appended.
UI_BUG_03_ERA_NOW = [c for c in OLD_MANAGER if c != "tasks.view_all"] + ["tasks.view_all"]
# The milk-era bundle (c25894d4, b85a879f): the retired codes after
# feeding.manage, then the two grants appended.
MILK_ERA_SEEDED = [
    *GOAT_ERA_SEEDED[: GOAT_ERA_SEEDED.index("feeding.manage") + 1],
    *RETIRED,
    *GOAT_ERA_SEEDED[GOAT_ERA_SEEDED.index("feeding.manage") + 1 :],
]
MILK_ERA_NOW = [*MILK_ERA_SEEDED, "feeding.rations", "tasks.view_all"]

OLD_GOAT = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "purchases and duties. No payroll, simulations or team admin."
)
OLD_MILK = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "milking, purchases and duties. No payroll, simulations or team admin."
)
OLD_DUTIES03 = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "purchases and duties, and sees the whole team's duties. No payroll, "
    "simulations or team admin."
)
AREAS = "Runs day-to-day operations: herd, breeding, health, feeding, purchases and duties"
TEAM_DUTIES = ", and sees the whole team's duties"
COMPOSED = {
    "new": f"{AREAS}{TEAM_DUTIES}. No money, planning or team admin.",
    "new_no_team_duties": f"{AREAS}. No money, planning or team admin.",
    "give_back": f"{AREAS}{TEAM_DUTIES}. Also sees money and planning; no team admin.",
    "give_back_no_team_duties": f"{AREAS}. Also sees money and planning; no team admin.",
    "neutral": f"{AREAS}{TEAM_DUTIES}.",
    "neutral_no_team_duties": f"{AREAS}.",
}
NEW_TEXT = COMPOSED["new"]
GIVE_BACK_TEXT = COMPOSED["give_back"]
OLD_ACCOUNTANT = "Records income and expenses and watches the P&L; no herd or parlour duties."
NEW_ACCOUNTANT = "Records income and expenses and watches the P&L; no herd duties."

# code, name, description, stored permissions, revision, tombstoned
RoleRow = tuple[str | None, str, str | None, list[str], int, bool]


def load(file: str = MIGRATION_FILE, name: str = "ui_bug_01_data_revision") -> ModuleType:
    spec = spec_from_file_location(name, VERSIONS / file)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_file(connection: Connection, file: str, direction: str) -> None:
    module = load(file, f"run_{file.split('_', 1)[0]}")
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def run(connection: Connection, direction: str) -> None:
    run_file(connection, MIGRATION_FILE, direction)


def decode(value: object) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def roles(connection: Connection) -> dict[int, RoleRow]:
    rows = connection.execute(
        text(
            "SELECT id, code, name, description, permissions, revision, "
            "deleted_at IS NOT NULL FROM roles"
        )
    )
    out: dict[int, RoleRow] = {}
    for role_id, code, name, description, permissions, revision, tombstoned in rows:
        out[int(role_id)] = (
            code,
            name,
            description,
            list(decode(permissions)),
            int(revision),
            bool(tombstoned),
        )
    return out


def records(connection: Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        text(
            "SELECT id, farm_id, role_id, migration, removed_permissions, "
            "previous_permissions, written_permissions, previous_description, "
            "written_description, description_changed, notice_kind, notice_status, "
            "settled_at FROM role_preset_changes ORDER BY id"
        )
    ).mappings()
    out: list[dict[str, Any]] = []
    for row in rows:
        record = dict(row)
        for key in ("removed_permissions", "previous_permissions", "written_permissions"):
            record[key] = decode(record[key])
        out.append(record)
    return out


def events(connection: Connection, event: str | None = None) -> list[dict[str, Any]]:
    """(id, event, summary, targets) of every ledger row, oldest first."""
    statement = "SELECT id, event, summary, targets FROM security_events"
    params: dict[str, Any] = {}
    if event is not None:
        statement += " WHERE event = :event"
        params["event"] = event
    rows = connection.execute(text(statement + " ORDER BY id"), params)
    return [
        {"id": int(row[0]), "event": row[1], "summary": row[2], "targets": decode(row[3])}
        for row in rows
    ]


def role_id(connection: Connection, farm_id: int, code: str) -> int:
    return int(
        connection.execute(
            text("SELECT id FROM roles WHERE farm_id = :farm AND code = :code"),
            {"farm": farm_id, "code": code},
        ).scalar_one()
    )


def set_role(
    connection: Connection,
    role: int,
    permissions: list[str],
    *,
    description: str | None,
    name: str | None = None,
    revision: int | None = None,
    tombstoned: bool = False,
) -> None:
    connection.execute(
        text(
            "UPDATE roles SET permissions = CAST(:permissions AS jsonb), "
            "description = :description, name = COALESCE(:name, name), "
            "revision = COALESCE(:revision, revision), "
            "deleted_at = CASE WHEN :tombstoned THEN timezone('UTC', now()) END "
            "WHERE id = :id"
        ),
        {
            "permissions": json.dumps(permissions),
            "description": description,
            "name": name,
            "revision": revision,
            "tombstoned": tombstoned,
            "id": role,
        },
    )


def custom_role(
    connection: Connection,
    farm_id: int,
    name: str,
    permissions: list[str],
    description: str | None,
) -> int:
    return int(
        connection.execute(
            text(
                "INSERT INTO roles (farm_id, code, name, description, permissions) "
                "VALUES (:farm, NULL, :name, :description, CAST(:permissions AS jsonb)) "
                "RETURNING id"
            ),
            {
                "farm": farm_id,
                "name": name,
                "description": description,
                "permissions": json.dumps(permissions),
            },
        ).scalar_one()
    )


def effective(stored: list[str]) -> set[str]:
    return {code for code in stored if code not in RETIRED}


# --------------------------------------------------------------------------
# Committed helpers for the API tests
# --------------------------------------------------------------------------


async def migrate(seeds: Mapping[int, tuple[list[str], str | None]]) -> None:
    """Put each farm's Farm Manager on the given bundle and text, then run
    the data revision's upgrade, committed."""
    async with get_engine().begin() as connection:
        for farm_id, (permissions, description) in seeds.items():
            await connection.execute(
                text(
                    "UPDATE roles SET permissions = CAST(:permissions AS jsonb), "
                    "description = :description WHERE farm_id = :farm AND code = 'MANAGER'"
                ),
                {
                    "permissions": json.dumps(permissions),
                    "description": description,
                    "farm": farm_id,
                },
            )
        await connection.run_sync(run, "upgrade")


async def run_committed(direction: str) -> None:
    async with get_engine().begin() as connection:
        await connection.run_sync(run, direction)


async def sql(statement: str, **params: Any) -> list[Any]:
    """One committed statement; its rows (if any)."""
    async with get_engine().begin() as connection:
        result = await connection.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def read(reader: Any) -> Any:
    async with get_engine().connect() as connection:
        return await connection.run_sync(reader)


async def worker(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    code: str,
    email: str,
    *,
    role: int | None = None,
) -> dict[str, str]:
    """A provisioned, rotated worker on the owner's farm in the role with ``code``."""
    if role is None:
        team = (await client.get("/api/team", headers=owner)).json()
        role = next(r["id"] for r in team["roles"] if r["code"] == code)
    created = await client.post(
        "/api/team/workers",
        json={"name": "Ramesh", "email": email, "password": WORKER_PW, "role_id": role},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


async def team(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.get("/api/team", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def by_code(payload: dict[str, Any], code: str = "MANAGER") -> dict[str, Any]:
    role: dict[str, Any] = next(r for r in payload["roles"] if r["code"] == code)
    return role


async def put_role(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    role: dict[str, Any],
    **changes: Any,
) -> httpx.Response:
    """PUT the role as the role editor sends it, with ``changes`` applied."""
    body = {
        "name": role["name"],
        "description": role["description"] or "",
        "permissions": role["permissions"],
        "expected_revision": role["revision"],
    } | changes
    return await client.put(f"/api/team/roles/{role['id']}", json=body, headers=headers)


async def give_back(
    client: httpx.AsyncClient, owner: dict[str, str], notice: dict[str, Any] | None = None
) -> httpx.Response:
    """Give back exactly as the Team page builds it."""
    payload = await team(client, owner)
    if notice is None:
        [notice] = payload["role_changes"]
    role = next(r for r in payload["roles"] if r["id"] == notice["role_id"])
    permissions = list(dict.fromkeys([*role["permissions"], *notice["missing_permissions"]]))
    return await client.put(
        f"/api/team/roles/{role['id']}",
        json={
            "name": role["name"],
            "description": notice["give_back_description"],
            "permissions": permissions,
            "expected_revision": role["revision"],
        },
        headers=owner,
    )


async def keep(client: httpx.AsyncClient, owner: dict[str, str], notice_id: int) -> httpx.Response:
    return await client.post(f"/api/team/role-changes/{notice_id}/dismiss", headers=owner)


async def delegate(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    email: str,
    permissions: list[str],
    name: str = "Team admin",
) -> dict[str, str]:
    """A worker in a custom role holding ``permissions`` (team.manage among them)."""
    created = await client.post(
        "/api/team/roles",
        json={"name": name, "description": "", "permissions": permissions},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return await worker(client, owner, "", email, role=int(created.json()["id"]))


PLAN_AND_MONEY_GETS = ("/api/finance", "/api/planner/plans", "/api/simulation/scenarios")


async def plan_and_money_statuses(client: httpx.AsyncClient, headers: dict[str, str]) -> set[int]:
    return {(await client.get(url, headers=headers)).status_code for url in PLAN_AND_MONEY_GETS}
