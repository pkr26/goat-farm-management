"""the farm's medicine register, server-filled meat withdrawals, refused drugs and cautions

Revision ID: d2f4a6c8e0b3
Revises: e5a7c9b1d3f6
Create Date: 2026-12-22 00:00:00.000000+00:00

medicine-register. The owner's research register of 18 December 2026
(CAL-BAKRID B-D, CAL-DEWORMING, LITTER-CHECKS, Q18, H07-VALUES,
CAL-ECTOPARASITE, Q14, CAL-FMD; docs/clinical-decisions-2026-12.md):

* a farm registers each medicine or vaccine it buys, from the label
  (``medicine_products``), with its ticked active ingredients and their
  strength (``medicine_product_substances``); a product is never edited, only
  archived;
* a health record links the 1-4 registered products of one handling
  (``health_event_products``), with ``given`` false for a goat left out of one
  of them;
* every health record stores the substances it gave, the hold the register's
  rule gave it and on what basis, a vet's authority for a shorter hold, a
  course's length, the toltrazuril manure heap's date, the cautions
  acknowledged for it, the day its doses were given when later than its date,
  and whether a treatment gave no medicine.

Upgrade:

1. medicine_products, with its name key (the trimmed, collapsed, lower-cased
   name, checked), kind, route, composition, label withdrawals (0-365 days,
   the longest at least the goat value), vaccine programmes (0-3, a vaccine's
   only), notes, creation and archive stamps; one active product per name per
   farm (a partial unique index).
2. medicine_product_substances (composite FK to the product), the substance
   one of the recordable codes, its strength 0 < mg/ml <= 1000.
3. health_event_products (composite FKs to the record and the product,
   RESTRICT), position 1-4 unique per record, ``given`` default true.
4. health_events gains substances (JSONB, default '[]'), withdrawal_rule_until,
   withdrawal_rule, withdrawal_authority, course_days, manure_heap_until,
   medicine_cautions (JSONB, default '[]'), dosed_on and no_medicine_given
   (default false), with their CHECKs: substances are reference codes; a
   refused substance is stored only with the 730-day hold; a hold shorter
   than the rule's needs an authority; the dose day is after the record's
   date and within 30 days of it; a no-medicine treatment stores no rule and
   no substances.

No backfill: the farm holds no records from before this release (the owner,
18 December 2026). A row written before it keeps '[]', NULL and false, which
every reader takes as "no medicine facts".

The runtime grants of the three new tables come from ops-01's manifest
(``app.db_privileges``), applied by alembic/env.py in this transaction.

Downgrade logs the counts it loses (products, links, rule-dated records,
records with acknowledged cautions, records with a dose day and records of a
banned drug already given), then drops the constraints, columns and tables in
reverse. ``withdrawal_until`` stays: every hold the release set still blocks a
sale or cull under the older release.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d2f4a6c8e0b3"
down_revision: str | Sequence[str] | None = "e5a7c9b1d3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "medicine-register"

# Frozen literals: a migration never imports application constants
# (tests/test_medicine_register_migration.py ties them to the reference).
RECORDABLE_SUBSTANCES = (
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
PROHIBITED_SUBSTANCES = (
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
ALL_SUBSTANCES = (*RECORDABLE_SUBSTANCES, *PROHIBITED_SUBSTANCES)
STORED_CAUTION_KINDS = (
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
WITHDRAWAL_RULES = (
    "LABEL",
    "TABLE",
    "OFF_LABEL",
    "DEFAULT",
    "UNREGISTERED",
    "UNNAMED",
    "PROHIBITED_GIVEN",
)
MEDICINE_KINDS = ("MEDICINE", "VACCINE")
ROUTES = ("SC", "IM", "IV", "ORAL", "TOPICAL", "INTRANASAL")
NO_MEDICINE_EVENT_TYPE = "TREATMENT"
MAX_WITHDRAWAL_DAYS = 730
MAX_LABEL_DAYS = 365
MAX_COURSE_DAYS = 30
DOSED_ON_MAX_LAG_DAYS = 30
MAX_PRODUCT_PROGRAMMES = 3
NAME_KEY_SQL = "lower(regexp_replace(btrim(name), '[[:space:]]+', ' ', 'g'))"
ACTOR_TRIGGER = "trg_medicine_products_farm_actor"


def _in_list(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _json_array(values: Sequence[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


# name -> CHECK text for the new health_events constraints, in upgrade order.
HEALTH_EVENT_CHECKS: tuple[tuple[str, str], ...] = (
    (
        "ck_health_events_substances",
        "jsonb_typeof(substances) = 'array' AND "
        f"substances <@ '{_json_array(ALL_SUBSTANCES)}'::jsonb",
    ),
    (
        "ck_health_events_prohibited_hold",
        f"NOT (substances ?| ARRAY[{_in_list(PROHIBITED_SUBSTANCES)}]) "
        f"OR withdrawal_until = date + {MAX_WITHDRAWAL_DAYS}",
    ),
    (
        "ck_health_events_withdrawal_rule",
        f"withdrawal_rule IS NULL OR withdrawal_rule IN ({_in_list(WITHDRAWAL_RULES)})",
    ),
    (
        "ck_health_events_withdrawal_rule_pair",
        "(withdrawal_rule IS NULL) = (withdrawal_rule_until IS NULL)",
    ),
    (
        "ck_health_events_withdrawal_rule_until",
        "withdrawal_rule_until IS NULL OR (withdrawal_rule_until >= date AND "
        f"withdrawal_rule_until <= date + {MAX_WITHDRAWAL_DAYS})",
    ),
    (
        "ck_health_events_withdrawal_authority",
        "withdrawal_authority IS NULL OR btrim(withdrawal_authority) <> ''",
    ),
    (
        "ck_health_events_withdrawal_lowered",
        "withdrawal_rule_until IS NULL OR (withdrawal_until IS NOT NULL AND "
        "(withdrawal_until >= withdrawal_rule_until OR withdrawal_authority IS NOT NULL))",
    ),
    (
        "ck_health_events_course_days",
        f"course_days IS NULL OR course_days BETWEEN 2 AND {MAX_COURSE_DAYS}",
    ),
    (
        "ck_health_events_manure_heap",
        "manure_heap_until IS NULL OR manure_heap_until > date",
    ),
    (
        "ck_health_events_medicine_cautions",
        "jsonb_typeof(medicine_cautions) = 'array' AND "
        f"medicine_cautions <@ '{_json_array(STORED_CAUTION_KINDS)}'::jsonb",
    ),
    (
        "ck_health_events_dosed_on",
        f"dosed_on IS NULL OR (dosed_on > date AND dosed_on <= date + {DOSED_ON_MAX_LAG_DAYS})",
    ),
    (
        "ck_health_events_no_medicine_given",
        f"NOT no_medicine_given OR (type = '{NO_MEDICINE_EVENT_TYPE}' AND withdrawal_rule IS NULL "
        "AND substances = '[]'::jsonb)",
    ),
)


def _log_count(what: str, sql: str) -> None:
    """Log a count before the downgrade drops it; offline (--sql) there is none."""
    if op.get_context().as_sql:
        return
    count = op.get_bind().execute(sa.text(sql)).scalar_one()
    logger.info("%s: downgrade drops %s: %d", LOG, what, count)


def upgrade() -> None:
    op.create_table(
        "medicine_products",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("name_key", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("route", sa.String(length=20), nullable=True),
        sa.Column("composition", sa.String(length=255), nullable=True),
        sa.Column("label_goat_meat_days", sa.SmallInteger(), nullable=True),
        sa.Column("label_longest_meat_days", sa.SmallInteger(), nullable=True),
        sa.Column(
            "programmes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        sa.Column("archived_by_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_medicine_products_name"),
        sa.CheckConstraint(f"name_key = {NAME_KEY_SQL}", name="ck_medicine_products_name_key"),
        sa.CheckConstraint(
            f"kind IN ({_in_list(MEDICINE_KINDS)})", name="ck_medicine_products_kind"
        ),
        sa.CheckConstraint(
            f"route IS NULL OR route IN ({_in_list(ROUTES)})", name="ck_medicine_products_route"
        ),
        sa.CheckConstraint(
            "kind <> 'MEDICINE' OR (route IS NOT NULL AND composition IS NOT NULL "
            "AND btrim(composition) <> '')",
            name="ck_medicine_products_medicine_label",
        ),
        sa.CheckConstraint(
            f"label_goat_meat_days IS NULL OR label_goat_meat_days BETWEEN 0 AND {MAX_LABEL_DAYS}",
            name="ck_medicine_products_label_goat_days",
        ),
        sa.CheckConstraint(
            "label_longest_meat_days IS NULL OR "
            f"label_longest_meat_days BETWEEN 0 AND {MAX_LABEL_DAYS}",
            name="ck_medicine_products_label_longest_days",
        ),
        sa.CheckConstraint(
            "label_goat_meat_days IS NULL OR label_longest_meat_days IS NULL OR "
            "label_longest_meat_days >= label_goat_meat_days",
            name="ck_medicine_products_label_order",
        ),
        sa.CheckConstraint(
            "archived_by_id IS NULL OR archived_at IS NOT NULL",
            name="ck_medicine_products_archived_by",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(programmes) = 'array' "
            f"AND jsonb_array_length(programmes) <= {MAX_PRODUCT_PROGRAMMES} "
            "AND (kind = 'VACCINE' OR programmes = '[]'::jsonb)",
            name="ck_medicine_products_programmes",
        ),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"], name="medicine_products_farm_id_fkey"),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name="medicine_products_created_by_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["archived_by_id"], ["users.id"], name="medicine_products_archived_by_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="medicine_products_pkey"),
        sa.UniqueConstraint("farm_id", "id", name="uq_medicine_products_farm_id_id"),
    )
    op.create_index(
        "uq_medicine_products_farm_active_name",
        "medicine_products",
        ["farm_id", "name_key"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    # The farm's own users only (fb2c3d4e5f6a's enforce_farm_actor_attribution,
    # as on tablet_devices): an out-of-band writer cannot name another farm's
    # user as a product's creator or archiver.
    op.execute(
        f"CREATE TRIGGER {ACTOR_TRIGGER}_insert BEFORE INSERT ON medicine_products "
        "FOR EACH ROW EXECUTE FUNCTION "
        "enforce_farm_actor_attribution('created_by_id', 'archived_by_id')"
    )
    op.execute(
        f"CREATE TRIGGER {ACTOR_TRIGGER}_update "
        "BEFORE UPDATE OF farm_id, created_by_id, archived_by_id ON medicine_products "
        "FOR EACH ROW EXECUTE FUNCTION "
        "enforce_farm_actor_attribution('created_by_id', 'archived_by_id')"
    )
    op.create_table(
        "medicine_product_substances",
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("substance", sa.String(length=32), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("mg_per_ml", sa.Numeric(precision=10, scale=3), nullable=True),
        sa.CheckConstraint(
            f"substance IN ({_in_list(RECORDABLE_SUBSTANCES)})",
            name="ck_medicine_product_substances_substance",
        ),
        sa.CheckConstraint(
            "mg_per_ml IS NULL OR (mg_per_ml > 0 AND mg_per_ml <= 1000)",
            name="ck_medicine_product_substances_strength",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "product_id"],
            ["medicine_products.farm_id", "medicine_products.id"],
            name="fk_medicine_product_substances_farm_product",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name="medicine_product_substances_farm_id_fkey"
        ),
        sa.PrimaryKeyConstraint("product_id", "substance", name="medicine_product_substances_pkey"),
    )
    op.create_table(
        "health_event_products",
        sa.Column("health_event_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("given", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint("position BETWEEN 1 AND 4", name="ck_health_event_products_position"),
        sa.ForeignKeyConstraint(
            ["farm_id", "health_event_id"],
            ["health_events.farm_id", "health_events.id"],
            name="fk_health_event_products_farm_event",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id", "product_id"],
            ["medicine_products.farm_id", "medicine_products.id"],
            name="fk_health_event_products_farm_product",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"], name="health_event_products_farm_id_fkey"
        ),
        sa.PrimaryKeyConstraint("health_event_id", "product_id", name="health_event_products_pkey"),
        sa.UniqueConstraint(
            "health_event_id", "position", name="uq_health_event_products_position"
        ),
    )
    op.create_index(
        "ix_health_event_products_farm_product",
        "health_event_products",
        ["farm_id", "product_id"],
    )
    op.add_column(
        "health_events",
        sa.Column(
            "substances",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("health_events", sa.Column("withdrawal_rule_until", sa.Date()))
    op.add_column("health_events", sa.Column("withdrawal_rule", sa.String(length=16)))
    op.add_column("health_events", sa.Column("withdrawal_authority", sa.String(length=120)))
    op.add_column("health_events", sa.Column("course_days", sa.SmallInteger()))
    op.add_column("health_events", sa.Column("manure_heap_until", sa.Date()))
    op.add_column(
        "health_events",
        sa.Column(
            "medicine_cautions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("health_events", sa.Column("dosed_on", sa.Date()))
    op.add_column(
        "health_events",
        sa.Column(
            "no_medicine_given",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    for name, sql in HEALTH_EVENT_CHECKS:
        op.create_check_constraint(name, "health_events", sql)


def downgrade() -> None:
    _log_count("registered medicine products", "SELECT count(*) FROM medicine_products")
    _log_count(
        "records' links to registered products", "SELECT count(*) FROM health_event_products"
    )
    _log_count(
        "records' rule-filled withdrawal dates (withdrawal_until stays)",
        "SELECT count(*) FROM health_events WHERE withdrawal_rule_until IS NOT NULL",
    )
    _log_count(
        "records with acknowledged medicine cautions",
        "SELECT count(*) FROM health_events WHERE medicine_cautions <> '[]'::jsonb",
    )
    _log_count(
        "records with a dose day after their date",
        "SELECT count(*) FROM health_events WHERE dosed_on IS NOT NULL",
    )
    _log_count(
        "records of a banned drug already given (their 730-day hold stays)",
        "SELECT count(*) FROM health_events WHERE medicine_cautions ? 'PROHIBITED_GIVEN'",
    )
    for name, _sql in reversed(HEALTH_EVENT_CHECKS):
        op.drop_constraint(name, "health_events", type_="check")
    for column in (
        "no_medicine_given",
        "dosed_on",
        "medicine_cautions",
        "manure_heap_until",
        "course_days",
        "withdrawal_authority",
        "withdrawal_rule",
        "withdrawal_rule_until",
        "substances",
    ):
        op.drop_column("health_events", column)
    op.drop_index("ix_health_event_products_farm_product", table_name="health_event_products")
    op.drop_table("health_event_products")
    op.drop_table("medicine_product_substances")
    op.execute(f"DROP TRIGGER {ACTOR_TRIGGER}_update ON medicine_products")
    op.execute(f"DROP TRIGGER {ACTOR_TRIGGER}_insert ON medicine_products")
    op.drop_index("uq_medicine_products_farm_active_name", table_name="medicine_products")
    op.drop_table("medicine_products")
