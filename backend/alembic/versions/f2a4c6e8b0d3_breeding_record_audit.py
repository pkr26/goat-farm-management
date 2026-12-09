"""append-only audit trail for breeding records (pregnancy rechecks)

Revision ID: f2a4c6e8b0d3
Revises: e4b6d8f0a2c5
Create Date: 2026-12-06 00:00:00.000000+00:00

breeding-04 phase A (domain-osmanabadi-telangana-11, UI-024). A pregnancy
check now has three answers: pregnant, not pregnant, or not sure. A scan
that could not tell leaves the service open (PENDING), closes the current
pregnancy-check duty and plans a new one (POST /api/breeding/{id}/recheck,
or the ultrasound route's INCONCLUSIVE result). Each such recheck is kept as
a row of the new breeding_record_audit table.

Upgrade (schema only; no existing row is touched or backfilled):

1. breeding_record_audit: action (RECHECK_SCHEDULED; RESULT_CORRECTED is
   reserved for the owner's correction of a recorded result, phase B), the
   outcome before and after, previous_values JSONB (a recheck: the planned
   check date it replaced and the duties it closed), evidence_date (the scan
   that could not tell), recheck_on, an optional reason, actor_id (FK users,
   ON DELETE RESTRICT), acted_at, and superseded_record_id (phase B). Both
   record references are tenant composite FKs onto breeding_records
   (farm_id, id), ON DELETE CASCADE. CHECKs pin the vocabularies and each
   action's shape.
2. Indexes on (farm_id, breeding_record_id, id) and, partial, on
   (farm_id, superseded_record_id).
3. trg_breeding_record_audit_immutable refuses every UPDATE, and every
   DELETE while the record a row describes still exists. A farm purge
   deletes the farm's breeding records; the cascading FKs then delete these
   rows, and the trigger lets them go because their record is gone (the
   be-migrations-3 lesson: an append-only table must not block a tenant's
   deletion).
4. trg_breeding_record_audit_farm_actor: the existing
   enforce_farm_actor_attribution() guard (fb2c3d4e5f6a) on actor_id.

Downgrade drops the triggers, the function, the indexes and the table. The
older release has no recheck: a rescheduled record keeps its moved planned
check date and its open recheck duty, both of which the older release reads
as an ordinary planned pregnancy check, but the history of who scheduled the
recheck and why is lost (the number of rows dropped is logged).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f2a4c6e8b0d3"
down_revision: str | Sequence[str] | None = "e4b6d8f0a2c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "breeding_record_audit"
# Frozen literals: a migration never imports application vocabularies.
_ACTIONS = "'RESULT_CORRECTED', 'RECHECK_SCHEDULED'"
_OUTCOMES = "'PENDING', 'CONFIRMED_PREGNANT', 'FAILED', 'ABORTED', 'UNASSESSED'"
_UTC_NOW = sa.text("timezone('UTC', now())")
_IMMUTABLE_FUNCTION = "breeding_record_audit_immutable"
_IMMUTABLE_TRIGGER = "trg_breeding_record_audit_immutable"
_ACTOR_TRIGGER = "trg_breeding_record_audit_farm_actor_insert"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("breeding_record_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("from_outcome", sa.String(length=20), nullable=False),
        sa.Column("to_outcome", sa.String(length=20), nullable=False),
        sa.Column(
            "previous_values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("evidence_date", sa.Date(), nullable=False),
        sa.Column("recheck_on", sa.Date(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("acted_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.Column("superseded_record_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(f"action IN ({_ACTIONS})", name="ck_breeding_record_audit_action"),
        sa.CheckConstraint(
            f"from_outcome IN ({_OUTCOMES})", name="ck_breeding_record_audit_from_outcome"
        ),
        sa.CheckConstraint(
            f"to_outcome IN ({_OUTCOMES})", name="ck_breeding_record_audit_to_outcome"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(previous_values) = 'object'",
            name="ck_breeding_record_audit_previous_values",
        ),
        sa.CheckConstraint(
            "reason IS NULL OR (btrim(reason) <> '' AND char_length(reason) <= 4000)",
            name="ck_breeding_record_audit_reason",
        ),
        sa.CheckConstraint(
            "(action = 'RECHECK_SCHEDULED' AND from_outcome = 'PENDING' "
            "AND to_outcome = 'PENDING' AND recheck_on IS NOT NULL "
            "AND recheck_on > evidence_date AND superseded_record_id IS NULL) OR "
            "(action = 'RESULT_CORRECTED' AND recheck_on IS NULL AND reason IS NOT NULL)",
            name="ck_breeding_record_audit_shape",
        ),
        sa.CheckConstraint(
            "superseded_record_id IS NULL OR superseded_record_id <> breeding_record_id",
            name="ck_breeding_record_audit_superseded_other",
        ),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["farm_id", "breeding_record_id"],
            ["breeding_records.farm_id", "breeding_records.id"],
            name="fk_breeding_record_audit_record",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "superseded_record_id"],
            ["breeding_records.farm_id", "breeding_records.id"],
            name="fk_breeding_record_audit_superseded",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    # A brand-new, empty table: plain in-transaction index builds take no time.
    op.create_index(
        "ix_breeding_record_audit_farm_record",
        TABLE,
        ["farm_id", "breeding_record_id", "id"],
    )
    op.create_index(
        "ix_breeding_record_audit_farm_superseded",
        TABLE,
        ["farm_id", "superseded_record_id"],
        postgresql_where=sa.text("superseded_record_id IS NOT NULL"),
    )

    op.execute(
        f"""
        CREATE FUNCTION {_IMMUTABLE_FUNCTION}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- The history leaves only with the record it describes. A farm
            -- purge deletes the farm's breeding records; the cascading
            -- foreign keys then delete these rows after their record is
            -- already gone, so the deletion goes through.
            IF TG_OP = 'DELETE' AND (
                NOT EXISTS (
                    SELECT 1 FROM breeding_records
                    WHERE farm_id = OLD.farm_id AND id = OLD.breeding_record_id
                )
                OR (
                    OLD.superseded_record_id IS NOT NULL
                    AND NOT EXISTS (
                        SELECT 1 FROM breeding_records
                        WHERE farm_id = OLD.farm_id AND id = OLD.superseded_record_id
                    )
                )
            ) THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'breeding_record_audit is append-only'
                USING ERRCODE = '23514';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER {_IMMUTABLE_TRIGGER} BEFORE UPDATE OR DELETE ON {TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION {_IMMUTABLE_FUNCTION}()"
    )
    op.execute(
        f"CREATE TRIGGER {_ACTOR_TRIGGER} BEFORE INSERT ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION enforce_farm_actor_attribution('actor_id')"
    )


def downgrade() -> None:
    dropped = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    if dropped:
        logger.warning(
            "Dropping %s breeding_record_audit row(s): the recheck history is lost on a "
            "downgrade; the moved check dates and open recheck duties stay",
            dropped,
        )
    op.execute(f"DROP TRIGGER {_ACTOR_TRIGGER} ON {TABLE}")
    op.execute(f"DROP TRIGGER {_IMMUTABLE_TRIGGER} ON {TABLE}")
    op.execute(f"DROP FUNCTION {_IMMUTABLE_FUNCTION}()")
    op.drop_index("ix_breeding_record_audit_farm_superseded", table_name=TABLE)
    op.drop_index("ix_breeding_record_audit_farm_record", table_name=TABLE)
    op.drop_table(TABLE)
