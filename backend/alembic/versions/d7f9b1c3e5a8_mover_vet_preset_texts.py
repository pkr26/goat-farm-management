"""truthful Animal Mover and Veterinarian preset texts; warn about feeding Movers and team admins

Revision ID: d7f9b1c3e5a8
Revises: c5e7f9b1d3a6
Create Date: 2026-12-08 00:00:00.000000+00:00

duties-fu-02 (duties-08 rollout follow-through). duties-08 routed the monthly
weighing round to the Animal Mover (animals.weight) and the 45-day quarantine
protocol to the Veterinarian (purchases.view), and app/permissions.py seeds
both presets with texts that say so. Revision 7c3a5e9b1d24 granted the codes
to existing farms but, by design, rewrote no text, and seed_default_roles
never rewrites a stored preset. So a farm seeded before duties-08 still shows
"Moves animals between buckets; completes bucket-move duties." and an old Vet
text on its Team page, which leave the new duties out.

Upgrade, LIVE rows only (deleted_at IS NULL), preset codes MOVER and VET only:

- A row whose description is still exactly a text an earlier release seeded
  (OLD_MOVER_DESCRIPTION; OLD_VET_ORIGINAL_DESCRIPTION, seeded in the first
  days before the Vet text named kiddings; OLD_VET_DESCRIPTION, seeded from
  then until duties-08; all frozen from git history of app/permissions.py)
  gets the current seeded text, and its revision goes up exactly once, so a
  role-editor form opened before the upgrade gets the optimistic-concurrency
  409 instead of writing the old text back.
- Only where the row holds what the new text adds to the old one (REWRITES):
  a Mover that records weights (animals.weight); a Vet that can open purchase
  batches (purchases.view), and for the first Vet text also records kiddings
  (kidding.manage). 7c3a5e9b1d24 granted the first two to every live Mover
  and Vet; a row the owner has since taken them from keeps its old text,
  which claims less but nothing false.
- A text the owner wrote, a NULL text, tombstoned rows, custom roles (code
  NULL) and every other preset are never touched, and a rerun changes nothing.
- Every changed row gets one append-only security_events row
  (team.role.preset_migrated) naming the farm, the role, its new revision and
  this migration, with removed_permissions [] and granted_permissions []
  (only the text moved). The Team page's role-change notice (ui-bug-01,
  app.api.team) reads only events that removed something.

The same upgrade logs a WARNING for each of these and changes no data:

- a live MOVER role that holds feeding.manage and animals.weight: a
  customised Mover that also feeds now records the weights its rations are
  sized from (UI decision 5, segregation of duties);
- a live role holding team.manage without animals.weight or purchases.view:
  app.api.team._guard_role_scope lets a non-owner manage only roles whose
  whole permission set they hold, so since 7c3a5e9b1d24 this delegated team
  admin can no longer manage Movers (animals.weight) or Vets (purchases.view).
  The guard does not look at the role's code, so neither does the warning.

7c3a5e9b1d24 itself wrote no security_events rows for its grants. It was
already committed on main when that gap was found, so no rows are fabricated
after the fact (docs/authentication.md).

Downgrade gives the last old text (LAST_OLD_DESCRIPTIONS) back to a live
MOVER / VET row only when it still carries the new text AND this migration
rewrote it (an upgrade event of this migration names the row). A row seeded
with the new text keeps it: the previous release seeds that same text, so the
downgrade puts back exactly what the upgrade changed. If the ledger was
archived before the downgrade, every row keeps the new text, which the
previous release also writes. Each changed row's revision goes up once. The
downgrade writes no security event: a downgrade that also crosses the
ledger's own revision (fa1b2c3d4e5f) must find the ledger empty.
"""

import json
import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7f9b1c3e5a8"
down_revision: str | Sequence[str] | None = "c5e7f9b1d3a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
EVENT = "team.role.preset_migrated"
NEW_MOVER_DESCRIPTION = (
    "Moves animals between buckets; completes bucket-move duties and records weights on weigh days."
)
NEW_VET_DESCRIPTION = (
    "Examines animals, records health events, ultrasounds, vaccinations and "
    "kiddings, and runs the quarantine health protocol for purchase batches."
)
NEW_DESCRIPTIONS: dict[str, str] = {"MOVER": NEW_MOVER_DESCRIPTION, "VET": NEW_VET_DESCRIPTION}
# Seeded from the first commit (44df6391) until duties-08 (1c38d1da).
OLD_MOVER_DESCRIPTION = "Moves animals between buckets; completes bucket-move duties."
# Seeded from the first commit until ed69f361 named kiddings.
OLD_VET_ORIGINAL_DESCRIPTION = (
    "Examines animals, records health events, ultrasounds and vaccinations."
)
# Seeded from ed69f361 until duties-08.
OLD_VET_DESCRIPTION = (
    "Examines animals, records health events, ultrasounds, vaccinations and kiddings."
)
# (preset code, old seeded text, what the new text claims beyond the old one
# and the row must therefore hold).
REWRITES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("MOVER", OLD_MOVER_DESCRIPTION, ("animals.weight",)),
    ("VET", OLD_VET_ORIGINAL_DESCRIPTION, ("kidding.manage", "purchases.view")),
    ("VET", OLD_VET_DESCRIPTION, ("purchases.view",)),
)
# What the downgrade gives back: the text the release before duties-08 seeded.
LAST_OLD_DESCRIPTIONS: dict[str, str] = {
    "MOVER": OLD_MOVER_DESCRIPTION,
    "VET": OLD_VET_DESCRIPTION,
}
SUMMARIES: dict[str, str] = {
    "MOVER": "migration rewrote the Animal Mover preset description",
    "VET": "migration rewrote the Veterinarian preset description",
}
# The grants 7c3a5e9b1d24 made, and who a delegated admin lacking each can no
# longer manage.
WEIGH = "animals.weight"
FEED = "feeding.manage"
PURCHASES_VIEW = "purchases.view"
TEAM_ADMIN = "team.manage"
FEEDING_MOVER_WARNING = (
    "this role now both feeds and records weights; remove Record weights or move "
    "weighing to the Manager (UI decision 5)"
)


def _element(name: str) -> str:
    """A one-element jsonb array of a bound text parameter.

    jsonb containment of a one-element array (``permissions @> '["x"]'``)
    is the documented membership test for a string element of a jsonb array.
    """
    return f"jsonb_build_array(CAST(:{name} AS text))"


def _upgrade_statement() -> sa.TextClause:
    """Rewrite the old texts and record one event per changed row.

    The guards sit in the UPDATE's own WHERE clause, so a concurrent edit of
    the row is re-checked against them (READ COMMITTED re-evaluation).
    """
    params: dict[str, str] = {}
    rows: list[str] = []
    for index, (code, old, required) in enumerate(REWRITES):
        params |= {
            f"code_{index}": code,
            f"old_{index}": old,
            f"new_{index}": NEW_DESCRIPTIONS[code],
            f"required_{index}": json.dumps(list(required)),
            f"summary_{index}": SUMMARIES[code],
        }
        rows.append(
            f"(CAST(:code_{index} AS text), CAST(:old_{index} AS text), "
            f"CAST(:new_{index} AS text), CAST(:required_{index} AS jsonb), "
            f"CAST(:summary_{index} AS text))"
        )
    return sa.text(
        "WITH changed AS (\n"
        "    UPDATE roles AS r\n"
        "    SET description = rewrite.new_description, revision = r.revision + 1\n"
        f"    FROM (VALUES {', '.join(rows)})\n"
        "        AS rewrite(code, old_description, new_description, required, summary)\n"
        "    WHERE r.code = rewrite.code AND r.deleted_at IS NULL\n"
        "      AND r.description = rewrite.old_description\n"
        "      AND r.permissions @> rewrite.required\n"
        "    RETURNING r.id, r.farm_id, r.code, r.revision, rewrite.summary\n"
        ")\n"
        "INSERT INTO security_events (event, summary, targets)\n"
        "SELECT CAST(:event AS text), summary, jsonb_build_object(\n"
        "    'farm_id', farm_id,\n"
        "    'role_id', id,\n"
        "    'role_code', code,\n"
        "    'revision', revision,\n"
        "    'migration', CAST(:revision_id AS text),\n"
        "    'direction', 'upgrade',\n"
        "    'removed_permissions', '[]'::jsonb,\n"
        "    'granted_permissions', '[]'::jsonb,\n"
        "    'description_updated', true\n"
        ")\n"
        "FROM changed\n"
        "ORDER BY farm_id, id\n"
        "RETURNING targets"
    ).bindparams(**params, event=EVENT, revision_id=revision)


def _downgrade_statement() -> sa.TextClause:
    params: dict[str, str] = {}
    rows: list[str] = []
    for index, (code, new) in enumerate(NEW_DESCRIPTIONS.items()):
        params |= {
            f"code_{index}": code,
            f"new_{index}": new,
            f"old_{index}": LAST_OLD_DESCRIPTIONS[code],
        }
        rows.append(
            f"(CAST(:code_{index} AS text), CAST(:new_{index} AS text), CAST(:old_{index} AS text))"
        )
    return sa.text(
        "UPDATE roles AS r\n"
        "SET description = restore.old_description, revision = r.revision + 1\n"
        f"FROM (VALUES {', '.join(rows)}) AS restore(code, new_description, old_description)\n"
        "WHERE r.code = restore.code AND r.deleted_at IS NULL\n"
        "  AND r.description = restore.new_description\n"
        "  AND EXISTS (\n"
        "      SELECT 1 FROM security_events AS migrated\n"
        "      WHERE migrated.event = CAST(:event AS text)\n"
        "        AND migrated.targets @> jsonb_build_object(\n"
        "            'farm_id', r.farm_id, 'role_id', r.id,\n"
        "            'migration', CAST(:revision_id AS text), 'direction', 'upgrade'\n"
        "        )\n"
        "  )\n"
        "RETURNING r.farm_id, r.id, r.code"
    ).bindparams(**params, event=EVENT, revision_id=revision)


_FEEDING_MOVERS = sa.text(
    "SELECT farm_id, id FROM roles\n"
    "WHERE code = 'MOVER' AND deleted_at IS NULL\n"
    f"  AND permissions @> {_element('feed')} AND permissions @> {_element('weigh')}\n"
    "ORDER BY farm_id, id"
).bindparams(feed=FEED, weigh=WEIGH)

_DELEGATED_ADMINS = sa.text(
    f"SELECT farm_id, id, permissions @> {_element('weigh')} AS weighs,\n"
    f"       permissions @> {_element('purchases_view')} AS views_purchases\n"
    "FROM roles\n"
    f"WHERE deleted_at IS NULL AND permissions @> {_element('team_admin')}\n"
    f"  AND NOT (permissions @> {_element('weigh')}\n"
    f"           AND permissions @> {_element('purchases_view')})\n"
    "ORDER BY farm_id, id"
).bindparams(weigh=WEIGH, purchases_view=PURCHASES_VIEW, team_admin=TEAM_ADMIN)


def _targets(value: object) -> dict[str, object]:
    """A RETURNING jsonb value, whether or not the driver decoded it."""
    decoded = json.loads(value) if isinstance(value, str) else value
    return decoded if isinstance(decoded, dict) else {}


def _warn_feeding_movers(bind: sa.Connection) -> int:
    rows = bind.execute(_FEEDING_MOVERS).all()
    for farm_id, role_id in rows:
        logger.warning(
            "duties-fu-02: farm %d role %d is an Animal Mover that also holds %s: %s",
            farm_id,
            role_id,
            FEED,
            FEEDING_MOVER_WARNING,
        )
    return len(rows)


def _warn_delegated_admins(bind: sa.Connection) -> int:
    rows = bind.execute(_DELEGATED_ADMINS).all()
    for farm_id, role_id, weighs, views_purchases in rows:
        missing = [
            code for code, held in ((WEIGH, weighs), (PURCHASES_VIEW, views_purchases)) if not held
        ]
        managed = " or ".join(
            who for who, held in (("Movers", weighs), ("Vets", views_purchases)) if not held
        )
        logger.warning(
            "duties-fu-02: farm %d role %d holds %s without %s: this delegated team admin "
            "can no longer manage %s (the owner still can)",
            farm_id,
            role_id,
            TEAM_ADMIN,
            " and ".join(missing),
            managed,
        )
    return len(rows)


def upgrade() -> None:
    statement = _upgrade_statement()
    if op.get_context().as_sql:  # offline (--sql) rendering: no result rows, no warnings
        op.execute(statement)
        return
    bind = op.get_bind()
    changed = [_targets(row[0]) for row in bind.execute(statement)]
    logger.info(
        "duties-fu-02: rewrote the old preset text on %d live MOVER and %d live VET role(s)",
        sum(1 for targets in changed if targets.get("role_code") == "MOVER"),
        sum(1 for targets in changed if targets.get("role_code") == "VET"),
    )
    feeding_movers = _warn_feeding_movers(bind)
    delegated_admins = _warn_delegated_admins(bind)
    logger.info(
        "duties-fu-02: %d feeding Mover role(s) and %d delegated team admin role(s) for the "
        "owner to review on the Team page; no permissions were changed",
        feeding_movers,
        delegated_admins,
    )


def downgrade() -> None:
    statement = _downgrade_statement()
    if op.get_context().as_sql:
        op.execute(statement)
        return
    restored = op.get_bind().execute(statement).all()
    for farm_id, role_id, code in sorted(restored):
        logger.info(
            "duties-fu-02 (downgrade): farm %d role %d (%s) has its previous preset text back",
            farm_id,
            role_id,
            code,
        )
    logger.info(
        "duties-fu-02 (downgrade): restored the old preset text on %d role(s)", len(restored)
    )
