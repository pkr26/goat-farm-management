"""programme tiers, template metadata and the register's template values

Revision ID: a7c9e1b3d5f8
Revises: e3a5c7e9b1d4
Create Date: 2026-12-19 00:00:00.000000+00:00

health-07. The owner's research register of 18 December 2026 (H07-TIERS,
H07-VALUES, Q3, Q5, Q6, Q17, CAL-FMD, CAL-GOAT-POX;
docs/clinical-decisions-2026-12.md) decides each seeded programme's tier and
its template values. Seeding is insert-only, so an installed database gets
them here (app/seed.py seeds the same values on a new one).

Upgrade:

1. vaccine_templates gains five columns, each with a CHECK:
   programme_tier VARCHAR(12) NOT NULL DEFAULT 'CORE' (CORE, CONDITIONAL,
   TRIGGERED, ADVISORY), max_age_months NUMERIC(8,2) (above the first-dose
   age), event_type VARCHAR(12) NOT NULL DEFAULT 'VACCINE' (VACCINE,
   DEWORMING, TREATMENT), precredit_rule VARCHAR(10) ('reach', 'fraction',
   'none' or NULL) and juvenile_revaccination BOOLEAN NOT NULL DEFAULT false.
   Each seeded programme gets its register values by name (new columns, so
   nothing an owner set is overwritten).
2. The seeded schedule values change only where a row still holds the
   earlier seeded values (first-dose age / booster weeks / repeat months):
   FMD 3/3.5/6 -> 4/4/6; PPR 3/-/12 -> 4/-/36; Goat Pox 3/3.5/12 -> 4/-/36;
   Enterotoxaemia (ET) 4/3.5/12 -> 2/4/12; HS 6/3.5/12 -> 4/4/12;
   Deworming -/-/6 -> 2/-/-. The timing notes change only where a row still
   holds its earlier seeded note.
3. health_events.ck_health_events_schedule_template_type widens to let a
   TREATMENT record cite a programme (the anti-coccidial drench, now a
   TREATMENT): dropped, re-added NOT VALID and validated, all inside the
   run's transaction. An autocommit block would commit every earlier step
   of the run before env.py grants the runtime logins their privileges, so
   a grant that failed could no longer roll the release back (ops-01: a
   schema change and its grants commit or roll back together), and a failed
   run would leave the columns added under the old revision. The swap holds
   ACCESS EXCLUSIVE on health_events until commit: measured on PostgreSQL 14,
   about 80 ms for a million health records (the validation scan), so reads
   and writes wait that long, they do not fail; env.py's lock_timeout bounds
   the wait for the lock itself. Validation cannot fail on data: the
   narrower constraint held until this revision.

No open round is rewritten: a farm that still holds an open Goat Pox
booster round from before this revision closes it by hand (the owner's
update of 18 December 2026: no farm runs on the old rules yet).

Downgrade reverses (2) under the same guard (only rows still at the new
values), unlinks the TREATMENT records that cite a programme (their
schedule_template_name keeps the programme's name; the link trigger is
dropped and re-created around that one UPDATE, as b5d7f9a1c3e5 does; their
number is logged), restores the narrower CHECK (the same in-transaction
swap) and drops the five columns.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7c9e1b3d5f8"
down_revision: str | Sequence[str] | None = "e3a5c7e9b1d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "health-07"
TABLE = "vaccine_templates"
EVENT_TYPE_CHECK = "ck_health_events_schedule_template_type"
LINK_TRIGGER = "trg_health_event_schedule_template_id_immutable"
LINK_TRIGGER_FUNCTION = "guard_health_event_schedule_template_id"

# Frozen literals: a migration never imports application constants.
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
DRENCH = "Anti-coccidial drench"

# name -> (programme_tier, max_age_months, event_type, precredit_rule,
# juvenile_revaccination), the register's H07-TIERS, H07-VALUES and Q1.
METADATA: dict[str, tuple[str, float | None, str, str | None, bool]] = {
    "FMD": ("CORE", None, "VACCINE", "reach", False),
    "PPR": ("CORE", None, "VACCINE", "reach", True),
    ET: ("CORE", None, "VACCINE", "reach", False),
    HS: ("CONDITIONAL", None, "VACCINE", "reach", False),
    "Goat Pox": ("CORE", None, "VACCINE", "reach", True),
    "Black Quarter": ("ADVISORY", None, "VACCINE", None, False),
    "Johne's Disease": ("ADVISORY", None, "VACCINE", None, False),
    "Anthrax": ("CONDITIONAL", None, "VACCINE", "reach", False),
    "CCPP": ("CONDITIONAL", None, "VACCINE", "reach", False),
    "Tetanus (TT)": ("TRIGGERED", None, "VACCINE", None, False),
    "ET + TT pre-kidding": ("CORE", None, "VACCINE", None, False),
    "Deworming": ("TRIGGERED", None, "DEWORMING", "none", False),
    DRENCH: ("TRIGGERED", 6, "TREATMENT", None, False),
}

Schedule = tuple[float | None, float | None, float | None]

# name -> ((old first age, booster weeks, repeat months),
#          (new first age, booster weeks, repeat months)).
VALUES: dict[str, tuple[Schedule, Schedule]] = {
    "FMD": ((3, 3.5, 6), (4, 4, 6)),
    "PPR": ((3, None, 12), (4, None, 36)),
    "Goat Pox": ((3, 3.5, 12), (4, None, 36)),
    ET: ((4, 3.5, 12), (2, 4, 12)),
    HS: ((6, 3.5, 12), (4, 4, 12)),
    "Deworming": ((None, None, 6), (2, None, None)),
}

# name -> (old seeded timing note, new seeded timing note).
NOTES: dict[str, tuple[str, str]] = {
    "FMD": (
        "Every 6 months — September & March",
        "Kids at 4 months with PPR and Goat Pox, booster 4 weeks later; then every 6 months "
        "(1 March, 1 September). 1 ml deep into the neck muscle; goat vaccine kept at 2–8 °C, "
        "never frozen; a new needle for every goat.",
    ),
    "PPR": (
        "Core vaccine; annual revaccination (department camp schedule)",
        "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); no booster. "
        "Adults every 3 years. 1 ml under the skin; mix on site, keep on ice, use within 1 "
        "hour. Record every camp dose.",
    ),
    ET: (
        "Annual, May–June (pre-monsoon); first week if dam unvaccinated",
        "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: "
        "first week, then 4 weeks later). Herd round in May. 2 ml under the skin, from the "
        "ET + TT vial.",
    ),
    HS: (
        "First dose 6 months; annual, May/June (pre-monsoon)",
        "Conditional, off unless enabled: cattle, buffalo or sheep-flock contact; the AHD's HS "
        "village list; HS confirmed by a lab in Nizamabad or a neighbouring district, or by a "
        "farm post-mortem. Then 4 months, booster 4 weeks, yearly in May.",
    ),
    "Goat Pox": (
        "First dose 3–5 months; annual, Nov/Dec",
        "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of the neck); "
        "no booster. Adults every 3 years. 1 ml under the skin; on ice, use within 1 hour. "
        "Never to a doe that may be in kid.",
    ),
    "Black Quarter": (
        "Annual; pre-monsoon",
        "Advisory only: a cattle and sheep disease, seldom of goats. Not given on this farm.",
    ),
    "Johne's Disease": (
        "Annual — advisory only; vaccination uncommon in India, herd-history dependent",
        "Advisory only: screened for and culled, not vaccinated.",
    ),
    "Anthrax": (
        "Annual; region-specific",
        "Conditional: only when the AHD vaccinates the village or mandal, or anthrax is "
        "confirmed within 5 km. AHD or vet only; 0.5 ml under the skin of the tail; never to a "
        "pregnant doe or within 3 weeks of slaughter; no antibiotics 7–10 days either side.",
    ),
    "CCPP": (
        "Annual, January",
        "Conditional: only once a lab (PCR) confirms the CCPP germ nearby and a licensed "
        "vaccine matching it is sold. No CCPP vaccine is licensed in India.",
    ),
    "Tetanus (TT)": (
        "Often given combined with ET; standalone yearly booster for injury-risk herds",
        "Triggered: after a deep wound, surgery or a hard kidding, when the last tetanus dose "
        "(ET + TT counts) is over 6 months old.",
    ),
    "Deworming": (
        "All animals every 6 months — June & January (kids: every 3 months)",
        "By test, not by calendar: drench only the goats an eyelid (FAMACHA) or dung check "
        "picks out, from 2 months of age. No albendazole for females 6 months or older: give "
        "fenbendazole with closantel or levamisole.",
    ),
    DRENCH: (
        "Treatment round, not a vaccine (Amprolium 5 days, 1–3 months); "
        "coccidiosis peaks 1–6 months",
        "Not a calendar dose: a kid 3 weeks–6 months with watery or bloody scours, or its pen "
        "once a case is confirmed. Toltrazuril 20 mg/kg once (up to 6 weeks and 20 kg), else "
        "amprolium 50 mg/kg daily for 5 days.",
    ),
}

TEMPLATE_CHECKS: dict[str, str] = {
    "ck_vaccine_templates_programme_tier": (
        "programme_tier IN ('CORE', 'CONDITIONAL', 'TRIGGERED', 'ADVISORY')"
    ),
    "ck_vaccine_templates_max_age": (
        "max_age_months IS NULL OR "
        "(max_age_months > 0 AND max_age_months <= 240 AND "
        "max_age_months::text NOT IN ('NaN', 'Infinity', '-Infinity') AND "
        "(first_dose_age_months IS NULL OR max_age_months > first_dose_age_months))"
    ),
    "ck_vaccine_templates_event_type": "event_type IN ('VACCINE', 'DEWORMING', 'TREATMENT')",
    "ck_vaccine_templates_precredit_rule": (
        "precredit_rule IS NULL OR precredit_rule IN ('reach', 'fraction', 'none')"
    ),
}
WIDE_EVENT_TYPES = "schedule_template_id IS NULL OR type IN ('VACCINE', 'DEWORMING', 'TREATMENT')"
NARROW_EVENT_TYPES = "schedule_template_id IS NULL OR type IN ('VACCINE', 'DEWORMING')"


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _number(value: float | None) -> str:
    return "NULL" if value is None else repr(float(value))


def _same(column: str, value: float | None) -> str:
    """``column`` holds ``value`` exactly (NULL matches NULL)."""
    return f"{column} IS NOT DISTINCT FROM {_number(value)}::numeric"


def _rewrite_values(name: str, from_values: Schedule, to_values: Schedule) -> None:
    first, booster, repeat = to_values
    op.execute(
        f"UPDATE {TABLE} SET first_dose_age_months = {_number(first)}, "
        f"booster_weeks = {_number(booster)}, repeat_months = {_number(repeat)} "
        f"WHERE name = {_literal(name)} "
        f"AND {_same('first_dose_age_months', from_values[0])} "
        f"AND {_same('booster_weeks', from_values[1])} "
        f"AND {_same('repeat_months', from_values[2])}"
    )


def _rewrite_note(name: str, from_note: str, to_note: str) -> None:
    op.execute(
        f"UPDATE {TABLE} SET timing_note = {_literal(to_note)} "
        f"WHERE name = {_literal(name)} AND timing_note = {_literal(from_note)}"
    )


def _log_count(what: str, sql: str) -> None:
    """Log a count before a step changes it; offline (--sql) there is none."""
    if op.get_context().as_sql:
        return
    count = op.get_bind().execute(sa.text(sql)).scalar_one()
    logger.info("%s: %s: %d", LOG, what, count)


def _swap_event_type_check(sql: str) -> None:
    # One transaction with the rest of the run (see the docstring).
    op.drop_constraint(EVENT_TYPE_CHECK, "health_events", type_="check")
    op.create_check_constraint(EVENT_TYPE_CHECK, "health_events", sql, postgresql_not_valid=True)
    op.execute(f"ALTER TABLE health_events VALIDATE CONSTRAINT {EVENT_TYPE_CHECK}")


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(
            "programme_tier", sa.String(length=12), server_default=sa.text("'CORE'"), nullable=False
        ),
    )
    op.add_column(TABLE, sa.Column("max_age_months", sa.Numeric(8, 2), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "event_type", sa.String(length=12), server_default=sa.text("'VACCINE'"), nullable=False
        ),
    )
    op.add_column(TABLE, sa.Column("precredit_rule", sa.String(length=10), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "juvenile_revaccination",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    for name, (tier, max_age, event_type, precredit, juvenile) in METADATA.items():
        op.execute(
            f"UPDATE {TABLE} SET programme_tier = {_literal(tier)}, "
            f"max_age_months = {_number(max_age)}, event_type = {_literal(event_type)}, "
            f"precredit_rule = {'NULL' if precredit is None else _literal(precredit)}, "
            f"juvenile_revaccination = {'true' if juvenile else 'false'} "
            f"WHERE name = {_literal(name)}"
        )
    for name, (old_values, new_values) in VALUES.items():
        _rewrite_values(name, old_values, new_values)
    for name, (old_note, new_note) in NOTES.items():
        _rewrite_note(name, old_note, new_note)
    for check, sql in TEMPLATE_CHECKS.items():
        op.create_check_constraint(check, TABLE, sql)
    _swap_event_type_check(WIDE_EVENT_TYPES)


def downgrade() -> None:
    # The older release links only VACCINE and DEWORMING records to a
    # programme: a TREATMENT record keeps its programme's name as free text.
    _log_count(
        "treatment records unlinked from their programme",
        "SELECT count(*) FROM health_events "
        "WHERE type = 'TREATMENT' AND schedule_template_id IS NOT NULL",
    )
    op.execute(f"DROP TRIGGER IF EXISTS {LINK_TRIGGER} ON health_events")
    op.execute(
        "UPDATE health_events SET schedule_template_id = NULL "
        "WHERE type = 'TREATMENT' AND schedule_template_id IS NOT NULL"
    )
    op.execute(
        f"CREATE TRIGGER {LINK_TRIGGER} BEFORE UPDATE OF schedule_template_id ON health_events "
        f"FOR EACH ROW EXECUTE FUNCTION {LINK_TRIGGER_FUNCTION}()"
    )
    _swap_event_type_check(NARROW_EVENT_TYPES)
    for name, (old_note, new_note) in NOTES.items():
        _rewrite_note(name, new_note, old_note)
    for name, (old_values, new_values) in VALUES.items():
        _rewrite_values(name, new_values, old_values)
    for check in TEMPLATE_CHECKS:
        op.drop_constraint(check, TABLE, type_="check")
    for column in (
        "juvenile_revaccination",
        "precredit_rule",
        "event_type",
        "max_age_months",
        "programme_tier",
    ):
        op.drop_column(TABLE, column)
