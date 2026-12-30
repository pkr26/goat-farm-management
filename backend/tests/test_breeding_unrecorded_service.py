"""breeding-01: pregnancies from off-farm or unrecorded services.

A doe bought at the Nizamabad shandy already in kid, or covered by the
seller's or a neighbour's buck, could not be recorded pregnant: the only way a
pregnancy started was a NATURAL service by one of the farm's own ACTIVE
bucks dated on or after her purchase. She then got no pre-kidding ET+TT, no
birthing-kit check and no kidding watch, stayed "ready to breed", and her
kidding could not be saved, so her kids could not be entered with their
mother (findings be-breeding-kidding-1, domain-osmanabadi-telangana-4).

POST /api/breeding/unrecorded-service records such a pregnancy directly as
CONFIRMED_PREGNANT from an estimated service date:

* the doe stays in QUARANTINE while she is there, otherwise moves at once to
  PREGNANCY_EARLY, PREGNANCY_LATE or DELIVERY by gestation day;
* the pre-kidding duties are the scan path's, but none is dated in the past
  and only the pen moves still ahead are scheduled (none in quarantine);
* the quarantine release places a pregnant doe by gestation day, a dam that
  kidded in quarantine (with her kids) in RECOVERY and orphaned kids in the
  kid pens;
* the kidding window of an estimated record is anchored on its confirmation;
* estimated rows stay out of the conception KPIs, the buck's open-service
  count, the simulation calibration and the purchase-date chronology.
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
from sqlalchemy import Connection, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db import get_engine, get_sessionmaker
from app.main import create_app
from app.models import (
    Animal,
    BreedingRecord,
    Farm,
    KidEntry,
    Task,
)
from app.models.feed_rules import recipe_for_context
from app.services.breeding import _buck_open_service_count, pregnancy_bucket_for
from app.services.chronology import require_purchase_before_recorded_facts
from app.services.feeding import feeding_plan
from app.services.kidding import InputShapeError, KidSpec, record_kidding
from app.utils import today, utcnow

from .conftest import BACKEND_DIR, owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .test_breeding_extended import (
    fail_cycle,
    get_animal,
    make_animal,
    make_breeding,
    make_buck,
    make_doe,
    post_kidding,
    set_status,
    worker_headers,
)
from .test_tasks_extended import wait_for_lock_waiters
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ENDPOINT = "/api/breeding/unrecorded-service"
GESTATION = 150


def iso(day: date) -> str:
    return day.isoformat()


async def buy_batch(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_date: date,
    *,
    count: int = 1,
    sex: str = "F",
    avg_age_months: int = 24,
) -> tuple[int, list[int]]:
    """A real purchase batch: adult stub animals in QUARANTINE plus its protocol."""
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": iso(batch_date),
            "supplier": "Nizamabad weekly market",
            "count": count,
            "sex": sex,
            "avg_age_months": avg_age_months,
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


async def record_pregnancy(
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


async def recorded(
    client: httpx.AsyncClient,
    headers: Headers,
    doe_id: int,
    estimate: date,
    confirmed_on: date,
    **extra: object,
) -> JsonObject:
    resp = await record_pregnancy(client, headers, doe_id, estimate, confirmed_on, **extra)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def breeding_tasks(farm_id: int, breeding_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.breeding_record_id == breeding_id)
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def batch_tasks(farm_id: int, batch_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.purchase_batch_id == batch_id)
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def animal_row(animal_id: int) -> Animal:
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, animal_id)
        assert row is not None
        return row


async def kids_of(dam_id: int) -> list[Animal]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(select(Animal).where(Animal.dam_id == dam_id).order_by(Animal.id))
            ).scalars()
        )


def pending(tasks: list[Task]) -> list[Task]:
    return [task for task in tasks if task.status == "PENDING"]


def by_key(tasks: list[Task], key: str) -> list[Task]:
    return [task for task in tasks if task.title_key == key]


async def work_protocol(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, batch_id: int
) -> int:
    """Do every protocol duty but the release; return the release duty id.

    Plain duties are completed; each vaccine or deworming duty is closed by a
    batch-scoped health event linked to it, dated on its due day.
    """
    release_id: int | None = None
    for duty in await batch_tasks(farm_id, batch_id):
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


async def release(client: httpx.AsyncClient, headers: Headers, release_id: int) -> httpx.Response:
    return await client.post(f"/api/tasks/{release_id}/complete", headers=headers)


def pin_tasks_today(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    monkeypatch.setattr("app.api.tasks.today", lambda *_args, **_kwargs: day)


# ---------------------------------------------------------------------------
# A. A doe bought pregnant, recorded at arrival
# ---------------------------------------------------------------------------
async def test_pregnant_arrival_in_quarantine_is_recorded_by_the_manager(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    bought = today() - timedelta(days=5)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = bought - timedelta(days=30)

    body = await recorded(
        client,
        manager,
        doe_id,
        estimate,
        bought,
        kid_count=2,
        external_sire_note="Seller's black buck",
        external_sire_breed="Osmanabadi",
    )

    ekd = estimate + timedelta(days=GESTATION)
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    assert body["expected_kidding_date"] == iso(ekd)
    assert body["breeding_date"] == iso(estimate)
    assert body["service_origin"] == "EXTERNAL"
    assert body["service_date_estimated"] is True
    assert body["buck_id"] is None and body["buck_tag"] is None
    assert body["method"] == "NATURAL"
    assert body["external_sire_note"] == "Seller's black buck"
    assert body["external_sire_breed"] == "Osmanabadi"
    assert body["ultrasound_date"] == body["ultrasound_result_date"] == iso(bought)
    assert body["ultrasound_done"] is True and body["pregnant"] is True
    assert body["kid_count_detected"] == 2

    # She stays in quarantine: the release places her later.
    assert (await get_animal(client, owner, doe_id))["current_bucket"] == "QUARANTINE"

    tasks = await breeding_tasks(farm_id, json_int(body["id"]))
    categories = sorted(task.category for task in tasks)
    assert "ULTRASOUND" not in categories and "HEAT_WATCH" not in categories
    assert "BUCKET_MOVE" not in categories, "no pen move while she is in quarantine"
    # Every duty is still ahead here, so the scan path's own dates apply.
    assert [t.due_date for t in by_key(tasks, "pre_kidding_vaccine")] == [ekd - timedelta(days=40)]
    assert [t.due_date for t in by_key(tasks, "pre_kidding_vaccine_booster")] == [
        ekd - timedelta(days=25)
    ]
    assert [t.due_date for t in by_key(tasks, "birthing_kit_check")] == [ekd - timedelta(days=7)]
    assert sorted(t.due_date for t in by_key(tasks, "kidding_watch")) == [
        ekd - timedelta(days=offset) for offset in range(5, -1, -1)
    ]
    assert [t.due_date for t in by_key(tasks, "kidding_due")] == [ekd]
    assert all(task.animal_id == doe_id for task in tasks)
    assert all(task.status == "PENDING" for task in tasks)


async def test_late_arrival_dates_no_duty_in_the_past_and_drops_a_booster_too_close(
    client: httpx.AsyncClient,
) -> None:
    """Gestation day 125 at recording: EKD is 25 days away. The first ET+TT
    dose (EKD-40) is due today, not 15 days ago; its booster would fall 15
    days after it (EKD-10), inside the last 14 days, so it is dropped."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=3)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = today() - timedelta(days=125)
    body = await recorded(client, owner, doe_id, estimate, bought)
    ekd = estimate + timedelta(days=GESTATION)
    tasks = await breeding_tasks(farm_id, json_int(body["id"]))
    assert [t.due_date for t in by_key(tasks, "pre_kidding_vaccine")] == [today()]
    assert by_key(tasks, "pre_kidding_vaccine_booster") == []
    assert [t.due_date for t in by_key(tasks, "birthing_kit_check")] == [ekd - timedelta(days=7)]
    assert min(task.due_date for task in tasks) >= today()


async def test_a_booster_that_still_fits_is_spaced_fifteen_days_after_the_first_dose(
    client: httpx.AsyncClient,
) -> None:
    """Gestation day 118: EKD-40 is 8 days ago (first dose today); EKD-25 is
    a week away, too soon after it, so the booster follows the first dose by
    15 days, still 17 days before kidding."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=2)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = today() - timedelta(days=118)
    body = await recorded(client, owner, doe_id, estimate, bought)
    tasks = await breeding_tasks(farm_id, json_int(body["id"]))
    assert [t.due_date for t in by_key(tasks, "pre_kidding_vaccine")] == [today()]
    assert [t.due_date for t in by_key(tasks, "pre_kidding_vaccine_booster")] == [
        today() + timedelta(days=15)
    ]


async def test_only_the_kidding_watch_days_still_ahead_are_created(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=1)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = today() - timedelta(days=148)  # EKD in two days
    body = await recorded(client, owner, doe_id, estimate, bought)
    ekd = estimate + timedelta(days=GESTATION)
    tasks = await breeding_tasks(farm_id, json_int(body["id"]))
    assert sorted(t.due_date for t in by_key(tasks, "kidding_watch")) == [
        today(),
        today() + timedelta(days=1),
        ekd,
    ]
    assert [t.due_date for t in by_key(tasks, "birthing_kit_check")] == [today()]
    assert [t.due_date for t in by_key(tasks, "kidding_due")] == [ekd]


# ---------------------------------------------------------------------------
# B. A doe already out of quarantine is placed by gestation day
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("gestation_day", "bucket", "move_keys"),
    [
        (60, "PREGNANCY_EARLY", {"move_to_pregnancy_late", "move_to_delivery"}),
        (99, "PREGNANCY_EARLY", {"move_to_pregnancy_late", "move_to_delivery"}),
        (100, "PREGNANCY_LATE", {"move_to_delivery"}),
        (134, "PREGNANCY_LATE", {"move_to_delivery"}),
        (135, "DELIVERY", set()),
        (160, "DELIVERY", set()),
    ],
)
async def test_an_onboarded_doe_is_placed_by_gestation_day(
    client: httpx.AsyncClient, gestation_day: int, bucket: str, move_keys: set[str]
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = await make_doe(client, owner, tag="ONBOARD-1")
    estimate = today() - timedelta(days=gestation_day)
    body = await recorded(client, owner, doe["id"], estimate, today() - timedelta(days=10))
    assert pregnancy_bucket_for(gestation_day) == bucket
    assert (await get_animal(client, owner, doe["id"]))["current_bucket"] == bucket
    tasks = await breeding_tasks(farm_id, json_int(body["id"]))
    moves = by_key(tasks, "move_to_pregnancy_late") + by_key(tasks, "move_to_delivery")
    assert {task.title_key for task in moves} == move_keys
    ekd = estimate + timedelta(days=GESTATION)
    for task in moves:
        lead = 50 if task.title_key == "move_to_pregnancy_late" else 15
        assert task.due_date == ekd - timedelta(days=lead)
        assert task.due_date > today()


async def test_the_scan_path_still_needs_its_ultrasound_and_heat_watch(
    client: httpx.AsyncClient,
) -> None:
    """Regression: an ordinary herd service keeps its own duty set."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = await make_doe(client, owner, tag="SCAN-1")
    buck = await make_buck(client, owner, tag="SCAN-B")
    br = await make_breeding(client, owner, doe["id"], buck["id"])
    assert br["service_origin"] == "HERD" and br["service_date_estimated"] is False
    assert br["external_sire_note"] is None and br["external_sire_breed"] is None
    keys = {task.title_key for task in await breeding_tasks(farm_id, json_int(br["id"]))}
    assert keys == {"pregnancy_check", "return_to_heat_watch"}


# ---------------------------------------------------------------------------
# C. Who may record it
# ---------------------------------------------------------------------------
async def test_a_service_after_purchase_is_owner_only(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager2@farm.in")
    bought = today() - timedelta(days=40)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    after_purchase = bought + timedelta(days=1)
    refused = await record_pregnancy(client, manager, doe_id, after_purchase, today())
    assert refused.status_code == 403, refused.text
    assert "owner" in refused.json()["detail"].lower()
    allowed = await record_pregnancy(client, owner, doe_id, after_purchase, today())
    assert allowed.status_code == 201, allowed.text


async def test_a_doe_without_a_purchase_date_is_owner_only(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager3@farm.in")
    doe = await make_doe(client, owner, tag="NOBUY-1")
    estimate = today() - timedelta(days=60)
    refused = await record_pregnancy(client, manager, doe["id"], estimate, today())
    assert refused.status_code == 403, refused.text


async def test_naming_a_herd_buck_is_owner_only(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager4@farm.in")
    bought = today() - timedelta(days=5)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    buck = await make_buck(client, owner, tag="HERD-B")
    refused = await record_pregnancy(
        client, manager, doe_id, bought - timedelta(days=30), bought, buck_id=buck["id"]
    )
    assert refused.status_code == 403, refused.text


async def test_a_role_without_breeding_manage_is_refused(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    bought = today() - timedelta(days=5)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    refused = await record_pregnancy(client, feeder, doe_id, bought - timedelta(days=30), bought)
    assert refused.status_code == 403, refused.text


async def test_an_owner_named_sold_herd_buck_sires_the_kids_but_is_not_counted_open(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    buck = await make_buck(client, owner, tag="OLD-SIRE")
    await set_status(client, owner, buck["id"], "SOLD")
    doe = await make_doe(client, owner, tag="ONBOARD-2")
    estimate = today() - timedelta(days=100)
    body = await recorded(
        client, owner, doe["id"], estimate, today() - timedelta(days=60), buck_id=buck["id"]
    )
    assert body["service_origin"] == "HERD"
    assert body["service_date_estimated"] is True
    assert body["buck_id"] == buck["id"] and body["buck_tag"] == "OLD-SIRE"
    async with get_sessionmaker()() as db:
        assert await _buck_open_service_count(db, farm_id, buck["id"]) == 0

    kidding = await post_kidding(client, owner, body["id"], kids=[{"sex": "F"}])
    assert kidding.status_code == 201, kidding.text
    (kid,) = await kids_of(doe["id"])
    assert kid.sire_id == buck["id"]


# ---------------------------------------------------------------------------
# D. Validation
# ---------------------------------------------------------------------------
async def test_request_shape_and_chronology_are_validated(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=5)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    doe = await animal_row(doe_id)
    assert doe.effective_dob is not None
    buck = await make_buck(client, owner, tag="VAL-B")

    # Confirmed before the estimated service.
    resp = await record_pregnancy(client, owner, doe_id, bought, bought - timedelta(days=1))
    assert resp.status_code == 422, resp.text
    # A herd buck and an off-farm sire note at once.
    resp = await record_pregnancy(
        client,
        owner,
        doe_id,
        bought - timedelta(days=30),
        bought,
        buck_id=buck["id"],
        external_sire_note="Seller's buck",
    )
    assert resp.status_code == 422, resp.text
    # A kid count above the goat litter cap.
    resp = await record_pregnancy(
        client, owner, doe_id, bought - timedelta(days=30), bought, kid_count=5
    )
    assert resp.status_code == 422, resp.text
    # Service on or before her birth.
    resp = await record_pregnancy(client, owner, doe_id, doe.effective_dob, bought)
    assert resp.status_code == 422, resp.text
    # Confirmed before she was bought: nobody on the farm saw it.
    resp = await record_pregnancy(
        client, owner, doe_id, bought - timedelta(days=60), bought - timedelta(days=1)
    )
    assert resp.status_code == 422, resp.text
    # A service longer ago than any goat gestation.
    resp = await record_pregnancy(client, owner, doe_id, today() - timedelta(days=201), bought)
    assert resp.status_code == 422, resp.text
    # A "confirmation" too early after the service to be one.
    resp = await record_pregnancy(client, owner, doe_id, today() - timedelta(days=10), today())
    assert resp.status_code == 422, resp.text


async def test_lifecycle_state_is_checked(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    buck = await make_buck(client, owner, tag="LC-B")
    # A male cannot carry a pregnancy.
    resp = await record_pregnancy(client, owner, buck["id"], today() - timedelta(days=60), today())
    assert resp.status_code == 409, resp.text
    # A doe with an open service.
    doe = await make_doe(client, owner, tag="LC-D")
    await make_breeding(client, owner, doe["id"], buck["id"])
    resp = await record_pregnancy(client, owner, doe["id"], today() - timedelta(days=60), today())
    assert resp.status_code == 409, resp.text
    # A doe in quarantine without a purchase batch must be moved out first.
    loose = await make_animal(
        client,
        owner,
        "LOOSE-Q",
        sex="F",
        bucket="QUARANTINE",
        date_of_birth=iso(today() - timedelta(days=800)),
    )
    resp = await record_pregnancy(client, owner, loose["id"], today() - timedelta(days=60), today())
    assert resp.status_code == 409, resp.text
    assert "quarantine" in resp.json()["detail"].lower()
    # Recording twice for the same doe.
    other = await make_doe(client, owner, tag="LC-TWICE")
    await recorded(client, owner, other["id"], today() - timedelta(days=60), today())
    again = await record_pregnancy(
        client, owner, other["id"], today() - timedelta(days=60), today()
    )
    assert again.status_code == 409, again.text
    async with get_sessionmaker()() as db:
        count = len(
            list(
                (
                    await db.execute(
                        select(BreedingRecord.id).where(
                            BreedingRecord.farm_id == farm_id,
                            BreedingRecord.doe_id == other["id"],
                        )
                    )
                ).scalars()
            )
        )
    assert count == 1


async def test_the_estimate_must_follow_her_last_kidding_and_its_waiting_period(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="VWP-1")
    first = await recorded(
        client, owner, doe["id"], today() - timedelta(days=190), today() - timedelta(days=150)
    )
    kidded_on = today() - timedelta(days=40)
    done = await post_kidding(client, owner, first["id"], date=iso(kidded_on))
    assert done.status_code == 201, done.text
    inside_vwp = await record_pregnancy(
        client, owner, doe["id"], kidded_on + timedelta(days=5), today()
    )
    assert inside_vwp.status_code == 409, inside_vwp.text


async def test_the_pregnancy_picker_lists_only_does_it_can_record(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=5)
    _batch, (quarantined,) = await buy_batch(client, owner, bought)
    ready = await make_doe(client, owner, tag="PICK-READY")
    young = await make_animal(
        client,
        owner,
        "PICK-YOUNG",
        sex="F",
        bucket="FEMALE_KIDS",
        date_of_birth=iso(today() - timedelta(days=200)),
    )
    await make_buck(client, owner, tag="PICK-BUCK")
    pregnant = await make_doe(client, owner, tag="PICK-PREG")
    await recorded(client, owner, pregnant["id"], today() - timedelta(days=60), today())
    page = await client.get(
        "/api/breeding/candidates", params={"kind": "pregnancy_record"}, headers=owner
    )
    assert page.status_code == 200, page.text
    rows = json_objects(page.json()["candidates"])
    listed = {row["id"] for row in rows}
    assert listed == {quarantined, ready["id"], young["id"]}
    by_id = {row["id"]: row for row in rows}
    assert by_id[quarantined]["purchase_date"] == iso(bought)
    assert by_id[quarantined]["current_bucket"] == "QUARANTINE"
    # The ordinary doe picker no longer offers a doe with an open pregnancy.
    does = await client.get("/api/breeding/candidates", params={"kind": "doe"}, headers=owner)
    assert pregnant["id"] not in {row["id"] for row in json_objects(does.json()["candidates"])}


# ---------------------------------------------------------------------------
# E. The kidding window of an estimated record
# ---------------------------------------------------------------------------
async def test_an_estimated_record_kids_inside_its_confirmation_window(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="WIN-1")
    # The estimate implies a 70-day gestation at kidding: the seller was wrong.
    body = await recorded(
        client, owner, doe["id"], today() - timedelta(days=70), today() - timedelta(days=40)
    )
    early = await post_kidding(client, owner, body["id"], date=iso(today() - timedelta(days=41)))
    assert early.status_code == 422, early.text
    on_time = await post_kidding(client, owner, body["id"], date=iso(today()))
    assert on_time.status_code == 201, on_time.text
    # The herd's ordinary 100-200 day band is unchanged for a recorded service.
    assert (await get_animal(client, owner, doe["id"]))["current_bucket"] == "RECOVERY"


async def test_an_estimated_record_refuses_a_kidding_past_its_window(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="WIN-2")
    body = await recorded(
        client, owner, doe["id"], today() - timedelta(days=60), today() - timedelta(days=30)
    )
    async with get_sessionmaker()() as db:
        br = await db.get(BreedingRecord, body["id"])
        farm = await db.get(Farm, int(owner["X-Farm-Id"]))
        assert br is not None and farm is not None
        with pytest.raises(InputShapeError):
            await record_kidding(
                db,
                farm,
                br,
                today() - timedelta(days=30) + timedelta(days=201),
                "NORMAL",
                "",
                [],
            )
        await db.rollback()


# ---------------------------------------------------------------------------
# F. Quarantine release and kidding in quarantine
# ---------------------------------------------------------------------------
async def test_release_places_pregnant_does_by_gestation_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (early, late, due, open_doe) = await buy_batch(client, owner, bought, count=4)
    # Gestation on release day (today): 80, 110 and 140.
    early_br = await recorded(client, owner, early, today() - timedelta(days=80), bought)
    late_br = await recorded(client, owner, late, today() - timedelta(days=110), bought)
    due_br = await recorded(client, owner, due, today() - timedelta(days=140), bought)
    for br in (early_br, late_br, due_br):
        moves = [
            task
            for task in await breeding_tasks(farm_id, json_int(br["id"]))
            if task.category == "BUCKET_MOVE"
        ]
        assert moves == [], "no pen move is scheduled while she is in quarantine"

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text

    assert (await get_animal(client, owner, early))["current_bucket"] == "PREGNANCY_EARLY"
    assert (await get_animal(client, owner, late))["current_bucket"] == "PREGNANCY_LATE"
    assert (await get_animal(client, owner, due))["current_bucket"] == "DELIVERY"
    assert (await get_animal(client, owner, open_doe))["current_bucket"] == "FOUNDATION"

    def moves_of(tasks: list[Task]) -> dict[str, date]:
        return {
            str(task.title_key): task.due_date
            for task in tasks
            if task.category == "BUCKET_MOVE" and task.status == "PENDING"
        }

    early_ekd = today() - timedelta(days=80) + timedelta(days=GESTATION)
    assert moves_of(await breeding_tasks(farm_id, json_int(early_br["id"]))) == {
        "move_to_pregnancy_late": early_ekd - timedelta(days=50),
        "move_to_delivery": early_ekd - timedelta(days=15),
    }
    late_ekd = today() - timedelta(days=110) + timedelta(days=GESTATION)
    assert moves_of(await breeding_tasks(farm_id, json_int(late_br["id"]))) == {
        "move_to_delivery": late_ekd - timedelta(days=15),
    }
    assert moves_of(await breeding_tasks(farm_id, json_int(due_br["id"]))) == {}


async def test_kidding_in_quarantine_keeps_dam_and_kids_there_until_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded_on = bought + timedelta(days=20)
    kidding = await post_kidding(
        client, owner, br["id"], date=iso(kidded_on), kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert kidding.status_code == 201, kidding.text

    kids = await kids_of(dam)
    assert len(kids) == 2
    assert all(kid.current_bucket == "QUARANTINE" for kid in kids)
    assert all(kid.sire_id is None and kid.purchase_batch_id is None for kid in kids)
    assert (await animal_row(dam)).current_bucket == "QUARANTINE"
    # Nursing in quarantine, she is not offered (or accepted) for a new pregnancy.
    picker = await client.get(
        "/api/breeding/candidates", params={"kind": "pregnancy_record"}, headers=owner
    )
    assert dam not in {row["id"] for row in json_objects(picker.json()["candidates"])}
    again = await record_pregnancy(client, owner, dam, kidded_on + timedelta(days=15), today())
    assert again.status_code == 409, again.text

    # A kid born in quarantine leaves it only with its dam's batch.
    refused = await client.post(
        f"/api/animals/{kids[0].id}/move", json={"to_bucket": "FOUNDATION"}, headers=owner
    )
    assert refused.status_code == 409, refused.text

    # The weaning duty cannot run while they are still in quarantine.
    weaning = by_key(await breeding_tasks(farm_id, json_int(br["id"])), "wean_kids")
    assert len(weaning) == 1
    pin_tasks_today(monkeypatch, weaning[0].due_date)
    early_wean = await client.post(f"/api/tasks/{weaning[0].id}/complete", headers=owner)
    assert early_wean.status_code == 409, early_wean.text
    skip = await client.post(
        f"/api/tasks/{weaning[0].id}/skip", json={"reason": "not now"}, headers=owner
    )
    assert skip.status_code == 409, skip.text
    monkeypatch.undo()

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    # The batch's protocol doses went to the bought animals only, never the kids.
    async with get_sessionmaker()() as db:
        from app.models import HealthEvent

        dosed = set(
            (
                await db.execute(
                    select(HealthEvent.animal_id).where(HealthEvent.farm_id == farm_id)
                )
            ).scalars()
        )
    assert dosed == {dam, other}
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    assert (await animal_row(dam)).current_bucket == "RECOVERY"
    assert {kid.current_bucket for kid in await kids_of(dam)} == {"RECOVERY"}
    assert (await animal_row(other)).current_bucket == "FOUNDATION"

    pin_tasks_today(monkeypatch, weaning[0].due_date)
    weaned = await client.post(f"/api/tasks/{weaning[0].id}/complete", headers=owner)
    assert weaned.status_code == 200, weaned.text
    assert (await animal_row(dam)).current_bucket == "RESTING"
    assert sorted(kid.current_bucket for kid in await kids_of(dam)) == [
        "FEMALE_KIDS",
        "MALE_KIDS",
    ]


async def test_a_kid_death_in_quarantine_replans_the_dam(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam, _other) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded_on = bought + timedelta(days=20)
    kidding = await post_kidding(client, owner, br["id"], date=iso(kidded_on), kids=[{"sex": "M"}])
    assert kidding.status_code == 201, kidding.text
    (kid,) = await kids_of(dam)
    died = await client.post(
        f"/api/animals/{kid.id}/status",
        json={"new_status": "DEAD", "date": iso(kidded_on + timedelta(days=3))},
        headers=owner,
    )
    assert died.status_code == 200, died.text
    async with get_sessionmaker()() as db:
        entry = (
            await db.execute(select(KidEntry).where(KidEntry.animal_id == kid.id))
        ).scalar_one()
    assert entry.status == "DIED"
    tasks = await breeding_tasks(farm_id, json_int(br["id"]))
    assert [task.status for task in by_key(tasks, "wean_kids")] == ["SKIPPED"]
    (rest,) = pending(by_key(tasks, "move_to_resting"))

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    assert (await animal_row(dam)).current_bucket == "RECOVERY"
    pin_tasks_today(monkeypatch, max(rest.due_date, today()))
    rested = await client.post(f"/api/tasks/{rest.id}/complete", headers=owner)
    assert rested.status_code == 200, rested.text
    assert (await animal_row(dam)).current_bucket == "RESTING"


async def test_orphaned_quarantine_kids_go_to_the_kid_pens_at_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded_on = bought + timedelta(days=20)
    kidding = await post_kidding(
        client, owner, br["id"], date=iso(kidded_on), kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert kidding.status_code == 201, kidding.text
    await set_status(client, owner, dam, "DEAD")
    kids = await kids_of(dam)
    assert {kid.current_bucket for kid in kids} == {"QUARANTINE"}

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    placed = {kid.sex: kid.current_bucket for kid in await kids_of(dam)}
    assert placed == {"M": "MALE_KIDS", "F": "FEMALE_KIDS"}
    assert (await animal_row(other)).current_bucket == "FOUNDATION"


async def test_the_release_waits_for_kids_left_behind_by_the_batchs_last_animal(
    client: httpx.AsyncClient,
) -> None:
    """The dam was the batch's only bought animal. Once she is gone her
    protocol doses can be given to nobody, but her kids still sit out the
    45 days in quarantine: the release cannot be skipped, and completing it
    puts them in the kid pens."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought, count=1)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidding = await post_kidding(
        client,
        owner,
        br["id"],
        date=iso(bought + timedelta(days=2)),
        kids=[{"sex": "F"}],
    )
    assert kidding.status_code == 201, kidding.text
    died = await client.post(
        f"/api/animals/{dam}/status",
        json={"new_status": "DEAD", "date": iso(bought + timedelta(days=3))},
        headers=owner,
    )
    assert died.status_code == 200, died.text

    duties = await batch_tasks(farm_id, batch_id)
    (release_duty,) = [task for task in duties if task.category == "BUCKET_MOVE"]
    assert release_duty.status == "PENDING"
    others = [task for task in duties if task.category != "BUCKET_MOVE"]
    assert others and all(task.status in ("SKIPPED", "DONE") for task in others)

    skip = await client.post(
        f"/api/tasks/{release_duty.id}/skip", json={"reason": "nothing left"}, headers=owner
    )
    assert skip.status_code == 409, skip.text
    done = await release(client, owner, release_duty.id)
    assert done.status_code == 200, done.text
    (kid,) = await kids_of(dam)
    assert kid.current_bucket == "FEMALE_KIDS"


async def test_a_kid_born_while_the_release_waits_for_its_dam_leaves_with_her(
    client: httpx.AsyncClient,
) -> None:
    """A kidding of a batch dam holds her row (kiddings lock the parents
    first) when the day-45 release starts, and commits while the release
    waits for that row. The release's ordered lock statement finds its rows in
    the snapshot it started with: it hands back the dam, re-checked, but not
    the kid the kidding inserted. The kid must still leave quarantine with
    her, not stay behind a DONE release duty with no way out."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, bought - timedelta(days=140), bought)
    release_id = await work_protocol(client, owner, farm_id, batch_id)

    newborn: KidSpec = {
        "tag": "RACE-K1",
        "tag_is_explicit": True,
        "sex": "F",
        "birth_weight": None,
        "status": "ALIVE",
        "mortality_reported_at": None,
        "colostrum_within_2h": None,
        "navel_dipped": None,
        "dam_rejected": False,
    }
    kidding = get_sessionmaker()()
    try:
        # create_kidding's order: the parents, then the breeding row.
        await kidding.execute(select(Animal.id).where(Animal.id == dam).with_for_update())
        breeding = (
            await kidding.execute(
                select(BreedingRecord)
                .where(BreedingRecord.id == json_int(br["id"]))
                .with_for_update()
            )
        ).scalar_one()
        farm = await kidding.get(Farm, farm_id)
        assert farm is not None
        await record_kidding(kidding, farm, breeding, today(), "NORMAL", "", [newborn])
        await kidding.flush()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as release_client:
            releasing = asyncio.create_task(release(release_client, owner, release_id))
            try:
                await wait_for_lock_waiters(1)
                assert not releasing.done()
                await kidding.commit()
                async with asyncio.timeout(20):
                    released = await releasing
            finally:
                if not releasing.done():
                    releasing.cancel()
    finally:
        await kidding.rollback()
        await kidding.close()

    assert released.status_code == 200, released.text
    assert (await animal_row(dam)).current_bucket == "RECOVERY"
    assert [(kid.tag_number, kid.current_bucket) for kid in await kids_of(dam)] == [
        ("RACE-K1", "RECOVERY")
    ]
    assert (await animal_row(other)).current_bucket == "FOUNDATION"


async def test_a_quarantine_abortion_leaves_her_in_quarantine_with_a_rebreed_prompt(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=10)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, doe_id, bought - timedelta(days=40), bought)
    # quarantine-v2 round B, repair 5 (B3): only a doe tested negative is
    # prompted for breeding.
    await negative_rbpt(farm_id, doe_id, bought + timedelta(days=1))
    lost = await client.post(
        f"/api/breeding/{br['id']}/abort",
        json={"loss_date": iso(today()), "cause": "UNKNOWN"},
        headers=owner,
    )
    assert lost.status_code == 200, lost.text
    assert (await animal_row(doe_id)).current_bucket == "QUARANTINE"
    async with get_sessionmaker()() as db:
        rebreed = list(
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.animal_id == doe_id,
                        Task.category == "REBREED",
                    )
                )
            ).scalars()
        )
    assert [task.status for task in rebreed] == ["PENDING"]


# ---------------------------------------------------------------------------
# G. Counting: KPIs, calibration, cycles and chronology
# ---------------------------------------------------------------------------
async def reports_breeding(client: httpx.AsyncClient, headers: Headers) -> dict[str, Any]:
    resp = await client.get("/api/dashboard/reports", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json()["breeding"])


async def test_estimated_pregnancies_stay_out_of_the_conception_kpis(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    buck = await make_buck(client, owner, tag="KPI-B")
    failing = await make_doe(client, owner, tag="KPI-FAIL")
    service = await make_breeding(
        client, owner, failing["id"], buck["id"], breeding_date=iso(today() - timedelta(days=40))
    )
    await fail_cycle(client, owner, json_int(service["id"]))
    bought = await make_doe(client, owner, tag="KPI-EXT")
    ext = await recorded(
        client, owner, bought["id"], today() - timedelta(days=150), today() - timedelta(days=100)
    )
    kidded = await post_kidding(client, owner, ext["id"])
    assert kidded.status_code == 201, kidded.text

    stats = await reports_breeding(client, owner)
    assert stats["conception_rate"] == 0.0, "only the herd's own assessed service counts"
    assert stats["first_cycle_rate"] == 0.0
    assert stats["kiddings"] == 1, "her kidding and litter still count"

    async with get_sessionmaker()() as db:
        from app.models.helpers import conception_rate

        records = list(
            (
                await db.execute(
                    select(BreedingRecord).where(BreedingRecord.farm_id == int(owner["X-Farm-Id"]))
                )
            ).scalars()
        )
    assert conception_rate(records) == 0.0

    benchmarks = await client.get("/api/owner/benchmarks", headers=owner)
    assert benchmarks.status_code == 200, benchmarks.text
    (farm_row,) = json_objects(benchmarks.json()["farms"])
    assert farm_row["conception_rate"] == 0.0


async def test_a_sale_of_a_pregnant_arrival_leaves_the_conception_rate_alone(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="KPI-SOLD")
    ext = await recorded(client, owner, doe["id"], today() - timedelta(days=60), today())
    await set_status(client, owner, doe["id"], "SOLD")
    record = await client.get(f"/api/breeding/{ext['id']}", headers=owner)
    assert record.json()["outcome"] == "ABORTED"
    assert (await reports_breeding(client, owner))["conception_rate"] is None


async def test_her_next_herd_service_starts_a_fresh_cycle_after_the_waiting_period(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    buck = await make_buck(client, owner, tag="CYC-B")
    doe = await make_doe(client, owner, tag="CYC-D")
    # A herd service that failed before she was covered off-farm.
    first = await make_breeding(
        client, owner, doe["id"], buck["id"], breeding_date=iso(today() - timedelta(days=199))
    )
    await fail_cycle(client, owner, json_int(first["id"]))
    ext = await recorded(
        client, owner, doe["id"], today() - timedelta(days=160), today() - timedelta(days=120)
    )
    kidded_on = today() - timedelta(days=20)
    kidded = await post_kidding(client, owner, ext["id"], date=iso(kidded_on))
    assert kidded.status_code == 201, kidded.text
    # The weaning flow is not under test: the owner corrects her back to the
    # breeding-ready FOUNDATION pen.
    moved = await client.post(
        f"/api/animals/{doe['id']}/move",
        json={
            "to_bucket": "FOUNDATION",
            "history_override": True,
            "reason": "Test: kids weaned off the register",
        },
        headers=owner,
    )
    assert moved.status_code == 200, moved.text
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, doe["id"])
        assert row is not None
        assert row.cull_candidate is False
    too_soon = await client.post(
        "/api/breeding",
        json={
            "doe_id": doe["id"],
            "buck_id": buck["id"],
            "breeding_date": iso(kidded_on + timedelta(days=5)),
        },
        headers=owner,
    )
    assert too_soon.status_code in (400, 409), too_soon.text
    # After the waiting period: a fresh cycle, the off-farm conception ended
    # the run of failed herd services.
    after = await make_breeding(client, owner, doe["id"], buck["id"])
    assert after["heat_cycle_number"] == 1


async def test_a_pre_purchase_estimate_does_not_freeze_the_purchase_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=5)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    await recorded(client, owner, doe_id, bought - timedelta(days=30), bought)
    async with get_sessionmaker()() as db:
        doe = await db.get(Animal, doe_id)
        assert doe is not None
        # Moving the purchase a few days earlier stays possible: the estimated
        # service is no on-farm fact. The confirmation is, and still binds.
        await require_purchase_before_recorded_facts(
            db, doe, bought - timedelta(days=2), seller_records_bind=False
        )
        with pytest.raises(ValueError, match="earliest recorded lifecycle event"):
            await require_purchase_before_recorded_facts(
                db, doe, bought + timedelta(days=1), seller_records_bind=False
            )


async def test_calibration_ignores_estimated_services(client: httpx.AsyncClient) -> None:
    from app.services.simulation_calibration import calibrate_farm_assumptions

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    for index in range(6):
        doe = await make_doe(client, owner, tag=f"CAL-{index}")
        ext = await recorded(
            client,
            owner,
            doe["id"],
            today() - timedelta(days=160),
            today() - timedelta(days=120),
        )
        kidded = await post_kidding(
            client, owner, ext["id"], date=iso(today() - timedelta(days=60))
        )
        assert kidded.status_code == 201, kidded.text
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        result = await calibrate_farm_assumptions(
            db, farm, breed="Osmanabadi", system="semi_intensive", lookback_months=12
        )
    paths = {item.path for item in result.evidence}
    assert "reproduction.conception_rate" not in paths
    assert "reproduction.gestation_months" not in paths
    assert "reproduction.litter_size" in paths, "litters still calibrate"


# ---------------------------------------------------------------------------
# H. Feeding in quarantine
# ---------------------------------------------------------------------------
def test_recipe_rules_for_quarantined_dams_and_kids() -> None:
    ref = date(2027, 1, 1)
    dob = ref - timedelta(days=800)
    kid_dob = ref - timedelta(days=20)
    assert recipe_for_context("QUARANTINE", dob, ref, 1) == "DRY_ROUGHAGE_ONLY"
    assert recipe_for_context("QUARANTINE", dob, ref, 10) == "MAINTENANCE_75_25"
    assert (
        recipe_for_context("QUARANTINE", dob, ref, 10, late_pregnant_or_nursing=True)
        == "LACTATING_60_40"
    )
    # The arrival rest days stay dry roughage only, pregnant or not.
    assert (
        recipe_for_context("QUARANTINE", dob, ref, 1, late_pregnant_or_nursing=True)
        == "DRY_ROUGHAGE_ONLY"
    )
    # A kid born in quarantine is on creep from its first day.
    assert recipe_for_context("QUARANTINE", kid_dob, ref, 0, is_dependent_kid=True) == "CREEP"


async def plan_lines(client: httpx.AsyncClient, headers: Headers) -> list[JsonObject]:
    resp = await client.get("/api/feeding/plan", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_objects(resp.json()["lines"])


async def test_feeding_plan_feeds_quarantined_dams_and_kids(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=40)
    _batch, (late, early, dam, plain) = await buy_batch(client, owner, bought, count=4)
    await recorded(client, owner, late, today() - timedelta(days=105), bought)
    await recorded(client, owner, early, today() - timedelta(days=70), bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=125), bought)
    kidded = await post_kidding(
        client,
        owner,
        br["id"],
        date=iso(today() - timedelta(days=20)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidded.status_code == 201, kidded.text

    lines = [line for line in await plan_lines(client, owner) if line["bucket"] == "QUARANTINE"]
    heads: dict[str, int] = {}
    for line in lines:
        heads[str(line["recipe_code"])] = heads.get(str(line["recipe_code"]), 0) + int(
            line["heads"]
        )
    assert heads.get("LACTATING_60_40") == 2, lines  # the late-pregnant doe and the dam
    # feeding-fu-05: each is fed her own class's amount, on a line of her own.
    classes = {
        line["amount_class"]: line["heads"]
        for line in lines
        if line["recipe_code"] == "LACTATING_60_40"
    }
    assert classes == {"PREGNANCY_LATE": 1, "RECOVERY": 1}, lines
    assert heads.get("MAINTENANCE_75_25") == 2, lines  # the early-pregnant and the open doe
    assert heads.get("CREEP") == 2, lines  # the two kids, 20 days old
    assert plain  # the open doe is the fourth head


async def plan_on(farm_id: int, day: date) -> list[tuple[str, str, int]]:
    """The plan's QUARANTINE lines (recipe, creep band, heads) on ``day``."""
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, day)
    return sorted(
        (str(line["recipe_code"]), str(line["creep_band"]), int(line["heads"]))
        for line in lines
        if line["bucket"] == "QUARANTINE"
    )


async def test_a_kid_put_back_in_quarantine_is_an_ordinary_quarantined_animal(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Born in quarantine to a bought doe, released with her, weaned, then put
    back in the quarantine pen by an owner override (to isolate a cough): it
    is no newborn waiting on its dam's batch release any more. It gets the
    quarantine ration (dry stover, then the 75:25 maintenance TMR), not 0.3 kg
    of kid creep, and leaves by hand like any batchless animal there."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=120)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=75), bought)
    kidded = await post_kidding(
        client, owner, br["id"], date=iso(bought + timedelta(days=30)), kids=[{"sex": "M"}]
    )
    assert kidded.status_code == 201, kidded.text
    release_id = await work_protocol(client, owner, farm_id, batch_id)
    pin_tasks_today(monkeypatch, bought + timedelta(days=45))
    released = await release(client, owner, release_id)
    assert released.status_code == 200, released.text
    (weaning,) = by_key(await breeding_tasks(farm_id, json_int(br["id"])), "wean_kids")
    pin_tasks_today(monkeypatch, weaning.due_date)
    weaned = await client.post(f"/api/tasks/{weaning.id}/complete", headers=owner)
    assert weaned.status_code == 200, weaned.text
    monkeypatch.undo()
    (kid,) = await kids_of(dam)
    assert kid.current_bucket == "MALE_KIDS"

    isolated = await client.post(
        f"/api/animals/{kid.id}/move",
        json={"to_bucket": "QUARANTINE", "history_override": True, "reason": "Cough"},
        headers=owner,
    )
    assert isolated.status_code == 200, isolated.text
    assert await plan_on(farm_id, today()) == [("DRY_ROUGHAGE_ONLY", "None", 1)]
    assert await plan_on(farm_id, today() + timedelta(days=5)) == [("MAINTENANCE_75_25", "None", 1)]

    # A batchless animal leaves QUARANTINE by hand for the pen of its sex
    # (animals-01); FOUNDATION, the doelings' pen, takes no male.
    back = await client.post(
        f"/api/animals/{kid.id}/move", json={"to_bucket": "MALE_KIDS"}, headers=owner
    )
    assert back.status_code == 200, back.text


async def test_a_farm_born_doe_and_daughter_isolated_together_are_not_dam_and_creep_kid(
    client: httpx.AsyncClient,
) -> None:
    """A farm-born doe and her weaned daughter (about four and a half months)
    put in the quarantine pen together by an owner override. Neither was
    born there: the daughter is a grower on the quarantine ration, not on
    the kid creep, and her mother is not a nursing dam on the lactation
    ration."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = await make_doe(client, owner, tag="ISO-DAM")
    br = await recorded(
        client,
        owner,
        json_int(doe["id"]),
        today() - timedelta(days=199),
        today() - timedelta(days=170),
    )
    kidded = await post_kidding(
        client, owner, br["id"], date=iso(today() - timedelta(days=140)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    (weaning,) = by_key(await breeding_tasks(farm_id, json_int(br["id"])), "wean_kids")
    weaned = await client.post(f"/api/tasks/{weaning.id}/complete", headers=owner)
    assert weaned.status_code == 200, weaned.text
    (daughter,) = await kids_of(json_int(doe["id"]))
    assert daughter.current_bucket == "FEMALE_KIDS"

    for animal_id in (json_int(doe["id"]), daughter.id):
        isolated = await client.post(
            f"/api/animals/{animal_id}/move",
            json={"to_bucket": "QUARANTINE", "history_override": True, "reason": "Isolation"},
            headers=owner,
        )
        assert isolated.status_code == 200, isolated.text
    assert await plan_on(farm_id, today() + timedelta(days=5)) == [("MAINTENANCE_75_25", "None", 2)]


async def test_a_quarantined_doe_with_no_release_pending_is_moved_out_before_she_kids(
    client: httpx.AsyncClient,
) -> None:
    """Round 3: only a dam waiting for her purchase batch's release kids in
    quarantine, because that release is what takes her kids out of it. A
    batch whose release is no longer pending (here a legacy batch whose
    release row was closed by hand) has nothing to move them, so the kidding
    is refused until she is moved out, as before breeding-01, and no kid is
    stranded in the quarantine pen."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=20)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    async with get_sessionmaker()() as db:
        (release_row,) = [
            task for task in await batch_tasks(farm_id, batch_id) if task.category == "BUCKET_MOVE"
        ]
        stored = await db.get(Task, release_row.id)
        assert stored is not None
        stored.status = "SKIPPED"
        stored.skipped_at = utcnow()
        stored.skip_reason = "Test fixture: a legacy batch with no pending release"
        await db.commit()

    refused = await post_kidding(client, owner, br["id"], date=iso(today()))
    assert refused.status_code == 409, refused.text
    assert "no purchase-batch release pending" in refused.json()["detail"]
    assert await kids_of(dam) == []
    assert (await animal_row(dam)).current_bucket == "QUARANTINE"


async def test_an_isolated_home_bred_dams_last_kid_death_keeps_her_weaning_plan(
    client: httpx.AsyncClient,
) -> None:
    """Round 3: the owner isolates a home-bred dam in the quarantine pen; her
    only kid, still in RECOVERY, dies. As before breeding-01 she is not
    replanned from there (a postpartum move to RESTING could neither be done
    nor waited out from quarantine): her weaning duty stays and completes,
    leaving her where the owner put her. The kid's birth entry still records
    the neonatal death."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = await make_doe(client, owner, tag="ISO-LOSS")
    doe_id = json_int(doe["id"])
    br = await recorded(
        client, owner, doe_id, today() - timedelta(days=199), today() - timedelta(days=170)
    )
    kidded = await post_kidding(
        client, owner, br["id"], date=iso(today() - timedelta(days=70)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    (kid,) = await kids_of(doe_id)
    assert kid.current_bucket == "RECOVERY"
    isolated = await client.post(
        f"/api/animals/{doe_id}/move",
        json={"to_bucket": "QUARANTINE", "history_override": True, "reason": "Mastitis"},
        headers=owner,
    )
    assert isolated.status_code == 200, isolated.text

    died = await client.post(
        f"/api/animals/{kid.id}/status", json={"new_status": "DEAD"}, headers=owner
    )
    assert died.status_code == 200, died.text
    async with get_sessionmaker()() as db:
        entry = (
            await db.execute(select(KidEntry).where(KidEntry.animal_id == kid.id))
        ).scalar_one()
    assert entry.status == "DIED"
    tasks = await breeding_tasks(farm_id, json_int(br["id"]))
    (weaning,) = by_key(tasks, "wean_kids")
    assert weaning.status == "PENDING"
    assert pending(by_key(tasks, "move_to_resting")) == []

    weaned = await client.post(f"/api/tasks/{weaning.id}/complete", headers=owner)
    assert weaned.status_code == 200, weaned.text
    assert (await animal_row(doe_id)).current_bucket == "QUARANTINE"


async def test_a_batch_dams_weaning_and_postpartum_guards_name_her_pending_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 3 keeps the guards for the dam they were made for: bought in
    kid, kidded in her purchase quarantine, her batch's release still
    pending. Her stillborn litter's postpartum duty can be neither done nor
    skipped there, so it is still waiting when the release takes her to
    RECOVERY."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client,
        owner,
        br["id"],
        date=iso(bought + timedelta(days=10)),
        kids=[{"sex": "M", "status": "STILLBORN"}],
    )
    assert kidded.status_code == 201, kidded.text
    (rest,) = pending(by_key(await breeding_tasks(farm_id, json_int(br["id"])), "move_to_resting"))
    skipped = await client.post(
        f"/api/tasks/{rest.id}/skip", json={"reason": "not now"}, headers=owner
    )
    assert skipped.status_code == 409, skipped.text
    assert "quarantine release" in skipped.json()["detail"]

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    assert (await animal_row(dam)).current_bucket == "RECOVERY"
    pin_tasks_today(monkeypatch, max(rest.due_date, today()))
    rested = await client.post(f"/api/tasks/{rest.id}/complete", headers=owner)
    assert rested.status_code == 200, rested.text
    assert (await animal_row(dam)).current_bucket == "RESTING"


async def test_the_kidding_board_says_where_the_doe_is(client: httpx.AsyncClient) -> None:
    """The kidding dialog tells the crew where the kids will go: with a dam
    still in her purchase quarantine they stay there until her batch's
    release. The board's pregnancies carry the doe's pen for it."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=20)
    _batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    board = await client.get("/api/kidding", headers=owner)
    assert board.status_code == 200, board.text
    listed = [
        row
        for row in json_objects(board.json()["upcoming"]) + json_objects(board.json()["overdue"])
        if row["id"] == br["id"]
    ]
    assert [row["doe_current_bucket"] for row in listed] == ["QUARANTINE"]
    one = await client.get(f"/api/kidding/pregnancies/{br['id']}", headers=owner)
    assert one.status_code == 200, one.text
    assert one.json()["doe_current_bucket"] == "QUARANTINE"


# ---------------------------------------------------------------------------
# I. The migration, both directions
# ---------------------------------------------------------------------------
MIGRATION_FILE = "b3d5f7a9c1e4_unrecorded_service_pregnancies.py"


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("breeding_01_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _columns(connection: Connection) -> set[str]:
    return {
        str(name)
        for (name,) in connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'breeding_records'"
            )
        )
    }


def _origin(connection: Connection, breeding_id: int) -> tuple[Any, ...]:
    return tuple(
        connection.execute(
            text(
                "SELECT service_origin, service_date_estimated, external_sire_note, "
                "external_sire_breed FROM breeding_records WHERE id = :id"
            ),
            {"id": breeding_id},
        ).one()
    )


async def test_the_migration_fails_closed_and_round_trips(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=5)
    _batch, (ext_doe,) = await buy_batch(client, owner, bought)
    ext = await recorded(
        client, owner, ext_doe, bought - timedelta(days=30), bought, external_sire_note="Seller"
    )
    doe = await make_doe(client, owner, tag="MIG-HERD")
    buck = await make_buck(client, owner, tag="MIG-BUCK")
    herd = await make_breeding(client, owner, doe["id"], buck["id"])
    ext_id, herd_id = json_int(ext["id"]), json_int(herd["id"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            # The upgraded CHECKs, from the live schema.
            for statement in (
                # A herd service carrying an off-farm sire note.
                "UPDATE breeding_records SET external_sire_note = 'x' WHERE id = :herd",
                # An off-farm service with a recorded date.
                "UPDATE breeding_records SET service_date_estimated = false WHERE id = :ext",
                # An estimated row waiting for a scan.
                "UPDATE breeding_records SET service_date_estimated = true WHERE id = :herd",
                # An unknown origin.
                "UPDATE breeding_records SET service_origin = 'NEIGHBOUR' WHERE id = :ext",
            ):
                savepoint = await connection.begin_nested()
                with pytest.raises(IntegrityError):
                    await connection.execute(text(statement), {"herd": herd_id, "ext": ext_id})
                await savepoint.rollback()

            # Fails closed while an off-farm or estimated pregnancy exists.
            savepoint = await connection.begin_nested()
            with pytest.raises(DBAPIError, match="off-farm or"):
                await connection.run_sync(_run, "downgrade")
            await savepoint.rollback()
            assert await connection.run_sync(_origin, ext_id) == (
                "EXTERNAL",
                True,
                "Seller",
                None,
            )

            # Without one it downgrades: the columns go, the old sire rule is back.
            await connection.execute(
                text("DELETE FROM tasks WHERE breeding_record_id = :id"), {"id": ext_id}
            )
            await connection.execute(
                text("DELETE FROM breeding_records WHERE id = :id"), {"id": ext_id}
            )
            await connection.run_sync(_run, "downgrade")
            assert not (
                {"service_origin", "service_date_estimated", "external_sire_note"}
                & await connection.run_sync(_columns)
            )
            legacy = (
                await connection.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                        "WHERE conname = 'ck_breeding_records_sire_identity'"
                    )
                )
            ).scalar_one()
            assert "service_origin" not in legacy and "semen_sire_name" in legacy

            # And up again: every existing row is an ordinary herd service.
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_origin, herd_id) == ("HERD", False, None, None)
        finally:
            await transaction.rollback()


def test_restore_floor_knows_the_new_revision() -> None:
    import subprocess

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), "b3d5f7a9c1e4"], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


def test_service_origin_wire_vocabulary_matches_the_model() -> None:
    from typing import get_args

    from app.models import ServiceOrigin
    from app.schemas.breeding import ServiceOriginStr

    assert set(get_args(ServiceOriginStr)) == {origin.value for origin in ServiceOrigin}
