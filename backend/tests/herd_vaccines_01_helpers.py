"""Shared fixtures for the herd-vaccines-01-cadence tests.

The whole-herd calendar (FMD 1 March and 1 September, the 1 May ET round, the
15 December PPR and Goat Pox rounds) and a farm's first PPR and Goat Pox
rounds (at its 1st and 15th sessions until its first 15 December round) are
issued by the sweep from dated facts, so these helpers pin the sweep's date
(herd_round_deferrals_helpers.pin_day), date the farm's first stock
(``stocked``: the backfill floor; tests create animals at the wall clock's
time, so a 2027 sweep would otherwise late-issue a December 2026 round) and
write doses directly with their own dates (dated_repeats_helpers.dose).
Series rows are built only through cadence.calendar_round_args, first-round
rows only with their session, due date and components (plan fixture rule i).
"""

from __future__ import annotations

from datetime import date, datetime

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    BucketMove,
    Farm,
    HealthRound,
    HealthRoundTarget,
    Task,
    TaskStatus,
)
from app.services.cadence import (
    _FIRST_ROUND_TITLES,
    _SERIES_ROUND_TITLES,
    calendar_round_args,
)
from app.services.herd_series import FIRST_ROUND_KEYS, WHOLE_HERD_SERIES
from app.utils import utcnow

from . import herd_round_deferrals_helpers as hrd
from .conftest import owner_with_farm
from .dated_repeats_helpers import MONTHS
from .test_cadence import herd_rounds
from .type_helpers import Headers

ET = "Enterotoxaemia (ET)"
PPR = "PPR"
GOAT_POX = "Goat Pox"
ET_KEY = "et_hs_premonsoon_round"
PPR_KEY = "ppr_vaccination_round"
GOAT_POX_KEY = "goat_pox_round"
FMD_KEY = "fmd_vaccination_round"
PPR_FIRST = "ppr_first_round"
GOAT_POX_FIRST = "goat_pox_first_round"
VACCINE_KEYS = (FMD_KEY, ET_KEY, PPR_KEY, GOAT_POX_KEY, PPR_FIRST, GOAT_POX_FIRST)


async def farm(client: httpx.AsyncClient, *, email: str = "owner@farm.in") -> tuple[Headers, int]:
    """A farm registered long ago (its creation never floors a backfill)."""
    headers = await owner_with_farm(client, email=email)
    farm_id = int(headers["X-Farm-Id"])
    await hrd.age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def stocked(farm_id: int, on: date) -> None:
    """The farm's goats were all recorded on ``on`` (rows and first pens)."""
    await hrd.introduce(farm_id, on)


async def adult(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    sex: str = "F",
    recorded: date | None = None,
) -> int:
    """An adult of estimated age (born about January 2022); ``recorded``
    dates its row and first pen (else the wall clock's time: call stocked)."""
    animal_id = await hrd.animal(client, headers, tag, sex=sex)
    if recorded is not None:
        await recorded_on(animal_id, recorded)
    return animal_id


async def recorded_on(animal_id: int, on: date) -> None:
    """One goat was recorded on ``on``: her row and her first placement."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(created_at=datetime(on.year, on.month, on.day))
        )
        await db.execute(
            update(BucketMove)
            .where(BucketMove.animal_id == animal_id, BucketMove.from_bucket.is_(None))
            .values(effective_date=on)
        )
        await db.commit()


async def rounds(farm_id: int, key: str) -> list[Task]:
    return await herd_rounds(farm_id, key)


async def vaccine_rounds(farm_id: int) -> dict[str, list[Task]]:
    """The farm's herd-level calendar and first rounds, by key."""
    return {key: await herd_rounds(farm_id, key) for key in VACCINE_KEYS}


async def components_of(task: Task) -> list[str]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task.id)
        assert round_ is not None, task.title
        return list(round_.required_components)


async def listed(task: Task) -> set[int]:
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(HealthRoundTarget.task_id == task.id)
                )
            ).scalars()
        )


async def set_status(task: Task, status: str) -> None:
    """A person closes or skips a round (its status written directly; a
    closed round gets its completion time, a skipped one the farm owner as
    the one who skipped it)."""
    async with get_sessionmaker()() as db:
        row = await db.get(Task, task.id)
        assert row is not None
        row.status = status
        if status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value):
            row.completed_at = utcnow()
        if status == TaskStatus.SKIPPED.value:
            farm = await db.get(Farm, row.farm_id)
            assert farm is not None
            # A person's skip, as services/tasks.skip_task writes it (the
            # owed rule reads a skip with no skipped_by_id as the system's).
            row.skipped_by_id = farm.owner_id
            row.skipped_at = utcnow()
            row.skip_reason = "Skipped by the owner (test)"
        await db.commit()


async def skip(task: Task) -> None:
    await set_status(task, TaskStatus.SKIPPED.value)


def series_title(key: str, occurrence: date) -> str:
    return _SERIES_ROUND_TITLES[key].format(
        month=MONTHS[occurrence.month - 1], year=occurrence.year
    )


def first_title(key: str, session: date) -> str:
    return _FIRST_ROUND_TITLES[key].format(session=session.isoformat())


async def seed_series_row(
    farm_id: int,
    programme: str,
    occurrence: date,
    *,
    status: str = TaskStatus.DONE.value,
) -> int:
    """A herd-level series row of ``programme`` for ``occurrence`` (built by
    calendar_round_args, as the cadence builds it), with no snapshot: only
    its identity is read (a farm whose series has run)."""
    key = WHOLE_HERD_SERIES[programme].round_key
    assert key is not None
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=series_title(key, occurrence),
            title_key=key,
            title_args=calendar_round_args(key, occurrence, occurrence),
            due_date=occurrence,
            category="VACCINE",
            status=status,
            completed_at=(
                utcnow() if status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value) else None
            ),
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        return task.id


def no_young_stock_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch off the kids' rounds only (the calendar and first rounds stay)."""
    hrd.no_other_herd_rounds(monkeypatch, keep={"_ensure_calendar_rounds", "_ensure_first_rounds"})


def no_first_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch off the first rounds only."""
    hrd.no_other_herd_rounds(
        monkeypatch, keep={"_ensure_calendar_rounds", "_ensure_young_stock_rounds"}
    )


def calendar_only(monkeypatch: pytest.MonkeyPatch) -> None:
    hrd.no_other_herd_rounds(monkeypatch, keep={"_ensure_calendar_rounds"})


def first_rounds_only(monkeypatch: pytest.MonkeyPatch) -> None:
    hrd.no_other_herd_rounds(monkeypatch, keep={"_ensure_first_rounds"})


__all__ = [
    "ET",
    "ET_KEY",
    "FIRST_ROUND_KEYS",
    "FMD_KEY",
    "GOAT_POX",
    "GOAT_POX_FIRST",
    "GOAT_POX_KEY",
    "PPR",
    "PPR_FIRST",
    "PPR_KEY",
]
