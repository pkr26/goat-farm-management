"""duties-01: the data revision that resumes recurring cleaning series stalled
while their latest occurrence awaits verification.

Before duties-01 a recurring CLEANING series got its next occurrence only at
verification, so a series whose latest occurrence is DONE (awaiting review)
has no PENDING row: the cleaner's board shows nothing until a supervisor acts.
d6a8c0e2f4b7 inserts one PENDING successor per such series, due recur_days
after the day the work was done (farm-local), never before the farm's today.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from uuid import uuid4

import httpx
from sqlalchemy import Connection, select, text

from app.db import get_engine, get_sessionmaker
from app.models import Farm, Task
from app.utils import today, utcnow

from .conftest import BACKEND_DIR, owner_with_farm
from .test_tasks_extended import make_animal, role_id, worker_headers

MIGRATION_FILE = "d6a8c0e2f4b7_resume_stalled_cleaning_series.py"


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("duties_01_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _series(connection: Connection, series_id: str) -> list[tuple[object, ...]]:
    return [
        tuple(row)
        for row in connection.execute(
            text(
                "SELECT status, due_date, category, title, animal_id, assigned_role_id, "
                "assigned_user_id, recur_days, auto_generated, created_by_id "
                "FROM tasks WHERE recurring_series_id = :series ORDER BY due_date, id"
            ),
            {"series": series_id},
        )
    ]


def _count(connection: Connection) -> int:
    migration = _load_migration()
    return int(connection.execute(text(migration.COUNT_SQL)).scalar_one())


def _documented_count(connection: Connection) -> int:
    """The rehearsal query docs/deployment.md gives the operator."""
    doc = (BACKEND_DIR.parent / "docs" / "deployment.md").read_text()
    section = doc.split("### Recurring cleaning duties waiting on verification", 1)[1]
    query = section.split("```sql", 1)[1].split("```", 1)[0]
    return int(connection.execute(text(query.strip().rstrip(";"))).scalar_one())


def _all_task_count(connection: Connection) -> int:
    return int(connection.execute(text("SELECT count(*) FROM tasks")).scalar_one())


def _utc_instant_on(day: date, hour: int = 6) -> datetime:
    """A naive-UTC completion instant on ``day`` (06:00 UTC is 11:30 in India)."""
    return datetime.combine(day, time(hour, 0))


async def _add(farm_id: int, **values: object) -> Task:
    async with get_sessionmaker()() as db:
        row = Task(farm_id=farm_id, auto_generated=False, **values)
        db.add(row)
        await db.commit()
        return row


async def test_the_revision_resumes_each_stalled_cleaning_series_once(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    _, worker_id = await worker_headers(client, owner, "CLEANER", "cleaner@farm.in")
    cleaner_role = await role_id(client, owner, "CLEANER")
    active_doe = await make_animal(client, owner, "PEN-DOE")
    dead_doe = await make_animal(client, owner, "DEAD-DOE")
    dead = await client.post(
        f"/api/animals/{dead_doe}/status", json={"new_status": "DEAD"}, headers=owner
    )
    assert dead.status_code == 200, dead.text
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        owner_id = farm.owner_id
    day = today()
    series = {
        name: str(uuid4())
        for name in (
            "daily_today",
            "daily_stale",
            "weekly",
            "evening",
            "animal_active",
            "animal_dead",
            "continues",
            "verified",
            "other_category",
            "personal_legacy",
        )
    }

    def done(**values: object) -> dict[str, object]:
        return {"status": "DONE", "category": "CLEANING", "recur_days": 1} | values

    # Completed today on its due day: tomorrow's scrub is missing.
    await _add(
        farm_id,
        title="Daily kidding-pen scrub",
        due_date=day,
        recurring_series_id=series["daily_today"],
        assigned_role_id=cleaner_role,
        created_by_id=owner_id,
        **done(completed_at=utcnow()),
    )
    # Completed five days ago and never verified: resumes today, not overdue.
    await _add(
        farm_id,
        title="Stale scrub",
        due_date=day - timedelta(days=5),
        recurring_series_id=series["daily_stale"],
        **done(completed_at=_utc_instant_on(day - timedelta(days=5))),
    )
    # A weekly scrub done two days ago: due five days from now.
    await _add(
        farm_id,
        title="Weekly deep clean",
        due_date=day - timedelta(days=2),
        recurring_series_id=series["weekly"],
        **done(recur_days=7, completed_at=_utc_instant_on(day - timedelta(days=2))),
    )
    # Done at 20:00 UTC, 01:30 the next day on the farm (Asia/Kolkata): the
    # farm-local work day, not the UTC date, anchors the weekly cadence.
    await _add(
        farm_id,
        title="Late-night scrub",
        due_date=day - timedelta(days=5),
        recurring_series_id=series["evening"],
        **done(recur_days=7, completed_at=_utc_instant_on(day - timedelta(days=4), hour=20)),
    )
    await _add(
        farm_id,
        title="Doe pen scrub",
        due_date=day,
        recurring_series_id=series["animal_active"],
        animal_id=active_doe,
        **done(completed_at=utcnow()),
    )
    await _add(
        farm_id,
        title="Dead doe pen scrub",
        due_date=day,
        recurring_series_id=series["animal_dead"],
        animal_id=dead_doe,
        **done(completed_at=utcnow()),
    )
    # Already continues: its latest row is PENDING.
    await _add(
        farm_id,
        title="Continuing scrub",
        due_date=day - timedelta(days=1),
        recurring_series_id=series["continues"],
        **done(completed_at=utcnow()),
    )
    await _add(
        farm_id,
        title="Continuing scrub",
        due_date=day,
        recurring_series_id=series["continues"],
        status="PENDING",
        category="CLEANING",
        recur_days=1,
    )
    # Reviewed: verification already continued (or deliberately ended) it.
    await _add(
        farm_id,
        title="Verified scrub",
        due_date=day,
        recurring_series_id=series["verified"],
        verified_at=utcnow(),
        **done(status="VERIFIED", completed_at=utcnow()),
    )
    # Not a verification-required category: completion always continued it.
    await _add(
        farm_id,
        title="Trough refill",
        due_date=day,
        recurring_series_id=series["other_category"],
        **done(category="OTHER", completed_at=utcnow()),
    )
    # A pre-D9 personal duty: no role on the row, the assignee's membership has one.
    await _add(
        farm_id,
        title="Personal scrub",
        due_date=day,
        recurring_series_id=series["personal_legacy"],
        assigned_user_id=worker_id,
        **done(completed_at=utcnow()),
    )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = await connection.run_sync(_all_task_count)
            assert await connection.run_sync(_count) == 6
            # The operator's rehearsal in docs/deployment.md counts the same rows.
            assert await connection.run_sync(_documented_count) == 6

            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_all_task_count) == before + 6

            async def tail(name: str) -> tuple[object, ...]:
                rows = await connection.run_sync(_series, series[name])
                return rows[-1]

            daily = await connection.run_sync(_series, series["daily_today"])
            assert daily == [
                (
                    "DONE",
                    day,
                    "CLEANING",
                    "Daily kidding-pen scrub",
                    None,
                    cleaner_role,
                    None,
                    1,
                    False,
                    owner_id,
                ),
                (
                    "PENDING",
                    day + timedelta(days=1),
                    "CLEANING",
                    "Daily kidding-pen scrub",
                    None,
                    cleaner_role,
                    None,
                    1,
                    False,
                    owner_id,
                ),
            ]
            assert (await tail("daily_stale"))[:2] == ("PENDING", day)
            assert (await tail("weekly"))[:2] == ("PENDING", day + timedelta(days=5))
            assert (await tail("evening"))[:2] == ("PENDING", day + timedelta(days=4))
            animal_row = await tail("animal_active")
            assert animal_row[:2] == ("PENDING", day + timedelta(days=1))
            assert animal_row[4] == active_doe
            personal = await tail("personal_legacy")
            assert personal[:2] == ("PENDING", day + timedelta(days=1))
            assert (personal[5], personal[6]) == (cleaner_role, worker_id)
            # Left alone: a departed animal, a continuing series, a reviewed
            # one and a category that never waited for review.
            for name, statuses in (
                ("animal_dead", ["DONE"]),
                ("continues", ["DONE", "PENDING"]),
                ("verified", ["VERIFIED"]),
                ("other_category", ["DONE"]),
            ):
                rows = await connection.run_sync(_series, series[name])
                assert [row[0] for row in rows] == statuses, name

            # Idempotent: every resumed series now continues.
            assert await connection.run_sync(_count) == 0
            assert await connection.run_sync(_documented_count) == 0
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_all_task_count) == before + 6

            # The downgrade is a deliberate no-op: the successors are valid
            # PENDING occurrences under the previous release too.
            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_all_task_count) == before + 6
            assert (await tail("daily_today"))[:2] == ("PENDING", day + timedelta(days=1))
            # And up again: nothing more.
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_all_task_count) == before + 6
        finally:
            await transaction.rollback()


async def test_the_revision_dates_from_the_farm_timezone_with_the_india_fallback(
    client: httpx.AsyncClient,
) -> None:
    """A farm on another calendar day gets its own today; an unknown zone
    falls back to Asia/Kolkata, as utils.today does."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    long_ago = today("Pacific/Kiritimati") - timedelta(days=10)
    kiritimati, broken = str(uuid4()), str(uuid4())
    for series_id in (kiritimati, broken):
        await _add(
            farm_id,
            title="Stalled scrub",
            due_date=long_ago,
            status="DONE",
            category="CLEANING",
            recur_days=1,
            recurring_series_id=series_id,
            completed_at=_utc_instant_on(long_ago),
        )

    def set_zone(connection: Connection, zone: str) -> None:
        connection.execute(
            text("UPDATE farms SET timezone = :zone WHERE id = :id"), {"zone": zone, "id": farm_id}
        )

    def pending_due(connection: Connection, series_id: str) -> date:
        due: date = connection.execute(
            text(
                "SELECT due_date FROM tasks WHERE recurring_series_id = :series "
                "AND status = 'PENDING'"
            ),
            {"series": series_id},
        ).scalar_one()
        return due

    def hide(connection: Connection, series_id: str) -> None:
        # Close the other series' latest row so each run resumes one series.
        connection.execute(
            text(
                "UPDATE tasks SET status = 'VERIFIED', verified_at = timezone('UTC', now()) "
                "WHERE recurring_series_id = :series"
            ),
            {"series": series_id},
        )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(set_zone, "Pacific/Kiritimati")
            await connection.run_sync(hide, broken)
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(pending_due, kiritimati) == today("Pacific/Kiritimati")
        finally:
            await transaction.rollback()

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(set_zone, "Not/A_Zone")
            await connection.run_sync(hide, kiritimati)
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(pending_due, broken) == today("Asia/Kolkata")
        finally:
            await transaction.rollback()

    # Nothing was committed.
    async with get_sessionmaker()() as db:
        pending = (
            await db.execute(
                select(Task.id).where(Task.status == "PENDING", Task.farm_id == farm_id)
            )
        ).all()
        assert pending == []
