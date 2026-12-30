"""Shared helpers for the quarantine-v2 round A tests (the protocol core).

The quarantine protocol v2 (models/helpers QUARANTINE_STEPS) is judged on
real dates, so these helpers pin one business day for every route, service
and schema clock that reads one (``pin``), buy a batch through the API, find
its steps, review and record them through the record route, and set the few
facts a scenario needs straight in the database (a goat's own age, a mark's
day). Records go through the API, never SQL, so the list rule, the deferral
rule and the planner all run.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, PurchaseBatch, Task, VaccineDeferral

from .conftest import owner_with_farm
from .medicine_register_helpers import register_product
from .test_cadence import age_farm_creation, run_ensure
from .type_helpers import Headers

PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
MARKS = "/api/health/fitness-marks"
ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"

_TODAY_MODULES = (
    "app.services.cadence",
    "app.services.health_rounds",
    "app.services.quarantine_plan",
    "app.api.health",
    "app.api.tasks",
    "app.services.tasks",
    "app.schemas.common",
    "app.services.chronology",
    # Round A, repair 1: a departure settles the batch's goat-list steps
    # (services/animals), and the kidding and pre-kidding readers judge the
    # batch steps on the farm's day (services/kidding, services/breeding).
    "app.api.animals",
    "app.services.animals",
    "app.services.kidding",
    "app.services.breeding",
    # Round B: the samples, results and arrival routes.
    "app.api.test_results",
    "app.api.quarantine",
)


def pin(monkeypatch: pytest.MonkeyPatch, day: date) -> date:
    """One business day for the routes, the services and the schemas' 'not in
    the future' clock (each module imported its own ``today``)."""

    def frozen(*_args: object, **_kwargs: object) -> date:
        return day

    for module in _TODAY_MODULES:
        monkeypatch.setattr(f"{module}.today", frozen)
    return day


def day_of(bought: date, number: int) -> date:
    """Protocol day ``number`` of a batch bought on ``bought`` (no anchor)."""
    return bought + timedelta(days=number - 1)


async def farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def buy(
    client: httpx.AsyncClient,
    headers: Headers,
    bought: date,
    *,
    count: int = 3,
    sex: str = "F",
    avg_age_months: float = 10,
    expect: int = 201,
    **extra: object,
) -> tuple[int, list[int]]:
    """A purchase batch through POST /api/purchases/new: (batch id, goat ids)."""
    response = await client.post(
        "/api/purchases/new",
        json={
            "date": bought.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": count,
            "avg_age_months": avg_age_months,
            "create_animals": True,
            "sex": sex,
            **extra,
        },
        headers=headers,
    )
    assert response.status_code == expect, response.text
    batch_id = int(response.json()["id"])
    async with get_sessionmaker()() as db:
        goats = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    return batch_id, goats


async def steps(batch_id: int) -> list[Task]:
    """The batch's linked steps, oldest first."""
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.purchase_batch_id == batch_id).order_by(Task.id)
                )
            ).scalars()
        )


async def step(batch_id: int, key: str, *, status: str | None = "PENDING") -> Task:
    """The batch's one step of ``key`` (of ``status`` when given)."""
    found = [
        task
        for task in await steps(batch_id)
        if task.title_key == key and (status is None or task.status == status)
    ]
    assert len(found) == 1, (key, [(task.title_key, task.status) for task in await steps(batch_id)])
    return found[0]


async def goat_steps(batch_id: int, key: str, *, status: str = "PENDING") -> list[Task]:
    """The batch's goat-list steps of ``key`` (of ``status``), by due date."""
    found = [
        task for task in await steps(batch_id) if task.title_key == key and task.status == status
    ]
    return sorted(found, key=lambda task: (task.due_date, task.id))


def listed_on(task: Task) -> list[int]:
    """A goat-list step's goats."""
    return sorted(int(item) for item in (task.title_args or {}).get("animal_ids", []))


async def set_goat(animal_id: int, **values: object) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == animal_id).values(**values))
        await db.commit()


async def own_age(animal_id: int, born: date, recorded: date) -> None:
    """Her own age, recorded (R28): the estimate and its day."""
    await set_goat(animal_id, estimated_dob=born, date_of_birth=None, own_age_recorded_on=recorded)


async def set_batch(batch_id: int, **values: object) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(PurchaseBatch).where(PurchaseBatch.id == batch_id).values(**values))
        await db.commit()


async def review(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    task: Task,
    *,
    expect: int = 200,
    **extra: object,
) -> dict[str, Any]:
    response = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": task.id, **extra},
        headers=headers,
    )
    assert response.status_code == expect, response.text
    body: dict[str, Any] = response.json()
    return body


async def record(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    task: Task,
    expected: Sequence[int],
    *,
    on: date,
    **extra: object,
) -> httpx.Response:
    """The linked batch record of ``task`` for ``expected`` dated ``on``."""
    body: dict[str, object] = {
        "scope": "batch",
        "purchase_batch_id": batch_id,
        "expected_animal_ids": list(expected),
        "type": task.category,
        "task_id": task.id,
        "date": on.isoformat(),
    }
    if "product_ids" not in extra and "product_name" not in extra:
        body["product_name"] = "Protocol dose" if task.category == "VACCINE" else "Fenbendazole"
    body.update(extra)
    return await client.post(EVENTS, json=body, headers=headers)


async def record_reviewed(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    task: Task,
    *,
    on: date,
    **extra: object,
) -> httpx.Response:
    """Review the step then record exactly the reviewed set."""
    reviewed = await review(client, headers, batch_id, task, event_date=on.isoformat())
    return await record(
        client, headers, batch_id, task, reviewed["target_animal_ids"], on=on, **extra
    )


async def mark(
    client: httpx.AsyncClient,
    headers: Headers,
    task: Task | None,
    animal_ids: Sequence[int],
    signs: Sequence[str],
    *,
    temperature_c: float | None = None,
    expect: int = 200,
) -> dict[str, Any]:
    body: dict[str, object] = {"animal_ids": list(animal_ids), "signs": list(signs)}
    if task is not None:
        body["task_id"] = task.id
    if temperature_c is not None:
        body["temperature_c"] = temperature_c
    response = await client.post(MARKS, json=body, headers=headers)
    assert response.status_code == expect, response.text
    result: dict[str, Any] = response.json()
    return result


async def drench_products(client: httpx.AsyncClient, headers: Headers) -> dict[str, int]:
    """The four quarantine drench groups as registered products."""
    made: dict[str, int] = {}
    for code, name, strength in (
        ("fenbendazole", "Fenbendazole 2.5%", 25),
        ("levamisole", "Levamisole 3%", 30),
        ("ivermectin", "Ivermectin oral 0.08%", 0.8),
        ("closantel", "Closantel 5%", 50),
    ):
        product = await register_product(client, headers, name, ingredients=[(code, strength)])
        made[code] = int(product["id"])
    return made


async def deferral_rows(task_id: int) -> list[VaccineDeferral]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(VaccineDeferral)
                    .where(VaccineDeferral.task_id == task_id)
                    .order_by(VaccineDeferral.animal_id, VaccineDeferral.id)
                )
            ).scalars()
        )


async def sweep(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    pin(monkeypatch, day)
    await run_ensure(farm_id)


async def tasks_by_key(farm_id: int, key: str) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.title_key == key)
                    .order_by(Task.id)
                )
            ).scalars()
        )


async def dose(
    farm_id: int,
    animal_id: int,
    template_name: str,
    on: date,
    *,
    batch_id: int | None = None,
    given_before_purchase: bool = False,
    seller_card_seen: bool = False,
    certificate_number: str | None = None,
    event_type: str = "VACCINE",
    product_name: str | None = None,
    substances: list[str] | None = None,
) -> int:
    """A recorded, template-linked dose (a camp, a herd round, a seller's
    card), written straight to the log: a fact the list rule reads."""
    from app.models import HealthEvent, VaccineTemplate

    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
        ).scalar_one()
        values: dict[str, object] = {}
        if substances is not None:
            values["substances"] = substances
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            purchase_batch_id=batch_id,
            date=on,
            type=event_type,
            product_name=product_name,
            disease_target=template_name if event_type == "VACCINE" else None,
            schedule_template_name=template.name,
            schedule_template_id=template.id,
            given_before_purchase=given_before_purchase,
            seller_card_seen=seller_card_seen,
            certificate_number=certificate_number,
            **values,
        )
        db.add(event)
        await db.commit()
        return int(event.id)


async def drench_all(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, on: date
) -> list[int]:
    """Record the day-4 drench step for its reviewed set (the goats it lists):
    their quarantine drench is then no longer owed."""
    drench = await step(batch_id, "quarantine_deworm")
    response = await record_reviewed(client, headers, batch_id, drench, on=on)
    assert response.status_code == 201, response.text
    return [int(row["animal_id"]) for row in response.json()]


async def progress(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    bought: date,
    monkeypatch: pytest.MonkeyPatch,
    *,
    through: int,
    skip: frozenset[str] = frozenset(),
) -> None:
    """Record every scheduled VACCINE or DEWORMING step of the batch due by
    protocol day ``through`` (each for its reviewed set, on its own day), and
    mark the others Done, except the keys in ``skip``: the protocol as the
    crew works it."""
    for task in sorted(await steps(batch_id), key=lambda item: (item.due_date, item.id)):
        if task.status != "PENDING" or task.title_key in skip:
            continue
        if task.due_date > day_of(bought, through):
            continue
        if task.title_key not in {
            "quarantine_deworm",
            "quarantine_et_dose1",
            "quarantine_ppr_vaccine",
            "quarantine_goat_pox_vaccine",
            "quarantine_fmd_vaccine",
            "quarantine_et_booster",
            "quarantine_fmd_booster",
        }:
            continue
        pin(monkeypatch, task.due_date)
        extra: dict[str, object] = {}
        if task.title_key in ("quarantine_et_dose1", "quarantine_et_booster"):
            extra["disease_target"] = "ET + TT"
        reviewed = await review(
            client, headers, batch_id, task, event_date=task.due_date.isoformat()
        )
        response = await record(
            client,
            headers,
            batch_id,
            task,
            reviewed["target_animal_ids"],
            on=task.due_date,
            **extra,
        )
        assert response.status_code == 201, (task.title_key, response.text)
