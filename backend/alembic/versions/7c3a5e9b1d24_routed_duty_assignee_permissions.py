"""grant routed-duty permissions to existing Animal Mover and Veterinarian roles

Revision ID: 7c3a5e9b1d24
Revises: d3f5a7c9e1b2
Create Date: 2026-11-26 00:00:00.000000+00:00

TASK_CATEGORY_ROLE_MAP routes the monthly WEIGHING round ("record weights")
to the MOVER preset and the 45-day QUARANTINE protocol to the VET preset, but
neither preset held what its duty needs:

- MOVER lacked animals.weight, the permission POST /api/animals/{id}/weight
  requires, so the round was ticked done with no weight saved;
- VET lacked purchases.view, so the vet could not open the purchase batch
  (GET /api/purchases/{batch_id}) her quarantine duties belong to.

app/permissions.py now seeds both grants, but seed_default_roles never
rewrites a preset that already exists (owner edits are preserved), so
already-seeded farms need this data migration. For every LIVE role row
(deleted_at IS NULL) carrying the preset code, customised ones included:

- MOVER gains animals.weight, and animals.view when a customised Mover lacks
  it (PERMISSION_DEPENDENCIES: a weight is recorded from the animal page);
- VET gains purchases.view (it has no dependency).

Missing codes are appended in GRANTS order. A changed row's revision goes up
exactly once, so a role-editor form opened before the upgrade gets the
optimistic-concurrency 409 instead of silently writing the old bundle back.
A row that already holds every grant is not touched (no revision bump), so a
rerun is a no-op. Tombstoned rows authorize nothing and are left alone, as
are custom roles (code NULL) and every other preset. Stored role names and
descriptions are owner-editable text and are not rewritten.

The downgrade is a no-op: once granted, these codes cannot be told apart from
the same grant made by the owner in the role editor, and the older release
accepts them (they are ordinary catalog codes).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7c3a5e9b1d24"
down_revision: str | Sequence[str] | None = "d3f5a7c9e1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
GRANTS: dict[str, tuple[str, ...]] = {
    "MOVER": ("animals.view", "animals.weight"),
    "VET": ("purchases.view",),
}


def _grant_statement(code: str, permissions: tuple[str, ...]) -> sa.TextClause:
    """One UPDATE appending each missing code to the live ``code`` rows.

    jsonb containment of a one-element array (``permissions @> '["x"]'``)
    is the documented membership test for a string element of a jsonb array.
    """
    params: dict[str, str] = {"code": code}
    additions: list[str] = []
    missing: list[str] = []
    for index, permission in enumerate(permissions):
        name = f"permission_{index}"
        params[name] = permission
        element = f"jsonb_build_array(CAST(:{name} AS text))"
        additions.append(f"CASE WHEN permissions @> {element} THEN '[]'::jsonb ELSE {element} END")
        missing.append(f"NOT (permissions @> {element})")
    return sa.text(
        f"UPDATE roles SET permissions = permissions || {' || '.join(additions)}, "
        "revision = revision + 1 "
        "WHERE code = :code AND deleted_at IS NULL "
        f"AND ({' OR '.join(missing)})"
    ).bindparams(**params)


def upgrade() -> None:
    for code, permissions in GRANTS.items():
        statement = _grant_statement(code, permissions)
        if op.get_context().as_sql:  # offline (--sql) rendering: no row count
            op.execute(statement)
            continue
        changed = op.get_bind().execute(statement).rowcount
        logger.info(
            "routed-duty permissions: granted %s to %d live %s role(s)",
            ", ".join(permissions),
            changed,
            code,
        )


def downgrade() -> None:
    # Intentionally a no-op; see the module docstring.
    pass
