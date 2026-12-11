"""Feed allocation rules (pure: no ORM imports).

Single source of truth for which recipe applies to which bucket on a given
day, the SPEC allocation reference tables, shift times, the per-bucket
per-head ration defaults, the creep-ration age ramp and the dry-matter
ration rules. ``services.feeding`` consumes it for the live daily plan;
``app.simulation.daily_ops`` consumes it so the simulated feed manifest
matches what the operational feeding plan would order for an unweighed herd,
bucket for bucket and recipe for recipe; ``app.simulation.assumptions``
takes its dry-matter defaults from here.

Rations are planned on a DRY-MATTER (DM) basis and dispensed AS FED. A goat's
appetite and requirement are dry-matter intake (DMI) as a percentage of body
weight, but every TMR here is 30-45% fresh Super Napier by as-fed weight, so
a recipe is only 60-70% DM. The kg a worker puts in the bunk is therefore
``body weight x DMI% / recipe DM fraction``, never ``body weight x DMI%``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .enums import Bucket, FeedingShift, IngredientCategory
from .species import GOAT_PROFILE

DRY_ROUGHAGE = "DRY_ROUGHAGE_ONLY"
# Terminal-band per-kid daily creep allowance: the top step of the ramp below,
# reached at day 46 and held to weaning. ~3% of an 8-12 kg kid's body weight
# as the creep concentrate.
CREEP_KG_PER_HEAD = 0.3
# Creep ration ramp for unweaned kids with their dam in RECOVERY (goat farms).
# Creep concentrate starts at the species' creep_start_days and steps up to the
# terminal allowance at weaning (day 60; the weaning day itself is still a
# creep day). Rows are (start_day, end_day, kg_per_head); the plan's SQL CASE
# and this module's pure helpers are generated from the same table so the
# twins cannot drift.
CREEP_BANDS: tuple[tuple[int, int, float], ...] = (
    (GOAT_PROFILE.creep_start_days, 30, 0.1),
    (31, 45, 0.2),
    (46, GOAT_PROFILE.weaning_days, CREEP_KG_PER_HEAD),
)
# A kid is its dam's dependant (creep-fed, kept out of her ration) while it is
# still in RECOVERY with its ACTIVE dam and younger than this bound, not
# merely until weaning age: a kid whose weaning duty is late, or a weak kid
# held back, is still a suckling kid in the doe's pen. The bound is the doe
# first-service age (12 months x 30 = 360 days), far below any farm-born
# mother: served at >= 12 calendar months and kidding >= min_gestation_days
# later, she is at least ~15 months old in RECOVERY, so a young doe whose own
# dam is concurrently in RECOVERY is never mistaken for a kid.
DEPENDENT_KID_MAX_AGE_DAYS = GOAT_PROFILE.min_breeding_age_months * 30
# Terminal creep band for a kid still with its dam past weaning age (weaning
# overdue): it holds the 0.3 kg terminal allowance until the kid actually
# leaves RECOVERY, instead of falling onto the doe's lactating TMR. Its plan
# line carries WEANING_OVERDUE_NOTE so the late weaning duty stays visible.
OVERDUE_CREEP_BAND_START = GOAT_PROFILE.weaning_days + 1
OVERDUE_CREEP_BAND: tuple[str, float] = (f"{OVERDUE_CREEP_BAND_START}+ d", CREEP_KG_PER_HEAD)
WEANING_OVERDUE_NOTE = "weaning overdue \u2014 complete the weaning duty"
# Bucks in the BREEDING bucket carry a mating-season condition supplement on
# top of whatever per-head amount the bucket resolves to (flat or scaled).
BUCK_BREEDING_SUPPLEMENT_KG = 0.5
# UI decision 7 (decision-7-extras): a male over 90 days old moved into
# MALE_KIDS (the day-45 quarantine release, the FOUNDATION -> MALE_KIDS
# clean-up move, a late weaning or an orphan weaning) eats the frame-builder
# LACTATING_60_40 for his first this-many days there, then the
# FATTENING_50_50 finisher, instead of doubling his concentrate overnight.
# Awaiting the vet's and a nutritionist's sign-off (docs/clinical-signoff.md
# Q16).
MALE_KIDS_STEP_UP_DAYS = 14
# The virtual quarantine recipe is direct-fed from a seeded raw-inventory row.
# Keeping the ingredient explicit prevents a successful dispensing log from
# creating feed ex nihilo merely because no finished-mix recipe exists.
DRY_ROUGHAGE_INGREDIENT = "Dry jowar stover"
RECIPE_DISPLAY = {
    "FATTENING_50_50": "Fattening 50:50",
    "LACTATING_60_40": "Lactating 60:40",
    "MAINTENANCE_75_25": "Maintenance 75:25",
    "FLUSH_70_30": "Flush 70:30",
    "CREEP": "Creep feed",
    DRY_ROUGHAGE: "Dry roughage only (days 1–3, zero grain)",
}

# SPEC "Feed allocation per bucket" — reference table for the recipes page.
BUCKET_ALLOCATION_REFERENCE = [
    ("QUARANTINE", "Dry roughage only (days 1–3) → transition to MAINTENANCE_75_25"),
    ("FOUNDATION", "LACTATING_60_40"),
    ("BREEDING", "MAINTENANCE_75_25 (incl. dry bucks)"),
    ("PREGNANCY_EARLY", "MAINTENANCE_75_25"),
    ("PREGNANCY_LATE", "LACTATING_60_40"),
    ("DELIVERY", "LACTATING_60_40"),
    ("RECOVERY", "LACTATING_60_40 (does); CREEP for kids until they leave Recovery"),
    ("RESTING", "Days 1–10 MAINTENANCE_75_25, days 10–30 FLUSH_70_30"),
    (
        "MALE_KIDS",
        "Day ≤90 LACTATING_60_40 (frame-builder), then FATTENING_50_50; a male over 90 days "
        "moved in eats LACTATING_60_40 for his first 14 days there (step-up) before "
        "FATTENING_50_50",
    ),
    ("FEMALE_KIDS", "LACTATING_60_40"),
]


def bucket_allocation_reference() -> list[tuple[str, str]]:
    return BUCKET_ALLOCATION_REFERENCE


SHIFT_TIMES = {
    FeedingShift.MORNING.value: "6:30 AM (sweep bunks first)",
    FeedingShift.AFTERNOON.value: "1:30 PM",
    FeedingShift.NIGHT.value: "7:30 PM",
}


def recipe_age_days(effective_dob: date | None, ref: date) -> int:
    return (ref - effective_dob).days if effective_dob else 999  # unknown → grown


def creep_band_for(age_days: int, *, with_dam: bool = False) -> tuple[str, float] | None:
    """(label, kg_per_head) of the creep band covering ``age_days``.

    ``None`` below creep_start_days: the kid is milk-fed (no creep line at
    all). Past weaning age a weaned kid eats from the grown pens (``None``),
    but a kid still ``with_dam`` in RECOVERY (weaning overdue) stays on the
    terminal ``OVERDUE_CREEP_BAND`` until it reaches the dependent-kid bound.
    The SQL twin inside ``services.feeding.feeding_plan`` derives its CASE
    bands from the same ``CREEP_BANDS`` table and the same overdue band (every
    CREEP row there is a kid with its dam).
    """
    for start_day, end_day, kg_per_head in CREEP_BANDS:
        if start_day <= age_days <= end_day:
            return f"{start_day}\u2013{end_day} d", kg_per_head
    if with_dam and OVERDUE_CREEP_BAND_START <= age_days < DEPENDENT_KID_MAX_AGE_DAYS:
        return OVERDUE_CREEP_BAND
    return None


def creep_daily_kg(age_days: int, *, with_dam: bool = False) -> float:
    """Per-kid daily creep allowance at ``age_days`` (kg, as-fed)."""
    band = creep_band_for(age_days, with_dam=with_dam)
    return band[1] if band is not None else 0.0


def creep_band_label(age_days: int, *, with_dam: bool = False) -> str | None:
    """Display label of the creep band covering ``age_days`` ("14–30 d")."""
    band = creep_band_for(age_days, with_dam=with_dam)
    return band[0] if band is not None else None


def male_kids_step_up(age_days: int, bucket_days: int, moved_in: bool) -> bool:
    """Whether a male in MALE_KIDS is on his step-up (UI decision 7): over 90
    days old (a younger kid is on LACTATING_60_40 by age anyway), MOVED IN
    (his latest placement is a real move, not his own creation: a grower
    imported at go-live is already on the finisher) and in his first
    ``MALE_KIDS_STEP_UP_DAYS`` days there. The SQL twin is ``step_up`` in
    ``services.feeding.feeding_plan_with_rations``."""
    return age_days > 90 and moved_in and bucket_days < MALE_KIDS_STEP_UP_DAYS


def recipe_for_context(
    bucket: str,
    effective_dob: date | None,
    ref: date,
    bucket_days: int,
    *,
    is_dependent_kid: bool = False,
    late_pregnant_or_nursing: bool = False,
    moved_in: bool = True,
) -> str:
    """Recipe rules over only the few fields today's plan actually needs.

    breeding-01 (quarantine): a doe bought in kid can be late in pregnancy
    or kid during her 45 days. ``is_dependent_kid`` there is a young kid born
    in quarantine that has never left it (its creep line, never the adult
    ration or the arrival stover); a farm-born animal put into quarantine
    later is not one. ``late_pregnant_or_nursing`` is a doe at gestation day
    100 or later, or nursing kids born there, who gets the late-pregnancy and
    lactation ration of PREGNANCY_LATE and RECOVERY once the arrival rest
    days (dry roughage only) are over; how much of it she gets is her amount
    class (``amount_class_for``, feeding-fu-05).

    ``moved_in`` (decision-7-extras) is False only when the animal's latest
    placement is its own creation (an import's first BucketMove, from no
    bucket): a male over 90 days moved into MALE_KIDS is on LACTATING_60_40
    for his first MALE_KIDS_STEP_UP_DAYS days (``male_kids_step_up``).
    """
    if bucket == Bucket.QUARANTINE.value:
        if is_dependent_kid:
            return "CREEP"
        if bucket_days < 3:
            return DRY_ROUGHAGE
        return "LACTATING_60_40" if late_pregnant_or_nursing else "MAINTENANCE_75_25"
    if bucket == Bucket.RECOVERY.value and is_dependent_kid:
        # A kid still with its dam gets the creep line, never the doe's full
        # lactating TMR (~4-5x a kid's intake) — weaning overdue included
        # (see DEPENDENT_KID_MAX_AGE_DAYS).
        return "CREEP"
    if bucket in (
        Bucket.FOUNDATION.value,
        Bucket.FEMALE_KIDS.value,
        Bucket.PREGNANCY_LATE.value,
        Bucket.RECOVERY.value,
        Bucket.DELIVERY.value,
    ):
        return "LACTATING_60_40"
    if bucket in (Bucket.BREEDING.value, Bucket.PREGNANCY_EARLY.value):
        return "MAINTENANCE_75_25"
    if bucket == Bucket.RESTING.value:
        return "FLUSH_70_30" if bucket_days >= 10 else "MAINTENANCE_75_25"
    if bucket == Bucket.MALE_KIDS.value:
        age_days = recipe_age_days(effective_dob, ref)
        if age_days <= 90 or male_kids_step_up(age_days, bucket_days, moved_in):
            return "LACTATING_60_40"
        return "FATTENING_50_50"
    return "MAINTENANCE_75_25"


# feeding-fu-05: the pens whose amount a quarantined doe on LACTATING_60_40
# is fed (her "amount class"), and the gestation day she counts as near
# kidding: the DELIVERY move, EKD - 15 = day 135 for goats (the same number
# as services.breeding.DELIVERY_MOVE_GESTATION_DAY, which this pure module
# cannot import; a test pins them together). Every class's primary recipe
# is LACTATING_60_40, so its seeded amount needs no conversion.
AMOUNT_CLASS_BUCKETS: tuple[str, ...] = (
    Bucket.PREGNANCY_LATE.value,
    Bucket.DELIVERY.value,
    Bucket.RECOVERY.value,
)
AMOUNT_CLASS_DELIVERY_GESTATION_DAY = (
    GOAT_PROFILE.gestation_days - GOAT_PROFILE.prepartum_move_lead_days
)


def amount_class_for(
    bucket: str,
    *,
    nursing: bool,
    gestation_day: int | None,
    recipe_code: str | None = None,
) -> str | None:
    """The pen whose amount a quarantined doe on LACTATING_60_40 is fed
    (feeding-fu-05), or ``None`` when she is fed her own pen's amount.

    In QUARANTINE a doe nursing kids born there (``nursing``) is fed the
    RECOVERY amount; a doe at gestation day AMOUNT_CLASS_DELIVERY_GESTATION_DAY
    (135) or later of her open pregnancy the DELIVERY amount; from gestation
    day 100 (pregnancy_late_day) the PREGNANCY_LATE amount: the class's seeded
    kg, its dry-matter intake when weighed, and its pen's fixed farm ration,
    never QUARANTINE's. ``gestation_day`` is None when she has no open
    confirmed pregnancy. Nothing outside QUARANTINE is classed: there the pen
    is the class. The classes are what put her on LACTATING_60_40 in the first
    place (``recipe_for_context``'s ``late_pregnant_or_nursing``), so a
    caller that passes ``recipe_code`` gets None for any other recipe: the
    dry-stover rest days and a kid's creep line keep their own amounts.

    The SQL twin is ``amount_class`` in
    ``services.feeding.feeding_plan_with_rations``.
    """
    if bucket != Bucket.QUARANTINE.value:
        return None
    if recipe_code is not None and recipe_code != "LACTATING_60_40":
        return None
    if nursing:
        return Bucket.RECOVERY.value
    if gestation_day is None:
        return None
    if gestation_day >= AMOUNT_CLASS_DELIVERY_GESTATION_DAY:
        return Bucket.DELIVERY.value
    if gestation_day >= GOAT_PROFILE.pregnancy_late_day:
        return Bucket.PREGNANCY_LATE.value
    return None


# ---------------------------------------------------------------------------
# Dry matter
# ---------------------------------------------------------------------------
# Dry-matter fraction of as-fed mass per ingredient category (book values;
# the planning engine's FeedAssumptions green/dry/concentrate DM defaults are
# these same numbers). Fresh Super Napier is taken at 25% DM; field-cut
# Napier is often 15-20%, which would make the true as-fed need higher still,
# so a measured per-farm DM is a follow-up, not a reason to plan lower.
INGREDIENT_CATEGORY_DM_FRACTION: dict[str, Decimal] = {
    IngredientCategory.ROUGHAGE_WET.value: Decimal("0.25"),
    IngredientCategory.ROUGHAGE_DRY.value: Decimal("0.88"),
    IngredientCategory.CONCENTRATE.value: Decimal("0.90"),
}
# The quarantine days-1-3 ration is the dry stover alone, fed unmixed.
DRY_ROUGHAGE_DM_FRACTION = INGREDIENT_CATEGORY_DM_FRACTION[IngredientCategory.ROUGHAGE_DRY.value]
# Rations are dispensed on a 0.05 kg per-head grid.
RATION_STEP_KG = Decimal("0.05")
_GRAM = Decimal("0.001")


def recipe_dm_fraction(lines: Iterable[tuple[float | Decimal, str]]) -> Decimal:
    """DM fraction of an as-fed recipe from its ``(kg_per_100kg, category)``
    lines: sum(kg x category DM) / sum(kg). Normalised by the recipe's own
    total, so a recipe is valued correctly even before mixing enforces its
    100 kg batch."""
    total = Decimal(0)
    dry_matter = Decimal(0)
    for kg_per_100kg, category in lines:
        quantity = Decimal(str(kg_per_100kg))
        total += quantity
        dry_matter += quantity * INGREDIENT_CATEGORY_DM_FRACTION[category]
    if total <= 0:
        raise ValueError("A recipe needs at least one positive ingredient line")
    return dry_matter / total


# DM fraction of each SEEDED recipe (seed.FEED_RECIPES), for the pure daily
# simulation, which has no database. The live plan reads the configured
# recipe lines instead; tests pin this table to the seed composition.
SEEDED_RECIPE_DM_FRACTION: dict[str, Decimal] = {
    "MAINTENANCE_75_25": Decimal("0.6015"),  # 45 green, 30 dry, 25 concentrate
    "FLUSH_70_30": Decimal("0.6214"),  # 42 / 28 / 30
    "LACTATING_60_40": Decimal("0.6612"),  # 36 / 24 / 40
    "FATTENING_50_50": Decimal("0.7010"),  # 30 / 20 / 50
    "CREEP": Decimal("0.90"),  # concentrate only
    DRY_ROUGHAGE: DRY_ROUGHAGE_DM_FRACTION,
}

# Dry-matter intake (DMI), % of body weight per day, by bucket class (ICAR
# ranges: maintenance about 3.0%, growing kids and late pregnancy 3.5%,
# lactation 4.0-4.5%). DELIVERY is still pregnancy (the last ~2 weeks), so
# it takes the late-pregnancy figure, not lactation. Creep is excluded: a
# kid's creep allowance is the age-band ramp on top of milk, and the
# breeding-buck supplement is additive. Values await nutritionist sign-off.
BUCKET_DMI_PCT_BW: dict[str, float] = {
    Bucket.QUARANTINE.value: 3.0,
    Bucket.FOUNDATION.value: 3.5,
    Bucket.BREEDING.value: 3.0,
    Bucket.PREGNANCY_EARLY.value: 3.0,
    Bucket.PREGNANCY_LATE.value: 3.5,
    Bucket.DELIVERY.value: 3.5,
    Bucket.RECOVERY.value: 4.0,
    Bucket.RESTING.value: 3.0,
    Bucket.MALE_KIDS.value: 3.5,
    Bucket.FEMALE_KIDS.value: 3.5,
}

# The recipe a bucket's per-head default is expressed in: the one it is fed
# for most of its stay (QUARANTINE from day 3, RESTING's dry-off phase,
# MALE_KIDS from day 91). Any other recipe the bucket is fed gets the same
# dry matter (``as_fed_at_equal_dm``).
BUCKET_PRIMARY_RECIPE: dict[str, str] = {
    Bucket.QUARANTINE.value: "MAINTENANCE_75_25",
    Bucket.FOUNDATION.value: "LACTATING_60_40",
    Bucket.BREEDING.value: "MAINTENANCE_75_25",
    Bucket.PREGNANCY_EARLY.value: "MAINTENANCE_75_25",
    Bucket.PREGNANCY_LATE.value: "LACTATING_60_40",
    Bucket.DELIVERY.value: "LACTATING_60_40",
    Bucket.RECOVERY.value: "LACTATING_60_40",
    Bucket.RESTING.value: "MAINTENANCE_75_25",
    Bucket.MALE_KIDS.value: "FATTENING_50_50",
    Bucket.FEMALE_KIDS.value: "LACTATING_60_40",
}

# Typical Osmanabadi body weight (kg) of a bucket's occupant, the reference
# the seeded per-head defaults are sized for: purchased doelings ~25 kg,
# growers ~20 kg, adult does 30-35 kg through gestation, male kids ~17 kg
# and female kids ~14 kg over their stay. Awaits nutritionist sign-off.
BUCKET_REFERENCE_WEIGHT_KG: dict[str, float] = {
    Bucket.QUARANTINE.value: 25.0,
    Bucket.FOUNDATION.value: 20.0,
    Bucket.BREEDING.value: 30.0,
    Bucket.PREGNANCY_EARLY.value: 32.0,
    Bucket.PREGNANCY_LATE.value: 34.0,
    Bucket.DELIVERY.value: 35.0,
    Bucket.RECOVERY.value: 31.0,
    Bucket.RESTING.value: 30.0,
    Bucket.MALE_KIDS.value: 17.0,
    Bucket.FEMALE_KIDS.value: 14.0,
}

# Default per-head daily rations (kg AS FED of the bucket's primary recipe),
# mirrored by the seeded BucketDefinition rows (seed.BUCKET_DEFINITIONS):
# reference weight x DMI% / primary-recipe DM, on the 0.05 kg grid
# (BREEDING: 30 kg x 3.0% = 0.90 kg DM / 0.6015 = 1.50 kg). They are what an
# unweighed pen is fed and the anchor of the weighed clamp. The daily
# simulation uses them so a run is reproducible everywhere.
GOAT_BUCKET_KG_PER_HEAD: dict[str, float] = {
    Bucket.QUARANTINE.value: 1.25,
    Bucket.FOUNDATION.value: 1.05,
    Bucket.BREEDING.value: 1.5,
    Bucket.PREGNANCY_EARLY.value: 1.6,
    Bucket.PREGNANCY_LATE.value: 1.8,
    Bucket.DELIVERY.value: 1.85,
    Bucket.RECOVERY.value: 1.9,
    Bucket.RESTING.value: 1.5,
    Bucket.MALE_KIDS.value: 0.85,
    Bucket.FEMALE_KIDS.value: 0.75,
}


def _on_ration_grid(kg: Decimal) -> float:
    """Round a positive ration to the 0.05 kg grid (half up). A ration below
    one grid step keeps gram precision instead of rounding to nothing."""
    steps = (kg / RATION_STEP_KG).to_integral_value(rounding=ROUND_HALF_UP)
    if steps > 0:
        return float(steps * RATION_STEP_KG)
    return float(max(kg.quantize(_GRAM, rounding=ROUND_HALF_UP), _GRAM))


def as_fed_at_equal_dm(kg: float | Decimal, from_dm: Decimal, to_dm: Decimal) -> float:
    """``kg`` as fed of a from_dm recipe, re-expressed as the as-fed kg of a
    to_dm recipe carrying the same dry matter, on the 0.05 kg grid."""
    return _on_ration_grid(Decimal(str(kg)) * from_dm / to_dm)


def dm_scaled_as_fed_kg(
    mean_weight: float,
    dmi_pct: float,
    dm_fraction: Decimal,
    seeded_default: float | Decimal,
) -> float:
    """Weight-based per-head ration, kg as fed, on the 0.05 kg grid.

    DM = mean_weight x dmi_pct / 100, then as fed = DM / dm_fraction. The
    result is clamped to [0.5x, 2.0x] ``seeded_default`` (the seeded
    per-head default in this recipe's as-fed kg) purely as a guard against an
    implausible weight; it is never anchored on a farm override. Decimal
    throughout, so the bounds and the rounding are exact."""
    dry_matter = Decimal(str(mean_weight)) * Decimal(str(dmi_pct)) / Decimal(100)
    as_fed = dry_matter / dm_fraction
    anchor = Decimal(str(seeded_default))
    clamped = min(max(as_fed, anchor / 2), anchor * 2)
    return _on_ration_grid(clamped)


def seeded_flat_kg(bucket: str, recipe_code: str) -> float:
    """Seeded unweighed per-head ration (kg as fed) for ``bucket`` fed
    ``recipe_code``: the bucket default, converted at equal dry matter when
    the recipe is not the bucket's primary one (QUARANTINE days 1-3 get
    0.85 kg of dry stover, not 1.25 kg)."""
    default = GOAT_BUCKET_KG_PER_HEAD[bucket]
    primary = BUCKET_PRIMARY_RECIPE[bucket]
    if recipe_code == primary:
        return default
    return as_fed_at_equal_dm(
        default, SEEDED_RECIPE_DM_FRACTION[primary], SEEDED_RECIPE_DM_FRACTION[recipe_code]
    )


# ---------------------------------------------------------------------------
# Minerals: urinary-stone (calculi) safety and salt
# ---------------------------------------------------------------------------
# Intact male kids on maize, DDGS, mustard cake and rice bran (all rich in
# phosphorus, poor in calcium) form phosphatic urinary stones unless the
# ration's calcium:phosphorus is at least about 2:1, it carries salt (more
# water drunk, more dilute urine) and, for males only, a urine acidifier.
# Every seeded TMR carries salt; FATTENING_50_50, LACTATING_60_40,
# FLUSH_70_30 and the creep feed also carry feed-grade limestone
# (MAINTENANCE_75_25 has none yet: its limestone awaits the vet's sign-off),
# and only the male finisher carries ammonium chloride. Ammonium chloride is
# never put in a ration a pregnant or lactating doe eats, and a recipe that
# carries it cannot be recorded as fed to a doe bucket without an explicit
# acknowledgement (see "Urinary acidifier" below).
MINERAL_MIX_INGREDIENT = "Mineral mix"
SALT_INGREDIENT = "Salt"
LIMESTONE_INGREDIENT = "Limestone (feed-grade calcite)"
AMMONIUM_CHLORIDE_INGREDIENT = "Ammonium chloride (feed grade)"


@dataclass(frozen=True)
class IngredientBookValues:
    """Typical composition of one ingredient: dry matter as % of the as-fed
    mass; calcium, phosphorus and crude protein as % of dry matter."""

    dm_pct: Decimal
    ca_pct: Decimal
    p_pct: Decimal
    cp_pct: Decimal


def _book(dm: str, ca: str, p: str, cp: str) -> IngredientBookValues:
    return IngredientBookValues(Decimal(dm), Decimal(ca), Decimal(p), Decimal(cp))


# Book values for every seeded farm ingredient (typical Indian composition
# tables, ICAR / NRC / Feedipedia ranges). The feeds take the same DM as the
# category figure the feeding plan sizes rations on; only the near-pure
# additives are drier. The mineral mixture is taken as the conservative BIS
# type with Ca 20 / P 12 (a high-calcium Ca 32 / P 6 mix only raises Ca:P).
# These are estimates for a CI floor, not an analysis: confirm the rations
# with a feed-lab Ca + P test and the farm's vet or nutritionist.
INGREDIENT_BOOK_VALUES: dict[str, IngredientBookValues] = {
    "Super Napier green fodder": _book("25", "0.45", "0.30", "9.0"),
    DRY_ROUGHAGE_INGREDIENT: _book("88", "0.35", "0.12", "4.5"),
    "Groundnut haulms": _book("90", "1.30", "0.15", "11.0"),
    "Crushed maize": _book("90", "0.03", "0.30", "9.0"),
    "Maize DDGS": _book("90", "0.10", "0.85", "28.0"),
    "Soya DOC": _book("90", "0.35", "0.70", "48.0"),
    "Mustard DOC": _book("90", "0.70", "1.15", "36.0"),
    "DORB": _book("90", "0.15", "1.60", "15.0"),
    MINERAL_MIX_INGREDIENT: _book("95", "20.0", "12.0", "0"),
    LIMESTONE_INGREDIENT: _book("99", "36.0", "0.02", "0"),
    SALT_INGREDIENT: _book("100", "0", "0", "0"),
    # Non-protein nitrogen; not counted as ration protein.
    AMMONIUM_CHLORIDE_INGREDIENT: _book("100", "0", "0", "0"),
}

# CI floors (tests/test_feed_minerals.py). A ration fed to intact males on
# concentrate needs Ca:P of at least 2:1; the others fed to kids and does at
# least 1.5:1. Every TMR carries salt of at least 0.5 kg per 100 kg as fed.
MIN_CA_P_MALE_RATION = Decimal("2.0")
MIN_CA_P_RATION = Decimal("1.5")
MIN_SALT_KG_PER_100KG = Decimal("0.5")
# The Ca:P floor of each seeded recipe it applies to. MAINTENANCE_75_25 has
# no floor yet: it is ~1.2:1 with the conservative mineral mix (~2.3:1 with
# a high-calcium one) and its limestone awaits the vet's sign-off.
RECIPE_MIN_CA_P: dict[str, Decimal] = {
    "FATTENING_50_50": MIN_CA_P_MALE_RATION,
    "LACTATING_60_40": MIN_CA_P_RATION,
    "FLUSH_70_30": MIN_CA_P_RATION,
    "CREEP": MIN_CA_P_RATION,
}


@dataclass(frozen=True)
class RecipeMinerals:
    """Book-value calcium, phosphorus and crude protein of a recipe, % of its
    dry matter, and its calcium:phosphorus ratio."""

    ca_pct: Decimal
    p_pct: Decimal
    cp_pct: Decimal
    ca_p_ratio: Decimal


def recipe_minerals(lines: Iterable[tuple[str, float | Decimal]]) -> RecipeMinerals | None:
    """Book-value minerals of a recipe from its ``(ingredient, kg_per_100kg)``
    lines, on a dry-matter basis (each line weighted by its kg x book DM).

    ``None`` when any line's ingredient has no book value (a figure that
    silently ignored a line would be worse than none), or when the recipe
    has no dry matter or no phosphorus to divide by."""
    dry_matter = Decimal(0)
    calcium = Decimal(0)
    phosphorus = Decimal(0)
    protein = Decimal(0)
    for ingredient, kg_per_100kg in lines:
        book = INGREDIENT_BOOK_VALUES.get(ingredient)
        if book is None:
            return None
        line_dm = Decimal(str(kg_per_100kg)) * book.dm_pct / 100
        dry_matter += line_dm
        calcium += line_dm * book.ca_pct
        phosphorus += line_dm * book.p_pct
        protein += line_dm * book.cp_pct
    if dry_matter <= 0 or phosphorus <= 0:
        return None
    return RecipeMinerals(
        ca_pct=calcium / dry_matter,
        p_pct=phosphorus / dry_matter,
        cp_pct=protein / dry_matter,
        ca_p_ratio=calcium / phosphorus,
    )


def recipe_salt_kg_per_100kg(lines: Iterable[tuple[str, float | Decimal]]) -> Decimal:
    """Salt in a recipe, kg per 100 kg as fed, normalised by the recipe's
    own total (``Decimal(0)`` for an empty recipe)."""
    total = Decimal(0)
    salt = Decimal(0)
    for ingredient, kg_per_100kg in lines:
        quantity = Decimal(str(kg_per_100kg))
        total += quantity
        if ingredient == SALT_INGREDIENT:
            salt += quantity
    if total <= 0:
        return Decimal(0)
    return salt * 100 / total


# ---------------------------------------------------------------------------
# Urinary acidifier: never for pregnant or lactating does
# ---------------------------------------------------------------------------
# Ammonium chloride acidifies urine so phosphatic stones stay dissolved in
# intact males on concentrate. A pregnant or lactating doe has no use for
# it and it can cut her feed intake when she needs it most, so the farm's
# rule (feeding-03, with the vet) keeps it out of anything she eats: a
# recipe carrying it belongs to the male finisher only. Which recipes are
# acidifier recipes is read from their configured LINES, never from a recipe
# code: a finisher configured without it is an ordinary ration, and any other
# recipe configured with it is an acidifier recipe.
# Matched on the folded name (see is_urinary_acidifier_ingredient): the
# chemical name with or without its space, or the formula as a word of its own
# ("NH4Cl", "NH4 Cl"; not "NH4ClO4").
_URINARY_ACIDIFIER_NAME = re.compile(r"ammonium ?chloride|\bnh4 ?cl\b")
# Everything but letters and digits (punctuation, "_", whitespace) folds to a
# single space.
_NAME_SEPARATORS = re.compile(r"[\W_]+")


def _without_format_characters(text: str) -> str:
    """``text`` without its Unicode format characters (category Cf): the soft
    hyphen, the zero-width space, joiner and non-joiner, the word joiner and
    the byte-order mark. They are invisible, so a name pasted from a PDF or
    typed on a phone keyboard can carry one inside a word; left in, the
    separator fold would split the word there."""
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def is_urinary_acidifier_ingredient(ingredient: str) -> bool:
    """Whether an ingredient name is a urinary acidifier: ammonium chloride
    under any spelling of the seeded ``AMMONIUM_CHLORIDE_INGREDIENT``.

    Case, whitespace and punctuation are ignored ("Ammonium-chloride",
    "ammonium_chloride (feed grade)"), a grade suffix is allowed, and the
    formula counts ("NH4Cl", "NH4 Cl", a subscript 4 too). Invisible format
    characters (category Cf: "Ammo<soft hyphen>nium chloride") are dropped
    after NFKC and before the case fold (feeding-fu-04). A name that slipped
    through would fail open (no doe warning, no acknowledgement), so the
    match is broad.

    Precondition: recipe lines are seeded today, and the name match is a
    backstop for spelling drift, not a parser of free text. It still misses
    a misspelling ("Amonium chloride"), another script or a trade name, so
    any future recipe editor must pick the acidifier from a fixed ingredient
    list (``AMMONIUM_CHLORIDE_INGREDIENT``), never take it as typed text."""
    folded = _without_format_characters(unicodedata.normalize("NFKC", ingredient)).casefold()
    words = _NAME_SEPARATORS.sub(" ", folded).strip()
    return _URINARY_ACIDIFIER_NAME.search(words) is not None


def recipe_has_urinary_acidifier(ingredients: Iterable[str]) -> bool:
    """Whether a recipe, given its lines' ingredient names, carries a
    urinary acidifier."""
    return any(is_urinary_acidifier_ingredient(ingredient) for ingredient in ingredients)


# Buckets that may hold a pregnant or lactating doe, from the bucket model
# (seed.BUCKET_DEFINITIONS) and the lifecycle rules (LEGAL_BUCKET_TRANSITIONS,
# bucket_transition_error):
# - PREGNANCY_EARLY, PREGNANCY_LATE, DELIVERY: confirmed pregnant does.
# - RECOVERY: does nursing their kids.
# - BREEDING: recording a service moves the doe here, and she stays until
#   the day 30-35 scan, so a served doe is pregnant here before anyone knows.
# - RESTING: entered at weaning (the doe is still in milk through the
#   ~10-day dry-off), on the postpartum exit when her kids died (in full
#   milk) and after an abortion (a late one can bring her into milk).
# - QUARANTINE and FOUNDATION: every purchased animal passes QUARANTINE and
#   is released to FOUNDATION (females) or MALE_KIDS (males); before release
#   by sex every one went to FOUNDATION. A doe bought in kid (common at Telangana
#   markets) is now recorded pregnant (breeding-01) and can kid in
#   quarantine, and one not yet recorded carries her pregnancy through both.
# Not included: MALE_KIDS holds males only (bucket_transition_error refuses
# a female) and is the finisher's own pen; FEMALE_KIDS holds weaned females
# that were never served (a service first moves a doe to BREEDING) and have
# no kidding exit, so none is pregnant or in milk there.
PREGNANT_OR_LACTATING_DOE_BUCKETS: frozenset[str] = frozenset(
    {
        Bucket.QUARANTINE.value,
        Bucket.FOUNDATION.value,
        Bucket.BREEDING.value,
        Bucket.PREGNANCY_EARLY.value,
        Bucket.PREGNANCY_LATE.value,
        Bucket.DELIVERY.value,
        Bucket.RECOVERY.value,
        Bucket.RESTING.value,
    }
)


def acidifier_acknowledgement_required(bucket: str, ingredients: Iterable[str]) -> bool:
    """Whether recording a recipe (its lines' ingredient names) as fed to
    ``bucket`` needs the explicit acknowledgement: a urinary-acidifier recipe
    given to a bucket that may hold a pregnant or lactating doe."""
    return bucket in PREGNANT_OR_LACTATING_DOE_BUCKETS and recipe_has_urinary_acidifier(ingredients)


# One building per bucket (the daily simulation's physical layout): the
# display names mirror the seeded BucketDefinition labels.
GOAT_BUILDING_NAMES: dict[str, str] = {
    Bucket.QUARANTINE.value: "Quarantine Ward",
    Bucket.FOUNDATION.value: "Foundation / Grow-out",
    Bucket.BREEDING.value: "Breeding Bucket",
    Bucket.PREGNANCY_EARLY.value: "Pregnancy A",
    Bucket.PREGNANCY_LATE.value: "Pregnancy B",
    Bucket.DELIVERY.value: "Delivery Ward",
    Bucket.RECOVERY.value: "Recovery Ward",
    Bucket.RESTING.value: "Resting / Dry-off + Flush",
    Bucket.MALE_KIDS.value: "Male Kids Growing",
    Bucket.FEMALE_KIDS.value: "Female Kids Growing",
}
