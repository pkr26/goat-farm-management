"""duties-03, independent tester (round 1): the Farm Manager sees the whole
team's duties, and every new duty reaches someone who can close it.

The implementer's own tests pin the overdue tab, the dashboard's overdue
count, the tablet board, the Cleaner Manager guard and the 400s. These cases
aim at what they leave open:

- every board tab (today, upcoming, completed) and the deep link agree with
  each other for a tasks.view_all holder, and the owner's own to-do never
  leaks into any of them or into the dashboard;
- the tablet board's counts, not only its rows, stay the holder's own;
- tenancy: the same account is Farm Manager on one farm and Cleaner on
  another, and the team view follows the farm, never the account;
- a recurring team duty the manager closes keeps its crew (the next
  occurrence is the Feeder's, not the manager's);
- the owner can take the team view away (and give it back) in Team > Roles,
  and it takes effect on the next request; the role editor refuses it
  without "View assigned duties";
- the morning SMS digest stays the manager's own;
- GET /api/tasks/assignees: no email anywhere (a nameless worker is
  "Worker #id"), other farms' roles and members never listed, and
  category_roles / can_complete follow the owner's role edits, as does the
  POST /api/tasks refusal;
- POST /api/tasks: a refused unassigned duty leaves no row; a non-manager
  creator is held to the same rule; an owner can no longer give a duty to a
  read-only role;
- the data revision: tombstoned and custom "manager" roles are never granted,
  a Manager already holding the code is not bumped, recurring and
  animal-linked hidden duties are handed back, a skipped one and a read-only
  creator's are not, and the downgrade takes the code off an owner-granted
  custom role too.

Dates are relative to one ``today()`` read per test; nothing waits on a clock.
"""

from __future__ import annotations

import json
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text

from app.db import get_engine, get_sessionmaker
from app.models import (
    Animal,
    Farm,
    FarmMembership,
    NotificationRecipient,
    Role,
    Task,
    User,
)
from app.services.notifications import service as notification_service
from app.utils import today, utcnow

from .conftest import BACKEND_DIR, create_farm, owner_with_farm, provisioned_worker_login
from .test_health_extended import _backdated_batch_with_tasks, get_batch
from .test_tasks_extended import (
    WORKER_PW,
    add_worker,
    make_animal,
    make_custom_role,
    make_duty,
    role_id,
    worker_headers,
)
from .type_helpers import JsonObject, json_int, json_object

ASSIGNMENT_REQUIRED = "Choose a role or a worker for this duty"
CANNOT_COMPLETE = "This role cannot complete duties"
VIEW_ALL = "tasks.view_all"
MIGRATION_FILE = "e4b6d8f0a2c5_team_duties_view_all.py"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def _tabs(
    client: httpx.AsyncClient, headers: dict[str, str], view: str = "all"
) -> dict[str, Any]:
    response = await client.get("/api/tasks", params={"view": view}, headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


def _ids(rows: object) -> set[int]:
    assert isinstance(rows, list)
    return {json_int(json_object(row)["id"]) for row in rows}


async def _dashboard(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.get("/api/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


async def _role_row(client: httpx.AsyncClient, owner: dict[str, str], code: str) -> JsonObject:
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    return json_object(next(r for r in team.json()["roles"] if r["code"] == code))


async def _put_role_permissions(
    client: httpx.AsyncClient, owner: dict[str, str], role: JsonObject, permissions: list[str]
) -> JsonObject:
    response = await client.put(
        f"/api/team/roles/{role['id']}",
        json={
            "name": role["name"],
            "description": role["description"],
            "permissions": permissions,
            "expected_revision": role["revision"],
        },
        headers=owner,
    )
    assert response.status_code == 200, response.text
    return json_object(response.json())


async def _named_worker(
    client: httpx.AsyncClient, owner: dict[str, str], code: str, email: str, name: str
) -> tuple[dict[str, str], int]:
    return await worker_headers(client, owner, code, email, name)


async def _task_row(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(Task).where(Task.id == task_id))).scalar_one()


async def _user_id(email: str) -> int:
    async with get_sessionmaker()() as db:
        return int((await db.execute(select(User.id).where(User.email == email))).scalar_one())


# ---------------------------------------------------------------------------
# the board, the deep link and the dashboard agree for a view_all holder
# ---------------------------------------------------------------------------
async def test_every_tab_and_the_deep_link_show_the_manager_the_same_team_duties(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner = await owner_with_farm(client, "d03i-tabs-owner@farm.in")
    manager, _ = await _named_worker(client, owner, "MANAGER", "d03i-tabs-mgr@farm.in", "Raju")
    feeder, feeder_id = await _named_worker(
        client, owner, "FEEDER", "d03i-tabs-feeder@farm.in", "Ravi"
    )
    cleaner, _ = await _named_worker(
        client, owner, "CLEANER", "d03i-tabs-cleaner@farm.in", "Sravan"
    )
    feeder_role = await role_id(client, owner, "FEEDER")
    cleaner_role = await role_id(client, owner, "CLEANER")
    manager_role = await role_id(client, owner, "MANAGER")

    feed_today = await make_duty(
        client, owner, "Fill the hay racks", now, category="FEED", assigned_role_id=feeder_role
    )
    clean_later = await make_duty(
        client,
        owner,
        "Lime the kidding pen floor",
        now + timedelta(days=3),
        category="CLEANING",
        assigned_role_id=cleaner_role,
    )
    ravi_today = await make_duty(
        client, owner, "Carry the mineral bricks", now, assigned_user_id=feeder_id
    )
    manager_today = await make_duty(
        client, owner, "Phone the vet about the PPR batch", now, assigned_role_id=manager_role
    )
    owner_todo = await make_duty(client, owner, "Pay the electricity bill", now)
    feed_done = await make_duty(
        client, owner, "Soak the chickpea husk", now, category="FEED", assigned_role_id=feeder_role
    )
    done = await client.post(f"/api/tasks/{feed_done['id']}/complete", headers=feeder)
    assert done.status_code == 200, done.text

    board = await _tabs(client, manager)
    assert _ids(board["today"]) == {feed_today["id"], ravi_today["id"], manager_today["id"]}
    assert board["today_total"] == 3
    assert _ids(board["upcoming"]) == {clean_later["id"]}
    assert board["upcoming_total"] == 1
    assert feed_done["id"] in _ids(board["completed"])
    assert board["completed_total"] == 1
    every_row = set().union(*(_ids(board[tab]) for tab in ("today", "overdue", "upcoming")))
    assert owner_todo["id"] not in every_row | _ids(board["completed"])

    # The single-tab views clients actually ask for give the same rows.
    assert _ids((await _tabs(client, manager, "today"))["today"]) == _ids(board["today"])
    assert _ids((await _tabs(client, manager, "upcoming"))["upcoming"]) == _ids(board["upcoming"])
    assert _ids((await _tabs(client, manager, "completed"))["completed"]) == _ids(
        board["completed"]
    )

    # The dashboard counts what the board shows: never "Nothing due today".
    dashboard = await _dashboard(client, manager)
    assert dashboard["todays_tasks_total"] == 3
    assert _ids(dashboard["todays_tasks"]) == _ids(board["today"])
    assert dashboard["overdue_tasks_total"] == 0

    # The deep link resolves exactly the rows the board can show.
    for duty in (feed_today, clean_later, ravi_today, manager_today, feed_done):
        seen = await client.get(f"/api/tasks/{duty['id']}", headers=manager)
        assert seen.status_code == 200, (duty["title"], seen.text)
    hidden = await client.get(f"/api/tasks/{owner_todo['id']}", headers=manager)
    assert hidden.status_code == 404

    # The crew keep their own scope.
    cleaner_board = await _tabs(client, cleaner)
    assert feed_today["id"] not in _ids(cleaner_board["today"])
    assert (await client.get(f"/api/tasks/{feed_today['id']}", headers=cleaner)).status_code == 404


async def test_the_tablet_board_counts_stay_the_managers_own(client: httpx.AsyncClient) -> None:
    """view=worker returns counts for every tab: they must be the manager's
    own duties too, or the tablet's tab badges show the whole team."""
    now = today()
    owner = await owner_with_farm(client, "d03i-tablet-owner@farm.in")
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03i-tablet-mgr@farm.in")
    feeder_role = await role_id(client, owner, "FEEDER")
    cleaner_role = await role_id(client, owner, "CLEANER")
    manager_role = await role_id(client, owner, "MANAGER")
    for title, due, rid in (
        ("Fill the troughs", now, feeder_role),
        ("Scrub the feeders", now - timedelta(days=2), cleaner_role),
        ("Sweep the buck pen", now + timedelta(days=2), cleaner_role),
    ):
        await make_duty(client, owner, title, due, assigned_role_id=rid)
    own_today = await make_duty(
        client, owner, "Count the feed sacks", now, assigned_role_id=manager_role
    )
    own_personal = await make_duty(
        client, owner, "Collect the ear tags", now - timedelta(days=1), assigned_user_id=manager_id
    )

    worker_board = await _tabs(client, manager, "worker")
    assert _ids(worker_board["today"]) == {own_today["id"]}
    assert _ids(worker_board["overdue"]) == {own_personal["id"]}
    assert worker_board["today_total"] == 1
    assert worker_board["overdue_total"] == 1
    assert worker_board["upcoming_total"] == 0

    team_board = await _tabs(client, manager)
    assert team_board["today_total"] == 2
    assert team_board["overdue_total"] == 2
    assert team_board["upcoming_total"] == 1


# ---------------------------------------------------------------------------
# tenancy: the team view follows the farm's membership, never the account
# ---------------------------------------------------------------------------
async def test_a_manager_on_one_farm_who_is_a_cleaner_on_another_sees_only_his_cleaning_there(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner_a = await owner_with_farm(client, "d03i-ten-a@farm.in", farm_name="Nizamabad Farm")
    owner_b = await owner_with_farm(client, "d03i-ten-b@farm.in", farm_name="Armoor Farm")
    farm_b = int(owner_b["X-Farm-Id"])
    manager_a, manager_id = await worker_headers(client, owner_a, "MANAGER", "d03i-ten-mgr@farm.in")
    cleaner_role_b = await role_id(client, owner_b, "CLEANER")
    feeder_role_b = await role_id(client, owner_b, "FEEDER")
    async with get_sessionmaker()() as db:
        db.add(FarmMembership(user_id=manager_id, farm_id=farm_b, role_id=cleaner_role_b))
        await db.commit()
    on_b = manager_a | {"X-Farm-Id": str(farm_b)}

    feed_a = await make_duty(
        client,
        owner_a,
        "Farm A feeding",
        now,
        assigned_role_id=await role_id(client, owner_a, "FEEDER"),
    )
    feed_b = await make_duty(client, owner_b, "Farm B feeding", now, assigned_role_id=feeder_role_b)
    clean_b = await make_duty(
        client,
        owner_b,
        "Farm B cleaning",
        now,
        category="CLEANING",
        assigned_role_id=cleaner_role_b,
    )

    # Farm A: the team view, never farm B's rows.
    board_a = await _tabs(client, manager_a)
    assert _ids(board_a["today"]) == {feed_a["id"]}
    assert (await client.get(f"/api/tasks/{feed_b['id']}", headers=manager_a)).status_code == 404

    # Farm B: a Cleaner's own scope, whatever he holds on farm A.
    board_b = await _tabs(client, on_b)
    assert _ids(board_b["today"]) == {clean_b["id"]}
    assert board_b["today_total"] == 1
    assert (await client.get(f"/api/tasks/{feed_b['id']}", headers=on_b)).status_code == 404
    refused = await client.post(f"/api/tasks/{feed_b['id']}/complete", headers=on_b)
    assert refused.status_code == 403, refused.text
    assert (await _dashboard(client, on_b))["todays_tasks_total"] == 1
    # Neither the directory nor the create route is his on farm B.
    assert (await client.get("/api/tasks/assignees", headers=on_b)).status_code == 403
    created = await client.post(
        "/api/tasks",
        json={"title": "x", "due_date": now.isoformat(), "assigned_role_id": cleaner_role_b},
        headers=on_b,
    )
    assert created.status_code == 403
    assert (await _task_row(feed_b["id"])).status == "PENDING"


# ---------------------------------------------------------------------------
# closing a team duty
# ---------------------------------------------------------------------------
async def test_a_recurring_feed_duty_the_manager_closes_stays_with_the_feeders(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner = await owner_with_farm(client, "d03i-recur-owner@farm.in")
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03i-recur-mgr@farm.in")
    feeder, _ = await worker_headers(client, owner, "FEEDER", "d03i-recur-feeder@farm.in")
    feeder_role = await role_id(client, owner, "FEEDER")
    duty = await make_duty(
        client,
        owner,
        "Morning concentrate",
        now,
        category="FEED",
        assigned_role_id=feeder_role,
        recur_days=1,
    )

    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=manager)
    assert done.status_code == 200, done.text
    assert done.json()["completed_by_id"] == manager_id

    async with get_sessionmaker()() as db:
        series = list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.recurring_series_id == duty["recurring_series_id"])
                    .order_by(Task.due_date)
                )
            ).scalars()
        )
    assert [row.status for row in series] == ["DONE", "PENDING"]
    successor = series[1]
    assert successor.due_date == now + timedelta(days=1)
    assert successor.assigned_role_id == feeder_role
    assert successor.assigned_user_id is None

    # Tomorrow's occurrence is on the Feeder's board, not on the manager's tablet.
    assert successor.id in _ids((await _tabs(client, feeder, "upcoming"))["upcoming"])
    manager_tablet = await _tabs(client, manager, "worker")
    assert manager_tablet["upcoming_total"] == 0
    # ... while his team board still lists it.
    assert successor.id in _ids((await _tabs(client, manager, "upcoming"))["upcoming"])


async def test_the_manager_cannot_skip_or_complete_the_owners_own_todo(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner = await owner_with_farm(client, "d03i-todo-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03i-todo-mgr@farm.in")
    todo = await make_duty(client, owner, "Renew the bank loan papers", now - timedelta(days=1))

    skipped = await client.post(
        f"/api/tasks/{todo['id']}/skip", json={"reason": "Not needed"}, headers=manager
    )
    assert skipped.status_code == 403, skipped.text
    completed = await client.post(f"/api/tasks/{todo['id']}/complete", headers=manager)
    assert completed.status_code == 403, completed.text
    stored = await _task_row(todo["id"])
    assert stored.status == "PENDING"
    assert stored.completed_by_id is None and stored.skipped_by_id is None
    dashboard = await _dashboard(client, manager)
    assert dashboard["overdue_tasks_total"] == 0
    # The owner still has it.
    assert todo["id"] in _ids((await _tabs(client, owner, "overdue"))["overdue"])


async def test_a_manager_closes_a_duty_named_for_a_worker_who_has_since_left(
    client: httpx.AsyncClient,
) -> None:
    """A team duty stays the manager's to close whatever the assignee's state."""
    now = today()
    owner = await owner_with_farm(client, "d03i-left-owner@farm.in")
    manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03i-left-mgr@farm.in")
    _feeder, feeder_id = await worker_headers(client, owner, "FEEDER", "d03i-left-feeder@farm.in")
    duty = await make_duty(
        client, owner, "Carry water to the kids", now, assigned_user_id=feeder_id
    )
    team = (await client.get("/api/team", headers=owner)).json()
    membership = next(m for m in team["memberships"] if m["user_id"] == feeder_id)
    paused = await client.put(
        f"/api/team/workers/{membership['id']}/status", json={"is_active": False}, headers=owner
    )
    assert paused.status_code == 200, paused.text

    assert duty["id"] in _ids((await _tabs(client, manager, "today"))["today"])
    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=manager)
    assert done.status_code == 200, done.text
    assert done.json()["completed_by_id"] == manager_id


# ---------------------------------------------------------------------------
# the permission is the owner's to give and take
# ---------------------------------------------------------------------------
async def test_the_owner_takes_the_team_view_off_the_manager_and_gives_it_back(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner = await owner_with_farm(client, "d03i-revoke-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03i-revoke-mgr@farm.in")
    duty = await make_duty(
        client,
        owner,
        "Scrub the water troughs",
        now - timedelta(days=2),
        category="CLEANING",
        assigned_role_id=await role_id(client, owner, "CLEANER"),
    )
    role = await _role_row(client, owner, "MANAGER")
    held = [str(code) for code in role["permissions"]]
    assert VIEW_ALL in held

    stripped = await _put_role_permissions(
        client, owner, role, [code for code in held if code != VIEW_ALL]
    )
    assert VIEW_ALL not in stripped["permissions"]
    assert "tasks.view" in stripped["permissions"]
    assert duty["id"] not in _ids((await _tabs(client, manager, "overdue"))["overdue"])
    assert (await _dashboard(client, manager))["overdue_tasks_total"] == 0
    assert (await client.get(f"/api/tasks/{duty['id']}", headers=manager)).status_code == 404
    refused = await client.post(f"/api/tasks/{duty['id']}/complete", headers=manager)
    assert refused.status_code == 403
    # He still creates duties and reads the directory (tasks.create, not view_all).
    assert (await client.get("/api/tasks/assignees", headers=manager)).status_code == 200

    await _put_role_permissions(client, owner, stripped, [*stripped["permissions"], VIEW_ALL])
    assert duty["id"] in _ids((await _tabs(client, manager, "overdue"))["overdue"])
    assert (await _dashboard(client, manager))["overdue_tasks_total"] == 1


async def test_the_role_editor_lists_the_team_view_and_refuses_it_without_the_duty_view(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03i-editor-owner@farm.in")
    team = (await client.get("/api/team", headers=owner)).json()
    assert team["permission_labels"][VIEW_ALL] == "See the whole team's duties"
    duties_group = next(g for g in team["permission_groups"] if VIEW_ALL in g["codes"])
    assert duties_group["codes"][:2] == ["tasks.view", VIEW_ALL]
    holders = {r["code"] for r in team["roles"] if VIEW_ALL in r["permissions"]}
    assert holders == {"MANAGER"}

    refused = await client.post(
        "/api/team/roles",
        json={"name": "Watcher", "description": "", "permissions": [VIEW_ALL]},
        headers=owner,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "Permission 'tasks.view_all' requires 'tasks.view'."
    # A custom supervisor role may hold it with the duty view.
    assert await make_custom_role(client, owner, "Watcher", ["tasks.view", VIEW_ALL]) > 0


async def test_the_morning_sms_digest_stays_the_managers_own(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, "d03i-sms-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    _manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03i-sms-mgr@farm.in")
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        reference = today(farm.timezone)
    await make_duty(
        client,
        owner,
        "Cleaner scrubs pens",
        reference - timedelta(days=1),
        category="CLEANING",
        assigned_role_id=await role_id(client, owner, "CLEANER"),
    )
    await make_duty(
        client,
        owner,
        "Manager orders mineral mix",
        reference,
        assigned_role_id=await role_id(client, owner, "MANAGER"),
    )
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        membership_id = (
            await db.execute(
                select(FarmMembership.id).where(
                    FarmMembership.farm_id == farm_id, FarmMembership.user_id == manager_id
                )
            )
        ).scalar_one()
        recipient = NotificationRecipient(
            farm_id=farm_id,
            membership_id=membership_id,
            phone="+919999900003",
            daily_digest=True,
            screening_flags=True,
            kidding_watch=True,
            overdue_critical=True,
            feed_reorder=True,
        )
        db.add(recipient)
        await db.commit()
        body = await notification_service._digest_text_for_recipient(db, farm, recipient, reference)
    assert body is not None
    assert "Manager orders mineral mix" in body
    assert "Cleaner scrubs pens" not in body
    assert ": 1 duties today" in body
    assert "overdue" not in body


# ---------------------------------------------------------------------------
# GET /api/tasks/assignees
# ---------------------------------------------------------------------------
def _walk_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        keys = {str(k) for k in value}
        for child in value.values():
            keys |= _walk_keys(child)
        return keys
    if isinstance(value, list):
        out: set[str] = set()
        for child in value:
            out |= _walk_keys(child)
        return out
    return set()


async def test_the_directory_names_workers_without_emails_and_stays_on_its_farm(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03i-dir-owner@farm.in", farm_name="Home Farm")
    manager, manager_id = await _named_worker(
        client, owner, "MANAGER", "d03i-dir-mgr@farm.in", "Raju"
    )
    # A worker created without a name: User.display_name would fall back to
    # the login email, which the directory must never carry.
    nameless = await client.post(
        "/api/team/workers",
        json={
            "email": "d03i-dir-nameless@farm.in",
            "password": WORKER_PW,
            "role_id": await role_id(client, owner, "FEEDER"),
        },
        headers=owner,
    )
    assert nameless.status_code == 201, nameless.text
    nameless_id = await _user_id("d03i-dir-nameless@farm.in")
    # A second farm of the same owner, with its own crew.
    other = await create_farm(client, owner, "Second Farm")
    await add_worker(
        client, other, await role_id(client, other, "CLEANER"), "d03i-dir-other@farm.in", "Other"
    )
    other_team = (await client.get("/api/team", headers=other)).json()
    other_role_ids = {r["id"] for r in other_team["roles"]}

    response = await client.get("/api/tasks/assignees", headers=manager)
    assert response.status_code == 200, response.text
    body = json_object(response.json())
    raw = json.dumps(body)
    assert "@" not in raw
    assert not {"email", "phone", "pin", "password"} & _walk_keys(body)

    labels = {json_int(m["user_id"]): m["label"] for m in body["members"]}
    assert labels[manager_id] == "Raju"
    assert labels[nameless_id] == f"Worker #{nameless_id}"
    assert len(labels) == 2  # the owner holds no membership; farm two's crew is not here
    listed_roles = {json_int(r["id"]) for r in body["roles"]}
    assert not listed_roles & other_role_ids
    home_team = (await client.get("/api/team", headers=owner)).json()
    assert listed_roles == {r["id"] for r in home_team["roles"]}
    # The same directory answers the owner of the farm.
    owner_view = await client.get("/api/tasks/assignees", headers=owner)
    assert owner_view.status_code == 200
    assert owner_view.json() == body


async def test_a_role_edit_moves_the_directory_and_the_create_refusal_together(
    client: httpx.AsyncClient,
) -> None:
    """The owner takes 'Complete duties' off the Cleaner role: the directory
    stops preselecting it for Cleaning and greys it out, and the API refuses a
    duty for the role or for its worker."""
    now = today()
    owner = await owner_with_farm(client, "d03i-edit-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03i-edit-mgr@farm.in")
    _cleaner, cleaner_id = await worker_headers(client, owner, "CLEANER", "d03i-edit-cl@farm.in")
    feeder_role = await role_id(client, owner, "FEEDER")
    cleaner = await _role_row(client, owner, "CLEANER")

    before = json_object((await client.get("/api/tasks/assignees", headers=manager)).json())
    assert before["category_roles"] == {"FEED": feeder_role, "CLEANING": cleaner["id"]}
    can_complete = {r["code"]: r["can_complete"] for r in before["roles"]}
    assert can_complete["VIEWER"] is False
    assert all(v for code, v in can_complete.items() if code != "VIEWER")

    await _put_role_permissions(
        client,
        owner,
        cleaner,
        [str(c) for c in cleaner["permissions"] if c != "tasks.complete"],
    )
    after = json_object((await client.get("/api/tasks/assignees", headers=manager)).json())
    assert after["category_roles"] == {"FEED": feeder_role}
    assert next(r for r in after["roles"] if r["code"] == "CLEANER")["can_complete"] is False
    # The worker still appears, named, under a role that cannot complete.
    assert any(m["user_id"] == cleaner_id for m in after["members"])

    for assignment in ({"assigned_role_id": cleaner["id"]}, {"assigned_user_id": cleaner_id}):
        refused = await client.post(
            "/api/tasks",
            json={
                "title": "Lime the drain",
                "due_date": now.isoformat(),
                "category": "CLEANING",
            }
            | assignment,
            headers=manager,
        )
        assert refused.status_code == 400, (assignment, refused.text)
        assert refused.json()["detail"] == CANNOT_COMPLETE


async def test_the_directory_needs_the_create_right(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, "d03i-dir403-owner@farm.in")
    cleaner_manager, _ = await worker_headers(
        client, owner, "CLEANER_MANAGER", "d03i-dir403-cm@farm.in"
    )
    feeder, _ = await worker_headers(client, owner, "FEEDER", "d03i-dir403-feeder@farm.in")
    for headers in (cleaner_manager, feeder):
        refused = await client.get("/api/tasks/assignees", headers=headers)
        assert refused.status_code == 403
        assert refused.json()["detail"] == "Missing permission: tasks.create"


# ---------------------------------------------------------------------------
# POST /api/tasks
# ---------------------------------------------------------------------------
async def _count_titled(farm_id: int, title: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Task)
                    .where(Task.farm_id == farm_id, Task.title == title)
                )
            ).scalar_one()
        )


async def test_a_refused_unassigned_duty_leaves_no_row_and_the_rule_is_not_the_managers_alone(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner = await owner_with_farm(client, "d03i-create-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03i-create-mgr@farm.in")
    lead_role = await make_custom_role(
        client, owner, "Shed lead", ["tasks.view", "tasks.create", "tasks.complete"]
    )
    await add_worker(client, owner, lead_role, "d03i-create-lead@farm.in", "Mallesh")
    lead, lead_id = await provisioned_worker_login(client, "d03i-create-lead@farm.in", WORKER_PW)
    lead |= {"X-Farm-Id": owner["X-Farm-Id"]}

    for headers, title in ((manager, "Fix the gate latch"), (lead, "Patch the roof sheet")):
        for assignment in ({}, {"assigned_role_id": None, "assigned_user_id": None}):
            refused = await client.post(
                "/api/tasks",
                json={"title": title, "due_date": now.isoformat()} | assignment,
                headers=headers,
            )
            assert refused.status_code == 400, refused.text
            assert refused.json()["detail"] == ASSIGNMENT_REQUIRED
        assert await _count_titled(farm_id, title) == 0

    # The lead may give it to himself: it is then on his own board.
    mine = await make_duty(client, lead, "Patch the roof sheet", now, assigned_user_id=lead_id)
    assert mine["assigned_role_id"] == lead_role
    assert mine["id"] in _ids((await _tabs(client, lead, "worker"))["today"])
    # ... and the manager sees it on the team board.
    assert mine["id"] in _ids((await _tabs(client, manager, "today"))["today"])


async def test_a_creator_who_cannot_complete_duties_cannot_take_one_himself(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner = await owner_with_farm(client, "d03i-planner-owner@farm.in")
    planner_role = await make_custom_role(client, owner, "Planner", ["tasks.view", "tasks.create"])
    await add_worker(client, owner, planner_role, "d03i-planner@farm.in", "Planner")
    planner, planner_id = await provisioned_worker_login(client, "d03i-planner@farm.in", WORKER_PW)
    planner |= {"X-Farm-Id": owner["X-Farm-Id"]}

    refused = await client.post(
        "/api/tasks",
        json={
            "title": "Plan the deworming",
            "due_date": now.isoformat(),
            "assigned_user_id": planner_id,
        },
        headers=planner,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == CANNOT_COMPLETE
    # He can still give it to a crew that can.
    given = await make_duty(
        client,
        planner,
        "Plan the deworming",
        now,
        assigned_role_id=await role_id(client, owner, "VET"),
    )
    assert given["assigned_role_name"] == "Veterinarian"


async def test_the_owner_keeps_the_own_todo_but_not_a_read_only_assignee(
    client: httpx.AsyncClient,
) -> None:
    now = today()
    owner = await owner_with_farm(client, "d03i-owner-rules@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    _auditor, auditor_id = await worker_headers(client, owner, "VIEWER", "d03i-auditor@farm.in")
    viewer_role = await role_id(client, owner, "VIEWER")
    for assignment in ({"assigned_role_id": viewer_role}, {"assigned_user_id": auditor_id}):
        refused = await client.post(
            "/api/tasks",
            json={"title": "Audit the feed register", "due_date": now.isoformat()} | assignment,
            headers=owner,
        )
        assert refused.status_code == 400, (assignment, refused.text)
        assert refused.json()["detail"] == CANNOT_COMPLETE
    assert await _count_titled(farm_id, "Audit the feed register") == 0

    todo = await make_duty(client, owner, "Visit the Bodhan market", now)
    assert todo["assigned_role_id"] is None and todo["assigned_user_id"] is None


async def test_a_duty_for_a_worker_in_a_custom_crew_names_him(client: httpx.AsyncClient) -> None:
    """What the dialog's toast reads: the stored worker's name, with his role."""
    now = today()
    owner = await owner_with_farm(client, "d03i-crew-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03i-crew-mgr@farm.in")
    crew = await make_custom_role(client, owner, "Night watch", ["tasks.view", "tasks.complete"])
    await add_worker(client, owner, crew, "d03i-crew-w@farm.in", "Yadaiah")
    watchman, watchman_id = await provisioned_worker_login(client, "d03i-crew-w@farm.in", WORKER_PW)
    watchman |= {"X-Farm-Id": owner["X-Farm-Id"]}

    directory = json_object((await client.get("/api/tasks/assignees", headers=manager)).json())
    member = next(m for m in directory["members"] if m["user_id"] == watchman_id)
    assert member == {
        "user_id": watchman_id,
        "label": "Yadaiah",
        "role_id": crew,
        "role_name": "Night watch",
    }
    assert next(r for r in directory["roles"] if r["id"] == crew) == {
        "id": crew,
        "name": "Night watch",
        "code": None,
        "can_complete": True,
    }

    duty = await make_duty(
        client, manager, "Check the kidding pen at 2 am", now, assigned_user_id=watchman_id
    )
    assert duty["assigned_user_name"] == "Yadaiah"
    assert duty["assigned_role_name"] == "Night watch"
    assert duty["id"] in _ids((await _tabs(client, watchman, "worker"))["today"])


# ---------------------------------------------------------------------------
# the data revision
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("duties_03_independent_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _role_state(connection: Connection) -> dict[int, tuple[list[str], int]]:
    out: dict[int, tuple[list[str], int]] = {}
    for rid, permissions, revision in connection.execute(
        text("SELECT id, permissions, revision FROM roles")
    ):
        decoded = json.loads(permissions) if isinstance(permissions, str) else permissions
        out[int(rid)] = ([str(p) for p in decoded], int(revision))
    return out


def _assignments(connection: Connection) -> dict[int, tuple[int | None, int | None]]:
    return {
        int(tid): (rid, uid)
        for tid, rid, uid in connection.execute(
            text("SELECT id, assigned_role_id, assigned_user_id FROM tasks")
        )
    }


async def _raw_duty(
    farm_id: int,
    title: str,
    created_by_id: int,
    *,
    status: str = "PENDING",
    recur_days: int | None = None,
    animal_id: int | None = None,
) -> int:
    """A duty row in the shape the pre-fix API stored (nobody assigned)."""
    extras: dict[str, object] = {}
    if status == "SKIPPED":
        extras |= {"skipped_at": utcnow(), "skipped_by_id": created_by_id, "skip_reason": "rain"}
    if recur_days is not None:
        extras |= {"recur_days": recur_days, "recurring_series_id": f"d03i-{title}"}
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=today() - timedelta(days=1),
            status=status,
            category="OTHER",
            auto_generated=False,
            animal_id=animal_id,
            assigned_role_id=None,
            assigned_user_id=None,
            created_by_id=created_by_id,
            **extras,
        )
        db.add(task)
        await db.commit()
        return task.id


async def test_the_revision_over_a_lived_in_farm(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, "d03i-mig-owner@farm.in", farm_name="Lived-in Farm")
    farm_id = int(owner["X-Farm-Id"])
    retired_farm = int((await create_farm(client, owner, "Retired Farm"))["X-Farm-Id"])
    _manager, manager_id = await worker_headers(client, owner, "MANAGER", "d03i-mig-mgr@farm.in")
    _cleaner, cleaner_id = await worker_headers(client, owner, "CLEANER", "d03i-mig-cl@farm.in")
    _auditor, auditor_id = await worker_headers(client, owner, "VIEWER", "d03i-mig-aud@farm.in")
    look_alike = await make_custom_role(
        client, owner, "Farm Manager (old)", ["tasks.view", "tasks.create", "tasks.complete"]
    )
    supervisor = await make_custom_role(client, owner, "Supervisor", ["tasks.view", VIEW_ALL])
    animal = await make_animal(client, owner, "D03I-MIG-1")
    manager_role = await role_id(client, owner, "MANAGER")
    cleaner_role = await role_id(client, owner, "CLEANER")
    retired_manager = await role_id(client, owner | {"X-Farm-Id": str(retired_farm)}, "MANAGER")

    recurring = await _raw_duty(farm_id, "Weekly hoof check", manager_id, recur_days=7)
    with_goat = await _raw_duty(farm_id, "Weigh the limping doe", manager_id, animal_id=animal)
    by_cleaner = await _raw_duty(farm_id, "Buy lime powder", cleaner_id)
    untouched = {
        "skipped": await _raw_duty(farm_id, "Skipped earlier", manager_id, status="SKIPPED"),
        "auditor": await _raw_duty(farm_id, "Auditor's note", auditor_id),
    }

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> None:
                # Pre-release bundles: no team view anywhere yet ...
                for rid in (manager_role, retired_manager):
                    sync.execute(
                        text(
                            "UPDATE roles SET permissions = permissions - CAST(:g AS text) "
                            "WHERE id = :id"
                        ),
                        {"g": VIEW_ALL, "id": rid},
                    )
                # ... the second farm's Manager row is a tombstone ...
                sync.execute(
                    text("UPDATE roles SET deleted_at = now() WHERE id = :id"),
                    {"id": retired_manager},
                )

            await connection.run_sync(arrange)
            roles_before = await connection.run_sync(_role_state)
            tasks_before = await connection.run_sync(_assignments)

            await connection.run_sync(_run, "upgrade")
            roles_after = await connection.run_sync(_role_state)
            tasks_after = await connection.run_sync(_assignments)

            perms, revision = roles_before[manager_role]
            assert roles_after[manager_role] == ([*perms, VIEW_ALL], revision + 1)
            # Never the tombstoned Manager, the look-alike custom role, or
            # the custom supervisor (who already holds it: no bump).
            for rid in (retired_manager, look_alike, supervisor):
                assert roles_after[rid] == roles_before[rid], rid
            changed = {rid for rid in roles_after if roles_after[rid] != roles_before[rid]}
            assert changed == {manager_role}

            assert tasks_after[recurring] == (manager_role, manager_id)
            assert tasks_after[with_goat] == (manager_role, manager_id)
            assert tasks_after[by_cleaner] == (cleaner_role, cleaner_id)
            for key, task_id in untouched.items():
                assert tasks_after[task_id] == tasks_before[task_id], key
            moved = {tid for tid in tasks_after if tasks_after[tid] != tasks_before[tid]}
            assert moved == {recurring, with_goat, by_cleaner}

            # The downgrade takes the code off every holder, the owner's
            # custom supervisor included, and leaves the duties handed back.
            await connection.run_sync(_run, "downgrade")
            roles_down = await connection.run_sync(_role_state)
            assert VIEW_ALL not in roles_down[supervisor][0]
            assert roles_down[supervisor][1] == roles_after[supervisor][1] + 1
            assert roles_down[manager_role][0] == perms
            assert roles_down[retired_manager] == roles_after[retired_manager]
            assert roles_down[look_alike] == roles_after[look_alike]
            assert await connection.run_sync(_assignments) == tasks_after
        finally:
            await transaction.rollback()

    # The rolled-back rehearsal left the live rows as they were.
    async with get_sessionmaker()() as db:
        stored = (await db.execute(select(Task).where(Task.id == recurring))).scalar_one()
        assert stored.assigned_user_id is None
        manager_row = await db.get(Role, manager_role)
        assert manager_row is not None and VIEW_ALL in manager_row.permission_set()


# ---------------------------------------------------------------------------
# the health round routes follow the duty board's rule
# ---------------------------------------------------------------------------
async def test_the_manager_starts_the_vets_herd_round_and_a_health_hand_without_the_view_cannot(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "d03i-round-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03i-round-mgr@farm.in")
    hand_role = await make_custom_role(
        client,
        owner,
        "Health hand",
        ["animals.view", "health.view", "health.manage", "tasks.view", "tasks.complete"],
    )
    await add_worker(client, owner, hand_role, "d03i-round-hand@farm.in", "Hand")
    hand, _ = await provisioned_worker_login(client, "d03i-round-hand@farm.in", WORKER_PW)
    hand |= {"X-Farm-Id": owner["X-Farm-Id"]}
    await make_animal(client, owner, "D03I-ROUND-1")
    vet_role = await role_id(client, owner, "VET")
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        duty = Task(
            farm_id=farm_id,
            title="Vaccinate PPR",
            due_date=today(farm.timezone),
            category="VACCINE",
            auto_generated=True,
            status="PENDING",
            title_args={},
            assigned_role_id=vet_role,
            created_by_id=farm.owner_id,
        )
        db.add(duty)
        await db.commit()
        task_id = duty.id

    refused = await client.post(f"/api/health/rounds/{task_id}/start", headers=hand)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "This duty is not assigned to you"

    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=manager)
    assert started.status_code == 200, started.text
    assert (await _task_row(task_id)).status == "PENDING"


async def test_the_managers_close_of_a_quarantine_release_still_waits_for_the_health_work(
    client: httpx.AsyncClient,
) -> None:
    """The team view lets the manager act on the day-45 release (the Animal
    Mover's duty), but never past its gates: with the batch's Veterinarian
    duties still open the release is refused, the bought goats stay in
    quarantine, and the protocol duty cannot be skipped either."""
    owner = await owner_with_farm(client, "d03i-release-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "d03i-release-mgr@farm.in")
    detail = await _backdated_batch_with_tasks(client, owner)
    release = next(t for t in detail["tasks"] if t["title_key"] == "quarantine_release")
    assert release["assigned_role_name"] == "Animal Mover"
    assert any(t["status"] == "PENDING" and t["id"] != release["id"] for t in detail["tasks"])

    refused = await client.post(f"/api/tasks/{release['id']}/complete", headers=manager)
    assert refused.status_code == 409, refused.text
    assert "prerequisite" in refused.json()["detail"]
    no_skip = await client.post(
        f"/api/tasks/{release['id']}/skip", json={"reason": "Vet is away"}, headers=manager
    )
    assert no_skip.status_code == 409, no_skip.text
    after = await get_batch(client, owner, detail["batch"]["id"])
    assert next(t for t in after["tasks"] if t["id"] == release["id"])["status"] == "PENDING"
    async with get_sessionmaker()() as db:
        held = (
            await db.execute(
                select(func.count())
                .select_from(Animal)
                .where(
                    Animal.farm_id == int(owner["X-Farm-Id"]),
                    Animal.current_bucket == "QUARANTINE",
                    Animal.status == "ACTIVE",
                )
            )
        ).scalar_one()
    assert held == 2
