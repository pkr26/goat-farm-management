"""grant tasks.view_all to Farm Managers and hand hidden duties back to their creators

Revision ID: e4b6d8f0a2c5
Revises: d6a8c0e2f4b7
Create Date: 2026-12-05 00:00:00.000000+00:00

duties-03 (be-tasks-2, fe-operations-4, UI-003, UI-070). Two data repairs for
farms seeded before this release; no schema change.

1. tasks.view_all ("See the whole team's duties"). The duty board, the
   dashboard and the task deep link now show a tasks.view_all holder every
   duty assigned to a role or a worker, and complete/skip let them close one.
   app/permissions.py seeds the code into the MANAGER preset for new farms;
   seed_default_roles never rewrites a preset that already exists (owner
   edits are preserved), so already-seeded farms need this grant.

   Upgrade. Every LIVE role (deleted_at IS NULL) carrying the MANAGER code
   that holds the code's dependency tasks.view gains tasks.view_all, appended
   at the end. A changed row's revision goes up exactly once, so a role-editor
   form opened before the upgrade gets the optimistic-concurrency 409 instead
   of silently writing the old bundle back. A row that already holds the code
   is not touched (no revision bump), so a rerun is a no-op. A Manager the
   owner took off duties (no tasks.view) gains nothing. Never a Cleaner
   Manager (tasks.verify is review authority, not a farm-wide view), never a
   custom role: the owner grants it in Team > Roles. Tombstoned rows authorize
   nothing and are left alone. Stored names and descriptions are owner-edited
   text and are not rewritten.

   Downgrade. The older release has no tasks.view_all in its catalog, so the
   code leaves every role that holds it (preset or custom, live or
   tombstoned), again with one revision bump per changed row.

2. Duties nobody could see. Before this release a non-owner (the Farm
   Manager above all, who holds tasks.create but not the team roster) could
   create a duty with no role and no worker. Such a duty is visible to the
   owner only: it vanished from its creator's board and reached no worker.
   POST /api/tasks now refuses it (400). Upgrade hands each one back to the
   person who created it, as a personal duty in their current role:

     * status PENDING and auto_generated false (a manual duty still open);
     * no role and no worker assigned;
     * created_by_id is someone other than the farm's owner, whose account is
       not deleted and who still holds an ACTIVE membership on the duty's farm
       in a LIVE role that holds tasks.view and tasks.complete (the rule
       POST /api/tasks now applies to every assignee).

   That satisfies ck_tasks_user_assignment_has_role (a PENDING personal duty
   carries its role) and fk_tasks_farm_assigned_membership. The creator, the
   owner and any tasks.view_all holder then see the duty. Every other row is
   left alone: the owner's own to-dos stay the owner's, and a hidden duty
   whose creator has left, lost their role or cannot complete duties stays
   with the owner and is listed in the migration log (task id, farm, creator)
   for the owner to reassign or close. COUNT_SQL (repeated in
   docs/deployment.md) counts the rows the upgrade repairs; run it on a
   restored copy before the rollout and share the number with the owner.

   Downgrade deliberately leaves the handed-back duties with their creators.
   The previous release reads them as ordinary personal duties, which it
   shows to the creator and the owner; clearing the assignment again would
   re-hide them (the defect this revision repairs), and a duty handed back
   here cannot be told apart from one its creator has since assigned to
   themselves.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4b6d8f0a2c5"
down_revision: str | Sequence[str] | None = "d6a8c0e2f4b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
GRANT = "tasks.view_all"
PRESET = "MANAGER"
# The code's dependency (permissions.PERMISSION_DEPENDENCIES).
REQUIRED = "tasks.view"
# Bound the review report; the count is always printed.
REPORT_LIMIT = 200

# A manual duty still open with nobody assigned, created by someone other than
# the farm's owner (alias t for tasks, f for its farm).
_HIDDEN = (
    "t.status = 'PENDING' AND t.auto_generated IS FALSE "
    "AND t.assigned_role_id IS NULL AND t.assigned_user_id IS NULL "
    "AND t.created_by_id IS NOT NULL AND f.id = t.farm_id "
    "AND t.created_by_id <> f.owner_id"
)
# ... whose creator can take it back (m membership, u account, r role).
_CREATOR_CAN_TAKE_IT = (
    "m.farm_id = t.farm_id AND m.user_id = t.created_by_id AND m.is_active IS TRUE "
    "AND u.id = t.created_by_id AND u.deleted_at IS NULL "
    "AND r.id = m.role_id AND r.farm_id = t.farm_id AND r.deleted_at IS NULL "
    "AND r.permissions @> CAST('[\"tasks.view\"]' AS jsonb) "
    "AND r.permissions @> CAST('[\"tasks.complete\"]' AS jsonb)"
)

# The rows the upgrade repairs (docs/deployment.md repeats this query).
COUNT_SQL = (
    "SELECT count(*) FROM tasks t, farms f, farm_memberships m, users u, roles r "
    f"WHERE {_HIDDEN} AND {_CREATOR_CAN_TAKE_IT}"
)

_HAND_BACK_SQL = (
    "UPDATE tasks AS t SET assigned_user_id = t.created_by_id, assigned_role_id = m.role_id "
    "FROM farms f, farm_memberships m, users u, roles r "
    f"WHERE {_HIDDEN} AND {_CREATOR_CAN_TAKE_IT}"
)

# What stays with the owner after the hand-back (listed for review).
_LEFT_WITH_OWNER_SQL = (
    "SELECT t.id, t.farm_id, t.created_by_id FROM tasks t, farms f "
    f"WHERE {_HIDDEN} ORDER BY t.farm_id, t.id"
)


def _element(name: str) -> str:
    """A one-element jsonb array of a bound text parameter.

    jsonb containment of a one-element array (``permissions @> '["x"]'``)
    is the documented membership test for a string element of a jsonb array.
    """
    return f"jsonb_build_array(CAST(:{name} AS text))"


def _grant_statement() -> sa.TextClause:
    return sa.text(
        f"UPDATE roles SET permissions = permissions || {_element('grant')}, "
        "revision = revision + 1 "
        "WHERE code = :preset AND deleted_at IS NULL "
        f"AND permissions @> {_element('required')} "
        f"AND NOT (permissions @> {_element('grant')})"
    ).bindparams(grant=GRANT, preset=PRESET, required=REQUIRED)


def _report_left_with_owner() -> None:
    rows = op.get_bind().execute(sa.text(_LEFT_WITH_OWNER_SQL)).all()
    logger.info(
        "duties-03: %d hidden duty(ies) stay with the owner: their creator has left the "
        "farm, lost their role or cannot complete duties; the owner reassigns or closes them",
        len(rows),
    )
    for task_id, farm_id, created_by_id in rows[:REPORT_LIMIT]:
        logger.info(
            "duties-03: review task id=%d farm_id=%d created_by_id=%d",
            task_id,
            farm_id,
            created_by_id,
        )
    if len(rows) > REPORT_LIMIT:
        logger.info("duties-03: %d more duty(ies) not listed", len(rows) - REPORT_LIMIT)


def upgrade() -> None:
    grant = _grant_statement()
    hand_back = sa.text(_HAND_BACK_SQL)
    if op.get_context().as_sql:  # offline (--sql) rendering: no row count, no report
        op.execute(grant)
        op.execute(hand_back)
        return
    bind = op.get_bind()
    granted = bind.execute(grant).rowcount
    logger.info("duties-03: granted %s to %d live %s role(s)", GRANT, granted, PRESET)
    handed = bind.execute(hand_back).rowcount
    logger.info("duties-03: handed %d hidden duty(ies) back to their creators", handed)
    _report_left_with_owner()


def downgrade() -> None:
    # jsonb "-" with a text operand removes every array element equal to it.
    statement = sa.text(
        "UPDATE roles SET permissions = permissions - CAST(:grant AS text), "
        "revision = revision + 1 "
        f"WHERE permissions @> {_element('grant')}"
    ).bindparams(grant=GRANT)
    # The handed-back duties stay with their creators (module docstring).
    if op.get_context().as_sql:
        op.execute(statement)
        return
    changed = op.get_bind().execute(statement).rowcount
    logger.info("duties-03: removed %s from %d role(s)", GRANT, changed)
