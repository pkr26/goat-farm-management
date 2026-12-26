"""the dam's ET and tetanus status at kidding, each kid's colostral ET flag, a litter's coccidiosis

Revision ID: e5a7c9b1d3f6
Revises: c8e0a2b4d6f9
Create Date: 2026-12-21 00:00:00.000000+00:00

kidding-litter-and-colostrum. The owner's research register of 18 December 2026
(Q4, Q6, H06-PARTIAL, LITTER-CHECKS; docs/clinical-decisions-2026-12.md):

* a kidding records the dam's ET and tetanus status, BOOSTED or NOT_BOOSTED (a
  dose that boosted or completed her course in her pre-kidding window), and
  each kid's colostral ET protection (dam BOOSTED, colostrum within 2 h, not
  rejected). A kid without it gets its ET at 7 days old;
* a litter's confirmed coccidiosis (scours with oocysts, or a post-mortem)
  puts toltrazuril at the day-28 litter check of the rest of its kidding
  window and of the same window next year.

Upgrade:

1. kidding_records.dam_et_status and dam_tt_status VARCHAR(12) NULL, each with
   a CHECK admitting NULL, BOOSTED or NOT_BOOSTED.
2. kidding_records.coccidiosis_confirmed_on DATE NULL, coccidiosis_recorded_by_id
   (users.id) and coccidiosis_recorded_at, with CHECKs: the confirmation is on
   or after the kidding, and is recorded with its time.
3. kid_entries.colostral_et_protected BOOLEAN NULL, with a CHECK keeping it
   NULL on a stillborn kid.

No backfill: a record from before this release keeps NULL (not recorded), which
every reader treats as before (the schedule page and the kids' rounds then read
the dam's protection from her doses, services/health.et_dam_protection).

Downgrade drops the constraints and the columns. The older release has no such
facts: the stored statuses, the kids' flags and the coccidiosis confirmations
are lost (their counts are logged). Duties this release created from them (a
kid's day-7 ET, the toltrazuril clause of a day-28 check) stay on the board as
they are.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5a7c9b1d3f6"
down_revision: str | Sequence[str] | None = "c8e0a2b4d6f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "kidding-litter-and-colostrum"
# Frozen literals: a migration never imports application constants.
STATUS_VALUES = "'BOOSTED', 'NOT_BOOSTED'"


def _log_count(what: str, sql: str) -> None:
    """Log a count before the downgrade drops it; offline (--sql) there is none."""
    if op.get_context().as_sql:
        return
    count = op.get_bind().execute(sa.text(sql)).scalar_one()
    logger.info("%s: downgrade drops %s: %d", LOG, what, count)


def upgrade() -> None:
    op.add_column("kidding_records", sa.Column("dam_et_status", sa.String(length=12)))
    op.add_column("kidding_records", sa.Column("dam_tt_status", sa.String(length=12)))
    op.create_check_constraint(
        "ck_kidding_records_dam_et_status",
        "kidding_records",
        f"dam_et_status IS NULL OR dam_et_status IN ({STATUS_VALUES})",
    )
    op.create_check_constraint(
        "ck_kidding_records_dam_tt_status",
        "kidding_records",
        f"dam_tt_status IS NULL OR dam_tt_status IN ({STATUS_VALUES})",
    )
    op.add_column("kidding_records", sa.Column("coccidiosis_confirmed_on", sa.Date()))
    op.add_column(
        "kidding_records",
        sa.Column(
            "coccidiosis_recorded_by_id",
            sa.Integer(),
            sa.ForeignKey("users.id", name="kidding_records_coccidiosis_recorded_by_id_fkey"),
        ),
    )
    op.add_column("kidding_records", sa.Column("coccidiosis_recorded_at", sa.DateTime()))
    op.create_check_constraint(
        "ck_kidding_records_coccidiosis_after_kidding",
        "kidding_records",
        "coccidiosis_confirmed_on IS NULL OR coccidiosis_confirmed_on >= date",
    )
    op.create_check_constraint(
        "ck_kidding_records_coccidiosis_recorded",
        "kidding_records",
        "(coccidiosis_confirmed_on IS NULL) = (coccidiosis_recorded_at IS NULL)",
    )
    op.add_column("kid_entries", sa.Column("colostral_et_protected", sa.Boolean()))
    op.create_check_constraint(
        "ck_kid_entries_stillborn_no_colostral_flag",
        "kid_entries",
        "status <> 'STILLBORN' OR colostral_et_protected IS NULL",
    )


def downgrade() -> None:
    _log_count(
        "dams' stored ET or tetanus statuses",
        "SELECT count(*) FROM kidding_records "
        "WHERE dam_et_status IS NOT NULL OR dam_tt_status IS NOT NULL",
    )
    _log_count(
        "litters' coccidiosis confirmations",
        "SELECT count(*) FROM kidding_records WHERE coccidiosis_confirmed_on IS NOT NULL",
    )
    _log_count(
        "kids' colostral ET flags",
        "SELECT count(*) FROM kid_entries WHERE colostral_et_protected IS NOT NULL",
    )
    op.drop_constraint("ck_kid_entries_stillborn_no_colostral_flag", "kid_entries", type_="check")
    op.drop_column("kid_entries", "colostral_et_protected")
    op.drop_constraint("ck_kidding_records_coccidiosis_recorded", "kidding_records", type_="check")
    op.drop_constraint(
        "ck_kidding_records_coccidiosis_after_kidding", "kidding_records", type_="check"
    )
    op.drop_column("kidding_records", "coccidiosis_recorded_at")
    op.drop_column("kidding_records", "coccidiosis_recorded_by_id")
    op.drop_column("kidding_records", "coccidiosis_confirmed_on")
    op.drop_constraint("ck_kidding_records_dam_tt_status", "kidding_records", type_="check")
    op.drop_constraint("ck_kidding_records_dam_et_status", "kidding_records", type_="check")
    op.drop_column("kidding_records", "dam_tt_status")
    op.drop_column("kidding_records", "dam_et_status")
