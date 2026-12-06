"""Diagnostic real recurrence return paths; these probes do not imply mutant kills."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import httpx
from sqlalchemy import delete, func, select, text

from app.db import get_sessionmaker
from app.models import Farm, Task, User
from app.services.tasks import lock_manual_task_queue, spawn_next_occurrence, verify_task
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .test_tasks_extended import complete_duty, make_duty


async def test_native_insert_returns_its_actual_transactional_successor_and_rollback_is_atomic(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    duty = await make_duty(client, owner, category="CLEANING", recur_days=1)
    completed = await complete_duty(client, owner, int(duty["id"]))
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "DONE"
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        # duties-01: completion now schedules the successor. Remove it to leave
        # the shape a completion before that fix left (the latest occurrence
        # DONE with no successor), which verification still continues.
        await db.execute(
            delete(Task).where(
                Task.recurring_series_id == duty["recurring_series_id"],
                Task.id != duty["id"],
            )
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(db, farm)
        task = (
            await db.execute(select(Task).where(Task.id == duty["id"]).with_for_update())
        ).scalar_one()
        user = await db.get(User, farm.owner_id)
        assert user is not None
        await verify_task(db, task, user, spawn_successor=False)
        expected_due = max(task.due_date, today(farm.timezone)) + timedelta(days=1)
        successor = await spawn_next_occurrence(db, task)
        assert successor.id != task.id
        assert successor.due_date == expected_due and successor.status == "PENDING"
        assert (
            successor.farm_id == farm_id
            and successor.recurring_series_id == task.recurring_series_id
        )
        assert successor.category == "CLEANING" and successor.created_by_id == farm.owner_id
        assert await db.get(Task, successor.id) is successor
        successor.title = "Native pending edit retained on this mapped identity"
        queried = (await db.execute(select(Task).where(Task.id == successor.id))).scalar_one()
        assert queried is successor and queried.title == successor.title
        # This service only stages effects in its caller's transaction.
        # Rollback must undo both verification and the inserted successor.
        await db.rollback()
    async with get_sessionmaker()() as db:
        actual = await db.get(Task, int(duty["id"]))
        assert actual is not None and actual.status == "DONE"
        count = await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.recurring_series_id == duty["recurring_series_id"])
        )
        assert count == 1


async def test_native_conflict_winner_is_returned_when_a_concurrent_spawn_took_the_date(
    client: httpx.AsyncClient,
) -> None:
    """The (farm, series, due date) unique-conflict fallback returns the real winner.

    duties-01 made "only the latest occurrence continues a series" the
    anti-fork rule, so a serialized caller never reaches the conflict: it sees
    the later row first. The ON CONFLICT insert stays as the backstop for a
    caller that spawns without the manual-duty queue mutex (a herd round
    closed by a dose recorded elsewhere, services/health_rounds.py). Here two
    genuine transactions continue the same latest occurrence: the second
    passes the later-row check before the first commits, waits on the unique
    index, and must come back with the first one's committed row, loaded as a
    real identity in its own session (never a NULL-identity lookup).
    """
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    series = str(uuid4())
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        farm.timezone = "Pacific/Kiritimati"
        occurrence = Task(
            farm_id=farm_id,
            title="Native calendar occurrence",
            due_date=today("Pacific/Kiritimati"),
            category="CLEANING",
            status="DONE",
            completed_at=utcnow(),
            auto_generated=False,
            recur_days=1,
            recurring_series_id=series,
            created_by_id=farm.owner_id,
        )
        db.add(occurrence)
        await db.commit()
        occurrence_id = occurrence.id
    async with get_sessionmaker()() as first, get_sessionmaker()() as second:
        first_task = await first.get(Task, occurrence_id)
        second_task = await second.get(Task, occurrence_id)
        assert first_task is not None and second_task is not None
        winner = await spawn_next_occurrence(first, first_task)
        assert winner.id != occurrence_id and winner.status == "PENDING"
        winner_id, winner_due = winner.id, winner.due_date
        assert winner_due == today("Pacific/Kiritimati") + timedelta(days=1)
        holder_pid = await first.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(holder_pid, int)
        loser = asyncio.create_task(spawn_next_occurrence(second, second_task))
        try:
            deadline = asyncio.get_running_loop().time() + 15
            async with get_sessionmaker()() as observer:
                while True:
                    waiting = await observer.scalar(
                        text(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                            "WHERE datname=current_database() AND wait_event_type='Lock' "
                            "AND :holder=ANY(pg_blocking_pids(pid)))"
                        ),
                        {"holder": holder_pid},
                    )
                    if waiting or loser.done():
                        break
                    if asyncio.get_running_loop().time() >= deadline:
                        raise TimeoutError("The concurrent spawn never waited on the winner")
                    await asyncio.sleep(0.01)
            assert waiting, "the second spawn must pass the later-row check before the commit"
            await first.commit()
        finally:
            actual = await loser
        assert actual.id == winner_id and actual.due_date == winner_due
        assert actual.status == "PENDING" and actual.recurring_series_id == series
        assert actual.title == "Native calendar occurrence"
        assert await second.get(Task, winner_id) is actual
        await second.commit()
    async with get_sessionmaker()() as db:
        count = await db.scalar(
            select(func.count()).select_from(Task).where(Task.recurring_series_id == series)
        )
        assert count == 2
