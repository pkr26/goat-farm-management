"""role_preset_changes: what a preset data migration changed, and the owner notice it opened

Revision ID: a4c6e8f0b2d5
Revises: f1a3c5e7b9d2
Create Date: 2026-12-10 00:00:00.000000+00:00

ui-bug-01 (UI decisions 2 and 3). Data migration b5d7f9a1c3e6 takes Plan
(simulation.view) and Money (finance.view) off every unedited Farm Manager
role, and the farm owner gets a one-time Team-page notice to keep the role as
it is or give them back. This schema revision adds the table that holds that
fact. It changes no existing row.

Why a table and not the security_events ledger: the parked design derived
"this migration trimmed this role", "the notice is still open" and "the
owner answered it" from security_events, a shared, append-only ledger whose
events were each written for another purpose (another migration's
team.role.preset_migrated, a delegated team admin's team.role.update, text
rewrites) and which may be archived (fa1b2c3d4e5f's downgrade refuses while
it holds rows). Five verification rounds each found an event one of its
three readers misread. Here each change is one explicit row with a single
writer per transition, so no reader interprets history.

Upgrade, role_preset_changes:

- farm_id (FK farms, as roles.farm_id) and role_id, with the tenant
  composite FK fk_role_preset_changes_role (farm_id, role_id) -> roles
  (farm_id, id) ON DELETE CASCADE; migration (the data revision's id);
  UNIQUE (farm_id, role_id, migration), so a later migration gets its own row
  and never replaces this one's notice;
- removed_permissions, previous_permissions, written_permissions (jsonb
  arrays): exactly what the data revision took away, the array before it
  and the array it wrote;
- previous_description, written_description, description_changed;
- notice_kind (manager_plan_and_money) and notice_status (open, kept,
  given_back, owner_edited), both NULL on a change that asks nothing (a text
  rewrite); settled_at is set exactly when the status is a settled one;
- created_at.

trg_role_preset_changes_settle_once (function
guard_role_preset_change_update) refuses every UPDATE except an open notice
settled once (open -> kept | given_back | owner_edited, with settled_at set
and every other column unchanged). The application's only writer of that
transition is services.role_change_notices._settle, for the farm owner only.
DELETE stays allowed: the role FK cascades, a farm purge deletes child-first,
and the data revision's downgrade deletes its own rows.

Downgrade refuses while any row remains (downgrade the data revision that
wrote them first; one `alembic downgrade` run executes every step in one
transaction, so b5d7f9a1c3e6's delete is visible here), then drops the
trigger, the function and the table.

Deploy order: the API from this release reads role_preset_changes (GET
/api/team, PUT /api/team/roles/{role_id} and the notice's dismiss). A
rollback therefore repins the previous API and worker images before running
this downgrade (docs/deployment.md).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a4c6e8f0b2d5"
down_revision: str | Sequence[str] | None = "f1a3c5e7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "role_preset_changes"
# Frozen literals: a migration never imports application vocabularies.
_KINDS = "'manager_plan_and_money'"
_STATUSES = "'open', 'kept', 'given_back', 'owner_edited'"
_SETTLED = "'kept', 'given_back', 'owner_edited'"
_UTC_NOW = sa.text("timezone('UTC', now())")
_GUARD_FUNCTION = "guard_role_preset_change_update"
_GUARD_TRIGGER = "trg_role_preset_changes_settle_once"
_REFUSAL = (
    "role_preset_changes still holds rows; downgrade the data migrations that wrote them first"
)
# Every column except notice_status and settled_at, which a settle sets.
_UNCHANGED_COLUMNS = (
    "id",
    "farm_id",
    "role_id",
    "migration",
    "removed_permissions",
    "previous_permissions",
    "written_permissions",
    "previous_description",
    "written_description",
    "description_changed",
    "notice_kind",
    "created_at",
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("role_id", sa.Integer(), nullable=False),
        sa.Column("migration", sa.String(length=32), nullable=False),
        sa.Column("removed_permissions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("previous_permissions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("written_permissions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("previous_description", sa.String(length=255), nullable=True),
        sa.Column("written_description", sa.String(length=255), nullable=True),
        sa.Column("description_changed", sa.Boolean(), nullable=False),
        sa.Column("notice_kind", sa.String(length=40), nullable=True),
        sa.Column("notice_status", sa.String(length=16), nullable=True),
        sa.Column("settled_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(removed_permissions) = 'array'",
            name="ck_role_preset_changes_removed_permissions_json_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(previous_permissions) = 'array'",
            name="ck_role_preset_changes_previous_permissions_json_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(written_permissions) = 'array'",
            name="ck_role_preset_changes_written_permissions_json_array",
        ),
        sa.CheckConstraint(f"notice_kind IN ({_KINDS})", name="ck_role_preset_changes_notice_kind"),
        sa.CheckConstraint(
            f"notice_status IN ({_STATUSES})", name="ck_role_preset_changes_notice_status"
        ),
        sa.CheckConstraint(
            "(notice_kind IS NULL) = (notice_status IS NULL) "
            "AND (notice_kind IS NULL OR removed_permissions <> '[]'::jsonb)",
            name="ck_role_preset_changes_notice_shape",
        ),
        sa.CheckConstraint(
            f"(settled_at IS NOT NULL) = COALESCE(notice_status IN ({_SETTLED}), false)",
            name="ck_role_preset_changes_settled",
        ),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(
            ["farm_id", "role_id"],
            ["roles.farm_id", "roles.id"],
            name="fk_role_preset_changes_role",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "farm_id", "role_id", "migration", name="uq_role_preset_changes_role_migration"
        ),
    )
    unchanged = "\n               AND ".join(
        f"NEW.{column} IS NOT DISTINCT FROM OLD.{column}" for column in _UNCHANGED_COLUMNS
    )
    op.execute(
        f"""
        CREATE FUNCTION {_GUARD_FUNCTION}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- An open notice is settled once, by the farm owner's answer
            -- (services.role_change_notices._settle); nothing else changes.
            IF OLD.notice_status IS NOT DISTINCT FROM 'open'
               AND NEW.notice_status IN ({_SETTLED})
               AND NEW.settled_at IS NOT NULL
               AND {unchanged}
            THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'role_preset_changes: only an open notice can be settled, once'
                USING ERRCODE = '23514';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER {_GUARD_TRIGGER} BEFORE UPDATE ON {TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION {_GUARD_FUNCTION}()"
    )


def downgrade() -> None:
    # Works offline too: the check runs in the database, not in Python.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM {TABLE}) THEN
                RAISE EXCEPTION '{_REFUSAL}';
            END IF;
        END $$
        """
    )
    op.execute(f"DROP TRIGGER {_GUARD_TRIGGER} ON {TABLE}")
    op.execute(f"DROP FUNCTION {_GUARD_FUNCTION}()")
    op.drop_table(TABLE)
