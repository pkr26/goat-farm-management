"""breeding-04 phase A, independent tests (verification rounds 1 and 2).

The scan's third answer, "not sure — check again" (INCONCLUSIVE, or POST
/api/breeding/{id}/recheck), keeps the service PENDING, closes the current
pregnancy-check duty, plans a new one and writes an append-only
breeding_record_audit row. These tests aim at what the implementer's own file
does not pin: the pregnant-result floor a recheck moves, the paths after a
recheck (not pregnant, a sale, a confirmation), races, tenancy and
permissions, legacy clients, and the revision over realistic existing rows.
Round 2 aims at the round-1 fix (the first planned check, day 32, as the
floor for Pregnant and "not sure"): legacy clients and rows, a second
recheck, a race with Pregnant, the dashboard and breeding-01's records.

Dates are relative to the farm's today and fixed offsets from it, so every
assertion is the same on any calendar day.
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
from sqlalchemy.exc import DBAPIError

from app.db import get_engine, get_sessionmaker
from app.models import Animal, BreedingRecordAudit, Task, TaskCategory
from app.models.helpers import expected_kidding_date
from app.services.breeding import RECHECK_DEFAULT_DAYS, RECHECK_LATEST_GESTATION_DAY
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .test_breeding_extended import (
    bred_doe,
    custom_breeding_viewer_headers,
    fail_cycle,
    get_animal,
    get_breeding,
    make_breeding,
    make_doe,
    post_breeding,
    set_status,
    worker_headers,
)
from .test_concurrency import second_client, warm
from .type_helpers import Headers, JsonObject, json_object

MIGRATION_FILE = "f2a4c6e8b0d3_breeding_record_audit.py"
PLANNED_CHECK_DAY = 32


def iso(day: date) -> str:
    return day.isoformat()


async def scan(
    client: httpx.AsyncClient, headers: Headers, br_id: int, **body: object
) -> httpx.Response:
    return await client.post(f"/api/breeding/{br_id}/ultrasound", json=body, headers=headers)


async def recheck(
    client: httpx.AsyncClient, headers: Headers, br_id: int, **body: object
) -> httpx.Response:
    return await client.post(f"/api/breeding/{br_id}/recheck", json=body, headers=headers)


async def bred_on(
    client: httpx.AsyncClient, headers: Headers, days_ago: int, tag: str = "IND-1"
) -> tuple[JsonObject, JsonObject, JsonObject]:
    """(doe, buck, PENDING breeding) served ``days_ago`` days before today."""
    return await bred_doe(
        client, headers, tag=tag, breeding_date=today() - timedelta(days=days_ago)
    )


async def linked_tasks(br_id: int, category: str) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.breeding_record_id == br_id, Task.category == category)
                    .order_by(Task.id)
                )
            ).scalars()
        )


async def audit_rows(br_id: int) -> list[BreedingRecordAudit]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(BreedingRecordAudit)
                    .where(BreedingRecordAudit.breeding_record_id == br_id)
                    .order_by(BreedingRecordAudit.id)
                )
            ).scalars()
        )


async def doe_row(doe_id: int) -> Animal:
    async with get_sessionmaker()() as db:
        doe = await db.get(Animal, doe_id)
        assert doe is not None
        return doe


# ---------------------------------------------------------------------------
# The pregnant-result floor: "not sure" must not open an earlier confirmation
# ---------------------------------------------------------------------------


async def test_a_not_sure_on_the_service_day_does_not_let_pregnant_in_before_the_planned_check(
    client: httpx.AsyncClient,
) -> None:
    """Before the fix a pregnant result could never predate the planned day-32
    check (record_ultrasound_result refuses it). A "not sure" saved on the
    service day with the DEFAULT recheck (+14 days) moves the planned check to
    day 14, and a pregnant result on day 14 is then accepted: the doe is
    confirmed pregnant, moved to PREGNANCY_EARLY and given the whole
    pre-kidding duty set on a day no scan can see a pregnancy (the
    unrecorded-service path itself refuses a confirmation before day 25)."""
    owner = await owner_with_farm(client)
    doe, _buck, br = await bred_on(client, owner, 20)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    assert br["ultrasound_date"] == iso(bred + timedelta(days=PLANNED_CHECK_DAY))

    # Base behaviour, pinned first: no pregnant result before the planned check.
    early = await scan(
        client, owner, br_id, result="PREGNANT", kid_count=1, date=iso(bred + timedelta(days=14))
    )
    assert early.status_code == 409, early.text

    # A worker saves "not sure" on the service day, keeping the default recheck.
    await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(bred))

    confirm = await scan(
        client, owner, br_id, result="PREGNANT", kid_count=1, date=iso(bred + timedelta(days=14))
    )
    assert confirm.status_code in (409, 422), (
        "a pregnant result on gestation day 14 was accepted after a 'not sure': "
        f"{confirm.status_code} {confirm.text}"
    )
    record = await get_breeding(client, owner, br_id)
    assert record["outcome"] == "PENDING"
    assert (await doe_row(int(doe["id"]))).current_bucket == "BREEDING"


async def test_a_chosen_early_recheck_does_not_let_pregnant_in_on_day_two(
    client: httpx.AsyncClient,
) -> None:
    """The same floor through POST /recheck with an explicit check-again day:
    a "not sure" on day 1 with recheck_on day 2 must not make a day-2
    pregnancy confirmation recordable."""
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 20)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))

    await recheck(
        client,
        owner,
        br_id,
        date=iso(bred + timedelta(days=1)),
        recheck_on=iso(bred + timedelta(days=2)),
    )
    confirm = await scan(
        client, owner, br_id, result="PREGNANT", kid_count=2, date=iso(bred + timedelta(days=2))
    )
    assert confirm.status_code in (409, 422), (
        "a pregnant result on gestation day 2 was accepted after a recheck: "
        f"{confirm.status_code} {confirm.text}"
    )
    assert (await get_breeding(client, owner, br_id))["outcome"] == "PENDING"


# ---------------------------------------------------------------------------
# What follows a recheck
# ---------------------------------------------------------------------------


async def test_not_pregnant_after_a_recheck_closes_the_recheck_and_counts_the_failure(
    client: httpx.AsyncClient,
) -> None:
    """Not sure on day 32, then back in heat on day 40: the record becomes
    FAILED on the day seen (before the planned recheck), the recheck duty
    closes, the heat watch is answered, and the failure counts toward the
    two-failure cull flag exactly like a plain negative."""
    owner = await owner_with_farm(client)
    doe, buck, br1 = await bred_on(client, owner, 120)
    await fail_cycle(client, owner, int(br1["id"]))
    assert (await get_animal(client, owner, int(doe["id"])))["cull_candidate"] is False

    br2 = await make_breeding(
        client, owner, doe["id"], buck["id"], breeding_date=iso(today() - timedelta(days=50))
    )
    br_id = int(br2["id"])
    bred = date.fromisoformat(str(br2["breeding_date"]))
    unsure = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=32))
    )
    assert unsure.status_code == 200, unsure.text
    assert unsure.json()["ultrasound_date"] == iso(bred + timedelta(days=46))

    negative = await scan(
        client, owner, br_id, result="NOT_PREGNANT", date=iso(bred + timedelta(days=40))
    )
    assert negative.status_code == 200, negative.text
    body = json_object(negative.json())
    assert body["outcome"] == "FAILED"
    assert body["ultrasound_result_date"] == iso(bred + timedelta(days=40))
    # The planned check comes back to the day the negative was seen (CHECK
    # ultrasound_result_date >= ultrasound_date holds).
    assert body["ultrasound_date"] == iso(bred + timedelta(days=40))
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)] == [
        "DONE",
        "DONE",
    ]
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.HEAT_WATCH.value)] == [
        "SKIPPED"
    ]
    assert (await get_animal(client, owner, int(doe["id"])))["cull_candidate"] is True
    # The audit keeps the recheck; the negative writes no audit row.
    assert [row.action for row in await audit_rows(br_id)] == ["RECHECK_SCHEDULED"]


async def test_pregnant_on_the_recheck_day_keeps_the_service_s_kidding_date(
    client: httpx.AsyncClient,
) -> None:
    """A confirmation on the recheck day dates the pregnancy from the original
    service, not from the recheck."""
    owner = await owner_with_farm(client)
    doe, _buck, br = await bred_on(client, owner, 46)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    unsure = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=32))
    )
    assert unsure.status_code == 200, unsure.text
    assert unsure.json()["ultrasound_date"] == iso(today())

    confirmed = await scan(client, owner, br_id, result="PREGNANT", kid_count=2, date=iso(today()))
    assert confirmed.status_code == 200, confirmed.text
    body = json_object(confirmed.json())
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    assert body["expected_kidding_date"] == iso(expected_kidding_date(bred))
    assert body["breeding_date"] == iso(bred)
    assert (await doe_row(int(doe["id"]))).current_bucket == "PREGNANCY_EARLY"
    # No ULTRASOUND duty is left open, and the KIDDING_DUE duty falls on the EKD.
    assert all(
        t.status != "PENDING" for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)
    )
    (kidding_due,) = await linked_tasks(br_id, TaskCategory.KIDDING_DUE.value)
    assert kidding_due.due_date == expected_kidding_date(bred)


async def test_a_sale_after_a_recheck_closes_the_recheck_duty_and_keeps_the_audit(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe, _buck, br = await bred_on(client, owner, 33)
    br_id = int(br["id"])
    resp = await recheck(client, owner, br_id, reason="Fluid unclear")
    assert resp.status_code == 200, resp.text

    await set_status(client, owner, int(doe["id"]), "SOLD")
    record = await get_breeding(client, owner, br_id)
    assert record["outcome"] == "UNASSESSED"
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)] == [
        "DONE",
        "SKIPPED",
    ]
    (row,) = await audit_rows(br_id)
    assert row.reason == "Fluid unclear"
    # The scan of a doe no longer in the herd is refused on both routes.
    assert (await recheck(client, owner, br_id)).status_code == 409
    assert (await scan(client, owner, br_id, result="INCONCLUSIVE")).status_code == 409


async def test_a_rechecked_doe_still_holds_her_open_service(client: httpx.AsyncClient) -> None:
    """Not sure is not a failure: the doe cannot be served again until the
    recheck answers, and she is not offered as a breeding candidate."""
    owner = await owner_with_farm(client)
    doe, buck, br = await bred_on(client, owner, 33)
    assert (await recheck(client, owner, int(br["id"]))).status_code == 200
    again = await post_breeding(client, owner, doe["id"], buck["id"], breeding_date=iso(today()))
    # Refused as not eligible (the open service keeps her out of the pool).
    assert again.status_code in (400, 409), again.text
    listed = await client.get("/api/breeding", headers=owner)
    assert listed.status_code == 200, listed.text
    assert [r["outcome"] for r in listed.json()["records"]] == ["PENDING"]
    animal = await get_animal(client, owner, int(doe["id"]))
    assert animal["cull_candidate"] is False


async def test_the_recheck_duty_links_to_the_scan_form(client: httpx.AsyncClient) -> None:
    """The new duty closes through the same form as the planned check."""
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 33)
    br_id = int(br["id"])
    assert (await recheck(client, owner, br_id)).status_code == 200
    resp = await client.get("/api/tasks", headers=owner)
    assert resp.status_code == 200, resp.text
    tabs = json_object(resp.json())
    pending = [
        json_object(t)
        for tab in ("today", "overdue", "upcoming")
        for t in tabs[tab]
        if json_object(t)["breeding_record_id"] == br_id
        and json_object(t)["category"] == "ULTRASOUND"
    ]
    assert len(pending) == 1
    assert pending[0]["title_key"] == "pregnancy_recheck"
    assert pending[0]["action_url"] == f"/breeding/{br_id}/ultrasound"
    assert pending[0]["due_date"] == iso(today() + timedelta(days=RECHECK_DEFAULT_DAYS))
    # A bare "skip" of the recheck is refused like the planned check's.
    skip = await client.post(
        f"/api/tasks/{pending[0]['id']}/skip", json={"reason": "no vet"}, headers=owner
    )
    assert skip.status_code == 409, skip.text


# ---------------------------------------------------------------------------
# Races
# ---------------------------------------------------------------------------


async def test_a_raced_double_not_sure_plans_one_recheck(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 33)
    br_id = int(br["id"])
    payload = {"result": "INCONCLUSIVE", "date": iso(today())}
    async with second_client() as other:
        await warm(other, owner)
        r1, r2 = await asyncio.gather(
            client.post(f"/api/breeding/{br_id}/ultrasound", json=payload, headers=owner),
            other.post(f"/api/breeding/{br_id}/ultrasound", json=payload, headers=owner),
        )
    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
    assert len(await audit_rows(br_id)) == 1
    statuses = [t.status for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)]
    assert statuses == ["DONE", "PENDING"]


async def test_not_sure_racing_not_pregnant_never_leaves_a_recheck_on_a_closed_service(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 33)
    br_id = int(br["id"])
    async with second_client() as other:
        await warm(other, owner)
        r1, r2 = await asyncio.gather(
            client.post(
                f"/api/breeding/{br_id}/ultrasound",
                json={"result": "INCONCLUSIVE", "date": iso(today())},
                headers=owner,
            ),
            other.post(
                f"/api/breeding/{br_id}/ultrasound",
                json={"result": "NOT_PREGNANT", "date": iso(today())},
                headers=owner,
            ),
        )
    # NOT_PREGNANT always lands (directly, or after the recheck committed);
    # INCONCLUSIVE either planned a recheck first or found the service closed.
    assert r2.status_code == 200, r2.text
    assert r1.status_code in (200, 409), r1.text
    record = await get_breeding(client, owner, br_id)
    assert record["outcome"] == "FAILED"
    assert all(
        t.status != "PENDING" for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)
    )
    assert len(await audit_rows(br_id)) == (1 if r1.status_code == 200 else 0)


# ---------------------------------------------------------------------------
# Tenancy and permissions
# ---------------------------------------------------------------------------


async def test_another_farm_cannot_recheck_or_answer_not_sure(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner_a, 33)
    br_id = int(br["id"])
    owner_b = await owner_with_farm(client, email="owner-b-b04@farm.in")
    assert owner_b["X-Farm-Id"] != owner_a["X-Farm-Id"]

    assert (await recheck(client, owner_b, br_id)).status_code == 404
    assert (await scan(client, owner_b, br_id, result="INCONCLUSIVE")).status_code == 404
    assert await audit_rows(br_id) == []
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)] == [
        "PENDING"
    ]


async def test_not_sure_needs_breeding_manage_on_both_routes(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 33)
    br_id = int(br["id"])
    reader = await custom_breeding_viewer_headers(client, owner, "reader-b04@farm.in")
    assert (await scan(client, reader, br_id, result="INCONCLUSIVE")).status_code == 403
    assert (await recheck(client, reader, br_id)).status_code == 403
    assert await audit_rows(br_id) == []

    # The vet, who runs the scans, may plan the recheck.
    vet = await worker_headers(client, owner, "VET", "vet-b04@farm.in")
    resp = await recheck(client, vet, br_id, reason="Too early to see a heartbeat")
    assert resp.status_code == 200, resp.text
    (row,) = await audit_rows(br_id)
    (closed, _new) = await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)
    assert row.actor_id is not None
    assert closed.completed_by_id == row.actor_id


# ---------------------------------------------------------------------------
# Payload edges and legacy clients
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "outcome"),
    [
        ({"pregnant": True}, "CONFIRMED_PREGNANT"),
        ({"pregnant": True, "kid_count": 3}, "CONFIRMED_PREGNANT"),
        ({"pregnant": False, "kid_count": None}, "FAILED"),
        ({"result": "INCONCLUSIVE", "recheck_on": None}, "PENDING"),
        ({"result": "PREGNANT", "kid_count": None}, "CONFIRMED_PREGNANT"),
    ],
)
async def test_legacy_and_nullable_bodies_keep_working(
    client: httpx.AsyncClient, body: dict[str, Any], outcome: str
) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 40)
    resp = await scan(client, owner, int(br["id"]), date=iso(today()), **body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome"] == outcome


@pytest.mark.parametrize(
    "body",
    [
        {"pregnant": False, "kid_count": 2},
        {"pregnant": "false"},
        {"result": "pregnant"},
        {"result": None, "pregnant": None},
        {"result": "INCONCLUSIVE", "recheck_on": "not-a-date"},
        {"result": "INCONCLUSIVE", "reason": "the recheck route takes reasons"},
    ],
)
async def test_bad_scan_bodies_change_nothing(
    client: httpx.AsyncClient, body: dict[str, Any]
) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 40)
    br_id = int(br["id"])
    resp = await scan(client, owner, br_id, date=iso(today()), **body)
    assert resp.status_code == 422, resp.text
    assert (await get_breeding(client, owner, br_id))["outcome"] == "PENDING"
    assert await audit_rows(br_id) == []
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)] == [
        "PENDING"
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"date": "future"},
        {"date": "before-service"},
        {"recheck_on": "day-61"},
        {"reason": "x" * 4001},
        {"reason": "bad\u0000byte"},
        {"unknown": 1},
    ],
)
async def test_bad_recheck_bodies_change_nothing(
    client: httpx.AsyncClient, body: dict[str, Any]
) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 40)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    resolved: dict[str, Any] = dict(body)
    if body.get("date") == "future":
        resolved["date"] = iso(today() + timedelta(days=1))
    elif body.get("date") == "before-service":
        resolved["date"] = iso(bred - timedelta(days=1))
    if body.get("recheck_on") == "day-61":
        resolved["recheck_on"] = iso(bred + timedelta(days=RECHECK_LATEST_GESTATION_DAY + 1))
    resp = await recheck(client, owner, br_id, **resolved)
    assert resp.status_code == 422, resp.text
    assert (await get_breeding(client, owner, br_id))["ultrasound_date"] == br["ultrasound_date"]
    assert await audit_rows(br_id) == []


async def test_a_blank_reason_is_stored_as_no_reason(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 33)
    resp = await recheck(client, owner, int(br["id"]), reason="   ")
    assert resp.status_code == 200, resp.text
    (row,) = await audit_rows(int(br["id"]))
    assert row.reason is None


async def test_the_last_day_before_the_cap_still_plans_a_recheck_on_the_cap(
    client: httpx.AsyncClient,
) -> None:
    """Day 59 is the last day "not sure" is accepted; its check falls on day 60."""
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, RECHECK_LATEST_GESTATION_DAY - 1)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    resp = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(today()))
    assert resp.status_code == 200, resp.text
    assert resp.json()["ultrasound_date"] == iso(
        bred + timedelta(days=RECHECK_LATEST_GESTATION_DAY)
    )
    # A second "not sure" on the cap day itself is refused.
    capped = await scan(
        client,
        owner,
        br_id,
        result="INCONCLUSIVE",
        date=iso(bred + timedelta(days=RECHECK_LATEST_GESTATION_DAY)),
    )
    assert capped.status_code == 422, capped.text


# ---------------------------------------------------------------------------
# The revision over realistic existing rows
# ---------------------------------------------------------------------------


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("breeding_04_independent_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


_RECORDS_SQL = text(
    "SELECT id, outcome, breeding_date, ultrasound_date, ultrasound_result_date, "
    "ultrasound_done, pregnant, kid_count_detected, expected_kidding_date "
    "FROM breeding_records ORDER BY id"
)
_TASKS_SQL = text(
    "SELECT id, status, category, due_date, title_key, breeding_record_id "
    "FROM tasks WHERE breeding_record_id IS NOT NULL ORDER BY id"
)


async def test_the_revision_leaves_existing_breeding_rows_alone_both_ways(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _d1, _b1, pending = await bred_on(client, owner, 33, tag="MIG-P")
    _d2, _b2, rechecked = await bred_on(client, owner, 33, tag="MIG-R")
    _d3, _b3, failed = await bred_on(client, owner, 40, tag="MIG-F")
    _d4, _b4, confirmed = await bred_on(client, owner, 40, tag="MIG-C")
    assert (await recheck(client, owner, int(rechecked["id"]))).status_code == 200
    assert (await scan(client, owner, int(failed["id"]), result="NOT_PREGNANT")).status_code == 200
    assert (
        await scan(client, owner, int(confirmed["id"]), result="PREGNANT", kid_count=2)
    ).status_code == 200
    assert pending["outcome"] == "PENDING"

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            records = (await connection.execute(_RECORDS_SQL)).all()
            tasks = (await connection.execute(_TASKS_SQL)).all()
            assert {row.outcome for row in records} == {"PENDING", "FAILED", "CONFIRMED_PREGNANT"}

            await connection.run_sync(_run, "downgrade")
            assert (
                await connection.execute(text("SELECT to_regclass('breeding_record_audit')"))
            ).scalar_one() is None
            assert (await connection.execute(_RECORDS_SQL)).all() == records
            assert (await connection.execute(_TASKS_SQL)).all() == tasks

            await connection.run_sync(_run, "upgrade")
            assert (await connection.execute(_RECORDS_SQL)).all() == records
            assert (await connection.execute(_TASKS_SQL)).all() == tasks
            assert (
                await connection.execute(text("SELECT count(*) FROM breeding_record_audit"))
            ).scalar_one() == 0

            # The re-installed table is append-only again.
            await connection.execute(
                text(
                    "INSERT INTO breeding_record_audit (farm_id, breeding_record_id, action, "
                    "from_outcome, to_outcome, evidence_date, recheck_on) VALUES "
                    "(:farm, :record, 'RECHECK_SCHEDULED', 'PENDING', 'PENDING', "
                    ":scan, :again)"
                ),
                {
                    "farm": int(owner["X-Farm-Id"]),
                    "record": int(pending["id"]),
                    "scan": today(),
                    "again": today() + timedelta(days=RECHECK_DEFAULT_DAYS),
                },
            )
            for statement in (
                "UPDATE breeding_record_audit SET reason = 'rewritten'",
                "DELETE FROM breeding_record_audit",
            ):
                savepoint = await connection.begin_nested()
                with pytest.raises(DBAPIError, match="append-only"):
                    await connection.execute(text(statement))
                await savepoint.rollback()
            # A recheck shape that names no new check day is refused.
            savepoint = await connection.begin_nested()
            with pytest.raises(DBAPIError, match="ck_breeding_record_audit_shape"):
                await connection.execute(
                    text(
                        "INSERT INTO breeding_record_audit (farm_id, breeding_record_id, "
                        "action, from_outcome, to_outcome, evidence_date) VALUES "
                        "(:farm, :record, 'RECHECK_SCHEDULED', 'PENDING', 'PENDING', :scan)"
                    ),
                    {
                        "farm": int(owner["X-Farm-Id"]),
                        "record": int(pending["id"]),
                        "scan": today(),
                    },
                )
            await savepoint.rollback()
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# Verification round 2: the first planned check (day 32) as the floor for
# Pregnant and "not sure", however many rechecks moved the planned check
# ---------------------------------------------------------------------------


async def test_r2_a_legacy_pregnant_boolean_after_a_recheck_waits_only_for_day_32(
    client: httpx.AsyncClient,
) -> None:
    """A legacy client (pregnant=true, no result) after a "not sure": refused
    before the first planned check, accepted on the day seen between that
    check and the recheck day, dated from the service."""
    owner = await owner_with_farm(client)
    doe, _buck, br = await bred_on(client, owner, 45, tag="R2-LEG")
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    unsure = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=33))
    )
    assert unsure.status_code == 200, unsure.text
    assert unsure.json()["ultrasound_date"] == iso(bred + timedelta(days=47))

    early = await scan(client, owner, br_id, pregnant=True, date=iso(bred + timedelta(days=31)))
    assert early.status_code == 409, early.text
    assert (await get_breeding(client, owner, br_id))["outcome"] == "PENDING"

    seen = await scan(client, owner, br_id, pregnant=True, date=iso(bred + timedelta(days=40)))
    assert seen.status_code == 200, seen.text
    body = json_object(seen.json())
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    assert body["ultrasound_result_date"] == iso(bred + timedelta(days=40))
    assert body["ultrasound_date"] == iso(bred + timedelta(days=40))
    assert body["kid_count_detected"] is None
    assert body["expected_kidding_date"] == iso(expected_kidding_date(bred))
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)] == [
        "DONE",
        "DONE",
    ]
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.HEAT_WATCH.value)] == ["DONE"]
    assert (await doe_row(int(doe["id"]))).current_bucket == "PREGNANCY_EARLY"
    (kidding_due,) = await linked_tasks(br_id, TaskCategory.KIDDING_DUE.value)
    assert kidding_due.due_date == expected_kidding_date(bred)


async def test_r2_a_second_not_sure_before_the_recheck_day_replaces_that_recheck(
    client: httpx.AsyncClient,
) -> None:
    """Two "not sure" scans: the second (before the first recheck is due)
    closes the first recheck duty and plans a new one; one duty stays open,
    the second audit row names the date and duty it replaced, and the
    Pregnant floor is still the first planned check (day 32)."""
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 45, tag="R2-TWO")
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    first = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=33))
    )
    assert first.status_code == 200, first.text
    _planned, first_recheck = await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)
    assert first_recheck.due_date == bred + timedelta(days=47)

    second = await recheck(
        client, owner, br_id, date=iso(bred + timedelta(days=40)), reason="Still unclear"
    )
    assert second.status_code == 200, second.text
    assert second.json()["outcome"] == "PENDING"
    assert second.json()["ultrasound_date"] == iso(bred + timedelta(days=54))
    tasks = await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)
    assert [(t.status, t.due_date) for t in tasks] == [
        ("DONE", bred + timedelta(days=32)),
        ("DONE", bred + timedelta(days=47)),
        ("PENDING", bred + timedelta(days=54)),
    ]
    assert tasks[2].title_key == "pregnancy_recheck"
    row1, row2 = await audit_rows(br_id)
    assert row1.previous_values == {
        "ultrasound_date": iso(bred + timedelta(days=32)),
        "closed_task_ids": [tasks[0].id],
    }
    assert row2.previous_values == {
        "ultrasound_date": iso(bred + timedelta(days=47)),
        "closed_task_ids": [tasks[1].id],
    }
    assert (row2.evidence_date, row2.recheck_on, row2.reason) == (
        bred + timedelta(days=40),
        bred + timedelta(days=54),
        "Still unclear",
    )

    # An observation older than the last "not sure" is not a new one.
    older = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=38))
    )
    assert older.status_code == 409, older.text
    # The Pregnant floor is the first planned check, not either recheck.
    early = await scan(
        client, owner, br_id, result="PREGNANT", kid_count=1, date=iso(bred + timedelta(days=31))
    )
    assert early.status_code == 409, early.text
    assert len(await audit_rows(br_id)) == 2
    assert [t.status for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)] == [
        "DONE",
        "DONE",
        "PENDING",
    ]


async def test_r2_not_sure_racing_pregnant_ends_confirmed_with_no_open_check(
    client: httpx.AsyncClient,
) -> None:
    """Day 40: one device saves "not sure", another "pregnant". Whatever the
    order, the pregnancy is confirmed on the day seen and no pregnancy-check
    duty is left open on the confirmed service."""
    owner = await owner_with_farm(client)
    doe, _buck, br = await bred_on(client, owner, 40, tag="R2-RACE")
    br_id = int(br["id"])
    async with second_client() as other:
        await warm(other, owner)
        unsure, positive = await asyncio.gather(
            client.post(
                f"/api/breeding/{br_id}/ultrasound",
                json={"result": "INCONCLUSIVE", "date": iso(today())},
                headers=owner,
            ),
            other.post(
                f"/api/breeding/{br_id}/ultrasound",
                json={"result": "PREGNANT", "kid_count": 2, "date": iso(today())},
                headers=owner,
            ),
        )
    assert positive.status_code == 200, positive.text
    assert unsure.status_code in (200, 409), unsure.text
    record = await get_breeding(client, owner, br_id)
    bred = date.fromisoformat(str(br["breeding_date"]))
    assert record["outcome"] == "CONFIRMED_PREGNANT"
    assert record["ultrasound_result_date"] == iso(today())
    # Pregnant first: the planned day-32 check stands. "Not sure" first: its
    # recheck (today + 14) is brought back to the day the pregnancy was seen.
    assert record["ultrasound_date"] == (
        iso(today()) if unsure.status_code == 200 else iso(bred + timedelta(days=PLANNED_CHECK_DAY))
    )
    assert record["kid_count_detected"] == 2
    assert all(
        t.status != "PENDING" for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)
    )
    assert len(await audit_rows(br_id)) == (1 if unsure.status_code == 200 else 0)
    assert (await doe_row(int(doe["id"]))).current_bucket == "PREGNANCY_EARLY"


@pytest.mark.parametrize(("days_ago", "expected"), [(31, 422), (32, 200)])
async def test_r2_a_recheck_with_no_date_is_judged_on_the_farm_s_today(
    client: httpx.AsyncClient, days_ago: int, expected: int
) -> None:
    """POST /recheck with no scan date uses the farm's today: refused the day
    before the first planned check (naming that check), accepted on it."""
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, days_ago, tag=f"R2-TODAY-{days_ago}")
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    resp = await recheck(client, owner, br_id)
    assert resp.status_code == expected, resp.text
    if expected == 422:
        assert iso(bred + timedelta(days=PLANNED_CHECK_DAY)) in resp.text
        assert await audit_rows(br_id) == []
        assert [
            (t.status, t.due_date) for t in await linked_tasks(br_id, TaskCategory.ULTRASOUND.value)
        ] == [("PENDING", bred + timedelta(days=PLANNED_CHECK_DAY))]
    else:
        assert resp.json()["ultrasound_date"] == iso(today() + timedelta(days=RECHECK_DEFAULT_DAYS))
        (row,) = await audit_rows(br_id)
        assert row.evidence_date == today()


async def test_r2_the_dashboard_lists_the_recheck_not_the_closed_check(
    client: httpx.AsyncClient,
) -> None:
    """The dashboard's pregnancy checks follow the recheck: the closed day-32
    check leaves the list; a recheck due within the week appears, one due in
    two weeks does not yet."""
    owner = await owner_with_farm(client)
    _d1, _b1, near = await bred_on(client, owner, 33, tag="R2-DASH-N")
    _d2, _b2, far = await bred_on(client, owner, 33, tag="R2-DASH-F")

    async def due_checks() -> list[tuple[int, str | None, str]]:
        resp = await client.get("/api/dashboard", headers=owner)
        assert resp.status_code == 200, resp.text
        return sorted(
            (
                int(str(json_object(t)["breeding_record_id"])),
                str(json_object(t)["title_key"]),
                str(json_object(t)["due_date"]),
            )
            for t in json_object(resp.json())["ultrasounds_due"]
        )

    before = await due_checks()
    assert {(row[0], row[1]) for row in before} == {
        (int(near["id"]), "pregnancy_check"),
        (int(far["id"]), "pregnancy_check"),
    }

    soon = iso(today() + timedelta(days=3))
    assert (
        await scan(client, owner, int(near["id"]), result="INCONCLUSIVE", recheck_on=soon)
    ).status_code == 200
    assert (await scan(client, owner, int(far["id"]), result="INCONCLUSIVE")).status_code == 200
    assert await due_checks() == [(int(near["id"]), "pregnancy_recheck", soon)]


async def test_r2_a_bought_pregnant_record_has_no_recheck(client: httpx.AsyncClient) -> None:
    """breeding-01's confirmed record from an estimated service is already
    answered: neither route can turn it back into an open check."""
    from .test_breeding_unrecorded_service import recorded

    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, tag="R2-BOUGHT")
    body = await recorded(
        client,
        owner,
        int(doe["id"]),
        today() - timedelta(days=60),
        today() - timedelta(days=10),
    )
    br_id = int(str(body["id"]))
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    before = await get_breeding(client, owner, br_id)
    assert (await recheck(client, owner, br_id)).status_code == 409
    assert (
        await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(today()))
    ).status_code == 409
    assert await get_breeding(client, owner, br_id) == before
    assert await audit_rows(br_id) == []


async def test_r2_a_legacy_record_with_no_planned_check_gets_its_floor_from_the_recheck(
    client: httpx.AsyncClient,
) -> None:
    """A legacy PENDING row with no planned check: "not sure" waits for day
    32; once a recheck is planned, Pregnant waits for day 32 as well (it had
    no floor before), and the CHECKs on the row still hold."""
    owner = await owner_with_farm(client)
    _doe, _buck, br = await bred_on(client, owner, 45, tag="R2-NULL")
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE breeding_records SET ultrasound_date = NULL WHERE id = :id"),
            {"id": br_id},
        )
        await db.commit()

    early = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=20))
    )
    assert early.status_code == 422, early.text
    assert (await get_breeding(client, owner, br_id))["ultrasound_date"] is None

    unsure = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=33))
    )
    assert unsure.status_code == 200, unsure.text
    assert unsure.json()["ultrasound_date"] == iso(bred + timedelta(days=47))
    (row,) = await audit_rows(br_id)
    assert row.previous_values["ultrasound_date"] is None

    refused = await scan(
        client, owner, br_id, result="PREGNANT", kid_count=1, date=iso(bred + timedelta(days=30))
    )
    assert refused.status_code == 409, refused.text
    confirmed = await scan(
        client, owner, br_id, result="PREGNANT", kid_count=1, date=iso(bred + timedelta(days=32))
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["ultrasound_date"] == iso(bred + timedelta(days=32))
    assert confirmed.json()["ultrasound_result_date"] == iso(bred + timedelta(days=32))
