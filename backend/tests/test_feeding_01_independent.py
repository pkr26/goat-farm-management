"""Independent verification of feeding-01: rations are planned on dry matter.

Findings be-feeding-purchases-1, be-platform-1 and domain-osmanabadi-telangana-2:
the live plan applied dry-matter intake (DMI) % of body weight to the wet,
as-fed TMR, so weighing a pen cut its ration to 50-70% of need.

Every expectation here is derived from first principles and the plan's own
numbers, not from the code under test: an independent category DM table, the
plan's DMI table and reference weights, the seeded recipe compositions read
as data, and an exact rational (Fraction) re-implementation of
"DM = weight x DMI%, as fed = DM / recipe DM, clamp [0.5x, 2x] the seeded
default in this recipe's kg, round half up to 0.05 kg".
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from fractions import Fraction
from typing import Any

import asyncpg
import httpx
import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import delete, select

from app.db import get_engine, get_sessionmaker
from app.models import BucketMove, Farm, FeedRecipe, FeedRecipeLine, WeightRecord
from app.models.enums import IngredientCategory
from app.models.feed_rules import (
    BUCKET_DMI_PCT_BW,
    BUCKET_PRIMARY_RECIPE,
    BUCKET_REFERENCE_WEIGHT_KG,
    DRY_ROUGHAGE,
    GOAT_BUCKET_KG_PER_HEAD,
    INGREDIENT_CATEGORY_DM_FRACTION,
    SEEDED_RECIPE_DM_FRACTION,
    dm_scaled_as_fed_kg,
    seeded_flat_kg,
)
from app.seed import BUCKET_DEFINITIONS, FEED_RECIPES
from app.services.feeding import feeding_plan
from app.simulation.daily_ops import (
    DAILY_OPS_MODEL_VERSION,
    AnimalStartSpec,
    DailyOpsInput,
    DailyOpsParams,
    run_daily_ops,
)
from app.utils import today

from .conftest import BACKEND_DIR, TEST_DIRECT_URL, owner_with_farm, provisioned_worker_login
from .test_feeding_extended import (
    _orm_animal,
    dispense,
    get_plan,
    make_animal,
    stock_dry_roughage,
    worker_headers,
)
from .type_helpers import JsonObject, json_objects

# ---------------------------------------------------------------------------
# Independent reference values (from the plan text and book DM contents)
# ---------------------------------------------------------------------------
CATEGORY_DM = {
    "ROUGHAGE_WET": Fraction(25, 100),  # fresh Super Napier
    "ROUGHAGE_DRY": Fraction(88, 100),  # jowar stover
    "CONCENTRATE": Fraction(90, 100),
}
STOVER_DM = CATEGORY_DM["ROUGHAGE_DRY"]
# Plan section (1): ICAR-aligned DMI, % BW/day.
PLAN_DMI_PCT = {
    "QUARANTINE": Fraction(3),
    "FOUNDATION": Fraction(7, 2),
    "BREEDING": Fraction(3),
    "PREGNANCY_EARLY": Fraction(3),
    "PREGNANCY_LATE": Fraction(7, 2),
    "DELIVERY": Fraction(7, 2),
    "RECOVERY": Fraction(4),
    "RESTING": Fraction(3),
    "MALE_KIDS": Fraction(7, 2),
    "FEMALE_KIDS": Fraction(7, 2),
}
# Plan section (2): reference weights 25/20/30/32/34/35/31/30/17/14 kg.
PLAN_REFERENCE_KG = {
    "QUARANTINE": 25,
    "FOUNDATION": 20,
    "BREEDING": 30,
    "PREGNANCY_EARLY": 32,
    "PREGNANCY_LATE": 34,
    "DELIVERY": 35,
    "RECOVERY": 31,
    "RESTING": 30,
    "MALE_KIDS": 17,
    "FEMALE_KIDS": 14,
}
# Plan section (2): the proposed seeded flat defaults.
PLAN_DEFAULT_KG = {
    "QUARANTINE": Fraction(125, 100),
    "FOUNDATION": Fraction(105, 100),
    "BREEDING": Fraction(150, 100),
    "PREGNANCY_EARLY": Fraction(160, 100),
    "PREGNANCY_LATE": Fraction(180, 100),
    "DELIVERY": Fraction(185, 100),
    "RECOVERY": Fraction(190, 100),
    "RESTING": Fraction(150, 100),
    "MALE_KIDS": Fraction(85, 100),
    "FEMALE_KIDS": Fraction(75, 100),
}
OLD_SEEDED_KG = {
    "QUARANTINE": 1.1,
    "FOUNDATION": 1.2,
    "BREEDING": 1.2,
    "PREGNANCY_EARLY": 1.2,
    "PREGNANCY_LATE": 1.4,
    "DELIVERY": 1.5,
    "RECOVERY": 1.5,
    "RESTING": 1.2,
    "MALE_KIDS": 1.0,
    "FEMALE_KIDS": 1.0,
}
# The primary recipe each bucket is fed for most of its stay (feed_rules
# BUCKET_ALLOCATION_REFERENCE) and every other recipe it can be fed.
PRIMARY_RECIPE = {
    "QUARANTINE": "MAINTENANCE_75_25",
    "FOUNDATION": "LACTATING_60_40",
    "BREEDING": "MAINTENANCE_75_25",
    "PREGNANCY_EARLY": "MAINTENANCE_75_25",
    "PREGNANCY_LATE": "LACTATING_60_40",
    "DELIVERY": "LACTATING_60_40",
    "RECOVERY": "LACTATING_60_40",
    "RESTING": "MAINTENANCE_75_25",
    "MALE_KIDS": "FATTENING_50_50",
    "FEMALE_KIDS": "LACTATING_60_40",
}
SECONDARY_RECIPES = {
    "QUARANTINE": [DRY_ROUGHAGE],
    "RESTING": ["FLUSH_70_30"],
    "MALE_KIDS": ["LACTATING_60_40"],
}
STEP = Fraction(5, 100)
PRE_DM_MIGRATION_REVISION = "ff6a7b8c9d01"
DM_MIGRATION_REVISION = "a2d4f6b8c0e1"
# feeding-02's bucket ration revision (c5e7a9b1d3f4) chains after
# DM_MIGRATION_REVISION, feeding-03's recipe revision (d3f5a7c9e1b2) after it,
# and later clusters' revisions after that. Resolved from the script
# directory, not hand-pinned, so a later revision does not stale this test.
_HEADS = ScriptDirectory(str(BACKEND_DIR / "alembic")).get_heads()
assert len(_HEADS) == 1, f"migration chain has multiple heads: {_HEADS}"
HEAD_REVISION = _HEADS[0]


def _seed_recipe_dm() -> dict[str, Fraction]:
    """DM fraction of each seeded recipe, from its composition as data."""
    fractions: dict[str, Fraction] = {DRY_ROUGHAGE: STOVER_DM}
    for code, _name, _description, lines in FEED_RECIPES:
        total = sum((Fraction(str(kg)) for _ing, kg, _cat in lines), Fraction(0))
        dm = sum(
            (Fraction(str(kg)) * CATEGORY_DM[cat] for _ing, kg, cat in lines),
            Fraction(0),
        )
        fractions[code] = dm / total
    return fractions


RECIPE_DM = _seed_recipe_dm()


def _grid(kg: Fraction) -> Fraction:
    """Round a positive kg half up onto the 0.05 kg grid."""
    steps = kg / STEP
    whole = steps.numerator // steps.denominator
    if steps - whole >= Fraction(1, 2):
        whole += 1
    return whole * STEP


def _anchor(bucket: str, recipe: str) -> Fraction:
    """The seeded default re-expressed in ``recipe``'s as-fed kg (equal DM)."""
    return PLAN_DEFAULT_KG[bucket] * RECIPE_DM[PRIMARY_RECIPE[bucket]] / RECIPE_DM[recipe]


def _expected_weighed_kg(bucket: str, recipe: str, weight: float) -> Fraction:
    dm_kg = Fraction(str(weight)) * PLAN_DMI_PCT[bucket] / 100
    as_fed = dm_kg / RECIPE_DM[recipe]
    anchor = _anchor(bucket, recipe)
    return _grid(min(max(as_fed, anchor / 2), anchor * 2))


def _expected_flat_kg(bucket: str, recipe: str) -> Fraction:
    if recipe == PRIMARY_RECIPE[bucket]:
        return PLAN_DEFAULT_KG[bucket]
    return _grid(_anchor(bucket, recipe))


def _line(lines: list[JsonObject], bucket: str, recipe: str, segment: str = "") -> JsonObject:
    matches = [
        line
        for line in lines
        if line["bucket"] == bucket
        and line["recipe_code"] == recipe
        and (not segment or line["segment"] == segment)
    ]
    assert len(matches) == 1, (bucket, recipe, segment, lines)
    return matches[0]


async def _plan_lines(client: httpx.AsyncClient, headers: dict[str, str]) -> list[JsonObject]:
    return json_objects((await get_plan(client, headers))["lines"])


async def _save_setting(
    client: httpx.AsyncClient, headers: dict[str, str], bucket: str, kg: float
) -> None:
    resp = await client.post(
        "/api/feeding/settings",
        json={"bucket": bucket, "daily_kg_per_head": kg},
        headers=headers,
    )
    assert resp.status_code == 204, resp.text


async def _farm_plan(farm_id: int, ref: date | None = None) -> list[dict[str, Any]]:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await feeding_plan(db, farm, ref or today())


# ---------------------------------------------------------------------------
# Pure rules: the plan's numbers, recomputed independently
# ---------------------------------------------------------------------------
def test_plan_tables_are_the_ones_the_plan_specifies() -> None:
    """DMI %, reference weights, primary recipes and per-category DM are the
    plan's (sign-off pending); the seeded recipe DM table equals the seed
    composition at the book DM contents."""
    assert {k: Fraction(str(v)) for k, v in BUCKET_DMI_PCT_BW.items()} == PLAN_DMI_PCT
    assert {k: Fraction(str(v)) for k, v in BUCKET_REFERENCE_WEIGHT_KG.items()} == {
        k: Fraction(v) for k, v in PLAN_REFERENCE_KG.items()
    }
    assert BUCKET_PRIMARY_RECIPE == PRIMARY_RECIPE
    assert {
        category: Fraction(str(value))
        for category, value in INGREDIENT_CATEGORY_DM_FRACTION.items()
    } == CATEGORY_DM
    assert {c.value for c in IngredientCategory} == set(CATEGORY_DM)
    for code, fraction in SEEDED_RECIPE_DM_FRACTION.items():
        assert Fraction(str(fraction)) == RECIPE_DM[code], code
    # Plan "Tests" bullet: MAINTENANCE 0.6015, FLUSH 0.6214, LACTATING 0.6612,
    # FATTENING 0.7010, CREEP 0.90.
    assert RECIPE_DM["MAINTENANCE_75_25"] == Fraction("0.6015")
    assert RECIPE_DM["FLUSH_70_30"] == Fraction("0.6214")
    assert RECIPE_DM["LACTATING_60_40"] == Fraction("0.6612")
    assert RECIPE_DM["FATTENING_50_50"] == Fraction("0.7010")
    assert RECIPE_DM["CREEP"] == Fraction("0.90")


@pytest.mark.parametrize("bucket", sorted(PLAN_DEFAULT_KG))
def test_seeded_default_is_reference_weight_dmi_over_primary_recipe_dm(bucket: str) -> None:
    """Recompute each of the 10 re-derived defaults from the formula and check
    the seeded row, the feed_rules mirror and the plan's proposal agree."""
    derived = _grid(
        PLAN_REFERENCE_KG[bucket] * PLAN_DMI_PCT[bucket] / 100 / RECIPE_DM[PRIMARY_RECIPE[bucket]]
    )
    assert derived == PLAN_DEFAULT_KG[bucket], (bucket, float(derived))
    assert Fraction(str(GOAT_BUCKET_KG_PER_HEAD[bucket])) == derived
    seeded = {code.value: kg for code, _name, _who, _exit, kg in BUCKET_DEFINITIONS}
    assert Fraction(str(seeded[bucket])) == derived


@pytest.mark.parametrize("bucket", sorted(PLAN_DEFAULT_KG))
def test_weighing_at_the_reference_weight_never_changes_the_ration(bucket: str) -> None:
    """The root defect: scaled equalled flat only at 36.7-40 kg, so weighing a
    typical Osmanabadi animal always lowered its ration. On the DM basis a
    weighed animal at the reference weight gets exactly the seeded default."""
    recipe = PRIMARY_RECIPE[bucket]
    weighed = dm_scaled_as_fed_kg(
        float(PLAN_REFERENCE_KG[bucket]),
        BUCKET_DMI_PCT_BW[bucket],
        SEEDED_RECIPE_DM_FRACTION[recipe],
        GOAT_BUCKET_KG_PER_HEAD[bucket],
    )
    assert Fraction(str(weighed)) == PLAN_DEFAULT_KG[bucket]


def _bucket_recipes() -> list[tuple[str, str]]:
    pairs = [(bucket, PRIMARY_RECIPE[bucket]) for bucket in sorted(PRIMARY_RECIPE)]
    pairs += [
        (bucket, recipe) for bucket, recipes in SECONDARY_RECIPES.items() for recipe in recipes
    ]
    return pairs


@pytest.mark.parametrize(("bucket", "recipe"), _bucket_recipes())
def test_weighed_ration_meets_dmi_within_half_a_step_across_the_weight_range(
    bucket: str, recipe: str
) -> None:
    """Every weight from 0.5 kg to 120 kg (0.25 kg steps): the pure rule
    equals the independent rational model, lies on the 0.05 kg grid, never
    falls as weight rises, and inside the clamp delivers weight x DMI% of dry
    matter within half a 0.05 kg step of this recipe."""
    previous = Fraction(0)
    anchor = _anchor(bucket, recipe)
    for quarter_kg in range(2, 481):
        weight = quarter_kg / 4
        got = Fraction(
            str(
                dm_scaled_as_fed_kg(
                    weight,
                    BUCKET_DMI_PCT_BW[bucket],
                    SEEDED_RECIPE_DM_FRACTION[recipe],
                    # The service anchors a secondary recipe on the seeded default
                    # carried over at equal DM, unrounded.
                    float(anchor)
                    if recipe != PRIMARY_RECIPE[bucket]
                    else GOAT_BUCKET_KG_PER_HEAD[bucket],
                )
            )
        )
        assert got == _expected_weighed_kg(bucket, recipe, weight), (weight, float(got))
        assert got % STEP == 0, (weight, float(got))
        assert got >= previous, (weight, float(got), float(previous))
        previous = got
        target = Fraction(str(weight)) * PLAN_DMI_PCT[bucket] / 100
        unclamped = target / RECIPE_DM[recipe]
        if anchor / 2 <= unclamped <= anchor * 2:
            offered = got * RECIPE_DM[recipe]
            assert abs(offered - target) <= STEP / 2 * RECIPE_DM[recipe], (weight, float(got))


@pytest.mark.parametrize(
    ("bucket", "recipe"),
    [(bucket, recipe) for bucket, recipes in SECONDARY_RECIPES.items() for recipe in recipes],
)
def test_secondary_recipe_default_carries_the_primary_defaults_dry_matter(
    bucket: str, recipe: str
) -> None:
    """Quarantine stover, the RESTING flush and the frame-builder kids' 60:40
    get the same DM as the bucket default, re-expressed in their own kg."""
    flat = Fraction(str(seeded_flat_kg(bucket, recipe)))
    assert flat == _expected_flat_kg(bucket, recipe)
    primary_dm = PLAN_DEFAULT_KG[bucket] * RECIPE_DM[PRIMARY_RECIPE[bucket]]
    assert abs(flat * RECIPE_DM[recipe] - primary_dm) <= STEP / 2 * RECIPE_DM[recipe]


def test_quarantine_stover_default_is_not_below_the_transport_minimum() -> None:
    """seed.py calls the quarantine ration the floor for transported stock:
    a 25 kg arrival's 0.75 kg DM. Days 1-3 stover carries that DM, not less
    (the finding's 0.75 kg as fed of stover was only 0.66 kg DM)."""
    stover = Fraction(str(seeded_flat_kg("QUARANTINE", DRY_ROUGHAGE)))
    assert stover == Fraction("0.85")
    assert stover * STOVER_DM >= Fraction("0.74")


# ---------------------------------------------------------------------------
# End to end through the API: the findings' own failure scenarios
# ---------------------------------------------------------------------------
async def test_purchase_with_individual_arrival_weights_plans_dm_from_their_mean(
    client: httpx.AsyncClient,
) -> None:
    """be-feeding-purchases-1 with per-head arrival weights (22-28 kg, mean
    25): the stover days plan 0.85 kg (0.75 kg DM) and day 3 on the 75:25 TMR
    plans 1.25 kg, never the old 0.75 kg as fed. A farm setting typed for the
    bucket does not cap or floor the automatic amount of a weighed batch (since
    feeding-02 it fixes the pen's amount explicitly instead)."""
    headers = await owner_with_farm(client)
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": today().isoformat(),
            "count": 4,
            "sex": "F",
            "avg_age_months": 7,
            "individual_weights_kg": [22.0, 24.0, 26.0, 28.0],
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    stover = _line(await _plan_lines(client, headers), "QUARANTINE", DRY_ROUGHAGE)
    assert stover["heads"] == 4
    assert stover["basis"] == "weight"
    assert stover["mean_weight_kg"] == pytest.approx(25.0)
    assert Fraction(str(stover["kg_per_head"])) == Fraction("0.85")
    assert stover["daily_kg"] == pytest.approx(3.4)
    assert sum(shift["kg"] for shift in stover["shifts"]) == pytest.approx(3.4)
    assert stover["dmi_target_kg_per_head"] == pytest.approx(0.75)
    assert stover["dm_kg_per_head"] == pytest.approx(0.748, abs=0.001)
    assert stover["recipe_dm_pct"] == pytest.approx(88.0)

    # feeding-02: a farm setting is an explicit fixed amount for the pen; the
    # automatic (DM) amount it replaces is never capped or floored by it.
    for setting in (0.4, 0.6, 5.0):
        await _save_setting(client, headers, "QUARANTINE", setting)
        again = _line(await _plan_lines(client, headers), "QUARANTINE", DRY_ROUGHAGE)
        assert again["kg_per_head"] == pytest.approx(setting)
        assert again["automatic_kg_per_head"] == pytest.approx(0.85), setting
    resp = await client.delete("/api/feeding/settings/QUARANTINE", headers=headers)
    assert resp.status_code == 204, resp.text

    # Back-date the arrival three days: the TMR line, same mean.
    async with get_sessionmaker()() as db:
        moves = (
            await db.execute(
                select(BucketMove).where(BucketMove.farm_id == int(headers["X-Farm-Id"]))
            )
        ).scalars()
        for move in moves:
            move.effective_date = today() - timedelta(days=3)
        await db.commit()
    tmr = _line(await _plan_lines(client, headers), "QUARANTINE", "MAINTENANCE_75_25")
    assert (tmr["heads"], tmr["basis"]) == (4, "weight")
    assert Fraction(str(tmr["kg_per_head"])) == Fraction("1.25")
    assert tmr["dm_kg_per_head"] == pytest.approx(0.752, abs=0.001)


async def test_the_be_platform_breeding_doe_gets_her_full_dry_matter_by_ingredient(
    client: httpx.AsyncClient,
) -> None:
    """be-platform-1: a weighed 30 kg BREEDING doe was planned 0.90 kg of
    75:25 = 0.40 kg Napier + 0.27 kg stover + 0.23 kg concentrate = 0.54 kg
    DM. The plan's kg x the configured recipe's lines now yield 0.90 kg DM."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "PLATFORM-DOE", weight_kg=30.0)
    line = _line(await _plan_lines(client, headers), "BREEDING", "MAINTENANCE_75_25")
    kg = Fraction(str(line["kg_per_head"]))
    assert kg == Fraction("1.5")
    recipes = (await client.get("/api/feeding/recipes", headers=headers)).json()["recipes"]
    maintenance = next(r for r in recipes if r["code"] == "MAINTENANCE_75_25")
    by_category: dict[str, Fraction] = {}
    for recipe_line in maintenance["lines"]:
        share = Fraction(str(recipe_line["kg_per_100kg"])) / 100
        by_category[recipe_line["category"]] = (
            by_category.get(recipe_line["category"], Fraction(0)) + kg * share
        )
    dry_matter = sum(
        (qty * CATEGORY_DM[category] for category, qty in by_category.items()), Fraction(0)
    )
    assert float(by_category["ROUGHAGE_WET"]) == pytest.approx(0.675)
    assert float(by_category["ROUGHAGE_DRY"]) == pytest.approx(0.45)
    assert float(by_category["CONCENTRATE"]) == pytest.approx(0.375)
    assert float(dry_matter) == pytest.approx(0.90, abs=0.01)
    assert line["dm_kg_per_head"] == pytest.approx(float(dry_matter), abs=0.001)


async def test_monthly_weighing_round_raises_not_cuts_the_two_finding_pens(
    client: httpx.AsyncClient,
) -> None:
    """domain-osmanabadi-telangana-2: 40 BREEDING does (mean 30 kg) fell from
    48 kg to 36 kg of TMR, and 60 male fatteners (mean 20 kg) from 1.0 to
    0.65 kg each. Mixed weights around those means, plan read via the API:
    40 x 1.50 = 60 kg and 60 x 1.00 = 60 kg, each at its DMI target."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        herd = [
            (f"ROUND-DOE-{index}", "F", "BREEDING", 900, 27.0 if index % 2 else 33.0)
            for index in range(40)
        ] + [
            (f"ROUND-MK-{index}", "M", "MALE_KIDS", 200, 18.0 if index % 2 else 22.0)
            for index in range(60)
        ]
        animals = []
        for tag, sex, bucket, dob_days, _weight in herd:
            animal = _orm_animal(farm_id, tag, sex=sex, bucket=bucket, dob_days=dob_days)
            db.add(animal)
            animals.append(animal)
        await db.flush()
        # Before the round: an unweighed male pen gets the seeded 0.85 kg.
        db.add_all(
            WeightRecord(
                farm_id=farm_id,
                animal_id=animal.id,
                date=today() - timedelta(days=1),
                weight_kg=entry[4],
            )
            for animal, entry in zip(animals, herd, strict=True)
            if entry[2] == "BREEDING"
        )
        await db.commit()
        male_ids = [a.id for a, e in zip(animals, herd, strict=True) if e[2] == "MALE_KIDS"]
        male_weights = [e[4] for e in herd if e[2] == "MALE_KIDS"]
    before = _line(await _plan_lines(client, headers), "MALE_KIDS", "FATTENING_50_50")
    assert (before["basis"], before["kg_per_head"]) == ("flat", 0.85)

    async with get_sessionmaker()() as db:
        db.add_all(
            WeightRecord(farm_id=farm_id, animal_id=animal_id, date=today(), weight_kg=weight)
            for animal_id, weight in zip(male_ids, male_weights, strict=True)
        )
        await db.commit()
    lines = await _plan_lines(client, headers)
    does = _line(lines, "BREEDING", "MAINTENANCE_75_25")
    assert (does["heads"], does["basis"], does["mean_weight_kg"]) == (40, "weight", 30.0)
    assert does["kg_per_head"] == pytest.approx(1.5)
    assert does["daily_kg"] == pytest.approx(60.0)
    assert does["dmi_target_kg_per_head"] == pytest.approx(0.9)
    males = _line(lines, "MALE_KIDS", "FATTENING_50_50")
    assert (males["heads"], males["basis"], males["mean_weight_kg"]) == (60, "weight", 20.0)
    assert males["kg_per_head"] == pytest.approx(1.0)
    assert males["daily_kg"] == pytest.approx(60.0)
    assert males["dm_kg_per_head"] == pytest.approx(0.701, abs=0.001)
    # 0.70 kg DM target = 3.5% of 20 kg; the old 0.46 kg was 2.3%.
    assert males["dmi_target_kg_per_head"] == pytest.approx(0.7)


@pytest.mark.parametrize(
    ("tag", "bucket", "sex", "dob_days", "weight"),
    [
        ("NB-FOUND-LIGHT", "FOUNDATION", "F", 300, 16.0),
        ("NB-FOUND-HEAVY", "FOUNDATION", "F", 400, 27.5),
        ("NB-BREED-HEAVY", "BREEDING", "F", 1200, 41.0),
        ("NB-BREED-MIN", "BREEDING", "F", 800, 22.0),
        ("NB-PE", "PREGNANCY_EARLY", "F", 900, 28.0),
        ("NB-PL", "PREGNANCY_LATE", "F", 900, 38.0),
        ("NB-DEL", "DELIVERY", "F", 900, 29.0),
        ("NB-REC", "RECOVERY", "F", 900, 36.0),
        ("NB-MK-FAT", "MALE_KIDS", "M", 220, 24.0),
        ("NB-FK", "FEMALE_KIDS", "F", 150, 11.0),
    ],
)
async def test_neighbouring_weights_in_every_bucket_follow_the_dm_formula(
    client: httpx.AsyncClient,
    tag: str,
    bucket: str,
    sex: str,
    dob_days: int,
    weight: float,
) -> None:
    """Away from the reference weights the plan still lands on the
    independent DM model, and the reported DM fields agree with it."""
    headers = await owner_with_farm(client)
    await make_animal(
        client, headers, tag, sex=sex, bucket=bucket, dob_days=dob_days, weight_kg=weight
    )
    recipe = PRIMARY_RECIPE[bucket]
    line = _line(await _plan_lines(client, headers), bucket, recipe)
    expected = _expected_weighed_kg(bucket, recipe, weight)
    assert line["basis"] == "weight"
    assert line["mean_weight_kg"] == pytest.approx(weight)
    assert Fraction(str(line["kg_per_head"])) == expected, (float(expected), line)
    assert line["dm_kg_per_head"] == pytest.approx(float(expected * RECIPE_DM[recipe]), abs=0.001)
    target = Fraction(str(weight)) * PLAN_DMI_PCT[bucket] / 100
    assert line["dmi_target_kg_per_head"] == pytest.approx(float(target), abs=0.001)


async def test_bucks_price_their_own_line_and_never_the_does(
    client: httpx.AsyncClient,
) -> None:
    """The BREEDING sex split: does and bucks each scale from their own mean
    (the old bucket-wide mean let a heavy buck lift the does and the does
    drag the buck). The buck line adds the +0.5 kg supplement on top of his
    DM-scaled ration; his DM includes the supplement, his target does not."""
    headers = await owner_with_farm(client)
    for index, weight in enumerate((28.0, 30.0, 32.0)):
        await make_animal(client, headers, f"SPLIT-DOE-{index}", weight_kg=weight)
    await make_animal(
        client, headers, "SPLIT-BUCK", sex="M", bucket="BREEDING", dob_days=1100, weight_kg=50.0
    )
    lines = await _plan_lines(client, headers)
    does = _line(lines, "BREEDING", "MAINTENANCE_75_25", "FEMALE")
    buck = _line(lines, "BREEDING", "MAINTENANCE_75_25", "MALE")
    assert (does["heads"], does["mean_weight_kg"]) == (3, 30.0)
    assert does["kg_per_head"] == pytest.approx(1.5)
    assert does["note"] is None
    # 50 kg x 3.0% = 1.50 kg DM / 0.6015 = 2.494 -> 2.50, + 0.5 supplement.
    assert (buck["heads"], buck["mean_weight_kg"]) == (1, 50.0)
    assert buck["kg_per_head"] == pytest.approx(3.0)
    assert buck["daily_kg"] == pytest.approx(3.0)
    assert buck["note"] == "includes 0.5 kg breeding-season supplement"
    assert buck["dm_kg_per_head"] == pytest.approx(3.0 * 0.6015, abs=0.001)
    assert buck["dmi_target_kg_per_head"] == pytest.approx(1.5)


async def test_each_quarantine_line_prices_only_its_own_arrivals(
    client: httpx.AsyncClient,
) -> None:
    """Two batches in quarantine at once: today's 20 kg arrivals on stover
    and a 32 kg batch on day 5 of the TMR. Each line is sized from its own
    mean, not a bucket-wide 26 kg."""
    headers = await owner_with_farm(client)
    for batch_date, weight in ((today() - timedelta(days=5), 32.0), (today(), 20.0)):
        resp = await client.post(
            "/api/purchases/new",
            json={
                "date": batch_date.isoformat(),
                "count": 2,
                "sex": "F",
                "avg_age_months": 7,
                "avg_weight_kg": weight,
            },
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
    lines = await _plan_lines(client, headers)
    stover = _line(lines, "QUARANTINE", DRY_ROUGHAGE)
    tmr = _line(lines, "QUARANTINE", "MAINTENANCE_75_25")
    assert (stover["heads"], stover["mean_weight_kg"]) == (2, 20.0)
    assert (tmr["heads"], tmr["mean_weight_kg"]) == (2, 32.0)
    # 20 kg x 3% = 0.60 kg DM / 0.88 = 0.682 -> 0.70 kg of stover.
    assert stover["kg_per_head"] == pytest.approx(0.7)
    # 32 kg x 3% = 0.96 kg DM / 0.6015 = 1.596 -> 1.60 kg of 75:25.
    assert tmr["kg_per_head"] == pytest.approx(1.6)


async def test_unweighed_heads_on_a_weighed_line_take_the_weighed_mean(
    client: httpx.AsyncClient,
) -> None:
    """Mixed line: only real scale readings form the mean, every head on the
    line is planned at it, and the line is weight-based."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "MIX-W1", bucket="FOUNDATION", dob_days=300, weight_kg=18.0)
    await make_animal(client, headers, "MIX-W2", bucket="FOUNDATION", dob_days=300, weight_kg=22.0)
    await make_animal(client, headers, "MIX-U1", bucket="FOUNDATION", dob_days=300)
    await make_animal(client, headers, "MIX-U2", bucket="FOUNDATION", dob_days=300)
    line = _line(await _plan_lines(client, headers), "FOUNDATION", "LACTATING_60_40")
    assert (line["heads"], line["basis"], line["mean_weight_kg"]) == (4, "weight", 20.0)
    assert line["kg_per_head"] == pytest.approx(1.05)
    assert line["daily_kg"] == pytest.approx(4.2)


async def test_the_latest_weighing_sets_the_mean_and_a_new_weight_moves_the_plan(
    client: httpx.AsyncClient,
) -> None:
    """Repeat reads are stable; recording a new weight re-plans the line from
    that latest reading (not an average of the history)."""
    headers = await owner_with_farm(client)
    animal = await make_animal(
        client, headers, "LATEST-FK", bucket="FEMALE_KIDS", dob_days=160, weight_kg=10.0
    )
    first = await _plan_lines(client, headers)
    assert first == await _plan_lines(client, headers)
    line = first[0]
    # 10 kg x 3.5% = 0.35 kg DM / 0.6612 = 0.529 -> 0.55 kg.
    assert (line["basis"], line["kg_per_head"]) == ("weight", 0.55)
    resp = await client.post(
        f"/api/animals/{animal['id']}/weight",
        json={"weight_kg": 16.0, "date": today().isoformat()},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    line = (await _plan_lines(client, headers))[0]
    assert line["mean_weight_kg"] == pytest.approx(16.0)
    # 16 kg x 3.5% = 0.56 kg DM / 0.6612 = 0.847 -> 0.85 kg.
    assert line["kg_per_head"] == pytest.approx(0.85)


async def test_recovery_doe_line_is_never_priced_by_her_weighed_creep_kids(
    client: httpx.AsyncClient,
) -> None:
    """On weaning day (age 60) the kids are still on creep: their weights must
    not pull the doe's lactating ration down (the per-line mean feeding-04
    builds on). 40 kg doe -> 1.60 kg DM / 0.6612 = 2.42 -> 2.40 kg."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        dam = _orm_animal(farm_id, "WEAN-DAM", sex="F", bucket="RECOVERY", dob_days=900)
        db.add(dam)
        await db.flush()
        kids = [
            _orm_animal(
                farm_id, f"WEAN-KID-{n}", sex="F", bucket="RECOVERY", dob_days=60, dam_id=dam.id
            )
            for n in range(2)
        ]
        db.add_all(kids)
        await db.flush()
        db.add(WeightRecord(farm_id=farm_id, animal_id=dam.id, date=today(), weight_kg=40.0))
        db.add_all(
            WeightRecord(farm_id=farm_id, animal_id=kid.id, date=today(), weight_kg=12.0)
            for kid in kids
        )
        await db.commit()
    lines = await _plan_lines(client, headers)
    doe = _line(lines, "RECOVERY", "LACTATING_60_40")
    creep = _line(lines, "RECOVERY", "CREEP")
    assert (doe["heads"], doe["basis"], doe["mean_weight_kg"]) == (1, "weight", 40.0)
    assert doe["kg_per_head"] == pytest.approx(2.4)
    assert doe["dmi_target_kg_per_head"] == pytest.approx(1.6)
    assert (creep["heads"], creep["basis"], creep["kg_per_head"]) == (2, "flat", 0.3)
    assert creep["mean_weight_kg"] is None
    assert creep["dmi_target_kg_per_head"] is None
    assert creep["dm_kg_per_head"] == pytest.approx(0.27, abs=0.001)


@pytest.mark.parametrize(
    ("bucket", "dob_days", "weight", "expected"),
    [
        # Implausibly light: floored at half the 1.05 kg default -> 0.525 -> 0.55.
        ("FOUNDATION", 300, 5.0, 0.55),
        # Implausibly heavy: capped at twice the 1.05 kg default.
        ("FOUNDATION", 600, 70.0, 2.1),
        # A heavy breeding doe is capped at 2 x 1.50 = 3.0 kg.
        ("BREEDING", 1500, 75.0, 3.0),
    ],
)
async def test_the_clamp_is_anchored_on_the_seeded_default_whatever_the_farm_setting(
    client: httpx.AsyncClient,
    bucket: str,
    dob_days: int,
    weight: float,
    expected: float,
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "CLAMP", bucket=bucket, dob_days=dob_days, weight_kg=weight)
    recipe = PRIMARY_RECIPE[bucket]
    assert float(_expected_weighed_kg(bucket, recipe, weight)) == pytest.approx(expected)
    for setting in (None, 0.3, 0.75, 4.0, 50.0):
        if setting is not None:
            await _save_setting(client, headers, bucket, setting)
        line = _line(await _plan_lines(client, headers), bucket, recipe)
        # feeding-02: the setting is the fixed amount; the automatic amount
        # (the clamped DM one) is never moved by it.
        assert line["automatic_kg_per_head"] == pytest.approx(expected), setting
        if setting is None:
            assert (line["basis"], line["kg_per_head"]) == ("weight", expected)
        else:
            assert (line["basis"], line["kg_per_head"]) == ("flat", setting)


async def test_an_unweighed_line_uses_the_farm_setting_and_a_weighed_one_ignores_it(
    client: httpx.AsyncClient,
) -> None:
    """Without a scale reading the farm's setting is the ration (as fed, DM
    reported from it). feeding-02: a weighed pen's setting is likewise its
    fixed ration, reported next to the automatic DM amount and the line's
    DMI target (here 0.3 kg as fed carries 0.198 kg DM against a 0.49 kg
    target: the below-need case the feeding page warns about)."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "SET-MK", sex="M", bucket="MALE_KIDS", dob_days=200)
    await make_animal(client, headers, "SET-FK", bucket="FEMALE_KIDS", dob_days=200, weight_kg=14.0)
    await _save_setting(client, headers, "MALE_KIDS", 1.1)
    await _save_setting(client, headers, "FEMALE_KIDS", 0.3)
    lines = await _plan_lines(client, headers)
    males = _line(lines, "MALE_KIDS", "FATTENING_50_50")
    assert (males["basis"], males["kg_per_head"]) == ("flat", 1.1)
    assert males["dm_kg_per_head"] == pytest.approx(1.1 * 0.701, abs=0.001)
    assert males["dmi_target_kg_per_head"] is None
    females = _line(lines, "FEMALE_KIDS", "LACTATING_60_40")
    # 14 kg x 3.5% = 0.49 kg DM / 0.6612 = 0.741 -> 0.75 kg (the seeded rate).
    assert (females["basis"], females["kg_per_head"]) == ("flat", 0.3)
    assert females["automatic_kg_per_head"] == pytest.approx(0.75)
    assert females["dmi_target_kg_per_head"] == pytest.approx(0.49)
    assert females["dm_kg_per_head"] == pytest.approx(0.3 * 0.6612, abs=0.001)


async def test_the_plan_reads_the_configured_recipe_composition_for_dry_matter(
    client: httpx.AsyncClient,
) -> None:
    """DM comes from the catalog's recipe lines (normalised by their own
    total), not from a frozen seed table: a 75:25 recomposed to 30 kg Napier
    + 30 kg concentrate (57.5% DM) re-sizes the weighed BREEDING line."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "RECIPE-DOE", weight_kg=30.0)
    async with get_sessionmaker()() as db:
        recipe_id = (
            await db.execute(select(FeedRecipe.id).where(FeedRecipe.code == "MAINTENANCE_75_25"))
        ).scalar_one()
        await db.execute(delete(FeedRecipeLine).where(FeedRecipeLine.recipe_id == recipe_id))
        db.add_all(
            [
                FeedRecipeLine(
                    recipe_id=recipe_id,
                    ingredient="Super Napier green fodder",
                    kg_per_100kg=30.0,
                    category=IngredientCategory.ROUGHAGE_WET.value,
                ),
                FeedRecipeLine(
                    recipe_id=recipe_id,
                    ingredient="Crushed maize",
                    kg_per_100kg=30.0,
                    category=IngredientCategory.CONCENTRATE.value,
                ),
            ]
        )
        await db.commit()
    line = _line(await _plan_lines(client, headers), "BREEDING", "MAINTENANCE_75_25")
    assert line["recipe_dm_pct"] == pytest.approx(57.5)
    # 0.90 kg DM / 0.575 = 1.565 -> 1.55 kg (inside [0.75, 3.0]).
    assert line["kg_per_head"] == pytest.approx(1.55)
    assert line["dm_kg_per_head"] == pytest.approx(1.55 * 0.575, abs=0.001)


async def test_every_line_reports_dm_fields_consistent_with_its_own_kg(
    client: httpx.AsyncClient,
) -> None:
    """A whole herd (weighed, unweighed, creep, buck, stover): dm_kg_per_head
    is kg_per_head x recipe DM (gram-rounded), recipe_dm_pct is the line
    recipe's DM, and only weighed lines carry a DMI target."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "ALL-DOE", weight_kg=31.0)
    await make_animal(
        client, headers, "ALL-BUCK", sex="M", bucket="BREEDING", dob_days=1100, weight_kg=46.0
    )
    await make_animal(client, headers, "ALL-FK", bucket="FEMALE_KIDS", dob_days=180)
    await make_animal(client, headers, "ALL-MK", sex="M", bucket="MALE_KIDS", dob_days=75)
    resp = await client.post(
        "/api/purchases/new",
        json={"date": today().isoformat(), "count": 1, "sex": "F", "avg_weight_kg": 23.0},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    async with get_sessionmaker()() as db:
        dam = _orm_animal(farm_id, "ALL-DAM", sex="F", bucket="RECOVERY", dob_days=900)
        db.add(dam)
        await db.flush()
        db.add(
            _orm_animal(farm_id, "ALL-KID", sex="M", bucket="RECOVERY", dob_days=35, dam_id=dam.id)
        )
        await db.commit()
    lines = await _plan_lines(client, headers)
    assert {(line["bucket"], line["recipe_code"], line["segment"]) for line in lines} == {
        ("QUARANTINE", DRY_ROUGHAGE, "ALL"),
        ("BREEDING", "MAINTENANCE_75_25", "FEMALE"),
        ("BREEDING", "MAINTENANCE_75_25", "MALE"),
        ("RECOVERY", "LACTATING_60_40", "ALL"),
        ("RECOVERY", "CREEP", "CREEP_BAND"),
        ("MALE_KIDS", "LACTATING_60_40", "ALL"),
        ("FEMALE_KIDS", "LACTATING_60_40", "ALL"),
    }
    for line in lines:
        dm = RECIPE_DM[line["recipe_code"]]
        assert line["recipe_dm_pct"] == pytest.approx(float(dm * 100), abs=0.005), line
        assert line["dm_kg_per_head"] == pytest.approx(
            float(Fraction(str(line["kg_per_head"])) * dm), abs=0.0006
        ), line
        if line["basis"] == "weight":
            bucket = line["bucket"]
            target = Fraction(str(line["mean_weight_kg"])) * PLAN_DMI_PCT[bucket] / 100
            assert line["dmi_target_kg_per_head"] == pytest.approx(float(target), abs=0.0006)
        else:
            assert line["mean_weight_kg"] is None
            assert line["dmi_target_kg_per_head"] is None
    # Unweighed lines get the seeded default in their own recipe's kg.
    assert _line(lines, "FEMALE_KIDS", "LACTATING_60_40")["kg_per_head"] == 0.75
    assert _line(lines, "MALE_KIDS", "LACTATING_60_40")["kg_per_head"] == float(
        _expected_flat_kg("MALE_KIDS", "LACTATING_60_40")
    )
    assert _line(lines, "RECOVERY", "LACTATING_60_40")["kg_per_head"] == 1.9


async def test_tenancy_weights_and_settings_never_cross_farms(client: httpx.AsyncClient) -> None:
    """Farm A's heavy weighed growers and its FEMALE_KIDS setting never touch
    farm B's plan, and vice versa."""
    farm_a = await owner_with_farm(client, email="dm-farm-a@farm.in")
    farm_b = await owner_with_farm(client, email="dm-farm-b@farm.in")
    for n in range(2):
        await make_animal(
            client, farm_a, f"A-FOUND-{n}", bucket="FOUNDATION", dob_days=400, weight_kg=30.0
        )
    await make_animal(client, farm_b, "B-FOUND", bucket="FOUNDATION", dob_days=300, weight_kg=16.0)
    await make_animal(client, farm_b, "B-FK", bucket="FEMALE_KIDS", dob_days=200)
    await _save_setting(client, farm_a, "FEMALE_KIDS", 2.0)
    await _save_setting(client, farm_a, "FOUNDATION", 0.3)

    a_line = _line(await _plan_lines(client, farm_a), "FOUNDATION", "LACTATING_60_40")
    # 30 kg x 3.5% = 1.05 kg DM / 0.6612 = 1.588 -> 1.60 kg automatic; farm
    # A's own 0.3 kg setting fixes its pen (feeding-02).
    assert (a_line["heads"], a_line["mean_weight_kg"], a_line["kg_per_head"]) == (2, 30.0, 0.3)
    assert a_line["automatic_kg_per_head"] == pytest.approx(1.6)
    b_lines = await _plan_lines(client, farm_b)
    b_found = _line(b_lines, "FOUNDATION", "LACTATING_60_40")
    # 16 kg x 3.5% = 0.56 kg DM / 0.6612 = 0.847 -> 0.85 kg.
    assert (b_found["heads"], b_found["mean_weight_kg"], b_found["kg_per_head"]) == (
        1,
        16.0,
        0.85,
    )
    b_fk = _line(b_lines, "FEMALE_KIDS", "LACTATING_60_40")
    assert (b_fk["basis"], b_fk["kg_per_head"]) == ("flat", 0.75)
    # Farm B cannot read farm A's plan by switching the farm header.
    stolen = await client.get(
        "/api/feeding/plan", headers=farm_b | {"X-Farm-Id": farm_a["X-Farm-Id"]}
    )
    assert stolen.status_code in (403, 404), stolen.text


async def test_a_feeder_reads_the_dry_matter_plan_and_a_viewless_role_cannot(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, "ROLE-DOE", weight_kg=30.0)
    feeder = await worker_headers(client, owner, "FEEDER", "dm-feeder@farm.in")
    line = (await _plan_lines(client, feeder))[0]
    assert line["kg_per_head"] == pytest.approx(1.5)
    assert line["dm_kg_per_head"] == pytest.approx(0.902, abs=0.001)
    assert line["recipe_dm_pct"] == pytest.approx(60.15)
    assert line["dmi_target_kg_per_head"] == pytest.approx(0.9)

    role = await client.post(
        "/api/team/roles",
        json={"name": "No Feeding", "permissions": ["dashboard.view"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Viewer",
            "email": "dm-noview@farm.in",
            "password": "workerpass123",
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    auth, _user_id = await provisioned_worker_login(client, "dm-noview@farm.in", "workerpass123")
    denied = await client.get("/api/feeding/plan", headers=auth | {"X-Farm-Id": owner["X-Farm-Id"]})
    assert denied.status_code == 403, denied.text


async def test_historical_reference_date_uses_only_readings_up_to_that_day(
    client: httpx.AsyncClient,
) -> None:
    """The per-line mean keeps the date-bounded latest weighing: a reading
    after the plan date never sizes that day's ration."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    reference = today() - timedelta(days=10)
    async with get_sessionmaker()() as db:
        doe = _orm_animal(farm_id, "HIST-REST", sex="F", bucket="RESTING", dob_days=900)
        doe.created_at = datetime.combine(reference - timedelta(days=2), time(6))
        db.add(doe)
        await db.flush()
        db.add_all(
            [
                WeightRecord(farm_id=farm_id, animal_id=doe.id, date=reference, weight_kg=26.0),
                WeightRecord(farm_id=farm_id, animal_id=doe.id, date=today(), weight_kg=40.0),
            ]
        )
        await db.commit()
    lines = await _farm_plan(farm_id, reference)
    assert len(lines) == 1
    assert (lines[0]["recipe_code"], lines[0]["mean_weight_kg"]) == ("MAINTENANCE_75_25", 26.0)
    # 26 kg x 3% = 0.78 kg DM / 0.6015 = 1.297 -> 1.30 kg.
    assert lines[0]["kg_per_head"] == pytest.approx(1.3)
    # Today the doe is on the flush (day 12): 40 kg x 3% = 1.20 kg DM / 0.6214
    # = 1.931 -> 1.95 kg, inside [0.73, 2.90] (1.50 kg of 75:25 at equal DM).
    now = await _farm_plan(farm_id)
    assert (now[0]["recipe_code"], now[0]["mean_weight_kg"]) == ("FLUSH_70_30", 40.0)
    assert now[0]["kg_per_head"] == pytest.approx(
        float(_expected_weighed_kg("RESTING", "FLUSH_70_30", 40.0))
    )
    assert now[0]["kg_per_head"] == pytest.approx(1.95)


# ---------------------------------------------------------------------------
# The daily simulation twin
# ---------------------------------------------------------------------------
def test_simulated_feed_manifest_orders_the_unweighed_plan_rates() -> None:
    """The ops simulation (model 1.3.0 since decision-7-extras: release by
    sex, the male step-up and kept sires; the rates are 1.2.0's) feeds each
    pen the same seeded, DM-consistent rate the live plan orders for an
    unweighed pen, including the stover days, the flush and the
    frame-builder 60:40."""
    assert DAILY_OPS_MODEL_VERSION == "1.3.0"
    animals = [
        AnimalStartSpec(tag="Q0", sex="F", bucket="QUARANTINE", age_months=7, days_in_bucket=0),
        AnimalStartSpec(tag="Q5", sex="F", bucket="QUARANTINE", age_months=7, days_in_bucket=5),
        AnimalStartSpec(tag="FD", sex="F", bucket="FOUNDATION", age_months=6),
        AnimalStartSpec(tag="RS", sex="F", bucket="RESTING", age_months=30, days_in_bucket=0),
        AnimalStartSpec(tag="RF", sex="F", bucket="RESTING", age_months=30, days_in_bucket=12),
        AnimalStartSpec(tag="MF", sex="M", bucket="MALE_KIDS", age_months=2),
        AnimalStartSpec(tag="MT", sex="M", bucket="MALE_KIDS", age_months=5),
        AnimalStartSpec(tag="FK", sex="F", bucket="FEMALE_KIDS", age_months=4),
    ]
    result = run_daily_ops(
        DailyOpsInput(
            start_date=date(2026, 4, 6),
            horizon_days=7,
            animals=animals,
            params=DailyOpsParams(
                conception_rate=1.0,
                stillbirth_rate=0.0,
                abortion_rate=0.0,
                kid_pre_weaning_mortality=0.0,
                adult_annual_mortality=0.0,
            ),
        )
    )
    day1 = {(line.building, line.recipe): line for line in result.days[0].feeding}
    expected = {
        ("QUARANTINE", DRY_ROUGHAGE): Fraction("0.85"),
        ("QUARANTINE", "MAINTENANCE_75_25"): Fraction("1.25"),
        ("FOUNDATION", "LACTATING_60_40"): Fraction("1.05"),
        ("RESTING", "MAINTENANCE_75_25"): Fraction("1.5"),
        ("RESTING", "FLUSH_70_30"): Fraction("1.45"),
        ("MALE_KIDS", "LACTATING_60_40"): Fraction("0.9"),
        ("MALE_KIDS", "FATTENING_50_50"): Fraction("0.85"),
        ("FEMALE_KIDS", "LACTATING_60_40"): Fraction("0.75"),
    }
    assert set(day1) == set(expected)
    for key, kg in expected.items():
        assert kg == _expected_flat_kg(key[0], key[1]), key
        assert Fraction(str(day1[key].kg_per_head)) == kg, (key, day1[key].kg_per_head)


async def test_the_live_unweighed_plan_and_the_simulation_agree_line_for_line(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        for tag, bucket, sex, dob_days, days_in in [
            ("TW-Q0", "QUARANTINE", "F", 220, 0),
            ("TW-Q5", "QUARANTINE", "F", 220, 5),
            ("TW-RS", "RESTING", "F", 900, 2),
            ("TW-RF", "RESTING", "F", 900, 14),
            ("TW-MF", "MALE_KIDS", "M", 70, 0),
            ("TW-MT", "MALE_KIDS", "M", 150, 0),
            ("TW-FD", "FOUNDATION", "F", 200, 0),
            ("TW-FK", "FEMALE_KIDS", "F", 120, 0),
        ]:
            animal = _orm_animal(farm_id, tag, sex=sex, bucket=bucket, dob_days=dob_days)
            animal.created_at = datetime.combine(today() - timedelta(days=days_in), time(6))
            db.add(animal)
        await db.commit()
    lines = await _plan_lines(client, headers)
    assert len(lines) == 8
    for line in lines:
        assert line["basis"] == "flat"
        assert line["kg_per_head"] == seeded_flat_kg(line["bucket"], line["recipe_code"]), line
        assert Fraction(str(line["kg_per_head"])) == _expected_flat_kg(
            line["bucket"], line["recipe_code"]
        )


# ---------------------------------------------------------------------------
# Migration a2d4f6b8c0e1 through the real Alembic environment
# ---------------------------------------------------------------------------
async def _alembic(*args: str) -> str:
    env = os.environ.copy()
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


async def _snapshot(farm_id: int) -> tuple[str, dict[str, float], dict[str, float], list[float]]:
    connection = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        version = await connection.fetchval("SELECT version_num FROM alembic_version")
        definitions = {
            row["code"]: float(row["daily_kg_per_head"])
            for row in await connection.fetch(
                "SELECT code, daily_kg_per_head FROM bucket_definitions"
            )
        }
        settings = {
            row["bucket"]: float(row["daily_kg_per_head"])
            for row in await connection.fetch(
                "SELECT bucket, daily_kg_per_head FROM bucket_feed_settings WHERE farm_id = $1",
                farm_id,
            )
        }
        records = [
            float(row["qty_kg"])
            for row in await connection.fetch(
                "SELECT qty_kg FROM feeding_records WHERE farm_id = $1 ORDER BY id", farm_id
            )
        ]
    finally:
        await connection.close()
    return str(version), definitions, settings, records


async def _set_definitions(values: dict[str, float]) -> None:
    connection = await asyncpg.connect(TEST_DIRECT_URL)
    try:
        for code, kg in values.items():
            await connection.execute(
                "UPDATE bucket_definitions SET daily_kg_per_head = $1::numeric WHERE code = $2",
                str(kg),
                code,
            )
    finally:
        await connection.close()


async def test_dm_migration_round_trips_a_deployed_database_through_alembic(
    client: httpx.AsyncClient,
) -> None:
    """Realistic pre-existing state: farm settings at old and new defaults, a
    real dispensing record, and global rows hand-tuned to values that collide
    with other buckets' old or new seeded rates. Only rows still at their
    OWN old (upgrade) or new (downgrade) seeded value move; everything else,
    farm settings and feeding records included, is untouched.

    The database starts at the head (HEAD_REVISION), past feeding-02's
    revision, which archives legacy farm settings; the round trip therefore
    upgrades to DM_MIGRATION_REVISION itself, and only the final step to the
    head shows feeding-02 archiving the (now pre-release) settings."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "MIG-MK", sex="M", bucket="MALE_KIDS", dob_days=200)
    await _save_setting(client, headers, "BREEDING", 1.2)
    await _save_setting(client, headers, "FEMALE_KIDS", 0.75)
    await stock_dry_roughage(client, headers, 50.0)
    dispensed = await dispense(client, headers, qty_kg=4.4, bucket="QUARANTINE")
    assert dispensed.status_code == 201, dispensed.text
    settings_before = {"BREEDING": 1.2, "FEMALE_KIDS": 0.75}

    version, definitions, settings, records = await _snapshot(farm_id)
    assert version == HEAD_REVISION
    assert definitions == {k: float(v) for k, v in PLAN_DEFAULT_KG.items()}
    assert settings == settings_before
    assert records == [4.4]

    # Retuned after the upgrade: the inverse guard must keep it.
    await _set_definitions({"FEMALE_KIDS": 0.8})
    await get_engine().dispose()
    try:
        await _alembic("downgrade", PRE_DM_MIGRATION_REVISION)
        version, definitions, settings, records = await _snapshot(farm_id)
        assert version == PRE_DM_MIGRATION_REVISION
        assert definitions == OLD_SEEDED_KG | {"FEMALE_KIDS": 0.8}
        assert settings == settings_before
        assert records == [4.4]

        # A deployed database before the upgrade: hand-tuned rows equal to
        # QUARANTINE's NEW value, BREEDING's OLD value and an off-seed gram.
        tuned = {"FOUNDATION": 1.25, "MALE_KIDS": 1.2, "RESTING": 1.201}
        await _set_definitions(tuned)
        await _alembic("upgrade", DM_MIGRATION_REVISION)
        version, definitions, settings, records = await _snapshot(farm_id)
        assert version == DM_MIGRATION_REVISION
        upgraded = {k: float(v) for k, v in PLAN_DEFAULT_KG.items()} | tuned | {"FEMALE_KIDS": 0.8}
        assert definitions == upgraded
        assert settings == settings_before
        assert records == [4.4]

        # A second full round trip is stable.
        await _alembic("downgrade", PRE_DM_MIGRATION_REVISION)
        version, definitions, _settings, _records = await _snapshot(farm_id)
        assert definitions == OLD_SEEDED_KG | tuned | {"FEMALE_KIDS": 0.8}
        await _alembic("upgrade", DM_MIGRATION_REVISION)
        version, definitions, settings, records = await _snapshot(farm_id)
        assert (version, definitions, settings, records) == (
            DM_MIGRATION_REVISION,
            upgraded,
            settings_before,
            [4.4],
        )

        # feeding-02's revision then archives the settings (they predate it
        # now) and leaves the global rates and feeding records alone.
        await _alembic("upgrade", "head")
        version, definitions, settings, records = await _snapshot(farm_id)
        assert (version, definitions, settings, records) == (HEAD_REVISION, upgraded, {}, [4.4])
    finally:
        await _alembic("upgrade", "head")
        await get_engine().dispose()

    # The plan honours a hand-tuned global rate: the unweighed fattener gets
    # MALE_KIDS' retained 1.2 kg, not the seeded 0.85 kg.
    line = _line(await _plan_lines(client, headers), "MALE_KIDS", "FATTENING_50_50")
    assert (line["basis"], line["kg_per_head"]) == ("flat", 1.2)


@pytest.mark.parametrize(
    ("weights", "expected"),
    [
        # Mean 29.57375 kg: x 3.0% = 0.8872125 kg DM / 0.6015 = exactly 1.475
        # kg as fed, a half step, which rounds up to 1.50.
        ([29.57] * 7 + [29.60], 1.5),
        # Mean 29.5725 kg -> 1.47494 kg -> 1.45.
        ([29.57] * 7 + [29.59], 1.45),
    ],
)
async def test_a_weighed_lines_sql_mean_rounds_half_up_at_the_exact_half_step(
    client: httpx.AsyncClient, weights: list[float], expected: float
) -> None:
    """The per-line mean comes out of the grouped SQL avg (more decimals than
    any single 2-decimal reading) and must reach the 0.05 kg grid exactly:
    no float artefact may tip a half step down or a near-half step up."""
    headers = await owner_with_farm(client)
    for index, weight in enumerate(weights):
        await make_animal(client, headers, f"HALF-{index}", weight_kg=weight)
    line = _line(await _plan_lines(client, headers), "BREEDING", "MAINTENANCE_75_25")
    mean = sum(Fraction(str(w)) for w in weights) / len(weights)
    assert line["mean_weight_kg"] == pytest.approx(float(mean))
    assert _expected_weighed_kg("BREEDING", "MAINTENANCE_75_25", float(mean)) == Fraction(
        str(expected)
    )
    assert line["kg_per_head"] == expected


@pytest.mark.parametrize(
    ("weights", "expected"),
    [
        # Mean 24.20 kg x 3.0% = 0.726 kg DM / 0.88 = exactly 0.825 -> 0.85.
        ([24.19, 24.21], 0.85),
        # Mean 24.195 kg -> 0.82483 -> 0.80.
        ([24.19, 24.20], 0.8),
    ],
)
async def test_quarantine_stover_half_step_from_individual_arrival_weights(
    client: httpx.AsyncClient, weights: list[float], expected: float
) -> None:
    headers = await owner_with_farm(client)
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": today().isoformat(),
            "count": len(weights),
            "sex": "F",
            "avg_age_months": 7,
            "individual_weights_kg": weights,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    line = _line(await _plan_lines(client, headers), "QUARANTINE", DRY_ROUGHAGE)
    assert line["kg_per_head"] == expected
