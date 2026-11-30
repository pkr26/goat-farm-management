"""bucket ration attribution, change history and the legacy-override archive

Revision ID: c5e7a9b1d3f4
Revises: a2d4f6b8c0e1
Create Date: 2026-11-25 00:00:00.000000+00:00

A bucket_feed_settings row now means "the farm fixes this per-head amount
(kg as fed) for every adult line of the bucket" (segments ALL and FEMALE,
weighed or not; the BREEDING buck line adds its supplement once; creep lines
never read it). Before this release every row was written by the per-line
Edit dialog, which posted that LINE's own kg/head as the BUCKET's setting: a
Recovery creep allowance (0.1-0.3 kg), the buck line's base + 0.5 kg, or a
weighed pre-fill, and the row only ever fed unweighed lines. Read under the
new meaning, a creep-derived Recovery value would cut lactating does to the
creep amount, so no legacy row may stay live.

Schema:
- bucket_feed_settings gains updated_by_id (FK users) and updated_at.
- bucket_feed_setting_history: one row per real change (SET / RESET /
  LEGACY_RESET) with the previous and new amounts, the actor and the time.
- The existing enforce_farm_actor_attribution() trigger (fb2c3d4e5f6a)
  guards both actor columns.

Data (guarded): every pre-existing settings row is in exactly the bad state
described above, because the attribution columns did not exist before this
revision. In one statement each is deleted and archived as LEGACY_RESET
(previous_kg = the old value, unattributed). The feeding page offers the
archived value back as a one-tap "use again", so a deliberate value is not
lost. Owner-decision alternative, not taken: keep the rows as fixed amounts
and archive only implausible ones.

Downgrade restores each archived value the farm has not acted on since (no
current row, and the LEGACY_RESET is still the bucket's latest change), so a
value fixed or reset after the release is never overwritten; then drops the
triggers, the history table and the new columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c5e7a9b1d3f4"
down_revision: str | Sequence[str] | None = "a2d4f6b8c0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen literals: a migration never imports application vocabularies.
_BUCKETS = (
    "'QUARANTINE', 'FOUNDATION', 'BREEDING', 'PREGNANCY_EARLY', 'PREGNANCY_LATE', "
    "'DELIVERY', 'RECOVERY', 'RESTING', 'MALE_KIDS', 'FEMALE_KIDS'"
)
_REASONS = "'SET', 'RESET', 'LEGACY_RESET'"
_UTC_NOW = sa.text("timezone('UTC', now())")
_ACTOR_COLUMNS = (
    ("bucket_feed_settings", "updated_by_id"),
    ("bucket_feed_setting_history", "changed_by_id"),
)


def _ration_kg(column: str) -> str:
    return (
        f"{column} > 0 AND {column} <= 1000000 AND "
        f"{column}::text NOT IN ('NaN', 'Infinity', '-Infinity')"
    )


def _trigger(table: str) -> str:
    return f"trg_{table}_farm_actor"


def upgrade() -> None:
    op.add_column("bucket_feed_settings", sa.Column("updated_by_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "bucket_feed_settings_updated_by_id_fkey",
        "bucket_feed_settings",
        "users",
        ["updated_by_id"],
        ["id"],
    )
    op.add_column(
        "bucket_feed_settings",
        sa.Column("updated_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
    )

    op.create_table(
        "bucket_feed_setting_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("bucket", sa.String(length=20), nullable=False),
        sa.Column("previous_kg", sa.Numeric(precision=15, scale=3), nullable=True),
        sa.Column("new_kg", sa.Numeric(precision=15, scale=3), nullable=True),
        sa.Column("reason", sa.String(length=20), nullable=False),
        sa.Column("changed_by_id", sa.Integer(), nullable=True),
        sa.Column("changed_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.CheckConstraint(f"bucket IN ({_BUCKETS})", name="ck_bucket_feed_setting_history_bucket"),
        sa.CheckConstraint(f"reason IN ({_REASONS})", name="ck_bucket_feed_setting_history_reason"),
        sa.CheckConstraint(
            f"previous_kg IS NULL OR ({_ration_kg('previous_kg')})",
            name="ck_bucket_feed_setting_history_previous_kg",
        ),
        sa.CheckConstraint(
            f"new_kg IS NULL OR ({_ration_kg('new_kg')})",
            name="ck_bucket_feed_setting_history_new_kg",
        ),
        sa.CheckConstraint(
            "(reason = 'SET' AND new_kg IS NOT NULL) OR "
            "(reason IN ('RESET', 'LEGACY_RESET') AND previous_kg IS NOT NULL AND new_kg IS NULL)",
            name="ck_bucket_feed_setting_history_shape",
        ),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(["changed_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    # A brand-new, empty table: a plain in-transaction build takes no time.
    op.create_index(
        "ix_bucket_feed_setting_history_farm_bucket_changed",
        "bucket_feed_setting_history",
        ["farm_id", "bucket", sa.text("changed_at DESC"), sa.text("id DESC")],
    )

    for table, actor_column in _ACTOR_COLUMNS:
        trigger = _trigger(table)
        op.execute(
            f"CREATE TRIGGER {trigger}_insert BEFORE INSERT ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION enforce_farm_actor_attribution('{actor_column}')"
        )
        op.execute(
            f"CREATE TRIGGER {trigger}_update BEFORE UPDATE OF farm_id, {actor_column} "
            f"ON {table} FOR EACH ROW "
            f"EXECUTE FUNCTION enforce_farm_actor_attribution('{actor_column}')"
        )

    # Archive and clear every legacy override in one statement, so nothing is
    # deleted without its archive row (and nothing archived stays live).
    op.execute(
        """
        WITH archived AS (
            DELETE FROM bucket_feed_settings
            RETURNING farm_id, bucket, daily_kg_per_head
        )
        INSERT INTO bucket_feed_setting_history
            (farm_id, bucket, previous_kg, new_kg, reason, changed_by_id)
        SELECT farm_id, bucket, daily_kg_per_head, NULL, 'LEGACY_RESET', NULL
        FROM archived
        ORDER BY farm_id, bucket
        """
    )


def downgrade() -> None:
    # Restore an archived value only where the farm has not acted on that
    # bucket since the archive: no current setting, and the LEGACY_RESET is
    # still the bucket's latest change (a later SET or RESET wins). "Latest"
    # is insertion (id) order: archive rows carry the database clock and
    # later changes the app's.
    op.execute(
        """
        INSERT INTO bucket_feed_settings (farm_id, bucket, daily_kg_per_head)
        SELECT latest.farm_id, latest.bucket, latest.previous_kg
        FROM (
            SELECT DISTINCT ON (farm_id, bucket)
                farm_id, bucket, previous_kg, reason
            FROM bucket_feed_setting_history
            ORDER BY farm_id, bucket, id DESC
        ) AS latest
        WHERE latest.reason = 'LEGACY_RESET'
          AND NOT EXISTS (
              SELECT 1 FROM bucket_feed_settings AS current
              WHERE current.farm_id = latest.farm_id AND current.bucket = latest.bucket
          )
        ORDER BY latest.farm_id, latest.bucket
        """
    )
    for table, _actor_column in reversed(_ACTOR_COLUMNS):
        trigger = _trigger(table)
        op.execute(f"DROP TRIGGER {trigger}_update ON {table}")
        op.execute(f"DROP TRIGGER {trigger}_insert ON {table}")
    op.drop_index(
        "ix_bucket_feed_setting_history_farm_bucket_changed",
        table_name="bucket_feed_setting_history",
    )
    op.drop_table("bucket_feed_setting_history")
    op.drop_column("bucket_feed_settings", "updated_at")
    op.drop_column("bucket_feed_settings", "updated_by_id")
