"""duties-02 independent verification (round 1): tablet work is dated when it
was done, within the server's bounds.

The tablet sends ``performed_at`` (the moment of the tap or the offline draft)
with a Done or Skip. The server takes it within [now - 7 days, now + 5 min],
never before a scheduled duty's due date (farm day), never before the duty
existed or was sent back; any other time, and no time at all, is the moment
the request arrives. The accepted time is completed_at / skipped_at, and its
FARM day (never the UTC day) dates the animal moves, the re-breed prompt and
a repeating duty's next occurrence.

These cases aim at what the implementer's own module leaves open:

* the web board's generated client sends ``Content-Type: application/json``
  with no body (or a JSON ``null``): a plain completion, its old fingerprint;
* one instant written with another offset or precision is the same request;
* the farm day of a device time is the farm's, east and west of UTC;
* the neighbouring movement duties (the no-survivor postpartum rest, the
  gestation-day-100 step-up) and the 7-day bound on a weaning by the Mover;
* the day-45 release of a batch with a doe bought pregnant that kids, or
  whose dam dies, while the saved release waits on the tablet: the release
  places those animals by what was recorded meanwhile ('kidded in
  quarantine', 'dam no longer with it, early wean'), so it can never be
  dated before those facts (before duties-02 it was dated on arrival, after
  them);
* the bounds and fences on a skip (due day, sent back), on a duty not yet
  due, on a form-only duty, across farms and roles, and a replay after the
  week has passed.

Every server clock is pinned where the fixtures allow it; the movement
fixtures build their animals on the real calendar, so those cases compute
their dates from the farm's real today and use evening times that are always
in the past.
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
from app.services._common import REBREED_AFTER_RESTING_DAYS
from app.utils import business_date, today, utcnow

from .conftest import owner_with_farm, register
from .test_breeding_extended import (
    backdate_latest_bucket_move,
    bred_doe,
    confirm,
    kid_on_ekd,
    make_breeding,
    move_to,
    post_kidding,
    pregnant_doe,
)
from .test_breeding_unrecorded_service import batch_tasks, buy_batch, kids_of
from .test_breeding_unrecorded_service import recorded as bought_pregnant
from .test_breeding_unrecorded_service import work_protocol as work_batch_protocol
from .test_feeding_weaning_overdue import _litter_kidded_days_ago
from .test_tasks_extended import make_duty, make_pregnancy, role_id, worker_headers
from .type_helpers import json_int, json_object

IST_NAME = "Asia/Kolkata"
IST = ZoneInfo(IST_NAME)
PHOENIX_NAME = "America/Phoenix"  # UTC-7 all year (no daylight saving)
PHOENIX = ZoneInfo(PHOENIX_NAME)
COMPLETE_OPERATION = "POST /api/tasks/{task_id}/complete"


def local(day: date, hour: int, minute: int = 0, zone: ZoneInfo = IST) -> datetime:
    """``hour:minute`` on ``day`` on a farm clock, as an aware instant."""
    return datetime.combine(day, time(hour, minute), tzinfo=zone)


def wire(instant: datetime) -> str:
    """What the tablet sends for this instant: ``new Date().toISOString()``."""
    return instant.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def naive_utc(instant: datetime) -> datetime:
    """How completed_at and skipped_at store an instant."""
    return instant.astimezone(UTC).replace(tzinfo=None)


def pin_clock(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    """The task service's now (naive UTC) and every farm's today, each on its
    own timezone, as the task routes and the service read them."""

    def farm_today(timezone_name: str = IST_NAME) -> date:
        return business_date(now, timezone_name)

    monkeypatch.setattr(task_service, "utcnow", lambda: now)
    monkeypatch.setattr(task_service, "today", farm_today)
    monkeypatch.setattr(tasks_api, "today", farm_today)


async def task_row(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def set_created_at(task_id: int, created_at: datetime) -> None:
    """The duty existed from ``created_at`` (naive UTC): fixtures create
    every duty at the wall clock's now, after the work these cases date."""
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == task_id).values(created_at=created_at))
        await db.commit()


async def pending_duty(
    farm_id: int, category: str, *, animal_id: int | None = None, title_key: str | None = None
) -> Task:
    async with get_sessionmaker()() as db:
        stmt = select(Task).where(
            Task.farm_id == farm_id,
            Task.category == category,
            Task.status == TaskStatus.PENDING.value,
        )
        if animal_id is not None:
            stmt = stmt.where(Task.animal_id == animal_id)
        if title_key is not None:
            stmt = stmt.where(Task.title_key == title_key)
        (task,) = (await db.execute(stmt.order_by(Task.id))).scalars().all()
        return task


async def last_move(animal_id: int) -> BucketMove:
    async with get_sessionmaker()() as db:
        moves = (
            (
                await db.execute(
                    select(BucketMove)
                    .where(BucketMove.animal_id == animal_id)
                    .order_by(BucketMove.moved_at, BucketMove.id)
                )
            )
            .scalars()
            .all()
        )
    assert moves, animal_id
    return moves[-1]


async def series_rows(series_id: str) -> list[tuple[str, date]]:
    async with get_sessionmaker()() as db:
        rows = (
            (
                await db.execute(
                    select(Task)
                    .where(Task.recurring_series_id == series_id)
                    .order_by(Task.due_date, Task.id)
                )
            )
            .scalars()
            .all()
        )
    return [(task.status, task.due_date) for task in rows]


async def stored_request_hash(farm_id: int, operation: str, key: str) -> str:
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


def pre_duties_02_complete_hash(task_id: int) -> str:
    """The canonical request hash a body-less completion had before duties-02
    (services/idempotency._canonical_request of the empty TaskCompleteIn),
    written out by hand rather than computed by the code under test."""
    raw = (
        '{"body":{},"operation":"POST /api/tasks/{task_id}/complete",'
        f'"path":{{"task_id":{task_id}}},"version":1}}'
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# The web board and other clients that send no device time.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("content"), [b"", b"null"], ids=["empty-json-body", "json-null"])
async def test_the_web_boards_done_with_a_json_content_type_and_no_time_is_a_plain_completion(
    client: httpx.AsyncClient, content: bytes
) -> None:
    """The Orval client behind the web duty board now declares the optional
    body: its Done is sent with ``Content-Type: application/json`` and no body
    (``data`` undefined), or a JSON ``null`` (``data: null``, the plan's
    fallback). Either is a completion dated on arrival with the fingerprint
    it had before duties-02, so a same-key retry with no body replays it."""
    tag = "empty" if content == b"" else "null"
    headers = await owner_with_farm(client, email=f"d02i-web-{tag}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    duty_id = json_int((await make_duty(client, headers, "Mend the gate"))["id"])
    key = f"web-board-done-{tag}"
    before = utcnow()

    done = await client.post(
        f"/api/tasks/{duty_id}/complete",
        content=content,
        headers=headers | {"Content-Type": "application/json", "Idempotency-Key": key},
    )

    assert done.status_code == 200, done.text
    row = await task_row(duty_id)
    assert row.status == TaskStatus.DONE.value
    assert row.completed_at is not None and row.completed_at >= before
    assert await stored_request_hash(farm_id, COMPLETE_OPERATION, key) == (
        pre_duties_02_complete_hash(duty_id)
    )
    replay = await client.post(
        f"/api/tasks/{duty_id}/complete", headers=headers | {"Idempotency-Key": key}
    )
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == done.json()


@pytest.mark.parametrize("action", ["complete", "skip"])
async def test_one_instant_written_with_another_offset_or_precision_is_the_same_request(
    client: httpx.AsyncClient, action: str
) -> None:
    """The fingerprint holds the instant, not its spelling: a retry of the
    same saved action through a client or proxy that writes the time with
    the farm's offset, another zone's, or without milliseconds replays the
    committed result instead of being refused as another request."""
    headers = await owner_with_farm(client, email=f"d02i-spelling-{action}@farm.in")
    duty_id = json_int((await make_duty(client, headers, "Mend the gate"))["id"])
    await set_created_at(duty_id, utcnow() - timedelta(days=1))
    instant = (utcnow() - timedelta(hours=1)).replace(microsecond=0, tzinfo=UTC)
    spellings = [
        wire(instant),
        instant.astimezone(IST).isoformat(),
        instant.isoformat().replace("+00:00", "Z"),
        instant.astimezone(PHOENIX).isoformat(),
        instant.isoformat(timespec="microseconds"),
    ]
    reason: dict[str, object] = {"reason": "Rain stopped the work"} if action == "skip" else {}
    keyed = headers | {"Idempotency-Key": f"one-instant-{action}"}
    path = f"/api/tasks/{duty_id}/{action}"

    first = await client.post(path, json=reason | {"performed_at": spellings[0]}, headers=keyed)

    assert first.status_code == 200, first.text
    for spelling in spellings[1:]:
        again = await client.post(path, json=reason | {"performed_at": spelling}, headers=keyed)
        assert again.status_code == 200, (spelling, again.text)
        assert again.headers.get("Idempotency-Replayed") == "true", spelling
        assert again.json() == first.json()
    row = await task_row(duty_id)
    recorded = row.completed_at if action == "complete" else row.skipped_at
    assert recorded == naive_utc(instant)


# ---------------------------------------------------------------------------
# The farm day of a device time is the farm's, never the UTC day.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["complete", "skip"])
async def test_work_after_midnight_on_the_farm_clock_belongs_to_that_farm_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """Nizamabad, a daily water round due 10 Dec. The worker does it at
    02:00 on 10 Dec (20:30 UTC on 9 Dec, the UTC day before its due date)
    with no signal; it reaches the server at 09:00 on 11 Dec. The work is on
    its due day: dated then, and the next round is due 11 Dec, today."""
    due = date(2026, 12, 10)
    now = naive_utc(local(due + timedelta(days=1), 9))
    pin_clock(monkeypatch, now)
    headers = await owner_with_farm(client, email=f"d02i-midnight-{action}@farm.in")
    duty = await make_duty(
        client, headers, "Fill the water troughs", due=due, category="FEED", recur_days=1
    )
    duty_id = json_int(duty["id"])
    await set_created_at(duty_id, now - timedelta(days=3))
    performed = local(due, 2)
    assert performed.astimezone(UTC).date() == due - timedelta(days=1)
    body: dict[str, object] = {"performed_at": wire(performed)}
    if action == "skip":
        body["reason"] = "Troughs were already full"

    sent = await client.post(f"/api/tasks/{duty_id}/{action}", json=body, headers=headers)

    assert sent.status_code == 200, sent.text
    row = await task_row(duty_id)
    assert (row.completed_at if action == "complete" else row.skipped_at) == naive_utc(performed)
    closed = TaskStatus.DONE.value if action == "complete" else TaskStatus.SKIPPED.value
    assert await series_rows(str(duty["recurring_series_id"])) == [
        (closed, due),
        (TaskStatus.PENDING.value, due + timedelta(days=1)),
    ]


async def test_a_farm_west_of_utc_dates_evening_work_on_its_own_calendar(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A farm on Arizona time (UTC-7), two daily duties due 10 Dec, the
    server's now 10:00 on 11 Dec there. One was done at 20:00 on 10 Dec
    (03:00 UTC on 11 Dec): its farm day is 10 Dec, so it is dated then and
    the next is due 11 Dec. The other carries 20:00 on 9 Dec (03:00 UTC on
    10 Dec, the due date in UTC): its farm day is before the due date, so it
    is dated on arrival and the next is due 12 Dec."""
    due = date(2026, 12, 10)
    now = naive_utc(local(due + timedelta(days=1), 10, zone=PHOENIX))
    pin_clock(monkeypatch, now)
    owner = await register(client, "d02i-arizona@farm.in")
    farm = await client.post(
        "/api/auth/farms", json={"name": "Arizona Farm", "timezone": PHOENIX_NAME}, headers=owner
    )
    assert farm.status_code == 201, farm.text
    headers = owner | {"X-Farm-Id": str(json_object(farm.json())["id"])}
    on_its_day = await make_duty(
        client, headers, "Water round A", due=due, category="FEED", recur_days=1
    )
    before_its_day = await make_duty(
        client, headers, "Water round B", due=due, category="FEED", recur_days=1
    )
    for duty in (on_its_day, before_its_day):
        await set_created_at(json_int(duty["id"]), now - timedelta(days=3))
    evening = local(due, 20, zone=PHOENIX)
    evening_before = local(due - timedelta(days=1), 20, zone=PHOENIX)
    assert evening.astimezone(UTC).date() == due + timedelta(days=1)
    assert evening_before.astimezone(UTC).date() == due

    for duty, performed in ((on_its_day, evening), (before_its_day, evening_before)):
        done = await client.post(
            f"/api/tasks/{duty['id']}/complete",
            json={"performed_at": wire(performed)},
            headers=headers,
        )
        assert done.status_code == 200, done.text

    assert (await task_row(json_int(on_its_day["id"]))).completed_at == naive_utc(evening)
    assert await series_rows(str(on_its_day["recurring_series_id"])) == [
        (TaskStatus.DONE.value, due),
        (TaskStatus.PENDING.value, due + timedelta(days=1)),
    ]
    assert (await task_row(json_int(before_its_day["id"]))).completed_at == now
    assert await series_rows(str(before_its_day["recurring_series_id"])) == [
        (TaskStatus.DONE.value, due),
        (TaskStatus.PENDING.value, due + timedelta(days=2)),
    ]


# ---------------------------------------------------------------------------
# Skips: the same bounds as a completion.
# ---------------------------------------------------------------------------


async def test_a_skip_timed_before_a_repeating_duty_was_due_is_dated_on_arrival(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A daily duty due 10 Dec, skipped with a device time of 23:00 on 9 Dec
    (a slow clock), received 09:00 on 11 Dec: the skip is dated on arrival
    and the series continues from 11 Dec, never from before its due date."""
    due = date(2026, 12, 10)
    now = naive_utc(local(due + timedelta(days=1), 9))
    pin_clock(monkeypatch, now)
    headers = await owner_with_farm(client, email="d02i-skip-early@farm.in")
    duty = await make_duty(client, headers, "Sweep the shed", due=due, category="CLEANING")
    repeating = await make_duty(
        client, headers, "Clean the feed bunks", due=due, category="FEED", recur_days=1
    )
    for item in (duty, repeating):
        await set_created_at(json_int(item["id"]), now - timedelta(days=3))
    slow_clock = local(due - timedelta(days=1), 23)

    skipped = await client.post(
        f"/api/tasks/{repeating['id']}/skip",
        json={"reason": "Bunks were already clean", "performed_at": wire(slow_clock)},
        headers=headers,
    )

    assert skipped.status_code == 200, skipped.text
    assert (await task_row(json_int(repeating["id"]))).skipped_at == now
    assert await series_rows(str(repeating["recurring_series_id"])) == [
        (TaskStatus.SKIPPED.value, due),
        (TaskStatus.PENDING.value, due + timedelta(days=2)),
    ]
    # A one-off duty has no due-date floor: the same device time is its skip.
    one_off = await client.post(
        f"/api/tasks/{duty['id']}/skip",
        json={"reason": "Shed was swept", "performed_at": wire(slow_clock)},
        headers=headers,
    )
    assert one_off.status_code == 200, one_off.text
    assert (await task_row(json_int(duty["id"]))).skipped_at == naive_utc(slow_clock)


async def test_a_skip_of_a_duty_sent_back_is_never_dated_before_it_was_sent_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cleaning done at 09:00 and sent back by the verifier at 10:00 is
    skipped from the tablet: a skip timed 09:30 cannot answer the send-back
    (dated on arrival), one timed 11:00 can."""
    now = datetime(2026, 12, 10, 6, 30)  # 12:00 IST
    pin_clock(monkeypatch, now)
    farm_today = business_date(now, IST_NAME)
    headers = await owner_with_farm(client, email="d02i-skip-sent-back@farm.in")
    first = await make_duty(client, headers, "Scrub pen 1", due=farm_today, category="CLEANING")
    second = await make_duty(client, headers, "Scrub pen 2", due=farm_today, category="CLEANING")
    done_at = now - timedelta(hours=3)
    sent_back_at = now - timedelta(hours=2)
    for duty in (first, second):
        duty_id = json_int(duty["id"])
        await set_created_at(duty_id, now - timedelta(days=1))
        pin_clock(monkeypatch, done_at)
        done = await client.post(f"/api/tasks/{duty_id}/complete", headers=headers)
        assert done.status_code == 200, done.text
        pin_clock(monkeypatch, sent_back_at)
        rejected = await client.post(
            f"/api/tasks/{duty_id}/reject", json={"note": "Trough still dirty"}, headers=headers
        )
        assert rejected.status_code == 200, rejected.text
        assert (await task_row(duty_id)).rejected_at == sent_back_at
    pin_clock(monkeypatch, now)

    for duty, performed, recorded in (
        (first, sent_back_at - timedelta(minutes=30), now),
        (second, sent_back_at + timedelta(hours=1), sent_back_at + timedelta(hours=1)),
    ):
        skipped = await client.post(
            f"/api/tasks/{duty['id']}/skip",
            json={"reason": "Pen in use", "performed_at": wire(performed.replace(tzinfo=UTC))},
            headers=headers,
        )
        assert skipped.status_code == 200, skipped.text
        row = await task_row(json_int(duty["id"]))
        assert row.status == TaskStatus.SKIPPED.value
        assert row.skipped_at == recorded
        assert (row.rejected_at, row.verification_note) == (None, None)


# ---------------------------------------------------------------------------
# The neighbouring movement duties.
# ---------------------------------------------------------------------------


async def test_a_no_survivor_postpartum_rest_and_re_breed_run_from_the_tablet_day(
    client: httpx.AsyncClient,
) -> None:
    """A doe whose only kid was stillborn rests once her postpartum recovery
    duty is done. The Mover does it at 18:00 yesterday with no signal; it
    arrives today. Her RESTING move and her re-breed prompt run from
    yesterday."""
    headers = await owner_with_farm(client, email="d02i-postpartum@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    doe, _buck, breeding = await pregnant_doe(client, headers, gestation_days=220)
    doe_id = json_int(doe["id"])
    await kid_on_ekd(client, headers, breeding, kids=[{"sex": "F", "status": "STILLBORN"}])
    postpartum = await pending_duty(
        farm_id, "BUCKET_MOVE", animal_id=doe_id, title_key="move_to_resting"
    )
    farm_today = today(IST_NAME)
    yesterday = farm_today - timedelta(days=1)
    assert postpartum.due_date < yesterday
    await set_created_at(postpartum.id, naive_utc(local(yesterday, 6)) - timedelta(days=60))
    performed = local(yesterday, 18)

    done = await client.post(
        f"/api/tasks/{postpartum.id}/complete",
        json={"performed_at": wire(performed)},
        headers=headers,
    )

    assert done.status_code == 200, done.text
    assert (await task_row(postpartum.id)).completed_at == naive_utc(performed)
    rested = await last_move(doe_id)
    assert (rested.from_bucket, rested.to_bucket, rested.effective_date) == (
        "RECOVERY",
        "RESTING",
        yesterday,
    )
    rebreed = await pending_duty(farm_id, "REBREED", animal_id=doe_id)
    assert rebreed.due_date == yesterday + timedelta(days=REBREED_AFTER_RESTING_DAYS)
    assert rebreed.title_args["due_date"] == rebreed.due_date.isoformat()


async def test_the_day_100_step_up_saved_on_the_tablet_moves_the_doe_the_day_it_was_done(
    client: httpx.AsyncClient,
) -> None:
    """The gestation-day-100 step-up (PREGNANCY_EARLY to PREGNANCY_LATE, the
    late-pregnancy ration) falls due yesterday; the Mover moves her at 18:00
    and the saved Done arrives today. Her move is dated yesterday."""
    headers = await owner_with_farm(client, email="d02i-day100@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    farm_today = today(IST_NAME)
    yesterday = farm_today - timedelta(days=1)
    doe, _breeding = await make_pregnancy(
        client, headers, yesterday - timedelta(days=GOAT_PROFILE.pregnancy_late_day)
    )
    doe_id = json_int(doe["id"])
    step_up = await pending_duty(
        farm_id, "BUCKET_MOVE", animal_id=doe_id, title_key="move_to_pregnancy_late"
    )
    assert step_up.due_date == yesterday
    assert (await last_move(doe_id)).to_bucket == "PREGNANCY_EARLY"
    await set_created_at(step_up.id, naive_utc(local(yesterday, 6)) - timedelta(days=60))
    performed = local(yesterday, 18)

    done = await client.post(
        f"/api/tasks/{step_up.id}/complete",
        json={"performed_at": wire(performed)},
        headers=headers,
    )

    assert done.status_code == 200, done.text
    assert (await task_row(step_up.id)).completed_at == naive_utc(performed)
    moved = await last_move(doe_id)
    assert (moved.from_bucket, moved.to_bucket, moved.effective_date) == (
        "PREGNANCY_EARLY",
        "PREGNANCY_LATE",
        yesterday,
    )


async def test_a_weaning_timed_before_its_due_day_moves_the_litter_on_arrival(
    client: httpx.AsyncClient,
) -> None:
    """A tablet clock a day slow dates a weaning due yesterday at 18:00 the
    day before: never before its due date, so the kids, the dam's rest and
    her re-breed prompt are dated on arrival, as before duties-02."""
    headers = await owner_with_farm(client, email="d02i-wean-early@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    doe_id, kid_ids = await _litter_kidded_days_ago(client, headers, GOAT_PROFILE.weaning_days + 1)
    weaning = await pending_duty(farm_id, "WEANING", animal_id=doe_id)
    farm_today = today(IST_NAME)
    yesterday = farm_today - timedelta(days=1)
    assert weaning.due_date == yesterday
    await set_created_at(weaning.id, naive_utc(local(yesterday, 6)) - timedelta(days=60))
    before = utcnow()

    done = await client.post(
        f"/api/tasks/{weaning.id}/complete",
        json={"performed_at": wire(local(yesterday - timedelta(days=1), 18))},
        headers=headers,
    )

    assert done.status_code == 200, done.text
    row = await task_row(weaning.id)
    assert row.completed_at is not None and row.completed_at >= before
    for animal_id in (*kid_ids, doe_id):
        assert (await last_move(animal_id)).effective_date == farm_today
    rebreed = await pending_duty(farm_id, "REBREED", animal_id=doe_id)
    assert rebreed.due_date == farm_today + timedelta(days=REBREED_AFTER_RESTING_DAYS)


@pytest.mark.parametrize(
    ("days_ago", "within_the_week"),
    [(6, True), (8, False)],
    ids=["six-days-ago", "eight-days-ago"],
)
async def test_the_movers_weaning_is_dated_at_the_tap_only_within_the_week(
    client: httpx.AsyncClient, days_ago: int, within_the_week: bool
) -> None:
    """The Mover (not the owner) weans a litter whose weaning fell due ten
    days ago; his saved Done reaches the server today. Done six days ago at
    18:00, it is his and dated then: the moves, the dam's rest and her
    re-breed prompt. Done eight days ago, it is older than the week the
    server trusts a device time for: dated today."""
    owner = await owner_with_farm(client, email=f"d02i-mover-{days_ago}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    mover, mover_id = await worker_headers(
        client, owner, "MOVER", f"d02i-mover-{days_ago}-worker@farm.in", "Ramesh"
    )
    doe_id, kid_ids = await _litter_kidded_days_ago(client, owner, GOAT_PROFILE.weaning_days + 10)
    weaning = await pending_duty(farm_id, "WEANING", animal_id=doe_id)
    farm_today = today(IST_NAME)
    assert weaning.due_date == farm_today - timedelta(days=10)
    await set_created_at(weaning.id, naive_utc(local(weaning.due_date, 6)) - timedelta(days=60))
    performed = local(farm_today - timedelta(days=days_ago), 18)
    before = utcnow()

    done = await client.post(
        f"/api/tasks/{weaning.id}/complete",
        json={"performed_at": wire(performed)},
        headers=mover,
    )

    assert done.status_code == 200, done.text
    row = await task_row(weaning.id)
    assert row.completed_by_id == mover_id
    work_day = farm_today - timedelta(days=days_ago) if within_the_week else farm_today
    if within_the_week:
        assert row.completed_at == naive_utc(performed)
    else:
        assert row.completed_at is not None and row.completed_at >= before
    for animal_id in (*kid_ids, doe_id):
        assert (await last_move(animal_id)).effective_date == work_day
    rebreed = await pending_duty(farm_id, "REBREED", animal_id=doe_id)
    assert rebreed.due_date == work_day + timedelta(days=REBREED_AFTER_RESTING_DAYS)


@pytest.mark.parametrize(
    "kidded_days_ago", [2, 5], ids=["kidded-after-the-release", "kidded-before-the-release"]
)
async def test_a_release_is_never_dated_before_a_litter_born_while_it_waited(
    client: httpx.AsyncClient, kidded_days_ago: int
) -> None:
    """The crew releases a batch at 18:00 four days ago with no signal. One
    of its does, bought pregnant, kids twins in quarantine: two days ago
    (while the saved release waited on the tablet; the kidding was recorded
    on the web, where the batch was still in quarantine) or five days ago
    (before the release). The release moves the dam and her litter to
    RECOVERY and the rest of the batch out. It can never be dated before the
    kids' own birth-day placement: dated the kidding day in the first case,
    the tap's day in the second; completed_at keeps the tap either way."""
    owner = await owner_with_farm(client, email=f"d02i-release-litter-{kidded_days_ago}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=kidded_days_ago)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GOAT_PROFILE.gestation_days), bought
    )
    release_id = await work_batch_protocol(client, owner, farm_id, batch_id)
    released_on = farm_today - timedelta(days=4)
    tapped = local(released_on, 18)
    release_duty = await task_row(release_id)
    assert release_duty.due_date <= released_on
    await set_created_at(release_id, naive_utc(local(bought, 9)))
    kidding = await post_kidding(
        client,
        owner,
        pregnancy["id"],
        date=kidded_on.isoformat(),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidding.status_code == 201, kidding.text
    kids = [kid.id for kid in await kids_of(dam)]
    assert len(kids) == 2

    released = await client.post(
        f"/api/tasks/{release_id}/complete",
        json={"performed_at": wire(tapped)},
        headers=owner,
    )

    assert released.status_code == 200, released.text
    assert (await task_row(release_id)).completed_at == naive_utc(tapped)
    moved_on = max(released_on, kidded_on)
    for animal_id, bucket in ((dam, "RECOVERY"), (other, "FOUNDATION")):
        left = await last_move(animal_id)
        assert (left.from_bucket, left.to_bucket, left.effective_date) == (
            "QUARANTINE",
            bucket,
            moved_on,
        )
    for kid_id in kids:
        left = await last_move(kid_id)
        assert (left.from_bucket, left.to_bucket, left.effective_date) == (
            "QUARANTINE",
            "RECOVERY",
            moved_on,
        )


async def test_a_release_never_puts_a_dam_in_recovery_before_she_kidded(
    client: httpx.AsyncClient,
) -> None:
    """As above, but the doe's only kid is stillborn two days ago, while the
    release (tapped four days ago) waited on the tablet. The kidding was
    recorded on the web, where she was still in quarantine, so it moved
    nobody. The release places her by that kidding ('kidded in quarantine',
    RECOVERY), so that move can never be dated before the kidding itself:
    four days ago she had not kidded, and the release, had it reached the
    server then, would have put her in a pregnancy pen. Before duties-02 the
    release was dated on arrival, after her kidding."""
    owner = await owner_with_farm(client, email="d02i-release-stillborn@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, _other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=2)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GOAT_PROFILE.gestation_days), bought
    )
    release_id = await work_batch_protocol(client, owner, farm_id, batch_id)
    tapped = local(farm_today - timedelta(days=4), 18)
    await set_created_at(release_id, naive_utc(local(bought, 9)))
    kidding = await post_kidding(
        client,
        owner,
        pregnancy["id"],
        date=kidded_on.isoformat(),
        kids=[{"sex": "M", "status": "STILLBORN"}],
    )
    assert kidding.status_code == 201, kidding.text
    assert (await last_move(dam)).to_bucket == "QUARANTINE"

    released = await client.post(
        f"/api/tasks/{release_id}/complete",
        json={"performed_at": wire(tapped)},
        headers=owner,
    )

    assert released.status_code == 200, released.text
    entered = await last_move(dam)
    assert (entered.from_bucket, entered.to_bucket) == ("QUARANTINE", "RECOVERY")
    assert kidded_on <= entered.effective_date <= farm_today, (
        f"the dam is recorded entering RECOVERY ({entered.reason}) on "
        f"{entered.effective_date}, before her kidding on {kidded_on}"
    )


async def test_a_release_never_weans_a_kid_early_before_its_dam_died(
    client: httpx.AsyncClient,
) -> None:
    """A doe bought pregnant kidded a buck kid in quarantine twenty days ago.
    The crew releases the batch at 18:00 four days ago with no signal (dam
    and kid together, to RECOVERY); the dam dies two days ago, recorded on
    the web. When the saved release arrives, the kid has no dam left and is
    placed in the kid pen ('dam no longer with it, early wean'). That move
    can never be dated before the dam's death: four days ago she was alive
    and with him. Before duties-02 the release was dated on arrival."""
    owner = await owner_with_farm(client, email="d02i-release-orphan@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, _other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=20)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GOAT_PROFILE.gestation_days), bought
    )
    kidding = await post_kidding(
        client, owner, pregnancy["id"], date=kidded_on.isoformat(), kids=[{"sex": "M"}]
    )
    assert kidding.status_code == 201, kidding.text
    (kid,) = [kid.id for kid in await kids_of(dam)]
    release_id = await work_batch_protocol(client, owner, farm_id, batch_id)
    tapped = local(farm_today - timedelta(days=4), 18)
    await set_created_at(release_id, naive_utc(local(bought, 9)))
    died_on = farm_today - timedelta(days=2)
    died = await client.post(
        f"/api/animals/{dam}/status",
        json={"new_status": "DEAD", "date": died_on.isoformat(), "mortality_cause": "Bloat"},
        headers=owner,
    )
    assert died.status_code == 200, died.text

    released = await client.post(
        f"/api/tasks/{release_id}/complete",
        json={"performed_at": wire(tapped)},
        headers=owner,
    )

    assert released.status_code == 200, released.text
    weaned = await last_move(kid)
    assert (weaned.from_bucket, weaned.to_bucket) == ("QUARANTINE", "MALE_KIDS")
    assert died_on <= weaned.effective_date <= farm_today, (
        f"the kid is recorded leaving its dam ({weaned.reason}) on "
        f"{weaned.effective_date}, before she died on {died_on}"
    )


# ---------------------------------------------------------------------------
# Fences, roles, tenancy and replays.
# ---------------------------------------------------------------------------


async def test_a_device_time_gets_no_duty_past_its_fences(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeating duty due tomorrow stays 'not due yet' whatever time the
    tablet sends, for Done and Skip alike, and nothing is closed."""
    now = datetime(2026, 12, 10, 6, 30)
    pin_clock(monkeypatch, now)
    farm_today = business_date(now, IST_NAME)
    headers = await owner_with_farm(client, email="d02i-fences@farm.in")
    duty = await make_duty(
        client,
        headers,
        "Clean the feed bunks",
        due=farm_today + timedelta(days=1),
        category="FEED",
        recur_days=1,
    )
    duty_id = json_int(duty["id"])
    await set_created_at(duty_id, now - timedelta(days=3))
    device_time = wire(now.replace(tzinfo=UTC) - timedelta(hours=1))

    for action, body in (
        ("complete", {"performed_at": device_time}),
        ("skip", {"reason": "Bunks were clean", "performed_at": device_time}),
    ):
        refused = await client.post(f"/api/tasks/{duty_id}/{action}", json=body, headers=headers)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == "This duty is not due yet"
    row = await task_row(duty_id)
    assert (row.status, row.completed_at, row.skipped_at) == (TaskStatus.PENDING.value, None, None)


async def test_a_device_time_never_closes_a_duty_that_only_its_form_can_close(
    client: httpx.AsyncClient,
) -> None:
    """A quarantine vaccination closes only through the health form (with
    its product and withdrawal date): a bare Done carrying a device time is
    refused like one without, and the duty stays open."""
    headers = await owner_with_farm(client, email="d02i-form-only@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    bought = today(IST_NAME) - timedelta(days=50)
    batch_id, _animals = await buy_batch(client, headers, bought, count=1)
    vaccine = next(
        duty for duty in await batch_tasks(farm_id, batch_id) if duty.category == "VACCINE"
    )
    await set_created_at(vaccine.id, naive_utc(local(bought, 9)))
    device_time = wire(local(vaccine.due_date, 18))

    refused = await client.post(
        f"/api/tasks/{vaccine.id}/complete",
        json={"performed_at": device_time},
        headers=headers,
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "Use the linked form to complete this duty"
    row = await task_row(vaccine.id)
    assert (row.status, row.completed_at) == (TaskStatus.PENDING.value, None)


async def test_a_cleaner_is_credited_at_the_tap_and_another_role_still_cannot_close_it(
    client: httpx.AsyncClient,
) -> None:
    """The cleaner's saved Done is his, dated at the tap; a feeder sending a
    device time for the same duty is still refused (403) and changes
    nothing."""
    owner = await owner_with_farm(client, email="d02i-roles@farm.in")
    cleaner, cleaner_id = await worker_headers(
        client, owner, "CLEANER", "d02i-roles-cleaner@farm.in", "Chandu"
    )
    feeder, _feeder_id = await worker_headers(
        client, owner, "FEEDER", "d02i-roles-feeder@farm.in", "Suresh"
    )
    duty_id = json_int(
        (
            await make_duty(
                client,
                owner,
                "Scrub the kidding pen",
                category="CLEANING",
                assigned_role_id=await role_id(client, owner, "CLEANER"),
            )
        )["id"]
    )
    await set_created_at(duty_id, utcnow() - timedelta(days=1))
    performed = (utcnow() - timedelta(hours=2)).replace(microsecond=0, tzinfo=UTC)

    refused = await client.post(
        f"/api/tasks/{duty_id}/complete", json={"performed_at": wire(performed)}, headers=feeder
    )
    assert refused.status_code == 403, refused.text
    assert (await task_row(duty_id)).status == TaskStatus.PENDING.value

    done = await client.post(
        f"/api/tasks/{duty_id}/complete", json={"performed_at": wire(performed)}, headers=cleaner
    )

    assert done.status_code == 200, done.text
    row = await task_row(duty_id)
    assert (row.status, row.completed_by_id) == (TaskStatus.DONE.value, cleaner_id)
    assert row.completed_at == naive_utc(performed)


async def test_a_device_time_never_reaches_another_farms_duty(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="d02i-farm-a@farm.in", farm_name="Farm A")
    duty_id = json_int((await make_duty(client, owner_a, "Mend the gate"))["id"])
    owner_b = await owner_with_farm(client, email="d02i-farm-b@farm.in", farm_name="Farm B")
    performed = wire((utcnow() - timedelta(minutes=10)).replace(tzinfo=UTC))

    for action, body in (
        ("complete", {"performed_at": performed}),
        ("skip", {"reason": "Not ours", "performed_at": performed}),
    ):
        refused = await client.post(f"/api/tasks/{duty_id}/{action}", json=body, headers=owner_b)
        assert refused.status_code == 404, refused.text
    row = await task_row(duty_id)
    assert (row.status, row.completed_at, row.skipped_at) == (TaskStatus.PENDING.value, None, None)


@pytest.mark.parametrize("action", ["complete", "skip"])
@pytest.mark.parametrize(
    "device_time",
    [
        "9999-12-31T23:30:00-05:00",  # year 10000 in UTC
        "0001-01-01T00:00:00+00:01",  # year 0 in UTC
        "2026-12-15",  # a date, not a time
        "2026-12-15T18:00:00",  # no offset
        "",
    ],
    ids=["past-9999", "before-year-1", "date-only", "naive", "empty"],
)
async def test_an_unreadable_device_time_is_refused_and_changes_nothing(
    client: httpx.AsyncClient, action: str, device_time: str
) -> None:
    headers = await owner_with_farm(client, email=f"d02i-unreadable-{action}@farm.in")
    duty_id = json_int((await make_duty(client, headers, "Mend the gate"))["id"])
    body: dict[str, object] = {"performed_at": device_time}
    if action == "skip":
        body["reason"] = "Rain"

    refused = await client.post(f"/api/tasks/{duty_id}/{action}", json=body, headers=headers)

    assert refused.status_code == 422, refused.text
    row = await task_row(duty_id)
    assert (row.status, row.completed_at, row.skipped_at) == (TaskStatus.PENDING.value, None, None)


async def test_a_dated_completion_replays_unchanged_once_its_week_has_passed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tablet that lost the answer to its Done retries it under the same
    key days later. The retry replays the committed result (dated six days
    before the first attempt), even though that time is now older than the
    week the server would accept for a new action."""
    now = datetime(2026, 12, 10, 6, 30)
    pin_clock(monkeypatch, now)
    headers = await owner_with_farm(client, email="d02i-replay-week@farm.in")
    duty_id = json_int((await make_duty(client, headers, "Mend the gate"))["id"])
    await set_created_at(duty_id, now - timedelta(days=10))
    performed = (now - timedelta(days=6)).replace(tzinfo=UTC)
    keyed = headers | {"Idempotency-Key": "lost-answer-1"}
    body = {"performed_at": wire(performed)}

    first = await client.post(f"/api/tasks/{duty_id}/complete", json=body, headers=keyed)
    assert first.status_code == 200, first.text
    pin_clock(monkeypatch, now + timedelta(days=3))
    retried = await client.post(f"/api/tasks/{duty_id}/complete", json=body, headers=keyed)

    assert retried.status_code == 200, retried.text
    assert retried.headers.get("Idempotency-Replayed") == "true"
    assert retried.json() == first.json()
    assert (await task_row(duty_id)).completed_at == naive_utc(performed)


# ---------------------------------------------------------------------------
# Round 2: what a tablet-dated weaning or release reads, end to end.
#
# The round-1 repair raises a tablet-dated release or weaning to the latest
# record dated after the tap that its decision reads (services/tasks.py
# _release_fact_floor, _dependants_left_after). These cases aim at the arms
# the repair's own matrix reaches only through the service or not at all: a
# genuine weaning of the dam's other litter after the tap (the shared
# weaned_from_recovery_clause as of the tap's day, through the API), the
# litter arm when the weaning leaves the dam in RECOVERY, and the records a
# release must ignore.
# ---------------------------------------------------------------------------


async def _weaning_of(farm_id: int, breeding_id: int) -> Task:
    """The one weaning duty generated for this pregnancy's kidding."""
    async with get_sessionmaker()() as db:
        (task,) = (
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.category == "WEANING",
                        Task.breeding_record_id == breeding_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        return task


async def _two_litters_both_due(
    client: httpx.AsyncClient, owner: dict[str, str]
) -> tuple[int, Task, int, Task, list[int]]:
    """A dam in RECOVERY with two litters on record there (the historical
    correction tests/test_mutation38_livestock_weaning_dependency_contracts.py
    builds, 40 days older): a buck kid born 230 days ago whose weaning was
    never done, and a doe kid and a buck kid born 66 days ago whose weaning
    fell due 6 days ago. Each weaning duty exists from 06:00 on its due day.

    Returns (dam, older weaning, older kid, newer weaning, [newer doe kid,
    newer buck kid]). Nothing is weighed after the births, so a death can be
    dated any day since."""
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe, buck, first = await bred_doe(
        client, owner, "TWO-LITTER-DAM", farm_today - timedelta(days=380)
    )
    dam = json_int(doe["id"])
    first = await confirm(client, owner, json_int(first["id"]), kid_count=1)
    first_birth = await kid_on_ekd(
        client, owner, first, kids=[{"tag": "OLDER-LITTER-KID", "sex": "M"}]
    )
    await move_to(client, owner, dam, "RESTING", history_override=True)
    await backdate_latest_bucket_move(dam, farm_today - timedelta(days=226))
    second = await make_breeding(
        client,
        owner,
        dam,
        json_int(buck["id"]),
        breeding_date=(farm_today - timedelta(days=216)).isoformat(),
    )
    second = await confirm(client, owner, json_int(second["id"]), kid_count=2)
    second_birth = await kid_on_ekd(
        client,
        owner,
        second,
        kids=[{"tag": "NEWER-DOE-KID", "sex": "F"}, {"tag": "NEWER-BUCK-KID", "sex": "M"}],
    )
    older_weaning = await _weaning_of(farm_id, json_int(first["id"]))
    newer_weaning = await _weaning_of(farm_id, json_int(second["id"]))
    assert newer_weaning.due_date == farm_today - timedelta(days=6)
    for duty in (older_weaning, newer_weaning):
        assert duty.status == TaskStatus.PENDING.value
        await set_created_at(duty.id, naive_utc(local(duty.due_date, 6)))
    older_kid = json_int(json_object(first_birth["kids"][0])["animal_id"])
    newer_kids = [json_int(json_object(kid)["animal_id"]) for kid in second_birth["kids"]]
    assert (await last_move(dam)).to_bucket == "RECOVERY"
    return dam, older_weaning, older_kid, newer_weaning, newer_kids


async def test_a_dams_other_litter_weaned_after_the_tap_holds_back_her_rest(
    client: httpx.AsyncClient,
) -> None:
    """The crew weans the dam's older kid at 18:00 three days ago with no
    signal; her newer litter was still suckling then. That litter is weaned
    yesterday at 18:00 (another saved Done, sent first: the dam stays with
    the older kid). When the older litter's Done arrives, no kid is left with
    her, so this weaning rests her. It can never rest her before her newer
    kids left her (yesterday): the older kid's move, her rest and her
    re-breed prompt are dated yesterday, completed_at keeps the tap. Their
    genuine weaning came after the tap, so on the tap's day they still
    depended on her (the shared rule as of that day, not as of today)."""
    owner = await owner_with_farm(client, email="d02i-r2-other-litter@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    yesterday = farm_today - timedelta(days=1)
    dam, older_weaning, older_kid, newer_weaning, newer_kids = await _two_litters_both_due(
        client, owner
    )
    doe_kid, buck_kid = newer_kids
    older_tap = local(farm_today - timedelta(days=3), 18)

    newer = await client.post(
        f"/api/tasks/{newer_weaning.id}/complete",
        json={"performed_at": wire(local(yesterday, 18))},
        headers=owner,
    )
    assert newer.status_code == 200, newer.text
    for kid_id, pen in ((doe_kid, "FEMALE_KIDS"), (buck_kid, "MALE_KIDS")):
        moved = await last_move(kid_id)
        assert (moved.from_bucket, moved.to_bucket, moved.effective_date) == (
            "RECOVERY",
            pen,
            yesterday,
        )
    assert (await last_move(dam)).to_bucket == "RECOVERY"

    older = await client.post(
        f"/api/tasks/{older_weaning.id}/complete",
        json={"performed_at": wire(older_tap)},
        headers=owner,
    )

    assert older.status_code == 200, older.text
    assert (await task_row(older_weaning.id)).completed_at == naive_utc(older_tap)
    weaned = await last_move(older_kid)
    assert (weaned.from_bucket, weaned.to_bucket, weaned.effective_date) == (
        "RECOVERY",
        "MALE_KIDS",
        yesterday,
    )
    rested = await last_move(dam)
    assert (rested.from_bucket, rested.to_bucket, rested.effective_date) == (
        "RECOVERY",
        "RESTING",
        yesterday,
    ), "the dam rests before her newer kids were weaned from her"
    rebreed = await pending_duty(farm_id, "REBREED", animal_id=dam)
    assert rebreed.due_date == yesterday + timedelta(days=REBREED_AFTER_RESTING_DAYS)


async def test_a_litter_kid_that_died_after_the_tap_dates_a_weaning_that_leaves_the_dam(
    client: httpx.AsyncClient,
) -> None:
    """The newer litter is weaned at 18:00 three days ago with no signal; its
    buck kid dies yesterday, recorded on the web (in RECOVERY, where the
    record still has it). The dam does not rest: her older kid still depends
    on her by the weaning's rule. Her litter always counts all the same: the
    doe kid's move is never dated before its twin left the pen (yesterday),
    and the dam stays in RECOVERY with no re-breed prompt from it."""
    owner = await owner_with_farm(client, email="d02i-r2-litter-arm@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    died_on = farm_today - timedelta(days=1)
    dam, _older_weaning, older_kid, newer_weaning, newer_kids = await _two_litters_both_due(
        client, owner
    )
    doe_kid, buck_kid = newer_kids
    died = await client.post(
        f"/api/animals/{buck_kid}/status",
        json={"new_status": "DEAD", "date": died_on.isoformat(), "mortality_cause": "Pneumonia"},
        headers=owner,
    )
    assert died.status_code == 200, died.text
    tapped = local(farm_today - timedelta(days=3), 18)

    done = await client.post(
        f"/api/tasks/{newer_weaning.id}/complete",
        json={"performed_at": wire(tapped)},
        headers=owner,
    )

    assert done.status_code == 200, done.text
    assert (await task_row(newer_weaning.id)).completed_at == naive_utc(tapped)
    weaned = await last_move(doe_kid)
    assert (weaned.from_bucket, weaned.to_bucket, weaned.effective_date) == (
        "RECOVERY",
        "FEMALE_KIDS",
        died_on,
    ), "the doe kid is weaned before its twin left the dam's pen"
    for animal_id in (dam, older_kid):
        assert (await last_move(animal_id)).to_bucket == "RECOVERY", animal_id
    async with get_sessionmaker()() as db:
        rebreeds = (
            await db.execute(
                select(Task.id).where(
                    Task.farm_id == farm_id,
                    Task.animal_id == dam,
                    Task.category == "REBREED",
                    Task.status == TaskStatus.PENDING.value,
                )
            )
        ).all()
    assert rebreeds == []


async def test_a_weight_one_animals_treatment_or_a_record_on_the_tap_day_never_moves_a_release(
    client: httpx.AsyncClient,
) -> None:
    """A release tapped at 18:00 four days ago. Recorded on the web while it
    waited: both goats weighed two days ago, one of them treated on her own
    two days ago, and a treatment entered for the whole batch dated the tap's
    own day. A weight and one goat's own record never date a release, and a
    record for the batch does so only when it is dated after the tap's day:
    every goat leaves quarantine on the tap day."""
    owner = await owner_with_farm(client, email="d02i-r2-release-ignores@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    tap_day = farm_today - timedelta(days=4)
    two_days_ago = farm_today - timedelta(days=2)
    batch_id, animals = await buy_batch(client, owner, bought, count=2)
    release_id = await work_batch_protocol(client, owner, farm_id, batch_id)
    await set_created_at(release_id, naive_utc(local(bought, 9)))
    for animal_id in animals:
        weighed = await client.post(
            f"/api/animals/{animal_id}/weight",
            json={"weight_kg": 24.5, "date": two_days_ago.isoformat()},
            headers=owner,
        )
        assert weighed.status_code == 201, weighed.text
    treated = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animals[0],
            "type": "TREATMENT",
            "disease_target": "Foot rot",
            "date": two_days_ago.isoformat(),
        },
        headers=owner,
    )
    assert treated.status_code == 201, treated.text
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id},
        headers=owner,
    )
    assert preview.status_code == 200, preview.text
    for_the_batch = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": preview.json()["target_animal_ids"],
            "type": "TREATMENT",
            "product_name": "Oxytetracycline LA",
            "disease_target": "Pinkeye",
            "date": tap_day.isoformat(),
            # medicine-fu-01 (pa-22): an antibiotic needs the vet's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        },
        headers=owner,
    )
    assert for_the_batch.status_code == 201, for_the_batch.text
    tapped = local(tap_day, 18)

    released = await client.post(
        f"/api/tasks/{release_id}/complete",
        json={"performed_at": wire(tapped)},
        headers=owner,
    )

    assert released.status_code == 200, released.text
    assert (await task_row(release_id)).completed_at == naive_utc(tapped)
    for animal_id in animals:
        left = await last_move(animal_id)
        assert (left.from_bucket, left.to_bucket, left.effective_date) == (
            "QUARANTINE",
            "FOUNDATION",
            tap_day,
        ), animal_id
