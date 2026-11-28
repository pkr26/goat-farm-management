"""ui-bug-04, independent verification: void and replace a feeding entry.

Written by the independent tester, not the implementer. These cases aim at
what the implementer's own suite (tests/test_feeding_void.py) does not pin:

- a correction that can only be fed from the stock its own cancel returns;
- a correction whose replacement draws a DIFFERENT stock (ready mix <-> dry
  stover), including a refusal that must also roll back the returned stock;
- the plan's shift totals with a mix of cancelled and active entries across
  shifts, and a correction chain;
- idempotency-key reuse with a changed body, and a replay the next day;
- concurrency: a correction racing a dispense of the same mix (stock must
  always equal what was mixed minus the entries that still count), and two
  corrections swapping rations in opposite directions (no deadlock);
- the request contract: a replacement cannot carry its own date or any other
  stray field;
- a legacy entry without a recipe (it debited nothing, so nothing goes back);
- the migration over realistic pre-existing rows of two farms, including the
  rows the downgrade must not touch and the stock it must not move.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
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
OTHER_MIX = "LACTATING_60_40"
VOID_NOT_ALLOWED = (
    "Only a manager can cancel another worker's feeding entry or one from an earlier day"
)
MIGRATION_FILE = "b8e4d2f6a1c3_feeding_record_void.py"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _farm(
    client: httpx.AsyncClient,
    *,
    batch_kg: float = 100.0,
    email: str = "indep-owner@farm.in",
    name: str = "Indep Farm",
) -> dict[str, str]:
    owner = await owner_with_farm(client, email=email, farm_name=name)
    await make_animal(client, owner, f"{name[:3].upper()}-1", bucket="BREEDING")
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


def _replacement(qty: float, **overrides: object) -> dict[str, Any]:
    return {
        "bucket": "BREEDING",
        "shift": "MORNING",
        "recipe_code": MIX,
        "qty_kg": qty,
    } | overrides


async def _void(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    record_id: int,
    *,
    reason: str = "Entered by mistake",
    replacement: dict[str, Any] | None = None,
    key: str | None = None,
    extra: dict[str, Any] | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"reason": reason}
    if replacement is not None:
        body["replacement"] = replacement
    if extra:
        body |= extra
    send = headers | ({"Idempotency-Key": key} if key is not None else {})
    return await client.post(f"/api/feeding/records/{record_id}/void", json=body, headers=send)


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


async def _rows(farm_id: int) -> list[FeedingRecord]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(FeedingRecord)
                    .where(FeedingRecord.farm_id == farm_id)
                    .order_by(FeedingRecord.id)
                )
            )
            .scalars()
            .all()
        )


async def _active_kg(farm_id: int, recipe_code: str = MIX) -> Decimal:
    return sum(
        (
            Decimal(str(row.qty_kg))
            for row in await _rows(farm_id)
            if row.voided_at is None and row.recipe_code == recipe_code
        ),
        Decimal(0),
    )


async def _backdate(record_id: int, days: int = 1) -> None:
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


def _totals(plan: dict[str, Any]) -> dict[tuple[str, str | None, str], float]:
    return {
        (row["bucket"], row["recipe_code"], row["shift"]): float(row["qty_kg"])
        for row in plan["dispensed_totals"]
    }


def _side_client() -> httpx.AsyncClient:
    from app.main import create_app

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
        base_url="http://test",
    )


# ---------------------------------------------------------------------------
# A. A correction and the stock it returns
# ---------------------------------------------------------------------------
async def test_a_correction_can_be_fed_from_the_stock_its_own_cancel_returns(
    client: httpx.AsyncClient,
) -> None:
    """144 typed for 14.4 emptied the ready mix. The correction must first
    return the 144 and only then take 14.4: refusing it as 'short' would leave
    the typo standing."""
    owner = await _farm(client, batch_kg=144.0)
    farm_id = int(owner["X-Farm-Id"])
    typo = await _dispense(client, owner, 144.0)
    assert await _ready_kg(farm_id) == Decimal("0.000")

    corrected = await _void(
        client, owner, typo["id"], reason="144 typed for 14.4", replacement=_replacement(14.4)
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["restored_kg"] == 144.0
    assert corrected.json()["replacement"]["qty_kg"] == 14.4
    assert await _ready_kg(farm_id) == Decimal("129.600")
    assert _totals(await _plan(client, owner)) == {("BREEDING", MIX, "MORNING"): 14.4}


async def test_correcting_to_the_same_amount_leaves_the_stock_where_it_was(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 7.333)
    stock = await _ready_kg(farm_id)
    same = await _void(
        client, owner, entry["id"], reason="wrong shift", replacement=_replacement(7.333)
    )
    assert same.status_code == 200, same.text
    assert await _ready_kg(farm_id) == stock
    assert await _ready_kg(farm_id) + await _active_kg(farm_id) == Decimal("100.000")


async def test_a_mix_entry_corrected_to_dry_stover_moves_both_stocks(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await stock_dry_roughage(client, owner, 20.0)
    ready_before = await _ready_kg(farm_id)
    stover_before = await _stover_kg(farm_id)
    entry = await _dispense(client, owner, 6.25)

    corrected = await _void(
        client,
        owner,
        entry["id"],
        reason="only stover was given",
        replacement=_replacement(2.5, recipe_code=DRY_ROUGHAGE),
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["restored_kg"] == 6.25
    assert await _ready_kg(farm_id) == ready_before
    assert await _stover_kg(farm_id) == stover_before - Decimal("2.500")


async def test_a_stover_entry_corrected_to_the_mix_moves_both_stocks(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await stock_dry_roughage(client, owner, 20.0)
    ready_before = await _ready_kg(farm_id)
    stover_before = await _stover_kg(farm_id)
    entry = await _dispense(client, owner, 4.0, recipe_code=DRY_ROUGHAGE)

    corrected = await _void(
        client, owner, entry["id"], reason="it was the mix", replacement=_replacement(3.0)
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["restored_kg"] == 4.0
    assert await _stover_kg(farm_id) == stover_before
    assert await _ready_kg(farm_id) == ready_before - Decimal("3.000")


async def test_a_refused_stover_replacement_also_takes_back_the_returned_mix(
    client: httpx.AsyncClient,
) -> None:
    """The cancel returns the mix before the replacement is tried: when the
    replacement is refused, that returned mix must not stay in stock."""
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 10.0)
    ready = await _ready_kg(farm_id)
    stover = await _stover_kg(farm_id)
    rows = len(await _rows(farm_id))

    refused = await _void(
        client,
        owner,
        entry["id"],
        replacement=_replacement(float(stover) + 500.0, recipe_code=DRY_ROUGHAGE),
    )
    assert refused.status_code == 400, refused.text
    assert DRY_ROUGHAGE_INGREDIENT in refused.json()["detail"]
    assert await _ready_kg(farm_id) == ready
    assert await _stover_kg(farm_id) == stover
    after = await _rows(farm_id)
    assert len(after) == rows
    assert all(row.voided_at is None for row in after)


async def test_a_correction_to_another_shift_moves_the_total_there(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    typo = await _dispense(client, owner, 3.0)
    corrected = await _void(
        client,
        owner,
        typo["id"],
        reason="it was the night feed",
        replacement=_replacement(3.0, shift="NIGHT"),
    )
    assert corrected.status_code == 200, corrected.text
    assert _totals(await _plan(client, owner)) == {("BREEDING", MIX, "NIGHT"): 3.0}


# ---------------------------------------------------------------------------
# B. The plan totals that decide 'done'
# ---------------------------------------------------------------------------
async def test_only_the_entries_that_still_count_are_summed_per_shift(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await mix_ready(client, owner, OTHER_MIX, 50.0)
    kept = await _dispense(client, owner, 2.0)
    wrong = await _dispense(client, owner, 3.0)
    night = await _dispense(client, owner, 4.0, shift="NIGHT")
    other = await _dispense(client, owner, 1.5, recipe_code=OTHER_MIX)

    assert (await _void(client, owner, wrong["id"])).status_code == 200
    plan = await _plan(client, owner)
    assert _totals(plan) == {
        ("BREEDING", MIX, "MORNING"): 2.0,
        ("BREEDING", MIX, "NIGHT"): 4.0,
        ("BREEDING", OTHER_MIX, "MORNING"): 1.5,
    }
    assert plan["records_total"] == 4
    listed = {row["id"]: row for row in plan["records"]}
    assert set(listed) == {kept["id"], wrong["id"], night["id"], other["id"]}
    assert listed[wrong["id"]]["voided_at"] is not None
    assert all(listed[i]["voided_at"] is None for i in (kept["id"], night["id"], other["id"]))

    # Cancelling the only night entry drops the night total altogether.
    assert (await _void(client, owner, night["id"])).status_code == 200
    assert ("BREEDING", MIX, "NIGHT") not in _totals(await _plan(client, owner))
    assert await _ready_kg(farm_id) + await _active_kg(farm_id) == Decimal("100.000")


async def test_a_correction_chain_counts_only_its_last_entry(client: httpx.AsyncClient) -> None:
    owner = await _farm(client, batch_kg=200.0)
    farm_id = int(owner["X-Farm-Id"])
    first = await _dispense(client, owner, 144.0)
    one = await _void(client, owner, first["id"], replacement=_replacement(14.4))
    assert one.status_code == 200, one.text
    second_id = one.json()["replacement"]["id"]
    two = await _void(
        client, owner, second_id, reason="weighed again", replacement=_replacement(12)
    )
    assert two.status_code == 200, two.text
    third_id = two.json()["replacement"]["id"]

    assert _totals(await _plan(client, owner)) == {("BREEDING", MIX, "MORNING"): 12.0}
    assert await _ready_kg(farm_id) == Decimal("188.000")
    history = await client.get("/api/feeding/records", headers=owner)
    assert history.status_code == 200, history.text
    by_id = {row["id"]: row for row in history.json()["records"]}
    assert by_id[first["id"]]["replaced_by_id"] == second_id
    assert by_id[second_id]["replaced_by_id"] == third_id
    assert by_id[second_id]["void_reason"] == "weighed again"
    assert by_id[third_id]["voided_at"] is None
    assert history.json()["total"] == 3


# ---------------------------------------------------------------------------
# C. Who may do what
# ---------------------------------------------------------------------------
async def test_the_creator_may_correct_their_own_entry_the_same_day_only(
    client: httpx.AsyncClient,
) -> None:
    """The API's rule lets the creator cancel (and so also replace) their own
    entry on its farm day; the replacement is theirs and dated the same."""
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "indep-feeder@farm.in")
    entry = await _dispense(client, feeder, 5.0)
    corrected = await _void(client, feeder, entry["id"], replacement=_replacement(0.5))
    assert corrected.status_code == 200, corrected.text
    replacement = corrected.json()["replacement"]
    assert replacement["date"] == entry["date"]
    assert replacement["created_by_id"] == entry["created_by_id"]

    later = await _dispense(client, feeder, 1.0)
    await _backdate(later["id"])
    rows = len(await _rows(farm_id))
    refused = await _void(client, feeder, later["id"], replacement=_replacement(0.5))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == VOID_NOT_ALLOWED
    assert len(await _rows(farm_id)) == rows


async def test_a_custom_role_with_the_rations_right_corrects_any_entry(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "indep-crew@farm.in")
    role = await client.post(
        "/api/team/roles",
        json={
            "name": "Feed supervisor",
            "permissions": ["feeding.view", "feeding.manage", "feeding.rations"],
        },
        headers=owner,
    )
    assert role.status_code == 201, role.text
    made = await client.post(
        "/api/team/workers",
        json={
            "name": "Supervisor",
            "email": "indep-supervisor@farm.in",
            "password": WORKER_PW,
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert made.status_code == 201, made.text
    auth, _ = await provisioned_worker_login(client, "indep-supervisor@farm.in", WORKER_PW)
    supervisor = auth | {"X-Farm-Id": owner["X-Farm-Id"]}

    entry = await _dispense(client, feeder, 3.0)
    await _backdate(entry["id"], days=2)
    stock = await _ready_kg(farm_id)
    corrected = await _void(
        client, supervisor, entry["id"], reason="checked the log", replacement=_replacement(2.0)
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["replacement"]["date"] == (await _rows(farm_id))[0].date.isoformat()
    assert await _ready_kg(farm_id) == stock + Decimal("1.000")


async def test_a_feeder_cannot_cancel_a_legacy_entry_but_the_owner_can_and_nothing_moves(
    client: httpx.AsyncClient,
) -> None:
    """A legacy row has no recipe and no recorder: it debited nothing, so its
    cancel returns nothing, and only a manager may cancel it."""
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "indep-legacy@farm.in")
    await stock_dry_roughage(client, owner, 5.0)
    anchor = await _dispense(client, owner, 1.0)
    ready = await _ready_kg(farm_id)
    stover = await _stover_kg(farm_id)
    async with get_sessionmaker()() as db:
        legacy_id = (
            await db.execute(
                text(
                    "INSERT INTO feeding_records (farm_id, date, shift, bucket, recipe_code,"
                    " qty_kg, created_by_id) SELECT farm_id, date, 'MORNING', 'BREEDING',"
                    " NULL, 2.5, NULL FROM feeding_records WHERE id = :id RETURNING id"
                ),
                {"id": anchor["id"]},
            )
        ).scalar_one()
        await db.commit()

    refused = await _void(client, feeder, legacy_id)
    assert refused.status_code == 403, refused.text
    allowed = await _void(client, owner, legacy_id)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["restored_kg"] == 0
    assert await _ready_kg(farm_id) == ready
    assert await _stover_kg(farm_id) == stover


async def test_another_farm_cannot_slip_a_replacement_in(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 2.0)
    other = await _farm(client, email="indep-other@farm.in", name="Other Farm")
    other_id = int(other["X-Farm-Id"])
    ours, theirs = len(await _rows(farm_id)), len(await _rows(other_id))
    their_stock = await _ready_kg(other_id)

    missing = await _void(client, other, entry["id"], replacement=_replacement(1.0))
    assert missing.status_code == 404, missing.text
    assert len(await _rows(farm_id)) == ours
    assert len(await _rows(other_id)) == theirs
    assert await _ready_kg(other_id) == their_stock
    assert all(row.voided_at is None for row in await _rows(farm_id))


# ---------------------------------------------------------------------------
# D. The request contract
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("replacement_extra", "top_extra"),
    [
        ({"date": "2020-01-01"}, None),
        ({"created_by_id": 1}, None),
        (None, {"voided_at": "2026-11-27T00:00:00"}),
        (None, {"replaced_by_id": 1}),
    ],
)
async def test_a_cancel_cannot_carry_its_own_date_or_stray_fields(
    client: httpx.AsyncClient,
    replacement_extra: dict[str, Any] | None,
    top_extra: dict[str, Any] | None,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 2.0)
    stock = await _ready_kg(farm_id)
    replacement = _replacement(1.0) | (replacement_extra or {})
    refused = await _void(client, owner, entry["id"], replacement=replacement, extra=top_extra)
    assert refused.status_code == 422, refused.text
    assert await _ready_kg(farm_id) == stock
    assert all(row.voided_at is None for row in await _rows(farm_id))


@pytest.mark.parametrize("qty", [0, -1.0, 1_000_001, 0.0004, "5"])
async def test_a_replacement_quantity_follows_the_dispense_bounds(
    client: httpx.AsyncClient, qty: object
) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 2.0)
    refused = await _void(
        client,
        owner,
        entry["id"],
        replacement={"bucket": "BREEDING", "shift": "MORNING", "recipe_code": MIX, "qty_kg": qty},
    )
    assert refused.status_code == 422, refused.text
    assert all(row.voided_at is None for row in await _rows(int(owner["X-Farm-Id"])))


@pytest.mark.parametrize(
    "replacement",
    [
        {"bucket": "NOT_A_PEN", "shift": "MORNING", "recipe_code": MIX, "qty_kg": 1.0},
        {"bucket": "BREEDING", "shift": "EVENING", "recipe_code": MIX, "qty_kg": 1.0},
        {"bucket": "BREEDING", "shift": "MORNING", "recipe_code": "   ", "qty_kg": 1.0},
        {"bucket": "BREEDING", "shift": "MORNING", "qty_kg": 1.0},
    ],
)
async def test_a_malformed_replacement_is_refused_before_anything_moves(
    client: httpx.AsyncClient, replacement: dict[str, Any]
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 2.0)
    stock = await _ready_kg(farm_id)
    refused = await _void(client, owner, entry["id"], replacement=replacement)
    assert refused.status_code == 422, refused.text
    assert await _ready_kg(farm_id) == stock
    assert all(row.voided_at is None for row in await _rows(farm_id))


async def test_a_reason_of_exactly_255_characters_is_kept_whole(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    reason = "త" * 255
    kept = await _void(client, owner, entry["id"], reason=f"  {reason}  ")
    assert kept.status_code == 200, kept.text
    assert kept.json()["voided"]["void_reason"] == reason
    nul = await _dispense(client, owner, 1.0)
    refused = await _void(client, owner, nul["id"], reason="bad\x00reason")
    assert refused.status_code == 422, refused.text


# ---------------------------------------------------------------------------
# E. Idempotency
# ---------------------------------------------------------------------------
async def test_a_reused_key_with_a_changed_body_or_entry_is_refused(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    first = await _dispense(client, owner, 4.0)
    second = await _dispense(client, owner, 5.0)
    ok = await _void(client, owner, first["id"], reason="wrong pen", key="indep-key-1")
    assert ok.status_code == 200, ok.text
    stock = await _ready_kg(farm_id)

    changed_reason = await _void(client, owner, first["id"], reason="other", key="indep-key-1")
    assert changed_reason.status_code == 409, changed_reason.text
    with_replacement = await _void(
        client,
        owner,
        first["id"],
        reason="wrong pen",
        replacement=_replacement(1.0),
        key="indep-key-1",
    )
    assert with_replacement.status_code == 409, with_replacement.text
    other_entry = await _void(client, owner, second["id"], reason="wrong pen", key="indep-key-1")
    assert other_entry.status_code == 409, other_entry.text

    assert await _ready_kg(farm_id) == stock
    rows = {row.id: row for row in await _rows(farm_id)}
    assert rows[second["id"]].voided_at is None
    assert len(rows) == 2


async def test_a_replay_after_the_farm_day_moved_on_returns_the_stored_result(
    client: httpx.AsyncClient,
) -> None:
    """The phone retried a same-day Undo after midnight: the stored answer
    comes back once, and the stock is not returned a second time."""
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    feeder = await worker_headers(client, owner, "FEEDER", "indep-replay@farm.in")
    entry = await _dispense(client, feeder, 6.0)
    first = await _void(client, feeder, entry["id"], key="indep-replay-1")
    assert first.status_code == 200, first.text
    stock = await _ready_kg(farm_id)
    await _backdate(entry["id"])

    replay = await _void(client, feeder, entry["id"], key="indep-replay-1")
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == first.json()
    assert await _ready_kg(farm_id) == stock


# ---------------------------------------------------------------------------
# F. Concurrency
# ---------------------------------------------------------------------------
async def test_a_correction_racing_a_dispense_never_loses_or_invents_feed(
    client: httpx.AsyncClient,
) -> None:
    """20 kg mixed, 5 kg fed. At once: a correction of that 5 kg to 18 kg,
    and a new 10 kg dispense. Only one can fit. Whatever the order, the ready
    mix must equal what was mixed minus the entries that still count."""
    owner = await _farm(client, batch_kg=20.0)
    farm_id = int(owner["X-Farm-Id"])
    entry = await _dispense(client, owner, 5.0)
    async with _side_client() as one, _side_client() as two:
        corrected, dispensed = await asyncio.wait_for(
            asyncio.gather(
                one.post(
                    f"/api/feeding/records/{entry['id']}/void",
                    json={"reason": "weighed", "replacement": _replacement(18.0)},
                    headers=owner | {"Idempotency-Key": "indep-race-void"},
                ),
                two.post(
                    "/api/feeding/dispense",
                    json=_replacement(10.0),
                    headers=owner | {"Idempotency-Key": "indep-race-dispense"},
                ),
            ),
            timeout=60,
        )
    assert corrected.status_code in (200, 400), corrected.text
    assert dispensed.status_code in (201, 400), dispensed.text
    assert (corrected.status_code == 200) != (dispensed.status_code == 201)
    assert await _ready_kg(farm_id) + await _active_kg(farm_id) == Decimal("20.000")
    assert await _ready_kg(farm_id) >= 0


async def test_two_corrections_swapping_rations_both_succeed_without_deadlock(
    client: httpx.AsyncClient,
) -> None:
    """Entry A (mix) is corrected to stover while entry B (stover) is
    corrected to mix, at the same moment. Both lock the same two stock rows;
    a lock-order inversion would deadlock and one would fail with 500."""
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await stock_dry_roughage(client, owner, 50.0)
    ready = await _ready_kg(farm_id)
    stover = await _stover_kg(farm_id)
    mix_entry = await _dispense(client, owner, 2.0)
    stover_entry = await _dispense(client, owner, 3.0, recipe_code=DRY_ROUGHAGE)

    for _round in range(3):
        async with _side_client() as one, _side_client() as two:
            a, b = await asyncio.wait_for(
                asyncio.gather(
                    one.post(
                        f"/api/feeding/records/{mix_entry['id']}/void",
                        json={
                            "reason": "swap",
                            "replacement": _replacement(1.0, recipe_code=DRY_ROUGHAGE),
                        },
                        headers=owner | {"Idempotency-Key": f"indep-swap-a-{_round}"},
                    ),
                    two.post(
                        f"/api/feeding/records/{stover_entry['id']}/void",
                        json={"reason": "swap", "replacement": _replacement(1.0)},
                        headers=owner | {"Idempotency-Key": f"indep-swap-b-{_round}"},
                    ),
                ),
                timeout=60,
            )
        assert a.status_code == 200, a.text
        assert b.status_code == 200, b.text
        mix_entry = b.json()["replacement"]
        stover_entry = a.json()["replacement"]
        assert mix_entry["recipe_code"] == MIX
        assert stover_entry["recipe_code"] == DRY_ROUGHAGE

    assert await _ready_kg(farm_id) == ready - Decimal("1.000")
    assert await _stover_kg(farm_id) == stover - Decimal("1.000")


async def test_a_correction_racing_a_mix_batch_of_the_same_ration_both_land(
    client: httpx.AsyncClient,
) -> None:
    """A stover entry is corrected to the ready mix while a new batch of that
    mix is being made. The mix locks ingredient rows (stover among them) and
    then the ready-mix row; the correction locks stover, then the ready mix.
    Neither may deadlock or lose a kilogram."""
    owner = await _farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await stock_dry_roughage(client, owner, 200.0)
    for _round in range(3):
        entry = await _dispense(client, owner, 4.0, recipe_code=DRY_ROUGHAGE)
        ready = await _ready_kg(farm_id)
        async with _side_client() as one, _side_client() as two:
            corrected, mixed = await asyncio.wait_for(
                asyncio.gather(
                    one.post(
                        f"/api/feeding/records/{entry['id']}/void",
                        json={"reason": "it was the mix", "replacement": _replacement(3.0)},
                        headers=owner | {"Idempotency-Key": f"indep-mixrace-v-{_round}"},
                    ),
                    two.post(
                        "/api/feeding/mix",
                        json={"recipe_code": MIX, "batch_kg": 10.0},
                        headers=owner | {"Idempotency-Key": f"indep-mixrace-m-{_round}"},
                    ),
                ),
                timeout=60,
            )
        assert corrected.status_code == 200, corrected.text
        assert mixed.status_code == 200, mixed.text
        assert await _ready_kg(farm_id) == ready + Decimal("7.000")


# ---------------------------------------------------------------------------
# G. The database invariant
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("assignment", "constraint"),
    [
        (
            "voided_at = timezone('UTC', now()), void_reason = 'x', replaced_by_id = id",
            "ck_feeding_records_replacement",
        ),
        ("voided_by_id = created_by_id", "ck_feeding_records_void_state"),
        ("void_reason = ''", "ck_feeding_records_void_state"),
    ],
)
async def test_the_database_refuses_a_malformed_cancel(
    client: httpx.AsyncClient, assignment: str, constraint: str
) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError) as raised:
            await db.execute(
                text(f"UPDATE feeding_records SET {assignment} WHERE id = :id"),
                {"id": entry["id"]},
            )
        assert constraint in str(raised.value)
        await db.rollback()


async def test_a_replacement_must_be_a_real_entry(client: httpx.AsyncClient) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 1.0)
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError) as raised:
            await db.execute(
                text(
                    "UPDATE feeding_records SET voided_at = timezone('UTC', now()),"
                    " void_reason = 'x', replaced_by_id = 2147483000 WHERE id = :id"
                ),
                {"id": entry["id"]},
            )
        assert "feeding_records_replaced_by_id_fkey" in str(raised.value)
        await db.rollback()


async def test_a_replacement_named_by_a_cancelled_entry_cannot_be_deleted(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client)
    entry = await _dispense(client, owner, 3.0)
    corrected = await _void(client, owner, entry["id"], replacement=_replacement(1.0))
    assert corrected.status_code == 200, corrected.text
    async with get_sessionmaker()() as db:
        with pytest.raises(IntegrityError):
            await db.execute(
                text("DELETE FROM feeding_records WHERE id = :id"),
                {"id": corrected.json()["replacement"]["id"]},
            )
        await db.rollback()


# ---------------------------------------------------------------------------
# H. The migration over realistic rows
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("indep_feeding_record_void", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


_BASE_COLUMNS = "id, farm_id, date, shift, bucket, recipe_code, qty_kg, created_by_id, created_at"


def _base_rows(connection: Connection) -> list[tuple[Any, ...]]:
    rows = connection.execute(text(f"SELECT {_BASE_COLUMNS} FROM feeding_records ORDER BY id"))
    return [tuple(row) for row in rows]


def _stock(connection: Connection) -> list[tuple[Any, ...]]:
    finished = connection.execute(
        text("SELECT farm_id, recipe_code, qty_on_hand FROM feed_finished_stock ORDER BY id")
    )
    inventory = connection.execute(
        text("SELECT farm_id, ingredient, qty_on_hand FROM feed_inventory ORDER BY id")
    )
    return [tuple(row) for row in finished] + [tuple(row) for row in inventory]


def _void_columns(connection: Connection) -> list[tuple[Any, ...]]:
    rows = connection.execute(
        text(
            "SELECT voided_at, voided_by_id, void_reason, replaced_by_id"
            " FROM feeding_records ORDER BY id"
        )
    )
    return [tuple(row) for row in rows]


async def test_the_migration_keeps_every_active_row_of_every_farm_and_moves_no_stock(
    client: httpx.AsyncClient,
) -> None:
    owner = await _farm(client, batch_kg=200.0)
    farm_id = int(owner["X-Farm-Id"])
    other = await _farm(client, email="indep-mig@farm.in", name="Mig Farm")
    feeder = await worker_headers(client, owner, "FEEDER", "indep-mig-feeder@farm.in")
    kept = await _dispense(client, feeder, 2.0)
    typo = await _dispense(client, owner, 144.0)
    corrected = await _void(client, owner, typo["id"], replacement=_replacement(14.4))
    assert corrected.status_code == 200, corrected.text
    replacement_id = corrected.json()["replacement"]["id"]
    their_kept = await _dispense(client, other, 1.0, shift="NIGHT")
    their_cancelled = await _dispense(client, other, 9.0)
    assert (await _void(client, other, their_cancelled["id"])).status_code == 200
    async with get_sessionmaker()() as db:
        legacy_id = (
            await db.execute(
                text(
                    "INSERT INTO feeding_records (farm_id, date, shift, bucket, recipe_code,"
                    " qty_kg, created_by_id) SELECT farm_id, date, 'AFTERNOON', 'BREEDING',"
                    " NULL, 0.75, NULL FROM feeding_records WHERE id = :id RETURNING id"
                ),
                {"id": kept["id"]},
            )
        ).scalar_one()
        await db.commit()
    survivors = {kept["id"], replacement_id, their_kept["id"], legacy_id}
    cancelled = {typo["id"], their_cancelled["id"]}
    assert farm_id != int(other["X-Farm-Id"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = await connection.run_sync(_base_rows)
            stock_before = await connection.run_sync(_stock)
            assert {row[0] for row in before} == survivors | cancelled

            await connection.run_sync(_run, "downgrade")
            after_down = await connection.run_sync(_base_rows)
            assert after_down == [row for row in before if row[0] in survivors]
            assert await connection.run_sync(_stock) == stock_before

            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_base_rows) == after_down
            assert await connection.run_sync(_void_columns) == [(None, None, None, None)] * len(
                survivors
            )
            assert await connection.run_sync(_stock) == stock_before

            # The re-created CHECK is live again.
            nested = await connection.begin_nested()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "UPDATE feeding_records SET voided_at = timezone('UTC', now())"
                        " WHERE id = :id"
                    ),
                    {"id": kept["id"]},
                )
            await nested.rollback()
        finally:
            await transaction.rollback()
