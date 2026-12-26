"""drop the 'fraction' herd-round credit rule

Revision ID: c8e0a2b4d6f9
Revises: a7c9e1b3d5f8
Create Date: 2026-12-20 00:00:00.000000+00:00

health-08-worm-checks. The owner's research register of 18 December 2026
(Q1; docs/clinical-decisions-2026-12.md) deletes PRECREDIT_REPEAT_FRACTION:
the 'fraction' rule (a dose dated within half the repeat interval) was every
programme's rule before hfu-08, and since health-07 no seeded programme has
it (Deworming is 'none': a worm check credits no earlier drench). The code no
longer knows the rule, so the template CHECK no longer admits it.

Upgrade:

1. A vaccine_templates row still holding 'fraction' (the app never wrote one;
   only a hand edit could) gets 'none', the conservative reading: a round
   then credits no earlier dose of it, so no animal is left out of a round
   on a credit the code can no longer judge. Their number is logged.
2. ck_vaccine_templates_precredit_rule is replaced by one admitting 'reach',
   'none' or NULL, inside the run's transaction (vaccine_templates is a small
   global table: the swap and its validation take milliseconds).

Downgrade restores the wider CHECK. Rows are not rewritten: a row the upgrade
moved from 'fraction' to 'none' stays 'none', which the older release reads as
it reads Deworming (no credit).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c8e0a2b4d6f9"
down_revision: str | Sequence[str] | None = "a7c9e1b3d5f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "health-08-worm-checks"
TABLE = "vaccine_templates"
CHECK = "ck_vaccine_templates_precredit_rule"
# Frozen literals: a migration never imports application constants.
NARROW = "precredit_rule IS NULL OR precredit_rule IN ('reach', 'none')"
WIDE = "precredit_rule IS NULL OR precredit_rule IN ('reach', 'fraction', 'none')"


def _log_count(what: str, sql: str) -> None:
    """Log a count before a step changes it; offline (--sql) there is none."""
    if op.get_context().as_sql:
        return
    count = op.get_bind().execute(sa.text(sql)).scalar_one()
    logger.info("%s: %s: %d", LOG, what, count)


def _swap_check(sql: str) -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.create_check_constraint(CHECK, TABLE, sql)


def upgrade() -> None:
    _log_count(
        "templates moved from the 'fraction' credit rule to 'none'",
        f"SELECT count(*) FROM {TABLE} WHERE precredit_rule = 'fraction'",
    )
    op.execute(f"UPDATE {TABLE} SET precredit_rule = 'none' WHERE precredit_rule = 'fraction'")
    _swap_check(NARROW)


def downgrade() -> None:
    _swap_check(WIDE)
