"""quarantine protocol v2, round B: test results, inspections, findings, bars, investigations

Revision ID: f9b1d3e5a7c2
Revises: e7a9c1d3f5b8
Create Date: 2026-12-27 12:00:00.000000+00:00

quarantine-v2, round B (the owner's research register of 18 December 2026:
H08-QUARANTINE, Q14, Q18; principles audit pa-02, pa-03; OD-9 per-goat worm
counts, OD-19 the Johne's screen). No farm holds goats yet (the owner's update
of 18 December 2026): the new tables start empty, and no data step runs.

Upgrade, in the release's transaction (ops-01: the runtime grants of the new
tables come from app.db_privileges, applied by alembic/env.py in this one
transaction):

1. ``animals.source_flock`` (text, null): the flock a bought goat came from
   (R45 (3), R65 (1); none recorded: her batch's supplier).
2. ck_animals_mortality_cause_code widens to PUT_DOWN (a slaughter-only goat
   put down by a vet, an explained death) and CCPP_SUSPECTED (a death the vet
   suspects of CCPP), replaced NOT VALID and validated (it only widens).
3. Seven append-only tables, each with its tenant keys ((farm_id, x_id) to
   animals, purchase_batches, tasks and its own parent), CHECK vocabularies
   and indexes:

   * animal_test_samples: a sample (or a pool, or 'no sample today') and the
     tests asked of it;
   * animal_test_results: one test's result on a sample, one live result per
     sample and test (uq_animal_test_results_live);
   * quarantine_inspections (the day-1 arrival check, one live per batch:
     uq_quarantine_inspections_live_arrival; the day-30 vet visit) and their
     per-goat rows quarantine_goat_checks;
   * quarantine_findings (cleared once by the vet with a reference);
   * animal_breeding_bars (one live bar per goat and reason);
   * brucellosis_investigations (one open per goat).

   One trigger function, quarantine_v2_append_only(), refuses every DELETE
   and every UPDATE but the ones its arguments name: a single void (voided_at
   from NULL), a single clearance (cleared_on) or close (closed_on), and the
   terminal-duty purge nulling task_id once its duty is gone. Every row's
   actors are farm members (enforce_farm_actor_attribution).
4. Repair 1 of round B (amended in place: this revision is not yet on the
   committed branch, and CI's immutability gate reads committed history):
   * quarantine_v2_sample_pool_members() and its BEFORE INSERT trigger
     trg_animal_test_samples_pool_members: every member of a pool is an
     animal of the sample's farm and batch (23503 otherwise);
   * animal_test_results.smear_organism (THEILERIA, BABESIA, ANAPLASMA,
     OTHER), only on a positive blood smear;
   * quarantine_goat_checks.weight_confirmed and weight_records
     .weight_confirmed (a weight 3x off her reference, re-weighed), and
     weight_records.quarantine_goat_check_id with its tenant key to the
     goat-check row (an arrival check's void removes its weight records).
   A database already at this revision is downgraded to e7a9c1d3f5b8 before
   the amended revision is applied (Alembic never re-runs an applied one).
5. Repair 5 of round B (amended in place, for the same reason):
   * animal_test_samples.before_drench: whether a pooled dung sample taken on
     the drench day was taken before the drench (null: not asked);
   * animal_test_results.breeding_record_id, the pregnancy a PREGNANT scan
     recorded or re-dated, written once after the result (the append-only
     trigger admits that one fill), and .gestation_confirmed ('is 35 days
     right?' answered yes);
   * breeding_records.confirmed_by (SELLER_WORD, VET, SCAN; null on older
     rows) and ck_breeding_records_estimated_outcome also admits UNASSESSED:
     an estimated pregnancy a corrected scan or the vet disproved is closed
     as never assessed, and no loss is invented;
   * health_events.withheld_classes: the drug groups a medicine caution told
     the crew to leave out of a quarantine drench, kept as they stood when the
     dose was saved, and .void_asks_again: the void dialog's 'ask for it
     again' answer;
   * quarantine_goat_checks.own_age_recorded_before (a voided check gives the
     goat back the age stamp she had), and the finding kind LATE_PREGNANT (the
     arrival look 'visibly late in pregnancy', cleared by the vet like any
     other finding).

Downgrade (each lossy step logged with its count): the weight-record link
and confirmation, the pool trigger, the triggers, the function and the seven
tables go; a PUT_DOWN or CCPP_SUSPECTED death becomes
OTHER with its words kept in mortality_cause (filled only when empty), and
the narrower CHECK is restored; source_flock is dropped. An estimated
pregnancy closed UNASSESSED is deleted, its duties losing their link and its
audit rows going with it (the older CHECK refuses the row and the older release
has no such close), and the columns repair 5 added are dropped.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f9b1d3e5a7c2"
down_revision: str | Sequence[str] | None = "e7a9c1d3f5b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "quarantine-v2 round B"

# Frozen literals: a migration never imports application constants
# (tests/test_quarantine_v2_results_migration.py ties them to the models).
MORTALITY_BEFORE = (
    "PNEUMONIA",
    "DIARRHOEA",
    "COLIBACILLOSIS",
    "ENTEROTOXAEMIA",
    "PPR_SUSPECTED",
    "FMD_SUSPECTED",
    "GOAT_POX_SUSPECTED",
    "PARASITISM",
    "COCCIDIOSIS",
    "NUTRITIONAL",
    "HEAT_STRESS",
    "PREDATION",
    "ACCIDENT",
    "DYSTOCIA",
    "OLD_AGE",
    "OTHER",
    "UNKNOWN",
)
MORTALITY_NEW = ("PUT_DOWN", "CCPP_SUSPECTED")
MORTALITY_WORDS = {"PUT_DOWN": "Put down", "CCPP_SUSPECTED": "CCPP suspected"}
MORTALITY_CHECK = "ck_animals_mortality_cause_code"

SAMPLE_KINDS = (
    "FEC_POOLED",
    "FEC",
    "SERUM",
    "JOHNES_FAECES",
    "BLOOD_SMEAR",
    "SKIN_SCRAPING",
    "PREGNANCY_SCAN",
)
TEST_CODES = (
    "FEC",
    "RBPT",
    "IELISA",
    "CFT",
    "JOHNES_PCR",
    "JOHNES_ELISA",
    "BLOOD_SMEAR",
    "SKIN_SCRAPING",
    "PREGNANCY_SCAN",
)
LAB_RESULTS = ("POSITIVE", "NEGATIVE", "INCONCLUSIVE", "SAMPLE_FAILED")
FEC_RESULTS = ("POSITIVE", "NEGATIVE", "SAMPLE_FAILED")
SCAN_RESULTS = ("PREGNANT", "OPEN", "NOT_SURE")
FEC_METHODS = ("MCMASTER", "MINI_FLOTAC", "FLOTAC", "WISCONSIN")
FEC_MAX_FACTOR = 100
FEC_MAX_EPG = 1_000_000
FEC_POOL_MAX = 10
JOHNES_POOL_MAX = 5
SCAN_ROUTES = ("TRANSRECTAL", "TRANSABDOMINAL")
# R61, DAHD SVTG 4.2: the organism a positive blood smear shows (the
# tick-fever treatment's evidence matches it).
SMEAR_ORGANISMS = ("THEILERIA", "BABESIA", "ANAPLASMA", "OTHER")
SCAN_MAX_GESTATION_DAY = 160
SCAN_MAX_KIDS = 5
INSPECTION_KINDS = ("ARRIVAL", "VET_VISIT")
HOLD_SIGNS = (
    "COUGH",
    "FAST_BREATHING",
    "NASAL_DISCHARGE",
    "EYE_DISCHARGE",
    "MOUTH_SORES",
    "DIARRHOEA",
    "POX_LESIONS",
    "FOOT_BLISTERS",
)
FINDING_KINDS = (
    "ORF",
    "ABSCESS",
    "LAMENESS",
    "FOOT_ROT",
    "ITCHY_CRUSTED",
    "TICKS",
    "LICE",
    "PALE",
    "ORCHITIS",
    "LATE_PREGNANT",
)
CLEARANCE_KINDS = ("VET_NOTE", "LAB_RESULT", "AHD_NOTE")
BAR_REASONS = (
    "BRUCELLOSIS_POSITIVE",
    "JOHNES_POSITIVE",
    "JOHNES_REACTOR",
    "CCPP_CARRIER",
    "EGGS_AFTER_REDRENCH",
    "MEAT_ONLY_LITTER",
)
SLAUGHTER_ONLY_BARS = ("BRUCELLOSIS_POSITIVE", "JOHNES_POSITIVE", "JOHNES_REACTOR", "CCPP_CARRIER")
INVESTIGATION_KINDS = ("ABORTION", "ABORTION_OBSERVED", "STILLBIRTH", "ORCHITIS", "RBPT_REACTOR")
INVESTIGATION_STATUSES = ("OPEN", "NEGATIVE", "POSITIVE", "LEFT_HERD")
# Repair 5: whose word an estimated pregnancy rests on, and the four drug
# groups of the quarantine drench (models/medicine_reference
# ANTHELMINTIC_CLASSES).
CONFIRMED_BY = ("SELLER_WORD", "VET", "SCAN")
DRENCH_CLASSES = ("BENZIMIDAZOLE", "IMIDAZOTHIAZOLE", "MACROCYCLIC_LACTONE", "SALICYLANILIDE")
ESTIMATED_CHECK = "ck_breeding_records_estimated_outcome"
ESTIMATED_BEFORE = "service_date_estimated IS FALSE OR outcome IN ('CONFIRMED_PREGNANT', 'ABORTED')"
ESTIMATED_AFTER = (
    "service_date_estimated IS FALSE OR outcome IN ('CONFIRMED_PREGNANT', 'ABORTED', 'UNASSESSED')"
)

VOID_STATE = (
    "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
    "(voided_at IS NOT NULL AND void_reason IS NOT NULL AND btrim(void_reason) <> '')"
)
_UTC_NOW = sa.text("timezone('UTC', now())")
_FUNCTION = "quarantine_v2_append_only"
_VOID = "voided_at:voided_at,voided_by_id,void_reason"
_PURGE = "task_id:task_id"
# (table, the updates it admits, its actor columns)
_TABLES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("animal_test_samples", (_VOID, _PURGE), ("recorded_by_id", "voided_by_id")),
    (
        "animal_test_results",
        (_VOID, "breeding_record_id:breeding_record_id"),
        ("recorded_by_id", "voided_by_id"),
    ),
    ("quarantine_inspections", (_VOID, _PURGE), ("recorded_by_id", "voided_by_id")),
    ("quarantine_goat_checks", (), ()),
    (
        "quarantine_findings",
        (
            _VOID,
            "cleared_on:cleared_on,cleared_by_id,clearance_kind,clearance_reference,vet_name",
        ),
        ("recorded_by_id", "cleared_by_id", "voided_by_id"),
    ),
    ("animal_breeding_bars", (_VOID,), ("placed_by_id", "voided_by_id")),
    (
        "brucellosis_investigations",
        (_VOID, "closed_on:closed_on,status,closed_by_result_id"),
        ("started_by_id", "voided_by_id"),
    ),
)
_DEFERRED_TASK_KEYS = ("fk_animal_test_samples_task", "fk_quarantine_inspections_task")

_APPEND_ONLY = f"""
CREATE FUNCTION {_FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    spec text;
    guard text;
    allowed text[];
    old_row jsonb;
    new_row jsonb;
    i integer;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION '% is append-only: its rows are never deleted', TG_TABLE_NAME
            USING ERRCODE = '23514';
    END IF;
    old_row := to_jsonb(OLD);
    new_row := to_jsonb(NEW);
    FOR i IN 0 .. TG_NARGS - 1 LOOP
        spec := TG_ARGV[i];
        guard := split_part(spec, ':', 1);
        allowed := string_to_array(split_part(spec, ':', 2), ',');
        IF guard = 'task_id' THEN
            -- The terminal-duty purge nulls the link once its duty is gone.
            IF old_row->>'task_id' IS NOT NULL AND new_row->>'task_id' IS NULL
               AND NOT EXISTS (
                   SELECT 1 FROM tasks WHERE id = (old_row->>'task_id')::integer
               )
               AND (new_row - allowed) = (old_row - allowed) THEN
                RETURN NEW;
            END IF;
        ELSIF old_row->>guard IS NULL AND new_row->>guard IS NOT NULL
              AND (new_row - allowed) = (old_row - allowed) THEN
            -- A single void, clearance, close or pregnancy link: nothing
            -- else changes.
            RETURN NEW;
        END IF;
    END LOOP;
    RAISE EXCEPTION '% is append-only: a row is voided, cleared or closed once, never edited',
        TG_TABLE_NAME USING ERRCODE = '23514';
END $$
"""


_POOL_FUNCTION = "quarantine_v2_sample_pool_members"
_POOL_TRIGGER = "trg_animal_test_samples_pool_members"
_WEIGHT_CHECK_KEY = "fk_weight_records_quarantine_goat_check"
_WEIGHT_CHECK_INDEX = "ix_weight_records_farm_quarantine_goat_check"
_POOL_MEMBERS = f"""
CREATE FUNCTION {_POOL_FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    member jsonb;
BEGIN
    FOR member IN SELECT value FROM jsonb_array_elements(NEW.pool_animal_ids) LOOP
        IF jsonb_typeof(member) <> 'number' OR NOT EXISTS (
            SELECT 1 FROM animals
            WHERE animals.id = (member #>> '{{}}')::bigint
              AND animals.farm_id = NEW.farm_id
              AND animals.purchase_batch_id IS NOT DISTINCT FROM NEW.purchase_batch_id
        ) THEN
            RAISE EXCEPTION 'A pool names only animals of its own farm and batch (%)', member
                USING ERRCODE = '23503';
        END IF;
    END LOOP;
    RETURN NEW;
END $$
"""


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


def _swap_mortality_check(values: Sequence[str]) -> None:
    op.drop_constraint(MORTALITY_CHECK, "animals", type_="check")
    op.create_check_constraint(
        MORTALITY_CHECK,
        "animals",
        f"mortality_cause_code IS NULL OR mortality_cause_code IN ({_in(values)})",
        postgresql_not_valid=True,
    )
    op.execute(f"ALTER TABLE animals VALIDATE CONSTRAINT {MORTALITY_CHECK}")


def _void_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("voided_at", sa.DateTime(), nullable=True),
        sa.Column("voided_by_id", sa.Integer(), nullable=True),
        sa.Column("void_reason", sa.String(255), nullable=True),
    ]


def _user_keys(*columns: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint([column], ["users.id"], ondelete="RESTRICT") for column in columns
    ]


def upgrade() -> None:
    op.add_column("animals", sa.Column("source_flock", sa.String(120), nullable=True))
    _swap_mortality_check((*MORTALITY_BEFORE, *MORTALITY_NEW))

    op.create_table(
        "animal_test_samples",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("animal_id", sa.Integer(), nullable=True),
        sa.Column("purchase_batch_id", sa.Integer(), nullable=True),
        sa.Column(
            "task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("sampled_on", sa.Date(), nullable=False),
        sa.Column("pot_number", sa.String(40), nullable=True),
        sa.Column(
            "pool_animal_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "tests_requested",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("stored_frozen", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("before_drench", sa.Boolean(), nullable=True),
        sa.Column("no_sample_reason", sa.String(500), nullable=True),
        sa.Column("outcome_note", sa.String(500), nullable=True),
        sa.Column("recorded_by_id", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False, server_default=_UTC_NOW),
        *_void_columns(),
        *_user_keys("recorded_by_id", "voided_by_id"),
        sa.UniqueConstraint("farm_id", "id", name="uq_animal_test_samples_farm_id_id"),
        sa.ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_animal_test_samples_animal",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_animal_test_samples_batch",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_animal_test_samples_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(f"kind IN ({_in(SAMPLE_KINDS)})", name="ck_animal_test_samples_kind"),
        sa.CheckConstraint(
            "jsonb_typeof(pool_animal_ids) = 'array' AND "
            "((animal_id IS NOT NULL AND jsonb_array_length(pool_animal_ids) = 0) OR "
            "(animal_id IS NULL AND purchase_batch_id IS NOT NULL AND ("
            f"(kind = 'FEC_POOLED' AND jsonb_array_length(pool_animal_ids) BETWEEN 1 AND "
            f"{FEC_POOL_MAX}) OR "
            f"(kind = 'JOHNES_FAECES' AND jsonb_array_length(pool_animal_ids) BETWEEN 2 AND "
            f"{JOHNES_POOL_MAX}))))",
            name="ck_animal_test_samples_target",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(tests_requested) = 'array' AND "
            f"tests_requested <@ '{_json_array(TEST_CODES)}'::jsonb AND "
            "(jsonb_array_length(tests_requested) > 0 OR no_sample_reason IS NOT NULL)",
            name="ck_animal_test_samples_tests",
        ),
        sa.CheckConstraint(
            "no_sample_reason IS NULL OR btrim(no_sample_reason) <> ''",
            name="ck_animal_test_samples_no_sample_reason",
        ),
        sa.CheckConstraint(
            "before_drench IS NULL OR (kind = 'FEC_POOLED' AND no_sample_reason IS NULL)",
            name="ck_animal_test_samples_before_drench",
        ),
        sa.CheckConstraint(
            "pot_number IS NULL OR btrim(pot_number) <> ''",
            name="ck_animal_test_samples_pot_number",
        ),
        sa.CheckConstraint(
            "NOT stored_frozen OR kind IN ('JOHNES_FAECES', 'SERUM')",
            name="ck_animal_test_samples_frozen",
        ),
        sa.CheckConstraint(VOID_STATE, name="ck_animal_test_samples_void_state"),
    )
    op.create_index(
        "ix_animal_test_samples_farm_animal_day",
        "animal_test_samples",
        ["farm_id", "animal_id", "sampled_on", "id"],
    )
    op.create_index(
        "ix_animal_test_samples_farm_batch", "animal_test_samples", ["farm_id", "purchase_batch_id"]
    )
    op.create_index(
        "ix_animal_test_samples_farm_task", "animal_test_samples", ["farm_id", "task_id"]
    )

    op.create_table(
        "animal_test_results",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("sample_id", sa.Integer(), nullable=False),
        sa.Column("test", sa.String(16), nullable=False),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("resulted_on", sa.Date(), nullable=False),
        sa.Column("fec_method", sa.String(16), nullable=True),
        sa.Column("multiplication_factor", sa.SmallInteger(), nullable=True),
        sa.Column("eggs_counted", sa.Integer(), nullable=True),
        sa.Column("strongyle_epg", sa.Integer(), nullable=True),
        sa.Column("nematodirus_epg", sa.Integer(), nullable=True),
        sa.Column("trichuris_epg", sa.Integer(), nullable=True),
        sa.Column("moniezia_epg", sa.Integer(), nullable=True),
        sa.Column("amphistome_epg", sa.Integer(), nullable=True),
        sa.Column("fasciola_epg", sa.Integer(), nullable=True),
        sa.Column("opg", sa.Integer(), nullable=True),
        sa.Column(
            "sedimentation_done", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("scan_route", sa.String(16), nullable=True),
        sa.Column("gestation_day", sa.SmallInteger(), nullable=True),
        sa.Column("kid_count", sa.SmallInteger(), nullable=True),
        sa.Column(
            "gestation_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("breeding_record_id", sa.Integer(), nullable=True),
        sa.Column("smear_organism", sa.String(12), nullable=True),
        sa.Column("lab_reference", sa.String(255), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("recorded_by_id", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False, server_default=_UTC_NOW),
        *_void_columns(),
        *_user_keys("recorded_by_id", "voided_by_id"),
        sa.UniqueConstraint("farm_id", "id", name="uq_animal_test_results_farm_id_id"),
        sa.ForeignKeyConstraint(
            ["farm_id", "sample_id"],
            ["animal_test_samples.farm_id", "animal_test_samples.id"],
            name="fk_animal_test_results_sample",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "breeding_record_id"],
            ["breeding_records.farm_id", "breeding_records.id"],
            name="fk_animal_test_results_breeding_record",
        ),
        sa.CheckConstraint(
            "(breeding_record_id IS NULL AND NOT gestation_confirmed) OR result = 'PREGNANT'",
            name="ck_animal_test_results_pregnancy_link",
        ),
        sa.CheckConstraint(f"test IN ({_in(TEST_CODES)})", name="ck_animal_test_results_test"),
        sa.CheckConstraint(
            f"(test = 'PREGNANCY_SCAN' AND result IN ({_in(SCAN_RESULTS)})) OR "
            f"(test = 'FEC' AND result IN ({_in(FEC_RESULTS)})) OR "
            "(test NOT IN ('PREGNANCY_SCAN', 'FEC') AND "
            f"result IN ({_in(LAB_RESULTS)}))",
            name="ck_animal_test_results_result",
        ),
        sa.CheckConstraint(
            "test <> 'FEC' OR result = 'SAMPLE_FAILED' OR "
            f"(fec_method IN ({_in(FEC_METHODS)}) AND multiplication_factor BETWEEN 1 AND "
            f"{FEC_MAX_FACTOR} AND eggs_counted >= 0 AND strongyle_epg >= 0 AND "
            f"strongyle_epg <= {FEC_MAX_EPG} AND (strongyle_epg > 0) = (result = 'POSITIVE'))",
            name="ck_animal_test_results_fec",
        ),
        sa.CheckConstraint(
            "test = 'FEC' OR (fec_method IS NULL AND multiplication_factor IS NULL AND "
            "eggs_counted IS NULL AND strongyle_epg IS NULL AND nematodirus_epg IS NULL AND "
            "trichuris_epg IS NULL AND moniezia_epg IS NULL AND amphistome_epg IS NULL AND "
            "fasciola_epg IS NULL AND opg IS NULL AND NOT sedimentation_done)",
            name="ck_animal_test_results_fec_fields",
        ),
        sa.CheckConstraint(
            f"(nematodirus_epg IS NULL OR nematodirus_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(trichuris_epg IS NULL OR trichuris_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(moniezia_epg IS NULL OR moniezia_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(amphistome_epg IS NULL OR amphistome_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(fasciola_epg IS NULL OR fasciola_epg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            f"(opg IS NULL OR opg BETWEEN 0 AND {FEC_MAX_EPG}) AND "
            "((amphistome_epg IS NULL AND fasciola_epg IS NULL) OR sedimentation_done)",
            name="ck_animal_test_results_egg_counts",
        ),
        sa.CheckConstraint(
            "(test = 'PREGNANCY_SCAN' AND result <> 'NOT_SURE' AND scan_route IN "
            f"({_in(SCAN_ROUTES)})) OR (test = 'PREGNANCY_SCAN' AND result = 'NOT_SURE' "
            f"AND (scan_route IS NULL OR scan_route IN ({_in(SCAN_ROUTES)}))) OR "
            "(test <> 'PREGNANCY_SCAN' AND scan_route IS NULL)",
            name="ck_animal_test_results_scan_route",
        ),
        sa.CheckConstraint(
            f"(result = 'PREGNANT' AND gestation_day BETWEEN 1 AND {SCAN_MAX_GESTATION_DAY} "
            f"AND (kid_count IS NULL OR kid_count BETWEEN 1 AND {SCAN_MAX_KIDS})) OR "
            "(result <> 'PREGNANT' AND gestation_day IS NULL AND kid_count IS NULL)",
            name="ck_animal_test_results_scan_fields",
        ),
        sa.CheckConstraint(
            "lab_reference IS NULL OR btrim(lab_reference) <> ''",
            name="ck_animal_test_results_lab_reference",
        ),
        sa.CheckConstraint(
            "smear_organism IS NULL OR (test = 'BLOOD_SMEAR' AND result = 'POSITIVE' AND "
            f"smear_organism IN ({_in(SMEAR_ORGANISMS)}))",
            name="ck_animal_test_results_smear_organism",
        ),
        sa.CheckConstraint(VOID_STATE, name="ck_animal_test_results_void_state"),
    )
    op.create_index(
        "uq_animal_test_results_live",
        "animal_test_results",
        ["farm_id", "sample_id", "test"],
        unique=True,
        postgresql_where=sa.text("voided_at IS NULL"),
    )

    op.create_table(
        "quarantine_inspections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("purchase_batch_id", sa.Integer(), nullable=False),
        sa.Column(
            "task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("inspected_on", sa.Date(), nullable=False),
        sa.Column("footbath_done", sa.Boolean(), nullable=True),
        sa.Column("sexes_apart", sa.Boolean(), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("recorded_by_id", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False, server_default=_UTC_NOW),
        *_void_columns(),
        *_user_keys("recorded_by_id", "voided_by_id"),
        sa.UniqueConstraint("farm_id", "id", name="uq_quarantine_inspections_farm_id_id"),
        sa.ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_quarantine_inspections_batch",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_quarantine_inspections_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(
            f"kind IN ({_in(INSPECTION_KINDS)})", name="ck_quarantine_inspections_kind"
        ),
        sa.CheckConstraint(
            "kind = 'ARRIVAL' OR footbath_done IS NULL",
            name="ck_quarantine_inspections_footbath",
        ),
        sa.CheckConstraint(VOID_STATE, name="ck_quarantine_inspections_void_state"),
    )
    op.create_index(
        "uq_quarantine_inspections_live_arrival",
        "quarantine_inspections",
        ["farm_id", "purchase_batch_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'ARRIVAL' AND voided_at IS NULL"),
    )
    op.create_index(
        "ix_quarantine_inspections_farm_batch",
        "quarantine_inspections",
        ["farm_id", "purchase_batch_id", "kind"],
    )

    op.create_table(
        "quarantine_goat_checks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("inspection_id", sa.Integer(), nullable=False),
        sa.Column("animal_id", sa.Integer(), nullable=False),
        sa.Column("temperature_c", sa.Numeric(3, 1), nullable=True),
        sa.Column("recheck_temperature_c", sa.Numeric(3, 1), nullable=True),
        sa.Column("famacha", sa.SmallInteger(), nullable=True),
        sa.Column("bcs", sa.Numeric(2, 1), nullable=True),
        sa.Column("weight_kg", sa.Numeric(8, 2), nullable=True),
        sa.Column(
            "weight_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("age_months", sa.Numeric(5, 1), nullable=True),
        sa.Column("estimated_dob_before", sa.Date(), nullable=True),
        sa.Column("estimated_dob_after", sa.Date(), nullable=True),
        sa.Column("own_age_recorded_before", sa.Date(), nullable=True),
        sa.Column("nursing_count", sa.SmallInteger(), nullable=True),
        sa.Column(
            "visibly_late_pregnant", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column(
            "hold_signs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("note", sa.String(500), nullable=True),
        sa.UniqueConstraint("farm_id", "id", name="uq_quarantine_goat_checks_farm_id_id"),
        sa.UniqueConstraint(
            "farm_id", "inspection_id", "animal_id", name="uq_quarantine_goat_checks_goat"
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "inspection_id"],
            ["quarantine_inspections.farm_id", "quarantine_inspections.id"],
            name="fk_quarantine_goat_checks_inspection",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_quarantine_goat_checks_animal",
        ),
        sa.CheckConstraint(
            "(temperature_c IS NULL OR (temperature_c >= 30.0 AND temperature_c <= 45.0)) AND "
            "(recheck_temperature_c IS NULL OR (recheck_temperature_c >= 30.0 AND "
            "recheck_temperature_c <= 45.0))",
            name="ck_quarantine_goat_checks_temperature",
        ),
        sa.CheckConstraint(
            "famacha IS NULL OR famacha BETWEEN 1 AND 5", name="ck_quarantine_goat_checks_famacha"
        ),
        sa.CheckConstraint(
            "weight_kg IS NULL OR (weight_kg > 0 AND weight_kg <= 1000)",
            name="ck_quarantine_goat_checks_weight",
        ),
        sa.CheckConstraint(
            "bcs IS NULL OR (bcs >= 1.0 AND bcs <= 5.0)", name="ck_quarantine_goat_checks_bcs"
        ),
        sa.CheckConstraint(
            "nursing_count IS NULL OR nursing_count BETWEEN 0 AND 5",
            name="ck_quarantine_goat_checks_nursing",
        ),
        sa.CheckConstraint(
            "age_months IS NULL OR (age_months > 0 AND age_months <= 240)",
            name="ck_quarantine_goat_checks_age",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(hold_signs) = 'array' AND "
            f"hold_signs <@ '{_json_array(HOLD_SIGNS)}'::jsonb",
            name="ck_quarantine_goat_checks_hold_signs",
        ),
    )
    op.create_index(
        "ix_quarantine_goat_checks_farm_animal", "quarantine_goat_checks", ["farm_id", "animal_id"]
    )

    op.create_table(
        "quarantine_findings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("animal_id", sa.Integer(), nullable=False),
        sa.Column("purchase_batch_id", sa.Integer(), nullable=True),
        sa.Column("inspection_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("found_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("recorded_by_id", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(), nullable=False, server_default=_UTC_NOW),
        sa.Column("cleared_on", sa.Date(), nullable=True),
        sa.Column("cleared_by_id", sa.Integer(), nullable=True),
        sa.Column("clearance_kind", sa.String(12), nullable=True),
        sa.Column("clearance_reference", sa.String(255), nullable=True),
        sa.Column("vet_name", sa.String(120), nullable=True),
        *_void_columns(),
        *_user_keys("recorded_by_id", "cleared_by_id", "voided_by_id"),
        sa.UniqueConstraint("farm_id", "id", name="uq_quarantine_findings_farm_id_id"),
        sa.ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_quarantine_findings_animal",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_quarantine_findings_batch",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "inspection_id"],
            ["quarantine_inspections.farm_id", "quarantine_inspections.id"],
            name="fk_quarantine_findings_inspection",
        ),
        sa.CheckConstraint(f"kind IN ({_in(FINDING_KINDS)})", name="ck_quarantine_findings_kind"),
        sa.CheckConstraint(
            "(cleared_on IS NULL AND cleared_by_id IS NULL AND clearance_kind IS NULL AND "
            "clearance_reference IS NULL AND vet_name IS NULL) OR "
            f"(cleared_on IS NOT NULL AND clearance_kind IN ({_in(CLEARANCE_KINDS)}) AND "
            "clearance_reference IS NOT NULL AND btrim(clearance_reference) <> '' AND "
            "vet_name IS NOT NULL AND btrim(vet_name) <> '' AND cleared_on >= found_on)",
            name="ck_quarantine_findings_clearance",
        ),
        sa.CheckConstraint(VOID_STATE, name="ck_quarantine_findings_void_state"),
    )
    op.create_index(
        "ix_quarantine_findings_farm_animal", "quarantine_findings", ["farm_id", "animal_id"]
    )
    op.create_index(
        "ix_quarantine_findings_farm_batch", "quarantine_findings", ["farm_id", "purchase_batch_id"]
    )

    op.create_table(
        "animal_breeding_bars",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("animal_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(24), nullable=False),
        sa.Column("slaughter_only", sa.Boolean(), nullable=False),
        sa.Column("placed_on", sa.Date(), nullable=False),
        sa.Column("source_result_id", sa.Integer(), nullable=True),
        sa.Column("source_animal_id", sa.Integer(), nullable=True),
        sa.Column("placed_by_id", sa.Integer(), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("recorded_at", sa.DateTime(), nullable=False, server_default=_UTC_NOW),
        *_void_columns(),
        *_user_keys("placed_by_id", "voided_by_id"),
        sa.UniqueConstraint("farm_id", "id", name="uq_animal_breeding_bars_farm_id_id"),
        sa.ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_animal_breeding_bars_animal",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "source_result_id"],
            ["animal_test_results.farm_id", "animal_test_results.id"],
            name="fk_animal_breeding_bars_result",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "source_animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_animal_breeding_bars_source_animal",
        ),
        sa.CheckConstraint(
            f"reason IN ({_in(BAR_REASONS)})", name="ck_animal_breeding_bars_reason"
        ),
        sa.CheckConstraint(
            f"slaughter_only = (reason IN ({_in(SLAUGHTER_ONLY_BARS)}))",
            name="ck_animal_breeding_bars_slaughter_only",
        ),
        sa.CheckConstraint(VOID_STATE, name="ck_animal_breeding_bars_void_state"),
    )
    op.create_index(
        "uq_animal_breeding_bars_live",
        "animal_breeding_bars",
        ["farm_id", "animal_id", "reason"],
        unique=True,
        postgresql_where=sa.text("voided_at IS NULL"),
    )

    op.create_table(
        "brucellosis_investigations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("farm_id", sa.Integer(), sa.ForeignKey("farms.id"), nullable=False),
        sa.Column("animal_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("purchase_batch_id", sa.Integer(), nullable=True),
        sa.Column("started_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("closed_on", sa.Date(), nullable=True),
        sa.Column("source_result_id", sa.Integer(), nullable=True),
        sa.Column("source_finding_id", sa.Integer(), nullable=True),
        sa.Column("closed_by_result_id", sa.Integer(), nullable=True),
        sa.Column("started_by_id", sa.Integer(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(), nullable=False, server_default=_UTC_NOW),
        *_void_columns(),
        *_user_keys("started_by_id", "voided_by_id"),
        sa.UniqueConstraint("farm_id", "id", name="uq_brucellosis_investigations_farm_id_id"),
        sa.ForeignKeyConstraint(
            ["farm_id", "animal_id"],
            ["animals.farm_id", "animals.id"],
            name="fk_brucellosis_investigations_animal",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_brucellosis_investigations_batch",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "source_result_id"],
            ["animal_test_results.farm_id", "animal_test_results.id"],
            name="fk_brucellosis_investigations_result",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "source_finding_id"],
            ["quarantine_findings.farm_id", "quarantine_findings.id"],
            name="fk_brucellosis_investigations_finding",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "closed_by_result_id"],
            ["animal_test_results.farm_id", "animal_test_results.id"],
            name="fk_brucellosis_investigations_closing_result",
        ),
        sa.CheckConstraint(
            f"kind IN ({_in(INVESTIGATION_KINDS)})", name="ck_brucellosis_investigations_kind"
        ),
        sa.CheckConstraint(
            f"status IN ({_in(INVESTIGATION_STATUSES)}) AND "
            "((status = 'OPEN') = (closed_on IS NULL)) AND "
            "(closed_on IS NULL OR closed_on >= started_on)",
            name="ck_brucellosis_investigations_status",
        ),
        sa.CheckConstraint(VOID_STATE, name="ck_brucellosis_investigations_void_state"),
    )
    op.create_index(
        "uq_brucellosis_investigations_open",
        "brucellosis_investigations",
        ["farm_id", "animal_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OPEN' AND voided_at IS NULL"),
    )
    op.create_index(
        "ix_brucellosis_investigations_farm_batch",
        "brucellosis_investigations",
        ["farm_id", "purchase_batch_id"],
    )

    op.execute(_APPEND_ONLY)
    for table, updates, actors in _TABLES:
        arguments = ", ".join(_literal(spec) for spec in updates)
        op.execute(
            f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {_FUNCTION}({arguments})"
        )
        if actors:
            named = ", ".join(_literal(column) for column in actors)
            watched = ", ".join(("farm_id", *actors))
            op.execute(
                f"CREATE TRIGGER trg_{table}_farm_actor_insert BEFORE INSERT ON {table} "
                f"FOR EACH ROW EXECUTE FUNCTION enforce_farm_actor_attribution({named})"
            )
            op.execute(
                f"CREATE TRIGGER trg_{table}_farm_actor_update BEFORE UPDATE OF {watched} "
                f"ON {table} FOR EACH ROW EXECUTE FUNCTION "
                f"enforce_farm_actor_attribution({named})"
            )
    # Repair 1 (IR10): every member of a pool is an animal of the sample's
    # farm and batch (a JSONB id list has no foreign key of its own).
    op.execute(_POOL_MEMBERS)
    op.execute(
        f"CREATE TRIGGER {_POOL_TRIGGER} BEFORE INSERT ON animal_test_samples "
        f"FOR EACH ROW EXECUTE FUNCTION {_POOL_FUNCTION}()"
    )
    # Repair 1 (IR11): an arrival check's weight record names its goat-check
    # row (the check's void removes it), and a weight 3x off her reference is
    # kept only with the re-weigh confirmation.
    op.add_column(
        "weight_records", sa.Column("quarantine_goat_check_id", sa.Integer(), nullable=True)
    )
    op.add_column(
        "weight_records",
        sa.Column(
            "weight_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.create_foreign_key(
        _WEIGHT_CHECK_KEY,
        "weight_records",
        "quarantine_goat_checks",
        ["farm_id", "quarantine_goat_check_id"],
        ["farm_id", "id"],
    )
    op.create_index(_WEIGHT_CHECK_INDEX, "weight_records", ["farm_id", "quarantine_goat_check_id"])
    _pregnancy_and_drench_columns()


def _pregnancy_and_drench_columns() -> None:
    """Repair 5: whose word a pregnancy rests on, an estimate closed as never
    assessed, and what a drench withheld."""
    op.add_column("breeding_records", sa.Column("confirmed_by", sa.String(12), nullable=True))
    op.create_check_constraint(
        "ck_breeding_records_confirmed_by",
        "breeding_records",
        f"confirmed_by IS NULL OR confirmed_by IN ({_in(CONFIRMED_BY)})",
    )
    _swap_estimated_check(ESTIMATED_AFTER)
    op.add_column(
        "health_events",
        sa.Column("withheld_classes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        "ck_health_events_withheld_classes",
        "health_events",
        "withheld_classes IS NULL OR (jsonb_typeof(withheld_classes) = 'array' AND "
        f"withheld_classes <@ '{_json_array(DRENCH_CLASSES)}'::jsonb)",
    )
    op.add_column("health_events", sa.Column("void_asks_again", sa.Boolean(), nullable=True))
    op.create_check_constraint(
        "ck_health_events_void_asks_again",
        "health_events",
        "void_asks_again IS NULL OR voided_at IS NOT NULL",
    )


def _swap_estimated_check(rule: str) -> None:
    op.drop_constraint(ESTIMATED_CHECK, "breeding_records", type_="check")
    op.create_check_constraint(ESTIMATED_CHECK, "breeding_records", rule)


def _drop_pregnancy_and_drench_columns() -> None:
    op.drop_constraint("ck_health_events_void_asks_again", "health_events", type_="check")
    op.drop_column("health_events", "void_asks_again")
    op.drop_constraint("ck_health_events_withheld_classes", "health_events", type_="check")
    op.drop_column("health_events", "withheld_classes")
    closed = (
        "SELECT id FROM breeding_records WHERE service_date_estimated AND outcome = 'UNASSESSED'"
    )
    logger.warning(
        "%s: downgrade deletes %d estimated pregnancy record(s) closed as never assessed (the "
        "older release has no such close); their duties lose the link",
        LOG,
        _count(f"SELECT count(*) FROM ({closed}) AS closed"),
    )
    op.execute(f"UPDATE tasks SET breeding_record_id = NULL WHERE breeding_record_id IN ({closed})")
    op.execute(f"DELETE FROM breeding_records WHERE id IN ({closed})")
    _swap_estimated_check(ESTIMATED_BEFORE)
    op.drop_constraint("ck_breeding_records_confirmed_by", "breeding_records", type_="check")
    op.drop_column("breeding_records", "confirmed_by")


def downgrade() -> None:
    # The deferred tenant keys' checks of rows written in this transaction
    # run now: a table with pending trigger events cannot be dropped.
    op.execute(f"SET CONSTRAINTS {', '.join(_DEFERRED_TASK_KEYS)} IMMEDIATE")
    for table, _updates, _actors in _TABLES:
        rows = _count(f"SELECT count(*) FROM {table}")
        logger.warning(
            "%s: downgrade drops %d row(s) of %s: the older release keeps no quarantine "
            "test results, findings, breeding bars or brucellosis investigations",
            LOG,
            rows,
            table,
        )
    linked = _count(
        "SELECT count(*) FROM weight_records WHERE quarantine_goat_check_id IS NOT NULL"
    )
    logger.warning(
        "%s: downgrade keeps %d arrival-check weight record(s) without their check link",
        LOG,
        linked,
    )
    op.drop_index(_WEIGHT_CHECK_INDEX, table_name="weight_records")
    op.drop_constraint(_WEIGHT_CHECK_KEY, "weight_records", type_="foreignkey")
    op.drop_column("weight_records", "weight_confirmed")
    op.drop_column("weight_records", "quarantine_goat_check_id")
    op.execute(f"DROP TRIGGER {_POOL_TRIGGER} ON animal_test_samples")
    op.execute(f"DROP FUNCTION {_POOL_FUNCTION}()")
    for table, _updates, actors in reversed(_TABLES):
        if actors:
            op.execute(f"DROP TRIGGER trg_{table}_farm_actor_update ON {table}")
            op.execute(f"DROP TRIGGER trg_{table}_farm_actor_insert ON {table}")
        op.execute(f"DROP TRIGGER trg_{table}_append_only ON {table}")
    op.execute(f"DROP FUNCTION {_FUNCTION}()")
    op.drop_index(
        "ix_brucellosis_investigations_farm_batch", table_name="brucellosis_investigations"
    )
    op.drop_index("uq_brucellosis_investigations_open", table_name="brucellosis_investigations")
    op.drop_table("brucellosis_investigations")
    op.drop_index("uq_animal_breeding_bars_live", table_name="animal_breeding_bars")
    op.drop_table("animal_breeding_bars")
    op.drop_index("ix_quarantine_findings_farm_batch", table_name="quarantine_findings")
    op.drop_index("ix_quarantine_findings_farm_animal", table_name="quarantine_findings")
    op.drop_table("quarantine_findings")
    op.drop_index("ix_quarantine_goat_checks_farm_animal", table_name="quarantine_goat_checks")
    op.drop_table("quarantine_goat_checks")
    op.drop_index("ix_quarantine_inspections_farm_batch", table_name="quarantine_inspections")
    op.drop_index("uq_quarantine_inspections_live_arrival", table_name="quarantine_inspections")
    op.drop_table("quarantine_inspections")
    op.drop_index("uq_animal_test_results_live", table_name="animal_test_results")
    op.drop_table("animal_test_results")
    op.drop_index("ix_animal_test_samples_farm_task", table_name="animal_test_samples")
    op.drop_index("ix_animal_test_samples_farm_batch", table_name="animal_test_samples")
    op.drop_index("ix_animal_test_samples_farm_animal_day", table_name="animal_test_samples")
    op.drop_table("animal_test_samples")
    _drop_pregnancy_and_drench_columns()
    for code in MORTALITY_NEW:
        deaths = _count(
            f"SELECT count(*) FROM animals WHERE mortality_cause_code = {_literal(code)}"
        )
        logger.warning(
            "%s: downgrade records %d %s death(s) as OTHER, keeping the words in "
            "mortality_cause where it was empty",
            LOG,
            deaths,
            code,
        )
        op.execute(
            "UPDATE animals SET mortality_cause_code = 'OTHER', mortality_cause = "
            f"COALESCE(NULLIF(btrim(mortality_cause), ''), {_literal(MORTALITY_WORDS[code])}) "
            f"WHERE mortality_cause_code = {_literal(code)}"
        )
    _swap_mortality_check(MORTALITY_BEFORE)
    flocks = _count("SELECT count(*) FROM animals WHERE source_flock IS NOT NULL")
    logger.warning(
        "%s: downgrade drops the source flock of %d animal(s) (their batch's supplier stays)",
        LOG,
        flocks,
    )
    op.drop_column("animals", "source_flock")
