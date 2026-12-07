"""feed-reorder-fu-01, independent tester (verification round 1).

Aimed at what the implementer's own file (test_feed_reorder_fu_01.py) does
not pin:

- the spec scenario driven by the Farm Manager's own login, read back from his
  Completed tab, with nothing anywhere saying the stock is above its level;
- every stock path (a Feeder's unpriced delivery, a cancelled dry-roughage
  dispense, a raised feed-purchase correction, the cadence sweep) records the
  cause 'stock'; only the alert-level PATCH records 'alert_level';
- the cause follows whichever change emptied the low set, in both orders;
- a reminder issued after an alert-level closure starts clean and closes on
  its own cause; repeat PATCHes and sweeps never rewrite the closed row;
- a manager's own Done is never given an app note; a Feeder's refused PATCH
  leaves the reminder open; another farm's PATCH never closes this farm's;
- the SMS after an alert is turned off names only what is still low;
- the catalogue label as the team page serves it and as docs/authentication.md
  quotes it;
- revision e9c1a3b5d7f2's per-farm report over several farms and every
  neighbouring row state, through upgrade, downgrade and re-upgrade;
- revision 424858f3be22's downgrade over a realistic multi-farm roster (preset,
  owner-granted Feeder, custom, tombstoned rows), repeated, then re-upgraded,
  and its offline (--sql) rendering.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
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
from sqlalchemy import Connection, select, text, update

from app.core.config import Settings
from app.db import get_engine, get_sessionmaker
from app.models import Farm, FeedInventory, Task
from app.services.cadence import ensure_cadence_tasks
from app.services.notifications import feed_reorder_daily

from .conftest import BACKEND_DIR, owner_with_farm
from .test_feeding_extended import make_animal, worker_headers
from .test_notifications import DEFAULTS, RecordingProvider, _membership_id, _recipient, midday

GROUP_KEY = "feed_reorder_group"
STOCK_NOTE = "Nothing is below its alert level"
LEVEL_NOTE = "Closed after an alert level was changed or turned off"
RATIONS_LABEL = (
    "Set pen daily rations and feed-stock alert levels; with Record dispensing, "
    "correct any feeding entry"
)
ABOVE = re.compile(r"above the alert level|above its alert level", re.IGNORECASE)

SALT = "Salt"
SOYA = "Soya DOC"
STOVER = "Dry jowar stover"
MAIZE = "Crushed maize"
HAULMS = "Groundnut haulms"
DORB = "DORB"
MINERAL = "Mineral mix"

FEED_MIGRATION = "e9c1a3b5d7f2_grouped_feed_reorder_duty.py"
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


async def _clear_all_levels(farm_id: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(FeedInventory).where(FeedInventory.farm_id == farm_id).values(reorder_level=None)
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


async def _patch(
    client: httpx.AsyncClient, headers: dict[str, str], item_id: int, level: float | None
) -> httpx.Response:
    return await client.patch(
        f"/api/feeding/inventory/{item_id}", json={"reorder_level": level}, headers=headers
    )


async def _restock(
    client: httpx.AsyncClient, headers: dict[str, str], item_id: int, qty: float
) -> httpx.Response:
    return await client.post(
        f"/api/feeding/inventory/{item_id}/add", json={"qty_kg": qty}, headers=headers
    )


async def _sweep(farm_id: int) -> None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await ensure_cadence_tasks(db, farm)
        await db.commit()


async def _farm(
    client: httpx.AsyncClient, email: str, farm_name: str = "Alpha Farm"
) -> tuple[dict[str, str], int]:
    """A farm with one goat (the cadence sweep skips a farm with no active
    animal) and every alert off, so only what a test sets is low."""
    owner = await owner_with_farm(client, email=email, farm_name=farm_name)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, f"FU-{farm_name[-1]}01")
    await _clear_all_levels(farm_id)
    return owner, farm_id


async def _salt_pending(
    client: httpx.AsyncClient, owner: dict[str, str], farm_id: int
) -> dict[str, dict[str, Any]]:
    """Salt with a 10 kg level at 0 kg (via the PATCH): one pending reminder."""
    items = await _items(client, owner)
    assert items[SALT]["qty_on_hand"] == 0.0
    resp = await _patch(client, owner, items[SALT]["id"], 10)
    assert resp.status_code == 200, resp.text
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})
    return items


def _closed_by_app(duty: Task, closure: str) -> None:
    assert duty.status == "DONE", duty.status
    assert duty.completed_by_id is None
    assert duty.completed_at is not None
    assert duty.skip_reason is None
    note = LEVEL_NOTE if closure == "alert_level" else STOCK_NOTE
    assert duty.title_args.get("closure") == closure, duty.title_args
    assert duty.title_args.get("system_note") == note, duty.title_args
    assert not ABOVE.search(json.dumps(duty.title_args))


# ---------------------------------------------------------------------------
# 1. The spec scenario, by the Farm Manager himself
# ---------------------------------------------------------------------------
async def test_the_manager_turns_off_salt_at_zero_and_his_completed_tab_never_says_stock_is_fine(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-spec@farm.in")
    items = await _salt_pending(client, owner, farm_id)
    manager = await worker_headers(client, owner, "MANAGER", "fu01i-mgr@farm.in")

    # The manager's own board shows the reminder before he touches anything.
    board = await client.get("/api/tasks", params={"view": "worker"}, headers=manager)
    assert board.status_code == 200, board.text
    assert GROUP_KEY in board.text

    resp = await _patch(client, manager, items[SALT]["id"], None)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["reorder_level"], body["qty_on_hand"], body["below_reorder_level"]) == (
        None,
        0.0,
        False,
    )

    [duty] = await _duties(farm_id)
    _closed_by_app(duty, "alert_level")

    history = await client.get("/api/tasks", params={"view": "completed"}, headers=manager)
    assert history.status_code == 200, history.text
    rows = [row for row in history.json()["completed"] if row["id"] == duty.id]
    assert len(rows) == 1, history.text
    assert rows[0]["status"] == "DONE"
    assert rows[0]["completed_by_id"] is None
    assert rows[0]["title_args"]["closure"] == "alert_level"
    assert rows[0]["title_args"]["system_note"] == LEVEL_NOTE
    assert not ABOVE.search(history.text)

    # The SMS agrees: nothing is low, nothing is sent.
    membership_id = await _membership_id(client, owner)
    async with get_sessionmaker()() as db:
        await _recipient(db, farm_id, membership_id)
        await db.commit()
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        provider = RecordingProvider()
        sent = await feed_reorder_daily(
            db, Settings(**DEFAULTS), provider, farm, now_local=midday(farm)
        )
    assert (sent, provider.sent) == (0, [])


# ---------------------------------------------------------------------------
# 2. Every stock path records the cause 'stock'
# ---------------------------------------------------------------------------
async def test_a_feeders_unpriced_delivery_closes_with_the_stock_cause(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-feeder@farm.in")
    items = await _salt_pending(client, owner, farm_id)
    feeder = await worker_headers(client, owner, "FEEDER", "fu01i-feeder-w@farm.in")
    resp = await _restock(client, feeder, items[SALT]["id"], 12)
    assert resp.status_code == 200, resp.text
    [duty] = await _duties(farm_id)
    _closed_by_app(duty, "stock")


async def test_a_cancelled_dry_roughage_dispense_closes_with_the_stock_cause(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-void@farm.in")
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
    [pending] = await _duties(farm_id)
    assert (pending.status, pending.title_args) == ("PENDING", {"count": 1})

    cancelled = await client.post(
        f"/api/feeding/records/{dispensed.json()['id']}/void",
        json={"reason": "Typed 10 for 1"},
        headers=owner,
    )
    assert cancelled.status_code == 200, cancelled.text
    [duty] = await _duties(farm_id)
    _closed_by_app(duty, "stock")


async def test_a_raised_feed_purchase_correction_closes_with_the_stock_cause(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-correct@farm.in")
    await _set_rows(farm_id, **{SOYA: (50.0, 0.0)})
    items = await _items(client, owner)
    bought = await client.post(
        f"/api/feeding/inventory/{items[SOYA]['id']}/add",
        json={"qty_kg": 30, "price_per_kg": 40},
        headers=owner,
    )
    assert bought.status_code == 200, bought.text
    [pending] = await _duties(farm_id)
    assert (pending.status, pending.title_args) == ("PENDING", {"count": 1})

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
    assert (await _items(client, owner))[SOYA]["qty_on_hand"] == 60
    [duty] = await _duties(farm_id)
    _closed_by_app(duty, "stock")


async def test_the_sweep_closes_with_the_stock_cause(client: httpx.AsyncClient) -> None:
    owner, farm_id = await _farm(client, "fu01i-sweep@farm.in")
    await _salt_pending(client, owner, farm_id)
    # Stock arrived through no request path (a direct correction): the
    # cadence sweep is the one that finds nothing low.
    await _set_rows(farm_id, **{SALT: (10.0, 15.0)})
    await _sweep(farm_id)
    [duty] = await _duties(farm_id)
    _closed_by_app(duty, "stock")
    # Repeat sweeps leave it exactly as it is and issue nothing new.
    completed_at = duty.completed_at
    await _sweep(farm_id)
    await _sweep(farm_id)
    [again] = await _duties(farm_id)
    assert again.completed_at == completed_at
    assert again.title_args == duty.title_args


# ---------------------------------------------------------------------------
# 3. The cause follows the change that emptied the low set
# ---------------------------------------------------------------------------
async def test_restock_then_alert_off_is_an_alert_level_closure(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-order1@farm.in")
    await _set_rows(farm_id, **{SALT: (10.0, 0.0), SOYA: (50.0, 20.0)})
    await _sweep(farm_id)
    [duty] = await _duties(farm_id)
    assert duty.title_args == {"count": 2}
    items = await _items(client, owner)

    assert (await _restock(client, owner, items[SALT]["id"], 20)).status_code == 200
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})

    assert (await _patch(client, owner, items[SOYA]["id"], None)).status_code == 200
    [duty] = await _duties(farm_id)
    _closed_by_app(duty, "alert_level")


async def test_alert_off_then_restock_is_a_stock_closure(client: httpx.AsyncClient) -> None:
    owner, farm_id = await _farm(client, "fu01i-order2@farm.in")
    await _set_rows(farm_id, **{SALT: (10.0, 0.0), SOYA: (50.0, 20.0)})
    await _sweep(farm_id)
    items = await _items(client, owner)

    assert (await _patch(client, owner, items[SOYA]["id"], None)).status_code == 200
    [duty] = await _duties(farm_id)
    # An alert edit that leaves something low only recounts: no cause yet.
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})

    assert (await _restock(client, owner, items[SALT]["id"], 20)).status_code == 200
    [duty] = await _duties(farm_id)
    _closed_by_app(duty, "stock")


async def test_an_alert_edit_on_an_item_that_is_not_low_never_closes_or_marks_the_reminder(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-unrelated@farm.in")
    await _set_rows(farm_id, **{MAIZE: (None, 80.0)})
    items = await _salt_pending(client, owner, farm_id)
    for level in (40.0, None, 5.0):
        assert (await _patch(client, owner, items[MAIZE]["id"], level)).status_code == 200
        [duty] = await _duties(farm_id)
        assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})


# ---------------------------------------------------------------------------
# 4. Repeats, re-issues and a person's own closure
# ---------------------------------------------------------------------------
async def test_a_reminder_issued_after_an_alert_level_closure_starts_clean(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-reissue@farm.in")
    items = await _salt_pending(client, owner, farm_id)
    assert (await _patch(client, owner, items[SALT]["id"], None)).status_code == 200
    [first] = await _duties(farm_id)
    _closed_by_app(first, "alert_level")

    # The owner turns the alert back on the same day: the app's own closure
    # does not block a fresh reminder, and the fresh one carries no cause.
    assert (await _patch(client, owner, items[SALT]["id"], 10)).status_code == 200
    first_again, second = await _duties(farm_id)
    assert first_again.title_args == first.title_args
    assert (second.status, second.title_args) == ("PENDING", {"count": 1})

    assert (await _restock(client, owner, items[SALT]["id"], 25)).status_code == 200
    first_final, second_final = await _duties(farm_id)
    _closed_by_app(first_final, "alert_level")
    _closed_by_app(second_final, "stock")


async def test_repeat_patches_and_sweeps_after_the_closure_rewrite_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-repeat@farm.in")
    items = await _salt_pending(client, owner, farm_id)
    assert (await _patch(client, owner, items[SALT]["id"], None)).status_code == 200
    [closed] = await _duties(farm_id)
    _closed_by_app(closed, "alert_level")

    assert (await _patch(client, owner, items[SALT]["id"], None)).status_code == 200
    assert (await _patch(client, owner, items[SOYA]["id"], None)).status_code == 200
    await _sweep(farm_id)
    await _sweep(farm_id)
    [after] = await _duties(farm_id)
    assert after.id == closed.id
    assert after.completed_at == closed.completed_at
    assert after.title_args == closed.title_args


async def test_a_managers_own_done_never_gets_an_app_note(client: httpx.AsyncClient) -> None:
    owner, farm_id = await _farm(client, "fu01i-mgrdone@farm.in")
    items = await _salt_pending(client, owner, farm_id)
    manager = await worker_headers(client, owner, "MANAGER", "fu01i-mgrdone-w@farm.in")
    [duty] = await _duties(farm_id)
    done = await client.post(f"/api/tasks/{duty.id}/complete", headers=manager)
    assert done.status_code == 200, done.text

    # The alert is then turned off: the manager's own closure is left as he
    # made it (no note, no cause), and no new reminder appears.
    assert (await _patch(client, owner, items[SALT]["id"], None)).status_code == 200
    [after] = await _duties(farm_id)
    assert after.status == "DONE"
    assert after.completed_by_id is not None
    assert after.title_args == {"count": 1}


async def test_a_feeders_refused_patch_leaves_the_reminder_open(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-feeder403@farm.in")
    items = await _salt_pending(client, owner, farm_id)
    feeder = await worker_headers(client, owner, "FEEDER", "fu01i-feeder403-w@farm.in")
    refused = await _patch(client, feeder, items[SALT]["id"], None)
    assert refused.status_code == 403, refused.text
    [duty] = await _duties(farm_id)
    assert (duty.status, duty.title_args) == ("PENDING", {"count": 1})
    assert (await _items(client, owner))[SALT]["reorder_level"] == 10


async def test_another_farms_alert_change_never_closes_this_farms_reminder(
    client: httpx.AsyncClient,
) -> None:
    owner_a, farm_a = await _farm(client, "fu01i-ten-a@farm.in", "Farm A")
    owner_b, farm_b = await _farm(client, "fu01i-ten-b@farm.in", "Farm B")
    items_a = await _salt_pending(client, owner_a, farm_a)
    items_b = await _salt_pending(client, owner_b, farm_b)

    # A's owner aims at B's salt: 404, and B's reminder is untouched.
    crossed = await _patch(client, owner_a, items_b[SALT]["id"], None)
    assert crossed.status_code == 404, crossed.text
    [duty_b] = await _duties(farm_b)
    assert (duty_b.status, duty_b.title_args) == ("PENDING", {"count": 1})

    # A turns off its own: only A's reminder closes, with A's cause.
    assert (await _patch(client, owner_a, items_a[SALT]["id"], None)).status_code == 200
    [duty_a] = await _duties(farm_a)
    _closed_by_app(duty_a, "alert_level")
    [duty_b] = await _duties(farm_b)
    assert (duty_b.status, duty_b.title_args) == ("PENDING", {"count": 1})

    # And B's later delivery closes B's with B's own cause.
    assert (await _restock(client, owner_b, items_b[SALT]["id"], 20)).status_code == 200
    [duty_b] = await _duties(farm_b)
    _closed_by_app(duty_b, "stock")
    [duty_a] = await _duties(farm_a)
    _closed_by_app(duty_a, "alert_level")


# ---------------------------------------------------------------------------
# 5. The SMS
# ---------------------------------------------------------------------------
async def _sms(client: httpx.AsyncClient, owner: dict[str, str], farm_id: int) -> list[str]:
    membership_id = await _membership_id(client, owner)
    async with get_sessionmaker()() as db:
        await _recipient(db, farm_id, membership_id)
        await db.commit()
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        provider = RecordingProvider()
        await feed_reorder_daily(db, Settings(**DEFAULTS), provider, farm, now_local=midday(farm))
    return [body for _to, body in provider.sent]


async def test_the_sms_after_one_of_two_alerts_is_turned_off_names_only_the_other(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-sms1@farm.in")
    await _set_rows(farm_id, **{SALT: (10.0, 0.0), SOYA: (50.0, 20.0)})
    items = await _items(client, owner)
    assert (await _patch(client, owner, items[SALT]["id"], None)).status_code == 200
    assert await _sms(client, owner, farm_id) == [
        "Herdly: 1 feed item below its alert level (Soya DOC). Order feed."
    ]


async def test_the_sms_for_six_items_is_plural_with_an_ellipsis(
    client: httpx.AsyncClient,
) -> None:
    owner, farm_id = await _farm(client, "fu01i-sms6@farm.in")
    await _set_rows(
        farm_id,
        **{
            DORB: (10.0, 0.0),
            MAIZE: (10.0, 0.0),
            HAULMS: (10.0, 0.0),
            MINERAL: (10.0, 0.0),
            SALT: (10.0, 0.0),
            SOYA: (10.0, 0.0),
        },
    )
    assert await _sms(client, owner, farm_id) == [
        "Herdly: 6 feed items below their alert level "
        "(Crushed maize, DORB, Groundnut haulms, Mineral mix, Salt…). Order feed."
    ]


# ---------------------------------------------------------------------------
# 6. The feeding.rations label
# ---------------------------------------------------------------------------
async def test_the_team_page_serves_the_new_label_in_english_for_a_telugu_client(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="fu01i-label@farm.in")
    for language in ("en", "te"):
        team = await client.get(
            "/api/team", headers={**owner, "Accept-Language": language, "X-Language": language}
        )
        assert team.status_code == 200, team.text
        assert team.json()["permission_labels"]["feeding.rations"] == RATIONS_LABEL


def test_the_authentication_doc_quotes_the_label_and_names_the_alert_level_route() -> None:
    doc = (BACKEND_DIR.parent / "docs" / "authentication.md").read_text(encoding="utf-8")
    flat = " ".join(doc.split())
    assert f'("{RATIONS_LABEL}")' in flat
    assert "Set pen daily rations, correct any feeding entry" not in flat
    sentence_start = flat.index("Fixing or resetting a pen's daily ration")
    sentence = flat[sentence_start : flat.index(RATIONS_LABEL, sentence_start)]
    assert "`PATCH /api/feeding/inventory/{item_id}`" in sentence
    assert "`feeding.rations`" in sentence


# ---------------------------------------------------------------------------
# 7. e9c1a3b5d7f2: the per-farm report over several farms and every row state
# ---------------------------------------------------------------------------
def _load(file_name: str, module_name: str) -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / file_name
    spec = spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, file_name: str, direction: str) -> None:
    migration = _load(file_name, f"fu01i_{direction}_{file_name.split('_')[0]}")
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


def _farm_lines(messages: list[str], farm_id: int) -> list[str]:
    return [line for line in messages if f"farm_id={farm_id}:" in line]


def _named(line: str) -> list[str]:
    """The ingredient list of one per-farm report line."""
    match = re.search(r"record\): (.*?); ", line)
    assert match is not None, line
    return match.group(1).split(", ")


async def test_the_upgrade_reports_each_farm_once_and_only_the_rows_it_turned_off(
    client: httpx.AsyncClient, migration_log: _Records
) -> None:
    _owner_a, farm_a = await _farm(client, "fu01i-mig-a@farm.in", "Farm A")
    _owner_b, farm_b = await _farm(client, "fu01i-mig-b@farm.in", "Farm B")
    _owner_c, farm_c = await _farm(client, "fu01i-mig-c@farm.in", "Farm C")

    def arrange(connection: Connection) -> None:
        # The previous release's seed: 100 kg everywhere, nothing in stock,
        # no price on record.
        connection.execute(
            text(
                "UPDATE feed_inventory SET reorder_level = 100, qty_on_hand = 0, "
                "last_purchase_price_per_kg = NULL WHERE farm_id IN (:a, :b, :c)"
            ),
            {"a": farm_a, "b": farm_b, "c": farm_c},
        )
        # Farm A, the neighbours of the turned-off rows:
        # haulms bought priced and used up (keeps 100, not named);
        connection.execute(
            text(
                "UPDATE feed_inventory SET last_purchase_price_per_kg = 18 "
                "WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": farm_a, "i": HAULMS},
        )
        # soya in stock (keeps 100, not named);
        connection.execute(
            text(
                "UPDATE feed_inventory SET qty_on_hand = 35 WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": farm_a, "i": SOYA},
        )
        # DORB at a manager-chosen 50 kg, 0 kg (not the seeded value: untouched);
        connection.execute(
            text(
                "UPDATE feed_inventory SET reorder_level = 50 "
                "WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": farm_a, "i": DORB},
        )
        # maize already without an alert (not named again).
        connection.execute(
            text(
                "UPDATE feed_inventory SET reorder_level = NULL "
                "WHERE farm_id = :f AND ingredient = :i"
            ),
            {"f": farm_a, "i": MAIZE},
        )
        # Farm C holds stock of everything: nothing turned off, no line.
        connection.execute(
            text("UPDATE feed_inventory SET qty_on_hand = 5 WHERE farm_id = :f"),
            {"f": farm_c},
        )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(arrange)
            before = {f: await connection.run_sync(_levels, f) for f in (farm_a, farm_b, farm_c)}

            await connection.run_sync(_run, FEED_MIGRATION, "upgrade")
            after = {f: await connection.run_sync(_levels, f) for f in (farm_a, farm_b, farm_c)}
            off = {
                f: sorted(n for n, lvl in after[f].items() if lvl is None and before[f][n] == 100)
                for f in (farm_a, farm_b, farm_c)
            }
            # The data effect, unchanged by this cluster.
            assert after[farm_a][HAULMS] == 100.0
            assert after[farm_a][SOYA] == 100.0
            assert after[farm_a][DORB] == 50.0
            assert after[farm_a][MAIZE] is None
            assert SALT in off[farm_a] and MAIZE not in off[farm_a]
            assert off[farm_b] == sorted(before[farm_b])
            assert off[farm_c] == []

            messages = list(migration_log.messages)
            [line_a] = _farm_lines(messages, farm_a)
            [line_b] = _farm_lines(messages, farm_b)
            assert _farm_lines(messages, farm_c) == []
            assert _named(line_a) == off[farm_a]
            assert _named(line_b) == off[farm_b]
            # The count line counts every row the statement changed.
            [count_line] = [
                m for m in messages if "never-stocked ingredients lose the seeded 100 kg level" in m
            ]
            counted = re.search(r": (\d+) rows?$", count_line)
            assert counted is not None, count_line
            # Only these three farms exist (the suite truncates per test).
            assert int(counted.group(1)) == len(off[farm_a]) + len(off[farm_b])
            assert "Feeding > Inventory" in line_a

            # Downgrade restores exactly the turned-off rows; a re-upgrade
            # reports them again, once per farm.
            await connection.run_sync(_run, FEED_MIGRATION, "downgrade")
            down = {f: await connection.run_sync(_levels, f) for f in (farm_a, farm_b, farm_c)}
            # NULL, 0 kg and never stocked reads as a row the upgrade
            # produced: the (unchanged) downgrade gives maize the seed back.
            assert down[farm_a][MAIZE] == 100.0
            assert down[farm_a][DORB] == 50.0
            assert down[farm_a][HAULMS] == 100.0 and down[farm_a][SOYA] == 100.0
            for f in (farm_b, farm_c):
                assert down[f] == before[f]
            for name in off[farm_a]:
                assert down[farm_a][name] == 100.0

            migration_log.messages.clear()
            await connection.run_sync(_run, FEED_MIGRATION, "upgrade")
            messages = list(migration_log.messages)
            # Maize now carries the seed again, so the re-upgrade turns it off
            # and names it too.
            [line_a2] = _farm_lines(messages, farm_a)
            assert set(_named(line_a2)) == set(off[farm_a]) | {MAIZE}
            [line_b2] = _farm_lines(messages, farm_b)
            assert _named(line_b2) == off[farm_b]

            # A second upgrade in a row turns nothing off and names nothing.
            migration_log.messages.clear()
            await connection.run_sync(_run, FEED_MIGRATION, "upgrade")
            assert _farm_lines(list(migration_log.messages), farm_a) == []
            assert _farm_lines(list(migration_log.messages), farm_b) == []
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# 8. 424858f3be22: the downgrade over a realistic roster
# ---------------------------------------------------------------------------
def _role_rows(connection: Connection, farm_ids: tuple[int, ...]) -> dict[int, tuple[Any, ...]]:
    rows = connection.execute(
        text(
            "SELECT id, farm_id, code, permissions, revision, deleted_at IS NOT NULL "
            "FROM roles WHERE farm_id = ANY(:farms) ORDER BY id"
        ),
        {"farms": list(farm_ids)},
    )
    out: dict[int, tuple[Any, ...]] = {}
    for role_id, farm_id, code, raw, revision, dead in rows:
        permissions = json.loads(raw) if isinstance(raw, str) else raw
        out[int(role_id)] = (int(farm_id), code, list(permissions), int(revision), bool(dead))
    return out


async def test_the_rations_downgrade_takes_the_code_only_from_rows_the_upgrade_regrants(
    client: httpx.AsyncClient, migration_log: _Records
) -> None:
    owner_a = await owner_with_farm(client, email="fu01i-rr-a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="fu01i-rr-b@farm.in", farm_name="Farm B")
    farm_a, farm_b = int(owner_a["X-Farm-Id"]), int(owner_b["X-Farm-Id"])

    team_a = (await client.get("/api/team", headers=owner_a)).json()
    feeder = next(role for role in team_a["roles"] if role["code"] == "FEEDER")
    # The owner grants ration setting to the Feeder preset on purpose.
    granted = await client.put(
        f"/api/team/roles/{feeder['id']}",
        json={
            "name": feeder["name"],
            "description": feeder["description"],
            "permissions": [*feeder["permissions"], "feeding.rations"],
            "expected_revision": feeder["revision"],
        },
        headers=owner_a,
    )
    assert granted.status_code == 200, granted.text
    custom = await client.post(
        "/api/team/roles",
        json={"name": "Ration planner", "permissions": ["feeding.view", "feeding.rations"]},
        headers=owner_a,
    )
    assert custom.status_code == 201, custom.text
    retired = await client.post(
        "/api/team/roles",
        json={"name": "Old planner", "permissions": ["feeding.view", "feeding.rations"]},
        headers=owner_a,
    )
    assert retired.status_code == 201, retired.text
    assert (
        await client.delete(f"/api/team/roles/{retired.json()['id']}", headers=owner_a)
    ).status_code == 204
    plain = await client.post(
        "/api/team/roles",
        json={"name": "Viewer only", "permissions": ["feeding.view"]},
        headers=owner_a,
    )
    assert plain.status_code == 201, plain.text

    team_b = (await client.get("/api/team", headers=owner_b)).json()
    manager_b = next(role for role in team_b["roles"] if role["code"] == "MANAGER")
    manager_a = next(role for role in team_a["roles"] if role["code"] == "MANAGER")

    farms = (farm_a, farm_b)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            # Farm B's Manager row was retired long ago (a tombstone still
            # holding the code): the upgrade never grants a tombstone.
            await connection.execute(
                text("UPDATE roles SET deleted_at = timezone('UTC', now()) WHERE id = :id"),
                {"id": manager_b["id"]},
            )
            before = await connection.run_sync(_role_rows, farms)
            holders = {rid for rid, row in before.items() if "feeding.rations" in row[2]}
            assert {
                manager_a["id"],
                manager_b["id"],
                feeder["id"],
                custom.json()["id"],
                retired.json()["id"],
            } <= holders

            await connection.run_sync(_run, RATIONS_MIGRATION, "downgrade")
            down = await connection.run_sync(_role_rows, farms)
            for role_id, row in before.items():
                if role_id == manager_a["id"]:
                    assert "feeding.rations" not in down[role_id][2]
                    assert down[role_id][2] == [p for p in row[2] if p != "feeding.rations"]
                    assert down[role_id][3] == row[3] + 1
                else:
                    # The Feeder the owner granted, the custom role, the
                    # tombstoned custom role, the tombstoned Manager and every
                    # row without the code: exactly as they were.
                    assert down[role_id] == row, (role_id, row, down[role_id])
            assert any(
                "removed feeding.rations from 1 live MANAGER role(s)" in m
                for m in migration_log.messages
            ), migration_log.messages

            # A repeated downgrade changes nothing.
            await connection.run_sync(_run, RATIONS_MIGRATION, "downgrade")
            assert await connection.run_sync(_role_rows, farms) == down

            # Re-upgrade: the live Manager regains it (one more bump); every
            # other row is still what the owner made it.
            await connection.run_sync(_run, RATIONS_MIGRATION, "upgrade")
            up = await connection.run_sync(_role_rows, farms)
            for role_id, row in before.items():
                if role_id == manager_a["id"]:
                    assert sorted(up[role_id][2]) == sorted(row[2])
                    assert up[role_id][3] == row[3] + 2
                else:
                    assert up[role_id] == row, (role_id, row, up[role_id])
        finally:
            await transaction.rollback()


async def test_the_rations_downgrade_renders_offline_with_the_manager_filter() -> None:
    def render() -> str:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "downgrade",
                f"{RATIONS_REVISION}:{RATIONS_PARENT}",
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

    sql = " ".join((await asyncio.to_thread(render)).split())
    assert "UPDATE roles SET permissions = permissions - CAST('feeding.rations' AS text)" in sql
    assert "code = 'MANAGER'" in sql
    assert "deleted_at IS NULL" in sql
    assert "RETURNING" not in sql
