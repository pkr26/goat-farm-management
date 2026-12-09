"""grant the new feeding.rations permission to existing Farm Manager roles

Revision ID: 424858f3be22
Revises: 7c3a5e9b1d24
Create Date: 2026-11-27 00:00:00.000000+00:00

ui-bug-03 (UI-019) splits pen-ration setting off feeding.manage:
POST /api/feeding/settings and DELETE /api/feeding/settings/{bucket} now
require feeding.rations. The FEEDER preset holds feeding.manage, so before
this release every crew login could fix or reset the daily ration of every
adult in a pen. app/permissions.py seeds feeding.rations into the MANAGER
preset for new farms; seed_default_roles never rewrites a preset that already
exists (owner edits are preserved), so already-seeded farms need this data
migration.

Upgrade. Every LIVE role (deleted_at IS NULL) carrying the MANAGER code that
could set rations before this release, i.e. holds feeding.manage and its
feeding.view dependency, gains feeding.rations, appended at the end. A
Manager the owner took off feeding work (no feeding.manage) could not set
rations before and gains nothing. A changed row's revision goes up exactly
once, so a role-editor form opened before the upgrade gets the
optimistic-concurrency 409 instead of silently writing the old bundle back. A
row that already holds the code is not touched (no revision bump), so a rerun
is a no-op. FEEDER rows are never granted it, tombstoned rows authorize
nothing and are left alone, and custom roles (code NULL) are not granted it
either: the owner decides who else sets rations. Every other live role that
holds feeding.manage without feeding.rations (custom roles and owner-edited
presets other than the FEEDER, which loses it by design) is listed in the
migration log for the owner's review. Stored names and descriptions are
owner-editable text and are not rewritten.

Downgrade. The code leaves exactly the rows the upgrade gives it back to:
live MANAGER rows that hold feeding.manage and feeding.view, again with one
revision bump per changed row, so the roles the upgrade granted return to
exactly their earlier bundle and a re-upgrade grants them again. Every other
holder keeps it (feed-reorder-fu-01): a custom role or an owner-edited preset
the owner granted it in the role editor would otherwise lose it over a
rollback and re-upgrade, since the upgrade never grants those. The older
release tolerates the unknown code, as revision 7c3a5e9b1d24's no-op
downgrade relies on for its own grants: its role schema takes permissions as
a list[str], its role output and editor list only the codes in its catalog's
groups, its permission checks look up only the codes they need, and its
_clean_permissions drops the unknown code only when that role is next saved
in its role editor (that one role then loses it, as before).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "424858f3be22"
down_revision: str | Sequence[str] | None = "7c3a5e9b1d24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
GRANT = "feeding.rations"
PRESET = "MANAGER"
# What setting a ration needed before this release (feeding.manage) and the
# module view every feeding action depends on.
REQUIRED: tuple[str, ...] = ("feeding.manage", "feeding.view")
# The feed crew's preset loses ration setting on purpose: not reported.
CREW_PRESET = "FEEDER"
# Bound the review report; the count is always printed.
REPORT_LIMIT = 200


def _element(name: str) -> str:
    """A one-element jsonb array of a bound text parameter.

    jsonb containment of a one-element array (``permissions @> '["x"]'``)
    is the documented membership test for a string element of a jsonb array.
    """
    return f"jsonb_build_array(CAST(:{name} AS text))"


def _grant_statement() -> sa.TextClause:
    required = " AND ".join(
        f"permissions @> {_element(f'required_{index}')}" for index in range(len(REQUIRED))
    )
    return sa.text(
        f"UPDATE roles SET permissions = permissions || {_element('grant')}, "
        "revision = revision + 1 "
        "WHERE code = :preset AND deleted_at IS NULL "
        f"AND {required} "
        f"AND NOT (permissions @> {_element('grant')})"
    ).bindparams(
        grant=GRANT,
        preset=PRESET,
        **{f"required_{index}": code for index, code in enumerate(REQUIRED)},
    )


def _review_statement() -> sa.TextClause:
    """Live roles that hold feeding.manage but cannot set rations any more."""
    return sa.text(
        "SELECT id, farm_id, code, name FROM roles "
        "WHERE deleted_at IS NULL "
        "AND (code IS NULL OR code <> :crew) "
        f"AND permissions @> {_element('manage')} "
        f"AND NOT (permissions @> {_element('grant')}) "
        "ORDER BY farm_id, id"
    ).bindparams(crew=CREW_PRESET, manage="feeding.manage", grant=GRANT)


def _report_roles_for_review() -> None:
    rows = op.get_bind().execute(_review_statement()).all()
    logger.info(
        "feeding.rations: %d live role(s) other than the Feeder hold feeding.manage "
        "but no longer set pen rations; the owner decides in Team > Roles whether "
        "to grant 'Set pen daily rations'",
        len(rows),
    )
    for role_id, farm_id, code, name in rows[:REPORT_LIMIT]:
        logger.info(
            "feeding.rations: review role id=%d farm_id=%d code=%s name=%r",
            role_id,
            farm_id,
            code or "custom",
            name,
        )
    if len(rows) > REPORT_LIMIT:
        logger.info("feeding.rations: %d more role(s) not listed", len(rows) - REPORT_LIMIT)


def upgrade() -> None:
    statement = _grant_statement()
    if op.get_context().as_sql:  # offline (--sql) rendering: no row count, no report
        op.execute(statement)
        return
    changed = op.get_bind().execute(statement).rowcount
    logger.info(
        "feeding.rations: granted %s to %d live %s role(s)",
        GRANT,
        changed,
        PRESET,
    )
    _report_roles_for_review()


def _revoke_statement() -> sa.TextClause:
    """The inverse of _grant_statement: the same rows, and only those."""
    required = " AND ".join(
        f"permissions @> {_element(f'required_{index}')}" for index in range(len(REQUIRED))
    )
    # jsonb "-" with a text operand removes every array element equal to it.
    return sa.text(
        "UPDATE roles SET permissions = permissions - CAST(:grant AS text), "
        "revision = revision + 1 "
        "WHERE code = :preset AND deleted_at IS NULL "
        f"AND {required} "
        f"AND permissions @> {_element('grant')}"
    ).bindparams(
        grant=GRANT,
        preset=PRESET,
        **{f"required_{index}": code for index, code in enumerate(REQUIRED)},
    )


def downgrade() -> None:
    statement = _revoke_statement()
    if op.get_context().as_sql:
        op.execute(statement)
        return
    changed = op.get_bind().execute(statement).rowcount
    logger.info(
        "feeding.rations: removed %s from %d live %s role(s); other holders keep it",
        GRANT,
        changed,
        PRESET,
    )
