"""hfu-17 independent verification: a quarantine animal the vet orders onto a
herd round is not dosed twice, or falsely recorded, by its batch protocol duty.

These cases aim at what the implementer's own file leaves open: the deworming
and FMD duties, the batch-first order, rows that must carry no batch marker
(excluded, departed, released, another batch), a review read before the round
dose, the empty close replayed and repeated, the ET + Tetanus duty when every
animal already had ET, the purchase-day boundary, and tenancy.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select, update

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Task, Transaction, VaccineTemplate
from app.services.health_rounds import ensure_round_snapshot
from app.utils import today

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import farm_tasks, purchase_batch
from .test_health_extended import make_animal as make_herd_animal
from .type_helpers import Headers, json_int

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
# Day N of the protocol falls due on arrival + N - 1: 35 days after arrival
# (quarantine-v2 round A, repair 1: S1) the day-4 drench and ET + TT dose 1
# and the day-11 PPR, Goat Pox and FMD dose 1 steps are due and the day-39
# FMD booster is three days ahead. The scene records the day-4 drench first
# (S2, S3: a goat in batch quarantine takes no PPR, Goat Pox, FMD, HS or CCPP,
# nor a herd round's addition, while her quarantine drench is owed).
ARRIVED_DAYS_AGO = 35


class Scene:
    def __init__(
        self,
        headers: Headers,
        farm_id: int,
        round_id: int,
        batch_id: int,
        arrived: date,
        animals: list[int],
        tags: dict[int, str],
        duties: dict[str, Task],
    ) -> None:
        self.headers = headers
        self.farm_id = farm_id
        self.round_id = round_id
        self.batch_id = batch_id
        self.arrived = arrived
        self.animals = animals
        self.tags = tags
        self.duties = duties


async def seed_round(headers: Headers, title: str, category: str = "VACCINE") -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=int(headers["X-Farm-Id"]),
            title=title,
            due_date=today(),
            status="PENDING",
            category=category,
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task)
        await db.commit()
        return task.id


async def batch_members(batch_id: int) -> tuple[list[int], dict[int, str]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Animal.id, Animal.tag_number)
                .where(Animal.purchase_batch_id == batch_id)
                .order_by(Animal.id)
            )
        ).all()
    return [row[0] for row in rows], {row[0]: row[1] for row in rows}


async def batch_duties(farm_id: int, batch_id: int) -> dict[str, Task]:
    return {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key is not None
    }


async def add_to_round(
    client: httpx.AsyncClient, headers: Headers, round_id: int, animal_ids: list[int]
) -> None:
    added = await client.post(
        f"/api/health/rounds/{round_id}/targets",
        json={
            "animal_ids": animal_ids,
            "reason": "Vet ordered it: outbreak in the next village",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert added.status_code == 200, added.text


async def scene(
    client: httpx.AsyncClient,
    round_title: str,
    *,
    count: int = 3,
    add: int = 1,
    category: str = "VACCINE",
    email: str = "owner@farm.in",
    farm_name: str = "Alpha Farm",
    arrived_days_ago: int = ARRIVED_DAYS_AGO,
    drench_on_day: int | None = 4,
) -> Scene:
    headers = await owner_with_farm(client, email=email, farm_name=farm_name)
    farm_id = int(headers["X-Farm-Id"])
    await make_herd_animal(client, headers, tag="HERD-1")
    round_id = await seed_round(headers, round_title, category)
    arrived = today() - timedelta(days=arrived_days_ago)
    # herd-round-deferrals-and-spacing re-baseline: bought males, whom no
    # pregnancy rule leaves off the batch's or the round's vaccine (a bought
    # doe may be in kid: no goat pox, register CAL-GOAT-POX).
    batch_id = await purchase_batch(client, headers, arrived, count=count, sex="M")
    if drench_on_day is not None:
        await seed_quarantine_drench(batch_id, on=arrived + timedelta(days=drench_on_day - 1))
    animals, tags = await batch_members(batch_id)
    if add:
        await add_to_round(client, headers, round_id, animals[:add])
    return Scene(
        headers,
        farm_id,
        round_id,
        batch_id,
        arrived,
        animals,
        tags,
        await batch_duties(farm_id, batch_id),
    )


async def round_rows(client: httpx.AsyncClient, s: Scene) -> dict[int, dict[str, Any]]:
    read = await client.get(f"/api/health/rounds/{s.round_id}", headers=s.headers)
    assert read.status_code == 200, read.text
    return {row["animal_id"]: row for row in read.json()["targets"]}


def batch_markers(row: dict[str, Any]) -> list[tuple[int, str, bool]]:
    return [
        (item["task_id"], item["component"], item["combined"])
        for item in row["also_asked_by"]
        if item["kind"] == "batch"
    ]


async def round_pen_review(client: httpx.AsyncClient, s: Scene, component: str) -> httpx.Response:
    return await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "task_id": s.round_id,
            "round_component": component,
        },
        headers=s.headers,
    )


async def record_through_round(
    client: httpx.AsyncClient, s: Scene, component: str, *, event_type: str = "VACCINE"
) -> list[int]:
    reviewed = await round_pen_review(client, s, component)
    assert reviewed.status_code == 200, reviewed.text
    written = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": reviewed.json()["target_animal_ids"],
            "type": event_type,
            "disease_target": component,
            "schedule_template_name": component,
            "task_id": s.round_id,
            "date": today().isoformat(),
        },
        headers=s.headers,
    )
    assert written.status_code == 201, written.text
    return sorted(json_int(row["animal_id"]) for row in written.json())


async def duty_review(client: httpx.AsyncClient, s: Scene, duty: Task) -> httpx.Response:
    return await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": s.batch_id, "task_id": duty.id},
        headers=s.headers,
    )


async def record_duty(
    client: httpx.AsyncClient,
    s: Scene,
    duty: Task,
    expected: list[int],
    *,
    headers: Headers | None = None,
    **extra: object,
) -> httpx.Response:
    return await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": s.batch_id,
            "expected_animal_ids": expected,
            "type": duty.category,
            "product_name": "Protocol dose",
            "task_id": duty.id,
            "date": today().isoformat(),
            **extra,
        },
        headers=headers if headers is not None else s.headers,
    )


async def camp_dose(
    client: httpx.AsyncClient, s: Scene, animal_id: int, template: str, on: date
) -> None:
    written = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "DEWORMING" if template == "Deworming" else "VACCINE",
            "product_name": "Department camp dose",
            "schedule_template_name": template,
            "date": on.isoformat(),
        },
        headers=s.headers,
    )
    assert written.status_code == 201, written.text


async def dose_count(animal_id: int, template: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .join(VaccineTemplate, VaccineTemplate.id == HealthEvent.schedule_template_id)
                    .where(HealthEvent.animal_id == animal_id, VaccineTemplate.name == template)
                )
            ).scalar_one()
        )


async def status_of(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def event_total(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .where(HealthEvent.farm_id == farm_id)
                )
            ).scalar_one()
        )


async def ledger_total(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Transaction)
                    .where(Transaction.farm_id == farm_id)
                )
            ).scalar_one()
        )


# ---------------------------------------------------------------------------
# Deworming and FMD: the other single-programme duties
# ---------------------------------------------------------------------------
async def test_a_deworming_round_dose_leaves_the_animal_out_of_the_day4_deworm_duty(
    client: httpx.AsyncClient,
) -> None:
    """Re-baselined by quarantine-v2 round A, repair 1 (S7, Q18 (1)): the day-4
    quarantine drench keeps a goat drenched through the round on its list and
    marks her (the four drug groups are always given); only a full
    combination since arrival would leave her out."""
    s = await scene(
        client, "Deworming round (May 2025) — adults", category="DEWORMING", drench_on_day=None
    )
    first, second, third = s.animals
    deworm = s.duties["quarantine_deworm"]
    assert deworm.status == "PENDING"

    rows = await round_rows(client, s)
    assert batch_markers(rows[first]) == [(deworm.id, "Deworming", False)]
    marker = rows[first]["also_asked_by"][0]
    assert marker["due_date"] == deworm.due_date.isoformat()
    assert marker["title_key"] == "quarantine_deworm"

    assert await record_through_round(client, s, "Deworming", event_type="DEWORMING") == [first]
    assert (await round_rows(client, s))[first]["also_asked_by"] == []

    review = await duty_review(client, s, deworm)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [first, second, third]
    assert [
        (row["animal_id"], row["component"], row["left_out"]) for row in body["already_dosed"]
    ] == [(first, "Deworming", False)]
    written = await record_duty(client, s, deworm, [first, second, third])
    assert written.status_code == 201, written.text
    assert await status_of(deworm.id) == "DONE"
    assert [await dose_count(animal_id, "Deworming") for animal_id in s.animals] == [2, 1, 1]


async def test_the_fmd_marker_names_the_day40_duty_before_it_falls_due(
    client: httpx.AsyncClient,
) -> None:
    """Re-baselined by quarantine-v2 round A, repair 1 (S1, S2, S3): FMD dose
    1 is the day-11 step, here one day ahead (the batch arrived 9 days ago);
    the drench was given on day 2, so the vet's addition on day 10 is clear of
    the drench spacing."""
    s = await scene(
        client, "FMD round (September 2025)", add=0, arrived_days_ago=9, drench_on_day=2
    )
    first, second, third = s.animals
    fmd = s.duties["quarantine_fmd_vaccine"]
    assert fmd.due_date > today()
    # herd-round-deferrals-and-spacing re-baseline: the ET + TT dose 1 step,
    # overdue here, is closed before the vet's addition: while it stays
    # pending the one deferral rule holds every arrival's FMD until 7 days
    # after it (register CAL-FMD), on the round too, and a deferred unit is
    # not asked.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == s.duties["quarantine_et_dose1"].id)
            .values(status="DONE", completed_at=func.now())
        )
        await db.commit()
    await add_to_round(client, s.headers, s.round_id, [first])

    rows = await round_rows(client, s)
    assert batch_markers(rows[first]) == [(fmd.id, "FMD", False)]
    assert rows[first]["also_asked_by"][0]["due_date"] == fmd.due_date.isoformat()

    assert await record_through_round(client, s, "FMD") == [first]
    review = await duty_review(client, s, fmd)
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [second, third]
    assert [row["animal_id"] for row in review.json()["already_dosed"]] == [first]
    # Not due yet: the writer still refuses it, as before.
    early = await record_duty(client, s, fmd, [second, third])
    assert early.status_code == 409, early.text
    assert await status_of(fmd.id) == "PENDING"
    assert await dose_count(first, "FMD") == 1


# ---------------------------------------------------------------------------
# Ordering: the batch duty first
# ---------------------------------------------------------------------------
async def test_the_batch_duty_recorded_first_covers_the_round_and_leaves_no_marker(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)")
    first = s.animals[0]
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]

    review = await duty_review(client, s, goat_pox)
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == s.animals
    assert review.json()["already_dosed"] == []
    written = await record_duty(client, s, goat_pox, s.animals)
    assert written.status_code == 201, written.text
    assert await status_of(goat_pox.id) == "DONE"

    row = (await round_rows(client, s))[first]
    assert "Goat Pox" in row["covered_components"]
    assert row["also_asked_by"] == []
    # The round has nothing left to give it: its pen review lists nobody.
    pen = await round_pen_review(client, s, "Goat Pox")
    assert pen.status_code in (200, 400), pen.text
    if pen.status_code == 200:
        assert first not in pen.json()["target_animal_ids"]
    assert await dose_count(first, "Goat Pox") == 1


# ---------------------------------------------------------------------------
# Rows that must carry no batch marker
# ---------------------------------------------------------------------------
async def test_no_batch_marker_for_an_excluded_departed_or_released_target(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)", count=4, add=4)
    kept, excluded, departed, released = s.animals
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]

    rows = await round_rows(client, s)
    assert [batch_markers(rows[animal_id]) for animal_id in s.animals] == [
        [(goat_pox.id, "Goat Pox", False)]
    ] * 4

    refused = await client.post(
        f"/api/health/rounds/{s.round_id}/exclusions",
        json={"animal_ids": [excluded], "reason": "Weak and off feed on the round day"},
        headers=s.headers,
    )
    assert refused.status_code == 200, refused.text
    died = await client.post(
        f"/api/animals/{departed}/status", json={"new_status": "DEAD"}, headers=s.headers
    )
    assert died.status_code == 200, died.text
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == released).values(current_bucket="FOUNDATION")
        )
        await db.commit()

    rows = await round_rows(client, s)
    assert batch_markers(rows[kept]) == [(goat_pox.id, "Goat Pox", False)]
    # Each stays a listed target of the round, with no batch duty named.
    assert {excluded, released} <= set(rows)
    assert rows[excluded]["exclusion_reason"]
    for animal_id in (excluded, departed, released):
        if animal_id in rows:
            assert batch_markers(rows[animal_id]) == [], animal_id
    # The batch duty itself now lists only the two still in quarantine.
    review = await duty_review(client, s, goat_pox)
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [kept, excluded]
    assert review.json()["already_dosed"] == []


async def test_no_batch_marker_without_a_batch_or_on_a_closed_round(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)")
    first = s.animals[0]
    # Entered straight into QUARANTINE with no purchase batch: no protocol.
    loose = await make_herd_animal(client, s.headers, tag="LOOSE-Q", bucket="QUARANTINE")
    added = await client.post(
        f"/api/health/rounds/{s.round_id}/targets",
        json={"animal_ids": [loose["id"]], "reason": "Bought alone at the shandy"},
        headers=s.headers,
    )
    assert added.status_code == 200, added.text
    rows = await round_rows(client, s)
    assert rows[json_int(loose["id"])]["also_asked_by"] == []
    assert len(batch_markers(rows[first])) == 1

    skipped = await client.post(
        f"/api/tasks/{s.round_id}/skip",
        json={"reason": "Vet postponed the round: rain"},
        headers=s.headers,
    )
    assert skipped.status_code == 200, skipped.text
    rows = await round_rows(client, s)
    assert rows[first]["also_asked_by"] == []


async def test_a_second_batch_is_reviewed_and_marked_on_its_own_doses(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)", add=0)
    other_batch = await purchase_batch(client, s.headers, s.arrived, count=2, sex="M")
    await seed_quarantine_drench(other_batch, on=s.arrived + timedelta(days=3))
    others, _tags = await batch_members(other_batch)
    other_duties = await batch_duties(s.farm_id, other_batch)
    await add_to_round(client, s.headers, s.round_id, [others[0]])

    rows = await round_rows(client, s)
    assert batch_markers(rows[others[0]]) == [
        (other_duties["quarantine_goat_pox_vaccine"].id, "Goat Pox", False)
    ]
    assert await record_through_round(client, s, "Goat Pox") == [others[0]]

    mine = await duty_review(client, s, s.duties["quarantine_goat_pox_vaccine"])
    assert mine.status_code == 200, mine.text
    assert mine.json()["target_animal_ids"] == s.animals
    assert mine.json()["already_dosed"] == []

    theirs = await client.post(
        PREVIEW,
        json={
            "scope": "batch",
            "purchase_batch_id": other_batch,
            "task_id": other_duties["quarantine_goat_pox_vaccine"].id,
        },
        headers=s.headers,
    )
    assert theirs.status_code == 200, theirs.text
    assert theirs.json()["target_animal_ids"] == [others[1]]
    assert [row["animal_id"] for row in theirs.json()["already_dosed"]] == [others[0]]


# ---------------------------------------------------------------------------
# The writer: a review read before the round dose
# ---------------------------------------------------------------------------
async def test_a_review_read_before_the_round_dose_is_stale_at_the_writer(
    client: httpx.AsyncClient,
) -> None:
    """The batch duty's review was opened, then the vet's round dose was
    recorded for B9-0001: submitting that older review would dose it again."""
    s = await scene(client, "Goat Pox round (2025)")
    first, second, third = s.animals
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]

    before = await duty_review(client, s, goat_pox)
    assert before.status_code == 200, before.text
    assert before.json()["target_animal_ids"] == s.animals
    assert await record_through_round(client, s, "Goat Pox") == [first]

    stale = await record_duty(client, s, goat_pox, before.json()["target_animal_ids"])
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "STALE_STATE_CONFLICT"
    assert await status_of(goat_pox.id) == "PENDING"
    assert await dose_count(first, "Goat Pox") == 1

    again = await duty_review(client, s, goat_pox)
    assert again.status_code == 200, again.text
    assert again.json()["target_animal_ids"] == [second, third]
    written = await record_duty(client, s, goat_pox, again.json()["target_animal_ids"])
    assert written.status_code == 201, written.text
    assert [await dose_count(animal_id, "Goat Pox") for animal_id in s.animals] == [1, 1, 1]


async def test_mixed_round_and_camp_doses_leave_out_each_dosed_animal_once(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)", count=4)
    first, second, third, fourth = s.animals
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]
    assert await record_through_round(client, s, "Goat Pox") == [first]
    # A camp dose on the purchase day itself counts (on or after arrival),
    # and an animal dosed twice since arrival is listed once, latest date.
    await camp_dose(client, s, second, "Goat Pox", s.arrived)
    await camp_dose(client, s, second, "Goat Pox", today() - timedelta(days=5))

    review = await duty_review(client, s, goat_pox)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [third, fourth]
    dosed = [(row["animal_id"], row["date"], row["left_out"]) for row in body["already_dosed"]]
    assert dosed == [
        (first, today().isoformat(), True),
        (second, (today() - timedelta(days=5)).isoformat(), True),
    ]

    for wrong in ([second, third, fourth], [fourth], [first, second, third, fourth]):
        refused = await record_duty(client, s, goat_pox, wrong)
        assert refused.status_code == 409, (wrong, refused.text)
        assert refused.json()["code"] == "STALE_STATE_CONFLICT"
    written = await record_duty(client, s, goat_pox, [third, fourth])
    assert written.status_code == 201, written.text
    assert await status_of(goat_pox.id) == "DONE"
    assert [await dose_count(animal_id, "Goat Pox") for animal_id in s.animals] == [1, 2, 1, 1]


async def test_a_dose_the_day_before_arrival_never_leaves_an_animal_out(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)", add=0)
    first = s.animals[0]
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]
    seller = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": first,
            "type": "VACCINE",
            "product_name": "Seller's card",
            "schedule_template_name": "Goat Pox",
            "date": (s.arrived - timedelta(days=1)).isoformat(),
            "given_before_purchase": True,
        },
        headers=s.headers,
    )
    assert seller.status_code == 201, seller.text
    review = await duty_review(client, s, goat_pox)
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == s.animals
    assert review.json()["already_dosed"] == []


# ---------------------------------------------------------------------------
# The empty close
# ---------------------------------------------------------------------------
async def test_the_empty_close_replays_once_writes_nothing_and_never_reopens(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)", count=2, add=2)
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]
    assert await record_through_round(client, s, "Goat Pox") == s.animals
    events_before = await event_total(s.farm_id)
    ledger_before = await ledger_total(s.farm_id)

    keyed = s.headers | {"Idempotency-Key": "hfu17-close-goat-pox"}
    closed = await record_duty(client, s, goat_pox, [], headers=keyed)
    assert closed.status_code == 201, closed.text
    assert closed.json() == []
    replay = await record_duty(client, s, goat_pox, [], headers=keyed)
    assert replay.status_code == 201, replay.text
    assert replay.json() == []
    assert await status_of(goat_pox.id) == "DONE"

    # Without the key it is a new request against a closed duty: refused.
    again = await record_duty(client, s, goat_pox, [])
    assert again.status_code == 409, again.text
    # And a full set cannot reopen it either.
    full = await record_duty(client, s, goat_pox, s.animals)
    assert full.status_code == 409, full.text
    assert await event_total(s.farm_id) == events_before
    assert await ledger_total(s.farm_id) == ledger_before
    assert [await dose_count(animal_id, "Goat Pox") for animal_id in s.animals] == [1, 1]
    review = await duty_review(client, s, goat_pox)
    assert review.status_code == 409, review.text


async def test_an_empty_set_still_never_records_an_unlinked_or_round_set(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)", count=2, add=2)
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]
    assert await record_through_round(client, s, "Goat Pox") == s.animals

    unlinked = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": s.batch_id,
            "expected_animal_ids": [],
            "type": "VACCINE",
            "product_name": "Goat Pox",
            "schedule_template_name": "Goat Pox",
        },
        headers=s.headers,
    )
    assert unlinked.status_code == 409, unlinked.text
    assert unlinked.json()["code"] == "LIFECYCLE_CONFLICT"

    round_empty = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": [],
            "type": "VACCINE",
            "disease_target": "Goat Pox",
            "schedule_template_name": "Goat Pox",
            "task_id": s.round_id,
        },
        headers=s.headers,
    )
    assert round_empty.status_code == 409, round_empty.text
    assert round_empty.json()["code"] == "LIFECYCLE_CONFLICT"

    # The duty linked, but scoped to the pen instead of its batch.
    pen_scoped = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": [],
            "type": "VACCINE",
            "product_name": "Protocol dose",
            "task_id": goat_pox.id,
        },
        headers=s.headers,
    )
    assert pen_scoped.status_code in (409, 422), pen_scoped.text
    # The PPR duty nobody had: its empty set is refused.
    ppr_empty = await record_duty(client, s, s.duties["quarantine_ppr_vaccine"], [])
    assert ppr_empty.status_code == 409, ppr_empty.text
    assert ppr_empty.json()["code"] == "LIFECYCLE_CONFLICT"
    assert await status_of(s.duties["quarantine_ppr_vaccine"].id) == "PENDING"
    assert await status_of(goat_pox.id) == "PENDING"


# ---------------------------------------------------------------------------
# ET + Tetanus
# ---------------------------------------------------------------------------
async def test_the_et_tetanus_duty_never_closes_empty_when_every_animal_had_et(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "ET + HS pre-monsoon round (2025)", count=2, add=2)
    et_tt = s.duties["quarantine_et_dose1"]
    assert await record_through_round(client, s, ET) == s.animals

    review = await duty_review(client, s, et_tt)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == s.animals
    assert [
        (row["animal_id"], row["component"], row["left_out"]) for row in body["already_dosed"]
    ] == [
        (s.animals[0], ET, False),
        (s.animals[1], ET, False),
    ]
    empty = await record_duty(client, s, et_tt, [])
    assert empty.status_code == 409, empty.text
    assert empty.json()["code"] == "LIFECYCLE_CONFLICT"
    part = await record_duty(client, s, et_tt, [s.animals[1]])
    assert part.status_code == 409, part.text
    assert await status_of(et_tt.id) == "PENDING"


async def test_an_hs_only_round_dose_leaves_the_et_tetanus_duty_alone(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "ET + HS pre-monsoon round (2025)")
    first = s.animals[0]
    et_tt = s.duties["quarantine_et_dose1"]

    pen = await round_pen_review(client, s, HS)
    assert pen.status_code == 200, pen.text
    assert pen.json()["target_animal_ids"] == [first]
    # No batch duty gives HS: the HS review names none.
    assert pen.json()["target_animal_also_asked_by"] == [[]]
    et_pen = await round_pen_review(client, s, ET)
    assert et_pen.status_code == 200, et_pen.text
    assert [
        [(item["kind"], item["task_id"], item["combined"]) for item in row]
        for row in et_pen.json()["target_animal_also_asked_by"]
    ] == [[("batch", et_tt.id, True)]]

    assert await record_through_round(client, s, HS) == [first]
    row = (await round_rows(client, s))[first]
    assert batch_markers(row) == [(et_tt.id, ET, True)]

    review = await duty_review(client, s, et_tt)
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == s.animals
    assert review.json()["already_dosed"] == []
    written = await record_duty(client, s, et_tt, s.animals)
    assert written.status_code == 201, written.text
    # The batch dose credits the round's ET for the added animal.
    row = (await round_rows(client, s))[first]
    assert ET in row["covered_components"]
    assert row["also_asked_by"] == []


async def test_a_combined_et_hs_record_through_the_round_marks_the_et_tetanus_review(
    client: httpx.AsyncClient,
) -> None:
    """One bivalent ET + HS dose recorded through the round (no template
    picked): the ET + Tetanus duty still lists the animal, marked."""
    s = await scene(client, "ET + HS pre-monsoon round (2025)")
    first = s.animals[0]
    et_tt = s.duties["quarantine_et_dose1"]
    reviewed = await round_pen_review(client, s, ET)
    assert reviewed.status_code == 200, reviewed.text
    written = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": reviewed.json()["target_animal_ids"],
            "type": "VACCINE",
            "disease_target": "ET + HS",
            "product_name": "Bivalent ET + HS",
            "task_id": s.round_id,
            "date": today().isoformat(),
        },
        headers=s.headers,
    )
    assert written.status_code == 201, written.text
    row = (await round_rows(client, s))[first]
    assert sorted(row["covered_components"]) == sorted([ET, HS])
    assert row["also_asked_by"] == []

    review = await duty_review(client, s, et_tt)
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == s.animals
    assert [(item["animal_id"], item["left_out"]) for item in review.json()["already_dosed"]] == [
        (first, False)
    ]


# ---------------------------------------------------------------------------
# Tenancy
# ---------------------------------------------------------------------------
async def test_another_farm_cannot_review_or_close_this_batch_duty(
    client: httpx.AsyncClient,
) -> None:
    s = await scene(client, "Goat Pox round (2025)", count=2, add=2)
    goat_pox = s.duties["quarantine_goat_pox_vaccine"]
    assert await record_through_round(client, s, "Goat Pox") == s.animals

    intruder = await owner_with_farm(client, email="other@farm.in", farm_name="Other Farm")
    peek = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": s.batch_id, "task_id": goat_pox.id},
        headers=intruder,
    )
    assert peek.status_code in (400, 404, 409), peek.text
    assert "already_dosed" not in peek.text or peek.json().get("already_dosed") == []
    closing = await record_duty(client, s, goat_pox, [], headers=intruder)
    assert closing.status_code in (400, 404, 409, 422), closing.text
    assert await status_of(goat_pox.id) == "PENDING"
    read = await client.get(f"/api/health/rounds/{s.round_id}", headers=intruder)
    assert read.status_code == 404, read.text
