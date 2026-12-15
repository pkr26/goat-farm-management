"""Index the idempotency claim limits by account, farm and claim time.

Revision ID: f6b8d0a2c4e9
Revises: e7b9d1f3a5c8

platform-01 replaces the weekly per-account record quota with an hourly
claim-rate guard and a live-record backstop. Both read one account's newest
claims on one farm, so this revision adds
``ix_idempotency_records_actor_created`` on (farm_id, actor_id, created_at),
carrying expires_at in the leaf for the live-record count. It adds an index
only: no row is read, written or backfilled, and existing records simply stop
counting toward a weekly quota.

The index is built inside the migration's transaction, not CONCURRENTLY. A
concurrent build needs an autocommit block, which commits every earlier
revision of the same run before env.py grants the runtime logins their
privileges, so a grant that fails could no longer roll the release back
(ops-01: a schema change and its grants commit or roll back together). The
plain build holds a SHARE lock on idempotency_records for its duration:
keyed saves wait, they do not fail. Measured on PostgreSQL 14, that is about
12 ms for 30,000 records (a week of a large farm's saves), 0.2 s for
300,000 and 0.5 s for a million. env.py's lock_timeout bounds the wait for
the lock itself.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f6b8d0a2c4e9"
down_revision: str | Sequence[str] | None = "e7b9d1f3a5c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_idempotency_records_actor_created"
TABLE_NAME = "idempotency_records"


def upgrade() -> None:
    op.create_index(
        INDEX_NAME,
        TABLE_NAME,
        ["farm_id", "actor_id", "created_at"],
        postgresql_include=["expires_at"],
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name=TABLE_NAME)
