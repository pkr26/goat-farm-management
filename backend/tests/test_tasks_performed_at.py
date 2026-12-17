"""duties-02 (x-time-money-units-4, fe-worker-offline-10): tablet work is dated
when it was done, not when the tablet's saved action reached the server.

The worker tablet saves a Done or Skip on the device and sends it later: after
the signal returns, after the next sign-in, or once the worker confirms an
offline draft. The server used to date every such action on arrival: weaned
kids and their dam moved a day late, the dam's re-breed prompt a day late, a
quarantine release recorded late, and a repeating duty's next date slipped by
the delay. POST /api/tasks/{id}/complete now takes an optional body and
POST /api/tasks/{id}/skip an optional field, ``performed_at``: the device's
own time for the action, which the server bounds (services/tasks.py
resolve_work_time):

* within the last 7 days and at most 5 minutes ahead (capped at now);
* never before a scheduled duty's due date (farm day), nor before the duty
  was created or sent back;
* otherwise the action is dated on arrival, as before.

The accepted time is completed_at / skipped_at; its farm day dates the animal
moves, the re-breed prompt and the next occurrence of a repeating duty. A move
recorded while the action waited keeps its place first in the animal's
history. A release still joins the herd's rounds as of the day it reached the
server. Without a device time, the idempotency fingerprint is byte-identical
to the one before this change, so an outbox replay saved by an older tablet
build still matches its committed result.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select, update

import app.api.tasks as tasks_api
import app.services.tasks as task_service
from app.db import get_sessionmaker
from app.models import BucketMove, IdempotencyRecord, Task, TaskStatus
from app.models.species import GOAT_PROFILE
from app.schemas.tasks import TaskCompleteIn, TaskSkipReasonIn
from app.services._common import REBREED_AFTER_RESTING_DAYS
from app.services.idempotency import _request_hashes
from app.utils import business_date, today, utcnow

from .conftest import owner_with_farm
from .test_cadence import purchase_batch
from .test_feeding_weaning_overdue import _litter_kidded_days_ago
from .test_hfu_02_release_rounds import (
    ARRIVAL,
    CCPP_TITLE,
    batch_animals,
    catch_up_rounds,
    dose_through_round,
    herd,
    herd_round,
    ist_morning,
    targets,
    task_row,
    work_protocol,
)
from .test_tasks_extended import make_duty, make_pregnancy
from .type_helpers import json_int

FARM_TIMEZONE = "Asia/Kolkata"
IST = ZoneInfo(FARM_TIMEZONE)
COMPLETE = "POST /api/tasks/{task_id}/complete"
SKIP = "POST /api/tasks/{task_id}/skip"


def farm_time(day: date, hour: int, minute: int = 0) -> datetime:
    """``hour:minute`` on ``day`` on the farm's clock (IST), as an aware instant."""
    return datetime.combine(day, time(hour, minute), tzinfo=IST)


def as_sent(instant: datetime) -> str:
    """The tablet's ``new Date().toISOString()`` for this instant."""
    return instant.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def stored(instant: datetime) -> datetime:
    """How completed_at / skipped_at store an instant: naive UTC."""
    return instant.astimezone(UTC).replace(tzinfo=None)


def pin_now(monkeypatch: pytest.MonkeyPatch, now: datetime) -> date:
    """The task service's clock (resolve_work_time's bounds) at ``now`` (naive
    UTC), and the farm's today the task routes and the service read with it.
    Returns that farm day."""
    day = business_date(now, FARM_TIMEZONE)
    monkeypatch.setattr(task_service, "utcnow", lambda: now)
    monkeypatch.setattr(task_service, "today", lambda _timezone=None: day)
    monkeypatch.setattr(tasks_api, "today", lambda _timezone=None: day)
    return day


async def task_of(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def backdate(task_id: int, *, created_at: datetime) -> None:
    """The duty existed from ``created_at`` (naive UTC): the fixtures create
    it at the wall clock's now, after the work this module dates."""
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == task_id).values(created_at=created_at))
        await db.commit()


async def pending_task(farm_id: int, category: str, animal_id: int | None = None) -> Task:
    async with get_sessionmaker()() as db:
        stmt = select(Task).where(
            Task.farm_id == farm_id,
            Task.category == category,
            Task.status == TaskStatus.PENDING.value,
        )
        if animal_id is not None:
            stmt = stmt.where(Task.animal_id == animal_id)
        (task,) = (await db.execute(stmt.order_by(Task.id))).scalars().all()
        return task


async def series(series_id: str) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.recurring_series_id == series_id)
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def moves_of(animal_id: int) -> list[BucketMove]:
    """The animal's bucket history in the order it was written."""
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(BucketMove)
                    .where(BucketMove.animal_id == animal_id)
                    .order_by(BucketMove.moved_at, BucketMove.id)
                )
            ).scalars()
        )


async def board(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, list[int]]:
    response = await client.get("/api/tasks", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    return {
        tab: [int(task["id"]) for task in body[tab]] for tab in ("today", "overdue", "upcoming")
    }


# ---------------------------------------------------------------------------
# The findings: a weaning saved on the tablet and sent the next day.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("device_time", [True, False], ids=["device-time", "no-device-time"])
async def test_weaning_saved_on_the_tablet_and_sent_next_day_is_dated_the_day_it_was_done(
    client: httpx.AsyncClient, device_time: bool
) -> None:
    """The Mover weans a doe's twins at 18:00 on the day the duty fell due,
    with no signal; the saved Done reaches the server the next morning. The
    kids' and the dam's moves, her rest and her re-breed prompt start that
    evening's day, not the delivery day. Without a device time the old dating
    stands."""
    headers = await owner_with_farm(client, email="duties02-weaning@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    doe_id, kid_ids = await _litter_kidded_days_ago(client, headers, GOAT_PROFILE.weaning_days + 1)
    farm_today = today(FARM_TIMEZONE)
    yesterday = farm_today - timedelta(days=1)
    weaning = await pending_task(farm_id, "WEANING", doe_id)
    assert weaning.due_date == yesterday
    # The duty was on the board from the kidding on.
    await backdate(weaning.id, created_at=stored(farm_time(yesterday, 6)) - timedelta(days=60))
    performed = farm_time(yesterday, 18)
    before = utcnow()

    done = await client.post(
        f"/api/tasks/{weaning.id}/complete",
        json={"performed_at": as_sent(performed)} if device_time else None,
        headers=headers | {"Idempotency-Key": "tablet-wean-1"},
    )

    assert done.status_code == 200, done.text
    row = await task_of(weaning.id)
    work_day = yesterday if device_time else farm_today
    if device_time:
        assert row.completed_at == stored(performed)
    else:
        assert row.completed_at is not None and row.completed_at >= before
    for kid_id in kid_ids:
        weaned = (await moves_of(kid_id))[-1]
        assert (weaned.from_bucket, weaned.effective_date) == ("RECOVERY", work_day)
        assert weaned.to_bucket in ("MALE_KIDS", "FEMALE_KIDS")
    rested = (await moves_of(doe_id))[-1]
    assert (rested.from_bucket, rested.to_bucket, rested.effective_date) == (
        "RECOVERY",
        "RESTING",
        work_day,
    )
    rebreed = await pending_task(farm_id, "REBREED", doe_id)
    assert rebreed.due_date == work_day + timedelta(days=REBREED_AFTER_RESTING_DAYS)
    assert rebreed.title_args["due_date"] == rebreed.due_date.isoformat()


async def test_a_weaning_is_never_dated_inside_a_hold_cleared_after_the_work(
    client: httpx.AsyncClient,
) -> None:
    """The Mover's Done of yesterday evening reaches the server while the vet
    has the dam under a suspected-PPR hold, which refuses the weaning; the vet
    clears the hold this morning and the saved Done is retried. A hold refuses
    every move until it is cleared, so the moves are dated the clearance day,
    not inside the hold; completed_at keeps when the work was done."""
    headers = await owner_with_farm(client, email="duties02-hold@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    doe_id, kid_ids = await _litter_kidded_days_ago(client, headers, GOAT_PROFILE.weaning_days + 1)
    farm_today = today(FARM_TIMEZONE)
    yesterday = farm_today - timedelta(days=1)
    weaning = await pending_task(farm_id, "WEANING", doe_id)
    await backdate(weaning.id, created_at=stored(farm_time(yesterday, 6)) - timedelta(days=60))
    held = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": doe_id,
            "type": "TREATMENT",
            "disease_target": "PPR suspected",
            "suspected_scheduled_disease": True,
        },
        headers=headers,
    )
    assert held.status_code == 201, held.text
    body = {"performed_at": as_sent(farm_time(yesterday, 18))}
    keyed = headers | {"Idempotency-Key": "tablet-wean-held"}
    refused = await client.post(f"/api/tasks/{weaning.id}/complete", json=body, headers=keyed)
    assert refused.status_code == 409, refused.text
    hold = await client.get(f"/api/health/restrictions/{doe_id}", headers=headers)
    assert hold.status_code == 200, hold.text
    cleared = await client.post(
        f"/api/health/restrictions/{doe_id}/clear",
        json={
            "clearance_reference": "Vet visit: PPR ruled out",
            "expected_restriction_version": hold.json()["restriction_version"],
        },
        headers=headers,
    )
    assert cleared.status_code == 204, cleared.text

    retried = await client.post(f"/api/tasks/{weaning.id}/complete", json=body, headers=keyed)

    assert retried.status_code == 200, retried.text
    assert (await task_of(weaning.id)).completed_at == stored(farm_time(yesterday, 18))
    for animal_id in (*kid_ids, doe_id):
        assert (await moves_of(animal_id))[-1].effective_date == farm_today
    rebreed = await pending_task(farm_id, "REBREED", doe_id)
    assert rebreed.due_date == farm_today + timedelta(days=REBREED_AFTER_RESTING_DAYS)


async def test_quarantine_release_sent_two_days_late_moves_the_batch_on_its_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The crew releases a batch on 3 Feb (day 46) with no signal; the saved
    Done reaches the server on 5 Feb. Every animal leaves quarantine on 3 Feb.
    The release still joins the herd's rounds as of 5 Feb, as before: a CCPP
    round run on 4 Feb, while the batch was still in quarantine here, never
    listed it, so the release's catch-up asks the batch for CCPP, due 5 Feb."""
    headers = await owner_with_farm(client, email="duties02-release@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animals(batch_id)
    _protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    released_on, recorded_on = date(2026, 2, 3), date(2026, 2, 5)
    between = date(2026, 2, 4)
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=between,
        snapshot_at=ist_morning(between),
    )
    assert set(await targets(ccpp)) == set(adults)
    dosed = await dose_through_round(client, headers, ccpp, "CCPP", between)
    assert dosed.status_code == 201, dosed.text
    assert (await task_row(ccpp)).status == "DONE"
    # The release duty was issued with the batch.
    await backdate(release_id, created_at=datetime.combine(ARRIVAL, time(6, 0)))
    pin_now(monkeypatch, datetime(2026, 2, 5, 5, 0))  # 10:30 IST on 5 Feb
    performed = farm_time(released_on, 18)

    released = await client.post(
        f"/api/tasks/{release_id}/complete",
        json={"performed_at": as_sent(performed)},
        headers=headers,
    )

    assert released.status_code == 200, released.text
    assert (await task_of(release_id)).completed_at == stored(performed)
    for animal_id in arrivals:
        left = (await moves_of(animal_id))[-1]
        assert left.from_bucket == "QUARANTINE"
        assert left.to_bucket in ("FOUNDATION", "MALE_KIDS")
        assert left.effective_date == released_on
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.due_date == recorded_on
    assert catch_up.title_args["source_task_ids"] == [ccpp]
    assert catch_up.title_args["components"] == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(arrivals)


@pytest.mark.parametrize("moved_meanwhile", [True, False], ids=["moved-meanwhile", "no-move"])
async def test_a_move_recorded_while_the_saved_action_waited_stays_first_in_history(
    client: httpx.AsyncClient, moved_meanwhile: bool
) -> None:
    """The Mover takes a doe to the kidding pen yesterday evening, with no
    signal. This morning, before the saved Done is sent, the owner moves her
    to the late-pregnancy pen on the web (the step-up nobody had recorded).
    Her DELIVERY move cannot be dated before that move: it is dated today,
    while completed_at keeps when the work was done. With no move meanwhile
    it is dated yesterday."""
    headers = await owner_with_farm(client, email="duties02-delivery@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    farm_today = today(FARM_TIMEZONE)
    yesterday = farm_today - timedelta(days=1)
    kidding_due = yesterday + timedelta(days=GOAT_PROFILE.prepartum_move_lead_days)
    doe, _breeding = await make_pregnancy(
        client, headers, kidding_due - timedelta(days=GOAT_PROFILE.gestation_days)
    )
    doe_id = json_int(doe["id"])
    async with get_sessionmaker()() as db:
        (delivery,) = (
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.animal_id == doe_id,
                        Task.title_key == "move_to_delivery",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert delivery.due_date == yesterday
    await backdate(delivery.id, created_at=stored(farm_time(yesterday, 6)) - timedelta(days=90))
    assert (await moves_of(doe_id))[-1].to_bucket == "PREGNANCY_EARLY"
    if moved_meanwhile:
        stepped_up = await client.post(
            f"/api/animals/{doe_id}/move",
            json={"to_bucket": "PREGNANCY_LATE", "reason": "Step-up nobody recorded"},
            headers=headers,
        )
        assert stepped_up.status_code == 200, stepped_up.text
    performed = farm_time(yesterday, 18)

    done = await client.post(
        f"/api/tasks/{delivery.id}/complete",
        json={"performed_at": as_sent(performed)},
        headers=headers,
    )

    assert done.status_code == 200, done.text
    assert (await task_of(delivery.id)).completed_at == stored(performed)
    history = await moves_of(doe_id)
    assert history[-1].to_bucket == "DELIVERY"
    assert history[-1].effective_date == (farm_today if moved_meanwhile else yesterday)
    dates = [move.effective_date for move in history]
    assert dates == sorted(dates)


# ---------------------------------------------------------------------------
# Repeating duties: the next date runs from the day the work was done.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["complete", "skip"])
async def test_daily_duty_done_on_d_and_sent_on_d_plus_1_gets_its_next_occurrence_today(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """A daily feed-bunk duty due yesterday is done (or skipped) on the
    tablet at 18:00 yesterday and reaches the server at 09:00 today. Its next
    occurrence is due today and on today's list, not tomorrow: the series
    keeps its daily rhythm whatever the delivery delay."""
    now = datetime(2026, 12, 10, 3, 30)  # 09:00 IST
    farm_today = business_date(now, FARM_TIMEZONE)
    yesterday = farm_today - timedelta(days=1)
    headers = await owner_with_farm(client, email=f"duties02-daily-{action}@farm.in")
    duty = await make_duty(
        client, headers, "Clean the feed bunks", due=yesterday, category="FEED", recur_days=1
    )
    duty_id = json_int(duty["id"])
    await backdate(duty_id, created_at=now - timedelta(days=3))
    pin_now(monkeypatch, now)
    performed = farm_time(yesterday, 18)
    body: dict[str, object] = {"performed_at": as_sent(performed)}
    if action == "skip":
        body["reason"] = "Bunks were already clean"

    sent = await client.post(f"/api/tasks/{duty_id}/{action}", json=body, headers=headers)

    assert sent.status_code == 200, sent.text
    row = await task_of(duty_id)
    assert (row.completed_at if action == "complete" else row.skipped_at) == stored(performed)
    rows = await series(str(duty["recurring_series_id"]))
    assert [(task.status, task.due_date) for task in rows] == [
        ("DONE" if action == "complete" else "SKIPPED", yesterday),
        ("PENDING", farm_today),
    ]
    assert rows[1].id in (await board(client, headers))["today"]


async def test_scheduled_duty_is_never_dated_before_its_due_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeating duty due today, with a device time of 23:59 yesterday (a
    slow clock, or a tap before the day turned): dated on arrival. The first
    minute of its due day is accepted."""
    now = datetime(2026, 12, 10, 6, 30)  # 12:00 IST
    farm_today = pin_now(monkeypatch, now)
    headers = await owner_with_farm(client, email="duties02-due-floor@farm.in")
    early = await make_duty(client, headers, "Water", due=farm_today, recur_days=1)
    on_time = await make_duty(client, headers, "Bunks", due=farm_today, recur_days=1)
    for duty in (early, on_time):
        await backdate(json_int(duty["id"]), created_at=now - timedelta(days=3))

    for duty, performed in (
        (early, farm_time(farm_today, 0) - timedelta(minutes=1)),
        (on_time, farm_time(farm_today, 0)),
    ):
        done = await client.post(
            f"/api/tasks/{duty['id']}/complete",
            json={"performed_at": as_sent(performed)},
            headers=headers,
        )
        assert done.status_code == 200, done.text

    assert (await task_of(json_int(early["id"]))).completed_at == now
    assert (await task_of(json_int(on_time["id"]))).completed_at == stored(farm_time(farm_today, 0))


# ---------------------------------------------------------------------------
# The bounds on a device's time.
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 10, 6, 30)  # 12:00 IST


@pytest.mark.parametrize(
    ("label", "device_time", "recorded"),
    [
        ("8 days ago", NOW - timedelta(days=8), NOW),
        ("7 days ago to the second", NOW - timedelta(days=7), NOW - timedelta(days=7)),
        ("an hour ago", NOW - timedelta(hours=1), NOW - timedelta(hours=1)),
        ("3 minutes ahead", NOW + timedelta(minutes=3), NOW),
        ("5 minutes ahead", NOW + timedelta(minutes=5), NOW),
        ("10 minutes ahead", NOW + timedelta(minutes=10), NOW),
        ("1970 (a reset clock)", datetime(1970, 1, 1), NOW),
    ],
)
async def test_a_device_time_outside_its_bounds_is_dated_on_arrival(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    device_time: datetime,
    recorded: datetime,
) -> None:
    """A one-off duty created 10 days ago, due tomorrow (a one-off may be done
    early): a device time within the last 7 days and at most 5 minutes ahead
    is its completed_at (capped at now); anything else, now."""
    farm_today = pin_now(monkeypatch, NOW)
    headers = await owner_with_farm(client, email="duties02-bounds@farm.in")
    duty = await make_duty(
        client, headers, f"Mend the gate ({label})", due=farm_today + timedelta(days=1)
    )
    await backdate(json_int(duty["id"]), created_at=NOW - timedelta(days=10))

    done = await client.post(
        f"/api/tasks/{duty['id']}/complete",
        json={"performed_at": as_sent(device_time.replace(tzinfo=UTC))},
        headers=headers,
    )

    assert done.status_code == 200, done.text
    assert (await task_of(json_int(duty["id"]))).completed_at == recorded


async def test_a_one_off_duty_is_never_dated_before_it_was_created(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A duty created two days ago cannot have been done a second before
    that (a slow device clock): dated on arrival. A second after, accepted."""
    farm_today = pin_now(monkeypatch, NOW)
    headers = await owner_with_farm(client, email="duties02-created@farm.in")
    created_at = NOW - timedelta(days=2)
    cases = []
    for offset, recorded in (
        (-timedelta(seconds=1), NOW),
        (timedelta(seconds=1), created_at + timedelta(seconds=1)),
    ):
        duty = await make_duty(client, headers, "Mend the gate", due=farm_today)
        await backdate(json_int(duty["id"]), created_at=created_at)
        cases.append((json_int(duty["id"]), created_at + offset, recorded))

    for duty_id, device_time, recorded in cases:
        done = await client.post(
            f"/api/tasks/{duty_id}/complete",
            json={"performed_at": as_sent(device_time.replace(tzinfo=UTC))},
            headers=headers,
        )
        assert done.status_code == 200, done.text
        assert (await task_of(duty_id)).completed_at == recorded


async def test_a_duty_sent_back_is_never_dated_before_it_was_sent_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The verifier sent a cleaning back at 10:00; a redo the tablet dates
    09:00 cannot be the redo (dated on arrival), one dated 11:00 can."""
    farm_today = pin_now(monkeypatch, NOW)
    headers = await owner_with_farm(client, email="duties02-sent-back@farm.in")
    first = await make_duty(client, headers, "Scrub pen 1", due=farm_today, category="CLEANING")
    second = await make_duty(client, headers, "Scrub pen 2", due=farm_today, category="CLEANING")
    sent_back_at = NOW - timedelta(hours=2)
    for duty in (first, second):
        duty_id = json_int(duty["id"])
        await backdate(duty_id, created_at=NOW - timedelta(days=1))
        async with get_sessionmaker()() as db:
            task = await db.get(Task, duty_id)
            assert task is not None
            task.rejected_at = sent_back_at
            task.rejected_by_id = task.created_by_id
            task.verification_note = "Trough still dirty"
            await db.commit()

    for duty, performed, recorded in (
        (first, sent_back_at - timedelta(hours=1), NOW),
        (second, sent_back_at + timedelta(hours=1), sent_back_at + timedelta(hours=1)),
    ):
        done = await client.post(
            f"/api/tasks/{duty['id']}/complete",
            json={"performed_at": as_sent(performed.replace(tzinfo=UTC))},
            headers=headers,
        )
        assert done.status_code == 200, done.text
        row = await task_of(json_int(duty["id"]))
        assert row.completed_at == recorded
        assert (row.rejected_at, row.verification_note) == (None, None)


async def test_a_device_time_without_a_timezone_or_an_unknown_field_is_refused(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="duties02-strict@farm.in")
    duty = await make_duty(client, headers, "Mend the gate")
    for body in (
        {"performed_at": "2026-12-10T12:00:00"},
        {"performedAt": "2026-12-10T06:30:00Z"},
        {"performed_at": "0001-01-01T00:00:00+05:30"},
    ):
        refused = await client.post(f"/api/tasks/{duty['id']}/complete", json=body, headers=headers)
        assert refused.status_code == 422, (body, refused.text)
    skipped = await client.post(
        f"/api/tasks/{duty['id']}/skip",
        json={"reason": "Gate replaced", "performed_at": "2026-12-10T12:00:00"},
        headers=headers,
    )
    assert skipped.status_code == 422, skipped.text
    assert (await task_of(json_int(duty["id"]))).status == "PENDING"


# ---------------------------------------------------------------------------
# Idempotency across the deploy.
# ---------------------------------------------------------------------------

# The canonical request hashes the code before duties-02 computed (pinned from
# that code): a body-less completion of task 42, and skips of task 42 with an
# English reason (stripped) and with each of the tablet's fixed reasons.
PINNED_COMPLETE_42 = "ffd260d7ea0f4655a25924dd7eb314de076f26a1a031fb05c5538a0dda55e08a"
PINNED_SKIPS_42 = {
    "Rain stopped the work": "2d367067b3f2bd9acdd592864805842afa80a8d4f287a66ee3a10a78b3a973a1",
    "Skipped on the tablet": "bb636b4f2cc011596bd9a390cc7a11be70675d7213c5a1991e1644177681f854",
    "టాబ్లెట్‌లో దాటవేశారు": "39d3392748a7ead6b2f83e68b004ae2d4ee6b4e53259b3a8800794401aa0902f",
}


def canonical_complete(task_id: int) -> str:
    raw = (
        '{"body":{},"operation":"POST /api/tasks/{task_id}/complete",'
        f'"path":{{"task_id":{task_id}}},"version":1}}'
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def canonical_skip(task_id: int, reason: str) -> str:
    raw = (
        f'{{"body":{{"reason":"{reason}"}},"operation":"POST /api/tasks/{{task_id}}/skip",'
        f'"path":{{"task_id":{task_id}}},"version":1}}'
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def test_fingerprints_without_a_device_time_are_the_ones_before_duties_02() -> None:
    assert _request_hashes(COMPLETE, TaskCompleteIn(), {"task_id": 42})[0] == PINNED_COMPLETE_42
    assert canonical_complete(42) == PINNED_COMPLETE_42
    for reason, pinned in PINNED_SKIPS_42.items():
        fingerprint = TaskSkipReasonIn(reason=reason)
        assert _request_hashes(SKIP, fingerprint, {"task_id": 42})[0] == pinned
        assert canonical_skip(42, reason) == pinned


async def stored_hash(farm_id: int, operation: str, key: str) -> str:
    async with get_sessionmaker()() as db:
        record = (
            await db.execute(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.farm_id == farm_id,
                    IdempotencyRecord.operation == operation,
                    IdempotencyRecord.key_digest == hashlib.sha256(key.encode("ascii")).hexdigest(),
                )
            )
        ).scalar_one()
        return record.request_hash


@pytest.mark.parametrize(
    "body",
    [None, {}, {"performed_at": None}],
    ids=["no-body", "empty-object", "null-time"],
)
async def test_a_completion_without_a_device_time_keeps_its_old_fingerprint(
    client: httpx.AsyncClient, body: dict[str, object] | None
) -> None:
    """An outbox replay an older tablet saved (no body) still matches the
    result its first attempt committed, across the deploy."""
    headers = await owner_with_farm(client, email="duties02-fp-complete@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    duty = await make_duty(client, headers, "Mend the gate")
    keyed = headers | {"Idempotency-Key": "old-tablet-done-1"}

    first = await client.post(f"/api/tasks/{duty['id']}/complete", json=body, headers=keyed)
    replay = await client.post(f"/api/tasks/{duty['id']}/complete", headers=keyed)

    assert first.status_code == 200, first.text
    assert replay.status_code == 200, replay.text
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert await stored_hash(farm_id, COMPLETE, "old-tablet-done-1") == canonical_complete(
        json_int(duty["id"])
    )


async def test_a_skip_without_a_device_time_keeps_its_old_fingerprint(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="duties02-fp-skip@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    duty = await make_duty(client, headers, "Mend the gate")
    keyed = headers | {"Idempotency-Key": "old-tablet-skip-1"}

    first = await client.post(
        f"/api/tasks/{duty['id']}/skip", json={"reason": "  Rain stopped the work  "}, headers=keyed
    )
    replay = await client.post(
        f"/api/tasks/{duty['id']}/skip",
        json={"reason": "Rain stopped the work", "performed_at": None},
        headers=keyed,
    )

    assert first.status_code == 200, first.text
    assert replay.status_code == 200, replay.text
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert await stored_hash(farm_id, SKIP, "old-tablet-skip-1") == canonical_skip(
        json_int(duty["id"]), "Rain stopped the work"
    )


@pytest.mark.parametrize("action", ["complete", "skip"])
async def test_reusing_a_key_with_another_device_time_is_refused(
    client: httpx.AsyncClient, action: str
) -> None:
    """The device time is part of the request: the tablet replays one saved
    body under its key, so the same key with another time (or none) is
    another request and keeps the existing mismatch answer."""
    headers = await owner_with_farm(client, email=f"duties02-key-{action}@farm.in")
    duty = await make_duty(client, headers, "Mend the gate")
    keyed = headers | {"Idempotency-Key": f"tablet-{action}-1"}
    path = f"/api/tasks/{duty['id']}/{action}"
    reason: dict[str, object] = {"reason": "Skipped on the tablet"} if action == "skip" else {}
    first_time = utcnow().replace(tzinfo=UTC) - timedelta(minutes=2)
    other_time = first_time - timedelta(minutes=1)

    first = await client.post(
        path, json=reason | {"performed_at": as_sent(first_time)}, headers=keyed
    )
    same = await client.post(
        path, json=reason | {"performed_at": as_sent(first_time)}, headers=keyed
    )
    other = await client.post(
        path, json=reason | {"performed_at": as_sent(other_time)}, headers=keyed
    )
    without = await client.post(path, json=reason or None, headers=keyed)

    assert first.status_code == 200, first.text
    assert same.status_code == 200, same.text
    assert same.headers["Idempotency-Replayed"] == "true"
    assert same.json() == first.json()
    for refused in (other, without):
        assert refused.status_code == 409, refused.text
        assert (
            refused.json()["detail"] == "Idempotency-Key was already used with a different request"
        )
