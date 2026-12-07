"""feeding-fu-05, independent verification.

A quarantined doe nursing kids born there, or at gestation day 100 or more of
an open pregnancy, eats LACTATING_60_40 after the arrival rest days. These
tests check, beyond the implementer's own, that such a doe is fed her amount
class's ration in every neighbouring case:

* each class line prices on its own does' weights (never averaged with the
  quarantine maintenance does), at the class pen's intake, and the clamp is
  anchored on the class pen's amount;
* the class pen's fixed farm ration (and its reset) reaches the line; a
  fixed QUARANTINE ration still fixes the stover and maintenance lines;
* the real pregnancy and recovery pens are untouched;
* a dam whose litter all died drops back to the quarantine maintenance
  ration, while one surviving kid keeps her nursing;
* the stover-day boundary (quarantine day 3) and the day-100 count on the
  stover line;
* the arrival-rest duty names a late-pregnant doe only on her own batch's
  PENDING duty, and never below day 100;
* farms never see each other's settings or does.

Dates are offsets from the farm's today or a pinned plan date, so every
gestation and quarantine day below is exact whatever day the suite runs.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, Farm
from app.models.feed_rules import (
    DRY_ROUGHAGE,
    GOAT_BUCKET_KG_PER_HEAD,
    SEEDED_RECIPE_DM_FRACTION,
    amount_class_for,
    dm_scaled_as_fed_kg,
    seeded_flat_kg,
)
from app.services.feeding import feeding_plan
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import make_doe, post_kidding, worker_headers
from .test_breeding_unrecorded_service import (
    batch_tasks,
    buy_batch,
    by_key,
    kids_of,
    plan_lines,
    recorded,
)
from .type_helpers import Headers, JsonObject

LACTATING = "LACTATING_60_40"
MAINTENANCE = "MAINTENANCE_75_25"


def iso(day: date) -> str:
    return day.isoformat()


def quarantine(lines: list[JsonObject]) -> list[JsonObject]:
    return [line for line in lines if line["bucket"] == "QUARANTINE"]


def one(lines: list[JsonObject], recipe: str, amount_class: str | None = None) -> JsonObject:
    matches = [
        line
        for line in lines
        if line["recipe_code"] == recipe and line.get("amount_class") == amount_class
    ]
    assert len(matches) == 1, lines
    return matches[0]


async def weigh(client: httpx.AsyncClient, owner: Headers, animal_id: int, kg: float) -> None:
    resp = await client.post(
        f"/api/animals/{animal_id}/weight",
        json={"weight_kg": kg, "date": iso(today())},
        headers=owner,
    )
    assert resp.status_code == 201, resp.text


async def fix_ration(client: httpx.AsyncClient, owner: Headers, bucket: str, kg: float) -> None:
    resp = await client.post(
        "/api/feeding/settings", json={"bucket": bucket, "daily_kg_per_head": kg}, headers=owner
    )
    assert resp.status_code == 204, resp.text


async def kid_in_quarantine(
    client: httpx.AsyncClient, owner: Headers, dam: int, bought: date, kids: int = 2
) -> None:
    """Record ``dam`` bought in kid (service 140 days before purchase) and her
    kidding on quarantine day 5."""
    body = await recorded(client, owner, dam, bought - timedelta(days=140), bought)
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=4)),
        kids=[{"sex": "M"}, {"sex": "F"}][:kids],
    )
    assert kidded.status_code == 201, kidded.text


# ---------------------------------------------------------------------------
# D1. Each class prices on its own does, at its own pen's intake and clamp
# ---------------------------------------------------------------------------
async def test_each_quarantine_line_prices_on_its_own_does_weights(
    client: httpx.AsyncClient,
) -> None:
    """Quarantine day 11: an open doe (25 kg), a dam nursing twins (30 kg), a
    doe at gestation day 110 (40 kg) and one at day 140 (unweighed). Each line
    reads only its own does' mean weight and its own pen's intake: the open
    doe's 3.0% is never averaged with the 4.0% dam or the 3.5% late does."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (plain, dam, late, near) = await buy_batch(client, owner, bought, count=4)
    await kid_in_quarantine(client, owner, dam, bought)
    await recorded(client, owner, late, today() - timedelta(days=110), bought)
    await recorded(client, owner, near, today() - timedelta(days=140), bought)
    await weigh(client, owner, plain, 25)
    await weigh(client, owner, dam, 30)
    await weigh(client, owner, late, 40)

    lines = quarantine(await plan_lines(client, owner))
    lactating_dm = SEEDED_RECIPE_DM_FRACTION[LACTATING]

    open_line = one(lines, MAINTENANCE)
    assert open_line["mean_weight_kg"] == pytest.approx(25)
    assert open_line["dmi_target_kg_per_head"] == pytest.approx(0.75)
    assert open_line["kg_per_head"] == pytest.approx(
        dm_scaled_as_fed_kg(25, 3.0, SEEDED_RECIPE_DM_FRACTION[MAINTENANCE], 1.25)
    )
    assert open_line["heads"] == 1

    nursing = one(lines, LACTATING, "RECOVERY")
    assert nursing["mean_weight_kg"] == pytest.approx(30)
    assert nursing["dmi_target_kg_per_head"] == pytest.approx(1.2)
    assert nursing["kg_per_head"] == pytest.approx(dm_scaled_as_fed_kg(30, 4.0, lactating_dm, 1.9))

    late_line = one(lines, LACTATING, "PREGNANCY_LATE")
    assert late_line["mean_weight_kg"] == pytest.approx(40)
    assert late_line["dmi_target_kg_per_head"] == pytest.approx(1.4)
    assert late_line["kg_per_head"] == pytest.approx(
        dm_scaled_as_fed_kg(40, 3.5, lactating_dm, 1.8)
    )

    near_line = one(lines, LACTATING, "DELIVERY")
    assert near_line["mean_weight_kg"] is None
    assert near_line["basis"] == "flat"
    assert near_line["kg_per_head"] == pytest.approx(1.85)

    # One physical ration: the three 60:40 lines share the allocation, and
    # the day's total is the sum of what each line's does eat.
    allocations = {line["allocation_id"] for line in lines if line["recipe_code"] == LACTATING}
    assert allocations == {"QUARANTINE:LACTATING_60_40"}
    assert sum(line["heads"] for line in lines) == 4
    for line in lines:
        assert line["daily_kg"] == pytest.approx(line["heads"] * line["kg_per_head"], abs=0.001)


async def test_the_clamp_is_anchored_on_the_class_amount(client: httpx.AsyncClient) -> None:
    """A mis-keyed 120 kg weighing of a nursing dam is clamped at twice the
    RECOVERY amount (3.8 kg), not twice the old quarantine 60:40 amount
    (about 2.27 kg); a 10 kg weighing is held at half of it (0.95 kg)."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (heavy, light) = await buy_batch(client, owner, bought, count=2)
    await kid_in_quarantine(client, owner, heavy, bought)
    await weigh(client, owner, heavy, 120)
    line = one(quarantine(await plan_lines(client, owner)), LACTATING, "RECOVERY")
    assert line["kg_per_head"] == pytest.approx(2 * GOAT_BUCKET_KG_PER_HEAD["RECOVERY"])
    assert line["kg_per_head"] == pytest.approx(3.8)
    assert line["basis"] == "weight"

    other = await owner_with_farm(client, "light-dam@farm.in", "Beta Farm")
    _batch, (dam,) = await buy_batch(client, other, bought)
    await kid_in_quarantine(client, other, dam, bought)
    await weigh(client, other, dam, 10)
    line = one(quarantine(await plan_lines(client, other)), LACTATING, "RECOVERY")
    assert line["kg_per_head"] == pytest.approx(0.95)
    assert light  # the first farm's second doe is an open arrival


async def test_overdue_does_past_day_150_stay_on_the_delivery_amount(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, does = await buy_batch(client, owner, bought, count=3)
    for doe, gestation in zip(does, (149, 155, 170), strict=True):
        await recorded(client, owner, doe, today() - timedelta(days=gestation), bought)
    line = one(quarantine(await plan_lines(client, owner)), LACTATING, "DELIVERY")
    assert line["heads"] == 3
    assert line["kg_per_head"] == pytest.approx(1.85)


# ---------------------------------------------------------------------------
# D1. The farm setting each line follows
# ---------------------------------------------------------------------------
async def test_a_fixed_recovery_ration_beats_the_weighing_and_its_reset_restores_it(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (dam,) = await buy_batch(client, owner, bought)
    await kid_in_quarantine(client, owner, dam, bought)
    await weigh(client, owner, dam, 30)
    weighed_kg = dm_scaled_as_fed_kg(30, 4.0, SEEDED_RECIPE_DM_FRACTION[LACTATING], 1.9)

    await fix_ration(client, owner, "RECOVERY", 2.0)
    line = one(quarantine(await plan_lines(client, owner)), LACTATING, "RECOVERY")
    assert line["kg_per_head"] == pytest.approx(2.0)
    assert line["setting_source"] == "override"
    assert line["setting_updated_at"] is not None
    assert line["basis"] == "flat"
    # The weighed facts stay reported, so a low fixed amount can be flagged.
    assert line["automatic_kg_per_head"] == pytest.approx(weighed_kg)
    assert line["dmi_target_kg_per_head"] == pytest.approx(1.2)
    assert line["editable"] is False

    reset = await client.delete("/api/feeding/settings/RECOVERY", headers=owner)
    assert reset.status_code == 204, reset.text
    line = one(quarantine(await plan_lines(client, owner)), LACTATING, "RECOVERY")
    assert line["kg_per_head"] == pytest.approx(weighed_kg)
    assert line["setting_source"] == "default"
    assert line["setting_kg_per_head"] is None
    assert line["basis"] == "weight"


async def test_each_class_follows_only_its_own_pens_setting(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (plain, dam, late, near) = await buy_batch(client, owner, bought, count=4)
    await kid_in_quarantine(client, owner, dam, bought)
    await recorded(client, owner, late, today() - timedelta(days=110), bought)
    await recorded(client, owner, near, today() - timedelta(days=140), bought)
    assert plain
    await fix_ration(client, owner, "DELIVERY", 2.2)
    await fix_ration(client, owner, "QUARANTINE", 1.1)

    lines = quarantine(await plan_lines(client, owner))
    assert one(lines, LACTATING, "DELIVERY")["kg_per_head"] == pytest.approx(2.2)
    assert one(lines, LACTATING, "DELIVERY")["setting_source"] == "override"
    assert one(lines, LACTATING, "PREGNANCY_LATE")["kg_per_head"] == pytest.approx(1.8)
    assert one(lines, LACTATING, "PREGNANCY_LATE")["setting_source"] == "default"
    assert one(lines, LACTATING, "RECOVERY")["kg_per_head"] == pytest.approx(1.9)
    assert one(lines, LACTATING, "RECOVERY")["setting_source"] == "default"
    # The quarantine pen's own fixed ration reaches its open doe only.
    maintenance = one(lines, MAINTENANCE)
    assert maintenance["kg_per_head"] == pytest.approx(1.1)
    assert maintenance["setting_source"] == "override"


async def test_a_fixed_quarantine_ration_still_fixes_the_stover_days(
    client: httpx.AsyncClient,
) -> None:
    """Unchanged from before the fix: the stover line follows the quarantine
    pen's fixed ration, and the late-pregnant count rides along with it."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=1)
    _batch, (late, plain) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, late, today() - timedelta(days=140), bought)
    assert plain
    await fix_ration(client, owner, "QUARANTINE", 1.0)
    await fix_ration(client, owner, "DELIVERY", 2.4)
    (stover,) = quarantine(await plan_lines(client, owner))
    assert stover["recipe_code"] == DRY_ROUGHAGE
    assert stover["kg_per_head"] == pytest.approx(1.0)
    assert stover["setting_source"] == "override"
    assert stover["late_pregnant_heads"] == 1
    assert stover["amount_class"] is None


# ---------------------------------------------------------------------------
# D1. Neighbours that must not change
# ---------------------------------------------------------------------------
async def test_the_real_pregnancy_pens_are_untouched(client: httpx.AsyncClient) -> None:
    """A herd doe recorded at gestation day 110 moves to PREGNANCY_LATE and one
    at day 140 to DELIVERY: their pens' own lines, no amount class."""
    owner = await owner_with_farm(client)
    late = await make_doe(client, owner, "PL-1", weight_kg=None)
    near = await make_doe(client, owner, "DL-1", weight_kg=None)
    await recorded(client, owner, int(late["id"]), today() - timedelta(days=110), today())
    await recorded(client, owner, int(near["id"]), today() - timedelta(days=140), today())
    lines = await plan_lines(client, owner)
    by_bucket = {line["bucket"]: line for line in lines}
    assert set(by_bucket) == {"PREGNANCY_LATE", "DELIVERY"}, lines
    for bucket, kg in (("PREGNANCY_LATE", 1.8), ("DELIVERY", 1.85)):
        line = by_bucket[bucket]
        assert line["recipe_code"] == LACTATING
        assert line["segment"] == "ALL"
        assert line["amount_class"] is None
        assert line["late_pregnant_heads"] is None
        assert line["editable"] is True
        assert line["kg_per_head"] == pytest.approx(kg)
        assert line["line_id"] == f"{bucket}:{LACTATING}:all"


async def test_one_surviving_kid_keeps_the_dam_nursing(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (dam,) = await buy_batch(client, owner, bought)
    await kid_in_quarantine(client, owner, dam, bought)
    first, _second = await kids_of(dam)
    died = await client.post(
        f"/api/animals/{first.id}/status",
        json={"new_status": "DEAD", "date": iso(bought + timedelta(days=6))},
        headers=owner,
    )
    assert died.status_code == 200, died.text
    line = one(quarantine(await plan_lines(client, owner)), LACTATING, "RECOVERY")
    assert line["kg_per_head"] == pytest.approx(1.9)
    assert line["heads"] == 1


async def test_a_dam_whose_whole_litter_died_is_back_on_the_quarantine_ration(
    client: httpx.AsyncClient,
) -> None:
    """The documented P2 rider (Q14): she is no longer nursing and her
    pregnancy is closed, so she is fed the quarantine maintenance ration."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (dam,) = await buy_batch(client, owner, bought)
    await kid_in_quarantine(client, owner, dam, bought)
    for kid in await kids_of(dam):
        died = await client.post(
            f"/api/animals/{kid.id}/status",
            json={"new_status": "DEAD", "date": iso(bought + timedelta(days=6))},
            headers=owner,
        )
        assert died.status_code == 200, died.text
    (line,) = quarantine(await plan_lines(client, owner))
    assert line["recipe_code"] == MAINTENANCE
    assert line["amount_class"] is None
    assert line["segment"] == "ALL"
    assert line["kg_per_head"] == pytest.approx(1.25)


async def test_a_late_pregnancy_lost_in_quarantine_ends_the_class_and_the_count(
    client: httpx.AsyncClient,
) -> None:
    """A doe at gestation day 120 aborts: her pregnancy is no longer open, so
    she is neither classed after the rest days nor counted on the stover."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (doe,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, doe, today() - timedelta(days=120), bought)
    assert one(quarantine(await plan_lines(client, owner)), LACTATING, "PREGNANCY_LATE")
    lost = await client.post(
        f"/api/breeding/{br['id']}/abort",
        json={"loss_date": iso(today()), "cause": "UNKNOWN"},
        headers=owner,
    )
    assert lost.status_code == 200, lost.text
    (line,) = quarantine(await plan_lines(client, owner))
    assert (line["recipe_code"], line["amount_class"]) == (MAINTENANCE, None)
    assert line["kg_per_head"] == pytest.approx(1.25)

    resting = await owner_with_farm(client, "lost-on-stover@farm.in", "Beta Farm")
    bought = today() - timedelta(days=1)
    _batch, (doe,) = await buy_batch(client, resting, bought)
    br = await recorded(client, resting, doe, today() - timedelta(days=120), bought)
    (stover,) = quarantine(await plan_lines(client, resting))
    assert stover["late_pregnant_heads"] == 1
    lost = await client.post(
        f"/api/breeding/{br['id']}/abort",
        json={"loss_date": iso(today()), "cause": "UNKNOWN"},
        headers=resting,
    )
    assert lost.status_code == 200, lost.text
    (stover,) = quarantine(await plan_lines(client, resting))
    assert stover["recipe_code"] == DRY_ROUGHAGE
    assert stover["late_pregnant_heads"] is None


# ---------------------------------------------------------------------------
# D1 / D2. The stover-day boundary and the count
# ---------------------------------------------------------------------------
async def test_quarantine_day_three_is_the_last_stover_day_and_day_four_is_classed(
    client: httpx.AsyncClient,
) -> None:
    on_stover = await owner_with_farm(client)
    _batch, (doe,) = await buy_batch(client, on_stover, today() - timedelta(days=2))
    await recorded(client, on_stover, doe, today() - timedelta(days=140), today() - timedelta(2))
    (stover,) = quarantine(await plan_lines(client, on_stover))
    assert stover["recipe_code"] == DRY_ROUGHAGE
    assert stover["kg_per_head"] == pytest.approx(seeded_flat_kg("QUARANTINE", DRY_ROUGHAGE))
    assert stover["late_pregnant_heads"] == 1

    classed = await owner_with_farm(client, "day-four@farm.in", "Beta Farm")
    _batch, (doe,) = await buy_batch(client, classed, today() - timedelta(days=3))
    await recorded(client, classed, doe, today() - timedelta(days=140), today() - timedelta(3))
    (line,) = quarantine(await plan_lines(client, classed))
    assert line["recipe_code"] == LACTATING
    assert line["amount_class"] == "DELIVERY"
    assert line["kg_per_head"] == pytest.approx(1.85)
    assert line["late_pregnant_heads"] is None


async def test_the_stover_line_counts_does_from_day_100_only(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=1)
    _batch, does = await buy_batch(client, owner, bought, count=4)
    for doe, gestation in zip(does[:3], (99, 100, 160), strict=True):
        await recorded(client, owner, doe, today() - timedelta(days=gestation), bought)
    (stover,) = quarantine(await plan_lines(client, owner))
    assert stover["heads"] == 4
    # Days 100 and 160; day 99 and the open doe are not late.
    assert stover["late_pregnant_heads"] == 2
    # The count changes no amount.
    assert stover["kg_per_head"] == pytest.approx(seeded_flat_kg("QUARANTINE", DRY_ROUGHAGE))


async def test_the_plan_class_matches_the_pure_twin_day_by_day(
    client: httpx.AsyncClient,
) -> None:
    """One doe in quarantine, the plan read on pinned days from gestation 95
    to 175: the SQL class agrees with amount_class_for on every day."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=5)
    service = today() - timedelta(days=95)
    _batch, (doe,) = await buy_batch(client, owner, bought)
    await recorded(client, owner, doe, service, bought)
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        for gestation in (95, 99, 100, 101, 120, 134, 135, 136, 150, 175):
            ref = service + timedelta(days=gestation)
            (line,) = [
                row for row in await feeding_plan(db, farm, ref) if row["bucket"] == "QUARANTINE"
            ]
            expected = amount_class_for(
                "QUARANTINE",
                nursing=False,
                gestation_day=gestation,
                recipe_code=str(line["recipe_code"]),
            )
            assert line["amount_class"] == expected, (gestation, line)
            if expected is not None:
                assert line["recipe_code"] == LACTATING
                assert line["kg_per_head"] == pytest.approx(GOAT_BUCKET_KG_PER_HEAD[expected])
            else:
                assert line["recipe_code"] == MAINTENANCE


# ---------------------------------------------------------------------------
# D2. The arrival-rest duty
# ---------------------------------------------------------------------------
async def test_a_manager_recording_a_day_140_arrival_names_her_on_her_batch_only(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    manager = await worker_headers(client, owner, "MANAGER", "manager-fu05@farm.in")
    bought = today() - timedelta(days=1)
    batch_a, (late,) = await buy_batch(client, owner, bought)
    batch_b, (_other,) = await buy_batch(client, owner, bought)
    body = await recorded(client, manager, late, today() - timedelta(days=140), bought)
    assert body["outcome"] == "CONFIRMED_PREGNANT"

    (duty_a,) = by_key(await batch_tasks(farm_id, batch_a), "quarantine_rest")
    (duty_b,) = by_key(await batch_tasks(farm_id, batch_b), "quarantine_rest")
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, late)
        assert animal is not None
        tag = animal.tag_number
    assert duty_a.title_args["late_pregnant_tags"] == [tag]
    assert duty_a.status == "PENDING"
    assert "late_pregnant_tags" not in duty_b.title_args
    # No other duty of either batch carries the list.
    for batch in (batch_a, batch_b):
        for duty in await batch_tasks(farm_id, batch):
            if duty.title_key != "quarantine_rest":
                assert "late_pregnant_tags" not in duty.title_args, duty.title_key


async def test_a_day_99_arrival_is_not_named(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=1)
    batch_id, (doe,) = await buy_batch(client, owner, bought)
    await recorded(client, owner, doe, today() - timedelta(days=99), bought)
    (duty,) = by_key(await batch_tasks(farm_id, batch_id), "quarantine_rest")
    assert "late_pregnant_tags" not in duty.title_args


async def test_a_herd_doe_recorded_late_outside_quarantine_touches_no_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe = await make_doe(client, owner, "HD-1", weight_kg=None)
    bought = today() - timedelta(days=1)
    batch_id, _ = await buy_batch(client, owner, bought)
    farm_id = int(owner["X-Farm-Id"])
    body = await recorded(client, owner, int(doe["id"]), today() - timedelta(days=140), today())
    assert body["outcome"] == "CONFIRMED_PREGNANT"
    (duty,) = by_key(await batch_tasks(farm_id, batch_id), "quarantine_rest")
    assert "late_pregnant_tags" not in duty.title_args


# ---------------------------------------------------------------------------
# Tenancy
# ---------------------------------------------------------------------------
async def test_another_farms_setting_and_does_never_reach_this_plan(
    client: httpx.AsyncClient,
) -> None:
    mine = await owner_with_farm(client)
    theirs = await owner_with_farm(client, "neighbour@farm.in", "Beta Farm")
    bought = today() - timedelta(days=10)
    _batch, (dam,) = await buy_batch(client, mine, bought)
    await kid_in_quarantine(client, mine, dam, bought)
    _batch, (their_doe, their_dam) = await buy_batch(client, theirs, bought, count=2)
    await recorded(client, theirs, their_doe, today() - timedelta(days=120), bought)
    await kid_in_quarantine(client, theirs, their_dam, bought)
    await fix_ration(client, theirs, "RECOVERY", 3.0)
    await fix_ration(client, theirs, "PREGNANCY_LATE", 2.5)

    lines = quarantine(await plan_lines(client, mine))
    assert [(line["recipe_code"], line["amount_class"]) for line in lines] == [
        (LACTATING, "RECOVERY")
    ]
    assert lines[0]["heads"] == 1
    assert lines[0]["kg_per_head"] == pytest.approx(1.9)
    assert lines[0]["setting_source"] == "default"

    theirs_lines = quarantine(await plan_lines(client, theirs))
    assert one(theirs_lines, LACTATING, "RECOVERY")["kg_per_head"] == pytest.approx(3.0)
    assert one(theirs_lines, LACTATING, "PREGNANCY_LATE")["kg_per_head"] == pytest.approx(2.5)
