"""duties-fu-03, independent tester.

The rider: api/tasks._is_herd_weighing_round no longer requires
auto_generated, so any herd-level WEIGHING duty (no animal, no purchase
batch) completes only once the farm holds a weight dated from
WEIGHING_EVIDENCE_LEAD_DAYS before its due date up to today. A WEIGHING duty
linked to one animal, or to a purchase batch, keeps its bare Done.

POST /api/tasks offers only FEED, CLEANING and OTHER, so a manual WEIGHING
duty is a legacy row (an older client, or a repeating series an older client
started that still spawns occurrences). These tests write such rows directly.

Also covered: the order of the answers (not pending, not assigned, then the
weights rule), tenancy, a repeating manual weighing series (a refused Done
spawns nothing; the successful one spawns exactly one next occurrence), the
same-key retry the tablet's review receipt sends, the view_all manager's
close, and the read-only stalled-series count in docs/deployment.md over
multi-farm and several-pending cases.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select, text

from app.api.tasks import WEIGHING_EVIDENCE_LEAD_DAYS, WEIGHING_NEEDS_WEIGHTS_DETAIL
from app.db import get_sessionmaker
from app.models import Farm, Task, TaskCategory, TaskStatus, WeightRecord
from app.services.cadence import ensure_cadence_tasks
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .test_tasks_extended import role_id, worker_headers
from .type_helpers import json_int, json_object, json_objects

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def _clear_pin_limiters() -> Iterator[None]:
    from app.api.auth import worker_roster_farm_limiter
    from app.ratelimit import auth_limiter

    auth_limiter.clear()
    worker_roster_farm_limiter.clear()
    yield
    auth_limiter.clear()
    worker_roster_farm_limiter.clear()


async def _mover_tablet(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, str]:
    """The shared farm tablet: the Animal Mover signed in with his PIN."""
    farm_id = int(owner["X-Farm-Id"])
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Ramesh",
            "email": "ramesh-fu03@farm.in",
            "role_id": await role_id(client, owner, "MOVER"),
            "pin": "4321",
        },
        headers={**owner, "Idempotency-Key": "create-ramesh-fu03"},
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": created.json()["id"], "pin": "4321"},
    )
    assert login.status_code == 200, login.text
    return {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Farm-Id": str(farm_id),
    }


async def _grower(client: httpx.AsyncClient, owner: dict[str, str], tag: str) -> int:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FEMALE_KIDS",
            "date_of_birth": (today() - timedelta(days=200)).isoformat(),
            "historical_import_reason": "Existing-herd test fixture",
        },
        headers=owner | {"Idempotency-Key": f"animal-{tag}"},
    )
    assert resp.status_code == 201, resp.text
    return json_int(resp.json()["id"])


async def _farm_today(farm_id: int) -> date:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return today(farm.timezone)


async def _legacy_weighing_duty(
    farm_id: int,
    *,
    due: date,
    role: int | None = None,
    animal_id: int | None = None,
    purchase_batch_id: int | None = None,
    recur_days: int | None = None,
    title: str = "Weigh the growers before the morning feed",
) -> int:
    """A manual (not auto-generated) WEIGHING row as an older client left it."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_args={},
            due_date=due,
            category=TaskCategory.WEIGHING.value,
            auto_generated=False,
            animal_id=animal_id,
            purchase_batch_id=purchase_batch_id,
            assigned_role_id=role,
            recur_days=recur_days,
            recurring_series_id=str(uuid4()) if recur_days else None,
        )
        db.add(task)
        await db.commit()
        return task.id


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def _series(task_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        first = await db.get(Task, task_id)
        assert first is not None and first.recurring_series_id is not None
        rows = await db.execute(
            select(Task)
            .where(
                Task.farm_id == first.farm_id,
                Task.recurring_series_id == first.recurring_series_id,
            )
            .order_by(Task.due_date, Task.id)
        )
        return list(rows.scalars())


async def _weight_rows(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(WeightRecord)
                    .where(WeightRecord.farm_id == farm_id)
                )
            ).scalar_one()
        )


async def _weigh(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    animal_id: int,
    kg: float,
    on: date | None = None,
) -> None:
    body: dict[str, object] = {"weight_kg": kg}
    if on is not None:
        body["date"] = on.isoformat()
    resp = await client.post(f"/api/animals/{animal_id}/weight", json=body, headers=headers)
    assert resp.status_code == 201, resp.text


def _needs_weights(resp: httpx.Response) -> None:
    assert resp.status_code == 409, resp.text
    body = json_object(resp.json())
    assert body["detail"] == WEIGHING_NEEDS_WEIGHTS_DETAIL
    assert body["code"] == "LIFECYCLE_CONFLICT"


def _untouched(task: Task) -> None:
    assert task.status == TaskStatus.PENDING.value
    assert task.completed_by_id is None
    assert task.completed_at is None
    assert task.skipped_at is None
    assert task.skip_reason is None


# ---------------------------------------------------------------------------
# A manual herd-level weighing duty
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_the_movers_manual_herd_weighing_duty_waits_for_the_weigh_sheet(
    client: httpx.AsyncClient,
) -> None:
    """Spec scenario on a manual herd duty: the Mover's Done is refused, the
    duty stays on his board, the manager enters a weight from the sheet, and
    the Mover's Done (a new key) closes it as his."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    grower = await _grower(client, owner, "NZB-F301")
    day = await _farm_today(farm_id)
    task_id = await _legacy_weighing_duty(
        farm_id, due=day, role=await role_id(client, owner, "MOVER")
    )

    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=tablet))
    _untouched(await _task(task_id))
    board = await client.get("/api/tasks", params={"view": "worker"}, headers=tablet)
    assert board.status_code == 200, board.text
    tabs = json_object(board.json())
    on_board = [json_int(t["id"]) for t in json_objects(tabs["today"] + tabs["overdue"])]
    assert task_id in on_board

    await _weigh(client, owner, grower, 17.9)
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=tablet)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value
    assert (await _task(task_id)).completed_by_id is not None


async def test_a_repeating_manual_weighing_series_spawns_only_on_the_real_close(
    client: httpx.AsyncClient,
) -> None:
    """A refused Done is rolled back: no next occurrence. The Done that
    succeeds spawns exactly one, dated recur_days after the due date."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-F302")
    day = await _farm_today(farm_id)
    task_id = await _legacy_weighing_duty(
        farm_id, due=day, role=await role_id(client, owner, "MOVER"), recur_days=30
    )

    for _ in range(2):
        _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))
    assert [t.id for t in await _series(task_id)] == [task_id]

    await _weigh(client, owner, grower, 18.0)
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
    assert done.status_code == 200, done.text

    series = await _series(task_id)
    assert len(series) == 2
    successor = series[1]
    assert successor.status == TaskStatus.PENDING.value
    assert successor.due_date == day + timedelta(days=30)
    assert successor.category == TaskCategory.WEIGHING.value
    assert successor.animal_id is None and successor.purchase_batch_id is None
    # The next occurrence is itself not due yet: that fence answers first.
    early = await client.post(f"/api/tasks/{successor.id}/complete", headers=owner)
    assert early.status_code == 409, early.text
    assert early.json()["detail"] == "This duty is not due yet"


async def test_skipping_a_repeating_manual_weighing_duty_is_unchanged(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = await _farm_today(farm_id)
    task_id = await _legacy_weighing_duty(
        farm_id, due=day, role=await role_id(client, owner, "MOVER"), recur_days=14
    )
    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))

    skipped = await client.post(
        f"/api/tasks/{task_id}/skip",
        json={"reason": "Platform scale broken; weigh after repair"},
        headers=owner,
    )

    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == TaskStatus.SKIPPED.value
    series = await _series(task_id)
    assert len(series) == 2
    assert series[1].due_date == day + timedelta(days=14)
    assert await _weight_rows(farm_id) == 0


async def test_an_overdue_manual_herd_duty_uses_the_same_evidence_window(
    client: httpx.AsyncClient,
) -> None:
    """Due 10 days ago: a weight from 8 days before the due date is too old,
    one from exactly 7 days before counts."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-F303")
    due = await _farm_today(farm_id) - timedelta(days=10)
    task_id = await _legacy_weighing_duty(farm_id, due=due)

    await _weigh(
        client, owner, grower, 16.0, on=due - timedelta(days=WEIGHING_EVIDENCE_LEAD_DAYS + 1)
    )
    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))
    _untouched(await _task(task_id))

    await _weigh(client, owner, grower, 16.4, on=due - timedelta(days=WEIGHING_EVIDENCE_LEAD_DAYS))
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
    assert done.status_code == 200, done.text


async def test_another_farms_weights_never_close_a_manual_herd_duty(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client)
    farm_a = int(owner_a["X-Farm-Id"])
    task_id = await _legacy_weighing_duty(farm_a, due=await _farm_today(farm_a))
    owner_b = await owner_with_farm(client, email="armoor@farm.in", farm_name="Armoor Farm")
    other = await _grower(client, owner_b, "ARM-F1")
    await _weigh(client, owner_b, other, 22.0)

    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner_a))
    _untouched(await _task(task_id))
    # Farm B cannot reach farm A's duty at all.
    cross = await client.post(f"/api/tasks/{task_id}/complete", headers=owner_b)
    assert cross.status_code == 404, cross.text


# ---------------------------------------------------------------------------
# Rows that keep their bare Done
# ---------------------------------------------------------------------------


async def test_a_manual_weighing_duty_for_a_purchase_batch_keeps_its_bare_done(
    client: httpx.AsyncClient,
) -> None:
    """Only a herd-level duty is guarded: one linked to a purchase batch (no
    animal) is not a herd round and closes as before."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = await _farm_today(farm_id)
    bought = await client.post(
        "/api/purchases/new",
        json={
            "date": day.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": 2,
            "avg_age_months": 10,
            "create_animals": True,
        },
        headers=owner,
    )
    assert bought.status_code == 201, bought.text
    batch_id = json_int(json_object(bought.json())["id"])
    weights_before = await _weight_rows(farm_id)
    task_id = await _legacy_weighing_duty(
        farm_id, due=day, purchase_batch_id=batch_id, title="Weigh the new batch"
    )

    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)

    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value
    assert await _weight_rows(farm_id) == weights_before


async def test_a_repeating_animal_weighing_duty_keeps_its_bare_done_and_its_series(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-F304")
    day = await _farm_today(farm_id)
    task_id = await _legacy_weighing_duty(
        farm_id, due=day, animal_id=grower, recur_days=30, title="Weigh doeling F304"
    )

    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)

    assert done.status_code == 200, done.text
    assert await _weight_rows(farm_id) == 0
    series = await _series(task_id)
    assert len(series) == 2
    assert series[1].animal_id == grower


async def test_a_manual_herd_duty_that_is_not_weighing_keeps_its_bare_done(
    client: httpx.AsyncClient,
) -> None:
    """The rule follows the category, not the words in the title."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    made = await client.post(
        "/api/tasks",
        json={
            "title": "Weigh the growers before the morning feed",
            "due_date": (await _farm_today(farm_id)).isoformat(),
            "category": "OTHER",
        },
        headers=owner,
    )
    assert made.status_code == 201, made.text

    done = await client.post(f"/api/tasks/{made.json()['id']}/complete", headers=owner)

    assert done.status_code == 200, done.text


# ---------------------------------------------------------------------------
# Order of the answers, roles and keys
# ---------------------------------------------------------------------------


async def test_a_closed_manual_herd_duty_answers_not_pending_not_missing_weights(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-F305")
    task_id = await _legacy_weighing_duty(farm_id, due=await _farm_today(farm_id))
    await _weigh(client, owner, grower, 18.3)
    first = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
    assert first.status_code == 200, first.text

    again = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)

    assert again.status_code == 409, again.text
    assert again.json()["detail"] == "Task is not pending"


async def test_a_worker_who_cannot_see_the_movers_duty_is_told_so_before_the_weights_rule(
    client: httpx.AsyncClient,
) -> None:
    """A Feeder does not learn the Mover's duty is waiting on weights: the
    assignment answer comes first, and nothing changes."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    task_id = await _legacy_weighing_duty(
        farm_id, due=await _farm_today(farm_id), role=await role_id(client, owner, "MOVER")
    )
    feeder, _ = await worker_headers(client, owner, "FEEDER", "feeder-fu03@farm.in", name="Lakshmi")

    resp = await client.post(f"/api/tasks/{task_id}/complete", headers=feeder)

    assert resp.status_code in (403, 404), resp.text
    assert resp.json()["detail"] != WEIGHING_NEEDS_WEIGHTS_DETAIL
    _untouched(await _task(task_id))


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_a_farm_manager_closes_the_movers_manual_herd_duty_after_entering_the_sheet(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    grower = await _grower(client, owner, "NZB-F306")
    task_id = await _legacy_weighing_duty(
        farm_id, due=await _farm_today(farm_id), role=await role_id(client, owner, "MOVER")
    )
    manager, manager_id = await worker_headers(
        client, owner, "MANAGER", "manager-fu03@farm.in", name="Srinivas"
    )
    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=tablet))
    # view_all: the manager sees the duty, so he gets the weights answer, not 403.
    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=manager))

    await _weigh(client, manager, grower, 19.1)
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=manager)

    assert done.status_code == 200, done.text
    assert done.json()["completed_by_id"] == manager_id
    # The Mover's later Done on the closed duty is a plain "not pending".
    late = await client.post(f"/api/tasks/{task_id}/complete", headers=tablet)
    assert late.status_code == 409, late.text
    assert late.json()["detail"] == "Task is not pending"


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_the_tablets_saved_done_retried_with_its_key_closes_the_manual_duty_once(
    client: httpx.AsyncClient,
) -> None:
    """The review receipt's Retry resends the original key K. Under K: 409
    while no weight, 409 again on a retry before the sheet is entered (a
    refusal is never replayed), 200 once a weight is in, then a replay."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    grower = await _grower(client, owner, "NZB-F307")
    task_id = await _legacy_weighing_duty(
        farm_id,
        due=await _farm_today(farm_id),
        role=await role_id(client, owner, "MOVER"),
        recur_days=30,
    )
    keyed = tablet | {"Idempotency-Key": "tablet-weigh-done-K"}

    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=keyed))
    retry_early = await client.post(f"/api/tasks/{task_id}/complete", headers=keyed)
    _needs_weights(retry_early)
    assert "Idempotency-Replayed" not in retry_early.headers

    await _weigh(client, owner, grower, 18.6)
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=keyed)
    assert done.status_code == 200, done.text
    assert "Idempotency-Replayed" not in done.headers
    replay = await client.post(f"/api/tasks/{task_id}/complete", headers=keyed)
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    # One close, one next occurrence: the replay spawned nothing more.
    assert len(await _series(task_id)) == 2


# ---------------------------------------------------------------------------
# docs/deployment.md: the read-only stalled-series count
# ---------------------------------------------------------------------------

_SECTION = "### Recurring cleaning duties waiting on verification"


def _stall_query() -> str:
    doc = (BACKEND_DIR.parent / "docs" / "deployment.md").read_text(encoding="utf-8")
    section = doc.split(_SECTION, 1)[1].split("\n### ", 1)[0]
    blocks = [part.split("```", 1)[0] for part in section.split("```sql")[1:]]
    query = next(b for b in blocks if "latest_pending" in b.lower()).strip().rstrip(";")
    assert query.lower().lstrip().startswith(("with ", "select "))
    return query


async def _stalled() -> int:
    async with get_sessionmaker()() as db:
        return int((await db.execute(text(_stall_query()))).scalar_one())


async def _occurrence(farm_id: int, series: str, due: date, status: str) -> int:
    values: dict[str, object] = {}
    stamp = datetime.combine(due, time(6, 0))
    if status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value):
        values["completed_at"] = stamp
    if status == TaskStatus.VERIFIED.value:
        values["verified_at"] = stamp
    if status == TaskStatus.SKIPPED.value:
        values["skipped_at"] = stamp
        values["skip_reason"] = "Rain"
    async with get_sessionmaker()() as db:
        row = Task(
            farm_id=farm_id,
            title="Scrub the kidding pens",
            title_args={},
            category="CLEANING",
            auto_generated=False,
            recur_days=7,
            recurring_series_id=series,
            due_date=due,
            status=status,
            **values,
        )
        db.add(row)
        await db.commit()
        return row.id


async def _rows_in(farm_id: int, series: str) -> int:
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


async def test_the_stall_count_matches_what_a_completion_would_do(
    client: httpx.AsyncClient,
) -> None:
    """Each seeded series is counted exactly when completing its latest
    pending occurrence adds no next one (services/tasks.py's rule), checked
    by completing it through the API."""
    pending, done, skipped = (
        TaskStatus.PENDING.value,
        TaskStatus.DONE.value,
        TaskStatus.SKIPPED.value,
    )
    owner_a = await owner_with_farm(client)
    farm_a = int(owner_a["X-Farm-Id"])
    owner_b = await owner_with_farm(client, email="bodhan@farm.in", farm_name="Bodhan Farm")
    farm_b = int(owner_b["X-Farm-Id"])
    day = await _farm_today(farm_a)
    assert await _stalled() == 0

    # Two pending occurrences below a later closed one: one stalled series.
    two_below = str(uuid4())
    await _occurrence(farm_a, two_below, day - timedelta(days=21), pending)
    two_below_latest = await _occurrence(farm_a, two_below, day - timedelta(days=14), pending)
    await _occurrence(farm_a, two_below, day - timedelta(days=7), done)
    # The latest occurrence is the pending one, with skipped and done ones
    # below it: completing it continues the series, so it is not counted.
    latest = str(uuid4())
    await _occurrence(farm_a, latest, day - timedelta(days=21), done)
    await _occurrence(farm_a, latest, day - timedelta(days=14), skipped)
    latest_pending = await _occurrence(farm_a, latest, day - timedelta(days=7), pending)
    # A stalled series on another farm is counted too (a deployment-wide count).
    other_farm = str(uuid4())
    other_pending = await _occurrence(farm_b, other_farm, day - timedelta(days=14), pending)
    await _occurrence(farm_b, other_farm, day - timedelta(days=7), done)

    assert await _stalled() == 2

    # The healthy series: completing it adds the next occurrence, as the
    # count says.
    before = await _rows_in(farm_a, latest)
    resp = await client.post(f"/api/tasks/{latest_pending}/complete", headers=owner_a)
    assert resp.status_code == 200, resp.text
    assert await _rows_in(farm_a, latest) == before + 1
    # The stalled ones: completing their latest pending occurrence adds none.
    before = await _rows_in(farm_a, two_below)
    resp = await client.post(f"/api/tasks/{two_below_latest}/complete", headers=owner_a)
    assert resp.status_code == 200, resp.text
    assert await _rows_in(farm_a, two_below) == before
    # Its older pending occurrence is now the latest pending: still stalled.
    assert await _stalled() == 2
    before = await _rows_in(farm_b, other_farm)
    resp = await client.post(f"/api/tasks/{other_pending}/complete", headers=owner_b)
    assert resp.status_code == 200, resp.text
    assert await _rows_in(farm_b, other_farm) == before
    assert await _stalled() == 1


async def test_the_stall_count_changes_nothing(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    day = await _farm_today(farm_id)
    series = str(uuid4())
    await _occurrence(farm_id, series, day - timedelta(days=14), TaskStatus.PENDING.value)
    await _occurrence(farm_id, series, day - timedelta(days=7), TaskStatus.DONE.value)

    async def snapshot() -> list[tuple[int, str, date]]:
        async with get_sessionmaker()() as db:
            rows = await db.execute(select(Task.id, Task.status, Task.due_date).order_by(Task.id))
            return [(r[0], r[1], r[2]) for r in rows]

    before = await snapshot()
    for _ in range(3):
        assert await _stalled() == 1
    assert await snapshot() == before


def test_the_stall_query_reads_only() -> None:
    lowered = " ".join(_stall_query().lower().split())
    for verb in ("insert ", "update ", "delete ", "alter ", "drop ", "truncate ", "for update"):
        assert verb not in lowered, verb


# ---------------------------------------------------------------------------
# Round 2: the tablet's second Done (the review receipt resent with its key)
# ---------------------------------------------------------------------------


async def _generated_round(client: httpx.AsyncClient, farm_id: int, tablet: dict[str, str]) -> int:
    """The monthly herd weighing round the cadence sweep issues, as the
    Mover's tablet board lists it."""
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await ensure_cadence_tasks(db, farm)
        await db.commit()
    board = await client.get("/api/tasks", params={"view": "worker"}, headers=tablet)
    assert board.status_code == 200, board.text
    tabs = json_object(board.json())
    rounds = [
        t
        for t in json_objects(tabs["today"] + tabs["overdue"])
        if t["category"] == TaskCategory.WEIGHING.value
    ]
    assert len(rounds) == 1, rounds
    assert rounds[0]["auto_generated"] is True
    assert rounds[0]["animal_id"] is None and rounds[0]["purchase_batch_id"] is None
    return json_int(rounds[0]["id"])


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_the_weigh_day_scenario_end_to_end_on_the_generated_round(
    client: httpx.AsyncClient,
) -> None:
    """06:00: the Mover taps Done (key K) and is refused; the round stays on
    his board and nothing is skipped. The Farm Manager enters two weights
    from the sheet. The tablet's next Done resends K (the receipt retry):
    it closes the round as the Mover's, once, and a further replay of K
    changes nothing."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    first_grower = await _grower(client, owner, "NZB-R201")
    second_grower = await _grower(client, owner, "NZB-R202")
    round_id = await _generated_round(client, farm_id, tablet)
    manager, _ = await worker_headers(
        client, owner, "MANAGER", "manager-r2-fu03@farm.in", name="Srinivas"
    )
    keyed = tablet | {"Idempotency-Key": "tablet-round-done-K"}

    _needs_weights(await client.post(f"/api/tasks/{round_id}/complete", headers=keyed))
    _untouched(await _task(round_id))

    await _weigh(client, manager, first_grower, 18.4)
    await _weigh(client, manager, second_grower, 21.0)
    done = await client.post(f"/api/tasks/{round_id}/complete", headers=keyed)

    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value
    assert "Idempotency-Replayed" not in done.headers
    closed = await _task(round_id)
    assert closed.status == TaskStatus.DONE.value
    assert closed.skipped_at is None and closed.skip_reason is None
    completed_by = closed.completed_by_id
    assert completed_by is not None

    replay = await client.post(f"/api/tasks/{round_id}/complete", headers=keyed)
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert (await _task(round_id)).completed_by_id == completed_by
    assert await _weight_rows(farm_id) == 2


@pytest.mark.parametrize("manager_closes", ["complete", "skip"])
@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_the_tablets_retried_key_after_the_manager_closed_the_round_is_not_pending(
    client: httpx.AsyncClient, manager_closes: str
) -> None:
    """The manager closes the round on the web himself (after entering the
    sheet, or by skipping it with the real reason). The tablet's retried
    Done under the original key K must answer a plain "not pending": never a
    replay of someone else's success and never the weights sentence again."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    grower = await _grower(client, owner, "NZB-R203")
    round_id = await _generated_round(client, farm_id, tablet)
    manager, manager_id = await worker_headers(
        client, owner, "MANAGER", f"manager-{manager_closes}-fu03@farm.in", name="Srinivas"
    )
    keyed = tablet | {"Idempotency-Key": f"tablet-round-{manager_closes}-K"}
    _needs_weights(await client.post(f"/api/tasks/{round_id}/complete", headers=keyed))

    if manager_closes == "complete":
        await _weigh(client, manager, grower, 19.3)
        closed = await client.post(f"/api/tasks/{round_id}/complete", headers=manager)
        expected = TaskStatus.DONE.value
    else:
        closed = await client.post(
            f"/api/tasks/{round_id}/skip",
            json={"reason": "Platform scale broken; weigh on Thursday"},
            headers=manager,
        )
        expected = TaskStatus.SKIPPED.value
    assert closed.status_code == 200, closed.text

    retried = await client.post(f"/api/tasks/{round_id}/complete", headers=keyed)

    assert retried.status_code == 409, retried.text
    assert retried.json()["detail"] == "Task is not pending"
    assert "Idempotency-Replayed" not in retried.headers
    after = await _task(round_id)
    assert after.status == expected
    if manager_closes == "complete":
        assert after.completed_by_id == manager_id
    else:
        assert after.skip_reason == "Platform scale broken; weigh on Thursday"


async def test_a_one_off_manual_herd_duty_weighed_early_closes_once_a_weight_is_in(
    client: httpx.AsyncClient,
) -> None:
    """A one-off manual duty may be closed before its due date (api/tasks
    complete: only generated and repeating duties wait for the due date). The
    spec: a manual herd weighing duty answers 409 with no weights and 200 once
    a weight is recorded. Weighed today, ten days early, with the weight
    recorded today, it must close; the 409 says "Record the weights first",
    which is false by then."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-R204")
    day = await _farm_today(farm_id)
    task_id = await _legacy_weighing_duty(farm_id, due=day + timedelta(days=10))
    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))

    await _weigh(client, owner, grower, 20.2)
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)

    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value


# ---------------------------------------------------------------------------
# Round 3: the evidence window's lower bound (min of due date and today)
# ---------------------------------------------------------------------------


async def _generated_weighing_row(farm_id: int, *, due: date) -> int:
    """The monthly herd round as the cadence sweep writes it, but dated by the
    test (no animal, no purchase batch, auto-generated)."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="Monthly weighing round — record weights; grow-out buckets first",
            title_key="monthly_weighing_round",
            title_args={"due_date": due.isoformat()},
            due_date=due,
            category=TaskCategory.WEIGHING.value,
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        return task.id


@pytest.mark.parametrize("shape", ["generated-round", "repeating-manual-duty"])
async def test_a_herd_round_due_tomorrow_still_answers_not_due_yet_with_todays_weights(
    client: httpx.AsyncClient, shape: str
) -> None:
    """Round 2 widened the window for a one-off manual duty closed early.
    The generated round and a repeating occurrence must still wait for their
    due date: a weight recorded today does not let them close a day early,
    and the answer is "not due yet", never the weights sentence."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, f"NZB-R3{len(shape)}")
    tomorrow = await _farm_today(farm_id) + timedelta(days=1)
    if shape == "generated-round":
        task_id = await _generated_weighing_row(farm_id, due=tomorrow)
    else:
        task_id = await _legacy_weighing_duty(farm_id, due=tomorrow, recur_days=30)
    await _weigh(client, owner, grower, 18.8)

    early = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)

    assert early.status_code == 409, early.text
    assert early.json()["detail"] == "This duty is not due yet"
    _untouched(await _task(task_id))
    if shape == "repeating-manual-duty":
        assert [t.id for t in await _series(task_id)] == [task_id]


async def test_a_one_off_herd_duty_due_within_the_lead_takes_the_last_seven_days(
    client: httpx.AsyncClient,
) -> None:
    """Due in three days and closed today: the window starts seven days
    before today (the earlier date), not four days before today (seven
    before the due date). A weight from eight days ago is too old; one from
    exactly seven days ago closes it, once."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-R301")
    day = await _farm_today(farm_id)
    task_id = await _legacy_weighing_duty(farm_id, due=day + timedelta(days=3))

    await _weigh(
        client, owner, grower, 15.2, on=day - timedelta(days=WEIGHING_EVIDENCE_LEAD_DAYS + 1)
    )
    _needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))
    _untouched(await _task(task_id))

    await _weigh(client, owner, grower, 15.6, on=day - timedelta(days=WEIGHING_EVIDENCE_LEAD_DAYS))
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value
    again = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == "Task is not pending"


async def test_a_weight_on_the_due_day_of_an_overdue_one_off_duty_counts(
    client: httpx.AsyncClient,
) -> None:
    """Overdue by a day: the window still starts seven days before the due
    date (the earlier date), so a weight from eight days ago counts and
    nothing about the overdue case moved with round 2."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-R302")
    day = await _farm_today(farm_id)
    due = day - timedelta(days=1)
    task_id = await _legacy_weighing_duty(farm_id, due=due)
    await _weigh(client, owner, grower, 16.1, on=due - timedelta(days=WEIGHING_EVIDENCE_LEAD_DAYS))

    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)

    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value
