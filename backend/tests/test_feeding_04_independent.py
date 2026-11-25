"""Independent verification of feeding-04 (finding x-time-money-units-3).

The kidding-recovery pen around weaning day: on day 60 the kids are still
creep-fed and their light weights must never price their mother's lactating
ration, and kids still with their ACTIVE dam in RECOVERY past day 60 (weaning
duty late or skipped) stay on a terminal 0.3 kg "61+ d" creep band, flagged
``weaning_overdue``, instead of each being planned the doe's 60:40 TMR.

Expectations are derived from the finding, the plan text and first
principles (an independent creep ramp table, the seeded LACTATING_60_40
composition 36 green / 24 dry / 40 concentrate at book DM, RECOVERY DMI 4%
of body weight), not from the code under test.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, AnimalSource, AnimalStatus, Farm, WeightRecord
from app.models.feed_rules import creep_band_for, creep_band_label, creep_daily_kg
from app.services.feeding import feeding_plan
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import (
    _import_historical_animal,
    _orm_animal,
    get_plan,
    worker_headers,
)
from .type_helpers import JsonObject, json_objects

# ---------------------------------------------------------------------------
# Independent reference values
# ---------------------------------------------------------------------------
WEANING_DAY = 60
CREEP_START = 14
# Plan: DEPENDENT_KID_MAX_AGE_DAYS = min_breeding_age_months (12) x 30.
DEPENDENT_BOUND = 360
OVERDUE_LABEL = "61+ d"
OVERDUE_NOTE = "weaning overdue — complete the weaning duty"
# 36 kg fresh Napier x 0.25 + 24 kg stover x 0.88 + 40 kg concentrate x 0.90.
LACTATING_DM = (
    Decimal(36) * Decimal("0.25") + Decimal(24) * Decimal("0.88") + 40 * Decimal("0.9")
) / 100
RECOVERY_DMI_PCT = Decimal(4)
RECOVERY_DEFAULT_KG = Decimal("1.90")
STEP = Decimal("0.05")


def _expected_band(age: int, *, with_dam: bool) -> tuple[str, float] | None:
    """The creep ramp written out from the plan, not from CREEP_BANDS."""
    if CREEP_START <= age <= 30:
        return "14–30 d", 0.1
    if 31 <= age <= 45:
        return "31–45 d", 0.2
    if 46 <= age <= WEANING_DAY:
        return "46–60 d", 0.3
    if with_dam and WEANING_DAY < age < DEPENDENT_BOUND:
        return OVERDUE_LABEL, 0.3
    return None


def _doe_kg(mean_weight: Decimal) -> float:
    """RECOVERY LACTATING_60_40 kg as fed for a line mean weight."""
    as_fed = mean_weight * RECOVERY_DMI_PCT / 100 / LACTATING_DM
    clamped = min(max(as_fed, RECOVERY_DEFAULT_KG / 2), RECOVERY_DEFAULT_KG * 2)
    steps = (clamped / STEP).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return float(steps * STEP)


async def _farm_plan(farm_id: int, ref: date | None = None) -> list[dict[str, Any]]:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await feeding_plan(db, farm, ref or today())


def _recovery(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [line for line in lines if line["bucket"] == "RECOVERY"]


def _only(lines: list[dict[str, Any]], **match: object) -> dict[str, Any]:
    found = [line for line in lines if all(line[key] == value for key, value in match.items())]
    assert len(found) == 1, (match, lines)
    return found[0]


async def _pen(
    farm_id: int,
    tag: str,
    *,
    dam_dob_days: int = 900,
    dam_weight: float | None = 40.0,
    kids: list[tuple[int, float | None]],
    dam_of_dam_id: int | None = None,
    kid_bucket: str = "RECOVERY",
) -> tuple[int, list[int]]:
    """A dam in RECOVERY plus her kids (age days, today's weight or None)."""
    async with get_sessionmaker()() as db:
        dam = _orm_animal(
            farm_id,
            f"{tag}-DAM",
            sex="F",
            bucket="RECOVERY",
            dob_days=dam_dob_days,
            dam_id=dam_of_dam_id,
        )
        db.add(dam)
        await db.flush()
        rows = []
        for n, (age, _weight) in enumerate(kids):
            sex = "M" if n % 2 else "F"
            bucket = kid_bucket
            if kid_bucket == "WEANED":
                bucket = "MALE_KIDS" if sex == "M" else "FEMALE_KIDS"
            rows.append(
                _orm_animal(
                    farm_id, f"{tag}-KID-{n}", sex=sex, bucket=bucket, dob_days=age, dam_id=dam.id
                )
            )
        db.add_all(rows)
        await db.flush()
        if dam_weight is not None:
            db.add(
                WeightRecord(farm_id=farm_id, animal_id=dam.id, date=today(), weight_kg=dam_weight)
            )
        for row, (_age, weight) in zip(rows, kids, strict=True):
            if weight is not None:
                db.add(
                    WeightRecord(farm_id=farm_id, animal_id=row.id, date=today(), weight_kg=weight)
                )
        await db.commit()
        return dam.id, [row.id for row in rows]


# ---------------------------------------------------------------------------
# Pure twin: every age, with and without the dam
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("with_dam", [False, True])
def test_pure_creep_twin_matches_the_plan_ramp_at_every_age(with_dam: bool) -> None:
    for age in range(-5, 800):
        expected = _expected_band(age, with_dam=with_dam)
        assert creep_band_for(age, with_dam=with_dam) == expected, age
        assert creep_band_label(age, with_dam=with_dam) == (expected[0] if expected else None)
        assert creep_daily_kg(age, with_dam=with_dam) == (expected[1] if expected else 0.0)
    # The default stays the weaned reading (simulation callers rely on it).
    assert creep_band_for(61) is None and creep_band_for(200) is None


# ---------------------------------------------------------------------------
# SQL plan vs the independent ramp across the whole age range
# ---------------------------------------------------------------------------
async def test_sql_plan_classifies_every_age_like_the_ramp_and_prices_the_doe_alone(
    client: httpx.AsyncClient,
) -> None:
    """One RECOVERY dam with "kids" at every boundary age, every animal
    weighed: each child below the dependent bound lands on its creep band
    (milk-fed ones on no line), each one at or past it is an adult on the
    LACTATING line, and the LACTATING mean is exactly the adults' weights."""
    headers = await owner_with_farm(client, email="f04-sweep@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    ages = [0, 13, 14, 30, 31, 45, 46, 59, 60, 61, 62, 90, 180, 300, 359, 360, 361, 500]
    kids: list[tuple[int, float | None]] = [(age, 3.0 + age / 20) for age in ages]
    await _pen(farm_id, "SWEEP", dam_weight=40.0, kids=kids)

    expected_creep: dict[str, tuple[int, float]] = {}
    adult_weights = [Decimal("40.0")]
    for age, weight in kids:
        band = _expected_band(age, with_dam=True)
        if age >= DEPENDENT_BOUND:
            adult_weights.append(Decimal(str(weight)))
        elif band is not None:
            heads, _kg = expected_creep.get(band[0], (0, band[1]))
            expected_creep[band[0]] = (heads + 1, band[1])

    lines = await _farm_plan(farm_id)
    creep = {
        line["creep_band"]: (line["heads"], line["kg_per_head"])
        for line in lines
        if line["recipe_code"] == "CREEP"
    }
    assert creep == expected_creep
    assert expected_creep[OVERDUE_LABEL] == (6, 0.3)  # 61, 62, 90, 180, 300, 359
    doe = _only(lines, bucket="RECOVERY", recipe_code="LACTATING_60_40")
    assert doe["heads"] == len(adult_weights) == 4
    mean = sum(adult_weights, Decimal(0)) / len(adult_weights)
    assert doe["basis"] == "weight"
    assert doe["mean_weight_kg"] == pytest.approx(float(mean))
    assert doe["kg_per_head"] == pytest.approx(_doe_kg(mean))
    # Only the overdue band is flagged; nothing else carries the note.
    for line in lines:
        overdue = line["creep_band"] == OVERDUE_LABEL
        assert line["weaning_overdue"] is overdue, line
        assert (line["note"] == OVERDUE_NOTE) is overdue, line
    # Milk-fed kids (0, 13 d) appear on no line at all.
    assert sum(line["heads"] for line in lines) == 1 + len(ages) - 2


# ---------------------------------------------------------------------------
# The finding's probe pen, day by day
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kid_age", "band", "flagged"),
    [
        (59, "46–60 d", False),
        (60, "46–60 d", False),  # weaning day: still a creep day
        (61, OVERDUE_LABEL, True),
        (65, OVERDUE_LABEL, True),
        (120, OVERDUE_LABEL, True),
    ],
)
async def test_probe_pen_keeps_the_doe_at_her_own_weight_on_every_day_around_weaning(
    client: httpx.AsyncClient, kid_age: int, band: str, flagged: bool
) -> None:
    """Finding probe: 40 kg doe + two 12 kg kids, all weighed. The doe line
    is 1 head at 40 kg mean (1.60 kg DM / 0.6612 -> 2.40 kg as fed) on every
    day; the kids are 2 x 0.3 kg creep, never the doe's TMR."""
    headers = await owner_with_farm(client, email=f"f04-probe-{kid_age}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _pen(farm_id, f"PR{kid_age}", kids=[(kid_age, 12.0), (kid_age, 12.0)])
    lines = json_objects((await get_plan(client, headers))["lines"])
    assert {line["recipe_code"] for line in lines} == {"LACTATING_60_40", "CREEP"}
    doe = _only(lines, recipe_code="LACTATING_60_40")
    assert (doe["heads"], doe["basis"], doe["mean_weight_kg"]) == (1, "weight", 40.0)
    assert _doe_kg(Decimal(40)) == pytest.approx(2.4)
    assert doe["kg_per_head"] == pytest.approx(2.4)
    assert doe["daily_kg"] == pytest.approx(2.4)
    assert doe["dmi_target_kg_per_head"] == pytest.approx(1.6)
    assert doe["weaning_overdue"] is False and doe["note"] is None
    kid_line = _only(lines, recipe_code="CREEP")
    assert kid_line["creep_band"] == band
    assert kid_line["line_id"] == f"RECOVERY:CREEP:creep:{band}"
    assert kid_line["allocation_id"] == "RECOVERY:CREEP"
    assert (kid_line["heads"], kid_line["kg_per_head"], kid_line["daily_kg"]) == (2, 0.3, 0.6)
    assert kid_line["basis"] == "flat" and kid_line["mean_weight_kg"] is None
    assert kid_line["dmi_target_kg_per_head"] is None
    assert kid_line["dm_kg_per_head"] == pytest.approx(0.27)
    assert kid_line["weaning_overdue"] is flagged
    assert kid_line["note"] == (OVERDUE_NOTE if flagged else None)
    assert [shift["kg"] for shift in kid_line["shifts"]] == pytest.approx([0.24, 0.12, 0.24])


@pytest.mark.parametrize("kid_age", [60, 61, 90])
async def test_weighed_kids_never_give_an_unweighed_doe_a_weight_basis(
    client: httpx.AsyncClient, kid_age: int
) -> None:
    """The doe is not weighed, the kids are (12 kg). Her line must stay on
    the flat RECOVERY default (1.90 kg), never be scaled from the kids'
    weights (12 kg x 4% / 0.6612 = 0.73 kg, floored at 0.95 kg)."""
    headers = await owner_with_farm(client, email=f"f04-unweighed-{kid_age}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _pen(farm_id, f"UW{kid_age}", dam_weight=None, kids=[(kid_age, 12.0), (kid_age, 12.0)])
    lines = await _farm_plan(farm_id)
    doe = _only(lines, recipe_code="LACTATING_60_40")
    assert doe["heads"] == 1
    assert doe["basis"] == "flat" and doe["mean_weight_kg"] is None
    assert doe["kg_per_head"] == pytest.approx(float(RECOVERY_DEFAULT_KG))
    assert doe["dmi_target_kg_per_head"] is None
    kid_line = _only(lines, recipe_code="CREEP")
    assert kid_line["heads"] == 2 and kid_line["kg_per_head"] == 0.3


async def test_mixed_recovery_pen_with_an_overdue_litter_a_young_litter_and_a_farm_born_mother(
    client: httpx.AsyncClient,
) -> None:
    """Doe A (40 kg) with overdue twins (65 d, 14 kg), doe B (36 kg) with
    20-day twins (5 kg), and A's farm-born daughter C (600 d, 28 kg) who has
    herself kidded twins 61 days ago (11 kg). C's own dam is in RECOVERY, but
    she is a mother: LACTATING with A and B. Lines: LACTATING 3 heads at the
    does' mean 34.67 kg; CREEP 61+ d 4 heads (flagged); CREEP 14-30 d 2 heads
    (not flagged). No kid weight touches the does' mean."""
    headers = await owner_with_farm(client, email="f04-mixed@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    doe_a, _a_kids = await _pen(farm_id, "MXA", dam_weight=40.0, kids=[(65, 14.0), (65, 14.0)])
    await _pen(farm_id, "MXB", dam_weight=36.0, kids=[(20, 5.0), (20, 5.0)])
    await _pen(
        farm_id,
        "MXC",
        dam_dob_days=600,
        dam_weight=28.0,
        kids=[(61, 11.0), (61, 11.0)],
        dam_of_dam_id=doe_a,
    )
    lines = await _farm_plan(farm_id)
    assert len(lines) == 3, lines
    does = _only(lines, recipe_code="LACTATING_60_40")
    mean = (Decimal(40) + Decimal(36) + Decimal(28)) / 3
    assert does["heads"] == 3
    assert does["mean_weight_kg"] == pytest.approx(float(mean))
    assert _doe_kg(mean) == pytest.approx(2.1)
    assert does["kg_per_head"] == pytest.approx(2.1)
    assert does["daily_kg"] == pytest.approx(6.3)
    overdue = _only(lines, creep_band=OVERDUE_LABEL)
    assert (overdue["heads"], overdue["kg_per_head"], overdue["daily_kg"]) == (4, 0.3, 1.2)
    assert overdue["weaning_overdue"] is True and overdue["note"] == OVERDUE_NOTE
    young = _only(lines, creep_band="14–30 d")
    assert (young["heads"], young["kg_per_head"], young["daily_kg"]) == (2, 0.1, 0.2)
    assert young["weaning_overdue"] is False and young["note"] is None
    # Two creep segments, one physical creep allocation, distinct identities.
    assert overdue["allocation_id"] == young["allocation_id"] == "RECOVERY:CREEP"
    assert len({line["line_id"] for line in lines}) == 3


async def test_weaned_kids_beside_their_recovery_dam_are_growers_not_overdue_creep(
    client: httpx.AsyncClient,
) -> None:
    """Neighbouring buckets: 65-day kids already moved to MALE_KIDS and
    FEMALE_KIDS while the dam is still in RECOVERY eat the grown-pen 60:40
    priced on their own weights; nothing is creep or flagged overdue."""
    headers = await owner_with_farm(client, email="f04-weaned@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _pen(farm_id, "WN", kids=[(65, 12.0), (65, 13.0)], kid_bucket="WEANED")
    lines = await _farm_plan(farm_id)
    assert not [line for line in lines if line["recipe_code"] == "CREEP"], lines
    assert not [line for line in lines if line["weaning_overdue"]], lines
    doe = _only(lines, bucket="RECOVERY")
    assert (doe["heads"], doe["mean_weight_kg"]) == (1, 40.0)
    assert _only(lines, bucket="FEMALE_KIDS")["mean_weight_kg"] == 12.0
    male = _only(lines, bucket="MALE_KIDS")
    assert male["recipe_code"] == "LACTATING_60_40" and male["mean_weight_kg"] == 13.0


async def test_estimated_dob_and_unknown_dob_follow_the_same_dependent_rule(
    client: httpx.AsyncClient,
) -> None:
    """A kid known only by estimated_dob (65 d) is an overdue creep kid like
    one with a recorded birth date; a child with no birth date at all reads
    as an adult (age 999) and joins the doe line."""
    headers = await owner_with_farm(client, email="f04-estimated@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    dam_id, _kids = await _pen(farm_id, "EST", kids=[])
    async with get_sessionmaker()() as db:
        estimated = Animal(
            farm_id=farm_id,
            tag_number="EST-KID-ESTIMATED",
            breed="Osmanabadi",
            sex="M",
            source=AnimalSource.BORN.value,
            current_bucket="RECOVERY",
            status=AnimalStatus.ACTIVE.value,
            dam_id=dam_id,
            date_of_birth=None,
            estimated_dob=today() - timedelta(days=65),
            cull_candidate=False,
            movement_restricted=False,
            suspected_scheduled_disease=False,
        )
        undated = _orm_animal(
            farm_id, "EST-UNDATED", sex="F", bucket="RECOVERY", dob_days=None, dam_id=dam_id
        )
        db.add_all([estimated, undated])
        await db.flush()
        db.add(WeightRecord(farm_id=farm_id, animal_id=estimated.id, date=today(), weight_kg=12.0))
        db.add(WeightRecord(farm_id=farm_id, animal_id=undated.id, date=today(), weight_kg=30.0))
        await db.commit()
    lines = await _farm_plan(farm_id)
    creep = _only(lines, recipe_code="CREEP")
    assert (creep["creep_band"], creep["heads"], creep["weaning_overdue"]) == (
        OVERDUE_LABEL,
        1,
        True,
    )
    doe = _only(lines, recipe_code="LACTATING_60_40")
    assert doe["heads"] == 2
    assert doe["mean_weight_kg"] == pytest.approx(35.0)


async def test_inactive_kids_are_not_planned_and_do_not_shift_the_doe_mean(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="f04-inactive@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    _dam, kid_ids = await _pen(farm_id, "INA", kids=[(65, 12.0), (65, 12.0), (65, 12.0)])
    async with get_sessionmaker()() as db:
        dead = await db.get(Animal, kid_ids[0])
        assert dead is not None
        dead.status = AnimalStatus.DEAD.value
        dead.status_date = today()
        await db.commit()
    lines = await _farm_plan(farm_id)
    assert _only(lines, recipe_code="CREEP")["heads"] == 2
    doe = _only(lines, recipe_code="LACTATING_60_40")
    assert (doe["heads"], doe["mean_weight_kg"]) == (1, 40.0)


@pytest.mark.parametrize(
    ("days_back", "band", "flagged"),
    [(5, "46–60 d", False), (4, OVERDUE_LABEL, True), (0, OVERDUE_LABEL, True)],
)
async def test_a_historical_plan_reads_the_kids_age_on_the_reference_day(
    client: httpx.AsyncClient, days_back: int, band: str, flagged: bool
) -> None:
    """Kids 65 days old today were 60 days old five days ago (still the
    last creep day) and 61 days old four days ago (overdue)."""
    headers = await owner_with_farm(client, email=f"f04-historical-{days_back}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _pen(farm_id, f"HI{days_back}", dam_weight=None, kids=[(65, None), (65, None)])
    lines = await _farm_plan(farm_id, today() - timedelta(days=days_back))
    creep = _only(lines, recipe_code="CREEP")
    assert (creep["creep_band"], creep["heads"]) == (band, 2)
    assert creep["weaning_overdue"] is flagged


async def test_the_plan_is_identical_on_repeat_reads(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client, email="f04-repeat@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await _pen(farm_id, "RPA", kids=[(65, 12.0), (65, 12.0)])
    await _pen(farm_id, "RPB", dam_weight=35.0, kids=[(50, 9.0), (50, 9.0)])
    first = (await get_plan(client, headers))["lines"]
    second = (await get_plan(client, headers))["lines"]
    assert first == second


# ---------------------------------------------------------------------------
# End to end through the real breeding -> kidding -> weaning workflow
# ---------------------------------------------------------------------------
async def _kidded_litter(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    days_ago: int,
    tag: str,
) -> tuple[int, list[int]]:
    """A 40 kg doe served by a buck, scanned pregnant, kidded live twins
    ``days_ago``; the doe and kids (12 kg) are weighed today."""
    kidding_date = today() - timedelta(days=days_ago)
    breeding_date = kidding_date - timedelta(days=150)
    doe = await _import_historical_animal(
        client,
        headers,
        f"{tag}-DOE",
        bucket="BREEDING",
        dob_days=1000,
        weight_kg=38.0,
        weight_date=breeding_date,
    )
    buck = await _import_historical_animal(
        client,
        headers,
        f"{tag}-BUCK",
        sex="M",
        bucket="BREEDING",
        dob_days=1100,
        weight_kg=45.0,
        weight_date=breeding_date,
    )
    breeding = await client.post(
        "/api/breeding",
        json={
            "doe_id": doe["id"],
            "buck_id": buck["id"],
            "breeding_date": breeding_date.isoformat(),
        },
        headers=headers,
    )
    assert breeding.status_code == 201, breeding.text
    breeding_id = breeding.json()["id"]
    scan = await client.post(
        f"/api/breeding/{breeding_id}/ultrasound",
        json={
            "pregnant": True,
            "kid_count": 2,
            "date": (breeding_date + timedelta(days=35)).isoformat(),
        },
        headers=headers,
    )
    assert scan.status_code == 200, scan.text
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": breeding_id,
            "date": kidding_date.isoformat(),
            "ease": "NORMAL",
            "kids": [
                {"sex": "M", "status": "ALIVE", "birth_weight": 2.6},
                {"sex": "F", "status": "ALIVE", "birth_weight": 2.4},
            ],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    kid_ids = [int(kid["animal_id"]) for kid in kidding.json()["kids"]]
    for animal_id, kg in [(int(doe["id"]), 40.0), *((kid_id, 12.0) for kid_id in kid_ids)]:
        weighed = await client.post(
            f"/api/animals/{animal_id}/weight",
            json={"weight_kg": kg, "date": today().isoformat()},
            headers=headers,
        )
        assert weighed.status_code == 201, weighed.text
    return int(doe["id"]), kid_ids


async def _weaning_duty(client: httpx.AsyncClient, headers: dict[str, str]) -> JsonObject:
    tasks = await client.get("/api/tasks", headers=headers)
    assert tasks.status_code == 200, tasks.text
    duties = [
        task
        for tab in ("today", "overdue")
        for task in tasks.json()[tab]
        if task["category"] == "WEANING"
    ]
    assert len(duties) == 1, tasks.json()
    duty: JsonObject = duties[0]
    return duty


@pytest.mark.parametrize(
    ("days_ago", "band", "flagged"), [(60, "46–60 d", False), (61, OVERDUE_LABEL, True)]
)
async def test_real_kidding_on_weaning_day_and_one_day_late(
    client: httpx.AsyncClient, days_ago: int, band: str, flagged: bool
) -> None:
    """Weaning day (duty due today) is still a creep day; one day late (duty
    overdue) the twins stay on the 0.3 kg overdue band. Either way the doe
    line is the doe alone at her own 40 kg."""
    headers = await owner_with_farm(client, email=f"f04-real-{days_ago}@farm.in")
    await _kidded_litter(client, headers, days_ago, f"RL{days_ago}")
    duty = await _weaning_duty(client, headers)
    assert duty["due_date"] == (today() - timedelta(days=days_ago - WEANING_DAY)).isoformat()
    lines = json_objects((await get_plan(client, headers))["lines"])
    recovery = _recovery(lines)
    assert len(recovery) == 2, lines
    doe = _only(recovery, recipe_code="LACTATING_60_40")
    assert (doe["heads"], doe["mean_weight_kg"], doe["kg_per_head"]) == (1, 40.0, 2.4)
    kids = _only(recovery, recipe_code="CREEP")
    assert (kids["creep_band"], kids["heads"], kids["kg_per_head"]) == (band, 2, 0.3)
    assert kids["weaning_overdue"] is flagged


async def test_the_overdue_note_stays_actionable_until_the_weaning_duty_is_done(
    client: httpx.AsyncClient,
) -> None:
    """The note tells the crew to complete the weaning duty: that duty cannot
    be skipped away (it is the only exit from RECOVERY), so the overdue line
    stays, unchanged, until it is completed; completing it twice is a no-op
    and the creep line never comes back."""
    headers = await owner_with_farm(client, email="f04-skip@farm.in")
    doe_id, kid_ids = await _kidded_litter(client, headers, 70, "SK")
    duty = await _weaning_duty(client, headers)
    before = json_objects((await get_plan(client, headers))["lines"])
    skipped = await client.post(
        f"/api/tasks/{duty['id']}/skip",
        json={"reason": "Weak kids held back with the dam"},
        headers=headers,
    )
    assert skipped.status_code == 409, skipped.text
    lines = json_objects((await get_plan(client, headers))["lines"])
    assert lines == before
    kids = _only(_recovery(lines), recipe_code="CREEP")
    assert (kids["creep_band"], kids["heads"], kids["kg_per_head"]) == (OVERDUE_LABEL, 2, 0.3)
    assert kids["weaning_overdue"] is True and kids["note"] == OVERDUE_NOTE
    doe = _only(_recovery(lines), recipe_code="LACTATING_60_40")
    assert (doe["heads"], doe["mean_weight_kg"]) == (1, 40.0)

    for _attempt in range(2):
        done = await client.post(f"/api/tasks/{duty['id']}/complete", json={}, headers=headers)
        assert done.status_code in (200, 409), done.text
    after = json_objects((await get_plan(client, headers))["lines"])
    assert not _recovery(after), after
    assert not [
        line for line in after if line["weaning_overdue"] or line["note"] == OVERDUE_NOTE
    ], after
    # The weaned twins now price their own grower lines at 12 kg; the dam rests.
    grower_heads = sum(
        line["heads"] for line in after if line["bucket"] in ("MALE_KIDS", "FEMALE_KIDS")
    )
    assert grower_heads == len(kid_ids) == 2
    for line in after:
        if line["bucket"] in ("MALE_KIDS", "FEMALE_KIDS"):
            assert line["mean_weight_kg"] == 12.0
    assert _only(after, bucket="RESTING")["heads"] == 1 and doe_id not in kid_ids


async def test_a_feeder_sees_the_overdue_line_and_another_farm_never_does(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="f04-tenancy-a@farm.in")
    await _kidded_litter(client, owner, 66, "TA")
    other = await owner_with_farm(client, email="f04-tenancy-b@farm.in", farm_name="Beta Farm")
    await _kidded_litter(client, other, 30, "TB")

    feeder = await worker_headers(client, owner, "FEEDER", "f04-feeder@farm.in")
    seen = _recovery(json_objects((await get_plan(client, feeder))["lines"]))
    overdue = _only(seen, recipe_code="CREEP")
    assert (overdue["creep_band"], overdue["heads"], overdue["weaning_overdue"]) == (
        OVERDUE_LABEL,
        2,
        True,
    )
    assert overdue["note"] == OVERDUE_NOTE

    beta = _recovery(json_objects((await get_plan(client, other))["lines"]))
    beta_creep = _only(beta, recipe_code="CREEP")
    assert (beta_creep["creep_band"], beta_creep["heads"]) == ("14–30 d", 2)
    assert not [line for line in beta if line["weaning_overdue"]], beta
    assert _only(beta, recipe_code="LACTATING_60_40")["heads"] == 1
