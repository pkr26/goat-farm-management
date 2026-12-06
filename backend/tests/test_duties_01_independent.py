"""duties-01 independent tests (be-tasks-1, fe-operations-2).

A recurring duty keeps its own schedule: the next occurrence is created when
an occurrence is first completed or skipped, dated recur_days after
max(due_date, the farm day the work was done). A supervisor's verification of
a CLEANING occurrence checks the work and never holds back or re-dates the
schedule. Only the latest occurrence continues a series, so a rejected older
occurrence that is redone or skipped adds no date. A data-only revision
(d6a8c0e2f4b7) resumes the series that were stalled awaiting verification.

Every farm date is pinned (both the task routes and the task service read the
pinned day), so the tests do not depend on the wall clock.
"""

from __future__ import annotations

import io
from datetime import date, datetime, time, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import Connection, select, text, update

import app.api.tasks as tasks_api
import app.services.tasks as task_service
from app.core.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.models import Farm, Task, TaskStatus

from .conftest import BACKEND_DIR, owner_with_farm
from .test_tasks_extended import complete_duty, make_animal, make_duty, role_id, worker_headers
from .type_helpers import JsonObject, json_object, json_objects

FARM_DAY = date(2026, 11, 24)
PENDING = TaskStatus.PENDING.value
DONE = TaskStatus.DONE.value
VERIFIED = TaskStatus.VERIFIED.value
SKIPPED = TaskStatus.SKIPPED.value


def _pin(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    """Every task route and the task service read ``day`` as the farm's today."""
    monkeypatch.setattr(task_service, "today", lambda _timezone=None: day)
    monkeypatch.setattr(tasks_api, "today", lambda _timezone=None: day)


def _day(offset: int) -> date:
    return FARM_DAY + timedelta(days=offset)


async def _series_rows(series_id: str) -> list[Task]:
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


async def _shape(series_id: str) -> list[tuple[str, date]]:
    return [(row.status, row.due_date) for row in await _series_rows(series_id)]


async def _worker_board(client: httpx.AsyncClient, headers: dict[str, str]) -> JsonObject:
    response = await client.get("/api/tasks", params={"view": "worker"}, headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


def _ids(board: JsonObject, tab: str) -> list[int]:
    return [int(task["id"]) for task in json_objects(board[tab])]


async def _crew(
    client: httpx.AsyncClient,
) -> tuple[dict[str, str], dict[str, str], dict[str, str], int, int]:
    """Owner, cleaner, Cleaner Manager, the CLEANER role id and the cleaner's user id."""
    owner = await owner_with_farm(client)
    cleaner, cleaner_id = await worker_headers(client, owner, "CLEANER", "cleaner@farm.in")
    manager, _ = await worker_headers(client, owner, "CLEANER_MANAGER", "cm@farm.in")
    cleaner_role = await role_id(client, owner, "CLEANER")
    return owner, cleaner, manager, cleaner_role, cleaner_id


async def _verify(client: httpx.AsyncClient, headers: dict[str, str], task_id: int) -> None:
    response = await client.post(f"/api/tasks/{task_id}/verify", headers=headers)
    assert response.status_code == 200, response.text


async def _reject(
    client: httpx.AsyncClient, headers: dict[str, str], task_id: int, note: str
) -> None:
    response = await client.post(
        f"/api/tasks/{task_id}/reject", json={"note": note}, headers=headers
    )
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------------------
# The finding end to end: a daily scrub happens every day, whatever the lag.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("review_lag_days", [0, 1, 2, 3, 7])
async def test_daily_scrub_is_on_the_board_every_day_whatever_the_review_lag(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    review_lag_days: int,
) -> None:
    """The cleaner does each day's scrub on its day; the Cleaner Manager
    reviews each one ``review_lag_days`` later (0 = same day, 7 = weekly batch
    review). Over ten days the cleaner's board must show exactly one scrub
    due today and nothing overdue every single day, and the series must hold
    one occurrence per calendar day with a single PENDING tail."""
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Daily kidding-pen scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        assigned_role_id=cleaner_role,
    )
    series_id = str(duty["recurring_series_id"])
    awaiting_review: dict[int, date] = {}
    days = 10
    for offset in range(days):
        day = _day(offset)
        _pin(monkeypatch, day)
        board = await _worker_board(client, cleaner)
        assert board["overdue"] == [], (day, board["overdue"])
        todays = _ids(board, "today")
        assert len(todays) == 1, (day, todays)
        assert (await complete_duty(client, cleaner, todays[0])).status_code == 200
        awaiting_review[todays[0]] = day
        for task_id, done_on in list(awaiting_review.items()):
            if (day - done_on).days >= review_lag_days:
                await _verify(client, manager, task_id)
                del awaiting_review[task_id]

    rows = await _series_rows(series_id)
    assert [row.due_date for row in rows] == [_day(offset) for offset in range(days + 1)]
    statuses = [row.status for row in rows]
    assert statuses[-1] == PENDING
    assert statuses.count(PENDING) == 1
    # Exactly the occurrences inside the review lag still await the manager.
    assert statuses[:-1].count(DONE) == min(review_lag_days, days)
    assert set(statuses[:-1]) <= {DONE, VERIFIED}


async def test_cleaner_sees_tomorrows_scrub_and_manager_sees_the_review_side_by_side(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While today's scrub waits for review, the manager's awaiting tab lists
    it and the next scrub is already upcoming; it cannot be pulled forward
    into today."""
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Night pen scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        assigned_role_id=cleaner_role,
    )
    _pin(monkeypatch, FARM_DAY)
    assert (await complete_duty(client, cleaner, duty["id"])).status_code == 200
    rows = await _series_rows(str(duty["recurring_series_id"]))
    successor_id = rows[-1].id

    review = json_object((await client.get("/api/tasks", headers=manager)).json())
    assert _ids(review, "awaiting") == [duty["id"]]
    tabs = json_object((await client.get("/api/tasks", headers=owner)).json())
    assert _ids(tabs, "awaiting") == [duty["id"]]
    assert _ids(tabs, "upcoming") == [successor_id]
    # Tomorrow's scrub is not due yet: completing it early is refused, so no
    # second future row can be manufactured from it.
    early = await complete_duty(client, cleaner, successor_id)
    assert early.status_code == 409, early.text
    assert await _shape(str(duty["recurring_series_id"])) == [(DONE, _day(0)), (PENDING, _day(1))]


# ---------------------------------------------------------------------------
# Rejection: an older occurrence sent back neither blocks nor forks.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("redo", ["complete", "skip"])
async def test_late_rejection_after_the_next_scrub_was_done_and_verified_keeps_one_thread(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    redo: str,
) -> None:
    """Day 0's scrub is rejected on day 1 only after day 1's scrub was done
    and verified. The cleaner then sees day 0's rework (overdue, with the
    note) next to day 2's scrub; redoing or skipping the rework adds no date,
    and day 2's completion still schedules day 3."""
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Kidding-pen scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        assigned_role_id=cleaner_role,
    )
    series_id = str(duty["recurring_series_id"])
    first_id = int(duty["id"])

    _pin(monkeypatch, _day(0))
    assert (await complete_duty(client, cleaner, first_id)).status_code == 200
    _pin(monkeypatch, _day(1))
    second_id = _ids(await _worker_board(client, cleaner), "today")[0]
    assert (await complete_duty(client, cleaner, second_id)).status_code == 200
    await _verify(client, manager, second_id)
    await _reject(client, manager, first_id, "Corners still dirty")
    assert await _shape(series_id) == [
        (PENDING, _day(0)),
        (VERIFIED, _day(1)),
        (PENDING, _day(2)),
    ]

    _pin(monkeypatch, _day(2))
    board = await _worker_board(client, cleaner)
    assert _ids(board, "overdue") == [first_id]
    assert json_objects(board["overdue"])[0]["verification_note"] == "Corners still dirty"
    third_id = _ids(board, "today")[0]

    if redo == "complete":
        response = await complete_duty(client, cleaner, first_id)
    else:
        response = await client.post(
            f"/api/tasks/{first_id}/skip", json={"reason": "Pen re-scrubbed"}, headers=cleaner
        )
    assert response.status_code == 200, response.text
    if redo == "complete":
        await _verify(client, manager, first_id)
    assert await _shape(series_id) == [
        (VERIFIED if redo == "complete" else SKIPPED, _day(0)),
        (VERIFIED, _day(1)),
        (PENDING, _day(2)),
    ]

    assert (await complete_duty(client, cleaner, third_id)).status_code == 200
    assert await _shape(series_id) == [
        (VERIFIED if redo == "complete" else SKIPPED, _day(0)),
        (VERIFIED, _day(1)),
        (DONE, _day(2)),
        (PENDING, _day(3)),
    ]


async def test_rejecting_the_latest_scrub_then_redoing_it_days_later_adds_no_date(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A weekly deep clean is done on its day, rejected the next morning and
    redone three days later. The next deep clean stays a week after the
    first completion; the late rework neither moves it nor adds another."""
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Weekly deep clean",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=7,
        assigned_role_id=cleaner_role,
    )
    series_id = str(duty["recurring_series_id"])
    _pin(monkeypatch, _day(0))
    assert (await complete_duty(client, cleaner, duty["id"])).status_code == 200
    _pin(monkeypatch, _day(1))
    await _reject(client, manager, int(duty["id"]), "Feed trough not scrubbed")
    _pin(monkeypatch, _day(4))
    assert (await complete_duty(client, cleaner, duty["id"])).status_code == 200
    _pin(monkeypatch, _day(5))
    await _verify(client, manager, int(duty["id"]))
    assert await _shape(series_id) == [(VERIFIED, _day(0)), (PENDING, _day(7))]


# ---------------------------------------------------------------------------
# Anchoring: the work day, never the review day.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("recur_days", "done_offset", "expected_offset"),
    [
        (1, 0, 1),  # on time
        (1, 3, 4),  # three days late: from the work day, not the stale due date
        (7, 2, 9),  # weekly, two days late
    ],
)
async def test_successor_is_dated_from_the_completion_day_and_review_never_moves_it(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    recur_days: int,
    done_offset: int,
    expected_offset: int,
) -> None:
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Buck pen scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=recur_days,
        assigned_role_id=cleaner_role,
    )
    series_id = str(duty["recurring_series_id"])
    _pin(monkeypatch, _day(done_offset))
    assert (await complete_duty(client, cleaner, duty["id"])).status_code == 200
    assert await _shape(series_id) == [(DONE, _day(0)), (PENDING, _day(expected_offset))]
    _pin(monkeypatch, _day(done_offset + 5))
    await _verify(client, manager, int(duty["id"]))
    assert await _shape(series_id) == [(VERIFIED, _day(0)), (PENDING, _day(expected_offset))]


async def test_skipping_the_latest_scrub_continues_from_the_skip_day(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, cleaner, _, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Daily scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        assigned_role_id=cleaner_role,
    )
    _pin(monkeypatch, _day(-1))
    early = await client.post(
        f"/api/tasks/{duty['id']}/skip", json={"reason": "not yet"}, headers=cleaner
    )
    assert early.status_code == 409, early.text
    _pin(monkeypatch, _day(2))
    skipped = await client.post(
        f"/api/tasks/{duty['id']}/skip", json={"reason": "Water cut"}, headers=cleaner
    )
    assert skipped.status_code == 200, skipped.text
    assert await _shape(str(duty["recurring_series_id"])) == [
        (SKIPPED, _day(0)),
        (PENDING, _day(3)),
    ]


@pytest.mark.parametrize("category", ["FEED", "OTHER"])
async def test_categories_without_review_keep_their_completion_cadence(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    category: str,
) -> None:
    owner = await owner_with_farm(client)
    duty = await make_duty(
        client, owner, f"Recurring {category}", due=FARM_DAY, category=category, recur_days=2
    )
    _pin(monkeypatch, _day(3))
    assert (await complete_duty(client, owner, duty["id"])).status_code == 200
    assert await _shape(str(duty["recurring_series_id"])) == [(DONE, _day(0)), (PENDING, _day(5))]
    # DONE is final for these categories: there is nothing to verify.
    refused = await client.post(f"/api/tasks/{duty['id']}/verify", headers=owner)
    assert refused.status_code == 409, refused.text


# ---------------------------------------------------------------------------
# Legacy rows completed before the fix, reviewed after it.
# ---------------------------------------------------------------------------


async def _set_farm_timezone(farm_id: int, zone: str) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(timezone=zone))
        await db.commit()


async def _seed(farm_id: int, **values: object) -> int:
    async with get_sessionmaker()() as db:
        row = Task(farm_id=farm_id, auto_generated=False, **values)
        db.add(row)
        await db.commit()
        return int(row.id)


@pytest.mark.parametrize(
    ("zone", "completed_at", "expected_due"),
    [
        # 20:00 UTC on day 0 is 01:30 on day 1 in Nizamabad: the work day is
        # day 1, so the next scrub is day 2 (a UTC date would say day 1).
        ("Asia/Kolkata", datetime.combine(FARM_DAY, time(20, 0)), _day(2)),
        # 06:00 UTC is 11:30 the same day in India.
        ("Asia/Kolkata", datetime.combine(FARM_DAY, time(6, 0)), _day(1)),
        # 03:00 UTC on day 1 is 21:00 on day 0 in Chicago: the work day is
        # day 0 (a UTC date would say day 1 and push the series a day).
        ("America/Chicago", datetime.combine(_day(1), time(3, 0)), _day(1)),
    ],
)
async def test_legacy_awaiting_row_reviewed_late_resumes_from_the_farm_local_work_day(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    zone: str,
    completed_at: datetime,
    expected_due: date,
) -> None:
    owner = await owner_with_farm(client)
    manager, _ = await worker_headers(client, owner, "CLEANER_MANAGER", "cm@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _set_farm_timezone(farm_id, zone)
    series_id = str(uuid4())
    legacy_id = await _seed(
        farm_id,
        title="Legacy scrub",
        due_date=FARM_DAY,
        status=DONE,
        category="CLEANING",
        recur_days=1,
        recurring_series_id=series_id,
        completed_at=completed_at,
    )
    _pin(monkeypatch, _day(4))
    await _verify(client, manager, legacy_id)
    assert await _shape(series_id) == [(VERIFIED, FARM_DAY), (PENDING, expected_due)]


# ---------------------------------------------------------------------------
# Assignment, capacity and replay.
# ---------------------------------------------------------------------------


async def test_a_personal_scrub_comes_back_to_the_same_worker_the_next_day(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, cleaner, manager, cleaner_role, cleaner_id = await _crew(client)
    other, _ = await worker_headers(client, owner, "CLEANER", "other-cleaner@farm.in")
    duty = await make_duty(
        client,
        owner,
        "Raju's buck-pen scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        assigned_user_id=cleaner_id,
    )
    _pin(monkeypatch, _day(0))
    assert (await complete_duty(client, cleaner, duty["id"])).status_code == 200
    rows = await _series_rows(str(duty["recurring_series_id"]))
    successor = rows[-1]
    assert successor.status == PENDING and successor.due_date == _day(1)
    assert successor.assigned_user_id == cleaner_id
    assert successor.assigned_role_id == rows[0].assigned_role_id == cleaner_role
    _pin(monkeypatch, _day(1))
    await _verify(client, manager, int(duty["id"]))
    assert _ids(await _worker_board(client, cleaner), "today") == [successor.id]
    assert successor.id not in _ids(await _worker_board(client, other), "today")


async def test_completing_a_scrub_with_the_duty_queue_full_still_schedules_the_next(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completion is queue-neutral (one PENDING row leaves, its successor
    arrives), so a full manual-duty queue never stops the schedule."""
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Daily scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        assigned_role_id=cleaner_role,
    )
    monkeypatch.setattr(get_settings(), "max_pending_manual_tasks_per_farm", 1)
    for offset in range(3):
        _pin(monkeypatch, _day(offset))
        todays = _ids(await _worker_board(client, cleaner), "today")
        assert len(todays) == 1
        assert (await complete_duty(client, cleaner, todays[0])).status_code == 200
        await _verify(client, manager, todays[0])
    assert await _shape(str(duty["recurring_series_id"])) == [
        (VERIFIED, _day(0)),
        (VERIFIED, _day(1)),
        (VERIFIED, _day(2)),
        (PENDING, _day(3)),
    ]


async def test_replayed_completion_schedules_one_successor(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tablet's offline queue retries a completion with the same key; the
    retry must replay the original answer and add no second successor, even
    when it arrives on the next farm day."""
    owner, cleaner, _, cleaner_role, _ = await _crew(client)
    duty = await make_duty(
        client,
        owner,
        "Daily scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        assigned_role_id=cleaner_role,
    )
    headers = cleaner | {"Idempotency-Key": f"duties-01-{uuid4().hex}"}
    _pin(monkeypatch, _day(0))
    first = await client.post(f"/api/tasks/{duty['id']}/complete", headers=headers)
    assert first.status_code == 200, first.text
    _pin(monkeypatch, _day(1))
    replay = await client.post(f"/api/tasks/{duty['id']}/complete", headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert await _shape(str(duty["recurring_series_id"])) == [(DONE, _day(0)), (PENDING, _day(1))]


async def test_animal_linked_scrub_successor_ends_with_the_animal(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sick doe's daily pen scrub continues while she is on the farm. Once
    she dies the scheduled successor is swept, the late review regrows
    nothing, and her old scrub can no longer be sent back."""
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    doe = await make_animal(client, owner, "SICK-DOE")
    duty = await make_duty(
        client,
        owner,
        "Isolation pen scrub",
        due=FARM_DAY,
        category="CLEANING",
        recur_days=1,
        animal_id=doe,
        assigned_role_id=cleaner_role,
    )
    series_id = str(duty["recurring_series_id"])
    _pin(monkeypatch, _day(0))
    assert (await complete_duty(client, cleaner, duty["id"])).status_code == 200
    rows = await _series_rows(series_id)
    assert rows[-1].animal_id == doe and rows[-1].status == PENDING

    dead = await client.post(
        f"/api/animals/{doe}/status", json={"new_status": "DEAD"}, headers=owner
    )
    assert dead.status_code == 200, dead.text
    _pin(monkeypatch, _day(1))
    rejected = await client.post(
        f"/api/tasks/{duty['id']}/reject", json={"note": "redo"}, headers=manager
    )
    assert rejected.status_code == 409, rejected.text
    await _verify(client, manager, int(duty["id"]))
    assert [status for status, _ in await _shape(series_id)] == [VERIFIED, SKIPPED]


# ---------------------------------------------------------------------------
# d6a8c0e2f4b7: resume the series stalled awaiting verification.
# ---------------------------------------------------------------------------

MIGRATION_FILE = "d6a8c0e2f4b7_resume_stalled_cleaning_series.py"


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("duties_01_independent_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection: Connection, direction: str) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with Operations.context(MigrationContext.configure(connection)):
        getattr(_migration(), direction)()


def _rows(connection: Connection, series_id: str) -> list[tuple[str, date]]:
    return [
        (str(row.status), row.due_date)
        for row in connection.execute(
            text(
                "SELECT status, due_date FROM tasks WHERE recurring_series_id = :series "
                "ORDER BY due_date, id"
            ),
            {"series": series_id},
        )
    ]


def _task_count(connection: Connection) -> int:
    return int(connection.execute(text("SELECT count(*) FROM tasks")).scalar_one())


def _india_today(connection: Connection) -> date:
    value: date = connection.execute(
        text("SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date")
    ).scalar_one()
    return value


async def test_the_revision_leaves_every_series_that_is_not_stalled_alone(
    client: httpx.AsyncClient,
) -> None:
    """Rows the upgrade must not touch: a rejected latest occurrence (already
    PENDING, back with the worker), a skipped latest occurrence, a one-off
    cleaning, and a series whose PENDING tail exists. A series whose latest
    occurrence awaits review while an older one is back for rework is
    stalled all the same and gets exactly one successor."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    async with get_engine().connect() as probe:
        real_today = await probe.run_sync(_india_today)
    base = real_today - timedelta(days=3)
    series = {name: str(uuid4()) for name in ("rejected", "skipped", "rework_then_done", "tail")}
    # Latest occurrence sent back for rework: PENDING with its old completion.
    await _seed(
        farm_id,
        title="Rejected scrub",
        due_date=base,
        status=PENDING,
        category="CLEANING",
        recur_days=1,
        recurring_series_id=series["rejected"],
        completed_at=datetime.combine(base, time(6, 0)),
        verification_note="Redo",
    )
    await _seed(
        farm_id,
        title="Skipped scrub",
        due_date=base,
        status=SKIPPED,
        category="CLEANING",
        recur_days=1,
        recurring_series_id=series["skipped"],
        skipped_at=datetime.combine(base, time(6, 0)),
        skip_reason="Water cut",
    )
    one_off_id = await _seed(
        farm_id,
        title="One-off scrub",
        due_date=base,
        status=DONE,
        category="CLEANING",
        completed_at=datetime.combine(base, time(6, 0)),
    )
    # An older occurrence back for rework, the latest one awaiting review.
    await _seed(
        farm_id,
        title="Rework scrub",
        due_date=base - timedelta(days=1),
        status=PENDING,
        category="CLEANING",
        recur_days=1,
        recurring_series_id=series["rework_then_done"],
        verification_note="Corners",
    )
    await _seed(
        farm_id,
        title="Rework scrub",
        due_date=base,
        status=DONE,
        category="CLEANING",
        recur_days=1,
        recurring_series_id=series["rework_then_done"],
        completed_at=datetime.combine(base, time(6, 0)),
    )
    # A weekly series already continuing (DONE then a PENDING tail).
    await _seed(
        farm_id,
        title="Tail scrub",
        due_date=base,
        status=DONE,
        category="CLEANING",
        recur_days=7,
        recurring_series_id=series["tail"],
        completed_at=datetime.combine(base, time(6, 0)),
    )
    await _seed(
        farm_id,
        title="Tail scrub",
        due_date=base + timedelta(days=7),
        status=PENDING,
        category="CLEANING",
        recur_days=7,
        recurring_series_id=series["tail"],
    )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = await connection.run_sync(_task_count)
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_task_count) == before + 1
            assert await connection.run_sync(_rows, series["rework_then_done"]) == [
                (PENDING, base - timedelta(days=1)),
                (DONE, base),
                # Never before the farm's today: no burst of overdue alerts.
                (PENDING, real_today),
            ]
            assert await connection.run_sync(_rows, series["rejected"]) == [(PENDING, base)]
            assert await connection.run_sync(_rows, series["skipped"]) == [(SKIPPED, base)]
            assert await connection.run_sync(_rows, series["tail"]) == [
                (DONE, base),
                (PENDING, base + timedelta(days=7)),
            ]
            one_off = (
                await connection.execute(
                    text(
                        "SELECT id, status, recurring_series_id FROM tasks "
                        "WHERE title = 'One-off scrub'"
                    )
                )
            ).all()
            assert [tuple(row) for row in one_off] == [(one_off_id, DONE, None)]
        finally:
            await transaction.rollback()


async def test_the_revision_dates_each_farm_by_its_own_clock(
    client: httpx.AsyncClient,
) -> None:
    """Two farms, two stalled weekly series completed at the same UTC
    instant (20:00 UTC). In India that is already the next day, so the
    successor is one day later than on a farm in Chicago (14:00 the same
    day)."""
    india = await owner_with_farm(client, "india@farm.in", "Nizamabad Farm")
    chicago = await owner_with_farm(client, "chicago@farm.in", "Chicago Farm")
    india_farm, chicago_farm = int(india["X-Farm-Id"]), int(chicago["X-Farm-Id"])
    await _set_farm_timezone(chicago_farm, "America/Chicago")
    async with get_engine().connect() as probe:
        real_today = await probe.run_sync(_india_today)
    # Done far enough back that both farms already passed the UTC instant,
    # and recent enough that a weekly successor still lands in the future.
    done_day = real_today - timedelta(days=2)
    completed_at = datetime.combine(done_day, time(20, 0))
    series = {"india": str(uuid4()), "chicago": str(uuid4())}
    for name, farm_id in (("india", india_farm), ("chicago", chicago_farm)):
        await _seed(
            farm_id,
            title="Weekly deep clean",
            due_date=done_day,
            status=DONE,
            category="CLEANING",
            recur_days=7,
            recurring_series_id=series[name],
            completed_at=completed_at,
        )
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_run, "upgrade")
            assert (await connection.run_sync(_rows, series["india"]))[-1] == (
                PENDING,
                done_day + timedelta(days=8),
            )
            assert (await connection.run_sync(_rows, series["chicago"]))[-1] == (
                PENDING,
                done_day + timedelta(days=7),
            )
        finally:
            await transaction.rollback()


async def test_a_resumed_series_then_runs_on_the_new_rules(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the upgrade the stalled occurrence's review adds nothing and
    needs no free duty slot, and completing the resumed occurrence schedules
    the next one."""
    owner, cleaner, manager, cleaner_role, _ = await _crew(client)
    farm_id = int(owner["X-Farm-Id"])
    async with get_engine().connect() as probe:
        real_today = await probe.run_sync(_india_today)
    series_id = str(uuid4())
    legacy_id = await _seed(
        farm_id,
        title="Kidding-pen scrub",
        due_date=real_today - timedelta(days=1),
        status=DONE,
        category="CLEANING",
        recur_days=1,
        recurring_series_id=series_id,
        assigned_role_id=cleaner_role,
        completed_at=datetime.combine(real_today - timedelta(days=1), time(6, 0)),
    )
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        await connection.run_sync(_run, "upgrade")
        await transaction.commit()
    assert await _shape(series_id) == [
        (DONE, real_today - timedelta(days=1)),
        (PENDING, real_today),
    ]
    resumed_id = (await _series_rows(series_id))[-1].id

    monkeypatch.setattr(get_settings(), "max_pending_manual_tasks_per_farm", 1)
    _pin(monkeypatch, real_today)
    await _verify(client, manager, legacy_id)
    assert _ids(await _worker_board(client, cleaner), "today") == [resumed_id]
    assert (await complete_duty(client, cleaner, resumed_id)).status_code == 200
    assert await _shape(series_id) == [
        (VERIFIED, real_today - timedelta(days=1)),
        (DONE, real_today),
        (PENDING, real_today + timedelta(days=1)),
    ]


def test_the_revision_renders_as_offline_sql() -> None:
    """``alembic upgrade --sql`` renders the insert instead of executing it."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer}
    )
    with Operations.context(context):
        _migration().upgrade()
    rendered = buffer.getvalue()
    assert "INSERT INTO tasks" in rendered
    assert "ON CONFLICT ON CONSTRAINT uq_task_recurring_series_due DO NOTHING" in rendered
