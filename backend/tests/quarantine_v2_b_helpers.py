"""Shared helpers for the quarantine-v2 round B tests (results and chains).

Built on round A's helpers (``quarantine_v2_helpers``): one pinned business
day, a batch bought through the API, its steps. Round B adds the arrival
check, the samples form, results and their corrections, all through the API,
and a goat's treatment record written straight to the log (a fact the
treatment steps read, as round A's ``dose`` writes a dose).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    AnimalBreedingBar,
    AnimalTestResult,
    AnimalTestSample,
    BrucellosisInvestigation,
    Farm,
    HealthEvent,
    Task,
)

from .quarantine_v2_helpers import buy, pin
from .type_helpers import Headers

ARRIVAL = "/api/quarantine/batches/{batch}/arrival-inspection"
SAMPLES = "/api/health/test-results/samples"
RESULTS = "/api/health/test-results/samples/{sample}/results"
VOID_RESULT = "/api/health/test-results/results/{result}/void"
VOID_SAMPLE = "/api/health/test-results/samples/{sample}/void"
PAGE = "/api/health/test-results"


def goat_row(animal_id: int, **extra: object) -> dict[str, object]:
    """A healthy goat's arrival row (overridden by ``extra``)."""
    row: dict[str, object] = {
        "animal_id": animal_id,
        "temperature_c": "39.2",
        "weight_kg": "24.5",
        "famacha": 2,
        "bcs": "3.0",
    }
    row.update(extra)
    return row


async def arrival(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    rows: Sequence[dict[str, object]],
    *,
    on: date,
    task_id: int | None = None,
    expect: int = 200,
    footbath_done: bool = True,
    sexes_apart: bool = True,
) -> dict[str, Any]:
    body: dict[str, object] = {
        "inspected_on": on.isoformat(),
        "footbath_done": footbath_done,
        "sexes_apart": sexes_apart,
        "goats": list(rows),
    }
    if task_id is not None:
        body["task_id"] = task_id
    response = await client.post(ARRIVAL.format(batch=batch_id), json=body, headers=headers)
    assert response.status_code == expect, response.text
    result: dict[str, Any] = response.json()
    return result


async def page(client: httpx.AsyncClient, headers: Headers, task_id: int) -> dict[str, Any]:
    response = await client.get(PAGE, params={"task_id": task_id}, headers=headers)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def samples(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    rows: Sequence[dict[str, object]],
    *,
    on: date,
    expect: int = 200,
    **extra: object,
) -> dict[str, Any]:
    body: dict[str, object] = {"task_id": task_id, "sampled_on": on.isoformat(), "rows": list(rows)}
    body.update(extra)
    response = await client.post(SAMPLES, json=body, headers=headers)
    assert response.status_code == expect, response.text
    result: dict[str, Any] = response.json()
    return result


async def results(
    client: httpx.AsyncClient,
    headers: Headers,
    sample_id: int,
    rows: Sequence[dict[str, object]],
    *,
    expect: int = 200,
) -> dict[str, Any]:
    response = await client.post(
        RESULTS.format(sample=sample_id), json={"results": list(rows)}, headers=headers
    )
    assert response.status_code == expect, response.text
    result: dict[str, Any] = response.json()
    return result


def count(epg: int, **extra: object) -> dict[str, object]:
    """A worm count result (McMaster, factor 50)."""
    row: dict[str, object] = {
        "test": "FEC",
        "result": "POSITIVE" if epg > 0 else "NEGATIVE",
        "fec_method": "MCMASTER",
        "multiplication_factor": 50,
        "eggs_counted": epg // 50,
        "strongyle_epg": epg,
    }
    row.update(extra)
    return row


def lab(test: str, result: str, **extra: object) -> dict[str, object]:
    row: dict[str, object] = {"test": test, "result": result}
    row.update(extra)
    return row


def sample_of(response: dict[str, Any], animal_id: int | None, kind: str) -> dict[str, Any]:
    for item in response["samples"]:
        if item["animal_id"] == animal_id and item["kind"] == kind:
            found: dict[str, Any] = item
            return found
    raise AssertionError((animal_id, kind, response["samples"]))


async def task_by_id(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def duties(farm_id: int, key: str, *, status: str | None = "PENDING") -> list[Task]:
    async with get_sessionmaker()() as db:
        statement = select(Task).where(Task.farm_id == farm_id, Task.title_key == key)
        if status is not None:
            statement = statement.where(Task.status == status)
        return list((await db.execute(statement.order_by(Task.id))).scalars())


async def bars_of(animal_id: int) -> list[AnimalBreedingBar]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(AnimalBreedingBar)
                    .where(AnimalBreedingBar.animal_id == animal_id)
                    .order_by(AnimalBreedingBar.id)
                )
            ).scalars()
        )


async def investigations_of(animal_id: int) -> list[BrucellosisInvestigation]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(BrucellosisInvestigation)
                    .where(BrucellosisInvestigation.animal_id == animal_id)
                    .order_by(BrucellosisInvestigation.id)
                )
            ).scalars()
        )


async def samples_of(animal_id: int) -> list[AnimalTestSample]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(AnimalTestSample)
                    .where(AnimalTestSample.animal_id == animal_id)
                    .order_by(AnimalTestSample.id)
                )
            ).scalars()
        )


async def treat(
    farm_id: int,
    animal_id: int,
    substances: list[str],
    on: date,
    *,
    product: str = "Deltamethrin pour-on",
    event_type: str = "TREATMENT",
    route: str | None = None,
    given_before_purchase: bool = False,
    seller_card_seen: bool = False,
) -> int:
    """A goat's live treatment record written straight to the log (the
    coverage rule reads its substances, its route (repair 1: an injection for
    mange) and whether it is the farm's own dose)."""
    async with get_sessionmaker()() as db:
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type=event_type,
            product_name=product,
            substances=substances,
            route=route,
            given_before_purchase=given_before_purchase,
            seller_card_seen=seller_card_seen,
        )
        db.add(event)
        await db.commit()
        return int(event.id)


async def negative_rbpt(farm_id: int, animal_id: int, on: date) -> None:
    """Her serum of that day, read NEGATIVE on the RBPT: a goat of a purchase
    batch is bred only with one (repair 5; DAHD SVTG 3.16)."""
    async with get_sessionmaker()() as db:
        owner_id = (await db.get_one(Farm, farm_id)).owner_id
        sample = AnimalTestSample(
            farm_id=farm_id,
            animal_id=animal_id,
            kind="SERUM",
            sampled_on=on,
            tests_requested=["RBPT"],
            recorded_by_id=owner_id,
        )
        db.add(sample)
        await db.flush()
        db.add(
            AnimalTestResult(
                farm_id=farm_id,
                sample_id=sample.id,
                test="RBPT",
                result="NEGATIVE",
                resulted_on=on,
                recorded_by_id=owner_id,
            )
        )
        await db.commit()


async def force_created_at(task_id: int, when: datetime) -> None:
    """A step's wall-clock creation time moved (IR17: no rule reads it)."""
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == task_id).values(created_at=when))
        await db.commit()


async def record_event(
    client: httpx.AsyncClient, headers: Headers, *, expect: int | None = 201, **body: object
) -> httpx.Response:
    """A health record through POST /api/health/events (a TREATMENT or a
    DEWORMING), as the crew enters it."""
    response = await client.post("/api/health/events", json=body, headers=headers)
    if expect is not None:
        assert response.status_code == expect, response.text
    return response


async def void_result(
    client: httpx.AsyncClient,
    headers: Headers,
    result_id: int,
    reason: str = "Wrong pot read",
    *,
    expect: int = 200,
) -> dict[str, Any]:
    response = await client.post(
        VOID_RESULT.format(result=result_id), json={"reason": reason}, headers=headers
    )
    assert response.status_code == expect, response.text
    body: dict[str, Any] = response.json()
    return body


async def void_sample(
    client: httpx.AsyncClient,
    headers: Headers,
    sample_id: int,
    reason: str = "Wrong goat's tube",
    *,
    expect: int = 200,
) -> dict[str, Any]:
    response = await client.post(
        VOID_SAMPLE.format(sample=sample_id), json={"reason": reason}, headers=headers
    )
    assert response.status_code == expect, response.text
    body: dict[str, Any] = response.json()
    return body


async def complete(client: httpx.AsyncClient, headers: Headers, task_id: int) -> httpx.Response:
    return await client.post(f"/api/tasks/{task_id}/complete", headers=headers)


def result_id_of(response: dict[str, Any], index: int = 0) -> int:
    """The first live result's id of a results route's sample."""
    live = [row for row in response["sample"]["results"] if row["voided_at"] is None]
    return int(live[index]["id"])


async def buy_on(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    on: date,
    **extra: Any,
) -> tuple[int, list[int]]:
    """Buy a batch on ``on`` with the business day pinned there."""
    pin(monkeypatch, on)
    return await buy(client, headers, on, **extra)
