"""an estimated pregnancy's loss window runs from its confirmation

Revision ID: c5e7f9b1d3a6
Revises: a9c1e3f5b7d2
Create Date: 2026-12-08 00:00:00.000000+00:00

breeding-fu-01 (D2). A pregnancy recorded from an estimated service date
(breeding-01: a doe bought in kid, the seller's "six months pregnant") can
kid from its confirmation to 200 days after it (record_kidding), but a loss
was accepted only up to the ESTIMATE + 200 days: mark_aborted and this
CHECK anchored on the breeding_date. With the estimate about 183 days before
the confirmation, a loss could be recorded for about 17 days, after which
the doe stayed recorded as pregnant (in a pregnancy pen, on the richer
ration, unservable, with an overdue kidding-due duty) until she was sold.

Upgrade replaces ck_breeding_loss_within_max_gestation with the same CHECK
plus one more case: an estimated row (service_date_estimated) with a
confirmation may record a loss up to ultrasound_result_date + 200. Every
row valid before stays valid (the new CHECK only widens), so no data moves.

Downgrade restores the older CHECK. It refuses, naming the first record,
while a recorded loss lies beyond its breeding_date + 200 (other than the
administrative ANIMAL_STATUS_CHANGE close): such a loss is legal only under
the new rule, and the older constraint would abort mid-walk with a bare
CheckViolation. Reconcile that record (its loss date) before downgrading.
"""

from collections.abc import Sequence

from sqlalchemy import text

from alembic import op

revision: str = "c5e7f9b1d3a6"
down_revision: str | Sequence[str] | None = "a9c1e3f5b7d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "ck_breeding_loss_within_max_gestation"
TABLE = "breeding_records"

# Frozen literals: a migration never imports application constants.
OLD_CHECK = (
    "loss_date IS NULL OR loss_cause = 'ANIMAL_STATUS_CHANGE' OR loss_date <= breeding_date + 200"
)
NEW_CHECK = (
    "loss_date IS NULL OR loss_cause = 'ANIMAL_STATUS_CHANGE' "
    "OR loss_date <= breeding_date + 200 "
    "OR (service_date_estimated IS TRUE AND ultrasound_result_date IS NOT NULL "
    "AND loss_date <= ultrasound_result_date + 200)"
)
# The rows only the new rule admits.
INCOMPATIBLE_WITH_OLD_SQL = (
    "SELECT id FROM breeding_records "
    "WHERE loss_date IS NOT NULL AND loss_cause <> 'ANIMAL_STATUS_CHANGE' "
    "AND loss_date > breeding_date + 200 "
    "ORDER BY id LIMIT 1"
)
REFUSAL = (
    "Cannot restore the 200-day loss window on the breeding date while breeding record "
    "{record} records a loss beyond day 200 of its estimated service date (allowed since "
    "breeding-fu-01 up to 200 days after its confirmation); reconcile that record's loss "
    "date before downgrading"
)


def _refuse_rows_only_the_new_rule_admits() -> None:
    """House preflight (see d1e2f3a4b5c6): refuse the narrowing downgrade
    while a live row would violate the older CHECK, instead of aborting
    mid-walk with a CheckViolation that names only the constraint."""
    if op.get_context().as_sql:
        message = REFUSAL.format(record="%").replace("'", "''")
        op.execute(
            "DO $$ DECLARE incompatible_id bigint; BEGIN "
            f"SELECT id INTO incompatible_id FROM ({INCOMPATIBLE_WITH_OLD_SQL}) AS incompatible; "
            "IF incompatible_id IS NOT NULL THEN "
            f"RAISE EXCEPTION '{message}', incompatible_id; "
            "END IF; END $$"
        )
        return
    incompatible_id = op.get_bind().execute(text(INCOMPATIBLE_WITH_OLD_SQL)).scalar_one_or_none()
    if incompatible_id is not None:
        raise RuntimeError(REFUSAL.format(record=incompatible_id))


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, NEW_CHECK)


def downgrade() -> None:
    _refuse_rows_only_the_new_rule_admits()
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, OLD_CHECK)
