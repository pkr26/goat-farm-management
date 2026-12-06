"""duties-03: GET /api/tasks/assignees, the duty creator's directory.

The only roster of roles and workers used to be GET /api/team, behind
team.manage, so the Farm Manager (tasks.create, no team.manage) could not
assign a duty: every duty he created became an owner-only to-do that no
worker ever saw. The directory gives every tasks.create holder the live roles
(with whether each can complete duties) and the active members of live roles,
named by assignee_label: never an email or phone number.
"""

import json

import httpx
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import Role, User
from app.utils import utcnow

from .conftest import owner_with_farm
from .test_tasks_extended import WORKER_PW, make_custom_role, role_id, worker_headers
from .type_helpers import JsonObject, json_object

ASSIGNEES = "/api/tasks/assignees"


async def _directory(client: httpx.AsyncClient, headers: dict[str, str]) -> JsonObject:
    response = await client.get(ASSIGNEES, headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


async def _add_named_worker(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    rid: int,
    email: str,
    name: str | None,
) -> int:
    body: dict[str, object] = {"email": email, "password": WORKER_PW, "role_id": rid}
    if name is not None:
        body["name"] = name
    response = await client.post("/api/team/workers", json=body, headers=owner)
    assert response.status_code == 201, response.text
    return int(response.json()["user_id"])


async def test_the_manager_gets_roles_and_named_members_without_emails(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "assignees-owner@farm.in")
    manager, manager_id = await worker_headers(
        client, owner, "MANAGER", "assignees-mgr@farm.in", name="Ravi"
    )
    cleaner_role = await role_id(client, owner, "CLEANER")
    sravan = await _add_named_worker(
        client, owner, cleaner_role, "sravan.private@farm.in", "Sravan"
    )
    unnamed = await _add_named_worker(client, owner, cleaner_role, "no.name@farm.in", None)

    raw = await client.get(ASSIGNEES, headers=manager)
    assert raw.status_code == 200, raw.text
    assert "@" not in raw.text, "the directory never carries an email address"
    body = json_object(raw.json())

    roles = {role["code"]: role for role in body["roles"]}
    assert roles["CLEANER"]["name"] == "Cleaner"
    assert roles["CLEANER"]["id"] == cleaner_role
    # Duty-facing presets hold tasks.view + tasks.complete; the read-only
    # Auditor holds neither complete nor any duty.
    assert roles["CLEANER"]["can_complete"] is True
    assert roles["MANAGER"]["can_complete"] is True
    assert roles["VIEWER"]["can_complete"] is False

    members = {member["user_id"]: member for member in body["members"]}
    assert set(members) == {manager_id, sravan, unnamed}
    assert members[sravan] == {
        "user_id": sravan,
        "label": "Sravan",
        "role_id": cleaner_role,
        "role_name": "Cleaner",
    }
    # A worker created without a name is named by number, never by email.
    assert members[unnamed]["label"] == f"Worker #{unnamed}"
    assert members[manager_id]["label"] == "Ravi"
    for member in body["members"]:
        assert set(member) == {"user_id", "label", "role_id", "role_name"}


async def test_tombstoned_roles_inactive_members_and_deleted_accounts_are_left_out(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "assignees-filter-owner@farm.in")
    cleaner_role = await role_id(client, owner, "CLEANER")
    kept = await _add_named_worker(client, owner, cleaner_role, "kept@farm.in", "Kept")
    paused = await _add_named_worker(client, owner, cleaner_role, "paused@farm.in", "Paused")
    gone = await _add_named_worker(client, owner, cleaner_role, "gone@farm.in", "Gone")
    retired_role = await make_custom_role(
        client, owner, "Night watch", ["tasks.view", "tasks.complete"]
    )
    on_retired = await _add_named_worker(client, owner, retired_role, "night@farm.in", "Night")

    team = (await client.get("/api/team", headers=owner)).json()
    paused_membership = next(m["id"] for m in team["memberships"] if m["user_id"] == paused)
    response = await client.put(
        f"/api/team/workers/{paused_membership}/status",
        json={"is_active": False},
        headers=owner,
    )
    assert response.status_code == 200, response.text
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User)
            .where(User.id == gone)
            .values(deleted_at=utcnow(), name=None, email=f"deleted-{gone}@deleted.invalid")
        )
        await db.execute(update(Role).where(Role.id == retired_role).values(deleted_at=utcnow()))
        await db.commit()

    body = await _directory(client, owner)
    assert {member["user_id"] for member in body["members"]} == {kept}
    assert retired_role not in {role["id"] for role in body["roles"]}
    assert on_retired not in {member["user_id"] for member in body["members"]}


async def test_only_duty_creators_read_the_directory(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, "assignees-perm-owner@farm.in")
    cleaner, _ = await worker_headers(client, owner, "CLEANER", "assignees-cleaner@farm.in")
    refused = await client.get(ASSIGNEES, headers=cleaner)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Missing permission: tasks.create"
    assert (await client.get(ASSIGNEES, headers=owner)).status_code == 200


async def test_the_directory_is_not_read_as_a_task_id(client: httpx.AsyncClient) -> None:
    """Declared before GET /api/tasks/{task_id}: 'assignees' is a route, not an id."""
    owner = await owner_with_farm(client, "assignees-route-owner@farm.in")
    body = await _directory(client, owner)
    assert set(body) == {"roles", "members", "category_roles"}


async def test_a_custom_role_without_complete_is_marked_and_the_directory_is_farm_scoped(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, "assignees-scope-owner@farm.in")
    other_owner = await owner_with_farm(client, "assignees-other-owner@farm.in")
    watcher = await make_custom_role(client, owner, "Watcher", ["tasks.view"])
    other_role = await make_custom_role(
        client, other_owner, "Other farm crew", ["tasks.view", "tasks.complete"]
    )
    await _add_named_worker(client, other_owner, other_role, "elsewhere@farm.in", "Elsewhere")

    body = await _directory(client, owner)
    roles = {role["id"]: role for role in body["roles"]}
    assert roles[watcher]["can_complete"] is False
    assert roles[watcher]["code"] is None
    assert other_role not in roles
    assert "Elsewhere" not in json.dumps(body)


async def test_the_manager_reads_the_directory_without_team_access(
    client: httpx.AsyncClient,
) -> None:
    """The directory follows tasks.create, not team.manage."""
    owner = await owner_with_farm(client, "assignees-login-owner@farm.in")
    manager, _ = await worker_headers(client, owner, "MANAGER", "assignees-login-mgr@farm.in")
    assert (await client.get("/api/team", headers=manager)).status_code == 403
    assert (await client.get(ASSIGNEES, headers=manager)).status_code == 200
