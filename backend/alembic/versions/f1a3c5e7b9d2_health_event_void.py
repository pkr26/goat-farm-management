"""void a wrong health record; group each record with its submission

Revision ID: f1a3c5e7b9d2
Revises: d7f9b1c3e5a8
Create Date: 2026-12-10 00:00:00.000000+00:00

hfu-09. A health_events row had no void state and no correction route, and
every reader treated every row as a real dose or medicine hold: a PPR dose
recorded for a goat being excluded kept it covered, a pen entered twice gave
every goat two same-day doses (so no booster round listed them), a withdrawal
on the wrong pen held healthy males from sale, and the expense booked with
the entry could not be reversed (finance refuses amount changes on a
HEALTH_EVENT row, and the ledger forbids negative rows). POST
/api/health/events/{event_id}/void now voids a record (or its whole
submission) in place; every dose, withdrawal and chronology reader ignores a
voided row, and the submission's expense is re-booked for what is still live.

Upgrade:
1. health_events gains voided_at (naive UTC, like every stored timestamp),
   voided_by_id (FK users, ON DELETE RESTRICT) and void_reason varchar(255),
   all NULL, with CHECK ck_health_events_void_state mirroring
   ck_transactions_void_state (all three NULL, or voided_at with a non-blank
   reason). No row is voided.
2. entry_id integer NULL: the first record's id of the submission it was
   entered with (the application sets it on every new record), indexed with
   farm_id, and CHECK ck_health_events_entry_order (never a later row). A
   second index, ix_health_events_animal_date_id (animal_id, date DESC, id
   DESC), bounds the schedule's evidence scan of an animal's newest records
   of any linkage (services/health.load_dose_evidence).
3. Backfill, never guessing. A submission with a cost booked one
   HEALTH_EVENT transaction whose source_id is its first record and whose
   amount is the sum of its records' cost shares (record_health_event). For
   each such ledger chain (its original row; a correction can change only
   the notes), the run of records starting at source_id that follow it on
   the same farm, in id order, with identical created_by_id, date, type,
   product_name, disease_target, dose, route, purchase_batch_id,
   schedule_template_id, withdrawal_until and notes and a cost of their own,
   stopping at the next chain's first record, is the submission:
   - when the run's costs add up to the original amount, every record of it
     gets entry_id = source_id;
   - otherwise (another submission interleaved, a hand-edited row) only the
     first record does: the void then leaves that ledger row unchanged,
     because the records it would re-book no longer add up to it.
   A record with no cost booked no ledger row and becomes its own entry
   (entry_id = id). A costed record outside every chain keeps NULL: it can be
   voided record by record, never as a whole entry, and the ledger is left
   alone. The counts are logged.
4. Health-round evidence stays append-only (health_round_fact_immutable,
   f6c0e4f8b3d1) except for two new delete cases, both how a void takes
   back the coverage a voided record gave:
   - a coverage row whose cited record is voided (the dose it claimed);
   - on a PENDING round, a coverage row citing a live record when the same
     animal has a voided VACCINE or DEWORMING record (same farm) dated on
     or before the cited record's date: the round may have pre-credited the
     live record as a completed primary course because that earlier dose
     existed (a pen entered twice, the older copy voided), and the void
     re-checks it by the round's own rule (services/health_void.py removes
     only a credit that qualified before the void and does not after).
   Coverage citing a live record is otherwise still append-only, on every
   round, and so is a closed round's. And a coverage row can no longer be
   inserted for a voided record (health_round_coverage_contract refuses it
   like any mismatched evidence).
5. After the backfill, trigger trg_health_events_void_once (function
   health_event_void_once) refuses, with SQLSTATE 23514 'A voided health
   record stays voided', any change to a voided record's void columns
   (un-voiding, re-voiding) and any change to an entry_id once set. The
   application's two writes stay allowed: entry_id NULL to the submission's
   first id (record_health_event), and the void columns NULL to set.

Downgrade. The older release has no void: it would count a voided dose as
given (covering rounds, crediting the schedule) and a voided withdrawal as
holding the animal from sale, so the voided records (exactly the rows with
voided_at set) are deleted, their count logged, after any round coverage
still citing one (the void already removed it). One exception: a voided
record a movement restriction action cites (a voided suspicion) is kept,
because the action is immutable (trg on movement_restriction_actions) and
cites it; the restriction itself stayed in this release too, and the older
release reads the record as live again (a withdrawal on it would hold the
animal from sale again, the safe side). Their count is logged. A
still-PENDING catch-up round a void issued (title_key
health_record_void_catch_up_round) is SKIPPED with no user and the reason
'Older release has no health-record void': the older release reads its
English title as a whole-herd round. The ledger rows a void reversed and
re-booked stay as they are (ordinary corrections). The void reasons and the
entry grouping are lost; re-upgrading backfills the entries again but cannot
bring the voided records back. Last, both trigger functions are restored to
their f6c0e4f8b3d1 bodies. The void-once trigger and its function are
dropped first.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f1a3c5e7b9d2"
down_revision: str | Sequence[str] | None = "d7f9b1c3e5a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "health_events"
VOID_STATE = "ck_health_events_void_state"
ENTRY_ORDER = "ck_health_events_entry_order"
VOIDED_BY_FK = "health_events_voided_by_id_fkey"
ENTRY_INDEX = "ix_health_events_farm_entry"
ANIMAL_DATE_INDEX = "ix_health_events_animal_date_id"
# Frozen literals: a migration never imports application constants.
CATCH_UP_TITLE_KEY = "health_record_void_catch_up_round"
DOWNGRADE_SKIP_REASON = "Older release has no health-record void"

# The fields one submission writes identically on every record it creates
# (record_health_event). IS NOT DISTINCT FROM: an empty field is NULL.
_SAME_SUBMISSION_FIELDS = (
    "created_by_id",
    "date",
    "type",
    "product_name",
    "disease_target",
    "dose",
    "route",
    "purchase_batch_id",
    "schedule_template_id",
    "withdrawal_until",
    "notes",
)
_FOLLOWS_PREVIOUS_SQL = " AND ".join(
    f"previous.{field} IS NOT DISTINCT FROM event.{field}" for field in _SAME_SUBMISSION_FIELDS
)

# One pass over the farm's records in id order (gaps and islands): a record
# continues the run of the record before it when both carry a cost, the
# submission fields are identical and it is not itself a chain's first
# record. Each run whose first record is a chain's first record is a
# candidate submission.
_RUNS_SQL = f"""
WITH chains AS (
    SELECT DISTINCT ON (farm_id, source_id) farm_id, source_id, amount
    FROM transactions
    WHERE source_type = 'HEALTH_EVENT' AND correction_of_id IS NULL
    ORDER BY farm_id, source_id, id
),
ordered AS (
    SELECT id, farm_id, LAG(id) OVER (PARTITION BY farm_id ORDER BY id) AS previous_id
    FROM health_events
),
marked AS (
    SELECT
        event.id,
        event.farm_id,
        event.cost,
        CASE
            WHEN chain.source_id IS NULL
                AND event.cost IS NOT NULL
                AND previous.cost IS NOT NULL
                AND {_FOLLOWS_PREVIOUS_SQL}
            THEN 0
            ELSE 1
        END AS starts_run
    FROM ordered
    JOIN health_events AS event ON event.id = ordered.id
    LEFT JOIN health_events AS previous ON previous.id = ordered.previous_id
    LEFT JOIN chains AS chain
        ON chain.farm_id = event.farm_id AND chain.source_id = event.id
),
runs AS (
    SELECT
        id,
        farm_id,
        cost,
        SUM(starts_run) OVER (PARTITION BY farm_id ORDER BY id) AS run_number
    FROM marked
),
heads AS (
    SELECT farm_id, run_number, MIN(id) AS head_id, SUM(cost) AS total
    FROM runs
    GROUP BY farm_id, run_number
),
submissions AS (
    SELECT runs.id, heads.head_id, (heads.total = chain.amount) AS adds_up
    FROM runs
    JOIN heads ON heads.farm_id = runs.farm_id AND heads.run_number = runs.run_number
    JOIN chains AS chain ON chain.farm_id = heads.farm_id AND chain.source_id = heads.head_id
)
"""


# health_round_fact_immutable() and health_round_coverage_contract() exactly
# as f6c0e4f8b3d1 created them (the downgrade restores these bodies).
_FACT_IMMUTABLE_BEFORE = (
    "CREATE OR REPLACE FUNCTION health_round_fact_immutable() RETURNS trigger LANGUAGE "
    "plpgsql AS $$ BEGIN\n"
    "        IF TG_OP='DELETE' THEN\n"
    "            IF TG_TABLE_NAME='health_rounds' THEN\n"
    "                IF NOT EXISTS (SELECT 1 FROM tasks WHERE id=OLD.task_id)"
    " THEN RETURN OLD; END IF;\n"
    "            ELSE\n"
    "                IF NOT EXISTS (SELECT 1 FROM health_rounds WHERE "
    "task_id=OLD.task_id) THEN RETURN OLD; END IF;\n"
    "            END IF;\n"
    "        END IF;\n"
    "        RAISE EXCEPTION 'Health-round evidence is append-only' USING "
    "ERRCODE='23514'; END $$"
)
# The same, plus: a coverage row citing a voided record may be deleted (the
# void removes it), and so may a PENDING round's coverage of a live record
# when the same animal has a voided VACCINE/DEWORMING record dated on or
# before it (the void re-checks the credit that record may have primed). The
# coverage-only fields are read in a nested IF, which PL/pgSQL prepares only
# when it runs for a coverage row.
_FACT_IMMUTABLE_AFTER = (
    "CREATE OR REPLACE FUNCTION health_round_fact_immutable() RETURNS trigger LANGUAGE "
    "plpgsql AS $$ BEGIN\n"
    "        IF TG_OP='DELETE' THEN\n"
    "            IF TG_TABLE_NAME='health_rounds' THEN\n"
    "                IF NOT EXISTS (SELECT 1 FROM tasks WHERE id=OLD.task_id)"
    " THEN RETURN OLD; END IF;\n"
    "            ELSE\n"
    "                IF NOT EXISTS (SELECT 1 FROM health_rounds WHERE "
    "task_id=OLD.task_id) THEN RETURN OLD; END IF;\n"
    "                IF TG_TABLE_NAME='health_round_coverage' THEN\n"
    "                    IF EXISTS (SELECT 1 FROM health_events WHERE "
    "id=OLD.health_event_id AND farm_id=OLD.farm_id AND voided_at IS NOT NULL) "
    "THEN RETURN OLD; END IF;\n"
    "                    IF EXISTS (SELECT 1 FROM tasks AS task "
    "JOIN health_events AS cited ON cited.id=OLD.health_event_id "
    "AND cited.farm_id=OLD.farm_id AND cited.animal_id=OLD.animal_id "
    "AND cited.voided_at IS NULL "
    "WHERE task.id=OLD.task_id AND task.farm_id=OLD.farm_id "
    "AND task.status='PENDING' AND EXISTS (SELECT 1 FROM health_events AS earlier "
    "WHERE earlier.farm_id=cited.farm_id AND earlier.animal_id=cited.animal_id "
    "AND earlier.type IN ('VACCINE','DEWORMING') "
    "AND earlier.voided_at IS NOT NULL AND earlier.date <= cited.date)) "
    "THEN RETURN OLD; END IF;\n"
    "                END IF;\n"
    "            END IF;\n"
    "        END IF;\n"
    "        RAISE EXCEPTION 'Health-round evidence is append-only' USING "
    "ERRCODE='23514'; END $$"
)
_COVERAGE_CONTRACT = (
    "CREATE OR REPLACE FUNCTION health_round_coverage_contract() RETURNS trigger "
    "LANGUAGE plpgsql AS $$\n"
    "    DECLARE declared jsonb; event_type text; task_type text;\n"
    "    BEGIN\n"
    "        SELECT r.required_components,t.category INTO declared,task_type\n"
    "        FROM health_rounds r JOIN tasks t ON t.id=r.task_id AND "
    "t.farm_id=r.farm_id\n"
    "        WHERE r.task_id=NEW.task_id AND r.farm_id=NEW.farm_id FOR SHARE "
    "OF r,t;\n"
    "        SELECT type INTO event_type FROM health_events WHERE "
    "id=NEW.health_event_id\n"
    "            AND farm_id=NEW.farm_id AND animal_id=NEW.animal_id{live} FOR "
    "SHARE;\n"
    "        IF declared IS NULL OR NOT (declared ? NEW.component)\n"
    "            OR task_type NOT IN ('VACCINE','DEWORMING') OR event_type IS"
    " DISTINCT FROM task_type THEN\n"
    "            RAISE EXCEPTION 'Round coverage must match a declared "
    "component and clinical event type' USING ERRCODE='23514';\n"
    "        END IF; RETURN NEW;\n"
    "    END $$"
)
_COVERAGE_CONTRACT_BEFORE = _COVERAGE_CONTRACT.format(live="")
_COVERAGE_CONTRACT_AFTER = _COVERAGE_CONTRACT.format(live=" AND voided_at IS NULL")

VOID_ONCE_FUNCTION = "health_event_void_once"
VOID_ONCE_TRIGGER = "trg_health_events_void_once"
_VOID_ONCE = (
    f"CREATE FUNCTION {VOID_ONCE_FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN\n"
    "        IF OLD.voided_at IS NOT NULL AND (\n"
    "            NEW.voided_at IS DISTINCT FROM OLD.voided_at\n"
    "            OR NEW.voided_by_id IS DISTINCT FROM OLD.voided_by_id\n"
    "            OR NEW.void_reason IS DISTINCT FROM OLD.void_reason) THEN\n"
    "            RAISE EXCEPTION 'A voided health record stays voided' USING ERRCODE='23514';\n"
    "        END IF;\n"
    "        IF OLD.entry_id IS NOT NULL AND NEW.entry_id IS DISTINCT FROM OLD.entry_id THEN\n"
    "            RAISE EXCEPTION 'A voided health record stays voided' USING ERRCODE='23514';\n"
    "        END IF;\n"
    "        RETURN NEW; END $$"
)


def _apply(what: str, sql: str) -> None:
    """Run one guarded data statement and log how many rows it changed
    (offline --sql rendering emits the statement unchanged)."""
    if op.get_context().as_sql:
        op.execute(sql)
        return
    result = op.get_bind().execute(sa.text(sql))
    logger.info("hfu-09: %s: %d row%s", what, result.rowcount, "" if result.rowcount == 1 else "s")


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("voided_at", sa.DateTime(), nullable=True))
    op.add_column(TABLE, sa.Column("voided_by_id", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("void_reason", sa.String(length=255), nullable=True))
    op.add_column(TABLE, sa.Column("entry_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        VOIDED_BY_FK, TABLE, "users", ["voided_by_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_check_constraint(
        VOID_STATE,
        TABLE,
        "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
        "(voided_at IS NOT NULL AND void_reason IS NOT NULL AND btrim(void_reason) <> '')",
    )
    op.create_check_constraint(ENTRY_ORDER, TABLE, "entry_id IS NULL OR entry_id <= id")
    op.create_index(ENTRY_INDEX, TABLE, ["farm_id", "entry_id"])
    op.create_index(
        ANIMAL_DATE_INDEX,
        TABLE,
        ["animal_id", sa.text("date DESC"), sa.text("id DESC")],
    )
    _apply(
        "records grouped with a submission whose costs add up to its ledger row",
        f"{_RUNS_SQL} UPDATE health_events SET entry_id = submissions.head_id "
        "FROM submissions WHERE health_events.id = submissions.id AND submissions.adds_up",
    )
    _apply(
        "first records of a submission that could not be proven (entry on that record only)",
        f"{_RUNS_SQL} UPDATE health_events SET entry_id = submissions.head_id "
        "FROM submissions WHERE health_events.id = submissions.id "
        "AND submissions.id = submissions.head_id AND submissions.adds_up IS NOT TRUE",
    )
    _apply(
        "records without a cost made their own entry",
        "UPDATE health_events SET entry_id = id WHERE cost IS NULL AND entry_id IS NULL",
    )
    op.execute(_FACT_IMMUTABLE_AFTER)
    op.execute(_COVERAGE_CONTRACT_AFTER)
    # After the backfill, which sets entry_id NULL -> id: from here on a
    # record's void columns are written once and its entry never moves.
    op.execute(_VOID_ONCE)
    op.execute(
        f"CREATE TRIGGER {VOID_ONCE_TRIGGER} BEFORE UPDATE OF voided_at, voided_by_id, "
        f"void_reason, entry_id ON {TABLE} FOR EACH ROW EXECUTE FUNCTION {VOID_ONCE_FUNCTION}()"
    )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER {VOID_ONCE_TRIGGER} ON {TABLE}")
    op.execute(f"DROP FUNCTION {VOID_ONCE_FUNCTION}()")
    _apply(
        "pending void catch-up rounds skipped for the older release",
        "UPDATE tasks SET status = 'SKIPPED', skipped_by_id = NULL, "
        "skipped_at = timezone('UTC', now()), verification_note = NULL, "
        f"rejected_by_id = NULL, rejected_at = NULL, skip_reason = '{DOWNGRADE_SKIP_REASON}' "
        f"WHERE status = 'PENDING' AND title_key = '{CATCH_UP_TITLE_KEY}' "
        "AND animal_id IS NULL AND purchase_batch_id IS NULL",
    )
    _apply(
        "round coverage citing a voided record removed",
        "DELETE FROM health_round_coverage WHERE health_event_id IN "
        "(SELECT id FROM health_events WHERE voided_at IS NOT NULL)",
    )
    if not op.get_context().as_sql:
        kept = (
            op.get_bind()
            .execute(
                sa.text(
                    "SELECT count(*) FROM health_events WHERE voided_at IS NOT NULL AND EXISTS "
                    "(SELECT 1 FROM movement_restriction_actions AS action "
                    "WHERE action.health_event_id = health_events.id)"
                )
            )
            .scalar_one()
        )
        logger.info(
            "hfu-09: voided health records kept because a restriction action cites them: %d",
            kept,
        )
    _apply(
        "voided health records removed (the older release has no void)",
        "DELETE FROM health_events WHERE voided_at IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM movement_restriction_actions AS action "
        "WHERE action.health_event_id = health_events.id)",
    )
    op.execute(_COVERAGE_CONTRACT_BEFORE)
    op.execute(_FACT_IMMUTABLE_BEFORE)
    op.drop_index(ANIMAL_DATE_INDEX, table_name=TABLE)
    op.drop_index(ENTRY_INDEX, table_name=TABLE)
    op.drop_constraint(ENTRY_ORDER, TABLE, type_="check")
    op.drop_constraint(VOID_STATE, TABLE, type_="check")
    op.drop_constraint(VOIDED_BY_FK, TABLE, type_="foreignkey")
    op.drop_column(TABLE, "entry_id")
    op.drop_column(TABLE, "void_reason")
    op.drop_column(TABLE, "voided_by_id")
    op.drop_column(TABLE, "voided_at")
