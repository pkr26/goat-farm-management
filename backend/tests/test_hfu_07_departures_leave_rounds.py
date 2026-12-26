"""hfu-07: an animal that dies, is sold or is culled leaves every open herd round.

Before the fix the status change skipped only the animal's own duties
(``Task.animal_id``). A herd round's targets kept the departed animal, the
round counted it as still owed, and nobody could record its dose any more: a
1-kid FMD booster round stayed PENDING after the kid died, overdue for ever
and feeding the overdue alerts.

The status change now excludes the animal from each PENDING herd-level
vaccination or deworming round that still asks it for a dose, attributed to
the person who recorded the departure, and closes a round with nothing left
to record, as the exclusion route does. A dose recorded before the animal
left stays on the round, and closed rounds are history.
"""

from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.main import create_app
from app.models import Animal, Farm, HealthRound, HealthRoundCoverage, HealthRoundExclusion, Task
from app.services.health_rounds import ensure_round_snapshot, open_round_task_ids
from app.services.tasks import lock_manual_task_queue
from app.utils import utcnow

from .conftest import owner_with_farm
from .test_cadence import (
    farm_tasks,
    freeze_business_date,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
)
from .test_health_03_independent import booster_round, new_farm
from .test_hfu_02_independent import (
    ARRIVAL,
    CCPP_TITLE,
    DEWORM_TITLE,
    ET,
    ET_HS_TITLE,
    HS,
    RELEASE_DUE,
    batch_animal_ids,
    counts,
    declare_round,
    dose_round,
    held_lock_waiters,
    owner_user_id,
    release,
    release_reason,
    round_components,
    targets,
    task_row,
    work_protocol,
)
from .test_tasks_extended import worker_headers
from .test_young_stock_course import make_kid, seed_dose
from .type_helpers import Headers, JsonObject, json_int

JANUARY = date(2026, 1, 1)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def depart(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, status: str
) -> JsonObject:
    """Record the departure on the farm's business date; return the animal."""
    response = await client.post(
        f"/api/animals/{animal_id}/status", json={"new_status": status}, headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


def left_reason(animal: JsonObject) -> str:
    return f"Left the herd: {str(animal['status']).lower()} on {animal['status_date']}"


async def exclusions(task_id: int) -> dict[int, HealthRoundExclusion]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundExclusion).where(HealthRoundExclusion.task_id == task_id)
            )
        ).scalars()
        return {row.animal_id: row for row in rows}


async def covered(task_id: int, animal_id: int) -> list[str]:
    async with get_sessionmaker()() as db:
        return sorted(
            (
                await db.execute(
                    select(HealthRoundCoverage.component).where(
                        HealthRoundCoverage.task_id == task_id,
                        HealthRoundCoverage.animal_id == animal_id,
                    )
                )
            ).scalars()
        )


async def rounds_still_asking(farm_id: int, animal_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return sorted(
            {
                *await open_round_task_ids(db, farm_id, [animal_id], "VACCINE"),
                *await open_round_task_ids(db, farm_id, [animal_id], "DEWORMING"),
            }
        )


async def herd(client: httpx.AsyncClient, headers: Headers, prefix: str, count: int) -> list[int]:
    return [
        json_int((await make_animal(client, headers, f"{prefix}-{index}"))["id"])
        for index in range(count)
    ]


async def dose_animals(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_ids: list[int],
    component: str,
    on: date,
    *,
    bucket: str = "FOUNDATION",
    event_type: str = "VACCINE",
) -> None:
    """Record one round component for some of a pen's listed animals."""
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": sorted(animal_ids),
            "type": event_type,
            "disease_target": component,
            "product_name": "Round dose",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text


# ---------------------------------------------------------------------------
# The spec scenarios
# ---------------------------------------------------------------------------
async def test_one_kid_fmd_booster_round_closes_done_when_the_kid_dies(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The finding's scenario: the sweep's January FMD booster round lists one
    kid (lone FMD dose 11 Dec, booster due 8 Jan, 28 days). The kid dies. The round
    leaves it, attributed to the owner who recorded the death, and closes DONE
    under the owner's name: nothing is left to record. Every other open round
    that listed the kid leaves it too (the January CCPP and deworming rounds
    did until cadence-jan27 removed them)."""
    headers, farm_id = await new_farm(client)
    kid = await make_kid(client, headers, "KID-FMD", sex="F", born=date(2025, 7, 1))
    kid_id = json_int(kid["id"])
    for name in ("PPR", "Goat Pox"):
        await seed_dose(farm_id, kid_id, name, date(2025, 11, 3))
    # herd-round-deferrals-and-spacing re-baseline: the ET course ends on
    # 24 Dec (it was 1 and 26 Dec), outside the week before the 1 Jan
    # sweep: the one deferral rule holds FMD 7 days after an ET dose.
    await seed_dose(farm_id, kid_id, ET, date(2025, 11, 29))
    await seed_dose(farm_id, kid_id, ET, date(2025, 12, 24))
    await seed_dose(farm_id, kid_id, "FMD", date(2025, 12, 11))
    freeze_business_date(monkeypatch, JANUARY)
    await run_ensure(farm_id)
    booster = await booster_round(farm_id, "FMD", "January")
    assert booster is not None
    assert await round_target_ids(booster.id) == [kid_id]
    assert await counts(booster.id) == (1, 0, 0, 1)
    asking = await rounds_still_asking(farm_id, kid_id)
    assert booster.id in asking

    dead = await depart(client, headers, kid_id, "DEAD")

    owner_id = await owner_user_id(farm_id)
    for task_id in asking:
        excluded = (await exclusions(task_id))[kid_id]
        assert excluded.reason == left_reason(dead)
        assert excluded.recorded_by_id == owner_id
    closed = await task_row(booster.id)
    assert closed.status == "DONE"
    assert closed.completed_by_id == owner_id
    assert await counts(booster.id) == (1, 1, 0, 0)
    assert await rounds_still_asking(farm_id, kid_id) == []
    # A later sweep does not reopen anything for the dead kid.
    freeze_business_date(monkeypatch, date(2026, 2, 1))
    await run_ensure(farm_id)
    assert await rounds_still_asking(farm_id, kid_id) == []


async def test_two_kid_round_with_one_kid_dosed_and_the_other_sold_closes(
    client: httpx.AsyncClient,
) -> None:
    """Kid A had the CCPP round's dose; kid B is sold. B leaves the round and
    the round closes DONE, attributed to the manager who recorded the sale.
    A's recorded dose stays on the round."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    manager_headers: Headers = {key: str(value) for key, value in manager.items()}
    kid_a = json_int((await make_kid(client, owner, "KID-A", sex="F", born=date(2025, 6, 1)))["id"])
    kid_b = json_int((await make_kid(client, owner, "KID-B", sex="F", born=date(2025, 6, 1)))["id"])
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    assert await round_target_ids(ccpp) == sorted([kid_a, kid_b])
    await dose_animals(
        client, owner, ccpp, [kid_a], "CCPP", date(2026, 1, 10), bucket="FEMALE_KIDS"
    )
    assert await counts(ccpp) == (2, 0, 1, 1)

    sold = await depart(client, manager_headers, kid_b, "SOLD")

    excluded = await exclusions(ccpp)
    assert set(excluded) == {kid_b}
    assert excluded[kid_b].reason == left_reason(sold)
    assert excluded[kid_b].recorded_by_id == manager_id
    closed = await task_row(ccpp)
    assert closed.status == "DONE"
    assert closed.completed_by_id == manager_id
    assert await counts(ccpp) == (2, 1, 1, 0)
    assert await covered(ccpp, kid_a) == ["CCPP"]


@pytest.mark.parametrize("status", ["DEAD", "SOLD", "CULLED"])
async def test_a_departure_leaves_every_open_round_and_the_rest_stay_asked(
    client: httpx.AsyncClient, status: str
) -> None:
    """A whole-herd vaccination round and a deworming round both list three
    adults. One leaves the herd: both rounds exclude it and stay PENDING, still
    asking the other two."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 3)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    deworming = await declare_round(
        farm_id,
        title_key="deworming_round",
        title=DEWORM_TITLE,
        snapshot_day=JANUARY,
        category="DEWORMING",
    )

    departed = await depart(client, headers, adults[0], status)

    owner_id = await owner_user_id(farm_id)
    for task_id in (ccpp, deworming):
        excluded = await exclusions(task_id)
        assert set(excluded) == {adults[0]}
        assert excluded[adults[0]].reason == left_reason(departed)
        assert excluded[adults[0]].recorded_by_id == owner_id
        assert (await task_row(task_id)).status == "PENDING"
        assert await counts(task_id) == (3, 1, 0, 2)
    # The rest of the herd is still asked, and dosing it closes the rounds.
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    await dose_round(
        client, headers, deworming, "Deworming", date(2026, 1, 10), event_type="DEWORMING"
    )
    for task_id in (ccpp, deworming):
        assert (await task_row(task_id)).status == "DONE"
        assert await counts(task_id) == (3, 1, 2, 0)


async def test_a_dose_given_before_leaving_stays_and_only_an_unfinished_round_excludes(
    client: httpx.AsyncClient,
) -> None:
    """The animal had the CCPP round's dose and only the ET half of the ET + HS
    round. When it dies the CCPP round keeps it as dosed (nothing was left to
    ask it); the ET + HS round can no longer give it HS and excludes it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 2)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    et_hs = await declare_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=JANUARY,
    )
    await dose_animals(client, headers, ccpp, [adults[0]], "CCPP", date(2026, 1, 10))
    await dose_animals(client, headers, et_hs, [adults[0]], ET, date(2026, 1, 10))
    assert await counts(ccpp) == (2, 0, 1, 1)
    assert await counts(et_hs) == (2, 0, 0, 3)

    dead = await depart(client, headers, adults[0], "DEAD")

    assert await exclusions(ccpp) == {}
    assert await counts(ccpp) == (2, 0, 1, 1)
    assert await covered(ccpp, adults[0]) == ["CCPP"]
    excluded = await exclusions(et_hs)
    assert set(excluded) == {adults[0]}
    assert excluded[adults[0]].reason == left_reason(dead)
    assert await counts(et_hs) == (2, 1, 0, 2)
    assert await covered(et_hs, adults[0]) == [ET]
    for task_id in (ccpp, et_hs):
        assert (await task_row(task_id)).status == "PENDING"
    assert await round_components(et_hs) == [ET, HS]


async def test_closed_rounds_are_untouched(client: httpx.AsyncClient) -> None:
    """A DONE round and a SKIPPED round that listed the animal are history:
    no exclusion is added and their closing record does not change."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 2)
    done = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    await dose_round(client, headers, done, "CCPP", date(2026, 1, 10))
    skipped = await declare_round(
        farm_id,
        title_key="deworming_round",
        title=DEWORM_TITLE,
        snapshot_day=JANUARY,
        category="DEWORMING",
    )
    async with get_sessionmaker()() as db:
        row = await db.get(Task, skipped)
        assert row is not None
        row.status = "SKIPPED"
        row.skipped_at = utcnow()
        row.skip_reason = "Vet postponed the round"
        await db.commit()
    before_done = await task_row(done)
    assert before_done.status == "DONE"

    await depart(client, headers, adults[0], "DEAD")

    assert await exclusions(done) == {}
    assert await exclusions(skipped) == {}
    after_done = await task_row(done)
    assert after_done.status == "DONE"
    assert after_done.completed_by_id == before_done.completed_by_id
    assert after_done.completed_at == before_done.completed_at
    after_skipped = await task_row(skipped)
    assert after_skipped.status == "SKIPPED"
    assert after_skipped.skip_reason == "Vet postponed the round"


async def test_a_released_batch_animal_leaves_its_rounds_and_its_empty_batch_duties_close(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A purchase batch's animal joined the open CCPP round on release. When the
    batch's last animal is culled it leaves that round (the round task locks
    come before the batch row the same status change then locks), the round
    stays open for the herd, and the batch has no duty left on the board."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    (adult,) = await herd(client, headers, "ADULT", 1)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=1)
    (arrival,) = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)
    assert (await targets(ccpp))[arrival].inclusion_reason == release_reason(batch_id)

    culled = await depart(client, headers, arrival, "CULLED")

    excluded = await exclusions(ccpp)
    assert set(excluded) == {arrival}
    assert excluded[arrival].reason == left_reason(culled)
    assert (await task_row(ccpp)).status == "PENDING"
    assert await counts(ccpp) == (2, 1, 0, 1)
    assert await rounds_still_asking(farm_id, adult) == [ccpp]
    assert [
        task.id
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.status == "PENDING"
    ] == []


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------
async def test_a_departure_waits_for_a_held_round_task_and_then_leaves_it(
    client: httpx.AsyncClient,
) -> None:
    """Another request (a dose for a different animal of the round) holds its
    animal and then the round's task row, as every round writer does. The
    status change waits for that task instead of skipping it, so the departed
    animal still leaves the round, and nothing deadlocks: the holder needs
    nothing the status change holds."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 3)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )

    holder = get_sessionmaker()()
    try:
        await holder.execute(select(Animal.id).where(Animal.id == adults[1]).with_for_update())
        await holder.execute(select(Task.id).where(Task.id == ccpp).with_for_update())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as status_client:
            departing = asyncio.create_task(
                status_client.post(
                    f"/api/animals/{adults[0]}/status",
                    json={"new_status": "DEAD"},
                    headers=headers,
                )
            )
            try:
                await held_lock_waiters("transactionid")
                assert not departing.done()
                await holder.commit()
                async with asyncio.timeout(20):
                    response = await departing
            finally:
                if not departing.done():
                    departing.cancel()
    finally:
        await holder.rollback()
        await holder.close()

    assert response.status_code == 200, response.text
    assert set(await exclusions(ccpp)) == {adults[0]}
    assert await counts(ccpp) == (3, 1, 0, 2)


async def test_a_concurrent_dose_and_death_in_overlapping_rounds_both_commit(
    client: httpx.AsyncClient,
) -> None:
    """A CCPP dose for two adults (which locks them, then the CCPP and ET + HS
    rounds it may credit) and the third adult's death (which locks it, then the
    same two rounds) run at once. Both take the round tasks in ascending id
    after their own animals, so both commit."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 3)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY
    )
    et_hs = await declare_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=JANUARY,
    )
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as dose_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as status_client,
    ):
        async with asyncio.timeout(30):
            dosed, died = await asyncio.gather(
                dose_client.post(
                    "/api/health/events",
                    json={
                        "scope": "bucket",
                        "bucket": "FOUNDATION",
                        "expected_animal_ids": sorted(adults[1:]),
                        "type": "VACCINE",
                        "disease_target": "CCPP",
                        "product_name": "Round dose",
                        "task_id": ccpp,
                        "date": "2026-01-10",
                    },
                    headers=headers,
                ),
                status_client.post(
                    f"/api/animals/{adults[0]}/status",
                    json={"new_status": "DEAD"},
                    headers=headers,
                ),
            )
    assert dosed.status_code == 201, dosed.text
    assert died.status_code == 200, died.text
    assert set(await exclusions(ccpp)) == {adults[0]}
    assert set(await exclusions(et_hs)) == {adults[0]}
    assert (await task_row(ccpp)).status == "DONE"
    assert (await task_row(et_hs)).status == "PENDING"
    assert await counts(et_hs) == (3, 1, 0, 4)


async def test_a_recurring_round_a_departure_closes_spawns_its_successor_under_the_mutex(
    client: httpx.AsyncClient,
) -> None:
    """A manager's own recurring herd duty ("CCPP booster for the herd",
    every 180 days) started as a round lists one animal. Its death closes the
    round, which spawns the next occurrence, so the status change first takes
    the farm's manual-duty queue mutex, like every other transition that adds
    a duty (FARM -> ANIMAL -> TASK)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    (adult,) = await herd(client, headers, "ADULT", 1)
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="CCPP booster for the herd",
            due_date=JANUARY,
            category="VACCINE",
            status="PENDING",
            auto_generated=False,
            recur_days=180,
            recurring_series_id="hfu-07-herd-ccpp",
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=JANUARY)
        await db.commit()
        recurring = task.id
    assert await round_target_ids(recurring) == [adult]

    starter = get_sessionmaker()()
    try:
        farm = await starter.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(starter, farm)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as status_client:
            departing = asyncio.create_task(
                status_client.post(
                    f"/api/animals/{adult}/status",
                    json={"new_status": "DEAD"},
                    headers=headers,
                )
            )
            try:
                await held_lock_waiters("advisory")
                assert not departing.done()
                await starter.commit()
                async with asyncio.timeout(20):
                    response = await departing
            finally:
                if not departing.done():
                    departing.cancel()
    finally:
        await starter.rollback()
        await starter.close()

    assert response.status_code == 200, response.text
    closed = await task_row(recurring)
    assert closed.status == "DONE"
    async with get_sessionmaker()() as db:
        successors = list(
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.recurring_series_id == closed.recurring_series_id,
                        Task.id != recurring,
                    )
                )
            ).scalars()
        )
        assert [row.status for row in successors] == ["PENDING"]
        assert await db.get(HealthRound, successors[0].id) is None


async def test_a_departure_with_no_round_takes_no_queue_mutex(client: httpx.AsyncClient) -> None:
    """An animal no open recurring round lists does not wait for the farm's
    manual-duty queue: a sale is never held up by a cadence sweep."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 2)
    await declare_round(farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=JANUARY)
    starter = get_sessionmaker()()
    try:
        farm = await starter.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(starter, farm)
        async with asyncio.timeout(20):
            sold = await client.post(
                f"/api/animals/{adults[0]}/status", json={"new_status": "SOLD"}, headers=headers
            )
        assert sold.status_code == 200, sold.text
    finally:
        await starter.rollback()
        await starter.close()
