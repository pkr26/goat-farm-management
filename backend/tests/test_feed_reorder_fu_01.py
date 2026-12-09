"""feed-reorder-fu-01: the Buy-feed reminder says why the app closed it; the
feed-reorder SMS and the upgrade's notes match what happened.

1. The app closes the Farm Manager's one pending FEED_REORDER duty whenever
   nothing is below its alert level, for ANY cause, and it used to store the
   note 'Stock is above the alert level'. When the owner turns off the alert
   of Salt (10 kg level, 0 kg in stock), the duty closed with that note and
   the manager's Completed tab told him the stock was fine at 0 kg. Now each
   closure records its cause in title_args: 'stock' (a delivery, a mix, a
   cancelled dispense, a purchase correction, the sweep) with the neutral
   note 'Nothing is below its alert level', or 'alert_level' (PATCH
   /api/feeding/inventory/{item_id}) with 'Closed after an alert level was
   changed or turned off'.
2. The FEED_REORDER SMS reads in the alert-level wording and the right
   number: '1 feed item below its alert level (Salt)'.
3. Revision e9c1a3b5d7f2 turns off the seeded 100 kg alert of an ingredient
   with no stock and no priced purchase on record. A delivery received
   without a price leaves no such record, so a feed received unpriced and
   since used up lost its alert silently. The data effect is unchanged; the
   migration log now names every ingredient it turned off, per farm.
4. Revision 424858f3be22's downgrade removed feeding.rations from every role,
   but its upgrade grants it back only to Farm Manager rows: a custom role the
   owner had granted it lost it over a rollback and re-upgrade. The downgrade
   now takes it only from the rows the upgrade gives it back to.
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
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text, update

from app.core.config import Settings
from app.db import get_engine, get_sessionmaker
from app.models import Farm, FeedInventory, Task, Transaction
from app.permissions import PERMISSIONS, ROLE_PRESETS
from app.services import feed_reorder
from app.services.feed_reorder import sync_feed_reorder_duty
from app.services.notifications import feed_reorder_daily
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .test_feeding_extended import worker_headers
from .test_notifications import DEFAULTS, RecordingProvider, _membership_id, _recipient, midday

GROUP_KEY = "feed_reorder_group"
# Spec text, pinned literally.
STOCK_NOTE = "Nothing is below its alert level"
LEVEL_NOTE = "Closed after an alert level was changed or turned off"
OLD_NOTE = "Stock is above the alert level"
SALT = "Salt"
MAIZE = "Crushed maize"
SOYA = "Soya DOC"
MINERAL = "Mineral mix"
HAULMS = "Groundnut haulms"
FEED_MIGRATION = "e9c1a3b5d7f2_grouped_feed_reorder_duty.py"
FEED_REVISION = "e9c1a3b5d7f2"
FEED_PARENT = "b8e4d2f6a1c3"
RATIONS_MIGRATION = "424858f3be22_feeding_rations_permission.py"
RATIONS_REVISION = "424858f3be22"
RATIONS_PARENT = "7c3a5e9b1d24"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def _items(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
    resp = await client.get("/api/feeding/inventory", headers=headers)
    assert resp.status_code == 200, resp.text
    return {row["ingredient"]: row for row in resp.json()}


async def _set_rows(farm_id: int, **levels: tuple[float | None, float]) -> None:
    """Direct arrangement: {ingredient: (reorder_level, qty_on_hand)}."""
    async with get_sessionmaker()() as db:
        for ingredient, (level, qty) in levels.items():
            await db.execute(
                update(FeedInventory)
                .where(FeedInventory.farm_id == farm_id, FeedInventory.ingredient == ingredient)
                .values(reorder_level=level, qty_on_hand=qty)
            )
        await db.commit()


async def _duties(farm_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(Task)
            .where(Task.farm_id == farm_id, Task.title_key == GROUP_KEY)
            .order_by(Task.id)
        )
        return list(rows.scalars())


async def _patch_level(
    client: httpx.AsyncClient, headers: dict[str, str], item_id: int, level: float | None
) -> httpx.Response:
    return await client.patch(
        f"/api/feeding/inventory/{item_id}", json={"reorder_level": level}, headers=headers
    )


async def _salt_low(client: httpx.AsyncClient) -> tuple[dict[str, str], int, int]:
    """The spec's farm: Salt has a 10 kg alert level and 0 kg in stock, so
    the Farm Manager holds one pending Buy-feed duty for it."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    salt = (await _items(client, owner))[SALT]
    assert salt["qty_on_hand"] == 0.0
    resp = await _patch_level(client, owner, salt["id"], 10)
    assert resp.status_code == 200, resp.text
    assert resp.json()["below_reorder_level"] is True
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})
    return owner, farm_id, int(salt["id"])


def _assert_closed_by_the_app(duty: Task) -> None:
    assert duty.status == "DONE"
    assert duty.completed_by_id is None
    assert duty.completed_at is not None
    assert duty.skip_reason is None


# ---------------------------------------------------------------------------
# 1. The closing note says why the app closed the reminder
# ---------------------------------------------------------------------------
def test_the_closure_notes_are_the_spec_text() -> None:
    assert feed_reorder.FEED_REORDER_AUTO_CLOSE_NOTE == STOCK_NOTE
    assert getattr(feed_reorder, "FEED_REORDER_LEVEL_CLOSE_NOTE", None) == LEVEL_NOTE


async def test_turning_off_the_only_low_alert_closes_with_the_alert_level_note(
    client: httpx.AsyncClient,
) -> None:
    """Salt at 0 kg with its alert turned off is not 'above the alert level':
    the closure says an alert level was changed or turned off."""
    owner, farm_id, salt_id = await _salt_low(client)
    manager = await worker_headers(client, owner, "MANAGER", "fu01-manager@farm.in")

    resp = await _patch_level(client, owner, salt_id, None)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["qty_on_hand"], resp.json()["below_reorder_level"]) == (0.0, False)

    [duty] = await _duties(farm_id)
    _assert_closed_by_the_app(duty)
    assert duty.title_args == {"count": 1, "system_note": LEVEL_NOTE, "closure": "alert_level"}
    assert OLD_NOTE not in json.dumps(duty.title_args)

    # What the manager's Completed tab reads.
    history = await client.get("/api/tasks", params={"view": "completed"}, headers=manager)
    assert history.status_code == 200, history.text
    [row] = [r for r in history.json()["completed"] if r["id"] == duty.id]
    assert row["title_args"]["closure"] == "alert_level"
    assert row["title_args"]["system_note"] == LEVEL_NOTE
    assert OLD_NOTE not in history.text


async def test_lowering_a_level_under_the_stock_closes_with_the_alert_level_note(
    client: httpx.AsyncClient,
) -> None:
    """Changed, not turned off: maize at 20 kg under a 50 kg level, lowered to
    10 kg. Nothing is low any more because of the edit, not a delivery."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _set_rows(farm_id, **{MAIZE: (None, 20.0)})
    maize = (await _items(client, owner))[MAIZE]
    assert (await _patch_level(client, owner, maize["id"], 50)).status_code == 200
    [pending] = await _duties(farm_id)
    assert pending.status == "PENDING"

    assert (await _patch_level(client, owner, maize["id"], 10)).status_code == 200
    [duty] = await _duties(farm_id)
    _assert_closed_by_the_app(duty)
    assert duty.title_args["closure"] == "alert_level"
    assert duty.title_args["system_note"] == LEVEL_NOTE


async def test_a_restock_that_clears_the_last_low_item_closes_with_the_stock_note(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id, salt_id = await _salt_low(client)
    resp = await client.post(
        f"/api/feeding/inventory/{salt_id}/add", json={"qty_kg": 25}, headers=owner
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["below_reorder_level"] is False

    [duty] = await _duties(farm_id)
    _assert_closed_by_the_app(duty)
    assert duty.title_args == {"count": 1, "system_note": STOCK_NOTE, "closure": "stock"}


async def test_an_alert_edit_that_leaves_something_low_only_recounts(
    client: httpx.AsyncClient,
) -> None:
    """Turning off one of two low alerts keeps the reminder open for the
    other: no closure, no note."""
    owner, farm_id, salt_id = await _salt_low(client)
    soya = (await _items(client, owner))[SOYA]
    assert (await _patch_level(client, owner, soya["id"], 50)).status_code == 200
    [duty] = await _duties(farm_id)
    assert duty.title_args == {"count": 2}

    assert (await _patch_level(client, owner, salt_id, None)).status_code == 200
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})


async def test_sync_records_the_cause_it_is_given_and_defaults_to_stock(
    client: httpx.AsyncClient,
) -> None:
    """The service: the stock paths (and the sweep) use the default."""
    cases = (("stock", STOCK_NOTE), ("alert_level", LEVEL_NOTE), (None, STOCK_NOTE))
    for index, (closed_by, note) in enumerate(cases):
        owner = await owner_with_farm(client, email=f"fu01-sync-{index}@farm.in")
        farm_id = int(owner["X-Farm-Id"])
        await _set_rows(farm_id, **{SALT: (10.0, 0.0)})
        async with get_sessionmaker()() as db:
            assert await sync_feed_reorder_duty(db, farm_id, today())
            await db.commit()
        await _set_rows(farm_id, **{SALT: (10.0, 10.0)})
        async with get_sessionmaker()() as db:
            if closed_by is None:
                assert await sync_feed_reorder_duty(db, farm_id, today())
            elif closed_by == "stock":
                assert await sync_feed_reorder_duty(db, farm_id, today(), closed_by="stock")
            else:
                assert await sync_feed_reorder_duty(db, farm_id, today(), closed_by="alert_level")
            await db.commit()
        [duty] = await _duties(farm_id)
        _assert_closed_by_the_app(duty)
        assert duty.title_args["system_note"] == note, closed_by
        assert duty.title_args["closure"] == (closed_by or "stock"), closed_by


# ---------------------------------------------------------------------------
# 2. The feeding.rations label names alert levels and the void's real rule
# ---------------------------------------------------------------------------
def test_the_feeding_rations_label_names_alert_levels() -> None:
    labels = dict(PERMISSIONS)
    assert labels["feeding.rations"] == (
        "Set pen daily rations and feed-stock alert levels; with Record dispensing, "
        "correct any feeding entry"
    )
    # 'Record dispensing' is the start of feeding.manage's own label: the
    # label names the permission a cancel or correction also needs.
    assert labels["feeding.manage"].startswith("Record dispensing")
    manager = next(p for p in ROLE_PRESETS if p["code"] == "MANAGER")
    assert {"feeding.rations", "feeding.manage"} <= set(manager["permissions"])


# ---------------------------------------------------------------------------
# 3. The SMS speaks of alert levels, singular for one item
# ---------------------------------------------------------------------------
async def _sms_for(client: httpx.AsyncClient, **levels: tuple[float | None, float]) -> str:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _membership_id(client, owner)
    async with get_sessionmaker()() as db:
        await _recipient(db, farm_id, membership_id)
        await db.commit()
    await _set_rows(farm_id, **levels)
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        provider = RecordingProvider()
        sent = await feed_reorder_daily(
            db, Settings(**DEFAULTS), provider, farm, now_local=midday(farm)
        )
    assert sent == 1
    [(_phone, message)] = provider.sent
    return message


async def test_the_sms_for_one_item_is_singular(client: httpx.AsyncClient) -> None:
    message = await _sms_for(client, **{SALT: (10.0, 0.0)})
    assert message == "Herdly: 1 feed item below its alert level (Salt). Order feed."


async def test_the_sms_for_two_items_is_plural(client: httpx.AsyncClient) -> None:
    message = await _sms_for(client, **{SALT: (10.0, 0.0), SOYA: (50.0, 20.0)})
    assert message == "Herdly: 2 feed items below their alert level (Salt, Soya DOC). Order feed."


# ---------------------------------------------------------------------------
# 4. e9c1a3b5d7f2 names the alerts it turns off, per farm
# ---------------------------------------------------------------------------
def _load(file_name: str, module_name: str) -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / file_name
    spec = spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, file_name: str, direction: str) -> None:
    migration = _load(file_name, f"fu01_{direction}_{file_name.split('_')[0]}")
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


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


def _levels(connection: Connection, farm_id: int) -> dict[str, float | None]:
    return {
        str(name): (None if level is None else float(level))
        for name, level in connection.execute(
            text("SELECT ingredient, reorder_level FROM feed_inventory WHERE farm_id = :f"),
            {"f": farm_id},
        )
    }


async def test_the_upgrade_names_the_unpriced_used_up_feed_whose_alert_it_turns_off(
    client: httpx.AsyncClient, migration_log: _Records
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # The crew received salt without a price (only finance.manage prices a
    # delivery since ui-bug-03): no last price, no ledger row.
    salt = (await _items(client, owner))[SALT]
    received = await client.post(
        f"/api/feeding/inventory/{salt['id']}/add", json={"qty_kg": 5}, headers=owner
    )
    assert received.status_code == 200, received.text
    async with get_sessionmaker()() as db:
        ledger = await db.execute(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.feed_inventory_id == salt["id"])
        )
        assert ledger.scalar_one() == 0

    def arrange(connection: Connection) -> None:
        # As the previous release left it: the seeded 100 kg level on every
        # row; the salt is used up; haulms were bought priced and used up;
        # soya is in stock.
        connection.execute(
            text(
                "UPDATE feed_inventory SET reorder_level = 100, qty_on_hand = 0, "
                "last_purchase_price_per_kg = NULL WHERE farm_id = :f"
            ),
            {"f": farm_id},
        )
        connection.execute(
            text(
                "UPDATE feed_inventory SET last_purchase_price_per_kg = 18 "
                "WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": farm_id, "i": HAULMS},
        )
        connection.execute(
            text(
                "UPDATE feed_inventory SET qty_on_hand = 35 WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": farm_id, "i": SOYA},
        )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(arrange)
            before = await connection.run_sync(_levels, farm_id)
            await connection.run_sync(_run, FEED_MIGRATION, "upgrade")
            after = await connection.run_sync(_levels, farm_id)

            # The data effect is unchanged: the unpriced, used-up salt loses
            # its alert like a feed never bought; priced haulms and stocked
            # soya keep theirs.
            turned_off = sorted(name for name, level in after.items() if level is None)
            assert SALT in turned_off
            assert after[HAULMS] == 100.0 and after[SOYA] == 100.0
            assert all(before[name] == 100.0 for name in turned_off)

            report = "\n".join(migration_log.messages)
            lines = [line for line in migration_log.messages if f"farm_id={farm_id}:" in line]
            assert len(lines) == 1, report
            [line] = lines
            for name in turned_off:
                assert name in line, (name, line)
            assert HAULMS not in line and SOYA not in line
            # The count line is still there, for every farm together.
            assert "never-stocked ingredients lose the seeded 100 kg level: " in report
        finally:
            await transaction.rollback()


async def test_the_feed_revision_still_renders_offline() -> None:
    """`alembic upgrade --sql` renders the same statement, with no RETURNING
    (an offline script has no rows to log)."""

    def render() -> str:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "upgrade",
                f"{FEED_PARENT}:{FEED_REVISION}",
                "--sql",
            ],
            cwd=BACKEND_DIR,
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "GOATFARM_MIGRATION_WRITES_QUIESCED": "true"},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    up = await asyncio.to_thread(render)
    assert "UPDATE feed_inventory SET reorder_level = NULL" in up
    assert "RETURNING" not in up


# ---------------------------------------------------------------------------
# 5. 424858f3be22's downgrade keeps the owner's own grants
# ---------------------------------------------------------------------------
def _permissions(connection: Connection, role_id: int) -> tuple[list[str], int]:
    raw, revision = connection.execute(
        text("SELECT permissions, revision FROM roles WHERE id = :id"), {"id": role_id}
    ).one()
    decoded = json.loads(raw) if isinstance(raw, str) else raw
    return list(decoded), int(revision)


async def test_a_rollback_and_re_upgrade_keeps_a_custom_roles_rations(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    team = (await client.get("/api/team", headers=owner)).json()
    manager_id = next(role["id"] for role in team["roles"] if role["code"] == "MANAGER")
    # The owner grants ration setting to a custom role in the role editor.
    created = await client.post(
        "/api/team/roles",
        json={"name": "Ration planner", "permissions": ["feeding.view", "feeding.rations"]},
        headers=owner,
    )
    assert created.status_code in (200, 201), created.text
    custom_id = int(created.json()["id"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            manager_before = await connection.run_sync(_permissions, manager_id)
            custom_before = await connection.run_sync(_permissions, custom_id)
            assert "feeding.rations" in manager_before[0]
            assert "feeding.rations" in custom_before[0]

            await connection.run_sync(_run, RATIONS_MIGRATION, "downgrade")
            manager_down = await connection.run_sync(_permissions, manager_id)
            assert "feeding.rations" not in manager_down[0]
            assert manager_down[1] == manager_before[1] + 1
            # The older release tolerates the code on a custom role (its role
            # output and editor skip codes it does not know).
            assert await connection.run_sync(_permissions, custom_id) == custom_before

            await connection.run_sync(_run, RATIONS_MIGRATION, "upgrade")
            manager_again = await connection.run_sync(_permissions, manager_id)
            # Granted again (appended at the end, as the upgrade does).
            assert sorted(manager_again[0]) == sorted(manager_before[0])
            assert manager_again[1] == manager_before[1] + 2
            assert await connection.run_sync(_permissions, custom_id) == custom_before
        finally:
            await transaction.rollback()


async def test_a_rollback_keeps_rations_on_a_manager_the_upgrade_would_not_regrant(
    client: httpx.AsyncClient,
) -> None:
    """A Farm Manager the owner took off crew feeding work but left ration
    setting: the upgrade grants only Managers holding feeding.manage, so the
    downgrade leaves this one alone and the round trip keeps the owner's
    choice."""
    owner = await owner_with_farm(client)
    team = (await client.get("/api/team", headers=owner)).json()
    manager = next(role for role in team["roles"] if role["code"] == "MANAGER")
    edited = await client.put(
        f"/api/team/roles/{manager['id']}",
        json={
            "name": manager["name"],
            "description": manager["description"],
            "permissions": [p for p in manager["permissions"] if p != "feeding.manage"],
            "expected_revision": manager["revision"],
        },
        headers=owner,
    )
    assert edited.status_code == 200, edited.text
    assert "feeding.rations" in edited.json()["permissions"]
    assert "feeding.manage" not in edited.json()["permissions"]

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = await connection.run_sync(_permissions, int(manager["id"]))
            await connection.run_sync(_run, RATIONS_MIGRATION, "downgrade")
            assert await connection.run_sync(_permissions, int(manager["id"])) == before
            await connection.run_sync(_run, RATIONS_MIGRATION, "upgrade")
            assert await connection.run_sync(_permissions, int(manager["id"])) == before
        finally:
            await transaction.rollback()
