"""feeding-fu-02, independent tester: latent feeding guards and copy.

Built from the cluster's spec, not from the implementer's tests:

1. Ca:P is served truncated to 0.01, never rounded up (a property over many
   recipes, exact two-decimal values that must not lose a cent, the mix
   endpoint, and the seeded book against its CI floors); dry matter and salt
   keep their half-up rounding.
2. Ammonium chloride under drifted spellings is an acidifier in every path
   that reads it: the catalog flag, POST /dispense for each of the ten
   buckets, and a correction's replacement. No seeded ingredient or common
   feed chloride becomes a false positive.
3. The plan's seeded per-head default is indexed directly: a farm with an
   animal in every bucket plans each at its seeded default, and a bucket
   with no default is a loud KeyError, never the old silent 1.2 kg.
4. POST /api/feeding/settings's description matches what it does: every
   non-creep line follows the fixed amount (weaned kids too), creep never.
5. The plan the new "Now automatic" copy is shown on: an unweighed nursing
   doe with a weighed 30-day kid, or a weighed orphan kid, leaves no line
   with a mean weight; a weighed weaned kid does give one.
9. docs/domain.md states the dry-matter intake range BUCKET_DMI_PCT_BW has.
"""

from __future__ import annotations

import random
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import delete

from app.api import feeding as feeding_api
from app.db import get_sessionmaker
from app.main import app
from app.models import BucketDefinition, Farm, FeedRecipe, FeedRecipeLine, WeightRecord
from app.models.enums import Bucket
from app.models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    BUCKET_DMI_PCT_BW,
    GOAT_BUCKET_KG_PER_HEAD,
    INGREDIENT_BOOK_VALUES,
    INGREDIENT_CATEGORY_DM_FRACTION,
    PREGNANT_OR_LACTATING_DOE_BUCKETS,
    RECIPE_MIN_CA_P,
    SALT_INGREDIENT,
    is_urinary_acidifier_ingredient,
    seeded_flat_kg,
)
from app.seed import BUCKET_DEFINITIONS, FEED_RECIPES
from app.services import feeding as feeding_service
from app.services.feeding import ACIDIFIER_FOR_DOES_DETAIL, feeding_plan_with_rations
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import _orm_animal, dispense, get_plan, mix_ready, stock_all
from .test_feeding_followups import _rewrite_recipe
from .type_helpers import JsonObject, json_int, json_objects

REPO_ROOT = Path(__file__).resolve().parents[2]
LIMESTONE = "Limestone (feed-grade calcite)"


async def _recipes(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, JsonObject]:
    resp = await client.get("/api/feeding/recipes", headers=headers)
    assert resp.status_code == 200, resp.text
    return {recipe["code"]: recipe for recipe in json_objects(resp.json()["recipes"])}


def _true_ca_p(lines: list[tuple[str, float]]) -> Fraction:
    """Ca:P recomputed with exact rationals from the book values."""
    calcium = Fraction(0)
    phosphorus = Fraction(0)
    for ingredient, kg in lines:
        book = INGREDIENT_BOOK_VALUES[ingredient]
        dry = Fraction(str(kg)) * Fraction(str(book.dm_pct)) / 100
        calcium += dry * Fraction(str(book.ca_pct))
        phosphorus += dry * Fraction(str(book.p_pct))
    return calcium / phosphorus


def _floor_cents(value: Fraction) -> Fraction:
    scaled = value * 100
    return Fraction(scaled.numerator // scaled.denominator, 100)


def _half_up_cents(value: Fraction) -> Fraction:
    scaled = value * 100
    floor = scaled.numerator // scaled.denominator
    return Fraction(floor + (1 if scaled - floor >= Fraction(1, 2) else 0), 100)


def _transient_recipe(lines: list[tuple[str, float, str]]) -> FeedRecipe:
    recipe = FeedRecipe(id=1, code="PROBE", name="Probe", description=None)
    recipe.lines = [
        FeedRecipeLine(ingredient=ingredient, kg_per_100kg=kg, category=category)
        for ingredient, kg, category in lines
    ]
    return recipe


async def _add_recipe(code: str, lines: list[tuple[str, float, str]]) -> None:
    async with get_sessionmaker()() as db:
        recipe = FeedRecipe(code=code, name=code.replace("_", " ").title(), description=None)
        recipe.lines = [
            FeedRecipeLine(ingredient=ingredient, kg_per_100kg=kg, category=category)
            for ingredient, kg, category in lines
        ]
        db.add(recipe)
        await db.commit()


# ---------------------------------------------------------------------------
# 1. Ca:P truncated, never rounded up
# ---------------------------------------------------------------------------
_MINERAL_INGREDIENTS = [
    name for name, book in INGREDIENT_BOOK_VALUES.items() if book.p_pct > 0 or book.ca_pct > 0
]


def test_served_ca_p_is_the_true_ratio_floored_to_the_cent_over_many_recipes() -> None:
    """For 600 deterministic random recipes: served <= true < served + 0.01,
    exactly (rationals, not floats) — so a served "2" always means a true
    ratio of at least 2:1. Dry matter stays half up."""
    rng = random.Random(20261127)
    categories = sorted(INGREDIENT_CATEGORY_DM_FRACTION)
    for _ in range(600):
        names = rng.sample(_MINERAL_INGREDIENTS, rng.randint(1, 5))
        lines = [
            (name, rng.randint(1, 400) / 4, rng.choice(categories))
            for name in [*names, SALT_INGREDIENT]
        ]
        amounts = [(name, kg) for name, kg, _category in lines]
        if (
            sum(
                Fraction(str(kg)) * Fraction(str(INGREDIENT_BOOK_VALUES[name].p_pct))
                for name, kg in amounts
            )
            == 0
        ):
            continue
        true_ratio = _true_ca_p(amounts)
        out = feeding_api._recipe_out(_transient_recipe(lines))
        assert out.ca_p_ratio is not None
        served = Fraction(str(out.ca_p_ratio))
        assert served == _floor_cents(true_ratio), (lines, true_ratio, out.ca_p_ratio)
        assert served <= true_ratio < served + Fraction(1, 100)
        if true_ratio < 2:
            assert out.ca_p_ratio < 2.0
        total = Fraction(0)
        dry = Fraction(0)
        for _name, kg, category in lines:
            total += Fraction(str(kg))
            dry += Fraction(str(kg)) * Fraction(str(INGREDIENT_CATEGORY_DM_FRACTION[category]))
        dm = dry / total
        assert Fraction(str(out.dm_pct)) == _half_up_cents(dm * 100), lines


@pytest.mark.parametrize(
    ("lines", "served"),
    [
        # Exactly 2:1 by the book (Ca 0.45 x 25% x 12 + 1.30 x 90% x 0.5 =
        # 2 x P): truncation must not shave it to 1.99.
        (
            [
                ("Super Napier green fodder", 12.0, "ROUGHAGE_WET"),
                ("Groundnut haulms", 0.5, "ROUGHAGE_DRY"),
            ],
            2.0,
        ),
        # Exactly 1.5:1, the other CI floor.
        ([("Groundnut haulms", 23.5, "ROUGHAGE_DRY"), ("Maize DDGS", 21.5, "CONCENTRATE")], 1.5),
        # 1.99717...: half up served it as 2.0, the finisher's floor.
        (
            [
                ("Crushed maize", 69.5, "CONCENTRATE"),
                (LIMESTONE, 1.0, "CONCENTRATE"),
                (SALT_INGREDIENT, 29.5, "CONCENTRATE"),
            ],
            1.99,
        ),
    ],
)
async def test_exact_and_near_floor_ratios_through_the_recipes_api(
    client: httpx.AsyncClient, lines: list[tuple[str, float, str]], served: float
) -> None:
    headers = await owner_with_farm(client)
    await _add_recipe("PROBE_RATIO", lines)
    recipe = (await _recipes(client, headers))["PROBE_RATIO"]
    assert recipe["ca_p_ratio"] == served
    true_ratio = _true_ca_p([(name, kg) for name, kg, _c in lines])
    assert Fraction(str(recipe["ca_p_ratio"])) <= true_ratio


async def test_dry_matter_and_salt_keep_half_up_rounding(client: httpx.AsyncClient) -> None:
    """Only Ca:P changed rounding: dry matter 25.40625% is served 25.41 and
    salt 0.125 kg/100 kg as 0.13 (truncation would give 25.40 and 0.12)."""
    headers = await owner_with_farm(client)
    await _add_recipe(
        "PROBE_HALVES",
        [
            ("Super Napier green fodder", 99.375, "ROUGHAGE_WET"),
            ("Crushed maize", 0.5, "CONCENTRATE"),
            (SALT_INGREDIENT, 0.125, "CONCENTRATE"),
        ],
    )
    recipe = (await _recipes(client, headers))["PROBE_HALVES"]
    # DM: (99.375 x 25 + 0.625 x 90) / 100 = 25.40625 -> 25.41 half up.
    assert recipe["dm_pct"] == 25.41
    assert recipe["salt_pct"] == 0.13


async def test_the_mix_response_serves_the_truncated_ratio_too(client: httpx.AsyncClient) -> None:
    """POST /api/feeding/mix answers with the recipe's composition: the same
    1.99 as the catalog, never 2.0."""
    headers = await owner_with_farm(client)
    await _add_recipe(
        "NEAR_TWO_MIX",
        [
            ("Crushed maize", 69.5, "CONCENTRATE"),
            (LIMESTONE, 1.0, "CONCENTRATE"),
            (SALT_INGREDIENT, 29.5, "CONCENTRATE"),
        ],
    )
    await stock_all(client, headers, 500.0)
    resp = await client.post(
        "/api/feeding/mix", json={"recipe_code": "NEAR_TWO_MIX", "batch_kg": 10.0}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ca_p_ratio"] == 1.99
    assert (await _recipes(client, headers))["NEAR_TWO_MIX"]["ca_p_ratio"] == 1.99


async def test_the_seeded_book_is_served_floored_and_still_meets_every_ci_floor(
    client: httpx.AsyncClient,
) -> None:
    """The seeded recipes, exactly: FATTENING 2.20, LACTATING 1.82,
    MAINTENANCE 1.21, FLUSH 1.51, CREEP 1.60 — and the served value of every
    floored recipe is still at or above its floor (truncation never pushes a
    seeded ration under the line the page states)."""
    headers = await owner_with_farm(client)
    recipes = await _recipes(client, headers)
    expected: dict[str, float] = {}
    for code, _name, _description, lines in FEED_RECIPES:
        true_ratio = _true_ca_p([(name, kg) for name, kg, _c in lines])
        expected[code] = float(_floor_cents(true_ratio))
    assert {code: recipe["ca_p_ratio"] for code, recipe in recipes.items()} == expected
    assert expected == {
        "FATTENING_50_50": 2.2,
        "LACTATING_60_40": 1.82,
        "MAINTENANCE_75_25": 1.21,
        "FLUSH_70_30": 1.51,
        "CREEP": 1.6,
    }
    for code, floor in RECIPE_MIN_CA_P.items():
        assert Decimal(str(recipes[code]["ca_p_ratio"])) >= floor, code


# ---------------------------------------------------------------------------
# 2. Drifted spellings of ammonium chloride
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ingredient",
    [
        "Ammonium–chloride",  # en dash
        "Ammonium—chloride",  # em dash
        "Ammonium/chloride",
        "Ammonium chloride",  # no-break space
        "Ammonium​chloride",  # zero-width space
        "ＮＨ４Ｃｌ",  # full-width NH4Cl
        "NH₄⁺Cl⁻",  # NH4+Cl- with sub/superscripts
        "AMMONIUM CHLORIDE, 99.5% (feed-grade)",
        "Ammonium Chloride IP",
        "  ammonium chloride\n",
        "NH4+Cl-",
        "(NH4)Cl",
        "nh4cl.",
        "AmmoniumChloride",
        "ammonium..chloride",
    ],
)
def test_more_drifted_spellings_are_acidifiers(ingredient: str) -> None:
    assert is_urinary_acidifier_ingredient(ingredient)


@pytest.mark.parametrize(
    "ingredient",
    [
        *sorted(INGREDIENT_BOOK_VALUES.keys() - {AMMONIUM_CHLORIDE_INGREDIENT}),
        "Ammonium bicarbonate",
        "Ammonium sulphate (feed grade)",
        "Ammonium perchlorate",
        "Calcium chloride",
        "Choline chloride",
        "Magnesium chloride",
        "NH4HCO3",
        "NH4ClO4",
        "NH4",
        "Cl",
    ],
)
def test_seeded_ingredients_and_other_chlorides_are_not_acidifiers(ingredient: str) -> None:
    assert not is_urinary_acidifier_ingredient(ingredient)


async def test_only_the_finisher_is_flagged_in_the_seeded_catalog(
    client: httpx.AsyncClient,
) -> None:
    """The broader match adds no false positive to the seeded book."""
    headers = await owner_with_farm(client)
    flags = {
        code: recipe["urinary_acidifier"]
        for code, recipe in (await _recipes(client, headers)).items()
    }
    assert flags == {
        "FATTENING_50_50": True,
        "LACTATING_60_40": False,
        "MAINTENANCE_75_25": False,
        "FLUSH_70_30": False,
        "CREEP": False,
    }


def _lactating_with(spelling: str) -> list[tuple[str, float, str]]:
    lines = {code: lines for code, _n, _d, lines in FEED_RECIPES}
    lactating = list(lines["LACTATING_60_40"])
    maize = next(i for i, line in enumerate(lactating) if line[0] == "Crushed maize")
    lactating[maize] = (lactating[maize][0], lactating[maize][1] - 0.5, lactating[maize][2])
    lactating.append((spelling, 0.5, "CONCENTRATE"))
    return lactating


@pytest.mark.parametrize("bucket", [bucket.value for bucket in Bucket])
async def test_a_drifted_spelling_is_refused_for_every_doe_bucket_and_free_for_kid_pens(
    client: httpx.AsyncClient, bucket: str
) -> None:
    """'NH₄Cl' (subscript four) in the lactating mix: every bucket that may
    hold a pregnant or lactating doe refuses it without the acknowledgement
    and records it with one; MALE_KIDS and FEMALE_KIDS take it as before."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "LACTATING_60_40", batch_kg=50.0)
    await _rewrite_recipe("LACTATING_60_40", _lactating_with("NH₄Cl (feed grade)"))
    plain = await dispense(
        client, headers, bucket=bucket, recipe_code="LACTATING_60_40", qty_kg=1.0
    )
    if bucket in PREGNANT_OR_LACTATING_DOE_BUCKETS:
        assert plain.status_code == 422, plain.text
        assert plain.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
        acknowledged = await dispense(
            client,
            headers,
            bucket=bucket,
            recipe_code="LACTATING_60_40",
            qty_kg=1.0,
            acidifier_acknowledged=True,
        )
        assert acknowledged.status_code == 201, acknowledged.text
    else:
        assert bucket in {Bucket.MALE_KIDS.value, Bucket.FEMALE_KIDS.value}
        assert plain.status_code == 201, plain.text
    stock = await client.get("/api/feeding/finished-stock", headers=headers)
    assert stock.status_code == 200, stock.text
    left = {row["recipe_code"]: row["qty_on_hand"] for row in json_objects(stock.json())}
    # Exactly one kg went out either way: the refusal wrote nothing.
    assert left["LACTATING_60_40"] == pytest.approx(49.0)


async def test_a_correction_to_a_doe_bucket_with_a_drifted_spelling_needs_the_acknowledgement(
    client: httpx.AsyncClient,
) -> None:
    """The replacement path reads the same rule: 'Ammonium-chloride' in the
    lactating mix, an entry corrected to the late-pregnancy pen is refused
    (and the entry stays as it was) until the replacement is acknowledged."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "LACTATING_60_40", batch_kg=50.0)
    first = await dispense(
        client, headers, bucket="MALE_KIDS", recipe_code="LACTATING_60_40", qty_kg=4.0
    )
    assert first.status_code == 201, first.text
    record_id = json_int(first.json()["id"])
    await _rewrite_recipe("LACTATING_60_40", _lactating_with("Ammonium-chloride"))
    replacement: dict[str, Any] = {
        "bucket": "PREGNANCY_LATE",
        "shift": "MORNING",
        "recipe_code": "LACTATING_60_40",
        "qty_kg": 4.0,
    }
    refused = await client.post(
        f"/api/feeding/records/{record_id}/void",
        json={"reason": "Wrong pen", "replacement": replacement},
        headers=headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    history = await client.get("/api/feeding/records", headers=headers)
    assert history.status_code == 200, history.text
    rows = {json_int(row["id"]): row for row in json_objects(history.json()["records"])}
    assert set(rows) == {record_id}
    assert rows[record_id]["voided_at"] is None
    assert rows[record_id]["bucket"] == "MALE_KIDS"

    accepted = await client.post(
        f"/api/feeding/records/{record_id}/void",
        json={
            "reason": "Wrong pen",
            "replacement": {**replacement, "acidifier_acknowledged": True},
        },
        headers=headers,
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["voided"]["id"] == record_id
    assert body["replacement"]["bucket"] == "PREGNANCY_LATE"


# ---------------------------------------------------------------------------
# 3. The seeded per-head default, indexed directly
# ---------------------------------------------------------------------------
_EVERY_BUCKET: list[tuple[str, str, int]] = [
    (Bucket.QUARANTINE.value, "F", 700),
    (Bucket.FOUNDATION.value, "F", 700),
    (Bucket.BREEDING.value, "F", 700),
    (Bucket.PREGNANCY_EARLY.value, "F", 700),
    (Bucket.PREGNANCY_LATE.value, "F", 700),
    (Bucket.DELIVERY.value, "F", 700),
    (Bucket.RECOVERY.value, "F", 700),
    (Bucket.RESTING.value, "F", 700),
    (Bucket.MALE_KIDS.value, "M", 120),
    (Bucket.FEMALE_KIDS.value, "F", 120),
]


async def test_a_farm_with_an_unweighed_animal_in_every_bucket_plans_each_at_its_default(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    assert {
        code.value: kg for code, _n, _w, _e, kg in BUCKET_DEFINITIONS
    } == GOAT_BUCKET_KG_PER_HEAD
    async with get_sessionmaker()() as db:
        db.add_all(
            _orm_animal(farm_id, f"ALL-{bucket}", sex=sex, bucket=bucket, dob_days=age)
            for bucket, sex, age in _EVERY_BUCKET
        )
        await db.commit()
    plan = await get_plan(client, headers)
    lines = json_objects(plan["lines"])
    assert {line["bucket"] for line in lines} == {bucket.value for bucket in Bucket}
    for line in lines:
        bucket = str(line["bucket"])
        recipe = str(line["recipe_code"])
        assert line["basis"] == "flat", line
        assert line["mean_weight_kg"] is None, line
        assert line["kg_per_head"] == pytest.approx(seeded_flat_kg(bucket, recipe)), line
        assert line["automatic_kg_per_head"] == line["kg_per_head"], line


async def test_a_bucket_without_a_seeded_default_fails_loudly(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With FOUNDATION's default gone from both the table and the seeded
    definitions, planning a FOUNDATION animal raises instead of quietly
    feeding it 1.2 kg (the pre-fix fallback)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    monkeypatch.setattr(
        feeding_service,
        "GOAT_BUCKET_KG_PER_HEAD",
        {
            code: kg
            for code, kg in GOAT_BUCKET_KG_PER_HEAD.items()
            if code != Bucket.FOUNDATION.value
        },
    )
    async with get_sessionmaker()() as db:
        db.add(_orm_animal(farm_id, "NO-DEFAULT", sex="F", bucket="FOUNDATION", dob_days=700))
        await db.execute(
            delete(BucketDefinition).where(BucketDefinition.code == Bucket.FOUNDATION.value)
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        with pytest.raises(KeyError, match="FOUNDATION"):
            await feeding_plan_with_rations(db, farm, today())


# ---------------------------------------------------------------------------
# 4. POST /api/feeding/settings: the description and what it does
# ---------------------------------------------------------------------------
def test_the_settings_description_names_every_non_creep_line_not_adults() -> None:
    operation = app.openapi()["paths"]["/api/feeding/settings"]["post"]
    description = str(operation["description"])
    assert "adult" not in description.casefold()
    assert "not on creep feed" in description
    assert "weaned" in description
    assert "creep feed keeps" in description
    committed = (REPO_ROOT / "shared" / "openapi.json").read_text(encoding="utf-8")
    assert "of one bucket's adult animals" not in committed
    assert "every adult plan line" not in committed


async def test_a_fixed_ration_applies_to_weaned_kids_and_adults_but_never_to_creep(
    client: httpx.AsyncClient,
) -> None:
    """What the reworded description promises: MALE_KIDS' grower (70 days,
    LACTATING mix) and finisher (120 days) lines both take the fixed kg, as do
    a weaned FEMALE_KIDS kid and the RECOVERY doe; her 30-day kid's creep line
    keeps its age-band allowance; a breeding buck gets the amount plus his
    supplement."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        dam = _orm_animal(farm_id, "FIX-DAM", sex="F", bucket="RECOVERY", dob_days=900)
        db.add(dam)
        await db.flush()
        db.add_all(
            [
                _orm_animal(
                    farm_id, "FIX-KID30", sex="F", bucket="RECOVERY", dob_days=30, dam_id=dam.id
                ),
                _orm_animal(farm_id, "FIX-MK70", sex="M", bucket="MALE_KIDS", dob_days=70),
                _orm_animal(farm_id, "FIX-MK120", sex="M", bucket="MALE_KIDS", dob_days=120),
                _orm_animal(farm_id, "FIX-FK70", sex="F", bucket="FEMALE_KIDS", dob_days=70),
                _orm_animal(farm_id, "FIX-BUCK", sex="M", bucket="BREEDING", dob_days=900),
            ]
        )
        await db.commit()
    before = {
        (line["bucket"], line["recipe_code"]): line
        for line in json_objects((await get_plan(client, headers))["lines"])
    }
    for bucket in ("RECOVERY", "MALE_KIDS", "FEMALE_KIDS", "BREEDING"):
        resp = await client.post(
            "/api/feeding/settings",
            json={"bucket": bucket, "daily_kg_per_head": 1.4},
            headers=headers,
        )
        assert resp.status_code == 204, resp.text
    after = {
        (line["bucket"], line["recipe_code"]): line
        for line in json_objects((await get_plan(client, headers))["lines"])
    }
    for key in (
        ("RECOVERY", "LACTATING_60_40"),
        ("MALE_KIDS", "LACTATING_60_40"),
        ("MALE_KIDS", "FATTENING_50_50"),
        ("FEMALE_KIDS", "LACTATING_60_40"),
    ):
        assert after[key]["kg_per_head"] == pytest.approx(1.4), key
        assert after[key]["setting_source"] == "override", key
    creep = after[("RECOVERY", "CREEP")]
    assert creep["kg_per_head"] == before[("RECOVERY", "CREEP")]["kg_per_head"]
    assert creep["setting_source"] == "default"
    buck = after[("BREEDING", "MAINTENANCE_75_25")]
    assert buck["supplement_kg"] is not None
    assert buck["kg_per_head"] == pytest.approx(1.4 + float(buck["supplement_kg"]))


# ---------------------------------------------------------------------------
# 5. The plan behind the "Now automatic" copy
# ---------------------------------------------------------------------------
def _bucket_lines(lines: list[JsonObject], bucket: str) -> list[JsonObject]:
    return [line for line in lines if line["bucket"] == bucket]


async def test_a_weighed_suckling_kid_or_orphan_leaves_no_weighed_line(
    client: httpx.AsyncClient,
) -> None:
    """RECOVERY: an unweighed doe and her weighed 30-day kid. FOUNDATION: a
    weighed 30-day orphan eating from the adult line. Neither weight prices a
    line, so the page reads "No animal 60 days or older has been weighed here
    yet" (feeding-fu-04; feeding-fu-02's "No weighed adult or weaned animal
    here yet") — true, where the old "No animal here has a recorded weight"
    was false.
    A weighed 70-day weaned kid in FEMALE_KIDS does price its line."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        dam = _orm_animal(farm_id, "AUTO-DAM", sex="F", bucket="RECOVERY", dob_days=900)
        db.add(dam)
        await db.flush()
        kid = _orm_animal(
            farm_id, "AUTO-KID", sex="F", bucket="RECOVERY", dob_days=30, dam_id=dam.id
        )
        orphan = _orm_animal(farm_id, "AUTO-ORPHAN", sex="F", bucket="FOUNDATION", dob_days=30)
        weaned = _orm_animal(farm_id, "AUTO-WEANED", sex="F", bucket="FEMALE_KIDS", dob_days=70)
        db.add_all([kid, orphan, weaned])
        await db.flush()
        db.add_all(
            [
                WeightRecord(farm_id=farm_id, animal_id=kid.id, date=today(), weight_kg=6.5),
                WeightRecord(
                    farm_id=farm_id,
                    animal_id=orphan.id,
                    date=today() - timedelta(days=1),
                    weight_kg=6.0,
                ),
                WeightRecord(farm_id=farm_id, animal_id=weaned.id, date=today(), weight_kg=14.0),
            ]
        )
        await db.commit()
    lines = json_objects((await get_plan(client, headers))["lines"])
    recovery = _bucket_lines(lines, "RECOVERY")
    assert {line["recipe_code"] for line in recovery} == {"LACTATING_60_40", "CREEP"}
    assert all(line["mean_weight_kg"] is None for line in recovery), recovery
    foundation = _bucket_lines(lines, "FOUNDATION")
    assert [line["heads"] for line in foundation] == [1]
    assert foundation[0]["mean_weight_kg"] is None
    assert foundation[0]["basis"] == "flat"
    female_kids = _bucket_lines(lines, "FEMALE_KIDS")
    assert [line["mean_weight_kg"] for line in female_kids] == [14.0]
    assert female_kids[0]["basis"] == "weight"


# ---------------------------------------------------------------------------
# 9. docs/domain.md states the intake range the code has
# ---------------------------------------------------------------------------
def test_domain_doc_states_the_dmi_range_of_bucket_dmi_pct_bw() -> None:
    doc = (REPO_ROOT / "docs" / "domain.md").read_text(encoding="utf-8")
    low = min(BUCKET_DMI_PCT_BW.values())
    high = max(BUCKET_DMI_PCT_BW.values())
    assert (low, high) == (3.0, 4.0)
    assert "dry-matter intake (3.0–4% of body weight by class" in doc
    assert "2.5–4% of body weight" not in doc
    assert len(BUCKET_DMI_PCT_BW) == len(Bucket)
