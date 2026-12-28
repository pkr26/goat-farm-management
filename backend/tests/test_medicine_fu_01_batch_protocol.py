"""medicine-fu-01 repair: a quarantine batch's tick duties and its protocol.

Task.purchase_batch_id marks a step of a purchase batch's 45-day quarantine
protocol: the day-45 release, the occupied-batch skip guard,
batch_protocol_state (the owner's correction, health-09's reopen) and the
protocol closure read every linked row as one. Only
services._common._add_protocol_task writes it. A batch's tick recheck and
re-treat name the batch in title_args instead, so they never hold the
release, and a failure after the batch left quarantine re-treats the pens
its goats are in (_retreat_places).

The tests marked INTERIM pin how a release behaves while a batch's tick
check is open, failed or unclear. Release gating on tick checks belongs to
quarantine-v2 (the approved plan's hand-off); it flips them on purpose.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from app.db import get_sessionmaker
from app.models import Animal, PurchaseBatch, Task, quarantine_schedule
from app.services.animals import (
    EMPTY_BATCH_SKIP_REASON,
    LEFT_QUARANTINE_SKIP_REASON,
    batch_protocol_state,
    lock_batch_protocol,
)
from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import (
    CYPERMETHRIN,
    board,
    counted,
    farm_checks,
    farm_tasks,
    goats,
    medicine_check,
    recheck,
)
from .medicine_register_helpers import days_ago, record, set_bucket
from .role_change_helpers import worker
from .test_breeding_unrecorded_service import batch_tasks, buy_batch, work_protocol

TICK_KEYS = ("tick_recheck", "tick_retreat", "buy_tick_drug")
# The protocol's keys for both release variants, read from the schedule
# itself (this file imports nothing the repair adds, so each row fails on its
# own on a tree without it).
PROTOCOL_KEYS = frozenset(
    item["title_key"]
    for sex in ("F", "M")
    for item in quarantine_schedule(PurchaseBatch(id=1, farm_id=1, date=date(2027, 1, 4), sex=sex))
)
AMITRAZ = "Amitraz 12.5% EC"
JsonObject = dict[str, Any]


async def _treat_batch(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    batch_id: int,
    goat_ids: list[int],
    treated: date,
    tick_check: JsonObject,
) -> list[JsonObject]:
    resp = await record(
        client,
        owner,
        201,
        scope="batch",
        purchase_batch_id=batch_id,
        expected_animal_ids=sorted(goat_ids),
        date=treated,
        tick_check=tick_check,
        type="TREATMENT",
        product_name=CYPERMETHRIN,
        route="TOPICAL",
    )
    rows: list[JsonObject] = resp.json()
    return rows


async def _fail(
    client: httpx.AsyncClient, owner: dict[str, str], check_id: int, goat_ids: list[int]
) -> None:
    out = await recheck(
        client,
        owner,
        check_id,
        [(goat_id, 8) for goat_id in goat_ids],
        failure_confirmed=True,
        application_ok=True,
    )
    assert out.json()["result"] == "FAILED"


async def _protocol_state(farm_id: int, batch_id: int) -> str:
    async with get_sessionmaker()() as db:
        batch, tasks = await lock_batch_protocol(db, farm_id, batch_id)
        assert batch is not None
        state = batch_protocol_state(batch, tasks)
        await db.rollback()
        return state


async def _linked_keys(farm_id: int) -> dict[int, list[str | None]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task.purchase_batch_id, Task.title_key).where(
                    Task.farm_id == farm_id, Task.purchase_batch_id.is_not(None)
                )
            )
        ).all()
    out: dict[int, list[str | None]] = {}
    for batch_id, key in rows:
        out.setdefault(int(batch_id), []).append(key)
    return out


async def _release(
    client: httpx.AsyncClient, owner: dict[str, str], farm_id: int, batch_id: int
) -> None:
    release_id = await work_protocol(client, owner, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, released.text


async def _buckets(goat_ids: list[int]) -> set[str]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(Animal.current_bucket).where(Animal.id.in_(goat_ids)))
        ).scalars()
        return {str(bucket) for bucket in rows}


async def _batch_preview(
    client: httpx.AsyncClient, owner: dict[str, str], batch_id: int
) -> httpx.Response:
    return await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id},
        headers=owner,
    )


# ---------------------------------------------------------------------------
# RB01, RB02, RB16: the tick duties name the batch and leave the protocol alone
# ---------------------------------------------------------------------------
async def test_rb01_batch_tick_duties_name_the_batch_and_leave_the_protocol_alone(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    vet = await worker(client, owner, "VET", "mfu01-rb01-vet@farm.in")
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=10), count=3)
    await _treat_batch(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15, 15])
    )
    (check,) = await farm_checks(farm_id)
    await _fail(client, owner, check.id, goat_ids)
    for key in ("tick_recheck", "tick_retreat"):
        (duty,) = await farm_tasks(farm_id, key)
        assert duty.purchase_batch_id is None, key
        assert duty.title_args["batch"] == batch_id, key
    (buy,) = await farm_tasks(farm_id, "buy_tick_drug")
    assert buy.purchase_batch_id is None
    rows = await batch_tasks(farm_id, batch_id)
    # quarantine-v2 re-baseline: the protocol v2's 14 steps (13 for males).
    assert len(rows) == 14
    assert {row.title_key for row in rows} <= PROTOCOL_KEYS
    assert await _protocol_state(farm_id, batch_id) == "pristine"
    detail = await client.get(f"/api/purchases/{batch_id}", headers=owner)
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["tasks"]) == 14
    assert not {row["title_key"] for row in detail.json()["tasks"]} & set(TICK_KEYS)
    listed = await client.get("/api/purchases", headers=owner)
    (mine,) = [row for row in listed.json()["batches"] if row["id"] == batch_id]
    assert mine["open_tasks"] == 14
    # The boards read TaskOut: the owner's and the vet's (the tablet's source).
    for headers in (owner, vet):
        shown = {row["title_key"]: row for row in await board(client, headers)}
        assert shown["tick_retreat"]["purchase_batch_id"] is None
        assert shown["tick_retreat"]["title_args"]["batch"] == batch_id
        assert shown["tick_retreat"]["requires_form"] is False
    owners = {row["title_key"]: row for row in await board(client, owner)}
    assert owners["tick_recheck"]["purchase_batch_id"] is None
    assert owners["tick_recheck"]["title_args"]["batch"] == batch_id
    assert owners["tick_recheck"]["requires_form"] is True


@pytest.mark.parametrize("answer", ["COUNTED", "NOT_COUNTED", "NO_TICKS", "TEST_DIP"])
async def test_rb02_every_answer_leaves_exactly_the_schedule_linked(
    client: httpx.AsyncClient, answer: str
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=10), count=2)
    tick = counted(goat_ids, [15, 15]) if answer == "COUNTED" else {"answer": answer}
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(1), tick)
    rechecks = await farm_tasks(farm_id, "tick_recheck")
    if answer in ("COUNTED", "NOT_COUNTED"):
        (duty,) = rechecks
        assert duty.purchase_batch_id is None and duty.title_args["batch"] == batch_id
    else:
        assert rechecks == []
    linked = await _linked_keys(farm_id)
    assert len(linked[batch_id]) == 14  # quarantine-v2 re-baseline
    assert set(linked[batch_id]) <= PROTOCOL_KEYS
    assert await _protocol_state(farm_id, batch_id) == "pristine"


async def test_rb16_a_male_batch_keeps_its_eleven_rows_and_its_release_key(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(
        client, owner, today() - timedelta(days=10), count=2, sex="M"
    )
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(1), counted(goat_ids, [9, 9]))
    rows = await batch_tasks(farm_id, batch_id)
    # quarantine-v2 re-baseline: a male batch's 13 steps (no day-30 vet visit).
    assert len(rows) == 13
    assert "quarantine_release_males" in {row.title_key for row in rows}
    assert await _protocol_state(farm_id, batch_id) == "pristine"


# ---------------------------------------------------------------------------
# RB03, RB04, RB17: the owner's correction, a dead batch, a duty with no check
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("voided_first", [False, True])
async def test_rb03_the_owners_correction_still_crosses_the_fence_after_a_batch_tick_check(
    client: httpx.AsyncClient, voided_first: bool
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=3), count=1)
    rows = await _treat_batch(client, owner, batch_id, goat_ids, today(), {"answer": "NOT_COUNTED"})
    if voided_first:
        # The record void skips the recheck in the owner's name, which the
        # protocol state would have read as 'started' while it was linked.
        voided = await client.post(
            f"/api/health/events/{rows[0]['id']}/void",
            json={"reason": "Wrong batch", "scope": "entry", "lift_withdrawal_acknowledged": True},
            headers=owner,
        )
        assert voided.status_code == 200, voided.text
        (skipped,) = await farm_tasks(farm_id, "tick_recheck")
        assert skipped.status == "SKIPPED" and skipped.skipped_by_id is not None
    out = await client.post(
        f"/api/animals/{goat_ids[0]}/move",
        json={"to_bucket": "FOUNDATION", "history_override": True, "reason": "Bought for the herd"},
        headers=owner,
    )
    assert out.status_code == 200, out.text
    protocol = await batch_tasks(farm_id, batch_id)
    assert {row.status for row in protocol} == {"SKIPPED"}
    assert {row.skip_reason for row in protocol} == {LEFT_QUARANTINE_SKIP_REASON}
    assert {row.skipped_by_id for row in protocol} == {None}
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == ("SKIPPED" if voided_first else "PENDING")
    back = await client.post(
        f"/api/animals/{goat_ids[0]}/move",
        json={"to_bucket": "QUARANTINE", "history_override": True, "reason": "Wrong pen"},
        headers=owner,
    )
    assert back.status_code == 200, back.text
    assert {row.status for row in await batch_tasks(farm_id, batch_id)} == {"PENDING"}


async def test_rb04_a_dead_batch_closes_its_protocol_and_leaves_the_recheck_closable(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "mfu01-rb04-mgr@farm.in")
    vet = await worker(client, owner, "VET", "mfu01-rb04-vet@farm.in")
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=5), count=1)
    await _treat_batch(client, owner, batch_id, goat_ids, today(), {"answer": "NOT_COUNTED"})
    died = await client.post(
        f"/api/animals/{goat_ids[0]}/status", json={"new_status": "DEAD"}, headers=owner
    )
    assert died.status_code == 200, died.text
    protocol = await batch_tasks(farm_id, batch_id)
    assert {row.status for row in protocol} == {"SKIPPED"}
    assert {row.skip_reason for row in protocol} == {EMPTY_BATCH_SKIP_REASON}
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == "PENDING" and duty.skip_reason is None
    (check,) = await farm_checks(farm_id)
    page = await client.get(f"/api/health/tick-checks/{check.id}", headers=owner)
    assert page.status_code == 200, page.text
    assert page.json()["pickable"] == []
    shown = {row["id"]: row for row in await board(client, vet)}
    assert shown[duty.id]["requires_form"] is True
    bare = await client.post(f"/api/tasks/{duty.id}/complete", headers=vet)
    assert bare.status_code == 409, bare.text
    skipped = await client.post(
        f"/api/tasks/{duty.id}/skip",
        json={"reason": "The batch died before its recheck"},
        headers=manager,
    )
    assert skipped.status_code == 200, skipped.text


async def test_rb04_a_counted_check_whose_goats_all_died_is_recorded_unclear(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=12), count=2)
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15]))
    for goat_id in goat_ids:
        died = await client.post(
            f"/api/animals/{goat_id}/status", json={"new_status": "DEAD"}, headers=owner
        )
        assert died.status_code == 200, died.text
    (check,) = await farm_checks(farm_id)
    out = await recheck(client, owner, check.id, [(goat_id, None) for goat_id in goat_ids])
    assert out.json()["result"] == "UNCLEAR"
    assert out.json()["unclear_reason"] == "NONE_LEFT"
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    assert duty.status == "DONE"


async def test_rb17_a_recheck_duty_whose_check_is_gone_is_still_skippable(
    client: httpx.AsyncClient,
) -> None:
    """As a downgrade and upgrade of a1c3e5f7b9d2 leave it: the duty
    survives as a plain duty while its check row is gone."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "mfu01-rb17-mgr@farm.in")
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=10), count=2)
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(1), {"answer": "NOT_COUNTED"})
    (check,) = await farm_checks(farm_id)
    async with get_sessionmaker()() as db:
        await db.execute(text("DELETE FROM tick_checks WHERE id = :id"), {"id": check.id})
        await db.commit()
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    shown = {row["id"]: row for row in await board(client, owner)}
    assert shown[duty.id]["requires_form"] is True
    skipped = await client.post(
        f"/api/tasks/{duty.id}/skip",
        json={"reason": "Its tick check is gone"},
        headers=manager,
    )
    assert skipped.status_code == 200, skipped.text


# ---------------------------------------------------------------------------
# RB05-RB07, RB15: the release, the skips and the voids
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("bought", "treated", "answer"),
    [(46, 6, "NOT_COUNTED"), (46, 6, "COUNTED"), (44, 0, "NOT_COUNTED"), (44, 0, "COUNTED")],
)
async def test_rb05_a_batch_treated_late_is_released_and_rechecked_after(
    client: httpx.AsyncClient, bought: int, treated: int, answer: str
) -> None:
    """INTERIM until quarantine-v2: the recheck window is still open on
    release day (a treatment on day 41 or on the release day itself)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=bought), count=2)
    tick = counted(goat_ids, [15, 15]) if answer == "COUNTED" else {"answer": answer}
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(treated), tick)
    await _release(client, owner, farm_id, batch_id)
    assert await _buckets(goat_ids) == {"FOUNDATION"}
    if treated >= 5:
        (check,) = await farm_checks(farm_id)
        done = await recheck(client, owner, check.id, [(goat_ids[0], 0), (goat_ids[1], 0)])
        assert done.json()["result"] == "WORKED"
        (duty,) = await farm_tasks(farm_id, "tick_recheck")
        assert duty.status == "DONE"


async def test_rb06_a_batch_retreat_is_skipped_by_the_manager_the_owner_and_the_tablet(
    client: httpx.AsyncClient,
) -> None:
    async def failed_batch(headers: dict[str, str]) -> tuple[int, int, Task]:
        farm_id = int(headers["X-Farm-Id"])
        batch_id, goat_ids = await buy_batch(client, headers, today() - timedelta(days=20), count=2)
        await _treat_batch(
            client, headers, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15])
        )
        (check,) = await farm_checks(farm_id)
        await _fail(client, headers, check.id, goat_ids)
        (retreat,) = await farm_tasks(farm_id, "tick_retreat")
        return farm_id, batch_id, retreat

    owner = await owner_with_farm(client)
    manager = await worker(client, owner, "MANAGER", "mfu01-rb06-mgr@farm.in")
    farm_id, batch_id, retreat = await failed_batch(owner)
    skipped = await client.post(
        f"/api/tasks/{retreat.id}/skip",
        json={"reason": "Re-treated with amitraz, recorded on its own record"},
        headers=manager,
    )
    assert skipped.status_code == 200, skipped.text
    assert await _protocol_state(farm_id, batch_id) == "pristine"

    second = await owner_with_farm(client, "mfu01-rb06-owner2@farm.in", "Beta Farm")
    farm_id, batch_id, retreat = await failed_batch(second)
    by_owner = await client.post(
        f"/api/tasks/{retreat.id}/skip", json={"reason": "Done by hand"}, headers=second
    )
    assert by_owner.status_code == 200, by_owner.text
    assert await _protocol_state(farm_id, batch_id) == "pristine"

    third = await owner_with_farm(client, "mfu01-rb06-owner3@farm.in", "Gamma Farm")
    vet = await worker(client, third, "VET", "mfu01-rb06-vet@farm.in")
    farm_id, batch_id, retreat = await failed_batch(third)
    key = {"Idempotency-Key": "tablet-outbox-retreat-skip-1"}
    first = await client.post(
        f"/api/tasks/{retreat.id}/skip", json={"reason": "Skipped on the tablet"}, headers=vet | key
    )
    assert first.status_code == 200, first.text
    again = await client.post(
        f"/api/tasks/{retreat.id}/skip", json={"reason": "Skipped on the tablet"}, headers=vet | key
    )
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "SKIPPED"
    assert await _protocol_state(farm_id, batch_id) == "pristine"


async def test_rb15_a_recheck_is_skipped_while_its_batch_waits_in_quarantine(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "mfu01-rb15-mgr@farm.in")
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=20), count=2)
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(7), {"answer": "NOT_COUNTED"})
    async with get_sessionmaker()() as db:
        # The window closed yesterday (a check saved on its last day, kept
        # one day back): nothing about the skip depends on the window.
        await db.execute(
            text(
                "UPDATE tick_checks SET treated_on = treated_on - 1, "
                "recheck_from = recheck_from - 1, recheck_to = recheck_to - 1 "
                "WHERE farm_id = :farm"
            ),
            {"farm": farm_id},
        )
        await db.commit()
    (duty,) = await farm_tasks(farm_id, "tick_recheck")
    skipped = await client.post(
        f"/api/tasks/{duty.id}/skip",
        json={"reason": "The recheck window passed without a count"},
        headers=manager,
    )
    assert skipped.status_code == 200, skipped.text
    assert await _protocol_state(farm_id, batch_id) == "pristine"
    second = await owner_with_farm(client, "mfu01-rb15-owner2@farm.in", "Beta Farm")
    second_farm = int(second["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, second, today() - timedelta(days=20), count=1)
    await _treat_batch(client, second, batch_id, goat_ids, days_ago(1), {"answer": "NOT_COUNTED"})
    (duty,) = await farm_tasks(second_farm, "tick_recheck")
    by_owner = await client.post(
        f"/api/tasks/{duty.id}/skip", json={"reason": "No tick check here"}, headers=second
    )
    assert by_owner.status_code == 200, by_owner.text


async def test_rb07_a_record_void_after_a_batch_failure_frees_the_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=50), count=2)
    rows = await _treat_batch(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15])
    )
    (check,) = await farm_checks(farm_id)
    await _fail(client, owner, check.id, goat_ids)
    voided = await client.post(
        f"/api/health/events/{rows[0]['id']}/void",
        json={"reason": "Wrong batch", "scope": "entry", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text
    assert voided.json()["tick_checks_voided"] == [check.id]
    assert voided.json()["tick_drug_after"] == "PYRETHROID"
    for key in ("tick_retreat", "buy_tick_drug"):
        (duty,) = await farm_tasks(farm_id, key)
        assert duty.status == "SKIPPED", key
    await _release(client, owner, farm_id, batch_id)


async def test_rb11_no_extra_batch_rows_after_every_tick_path(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=20), count=2)
    other_id, other_goats = await buy_batch(client, owner, today() - timedelta(days=20), count=1)

    async def eleven_each() -> None:
        linked = await _linked_keys(farm_id)
        for each in (batch_id, other_id):
            assert len(linked[each]) == 14, each  # quarantine-v2 re-baseline
            assert set(linked[each]) <= PROTOCOL_KEYS

    rows = await _treat_batch(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15])
    )
    await _treat_batch(client, owner, other_id, other_goats, days_ago(1), {"answer": "NOT_COUNTED"})
    await eleven_each()
    (check, _other_check) = await farm_checks(farm_id)
    await _fail(client, owner, check.id, goat_ids)
    await eleven_each()
    redone = await client.post(
        f"/api/health/tick-checks/{check.id}/recheck/void",
        json={
            "reason": "Counted the wrong goats",
            "replacement": {"goats": [{"animal_id": g, "ticks": 0} for g in goat_ids]},
        },
        headers={**owner, "Idempotency-Key": "rb11-void-recheck"},
    )
    assert redone.status_code == 200, redone.text
    await eleven_each()
    voided = await client.post(
        f"/api/health/events/{rows[0]['id']}/void",
        json={"reason": "Wrong batch", "scope": "entry", "lift_withdrawal_acknowledged": True},
        headers=owner,
    )
    assert voided.status_code == 200, voided.text
    await eleven_each()


# ---------------------------------------------------------------------------
# RB12: a failure after the batch left quarantine re-treats the pens it is in
# ---------------------------------------------------------------------------
async def test_rb12_a_failure_after_the_release_re_treats_the_pens_the_goats_are_in(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    residents = await goats(client, owner, "RB12-R", 2)
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=46), count=3)
    async with get_sessionmaker()() as db:
        male = await db.get(Animal, goat_ids[2])
        assert male is not None
        male.sex = "M"
        await db.commit()
    await _treat_batch(
        client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15, 15])
    )
    await _release(client, owner, farm_id, batch_id)
    (check,) = await farm_checks(farm_id)
    await _fail(client, owner, check.id, goat_ids)
    retreats = await farm_tasks(farm_id, "tick_retreat")
    assert [duty.title_args.get("bucket") for duty in retreats] == ["FOUNDATION", "MALE_KIDS"]
    for duty in retreats:
        assert "batch" not in duty.title_args
        assert duty.title_args["check_id"] == check.id
        assert duty.title_args["next"] == "AMITRAZ"
        assert duty.purchase_batch_id is None and duty.status == "PENDING"
        assert duty.title.startswith(f"Re-treat {duty.title_args['bucket']} for ticks now")
        assert len(duty.title) <= 200
    assert len(await farm_tasks(farm_id, "buy_tick_drug")) == 1
    preview = await _batch_preview(client, owner, batch_id)
    assert preview.status_code == 400, preview.text
    pen = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=sorted([*residents, goat_ids[0], goat_ids[1]]),
        type="TREATMENT",
        product_name=AMITRAZ,
        route="TOPICAL",
    )
    ask = pen["tick_check"]
    assert ask["asked"] is True
    assert sorted(ask["eligible_animal_ids"]) == sorted(residents)
    assert {(row["animal_id"], row["why"]) for row in ask["ineligible"]} == {
        (goat_ids[0], "RECENTLY_TREATED"),
        (goat_ids[1], "RECENTLY_TREATED"),
    }
    voided = await client.post(
        f"/api/health/tick-checks/{check.id}/recheck/void",
        json={"reason": "Counted the goats of another pen"},
        headers={**owner, "Idempotency-Key": "rb12-void"},
    )
    assert voided.status_code == 200, voided.text
    assert {duty.status for duty in await farm_tasks(farm_id, "tick_retreat")} == {"SKIPPED"}


@pytest.mark.parametrize(
    ("moved", "expected"),
    [
        ({1: "PREGNANCY_LATE"}, [(None, "FOUNDATION")]),
        ({0: "PREGNANCY_LATE", 1: "DELIVERY"}, [("batch", None)]),
    ],
)
async def test_rb12_a_late_pregnant_or_kidding_pen_is_never_re_treated_whole(
    client: httpx.AsyncClient, moved: dict[int, str], expected: list[tuple[str | None, str | None]]
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=46), count=2)
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15]))
    await _release(client, owner, farm_id, batch_id)
    for index, bucket in moved.items():
        await set_bucket(goat_ids[index], bucket)
    (check,) = await farm_checks(farm_id)
    await _fail(client, owner, check.id, goat_ids)
    got = [
        ("batch" if "batch" in duty.title_args else None, duty.title_args.get("bucket"))
        for duty in await farm_tasks(farm_id, "tick_retreat")
    ]
    assert got == expected
    for duty in await farm_tasks(farm_id, "tick_retreat"):
        if "batch" in duty.title_args:
            assert duty.title_args["batch"] == batch_id


async def test_rb12_a_goat_taken_out_before_the_verdict_gets_its_pen_and_the_batch_its_own(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=12), count=2)
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15]))
    out = await client.post(
        f"/api/animals/{goat_ids[0]}/move",
        json={"to_bucket": "FOUNDATION", "history_override": True, "reason": "Bought for the herd"},
        headers=owner,
    )
    assert out.status_code == 200, out.text
    (check,) = await farm_checks(farm_id)
    await _fail(client, owner, check.id, goat_ids)
    got = [
        (duty.title_args.get("batch"), duty.title_args.get("bucket"))
        for duty in await farm_tasks(farm_id, "tick_retreat")
    ]
    assert got == [(batch_id, None), (None, "FOUNDATION")]


# ---------------------------------------------------------------------------
# RB13, RB14: INTERIM releases until quarantine-v2 gates them
# ---------------------------------------------------------------------------
async def test_rb13_interim_a_batch_with_a_pending_retreat_is_released(
    client: httpx.AsyncClient,
) -> None:
    """INTERIM until quarantine-v2: a FAILED batch check's re-treat still
    pending on release day does not hold the release. The re-treat keeps its
    batch name, closes by Done or the manager's skip, and its goats are
    treated by pen where they now are."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=50), count=2)
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15]))
    (check,) = await farm_checks(farm_id)
    await _fail(client, owner, check.id, goat_ids)
    await _release(client, owner, farm_id, batch_id)
    (retreat,) = await farm_tasks(farm_id, "tick_retreat")
    assert retreat.status == "PENDING" and retreat.title_args["batch"] == batch_id
    options = await client.get("/api/health/purchase-batches", headers=owner)
    assert options.json()["batches"] == []
    assert (await _batch_preview(client, owner, batch_id)).status_code == 400
    pen = await medicine_check(
        client,
        owner,
        scope="bucket",
        bucket="FOUNDATION",
        animal_ids=goat_ids,
        type="TREATMENT",
        product_name=AMITRAZ,
        route="TOPICAL",
    )
    assert pen["tick_check"]["asked"] is True
    treated = await record(
        client,
        owner,
        201,
        scope="bucket",
        bucket="FOUNDATION",
        expected_animal_ids=sorted(goat_ids),
        date=today(),
        tick_check={"answer": "NOT_COUNTED"},
        type="TREATMENT",
        product_name=AMITRAZ,
        route="TOPICAL",
    )
    assert treated.status_code == 201
    done = await client.post(f"/api/tasks/{retreat.id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    second = await owner_with_farm(client, "mfu01-rb13-owner2@farm.in", "Beta Farm")
    second_farm = int(second["X-Farm-Id"])
    second_manager = await worker(client, second, "MANAGER", "mfu01-rb13-mgr2@farm.in")
    batch_id, goat_ids = await buy_batch(client, second, today() - timedelta(days=50), count=2)
    await _treat_batch(client, second, batch_id, goat_ids, days_ago(6), counted(goat_ids, [15, 15]))
    (check,) = await farm_checks(second_farm)
    await _fail(client, second, check.id, goat_ids)
    await _release(client, second, second_farm, batch_id)
    (retreat,) = await farm_tasks(second_farm, "tick_retreat")
    skipped = await client.post(
        f"/api/tasks/{retreat.id}/skip",
        json={"reason": "Treated the pen with amitraz"},
        headers=second_manager,
    )
    assert skipped.status_code == 200, skipped.text


@pytest.mark.parametrize("state", ["SKIPPED_ON_TABLET", "NO_BEFORE_COUNT", "APPLICATION", "FEW"])
async def test_rb14_interim_an_unsettled_batch_tick_check_does_not_hold_the_release(
    client: httpx.AsyncClient, state: str
) -> None:
    """INTERIM until quarantine-v2 (its release rule decides): a FAILED
    check whose re-treat was skipped with the tablet's fixed reason, and a
    recount that still found live ticks without a FAILED verdict."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    vet = await worker(client, owner, "VET", f"mfu01-rb14-{state.lower()}@farm.in")
    batch_id, goat_ids = await buy_batch(client, owner, today() - timedelta(days=50), count=2)
    if state == "NO_BEFORE_COUNT":
        tick: JsonObject = {"answer": "NOT_COUNTED"}
    elif state == "FEW":
        tick = counted(goat_ids, [5, 5])
    else:
        tick = counted(goat_ids, [15, 15])
    await _treat_batch(client, owner, batch_id, goat_ids, days_ago(6), tick)
    (check,) = await farm_checks(farm_id)
    if state == "SKIPPED_ON_TABLET":
        await _fail(client, owner, check.id, goat_ids)
        (retreat,) = await farm_tasks(farm_id, "tick_retreat")
        skip = await client.post(
            f"/api/tasks/{retreat.id}/skip",
            json={"reason": "Skipped on the tablet"},
            headers=vet | {"Idempotency-Key": "tablet-outbox-rb14"},
        )
        assert skip.status_code == 200, skip.text
    else:
        counts: list[tuple[int, int | None]] = [(goat_id, 8) for goat_id in goat_ids]
        if state == "APPLICATION":
            out = await recheck(
                client, owner, check.id, counts, failure_confirmed=True, application_ok=False
            )
        else:
            out = await recheck(client, owner, check.id, counts)
        assert out.json()["result"] == "UNCLEAR"
        assert (
            out.json()["unclear_reason"]
            == {
                "NO_BEFORE_COUNT": "NO_BEFORE_COUNT",
                "APPLICATION": "APPLICATION",
                "FEW": "FEW_TICKS",
            }[state]
        )
    await _release(client, owner, farm_id, batch_id)
