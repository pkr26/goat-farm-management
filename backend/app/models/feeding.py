"""Feeding."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    and_,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from ..utils import today, utcnow
from .enums import Bucket, FeedingShift, IngredientCategory, sql_in_values


class FeedRecipe(Base):
    __tablename__ = "feed_recipes"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="ck_feed_recipes_code_nonblank"),
        CheckConstraint("btrim(name) <> ''", name="ck_feed_recipes_name_nonblank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(255))

    lines: Mapped[list[FeedRecipeLine]] = relationship(
        back_populates="recipe", cascade="all, delete-orphan"
    )


class FeedRecipeLine(Base):
    __tablename__ = "feed_recipe_lines"
    __table_args__ = (
        CheckConstraint(
            "kg_per_100kg > 0 AND kg_per_100kg <= 100 AND "
            "kg_per_100kg::text NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_feed_recipe_lines_kg",
        ),
        CheckConstraint(
            f"category IN ({sql_in_values(IngredientCategory)})",
            name="ck_feed_recipe_lines_category",
        ),
        CheckConstraint(
            "btrim(ingredient) <> ''",
            name="ck_feed_recipe_lines_ingredient_nonblank",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("feed_recipes.id"), index=True)
    ingredient: Mapped[str] = mapped_column(String(120))
    # Exact numerics (never float8, per the exact-numerics program): ration
    # maths multiply this proportion by per-head quantities, and binary drift
    # would leak into every mixed batch. Scale 6 keeps the recipe lines' own
    # documented tolerance — percent-level ratios must not be truncated to
    # grams (test_feed_quantity_numeric); ``asdecimal=False`` keeps the
    # established float ORM contract.
    kg_per_100kg: Mapped[float] = mapped_column(Numeric(15, 6, asdecimal=False))
    category: Mapped[str] = mapped_column(String(20))  # IngredientCategory enum

    recipe: Mapped[FeedRecipe] = relationship(back_populates="lines")


class FeedInventory(Base):
    __tablename__ = "feed_inventory"
    # One stock row per (farm, ingredient) — mix_feed_batch/add_feed_stock
    # look the row up by that pair, so a duplicate would split the balance.
    __table_args__ = (
        UniqueConstraint("farm_id", "ingredient", name="uq_feed_inventory_farm_ingredient"),
        # Transaction provenance uses a composite farm/id FK so a ledger row
        # can never point at another farm's stock item.
        UniqueConstraint("farm_id", "id", name="uq_feed_inventory_farm_id_id"),
        CheckConstraint(
            f"category IN ({sql_in_values(IngredientCategory)})",
            name="ck_feed_inventory_category",
        ),
        CheckConstraint("unit = 'kg'", name="ck_feed_inventory_unit"),
        CheckConstraint(
            "qty_on_hand >= 0 AND qty_on_hand::text NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_feed_inventory_qty",
        ),
        CheckConstraint(
            "reorder_level IS NULL OR "
            "(reorder_level >= 0 AND "
            "reorder_level::text NOT IN ('NaN', 'Infinity', '-Infinity'))",
            name="ck_feed_inventory_reorder_level",
        ),
        CheckConstraint(
            "last_purchase_price_per_kg IS NULL OR "
            "last_purchase_price_per_kg BETWEEN 0 AND 1000000000",
            name="ck_feed_inventory_last_price",
        ),
        CheckConstraint(
            "btrim(ingredient) <> ''",
            name="ck_feed_inventory_ingredient_nonblank",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"), index=True)
    ingredient: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(20))  # IngredientCategory enum
    unit: Mapped[str] = mapped_column(String(10), default="kg")
    # Stock is accounted in whole grams.  ``asdecimal=False`` preserves the
    # established float API/ORM contract while PostgreSQL, rather than binary
    # floating point, remains the authoritative exact ledger.
    qty_on_hand: Mapped[float] = mapped_column(Numeric(15, 3, asdecimal=False), default=0.0)
    # The alert level (feeding-05): stock strictly below it is low. NULL is
    # "no alerts" — the seeded default, and what the manager sets for an
    # ingredient the farm does not stock. Edited through
    # PATCH /api/feeding/inventory/{item_id}.
    reorder_level: Mapped[float | None] = mapped_column(Numeric(15, 3, asdecimal=False))
    last_purchase_price_per_kg: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))

    @property
    def below_reorder_level(self) -> bool:
        """The one low-stock rule: a level is set and stock is under it.

        Stock exactly at its level is not low. FeedInventoryOut, the inventory
        page, the grouped reorder duty and the FEED_REORDER SMS all use this
        rule; ``below_reorder_level_clause`` is its SQL twin."""
        level = self.reorder_level
        return level is not None and self.qty_on_hand < level

    @classmethod
    def below_reorder_level_clause(cls) -> ColumnElement[bool]:
        """SQL twin of ``below_reorder_level`` (NULL never alerts)."""
        return and_(cls.reorder_level.is_not(None), cls.qty_on_hand < cls.reorder_level)


class FeedFinishedStock(Base):
    """Farm-scoped stock of a recipe after its ingredients have been mixed.

    Ingredient inventory and ready-to-dispense feed are deliberately separate:
    mixing consumes the former and creates the latter; dispensing consumes the
    latter.  Without this row a successful mix disappeared from inventory and
    operators could dispense unlimited quantities that had never been made.
    """

    __tablename__ = "feed_finished_stock"
    __table_args__ = (
        UniqueConstraint("farm_id", "recipe_code", name="uq_finished_feed_farm_recipe"),
        CheckConstraint("qty_on_hand >= 0", name="ck_finished_feed_qty_nonneg"),
        CheckConstraint(
            "qty_on_hand::text NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_finished_feed_qty_finite",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"), index=True)
    recipe_code: Mapped[str] = mapped_column(ForeignKey("feed_recipes.code"), index=True)
    qty_on_hand: Mapped[float] = mapped_column(
        Numeric(15, 3, asdecimal=False), default=0.0, server_default="0"
    )


class FeedingRecord(Base):
    __tablename__ = "feeding_records"
    __table_args__ = (
        CheckConstraint(
            f"shift IN ({sql_in_values(FeedingShift)})",
            name="ck_feeding_records_shift",
        ),
        CheckConstraint(
            f"bucket IN ({sql_in_values(Bucket)})",
            name="ck_feeding_records_bucket",
        ),
        CheckConstraint(
            "qty_kg > 0 AND qty_kg <= 1000000 AND "
            "qty_kg::text NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="ck_feeding_records_qty",
        ),
        CheckConstraint(
            "recipe_code IS NULL OR btrim(recipe_code) <> ''",
            name="ck_feeding_records_recipe_code",
        ),
        # A cancelled entry (ui-bug-04) says when and why, like the ledger's
        # ck_transactions_void_state: either nothing is set, or the time and a
        # non-blank reason are.
        CheckConstraint(
            "(voided_at IS NULL AND voided_by_id IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND void_reason IS NOT NULL AND btrim(void_reason) <> '')",
            name="ck_feeding_records_void_state",
        ),
        # Only a cancelled entry names the entry that replaced it, never itself.
        CheckConstraint(
            "replaced_by_id IS NULL OR (voided_at IS NOT NULL AND replaced_by_id <> id)",
            name="ck_feeding_records_replacement",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # closes the backdating blind spot — same-day entry and a backdated record are now
    # distinguishable.
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=text("timezone('UTC', now())")
    )
    farm_id: Mapped[int] = mapped_column(ForeignKey("farms.id"), index=True)
    date: Mapped[date] = mapped_column(default=today)
    shift: Mapped[str] = mapped_column(String(10))  # FeedingShift enum
    bucket: Mapped[str] = mapped_column(String(20))  # Bucket enum
    recipe_code: Mapped[str | None] = mapped_column(String(30))
    qty_kg: Mapped[float] = mapped_column(Numeric(15, 3, asdecimal=False))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # Void and replace (ui-bug-04): a mistaken entry is never edited or
    # deleted. POST /api/feeding/records/{id}/void returns the stock it
    # debited and stamps these; a correction's new entry is replaced_by_id.
    # Every reader that sums dispensing excludes voided rows; history still
    # lists them. Naive UTC like every stored timestamp (utils.utcnow).
    voided_at: Mapped[datetime | None]
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    void_reason: Mapped[str | None] = mapped_column(String(255))
    replaced_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("feeding_records.id", ondelete="RESTRICT")
    )


Index(
    "ix_feeding_records_farm_date_id",
    FeedingRecord.farm_id,
    FeedingRecord.date,
    FeedingRecord.id,
)
Index(
    "ix_feeding_records_farm_date_allocation",
    FeedingRecord.farm_id,
    FeedingRecord.date,
    FeedingRecord.bucket,
    FeedingRecord.recipe_code,
    FeedingRecord.shift,
    postgresql_include=["qty_kg"],
)
