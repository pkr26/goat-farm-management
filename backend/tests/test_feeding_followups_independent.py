"""Independent verification of the wave-1 feeding follow-ups.

Written by the cluster's independent tester, aimed at what the implementer's
own tests (test_feeding_followups.py) leave out:

A. The ammonium-chloride refusal on POST /api/feeding/dispense: an
   acknowledged retry under the refused request's Idempotency-Key, a JSON
   value that only looks like a yes, a backdated record, the ordering against
   the stock check and the unknown-recipe check, a feeder (not the owner),
   an acknowledgement sent where none is needed, the dry-roughage ration, and
   the ingredient spelling a farm might really configure.
B. The per-line mean weight: an estimated date of birth (the purchase form
   has no exact one), a quarantine kid that is not on a creep line, and the
   fixed-ration path's dry-matter target, which reads the same filtered mean.
C. ``ration_settings``: board order, a fixed bucket that does have animals,
   an archived value that a later set and reset supersede, and tenancy of an
   archived value.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from app import models
from app.db import get_sessionmaker
from app.models import (
    Animal,
    AnimalSource,
    AnimalStatus,
    FeedFinishedStock,
    FeedingRecord,
    WeightRecord,
)
from app.models.feed_rules import (
    AMMONIUM_CHLORIDE_INGREDIENT,
    PREGNANT_OR_LACTATING_DOE_BUCKETS,
    recipe_has_urinary_acidifier,
)
from app.models.species import GOAT_PROFILE
from app.seed import FEED_RECIPES
from app.services.feeding import ACIDIFIER_FOR_DOES_DETAIL
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import (
    _orm_animal,
    dispense,
    get_plan,
    mix_ready,
    stock_all,
    worker_headers,
)
from .type_helpers import JsonObject, json_objects

FINISHER = "FATTENING_50_50"
LACTATING = "LACTATING_60_40"
DRY_ROUGHAGE = "DRY_ROUGHAGE_ONLY"
SEEDED_LINES = {code: list(lines) for code, _name, _desc, lines in FEED_RECIPES}


async def _records() -> list[FeedingRecord]:
    async with get_sessionmaker()() as db:
        return list((await db.execute(select(FeedingRecord).order_by(FeedingRecord.id))).scalars())


async def _finished(code: str) -> float:
    async with get_sessionmaker()() as db:
        qty = (
            await db.execute(
                select(FeedFinishedStock.qty_on_hand).where(FeedFinishedStock.recipe_code == code)
            )
        ).scalar_one_or_none()
        return float(qty) if qty is not None else 0.0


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


# ---------------------------------------------------------------------------
# A. The acidifier refusal on the dispense endpoint
# ---------------------------------------------------------------------------
async def test_the_acknowledged_retry_can_reuse_the_refused_requests_key(
    client: httpx.AsyncClient,
) -> None:
    """The feeder records the finisher for RECOVERY, is refused, ticks the
    confirmation and retries with the SAME key (a client may keep it across
    a retry). The refusal claimed nothing, so the retry records once and a
    replay of it is not debited twice; the refused body under that key is
    now a different request."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, FINISHER, batch_kg=40.0)
    keyed = headers | {"Idempotency-Key": "indep-acid-retry"}
    body: dict[str, Any] = {
        "bucket": "RECOVERY",
        "shift": "AFTERNOON",
        "recipe_code": FINISHER,
        "qty_kg": 3.0,
    }
    refused = await client.post("/api/feeding/dispense", json=body, headers=keyed)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL

    acknowledged = body | {"acidifier_acknowledged": True}
    recorded = await client.post("/api/feeding/dispense", json=acknowledged, headers=keyed)
    assert recorded.status_code == 201, recorded.text
    replay = await client.post("/api/feeding/dispense", json=acknowledged, headers=keyed)
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == recorded.json()
    assert [(r.bucket, r.recipe_code, r.qty_kg) for r in await _records()] == [
        ("RECOVERY", FINISHER, 3.0)
    ]
    assert await _finished(FINISHER) == pytest.approx(37.0)

    stale = await client.post("/api/feeding/dispense", json=body, headers=keyed)
    assert stale.status_code == 409, stale.text
    assert len(await _records()) == 1


@pytest.mark.parametrize("value", ["true", "yes", 1, 0, None, [True], {"ok": True}])
async def test_only_a_json_true_counts_as_the_acknowledgement(
    client: httpx.AsyncClient, value: object
) -> None:
    """A deliberate confirmation is a JSON boolean: a string, a number, null
    or a container is a 422 validation error and records nothing."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, FINISHER, batch_kg=20.0)
    response = await dispense(
        client,
        headers,
        bucket="PREGNANCY_LATE",
        recipe_code=FINISHER,
        qty_kg=1.0,
        acidifier_acknowledged=value,
    )
    assert response.status_code == 422, response.text
    assert await _records() == []
    assert await _finished(FINISHER) == pytest.approx(20.0)


async def test_an_explicit_false_is_the_same_refusal_as_omitting_it(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, FINISHER, batch_kg=20.0)
    response = await dispense(
        client,
        headers,
        bucket="BREEDING",
        recipe_code=FINISHER,
        qty_kg=1.0,
        acidifier_acknowledged=False,
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    assert await _records() == []


async def test_a_backdated_finisher_record_for_does_is_refused_too(
    client: httpx.AsyncClient,
) -> None:
    """Catching up yesterday's register is the same write path: an
    unacknowledged backdated record of the finisher for a doe pen is refused,
    an acknowledged one keeps its date."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE farms SET created_at = created_at - interval '30 days' WHERE id = :id"),
            {"id": farm_id},
        )
        await db.commit()
    await mix_ready(client, headers, FINISHER, batch_kg=20.0)
    yesterday = (today() - timedelta(days=1)).isoformat()
    refused = await dispense(
        client,
        headers,
        bucket="PREGNANCY_EARLY",
        recipe_code=FINISHER,
        qty_kg=2.0,
        date=yesterday,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    recorded = await dispense(
        client,
        headers,
        bucket="PREGNANCY_EARLY",
        recipe_code=FINISHER,
        qty_kg=2.0,
        date=yesterday,
        acidifier_acknowledged=True,
    )
    assert recorded.status_code == 201, recorded.text
    assert recorded.json()["date"] == yesterday


async def test_the_refusal_comes_before_the_stock_check_and_writes_nothing(
    client: httpx.AsyncClient,
) -> None:
    """With no finisher mixed, the unacknowledged record still explains the
    doe hazard (not a stock shortage); acknowledged, the stock rule applies."""
    headers = await owner_with_farm(client)
    refused = await dispense(client, headers, bucket="DELIVERY", recipe_code=FINISHER, qty_kg=1.0)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    short = await dispense(
        client,
        headers,
        bucket="DELIVERY",
        recipe_code=FINISHER,
        qty_kg=1.0,
        acidifier_acknowledged=True,
    )
    assert short.status_code == 400, short.text
    assert await _records() == []


async def test_an_unknown_recipe_for_a_doe_bucket_is_still_an_unknown_recipe(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    response = await dispense(
        client, headers, bucket="RECOVERY", recipe_code="NOT_A_RECIPE", qty_kg=1.0
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Unknown recipe NOT_A_RECIPE"


async def test_a_feeder_is_held_to_the_same_rule_and_can_confirm(
    client: httpx.AsyncClient,
) -> None:
    """The person who actually records feed is a FEEDER, not the owner."""
    owner = await owner_with_farm(client)
    await mix_ready(client, owner, FINISHER, batch_kg=20.0)
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    refused = await dispense(client, feeder, bucket="RESTING", recipe_code=FINISHER, qty_kg=1.0)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    recorded = await dispense(
        client,
        feeder,
        bucket="RESTING",
        recipe_code=FINISHER,
        qty_kg=1.0,
        acidifier_acknowledged=True,
    )
    assert recorded.status_code == 201, recorded.text
    assert [(r.bucket, r.recipe_code) for r in await _records()] == [("RESTING", FINISHER)]


async def test_an_acknowledgement_where_none_is_needed_changes_nothing(
    client: httpx.AsyncClient,
) -> None:
    """A stale tick (the client sends it, the rule does not apply) must not
    turn an ordinary record into an error."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, FINISHER, batch_kg=20.0)
    await mix_ready(client, headers, LACTATING, batch_kg=20.0)
    lactating = await dispense(
        client,
        headers,
        bucket="RECOVERY",
        recipe_code=LACTATING,
        qty_kg=2.0,
        acidifier_acknowledged=True,
    )
    assert lactating.status_code == 201, lactating.text
    males = await dispense(
        client,
        headers,
        bucket="MALE_KIDS",
        recipe_code=FINISHER,
        qty_kg=2.0,
        acidifier_acknowledged=True,
    )
    assert males.status_code == 201, males.text
    assert [(r.bucket, r.recipe_code) for r in await _records()] == [
        ("RECOVERY", LACTATING),
        ("MALE_KIDS", FINISHER),
    ]


@pytest.mark.parametrize("bucket", sorted(PREGNANT_OR_LACTATING_DOE_BUCKETS))
async def test_the_dry_roughage_ration_never_needs_the_acknowledgement(
    client: httpx.AsyncClient, bucket: str
) -> None:
    headers = await owner_with_farm(client)
    await stock_all(client, headers, 100.0)
    response = await dispense(client, headers, bucket=bucket, recipe_code=DRY_ROUGHAGE, qty_kg=1.0)
    assert response.status_code == 201, response.text


@pytest.mark.parametrize(
    "spelling",
    [
        "AMMONIUM CHLORIDE (feed grade)",
        "Ammonium chloride 99%",
        "  ammonium   chloride ",
    ],
)
async def test_a_creep_mix_configured_with_ammonium_chloride_is_refused_for_the_recovery_pen(
    client: httpx.AsyncClient, spelling: str
) -> None:
    """The rule reads the configured lines under any spelling a farm might
    type: kids' creep laced with NH4Cl is fed in the nursing does' pen, so it
    needs the confirmation there; the catalog flags it too."""
    headers = await owner_with_farm(client)
    await mix_ready(client, headers, "CREEP", batch_kg=20.0)
    creep = list(SEEDED_LINES["CREEP"])
    first_ingredient, first_kg, first_category = creep[0]
    creep[0] = (first_ingredient, first_kg - 0.5, first_category)
    creep.append((spelling, 0.5, "CONCENTRATE"))
    await _rewrite_recipe("CREEP", creep)

    refused = await dispense(client, headers, bucket="RECOVERY", recipe_code="CREEP", qty_kg=1.0)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ACIDIFIER_FOR_DOES_DETAIL
    flags = {
        recipe["code"]: recipe["urinary_acidifier"]
        for recipe in json_objects(
            (await client.get("/api/feeding/recipes", headers=headers)).json()["recipes"]
        )
    }
    assert flags["CREEP"] is True
    assert flags[FINISHER] is True
    assert flags[LACTATING] is False


def test_the_seeded_finisher_is_the_only_seeded_acidifier_recipe() -> None:
    flagged = sorted(
        code
        for code, lines in SEEDED_LINES.items()
        if recipe_has_urinary_acidifier(line[0] for line in lines)
    )
    assert flagged == [FINISHER]
    assert AMMONIUM_CHLORIDE_INGREDIENT in [line[0] for line in SEEDED_LINES[FINISHER]]


# ---------------------------------------------------------------------------
# B. The per-line mean weight leaves pre-weaning kids out
# ---------------------------------------------------------------------------
def _line(lines: list[JsonObject], bucket: str, recipe: str) -> JsonObject:
    matches = [line for line in lines if line["bucket"] == bucket and line["recipe_code"] == recipe]
    assert len(matches) == 1, (bucket, recipe, lines)
    return matches[0]


def _estimated_animal(
    farm_id: int, tag: str, *, sex: str, bucket: str, estimated_age_days: int
) -> Animal:
    """An animal with only an ESTIMATED date of birth (the usual purchase)."""
    return Animal(
        farm_id=farm_id,
        tag_number=tag,
        breed="Osmanabadi",
        sex=sex,
        source=AnimalSource.BORN.value,
        current_bucket=bucket,
        status=AnimalStatus.ACTIVE.value,
        date_of_birth=None,
        estimated_dob=today() - timedelta(days=estimated_age_days),
        cull_candidate=False,
        movement_restricted=False,
        suspected_scheduled_disease=False,
    )


async def _weigh_all(farm_id: int, weights: list[tuple[Animal, float]], on: date) -> None:
    async with get_sessionmaker()() as db:
        for animal, kg in weights:
            db.add(WeightRecord(farm_id=farm_id, animal_id=animal.id, date=on, weight_kg=kg))
        await db.commit()


async def test_an_estimated_age_under_weaning_keeps_a_kid_out_of_the_line_mean(
    client: httpx.AsyncClient,
) -> None:
    """Coalesced DOB: a kid whose only age is an estimate (weaning_days - 1)
    is left out; one estimated at weaning_days is in."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    weaning = GOAT_PROFILE.weaning_days
    async with get_sessionmaker()() as db:
        adult = _estimated_animal(
            farm_id, "EST-A", sex="F", bucket="FOUNDATION", estimated_age_days=700
        )
        young = _estimated_animal(
            farm_id, "EST-Y", sex="F", bucket="FOUNDATION", estimated_age_days=weaning - 1
        )
        weaned = _estimated_animal(
            farm_id, "EST-W", sex="F", bucket="FOUNDATION", estimated_age_days=weaning
        )
        db.add_all([adult, young, weaned])
        await db.commit()
    await _weigh_all(farm_id, [(adult, 30.0), (young, 6.0), (weaned, 12.0)], today())

    line = _line(json_objects((await get_plan(client, headers))["lines"]), "FOUNDATION", LACTATING)
    assert line["heads"] == 3
    assert line["basis"] == "weight"
    assert line["mean_weight_kg"] == pytest.approx(21.0)  # (30 + 12) / 2, the 6 kg kid out


async def test_a_quarantine_kid_does_not_price_the_quarantine_ration(
    client: httpx.AsyncClient,
) -> None:
    """A 45-day kid bought with its group sits in QUARANTINE (no creep line
    exists there): billed as a head, never pricing the adults' stover."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        adults = [
            _orm_animal(farm_id, f"Q-AD{n}", sex="F", bucket="QUARANTINE", dob_days=800)
            for n in range(2)
        ]
        kid = _orm_animal(farm_id, "Q-KID", sex="M", bucket="QUARANTINE", dob_days=45)
        db.add_all([*adults, kid])
        await db.commit()
    await _weigh_all(farm_id, [(adults[0], 28.0), (adults[1], 32.0), (kid, 8.0)], today())

    line = _line(
        json_objects((await get_plan(client, headers))["lines"]), "QUARANTINE", DRY_ROUGHAGE
    )
    assert line["heads"] == 3
    assert line["mean_weight_kg"] == pytest.approx(30.0)
    # 30 kg x 3.0% = 0.9 kg dry matter: the target reads the filtered mean.
    assert line["dmi_target_kg_per_head"] == pytest.approx(0.9)


async def test_a_fixed_ration_judges_its_shortfall_against_the_adults_mean(
    client: httpx.AsyncClient,
) -> None:
    """On a fixed RECOVERY ration the dry-matter target (what the "below the
    dry-matter need" flag compares against) must be the does' 36 kg, not a
    mean dragged down by an orphan kid eating from the doe line."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        doe = _orm_animal(farm_id, "FX-DOE", sex="F", bucket="RECOVERY", dob_days=1000)
        orphan = _orm_animal(farm_id, "FX-ORPH", sex="F", bucket="RECOVERY", dob_days=30)
        db.add_all([doe, orphan])
        await db.commit()
    await _weigh_all(farm_id, [(doe, 36.0), (orphan, 6.0)], today())
    saved = await client.post(
        "/api/feeding/settings",
        json={"bucket": "RECOVERY", "daily_kg_per_head": 1.5},
        headers=headers,
    )
    assert saved.status_code == 204, saved.text

    line = _line(json_objects((await get_plan(client, headers))["lines"]), "RECOVERY", LACTATING)
    assert line["heads"] == 2
    assert line["kg_per_head"] == pytest.approx(1.5)
    assert line["setting_source"] == "override"
    assert line["mean_weight_kg"] == pytest.approx(36.0)
    assert line["dmi_target_kg_per_head"] == pytest.approx(1.44)  # 36 x 4.0%


async def test_an_old_weighing_of_a_now_weaned_kid_still_prices_its_line(
    client: httpx.AsyncClient,
) -> None:
    """The exclusion is by age TODAY, not by age at the weighing: a kid
    weighed at 40 days and now 70 days old is a weaned kid of its line."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        kid = _orm_animal(farm_id, "MK-70", sex="M", bucket="MALE_KIDS", dob_days=70)
        db.add(kid)
        await db.commit()
    await _weigh_all(farm_id, [(kid, 9.0)], today() - timedelta(days=30))
    line = _line(json_objects((await get_plan(client, headers))["lines"]), "MALE_KIDS", LACTATING)
    assert line["basis"] == "weight"
    assert line["mean_weight_kg"] == pytest.approx(9.0)


# ---------------------------------------------------------------------------
# C. ration_settings on the plan
# ---------------------------------------------------------------------------
def _settings(plan: JsonObject) -> list[JsonObject]:
    return json_objects(plan["ration_settings"])


async def _archive_legacy(farm_id: int, bucket: str, kg: float) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            models.BucketFeedSettingHistory(
                farm_id=farm_id, bucket=bucket, previous_kg=kg, new_kg=None, reason="LEGACY_RESET"
            )
        )
        await db.commit()


async def test_ration_settings_follow_board_order_and_include_occupied_buckets(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add(_orm_animal(farm_id, "RS-DOE", sex="F", bucket="RESTING", dob_days=900))
        await db.commit()
    for bucket, kg in (("MALE_KIDS", 0.9), ("RESTING", 1.3), ("QUARANTINE", 1.1)):
        saved = await client.post(
            "/api/feeding/settings",
            json={"bucket": bucket, "daily_kg_per_head": kg},
            headers=headers,
        )
        assert saved.status_code == 204, saved.text
    await _archive_legacy(farm_id, "BREEDING", 2.0)

    async with get_sessionmaker()() as db:
        board = {
            str(code): int(order)
            for code, order in (
                await db.execute(text("SELECT code, sort_order FROM bucket_definitions"))
            ).all()
        }
    rows = _settings(await get_plan(client, headers))
    buckets = [str(row["bucket"]) for row in rows]
    assert sorted(buckets) == ["BREEDING", "MALE_KIDS", "QUARANTINE", "RESTING"]
    assert buckets == sorted(buckets, key=lambda code: board[code])
    by_bucket = {str(row["bucket"]): row for row in rows}
    # A bucket with animals today is listed as well (the client de-duplicates).
    assert by_bucket["RESTING"]["setting_kg_per_head"] == pytest.approx(1.3)
    assert by_bucket["BREEDING"]["setting_kg_per_head"] is None
    assert by_bucket["BREEDING"]["archived_setting_kg_per_head"] == pytest.approx(2.0)
    assert by_bucket["BREEDING"]["supplement_kg"] == pytest.approx(0.5)
    assert all(by_bucket[code]["supplement_kg"] is None for code in ("MALE_KIDS", "QUARANTINE"))


async def test_an_archived_value_disappears_once_set_and_reset(
    client: httpx.AsyncClient,
) -> None:
    """The archived value is offered only until the farm acts on that bucket:
    a later SET and RESET leave nothing to list."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _archive_legacy(farm_id, "PREGNANCY_LATE", 2.4)
    assert [row["bucket"] for row in _settings(await get_plan(client, headers))] == [
        "PREGNANCY_LATE"
    ]
    saved = await client.post(
        "/api/feeding/settings",
        json={"bucket": "PREGNANCY_LATE", "daily_kg_per_head": 1.9},
        headers=headers,
    )
    assert saved.status_code == 204, saved.text
    rows = _settings(await get_plan(client, headers))
    assert [(row["setting_kg_per_head"], row["archived_setting_kg_per_head"]) for row in rows] == [
        (1.9, None)
    ]
    reset = await client.delete("/api/feeding/settings/PREGNANCY_LATE", headers=headers)
    assert reset.status_code == 204, reset.text
    assert _settings(await get_plan(client, headers)) == []


async def test_an_archived_value_is_never_shown_to_another_farm(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="a@farm.in", farm_name="Alpha Farm")
    owner_b = await owner_with_farm(client, email="b@farm.in", farm_name="Beta Farm")
    await _archive_legacy(int(owner_a["X-Farm-Id"]), "FOUNDATION", 1.4)
    assert [row["bucket"] for row in _settings(await get_plan(client, owner_a))] == ["FOUNDATION"]
    assert _settings(await get_plan(client, owner_b)) == []


async def test_a_feeder_sees_the_ration_settings_of_an_empty_bucket(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    saved = await client.post(
        "/api/feeding/settings",
        json={"bucket": "DELIVERY", "daily_kg_per_head": 2.0},
        headers=owner,
    )
    assert saved.status_code == 204, saved.text
    feeder = await worker_headers(client, owner, "FEEDER", "feeder@farm.in")
    rows = _settings(await get_plan(client, feeder))
    assert [(row["bucket"], row["setting_kg_per_head"]) for row in rows] == [("DELIVERY", 2.0)]
