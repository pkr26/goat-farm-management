"""health-09: a batch's quarantine protocol closes once no animal of the batch
is left in quarantine, and reopens when an owner's correction brings one back.

Finding be-animals-1. The owner's history correction may take a bought goat
out of QUARANTINE while its batch's protocol is untouched. Before this fix the
batch's duties then stayed PENDING with no way to close them: a linked
deworming or vaccine record needs ACTIVE animals in QUARANTINE, the skip route
refused a batch duty while the batch had any ACTIVE animal, the empty-batch
sweep ran only once no ACTIVE animal was left, and the release needs every
prerequisite done. They stayed overdue on the board until the goat left the
farm, and once a worker ticked any other duty the goat could not even be put
back.

Occupancy is now 'ACTIVE and in QUARANTINE' (plus the kids born there that
only the release moves, breeding-01). When it reaches zero the system closes
the batch's pending duties (skipped_by NULL); a protocol closed while still
untouched is reopened by the owner's correction that brings a goat back.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update

from app.db import get_sessionmaker
from app.models import HISTORY_OVERRIDE_REASON_PREFIX, Animal, BucketMove, Task
from app.services.health import validated_template
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_pooled_baseline
from .test_breeding_extended import post_kidding
from .test_breeding_unrecorded_service import buy_batch, kids_of, recorded
from .test_lock_order_hardening import second_client
from .test_tasks_extended import wait_for_lock_waiters
from .type_helpers import Headers, json_int, json_object

# The reasons the system records (backend/app/services/animals.py). Pinned
# here as text: the owner reads them on the board's Done tab.
LEFT_QUARANTINE = "No batch animals remain in quarantine (owner history correction)"
LEFT_QUARANTINE_AFTER_WORK = (
    "No batch animals remain in quarantine (owner history correction); its protocol had started"
)
EMPTY_BATCH = "Purchase batch has no animals left in the herd"
ORPHANED_KIDS = (
    "No bought animal of this batch is left in the herd; only kids born in quarantine remain"
)
NOT_SKIPPABLE = "Quarantine protocol duties cannot be skipped; complete the required workflow"
NOT_PRISTINE = (
    "This animal cannot leave quarantine by override because its "
    "purchase-batch protocol has started, ended, or is incomplete."
)


def iso(day: date) -> str:
    return day.isoformat()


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
    client: httpx.AsyncClient, owner: Headers, *, tag: str, days_ago: int
) -> tuple[int, int]:
    """A goat bought through Add animal > New purchase: a one-head batch with
    the protocol's duties, dated ``days_ago`` days back."""
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "purchase_date": iso(today() - timedelta(days=days_ago)),
            "purchase_price": 6500,
        },
        headers=owner | {"Idempotency-Key": f"health-09-{tag}"},
    )
    assert created.status_code == 201, created.text
    body = json_object(created.json())
    animal_id = json_int(body["id"])
    async with get_sessionmaker()() as db:
        batch_id = (
            await db.execute(select(Animal.purchase_batch_id).where(Animal.id == animal_id))
        ).scalar_one()
    assert batch_id is not None
    return animal_id, int(batch_id)


async def _batch(
    client: httpx.AsyncClient, owner: Headers, *, count: int, days_ago: int
) -> tuple[int, list[int]]:
    created = await client.post(
        "/api/purchases/new",
        json={
            "date": iso(today() - timedelta(days=days_ago)),
            "supplier": "Nizamabad weekly market",
            "count": count,
            "sex": "F",
            "avg_age_months": 10,
            "create_animals": True,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    batch_id = json_int(json_object(created.json())["id"])
    async with get_sessionmaker()() as db:
        ids = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    assert len(ids) == count
    return batch_id, ids


async def _duties(batch_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.purchase_batch_id == batch_id).order_by(Task.id)
                )
            ).scalars()
        )


async def _bucket(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.current_bucket


async def _override(
    client: httpx.AsyncClient, owner: Headers, animal_id: int, to_bucket: str, reason: str
) -> httpx.Response:
    return await client.post(
        f"/api/animals/{animal_id}/move",
        json={"to_bucket": to_bucket, "history_override": True, "reason": reason},
        headers=owner,
    )


async def _dies(
    client: httpx.AsyncClient, owner: Headers, animal_id: int, on: date | None = None
) -> None:
    died = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": "DEAD", "date": iso(on or today())},
        headers=owner,
    )
    assert died.status_code == 200, died.text


async def _record_linked_dose(
    client: httpx.AsyncClient, owner: Headers, batch_id: int, duty: Task
) -> httpx.Response:
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "task_id": duty.id,
            # herd-round-deferrals-and-spacing: reviewed on the day it is
            # recorded, as the writer judges the deferrals.
            "event_date": iso(duty.due_date),
        },
        headers=owner,
    )
    assert preview.status_code == 200, preview.text
    return await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": preview.json()["target_animal_ids"],
            "type": duty.category,
            "product_name": "Protocol dose",
            "task_id": duty.id,
            "date": iso(duty.due_date),
        },
        headers=owner,
    )


def _closed_by_system(duty: Task, reason: str) -> bool:
    return (
        duty.status == "SKIPPED"
        and duty.skipped_by_id is None
        and duty.skipped_at is not None
        and duty.skip_reason == reason
        and duty.completed_at is None
        and duty.completed_by_id is None
    )


def _pristine(duty: Task) -> bool:
    return (
        duty.status == "PENDING"
        and duty.skipped_by_id is None
        and duty.skipped_at is None
        and duty.skip_reason is None
        and duty.completed_at is None
    )


# ---------------------------------------------------------------------------
# The finding's scenario: a one-head purchase taken out by the owner
# ---------------------------------------------------------------------------
async def test_override_out_of_a_one_head_purchase_closes_its_protocol(
    client: httpx.AsyncClient,
) -> None:
    """be-animals-1's probe: a doe bought through Add animal 50 days ago, taken
    to FOUNDATION by the owner's correction. Every one of her batch's
    duties is closed by the system at once, none can be worked any more, and
    none stays overdue on the board."""
    owner = await owner_with_farm(client)
    animal_id, batch_id = await _managed_purchase(client, owner, tag="H09-ONE", days_ago=50)
    duties = await _duties(batch_id)
    assert len(duties) == await _protocol_rows(batch_id) and all(_pristine(duty) for duty in duties)

    moved = await _override(client, owner, animal_id, "FOUNDATION", "Bought last year")
    assert moved.status_code == 200, moved.text
    assert moved.json()["current_bucket"] == "FOUNDATION"

    closed = await _duties(batch_id)
    assert [duty.id for duty in closed] == [duty.id for duty in duties]
    assert all(_closed_by_system(duty, LEFT_QUARANTINE) for duty in closed), [
        (duty.title, duty.status, duty.skip_reason) for duty in closed
    ]

    # Nothing is left to work: plain completion and the release both refuse.
    inspection = next(duty for duty in closed if duty.category == "QUARANTINE")
    refused = await client.post(f"/api/tasks/{inspection.id}/complete", headers=owner)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "Task is not pending"
    release = next(duty for duty in closed if duty.category == "BUCKET_MOVE")
    refused = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert refused.status_code == 409, refused.text

    board = await client.get("/api/tasks", headers=owner)
    assert board.status_code == 200, board.text
    open_ids = {
        task["id"]
        for tab in ("today", "overdue", "upcoming", "awaiting")
        for task in board.json()[tab]
    }
    assert open_ids.isdisjoint({duty.id for duty in closed})


async def test_reentry_reopens_a_protocol_the_correction_closed(
    client: httpx.AsyncClient,
) -> None:
    """The correction is undone by its mirror image: the owner moves the goat
    back into QUARANTINE and every duty the system closed is PENDING again, as
    if she had never left. The protocol is then untouched once more, so it can
    be closed and reopened again."""
    owner = await owner_with_farm(client)
    animal_id, batch_id = await _managed_purchase(client, owner, tag="H09-BACK", days_ago=10)
    original = await _duties(batch_id)

    for _round in range(2):
        out = await _override(client, owner, animal_id, "FOUNDATION", "Wrong pen recorded")
        assert out.status_code == 200, out.text
        assert all(_closed_by_system(duty, LEFT_QUARANTINE) for duty in await _duties(batch_id))

        back = await _override(client, owner, animal_id, "QUARANTINE", "Still in quarantine")
        assert back.status_code == 200, back.text
        assert back.json()["current_bucket"] == "QUARANTINE"
        reopened = await _duties(batch_id)
        assert [duty.id for duty in reopened] == [duty.id for duty in original]
        assert all(_pristine(duty) for duty in reopened), [
            (duty.title, duty.status, duty.skip_reason) for duty in reopened
        ]
        assert [(duty.due_date, duty.title) for duty in reopened] == [
            (duty.due_date, duty.title) for duty in original
        ]

    # Reopened duties are worked as usual: the arrival inspection completes.
    inspection = next(duty for duty in reopened if duty.category == "QUARANTINE")
    done = await client.post(f"/api/tasks/{inspection.id}/complete", headers=owner)
    assert done.status_code == 200, done.text


async def test_work_started_in_quarantine_still_blocks_the_correction(
    client: httpx.AsyncClient,
) -> None:
    """The correction is still only for an untouched protocol: once a duty is
    done, the goat leaves quarantine through the release alone and nothing is
    closed."""
    owner = await owner_with_farm(client)
    animal_id, batch_id = await _managed_purchase(client, owner, tag="H09-WORK", days_ago=50)
    inspection = next(duty for duty in await _duties(batch_id) if duty.category == "QUARANTINE")
    done = await client.post(f"/api/tasks/{inspection.id}/complete", headers=owner)
    assert done.status_code == 200, done.text

    refused = await _override(client, owner, animal_id, "FOUNDATION", "Late correction")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE
    assert await _bucket(animal_id) == "QUARANTINE"
    assert [duty.status for duty in await _duties(batch_id)].count("PENDING") == (
        await _protocol_rows(batch_id) - 1
    )


# ---------------------------------------------------------------------------
# A batch whose last goat in quarantine leaves the herd
# ---------------------------------------------------------------------------
async def test_work_done_before_the_last_goat_left_is_closed_but_never_reopened(
    client: httpx.AsyncClient,
) -> None:
    """A is taken out by the correction while the protocol is untouched; B,
    still in quarantine, is dewormed and then dies. Nobody is left to dose, so
    the rest closes, with the reason saying the protocol had started: it is no
    untouched protocol, and the owner can no longer put A back in."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await _batch(client, owner, count=2, days_ago=50)
    out = await _override(client, owner, first, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    assert all(_pristine(duty) for duty in await _duties(batch_id))
    # quarantine-v2 round B, repair 4 re-baseline: drenched weeks ago with no
    # day-1 pooled dung sample, the batch would also owe the safety fluke
    # drench (R16 (2), IR20); this test is about the protocol's own rows.
    await seed_pooled_baseline(batch_id)

    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    dosed = await _record_linked_dose(client, owner, batch_id, deworm)
    assert dosed.status_code == 201, dosed.text
    await _dies(client, owner, second)

    after = await _duties(batch_id)
    done = [duty for duty in after if duty.id == deworm.id]
    assert [duty.status for duty in done] == ["DONE"]
    rest = [duty for duty in after if duty.id != deworm.id]
    assert len(rest) == await _protocol_rows(batch_id) - 1
    assert all(_closed_by_system(duty, LEFT_QUARANTINE_AFTER_WORK) for duty in rest), [
        (duty.title, duty.status, duty.skip_reason) for duty in rest
    ]

    refused = await _override(client, owner, first, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE
    assert await _bucket(first) == "FOUNDATION"
    assert [duty.status for duty in await _duties(batch_id)] == [duty.status for duty in after]


async def test_a_legacy_rejection_erased_by_the_closure_never_reopens_the_protocol(
    client: httpx.AsyncClient,
) -> None:
    """A SKIPPED row cannot carry a rejection (ck_tasks_rejection_current_state),
    so closing a duty that had been sent back erases that fact. The closure
    decides 'untouched' before it closes: such a protocol closes as started
    and the correction cannot reopen it."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await _batch(client, owner, count=2, days_ago=20)
    out = await _override(client, owner, first, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    duties = await _duties(batch_id)
    async with get_sessionmaker()() as db:
        owner_id = (
            await db.execute(
                text("SELECT owner_id FROM farms WHERE id = :id"), {"id": int(owner["X-Farm-Id"])}
            )
        ).scalar_one()
        await db.execute(
            update(Task)
            .where(Task.id == duties[0].id)
            .values(rejected_by_id=owner_id, rejected_at=utcnow(), verification_note="sent back")
        )
        await db.commit()

    await _dies(client, owner, second)
    closed = await _duties(batch_id)
    assert all(_closed_by_system(duty, LEFT_QUARANTINE_AFTER_WORK) for duty in closed)
    refused = await _override(client, owner, first, "QUARANTINE", "Put her back")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_PRISTINE


async def test_the_last_goat_dying_after_the_correction_closes_from_untouched(
    client: httpx.AsyncClient,
) -> None:
    """A taken out, B dies before any duty was worked: the protocol closes as
    untouched, so A can still be put back and gets the whole protocol."""
    owner = await owner_with_farm(client)
    batch_id, (first, second) = await _batch(client, owner, count=2, days_ago=12)
    out = await _override(client, owner, first, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    await _dies(client, owner, second)
    assert all(_closed_by_system(duty, LEFT_QUARANTINE) for duty in await _duties(batch_id))

    back = await _override(client, owner, first, "QUARANTINE", "Put her back")
    assert back.status_code == 200, back.text
    assert all(_pristine(duty) for duty in await _duties(batch_id))


async def test_a_goat_still_in_quarantine_keeps_the_protocol_open(
    client: httpx.AsyncClient,
) -> None:
    """Taking one goat of a two-head batch out closes nothing: the other is
    still in quarantine and its duties are worked as before."""
    owner = await owner_with_farm(client)
    batch_id, (first, _second) = await _batch(client, owner, count=2, days_ago=12)
    out = await _override(client, owner, first, "FOUNDATION", "Bought earlier")
    assert out.status_code == 200, out.text
    assert all(_pristine(duty) for duty in await _duties(batch_id))
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    refused = await client.post(
        f"/api/tasks/{deworm.id}/skip", json={"reason": "Not needed"}, headers=owner
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NOT_SKIPPABLE


# ---------------------------------------------------------------------------
# Kids born in quarantine (breeding-01)
# ---------------------------------------------------------------------------
async def _dam_with_a_kid_in_quarantine(
    client: httpx.AsyncClient, owner: Headers
) -> tuple[int, int, int]:
    """A doe bought in kid 50 days ago who kidded on day 3: (batch, dam, kid)."""
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought, count=1)
    record = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, record["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    (kid,) = await kids_of(dam)
    assert kid.current_bucket == "QUARANTINE"
    assert all(_pristine(duty) for duty in await _duties(batch_id))
    return batch_id, dam, kid.id


async def test_kids_born_in_quarantine_keep_the_release_when_their_dam_is_taken_out(
    client: httpx.AsyncClient,
) -> None:
    """The dam is taken out by the correction while her kid, born in
    quarantine, waits for the batch release. Nobody is left to dose, so the
    protocol's doses close, but the release stays for the kid and accepts
    them: at day 45 it moves the kid to RECOVERY, where its dam now is."""
    owner = await owner_with_farm(client)
    batch_id, dam, kid = await _dam_with_a_kid_in_quarantine(client, owner)

    out = await _override(client, owner, dam, "RECOVERY", "Recorded in the wrong pen")
    assert out.status_code == 200, out.text
    duties = await _duties(batch_id)
    (release,) = [duty for duty in duties if duty.category == "BUCKET_MOVE"]
    assert _pristine(release)
    others = [duty for duty in duties if duty.category != "BUCKET_MOVE"]
    assert len(others) == await _protocol_rows(batch_id) - 1
    assert all(_closed_by_system(duty, LEFT_QUARANTINE) for duty in others)

    # The kid still waits for the release: it cannot be skipped.
    skip = await client.post(
        f"/api/tasks/{release.id}/skip", json={"reason": "Nothing left"}, headers=owner
    )
    assert skip.status_code == 409, skip.text
    released = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert released.status_code == 200, released.text
    assert await _bucket(kid) == "RECOVERY"
    assert await _bucket(dam) == "RECOVERY"


async def test_putting_the_dam_back_reopens_her_batch_doses_beside_the_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    batch_id, dam, _kid = await _dam_with_a_kid_in_quarantine(client, owner)
    out = await _override(client, owner, dam, "RECOVERY", "Recorded in the wrong pen")
    assert out.status_code == 200, out.text
    closed = [duty for duty in await _duties(batch_id) if duty.category != "BUCKET_MOVE"]
    assert all(_closed_by_system(duty, LEFT_QUARANTINE) for duty in closed)

    back = await _override(client, owner, dam, "QUARANTINE", "She never left")
    assert back.status_code == 200, back.text
    assert all(_pristine(duty) for duty in await _duties(batch_id))


async def test_the_last_quarantine_kid_taken_out_closes_the_release_nobody_waits_for(
    client: httpx.AsyncClient,
) -> None:
    """The dam died (her batch's doses closed, the release kept for her kid);
    the owner's correction then takes the kid out of quarantine. The release
    has nobody left to move and closes, as it would had the kid died."""
    owner = await owner_with_farm(client)
    batch_id, dam, kid = await _dam_with_a_kid_in_quarantine(client, owner)
    await _dies(client, owner, dam)
    duties = await _duties(batch_id)
    assert all(
        _closed_by_system(duty, ORPHANED_KIDS) for duty in duties if duty.category != "BUCKET_MOVE"
    )
    (release,) = [duty for duty in duties if duty.category == "BUCKET_MOVE"]
    assert _pristine(release)

    out = await _override(client, owner, kid, "FEMALE_KIDS", "Weaned early by hand")
    assert out.status_code == 200, out.text
    (release,) = [duty for duty in await _duties(batch_id) if duty.category == "BUCKET_MOVE"]
    assert _closed_by_system(release, EMPTY_BATCH)


# ---------------------------------------------------------------------------
# The skip route: occupancy is ACTIVE in QUARANTINE, read under the batch row
# ---------------------------------------------------------------------------
async def _strand_the_old_way(animal_id: int) -> None:
    """The state the pre-fix correction left behind: the goat outside
    quarantine, its batch's duties all still PENDING."""
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        db.add(
            BucketMove(
                farm_id=animal.farm_id,
                animal_id=animal.id,
                from_bucket="QUARANTINE",
                to_bucket="FOUNDATION",
                effective_date=today(),
                reason=f"{HISTORY_OVERRIDE_REASON_PREFIX}pre-fix correction",
            )
        )
        animal.current_bucket = "FOUNDATION"
        await db.commit()


async def test_a_stranded_batch_duty_can_be_skipped_once_nobody_is_in_quarantine(
    client: httpx.AsyncClient,
) -> None:
    """A batch stranded before this fix: its goat is ACTIVE, but outside
    quarantine. The skip guard now counts only goats in quarantine, so the
    duty is no longer unskippable."""
    owner = await owner_with_farm(client)
    animal_id, batch_id = await _managed_purchase(client, owner, tag="H09-OLD", days_ago=50)
    await _strand_the_old_way(animal_id)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    skipped = await client.post(
        f"/api/tasks/{deworm.id}/skip", json={"reason": "Dewormed at the seller"}, headers=owner
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == "SKIPPED"


async def test_the_skip_guard_takes_the_batch_row_before_the_duty_row(
    client: httpx.AsyncClient,
) -> None:
    """Bucket membership is not monotonic (a correction can bring a goat back
    into quarantine), so the guard reads occupancy under the batch row, the
    lock every correction, release and closure takes, and takes it before the
    duty's own row (Animal -> Batch -> Task)."""
    owner = await owner_with_farm(client)
    _animal_id, batch_id = await _managed_purchase(client, owner, tag="H09-LOCK", days_ago=50)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")

    holder = get_sessionmaker()()
    await holder.execute(
        text("SELECT id FROM purchase_batches WHERE id = :id FOR UPDATE"), {"id": batch_id}
    )
    response: httpx.Response | None = None
    async with second_client() as skipper:
        request = asyncio.create_task(
            skipper.post(
                f"/api/tasks/{deworm.id}/skip", json={"reason": "Not needed"}, headers=owner
            )
        )
        try:
            await wait_for_lock_waiters(1)
            assert not request.done()
            # The waiting skip holds no lock on the duty yet.
            async with get_sessionmaker()() as probe:
                locked = (
                    await probe.execute(
                        text("SELECT id FROM tasks WHERE id = :id FOR UPDATE NOWAIT"),
                        {"id": deworm.id},
                    )
                ).scalar_one()
                assert locked == deworm.id
                await probe.rollback()
            await holder.rollback()
            async with asyncio.timeout(10):
                response = await request
        finally:
            await holder.rollback()
            await holder.close()
            if not request.done():
                request.cancel()
    assert response is not None
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == NOT_SKIPPABLE


async def test_a_skip_waiting_behind_a_dose_never_deadlocks_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A linked dose holds its duty, then inserts its record against the batch
    row (the foreign key takes FOR KEY SHARE on it). A skip of that duty that
    waits for it holds the batch row already: the guard's lock is FOR SHARE,
    which the insert does not wait for, so the dose commits and the skip then
    finds the duty done. An exclusive batch lock there would deadlock them."""
    owner = await owner_with_farm(client)
    _animal_id, batch_id = await _managed_purchase(client, owner, tag="H09-SHARE", days_ago=50)
    deworm = next(duty for duty in await _duties(batch_id) if duty.category == "DEWORMING")
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": deworm.id},
        headers=owner,
    )
    assert preview.status_code == 200, preview.text

    holds_duty = asyncio.Event()
    permit = asyncio.Event()
    original = validated_template

    async def paused(*args: Any, **kwargs: Any) -> Any:
        # Runs after the dose locked its animals and its duty, before the
        # record is inserted.
        holds_duty.set()
        await permit.wait()
        return await original(*args, **kwargs)

    # api/health calls it by the name it imported.
    monkeypatch.setattr("app.api.health.validated_template", paused)
    dose = asyncio.create_task(
        client.post(
            "/api/health/events",
            json={
                "scope": "batch",
                "purchase_batch_id": batch_id,
                "expected_animal_ids": preview.json()["target_animal_ids"],
                "type": "DEWORMING",
                # medicine-register (CAL-DEWORMING): albendazole is cautioned
                # for a doe from 6 months, so the day-4 drench is fenbendazole.
                "product_name": "Fenbendazole",
                "task_id": deworm.id,
                "date": iso(deworm.due_date),
            },
            headers=owner,
        )
    )
    skip: asyncio.Task[httpx.Response] | None = None
    async with second_client() as skipper:
        try:
            async with asyncio.timeout(15):
                await holds_duty.wait()
            skip = asyncio.create_task(
                skipper.post(
                    f"/api/tasks/{deworm.id}/skip", json={"reason": "Not needed"}, headers=owner
                )
            )
            await wait_for_lock_waiters(1)
            permit.set()
            async with asyncio.timeout(15):
                dosed, skipped = await asyncio.gather(dose, skip)
        finally:
            permit.set()
            pending = [request for request in (dose, skip) if request is not None]
            for request in pending:
                if not request.done():
                    request.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    assert dosed.status_code == 201, dosed.text
    assert skipped.status_code == 409, skipped.text
    assert skipped.json()["detail"] == "Task is not pending"
