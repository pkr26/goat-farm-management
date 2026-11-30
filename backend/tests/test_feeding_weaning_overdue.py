"""feeding-04 (x-time-money-units-3): the kidding-recovery pen around weaning.

A litter recorded through the real breeding -> scan -> kidding workflow
whose day-60 weaning duty is still PENDING: the kids stay with their dam in
RECOVERY, so they must stay on the terminal creep ration, flagged overdue,
and never be planned (or price) the doe's lactating TMR. Completing the
weaning duty moves them to the growing pens and ends the creep line.
"""

from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.models.feed_rules import (
    CREEP_KG_PER_HEAD,
    DEPENDENT_KID_MAX_AGE_DAYS,
    OVERDUE_CREEP_BAND,
    WEANING_OVERDUE_NOTE,
    creep_band_for,
    creep_band_label,
    creep_daily_kg,
)
from app.models.species import GOAT_PROFILE
from app.utils import today

from .conftest import owner_with_farm
from .test_feeding_extended import _import_historical_animal, get_plan


async def _litter_kidded_days_ago(
    client: httpx.AsyncClient, headers: dict[str, str], days_ago: int
) -> tuple[int, list[int]]:
    """A 40 kg doe kidded ``days_ago`` with live twins, weaning not done.
    Returns (doe id, kid ids); every animal is weighed today."""
    kidding_date = today() - timedelta(days=days_ago)
    breeding_date = kidding_date - timedelta(days=GOAT_PROFILE.gestation_days)
    doe = await _import_historical_animal(
        client,
        headers,
        "WO-DOE",
        bucket="BREEDING",
        dob_days=900,
        weight_kg=40.0,
        weight_date=breeding_date,
    )
    sire = await _import_historical_animal(
        client,
        headers,
        "WO-SIRE",
        sex="M",
        bucket="BREEDING",
        dob_days=1000,
        weight_kg=35.0,
        weight_date=breeding_date,
    )
    breeding = await client.post(
        "/api/breeding",
        json={
            "doe_id": doe["id"],
            "buck_id": sire["id"],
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
            "date": (breeding_date + timedelta(days=32)).isoformat(),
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
                {"sex": "F", "status": "ALIVE", "birth_weight": 2.5},
                {"sex": "M", "status": "ALIVE", "birth_weight": 2.7},
            ],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    kid_ids = [kid["animal_id"] for kid in kidding.json()["kids"]]
    assert all(isinstance(kid_id, int) for kid_id in kid_ids)
    retired = await client.post(
        f"/api/animals/{sire['id']}/status",
        json={"new_status": "CULLED", "notes": "Support sire retired after the service"},
        headers=headers,
    )
    assert retired.status_code == 200, retired.text
    for animal_id, kg in [(doe["id"], 40.0), *((kid_id, 12.0) for kid_id in kid_ids)]:
        weighed = await client.post(
            f"/api/animals/{animal_id}/weight",
            json={"weight_kg": kg, "date": today().isoformat()},
            headers=headers,
        )
        assert weighed.status_code == 201, weighed.text
    return int(doe["id"]), [int(kid_id) for kid_id in kid_ids]


def _recovery_lines(plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lines = [line for line in plan["lines"] if line["bucket"] == "RECOVERY"]
    by_recipe = {line["recipe_code"]: line for line in lines}
    assert len(by_recipe) == len(lines), lines
    return by_recipe


async def test_overdue_weaning_from_the_real_kidding_workflow_keeps_kids_on_creep(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="feeding-overdue-workflow@farm.in")
    doe_id, kid_ids = await _litter_kidded_days_ago(client, headers, 65)
    tasks = await client.get("/api/tasks", headers=headers)
    assert tasks.status_code == 200, tasks.text
    overdue = tasks.json()["overdue"]
    weaning = [task for task in overdue if task["category"] == "WEANING"]
    assert len(weaning) == 1, overdue
    assert weaning[0]["due_date"] == (today() - timedelta(days=5)).isoformat()

    recovery = _recovery_lines(await get_plan(client, headers))
    assert set(recovery) == {"LACTATING_60_40", "CREEP"}
    doe = recovery["LACTATING_60_40"]
    assert doe["heads"] == 1
    assert doe["basis"] == "weight" and doe["mean_weight_kg"] == pytest.approx(40.0)
    assert doe["kg_per_head"] == pytest.approx(2.4)  # 40 kg x 4.0% / 0.6612
    creep = recovery["CREEP"]
    assert creep["creep_band"] == "61+ d"
    assert creep["heads"] == 2
    assert creep["kg_per_head"] == pytest.approx(0.3)
    assert creep["daily_kg"] == pytest.approx(0.6)
    assert creep["weaning_overdue"] is True
    assert creep["note"] == "weaning overdue — complete the weaning duty"

    done = await client.post(f"/api/tasks/{weaning[0]['id']}/complete", json={}, headers=headers)
    assert done.status_code == 200, done.text
    after = (await get_plan(client, headers))["lines"]
    assert not [line for line in after if line["recipe_code"] == "CREEP"], after
    assert not [line for line in after if line["bucket"] == "RECOVERY"], after
    assert not [line for line in after if line["weaning_overdue"]], after
    assert {line["bucket"] for line in after} == {"RESTING", "MALE_KIDS", "FEMALE_KIDS"}
    assert sum(line["heads"] for line in after) == 1 + len(kid_ids)
    assert doe_id not in kid_ids


# ---------------------------------------------------------------------------
# Pure twin: the overdue terminal band
# ---------------------------------------------------------------------------
def test_overdue_band_is_the_terminal_allowance_and_only_with_the_dam() -> None:
    weaning = GOAT_PROFILE.weaning_days
    assert OVERDUE_CREEP_BAND == ("61+ d", CREEP_KG_PER_HEAD)
    assert creep_band_for(weaning) == creep_band_for(weaning, with_dam=True) == ("46–60 d", 0.3)
    for age in (weaning + 1, 90, DEPENDENT_KID_MAX_AGE_DAYS - 1):
        assert creep_band_for(age) is None
        assert creep_daily_kg(age) == 0.0
        assert creep_band_label(age) is None
        assert creep_band_for(age, with_dam=True) == OVERDUE_CREEP_BAND
        assert creep_daily_kg(age, with_dam=True) == CREEP_KG_PER_HEAD
        assert creep_band_label(age, with_dam=True) == "61+ d"
    # Past the dependent-kid bound no animal is anyone's creep kid.
    assert creep_band_for(DEPENDENT_KID_MAX_AGE_DAYS, with_dam=True) is None
    assert creep_daily_kg(DEPENDENT_KID_MAX_AGE_DAYS, with_dam=True) == 0.0
    # Milk-fed kids get no creep with or without the dam.
    assert creep_band_for(GOAT_PROFILE.creep_start_days - 1, with_dam=True) is None
    assert WEANING_OVERDUE_NOTE == "weaning overdue — complete the weaning duty"


def test_dependent_kid_bound_sits_below_the_youngest_possible_farm_born_dam() -> None:
    """DEPENDENT_KID_MAX_AGE_DAYS (min breeding age x 30 d) must be under the
    youngest age at which a farm-born doe can have kidded: service no earlier
    than min_breeding_age_months whole calendar months (>= 28 days each) plus
    the shortest recordable gestation. Otherwise a young mother whose own dam
    is concurrently in RECOVERY would be fed her kid's creep line."""
    youngest_dam_days = GOAT_PROFILE.min_breeding_age_months * 28 + GOAT_PROFILE.min_gestation_days
    assert DEPENDENT_KID_MAX_AGE_DAYS == GOAT_PROFILE.min_breeding_age_months * 30 == 360
    assert youngest_dam_days > DEPENDENT_KID_MAX_AGE_DAYS
    assert GOAT_PROFILE.weaning_days < DEPENDENT_KID_MAX_AGE_DAYS
