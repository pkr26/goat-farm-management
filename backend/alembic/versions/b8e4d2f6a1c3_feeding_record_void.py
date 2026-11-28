"""void and replace a feeding entry

Revision ID: b8e4d2f6a1c3
Revises: 424858f3be22
Create Date: 2026-11-27 00:00:00.000000+00:00

ui-bug-04 (UI-018): a feeding_records row had no void state, so a typo (144
for 14.4) counted toward the shift's plan for good, debited that much
ready-mixed stock and stayed in history. POST /api/feeding/records/{id}/void
now cancels an entry, returns the stock it debited and, for a correction,
records its replacement in the same transaction.

Upgrade (schema only, no row is touched): feeding_records gains
- voided_at (naive UTC, like every stored timestamp), voided_by_id (FK users,
  ON DELETE RESTRICT) and void_reason varchar(255), all NULL;
- replaced_by_id (FK feeding_records, ON DELETE RESTRICT), NULL;
- CHECK ck_feeding_records_void_state, mirroring ck_transactions_void_state:
  all three void columns NULL, or voided_at with a non-blank reason;
- CHECK ck_feeding_records_replacement: only a voided row names a
  replacement, and never itself.
Existing rows are all active (NULL), which satisfies both CHECKs.

Downgrade. The older release has no void: it would count a cancelled entry
toward the plan again (a shift wrongly showing done, so a pen may go unfed)
and list it as fed in history, while the stock it debited has already gone
back. So the rows in exactly that state (voided_at IS NOT NULL) are deleted,
their count logged; every replacement is an ordinary entry and stays. The
constraints and columns are then dropped. The void reasons are lost on a
downgrade; re-upgrading cannot bring the cancelled rows back.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8e4d2f6a1c3"
down_revision: str | Sequence[str] | None = "424858f3be22"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "feeding_records"
VOID_STATE = "ck_feeding_records_void_state"
REPLACEMENT = "ck_feeding_records_replacement"
VOIDED_BY_FK = "feeding_records_voided_by_id_fkey"
REPLACED_BY_FK = "feeding_records_replaced_by_id_fkey"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("voided_at", sa.DateTime(), nullable=True))
    op.add_column(TABLE, sa.Column("voided_by_id", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("void_reason", sa.String(length=255), nullable=True))
    op.add_column(TABLE, sa.Column("replaced_by_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        VOIDED_BY_FK, TABLE, "users", ["voided_by_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_foreign_key(
        REPLACED_BY_FK, TABLE, TABLE, ["replaced_by_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_check_constraint(
        VOID_STATE,
        TABLE,
        "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
        "(voided_at IS NOT NULL AND void_reason IS NOT NULL AND btrim(void_reason) <> '')",
    )
    op.create_check_constraint(
        REPLACEMENT,
        TABLE,
        "replaced_by_id IS NULL OR (voided_at IS NOT NULL AND replaced_by_id <> id)",
    )


def downgrade() -> None:
    op.drop_constraint(REPLACEMENT, TABLE, type_="check")
    op.drop_constraint(VOID_STATE, TABLE, type_="check")
    # Drop the self-reference first: a chain (A replaced by B, B later
    # corrected too) would otherwise make the delete below order-dependent.
    op.drop_constraint(REPLACED_BY_FK, TABLE, type_="foreignkey")
    op.drop_constraint(VOIDED_BY_FK, TABLE, type_="foreignkey")
    deleted = op.get_bind().execute(
        sa.text("DELETE FROM feeding_records WHERE voided_at IS NOT NULL")
    )
    logger.info(
        "feeding_records: removed %d cancelled entr%s (the older release has no void)",
        deleted.rowcount,
        "y" if deleted.rowcount == 1 else "ies",
    )
    op.drop_column(TABLE, "replaced_by_id")
    op.drop_column(TABLE, "void_reason")
    op.drop_column(TABLE, "voided_by_id")
    op.drop_column(TABLE, "voided_at")
