"""The owner's Plan and Money notice on the Team page (ui-bug-01, N1-N18).

After data revision b5d7f9a1c3e6 trims a Farm Manager role, GET /api/team
gives the farm owner (and nobody else) one notice per trimmed role, read from
role_preset_changes, never from the security_events ledger. Only the farm
owner answers it, once: Keep as is (POST
/api/team/role-changes/{notice_id}/dismiss, which also makes older role forms
stale), Give back (an ordinary PUT /api/team/roles/{role_id}) or the owner's
own save of the role. A delegated team admin's save never answers it, and a
save of the Farm Manager role with one of the app's own texts stores the text
that is true of the saved permissions.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import event, text

from app.db import get_engine
from tests.conftest import OWNER_PW, create_farm, login, owner_with_farm
from tests.role_change_helpers import (
    COMPOSED,
    GIVE_BACK_TEXT,
    KIND,
    MILK_ERA_NOW,
    NEW_ACCOUNTANT,
    NEW_MANAGER,
    NEW_TEXT,
    OLD_ACCOUNTANT,
    OLD_DUTIES03,
    OLD_GOAT,
    OLD_MANAGER,
    OLD_MILK,
    PLAN_AND_MONEY,
    SETTLED_EVENT,
    WORKER_PW,
    by_code,
    delegate,
    events,
    give_back,
    keep,
    migrate,
    plan_and_money_statuses,
    put_role,
    read,
    records,
    sql,
    team,
    worker,
)
from tests.test_role_preset_descriptions import untrue

NOT_FOUND = "Role-change notice not found."
SETTLED = "This role-change notice was already answered or no longer applies."
OWNER_ONLY = "Only the farm owner can answer role-change notices."
STALE = "This role changed since you opened it; refresh before saving."
DELEGATE = [*NEW_MANAGER, "team.manage"]


async def _old_farm(
    client: httpx.AsyncClient,
    email: str = "owner@farm.in",
    permissions: list[str] | None = None,
    description: str | None = OLD_DUTIES03,
) -> tuple[dict[str, str], dict[str, str]]:
    """An owner whose farm's Farm Manager the data revision trimmed, and that Manager."""
    owner = await owner_with_farm(client, email=email, farm_name=f"{email} farm")
    manager = await worker(client, owner, "MANAGER", f"m-{email}")
    await migrate({int(owner["X-Farm-Id"]): (permissions or OLD_MANAGER, description)})
    return owner, manager


async def _notice(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, Any]:
    notices: list[dict[str, Any]] = (await team(client, owner))["role_changes"]
    [notice] = notices
    return notice


async def _record(notice_id: int) -> dict[str, Any]:
    found: list[dict[str, Any]] = await read(records)
    [record] = [r for r in found if r["id"] == notice_id]
    return record


async def _settle_events() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = await read(lambda c: events(c, SETTLED_EVENT))
    return found


async def _role_updates() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = await read(lambda c: events(c, "team.role.update"))
    return found


def _as(headers: dict[str, str], owner: dict[str, str]) -> dict[str, str]:
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


# --------------------------------------------------------------------------
# N1: what the owner sees
# --------------------------------------------------------------------------


async def test_n1_the_owner_sees_one_notice_per_trimmed_manager(client: httpx.AsyncClient) -> None:
    owner, _manager = await _old_farm(client)
    payload = await team(client, owner)
    role = by_code(payload)
    [record] = [r for r in await read(records) if r["notice_kind"] is not None]
    assert payload["role_changes"] == [
        {
            "notice_id": record["id"],
            "role_id": role["id"],
            "kind": KIND,
            "removed_permissions": PLAN_AND_MONEY,
            "missing_permissions": PLAN_AND_MONEY,
            "give_back_description": GIVE_BACK_TEXT,
        }
    ]
    assert role["description"] == NEW_TEXT
    fresh = await create_farm(client, owner, "New farm")
    payload = await team(client, fresh)
    assert payload["role_changes"] == []
    assert by_code(payload)["description"] == NEW_TEXT
    assert by_code(payload)["permissions"] == NEW_MANAGER
    assert by_code(payload, "ACCOUNTANT")["description"] == NEW_ACCOUNTANT


# --------------------------------------------------------------------------
# N2-N4: a delegated team admin never answers; the owner's save does
# --------------------------------------------------------------------------


async def test_n2_a_delegated_team_manager_cannot_answer_or_hand_plan_or_money_back(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client)
    admin = await delegate(client, owner, "admin@farm.in", DELEGATE)
    notice = await _notice(client, owner)
    assert (await team(client, admin))["role_changes"] == []
    refused = await keep(client, admin, notice["notice_id"])
    assert refused.status_code == 403
    assert refused.json()["detail"] == OWNER_ONLY
    role = by_code(await team(client, admin))
    saved = await put_role(
        client,
        admin,
        role,
        description=GIVE_BACK_TEXT,
        permissions=[*role["permissions"], *PLAN_AND_MONEY],
    )
    assert saved.status_code == 200, saved.text
    assert not set(PLAN_AND_MONEY) & set(saved.json()["permissions"])
    assert saved.json()["description"] == NEW_TEXT
    assert (await _record(notice["notice_id"]))["notice_status"] == "open"
    assert await _settle_events() == []
    assert await plan_and_money_statuses(client, manager) == {403}
    assert (await _notice(client, owner))["notice_id"] == notice["notice_id"]


async def test_r5_a_delegated_team_managers_edit_leaves_the_owners_notice_open(
    client: httpx.AsyncClient,
) -> None:
    """N3 (round 5's blocking finding)."""
    owner, _manager = await _old_farm(client)
    admin = await delegate(client, owner, "admin@farm.in", DELEGATE)
    notice = await _notice(client, owner)
    role = by_code(await team(client, admin))
    assert (await put_role(client, admin, role, name="Supervisor")).status_code == 200
    again = await _notice(client, owner)
    assert again["notice_id"] == notice["notice_id"]
    assert (await _record(notice["notice_id"]))["notice_status"] == "open"
    assert await _settle_events() == []


async def test_n4_the_owners_own_edit_answers_the_notice_once(client: httpx.AsyncClient) -> None:
    owner, _manager = await _old_farm(client)
    notice = await _notice(client, owner)
    role = by_code(await team(client, owner))
    renamed = await put_role(client, owner, role, name="Head herdsman")
    assert renamed.status_code == 200
    assert (await team(client, owner))["role_changes"] == []
    record = await _record(notice["notice_id"])
    assert record["notice_status"] == "owner_edited" and record["settled_at"] is not None
    [settled] = await _settle_events()
    owner_id = (await client.get("/api/auth/me", headers=owner)).json()["id"]
    assert settled["targets"] == {
        "farm_id": int(owner["X-Farm-Id"]),
        "actor_id": owner_id,
        "role_id": role["id"],
        "notice_id": notice["notice_id"],
        "kind": KIND,
        "outcome": "owner_edited",
        "migration": "b5d7f9a1c3e6",
        "revision": renamed.json()["revision"],
    }
    assert len(await _role_updates()) == 1


# --------------------------------------------------------------------------
# N5-N8: Give back, Keep as is, and their refusals
# --------------------------------------------------------------------------


async def test_n5_give_back_built_like_the_team_page_restores_plan_and_money(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client)
    notice = await _notice(client, owner)
    assert await plan_and_money_statuses(client, manager) == {403}
    given = await give_back(client, owner)
    assert given.status_code == 200, given.text
    assert set(given.json()["permissions"]) == set(OLD_MANAGER)
    assert given.json()["description"] == GIVE_BACK_TEXT
    assert (await _record(notice["notice_id"]))["notice_status"] == "given_back"
    [settled] = await _settle_events()
    assert settled["targets"]["outcome"] == "given_back"
    assert await plan_and_money_statuses(client, manager) == {200}
    ops = await client.post("/api/ops-sim/run", headers=manager, json={})
    assert ops.status_code != 403, ops.text
    assert (await team(client, owner))["role_changes"] == []


async def test_n5_give_back_on_a_milk_era_manager_drops_the_retired_codes(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client, "milk@farm.in", MILK_ERA_NOW, OLD_MILK)
    given = await give_back(client, owner)
    assert given.status_code == 200, given.text
    [stored] = await sql(
        "SELECT permissions::text FROM roles WHERE farm_id = :farm AND code = 'MANAGER'",
        farm=int(owner["X-Farm-Id"]),
    )
    assert set(json.loads(stored[0])) == set(OLD_MANAGER)
    assert await plan_and_money_statuses(client, manager) == {200}


async def test_n6_keep_as_is_twice_and_concurrently_settles_once(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _old_farm(client, "seq@farm.in")
    notice = await _notice(client, owner)
    before = by_code(await team(client, owner))
    for _ in range(2):
        assert (await keep(client, owner, notice["notice_id"])).status_code == 204
    after = by_code(await team(client, owner))
    assert after["revision"] == before["revision"] + 1
    assert (after["permissions"], after["description"]) == (
        before["permissions"],
        before["description"],
    )
    assert (await _record(notice["notice_id"]))["notice_status"] == "kept"
    [settled] = await _settle_events()
    assert settled["targets"]["outcome"] == "kept"
    assert settled["targets"]["revision"] == after["revision"]
    assert await plan_and_money_statuses(client, manager) == {403}

    other, _other_manager = await _old_farm(client, "conc@farm.in")
    concurrent = await _notice(client, other)
    start = by_code(await team(client, other))["revision"]
    answers = await asyncio.gather(
        keep(client, other, concurrent["notice_id"]),
        keep(client, other, concurrent["notice_id"]),
    )
    assert [answer.status_code for answer in answers] == [204, 204]
    assert by_code(await team(client, other))["revision"] == start + 1
    assert len(await _settle_events()) == 2


async def test_n7_a_stale_keep_after_give_back_is_refused(client: httpx.AsyncClient) -> None:
    owner, manager = await _old_farm(client)
    notice = await _notice(client, owner)
    assert (await give_back(client, owner)).status_code == 200
    stale = await keep(client, owner, notice["notice_id"])
    assert stale.status_code == 409
    assert stale.json()["detail"] == SETTLED
    assert stale.json()["code"] == "LIFECYCLE_CONFLICT"
    assert len(await _settle_events()) == 1
    assert (await _record(notice["notice_id"]))["notice_status"] == "given_back"
    assert await plan_and_money_statuses(client, manager) == {200}


async def test_n8_every_unknown_notice_is_the_same_404(client: httpx.AsyncClient) -> None:
    owner, _manager = await _old_farm(client)
    other, _other_manager = await _old_farm(client, "other@farm.in")
    own = await _notice(client, owner)
    foreign = await _notice(client, other)
    farm_id = int(owner["X-Farm-Id"])
    await sql(
        "UPDATE roles SET description = :old WHERE farm_id = :farm AND code = 'ACCOUNTANT'",
        old=OLD_ACCOUNTANT,
        farm=farm_id,
    )
    await migrate({})
    [text_only] = [
        r["id"] for r in await read(records) if r["farm_id"] == farm_id and r["notice_kind"] is None
    ]
    answers = [
        await keep(client, owner, notice_id)
        for notice_id in (987654, foreign["notice_id"], text_only, 2**31, 2**63)
    ]
    zero = await keep(client, owner, 0)
    await sql(
        "UPDATE roles SET deleted_at = timezone('UTC', now()) WHERE id = :id", id=own["role_id"]
    )
    answers.append(await keep(client, owner, own["notice_id"]))
    for answer in [*answers, zero]:
        assert answer.status_code == 404, answer.text
        assert answer.content == answers[0].content
    assert answers[0].json()["detail"] == NOT_FOUND
    assert await _settle_events() == []


# --------------------------------------------------------------------------
# N9: partial and full re-grants by delegates
# --------------------------------------------------------------------------


async def test_n9_a_partial_regrant_keeps_the_notice_for_what_is_still_missing(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    money_admin = await delegate(client, owner, "money@farm.in", [*DELEGATE, "finance.view"])
    notice = await _notice(client, owner)
    role = by_code(await team(client, money_admin))
    added = await put_role(
        client, money_admin, role, permissions=[*role["permissions"], "finance.view"]
    )
    assert added.status_code == 200
    assert added.json()["description"] == COMPOSED["neutral"]
    partial = await _notice(client, owner)
    assert partial["notice_id"] == notice["notice_id"]
    assert partial["missing_permissions"] == ["simulation.view"]
    assert partial["give_back_description"] == GIVE_BACK_TEXT
    assert await _settle_events() == []
    assert (await keep(client, owner, notice["notice_id"])).status_code == 204
    assert (await _record(notice["notice_id"]))["notice_status"] == "kept"
    assert "finance.view" in by_code(await team(client, owner))["permissions"]

    other, _other_manager = await _old_farm(client, "full@farm.in")
    full_admin = await delegate(client, other, "full@farm.in.admin", [*DELEGATE, *PLAN_AND_MONEY])
    full = await _notice(client, other)
    role = by_code(await team(client, full_admin))
    restored = await put_role(
        client, full_admin, role, permissions=[*role["permissions"], *PLAN_AND_MONEY]
    )
    assert restored.status_code == 200
    assert (await team(client, other))["role_changes"] == []
    stale = await keep(client, other, full["notice_id"])
    assert stale.status_code == 409 and stale.json()["detail"] == SETTLED
    assert stale.json()["code"] == "LIFECYCLE_CONFLICT"
    assert (await _record(full["notice_id"]))["notice_status"] == "open"
    removed = await put_role(
        client,
        full_admin,
        restored.json(),
        permissions=[c for c in restored.json()["permissions"] if c not in PLAN_AND_MONEY],
    )
    assert removed.status_code == 200
    assert (await _notice(client, other))["notice_id"] == full["notice_id"]
    assert len(await _settle_events()) == 1


# --------------------------------------------------------------------------
# N10: no ledger reads, and foreign events change nothing
# --------------------------------------------------------------------------


@contextmanager
def _statements() -> Iterator[list[str]]:
    captured: list[str] = []

    def capture(*args: Any) -> None:
        captured.append(str(args[2]))

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def _reads_ledger(statements: list[str]) -> list[str]:
    return [
        s
        for s in statements
        if "security_events" in s.lower() and not s.lstrip().upper().startswith("INSERT")
    ]


async def _inject(event_name: str, targets: dict[str, Any]) -> None:
    await sql(
        "INSERT INTO security_events (event, summary, targets) "
        "VALUES (:event, 'injected', CAST(:targets AS jsonb))",
        event=event_name,
        targets=json.dumps(targets),
    )


async def test_n10_the_notice_reads_no_ledger_and_ignores_foreign_events(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    payload = await team(client, owner)
    notices = payload["role_changes"]
    role = by_code(payload)
    ledger = len(await read(events))
    state = await read(records)
    with _statements() as statements:
        assert (await team(client, owner))["role_changes"] == notices
    assert _reads_ledger(statements) == []
    assert any("role_preset_changes" in s for s in statements)
    assert len(await read(events)) == ledger
    assert await read(records) == state

    mover = by_code(payload, "MOVER")
    for name, targets in (
        (
            "team.role.preset_migrated",
            {
                "farm_id": farm_id,
                "role_id": mover["id"],
                "migration": "d7f9b1c3e5a8",
                "direction": "upgrade",
                "removed_permissions": [],
                "granted_permissions": [],
            },
        ),
        ("team.role.update", {"farm_id": farm_id, "role_id": role["id"], "revision": 99}),
        (
            "team.role.preset_migrated",
            {
                "farm_id": farm_id,
                "role_id": role["id"],
                "migration": "f0e1d2c3b4a5",
                "direction": "upgrade",
                "removed_permissions": ["finance.view", "breeding.export"],
            },
        ),
        (
            "team.role.preset_migrated",
            {
                "farm_id": farm_id,
                "role_id": role["id"],
                "migration": "f0e1d2c3b4a5",
                "direction": "upgrade",
                "removed_permissions": [],
            },
        ),
        (
            SETTLED_EVENT,
            {
                "farm_id": farm_id,
                "role_id": role["id"],
                "migration": "f0e1d2c3b4a5",
                "outcome": "kept",
                "notice_id": notices[0]["notice_id"],
            },
        ),
    ):
        await _inject(name, targets)
        assert (await team(client, owner))["role_changes"] == notices, name
    await sql("TRUNCATE security_events")
    assert (await team(client, owner))["role_changes"] == notices

    with _statements() as statements:
        assert (await keep(client, owner, notices[0]["notice_id"])).status_code == 204
    assert _reads_ledger(statements) == []

    other, _other_manager = await _old_farm(client, "put@farm.in")
    role = by_code(await team(client, other))
    with _statements() as statements:
        assert (await put_role(client, other, role, name="Head herdsman")).status_code == 200
    assert _reads_ledger(statements) == []


# --------------------------------------------------------------------------
# N11 and N12: farms and owners
# --------------------------------------------------------------------------


async def test_n11_one_owner_with_two_farms_answers_each_under_its_own_farm(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, farm_name="A farm")
    second = await create_farm(client, owner, "B farm")
    await migrate(
        {
            int(owner["X-Farm-Id"]): (OLD_MANAGER, OLD_DUTIES03),
            int(second["X-Farm-Id"]): (OLD_MANAGER, OLD_GOAT),
        }
    )
    first_notice = await _notice(client, owner)
    second_notice = await _notice(client, second)
    assert first_notice["notice_id"] != second_notice["notice_id"]
    assert first_notice["role_id"] == by_code(await team(client, owner))["id"]
    wrong = await keep(client, second, first_notice["notice_id"])
    assert wrong.status_code == 404
    assert (await keep(client, owner, first_notice["notice_id"])).status_code == 204
    assert (await team(client, owner))["role_changes"] == []
    assert (await _notice(client, second))["notice_id"] == second_notice["notice_id"]


async def test_n12_after_an_ownership_transfer_only_the_new_owner_answers(
    client: httpx.AsyncClient,
) -> None:
    owner, _manager = await _old_farm(client)
    admin = await delegate(client, owner, "admin@farm.in", DELEGATE)
    notice = await _notice(client, owner)
    role = by_code(await team(client, admin))
    assert (await put_role(client, admin, role, name="Supervisor")).status_code == 200
    membership = next(
        m for m in (await team(client, owner))["memberships"] if m["email"] == "admin@farm.in"
    )
    moved = await client.post(
        f"/api/auth/farms/{owner['X-Farm-Id']}/transfer-ownership",
        json={"membership_id": membership["id"], "current_password": OWNER_PW},
        headers=owner,
    )
    assert moved.status_code == 200, moved.text
    # The transfer revokes the successor's sessions; they sign in again.
    admin = await login(client, "admin@farm.in", f"{WORKER_PW}!r1") | {
        "X-Farm-Id": owner["X-Farm-Id"]
    }
    assert (await _notice(client, admin))["notice_id"] == notice["notice_id"]
    former = await keep(client, owner, notice["notice_id"])
    assert former.status_code >= 400
    assert (await keep(client, admin, notice["notice_id"])).status_code == 204
    [settled] = await _settle_events()
    new_owner = (await client.get("/api/auth/me", headers=admin)).json()["id"]
    assert settled["targets"]["actor_id"] == new_owner


# --------------------------------------------------------------------------
# N13: Give back and Keep as is in a race
# --------------------------------------------------------------------------


async def test_n13_give_back_and_keep_in_a_race_settle_exactly_once(
    client: httpx.AsyncClient,
) -> None:
    heads: list[dict[str, str]] = []
    for group in range(2):
        owner = await owner_with_farm(client, email=f"race{group}@farm.in", farm_name="race 0")
        heads.append(owner)
        for index in range(1, 10):
            heads.append(await create_farm(client, owner, f"race {index}"))
    heads = heads[:20]
    await migrate({int(h["X-Farm-Id"]): (OLD_MANAGER, OLD_DUTIES03) for h in heads})
    for headers in heads:
        payload = await team(client, headers)
        [notice] = payload["role_changes"]
        role = by_code(payload)
        body = {
            "name": role["name"],
            "description": notice["give_back_description"],
            "permissions": list(
                dict.fromkeys([*role["permissions"], *notice["missing_permissions"]])
            ),
            "expected_revision": role["revision"],
        }
        settled_before = len(await _settle_events())
        put, dismissed = await asyncio.gather(
            client.put(f"/api/team/roles/{role['id']}", json=body, headers=headers),
            keep(client, headers, notice["notice_id"]),
        )
        assert len(await _settle_events()) == settled_before + 1
        status = (await _record(notice["notice_id"]))["notice_status"]
        held = set(by_code(await team(client, headers))["permissions"])
        if status == "kept":
            assert dismissed.status_code == 204
            assert put.status_code == 409 and put.json()["code"] == "STALE_STATE_CONFLICT"
            assert not held & set(PLAN_AND_MONEY)
        else:
            assert status == "given_back"
            assert put.status_code == 200
            assert dismissed.status_code == 409
            assert dismissed.json()["code"] == "LIFECYCLE_CONFLICT"
            assert set(PLAN_AND_MONEY) <= held


# --------------------------------------------------------------------------
# N14: the text a Give back saves
# --------------------------------------------------------------------------


async def test_n14_give_back_saves_a_true_text_or_the_owners_words(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, farm_name="new")
    heads = {"new": owner}
    for label in ("words", "null", "no_view_all", "legacy"):
        heads[label] = await create_farm(client, owner, label)
    farms = {label: int(h["X-Farm-Id"]) for label, h in heads.items()}
    await migrate(
        {
            farms["new"]: (OLD_MANAGER, OLD_DUTIES03),
            farms["words"]: (OLD_MANAGER, "Our supervisor"),
            farms["null"]: (OLD_MANAGER, None),
            farms["no_view_all"]: (OLD_MANAGER, OLD_DUTIES03),
            farms["legacy"]: (OLD_MANAGER, OLD_DUTIES03),
        }
    )
    await sql(
        "UPDATE roles SET permissions = permissions - 'tasks.view_all', description = :text "
        "WHERE farm_id = :farm AND code = 'MANAGER'",
        text=COMPOSED["new_no_team_duties"],
        farm=farms["no_view_all"],
    )
    await sql(
        "UPDATE roles SET description = :text WHERE farm_id = :farm AND code = 'MANAGER'",
        text=OLD_GOAT,
        farm=farms["legacy"],
    )
    expected = {
        "new": GIVE_BACK_TEXT,
        "words": "Our supervisor",
        "null": None,
        "no_view_all": COMPOSED["give_back_no_team_duties"],
        "legacy": GIVE_BACK_TEXT,
    }
    for label, description in expected.items():
        notice = await _notice(client, heads[label])
        assert notice["give_back_description"] == description, label
        given = await give_back(client, heads[label], notice)
        assert given.status_code == 200, (label, given.text)
        assert given.json()["description"] == description, label
        assert untrue(given.json()["description"], given.json()["permissions"]) == [], label


def test_n15_the_dismiss_refusals_are_mapped_byte_exact_on_the_frontend() -> None:
    from app.api import team as team_api

    assert team_api.ROLE_CHANGE_NOTICE_NOT_FOUND == NOT_FOUND
    assert team_api.ROLE_CHANGE_NOTICE_SETTLED == SETTLED
    assert team_api.ROLE_CHANGE_OWNER_ONLY_REASON == OWNER_ONLY
    phrases = (
        Path(__file__).parents[2] / "frontend" / "src" / "lib" / "server-error-phrases.ts"
    ).read_text()
    for detail in (NOT_FOUND, SETTLED, OWNER_ONLY):
        assert f'"{detail}"' in phrases, detail


async def test_r4_every_role_card_of_an_upgraded_old_farm_tells_the_truth(
    client: httpx.AsyncClient,
) -> None:
    """N16."""
    owner = await owner_with_farm(client, farm_name="old")
    heads = {"old": owner}
    for label in ("extended", "plan_only", "milk", "admin"):
        heads[label] = await create_farm(client, owner, label)
    farms = {label: int(h["X-Farm-Id"]) for label, h in heads.items()}
    for farm_id in farms.values():
        await sql(
            "UPDATE roles SET description = :old WHERE farm_id = :farm AND code = 'ACCOUNTANT'",
            old=OLD_ACCOUNTANT,
            farm=farm_id,
        )
    await migrate(
        {
            farms["old"]: (OLD_MANAGER, OLD_DUTIES03),
            farms["extended"]: ([*OLD_MANAGER, "finance.manage"], OLD_GOAT),
            farms["plan_only"]: ([c for c in OLD_MANAGER if c != "simulation.view"], OLD_GOAT),
            farms["milk"]: (MILK_ERA_NOW, OLD_MILK),
            farms["admin"]: ([*OLD_MANAGER, "team.manage"], OLD_DUTIES03),
        }
    )
    for label, headers in heads.items():
        for role in (await team(client, headers))["roles"]:
            assert untrue(role["description"], role["permissions"]) == [], (label, role)


# --------------------------------------------------------------------------
# N17 and N18: stale forms and the save rule
# --------------------------------------------------------------------------


async def test_n17_keep_makes_every_older_role_form_stale(client: httpx.AsyncClient) -> None:
    owner, manager = await _old_farm(client)
    stale_tab = await team(client, owner)
    [notice] = stale_tab["role_changes"]
    assert (await keep(client, owner, notice["notice_id"])).status_code == 204
    updates = len(await _role_updates())
    late_give_back = await client.put(
        f"/api/team/roles/{notice['role_id']}",
        json={
            "name": by_code(stale_tab)["name"],
            "description": notice["give_back_description"],
            "permissions": [*by_code(stale_tab)["permissions"], *PLAN_AND_MONEY],
            "expected_revision": by_code(stale_tab)["revision"],
        },
        headers=owner,
    )
    editor = await put_role(client, owner, by_code(stale_tab), name="Supervisor")
    for answer in (late_give_back, editor):
        assert answer.status_code == 409
        assert answer.json()["detail"] == STALE
        assert answer.json()["code"] == "STALE_STATE_CONFLICT"
    assert (await _record(notice["notice_id"]))["notice_status"] == "kept"
    assert await plan_and_money_statuses(client, manager) == {403}
    assert len(await _settle_events()) == 1
    assert len(await _role_updates()) == updates


async def test_n18_a_save_with_an_app_text_stores_the_true_one(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, farm_name="kept")
    heads = {"kept": owner}
    for label in ("delegate", "partial", "owner"):
        heads[label] = await create_farm(client, owner, label)
    await migrate({int(h["X-Farm-Id"]): (OLD_MANAGER, OLD_DUTIES03) for h in heads.values()})

    # (a) Keep, then the owner re-grants both from a fresh editor form.
    notice = await _notice(client, heads["kept"])
    assert (await keep(client, heads["kept"], notice["notice_id"])).status_code == 204
    role = by_code(await team(client, heads["kept"]))
    saved = await put_role(
        client, heads["kept"], role, permissions=[*role["permissions"], *PLAN_AND_MONEY]
    )
    assert saved.status_code == 200
    assert saved.json()["description"] == GIVE_BACK_TEXT
    assert (await _record(notice["notice_id"]))["notice_status"] == "kept"
    results = [saved.json()]

    # (b) A delegate's PUT with the Give-back text and no Plan or Money.
    admin = await delegate(client, heads["delegate"], "admin@farm.in", DELEGATE)
    role = by_code(await team(client, admin))
    saved = await put_role(client, admin, role, description=GIVE_BACK_TEXT)
    assert saved.status_code == 200 and saved.json()["description"] == NEW_TEXT
    results.append(saved.json())

    # (c) The owner re-grants Money only while the notice is open.
    notice = await _notice(client, heads["partial"])
    role = by_code(await team(client, heads["partial"]))
    saved = await put_role(
        client, heads["partial"], role, permissions=[*role["permissions"], "finance.view"]
    )
    assert saved.status_code == 200 and saved.json()["description"] == COMPOSED["neutral"]
    assert (await _record(notice["notice_id"]))["notice_status"] == "owner_edited"
    results.append(saved.json())

    # (d), (e) and (h): the owner's words, no text, and a legacy text.
    owner_farm = heads["owner"]
    role = by_code(await team(client, owner_farm))
    saved = await put_role(
        client,
        owner_farm,
        role,
        description="Runs the sheds for me",
        permissions=[*role["permissions"], *PLAN_AND_MONEY],
    )
    assert saved.json()["description"] == "Runs the sheds for me"
    saved = await put_role(client, owner_farm, saved.json(), description="   ")
    assert saved.json()["description"] is None
    saved = await put_role(client, owner_farm, saved.json(), description=OLD_DUTIES03)
    assert saved.json()["description"] == GIVE_BACK_TEXT
    results.append(saved.json())
    for result in results:
        assert untrue(result["description"], result["permissions"]) == [], result

    # (f) the Accountant and (g) a custom role keep the text they are given.
    accountant = by_code(await team(client, owner_farm), "ACCOUNTANT")
    saved = await put_role(
        client,
        owner_farm,
        accountant,
        description=NEW_ACCOUNTANT,
        permissions=[c for c in accountant["permissions"] if c != "finance.manage"],
    )
    assert saved.json()["description"] == NEW_ACCOUNTANT
    created = await client.post(
        "/api/team/roles",
        json={"name": "Helper", "description": NEW_TEXT, "permissions": ["animals.view"]},
        headers=owner_farm,
    )
    assert created.json()["description"] == NEW_TEXT
    saved = await put_role(client, owner_farm, created.json(), description=NEW_TEXT)
    assert saved.json()["description"] == NEW_TEXT


async def test_n_the_record_table_is_farm_scoped_and_goes_with_its_role(
    client: httpx.AsyncClient,
) -> None:
    """The tenant FK: a record cannot name another farm's role, and a role's
    records go when the role row is deleted."""
    owner, _manager = await _old_farm(client)
    other = await owner_with_farm(client, email="b@farm.in", farm_name="B")
    notice = await _notice(client, owner)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            savepoint = await connection.begin_nested()
            try:
                await connection.execute(
                    text(
                        "INSERT INTO role_preset_changes (farm_id, role_id, migration, "
                        "removed_permissions, previous_permissions, written_permissions, "
                        "description_changed) VALUES (:farm, :role, 'x', '[]', '[]', '[]', false)"
                    ),
                    {"farm": int(other["X-Farm-Id"]), "role": notice["role_id"]},
                )
                raise AssertionError("a record naming another farm's role was stored")
            except Exception as error:
                assert "fk_role_preset_changes_role" in str(error)
                await savepoint.rollback()
            await connection.execute(
                text("DELETE FROM farm_memberships WHERE role_id = :id"), {"id": notice["role_id"]}
            )
            await connection.execute(
                text("UPDATE tasks SET assigned_role_id = NULL WHERE assigned_role_id = :id"),
                {"id": notice["role_id"]},
            )
            await connection.execute(
                text("DELETE FROM roles WHERE id = :id"), {"id": notice["role_id"]}
            )
            left = await connection.execute(
                text("SELECT count(*) FROM role_preset_changes WHERE role_id = :id"),
                {"id": notice["role_id"]},
            )
            assert left.scalar_one() == 0
        finally:
            await transaction.rollback()
