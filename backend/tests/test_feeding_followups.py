"""feeding follow-ups to wave 1 (feeding-01..04): defects its verifiers parked.

A. The ammonium-chloride finisher (feeding-03 put NH4Cl into FATTENING_50_50)
   could be recorded as dispensed to pregnant or lactating does: POST
   /api/feeding/dispense accepted any recipe for any bucket. A recipe whose
   lines carry a urinary acidifier is now refused (422) for every bucket that
   may hold a pregnant or lactating doe, unless the request carries an
   explicit ``acidifier_acknowledged`` (a record of what was really fed).
B. feeding-01's per-line mean weight dropped the old exclusion of animals
   younger than weaning age: an orphan kid on the RECOVERY doe line dragged
   the does' ration down. The grouped statement now averages only animals at
   least weaning_days old (or of unknown age), as the pre-feeding-01 plan did.
C. A bucket with a fixed setting or an archived LEGACY_RESET value but no
   animals today had no plan line, so its ration could not be reset or
   restored from the feeding page: the plan now lists those buckets.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.db import get_sessionmaker
from app.models import Bucket, FeedFinishedStock, FeedingRecord, WeightRecord
from app.models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    PREGNANT_OR_LACTATING_DOE_BUCKETS,
    acidifier_acknowledgement_required,
    is_urinary_acidifier_ingredient,
    recipe_for_context,
    recipe_has_urinary_acidifier,
)
from app.models.species import GOAT_PROFILE
from app.schemas.feeding import DispenseIn
from app.seed import FEED_RECIPES
from app.services.feeding import ACIDIFIER_FOR_DOES_DETAIL
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import _orm_animal, dispense, get_plan, mix_ready
from .type_helpers import JsonObject, json_objects

SEEDED_INGREDIENTS = {code: [line[0] for line in lines] for code, _n, _d, lines in FEED_RECIPES}
CAUTION = sorted(PREGNANT_OR_LACTATING_DOE_BUCKETS)


# ---------------------------------------------------------------------------
# A. Urinary acidifier: one rule in feed_rules, derived from recipe lines
# ---------------------------------------------------------------------------
def test_acidifier_recipes_are_derived_from_their_lines_not_their_code() -> None:
    assert recipe_has_urinary_acidifier(SEEDED_INGREDIENTS["FATTENING_50_50"])
    for code in ("LACTATING_60_40", "MAINTENANCE_75_25", "FLUSH_70_30", "CREEP"):
        assert not recipe_has_urinary_acidifier(SEEDED_INGREDIENTS[code]), code
    # Any recipe carrying the ingredient is an acidifier recipe, whatever its
    # code; a recipe with the finisher's code but no NH4Cl is not.
    assert recipe_has_urinary_acidifier(["Crushed maize", AMMONIUM_CHLORIDE_INGREDIENT])
    assert not recipe_has_urinary_acidifier(["Crushed maize", "Salt"])
    assert not recipe_has_urinary_acidifier([])
    # Spelling drift of the same chemical is still caught.
    assert is_urinary_acidifier_ingredient("ammonium  Chloride")
    assert is_urinary_acidifier_ingredient("Ammonium chloride (technical)")
    assert not is_urinary_acidifier_ingredient("Ammonium sulphate")


def test_doe_buckets_cover_every_bucket_that_can_hold_a_pregnant_or_lactating_doe() -> None:
    required = {
        Bucket.PREGNANCY_EARLY.value,
        Bucket.PREGNANCY_LATE.value,
        Bucket.DELIVERY.value,
        Bucket.RECOVERY.value,
        # Served does are pregnant for ~30-35 days before the scan moves them.
        Bucket.BREEDING.value,
    }
    assert required <= PREGNANT_OR_LACTATING_DOE_BUCKETS
    # Does in milk enter RESTING at weaning (dry-off), after an abortion, or
    # when their kids died; every purchased doe, possibly bought in kid,
    # passes QUARANTINE then FOUNDATION.
    assert {Bucket.RESTING.value, Bucket.QUARANTINE.value, Bucket.FOUNDATION.value} <= (
        PREGNANT_OR_LACTATING_DOE_BUCKETS
    )
    # MALE_KIDS is males only (bucket_transition_error) and is the finisher's
    # own pen; FEMALE_KIDS holds weaned, never-served, never-kidded females.
    assert Bucket.MALE_KIDS.value not in PREGNANT_OR_LACTATING_DOE_BUCKETS
    assert Bucket.FEMALE_KIDS.value not in PREGNANT_OR_LACTATING_DOE_BUCKETS
    assert {bucket.value for bucket in Bucket} >= PREGNANT_OR_LACTATING_DOE_BUCKETS


def test_acknowledgement_is_required_only_for_an_acidifier_in_a_doe_bucket() -> None:
    finisher = SEEDED_INGREDIENTS["FATTENING_50_50"]
    lactating = SEEDED_INGREDIENTS["LACTATING_60_40"]
    for bucket in CAUTION:
        assert acidifier_acknowledgement_required(bucket, finisher), bucket
        assert not acidifier_acknowledgement_required(bucket, lactating), bucket
    assert not acidifier_acknowledgement_required(Bucket.MALE_KIDS.value, finisher)
    assert not acidifier_acknowledgement_required(Bucket.FEMALE_KIDS.value, finisher)


@pytest.mark.parametrize("bucket", CAUTION)
def test_the_allocation_rules_never_plan_an_acidifier_recipe_for_a_doe_bucket(
    bucket: str,
) -> None:
    """The automatic plan itself never assigns the finisher to a doe bucket,
    whatever the day in bucket, the age or the dependent-kid flag."""
    ref = today()
    for bucket_days in (0, 2, 3, 9, 10, 40):
        for age_days in (None, 20, 61, 90, 91, 400, 900):
            dob = None if age_days is None else ref - timedelta(days=age_days)
            for dependent in (False, True):
                code = recipe_for_context(bucket, dob, ref, bucket_days, is_dependent_kid=dependent)
                assert not recipe_has_urinary_acidifier(SEEDED_INGREDIENTS.get(code, [])), (
                    bucket,
                    bucket_days,
                    age_days,
                    dependent,
                    code,
                )


def test_dispense_acknowledgement_is_optional_and_absent_from_the_fingerprint() -> None:
    """Additive and default False. Left unset it is not part of the dumped
    body, so the idempotency fingerprint of every existing dispense request
    is unchanged; a real acknowledgement is part of it."""
    base = {"bucket": "BREEDING", "shift": "MORNING", "recipe_code": "CREEP", "qty_kg": 1}
    plain = DispenseIn.model_validate(base)
    assert plain.acidifier_acknowledged is False
    assert "acidifier_acknowledged" not in plain.model_dump(mode="json")
    explicit_false = DispenseIn.model_validate(base | {"acidifier_acknowledged": False})
    assert explicit_false.model_dump(mode="json") == plain.model_dump(mode="json")
    acknowledged = DispenseIn.model_validate(base | {"acidifier_acknowledged": True})
    assert acknowledged.model_dump(mode="json")["acidifier_acknowledged"] is True
    # An acknowledgement is a deliberate boolean, never a coerced string.
    with pytest.raises(ValueError):
        DispenseIn.model_validate(base | {"acidifier_acknowledged": "yes"})


async def _records() -> list[FeedingRecord]:
    async with get_sessionmaker()() as db:
        return list((await db.execute(select(FeedingRecord))).scalars())


async def _finished(code: str) -> float:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(FeedFinishedStock.qty_on_hand).where(FeedFinishedStock.recipe_code == code)
            )
        ).scalar_one()


@pytest.mark.parametrize("bucket", CAUTION)
async def test_dispensing_the_finisher_to_a_doe_bucket_is_refused_without_acknowledgement(
    client: httpx.AsyncClient, bucket: str
) -> None:
    """The verifiers' scenario: out of lactating mix, a feeder records the
    ammonium-chloride finisher for a doe pen. Refused with a clear 422,
    nothing recorded, no ready feed debited."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "FATTENING_50_50", batch_kg=50.0)
    refused = await dispense(
        client, headers, bucket=bucket, recipe_code="FATTENING_50_50", qty_kg=5.0
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    assert "ammonium chloride" in refused.json()["detail"]
    assert await _records() == []
    assert await _finished("FATTENING_50_50") == pytest.approx(50.0)


@pytest.mark.parametrize("bucket", CAUTION)
async def test_an_acknowledged_finisher_dispense_to_a_doe_bucket_is_recorded(
    client: httpx.AsyncClient, bucket: str
) -> None:
    """The feeding record must still be able to say what was really given."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "FATTENING_50_50", batch_kg=50.0)
    recorded = await dispense(
        client,
        headers,
        bucket=bucket,
        recipe_code="FATTENING_50_50",
        qty_kg=5.0,
        acidifier_acknowledged=True,
    )
    assert recorded.status_code == 201, recorded.text
    assert (recorded.json()["bucket"], recorded.json()["recipe_code"]) == (
        bucket,
        "FATTENING_50_50",
    )
    assert [(r.bucket, r.recipe_code, r.qty_kg) for r in await _records()] == [
        (bucket, "FATTENING_50_50", 5.0)
    ]
    assert await _finished("FATTENING_50_50") == pytest.approx(45.0)


@pytest.mark.parametrize("bucket", ["MALE_KIDS", "FEMALE_KIDS"])
async def test_the_finisher_needs_no_acknowledgement_outside_the_doe_buckets(
    client: httpx.AsyncClient, bucket: str
) -> None:
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "FATTENING_50_50", batch_kg=50.0)
    recorded = await dispense(
        client, headers, bucket=bucket, recipe_code="FATTENING_50_50", qty_kg=5.0
    )
    assert recorded.status_code == 201, recorded.text


async def test_a_ration_without_an_acidifier_needs_no_acknowledgement_for_does(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "LACTATING_60_40", batch_kg=50.0)
    recorded = await dispense(
        client, headers, bucket="RECOVERY", recipe_code="LACTATING_60_40", qty_kg=5.0
    )
    assert recorded.status_code == 201, recorded.text


async def _rewrite_recipe(code: str, lines: list[tuple[str, float, str]]) -> None:
    async with get_sessionmaker()() as db:
        recipe_id = (
            await db.execute(text("SELECT id FROM feed_recipes WHERE code = :code"), {"code": code})
        ).scalar_one()
        await db.execute(
            text("DELETE FROM feed_recipe_lines WHERE recipe_id = :id"), {"id": recipe_id}
        )
        for ingredient, kg, category in lines:
            await db.execute(
                text(
                    "INSERT INTO feed_recipe_lines (recipe_id, ingredient, kg_per_100kg, category)"
                    " VALUES (:id, :ingredient, :kg, :category)"
                ),
                {"id": recipe_id, "ingredient": ingredient, "kg": kg, "category": category},
            )
        await db.commit()


async def test_the_refusal_follows_the_configured_lines_not_the_recipe_code(
    client: httpx.AsyncClient,
) -> None:
    """A finisher configured WITHOUT ammonium chloride (e.g. after the
    feeding-03 downgrade) is an ordinary ration; a lactating mix configured
    WITH it is refused for does."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "FATTENING_50_50", batch_kg=50.0)
    await mix_ready(client, headers, "LACTATING_60_40", batch_kg=50.0)
    lines = {code: lines for code, _n, _d, lines in FEED_RECIPES}
    no_acid = [line for line in lines["FATTENING_50_50"] if line[0] != AMMONIUM_CHLORIDE_INGREDIENT]
    no_acid[2] = (no_acid[2][0], no_acid[2][1] + 0.5, no_acid[2][2])  # keep 100 kg
    await _rewrite_recipe("FATTENING_50_50", no_acid)
    lactating = list(lines["LACTATING_60_40"])
    lactating[2] = (lactating[2][0], lactating[2][1] - 0.5, lactating[2][2])
    lactating.append((AMMONIUM_CHLORIDE_INGREDIENT, 0.5, "CONCENTRATE"))
    await _rewrite_recipe("LACTATING_60_40", lactating)

    finisher = await dispense(
        client, headers, bucket="PREGNANCY_LATE", recipe_code="FATTENING_50_50", qty_kg=1.0
    )
    assert finisher.status_code == 201, finisher.text
    acidified = await dispense(
        client, headers, bucket="PREGNANCY_LATE", recipe_code="LACTATING_60_40", qty_kg=1.0
    )
    assert acidified.status_code == 422, acidified.text
    assert acidified.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL


async def test_an_idempotent_replay_of_an_acknowledged_dispense_is_not_debited_twice(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "FATTENING_50_50", batch_kg=50.0)
    keyed = headers | {"Idempotency-Key": "acid-ack-1"}
    payload = {
        "bucket": "RECOVERY",
        "shift": "NIGHT",
        "recipe_code": "FATTENING_50_50",
        "qty_kg": 4.0,
        "acidifier_acknowledged": True,
    }
    first = await client.post("/api/feeding/dispense", json=payload, headers=keyed)
    assert first.status_code == 201, first.text
    replay = await client.post("/api/feeding/dispense", json=payload, headers=keyed)
    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()
    assert len(await _records()) == 1
    assert await _finished("FATTENING_50_50") == pytest.approx(46.0)
    # The same key without the acknowledgement is a different request.
    unacknowledged = {
        key: value for key, value in payload.items() if key != "acidifier_acknowledged"
    }
    conflict = await client.post("/api/feeding/dispense", json=unacknowledged, headers=keyed)
    assert conflict.status_code == 409, conflict.text


async def test_a_refused_dispense_frees_its_idempotency_key_for_the_acknowledged_retry(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "FATTENING_50_50", batch_kg=50.0)
    keyed = headers | {"Idempotency-Key": "acid-ack-2"}
    payload = {
        "bucket": "DELIVERY",
        "shift": "MORNING",
        "recipe_code": "FATTENING_50_50",
        "qty_kg": 2.0,
    }
    refused = await client.post("/api/feeding/dispense", json=payload, headers=keyed)
    assert refused.status_code == 422, refused.text
    again = await client.post("/api/feeding/dispense", json=payload, headers=keyed)
    assert again.status_code == 422, again.text
    assert await _records() == []


SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


def test_the_refusal_sentence_is_pinned_byte_exact_for_the_telugu_crew() -> None:
    """The client localizes the 422 by its exact English detail; a reworded
    detail would silently fall back to the generic validation sentence."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    assert json.dumps(ACIDIFIER_FOR_DOES_DETAIL) in SERVER_ERROR_PHRASES_TS.read_text("utf-8")


async def test_the_recipe_catalog_flags_acidifier_recipes_and_the_doe_buckets(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    response = await client.get("/api/feeding/recipes", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    flags = {recipe["code"]: recipe["urinary_acidifier"] for recipe in body["recipes"]}
    assert flags == {
        "FATTENING_50_50": True,
        "LACTATING_60_40": False,
        "MAINTENANCE_75_25": False,
        "FLUSH_70_30": False,
        "CREEP": False,
    }
    assert body["acidifier_caution_buckets"] == CAUTION


# ---------------------------------------------------------------------------
# B. The per-line mean weight leaves pre-weaning kids out again
# ---------------------------------------------------------------------------
def _line(lines: list[JsonObject], bucket: str, recipe: str) -> JsonObject:
    matches = [line for line in lines if line["bucket"] == bucket and line["recipe_code"] == recipe]
    assert len(matches) == 1, (bucket, recipe, lines)
    return matches[0]


def _weigh(db: AsyncSession, farm_id: int, animal: models.Animal, kg: float) -> None:
    db.add(WeightRecord(farm_id=farm_id, animal_id=animal.id, date=today(), weight_kg=kg))


async def test_an_orphan_kid_on_the_recovery_doe_line_does_not_drag_the_does_ration_down(
    client: httpx.AsyncClient,
) -> None:
    """Four weighed 32 kg lactating does in RECOVERY plus two weighed 7 kg
    kids aged 40 days that are NOT dependants (one orphan with no dam on
    record, one whose dam has left RECOVERY for RESTING): both kids eat from
    the doe line and are billed as heads, but their weight must not price
    it. Before: mean 23.67 kg -> 1.45 kg/head; now 32 kg -> 1.95 kg."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        does = [
            _orm_animal(farm_id, f"OR-DOE{n}", sex="F", bucket="RECOVERY", dob_days=900)
            for n in range(4)
        ]
        resting_dam = _orm_animal(farm_id, "OR-DAM", sex="F", bucket="RESTING", dob_days=900)
        db.add_all([*does, resting_dam])
        await db.flush()
        orphan = _orm_animal(farm_id, "OR-KID1", sex="F", bucket="RECOVERY", dob_days=40)
        left_behind = _orm_animal(
            farm_id, "OR-KID2", sex="M", bucket="RECOVERY", dob_days=40, dam_id=resting_dam.id
        )
        db.add_all([orphan, left_behind])
        await db.flush()
        for doe in does:
            _weigh(db, farm_id, doe, 32.0)
        _weigh(db, farm_id, orphan, 7.0)
        _weigh(db, farm_id, left_behind, 7.0)
        await db.commit()

    lines = json_objects((await get_plan(client, headers))["lines"])
    doe_line = _line(lines, "RECOVERY", "LACTATING_60_40")
    assert doe_line["heads"] == 6
    assert doe_line["basis"] == "weight"
    assert doe_line["mean_weight_kg"] == pytest.approx(32.0)
    # 32 kg x 4.0% = 1.28 kg DM / 0.6612 = 1.936 -> 1.95 kg as fed.
    assert doe_line["kg_per_head"] == pytest.approx(1.95)
    assert doe_line["dmi_target_kg_per_head"] == pytest.approx(1.28)
    assert doe_line["daily_kg"] == pytest.approx(6 * 1.95)


async def test_the_weaning_age_boundary_and_unknown_ages_in_the_line_mean(
    client: httpx.AsyncClient,
) -> None:
    """Counted from weaning_days (60) on, as before feeding-01: a 60-day kid
    prices its line, a 59-day kid does not; an animal of unknown age is a
    presumptive adult and still counts."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    weaning = GOAT_PROFILE.weaning_days
    async with get_sessionmaker()() as db:
        at_weaning = _orm_animal(farm_id, "FK-60", sex="F", bucket="FEMALE_KIDS", dob_days=weaning)
        before_weaning = _orm_animal(
            farm_id, "FK-59", sex="F", bucket="FEMALE_KIDS", dob_days=weaning - 1
        )
        unknown_age = _orm_animal(farm_id, "FD-UNK", sex="F", bucket="FOUNDATION", dob_days=None)
        db.add_all([at_weaning, before_weaning, unknown_age])
        await db.flush()
        _weigh(db, farm_id, at_weaning, 14.0)
        _weigh(db, farm_id, before_weaning, 8.0)
        _weigh(db, farm_id, unknown_age, 20.0)
        await db.commit()

    lines = json_objects((await get_plan(client, headers))["lines"])
    kids = _line(lines, "FEMALE_KIDS", "LACTATING_60_40")
    assert kids["heads"] == 2
    assert kids["mean_weight_kg"] == pytest.approx(14.0)
    foundation = _line(lines, "FOUNDATION", "LACTATING_60_40")
    assert foundation["mean_weight_kg"] == pytest.approx(20.0)


async def test_a_line_of_only_pre_weaning_kids_falls_back_to_the_unweighed_default(
    client: httpx.AsyncClient,
) -> None:
    """Orphan-weaned kids younger than weaning age, alone on their line, give
    no mean (as before feeding-01): the line is planned like an unweighed
    pen, the seeded default at equal dry matter."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        kid = _orm_animal(farm_id, "MK-45", sex="M", bucket="MALE_KIDS", dob_days=45)
        db.add(kid)
        await db.flush()
        _weigh(db, farm_id, kid, 9.0)
        await db.commit()
    line = _line(
        json_objects((await get_plan(client, headers))["lines"]), "MALE_KIDS", "LACTATING_60_40"
    )
    assert line["basis"] == "flat"
    assert line["mean_weight_kg"] is None
    assert line["dmi_target_kg_per_head"] is None
    # 0.85 kg of the 50:50 (DM 0.7010) re-expressed as 60:40 (DM 0.6612).
    assert line["kg_per_head"] == pytest.approx(0.9)


# ---------------------------------------------------------------------------
# C. Fixed or archived rations of buckets with no animals today stay reachable
# ---------------------------------------------------------------------------
async def _archive_legacy(farm_id: int, bucket: str, kg: float) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            models.BucketFeedSettingHistory(
                farm_id=farm_id, bucket=bucket, previous_kg=kg, new_kg=None, reason="LEGACY_RESET"
            )
        )
        await db.commit()


def _settings_by_bucket(plan: JsonObject) -> dict[str, JsonObject]:
    return {str(row["bucket"]): row for row in json_objects(plan["ration_settings"])}


async def test_a_fixed_bucket_with_no_animals_is_listed_for_reset(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    saved = await client.post(
        "/api/feeding/settings",
        json={"bucket": "PREGNANCY_LATE", "daily_kg_per_head": 1.9},
        headers=headers,
    )
    assert saved.status_code == 204, saved.text
    plan = await get_plan(client, headers)
    assert plan["lines"] == []
    row = _settings_by_bucket(plan)["PREGNANCY_LATE"]
    assert row["setting_kg_per_head"] == pytest.approx(1.9)
    assert row["setting_updated_at"] is not None
    assert row["archived_setting_kg_per_head"] is None
    assert row["archived_setting_at"] is None
    assert row["default_kg_per_head"] == pytest.approx(1.8)
    assert row["supplement_kg"] is None

    reset = await client.delete("/api/feeding/settings/PREGNANCY_LATE", headers=headers)
    assert reset.status_code == 204, reset.text
    assert (await get_plan(client, headers))["ration_settings"] == []


async def test_an_archived_value_of_an_empty_bucket_is_listed_until_acted_on(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _archive_legacy(farm_id, "FOUNDATION", 1.2)
    row = _settings_by_bucket(await get_plan(client, headers))["FOUNDATION"]
    assert row["setting_kg_per_head"] is None
    assert row["archived_setting_kg_per_head"] == pytest.approx(1.2)
    assert row["archived_setting_at"] is not None
    assert row["default_kg_per_head"] == pytest.approx(1.05)

    restored = await client.post(
        "/api/feeding/settings",
        json={"bucket": "FOUNDATION", "daily_kg_per_head": 1.2},
        headers=headers,
    )
    assert restored.status_code == 204, restored.text
    row = _settings_by_bucket(await get_plan(client, headers))["FOUNDATION"]
    assert row["setting_kg_per_head"] == pytest.approx(1.2)
    assert row["archived_setting_kg_per_head"] is None


async def test_a_buck_only_breeding_bucket_lists_its_archived_value_and_supplement(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add(_orm_animal(farm_id, "BUCK-1", sex="M", bucket="BREEDING", dob_days=1000))
        await db.commit()
    await _archive_legacy(farm_id, "BREEDING", 2.0)
    plan = await get_plan(client, headers)
    bucks = _line(json_objects(plan["lines"]), "BREEDING", "MAINTENANCE_75_25")
    assert (bucks["segment"], bucks["editable"]) == ("MALE", False)
    assert bucks["archived_setting_kg_per_head"] == pytest.approx(2.0)
    row = _settings_by_bucket(plan)["BREEDING"]
    assert row["archived_setting_kg_per_head"] == pytest.approx(2.0)
    assert row["supplement_kg"] == pytest.approx(0.5)


async def test_ration_settings_are_farm_scoped_and_skip_untouched_buckets(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="a@farm.in", farm_name="Alpha Farm")
    owner_b = await owner_with_farm(client, email="b@farm.in", farm_name="Beta Farm")
    saved = await client.post(
        "/api/feeding/settings",
        json={"bucket": "RESTING", "daily_kg_per_head": 1.4},
        headers=owner_a,
    )
    assert saved.status_code == 204, saved.text
    assert list(_settings_by_bucket(await get_plan(client, owner_a))) == ["RESTING"]
    assert (await get_plan(client, owner_b))["ration_settings"] == []
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(select(func.count()).select_from(models.BucketFeedSetting))
        ).scalar_one() == 1
