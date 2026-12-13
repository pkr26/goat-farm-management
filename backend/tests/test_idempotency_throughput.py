"""platform-01 (x-performance-G1): the replay store is not a weekly quota.

Every keyed save leaves an idempotency record that stays replayable for seven
days. The old guard counted every live record an account held on a farm and
refused the next save with 409 STANDING_QUOTA_CONFLICT past 1,000 of them, so
one monthly weighing round of a 1,000-goat herd (one keyed POST per weight)
blocked every further save by that account for up to a week. The records are
now only a replay cache: a fresh claim is refused only past
GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW claims in the last
GOATFARM_IDEMPOTENCY_CLAIM_RATE_WINDOW_SECONDS (2,000 an hour), or past the
GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR table-size backstop (50,000).
Both answer 429 RATE_LIMITED with Retry-After (the seconds until enough
claims or records age out, clamped to 30-3600) and the reason TOO_MANY_SAVES
with the wait in whole minutes. Replays of committed saves stay exempt.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Any

import httpx
import pytest
from fastapi import HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import func, insert, select, text, update

from app import metrics
from app.core.config import get_settings
from app.db import get_sessionmaker
from app.models import Animal, Farm, IdempotencyRecord, Transaction, WeightRecord
from app.models.idempotency import CREATE_FARM_IDEMPOTENCY_OPERATION
from app.services import idempotency
from app.utils import today, utcnow

from .conftest import create_farm, owner_with_farm, register

RETENTION = timedelta(hours=168)
# The wire value (app.schemas.common.TOO_MANY_SAVES_REASON): clients branch on it.
TOO_MANY_SAVES_REASON = "TOO_MANY_SAVES"
SEED_OPERATION = "platform01.seed"


class Probe(BaseModel):
    value: int


async def _owner_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm.owner_id


def _record(
    *,
    farm_id: int | None,
    actor_id: int,
    created_at: datetime,
    expires_at: datetime,
    index: int,
    operation: str = SEED_OPERATION,
) -> dict[str, Any]:
    return {
        "farm_id": farm_id,
        "actor_id": actor_id,
        "operation": operation,
        "key_digest": sha256(f"{operation}:{farm_id}:{actor_id}:{index}".encode()).hexdigest(),
        "request_hash": "0" * 64,
        "response_status": 201,
        "response_body": {"seeded": index},
        "created_at": created_at,
        "completed_at": created_at,
        "expires_at": expires_at,
    }


async def _seed(rows: list[dict[str, Any]]) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(insert(IdempotencyRecord), rows)
        await db.commit()


async def _seed_claims(
    *,
    farm_id: int | None,
    actor_id: int,
    ages: list[timedelta],
    expires_in: timedelta | None = None,
    first_index: int = 0,
    operation: str = SEED_OPERATION,
) -> None:
    """Committed claims made ``age`` ago, live for ``expires_in`` from now
    (default: the full seven-day retention from their claim time)."""
    now = utcnow()
    await _seed(
        [
            _record(
                farm_id=farm_id,
                actor_id=actor_id,
                created_at=now - age,
                expires_at=(now + expires_in) if expires_in is not None else now - age + RETENTION,
                index=first_index + index,
                operation=operation,
            )
            for index, age in enumerate(ages)
        ]
    )


async def _animal(client: httpx.AsyncClient, headers: dict[str, str], tag: str) -> int:
    response = await client.post(
        "/api/animals",
        headers=headers,
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "BORN",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "Existing herd entered before go-live",
        },
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def _expense(amount: float) -> dict[str, object]:
    return {"type": "EXPENSE", "category": "OTHER", "date": today().isoformat(), "amount": amount}


def _assert_throttled(response: httpx.Response) -> int:
    """The 429 shape every throttled fresh save carries; returns Retry-After."""
    assert response.status_code == 429, response.text
    body = response.json()
    assert body["code"] == "RATE_LIMITED"
    assert body["reason"] == TOO_MANY_SAVES_REASON
    retry_after = response.headers["Retry-After"]
    assert retry_after.isdigit(), retry_after
    seconds = int(retry_after)
    assert 30 <= seconds <= 3600
    assert body["params"] == {"minutes": math.ceil(seconds / 60)}
    # The old answer told the user to clear items that do not exist.
    assert "STANDING_QUOTA" not in response.text
    return seconds


def _samples() -> dict[tuple[str, str], float]:
    from .test_metrics import _samples as parse

    return parse(metrics.render())


def _throttle_count(limit: str) -> float:
    return _samples().get(
        ("goatfarm_idempotency_throttle_rejections_total", f'limit="{limit}"'), 0.0
    )


async def _service_claim(
    *,
    farm_id: int | None,
    actor_id: int,
    key: str,
    operation: str = "platform01.probe",
    mutate: Callable[[], Awaitable[Probe]] | None = None,
) -> tuple[Probe | None, HTTPException | None, Response]:
    async def default_mutate() -> Probe:
        return Probe(value=1)

    response = Response()
    async with get_sessionmaker()() as db:
        try:
            output = await idempotency.execute_idempotent(
                db,
                http_response=response,
                key=key,
                farm_id=farm_id,
                actor_id=actor_id,
                operation=operation,
                payload=Probe(value=1),
                path_identity={},
                success_status=201,
                response_type=Probe,
                mutate=mutate or default_mutate,
            )
        except HTTPException as exc:
            return None, exc, response
    return output, None, response


# ---------------------------------------------------------------------------
# The finding: a week of ordinary saves must never block the next one
# ---------------------------------------------------------------------------


async def test_a_week_of_saves_with_default_settings_never_blocks_the_next_weight(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="throughput-week@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    doe = await _animal(client, owner, "WEEK-DOE")
    # 2,500 committed saves made 2 to 6 days ago, every one still inside its
    # seven-day replay retention (the old guard refused past 1,000).
    span = timedelta(days=4)
    await _seed_claims(
        farm_id=farm_id,
        actor_id=actor_id,
        ages=[timedelta(days=2) + span * index / 2500 for index in range(2500)],
    )
    weighed = await client.post(
        f"/api/animals/{doe}/weight",
        json={"weight_kg": 31.5},
        headers={**owner, "Idempotency-Key": "week-weight-1"},
    )
    assert weighed.status_code == 201, weighed.text
    expense = await client.post(
        "/api/finance/new",
        json=_expense(250.0),
        headers={**owner, "Idempotency-Key": "week-expense-1"},
    )
    assert expense.status_code == 201, expense.text
    # ... with the shipped defaults, not a test override.
    settings = get_settings()
    assert settings.idempotency_max_open_records_per_actor == 50_000
    assert settings.idempotency_max_claims_per_actor_per_window == 2_000


async def test_a_1000_goat_weighing_round_saves_every_weight(client: httpx.AsyncClient) -> None:
    """The finding's probe: one purchase of 1,000 goats, then one keyed weight
    each by the same account. The old guard answered the 1,000th weight, and
    every later save by that account, with 409."""
    owner = await owner_with_farm(client, email="throughput-round@farm.in")
    bought = await client.post(
        "/api/purchases/new",
        json={"date": today().isoformat(), "count": 1000, "sex": "F", "avg_weight_kg": 22.0},
        headers=owner,
    )
    assert bought.status_code == 201, bought.text
    async with get_sessionmaker()() as db:
        ids = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.farm_id == int(owner["X-Farm-Id"]))
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    assert len(ids) == 1000

    refused: list[tuple[int, int]] = []
    for number, animal_id in enumerate(ids, start=1):
        weighed = await client.post(
            f"/api/animals/{animal_id}/weight",
            json={"weight_kg": 23.0},
            headers={**owner, "Idempotency-Key": f"round-{animal_id}"},
        )
        if weighed.status_code != 201:
            refused.append((number, weighed.status_code))
    assert refused == []

    # And the account keeps saving everything else.
    expense = await client.post(
        "/api/finance/new",
        json=_expense(1200.0),
        headers={**owner, "Idempotency-Key": "round-expense"},
    )
    assert expense.status_code == 201, expense.text
    duty = await client.post(
        "/api/tasks",
        json={"title": "Check the weigh scale", "due_date": today().isoformat()},
        headers={**owner, "Idempotency-Key": "round-duty"},
    )
    assert duty.status_code == 201, duty.text
    async with get_sessionmaker()() as db:
        weights = await db.scalar(
            select(func.count()).select_from(WeightRecord).where(WeightRecord.animal_id.in_(ids))
        )
    # 1,000 arrival weights from the purchase plus the round's 1,000.
    assert weights == 2000


# ---------------------------------------------------------------------------
# The hourly claim-rate guard
# ---------------------------------------------------------------------------


async def test_hourly_cap_answers_429_with_retry_after_and_replays_stay_exempt(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "idempotency_max_claims_per_actor_per_window", 3)
    owner = await owner_with_farm(client, email="throughput-cap@farm.in")
    before = _throttle_count("rate")

    for index in range(3):
        saved = await client.post(
            "/api/finance/new",
            json=_expense(10.0 + index),
            headers={**owner, "Idempotency-Key": f"cap-{index}"},
        )
        assert saved.status_code == 201, saved.text

    fourth = await client.post(
        "/api/finance/new",
        json=_expense(99.0),
        headers={**owner, "Idempotency-Key": "cap-3"},
    )
    seconds = _assert_throttled(fourth)
    # The window's oldest claim was made seconds ago: it ages out in ~an hour.
    assert seconds >= 3500
    assert "3 protected saves" in fourth.json()["detail"]
    assert _throttle_count("rate") == before + 1

    # Nothing ran and nothing was claimed for the refused save.
    async with get_sessionmaker()() as db:
        amounts = sorted(
            float(amount) for amount in (await db.execute(select(Transaction.amount))).scalars()
        )
        claims = await db.scalar(
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(IdempotencyRecord.farm_id == int(owner["X-Farm-Id"]))
        )
    assert amounts == [10.0, 11.0, 12.0]
    assert claims == 3

    # A same-key replay of a committed save still answers at the cap.
    replay = await client.post(
        "/api/finance/new",
        json=_expense(10.0),
        headers={**owner, "Idempotency-Key": "cap-0"},
    )
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"

    # Once the window's claims age out, the refused key saves exactly once.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(IdempotencyRecord).values(
                created_at=IdempotencyRecord.created_at - timedelta(hours=2)
            )
        )
        await db.commit()
    retried = await client.post(
        "/api/finance/new",
        json=_expense(99.0),
        headers={**owner, "Idempotency-Key": "cap-3"},
    )
    assert retried.status_code == 201, retried.text
    assert retried.headers.get("Idempotency-Replayed") is None
    again = await client.post(
        "/api/finance/new",
        json=_expense(99.0),
        headers={**owner, "Idempotency-Key": "cap-3"},
    )
    assert again.status_code == 201, again.text
    assert again.headers.get("Idempotency-Replayed") == "true"
    async with get_sessionmaker()() as db:
        saved_99 = await db.scalar(
            select(func.count()).select_from(Transaction).where(Transaction.amount == 99)
        )
    assert saved_99 == 1


async def test_a_throttled_weight_is_not_recorded(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "idempotency_max_claims_per_actor_per_window", 2)
    owner = await owner_with_farm(client, email="throughput-weight@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    doe = await _animal(client, owner, "CAP-DOE")
    await _seed_claims(
        farm_id=farm_id, actor_id=actor_id, ages=[timedelta(minutes=5), timedelta(minutes=4)]
    )
    refused = await client.post(
        f"/api/animals/{doe}/weight",
        json={"weight_kg": 30.0},
        headers={**owner, "Idempotency-Key": "cap-weight"},
    )
    _assert_throttled(refused)
    async with get_sessionmaker()() as db:
        weights = await db.scalar(
            select(func.count()).select_from(WeightRecord).where(WeightRecord.animal_id == doe)
        )
        weight_claims = await db.scalar(
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(IdempotencyRecord.operation == "animals.weight.create")
        )
    assert weights == 0
    assert weight_claims == 0


async def test_retry_after_is_when_the_capped_claim_leaves_the_hour(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "idempotency_max_claims_per_actor_per_window", 3)
    owner = await owner_with_farm(client, email="throughput-anchor@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    # Claims 50, 40 and 30 minutes ago fill the hour. A fourth may save once
    # the 50-minute-old claim leaves the window: in 10 minutes.
    await _seed_claims(
        farm_id=farm_id,
        actor_id=actor_id,
        ages=[timedelta(minutes=50), timedelta(minutes=40), timedelta(minutes=30)],
    )
    output, refused, _response = await _service_claim(
        farm_id=farm_id, actor_id=actor_id, key="anchor-1"
    )
    assert output is None and refused is not None
    assert refused.status_code == 429
    assert refused.headers is not None
    seconds = int(refused.headers["Retry-After"])
    # Ten minutes, less the moments this test has taken since seeding.
    assert 540 < seconds <= 600
    assert getattr(refused, "reason", None) == TOO_MANY_SAVES_REASON
    assert getattr(refused, "params", None) == {"minutes": 10}

    # Older claims beyond the cap do not move the answer: the fourth-newest
    # claim (two hours old) is outside the window.
    await _seed_claims(
        farm_id=farm_id, actor_id=actor_id, ages=[timedelta(hours=2)], first_index=10
    )
    _, again, _ = await _service_claim(farm_id=farm_id, actor_id=actor_id, key="anchor-2")
    assert again is not None and again.headers is not None
    assert 540 < int(again.headers["Retry-After"]) <= 600


async def test_retry_after_never_drops_below_thirty_seconds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "idempotency_max_claims_per_actor_per_window", 1)
    owner = await owner_with_farm(client, email="throughput-floor@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    # The only claim in the hour leaves it in about twenty seconds.
    await _seed_claims(farm_id=farm_id, actor_id=actor_id, ages=[timedelta(seconds=3580)])
    _, refused, _ = await _service_claim(farm_id=farm_id, actor_id=actor_id, key="floor")
    assert refused is not None and refused.headers is not None
    assert refused.status_code == 429
    assert refused.headers["Retry-After"] == "30"
    assert getattr(refused, "params", None) == {"minutes": 1}


async def test_claims_older_than_the_window_do_not_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "idempotency_max_claims_per_actor_per_window", 3)
    owner = await owner_with_farm(client, email="throughput-old@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    # Twenty live claims, all made more than an hour ago.
    await _seed_claims(
        farm_id=farm_id,
        actor_id=actor_id,
        ages=[timedelta(minutes=61 + index) for index in range(20)],
    )
    saved = await client.post(
        "/api/finance/new",
        json=_expense(5.0),
        headers={**owner, "Idempotency-Key": "old-claims"},
    )
    assert saved.status_code == 201, saved.text


# ---------------------------------------------------------------------------
# The table-size backstop
# ---------------------------------------------------------------------------


async def test_backstop_answers_429_from_the_soonest_expiring_live_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "idempotency_max_open_records_per_actor", 5)
    monkeypatch.setattr(settings, "idempotency_max_claims_per_actor_per_window", 5)
    owner = await owner_with_farm(client, email="throughput-backstop@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    other_farm = await create_farm(client, {"Authorization": owner["Authorization"]}, "Second")
    other_farm_id = int(other_farm["X-Farm-Id"])
    colleague = await register(client, "throughput-colleague@farm.in")
    colleague_id = int((await client.get("/api/auth/me", headers=colleague)).json()["id"])

    # Five live records, all older than the hour: four expire in three days,
    # one in twenty minutes. Expired rows awaiting the purge never count.
    await _seed_claims(
        farm_id=farm_id,
        actor_id=actor_id,
        ages=[timedelta(days=2)] * 4,
        expires_in=timedelta(days=3),
    )
    await _seed_claims(
        farm_id=farm_id,
        actor_id=actor_id,
        ages=[timedelta(days=6)],
        expires_in=timedelta(minutes=20),
        first_index=4,
    )
    await _seed_claims(
        farm_id=farm_id,
        actor_id=actor_id,
        ages=[timedelta(days=8)] * 10,
        expires_in=-timedelta(hours=1),
        first_index=100,
    )
    before = _throttle_count("backstop")

    refused = await client.post(
        "/api/finance/new",
        json=_expense(42.0),
        headers={**owner, "Idempotency-Key": "backstop-1"},
    )
    seconds = _assert_throttled(refused)
    # Twenty minutes, less the moments this test has taken since seeding.
    assert 1140 < seconds <= 1200
    assert refused.json()["params"] == {"minutes": 20}
    assert _throttle_count("backstop") == before + 1

    # The same account on another farm, and another account on this farm,
    # are unaffected.
    elsewhere = await client.post(
        "/api/finance/new",
        json=_expense(42.0),
        headers={**other_farm, "Idempotency-Key": "backstop-elsewhere"},
    )
    assert elsewhere.status_code == 201, elsewhere.text
    assert other_farm_id != farm_id
    output, error, _ = await _service_claim(
        farm_id=farm_id, actor_id=colleague_id, key="backstop-colleague"
    )
    assert error is None and output == Probe(value=1)


async def test_backstop_waits_up_to_an_hour_for_a_record_kept_for_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "idempotency_max_open_records_per_actor", 2)
    monkeypatch.setattr(settings, "idempotency_max_claims_per_actor_per_window", 2)
    owner = await owner_with_farm(client, email="throughput-ceiling@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    await _seed_claims(farm_id=farm_id, actor_id=actor_id, ages=[timedelta(days=1)] * 2)
    _, refused, _ = await _service_claim(farm_id=farm_id, actor_id=actor_id, key="ceiling")
    assert refused is not None and refused.headers is not None
    assert refused.status_code == 429
    assert refused.headers["Retry-After"] == "3600"
    assert getattr(refused, "params", None) == {"minutes": 60}


# ---------------------------------------------------------------------------
# Scope: account x farm, and the farm-less farm creation
# ---------------------------------------------------------------------------


async def test_farm_creation_counts_only_the_accounts_farm_creations(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "idempotency_max_claims_per_actor_per_window", 2)
    owner = await owner_with_farm(client, email="throughput-farms@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    bearer = {"Authorization": owner["Authorization"]}

    # Recent saves on a farm do not count against creating a farm.
    await _seed_claims(
        farm_id=farm_id, actor_id=actor_id, ages=[timedelta(minutes=1)] * 5, first_index=0
    )
    created = await client.post(
        "/api/auth/farms",
        json={"name": "Second Farm"},
        headers={**bearer, "Idempotency-Key": "farm-a"},
    )
    assert created.status_code == 201, created.text

    # Two farm creations in the hour (the owner_with_farm one and this one)
    # fill the cap for the account's farm-less scope.
    refused = await client.post(
        "/api/auth/farms",
        json={"name": "Third Farm"},
        headers={**bearer, "Idempotency-Key": "farm-b"},
    )
    _assert_throttled(refused)

    # The account's saves on its farm are a separate scope.
    monkeypatch.setattr(get_settings(), "idempotency_max_claims_per_actor_per_window", 6)
    saved = await client.post(
        "/api/finance/new",
        json=_expense(7.0),
        headers={**owner, "Idempotency-Key": "farm-scope-save"},
    )
    assert saved.status_code == 201, saved.text
    async with get_sessionmaker()() as db:
        farm_creations = await db.scalar(
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(
                IdempotencyRecord.actor_id == actor_id,
                IdempotencyRecord.farm_id.is_(None),
                IdempotencyRecord.operation == CREATE_FARM_IDEMPOTENCY_OPERATION,
            )
        )
    assert farm_creations == 2


# ---------------------------------------------------------------------------
# The bounded, index-backed claim-limit query
# ---------------------------------------------------------------------------


async def test_claim_limits_are_read_through_the_actor_claim_index(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="throughput-plan@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor_id = await _owner_id(farm_id)
    await _seed_claims(
        farm_id=farm_id,
        actor_id=actor_id,
        ages=[timedelta(minutes=index) for index in range(200)],
    )
    statement = idempotency.claim_limit_statement(
        farm_id=farm_id, actor_id=actor_id, checked_at=utcnow(), settings=get_settings()
    )
    async with get_sessionmaker()() as db:
        await db.execute(text("ANALYZE idempotency_records"))
        # A tiny test table makes any plan cheap; switch off the plans that
        # do not walk an index in order, so the plan shows which index can
        # serve each half without a sort.
        for plan_type in ("seqscan", "bitmapscan", "sort"):
            await db.execute(text(f"SET LOCAL enable_{plan_type} = off"))
        compiled = statement.compile(
            dialect=db.get_bind().dialect, compile_kwargs={"literal_binds": True}
        )
        plan = (await db.execute(text(f"EXPLAIN (FORMAT JSON) {compiled}"))).scalar_one()
    rendered = str(plan)
    # Both bounded scans (the hour's claims and the newest records) walk the
    # (farm_id, actor_id, created_at) index backwards, stop at their limit
    # and never sort; neither touches the farm-wide expiry or actor indexes.
    assert rendered.count("ix_idempotency_records_actor_created") == 2, rendered
    assert rendered.count("'Scan Direction': 'Backward'") == 2, rendered
    assert rendered.count("'Node Type': 'Limit'") == 2, rendered
    assert "'Sort'" not in rendered, rendered
    assert "ix_idempotency_records_expires_at" not in rendered, rendered
    assert "ix_idempotency_records_actor_id" not in rendered, rendered
