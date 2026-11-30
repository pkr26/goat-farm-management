"""The live feeding plan sizes rations on a dry-matter (DM) basis.

Regression cover for be-feeding-purchases-1, be-platform-1 and
domain-osmanabadi-telangana-2: the plan applied dry-matter intake (DMI)
percentages of body weight straight to the wet, as-fed TMR (30-45% fresh
Super Napier), so weighing a pen cut its ration to 50-70% of the dry matter
the animals need. These tests keep their own DM book values and DMI table
(independent of the code under test) and check the kg a worker is told to
put in the bunk against them.
"""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, BucketMove
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import get_plan, make_animal

DRY_ROUGHAGE = "DRY_ROUGHAGE_ONLY"
# Book DM content of each ingredient category (the simulation's own values).
CATEGORY_DM = {"ROUGHAGE_WET": 0.25, "ROUGHAGE_DRY": 0.88, "CONCENTRATE": 0.90}
STOVER_DM = 0.88
# Dry-matter intake, % of body weight per day, by bucket (ICAR ranges).
DMI_PCT = {
    "QUARANTINE": 3.0,
    "FOUNDATION": 3.5,
    "BREEDING": 3.0,
    "PREGNANCY_EARLY": 3.0,
    "PREGNANCY_LATE": 3.5,
    "DELIVERY": 3.5,
    "RECOVERY": 4.0,
    "RESTING": 3.0,
    "MALE_KIDS": 3.5,
    "FEMALE_KIDS": 3.5,
}
RATION_STEP_KG = 0.05


async def _recipe_dm(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, float]:
    """DM fraction of every catalog recipe, computed from its as-fed lines."""
    resp = await client.get("/api/feeding/recipes", headers=headers)
    assert resp.status_code == 200, resp.text
    fractions: dict[str, float] = {DRY_ROUGHAGE: STOVER_DM}
    for recipe in resp.json()["recipes"]:
        total = sum(line["kg_per_100kg"] for line in recipe["lines"])
        dm = sum(line["kg_per_100kg"] * CATEGORY_DM[line["category"]] for line in recipe["lines"])
        fractions[recipe["code"]] = dm / total
    return fractions


async def _age_in_bucket(animal_ids: list[int], days: int) -> None:
    """Backdate each animal's current bucket entry (its latest movement)."""
    async with get_sessionmaker()() as db:
        for animal_id in animal_ids:
            move = (
                await db.execute(
                    select(BucketMove)
                    .where(BucketMove.animal_id == animal_id)
                    .order_by(BucketMove.moved_at.desc(), BucketMove.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if move is not None:
                move.effective_date = today() - timedelta(days=days)
        await db.commit()


def _line(lines: list[dict[str, Any]], bucket: str, recipe: str) -> dict[str, Any]:
    return next(
        line for line in lines if line["bucket"] == bucket and line["recipe_code"] == recipe
    )


# (tag, bucket, sex, dob_days, weight_kg, days_in_bucket, expected recipe)
EVERY_BUCKET_AND_RECIPE: list[tuple[str, str, str, int | None, float, int, str]] = [
    ("DM-Q-STOVER", "QUARANTINE", "F", 220, 25.0, 0, DRY_ROUGHAGE),
    ("DM-Q-TMR", "QUARANTINE", "F", 220, 25.0, 5, "MAINTENANCE_75_25"),
    ("DM-FOUND", "FOUNDATION", "F", 300, 20.0, 0, "LACTATING_60_40"),
    ("DM-BREED", "BREEDING", "F", 800, 30.0, 0, "MAINTENANCE_75_25"),
    ("DM-PE", "PREGNANCY_EARLY", "F", 800, 32.0, 0, "MAINTENANCE_75_25"),
    ("DM-PL", "PREGNANCY_LATE", "F", 800, 34.0, 0, "LACTATING_60_40"),
    ("DM-DEL", "DELIVERY", "F", 800, 35.0, 0, "LACTATING_60_40"),
    ("DM-REC", "RECOVERY", "F", 800, 31.0, 0, "LACTATING_60_40"),
    ("DM-REST-DRY", "RESTING", "F", 800, 30.0, 0, "MAINTENANCE_75_25"),
    ("DM-REST-FLUSH", "RESTING", "F", 800, 30.0, 12, "FLUSH_70_30"),
    ("DM-MK-FRAME", "MALE_KIDS", "M", 75, 17.0, 0, "LACTATING_60_40"),
    ("DM-MK-FAT", "MALE_KIDS", "M", 200, 17.0, 0, "FATTENING_50_50"),
    ("DM-FK", "FEMALE_KIDS", "F", 200, 14.0, 0, "LACTATING_60_40"),
]


async def test_plan_dry_matter_meets_dmi_for_every_bucket_and_recipe(
    client: httpx.AsyncClient,
) -> None:
    """One weighed animal per bucket/recipe at its reference weight: the kg
    as fed delivers weight x DMI% of dry matter, within one 0.05 kg ration
    step of the line's recipe."""
    headers = await owner_with_farm(client)
    aged: dict[int, list[int]] = {}
    for tag, bucket, sex, dob_days, weight, days_in_bucket, _recipe in EVERY_BUCKET_AND_RECIPE:
        animal = await make_animal(
            client, headers, tag, sex=sex, bucket=bucket, dob_days=dob_days, weight_kg=weight
        )
        # An import's entry date defaults to its birth date: pin the day count.
        aged.setdefault(days_in_bucket, []).append(animal["id"])
    for days, ids in aged.items():
        await _age_in_bucket(ids, days)
    recipe_dm = await _recipe_dm(client, headers)
    lines = (await get_plan(client, headers))["lines"]
    assert len(lines) == len(EVERY_BUCKET_AND_RECIPE)

    for tag, bucket, _sex, _dob, weight, _days, recipe in EVERY_BUCKET_AND_RECIPE:
        line = _line(lines, bucket, recipe)
        dm_fraction = recipe_dm[recipe]
        target = weight * DMI_PCT[bucket] / 100
        offered = line["kg_per_head"] * dm_fraction
        assert line["basis"] == "weight", tag
        assert line["mean_weight_kg"] == pytest.approx(weight), tag
        # The finding: offered DM was 51-76% of the target. Now it meets it.
        assert offered == pytest.approx(target, abs=RATION_STEP_KG * dm_fraction), tag
        assert line["dm_kg_per_head"] == pytest.approx(offered, abs=0.001), tag
        assert line["recipe_dm_pct"] == pytest.approx(dm_fraction * 100, abs=0.01), tag
        assert line["dmi_target_kg_per_head"] == pytest.approx(target, abs=0.001), tag


async def test_weighed_purchase_batch_is_not_planned_below_the_transport_minimum(
    client: httpx.AsyncClient,
) -> None:
    """be-feeding-purchases-1: 10 doelings bought at an average 25 kg were
    planned 0.75 kg/head, below the seeded quarantine ration the seed itself
    calls the minimum for transported animals."""
    headers = await owner_with_farm(client)
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": today().isoformat(),
            "count": 10,
            "sex": "F",
            "avg_age_months": 7,
            "avg_weight_kg": 25.0,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    line = (await get_plan(client, headers))["lines"][0]
    # Days 1-3, dry stover only: 25 kg x 3.0% = 0.75 kg DM / 0.88 -> 0.85 kg.
    assert (line["bucket"], line["recipe_code"], line["heads"]) == ("QUARANTINE", DRY_ROUGHAGE, 10)
    assert line["basis"] == "weight"
    assert line["kg_per_head"] == pytest.approx(0.85)
    assert line["daily_kg"] == pytest.approx(8.5)

    async with get_sessionmaker()() as db:
        ids = list(
            (
                await db.execute(
                    select(Animal.id).where(Animal.farm_id == int(headers["X-Farm-Id"]))
                )
            ).scalars()
        )
    await _age_in_bucket(ids, 3)
    line = (await get_plan(client, headers))["lines"][0]
    # Day 3 onward, the 75:25 TMR: 0.75 kg DM / 0.6015 -> 1.25 kg, which is
    # also the seeded quarantine default (reference weight 25 kg).
    assert line["recipe_code"] == "MAINTENANCE_75_25"
    assert line["kg_per_head"] == pytest.approx(1.25)
    assert line["dm_kg_per_head"] == pytest.approx(1.25 * 0.6015, abs=0.001)


@pytest.mark.parametrize(
    ("bucket", "sex", "dob_days", "weight", "recipe", "kg"),
    [
        # be-platform-1: a weighed 30 kg Breeding doe got 0.90 kg (0.54 kg DM).
        ("BREEDING", "F", 800, 30.0, "MAINTENANCE_75_25", 1.5),
        # domain-2: lactating does dropped from 1.5 to about 1.2 kg.
        ("RECOVERY", "F", 800, 30.0, "LACTATING_60_40", 1.8),
        # domain-2: 20 kg male fatteners dropped from 1.0 to 0.65 kg.
        ("MALE_KIDS", "M", 200, 20.0, "FATTENING_50_50", 1.0),
        # be-feeding-purchases-1: 20 kg FOUNDATION doelings got 61% of need.
        ("FOUNDATION", "F", 300, 20.0, "LACTATING_60_40", 1.05),
        # be-feeding-purchases-1: PREGNANCY_EARLY 32 kg got 51% of need.
        ("PREGNANCY_EARLY", "F", 800, 32.0, "MAINTENANCE_75_25", 1.6),
    ],
)
async def test_weighing_no_longer_cuts_the_ration(
    client: httpx.AsyncClient,
    bucket: str,
    sex: str,
    dob_days: int,
    weight: float,
    recipe: str,
    kg: float,
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(
        client, headers, "DM-WEIGHED", sex=sex, bucket=bucket, dob_days=dob_days, weight_kg=weight
    )
    line = _line((await get_plan(client, headers))["lines"], bucket, recipe)
    assert line["basis"] == "weight"
    assert line["kg_per_head"] == pytest.approx(kg)


async def test_forty_weighed_breeding_does_get_their_full_dry_matter(
    client: httpx.AsyncClient,
) -> None:
    """domain-osmanabadi-telangana-2: after the monthly weighing the BREEDING
    pen's plan fell from 48 kg to 36 kg of TMR. Forty 30 kg does now need
    40 x 1.50 = 60 kg as fed (36 kg of dry matter)."""
    headers = await owner_with_farm(client)
    for index in range(40):
        await make_animal(client, headers, f"DM-PEN-{index}", weight_kg=30.0)
    line = (await get_plan(client, headers))["lines"][0]
    assert line["heads"] == 40
    assert line["kg_per_head"] == pytest.approx(1.5)
    assert line["daily_kg"] == pytest.approx(60.0)


async def test_a_farm_override_never_moves_the_weighed_clamp(client: httpx.AsyncClient) -> None:
    """The [0.5x, 2x] clamp guards against a bad scale reading and is anchored
    on the seeded default: a farm setting never caps or floors the AUTOMATIC
    weighed amount. Since feeding-02 the setting itself is an explicit fixed
    amount for the pen (kg_per_head), reported next to that automatic one."""
    headers = await owner_with_farm(client)
    animal = await make_animal(
        client, headers, "DM-OVR", bucket="RESTING", dob_days=800, weight_kg=30.0
    )
    await _age_in_bucket([animal["id"]], 0)  # dry-off phase: MAINTENANCE_75_25
    for override in (0.25, 0.5, 2.0, 6.0):
        resp = await client.post(
            "/api/feeding/settings",
            json={"bucket": "RESTING", "daily_kg_per_head": override},
            headers=headers,
        )
        assert resp.status_code == 204, resp.text
        line = (await get_plan(client, headers))["lines"][0]
        assert line["kg_per_head"] == pytest.approx(override)
        assert line["automatic_kg_per_head"] == pytest.approx(1.5), override
        assert line["dmi_target_kg_per_head"] == pytest.approx(0.9)


@pytest.mark.parametrize(
    ("tag", "bucket", "sex", "dob_days", "days_in_bucket", "recipe", "kg"),
    [
        # Days 1-3 stover carries the 1.25 kg 75:25 default's dry matter.
        ("FLAT-Q", "QUARANTINE", "F", None, 0, DRY_ROUGHAGE, 0.85),
        ("FLAT-Q3", "QUARANTINE", "F", None, 3, "MAINTENANCE_75_25", 1.25),
        ("FLAT-REST", "RESTING", "F", None, 0, "MAINTENANCE_75_25", 1.5),
        ("FLAT-FLUSH", "RESTING", "F", None, 10, "FLUSH_70_30", 1.45),
        ("FLAT-MK-FRAME", "MALE_KIDS", "M", 75, 0, "LACTATING_60_40", 0.9),
        ("FLAT-MK-FAT", "MALE_KIDS", "M", 200, 0, "FATTENING_50_50", 0.85),
        ("FLAT-FK", "FEMALE_KIDS", "F", 200, 0, "LACTATING_60_40", 0.75),
        ("FLAT-FOUND", "FOUNDATION", "F", None, 0, "LACTATING_60_40", 1.05),
    ],
)
async def test_unweighed_lines_get_the_seeded_default_at_equal_dry_matter(
    client: httpx.AsyncClient,
    tag: str,
    bucket: str,
    sex: str,
    dob_days: int | None,
    days_in_bucket: int,
    recipe: str,
    kg: float,
) -> None:
    headers = await owner_with_farm(client)
    animal = await make_animal(client, headers, tag, sex=sex, bucket=bucket, dob_days=dob_days)
    await _age_in_bucket([animal["id"]], days_in_bucket)
    recipe_dm = await _recipe_dm(client, headers)
    line = (await get_plan(client, headers))["lines"][0]
    assert (line["recipe_code"], line["basis"]) == (recipe, "flat")
    assert line["kg_per_head"] == pytest.approx(kg)
    assert line["mean_weight_kg"] is None
    assert line["dm_kg_per_head"] == pytest.approx(kg * recipe_dm[recipe], abs=0.001)
    assert line["dmi_target_kg_per_head"] is None


async def test_unweighed_plan_matches_the_daily_simulation_twin(
    client: httpx.AsyncClient,
) -> None:
    """The daily simulation feeds every pen the pure seeded_flat_kg rate; the
    live plan must order exactly that for an unweighed pen, recipe by recipe
    (including the equal-dry-matter secondary recipes)."""
    from app.models.feed_rules import seeded_flat_kg

    headers = await owner_with_farm(client)
    herd = [
        ("TWIN-Q", "QUARANTINE", "F", None, 0),
        ("TWIN-Q3", "QUARANTINE", "F", None, 4),
        ("TWIN-FOUND", "FOUNDATION", "F", None, 0),
        ("TWIN-REST", "RESTING", "F", None, 0),
        ("TWIN-FLUSH", "RESTING", "F", None, 15),
        ("TWIN-MK-FRAME", "MALE_KIDS", "M", 80, 0),
        ("TWIN-MK-FAT", "MALE_KIDS", "M", 150, 0),
        ("TWIN-FK", "FEMALE_KIDS", "F", 150, 0),
    ]
    by_days: dict[int, list[int]] = {}
    for tag, bucket, sex, dob_days, days in herd:
        animal = await make_animal(client, headers, tag, sex=sex, bucket=bucket, dob_days=dob_days)
        by_days.setdefault(days, []).append(animal["id"])
    for days, ids in by_days.items():
        await _age_in_bucket(ids, days)
    lines = (await get_plan(client, headers))["lines"]
    assert len(lines) == len(herd)
    for line in lines:
        assert line["basis"] == "flat"
        assert line["kg_per_head"] == seeded_flat_kg(line["bucket"], line["recipe_code"]), line
