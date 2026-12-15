"""Data revision b5d7f9a1c3e6 and schema revision a4c6e8f0b2d5 (ui-bug-01, M1-M20 and DOC1).

app/permissions.py no longer seeds Plan (simulation.view) or Money
(finance.view) on the MANAGER preset, and the Farm Manager and Accountant
texts were rewritten (UI decisions 2 and 3). seed_default_roles never
rewrites a stored preset, so b5d7f9a1c3e6 brings existing farms in line and
records every change it makes in role_preset_changes (a4c6e8f0b2d5):

- a live Farm Manager whose effective set (stored minus the retired milk.*
  codes) is the 26-code bundle every unedited era reaches is trimmed in
  place, gets the true text, a record with an open notice and an event;
- a customised Manager keeps its permissions; only an app-written text
  becomes the one that is true of what it holds; the owner's words stay;
- the downgrade inverts only its own records, and gives Plan and Money back
  only where the owner never answered the notice; it reads no ledger;
- a redeploy honours only the owner's Give back.

The module-level tests run the revision's functions inside one connection
transaction that is rolled back; the API tests commit, and the suite's
per-test TRUNCATE cleans up.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Callable
from typing import Any, TypeVar, get_args

import httpx
import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.db import get_engine
from app.permissions import ALL_PERMISSIONS, ROLE_PRESETS
from tests.conftest import BACKEND_DIR, create_farm, owner_with_farm
from tests.role_change_helpers import (
    COMPOSED,
    EVENT,
    GIVE_BACK_TEXT,
    GOAT_ERA_NOW,
    GOAT_ERA_SEEDED,
    KIND,
    MIGRATION_FILE,
    MILK_ERA_NOW,
    NEW_ACCOUNTANT,
    NEW_MANAGER,
    NEW_TEXT,
    OLD_ACCOUNTANT,
    OLD_DUTIES03,
    OLD_GOAT,
    OLD_MANAGER,
    OLD_MILK,
    PARENT,
    PLAN_AND_MONEY,
    RETIRED,
    REVISION,
    SCHEMA_FILE,
    SCHEMA_REVISION,
    SETTLED_EVENT,
    UI_BUG_03_ERA_NOW,
    RoleRow,
    by_code,
    custom_role,
    delegate,
    effective,
    events,
    give_back,
    keep,
    load,
    migrate,
    plan_and_money_statuses,
    put_role,
    read,
    records,
    role_id,
    roles,
    run,
    run_committed,
    run_file,
    set_role,
    sql,
    team,
    worker,
)
from tests.test_role_preset_descriptions import _seeded_text, untrue

T = TypeVar("T")
MIGRATION_LOGGER = "alembic.runtime.migration"
OLD_MOVER = "Moves animals between buckets; completes bucket-move duties."
OLD_VET = "Examines animals, records health events, ultrasounds, vaccinations and kiddings."
NO_RECORD_WARNING = (
    "has no b5d7f9a1c3e6 record and is at the new bundle (seeded by this release, or "
    "trimmed by hand before it); left as is"
)
LATER = "f0e1d2c3b4a5"


async def _rolled_back[T](body: Callable[[Connection], T]) -> T:
    """Run ``body`` inside one connection transaction, then roll it back."""
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            return await connection.run_sync(body)
        finally:
            await transaction.rollback()


async def _farms(client: httpx.AsyncClient, *labels: str) -> dict[str, int]:
    """One farm per label; a new owner every ten farms (the per-owner limit)."""
    farms: dict[str, int] = {}
    owner: dict[str, str] = {}
    for index, label in enumerate(labels):
        if index % 10 == 0:
            owner = await owner_with_farm(
                client, email=f"owner{index}@farm.in", farm_name=f"{label} farm"
            )
            farms[label] = int(owner["X-Farm-Id"])
        else:
            farms[label] = int((await create_farm(client, owner, f"{label} farm"))["X-Farm-Id"])
    return farms


def _trimmed(stored: list[str]) -> list[str]:
    return [code for code in stored if code not in PLAN_AND_MONEY]


def _record_of(connection: Connection, role: int) -> dict[str, Any] | None:
    found = [record for record in records(connection) if record["role_id"] == role]
    assert len(found) <= 1
    return found[0] if found else None


def _messages(caplog: pytest.LogCaptureFixture, level: int | None = None) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == MIGRATION_LOGGER and (level is None or record.levelno == level)
    ]


def _lines_for(caplog: pytest.LogCaptureFixture, role: int) -> list[str]:
    return [message for message in _messages(caplog) if f" role {role} " in message]


# --------------------------------------------------------------------------
# M1: chain and frozen-equals-live parity
# --------------------------------------------------------------------------


def test_m1_the_revisions_chain_on_the_head_and_freeze_what_the_app_writes() -> None:
    from app.models import ROLE_CHANGE_NOTICE_KINDS, ROLE_CHANGE_NOTICE_STATUSES
    from app.permissions import (
        MANAGER_APP_TEXTS,
        MANAGER_GIVE_BACK_PERMISSIONS,
        manager_description,
    )
    from app.schemas.team import RoleChangeNoticeKind
    from app.services import role_change_notices

    schema = load(SCHEMA_FILE, "m1_schema")
    data = load()
    assert (schema.revision, schema.down_revision) == (SCHEMA_REVISION, PARENT)
    assert (data.revision, data.down_revision) == (REVISION, SCHEMA_REVISION)
    # A later revision may follow it (security-07's c6e8a0b2d4f7 does): it
    # stays in the single head's history.
    script_directory = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    heads = script_directory.get_heads()
    assert len(heads) == 1, heads
    assert REVISION in {
        rev.revision for rev in script_directory.iterate_revisions(heads[0], "base")
    }

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    for revision in (SCHEMA_REVISION, REVISION):
        allowed = subprocess.run(
            ["bash", str(script), revision], capture_output=True, text=True, check=False
        )
        assert allowed.returncode == 0, allowed.stderr
    listed = re.findall(r'^\s+"([0-9a-f]{12})"$', script.read_text(), flags=re.MULTILINE)
    start = listed.index(PARENT)
    assert listed[start : start + 3] == [PARENT, SCHEMA_REVISION, REVISION]

    presets = {preset["code"]: preset for preset in ROLE_PRESETS}
    assert list(data.OLD_MANAGER) == OLD_MANAGER
    assert list(data.NEW_MANAGER) == NEW_MANAGER == presets["MANAGER"]["permissions"]
    assert tuple(data.REMOVED) == MANAGER_GIVE_BACK_PERMISSIONS
    without_view_all = [code for code in NEW_MANAGER if code != "tasks.view_all"]
    produced = {
        "new": manager_description(NEW_MANAGER),
        "new_no_team_duties": manager_description(without_view_all),
        "give_back": manager_description([*NEW_MANAGER, *PLAN_AND_MONEY]),
        "give_back_no_team_duties": manager_description([*without_view_all, *PLAN_AND_MONEY]),
        "neutral": manager_description([*NEW_MANAGER, "finance.view"]),
        "neutral_no_team_duties": manager_description([*without_view_all, "team.manage"]),
    }
    assert data.COMPOSED == produced == COMPOSED
    assert set(data.SYSTEM_MANAGER_TEXTS) == MANAGER_APP_TEXTS
    assert len(data.SYSTEM_MANAGER_TEXTS) == 9
    assert data.NEW_ACCOUNTANT == presets["ACCOUNTANT"]["description"] == NEW_ACCOUNTANT
    assert presets["MANAGER"]["description"] == data.COMPOSED["new"]
    assert list(data.RETIRED) == RETIRED
    assert not set(data.RETIRED) & ALL_PERMISSIONS
    assert data.KIND == KIND == ROLE_CHANGE_NOTICE_KINDS[0] == get_args(RoleChangeNoticeKind)[0]
    assert tuple(data.STATUSES) == ROLE_CHANGE_NOTICE_STATUSES
    assert data.SETTLED_EVENT == SETTLED_EVENT == role_change_notices.SETTLED_EVENT
    assert role_change_notices.MIGRATION == REVISION
    assert data.EVENT == EVENT


@pytest.mark.parametrize(
    ("name", "commit", "code"),
    [
        ("OLD_GOAT", "896a6201", "MANAGER"),
        ("OLD_MILK", "b85a879f", "MANAGER"),
        ("OLD_DUTIES03", "32b21e41", "MANAGER"),
        ("OLD_ACCOUNTANT", "32b21e41", "ACCOUNTANT"),
    ],
)
def test_m1_the_frozen_old_texts_are_the_git_literals(name: str, commit: str, code: str) -> None:
    assert getattr(load(), name) == _seeded_text(commit, code)


# --------------------------------------------------------------------------
# M2: every unedited era is trimmed in place
# --------------------------------------------------------------------------

ERAS: dict[str, tuple[list[str], str]] = {
    "milk": (MILK_ERA_NOW, OLD_MILK),
    "goat": (GOAT_ERA_NOW, OLD_GOAT),
    "ui_bug_03": (UI_BUG_03_ERA_NOW, OLD_GOAT),
    "duties_03": (OLD_MANAGER, OLD_DUTIES03),
    "shuffled": ([*reversed(OLD_MANAGER)], OLD_GOAT),
    "duplicated": ([*OLD_MANAGER, "finance.view", "tasks.view", "milk.view"], OLD_DUTIES03),
}


async def test_m2_every_unedited_era_is_trimmed_in_place_with_a_notice(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    farms = await _farms(client, *ERAS)
    other_owner = await owner_with_farm(client, "other@farm.in", "Other tenant")
    farms["other_tenant"] = int(other_owner["X-Farm-Id"])
    eras = ERAS | {"other_tenant": (OLD_MANAGER, OLD_DUTIES03)}
    caplog.set_level(logging.INFO, logger=MIGRATION_LOGGER)

    def scenario(connection: Connection) -> None:
        ids = {label: role_id(connection, farms[label], "MANAGER") for label in eras}
        for label, (stored, description) in eras.items():
            set_role(connection, ids[label], stored, description=description)
        before = roles(connection)
        ledger_before = len(events(connection))
        run(connection, "upgrade")
        after = roles(connection)
        new_events = events(connection)[ledger_before:]
        for label, (stored, description) in eras.items():
            role = ids[label]
            _code, _name, text_after, permissions, revision, _tombstoned = after[role]
            # Exactly the two removed, every copy; order, duplicates of the
            # rest and the retired codes kept.
            assert permissions == _trimmed(stored), label
            assert effective(permissions) == set(NEW_MANAGER), label
            assert text_after == NEW_TEXT, label
            assert revision == before[role][4] + 1, label
            record = _record_of(connection, role)
            assert record is not None, label
            assert record["farm_id"] == farms[label]
            assert record["migration"] == REVISION
            assert record["removed_permissions"] == PLAN_AND_MONEY
            assert record["previous_permissions"] == stored
            assert record["written_permissions"] == permissions
            assert (record["previous_description"], record["written_description"]) == (
                description,
                NEW_TEXT,
            )
            assert record["description_changed"] is True
            assert (record["notice_kind"], record["notice_status"]) == (KIND, "open")
            assert record["settled_at"] is None
            [event] = [e for e in new_events if e["targets"]["role_id"] == role]
            assert event["event"] == EVENT
            assert event["targets"] == {
                "farm_id": farms[label],
                "role_id": role,
                "role_code": "MANAGER",
                "revision": revision,
                "migration": REVISION,
                "direction": "upgrade",
                "removed_permissions": PLAN_AND_MONEY,
                "granted_permissions": [],
                "description_updated": True,
                "change_id": record["id"],
            }
            assert all(
                type(event["targets"][key]) is int
                for key in ("farm_id", "role_id", "revision", "change_id")
            )
        manager_events = [e for e in new_events if e["targets"]["role_code"] == "MANAGER"]
        assert len(manager_events) == len(eras)

    await _rolled_back(scenario)
    assert not [m for m in _messages(caplog) if "is a customised Farm Manager" in m]
    assert f"removed finance.view and simulation.view from {len(ERAS) + 1} live" in caplog.text


# --------------------------------------------------------------------------
# M3: customised Managers keep their permissions; app texts become true
# --------------------------------------------------------------------------

CUSTOMISED: dict[str, tuple[list[str], str | None, str | None]] = {
    # label: (stored, text before, text after (None = unchanged))
    "extended": ([*OLD_MANAGER, "finance.manage"], OLD_GOAT, COMPOSED["give_back"]),
    "with_admin": ([*OLD_MANAGER, "team.manage"], OLD_DUTIES03, COMPOSED["neutral"]),
    "money_only": ([c for c in OLD_MANAGER if c != "finance.view"], OLD_GOAT, COMPOSED["neutral"]),
    "plan_only": (
        [c for c in OLD_MANAGER if c != "simulation.view"],
        OLD_GOAT,
        COMPOSED["neutral"],
    ),
    "verify_off": ([c for c in NEW_MANAGER if c != "tasks.verify"], OLD_GOAT, COMPOSED["new"]),
    "no_view_all": (
        [c for c in NEW_MANAGER if c != "tasks.view_all"],
        OLD_GOAT,
        COMPOSED["new_no_team_duties"],
    ),
    "view_all_off": (
        [c for c in OLD_MANAGER if c != "tasks.view_all"],
        OLD_GOAT,
        COMPOSED["give_back_no_team_duties"],
    ),
    "milk_extended": ([*MILK_ERA_NOW, "finance.manage"], OLD_MILK, COMPOSED["give_back"]),
    "owner_text": ([c for c in OLD_MANAGER if c != "simulation.view"], "Our supervisor", None),
    "null_text": ([*OLD_MANAGER, "finance.manage"], None, None),
}


async def test_m3_customised_managers_keep_permissions_and_get_a_true_text(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    farms = await _farms(client, *CUSTOMISED)
    caplog.set_level(logging.INFO, logger=MIGRATION_LOGGER)

    def scenario(connection: Connection) -> dict[str, int]:
        ids = {label: role_id(connection, farms[label], "MANAGER") for label in CUSTOMISED}
        for label, (stored, before_text, _after) in CUSTOMISED.items():
            set_role(connection, ids[label], stored, description=before_text, revision=3)
        before = roles(connection)
        ledger_before = len(events(connection))
        run(connection, "upgrade")
        after = roles(connection)
        new_events = events(connection)[ledger_before:]
        for label, (stored, before_text, after_text) in CUSTOMISED.items():
            role = ids[label]
            assert after[role][3] == stored, label  # permissions untouched
            assert untrue(after[role][2], effective(stored)) == [], label
            record = _record_of(connection, role)
            if after_text is None:
                assert after[role] == before[role], label
                assert record is None, label
                assert not [e for e in new_events if e["targets"]["role_id"] == role]
                continue
            assert after[role][2] == after_text, label
            assert after[role][4] == 4, label
            assert record is not None
            assert record["removed_permissions"] == []
            assert record["previous_permissions"] == record["written_permissions"] == stored
            assert (record["notice_kind"], record["notice_status"]) == (None, None), label
            assert (record["previous_description"], record["written_description"]) == (
                before_text,
                after_text,
            )
            [event] = [e for e in new_events if e["targets"]["role_id"] == role]
            assert event["summary"] == "migration rewrote the Farm Manager preset description"
            assert event["targets"]["removed_permissions"] == []
        # The downgrade puts back each exact previous text.
        run(connection, "downgrade")
        down = roles(connection)
        for label, (stored, before_text, _after) in CUSTOMISED.items():
            assert down[ids[label]][2:4] == (before_text, stored), label
        return ids

    ids = await _rolled_back(scenario)
    warnings = _messages(caplog, logging.WARNING)
    customised = [m for m in warnings if "is a customised Farm Manager" in m]
    # verify_off and no_view_all sit at neither bundle too.
    assert len(customised) == len(CUSTOMISED)
    [plan_only] = [m for m in customised if f" role {ids['plan_only']} " in m]
    assert "(simulation.view=no, finance.view=yes)" in plan_only
    assert "its app-written text now says what it holds" in plan_only
    [owner_text] = [m for m in customised if f" role {ids['owner_text']} " in m]
    assert "its text was kept as it is" in owner_text


# --------------------------------------------------------------------------
# M4: the SQL text rule equals the Python one
# --------------------------------------------------------------------------

TEXT_CODES = (
    "finance.view",
    "finance.manage",
    "simulation.view",
    "simulation.manage",
    "team.manage",
    "tasks.view_all",
)


async def test_m4_the_sql_text_rule_equals_manager_description() -> None:
    from app.permissions import manager_description

    data = load()
    base = [code for code in NEW_MANAGER if code != "tasks.view_all"]
    cases = [
        [*base, *extra, *milk]
        for size in range(len(TEXT_CODES) + 1)
        for extra in itertools.combinations(TEXT_CODES, size)
        for milk in ((), tuple(RETIRED))
    ]
    assert len(cases) == 128
    statement = text(
        "SELECT " + data._text_for_sql(data._effective("CAST(:held AS jsonb)"))
    ).bindparams(**data.TEXT_PARAMS)

    def scenario(connection: Connection) -> list[str]:
        return [
            str(connection.execute(statement, {"held": json.dumps(case)}).scalar_one())
            for case in cases
        ]

    produced = await _rolled_back(scenario)
    for case, sql_text in zip(cases, produced, strict=True):
        catalog = [code for code in case if code in ALL_PERMISSIONS]
        assert sql_text == manager_description(catalog), case
        assert untrue(sql_text, catalog) == [], case


# --------------------------------------------------------------------------
# M5: rows the upgrade must not touch
# --------------------------------------------------------------------------


async def test_m5_tombstones_custom_roles_other_presets_and_new_managers_are_untouched(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(client, "milk", "goat", "duties", "custom", "seeded")

    def scenario(connection: Connection) -> None:
        for label, (stored, description) in (
            ("milk", (MILK_ERA_NOW, OLD_MILK)),
            ("goat", (GOAT_ERA_NOW, OLD_GOAT)),
            ("duties", (OLD_MANAGER, OLD_DUTIES03)),
        ):
            set_role(
                connection,
                role_id(connection, farms[label], "MANAGER"),
                stored,
                description=description,
                tombstoned=True,
            )
        custom_role(connection, farms["custom"], "Old Manager copy", OLD_MANAGER, OLD_GOAT)
        for code in ("MOVER", "VET", "BUYER", "FEEDER", "CLEANER", "CLEANER_MANAGER"):
            role = role_id(connection, farms["custom"], code)
            current = roles(connection)[role]
            set_role(connection, role, current[3], description=OLD_GOAT)
        viewer = role_id(connection, farms["custom"], "VIEWER")
        set_role(connection, viewer, roles(connection)[viewer][3], description=OLD_DUTIES03)
        # A release-seeded Manager (the seeded farm keeps what head seeds),
        # and the custom farm's own Manager left as seeded.
        before = roles(connection)
        ledger = len(events(connection))
        run(connection, "upgrade")
        assert roles(connection) == before
        assert records(connection) == []
        assert len(events(connection)) == ledger

    await _rolled_back(scenario)


# --------------------------------------------------------------------------
# M6: a Manager trimmed by hand before the release
# --------------------------------------------------------------------------


async def test_m6_a_hand_trimmed_manager_gets_only_its_text_and_no_plan_or_money_back(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    farms = await _farms(client, "hand", "words")
    caplog.set_level(logging.INFO, logger=MIGRATION_LOGGER)

    def scenario(connection: Connection) -> dict[str, int]:
        ids = {label: role_id(connection, farms[label], "MANAGER") for label in farms}
        set_role(connection, ids["hand"], NEW_MANAGER, description=OLD_GOAT, revision=2)
        set_role(connection, ids["words"], NEW_MANAGER, description="Shed boss", revision=2)
        ledger = len(events(connection))
        run(connection, "upgrade")
        up = roles(connection)
        assert up[ids["hand"]][2:5] == (NEW_TEXT, NEW_MANAGER, 3)
        record = _record_of(connection, ids["hand"])
        assert record is not None
        assert record["removed_permissions"] == [] and record["notice_status"] is None
        assert _record_of(connection, ids["words"]) is None
        after_up = len(events(connection))
        assert after_up == ledger + 1
        run(connection, "downgrade")
        down = roles(connection)
        assert down[ids["hand"]][2:5] == (OLD_GOAT, NEW_MANAGER, 4)
        assert down[ids["words"]][2:5] == ("Shed boss", NEW_MANAGER, 2)
        assert len(events(connection)) == after_up
        assert records(connection) == []
        return ids

    ids = await _rolled_back(scenario)
    [warning] = [m for m in _messages(caplog, logging.WARNING) if f" role {ids['words']} " in m]
    assert NO_RECORD_WARNING in warning
    assert "seeded by this release, or trimmed by hand" in warning


# --------------------------------------------------------------------------
# M7: Accountant texts
# --------------------------------------------------------------------------


async def test_m7_only_accountant_coded_rows_on_the_old_text_get_the_new_one(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(client, "preset", "customised", "words", "custom")
    accountant = next(p for p in ROLE_PRESETS if p["code"] == "ACCOUNTANT")["permissions"]

    def scenario(connection: Connection) -> None:
        ids = {label: role_id(connection, farms[label], "ACCOUNTANT") for label in farms}
        set_role(connection, ids["preset"], accountant, description=OLD_ACCOUNTANT)
        set_role(
            connection,
            ids["customised"],
            [*accountant, "purchases.view"],
            description=OLD_ACCOUNTANT,
        )
        set_role(connection, ids["words"], accountant, description="Keeps our books")
        ids["custom"] = custom_role(
            connection, farms["custom"], "Bookkeeper", accountant, OLD_ACCOUNTANT
        )
        before = roles(connection)
        run(connection, "upgrade")
        after = roles(connection)
        for label in ("preset", "customised"):
            assert after[ids[label]][2] == NEW_ACCOUNTANT
            assert after[ids[label]][3] == before[ids[label]][3]
            assert after[ids[label]][4] == before[ids[label]][4] + 1
            record = _record_of(connection, ids[label])
            assert record is not None and record["notice_kind"] is None
            [event] = [
                e for e in events(connection, EVENT) if e["targets"]["role_id"] == ids[label]
            ]
            assert event["summary"] == "migration rewrote the Accountant preset description"
        for label in ("words", "custom"):
            assert after[ids[label]] == before[ids[label]]
        run(connection, "downgrade")
        down = roles(connection)
        for label in farms:
            assert down[ids[label]][2:4] == before[ids[label]][2:4], label

    await _rolled_back(scenario)


# --------------------------------------------------------------------------
# M8: an idempotent rerun
# --------------------------------------------------------------------------


async def test_m8_a_rerun_changes_nothing(client: httpx.AsyncClient) -> None:
    farms = await _farms(client, *ERAS, "extended")

    def scenario(connection: Connection) -> None:
        for label, (stored, description) in ERAS.items():
            set_role(
                connection,
                role_id(connection, farms[label], "MANAGER"),
                stored,
                description=description,
            )
        set_role(
            connection,
            role_id(connection, farms["extended"], "MANAGER"),
            [*OLD_MANAGER, "finance.manage"],
            description=OLD_GOAT,
        )
        run(connection, "upgrade")
        state = (roles(connection), records(connection), events(connection))
        run(connection, "upgrade")
        assert (roles(connection), records(connection), events(connection)) == state

    await _rolled_back(scenario)


async def test_m8_a_rerun_after_give_back_leaves_the_manager_at_the_old_bundle(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await migrate({farm_id: (OLD_MANAGER, OLD_DUTIES03)})
    assert (await give_back(client, owner)).status_code == 200
    state = await read(lambda c: (roles(c), records(c), events(c)))
    await run_committed("upgrade")
    assert await read(lambda c: (roles(c), records(c), events(c))) == state
    manager = by_code(await team(client, owner))
    assert set(manager["permissions"]) == set(OLD_MANAGER)
    assert manager["description"] == GIVE_BACK_TEXT


# --------------------------------------------------------------------------
# M9: up, down and up again on a farm mix
# --------------------------------------------------------------------------


async def test_m9_up_down_up_restores_every_row_exactly_and_redoes_the_same(
    client: httpx.AsyncClient,
) -> None:
    labels = [*ERAS, "extended", "plan_only", "hand", "null_text", "words"]
    farms = await _farms(client, *labels)
    accountant = next(p for p in ROLE_PRESETS if p["code"] == "ACCOUNTANT")["permissions"]

    def scenario(connection: Connection) -> None:
        ids = {label: role_id(connection, farms[label], "MANAGER") for label in labels}
        for label, (stored, description) in ERAS.items():
            set_role(connection, ids[label], stored, description=description, revision=2)
        set_role(
            connection, ids["extended"], [*OLD_MANAGER, "finance.manage"], description=OLD_GOAT
        )
        set_role(
            connection,
            ids["plan_only"],
            [*reversed([c for c in MILK_ERA_NOW if c != "simulation.view"])],
            description=OLD_MILK,
        )
        set_role(connection, ids["hand"], NEW_MANAGER, description=OLD_DUTIES03)
        set_role(connection, ids["null_text"], OLD_MANAGER, description=None)
        set_role(connection, ids["words"], [*MILK_ERA_NOW, "milk.view"], description="Mine")
        set_role(
            connection,
            role_id(connection, farms["goat"], "ACCOUNTANT"),
            accountant,
            description=OLD_ACCOUNTANT,
        )
        before = roles(connection)
        run(connection, "upgrade")
        up = roles(connection)
        changed = {role for role in before if up[role] != before[role]}
        assert ids["null_text"] in changed and ids["words"] in changed
        ledger = len(events(connection))
        run(connection, "downgrade")
        down = roles(connection)
        for role, row in before.items():
            if role in changed:
                assert down[role][:4] == row[:4], role
                assert down[role][4] == row[4] + 2, role
            else:
                assert down[role] == row, role
        assert records(connection) == []
        assert len(events(connection)) == ledger
        run(connection, "downgrade")
        assert roles(connection) == down
        run(connection, "upgrade")
        again = roles(connection)
        for role in before:
            assert again[role][:4] == up[role][:4], role

    await _rolled_back(scenario)


# --------------------------------------------------------------------------
# M10: after a committed upgrade, what each answer means for a rollback
# --------------------------------------------------------------------------

DELEGATE = [*NEW_MANAGER, "team.manage"]
DELEGATE_WITH_PLAN_AND_MONEY = [*NEW_MANAGER, *PLAN_AND_MONEY, "team.manage"]


async def test_m10_a_rollback_restores_only_unanswered_notices_whoever_edited_the_role(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    owner = await owner_with_farm(client, farm_name="open farm")
    labels = (
        "open",
        "delegate_rename",
        "delegate_verify_off",
        "delegate_view_all_off",
        "delegate_add_remove",
        "kept",
        "given_back",
        "owner_edited",
    )
    heads = {"open": owner}
    for label in labels[1:]:
        heads[label] = await create_farm(client, owner, f"{label} farm")
    farms = {label: int(headers["X-Farm-Id"]) for label, headers in heads.items()}
    managers = {
        label: await worker(client, heads[label], "MANAGER", f"m-{label}@farm.in")
        for label in labels
    }
    delegates = {
        label: await delegate(
            client,
            heads[label],
            f"d-{label}@farm.in",
            DELEGATE_WITH_PLAN_AND_MONEY if label == "delegate_add_remove" else DELEGATE,
        )
        for label in labels
        if label.startswith("delegate")
    }
    await migrate(dict.fromkeys(farms.values(), (OLD_MANAGER, OLD_DUTIES03)))

    async def manager_role(label: str) -> dict[str, Any]:
        return by_code(await team(client, heads[label]))

    def as_delegate(label: str) -> dict[str, str]:
        return delegates[label] | {"X-Farm-Id": str(farms[label])}

    role = await manager_role("delegate_rename")
    assert (
        await put_role(client, as_delegate("delegate_rename"), role, name="Supervisor")
    ).status_code == 200
    role = await manager_role("delegate_verify_off")
    off = [c for c in role["permissions"] if c != "tasks.verify"]
    assert (
        await put_role(client, as_delegate("delegate_verify_off"), role, permissions=off)
    ).status_code == 200
    role = await manager_role("delegate_view_all_off")
    off = [c for c in role["permissions"] if c != "tasks.view_all"]
    saved = await put_role(client, as_delegate("delegate_view_all_off"), role, permissions=off)
    assert saved.status_code == 200
    assert saved.json()["description"] == COMPOSED["new_no_team_duties"]
    role = await manager_role("delegate_add_remove")
    added = await put_role(
        client,
        as_delegate("delegate_add_remove"),
        role,
        permissions=[*role["permissions"], "finance.view"],
    )
    assert added.status_code == 200, added.text
    removed = await put_role(
        client,
        as_delegate("delegate_add_remove"),
        added.json(),
        permissions=[c for c in added.json()["permissions"] if c != "finance.view"],
    )
    assert removed.status_code == 200
    [notice] = (await team(client, heads["kept"]))["role_changes"]
    assert (await keep(client, heads["kept"], notice["notice_id"])).status_code == 204
    assert (await give_back(client, heads["given_back"])).status_code == 200
    role = await manager_role("owner_edited")
    assert (
        await put_role(client, heads["owner_edited"], role, name="Head herdsman")
    ).status_code == 200

    ids = {label: (await manager_role(label))["id"] for label in labels}
    caplog.set_level(logging.INFO, logger=MIGRATION_LOGGER)
    caplog.clear()
    await run_committed("downgrade")
    rows = await read(roles)
    old_set = set(OLD_MANAGER)

    def stored(label: str) -> RoleRow:
        row: RoleRow = rows[ids[label]]
        return row

    assert stored("open")[2:4] == (OLD_DUTIES03, OLD_MANAGER)
    assert stored("delegate_rename")[1:4] == ("Supervisor", OLD_DUTIES03, OLD_MANAGER)
    assert stored("delegate_verify_off")[2:4] == (
        OLD_DUTIES03,
        [*[c for c in NEW_MANAGER if c != "tasks.verify"], *PLAN_AND_MONEY],
    )
    assert stored("delegate_view_all_off")[2:4] == (
        COMPOSED["give_back_no_team_duties"],
        [*[c for c in NEW_MANAGER if c != "tasks.view_all"], *PLAN_AND_MONEY],
    )
    assert untrue(stored("delegate_view_all_off")[2], stored("delegate_view_all_off")[3]) == []
    assert stored("delegate_add_remove")[2:4] == (OLD_DUTIES03, OLD_MANAGER)
    assert stored("kept")[2] == OLD_DUTIES03 and set(stored("kept")[3]) == set(NEW_MANAGER)
    assert stored("given_back")[2] == GIVE_BACK_TEXT and set(stored("given_back")[3]) == old_set
    assert stored("owner_edited")[2] == OLD_DUTIES03
    assert set(stored("owner_edited")[3]) == set(NEW_MANAGER)
    for label in ("open", "delegate_rename", "delegate_add_remove", "given_back"):
        assert await plan_and_money_statuses(client, managers[label]) == {200}, label
    for label in ("kept", "owner_edited"):
        assert await plan_and_money_statuses(client, managers[label]) == {403}, label
    for label in labels:
        lines = " | ".join(_lines_for(caplog, ids[label]))
        owner_named = "farm owner" in lines
        assert owner_named == (label in {"kept", "given_back", "owner_edited"}), (label, lines)
    assert "nobody had answered it" in " ".join(_lines_for(caplog, ids["delegate_rename"]))
    assert "chose Keep as is" in " ".join(_lines_for(caplog, ids["kept"]))


# --------------------------------------------------------------------------
# M11: a rollback through a later preset migration
# --------------------------------------------------------------------------


def _later_upgrade(connection: Connection, text_role: int, code_role: int) -> None:
    """A fictitious later preset migration, recording events the way d7f9 does."""
    for role, statement, granted in (
        (text_role, "description = 'A later preset text'", []),
        (
            code_role,
            "permissions = permissions || '[\"breeding.export\"]'::jsonb",
            ["breeding.export"],
        ),
    ):
        connection.execute(
            text(f"UPDATE roles SET {statement}, revision = revision + 1 WHERE id = :id"),
            {"id": role},
        )
        farm_id, revision = connection.execute(
            text("SELECT farm_id, revision FROM roles WHERE id = :id"), {"id": role}
        ).one()
        connection.execute(
            text(
                "INSERT INTO security_events (event, summary, targets) VALUES "
                "(:event, 'later preset migration', CAST(:targets AS jsonb))"
            ),
            {
                "event": EVENT,
                "targets": json.dumps(
                    {
                        "farm_id": farm_id,
                        "role_id": role,
                        "role_code": "MANAGER",
                        "revision": revision,
                        "migration": LATER,
                        "direction": "upgrade",
                        "removed_permissions": [],
                        "granted_permissions": granted,
                        "description_updated": not granted,
                    }
                ),
            },
        )


def _later_downgrade(connection: Connection, text_role: int, code_role: int) -> None:
    connection.execute(
        text("UPDATE roles SET description = :text, revision = revision + 1 WHERE id = :id"),
        {"text": NEW_TEXT, "id": text_role},
    )
    connection.execute(
        text(
            "UPDATE roles SET permissions = permissions - 'breeding.export', "
            "revision = revision + 1 WHERE id = :id"
        ),
        {"id": code_role},
    )


def _inject(connection: Connection, event: str, targets: dict[str, Any]) -> None:
    connection.execute(
        text(
            "INSERT INTO security_events (event, summary, targets) "
            "VALUES (:event, 'injected', CAST(:targets AS jsonb))"
        ),
        {"event": event, "targets": json.dumps(targets)},
    )


async def test_m11_a_rollback_through_a_later_preset_migration_restores_unedited_managers(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    labels = ("text_later", "code_later", "untouched", "kept", "customised", "seeded")
    farms = await _farms(client, *labels)
    caplog.set_level(logging.INFO, logger=MIGRATION_LOGGER)

    def scenario(connection: Connection) -> dict[str, int]:
        ids = {label: role_id(connection, farms[label], "MANAGER") for label in labels}
        for label in ("text_later", "code_later", "untouched", "kept"):
            set_role(connection, ids[label], OLD_MANAGER, description=OLD_DUTIES03)
        set_role(
            connection, ids["customised"], [*OLD_MANAGER, "finance.manage"], description=OLD_GOAT
        )
        before = roles(connection)
        run(connection, "upgrade")
        connection.execute(
            text(
                "UPDATE role_preset_changes SET notice_status = 'kept', "
                "settled_at = timezone('UTC', now()) WHERE role_id = :id"
            ),
            {"id": ids["kept"]},
        )
        # Events another migration wrote, and look-alikes of this one's.
        mover = role_id(connection, farms["untouched"], "MOVER")
        _inject(
            connection,
            EVENT,
            {
                "farm_id": farms["untouched"],
                "role_id": mover,
                "migration": "d7f9b1c3e5a8",
                "direction": "upgrade",
                "removed_permissions": [],
                "granted_permissions": [],
            },
        )
        _inject(
            connection,
            SETTLED_EVENT,
            {
                "farm_id": farms["untouched"],
                "role_id": ids["untouched"],
                "migration": LATER,
                "outcome": "kept",
            },
        )
        _inject(
            connection,
            EVENT,
            {
                "farm_id": farms["untouched"],
                "role_id": ids["untouched"],
                "migration": LATER,
                "direction": "upgrade",
                "removed_permissions": ["finance.view", "breeding.export"],
            },
        )
        _later_upgrade(connection, ids["text_later"], ids["code_later"])
        _later_downgrade(connection, ids["text_later"], ids["code_later"])
        run(connection, "downgrade")
        down = roles(connection)
        for label in ("text_later", "code_later", "untouched"):
            assert down[ids[label]][2:4] == (OLD_DUTIES03, OLD_MANAGER), label
        assert down[ids["kept"]][2] == OLD_DUTIES03
        assert down[ids["kept"]][3] == NEW_MANAGER
        assert down[ids["customised"]][2:4] == before[ids["customised"]][2:4]
        assert down[ids["seeded"]] == before[ids["seeded"]]
        return ids

    ids = await _rolled_back(scenario)
    assert "chose Keep as is" in " ".join(_lines_for(caplog, ids["kept"]))
    for label in ("text_later", "code_later", "untouched"):
        assert "farm owner" not in " ".join(_lines_for(caplog, ids[label])), label
    [seeded] = _lines_for(caplog, ids["seeded"])
    assert NO_RECORD_WARNING in seeded


# --------------------------------------------------------------------------
# M12: an archived ledger changes nothing
# --------------------------------------------------------------------------


async def test_m12_the_downgrade_reads_no_ledger(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, farm_name="K farm")
    other = await create_farm(client, owner, "L farm")
    farms = {"K": int(owner["X-Farm-Id"]), "L": int(other["X-Farm-Id"])}
    await migrate(dict.fromkeys(farms.values(), (OLD_MANAGER, OLD_DUTIES03)))
    [notice] = (await team(client, owner))["role_changes"]
    assert (await keep(client, owner, notice["notice_id"])).status_code == 204

    def downgraded(truncate: bool) -> Callable[[Connection], dict[int, RoleRow]]:
        def body(connection: Connection) -> dict[int, RoleRow]:
            if truncate:
                connection.execute(text("TRUNCATE security_events"))
            run(connection, "downgrade")
            return roles(connection)

        return body

    with_ledger = await _rolled_back(downgraded(False))
    without = await _rolled_back(downgraded(True))
    assert without == with_ledger
    ids = await read(
        lambda c: {label: role_id(c, farm, "MANAGER") for label, farm in farms.items()}
    )
    assert with_ledger[ids["L"]][3] == OLD_MANAGER
    assert with_ledger[ids["K"]][3] == NEW_MANAGER


# --------------------------------------------------------------------------
# M13: Managers this release seeded
# --------------------------------------------------------------------------


async def test_m13_release_seeded_managers_keep_the_new_bundle_on_a_rollback(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    owner = await owner_with_farm(client, farm_name="Seeded")
    renamed = await create_farm(client, owner, "Renamed")
    await run_committed("upgrade")  # nothing to do: both seeded at head
    admin = await delegate(client, renamed, "admin@farm.in", DELEGATE)
    role = by_code(await team(client, renamed))
    renaming = await put_role(
        client, admin | {"X-Farm-Id": renamed["X-Farm-Id"]}, role, name="Boss"
    )
    assert renaming.status_code == 200
    before = await read(roles)
    caplog.set_level(logging.INFO, logger=MIGRATION_LOGGER)
    await run_committed("downgrade")
    assert await read(roles) == before
    for headers in (owner, renamed):
        manager = by_code(await team(client, headers))
        assert manager["description"] == NEW_TEXT
        assert manager["permissions"] == NEW_MANAGER
        [line] = _lines_for(caplog, manager["id"])
        assert NO_RECORD_WARNING in line


# --------------------------------------------------------------------------
# M14: offline rendering
# --------------------------------------------------------------------------


def test_m14_both_revisions_render_offline() -> None:
    def render(*args: str) -> str:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args, "--sql"],
            cwd=BACKEND_DIR,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    up = render("upgrade", f"{PARENT}:{REVISION}")
    down = render("downgrade", f"{REVISION}:{PARENT}")
    assert "CREATE TABLE role_preset_changes" in up
    assert "CREATE TRIGGER trg_role_preset_changes_settle_once" in up
    assert up.count("UPDATE roles AS r") == 2
    assert up.count("INSERT INTO role_preset_changes") == 2
    assert "INSERT INTO security_events" in up
    assert f"version_num='{REVISION}'" in up
    assert "UPDATE roles AS r" in down
    assert "DELETE FROM role_preset_changes" in down
    assert "DROP TABLE role_preset_changes" in down
    assert "INSERT INTO security_events" not in down
    assert "security_events" not in down.split("DROP TABLE role_preset_changes")[0]
    assert f"version_num='{PARENT}'" in down
    for script in (up, down):
        assert not re.search(r"(?<![:\w]):[a-z_]+\b(?!:)", script.replace("::", "")), script


# --------------------------------------------------------------------------
# M15: the whole preset chain on one farm
# --------------------------------------------------------------------------

CHAIN = (
    "424858f3be22_feeding_rations_permission.py",
    "e4b6d8f0a2c5_team_duties_view_all.py",
    "d7f9b1c3e5a8_mover_vet_preset_texts.py",
    SCHEMA_FILE,
    MIGRATION_FILE,
)


async def test_m15_the_preset_chain_goes_down_up_down_and_up_again(
    client: httpx.AsyncClient,
) -> None:
    """f1a3c5e7b9d2 (hfu-09) sits between d7f9b1c3e5a8 and a4c6e8f0b2d5; it
    touches no role, so the chain of role revisions is run without it."""
    owner = await owner_with_farm(client, farm_name="Chain farm")
    farm_id = int(owner["X-Farm-Id"])
    accountant = next(p for p in ROLE_PRESETS if p["code"] == "ACCOUNTANT")["permissions"]

    def snapshot(connection: Connection) -> dict[int, tuple[str | None, list[str]]]:
        return {
            role: (row[2], row[3]) for role, row in roles(connection).items() if row[0] is not None
        }

    def scenario(connection: Connection) -> None:
        for file in reversed(CHAIN):
            run_file(connection, file, "downgrade")
        assert (
            connection.execute(text("SELECT to_regclass('role_preset_changes')")).scalar() is None
        )
        ids = {
            code: role_id(connection, farm_id, code)
            for code in ("MANAGER", "MOVER", "VET", "ACCOUNTANT")
        }
        set_role(connection, ids["MANAGER"], GOAT_ERA_SEEDED, description=OLD_GOAT)
        set_role(
            connection, ids["MOVER"], roles(connection)[ids["MOVER"]][3], description=OLD_MOVER
        )
        set_role(connection, ids["VET"], roles(connection)[ids["VET"]][3], description=OLD_VET)
        set_role(connection, ids["ACCOUNTANT"], accountant, description=OLD_ACCOUNTANT)
        arranged = snapshot(connection)
        ledger = len(events(connection))
        for file in CHAIN:
            run_file(connection, file, "upgrade")
        first = snapshot(connection)
        assert first[ids["MANAGER"]] == (NEW_TEXT, _trimmed(GOAT_ERA_NOW))
        assert first[ids["ACCOUNTANT"]][0] == NEW_ACCOUNTANT
        assert first[ids["MOVER"]][0] != OLD_MOVER and first[ids["VET"]][0] != OLD_VET
        [record] = [r for r in records(connection) if r["notice_kind"] is not None]
        assert (record["role_id"], record["notice_status"]) == (ids["MANAGER"], "open")
        chain_events = events(connection)[ledger:]
        assert all(e["targets"]["migration"] in {"d7f9b1c3e5a8", REVISION} for e in chain_events)
        for event in chain_events:
            if event["targets"]["role_code"] in {"MANAGER", "ACCOUNTANT"}:
                assert event["targets"]["migration"] == REVISION
            else:
                assert event["targets"]["migration"] == "d7f9b1c3e5a8"
        for file in reversed(CHAIN):
            run_file(connection, file, "downgrade")
        assert snapshot(connection) == arranged
        assert (
            connection.execute(text("SELECT to_regclass('role_preset_changes')")).scalar() is None
        )
        for file in CHAIN:
            run_file(connection, file, "upgrade")
        assert snapshot(connection) == first

    await _rolled_back(scenario)


# --------------------------------------------------------------------------
# M16 and M17: the table's own guards
# --------------------------------------------------------------------------


async def test_m16_only_an_open_notice_is_settled_and_only_once(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(client, "notice", "text")

    def scenario(connection: Connection) -> None:
        set_role(
            connection,
            role_id(connection, farms["notice"], "MANAGER"),
            OLD_MANAGER,
            description=OLD_DUTIES03,
        )
        set_role(
            connection,
            role_id(connection, farms["text"], "MANAGER"),
            NEW_MANAGER,
            description=OLD_GOAT,
        )
        run(connection, "upgrade")
        [notice] = [r["id"] for r in records(connection) if r["notice_kind"]]
        [text_only] = [r["id"] for r in records(connection) if not r["notice_kind"]]

        def refused(statement: str, record: int) -> None:
            savepoint = connection.begin_nested()
            with pytest.raises(DBAPIError):
                connection.execute(text(statement), {"id": record})
            savepoint.rollback()

        now = "timezone('UTC', now())"
        refused("UPDATE role_preset_changes SET notice_status = 'kept' WHERE id = :id", notice)
        refused(
            "UPDATE role_preset_changes SET written_permissions = '[]'::jsonb WHERE id = :id",
            notice,
        )
        refused(
            "UPDATE role_preset_changes SET notice_status = 'kept', "
            f"settled_at = {now}, migration = 'x' WHERE id = :id",
            notice,
        )
        refused(
            "UPDATE role_preset_changes SET notice_status = 'kept', "
            f"settled_at = {now}, previous_description = NULL WHERE id = :id",
            notice,
        )
        refused(
            f"UPDATE role_preset_changes SET notice_status = 'kept', settled_at = {now} "
            "WHERE id = :id",
            text_only,
        )
        connection.execute(
            text(
                f"UPDATE role_preset_changes SET notice_status = 'kept', settled_at = {now} "
                "WHERE id = :id"
            ),
            {"id": notice},
        )
        refused(
            "UPDATE role_preset_changes SET notice_status = 'open', settled_at = NULL "
            "WHERE id = :id",
            notice,
        )
        refused(
            f"UPDATE role_preset_changes SET notice_status = 'given_back', settled_at = {now} "
            "WHERE id = :id",
            notice,
        )
        connection.execute(text("DELETE FROM role_preset_changes WHERE id = :id"), {"id": notice})
        assert len(records(connection)) == 1

    await _rolled_back(scenario)


async def test_m17_the_schema_downgrade_refuses_while_records_remain(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(client, "notice")

    def scenario(connection: Connection) -> None:
        set_role(
            connection,
            role_id(connection, farms["notice"], "MANAGER"),
            OLD_MANAGER,
            description=OLD_DUTIES03,
        )
        run(connection, "upgrade")
        savepoint = connection.begin_nested()
        with pytest.raises(DBAPIError, match="still holds rows"):
            run_file(connection, SCHEMA_FILE, "downgrade")
        savepoint.rollback()
        assert connection.execute(text("SELECT to_regclass('role_preset_changes')")).scalar()
        run(connection, "downgrade")
        run_file(connection, SCHEMA_FILE, "downgrade")
        assert (
            connection.execute(text("SELECT to_regclass('role_preset_changes')")).scalar() is None
        )
        assert not connection.execute(
            text("SELECT 1 FROM pg_proc WHERE proname = 'guard_role_preset_change_update'")
        ).all()

    await _rolled_back(scenario)


# --------------------------------------------------------------------------
# M18: redeploys after a rollback
# --------------------------------------------------------------------------


async def _one_farm(client: httpx.AsyncClient, email: str) -> tuple[dict[str, str], dict[str, str]]:
    owner = await owner_with_farm(client, email=email, farm_name=f"{email} farm")
    manager = await worker(client, owner, "MANAGER", f"m-{email}")
    await migrate({int(owner["X-Farm-Id"]): (OLD_MANAGER, OLD_DUTIES03)})
    return owner, manager


async def _redeploy() -> None:
    await run_committed("downgrade")
    await run_committed("upgrade")


async def test_m18a_a_given_back_manager_is_not_trimmed_again(client: httpx.AsyncClient) -> None:
    owner, manager = await _one_farm(client, "a@farm.in")
    assert (await give_back(client, owner)).status_code == 200
    await _redeploy()
    payload = await team(client, owner)
    assert payload["role_changes"] == []
    assert set(by_code(payload)["permissions"]) == set(OLD_MANAGER)
    assert by_code(payload)["description"] == GIVE_BACK_TEXT
    assert await plan_and_money_statuses(client, manager) == {200}


async def test_m18b_a_kept_manager_stays_trimmed_and_is_not_asked_again(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _one_farm(client, "b@farm.in")
    [notice] = (await team(client, owner))["role_changes"]
    assert (await keep(client, owner, notice["notice_id"])).status_code == 204
    await _redeploy()
    payload = await team(client, owner)
    assert payload["role_changes"] == []
    assert by_code(payload)["description"] == NEW_TEXT
    assert set(by_code(payload)["permissions"]) == set(NEW_MANAGER)
    assert await plan_and_money_statuses(client, manager) == {403}
    await run_committed("downgrade")
    assert set(by_code(await team(client, owner))["permissions"]) == set(NEW_MANAGER)
    assert len(await read(lambda c: events(c, SETTLED_EVENT))) == 1


async def test_m18b2_kept_then_re_granted_in_the_editor_is_asked_again(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _one_farm(client, "b2@farm.in")
    [notice] = (await team(client, owner))["role_changes"]
    assert (await keep(client, owner, notice["notice_id"])).status_code == 204
    role = by_code(await team(client, owner))
    regrant = await put_role(
        client, owner, role, permissions=[*role["permissions"], *PLAN_AND_MONEY]
    )
    assert regrant.status_code == 200
    assert regrant.json()["description"] == GIVE_BACK_TEXT
    await _redeploy()
    payload = await team(client, owner)
    assert set(by_code(payload)["permissions"]) == set(NEW_MANAGER)
    assert by_code(payload)["description"] == NEW_TEXT
    [fresh] = payload["role_changes"]
    assert fresh["notice_id"] != notice["notice_id"]
    assert (await give_back(client, owner)).status_code == 200
    assert await plan_and_money_statuses(client, manager) == {200}


async def test_m18b3_a_delegate_style_regrant_while_downgraded_is_not_honoured(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _one_farm(client, "b3@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    [notice] = (await team(client, owner))["role_changes"]
    assert (await keep(client, owner, notice["notice_id"])).status_code == 204
    await run_committed("downgrade")
    role = by_code(await team(client, owner))
    await sql(
        "UPDATE roles SET permissions = permissions || CAST(:two AS jsonb), "
        "revision = revision + 1 WHERE id = :id",
        two=json.dumps(PLAN_AND_MONEY),
        id=role["id"],
    )
    await sql(
        "INSERT INTO security_events (event, summary, targets) VALUES "
        "('team.role.update', 'updated role', CAST(:targets AS jsonb))",
        targets=json.dumps({"farm_id": farm_id, "role_id": role["id"], "actor_id": 999}),
    )
    await run_committed("upgrade")
    payload = await team(client, owner)
    assert set(by_code(payload)["permissions"]) == set(NEW_MANAGER)
    assert len(payload["role_changes"]) == 1
    assert await plan_and_money_statuses(client, manager) == {403}


async def test_m18c_an_unanswered_notice_is_asked_again_with_a_working_give_back(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _one_farm(client, "c@farm.in")
    [notice] = (await team(client, owner))["role_changes"]
    await _redeploy()
    [fresh] = (await team(client, owner))["role_changes"]
    assert fresh["notice_id"] != notice["notice_id"]
    assert (await give_back(client, owner)).status_code == 200
    assert await plan_and_money_statuses(client, manager) == {200}


async def test_m18d_an_archived_ledger_trims_again_with_a_fresh_notice(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _one_farm(client, "d@farm.in")
    assert (await give_back(client, owner)).status_code == 200
    await sql("TRUNCATE security_events")
    await _redeploy()
    payload = await team(client, owner)
    assert set(by_code(payload)["permissions"]) == set(NEW_MANAGER)
    assert by_code(payload)["description"] == NEW_TEXT
    assert len(payload["role_changes"]) == 1
    assert (await give_back(client, owner)).status_code == 200
    assert await plan_and_money_statuses(client, manager) == {200}


async def test_m18e_an_owner_edited_manager_stays_trimmed(client: httpx.AsyncClient) -> None:
    owner, manager = await _one_farm(client, "e@farm.in")
    role = by_code(await team(client, owner))
    assert (await put_role(client, owner, role, name="Head herdsman")).status_code == 200
    await _redeploy()
    payload = await team(client, owner)
    assert payload["role_changes"] == []
    assert set(by_code(payload)["permissions"]) == set(NEW_MANAGER)
    assert by_code(payload)["description"] == NEW_TEXT
    assert await plan_and_money_statuses(client, manager) == {403}


def _recount_sql() -> str:
    """docs/deployment.md's post-rollout recount, read from the doc itself."""
    section = (
        (BACKEND_DIR.parent / "docs/deployment.md")
        .read_text()
        .split("### Farm Manager loses Plan and Money (ui-bug-01)", 1)[1]
    )
    blocks: list[str] = re.findall(r"```sql\n(.*?)```", section, flags=re.DOTALL)
    [recount] = [block for block in blocks if "role_preset_changes" in block]
    return recount.strip().rstrip(";")


async def test_m18f_the_rolling_window_recount_and_its_remedy(client: httpx.AsyncClient) -> None:
    kept_owner, _kept_manager = await _one_farm(client, "fk@farm.in")
    given_owner, given_manager = await _one_farm(client, "fg@farm.in")
    open_owner = await owner_with_farm(client, "fo@farm.in", "fo farm")
    await migrate({int(open_owner["X-Farm-Id"]): (OLD_MANAGER, OLD_DUTIES03)})
    [kept_notice] = (await team(client, kept_owner))["role_changes"]
    assert (await keep(client, kept_owner, kept_notice["notice_id"])).status_code == 204
    assert (await give_back(client, given_owner)).status_code == 200
    [open_notice] = (await team(client, open_owner))["role_changes"]
    # A container still on the old image seeds a farm in the window.
    window = await owner_with_farm(client, "fw@farm.in", "window farm")
    window_manager = await worker(client, window, "MANAGER", "m-fw@farm.in")
    await sql(
        "UPDATE roles SET permissions = CAST(:old AS jsonb), description = :text "
        "WHERE farm_id = :farm AND code = 'MANAGER'",
        old=json.dumps(OLD_MANAGER),
        text=OLD_DUTIES03,
        farm=int(window["X-Farm-Id"]),
    )
    [(count,)] = await sql(_recount_sql())
    assert count == 1  # the window Manager; the given-back one has its record
    await _redeploy()
    [(count,)] = await sql(_recount_sql())
    assert count == 0  # the given-back Manager is honoured, not counted
    window_team = await team(client, window)
    assert set(by_code(window_team)["permissions"]) == set(NEW_MANAGER)
    assert len(window_team["role_changes"]) == 1
    assert await plan_and_money_statuses(client, window_manager) == {403}
    assert set(by_code(await team(client, kept_owner))["permissions"]) == set(NEW_MANAGER)
    assert (await team(client, kept_owner))["role_changes"] == []
    assert set(by_code(await team(client, given_owner))["permissions"]) == set(OLD_MANAGER)
    assert await plan_and_money_statuses(client, given_manager) == {200}
    [reopened] = (await team(client, open_owner))["role_changes"]
    assert reopened["notice_id"] != open_notice["notice_id"]


async def test_m18g_given_back_then_removed_by_the_owner_stays_trimmed(
    client: httpx.AsyncClient,
) -> None:
    owner, manager = await _one_farm(client, "g@farm.in")
    assert (await give_back(client, owner)).status_code == 200
    role = by_code(await team(client, owner))
    removed = await put_role(
        client, owner, role, permissions=[c for c in role["permissions"] if c not in PLAN_AND_MONEY]
    )
    assert removed.status_code == 200
    await _redeploy()
    payload = await team(client, owner)
    assert payload["role_changes"] == []
    assert set(by_code(payload)["permissions"]) == set(NEW_MANAGER)
    assert await plan_and_money_statuses(client, manager) == {403}


# --------------------------------------------------------------------------
# M19: what the logs say
# --------------------------------------------------------------------------


async def test_m19_the_logs_state_only_facts(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    owner = await owner_with_farm(client, farm_name="regrant farm")
    heads = {"regrant": owner}
    for label in ("removed", "held_open", "milk", "goat", "customised"):
        heads[label] = await create_farm(client, owner, f"{label} farm")
    farms = {label: int(headers["X-Farm-Id"]) for label, headers in heads.items()}
    admins = {
        label: await delegate(client, heads[label], f"admin-{label}@farm.in", DELEGATE)
        for label in ("milk", "goat")
    }
    opener = await delegate(
        client, heads["held_open"], "opener@farm.in", DELEGATE_WITH_PLAN_AND_MONEY
    )
    seeds = {
        farms[label]: (OLD_MANAGER, OLD_DUTIES03) for label in ("regrant", "removed", "held_open")
    }
    seeds[farms["milk"]] = (MILK_ERA_NOW, OLD_MILK)
    seeds[farms["goat"]] = (GOAT_ERA_NOW, OLD_GOAT)
    seeds[farms["customised"]] = ([*OLD_MANAGER, "finance.manage"], OLD_GOAT)
    caplog.set_level(logging.INFO, logger=MIGRATION_LOGGER)
    await migrate(seeds)
    up_log = list(_messages(caplog))
    ids = {label: by_code(await team(client, heads[label]))["id"] for label in heads}
    customised = [m for m in up_log if "is a customised Farm Manager" in m]
    [line] = customised
    assert f"farm {farms['customised']} role {ids['customised']} " in line
    assert "(simulation.view=yes, finance.view=yes)" in line
    delegated = [m for m in up_log if "can now edit the Farm Manager role" in m]
    assert len(delegated) == 1 and f"farm {farms['goat']} " in delegated[0]
    assert f"Farm Manager role {ids['goat']}" in delegated[0]
    # The milk-era Manager's retired codes still keep that admin out.
    milk_role = by_code(await team(client, heads["milk"]))
    refused = await put_role(
        client, admins["milk"] | {"X-Farm-Id": str(farms["milk"])}, milk_role, name="X"
    )
    assert refused.status_code == 403
    goat_role = by_code(await team(client, heads["goat"]))
    allowed = await put_role(
        client, admins["goat"] | {"X-Farm-Id": str(farms["goat"])}, goat_role, name="Y"
    )
    assert allowed.status_code == 200
    assert any("customised Farm Manager role(s)" in m for m in up_log)

    # kept, then re-granted in the editor
    [notice] = (await team(client, heads["regrant"]))["role_changes"]
    assert (await keep(client, heads["regrant"], notice["notice_id"])).status_code == 204
    role = by_code(await team(client, heads["regrant"]))
    assert (
        await put_role(
            client, heads["regrant"], role, permissions=[*role["permissions"], *PLAN_AND_MONEY]
        )
    ).status_code == 200
    # given back, then the owner removes both
    assert (await give_back(client, heads["removed"])).status_code == 200
    role = by_code(await team(client, heads["removed"]))
    assert (
        await put_role(
            client,
            heads["removed"],
            role,
            permissions=[c for c in role["permissions"] if c not in PLAN_AND_MONEY],
        )
    ).status_code == 200
    # open, both re-granted by a delegate whose ceiling holds them
    role = by_code(await team(client, heads["held_open"]))
    assert (
        await put_role(
            client,
            opener | {"X-Farm-Id": str(farms["held_open"])},
            role,
            permissions=[*role["permissions"], *PLAN_AND_MONEY],
        )
    ).status_code == 200
    seeded = await create_farm(client, owner, "seeded farm")
    seeded_id = by_code(await team(client, seeded))["id"]

    caplog.clear()
    await run_committed("downgrade")
    down = " | ".join(_lines_for(caplog, ids["regrant"]))
    assert (
        "the farm owner chose Keep as is; the role was saved later and now holds "
        "finance.view, simulation.view; left as is"
    ) in down
    down = " | ".join(_lines_for(caplog, ids["removed"]))
    assert (
        "the farm owner gave them back; the role was saved later without "
        "finance.view, simulation.view"
    ) in (down)
    down = " | ".join(_lines_for(caplog, ids["held_open"]))
    assert "already holds finance.view and simulation.view" in down
    assert "owner" not in down
    for label in ("milk", "goat"):
        assert "owner" not in " | ".join(_lines_for(caplog, ids[label])), label
    [seeded_line] = _lines_for(caplog, seeded_id)
    assert NO_RECORD_WARNING in seeded_line
    assert any("deleted" in m and "record(s)" in m for m in _messages(caplog))


# --------------------------------------------------------------------------
# M20: texts across edits and repeated cycles
# --------------------------------------------------------------------------


async def test_m20_the_owners_words_survive_and_each_cycle_restores_its_own_text(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, farm_name="words farm")
    renamed = await create_farm(client, owner, "renamed farm")
    seeds = {
        int(owner["X-Farm-Id"]): ([*OLD_MANAGER, "finance.manage"], OLD_GOAT),
        int(renamed["X-Farm-Id"]): ([*OLD_MANAGER, "finance.manage"], OLD_DUTIES03),
    }
    await migrate(seeds)
    words = by_code(await team(client, owner))
    assert words["description"] == GIVE_BACK_TEXT
    assert (await put_role(client, owner, words, description="Our shed boss")).status_code == 200
    kept_text = by_code(await team(client, renamed))
    assert (await put_role(client, renamed, kept_text, name="Supervisor")).status_code == 200
    await run_committed("downgrade")
    assert by_code(await team(client, owner))["description"] == "Our shed boss"
    # The pre-filled app text was saved unchanged (still the written one), so
    # its exact previous text comes back (risks: written_revision not adopted).
    assert by_code(await team(client, renamed))["description"] == OLD_DUTIES03

    # Two cycles on a row whose text changed in between.
    cycled = await create_farm(client, owner, "cycled farm")
    farm_id = int(cycled["X-Farm-Id"])
    await migrate({farm_id: ([*OLD_MANAGER, "team.manage"], OLD_MILK)})
    assert by_code(await team(client, cycled))["description"] == COMPOSED["neutral"]
    await run_committed("downgrade")
    assert by_code(await team(client, cycled))["description"] == OLD_MILK
    await sql(
        "UPDATE roles SET description = :text WHERE farm_id = :farm AND code = 'MANAGER'",
        text=OLD_GOAT,
        farm=farm_id,
    )
    await run_committed("upgrade")
    assert by_code(await team(client, cycled))["description"] == COMPOSED["neutral"]
    await run_committed("downgrade")
    assert by_code(await team(client, cycled))["description"] == OLD_GOAT


# --------------------------------------------------------------------------
# DOC1: the docs
# --------------------------------------------------------------------------


def _section(path: str, heading: str) -> str:
    doc = (BACKEND_DIR.parent / path).read_text()
    assert heading in doc, f"{heading!r} missing from {path}"
    return " ".join(doc.split(heading, 1)[1].split("\n## ", 1)[0].split())


def test_doc1_authentication_md_states_the_rules() -> None:
    section = _section("docs/authentication.md", "## Permissions")
    for phrase in (
        SCHEMA_REVISION,
        REVISION,
        "`role_preset_changes`",
        "only the farm owner",
        "retired milk codes",
        "Keep as is",
        "Give back",
        "never reads the `security_events` ledger",
        "one of the app's own Farm Manager texts",
        "the owner's own words are kept",
    ):
        assert phrase in section, phrase
    assert "keeps its old seeded text" not in section
    # duties-fu-02's pinned phrases stay.
    assert "manages Movers only if" in section
    assert "`7c3a5e9b1d24` wrote no `security_events` rows" in section


def test_doc1_deployment_md_has_the_count_the_rollback_order_and_the_recount() -> None:
    section = _section("docs/deployment.md", "### Farm Manager loses Plan and Money (ui-bug-01)")
    assert "milk.view" in section and "<@" in section and "@>" in section
    rollback = section.split("Rollback order:", 1)[1]
    assert rollback.index("repin") < rollback.index("alembic downgrade")
    assert "alembic downgrade a4c6e8f0b2d5 && alembic upgrade head" in section
    assert "no `b5d7f9a1c3e6` record" in section
    upgrade_notes = (
        (BACKEND_DIR.parent / "docs/deployment.md").read_text().split("## Upgrade notes", 1)[1]
    )
    assert upgrade_notes.index("### Farm Manager loses Plan and Money") < upgrade_notes.index(
        "## Proxy trust"
    )


def test_doc1_the_migration_docstring_states_the_current_rules() -> None:
    docstring = " ".join((load().__doc__ or "").split())
    assert "keeps its old seeded text" not in docstring
    assert "app.permissions.manager_description()" in docstring
    assert "role_preset_changes" in docstring
    assert "neither reads nor writes security_events" in docstring
