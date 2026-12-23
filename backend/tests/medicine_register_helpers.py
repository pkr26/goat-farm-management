"""Shared fixtures for the medicine-register tests."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent
from app.utils import today

Headers = dict[str, str]
JsonObject = dict[str, Any]


def iso(day: date) -> str:
    return day.isoformat()


def days_ago(days: int) -> date:
    return today() - timedelta(days=days)


async def make_goat(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    sex: str = "F",
    bucket: str | None = None,
    age_days: int | None = 400,
    weight_kg: float | None = None,
    weight_date: date | None = None,
    **extra: object,
) -> JsonObject:
    """A herd goat (an existing-herd import, no purchase batch)."""
    body: dict[str, object] = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        "historical_import_reason": "Existing-herd test fixture",
        "current_bucket": bucket or ("MALE_KIDS" if sex == "M" else "FOUNDATION"),
    }
    if age_days is not None:
        body["date_of_birth"] = iso(today() - timedelta(days=age_days))
    if weight_kg is not None:
        body["weight_kg"] = weight_kg
        body["weight_date"] = iso(weight_date or today())
    body.update(extra)
    resp = await client.post(
        "/api/animals", json=body, headers={**headers, "Idempotency-Key": f"t-{uuid4()}"}
    )
    assert resp.status_code == 201, resp.text
    out: JsonObject = resp.json()
    return out


async def weigh(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, kg: float, on: date
) -> None:
    resp = await client.post(
        f"/api/animals/{animal_id}/weight",
        json={"weight_kg": kg, "date": iso(on)},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


async def register_product(
    client: httpx.AsyncClient,
    headers: Headers,
    name: str,
    *,
    kind: str = "MEDICINE",
    route: str | None = "ORAL",
    composition: str | None = None,
    ingredients: list[tuple[str, float | None]] | None = None,
    goat: int | None = None,
    longest: int | None = None,
    programmes: list[str] | None = None,
    nil: bool = False,
    expect: int = 201,
) -> JsonObject:
    body: dict[str, object] = {"name": name, "kind": kind}
    if route is not None:
        body["route"] = route
    if kind == "MEDICINE":
        body["composition"] = composition or name
    elif composition is not None:
        body["composition"] = composition
    if ingredients:
        body["ingredients"] = [
            {"substance": code, **({"mg_per_ml": mg} if mg is not None else {})}
            for code, mg in ingredients
        ]
    if goat is not None:
        body["label_goat_meat_days"] = goat
    if longest is not None:
        body["label_longest_meat_days"] = longest
    if programmes:
        body["programmes"] = programmes
    if nil:
        body["label_goat_nil_confirmed"] = True
    resp = await client.post("/api/health/medicines", json=body, headers=headers)
    assert resp.status_code == expect, resp.text
    out: JsonObject = resp.json()
    return out


async def record(
    client: httpx.AsyncClient, headers: Headers, expect: int | None = 201, **body: object
) -> httpx.Response:
    payload: dict[str, object] = {"scope": "animal"}
    payload.update(body)
    for key, value in list(payload.items()):
        if isinstance(value, date):
            payload[key] = iso(value)
    resp = await client.post("/api/health/events", json=payload, headers=headers)
    if expect is not None:
        assert resp.status_code == expect, resp.text
    return resp


async def stored(animal_id: int) -> list[HealthEvent]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthEvent)
                    .where(HealthEvent.animal_id == animal_id)
                    .order_by(HealthEvent.id)
                )
            ).scalars()
        )


async def set_bucket(animal_id: int, bucket: str) -> None:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        animal.current_bucket = bucket
        await db.commit()


async def sell(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, on: date, **extra: object
) -> httpx.Response:
    body: dict[str, object] = {"new_status": "SOLD", "date": iso(on), "sale_price": 5000}
    body.update(extra)
    return await client.post(f"/api/animals/{animal_id}/status", json=body, headers=headers)


def reason(resp: httpx.Response) -> str | None:
    body = resp.json()
    value = body.get("reason") if isinstance(body, dict) else None
    return value if isinstance(value, str) else None
