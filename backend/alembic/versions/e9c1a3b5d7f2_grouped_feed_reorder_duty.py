"""one grouped feed reorder duty for the Farm Manager; no seeded 100 kg alert levels

Revision ID: e9c1a3b5d7f2
Revises: b8e4d2f6a1c3
Create Date: 2026-11-27 00:00:00.000000+00:00

feeding-05 (be-feeding-purchases-3, UI-010). Every farm was seeded with its
twelve ingredients at 0 kg and a fixed 100 kg reorder level that nothing could
change, and the cadence sweep put one FEED duty per low ingredient on the
FEEDER's board with the quantities frozen into the title ("Reorder Groundnut
haulms: 0 kg on hand (reorder level 100 kg)"). A new farm's feeder therefore
started with a dozen purchasing notes she could not act on, for ingredients
the farm may never buy, and nothing closed them when stock arrived.

The application now keeps one grouped FEED_REORDER duty per farm, routed to
the Farm Manager and closed by itself on restock (services/feed_reorder.py),
seeds new ingredients with no alert level (NULL, opt-in), and lets the
manager set or clear each level (PATCH /api/feeding/inventory/{item_id}).

Upgrade:
1. ck_tasks_category gains FEED_REORDER (the NOT VALID -> VALIDATE swap of
   c3d4e5f6a7b8; validation cannot fail, the old CHECK excluded the value).
2. feed_inventory, guarded on the seeded value no API could ever write. A
   row is "stocked" when it holds stock or shows it was ever bought: a last
   purchase price, or a feed-purchase ledger row pointing at it.
   - reorder_level 100, 0 kg on hand and never stocked -> NULL (no alert
     until the manager opts in);
   - reorder_level still 100 for a stocked 'Mineral mix' or 'Salt' -> 10 kg
     (they are 0.5-1.5 kg of each 100 kg batch, so 100 kg is months of use
     and a normal bag sat permanently "low");
   every other row is left alone. In particular an ingredient the farm
   bought and has used up (0 kg with a purchase on record) keeps its 100 kg
   alert: it is genuinely out, and the reminder is right. A delivery
   received without a price (since ui-bug-03 only finance.manage prices one)
   leaves no such record, so a feed received only unpriced and since used up
   loses its alert like one never bought. The data effect stays as described;
   online, the migration log names every ingredient whose alert it turned
   off, one line per farm ("feeding-05: farm_id=…: alerts turned off …"),
   and docs/deployment.md (Upgrade notes) asks the owner to set a level for
   any of them the farm still buys (feed-reorder-fu-01).
3. Every PENDING per-ingredient reminder (category FEED, title_key
   'feed_reorder') is SKIPPED with no user and the reason
   'Replaced by one grouped stock reminder'. The next sweep issues the
   grouped duty for whatever is still low.

Downgrade (the older release has no FEED_REORDER category and reminds per
ingredient from a 100 kg seed):
1. FEED_REORDER rows become category FEED (history kept; their English title
   still reads correctly); a still-PENDING one is first SKIPPED with no user
   and the reason 'Older release reminds per ingredient', since that
   release's sweep re-issues a reminder per low ingredient itself. Then the
   CHECK is narrowed again.
2. feed_inventory, the inverse guard (only rows still exactly in a state the
   upgrade produces): NULL, 0 kg and never stocked -> 100; 10 kg on
   'Mineral mix' or 'Salt' -> 100. A level a manager cleared on a stocked
   ingredient, or set to any other value, stays: the older release reads it
   unchanged.
3. The skipped per-ingredient reminders are not reopened: their titles froze
   quantities from before the upgrade, and the older release's sweep issues
   fresh ones for every ingredient still under its level.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e9c1a3b5d7f2"
down_revision: str | Sequence[str] | None = "b8e4d2f6a1c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants. Member
# order follows app/models/enums.py (the model CHECK renders the same bytes,
# pinned by tests/test_domain_check_constraints.py).
TASK_CATEGORIES_LEGACY = (
    "VACCINE",
    "DEWORMING",
    "ULTRASOUND",
    "KIDDING_DUE",
    "WEANING",
    "BUCKET_MOVE",
    "QUARANTINE",
    "FEED",
    "CLEANING",
    "OTHER",
    "KIDDING_WATCH",
    "BIRTHING_KIT",
    "HEALTH_CHECK",
    "HEAT_WATCH",
    "HOOF_TRIMMING",
    "SPRAYING",
    "DISINFECTION",
    "WEIGHING",
    "REBREED",
    "BUCK_ROTATION",
    "INSURANCE",
    "WATER",
    "FAMACHA",
)
TASK_CATEGORIES_NEW = (*TASK_CATEGORIES_LEGACY, "FEED_REORDER")

SEEDED_REORDER_LEVEL = 100
# Bound the per-farm report of alerts turned off; the count is always printed.
REPORT_FARM_LIMIT = 200
MINERAL_REORDER_LEVEL = 10
MINERAL_INGREDIENTS = ("Mineral mix", "Salt")
LEGACY_TITLE_KEY = "feed_reorder"
LEGACY_SKIP_REASON = "Replaced by one grouped stock reminder"
DOWNGRADE_SKIP_REASON = "Older release reminds per ingredient"


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _swap_constraint(values: tuple[str, ...]) -> None:
    op.drop_constraint("ck_tasks_category", "tasks", type_="check")
    op.create_check_constraint(
        "ck_tasks_category",
        "tasks",
        f"category IN ({_in_list(values)})",
        postgresql_not_valid=True,
    )
    op.execute("ALTER TABLE tasks VALIDATE CONSTRAINT ck_tasks_category")


def _apply(what: str, sql: str) -> None:
    """Run one guarded data statement and log how many rows it changed
    (offline --sql rendering emits the statement unchanged)."""
    if op.get_context().as_sql:
        op.execute(sql)
        return
    result = op.get_bind().execute(sa.text(sql))
    logger.info(
        "feeding-05: %s: %d row%s", what, result.rowcount, "" if result.rowcount == 1 else "s"
    )


# Constants only (no user data), so the statements inline them and render
# identically online and offline.
_MINERALS_SQL = _in_list(MINERAL_INGREDIENTS)
# Evidence the farm ever held the ingredient (qty_on_hand > 0 is added where
# stock on hand also counts).
_EVER_BOUGHT_SQL = (
    "(feed_inventory.last_purchase_price_per_kg IS NOT NULL OR EXISTS ("
    "SELECT 1 FROM transactions WHERE transactions.feed_inventory_id = feed_inventory.id))"
)
_SKIP_COLUMNS_SQL = (
    "status = 'SKIPPED', skipped_by_id = NULL, skipped_at = timezone('UTC', now()), "
    "verification_note = NULL, rejected_by_id = NULL, rejected_at = NULL"
)


def _turn_off_never_stocked() -> None:
    """Upgrade step 2a, naming per farm every ingredient whose alert it turns
    off: an unpriced delivery leaves no purchase on record, so a feed the farm
    still buys can be among them (offline --sql rendering emits the statement
    unchanged, with no RETURNING)."""
    what = "never-stocked ingredients lose the seeded 100 kg level"
    sql = (
        "UPDATE feed_inventory SET reorder_level = NULL "
        f"WHERE reorder_level = {SEEDED_REORDER_LEVEL} AND qty_on_hand = 0 "
        f"AND NOT {_EVER_BOUGHT_SQL}"
    )
    if op.get_context().as_sql:
        op.execute(sql)
        return
    rows = op.get_bind().execute(sa.text(f"{sql} RETURNING farm_id, ingredient")).all()
    logger.info("feeding-05: %s: %d row%s", what, len(rows), "" if len(rows) == 1 else "s")
    by_farm: dict[int, list[str]] = {}
    for farm_id, ingredient in rows:
        by_farm.setdefault(int(farm_id), []).append(str(ingredient))
    farms = sorted(by_farm)
    for farm_id in farms[:REPORT_FARM_LIMIT]:
        logger.info(
            "feeding-05: farm_id=%d: alerts turned off (no stock and no priced purchase on "
            "record): %s; set an alert level in Feeding > Inventory for any the farm still buys",
            farm_id,
            ", ".join(sorted(by_farm[farm_id])),
        )
    if len(farms) > REPORT_FARM_LIMIT:
        logger.info("feeding-05: %d more farm(s) not listed", len(farms) - REPORT_FARM_LIMIT)


def upgrade() -> None:
    _swap_constraint(TASK_CATEGORIES_NEW)
    _turn_off_never_stocked()
    _apply(
        "stocked mineral mix and salt move from 100 kg to 10 kg",
        f"UPDATE feed_inventory SET reorder_level = {MINERAL_REORDER_LEVEL} "
        f"WHERE reorder_level = {SEEDED_REORDER_LEVEL} "
        f"AND (qty_on_hand > 0 OR {_EVER_BOUGHT_SQL}) "
        f"AND ingredient IN ({_MINERALS_SQL})",
    )
    _apply(
        "per-ingredient reorder duties skipped for the grouped reminder",
        f"UPDATE tasks SET {_SKIP_COLUMNS_SQL}, skip_reason = '{LEGACY_SKIP_REASON}' "
        f"WHERE status = 'PENDING' AND category = 'FEED' AND title_key = '{LEGACY_TITLE_KEY}'",
    )


def downgrade() -> None:
    _apply(
        "pending grouped reorder duties skipped for the per-ingredient reminders",
        f"UPDATE tasks SET {_SKIP_COLUMNS_SQL}, skip_reason = '{DOWNGRADE_SKIP_REASON}' "
        "WHERE status = 'PENDING' AND category = 'FEED_REORDER'",
    )
    _apply(
        "grouped reorder duties kept as FEED history",
        "UPDATE tasks SET category = 'FEED' WHERE category = 'FEED_REORDER'",
    )
    _swap_constraint(TASK_CATEGORIES_LEGACY)
    _apply(
        "never-stocked ingredients back at the seeded 100 kg level",
        f"UPDATE feed_inventory SET reorder_level = {SEEDED_REORDER_LEVEL} "
        f"WHERE reorder_level IS NULL AND qty_on_hand = 0 AND NOT {_EVER_BOUGHT_SQL}",
    )
    _apply(
        "mineral mix and salt back at the seeded 100 kg level",
        f"UPDATE feed_inventory SET reorder_level = {SEEDED_REORDER_LEVEL} "
        f"WHERE reorder_level = {MINERAL_REORDER_LEVEL} AND ingredient IN ({_MINERALS_SQL})",
    )
