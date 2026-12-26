"""Shared fixtures for the dated-repeats-and-young-stock-guards tests.

The kids' rounds read dated facts (birth dates, pens, doses with their
next-due dates and authorities, services and kiddings), so these helpers
write them directly with their own dates, and pin the sweep's and the
services' business date (herd_round_deferrals_helpers.pin_day). Animals are
farm-born entries (source BORN: no purchase clause), placed in their pen with
a recorded move.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    HealthEvent,
    HealthRoundCoverage,
    HealthRoundTarget,
    Task,
    VaccineDeferral,
    VaccineTemplate,
)
from app.services.health_rounds import credit_open_rounds, open_round_task_ids
from app.services.tasks import complete_task
from app.utils import utcnow

from . import herd_round_deferrals_helpers as hrd
from .test_cadence import herd_rounds
from .type_helpers import Headers, json_int

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
FIRST_DOSE = "young_stock_first_dose_round"
BOOSTER = "young_stock_booster_round"
SECOND_DOSE = "young_stock_second_dose_round"
FOUR_MONTH = ["FMD", "PPR", "Goat Pox"]
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


async def farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    return await hrd.farm(client, since=date(2024, 1, 1))


async def goat(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    sex: str,
    born: date | None,
    bucket: str | None = None,
    dam_id: int | None = None,
    retained: bool = False,
    moved_on: date = date(2025, 1, 2),
) -> int:
    """A farm-born animal (a placeholder birth date for the route, then its
    real one written directly: a 2027 birth date is a future date today), in
    ``bucket`` (its kids' pen by default) since ``moved_on``."""
    response = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "BORN",
            "current_bucket": "MALE_KIDS" if sex == "M" else "FEMALE_KIDS",
            "date_of_birth": "2025-06-01",
            "historical_import_reason": "Dated repeats fixture",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    animal_id = json_int(response.json()["id"])
    await hrd.set_animal(
        animal_id,
        date_of_birth=born,
        estimated_dob=None if born is not None else date(2024, 1, 1),
        dam_id=dam_id,
        retain_as_sire=retained,
    )
    if bucket is not None and bucket != ("MALE_KIDS" if sex == "M" else "FEMALE_KIDS"):
        await hrd.set_bucket(animal_id, bucket, moved_on=moved_on)
    return animal_id


async def dose(
    farm_id: int,
    animal_id: int,
    template_name: str,
    on: date,
    *,
    next_due: date | None = None,
    authority: str = "Farm vet",
) -> int:
    """A recorded, template-linked vaccine dose (written directly, as a camp
    or an earlier record would stand), with its next-due date and authority."""
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
        ).scalar_one()
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type="VACCINE",
            disease_target=template_name,
            schedule_template_name=template.name,
            schedule_template_id=template.id,
            next_due_date=next_due,
            next_due_authority=authority if next_due is not None else None,
        )
        db.add(event)
        await db.commit()
        return event.id


async def credit(farm_id: int, animal_ids: Sequence[int], day: date) -> list[Task]:
    """credit_open_rounds as the record route runs it after a dose dated
    ``day`` (every open VACCINE herd round asking these animals); returns
    the rounds it completed (not closed here)."""
    async with get_sessionmaker()() as db:
        ids = await open_round_task_ids(db, farm_id, list(animal_ids), "VACCINE")
        tasks = list(
            (await db.execute(select(Task).where(Task.id.in_(ids)).order_by(Task.id))).scalars()
        )
        done = await credit_open_rounds(db, tasks, list(animal_ids), day, credited_at=utcnow())
        await db.commit()
        return done


async def young_round(farm_id: int, key: str, components: list[str], anchor: date) -> Task | None:
    """This month's young-stock round of ``key`` asking ``components``."""
    found = [
        task
        for task in await herd_rounds(farm_id, key)
        if task.title_args.get("components") == components
        and task.title_args.get("month") == MONTHS[anchor.month - 1]
        and task.title_args.get("year") == anchor.year
    ]
    assert len(found) <= 1, found
    return found[0] if found else None


async def targets(task: Task | None) -> set[int]:
    if task is None:
        return set()
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(HealthRoundTarget.task_id == task.id)
                )
            ).scalars()
        )


async def coverage(task: Task) -> dict[tuple[int, str], int]:
    async with get_sessionmaker()() as db:
        return {
            (row.animal_id, row.component): row.health_event_id
            for row in (
                await db.execute(
                    select(HealthRoundCoverage).where(HealthRoundCoverage.task_id == task.id)
                )
            ).scalars()
        }


async def deferrals(task: Task) -> dict[tuple[int, str], VaccineDeferral]:
    async with get_sessionmaker()() as db:
        return {
            (row.animal_id, row.programme): row
            for row in (
                await db.execute(select(VaccineDeferral).where(VaccineDeferral.task_id == task.id))
            ).scalars()
        }


async def close(task: Task | None) -> None:
    """Close a round as the evidence closes one (attributed to nobody), as
    if worked: a later month's round then stands alone."""
    assert task is not None
    async with get_sessionmaker()() as db:
        row = await db.get(Task, task.id)
        assert row is not None
        await complete_task(db, row, None)
        await db.commit()


def young_stock_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the kids' rounds (and the owed sessions) in the sweep."""
    hrd.no_other_herd_rounds(monkeypatch, keep={"_ensure_young_stock_rounds"})


async def sweep(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    await hrd.sweep(monkeypatch, farm_id, day)
