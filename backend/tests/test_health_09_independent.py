"""health-09 (be-animals-1), independent tests: try to break the closure of a
purchase batch's quarantine protocol and its reopening.

The finding: the owner's history correction could take a bought goat out of
QUARANTINE while its batch's protocol was untouched, and the batch's
duties then stayed PENDING with no way to close them (a linked dose reaches
only the batch's ACTIVE animals in QUARANTINE, the skip route refused a batch
duty while any batch animal was ACTIVE, the empty-batch sweep ran only once
none was, and the release needs every prerequisite done).

The fix under test: occupancy is 'ACTIVE and in QUARANTINE' (plus the kids
born there that only the release moves); when it reaches zero the system
closes the batch's PENDING duties (skipped_by NULL, with a reason), and the
owner's correction that brings a goat back reopens a protocol the system
closed while it was untouched, never anything else. A dry-run-first script
closes batches stranded before the fix.

These tests aim at what the implementer's own tests leave out: the board and
the dashboard, a reopened protocol run to a real release, bucks, roles and
farms, goats that must keep their protocol, races between corrections,
deaths, skips and completions, a user's skip dressed in the system's reason,
twins born in quarantine, the release guard itself, the repair script against
batches it must never touch, and repeat runs.
"""

from __future__ import annotations

import asyncio
import runpy
from collections.abc import Awaitable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select, text, update

from app.db import get_sessionmaker
from app.models import (
    HISTORY_OVERRIDE_REASON_PREFIX,
    Animal,
    BreedingRecord,
    BucketMove,
    Task,
)
from app.services.animals import close_quarantine_protocol_if_unoccupied
from app.services.breeding import pregnancy_bucket_for
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .quarantine_v2_legacy import seed_pooled_baseline
from .test_breeding_extended import post_kidding, worker_headers
from .test_breeding_unrecorded_service import buy_batch, kids_of, recorded, work_protocol
from .test_lock_order_hardening import second_client
from .test_tasks_extended import wait_for_lock_waiters
from .type_helpers import Headers, json_int, json_object, json_objects

# The reasons the system records, as the owner reads them on the Done tab.
LEFT = "No batch animals remain in quarantine (owner history correction)"
LEFT_AFTER_WORK = (
    "No batch animals remain in quarantine (owner history correction); its protocol had started"
)
EMPTY = "Purchase batch has no animals left in the herd"
ORPHANED = "No bought animal of this batch is left in the herd; only kids born in quarantine remain"
NOT_PENDING = "Task is not pending"
NOT_SKIPPABLE = "Quarantine protocol duties cannot be skipped; complete the required workflow"
NOT_PRISTINE = (
    "This animal cannot leave quarantine by override because its "
    "purchase-batch protocol has started, ended, or is incomplete."
)
PREREQUISITES = "All recorded quarantine prerequisite tasks must be completed first"

_SCRIPT = str(
    Path(__file__).resolve().parents[1] / "scripts" / "close_stranded_quarantine_protocols.py"
)

type RowFacts = tuple[object, ...]


def iso(day: date) -> str:
    return day.isoformat()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _protocol_rows(batch_id: int) -> int:
    """quarantine-v2 round A, repair 1 (S1, INV11): the batch's protocol rows
    as its schedule makes them (14 for a batch with a female, the day-30 vet
    visit's; 13 for males), never a fixed count."""
    from app.models import PurchaseBatch, quarantine_schedule

    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        return len(quarantine_schedule(batch))


async def _managed_purchase(
    client: httpx.AsyncClient,
    owner: Headers,
    tag: str,
    *,
    days_ago: int,
    sex: str = "F",
) -> tuple[int, int]:
    """A goat bought through Add animal > New purchase: always a one-head
    batch with the protocol's duties. Returns (animal id, batch id)."""
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "purchase_date": iso(today() - timedelta(days=days_ago)),
            "purchase_price": 7200,
        },
        headers=owner | {"Idempotency-Key": f"h09-independent-{owner['X-Farm-Id']}-{tag}"},
    )
    assert created.status_code == 201, created.text
    animal_id = json_int(json_object(created.json())["id"])
    async with get_sessionmaker()() as db:
        batch_id = (
            await db.execute(select(Animal.purchase_batch_id).where(Animal.id == animal_id))
        ).scalar_one()
    assert batch_id is not None
    return animal_id, int(batch_id)


async def _duties(batch_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.purchase_batch_id == batch_id).order_by(Task.id)
                )
            ).scalars()
        )


def _facts(task: Task) -> RowFacts:
    """Everything a closure or a reopening could change, or must never."""
    return (
        task.id,
        task.status,
        task.title,
        task.title_key,
        task.title_args,
        task.due_date,
        task.category,
        task.auto_generated,
        task.animal_id,
        task.breeding_record_id,
        task.recur_days,
        task.recurring_series_id,
        task.assigned_role_id,
        task.assigned_user_id,
        task.skipped_by_id,
        task.skipped_at,
        task.skip_reason,
        task.completed_by_id,
        task.completed_at,
        task.verified_by_id,
        task.verified_at,
        task.rejected_by_id,
        task.rejected_at,
        task.verification_note,
    )


async def _batch_facts(batch_id: int) -> list[RowFacts]:
    return [_facts(task) for task in await _duties(batch_id)]


async def _farm_task_facts(farm_id: int) -> list[RowFacts]:
    async with get_sessionmaker()() as db:
        return [
            _facts(task)
            for task in (
                await db.execute(select(Task).where(Task.farm_id == farm_id).order_by(Task.id))
            ).scalars()
        ]


def _system_closed(task: Task, reason: str) -> bool:
    return (
        task.status == "SKIPPED"
        and task.skipped_by_id is None
        and task.skipped_at is not None
        and task.skip_reason == reason
        and task.completed_at is None
        and task.completed_by_id is None
        and task.verified_at is None
        and task.rejected_at is None
    )


def _untouched(task: Task) -> bool:
    return (
        task.status == "PENDING"
        and task.skipped_by_id is None
        and task.skipped_at is None
        and task.skip_reason is None
        and task.completed_at is None
        and task.completed_by_id is None
        and task.rejected_at is None
        and task.verification_note is None
    )


def _states(tasks: list[Task]) -> list[tuple[str, str, str | None]]:
    return [(task.category, task.status, task.skip_reason) for task in tasks]


async def _animal(animal_id: int) -> Animal:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal


async def _bucket(animal_id: int) -> str:
    return (await _animal(animal_id)).current_bucket


async def _override(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, to_bucket: str, reason: str
) -> httpx.Response:
    return await client.post(
        f"/api/animals/{animal_id}/move",
        json={"to_bucket": to_bucket, "history_override": True, "reason": reason},
        headers=headers,
    )


async def _status(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, status: str
) -> httpx.Response:
    return await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": status, "date": iso(today())},
        headers=headers,
    )


async def _skip(
    client: httpx.AsyncClient, headers: Headers, task_id: int, reason: str = "Not needed"
) -> httpx.Response:
    return await client.post(f"/api/tasks/{task_id}/skip", json={"reason": reason}, headers=headers)


async def _board(client: httpx.AsyncClient, headers: Headers) -> dict[str, list[dict[str, Any]]]:
    board = await client.get("/api/tasks", headers=headers)
    assert board.status_code == 200, board.text
    body = json_object(board.json())
    return {
        tab: json_objects(body[tab])
        for tab in ("today", "overdue", "upcoming", "awaiting", "completed")
    }


async def _dashboard_overdue(client: httpx.AsyncClient, headers: Headers) -> tuple[int, set[int]]:
    dashboard = await client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    body = json_object(dashboard.json())
    return json_int(body["overdue_tasks_total"]), {
        json_int(task["id"]) for task in json_objects(body["overdue_tasks"])
    }


async def _strand_the_old_way(animal_id: int, to_bucket: str = "FOUNDATION") -> None:
    """The state the pre-fix correction left: the goat out of quarantine by
    an owner's override, its batch's duties all still PENDING."""
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        db.add(
            BucketMove(
                farm_id=animal.farm_id,
                animal_id=animal.id,
                from_bucket=animal.current_bucket,
                to_bucket=to_bucket,
                effective_date=today(),
                reason=f"{HISTORY_OVERRIDE_REASON_PREFIX}pre-fix correction",
            )
        )
        animal.current_bucket = to_bucket
        await db.commit()


async def _dam_with_kids_in_quarantine(
    client: httpx.AsyncClient, owner: Headers, kids: list[dict[str, str]]
) -> tuple[int, int, list[int]]:
    """A doe bought in kid 50 days ago who kidded in quarantine on day 3:
    (batch, dam, kids)."""
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought, count=1)
    record = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, record["id"], date=iso(bought + timedelta(days=2)), kids=kids
    )
    assert kidded.status_code == 201, kidded.text
    born = await kids_of(dam)
    assert len(born) == len(kids)
    assert all(kid.current_bucket == "QUARANTINE" for kid in born)
    assert all(_untouched(duty) for duty in await _duties(batch_id))
    return batch_id, dam, [kid.id for kid in born]


async def _gather_with_timeout(*requests: Awaitable[httpx.Response]) -> list[httpx.Response]:
    async with asyncio.timeout(30):
        return list(await asyncio.gather(*requests))


def _load_script() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="close_stranded_quarantine_protocols_h09_independent")


async def _run_script(
    script: dict[str, Any], farm_id: int, *, apply: bool, verbose: bool = False
) -> tuple[Any, list[str]]:
    lines: list[str] = []
    totals = await script["repair"](
        get_sessionmaker(), apply=apply, farm_ids=[farm_id], emit=lines.append, verbose=verbose
    )
    return totals, lines


# ---------------------------------------------------------------------------
# 1. The finding's probe, end to end, through the board and the dashboard
# ---------------------------------------------------------------------------
async def test_the_probe_clears_board_and_dashboard_and_the_mirror_correction_restores_them(
    client: httpx.AsyncClient,
) -> None:
    """be-animals-1's probe: a doe bought through Add animal 50 days ago and
    corrected to FOUNDATION. All the duties were overdue; afterwards none
    is on the board's open tabs or the dashboard, each one answers 'not
    pending' to a skip and a completion, and the Done tab gives the reason.
    The mirror correction restores the protocol exactly, row for row. A
    sibling purchase still in quarantine is never touched."""
    owner = await owner_with_farm(client)
    goat, batch_id = await _managed_purchase(client, owner, "IND-PROBE", days_ago=50)
    _sibling, sibling_batch = await _managed_purchase(client, owner, "IND-SIB", days_ago=50)
    sibling_before = await _batch_facts(sibling_batch)
    before = await _duties(batch_id)
    protocol = {duty.id for duty in before}
    rows = await _protocol_rows(batch_id)
    assert len(before) == rows and all(_untouched(duty) for duty in before)
    board = await _board(client, owner)
    assert protocol <= {json_int(task["id"]) for task in board["overdue"]}
    overdue_total, overdue_preview = await _dashboard_overdue(client, owner)
    assert protocol & overdue_preview

    out = await _override(client, owner, goat, "FOUNDATION", "Bought last season")
    assert out.status_code == 200, out.text

    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)
    board = await _board(client, owner)
    open_ids = {
        json_int(task["id"])
        for tab in ("today", "overdue", "upcoming", "awaiting")
        for task in board[tab]
    }
    assert protocol.isdisjoint(open_ids)
    done_tab = {json_int(task["id"]): task for task in board["completed"]}
    assert protocol <= set(done_tab)
    assert all(done_tab[task_id]["skip_reason"] == LEFT for task_id in protocol)
    total_after, preview_after = await _dashboard_overdue(client, owner)
    assert total_after == overdue_total - rows
    assert protocol.isdisjoint(preview_after)
    for duty in closed:
        skipped = await _skip(client, owner, duty.id)
        assert skipped.status_code == 409, skipped.text
        assert skipped.json()["detail"] == NOT_PENDING
        completed = await client.post(f"/api/tasks/{duty.id}/complete", headers=owner)
        assert completed.status_code == 409, completed.text
    assert [_facts(duty) for duty in await _duties(batch_id)] == [_facts(duty) for duty in closed]
    assert await _batch_facts(sibling_batch) == sibling_before

    back = await _override(client, owner, goat, "QUARANTINE", "She is still in quarantine")
    assert back.status_code == 200, back.text
    assert await _batch_facts(batch_id) == [_facts(duty) for duty in before]
    board = await _board(client, owner)
    assert protocol <= {json_int(task["id"]) for task in board["overdue"]}
    total_back, _preview = await _dashboard_overdue(client, owner)
    assert total_back == overdue_total
    assert await _batch_facts(sibling_batch) == sibling_before


# ---------------------------------------------------------------------------
# 2. A reopened protocol is a real protocol: worked and released as usual
# ---------------------------------------------------------------------------
async def test_a_reopened_protocol_is_worked_and_released_like_a_fresh_one(
    client: httpx.AsyncClient,
) -> None:
    """Corrected out and back twice, the goat's doses are recorded through
    their linked forms and the day-45 release moves her to FOUNDATION. A
    released goat can never be corrected back in: nothing reopens done
    work."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, (goat,) = await buy_batch(client, owner, today() - timedelta(days=50), count=1)
    # quarantine-v2 round B, repair 5 (B3): BREEDING takes only a bought goat
    # tested negative for brucellosis.
    await negative_rbpt(farm_id, goat, today() - timedelta(days=21))
    for _round in range(2):
        out = await _override(client, owner, goat, "BREEDING", "Recorded in the wrong pen")
        assert out.status_code == 200, out.text
        assert all(_system_closed(duty, LEFT) for duty in await _duties(batch_id))
        back = await _override(client, owner, goat, "QUARANTINE", "Back to quarantine")
        assert back.status_code == 200, back.text
        assert all(_untouched(duty) for duty in await _duties(batch_id))

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, released.text
    duties = await _duties(batch_id)
    assert [duty.status for duty in duties] == ["DONE"] * await _protocol_rows(batch_id), _states(
        duties
    )
    assert await _bucket(goat) == "FOUNDATION"

    refused = await _override(client, owner, goat, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE
    assert await _batch_facts(batch_id) == [_facts(duty) for duty in duties]
    assert await _bucket(goat) == "FOUNDATION"


# ---------------------------------------------------------------------------
# 3. A bought buck: the male release closes and reopens with the rest
# ---------------------------------------------------------------------------
async def test_a_bought_buck_corrected_out_closes_and_reopens_his_male_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    buck, batch_id = await _managed_purchase(client, owner, "IND-BUCK", days_ago=20, sex="M")
    before = await _duties(batch_id)
    (release,) = [duty for duty in before if duty.category == "BUCKET_MOVE"]
    assert "MALE_KIDS" in release.title

    # quarantine-v2 round B, repair 5 (B3): out to the males' pen, as an
    # untested bought buck may not be moved to BREEDING.
    out = await _override(client, owner, buck, "MALE_KIDS", "Bought as a working buck")
    assert out.status_code == 200, out.text
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)

    back = await _override(client, owner, buck, "QUARANTINE", "Still in quarantine")
    assert back.status_code == 200, back.text
    assert await _batch_facts(batch_id) == [_facts(duty) for duty in before]


# ---------------------------------------------------------------------------
# 4. Only the owner's correction closes or reopens a protocol
# ---------------------------------------------------------------------------
async def test_only_the_owners_correction_closes_or_reopens_the_protocol(
    client: httpx.AsyncClient,
) -> None:
    """A Farm Manager holds animals.move and tasks.complete, but cannot
    override history: neither a correction nor a plain move takes the goat
    out (or back in), and no duty is closed or reopened by trying."""
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager-h09-ind@farm.in")
    goat, batch_id = await _managed_purchase(client, owner, "IND-ROLE", days_ago=30)
    pristine = await _batch_facts(batch_id)

    refused = await _override(client, manager, goat, "FOUNDATION", "Manager correction")
    assert refused.status_code == 403, refused.text
    plain = await client.post(
        f"/api/animals/{goat}/move", json={"to_bucket": "FOUNDATION"}, headers=manager
    )
    assert plain.status_code == 409, plain.text
    assert await _batch_facts(batch_id) == pristine
    assert await _bucket(goat) == "QUARANTINE"

    out = await _override(client, owner, goat, "FOUNDATION", "Owner correction")
    assert out.status_code == 200, out.text
    closed = await _batch_facts(batch_id)

    refused = await _override(client, manager, goat, "QUARANTINE", "Manager puts her back")
    assert refused.status_code == 403, refused.text
    plain = await client.post(
        f"/api/animals/{goat}/move", json={"to_bucket": "QUARANTINE"}, headers=manager
    )
    assert plain.status_code == 409, plain.text
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    skipped = await _skip(client, manager, deworm.id)
    assert skipped.status_code == 409, skipped.text
    assert skipped.json()["detail"] == NOT_PENDING
    assert await _batch_facts(batch_id) == closed
    assert await _bucket(goat) == "FOUNDATION"


# ---------------------------------------------------------------------------
# 5. Tenancy: another farm's protocol is never closed, reopened or skipped
# ---------------------------------------------------------------------------
async def test_another_farms_protocol_is_never_closed_reopened_or_skipped(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, email="other-h09-ind@farm.in", farm_name="Bodhan Farm")
    goat, batch_id = await _managed_purchase(client, owner, "IND-TEN", days_ago=40)
    their_goat, their_batch = await _managed_purchase(client, other, "IND-TEN", days_ago=40)
    theirs = await _batch_facts(their_batch)

    out = await _override(client, owner, goat, "FOUNDATION", "Owner correction")
    assert out.status_code == 200, out.text
    assert all(_system_closed(duty, LEFT) for duty in await _duties(batch_id))
    assert await _batch_facts(their_batch) == theirs

    # The other owner reaches none of this farm's goat or duties, and the
    # other farm's own goat still sits out its protocol.
    mine = await _batch_facts(batch_id)
    cross = await _override(client, other, goat, "QUARANTINE", "Not my goat")
    assert cross.status_code == 404, cross.text
    duty_id = json_int(mine[0][0])
    assert (await _skip(client, other, duty_id)).status_code == 404
    cross_done = await client.post(f"/api/tasks/{duty_id}/complete", headers=other)
    assert cross_done.status_code == 404, cross_done.text
    assert await _batch_facts(batch_id) == mine
    their_deworm = next(duty for duty in await _duties(their_batch) if duty.category == "DEWORMING")
    refused = await _skip(client, other, their_deworm.id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_SKIPPABLE
    assert await _bucket(their_goat) == "QUARANTINE"

    back = await _override(client, owner, goat, "QUARANTINE", "Back in")
    assert back.status_code == 200, back.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))
    assert await _batch_facts(their_batch) == theirs


# ---------------------------------------------------------------------------
# 6. Goats that must keep their protocol
# ---------------------------------------------------------------------------
async def test_a_corrected_goat_dying_leaves_her_quarantined_sisters_protocol_running(
    client: httpx.AsyncClient,
) -> None:
    """A is corrected out and then dies; B is still in quarantine, so the
    protocol stays exactly as it was and B is dosed through it."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await buy_batch(
        client, owner, today() - timedelta(days=50), count=2
    )
    pristine = await _batch_facts(batch_id)
    out = await _override(client, owner, first, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    died = await _status(client, owner, first, "DEAD")
    assert died.status_code == 200, died.text
    assert await _batch_facts(batch_id) == pristine

    # quarantine-v2 round B, repair 4 re-baseline: the crew took the day-1
    # pooled dung sample, so the batch drenched weeks ago owes no safety fluke
    # drench (R16 (2), IR20) beside the protocol's own rows.
    await seed_pooled_baseline(batch_id)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": deworm.id},
        headers=owner,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["target_animal_ids"] == [second]
    dosed = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": [second],
            "type": "DEWORMING",
            # medicine-register (CAL-DEWORMING): albendazole is cautioned for a
            # doe from 6 months, so the day-4 drench is fenbendazole.
            "product_name": "Fenbendazole",
            "task_id": deworm.id,
            "date": iso(deworm.due_date),
        },
        headers=owner,
    )
    assert dosed.status_code == 201, dosed.text
    after = await _duties(batch_id)
    assert [duty.status for duty in after].count("DONE") == 1
    assert [duty.status for duty in after].count("PENDING") == await _protocol_rows(batch_id) - 1


async def test_a_departed_sister_leaves_a_closed_protocol_reopenable_by_the_survivor(
    client: httpx.AsyncClient,
) -> None:
    """Both goats corrected out (closed untouched); one then dies. Nothing
    is pending, so her death changes nothing: the survivor can still be put
    back and gets the whole protocol."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await buy_batch(
        client, owner, today() - timedelta(days=30), count=2
    )
    for goat in (first, second):
        out = await _override(client, owner, goat, "FOUNDATION", "Bought earlier")
        assert out.status_code == 200, out.text
    closed = await _batch_facts(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in await _duties(batch_id))

    died = await _status(client, owner, first, "DEAD")
    assert died.status_code == 200, died.text
    assert await _batch_facts(batch_id) == closed

    back = await _override(client, owner, second, "QUARANTINE", "Put her back")
    assert back.status_code == 200, back.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))


async def test_moves_between_other_pens_never_touch_a_closed_protocol(
    client: httpx.AsyncClient,
) -> None:
    """Once out, the goat's corrections between pens outside quarantine
    neither re-close nor reopen anything; only a correction into QUARANTINE
    reopens, from whichever pen she is in."""
    owner = await owner_with_farm(client)
    goat, batch_id = await _managed_purchase(client, owner, "IND-PENS", days_ago=25)
    # quarantine-v2 round B, repair 5 (B3): BREEDING takes only a bought goat
    # tested negative for brucellosis.
    await negative_rbpt(int(owner["X-Farm-Id"]), goat, today() - timedelta(days=1))
    before = await _batch_facts(batch_id)
    out = await _override(client, owner, goat, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    closed = await _batch_facts(batch_id)
    for pen in ("BREEDING", "RESTING", "FEMALE_KIDS"):
        moved = await _override(client, owner, goat, pen, "Wrong pen")
        assert moved.status_code == 200, moved.text
        assert await _batch_facts(batch_id) == closed
    back = await _override(client, owner, goat, "QUARANTINE", "She never left quarantine")
    assert back.status_code == 200, back.text
    assert await _batch_facts(batch_id) == before


async def test_the_closure_is_a_no_op_when_repeated_or_while_a_goat_is_in_quarantine(
    client: httpx.AsyncClient,
) -> None:
    """The closure is called on every departure and correction: repeated it
    changes nothing (no fresh skipped_at, no new reason), and it never closes
    a protocol while one of the batch's goats is in quarantine."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat, batch_id = await _managed_purchase(client, owner, "IND-AGAIN", days_ago=15)
    _other, open_batch = await _managed_purchase(client, owner, "IND-OPEN", days_ago=15)
    open_before = await _batch_facts(open_batch)
    out = await _override(client, owner, goat, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    closed = await _batch_facts(batch_id)
    for _repeat in range(3):
        async with get_sessionmaker()() as db:
            assert await close_quarantine_protocol_if_unoccupied(db, farm_id, batch_id) == 0
            assert await close_quarantine_protocol_if_unoccupied(db, farm_id, open_batch) == 0
            await db.commit()
    assert await _batch_facts(batch_id) == closed
    assert await _batch_facts(open_batch) == open_before


async def test_a_batchless_quarantined_animal_still_leaves_by_hand(
    client: httpx.AsyncClient,
) -> None:
    """An older import left in QUARANTINE with no purchase batch is moved by
    hand as before (domain.md); it has no protocol to close."""
    owner = await owner_with_farm(client)
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": "IND-OLD",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "date_of_birth": iso(today() - timedelta(days=500)),
            "historical_import_reason": "Bought before the app",
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    animal_id = json_int(json_object(created.json())["id"])
    assert (await _animal(animal_id)).purchase_batch_id is None
    moved = await client.post(
        f"/api/animals/{animal_id}/move", json={"to_bucket": "FOUNDATION"}, headers=owner
    )
    assert moved.status_code == 200, moved.text
    assert await _bucket(animal_id) == "FOUNDATION"


# ---------------------------------------------------------------------------
# 7. Races: the 'was that the last one?' decision is serialised
# ---------------------------------------------------------------------------
async def test_simultaneous_corrections_of_both_goats_close_the_protocol(
    client: httpx.AsyncClient,
) -> None:
    """Both goats of a batch corrected out at the same moment: neither may
    read the other as still in quarantine after it moved, so the protocol
    ends closed, never stranded, and nothing deadlocks."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await buy_batch(
        client, owner, today() - timedelta(days=30), count=2
    )
    holder = get_sessionmaker()()
    await holder.execute(
        text("SELECT id FROM purchase_batches WHERE id = :id FOR UPDATE"), {"id": batch_id}
    )
    responses: list[httpx.Response] = []
    async with second_client() as other_client:
        one = asyncio.create_task(_override(client, owner, first, "FOUNDATION", "Bought earlier"))
        two: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            two = asyncio.create_task(
                _override(other_client, owner, second, "FOUNDATION", "Bought earlier")
            )
            await wait_for_lock_waiters(2)
            await holder.rollback()
            responses = await _gather_with_timeout(one, two)
        finally:
            await holder.rollback()
            await holder.close()
            for request in (one, two):
                if request is not None and not request.done():
                    request.cancel()
    assert [response.status_code for response in responses] == [200, 200], [
        response.text for response in responses
    ]
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)
    assert {await _bucket(first), await _bucket(second)} == {"FOUNDATION"}


async def test_a_correction_racing_the_last_quarantined_goats_death_closes_the_protocol(
    client: httpx.AsyncClient,
) -> None:
    """A is corrected out while B, the other goat in quarantine, dies: in
    either order the protocol ends closed as untouched, so A can be put back."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await buy_batch(
        client, owner, today() - timedelta(days=30), count=2
    )
    holder = get_sessionmaker()()
    await holder.execute(
        text("SELECT id FROM purchase_batches WHERE id = :id FOR UPDATE"), {"id": batch_id}
    )
    responses: list[httpx.Response] = []
    async with second_client() as other_client:
        correction = asyncio.create_task(
            _override(client, owner, first, "FOUNDATION", "Bought earlier")
        )
        death: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            death = asyncio.create_task(_status(other_client, owner, second, "DEAD"))
            await wait_for_lock_waiters(2)
            await holder.rollback()
            responses = await _gather_with_timeout(correction, death)
        finally:
            await holder.rollback()
            await holder.close()
            for request in (correction, death):
                if request is not None and not request.done():
                    request.cancel()
    assert [response.status_code for response in responses] == [200, 200], [
        response.text for response in responses
    ]
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)
    back = await _override(client, owner, first, "QUARANTINE", "Put her back")
    assert back.status_code == 200, back.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))


async def test_a_skip_and_a_reentry_racing_on_a_stranded_batch_never_both_succeed(
    client: httpx.AsyncClient,
) -> None:
    """A batch stranded before the fix (goat outside, duties PENDING): the
    owner skips its deworming while correcting the goat back in. Whichever
    commits first decides the other: a goat back in quarantine with a duty
    skipped by hand would strand the release for good."""
    owner = await owner_with_farm(client)
    goat, batch_id = await _managed_purchase(client, owner, "IND-RACE", days_ago=50)
    await _strand_the_old_way(goat)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")

    holder = get_sessionmaker()()
    await holder.execute(
        text("SELECT id FROM purchase_batches WHERE id = :id FOR UPDATE"), {"id": batch_id}
    )
    responses: list[httpx.Response] = []
    async with second_client() as other_client:
        reentry = asyncio.create_task(_override(client, owner, goat, "QUARANTINE", "Put her back"))
        skip: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            skip = asyncio.create_task(_skip(other_client, owner, deworm.id, "Dosed at the seller"))
            await wait_for_lock_waiters(2)
            await holder.rollback()
            responses = await _gather_with_timeout(reentry, skip)
        finally:
            await holder.rollback()
            await holder.close()
            for request in (reentry, skip):
                if request is not None and not request.done():
                    request.cancel()
    entered, skipped = responses
    assert sorted([entered.status_code, skipped.status_code]) == [200, 409], [
        entered.text,
        skipped.text,
    ]
    duties = await _duties(batch_id)
    if entered.status_code == 200:
        assert skipped.json()["detail"] == NOT_SKIPPABLE
        assert await _bucket(goat) == "QUARANTINE"
        assert all(_untouched(duty) for duty in duties), _states(duties)
    else:
        assert entered.json()["detail"] == NOT_PRISTINE
        assert await _bucket(goat) == "FOUNDATION"
        (by_hand,) = [duty for duty in duties if duty.status == "SKIPPED"]
        assert by_hand.id == deworm.id and by_hand.skipped_by_id is not None


async def test_a_duty_done_while_the_correction_waits_refuses_the_correction(
    client: httpx.AsyncClient,
) -> None:
    """A worker ticks the arrival inspection while the owner's correction
    waits for the batch row: the correction then finds work started and is
    refused. Both must never succeed: that would close a worked protocol as
    untouched, which the mirror correction would reopen."""
    owner = await owner_with_farm(client)
    goat, batch_id = await _managed_purchase(client, owner, "IND-TICK", days_ago=50)
    inspection = next(duty for duty in await _duties(batch_id) if duty.category == "QUARANTINE")
    holder = get_sessionmaker()()
    await holder.execute(
        text("SELECT id FROM purchase_batches WHERE id = :id FOR UPDATE"), {"id": batch_id}
    )
    correction = asyncio.create_task(_override(client, owner, goat, "FOUNDATION", "Bought earlier"))
    try:
        await wait_for_lock_waiters(1)
        async with second_client() as other_client:
            ticked = await other_client.post(f"/api/tasks/{inspection.id}/complete", headers=owner)
        assert ticked.status_code == 200, ticked.text
        await holder.rollback()
        async with asyncio.timeout(30):
            refused = await correction
    finally:
        await holder.rollback()
        await holder.close()
        if not correction.done():
            correction.cancel()
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE
    assert await _bucket(goat) == "QUARANTINE"
    duties = await _duties(batch_id)
    assert [duty.status for duty in duties].count("DONE") == 1
    assert [duty.status for duty in duties].count("PENDING") == (await _protocol_rows(batch_id) - 1)


async def test_a_completion_waiting_behind_the_correction_finds_the_duty_closed(
    client: httpx.AsyncClient,
) -> None:
    """The other order: the correction holds the protocol rows first, a
    worker's tick waits behind it and then finds the duty closed. The
    protocol stays closed as untouched, so the goat can still be put back."""
    owner = await owner_with_farm(client)
    goat, batch_id = await _managed_purchase(client, owner, "IND-WAIT", days_ago=50)
    inspection = next(duty for duty in await _duties(batch_id) if duty.category == "QUARANTINE")
    holder = get_sessionmaker()()
    await holder.execute(
        text("SELECT id FROM tasks WHERE id = :id FOR UPDATE"), {"id": inspection.id}
    )
    responses: list[httpx.Response] = []
    async with second_client() as other_client:
        correction = asyncio.create_task(
            _override(client, owner, goat, "FOUNDATION", "Bought earlier")
        )
        tick: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            tick = asyncio.create_task(
                other_client.post(f"/api/tasks/{inspection.id}/complete", headers=owner)
            )
            await wait_for_lock_waiters(2)
            await holder.rollback()
            responses = await _gather_with_timeout(correction, tick)
        finally:
            await holder.rollback()
            await holder.close()
            for request in (correction, tick):
                if request is not None and not request.done():
                    request.cancel()
    moved, ticked = responses
    assert moved.status_code == 200, moved.text
    assert ticked.status_code == 409, ticked.text
    assert ticked.json()["detail"] == NOT_PENDING
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)
    back = await _override(client, owner, goat, "QUARANTINE", "Put her back")
    assert back.status_code == 200, back.text


# ---------------------------------------------------------------------------
# 8. Never a general unskip
# ---------------------------------------------------------------------------
async def test_a_users_skip_worded_like_the_system_closure_is_never_reopened(
    client: httpx.AsyncClient,
) -> None:
    """On a batch stranded before the fix nobody is in quarantine, so the
    owner may skip a duty by hand, even typing the system's own reason. That
    is a user's decision (skipped_by set): the protocol counts as started,
    the goat cannot be put back, and closing the rest says so."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat, batch_id = await _managed_purchase(client, owner, "IND-MIMIC", days_ago=50)
    await _strand_the_old_way(goat)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    skipped = await _skip(client, owner, deworm.id, LEFT)
    assert skipped.status_code == 200, skipped.text
    by_hand = next(duty for duty in await _duties(batch_id) if duty.id == deworm.id)
    assert by_hand.status == "SKIPPED" and by_hand.skipped_by_id is not None
    assert by_hand.skip_reason == LEFT

    refused = await _override(client, owner, goat, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE

    totals, lines = await _run_script(_load_script(), farm_id, apply=True)
    assert totals.duties_closed == await _protocol_rows(batch_id) - 1, lines
    after = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT_AFTER_WORK) for duty in after if duty.id != deworm.id), (
        _states(after)
    )
    assert _facts(next(duty for duty in after if duty.id == deworm.id)) == _facts(by_hand)
    refused = await _override(client, owner, goat, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert await _bucket(goat) == "FOUNDATION"


# ---------------------------------------------------------------------------
# 9. Kids born in quarantine (breeding-01)
# ---------------------------------------------------------------------------
async def test_twins_hold_the_release_until_the_last_one_is_taken_out(
    client: httpx.AsyncClient,
) -> None:
    """The dam died, so her batch's doses closed while her twins wait for the
    release. Taking one twin out leaves the release for the other; taking the
    second out closes it: nobody is left to move."""
    owner = await owner_with_farm(client)
    batch_id, dam, (first, second) = await _dam_with_kids_in_quarantine(
        client, owner, [{"sex": "F"}, {"sex": "M"}]
    )
    died = await _status(client, owner, dam, "DEAD")
    assert died.status_code == 200, died.text
    duties = await _duties(batch_id)
    (release,) = [duty for duty in duties if duty.category == "BUCKET_MOVE"]
    assert _untouched(release)
    assert all(_system_closed(duty, ORPHANED) for duty in duties if duty.category != "BUCKET_MOVE")

    out = await _override(client, owner, first, "FEMALE_KIDS", "Hand-reared")
    assert out.status_code == 200, out.text
    assert await _batch_facts(batch_id) == [_facts(duty) for duty in duties]
    skip = await _skip(client, owner, release.id, "One kid left")
    assert skip.status_code == 409, skip.text
    assert skip.json()["detail"] == NOT_SKIPPABLE

    out = await _override(client, owner, second, "MALE_KIDS", "Hand-reared")
    assert out.status_code == 200, out.text
    (release,) = [duty for duty in await _duties(batch_id) if duty.category == "BUCKET_MOVE"]
    assert _system_closed(release, EMPTY)


async def test_the_last_kid_dying_after_its_dam_was_taken_out_lets_her_back_in(
    client: httpx.AsyncClient,
) -> None:
    """The dam is corrected out (her doses closed untouched, the release kept
    for her kid); the kid then dies in quarantine. The release has nobody to
    move and closes as untouched too, so putting the dam back reopens all
    duties."""
    owner = await owner_with_farm(client)
    batch_id, dam, (kid,) = await _dam_with_kids_in_quarantine(client, owner, [{"sex": "F"}])
    out = await _override(client, owner, dam, "RECOVERY", "Recorded in the wrong pen")
    assert out.status_code == 200, out.text
    duties = await _duties(batch_id)
    (release,) = [duty for duty in duties if duty.category == "BUCKET_MOVE"]
    assert _untouched(release)

    died = await _status(client, owner, kid, "DEAD")
    assert died.status_code == 200, died.text
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)

    back = await _override(client, owner, dam, "QUARANTINE", "She never left")
    assert back.status_code == 200, back.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))


async def test_a_kid_taken_out_while_its_dam_is_in_quarantine_closes_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    batch_id, dam, (kid,) = await _dam_with_kids_in_quarantine(client, owner, [{"sex": "M"}])
    pristine = await _batch_facts(batch_id)
    out = await _override(client, owner, kid, "MALE_KIDS", "Recorded in the wrong pen")
    assert out.status_code == 200, out.text
    assert await _batch_facts(batch_id) == pristine
    assert await _bucket(dam) == "QUARANTINE"


async def test_the_release_never_accepts_system_closures_while_a_bought_goat_is_in_quarantine(
    client: httpx.AsyncClient,
) -> None:
    """The release accepts the system's closures only while no bought goat of
    the batch is in quarantine: one there has her own doses to take first.
    (Only a reopening brings her back, which reopens them; this pins the
    guard itself.)"""
    owner = await owner_with_farm(client)
    batch_id, dam, (kid,) = await _dam_with_kids_in_quarantine(client, owner, [{"sex": "F"}])
    out = await _override(client, owner, dam, "RECOVERY", "Recorded in the wrong pen")
    assert out.status_code == 200, out.text
    (release,) = [duty for duty in await _duties(batch_id) if duty.category == "BUCKET_MOVE"]

    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == dam).values(current_bucket="QUARANTINE"))
        await db.commit()
    refused = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert refused.status_code == 409, refused.text
    assert PREREQUISITES in refused.text
    assert await _bucket(kid) == "QUARANTINE"

    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == dam).values(current_bucket="RECOVERY"))
        await db.commit()
    released = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert released.status_code == 200, released.text
    assert await _bucket(kid) == "RECOVERY"
    assert await _bucket(dam) == "RECOVERY"


async def test_a_kid_release_after_work_started_still_moves_the_kid_and_keeps_the_doe_out(
    client: httpx.AsyncClient,
) -> None:
    """A is corrected out while the protocol is untouched; B, bought in kid,
    kids in quarantine, is dewormed and then dies. The rest of the doses
    close as started work and the release stays for B's kid: before the fix
    it could never be completed (A was ACTIVE outside quarantine) and the kid
    waited in quarantine for good. A cannot be put back."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (first, second) = await buy_batch(client, owner, bought, count=2)
    out = await _override(client, owner, first, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    record = await recorded(client, owner, second, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, record["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    (kid,) = await kids_of(second)
    # quarantine-v2 round B, repair 4 re-baseline: the crew took the day-1
    # pooled dung sample, so the batch drenched weeks ago owes no safety fluke
    # drench (R16 (2), IR20) beside the protocol's own rows.
    await seed_pooled_baseline(batch_id)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": deworm.id},
        headers=owner,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["target_animal_ids"] == [second]
    dosed = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": [second],
            "type": "DEWORMING",
            # medicine-register (CAL-DEWORMING): albendazole is cautioned for a
            # doe from 6 months, so the day-4 drench is fenbendazole.
            "product_name": "Fenbendazole",
            "task_id": deworm.id,
            "date": iso(deworm.due_date),
        },
        headers=owner,
    )
    assert dosed.status_code == 201, dosed.text
    died = await _status(client, owner, second, "DEAD")
    assert died.status_code == 200, died.text

    duties = await _duties(batch_id)
    (release,) = [duty for duty in duties if duty.category == "BUCKET_MOVE"]
    assert _untouched(release)
    rest = [duty for duty in duties if duty.id not in {release.id, deworm.id}]
    assert len(rest) == await _protocol_rows(batch_id) - 2
    assert all(_system_closed(duty, LEFT_AFTER_WORK) for duty in rest), _states(rest)
    released = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert released.status_code == 200, released.text
    assert await _bucket(kid.id) == "FEMALE_KIDS"
    assert await _bucket(first) == "FOUNDATION"
    refused = await _override(client, owner, first, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE


# ---------------------------------------------------------------------------
# 10. A pregnant arrival corrected to her pen keeps her own duties
# ---------------------------------------------------------------------------
async def test_a_pregnant_arrival_corrected_out_keeps_her_pregnancy_duties(
    client: httpx.AsyncClient,
) -> None:
    """Only the batch's protocol rows close: her own pregnancy duties (and
    the pen moves the correction schedules) are left exactly as they are."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    estimate = bought - timedelta(days=60)
    record = await recorded(client, owner, doe, estimate, bought)
    breeding_id = json_int(record["id"])

    async def pregnancy_duties() -> list[RowFacts]:
        async with get_sessionmaker()() as db:
            return [
                _facts(task)
                for task in (
                    await db.execute(
                        select(Task).where(Task.breeding_record_id == breeding_id).order_by(Task.id)
                    )
                ).scalars()
            ]

    before = await pregnancy_duties()
    pen = pregnancy_bucket_for((today() - estimate).days)
    out = await _override(client, owner, doe, pen, "She was in the pregnancy pen")
    assert out.status_code == 200, out.text
    assert all(_system_closed(duty, LEFT) for duty in await _duties(batch_id))
    after = await pregnancy_duties()
    assert len(after) > len(before)
    assert after[: len(before)] == before
    assert all(row[1] == "PENDING" for row in after[len(before) :])
    async with get_sessionmaker()() as db:
        pregnancy = await db.get(BreedingRecord, breeding_id)
        assert pregnancy is not None and pregnancy.outcome == "CONFIRMED_PREGNANT"


# ---------------------------------------------------------------------------
# 11. The repair script against batches it must never touch
# ---------------------------------------------------------------------------
async def test_the_repair_closes_only_the_stranded_batch_and_leaves_every_other_row_alone(
    client: httpx.AsyncClient,
) -> None:
    """A farm with a released batch, a batch still worked in quarantine with
    one goat corrected out, a batch the app already closed, a batch whose
    goats all died, and one batch stranded before the fix. The dry-run
    writes nothing; --apply closes the stranded batch alone; a second run
    finds nothing."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)

    released_batch, (released_goat,) = await buy_batch(client, owner, bought, count=1)
    release_id = await work_protocol(client, owner, farm_id, released_batch)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, released.text

    open_batch, (outside, _inside) = await buy_batch(client, owner, bought, count=2)
    out = await _override(client, owner, outside, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text

    closed_goat, closed_batch = await _managed_purchase(client, owner, "IND-CLOSED", days_ago=50)
    out = await _override(client, owner, closed_goat, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text

    dead_batch, dead_goats = await buy_batch(client, owner, bought, count=2)
    for goat in dead_goats:
        died = await _status(client, owner, goat, "DEAD")
        assert died.status_code == 200, died.text

    stranded_goat, stranded_batch = await _managed_purchase(
        client, owner, "IND-STRAND", days_ago=50
    )
    await _strand_the_old_way(stranded_goat)

    untouchable = (released_batch, open_batch, closed_batch, dead_batch)
    kept = {batch: await _batch_facts(batch) for batch in untouchable}
    everything = await _farm_task_facts(farm_id)
    script = _load_script()

    rows = await _protocol_rows(stranded_batch)
    dry, lines = await _run_script(script, farm_id, apply=False, verbose=True)
    assert lines[0] == (
        f"farm={farm_id} batch={stranded_batch} closed={rows} release_kept=False "
        f'outside_quarantine="IND-STRAND" reason="{LEFT}"'
    ), lines
    assert len(lines) == rows + 1, lines
    assert (dry.batches_scanned, dry.batches_closed, dry.duties_closed) == (1, 1, rows)
    assert await _farm_task_facts(farm_id) == everything

    applied, lines = await _run_script(script, farm_id, apply=True)
    assert len(lines) == 1 and f"batch={stranded_batch} " in lines[0], lines
    assert (applied.batches_closed, applied.duties_closed, applied.batches_applied) == (1, rows, 1)
    assert all(_system_closed(duty, LEFT) for duty in await _duties(stranded_batch))
    for batch, facts in kept.items():
        assert await _batch_facts(batch) == facts, batch
    assert await _bucket(stranded_goat) == "FOUNDATION"
    assert await _bucket(released_goat) == "FOUNDATION"

    after_apply = await _farm_task_facts(farm_id)
    again, lines = await _run_script(script, farm_id, apply=True)
    assert lines == [] and again.batches_closed == 0 and again.duties_closed == 0
    assert await _farm_task_facts(farm_id) == after_apply


async def test_the_repair_reads_a_sent_back_duty_as_started_work(
    client: httpx.AsyncClient,
) -> None:
    """A stranded batch whose arrival inspection was sent back by the
    manager (rejected: PENDING with a rejection fact). Closing it erases the
    rejection (a SKIPPED row cannot keep one), so the closure must say the
    protocol had started, and the goat can never be put back."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat, batch_id = await _managed_purchase(client, owner, "IND-SENT", days_ago=50)
    await _strand_the_old_way(goat)
    inspection = next(duty for duty in await _duties(batch_id) if duty.category == "QUARANTINE")
    async with get_sessionmaker()() as db:
        owner_id = (
            await db.execute(text("SELECT owner_id FROM farms WHERE id = :id"), {"id": farm_id})
        ).scalar_one()
        await db.execute(
            update(Task)
            .where(Task.id == inspection.id)
            .values(rejected_by_id=owner_id, rejected_at=utcnow(), verification_note="Redo")
        )
        await db.commit()

    rows = await _protocol_rows(batch_id)
    totals, lines = await _run_script(_load_script(), farm_id, apply=True)
    assert totals.duties_closed == rows, lines
    assert lines == [
        f"farm={farm_id} batch={batch_id} closed={rows} release_kept=False "
        f'outside_quarantine="IND-SENT" reason="{LEFT_AFTER_WORK}"'
    ]
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT_AFTER_WORK) for duty in closed), _states(closed)
    refused = await _override(client, owner, goat, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE


async def test_the_repair_keeps_a_kids_release_and_a_second_run_changes_nothing(
    client: httpx.AsyncClient,
) -> None:
    """A dam stranded out of quarantine before the fix while her kid waits
    there: the repair closes her doses as untouched and keeps the release.
    Every later run lists the batch again (its release is pending) and
    writes nothing; the dam can still be put back, which reopens the doses
    beside the release."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, dam, (kid,) = await _dam_with_kids_in_quarantine(client, owner, [{"sex": "M"}])
    await _strand_the_old_way(dam, "RECOVERY")
    script = _load_script()

    first, lines = await _run_script(script, farm_id, apply=True)
    assert (first.duties_closed, first.releases_kept) == (
        await _protocol_rows(batch_id) - 1,
        1,
    ), lines
    closed = await _batch_facts(batch_id)
    (release,) = [duty for duty in await _duties(batch_id) if duty.category == "BUCKET_MOVE"]
    assert _untouched(release)
    for _repeat in range(2):
        again, lines = await _run_script(script, farm_id, apply=True)
        assert lines == [], lines
        assert (again.batches_closed, again.duties_closed) == (0, 0)
        dry, lines = await _run_script(script, farm_id, apply=False, verbose=True)
        assert lines == [], lines
        assert dry.duties_closed == 0
        assert await _batch_facts(batch_id) == closed

    back = await _override(client, owner, dam, "QUARANTINE", "She never left")
    assert back.status_code == 200, back.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))
    assert await _bucket(kid) == "QUARANTINE"


# ---------------------------------------------------------------------------
# 12. More exits and generations of the protocol
# ---------------------------------------------------------------------------
async def test_once_the_kids_release_ran_the_dam_can_never_be_put_back(
    client: httpx.AsyncClient,
) -> None:
    """The dam is corrected out to RECOVERY while her kid waits; at day 45
    the release moves the kid to her. The release is done work: the closed
    doses are never reopened and the dam stays out."""
    owner = await owner_with_farm(client)
    batch_id, dam, (kid,) = await _dam_with_kids_in_quarantine(client, owner, [{"sex": "M"}])
    out = await _override(client, owner, dam, "RECOVERY", "Recorded in the wrong pen")
    assert out.status_code == 200, out.text
    (release,) = [duty for duty in await _duties(batch_id) if duty.category == "BUCKET_MOVE"]
    released = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert released.status_code == 200, released.text
    assert await _bucket(kid) == "RECOVERY"
    after = await _batch_facts(batch_id)

    refused = await _override(client, owner, dam, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE
    assert await _batch_facts(batch_id) == after
    assert await _bucket(dam) == "RECOVERY"


async def test_culling_the_last_quarantined_goat_closes_like_a_death(
    client: httpx.AsyncClient,
) -> None:
    """A cull is allowed in quarantine (a sale is not): when it takes the
    last goat in quarantine while her sister was corrected out, the protocol
    closes as untouched and the sister can be put back."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await buy_batch(
        client, owner, today() - timedelta(days=20), count=2
    )
    out = await _override(client, owner, first, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    sold = await _status(client, owner, second, "SOLD")
    assert sold.status_code == 409, sold.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))
    culled = await _status(client, owner, second, "CULLED")
    assert culled.status_code == 200, culled.text
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)
    back = await _override(client, owner, first, "QUARANTINE", "Put her back")
    assert back.status_code == 200, back.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))


async def test_legacy_supplier_titles_close_untouched_and_reopen_unchanged(
    client: httpx.AsyncClient,
) -> None:
    """Rows written before RT-HIJ-3 carry a '[<supplier> #id]' prefix (and a
    male batch's release from before animals-01 names FOUNDATION). The
    closure must still read such a protocol as untouched, so the repair
    closes it with the reopenable reason, and the owner's correction brings
    the rows back exactly as they were written."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    buck, batch_id = await _managed_purchase(client, owner, "IND-LEGACY", days_ago=30, sex="M")
    async with get_sessionmaker()() as db:
        for duty in await _duties(batch_id):
            phrase = duty.title.split("] ", 1)[1]
            if duty.category == "BUCKET_MOVE":
                phrase = phrase.replace("release to MALE_KIDS", "release to FOUNDATION")
            await db.execute(
                update(Task)
                .where(Task.id == duty.id)
                .values(title=f"[Nizamabad shandy #{batch_id}] {phrase}")
            )
        await db.commit()
    legacy = await _batch_facts(batch_id)
    await _strand_the_old_way(buck, "BREEDING")

    totals, lines = await _run_script(_load_script(), farm_id, apply=True)
    assert totals.duties_closed == await _protocol_rows(batch_id), lines
    assert all(_system_closed(duty, LEFT) for duty in await _duties(batch_id))
    back = await _override(client, owner, buck, "QUARANTINE", "Still in quarantine")
    assert back.status_code == 200, back.text
    assert await _batch_facts(batch_id) == legacy


async def test_the_vet_and_mover_tablets_lose_the_closed_duties_and_get_them_back(
    client: httpx.AsyncClient,
) -> None:
    """The shed tablets (view=worker): the vet's doses and checks and the
    mover's release leave both boards when the correction closes them, and
    come back to the same crew when the mirror correction reopens them."""
    owner = await owner_with_farm(client)
    vet = await worker_headers(client, owner, "VET", "vet-h09-ind@farm.in")
    mover = await worker_headers(client, owner, "MOVER", "mover-h09-ind@farm.in")
    goat, batch_id = await _managed_purchase(client, owner, "IND-TAB", days_ago=50)
    duties = await _duties(batch_id)
    vet_duties = {duty.id for duty in duties if duty.category != "BUCKET_MOVE"}
    (release,) = [duty for duty in duties if duty.category == "BUCKET_MOVE"]

    async def tablet(headers: Headers) -> set[int]:
        board = await client.get("/api/tasks", params={"view": "worker"}, headers=headers)
        assert board.status_code == 200, board.text
        body = json_object(board.json())
        return {
            json_int(row["id"]) for tab in ("today", "overdue") for row in json_objects(body[tab])
        }

    assert vet_duties <= await tablet(vet)
    assert release.id in await tablet(mover)

    out = await _override(client, owner, goat, "FOUNDATION", "Bought last season")
    assert out.status_code == 200, out.text
    assert vet_duties.isdisjoint(await tablet(vet))
    assert release.id not in await tablet(mover)

    back = await _override(client, owner, goat, "QUARANTINE", "Still in quarantine")
    assert back.status_code == 200, back.text
    assert vet_duties <= await tablet(vet)
    assert release.id in await tablet(mover)


async def test_a_dose_queued_behind_the_correction_is_refused_and_records_nothing(
    client: httpx.AsyncClient,
) -> None:
    """The vet's linked deworming and the owner's correction reach the goat
    together; the correction goes first. The dose must then be refused: a
    record written for a goat already out of quarantine, against a duty the
    correction closed as untouched, would be work the mirror correction
    could never see."""
    owner = await owner_with_farm(client)
    goat, batch_id = await _managed_purchase(client, owner, "IND-DOSE", days_ago=50)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": deworm.id},
        headers=owner,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["target_animal_ids"] == [goat]

    holder = get_sessionmaker()()
    await holder.execute(text("SELECT id FROM animals WHERE id = :id FOR UPDATE"), {"id": goat})
    responses: list[httpx.Response] = []
    async with second_client() as other_client:
        correction = asyncio.create_task(
            _override(client, owner, goat, "FOUNDATION", "Bought last season")
        )
        dose: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            dose = asyncio.create_task(
                other_client.post(
                    "/api/health/events",
                    json={
                        "scope": "batch",
                        "purchase_batch_id": batch_id,
                        "expected_animal_ids": [goat],
                        "type": "DEWORMING",
                        # medicine-register (CAL-DEWORMING): fenbendazole, so
                        # the only refusal is the correction's, never an
                        # albendazole caution for this doe.
                        "product_name": "Fenbendazole",
                        "task_id": deworm.id,
                        "date": iso(deworm.due_date),
                    },
                    headers=owner,
                )
            )
            await wait_for_lock_waiters(2)
            await holder.rollback()
            responses = await _gather_with_timeout(correction, dose)
        finally:
            await holder.rollback()
            await holder.close()
            for request in (correction, dose):
                if request is not None and not request.done():
                    request.cancel()
    moved, dosed = responses
    assert moved.status_code == 200, moved.text
    assert dosed.status_code == 409, dosed.text
    closed = await _duties(batch_id)
    assert all(_system_closed(duty, LEFT) for duty in closed), _states(closed)
    async with get_sessionmaker()() as db:
        recorded_doses = (
            await db.execute(
                text("SELECT count(*) FROM health_events WHERE animal_id = :id"), {"id": goat}
            )
        ).scalar_one()
    assert recorded_doses == 0
    back = await _override(client, owner, goat, "QUARANTINE", "Still in quarantine")
    assert back.status_code == 200, back.text
    assert all(_untouched(duty) for duty in await _duties(batch_id))
