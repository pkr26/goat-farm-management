"""breeding-04 phase A: a pregnancy check has three answers.

The scan dialog used to post one checkbox, unticked by default: a save made
without touching it recorded "not pregnant", which closed the service FAILED,
ran the cull check and reopened the doe for breeding — with no way back
(domain-osmanabadi-telangana-11, UI-024). An early transabdominal scan is
often not sure (87.5% accuracy at days 25-28), yet "not sure" could only be
entered as one of the two permanent answers.

* POST /api/breeding/{id}/ultrasound takes ``result`` PREGNANT, NOT_PREGNANT or
  INCONCLUSIVE. The legacy ``pregnant`` boolean still works; both together
  must agree (422 otherwise).
* INCONCLUSIVE, and POST /api/breeding/{id}/recheck, keep the service PENDING,
  close the current pregnancy-check duty DONE, plan a new one 14 days after
  the scan (never after day 60 from the service), move the planned check date
  and write a RECHECK_SCHEDULED row to the append-only breeding_record_audit.
"""

from __future__ import annotations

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
from app.models import Animal, BreedingRecord, BreedingRecordAudit, Task, TaskCategory
from app.models.helpers import expected_kidding_date
from app.services.breeding import (
    RECHECK_DEFAULT_DAYS,
    RECHECK_LATEST_GESTATION_DAY,
)
from app.utils import today

from .conftest import BACKEND_DIR, create_farm, owner_with_farm
from .test_breeding_extended import (
    ULTRASOUND_AFTER_BREEDING_DAYS,
    bred_doe,
    get_breeding,
    set_status,
    worker_headers,
)
from .type_helpers import Headers, JsonObject, json_object

REVISION = "f2a4c6e8b0d3"
PARENT = "e4b6d8f0a2c5"
MIGRATION_FILE = "f2a4c6e8b0d3_breeding_record_audit.py"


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


async def ultrasound_tasks(br_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.breeding_record_id == br_id,
                        Task.category == TaskCategory.ULTRASOUND.value,
                    )
                    .order_by(Task.id)
                )
            ).scalars()
        )


async def heat_watch_status(br_id: int) -> list[str]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task.status).where(
                        Task.breeding_record_id == br_id,
                        Task.category == TaskCategory.HEAT_WATCH.value,
                    )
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


async def bred_days_ago(
    client: httpx.AsyncClient, headers: Headers, days: int, tag: str = "D-1"
) -> tuple[JsonObject, JsonObject]:
    doe, _buck, br = await bred_doe(
        client, headers, tag=tag, breeding_date=today() - timedelta(days=days)
    )
    return doe, br


async def doe_state(doe_id: int) -> tuple[str, bool]:
    async with get_sessionmaker()() as db:
        doe = await db.get(Animal, doe_id)
        assert doe is not None
        return doe.current_bucket, doe.cull_candidate


# ---------------------------------------------------------------------------
# "Not sure — check again"
# ---------------------------------------------------------------------------


async def test_not_sure_keeps_the_service_open_and_plans_a_check_14_days_on(
    client: httpx.AsyncClient,
) -> None:
    """The spec's failing-first case: INCONCLUSIVE leaves the record PENDING,
    the old pregnancy-check duty DONE, a new one due 14 days after the scan,
    and an audit row."""
    owner = await owner_with_farm(client)
    doe, br = await bred_days_ago(client, owner, 33)
    br_id = int(br["id"])
    planned = date.fromisoformat(str(br["ultrasound_date"]))
    assert planned == today() - timedelta(days=1)

    resp = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(today()))
    assert resp.status_code == 200, resp.text
    out = json_object(resp.json())
    recheck_day = today() + timedelta(days=RECHECK_DEFAULT_DAYS)
    assert out["outcome"] == "PENDING"
    assert out["ultrasound_done"] is False
    assert out["pregnant"] is None
    assert out["ultrasound_result_date"] is None
    assert out["ultrasound_date"] == iso(recheck_day)

    tasks = await ultrasound_tasks(br_id)
    assert [t.status for t in tasks] == ["DONE", "PENDING"]
    assert tasks[0].completed_by_id is not None
    assert tasks[1].due_date == recheck_day
    assert tasks[1].title_key == "pregnancy_recheck"
    assert tasks[1].title_args == {
        "tag": doe["tag_number"],
        "breeding_date": br["breeding_date"],
        "due_date": iso(recheck_day),
    }
    assert tasks[1].assigned_role_id == tasks[0].assigned_role_id
    # The return-to-heat watch is answered by the eventual result, not "not sure".
    assert await heat_watch_status(br_id) == ["PENDING"]

    (row,) = await audit_rows(br_id)
    assert row.action == "RECHECK_SCHEDULED"
    assert (row.from_outcome, row.to_outcome) == ("PENDING", "PENDING")
    assert row.evidence_date == today()
    assert row.recheck_on == recheck_day
    assert row.previous_values == {
        "ultrasound_date": iso(planned),
        "closed_task_ids": [tasks[0].id],
    }
    assert row.actor_id == tasks[0].completed_by_id
    assert row.reason is None

    # Nothing counts as a failed service, and the doe stays in the breeding pen.
    assert await doe_state(int(doe["id"])) == ("BREEDING", False)


async def test_the_recheck_is_capped_at_day_60_after_the_service(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 52)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    cap = bred + timedelta(days=RECHECK_LATEST_GESTATION_DAY)
    assert cap < today() + timedelta(days=RECHECK_DEFAULT_DAYS)

    # An explicit date past the cap is refused, never silently moved.
    late = await scan(
        client,
        owner,
        br_id,
        result="INCONCLUSIVE",
        date=iso(today()),
        recheck_on=iso(cap + timedelta(days=1)),
    )
    assert late.status_code == 422, late.text
    assert cap.isoformat() in late.json()["detail"]
    assert len(await ultrasound_tasks(br_id)) == 1

    # The default lands on the cap.
    resp = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(today()))
    assert resp.status_code == 200, resp.text
    assert resp.json()["ultrasound_date"] == iso(cap)
    assert (await ultrasound_tasks(br_id))[-1].due_date == cap


async def test_a_scan_on_or_after_day_60_cannot_be_not_sure(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, RECHECK_LATEST_GESTATION_DAY)
    resp = await scan(client, owner, int(br["id"]), result="INCONCLUSIVE", date=iso(today()))
    assert resp.status_code == 422, resp.text
    assert "record pregnant or not pregnant" in resp.json()["detail"]
    assert await audit_rows(int(br["id"])) == []
    assert (await get_breeding(client, owner, int(br["id"])))["outcome"] == "PENDING"


async def test_not_sure_before_the_planned_check_is_refused_and_keeps_that_check(
    client: httpx.AsyncClient,
) -> None:
    """Verification round 1: before the planned day-32 check no scan can see a
    pregnancy, and that check is already the "check again". A "not sure"
    dated before it used to close the day-32 duty unperformed, plan a check
    on day 6-24 and accept a pregnant result from that day. It is refused
    (422) on both routes, and nothing changes: the planned check, its duty,
    the pregnant-result floor, and the early not-pregnant path."""
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 20)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    planned = bred + timedelta(days=ULTRASOUND_AFTER_BREEDING_DAYS)
    assert br["ultrasound_date"] == iso(planned)

    attempts = [
        await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(bred + timedelta(days=5))),
        await scan(client, owner, br_id, result="INCONCLUSIVE"),
        await scan(
            client,
            owner,
            br_id,
            result="INCONCLUSIVE",
            date=iso(bred),
            recheck_on=iso(planned + timedelta(days=1)),
        ),
        await recheck(client, owner, br_id),
        await recheck(
            client,
            owner,
            br_id,
            date=iso(bred + timedelta(days=1)),
            recheck_on=iso(bred + timedelta(days=2)),
        ),
    ]
    for resp in attempts:
        assert resp.status_code == 422, resp.text
        assert planned.isoformat() in resp.json()["detail"]

    assert await audit_rows(br_id) == []
    (task,) = await ultrasound_tasks(br_id)
    assert (task.status, task.due_date, task.title_key) == ("PENDING", planned, "pregnancy_check")
    record = await get_breeding(client, owner, br_id)
    assert (record["outcome"], record["ultrasound_date"]) == ("PENDING", iso(planned))

    # A pregnant result still waits for the planned check (as before the fix).
    early = await scan(
        client, owner, br_id, result="PREGNANT", kid_count=1, date=iso(bred + timedelta(days=19))
    )
    assert early.status_code == 409, early.text
    # A doe seen back in heat is still recorded on the day seen.
    negative = await scan(client, owner, br_id, result="NOT_PREGNANT", date=iso(today()))
    assert negative.status_code == 200, negative.text
    assert negative.json()["outcome"] == "FAILED"


async def test_not_sure_is_accepted_from_the_planned_check_day(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, ULTRASOUND_AFTER_BREEDING_DAYS)
    br_id = int(br["id"])
    day_before = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(today() - timedelta(days=1))
    )
    assert day_before.status_code == 422, day_before.text
    on_the_day = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(today()))
    assert on_the_day.status_code == 200, on_the_day.text
    assert on_the_day.json()["ultrasound_date"] == iso(
        today() + timedelta(days=RECHECK_DEFAULT_DAYS)
    )


async def test_a_record_with_no_planned_check_still_waits_for_day_32_to_be_not_sure(
    client: httpx.AsyncClient,
) -> None:
    """A legacy row with no planned check date: "not sure" still waits for the
    day-32 check every service is planned with, and the recheck it plans then
    sets the record's planned check."""
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 40)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    planned = bred + timedelta(days=ULTRASOUND_AFTER_BREEDING_DAYS)
    async with get_sessionmaker()() as db:
        record = await db.get(BreedingRecord, br_id)
        assert record is not None
        record.ultrasound_date = None
        await db.commit()

    early = await scan(
        client, owner, br_id, result="INCONCLUSIVE", date=iso(planned - timedelta(days=1))
    )
    assert early.status_code == 422, early.text
    assert planned.isoformat() in early.json()["detail"]
    resp = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(planned))
    assert resp.status_code == 200, resp.text
    assert resp.json()["ultrasound_date"] == iso(planned + timedelta(days=RECHECK_DEFAULT_DAYS))
    (row,) = await audit_rows(br_id)
    assert row.previous_values["ultrasound_date"] is None


async def test_recheck_dates_must_follow_the_scan(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 33)
    br_id = int(br["id"])
    for recheck_on in (today(), today() - timedelta(days=1)):
        resp = await recheck(client, owner, br_id, recheck_on=iso(recheck_on))
        assert resp.status_code == 422, resp.text
    before_service = date.fromisoformat(str(br["breeding_date"])) - timedelta(days=1)
    resp = await recheck(client, owner, br_id, date=iso(before_service))
    assert resp.status_code == 422, resp.text
    future = await recheck(client, owner, br_id, date=iso(today() + timedelta(days=3)))
    assert future.status_code == 422, future.text
    assert await audit_rows(br_id) == []


async def test_the_recheck_route_keeps_the_reason_and_a_chosen_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 34)
    br_id = int(br["id"])
    scan_day = today() - timedelta(days=1)
    chosen = today() + timedelta(days=10)
    resp = await recheck(
        client,
        owner,
        br_id,
        date=iso(scan_day),
        recheck_on=iso(chosen),
        reason="  Gut gas, fluid unclear  ",
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ultrasound_date"] == iso(chosen)
    (row,) = await audit_rows(br_id)
    assert row.evidence_date == scan_day
    assert row.recheck_on == chosen
    assert row.reason == "Gut gas, fluid unclear"


async def test_a_replayed_not_sure_is_refused_and_a_later_one_plans_again(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 35)
    br_id = int(br["id"])
    first_scan = today() - timedelta(days=2)
    first = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(first_scan))
    assert first.status_code == 200, first.text

    # A double submit (same scan) or an older scan entered after it: 409.
    for day in (first_scan, first_scan - timedelta(days=1)):
        replay = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(day))
        assert replay.status_code == 409, replay.text
    assert len(await audit_rows(br_id)) == 1
    assert [t.status for t in await ultrasound_tasks(br_id)] == ["DONE", "PENDING"]

    # A second scan that still could not tell: the recheck duty closes, a new one opens.
    second = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(today()))
    assert second.status_code == 200, second.text
    assert second.json()["ultrasound_date"] == iso(today() + timedelta(days=RECHECK_DEFAULT_DAYS))
    assert [t.status for t in await ultrasound_tasks(br_id)] == ["DONE", "DONE", "PENDING"]
    rows = await audit_rows(br_id)
    assert [r.evidence_date for r in rows] == [first_scan, today()]
    assert rows[1].previous_values["ultrasound_date"] == iso(
        first_scan + timedelta(days=RECHECK_DEFAULT_DAYS)
    )


async def test_after_a_recheck_the_answer_closes_the_recheck_duty(
    client: httpx.AsyncClient,
) -> None:
    """A rechecked service is answered like any other: pregnant from the
    service's first planned check (day 32, however the recheck moved the
    planned check), not pregnant on the day seen. A pregnancy seen before the
    recheck day is recorded on the day it was seen and brings the check
    forward to it."""
    owner = await owner_with_farm(client)
    doe, br = await bred_days_ago(client, owner, 50)
    br_id = int(br["id"])
    bred = date.fromisoformat(str(br["breeding_date"]))
    scan_day = today() - timedelta(days=14)
    resp = await scan(client, owner, br_id, result="INCONCLUSIVE", date=iso(scan_day))
    assert resp.status_code == 200, resp.text
    assert resp.json()["ultrasound_date"] == iso(today())

    # Before the first planned check a pregnant result is still refused.
    early = await scan(
        client,
        owner,
        br_id,
        result="PREGNANT",
        kid_count=1,
        date=iso(bred + timedelta(days=ULTRASOUND_AFTER_BREEDING_DAYS - 1)),
    )
    assert early.status_code == 409, early.text

    seen = today() - timedelta(days=1)
    confirmed = await scan(client, owner, br_id, result="PREGNANT", kid_count=1, date=iso(seen))
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    assert body["kid_count_detected"] == 1
    assert body["ultrasound_result_date"] == iso(seen)
    assert body["ultrasound_date"] == iso(seen)
    assert body["expected_kidding_date"] == iso(expected_kidding_date(bred))
    assert [t.status for t in await ultrasound_tasks(br_id)] == ["DONE", "DONE"]
    assert (await doe_state(int(doe["id"])))[0] == "PREGNANCY_EARLY"
    # The finished service can no longer be rechecked.
    again = await recheck(client, owner, br_id)
    assert again.status_code == 409, again.text


async def test_recheck_needs_breeding_manage_and_a_doe_in_the_herd(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe, br = await bred_days_ago(client, owner, 33)
    br_id = int(br["id"])
    feeder = await worker_headers(client, owner, "FEEDER", "feeder-b04@farm.in")
    refused = await recheck(client, feeder, br_id)
    assert refused.status_code == 403, refused.text

    await set_status(client, owner, int(doe["id"]), "SOLD")
    gone = await recheck(client, owner, br_id)
    assert gone.status_code == 409, gone.text
    assert await audit_rows(br_id) == []


# ---------------------------------------------------------------------------
# The two closing answers, and the legacy boolean
# ---------------------------------------------------------------------------


async def test_legacy_pregnant_false_still_records_not_pregnant(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 33)
    resp = await scan(client, owner, int(br["id"]), pregnant=False, date=iso(today()))
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome"] == "FAILED"


@pytest.mark.parametrize(
    ("body", "outcome"),
    [
        ({"result": "NOT_PREGNANT"}, "FAILED"),
        ({"result": "NOT_PREGNANT", "pregnant": False}, "FAILED"),
        ({"result": "PREGNANT", "kid_count": 2}, "CONFIRMED_PREGNANT"),
        ({"result": "PREGNANT", "pregnant": True}, "CONFIRMED_PREGNANT"),
    ],
)
async def test_an_explicit_result_closes_the_service(
    client: httpx.AsyncClient, body: dict[str, Any], outcome: str
) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, ULTRASOUND_AFTER_BREEDING_DAYS + 1)
    resp = await scan(client, owner, int(br["id"]), date=iso(today()), **body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["outcome"] == outcome
    assert await audit_rows(int(br["id"])) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"pregnant": None},
        {"result": "NOT_PREGNANT", "pregnant": True},
        {"result": "PREGNANT", "pregnant": False},
        {"result": "INCONCLUSIVE", "pregnant": False},
        {"result": "INCONCLUSIVE", "pregnant": True},
        {"result": "NOT_PREGNANT", "kid_count": 1},
        {"result": "INCONCLUSIVE", "kid_count": 1},
        {"result": "PREGNANT", "recheck_on": "2099-01-01"},
        {"pregnant": False, "recheck_on": "2099-01-01"},
        {"result": "MAYBE"},
    ],
)
async def test_a_missing_or_contradictory_answer_is_refused(
    client: httpx.AsyncClient, body: dict[str, Any]
) -> None:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, ULTRASOUND_AFTER_BREEDING_DAYS + 1)
    br_id = int(br["id"])
    resp = await scan(client, owner, br_id, date=iso(today()), **body)
    assert resp.status_code == 422, resp.text
    record = await get_breeding(client, owner, br_id)
    assert record["outcome"] == "PENDING"
    assert [t.status for t in await ultrasound_tasks(br_id)] == ["PENDING"]


# ---------------------------------------------------------------------------
# The append-only audit table
# ---------------------------------------------------------------------------


async def _one_recheck(client: httpx.AsyncClient) -> tuple[Headers, int, int]:
    owner = await owner_with_farm(client)
    _doe, br = await bred_days_ago(client, owner, 33)
    br_id = int(br["id"])
    resp = await recheck(client, owner, br_id)
    assert resp.status_code == 200, resp.text
    (row,) = await audit_rows(br_id)
    return owner, br_id, row.id


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE breeding_record_audit SET reason = 'rewritten' WHERE id = :id",
        "UPDATE breeding_record_audit SET recheck_on = recheck_on + 1 WHERE id = :id",
        "DELETE FROM breeding_record_audit WHERE id = :id",
    ],
)
async def test_the_audit_table_refuses_update_and_delete(
    client: httpx.AsyncClient, statement: str
) -> None:
    _owner, br_id, row_id = await _one_recheck(client)
    async with get_sessionmaker()() as db:
        with pytest.raises(DBAPIError, match="append-only"):
            await db.execute(text(statement), {"id": row_id})
        await db.rollback()
    (row,) = await audit_rows(br_id)
    assert row.reason is None


async def test_a_farm_purge_takes_the_audit_rows_with_their_records(
    client: httpx.AsyncClient,
) -> None:
    """The be-migrations-3 lesson: an append-only table must not block a
    tenant's deletion. A child-first purge leaves the append-only tables to
    their cascades; deleting the breeding records takes the audit rows."""
    from app.db import Base

    owner, _br_id, _row_id = await _one_recheck(client)
    farm_id = int(owner["X-Farm-Id"])
    farm_scoped = {
        table.name
        for table in Base.metadata.tables.values()
        if "farm_id" in table.c and table.name != "farms"
    }
    append_only = {"farm_owner_history", "breeding_record_audit"}
    async with get_sessionmaker()() as db:
        for table in reversed(Base.metadata.sorted_tables):
            if table.name not in farm_scoped or table.name in append_only:
                continue
            await db.execute(
                text(f'DELETE FROM "{table.name}" WHERE farm_id = :farm_id'),
                {"farm_id": farm_id},
            )
        await db.execute(text("DELETE FROM farms WHERE id = :farm_id"), {"farm_id": farm_id})
        await db.commit()
    async with get_sessionmaker()() as db:
        left = await db.scalar(
            text("SELECT count(*) FROM breeding_record_audit WHERE farm_id = :farm_id"),
            {"farm_id": farm_id},
        )
    assert left == 0


async def test_the_audit_rows_carry_their_record_s_farm(client: httpx.AsyncClient) -> None:
    """Tenant composite FK: a row cannot point at another farm's record."""
    owner, br_id, _row_id = await _one_recheck(client)
    other = await create_farm(client, {"Authorization": owner["Authorization"]}, "Beta Farm")
    insert = text(
        "INSERT INTO breeding_record_audit (farm_id, breeding_record_id, action, "
        "from_outcome, to_outcome, evidence_date, recheck_on) VALUES "
        "(:farm, :record, 'RECHECK_SCHEDULED', 'PENDING', 'PENDING', "
        "current_date, current_date + 1)"
    )
    async with get_sessionmaker()() as db:
        record = await db.get(BreedingRecord, br_id)
        assert record is not None
        with pytest.raises(IntegrityError, match="fk_breeding_record_audit_record"):
            await db.execute(insert, {"farm": int(other["X-Farm-Id"]), "record": br_id})
        await db.rollback()
    async with get_sessionmaker()() as db:
        # The same row on the record's own farm is accepted.
        await db.execute(insert, {"farm": int(owner["X-Farm-Id"]), "record": br_id})
        await db.rollback()


# ---------------------------------------------------------------------------
# The revision
# ---------------------------------------------------------------------------


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("breeding_04_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _schema_objects(connection: Connection) -> tuple[bool, int, int]:
    table = connection.execute(text("SELECT to_regclass('breeding_record_audit') IS NOT NULL"))
    triggers = connection.execute(
        text(
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgname LIKE 'trg_breeding_record_audit%'"
        )
    )
    functions = connection.execute(
        text("SELECT count(*) FROM pg_proc WHERE proname = 'breeding_record_audit_immutable'")
    )
    return (
        bool(table.scalar_one()),
        int(triggers.scalar_one()),
        int(functions.scalar_one()),
    )


async def test_the_revision_round_trips(client: httpx.AsyncClient) -> None:
    _owner, br_id, _row_id = await _one_recheck(client)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            assert await connection.run_sync(_schema_objects) == (True, 2, 1)
            # Down: the table, its triggers and function go; the record keeps
            # its moved check date and open recheck duty.
            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_schema_objects) == (False, 0, 0)
            pending = (
                await connection.execute(
                    text(
                        "SELECT count(*) FROM tasks WHERE breeding_record_id = :id "
                        "AND status = 'PENDING' AND category = 'ULTRASOUND'"
                    ),
                    {"id": br_id},
                )
            ).scalar_one()
            assert pending == 1
            # Up again: an empty table with both guards.
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_schema_objects) == (True, 2, 1)
            assert (
                await connection.execute(text("SELECT count(*) FROM breeding_record_audit"))
            ).scalar_one() == 0
        finally:
            await transaction.rollback()


def test_the_revision_chains_onto_the_previous_head() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT


def test_restore_floor_knows_the_new_revision() -> None:
    import subprocess

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


def test_the_scan_result_vocabulary() -> None:
    from typing import get_args

    from app.models import BreedingAuditAction
    from app.schemas.breeding import ScanResultValue

    assert set(get_args(ScanResultValue)) == {"PREGNANT", "NOT_PREGNANT", "INCONCLUSIVE"}
    assert {action.value for action in BreedingAuditAction} == {
        "RESULT_CORRECTED",
        "RECHECK_SCHEDULED",
    }
