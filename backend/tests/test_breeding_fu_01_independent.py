"""breeding-fu-01, independent tests (tester, round 1).

Aimed at what the implementer's own tests leave out:

D1, the herd sire of record:
* the whole point of naming the real sire: his daughter later meets the
  inbreeding fence when the same buck is put to her;
* the list's edges on the birth and departure days, an estimated (not
  recorded) birth date, paging and the default as_of;
* a buck who died after covering her still sires the kids;
* who may use it (a manager lists but cannot name), another farm's buck, and
  a refused sire that leaves nothing behind;
* an Idempotency-Key used for another body is not replayed.

D2, a loss for as long as a kidding:
* the loss and kidding windows of one estimated pregnancy end on the same
  day; a loss before the confirmation is still refused; one just past the
  old estimate + 200 line is recorded and frees her for service;
* a pregnancy recorded with a NAMED herd buck (HERD origin, estimated date)
  is anchored the same way;
* the revision over mixed pre-existing rows (an administrative close far
  past the line, a herd loss on its last day), its CHECK identical to the
  model's, and its offline (--sql) downgrade preflight.

Rider 8, the owner's override out of quarantine, at each pen boundary of the
gestation calendar; a pen outside the workflow; a manager; and after a loss.

Every date is an offset from the farm's own today.
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text
from sqlalchemy.exc import DBAPIError

from app.db import get_engine, get_sessionmaker
from app.models import Animal, BreedingRecord, Task, WeightRecord
from app.models.species import GOAT_PROFILE
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .test_breeding_01_independent import move_duties, tasks_of_breeding
from .test_breeding_extended import make_animal, make_doe, post_kidding, worker_headers
from .test_breeding_unrecorded_service import buy_batch
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ENDPOINT = "/api/breeding/unrecorded-service"
CANDIDATES = "/api/breeding/candidates"
KIND = "herd_sire_of_record"
MAX_GESTATION = GOAT_PROFILE.max_gestation_days
GESTATION = GOAT_PROFILE.gestation_days
MIGRATION_FILE = "c5e7f9b1d3a6_estimated_pregnancy_loss_window.py"
CONSTRAINT = "ck_breeding_loss_within_max_gestation"


def iso(day: date) -> str:
    return day.isoformat()


def days_ago(days: int) -> date:
    return today() - timedelta(days=days)


async def a_male(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    dob: date | None = None,
    estimated_dob: date | None = None,
    bucket: str = "BREEDING",
    weight_kg: float | None = 45.0,
    weight_date: date | None = None,
) -> JsonObject:
    overrides: dict[str, object] = {}
    if dob is not None:
        overrides["date_of_birth"] = iso(dob)
    if estimated_dob is not None:
        overrides["estimated_dob"] = iso(estimated_dob)
    if weight_kg is not None:
        overrides["weight_kg"] = weight_kg
        overrides["weight_date"] = iso(weight_date or today())
    return await make_animal(client, headers, tag, sex="M", bucket=bucket, **overrides)


async def sire_page(
    client: httpx.AsyncClient, headers: Headers, as_of: date | None = None, **params: object
) -> JsonObject:
    query: dict[str, object] = {"kind": KIND, "limit": 100} | params
    if as_of is not None:
        query["as_of"] = iso(as_of)
    resp = await client.get(CANDIDATES, params=query, headers=headers)  # type: ignore[arg-type]
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def sires(
    client: httpx.AsyncClient, headers: Headers, as_of: date | None = None
) -> dict[int, JsonObject]:
    page = await sire_page(client, headers, as_of)
    rows = {json_int(row["id"]): row for row in json_objects(page["candidates"])}
    assert page["total"] == len(rows)
    return rows


async def leave_herd(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, status: str, on: date
) -> None:
    resp = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": status, "date": iso(on)},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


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


async def post_loss(
    client: httpx.AsyncClient, headers: Headers, record_id: int, loss_date: date
) -> httpx.Response:
    return await client.post(
        f"/api/breeding/{record_id}/abort",
        json={"loss_date": iso(loss_date), "cause": "DISEASE", "notes": "Found aborted"},
        headers=headers,
    )


async def records_of(doe_id: int) -> list[BreedingRecord]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(BreedingRecord)
                    .where(BreedingRecord.doe_id == doe_id)
                    .order_by(BreedingRecord.id)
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


async def pending_tasks_of_animal(animal_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.animal_id == animal_id, Task.status == "PENDING")
                )
            ).scalars()
        )


async def recorded_in_kid(
    client: httpx.AsyncClient,
    owner: Headers,
    monkeypatch: pytest.MonkeyPatch,
    tag: str,
    *,
    confirmed_on: date,
    months_days: int = 183,
    buck_id: int | None = None,
) -> JsonObject:
    """A doe on the farm for years, found "six months pregnant": the estimate
    is `months_days` before `confirmed_on`, and it is recorded on that day
    (the record refuses an estimate more than 200 days before the day it is
    entered)."""
    doe = await make_doe(client, owner, tag=tag)
    estimate = confirmed_on - timedelta(days=months_days)
    extra: dict[str, object] = {} if buck_id is None else {"buck_id": buck_id}
    with monkeypatch.context() as patch:
        patch.setattr("app.api.breeding.today", lambda *_args, **_kwargs: confirmed_on)
        resp = await post_pregnancy(
            client, owner, json_int(doe["id"]), estimate, confirmed_on, **extra
        )
    assert resp.status_code == 201, resp.text
    body = json_object(resp.json())
    assert body["service_date_estimated"] is True
    assert body["breeding_date"] == iso(estimate)
    assert body["ultrasound_result_date"] == iso(confirmed_on)
    return body


# ---------------------------------------------------------------------------
# D1. The herd sire of record
# ---------------------------------------------------------------------------
async def test_the_named_onboarded_sire_reaches_his_daughter_and_the_inbreeding_fence(
    client: httpx.AsyncClient,
) -> None:
    """NAWAB has served the herd since before go-live; his only weight is
    the import's, today. The mating picker cannot list him for the estimate,
    the herd-sire picker does, the record names him, his daughter carries
    his sire_id, and when she has grown the fence refuses to put him to her
    (an EXTERNAL record would have let that mating through)."""
    owner = await owner_with_farm(client)
    estimate = days_ago(155)
    confirmed_on = days_ago(100)
    nawab = await a_male(client, owner, "NAWAB", dob=days_ago(600))
    nawab_id = json_int(nawab["id"])
    mating = await client.get(
        CANDIDATES, params={"kind": "buck", "as_of": iso(estimate)}, headers=owner
    )
    assert mating.status_code == 200, mating.text
    assert nawab_id not in {json_int(row["id"]) for row in mating.json()["candidates"]}
    assert nawab_id in await sires(client, owner, estimate)

    doe = await make_doe(client, owner, tag="LAXMI")
    created = await post_pregnancy(
        client, owner, json_int(doe["id"]), estimate, confirmed_on, buck_id=nawab_id
    )
    assert created.status_code == 201, created.text
    record = json_object(created.json())
    assert record["service_origin"] == "HERD"
    assert record["buck_id"] == nawab_id
    assert record["external_sire_note"] is None

    kidding = await post_kidding(client, owner, json_int(record["id"]), kids=[{"sex": "F"}])
    assert kidding.status_code == 201, kidding.text
    (daughter,) = await kids_of(json_int(doe["id"]))
    assert daughter.sire_id == nawab_id

    # A year on (a fixture edit: the clock cannot move): a grown doeling,
    # weighed, in FOUNDATION, eligible for service on her own.
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, daughter.id)
        assert row is not None
        row.date_of_birth = days_ago(420)
        row.current_bucket = "FOUNDATION"
        db.add(WeightRecord(farm_id=row.farm_id, animal_id=row.id, date=today(), weight_kg=28.0))
        await db.commit()
    does = await client.get(CANDIDATES, params={"kind": "doe"}, headers=owner)
    assert does.status_code == 200, does.text
    assert daughter.id in {json_int(row["id"]) for row in does.json()["candidates"]}
    assert nawab_id in {
        json_int(row["id"])
        for row in (await client.get(CANDIDATES, params={"kind": "buck"}, headers=owner)).json()[
            "candidates"
        ]
    }

    refused = await client.post(
        "/api/breeding",
        json={"doe_id": daughter.id, "buck_id": nawab_id, "breeding_date": iso(today())},
        headers=owner,
    )
    assert refused.status_code in {409, 422}, refused.text
    assert "close kin" in refused.json()["detail"]
    assert await records_of(daughter.id) == []


async def test_the_herd_sire_list_on_the_birth_and_departure_boundaries(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    estimate = days_ago(60)
    old_weight = estimate - timedelta(days=200)
    born_day_before = await a_male(
        client,
        owner,
        "M-DOB-1",
        dob=estimate - timedelta(days=1),
        bucket="MALE_KIDS",
        weight_kg=None,
    )
    estimated_before = await a_male(
        client,
        owner,
        "M-EST-30",
        estimated_dob=estimate - timedelta(days=30),
        bucket="MALE_KIDS",
        weight_kg=None,
    )
    estimated_on = await a_male(
        client, owner, "M-EST-0", estimated_dob=estimate, bucket="MALE_KIDS", weight_kg=None
    )
    sold_next_day = await a_male(
        client, owner, "B-SOLD+1", dob=days_ago(900), weight_date=old_weight
    )
    culled_on = await a_male(client, owner, "B-CULL-0", dob=days_ago(900), weight_date=old_weight)
    await leave_herd(
        client, owner, json_int(sold_next_day["id"]), "SOLD", estimate + timedelta(days=1)
    )
    await leave_herd(client, owner, json_int(culled_on["id"]), "CULLED", estimate)

    rows = await sires(client, owner, estimate)
    assert set(rows) == {
        json_int(born_day_before["id"]),
        json_int(estimated_before["id"]),
        json_int(sold_next_day["id"]),
    }
    sold_row = rows[json_int(sold_next_day["id"])]
    assert sold_row["status"] == "SOLD"
    assert sold_row["departed_on"] == iso(estimate + timedelta(days=1))
    assert rows[json_int(estimated_before["id"])]["effective_dob"] == iso(
        estimate - timedelta(days=30)
    )

    # Paged in tag order, with the whole list's total on every page.
    first = await sire_page(client, owner, estimate, limit=1, offset=0)
    last = await sire_page(client, owner, estimate, limit=1, offset=2)
    assert first["total"] == last["total"] == 3
    assert [row["tag_number"] for row in first["candidates"]] == ["B-SOLD+1"]
    assert [row["tag_number"] for row in last["candidates"]] == ["M-EST-30"]

    # The record follows the list: sold the day after, accepted; culled on
    # the day, refused; born (estimated) on the day, refused as a chronology.
    sold_doe = await make_doe(client, owner, tag="D-S1")
    accepted = await post_pregnancy(
        client, owner, json_int(sold_doe["id"]), estimate, today(), buck_id=sold_next_day["id"]
    )
    assert accepted.status_code == 201, accepted.text
    culled_doe = await make_doe(client, owner, tag="D-C0")
    refused = await post_pregnancy(
        client, owner, json_int(culled_doe["id"]), estimate, today(), buck_id=culled_on["id"]
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "B-CULL-0 was not in the herd on the estimated service date"
    young_doe = await make_doe(client, owner, tag="D-E0")
    unborn = await post_pregnancy(
        client, owner, json_int(young_doe["id"]), estimate, today(), buck_id=estimated_on["id"]
    )
    assert unborn.status_code == 422, unborn.text
    assert await records_of(json_int(culled_doe["id"])) == []
    assert await records_of(json_int(young_doe["id"])) == []


async def test_without_as_of_a_male_who_has_left_is_not_listed(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    await a_male(client, owner, "B-HERE", dob=days_ago(900))
    gone = await a_male(client, owner, "B-GONE", dob=days_ago(900), weight_date=days_ago(100))
    await leave_herd(client, owner, json_int(gone["id"]), "SOLD", days_ago(1))
    page = await sire_page(client, owner)
    assert [row["tag_number"] for row in page["candidates"]] == ["B-HERE"]
    assert page["total"] == 1
    (row,) = json_objects(page["candidates"])
    assert row["status"] == "ACTIVE" and row["departed_on"] is None


async def test_a_buck_who_died_after_covering_her_still_sires_her_kids(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    estimate = days_ago(155)
    buck = await a_male(client, owner, "B-LATE", dob=days_ago(900), weight_date=days_ago(400))
    await leave_herd(client, owner, json_int(buck["id"]), "DEAD", estimate + timedelta(days=20))
    rows = await sires(client, owner, estimate)
    assert rows[json_int(buck["id"])]["status"] == "DEAD"
    doe = await make_doe(client, owner, tag="D-WIDOW")
    created = await post_pregnancy(
        client, owner, json_int(doe["id"]), estimate, days_ago(100), buck_id=buck["id"]
    )
    assert created.status_code == 201, created.text
    kidding = await post_kidding(
        client, owner, json_int(created.json()["id"]), kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert kidding.status_code == 201, kidding.text
    assert {kid.sire_id for kid in await kids_of(json_int(doe["id"]))} == {json_int(buck["id"])}


async def test_a_manager_may_list_the_sires_but_never_names_one(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    estimate = days_ago(60)
    here = await a_male(client, owner, "B-HERE", dob=days_ago(900))
    gone = await a_male(client, owner, "B-GONE", dob=days_ago(900), weight_date=days_ago(300))
    await leave_herd(client, owner, json_int(gone["id"]), "SOLD", estimate - timedelta(days=1))
    assert set(await sires(client, manager, estimate)) == {json_int(here["id"])}
    # A doe bought in kid (the manager's case) with a herd buck named is
    # still the owner's decision, whether the buck was in the herd or not.
    _batch, (doe_id,) = await buy_batch(client, owner, days_ago(2))
    for buck in (here, gone):
        resp = await post_pregnancy(
            client, manager, doe_id, estimate, days_ago(2), buck_id=buck["id"]
        )
        assert resp.status_code == 403, resp.text
    assert await records_of(doe_id) == []


async def test_another_farms_buck_is_not_found_and_a_refused_sire_leaves_no_trace(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, "other@farm.in", "Beta Farm")
    estimate = days_ago(60)
    foreign = await a_male(client, other, "B-FOREIGN", dob=days_ago(900))
    gone = await a_male(client, owner, "B-GONE", dob=days_ago(900), weight_date=days_ago(300))
    await leave_herd(client, owner, json_int(gone["id"]), "SOLD", estimate - timedelta(days=10))
    doe = await make_doe(client, owner, tag="D-TRACE")
    doe_id = json_int(doe["id"])

    not_found = await post_pregnancy(
        client, owner, doe_id, estimate, today(), buck_id=foreign["id"]
    )
    assert not_found.status_code == 404, not_found.text
    refused = await post_pregnancy(client, owner, doe_id, estimate, today(), buck_id=gone["id"])
    assert refused.status_code == 409, refused.text
    assert await records_of(doe_id) == []
    assert await pending_tasks_of_animal(doe_id) == []
    assert (await animal_row(doe_id)).current_bucket == "FOUNDATION"

    # The owner then records her as covered off the farm: saved, and moved
    # to the pen of her gestation day.
    saved = await post_pregnancy(
        client, owner, doe_id, estimate, today(), external_sire_note="Neighbour's buck"
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["service_origin"] == "EXTERNAL"
    assert (await animal_row(doe_id)).current_bucket == "PREGNANCY_EARLY"


async def test_a_key_is_never_replayed_for_another_body(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    estimate = days_ago(60)
    first_buck = await a_male(client, owner, "B-ONE", dob=days_ago(900))
    second_buck = await a_male(client, owner, "B-TWO", dob=days_ago(900))
    doe = await make_doe(client, owner, tag="D-KEYED")
    keyed = owner | {"Idempotency-Key": "breeding-fu-01-independent-key"}
    first = await post_pregnancy(
        client, keyed, json_int(doe["id"]), estimate, today(), buck_id=first_buck["id"]
    )
    assert first.status_code == 201, first.text
    other_body = await post_pregnancy(
        client, keyed, json_int(doe["id"]), estimate, today(), buck_id=second_buck["id"]
    )
    assert other_body.status_code == 409, other_body.text
    assert "different request" in other_body.json()["detail"]
    replay = await post_pregnancy(
        client, keyed, json_int(doe["id"]), estimate, today(), buck_id=first_buck["id"]
    )
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json()["id"] == first.json()["id"]
    (only,) = await records_of(json_int(doe["id"]))
    assert only.buck_id == json_int(first_buck["id"])


# ---------------------------------------------------------------------------
# D2. A loss for as long as a kidding
# ---------------------------------------------------------------------------
async def test_the_loss_and_kidding_windows_of_one_estimate_end_on_the_same_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmed_on = days_ago(205)
    last_day = confirmed_on + timedelta(days=MAX_GESTATION)
    assert last_day < today()
    owner = await owner_with_farm(client)
    lost = await recorded_in_kid(client, owner, monkeypatch, "D-LOSS", confirmed_on=confirmed_on)
    kidded = await recorded_in_kid(client, owner, monkeypatch, "D-KID", confirmed_on=confirmed_on)

    late_kidding = await post_kidding(
        client, owner, json_int(kidded["id"]), date=iso(last_day + timedelta(days=1))
    )
    assert late_kidding.status_code == 422, late_kidding.text
    late_loss = await post_loss(client, owner, json_int(lost["id"]), last_day + timedelta(days=1))
    assert late_loss.status_code == 422, late_loss.text

    on_time_kidding = await post_kidding(client, owner, json_int(kidded["id"]), date=iso(last_day))
    assert on_time_kidding.status_code == 201, on_time_kidding.text
    on_time_loss = await post_loss(client, owner, json_int(lost["id"]), last_day)
    assert on_time_loss.status_code == 200, on_time_loss.text
    assert on_time_loss.json()["outcome"] == "ABORTED"


async def test_a_loss_just_past_the_old_line_frees_her_but_none_before_her_confirmation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirmed 30 days ago, estimate 183 days before that. Before the fix
    a loss on the estimate + 201 was refused and she stayed 'pregnant': in a
    pregnancy pen, unservable, with a kidding-due duty running overdue."""
    owner = await owner_with_farm(client)
    confirmed_on = days_ago(30)
    body = await recorded_in_kid(client, owner, monkeypatch, "D-FREE", confirmed_on=confirmed_on)
    record_id = json_int(body["id"])
    doe_id = json_int(body["doe_id"])
    estimate = date.fromisoformat(str(body["breeding_date"]))
    assert (await animal_row(doe_id)).current_bucket == "DELIVERY"

    early = await post_loss(client, owner, record_id, confirmed_on - timedelta(days=1))
    assert early.status_code == 422, early.text
    assert early.json()["detail"] == "Pregnancy loss date cannot be before pregnancy confirmation"

    loss_day = estimate + timedelta(days=MAX_GESTATION + 1)
    saved = await post_loss(client, owner, record_id, loss_day)
    assert saved.status_code == 200, saved.text
    assert saved.json()["loss_date"] == iso(loss_day)
    assert (await animal_row(doe_id)).current_bucket == "RESTING"
    # None of the pregnancy's duties is left running (no overdue kidding).
    assert all(task.status != "PENDING" for task in await tasks_of_breeding(record_id))
    # She is back among the does that can be served.
    does = await client.get(CANDIDATES, params={"kind": "doe"}, headers=owner)
    assert does.status_code == 200, does.text
    assert doe_id in {json_int(row["id"]) for row in does.json()["candidates"]}


async def test_a_named_herd_bucks_estimated_pregnancy_is_anchored_on_its_confirmation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    confirmed_on = days_ago(30)
    buck = await a_male(client, owner, "B-NAMED", dob=days_ago(1200), weight_date=days_ago(800))
    body = await recorded_in_kid(
        client,
        owner,
        monkeypatch,
        "D-NAMED",
        confirmed_on=confirmed_on,
        buck_id=json_int(buck["id"]),
    )
    assert body["service_origin"] == "HERD" and body["buck_id"] == buck["id"]
    estimate = date.fromisoformat(str(body["breeding_date"]))
    loss_day = estimate + timedelta(days=210)
    saved = await post_loss(client, owner, json_int(body["id"]), loss_day)
    assert saved.status_code == 200, saved.text
    assert saved.json()["loss_date"] == iso(loss_day)


# ---------------------------------------------------------------------------
# D2. The revision
# ---------------------------------------------------------------------------
ABORT_SQL = (
    "UPDATE breeding_records SET outcome = 'ABORTED', pregnant = false, loss_date = :day, "
    "loss_cause = :cause, loss_recorded_at = timezone('UTC', now()) WHERE id = :id"
)
CONSTRAINT_DEF_SQL = (
    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name "
    "AND conrelid = 'breeding_records'::regclass"
)


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("breeding_fu_01_independent_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _constraint_def(connection: Connection) -> str:
    return str(connection.execute(text(CONSTRAINT_DEF_SQL), {"name": CONSTRAINT}).scalar_one())


def _mixed_round_trip(
    connection: Connection,
    estimated_id: int,
    estimate: date,
    herd_id: int,
    service: date,
) -> None:
    as_built = _constraint_def(connection)
    assert "ultrasound_result_date" in as_built, as_built
    # Rows the older rule already admitted: an administrative close far past
    # the estimate + 200 (a doe sold while 'pregnant') and a herd loss on its
    # very last day. Neither may block the downgrade or be changed by it.
    connection.execute(
        text(ABORT_SQL),
        {
            "day": estimate + timedelta(days=MAX_GESTATION + 30),
            "cause": "ANIMAL_STATUS_CHANGE",
            "id": estimated_id,
        },
    )
    connection.execute(
        text(ABORT_SQL),
        {"day": service + timedelta(days=MAX_GESTATION), "cause": "UNKNOWN", "id": herd_id},
    )
    before = connection.execute(
        text(
            "SELECT id, loss_date, loss_cause, outcome FROM breeding_records "
            "WHERE id IN (:a, :b) ORDER BY id"
        ),
        {"a": estimated_id, "b": herd_id},
    ).all()
    _run(connection, "downgrade")
    downgraded = _constraint_def(connection)
    assert "ultrasound_result_date" not in downgraded, downgraded
    _run(connection, "upgrade")
    after = connection.execute(
        text(
            "SELECT id, loss_date, loss_cause, outcome FROM breeding_records "
            "WHERE id IN (:a, :b) ORDER BY id"
        ),
        {"a": estimated_id, "b": herd_id},
    ).all()
    assert after == before
    # The migration's CHECK is exactly the model's (the test schema is built
    # from the models): PostgreSQL normalises both to the same text.
    assert _constraint_def(connection) == as_built


async def confirmed_herd_service(client: httpx.AsyncClient, owner: Headers, service: date) -> int:
    buck = await a_male(client, owner, "B-HERD", dob=days_ago(900), weight_date=days_ago(400))
    doe = await make_doe(client, owner, tag="D-HERD")
    created = await client.post(
        "/api/breeding",
        json={"doe_id": doe["id"], "buck_id": buck["id"], "breeding_date": iso(service)},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    record_id = json_int(created.json()["id"])
    scan = await client.post(
        f"/api/breeding/{record_id}/ultrasound",
        json={"pregnant": True, "date": iso(service + timedelta(days=60)), "kid_count": 1},
        headers=owner,
    )
    assert scan.status_code == 200, scan.text
    return record_id


async def test_the_revision_round_trips_over_rows_the_old_rule_admitted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    confirmed_on = days_ago(60)
    body = await recorded_in_kid(client, owner, monkeypatch, "D-MIX", confirmed_on=confirmed_on)
    estimate = date.fromisoformat(str(body["breeding_date"]))
    service = days_ago(230)
    herd_id = await confirmed_herd_service(client, owner, service)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(
                _mixed_round_trip, json_int(body["id"]), estimate, herd_id, service
            )
        finally:
            await transaction.rollback()


def _offline_downgrade_preflight() -> str:
    """The DO block `alembic downgrade --sql` emits (env.py's offline mode:
    literal binds, named paramstyle)."""
    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        dialect_opts={"paramstyle": "named"},
        opts={"as_sql": True, "output_buffer": buffer, "literal_binds": True},
    )
    with Operations.context(context):
        _load_migration().downgrade()
    sql = buffer.getvalue()
    start = sql.index("DO $$")
    end = sql.index("END $$", start) + len("END $$")
    return sql[start:end]


def _offline_refusal(connection: Connection, record_id: int, late: date) -> str | None:
    preflight = _offline_downgrade_preflight()
    clean = connection.begin_nested()
    connection.exec_driver_sql(preflight)
    clean.rollback()
    stranded = connection.begin_nested()
    connection.execute(text(ABORT_SQL), {"day": late, "cause": "UNKNOWN", "id": record_id})
    try:
        connection.exec_driver_sql(preflight)
    except DBAPIError as exc:
        stranded.rollback()
        return str(exc)
    stranded.rollback()
    return None


async def test_the_offline_downgrade_refuses_and_names_the_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    confirmed_on = days_ago(30)
    body = await recorded_in_kid(client, owner, monkeypatch, "D-SQL", confirmed_on=confirmed_on)
    estimate = date.fromisoformat(str(body["breeding_date"]))
    record_id = json_int(body["id"])
    async with get_engine().connect() as connection:
        refusal = await connection.run_sync(
            _offline_refusal, record_id, estimate + timedelta(days=210)
        )
        await connection.rollback()
    assert refusal is not None, "the offline preflight let a stranded loss through"
    assert f"breeding record {record_id} records a loss beyond day 200" in refusal, refusal


# ---------------------------------------------------------------------------
# Rider 8. The owner's override out of quarantine
# ---------------------------------------------------------------------------
async def override(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, bucket: str
) -> httpx.Response:
    return await client.post(
        f"/api/animals/{animal_id}/move",
        json={"to_bucket": bucket, "history_override": True, "reason": "Owner correction"},
        headers=headers,
    )


PREGNANCY_PENS = ("BREEDING", "PREGNANCY_EARLY", "PREGNANCY_LATE", "DELIVERY")


@pytest.mark.parametrize(
    ("gestation_day", "pen"),
    [
        (99, "PREGNANCY_EARLY"),
        (100, "PREGNANCY_LATE"),
        (134, "PREGNANCY_LATE"),
        (135, "DELIVERY"),
    ],
)
async def test_an_override_follows_her_gestation_day_across_the_pen_boundaries(
    client: httpx.AsyncClient, gestation_day: int, pen: str
) -> None:
    owner = await owner_with_farm(client)
    bought = days_ago(2)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = days_ago(gestation_day)
    created = await post_pregnancy(client, owner, doe_id, estimate, bought)
    assert created.status_code == 201, created.text
    breeding_id = json_int(created.json()["id"])

    for wrong in PREGNANCY_PENS:
        if wrong == pen:
            continue
        refused = await override(client, owner, doe_id, wrong)
        assert refused.status_code == 409, (wrong, refused.text)
        assert refused.json()["reason"] == "ILLEGAL_MOVE"
        assert refused.json()["params"]["allowed"] == [pen]
    assert (await animal_row(doe_id)).current_bucket == "QUARANTINE"

    moved = await override(client, owner, doe_id, pen)
    assert moved.status_code == 200, moved.text
    assert (await animal_row(doe_id)).current_bucket == pen
    ekd = estimate + timedelta(days=GESTATION)
    expected: dict[str, date] = {}
    if ekd - timedelta(days=50) > today():
        expected["move_to_pregnancy_late"] = ekd - timedelta(days=50)
    if ekd - timedelta(days=15) > today():
        expected["move_to_delivery"] = ekd - timedelta(days=15)
    assert move_duties(await tasks_of_breeding(breeding_id)) == expected


async def test_an_override_never_takes_her_out_of_the_workflow_and_a_manager_cannot(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager@farm.in")
    bought = days_ago(2)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    created = await post_pregnancy(client, owner, doe_id, days_ago(60), bought)
    assert created.status_code == 201, created.text
    for pen in ("FOUNDATION", "RESTING"):
        refused = await override(client, owner, doe_id, pen)
        assert refused.status_code == 409, (pen, refused.text)
        assert "open breeding or pregnancy" in refused.json()["detail"]
    by_manager = await override(client, manager, doe_id, "PREGNANCY_EARLY")
    assert by_manager.status_code == 403, by_manager.text
    assert (await animal_row(doe_id)).current_bucket == "QUARANTINE"


async def test_after_a_loss_in_quarantine_the_override_to_breeding_is_open_again(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = days_ago(2)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    created = await post_pregnancy(client, owner, doe_id, days_ago(60), bought)
    assert created.status_code == 201, created.text
    lost = await post_loss(client, owner, json_int(created.json()["id"]), today())
    assert lost.status_code == 200, lost.text
    assert (await animal_row(doe_id)).current_bucket == "QUARANTINE"
    # quarantine-v2 round B, repair 5 (B3): only once tested negative.
    await negative_rbpt(int(owner["X-Farm-Id"]), doe_id, today())
    moved = await override(client, owner, doe_id, "BREEDING")
    assert moved.status_code == 200, moved.text
    assert (await animal_row(doe_id)).current_bucket == "BREEDING"
    async with get_sessionmaker()() as db:
        open_records = (
            await db.execute(
                select(func.count())
                .select_from(BreedingRecord)
                .where(
                    BreedingRecord.doe_id == doe_id,
                    BreedingRecord.outcome == "CONFIRMED_PREGNANT",
                )
            )
        ).scalar_one()
    assert open_records == 0
