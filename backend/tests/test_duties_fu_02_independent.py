"""duties-fu-02, independent verification: the data revision d7f9b1c3e5a8.

Written by the independent tester, not the implementer. Aims at what the
implementer's own tests (test_duties_fu_02_preset_texts_migration.py) leave
out:

* the realistic upgrade path of a farm seeded before duties-08: the grant
  revision 7c3a5e9b1d24 first, then this text revision, over a mix of farms;
* near-miss texts (whitespace, case, punctuation, the other preset's text)
  and every other preset code carrying an old text, which must stay as is;
* the original Vet text needing BOTH kidding.manage and purchases.view;
* the events being farm-scoped, typed and appended after older ledger rows;
* the downgrade ignoring other migrations' events and tombstoned rows;
* the rendered (offline) downgrade matching the online one;
* the delegated-admin warning naming exactly the admins the API refuses for
  Vets (the Mover half is pinned by test_duties_08_independent.py), and the
  Team page after a committed upgrade;
* the warnings reaching the operator through the real alembic CLI;
* the KIDDING_WATCH change being a comment only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, text

from app.db import get_engine
from app.permissions import ROLE_PRESETS, TASK_CATEGORY_CONTEXT_PERMISSIONS
from tests.conftest import BACKEND_DIR, create_farm, owner_with_farm, provisioned_worker_login
from tests.type_helpers import json_int, json_object, json_objects

REVISION = "d7f9b1c3e5a8"
PARENT = "c5e7f9b1d3a6"
GRANT_REVISION = "7c3a5e9b1d24"
MIGRATION_FILE = "d7f9b1c3e5a8_mover_vet_preset_texts.py"
GRANT_MIGRATION_FILE = "7c3a5e9b1d24_routed_duty_assignee_permissions.py"
EVENT = "team.role.preset_migrated"
WORKER_PW = "workerpass123"
ROLE_SCOPE_REASON = "You can only manage workers and roles within your own permissions."

# Frozen from git history of backend/app/permissions.py (git log -S).
OLD_MOVER = "Moves animals between buckets; completes bucket-move duties."
OLD_VET_ORIGINAL = "Examines animals, records health events, ultrasounds and vaccinations."
OLD_VET = "Examines animals, records health events, ultrasounds, vaccinations and kiddings."
NEW_MOVER = (
    "Moves animals between buckets; completes bucket-move duties and records weights on weigh days."
)
NEW_VET = (
    "Examines animals, records health events, ultrasounds, vaccinations and "
    "kiddings, and runs the quarantine health protocol for purchase batches."
)
FEEDING_MOVER_WARNING = (
    "this role now both feeds and records weights; remove Record weights or move "
    "weighing to the Manager (UI decision 5)"
)
ADMIN_WARNING = "this delegated team admin can no longer manage"

# The bundles a farm seeded before duties-08 carried (no animals.weight on the
# Mover, no purchases.view on the Vet), and the ones duties-08 seeds.
PRE_08_MOVER = [
    "dashboard.view",
    "animals.view",
    "animals.move",
    "buckets.view",
    "tasks.view",
    "tasks.complete",
]
MOVER = [
    "dashboard.view",
    "animals.view",
    "animals.move",
    "animals.weight",
    "buckets.view",
    "tasks.view",
    "tasks.complete",
]
VET = [
    "dashboard.view",
    "animals.view",
    "animals.weight",
    "buckets.view",
    "breeding.view",
    "breeding.manage",
    "kidding.view",
    "kidding.manage",
    "health.view",
    "health.manage",
    "purchases.view",
    "tasks.view",
    "tasks.complete",
]
PRE_08_VET = [p for p in VET if p != "purchases.view"]
# What the first commit (44df6391) seeded for the Vet: no kidding rights.
FIRST_VET = [p for p in PRE_08_VET if not p.startswith("kidding.")]

# description, permissions, revision, tombstoned
Row = tuple[str | None, list[str], int, bool]


def _load(file_name: str, module_name: str) -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / file_name
    spec = spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection: Connection, file_name: str, direction: str) -> None:
    module = _load(file_name, f"independent_{file_name.split('_', 1)[0]}")
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _up(connection: Connection) -> None:
    _run(connection, MIGRATION_FILE, "upgrade")


def _down(connection: Connection) -> None:
    _run(connection, MIGRATION_FILE, "downgrade")


def _grant(connection: Connection) -> None:
    _run(connection, GRANT_MIGRATION_FILE, "upgrade")


def _rows(connection: Connection) -> dict[int, Row]:
    out: dict[int, Row] = {}
    for role_id, description, permissions, revision, tombstoned in connection.execute(
        text("SELECT id, description, permissions, revision, deleted_at IS NOT NULL FROM roles")
    ):
        decoded = json.loads(permissions) if isinstance(permissions, str) else permissions
        out[int(role_id)] = (description, list(decoded), int(revision), bool(tombstoned))
    return out


def _events(connection: Connection) -> list[tuple[int, str, dict[str, object]]]:
    out: list[tuple[int, str, dict[str, object]]] = []
    for event_id, event, targets in connection.execute(
        text("SELECT id, event, targets FROM security_events ORDER BY id")
    ):
        decoded = json.loads(targets) if isinstance(targets, str) else targets
        assert isinstance(decoded, dict)
        out.append((int(event_id), str(event), decoded))
    return out


def _role(connection: Connection, farm_id: int, code: str) -> int:
    return int(
        connection.execute(
            text("SELECT id FROM roles WHERE farm_id = :farm AND code = :code"),
            {"farm": farm_id, "code": code},
        ).scalar_one()
    )


def _set(
    connection: Connection,
    role_id: int,
    *,
    description: str | None,
    permissions: list[str] | None = None,
) -> None:
    connection.execute(
        text(
            "UPDATE roles SET description = :description, "
            "permissions = COALESCE(CAST(:permissions AS jsonb), permissions) WHERE id = :id"
        ),
        {
            "description": description,
            "permissions": None if permissions is None else json.dumps(permissions),
            "id": role_id,
        },
    )


def _tombstone(connection: Connection, role_id: int) -> None:
    connection.execute(
        text("UPDATE roles SET deleted_at = timezone('UTC', now()) WHERE id = :id"),
        {"id": role_id},
    )


def _custom(connection: Connection, farm_id: int, name: str, permissions: list[str]) -> int:
    return int(
        connection.execute(
            text(
                "INSERT INTO roles (farm_id, code, name, description, permissions) "
                "VALUES (:farm, NULL, :name, NULL, CAST(:permissions AS jsonb)) RETURNING id"
            ),
            {"farm": farm_id, "name": name, "permissions": json.dumps(permissions)},
        ).scalar_one()
    )


def _event(connection: Connection, targets: dict[str, object]) -> None:
    connection.execute(
        text(
            "INSERT INTO security_events (event, summary, targets) "
            "VALUES (:event, 'planted by the independent test', CAST(:targets AS jsonb))"
        ),
        {"event": EVENT, "targets": json.dumps(targets)},
    )


async def _farms(client: httpx.AsyncClient, *labels: str) -> dict[str, int]:
    owner = await owner_with_farm(client, farm_name=f"{labels[0]} farm")
    farms = {labels[0]: int(owner["X-Farm-Id"])}
    for label in labels[1:]:
        farms[label] = int((await create_farm(client, owner, f"{label} farm"))["X-Farm-Id"])
    return farms


@pytest.fixture()
def migration_log(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    with caplog.at_level(logging.INFO, logger="alembic.runtime.migration"):
        yield caplog


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "alembic.runtime.migration" and record.levelno == logging.WARNING
    ]


def _naming(warnings: list[str], role_id: int) -> list[str]:
    return [message for message in warnings if f" role {role_id} " in message]


# ---------------------------------------------------------------------------
# The realistic path: a farm seeded before duties-08 takes both revisions
# ---------------------------------------------------------------------------


async def test_a_farm_seeded_before_duties_08_ends_with_truthful_texts_after_both_revisions(
    client: httpx.AsyncClient, migration_log: pytest.LogCaptureFixture
) -> None:
    farms = await _farms(client, "plain", "feeding", "first_days", "first_days_kidding", "owner")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    f"{label}_{code}": _role(sync, farm, code)
                    for label, farm in farms.items()
                    for code in ("MOVER", "VET")
                }
                # Every farm as the release before duties-08 left it.
                for label in farms:
                    _set(
                        sync, ids[f"{label}_MOVER"], description=OLD_MOVER, permissions=PRE_08_MOVER
                    )
                    _set(sync, ids[f"{label}_VET"], description=OLD_VET, permissions=PRE_08_VET)
                # The owner made this farm's Mover hand out feed too.
                _set(
                    sync,
                    ids["feeding_MOVER"],
                    description=OLD_MOVER,
                    permissions=[*PRE_08_MOVER, "feeding.view", "feeding.manage"],
                )
                # Seeded in the first three days: the Vet text named no
                # kiddings and the bundle held no kidding rights.
                _set(
                    sync,
                    ids["first_days_VET"],
                    description=OLD_VET_ORIGINAL,
                    permissions=FIRST_VET,
                )
                # Same, but the owner later gave the Vet the kidding rights.
                _set(
                    sync,
                    ids["first_days_kidding_VET"],
                    description=OLD_VET_ORIGINAL,
                    permissions=PRE_08_VET,
                )
                # The owner's own words.
                _set(sync, ids["owner_MOVER"], description="Shifts goats between pens")
                _set(sync, ids["owner_VET"], description="Dr. Reddy, Tuesdays")
                # A supervisor the owner made a delegated team admin with the
                # old Mover bundle: duties-08's grants put Movers and Vets out
                # of his reach.
                ids["supervisor"] = _custom(
                    sync, farms["plain"], "Shed supervisor", [*PRE_08_MOVER, "team.manage"]
                )
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_rows)
            await connection.run_sync(_grant)
            granted = await connection.run_sync(_rows)
            await connection.run_sync(_up)
            after = await connection.run_sync(_rows)
            events = await connection.run_sync(_events)
        finally:
            await transaction.rollback()

    rewritten = {
        "plain_MOVER": NEW_MOVER,
        "plain_VET": NEW_VET,
        "feeding_MOVER": NEW_MOVER,
        "feeding_VET": NEW_VET,
        "first_days_MOVER": NEW_MOVER,
        "first_days_kidding_MOVER": NEW_MOVER,
        "first_days_kidding_VET": NEW_VET,
    }
    for key, new_text in rewritten.items():
        description, permissions, revision, _tomb = after[ids[key]]
        assert description == new_text, key
        # One bump for the grant, one for the text; the text revision changes
        # no permission.
        assert revision == before[ids[key]][2] + 2, key
        assert permissions == granted[ids[key]][1], key
    # The first-days Vet got purchases.view from the grant revision, but it
    # still cannot record kiddings: the new text would claim them, so its
    # old (true) text stays and only the grant bumped it.
    assert after[ids["first_days_VET"]][0] == OLD_VET_ORIGINAL
    assert after[ids["first_days_VET"]][2] == before[ids["first_days_VET"]][2] + 1
    assert "purchases.view" in after[ids["first_days_VET"]][1]
    # The owner's words stay; only the grant touched those rows.
    assert after[ids["owner_MOVER"]][0] == "Shifts goats between pens"
    assert after[ids["owner_VET"]][0] == "Dr. Reddy, Tuesdays"
    assert after[ids["owner_MOVER"]][2] == granted[ids["owner_MOVER"]][2]
    # The supervisor (a custom role) is warned about, never changed.
    assert after[ids["supervisor"]] == before[ids["supervisor"]]

    # Exactly one event per rewritten role, naming its own farm.
    farm_of = {
        ids[f"{label}_{code}"]: farm for label, farm in farms.items() for code in ("MOVER", "VET")
    }
    assert [event for _id, event, _targets in events] == [EVENT] * len(rewritten)
    named = sorted(json_int(targets["role_id"]) for _id, _event, targets in events)
    assert named == sorted(ids[key] for key in rewritten)
    for _id, _event, targets in events:
        role_id = json_int(targets["role_id"])
        assert targets["farm_id"] == farm_of[role_id]
        assert targets["revision"] == after[role_id][2]
        assert targets["removed_permissions"] == []
        assert targets["granted_permissions"] == []
        assert targets["migration"] == REVISION
        assert targets["direction"] == "upgrade"

    warnings = _warnings(migration_log)
    [feeding] = _naming(warnings, ids["feeding_MOVER"])
    assert FEEDING_MOVER_WARNING in feeding
    assert f"farm {farms['feeding']} " in feeding
    [supervisor] = _naming(warnings, ids["supervisor"])
    assert f"{ADMIN_WARNING} Movers or Vets" in supervisor
    # Nobody else is named.
    named_roles: set[int] = set()
    for message in warnings:
        match = re.search(r" role (\d+) ", message)
        if match is not None:
            named_roles.add(int(match.group(1)))
    assert named_roles == {ids["feeding_MOVER"], ids["supervisor"]}


# ---------------------------------------------------------------------------
# Near misses and other codes
# ---------------------------------------------------------------------------

MOVER_NEAR_MISSES = [
    OLD_MOVER + " ",
    " " + OLD_MOVER,
    OLD_MOVER.lower(),
    OLD_MOVER.rstrip("."),
    OLD_MOVER.replace("; ", ";  "),
    OLD_VET,
    "",
]
VET_NEAR_MISSES = [
    OLD_VET + " ",
    OLD_VET.upper(),
    OLD_VET_ORIGINAL.rstrip("."),
    OLD_VET.replace("kiddings", "kidding"),
    OLD_VET + "\n",
    OLD_MOVER,
    "",
]


async def test_near_miss_texts_and_other_preset_codes_are_left_alone(
    client: httpx.AsyncClient,
) -> None:
    labels = [f"near{index}" for index in range(len(MOVER_NEAR_MISSES))]
    farms = await _farms(client, *labels)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> None:
                for index, label in enumerate(labels):
                    farm = farms[label]
                    _set(sync, _role(sync, farm, "MOVER"), description=MOVER_NEAR_MISSES[index])
                    _set(sync, _role(sync, farm, "VET"), description=VET_NEAR_MISSES[index])
                # Every other preset carrying an old Mover or Vet text: none of
                # them is a Mover or a Vet, whatever its text says.
                farm = farms[labels[0]]
                for index, code in enumerate(
                    ("MANAGER", "BUYER", "FEEDER", "CLEANER", "CLEANER_MANAGER", "ACCOUNTANT")
                ):
                    old = (OLD_MOVER, OLD_VET, OLD_VET_ORIGINAL)[index % 3]
                    _set(sync, _role(sync, farm, code), description=old, permissions=[*VET, *MOVER])
                viewer = _role(sync, farms[labels[1]], "VIEWER")
                _set(sync, viewer, description=OLD_MOVER, permissions=[*VET, *MOVER])

            await connection.run_sync(arrange)
            before = await connection.run_sync(_rows)
            await connection.run_sync(_up)
            assert await connection.run_sync(_rows) == before
            assert await connection.run_sync(_events) == []
        finally:
            await transaction.rollback()


async def test_the_first_vet_text_moves_only_when_the_vet_holds_both_new_claims(
    client: httpx.AsyncClient,
) -> None:
    """The first Vet text named neither kiddings nor the quarantine protocol;
    the new text names both, so the Vet must hold kidding.manage AND
    purchases.view. The later Vet text already named kiddings, so it moves on
    purchases.view alone."""
    farms = await _farms(client, "no_batches", "no_kidding", "kidding_view_only", "both", "later")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {label: _role(sync, farm, "VET") for label, farm in farms.items()}
                _set(sync, ids["no_batches"], description=OLD_VET_ORIGINAL, permissions=PRE_08_VET)
                _set(
                    sync,
                    ids["no_kidding"],
                    description=OLD_VET_ORIGINAL,
                    permissions=[*FIRST_VET, "purchases.view"],
                )
                _set(
                    sync,
                    ids["kidding_view_only"],
                    description=OLD_VET_ORIGINAL,
                    permissions=[*FIRST_VET, "kidding.view", "purchases.view"],
                )
                _set(sync, ids["both"], description=OLD_VET_ORIGINAL, permissions=VET)
                _set(
                    sync,
                    ids["later"],
                    description=OLD_VET,
                    permissions=[*FIRST_VET, "purchases.view"],
                )
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_rows)
            await connection.run_sync(_up)
            after = await connection.run_sync(_rows)
            events = await connection.run_sync(_events)
        finally:
            await transaction.rollback()

    for key in ("no_batches", "no_kidding", "kidding_view_only"):
        assert after[ids[key]] == before[ids[key]], key
    for key in ("both", "later"):
        assert after[ids[key]][0] == NEW_VET, key
        assert after[ids[key]][2] == before[ids[key]][2] + 1, key
    assert sorted(json_int(targets["role_id"]) for _i, _e, targets in events) == sorted(
        [ids["both"], ids["later"]]
    )


# ---------------------------------------------------------------------------
# The evidence rows
# ---------------------------------------------------------------------------


async def test_the_events_are_farm_scoped_typed_and_appended_after_older_ledger_rows(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(client, "north", "south")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    f"{label}_{code}": _role(sync, farm, code)
                    for label, farm in farms.items()
                    for code in ("MOVER", "VET")
                }
                for label in farms:
                    _set(sync, ids[f"{label}_MOVER"], description=OLD_MOVER)
                    _set(sync, ids[f"{label}_VET"], description=OLD_VET)
                # Older evidence, including another migration's event naming
                # one of these roles: it is history and stays as written.
                sync.execute(
                    text(
                        "INSERT INTO security_events (event, summary, targets) VALUES "
                        "('team.role.update', 'owner saved a role', CAST(:t AS jsonb))"
                    ),
                    {"t": json.dumps({"farm_id": farms["north"], "role_id": ids["north_MOVER"]})},
                )
                _event(
                    sync,
                    {
                        "farm_id": farms["south"],
                        "role_id": ids["south_VET"],
                        "migration": "e9c4a7f2b5d3",
                        "direction": "upgrade",
                        "removed_permissions": ["finance.view"],
                    },
                )
                return ids

            ids = await connection.run_sync(arrange)
            older = await connection.run_sync(_events)
            await connection.run_sync(_up)
            events = await connection.run_sync(_events)
            # Every new event names a role of the farm it names, at the role's
            # current revision and code.
            mismatched = (
                await connection.execute(
                    text(
                        "SELECT count(*) FROM security_events AS e "
                        "JOIN roles AS r ON r.id = (e.targets ->> 'role_id')::int "
                        "WHERE e.event = :event AND e.targets ->> 'migration' = :rev "
                        "AND (r.farm_id <> (e.targets ->> 'farm_id')::int "
                        "     OR r.revision <> (e.targets ->> 'revision')::int "
                        "     OR r.code <> e.targets ->> 'role_code')"
                    ),
                    {"event": EVENT, "rev": REVISION},
                )
            ).scalar_one()
        finally:
            await transaction.rollback()

    assert events[: len(older)] == older
    new = events[len(older) :]
    assert len(new) == 4
    assert min(event_id for event_id, _e, _t in new) > max(event_id for event_id, _e, _t in older)
    assert mismatched == 0
    for _id, event, targets in new:
        assert event == EVENT
        # The Team page notice reader (ui-bug-01) takes only JSON integers.
        for key in ("farm_id", "role_id", "revision"):
            value = targets[key]
            assert isinstance(value, int) and not isinstance(value, bool), (key, value)
        assert targets["role_code"] in {"MOVER", "VET"}
    assert {(t["farm_id"], t["role_id"]) for _i, _e, t in new} == {
        (farms[label], ids[f"{label}_{code}"]) for label in farms for code in ("MOVER", "VET")
    }


# ---------------------------------------------------------------------------
# The downgrade
# ---------------------------------------------------------------------------


async def test_the_downgrade_reverts_only_live_rows_this_revision_rewrote(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(client, "migrated", "foreign", "tombstoned", "wrong_direction", "re_typed")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {label: _role(sync, farm, "MOVER") for label, farm in farms.items()}
                for label in ("migrated", "tombstoned", "re_typed"):
                    _set(sync, ids[label], description=OLD_MOVER)
                return ids

            ids = await connection.run_sync(arrange)
            await connection.run_sync(_up)

            def after_upgrade(sync: Connection) -> None:
                # Seeded with the new text, but another migration's event names it.
                _event(
                    sync,
                    {
                        "farm_id": farms["foreign"],
                        "role_id": ids["foreign"],
                        "migration": "e9c4a7f2b5d3",
                        "direction": "upgrade",
                    },
                )
                # This revision's id, but not an upgrade event.
                _event(
                    sync,
                    {
                        "farm_id": farms["wrong_direction"],
                        "role_id": ids["wrong_direction"],
                        "migration": REVISION,
                        "direction": "downgrade",
                    },
                )
                # A rewritten Mover the owner deleted after the upgrade.
                _tombstone(sync, ids["tombstoned"])
                # The owner retyped the new text himself: still the new text.
                _set(sync, ids["re_typed"], description=NEW_MOVER)

            await connection.run_sync(after_upgrade)
            upgraded = await connection.run_sync(_rows)
            events = await connection.run_sync(_events)
            await connection.run_sync(_down)
            downgraded = await connection.run_sync(_rows)
            assert await connection.run_sync(_events) == events
        finally:
            await transaction.rollback()

    expected = dict(upgraded)
    for key in ("migrated", "re_typed"):
        description, permissions, revision, tombstoned = upgraded[ids[key]]
        assert description == NEW_MOVER
        expected[ids[key]] = (OLD_MOVER, permissions, revision + 1, tombstoned)
    assert downgraded == expected
    assert downgraded[ids["foreign"]][0] == NEW_MOVER
    assert downgraded[ids["wrong_direction"]][0] == NEW_MOVER
    assert downgraded[ids["tombstoned"]][0] == NEW_MOVER


def _render(*args: str) -> str:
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


async def test_the_rendered_downgrade_matches_the_online_downgrade(
    client: httpx.AsyncClient,
) -> None:
    down = _render("downgrade", f"{REVISION}:{PARENT}")
    [statement] = re.findall(r"^UPDATE roles AS r\n.*?;$", down, flags=re.MULTILINE | re.DOTALL)
    farms = await _farms(client, "old", "fresh")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    f"{label}_{code}": _role(sync, farm, code)
                    for label, farm in farms.items()
                    for code in ("MOVER", "VET")
                }
                _set(sync, ids["old_MOVER"], description=OLD_MOVER)
                _set(sync, ids["old_VET"], description=OLD_VET_ORIGINAL)
                return ids

            ids = await connection.run_sync(arrange)
            await connection.run_sync(_up)
            upgraded = await connection.run_sync(_rows)
            savepoint = await connection.begin_nested()
            await connection.run_sync(_down)
            online = await connection.run_sync(_rows)
            await savepoint.rollback()
            assert await connection.run_sync(_rows) == upgraded
            await connection.exec_driver_sql(statement)
            offline = await connection.run_sync(_rows)
            # Re-applying the rendered statement changes nothing more.
            await connection.exec_driver_sql(statement)
            assert await connection.run_sync(_rows) == offline
        finally:
            await transaction.rollback()

    assert offline == online
    assert online[ids["old_MOVER"]][0] == OLD_MOVER
    assert online[ids["old_VET"]][0] == OLD_VET
    assert online[ids["fresh_MOVER"]] == upgraded[ids["fresh_MOVER"]]
    assert online[ids["fresh_VET"]] == upgraded[ids["fresh_VET"]]


# ---------------------------------------------------------------------------
# The delegated-admin warning against the API's own guard (the Vet half)
# ---------------------------------------------------------------------------


async def _team(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, object]:
    response = await client.get("/api/team", headers=owner)
    assert response.status_code == 200, response.text
    return json_object(response.json())


async def _role_ids(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, int]:
    roles = json_objects((await _team(client, owner))["roles"])
    return {str(role["code"]): json_int(role["id"]) for role in roles if role["code"] is not None}


async def _add_worker(
    client: httpx.AsyncClient, owner: dict[str, str], email: str, role_id: int
) -> int:
    created = await client.post(
        "/api/team/workers",
        json={
            "name": email.split("@")[0],
            "email": email,
            "password": WORKER_PW,
            "role_id": role_id,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return json_int(created.json()["id"])


async def _add_role(
    client: httpx.AsyncClient, owner: dict[str, str], name: str, permissions: list[str]
) -> int:
    created = await client.post(
        "/api/team/roles", json={"name": name, "permissions": permissions}, headers=owner
    )
    assert created.status_code == 201, created.text
    return json_int(created.json()["id"])


async def test_the_admin_warning_names_exactly_the_supervisors_the_api_refuses_for_vets(
    client: httpx.AsyncClient, migration_log: pytest.LogCaptureFixture
) -> None:
    owner = await owner_with_farm(client)
    presets = await _role_ids(client, owner)
    union = sorted({*MOVER, *VET})
    # Holds the whole Mover and Vet bundles except the quarantine batch view.
    intake = await _add_role(
        client,
        owner,
        "Intake supervisor",
        [*[p for p in union if p != "purchases.view"], "team.manage"],
    )
    head = await _add_role(client, owner, "Head supervisor", [*union, "team.manage"])
    await _add_worker(client, owner, "intake@farm.in", intake)
    await _add_worker(client, owner, "head@farm.in", head)
    cleaner = await _add_worker(client, owner, "cleaner-fu02@farm.in", presets["CLEANER"])

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            before = await connection.run_sync(_rows)
            await connection.run_sync(_up)
            assert await connection.run_sync(_rows) == before
        finally:
            await transaction.rollback()

    warnings = _warnings(migration_log)
    [intake_warning] = _naming(warnings, intake)
    assert f"{ADMIN_WARNING} Vets " in intake_warning
    assert "Movers" not in intake_warning
    assert "purchases.view" in intake_warning and "animals.weight" not in intake_warning
    assert _naming(warnings, head) == []

    farm = {"X-Farm-Id": owner["X-Farm-Id"]}
    intake_headers = (await provisioned_worker_login(client, "intake@farm.in", WORKER_PW))[0] | farm
    head_headers = (await provisioned_worker_login(client, "head@farm.in", WORKER_PW))[0] | farm

    # What the warning says: this supervisor still manages Movers ...
    to_mover = await client.post(
        f"/api/team/workers/{cleaner}/role",
        json={"role_id": presets["MOVER"]},
        headers=intake_headers,
    )
    assert to_mover.status_code == 200, to_mover.text
    # ... but no longer Vets: the API refuses with the documented reason.
    to_vet = await client.post(
        f"/api/team/workers/{cleaner}/role",
        json={"role_id": presets["VET"]},
        headers=intake_headers,
    )
    assert to_vet.status_code == 403, to_vet.text
    assert to_vet.json()["detail"] == ROLE_SCOPE_REASON
    # The supervisor the warning leaves out manages both.
    allowed = await client.post(
        f"/api/team/workers/{cleaner}/role", json={"role_id": presets["VET"]}, headers=head_headers
    )
    assert allowed.status_code == 200, allowed.text
    # Now a Vet: the intake supervisor cannot even deactivate him.
    refused = await client.put(
        f"/api/team/workers/{cleaner}/status", json={"is_active": False}, headers=intake_headers
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == ROLE_SCOPE_REASON


# ---------------------------------------------------------------------------
# The Team page after a committed upgrade
# ---------------------------------------------------------------------------


async def test_after_a_committed_upgrade_the_owner_saves_with_the_new_revision_and_a_rerun_is_quiet(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    async with get_engine().begin() as connection:

        def arrange(sync: Connection) -> None:
            _set(sync, _role(sync, farm_id, "MOVER"), description=OLD_MOVER)
            _set(sync, _role(sync, farm_id, "VET"), description=OLD_VET)

        await connection.run_sync(arrange)
    stale = {
        str(role["code"]): role
        for role in json_objects((await _team(client, owner))["roles"])
        if role["code"] in ("MOVER", "VET")
    }
    async with get_engine().begin() as connection:
        await connection.run_sync(_up)

    fresh = {
        str(role["code"]): role
        for role in json_objects((await _team(client, owner))["roles"])
        if role["code"] in ("MOVER", "VET")
    }
    assert fresh["MOVER"]["description"] == NEW_MOVER
    assert fresh["VET"]["description"] == NEW_VET
    for code in ("MOVER", "VET"):
        assert fresh[code]["permissions"] == stale[code]["permissions"]
        assert fresh[code]["name"] == stale[code]["name"]
        assert json_int(fresh[code]["revision"]) == json_int(stale[code]["revision"]) + 1

    # The owner's next save, from the page he loaded after the upgrade, works.
    saved = await client.put(
        f"/api/team/roles/{fresh['VET']['id']}",
        json={
            "name": fresh["VET"]["name"],
            "description": "Dr. Reddy: vaccines, scans, kiddings, quarantine",
            "permissions": fresh["VET"]["permissions"],
            "expected_revision": fresh["VET"]["revision"],
        },
        headers=owner,
    )
    assert saved.status_code == 200, saved.text

    async with get_engine().begin() as connection:
        events_before = await connection.run_sync(_events)
        rows_before = await connection.run_sync(_rows)
        await connection.run_sync(_up)
        assert await connection.run_sync(_rows) == rows_before
        assert await connection.run_sync(_events) == events_before
    migrated = [t for _i, event, t in events_before if event == EVENT]
    assert sorted(json_int(t["role_id"]) for t in migrated) == sorted(
        json_int(fresh[code]["id"]) for code in ("MOVER", "VET")
    )
    final = {
        str(role["code"]): role
        for role in json_objects((await _team(client, owner))["roles"])
        if role["code"] in ("MOVER", "VET")
    }
    assert final["VET"]["description"] == "Dr. Reddy: vaccines, scans, kiddings, quarantine"


# ---------------------------------------------------------------------------
# The operator sees the warnings through the real CLI
# ---------------------------------------------------------------------------


async def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result


async def test_the_cli_upgrade_prints_each_warning_for_the_operator(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await get_engine().dispose()
    try:
        await _cli("downgrade", PARENT)
        async with get_engine().begin() as connection:

            def arrange(sync: Connection) -> dict[str, int]:
                mover = _role(sync, farm_id, "MOVER")
                vet = _role(sync, farm_id, "VET")
                _set(
                    sync,
                    mover,
                    description=OLD_MOVER,
                    permissions=[*MOVER, "feeding.view", "feeding.manage"],
                )
                _set(sync, vet, description=OLD_VET)
                admin = _custom(sync, farm_id, "Gate keeper", [*PRE_08_MOVER, "team.manage"])
                return {"mover": mover, "vet": vet, "admin": admin}

            ids = await connection.run_sync(arrange)
        await get_engine().dispose()
        upgraded = await _cli("upgrade", "head")
        log = upgraded.stderr
        async with get_engine().connect() as connection:
            rows = await connection.run_sync(_rows)
    finally:
        await get_engine().dispose()
        await _cli("upgrade", "head")
        await get_engine().dispose()

    assert rows[ids["mover"]][0] == NEW_MOVER
    assert rows[ids["vet"]][0] == NEW_VET
    lines = [line for line in log.splitlines() if "duties-fu-02" in line]
    feeding = [line for line in lines if f"farm {farm_id} role {ids['mover']} " in line]
    assert len(feeding) == 1, log
    assert feeding[0].startswith("WARNI [alembic.runtime.migration]"), feeding[0]
    assert FEEDING_MOVER_WARNING in feeding[0]
    admin = [line for line in lines if f"farm {farm_id} role {ids['admin']} " in line]
    assert len(admin) == 1, log
    assert admin[0].startswith("WARNI [alembic.runtime.migration]"), admin[0]
    assert f"{ADMIN_WARNING} Movers or Vets" in admin[0]
    assert any(
        "rewrote the old preset text on 1 live MOVER and 1 live VET" in line for line in lines
    )


# ---------------------------------------------------------------------------
# Comment only, and the presets the migration writes
# ---------------------------------------------------------------------------


def test_the_kidding_watch_change_is_a_comment_and_the_preset_bundles_are_unchanged() -> None:
    assert TASK_CATEGORY_CONTEXT_PERMISSIONS["KIDDING_WATCH"] == frozenset()
    assert TASK_CATEGORY_CONTEXT_PERMISSIONS["HEAT_WATCH"] == frozenset()
    presets = {preset["code"]: preset for preset in ROLE_PRESETS}
    assert presets["MOVER"]["permissions"] == MOVER
    assert presets["VET"]["permissions"] == VET
    # The texts the migration writes are what a new farm is seeded with, and
    # each fits the column.
    migration = _load(MIGRATION_FILE, "independent_texts")
    assert {
        "MOVER": presets["MOVER"]["description"],
        "VET": presets["VET"]["description"],
    } == migration.NEW_DESCRIPTIONS
    assert all(len(value) <= 255 for value in migration.NEW_DESCRIPTIONS.values())


def test_the_release_note_sits_under_the_upgrade_notes() -> None:
    doc = (BACKEND_DIR.parent / "docs" / "deployment.md").read_text()
    upgrade_notes = doc.split("\n## Upgrade notes\n", 1)[1].split("\n## ", 1)[0]
    assert "### Animal Mover and Veterinarian roles (duties-fu-02)" in upgrade_notes
    assert REVISION in upgrade_notes
