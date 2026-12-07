"""Pydantic schemas for the feeding module."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, model_validator

from ..models.feed_rules import DRY_ROUGHAGE  # single source of truth for the sentinel
from .animals import BucketStr
from .common import (
    NonNegativeMoneyFloat,
    PastOrTodayDate,
    PostgresText,
    QuantityKgFloat,
    StrictInputModel,
    _finite,
    _quantity_kg_precision,
)

ShiftStr = Literal["MORNING", "AFTERNOON", "NIGHT"]
# Mirrors models.IngredientCategory (green / dry / concentrate).
IngredientCategoryStr = Literal["ROUGHAGE_WET", "ROUGHAGE_DRY", "CONCENTRATE"]
# A dispensing record without a recipe cannot be reconciled with the ration
# plan and bypasses finished-feed stock deduction, so the router always
# refused it.  Saying so in the schema keeps the published contract (and every
# generated client) honest instead of advertising an optional field.
RECIPE_REQUIRED_MESSAGE = f"Recipe is required; use {DRY_ROUGHAGE} for the dry-roughage ration"


def _printable(value: str) -> str:
    # A recipe code is bound straight into a PostgreSQL comparison, and a text
    # column cannot hold a NUL byte: asyncpg raises
    # CharacterNotInRepertoireError, which no handler maps to a 4xx, so a code
    # carrying an escaped NUL answered an opaque 500. Recipe codes are short
    # identifiers — no control character is ever part of one.
    if any(char < " " or char == "\x7f" for char in value):
        raise ValueError("cannot contain control characters")
    return value


def _dispensed_recipe(value: str) -> str:
    # min_length=1 still admits "   ", which the router used to reject by hand
    # after trimming. Trim here so the rejection — and the trimmed code that is
    # stored, matched against a recipe and fingerprinted for idempotency — comes
    # from the one declared type.
    code = value.strip()
    if not code:
        raise ValueError(RECIPE_REQUIRED_MESSAGE)
    return code


RecipeCodeStr = Annotated[str, Field(min_length=1, max_length=30), AfterValidator(_printable)]
DispensedRecipeCodeStr = Annotated[RecipeCodeStr, AfterValidator(_dispensed_recipe)]


_ACIDIFIER_ACKNOWLEDGED_DESCRIPTION = (
    "Explicit confirmation that a ration carrying a urinary acidifier (ammonium "
    "chloride in its recipe lines) was really fed to a bucket that may hold pregnant "
    "or lactating does. Without it that dispense is refused with 422; with it the "
    "record states what was actually given."
)


class DispenseIn(StrictInputModel):
    bucket: BucketStr
    shift: ShiftStr
    recipe_code: Annotated[
        DispensedRecipeCodeStr,
        Field(description=f"Ration dispensed; use {DRY_ROUGHAGE} for a grain-free ration"),
    ]
    qty_kg: QuantityKgFloat
    date: PastOrTodayDate | None = None  # defaults to today
    # Additive, optional, default false. Left false it is not part of the
    # dumped body, so the idempotency fingerprint of a request that omits it
    # is exactly what it was before the field existed.
    acidifier_acknowledged: StrictBool = Field(
        default=False,
        exclude_if=lambda acknowledged: acknowledged is False,
        description=_ACIDIFIER_ACKNOWLEDGED_DESCRIPTION,
    )


class FeedingReplacementIn(StrictInputModel):
    """What was really fed instead of a cancelled entry, recorded for the
    cancelled entry's own date through the same rules as POST /dispense."""

    bucket: BucketStr
    shift: ShiftStr
    recipe_code: Annotated[
        DispensedRecipeCodeStr,
        Field(description=f"Ration dispensed; use {DRY_ROUGHAGE} for a grain-free ration"),
    ]
    qty_kg: QuantityKgFloat
    # Left false it is not part of the dumped body (as on DispenseIn).
    acidifier_acknowledged: StrictBool = Field(
        default=False,
        exclude_if=lambda acknowledged: acknowledged is False,
        description=_ACIDIFIER_ACKNOWLEDGED_DESCRIPTION,
    )


class FeedingVoidIn(StrictInputModel):
    """Cancel one dispensing entry (ui-bug-04), optionally replacing it."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: PostgresText = Field(
        min_length=1,
        max_length=255,
        description="Why the entry is cancelled (trimmed; required).",
    )
    replacement: FeedingReplacementIn | None = Field(
        default=None,
        description=(
            "What was really fed instead, recorded for the cancelled entry's date; null "
            "or omitted cancels the entry only."
        ),
    )


class MixIn(StrictInputModel):
    recipe_code: RecipeCodeStr
    batch_kg: QuantityKgFloat


class StockAddIn(StrictInputModel):
    qty_kg: QuantityKgFloat
    # Non-negative (not positive): an explicit ₹0 restock is real data — the
    # service books a ₹0 expense and zeroes the last price.
    price_per_kg: NonNegativeMoneyFloat | None = None


def _whole_grams(value: float) -> float:
    """An alert level is stored in whole grams; a finer value is refused
    (422) rather than silently rounded into a different threshold."""
    exact = Decimal(str(value))
    if exact != exact.quantize(Decimal("0.001")):
        raise ValueError("must be in whole grams (at most 3 decimal places)")
    return float(exact)


ReorderLevelKgFloat = Annotated[
    float,
    # Above 0: stock can never be under a 0 kg level, so 0 would read as "tell
    # me when it runs out" yet never alert. "No alerts" is null.
    Field(strict=True, gt=0, le=1_000_000),
    AfterValidator(_finite),
    AfterValidator(_whole_grams),
]


class FeedInventoryPatchIn(StrictInputModel):
    """Set or clear one ingredient's alert level (feeding-05)."""

    reorder_level: ReorderLevelKgFloat | None = Field(
        description=(
            "Alert level in kg (0.001 to 1,000,000, whole grams): the ingredient is low, "
            "and counts toward the Farm Manager's one 'Buy feed' duty and the feed-reorder "
            "SMS, while stock is below it. null turns alerts off for the ingredient. "
            "Required; an absolute value, so a repeat is harmless."
        ),
    )


class FeedSettingIn(StrictInputModel):
    bucket: BucketStr
    # Domain cap (RT-HIJ-5) on top of the shared whole-gram quantization:
    # real ration overrides sit far below 50 kg per head per day; the generic
    # 1e6 kg quantity ceiling only turned fat-fingered input into absurd plan
    # totals.
    daily_kg_per_head: Annotated[
        float,
        Field(
            gt=0,
            le=50,
            description=(
                "Fixed daily ration, kg as fed per head, for every animal of the bucket that is "
                "not on creep feed (plan segments ALL, FEMALE and STEP_UP, weighed or not; in "
                "MALE_KIDS and FEMALE_KIDS that is every weaned kid). Breeding bucks get this "
                "plus their supplement; kid creep feed is never changed."
            ),
        ),
        AfterValidator(_quantity_kg_precision),
    ]


class FeedInventoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ingredient: str
    category: IngredientCategoryStr
    unit: str
    qty_on_hand: float
    reorder_level: float | None
    last_purchase_price_per_kg: float | None
    # The one low-stock rule (FeedInventory.below_reorder_level): a level is
    # set and stock is strictly below it. Clients show "low" from this flag
    # instead of comparing the numbers themselves.
    below_reorder_level: bool = Field(
        description="True when an alert level is set and stock is below it (never for null)."
    )

    @model_validator(mode="before")
    @classmethod
    def _derive_below_reorder_level(cls, data: object) -> object:
        # An Idempotency-Key replay revalidates the body stored before this
        # field existed; derive it from the two numbers instead of answering
        # the replay with a stale-cache 409 (a retry under a new key would
        # receive the same delivery twice).
        if isinstance(data, dict) and "below_reorder_level" not in data:
            level = data.get("reorder_level")
            qty = data.get("qty_on_hand")
            low = (
                isinstance(level, (int, float))
                and isinstance(qty, (int, float))
                and not isinstance(level, bool)
                and qty < level
            )
            return {**data, "below_reorder_level": low}
        return data


class FinishedFeedStockOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    recipe_code: str
    recipe_name: str
    qty_on_hand: float


class FeedRecipeLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ingredient: str
    kg_per_100kg: float
    category: IngredientCategoryStr


class FeedRecipeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    description: str | None
    lines: list[FeedRecipeLineOut] = []
    # Composition from book values (feeding-03), filled from the lines by the
    # API; an estimate to confirm with a feed test, not an analysis.
    dm_pct: float | None = Field(
        default=None,
        description=(
            "Dry matter, % of the as-fed mass: the figure the feeding plan converts "
            "dry-matter rations with (green fodder 25%, dry fodder 88%, concentrate 90%)."
        ),
    )
    ca_p_ratio: float | None = Field(
        default=None,
        description=(
            "Calcium:phosphorus ratio (x:1) from typical book values on a dry-matter basis, "
            "with a conservative Ca 20 / P 12 mineral mixture, truncated to two decimals "
            "(never rounded up, so 1.996 is 1.99); null when an ingredient has "
            "no book value. Against urinary stones the male finisher (fed from day 91) needs "
            "at least 2:1; the 61-90-day male grower ration awaits a vet decision."
        ),
    )
    salt_pct: float | None = Field(
        default=None,
        description="Salt, kg per 100 kg as fed.",
    )
    urinary_acidifier: bool = Field(
        default=False,
        description=(
            "The recipe's lines carry a urinary acidifier (ammonium chloride): a male-finisher "
            "ration that must not be fed to pregnant or lactating does."
        ),
    )


class FeedingRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    date: date
    shift: ShiftStr
    bucket: BucketStr
    recipe_code: str | None
    qty_kg: float
    # Entry timestamp, exposed like every sibling Out so a backdated feeding is distinguishable from
    # a same-day one.
    created_at: datetime
    # ui-bug-04, additive. Who recorded it: the creator may undo their own
    # entry on the farm day it is dated.
    created_by_id: int | None = None
    voided_at: datetime | None = Field(
        default=None,
        description=(
            "When the entry was cancelled (POST /api/feeding/records/{record_id}/void); a "
            "cancelled entry no longer counts toward the plan and its stock went back."
        ),
    )
    void_reason: str | None = None
    replaced_by_id: int | None = Field(
        default=None, description="The entry recorded instead, when the cancel was a correction."
    )


class FeedingVoidOut(BaseModel):
    """The cancelled entry, its replacement (or null), and the kg returned to
    stock (ready mix, or dry stover for the dry-roughage ration)."""

    voided: FeedingRecordOut
    replacement: FeedingRecordOut | None
    restored_kg: float = Field(
        description="kg returned to the stock the entry debited; 0 for an entry without a recipe."
    )


class FeedingHistoryOut(BaseModel):
    records: list[FeedingRecordOut]
    total: int
    limit: int
    offset: int


class BucketAllocationOut(BaseModel):
    bucket: str
    allocation: str  # SPEC allocation guidance for the bucket


class RecipeListOut(BaseModel):
    recipes: list[FeedRecipeOut]
    allocation: list[BucketAllocationOut]  # services.BUCKET_ALLOCATION_REFERENCE
    acidifier_caution_buckets: list[BucketStr] = Field(
        default_factory=list,
        description=(
            "Buckets that may hold a pregnant or lactating doe: dispensing a urinary-acidifier "
            "recipe to one needs acidifier_acknowledged."
        ),
    )


class PlanLineOut(BaseModel):
    # ``line_id`` is the stable React/export identity of this exact
    # sex/age-band segment. ``allocation_id`` names the physical ration that
    # dispensing can actually identify (bucket + recipe), so progress is
    # aggregated once across every segment sharing it.
    line_id: str
    allocation_id: str
    # STEP_UP (decision-7-extras): the males over 90 days old in their first
    # 14 days in MALE_KIDS after a move in, on LACTATING_60_40 before the
    # finisher. Their line has its own heads and mean weight, and shares
    # ``allocation_id`` with the ALL line of the same ration.
    # AMOUNT_CLASS (feeding-fu-05): QUARANTINE does on LACTATING_60_40
    # (nursing kids born there, or at gestation day 100 or more) fed the
    # amount of the pen named in ``amount_class``; ``line_id`` is
    # "QUARANTINE:LACTATING_60_40:class:<pen>" and ``allocation_id`` is the
    # ration's, shared with any other QUARANTINE 60:40 line.
    segment: Literal["ALL", "FEMALE", "MALE", "CREEP_BAND", "STEP_UP", "AMOUNT_CLASS"]
    bucket: str
    recipe_code: str
    recipe_name: str
    heads: int
    kg_per_head: float
    daily_kg: float
    shifts: list[dict[str, object]]
    # Husbandry standards (wave-1G). Creep lines carry their age band
    # ("14–30 d" / "31–45 d" / "46–60 d", and "61+ d" for kids still with
    # their dam in RECOVERY past weaning age). ``kg_per_head`` is always kg AS
    # FED of the line's recipe, planned on a dry-matter basis: basis "weight"
    # means it is sized from this line's own mean latest weight
    # (``mean_weight_kg``, over the line's weighed animals at least
    # weaning_days old or of unknown age: a younger kid on an adult line is a
    # head, not a price) x the bucket's dry-matter intake %, divided by the
    # recipe's DM content; basis
    # "flat" means the farm's fixed setting or the seeded default (converted
    # to the line's recipe at equal dry matter). The buck BREEDING line notes
    # its mating-season supplement.
    creep_band: str | None = None
    basis: Literal["weight", "flat"] = "flat"
    mean_weight_kg: float | None = None
    note: str | None = None
    # Dry matter in ``kg_per_head`` (kg/head/day, the supplement included),
    # the line recipe's dry-matter content (% of as-fed mass), and, on a
    # weighed line, the dry-matter intake target (mean weight x DMI%).
    dm_kg_per_head: float | None = None
    recipe_dm_pct: float | None = None
    dmi_target_kg_per_head: float | None = None
    # True on the "61+ d" creep line: kids past weaning age are still with
    # their dam in RECOVERY, so the weaning duty is late. ``note`` carries the
    # English text; clients localize from this flag.
    weaning_overdue: bool = False
    # The farm ration (feeding-02). A bucket setting FIXES the per-head kg of
    # the bucket's adult lines (segments ALL, FEMALE and STEP_UP, weighed or not); the
    # MALE buck line is that amount plus ``supplement_kg``; CREEP_BAND lines
    # never follow it. ``editable`` is true only on ALL/FEMALE/STEP_UP lines —
    # the only lines whose own kg/head is the bucket's setting. On a line that
    # follows a setting ``setting_source`` is "override" and ``basis`` is
    # "flat"; ``mean_weight_kg`` and ``dmi_target_kg_per_head`` are still
    # reported when the line is weighed, so a fixed amount below the line's
    # dry-matter need can be flagged. ``automatic_kg_per_head`` is what the
    # plan gives without the farm setting (supplement included on the buck
    # line).
    editable: bool = False
    setting_source: Literal["default", "override"] = "default"
    setting_kg_per_head: float | None = None
    setting_updated_at: datetime | None = None
    automatic_kg_per_head: float | None = None
    supplement_kg: float | None = None
    # A setting saved through the old per-line Edit, archived (not applied)
    # by the feeding-02 migration, offered for restore until the farm fixes
    # or resets this bucket.
    archived_setting_kg_per_head: float | None = None
    archived_setting_at: datetime | None = None
    # feeding-fu-05. On an AMOUNT_CLASS line, the pen whose amount the
    # quarantined does are fed: RECOVERY (nursing kids born there),
    # PREGNANCY_LATE (gestation day 100-134) or DELIVERY (day 135 on). The
    # line takes that pen's seeded amount, dry-matter intake and fixed farm
    # ration (a fixed QUARANTINE ration does not apply to it), and every
    # setting_* and archived_* field above describes that pen's ration. The
    # line is not editable: its ration is edited on that pen. Null on every
    # other line.
    amount_class: str | None = None
    # feeding-fu-05. On the QUARANTINE dry-stover line (arrival rest days
    # 1-3), how many of its does are at gestation day 100 or more of an open
    # pregnancy: the stover amount is the protocol's (a vet's call, Q14), so
    # the crew is told to watch them. Null on every other line, and when
    # there are none.
    late_pregnant_heads: int | None = None


class BucketRationSettingOut(BaseModel):
    """A bucket's farm ration state (feeding-02), listed whether or not the
    bucket has animals today, so a fixed or archived ration stays reachable
    for reset or restore when no plan line carries it."""

    bucket: BucketStr
    setting_kg_per_head: float | None = None
    setting_updated_at: datetime | None = None
    archived_setting_kg_per_head: float | None = None
    archived_setting_at: datetime | None = None
    # What an unweighed head of the bucket gets on the automatic ration: the
    # seeded per-head default, kg as fed of the bucket's primary recipe.
    default_kg_per_head: float
    # BREEDING bucks get the bucket amount plus this supplement.
    supplement_kg: float | None = None


class DispensingAggregateOut(BaseModel):
    """Exact full-day quantity for one plan allocation and shift."""

    bucket: str
    recipe_code: str | None
    shift: str
    qty_kg: float


class FeedingPlanOut(BaseModel):
    lines: list[PlanLineOut]
    # Latest bounded window for today's dashboard, ordered oldest→newest
    # within that window. Full history remains GET /api/feeding/records.
    records: list[FeedingRecordOut]
    records_total: int
    records_limit: int
    # Server-computed from the complete day ledger, never the bounded record
    # preview, so progress/completion remains truthful beyond 200 entries.
    dispensed_totals: list[DispensingAggregateOut]
    # Every bucket with a fixed farm ration or an archived value to restore,
    # in board order, with or without animals today.
    ration_settings: list[BucketRationSettingOut] = Field(default_factory=list)
