"""Public litter outcomes schedule the literal postpartum care and recovery calendar."""

from datetime import timedelta

import httpx
import pytest

from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import all_tasks, make_kidding, pregnant_doe


@pytest.mark.parametrize("litter", ["alive", "needs-support", "stillborn", "neonatal-loss"])
async def test_public_postpartum_duties_follow_real_litter_outcomes_and_localized_dates(
    client: httpx.AsyncClient, litter: str
) -> None:
    owner = await owner_with_farm(client)
    reference_date = today()
    delivery_date = reference_date - timedelta(days=10)
    doe, _, breeding = await pregnant_doe(client, owner, tag="POSTPARTUM-DOE", gestation_days=160)
    kids: list[dict[str, object]]
    if litter == "alive":
        kids = [{"sex": "M", "colostrum_within_2h": True}, {"sex": "F"}]
    elif litter == "needs-support":
        kids = [
            {"sex": "M", "dam_rejected": True, "colostrum_within_2h": False},
            {"sex": "F", "status": "STILLBORN"},
        ]
    elif litter == "stillborn":
        kids = [{"sex": "F", "status": "STILLBORN"}]
    else:
        kids = [
            {
                "sex": sex,
                "status": "DIED",
                "mortality_reported_at": (delivery_date + timedelta(days=days)).isoformat(),
            }
            for sex, days in (("M", 2), ("F", 4))
        ]
    delivery = await make_kidding(
        client, owner, int(breeding["id"]), date=delivery_date.isoformat(), kids=kids
    )
    assert delivery["date"] == delivery_date.isoformat()
    assert len(delivery["kids"]) == len(kids)
    pending = [
        task
        for task in await all_tasks(client, owner)
        if task["breeding_record_id"] == breeding["id"] and task["status"] == "PENDING"
    ]
    care_date = (delivery_date + timedelta(days=1)).isoformat()
    expected = {
        "post_kidding_dam_check": ("HEALTH_CHECK", care_date),
        "kidding_stall_cleanout": ("CLEANING", care_date),
    }
    if litter in {"alive", "needs-support"}:
        expected["wean_kids"] = ("WEANING", (delivery_date + timedelta(days=60)).isoformat())
    else:
        # A real delayed neonatal loss extends dam recovery from the last
        # mortality fact; a stillbirth anchors recovery at delivery itself.
        lead_days = 18 if litter == "neonatal-loss" else 14
        expected["move_to_resting"] = (
            "BUCKET_MOVE",
            (delivery_date + timedelta(days=lead_days)).isoformat(),
        )
    if litter == "needs-support":
        expected["kid_support"] = ("HEALTH_CHECK", care_date)
    # health-03: a live litter also gets its early-life parasite checks. They
    # are litter duties (no animal link), so the dam's death or sale does not
    # cancel an orphaned litter's checks.
    litter_duties: set[str] = set()
    if litter in {"alive", "needs-support"}:
        expected["kid_coccidiosis_check"] = (
            "HEALTH_CHECK",
            (delivery_date + timedelta(days=28)).isoformat(),
        )
        expected["kid_weaning_parasite_check"] = (
            "HEALTH_CHECK",
            (delivery_date + timedelta(days=60)).isoformat(),
        )
        litter_duties = {"kid_coccidiosis_check", "kid_weaning_parasite_check"}
    # kidding-litter-and-colostrum re-baseline (register Q4, Q6, Q14): the
    # doe has no ET dose on record, so she is NOT_BOOSTED: each live-born kid
    # gets its ET at 7 days old (a duty of its own, linked to the litter's
    # pregnancy and to the kid), she owes one ET + TT dose at the first
    # vaccination session (the 1st or the 15th) from kidding + 14, and a dam
    # left with no live kid gets 14 daily udder checks from the day after her
    # recovery anchor.
    kidding_day = delivery_date
    session = kidding_day + timedelta(days=14)
    session = (
        session
        if session.day in (1, 15)
        else session.replace(day=15)
        if session.day < 15
        else (session.replace(day=1) + timedelta(days=32)).replace(day=1)
    )
    owed = [task for task in pending if task["title_key"] == "post_kidding_et_tt"]
    assert [(task["animal_id"], task["category"], task["due_date"]) for task in owed] == [
        (doe["id"], "VACCINE", session.isoformat())
    ]
    assert owed[0]["title_args"] == {
        "tag": "POSTPARTUM-DOE",
        "kidding_date": kidding_day.isoformat(),
        "due_date": session.isoformat(),
    }
    born_alive = [kid for kid in delivery["kids"] if kid["status"] == "ALIVE"]
    early_et = [task for task in pending if task["title_key"] == "kid_early_et"]
    assert sorted(task["animal_id"] for task in early_et) == sorted(
        kid["animal_id"] for kid in born_alive
    )
    for task in early_et:
        assert task["category"] == "VACCINE"
        assert task["due_date"] == (kidding_day + timedelta(days=7)).isoformat()
        assert task["title_args"]["dam_tag"] == "POSTPARTUM-DOE"
    udder = [task for task in pending if task["title_key"] == "dry_off_udder_check"]
    if litter in {"alive", "needs-support"}:
        assert udder == []
    else:
        anchor = kidding_day + timedelta(days=4 if litter == "neonatal-loss" else 0)
        assert sorted(task["due_date"] for task in udder) == [
            (anchor + timedelta(days=day)).isoformat() for day in range(1, 15)
        ]
        assert {task["animal_id"] for task in udder} == {doe["id"]}
    kidding_duties = {"post_kidding_et_tt", "kid_early_et", "dry_off_udder_check"}
    pending = [task for task in pending if task["title_key"] not in kidding_duties]
    assert len(pending) == len(expected)
    assert {task["title_key"] for task in pending} == expected.keys()
    for key, (category, due_date) in expected.items():
        duties = [task for task in pending if task["title_key"] == key]
        assert len(duties) == 1, key
        duty = duties[0]
        assert duty["animal_id"] == (None if key in litter_duties else doe["id"]), key
        assert duty["category"] == category
        assert duty["due_date"] == due_date, key
        assert duty["title_args"] == {"tag": "POSTPARTUM-DOE", "due_date": due_date}, key
