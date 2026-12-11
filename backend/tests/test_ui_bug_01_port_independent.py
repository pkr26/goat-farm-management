"""Independent tests for ui-bug-01-port (Farm Manager loses Plan and Money).

Written by the cluster's independent tester, aimed at what the implementer's
matrix (D, A, M, N, X) does not pin:

- refused owner saves (stale revision, a missing dependency, a name clash)
  and owner saves of other roles or workers never answer the notice;
- the Farm Manager worker itself can neither read nor answer it;
- the dismiss route's id boundaries all give the same 404;
- the save normaliser strips padding but keeps near-miss words, and
  create_role never normalises;
- a role form opened before the upgrade is refused after it;
- the upgrade's single ledger read (the owner's latest settle outcome) is
  matched on event, farm, role and migration, by JSON value, and the newest
  answer wins;
- a record of another migration neither blocks the trim nor is removed by
  this revision's downgrade;
- a role tombstoned after the upgrade is left alone by the downgrade.

The I3 text rule is re-implemented here from the plan, not imported, so the
app's rule is checked against an independent reading of it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy import Connection, text

from app.db import get_engine
from tests.conftest import create_farm, owner_with_farm
from tests.role_change_helpers import (
    GIVE_BACK_TEXT,
    KIND,
    NEW_ACCOUNTANT,
    NEW_MANAGER,
    NEW_TEXT,
    OLD_ACCOUNTANT,
    OLD_DUTIES03,
    OLD_GOAT,
    OLD_MANAGER,
    PLAN_AND_MONEY,
    REVISION,
    SETTLED_EVENT,
    by_code,
    delegate,
    events,
    keep,
    migrate,
    plan_and_money_statuses,
    put_role,
    read,
    records,
    role_id,
    roles,
    run,
    run_committed,
    set_role,
    sql,
    team,
    worker,
)

NOT_FOUND_BODY = {"detail": "Role-change notice not found."}
OWNER_ONLY = "Only the farm owner can answer role-change notices."
STALE = "This role changed since you opened it; refresh before saving."
DELEGATE = [*NEW_MANAGER, "team.manage"]
LATER = "f0e1d2c3b4a5"

# The plan's I3 rule, written out independently of app.permissions.
_AREAS = "Runs day-to-day operations: herd, breeding, health, feeding, purchases and duties"


def expected_text(permissions: list[str] | set[str]) -> str:
    held = set(permissions)
    text_ = _AREAS + (", and sees the whole team's duties" if "tasks.view_all" in held else "")
    text_ += "."
    money_or_plan = {c for c in held if c.startswith(("finance.", "simulation."))}
    if not money_or_plan and "team.manage" not in held:
        return text_ + " No money, planning or team admin."
    if {"finance.view", "simulation.view"} <= held and "team.manage" not in held:
        return text_ + " Also sees money and planning; no team admin."
    return text_


def test_the_independent_text_rule_agrees_with_the_fixtures() -> None:
    assert expected_text(NEW_MANAGER) == NEW_TEXT
    assert expected_text(OLD_MANAGER) == GIVE_BACK_TEXT


async def _rolled_back[R](body: Callable[[Connection], R]) -> R:
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            return await connection.run_sync(body)
        finally:
            await transaction.rollback()


async def _old_farm(
    client: httpx.AsyncClient, email: str = "owner@farm.in"
) -> tuple[dict[str, str], dict[str, str]]:
    """A farm whose Farm Manager sat at the 26-code bundle with the duties-03
    text, with a Manager worker logged in, after the data revision ran."""
    owner = await owner_with_farm(client, email=email, farm_name=f"{email} farm")
    manager = await worker(client, owner, "MANAGER", f"m-{email}")
    await migrate({int(owner["X-Farm-Id"]): (OLD_MANAGER, OLD_DUTIES03)})
    return owner, manager


async def _the_notice(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, Any]:
    notices: list[dict[str, Any]] = (await team(client, owner))["role_changes"]
    assert len(notices) == 1, notices
    return notices[0]


async def _record(notice_id: int) -> dict[str, Any]:
    found: list[dict[str, Any]] = await read(records)
    [record] = [r for r in found if r["id"] == notice_id]
    return record


async def _settles() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = await read(lambda c: events(c, SETTLED_EVENT))
    return found


async def _assert_still_open(
    client: httpx.AsyncClient, owner: dict[str, str], notice: dict[str, Any]
) -> None:
    assert (await team(client, owner))["role_changes"] == [notice]
    record = await _record(notice["notice_id"])
    assert record["notice_status"] == "open"
    assert record["settled_at"] is None
    assert await _settles() == []


# --------------------------------------------------------------------------
# Owner saves that do not answer the notice
# --------------------------------------------------------------------------


async def test_owner_saves_the_server_refuses_never_answer_the_notice(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    payload = await team(client, owner)
    role = by_code(payload)
    accountant = by_code(payload, "ACCOUNTANT")
    with_both = [*role["permissions"], *PLAN_AND_MONEY]

    stale = await put_role(
        client, owner, role, permissions=with_both, expected_revision=role["revision"] - 1
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == STALE

    needs_view = await put_role(
        client, owner, role, permissions=[*role["permissions"], "finance.manage"]
    )
    assert needs_view.status_code == 400, needs_view.text

    clash = await put_role(client, owner, role, name=accountant["name"], permissions=with_both)
    assert clash.status_code == 400, clash.text

    await _assert_still_open(client, owner, notice)
    assert by_code(await team(client, owner)) == role
    assert await plan_and_money_statuses(client, manager) == {403}


async def test_owner_saves_of_other_roles_and_workers_leave_the_manager_notice_open(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    payload = await team(client, owner)
    accountant = by_code(payload, "ACCOUNTANT")
    mover = by_code(payload, "MOVER")

    renamed = await put_role(client, owner, accountant, name="Books")
    assert renamed.status_code == 200, renamed.text
    created = await client.post(
        "/api/team/roles",
        json={"name": "Night watch", "description": NEW_TEXT, "permissions": ["animals.view"]},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    membership = next(m for m in payload["memberships"] if m["role_id"] == by_code(payload)["id"])
    moved = await client.post(
        f"/api/team/workers/{membership['id']}/role",
        json={"role_id": mover["id"]},
        headers=owner,
    )
    assert moved.status_code == 200, moved.text
    moved_back = await client.post(
        f"/api/team/workers/{membership['id']}/role",
        json={"role_id": by_code(payload)["id"]},
        headers=owner,
    )
    assert moved_back.status_code == 200, moved_back.text

    await _assert_still_open(client, owner, notice)


async def test_the_farm_manager_itself_cannot_read_or_answer_its_notice(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    revision = by_code(await team(client, owner))["revision"]

    assert (await client.get("/api/team", headers=manager)).status_code == 403
    refused = await keep(client, manager, notice["notice_id"])
    assert refused.status_code == 403, refused.text

    await _assert_still_open(client, owner, notice)
    assert by_code(await team(client, owner))["revision"] == revision


async def test_a_delegate_is_refused_with_the_owner_only_reason_and_nothing_moves(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    admin = await delegate(client, owner, "admin@farm.in", DELEGATE)
    revision = by_code(await team(client, owner))["revision"]

    refused = await keep(client, admin, notice["notice_id"])
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == OWNER_ONLY
    # An unknown id is refused the same way: a delegate learns nothing.
    unknown = await keep(client, admin, notice["notice_id"] + 1000)
    assert unknown.status_code == 403, unknown.text
    assert unknown.json()["detail"] == OWNER_ONLY
    assert (await team(client, admin))["role_changes"] == []

    await _assert_still_open(client, owner, notice)
    assert by_code(await team(client, owner))["revision"] == revision


async def test_dismiss_ids_at_and_beyond_the_int32_edges_get_the_same_404(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    bodies = []
    for notice_id in (-1, 0, 2**31 - 1, 2**31, 2**63 - 1):
        answer = await keep(client, owner, notice_id)
        assert answer.status_code == 404, (notice_id, answer.text)
        bodies.append(answer.content)
    assert all(body == bodies[0] for body in bodies)
    assert json.loads(bodies[0])["detail"] == NOT_FOUND_BODY["detail"]
    not_a_number = await client.post("/api/team/role-changes/abc/dismiss", headers=owner)
    assert not_a_number.status_code == 422
    await _assert_still_open(client, owner, notice)


async def test_keep_bumps_only_the_managers_revision_and_writes_one_full_event(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    before = await team(client, owner)
    role = by_code(before)
    accountant = by_code(before, "ACCOUNTANT")

    kept = await keep(client, owner, notice["notice_id"])
    assert kept.status_code == 204, kept.text
    after = await team(client, owner)
    assert after["role_changes"] == []
    assert by_code(after) == role | {"revision": role["revision"] + 1}
    assert by_code(after, "ACCOUNTANT") == accountant
    # An Accountant form opened before the Keep still saves.
    saved = await put_role(client, owner, accountant, name="Accounts")
    assert saved.status_code == 200, saved.text

    [settled] = await _settles()
    targets = settled["targets"]
    me = (await client.get("/api/auth/me", headers=owner)).json()["id"]
    assert targets == {
        "farm_id": int(owner["X-Farm-Id"]),
        "actor_id": me,
        "role_id": role["id"],
        "notice_id": notice["notice_id"],
        "kind": KIND,
        "outcome": "kept",
        "migration": REVISION,
        "revision": role["revision"] + 1,
    }
    assert await plan_and_money_statuses(client, manager) == {403}


# --------------------------------------------------------------------------
# The save normaliser (I21)
# --------------------------------------------------------------------------


async def test_the_save_normaliser_strips_padding_and_keeps_near_miss_words(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    role = by_code(await team(client, owner))

    padded = await put_role(client, owner, role, description=f"  {OLD_GOAT}\n")
    assert padded.status_code == 200, padded.text
    assert padded.json()["description"] == expected_text(role["permissions"]) == NEW_TEXT

    role = padded.json()
    for words in (OLD_GOAT.upper(), f"{OLD_GOAT} Ask Ravi first.", NEW_TEXT.rstrip(".")):
        saved = await put_role(client, owner, role, description=words)
        assert saved.status_code == 200, saved.text
        assert saved.json()["description"] == words
        role = saved.json()

    # A delegate's padded app text is normalised too (to what the role holds).
    reset = await put_role(client, owner, role, description=GIVE_BACK_TEXT)
    assert reset.json()["description"] == NEW_TEXT
    admin = await delegate(client, owner, "admin@farm.in", DELEGATE)
    role = reset.json()
    by_admin = await put_role(client, admin, role, description=f"\t{GIVE_BACK_TEXT}  ")
    assert by_admin.status_code == 200, by_admin.text
    assert by_admin.json()["description"] == NEW_TEXT


async def test_create_role_and_other_presets_store_an_app_text_verbatim(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    created = await client.post(
        "/api/team/roles",
        json={
            "name": "Supervisor",
            "description": NEW_TEXT,
            "permissions": ["animals.view", "finance.view", "simulation.view"],
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    assert created.json()["description"] == NEW_TEXT
    custom = created.json()
    resaved = await put_role(client, owner, custom, description=OLD_GOAT)
    assert resaved.status_code == 200, resaved.text
    assert resaved.json()["description"] == OLD_GOAT

    viewer = by_code(await team(client, owner), "VIEWER")
    saved = await put_role(client, owner, viewer, description=NEW_TEXT)
    assert saved.status_code == 200, saved.text
    assert saved.json()["description"] == NEW_TEXT


async def test_a_give_back_then_an_editor_save_dropping_plan_keeps_the_text_true(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    role = by_code(await team(client, owner))
    given = await put_role(
        client,
        owner,
        role,
        description=notice["give_back_description"],
        permissions=[*role["permissions"], *notice["missing_permissions"]],
    )
    assert given.status_code == 200, given.text
    assert given.json()["description"] == GIVE_BACK_TEXT
    assert (await _record(notice["notice_id"]))["notice_status"] == "given_back"

    # The editor pre-fills the give-back text; the owner unticks Plan only.
    without_plan = [c for c in given.json()["permissions"] if c != "simulation.view"]
    saved = await put_role(client, owner, given.json(), permissions=without_plan)
    assert saved.status_code == 200, saved.text
    assert saved.json()["description"] == expected_text(without_plan)
    assert "Also sees money and planning" not in saved.json()["description"]
    assert "No money" not in saved.json()["description"]
    # The notice was answered once; a later save writes no second answer.
    assert [e["targets"]["outcome"] for e in await _settles()] == ["given_back"]
    assert (await client.get("/api/finance", headers=manager)).status_code == 200
    assert (await client.get("/api/planner/plans", headers=manager)).status_code == 403


# --------------------------------------------------------------------------
# The upgrade's revision bump protects forms opened before it
# --------------------------------------------------------------------------


async def test_a_role_form_opened_before_the_upgrade_is_refused_after_it(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm = int(owner["X-Farm-Id"])
    manager = await worker(client, owner, "MANAGER", "m@farm.in")
    await sql(
        "UPDATE roles SET permissions = CAST(:p AS jsonb), description = :d "
        "WHERE farm_id = :f AND code = 'MANAGER'",
        p=json.dumps(OLD_MANAGER),
        d=OLD_DUTIES03,
        f=farm,
    )
    await sql(
        "UPDATE roles SET description = :d WHERE farm_id = :f AND code = 'ACCOUNTANT'",
        d=OLD_ACCOUNTANT,
        f=farm,
    )
    before = await team(client, owner)
    old_form = by_code(before)
    old_accountant_form = by_code(before, "ACCOUNTANT")
    assert old_form["description"] == OLD_DUTIES03

    await run_committed("upgrade")

    # The owner's editor, open across the deploy, still holds Plan and Money
    # and the old text: saving it must not silently re-grant them.
    stale = await put_role(client, owner, old_form)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == STALE
    stale_accountant = await put_role(client, owner, old_accountant_form)
    assert stale_accountant.status_code == 409, stale_accountant.text

    after = await team(client, owner)
    assert by_code(after)["permissions"] == NEW_MANAGER
    assert by_code(after)["description"] == NEW_TEXT
    assert by_code(after, "ACCOUNTANT")["description"] == NEW_ACCOUNTANT
    assert len(after["role_changes"]) == 1
    assert await _settles() == []
    assert await plan_and_money_statuses(client, manager) == {403}


async def test_a_tombstoned_managers_notice_disappears_from_the_team_page(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    notice = await _the_notice(client, owner)
    await sql(
        "UPDATE roles SET deleted_at = timezone('UTC', now()) WHERE id = :id",
        id=notice["role_id"],
    )
    assert (await team(client, owner))["role_changes"] == []
    gone = await keep(client, owner, notice["notice_id"])
    assert gone.status_code == 404
    assert gone.json()["detail"] == NOT_FOUND_BODY["detail"]
    assert (await _record(notice["notice_id"]))["notice_status"] == "open"


# --------------------------------------------------------------------------
# Module-level: the upgrade's one ledger read (I6 c, I15)
# --------------------------------------------------------------------------


def _settle_event(
    connection: Connection,
    *,
    event: str = SETTLED_EVENT,
    farm: object,
    role: object,
    migration: str = REVISION,
    outcome: str = "given_back",
) -> None:
    connection.execute(
        text(
            "INSERT INTO security_events (event, summary, targets) "
            "VALUES (:event, 'tester-injected', CAST(:targets AS jsonb))"
        ),
        {
            "event": event,
            "targets": json.dumps(
                {
                    "farm_id": farm,
                    "role_id": role,
                    "migration": migration,
                    "outcome": outcome,
                    "kind": KIND,
                }
            ),
        },
    )


async def test_only_the_owners_latest_give_back_of_this_migration_for_this_role_skips_the_trim(
    client: httpx.AsyncClient,
) -> None:
    labels = (
        "other_migration",
        "other_farm",
        "kept_after_given",
        "given_after_kept",
        "string_ids",
        "wrong_event",
        "other_role",
        "plain",
    )
    farms: dict[str, int] = {}
    owner: dict[str, str] = {}
    for index, label in enumerate(labels):
        if index == 0:
            owner = await owner_with_farm(client, farm_name=label)
            farms[label] = int(owner["X-Farm-Id"])
        else:
            farms[label] = int((await create_farm(client, owner, label))["X-Farm-Id"])

    def body(connection: Connection) -> dict[str, Any]:
        manager = {label: role_id(connection, farm, "MANAGER") for label, farm in farms.items()}
        for label in labels:
            set_role(connection, manager[label], OLD_MANAGER, description=OLD_DUTIES03)
        _settle_event(
            connection,
            farm=farms["other_migration"],
            role=manager["other_migration"],
            migration=LATER,
        )
        _settle_event(connection, farm=farms["plain"], role=manager["other_farm"])
        _settle_event(connection, farm=farms["kept_after_given"], role=manager["kept_after_given"])
        _settle_event(
            connection,
            farm=farms["kept_after_given"],
            role=manager["kept_after_given"],
            outcome="kept",
        )
        _settle_event(
            connection,
            farm=farms["given_after_kept"],
            role=manager["given_after_kept"],
            outcome="kept",
        )
        _settle_event(connection, farm=farms["given_after_kept"], role=manager["given_after_kept"])
        _settle_event(connection, farm=str(farms["string_ids"]), role=str(manager["string_ids"]))
        _settle_event(
            connection,
            event="team.role.update",
            farm=farms["wrong_event"],
            role=manager["wrong_event"],
        )
        accountant = role_id(connection, farms["other_role"], "ACCOUNTANT")
        _settle_event(connection, farm=farms["other_role"], role=accountant)
        run(connection, "upgrade")
        return {
            "roles": roles(connection),
            "records": records(connection),
            "manager": manager,
        }

    out = await _rolled_back(body)
    by_role = {r["role_id"]: r for r in out["records"]}
    for label in labels:
        role = out["manager"][label]
        _code, _name, description, permissions, _revision, _gone = out["roles"][role]
        record = by_role[role]
        if label == "given_after_kept":
            assert permissions == OLD_MANAGER, label
            assert description == GIVE_BACK_TEXT == expected_text(OLD_MANAGER), label
            assert record["notice_kind"] is None and record["removed_permissions"] == [], label
        else:
            assert permissions == NEW_MANAGER, label
            assert description == NEW_TEXT, label
            assert record["notice_kind"] == KIND and record["notice_status"] == "open", label
            assert record["removed_permissions"] == PLAN_AND_MONEY, label


async def test_a_record_of_another_migration_neither_blocks_the_trim_nor_is_deleted_on_rollback(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm = int(owner["X-Farm-Id"])

    def body(connection: Connection) -> tuple[list[dict[str, Any]], Any, Any]:
        manager = role_id(connection, farm, "MANAGER")
        set_role(connection, manager, OLD_MANAGER, description=OLD_GOAT)
        connection.execute(
            text(
                "INSERT INTO role_preset_changes (farm_id, role_id, migration, "
                "removed_permissions, previous_permissions, written_permissions, "
                "previous_description, written_description, description_changed) "
                "VALUES (:f, :r, :m, '[]'::jsonb, CAST(:p AS jsonb), CAST(:p AS jsonb), "
                ":d, :d, false)"
            ),
            {"f": farm, "r": manager, "m": LATER, "p": json.dumps(OLD_MANAGER), "d": OLD_GOAT},
        )
        run(connection, "upgrade")
        after_up = roles(connection)[manager]
        run(connection, "downgrade")
        after_down = roles(connection)[manager]
        return records(connection), after_up, after_down

    left, after_up, after_down = await _rolled_back(body)
    assert after_up[3] == NEW_MANAGER and after_up[2] == NEW_TEXT
    assert after_down[3] == OLD_MANAGER and after_down[2] == OLD_GOAT
    assert [(r["migration"], r["notice_kind"]) for r in left] == [(LATER, None)]


async def test_a_manager_tombstoned_after_the_upgrade_is_left_alone_by_the_downgrade(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm = int(owner["X-Farm-Id"])

    def body(connection: Connection) -> tuple[Any, Any, list[dict[str, Any]], str | None]:
        manager = role_id(connection, farm, "MANAGER")
        accountant = role_id(connection, farm, "ACCOUNTANT")
        set_role(connection, manager, OLD_MANAGER, description=OLD_DUTIES03)
        connection.execute(
            text("UPDATE roles SET description = :d WHERE id = :id"),
            {"d": OLD_ACCOUNTANT, "id": accountant},
        )
        run(connection, "upgrade")
        connection.execute(
            text("UPDATE roles SET deleted_at = timezone('UTC', now()) WHERE id = :id"),
            {"id": manager},
        )
        before_down = roles(connection)[manager]
        events_before = len(events(connection))
        run(connection, "downgrade")
        after_down = roles(connection)
        assert len(events(connection)) == events_before
        return before_down, after_down[manager], records(connection), after_down[accountant][2]

    before_down, after_down, left, accountant_text = await _rolled_back(body)
    assert after_down == before_down
    assert accountant_text == OLD_ACCOUNTANT
    assert after_down[3] == NEW_MANAGER
    assert left == []


async def test_an_old_bundle_manager_with_padded_text_is_trimmed_and_its_text_kept_byte_for_byte(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm = int(owner["X-Farm-Id"])
    padded = f"{OLD_DUTIES03} "

    def body(connection: Connection) -> tuple[Any, Any, list[dict[str, Any]]]:
        manager = role_id(connection, farm, "MANAGER")
        set_role(connection, manager, OLD_MANAGER, description=padded)
        run(connection, "upgrade")
        up = roles(connection)[manager]
        found = records(connection)
        run(connection, "downgrade")
        return up, roles(connection)[manager], found

    up, down, found = await _rolled_back(body)
    assert up[3] == NEW_MANAGER and up[2] == padded
    [record] = [r for r in found if r["notice_kind"] is not None]
    assert record["description_changed"] is False
    assert record["previous_description"] == record["written_description"] == padded
    assert down[3] == OLD_MANAGER and down[2] == padded


# --------------------------------------------------------------------------
# The frontend's Farm Manager fixture mirrors the preset
# --------------------------------------------------------------------------


def test_the_frontend_farm_manager_fixture_mirrors_the_seeded_preset() -> None:
    import re
    from pathlib import Path

    from app.permissions import MANAGER_GIVE_BACK_PERMISSIONS, ROLE_PRESETS

    fixture = (
        Path(__file__).parents[2]
        / "frontend"
        / "src"
        / "test"
        / "fixtures"
        / "farm-manager-preset.ts"
    ).read_text(encoding="utf-8")

    def array(name: str) -> list[str]:
        found = re.search(rf"export const {name}[^=]*=\s*\[(.*?)\];", fixture, re.S)
        assert found is not None, name
        return re.findall(r'"([^"]+)"', found.group(1))

    preset = next(p for p in ROLE_PRESETS if p["code"] == "MANAGER")["permissions"]
    assert array("FARM_MANAGER_PRESET") == list(preset)
    assert array("PLAN_AND_MONEY") == list(MANAGER_GIVE_BACK_PERMISSIONS)
