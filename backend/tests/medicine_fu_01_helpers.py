"""Shared fixtures for the medicine-fu-01 tests (antibiotic stewardship and
tick checks)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import BreedingRecord, Task, TickCheck, TickCheckGoat
from app.utils import today

from .medicine_register_helpers import iso, make_goat, record

Headers = dict[str, str]
JsonObject = dict[str, Any]

# The prescribing vet ('Vet', with the registration number the prescription
# shows) and the prescription's number or date.
RX: dict[str, str] = {"vet_name": "Dr. Rao (KVC 1234)", "prescription_ref": "RX-2026-118"}
VET_REASON: dict[str, str] = {
    "reserve_justification_kind": "VET_REASON",
    "reserve_justification": "Pneumonia not answering oxytetracycline after 3 days",
}
CULTURE: dict[str, str] = {
    "reserve_justification_kind": "CULTURE",
    "reserve_justification": "ADDL Nizamabad 1234",
}
NO_TICKS: dict[str, str] = {"answer": "NO_TICKS"}
CYPERMETHRIN = "Cypermethrin pour-on"


async def goats(
    client: httpx.AsyncClient,
    headers: Headers,
    prefix: str,
    count: int,
    *,
    bucket: str = "FOUNDATION",
    sex: str = "F",
) -> list[int]:
    """``count`` herd goats in ``bucket``, ids ascending."""
    ids = [
        (await make_goat(client, headers, f"{prefix}{n}", sex=sex, bucket=bucket))["id"]
        for n in range(count)
    ]
    return sorted(ids)


async def post_record(
    client: httpx.AsyncClient,
    headers: Headers,
    body: Mapping[str, object],
    expect: int | None = 201,
) -> httpx.Response:
    """POST /api/health/events with ``body`` (scope animal unless it says)."""
    return await record(client, headers, expect, **body)


async def post_pen(
    client: httpx.AsyncClient,
    headers: Headers,
    ids: list[int],
    body: Mapping[str, object],
    bucket: str = "FOUNDATION",
    expect: int | None = 201,
) -> httpx.Response:
    """A pen (bucket) record of the reviewed goats ``ids`` with ``body``."""
    return await post_record(
        client,
        headers,
        {"scope": "bucket", "bucket": bucket, "expected_animal_ids": sorted(ids), **body},
        expect,
    )


async def pen_record(
    client: httpx.AsyncClient,
    headers: Headers,
    ids: list[int],
    *,
    bucket: str = "FOUNDATION",
    expect: int | None = 201,
    **body: object,
) -> httpx.Response:
    """A pen (bucket) record of the reviewed goats ``ids``."""
    return await record(
        client,
        headers,
        expect=expect,
        scope="bucket",
        bucket=bucket,
        expected_animal_ids=sorted(ids),
        **body,
    )


async def medicine_check(client: httpx.AsyncClient, headers: Headers, **body: object) -> JsonObject:
    payload = {key: iso(value) if isinstance(value, date) else value for key, value in body.items()}
    resp = await client.post("/api/health/events/medicine-check", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    out: JsonObject = resp.json()
    return out


def counted(ids: list[int], counts: list[int]) -> JsonObject:
    """A COUNTED tick answer for ``ids`` with ``counts``."""
    return {
        "answer": "COUNTED",
        "marked": [
            {"animal_id": animal_id, "ticks": ticks}
            for animal_id, ticks in zip(ids, counts, strict=True)
        ],
    }


async def farm_tasks(farm_id: int, title_key: str) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.title_key == title_key)
                    .order_by(Task.id)
                )
            ).scalars()
        )


async def farm_checks(farm_id: int) -> list[TickCheck]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(TickCheck).where(TickCheck.farm_id == farm_id).order_by(TickCheck.id)
                )
            ).scalars()
        )


async def check_goats(check_id: int) -> list[TickCheckGoat]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(TickCheckGoat)
                    .where(TickCheckGoat.check_id == check_id)
                    .order_by(TickCheckGoat.position)
                )
            ).scalars()
        )


async def recheck(
    client: httpx.AsyncClient,
    headers: Headers,
    check_id: int,
    goats_counts: Sequence[tuple[int, int | None]],
    *,
    counted_on: date | None = None,
    expect: int | None = 200,
    **body: object,
) -> httpx.Response:
    payload: dict[str, object] = {
        "goats": [{"animal_id": animal_id, "ticks": ticks} for animal_id, ticks in goats_counts],
        **body,
    }
    if counted_on is not None:
        payload["counted_on"] = counted_on.isoformat()
    resp = await client.post(
        f"/api/health/tick-checks/{check_id}/recheck",
        json=payload,
        headers={**headers, "Idempotency-Key": f"t-{uuid4()}"},
    )
    if expect is not None:
        assert resp.status_code == expect, resp.text
    return resp


async def pregnant(animal_id: int, farm_id: int, served: date) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            BreedingRecord(
                farm_id=farm_id,
                doe_id=animal_id,
                service_origin="EXTERNAL",
                service_date_estimated=True,
                method="NATURAL",
                breeding_date=served,
                outcome="CONFIRMED_PREGNANT",
                pregnant=True,
                ultrasound_done=True,
                ultrasound_result_date=today(),
                expected_kidding_date=served + timedelta(days=150),
            )
        )
        await db.commit()


def patch_bakrid(monkeypatch: pytest.MonkeyPatch, festival: date) -> None:
    monkeypatch.setattr(
        "app.simulation.market.BAKRID_DATES_BY_YEAR",
        {festival.year: ((festival.month, festival.day),)},
    )


async def qurbani_male(
    client: httpx.AsyncClient, headers: Headers, tag: str, festival: date, **extra: Any
) -> int:
    made = await make_goat(
        client,
        headers,
        tag,
        sex="M",
        age_days=None,
        date_of_birth=(festival - timedelta(days=420)).isoformat(),
        **extra,
    )
    animal_id: int = made["id"]
    return animal_id


async def counted_pen(
    client: httpx.AsyncClient,
    headers: Headers,
    prefix: str,
    *,
    treated: date,
    counts: tuple[int, ...] = (10, 8, 6, 9, 7),
    product_name: str = CYPERMETHRIN,
    product_ids: list[int] | None = None,
    bucket: str = "FOUNDATION",
    sex: str = "F",
    extra_goats: int = 0,
    acks: list[JsonObject] | None = None,
) -> tuple[list[int], JsonObject]:
    """A pen of len(counts) + extra_goats goats treated on ``treated`` with a
    COUNTED tick check over the first len(counts) goats: (ids, the first row).
    A typed product name holds the typed-name floor (28 days); pass the
    registered product's ``product_ids`` for its own hold."""
    ids = await goats(client, headers, prefix, len(counts) + extra_goats, bucket=bucket, sex=sex)
    medicine: dict[str, object] = (
        {"product_ids": product_ids} if product_ids is not None else {"product_name": product_name}
    )
    if acks:
        medicine["medicine_cautions_acknowledged"] = acks
    resp = await post_pen(
        client,
        headers,
        ids,
        {
            "type": "TREATMENT",
            "date": treated,
            "route": "TOPICAL",
            "tick_check": counted(ids[: len(counts)], list(counts)),
            **medicine,
        },
        bucket=bucket,
    )
    rows: list[JsonObject] = resp.json()
    return ids, rows[0]


async def cypermethrin_product(client: httpx.AsyncClient, headers: Headers) -> int:
    """A registered cypermethrin pour-on: the goat table's 3-day hold."""
    from .medicine_register_helpers import register_product

    product = await register_product(
        client,
        headers,
        "Cypermethrin 10% pour-on",
        route="TOPICAL",
        composition="Cypermethrin 10% w/v",
        ingredients=[("cypermethrin", 100)],
    )
    product_id: int = product["id"]
    return product_id


async def recorded_failure(
    farm_id: int,
    animal_id: int,
    *,
    substances: list[str],
    classes: list[str],
    treated: date,
) -> int:
    """A live FAILED tick check of a pen treated on ``treated``, written
    directly (its record, its one marked goat and its result), for tests that
    need the farm's tick drug moved on a frozen calendar."""
    from app.models import HealthEvent, TickCheck

    async with get_sessionmaker()() as db:
        event_row = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            type="TREATMENT",
            date=treated,
            substances=substances,
            product_name=" + ".join(substances),
        )
        db.add(event_row)
        await db.flush()
        event_row.entry_id = event_row.id
        check = TickCheck(
            farm_id=farm_id,
            entry_id=event_row.id,
            bucket="FOUNDATION",
            treated_on=treated,
            substances=substances,
            classes=classes,
            answer="COUNTED",
            recheck_from=treated + timedelta(days=5),
            recheck_to=treated + timedelta(days=7),
            result="FAILED",
            efficacy_percent=50,
            counted_on=treated + timedelta(days=6),
            application_ok=True,
            rechecked_at=datetime(treated.year, treated.month, treated.day),
        )
        db.add(check)
        await db.flush()
        db.add(
            TickCheckGoat(
                check_id=check.id,
                position=1,
                farm_id=farm_id,
                animal_id=animal_id,
                health_event_id=event_row.id,
                ticks_before=40,
                ticks_after=20,
            )
        )
        await db.commit()
        check_id: int = check.id
    return check_id


async def board(client: httpx.AsyncClient, headers: Headers) -> list[JsonObject]:
    """Every duty GET /api/tasks returns, across its tabs."""
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    rows: list[JsonObject] = [
        row
        for tab in ("today", "overdue", "upcoming", "awaiting", "completed")
        for row in body[tab]
    ]
    return rows
