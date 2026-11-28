"""Independent verification of duties-08 (be-team-owner-2).

The monthly WEIGHING round routes to the Animal Mover and the 45-day
QUARANTINE protocol to the Veterinarian. Before the fix neither preset held
what its duty needs (animals.weight / purchases.view), so the weigh round was
ticked done with no weights saved and the vet could not open the batch her
protocol duties belong to.

These tests come at the change from angles the implementer's own suite does
not: the seeded rows of a live farm (not just the Python presets), every
duty the generators actually create, the shared-tablet PIN path a Telugu
field worker really uses, tenancy, the neighbouring roles that must NOT gain
anything, the finance facts purchases.view must not unmask, and the data
migration over a realistic multi-farm snapshot (empty, already-granted,
renamed, look-alike, tombstoned and high-revision rows), its offline SQL
rendering, and an upgrade/downgrade/upgrade cycle.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text

from app.db import get_engine, get_sessionmaker
from app.models import Farm, Role, Task, TaskCategory, WeightRecord
from app.permissions import (
    PERMISSION_DEPENDENCIES,
    ROLE_PRESETS,
    TASK_CATEGORY_ACTION_PERMISSIONS,
    TASK_CATEGORY_CONTEXT_PERMISSIONS,
    TASK_CATEGORY_ROLE_MAP,
    task_role_codes,
)
from app.services.cadence import ensure_cadence_tasks
from app.utils import today

from .conftest import BACKEND_DIR, create_farm, owner_with_farm, provisioned_worker_login
from .type_helpers import JsonObject, json_int, json_object, json_objects

WORKER_PW = "workerpass123"
MIGRATION_FILE = "7c3a5e9b1d24_routed_duty_assignee_permissions.py"
REVISION = "7c3a5e9b1d24"
PARENT = "d3f5a7c9e1b2"

MOVER_DESCRIPTION = (
    "Moves animals between buckets; completes bucket-move duties and records weights on weigh days."
)
VET_DESCRIPTION = (
    "Examines animals, records health events, ultrasounds, vaccinations and "
    "kiddings, and runs the quarantine health protocol for purchase batches."
)

# The bundles a farm seeded before this release holds (frozen from HEAD).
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


def _needs(category: str) -> set[str]:
    """What an assignee of ``category`` must hold, dependency-closed."""
    required = (
        {"tasks.view", "tasks.complete"}
        | TASK_CATEGORY_ACTION_PERMISSIONS[category]
        | TASK_CATEGORY_CONTEXT_PERMISSIONS[category]
    )
    return required | {PERMISSION_DEPENDENCIES[c] for c in required if c in PERMISSION_DEPENDENCIES}


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------


async def _team_roles(client: httpx.AsyncClient, owner: dict[str, str]) -> list[JsonObject]:
    resp = await client.get("/api/team", headers=owner)
    assert resp.status_code == 200, resp.text
    return json_objects(resp.json()["roles"])


async def _role_id(client: httpx.AsyncClient, owner: dict[str, str], code: str) -> int:
    return json_int(next(r["id"] for r in await _team_roles(client, owner) if r["code"] == code))


async def _worker(
    client: httpx.AsyncClient, owner: dict[str, str], code: str, email: str
) -> tuple[dict[str, str], int]:
    rid = await _role_id(client, owner, code)
    created = await client.post(
        "/api/team/workers",
        json={"name": code.title(), "email": email, "password": WORKER_PW, "role_id": rid},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    headers, user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}, user_id


async def _animal(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    tag: str,
    *,
    bucket: str = "FOUNDATION",
    **extra: object,
) -> int:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": bucket,
            "historical_import_reason": "Existing-herd test fixture",
        }
        | extra,
        headers=owner | {"Idempotency-Key": f"animal-{tag}"},
    )
    assert resp.status_code == 201, resp.text
    return json_int(resp.json()["id"])


async def _batch(client: httpx.AsyncClient, owner: dict[str, str], supplier: str) -> int:
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": today().isoformat(),
            "supplier": supplier,
            "origin_market": "Bodhan santha",
            "count": 2,
            "avg_age_months": 7,
            "avg_weight_kg": 15.0,
            "total_price": 18000.0,
            "notes": "",
            "create_animals": True,
        },
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    return json_int(resp.json()["id"])


async def _tasks(client: httpx.AsyncClient, headers: dict[str, str]) -> list[JsonObject]:
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = json_object(resp.json())
    return json_objects(
        tabs["today"] + tabs["overdue"] + tabs["upcoming"] + tabs["awaiting"] + tabs["completed"]
    )


async def _run_cadence(farm_id: int) -> None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await ensure_cadence_tasks(db, farm)
        await db.commit()


async def _weight_count(animal_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(WeightRecord)
                    .where(WeightRecord.animal_id == animal_id)
                )
            ).scalar_one()
        )


# ---------------------------------------------------------------------------
# Presets as a live farm stores them
# ---------------------------------------------------------------------------


async def test_new_farm_seeds_the_routed_duty_grants_and_the_spec_descriptions(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    roles = {r["code"]: r for r in await _team_roles(client, owner)}

    mover = roles["MOVER"]
    assert "animals.weight" in mover["permissions"]
    assert "animals.view" in mover["permissions"]
    assert mover["description"] == MOVER_DESCRIPTION
    # Weighing is not procurement or herd admin: nothing else was added.
    assert set(mover["permissions"]) == set(OLD_MOVER) | {"animals.weight"}

    vet = roles["VET"]
    assert "purchases.view" in vet["permissions"]
    assert "purchases.manage" not in vet["permissions"]
    assert "finance.view" not in vet["permissions"]
    assert vet["description"] == VET_DESCRIPTION
    assert set(vet["permissions"]) == set(OLD_VET) | {"purchases.view"}

    # README decisions 4 and 5 stand: the Feeder keeps the trough round and
    # never gets the scale.
    assert TASK_CATEGORY_ROLE_MAP["WATER"] == "FEEDER"
    assert TASK_CATEGORY_ROLE_MAP["WEIGHING"] == "MOVER"
    assert "animals.weight" not in roles["FEEDER"]["permissions"]
    for code, role in roles.items():
        if code not in {"MOVER", "VET"}:
            preset = next(p for p in ROLE_PRESETS if p["code"] == code)
            assert set(role["permissions"]) == set(preset["permissions"]), code


async def test_seeded_roles_hold_every_need_of_the_duties_routed_to_them(
    client: httpx.AsyncClient,
) -> None:
    """The invariant over the DATABASE rows a new farm is seeded with, not
    over the Python presets: what a Mover or Vet actually gets."""
    owner = await owner_with_farm(client)
    roles = {r["code"]: set(r["permissions"]) for r in await _team_roles(client, owner)}
    gaps = {
        f"{category}->{code}": sorted(_needs(category) - roles[code])
        for category in TASK_CATEGORY_ROLE_MAP
        for code in task_role_codes(category)
        if _needs(category) - roles[code]
    }
    assert gaps == {}
    # Non-vacuous for the two gaps this cluster closes.
    assert {"animals.weight", "animals.view"} <= _needs("WEIGHING")
    assert "purchases.view" in _needs("QUARANTINE")


async def test_every_generated_duty_lands_on_a_role_that_can_do_it(
    client: httpx.AsyncClient,
) -> None:
    """Run the real generators (cadence sweep + quarantine intake) and check
    every role-assigned duty they create against the role's stored grants."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _animal(client, owner, "NZB-001")
    await _animal(
        client,
        owner,
        "NZB-002",
        bucket="FEMALE_KIDS",
        date_of_birth=(today() - timedelta(days=120)).isoformat(),
    )
    await _batch(client, owner, "Armoor traders")
    await _run_cadence(farm_id)

    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task.category, Role.code, Role)
                .join(Role, Role.id == Task.assigned_role_id)
                .where(Task.farm_id == farm_id)
            )
        ).all()
    assert rows
    categories = {category for category, _code, _role in rows}
    assert {"WEIGHING", "QUARANTINE"} <= categories
    gaps = {
        f"{category}->{code}": sorted(_needs(category) - role.permission_set())
        for category, code, role in rows
        if _needs(category) - role.permission_set()
    }
    assert gaps == {}
    assert {code for category, code, _role in rows if category == "WEIGHING"} == {"MOVER"}
    assert {code for category, code, _role in rows if category == "QUARANTINE"} == {"VET"}


def test_both_maps_cover_the_whole_category_vocabulary_with_known_codes() -> None:
    categories = {category.value for category in TaskCategory}
    assert set(TASK_CATEGORY_ACTION_PERMISSIONS) == categories
    assert set(TASK_CATEGORY_CONTEXT_PERMISSIONS) == categories
    # Only the declared needs; the context map grants nothing else
    # implicitly (HEAT_WATCH stays empty until UI-055). feeding-05 adds the
    # grouped feed reminder's Stock page (feeding.view).
    assert {k: v for k, v in TASK_CATEGORY_CONTEXT_PERMISSIONS.items() if v} == {
        "QUARANTINE": frozenset({"purchases.view"}),
        "FEED_REORDER": frozenset({"feeding.view"}),
    }
    assert TASK_CATEGORY_CONTEXT_PERMISSIONS["HEAT_WATCH"] == frozenset()
    assert TASK_CATEGORY_ACTION_PERMISSIONS["WEIGHING"] == frozenset({"animals.weight"})
    assert TASK_CATEGORY_ACTION_PERMISSIONS["OTHER"] == frozenset()


# ---------------------------------------------------------------------------
# The weigh day, end to end, on the shared tablet
# ---------------------------------------------------------------------------


@pytest.fixture
def _clear_pin_limiters() -> Iterator[None]:
    from app.api.auth import worker_roster_farm_limiter
    from app.ratelimit import auth_limiter

    auth_limiter.clear()
    worker_roster_farm_limiter.clear()
    yield
    auth_limiter.clear()
    worker_roster_farm_limiter.clear()


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_mover_on_the_tablet_pin_session_weighs_the_round_once_per_animal(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Ramesh",
            "email": "ramesh-mover@farm.in",
            "role_id": await _role_id(client, owner, "MOVER"),
            "pin": "4321",
        },
        headers={**owner, "Idempotency-Key": "create-ramesh"},
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": created.json()["id"], "pin": "4321"},
    )
    assert login.status_code == 200, login.text
    tablet = {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Farm-Id": str(farm_id),
    }
    grower = await _animal(
        client,
        owner,
        "NZB-101",
        bucket="FEMALE_KIDS",
        date_of_birth=(today() - timedelta(days=120)).isoformat(),
    )
    doe = await _animal(client, owner, "NZB-102")
    await _run_cadence(farm_id)
    perms = await client.get("/api/auth/permissions", headers=tablet)
    assert perms.status_code == 200, perms.text
    assert "animals.weight" in perms.text

    duty = next(t for t in await _tasks(client, tablet) if t["category"] == "WEIGHING")
    assert duty["assigned_role_name"] == "Animal Mover"
    assert duty["action_url"] is None  # generic-completed, as before

    first = await client.post(
        f"/api/animals/{grower}/weight",
        json={"weight_kg": 18.4},
        headers={**tablet, "Idempotency-Key": "weigh-NZB-101"},
    )
    assert first.status_code == 201, first.text
    # The tablet's offline outbox replays the same write after a reconnect:
    # one weight, not two.
    replay = await client.post(
        f"/api/animals/{grower}/weight",
        json={"weight_kg": 18.4},
        headers={**tablet, "Idempotency-Key": "weigh-NZB-101"},
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == first.json()["id"]
    second = await client.post(
        f"/api/animals/{doe}/weight", json={"weight_kg": 31.0, "bcs": 3}, headers=tablet
    )
    assert second.status_code == 201, second.text
    assert await _weight_count(grower) == 1
    assert await _weight_count(doe) == 1

    owner_view = await client.get(f"/api/animals/{grower}", headers=owner)
    assert owner_view.status_code == 200, owner_view.text
    assert owner_view.json()["animal"]["latest_weight_kg"] == 18.4

    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=tablet)
    assert done.status_code == 200, done.text

    # The grant is weighing, not herd administration.
    status = await client.post(
        f"/api/animals/{doe}/status",
        json={"new_status": "SOLD", "sale_price": 9000},
        headers=tablet,
    )
    assert status.status_code == 403
    assert status.json()["detail"] == "Missing permission: animals.status"
    batch = await client.get("/api/purchases", headers=tablet)
    assert batch.status_code == 403
    assert batch.json()["detail"] == "Missing permission: purchases.view"


async def test_mover_weight_writes_stay_inside_his_farm(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    mover, _ = await _worker(client, owner, "MOVER", "mover-a@farm.in")
    other_farm = await create_farm(client, owner, "Bodhan Farm")
    foreign = await _animal(client, other_farm, "BDN-001")

    via_home = await client.post(
        f"/api/animals/{foreign}/weight", json={"weight_kg": 20.0}, headers=mover
    )
    assert via_home.status_code == 404, via_home.text
    via_foreign = await client.post(
        f"/api/animals/{foreign}/weight",
        json={"weight_kg": 20.0},
        headers=mover | {"X-Farm-Id": other_farm["X-Farm-Id"]},
    )
    assert via_foreign.status_code in {403, 404}, via_foreign.text
    assert await _weight_count(foreign) == 0


async def test_feeder_and_cleaner_gain_nothing_from_the_routed_duty_grants(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = await _animal(client, owner, "NZB-201")
    batch = await _batch(client, owner, "Nizamabad market")
    feeder, _ = await _worker(client, owner, "FEEDER", "feeder@farm.in")
    cleaner, _ = await _worker(client, owner, "CLEANER", "cleaner@farm.in")
    buyer, _ = await _worker(client, owner, "BUYER", "buyer@farm.in")

    weigh = await client.post(
        f"/api/animals/{animal}/weight", json={"weight_kg": 25.0}, headers=feeder
    )
    assert weigh.status_code == 403
    assert weigh.json()["detail"] == "Missing permission: animals.weight"
    for headers in (feeder, cleaner):
        resp = await client.get(f"/api/purchases/{batch}", headers=headers)
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Missing permission: purchases.view"
    # The procurement officer still cannot weigh (unchanged preset).
    weigh = await client.post(
        f"/api/animals/{animal}/weight", json={"weight_kg": 25.0}, headers=buyer
    )
    assert weigh.status_code == 403
    assert await _weight_count(animal) == 0


# ---------------------------------------------------------------------------
# The vet and the quarantine batch
# ---------------------------------------------------------------------------


async def test_vet_opens_the_batch_sees_its_intake_history_and_closes_a_protocol_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    vet, vet_id = await _worker(client, owner, "VET", "vet@farm.in")
    batch_id = await _batch(client, owner, "Yellareddy traders")

    detail = await client.get(f"/api/purchases/{batch_id}", headers=vet)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    # What the vet needs for the intake assessment.
    assert body["batch"]["origin_market"] == "Bodhan santha"
    assert body["animals_total"] == 2
    assert all(a["current_bucket"] == "QUARANTINE" for a in body["animals"])
    tasks = json_objects(body["tasks"])
    quarantine = [t for t in tasks if t["category"] == "QUARANTINE"]
    assert quarantine
    # Full task shapes (tasks.view), routed to her role.
    assert {t["assigned_role_name"] for t in quarantine} == {"Veterinarian"}
    arrival = min(quarantine, key=lambda t: (t["due_date"], t["id"]))
    assert arrival["due_date"] == today().isoformat()

    done = await client.post(f"/api/tasks/{arrival['id']}/complete", headers=vet)
    assert done.status_code == 200, done.text
    assert done.json()["completed_by_id"] == vet_id
    again = await client.get(f"/api/purchases/{batch_id}", headers=vet)
    assert again.status_code == 200, again.text
    closed = next(t for t in again.json()["tasks"] if t["id"] == arrival["id"])
    assert closed["status"] == "DONE"

    # Read-only: she cannot create batches.
    create = await client.post(
        "/api/purchases/new",
        json={"date": today().isoformat(), "count": 1},
        headers=vet,
    )
    assert create.status_code == 403
    assert create.json()["detail"] == "Missing permission: purchases.manage"


async def test_vet_purchase_view_is_tenant_scoped(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    vet, _ = await _worker(client, owner, "VET", "vet-a@farm.in")
    home_batch = await _batch(client, owner, "Home supplier")
    other_farm = await create_farm(client, owner, "Armoor Farm")
    foreign_batch = await _batch(client, other_farm, "Foreign supplier")

    listing = await client.get("/api/purchases", headers=vet)
    assert listing.status_code == 200, listing.text
    assert {b["id"] for b in listing.json()["batches"]} == {home_batch}
    assert "Foreign supplier" not in listing.text
    foreign = await client.get(f"/api/purchases/{foreign_batch}", headers=vet)
    assert foreign.status_code == 404, foreign.text
    cross = await client.get(
        f"/api/purchases/{foreign_batch}",
        headers=vet | {"X-Farm-Id": other_farm["X-Farm-Id"]},
    )
    assert cross.status_code in {403, 404}, cross.text


async def test_vet_purchase_view_does_not_unmask_sale_economics(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    vet, _ = await _worker(client, owner, "VET", "vet-b@farm.in")
    animal = await _animal(
        client,
        owner,
        "NZB-301",
        date_of_birth=(today() - timedelta(days=700)).isoformat(),
        purchase_date=(today() - timedelta(days=300)).isoformat(),
        purchase_price=4500.0,
        seller_name="Kamareddy santha",
    )
    sold = await client.post(
        f"/api/animals/{animal}/status",
        json={"new_status": "SOLD", "sale_price": 9000.0, "buyer_name": "Hyderabad trader"},
        headers=owner,
    )
    assert sold.status_code == 200, sold.text

    resp = await client.get(f"/api/animals/{animal}", headers=vet)
    assert resp.status_code == 200, resp.text
    seen: dict[str, Any] = resp.json()["animal"]
    # purchases.view is procurement: purchase facts are hers now...
    assert seen["purchase_price"] == 4500.0
    assert seen["seller_name"] == "Kamareddy santha"
    # ...but the sale economics stay behind finance.view.
    assert seen["sale_price"] is None
    assert seen["buyer_name"] is None
    finance = await client.get("/api/finance", headers=vet)
    assert finance.status_code == 403
    assert finance.json()["detail"] == "Missing permission: finance.view"


# ---------------------------------------------------------------------------
# The data migration over a realistic multi-farm snapshot
# ---------------------------------------------------------------------------

RoleRow = tuple[str | None, str, list[str], int, bool]  # code, name, perms, revision, tombstoned


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("duties_08_independent_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _snapshot(connection: Connection) -> dict[int, RoleRow]:
    out: dict[int, RoleRow] = {}
    for role_id, code, name, permissions, revision, tombstoned in connection.execute(
        text("SELECT id, code, name, permissions, revision, deleted_at IS NOT NULL FROM roles")
    ):
        decoded = json.loads(permissions) if isinstance(permissions, str) else permissions
        out[int(role_id)] = (code, str(name), list(decoded), int(revision), bool(tombstoned))
    return out


def _role(connection: Connection, farm_id: int, code: str) -> int:
    return int(
        connection.execute(
            text("SELECT id FROM roles WHERE farm_id = :farm AND code = :code"),
            {"farm": farm_id, "code": code},
        ).scalar_one()
    )


def _set(
    connection: Connection,
    role_id: int,
    permissions: list[str],
    *,
    revision: int | None = None,
    name: str | None = None,
    tombstoned: bool = False,
) -> None:
    connection.execute(
        text(
            "UPDATE roles SET permissions = CAST(:permissions AS jsonb), "
            "revision = COALESCE(:revision, revision), name = COALESCE(:name, name), "
            "deleted_at = CASE WHEN :tombstoned THEN timezone('UTC', now()) END "
            "WHERE id = :id"
        ),
        {
            "permissions": json.dumps(permissions),
            "revision": revision,
            "name": name,
            "tombstoned": tombstoned,
            "id": role_id,
        },
    )


def _custom(connection: Connection, farm_id: int, name: str, permissions: list[str]) -> int:
    return int(
        connection.execute(
            text(
                "INSERT INTO roles (farm_id, code, name, permissions) "
                "VALUES (:farm, NULL, :name, CAST(:permissions AS jsonb)) RETURNING id"
            ),
            {"farm": farm_id, "name": name, "permissions": json.dumps(permissions)},
        ).scalar_one()
    )


async def _arranged_farms(client: httpx.AsyncClient) -> dict[str, int]:
    owner = await owner_with_farm(client, farm_name="Old Farm")
    farms = {"old": int(owner["X-Farm-Id"])}
    for label in ("empty", "granted", "tombstoned", "renamed"):
        farms[label] = int((await create_farm(client, owner, f"{label} farm"))["X-Farm-Id"])
    return farms


def _arrange(connection: Connection, farms: dict[str, int]) -> dict[str, int]:
    ids: dict[str, int] = {}
    # A farm seeded by the previous release: every preset at its old bundle.
    for preset in ROLE_PRESETS:
        code = preset["code"]
        rid = _role(connection, farms["old"], code)
        ids[f"old_{code}"] = rid
        old = {"MOVER": OLD_MOVER, "VET": OLD_VET}.get(code, list(preset["permissions"]))
        _set(connection, rid, old)
    # Owner stripped both roles to nothing.
    ids["empty_MOVER"] = _role(connection, farms["empty"], "MOVER")
    ids["empty_VET"] = _role(connection, farms["empty"], "VET")
    _set(connection, ids["empty_MOVER"], [])
    _set(connection, ids["empty_VET"], [])
    # Owner already granted both by hand (in a different order), many edits ago.
    ids["granted_MOVER"] = _role(connection, farms["granted"], "MOVER")
    ids["granted_VET"] = _role(connection, farms["granted"], "VET")
    _set(
        connection,
        ids["granted_MOVER"],
        ["animals.weight", "tasks.complete", "tasks.view", "animals.view"],
        revision=7,
    )
    _set(connection, ids["granted_VET"], ["purchases.view", *OLD_VET], revision=4)
    # Retired preset rows authorize nothing; old bundles stay as they are.
    ids["tombstoned_MOVER"] = _role(connection, farms["tombstoned"], "MOVER")
    ids["tombstoned_VET"] = _role(connection, farms["tombstoned"], "VET")
    _set(connection, ids["tombstoned_MOVER"], OLD_MOVER, tombstoned=True)
    _set(connection, ids["tombstoned_VET"], [], tombstoned=True)
    # The owner renamed the presets and made custom roles that took their
    # old display names: the code, not the name, is the identity.
    ids["renamed_MOVER"] = _role(connection, farms["renamed"], "MOVER")
    ids["renamed_VET"] = _role(connection, farms["renamed"], "VET")
    _set(connection, ids["renamed_MOVER"], OLD_MOVER, revision=3, name="Stock crew")
    _set(connection, ids["renamed_VET"], OLD_VET, name="Pashu vaidyudu")
    ids["lookalike_MOVER"] = _custom(connection, farms["renamed"], "Animal Mover", OLD_MOVER)
    ids["lookalike_VET"] = _custom(connection, farms["renamed"], "Veterinarian", OLD_VET)
    return ids


def _expected(before: dict[int, RoleRow], ids: dict[str, int]) -> dict[int, RoleRow]:
    expected = dict(before)

    def grow(key: str, *added: str) -> None:
        code, name, permissions, revision, tombstoned = before[ids[key]]
        expected[ids[key]] = (code, name, [*permissions, *added], revision + 1, tombstoned)

    grow("old_MOVER", "animals.weight")
    grow("old_VET", "purchases.view")
    grow("empty_MOVER", "animals.view", "animals.weight")
    grow("empty_VET", "purchases.view")
    grow("renamed_MOVER", "animals.weight")
    grow("renamed_VET", "purchases.view")
    return expected


async def test_migration_over_a_realistic_multi_farm_snapshot(
    client: httpx.AsyncClient,
) -> None:
    farms = await _arranged_farms(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            ids = await connection.run_sync(lambda sync: _arrange(sync, farms))
            before = await connection.run_sync(_snapshot)
            expected = _expected(before, ids)

            await connection.run_sync(_run, "upgrade")
            after = await connection.run_sync(_snapshot)
            assert after == expected
            # The renamed presets got their grants under their new names; the
            # custom roles wearing the old names got nothing.
            assert after[ids["renamed_MOVER"]][1] == "Stock crew"
            assert after[ids["lookalike_MOVER"]] == before[ids["lookalike_MOVER"]]
            assert after[ids["lookalike_VET"]] == before[ids["lookalike_VET"]]
            # The upgraded old farm now matches what a new farm is seeded with.
            for preset in ROLE_PRESETS:
                stored = set(after[ids[f"old_{preset['code']}"]][2])
                assert stored == set(preset["permissions"]), preset["code"]

            # Upgrade -> downgrade -> upgrade: the revision moved exactly once
            # and no code was duplicated.
            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_snapshot) == expected
            await connection.run_sync(_run, "upgrade")
            await connection.run_sync(_run, "upgrade")
            final = await connection.run_sync(_snapshot)
            assert final == expected
            for _code, _name, permissions, _revision, _tombstoned in final.values():
                assert len(permissions) == len(set(permissions))
        finally:
            await transaction.rollback()


def _offline_role_updates() -> list[str]:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", f"{PARENT}:{REVISION}", "--sql"],
        cwd=BACKEND_DIR,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return re.findall(r"^UPDATE roles .*?;$", result.stdout, flags=re.MULTILINE | re.DOTALL)


async def test_offline_sql_rendering_matches_the_online_upgrade(
    client: httpx.AsyncClient,
) -> None:
    """A DBA applying the rendered SQL (alembic upgrade --sql) gets exactly
    what the online upgrade does — scoped to live MOVER / VET rows."""
    statements = _offline_role_updates()
    assert len(statements) == 2
    assert all("deleted_at IS NULL" in s for s in statements)
    assert sorted(re.findall(r"code = '([A-Z_]+)'", " ".join(statements))) == ["MOVER", "VET"]
    assert not any(":permission" in s or ":code" in s for s in statements)

    farms = await _arranged_farms(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            ids = await connection.run_sync(lambda sync: _arrange(sync, farms))
            before = await connection.run_sync(_snapshot)
            for statement in statements:
                await connection.exec_driver_sql(statement)
            assert await connection.run_sync(_snapshot) == _expected(before, ids)
            # Re-applying the rendered script is a no-op too.
            for statement in statements:
                await connection.exec_driver_sql(statement)
            assert await connection.run_sync(_snapshot) == _expected(before, ids)
        finally:
            await transaction.rollback()


async def test_upgraded_workers_act_on_their_existing_sessions(
    client: httpx.AsyncClient,
) -> None:
    """Workers logged in before the data revision need no re-login: the grant
    is read from the role row on every request."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    mover, _ = await _worker(client, owner, "MOVER", "mover-old@farm.in")
    vet, _ = await _worker(client, owner, "VET", "vet-old@farm.in")
    animal = await _animal(client, owner, "NZB-401")
    batch = await _batch(client, owner, "Old supplier")

    async with get_engine().begin() as connection:
        for code, permissions in (("MOVER", OLD_MOVER), ("VET", OLD_VET)):
            await connection.execute(
                text(
                    "UPDATE roles SET permissions = CAST(:p AS jsonb) "
                    "WHERE farm_id = :farm AND code = :code"
                ),
                {"p": json.dumps(permissions), "farm": farm_id, "code": code},
            )
    refused = await client.post(
        f"/api/animals/{animal}/weight", json={"weight_kg": 22.0}, headers=mover
    )
    assert refused.status_code == 403
    assert (await client.get(f"/api/purchases/{batch}", headers=vet)).status_code == 403

    async with get_engine().begin() as connection:
        await connection.run_sync(_run, "upgrade")

    weighed = await client.post(
        f"/api/animals/{animal}/weight", json={"weight_kg": 22.0}, headers=mover
    )
    assert weighed.status_code == 201, weighed.text
    opened = await client.get(f"/api/purchases/{batch}", headers=vet)
    assert opened.status_code == 200, opened.text
    assert await _weight_count(animal) == 1


def test_restore_floor_knows_the_new_revision() -> None:
    script = Path(BACKEND_DIR / "scripts" / "restore_floor.sh")
    allowed = subprocess.run(
        ["bash", str(script), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


# ---------------------------------------------------------------------------
# Anti-escalation consequence of the grants
# ---------------------------------------------------------------------------


async def test_delegated_supervisor_without_the_scale_no_longer_outranks_the_mover(
    client: httpx.AsyncClient,
) -> None:
    """The Mover now holds animals.weight, so a delegated team admin who does
    not hold it can no longer administer Mover accounts (api/team.py
    _guard_role_scope): he cannot hand out a grant he lacks. Pins that the
    grant did not come with a weakened ceiling; the owner widens the
    supervisor's role, and the same request then succeeds."""
    owner = await owner_with_farm(client)
    supervisor_permissions = [*OLD_MOVER, "team.manage"]
    created_role = await client.post(
        "/api/team/roles",
        json={"name": "Shed supervisor", "permissions": supervisor_permissions},
        headers=owner,
    )
    assert created_role.status_code == 201, created_role.text
    role = json_object(created_role.json())
    added = await client.post(
        "/api/team/workers",
        json={
            "name": "Supervisor",
            "email": "supervisor@farm.in",
            "password": WORKER_PW,
            "role_id": role["id"],
        },
        headers=owner,
    )
    assert added.status_code == 201, added.text
    supervisor_headers, _ = await provisioned_worker_login(client, "supervisor@farm.in", WORKER_PW)
    supervisor = supervisor_headers | {"X-Farm-Id": owner["X-Farm-Id"]}
    mover_added = await client.post(
        "/api/team/workers",
        json={
            "name": "Mover",
            "email": "mover-sup@farm.in",
            "password": WORKER_PW,
            "role_id": await _role_id(client, owner, "MOVER"),
        },
        headers=owner,
    )
    assert mover_added.status_code == 201, mover_added.text
    mover_membership = json_int(mover_added.json()["id"])

    refused = await client.put(
        f"/api/team/workers/{mover_membership}/status",
        json={"is_active": False},
        headers=supervisor,
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == (
        "You can only manage workers and roles within your own permissions."
    )

    widened = await client.put(
        f"/api/team/roles/{role['id']}",
        json={
            "name": "Shed supervisor",
            "description": "",
            "permissions": [*supervisor_permissions, "animals.weight"],
            "expected_revision": role["revision"],
        },
        headers=owner,
    )
    assert widened.status_code == 200, widened.text
    allowed = await client.put(
        f"/api/team/workers/{mover_membership}/status",
        json={"is_active": False},
        headers=supervisor,
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["is_active"] is False
