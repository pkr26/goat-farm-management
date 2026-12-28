"""quarantine protocol v2, round A: the protocol anchor, HS in the protocol, seller doses, own ages

Revision ID: e7a9c1d3f5b8
Revises: c9e1a3b5d7f0
Create Date: 2026-12-27 00:00:00.000000+00:00

quarantine-v2, round A (the owner's research register of 18 December 2026:
H08-QUARANTINE, Q7, Q14, Q18, H06-PARTIAL, H08-GAP; principles audit pa-02,
pa-41 (6); OD-18). The v1 45-day table is replaced outright by protocol v2
(models/helpers QUARANTINE_STEPS): no farm holds goats yet (the owner's update
of 18 December 2026), so there is no protocol-version column and no data step.

Upgrade, in the release's transaction:

1. ``purchase_batches.protocol_anchor_date`` (date, null): day 4 and later of
   a batch's protocol count from it (a late load's cycle anchor; null: the
   purchase date). ck_purchase_batches_protocol_anchor keeps it from the
   purchase date to 3 days after it. ``purchase_batches.hs_in_protocol``
   (boolean, default false): the batch's protocol gives HS on days 18 and 39
   (Q7), fixed at purchase.
2. ``health_events.given_before_purchase`` and ``seller_card_seen`` (boolean,
   default false): a seller's dose, entered from the seller's card, and
   whether the card was seen (R9). ck_health_events_given_before_purchase
   keeps the flag on one animal's VACCINE or DEWORMING record with no batch
   scope and no cost; ck_health_events_seller_card_seen keeps 'card seen' on
   such a dose. Both are written once, at insert: trg_health_events_seller_dose_fixed
   refuses an update that changes either.
3. ``animals.own_age_recorded_on`` (date, null): the day a bought goat's own
   age was recorded (R28).
4. vaccine_deferrals.ck_vaccine_deferrals_reason and
   health_events.ck_health_events_deferral_reasons widen to the two new
   reasons QUARANTINE_DRENCH_SPACING (H08-GAP: 7 days between a quarantine
   drench and PPR, goat pox, FMD, HS or CCPP) and RELEASED_TODAY (OD-18 3.3:
   no vaccine on the day a goat leaves quarantine). Each is dropped and
   re-added NOT VALID and validated inside the run's transaction (ops-01:
   a schema change and its grants commit or roll back together); validation
   cannot fail on data, the narrower constraint held until this revision.

Downgrade: the deferral rows of the two new reasons are deleted
(vaccine_deferrals is append-only, so its immutability trigger is set aside
for that one DELETE and restored; their number is logged: the older release
judges those doses again at its next list), the reasons leave every record's
given-anyway reasons (the doses stay), the narrower CHECKs are restored, the
trigger and the CHECKs go, and the five columns are dropped (the number of
seller doses and recorded ages that lose their flag is logged).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7a9c1d3f5b8"
down_revision: str | Sequence[str] | None = "c9e1a3b5d7f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "quarantine-v2"
REASON_CHECK = "ck_vaccine_deferrals_reason"
GIVEN_CHECK = "ck_health_events_deferral_reasons"
IMMUTABLE_TRIGGER = "trg_vaccine_deferrals_immutable"
ANCHOR_CHECK = "ck_purchase_batches_protocol_anchor"
SELLER_CHECK = "ck_health_events_given_before_purchase"
CARD_CHECK = "ck_health_events_seller_card_seen"
SELLER_TRIGGER = "trg_health_events_seller_dose_fixed"
SELLER_FUNCTION = "health_events_seller_dose_fixed"

# Frozen literals: a migration never imports application constants
# (tests/test_quarantine_v2_migration.py ties them to the enum and the model).
NEW_REASONS = ("QUARANTINE_DRENCH_SPACING", "RELEASED_TODAY")
EARLIER_REASONS = (
    "DISEASE_HOLD",
    "QUIET_PERIOD",
    "BAKRID_FMD",
    "BAKRID_VACCINE",
    "MARKET_READY_FMD",
    "PPR_LATE_PREGNANCY",
    "PPR_POSSIBLE_PREGNANCY",
    "LIVE_VACCINE_POSSIBLE_PREGNANCY",
    "PPR_PREGNANCY_DAY_UNKNOWN",
    "EARLY_PREGNANCY",
    "FMD_CLOSTRIDIAL_SPACING",
    "FITNESS",
    "JUVENILE_SECOND_DOSE_SEASON",
)
DEFERRAL_REASONS = (*EARLIER_REASONS, *NEW_REASONS)
LATE_LOAD_MAX_SHIFT_DAYS = 3

_SELLER_DOSE_FIXED = (
    f"CREATE OR REPLACE FUNCTION {SELLER_FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$\n"
    "BEGIN\n"
    "    IF NEW.given_before_purchase IS DISTINCT FROM OLD.given_before_purchase\n"
    "        OR NEW.seller_card_seen IS DISTINCT FROM OLD.seller_card_seen THEN\n"
    "        RAISE EXCEPTION 'a health record''s seller-dose flags are written once, at insert'\n"
    "            USING ERRCODE = 'check_violation';\n"
    "    END IF;\n"
    "    RETURN NEW;\n"
    "END $$"
)


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _in(values: Sequence[str]) -> str:
    return ", ".join(_literal(value) for value in values)


def _json_array(values: Sequence[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


def _count(sql: str) -> int:
    """A count before a step changes it; offline (--sql) there is none."""
    if op.get_context().as_sql:
        return 0
    return int(op.get_bind().execute(sa.text(sql)).scalar_one())


def _swap_reason_checks(reasons: Sequence[str]) -> None:
    # One transaction with the rest of the run (see the docstring).
    op.drop_constraint(REASON_CHECK, "vaccine_deferrals", type_="check")
    op.create_check_constraint(
        REASON_CHECK, "vaccine_deferrals", f"reason IN ({_in(reasons)})", postgresql_not_valid=True
    )
    op.execute(f"ALTER TABLE vaccine_deferrals VALIDATE CONSTRAINT {REASON_CHECK}")
    op.drop_constraint(GIVEN_CHECK, "health_events", type_="check")
    op.create_check_constraint(
        GIVEN_CHECK,
        "health_events",
        "jsonb_typeof(deferral_reasons) = 'array' AND "
        f"deferral_reasons <@ '{_json_array(reasons)}'::jsonb AND "
        "(deferral_reasons = '[]'::jsonb OR (type = 'VACCINE' AND animal_id IS NOT NULL))",
        postgresql_not_valid=True,
    )
    op.execute(f"ALTER TABLE health_events VALIDATE CONSTRAINT {GIVEN_CHECK}")


def upgrade() -> None:
    op.add_column("purchase_batches", sa.Column("protocol_anchor_date", sa.Date(), nullable=True))
    op.create_check_constraint(
        ANCHOR_CHECK,
        "purchase_batches",
        "protocol_anchor_date IS NULL OR "
        f"(protocol_anchor_date >= date AND protocol_anchor_date <= date + "
        f"{LATE_LOAD_MAX_SHIFT_DAYS})",
    )
    op.add_column(
        "purchase_batches",
        sa.Column("hs_in_protocol", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "health_events",
        sa.Column(
            "given_before_purchase",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "health_events",
        sa.Column(
            "seller_card_seen", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.create_check_constraint(
        SELLER_CHECK,
        "health_events",
        "NOT given_before_purchase OR (animal_id IS NOT NULL AND purchase_batch_id IS NULL "
        "AND type IN ('VACCINE', 'DEWORMING') AND cost IS NULL)",
    )
    op.create_check_constraint(
        CARD_CHECK, "health_events", "NOT seller_card_seen OR given_before_purchase"
    )
    op.execute(_SELLER_DOSE_FIXED)
    op.execute(
        f"CREATE TRIGGER {SELLER_TRIGGER} BEFORE UPDATE OF given_before_purchase, "
        f"seller_card_seen ON health_events FOR EACH ROW EXECUTE FUNCTION {SELLER_FUNCTION}()"
    )
    op.add_column("animals", sa.Column("own_age_recorded_on", sa.Date(), nullable=True))
    _swap_reason_checks(DEFERRAL_REASONS)


def downgrade() -> None:
    rows = _count(f"SELECT count(*) FROM vaccine_deferrals WHERE reason IN ({_in(NEW_REASONS)})")
    logger.warning(
        "%s: downgrade drops %d QUARANTINE_DRENCH_SPACING or RELEASED_TODAY deferral row(s): "
        "the older release judges those doses again at its next list",
        LOG,
        rows,
    )
    op.execute(f"ALTER TABLE vaccine_deferrals DISABLE TRIGGER {IMMUTABLE_TRIGGER}")
    op.execute(f"DELETE FROM vaccine_deferrals WHERE reason IN ({_in(NEW_REASONS)})")
    op.execute(f"ALTER TABLE vaccine_deferrals ENABLE TRIGGER {IMMUTABLE_TRIGGER}")
    for reason in NEW_REASONS:
        given = _count(
            "SELECT count(*) FROM health_events "
            f"WHERE deferral_reasons @> '{_json_array([reason])}'::jsonb"
        )
        logger.warning(
            "%s: downgrade drops %s from the given-anyway reasons of %d vaccine record(s) "
            "(the doses stay)",
            LOG,
            reason,
            given,
        )
        op.execute(
            f"UPDATE health_events SET deferral_reasons = deferral_reasons - {_literal(reason)} "
            f"WHERE deferral_reasons @> '{_json_array([reason])}'::jsonb"
        )
    _swap_reason_checks(EARLIER_REASONS)
    sellers = _count("SELECT count(*) FROM health_events WHERE given_before_purchase")
    ages = _count("SELECT count(*) FROM animals WHERE own_age_recorded_on IS NOT NULL")
    logger.warning(
        "%s: downgrade drops the seller-dose flag of %d health record(s) (the records stay) and "
        "the own-age date of %d animal(s) (their estimated birth dates stay)",
        LOG,
        sellers,
        ages,
    )
    op.drop_column("animals", "own_age_recorded_on")
    op.execute(f"DROP TRIGGER {SELLER_TRIGGER} ON health_events")
    op.execute(f"DROP FUNCTION {SELLER_FUNCTION}()")
    op.drop_constraint(CARD_CHECK, "health_events", type_="check")
    op.drop_constraint(SELLER_CHECK, "health_events", type_="check")
    op.drop_column("health_events", "seller_card_seen")
    op.drop_column("health_events", "given_before_purchase")
    op.drop_column("purchase_batches", "hs_in_protocol")
    op.drop_constraint(ANCHOR_CHECK, "purchase_batches", type_="check")
    op.drop_column("purchase_batches", "protocol_anchor_date")
