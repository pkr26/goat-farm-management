"""platform-01: a purge that falls behind the keyed-write rate is visible.

After each tick the idempotency purge counts the expired records it left
(bounded) into goatfarm_idempotency_purge_backlog, and warns when a full tick
still leaves at least one tick's worth behind.
"""

import asyncio
import logging
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import insert

from app import main as main_module
from app import metrics
from app.db import get_sessionmaker
from app.models import Farm, IdempotencyRecord
from app.services.idempotency import (
    PURGE_BACKLOG_COUNT_LIMIT,
    count_expired_idempotency_records,
)
from app.utils import utcnow

from .conftest import owner_with_farm
from .test_metrics import _samples


async def _records(client: httpx.AsyncClient, *, expired: int, live: int) -> None:
    owner = await owner_with_farm(client, email="purge-backlog@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        now = utcnow()
        await db.execute(
            insert(IdempotencyRecord),
            [
                {
                    "farm_id": farm_id,
                    "actor_id": farm.owner_id,
                    "operation": "purge.backlog",
                    "key_digest": sha256(str(index).encode()).hexdigest(),
                    "request_hash": "0" * 64,
                    "response_status": 201,
                    "response_body": {"saved": index},
                    "created_at": now - timedelta(days=8),
                    "completed_at": now - timedelta(days=8),
                    "expires_at": now
                    + (timedelta(days=1) if index >= expired else -timedelta(days=1)),
                }
                for index in range(expired + live)
            ],
        )
        await db.commit()


def _backlog() -> float | None:
    return _samples(metrics.render()).get(("goatfarm_idempotency_purge_backlog", ""))


async def test_the_expired_count_is_bounded_and_ignores_live_records(
    client: httpx.AsyncClient,
) -> None:
    await _records(client, expired=7, live=4)
    async with get_sessionmaker()() as db:
        assert await count_expired_idempotency_records(db, limit=100) == 7
        assert await count_expired_idempotency_records(db, limit=5) == 5
        for limit in (0, 1_000_001):
            with pytest.raises(ValueError, match="limit must be between"):
                await count_expired_idempotency_records(db, limit=limit)
    assert PURGE_BACKLOG_COUNT_LIMIT == 100_000


@pytest.mark.parametrize(
    ("expired", "max_batches", "backlog", "warns"),
    [(9, 3, 3, False), (5, 1, 3, True), (3, 3, 0, False)],
    ids=["left-behind", "falling-behind", "drained"],
)
async def test_each_purge_tick_reports_the_expired_records_it_left(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    expired: int,
    max_batches: int,
    backlog: int,
    warns: bool,
) -> None:
    await _records(client, expired=expired, live=2)
    metrics.set_idempotency_purge_backlog(-1)
    ticks = 0

    async def wake(_delay: float) -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(
        main_module, "asyncio", SimpleNamespace(sleep=wake, CancelledError=asyncio.CancelledError)
    )
    with (
        caplog.at_level(logging.WARNING, logger="goatfarm"),
        pytest.raises(asyncio.CancelledError),
    ):
        await main_module._idempotency_cleanup_loop(600, batch_size=2, max_batches=max_batches)
    assert ticks == 2
    assert _backlog() == backlog
    behind = [
        record for record in caplog.records if "idempotency purge is behind" in record.message
    ]
    assert bool(behind) is warns
