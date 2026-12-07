"""feeding-05 independent verification (be-feeding-purchases-3, UI-010).

Written by the cluster's independent tester, aimed at what the implementer's
own file (test_feeding_05_reorder_duty.py) does not pin:

- the "manager closed it today" rule counts the FARM-LOCAL day, at both
  midnights, in IST and in another zone, and only for a person's closure;
- tenancy: one farm's restock, alert level or closure never moves another
  farm's reminder;
- a Feeder receiving the delivery closes the Farm Manager's reminder, and the
  reminder never reaches the Feeder's board, history or dashboard;
- repeated sweeps never duplicate; two first reminders racing issue one; a
  sweep racing a restock ends closed;
- the duty count, the stock page's flag and the SMS agree at every boundary;
- the PATCH across every preset role, at its numeric bounds and ids;
- the other stock paths (cancel-and-replace, a raised purchase correction, a
  refused mix) and lookalike duties the reminder must never touch;
- the migration over a realistic pre-upgrade farm, upgrade and downgrade,
  including rows that must not change, followed by the first sync.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db import get_engine, get_sessionmaker
from app.models import Farm, FeedInventory, Task
from app.schemas.feeding import FeedInventoryOut
from app.services.cadence import ensure_cadence_tasks
from app.services.feed_reorder import sync_feed_reorder_duty
from app.services.notifications import feed_reorder_daily
from app.utils import today

from .conftest import BACKEND_DIR, create_farm, owner_with_farm
from .test_feeding_extended import make_animal, worker_headers
from .test_notifications import DEFAULTS, RecordingProvider, _membership_id, _recipient, midday

GROUP_KEY = "feed_reorder_group"
# feed-reorder-fu-01: the stock closure's note (was "Stock is above the alert level").
AUTO_CLOSE_NOTE = "Nothing is below its alert level"
GREEN = "Super Napier green fodder"
STOVER = "Dry jowar stover"
HAULMS = "Groundnut haulms"
MAIZE = "Crushed maize"
DDGS = "Maize DDGS"
SOYA = "Soya DOC"
MUSTARD = "Mustard DOC"
DORB = "DORB"
MINERAL = "Mineral mix"
SALT = "Salt"
LIMESTONE = "Limestone (feed-grade calcite)"
AMMONIUM = "Ammonium chloride (feed grade)"
MIGRATION_FILE = "e9c1a3b5d7f2_grouped_feed_reorder_duty.py"
# A pinned farm day for the service-level tests (IST is UTC+05:30).
FARM_DAY = date(2026, 11, 27)

Levels = dict[str, tuple[float | None, float]]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def _farm(farm_id: int) -> Farm:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm


async def _arrange(farm_id: int, rows: Levels, *, clear_others: bool = True) -> None:
    """Direct DB arrangement: {ingredient: (reorder_level, qty_on_hand)}."""
    async with get_sessionmaker()() as db:
        if clear_others:
            await db.execute(
                update(FeedInventory)
                .where(FeedInventory.farm_id == farm_id)
                .values(reorder_level=None, qty_on_hand=0)
            )
        for ingredient, (level, qty) in rows.items():
            result = await db.execute(
                update(FeedInventory)
                .where(FeedInventory.farm_id == farm_id, FeedInventory.ingredient == ingredient)
                .values(reorder_level=level, qty_on_hand=qty)
            )
            assert getattr(result, "rowcount", 1) == 1, ingredient
        await db.commit()


async def _duties(farm_id: int) -> list[Task]:
    """Every grouped reminder of the farm, oldest first."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task)
                .where(Task.farm_id == farm_id, Task.category == "FEED_REORDER")
                .order_by(Task.id)
            )
        ).scalars()
        return list(rows)


async def _sync(farm_id: int, reference: date | None = None, **kwargs: Any) -> bool:
    async with get_sessionmaker()() as db:
        changed = await sync_feed_reorder_duty(
            db, farm_id, reference if reference is not None else today(), **kwargs
        )
        await db.commit()
        return changed


async def _sweep(farm_id: int) -> None:
    farm = await _farm(farm_id)
    async with get_sessionmaker()() as db:
        await ensure_cadence_tasks(db, farm)
        await db.commit()


async def _items(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
    resp = await client.get("/api/feeding/inventory", headers=headers)
    assert resp.status_code == 200, resp.text
    return {row["ingredient"]: row for row in resp.json()}


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return int(me.json()["id"])


async def _patch(
    client: httpx.AsyncClient, headers: dict[str, str], item_id: int, level: object
) -> httpx.Response:
    return await client.patch(
        f"/api/feeding/inventory/{item_id}", json={"reorder_level": level}, headers=headers
    )


async def _role_id(client: httpx.AsyncClient, owner: dict[str, str], code: str) -> int:
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    return int(next(role["id"] for role in team.json()["roles"] if role["code"] == code))


def _board_rows(body: dict[str, Any], *tabs: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for tab in tabs:
        rows.extend(body[tab])
    return rows


async def _insert_closed_duty(
    farm_id: int,
    *,
    status: str,
    by_user: int | None,
    at: datetime,
) -> int:
    """A grouped reminder already closed (by a person or by the app)."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="Buy feed: 1 item below its alert level",
            title_key=GROUP_KEY,
            title_args={"count": 1},
            due_date=FARM_DAY - timedelta(days=1),
            category="FEED_REORDER",
            status=status,
            auto_generated=True,
        )
        if status == "SKIPPED":
            task.skipped_by_id = by_user
            task.skipped_at = at
            task.skip_reason = "Ordered by phone" if by_user is not None else "System"
        else:
            task.completed_by_id = by_user
            task.completed_at = at
        db.add(task)
        await db.commit()
        return int(task.id)


# ---------------------------------------------------------------------------
# A. "Not again the same farm day" counts the farm's calendar, not UTC's
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("closed_at_utc", "blocks"),
    [
        # 00:00 IST on the 27th is 18:30 UTC on the 26th: the farm day starts.
        (datetime(2026, 11, 26, 18, 30, 0), True),
        # One second earlier is still the 26th on the farm.
        (datetime(2026, 11, 26, 18, 29, 59), False),
        # 23:59:59 IST on the 27th: still today.
        (datetime(2026, 11, 27, 18, 29, 59), True),
        # 00:00 IST on the 28th: tomorrow (end of the day is exclusive).
        (datetime(2026, 11, 27, 18, 30, 0), False),
        # Same UTC calendar date as the first case, but the farm's yesterday.
        (datetime(2026, 11, 26, 0, 5, 0), False),
    ],
)
@pytest.mark.parametrize("status", ["DONE", "SKIPPED"])
async def test_a_person_closure_is_honoured_for_exactly_the_farm_local_day(
    client: httpx.AsyncClient, status: str, closed_at_utc: datetime, blocks: bool
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    user_id = await _user_id(client, owner)
    await _arrange(farm_id, {MAIZE: (50.0, 0.0)})
    await _insert_closed_duty(farm_id, status=status, by_user=user_id, at=closed_at_utc)

    changed = await _sync(farm_id, FARM_DAY, timezone_name="Asia/Kolkata")

    pending = [duty for duty in await _duties(farm_id) if duty.status == "PENDING"]
    if blocks:
        assert changed is False
        assert pending == []
    else:
        assert changed is True
        assert [(duty.due_date, duty.title_args) for duty in pending] == [(FARM_DAY, {"count": 1})]


@pytest.mark.parametrize("status", ["DONE", "SKIPPED"])
async def test_a_closure_with_no_person_never_silences_the_day(
    client: httpx.AsyncClient, status: str
) -> None:
    """The app's own closure (DONE) or a system skip (the migration's) carries
    no user: stock that is low again the same day is reminded again."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {SOYA: (20.0, 5.0)})
    await _insert_closed_duty(
        farm_id, status=status, by_user=None, at=datetime(2026, 11, 27, 4, 0, 0)
    )
    assert await _sync(farm_id, FARM_DAY, timezone_name="Asia/Kolkata") is True
    assert [duty.status for duty in await _duties(farm_id)] == [status, "PENDING"]


async def test_the_farm_day_follows_the_farms_own_timezone(client: httpx.AsyncClient) -> None:
    """A farm outside India: the day boundary is its own midnight, read from
    the farm row when the caller passes no timezone."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    user_id = await _user_id(client, owner)
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(timezone="America/New_York"))
        await db.commit()
    await _arrange(farm_id, {SOYA: (20.0, 5.0)})
    # 2026-11-27 00:00 EST is 05:00 UTC. 04:59:59 UTC is the farm's 26th.
    duty_id = await _insert_closed_duty(
        farm_id, status="DONE", by_user=user_id, at=datetime(2026, 11, 27, 4, 59, 59)
    )
    assert await _sync(farm_id, FARM_DAY) is True
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.farm_id == farm_id, Task.status == "PENDING")
            .values(status="SKIPPED", skipped_at=datetime(2026, 11, 27, 6, 0), skip_reason="x")
        )
        # Move the person's closure to 05:00 UTC: the farm's 27th.
        await db.execute(
            update(Task)
            .where(Task.id == duty_id)
            .values(completed_at=datetime(2026, 11, 27, 5, 0, 0))
        )
        await db.commit()
    assert await _sync(farm_id, FARM_DAY) is False
    assert [duty.status for duty in await _duties(farm_id) if duty.status == "PENDING"] == []


async def test_a_corrupt_farm_timezone_still_keeps_the_reminder(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(timezone="Not/AZone"))
        await db.commit()
    salt = (await _items(client, owner))[SALT]
    resp = await _patch(client, owner, salt["id"], 10)
    assert resp.status_code == 200, resp.text
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})
    assert await _sync(farm_id, FARM_DAY) is False  # unchanged count: no rewrite


# ---------------------------------------------------------------------------
# B. Tenancy
# ---------------------------------------------------------------------------
async def test_one_farms_stock_and_closures_never_move_another_farms_reminder(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client)
    farm_a = int(owner_a["X-Farm-Id"])
    owner_b = await create_farm(client, owner_a, "Beta Farm")
    farm_b = int(owner_b["X-Farm-Id"])
    await _arrange(farm_a, {MAIZE: (50.0, 0.0), SOYA: (50.0, 0.0)})
    await _arrange(farm_b, {MAIZE: (50.0, 0.0)})
    assert await _sync(farm_a)
    assert await _sync(farm_b)
    [duty_b] = await _duties(farm_b)

    # Farm A's delivery recounts A only.
    a_items = await _items(client, owner_a)
    resp = await client.post(
        f"/api/feeding/inventory/{a_items[MAIZE]['id']}/add",
        json={"qty_kg": 60},
        headers=owner_a,
    )
    assert resp.status_code == 200, resp.text
    [duty_a] = await _duties(farm_a)
    assert (duty_a.status, duty_a.title_args) == ("PENDING", {"count": 1})
    assert [(d.id, d.status, d.title_args) for d in await _duties(farm_b)] == [
        (duty_b.id, "PENDING", {"count": 1})
    ]

    # Farm B's "No alerts" closes B only.
    b_items = await _items(client, owner_b)
    resp = await _patch(client, owner_b, b_items[MAIZE]["id"], None)
    assert resp.status_code == 200, resp.text
    assert [d.status for d in await _duties(farm_b)] == ["DONE"]
    assert [d.status for d in await _duties(farm_a)] == ["PENDING"]

    # Farm A's owner closes A's reminder: farm B can still be reminded today.
    done = await client.post(f"/api/tasks/{duty_a.id}/complete", headers=owner_a)
    assert done.status_code == 200, done.text
    resp = await _patch(client, owner_b, b_items[MAIZE]["id"], 50)
    assert resp.status_code == 200, resp.text
    b_duties = await _duties(farm_b)
    assert [d.status for d in b_duties] == ["DONE", "PENDING"]
    assert b_duties[-1].title_args == {"count": 1}
    # ...while farm A, closed by a person today, is not re-issued.
    resp = await _patch(client, owner_a, a_items[MAIZE]["id"], 500)
    assert resp.status_code == 200, resp.text
    assert [d.status for d in await _duties(farm_a)] == ["DONE"]


# ---------------------------------------------------------------------------
# C. The Feeder receives stock, the Manager owns the reminder
# ---------------------------------------------------------------------------
async def test_the_feeders_delivery_closes_the_managers_reminder_she_never_sees(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "F-001")
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    await _arrange(farm_id, {STOVER: (20.0, 0.0)})
    await _sweep(farm_id)
    [duty] = await _duties(farm_id)
    assert duty.assigned_role_id == await _role_id(client, owner, "MANAGER")

    for view in ("worker", "all"):
        board = await client.get("/api/tasks", params={"view": view}, headers=feeder)
        assert board.status_code == 200, board.text
        tabs = ("today", "overdue") if view == "worker" else ("today", "overdue", "upcoming")
        assert not any(
            row["category"] == "FEED_REORDER" for row in _board_rows(board.json(), *tabs)
        )
    dash = await client.get("/api/dashboard", headers=feeder)
    assert dash.status_code == 200, dash.text
    assert not any(
        row["category"] == "FEED_REORDER"
        for row in dash.json()["todays_tasks"] + dash.json()["overdue_tasks"]
    )
    manager_dash = await client.get("/api/dashboard", headers=manager)
    assert manager_dash.status_code == 200, manager_dash.text
    assert [row["id"] for row in manager_dash.json()["todays_tasks"]].count(duty.id) == 1

    # The feed crew receives the delivery (feeding.manage, unpriced).
    stover = (await _items(client, feeder))[STOVER]
    resp = await client.post(
        f"/api/feeding/inventory/{stover['id']}/add", json={"qty_kg": 25}, headers=feeder
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["below_reorder_level"] is False
    [closed] = await _duties(farm_id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    assert closed.title_args.get("system_note") == AUTO_CLOSE_NOTE
    assert closed.title_args.get("closure") == "stock"

    # Not on her history either; it is the manager's role duty.
    history = await client.get("/api/tasks", params={"view": "completed"}, headers=feeder)
    assert history.status_code == 200, history.text
    assert not any(row["category"] == "FEED_REORDER" for row in history.json()["completed"])
    mine = await client.get("/api/tasks", params={"view": "completed"}, headers=manager)
    assert mine.status_code == 200, mine.text
    assert [row["id"] for row in mine.json()["completed"]].count(closed.id) == 1


async def test_the_feeder_cannot_change_an_alert_level(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    await _arrange(farm_id, {SOYA: (50.0, 10.0)})
    soya = (await _items(client, owner))[SOYA]
    for level in (None, 5, 500):
        resp = await _patch(client, feeder, soya["id"], level)
        assert resp.status_code == 403, resp.text
    assert (await _items(client, owner))[SOYA]["reorder_level"] == 50.0
    assert await _duties(farm_id) == []


# ---------------------------------------------------------------------------
# D. Idempotency and races
# ---------------------------------------------------------------------------
async def test_sweeps_every_few_minutes_keep_one_reminder_and_write_nothing_new(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, "S-001")
    await _arrange(farm_id, {MAIZE: (50.0, 0.0), SALT: (10.0, 2.0), MINERAL: (None, 0.0)})
    await _sweep(farm_id)
    [first] = await _duties(farm_id)

    async def task_count() -> int:
        async with get_sessionmaker()() as db:
            return int(
                (
                    await db.execute(
                        select(func.count()).select_from(Task).where(Task.farm_id == farm_id)
                    )
                ).scalar_one()
            )

    before = await task_count()
    for _ in range(5):
        await _sweep(farm_id)
    assert await task_count() == before
    [again] = await _duties(farm_id)
    assert (again.id, again.status, again.title_args, again.title) == (
        first.id,
        "PENDING",
        {"count": 2},
        "Buy feed: 2 items below their alert level",
    )
    # A sync with nothing changed reports no change (the sweep commits nothing).
    assert await _sync(farm_id) is False


async def test_two_first_reminders_racing_issue_exactly_one(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {MAIZE: (10.0, 0.0)})
    first_synced = asyncio.Event()
    release_first = asyncio.Event()

    async def first() -> None:
        async with get_sessionmaker()() as db:
            assert await sync_feed_reorder_duty(db, farm_id, today())
            first_synced.set()
            await release_first.wait()
            await db.commit()

    async def second() -> None:
        await first_synced.wait()
        async with get_sessionmaker()() as db:
            await sync_feed_reorder_duty(db, farm_id, today())
            await db.commit()

    one = asyncio.create_task(first())
    two = asyncio.create_task(second())
    await first_synced.wait()
    await asyncio.sleep(0.3)
    assert not two.done()  # waiting on the per-farm reminder lock
    release_first.set()
    await asyncio.wait_for(asyncio.gather(one, two), timeout=10)

    duties = await _duties(farm_id)
    assert [(d.status, d.title_args) for d in duties] == [("PENDING", {"count": 1})]


async def test_a_sweep_issuing_while_a_restock_is_in_flight_ends_closed(
    client: httpx.AsyncClient,
) -> None:
    """The restock has written the stock but not yet synced; the sweep sees
    the committed (old) balance and issues a reminder. The restock's own sync
    must find that committed reminder and close it."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {MAIZE: (10.0, 0.0)})
    written = asyncio.Event()
    swept = asyncio.Event()

    async def restock() -> None:
        async with get_sessionmaker()() as db:
            await db.execute(
                update(FeedInventory)
                .where(FeedInventory.farm_id == farm_id, FeedInventory.ingredient == MAIZE)
                .values(qty_on_hand=20)
            )
            written.set()
            await swept.wait()
            await sync_feed_reorder_duty(db, farm_id, today())
            await db.commit()

    async def sweep() -> None:
        await written.wait()
        async with get_sessionmaker()() as db:
            assert await sync_feed_reorder_duty(db, farm_id, today())
            await db.commit()
        swept.set()

    await asyncio.wait_for(asyncio.gather(restock(), sweep()), timeout=10)
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.completed_by_id) == ("DONE", None)


# ---------------------------------------------------------------------------
# E. One low-stock rule: duty count, stock flag and SMS agree at every edge
# ---------------------------------------------------------------------------
async def test_duty_count_stock_flags_and_sms_agree_at_the_boundaries(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _membership_id(client, owner)
    async with get_sessionmaker()() as db:
        await _recipient(db, farm_id, membership_id)
    await _arrange(
        farm_id,
        {
            MAIZE: (50.0, 50.0),  # exactly at the level: not low
            SOYA: (50.0, 49.999),  # one gram under: low
            STOVER: (0.001, 0.0),  # the smallest level, empty: low
            DORB: (1_000_000.0, 999_999.999),  # the largest level: low
            MINERAL: (None, 0.0),  # no alerts, empty: never low
            SALT: (10.0, 10.001),  # one gram over: not low
            GREEN: (None, 0.0),
        },
    )
    assert await _sync(farm_id)
    [duty] = await _duties(farm_id)
    assert duty.title_args == {"count": 3}

    flags = {
        name: row["below_reorder_level"] for name, row in (await _items(client, owner)).items()
    }
    assert {name for name, low in flags.items() if low} == {SOYA, STOVER, DORB}

    provider = RecordingProvider()
    farm = await _farm(farm_id)
    async with get_sessionmaker()() as db:
        sent = await feed_reorder_daily(
            db, Settings(**DEFAULTS), provider, farm, now_local=midday(farm)
        )
    assert sent == 1
    [(_phone, message)] = provider.sent
    assert "3 feed items below their alert level (DORB, Dry jowar stover, Soya DOC)" in message


async def test_every_ingredient_low_is_one_reminder_counting_twelve(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        await db.execute(
            update(FeedInventory)
            .where(FeedInventory.farm_id == farm_id)
            .values(reorder_level=5, qty_on_hand=0)
        )
        await db.commit()
    assert await _sync(farm_id)
    [duty] = await _duties(farm_id)
    assert duty.title_args == {"count": 12}
    assert duty.title == "Buy feed: 12 items below their alert level"


def test_the_response_flag_is_derived_for_bodies_stored_before_it_existed() -> None:
    """An Idempotency-Key replay revalidates a stored FeedInventoryOut body."""
    base: dict[str, object] = {
        "id": 1,
        "ingredient": SALT,
        "category": "CONCENTRATE",
        "unit": "kg",
        "last_purchase_price_per_kg": None,
    }
    cases: Sequence[tuple[object, object, bool]] = [
        (10.0, 5.0, True),
        (10.0, 10.0, False),
        (10.0, 10.001, False),
        (None, 0.0, False),
        (0.001, 0.0, True),
    ]
    for level, qty, low in cases:
        out = FeedInventoryOut.model_validate(base | {"reorder_level": level, "qty_on_hand": qty})
        assert out.below_reorder_level is low, (level, qty)
        item = FeedInventory(reorder_level=level, qty_on_hand=qty)
        assert item.below_reorder_level is low, (level, qty)


# ---------------------------------------------------------------------------
# F. PATCH across the roles, the bounds and the ids
# ---------------------------------------------------------------------------
async def test_only_the_rations_holders_set_alert_levels(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {SOYA: (None, 30.0)})
    soya = (await _items(client, owner))[SOYA]
    refused = {
        code: await worker_headers(client, owner, code, f"{code.lower()}@farm.in")
        for code in ("FEEDER", "BUYER", "VET", "MOVER", "ACCOUNTANT", "VIEWER")
    }
    for code, headers in refused.items():
        resp = await _patch(client, headers, soya["id"], 40)
        assert resp.status_code == 403, (code, resp.text)
    assert (await _items(client, owner))[SOYA]["reorder_level"] is None
    assert await _duties(farm_id) == []

    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    resp = await _patch(client, manager, soya["id"], 40)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["reorder_level"], resp.json()["below_reorder_level"]) == (40.0, True)
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})


async def test_patch_bounds_and_the_low_flag_it_returns(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {SOYA: (None, 30.0)})
    soya = (await _items(client, owner))[SOYA]["id"]
    cases: list[tuple[object, float, bool]] = [
        (30, 30.0, False),  # a JSON integer; exactly the stock: not low
        (30.001, 30.001, True),  # one gram over the stock: low
        (0.001, 0.001, False),
        (1_000_000, 1_000_000.0, True),
        (29.999, 29.999, False),
    ]
    for sent, stored, low in cases:
        resp = await _patch(client, owner, soya, sent)
        assert resp.status_code == 200, (sent, resp.text)
        body = resp.json()
        assert (body["reorder_level"], body["below_reorder_level"]) == (stored, low), sent
        assert (await _items(client, owner))[SOYA]["reorder_level"] == stored
        pending = [d for d in await _duties(farm_id) if d.status == "PENDING"]
        assert len(pending) == (1 if low else 0), sent
    # Repeating the same absolute value is harmless.
    for _ in range(2):
        resp = await _patch(client, owner, soya, 29.999)
        assert resp.status_code == 200, resp.text
    assert [d.status for d in await _duties(farm_id)] == ["DONE", "DONE"]


@pytest.mark.parametrize("item_id", ["-1", "0", "2147483648", "999999", "abc", "1.5"])
async def test_patch_unknown_or_malformed_ids_change_nothing(
    client: httpx.AsyncClient, item_id: str
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    resp = await client.patch(
        f"/api/feeding/inventory/{item_id}", json={"reorder_level": 10}, headers=owner
    )
    assert resp.status_code in (404, 422), resp.text
    assert {row["reorder_level"] for row in (await _items(client, owner)).values()} == {None}
    assert await _duties(farm_id) == []


async def test_a_new_low_level_recounts_the_open_reminder_in_the_same_request(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {MAIZE: (50.0, 0.0), SOYA: (None, 30.0)})
    assert await _sync(farm_id)
    [opened] = await _duties(farm_id)
    soya = (await _items(client, owner))[SOYA]["id"]
    resp = await _patch(client, owner, soya, 100)
    assert resp.status_code == 200, resp.text
    [duty] = await _duties(farm_id)
    assert (duty.id, duty.status, duty.title_args) == (opened.id, "PENDING", {"count": 2})
    assert duty.title == "Buy feed: 2 items below their alert level"
    assert duty.due_date == opened.due_date


# ---------------------------------------------------------------------------
# G. The other stock paths
# ---------------------------------------------------------------------------
async def test_cancel_and_replace_of_dry_roughage_keeps_the_reminder_in_step(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {STOVER: (20.0, 25.0)})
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
    assert [d.status for d in await _duties(farm_id)] == ["PENDING"]  # 15 kg < 20 kg

    # Really 3 kg, not 10: the stover is back at 22 kg, above its level.
    replaced = await client.post(
        f"/api/feeding/records/{dispensed.json()['id']}/void",
        json={
            "reason": "Typed 10 for 3",
            "replacement": {
                "bucket": "QUARANTINE",
                "shift": "MORNING",
                "recipe_code": "DRY_ROUGHAGE_ONLY",
                "qty_kg": 3,
            },
        },
        headers=owner,
    )
    assert replaced.status_code == 200, replaced.text
    assert (await _items(client, owner))[STOVER]["qty_on_hand"] == 22.0
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.completed_by_id) == ("DONE", None)


async def test_a_purchase_correction_that_raises_the_quantity_closes_the_reminder(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _arrange(farm_id, {SOYA: (50.0, 0.0)})
    soya = (await _items(client, owner))[SOYA]
    bought = await client.post(
        f"/api/feeding/inventory/{soya['id']}/add",
        json={"qty_kg": 30, "price_per_kg": 40},
        headers=owner,
    )
    assert bought.status_code == 200, bought.text
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})

    ledger = await client.get("/api/finance", params={"category": "FEED"}, headers=owner)
    assert ledger.status_code == 200, ledger.text
    txn = next(row for row in ledger.json()["transactions"] if row["category"] == "FEED")
    corrected = await client.post(
        f"/api/finance/transactions/{txn['id']}/correct",
        json={
            "date": txn["date"],
            "type": "EXPENSE",
            "category": "FEED",
            "amount": 2400,
            "feed_quantity_kg": 60,
            "reason": "Bill said 60 kg",
        },
        headers=owner,
    )
    assert corrected.status_code == 201, corrected.text
    assert (await _items(client, owner))[SOYA]["qty_on_hand"] == 60.0
    [closed] = await _duties(farm_id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)


async def test_a_refused_mix_leaves_no_reminder(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # Maize would drop below its level, but soya is missing: the mix is refused.
    await _arrange(farm_id, {MAIZE: (499.0, 500.0)})
    mixed = await client.post(
        "/api/feeding/mix",
        json={"recipe_code": "MAINTENANCE_75_25", "batch_kg": 100},
        headers=owner,
    )
    assert mixed.status_code == 400, mixed.text
    assert (await _items(client, owner))[MAIZE]["qty_on_hand"] == 500.0
    assert await _duties(farm_id) == []


async def test_the_reminder_never_touches_lookalike_or_legacy_duties(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manual = await client.post(
        "/api/tasks",
        json={
            "title": "Buy feed: 2 items below their alert level",
            "due_date": today().isoformat(),
            "category": "FEED",
        },
        headers=owner,
    )
    assert manual.status_code == 201, manual.text
    async with get_sessionmaker()() as db:
        legacy = Task(
            farm_id=farm_id,
            title="Reorder Salt: 0 kg on hand (reorder level 100 kg)",
            title_key="feed_reorder",
            title_args={"ingredient": SALT, "qty_on_hand": 0.0, "reorder_level": 100.0},
            due_date=today(),
            category="FEED",
            auto_generated=True,
        )
        db.add(legacy)
        await db.commit()
        legacy_id = int(legacy.id)

    await _arrange(farm_id, {SALT: (10.0, 0.0)})
    assert await _sync(farm_id)
    await _arrange(farm_id, {SALT: (10.0, 20.0)})
    assert await _sync(farm_id)
    [duty] = await _duties(farm_id)
    assert duty.status == "DONE"
    manual_id = int(manual.json()["id"])
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task.id, Task.status).where(Task.id.in_((manual_id, legacy_id)))
            )
        ).all()
    assert sorted((int(task_id), str(status)) for task_id, status in rows) == sorted(
        [(manual_id, "PENDING"), (legacy_id, "PENDING")]
    )


# ---------------------------------------------------------------------------
# H. The migration over a realistic pre-upgrade farm, both directions
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("feeding_05_independent_migration", path)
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


def _tasks(connection: Connection, ids: dict[str, int]) -> dict[str, tuple[Any, ...]]:
    out: dict[str, tuple[Any, ...]] = {}
    for name, task_id in ids.items():
        out[name] = tuple(
            connection.execute(
                text(
                    "SELECT category, status, skip_reason, skipped_by_id, verification_note, "
                    "rejected_by_id FROM tasks WHERE id = :id"
                ),
                {"id": task_id},
            ).one()
        )
    return out


def _legacy_task(
    connection: Connection,
    farm_id: int,
    *,
    category: str,
    status: str,
    title_key: str | None,
    title: str = "Reorder Salt: 0 kg on hand (reorder level 100 kg)",
    user_id: int | None = None,
    rejected: bool = False,
) -> int:
    columns = {
        "farm_id": farm_id,
        "title": title,
        "title_key": title_key,
        "due": date(2026, 11, 20),
        "status": status,
        "category": category,
        "completed_by": user_id if status == "DONE" else None,
        "skipped_by": user_id if status == "SKIPPED" else None,
        "skip_reason": "Bought on Monday" if status == "SKIPPED" else None,
        "rejected_by": user_id if rejected else None,
        "note": "Count the bags again" if rejected else None,
    }
    completed_at = "timezone('UTC', now())" if status == "DONE" else "NULL"
    skipped_at = "timezone('UTC', now())" if status == "SKIPPED" else "NULL"
    rejected_at = "timezone('UTC', now())" if rejected else "NULL"
    return int(
        connection.execute(
            text(
                "INSERT INTO tasks (farm_id, title, title_key, title_args, due_date, status, "
                "category, auto_generated, completed_by_id, completed_at, skipped_by_id, "
                "skipped_at, skip_reason, rejected_by_id, rejected_at, verification_note) "
                "VALUES (:farm_id, :title, :title_key, CAST('{}' AS jsonb), :due, :status, "
                f":category, true, :completed_by, {completed_at}, :skipped_by, {skipped_at}, "
                f":skip_reason, :rejected_by, {rejected_at}, :note) RETURNING id"
            ),
            columns,
        ).scalar_one()
    )


async def test_the_migration_over_a_pre_upgrade_farm_then_the_first_sync(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_a = int(owner["X-Farm-Id"])
    farm_b = int((await create_farm(client, owner, "Beta Farm"))["X-Farm-Id"])
    user_id = await _user_id(client, owner)
    manager_role = await _role_id(client, owner, "MANAGER")

    # Farm A as the previous release left it after some months of use:
    # {ingredient: (reorder_level, qty_on_hand)}; prices are all NULL.
    farm_a_rows: Levels = {
        GREEN: (100, 0),  # never stocked -> NULL
        HAULMS: (100, 0),  # never stocked, no recipe -> NULL
        STOVER: (100, 0),  # never stocked -> NULL
        MAIZE: (100, 250),  # stocked, plenty -> unchanged
        SOYA: (100, 40),  # stocked, low -> unchanged
        MINERAL: (100, 3),  # stocked mineral -> 10 (still low)
        SALT: (100, 0.5),  # stocked salt -> 10 (still low)
        LIMESTONE: (100, 20),  # not in the spec's pair -> unchanged (low)
        AMMONIUM: (100, 0),  # never stocked -> NULL
        DORB: (100.001, 0),  # not the seeded value -> unchanged (low)
        DDGS: (40, 0),  # a level nobody seeded -> unchanged (low)
        MUSTARD: (None, 0),  # already no alerts -> unchanged
    }
    farm_b_rows: Levels = {
        MINERAL: (100, 0),  # never stocked mineral -> NULL, not 10
        SALT: (100, 12),  # stocked salt -> 10 (not low)
        MAIZE: (100, 0),  # never stocked -> NULL
    }

    def arrange(connection: Connection) -> dict[str, int]:
        for farm_id, rows in ((farm_a, farm_a_rows), (farm_b, farm_b_rows)):
            for name, (level, qty) in rows.items():
                connection.execute(
                    text(
                        "UPDATE feed_inventory SET reorder_level = :l, qty_on_hand = :q, "
                        "last_purchase_price_per_kg = NULL WHERE farm_id = :f AND ingredient = :i"
                    ),
                    {"l": level, "q": qty, "f": farm_id, "i": name},
                )
        return {
            "legacy_pending": _legacy_task(
                connection, farm_a, category="FEED", status="PENDING", title_key="feed_reorder"
            ),
            "legacy_rejected": _legacy_task(
                connection,
                farm_a,
                category="FEED",
                status="PENDING",
                title_key="feed_reorder",
                user_id=user_id,
                rejected=True,
            ),
            "legacy_other_farm": _legacy_task(
                connection, farm_b, category="FEED", status="PENDING", title_key="feed_reorder"
            ),
            "legacy_done": _legacy_task(
                connection,
                farm_a,
                category="FEED",
                status="DONE",
                title_key="feed_reorder",
                user_id=user_id,
            ),
            "legacy_skipped": _legacy_task(
                connection,
                farm_a,
                category="FEED",
                status="SKIPPED",
                title_key="feed_reorder",
                user_id=user_id,
            ),
            "manual_lookalike": _legacy_task(
                connection,
                farm_a,
                category="FEED",
                status="PENDING",
                title_key=None,
                title="Reorder Salt: buy 2 bags",
            ),
            "other_category": _legacy_task(
                connection, farm_a, category="CLEANING", status="PENDING", title_key="feed_reorder"
            ),
            "routine": _legacy_task(
                connection,
                farm_a,
                category="FEED",
                status="PENDING",
                title_key="morning_feed_routine",
                title="Morning routine",
            ),
        }

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            # Back to the previous release's schema and seeded 100 kg levels.
            await connection.run_sync(_run, "downgrade")
            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_tasks, ids)

            await connection.run_sync(_run, "upgrade")
            levels_a = await connection.run_sync(_levels, farm_a)
            assert levels_a == {
                GREEN: None,
                HAULMS: None,
                STOVER: None,
                MAIZE: 100.0,
                SOYA: 100.0,
                MINERAL: 10.0,
                SALT: 10.0,
                LIMESTONE: 100.0,
                AMMONIUM: None,
                DORB: 100.001,
                DDGS: 40.0,
                MUSTARD: None,
            }
            levels_b = await connection.run_sync(_levels, farm_b)
            assert (levels_b[MINERAL], levels_b[SALT], levels_b[MAIZE]) == (None, 10.0, None)

            after = await connection.run_sync(_tasks, ids)
            replaced = (
                "FEED",
                "SKIPPED",
                "Replaced by one grouped stock reminder",
                None,
                None,
                None,
            )
            assert after["legacy_pending"] == replaced
            # A rejected (sent-back) reminder: its rejection is cleared, as the
            # tasks CHECKs require of a non-pending row.
            assert after["legacy_rejected"] == replaced
            assert after["legacy_other_farm"] == replaced
            for untouched in (
                "legacy_done",
                "legacy_skipped",
                "manual_lookalike",
                "other_category",
                "routine",
            ):
                assert after[untouched] == before[untouched], untouched

            # The first sync after the upgrade: one grouped reminder for the
            # Farm Manager, counting what is still below its level.
            session = AsyncSession(bind=connection, expire_on_commit=False)
            try:
                assert await sync_feed_reorder_duty(session, farm_a, FARM_DAY)
                assert await sync_feed_reorder_duty(session, farm_b, FARM_DAY) is False
                grouped = (
                    (
                        await session.execute(
                            select(Task).where(
                                Task.farm_id.in_((farm_a, farm_b)),
                                Task.category == "FEED_REORDER",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                # SOYA, MINERAL, SALT, LIMESTONE, DORB, DDGS.
                assert [(t.farm_id, t.status, t.title_args) for t in grouped] == [
                    (farm_a, "PENDING", {"count": 6})
                ]
                assert grouped[0].assigned_role_id == manager_role
                grouped_id = int(grouped[0].id)
            finally:
                await session.close()

            # Downgrade: the open grouped reminder is skipped and kept as FEED
            # history; only rows still in a state the upgrade produced revert.
            await connection.run_sync(_run, "downgrade")
            down = await connection.run_sync(_tasks, {"grouped": grouped_id})
            assert down["grouped"][:3] == (
                "FEED",
                "SKIPPED",
                "Older release reminds per ingredient",
            )
            down_a = await connection.run_sync(_levels, farm_a)
            assert down_a == {
                GREEN: 100.0,
                HAULMS: 100.0,
                STOVER: 100.0,
                MAIZE: 100.0,
                SOYA: 100.0,
                MINERAL: 100.0,
                SALT: 100.0,
                LIMESTONE: 100.0,
                AMMONIUM: 100.0,
                DORB: 100.001,
                DDGS: 40.0,
                MUSTARD: 100.0,
            }
            down_b = await connection.run_sync(_levels, farm_b)
            assert (down_b[MINERAL], down_b[SALT], down_b[MAIZE]) == (100.0, 100.0, 100.0)
            legacy_after_down = await connection.run_sync(_tasks, ids)
            assert legacy_after_down["legacy_pending"][1] == "SKIPPED"

            # And up again, ending in the same levels as the first upgrade.
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_levels, farm_a) == levels_a
        finally:
            await transaction.rollback()
