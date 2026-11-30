"""Pure dry-matter (DM) ration rules in ``models.feed_rules``.

The feeding plan sizes rations on a dry-matter basis: DMI (% of body weight,
by class) gives kg of dry matter per head, and the recipe's own DM content
converts that to the kg as fed that a worker actually puts in the bunk. These
tests pin the constants, the seeded per-bucket defaults (re-derived from one
formula at a reference weight) and the pure conversion helpers, so the live
plan, the seed and the daily simulation cannot drift apart.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.enums import Bucket, IngredientCategory
from app.models.feed_rules import (
    BUCKET_DMI_PCT_BW,
    BUCKET_PRIMARY_RECIPE,
    BUCKET_REFERENCE_WEIGHT_KG,
    DRY_ROUGHAGE,
    DRY_ROUGHAGE_DM_FRACTION,
    GOAT_BUCKET_KG_PER_HEAD,
    INGREDIENT_CATEGORY_DM_FRACTION,
    SEEDED_RECIPE_DM_FRACTION,
    as_fed_at_equal_dm,
    dm_scaled_as_fed_kg,
    recipe_dm_fraction,
    recipe_for_context,
    seeded_flat_kg,
)
from app.seed import BUCKET_DEFINITIONS, FEED_RECIPES
from app.simulation.assumptions import FeedAssumptions

WET = IngredientCategory.ROUGHAGE_WET.value
DRY = IngredientCategory.ROUGHAGE_DRY.value
CONC = IngredientCategory.CONCENTRATE.value


def _seed_lines(code: str) -> list[tuple[float, str]]:
    lines = next(lines for recipe, _name, _desc, lines in FEED_RECIPES if recipe == code)
    return [(kg, category) for _ingredient, kg, category in lines]


def test_category_dm_fractions_are_the_book_values() -> None:
    assert {
        WET: Decimal("0.25"),
        DRY: Decimal("0.88"),
        CONC: Decimal("0.90"),
    } == INGREDIENT_CATEGORY_DM_FRACTION
    assert Decimal("0.88") == DRY_ROUGHAGE_DM_FRACTION


def test_feed_rules_dm_constants_are_the_simulation_defaults() -> None:
    """One source: the planning engine's FeedAssumptions DM defaults are the
    operational feed_rules constants, never a second copy."""
    defaults = FeedAssumptions()
    assert defaults.green_dm_pct == float(INGREDIENT_CATEGORY_DM_FRACTION[WET])
    assert defaults.dry_dm_pct == float(INGREDIENT_CATEGORY_DM_FRACTION[DRY])
    assert defaults.concentrate_dm_pct == float(INGREDIENT_CATEGORY_DM_FRACTION[CONC])


@pytest.mark.parametrize(
    ("code", "fraction"),
    [
        ("MAINTENANCE_75_25", Decimal("0.6015")),
        ("FLUSH_70_30", Decimal("0.6214")),
        ("LACTATING_60_40", Decimal("0.6612")),
        ("FATTENING_50_50", Decimal("0.7010")),
        ("CREEP", Decimal("0.90")),
    ],
)
def test_recipe_dm_fraction_of_every_seeded_recipe(code: str, fraction: Decimal) -> None:
    # MAINTENANCE: 45 x 0.25 + 30 x 0.88 + 25 x 0.90 = 60.15 kg DM per 100 kg as fed.
    assert recipe_dm_fraction(_seed_lines(code)) == fraction
    assert SEEDED_RECIPE_DM_FRACTION[code] == fraction


def test_seeded_recipe_dm_table_covers_every_seeded_recipe_and_dry_roughage() -> None:
    assert set(SEEDED_RECIPE_DM_FRACTION) == {code for code, *_rest in FEED_RECIPES} | {
        DRY_ROUGHAGE
    }
    assert SEEDED_RECIPE_DM_FRACTION[DRY_ROUGHAGE] == DRY_ROUGHAGE_DM_FRACTION


def test_recipe_dm_fraction_normalises_by_the_recipe_total() -> None:
    # A recipe whose lines do not sum to 100 still yields its DM share.
    assert recipe_dm_fraction([(1.0, WET), (1.0, CONC)]) == Decimal("0.575")
    with pytest.raises(ValueError):
        recipe_dm_fraction([])


def test_dmi_percentages_are_dry_matter_by_class() -> None:
    """ICAR-range DMI (% of body weight as dry matter) per bucket. Pending
    nutritionist sign-off; pinned so any change is deliberate."""
    assert {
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
    } == BUCKET_DMI_PCT_BW


def test_flat_defaults_are_the_reference_weight_dm_formula() -> None:
    """Every seeded default = reference weight x DMI% / DM of the bucket's
    primary recipe, on the 0.05 kg ration grid."""
    assert set(GOAT_BUCKET_KG_PER_HEAD) == {bucket.value for bucket in Bucket}
    for bucket, kg in GOAT_BUCKET_KG_PER_HEAD.items():
        dm_kg = Decimal(str(BUCKET_REFERENCE_WEIGHT_KG[bucket])) * Decimal(
            str(BUCKET_DMI_PCT_BW[bucket])
        )
        as_fed = dm_kg / 100 / recipe_dm_fraction(_seed_lines(BUCKET_PRIMARY_RECIPE[bucket]))
        steps = (as_fed / Decimal("0.05")).to_integral_value()
        assert Decimal(str(kg)) == steps * Decimal("0.05"), bucket
    assert {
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
    } == GOAT_BUCKET_KG_PER_HEAD


def test_seed_bucket_definitions_carry_the_feed_rules_defaults() -> None:
    assert {code.value: kg for code, _n, _w, _e, kg in BUCKET_DEFINITIONS} == (
        GOAT_BUCKET_KG_PER_HEAD
    )


def test_every_primary_recipe_is_one_the_bucket_is_actually_fed() -> None:
    ref = date(2026, 11, 24)
    for bucket, recipe in BUCKET_PRIMARY_RECIPE.items():
        fed = {
            recipe_for_context(bucket, ref - timedelta(days=age), ref, days)
            for age in (75, 200, 800)
            for days in (0, 5, 12, 40)
        }
        assert recipe in fed, bucket


def test_dm_scaled_ration_is_dm_target_over_recipe_dm() -> None:
    # 30 kg x 3.0% = 0.90 kg DM / 0.6015 = 1.496 kg as fed -> 1.50.
    assert dm_scaled_as_fed_kg(30.0, 3.0, Decimal("0.6015"), 1.5) == 1.5
    # 30 kg lactating doe: 1.20 kg DM / 0.6612 = 1.815 -> 1.80.
    assert dm_scaled_as_fed_kg(30.0, 4.0, Decimal("0.6612"), 1.9) == 1.8
    # 20 kg fattener: 0.70 kg DM / 0.7010 = 0.9986 -> 1.00.
    assert dm_scaled_as_fed_kg(20.0, 3.5, Decimal("0.7010"), 0.85) == 1.0


def test_dm_scaled_ration_clamps_only_implausible_weights() -> None:
    # 10 kg: 0.30 kg DM / 0.6015 = 0.4988, below 0.5 x 1.5 -> floor 0.75.
    assert dm_scaled_as_fed_kg(10.0, 3.0, Decimal("0.6015"), 1.5) == 0.75
    # 100 kg: 4.99 kg as fed, above 2 x 1.5 -> cap 3.0.
    assert dm_scaled_as_fed_kg(100.0, 3.0, Decimal("0.6015"), 1.5) == 3.0


def test_dm_scaled_ration_never_rounds_a_weighed_line_to_zero() -> None:
    # A hand-tuned 1 g anchor caps the line at 2 g: below one 0.05 kg grid
    # step the ration keeps gram precision instead of rounding to nothing.
    assert dm_scaled_as_fed_kg(0.1, 3.0, Decimal("0.6015"), 0.001) == 0.002


def test_equal_dm_conversion_between_recipes() -> None:
    # 1.25 kg of 75:25 (0.752 kg DM) is 0.854 kg of 88%-DM stover -> 0.85.
    assert as_fed_at_equal_dm(1.25, Decimal("0.6015"), Decimal("0.88")) == 0.85
    # 0.85 kg of 50:50 (0.596 kg DM) is 0.901 kg of 60:40 -> 0.90.
    assert as_fed_at_equal_dm(0.85, Decimal("0.7010"), Decimal("0.6612")) == 0.9
    # A tiny positive ration never converts to zero.
    assert as_fed_at_equal_dm(0.01, Decimal("0.6015"), Decimal("0.88")) == 0.007


def test_quarantine_days_one_to_three_stover_is_dm_consistent() -> None:
    """Days 1-3 are dry stover only: the unweighed ration carries the same DM
    as the bucket's 75:25 default instead of the TMR's kg."""
    stover = seeded_flat_kg(Bucket.QUARANTINE.value, DRY_ROUGHAGE)
    assert stover == 0.85
    tmr_dm = Decimal("1.25") * SEEDED_RECIPE_DM_FRACTION["MAINTENANCE_75_25"]
    stover_dm = Decimal(str(stover)) * DRY_ROUGHAGE_DM_FRACTION
    assert abs(tmr_dm - stover_dm) <= Decimal("0.025") * DRY_ROUGHAGE_DM_FRACTION


@pytest.mark.parametrize(
    ("bucket", "recipe", "kg"),
    [
        (Bucket.QUARANTINE.value, "MAINTENANCE_75_25", 1.25),
        (Bucket.RESTING.value, "MAINTENANCE_75_25", 1.5),
        (Bucket.RESTING.value, "FLUSH_70_30", 1.45),
        (Bucket.MALE_KIDS.value, "LACTATING_60_40", 0.9),
        (Bucket.MALE_KIDS.value, "FATTENING_50_50", 0.85),
        (Bucket.RECOVERY.value, "LACTATING_60_40", 1.9),
    ],
)
def test_seeded_flat_kg_per_recipe(bucket: str, recipe: str, kg: float) -> None:
    assert seeded_flat_kg(bucket, recipe) == kg
