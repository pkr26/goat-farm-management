"""platform-01, independent tests: the replay store stops being a weekly quota.

The finding (x-performance-G1): every keyed save left a replay record kept for
seven days, and past 1,000 live records an account's next save on that farm
was refused with 409 STANDING_QUOTA_CONFLICT for up to a week. The fix keeps
the seven-day replay retention and refuses a FRESH claim (never a replay) only
past GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW claims in the window,
or past the GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR live-record
backstop, with 429 RATE_LIMITED, reason TOO_MANY_SAVES, params.minutes and a
Retry-After clamped to 30-3600 s.

These tests aim at what the implementer's suite leaves open:

* exact boundaries on a pinned clock: the claim being made counts (strict
  ``>``), a claim made exactly one window ago has left it, a record expiring
  exactly now is no longer live, and Retry-After is exactly enough (the claim
  passes at that second and not one second before), rounds up to whole
  minutes, never grows when the refused client asks again, and takes the
  longer wait when both limits are past;
* the tablet's own path end to end: a PIN worker after a busy week still
  completes duties; a throttled completion leaves the duty PENDING and the
  same key completes it exactly once after the wait; the owner's limit never
  touches the worker's, and the other way round;
* every kind of keyed save shares one hourly cap; a replay answers at both
  limits and is not counted; a reused key with a different body is still the
  409 key conflict, not a 429;
* registering an existing herd animal by animal (a create and a first weight
  each) passes the old 1,000-record mark with the shipped defaults;
* concurrent fresh claims at the cap answer saved or 429, never an error;
* the farm-less farm-creation scope has its own backstop;
* the browser can read Retry-After (CORS) and the production edge passes the
  backend's 429 through untouched, including under /api/auth;
* the index revision round-trips over realistic rows without touching them
  or any other index, and the limits read through the rebuilt index.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import asyncpg
import httpx
import pytest
from fastapi import HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import func, insert, select, update

from app import metrics
from app.core.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.models import (
    Farm,
    FarmMembership,
    IdempotencyRecord,
    Task,
    Transaction,
    WeightRecord,
)
from app.models.idempotency import CREATE_FARM_IDEMPOTENCY_OPERATION
from app.schemas.common import ReasonedHTTPException
from app.services import idempotency
from app.utils import today, utcnow

from .conftest import BACKEND_DIR, TEST_DIRECT_URL, create_farm, owner_with_farm, register
from .test_metrics import _samples
from .test_ops_03_independent import PRODUCTION_TEMPLATE, _installed_nginx, _send, _started_edge

RETENTION = timedelta(hours=168)
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
# A pinned "now" for the service-level boundary cases.
T0 = datetime(2026, 12, 12, 6, 0, 0)
SEED_OPERATION = "p01i.seed"
PROBE_OPERATION = "p01i.probe"
TASK_COMPLETE_OPERATION = "POST /api/tasks/{task_id}/complete"
PIN = "4321"


class Probe(BaseModel):
    value: int


@dataclass
class Clock:
    """The idempotency service's clock, pinned and moved by hand."""

    now: datetime

    def __call__(self) -> datetime:
        return self.now


@dataclass(frozen=True)
class Outcome:
    output: Probe | None
    error: HTTPException | None
    response: Response


@dataclass(frozen=True)
class Refusal:
    retry_after: int
    minutes: int
    detail: str


def _pin(monkeypatch: pytest.MonkeyPatch, at: datetime = T0) -> Clock:
    clock = Clock(at)
    monkeypatch.setattr(idempotency, "utcnow", clock)
    return clock


def _limits(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cap: int | None = None,
    backstop: int | None = None,
    window: int | None = None,
) -> None:
    settings = get_settings()
    if cap is not None:
        monkeypatch.setattr(settings, "idempotency_max_claims_per_actor_per_window", cap)
    if backstop is not None:
        monkeypatch.setattr(settings, "idempotency_max_open_records_per_actor", backstop)
    if window is not None:
        monkeypatch.setattr(settings, "idempotency_claim_rate_window_seconds", window)


async def _owner_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm.owner_id


async def _owner_farms(
    client: httpx.AsyncClient, email: str, count: int
) -> tuple[dict[str, str], int, list[int]]:
    """One owner with ``count`` farms: separate claim scopes for one account."""
    owner = await owner_with_farm(client, email=email)
    farm_ids = [int(owner["X-Farm-Id"])]
    bearer = {"Authorization": owner["Authorization"]}
    for number in range(1, count):
        extra = await create_farm(client, bearer, f"Extra Farm {number}")
        farm_ids.append(int(extra["X-Farm-Id"]))
    return owner, await _owner_id(farm_ids[0]), farm_ids


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return int(me.json()["id"])


async def _seed(
    farm_id: int | None,
    actor_id: int,
    rows: list[tuple[datetime, datetime]],
    *,
    tag: str,
    operation: str = SEED_OPERATION,
) -> None:
    """Committed replay records: (created_at, expires_at) each."""
    async with get_sessionmaker()() as db:
        await db.execute(
            insert(IdempotencyRecord),
            [
                {
                    "farm_id": farm_id,
                    "actor_id": actor_id,
                    "operation": operation,
                    "key_digest": sha256(f"{tag}:{index}".encode()).hexdigest(),
                    "request_hash": "0" * 64,
                    "response_status": 201,
                    "response_body": {"seeded": index},
                    "created_at": created,
                    "completed_at": created,
                    "expires_at": expires,
                }
                for index, (created, expires) in enumerate(rows)
            ],
        )
        await db.commit()


def _kept(created: datetime) -> tuple[datetime, datetime]:
    """A claim made at ``created`` and kept for the full retention."""
    return created, created + RETENTION


async def _claim(
    *,
    farm_id: int | None,
    actor_id: int,
    key: str,
    operation: str = PROBE_OPERATION,
    ran: list[str] | None = None,
) -> Outcome:
    """One keyed save straight through execute_idempotent."""

    async def mutate() -> Probe:
        if ran is not None:
            ran.append(key)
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
                mutate=mutate,
            )
        except HTTPException as exc:
            return Outcome(None, exc, response)
    return Outcome(output, None, response)


def _refused(outcome: Outcome) -> Refusal:
    """The 429 every throttled fresh claim carries."""
    error = outcome.error
    assert outcome.output is None
    assert isinstance(error, ReasonedHTTPException), error
    assert error.status_code == 429
    assert error.reason == "TOO_MANY_SAVES"
    assert error.headers is not None
    retry_after = error.headers["Retry-After"]
    assert retry_after.isdigit(), retry_after
    seconds = int(retry_after)
    assert 30 <= seconds <= 3600
    assert error.params == {"minutes": math.ceil(seconds / 60)}
    return Refusal(seconds, math.ceil(seconds / 60), str(error.detail))


def _http_refused(response: httpx.Response) -> Refusal:
    assert response.status_code == 429, response.text
    body = response.json()
    assert body["code"] == "RATE_LIMITED"
    assert body["reason"] == "TOO_MANY_SAVES"
    seconds = int(response.headers["Retry-After"])
    assert 30 <= seconds <= 3600
    assert body["params"] == {"minutes": math.ceil(seconds / 60)}
    return Refusal(seconds, body["params"]["minutes"], body["detail"])


async def _records(farm_id: int | None, actor_id: int, *, operation: str | None = None) -> int:
    async with get_sessionmaker()() as db:
        statement = (
            select(func.count())
            .select_from(IdempotencyRecord)
            .where(
                IdempotencyRecord.actor_id == actor_id,
                (
                    IdempotencyRecord.farm_id == farm_id
                    if farm_id is not None
                    else IdempotencyRecord.farm_id.is_(None)
                ),
            )
        )
        if operation is not None:
            statement = statement.where(IdempotencyRecord.operation == operation)
        return int((await db.execute(statement)).scalar_one())


def _throttle_total() -> float:
    samples = _samples(metrics.render())
    return sum(
        samples.get(("goatfarm_idempotency_throttle_rejections_total", f'limit="{limit}"'), 0.0)
        for limit in ("rate", "backstop")
    )


async def _animal(client: httpx.AsyncClient, headers: dict[str, str], tag: str) -> int:
    """A keyless existing-herd entry (no replay record)."""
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


async def _pin_worker(
    client: httpx.AsyncClient, owner: dict[str, str], email: str
) -> tuple[dict[str, str], int]:
    """A PIN-only tablet worker who may complete duties: (headers, user id)."""
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Tablet {email}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={"name": "Ramesh", "email": email, "role_id": role.json()["id"], "pin": PIN},
        headers={**owner, "Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    membership_id = int(created.json()["id"])
    farm_id = int(owner["X-Farm-Id"])
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": PIN},
    )
    assert login.status_code == 200, login.text
    async with get_sessionmaker()() as db:
        user_id = (
            await db.execute(
                select(FarmMembership.user_id).where(FarmMembership.id == membership_id)
            )
        ).scalar_one()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}", "X-Farm-Id": str(farm_id)}
    return headers, int(user_id)


async def _duty(
    client: httpx.AsyncClient, owner: dict[str, str], worker_id: int, title: str
) -> int:
    created = await client.post(
        "/api/tasks",
        json={
            "title": title,
            "due_date": today().isoformat(),
            "category": "OTHER",
            "assigned_user_id": worker_id,
        },
        # Keyless: the owner's own saves stay out of these tests' counts.
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


# ---------------------------------------------------------------------------
# Exact boundaries on a pinned clock
# ---------------------------------------------------------------------------


async def test_the_claim_being_made_counts_and_the_window_edge_is_exclusive(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _owner, actor, (cap_farm, edge_farm, inside_farm) = await _owner_farms(
        client, "p01i-edges@farm.in", 3
    )
    colleague = await _user_id(client, await register(client, "p01i-edges-colleague@farm.in"))
    _limits(monkeypatch, cap=3)
    _pin(monkeypatch)

    # Two claims in the hour (and a busy colleague's ten on the same farm,
    # which are not this account's): the third claim is at the cap, allowed;
    # the fourth is past it.
    await _seed(cap_farm, actor, [_kept(T0 - 10 * MINUTE), _kept(T0 - 5 * MINUTE)], tag="cap")
    await _seed(
        cap_farm, colleague, [_kept(T0 - index * MINUTE) for index in range(10)], tag="colleague"
    )
    third = await _claim(farm_id=cap_farm, actor_id=actor, key="third")
    assert third.error is None and third.output == Probe(value=1)
    fourth = _refused(await _claim(farm_id=cap_farm, actor_id=actor, key="fourth"))
    # The oldest of the four (ten minutes old) leaves the hour in 50 minutes.
    assert fourth.retry_after == 3000
    assert "more than 3 protected saves on this farm in the last hour" in fourth.detail

    # A claim made exactly one window ago has left it.
    await _seed(
        edge_farm,
        actor,
        [_kept(T0 - HOUR), _kept(T0 - 2 * MINUTE), _kept(T0 - MINUTE)],
        tag="edge",
    )
    assert (await _claim(farm_id=edge_farm, actor_id=actor, key="edge")).error is None

    # One microsecond younger, it is still inside: its exit is a microsecond
    # away, so the answer is the 30-second floor.
    await _seed(
        inside_farm,
        actor,
        [
            _kept(T0 - HOUR + timedelta(microseconds=1)),
            _kept(T0 - 2 * MINUTE),
            _kept(T0 - MINUTE),
        ],
        tag="inside",
    )
    inside = _refused(await _claim(farm_id=inside_farm, actor_id=actor, key="inside"))
    assert (inside.retry_after, inside.minutes) == (30, 1)
    assert "retry in 1 minute" in inside.detail and "1 minutes" not in inside.detail
    # Nothing was kept for either refused claim.
    assert await _records(cap_farm, actor, operation=PROBE_OPERATION) == 1
    assert await _records(inside_farm, actor, operation=PROBE_OPERATION) == 0


async def test_retry_after_is_exactly_enough_and_never_grows_when_asked_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _owner, actor, (farm_id,) = await _owner_farms(client, "p01i-wait@farm.in", 1)
    _limits(monkeypatch, cap=2)
    clock = _pin(monkeypatch)
    await _seed(farm_id, actor, [_kept(T0 - 50 * MINUTE), _kept(T0 - 40 * MINUTE)], tag="wait")
    ran: list[str] = []

    first = _refused(await _claim(farm_id=farm_id, actor_id=actor, key="late", ran=ran))
    assert (first.retry_after, first.minutes) == (600, 10)
    assert first.detail.endswith("retry in 10 minutes")
    assert "nothing was saved" in first.detail

    # The refused claim was not kept, so asking again later is told the
    # remaining wait, never a fresh full one.
    clock.now = T0 + timedelta(seconds=100)
    again = _refused(await _claim(farm_id=farm_id, actor_id=actor, key="late", ran=ran))
    assert (again.retry_after, again.minutes) == (500, 9)
    clock.now = T0 + timedelta(seconds=599)
    last = _refused(await _claim(farm_id=farm_id, actor_id=actor, key="late", ran=ran))
    assert (last.retry_after, last.minutes) == (30, 1)
    assert ran == []

    # At exactly Retry-After the oldest claim has left the hour: the same key
    # saves, once, and then replays.
    clock.now = T0 + timedelta(seconds=600)
    saved = await _claim(farm_id=farm_id, actor_id=actor, key="late", ran=ran)
    assert saved.error is None and saved.output == Probe(value=1)
    assert saved.response.headers.get("Idempotency-Replayed") is None
    replay = await _claim(farm_id=farm_id, actor_id=actor, key="late", ran=ran)
    assert replay.error is None
    assert replay.response.headers.get("Idempotency-Replayed") == "true"
    assert ran == ["late"]
    assert await _records(farm_id, actor, operation=PROBE_OPERATION) == 1


@pytest.mark.parametrize(
    ("oldest_age", "retry_after", "minutes", "wording"),
    [
        (timedelta(minutes=59), 60, 1, "retry in 1 minute"),
        (timedelta(minutes=58, seconds=59), 61, 2, "retry in 2 minutes"),
        (timedelta(seconds=0.5), 3600, 60, "retry in 60 minutes"),
        (timedelta(minutes=30, seconds=0.25), 1800, 30, "retry in 30 minutes"),
    ],
    ids=["one-minute", "just-over-a-minute", "a-full-hour", "fraction-rounds-up"],
)
async def test_retry_after_rounds_up_to_whole_seconds_and_minutes(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    oldest_age: timedelta,
    retry_after: int,
    minutes: int,
    wording: str,
) -> None:
    _owner, actor, (farm_id,) = await _owner_farms(client, "p01i-round@farm.in", 1)
    _limits(monkeypatch, cap=1)
    _pin(monkeypatch)
    await _seed(farm_id, actor, [_kept(T0 - oldest_age)], tag="round")
    refused = _refused(await _claim(farm_id=farm_id, actor_id=actor, key="round"))
    assert (refused.retry_after, refused.minutes) == (retry_after, minutes)
    assert refused.detail.endswith(wording)


async def test_a_shorter_window_is_named_and_counted_in_minutes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _owner, actor, (farm_id,) = await _owner_farms(client, "p01i-window@farm.in", 1)
    _limits(monkeypatch, cap=1, window=1800)
    _pin(monkeypatch)
    # Forty minutes ago is outside a 30-minute window; ten minutes ago is not.
    await _seed(farm_id, actor, [_kept(T0 - 40 * MINUTE)], tag="outside")
    assert (await _claim(farm_id=farm_id, actor_id=actor, key="fits")).error is None
    _owner2, actor2, (farm2,) = await _owner_farms(client, "p01i-window-2@farm.in", 1)
    await _seed(farm2, actor2, [_kept(T0 - 10 * MINUTE)], tag="inside")
    refused = _refused(await _claim(farm_id=farm2, actor_id=actor2, key="over"))
    assert (refused.retry_after, refused.minutes) == (1200, 20)
    assert "in the last 30 minutes" in refused.detail


async def test_the_backstop_counts_this_claim_and_a_record_expiring_now_is_not_live(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _owner, actor, (full_farm, edge_farm) = await _owner_farms(client, "p01i-backstop@farm.in", 2)
    _limits(monkeypatch, cap=1_000, backstop=3)
    _pin(monkeypatch)

    # Two live records made days ago (outside any hour) and five long
    # expired: the next claim makes three live, at the backstop; the one
    # after makes four.
    await _seed(
        full_farm,
        actor,
        [(T0 - 3 * DAY, T0 + DAY), (T0 - 2 * DAY, T0 + 20 * MINUTE)]
        + [(T0 - 9 * DAY - index * MINUTE, T0 - 2 * DAY) for index in range(5)],
        tag="full",
    )
    assert (await _claim(farm_id=full_farm, actor_id=actor, key="at")).error is None
    past = _refused(await _claim(farm_id=full_farm, actor_id=actor, key="past"))
    # The soonest of the live records leaves in twenty minutes.
    assert (past.retry_after, past.minutes) == (1200, 20)
    assert "holds more than 3 protected saves on this farm still kept for replay" in past.detail

    # A record whose replay window ends exactly now is no longer live.
    await _seed(
        edge_farm,
        actor,
        [(T0 - DAY, T0), (T0 - 2 * DAY, T0 + DAY), (T0 - 3 * DAY, T0 + DAY)],
        tag="edge",
    )
    assert (await _claim(farm_id=edge_farm, actor_id=actor, key="edge")).error is None


async def test_past_both_limits_the_longer_wait_wins_and_one_refusal_is_counted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _owner, actor, (farm_id,) = await _owner_farms(client, "p01i-both@farm.in", 1)
    _limits(monkeypatch, cap=2, backstop=2)
    _pin(monkeypatch)
    # Rate: the 50-minute-old claim leaves the hour in 10 minutes. Backstop:
    # its record expires in 30 minutes. Only the later moment lets a claim in.
    await _seed(
        farm_id,
        actor,
        [(T0 - 50 * MINUTE, T0 + 30 * MINUTE), _kept(T0 - 40 * MINUTE)],
        tag="both",
    )
    before = _throttle_total()
    refused = _refused(await _claim(farm_id=farm_id, actor_id=actor, key="both"))
    assert (refused.retry_after, refused.minutes) == (1800, 30)
    assert _throttle_total() == before + 1


async def test_a_record_expiring_now_is_expired_for_replay_backlog_purge_and_limits(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The four readers of expires_at agree at the boundary: the replay, the
    purge, the backlog gauge's count and the live-record backstop."""
    _owner, actor, (farm_id,) = await _owner_farms(client, "p01i-expiry@farm.in", 1)
    clock = _pin(monkeypatch, T0 - RETENTION)
    ran: list[str] = []
    saved = await _claim(farm_id=farm_id, actor_id=actor, key="old", ran=ran)
    assert saved.error is None
    clock.now = T0 - timedelta(microseconds=1)
    assert (await _claim(farm_id=farm_id, actor_id=actor, key="old", ran=ran)).response.headers.get(
        "Idempotency-Replayed"
    ) == "true"

    clock.now = T0
    async with get_sessionmaker()() as db:
        assert await idempotency.count_expired_idempotency_records(db, limit=10) == 1
        row = (
            await db.execute(
                idempotency.claim_limit_statement(
                    farm_id=farm_id, actor_id=actor, checked_at=T0, settings=get_settings()
                )
            )
        ).one()
    # (claims in the window, the oldest of them, live records, soonest expiry)
    assert (row[2], row[3]) == (0, None)

    # The same key now saves afresh (the old result is past its window), at a
    # backstop of one: the expired record is not counted against it.
    _limits(monkeypatch, backstop=1)
    fresh = await _claim(farm_id=farm_id, actor_id=actor, key="old", ran=ran)
    assert fresh.error is None
    assert fresh.response.headers.get("Idempotency-Replayed") is None
    assert ran == ["old", "old"]

    # And the purge takes a record at exactly its expiry.
    await _seed(farm_id, actor, [(T0 - RETENTION, T0)], tag="purge")
    async with get_sessionmaker()() as db:
        assert await idempotency.purge_expired_idempotency_records(db, batch_size=10) == 1
        await db.commit()
    assert await _records(farm_id, actor, operation=SEED_OPERATION) == 0


# ---------------------------------------------------------------------------
# Through the API: replays, every kind of save, the herd onboarding
# ---------------------------------------------------------------------------


async def test_a_committed_weight_replays_at_both_limits_and_a_reused_key_is_a_conflict(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="p01i-replay@farm.in")
    doe = await _animal(client, owner, "P01I-REPLAY")
    saved = await client.post(
        f"/api/animals/{doe}/weight",
        json={"weight_kg": 30.5},
        headers={**owner, "Idempotency-Key": "weigh-1"},
    )
    assert saved.status_code == 201, saved.text

    _limits(monkeypatch, cap=1, backstop=1)
    before = _throttle_total()
    replay = await client.post(
        f"/api/animals/{doe}/weight",
        json={"weight_kg": 30.5},
        headers={**owner, "Idempotency-Key": "weigh-1"},
    )
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == saved.json()
    assert _throttle_total() == before

    fresh = await client.post(
        f"/api/animals/{doe}/weight",
        json={"weight_kg": 31.0},
        headers={**owner, "Idempotency-Key": "weigh-2"},
    )
    _http_refused(fresh)
    assert _throttle_total() == before + 1

    # A key reused for a different weight is still the key conflict the
    # client must see (never a "wait and retry" that would never succeed).
    reused = await client.post(
        f"/api/animals/{doe}/weight",
        json={"weight_kg": 31.0},
        headers={**owner, "Idempotency-Key": "weigh-1"},
    )
    assert reused.status_code == 409, reused.text
    assert reused.json()["code"] == "STALE_STATE_CONFLICT"
    assert "different request" in reused.json()["detail"]
    async with get_sessionmaker()() as db:
        weights = await db.scalar(
            select(func.count()).select_from(WeightRecord).where(WeightRecord.animal_id == doe)
        )
    assert weights == 1


async def test_every_kind_of_protected_save_shares_one_hourly_cap(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="p01i-mixed@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor = await _owner_id(farm_id)
    doe = await _animal(client, owner, "P01I-MIXED")
    _limits(monkeypatch, cap=3)

    weighed = await client.post(
        f"/api/animals/{doe}/weight",
        json={"weight_kg": 24.0},
        headers={**owner, "Idempotency-Key": "mixed-weight"},
    )
    assert weighed.status_code == 201, weighed.text
    spent = await client.post(
        "/api/finance/new",
        json=_expense(77.0),
        headers={**owner, "Idempotency-Key": "mixed-expense"},
    )
    assert spent.status_code == 201, spent.text
    duty = await client.post(
        "/api/tasks",
        json={"title": "P01I mixed duty", "due_date": today().isoformat()},
        headers={**owner, "Idempotency-Key": "mixed-duty"},
    )
    assert duty.status_code == 201, duty.text

    refused = [
        await client.post(
            "/api/finance/new",
            json=_expense(78.0),
            headers={**owner, "Idempotency-Key": "mixed-expense-2"},
        ),
        await client.post(
            "/api/tasks",
            json={"title": "P01I refused duty", "due_date": today().isoformat()},
            headers={**owner, "Idempotency-Key": "mixed-duty-2"},
        ),
        await client.post(
            f"/api/animals/{doe}/weight",
            json={"weight_kg": 25.0},
            headers={**owner, "Idempotency-Key": "mixed-weight-2"},
        ),
    ]
    for response in refused:
        _http_refused(response)
    async with get_sessionmaker()() as db:
        refused_money = await db.scalar(
            select(func.count()).select_from(Transaction).where(Transaction.amount == 78)
        )
        refused_duties = await db.scalar(
            select(func.count()).select_from(Task).where(Task.title == "P01I refused duty")
        )
        weights = await db.scalar(
            select(func.count()).select_from(WeightRecord).where(WeightRecord.animal_id == doe)
        )
    assert (refused_money, refused_duties, weights) == (0, 0, 1)
    assert await _records(farm_id, actor) == 3


async def test_registering_an_existing_herd_goat_by_goat_passes_the_old_weekly_mark(
    client: httpx.AsyncClient,
) -> None:
    """The second verifier's realistic trigger: an animal create and a first
    weight for each goat of an existing herd (510 goats, 1,020 keyed saves in
    a few minutes), with the shipped defaults."""
    owner = await owner_with_farm(client, email="p01i-onboard@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor = await _owner_id(farm_id)
    refused: list[tuple[str, int]] = []
    for number in range(510):
        created = await client.post(
            "/api/animals",
            json={
                "tag_number": f"OB-{number:04d}",
                "sex": "F",
                "source": "BORN",
                "current_bucket": "FOUNDATION",
                "historical_import_reason": "Existing herd entered before go-live",
            },
            headers={**owner, "Idempotency-Key": f"onboard-animal-{number}"},
        )
        if created.status_code != 201:
            refused.append((f"animal {number}", created.status_code))
            continue
        weighed = await client.post(
            f"/api/animals/{created.json()['id']}/weight",
            json={"weight_kg": 21.5 + number % 7},
            headers={**owner, "Idempotency-Key": f"onboard-weight-{number}"},
        )
        if weighed.status_code != 201:
            refused.append((f"weight {number}", weighed.status_code))
    assert refused == []
    spent = await client.post(
        "/api/finance/new",
        json=_expense(4_500.0),
        headers={**owner, "Idempotency-Key": "onboard-expense"},
    )
    assert spent.status_code == 201, spent.text
    assert await _records(farm_id, actor) == 1_021
    settings = get_settings()
    assert settings.idempotency_max_claims_per_actor_per_window == 2_000
    assert settings.idempotency_max_open_records_per_actor == 50_000


async def test_concurrent_fresh_claims_at_the_cap_answer_saved_or_429_never_an_error(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _owner, actor, (farm_id,) = await _owner_farms(client, "p01i-burst@farm.in", 1)
    _limits(monkeypatch, cap=3)
    now = utcnow()
    await _seed(farm_id, actor, [_kept(now - 5 * MINUTE), _kept(now - 4 * MINUTE)], tag="burst")
    outcomes = await asyncio.gather(
        *(_claim(farm_id=farm_id, actor_id=actor, key=f"burst-{index}") for index in range(8))
    )
    saved = [outcome for outcome in outcomes if outcome.error is None]
    for outcome in outcomes:
        if outcome.error is not None:
            _refused(outcome)
    # The first claim to count sees at most the two seeded and itself.
    assert len(saved) >= 1
    assert await _records(farm_id, actor, operation=PROBE_OPERATION) == len(saved)


async def test_the_farm_creation_backstop_counts_only_farm_creations(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="p01i-farms@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor = await _owner_id(farm_id)
    bearer = {"Authorization": owner["Authorization"]}
    # Five live saves on the farm, made days ago: not farm creations.
    now = utcnow()
    await _seed(
        farm_id, actor, [_kept(now - 2 * DAY - index * MINUTE) for index in range(5)], tag="f"
    )
    _limits(monkeypatch, cap=1_000, backstop=2)

    second = await client.post(
        "/api/auth/farms",
        json={"name": "Second Farm"},
        headers={**bearer, "Idempotency-Key": "p01i-farm-2"},
    )
    assert second.status_code == 201, second.text
    third = await client.post(
        "/api/auth/farms",
        json={"name": "Third Farm"},
        headers={**bearer, "Idempotency-Key": "p01i-farm-3"},
    )
    refusal = _http_refused(third)
    assert "still kept for replay" in refusal.detail
    assert await _records(None, actor, operation=CREATE_FARM_IDEMPOTENCY_OPERATION) == 2
    async with get_sessionmaker()() as db:
        farms = await db.scalar(
            select(func.count()).select_from(Farm).where(Farm.owner_id == actor)
        )
    assert farms == 2


async def test_the_browser_can_read_retry_after_on_the_throttle_answer(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="p01i-cors@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor = await _owner_id(farm_id)
    await _seed(farm_id, actor, [_kept(utcnow() - MINUTE)], tag="cors")
    _limits(monkeypatch, cap=1)
    origin = get_settings().cors_origins[0]
    refused = await client.post(
        "/api/finance/new",
        json=_expense(12.0),
        headers={**owner, "Idempotency-Key": "p01i-cors", "Origin": origin},
    )
    _http_refused(refused)
    assert refused.headers["access-control-allow-origin"] == origin
    exposed = {
        name.strip().lower() for name in refused.headers["access-control-expose-headers"].split(",")
    }
    assert "retry-after" in exposed
    assert refused.headers["cache-control"] == "no-store"


# ---------------------------------------------------------------------------
# The worker tablet's path
# ---------------------------------------------------------------------------


async def test_a_tablet_worker_after_a_busy_week_still_completes_duties(
    client: httpx.AsyncClient,
) -> None:
    """The finding's tablet case: past 1,000 keyed saves in a week, every
    duty completion became a review receipt. With the shipped defaults a
    worker holding 1,500 live records completes the next duty."""
    owner = await owner_with_farm(client, email="p01i-tablet@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    worker, worker_id = await _pin_worker(client, owner, "p01i-tablet-worker@farm.in")
    now = utcnow()
    span = timedelta(days=4)
    await _seed(
        farm_id,
        worker_id,
        [_kept(now - 2 * DAY - span * index / 1500) for index in range(1500)],
        tag="week",
    )
    task_id = await _duty(client, owner, worker_id, "Clean the kid pen")
    done = await client.post(
        f"/api/tasks/{task_id}/complete",
        headers={**worker, "Idempotency-Key": "tablet-week-1"},
    )
    assert done.status_code == 200, done.text
    assert (await _task(task_id)).status == "DONE"


async def test_a_throttled_duty_completion_stays_pending_then_completes_exactly_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="p01i-pending@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    worker, worker_id = await _pin_worker(client, owner, "p01i-pending-worker@farm.in")
    task_id = await _duty(client, owner, worker_id, "Check the water troughs")
    _limits(monkeypatch, cap=2)
    now = utcnow()
    await _seed(
        farm_id, worker_id, [_kept(now - 30 * MINUTE), _kept(now - 20 * MINUTE)], tag="tablet"
    )

    refused = await client.post(
        f"/api/tasks/{task_id}/complete",
        headers={**worker, "Idempotency-Key": "tablet-done-1"},
    )
    refusal = _http_refused(refused)
    # The 30-minute-old claim leaves the hour in (just under) 30 minutes.
    assert 1700 < refusal.retry_after <= 1800
    task = await _task(task_id)
    assert (task.status, task.completed_by_id, task.completed_at) == ("PENDING", None, None)
    assert await _records(farm_id, worker_id, operation=TASK_COMPLETE_OPERATION) == 0

    # The worker's limit is the worker's: the owner still saves (its one
    # earlier keyed save here was the worker's provisioning).
    owner_saves = await _records(farm_id, owner_id)
    spent = await client.post(
        "/api/finance/new",
        json=_expense(40.0),
        headers={**owner, "Idempotency-Key": "owner-while-worker-waits"},
    )
    assert spent.status_code == 201, spent.text
    assert await _records(farm_id, owner_id) == owner_saves + 1

    # Once the hour has passed, the tablet's resend with the same key
    # completes the duty, and a second resend replays that answer.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(IdempotencyRecord)
            .where(IdempotencyRecord.actor_id == worker_id)
            .values(created_at=IdempotencyRecord.created_at - 2 * HOUR)
        )
        await db.commit()
    completed = await client.post(
        f"/api/tasks/{task_id}/complete",
        headers={**worker, "Idempotency-Key": "tablet-done-1"},
    )
    assert completed.status_code == 200, completed.text
    assert completed.headers.get("Idempotency-Replayed") is None
    replayed = await client.post(
        f"/api/tasks/{task_id}/complete",
        headers={**worker, "Idempotency-Key": "tablet-done-1"},
    )
    assert replayed.status_code == 200, replayed.text
    assert replayed.headers.get("Idempotency-Replayed") == "true"
    assert replayed.json() == completed.json()
    task = await _task(task_id)
    assert (task.status, task.completed_by_id) == ("DONE", worker_id)
    assert await _records(farm_id, worker_id, operation=TASK_COMPLETE_OPERATION) == 1


async def test_an_owner_at_the_cap_does_not_stop_the_tablet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="p01i-owner-cap@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    worker, worker_id = await _pin_worker(client, owner, "p01i-owner-cap-worker@farm.in")
    task_id = await _duty(client, owner, worker_id, "Feed the bucks")
    _limits(monkeypatch, cap=1)
    await _seed(farm_id, owner_id, [_kept(utcnow() - MINUTE)], tag="owner")

    _http_refused(
        await client.post(
            "/api/finance/new",
            json=_expense(15.0),
            headers={**owner, "Idempotency-Key": "owner-over"},
        )
    )
    done = await client.post(
        f"/api/tasks/{task_id}/complete",
        headers={**worker, "Idempotency-Key": "worker-under"},
    )
    assert done.status_code == 200, done.text
    assert (await _task(task_id)).completed_by_id == worker_id


# ---------------------------------------------------------------------------
# The production edge passes the backend's 429 through
# ---------------------------------------------------------------------------

THROTTLE_BODY = {
    "detail": (
        "This account made more than 2000 protected saves on this farm in the last hour; "
        "nothing was saved — retry in 12 minutes"
    ),
    "code": "RATE_LIMITED",
    "reason": "TOO_MANY_SAVES",
    "params": {"minutes": 12},
}


class _ThrottlingUpstream(ThreadingHTTPServer):
    """A backend that answers every POST with the write limit's 429."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _ThrottlingHandler)
        self.paths: list[str] = []
        self.lock = threading.Lock()

    @property
    def port(self) -> int:
        return int(self.server_address[1])


class _ThrottlingHandler(BaseHTTPRequestHandler):
    def _health(self) -> None:
        body = b"ok\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._health()

    def do_POST(self) -> None:
        upstream = cast(_ThrottlingUpstream, self.server)
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        with upstream.lock:
            upstream.paths.append(self.path)
        body = json.dumps(THROTTLE_BODY).encode()
        self.send_response(429)
        self.send_header("Content-Type", "application/json")
        self.send_header("Retry-After", "690")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet."""


@pytest.fixture
def throttling_upstream() -> Iterator[_ThrottlingUpstream]:
    server = _ThrottlingUpstream()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_the_production_edge_passes_the_write_limit_answer_through(
    tmp_path: Path, throttling_upstream: _ThrottlingUpstream
) -> None:
    """The tablet reads Retry-After from what the edge hands it. Under
    /api/auth the edge has its own 429 page (Retry-After 300, plain text) for
    its credential flood limit; a farm creation refused by the backend must
    still reach the client as the backend wrote it."""
    nginx = _installed_nginx()
    if nginx is None:
        pytest.skip("needs nginx 1.23 or later; CI's docker job checks the built edge image")
    with _started_edge(
        tmp_path,
        nginx,
        PRODUCTION_TEMPLATE.read_text(),
        upstream_port=throttling_upstream.port,
    ) as edge:
        for path in ("/api/tasks/41/complete", "/api/auth/farms"):
            reply = _send(edge.port, "POST", path, body=b"{}")
            assert reply.status == 429, (path, reply.body)
            assert reply.headers.get("retry-after") == "690", (path, reply.headers)
            assert json.loads(reply.body) == THROTTLE_BODY, path
    assert throttling_upstream.paths == ["/api/tasks/41/complete", "/api/auth/farms"]


# ---------------------------------------------------------------------------
# The index revision over realistic rows
# ---------------------------------------------------------------------------

REVISION = "f6b8d0a2c4e9"
PARENT = "e7b9d1f3a5c8"
CLAIM_INDEX = "ix_idempotency_records_actor_created"
CLAIM_INDEX_DEFINITION = (
    f"create index {CLAIM_INDEX} on public.idempotency_records using btree "
    "(farm_id, actor_id, created_at) include (expires_at)"
)


async def _alembic(*args: str) -> None:
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=os.environ.copy(),
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@dataclass(frozen=True)
class Catalog:
    indexes: dict[str, tuple[str, bool]]
    constraints: dict[str, str]
    checksum: str
    rows: int


async def _catalog() -> Catalog:
    connection = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        index_rows = await connection.fetch(
            """
            SELECT c.relname AS name,
                   pg_get_indexdef(i.indexrelid) AS definition,
                   i.indisvalid AND i.indisready AND i.indislive AS valid
            FROM pg_index AS i
            JOIN pg_class AS c ON c.oid = i.indexrelid
            WHERE i.indrelid = 'public.idempotency_records'::regclass
            """
        )
        constraint_rows = await connection.fetch(
            """
            SELECT conname AS name, pg_get_constraintdef(oid) AS definition
            FROM pg_constraint
            WHERE conrelid = 'public.idempotency_records'::regclass
            """
        )
        checksum = await connection.fetchval(
            "SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) FROM idempotency_records AS t"
        )
        rows = await connection.fetchval("SELECT count(*) FROM idempotency_records")
    finally:
        await connection.close()
    return Catalog(
        indexes={
            str(row["name"]): (" ".join(str(row["definition"]).lower().split()), bool(row["valid"]))
            for row in index_rows
        },
        constraints={str(row["name"]): str(row["definition"]) for row in constraint_rows},
        checksum=str(checksum),
        rows=int(rows),
    )


async def test_the_index_revision_round_trips_without_touching_records_or_other_indexes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="p01i-migrate@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    actor = await _owner_id(farm_id)
    colleague = await _user_id(client, await register(client, "p01i-migrate-colleague@farm.in"))
    now = utcnow()
    # A live save, an expired one awaiting the purge, a colleague's save on
    # the same farm, and (from owner_with_farm) the owner's farm creation.
    await _seed(farm_id, actor, [_kept(now - 2 * HOUR)], tag="live")
    await _seed(farm_id, actor, [(now - 9 * DAY, now - 2 * DAY)], tag="expired")
    await _seed(farm_id, colleague, [_kept(now - DAY)], tag="colleague")
    before = await _catalog()
    assert before.rows == 4
    assert before.indexes[CLAIM_INDEX] == (CLAIM_INDEX_DEFINITION, True)

    await get_engine().dispose()
    try:
        await _alembic("downgrade", PARENT)
        down = await _catalog()
        assert CLAIM_INDEX not in down.indexes
        assert down.indexes == {
            name: value for name, value in before.indexes.items() if name != CLAIM_INDEX
        }
        assert down.constraints == before.constraints
        assert (down.checksum, down.rows) == (before.checksum, before.rows)
    finally:
        await _alembic("upgrade", "head")
    after = await _catalog()
    assert after == before

    # The limits read through the rebuilt index: the two-hour-old save and the
    # colleague's do not count, the next claim does.
    await get_engine().dispose()
    _limits(monkeypatch, cap=1)
    allowed = await _claim(farm_id=farm_id, actor_id=actor, key="after-round-trip-1")
    assert allowed.error is None
    refused = _refused(await _claim(farm_id=farm_id, actor_id=actor, key="after-round-trip-2"))
    # The claim just made leaves the hour in (just under) an hour.
    assert refused.retry_after > 3500
