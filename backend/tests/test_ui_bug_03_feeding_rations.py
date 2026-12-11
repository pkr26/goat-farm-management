"""ui-bug-03: feeding.rations is split off feeding.manage, and a feed price
needs finance.manage (UI-019, UI-063).

UI-019: POST /api/feeding/settings and DELETE /api/feeding/settings/{bucket}
were guarded by feeding.manage. The FEEDER preset holds it, so every crew
login could fix (or reset) feeding-02's per-pen daily ration for every adult
in a pen. Ration setting now needs its own permission, feeding.rations, held
by the MANAGER preset and, implicitly, the owner; the FEEDER never gets it.

UI-063: POST /api/feeding/inventory/{item_id}/add accepted price_per_kg under
feeding.manage alone, and a priced receipt books a FEED expense. A Feeder with
no money permission created ledger rows. Receiving stock stays a crew job;
putting a price on it (and so booking the payable) now needs finance.manage
(ISO/IEC 27001:2022 A.5.3, segregation of duties; OWASP ASVS 5.0 8.2.1).

Revision 424858f3be22 grants feeding.rations to every live MANAGER role that
could set rations before (it holds feeding.manage and feeding.view), never to
a FEEDER, and reports the other roles holding feeding.manage for the owner's
review without granting them anything.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import asyncpg
import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, func, select, text

from app.db import get_engine, get_sessionmaker
from app.models import BucketFeedSetting, FeedInventory, Transaction
from app.permissions import (
    PERMISSION_DEPENDENCIES,
    PERMISSION_GROUPS,
    PERMISSIONS,
    ROLE_PRESETS,
)
from tests.conftest import (
    BACKEND_DIR,
    TEST_DIRECT_URL,
    create_farm,
    owner_with_farm,
    provisioned_worker_login,
)
from tests.test_feeding_extended import WORKER_PW, make_animal, worker_headers

FEED_PRICE_NEEDS_FINANCE = "Only someone who records money can enter a feed price"
SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)

MIGRATION_FILE = "424858f3be22_feeding_rations_permission.py"
RATIONS_LABEL = (
    "Set pen daily rations and feed-stock alert levels; with Record dispensing, "
    "correct any feeding entry"
)
REVISION = "424858f3be22"
PARENT = "7c3a5e9b1d24"


def _presets() -> dict[str, set[str]]:
    return {preset["code"]: set(preset["permissions"]) for preset in ROLE_PRESETS}


# ---------------------------------------------------------------------------
# The catalog
# ---------------------------------------------------------------------------
def test_feeding_rations_is_a_catalog_permission_of_its_own() -> None:
    labels = dict(PERMISSIONS)
    # ui-bug-04: the same holder corrects any feeding entry, and the role
    # editor says so.
    # feed-reorder-fu-01: the label names alert levels and the void's real rule.
    assert labels["feeding.rations"] == RATIONS_LABEL
    # The crew's permission no longer claims to "add stock": it receives it,
    # and the price belongs to whoever records money.
    assert labels["feeding.manage"] == "Record dispensing, mix batches, receive stock"
    assert dict(PERMISSION_GROUPS)["Feeding"] == [
        "feeding.view",
        "feeding.manage",
        "feeding.rations",
    ]
    assert PERMISSION_DEPENDENCIES["feeding.rations"] == "feeding.view"


def test_the_manager_preset_sets_rations_and_the_feeder_never_does() -> None:
    presets = _presets()
    assert "feeding.rations" in presets["MANAGER"]
    assert "feeding.rations" not in presets["FEEDER"]
    # Only the manager's preset carries it; the owner holds it implicitly.
    assert {code for code, perms in presets.items() if "feeding.rations" in perms} == {"MANAGER"}
    # The Feeder still records what was fed, mixes and receives stock, but
    # does not book money.
    assert {"feeding.view", "feeding.manage"} <= presets["FEEDER"]
    assert "finance.manage" not in presets["FEEDER"]


# ---------------------------------------------------------------------------
# A. Rations: POST / DELETE /api/feeding/settings need feeding.rations
# ---------------------------------------------------------------------------
async def _save(client: httpx.AsyncClient, headers: dict[str, str], kg: float) -> httpx.Response:
    return await client.post(
        "/api/feeding/settings",
        json={"bucket": "RESTING", "daily_kg_per_head": kg},
        headers=headers,
    )


async def _setting_kg(farm_id: int) -> float | None:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(BucketFeedSetting.daily_kg_per_head).where(
                    BucketFeedSetting.farm_id == farm_id, BucketFeedSetting.bucket == "RESTING"
                )
            )
        ).scalar_one_or_none()


async def _history_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    text("SELECT count(*) FROM bucket_feed_setting_history WHERE farm_id = :f"),
                    {"f": farm_id},
                )
            ).scalar_one()
        )


async def test_a_feeder_cannot_fix_or_reset_a_pen_ration(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "R-1", bucket="RESTING")
    assert (await _save(client, owner, 1.6)).status_code == 204
    feeder = await worker_headers(client, owner, "FEEDER", "rations-feeder@farm.in")

    saved = await _save(client, feeder, 3.0)
    assert saved.status_code == 403, saved.text
    assert saved.json()["detail"] == "Missing permission: feeding.rations"
    assert saved.json()["code"] == "PERMISSION_DENIED"
    reset = await client.delete("/api/feeding/settings/RESTING", headers=feeder)
    assert reset.status_code == 403, reset.text
    assert reset.json()["detail"] == "Missing permission: feeding.rations"

    # Nothing changed: the owner's ration stands and no history row was added.
    assert await _setting_kg(farm_id) == 1.6
    assert await _history_count(farm_id) == 1

    # The Feeder still reads the plan, its fixed-ration badge included.
    plan = await client.get("/api/feeding/plan", headers=feeder)
    assert plan.status_code == 200, plan.text
    line = plan.json()["lines"][0]
    assert (line["setting_source"], line["setting_kg_per_head"]) == ("override", 1.6)


async def test_the_manager_and_the_owner_set_and_reset_rations(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker_headers(client, owner, "MANAGER", "rations-manager@farm.in")

    assert (await _save(client, manager, 1.8)).status_code == 204
    assert await _setting_kg(farm_id) == 1.8
    assert (
        await client.delete("/api/feeding/settings/RESTING", headers=manager)
    ).status_code == 204
    assert await _setting_kg(farm_id) is None

    assert (await _save(client, owner, 2.0)).status_code == 204
    assert (await client.delete("/api/feeding/settings/RESTING", headers=owner)).status_code == 204
    assert await _history_count(farm_id) == 4


async def _custom_worker(
    client: httpx.AsyncClient, owner: dict[str, str], name: str, permissions: list[str]
) -> dict[str, str]:
    role = await client.post(
        "/api/team/roles", json={"name": name, "permissions": permissions}, headers=owner
    )
    assert role.status_code == 201, role.text
    email = f"{name.lower().replace(' ', '-')}@farm.in"
    created = await client.post(
        "/api/team/workers",
        json={"name": name, "email": email, "password": WORKER_PW, "role_id": role.json()["id"]},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    auth, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return auth | {"X-Farm-Id": owner["X-Farm-Id"]}


async def test_feeding_rations_alone_sets_rations_without_crew_rights(
    client: httpx.AsyncClient,
) -> None:
    """The split is real both ways: rations without feeding.manage still set
    rations, and cannot dispense."""
    owner = await owner_with_farm(client)
    planner = await _custom_worker(
        client, owner, "Ration planner", ["feeding.view", "feeding.rations"]
    )
    assert (await _save(client, planner, 1.7)).status_code == 204
    dispensed = await client.post(
        "/api/feeding/dispense",
        json={"bucket": "RESTING", "shift": "MORNING", "recipe_code": "DRY_ROUGHAGE", "qty_kg": 1},
        headers=planner,
    )
    assert dispensed.status_code == 403, dispensed.text
    assert dispensed.json()["detail"] == "Missing permission: feeding.manage"


async def test_the_role_editor_requires_the_feeding_view_for_rations(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    refused = await client.post(
        "/api/team/roles",
        json={"name": "Rations only", "permissions": ["feeding.rations"]},
        headers=owner,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "Permission 'feeding.rations' requires 'feeding.view'."
    team = (await client.get("/api/team", headers=owner)).json()
    assert team["permission_labels"]["feeding.rations"] == RATIONS_LABEL
    feeding_group = next(g for g in team["permission_groups"] if g["group"] == "Feeding")
    assert feeding_group["codes"] == ["feeding.view", "feeding.manage", "feeding.rations"]


async def test_the_owner_permission_set_lists_feeding_rations(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    feeder = await worker_headers(client, owner, "FEEDER", "perm-feeder@farm.in")
    owner_perms = (await client.get("/api/auth/permissions", headers=owner)).json()
    feeder_perms = (await client.get("/api/auth/permissions", headers=feeder)).json()
    assert "feeding.rations" in owner_perms["permissions"]
    assert "feeding.rations" not in feeder_perms["permissions"]


# ---------------------------------------------------------------------------
# B. A feed price needs finance.manage
# ---------------------------------------------------------------------------
async def _maize(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.get("/api/feeding/inventory", headers=headers)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()
    return next(item for item in items if item["ingredient"] == "Crushed maize")


async def _ledger(farm_id: int) -> tuple[int, float | None, float]:
    """(transaction rows, Crushed maize last price, its qty on hand)."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(func.count(Transaction.id)).where(Transaction.farm_id == farm_id)
            )
        ).scalar_one()
        item = (
            await db.execute(
                select(FeedInventory).where(
                    FeedInventory.farm_id == farm_id, FeedInventory.ingredient == "Crushed maize"
                )
            )
        ).scalar_one()
        price = item.last_purchase_price_per_kg
        return int(rows), None if price is None else float(price), float(item.qty_on_hand)


async def _restock(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    item_id: int,
    payload: dict[str, object],
    key: str | None = None,
) -> httpx.Response:
    extra = {"Idempotency-Key": key} if key is not None else {}
    return await client.post(
        f"/api/feeding/inventory/{item_id}/add", json=payload, headers=headers | extra
    )


@pytest.mark.parametrize("price", [24.5, 0.0])
async def test_a_feeder_cannot_put_a_price_on_a_delivery(
    client: httpx.AsyncClient, price: float
) -> None:
    """Explicit ₹0 is a real price too (it books a ₹0 expense and zeroes the
    last price), so it is refused like any other."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "price-feeder@farm.in")
    maize = await _maize(client, owner)
    before = await _ledger(farm_id)

    refused = await _restock(client, feeder, maize["id"], {"qty_kg": 50, "price_per_kg": price})
    assert refused.status_code == 403, refused.text
    assert refused.json() == {"detail": FEED_PRICE_NEEDS_FINANCE, "code": "PERMISSION_DENIED"}
    # No stock change, no ledger row, no price change.
    assert await _ledger(farm_id) == before


async def test_a_feeder_still_receives_unpriced_stock(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "receive-feeder@farm.in")
    maize = await _maize(client, owner)
    rows, price, qty = await _ledger(farm_id)

    payloads: list[dict[str, object]] = [{"qty_kg": 50}, {"qty_kg": 25, "price_per_kg": None}]
    for payload in payloads:
        received = await _restock(client, feeder, maize["id"], payload)
        assert received.status_code == 200, received.text
    assert await _ledger(farm_id) == (rows, price, qty + 75)


async def test_a_refused_price_does_not_burn_the_idempotency_key(
    client: httpx.AsyncClient,
) -> None:
    """The refusal comes before the key is claimed, so the crew can resend the
    same delivery without the price under the same key."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "key-feeder@farm.in")
    maize = await _maize(client, owner)
    rows, price, qty = await _ledger(farm_id)
    key = "ui-bug-03-delivery-1"

    refused = await _restock(client, feeder, maize["id"], {"qty_kg": 40, "price_per_kg": 20}, key)
    assert refused.status_code == 403, refused.text
    resent = await _restock(client, feeder, maize["id"], {"qty_kg": 40}, key)
    assert resent.status_code == 200, resent.text
    assert await _ledger(farm_id) == (rows, price, qty + 40)


async def test_the_manager_without_money_rights_cannot_price_a_delivery(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker_headers(client, owner, "MANAGER", "price-manager@farm.in")
    maize = await _maize(client, owner)
    before = await _ledger(farm_id)
    refused = await _restock(client, manager, maize["id"], {"qty_kg": 10, "price_per_kg": 30})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == FEED_PRICE_NEEDS_FINANCE
    assert await _ledger(farm_id) == before


async def test_the_owner_and_a_money_recorder_book_the_expense(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    maize = await _maize(client, owner)
    rows, _price, qty = await _ledger(farm_id)

    priced = await _restock(client, owner, maize["id"], {"qty_kg": 100, "price_per_kg": 22.5})
    assert priced.status_code == 200, priced.text
    assert await _ledger(farm_id) == (rows + 1, 22.5, qty + 100)

    store_keeper = await _custom_worker(
        client,
        owner,
        "Store keeper",
        ["feeding.view", "feeding.manage", "finance.view", "finance.manage"],
    )
    priced = await _restock(client, store_keeper, maize["id"], {"qty_kg": 10, "price_per_kg": 25})
    assert priced.status_code == 200, priced.text
    assert await _ledger(farm_id) == (rows + 2, 25.0, qty + 110)
    finance = await client.get("/api/finance", headers=owner)
    feed = [t for t in finance.json()["transactions"] if t["category"] == "FEED"]
    assert sorted(t["amount"] for t in feed) == [250.0, 2250.0]


def test_the_refusal_sentence_is_pinned_byte_exact_for_the_telugu_crew() -> None:
    """The client localizes the 403 by its exact English detail; without the
    pin a Telugu worker would read only the generic permission sentence."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    from app.api.feeding import FEED_PRICE_NEEDS_FINANCE_DETAIL

    assert FEED_PRICE_NEEDS_FINANCE_DETAIL == FEED_PRICE_NEEDS_FINANCE
    assert json.dumps(FEED_PRICE_NEEDS_FINANCE) in SERVER_ERROR_PHRASES_TS.read_text("utf-8")


# ---------------------------------------------------------------------------
# C. The data revision
# ---------------------------------------------------------------------------
RoleRow = tuple[str | None, list[str], int, bool]  # code, permissions, revision, tombstoned

# The Farm Manager bundle every farm seeded before this release holds.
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
    "tasks.view",
    "tasks.create",
    "tasks.complete",
    "tasks.verify",
    "finance.view",
    "simulation.view",
    "reports.view",
]
OLD_FEEDER = [
    "dashboard.view",
    "feeding.view",
    "feeding.manage",
    "buckets.view",
    "tasks.view",
    "tasks.complete",
]


def _load_migration() -> ModuleType:
    path = Path(__file__).parents[1] / "alembic/versions" / MIGRATION_FILE
    spec = spec_from_file_location("feeding_rations_permission", path)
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


def _add_custom_role(
    connection: Connection, farm_id: int, name: str, permissions: list[str]
) -> int:
    return int(
        connection.execute(
            text(
                "INSERT INTO roles (farm_id, code, name, permissions) "
                "VALUES (:farm, NULL, :name, CAST(:permissions AS jsonb)) RETURNING id"
            ),
            {"farm": farm_id, "name": name, "permissions": json.dumps(permissions)},
        ).scalar_one()
    )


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


def test_the_migration_chains_onto_the_routed_duty_revision() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    assert migration.GRANT == "feeding.rations"
    assert migration.PRESET == "MANAGER"


async def test_the_grant_reaches_live_managers_who_set_rations_and_never_a_feeder(
    client: httpx.AsyncClient, migration_log: _Records
) -> None:
    owner = await owner_with_farm(client, farm_name="Default Farm")
    default_farm = int(owner["X-Farm-Id"])
    customised_farm = int((await create_farm(client, owner, "Customised Farm"))["X-Farm-Id"])
    stripped_farm = int((await create_farm(client, owner, "Stripped Farm"))["X-Farm-Id"])
    tombstoned_farm = int((await create_farm(client, owner, "Tombstoned Farm"))["X-Farm-Id"])
    fresh_farm = int((await create_farm(client, owner, "Fresh Farm"))["X-Farm-Id"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    f"{label}_{code}": _role_id(sync, farm, code)
                    for label, farm in (
                        ("default", default_farm),
                        ("customised", customised_farm),
                        ("stripped", stripped_farm),
                        ("tombstoned", tombstoned_farm),
                        ("fresh", fresh_farm),
                    )
                    for code in ("MANAGER", "FEEDER", "VIEWER")
                }
                for label in ("default", "customised", "stripped", "tombstoned"):
                    _set_role(sync, ids[f"{label}_FEEDER"], OLD_FEEDER)
                # A farm seeded before this release.
                _set_role(sync, ids["default_MANAGER"], OLD_MANAGER)
                # An owner-edited Manager who still runs feeding.
                _set_role(
                    sync,
                    ids["customised_MANAGER"],
                    [code for code in OLD_MANAGER if code not in {"finance.view", "health.manage"}],
                )
                # A Manager the owner took off feeding work: he could not set
                # rations before, so he gains nothing.
                _set_role(
                    sync,
                    ids["stripped_MANAGER"],
                    [code for code in OLD_MANAGER if code != "feeding.manage"],
                )
                _set_role(sync, ids["tombstoned_MANAGER"], OLD_MANAGER, tombstoned=True)
                # The owner gave the read-only Auditor preset crew feeding.
                _set_role(
                    sync,
                    ids["customised_VIEWER"],
                    ["dashboard.view", "feeding.view", "feeding.manage"],
                )
                ids["custom_feeding"] = _add_custom_role(
                    sync, default_farm, "Night feeder (custom)", OLD_FEEDER
                )
                ids["custom_manager_like"] = _add_custom_role(
                    sync, default_farm, "Deputy (custom)", OLD_MANAGER
                )
                ids["custom_other"] = _add_custom_role(
                    sync, default_farm, "Gate keeper", ["dashboard.view", "feeding.view"]
                )
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_roles)

            await connection.run_sync(_migration, "upgrade")
            after = await connection.run_sync(_roles)

            def grown(key: str) -> None:
                code, permissions, revision, tombstoned = before[ids[key]]
                assert after[ids[key]] == (
                    code,
                    [*permissions, "feeding.rations"],
                    revision + 1,
                    tombstoned,
                ), key

            grown("default_MANAGER")
            grown("customised_MANAGER")
            changed = {ids["default_MANAGER"], ids["customised_MANAGER"]}
            # Every other row, every FEEDER included, is untouched. The fresh
            # farm's Manager was seeded with the grant already.
            assert {k: v for k, v in after.items() if k not in changed} == {
                k: v for k, v in before.items() if k not in changed
            }
            assert "feeding.rations" in after[ids["fresh_MANAGER"]][1]
            for _code, permissions, _revision, _tombstoned in after.values():
                assert len(permissions) == len(set(permissions))
            feeders = [row for row in after.values() if row[0] == "FEEDER"]
            assert feeders and all("feeding.rations" not in row[1] for row in feeders)

            # The roles that lost ration setting are reported, not granted.
            report = "\n".join(migration_log.messages)
            assert "granted feeding.rations to 2 live MANAGER role(s)" in report
            for key, name in (
                ("custom_feeding", "Night feeder (custom)"),
                ("custom_manager_like", "Deputy (custom)"),
                ("customised_VIEWER", "Auditor (read-only)"),
                ("stripped_MANAGER", None),
            ):
                if name is None:
                    # Holds no feeding.manage: it never set rations.
                    assert f"role id={ids[key]} " not in report, key
                else:
                    assert f"role id={ids[key]} " in report, key
                    assert repr(name) in report, key
            assert f"role id={ids['custom_other']} " not in report
            assert f"role id={ids['default_FEEDER']} " not in report
            assert f"role id={ids['tombstoned_MANAGER']} " not in report

            # A rerun is a no-op: no duplicate code, no second revision bump.
            migration_log.messages.clear()
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_roles) == after
            assert "granted feeding.rations to 0 live MANAGER role(s)" in "\n".join(
                migration_log.messages
            )

            # The downgrade takes the code from the rows the upgrade gives it
            # back to (live Managers with crew feeding work: here every
            # holder; feed-reorder-fu-01 keeps it on the others), and each
            # changed revision moves on once more so a role form opened in
            # between is refused, not replayed.
            await connection.run_sync(_migration, "downgrade")
            downgraded = await connection.run_sync(_roles)
            carriers = {k for k, v in after.items() if "feeding.rations" in v[1]}
            assert carriers >= changed | {ids["fresh_MANAGER"]}
            for role_id, (code, permissions, revision, tombstoned) in after.items():
                if role_id in carriers:
                    assert downgraded[role_id] == (
                        code,
                        [p for p in permissions if p != "feeding.rations"],
                        revision + 1,
                        tombstoned,
                    ), role_id
                else:
                    assert downgraded[role_id] == after[role_id], role_id
            for role_id in changed:
                assert downgraded[role_id][1] == before[role_id][1]

            # And the upgrade applies again after a rollback.
            await connection.run_sync(_migration, "upgrade")
            again = await connection.run_sync(_roles)
            for role_id in changed:
                assert again[role_id][1] == after[role_id][1]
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


async def _stale_roles(farm_id: int) -> list[dict[str, Any]]:
    """The farm's live roles as GET /api/team listed them, read by direct SQL.

    Below a4c6e8f0b2d5 the current API needs role_preset_changes; production
    repins the previous image before a downgrade (docs/deployment.md), so a
    test that downgrades reads the role form it would have had straight from
    the table. Permissions are rendered as _role_out does: catalog codes in
    PERMISSION_GROUPS order.
    """
    rows = await _direct(
        "SELECT id, code, name, description, permissions::text AS p, revision FROM roles "
        "WHERE farm_id = $1 AND deleted_at IS NULL ORDER BY id",
        farm_id,
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        stored = set(json.loads(row["p"]))
        out.append(
            {
                "id": row["id"],
                "code": row["code"],
                "name": row["name"],
                "description": row["description"],
                "permissions": [
                    code for _group, codes in PERMISSION_GROUPS for code in codes if code in stored
                ],
                "revision": row["revision"],
            }
        )
    return out


async def test_an_existing_farm_manager_keeps_setting_rations_after_the_upgrade(
    client: httpx.AsyncClient,
) -> None:
    """Through Alembic itself, on a farm seeded before this release: the
    provisioned Manager is refused ration setting by the new guard until the
    upgrade grants it; the Feeder stays refused; the owner's role form opened
    before the upgrade gets a 409 instead of writing the old bundle back."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker_headers(client, owner, "MANAGER", "upgrade-manager@farm.in")
    feeder = await worker_headers(client, owner, "FEEDER", "upgrade-feeder@farm.in")

    await get_engine().dispose()
    try:
        await _alembic("downgrade", PARENT)
        stored = await _direct(
            "SELECT permissions::text AS p FROM roles WHERE farm_id = $1 AND code = 'MANAGER'",
            farm_id,
        )
        assert "feeding.rations" not in json.loads(stored[0]["p"])
        # Below a4c6e8f0b2d5 the current API needs role_preset_changes;
        # production repins the previous image before a downgrade
        # (docs/deployment.md).
        stale_manager = next(
            role for role in await _stale_roles(farm_id) if role["code"] == "MANAGER"
        )
        refused = await _save(client, manager, 1.5)
        assert refused.status_code == 403, refused.text
        await get_engine().dispose()

        await _alembic("upgrade", "head")
        version = await _direct("SELECT version_num FROM alembic_version")
        heads = ScriptDirectory(str(BACKEND_DIR / "alembic")).get_heads()
        assert [row["version_num"] for row in version] == heads

        assert (await _save(client, manager, 1.5)).status_code == 204
        assert (await _save(client, feeder, 1.4)).status_code == 403
        assert await _setting_kg(farm_id) == 1.5

        stale_save = await client.put(
            f"/api/team/roles/{stale_manager['id']}",
            json={
                "name": stale_manager["name"],
                "description": stale_manager["description"] or "",
                "permissions": stale_manager["permissions"],
                "expected_revision": stale_manager["revision"],
            },
            headers=owner,
        )
        assert stale_save.status_code == 409, stale_save.text
    finally:
        await get_engine().dispose()
        await _alembic("upgrade", "head")
        await get_engine().dispose()


def test_restore_floor_knows_the_new_revision() -> None:
    script = Path(BACKEND_DIR / "scripts" / "restore_floor.sh")
    allowed = subprocess.run(
        ["bash", str(script), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr
