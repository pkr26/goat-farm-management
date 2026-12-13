"""tag stored Bakrid festival lists with the start month they were derived for

Revision ID: b8d0f2a4c6e1
Revises: f6b8d0a2c4e9
Create Date: 2026-12-12 00:00:00.000000+00:00

planning-01. A simulation document's sales.festival_sale_months counts
months from its own meta.start_year_month, so a list worked out for one start
month names the wrong calendar months under another. The application now
records the start month an auto-derived (embedded Bakrid calendar) list was
worked out for in sales.festival_months_anchor and derives the list again
whenever the start month moves. A document stored before that key existed is
read narrowly: its list is the embedded calendar only when it is a prefix of
the chain of the document's own start month, or of 2026-08 (the preset's
start month). A list that came from "Use farm records" (calibration anchors
it to the farm's month at that moment) and whose start month the owner moved
later matches neither, so the application keeps it as if the owner had typed
it, and the Bakrid price stays on the wrong months.

Upgrade, in simulation_scenarios and planner_plans: a document with no
festival_months_anchor key and no festival_date_overrides gets
festival_months_anchor = A when its festival list is exactly the embedded
Bakrid chain of a candidate start month A cut to the document's own
meta.horizon_months (the same distinct whole months, no duplicates), that
cut holds at least 4 months, and the document's own start month is 2026-08 or
later. Every list a preset, a calibration or the validator's auto-fill stored
was that whole chain: the validator pruned it to the document's horizon on
every save, and re-derived a shortened chain only for its own start month.
Three rules keep the owner's own lists out:
- the candidates are only the start months a release before this one can
  have derived a list for: 2026-08 (the preset's start month; the repository
  and its Bakrid table began that month) to 2026-12 (calibration uses the
  farm's current month). Each of their chains opens with the Bakrids of May
  2027, May 2028, April 2029 and April 2030: 12, 11 and 12 months apart;
- the match must hold at least 4 months, so it has those three steps: a
  festival that falls about 11 days earlier three years running. No festival
  on the Hindu lunisolar calendar does: an intercalary month (adhika masa)
  comes within every three years and moves it about 19 days later (Dasara
  falls in October 2026, October 2027, September 2028 and October 2029), and
  a solar or Gregorian festival (Sankranti) keeps its month. Three months were
  not enough: from a plan started in February to May 2026 with a 30-43-month
  horizon, the owner's own Dasara 2026-2028 is the whole chain of a 2026-09
  to 2026-12 start, and an annual festival typed two years running is the
  first two Bakrids of some start month;
- the document's own start month must be 2026-08 or later, the first month
  any release worked a list out for (the preset's start and the first
  calibration). An earlier start was set back by hand, where a festival on the
  Hijri calendar, which steps exactly like Bakrid, can also be a candidate's
  chain: the owner's own Ramzan 2026-2030 in a five-year plan started in
  September 2025 is the 2026-11 chain cut to 60 months. A start month that is
  not a real YYYY-MM is left alone as well.
A list shortened by a horizon that was later extended, a chain of fewer than
4 months (a horizon under 41-45 months; the editor's shortest preset is 60
months and the Planner keeps the preset's 120), a list worked out from an older copy
of the Bakrid table (before 2026-10-03 it differed from 2039 on), or a list
from a calibration after December 2026 (should this release ship later) is
left alone too, for the application's narrow rule to read; where that rule
takes it for the owner's own, the editor and the run warnings name the
calendar months it falls on, and Reset hands it back to the calendar.
Candidates in 2027 are deliberately left out as well: from a plan started in
August-October 2026 the owner's own Dasara list is the first three months of
a 2027-03 to 2027-05 chain.
What these rules cannot tell apart: a list typed for another Hijri festival
in place of the Bakrid calendar, in a plan started 2026-08 or later, is a
candidate's chain from some start months: for example one month after a
candidate for Ashura, three for Milad-un-Nabi and eight for Shab-e-Barat,
and from 2028 for Ramzan and Muharram. Its months are those of a calibration
list whose start month was moved by as much, so it is tagged: the
application's own reading of keyless lists has the same limit for the
preset's 2026-08 chain. Such a list would have replaced the Bakrid calendar,
the farm's main sale, for the whole plan. The upgrade logs each row whose
meaning changes, by table and id, so it can be checked.
The chains come from a frozen copy of the India Bakrid months 2026-2046
(enough for a 240-month horizon from any 2026 start), never from application
code.
The row's revision goes up once only when A is neither the document's own
start month nor 2026-08: only then does the tag change what the document
means (the application already reads those two cases as the calendar), and
the bump makes an editor tab opened before the upgrade get the optimistic-
concurrency 409 instead of saving the stale list back. A rerun changes
nothing (rows that carry the key are skipped).

Downgrade removes sales.festival_months_anchor from every row of both tables:
the previous release's models forbid unknown keys and would refuse every
document that carries it, so this downgrade is the rollback path. Revisions
are left as they are. The lists stay as the newer release saved them, already
worked out for each document's own start month.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8d0f2a4c6e1"
down_revision: str | Sequence[str] | None = "f6b8d0a2c4e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "planning-01"
TABLES = ("simulation_scenarios", "planner_plans")
ANCHOR_KEY = "festival_months_anchor"
# Frozen literals: a migration never imports application constants.
# India Bakrid (Eid al-Adha) months as app/simulation/market.py's
# BAKRID_DATES_BY_YEAR held them at this revision; 2039 has two.
FROZEN_BAKRID_MONTHS: tuple[tuple[int, int], ...] = (
    (2026, 5),
    (2027, 5),
    (2028, 5),
    (2029, 4),
    (2030, 4),
    (2031, 4),
    (2032, 3),
    (2033, 3),
    (2034, 2),
    (2035, 2),
    (2036, 2),
    (2037, 1),
    (2038, 1),
    (2039, 1),
    (2039, 12),
    (2040, 12),
    (2041, 12),
    (2042, 11),
    (2043, 11),
    (2044, 11),
    (2045, 10),
    (2046, 10),
)
MAX_HORIZON_MONTHS = 240
# The start months a release before this one can have derived a stored list
# for (see the module docstring): the preset's 2026-08, then every month a
# calibration can have used.
CANDIDATE_ANCHORS: tuple[str, ...] = ("2026-08", "2026-09", "2026-10", "2026-11", "2026-12")
# The start month every preset has been built with (MetaAssumptions).
PRESET_ANCHOR = "2026-08"
# Every candidate chain opens with May 2027, May 2028, Apr 2029 and Apr 2030:
# 12, 11 and 12 months apart, about 11 days earlier three years running, which
# no lunisolar (Dasara), solar (Sankranti) or Gregorian festival does. Three
# months were not enough (the owner's own Dasara 2026-2028 matched).
MIN_CHAIN_MONTHS = 4
# The first month any release worked a festival list out for (the preset's
# start month and the first calibration). A document that starts earlier was
# set back by hand; a Hijri festival in such a plan (Ramzan 2026-2030 from
# 2025-09) can be a candidate's chain, so those rows are left alone.
EARLIEST_START = "2026-08"


def frozen_chain(anchor: str) -> list[int]:
    """Simulation months (month 1 = ``anchor``) that hold a Bakrid, up to
    the longest horizon."""
    start_year, start_month = int(anchor[:4]), int(anchor[5:7])
    months = {
        (year - start_year) * 12 + (month - start_month) + 1 for year, month in FROZEN_BAKRID_MONTHS
    }
    return sorted(month for month in months if 1 <= month <= MAX_HORIZON_MONTHS)


def _sales(alias: str) -> str:
    return f"{alias}.assumptions -> 'sales'"


def _tag_statement(table: str) -> str:
    """Tag every keyless stale-or-current calendar list in one table. The
    guards sit in the UPDATE's own WHERE clause, so a row written
    concurrently with the key is left alone."""
    frozen = ", ".join(
        f"('{anchor}', ARRAY[{', '.join(str(month) for month in frozen_chain(anchor))}]::int[])"
        for anchor in CANDIDATE_ANCHORS
    )
    raw = f"{_sales('t')} -> 'festival_sale_months'"
    raw_horizon = "t.assumptions -> 'meta' -> 'horizon_months'"
    # ->> gives the text of any JSON value and NULL when meta is no object, so
    # only a real YYYY-MM passes the pattern; compared bytewise (whatever the
    # database's collation), its text then orders like the calendar.
    start = "(t.assumptions -> 'meta' ->> 'start_year_month')"
    # PostgreSQL may evaluate a WHERE clause in any order, so every array or
    # number function reads a value that is already guaranteed to be one: a
    # list that is not a JSON array becomes [], an element or a horizon that
    # is not a JSON number becomes NULL (which never equals a chain month and
    # cuts every chain to nothing).
    months = f"CASE WHEN jsonb_typeof({raw}) = 'array' THEN {raw} ELSE '[]'::jsonb END"
    horizon = (
        f"CASE WHEN jsonb_typeof({raw_horizon}) = 'number' "
        f"THEN ({raw_horizon} #>> '{{}}')::numeric END"
    )
    element = (
        "CASE WHEN jsonb_typeof(element.value) = 'number' "
        "THEN (element.value #>> '{}')::numeric END"
    )
    return (
        f"WITH frozen(anchor, chain) AS (VALUES {frozen}), "
        "listed AS ("
        f"SELECT t.id, {months} AS months, {horizon} AS horizon FROM {table} AS t "
        f"WHERE jsonb_typeof({_sales('t')}) = 'object' "
        f"AND ({_sales('t')} -> '{ANCHOR_KEY}') IS NULL "
        f"AND coalesce(jsonb_typeof({_sales('t')} -> 'festival_date_overrides'), 'null') = 'null' "
        f"AND jsonb_array_length({months}) >= {MIN_CHAIN_MONTHS} "
        f"AND {start} ~ '^[0-9]{{4}}-(0[1-9]|1[0-2])$' "
        f"AND {start} COLLATE \"C\" >= '{EARLIEST_START}'"
        "), "
        # Each candidate's whole chain as the document's own horizon cuts it.
        "cut AS ("
        "SELECT listed.id, listed.months, frozen.anchor, "
        "ARRAY(SELECT chain_month::numeric FROM unnest(frozen.chain) AS chain_month "
        "WHERE chain_month <= listed.horizon ORDER BY chain_month) AS chain "
        "FROM listed CROSS JOIN frozen"
        "), "
        "matched AS ("
        "SELECT cut.id, cut.anchor FROM cut "
        f"WHERE cardinality(cut.chain) >= {MIN_CHAIN_MONTHS} "
        # As many entries as the cut chain, and the same distinct months
        # sorted: equal only for whole numbers that are exactly that chain
        # (a duplicate leaves fewer distinct months than entries).
        "AND jsonb_array_length(cut.months) = cardinality(cut.chain) "
        f"AND (SELECT array_agg(DISTINCT {element} ORDER BY {element}) "
        "FROM jsonb_array_elements(cut.months) AS element(value)) = cut.chain"
        "), "
        "unique_matches AS ("
        "SELECT id, min(anchor) AS anchor FROM matched GROUP BY id HAVING count(*) = 1"
        ") "
        f"UPDATE {table} AS t SET "
        f"assumptions = jsonb_set(t.assumptions, '{{sales,{ANCHOR_KEY}}}', "
        "to_jsonb(unique_matches.anchor), true), "
        "revision = t.revision + CASE WHEN unique_matches.anchor IN "
        f"(t.assumptions -> 'meta' ->> 'start_year_month', '{PRESET_ANCHOR}') "
        "THEN 0 ELSE 1 END "
        "FROM unique_matches WHERE t.id = unique_matches.id "
        f"AND ({_sales('t')} -> '{ANCHOR_KEY}') IS NULL"
    )


def _strip_statement(table: str) -> str:
    return (
        f"UPDATE {table} SET assumptions = assumptions #- '{{sales,{ANCHOR_KEY}}}' "
        f"WHERE (assumptions -> 'sales' -> '{ANCHOR_KEY}') IS NOT NULL"
    )


def upgrade() -> None:
    for table in TABLES:
        statement = _tag_statement(table)
        if op.get_context().as_sql:  # offline (--sql) rendering: no result rows, no log
            op.execute(statement)
            continue
        rows = (
            op.get_bind()
            .execute(
                sa.text(
                    f"{statement} RETURNING t.id, unique_matches.anchor, "
                    "t.assumptions -> 'meta' ->> 'start_year_month'"
                )
            )
            .all()
        )
        moved = [row for row in rows if row[1] not in (row[2], PRESET_ANCHOR)]
        logger.info(
            "%s: %s: tagged %d festival list(s) with the start month they were derived for; "
            "%d of them (start month moved since, revision bumped) now follow the real "
            "Bakrid months",
            LOG,
            table,
            len(rows),
            len(moved),
        )
        for row_id, anchor, start in moved:
            logger.info(
                "%s: %s id=%d: list derived for %s, document starts %s",
                LOG,
                table,
                row_id,
                anchor,
                start,
            )


def downgrade() -> None:
    for table in TABLES:
        statement = _strip_statement(table)
        if op.get_context().as_sql:
            op.execute(statement)
            continue
        result = op.get_bind().execute(sa.text(statement))
        logger.info(
            "%s: %s: removed %s from %d document(s)", LOG, table, ANCHOR_KEY, result.rowcount
        )
