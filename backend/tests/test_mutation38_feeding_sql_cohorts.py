"""Conserve real SQL-plan cohorts, historical ration evidence and displayed ordering."""

from datetime import datetime, time, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import BucketDefinition, Farm, WeightRecord
from app.models.feed_rules import DEPENDENT_KID_MAX_AGE_DAYS
from app.services.feeding import feeding_plan
from app.services.retention import _delete_batch
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import _orm_animal, make_animal


async def test_historical_plan_preserves_one_head_and_the_latest_as_of_scale_reading(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="feeding-historical-ref@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    reference = today() - timedelta(days=5)
    async with get_sessionmaker()() as db:
        animal = _orm_animal(farm_id, "AS-OF-RATION", sex="F", bucket="FOUNDATION", dob_days=500)
        db.add(animal)
        await db.flush()
        db.add_all(
            WeightRecord(farm_id=farm_id, animal_id=animal.id, date=observed, weight_kg=weight)
            for observed, weight in [
                (reference - timedelta(days=1), 30.0),
                (reference, 40.0),
                (today(), 80.0),
            ]
        )
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, reference)
        assert len(lines) == 1 and lines[0]["heads"] == 1
        assert lines[0]["basis"] == "weight"
        assert lines[0]["mean_weight_kg"] == 40.0
        # 40 kg × 3.5% = 1.40 kg DM / 0.6612 = 2.117 kg, capped at 2 × the
        # 1.05 kg FOUNDATION default; the 80 kg reading after ref is ignored.
        assert lines[0]["kg_per_head"] == pytest.approx(2.1)
        assert lines[0]["daily_kg"] == pytest.approx(2.1)


@pytest.mark.parametrize(
    "days_since_arrival,recipe", [(2, "DRY_ROUGHAGE_ONLY"), (3, "MAINTENANCE_75_25")]
)
async def test_quarantine_plan_switches_on_the_literal_third_calendar_day(
    client: httpx.AsyncClient, days_since_arrival: int, recipe: str
) -> None:
    owner = await owner_with_farm(client, email="feeding-quarantine-day@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    reference = today()
    async with get_sessionmaker()() as db:
        animal = _orm_animal(
            farm_id, "QUARANTINE-CALENDAR", sex="F", bucket="QUARANTINE", dob_days=500
        )
        # Existing imported cohort with an actual known creation/arrival
        # instant, using the farm's India business calendar and no fabricated
        # reproductive history. This is the plan's documented no-move anchor.
        animal.created_at = datetime.combine(
            reference - timedelta(days=days_since_arrival), time(6)
        )
        db.add(animal)
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, reference)
        assert len(lines) == 1 and lines[0]["heads"] == 1
        assert lines[0]["recipe_code"] == recipe


async def test_creep_includes_day_sixty_and_requires_the_actual_active_recovery_dam(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="feeding-dependent-dam@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        dam = _orm_animal(farm_id, "DEPENDENT-DAM", sex="F", bucket="RECOVERY", dob_days=800)
        db.add(dam)
        await db.flush()
        dam_id = dam.id
        db.add_all(
            _orm_animal(
                farm_id, f"DEPENDENT-{age}", sex="F", bucket="RECOVERY", dob_days=age, dam_id=dam_id
            )
            for age in [40, 60]
        )
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        before = await feeding_plan(db, farm, today())
        terminal = next(line for line in before if line["creep_band"] == "46–60 d")
        assert terminal["heads"] == 1 and terminal["kg_per_head"] == 0.3
        assert terminal["segment"] == "CREEP_BAND"
    recorded = await client.post(
        f"/api/animals/{dam_id}/status",
        headers=owner,
        json={
            "new_status": "DEAD",
            "date": today().isoformat(),
            "notes": "Recorded death of the restored legacy dam",
        },
    )
    assert recorded.status_code == 200, recorded.text
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        after = await feeding_plan(db, farm, today())
        assert len(after) == 1 and after[0]["heads"] == 2
        assert after[0]["recipe_code"] == "LACTATING_60_40"
        assert after[0]["segment"] == "ALL"


async def _weighed_recovery_pen(farm_id: int, kid_ages: list[int], tag: str) -> None:
    """A 40 kg doe in RECOVERY with her kids, every animal weighed today
    (the kids at 12 kg): the x-time-money-units-3 probe pen."""
    async with get_sessionmaker()() as db:
        dam = _orm_animal(farm_id, f"{tag}-DAM", sex="F", bucket="RECOVERY", dob_days=800)
        db.add(dam)
        await db.flush()
        kids = [
            _orm_animal(
                farm_id,
                f"{tag}-KID-{n}",
                sex="M" if n % 2 else "F",
                bucket="RECOVERY",
                dob_days=age,
                dam_id=dam.id,
            )
            for n, age in enumerate(kid_ages)
        ]
        db.add_all(kids)
        await db.flush()
        db.add(WeightRecord(farm_id=farm_id, animal_id=dam.id, date=today(), weight_kg=40.0))
        db.add_all(
            WeightRecord(farm_id=farm_id, animal_id=kid.id, date=today(), weight_kg=12.0)
            for kid in kids
        )
        await db.commit()


def _doe_line(lines: list[dict[str, Any]]) -> dict[str, Any]:
    doe_lines = [
        line
        for line in lines
        if line["bucket"] == "RECOVERY" and line["recipe_code"] == "LACTATING_60_40"
    ]
    assert len(doe_lines) == 1, lines
    return doe_lines[0]


@pytest.mark.parametrize("kid_age", [59, 60])
async def test_weaning_day_kid_weights_never_price_the_doe_line(
    client: httpx.AsyncClient, kid_age: int
) -> None:
    """Weaning day (kidding + 60) is still a creep day for the kids, and
    their light weights must not drag their mother's lactation ration down
    (x-time-money-units-3: 2 x 12 kg kids used to price the 40 kg doe at a
    21.3 kg mean)."""
    owner = await owner_with_farm(client, email=f"feeding-weaning-day-{kid_age}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _weighed_recovery_pen(farm_id, [kid_age, kid_age], f"WD{kid_age}")
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, today())
    doe = _doe_line(lines)
    assert doe["heads"] == 1
    assert doe["basis"] == "weight" and doe["mean_weight_kg"] == 40.0
    # 40 kg x 4.0% = 1.60 kg DM / 0.6612 = 2.420 -> 2.40 kg as fed
    assert doe["dmi_target_kg_per_head"] == pytest.approx(1.6)
    assert doe["kg_per_head"] == pytest.approx(2.4)
    creep = [line for line in lines if line["recipe_code"] == "CREEP"]
    assert len(creep) == 1, lines
    assert creep[0]["creep_band"] == "46–60 d"
    assert creep[0]["heads"] == 2 and creep[0]["kg_per_head"] == 0.3
    assert creep[0]["basis"] == "flat" and creep[0]["mean_weight_kg"] is None
    assert creep[0]["note"] is None and creep[0]["weaning_overdue"] is False
    assert sum(line["heads"] for line in lines) == 3


async def test_overdue_weaning_kids_stay_on_terminal_creep(
    client: httpx.AsyncClient,
) -> None:
    """Kids still in RECOVERY with their ACTIVE dam after day 60 (the weaning
    duty is late, or weak kids are held back) stay on the terminal 0.3 kg
    creep band, flagged, instead of each eating the doe's 60:40 TMR and
    dragging her ration down."""
    owner = await owner_with_farm(client, email="feeding-weaning-overdue@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _weighed_recovery_pen(farm_id, [61, 65], "WO")
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, today())
    doe = _doe_line(lines)
    assert doe["heads"] == 1
    assert doe["basis"] == "weight" and doe["mean_weight_kg"] == 40.0
    assert doe["kg_per_head"] == pytest.approx(2.4)
    assert doe["note"] is None and doe["weaning_overdue"] is False
    creep = [line for line in lines if line["recipe_code"] == "CREEP"]
    assert len(creep) == 1, lines
    overdue = creep[0]
    assert overdue["creep_band"] == "61+ d"
    assert overdue["segment"] == "CREEP_BAND"
    assert overdue["line_id"] == "RECOVERY:CREEP:creep:61+ d"
    assert overdue["heads"] == 2
    assert overdue["kg_per_head"] == 0.3 and overdue["daily_kg"] == pytest.approx(0.6)
    assert overdue["basis"] == "flat" and overdue["mean_weight_kg"] is None
    assert overdue["note"] == "weaning overdue — complete the weaning duty"
    assert overdue["weaning_overdue"] is True
    assert sum(line["heads"] for line in lines) == 3


@pytest.mark.parametrize(
    ("age", "recipe", "band"),
    [
        (DEPENDENT_KID_MAX_AGE_DAYS - 1, "CREEP", "61+ d"),
        # At the bound the animal is an adult: a farm-born doe kids at
        # ~17 months at the earliest, so a RECOVERY animal this old whose own
        # dam is concurrently in RECOVERY is a mother, never a creep kid.
        (DEPENDENT_KID_MAX_AGE_DAYS, "LACTATING_60_40", None),
    ],
)
async def test_dependent_kid_age_bound_separates_an_overdue_kid_from_a_farm_born_dam(
    client: httpx.AsyncClient, age: int, recipe: str, band: str | None
) -> None:
    owner = await owner_with_farm(client, email=f"feeding-dependent-bound-{age}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        dam = _orm_animal(farm_id, "BOUND-DAM", sex="F", bucket="RECOVERY", dob_days=1500)
        db.add(dam)
        await db.flush()
        db.add(
            _orm_animal(
                farm_id, "BOUND-CHILD", sex="F", bucket="RECOVERY", dob_days=age, dam_id=dam.id
            )
        )
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, today())
    by_recipe = {line["recipe_code"]: line for line in lines}
    if recipe == "CREEP":
        assert by_recipe["CREEP"]["heads"] == 1 and by_recipe["CREEP"]["creep_band"] == band
        assert by_recipe["LACTATING_60_40"]["heads"] == 1
    else:
        assert set(by_recipe) == {"LACTATING_60_40"}
        assert by_recipe["LACTATING_60_40"]["heads"] == 2


async def test_an_already_weaned_day_sixty_grower_keeps_its_actual_weight_basis(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="feeding-weaned-day-sixty@farm.in")
    await make_animal(
        client, owner, "WEANED-SIXTY", bucket="FEMALE_KIDS", dob_days=60, weight_kg=10.0
    )
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, int(owner["X-Farm-Id"]))
        assert farm is not None
        lines = await feeding_plan(db, farm, today())
        assert len(lines) == 1 and lines[0]["heads"] == 1
        assert lines[0]["basis"] == "weight" and lines[0]["mean_weight_kg"] == 10.0
        # 10 kg × 3.5% = 0.35 kg DM / 0.6612 = 0.529 → 0.55 kg as fed
        assert lines[0]["kg_per_head"] == 0.55


async def test_breeding_plan_orders_female_then_male_and_supplements_only_bucks(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="feeding-sex-order@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add_all(
            [_orm_animal(farm_id, "ORDER-MALE", sex="M", bucket="BREEDING", dob_days=900)]
            + [
                _orm_animal(farm_id, f"ORDER-FEMALE-{n}", sex="F", bucket="BREEDING", dob_days=800)
                for n in range(3)
            ]
        )
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, today())
        assert [line["segment"] for line in lines] == ["FEMALE", "MALE"]
        assert [line["heads"] for line in lines] == [3, 1]
        assert [line["kg_per_head"] for line in lines] == [1.5, 2.0]
        assert lines[0]["note"] is None
        assert lines[1]["note"] == "includes 0.5 kg breeding-season supplement"
        assert [shift["pct"] for shift in lines[0]["shifts"]] == [40, 20, 40]


async def test_plan_orders_equal_native_reference_priorities_with_a_missing_definition(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="feeding-restored-reference@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        definitions = list((await db.execute(select(BucketDefinition))).scalars())
        saved: dict[str, dict[str, Any]] = {
            definition.code: {
                "id": definition.id,
                "code": definition.code,
                "name": definition.name,
                "who": definition.who,
                "exit_rule": definition.exit_rule,
                "daily_kg_per_head": definition.daily_kg_per_head,
                "sort_order": definition.sort_order,
            }
            for definition in definitions
        }
        try:
            foundation = next(d for d in definitions if d.code == "FOUNDATION")
            removed = await _delete_batch(
                db,
                table=BucketDefinition,
                id_column=BucketDefinition.id,
                candidates=select(BucketDefinition.id).where(BucketDefinition.id == foundation.id),
                batch_size=1,
            )
            assert removed == 1
            for definition in definitions:
                if definition.code in {"QUARANTINE", "BREEDING"}:
                    definition.sort_order = 99
            # Real restored configuration compatibility: the definition row
            # has no inbound FK, sort_order allows nonnegative tied priorities,
            # and startup seeding deliberately preserves existing configuration.
            # Clinical animal buckets are intact and no constraint is disabled.
            db.add_all(
                [
                    _orm_animal(farm_id, "REFERENCE-Q", sex="F", bucket="QUARANTINE", dob_days=500),
                    _orm_animal(farm_id, "REFERENCE-F", sex="F", bucket="FOUNDATION", dob_days=500),
                    _orm_animal(farm_id, "REFERENCE-B-M", sex="M", bucket="BREEDING", dob_days=900),
                    *[
                        _orm_animal(
                            farm_id, f"REFERENCE-B-F-{n}", sex="F", bucket="BREEDING", dob_days=800
                        )
                        for n in range(3)
                    ],
                ]
            )
            await db.commit()
            farm = await db.get(Farm, farm_id)
            assert farm is not None
            lines = await feeding_plan(db, farm, today())
            assert [(line["bucket"], line["segment"]) for line in lines] == [
                ("QUARANTINE", "ALL"),
                ("FOUNDATION", "ALL"),
                ("BREEDING", "FEMALE"),
                ("BREEDING", "MALE"),
            ]
            assert [line["heads"] for line in lines] == [1, 1, 3, 1]
            assert sum(line["heads"] for line in lines) == 6
        finally:
            await db.rollback()
            current = {d.code: d for d in (await db.execute(select(BucketDefinition))).scalars()}
            for code, original in saved.items():
                if code not in current:
                    db.add(BucketDefinition(**original))
                else:
                    for key, value in original.items():
                        setattr(current[code], key, value)
            await db.commit()
            restored = list((await db.execute(select(BucketDefinition))).scalars())
            assert {
                d.code: {key: getattr(d, key) for key in saved[d.code]} for d in restored
            } == saved
