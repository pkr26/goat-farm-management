"""frontend-04 independent verification (round 1): the batch identity the
duty-title renderer relies on (fe-i18n-telugu-1).

The frontend labels the eleven quarantine protocol duties with their batch
from ``title_args["batch_id"]``, falling back to ``purchase_batch_id``. These
tests pin, through the real API, that every payload a title is rendered from
carries that identity for overlapping batches: the manager board
(``GET /api/tasks``), a single duty (``GET /api/tasks/{id}``), the worker
tablet (``view=worker``) and the purchase batch dialog's schedule
(``GET /api/purchases/{id}``, whose rows have no ``purchase_batch_id``).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

from app.models import PurchaseBatch, quarantine_schedule
from app.utils import today

from .conftest import owner_with_farm
from .test_tasks_extended import worker_headers

# frontend/src/lib/task-title.ts BATCH_DUTY_KEYS: the keys the renderer labels
# (quarantine-v2 re-baseline: every step of QUARANTINE_STEPS, read from the
# renderer itself).
_TASK_TITLE_TS = (
    Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "task-title.ts"
).read_text(encoding="utf-8")
_BLOCK = re.search(
    r"export const BATCH_DUTY_KEYS: ReadonlySet<string> = new Set\(\[(.*?)\]\);",
    _TASK_TITLE_TS,
    re.DOTALL,
)
assert _BLOCK is not None
FRONTEND_BATCH_DUTY_KEYS = frozenset(re.findall(r'"([a-z0-9_]+)"', _BLOCK.group(1)))
# The scheduled steps a batch of females without HS gets (quarantine-v2).
SCHEDULED_KEYS = frozenset(
    {
        "quarantine_arrival_inspection",
        "quarantine_dung_sample",
        "quarantine_rest",
        "quarantine_deworm",
        "quarantine_et_dose1",
        "quarantine_liver_tonic",
        "quarantine_ppr_vaccine",
        "quarantine_goat_pox_vaccine",
        "quarantine_fmd_vaccine",
        "quarantine_dung_counts",
        "quarantine_et_booster",
        "quarantine_vet_visit",
        "quarantine_fmd_booster",
        "quarantine_release",
    }
)


async def _buy(client: httpx.AsyncClient, owner: dict[str, str], on: date, supplier: str) -> int:
    created = await client.post(
        "/api/purchases/new",
        json={
            "date": on.isoformat(),
            "supplier": supplier,
            "count": 3,
            "avg_age_months": 8,
            "create_animals": True,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]
    assert isinstance(batch_id, int)
    return batch_id


def _all_tasks(body: dict[str, Any]) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for section in ("today", "overdue", "upcoming", "awaiting", "completed"):
        tasks.extend(body.get(section) or [])
    return tasks


def _assert_names_its_batch(task: dict[str, Any], batch_id: int) -> None:
    assert task["title_key"] in FRONTEND_BATCH_DUTY_KEYS, task
    assert task["title_args"]["batch_id"] == batch_id, task
    assert task["title"].startswith(f"[Batch #{batch_id}] "), task


def test_the_frontend_labels_exactly_the_backend_protocol_keys() -> None:
    batch = PurchaseBatch(id=5, date=date(2030, 1, 1))
    schedule = quarantine_schedule(batch)
    assert {item["title_key"] for item in schedule} == SCHEDULED_KEYS
    assert SCHEDULED_KEYS <= FRONTEND_BATCH_DUTY_KEYS
    assert len(schedule) == len(SCHEDULED_KEYS)
    for item in schedule:
        assert item["title_args"]["batch_id"] == 5
        assert item["title"].startswith("[Batch #5] ")


async def test_overlapping_batches_carry_their_own_batch_id_on_every_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    # The finding's scenario on today's calendar (quarantine-v2 re-baseline):
    # #A on its day 11, #B and #C (bought the same day) on their day 4.
    first = await _buy(client, owner, today() - timedelta(days=10), "Kurnool shandy")
    second = await _buy(client, owner, today() - timedelta(days=3), "Nizamabad market")
    third = await _buy(client, owner, today() - timedelta(days=3), "Bodhan market")
    batches = {first, second, third}

    board = await client.get(
        "/api/tasks", params={"view": "all", "active_limit": 200}, headers=owner
    )
    assert board.status_code == 200, board.text
    batch_tasks = [t for t in _all_tasks(board.json()) if t["purchase_batch_id"] is not None]
    assert {t["purchase_batch_id"] for t in batch_tasks} == batches
    for batch_id in batches:
        own = [t for t in batch_tasks if t["purchase_batch_id"] == batch_id]
        assert {t["title_key"] for t in own} == SCHEDULED_KEYS
        assert len(own) == len(SCHEDULED_KEYS)
        for task in own:
            _assert_names_its_batch(task, batch_id)

    # Today: the first batch's day-11 PPR, goat pox and FMD, and the two
    # others' day-4 drench and ET + TT; the text alone cannot tell the
    # drenches apart, the batch id can.
    due_today = [t for t in batch_tasks if t["due_date"] == today().isoformat()]
    assert sorted((t["purchase_batch_id"], t["title_key"]) for t in due_today) == sorted(
        [
            (first, "quarantine_ppr_vaccine"),
            (first, "quarantine_goat_pox_vaccine"),
            (first, "quarantine_fmd_vaccine"),
            (second, "quarantine_deworm"),
            (second, "quarantine_et_dose1"),
            (third, "quarantine_deworm"),
            (third, "quarantine_et_dose1"),
        ]
    )
    deworms = [t for t in due_today if t["title_key"] == "quarantine_deworm"]
    assert deworms[0]["title_args"]["day"] == deworms[1]["title_args"]["day"] == 4
    assert deworms[0]["title_args"]["batch_id"] != deworms[1]["title_args"]["batch_id"]

    # A single duty read carries the same identity.
    one = await client.get(f"/api/tasks/{deworms[0]['id']}", headers=owner)
    assert one.status_code == 200, one.text
    _assert_names_its_batch(one.json(), deworms[0]["purchase_batch_id"])


async def test_the_batch_dialog_schedule_names_its_batch_in_title_args(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    first = await _buy(client, owner, today() - timedelta(days=3), "Nizamabad market")
    second = await _buy(client, owner, today() - timedelta(days=3), "Bodhan market")
    for batch_id in (first, second):
        detail = await client.get(f"/api/purchases/{batch_id}", headers=owner)
        assert detail.status_code == 200, detail.text
        rows = detail.json()["tasks"]
        assert len(rows) == len(SCHEDULED_KEYS)
        for row in rows:
            _assert_names_its_batch(row, batch_id)
            # Schedule rows may omit the batch link; if present it must agree.
            assert row.get("purchase_batch_id", batch_id) == batch_id


async def test_the_worker_tablet_view_carries_the_batch_id(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    # quarantine-v2 re-baseline: the first batch on its day 11.
    first = await _buy(client, owner, today() - timedelta(days=10), "Kurnool shandy")
    second = await _buy(client, owner, today() - timedelta(days=3), "Nizamabad market")
    vet, _ = await worker_headers(client, owner, "VET", "vet@farm.in", "Vet")

    board = await client.get("/api/tasks", params={"view": "worker"}, headers=vet)
    assert board.status_code == 200, board.text
    visible = [t for t in _all_tasks(board.json()) if t["purchase_batch_id"] is not None]
    # Today's doses for both batches reach the vet's tablet, each with its id.
    assert {
        (t["purchase_batch_id"], t["title_key"])
        for t in visible
        if t["due_date"] == today().isoformat()
    } >= {(first, "quarantine_ppr_vaccine"), (second, "quarantine_deworm")}
    for task in visible:
        _assert_names_its_batch(task, task["purchase_batch_id"])
        assert task["purchase_batch_id"] in {first, second}


async def test_another_farm_sees_none_of_these_batch_duties(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await _buy(client, owner, today() - timedelta(days=3), "Nizamabad market")
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Beta Farm")

    board = await client.get(
        "/api/tasks", params={"view": "all", "active_limit": 200}, headers=other
    )
    assert board.status_code == 200, board.text
    assert [t for t in _all_tasks(board.json()) if t["purchase_batch_id"] is not None] == []
