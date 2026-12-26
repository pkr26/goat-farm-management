"""hfu-07 independent verification: an animal that dies, is sold or is culled
leaves every open herd round, and the round closes when nothing is left.

Written by the cluster's independent tester from the spec, not from the
implementation. It drives the real routes (status change, round panel read,
round exclusion and start, dose preview and record, quarantine release) and
aims at what the implementer's own tests leave out:

* the round panel's answer after a backdated departure (the exclusion's date
  is the departure date, not the day it was typed), and the dose preview no
  longer asking the departed animal;
* an owner's own earlier exclusion kept as it was, and the last departure of
  a round closing it under the name of the person who recorded it;
* an animal the round never listed, and a round started only after the death;
* another farm's round, and another farm's animal id (404, nothing written);
* a status change refused after the round step (the derived sale price over
  the ledger cap) rolling the exclusion and the closure back;
* an idempotent replay and a second status attempt writing nothing twice;
* two simultaneous deaths in one round, plain and recurring (one successor);
* a round declared while the departure waits for the animal, and a round
  declared while the departure holds it;
* a released batch's catch-up round (hfu-02) closing once its last animal
  has left the herd;
* a young-stock booster round of two kids where one dies.

Every business date is pinned or explicit: rounds are declared on fixed days
with ``snapshot_day``, doses carry fixed dates, departures carry an explicit
``date`` wherever the test reads it back, and the sweep and the release use
the frozen dates of the shared helpers.
"""

from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.main import create_app
from app.models import Animal, HealthRoundCoverage, HealthRoundExclusion, Task
from app.services.health_rounds import ensure_round_snapshot

from .conftest import owner_with_farm
from .test_cadence import freeze_business_date, make_animal, purchase_batch, run_ensure
from .test_health_03_independent import booster_round, new_farm
from .test_hfu_02_independent import (
    ARRIVAL,
    CCPP_TITLE,
    DEWORM_TITLE,
    ET,
    RELEASE_DUE,
    batch_animal_ids,
    catch_ups,
    counts,
    declare_round,
    dose_round,
    held_lock_waiters,
    owner_user_id,
    progress,
    release,
    targets,
    task_row,
    work_protocol,
)
from .test_tasks_extended import worker_headers
from .test_young_stock_course import make_kid, seed_dose
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

JANUARY = date(2026, 1, 1)
DOSE_DAY = date(2026, 1, 10)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def herd(client: httpx.AsyncClient, headers: Headers, prefix: str, count: int) -> list[int]:
    return [
        json_int((await make_animal(client, headers, f"{prefix}-{index}"))["id"])
        for index in range(count)
    ]


async def leave(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    status: str,
    on: date | None = None,
    **extra: object,
) -> httpx.Response:
    payload: dict[str, object] = {"new_status": status, **extra}
    if on is not None:
        payload["date"] = on.isoformat()
    return await client.post(f"/api/animals/{animal_id}/status", json=payload, headers=headers)


async def left(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    status: str,
    on: date | None = None,
) -> JsonObject:
    response = await leave(client, headers, animal_id, status, on)
    assert response.status_code == 200, response.text
    return json_object(response.json())


def reason_for(status: str, on: str) -> str:
    return f"Left the herd: {status.lower()} on {on}"


async def exclusions(task_id: int) -> dict[int, HealthRoundExclusion]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundExclusion).where(HealthRoundExclusion.task_id == task_id)
            )
        ).scalars()
        return {row.animal_id: row for row in rows}


async def animal_status(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.status


async def dose_listed(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_ids: list[int],
    component: str,
    *,
    bucket: str = "FOUNDATION",
) -> None:
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": sorted(animal_ids),
            "type": "VACCINE",
            "disease_target": component,
            "product_name": "Round dose",
            "task_id": task_id,
            "date": DOSE_DAY.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text


async def asked_by_preview(
    client: httpx.AsyncClient, headers: Headers, task_id: int, component: str
) -> list[int]:
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": component,
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    return sorted(json_int(item) for item in preview.json()["target_animal_ids"])


async def recurring_round(farm_id: int, series: str) -> int:
    """A manager's own recurring herd duty, started as a round on JANUARY."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="CCPP booster for the herd",
            due_date=JANUARY,
            category="VACCINE",
            status="PENDING",
            auto_generated=False,
            recur_days=180,
            recurring_series_id=series,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=JANUARY)
        await db.commit()
        return task.id


async def series_rows(farm_id: int, series: str) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.recurring_series_id == series)
                    .order_by(Task.id)
                )
            ).scalars()
        )


def fresh_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    )


# ---------------------------------------------------------------------------
# What the round shows after a departure
# ---------------------------------------------------------------------------
async def test_a_backdated_death_shows_on_the_panel_with_the_death_date(
    client: httpx.AsyncClient,
) -> None:
    """A death recorded with its real date (12 January, typed later) excludes
    the animal with that date in the reason, attributed to the owner. The
    panel reports the departed row as DEAD with that reason, the round stays
    PENDING for the other two, and the dose preview no longer asks the dead
    animal."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 3)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )

    dead = await left(client, headers, adults[0], "DEAD", date(2026, 1, 12))
    assert dead["status_date"] == "2026-01-12"

    panel = await progress(client, headers, ccpp)
    assert panel["task_status"] == "PENDING"
    assert (
        panel["total_targets"],
        panel["excluded_targets"],
        panel["covered_targets"],
        panel["remaining_units"],
    ) == (3, 1, 0, 2)
    rows = {json_int(row["animal_id"]): row for row in json_objects(panel["targets"])}
    assert rows[adults[0]]["animal_status"] == "DEAD"
    assert rows[adults[0]]["exclusion_reason"] == "Left the herd: dead on 2026-01-12"
    assert rows[adults[0]]["excluded_by_id"] == await owner_user_id(farm_id)
    assert rows[adults[0]]["excluded_at"] is not None
    assert rows[adults[0]]["also_asked_by"] == []
    for alive in adults[1:]:
        assert rows[alive]["animal_status"] == "ACTIVE"
        assert rows[alive]["exclusion_reason"] is None
    assert await asked_by_preview(client, headers, ccpp, "CCPP") == sorted(adults[1:])


async def test_an_owners_own_exclusion_is_kept_and_the_last_departure_closes_the_round(
    client: httpx.AsyncClient,
) -> None:
    """The owner had already excluded adult A by hand (lame, the vet said
    wait). A's death adds nothing and changes nothing: the owner's reason and
    name stay. When a manager then sells B, the round's last owed animal, B
    leaves under the manager's name and the round closes DONE under it."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    manager_headers: Headers = {key: str(value) for key, value in manager.items()}
    adults = await herd(client, owner, "ADULT", 2)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    excluded = await client.post(
        f"/api/health/rounds/{ccpp}/exclusions",
        json={"animal_ids": [adults[0]], "reason": "Lame, the vet said wait"},
        headers=owner,
    )
    assert excluded.status_code == 200, excluded.text
    before = (await exclusions(ccpp))[adults[0]]

    await left(client, owner, adults[0], "DEAD", date(2026, 1, 12))

    after = await exclusions(ccpp)
    assert set(after) == {adults[0]}
    assert after[adults[0]].reason == "Lame, the vet said wait"
    assert after[adults[0]].recorded_by_id == before.recorded_by_id
    assert after[adults[0]].recorded_at == before.recorded_at
    assert (await task_row(ccpp)).status == "PENDING"
    assert await counts(ccpp) == (2, 1, 0, 1)

    await left(client, manager_headers, adults[1], "SOLD", date(2026, 1, 13))

    final = await exclusions(ccpp)
    assert final[adults[1]].reason == "Left the herd: sold on 2026-01-13"
    assert final[adults[1]].recorded_by_id == manager_id
    closed = await task_row(ccpp)
    assert closed.status == "DONE"
    assert closed.completed_by_id == manager_id
    assert await counts(ccpp) == (2, 2, 0, 0)


async def test_a_round_that_never_listed_the_animal_and_a_later_start_leave_it_out(
    client: httpx.AsyncClient,
) -> None:
    """An animal bought after the CCPP round's snapshot is not its target: its
    sale writes nothing on that round. A deworming duty not yet started when
    an adult dies is started afterwards: it never lists the dead adult."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 2)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    async with get_sessionmaker()() as db:
        unstarted = Task(
            farm_id=farm_id,
            title=DEWORM_TITLE.format(month="January", year=2026),
            title_key="deworming_round",
            title_args={"month": "January", "year": 2026, "due_date": JANUARY.isoformat()},
            due_date=JANUARY,
            category="DEWORMING",
            status="PENDING",
            auto_generated=True,
        )
        db.add(unstarted)
        await db.commit()
        unstarted_id = unstarted.id
    (late,) = await herd(client, headers, "LATE", 1)

    await left(client, headers, late, "SOLD", date(2026, 1, 12))
    await left(client, headers, adults[0], "DEAD", date(2026, 1, 12))

    assert set(await exclusions(ccpp)) == {adults[0]}
    assert await counts(ccpp) == (2, 1, 0, 1)
    assert late not in await targets(ccpp)
    started = await client.post(f"/api/health/rounds/{unstarted_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    assert set(await targets(unstarted_id)) == {adults[1]}
    assert await exclusions(unstarted_id) == {}
    assert (await task_row(unstarted_id)).status == "PENDING"


async def test_another_farms_round_is_never_touched(client: httpx.AsyncClient) -> None:
    """Beta's round lists Beta's animal. Alpha's death on Alpha's own round
    writes nothing on Beta's, and Alpha's owner naming Beta's animal id gets
    a 404: the animal stays ACTIVE and Beta's round keeps asking it."""
    alpha = await owner_with_farm(client, email="alpha@farm.in", farm_name="Alpha Farm")
    beta = await owner_with_farm(client, email="beta@farm.in", farm_name="Beta Farm")
    alpha_id = int(alpha["X-Farm-Id"])
    beta_id = int(beta["X-Farm-Id"])
    (alpha_adult,) = await herd(client, alpha, "ALPHA", 1)
    (beta_adult,) = await herd(client, beta, "BETA", 1)
    alpha_round = await declare_round(
        alpha_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    beta_round = await declare_round(
        beta_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )

    await left(client, alpha, alpha_adult, "DEAD", date(2026, 1, 12))
    crossed = await leave(client, alpha, beta_adult, "DEAD", date(2026, 1, 12))

    assert crossed.status_code == 404, crossed.text
    assert (await task_row(alpha_round)).status == "DONE"
    assert await exclusions(beta_round) == {}
    assert (await task_row(beta_round)).status == "PENDING"
    assert await counts(beta_round) == (1, 0, 0, 1)
    assert await animal_status(beta_adult) == "ACTIVE"


# ---------------------------------------------------------------------------
# Refusals and replays
# ---------------------------------------------------------------------------
async def test_a_sale_refused_after_the_round_step_leaves_the_round_as_it_was(
    client: httpx.AsyncClient,
) -> None:
    """The ledger cap is checked after the animal has left its rounds: 100 kg
    at Rs 2 crore per kg derives a price over the cap and the sale is refused
    (422). The whole status change rolls back: the animal is still ACTIVE,
    the 1-animal round has no exclusion and is still PENDING asking it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    (adult,) = await herd(client, headers, "ADULT", 1)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )

    refused = await leave(
        client,
        headers,
        adult,
        "SOLD",
        date(2026, 1, 12),
        sale_weight_kg=100.0,
        sale_price_per_kg=20_000_000.0,
    )

    assert refused.status_code == 422, refused.text
    assert await animal_status(adult) == "ACTIVE"
    assert await exclusions(ccpp) == {}
    closed = await task_row(ccpp)
    assert closed.status == "PENDING"
    assert closed.completed_by_id is None
    assert await counts(ccpp) == (1, 0, 0, 1)


async def test_a_replayed_departure_writes_one_exclusion_and_one_closure(
    client: httpx.AsyncClient,
) -> None:
    """The same sale sent twice with one Idempotency-Key (a tablet retrying a
    lost response) replays the first answer; a second sale without the key
    is refused (409). The round keeps one exclusion and one closure."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    (adult,) = await herd(client, headers, "ADULT", 1)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    keyed = headers | {"Idempotency-Key": "hfu-07-sale-replay"}
    payload = {"new_status": "SOLD", "date": "2026-01-12"}

    first = await client.post(f"/api/animals/{adult}/status", json=payload, headers=keyed)
    assert first.status_code == 200, first.text
    closed = await task_row(ccpp)
    assert closed.status == "DONE"
    replay = await client.post(f"/api/animals/{adult}/status", json=payload, headers=keyed)
    again = await leave(client, headers, adult, "CULLED", date(2026, 1, 13))

    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    assert again.status_code == 409, again.text
    rows = await exclusions(ccpp)
    assert set(rows) == {adult}
    assert rows[adult].reason == "Left the herd: sold on 2026-01-12"
    after = await task_row(ccpp)
    assert (after.status, after.completed_by_id, after.completed_at) == (
        "DONE",
        closed.completed_by_id,
        closed.completed_at,
    )
    assert await counts(ccpp) == (1, 1, 0, 0)


# ---------------------------------------------------------------------------
# Concurrency
# ---------------------------------------------------------------------------
async def test_two_simultaneous_deaths_close_their_shared_round_once(
    client: httpx.AsyncClient,
) -> None:
    """Adult C had the CCPP dose; A and B die at the same moment, each request
    holding its own animal and then the round task. Both commit, both leave
    the round, and the round closes DONE once, with C's dose kept."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 3)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    await dose_listed(client, headers, ccpp, [adults[2]], "CCPP")
    async with fresh_client() as first_client, fresh_client() as second_client:
        async with asyncio.timeout(30):
            first, second = await asyncio.gather(
                leave(first_client, headers, adults[0], "DEAD", date(2026, 1, 12)),
                leave(second_client, headers, adults[1], "DEAD", date(2026, 1, 12)),
            )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    rows = await exclusions(ccpp)
    assert set(rows) == {adults[0], adults[1]}
    assert {row.reason for row in rows.values()} == {"Left the herd: dead on 2026-01-12"}
    closed = await task_row(ccpp)
    assert closed.status == "DONE"
    assert closed.completed_by_id == await owner_user_id(farm_id)
    assert await counts(ccpp) == (3, 2, 1, 0)


async def test_two_simultaneous_deaths_in_a_recurring_round_spawn_one_successor(
    client: httpx.AsyncClient,
) -> None:
    """A recurring herd duty started as a round lists two adults, who die at
    once. Both departures take the farm's duty-queue mutex first, so they run
    one after the other: the second closes the round and exactly one next
    occurrence is created."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 2)
    series = "hfu-07-independent-series"
    recurring = await recurring_round(farm_id, series)
    async with fresh_client() as first_client, fresh_client() as second_client:
        async with asyncio.timeout(30):
            first, second = await asyncio.gather(
                leave(first_client, headers, adults[0], "DEAD", date(2026, 1, 12)),
                leave(second_client, headers, adults[1], "CULLED", date(2026, 1, 12)),
            )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert set(await exclusions(recurring)) == set(adults)
    rows = await series_rows(farm_id, series)
    assert rows[0].id == recurring
    assert [row.status for row in rows] == ["DONE", "PENDING"]


async def test_a_round_declared_while_the_departure_waits_is_left_too(
    client: httpx.AsyncClient,
) -> None:
    """A round is being declared (its snapshot holds the herd's KEY SHARE
    locks, uncommitted) when adult A is marked dead. The status change waits
    for A, and once the round commits with A as a target, the departure
    still finds it and leaves it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 3)

    declaring = get_sessionmaker()()
    try:
        task = Task(
            farm_id=farm_id,
            title=CCPP_TITLE.format(year=2026),
            title_key="ccpp_round",
            title_args={"year": 2026, "month": "January", "due_date": JANUARY.isoformat()},
            due_date=JANUARY,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        declaring.add(task)
        await declaring.flush()
        await ensure_round_snapshot(declaring, task, snapshot_day=JANUARY)
        declared = task.id
        async with fresh_client() as status_client:
            departing = asyncio.create_task(
                leave(status_client, headers, adults[0], "DEAD", date(2026, 1, 12))
            )
            try:
                await held_lock_waiters("transactionid")
                assert not departing.done()
                await declaring.commit()
                async with asyncio.timeout(20):
                    response = await departing
            finally:
                if not departing.done():
                    departing.cancel()
    finally:
        await declaring.rollback()
        await declaring.close()

    assert response.status_code == 200, response.text
    assert set(await targets(declared)) == set(adults)
    rows = await exclusions(declared)
    assert set(rows) == {adults[0]}
    assert rows[adults[0]].reason == "Left the herd: dead on 2026-01-12"
    assert (await task_row(declared)).status == "PENDING"
    assert await counts(declared) == (3, 1, 0, 2)


async def test_a_round_declared_while_the_departure_holds_the_animal_never_lists_it(
    client: httpx.AsyncClient,
) -> None:
    """Adult A's death holds A and waits for the CCPP round task another
    request holds. Meanwhile a deworming round is declared: its snapshot waits
    for A. When the holder lets go, the death commits first and the new
    round's snapshot sees A dead: it lists only the living adults."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 3)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )

    holder = get_sessionmaker()()
    running: list[asyncio.Task[object]] = []
    try:
        await holder.execute(select(Task.id).where(Task.id == ccpp).with_for_update())
        async with fresh_client() as status_client:
            try:
                departing = asyncio.create_task(
                    leave(status_client, headers, adults[0], "DEAD", date(2026, 1, 12))
                )
                running.append(departing)
                # The death holds A and waits for the round task before the
                # snapshot starts, so the snapshot then waits for A.
                await held_lock_waiters("transactionid")
                declaring = asyncio.create_task(
                    declare_round(
                        farm_id,
                        title_key="deworming_round",
                        title=DEWORM_TITLE,
                        snapshot_day=JANUARY,
                        category="DEWORMING",
                    )
                )
                running.append(declaring)
                await held_lock_waiters("transactionid", minimum=2)
                assert not departing.done()
                assert not declaring.done()
                await holder.commit()
                async with asyncio.timeout(20):
                    response = await departing
                    deworming = await declaring
            finally:
                for pending in running:
                    if not pending.done():
                        pending.cancel()
    finally:
        await holder.rollback()
        await holder.close()

    assert response.status_code == 200, response.text
    assert set(await exclusions(ccpp)) == {adults[0]}
    assert set(await targets(deworming)) == set(adults[1:])
    assert await exclusions(deworming) == {}


# ---------------------------------------------------------------------------
# Neighbouring round kinds
# ---------------------------------------------------------------------------
async def test_a_catch_up_round_closes_when_its_last_released_animal_leaves(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch sat out the January CCPP round in quarantine; its release
    issued a catch-up round listing its two animals (hfu-02). One is culled:
    the catch-up round leaves it and still asks the other. The other dies:
    the catch-up round has nothing left to ask and closes DONE."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=2)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    await dose_round(client, headers, ccpp, "CCPP", DOSE_DAY)
    assert (await task_row(ccpp)).status == "DONE"
    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)
    (catch_up,) = await catch_ups(farm_id)
    assert set(await targets(catch_up.id)) == set(arrivals)

    culled = await left(client, headers, arrivals[0], "CULLED")

    rows = await exclusions(catch_up.id)
    assert set(rows) == {arrivals[0]}
    assert rows[arrivals[0]].reason == reason_for("CULLED", str(culled["status_date"]))
    assert (await task_row(catch_up.id)).status == "PENDING"
    assert await counts(catch_up.id) == (2, 1, 0, 1)
    # The closed source round is history.
    assert await exclusions(ccpp) == {}

    await left(client, headers, arrivals[1], "DEAD")

    assert set(await exclusions(catch_up.id)) == set(arrivals)
    closed = await task_row(catch_up.id)
    assert closed.status == "DONE"
    assert closed.completed_by_id == await owner_user_id(farm_id)
    assert await counts(catch_up.id) == (2, 2, 0, 0)


async def test_a_two_kid_booster_round_keeps_asking_the_kid_that_lived(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sweep's January FMD booster round lists two kids with the same
    first FMD dose. One dies: the round leaves it and stays PENDING for the
    other, whose booster then closes the round. The dead kid's earlier FMD
    dose is not rewritten as round coverage."""
    headers, farm_id = await new_farm(client)
    kids: list[int] = []
    # health-07: FMD, PPR and Goat Pox at 4 months, FMD's booster 28 days on
    # (the 11 Dec dose's falls on 8 Jan, the last day of January's window).
    for tag in ("KID-LIVES", "KID-DIES"):
        kid_id = json_int(
            (await make_kid(client, headers, tag, sex="F", born=date(2025, 7, 1)))["id"]
        )
        for name in ("PPR", "Goat Pox"):
            await seed_dose(farm_id, kid_id, name, date(2025, 11, 3))
        # herd-round-deferrals-and-spacing re-baseline: the ET course ends on
        # 24 Dec (it was 1 and 26 Dec), outside the week before the 1 Jan
        # sweep: the one deferral rule holds FMD 7 days after an ET dose.
        await seed_dose(farm_id, kid_id, ET, date(2025, 11, 29))
        await seed_dose(farm_id, kid_id, ET, date(2025, 12, 24))
        await seed_dose(farm_id, kid_id, "FMD", date(2025, 12, 11))
        kids.append(kid_id)
    freeze_business_date(monkeypatch, JANUARY)
    await run_ensure(farm_id)
    booster = await booster_round(farm_id, "FMD", "January")
    assert booster is not None
    assert set(await targets(booster.id)) == set(kids)
    assert await counts(booster.id) == (2, 0, 0, 2)

    await left(client, headers, kids[1], "DEAD", date(2026, 1, 5))

    rows = await exclusions(booster.id)
    assert set(rows) == {kids[1]}
    assert rows[kids[1]].reason == "Left the herd: dead on 2026-01-05"
    assert (await task_row(booster.id)).status == "PENDING"
    assert await counts(booster.id) == (2, 1, 0, 1)
    async with get_sessionmaker()() as db:
        dead_coverage = list(
            (
                await db.execute(
                    select(HealthRoundCoverage.component).where(
                        HealthRoundCoverage.task_id == booster.id,
                        HealthRoundCoverage.animal_id == kids[1],
                    )
                )
            ).scalars()
        )
    assert dead_coverage == []

    await dose_listed(client, headers, booster.id, [kids[0]], "FMD", bucket="FEMALE_KIDS")

    closed = await task_row(booster.id)
    assert closed.status == "DONE"
    assert await counts(booster.id) == (2, 1, 1, 0)
