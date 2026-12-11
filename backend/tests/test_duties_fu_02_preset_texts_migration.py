"""duties-fu-02: the data revision d7f9b1c3e5a8 (duties-08 rollout follow-through).

duties-08 gave the Animal Mover animals.weight (the monthly weighing round)
and the Veterinarian purchases.view (the 45-day quarantine protocol). Its
data revision 7c3a5e9b1d24 rewrote only permissions, so a farm seeded before
it still shows the old preset texts, which leave those duties out. This
revision:

* gives every live MOVER / VET role whose description is still exactly a text
  an earlier release seeded the current seeded text, with one revision bump
  and one append-only team.role.preset_migrated event per changed role
  (removed_permissions [] and granted_permissions []: only the text moved);
  only where the role holds what the new text adds (a Mover that records
  weights, a Vet that can open purchase batches), so the text stays true;
* leaves an owner's own words, a NULL text, tombstoned rows, custom roles and
  every other preset alone, and a rerun changes nothing;
* logs a WARNING (and changes nothing) for a live Mover that also feeds, and
  for a delegated team admin who can no longer manage Movers or Vets;
* on the way down gives back the last old text only on a row this migration
  rewrote that still carries the new text.
"""

from __future__ import annotations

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
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from app.db import get_engine
from app.permissions import ROLE_PRESETS
from tests.conftest import BACKEND_DIR, create_farm, owner_with_farm
from tests.test_ui_bug_03_feeding_rations import _alembic, _direct, _stale_roles

REVISION = "d7f9b1c3e5a8"
PARENT = "c5e7f9b1d3a6"
MIGRATION_FILE = "d7f9b1c3e5a8_mover_vet_preset_texts.py"
LEDGER_REVISION = "fa1b2c3d4e5f"
EVENT = "team.role.preset_migrated"
WORKER_PW = "workerpass123"
ROLE_SCOPE_REASON = "You can only manage workers and roles within your own permissions."

# The texts every release seeded, frozen from git history (git log -S on
# backend/app/permissions.py): the Mover text from the first commit to
# duties-08 (1c38d1da), the Vet text of the first commit (44df6391) and the
# one ed69f361 added kiddings to, used until duties-08.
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

# The preset bundles as duties-08 left them (permissions.py).
MOVER_PERMISSIONS = [
    "dashboard.view",
    "animals.view",
    "animals.move",
    "animals.weight",
    "buckets.view",
    "tasks.view",
    "tasks.complete",
]
VET_PERMISSIONS = [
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

# code, name, description, permissions, revision, tombstoned
RoleRow = tuple[str | None, str, str | None, list[str], int, bool]
Event = tuple[str, str, dict[str, object]]


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("duties_fu_02_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _snapshot(connection: Connection) -> dict[int, RoleRow]:
    out: dict[int, RoleRow] = {}
    for role_id, code, name, description, permissions, revision, tombstoned in connection.execute(
        text(
            "SELECT id, code, name, description, permissions, revision, "
            "deleted_at IS NOT NULL FROM roles"
        )
    ):
        decoded = json.loads(permissions) if isinstance(permissions, str) else permissions
        out[int(role_id)] = (
            code,
            str(name),
            description,
            list(decoded),
            int(revision),
            bool(tombstoned),
        )
    return out


def _events(connection: Connection) -> list[Event]:
    out: list[Event] = []
    for event, summary, targets in connection.execute(
        text("SELECT event, summary, targets FROM security_events ORDER BY id")
    ):
        decoded = json.loads(targets) if isinstance(targets, str) else targets
        assert isinstance(decoded, dict)
        out.append((str(event), str(summary), decoded))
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
    tombstoned: bool = False,
) -> None:
    connection.execute(
        text(
            "UPDATE roles SET description = :description, "
            "permissions = COALESCE(CAST(:permissions AS jsonb), permissions), "
            "deleted_at = CASE WHEN :tombstoned THEN timezone('UTC', now()) END "
            "WHERE id = :id"
        ),
        {
            "description": description,
            "permissions": None if permissions is None else json.dumps(permissions),
            "tombstoned": tombstoned,
            "id": role_id,
        },
    )


def _custom(connection: Connection, farm_id: int, name: str, permissions: list[str]) -> int:
    return int(
        connection.execute(
            text(
                "INSERT INTO roles (farm_id, code, name, description, permissions) "
                "VALUES (:farm, NULL, :name, :description, CAST(:permissions AS jsonb)) "
                "RETURNING id"
            ),
            {
                "farm": farm_id,
                "name": name,
                # A custom role that copied the old Mover text is still not a Mover.
                "description": OLD_MOVER,
                "permissions": json.dumps(permissions),
            },
        ).scalar_one()
    )


def _expected_event(row: RoleRow, role_id: int, farm_id: int) -> dict[str, object]:
    return {
        "farm_id": farm_id,
        "role_id": role_id,
        "role_code": row[0],
        "revision": row[4],
        "migration": REVISION,
        "direction": "upgrade",
        "removed_permissions": [],
        "granted_permissions": [],
        "description_updated": True,
    }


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


def test_the_revision_chains_onto_the_head_after_the_ledger() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    assert migration.EVENT == EVENT
    script = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    # The events go into security_events, which an ancestor revision creates.
    assert LEDGER_REVISION in {rev.revision for rev in script.iterate_revisions(REVISION, "base")}


def test_the_frozen_texts_are_the_seeded_ones() -> None:
    """The migration writes exactly what a new farm is seeded with, and only
    over texts an earlier release seeded."""
    migration = _load_migration()
    presets = {preset["code"]: preset for preset in ROLE_PRESETS}
    assert presets["MOVER"]["description"] == NEW_MOVER
    assert presets["VET"]["description"] == NEW_VET
    assert migration.NEW_DESCRIPTIONS == {"MOVER": NEW_MOVER, "VET": NEW_VET}
    assert {(code, old) for code, old, _required in migration.REWRITES} == {
        ("MOVER", OLD_MOVER),
        ("VET", OLD_VET_ORIGINAL),
        ("VET", OLD_VET),
    }
    assert migration.LAST_OLD_DESCRIPTIONS == {"MOVER": OLD_MOVER, "VET": OLD_VET}
    # What each rewrite adds to the text, the role must hold.
    assert {old: set(required) for _code, old, required in migration.REWRITES} == {
        OLD_MOVER: {"animals.weight"},
        OLD_VET_ORIGINAL: {"kidding.manage", "purchases.view"},
        OLD_VET: {"purchases.view"},
    }


async def _farms(client: httpx.AsyncClient, *labels: str) -> dict[str, int]:
    owner = await owner_with_farm(client, farm_name=f"{labels[0]} farm")
    farms = {labels[0]: int(owner["X-Farm-Id"])}
    for label in labels[1:]:
        farms[label] = int((await create_farm(client, owner, f"{label} farm"))["X-Farm-Id"])
    return farms


async def test_old_texts_become_the_new_texts_with_one_event_per_role(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(
        client, "old", "original", "owner", "tombstoned", "fresh", "unweighed", "unquarantined"
    )
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    f"{label}_{code}": _role(sync, farm, code)
                    for label, farm in farms.items()
                    for code in ("MOVER", "VET", "FEEDER")
                }
                # A farm seeded before duties-08 (permissions granted by 7c3a5e9b1d24).
                _set(sync, ids["old_MOVER"], description=OLD_MOVER)
                _set(sync, ids["old_VET"], description=OLD_VET)
                # Seeded in the first days, before the Vet text named kiddings.
                _set(sync, ids["original_VET"], description=OLD_VET_ORIGINAL)
                _set(sync, ids["original_MOVER"], description=OLD_MOVER)
                # The owner wrote his own Mover text and cleared the Vet's.
                _set(sync, ids["owner_MOVER"], description="Moves goats; weighs on the 1st")
                _set(sync, ids["owner_VET"], description=None)
                # Tombstoned rows authorize nothing and keep what they have.
                _set(sync, ids["tombstoned_MOVER"], description=OLD_MOVER, tombstoned=True)
                _set(sync, ids["tombstoned_VET"], description=OLD_VET, tombstoned=True)
                # The owner took the scale (Mover) and the batch view (Vet)
                # away again: the new text would claim a duty the role cannot do.
                for key in ("unweighed_MOVER", "unquarantined_MOVER"):
                    _set(
                        sync,
                        ids[key],
                        description=OLD_MOVER,
                        permissions=[p for p in MOVER_PERMISSIONS if p != "animals.weight"],
                    )
                _set(
                    sync,
                    ids["unquarantined_VET"],
                    description=OLD_VET,
                    permissions=[p for p in VET_PERMISSIONS if p != "purchases.view"],
                )
                # A Vet seeded with the first text that never got kidding
                # rights: the new text would add "kiddings" it cannot record.
                _set(
                    sync,
                    ids["unweighed_VET"],
                    description=OLD_VET_ORIGINAL,
                    permissions=[p for p in VET_PERMISSIONS if not p.startswith("kidding.")],
                )
                # A custom role carrying the old Mover text is not a Mover.
                ids["custom"] = _custom(sync, farms["old"], "Stock crew", MOVER_PERMISSIONS)
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_snapshot)
            assert await connection.run_sync(_events) == []

            await connection.run_sync(_run, "upgrade")
            after = await connection.run_sync(_snapshot)

            rewritten = {
                "old_MOVER": NEW_MOVER,
                "old_VET": NEW_VET,
                "original_MOVER": NEW_MOVER,
                "original_VET": NEW_VET,
            }
            expected = dict(before)
            for key, new_text in rewritten.items():
                code, name, _old, permissions, revision, tombstoned = before[ids[key]]
                expected[ids[key]] = (code, name, new_text, permissions, revision + 1, tombstoned)
            assert after == expected
            # The untouched cases, spelled out.
            for key in (
                "owner_MOVER",
                "owner_VET",
                "tombstoned_MOVER",
                "tombstoned_VET",
                "fresh_MOVER",
                "fresh_VET",
                "unweighed_MOVER",
                "unweighed_VET",
                "unquarantined_MOVER",
                "unquarantined_VET",
                "custom",
            ):
                assert after[ids[key]] == before[ids[key]], key
            assert after[ids["fresh_MOVER"]][2] == NEW_MOVER
            assert after[ids["owner_MOVER"]][2] == "Moves goats; weighs on the 1st"
            assert after[ids["owner_VET"]][2] is None

            # One append-only event per changed role, naming nothing removed
            # and nothing granted.
            events = await connection.run_sync(_events)
            assert {event for event, _summary, _targets in events} == {EVENT}
            assert all(summary.strip() for _event, summary, _targets in events)
            farm_of = {
                ids[f"{label}_{code}"]: farm
                for label, farm in farms.items()
                for code in ("MOVER", "VET")
            }
            assert sorted(
                (targets for _event, _summary, targets in events),
                key=lambda targets: (str(targets["farm_id"]), str(targets["role_id"])),
            ) == sorted(
                (
                    _expected_event(after[ids[key]], ids[key], farm_of[ids[key]])
                    for key in rewritten
                ),
                key=lambda targets: (str(targets["farm_id"]), str(targets["role_id"])),
            )

            # A rerun is a no-op: no second bump, no second event.
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_snapshot) == after
            assert await connection.run_sync(_events) == events
        finally:
            await transaction.rollback()


async def test_the_downgrade_restores_the_old_text_only_where_the_new_text_is_still_present(
    client: httpx.AsyncClient,
) -> None:
    farms = await _farms(client, "old", "original", "fresh")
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
                _set(sync, ids["old_VET"], description=OLD_VET)
                _set(sync, ids["original_VET"], description=OLD_VET_ORIGINAL)
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_snapshot)
            await connection.run_sync(_run, "upgrade")
            upgraded = await connection.run_sync(_snapshot)
            events = await connection.run_sync(_events)
            assert len(events) == 3

            # After the upgrade the owner re-describes the old farm's Vet.
            await connection.execute(
                text("UPDATE roles SET description = 'Our vet, Dr. Rao' WHERE id = :id"),
                {"id": ids["old_VET"]},
            )
            edited = await connection.run_sync(_snapshot)

            await connection.run_sync(_run, "downgrade")
            downgraded = await connection.run_sync(_snapshot)

            expected = dict(edited)

            def restored(key: str, old_text: str) -> None:
                code, name, _text, permissions, revision, tombstoned = edited[ids[key]]
                expected[ids[key]] = (code, name, old_text, permissions, revision + 1, tombstoned)

            restored("old_MOVER", OLD_MOVER)
            # The last old text, which the previous release's Vet carried.
            restored("original_VET", OLD_VET)
            assert downgraded == expected
            # The owner's words survive the rollback.
            assert downgraded[ids["old_VET"]][2] == "Our vet, Dr. Rao"
            # A role seeded with the new text was never rewritten by the
            # upgrade: the previous release seeds that same text, so it stays.
            assert downgraded[ids["fresh_MOVER"]] == before[ids["fresh_MOVER"]]
            assert downgraded[ids["fresh_VET"]] == before[ids["fresh_VET"]]
            assert downgraded[ids["fresh_MOVER"]][2] == NEW_MOVER
            # The way down writes no evidence.
            assert await connection.run_sync(_events) == events

            # A second downgrade changes nothing more.
            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_snapshot) == downgraded

            # Up again: the restored rows get the new text and a fresh event.
            await connection.run_sync(_run, "upgrade")
            again = await connection.run_sync(_snapshot)
            assert again[ids["old_MOVER"]][2] == NEW_MOVER
            assert again[ids["old_MOVER"]][4] == upgraded[ids["old_MOVER"]][4] + 2
            assert again[ids["original_VET"]][2] == NEW_VET
            assert again[ids["old_VET"]][2] == "Our vet, Dr. Rao"
            assert len(await connection.run_sync(_events)) == 5
        finally:
            await transaction.rollback()


async def test_a_mover_who_also_feeds_is_named_in_a_warning(
    client: httpx.AsyncClient, migration_log: pytest.LogCaptureFixture
) -> None:
    farms = await _farms(client, "feeding", "plain", "scale_less", "tombstoned")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {
                    f"{label}_{code}": _role(sync, farm, code)
                    for label, farm in farms.items()
                    for code in ("MOVER", "FEEDER")
                }
                feeding_mover = [*MOVER_PERMISSIONS, "feeding.view", "feeding.manage"]
                _set(sync, ids["feeding_MOVER"], description=NEW_MOVER, permissions=feeding_mover)
                # Feeds, but the owner already took the scale away.
                _set(
                    sync,
                    ids["scale_less_MOVER"],
                    description=NEW_MOVER,
                    permissions=[p for p in feeding_mover if p != "animals.weight"],
                )
                _set(
                    sync,
                    ids["tombstoned_MOVER"],
                    description=NEW_MOVER,
                    permissions=feeding_mover,
                    tombstoned=True,
                )
                # Not a Mover: decision 5 leaves the owner's own Feeder alone.
                _set(
                    sync,
                    ids["plain_FEEDER"],
                    description="Feeder + weighing",
                    permissions=[
                        "dashboard.view",
                        "feeding.view",
                        "feeding.manage",
                        "animals.view",
                        "animals.weight",
                        "tasks.view",
                        "tasks.complete",
                    ],
                )
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_snapshot)
            await connection.run_sync(_run, "upgrade")
            # Warnings only: no row and no event changes.
            assert await connection.run_sync(_snapshot) == before
            assert await connection.run_sync(_events) == []
        finally:
            await transaction.rollback()

    warnings = _warnings(migration_log)
    feeding = [message for message in warnings if FEEDING_MOVER_WARNING in message]
    assert len(feeding) == 1, warnings
    assert f"farm {farms['feeding']} role {ids['feeding_MOVER']}" in feeding[0]
    for key in ("plain_MOVER", "scale_less_MOVER", "tombstoned_MOVER", "plain_FEEDER"):
        assert not any(f"role {ids[key]} " in message for message in warnings), key


async def test_a_delegated_team_admin_without_the_grants_is_named_in_a_warning(
    client: httpx.AsyncClient, migration_log: pytest.LogCaptureFixture
) -> None:
    farms = await _farms(client, "admins", "buyer")
    old_mover = [p for p in MOVER_PERMISSIONS if p != "animals.weight"]
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                farm = farms["admins"]
                ids = {
                    # The supervisor duties-08's own test pins: old Mover rights
                    # plus team.manage.
                    "neither": _custom(sync, farm, "Shed supervisor", [*old_mover, "team.manage"]),
                    "no_vets": _custom(
                        sync, farm, "Herd supervisor", [*MOVER_PERMISSIONS, "team.manage"]
                    ),
                    "no_movers": _custom(
                        sync,
                        farm,
                        "Intake supervisor",
                        [*old_mover, "purchases.view", "team.manage"],
                    ),
                    "both": _custom(
                        sync,
                        farm,
                        "Head supervisor",
                        [*MOVER_PERMISSIONS, "purchases.view", "team.manage"],
                    ),
                    "no_team": _custom(sync, farm, "Helper", old_mover),
                    "tombstoned": _custom(sync, farm, "Old supervisor", ["team.manage"]),
                }
                sync.execute(
                    text("UPDATE roles SET deleted_at = timezone('UTC', now()) WHERE id = :id"),
                    {"id": ids["tombstoned"]},
                )
                # An owner-edited preset that manages the team is a delegated
                # admin too: _guard_role_scope does not look at the code.
                ids["buyer"] = _role(sync, farms["buyer"], "BUYER")
                sync.execute(
                    text(
                        "UPDATE roles SET permissions = permissions || "
                        "CAST('[\"team.manage\"]' AS jsonb) WHERE id = :id"
                    ),
                    {"id": ids["buyer"]},
                )
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_snapshot)
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_snapshot) == before
            assert await connection.run_sync(_events) == []
        finally:
            await transaction.rollback()

    warnings = _warnings(migration_log)

    def named(key: str) -> list[str]:
        return [message for message in warnings if f"role {ids[key]} " in message]

    [neither] = named("neither")
    assert f"farm {farms['admins']} role {ids['neither']} " in neither
    assert "this delegated team admin can no longer manage Movers or Vets" in neither
    assert "animals.weight" in neither and "purchases.view" in neither
    [no_vets] = named("no_vets")
    assert "this delegated team admin can no longer manage Vets" in no_vets
    assert "purchases.view" in no_vets and "animals.weight" not in no_vets
    [no_movers] = named("no_movers")
    assert "this delegated team admin can no longer manage Movers" in no_movers
    assert "Movers or Vets" not in no_movers
    [buyer] = named("buyer")
    assert f"farm {farms['buyer']} role {ids['buyer']} " in buyer
    assert "this delegated team admin can no longer manage Movers" in buyer
    for key in ("both", "no_team", "tombstoned"):
        assert named(key) == [], key


async def test_offline_sql_renders_both_directions_and_matches_the_online_upgrade(
    client: httpx.AsyncClient,
) -> None:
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
    for script in (up, down):
        assert "UPDATE roles" in script
        assert not re.search(r":[a-z_]+_\d\b|:event\b|:revision_id\b", script), script
    assert "INSERT INTO security_events" in up
    assert "INSERT INTO security_events" not in down
    [statement] = re.findall(r"^WITH changed AS .*?;$", up, flags=re.MULTILINE | re.DOTALL)

    farms = await _farms(client, "old")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:

            def arrange(sync: Connection) -> dict[str, int]:
                ids = {code: _role(sync, farms["old"], code) for code in ("MOVER", "VET")}
                _set(sync, ids["MOVER"], description=OLD_MOVER)
                _set(sync, ids["VET"], description=OLD_VET_ORIGINAL)
                return ids

            ids = await connection.run_sync(arrange)
            before = await connection.run_sync(_snapshot)
            await connection.exec_driver_sql(statement)
            after = await connection.run_sync(_snapshot)
            assert after[ids["MOVER"]][2] == NEW_MOVER
            assert after[ids["VET"]][2] == NEW_VET
            assert after[ids["MOVER"]][4] == before[ids["MOVER"]][4] + 1
            events = await connection.run_sync(_events)
            assert len(events) == 2
            assert all(targets["migration"] == REVISION for _e, _s, targets in events)
            # Re-applying the rendered script is a no-op too.
            await connection.exec_driver_sql(statement)
            assert await connection.run_sync(_snapshot) == after
            assert await connection.run_sync(_events) == events
        finally:
            await transaction.rollback()


async def test_through_alembic_the_team_page_shows_the_new_texts(
    client: httpx.AsyncClient,
) -> None:
    """On a farm seeded before duties-08, with a Mover and a Vet on the team:
    the owner's role form opened before the upgrade is refused (409) instead
    of writing the old text back, and the Team page then shows the texts that
    name the weighing round and the quarantine protocol."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    team = (await client.get("/api/team", headers=owner)).json()
    role_ids = {role["code"]: role["id"] for role in team["roles"]}
    for code in ("MOVER", "VET"):
        created = await client.post(
            "/api/team/workers",
            json={
                "name": code,
                "email": f"{code.lower()}-fu02@farm.in",
                "password": WORKER_PW,
                "role_id": role_ids[code],
            },
            headers=owner,
        )
        assert created.status_code == 201, created.text

    await get_engine().dispose()
    try:
        await _alembic("downgrade", PARENT)
        # The downgrade leaves the texts this farm was seeded with alone.
        stored = await _direct(
            "SELECT code, description FROM roles WHERE farm_id = $1 AND code IN ('MOVER', 'VET')",
            farm_id,
        )
        assert {row["code"]: row["description"] for row in stored} == {
            "MOVER": NEW_MOVER,
            "VET": NEW_VET,
        }
        # The farm as the release before duties-08 seeded it.
        for code, old_text in (("MOVER", OLD_MOVER), ("VET", OLD_VET)):
            await _direct(
                "UPDATE roles SET description = $1 WHERE farm_id = $2 AND code = $3",
                old_text,
                farm_id,
                code,
            )
        # Below a4c6e8f0b2d5 the current API needs role_preset_changes;
        # production repins the previous image before a downgrade
        # (docs/deployment.md).
        roles = await _stale_roles(farm_id)
        stale = {role["code"]: role for role in roles if role["code"] in ("MOVER", "VET")}
        assert stale["MOVER"]["description"] == OLD_MOVER
        await get_engine().dispose()

        await _alembic("upgrade", "head")
        version = await _direct("SELECT version_num FROM alembic_version")
        heads = ScriptDirectory(str(BACKEND_DIR / "alembic")).get_heads()
        assert [row["version_num"] for row in version] == heads

        roles = (await client.get("/api/team", headers=owner)).json()["roles"]
        fresh = {role["code"]: role for role in roles if role["code"] in ("MOVER", "VET")}
        assert fresh["MOVER"]["description"] == NEW_MOVER
        assert fresh["VET"]["description"] == NEW_VET
        for code in ("MOVER", "VET"):
            assert fresh[code]["revision"] == stale[code]["revision"] + 1
            assert fresh[code]["permissions"] == stale[code]["permissions"]
        stale_save = await client.put(
            f"/api/team/roles/{stale['MOVER']['id']}",
            json={
                "name": stale["MOVER"]["name"],
                "description": stale["MOVER"]["description"],
                "permissions": stale["MOVER"]["permissions"],
                "expected_revision": stale["MOVER"]["revision"],
            },
            headers=owner,
        )
        assert stale_save.status_code == 409, stale_save.text
        events = await _direct(
            "SELECT targets::text AS t FROM security_events WHERE event = $1 ORDER BY id", EVENT
        )
        assert sorted(
            (json.loads(row["t"])["role_code"], json.loads(row["t"])["role_id"]) for row in events
        ) == sorted([("MOVER", role_ids["MOVER"]), ("VET", role_ids["VET"])])
    finally:
        await get_engine().dispose()
        await _alembic("upgrade", "head")
        await get_engine().dispose()


def test_restore_floor_knows_the_new_revision() -> None:
    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


def _section(path: str, heading: str) -> str:
    doc = (BACKEND_DIR.parent / path).read_text()
    assert heading in doc, f"{heading!r} missing from {path}"
    return doc.split(heading, 1)[1].split("\n## ", 1)[0]


@pytest.mark.parametrize(
    ("path", "heading"),
    [
        ("docs/authentication.md", "## Permissions"),
        ("docs/deployment.md", "### Animal Mover and Veterinarian roles (duties-fu-02)"),
    ],
)
def test_the_docs_tell_the_owner_about_delegated_admins_and_feeding_movers(
    path: str, heading: str
) -> None:
    section = " ".join(_section(path, heading).split())
    # A delegated team admin and the two grants that now gate Movers and Vets.
    assert "manages Movers only if" in section
    assert "`animals.weight`" in section and "`purchases.view`" in section
    assert ROLE_SCOPE_REASON in section
    # A customised Mover that also feeds records weights too.
    assert "a customised mover that also feeds now records weights too" in section.lower()
    assert REVISION in section


def test_authentication_doc_says_no_audit_rows_were_added_after_the_fact() -> None:
    section = " ".join(_section("docs/authentication.md", "## Permissions").split())
    assert "`7c3a5e9b1d24` wrote no `security_events` rows" in section
    assert "none are added after the fact" in section
    assert "`team.role.preset_migrated`" in section


def test_kidding_watch_carries_the_heat_watch_ui_055_note() -> None:
    """Comment only: the Cleaner gets the kidding watch without kidding.view
    until the observation-duty redesign (UI-055) decides what she sees."""
    source = (BACKEND_DIR / "app" / "permissions.py").read_text()
    context = source.split("TASK_CATEGORY_CONTEXT_PERMISSIONS: dict[str, frozenset[str]] = {", 1)[1]
    before_kidding_watch = context.split('"KIDDING_WATCH": frozenset(),', 1)[0]
    note = before_kidding_watch.rsplit("frozenset(),\n", 1)[1]
    assert "UI-055" in note
    assert "kidding.view" in note
