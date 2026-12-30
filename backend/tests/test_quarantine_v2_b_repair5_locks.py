"""quarantine-v2 round B, repair 5: writes about one shed never wait for each
other in a circle, and the sweep waits for nobody (R89, IR36).

Order: the goats, then the farm's ward, then the batches in the shed, then the
duties. Each test holds one write open and proves that the other either waits
behind it or goes on without it; what a sweep had to skip comes with the next
settle.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_sessionmaker
from app.models import Animal, PurchaseBatch, Task, TickCheck

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import counted_pen, farm_checks, recheck
from .medicine_register_helpers import days_ago
from .quarantine_v2_b_helpers import SAMPLES, goat_row, lab, sample_of
from .quarantine_v2_b_world import World
from .quarantine_v2_helpers import listed_on
from .test_lock_order_hardening import second_client
from .test_tasks_extended import wait_for_lock_waiters
from .type_helpers import JsonObject

FIRST = "quarantine_skin_treatment"
VISIT = "quarantine_vet_visit"
CONFIRM = "quarantine_brucellosis_confirm"


@asynccontextmanager
async def _holding(statement: Any) -> AsyncIterator[AsyncSession]:
    """Another request holds these rows until the block ends."""
    async with get_sessionmaker()() as holder:
        await holder.execute(statement)
        try:
            yield holder
        finally:
            await holder.rollback()


async def _together(*requests: Awaitable[httpx.Response]) -> list[httpx.Response]:
    """Both requests at once; a circle of waits would time out."""
    async with asyncio.timeout(30):
        return list(await asyncio.gather(*requests))


async def test_a_done_and_another_loads_check_cross_without_a_deadlock(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-64 (N1, RCm8): the Done of load A's shed treatment settles load B
    too, while B's arrival check with lice settles A: five rounds of both at
    once all commit."""
    w = await World.start(client, monkeypatch)
    first, own = await w.buy(2)
    second, others = await w.buy(2)
    w.batch = first
    await w.arrival([goat_row(own[0], findings=["TICKS"]), goat_row(own[1])])
    w.at(2)
    body = {
        "inspected_on": w.d(1).isoformat(),
        "footbath_done": True,
        "sexes_apart": True,
        "goats": [goat_row(others[0], findings=["LICE"]), goat_row(others[1])],
    }
    for number in range(5):
        await w.pour_on(*own, on=w.d(2 + number))
        (duty, *_more) = await w.tasks(FIRST)
        async with second_client() as other:
            tapped, checked = await _together(
                client.post(f"/api/tasks/{duty.id}/complete", headers=w.headers),
                other.post(
                    f"/api/quarantine/batches/{second}/arrival-inspection",
                    json=body,
                    headers=w.headers,
                ),
            )
        assert checked.status_code == 200, checked.text
        assert tapped.status_code in (200, 409), tapped.text
        found: JsonObject = checked.json()
        await w.void_check(found)


async def test_a_death_and_another_loads_samples_cross_without_a_deadlock(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-64 (R89): the samples of load A judge the case of a goat of load B
    that dies in the same moment."""
    w = await World.start(client, monkeypatch)
    first, (a1, _a2) = await w.buy(2, "F", 24)
    second, (b1, b2) = await w.buy(2, "F", 24)
    w.at(30)
    w.batch, w.goats = second, [b1, b2]
    await w.visit(rbpt={b1: "POSITIVE"})
    (visit,) = [task for task in await w.tasks(VISIT) if task.purchase_batch_id == first]
    rows = [
        {"animal_id": goat, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]}
        for goat in (a1, _a2)
    ]
    body = {
        "task_id": visit.id,
        "sampled_on": w.day.isoformat(),
        "sexes_apart": True,
        "rows": rows,
    }
    async with second_client() as other:
        saved, dead = await _together(
            client.post(SAMPLES, json=body, headers=w.headers),
            other.post(
                f"/api/animals/{b1}/status",
                json={"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"},
                headers=w.headers,
            ),
        )
    assert saved.status_code == 200, saved.text
    assert dead.status_code == 200, dead.text
    assert await w.cases(b1) == [("RBPT_REACTOR", "LEFT_HERD")]
    assert await w.cases(a1) == [("RBPT_REACTOR", "OPEN")]


async def test_the_sweep_never_waits_and_the_next_one_writes_what_it_left(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-64 (VRm6): while another request holds the ward, the sweep leaves the
    farm; the next one asks what was owed."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["LICE"]), goat_row(_g2)])
    await w.pour_on()
    await w.finish(FIRST)
    before = [task.id for task in await w.tasks("quarantine_skin_repeat")]
    ward = text("SELECT pg_advisory_xact_lock(4722, :farm)").bindparams(farm=w.farm_id)
    async with _holding(ward):
        async with asyncio.timeout(20):
            await w.sweep(15)
        assert [task.id for task in await w.tasks("quarantine_skin_repeat")] == before
    await w.sweep(15)
    assert len(await w.tasks("quarantine_skin_repeat")) == 1


async def test_a_goat_another_request_holds_is_still_named_by_the_shed_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-64: the settle writes the shed's duty without her row, so it names
    her; her own duty (the smear) waits for whoever holds her and is booked by
    the next settle."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    w.at(2)
    await w.arrival([goat_row(g1, findings=["LICE"]), goat_row(g2)], on=w.d(1))
    first = await w.one(FIRST)
    assert listed_on(first) == [g1, g2]
    async with _holding(select(Animal.id).where(Animal.id == g2).with_for_update()):
        async with asyncio.timeout(20):
            await w.sweep(3)
        assert listed_on(await w.one(FIRST)) == [g1, g2]


async def test_a_held_goats_case_is_written_by_the_next_settle(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR36: a goat of another load was cleared by two negative iELISAs; her
    shed mate's positive makes her a positive too. Another request holds her
    row: the result is saved without waiting, and the next sweep writes her case
    and bar."""
    w = await World.start(client, monkeypatch)
    first, (a, x) = await w.buy(2, "F", 24)
    w.at(2)
    second, (b, y) = await w.buy(2, "F", 24)
    w.at(31)
    for batch, goats in ((first, [a, x]), (second, [b, y])):
        w.batch, w.goats = batch, goats
        await w.visit(rbpt={goats[0]: "POSITIVE"})
    await w.confirm(b, "NEGATIVE")
    w.at(62)
    await w.confirm(b, "NEGATIVE", key="reconfirm")
    async with _holding(select(Animal.id).where(Animal.id == b).with_for_update()):
        async with asyncio.timeout(20):
            await w.confirm(a, "POSITIVE")
        assert await w.cases(b) == [("RBPT_REACTOR", "NEGATIVE")]
    await w.sweep(62)
    assert await w.cases(b) == [("RBPT_REACTOR", "POSITIVE")]
    assert await w.bars(b) == ["BRUCELLOSIS_POSITIVE"]


async def test_a_held_kids_bar_is_written_by_the_next_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR36, R45 (4): a kid born beside a Johne's positive is meat only. Another
    request holds the kid while the result is typed: the kid's bar comes with the
    next sweep."""
    w = await World.start(client, monkeypatch)
    _batch, (positive, dam) = await w.buy(2, "F", 24)
    dung = await w.pool(johnes=True)
    await w.seller_says(dam, 140)
    w.at(8)
    (kid,) = await w.kids(dam, "F")
    # The day's other duties exist: the bar is all the last sweep has to write.
    await w.sweep(8)
    async with _holding(select(Animal.id).where(Animal.id == kid).with_for_update()):
        async with asyncio.timeout(20):
            await w.enter_again(
                sample_of(dung, positive, "JOHNES_FAECES"), lab("JOHNES_PCR", "POSITIVE")
            )
        assert await w.bars(positive) == ["JOHNES_POSITIVE"]
        assert await w.bars(kid) == []
    await w.sweep(8)
    assert await w.bars(kid) == ["MEAT_ONLY_LITTER"]


async def test_the_sweep_leaves_a_batch_whose_duty_is_being_tapped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR36: the Done of a scheduled step holds its own row and no ward. The
    sweep leaves that batch's plan to the next one: here the count step, moved
    to 14 days after a drench of day 6."""
    w = await World.start(client, monkeypatch)
    await w.buy()
    counts = await w.one("quarantine_dung_counts")
    await w.treated_all(6)
    w.at(7)
    async with _holding(select(Task.id).where(Task.id == counts.id).with_for_update()):
        async with asyncio.timeout(20):
            await w.sweep(7)
        assert await w.asked("quarantine_dung_counts") == [("quarantine_dung_counts", 18)]
    await w.sweep(7)
    assert await w.asked("quarantine_dung_counts") == [("quarantine_dung_counts", 20)]


@pytest.mark.parametrize("which", ["recheck", "its void"])
async def test_a_tick_recheck_of_the_shed_takes_the_ward_before_its_check(
    client: httpx.AsyncClient, which: str
) -> None:
    """R89: the void of a treatment record holds the ward, then the record's
    tick check; a recheck that held the check and then waited for the ward would
    cross it. While another request holds the ward, the check is free."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goats, _row = await counted_pen(client, owner, "QT", treated=days_ago(6), bucket="QUARANTINE")
    (check,) = await farm_checks(farm_id)
    counts = [(goat, 0) for goat in goats]
    if which == "its void":
        await recheck(client, owner, check.id, counts)

    async def write() -> httpx.Response:
        if which == "recheck":
            return await recheck(client, owner, check.id, counts, expect=None)
        return await client.post(
            f"/api/health/tick-checks/{check.id}/recheck/void",
            json={"reason": "Counted the wrong pen"},
            headers=owner,
        )

    ward = text("SELECT pg_advisory_xact_lock(4722, :farm)").bindparams(farm=farm_id)
    async with _holding(ward) as holder:
        waiting = asyncio.create_task(write())
        await wait_for_lock_waiters(1)
        async with get_sessionmaker()() as db:
            free = select(TickCheck.id).where(TickCheck.id == check.id)
            assert (await db.execute(free.with_for_update(nowait=True))).scalar_one() == check.id
        await holder.rollback()
        async with asyncio.timeout(20):
            saved = await waiting
    assert saved.status_code == 200, saved.text


async def test_a_write_waits_for_the_ward_and_then_sees_the_other(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-64 (IR36): a check waits while another write holds a batch of the
    shed; it goes on once that commits."""
    w = await World.start(client, monkeypatch)
    first, (g1, g2) = await w.buy()
    second, _others = await w.buy(1)
    locked = select(PurchaseBatch.id).where(PurchaseBatch.id == second).with_for_update()
    async with _holding(locked) as holder:
        waiting = asyncio.create_task(
            client.post(
                f"/api/quarantine/batches/{first}/arrival-inspection",
                json={
                    "inspected_on": w.day.isoformat(),
                    "footbath_done": True,
                    "sexes_apart": True,
                    "goats": [goat_row(g1, findings=["TICKS"]), goat_row(g2)],
                },
                headers=w.headers,
            )
        )
        await wait_for_lock_waiters(1)
        assert not waiting.done()
        await holder.rollback()
        async with asyncio.timeout(20):
            saved = await waiting
    assert saved.status_code == 200, saved.text
    assert len(await w.tasks(FIRST)) == 1


async def test_two_forms_of_one_goat_leave_one_case_ask(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-64: the confirmation saved twice at once (two tablets): one sample
    answers the case, the other form is refused or changes nothing."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, _mate) = await w.buy(2, "F", 24)
    w.at(30)
    await w.visit(rbpt={doe: "POSITIVE"})
    ask = await w.one(CONFIRM)
    body = {
        "task_id": ask.id,
        "sampled_on": w.day.isoformat(),
        "rows": [
            {
                "animal_id": doe,
                "kind": "SERUM",
                "tests": ["IELISA"],
                "results": [lab("IELISA", "NEGATIVE")],
            }
        ],
    }
    async with second_client() as other:
        answers = await _together(
            client.post(SAMPLES, json=body, headers=w.headers),
            other.post(SAMPLES, json=body, headers=w.headers),
        )
    assert sorted(answer.status_code for answer in answers) == [200, 409]
    assert [key for key, _day in await w.asked_of(doe, CONFIRM)] == []
    assert await w.cases(doe) == [("RBPT_REACTOR", "OPEN")]
