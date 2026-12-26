"""dated repeats: the ET, PPR and Goat Pox timing notes, and the second-dose season

Revision ID: b9d1f3a5c7e2
Revises: d4f6a8c0e2b5
Create Date: 2026-12-26 00:00:00.000000+00:00

dated-repeats-and-young-stock-guards. The owner's research register of
18 December 2026 (KNOWN-GAP, Q6, Q17, CAL-ET-HS; docs/clinical-decisions-2026-12.md)
adds the farm protocol's dated ET repeats (meat males 3 months after the course,
then every 4; young females in the kid and foundation pens every 4; a kid of an
unprotected doe dosed again in the month it turns 2 months) and the kids' second
PPR and Goat Pox dose at 7 months after a first dose under 6 months, never in
June to September. Seeding is insert-only, so an installed database gets the
seeded values here (app/seed.py seeds the same values on a new one).

Upgrade:

1. vaccine_templates: the Enterotoxaemia (ET), PPR and Goat Pox timing notes
   change only where a row still holds its earlier seeded note (health-07's,
   a7c9e1b3d5f8): a note the owner edited stays as it is.
2. vaccine_deferrals.ck_vaccine_deferrals_reason and
   health_events.ck_health_events_deferral_reasons widen to the new reason
   JUVENILE_SECOND_DOSE_SEASON (the one deferral rule's row that keeps a kid's
   owed second PPR or Goat Pox dose out of June to September). Each is dropped
   and re-added NOT VALID and validated inside the run's transaction (ops-01:
   a schema change and its grants commit or roll back together); validation
   cannot fail on data, the narrower constraint held until this revision.

No open round and no record is rewritten (the owner's update of 18 December
2026: no farm runs on the old rules yet).

Downgrade: the notes go back only where a row still holds the new note; the
deferral rows of the new reason are deleted (vaccine_deferrals is
append-only, so its immutability trigger is set aside for that one DELETE
and restored; their number is logged: the older release owes those doses
again at its next session), the reason leaves every record's given-anyway
reasons (the doses stay), and the narrower CHECKs are restored.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b9d1f3a5c7e2"
down_revision: str | Sequence[str] | None = "d4f6a8c0e2b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "dated-repeats-and-young-stock-guards"
TABLE = "vaccine_templates"
REASON_CHECK = "ck_vaccine_deferrals_reason"
GIVEN_CHECK = "ck_health_events_deferral_reasons"
IMMUTABLE_TRIGGER = "trg_vaccine_deferrals_immutable"

# Frozen literals: a migration never imports application constants
# (tests/test_dated_repeats_notes_migration.py ties them to the seed and the
# enum).
SEASON_REASON = "JUVENILE_SECOND_DOSE_SEASON"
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
)
DEFERRAL_REASONS = (*EARLIER_REASONS, SEASON_REASON)

# name -> (earlier seeded timing note, new seeded timing note).
NOTES: dict[str, tuple[str, str]] = {
    "Enterotoxaemia (ET)": (
        "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: "
        "first week, then 4 weeks later). Herd round in May. 2 ml under the skin, from the "
        "ET + TT vial.",
        "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: "
        "first week, 4 weeks later, again at 2 months). Meat males 3 months on, then every 4; "
        "females in the kid and foundation pens every 4. Herd round in May. 2 ml under the "
        "skin.",
    ),
    "PPR": (
        "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); no booster. "
        "Adults every 3 years. 1 ml under the skin; mix on site, keep on ice, use within 1 "
        "hour. Record every camp dose.",
        "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); again at 7 "
        "months if the first was under 6 months, never June-September. Adults every 3 years. "
        "1 ml under the skin; mix on site, on ice, use within 1 hour. Record every camp dose.",
    ),
    "Goat Pox": (
        "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of the neck); "
        "no booster. Adults every 3 years. 1 ml under the skin; on ice, use within 1 hour. "
        "Never to a doe that may be in kid.",
        "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of neck); "
        "again at 7 months if first dosed under 6 months, never June-September. Adults every "
        "3 years. 1 ml under the skin, on ice, within 1 hour. Never to a doe that may be in kid.",
    ),
}


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _in(values: Sequence[str]) -> str:
    return ", ".join(_literal(value) for value in values)


def _json_array(values: Sequence[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


def _rewrite_note(name: str, from_note: str, to_note: str) -> None:
    op.execute(
        f"UPDATE {TABLE} SET timing_note = {_literal(to_note)} "
        f"WHERE name = {_literal(name)} AND timing_note = {_literal(from_note)}"
    )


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
    for name, (from_note, to_note) in NOTES.items():
        _rewrite_note(name, from_note, to_note)
    _swap_reason_checks(DEFERRAL_REASONS)


def downgrade() -> None:
    rows = _count(
        f"SELECT count(*) FROM vaccine_deferrals WHERE reason = {_literal(SEASON_REASON)}"
    )
    logger.warning(
        "%s: downgrade drops %d %s deferral row(s): the older release owes those second "
        "doses again at its next session",
        LOG,
        rows,
        SEASON_REASON,
    )
    op.execute(f"ALTER TABLE vaccine_deferrals DISABLE TRIGGER {IMMUTABLE_TRIGGER}")
    op.execute(f"DELETE FROM vaccine_deferrals WHERE reason = {_literal(SEASON_REASON)}")
    op.execute(f"ALTER TABLE vaccine_deferrals ENABLE TRIGGER {IMMUTABLE_TRIGGER}")
    given = _count(
        "SELECT count(*) FROM health_events "
        f"WHERE deferral_reasons @> '{_json_array([SEASON_REASON])}'::jsonb"
    )
    logger.warning(
        "%s: downgrade drops %s from the given-anyway reasons of %d vaccine record(s) "
        "(the doses stay)",
        LOG,
        SEASON_REASON,
        given,
    )
    op.execute(
        f"UPDATE health_events SET deferral_reasons = deferral_reasons - {_literal(SEASON_REASON)} "
        f"WHERE deferral_reasons @> '{_json_array([SEASON_REASON])}'::jsonb"
    )
    _swap_reason_checks(EARLIER_REASONS)
    for name, (from_note, to_note) in NOTES.items():
        _rewrite_note(name, to_note, from_note)
