"""keep the Qurbani-age festival keys out of a rollback to the previous release

Revision ID: e3a5c7e9b1d4
Revises: b8d0f2a4c6e1
Create Date: 2026-12-14 00:00:00.000000+00:00

planning-02. Simulation documents gain sales.festival_min_age_months (the
youngest animal the Bakrid premium is paid for, default 12) and
sales.festival_uplift_scope ('males' or 'all', default 'males'). A document
stored before them has no such keys and reads the defaults on its next load,
so saved scenarios and plans re-price under the Qurbani age gate on their next
run without a data rewrite: the upgrade does nothing (the release note in
docs/migrations.md says what moves). Their festival_hold_months stays as
saved; a 2-month hold, which every save before this release stored, can no
longer carry a 9-month finisher to 12, and the run's warnings say so.

Every document this release saves carries both keys, and the previous
release's models forbid unknown keys, so after a rollback it would refuse
every scenario and plan saved since. The downgrade is that rollback path: it
removes the two keys from every row of simulation_scenarios and planner_plans
and touches nothing else (any whole festival hold 0-12 is valid for the
previous release too). Revisions are left as they are.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e3a5c7e9b1d4"
down_revision: str | Sequence[str] | None = "b8d0f2a4c6e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "planning-02"
TABLES = ("simulation_scenarios", "planner_plans")
KEYS = ("festival_min_age_months", "festival_uplift_scope")


def _strip_statement(table: str) -> str:
    """Remove both keys from every row of ``table`` that carries either."""
    stripped = "assumptions"
    for key in KEYS:
        stripped = f"{stripped} #- '{{sales,{key}}}'"
    carries = " OR ".join(f"(assumptions -> 'sales' -> '{key}') IS NOT NULL" for key in KEYS)
    return f"UPDATE {table} SET assumptions = {stripped} WHERE {carries}"


def upgrade() -> None:
    # Nothing to rewrite: a stored document without the keys reads the
    # defaults (12 months, males) on its next load.
    pass


def downgrade() -> None:
    for table in TABLES:
        statement = _strip_statement(table)
        if op.get_context().as_sql:  # offline (--sql) rendering: no result rows, no log
            op.execute(statement)
            continue
        result = op.get_bind().execute(sa.text(statement))
        logger.info(
            "%s: %s: removed %s from %d document(s)",
            LOG,
            table,
            " and ".join(KEYS),
            result.rowcount,
        )
