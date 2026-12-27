"""A helper-created cadence duty must survive its caller's conditional commit."""

from collections.abc import Awaitable, Callable
from datetime import date, datetime

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_sessionmaker
from app.models import Animal, Farm, HealthRound, HealthRoundTarget, Task
from app.seed import seed_new_farm
from app.services.cadence import (
    _ensure_daily_feed_routine,
    _ensure_daily_water_check,
    _ensure_first_rounds,
)
from app.services.tasks import lock_manual_task_queue

from .conftest import owner_with_farm


async def _initial_restored_cadence_farm(
    client: httpx.AsyncClient, label: str, introduction: date = date(2025, 1, 2)
) -> tuple[int, int]:
    headers = await owner_with_farm(client, email=f"cadence-created-{label}@example.test")
    async with get_sessionmaker()() as db:
        bootstrap = await db.get(Farm, int(headers["X-Farm-Id"]))
        assert bootstrap is not None
        # Initially restored tenant/stock facts predate these genuine native
        # historical calendar references. No contemporary date is rewritten.
        farm = Farm(
            owner_id=bootstrap.owner_id,
            name=f"Restored calendar {label}",
            timezone="Asia/Kolkata",
            created_at=datetime(2025, 1, 1),
        )
        db.add(farm)
        await db.flush()
        await seed_new_farm(db, farm)
        animal = Animal(
            farm_id=farm.id,
            tag_number=f"CALENDAR-{label}",
            sex="F",
            source="PURCHASED",
            current_bucket="FOUNDATION",
            status="ACTIVE",
            estimated_dob=date(2023, 1, 1),
            purchase_date=introduction,
            created_at=datetime.combine(introduction, datetime.min.time()),
        )
        db.add(animal)
        await db.commit()
        return farm.id, animal.id


# herd-vaccines-01-cadence re-baseline: the anniversary PPR round
# (_ensure_ppr_round) is deleted; a farm's first PPR and Goat Pox rounds
# (_ensure_first_rounds, two duties) have their own test below.
@pytest.mark.parametrize("programme", ["feed", "water"])
async def test_new_cadence_work_survives_the_native_callers_conditional_commit(
    client: httpx.AsyncClient, programme: str
) -> None:
    farm_id, _animal_id = await _initial_restored_cadence_farm(client, programme)
    helpers: dict[str, Callable[[AsyncSession, int, date], Awaitable[bool]]] = {
        "feed": _ensure_daily_feed_routine,
        "water": _ensure_daily_water_check,
    }
    keys = {
        "feed": "morning_feed_routine",
        "water": "daily_water_check",
    }
    reference = date(2026, 9, 14)
    async with get_sessionmaker()() as caller:
        farm = await caller.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(caller, farm)
        try:
            created = await helpers[programme](caller, farm_id, reference)
        except (AttributeError, TypeError, ValueError) as error:
            pytest.fail(f"A valid first native {programme} round must materialize: {error}")
        # This is the actual documented caller protocol, not a recording mock:
        # only a helper that made work authorizes committing this transaction.
        if created:
            await caller.commit()
        else:
            await caller.rollback()
    async with get_sessionmaker()() as observer:
        tasks = list(
            (await observer.execute(select(Task).where(Task.farm_id == farm_id))).scalars()
        )
        assert len(tasks) == 1, (
            "The genuine first programme duty was lost before the board could show it"
        )
        task = tasks[0]
        assert task.title_key == keys[programme] and task.status == "PENDING"
        assert task.due_date == reference and task.auto_generated


async def _targets(db: AsyncSession, task_id: int) -> set[int]:
    return set(
        (
            await db.execute(
                select(HealthRoundTarget.animal_id).where(HealthRoundTarget.task_id == task_id)
            )
        ).scalars()
    )


async def test_new_first_rounds_survive_the_native_callers_conditional_commit(
    client: httpx.AsyncClient,
) -> None:
    """herd-vaccines-01-cadence: on a session day (the 15th) a farm with no
    15 December round gets one first PPR and one first Goat Pox round, each
    snapshotted with its one component, and they survive the caller's
    conditional commit."""
    farm_id, animal_id = await _initial_restored_cadence_farm(client, "first")
    reference = date(2026, 9, 15)
    async with get_sessionmaker()() as caller:
        farm = await caller.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(caller, farm)
        created = await _ensure_first_rounds(caller, farm_id, reference)
        if created:
            await caller.commit()
        else:
            await caller.rollback()
    async with get_sessionmaker()() as observer:
        tasks = list(
            (
                await observer.execute(
                    select(Task).where(Task.farm_id == farm_id).order_by(Task.title_key)
                )
            ).scalars()
        )
        assert [task.title_key for task in tasks] == ["goat_pox_first_round", "ppr_first_round"]
        for task, programme in zip(tasks, ("Goat Pox", "PPR"), strict=True):
            assert task.status == "PENDING" and task.due_date == reference and task.auto_generated
            assert task.title_args["session"] == reference.isoformat()
            round_ = await observer.get(HealthRound, task.id)
            assert round_ is not None and round_.required_components == [programme]
            assert await _targets(observer, task.id) == {animal_id}


async def test_a_first_round_session_issues_once_and_a_series_row_stops_first_rounds(
    client: httpx.AsyncClient,
) -> None:
    """A second call on the same session issues nothing (the session's
    identity, any status); after a 15 December PPR row the PPR first round
    stops, while Goat Pox's still comes on the next session."""
    farm_id, animal_id = await _initial_restored_cadence_farm(client, "first-once")
    for reference, expected in ((date(2026, 9, 15), True), (date(2026, 9, 15), False)):
        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            await lock_manual_task_queue(db, farm)
            assert await _ensure_first_rounds(db, farm_id, reference) is expected
            await db.commit()
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title="PPR round (December 2026) — listed animals only",
                title_key="ppr_vaccination_round",
                title_args={"month": "December", "year": 2026, "components": ["PPR"]},
                due_date=date(2026, 12, 15),
                category="VACCINE",
                status="SKIPPED",
                skipped_at=datetime(2026, 12, 15, 6, 0),
                auto_generated=True,
            )
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(db, farm)
        assert not await _ensure_first_rounds(db, farm_id, date(2026, 10, 15))
        await db.commit()
    async with get_sessionmaker()() as db:
        keys = sorted(
            (task.title_key, task.due_date)
            for task in (await db.execute(select(Task).where(Task.farm_id == farm_id))).scalars()
        )
        # The goat is on the 15 September Goat Pox first round, so the
        # 15 October one has nobody new to list.
        assert keys == [
            ("goat_pox_first_round", date(2026, 9, 15)),
            ("ppr_first_round", date(2026, 9, 15)),
            ("ppr_vaccination_round", date(2026, 12, 15)),
        ]
        assert animal_id > 0


async def test_another_farms_rows_do_not_suppress_this_farms_first_rounds(
    client: httpx.AsyncClient,
) -> None:
    first_farm, _first_animal = await _initial_restored_cadence_farm(client, "first-a")
    second_farm, second_animal = await _initial_restored_cadence_farm(client, "first-b")
    reference = date(2026, 9, 15)
    for farm_id in (first_farm, second_farm):
        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            await lock_manual_task_queue(db, farm)
            assert await _ensure_first_rounds(db, farm_id, reference)
            await db.commit()
    async with get_sessionmaker()() as db:
        tasks = list((await db.execute(select(Task).where(Task.farm_id == second_farm))).scalars())
        assert sorted(task.title_key or "" for task in tasks) == [
            "goat_pox_first_round",
            "ppr_first_round",
        ]
        for task in tasks:
            assert await _targets(db, task.id) == {second_animal}
