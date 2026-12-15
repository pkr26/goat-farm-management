"""tablet_devices: the shared tablets a manager enrolled at "Set up this tablet"

Revision ID: e7b9d1f3a5c8
Revises: d0e2f4a6b8c1
Create Date: 2026-12-11 00:00:00.000000+00:00

security-02 (be-auth-api-5, x-tenancy-platform-2). The worker roster behind
the tablet's tap-your-name screen is unauthenticated, and one IP-agnostic
per-farm budget (30 admitted calls per window) let anyone on the internet
blank a farm's own tablet. A manager now enrols the tablet inside "Set up
this tablet" (POST /api/team/tablets). The tablet keeps a random 256-bit
device token in an httpOnly cookie, and a live device of the farm skips the
anonymous budgets for a budget of its own.

Upgrade (schema only; nothing is backfilled, so a tablet pinned before this
release keeps today's anonymous path until a manager sets it up again):

1. tablet_devices: id, farm_id (FK farms ON DELETE CASCADE), token_sha256
   (the token's SHA-256 in lowercase hex, unique; the token itself is never
   stored), an optional label (1-60 characters, not blank),
   created_by_user_id (FK users), created_at, last_seen_at and revoked_at.
2. ix_tablet_devices_farm_revoked on (farm_id, revoked_at), the Team page's
   list and the enrolment cap's count.
3. trg_tablet_devices_farm_actor_insert / _update: the existing
   enforce_farm_actor_attribution() guard (fb2c3d4e5f6a) keeps the enroller
   an owner or member of the farm.

Downgrade drops the triggers, the index and the table. The older release has
no enrolled tablets: every tablet takes the anonymous roster path again and
the cookie it holds is ignored; after a re-upgrade each tablet must be set up
again. The number of rows dropped is logged.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7b9d1f3a5c8"
down_revision: str | Sequence[str] | None = "d0e2f4a6b8c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "tablet_devices"
_UTC_NOW = sa.text("timezone('UTC', now())")
_ACTOR_TRIGGER = "trg_tablet_devices_farm_actor"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=60), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'", name="ck_tablet_devices_token_sha256"
        ),
        sa.CheckConstraint(
            "label IS NULL OR (btrim(label) <> '' AND char_length(label) <= 60)",
            name="ck_tablet_devices_label",
        ),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256", name="uq_tablet_devices_token_sha256"),
    )
    # A brand-new, empty table: a plain in-transaction index build takes no time.
    op.create_index("ix_tablet_devices_farm_revoked", TABLE, ["farm_id", "revoked_at"])
    op.execute(
        f"CREATE TRIGGER {_ACTOR_TRIGGER}_insert BEFORE INSERT ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION enforce_farm_actor_attribution('created_by_user_id')"
    )
    op.execute(
        f"CREATE TRIGGER {_ACTOR_TRIGGER}_update "
        f"BEFORE UPDATE OF farm_id, created_by_user_id ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION enforce_farm_actor_attribution('created_by_user_id')"
    )


def downgrade() -> None:
    dropped = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    if dropped:
        logger.warning(
            "Dropping %s tablet_devices row(s): every enrolled tablet takes the anonymous "
            "roster path again and must be set up again after a re-upgrade",
            dropped,
        )
    op.execute(f"DROP TRIGGER {_ACTOR_TRIGGER}_update ON {TABLE}")
    op.execute(f"DROP TRIGGER {_ACTOR_TRIGGER}_insert ON {TABLE}")
    op.drop_index("ix_tablet_devices_farm_revoked", table_name=TABLE)
    op.drop_table(TABLE)
