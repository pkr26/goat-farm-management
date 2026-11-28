"""ui-bug-04 (UI-018): void and replace a feeding entry, with its stock restored.

A FeedingRecord had no void state and the API only had POST /dispense and
GET /records. A typo (144 for 14.4) counted toward the shift's plan for good,
debited that much ready-mixed stock and stayed in history; neither the crew
nor the manager could fix it.

POST /api/feeding/records/{record_id}/void now cancels one entry in one
transaction: it locks the record, returns exactly the stock it debited (ready
mix for a recipe, the dry-stover inventory row for DRY_ROUGHAGE_ONLY),
optionally records a replacement for the same date through the dispensing
service (its shortage and acidifier guards apply; a refusal rolls the void
back) and stamps the void (time, actor, reason, replacement). The creator may
undo their own entry on the farm day it is dated; the owner and anyone holding
feeding.rations may cancel or correct any entry. A cancelled entry no longer
counts toward the plan, and history still shows it, marked.

WCAG 2.2 SC 3.3.4 (Error Prevention: Legal, Financial, Data): a submission
that changes stored data must be reversible, checked or confirmed.
"""

from __future__ import annotations

from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text
from sqlalchemy.exc import IntegrityError

from app.db import get_engine, get_sessionmaker
from app.models import FeedFinishedStock, FeedingRecord, FeedInventory
from app.models.feed_rules import DRY_ROUGHAGE, DRY_ROUGHAGE_INGREDIENT
from tests.conftest import BACKEND_DIR, owner_with_farm, provisioned_worker_login
from tests.test_feeding_extended import (
    WORKER_PW,
    make_animal,
    mix_ready,
    stock_dry_roughage,
    worker_headers,
)

MIX = "MAINTENANCE_75_25"
FATTENING = "FATTENING_50_50"  # carries ammonium chloride (a urinary acidifier)
VOID_NOT_ALLOWED = (
    "Only a manager can cancel another worker's feeding entry or one from an earlier day"
)
ALREADY_VOIDED = "This feeding entry was already cancelled"
SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)

MIGRATION_FILE = "b8e4d2f6a1c3_feeding_record_void.py"
REVISION = "b8e4d2f6a1c3"
PARENT = "424858f3be22"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _farm(client: httpx.AsyncClient, batch_kg: float = 100.0) -> dict[str, str]:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "V-1", bucket="BREEDING")
    await mix_ready(client, owner, MIX, batch_kg)
    return owner


async def _dispense(
    client: httpx.AsyncClient, headers: dict[str, str], qty: float, **overrides: object
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "bucket": "BREEDING",
        "shift": "MORNING",
        "recipe_code": MIX,
        "qty_kg": qty,
    } | overrides
    response = await client.post("/api/feeding/dispense", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _void(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    record_id: int,
    reason: object = "Entered by mistake",
    replacement: dict[str, Any] | None = None,
    *,
    key: str | None = None,
) -> httpx.Response:
    extra = {"Idempotency-Key": key} if key is not None else {}
    body: dict[str, Any] = {"reason": reason}
    if replacement is not None:
        body["replacement"] = replacement
    return await client.post(
        f"/api/feeding/records/{record_id}/void", json=body, headers=headers | extra
    )


async def _ready_kg(farm_id: int, recipe_code: str = MIX) -> Decimal:
    async with get_sessionmaker()() as db:
        qty = (
            await db.execute(
                select(FeedFinishedStock.qty_on_hand).where(
                    FeedFinishedStock.farm_id == farm_id,
                    FeedFinishedStock.recipe_code == recipe_code,
                )
            )
        ).scalar_one()
    return Decimal(str(qty))


async def _stover_kg(farm_id: int) -> Decimal:
    async with get_sessionmaker()() as db:
        qty = (
            await db.execute(
                select(FeedInventory.qty_on_hand).where(
                    FeedInventory.farm_id == farm_id,
                    FeedInventory.ingredient == DRY_ROUGHAGE_INGREDIENT,
                )
            )
        ).scalar_one()
    return Decimal(str(qty))


async def _record(record_id: int) -> FeedingRecord:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(select(FeedingRecord).where(FeedingRecord.id == record_id))
        ).scalar_one()


async def _record_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    text("SELECT count(*) FROM feeding_records WHERE farm_id = :f"),
                    {"f": farm_id},
                )
            ).scalar_one()
        )


async def _backdate(record_id: int, days: int = 1) -> None:
    """The farm day moves on: the entry is now dated an earlier day."""
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE feeding_records SET date = date - CAST(:d AS integer) WHERE id = :id"),
            {"d": days, "id": record_id},
        )
        await db.commit()


async def _plan(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.get("/api/feeding/plan", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _recorded(plan: dict[str, Any], recipe: str = MIX, shift: str = "MORNING") -> float:
    return sum(
        float(row["qty_kg"])
        for row in plan["dispensed_totals"]
        if row["bucket"] == "BREEDING" and row["recipe_code"] == recipe and row["shift"] == shift
    )


def _planned(plan: dict[str, Any], recipe: str = MIX, shift: str = "MORNING") -> float:
    return sum(
        float(cell["kg"])
        for line in plan["lines"]
        if line["bucket"] == "BREEDING" and line["recipe_code"] == recipe
        for cell in line["shifts"]
        if cell["shift"] == shift
    )


# ---------------------------------------------------------------------------
# A. The creator undoes a same-day entry
# ---------------------------------------------------------------------------
async def test_the_creator_cancels_a_same_day_entry_and_the_feed_goes_back(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "void-feeder@farm.in")
    before = await _ready_kg(farm_id)

    plan = await _plan(client, owner)
    planned = _planned(plan)
    assert planned > 0
    # A typo far over the morning plan marks the shift done for good.
    typo = await _dispense(client, feeder, 14.437)
    assert await _ready_kg(farm_id) == before - Decimal("14.437")
    done = await _plan(client, owner)
    assert _recorded(done) == pytest.approx(14.437)
    assert _recorded(done) >= planned

    voided = await _void(client, feeder, typo["id"])
    assert voided.status_code == 200, voided.text
    body = voided.json()
    assert body["replacement"] is None
    assert body["restored_kg"] == 14.437
    assert body["voided"]["id"] == typo["id"]
    assert body["voided"]["void_reason"] == "Entered by mistake"
    assert body["voided"]["voided_at"] is not None
    assert body["voided"]["replaced_by_id"] is None

    # Stock restored to the gram, and the shift is no longer done.
    assert await _ready_kg(farm_id) == before
    after = await _plan(client, owner)
    assert _recorded(after) == 0
    assert _recorded(after) < planned
    # Today's entries still list it, marked; the full-day count is unchanged
    # (it counts the rows the bounded list windows over).
    listed = next(r for r in after["records"] if r["id"] == typo["id"])
    assert listed["voided_at"] is not None
    assert listed["void_reason"] == "Entered by mistake"
    assert listed["created_by_id"] is not None
    assert after["records_total"] == 1

    # History still returns it, with the additive void fields.
    history = await client.get("/api/feeding/records", headers=owner)
    assert history.status_code == 200, history.text
    row = next(r for r in history.json()["records"] if r["id"] == typo["id"])
    assert row["voided_at"] is not None
    assert row["void_reason"] == "Entered by mistake"
    assert row["replaced_by_id"] is None

    stored = await _record(typo["id"])
    assert stored.voided_by_id is not None
    assert stored.void_reason == "Entered by mistake"


async def test_an_active_entry_reads_as_not_cancelled(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 0.5)
    assert entry["voided_at"] is None
    assert entry["void_reason"] is None
    assert entry["replaced_by_id"] is None
    assert entry["created_by_id"] is not None


async def test_the_reason_is_trimmed_and_required(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    for blank in ("", "   "):
        refused = await _void(client, owner, entry["id"], reason=blank)
        assert refused.status_code == 422, refused.text
    missing = await client.post(f"/api/feeding/records/{entry['id']}/void", json={}, headers=owner)
    assert missing.status_code == 422, missing.text
    too_long = await _void(client, owner, entry["id"], reason="x" * 256)
    assert too_long.status_code == 422, too_long.text
    assert (await _record(entry["id"])).voided_at is None

    trimmed = await _void(client, owner, entry["id"], reason="  wrong pen  ")
    assert trimmed.status_code == 200, trimmed.text
    assert trimmed.json()["voided"]["void_reason"] == "wrong pen"


async def test_cancelling_dry_roughage_returns_the_dry_stover(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await stock_dry_roughage(client, owner, 50.0)
    before = await _stover_kg(farm_id)
    entry = await _dispense(client, owner, 3.217, recipe_code=DRY_ROUGHAGE)
    assert await _stover_kg(farm_id) == before - Decimal("3.217")

    voided = await _void(client, owner, entry["id"])
    assert voided.status_code == 200, voided.text
    assert voided.json()["restored_kg"] == 3.217
    assert await _stover_kg(farm_id) == before


async def test_a_missing_stock_row_is_recreated_with_the_returned_feed(
    client: httpx.AsyncClient,
) -> None:
    """No path deletes a stock row, but a cancel must never lose returned feed
    if one is gone: the row comes back holding what the entry debited."""
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await stock_dry_roughage(client, owner, 10.0)
    mixed = await _dispense(client, owner, 2.5)
    stover = await _dispense(client, owner, 1.5, recipe_code=DRY_ROUGHAGE)
    async with get_sessionmaker()() as db:
        await db.execute(text("DELETE FROM feed_finished_stock WHERE farm_id = :f"), {"f": farm_id})
        await db.execute(
            text("DELETE FROM feed_inventory WHERE farm_id = :f AND ingredient = :i"),
            {"f": farm_id, "i": DRY_ROUGHAGE_INGREDIENT},
        )
        await db.commit()

    assert (await _void(client, owner, mixed["id"])).status_code == 200
    assert await _ready_kg(farm_id) == Decimal("2.500")
    assert (await _void(client, owner, stover["id"])).status_code == 200
    assert await _stover_kg(farm_id) == Decimal("1.500")


# ---------------------------------------------------------------------------
# B. Who may cancel which entry
# ---------------------------------------------------------------------------
async def test_the_creator_cannot_cancel_an_earlier_days_entry_but_a_manager_can(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "void-next-day@farm.in")
    manager = await worker_headers(client, owner, "MANAGER", "void-manager@farm.in")
    entry = await _dispense(client, feeder, 6.0)
    await _backdate(entry["id"])
    stock = await _ready_kg(farm_id)

    refused = await _void(client, feeder, entry["id"])
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == VOID_NOT_ALLOWED
    assert (await _record(entry["id"])).voided_at is None
    assert await _ready_kg(farm_id) == stock

    allowed = await _void(client, manager, entry["id"], reason="Pen was fed from yesterday's mix")
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["voided"]["void_reason"] == "Pen was fed from yesterday's mix"
    assert await _ready_kg(farm_id) == stock + Decimal("6.000")


async def test_the_owner_cancels_any_entry_on_any_day(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    feeder = await worker_headers(client, owner, "FEEDER", "void-owner@farm.in")
    entry = await _dispense(client, feeder, 2.0)
    await _backdate(entry["id"], days=3)
    allowed = await _void(client, owner, entry["id"])
    assert allowed.status_code == 200, allowed.text


async def test_a_feeder_cannot_cancel_another_workers_entry(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    first = await worker_headers(client, owner, "FEEDER", "void-first@farm.in")
    second = await worker_headers(client, owner, "FEEDER", "void-second@farm.in")
    theirs = await _dispense(client, first, 4.0)
    owners = await _dispense(client, owner, 1.0)
    stock = await _ready_kg(farm_id)

    for record_id in (theirs["id"], owners["id"]):
        refused = await _void(client, second, record_id)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == VOID_NOT_ALLOWED
        assert (await _record(record_id)).voided_at is None
    assert await _ready_kg(farm_id) == stock


async def test_cancelling_needs_the_crew_feeding_permission(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    viewer_role = await client.post(
        "/api/team/roles",
        json={"name": "Ration planner", "permissions": ["feeding.view", "feeding.rations"]},
        headers=owner,
    )
    assert viewer_role.status_code == 201, viewer_role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Planner",
            "email": "void-planner@farm.in",
            "password": WORKER_PW,
            "role_id": viewer_role.json()["id"],
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    auth, _ = await provisioned_worker_login(client, "void-planner@farm.in", WORKER_PW)
    planner = auth | {"X-Farm-Id": owner["X-Farm-Id"]}
    refused = await _void(client, planner, entry["id"])
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "Missing permission: feeding.manage"


async def test_another_farms_entry_is_not_found(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    other = await owner_with_farm(client, email="void-other@farm.in", farm_name="Other")
    for record_id in (entry["id"], 999_999, 2**40):
        missing = await _void(client, other, record_id)
        assert missing.status_code == 404, missing.text
    assert (await _record(entry["id"])).voided_at is None


async def test_a_second_cancel_is_a_lifecycle_conflict(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 5.0)
    stock = await _ready_kg(farm_id)
    first = await _void(client, owner, entry["id"])
    assert first.status_code == 200, first.text
    second = await _void(client, owner, entry["id"])
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "LIFECYCLE_CONFLICT"
    assert second.json()["detail"] == ALREADY_VOIDED
    # The stock came back once.
    assert await _ready_kg(farm_id) == stock + Decimal("5.000")


async def test_two_simultaneous_cancels_return_the_stock_once(
    client: httpx.AsyncClient,
) -> None:
    """Two devices cancel the same entry at once (different keys): the row
    lock serializes them, one wins and the other sees it cancelled."""
    import asyncio

    from app.main import create_app

    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 9.0)
    stock = await _ready_kg(farm_id)
    app = create_app()
    path = f"/api/feeding/records/{entry['id']}/void"
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as one,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as two,
    ):
        first, second = await asyncio.gather(
            one.post(
                path,
                json={"reason": "duplicate"},
                headers=owner | {"Idempotency-Key": "void-race-1"},
            ),
            two.post(
                path,
                json={"reason": "duplicate"},
                headers=owner | {"Idempotency-Key": "void-race-2"},
            ),
        )
    assert sorted((first.status_code, second.status_code)) == [200, 409]
    assert await _ready_kg(farm_id) == stock + Decimal("9.000")


# ---------------------------------------------------------------------------
# C. Correct: void and replace in one transaction
# ---------------------------------------------------------------------------
async def test_a_correction_replaces_the_entry_for_the_same_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client, batch_kg=200.0)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker_headers(client, owner, "MANAGER", "void-correct@farm.in")
    feeder = await worker_headers(client, owner, "FEEDER", "void-typo@farm.in")
    start = await _ready_kg(farm_id)
    typo = await _dispense(client, feeder, 14.4 * 10)  # 144 for 14.4
    await _backdate(typo["id"])
    original_date = (await _record(typo["id"])).date

    corrected = await _void(
        client,
        manager,
        typo["id"],
        reason="144 typed for 14.4",
        replacement={"bucket": "BREEDING", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 14.4},
    )
    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    replacement = body["replacement"]
    assert replacement is not None
    assert replacement["qty_kg"] == 14.4
    assert replacement["date"] == original_date.isoformat()
    assert replacement["voided_at"] is None
    assert body["voided"]["replaced_by_id"] == replacement["id"]
    assert body["restored_kg"] == 144.0
    # Net stock effect: only the corrected amount left the ready mix.
    assert await _ready_kg(farm_id) == start - Decimal("14.400")
    stored = await _record(replacement["id"])
    assert stored.date == original_date
    assert stored.created_by_id is not None
    assert stored.created_by_id != (await _record(typo["id"])).created_by_id


async def test_a_replacement_beyond_ready_stock_is_refused_and_nothing_is_cancelled(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 90.0)
    stock = await _ready_kg(farm_id)
    count = await _record_count(farm_id)

    refused = await _void(
        client,
        owner,
        entry["id"],
        replacement={"bucket": "BREEDING", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 200},
    )
    assert refused.status_code == 400, refused.text
    assert "need 200.000 kg ready feed, have 100.000 kg" in refused.json()["detail"]
    assert (await _record(entry["id"])).voided_at is None
    assert await _ready_kg(farm_id) == stock
    assert await _record_count(farm_id) == count


async def test_a_replacement_keeps_the_acidifier_guard(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await mix_ready(client, owner, FATTENING, 50.0)
    entry = await _dispense(client, owner, 2.0)
    stock = await _ready_kg(farm_id)
    fattening = await _ready_kg(farm_id, FATTENING)
    swap = {"bucket": "BREEDING", "shift": "MORNING", "recipe_code": FATTENING, "qty_kg": 2.0}

    refused = await _void(client, owner, entry["id"], replacement=swap)
    assert refused.status_code == 422, refused.text
    assert "ammonium chloride" in refused.json()["detail"]
    assert (await _record(entry["id"])).voided_at is None
    assert await _ready_kg(farm_id) == stock
    assert await _ready_kg(farm_id, FATTENING) == fattening

    acknowledged = await _void(
        client, owner, entry["id"], replacement=swap | {"acidifier_acknowledged": True}
    )
    assert acknowledged.status_code == 200, acknowledged.text
    assert await _ready_kg(farm_id) == stock + Decimal("2.000")
    assert await _ready_kg(farm_id, FATTENING) == fattening - Decimal("2.000")


async def test_a_replacement_with_an_unknown_recipe_is_refused(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 2.0)
    refused = await _void(
        client,
        owner,
        entry["id"],
        replacement={"bucket": "BREEDING", "shift": "MORNING", "recipe_code": "NOPE", "qty_kg": 1},
    )
    assert refused.status_code == 400, refused.text
    assert (await _record(entry["id"])).voided_at is None


# ---------------------------------------------------------------------------
# D. Idempotency
# ---------------------------------------------------------------------------
async def test_a_replayed_cancel_returns_the_same_body_and_restores_once(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 7.25)
    stock = await _ready_kg(farm_id)
    replacement = {"bucket": "BREEDING", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 0.725}

    first = await _void(client, owner, entry["id"], replacement=replacement, key="void-replay-1")
    assert first.status_code == 200, first.text
    replay = await _void(client, owner, entry["id"], replacement=replacement, key="void-replay-1")
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == first.json()
    assert await _ready_kg(farm_id) == stock + Decimal("7.250") - Decimal("0.725")
    assert await _record_count(farm_id) == 2


async def test_cancelling_requires_an_idempotency_key(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests import conftest

    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    monkeypatch.setattr(conftest, "IDEMPOTENCY_REQUIRED_PATHS", set())
    keyless = await client.post(
        f"/api/feeding/records/{entry['id']}/void",
        json={"reason": "Entered by mistake"},
        headers=owner,
    )
    assert keyless.status_code == 422, keyless.text
    assert (await _record(entry["id"])).voided_at is None


def test_the_route_publishes_a_required_idempotency_header() -> None:
    from app.main import create_app

    schema = create_app().openapi()
    operation = schema["paths"]["/api/feeding/records/{record_id}/void"]["post"]
    header = next(p for p in operation["parameters"] if p["name"] == "Idempotency-Key")
    assert header["required"] is True
    assert "anyOf" not in header["schema"]


# ---------------------------------------------------------------------------
# E. The database invariant
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "assignment",
    [
        "voided_at = timezone('UTC', now())",
        "voided_at = timezone('UTC', now()), void_reason = '   '",
        "void_reason = 'stray reason'",
    ],
)
async def test_the_check_rejects_a_half_written_void(
    client: httpx.AsyncClient, assignment: str
) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError) as raised:
            await db.execute(
                text(f"UPDATE feeding_records SET {assignment} WHERE id = :id"),
                {"id": entry["id"]},
            )
        assert "ck_feeding_records_void_state" in str(raised.value)
        await db.rollback()


async def test_only_a_cancelled_entry_names_a_replacement(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    first = await _dispense(client, owner, 1.0)
    second = await _dispense(client, owner, 1.0)
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError) as raised:
            await db.execute(
                text("UPDATE feeding_records SET replaced_by_id = :r WHERE id = :id"),
                {"r": second["id"], "id": first["id"]},
            )
        assert "ck_feeding_records_replacement" in str(raised.value)
        await db.rollback()


# ---------------------------------------------------------------------------
# F. The frontend reads the refusals in the worker's language
# ---------------------------------------------------------------------------
def test_the_refusal_sentences_are_pinned_for_the_frontend() -> None:
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text()
    assert f'"{VOID_NOT_ALLOWED}"' in source
    assert f'"{ALREADY_VOIDED}"' in source


# ---------------------------------------------------------------------------
# G. The migration
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("feeding_record_void", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _migration(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _columns(connection: Connection) -> set[str]:
    rows = connection.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'feeding_records'"
        )
    )
    return {str(row[0]) for row in rows}


def _constraints(connection: Connection) -> set[str]:
    rows = connection.execute(
        text("SELECT conname FROM pg_constraint WHERE conrelid = 'feeding_records'::regclass")
    )
    return {str(row[0]) for row in rows}


def _quantities(connection: Connection) -> list[float]:
    rows = connection.execute(text("SELECT qty_kg FROM feeding_records ORDER BY id"))
    return [float(row[0]) for row in rows]


def test_the_migration_chains_onto_the_previous_head() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text()
    assert f'"{REVISION}"' in floor


async def test_the_migration_round_trips_and_its_downgrade_drops_cancelled_entries(
    client: httpx.AsyncClient,
) -> None:
    """Downgrade: the older release has no void, so a cancelled entry would
    count toward the plan again (and show as fed) while its stock has already
    gone back; it is removed, its replacement stays. Upgrade adds the four
    nullable columns and the two CHECKs, touching no row."""
    owner = await _farm(client, batch_kg=200.0)
    typo = await _dispense(client, owner, 144.0)
    await _dispense(client, owner, 3.0)
    corrected = await _void(
        client,
        owner,
        typo["id"],
        replacement={"bucket": "BREEDING", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 14.4},
    )
    assert corrected.status_code == 200, corrected.text
    # A chain: the replacement is itself corrected later.
    second = await _void(
        client,
        owner,
        corrected.json()["replacement"]["id"],
        replacement={"bucket": "BREEDING", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 1.44},
    )
    assert second.status_code == 200, second.text
    new_columns = {"voided_at", "voided_by_id", "void_reason", "replaced_by_id"}
    new_checks = {"ck_feeding_records_void_state", "ck_feeding_records_replacement"}

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = await connection.run_sync(_quantities)
            assert before == [144.0, 3.0, 14.4, 1.44]
            assert new_columns <= await connection.run_sync(_columns)
            assert new_checks <= await connection.run_sync(_constraints)

            await connection.run_sync(_migration, "downgrade")
            assert not new_columns & await connection.run_sync(_columns)
            assert not new_checks & await connection.run_sync(_constraints)
            assert await connection.run_sync(_quantities) == [3.0, 1.44]

            await connection.run_sync(_migration, "upgrade")
            assert new_columns <= await connection.run_sync(_columns)
            assert new_checks <= await connection.run_sync(_constraints)
            rows = await connection.execute(
                text("SELECT count(*) FROM feeding_records WHERE voided_at IS NOT NULL")
            )
            assert rows.scalar_one() == 0
            assert await connection.run_sync(_quantities) == [3.0, 1.44]
        finally:
            await transaction.rollback()
