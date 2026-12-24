"""antibiotic stewardship, India's animal-use bans, dose basis and tick checks

Revision ID: a1c3e5f7b9d2
Revises: c7e9a1b3d5f0
Create Date: 2026-12-23 00:00:00.000000+00:00

medicine-fu-01 (principles audit of 22 December 2026: pa-22 parts 1-4 and
pa-27 parts 2 and 8; owner decisions OD-7 and OD-16). Sources: EMA AMEG
categorisation of antibiotics for animals (2019); Batey et al. 2024, Aust Vet J
(antimicrobial prescribing guidelines for sheep); Regulation (EU) 2019/6 art.
105-108; WOAH Terrestrial Code ch. 6.10; DAHD Standard Veterinary Treatment
Guidelines 2025 (Annexure 7; acaricide rotation; tick fever drugs); Gazette of
India S.O. 4338(E) of 23 September 2025 and S.O. 3448(E) of 2023; WAAVP 2022
ectoparasite guideline A.3.3.1; the product labels named in
app/models/medicine_reference.GOAT_WITHDRAWAL_FLOOR_DAYS.

Upgrade, in the release's transaction (ops-01):

1. The reference's new codes: 24 recordable substances (more antibiotics, the
   beta-lactamase inhibitors, fenvalerate, permethrin, fipronil and the tick
   fever medicines) and 15 refused ones (India's animal-use bans). Each CHECK
   that lists the vocabulary is replaced NOT VALID, then validated:
   ck_health_events_substances, ck_medicine_product_substances_substance,
   ck_health_events_prohibited_hold and (four new caution kinds)
   ck_health_events_medicine_cautions. Validation cannot fail: each list only
   widens.
2. health_events gains prescription_ref, reserve_justification_kind,
   reserve_justification and prescription_state.
3. Guarded data step: a row that gave an antibiotic, NSAID, tick fever
   medicine or refused drug and has no prescription state yet is marked
   SELLER when dated before its animal's purchase date, MISSING otherwise (no
   prescription was recorded before this release). The counts are logged.
   The farm holds no such rows (greenfield); the step exists so the CHECKs
   validate on any database.
4. The prescription CHECKs: the state is present exactly when the substances
   need paperwork; PRESCRIBED needs the vet's name and the prescription's
   reference; facts only on paperwork rows; a reserve (AMEG B) antibiotic's
   justification only on its rows, required when prescribed; a category A
   combination prescribed only on a culture result.
5. health_event_products gains the dose basis (weight and its date, band,
   mg per kg, mg, ml, dilute) with ck_health_event_products_dose.
6. tick_checks, tick_check_goats and tick_check_audit, with their tenant
   foreign keys (the task key: a single-column ON DELETE SET NULL key, as the
   terminal-duty purge deletes duties, plus the tenant key, checked at
   commit), CHECKs, indexes, the actor-attribution triggers
   (enforce_farm_actor_attribution) and the audit's append-only trigger.

The runtime grants of the three new tables come from ops-01's manifest
(app.db_privileges), applied by alembic/env.py in this transaction.

Downgrade (each lossy step logged with its count): drops the triggers, the
three tables, the dose columns, the prescription CHECKs and columns; removes
the four new caution kinds from records; deletes product ingredient rows of
the new codes; strips the new codes from records' substances; restores the
narrower CHECKs. A record of a newly refused drug already given keeps its
PROHIBITED_GIVEN mark and its 730-day hold, which every older constraint
admits, so the older release still holds the goat. withdrawal_until is never
touched.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a1c3e5f7b9d2"
down_revision: str | Sequence[str] | None = "c7e9a1b3d5f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "medicine-fu-01"

# Frozen literals: a migration never imports application constants
# (tests/test_medicine_fu_01_migration.py ties them to the reference).
RECORDABLE_BEFORE = (
    "fenbendazole",
    "albendazole",
    "triclabendazole",
    "levamisole",
    "tetramisole",
    "ivermectin",
    "moxidectin",
    "doramectin",
    "eprinomectin",
    "abamectin",
    "closantel",
    "rafoxanide",
    "oxyclozanide",
    "niclosamide",
    "toltrazuril",
    "amprolium",
    "cypermethrin",
    "deltamethrin",
    "flumethrin",
    "amitraz",
    "chlorpyrifos",
    "coumaphos",
    "diazinon",
    "dichlorvos",
    "malathion",
    "phoxim",
    "trichlorfon",
    "fenthion",
    "propetamphos",
    "ethion",
    "oxytetracycline",
    "tylosin",
    "enrofloxacin",
    "ceftiofur",
    "penicillin",
    "meloxicam",
    "flunixin",
)
PROHIBITED_BEFORE = (
    "nitrofuran",
    "nitroimidazole",
    "glycopeptide",
    "chloramphenicol",
    "colistin",
    "streptomycin",
    "dihydrostreptomycin",
    "sulphamethoxazole",
    "carbadox",
)
ALL_BEFORE = (*RECORDABLE_BEFORE, *PROHIBITED_BEFORE)
RECORDABLE_AFTER = (
    "fenbendazole",
    "albendazole",
    "triclabendazole",
    "levamisole",
    "tetramisole",
    "ivermectin",
    "moxidectin",
    "doramectin",
    "eprinomectin",
    "abamectin",
    "closantel",
    "rafoxanide",
    "oxyclozanide",
    "niclosamide",
    "toltrazuril",
    "amprolium",
    "cypermethrin",
    "deltamethrin",
    "flumethrin",
    "fenvalerate",
    "permethrin",
    "amitraz",
    "fipronil",
    "chlorpyrifos",
    "coumaphos",
    "diazinon",
    "dichlorvos",
    "malathion",
    "phoxim",
    "trichlorfon",
    "fenthion",
    "propetamphos",
    "ethion",
    "oxytetracycline",
    "tylosin",
    "enrofloxacin",
    "ceftiofur",
    "penicillin",
    "amoxicillin",
    "ampicillin",
    "cloxacillin",
    "doxycycline",
    "chlortetracycline",
    "tetracycline",
    "florfenicol",
    "lincomycin",
    "tilmicosin",
    "tulathromycin",
    "aminoglycoside",
    "sulphonamide",
    "quinolone",
    "cephalosporin",
    "cefalexin",
    "clavulanate",
    "sulbactam",
    "tazobactam",
    "meloxicam",
    "flunixin",
    "buparvaquone",
    "diminazene",
    "imidocarb",
)
INDIA_ANIMAL_USE_BANS = (
    "ureidopenicillin",
    "ceftaroline",
    "carbapenem",
    "monobactam",
    "lipopeptide",
    "oxazolidinone",
    "fidaxomicin",
    "plazomicin",
    "glycylcycline",
    "antiviral",
    "nitazoxanide",
    "diclofenac",
    "aceclofenac",
    "ketoprofen",
    "nimesulide",
)
PROHIBITED_AFTER = (*PROHIBITED_BEFORE, *INDIA_ANIMAL_USE_BANS)
ALL_AFTER = (*RECORDABLE_AFTER, *PROHIBITED_AFTER)
NEW_CODES = tuple(code for code in ALL_AFTER if code not in ALL_BEFORE)
NEW_PROHIBITED = tuple(code for code in PROHIBITED_AFTER if code not in PROHIBITED_BEFORE)
KINDS_BEFORE = (
    "SALICYLANILIDE_REPEAT",
    "CLOSANTEL_YEARLY_LIMIT",
    "ALBENDAZOLE_FEMALE",
    "LEVAMISOLE_LATE_PREGNANCY",
    "LEVAMISOLE_WITH_ORGANOPHOSPHATE",
    "ORGANOPHOSPHATE",
    "NON_PYRETHROID_ACARICIDE",
    "BAKRID_WITHDRAWAL",
    "DOUBLE_DOSE",
    "PROHIBITED_GIVEN",
)
NEW_KINDS = ("ACARICIDE_FAILED", "IMIDOCARB_SAME_DAY", "TICK_FEVER_PREGNANCY", "GOAT_FATAL")
KINDS_AFTER = (*KINDS_BEFORE[:-1], *NEW_KINDS, "PROHIBITED_GIVEN")
# The substances a record gives only on the vet's prescription: antibiotics,
# NSAIDs, tick fever medicines and the refused drugs.
PAPERWORK = (
    "oxytetracycline",
    "tylosin",
    "enrofloxacin",
    "ceftiofur",
    "penicillin",
    "amoxicillin",
    "ampicillin",
    "cloxacillin",
    "doxycycline",
    "chlortetracycline",
    "tetracycline",
    "florfenicol",
    "lincomycin",
    "tilmicosin",
    "tulathromycin",
    "aminoglycoside",
    "sulphonamide",
    "quinolone",
    "cephalosporin",
    "cefalexin",
    "meloxicam",
    "flunixin",
    "buparvaquone",
    "diminazene",
    "imidocarb",
    *PROHIBITED_AFTER,
)
# AMEG category B antibiotics.
RESERVE = ("enrofloxacin", "ceftiofur", "quinolone", "cephalosporin")
CEPHALOSPORINS_3RD_4TH = ("ceftiofur", "cephalosporin")
INHIBITORS = ("clavulanate", "sulbactam", "tazobactam")
PRESCRIPTION_STATES = ("PRESCRIBED", "MISSING", "SELLER")
JUSTIFICATION_KINDS = ("CULTURE", "VET_REASON")
ACARICIDES = (
    "cypermethrin",
    "deltamethrin",
    "flumethrin",
    "fenvalerate",
    "permethrin",
    "chlorpyrifos",
    "coumaphos",
    "diazinon",
    "dichlorvos",
    "malathion",
    "phoxim",
    "trichlorfon",
    "fenthion",
    "propetamphos",
    "ethion",
    "amitraz",
    "fipronil",
)
ACARICIDE_CLASSES = ("PYRETHROID", "FORMAMIDINE", "ORGANOPHOSPHATE", "PHENYLPYRAZOLE")
TICK_CHECK_ANSWERS = ("COUNTED", "NOT_COUNTED", "NO_TICKS", "TEST_DIP")
RECHECKED_ANSWERS = ("COUNTED", "NOT_COUNTED")
TICK_RESULTS = ("WORKED", "FAILED", "UNCLEAR")
TICK_UNCLEAR_REASONS = (
    "RETREATED",
    "GOAT_NOT_COUNTED",
    "NONE_LEFT",
    "NO_BEFORE_COUNT",
    "FEW_TICKS",
    "APPLICATION",
)
BUCKETS = (
    "QUARANTINE",
    "FOUNDATION",
    "BREEDING",
    "PREGNANCY_EARLY",
    "PREGNANCY_LATE",
    "DELIVERY",
    "RECOVERY",
    "RESTING",
    "MALE_KIDS",
    "FEMALE_KIDS",
)
MAX_WITHDRAWAL_DAYS = 730
TICK_CHECK_GOATS = 5
TICK_COUNT_MAX = 999
AUDIT_ACTIONS = ("VOID_RECHECK",)

_UTC_NOW = sa.text("timezone('UTC', now())")
_AUDIT_FUNCTION = "tick_check_audit_immutable"
_AUDIT_TRIGGER = "trg_tick_check_audit_immutable"
_ACTOR_TRIGGERS = (
    ("tick_checks", ("created_by_id", "rechecked_by_id"), True),
    ("tick_check_audit", ("actor_id",), False),
)
_PRESCRIPTION_COLUMNS = (
    "prescription_ref",
    "reserve_justification_kind",
    "reserve_justification",
    "prescription_state",
)
_PRESCRIPTION_CHECKS = (
    "ck_health_events_prescription_ref",
    "ck_health_events_reserve_justification_pair",
    "ck_health_events_prescription_state",
    "ck_health_events_prescription_needed",
    "ck_health_events_prescribed",
    "ck_health_events_prescription_facts_scope",
    "ck_health_events_justification_scope",
    "ck_health_events_reserve_justified",
    "ck_health_events_category_a_culture",
)
_DOSE_COLUMNS = (
    "dose_weight_kg",
    "dose_weight_on",
    "dose_band_kg",
    "dose_mg_per_kg",
    "dose_mg",
    "dose_ml",
    "dose_dilute",
)


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _json_array(values: Sequence[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


def _any_of(values: Sequence[str]) -> str:
    return f"substances ?| ARRAY[{_in(values)}]"


def _substances_check(codes: Sequence[str]) -> str:
    return f"jsonb_typeof(substances) = 'array' AND substances <@ '{_json_array(codes)}'::jsonb"


def _recordable_check(codes: Sequence[str]) -> str:
    return f"substance IN ({_in(codes)})"


def _prohibited_check(codes: Sequence[str]) -> str:
    return f"NOT ({_any_of(codes)}) OR withdrawal_until = date + {MAX_WITHDRAWAL_DAYS}"


def _kinds_check(kinds: Sequence[str]) -> str:
    return (
        "jsonb_typeof(medicine_cautions) = 'array' AND "
        f"medicine_cautions <@ '{_json_array(kinds)}'::jsonb"
    )


def _swap(name: str, table: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition, postgresql_not_valid=True)
    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def _swap_vocabularies(
    *,
    all_codes: Sequence[str],
    recordable: Sequence[str],
    prohibited: Sequence[str],
    kinds: Sequence[str],
) -> None:
    _swap("ck_health_events_substances", "health_events", _substances_check(all_codes))
    _swap(
        "ck_medicine_product_substances_substance",
        "medicine_product_substances",
        _recordable_check(recordable),
    )
    _swap("ck_health_events_prohibited_hold", "health_events", _prohibited_check(prohibited))
    _swap("ck_health_events_medicine_cautions", "health_events", _kinds_check(kinds))


def _count(sql: str) -> int:
    if op.get_context().as_sql:
        return 0
    return int(op.get_bind().execute(sa.text(sql)).scalar_one())


def upgrade() -> None:
    _swap_vocabularies(
        all_codes=ALL_AFTER,
        recordable=RECORDABLE_AFTER,
        prohibited=PROHIBITED_AFTER,
        kinds=KINDS_AFTER,
    )

    op.add_column("health_events", sa.Column("prescription_ref", sa.String(120), nullable=True))
    op.add_column(
        "health_events", sa.Column("reserve_justification_kind", sa.String(12), nullable=True)
    )
    op.add_column(
        "health_events", sa.Column("reserve_justification", sa.String(255), nullable=True)
    )
    op.add_column("health_events", sa.Column("prescription_state", sa.String(12), nullable=True))

    # Guarded: only rows that need a state and have none. The seller's split
    # reads animals only when such a row exists (an empty table, as on a new
    # farm, reads nothing else: tests/test_ops_01_independent.py makes another
    # login own animals and expects the grants, not this step, to refuse);
    # an offline (--sql) script always carries the UPDATE.
    needing = f"prescription_state IS NULL AND {_any_of(PAPERWORK)}"
    seller = (
        "EXISTS (SELECT 1 FROM animals WHERE animals.id = health_events.animal_id "
        "AND animals.purchase_date IS NOT NULL AND animals.purchase_date > health_events.date)"
    )
    total = _count(f"SELECT count(*) FROM health_events WHERE {needing}")
    if total or op.get_context().as_sql:
        sellers = _count(f"SELECT count(*) FROM health_events WHERE {needing} AND {seller}")
        logger.info(
            "%s: %d record(s) of a seller's dose marked SELLER, %d other record(s) giving an "
            "antibiotic, NSAID, tick fever medicine or refused drug marked MISSING (no "
            "prescription was recorded before this release)",
            LOG,
            sellers,
            total - sellers,
        )
        op.execute(
            f"UPDATE health_events SET prescription_state = "
            f"CASE WHEN {seller} THEN 'SELLER' ELSE 'MISSING' END WHERE {needing}"
        )
    else:
        logger.info("%s: no record needed a prescription state", LOG)

    op.create_check_constraint(
        "ck_health_events_prescription_ref",
        "health_events",
        "prescription_ref IS NULL OR btrim(prescription_ref) <> ''",
    )
    op.create_check_constraint(
        "ck_health_events_reserve_justification_pair",
        "health_events",
        "(reserve_justification_kind IS NULL) = (reserve_justification IS NULL) AND "
        "(reserve_justification_kind IS NULL OR "
        f"reserve_justification_kind IN ({_in(JUSTIFICATION_KINDS)})) AND "
        "(reserve_justification IS NULL OR btrim(reserve_justification) <> '')",
    )
    op.create_check_constraint(
        "ck_health_events_prescription_state",
        "health_events",
        f"prescription_state IS NULL OR prescription_state IN ({_in(PRESCRIPTION_STATES)})",
    )
    op.create_check_constraint(
        "ck_health_events_prescription_needed",
        "health_events",
        f"(prescription_state IS NOT NULL) = ({_any_of(PAPERWORK)})",
    )
    op.create_check_constraint(
        "ck_health_events_prescribed",
        "health_events",
        "prescription_state IS DISTINCT FROM 'PRESCRIBED' OR "
        "(vet_name IS NOT NULL AND btrim(vet_name) <> '' AND prescription_ref IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_health_events_prescription_facts_scope",
        "health_events",
        "prescription_state IS NOT NULL OR "
        "(prescription_ref IS NULL AND reserve_justification_kind IS NULL)",
    )
    op.create_check_constraint(
        "ck_health_events_justification_scope",
        "health_events",
        f"reserve_justification_kind IS NULL OR {_any_of(RESERVE)}",
    )
    op.create_check_constraint(
        "ck_health_events_reserve_justified",
        "health_events",
        "prescription_state IS DISTINCT FROM 'PRESCRIBED' OR "
        f"NOT ({_any_of(RESERVE)}) OR reserve_justification_kind IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_health_events_category_a_culture",
        "health_events",
        "prescription_state IS DISTINCT FROM 'PRESCRIBED' OR "
        f"NOT ({_any_of(CEPHALOSPORINS_3RD_4TH)} AND {_any_of(INHIBITORS)}) OR "
        "reserve_justification_kind = 'CULTURE'",
    )

    op.add_column(
        "health_event_products", sa.Column("dose_weight_kg", sa.Numeric(6, 2), nullable=True)
    )
    op.add_column("health_event_products", sa.Column("dose_weight_on", sa.Date(), nullable=True))
    op.add_column(
        "health_event_products", sa.Column("dose_band_kg", sa.Numeric(6, 2), nullable=True)
    )
    op.add_column(
        "health_event_products", sa.Column("dose_mg_per_kg", sa.Numeric(8, 3), nullable=True)
    )
    op.add_column("health_event_products", sa.Column("dose_mg", sa.Numeric(10, 3), nullable=True))
    op.add_column("health_event_products", sa.Column("dose_ml", sa.Numeric(10, 1), nullable=True))
    op.add_column("health_event_products", sa.Column("dose_dilute", sa.Boolean(), nullable=True))
    op.create_check_constraint(
        "ck_health_event_products_dose",
        "health_event_products",
        "(dose_weight_kg IS NULL) = (dose_weight_on IS NULL) AND "
        "(dose_weight_kg IS NULL) = (dose_mg_per_kg IS NULL) AND "
        "(dose_weight_kg IS NULL) = (dose_mg IS NULL) AND "
        "(dose_weight_kg IS NULL) = (dose_dilute IS NULL) AND "
        "(dose_band_kg IS NULL OR dose_mg IS NOT NULL) AND "
        "(dose_ml IS NULL OR dose_mg IS NOT NULL) AND "
        "(dose_weight_kg IS NULL OR dose_weight_kg > 0) AND "
        "(dose_band_kg IS NULL OR dose_band_kg >= dose_weight_kg) AND "
        "(dose_mg_per_kg IS NULL OR dose_mg_per_kg > 0) AND "
        "(dose_mg IS NULL OR dose_mg > 0) AND "
        "(dose_ml IS NULL OR dose_ml > 0) AND "
        "(given OR dose_weight_kg IS NULL)",
    )

    op.create_table(
        "tick_checks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("entry_id", sa.Integer(), nullable=False),
        sa.Column("bucket", sa.String(30), nullable=True),
        sa.Column("purchase_batch_id", sa.Integer(), nullable=True),
        sa.Column("treated_on", sa.Date(), nullable=False),
        sa.Column("substances", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("classes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("answer", sa.String(12), nullable=False),
        sa.Column("recheck_from", sa.Date(), nullable=True),
        sa.Column("recheck_to", sa.Date(), nullable=True),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("result", sa.String(8), nullable=True),
        sa.Column("unclear_reason", sa.String(20), nullable=True),
        sa.Column("efficacy_percent", sa.Numeric(6, 1), nullable=True),
        sa.Column("counted_on", sa.Date(), nullable=True),
        sa.Column("application_ok", sa.Boolean(), nullable=True),
        sa.Column("rechecked_at", sa.DateTime(), nullable=True),
        sa.Column("rechecked_by_id", sa.Integer(), nullable=True),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
        sa.Column("void_reason", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("farm_id", "id", name="uq_tick_checks_farm_id_id"),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        # The single-column task key first: a purged duty nulls task_id, and
        # the tenant key below is checked at commit (after the SET NULL).
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["rechecked_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["farm_id", "entry_id"],
            ["health_events.farm_id", "health_events.id"],
            name="fk_tick_checks_farm_entry",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "purchase_batch_id"],
            ["purchase_batches.farm_id", "purchase_batches.id"],
            name="fk_tick_checks_farm_purchase_batch",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "task_id"],
            ["tasks.farm_id", "tasks.id"],
            name="fk_tick_checks_farm_task",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(
            "(bucket IS NULL) <> (purchase_batch_id IS NULL)", name="ck_tick_checks_scope"
        ),
        sa.CheckConstraint(
            f"bucket IS NULL OR bucket IN ({_in(BUCKETS)})", name="ck_tick_checks_bucket"
        ),
        sa.CheckConstraint(f"answer IN ({_in(TICK_CHECK_ANSWERS)})", name="ck_tick_checks_answer"),
        sa.CheckConstraint(
            "jsonb_typeof(substances) = 'array' AND jsonb_array_length(substances) > 0 AND "
            f"substances <@ '{_json_array(ACARICIDES)}'::jsonb",
            name="ck_tick_checks_substances",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(classes) = 'array' AND jsonb_array_length(classes) > 0 AND "
            f"classes <@ '{_json_array(ACARICIDE_CLASSES)}'::jsonb",
            name="ck_tick_checks_classes",
        ),
        sa.CheckConstraint(
            f"(answer IN ({_in(RECHECKED_ANSWERS)})) = "
            "(recheck_from IS NOT NULL AND recheck_to IS NOT NULL)",
            name="ck_tick_checks_recheck_window_present",
        ),
        sa.CheckConstraint(
            "recheck_from IS NULL OR (recheck_from > treated_on AND recheck_to >= recheck_from)",
            name="ck_tick_checks_recheck_window",
        ),
        sa.CheckConstraint(
            "(result IS NULL) = (counted_on IS NULL) AND (result IS NULL) = (rechecked_at IS NULL)",
            name="ck_tick_checks_result_stamp",
        ),
        sa.CheckConstraint(
            f"result IS NULL OR result IN ({_in(TICK_RESULTS)})", name="ck_tick_checks_result"
        ),
        sa.CheckConstraint(
            f"result IS NULL OR answer IN ({_in(RECHECKED_ANSWERS)})",
            name="ck_tick_checks_result_answer",
        ),
        sa.CheckConstraint(
            "result IS DISTINCT FROM 'FAILED' OR (answer = 'COUNTED' AND application_ok "
            "AND efficacy_percent IS NOT NULL)",
            name="ck_tick_checks_failed",
        ),
        sa.CheckConstraint(
            "counted_on IS NULL OR (counted_on >= recheck_from AND counted_on <= recheck_to)",
            name="ck_tick_checks_counted_on",
        ),
        sa.CheckConstraint(
            "(result IS NOT DISTINCT FROM 'UNCLEAR') = (unclear_reason IS NOT NULL)",
            name="ck_tick_checks_unclear_reason",
        ),
        sa.CheckConstraint(
            f"unclear_reason IS NULL OR unclear_reason IN ({_in(TICK_UNCLEAR_REASONS)})",
            name="ck_tick_checks_unclear_reason_value",
        ),
        sa.CheckConstraint(
            "efficacy_percent IS NULL OR "
            "(efficacy_percent >= -99999.9 AND efficacy_percent <= 100)",
            name="ck_tick_checks_efficacy",
        ),
        sa.CheckConstraint(
            "(voided_at IS NULL) = (void_reason IS NULL) AND "
            "(void_reason IS NULL OR btrim(void_reason) <> '')",
            name="ck_tick_checks_void_state",
        ),
    )
    # Brand-new, empty tables: plain in-transaction index builds take no time.
    op.create_index(
        "ix_tick_checks_farm_failed",
        "tick_checks",
        ["farm_id"],
        postgresql_where=sa.text("voided_at IS NULL AND result = 'FAILED'"),
    )
    op.create_index(
        "ix_tick_checks_farm_scope_treated",
        "tick_checks",
        ["farm_id", "bucket", "purchase_batch_id", "treated_on"],
    )
    op.create_index("ix_tick_checks_farm_entry", "tick_checks", ["farm_id", "entry_id"])
    op.create_index(
        "ix_tick_checks_farm_treated_id",
        "tick_checks",
        ["farm_id", sa.text("treated_on DESC"), sa.text("id DESC")],
    )

    op.create_table(
        "tick_check_goats",
        sa.Column("check_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("animal_id", sa.Integer(), nullable=False),
        sa.Column("health_event_id", sa.Integer(), nullable=False),
        sa.Column("ticks_before", sa.SmallInteger(), nullable=True),
        sa.Column("ticks_after", sa.SmallInteger(), nullable=True),
        sa.Column("departed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.PrimaryKeyConstraint("check_id", "position"),
        sa.UniqueConstraint("check_id", "animal_id", name="uq_tick_check_goats_animal"),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(
            ["farm_id", "check_id"],
            ["tick_checks.farm_id", "tick_checks.id"],
            name="fk_tick_check_goats_check",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "health_event_id", "animal_id"],
            ["health_events.farm_id", "health_events.id", "health_events.animal_id"],
            name="fk_tick_check_goats_event",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            f"position BETWEEN 1 AND {TICK_CHECK_GOATS}", name="ck_tick_check_goats_position"
        ),
        sa.CheckConstraint(
            f"ticks_before IS NULL OR ticks_before BETWEEN 1 AND {TICK_COUNT_MAX}",
            name="ck_tick_check_goats_before",
        ),
        sa.CheckConstraint(
            f"ticks_after IS NULL OR ticks_after BETWEEN 0 AND {TICK_COUNT_MAX}",
            name="ck_tick_check_goats_after",
        ),
        sa.CheckConstraint(
            "NOT (departed AND ticks_after IS NOT NULL)", name="ck_tick_check_goats_departed"
        ),
    )

    op.create_table(
        "tick_check_audit",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("check_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("old_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("acted_at", sa.DateTime(), server_default=_UTC_NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["farm_id", "check_id"],
            ["tick_checks.farm_id", "tick_checks.id"],
            name="fk_tick_check_audit_check",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(f"action IN ({_in(AUDIT_ACTIONS)})", name="ck_tick_check_audit_action"),
        sa.CheckConstraint(
            "jsonb_typeof(old_values) = 'object'", name="ck_tick_check_audit_old_values"
        ),
        sa.CheckConstraint("btrim(reason) <> ''", name="ck_tick_check_audit_reason"),
    )
    op.create_index(
        "ix_tick_check_audit_farm_check", "tick_check_audit", ["farm_id", "check_id", "id"]
    )

    op.execute(
        f"""
        CREATE FUNCTION {_AUDIT_FUNCTION}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- The history leaves only with the check it describes: a farm
            -- purge deletes the checks, and the cascading key then deletes
            -- these rows after their check is already gone.
            IF TG_OP = 'DELETE' AND NOT EXISTS (
                SELECT 1 FROM tick_checks
                WHERE farm_id = OLD.farm_id AND id = OLD.check_id
            ) THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'tick_check_audit is append-only'
                USING ERRCODE = '23514';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER {_AUDIT_TRIGGER} BEFORE UPDATE OR DELETE ON tick_check_audit "
        f"FOR EACH ROW EXECUTE FUNCTION {_AUDIT_FUNCTION}()"
    )
    for table, columns, on_update in _ACTOR_TRIGGERS:
        arguments = ", ".join(f"'{column}'" for column in columns)
        op.execute(
            f"CREATE TRIGGER trg_{table}_farm_actor_insert BEFORE INSERT ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION enforce_farm_actor_attribution({arguments})"
        )
        if on_update:
            watched = ", ".join(("farm_id", *columns))
            op.execute(
                f"CREATE TRIGGER trg_{table}_farm_actor_update BEFORE UPDATE OF {watched} "
                f"ON {table} FOR EACH ROW EXECUTE FUNCTION "
                f"enforce_farm_actor_attribution({arguments})"
            )


def downgrade() -> None:
    # The deferred tenant key's checks of rows written in this transaction
    # run now: a table with pending trigger events cannot be dropped.
    op.execute("SET CONSTRAINTS fk_tick_checks_farm_task IMMEDIATE")
    checks = _count("SELECT count(*) FROM tick_checks")
    audits = _count("SELECT count(*) FROM tick_check_audit")
    logger.warning(
        "%s: downgrade drops %d tick check(s) with their marked goats and %d voided "
        "recheck result(s): the older release keeps no tick counts (their recheck duties "
        "stay on the board as plain duties)",
        LOG,
        checks,
        audits,
    )
    for table, _columns, on_update in reversed(_ACTOR_TRIGGERS):
        if on_update:
            op.execute(f"DROP TRIGGER trg_{table}_farm_actor_update ON {table}")
        op.execute(f"DROP TRIGGER trg_{table}_farm_actor_insert ON {table}")
    op.execute(f"DROP TRIGGER {_AUDIT_TRIGGER} ON tick_check_audit")
    op.execute(f"DROP FUNCTION {_AUDIT_FUNCTION}()")
    op.drop_index("ix_tick_check_audit_farm_check", table_name="tick_check_audit")
    op.drop_table("tick_check_audit")
    op.drop_table("tick_check_goats")
    op.drop_index("ix_tick_checks_farm_treated_id", table_name="tick_checks")
    op.drop_index("ix_tick_checks_farm_entry", table_name="tick_checks")
    op.drop_index("ix_tick_checks_farm_scope_treated", table_name="tick_checks")
    op.drop_index("ix_tick_checks_farm_failed", table_name="tick_checks")
    op.drop_table("tick_checks")

    doses = _count("SELECT count(*) FROM health_event_products WHERE dose_weight_kg IS NOT NULL")
    logger.warning("%s: downgrade drops the dose basis of %d product link(s)", LOG, doses)
    op.drop_constraint("ck_health_event_products_dose", "health_event_products", type_="check")
    for column in reversed(_DOSE_COLUMNS):
        op.drop_column("health_event_products", column)

    prescribed = _count("SELECT count(*) FROM health_events WHERE prescription_state IS NOT NULL")
    logger.warning(
        "%s: downgrade drops the prescription state, reference and justification of %d record(s)",
        LOG,
        prescribed,
    )
    for name in reversed(_PRESCRIPTION_CHECKS):
        op.drop_constraint(name, "health_events", type_="check")
    for column in reversed(_PRESCRIPTION_COLUMNS):
        op.drop_column("health_events", column)

    marked = f"medicine_cautions ?| ARRAY[{_in(NEW_KINDS)}]"
    logger.warning(
        "%s: downgrade removes the marks %s from %d record(s)",
        LOG,
        ", ".join(NEW_KINDS),
        _count(f"SELECT count(*) FROM health_events WHERE {marked}"),
    )
    op.execute(
        "UPDATE health_events SET medicine_cautions = medicine_cautions "
        f"- ARRAY[{_in(NEW_KINDS)}]::text[] WHERE {marked}"
    )
    ingredients = f"substance IN ({_in(NEW_CODES)})"
    logger.warning(
        "%s: downgrade deletes %d product ingredient row(s) of the codes this release added "
        "(the products stay, their holds read by the older rules)",
        LOG,
        _count(f"SELECT count(*) FROM medicine_product_substances WHERE {ingredients}"),
    )
    op.execute(f"DELETE FROM medicine_product_substances WHERE {ingredients}")
    carrying = _any_of(NEW_CODES)
    logger.warning(
        "%s: downgrade strips the codes this release added from %d record(s) (their "
        "withdrawal dates stay, and a newly refused drug already given keeps its "
        "PROHIBITED_GIVEN mark and 730-day hold)",
        LOG,
        _count(f"SELECT count(*) FROM health_events WHERE {carrying}"),
    )
    op.execute(
        f"UPDATE health_events SET substances = substances - ARRAY[{_in(NEW_CODES)}]::text[] "
        f"WHERE {carrying}"
    )
    _swap_vocabularies(
        all_codes=ALL_BEFORE,
        recordable=RECORDABLE_BEFORE,
        prohibited=PROHIBITED_BEFORE,
        kinds=KINDS_BEFORE,
    )
