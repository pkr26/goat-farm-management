"""Urinary-stone-safe, salted rations (feeding-03, domain-osmanabadi-telangana-5).

Every intact male kid eats LACTATING_60_40 from day 61 to 90 and
FATTENING_50_50 from day 91 to sale. Built on maize, DDGS, mustard cake and
rice bran with no limestone, salt or urinary acidifier, those rations had a
book-value Ca:P of about 0.9:1, the classic set-up for phosphatic urinary
stones (straining, dribbling, water belly) in the farm's main revenue
animals. These pure tests pin the reformulated seeded recipes to book-value
thresholds, so a regressed ration fails CI:

- FATTENING (males only) has Ca:P >= 2.0, no DORB, DDGS <= 5 and ammonium
  chloride 0.4-0.6 kg per 100 kg; the others fed to kids and does >= 1.5.
- Every TMR carries salt >= 0.5 kg per 100 kg.
- Ammonium chloride is never in a ration a pregnant or lactating doe eats.

The book values are typical Indian composition figures with the
conservative Ca 20 / P 12 mineral mixture; the real numbers still need the
vet's sign-off and a feed-lab Ca + P test.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.enums import Bucket, IngredientCategory
from app.models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    INGREDIENT_BOOK_VALUES,
    INGREDIENT_CATEGORY_DM_FRACTION,
    LIMESTONE_INGREDIENT,
    MIN_CA_P_MALE_RATION,
    MIN_CA_P_RATION,
    MIN_SALT_KG_PER_100KG,
    RECIPE_MIN_CA_P,
    SALT_INGREDIENT,
    recipe_for_context,
    recipe_minerals,
    recipe_salt_kg_per_100kg,
)
from app.seed import FARM_INGREDIENTS, FEED_RECIPES

RECIPES = {code: lines for code, _name, _description, lines in FEED_RECIPES}
INGREDIENT_CATEGORY = dict(FARM_INGREDIENTS)
CONC = IngredientCategory.CONCENTRATE.value

# The pre-feeding-03 seeded compositions, as the audit measured them.
OLD_FATTENING = [
    ("Super Napier green fodder", 30.0),
    ("Dry jowar stover", 20.0),
    ("Crushed maize", 17.5),
    ("Maize DDGS", 10.0),
    ("Soya DOC", 7.5),
    ("Mustard DOC", 7.5),
    ("DORB", 6.0),
    ("Mineral mix", 1.5),
]
OLD_LACTATING = [
    ("Super Napier green fodder", 36.0),
    ("Dry jowar stover", 24.0),
    ("Crushed maize", 14.0),
    ("Maize DDGS", 4.8),
    ("Soya DOC", 6.0),
    ("Mustard DOC", 10.0),
    ("DORB", 4.0),
    ("Mineral mix", 1.2),
]
OLD_CREEP = [
    ("Crushed maize", 60.0),
    ("Soya DOC", 30.0),
    ("Maize DDGS", 9.0),
    ("Mineral mix", 1.0),
]


def _lines(code: str) -> list[tuple[str, float]]:
    return [(ingredient, kg) for ingredient, kg, _category in RECIPES[code]]


def _kg(code: str, ingredient: str) -> float:
    return sum(kg for name, kg in _lines(code) if name == ingredient)


def _ca_p(code: str) -> Decimal:
    minerals = recipe_minerals(_lines(code))
    assert minerals is not None, code
    return minerals.ca_p_ratio


# ---------------------------------------------------------------------------
# The book values reproduce the audit's measurement of the old rations
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("lines", "ca_p"),
    [
        (OLD_FATTENING, Decimal("0.86")),
        (OLD_LACTATING, Decimal("0.95")),
        (OLD_CREEP, Decimal("0.58")),
    ],
)
def test_book_values_reproduce_the_audited_inverted_ca_p(
    lines: list[tuple[str, float]], ca_p: Decimal
) -> None:
    """Calibration: the audit's probe (typical composition, Ca20/P12 mineral
    mix) found FATTENING 0.86, LACTATING 0.95 and CREEP 0.58. The same book
    values must give the same answer, or the thresholds below mean nothing."""
    minerals = recipe_minerals(lines)
    assert minerals is not None
    assert minerals.ca_p_ratio.quantize(Decimal("0.01")) == ca_p


def test_every_seeded_ingredient_has_book_values_in_range() -> None:
    assert set(INGREDIENT_BOOK_VALUES) == set(INGREDIENT_CATEGORY)
    for ingredient, book in INGREDIENT_BOOK_VALUES.items():
        assert Decimal(0) < book.dm_pct <= Decimal(100), ingredient
        assert Decimal(0) <= book.ca_pct <= Decimal(40), ingredient
        assert Decimal(0) <= book.p_pct <= Decimal(20), ingredient
        assert Decimal(0) <= book.cp_pct <= Decimal(60), ingredient
    # The feeds themselves carry the planning DM the feeding plan sizes on;
    # only the near-pure additives are drier than the category figure.
    for ingredient in ("Super Napier green fodder", "Dry jowar stover", "Crushed maize", "DORB"):
        category = INGREDIENT_CATEGORY[ingredient]
        assert INGREDIENT_BOOK_VALUES[ingredient].dm_pct == (
            INGREDIENT_CATEGORY_DM_FRACTION[category] * 100
        )
    limestone = INGREDIENT_BOOK_VALUES[LIMESTONE_INGREDIENT]
    assert limestone.ca_pct >= Decimal(35) and limestone.p_pct < Decimal("0.1")


def test_recipe_minerals_needs_book_values_for_every_line() -> None:
    assert recipe_minerals([("Crushed maize", 50.0), ("Unknown cake", 50.0)]) is None
    assert recipe_minerals([]) is None
    # Salt alone carries no phosphorus: no ratio, not a division error.
    assert recipe_minerals([(SALT_INGREDIENT, 1.0)]) is None


def test_recipe_minerals_is_on_a_dry_matter_basis() -> None:
    # 50 kg Napier (12.5 kg DM, Ca 0.45%) + 50 kg maize (45 kg DM, Ca 0.03%).
    minerals = recipe_minerals([("Super Napier green fodder", 50.0), ("Crushed maize", 50.0)])
    assert minerals is not None
    expected_ca = (Decimal("12.5") * Decimal("0.45") + Decimal(45) * Decimal("0.03")) / Decimal(
        "57.5"
    )
    expected_p = (Decimal("12.5") * Decimal("0.30") + Decimal(45) * Decimal("0.30")) / Decimal(
        "57.5"
    )
    micro = Decimal("0.000001")
    assert minerals.ca_pct.quantize(micro) == expected_ca.quantize(micro)
    assert minerals.p_pct.quantize(micro) == expected_p.quantize(micro)
    assert minerals.ca_p_ratio.quantize(micro) == (expected_ca / expected_p).quantize(micro)


# ---------------------------------------------------------------------------
# The reformulated seeded recipes
# ---------------------------------------------------------------------------
def test_male_fattening_ration_is_calculi_safe() -> None:
    """The failure scenario: 60 intact males on FATTENING through April-June.
    Ca:P at least 2:1 with the conservative mineral mix, limestone, salt and
    ammonium chloride present, P-heavy DORB gone, DDGS cut to 5."""
    assert _ca_p("FATTENING_50_50") >= MIN_CA_P_MALE_RATION == Decimal("2.0")
    assert RECIPE_MIN_CA_P["FATTENING_50_50"] == MIN_CA_P_MALE_RATION
    assert _kg("FATTENING_50_50", "DORB") == 0
    assert _kg("FATTENING_50_50", "Maize DDGS") <= 5
    assert 0.4 <= _kg("FATTENING_50_50", AMMONIUM_CHLORIDE_INGREDIENT) <= 0.6
    assert _kg("FATTENING_50_50", LIMESTONE_INGREDIENT) > 0
    minerals = recipe_minerals(_lines("FATTENING_50_50"))
    assert minerals is not None
    # Protein is kept in the finisher band (14-16% of DM) by the soya added
    # back for the DDGS and DORB taken out.
    assert Decimal(14) <= minerals.cp_pct <= Decimal(17)


@pytest.mark.parametrize("code", ["LACTATING_60_40", "FLUSH_70_30", "CREEP"])
def test_kid_and_doe_rations_carry_limestone_and_ca_p_at_least_1_5(code: str) -> None:
    assert _kg(code, LIMESTONE_INGREDIENT) > 0
    assert _ca_p(code) >= MIN_CA_P_RATION == Decimal("1.5")
    assert RECIPE_MIN_CA_P[code] == MIN_CA_P_RATION


def test_every_floor_in_the_threshold_table_holds() -> None:
    assert set(RECIPE_MIN_CA_P) <= set(RECIPES)
    for code, floor in RECIPE_MIN_CA_P.items():
        assert _ca_p(code) >= floor, code


@pytest.mark.parametrize("code", sorted(RECIPES))
def test_every_tmr_carries_salt(code: str) -> None:
    """Salt drives water intake, the first defence against stones; the old
    FATTENING, LACTATING, FLUSH and CREEP had none."""
    assert recipe_salt_kg_per_100kg(_lines(code)) >= MIN_SALT_KG_PER_100KG == Decimal("0.5")


@pytest.mark.parametrize("code", sorted(RECIPES))
def test_every_recipe_totals_one_hundred_kg(code: str) -> None:
    assert sum(Decimal(str(kg)) for _ingredient, kg in _lines(code)) == Decimal(100)


@pytest.mark.parametrize("code", sorted(RECIPES))
def test_every_recipe_ingredient_is_a_seeded_farm_ingredient(code: str) -> None:
    """Mixing debits each line from the farm's inventory row of that name, so
    an ingredient without a seeded row could never be mixed."""
    for ingredient, _kg_per_100kg, category in RECIPES[code]:
        assert INGREDIENT_CATEGORY.get(ingredient) == category, (code, ingredient)


def test_the_new_additives_are_seeded_concentrates() -> None:
    assert INGREDIENT_CATEGORY[LIMESTONE_INGREDIENT] == CONC
    assert INGREDIENT_CATEGORY[AMMONIUM_CHLORIDE_INGREDIENT] == CONC
    assert INGREDIENT_CATEGORY[SALT_INGREDIENT] == CONC


def test_ammonium_chloride_is_never_fed_to_does() -> None:
    """The acidifier is for intact males only. Every recipe the allocation
    rules can give any non-MALE_KIDS bucket (pregnant, delivering, nursing,
    resting and breeding does, doelings, female kids, quarantine) over any
    stay or age must be free of it — and so must a kid's creep."""
    ref = date(2026, 4, 15)
    fed_to_others: set[str] = set()
    for bucket in Bucket:
        if bucket is Bucket.MALE_KIDS:
            continue
        for bucket_days in range(0, 200):
            for age_days in (20, 60, 90, 91, 200, 400, 2000):
                for dependent in (False, True):
                    fed_to_others.add(
                        recipe_for_context(
                            bucket.value,
                            ref - timedelta(days=age_days),
                            ref,
                            bucket_days,
                            is_dependent_kid=dependent,
                        )
                    )
    assert {"LACTATING_60_40", "MAINTENANCE_75_25", "FLUSH_70_30", "CREEP"} <= fed_to_others
    for code in fed_to_others & set(RECIPES):
        assert _kg(code, AMMONIUM_CHLORIDE_INGREDIENT) == 0, code
    # The only recipe that carries it is the males' finisher.
    carriers = {code for code in RECIPES if _kg(code, AMMONIUM_CHLORIDE_INGREDIENT) > 0}
    assert carriers == {"FATTENING_50_50"}
    assert "FATTENING_50_50" not in fed_to_others
