"""Farm Manager loses Plan and Money; truthful Farm Manager and Accountant texts

Revision ID: b5d7f9a1c3e6
Revises: a4c6e8f0b2d5
Create Date: 2026-12-10 00:00:00.000000+00:00

ui-bug-01 (UI decisions 2 and 3, 25 Nov 2026; NIST SP 800-53 AC-5/AC-6,
ISO/IEC 27001:2022 A.5.3/A.5.15/A.5.18). app/permissions.py no longer seeds
simulation.view (Plan: Planner, Simulation, Ops Simulation) or finance.view
(Money: the ledger and P&L) on the MANAGER preset. Its text said "No payroll,
simulations or team admin" while the preset held Plan and Money (the app has
no payroll), and the Accountant text spoke of "parlour duties", a dairy word.
seed_default_roles never rewrites a stored preset, so this data revision
brings existing farms in line. Every change is recorded in role_preset_changes
(revision a4c6e8f0b2d5), which this revision's downgrade and the Team page's
owner notice read; neither reads the security_events ledger.

The eras of a seeded Farm Manager (git history of app/permissions.py):

- milk-era, 1-8 Sep 2026 (c25894d4, b85a879f): the bundle plus milk.view,
  milk.manage, milk.quality (retired from the catalog by bd201c1cdc1b; they
  authorise nothing), text OLD_MILK ("...feeding, milking, purchases...");
- goat-era (896a6201 to c588da66): text OLD_GOAT;
- ui-bug-03 (c588da66) added feeding.rations, and 424858f3be22 appended it
  to every live Manager holding feeding.view and feeding.manage;
- duties-03 (32b21e41) added tasks.view_all, e4b6d8f0a2c5 appended it to
  every live Manager holding tasks.view, and the text became OLD_DUTIES03.

So every unedited era now holds the same 26-code effective set (stored array
minus the retired milk codes, as a set): OLD_MANAGER.

Upgrade, live MANAGER-coded rows (deleted_at IS NULL) with no record of this
revision yet, locked FOR UPDATE, in one statement:

- Trim: remove finance.view and simulation.view in place (jsonb '-'; every
  other element, its order and the retired codes stay) iff the effective set
  equals OLD_MANAGER and the farm owner's latest answer to this revision's
  notice for the row is not Give back. That answer is the outcome of the
  highest-id team.role.change_notice_settled event naming the farm, the role
  and this revision (an earlier run's record is deleted by its downgrade;
  the owner's answer stays in the append-only ledger). This is the only read
  of security_events in ui-bug-01, and it can only suppress a trim: with the
  ledger archived, the row is trimmed and asked about again.
- Text: a description that is one of the nine texts the app ever wrote for
  this role (SYSTEM_MANAGER_TEXTS: the six COMPOSED texts and the three
  legacy ones) becomes the composed text that is true of the post-trim
  effective set, by the rule app.permissions.manager_description() applies
  (_text_for_sql is its SQL twin, proven equal by the tests). The same rule
  normalises an app text saved through PUT /api/team/roles/{role_id}. Words
  the owner wrote and NULL texts are never touched.
- Every changed row: revision + 1 (a role form opened before the upgrade
  gets the optimistic-concurrency 409), one role_preset_changes row with the
  exact previous and written arrays and texts (a trimmed row also opens the
  owner notice: kind manager_plan_and_money, status open), and one
  append-only team.role.preset_migrated event (targets as d7f9b1c3e5a8's,
  plus change_id).
- A customised Manager (any other effective set) keeps its permissions; only
  an app-written text becomes the true one. Each is logged as a WARNING for
  the owner, as is a delegated team admin that can now edit the trimmed
  Farm Manager role (app.api.team._guard_role_scope: its stored array holds
  every code the trimmed Manager stores, plus team.manage; a milk-era
  Manager's retired codes keep such admins out).

Upgrade, live ACCOUNTANT-coded rows still on OLD_ACCOUNTANT with no record:
the new text, revision + 1, a text-only record and an event.

A rerun changes nothing: a role with a record of this revision is never
touched again, whatever was edited since.

Downgrade, for each live role with a record of this revision, locked FOR
UPDATE (it neither reads nor writes security_events, which keeps the
fa1b2c3d4e5f empty-ledger property):

- Permissions change only while the notice is still open (never answered):
  the exact previous array where the stored array is still the written one,
  otherwise the removed codes the role lacks are appended. Kept, given back
  or owner-edited roles keep what they hold.
- The previous text comes back where the text changed and is still the one
  written; a composed text on a row whose permissions were just restored
  becomes the text true of them; anything else stays.
- revision + 1 per changed row, one log line per record with its reason, a
  WARNING per live Manager at the new bundle with no record (seeded by this
  release, or trimmed by hand before it; left as is), then every record of
  this revision is deleted.

Deploy order: the API from this release needs role_preset_changes. A
rollback repins the previous API and worker images, with writers quiesced,
before `alembic downgrade` (docs/deployment.md).
"""

import json
import logging
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

revision: str = "b5d7f9a1c3e6"
down_revision: str | Sequence[str] | None = "a4c6e8f0b2d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
EVENT = "team.role.preset_migrated"
SETTLED_EVENT = "team.role.change_notice_settled"
KIND = "manager_plan_and_money"
OPEN = "open"
STATUSES = ("open", "kept", "given_back", "owner_edited")
GIVEN_BACK = "given_back"
REMOVED = ("finance.view", "simulation.view")
RETIRED = ("milk.view", "milk.manage", "milk.quality")
TEAM_ADMIN = "team.manage"
VIEW_ALL = "tasks.view_all"
# The 26-code MANAGER preset every unedited era holds now (see above).
OLD_MANAGER: tuple[str, ...] = (
    "dashboard.view",
    "animals.view",
    "animals.create",
    "animals.move",
    "animals.weight",
    "animals.status",
    "buckets.view",
    "breeding.view",
    "breeding.manage",
    "kidding.view",
    "kidding.manage",
    "health.view",
    "health.manage",
    "purchases.view",
    "purchases.manage",
    "feeding.view",
    "feeding.manage",
    "feeding.rations",
    "tasks.view",
    "tasks.view_all",
    "tasks.create",
    "tasks.complete",
    "tasks.verify",
    "finance.view",
    "simulation.view",
    "reports.view",
)
NEW_MANAGER: tuple[str, ...] = tuple(code for code in OLD_MANAGER if code not in REMOVED)
# Texts earlier releases seeded (git show <commit>:backend/app/permissions.py).
OLD_GOAT = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "purchases and duties. No payroll, simulations or team admin."
)
OLD_MILK = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "milking, purchases and duties. No payroll, simulations or team admin."
)
OLD_DUTIES03 = (
    "Runs day-to-day operations end to end: herd, breeding, health, feeding, "
    "purchases and duties, and sees the whole team's duties. No payroll, "
    "simulations or team admin."
)
_AREAS = "Runs day-to-day operations: herd, breeding, health, feeding, purchases and duties"
_TEAM_DUTIES = ", and sees the whole team's duties"
_DENY = " No money, planning or team admin."
_GIVE_BACK = " Also sees money and planning; no team admin."
# The six texts app.permissions.manager_description() produces.
COMPOSED: dict[str, str] = {
    "new": f"{_AREAS}{_TEAM_DUTIES}.{_DENY}",
    "new_no_team_duties": f"{_AREAS}.{_DENY}",
    "give_back": f"{_AREAS}{_TEAM_DUTIES}.{_GIVE_BACK}",
    "give_back_no_team_duties": f"{_AREAS}.{_GIVE_BACK}",
    "neutral": f"{_AREAS}{_TEAM_DUTIES}.",
    "neutral_no_team_duties": f"{_AREAS}.",
}
# Every Farm Manager text the app ever wrote (app.permissions.MANAGER_APP_TEXTS).
SYSTEM_MANAGER_TEXTS: tuple[str, ...] = (*COMPOSED.values(), OLD_GOAT, OLD_MILK, OLD_DUTIES03)
OLD_ACCOUNTANT = "Records income and expenses and watches the P&L; no herd or parlour duties."
NEW_ACCOUNTANT = "Records income and expenses and watches the P&L; no herd duties."
TRIM_SUMMARY = (
    "migration removed Plan (simulation.view) and Money (finance.view) from the Farm Manager role"
)
MANAGER_TEXT_SUMMARY = "migration rewrote the Farm Manager preset description"
ACCOUNTANT_TEXT_SUMMARY = "migration rewrote the Accountant preset description"
LOG = "ui-bug-01"
DOWN_LOG = "ui-bug-01 (downgrade)"

# Bound values, CAST in the SQL like d7f9b1c3e5a8's, so offline --sql works.
TEXT_PARAMS: dict[str, str] = {f"text_{key}": value for key, value in COMPOSED.items()}
_SYSTEM_TEXT_PARAMS: dict[str, str] = {
    f"system_text_{index}": value for index, value in enumerate(SYSTEM_MANAGER_TEXTS)
}
_COMPOSED_IN = ", ".join(f"CAST(:text_{key} AS text)" for key in COMPOSED)
_SYSTEM_IN = ", ".join(f"CAST(:{name} AS text)" for name in _SYSTEM_TEXT_PARAMS)
_MONEY_AND_PLAN = ("finance.view", "finance.manage", "simulation.view", "simulation.manage")


def _has(expression: str, code: str) -> str:
    """``expression`` (a jsonb array) holds the string ``code``."""
    return f"({expression} @> '[\"{code}\"]'::jsonb)"


def _effective(expression: str) -> str:
    """The stored array minus the retired milk codes (jsonb '-' removes every copy)."""
    return f"({expression} - 'milk.view' - 'milk.manage' - 'milk.quality')"


def _text_for_sql(expression: str) -> str:
    """app.permissions.manager_description() as SQL, over a jsonb array.

    Needs TEXT_PARAMS bound. The caller passes the effective set.
    """
    money_or_plan_or_admin = " OR ".join(
        _has(expression, code) for code in (*_MONEY_AND_PLAN, TEAM_ADMIN)
    )
    view_all = _has(expression, VIEW_ALL)

    def pick(key: str) -> str:
        return (
            f"CASE WHEN {view_all} THEN CAST(:text_{key} AS text) "
            f"ELSE CAST(:text_{key}_no_team_duties AS text) END"
        )

    return (
        f"(CASE WHEN NOT ({money_or_plan_or_admin}) THEN {pick('new')}\n"
        f"      WHEN {_has(expression, 'finance.view')} AND {_has(expression, 'simulation.view')}"
        f" AND NOT {_has(expression, TEAM_ADMIN)} THEN {pick('give_back')}\n"
        f"      ELSE {pick('neutral')} END)"
    )


def _base_params() -> dict[str, Any]:
    return {
        **TEXT_PARAMS,
        **_SYSTEM_TEXT_PARAMS,
        "revision_id": revision,
        "event": EVENT,
        "settled_event": SETTLED_EVENT,
        "kind": KIND,
        "open_status": OPEN,
        "given_back": GIVEN_BACK,
        "old_manager": json.dumps(list(OLD_MANAGER)),
        "removed": json.dumps(list(REMOVED)),
    }


def _latest_owner_answer(farm: str, role: str) -> str:
    """The outcome of the owner's latest settle event of this revision's notice."""
    return (
        "(SELECT settled.targets ->> 'outcome' FROM security_events AS settled\n"
        "  WHERE settled.event = CAST(:settled_event AS text)\n"
        "    AND settled.targets @> jsonb_build_object(\n"
        f"        'farm_id', {farm}, 'role_id', {role}, 'migration', CAST(:revision_id AS text))\n"
        "  ORDER BY settled.id DESC LIMIT 1)"
    )


def _at_old(expression: str) -> str:
    effective = _effective(expression)
    old = "CAST(:old_manager AS jsonb)"
    return f"({effective} @> {old} AND {effective} <@ {old})"


def _no_record(role: str) -> str:
    return (
        "NOT EXISTS (SELECT 1 FROM role_preset_changes AS existing\n"
        f"    WHERE existing.farm_id = {role}.farm_id AND existing.role_id = {role}.id\n"
        "      AND existing.migration = CAST(:revision_id AS text))"
    )


def _upgrade_manager_statement() -> sa.TextClause:
    """Trim and rewrite live Farm Managers; record and evidence each change."""
    return sa.text(
        "WITH candidates AS (\n"
        "    SELECT r.id, r.farm_id, r.code, r.permissions, r.description,\n"
        f"           COALESCE({_latest_owner_answer('r.farm_id', 'r.id')}\n"
        "                    = CAST(:given_back AS text), false) AS given_back\n"
        "    FROM roles AS r\n"
        "    WHERE r.code = 'MANAGER' AND r.deleted_at IS NULL\n"
        f"      AND {_no_record('r')}\n"
        "    ORDER BY r.id\n"
        "    FOR UPDATE OF r\n"
        "), planned AS (\n"
        "    SELECT c.*, "
        f"({_at_old('c.permissions')} AND NOT c.given_back) AS trims\n"
        "    FROM candidates AS c\n"
        "), next_permissions AS (\n"
        "    SELECT p.*, CASE WHEN p.trims\n"
        "        THEN p.permissions - 'finance.view' - 'simulation.view'\n"
        "        ELSE p.permissions END AS next_permissions\n"
        "    FROM planned AS p\n"
        "), written AS (\n"
        "    SELECT n.*, CASE WHEN n.description IN ("
        f"{_SYSTEM_IN})\n"
        f"        THEN {_text_for_sql(_effective('n.next_permissions'))}\n"
        "        ELSE n.description END AS next_description\n"
        "    FROM next_permissions AS n\n"
        "), changed AS (\n"
        "    UPDATE roles AS r\n"
        "    SET permissions = w.next_permissions, description = w.next_description,\n"
        "        revision = r.revision + 1\n"
        "    FROM written AS w\n"
        "    WHERE r.id = w.id\n"
        "      AND (w.trims OR w.next_description IS DISTINCT FROM w.description)\n"
        "    RETURNING r.id, r.farm_id, r.code, r.revision, w.trims,\n"
        "        w.permissions AS previous_permissions, r.permissions AS written_permissions,\n"
        "        w.description AS previous_description, r.description AS written_description\n"
        "), recorded AS (\n"
        "    INSERT INTO role_preset_changes (\n"
        "        farm_id, role_id, migration, removed_permissions, previous_permissions,\n"
        "        written_permissions, previous_description, written_description,\n"
        "        description_changed, notice_kind, notice_status)\n"
        "    SELECT farm_id, id, CAST(:revision_id AS text),\n"
        "        CASE WHEN trims THEN CAST(:removed AS jsonb) ELSE '[]'::jsonb END,\n"
        "        previous_permissions, written_permissions, previous_description,\n"
        "        written_description,\n"
        "        previous_description IS DISTINCT FROM written_description,\n"
        "        CASE WHEN trims THEN CAST(:kind AS text) END,\n"
        "        CASE WHEN trims THEN CAST(:open_status AS text) END\n"
        "    FROM changed\n"
        "    RETURNING id, farm_id, role_id, removed_permissions, description_changed\n"
        ")\n"
        "INSERT INTO security_events (event, summary, targets)\n"
        "SELECT CAST(:event AS text),\n"
        "    CASE WHEN changed.trims THEN CAST(:trim_summary AS text)\n"
        "         ELSE CAST(:text_summary AS text) END,\n"
        "    jsonb_build_object(\n"
        "        'farm_id', changed.farm_id,\n"
        "        'role_id', changed.id,\n"
        "        'role_code', changed.code,\n"
        "        'revision', changed.revision,\n"
        "        'migration', CAST(:revision_id AS text),\n"
        "        'direction', 'upgrade',\n"
        "        'removed_permissions', recorded.removed_permissions,\n"
        "        'granted_permissions', '[]'::jsonb,\n"
        "        'description_updated', recorded.description_changed,\n"
        "        'change_id', recorded.id\n"
        "    )\n"
        "FROM changed JOIN recorded\n"
        "    ON recorded.farm_id = changed.farm_id AND recorded.role_id = changed.id\n"
        "ORDER BY changed.farm_id, changed.id\n"
        "RETURNING targets"
    ).bindparams(**_base_params(), trim_summary=TRIM_SUMMARY, text_summary=MANAGER_TEXT_SUMMARY)


def _upgrade_accountant_statement() -> sa.TextClause:
    return sa.text(
        "WITH changed AS (\n"
        "    UPDATE roles AS r\n"
        "    SET description = CAST(:new_accountant AS text), revision = r.revision + 1\n"
        "    WHERE r.code = 'ACCOUNTANT' AND r.deleted_at IS NULL\n"
        "      AND r.description = CAST(:old_accountant AS text)\n"
        f"      AND {_no_record('r')}\n"
        "    RETURNING r.id, r.farm_id, r.code, r.revision, r.permissions\n"
        "), recorded AS (\n"
        "    INSERT INTO role_preset_changes (\n"
        "        farm_id, role_id, migration, removed_permissions, previous_permissions,\n"
        "        written_permissions, previous_description, written_description,\n"
        "        description_changed)\n"
        "    SELECT farm_id, id, CAST(:revision_id AS text), '[]'::jsonb, permissions,\n"
        "        permissions, CAST(:old_accountant AS text), CAST(:new_accountant AS text), true\n"
        "    FROM changed\n"
        "    RETURNING id, farm_id, role_id\n"
        ")\n"
        "INSERT INTO security_events (event, summary, targets)\n"
        "SELECT CAST(:event AS text), CAST(:summary AS text), jsonb_build_object(\n"
        "        'farm_id', changed.farm_id,\n"
        "        'role_id', changed.id,\n"
        "        'role_code', changed.code,\n"
        "        'revision', changed.revision,\n"
        "        'migration', CAST(:revision_id AS text),\n"
        "        'direction', 'upgrade',\n"
        "        'removed_permissions', '[]'::jsonb,\n"
        "        'granted_permissions', '[]'::jsonb,\n"
        "        'description_updated', true,\n"
        "        'change_id', recorded.id\n"
        "    )\n"
        "FROM changed JOIN recorded\n"
        "    ON recorded.farm_id = changed.farm_id AND recorded.role_id = changed.id\n"
        "ORDER BY changed.farm_id, changed.id\n"
        "RETURNING targets"
    ).bindparams(
        revision_id=revision,
        event=EVENT,
        summary=ACCOUNTANT_TEXT_SUMMARY,
        old_accountant=OLD_ACCOUNTANT,
        new_accountant=NEW_ACCOUNTANT,
    )


def _customised_managers() -> sa.TextClause:
    """Live Farm Managers at neither bundle, for the owner's review (read-only)."""
    new_effective = _effective("r.permissions")
    return sa.text(
        "SELECT r.farm_id, r.id,\n"
        f"    {_has('r.permissions', 'simulation.view')} AS plan,\n"
        f"    {_has('r.permissions', 'finance.view')} AS money,\n"
        "    COALESCE(recorded.description_changed, false) AS text_rewritten\n"
        "FROM roles AS r\n"
        "LEFT JOIN role_preset_changes AS recorded\n"
        "    ON recorded.farm_id = r.farm_id AND recorded.role_id = r.id\n"
        "   AND recorded.migration = CAST(:revision_id AS text)\n"
        "WHERE r.code = 'MANAGER' AND r.deleted_at IS NULL\n"
        f"  AND NOT {_at_old('r.permissions')}\n"
        f"  AND NOT ({new_effective} @> CAST(:new_manager AS jsonb)\n"
        f"           AND {new_effective} <@ CAST(:new_manager AS jsonb))\n"
        "ORDER BY r.farm_id, r.id"
    ).bindparams(
        revision_id=revision,
        old_manager=json.dumps(list(OLD_MANAGER)),
        new_manager=json.dumps(list(NEW_MANAGER)),
    )


def _given_back_at_old() -> sa.TextClause:
    """Old-bundle Farm Managers left as they are because the owner gave them back."""
    return sa.text(
        "SELECT r.farm_id, r.id FROM roles AS r\n"
        "WHERE r.code = 'MANAGER' AND r.deleted_at IS NULL\n"
        f"  AND {_no_record('r')}\n"
        f"  AND {_at_old('r.permissions')}\n"
        f"  AND {_latest_owner_answer('r.farm_id', 'r.id')} = CAST(:given_back AS text)\n"
        "ORDER BY r.farm_id, r.id"
    ).bindparams(
        revision_id=revision,
        settled_event=SETTLED_EVENT,
        given_back=GIVEN_BACK,
        old_manager=json.dumps(list(OLD_MANAGER)),
    )


def _delegated_admins() -> sa.TextClause:
    """Team admins that can edit a Farm Manager this run trimmed (and could not before).

    app.api.team._guard_role_scope lets a non-owner manage a role only when
    the caller's stored permissions contain the role's whole stored array
    (retired codes included).
    """
    return sa.text(
        "SELECT admin.farm_id, admin.id, recorded.role_id\n"
        "FROM role_preset_changes AS recorded\n"
        "JOIN roles AS admin ON admin.farm_id = recorded.farm_id\n"
        "WHERE recorded.migration = CAST(:revision_id AS text)\n"
        "  AND recorded.notice_kind IS NOT NULL\n"
        "  AND CAST(:change_ids AS jsonb) @> jsonb_build_array(recorded.id)\n"
        "  AND admin.id <> recorded.role_id AND admin.deleted_at IS NULL\n"
        f"  AND {_has('admin.permissions', TEAM_ADMIN)}\n"
        "  AND admin.permissions @> recorded.written_permissions\n"
        "  AND NOT admin.permissions @> recorded.previous_permissions\n"
        "ORDER BY admin.farm_id, admin.id, recorded.role_id"
    )


def _targets(value: object) -> dict[str, Any]:
    """A RETURNING jsonb value, whether or not the driver decoded it."""
    decoded = json.loads(value) if isinstance(value, str) else value
    return decoded if isinstance(decoded, dict) else {}


def _yes(held: bool) -> str:
    return "yes" if held else "no"


def upgrade() -> None:
    manager = _upgrade_manager_statement()
    accountant = _upgrade_accountant_statement()
    if op.get_context().as_sql:  # offline (--sql) rendering: no result rows, no log
        op.execute(manager)
        op.execute(accountant)
        return
    bind = op.get_bind()
    managers = [_targets(row[0]) for row in bind.execute(manager)]
    accountants = [_targets(row[0]) for row in bind.execute(accountant)]
    trimmed = [targets for targets in managers if targets.get("removed_permissions")]
    logger.info(
        "%s: removed finance.view and simulation.view from %d live Farm Manager role(s); "
        "each farm owner gets a one-time Team-page notice to keep it or give them back",
        LOG,
        len(trimmed),
    )
    logger.info(
        "%s: rewrote an app-written text on %d MANAGER and %d ACCOUNTANT role(s)",
        LOG,
        sum(1 for targets in managers if targets.get("description_updated")),
        len(accountants),
    )
    customised = bind.execute(_customised_managers()).all()
    for farm_id, role_id, plan, money, rewritten in customised:
        logger.warning(
            "%s: farm %d role %d is a customised Farm Manager; its permissions were left as "
            "is (simulation.view=%s, finance.view=%s); %s",
            LOG,
            farm_id,
            role_id,
            _yes(plan),
            _yes(money),
            "its app-written text now says what it holds"
            if rewritten
            else "its text was kept as it is",
        )
    for farm_id, role_id in bind.execute(_given_back_at_old()).all():
        logger.info(
            "%s: farm %d role %d keeps finance.view and simulation.view: the farm owner gave "
            "them back before a rollback",
            LOG,
            farm_id,
            role_id,
        )
    change_ids = [targets["change_id"] for targets in trimmed if "change_id" in targets]
    admins = (
        bind.execute(
            _delegated_admins().bindparams(revision_id=revision, change_ids=json.dumps(change_ids))
        ).all()
        if change_ids
        else []
    )
    for farm_id, admin_id, manager_id in admins:
        logger.warning(
            "%s: farm %d role %d holds %s and every code of the trimmed Farm Manager role %d: "
            "it can now edit the Farm Manager role and assign workers to it",
            LOG,
            farm_id,
            admin_id,
            TEAM_ADMIN,
            manager_id,
        )
    logger.info(
        "%s: %d customised Farm Manager role(s) and %d delegated team admin role(s) listed "
        "for review on the Team page",
        LOG,
        len(customised),
        len(admins),
    )


def _downgrade_statement() -> sa.TextClause:
    """Invert this revision's recorded delta on live roles; an open notice only."""
    missing_removed = (
        "COALESCE((SELECT jsonb_agg(removed.code ORDER BY removed.ord)\n"
        "    FROM jsonb_array_elements_text(t.removed_permissions)\n"
        "        WITH ORDINALITY AS removed(code, ord)\n"
        "    WHERE NOT t.permissions @> jsonb_build_array(removed.code)), '[]'::jsonb)"
    )
    restored_text = (
        "(x.description_changed AND x.description IS NOT DISTINCT FROM x.written_description)"
    )
    return sa.text(
        "WITH target AS (\n"
        "    SELECT r.id, r.farm_id, r.permissions, r.description, c.notice_status,\n"
        "        c.removed_permissions, c.previous_permissions, c.written_permissions,\n"
        "        c.previous_description, c.written_description, c.description_changed\n"
        "    FROM role_preset_changes AS c\n"
        "    JOIN roles AS r ON r.id = c.role_id AND r.farm_id = c.farm_id\n"
        "    WHERE c.migration = CAST(:revision_id AS text) AND r.deleted_at IS NULL\n"
        "    ORDER BY r.id\n"
        "    FOR UPDATE OF r\n"
        "), next_permissions AS (\n"
        "    SELECT t.*, CASE\n"
        "        WHEN t.notice_status IS DISTINCT FROM CAST(:open_status AS text)\n"
        "            THEN t.permissions\n"
        "        WHEN t.permissions = t.written_permissions THEN t.previous_permissions\n"
        f"        ELSE t.permissions || {missing_removed}\n"
        "    END AS next_permissions\n"
        "    FROM target AS t\n"
        "), next_texts AS (\n"
        "    SELECT n.*, CASE\n"
        "        WHEN n.description_changed\n"
        "             AND n.description IS NOT DISTINCT FROM n.written_description\n"
        "            THEN n.previous_description\n"
        "        WHEN n.next_permissions IS DISTINCT FROM n.permissions\n"
        f"             AND n.description IN ({_COMPOSED_IN})\n"
        f"            THEN {_text_for_sql(_effective('n.next_permissions'))}\n"
        "        ELSE n.description\n"
        "    END AS next_description\n"
        "    FROM next_permissions AS n\n"
        ")\n"
        "UPDATE roles AS r\n"
        "SET permissions = x.next_permissions, description = x.next_description,\n"
        "    revision = r.revision + 1\n"
        "FROM next_texts AS x\n"
        "WHERE r.id = x.id\n"
        "  AND (x.next_permissions IS DISTINCT FROM x.permissions\n"
        "       OR x.next_description IS DISTINCT FROM x.description)\n"
        "RETURNING r.farm_id, r.id,\n"
        "    x.next_permissions IS DISTINCT FROM x.permissions AS permissions_restored,\n"
        f"    (x.next_description IS DISTINCT FROM x.description AND {restored_text})\n"
        "        AS text_restored,\n"
        f"    (x.next_description IS DISTINCT FROM x.description AND NOT {restored_text})\n"
        "        AS text_made_true"
    ).bindparams(revision_id=revision, open_status=OPEN, **TEXT_PARAMS)


def _records_statement() -> sa.TextClause:
    """Every live role's record of this revision, with what it holds now (read-only)."""
    return sa.text(
        "SELECT r.farm_id, r.id, r.code, c.notice_status,\n"
        f"    {_has('r.permissions', 'finance.view')} AS money,\n"
        f"    {_has('r.permissions', 'simulation.view')} AS plan\n"
        "FROM role_preset_changes AS c\n"
        "JOIN roles AS r ON r.id = c.role_id AND r.farm_id = c.farm_id\n"
        "WHERE c.migration = CAST(:revision_id AS text) AND r.deleted_at IS NULL\n"
        "ORDER BY r.farm_id, r.id"
    ).bindparams(revision_id=revision)


def _no_record_at_new() -> sa.TextClause:
    effective = _effective("r.permissions")
    return sa.text(
        "SELECT r.farm_id, r.id FROM roles AS r\n"
        "WHERE r.code = 'MANAGER' AND r.deleted_at IS NULL\n"
        f"  AND {_no_record('r')}\n"
        f"  AND {effective} @> CAST(:new_manager AS jsonb)\n"
        f"  AND {effective} <@ CAST(:new_manager AS jsonb)\n"
        "ORDER BY r.farm_id, r.id"
    ).bindparams(revision_id=revision, new_manager=json.dumps(list(NEW_MANAGER)))


def _delete_statement() -> sa.TextClause:
    return sa.text(
        "DELETE FROM role_preset_changes WHERE migration = CAST(:revision_id AS text)"
    ).bindparams(revision_id=revision)


def _codes(money: bool, plan: bool) -> str:
    held = [code for code, has in (("finance.view", money), ("simulation.view", plan)) if has]
    return ", ".join(held) if held else "neither"


def _missing(money: bool, plan: bool) -> str:
    return ", ".join(
        code for code, has in (("finance.view", money), ("simulation.view", plan)) if not has
    )


def _reason(status: str | None, money: bool, plan: bool) -> tuple[int, str] | None:
    """The log level and reason of one record, from its status and what the role holds now."""
    if status is None:
        return None
    if status == OPEN:
        if money and plan:
            return (
                logging.INFO,
                "already holds finance.view and simulation.view (saved after this release; "
                "the notice was never answered); left as is",
            )
        return (
            logging.INFO,
            "has finance.view and simulation.view back: the Team-page notice was still open "
            "(nobody had answered it)",
        )
    if status == "kept":
        if not money and not plan:
            return logging.WARNING, "keeps the trim: the farm owner chose Keep as is"
        return (
            logging.WARNING,
            "the farm owner chose Keep as is; the role was saved later and now holds "
            f"{_codes(money, plan)}; left as is",
        )
    if status == GIVEN_BACK:
        if money and plan:
            return (
                logging.INFO,
                "keeps finance.view and simulation.view: the farm owner gave them back",
            )
        return (
            logging.WARNING,
            "the farm owner gave them back; the role was saved later without "
            f"{_missing(money, plan)}; left as is",
        )
    return (
        logging.WARNING,
        f"the farm owner answered by saving the role; it holds {_codes(money, plan)}; left as is",
    )


def downgrade() -> None:
    statement = _downgrade_statement()
    if op.get_context().as_sql:
        op.execute(statement)
        op.execute(_delete_statement())
        return
    bind = op.get_bind()
    records = bind.execute(_records_statement()).all()
    changed = {
        (farm_id, role_id): (permissions, restored, made_true)
        for farm_id, role_id, permissions, restored, made_true in bind.execute(statement)
    }
    for farm_id, role_id, code, status, money, plan in records:
        reason = _reason(status, money, plan)
        if reason is not None:
            level, text = reason
            logger.log(level, "%s: farm %d role %d (%s) %s", DOWN_LOG, farm_id, role_id, code, text)
        _permissions, restored, made_true = changed.get((farm_id, role_id), (False, False, False))
        if restored:
            logger.info(
                "%s: farm %d role %d (%s) has its previous text back",
                DOWN_LOG,
                farm_id,
                role_id,
                code,
            )
        if made_true:
            logger.info(
                "%s: farm %d role %d (%s) has the text that is true of its restored permissions",
                DOWN_LOG,
                farm_id,
                role_id,
                code,
            )
    for farm_id, role_id in bind.execute(_no_record_at_new()).all():
        logger.warning(
            "%s: farm %d role %d (MANAGER) has no %s record and is at the new bundle "
            "(seeded by this release, or trimmed by hand before it); left as is",
            DOWN_LOG,
            farm_id,
            role_id,
            revision,
        )
    deleted = bind.execute(_delete_statement()).rowcount
    logger.info(
        "%s: gave finance.view and simulation.view back to %d role(s), restored %d "
        "text(s), made %d text(s) true, and deleted %d record(s)",
        DOWN_LOG,
        sum(1 for permissions, _r, _m in changed.values() if permissions),
        sum(1 for _p, restored, _m in changed.values() if restored),
        sum(1 for _p, _r, made_true in changed.values() if made_true),
        deleted,
    )
