"""feeding-05 (be-feeding-purchases-3, UI-010): one grouped reorder duty for
the Farm Manager that lives with the stock, and editable alert levels.

Before the fix every farm was seeded with twelve ingredients at 0 kg and a
fixed 100 kg reorder level, and the cadence sweep put one FEED duty per low
ingredient on the FEEDER's tablet with frozen quantities in the title
("Reorder Groundnut haulms: 0 kg on hand (reorder level 100 kg)"): twelve of
her fifteen cards were purchasing notes she could not act on, and nothing
closed them on restock. Nobody could change a level.

Now: new ingredients carry no level (NULL, never alerts); the manager sets or
clears one (PATCH /api/feeding/inventory/{item_id}, feeding.rations); one
FEED_REORDER duty per farm, routed to MANAGER, counts the low items, follows
every stock change in the same request and closes itself when nothing is low;
a reminder the manager closed is not issued again that farm day.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text, update
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.db import get_engine, get_sessionmaker
from app.models import Farm, FeedInventory, Task
from app.permissions import (
    PERMISSION_DEPENDENCIES,
    ROLE_PRESETS,
    TASK_CATEGORY_ACTION_PERMISSIONS,
    TASK_CATEGORY_CONTEXT_PERMISSIONS,
    TASK_CATEGORY_ROLE_MAP,
    task_role_codes,
)
from app.services.cadence import ensure_cadence_tasks
from app.services.notifications import feed_reorder_daily
from app.utils import today

from .conftest import BACKEND_DIR, create_farm, owner_with_farm
from .test_feeding_extended import make_animal, worker_headers
from .test_notifications import DEFAULTS, RecordingProvider, _membership_id, _recipient, midday

GROUP_KEY = "feed_reorder_group"
# The system note of the app's own closure on a stock change (spec text,
# pinned literally; feed-reorder-fu-01 replaced "Stock is above the alert
# level", which an alert turned off at 0 kg made false).
AUTO_CLOSE_NOTE = "Nothing is below its alert level"
MAIZE = "Crushed maize"
SOYA = "Soya DOC"
STOVER = "Dry jowar stover"
MINERAL = "Mineral mix"
SALT = "Salt"
MIGRATION_FILE = "e9c1a3b5d7f2_grouped_feed_reorder_duty.py"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def _farm(farm_id: int) -> Farm:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm


async def _sweep(farm_id: int) -> None:
    farm = await _farm(farm_id)
    async with get_sessionmaker()() as db:
        await ensure_cadence_tasks(db, farm)
        await db.commit()


async def _set_rows(farm_id: int, **levels: tuple[float | None, float]) -> None:
    """Direct DB arrangement: {ingredient: (reorder_level, qty_on_hand)}."""
    async with get_sessionmaker()() as db:
        for ingredient, (level, qty) in levels.items():
            await db.execute(
                update(FeedInventory)
                .where(FeedInventory.farm_id == farm_id, FeedInventory.ingredient == ingredient)
                .values(reorder_level=level, qty_on_hand=qty)
            )
        await db.commit()


async def _clear_all_levels(farm_id: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(FeedInventory).where(FeedInventory.farm_id == farm_id).values(reorder_level=None)
        )
        await db.commit()


async def _reorder_tasks(farm_id: int) -> list[Task]:
    """Every reorder duty of the farm, old (per-ingredient) or new."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task)
                .where(
                    Task.farm_id == farm_id,
                    Task.title_key.in_(("feed_reorder", GROUP_KEY)),
                )
                .order_by(Task.id)
            )
        ).scalars()
        return list(rows)


async def _items(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
    resp = await client.get("/api/feeding/inventory", headers=headers)
    assert resp.status_code == 200, resp.text
    return {row["ingredient"]: row for row in resp.json()}


async def _restock(
    client: httpx.AsyncClient, headers: dict[str, str], item_id: int, qty: float
) -> httpx.Response:
    return await client.post(
        f"/api/feeding/inventory/{item_id}/add", json={"qty_kg": qty}, headers=headers
    )


async def _farm_with_three_low(client: httpx.AsyncClient) -> tuple[dict[str, str], int]:
    """A farm with one animal; maize, soya and stover set to a 50 kg level
    at 0 kg, every other ingredient without a level."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "R-001")
    await _clear_all_levels(farm_id)
    await _set_rows(farm_id, **{MAIZE: (50.0, 0.0), SOYA: (50.0, 0.0), STOVER: (50.0, 0.0)})
    return owner, farm_id


# ---------------------------------------------------------------------------
# A. A new farm starts with no reorder noise
# ---------------------------------------------------------------------------
async def test_new_farm_with_twelve_empty_ingredients_gets_no_reorder_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "N-001")
    items = await _items(client, owner)
    assert len(items) == 12
    assert all(row["qty_on_hand"] == 0 for row in items.values())
    # Opt-in: no seeded alert level at all.
    assert {row["reorder_level"] for row in items.values()} == {None}
    assert not any(row["below_reorder_level"] for row in items.values())

    await _sweep(farm_id)
    await _sweep(farm_id)
    assert await _reorder_tasks(farm_id) == []


async def test_new_farm_sends_no_feed_reorder_sms(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _membership_id(client, owner)
    provider = RecordingProvider()
    async with get_sessionmaker()() as db:
        await _recipient(db, farm_id, membership_id)
        farm = await _farm(farm_id)
        sent = await feed_reorder_daily(
            db, Settings(**DEFAULTS), provider, farm, now_local=midday(farm)
        )
    assert sent == 0
    assert provider.sent == []


# ---------------------------------------------------------------------------
# B. Three low items: exactly one duty, the manager's, never the feeder's
# ---------------------------------------------------------------------------
async def test_three_low_items_make_one_manager_duty_and_nothing_for_the_feeder(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm_with_three_low(client)
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")

    await _sweep(farm_id)
    await _sweep(farm_id)

    duties = await _reorder_tasks(farm_id)
    assert len(duties) == 1
    duty = duties[0]
    assert duty.category == "FEED_REORDER"
    assert duty.status == "PENDING"
    assert duty.title_key == GROUP_KEY
    assert duty.title_args == {"count": 3}
    assert duty.title == "Buy feed: 3 items below their alert level"
    # No quantities frozen into the title.
    assert "kg" not in duty.title

    team = (await client.get("/api/team", headers=owner)).json()
    manager_role = next(r["id"] for r in team["roles"] if r["code"] == "MANAGER")
    assert duty.assigned_role_id == manager_role

    board = await client.get("/api/tasks", params={"view": "worker"}, headers=feeder)
    assert board.status_code == 200, board.text
    feeder_rows = board.json()["today"] + board.json()["overdue"]
    assert not any(
        row["category"] in ("FEED_REORDER", "FEED")
        and row["title_key"] in ("feed_reorder", GROUP_KEY)
        for row in feeder_rows
    )
    managers = await client.get("/api/tasks", params={"view": "worker"}, headers=manager)
    assert managers.status_code == 200, managers.text
    manager_rows = [
        row
        for row in managers.json()["today"] + managers.json()["overdue"]
        if row["title_key"] == GROUP_KEY
    ]
    assert len(manager_rows) == 1
    assert manager_rows[0]["assigned_role_name"] == "Farm Manager"
    # Not a form-linked duty: the board's "Open stock" link is a client
    # affordance, never an action_url (the duty closes with Done or Skip).
    assert manager_rows[0]["action_url"] is None


async def test_restocking_recounts_and_then_closes_in_the_same_request(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm_with_three_low(client)
    await _sweep(farm_id)
    items = await _items(client, owner)
    assert [items[name]["below_reorder_level"] for name in (MAIZE, SOYA, STOVER)] == [True] * 3

    resp = await _restock(client, owner, items[MAIZE]["id"], 60)
    assert resp.status_code == 200, resp.text
    assert resp.json()["below_reorder_level"] is False
    [duty] = await _reorder_tasks(farm_id)
    assert (duty.status, duty.title_args["count"]) == ("PENDING", 2)
    assert duty.title == "Buy feed: 2 items below their alert level"

    # Exactly at the level is not low.
    resp = await _restock(client, owner, items[SOYA]["id"], 50)
    assert resp.status_code == 200, resp.text
    assert resp.json()["below_reorder_level"] is False
    [duty] = await _reorder_tasks(farm_id)
    assert (duty.status, duty.title_args["count"]) == ("PENDING", 1)
    assert duty.title == "Buy feed: 1 item below its alert level"

    resp = await _restock(client, owner, items[STOVER]["id"], 75)
    assert resp.status_code == 200, resp.text
    [duty] = await _reorder_tasks(farm_id)
    assert duty.status == "DONE"
    assert duty.completed_by_id is None
    assert duty.completed_at is not None
    assert duty.skip_reason is None
    assert duty.title_args["system_note"] == AUTO_CLOSE_NOTE
    assert duty.title_args["closure"] == "stock"

    # Nothing low: later sweeps issue nothing new.
    await _sweep(farm_id)
    assert len(await _reorder_tasks(farm_id)) == 1


async def test_a_duty_the_manager_closed_is_not_reissued_the_same_farm_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, farm_id = await _farm_with_three_low(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    await _sweep(farm_id)
    [duty] = await _reorder_tasks(farm_id)

    done = await client.post(f"/api/tasks/{duty.id}/complete", headers=manager)
    assert done.status_code == 200, done.text
    await _sweep(farm_id)
    await _sweep(farm_id)
    # Still low, but the manager answered today's reminder.
    assert [task.status for task in await _reorder_tasks(farm_id)] == ["DONE"]

    # A stock change the same day does not reissue it either.
    items = await _items(client, owner)
    assert (await _restock(client, owner, items[MAIZE]["id"], 10)).status_code == 200
    assert [task.status for task in await _reorder_tasks(farm_id)] == ["DONE"]

    # The next farm day, the still-low stock is reminded again.
    tomorrow = today() + timedelta(days=1)
    monkeypatch.setattr("app.services.cadence.today", lambda _tz: tomorrow)
    await _sweep(farm_id)
    tasks = await _reorder_tasks(farm_id)
    assert [task.status for task in tasks] == ["DONE", "PENDING"]
    assert tasks[1].due_date == tomorrow
    assert tasks[1].title_args == {"count": 3}


async def test_a_skipped_duty_is_not_reissued_the_same_farm_day(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm_with_three_low(client)
    await _sweep(farm_id)
    [duty] = await _reorder_tasks(farm_id)
    skipped = await client.post(
        f"/api/tasks/{duty.id}/skip", json={"reason": "Ordered by phone"}, headers=owner
    )
    assert skipped.status_code == 200, skipped.text
    await _sweep(farm_id)
    assert [task.status for task in await _reorder_tasks(farm_id)] == ["SKIPPED"]


async def test_the_apps_own_closure_does_not_block_a_same_day_reminder(
    client: httpx.AsyncClient,
) -> None:
    """Stock back above the level closes the duty; when it drops again the
    same day (mixing used it), the manager is told again."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "M-001")
    await _clear_all_levels(farm_id)
    await _set_rows(farm_id, **{STOVER: (10.0, 0.0)})
    await _sweep(farm_id)
    items = await _items(client, owner)
    assert (await _restock(client, owner, items[STOVER]["id"], 12)).status_code == 200
    assert [t.status for t in await _reorder_tasks(farm_id)] == ["DONE"]

    dispensed = await client.post(
        "/api/feeding/dispense",
        json={
            "bucket": "QUARANTINE",
            "shift": "MORNING",
            "recipe_code": "DRY_ROUGHAGE_ONLY",
            "qty_kg": 5,
        },
        headers=owner,
    )
    assert dispensed.status_code == 201, dispensed.text
    tasks = await _reorder_tasks(farm_id)
    assert [t.status for t in tasks] == ["DONE", "PENDING"]
    assert tasks[1].title_args == {"count": 1}


# ---------------------------------------------------------------------------
# C. Every stock path keeps the duty in step in its own transaction
# ---------------------------------------------------------------------------
async def test_dry_roughage_dispense_and_its_cancel_keep_the_duty_in_step(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _clear_all_levels(farm_id)
    await _set_rows(farm_id, **{STOVER: (20.0, 25.0)})
    dispensed = await client.post(
        "/api/feeding/dispense",
        json={
            "bucket": "QUARANTINE",
            "shift": "MORNING",
            "recipe_code": "DRY_ROUGHAGE_ONLY",
            "qty_kg": 10,
        },
        headers=owner,
    )
    assert dispensed.status_code == 201, dispensed.text
    [duty] = await _reorder_tasks(farm_id)
    assert (duty.category, duty.status, duty.title_args) == (
        "FEED_REORDER",
        "PENDING",
        {"count": 1},
    )

    cancelled = await client.post(
        f"/api/feeding/records/{dispensed.json()['id']}/void",
        json={"reason": "Typed 10 for 1"},
        headers=owner,
    )
    assert cancelled.status_code == 200, cancelled.text
    [duty] = await _reorder_tasks(farm_id)
    assert duty.status == "DONE"
    assert duty.completed_by_id is None


async def test_mixing_below_a_level_issues_the_duty(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _clear_all_levels(farm_id)
    # Plenty of everything MAINTENANCE_75_25 needs; maize set to alert under 100 kg.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(FeedInventory).where(FeedInventory.farm_id == farm_id).values(qty_on_hand=500)
        )
        await db.commit()
    await _set_rows(farm_id, **{MAIZE: (499.0, 500.0)})
    assert await _reorder_tasks(farm_id) == []
    mixed = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": "MAINTENANCE_75_25", "batch_kg": 100},
        headers=owner,
    )
    assert mixed.status_code == 200, mixed.text
    [duty] = await _reorder_tasks(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})


async def test_a_feed_purchase_quantity_correction_moves_the_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _clear_all_levels(farm_id)
    await _set_rows(farm_id, **{SOYA: (50.0, 0.0)})
    items = await _items(client, owner)
    bought = await client.post(
        f"/api/feeding/inventory/{items[SOYA]['id']}/add",
        json={"qty_kg": 60, "price_per_kg": 40},
        headers=owner,
    )
    assert bought.status_code == 200, bought.text
    # The PATCH-free path: no duty was ever pending, nothing is low.
    assert await _reorder_tasks(farm_id) == []
    ledger = await client.get("/api/finance", params={"category": "FEED"}, headers=owner)
    txn = next(row for row in ledger.json()["transactions"] if row["category"] == "FEED")
    corrected = await client.post(
        f"/api/finance/transactions/{txn['id']}/correct",
        json={
            "date": txn["date"],
            "type": "EXPENSE",
            "category": "FEED",
            "amount": 1200,
            "feed_quantity_kg": 30,
            "reason": "Bill said 30 kg",
        },
        headers=owner,
    )
    assert corrected.status_code == 201, corrected.text
    assert (await _items(client, owner))[SOYA]["qty_on_hand"] == 30
    [duty] = await _reorder_tasks(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})


async def test_concurrent_restocks_of_the_last_two_low_items_close_the_duty(
    client: httpx.AsyncClient,
) -> None:
    """Two restocks committing in parallel: without the per-farm reminder lock
    each counts the other's item as still low and the duty stays open."""
    from app.services.feed_reorder import sync_feed_reorder_duty

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _clear_all_levels(farm_id)
    await _set_rows(farm_id, **{MAIZE: (10.0, 0.0), SOYA: (10.0, 0.0)})
    async with get_sessionmaker()() as db:
        assert await sync_feed_reorder_duty(db, farm_id, today())
        await db.commit()

    first_synced = asyncio.Event()
    release_first = asyncio.Event()

    async def restock(ingredient: str, *, hold: bool) -> None:
        async with get_sessionmaker()() as db:
            await db.execute(
                update(FeedInventory)
                .where(FeedInventory.farm_id == farm_id, FeedInventory.ingredient == ingredient)
                .values(qty_on_hand=20)
            )
            await sync_feed_reorder_duty(db, farm_id, today())
            if hold:
                first_synced.set()
                await release_first.wait()
            await db.commit()

    first = asyncio.create_task(restock(MAIZE, hold=True))
    await first_synced.wait()
    second = asyncio.create_task(restock(SOYA, hold=False))
    await asyncio.sleep(0.3)  # the second sync is now waiting on the lock
    assert not second.done()
    release_first.set()
    await asyncio.wait_for(asyncio.gather(first, second), timeout=10)

    [duty] = await _reorder_tasks(farm_id)
    assert duty.status == "DONE"


# ---------------------------------------------------------------------------
# D. PATCH /api/feeding/inventory/{item_id}
# ---------------------------------------------------------------------------
async def test_patch_sets_and_clears_the_alert_level_and_moves_the_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    item = (await _items(client, owner))[MINERAL]

    resp = await client.patch(
        f"/api/feeding/inventory/{item['id']}", json={"reorder_level": 10}, headers=owner
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["reorder_level"], body["qty_on_hand"], body["below_reorder_level"]) == (
        10.0,
        0.0,
        True,
    )
    [duty] = await _reorder_tasks(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})

    # Gram precision is kept exactly.
    resp = await client.patch(
        f"/api/feeding/inventory/{item['id']}", json={"reorder_level": 12.345}, headers=owner
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["reorder_level"] == 12.345

    resp = await client.patch(
        f"/api/feeding/inventory/{item['id']}", json={"reorder_level": None}, headers=owner
    )
    assert resp.status_code == 200, resp.text
    assert (resp.json()["reorder_level"], resp.json()["below_reorder_level"]) == (None, False)
    [duty] = await _reorder_tasks(farm_id)
    assert duty.status == "DONE"
    assert (await _items(client, owner))[MINERAL]["reorder_level"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"reorder_level": -1},
        {"reorder_level": 0},
        {"reorder_level": 1_000_000.001},
        {"reorder_level": 10.0005},
        {"reorder_level": "10"},
        {"reorder_level": True},
        {},
        {"reorder_level": 10, "qty_on_hand": 500},
    ],
)
async def test_patch_refuses_bad_levels_and_unknown_fields(
    client: httpx.AsyncClient, body: dict[str, object]
) -> None:
    owner = await owner_with_farm(client)
    item = (await _items(client, owner))[SALT]
    resp = await client.patch(f"/api/feeding/inventory/{item['id']}", json=body, headers=owner)
    assert resp.status_code == 422, resp.text
    assert (await _items(client, owner))[SALT]["reorder_level"] is None


async def test_patch_refuses_nan_and_infinity(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    item = (await _items(client, owner))[SALT]
    for raw in ("NaN", "Infinity", "-Infinity"):
        resp = await client.patch(
            f"/api/feeding/inventory/{item['id']}",
            content=f'{{"reorder_level": {raw}}}',
            headers=owner | {"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (raw, resp.text)


async def test_patch_is_tenant_scoped_and_needs_feeding_rations(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    other = await create_farm(client, owner, "Beta Farm")
    theirs = (await _items(client, other))[SALT]
    resp = await client.patch(
        f"/api/feeding/inventory/{theirs['id']}", json={"reorder_level": 10}, headers=owner
    )
    assert resp.status_code == 404, resp.text
    for missing in (0, 2**31):
        resp = await client.patch(
            f"/api/feeding/inventory/{missing}", json={"reorder_level": 10}, headers=owner
        )
        assert resp.status_code in (404, 422), resp.text
    assert (await _items(client, other))[SALT]["reorder_level"] is None

    mine = (await _items(client, owner))[SALT]
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    refused = await client.patch(
        f"/api/feeding/inventory/{mine['id']}", json={"reorder_level": 10}, headers=feeder
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "Missing permission: feeding.rations"

    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    allowed = await client.patch(
        f"/api/feeding/inventory/{mine['id']}", json={"reorder_level": 10}, headers=manager
    )
    assert allowed.status_code == 200, allowed.text


# ---------------------------------------------------------------------------
# E. The SMS digest uses the same rule
# ---------------------------------------------------------------------------
async def test_feed_reorder_sms_ignores_null_levels_and_honours_edited_ones(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _membership_id(client, owner)
    async with get_sessionmaker()() as db:
        await _recipient(db, farm_id, membership_id)
    items = await _items(client, owner)
    for name, level in ((SALT, 10), (SOYA, 50)):
        resp = await client.patch(
            f"/api/feeding/inventory/{items[name]['id']}",
            json={"reorder_level": level},
            headers=owner,
        )
        assert resp.status_code == 200, resp.text
    await _set_rows(farm_id, **{SOYA: (50.0, 50.0)})  # exactly at the level: not low
    farm = await _farm(farm_id)
    provider = RecordingProvider()
    async with get_sessionmaker()() as db:
        sent = await feed_reorder_daily(
            db, Settings(**DEFAULTS), provider, farm, now_local=midday(farm)
        )
    assert sent == 1
    [message] = [body for _to, body in provider.sent]
    assert "1 feed item below its alert level (Salt)" in message


# ---------------------------------------------------------------------------
# F. Routing invariant (duties-08) and the category vocabulary
# ---------------------------------------------------------------------------
def test_feed_reorder_routes_to_the_manager_with_what_the_duty_needs() -> None:
    assert TASK_CATEGORY_ROLE_MAP["FEED_REORDER"] == "MANAGER"
    assert task_role_codes("FEED_REORDER") == ("MANAGER",)
    assert TASK_CATEGORY_ACTION_PERMISSIONS["FEED_REORDER"] == frozenset({"feeding.manage"})
    assert TASK_CATEGORY_CONTEXT_PERMISSIONS["FEED_REORDER"] == frozenset({"feeding.view"})
    needs = set(TASK_CATEGORY_ACTION_PERMISSIONS["FEED_REORDER"]) | set(
        TASK_CATEGORY_CONTEXT_PERMISSIONS["FEED_REORDER"]
    )
    needs |= {PERMISSION_DEPENDENCIES[code] for code in needs if code in PERMISSION_DEPENDENCIES}
    presets = {preset["code"]: set(preset["permissions"]) for preset in ROLE_PRESETS}
    assert needs <= presets["MANAGER"]
    # The buyer could neither open Stock nor receive it; the feeder must not
    # get purchasing notes.
    assert not needs <= presets["BUYER"]
    assert TASK_CATEGORY_ROLE_MAP["FEED"] == "FEEDER"


async def test_tasks_check_accepts_feed_reorder(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=int(owner["X-Farm-Id"]),
                title="Buy feed: 2 items below their alert level",
                title_key=GROUP_KEY,
                title_args={"count": 2},
                due_date=date(2026, 11, 27),
                category="FEED_REORDER",
            )
        )
        await db.flush()
        await db.rollback()


# ---------------------------------------------------------------------------
# G. The migration, both directions
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("feeding_05_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _levels(connection: Connection, farm_id: int) -> dict[str, float | None]:
    return {
        str(name): (None if level is None else float(level))
        for name, level in connection.execute(
            text("SELECT ingredient, reorder_level FROM feed_inventory WHERE farm_id = :f"),
            {"f": farm_id},
        )
    }


def _task_state(connection: Connection, task_id: int) -> tuple[Any, ...]:
    return tuple(
        connection.execute(
            text(
                "SELECT category, status, skip_reason, skipped_by_id, skipped_at IS NOT NULL "
                "FROM tasks WHERE id = :id"
            ),
            {"id": task_id},
        ).one()
    )


def _insert_task(
    connection: Connection,
    farm_id: int,
    *,
    category: str,
    status: str,
    title_key: str | None,
    title: str = "Reorder Salt: 0 kg on hand (reorder level 100 kg)",
) -> int:
    completed = "timezone('UTC', now())" if status == "DONE" else "NULL"
    return int(
        connection.execute(
            text(
                "INSERT INTO tasks (farm_id, title, title_key, title_args, due_date, status, "
                "category, auto_generated, completed_at) VALUES (:f, :title, :key, "
                "CAST('{}' AS jsonb), :due, :status, :category, true, "
                f"{completed}) RETURNING id"
            ),
            {
                "f": farm_id,
                "title": title,
                "key": title_key,
                "due": date(2026, 11, 20),
                "status": status,
                "category": category,
            },
        ).scalar_one()
    )


async def test_the_migration_round_trips_over_seeded_and_edited_rows(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # A priced delivery leaves a feed-purchase ledger row pointing at DDGS.
    ddgs = (await _items(client, owner))["Maize DDGS"]
    bought = await client.post(
        f"/api/feeding/inventory/{ddgs['id']}/add",
        json={"qty_kg": 5, "price_per_kg": 30},
        headers=owner,
    )
    assert bought.status_code == 200, bought.text
    other_farm = int((await create_farm(client, owner, "Used-up minerals farm"))["X-Farm-Id"])

    def arrange(connection: Connection) -> dict[str, int]:
        seeded = {
            # ingredient: (level, qty) as the previous release left it
            MAIZE: (100, 0),  # never stocked -> NULL
            SALT: (100, 0),  # never stocked mineral -> NULL (not 10)
            MINERAL: (100, 20),  # stocked mineral at the seeded level -> 10
            SOYA: (100, 35),  # stocked, seeded level -> unchanged
            STOVER: (40, 0),  # a level nobody seeded -> unchanged
            "DORB": (100, 0.001),  # one gram in stock -> unchanged
            # Bought and used up: genuinely out, the alert stays.
            "Groundnut haulms": (100, 0),  # last purchase price on record
            "Maize DDGS": (100, 0),  # a feed-purchase ledger row only
        }
        for name, (level, qty) in seeded.items():
            connection.execute(
                text(
                    "UPDATE feed_inventory SET reorder_level = :l, qty_on_hand = :q, "
                    "last_purchase_price_per_kg = NULL WHERE farm_id = :f AND ingredient = :i"
                ),
                {"l": level, "q": qty, "f": farm_id, "i": name},
            )
        connection.execute(
            text(
                "UPDATE feed_inventory SET last_purchase_price_per_kg = 18 "
                "WHERE farm_id = :f AND ingredient = 'Groundnut haulms'"
            ),
            {"f": farm_id},
        )
        # A mineral bought earlier and now empty counts as stocked too.
        connection.execute(
            text(
                "UPDATE feed_inventory SET reorder_level = 100, qty_on_hand = 0, "
                "last_purchase_price_per_kg = 22 WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": farm_id, "i": "Limestone (feed-grade calcite)"},
        )
        # Another farm bought mineral mix and has used it all.
        connection.execute(
            text(
                "UPDATE feed_inventory SET reorder_level = 100, qty_on_hand = 0, "
                "last_purchase_price_per_kg = 22 WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": other_farm, "i": MINERAL},
        )
        return {
            "legacy_pending": _insert_task(
                connection, farm_id, category="FEED", status="PENDING", title_key="feed_reorder"
            ),
            "legacy_done": _insert_task(
                connection, farm_id, category="FEED", status="DONE", title_key="feed_reorder"
            ),
            "manual_lookalike": _insert_task(
                connection, farm_id, category="FEED", status="PENDING", title_key=None
            ),
            "routine": _insert_task(
                connection,
                farm_id,
                category="FEED",
                status="PENDING",
                title_key="morning_feed_routine",
                title="Morning routine",
            ),
        }

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            ids = await connection.run_sync(arrange)
            before_levels = await connection.run_sync(_levels, farm_id)

            await connection.run_sync(_run, "upgrade")
            levels = await connection.run_sync(_levels, farm_id)
            expected = dict(before_levels)
            expected.update({MAIZE: None, SALT: None, MINERAL: 10.0})
            assert levels == expected
            assert levels[SOYA] == 100.0 and levels[STOVER] == 40.0 and levels["DORB"] == 100.0
            # Purchase evidence keeps a used-up ingredient's alert (not only Mineral
            # mix and Salt move to 10: limestone is not in the spec's pair).
            assert levels["Groundnut haulms"] == 100.0
            assert levels["Maize DDGS"] == 100.0
            assert levels["Limestone (feed-grade calcite)"] == 100.0
            assert (await connection.run_sync(_levels, other_farm))[MINERAL] == 10.0

            legacy = await connection.run_sync(_task_state, ids["legacy_pending"])
            assert legacy == (
                "FEED",
                "SKIPPED",
                "Replaced by one grouped stock reminder",
                None,
                True,
            )
            for untouched in ("legacy_done", "manual_lookalike", "routine"):
                state = await connection.run_sync(_task_state, ids[untouched])
                assert state[1] in ("DONE", "PENDING") and state[2] is None, untouched

            # The widened CHECK admits the new category.
            grouped = await connection.run_sync(
                lambda c: _insert_task(
                    c,
                    farm_id,
                    category="FEED_REORDER",
                    status="PENDING",
                    title_key=GROUP_KEY,
                    title="Buy feed: 2 items below their alert level",
                )
            )
            closed = await connection.run_sync(
                lambda c: _insert_task(
                    c,
                    farm_id,
                    category="FEED_REORDER",
                    status="DONE",
                    title_key=GROUP_KEY,
                    title="Buy feed: 1 item below its alert level",
                )
            )

            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_task_state, grouped) == (
                "FEED",
                "SKIPPED",
                "Older release reminds per ingredient",
                None,
                True,
            )
            assert (await connection.run_sync(_task_state, closed))[:3] == ("FEED", "DONE", None)
            # The skipped per-ingredient reminder is not reopened.
            assert (await connection.run_sync(_task_state, ids["legacy_pending"]))[1] == "SKIPPED"
            down_levels = await connection.run_sync(_levels, farm_id)
            # Inverse guard: NULL at 0 kg and 10 kg minerals go back to 100.
            assert down_levels[MAIZE] == 100.0
            assert down_levels[SALT] == 100.0
            assert down_levels[MINERAL] == 100.0
            assert down_levels[SOYA] == 100.0 and down_levels[STOVER] == 40.0
            assert down_levels["Groundnut haulms"] == 100.0
            assert down_levels["Maize DDGS"] == 100.0

            # The narrowed CHECK refuses FEED_REORDER again (savepoint so the
            # outer transaction survives the violation).
            savepoint = await connection.begin_nested()
            with pytest.raises(IntegrityError):
                await connection.run_sync(
                    lambda c: _insert_task(
                        c, farm_id, category="FEED_REORDER", status="PENDING", title_key=GROUP_KEY
                    )
                )
            await savepoint.rollback()

            # And up again: the same result as the first upgrade.
            await connection.run_sync(_run, "upgrade")
            again = await connection.run_sync(_levels, farm_id)
            assert again[MAIZE] is None and again[SALT] is None and again[MINERAL] == 10.0
            assert again[SOYA] == 100.0 and again[STOVER] == 40.0
        finally:
            await transaction.rollback()


def test_restore_floor_knows_the_new_revision() -> None:
    import subprocess

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), "e9c1a3b5d7f2"], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr
