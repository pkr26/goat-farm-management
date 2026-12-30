"""Independent tests for breeding-01 (be-breeding-kidding-1,
domain-osmanabadi-telangana-4).

POST /api/breeding/unrecorded-service records a pregnancy from an off-farm or
unrecorded service (a doe bought in kid at the Nizamabad shandy, or covered by
the seller's or a neighbour's buck) as CONFIRMED_PREGNANT from an estimated
service date. These cases aim at what the implementer's own suite leaves
open: replays, tenancy, the exact boundaries of every date rule, the new
lifecycle edges from RESTING / FEMALE_KIDS / BREEDING, the quarantine release
(atomicity, the walk through the pen moves it schedules, a stillborn litter,
the last kid dying), the feeding overlay in quarantine, the database CHECKs
and the migration over realistic legacy rows in both directions.

Every case goes through the HTTP API except where a database shape or a
service-level idempotency is the thing under test. Dates are offsets from the
farm's own calendar day, so every assertion is relative and deterministic.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db import get_engine, get_sessionmaker
from app.main import create_app
from app.models import Animal, BreedingRecord, BucketMove, Farm, Task
from app.models.feed_rules import creep_band_label, creep_daily_kg
from app.services.breeding import (
    record_unrecorded_service_pregnancy,
    schedule_remaining_pregnancy_moves,
)
from app.services.health import place_movement_restriction
from app.services.kidding import KidSpec, record_kidding
from app.utils import today, utcnow

from .conftest import BACKEND_DIR, owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .test_breeding_extended import (
    fail_cycle,
    kid_on_ekd,
    make_animal,
    make_breeding,
    make_buck,
    make_doe,
    move_to,
    post_kidding,
    pregnant_doe,
    set_status,
    worker_headers,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ENDPOINT = "/api/breeding/unrecorded-service"
GESTATION = 150
MIGRATION_FILE = "b3d5f7a9c1e4_unrecorded_service_pregnancies.py"


def iso(day: date) -> str:
    return day.isoformat()


# ---------------------------------------------------------------------------
# Helpers (API first; direct reads only to inspect stored rows)
# ---------------------------------------------------------------------------
async def buy_batch(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_date: date,
    *,
    count: int = 1,
    sex: str = "F",
) -> tuple[int, list[int]]:
    """A real purchase batch: adult animals in QUARANTINE plus its protocol."""
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": iso(batch_date),
            "supplier": "Nizamabad weekly shandy",
            "count": count,
            "sex": sex,
            "avg_age_months": 24,
            "create_animals": True,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    batch_id = json_int(json_object(resp.json())["id"])
    async with get_sessionmaker()() as db:
        ids = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    assert len(ids) == count
    return batch_id, ids


async def post_pregnancy(
    client: httpx.AsyncClient,
    headers: Headers,
    doe_id: int,
    estimate: date,
    confirmed_on: date,
    **extra: object,
) -> httpx.Response:
    body: dict[str, object] = {
        "doe_id": doe_id,
        "estimated_service_date": iso(estimate),
        "confirmed_on": iso(confirmed_on),
    } | extra
    return await client.post(ENDPOINT, json=body, headers=headers)


async def pregnancy(
    client: httpx.AsyncClient,
    headers: Headers,
    doe_id: int,
    estimate: date,
    confirmed_on: date,
    **extra: object,
) -> JsonObject:
    resp = await post_pregnancy(client, headers, doe_id, estimate, confirmed_on, **extra)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def tasks_of_breeding(breeding_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.breeding_record_id == breeding_id)
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def tasks_of_batch(batch_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.purchase_batch_id == batch_id)
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def bucket_of(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, animal_id)
        assert row is not None
        return row.current_bucket


async def children_of(dam_id: int) -> list[Animal]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(select(Animal).where(Animal.dam_id == dam_id).order_by(Animal.id))
            ).scalars()
        )


async def breeding_count(doe_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(BreedingRecord)
                    .where(BreedingRecord.doe_id == doe_id)
                )
            ).scalar_one()
        )


def keyed(tasks: list[Task], key: str) -> list[Task]:
    return [task for task in tasks if task.title_key == key]


def move_duties(tasks: list[Task]) -> dict[str, date]:
    return {
        str(task.title_key): task.due_date
        for task in tasks
        if task.category == "BUCKET_MOVE" and task.status == "PENDING"
    }


async def work_protocol(client: httpx.AsyncClient, headers: Headers, batch_id: int) -> int:
    """Do every protocol duty but the release; return the release duty id."""
    release_id: int | None = None
    for duty in await tasks_of_batch(batch_id):
        if duty.status != "PENDING":
            continue
        if duty.category == "BUCKET_MOVE":
            release_id = duty.id
        elif duty.category == "QUARANTINE":
            done = await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)
            assert done.status_code == 200, done.text
        else:
            preview = await client.post(
                "/api/health/events/preview",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": duty.id,
                    # herd-round-deferrals-and-spacing: reviewed on the day it is
                    # recorded, as the writer judges the deferrals.
                    "event_date": iso(duty.due_date),
                },
                headers=headers,
            )
            assert preview.status_code == 200, preview.text
            given = await client.post(
                "/api/health/events",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "expected_animal_ids": preview.json()["target_animal_ids"],
                    "type": duty.category,
                    "product_name": "Protocol dose",
                    "task_id": duty.id,
                    "date": iso(duty.due_date),
                },
                headers=headers,
            )
            assert given.status_code == 201, given.text
    assert release_id is not None
    return release_id


def pin_task_day(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    monkeypatch.setattr("app.api.tasks.today", lambda *_args, **_kwargs: day)


async def quarantine_lines(client: httpx.AsyncClient, headers: Headers) -> list[JsonObject]:
    resp = await client.get("/api/feeding/plan", headers=headers)
    assert resp.status_code == 200, resp.text
    return [line for line in json_objects(resp.json()["lines"]) if line["bucket"] == "QUARANTINE"]


# ---------------------------------------------------------------------------
# 1. Replays and tenancy
# ---------------------------------------------------------------------------
async def test_an_idempotent_replay_returns_the_first_record_and_adds_no_duties(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=5)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    body = {
        "doe_id": doe_id,
        "estimated_service_date": iso(bought - timedelta(days=40)),
        "confirmed_on": iso(bought),
        "external_sire_note": "Seller's brown buck",
    }
    keyed_headers = owner | {"Idempotency-Key": "breeding-01-independent-replay"}
    first = await client.post(ENDPOINT, json=body, headers=keyed_headers)
    assert first.status_code == 201, first.text
    first_id = json_int(first.json()["id"])
    duties_after_first = [
        (t.id, t.title_key, t.due_date) for t in await tasks_of_breeding(first_id)
    ]
    assert duties_after_first

    # A lost response retried with the same key: the same record, nothing new.
    replay = await client.post(ENDPOINT, json=body, headers=keyed_headers)
    assert replay.status_code == 201, replay.text
    assert json_int(replay.json()["id"]) == first_id
    assert await breeding_count(doe_id) == 1
    assert [
        (t.id, t.title_key, t.due_date) for t in await tasks_of_breeding(first_id)
    ] == duties_after_first

    # The same key with a different body is refused, never a second pregnancy.
    changed = await client.post(ENDPOINT, json=body | {"kid_count": 2}, headers=keyed_headers)
    assert changed.status_code in (409, 422), changed.text
    assert await breeding_count(doe_id) == 1


async def test_another_farms_doe_or_buck_is_never_reachable(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, "owner-a@farm.in", "Farm A")
    owner_b = await owner_with_farm(client, "owner-b@farm.in", "Farm B")
    doe_a = await make_doe(client, owner_a, tag="A-DOE")
    buck_a = await make_buck(client, owner_a, tag="A-BUCK")
    doe_b = await make_doe(client, owner_b, tag="B-DOE")
    estimate = today() - timedelta(days=60)

    other_doe = await post_pregnancy(client, owner_b, doe_a["id"], estimate, today())
    assert other_doe.status_code == 404, other_doe.text
    other_buck = await post_pregnancy(
        client, owner_b, doe_b["id"], estimate, today(), buck_id=buck_a["id"]
    )
    assert other_buck.status_code == 404, other_buck.text
    assert await breeding_count(doe_a["id"]) == 0
    assert await breeding_count(doe_b["id"]) == 0
    assert await bucket_of(doe_b["id"]) == "FOUNDATION"

    picker = await client.get(
        "/api/breeding/candidates", params={"kind": "pregnancy_record"}, headers=owner_b
    )
    assert picker.status_code == 200, picker.text
    assert {row["id"] for row in json_objects(picker.json()["candidates"])} == {doe_b["id"]}


async def test_the_pregnancy_picker_needs_breeding_manage(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    feeder = await worker_headers(client, owner, "FEEDER", "feeder-b01@farm.in")
    await make_doe(client, owner, tag="PICK-F")
    refused = await client.get(
        "/api/breeding/candidates", params={"kind": "pregnancy_record"}, headers=feeder
    )
    assert refused.status_code == 403, refused.text


# ---------------------------------------------------------------------------
# 2. Boundaries of each date rule
# ---------------------------------------------------------------------------
async def test_a_manager_may_record_only_an_estimate_strictly_before_purchase(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager-b01@farm.in")
    bought = today() - timedelta(days=30)
    _batch, (on_day, day_before) = await buy_batch(client, owner, bought, count=2)

    # Served on the day she was bought: the farm's own buck could have done
    # it, so it is the owner's call.
    same_day = await post_pregnancy(client, manager, on_day, bought, today())
    assert same_day.status_code == 403, same_day.text
    assert await breeding_count(on_day) == 0
    # The day before: she was carrying when she arrived.
    allowed = await post_pregnancy(client, manager, day_before, bought - timedelta(days=1), today())
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["service_origin"] == "EXTERNAL"
    # And the owner may record the same-day one.
    owners = await post_pregnancy(client, owner, on_day, bought, today())
    assert owners.status_code == 201, owners.text


async def test_the_gestation_and_confirmation_limits_are_inclusive(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    oldest = await make_doe(client, owner, tag="LIM-200")
    earliest = await make_doe(client, owner, tag="LIM-25")
    too_early = await make_doe(client, owner, tag="LIM-24")

    # Exactly the longest goat gestation ago: accepted, she is placed in the
    # kidding pen, and only the kidding due date is behind her.
    estimate = today() - timedelta(days=200)
    body = await pregnancy(client, owner, oldest["id"], estimate, estimate + timedelta(days=25))
    ekd = estimate + timedelta(days=GESTATION)
    assert body["expected_kidding_date"] == iso(ekd)
    assert await bucket_of(oldest["id"]) == "DELIVERY"
    duties = await tasks_of_breeding(json_int(body["id"]))
    assert [t.due_date for t in keyed(duties, "pre_kidding_vaccine")] == [today()]
    assert keyed(duties, "pre_kidding_vaccine_booster") == []
    assert keyed(duties, "kidding_watch") == []
    assert [t.due_date for t in keyed(duties, "birthing_kit_check")] == [today()]
    assert [t.due_date for t in keyed(duties, "kidding_due")] == [ekd]
    assert move_duties(duties) == {}
    assert all(t.due_date >= today() for t in duties if t.title_key != "kidding_due")
    assert farm_id > 0

    # Confirmed exactly 25 days after the service: accepted; 24: refused.
    service = today() - timedelta(days=30)
    ok = await post_pregnancy(client, owner, earliest["id"], service, service + timedelta(days=25))
    assert ok.status_code == 201, ok.text
    refused = await post_pregnancy(
        client, owner, too_early["id"], service, service + timedelta(days=24)
    )
    assert refused.status_code == 422, refused.text
    assert await breeding_count(too_early["id"]) == 0
    assert await bucket_of(too_early["id"]) == "FOUNDATION"


async def test_a_kidding_on_the_confirmation_day_counts_and_the_day_before_does_not(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="ANCHOR-1")
    confirmed = today() - timedelta(days=30)
    body = await pregnancy(client, owner, doe["id"], today() - timedelta(days=60), confirmed)
    before = await post_kidding(
        client, owner, body["id"], date=iso(confirmed - timedelta(days=1)), kids=[{"sex": "F"}]
    )
    assert before.status_code == 422, before.text
    on_day = await post_kidding(client, owner, body["id"], date=iso(confirmed), kids=[{"sex": "F"}])
    assert on_day.status_code == 201, on_day.text
    (kid,) = await children_of(doe["id"])
    assert kid.sire_id is None and kid.dam_id == doe["id"]
    assert kid.current_bucket == "RECOVERY"
    assert await bucket_of(doe["id"]) == "RECOVERY"


async def test_an_estimated_record_is_never_rescanned(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="RESCAN-1")
    body = await pregnancy(client, owner, doe["id"], today() - timedelta(days=70), today())
    scan = await client.post(
        f"/api/breeding/{body['id']}/ultrasound",
        json={"pregnant": False, "date": iso(today())},
        headers=owner,
    )
    assert scan.status_code == 409, scan.text
    stored = await client.get(f"/api/breeding/{body['id']}", headers=owner)
    assert stored.json()["outcome"] == "CONFIRMED_PREGNANT"
    assert stored.json()["service_date_estimated"] is True


async def test_sire_note_bounds_and_blank_notes_with_a_herd_buck(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    longest = await make_doe(client, owner, tag="NOTE-120")
    too_long = await make_doe(client, owner, tag="NOTE-121")
    blank = await make_doe(client, owner, tag="NOTE-BLANK")
    with_buck = await make_doe(client, owner, tag="NOTE-BUCK")
    buck = await make_buck(client, owner, tag="NOTE-SIRE")
    estimate = today() - timedelta(days=60)

    ok = await post_pregnancy(
        client, owner, longest["id"], estimate, today(), external_sire_note="x" * 120
    )
    assert ok.status_code == 201, ok.text
    refused = await post_pregnancy(
        client, owner, too_long["id"], estimate, today(), external_sire_note="x" * 121
    )
    assert refused.status_code == 422, refused.text
    blanked = await pregnancy(
        client,
        owner,
        blank["id"],
        estimate,
        today(),
        external_sire_note="   ",
        external_sire_breed="  ",
    )
    assert blanked["external_sire_note"] is None and blanked["external_sire_breed"] is None
    # Whitespace in the off-farm fields does not count as naming an off-farm
    # sire next to a herd buck, and is never stored on a HERD row.
    herd = await pregnancy(
        client,
        owner,
        with_buck["id"],
        estimate,
        today(),
        buck_id=buck["id"],
        external_sire_note=" ",
    )
    assert herd["service_origin"] == "HERD" and herd["external_sire_note"] is None


# ---------------------------------------------------------------------------
# 3. The new lifecycle edges and their duties
# ---------------------------------------------------------------------------
async def test_a_doeling_and_a_resting_doe_are_placed_by_gestation_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doeling = await make_animal(
        client,
        owner,
        "DOELING-1",
        sex="F",
        bucket="FEMALE_KIDS",
        date_of_birth=iso(today() - timedelta(days=300)),
    )
    resting = await make_animal(
        client,
        owner,
        "RESTING-1",
        sex="F",
        bucket="RESTING",
        date_of_birth=iso(today() - timedelta(days=900)),
    )
    early = await pregnancy(client, owner, doeling["id"], today() - timedelta(days=50), today())
    late = await pregnancy(
        client, owner, resting["id"], today() - timedelta(days=110), today() - timedelta(days=20)
    )
    assert await bucket_of(doeling["id"]) == "PREGNANCY_EARLY"
    assert await bucket_of(resting["id"]) == "PREGNANCY_LATE"
    early_ekd = today() - timedelta(days=50) + timedelta(days=GESTATION)
    assert move_duties(await tasks_of_breeding(json_int(early["id"]))) == {
        "move_to_pregnancy_late": early_ekd - timedelta(days=50),
        "move_to_delivery": early_ekd - timedelta(days=15),
    }
    late_ekd = today() - timedelta(days=110) + timedelta(days=GESTATION)
    assert move_duties(await tasks_of_breeding(json_int(late["id"]))) == {
        "move_to_delivery": late_ekd - timedelta(days=15),
    }


async def test_a_doe_left_in_breeding_after_a_failed_scan_can_be_recorded_after_it(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="FAILED-1")
    buck = await make_buck(client, owner, tag="FAILED-B")
    service = await make_breeding(
        client, owner, doe["id"], buck["id"], breeding_date=iso(today() - timedelta(days=100))
    )
    failed = await fail_cycle(client, owner, json_int(service["id"]))
    result_day = date.fromisoformat(failed["ultrasound_result_date"])
    assert await bucket_of(doe["id"]) == "BREEDING"

    on_result_day = await post_pregnancy(client, owner, doe["id"], result_day, today())
    assert on_result_day.status_code == 409, on_result_day.text
    body = await pregnancy(client, owner, doe["id"], today() - timedelta(days=60), today())
    assert await bucket_of(doe["id"]) == "PREGNANCY_EARLY"
    keys = {t.title_key for t in await tasks_of_breeding(json_int(body["id"]))}
    assert "pregnancy_check" not in keys and "return_to_heat_watch" not in keys
    does = await client.get("/api/breeding/candidates", params={"kind": "doe"}, headers=owner)
    assert doe["id"] not in {row["id"] for row in json_objects(does.json()["candidates"])}
    # The herd service the buck really did still stands; his new herd work
    # is unaffected by the estimated record.
    other = await make_doe(client, owner, tag="FAILED-2")
    assert (await make_breeding(client, owner, other["id"], buck["id"]))["service_origin"] == "HERD"


async def test_an_owner_named_active_buck_still_serves_the_herd(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    buck = await make_buck(client, owner, tag="ONB-SIRE")
    onboarded = await make_doe(client, owner, tag="ONB-DOE")
    fresh = await make_doe(client, owner, tag="ONB-NEXT")
    estimated = await pregnancy(
        client,
        owner,
        onboarded["id"],
        today() - timedelta(days=90),
        today() - timedelta(days=30),
        buck_id=buck["id"],
    )
    assert estimated["buck_id"] == buck["id"] and estimated["service_date_estimated"] is True
    service = await make_breeding(client, owner, fresh["id"], buck["id"])
    assert service["service_date_estimated"] is False and service["heat_cycle_number"] == 1


async def test_the_kidding_board_lists_an_estimated_pregnancy(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    soon = await make_doe(client, owner, tag="BOARD-SOON")
    late = await make_doe(client, owner, tag="BOARD-LATE")
    due_soon = await pregnancy(client, owner, soon["id"], today() - timedelta(days=140), today())
    overdue = await pregnancy(
        client, owner, late["id"], today() - timedelta(days=160), today() - timedelta(days=5)
    )
    board = await client.get("/api/kidding", headers=owner)
    assert board.status_code == 200, board.text
    upcoming = {row["id"]: row for row in json_objects(board.json()["upcoming"])}
    behind = {row["id"]: row for row in json_objects(board.json()["overdue"])}
    assert upcoming[due_soon["id"]]["service_date_estimated"] is True
    assert behind[overdue["id"]]["service_origin"] == "EXTERNAL"


# ---------------------------------------------------------------------------
# 4. Quarantine: overrides, deaths, the release
# ---------------------------------------------------------------------------
async def test_an_owner_override_out_of_quarantine_schedules_the_moves_once(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=2)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = today() - timedelta(days=60)
    body = await pregnancy(client, owner, doe_id, estimate, bought)
    breeding_id = json_int(body["id"])
    assert move_duties(await tasks_of_breeding(breeding_id)) == {}

    moved = await client.post(
        f"/api/animals/{doe_id}/move",
        json={
            "to_bucket": "PREGNANCY_EARLY",
            "history_override": True,
            "reason": "She was never in our quarantine pen",
        },
        headers=owner,
    )
    assert moved.status_code == 200, moved.text
    ekd = estimate + timedelta(days=GESTATION)
    expected = {
        "move_to_pregnancy_late": ekd - timedelta(days=50),
        "move_to_delivery": ekd - timedelta(days=15),
    }
    assert move_duties(await tasks_of_breeding(breeding_id)) == expected

    # Scheduling the remaining moves again (a second release or override)
    # never adds a duplicate.
    async with get_sessionmaker()() as db:
        record = await db.get(BreedingRecord, breeding_id)
        doe = await db.get(Animal, doe_id)
        assert record is not None and doe is not None
        await schedule_remaining_pregnancy_moves(db, record, doe, today())
        await db.commit()
    tasks = await tasks_of_breeding(breeding_id)
    assert len([t for t in tasks if t.category == "BUCKET_MOVE"]) == 2
    assert move_duties(tasks) == expected


async def test_a_pregnant_arrival_dying_in_quarantine_closes_her_pregnancy(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=6)
    batch_id, (lost, kept) = await buy_batch(client, owner, bought, count=2)
    body = await pregnancy(client, owner, lost, bought - timedelta(days=50), bought)
    died = await client.post(
        f"/api/animals/{lost}/status",
        json={"new_status": "DEAD", "date": iso(today())},
        headers=owner,
    )
    assert died.status_code == 200, died.text
    stored = await client.get(f"/api/breeding/{body['id']}", headers=owner)
    assert stored.json()["outcome"] == "ABORTED"
    assert stored.json()["loss_cause"] == "ANIMAL_STATUS_CHANGE"
    assert all(t.status != "PENDING" for t in await tasks_of_breeding(json_int(body["id"])))
    # The batch's protocol still runs for the animal that is left.
    assert any(t.status == "PENDING" for t in await tasks_of_batch(batch_id))
    assert await bucket_of(kept) == "QUARANTINE"


async def test_the_last_quarantine_kid_dying_closes_the_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=20)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, body["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "M"}]
    )
    assert kidded.status_code == 201, kidded.text
    dam_died = await client.post(
        f"/api/animals/{dam}/status",
        json={"new_status": "DEAD", "date": iso(bought + timedelta(days=3))},
        headers=owner,
    )
    assert dam_died.status_code == 200, dam_died.text
    (release_duty,) = [t for t in await tasks_of_batch(batch_id) if t.category == "BUCKET_MOVE"]
    assert release_duty.status == "PENDING", "the kid still waits for the release"

    (kid,) = await children_of(dam)
    kid_died = await client.post(
        f"/api/animals/{kid.id}/status",
        json={"new_status": "DEAD", "date": iso(bought + timedelta(days=4))},
        headers=owner,
    )
    assert kid_died.status_code == 200, kid_died.text
    remaining = [t for t in await tasks_of_batch(batch_id) if t.status == "PENDING"]
    assert remaining == [], "nobody is left for the batch's release"


async def test_a_stillborn_litter_in_quarantine_rests_the_dam_after_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (dam, _other) = await buy_batch(client, owner, bought, count=2)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=135), bought)
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=10)),
        kids=[{"sex": "M", "status": "STILLBORN"}],
    )
    assert kidded.status_code == 201, kidded.text
    assert await bucket_of(dam) == "QUARANTINE"
    assert all(kid.status != "ACTIVE" for kid in await children_of(dam))

    # Without a litter and past her pregnancy she is fed as any other arrival.
    lines = await quarantine_lines(client, owner)
    assert {line["recipe_code"]: line["heads"] for line in lines} == {"MAINTENANCE_75_25": 2}

    (rest,) = [
        t
        for t in keyed(await tasks_of_breeding(json_int(body["id"])), "move_to_resting")
        if t.status == "PENDING"
    ]
    # Still in quarantine, the postpartum duty cannot take her out.
    pin_task_day(monkeypatch, max(rest.due_date, today()))
    early = await client.post(f"/api/tasks/{rest.id}/complete", headers=owner)
    assert early.status_code in (400, 409), early.text
    assert await bucket_of(dam) == "QUARANTINE"
    monkeypatch.undo()

    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert await bucket_of(dam) == "RECOVERY"
    pin_task_day(monkeypatch, max(rest.due_date, today()))
    rested = await client.post(f"/api/tasks/{rest.id}/complete", headers=owner)
    assert rested.status_code == 200, rested.text
    assert await bucket_of(dam) == "RESTING"


async def test_a_refused_release_moves_nobody_and_schedules_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (pregnant_doe, open_doe) = await buy_batch(client, owner, bought, count=2)
    body = await pregnancy(client, owner, pregnant_doe, today() - timedelta(days=80), bought)
    release_id = await work_protocol(client, owner, batch_id)
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, open_doe)
        assert row is not None
        place_movement_restriction(
            db,
            row,
            disease_target="PPR",
            restriction_reason="Regulatory movement hold",
            action_reference="Test fixture: hold on one batch animal",
            acted_by_id=None,
            acted_at=utcnow(),
        )
        await db.commit()
    refused = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert refused.status_code in (400, 409), refused.text
    assert await bucket_of(pregnant_doe) == "QUARANTINE"
    assert await bucket_of(open_doe) == "QUARANTINE"
    assert move_duties(await tasks_of_breeding(json_int(body["id"]))) == {}
    (release_duty,) = [t for t in await tasks_of_batch(batch_id) if t.category == "BUCKET_MOVE"]
    assert release_duty.status == "PENDING"


async def test_a_released_pregnant_doe_walks_her_scheduled_pen_moves(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = today() - timedelta(days=80)
    body = await pregnancy(client, owner, doe_id, estimate, bought)
    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert await bucket_of(doe_id) == "PREGNANCY_EARLY"

    tasks = await tasks_of_breeding(json_int(body["id"]))
    (step_up,) = keyed(tasks, "move_to_pregnancy_late")
    (to_delivery,) = keyed(tasks, "move_to_delivery")
    pin_task_day(monkeypatch, step_up.due_date)
    stepped = await client.post(f"/api/tasks/{step_up.id}/complete", headers=owner)
    assert stepped.status_code == 200, stepped.text
    assert await bucket_of(doe_id) == "PREGNANCY_LATE"
    pin_task_day(monkeypatch, to_delivery.due_date)
    delivered = await client.post(f"/api/tasks/{to_delivery.id}/complete", headers=owner)
    assert delivered.status_code == 200, delivered.text
    assert await bucket_of(doe_id) == "DELIVERY"


# ---------------------------------------------------------------------------
# 5. Feeding in quarantine
# ---------------------------------------------------------------------------
async def test_the_late_pregnancy_ration_starts_on_gestation_day_100(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (day99, day100) = await buy_batch(client, owner, bought, count=2)
    await pregnancy(client, owner, day99, today() - timedelta(days=99), bought)
    await pregnancy(client, owner, day100, today() - timedelta(days=100), bought)
    heads = {line["recipe_code"]: line["heads"] for line in await quarantine_lines(client, owner)}
    assert heads == {"MAINTENANCE_75_25": 1, "LACTATING_60_40": 1}


async def test_quarantine_kids_get_the_creep_ramp_amount(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=40)
    _batch, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=130), bought)
    born = today() - timedelta(days=35)
    kidded = await post_kidding(
        client, owner, body["id"], date=iso(born), kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    lines = await quarantine_lines(client, owner)
    (creep,) = [line for line in lines if line["recipe_code"] == "CREEP"]
    assert creep["heads"] == 2
    assert creep["creep_band"] == creep_band_label(35)
    assert creep["kg_per_head"] == pytest.approx(creep_daily_kg(35))
    (dam_line,) = [line for line in lines if line["recipe_code"] != "CREEP"]
    assert dam_line["recipe_code"] == "LACTATING_60_40" and dam_line["heads"] == 1


async def test_a_weaned_farm_born_grower_put_in_quarantine_is_not_fed_creep(
    client: httpx.AsyncClient,
) -> None:
    """Regression guard. The quarantine creep rule must cover only kids born
    there to a bought doe. A weaned 140-day-old farm-born male the owner puts
    back in the quarantine pen (history override) is a grower: before
    breeding-01 he got the quarantine ration (dry stover for the first three
    days, then the 75:25 maintenance TMR). He must not be cut to the 0.3 kg
    kid creep allowance just because a dam is on record."""
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="GROWER-DAM")
    body = await pregnancy(
        client, owner, doe["id"], today() - timedelta(days=199), today() - timedelta(days=170)
    )
    born = today() - timedelta(days=140)
    kidded = await post_kidding(client, owner, body["id"], date=iso(born), kids=[{"sex": "M"}])
    assert kidded.status_code == 201, kidded.text
    (wean,) = keyed(await tasks_of_breeding(json_int(body["id"])), "wean_kids")
    weaned = await client.post(f"/api/tasks/{wean.id}/complete", headers=owner)
    assert weaned.status_code == 200, weaned.text
    (grower,) = await children_of(doe["id"])
    assert grower.current_bucket == "MALE_KIDS"

    isolated = await client.post(
        f"/api/animals/{grower.id}/move",
        json={
            "to_bucket": "QUARANTINE",
            "history_override": True,
            "reason": "Isolated in the quarantine pen with a cough",
        },
        headers=owner,
    )
    assert isolated.status_code == 200, isolated.text
    (line,) = await quarantine_lines(client, owner)
    assert line["heads"] == 1
    fed = f"{line['recipe_code']} at {line['kg_per_head']} kg/head ({line['creep_band']})"
    assert line["recipe_code"] != "CREEP", fed
    assert line["recipe_code"] == "DRY_ROUGHAGE_ONLY", fed


# ---------------------------------------------------------------------------
# 6. Database CHECKs and the migration over legacy rows
# ---------------------------------------------------------------------------
async def test_the_database_refuses_inconsistent_origin_rows(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="CK-DOE")
    buck = await make_buck(client, owner, tag="CK-BUCK")
    ext = await pregnancy(client, owner, doe["id"], today() - timedelta(days=60), today())
    ext_id = json_int(ext["id"])
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            for statement, params in (
                # An off-farm service naming a herd buck.
                (
                    "UPDATE breeding_records SET buck_id = :buck WHERE id = :id",
                    {"buck": buck["id"]},
                ),
                # An off-farm service naming a semen bull.
                ("UPDATE breeding_records SET semen_sire_name = 'HF bull' WHERE id = :id", {}),
                # An estimated row closed failed: it was born confirmed. (UNASSESSED
                # is lawful since quarantine-v2 round B, repair 5: an estimate a
                # corrected scan or the vet disproved, with no loss.)
                (
                    "UPDATE breeding_records SET outcome = 'FAILED', pregnant = false, "
                    "expected_kidding_date = NULL, kid_count_detected = NULL WHERE id = :id",
                    {},
                ),
                # An off-farm service as an AI record.
                ("UPDATE breeding_records SET method = 'AI' WHERE id = :id", {}),
            ):
                savepoint = await connection.begin_nested()
                with pytest.raises(IntegrityError):
                    await connection.execute(text(statement), {"id": ext_id} | params)
                await savepoint.rollback()
        finally:
            await transaction.rollback()


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("breeding_01_independent_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _insert_legacy_ai_service(connection: Connection, template_id: int, doe_id: int) -> int:
    """Copy a stored herd service as a legacy AI service of another doe, the
    shape an older release wrote (semen bull named, no herd buck)."""
    columns = [
        str(name)
        for (name,) in connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'breeding_records' AND column_name <> 'id' "
                "ORDER BY ordinal_position"
            )
        )
    ]
    overrides = {
        "doe_id": ":doe",
        "buck_id": "NULL",
        "method": "'AI'",
        "semen_sire_name": "'HF bull 1234'",
    }
    select_list = ", ".join(overrides.get(column, column) for column in columns)
    inserted = connection.execute(
        text(
            f"INSERT INTO breeding_records ({', '.join(columns)}) "
            f"SELECT {select_list} FROM breeding_records WHERE id = :template RETURNING id"
        ),
        {"doe": doe_id, "template": template_id},
    ).scalar_one()
    return int(inserted)


def _row(connection: Connection, breeding_id: int, columns: str) -> tuple[Any, ...]:
    return tuple(
        connection.execute(
            text(f"SELECT {columns} FROM breeding_records WHERE id = :id"),
            {"id": breeding_id},
        ).one()
    )


async def test_the_migration_keeps_legacy_rows_and_refuses_a_herd_estimate(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    buck = await make_buck(client, owner, tag="MIG2-BUCK")
    pending_doe = await make_doe(client, owner, tag="MIG2-PEND")
    failed_doe = await make_doe(client, owner, tag="MIG2-FAIL")
    sold_doe = await make_doe(client, owner, tag="MIG2-SOLD")
    onboard_doe = await make_doe(client, owner, tag="MIG2-ONB")
    ai_doe = await make_doe(client, owner, tag="MIG2-AI")
    pending = await make_breeding(client, owner, pending_doe["id"], buck["id"])
    failing = await make_breeding(
        client, owner, failed_doe["id"], buck["id"], breeding_date=iso(today() - timedelta(days=40))
    )
    await fail_cycle(client, owner, json_int(failing["id"]))
    sold_service = await make_breeding(client, owner, sold_doe["id"], buck["id"])
    await set_status(client, owner, sold_doe["id"], "SOLD")  # PENDING -> UNASSESSED
    # Only a HERD row with an estimated date (no EXTERNAL row at all).
    herd_estimate = await pregnancy(
        client,
        owner,
        onboard_doe["id"],
        today() - timedelta(days=90),
        today() - timedelta(days=30),
        buck_id=buck["id"],
    )
    ids = {
        "pending": json_int(pending["id"]),
        "failed": json_int(failing["id"]),
        "unassessed": json_int(sold_service["id"]),
        "estimate": json_int(herd_estimate["id"]),
    }
    shape = "outcome, method, buck_id, semen_sire_name, breeding_date"

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = {
                name: await connection.run_sync(_row, row_id, shape)
                for name, row_id in ids.items()
                if name != "estimate"
            }
            assert before["unassessed"][0] == "UNASSESSED" and before["failed"][0] == "FAILED"
            # A HERD row whose date is an estimate would enter the older
            # release's KPIs as an observed service: the downgrade refuses.
            savepoint = await connection.begin_nested()
            with pytest.raises(DBAPIError, match="estimated service dates"):
                await connection.run_sync(_apply, "downgrade")
            await savepoint.rollback()

            await connection.execute(
                text("DELETE FROM tasks WHERE breeding_record_id = :id"), {"id": ids["estimate"]}
            )
            await connection.execute(
                text("DELETE FROM breeding_records WHERE id = :id"), {"id": ids["estimate"]}
            )
            await connection.run_sync(_apply, "downgrade")
            for name, row in before.items():
                assert await connection.run_sync(_row, ids[name], shape) == row, name
            # A legacy AI service written by an older release (semen bull
            # named, no herd buck) under the old sire rule.
            ai_id = await connection.run_sync(
                _insert_legacy_ai_service, ids["pending"], json_int(ai_doe["id"])
            )

            await connection.run_sync(_apply, "upgrade")
            origin = (
                "service_origin, service_date_estimated, external_sire_note, external_sire_breed"
            )
            for row_id in (ids["pending"], ids["failed"], ids["unassessed"], ai_id):
                assert await connection.run_sync(_row, row_id, origin) == (
                    "HERD",
                    False,
                    None,
                    None,
                )
            legacy_ai = await connection.run_sync(_row, ai_id, shape)
            assert legacy_ai[1:4] == ("AI", None, "HF bull 1234")
            for name in ("pending", "failed", "unassessed"):
                assert await connection.run_sync(_row, ids[name], shape) == before[name], name
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# 7. Round 2: requests that race the quarantine release, and its other exits
# ---------------------------------------------------------------------------
async def wait_for_animal_lock_waiters(minimum: int, timeout_seconds: float = 15.0) -> None:
    """Wait until ``minimum`` sessions are blocked locking animal rows.

    Counting only waiters on a ``SELECT animals.* ... FOR UPDATE`` read
    proves that a racing request has already started the statement that
    takes its animal locks (and so fixed that statement's snapshot) before
    the holder lets go, rather than waiting somewhere earlier.
    """
    for _ in range(int(timeout_seconds / 0.01)):
        async with get_sessionmaker()() as db:
            blocked = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() "
                        "AND wait_event_type = 'Lock' "
                        # pg_stat_activity keeps only the head of a long
                        # statement: the ORM's locking read of whole rows.
                        "AND query LIKE 'SELECT animals.%'"
                    )
                )
            ).scalar_one()
        if blocked >= minimum:
            return
        await asyncio.sleep(0.01)
    async with get_sessionmaker()() as db:
        seen = (
            await db.execute(
                text(
                    "SELECT wait_event_type, wait_event, state, left(query, 300) "
                    "FROM pg_stat_activity WHERE datname = current_database() "
                    "AND pid <> pg_backend_pid()"
                )
            )
        ).all()
    raise AssertionError(f"expected {minimum} sessions waiting on animal row locks: {seen}")


def separate_app_client() -> httpx.AsyncClient:
    """A client on its own app instance, so two requests truly overlap."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    )


def kid_spec(tag: str, sex: str) -> KidSpec:
    return {
        "tag": tag,
        "tag_is_explicit": True,
        "sex": sex,
        "birth_weight": None,
        "status": "ALIVE",
        "mortality_reported_at": None,
        "colostrum_within_2h": None,
        "navel_dipped": None,
        "dam_rejected": False,
    }


async def test_a_weaning_racing_the_release_never_leaves_the_kids_behind(
    client: httpx.AsyncClient,
) -> None:
    """A dam bought in kid delivers twins on day 2 of her quarantine. The
    release is overdue, so her weaning duty (kidding + 60) is due too. Done
    one after the other, the weaning is refused until the release has put dam
    and kids in RECOVERY. Done at the same moment, the weaning's lock
    statement waits for the dam's row while the release holds it. When it
    gets her she is in RECOVERY, but the kids it would wean were still in
    QUARANTINE in the snapshot that statement started with. The weaning must
    then either take the kids with her or be refused; it must never rest the
    dam and leave her two-month-old kids alone in RECOVERY, where no duty or
    manual move can take them out and they are billed the lactating TMR."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=75)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=110), bought)
    breeding_id = json_int(body["id"])
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=2)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidded.status_code == 201, kidded.text
    release_id = await work_protocol(client, owner, batch_id)
    (wean,) = keyed(await tasks_of_breeding(breeding_id), "wean_kids")
    assert wean.due_date <= today()
    in_order = await client.post(f"/api/tasks/{wean.id}/complete", headers=owner)
    assert in_order.status_code in (400, 409), in_order.text

    holder = get_sessionmaker()()
    releasing: asyncio.Task[httpx.Response] | None = None
    weaning: asyncio.Task[httpx.Response] | None = None
    try:
        await holder.execute(select(Animal.id).where(Animal.id == dam).with_for_update())
        async with separate_app_client() as release_client, separate_app_client() as wean_client:
            try:
                releasing = asyncio.create_task(
                    release_client.post(f"/api/tasks/{release_id}/complete", headers=owner)
                )
                await wait_for_animal_lock_waiters(1)
                weaning = asyncio.create_task(
                    wean_client.post(f"/api/tasks/{wean.id}/complete", headers=owner)
                )
                await wait_for_animal_lock_waiters(2)
                await holder.rollback()
                async with asyncio.timeout(30):
                    released = await releasing
                    weaned = await weaning
            finally:
                for request in (releasing, weaning):
                    if request is not None and not request.done():
                        request.cancel()
    finally:
        await holder.rollback()
        await holder.close()

    assert released.status_code == 200, released.text
    dam_bucket = await bucket_of(dam)
    kids = {kid.tag_number: kid.current_bucket for kid in await children_of(dam)}
    assert len(kids) == 2
    if weaned.status_code == 200:
        assert (dam_bucket, sorted(kids.values())) == (
            "RESTING",
            ["FEMALE_KIDS", "MALE_KIDS"],
        ), f"weaning 200 left dam in {dam_bucket} and kids in {kids}"
    else:
        assert weaned.status_code in (400, 409), weaned.text
        assert (dam_bucket, sorted(kids.values())) == ("RECOVERY", ["RECOVERY", "RECOVERY"])
        (still,) = keyed(await tasks_of_breeding(breeding_id), "wean_kids")
        assert still.status == "PENDING"


async def test_a_pregnancy_recorded_while_the_release_waits_is_placed_by_it(
    client: httpx.AsyncClient,
) -> None:
    """A manager records a pregnant arrival in quarantine just as the day-45
    release runs. The record holds the doe's row; the release waits for it.
    The release must then see the pregnancy: the doe goes to the pregnancy
    pen of her gestation day (not FOUNDATION) and gets the pen moves that
    were deferred while she was in quarantine."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (doe_id, open_doe) = await buy_batch(client, owner, bought, count=2)
    release_id = await work_protocol(client, owner, batch_id)
    estimate = today() - timedelta(days=80)

    recording = get_sessionmaker()()
    releasing: asyncio.Task[httpx.Response] | None = None
    try:
        doe = (
            await recording.execute(select(Animal).where(Animal.id == doe_id).with_for_update())
        ).scalar_one()
        farm = await recording.get(Farm, farm_id)
        assert farm is not None
        record = await record_unrecorded_service_pregnancy(
            recording,
            farm,
            doe,
            None,
            estimated_service_date=estimate,
            confirmed_on=bought,
            recorded_on=today(),
            kid_count=None,
            external_sire_note="Seller's black buck",
            external_sire_breed=None,
            has_open_breeding=False,
        )
        breeding_id = record.id
        await recording.flush()
        assert move_duties(await tasks_of_breeding(breeding_id)) == {}
        async with separate_app_client() as release_client:
            try:
                releasing = asyncio.create_task(
                    release_client.post(f"/api/tasks/{release_id}/complete", headers=owner)
                )
                await wait_for_animal_lock_waiters(1)
                await recording.commit()
                async with asyncio.timeout(30):
                    released = await releasing
            finally:
                if releasing is not None and not releasing.done():
                    releasing.cancel()
    finally:
        await recording.rollback()
        await recording.close()

    assert released.status_code == 200, released.text
    assert await bucket_of(doe_id) == "PREGNANCY_EARLY"
    assert await bucket_of(open_doe) == "FOUNDATION"
    ekd = estimate + timedelta(days=GESTATION)
    assert move_duties(await tasks_of_breeding(breeding_id)) == {
        "move_to_pregnancy_late": ekd - timedelta(days=50),
        "move_to_delivery": ekd - timedelta(days=15),
    }


async def test_a_kidding_that_waits_for_the_release_puts_her_kids_in_recovery(
    client: httpx.AsyncClient,
) -> None:
    """The reverse order: the release holds the dam when her kidding is
    entered. The kidding waits, and when it runs she has left quarantine for
    the kidding pen. Her kids must be born into RECOVERY with her, not into
    the quarantine pen she has just left."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, today() - timedelta(days=148), bought)
    release_id = await work_protocol(client, owner, batch_id)

    holder = get_sessionmaker()()
    releasing: asyncio.Task[httpx.Response] | None = None
    kidding: asyncio.Task[httpx.Response] | None = None
    try:
        await holder.execute(select(Animal.id).where(Animal.id == dam).with_for_update())
        async with separate_app_client() as release_client, separate_app_client() as kid_client:
            try:
                releasing = asyncio.create_task(
                    release_client.post(f"/api/tasks/{release_id}/complete", headers=owner)
                )
                await wait_for_animal_lock_waiters(1)
                kidding = asyncio.create_task(
                    post_kidding(kid_client, owner, body["id"], date=iso(today()))
                )
                await wait_for_animal_lock_waiters(2)
                await holder.rollback()
                async with asyncio.timeout(30):
                    released = await releasing
                    kidded = await kidding
            finally:
                for request in (releasing, kidding):
                    if request is not None and not request.done():
                        request.cancel()
    finally:
        await holder.rollback()
        await holder.close()

    assert released.status_code == 200, released.text
    assert kidded.status_code == 201, kidded.text
    assert await bucket_of(dam) == "RECOVERY"
    kids = await children_of(dam)
    assert len(kids) == 2
    assert {kid.current_bucket for kid in kids} == {"RECOVERY"}


async def test_twins_born_to_a_later_dam_while_the_release_waits_leave_with_her(
    client: httpx.AsyncClient,
) -> None:
    """The release's lock statement takes the batch in id order. The doe
    that kids is the middle one of three; her twins are committed while the
    release waits for her row. Both kids leave with her for RECOVERY; her
    batch-mates go to FOUNDATION."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (first, dam, last) = await buy_batch(client, owner, bought, count=3)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=140), bought)
    release_id = await work_protocol(client, owner, batch_id)

    kidding = get_sessionmaker()()
    releasing: asyncio.Task[httpx.Response] | None = None
    try:
        await kidding.execute(select(Animal.id).where(Animal.id == dam).with_for_update())
        breeding = (
            await kidding.execute(
                select(BreedingRecord)
                .where(BreedingRecord.id == json_int(body["id"]))
                .with_for_update()
            )
        ).scalar_one()
        farm = await kidding.get(Farm, farm_id)
        assert farm is not None
        await record_kidding(
            kidding,
            farm,
            breeding,
            today(),
            "NORMAL",
            "",
            [kid_spec("TWIN-M", "M"), kid_spec("TWIN-F", "F")],
        )
        await kidding.flush()
        async with separate_app_client() as release_client:
            try:
                releasing = asyncio.create_task(
                    release_client.post(f"/api/tasks/{release_id}/complete", headers=owner)
                )
                await wait_for_animal_lock_waiters(1)
                await kidding.commit()
                async with asyncio.timeout(30):
                    released = await releasing
            finally:
                if releasing is not None and not releasing.done():
                    releasing.cancel()
    finally:
        await kidding.rollback()
        await kidding.close()

    assert released.status_code == 200, released.text
    assert await bucket_of(dam) == "RECOVERY"
    assert {kid.tag_number: kid.current_bucket for kid in await children_of(dam)} == {
        "TWIN-M": "RECOVERY",
        "TWIN-F": "RECOVERY",
    }
    assert await bucket_of(first) == "FOUNDATION"
    assert await bucket_of(last) == "FOUNDATION"
    assert all(t.status != "PENDING" for t in await tasks_of_batch(batch_id))


async def test_a_doe_that_lost_her_pregnancy_in_quarantine_is_released_to_foundation(
    client: httpx.AsyncClient,
) -> None:
    """A pregnant arrival aborts on day 5 of quarantine. She stays in the
    quarantine pen with her re-breeding prompt; the release then treats her
    as an open doe: FOUNDATION, no pregnancy pen moves, the prompt kept."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (doe_id,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, doe_id, bought - timedelta(days=40), bought)
    lost = await client.post(
        f"/api/breeding/{body['id']}/abort",
        json={"loss_date": iso(bought + timedelta(days=5)), "cause": "UNKNOWN"},
        headers=owner,
    )
    assert lost.status_code == 200, lost.text
    assert await bucket_of(doe_id) == "QUARANTINE"
    # quarantine-v2 round B, repair 5 (B3): she is prompted for breeding only
    # with a negative brucellosis test since her purchase.
    await negative_rbpt(int(owner["X-Farm-Id"]), doe_id, bought + timedelta(days=30))
    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert await bucket_of(doe_id) == "FOUNDATION"
    assert move_duties(await tasks_of_breeding(json_int(body["id"]))) == {}
    async with get_sessionmaker()() as db:
        rebreed = list(
            (
                await db.execute(
                    select(Task.status).where(Task.animal_id == doe_id, Task.category == "REBREED")
                )
            ).scalars()
        )
    assert rebreed == ["PENDING"]


async def test_an_orphan_born_in_quarantine_waits_for_the_release_on_creep(
    client: httpx.AsyncClient,
) -> None:
    """Her dam dies a week after kidding in quarantine. The kid still sits
    out the batch's 45 days: it stays on the creep ramp (not the arrival
    stover or the adult TMR), a manager cannot walk it out of the quarantine
    pen by hand, and the release takes it to its kid pen."""
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager-b01-r2@farm.in")
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=130), bought)
    born = bought + timedelta(days=20)
    kidded = await post_kidding(client, owner, body["id"], date=iso(born), kids=[{"sex": "F"}])
    assert kidded.status_code == 201, kidded.text
    died = await client.post(
        f"/api/animals/{dam}/status",
        json={"new_status": "DEAD", "date": iso(born + timedelta(days=7))},
        headers=owner,
    )
    assert died.status_code == 200, died.text
    (kid,) = await children_of(dam)
    assert kid.current_bucket == "QUARANTINE"

    (line,) = await quarantine_lines(client, owner)
    assert (line["recipe_code"], line["heads"]) == ("CREEP", 1)
    walked = await client.post(
        f"/api/animals/{kid.id}/move", json={"to_bucket": "FOUNDATION"}, headers=manager
    )
    assert walked.status_code == 409, walked.text
    assert await bucket_of(kid.id) == "QUARANTINE"

    (release_duty,) = [t for t in await tasks_of_batch(batch_id) if t.category == "BUCKET_MOVE"]
    assert release_duty.status == "PENDING"
    done = await client.post(f"/api/tasks/{release_duty.id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert await bucket_of(kid.id) == "FEMALE_KIDS"


# ---------------------------------------------------------------------------
# 8. Round 3: the quarantine guards and herd dams, simultaneous records, one
#    release that places every kind of animal, and the litter after release
# ---------------------------------------------------------------------------
async def weaning_duty_of(breeding_id: int) -> Task:
    (duty,) = keyed(await tasks_of_breeding(breeding_id), "wean_kids")
    return duty


async def test_a_herd_dam_isolated_in_quarantine_still_weans_her_kids(
    client: httpx.AsyncClient,
) -> None:
    """A home-bred doe (no purchase batch) kidded twins 70 days ago in
    RECOVERY. The owner puts her alone in the quarantine pen by a history
    override, say to isolate a suspected mastitis; her kids stay in RECOVERY.
    Their weaning duty is ten days overdue. Before breeding-01 completing it
    weaned the kids to their pens and left the dam where the owner put her.
    The quarantine-release guard added for a dam that kidded in her purchase
    quarantine must not catch her: there is no batch and no release, so the
    duty could never run, and the weaned-age kids would stay in RECOVERY on
    the adult lactating TMR (no dam in RECOVERY makes them no dependent
    kids) with no exit."""
    owner = await owner_with_farm(client)
    doe, _buck, breeding = await pregnant_doe(client, owner, "ISO-DAM", gestation_days=220)
    birth = await kid_on_ekd(client, owner, breeding)
    kid_ids = [json_int(kid["animal_id"]) for kid in json_objects(birth["kids"])]
    duty = await weaning_duty_of(json_int(breeding["id"]))
    assert duty.due_date < today()
    await move_to(client, owner, json_int(doe["id"]), "QUARANTINE", history_override=True)

    weaned = await client.post(f"/api/tasks/{duty.id}/complete", headers=owner)
    assert weaned.status_code == 200, (
        f"weaning of a batchless dam isolated in quarantine: {weaned.status_code} {weaned.text}"
    )
    assert sorted([await bucket_of(kid_id) for kid_id in kid_ids]) == ["FEMALE_KIDS", "MALE_KIDS"]
    assert await bucket_of(json_int(doe["id"])) == "QUARANTINE"


async def test_an_isolated_herd_dams_postpartum_move_can_still_be_skipped(
    client: httpx.AsyncClient,
) -> None:
    """A home-bred doe's only kid was stillborn; her 'move to RESTING after
    postpartum recovery' duty is due. The owner has isolated her in the
    quarantine pen by a history override. Before breeding-01 the duty could
    be skipped (it cannot be completed from QUARANTINE). The new skip guard is
    for a dam that kidded in her purchase quarantine and waits for her batch's
    release; this doe has no batch, so 'complete it once they are released'
    names a release that will never come."""
    owner = await owner_with_farm(client)
    doe, _buck, breeding = await pregnant_doe(client, owner, "ISO-DAM-2", gestation_days=170)
    await kid_on_ekd(client, owner, breeding, kids=[{"sex": "M", "status": "STILLBORN"}])
    (rest,) = [
        task
        for task in keyed(await tasks_of_breeding(json_int(breeding["id"])), "move_to_resting")
        if task.status == "PENDING"
    ]
    await move_to(client, owner, json_int(doe["id"]), "QUARANTINE", history_override=True)

    skipped = await client.post(
        f"/api/tasks/{rest.id}/skip", json={"reason": "Isolated for treatment"}, headers=owner
    )
    assert skipped.status_code == 200, (
        f"skip of a batchless isolated dam's postpartum move: {skipped.status_code} {skipped.text}"
    )
    assert await bucket_of(json_int(doe["id"])) == "QUARANTINE"


async def test_two_records_of_one_pregnancy_sent_at_once_make_one_record(
    client: httpx.AsyncClient,
) -> None:
    """The owner and the manager both record the same pregnant arrival at the
    same moment (two phones, no shared idempotency key). Both requests reach
    the doe's row lock; the second must re-read her under it and be refused,
    never a second CONFIRMED_PREGNANT row with a second pre-kidding duty set."""
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager-b01-r3@farm.in")
    bought = today() - timedelta(days=5)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    body = {
        "doe_id": doe_id,
        "estimated_service_date": iso(bought - timedelta(days=40)),
        "confirmed_on": iso(bought),
    }

    holder = get_sessionmaker()()
    first: asyncio.Task[httpx.Response] | None = None
    second: asyncio.Task[httpx.Response] | None = None
    try:
        await holder.execute(select(Animal.id).where(Animal.id == doe_id).with_for_update())
        async with separate_app_client() as owner_phone, separate_app_client() as manager_phone:
            try:
                first = asyncio.create_task(owner_phone.post(ENDPOINT, json=body, headers=owner))
                await wait_for_animal_lock_waiters(1)
                second = asyncio.create_task(
                    manager_phone.post(ENDPOINT, json=body | {"kid_count": 2}, headers=manager)
                )
                await wait_for_animal_lock_waiters(2)
                await holder.rollback()
                async with asyncio.timeout(30):
                    owner_says = await first
                    manager_says = await second
            finally:
                for request in (first, second):
                    if request is not None and not request.done():
                        request.cancel()
    finally:
        await holder.rollback()
        await holder.close()

    assert sorted([owner_says.status_code, manager_says.status_code]) == [201, 409], (
        owner_says.text,
        manager_says.text,
    )
    assert await breeding_count(doe_id) == 1
    async with get_sessionmaker()() as db:
        keys = list(
            (
                await db.execute(
                    select(Task.title_key).where(
                        Task.animal_id == doe_id, Task.breeding_record_id.is_not(None)
                    )
                )
            ).scalars()
        )
    assert keys.count("pre_kidding_vaccine") == 1
    assert keys.count("kidding_due") == 1
    assert await bucket_of(doe_id) == "QUARANTINE"


async def test_one_release_places_every_kind_of_animal_and_a_replay_changes_nothing(
    client: httpx.AsyncClient,
) -> None:
    """Four does bought together at the shandy 50 days ago: one still
    carrying (gestation day 90 today), one that kidded twins on day 5 of
    quarantine, one that lost her pregnancy on day 10 and one that kidded a
    doeling on day 3 and died on day 8. One day-45 release must put each
    where she belongs in the same transaction: the pregnant doe in
    PREGNANCY_EARLY with only her pen moves still ahead, the dam and twins in
    RECOVERY together, the doe that lost hers in FOUNDATION and the orphan in
    the doeling pen. A second completion of the same duty is refused and
    moves, schedules and re-books nothing."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (carrying, dam, lost, died) = await buy_batch(client, owner, bought, count=4)
    carrying_estimate = today() - timedelta(days=90)
    carrying_body = await pregnancy(client, owner, carrying, carrying_estimate, bought)
    dam_body = await pregnancy(client, owner, dam, bought - timedelta(days=120), bought)
    lost_body = await pregnancy(client, owner, lost, bought - timedelta(days=60), bought)
    died_body = await pregnancy(client, owner, died, bought - timedelta(days=125), bought)

    twins = await post_kidding(
        client,
        owner,
        dam_body["id"],
        date=iso(bought + timedelta(days=5)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert twins.status_code == 201, twins.text
    aborted = await client.post(
        f"/api/breeding/{lost_body['id']}/abort",
        json={"loss_date": iso(bought + timedelta(days=10)), "cause": "UNKNOWN"},
        headers=owner,
    )
    assert aborted.status_code == 200, aborted.text
    single = await post_kidding(
        client,
        owner,
        died_body["id"],
        date=iso(bought + timedelta(days=3)),
        kids=[{"sex": "F"}],
    )
    assert single.status_code == 201, single.text
    gone = await client.post(
        f"/api/animals/{died}/status",
        json={"new_status": "DEAD", "date": iso(bought + timedelta(days=8))},
        headers=owner,
    )
    assert gone.status_code == 200, gone.text
    (orphan,) = await children_of(died)
    twin_ids = [kid.id for kid in await children_of(dam)]
    assert len(twin_ids) == 2

    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text

    placed = {
        "carrying": await bucket_of(carrying),
        "dam": await bucket_of(dam),
        "twins": sorted({await bucket_of(kid_id) for kid_id in twin_ids}),
        "lost": await bucket_of(lost),
        "orphan": await bucket_of(orphan.id),
    }
    assert placed == {
        "carrying": "PREGNANCY_EARLY",
        "dam": "RECOVERY",
        "twins": ["RECOVERY"],
        "lost": "FOUNDATION",
        "orphan": "FEMALE_KIDS",
    }
    ekd = carrying_estimate + timedelta(days=GESTATION)
    carrying_id = json_int(carrying_body["id"])
    expected_moves = {
        "move_to_pregnancy_late": ekd - timedelta(days=50),
        "move_to_delivery": ekd - timedelta(days=15),
    }
    assert move_duties(await tasks_of_breeding(carrying_id)) == expected_moves
    assert move_duties(await tasks_of_breeding(json_int(lost_body["id"]))) == {}
    assert all(task.status != "PENDING" for task in await tasks_of_batch(batch_id))

    moved = [carrying, dam, lost, orphan.id, *twin_ids]

    async def release_moves() -> dict[int, int]:
        async with get_sessionmaker()() as db:
            rows = (
                await db.execute(
                    select(BucketMove.animal_id, func.count())
                    .where(
                        BucketMove.animal_id.in_(moved),
                        BucketMove.from_bucket == "QUARANTINE",
                    )
                    .group_by(BucketMove.animal_id)
                )
            ).all()
        return {int(animal_id): int(count) for animal_id, count in rows}

    assert await release_moves() == dict.fromkeys(moved, 1)
    carrying_duties = [
        (t.id, t.title_key, t.due_date) for t in await tasks_of_breeding(carrying_id)
    ]

    replay = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert replay.status_code == 409, replay.text
    assert await release_moves() == dict.fromkeys(moved, 1)
    assert [
        (t.id, t.title_key, t.due_date) for t in await tasks_of_breeding(carrying_id)
    ] == carrying_duties
    assert await bucket_of(carrying) == "PREGNANCY_EARLY"

    # The released twins are dependent kids again: creep beside the dam's
    # lactating ration in RECOVERY.
    plan = await client.get("/api/feeding/plan", headers=owner)
    assert plan.status_code == 200, plan.text
    recovery = {
        str(line["recipe_code"]): line["heads"]
        for line in json_objects(plan.json()["lines"])
        if line["bucket"] == "RECOVERY"
    }
    assert recovery == {"CREEP": 2, "LACTATING_60_40": 1}


async def released_dam_with_twins(
    client: httpx.AsyncClient, owner: Headers
) -> tuple[int, int, list[int]]:
    """A doe bought in kid delivers twins on day 5 of quarantine; the day-45
    release has put her and the twins in RECOVERY. Returns (dam, breeding id,
    kid ids)."""
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=120), bought)
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=5)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidded.status_code == 201, kidded.text
    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    kid_ids = [kid.id for kid in await children_of(dam)]
    assert await bucket_of(dam) == "RECOVERY"
    assert {await bucket_of(kid_id) for kid_id in kid_ids} == {"RECOVERY"}
    return dam, json_int(body["id"]), kid_ids


async def test_a_released_dam_whose_last_kid_dies_is_replanned_to_rest(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The release's QUARANTINE -> RECOVERY move is no weaning: when both
    released twins die, the dam has no kid left, so her weaning duty closes
    and a postpartum move to RESTING takes its place (and works)."""
    owner = await owner_with_farm(client)
    dam, breeding_id, (first_kid, second_kid) = await released_dam_with_twins(client, owner)

    await set_status(client, owner, first_kid, "DEAD")
    assert (await weaning_duty_of(breeding_id)).status == "PENDING"
    await set_status(client, owner, second_kid, "DEAD")
    assert (await weaning_duty_of(breeding_id)).status == "SKIPPED"
    (rest,) = [
        task
        for task in keyed(await tasks_of_breeding(breeding_id), "move_to_resting")
        if task.status == "PENDING"
    ]
    pin_task_day(monkeypatch, max(rest.due_date, today()))
    rested = await client.post(f"/api/tasks/{rest.id}/complete", headers=owner)
    assert rested.status_code == 200, rested.text
    assert await bucket_of(dam) == "RESTING"


async def test_a_released_dam_leaving_the_herd_early_weans_her_twins(
    client: httpx.AsyncClient,
) -> None:
    """The twins reached RECOVERY through the release, not a weaning, so they
    are still her dependants: when she is sold they go to their kid pens
    instead of lingering in RECOVERY on the lactating ration."""
    owner = await owner_with_farm(client)
    dam, breeding_id, kid_ids = await released_dam_with_twins(client, owner)
    gone = await client.post(
        f"/api/animals/{dam}/status",
        json={"new_status": "DEAD", "date": iso(today())},
        headers=owner,
    )
    assert gone.status_code == 200, gone.text
    assert sorted([await bucket_of(kid_id) for kid_id in kid_ids]) == [
        "FEMALE_KIDS",
        "MALE_KIDS",
    ]
    assert (await weaning_duty_of(breeding_id)).status == "SKIPPED"


async def test_a_held_kid_born_in_quarantine_holds_back_the_whole_release(
    client: httpx.AsyncClient,
) -> None:
    """The release checks every animal it would move before moving any, the
    kids born in quarantine included: a disease hold on one newborn refuses
    the day-45 release, and its dam, its twin and her batch-mate all stay in
    the quarantine pen with the duty still pending."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (dam, mate) = await buy_batch(client, owner, bought, count=2)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=120), bought)
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=5)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidded.status_code == 201, kidded.text
    held_kid, twin = [kid.id for kid in await children_of(dam)]
    release_id = await work_protocol(client, owner, batch_id)
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, held_kid)
        assert row is not None
        place_movement_restriction(
            db,
            row,
            disease_target="PPR",
            restriction_reason="Regulatory movement hold",
            action_reference="Test fixture: hold on a newborn in quarantine",
            acted_by_id=None,
            acted_at=utcnow(),
        )
        await db.commit()

    refused = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert refused.status_code in (400, 409), refused.text
    assert {
        animal_id: await bucket_of(animal_id) for animal_id in (dam, mate, held_kid, twin)
    } == dict.fromkeys((dam, mate, held_kid, twin), "QUARANTINE")
    (release_duty,) = [t for t in await tasks_of_batch(batch_id) if t.category == "BUCKET_MOVE"]
    assert release_duty.status == "PENDING"


# ---------------------------------------------------------------------------
# 9. Round 4: the quarantine guards hold only for a dam who waits for her own
#    batch's release, a herd dam isolated beside a bought batch keeps the
#    pre-fix rules, and the kidding board says where every doe is
# ---------------------------------------------------------------------------
async def release_duty_of(batch_id: int) -> Task:
    (duty,) = [task for task in await tasks_of_batch(batch_id) if task.category == "BUCKET_MOVE"]
    return duty


async def test_a_herd_dam_isolated_beside_a_bought_batch_still_weans_her_kids(
    client: httpx.AsyncClient,
) -> None:
    """The quarantine pen is shared: a doe bought at the shandy ten days ago
    sits out her 45 days there, her batch's release still pending. The owner
    isolates a home-bred dam in the same pen by a history override (say a
    suspected mastitis) while her twins stay in RECOVERY. Another batch's
    pending release is no release of hers: as before breeding-01 the overdue
    weaning moves the twins to their pens and leaves her where the owner put
    her, and the bought doe and her release are untouched."""
    owner = await owner_with_farm(client)
    batch_id, (arrival,) = await buy_batch(client, owner, today() - timedelta(days=10))
    doe, _buck, breeding = await pregnant_doe(client, owner, "R4-BESIDE", gestation_days=220)
    birth = await kid_on_ekd(client, owner, breeding)
    kid_ids = [json_int(kid["animal_id"]) for kid in json_objects(birth["kids"])]
    duty = await weaning_duty_of(json_int(breeding["id"]))
    assert duty.due_date < today()
    await move_to(client, owner, json_int(doe["id"]), "QUARANTINE", history_override=True)
    assert (await release_duty_of(batch_id)).status == "PENDING"

    weaned = await client.post(f"/api/tasks/{duty.id}/complete", headers=owner)
    assert weaned.status_code == 200, (
        f"weaning of a herd dam isolated beside a bought batch: {weaned.status_code} {weaned.text}"
    )
    assert sorted([await bucket_of(kid_id) for kid_id in kid_ids]) == ["FEMALE_KIDS", "MALE_KIDS"]
    assert await bucket_of(json_int(doe["id"])) == "QUARANTINE"
    assert await bucket_of(arrival) == "QUARANTINE"
    assert (await release_duty_of(batch_id)).status == "PENDING"


async def test_a_herd_dams_postpartum_skip_ignores_another_batchs_pending_release(
    client: httpx.AsyncClient,
) -> None:
    """A home-bred doe's only kid was stillborn; the owner isolates her in the
    quarantine pen beside a bought batch still waiting for its release. Her
    postpartum move to RESTING can be skipped, as before breeding-01: the
    bought batch's release will never move her."""
    owner = await owner_with_farm(client)
    batch_id, _arrivals = await buy_batch(client, owner, today() - timedelta(days=10))
    doe, _buck, breeding = await pregnant_doe(client, owner, "R4-BESIDE-2", gestation_days=170)
    await kid_on_ekd(client, owner, breeding, kids=[{"sex": "M", "status": "STILLBORN"}])
    (rest,) = [
        task
        for task in keyed(await tasks_of_breeding(json_int(breeding["id"])), "move_to_resting")
        if task.status == "PENDING"
    ]
    await move_to(client, owner, json_int(doe["id"]), "QUARANTINE", history_override=True)
    assert (await release_duty_of(batch_id)).status == "PENDING"

    skipped = await client.post(
        f"/api/tasks/{rest.id}/skip", json={"reason": "Isolated for treatment"}, headers=owner
    )
    assert skipped.status_code == 200, skipped.text
    assert await bucket_of(json_int(doe["id"])) == "QUARANTINE"


async def test_a_herd_dams_last_kid_death_beside_a_bought_batch_keeps_her_weaning(
    client: httpx.AsyncClient,
) -> None:
    """The isolated home-bred dam's only kid, still in RECOVERY, dies while a
    bought batch waits for its release in the same pen. She is not replanned
    to a postpartum move she could neither do nor skip there: her weaning duty
    stays and completes, leaving her where the owner put her (pre-fix)."""
    owner = await owner_with_farm(client)
    batch_id, _arrivals = await buy_batch(client, owner, today() - timedelta(days=10))
    doe, _buck, breeding = await pregnant_doe(client, owner, "R4-BESIDE-3", gestation_days=220)
    birth = await kid_on_ekd(client, owner, breeding, kids=[{"sex": "F"}])
    (kid_id,) = [json_int(kid["animal_id"]) for kid in json_objects(birth["kids"])]
    breeding_id = json_int(breeding["id"])
    await move_to(client, owner, json_int(doe["id"]), "QUARANTINE", history_override=True)
    assert (await release_duty_of(batch_id)).status == "PENDING"

    await set_status(client, owner, kid_id, "DEAD")
    duties = await tasks_of_breeding(breeding_id)
    (wean,) = keyed(duties, "wean_kids")
    assert wean.status == "PENDING"
    assert [t for t in keyed(duties, "move_to_resting") if t.status == "PENDING"] == []
    done = await client.post(f"/api/tasks/{wean.id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert await bucket_of(json_int(doe["id"])) == "QUARANTINE"


async def test_a_batch_dam_awaiting_her_release_can_neither_wean_nor_skip_until_it_comes(
    client: httpx.AsyncClient,
) -> None:
    """The guards still hold for the dam they were made for. A doe bought in
    kid delivered twins on day 2 of her quarantine; the release is overdue,
    so the weaning duty is due as well. Before the release both its
    completion and its skip are refused with a message that names the
    release, and nobody moves. The release takes dam and twins to RECOVERY;
    from there the weaning still cannot be skipped (RECOVERY's only exit) and
    its completion weans the twins and rests the dam."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=75)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, dam, bought - timedelta(days=110), bought)
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=2)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidded.status_code == 201, kidded.text
    kid_ids = [kid.id for kid in await children_of(dam)]
    wean = await weaning_duty_of(json_int(body["id"]))
    assert wean.due_date < today()

    early = await client.post(f"/api/tasks/{wean.id}/complete", headers=owner)
    assert early.status_code == 409, early.text
    assert "quarantine release" in early.json()["detail"]
    skipped = await client.post(
        f"/api/tasks/{wean.id}/skip", json={"reason": "Not needed"}, headers=owner
    )
    assert skipped.status_code == 409, skipped.text
    assert "quarantine release" in skipped.json()["detail"]
    assert (await weaning_duty_of(json_int(body["id"]))).status == "PENDING"
    assert {await bucket_of(animal_id) for animal_id in (dam, *kid_ids)} == {"QUARANTINE"}

    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert {await bucket_of(animal_id) for animal_id in (dam, *kid_ids)} == {"RECOVERY"}

    still_refused = await client.post(
        f"/api/tasks/{wean.id}/skip", json={"reason": "Not needed"}, headers=owner
    )
    assert still_refused.status_code == 409, still_refused.text
    weaned = await client.post(f"/api/tasks/{wean.id}/complete", headers=owner)
    assert weaned.status_code == 200, weaned.text
    assert await bucket_of(dam) == "RESTING"
    assert sorted([await bucket_of(kid_id) for kid_id in kid_ids]) == ["FEMALE_KIDS", "MALE_KIDS"]


async def test_a_herd_doe_isolated_in_quarantine_is_moved_out_and_then_recorded(
    client: httpx.AsyncClient,
) -> None:
    """A home-bred doe the owner isolated in the quarantine pen has no batch
    release to place her, so the pregnancy picker leaves her out and the
    record is refused with the way forward ('move her out first'), even with
    a bought batch's release pending in the same pen. The way forward works:
    the manager moves her out by hand and the pregnancy is recorded and
    placed by its gestation day. A bought doe of that batch is still offered
    and recordable in quarantine, where she stays."""
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager-b01-r4@farm.in")
    bought = today() - timedelta(days=10)
    _batch_id, (arrival,) = await buy_batch(client, owner, bought)
    doe = await make_doe(client, owner, tag="R4-ISO-REC")
    doe_id = json_int(doe["id"])
    await move_to(client, owner, doe_id, "QUARANTINE", history_override=True)

    picker = await client.get(
        "/api/breeding/candidates", params={"kind": "pregnancy_record"}, headers=owner
    )
    assert picker.status_code == 200, picker.text
    offered = {json_int(row["id"]) for row in json_objects(picker.json()["candidates"])}
    assert arrival in offered
    assert doe_id not in offered

    estimate = today() - timedelta(days=110)
    refused = await post_pregnancy(client, owner, doe_id, estimate, today())
    assert refused.status_code == 409, refused.text
    assert "move her out of quarantine first" in refused.json()["detail"]
    assert await breeding_count(doe_id) == 0

    moved = await client.post(
        f"/api/animals/{doe_id}/move", json={"to_bucket": "FOUNDATION"}, headers=manager
    )
    assert moved.status_code == 200, moved.text
    placed = await pregnancy(client, owner, doe_id, estimate, today())
    assert placed["doe_current_bucket"] == "PREGNANCY_LATE"
    assert await bucket_of(doe_id) == "PREGNANCY_LATE"

    arrival_body = await pregnancy(client, manager, arrival, bought - timedelta(days=60), bought)
    assert arrival_body["doe_current_bucket"] == "QUARANTINE"
    assert await bucket_of(arrival) == "QUARANTINE"


async def test_the_kidding_board_follows_the_doe_out_of_quarantine(
    client: httpx.AsyncClient,
) -> None:
    """The dialog's pen note reads ``doe_current_bucket``: it must say
    QUARANTINE while the bought doe waits for her release and her new pen the
    moment the release has placed her, on the board, on the deep link and on
    the breeding register alike."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=50)
    batch_id, (doe,) = await buy_batch(client, owner, bought)
    body = await pregnancy(client, owner, doe, today() - timedelta(days=125), bought)
    breeding_id = json_int(body["id"])

    async def where_it_says() -> tuple[object, object, object]:
        board = await client.get("/api/kidding", headers=owner)
        assert board.status_code == 200, board.text
        (listed,) = [
            row
            for row in json_objects(board.json()["upcoming"])
            + json_objects(board.json()["overdue"])
            if row["id"] == breeding_id
        ]
        one = await client.get(f"/api/kidding/pregnancies/{breeding_id}", headers=owner)
        assert one.status_code == 200, one.text
        register = await client.get(f"/api/breeding/{breeding_id}", headers=owner)
        assert register.status_code == 200, register.text
        return (
            listed["doe_current_bucket"],
            one.json()["doe_current_bucket"],
            register.json()["doe_current_bucket"],
        )

    assert await where_it_says() == ("QUARANTINE",) * 3
    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert await bucket_of(doe) == "PREGNANCY_LATE"
    assert await where_it_says() == ("PREGNANCY_LATE",) * 3


async def test_kids_found_in_the_quarantine_pen_before_her_pregnancy_was_recorded_are_entered(
    client: httpx.AsyncClient,
) -> None:
    """The most ordinary case of all: nobody knew the shandy doe was in kid
    until the crew found twins beside her in the quarantine pen three days
    ago. The manager records the pregnancy as confirmed on the day she was
    bought (the earliest day the form allows), then the kidding on the day
    the twins were found. Both are accepted; dam and twins stay in
    quarantine, the board stops listing her, and the release takes all three
    to RECOVERY together."""
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager-b01-r4b@farm.in")
    bought = today() - timedelta(days=50)
    batch_id, (dam, mate) = await buy_batch(client, owner, bought, count=2)
    found = today() - timedelta(days=3)

    body = await pregnancy(client, manager, dam, bought - timedelta(days=100), bought)
    assert body["doe_current_bucket"] == "QUARANTINE"
    kidded = await post_kidding(
        client, manager, body["id"], date=iso(found), kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    kid_ids = [kid.id for kid in await children_of(dam)]
    assert len(kid_ids) == 2
    assert {await bucket_of(animal_id) for animal_id in (dam, *kid_ids)} == {"QUARANTINE"}
    board = await client.get("/api/kidding", headers=manager)
    assert board.status_code == 200, board.text
    listed = json_objects(board.json()["upcoming"]) + json_objects(board.json()["overdue"])
    assert [row for row in listed if row["id"] == body["id"]] == []

    release_id = await work_protocol(client, owner, batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert {await bucket_of(animal_id) for animal_id in (dam, *kid_ids)} == {"RECOVERY"}
    assert await bucket_of(mate) == "FOUNDATION"
