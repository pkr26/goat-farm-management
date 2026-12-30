"""breeding-fu-01: pregnancies recorded from unrecorded services.

D1. The owner names the real herd sire. The "Bought pregnant / off-farm buck"
dialog listed herd bucks through the mating picker (kind=buck): in FOUNDATION
or BREEDING now, of sire age, hold-free and weighed at 25 kg or more ON the
estimated service date. When an existing herd is onboarded, a buck's only
weight is dated at the import, after the estimate, so the real sire was not
listed; the owner had to pick "off-farm buck", the record went EXTERNAL with
no sire on any kid, and the inbreeding fence could not see a later
sire-to-daughter mating. The service itself accepted any male, even one sold
long before the estimate. Now kind=herd_sire_of_record lists every male of
the farm born before the estimate and in the herd on it (ACTIVE, or departed
strictly after it), in any pen, with no weight, age or hold gate, and the
service refuses a buck who was not in the herd on the estimate (409).

D2. A loss is accepted for as long as a kidding is. record_kidding anchors an
estimated row's window on its confirmation (C to C + 200); mark_aborted and
ck_breeding_loss_within_max_gestation anchored on the estimate, so a seller's
"six months pregnant" (estimate about C - 183) left about 17 days to record a
loss. Now an estimated row's loss stops at C + 200, in the service and in the
database (revision c5e7f9b1d3a6), and herd rows keep the service + 200.

Riders: a retried POST with the same Idempotency-Key replays the 201, and an
owner override out of quarantine takes a doe recorded pregnant only to the
pen of her gestation day.

Every date is an offset from the farm's own today.
"""

from __future__ import annotations

from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text
from sqlalchemy.exc import IntegrityError

from app.db import get_engine, get_sessionmaker
from app.models import Animal, BreedingRecord
from app.models.species import GOAT_PROFILE
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .test_breeding_01_independent import move_duties, tasks_of_breeding
from .test_breeding_extended import make_animal, make_doe, post_kidding, worker_headers
from .test_breeding_unrecorded_service import buy_batch
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ENDPOINT = "/api/breeding/unrecorded-service"
KIND = "herd_sire_of_record"
MAX_GESTATION = GOAT_PROFILE.max_gestation_days
REVISION = "c5e7f9b1d3a6"
DOWN_REVISION = "a9c1e3f5b7d2"
MIGRATION_FILE = f"{REVISION}_estimated_pregnancy_loss_window.py"


def iso(day: date) -> str:
    return day.isoformat()


def not_in_herd(tag: str) -> str:
    return f"{tag} was not in the herd on the estimated service date"


async def import_buck(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    dob: date,
    weight_kg: float | None = 45.0,
    weight_date: date | None = None,
    bucket: str = "BREEDING",
) -> JsonObject:
    """A male entered at go-live; his only weight is dated `weight_date`."""
    overrides: dict[str, object] = {"date_of_birth": iso(dob)}
    if weight_kg is not None:
        overrides["weight_kg"] = weight_kg
        overrides["weight_date"] = iso(weight_date or today())
    return await make_animal(client, headers, tag, sex="M", bucket=bucket, **overrides)


async def sires(client: httpx.AsyncClient, headers: Headers, as_of: date) -> dict[int, JsonObject]:
    resp = await client.get(
        "/api/breeding/candidates",
        params={"kind": KIND, "as_of": iso(as_of), "limit": 100},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    page = json_object(resp.json())
    rows = {json_int(row["id"]): row for row in json_objects(page["candidates"])}
    assert page["total"] == len(rows)
    return rows


async def mating_bucks(client: httpx.AsyncClient, headers: Headers, as_of: date) -> set[int]:
    resp = await client.get(
        "/api/breeding/candidates",
        params={"kind": "buck", "as_of": iso(as_of), "limit": 100},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return {json_int(row["id"]) for row in json_objects(resp.json()["candidates"])}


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


async def kids_of(dam_id: int) -> list[Animal]:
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


# ---------------------------------------------------------------------------
# D1. The herd sire of record
# ---------------------------------------------------------------------------
async def test_a_buck_weighed_only_at_import_is_listed_and_sires_the_kids(
    client: httpx.AsyncClient,
) -> None:
    """The finding: B-OLD has covered the herd for years, but his only weight
    (45 kg) is dated today, the import. The mating picker cannot list him for
    an estimate 60 days back; the herd-sire picker does, and the kids of the
    recorded pregnancy carry him as their sire."""
    owner = await owner_with_farm(client)
    estimate = today() - timedelta(days=60)
    buck = await import_buck(client, owner, "B-OLD", dob=today() - timedelta(days=3 * 365))
    doe = await make_doe(client, owner, tag="D-ONB")

    assert json_int(buck["id"]) not in await mating_bucks(client, owner, estimate)
    rows = await sires(client, owner, estimate)
    assert set(rows) == {json_int(buck["id"])}
    row = rows[json_int(buck["id"])]
    assert row["tag_number"] == "B-OLD"
    assert row["status"] == "ACTIVE"
    assert row["departed_on"] is None
    assert row["current_bucket"] == "BREEDING"

    resp = await post_pregnancy(
        client, owner, json_int(doe["id"]), estimate, today(), buck_id=buck["id"]
    )
    assert resp.status_code == 201, resp.text
    record = json_object(resp.json())
    assert record["service_origin"] == "HERD"
    assert record["buck_id"] == buck["id"] and record["buck_tag"] == "B-OLD"

    kidding = await post_kidding(
        client, owner, json_int(record["id"]), kids=[{"sex": "F"}, {"sex": "M"}]
    )
    assert kidding.status_code == 201, kidding.text
    kids = await kids_of(json_int(doe["id"]))
    assert len(kids) == 2
    assert {kid.sire_id for kid in kids} == {json_int(buck["id"])}


async def test_any_male_born_before_and_in_the_herd_on_the_estimate_is_listed(
    client: httpx.AsyncClient,
) -> None:
    """No pen, age, weight or hold gate: a young male in Male kids, an
    unweighed buck, a buck on a movement hold. Not a male born on or after the
    estimate, not a female, not another farm's buck."""
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, "other@farm.in", "Beta Farm")
    estimate = today() - timedelta(days=60)
    young = await import_buck(
        client,
        owner,
        "MK-YOUNG",
        dob=estimate - timedelta(days=100),
        weight_kg=None,
        bucket="MALE_KIDS",
    )
    unweighed = await import_buck(
        client,
        owner,
        "B-NOWT",
        dob=today() - timedelta(days=900),
        weight_kg=None,
        bucket="MALE_KIDS",
    )
    held = await import_buck(client, owner, "B-HOLD", dob=today() - timedelta(days=900))
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, json_int(held["id"]))
        assert row is not None
        row.movement_restricted = True
        row.restriction_reason = "Suspected PPR, awaiting the vet"
        await db.commit()
    born_on = await import_buck(
        client, owner, "MK-ON", dob=estimate, weight_kg=None, bucket="MALE_KIDS"
    )
    born_after = await import_buck(
        client,
        owner,
        "MK-AFTER",
        dob=estimate + timedelta(days=1),
        weight_kg=None,
        bucket="MALE_KIDS",
    )
    # An onboarded male of unknown age: the record accepts him, so he is listed.
    unknown_age = await make_animal(client, owner, "B-NODOB", sex="M", bucket="MALE_KIDS")
    assert unknown_age["date_of_birth"] is None and unknown_age["estimated_dob"] is None
    await make_doe(client, owner, tag="D-NOT-A-SIRE")
    foreign = await import_buck(client, other, "B-FOREIGN", dob=today() - timedelta(days=900))

    rows = await sires(client, owner, estimate)
    assert set(rows) == {
        json_int(young["id"]),
        json_int(unweighed["id"]),
        json_int(held["id"]),
        json_int(unknown_age["id"]),
    }
    assert rows[json_int(unknown_age["id"])]["effective_dob"] is None
    assert rows[json_int(young["id"])]["current_bucket"] == "MALE_KIDS"
    assert json_int(born_on["id"]) not in rows
    assert json_int(born_after["id"]) not in rows
    assert json_int(foreign["id"]) not in rows
    # Search narrows the list like every candidate kind.
    resp = await client.get(
        "/api/breeding/candidates",
        params={"kind": KIND, "as_of": iso(estimate), "q": "HOLD"},
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    assert [row["tag_number"] for row in json_objects(resp.json()["candidates"])] == ["B-HOLD"]


@pytest.mark.parametrize("status", ["SOLD", "DEAD", "CULLED"])
async def test_a_buck_gone_by_the_estimate_is_not_listed_and_is_refused(
    client: httpx.AsyncClient, status: str
) -> None:
    owner = await owner_with_farm(client)
    estimate = today() - timedelta(days=60)
    gone_before = await import_buck(
        client,
        owner,
        "B-GONE",
        dob=today() - timedelta(days=900),
        weight_date=estimate - timedelta(days=300),
    )
    gone_on = await import_buck(
        client,
        owner,
        "B-SAMEDAY",
        dob=today() - timedelta(days=900),
        weight_date=estimate - timedelta(days=300),
    )
    gone_after = await import_buck(
        client,
        owner,
        "B-LATER",
        dob=today() - timedelta(days=900),
        weight_date=estimate - timedelta(days=300),
    )
    await leave_herd(
        client, owner, json_int(gone_before["id"]), status, estimate - timedelta(days=5)
    )
    await leave_herd(client, owner, json_int(gone_on["id"]), status, estimate)
    left_after = estimate + timedelta(days=10)
    await leave_herd(client, owner, json_int(gone_after["id"]), status, left_after)

    rows = await sires(client, owner, estimate)
    assert set(rows) == {json_int(gone_after["id"])}
    assert rows[json_int(gone_after["id"])]["status"] == status
    assert rows[json_int(gone_after["id"])]["departed_on"] == iso(left_after)

    for buck, tag in ((gone_before, "B-GONE"), (gone_on, "B-SAMEDAY")):
        doe = await make_doe(client, owner, tag=f"D-{tag}")
        refused = await post_pregnancy(
            client, owner, json_int(doe["id"]), estimate, today(), buck_id=buck["id"]
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == not_in_herd(tag)
        assert await breeding_count(json_int(doe["id"])) == 0
        # She stays where she was: nothing of the refused record remains.
        async with get_sessionmaker()() as db:
            row = await db.get(Animal, json_int(doe["id"]))
            assert row is not None and row.current_bucket == "FOUNDATION"

    doe = await make_doe(client, owner, tag="D-LATER")
    accepted = await post_pregnancy(
        client, owner, json_int(doe["id"]), estimate, today(), buck_id=gone_after["id"]
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["buck_id"] == gone_after["id"]


async def test_a_buck_bought_with_the_doe_after_the_estimate_can_be_named(
    client: httpx.AsyncClient,
) -> None:
    """No purchase-date fence: a doe can be bought with the buck that covered
    her at the seller's."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=3)
    estimate = bought - timedelta(days=50)
    _batch, (buck_id,) = await buy_batch(client, owner, bought, sex="M")
    _batch, (doe_id,) = await buy_batch(client, owner, bought)

    assert buck_id in await sires(client, owner, estimate)
    resp = await post_pregnancy(client, owner, doe_id, estimate, bought, buck_id=buck_id)
    assert resp.status_code == 201, resp.text
    assert resp.json()["buck_id"] == buck_id


async def test_herd_sire_of_record_needs_breeding_manage_and_a_bounded_as_of(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await import_buck(client, owner, "B-SEEN", dob=today() - timedelta(days=900))
    estimate = today() - timedelta(days=60)
    too_old = await client.get(
        "/api/breeding/candidates",
        params={"kind": KIND, "as_of": iso(today() - timedelta(days=MAX_GESTATION + 1))},
        headers=owner,
    )
    assert too_old.status_code == 422, too_old.text
    assert "as_of cannot be more than" in too_old.json()["detail"]
    future = await client.get(
        "/api/breeding/candidates",
        params={"kind": KIND, "as_of": iso(today() + timedelta(days=1))},
        headers=owner,
    )
    assert future.status_code == 422, future.text
    assert "as_of cannot be in the future" in future.json()["detail"]
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    hidden = await client.get(
        "/api/breeding/candidates",
        params={"kind": KIND, "as_of": iso(estimate)},
        headers=feeder,
    )
    assert hidden.status_code == 403, hidden.text
    # Without as_of the list is judged on the farm's today.
    resp = await client.get("/api/breeding/candidates", params={"kind": KIND}, headers=owner)
    assert resp.status_code == 200, resp.text
    assert [row["tag_number"] for row in json_objects(resp.json()["candidates"])] == ["B-SEEN"]


# ---------------------------------------------------------------------------
# D2. A loss for as long as a kidding
# ---------------------------------------------------------------------------
async def bought_in_kid(
    client: httpx.AsyncClient,
    owner: Headers,
    monkeypatch: pytest.MonkeyPatch,
    tag: str,
    *,
    confirmed_on: date,
    months_days: int = 183,
) -> JsonObject:
    """A doe sold as 'six months pregnant': the estimate is `months_days`
    before the confirmation. Recorded on the confirmation day (the endpoint
    refuses an estimate more than 200 days before the day it is recorded)."""
    doe = await make_doe(client, owner, tag=tag)
    estimate = confirmed_on - timedelta(days=months_days)
    with monkeypatch.context() as patch:
        patch.setattr("app.api.breeding.today", lambda *_args, **_kwargs: confirmed_on)
        resp = await post_pregnancy(client, owner, json_int(doe["id"]), estimate, confirmed_on)
    assert resp.status_code == 201, resp.text
    body = json_object(resp.json())
    assert body["service_date_estimated"] is True
    assert body["breeding_date"] == iso(estimate)
    return body


async def post_loss(
    client: httpx.AsyncClient, headers: Headers, record_id: int, loss_date: date
) -> httpx.Response:
    return await client.post(
        f"/api/breeding/{record_id}/abort",
        json={"loss_date": iso(loss_date), "cause": "UNKNOWN", "notes": None},
        headers=headers,
    )


async def test_a_loss_after_the_estimate_plus_200_but_inside_the_kidding_window_is_accepted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirmation C 30 days ago, estimate C - 183. A loss at the estimate +
    210 (three days ago) is long before C + 200 and is recorded; she leaves
    the pregnancy pen for RESTING."""
    owner = await owner_with_farm(client)
    confirmed_on = today() - timedelta(days=30)
    body = await bought_in_kid(client, owner, monkeypatch, "LOSS-210", confirmed_on=confirmed_on)
    estimate = date.fromisoformat(str(body["breeding_date"]))
    loss_day = estimate + timedelta(days=210)
    assert loss_day > estimate + timedelta(days=MAX_GESTATION)
    assert loss_day < confirmed_on + timedelta(days=MAX_GESTATION)

    saved = await post_loss(client, owner, json_int(body["id"]), loss_day)
    assert saved.status_code == 200, saved.text
    assert saved.json()["outcome"] == "ABORTED"
    assert saved.json()["loss_date"] == iso(loss_day)
    async with get_sessionmaker()() as db:
        doe = await db.get(Animal, json_int(body["doe_id"]))
        assert doe is not None and doe.current_bucket == "RESTING"


async def test_an_estimated_rows_loss_stops_at_its_confirmation_plus_200(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    confirmed_on = today() - timedelta(days=210)
    body = await bought_in_kid(client, owner, monkeypatch, "LOSS-CAP", confirmed_on=confirmed_on)
    record_id = json_int(body["id"])
    ceiling = confirmed_on + timedelta(days=MAX_GESTATION)

    late = await post_loss(client, owner, record_id, ceiling + timedelta(days=1))
    assert late.status_code == 422, late.text
    assert "200-day gestation window" in late.json()["detail"]
    saved = await post_loss(client, owner, record_id, ceiling)
    assert saved.status_code == 200, saved.text
    assert saved.json()["loss_date"] == iso(ceiling)


async def confirmed_herd_service(client: httpx.AsyncClient, owner: Headers, service: date) -> int:
    """A farm service on `service`, confirmed pregnant at day 150."""
    buck = await import_buck(
        client,
        owner,
        "B-HERD",
        dob=today() - timedelta(days=900),
        weight_date=today() - timedelta(days=400),
    )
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
        json={"pregnant": True, "date": iso(service + timedelta(days=150)), "kid_count": 1},
        headers=owner,
    )
    assert scan.status_code == 200, scan.text
    return record_id


async def test_a_herd_services_loss_still_stops_at_the_service_plus_200(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    service = today() - timedelta(days=230)
    record_id = await confirmed_herd_service(client, owner, service)
    ceiling = service + timedelta(days=MAX_GESTATION)
    late = await post_loss(client, owner, record_id, ceiling + timedelta(days=1))
    assert late.status_code == 422, late.text
    assert late.json()["detail"] == (
        f"Pregnancy loss date cannot be after the maximum {MAX_GESTATION}-day gestation window"
    )
    assert (await post_loss(client, owner, record_id, ceiling)).status_code == 200


# A loss written straight to the table, in one statement (the loss metadata of
# an ABORTED row is immutable, so every attempt starts from the open pregnancy
# inside a savepoint that is rolled back).
ABORT_SQL = (
    "UPDATE breeding_records SET outcome = 'ABORTED', pregnant = false, loss_date = :day, "
    "loss_cause = 'UNKNOWN', loss_recorded_at = timezone('UTC', now()) WHERE id = :id"
)


def _abort_refused(connection: Connection, record_id: int, day: date) -> bool:
    savepoint = connection.begin_nested()
    try:
        connection.execute(text(ABORT_SQL), {"day": day, "id": record_id})
    except IntegrityError as exc:
        savepoint.rollback()
        assert "ck_breeding_loss_within_max_gestation" in str(exc), exc
        return True
    savepoint.rollback()
    return False


async def test_the_database_holds_the_same_two_windows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    confirmed_on = today() - timedelta(days=30)
    body = await bought_in_kid(client, owner, monkeypatch, "DB-EST", confirmed_on=confirmed_on)
    estimate = date.fromisoformat(str(body["breeding_date"]))
    estimated_id = json_int(body["id"])
    service = today() - timedelta(days=230)
    herd_id = await confirmed_herd_service(client, owner, service)

    async with get_engine().connect() as connection:
        for day in (estimate + timedelta(days=210), confirmed_on + timedelta(days=MAX_GESTATION)):
            assert not await connection.run_sync(_abort_refused, estimated_id, day), day
        assert await connection.run_sync(
            _abort_refused, estimated_id, confirmed_on + timedelta(days=MAX_GESTATION + 1)
        )
        # A farm service (no estimate) keeps its service + 200, though its
        # confirmation is 150 days in.
        assert not await connection.run_sync(
            _abort_refused, herd_id, service + timedelta(days=MAX_GESTATION)
        )
        assert await connection.run_sync(
            _abort_refused, herd_id, service + timedelta(days=MAX_GESTATION + 1)
        )
        await connection.rollback()


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("breeding_fu_01_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _round_trip(connection: Connection, record_id: int, estimate: date, confirmed_on: date) -> None:
    late = estimate + timedelta(days=210)
    # A late loss only the new rule admits blocks the downgrade, which names
    # the record and changes nothing.
    recorded = connection.begin_nested()
    connection.execute(text(ABORT_SQL), {"day": late, "id": record_id})
    try:
        _run(connection, "downgrade")
    except RuntimeError as exc:
        refusal = str(exc)
    else:
        raise AssertionError("the downgrade did not refuse a loss only the new rule admits")
    assert f"breeding record {record_id} " in refusal, refusal
    assert "reconcile" in refusal, refusal
    recorded.rollback()

    # With no such loss the older CHECK comes back: estimate + 200 only.
    _run(connection, "downgrade")
    assert _abort_refused(connection, record_id, late)
    assert not _abort_refused(connection, record_id, estimate + timedelta(days=MAX_GESTATION))

    _run(connection, "upgrade")
    assert not _abort_refused(connection, record_id, late)
    assert _abort_refused(connection, record_id, confirmed_on + timedelta(days=MAX_GESTATION + 1))


async def test_the_revision_round_trips_and_refuses_to_strand_a_late_loss(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    confirmed_on = today() - timedelta(days=30)
    body = await bought_in_kid(client, owner, monkeypatch, "MIG-EST", confirmed_on=confirmed_on)
    estimate = date.fromisoformat(str(body["breeding_date"]))
    record_id = json_int(body["id"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_round_trip, record_id, estimate, confirmed_on)
        finally:
            await transaction.rollback()


def test_the_revision_chains_onto_the_previous_head() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == DOWN_REVISION


def test_restore_floor_knows_the_new_revision() -> None:
    import subprocess

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


# ---------------------------------------------------------------------------
# Riders
# ---------------------------------------------------------------------------
async def test_a_retry_with_the_same_key_replays_the_201(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    estimate = today() - timedelta(days=60)
    buck = await import_buck(client, owner, "B-KEY", dob=today() - timedelta(days=900))
    doe = await make_doe(client, owner, tag="D-KEY")
    keyed = owner | {"Idempotency-Key": "breeding-fu-01-replay"}
    first = await post_pregnancy(
        client, keyed, json_int(doe["id"]), estimate, today(), buck_id=buck["id"]
    )
    assert first.status_code == 201, first.text
    replay = await post_pregnancy(
        client, keyed, json_int(doe["id"]), estimate, today(), buck_id=buck["id"]
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert await breeding_count(json_int(doe["id"])) == 1
    # Without the key the same body is a second record: refused, she is pregnant.
    fresh = await post_pregnancy(
        client, owner, json_int(doe["id"]), estimate, today(), buck_id=buck["id"]
    )
    assert fresh.status_code == 409, fresh.text


async def override(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, bucket: str
) -> httpx.Response:
    return await client.post(
        f"/api/animals/{animal_id}/move",
        json={"to_bucket": bucket, "history_override": True, "reason": "Owner correction"},
        headers=headers,
    )


async def test_an_override_takes_a_pregnant_arrival_only_to_her_pregnancy_pen(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=2)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    estimate = today() - timedelta(days=60)
    created = await post_pregnancy(client, owner, doe_id, estimate, bought)
    assert created.status_code == 201, created.text
    breeding_id = json_int(created.json()["id"])

    for wrong in ("BREEDING", "PREGNANCY_LATE", "DELIVERY"):
        refused = await override(client, owner, doe_id, wrong)
        assert refused.status_code == 409, (wrong, refused.text)
        body = refused.json()
        assert body["reason"] == "ILLEGAL_MOVE"
        assert body["params"] == {"from": "QUARANTINE", "to": wrong, "allowed": ["PREGNANCY_EARLY"]}
        async with get_sessionmaker()() as db:
            row = await db.get(Animal, doe_id)
            assert row is not None and row.current_bucket == "QUARANTINE"
    assert move_duties(await tasks_of_breeding(breeding_id)) == {}

    moved = await override(client, owner, doe_id, "PREGNANCY_EARLY")
    assert moved.status_code == 200, moved.text
    ekd = estimate + timedelta(days=GOAT_PROFILE.gestation_days)
    assert move_duties(await tasks_of_breeding(breeding_id)) == {
        "move_to_pregnancy_late": ekd - timedelta(days=50),
        "move_to_delivery": ekd - timedelta(days=15),
    }


async def test_an_override_out_of_quarantine_is_unchanged_without_a_confirmed_pregnancy(
    client: httpx.AsyncClient,
) -> None:
    """A bought doe with no pregnancy on record can still be taken to
    BREEDING by the owner's override while her protocol is untouched (once she
    is tested negative for brucellosis: quarantine-v2 round B, repair 5, B3)."""
    owner = await owner_with_farm(client)
    _batch, (doe_id,) = await buy_batch(client, owner, today() - timedelta(days=2))
    await negative_rbpt(int(owner["X-Farm-Id"]), doe_id, today())
    moved = await override(client, owner, doe_id, "BREEDING")
    assert moved.status_code == 200, moved.text
