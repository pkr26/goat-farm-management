"""kept-for-breeding flag, purchase batch purpose, quarantine exit rule

Revision ID: a9c1e3f5b7d2
Revises: f2a4c6e8b0d3
Create Date: 2026-12-06 00:00:00.000000+00:00

decision-7-extras (UI decision 7). Since animals-01 the day-45 quarantine
release sends a bought male to MALE_KIDS, and a home-bred male the owner keeps
stays there until he is 12 months and 25 kg, so the dashboard suggested
selling every sire as a meat kid and counted him for the Bakrid hold. Nothing
in the schema could record "kept for breeding".

Upgrade:

1. animals.retain_as_sire BOOLEAN NOT NULL DEFAULT false, with
   ck_animals_retain_as_sire_male (only a male is kept for breeding). No
   backfill: every existing animal starts unflagged and the owner flags the
   bucks he keeps (PATCH /api/animals/{id}).
2. purchase_batches.purpose VARCHAR(20) NOT NULL DEFAULT 'FATTENING', with
   ck_purchase_batches_purpose (FATTENING or BREEDING_SIRE, and BREEDING_SIRE
   only for a batch of males). Every existing batch is FATTENING.
3. Rider (animals-01 triage): the seeded QUARANTINE exit rule said the
   release goes to FOUNDATION. It is rewritten to name both pens only where
   it still equals the old seeded text; an owner-edited rule is left alone.

Downgrade reverses the exit rule under the same guard (only where it still
equals the new seeded text) and drops both constraints and both columns. The
older release has no such facts: the kept-for-breeding flags and the
BREEDING_SIRE purposes are lost (their counts are logged), and the older
dashboard suggests those males for sale again.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a9c1e3f5b7d2"
down_revision: str | Sequence[str] | None = "f2a4c6e8b0d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
OLD_QUARANTINE_EXIT_RULE = "45-day protocol complete → FOUNDATION"
NEW_QUARANTINE_EXIT_RULE = (
    "45-day protocol complete → females to FOUNDATION, males to MALE_KIDS "
    "(pregnant does to their pregnancy pen)"
)


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _rewrite_exit_rule(from_text: str, to_text: str) -> None:
    sql = (
        f"UPDATE bucket_definitions SET exit_rule = {_sql_literal(to_text)} "
        f"WHERE code = 'QUARANTINE' AND exit_rule = {_sql_literal(from_text)}"
    )
    if op.get_context().as_sql:
        op.execute(sql)
        return
    result = op.get_bind().execute(sa.text(sql))
    logger.info(
        "decision-7-extras: QUARANTINE exit rule rewritten on %d row%s",
        result.rowcount,
        "" if result.rowcount == 1 else "s",
    )


def _log_count(what: str, sql: str) -> None:
    if op.get_context().as_sql:
        return
    count = op.get_bind().execute(sa.text(sql)).scalar_one()
    logger.info("decision-7-extras: downgrade drops %s: %d", what, count)


def upgrade() -> None:
    op.add_column(
        "animals",
        sa.Column(
            "retain_as_sire",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_animals_retain_as_sire_male",
        "animals",
        "NOT retain_as_sire OR sex = 'M'",
    )
    op.add_column(
        "purchase_batches",
        sa.Column(
            "purpose",
            sa.String(length=20),
            server_default=sa.text("'FATTENING'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_purchase_batches_purpose",
        "purchase_batches",
        "purpose IN ('FATTENING', 'BREEDING_SIRE') AND (purpose = 'FATTENING' OR sex = 'M')",
    )
    _rewrite_exit_rule(OLD_QUARANTINE_EXIT_RULE, NEW_QUARANTINE_EXIT_RULE)


def downgrade() -> None:
    _rewrite_exit_rule(NEW_QUARANTINE_EXIT_RULE, OLD_QUARANTINE_EXIT_RULE)
    _log_count(
        "BREEDING_SIRE batch purposes",
        "SELECT count(*) FROM purchase_batches WHERE purpose = 'BREEDING_SIRE'",
    )
    _log_count(
        "kept-for-breeding flags",
        "SELECT count(*) FROM animals WHERE retain_as_sire",
    )
    op.drop_constraint("ck_purchase_batches_purpose", "purchase_batches", type_="check")
    op.drop_column("purchase_batches", "purpose")
    op.drop_constraint("ck_animals_retain_as_sire_male", "animals", type_="check")
    op.drop_column("animals", "retain_as_sire")
