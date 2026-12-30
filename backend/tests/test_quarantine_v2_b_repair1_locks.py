"""quarantine-v2 round B, repair 1: the arrival group's lock order (IR15,
R89; RB-39, RB-56)."""

from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.db import get_sessionmaker
from app.models import Animal, PurchaseBatch
from app.services.quarantine_steps import lock_arrival_group
from app.services.quarantine_ward_checks import ensure_cohort_rbpt

from .quarantine_v2_b_helpers import SAMPLES, buy_on, count
from .quarantine_v2_helpers import day_of, drench_all, farm, goat_steps, pin, set_goat, step

BOUGHT = date(2027, 3, 1)


async def _locked(statement: object) -> bool:
    async with get_sessionmaker()() as probe:
        try:
            await probe.execute(statement)  # type: ignore[call-overload]
        except DBAPIError:
            await probe.rollback()
            return True
        await probe.rollback()
        return False


async def test_rb39_the_group_lock_takes_every_batch_of_the_arrival_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-39: the samples route's lock for B1 holds B2's goats and batch row
    too (a second session's NOWAIT probe fails); the cohort sweep skips a
    batch another session holds and books it on the next run."""
    headers, farm_id = await farm(client)
    batch1, _goats1 = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    batch2, goats2 = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    async with get_sessionmaker()() as holder:
        group = await lock_arrival_group(holder, farm_id, batch1)
        assert sorted(batch.id for batch in group) == sorted([batch1, batch2])
        assert await _locked(
            select(Animal.id).where(Animal.id == goats2[0]).with_for_update(nowait=True)
        )
        assert await _locked(
            select(PurchaseBatch.id).where(PurchaseBatch.id == batch2).with_for_update(nowait=True)
        )
        await holder.rollback()
    await set_goat(goats2[0], retain_as_sire=True)
    day31 = day_of(BOUGHT, 31)
    async with get_sessionmaker()() as holder:
        await holder.execute(
            select(PurchaseBatch.id).where(PurchaseBatch.id == batch2).with_for_update()
        )
        async with get_sessionmaker()() as sweeper:
            async with asyncio.timeout(10):
                assert await ensure_cohort_rbpt(sweeper, farm_id, day31) == 0
            await sweeper.rollback()
        await holder.rollback()
    async with get_sessionmaker()() as sweeper:
        assert await ensure_cohort_rbpt(sweeper, farm_id, day31) == 1
        await sweeper.commit()
    (rbpt,) = await goat_steps(batch2, "quarantine_brucellosis_rbpt")
    assert rbpt.title_args["not_before"] == day_of(BOUGHT, 30).isoformat()


async def test_rb56_two_batches_counted_at_once_share_one_cause_list(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-56: the B1 and B2 day-18 forms of one arrival group, each with a
    positive count, submitted at once: both commit (no deadlock), and each
    batch has one re-drench listing both causes."""
    headers, _farm_id = await farm(client)
    batch1, (one,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    batch2, (two,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch1, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch2, day_of(BOUGHT, 4))
    day18 = pin(monkeypatch, day_of(BOUGHT, 18))
    counts1 = await step(batch1, "quarantine_dung_counts")
    counts2 = await step(batch2, "quarantine_dung_counts")

    def body(task_id: int, goat: int) -> dict[str, object]:
        return {
            "task_id": task_id,
            "sampled_on": day18.isoformat(),
            "rows": [{"animal_id": goat, "kind": "FEC", "results": [count(150)]}],
        }

    async with asyncio.timeout(20):
        first, second = await asyncio.gather(
            client.post(SAMPLES, json=body(counts1.id, one), headers=headers),
            client.post(SAMPLES, json=body(counts2.id, two), headers=headers),
        )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    for batch in (batch1, batch2):
        (redrench,) = await goat_steps(batch, "quarantine_redrench")
        assert len(redrench.title_args["sources"]) == 2
