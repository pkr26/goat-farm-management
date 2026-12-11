"""The routed-duty permission migration (duties-08, be-team-owner-2).

TASK_CATEGORY_ROLE_MAP sends the monthly WEIGHING round to the MOVER preset
and the 45-day QUARANTINE protocol to the VET preset, but MOVER could not
record weights (animals.weight) and VET could not open the purchase batch
(purchases.view). app/permissions.py now seeds both grants for new farms;
seed_default_roles never rewrites a preset that already exists, so revision
7c3a5e9b1d24 grants them to every LIVE role carrying the preset code,
customised ones included:

- MOVER gains animals.weight, plus animals.view when a customised Mover lacks
  it (PERMISSION_DEPENDENCIES: weight is unusable without the herd view);
- VET gains purchases.view.

Each changed row's revision goes up exactly once, so a role-editor form
opened before the upgrade gets the optimistic-concurrency 409. Tombstoned
rows, custom (code NULL) roles and every other preset are untouched, a rerun
is a no-op, and the downgrade keeps the grants (they cannot be told apart
from an owner's own grant).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import asyncpg
import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from app.db import get_engine
from app.permissions import ROLE_PRESETS
from app.utils import today
from tests.conftest import (
    BACKEND_DIR,
    TEST_DIRECT_URL,
    create_farm,
    owner_with_farm,
    provisioned_worker_login,
)
from tests.test_ui_bug_03_feeding_rations import _stale_roles

MIGRATION_FILE = "7c3a5e9b1d24_routed_duty_assignee_permissions.py"
REVISION = "7c3a5e9b1d24"
PARENT = "d3f5a7c9e1b2"
WORKER_PW = "workerpass123"

# The bundles every farm seeded before this release holds (frozen here).
OLD_MOVER = [
    "dashboard.view",
    "animals.view",
    "animals.move",
    "buckets.view",
    "tasks.view",
    "tasks.complete",
]
OLD_VET = [
    "dashboard.view",
    "animals.view",
    "animals.weight",
    "buckets.view",
    "breeding.view",
    "breeding.manage",
    "kidding.view",
    "kidding.manage",
    "health.view",
    "health.manage",
    "tasks.view",
    "tasks.complete",
]

RoleRow = tuple[str | None, list[str], int, bool]  # code, permissions, revision, tombstoned


def _load_migration() -> ModuleType:
    path = Path(__file__).parents[1] / "alembic/versions" / MIGRATION_FILE
    spec = spec_from_file_location("routed_duty_assignee_permissions", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _migration(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _roles(connection: Connection) -> dict[int, RoleRow]:
    rows = connection.execute(
        text("SELECT id, code, permissions, revision, deleted_at IS NOT NULL FROM roles")
    )
    out: dict[int, RoleRow] = {}
    for role_id, code, permissions, revision, tombstoned in rows:
        decoded = json.loads(permissions) if isinstance(permissions, str) else permissions
        out[int(role_id)] = (code, list(decoded), int(revision), bool(tombstoned))
    return out


def _role_id(connection: Connection, farm_id: int, code: str) -> int:
    return int(
        connection.execute(
            text("SELECT id FROM roles WHERE farm_id = :farm AND code = :code"),
            {"farm": farm_id, "code": code},
        ).scalar_one()
    )


def _set_role(
    connection: Connection, role_id: int, permissions: list[str], *, tombstoned: bool = False
) -> None:
    connection.execute(
        text(
            "UPDATE roles SET permissions = CAST(:permissions AS jsonb), "
            "deleted_at = CASE WHEN :tombstoned THEN timezone('UTC', now()) END "
            "WHERE id = :id"
        ),
        {"permissions": json.dumps(permissions), "tombstoned": tombstoned, "id": role_id},
    )


def _add_custom_role(connection: Connection, farm_id: int, permissions: list[str]) -> int:
    return int(
        connection.execute(
            text(
                "INSERT INTO roles (farm_id, code, name, permissions) "
                "VALUES (:farm, NULL, 'Weigh crew (custom)', CAST(:permissions AS jsonb)) "
                "RETURNING id"
            ),
            {"farm": farm_id, "permissions": json.dumps(permissions)},
        ).scalar_one()
    )


def test_migration_grants_are_exactly_the_preset_additions() -> None:
    """A fresh install seeds what the migration grants an old farm: the new
    presets are the frozen old bundles plus exactly the migrated codes."""
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    presets = {preset["code"]: set(preset["permissions"]) for preset in ROLE_PRESETS}
    assert presets["MOVER"] == set(OLD_MOVER) | {"animals.weight"}
    assert presets["VET"] == set(OLD_VET) | {"purchases.view"}
    assert {code: set(codes) for code, codes in migration.GRANTS.items()} == {
        "MOVER": {"animals.view", "animals.weight"},
        "VET": {"purchases.view"},
    }
    # Decision 5: the Feeder never gets animals.weight.
    assert "animals.weight" not in presets["FEEDER"]


async def test_grants_reach_default_and_customised_live_roles_only(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, farm_name="Default Farm")
    default_farm = int(owner["X-Farm-Id"])
    customised_farm = int((await create_farm(client, owner, "Customised Farm"))["X-Farm-Id"])
    tombstoned_farm = int((await create_farm(client, owner, "Tombstoned Farm"))["X-Farm-Id"])
    fresh_farm = int((await create_farm(client, owner, "Fresh Farm"))["X-Farm-Id"])
    view_less_farm = int((await create_farm(client, owner, "View-less Farm"))["X-Farm-Id"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    f"{label}_{code}": _role_id(sync, farm, code)
                    for label, farm in (
                        ("default", default_farm),
                        ("customised", customised_farm),
                        ("tombstoned", tombstoned_farm),
                        ("fresh", fresh_farm),
                        ("view_less", view_less_farm),
                    )
                    for code in ("MOVER", "VET", "FEEDER")
                }
                # A farm seeded before this release.
                _set_role(sync, ids["default_MOVER"], OLD_MOVER)
                _set_role(sync, ids["default_VET"], OLD_VET)
                # Owner-edited presets: a Mover stripped to the duty board
                # (no herd view at all), a Vet given finance but no breeding.
                _set_role(
                    sync,
                    ids["customised_MOVER"],
                    ["dashboard.view", "buckets.view", "tasks.view", "tasks.complete"],
                )
                _set_role(
                    sync,
                    ids["customised_VET"],
                    [code for code in OLD_VET if code != "breeding.manage"] + ["finance.view"],
                )
                # Already able to weigh but, through a direct edit, without the
                # herd view the weight form depends on: only the view is added.
                _set_role(
                    sync,
                    ids["view_less_MOVER"],
                    ["dashboard.view", "animals.weight", "tasks.view", "tasks.complete"],
                )
                # Tombstoned preset rows authorize nothing and stay as they are.
                _set_role(sync, ids["tombstoned_MOVER"], OLD_MOVER, tombstoned=True)
                _set_role(sync, ids["tombstoned_VET"], OLD_VET, tombstoned=True)
                # A custom role that looks like a Mover is not a Mover.
                ids["custom"] = _add_custom_role(sync, default_farm, OLD_MOVER)
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_roles)

            await connection.run_sync(_migration, "upgrade")
            after = await connection.run_sync(_roles)

            def grown(key: str, *added: str) -> None:
                code, permissions, revision, tombstoned = before[ids[key]]
                assert after[ids[key]] == (
                    code,
                    permissions + list(added),
                    revision + 1,
                    tombstoned,
                ), key

            grown("default_MOVER", "animals.weight")
            grown("default_VET", "purchases.view")
            # Both grants in one step: the revision still moves exactly once.
            grown("customised_MOVER", "animals.view", "animals.weight")
            grown("customised_VET", "purchases.view")
            grown("view_less_MOVER", "animals.view")
            unchanged = {
                "tombstoned_MOVER",
                "tombstoned_VET",
                "custom",
                "fresh_MOVER",
                "fresh_VET",
                "view_less_VET",
                *(
                    f"{label}_FEEDER"
                    for label in ("default", "customised", "tombstoned", "fresh", "view_less")
                ),
            }
            for key in unchanged:
                assert after[ids[key]] == before[ids[key]], key
            # Every other row in the database is untouched as well.
            changed = {
                ids[key]
                for key in (
                    "default_MOVER",
                    "default_VET",
                    "customised_MOVER",
                    "customised_VET",
                    "view_less_MOVER",
                )
            }
            assert {k: v for k, v in after.items() if k not in changed} == {
                k: v for k, v in before.items() if k not in changed
            }
            assert "animals.weight" not in set(after[ids["default_FEEDER"]][1])

            # A rerun is a no-op: no duplicate codes, no second revision bump.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_roles) == after
            for _code, permissions, _revision, _tombstoned in after.values():
                assert len(permissions) == len(set(permissions))

            # The downgrade keeps the grants.
            await connection.run_sync(_migration, "downgrade")
            assert await connection.run_sync(_roles) == after
        finally:
            await transaction.rollback()


async def _alembic(*args: str) -> None:
    env = os.environ.copy()
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


async def _direct(sql: str, *args: object) -> list[asyncpg.Record]:
    connection = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        return list(await connection.fetch(sql, *args))
    finally:
        await connection.close()


async def test_existing_farm_mover_and_vet_can_do_their_duties_after_the_upgrade(
    client: httpx.AsyncClient,
) -> None:
    """Through Alembic itself, on a farm seeded before this release: the
    already-provisioned Mover and Vet are refused before the upgrade and can
    weigh / open the batch after it, and the owner's stale role form is
    refused with a 409 instead of writing the old bundle back."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    team = (await client.get("/api/team", headers=owner)).json()
    role_ids = {role["code"]: role["id"] for role in team["roles"]}
    workers: dict[str, dict[str, str]] = {}
    for code in ("MOVER", "VET"):
        email = f"{code.lower()}@farm.in"
        created = await client.post(
            "/api/team/workers",
            json={"name": code, "email": email, "password": WORKER_PW, "role_id": role_ids[code]},
            headers=owner,
        )
        assert created.status_code == 201, created.text
        headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
        workers[code] = headers | {"X-Farm-Id": str(farm_id)}
    animal = await client.post(
        "/api/animals",
        json={
            "tag_number": "W-1",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "Existing-herd test fixture",
        },
        headers=owner,
    )
    assert animal.status_code == 201, animal.text
    animal_id = animal.json()["id"]
    batch = await client.post(
        "/api/purchases/new",
        json={
            "date": today().isoformat(),
            "supplier": "Kurnool Traders",
            "count": 1,
            "avg_age_months": 7,
            "avg_weight_kg": 15.0,
            "total_price": 10000.0,
            "notes": "",
            "create_animals": True,
        },
        headers=owner,
    )
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]

    await get_engine().dispose()
    try:
        await _alembic("downgrade", PARENT)
        # The farm as an older release seeded it.
        for code, permissions in (("MOVER", OLD_MOVER), ("VET", OLD_VET)):
            await _direct(
                "UPDATE roles SET permissions = $1::jsonb WHERE farm_id = $2 AND code = $3",
                json.dumps(permissions),
                farm_id,
                code,
            )
        # Below a4c6e8f0b2d5 the current API needs role_preset_changes;
        # production repins the previous image before a downgrade
        # (docs/deployment.md).
        stale_mover = next(role for role in await _stale_roles(farm_id) if role["code"] == "MOVER")
        weigh = await client.post(
            f"/api/animals/{animal_id}/weight", json={"weight_kg": 21.0}, headers=workers["MOVER"]
        )
        assert weigh.status_code == 403
        assert weigh.json()["detail"] == "Missing permission: animals.weight"
        detail = await client.get(f"/api/purchases/{batch_id}", headers=workers["VET"])
        assert detail.status_code == 403
        assert detail.json()["detail"] == "Missing permission: purchases.view"
        await get_engine().dispose()

        await _alembic("upgrade", "head")
        version = await _direct("SELECT version_num FROM alembic_version")
        heads = ScriptDirectory(str(BACKEND_DIR / "alembic")).get_heads()
        assert [row["version_num"] for row in version] == heads

        weigh = await client.post(
            f"/api/animals/{animal_id}/weight", json={"weight_kg": 21.0}, headers=workers["MOVER"]
        )
        assert weigh.status_code == 201, weigh.text
        detail = await client.get(f"/api/purchases/{batch_id}", headers=workers["VET"])
        assert detail.status_code == 200, detail.text

        stale_save = await client.put(
            f"/api/team/roles/{stale_mover['id']}",
            json={
                "name": stale_mover["name"],
                "description": stale_mover["description"] or "",
                "permissions": stale_mover["permissions"],
                "expected_revision": stale_mover["revision"],
            },
            headers=owner,
        )
        assert stale_save.status_code == 409, stale_save.text
        fresh = next(
            role
            for role in (await client.get("/api/team", headers=owner)).json()["roles"]
            if role["code"] == "MOVER"
        )
        assert fresh["revision"] == stale_mover["revision"] + 1
        assert "animals.weight" in fresh["permissions"]
    finally:
        await get_engine().dispose()
        await _alembic("upgrade", "head")
        await get_engine().dispose()
