"""The farm's medicine register (medicine-register, migration d2f4a6c8e0b3).

A farm registers each medicine or vaccine it buys, once, from the pack's
label: how it is given, the label's composition line and the active
ingredients it ticks (with their strength), and the label's meat withdrawals.
A product is never edited (a wrong entry is archived and entered again), so a
record that links one keeps the facts its hold was computed from. A health
record links the products of one handling (health_event_products), with a
``given`` flag per goat: a goat left out of one drug of a pen's handling keeps
the link with given false, and her row's substances and hold come only from
what she got (register Q18 keep-and-mark).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..utils import utcnow
from .enums import AdministrationRoute, MedicineKind, sql_in_values
from .medicine_reference import (
    MAX_LABEL_WITHDRAWAL_DAYS,
    RECORDABLE_SUBSTANCES,
)

# The name a product is matched by: trimmed, inner whitespace collapsed,
# lower-cased. Computed by the database (the CHECK and the matching read the
# same expression), never in Python.
NAME_KEY_SQL = "lower(regexp_replace(btrim(name), '[[:space:]]+', ' ', 'g'))"
MAX_PRODUCT_PROGRAMMES = 3


class MedicineProduct(Base):
    __tablename__ = "medicine_products"
    __table_args__ = (
        UniqueConstraint("farm_id", "id", name="uq_medicine_products_farm_id_id"),
        Index(
            "uq_medicine_products_farm_active_name",
            "farm_id",
            "name_key",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        CheckConstraint("btrim(name) <> ''", name="ck_medicine_products_name"),
        CheckConstraint(f"name_key = {NAME_KEY_SQL}", name="ck_medicine_products_name_key"),
        CheckConstraint(
            f"kind IN ({sql_in_values(MedicineKind)})", name="ck_medicine_products_kind"
        ),
        CheckConstraint(
            f"route IS NULL OR route IN ({sql_in_values(AdministrationRoute)})",
            name="ck_medicine_products_route",
        ),
        CheckConstraint(
            "kind <> 'MEDICINE' OR (route IS NOT NULL AND composition IS NOT NULL "
            "AND btrim(composition) <> '')",
            name="ck_medicine_products_medicine_label",
        ),
        CheckConstraint(
            "label_goat_meat_days IS NULL OR "
            f"label_goat_meat_days BETWEEN 0 AND {MAX_LABEL_WITHDRAWAL_DAYS}",
            name="ck_medicine_products_label_goat_days",
        ),
        CheckConstraint(
            "label_longest_meat_days IS NULL OR "
            f"label_longest_meat_days BETWEEN 0 AND {MAX_LABEL_WITHDRAWAL_DAYS}",
            name="ck_medicine_products_label_longest_days",
        ),
        CheckConstraint(
            "label_goat_meat_days IS NULL OR label_longest_meat_days IS NULL OR "
            "label_longest_meat_days >= label_goat_meat_days",
            name="ck_medicine_products_label_order",
        ),
        CheckConstraint(
            "archived_by_id IS NULL OR archived_at IS NOT NULL",
            name="ck_medicine_products_archived_by",
        ),
        CheckConstraint(
            "jsonb_typeof(programmes) = 'array' "
            f"AND jsonb_array_length(programmes) <= {MAX_PRODUCT_PROGRAMMES} "
            "AND (kind = 'VACCINE' OR programmes = '[]'::jsonb)",
            name="ck_medicine_products_programmes",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    name: Mapped[str] = mapped_column(String(120))
    # Set to NAME_KEY_SQL by the writer (services/medicines), checked here.
    name_key: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(12))  # MedicineKind
    route: Mapped[str | None] = mapped_column(String(20))  # AdministrationRoute
    composition: Mapped[str | None] = mapped_column(String(255))
    # The label's goat meat withdrawal: 0 is a stated nil, NULL none stated.
    label_goat_meat_days: Mapped[int | None] = mapped_column(SmallInteger)
    # The label's longest meat withdrawal for any species (the off-label term).
    label_longest_meat_days: Mapped[int | None] = mapped_column(SmallInteger)
    # A VACCINE's seeded VACCINE programmes (0-3 names).
    programmes: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    notes: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    archived_at: Mapped[datetime | None]
    archived_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class MedicineProductSubstance(Base):
    """One ticked active ingredient of a product, with its strength."""

    __tablename__ = "medicine_product_substances"
    __table_args__ = (
        ForeignKeyConstraint(
            ["farm_id", "product_id"],
            ["medicine_products.farm_id", "medicine_products.id"],
            name="fk_medicine_product_substances_farm_product",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"substance IN ({sql_in_values(RECORDABLE_SUBSTANCES)})",
            name="ck_medicine_product_substances_substance",
        ),
        CheckConstraint(
            "mg_per_ml IS NULL OR (mg_per_ml > 0 AND mg_per_ml <= 1000)",
            name="ck_medicine_product_substances_strength",
        ),
    )

    product_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    substance: Mapped[str] = mapped_column(String(32), primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    mg_per_ml: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))


class HealthEventProduct(Base):
    """A registered product of one handling, on one goat's record: ``given``
    false when that goat was left out of it (omitted_products).

    medicine-fu-01 (pa-22 part 4): the dose basis the medicine check showed
    for a given product, recomputed by the server when the record is saved
    (services/medicines.doses_from_lines): the weight it was measured to and
    its date, the 5-kg band's top weight when dosed by band, the dose in mg
    per kg and in mg, the ml (None without a usable strength) and whether it
    is diluted for a kid. All null when no dose line applied (a combination,
    a typed name, a weight not from the dose day, a dose already given)."""

    __tablename__ = "health_event_products"
    __table_args__ = (
        UniqueConstraint("health_event_id", "position", name="uq_health_event_products_position"),
        ForeignKeyConstraint(
            ["farm_id", "health_event_id"],
            ["health_events.farm_id", "health_events.id"],
            name="fk_health_event_products_farm_event",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["farm_id", "product_id"],
            ["medicine_products.farm_id", "medicine_products.id"],
            name="fk_health_event_products_farm_product",
            ondelete="RESTRICT",
        ),
        CheckConstraint("position BETWEEN 1 AND 4", name="ck_health_event_products_position"),
        CheckConstraint(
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
            name="ck_health_event_products_dose",
        ),
        Index("ix_health_event_products_farm_product", "farm_id", "product_id"),
    )

    health_event_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"))
    position: Mapped[int] = mapped_column(SmallInteger)
    given: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    dose_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    dose_weight_on: Mapped[date | None] = mapped_column(Date)
    dose_band_kg: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    dose_mg_per_kg: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    dose_mg: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    dose_ml: Mapped[Decimal | None] = mapped_column(Numeric(10, 1))
    dose_dilute: Mapped[bool | None] = mapped_column(Boolean)
