"""vaccine deferrals, fitness marks, given-anyway reasons and exclusion kinds

Revision ID: d4f6a8c0e2b5
Revises: a1c3e5f7b9d2
Create Date: 2026-12-24 00:00:00.000000+00:00

herd-round-deferrals-and-spacing (the owner's research register of 18
December 2026: Q17, CAL-GOAT-POX, CAL-FMD, CAL-BAKRID, Q2, Q14,
H06-PARTIAL; principles audit pa-01 parts 1-2 and pa-23 part 4). One rule
(services/vaccine_deferrals) leaves a goat off a vaccine list on a day and
says when her dose is owed; these tables keep what it decided and what the
crew saw.

Upgrade, in the release's transaction:

1. ``vaccine_fitness_marks``: a crew's 'Not fit today' mark of one goat
   (its signs: FAMACHA 4-5, bottle jaw, body condition under 2, a fever of
   40.0 °C or more, visibly ill; the temperature, a note, who recorded it),
   on a vaccine duty or none. Append-only: the only update is a single void
   (owner, or the recorder the same farm day); a row leaves only with its
   task or its animal. A contract trigger keeps a task's mark on that duty's
   own goats: a herd round's target, the batch duty's animal, the goat of
   her own duty.
2. ``vaccine_deferrals``: one row per (list, goat, vaccine) the rule
   deferred, with its reason, the day judged, the day the dose is owed
   from (after the day judged) and the reason's detail. Author-less and
   append-only; it leaves only with its task. A contract trigger keeps a
   row on a VACCINE list: a herd round's declared component for one of its
   targets, or a seeded vaccine of a purchase batch's protocol duty for an
   animal of that batch.
3. ``health_events.deferral_reasons``: the reasons a dose given anyway
   overrode (a camp dose, the vet's order); only on a goat's VACCINE record.
4. ``health_round_exclusions.exclusion_kind``: OTHER (the default, and
   every existing exclusion), NOT_ELIGIBLE, NO_DOSE_OWED or LEFT_THE_HERD.

The runtime grants of the two new tables come from ops-01's manifest
(app.db_privileges), applied by alembic/env.py in this transaction. No data
step: no farm holds goats yet (the owner's update of 18 December 2026), and
every existing exclusion reads OTHER.

Downgrade (each loss logged with its count): drops the triggers, the two
tables (marks and voided marks, rows by reason), the given-anyway reasons
and the exclusion kinds.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d4f6a8c0e2b5"
down_revision: str | Sequence[str] | None = "a1c3e5f7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "herd-round-deferrals-and-spacing"

# Frozen literals: a migration never imports application constants
# (tests/test_herd_round_deferrals_migration.py ties them to the enums).
DEFERRAL_REASONS = (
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
FITNESS_SIGNS = ("FAMACHA_4_5", "BOTTLE_JAW", "BCS_UNDER_2", "FEVER", "ILL")
EXCLUSION_KINDS = ("OTHER", "NOT_ELIGIBLE", "NO_DOSE_OWED", "LEFT_THE_HERD")
FEVER_THRESHOLD_C = "40.0"
TEMPERATURE_MIN_C = "30.0"
TEMPERATURE_MAX_C = "45.0"

_UTC_NOW = sa.text("timezone('UTC', now())")
_MARK_IMMUTABLE = "vaccine_fitness_marks_immutable"
_MARK_CONTRACT = "vaccine_fitness_marks_contract"
_DEFERRAL_IMMUTABLE = "vaccine_deferrals_immutable"
_DEFERRAL_CONTRACT = "vaccine_deferrals_contract"
_MARK_ACTORS = ("recorded_by_id", "voided_by_id")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _json_array(values: Sequence[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


def _count(sql: str) -> int:
    return int(op.get_bind().execute(sa.text(sql)).scalar_one())


def upgrade() -> None:
    op.create_table(
        "vaccine_fitness_marks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("animal_id", sa.Integer(), nullable=False),
        sa.Column("marked_on", sa.Date(), nullable=False),
        sa.Column("signs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("temperature_c", sa.Numeric(3, 1), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("recorded_by_id", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
        sa.Column("voided_by_id", sa.Integer(), nullable=True),
        sa.Column("void_reason", sa.String(255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_vaccine_fitness_marks_task",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_vaccine_fitness_marks_animal",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["recorded_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["voided_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "jsonb_typeof(signs) = 'array' AND jsonb_array_length(signs) > 0 AND "
            f"signs <@ '{_json_array(FITNESS_SIGNS)}'::jsonb",
            name="ck_vaccine_fitness_marks_signs",
        ),
        sa.CheckConstraint(
            "temperature_c IS NULL OR "
            f"(temperature_c >= {TEMPERATURE_MIN_C} AND temperature_c <= {TEMPERATURE_MAX_C})",
            name="ck_vaccine_fitness_marks_temperature",
        ),
        sa.CheckConstraint(
            "temperature_c IS NULL OR "
            f"((temperature_c >= {FEVER_THRESHOLD_C}) = (signs ? 'FEVER'))",
            name="ck_vaccine_fitness_marks_fever",
        ),
        sa.CheckConstraint(
            "note IS NULL OR btrim(note) <> ''", name="ck_vaccine_fitness_marks_note"
        ),
        sa.CheckConstraint(
            "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND voided_by_id IS NOT NULL AND void_reason IS NOT NULL "
            "AND btrim(void_reason) <> '')",
            name="ck_vaccine_fitness_marks_void_state",
        ),
    )
    op.create_index(
        "ix_vaccine_fitness_marks_farm_animal_day",
        "vaccine_fitness_marks",
        ["farm_id", "animal_id", "marked_on"],
    )
    op.create_index(
        "ix_vaccine_fitness_marks_farm_task", "vaccine_fitness_marks", ["farm_id", "task_id"]
    )

    op.create_table(
        "vaccine_deferrals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("round_task_id", sa.Integer(), nullable=True),
        sa.Column("animal_id", sa.Integer(), nullable=False),
        sa.Column("programme", sa.String(120), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("deferred_on", sa.Date(), nullable=False),
        sa.Column("give_from", sa.Date(), nullable=True),
        sa.Column(
            "give_from_estimated", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("recorded_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "farm_id", "task_id", "animal_id", "programme", name="uq_vaccine_deferrals_unit"
        ),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_vaccine_deferrals_task",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "round_task_id", "animal_id"],
            [
                "health_round_targets.farm_id",
                "health_round_targets.task_id",
                "health_round_targets.animal_id",
            ],
            name="fk_vaccine_deferrals_round_target",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_vaccine_deferrals_animal",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("btrim(programme) <> ''", name="ck_vaccine_deferrals_programme"),
        sa.CheckConstraint(
            f"reason IN ({_in(DEFERRAL_REASONS)})", name="ck_vaccine_deferrals_reason"
        ),
        sa.CheckConstraint(
            "give_from IS NULL OR give_from > deferred_on", name="ck_vaccine_deferrals_give_from"
        ),
        sa.CheckConstraint(
            "round_task_id IS NULL OR round_task_id = task_id",
            name="ck_vaccine_deferrals_round_task",
        ),
        sa.CheckConstraint("jsonb_typeof(detail) = 'object'", name="ck_vaccine_deferrals_detail"),
    )
    op.create_index(
        "ix_vaccine_deferrals_farm_animal_programme",
        "vaccine_deferrals",
        ["farm_id", "animal_id", "programme", "deferred_on", "id"],
    )

    op.add_column(
        "health_events",
        sa.Column(
            "deferral_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_health_events_deferral_reasons",
        "health_events",
        "jsonb_typeof(deferral_reasons) = 'array' AND "
        f"deferral_reasons <@ '{_json_array(DEFERRAL_REASONS)}'::jsonb AND "
        "(deferral_reasons = '[]'::jsonb OR (type = 'VACCINE' AND animal_id IS NOT NULL))",
    )
    op.add_column(
        "health_round_exclusions",
        sa.Column(
            "exclusion_kind",
            sa.String(16),
            server_default=sa.text("'OTHER'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_health_round_exclusions_kind",
        "health_round_exclusions",
        f"exclusion_kind IN ({_in(EXCLUSION_KINDS)})",
    )

    op.execute(
        f"""
        CREATE FUNCTION {_MARK_IMMUTABLE}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                -- A mark leaves only with its duty or its goat (the cascading
                -- keys delete it after its parent is already gone).
                IF NOT EXISTS (
                    SELECT 1 FROM animals WHERE farm_id = OLD.farm_id AND id = OLD.animal_id
                ) OR (
                    OLD.task_id IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM tasks WHERE farm_id = OLD.farm_id AND id = OLD.task_id
                    )
                ) THEN
                    RETURN OLD;
                END IF;
                RAISE EXCEPTION 'vaccine_fitness_marks is append-only'
                    USING ERRCODE = '23514';
            END IF;
            -- The one update: a single void, every other column unchanged.
            IF OLD.voided_at IS NULL AND NEW.voided_at IS NOT NULL
               AND NEW.id = OLD.id AND NEW.farm_id = OLD.farm_id
               AND NEW.task_id IS NOT DISTINCT FROM OLD.task_id
               AND NEW.animal_id = OLD.animal_id AND NEW.marked_on = OLD.marked_on
               AND NEW.signs = OLD.signs
               AND NEW.temperature_c IS NOT DISTINCT FROM OLD.temperature_c
               AND NEW.note IS NOT DISTINCT FROM OLD.note
               AND NEW.recorded_by_id = OLD.recorded_by_id
               AND NEW.recorded_at = OLD.recorded_at THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'vaccine_fitness_marks is append-only: a mark is voided once'
                USING ERRCODE = '23514';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_{_MARK_IMMUTABLE} BEFORE UPDATE OR DELETE ON vaccine_fitness_marks "
        f"FOR EACH ROW EXECUTE FUNCTION {_MARK_IMMUTABLE}()"
    )
    op.execute(
        f"""
        CREATE FUNCTION {_MARK_CONTRACT}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            duty_category text;
            duty_animal integer;
            duty_batch integer;
            animal_batch integer;
        BEGIN
            IF NEW.task_id IS NULL THEN
                RETURN NEW;
            END IF;
            SELECT category, animal_id, purchase_batch_id
              INTO duty_category, duty_animal, duty_batch
              FROM tasks WHERE farm_id = NEW.farm_id AND id = NEW.task_id;
            IF NOT FOUND OR duty_category <> 'VACCINE' THEN
                RAISE EXCEPTION 'a fitness mark names a vaccine duty of its farm'
                    USING ERRCODE = '23514';
            END IF;
            IF EXISTS (
                SELECT 1 FROM health_rounds WHERE farm_id = NEW.farm_id AND task_id = NEW.task_id
            ) THEN
                IF EXISTS (
                    SELECT 1 FROM health_round_targets
                    WHERE farm_id = NEW.farm_id AND task_id = NEW.task_id
                      AND animal_id = NEW.animal_id
                ) THEN
                    RETURN NEW;
                END IF;
            ELSIF duty_animal IS NULL AND duty_batch IS NOT NULL THEN
                SELECT purchase_batch_id INTO animal_batch
                  FROM animals WHERE farm_id = NEW.farm_id AND id = NEW.animal_id;
                IF animal_batch IS NOT DISTINCT FROM duty_batch THEN
                    RETURN NEW;
                END IF;
            ELSIF duty_animal = NEW.animal_id THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION
                'a fitness mark names its duty''s round target, batch animal or own goat'
                USING ERRCODE = '23514';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_{_MARK_CONTRACT} BEFORE INSERT ON vaccine_fitness_marks "
        f"FOR EACH ROW EXECUTE FUNCTION {_MARK_CONTRACT}()"
    )
    op.execute(
        f"""
        CREATE FUNCTION {_DEFERRAL_IMMUTABLE}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND (
                NOT EXISTS (
                    SELECT 1 FROM tasks WHERE farm_id = OLD.farm_id AND id = OLD.task_id
                ) OR NOT EXISTS (
                    SELECT 1 FROM animals WHERE farm_id = OLD.farm_id AND id = OLD.animal_id
                )
            ) THEN
                -- A row leaves only with its list (or its goat).
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'vaccine_deferrals is append-only'
                USING ERRCODE = '23514';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_{_DEFERRAL_IMMUTABLE} BEFORE UPDATE OR DELETE ON vaccine_deferrals "
        f"FOR EACH ROW EXECUTE FUNCTION {_DEFERRAL_IMMUTABLE}()"
    )
    op.execute(
        f"""
        CREATE FUNCTION {_DEFERRAL_CONTRACT}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            duty_category text;
            duty_animal integer;
            duty_batch integer;
            components jsonb;
            animal_batch integer;
        BEGIN
            SELECT category, animal_id, purchase_batch_id
              INTO duty_category, duty_animal, duty_batch
              FROM tasks WHERE farm_id = NEW.farm_id AND id = NEW.task_id;
            IF NOT FOUND OR duty_category <> 'VACCINE' THEN
                RAISE EXCEPTION 'a vaccine deferral names a vaccine duty of its farm'
                    USING ERRCODE = '23514';
            END IF;
            SELECT required_components INTO components
              FROM health_rounds WHERE farm_id = NEW.farm_id AND task_id = NEW.task_id;
            IF FOUND THEN
                IF NEW.round_task_id IS NOT DISTINCT FROM NEW.task_id
                   AND components ? NEW.programme THEN
                    RETURN NEW;
                END IF;
            ELSIF NEW.round_task_id IS NULL AND duty_animal IS NULL
                  AND duty_batch IS NOT NULL THEN
                SELECT purchase_batch_id INTO animal_batch
                  FROM animals WHERE farm_id = NEW.farm_id AND id = NEW.animal_id;
                IF animal_batch IS NOT DISTINCT FROM duty_batch AND EXISTS (
                    SELECT 1 FROM vaccine_templates
                    WHERE name = NEW.programme AND event_type = 'VACCINE'
                ) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION
                'a vaccine deferral names a round''s declared component for its target, '
                'or a seeded vaccine of a batch duty for an animal of its batch'
                USING ERRCODE = '23514';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_{_DEFERRAL_CONTRACT} BEFORE INSERT ON vaccine_deferrals "
        f"FOR EACH ROW EXECUTE FUNCTION {_DEFERRAL_CONTRACT}()"
    )
    arguments = ", ".join(f"'{column}'" for column in _MARK_ACTORS)
    watched = ", ".join(("farm_id", *_MARK_ACTORS))
    op.execute(
        "CREATE TRIGGER trg_vaccine_fitness_marks_farm_actor_insert BEFORE INSERT ON "
        "vaccine_fitness_marks FOR EACH ROW EXECUTE FUNCTION "
        f"enforce_farm_actor_attribution({arguments})"
    )
    op.execute(
        "CREATE TRIGGER trg_vaccine_fitness_marks_farm_actor_update BEFORE UPDATE OF "
        f"{watched} ON vaccine_fitness_marks FOR EACH ROW EXECUTE FUNCTION "
        f"enforce_farm_actor_attribution({arguments})"
    )


def downgrade() -> None:
    marks = _count("SELECT count(*) FROM vaccine_fitness_marks")
    voided = _count("SELECT count(*) FROM vaccine_fitness_marks WHERE voided_at IS NOT NULL")
    logger.warning(
        "%s: downgrade drops %d 'Not fit today' mark(s), %d of them voided: the older "
        "release keeps no fitness marks",
        LOG,
        marks,
        voided,
    )
    rows = op.get_bind().execute(
        sa.text("SELECT reason, count(*) FROM vaccine_deferrals GROUP BY reason ORDER BY reason")
    )
    by_reason = ", ".join(f"{reason} {count}" for reason, count in rows.all()) or "none"
    logger.warning(
        "%s: downgrade drops the vaccine deferral rows (%s): the older release asks every "
        "listed goat, and owes no deferred dose",
        LOG,
        by_reason,
    )
    given = _count("SELECT count(*) FROM health_events WHERE deferral_reasons <> '[]'::jsonb")
    logger.warning(
        "%s: downgrade drops the given-anyway reasons of %d vaccine record(s) (the doses stay)",
        LOG,
        given,
    )
    kinds = op.get_bind().execute(
        sa.text(
            "SELECT exclusion_kind, count(*) FROM health_round_exclusions "
            "WHERE exclusion_kind <> 'OTHER' GROUP BY exclusion_kind ORDER BY exclusion_kind"
        )
    )
    by_kind = ", ".join(f"{kind} {count}" for kind, count in kinds.all()) or "none"
    logger.warning(
        "%s: downgrade drops the exclusion kinds (%s): every exclusion keeps its reason",
        LOG,
        by_kind,
    )
    op.execute("DROP TRIGGER trg_vaccine_fitness_marks_farm_actor_update ON vaccine_fitness_marks")
    op.execute("DROP TRIGGER trg_vaccine_fitness_marks_farm_actor_insert ON vaccine_fitness_marks")
    op.execute(f"DROP TRIGGER trg_{_DEFERRAL_CONTRACT} ON vaccine_deferrals")
    op.execute(f"DROP TRIGGER trg_{_DEFERRAL_IMMUTABLE} ON vaccine_deferrals")
    op.execute(f"DROP TRIGGER trg_{_MARK_CONTRACT} ON vaccine_fitness_marks")
    op.execute(f"DROP TRIGGER trg_{_MARK_IMMUTABLE} ON vaccine_fitness_marks")
    op.execute(f"DROP FUNCTION {_DEFERRAL_CONTRACT}()")
    op.execute(f"DROP FUNCTION {_DEFERRAL_IMMUTABLE}()")
    op.execute(f"DROP FUNCTION {_MARK_CONTRACT}()")
    op.execute(f"DROP FUNCTION {_MARK_IMMUTABLE}()")
    op.drop_constraint("ck_health_round_exclusions_kind", "health_round_exclusions", type_="check")
    op.drop_column("health_round_exclusions", "exclusion_kind")
    op.drop_constraint("ck_health_events_deferral_reasons", "health_events", type_="check")
    op.drop_column("health_events", "deferral_reasons")
    op.drop_index("ix_vaccine_deferrals_farm_animal_programme", table_name="vaccine_deferrals")
    op.drop_table("vaccine_deferrals")
    op.drop_index("ix_vaccine_fitness_marks_farm_task", table_name="vaccine_fitness_marks")
    op.drop_index("ix_vaccine_fitness_marks_farm_animal_day", table_name="vaccine_fitness_marks")
    op.drop_table("vaccine_fitness_marks")
