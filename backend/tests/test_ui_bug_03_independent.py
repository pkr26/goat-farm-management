"""ui-bug-03, independent tester: pen rations need feeding.rations and a feed
price needs finance.manage (UI-019, UI-063).

These cases aim at what the implementer's own file does not pin:

* the guard follows the permission, not the role code: every preset that
  lacks feeding.rations is refused, a custom crew role holding feeding.manage
  is refused, the owner can grant the right to a Feeder deliberately, and can
  take it away from the Farm Manager;
* a refusal never reveals or changes a setting (DELETE on a bucket with no
  fixed ration is still 403, not 404), and nothing crosses farms;
* the price gate holds for the tablet (PIN) login the crew really uses, for a
  replayed Idempotency-Key after money rights were revoked, and for a key
  first used for an unpriced delivery; receiving still needs feeding.manage,
  so the Accountant cannot add stock at all;
* the Team page's dependency mirror matches the server's;
* the data revision on several farms and tenants, rows already granted,
  owner-edited Feeders holding money rights, tombstoned and custom roles, a
  rerun, the downgrade and the re-upgrade; and its offline (--sql) rendering.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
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
from app.models import BucketFeedSetting, FeedInventory, Transaction
from app.permissions import PERMISSION_DEPENDENCIES, ROLE_PRESETS
from app.ratelimit import auth_limiter

from .conftest import BACKEND_DIR, create_farm, owner_with_farm, provisioned_worker_login
from .test_feeding_extended import WORKER_PW, make_animal, role_id, worker_headers

PRICE_REFUSED = "Only someone who records money can enter a feed price"
RATIONS_REFUSED = "Missing permission: feeding.rations"
MIGRATION_FILE = "424858f3be22_feeding_rations_permission.py"
REVISION = "424858f3be22"
PARENT = "7c3a5e9b1d24"
TEAM_PAGE_TSX = (
    Path(__file__).resolve().parents[2] / "frontend" / "src" / "app" / "(app)" / "team" / "page.tsx"
)

PRESETS: dict[str, list[str]] = {preset["code"]: preset["permissions"] for preset in ROLE_PRESETS}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _save(
    client: httpx.AsyncClient, headers: dict[str, str], bucket: str, kg: float
) -> httpx.Response:
    return await client.post(
        "/api/feeding/settings",
        json={"bucket": bucket, "daily_kg_per_head": kg},
        headers=headers,
    )


async def _reset(client: httpx.AsyncClient, headers: dict[str, str], bucket: str) -> httpx.Response:
    return await client.delete(f"/api/feeding/settings/{bucket}", headers=headers)


async def _settings(farm_id: int) -> dict[str, tuple[float, int | None]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(
                    BucketFeedSetting.bucket,
                    BucketFeedSetting.daily_kg_per_head,
                    BucketFeedSetting.updated_by_id,
                ).where(BucketFeedSetting.farm_id == farm_id)
            )
        ).all()
    return {bucket: (float(kg), by) for bucket, kg, by in rows if kg is not None}


async def _history(farm_id: int) -> list[tuple[str, str, int | None]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT bucket, reason, changed_by_id FROM bucket_feed_setting_history "
                    "WHERE farm_id = :f ORDER BY id"
                ),
                {"f": farm_id},
            )
        ).all()
    return [(str(bucket), str(reason), by) for bucket, reason, by in rows]


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return int(me.json()["id"])


async def _team_role(client: httpx.AsyncClient, owner: dict[str, str], code: str) -> dict[str, Any]:
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    role: dict[str, Any] = next(r for r in team.json()["roles"] if r["code"] == code)
    return role


async def _put_role(
    client: httpx.AsyncClient, owner: dict[str, str], role: dict[str, Any], permissions: list[str]
) -> httpx.Response:
    return await client.put(
        f"/api/team/roles/{role['id']}",
        json={
            "name": role["name"],
            "description": role["description"] or "",
            "permissions": permissions,
            "expected_revision": role["revision"],
        },
        headers=owner,
    )


async def _custom_worker(
    client: httpx.AsyncClient, owner: dict[str, str], name: str, permissions: list[str]
) -> tuple[dict[str, str], int]:
    role = await client.post(
        "/api/team/roles", json={"name": name, "permissions": permissions}, headers=owner
    )
    assert role.status_code == 201, role.text
    email = f"{re.sub(r'[^a-z0-9]+', '-', name.lower())}@farm.in"
    created = await client.post(
        "/api/team/workers",
        json={"name": name, "email": email, "password": WORKER_PW, "role_id": role.json()["id"]},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    auth, _user = await provisioned_worker_login(client, email, WORKER_PW)
    return auth | {"X-Farm-Id": owner["X-Farm-Id"]}, int(role.json()["id"])


async def _item(client: httpx.AsyncClient, owner: dict[str, str], ingredient: str) -> int:
    response = await client.get("/api/feeding/inventory", headers=owner)
    assert response.status_code == 200, response.text
    return int(next(i["id"] for i in response.json() if i["ingredient"] == ingredient))


async def _stock(farm_id: int, item_id: int) -> tuple[float, float | None, int]:
    """(qty on hand, last price, FEED transactions on the farm)."""
    async with get_sessionmaker()() as db:
        item = (
            await db.execute(
                select(FeedInventory).where(
                    FeedInventory.id == item_id, FeedInventory.farm_id == farm_id
                )
            )
        ).scalar_one()
        feed = (
            await db.execute(
                select(func.count(Transaction.id)).where(
                    Transaction.farm_id == farm_id, Transaction.category == "FEED"
                )
            )
        ).scalar_one()
    price = item.last_purchase_price_per_kg
    return float(item.qty_on_hand), None if price is None else float(price), int(feed)


async def _feed_rows(farm_id: int) -> list[tuple[float, int | None, int | None]]:
    """(amount, created_by_id, feed_inventory_id) of every FEED transaction."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Transaction.amount, Transaction.created_by_id, Transaction.feed_inventory_id)
                .where(Transaction.farm_id == farm_id, Transaction.category == "FEED")
                .order_by(Transaction.id)
            )
        ).all()
    return [(float(amount), by, item) for amount, by, item in rows]


async def _restock(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    item_id: int,
    payload: Mapping[str, object],
    key: str | None = None,
) -> httpx.Response:
    extra = {"Idempotency-Key": key} if key is not None else {}
    return await client.post(
        f"/api/feeding/inventory/{item_id}/add", json=payload, headers=headers | extra
    )


# ---------------------------------------------------------------------------
# A. Rations follow the permission, not the role code
# ---------------------------------------------------------------------------
NO_RATION_PRESETS = sorted(
    code for code, permissions in PRESETS.items() if "feeding.rations" not in permissions
)


def test_only_the_manager_preset_carries_rations_and_only_the_accountant_prices() -> None:
    assert sorted(set(PRESETS) - {"MANAGER"}) == NO_RATION_PRESETS
    pricers = {code for code, perms in PRESETS.items() if "finance.manage" in perms}
    assert pricers == {"ACCOUNTANT"}
    # The crew presets that receive stock never price it.
    receivers = {code for code, perms in PRESETS.items() if "feeding.manage" in perms}
    assert receivers == {"MANAGER", "FEEDER"}
    assert not receivers & pricers


@pytest.mark.parametrize("code", NO_RATION_PRESETS)
async def test_every_preset_without_rations_is_refused_both_ways(
    client: httpx.AsyncClient, code: str
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "IR-1", bucket="RESTING")
    assert (await _save(client, owner, "RESTING", 1.6)).status_code == 204
    before = (await _settings(farm_id), await _history(farm_id))
    worker = await worker_headers(client, owner, code, f"ir-{code.lower()}@farm.in")

    saved = await _save(client, worker, "RESTING", 2.4)
    assert saved.status_code == 403, saved.text
    assert saved.json() == {"detail": RATIONS_REFUSED, "code": "PERMISSION_DENIED"}
    reset = await _reset(client, worker, "RESTING")
    assert reset.status_code == 403, reset.text
    assert reset.json()["detail"] == RATIONS_REFUSED
    assert (await _settings(farm_id), await _history(farm_id)) == before


async def test_a_custom_crew_role_cannot_set_rations_or_probe_which_pens_are_fixed(
    client: httpx.AsyncClient,
) -> None:
    """Not just the FEEDER preset: any feeding.manage-only role is refused,
    and a reset of a pen with no fixed ration answers 403 like one with a
    ration, so the refusal does not reveal which pens the farm fixed."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    assert (await _save(client, owner, "BREEDING", 1.5)).status_code == 204
    crew, _role = await _custom_worker(
        client, owner, "Night crew", ["feeding.view", "feeding.manage", "tasks.view"]
    )
    before = (await _settings(farm_id), await _history(farm_id))

    for bucket in ("BREEDING", "MALE_KIDS", "PREGNANCY_LATE", "QUARANTINE"):
        saved = await _save(client, crew, bucket, 1.0)
        assert saved.status_code == 403, (bucket, saved.text)
        assert saved.json()["detail"] == RATIONS_REFUSED
    fixed = await _reset(client, crew, "BREEDING")
    unfixed = await _reset(client, crew, "RESTING")
    assert (fixed.status_code, unfixed.status_code) == (403, 403)
    assert (
        fixed.json() == unfixed.json() == {"detail": RATIONS_REFUSED, "code": "PERMISSION_DENIED"}
    )
    assert (await _settings(farm_id), await _history(farm_id)) == before
    # The owner still gets the real 404 for a pen with no fixed ration.
    assert (await _reset(client, owner, "RESTING")).status_code == 404


async def test_the_owner_decides_who_sets_rations(client: httpx.AsyncClient) -> None:
    """Granting feeding.rations to the Feeder role lets the feeder set and
    reset (attributed to him); taking it off the Farm Manager refuses him.
    The guard reads the live role, so no new login is needed either way."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "od-feeder@farm.in")
    manager = await worker_headers(client, owner, "MANAGER", "od-manager@farm.in")
    feeder_id = await _user_id(client, feeder)
    assert (await _save(client, feeder, "RESTING", 1.7)).status_code == 403

    feeder_role = await _team_role(client, owner, "FEEDER")
    granted = await _put_role(
        client, owner, feeder_role, [*feeder_role["permissions"], "feeding.rations"]
    )
    assert granted.status_code == 200, granted.text
    assert (await _save(client, feeder, "RESTING", 1.7)).status_code == 204
    assert (await _settings(farm_id))["RESTING"] == (1.7, feeder_id)
    assert (await _reset(client, feeder, "RESTING")).status_code == 204
    assert await _history(farm_id) == [
        ("RESTING", "SET", feeder_id),
        ("RESTING", "RESET", feeder_id),
    ]

    manager_role = await _team_role(client, owner, "MANAGER")
    assert "feeding.rations" in manager_role["permissions"]
    taken = await _put_role(
        client,
        owner,
        manager_role,
        [code for code in manager_role["permissions"] if code != "feeding.rations"],
    )
    assert taken.status_code == 200, taken.text
    refused = await _save(client, manager, "RESTING", 1.9)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == RATIONS_REFUSED
    # ... and he still runs the feed crew's work.
    assert "feeding.manage" in taken.json()["permissions"]
    assert "RESTING" not in await _settings(farm_id)


async def test_the_role_editor_keeps_the_feeding_view_under_rations(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    manager_role = await _team_role(client, owner, "MANAGER")
    without_view = [
        code
        for code in manager_role["permissions"]
        if code not in {"feeding.view", "feeding.manage"}
    ]
    assert "feeding.rations" in without_view
    refused = await _put_role(client, owner, manager_role, without_view)
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "Permission 'feeding.rations' requires 'feeding.view'."
    # Nothing was written: the role still holds its whole feeding bundle.
    after = await _team_role(client, owner, "MANAGER")
    assert after["revision"] == manager_role["revision"]
    assert {"feeding.view", "feeding.manage", "feeding.rations"} <= set(after["permissions"])


async def test_a_manager_cannot_set_rations_on_another_farm(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, farm_name="Home Farm")
    other = await create_farm(client, owner, "Second Farm")
    other_id = int(other["X-Farm-Id"])
    assert (await _save(client, other, "BREEDING", 1.5)).status_code == 204
    manager = await worker_headers(client, owner, "MANAGER", "xf-manager@farm.in")
    crossing = manager | {"X-Farm-Id": str(other_id)}

    saved = await _save(client, crossing, "BREEDING", 3.0)
    reset = await _reset(client, crossing, "BREEDING")
    assert saved.status_code in (403, 404), saved.text
    assert reset.status_code in (403, 404), reset.text
    assert (await _settings(other_id))["BREEDING"][0] == 1.5
    # On his own farm he sets it.
    assert (await _save(client, manager, "BREEDING", 1.8)).status_code == 204


# ---------------------------------------------------------------------------
# B. A price needs finance.manage; receiving needs feeding.manage
# ---------------------------------------------------------------------------
async def test_the_accountant_cannot_receive_stock_priced_or_not(
    client: httpx.AsyncClient,
) -> None:
    """finance.manage prices a delivery; it does not receive one."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    accountant = await worker_headers(client, owner, "ACCOUNTANT", "acc-stock@farm.in")
    maize = await _item(client, owner, "Crushed maize")
    before = await _stock(farm_id, maize)
    for payload in ({"qty_kg": 40, "price_per_kg": 25}, {"qty_kg": 40}):
        response = await _restock(client, accountant, maize, payload)
        assert response.status_code == 403, response.text
        assert response.json()["detail"] == "Missing permission: feeding.manage"
    assert await _stock(farm_id, maize) == before


async def test_a_manager_the_owner_gave_money_rights_books_the_expense(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker_headers(client, owner, "MANAGER", "money-manager@farm.in")
    manager_id = await _user_id(client, manager)
    bran = await _item(client, owner, "Soya DOC")
    qty, _price, feed = await _stock(farm_id, bran)

    assert (
        await _restock(client, manager, bran, {"qty_kg": 20, "price_per_kg": 18})
    ).status_code == 403
    role = await _team_role(client, owner, "MANAGER")
    # The owner gives money rights: since ui-bug-01 the Farm Manager holds no
    # finance.view, and finance.manage needs it.
    granted = await _put_role(
        client, owner, role, [*role["permissions"], "finance.view", "finance.manage"]
    )
    assert granted.status_code == 200, granted.text

    priced = await _restock(client, manager, bran, {"qty_kg": 20, "price_per_kg": 18})
    assert priced.status_code == 200, priced.text
    assert priced.json()["last_purchase_price_per_kg"] == 18
    assert await _stock(farm_id, bran) == (qty + 20, 18.0, feed + 1)
    assert (await _feed_rows(farm_id))[-1] == (360.0, manager_id, bran)


async def test_the_owner_still_books_an_explicit_zero_price(client: httpx.AsyncClient) -> None:
    """Unchanged behaviour: ₹0 is a real price for the owner (₹0 expense)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    owner_id = await _user_id(client, owner)
    maize = await _item(client, owner, "Crushed maize")
    qty, _price, feed = await _stock(farm_id, maize)
    zero = await _restock(client, owner, maize, {"qty_kg": 12.5, "price_per_kg": 0})
    assert zero.status_code == 200, zero.text
    assert await _stock(farm_id, maize) == (qty + 12.5, 0.0, feed + 1)
    assert (await _feed_rows(farm_id))[-1] == (0.0, owner_id, maize)


async def test_revoked_money_rights_cannot_replay_a_priced_delivery(
    client: httpx.AsyncClient,
) -> None:
    """The price gate runs before the idempotent replay: once the owner
    takes finance.manage away, the same key and body no longer answer 200
    (and nothing is booked or received twice)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    keeper, keeper_role = await _custom_worker(
        client,
        owner,
        "Store keeper",
        ["feeding.view", "feeding.manage", "finance.view", "finance.manage"],
    )
    maize = await _item(client, owner, "Crushed maize")
    qty, _price, feed = await _stock(farm_id, maize)
    body: dict[str, object] = {"qty_kg": 30, "price_per_kg": 21}

    first = await _restock(client, keeper, maize, body, key="ib03-replay-1")
    assert first.status_code == 200, first.text
    replay = await _restock(client, keeper, maize, body, key="ib03-replay-1")
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert await _stock(farm_id, maize) == (qty + 30, 21.0, feed + 1)

    team = (await client.get("/api/team", headers=owner)).json()
    role = next(r for r in team["roles"] if r["id"] == keeper_role)
    revoked = await _put_role(client, owner, role, ["feeding.view", "feeding.manage"])
    assert revoked.status_code == 200, revoked.text

    refused = await _restock(client, keeper, maize, body, key="ib03-replay-1")
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == PRICE_REFUSED
    assert await _stock(farm_id, maize) == (qty + 30, 21.0, feed + 1)


async def test_a_key_used_unpriced_is_never_turned_into_a_priced_booking(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "key2-feeder@farm.in")
    maize = await _item(client, owner, "Crushed maize")
    qty, price, feed = await _stock(farm_id, maize)

    received = await _restock(client, feeder, maize, {"qty_kg": 15}, key="ib03-k2")
    assert received.status_code == 200, received.text
    priced = await _restock(
        client, feeder, maize, {"qty_kg": 15, "price_per_kg": 30}, key="ib03-k2"
    )
    assert priced.status_code == 403, priced.text
    assert priced.json()["detail"] == PRICE_REFUSED
    replay = await _restock(client, feeder, maize, {"qty_kg": 15}, key="ib03-k2")
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == received.json()
    assert await _stock(farm_id, maize) == (qty + 15, price, feed)


async def test_the_tablet_pin_feeder_cannot_price_but_still_receives(
    client: httpx.AsyncClient,
) -> None:
    """The crew signs in on the shared tablet with a PIN; that session's
    permissions are the role's bundle, and the price gate holds there too."""
    auth_limiter.clear()
    owner = await owner_with_farm(client, email="pin-price-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Lakshmi",
            "email": "pin-price-feeder@farm.in",
            "role_id": await role_id(client, owner, "FEEDER"),
            "pin": "4321",
        },
        headers={**owner, "Idempotency-Key": "ib03-pin-feeder"},
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": created.json()["id"], "pin": "4321"},
    )
    assert login.status_code == 200, login.text
    tablet = {"Authorization": f"Bearer {login.json()['access_token']}", "X-Farm-Id": str(farm_id)}
    maize = await _item(client, owner, "Crushed maize")
    qty, price, feed = await _stock(farm_id, maize)

    refused = await _restock(client, tablet, maize, {"qty_kg": 50, "price_per_kg": 26})
    assert refused.status_code == 403, refused.text
    assert refused.json() == {"detail": PRICE_REFUSED, "code": "PERMISSION_DENIED"}
    ration = await _save(client, tablet, "BREEDING", 2.0)
    assert ration.status_code == 403, ration.text
    assert await _stock(farm_id, maize) == (qty, price, feed)

    received = await _restock(client, tablet, maize, {"qty_kg": 50})
    assert received.status_code == 200, received.text
    assert await _stock(farm_id, maize) == (qty + 50, price, feed)


async def test_a_priced_refusal_never_touches_another_farms_stock(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, farm_name="Home Farm")
    other = await create_farm(client, owner, "Second Farm")
    other_id = int(other["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "xf-feeder@farm.in")
    foreign = await _item(client, other, "Crushed maize")
    before = await _stock(other_id, foreign)
    for payload in ({"qty_kg": 10, "price_per_kg": 20}, {"qty_kg": 10}):
        response = await _restock(client, feeder, foreign, payload)
        assert response.status_code in (403, 404), response.text
    assert await _stock(other_id, foreign) == before


# ---------------------------------------------------------------------------
# C. The Team page mirror
# ---------------------------------------------------------------------------
def test_the_team_page_dependency_mirror_matches_the_server() -> None:
    if not TEAM_PAGE_TSX.exists():  # backend-only checkout
        pytest.skip("frontend team page not present")
    source = TEAM_PAGE_TSX.read_text("utf-8")
    block = re.search(
        r"const PERMISSION_DEPENDENCIES: Record<string, string> = \{(.*?)\n\};", source, re.S
    )
    assert block is not None
    mirror = dict(re.findall(r'"([a-z_.]+)":\s*"([a-z_.]+)"', block.group(1)))
    assert mirror == PERMISSION_DEPENDENCIES


# ---------------------------------------------------------------------------
# D. The data revision
# ---------------------------------------------------------------------------
OLD_MANAGER = [code for code in PRESETS["MANAGER"] if code != "feeding.rations"]
OLD_FEEDER = list(PRESETS["FEEDER"])

RoleRow = tuple[int, str | None, list[str], int, bool]  # farm, code, perms, revision, tombstoned


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("ib03_feeding_rations_permission", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection: Connection, direction: str) -> None:
    module = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _roles(connection: Connection) -> dict[int, RoleRow]:
    out: dict[int, RoleRow] = {}
    for role_id_, farm_id, code, permissions, revision, tombstoned in connection.execute(
        text("SELECT id, farm_id, code, permissions, revision, deleted_at IS NOT NULL FROM roles")
    ):
        decoded = json.loads(permissions) if isinstance(permissions, str) else permissions
        out[int(role_id_)] = (int(farm_id), code, list(decoded), int(revision), bool(tombstoned))
    return out


def _role_of(connection: Connection, farm_id: int, code: str) -> int:
    return int(
        connection.execute(
            text("SELECT id FROM roles WHERE farm_id = :f AND code = :c"), {"f": farm_id, "c": code}
        ).scalar_one()
    )


def _store(
    connection: Connection,
    role: int,
    permissions: list[str],
    *,
    revision: int | None = None,
    tombstoned: bool = False,
) -> None:
    connection.execute(
        text(
            "UPDATE roles SET permissions = CAST(:p AS jsonb), "
            "revision = COALESCE(:r, revision), "
            "deleted_at = CASE WHEN :t THEN timezone('UTC', now()) END WHERE id = :id"
        ),
        {"p": json.dumps(permissions), "r": revision, "t": tombstoned, "id": role},
    )


def _custom(
    connection: Connection, farm_id: int, name: str, permissions: list[str], *, tombstoned: bool
) -> int:
    return int(
        connection.execute(
            text(
                "INSERT INTO roles (farm_id, code, name, permissions, deleted_at) "
                "VALUES (:f, NULL, :n, CAST(:p AS jsonb), "
                "CASE WHEN :t THEN timezone('UTC', now()) END) RETURNING id"
            ),
            {"f": farm_id, "n": name, "p": json.dumps(permissions), "t": tombstoned},
        ).scalar_one()
    )


async def test_the_revision_over_several_farms_and_tenants(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="mig-owner@farm.in", farm_name="Nizamabad Farm")
    farm_a = int(owner["X-Farm-Id"])
    farm_b = int((await create_farm(client, owner, "Armoor Farm"))["X-Farm-Id"])
    farm_c = int((await create_farm(client, owner, "Bodhan Farm"))["X-Farm-Id"])
    tenant = await owner_with_farm(client, email="mig-tenant@farm.in", farm_name="Other Tenant")
    farm_t = int(tenant["X-Farm-Id"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids: dict[str, int] = {}
                for label, farm in (("a", farm_a), ("b", farm_b), ("c", farm_c), ("t", farm_t)):
                    for code in ("MANAGER", "FEEDER", "ACCOUNTANT"):
                        ids[f"{label}_{code}"] = _role_of(sync, farm, code)
                    _store(sync, ids[f"{label}_FEEDER"], OLD_FEEDER)
                # Pre-release Managers on two of the owner's farms and the
                # other tenant's, one renamed and edited, at a later revision.
                _store(sync, ids["a_MANAGER"], OLD_MANAGER)
                _store(sync, ids["t_MANAGER"], OLD_MANAGER, revision=7)
                sync.execute(
                    text("UPDATE roles SET name = 'Supervisor (Ramesh)' WHERE id = :id"),
                    {"id": ids["b_MANAGER"]},
                )
                _store(
                    sync,
                    ids["b_MANAGER"],
                    [c for c in OLD_MANAGER if c not in {"health.manage", "simulation.view"}],
                    revision=3,
                )
                # Farm C's Manager already holds the code (seeded after the
                # release, or a rerun): untouched, no revision bump.
                _store(sync, ids["c_MANAGER"], PRESETS["MANAGER"], revision=5)
                # The owner gave farm B's Feeder money rights: still no rations.
                _store(
                    sync,
                    ids["b_FEEDER"],
                    [*OLD_FEEDER, "finance.view", "finance.manage"],
                    revision=2,
                )
                # The Accountant the owner put on feed receiving.
                _store(
                    sync,
                    ids["a_ACCOUNTANT"],
                    [*PRESETS["ACCOUNTANT"], "feeding.view", "feeding.manage"],
                )
                ids["a_custom_manager"] = _custom(
                    sync, farm_a, "Farm Manager 2", OLD_MANAGER, tombstoned=False
                )
                ids["a_dead_custom"] = _custom(
                    sync, farm_a, "Old supervisor", OLD_MANAGER, tombstoned=True
                )
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_roles)
            await connection.run_sync(_run, "upgrade")
            after = await connection.run_sync(_roles)

            granted = {ids["a_MANAGER"], ids["b_MANAGER"], ids["t_MANAGER"]}
            for key in granted:
                farm, code, permissions, revision, tombstoned = before[key]
                assert after[key] == (
                    farm,
                    code,
                    [*permissions, "feeding.rations"],
                    revision + 1,
                    tombstoned,
                ), key
            for key, row in before.items():
                if key not in granted:
                    assert after[key] == row, key
            assert after[ids["c_MANAGER"]][3] == 5
            for _farm, code, permissions, _rev, _dead in after.values():
                assert len(permissions) == len(set(permissions))
                if code != "MANAGER":
                    assert "feeding.rations" not in permissions, code

            # A rerun changes nothing.
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_roles) == after

            # Downgrade: every holder here is a live Manager with crew feeding
            # work, the rows the upgrade grants (feed-reorder-fu-01 leaves any
            # other holder alone), each changed row bumped once; the granted
            # rows return to their exact bundle.
            await connection.run_sync(_run, "downgrade")
            down = await connection.run_sync(_roles)
            for key, (farm, code, permissions, revision, dead) in after.items():
                if "feeding.rations" in permissions:
                    assert down[key] == (
                        farm,
                        code,
                        [c for c in permissions if c != "feeding.rations"],
                        revision + 1,
                        dead,
                    ), key
                else:
                    assert down[key] == after[key], key
            for key in granted:
                assert down[key][2] == before[key][2]
            assert all("feeding.rations" not in row[2] for row in down.values())

            # Re-upgrade grants again, including farm C's Manager (it now
            # looks like any pre-release Manager).
            await connection.run_sync(_run, "upgrade")
            again = await connection.run_sync(_roles)
            for key in (*granted, ids["c_MANAGER"]):
                assert "feeding.rations" in again[key][2], key
            assert all(
                "feeding.rations" not in row[2] for row in again.values() if row[1] != "MANAGER"
            )
        finally:
            await transaction.rollback()


async def test_the_revision_renders_offline() -> None:
    """`alembic upgrade --sql` (the DBA's reviewed script) renders the grant
    and the removal without a database."""

    def render(*args: str) -> str:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args, "--sql"],
            cwd=BACKEND_DIR,
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "GOATFARM_MIGRATION_WRITES_QUIESCED": "true"},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    up = await asyncio.to_thread(render, "upgrade", f"{PARENT}:{REVISION}")
    assert "UPDATE roles SET permissions = permissions || " in up
    assert "'feeding.rations'" in up and "code = 'MANAGER'" in up
    assert "'FEEDER'" not in up
    down = await asyncio.to_thread(render, "downgrade", f"{REVISION}:{PARENT}")
    assert "permissions - CAST('feeding.rations' AS text)" in down
