"""duties-fu-03 rider (from the duties-01 triage): the read-only rehearsal count
in docs/deployment.md of recurring series that no completion can continue.

Only the latest occurrence of a series continues it (duties-01,
services/tasks.py ``_series_continues_after``). A series whose latest PENDING
occurrence has a later occurrence already closed, and no later PENDING one,
stops after that pending occurrence: completing or skipping it adds nothing.
The documented query counts those series; this test runs it against seeded
series and pins the rule it relies on.

A due-date edit (duties-04 phase B) must not move an occurrence before a later
closed occurrence of its series, or this rule must change: whichever is chosen
needs its own test there.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import func, select, text

from app.db import get_sessionmaker
from app.models import Farm, Task, TaskStatus
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .test_tasks_extended import role_id

SECTION = "### Recurring cleaning duties waiting on verification"


def _documented_stall_query() -> str:
    """The second SQL block of the section: the stalled-series count."""
    doc = (BACKEND_DIR.parent / "docs" / "deployment.md").read_text(encoding="utf-8")
    section = doc.split(SECTION, 1)[1].split("\n### ", 1)[0]
    blocks = [part.split("```", 1)[0] for part in section.split("```sql")[1:]]
    assert len(blocks) == 2, "the section holds the resume count and the stall count"
    query = blocks[1].strip().rstrip(";")
    # Read-only: a count, nothing that writes.
    lowered = query.lower()
    assert lowered.startswith("with latest_pending as")
    for verb in ("insert", "update", "delete", "alter", "drop", "truncate"):
        assert f"{verb} " not in lowered, verb
    return query


async def _stalled_count() -> int:
    async with get_sessionmaker()() as db:
        result = await db.execute(text(_documented_stall_query()))
        return int(result.scalar_one())


def _instant(day: date) -> datetime:
    return datetime.combine(day, time(6, 0))


async def _add(farm_id: int, series: str, due: date, status: str, **values: object) -> int:
    state: dict[str, object] = {}
    if status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value):
        state["completed_at"] = _instant(due)
    if status == TaskStatus.VERIFIED.value:
        state["verified_at"] = _instant(due)
    if status == TaskStatus.SKIPPED.value:
        state["skipped_at"] = _instant(due)
        state["skip_reason"] = "Rained all day"
    async with get_sessionmaker()() as db:
        row = Task(
            farm_id=farm_id,
            title="Scrub the kidding pens",
            category="CLEANING",
            auto_generated=False,
            recur_days=7,
            recurring_series_id=series,
            due_date=due,
            status=status,
            **state,
            **values,
        )
        db.add(row)
        await db.commit()
        return row.id


async def _series_rows(farm_id: int, series: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Task)
                    .where(Task.farm_id == farm_id, Task.recurring_series_id == series)
                )
            ).scalar_one()
        )


async def test_the_rehearsal_counts_only_series_no_completion_can_continue(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    cleaner = await role_id(client, owner, "CLEANER")
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        day = today(farm.timezone)
    assert await _stalled_count() == 0

    pending, done, skipped, verified = (
        TaskStatus.PENDING.value,
        TaskStatus.DONE.value,
        TaskStatus.SKIPPED.value,
        TaskStatus.VERIFIED.value,
    )
    common = {"assigned_role_id": cleaner}

    # Counted: an older occurrence still pending below a later one that is
    # closed, with nothing pending after it.
    stalled = str(uuid4())
    stalled_pending = await _add(farm_id, stalled, day - timedelta(days=14), pending, **common)
    await _add(farm_id, stalled, day - timedelta(days=7), done, **common)
    # Counted the same way when the later occurrence was skipped or verified.
    stalled_skip = str(uuid4())
    await _add(farm_id, stalled_skip, day - timedelta(days=21), pending, **common)
    await _add(farm_id, stalled_skip, day - timedelta(days=14), verified, **common)
    await _add(farm_id, stalled_skip, day - timedelta(days=7), skipped, **common)

    # Not counted: the ordinary series, its latest occurrence pending.
    healthy = str(uuid4())
    await _add(farm_id, healthy, day - timedelta(days=7), done, **common)
    await _add(farm_id, healthy, day, pending, **common)
    # Not counted: a reworked older occurrence beside a later pending one.
    rework = str(uuid4())
    await _add(farm_id, rework, day - timedelta(days=14), pending, **common)
    await _add(farm_id, rework, day - timedelta(days=7), done, **common)
    await _add(farm_id, rework, day, pending, **common)
    # Not counted: a series with nothing pending (closed out).
    closed = str(uuid4())
    await _add(farm_id, closed, day - timedelta(days=14), done, **common)
    await _add(farm_id, closed, day - timedelta(days=7), skipped, **common)

    assert await _stalled_count() == 2

    # The rule the count relies on: completing the stalled series' pending
    # occurrence adds no next one, and the series is simply over.
    before = await _series_rows(farm_id, stalled)
    resp = await client.post(f"/api/tasks/{stalled_pending}/complete", headers=owner)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == done
    assert await _series_rows(farm_id, stalled) == before
    assert await _stalled_count() == 1
