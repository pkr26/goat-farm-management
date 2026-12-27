"""The cadence's dedupe history must outlive the terminal-task purge (health-01).

The cadence decides "this round already happened" from Task rows of any
status. Retention deletes DONE/SKIPPED/VERIFIED rows once their terminal
timestamp is older than ``retention_terminal_task_days``. When the purge
horizon was the same 365 days as the cadence horizon, a span containing
29 February deleted a round completed on the day it unlocked one day before
its anniversary, and the next sweep re-issued it as an overdue whole-herd
duty (or minted the annual PPR round early). These tests run both sweeps
end to end at those boundaries with the shipped defaults. (Since
herd-vaccines-01-cadence the PPR round is the 15 December series round, so
its memory is its calendar row, as for FMD.)
"""

from datetime import date, datetime
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select, update

from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import HealthRound, HealthRoundTarget, Task, TaskStatus
from app.services import retention
from app.services.retention import run_retention_sweep
from app.services.screening.s3 import ScreeningStorage

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    make_animal,
    run_ensure,
)


def _settings(**overrides: Any) -> Settings:
    return Settings(environment="development", s3_bucket="test-bucket", **overrides)


@pytest.fixture(autouse=True)
def _stub_permanent_object_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ScreeningStorage, "delete_permanently", lambda _storage, _keys: None)


def _freeze_retention_clock(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    monkeypatch.setattr(retention, "utcnow", lambda: instant)


async def _herd_series(farm_id: int, title_key: str) -> list[Task]:
    return [
        task
        for task in await farm_tasks(farm_id, "VACCINE")
        if task.title_key == title_key and task.animal_id is None and task.purchase_batch_id is None
    ]


async def _complete(task_id: int, completed_at: datetime) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == task_id)
            .values(status=TaskStatus.DONE.value, completed_at=completed_at)
        )
        await db.commit()


async def test_round_completed_on_day_one_is_not_resurrected_across_leap_year(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """be-background-data-1, scenario 1 (default settings).

    The September 2027 FMD round is completed at 10:00 IST on 1 Sep 2027, the
    day it appears. The daily retention sweep at 17:30 IST on 31 Aug 2028 (a
    span containing 29 Feb 2028) used to compute now − 365 d = 1 Sep 2027
    12:00 UTC and delete it; the cadence sweep the same day still treated
    September 2027 as the series' latest occurrence and re-issued it ~11
    months overdue with a fresh all-animal snapshot. The round, and its
    target evidence, must survive instead."""
    headers = await owner_with_farm(client, email="coupling-leap-fmd@farm.in")
    await make_animal(client, headers, "LEAP-FMD-1")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2027, 1, 1))
    await age_animal_introduction(farm_id, date(2027, 1, 1))

    freeze_business_date(monkeypatch, date(2027, 9, 1))
    await run_ensure(farm_id)
    september = [
        task
        for task in await _herd_series(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "September" and task.title_args.get("year") == 2027
    ]
    assert len(september) == 1
    round_id = september[0].id
    await _complete(round_id, datetime(2027, 9, 1, 4, 30))  # 10:00 IST

    _freeze_retention_clock(monkeypatch, datetime(2028, 8, 31, 12, 0))  # 17:30 IST
    async with get_sessionmaker()() as db:
        await run_retention_sweep(db, _settings())
    freeze_business_date(monkeypatch, date(2028, 8, 31))
    await run_ensure(farm_id)

    september = [
        task
        for task in await _herd_series(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "September" and task.title_args.get("year") == 2027
    ]
    assert [(task.id, task.status) for task in september] == [(round_id, "DONE")], (
        "the completed round must survive the purge and keep standing for its occurrence"
    )
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, round_id) is not None
        targets = (
            await db.execute(
                select(HealthRoundTarget.animal_id).where(HealthRoundTarget.task_id == round_id)
            )
        ).all()
        assert len(targets) == 1


async def test_ppr_is_not_reminted_after_terminal_purge(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """x-time-money-units-8 / be-health-cadence-6: the PPR round's only
    memory is its task. herd-vaccines-01-cadence re-baseline: the round is
    the 15 December series round (no anniversary round), so the boundary is
    its calendar row's. A round due 15 Dec 2027 and completed at 05:00 IST
    that day (14 Dec 23:30 UTC) would be purged by the 14 Dec 2028 retention
    sweep under the old 365-day default (a span containing 29 Feb 2028), and
    the cadence sweep that day, whose latest occurrence is still December
    2027, would re-issue it a year late. It must survive, and the next
    15 December issue the next round exactly once. The 90-day setting from
    the finding's failure scenario is now refused."""
    headers = await owner_with_farm(client, email="coupling-leap-ppr@farm.in")
    await make_animal(client, headers, "LEAP-PPR-1")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2027, 1, 1))
    await age_animal_introduction(farm_id, date(2027, 1, 1))

    freeze_business_date(monkeypatch, date(2027, 12, 15))
    await run_ensure(farm_id)
    ppr = await _herd_series(farm_id, "ppr_vaccination_round")
    assert [task.due_date for task in ppr] == [date(2027, 12, 15)]
    await _complete(ppr[0].id, datetime(2027, 12, 14, 23, 30))  # 05:00 IST, 15 Dec

    _freeze_retention_clock(monkeypatch, datetime(2028, 12, 14, 12, 0))
    async with get_sessionmaker()() as db:
        await run_retention_sweep(db, _settings())
    freeze_business_date(monkeypatch, date(2028, 12, 14))
    await run_ensure(farm_id)

    ppr = await _herd_series(farm_id, "ppr_vaccination_round")
    assert [(task.due_date, task.status) for task in ppr] == [(date(2027, 12, 15), "DONE")]

    # The next 15 December still issues the next round, exactly once.
    freeze_business_date(monkeypatch, date(2028, 12, 15))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    ppr = await _herd_series(farm_id, "ppr_vaccination_round")
    assert [(task.due_date, task.status) for task in ppr] == [
        (date(2027, 12, 15), "DONE"),
        (date(2028, 12, 15), "PENDING"),
    ]
    # An operator can no longer shorten the purge below the cadence horizon
    # (the finding's GOATFARM_RETENTION_TERMINAL_TASK_DAYS=90 scenario).
    with pytest.raises(ValidationError):
        _settings(retention_terminal_task_days=90)
