"""duties-03 with UI-003: the Farm Manager sees the whole team's duties.

Before this change task_scope and its twin visible_to gave every non-owner
only their own role's duties plus personal ones, so the Farm Manager's board
and dashboard said 'Nothing due today' while the owner saw the cleaner's
overdue work. ``tasks.view_all`` ("See the whole team's duties") is its own
permission, held by the MANAGER preset only and never derived from
``tasks.verify`` (the Cleaner Manager holds that) or ``tasks.create``:

- GET /api/tasks tabs, GET /api/tasks/{id} and the dashboard read the whole
  team's duties (every duty assigned to a role or a worker) for its holders;
- GET /api/tasks?view=worker (the tablet board) keeps the caller's own scope;
- complete and skip go through visible_to, so a holder may close a team duty
  and is recorded as the one who did it, as the owner is today;
- an unassigned duty stays the owner's own to-do ("Only you will see this
  duty"), so even a holder does not see it.
"""

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Farm, Task, User
from app.services.tasks import task_scope
from app.utils import today

from .conftest import owner_with_farm, provisioned_worker_login
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_health_extended import _backdated_batch_with_tasks, get_batch, post_event
from .test_tasks_extended import (
    WORKER_PW,
    add_worker,
    make_custom_role,
    make_duty,
    role_id,
    worker_headers,
)
from .type_helpers import JsonObject, json_object


async def _tabs(
    client: httpx.AsyncClient, headers: dict[str, str], view: str = "all"
) -> dict[str, Any]:
    response = await client.get("/api/tasks", params={"view": view}, headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


def _ids(rows: list[JsonObject]) -> list[int]:
    return [int(row["id"]) for row in rows]


async def _dashboard(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.get("/api/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


async def _overdue_cleaner_duty(
    client: httpx.AsyncClient, owner: dict[str, str], title: str = "Scrub kidding pens"
) -> dict[str, Any]:
    return await make_duty(
        client,
        owner,
        title=title,
        due=today() - timedelta(days=3),
        category="CLEANING",
        assigned_role_id=await role_id(client, owner, "CLEANER"),
    )


async def _custom_worker(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    name: str,
    email: str,
    permissions: list[str],
) -> tuple[dict[str, str], int]:
    rid = await make_custom_role(client, owner, name, permissions)
    await add_worker(client, owner, rid, email)
    headers, user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}, user_id


async def test_the_manager_sees_the_cleaners_overdue_duty_on_the_board_and_dashboard(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03-board-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03-board-mgr@farm.in")
    duty = await _overdue_cleaner_duty(client, owner)

    overdue = await _tabs(client, manager, view="overdue")
    assert duty["id"] in _ids(overdue["overdue"])
    assert overdue["overdue_total"] == 1

    dashboard = await _dashboard(client, manager)
    assert dashboard["overdue_tasks_total"] == 1
    assert _ids(dashboard["overdue_tasks"]) == [duty["id"]]

    # The deep link resolves the team duty too.
    exact = await client.get(f"/api/tasks/{duty['id']}", headers=manager)
    assert exact.status_code == 200, exact.text
    assert exact.json()["assigned_role_name"] == "Cleaner"


async def test_the_managers_tablet_board_keeps_his_own_duties_only(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03-tablet-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03-tablet-mgr@farm.in")
    duty = await _overdue_cleaner_duty(client, owner)
    own = await make_duty(
        client,
        owner,
        title="Order the birthing kit",
        due=today() - timedelta(days=1),
        assigned_role_id=await role_id(client, owner, "MANAGER"),
    )

    board = await _tabs(client, manager, view="worker")
    assert duty["id"] not in _ids(board["today"]) + _ids(board["overdue"])
    assert _ids(board["overdue"]) == [own["id"]]
    assert board["overdue_total"] == 1


async def test_the_cleaner_manager_does_not_see_the_feeders_duty(
    client: httpx.AsyncClient,
) -> None:
    """tasks.verify is review authority, not a farm-wide view."""
    owner = await owner_with_farm(client, "d03-cm-owner@farm.in")
    cleaner_manager, _ = await worker_headers(client, owner, "CLEANER_MANAGER", "d03-cm@farm.in")
    feed = await make_duty(
        client,
        owner,
        title="Top up the mineral lick",
        due=today() - timedelta(days=2),
        category="FEED",
        assigned_role_id=await role_id(client, owner, "FEEDER"),
    )

    tabs = await _tabs(client, cleaner_manager)
    assert feed["id"] not in _ids(tabs["today"] + tabs["overdue"] + tabs["upcoming"])
    assert tabs["overdue_total"] == 0
    assert (await _dashboard(client, cleaner_manager))["overdue_tasks_total"] == 0
    hidden = await client.get(f"/api/tasks/{feed['id']}", headers=cleaner_manager)
    assert hidden.status_code == 404


async def test_view_all_is_granted_by_its_own_permission_only(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03-own-perm-owner@farm.in")
    duty = await _overdue_cleaner_duty(client, owner)
    reviewer, _ = await _custom_worker(
        client,
        owner,
        "Supervisor without view-all",
        "d03-reviewer@farm.in",
        ["tasks.view", "tasks.create", "tasks.complete", "tasks.verify"],
    )
    watcher, _ = await _custom_worker(
        client,
        owner,
        "Team watcher",
        "d03-watcher@farm.in",
        ["dashboard.view", "tasks.view", "tasks.view_all"],
    )

    assert duty["id"] not in _ids((await _tabs(client, reviewer, "overdue"))["overdue"])
    assert duty["id"] in _ids((await _tabs(client, watcher, "overdue"))["overdue"])
    assert (await _dashboard(client, watcher))["overdue_tasks_total"] == 1


async def test_the_owners_own_todo_stays_hidden_from_the_manager(
    client: httpx.AsyncClient,
) -> None:
    """An unassigned duty is the owner's own to-do: 'Only you will see this duty'."""
    owner = await owner_with_farm(client, "d03-todo-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03-todo-mgr@farm.in")
    todo = await make_duty(client, owner, title="Call the bank", due=today())

    tabs = await _tabs(client, manager)
    assert todo["id"] not in _ids(tabs["today"])
    hidden = await client.get(f"/api/tasks/{todo['id']}", headers=manager)
    assert hidden.status_code == 404
    refused = await client.post(f"/api/tasks/{todo['id']}/complete", headers=manager)
    assert refused.status_code == 403


async def test_the_manager_completes_the_cleaners_duty_and_is_recorded(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03-complete-owner@farm.in")
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03-complete-mgr@farm.in")
    duty = await _overdue_cleaner_duty(client, owner)

    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=manager)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "DONE"
    assert done.json()["completed_by_id"] == manager_id
    async with get_sessionmaker()() as db:
        stored = (await db.execute(select(Task).where(Task.id == duty["id"]))).scalar_one()
        assert stored.completed_by_id == manager_id
    # A cleaning still needs someone else's check: the manager cannot verify
    # his own work, whoever the duty was for.
    verify = await client.post(f"/api/tasks/{duty['id']}/verify", headers=manager)
    assert verify.status_code == 409


async def test_the_manager_skips_a_team_duty_with_a_reason(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, "d03-skip-owner@farm.in")
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03-skip-mgr@farm.in")
    duty = await make_duty(
        client,
        owner,
        title="Fill the troughs",
        due=today(),
        category="FEED",
        assigned_role_id=await role_id(client, owner, "FEEDER"),
    )
    skipped = await client.post(
        f"/api/tasks/{duty['id']}/skip", json={"reason": "Rain filled them"}, headers=manager
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["skipped_by_id"] == manager_id


async def test_the_cleaner_still_cannot_close_the_feeders_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03-cleaner-owner@farm.in")
    cleaner, _ = await worker_headers(client, owner, "CLEANER", "d03-cleaner@farm.in")
    duty = await make_duty(
        client,
        owner,
        title="Refill the hay rack",
        due=today(),
        category="FEED",
        assigned_role_id=await role_id(client, owner, "FEEDER"),
    )
    refused = await client.post(f"/api/tasks/{duty['id']}/complete", headers=cleaner)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "This duty is not assigned to you"


async def test_the_manager_records_the_vets_batch_vaccine_from_its_duty(
    client: httpx.AsyncClient,
) -> None:
    """The health form follows the duty board's rule: the duty the manager sees
    and opens through 'Open form' is one the record may close."""
    owner = await owner_with_farm(client, "d03-health-owner@farm.in")
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03-health-mgr@farm.in")
    detail = await _backdated_batch_with_tasks(client, owner)
    batch_id = detail["batch"]["id"]
    # quarantine-v2 round A, repair 1 re-baseline (S2): the day-4 drench is
    # given before the batch's PPR.
    await seed_quarantine_drench(batch_id)
    ppr = next(t for t in detail["tasks"] if "PPR" in t["title"])
    assert ppr["assigned_role_name"] == "Veterinarian"

    response = await post_event(
        client,
        manager,
        scope="batch",
        purchase_batch_id=batch_id,
        type="VACCINE",
        product_name="PPR vaccine",
        task_id=ppr["id"],
    )
    assert response.status_code == 201, response.text
    after = await get_batch(client, owner, batch_id)
    closed = next(t for t in after["tasks"] if t["id"] == ppr["id"])
    assert closed["status"] == "DONE"
    assert closed["completed_by_id"] == manager_id


async def test_the_batch_page_shows_the_manager_its_duties_in_full(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03-batch-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03-batch-mgr@farm.in")
    detail = await _backdated_batch_with_tasks(client, owner)
    seen = await client.get(f"/api/purchases/{detail['batch']['id']}", headers=manager)
    assert seen.status_code == 200, seen.text
    rows = seen.json()["tasks"]
    assert rows
    # A full duty row (task_out) names its assignee; the redacted schedule
    # row a stranger gets does not.
    assert all(row.get("assigned_role_name") for row in rows)
    assert {row["assigned_role_name"] for row in rows} >= {"Veterinarian"}


async def test_a_deactivated_manager_loses_the_team_view(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, "d03-inactive-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03-inactive-mgr@farm.in")
    duty = await _overdue_cleaner_duty(client, owner)
    assert duty["id"] in _ids((await _tabs(client, manager, "overdue"))["overdue"])
    team = (await client.get("/api/team", headers=owner)).json()
    membership = next(m for m in team["memberships"] if m["email"] == "d03-inactive-mgr@farm.in")
    deactivated = await client.put(
        f"/api/team/workers/{membership['id']}/status",
        json={"is_active": False},
        headers=owner,
    )
    assert deactivated.status_code == 200, deactivated.text
    refused = await client.get("/api/tasks", headers=manager)
    assert refused.status_code in {401, 403, 404}


async def test_task_scope_without_permissions_is_the_callers_own_scope(
    client: httpx.AsyncClient,
) -> None:
    """services/notifications (the morning SMS digest) and the tablet board read
    task_scope without permissions: the manager's own duties, not the team's."""
    owner = await owner_with_farm(client, "d03-sms-owner@farm.in")
    _manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03-sms-mgr@farm.in")
    duty = await _overdue_cleaner_duty(client, owner)
    async with get_sessionmaker()() as db:
        farm = (
            await db.execute(select(Farm).where(Farm.id == int(owner["X-Farm-Id"])))
        ).scalar_one()
        user = (await db.execute(select(User).where(User.id == manager_id))).scalar_one()
        own = [row.id for row in (await db.execute(await task_scope(db, farm, user))).scalars()]
        team = [
            row.id
            for row in (
                await db.execute(await task_scope(db, farm, user, perms={"tasks.view_all"}))
            ).scalars()
        ]
    assert duty["id"] not in own
    assert duty["id"] in team
