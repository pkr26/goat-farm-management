"""The Farm Manager preset without Plan and Money, through the API (ui-bug-01, D6 and A1-A4).

UI decisions 2 and 3 (25 Nov 2026; NIST SP 800-53 AC-5/AC-6, ISO/IEC
27001:2022 A.5.3/A.5.15/A.5.18) took simulation.view (Plan: Planner,
Simulation, Ops Simulation) and finance.view (Money: the ledger and P&L) off
the MANAGER preset. The Manager keeps every daily operation and every duty
routed to him, still records purchases and sales, and still sees what was
paid for stock (purchases.view); only the books and the plans are the
owner's. An existing farm's unedited Manager gets the same through data
revision b5d7f9a1c3e6.
"""

from __future__ import annotations

from uuid import uuid4

import httpx

from app.permissions import (
    PERMISSION_DEPENDENCIES,
    ROLE_PRESETS,
    TASK_CATEGORY_ACTION_PERMISSIONS,
    TASK_CATEGORY_CONTEXT_PERMISSIONS,
    TASK_CATEGORY_ROLE_MAP,
)
from app.utils import today
from tests.conftest import owner_with_farm
from tests.role_change_helpers import (
    MILK_ERA_NOW,
    NEW_MANAGER,
    OLD_DUTIES03,
    OLD_MANAGER,
    OLD_MILK,
    migrate,
    worker,
)
from tests.test_rbac_exhaustive import _app_routes, _placeholders

PRESETS = {preset["code"]: preset for preset in ROLE_PRESETS}
# Every other preset's bundle as the release before ui-bug-01 seeded it.
UNCHANGED_BUNDLES: dict[str, list[str]] = {
    "MOVER": [
        "dashboard.view",
        "animals.view",
        "animals.move",
        "animals.weight",
        "buckets.view",
        "tasks.view",
        "tasks.complete",
    ],
    "VET": [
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
        "purchases.view",
        "tasks.view",
        "tasks.complete",
    ],
    "BUYER": [
        "dashboard.view",
        "animals.view",
        "animals.create",
        "buckets.view",
        "health.view",
        "purchases.view",
        "purchases.manage",
        "tasks.view",
        "tasks.complete",
    ],
    "FEEDER": [
        "dashboard.view",
        "feeding.view",
        "feeding.manage",
        "buckets.view",
        "tasks.view",
        "tasks.complete",
    ],
    "CLEANER": ["dashboard.view", "tasks.view", "tasks.complete"],
    "CLEANER_MANAGER": ["dashboard.view", "tasks.view", "tasks.complete", "tasks.verify"],
    "ACCOUNTANT": [
        "dashboard.view",
        "animals.view",
        "tasks.view",
        "tasks.complete",
        "finance.view",
        "finance.manage",
        "reports.view",
    ],
    "VIEWER": [
        "dashboard.view",
        "animals.view",
        "buckets.view",
        "breeding.view",
        "kidding.view",
        "health.view",
        "purchases.view",
        "feeding.view",
        "tasks.view",
        "finance.view",
        "simulation.view",
        "reports.view",
    ],
}
DAILY_GETS = (
    "/api/dashboard",
    "/api/animals",
    "/api/buckets",
    "/api/breeding",
    "/api/kidding",
    "/api/health/animals",
    "/api/purchases",
    "/api/feeding/plan",
    "/api/feeding/inventory",
    "/api/tasks",
)


# --------------------------------------------------------------------------
# D6: the presets
# --------------------------------------------------------------------------


def test_the_manager_preset_is_the_old_one_without_plan_and_money_in_order() -> None:
    manager = PRESETS["MANAGER"]["permissions"]
    assert manager == NEW_MANAGER
    assert len(manager) == 24 == len(set(manager))
    assert not [code for code in manager if code.startswith(("finance.", "simulation.", "team."))]
    for code in manager:
        needed = PERMISSION_DEPENDENCIES.get(code)
        assert needed is None or needed in manager, (code, needed)


def test_every_duty_routed_to_the_manager_stays_closable() -> None:
    manager = set(PRESETS["MANAGER"]["permissions"])
    routed = sorted(c for c, code in TASK_CATEGORY_ROLE_MAP.items() if code == "MANAGER")
    assert routed == ["BIRTHING_KIT", "BUCK_ROTATION", "FEED_REORDER", "REBREED"]
    for category in routed:
        needs = (
            TASK_CATEGORY_ACTION_PERMISSIONS[category] | TASK_CATEGORY_CONTEXT_PERMISSIONS[category]
        )
        assert needs <= manager, (category, needs - manager)
    assert {"tasks.view", "tasks.complete"} <= manager


def test_no_other_preset_bundle_moved_and_money_and_plan_sit_where_decided() -> None:
    assert set(PRESETS) == {"MANAGER", *UNCHANGED_BUNDLES}
    for code, bundle in UNCHANGED_BUNDLES.items():
        assert PRESETS[code]["permissions"] == bundle, code
    money = {
        c for c, p in PRESETS.items() if any(x.startswith("finance.") for x in p["permissions"])
    }
    assert money == {"ACCOUNTANT", "VIEWER"}
    plan = {c for c, p in PRESETS.items() if "simulation.view" in p["permissions"]}
    assert plan == {"VIEWER"}


# --------------------------------------------------------------------------
# A1-A3: a new farm
# --------------------------------------------------------------------------


def _plan_and_money_routes() -> dict[tuple[str, str], set[str]]:
    routes: dict[tuple[str, str], set[str]] = {}
    for method, path, perm, _farm_scoped in _app_routes():
        if perm:
            routes.setdefault((method, path), set()).add(perm)
    return {
        key: codes
        for key, codes in routes.items()
        if any(code.startswith(("finance.", "simulation.")) for code in codes)
    }


async def _assert_plan_and_money_refused(
    client: httpx.AsyncClient, manager: dict[str, str], held: set[str]
) -> None:
    routes = _plan_and_money_routes()
    assert ("POST", "/api/ops-sim/run") in routes
    assert ("POST", "/api/planner/plan") in routes
    assert ("POST", "/api/simulation/run") in routes
    assert len(routes) >= 25
    failures: list[str] = []
    for (method, path), codes in sorted(routes.items()):
        url = _placeholders(path, manager["X-Farm-Id"])
        body: dict[str, object] | None = {} if method in {"POST", "PUT", "PATCH"} else None
        response = await client.request(method, url, headers=manager, json=body)
        allowed = {f"Missing permission: {code}" for code in codes - held}
        detail = response.json().get("detail") if response.status_code == 403 else None
        if response.status_code != 403 or detail not in allowed:
            failures.append(f"{method} {path} -> {response.status_code} {response.text[:120]}")
    assert failures == []


async def test_a_new_farms_manager_is_refused_plan_and_money_but_keeps_daily_operations(
    client: httpx.AsyncClient,
) -> None:
    """A1."""
    owner = await owner_with_farm(client)
    manager = await worker(client, owner, "MANAGER", "manager@farm.in")
    held = (await client.get("/api/auth/permissions", headers=manager)).json()
    assert held["is_owner"] is False
    assert sorted(held["permissions"]) == sorted(NEW_MANAGER)
    await _assert_plan_and_money_refused(client, manager, set(NEW_MANAGER))
    for url in DAILY_GETS:
        response = await client.get(url, headers=manager)
        assert response.status_code == 200, (url, response.text)
    refused = await client.get("/api/team", headers=manager)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Missing permission: team.manage"


async def test_a_manager_still_books_a_bakrid_sale_but_no_longer_reads_its_price(
    client: httpx.AsyncClient,
) -> None:
    """A2: decision 3 keeps purchase prices visible (purchases.view) and the
    sale is booked for the owner's books."""
    owner = await owner_with_farm(client)
    manager = await worker(client, owner, "MANAGER", "manager@farm.in")
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": "OSM-101",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "purchase_price": 6500,
            "purchase_date": "2025-06-01",
            "historical_import_reason": "Existing-herd test fixture",
        },
        headers=owner | {"Idempotency-Key": f"test-{uuid4()}"},
    )
    assert created.status_code == 201, created.text
    animal_id = created.json()["id"]
    profile = (await client.get(f"/api/animals/{animal_id}", headers=manager)).json()["animal"]
    assert profile["purchase_price"] == 6500

    sold = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": "SOLD", "sale_price": 9200, "buyer_name": "Bakrid trader"},
        headers=manager,
    )
    assert sold.status_code == 200, sold.text
    body = sold.json()
    animal = body.get("animal", body)
    assert animal["status"] == "SOLD"
    assert animal["sale_price"] is None and animal["buyer_name"] is None
    again = (await client.get(f"/api/animals/{animal_id}", headers=manager)).json()["animal"]
    assert again["sale_price"] is None and again["buyer_name"] is None
    assert again["purchase_price"] == 6500
    ledger = (await client.get("/api/finance", headers=owner)).json()["transactions"]
    income = [r for r in ledger if r["related_animal_id"] == animal_id and r["type"] == "INCOME"]
    assert [row["amount"] for row in income] == [9200]
    theirs = (await client.get(f"/api/animals/{animal_id}", headers=owner)).json()["animal"]
    assert (theirs["sale_price"], theirs["buyer_name"], theirs["purchase_price"]) == (
        9200,
        "Bakrid trader",
        6500,
    )


async def test_the_managers_dashboard_withholds_the_insurance_block(
    client: httpx.AsyncClient,
) -> None:
    """A3: withheld, never a false zero (ui-bug-07)."""
    owner = await owner_with_farm(client)
    manager = await worker(client, owner, "MANAGER", "manager@farm.in")
    mine = (await client.get("/api/dashboard", headers=manager)).json()
    assert mine["insurance_expiring"] == []
    assert mine["insurance_expiring_total"] is None
    theirs = (await client.get("/api/dashboard", headers=owner)).json()
    assert theirs["insurance_expiring_total"] == 0


# --------------------------------------------------------------------------
# A4: an existing farm after the data revision
# --------------------------------------------------------------------------


async def test_a_trimmed_existing_manager_is_refused_plan_and_money_and_still_buys_stock(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "manager@farm.in")
    await migrate({farm_id: (OLD_MANAGER, OLD_DUTIES03)})
    held = (await client.get("/api/auth/permissions", headers=manager)).json()["permissions"]
    assert sorted(held) == sorted(NEW_MANAGER)
    await _assert_plan_and_money_refused(client, manager, set(NEW_MANAGER))

    batch = await client.post(
        "/api/purchases/new",
        json={
            "date": today().isoformat(),
            "supplier": "Kurnool Traders",
            "count": 2,
            "avg_age_months": 7,
            "avg_weight_kg": 15.0,
            "total_price": 18000.0,
            "notes": "",
            "create_animals": True,
        },
        headers=manager,
    )
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]
    detail = await client.get(f"/api/purchases/{batch_id}", headers=manager)
    assert detail.status_code == 200, detail.text
    # What was paid stays visible through purchases.view (decision 3).
    assert detail.json()["batch"]["total_price"] == 18000.0
    prices = [animal.get("purchase_price") for animal in detail.json()["animals"]]
    assert len(prices) == 2 and all(price is not None for price in prices), prices


async def test_a_trimmed_milk_era_manager_is_refused_plan_and_money_too(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "milk-manager@farm.in")
    await migrate({farm_id: (MILK_ERA_NOW, OLD_MILK)})
    await _assert_plan_and_money_refused(client, manager, set(NEW_MANAGER))
    for url in DAILY_GETS:
        assert (await client.get(url, headers=manager)).status_code == 200, url
