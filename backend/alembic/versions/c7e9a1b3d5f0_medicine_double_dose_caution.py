"""a record may carry the double-dose medicine caution, acknowledged

Revision ID: c7e9a1b3d5f0
Revises: d2f4a6c8e0b3
Create Date: 2026-12-22 00:00:00.000000+00:00

medicine-register, round-5 repair. A goat's doses are counted per source:
two of a record's products (or two parts of its typed text) that give one
drug are that drug twice, and levamisole given on a day the goat already had
it is a second dose that day (its 12 mg/kg is a hard maximum, register
CAL-DEWORMING). Such a record raises the DOUBLE_DOSE caution, answered like
every other by leaving a medicine or the goat out, or by 'Given anyway',
which the record stores in ``medicine_cautions``.

Upgrade: ``ck_health_events_medicine_cautions`` widens to DOUBLE_DOSE. The
swap runs inside the release's transaction (ops-01: a schema change and its
runtime grants commit or roll back together): the constraint is replaced NOT
VALID, then validated. Validation cannot fail: the narrower constraint held
every row before.

Downgrade logs how many records carry the mark, removes it from them (the
records, their holds and their other marks stay; the older release has no
such caution) and restores the narrower list.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7e9a1b3d5f0"
down_revision: str | Sequence[str] | None = "d2f4a6c8e0b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "medicine-register double-dose caution"
CONSTRAINT = "ck_health_events_medicine_cautions"
NEW_KIND = "DOUBLE_DOSE"

# Frozen literals: a migration never imports application constants
# (tests/test_medicine_register_repair5.py ties them to the reference).
STORED_CAUTION_KINDS_BEFORE = (
    "SALICYLANILIDE_REPEAT",
    "CLOSANTEL_YEARLY_LIMIT",
    "ALBENDAZOLE_FEMALE",
    "LEVAMISOLE_LATE_PREGNANCY",
    "LEVAMISOLE_WITH_ORGANOPHOSPHATE",
    "ORGANOPHOSPHATE",
    "NON_PYRETHROID_ACARICIDE",
    "BAKRID_WITHDRAWAL",
    "PROHIBITED_GIVEN",
)
STORED_CAUTION_KINDS = (
    "SALICYLANILIDE_REPEAT",
    "CLOSANTEL_YEARLY_LIMIT",
    "ALBENDAZOLE_FEMALE",
    "LEVAMISOLE_LATE_PREGNANCY",
    "LEVAMISOLE_WITH_ORGANOPHOSPHATE",
    "ORGANOPHOSPHATE",
    "NON_PYRETHROID_ACARICIDE",
    "BAKRID_WITHDRAWAL",
    NEW_KIND,
    "PROHIBITED_GIVEN",
)


def _json_array(values: Sequence[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


def _check(kinds: Sequence[str]) -> str:
    return (
        "jsonb_typeof(medicine_cautions) = 'array' AND "
        f"medicine_cautions <@ '{_json_array(kinds)}'::jsonb"
    )


def _swap(kinds: Sequence[str]) -> None:
    op.drop_constraint(CONSTRAINT, "health_events", type_="check")
    op.create_check_constraint(
        CONSTRAINT, "health_events", _check(kinds), postgresql_not_valid=True
    )
    op.execute(f"ALTER TABLE health_events VALIDATE CONSTRAINT {CONSTRAINT}")


def upgrade() -> None:
    _swap(STORED_CAUTION_KINDS)


def downgrade() -> None:
    marked = f"medicine_cautions ? '{NEW_KIND}'"
    if not op.get_context().as_sql:
        count = (
            op.get_bind()
            .execute(sa.text(f"SELECT count(*) FROM health_events WHERE {marked}"))
            .scalar_one()
        )
        logger.info("%s: downgrade removes the %s mark from %d records", LOG, NEW_KIND, count)
    op.execute(
        f"UPDATE health_events SET medicine_cautions = medicine_cautions - '{NEW_KIND}' "
        f"WHERE {marked}"
    )
    _swap(STORED_CAUTION_KINDS_BEFORE)
