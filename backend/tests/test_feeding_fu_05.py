"""feeding-fu-05: quarantined does nursing or late in pregnancy are fed their
own class's amount, and a late-pregnant arrival is flagged on the stover days.

breeding-01 put a QUARANTINE doe at gestation day 100 or more of an open
pregnancy, or nursing kids born there, on LACTATING_60_40 after the arrival
rest days, but at QUARANTINE's amount: 1.25 kg of 75:25 converted at equal dry
matter to about 1.15 kg of 60:40 and, when weighed, 3.0% of body weight. The
farm's own plan gives the same doe 1.9 kg and 4.0% in RECOVERY, 1.8 kg and
3.5% in PREGNANCY_LATE and 1.85 kg and 3.5% in DELIVERY. A doe bought in kid
that kids twins on quarantine day 5 got about 60% of her planned dry matter
for the 40 days she nursed them there.

Now such a doe eats on a line of her own (segment AMOUNT_CLASS) at the
RECOVERY, PREGNANCY_LATE or DELIVERY amount and intake, following that pen's
fixed farm ration, never QUARANTINE's. The dry-stover rest days (a deliberate
protocol, the vet's call in Q14) are unchanged, but their line counts the
late-pregnant does on them, and her batch's arrival-rest duty names her.

Dates are offsets from the purchase date, so every gestation and quarantine
day below is exact whatever day the suite runs.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, Bucket, Farm, Task
from app.models.feed_rules import (
    AMOUNT_CLASS_BUCKETS,
    AMOUNT_CLASS_DELIVERY_GESTATION_DAY,
    BUCKET_DMI_PCT_BW,
    BUCKET_PRIMARY_RECIPE,
    DRY_ROUGHAGE,
    GOAT_BUCKET_KG_PER_HEAD,
    amount_class_for,
    creep_band_label,
    creep_daily_kg,
    seeded_flat_kg,
)
from app.models.species import GOAT_PROFILE
from app.services.breeding import (
    DELIVERY_MOVE_GESTATION_DAY,
    QUARANTINE_REST_LATE_PREGNANT_TAGS_MAX,
    note_late_pregnant_arrival,
    pregnancy_bucket_for,
)
from app.services.feeding import feeding_plan, recipe_for_animal
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import post_kidding
from .test_breeding_unrecorded_service import (
    batch_tasks,
    buy_batch,
    by_key,
    plan_lines,
    recorded,
)
from .type_helpers import Headers, JsonObject

LACTATING = "LACTATING_60_40"


def iso(day: date) -> str:
    return day.isoformat()


def quarantine(lines: list[JsonObject]) -> list[JsonObject]:
    return [line for line in lines if line["bucket"] == "QUARANTINE"]


def classed(lines: list[JsonObject], amount_class: str) -> JsonObject:
    (line,) = [
        line
        for line in quarantine(lines)
        if line["recipe_code"] == LACTATING and line.get("amount_class") == amount_class
    ]
    return line


async def tag_of(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.tag_number


async def nursing_dam(client: httpx.AsyncClient, owner: Headers, *, quarantine_day: int) -> int:
    """A doe bought in kid that kids twins on quarantine day 5 (bought on day
    1), seen on ``quarantine_day``. Returns the dam's id."""
    bought = today() - timedelta(days=quarantine_day - 1)
    _batch, (dam,) = await buy_batch(client, owner, bought)
    body = await recorded(client, owner, dam, bought - timedelta(days=140), bought)
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=4)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidded.status_code == 201, kidded.text
    return dam


# ---------------------------------------------------------------------------
# D1. The amount
# ---------------------------------------------------------------------------
async def test_an_unweighed_nursing_dam_in_quarantine_gets_the_recovery_amount(
    client: httpx.AsyncClient,
) -> None:
    """Scenario 1: day 11 of quarantine, twins 6 days old (milk-fed). Before
    the fix her line read 'Lactating 60:40' at about 1.15 kg, 60% of the
    1.9 kg RECOVERY gives a nursing doe."""
    owner = await owner_with_farm(client)
    await nursing_dam(client, owner, quarantine_day=11)
    lines = await plan_lines(client, owner)
    line = classed(lines, "RECOVERY")
    assert line["segment"] == "AMOUNT_CLASS"
    assert line["heads"] == 1
    assert line["kg_per_head"] == pytest.approx(GOAT_BUCKET_KG_PER_HEAD["RECOVERY"])
    assert line["kg_per_head"] == pytest.approx(1.9)
    assert line["automatic_kg_per_head"] == pytest.approx(1.9)
    assert line["daily_kg"] == pytest.approx(1.9)
    assert line["basis"] == "flat"
    assert line["dmi_target_kg_per_head"] is None
    # Her ration is edited on the RECOVERY pen, not on this line.
    assert line["editable"] is False
    assert line["setting_source"] == "default"
    assert line["line_id"] == "QUARANTINE:LACTATING_60_40:class:RECOVERY"
    # Dispensing still knows the ration by pen and recipe.
    assert line["allocation_id"] == "QUARANTINE:LACTATING_60_40"
    # The twins are milk-fed (under the creep start), so they have no line.
    assert [row["recipe_code"] for row in quarantine(lines)] == [LACTATING]


async def test_a_weighed_nursing_dam_in_quarantine_gets_the_recovery_intake(
    client: httpx.AsyncClient,
) -> None:
    """Scenario 2: weighed at 30 kg, 4.0% of body weight (RECOVERY), not
    QUARANTINE's 3.0%: 1.2 kg of dry matter, 1.8 kg of 60:40 as fed."""
    owner = await owner_with_farm(client)
    dam = await nursing_dam(client, owner, quarantine_day=11)
    weighed = await client.post(
        f"/api/animals/{dam}/weight", json={"weight_kg": 30, "date": iso(today())}, headers=owner
    )
    assert weighed.status_code == 201, weighed.text
    line = classed(await plan_lines(client, owner), "RECOVERY")
    assert line["basis"] == "weight"
    assert line["mean_weight_kg"] == pytest.approx(30)
    assert line["dmi_target_kg_per_head"] == pytest.approx(1.2)
    assert BUCKET_DMI_PCT_BW["RECOVERY"] == 4.0
    # 1.2 kg DM / 0.6612 = 1.815 kg as fed, on the 0.05 kg grid.
    assert line["kg_per_head"] == pytest.approx(1.8)


async def test_late_pregnant_and_near_kidding_does_each_get_their_own_amount(
    client: httpx.AsyncClient,
) -> None:
    """Scenario 3: day 11 of quarantine, one doe at gestation day 110 and one
    at day 140. Before the fix both shared one line at about 1.15 kg."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (day110, day140) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, day110, today() - timedelta(days=110), bought)
    await recorded(client, owner, day140, today() - timedelta(days=140), bought)
    lines = await plan_lines(client, owner)
    late = classed(lines, "PREGNANCY_LATE")
    near = classed(lines, "DELIVERY")
    assert (late["heads"], near["heads"]) == (1, 1)
    assert late["kg_per_head"] == pytest.approx(1.8)
    assert near["kg_per_head"] == pytest.approx(1.85)
    assert late["segment"] == near["segment"] == "AMOUNT_CLASS"
    assert late["line_id"] == "QUARANTINE:LACTATING_60_40:class:PREGNANCY_LATE"
    assert near["line_id"] == "QUARANTINE:LACTATING_60_40:class:DELIVERY"
    assert late["allocation_id"] == near["allocation_id"] == "QUARANTINE:LACTATING_60_40"
    # No conversion: each class's own amount is already kg of 60:40.
    assert late["recipe_dm_pct"] == near["recipe_dm_pct"]
    assert len(quarantine(lines)) == 2


async def test_the_class_boundaries_are_gestation_days_100_and_135(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, does = await buy_batch(client, owner, bought, count=4)
    for doe, gestation in zip(does, (99, 100, 134, 135), strict=True):
        await recorded(client, owner, doe, today() - timedelta(days=gestation), bought)
    lines = quarantine(await plan_lines(client, owner))
    by_class = {(line["recipe_code"], line.get("amount_class")): line["heads"] for line in lines}
    assert by_class == {
        ("MAINTENANCE_75_25", None): 1,  # day 99
        (LACTATING, "PREGNANCY_LATE"): 2,  # days 100 and 134
        (LACTATING, "DELIVERY"): 1,  # day 135
    }


async def test_an_open_arrival_and_quarantine_kids_are_unchanged(
    client: httpx.AsyncClient,
) -> None:
    """Scenario 5: an open doe on quarantine day 10 keeps 1.25 kg of 75:25, and
    the kids born there keep the creep ramp."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=24)
    _batch, (dam, plain) = await buy_batch(client, owner, bought, count=2)
    body = await recorded(client, owner, dam, bought - timedelta(days=140), bought)
    kidded = await post_kidding(
        client,
        owner,
        body["id"],
        date=iso(bought + timedelta(days=4)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidded.status_code == 201, kidded.text
    assert plain
    lines = quarantine(await plan_lines(client, owner))
    (maintenance,) = [line for line in lines if line["recipe_code"] == "MAINTENANCE_75_25"]
    assert maintenance["segment"] == "ALL"
    assert maintenance["amount_class"] is None
    assert maintenance["heads"] == 1
    assert maintenance["kg_per_head"] == pytest.approx(1.25)
    assert maintenance["editable"] is True
    (creep,) = [line for line in lines if line["recipe_code"] == "CREEP"]
    kid_age = (today() - (bought + timedelta(days=4))).days
    assert creep["segment"] == "CREEP_BAND"
    assert creep["amount_class"] is None
    assert creep["heads"] == 2
    assert creep["creep_band"] == creep_band_label(kid_age)
    assert creep["kg_per_head"] == pytest.approx(creep_daily_kg(kid_age))
    dam_line = classed(lines, "RECOVERY")
    assert dam_line["heads"] == 1


# ---------------------------------------------------------------------------
# D1. The farm setting it follows
# ---------------------------------------------------------------------------
async def test_a_fixed_recovery_ration_applies_to_the_nursing_dam_in_quarantine(
    client: httpx.AsyncClient,
) -> None:
    """Scenario 6: a fixed RECOVERY ration of 2.0 kg applies to her line; a
    fixed QUARANTINE ration does not (it fixes the maintenance line)."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (dam, plain) = await buy_batch(client, owner, bought, count=2)
    body = await recorded(client, owner, dam, bought - timedelta(days=140), bought)
    kidded = await post_kidding(
        client, owner, body["id"], date=iso(bought + timedelta(days=4)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    assert plain

    fixed_q = await client.post(
        "/api/feeding/settings",
        json={"bucket": "QUARANTINE", "daily_kg_per_head": 1.0},
        headers=owner,
    )
    assert fixed_q.status_code == 204, fixed_q.text
    lines = quarantine(await plan_lines(client, owner))
    dam_line = classed(lines, "RECOVERY")
    assert dam_line["kg_per_head"] == pytest.approx(1.9)
    assert dam_line["setting_source"] == "default"
    assert dam_line["setting_kg_per_head"] is None
    (maintenance,) = [line for line in lines if line["recipe_code"] == "MAINTENANCE_75_25"]
    assert maintenance["kg_per_head"] == pytest.approx(1.0)
    assert maintenance["setting_source"] == "override"

    fixed_r = await client.post(
        "/api/feeding/settings",
        json={"bucket": "RECOVERY", "daily_kg_per_head": 2.0},
        headers=owner,
    )
    assert fixed_r.status_code == 204, fixed_r.text
    dam_line = classed(await plan_lines(client, owner), "RECOVERY")
    assert dam_line["kg_per_head"] == pytest.approx(2.0)
    assert dam_line["setting_source"] == "override"
    assert dam_line["setting_kg_per_head"] == pytest.approx(2.0)
    assert dam_line["automatic_kg_per_head"] == pytest.approx(1.9)
    assert dam_line["basis"] == "flat"
    assert dam_line["editable"] is False


async def test_a_fixed_pregnancy_late_ration_applies_only_to_its_class(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (day110, day140) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, day110, today() - timedelta(days=110), bought)
    await recorded(client, owner, day140, today() - timedelta(days=140), bought)
    fixed = await client.post(
        "/api/feeding/settings",
        json={"bucket": "PREGNANCY_LATE", "daily_kg_per_head": 2.1},
        headers=owner,
    )
    assert fixed.status_code == 204, fixed.text
    lines = await plan_lines(client, owner)
    assert classed(lines, "PREGNANCY_LATE")["kg_per_head"] == pytest.approx(2.1)
    assert classed(lines, "DELIVERY")["kg_per_head"] == pytest.approx(1.85)


# ---------------------------------------------------------------------------
# D2. The arrival rest days
# ---------------------------------------------------------------------------
async def test_a_late_pregnant_arrival_on_the_stover_days_is_counted_on_that_line(
    client: httpx.AsyncClient,
) -> None:
    """Scenario 4: a day-2 arrival at gestation day 140 stays on dry stover at
    the stover amount (Q14: the vet's call), and the line counts her."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=1)
    _batch, (late, plain) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, late, today() - timedelta(days=140), bought)
    assert plain
    (stover,) = quarantine(await plan_lines(client, owner))
    assert stover["recipe_code"] == DRY_ROUGHAGE
    assert stover["heads"] == 2
    assert stover["kg_per_head"] == pytest.approx(seeded_flat_kg("QUARANTINE", DRY_ROUGHAGE))
    assert stover["kg_per_head"] == pytest.approx(0.85)
    assert stover["late_pregnant_heads"] == 1
    assert stover["segment"] == "ALL"
    assert stover["amount_class"] is None


async def test_an_open_arrivals_stover_line_counts_nobody(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=1)
    _batch, (_doe, early) = await buy_batch(client, owner, bought, count=2)
    # An early pregnancy (day 60) is not late.
    await recorded(client, owner, early, today() - timedelta(days=60), bought)
    (stover,) = quarantine(await plan_lines(client, owner))
    assert stover["recipe_code"] == DRY_ROUGHAGE
    assert stover["late_pregnant_heads"] is None


async def test_only_the_stover_line_carries_the_count(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (late,) = await buy_batch(client, owner, bought)
    await recorded(client, owner, late, today() - timedelta(days=120), bought)
    for line in await plan_lines(client, owner):
        assert line["late_pregnant_heads"] is None, line


async def rest_duty(farm_id: int, batch_id: int) -> Task:
    (duty,) = by_key(await batch_tasks(farm_id, batch_id), "quarantine_rest")
    return duty


async def test_recording_a_late_pregnant_arrival_names_her_on_the_rest_duty(
    client: httpx.AsyncClient,
) -> None:
    """Scenario 7: gestation day 140 is named on the PENDING arrival-rest
    duty; day 60 is not. The English title (the protocol's own text) stays."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=1)
    batch_id, (late, early, also_late) = await buy_batch(client, owner, bought, count=3)
    before = await rest_duty(farm_id, batch_id)
    assert before.status == "PENDING"
    await recorded(client, owner, late, today() - timedelta(days=140), bought)
    await recorded(client, owner, early, today() - timedelta(days=60), bought)
    after = await rest_duty(farm_id, batch_id)
    assert after.title_args["late_pregnant_tags"] == [await tag_of(late)]
    assert after.title == before.title
    assert after.title_args["batch_id"] == batch_id
    await recorded(client, owner, also_late, today() - timedelta(days=100), bought)
    after = await rest_duty(farm_id, batch_id)
    assert after.title_args["late_pregnant_tags"] == [
        await tag_of(late),
        await tag_of(also_late),
    ]
    # The duty board serves the args.
    board = await client.get("/api/tasks", headers=owner)
    assert board.status_code == 200, board.text
    payload = board.json()
    rows = [row for tab in ("today", "overdue", "upcoming") for row in payload[tab]]
    (row,) = [row for row in rows if row["id"] == after.id]
    assert row["title_args"]["late_pregnant_tags"] == after.title_args["late_pregnant_tags"]


async def test_a_closed_rest_duty_is_left_alone(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=1)
    batch_id, (late,) = await buy_batch(client, owner, bought)
    duty = await rest_duty(farm_id, batch_id)
    done = await client.post(f"/api/tasks/{duty.id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    await recorded(client, owner, late, today() - timedelta(days=140), bought)
    assert "late_pregnant_tags" not in (await rest_duty(farm_id, batch_id)).title_args


async def test_the_rest_duty_list_is_deduplicated_and_bounded(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=1)
    batch_id, (late, other_batch_doe) = await buy_batch(client, owner, bought, count=2)
    other_batch_id, _other = await buy_batch(client, owner, bought)
    async with get_sessionmaker()() as db:
        doe = await db.get(Animal, late)
        assert doe is not None
        await note_late_pregnant_arrival(db, doe, gestation_day=140)
        await note_late_pregnant_arrival(db, doe, gestation_day=140)
        # Below day 100 she is not late.
        neighbour = await db.get(Animal, other_batch_doe)
        assert neighbour is not None
        await note_late_pregnant_arrival(db, neighbour, gestation_day=99)
        await db.commit()
    duty = await rest_duty(farm_id, batch_id)
    assert duty.title_args["late_pregnant_tags"] == [await tag_of(late)]
    assert "late_pregnant_tags" not in (await rest_duty(farm_id, other_batch_id)).title_args

    # Bounded: a long list stops growing at the cap.
    async with get_sessionmaker()() as db:
        row = await db.get(Task, duty.id)
        assert row is not None
        row.title_args = {
            **row.title_args,
            "late_pregnant_tags": [f"T-{n}" for n in range(QUARANTINE_REST_LATE_PREGNANT_TAGS_MAX)],
        }
        await db.commit()
    async with get_sessionmaker()() as db:
        neighbour = await db.get(Animal, other_batch_doe)
        assert neighbour is not None
        await note_late_pregnant_arrival(db, neighbour, gestation_day=120)
        await db.commit()
    tags = (await rest_duty(farm_id, batch_id)).title_args["late_pregnant_tags"]
    assert len(tags) == QUARANTINE_REST_LATE_PREGNANT_TAGS_MAX
    assert await tag_of(other_batch_doe) not in tags


async def test_a_doe_outside_quarantine_names_no_rest_duty(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=1)
    batch_id, (doe_id,) = await buy_batch(client, owner, bought)
    async with get_sessionmaker()() as db:
        doe = await db.get(Animal, doe_id)
        assert doe is not None
        doe.current_bucket = Bucket.FOUNDATION.value
        await note_late_pregnant_arrival(db, doe, gestation_day=140)
        await db.rollback()
    assert "late_pregnant_tags" not in (await rest_duty(farm_id, batch_id)).title_args


# ---------------------------------------------------------------------------
# The pure twin
# ---------------------------------------------------------------------------
def test_amount_class_for_mirrors_the_plan() -> None:
    q = Bucket.QUARANTINE.value
    assert amount_class_for(q, nursing=True, gestation_day=None) == "RECOVERY"
    # Nursing wins over a pregnancy record (she kidded: it is closed anyway).
    assert amount_class_for(q, nursing=True, gestation_day=140) == "RECOVERY"
    assert amount_class_for(q, nursing=False, gestation_day=None) is None
    assert amount_class_for(q, nursing=False, gestation_day=0) is None
    assert amount_class_for(q, nursing=False, gestation_day=99) is None
    assert amount_class_for(q, nursing=False, gestation_day=100) == "PREGNANCY_LATE"
    assert amount_class_for(q, nursing=False, gestation_day=134) == "PREGNANCY_LATE"
    assert amount_class_for(q, nursing=False, gestation_day=135) == "DELIVERY"
    assert amount_class_for(q, nursing=False, gestation_day=160) == "DELIVERY"
    # Only the quarantine pen has amount classes: elsewhere the pen is the class.
    for bucket in Bucket:
        if bucket is not Bucket.QUARANTINE:
            assert amount_class_for(bucket.value, nursing=True, gestation_day=140) is None
    # Only a doe on the quarantine LACTATING_60_40 line is classed.
    assert amount_class_for(q, nursing=False, gestation_day=140, recipe_code=DRY_ROUGHAGE) is None
    assert amount_class_for(q, nursing=True, gestation_day=None, recipe_code="CREEP") is None
    assert (
        amount_class_for(q, nursing=False, gestation_day=140, recipe_code=LACTATING) == "DELIVERY"
    )


def test_the_classes_follow_the_pregnancy_pens() -> None:
    assert AMOUNT_CLASS_DELIVERY_GESTATION_DAY == DELIVERY_MOVE_GESTATION_DAY == 135
    for gestation in range(GOAT_PROFILE.pregnancy_late_day, GOAT_PROFILE.max_gestation_days + 1):
        assert amount_class_for(
            "QUARANTINE", nursing=False, gestation_day=gestation
        ) == pregnancy_bucket_for(gestation)
    # Each class's own amount is already kg of 60:40: no conversion.
    assert set(AMOUNT_CLASS_BUCKETS) == {"RECOVERY", "PREGNANCY_LATE", "DELIVERY"}
    for amount_class in AMOUNT_CLASS_BUCKETS:
        assert BUCKET_PRIMARY_RECIPE[amount_class] == LACTATING
        assert amount_class in GOAT_BUCKET_KG_PER_HEAD and amount_class in BUCKET_DMI_PCT_BW


def test_recipe_for_animal_passes_late_pregnant_or_nursing_through() -> None:
    ref = date(2027, 1, 10)
    doe = Animal(
        tag_number="Q-1",
        sex="F",
        current_bucket="QUARANTINE",
        date_of_birth=ref - timedelta(days=800),
    )
    assert recipe_for_animal(doe, ref, bucket_days=10) == "MAINTENANCE_75_25"
    assert recipe_for_animal(doe, ref, bucket_days=10, late_pregnant_or_nursing=True) == LACTATING
    # The arrival rest days stay dry stover.
    assert recipe_for_animal(doe, ref, bucket_days=1, late_pregnant_or_nursing=True) == DRY_ROUGHAGE


async def test_the_plan_on_a_pinned_day_reads_the_open_pregnancy_on_that_day(
    client: httpx.AsyncClient,
) -> None:
    """The class reads the gestation day on the plan's own date: the same doe
    is PREGNANCY_LATE on day 134 and DELIVERY from day 135."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=60)
    service = today() - timedelta(days=140)
    _batch, (doe,) = await buy_batch(client, owner, bought)
    await recorded(client, owner, doe, service, bought)

    async def class_on(day: date) -> list[tuple[str, str | None]]:
        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            lines = await feeding_plan(db, farm, day)
        return [
            (str(line["recipe_code"]), line["amount_class"])
            for line in lines
            if line["bucket"] == "QUARANTINE"
        ]

    assert await class_on(service + timedelta(days=134)) == [(LACTATING, "PREGNANCY_LATE")]
    assert await class_on(service + timedelta(days=135)) == [(LACTATING, "DELIVERY")]
    assert await class_on(service + timedelta(days=99)) == [("MAINTENANCE_75_25", None)]


async def test_the_quarantine_line_order_is_stable(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch, (plain, day110, day140) = await buy_batch(client, owner, bought, count=3)
    assert plain
    await recorded(client, owner, day110, today() - timedelta(days=110), bought)
    await recorded(client, owner, day140, today() - timedelta(days=140), bought)
    order = [
        (line["recipe_code"], line["amount_class"])
        for line in quarantine(await plan_lines(client, owner))
    ]
    assert order == [
        (LACTATING, "PREGNANCY_LATE"),
        (LACTATING, "DELIVERY"),
        ("MAINTENANCE_75_25", None),
    ]


async def test_the_batch_animals_are_where_the_scenarios_put_them(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    batch_id, (doe,) = await buy_batch(client, owner, bought)
    await recorded(client, owner, doe, today() - timedelta(days=110), bought)
    async with get_sessionmaker()() as db:
        animal = (await db.execute(select(Animal).where(Animal.id == doe))).scalar_one()
    assert animal.current_bucket == "QUARANTINE"
    assert animal.purchase_batch_id == batch_id
