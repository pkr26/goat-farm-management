"""Husbandry-standards regressions for the kidding record path.

Wave-1A additions to record_kidding: server-derived parity, CAESAREAN ease,
neonatal care facts on kids (colostrum / navel dip / dam rejection),
postpartum dam facts (placenta / mastitis), and the generated duties
(postpartum dam check, stall cleanout, conditional kid support).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    Bucket,
    BucketMove,
    KiddingRecord,
    KidEntry,
    Task,
    TaskCategory,
    TaskStatus,
)
from app.models.species import GOAT_PROFILE
from app.schemas.kidding import KiddingCreateIn
from app.utils import today

from .conftest import owner_with_farm
from .type_helpers import JsonObject, json_object


def iso(d: date) -> str:
    return d.isoformat()


async def make_animal(
    client: httpx.AsyncClient, headers: dict[str, str], tag: str, *, sex: str
) -> dict[str, Any]:
    payload = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        # A buck lives in the sire pen: FOUNDATION, the doelings' pen, takes
        # no new male (UI decision 7).
        "current_bucket": "BREEDING" if sex == "M" else "FOUNDATION",
        "date_of_birth": iso(today() - timedelta(days=800)),
        "historical_import_reason": "Kidding-husbandry fixture",
        "weight_kg": 26.0 if sex == "F" else 32.0,
        "weight_date": iso(today() - timedelta(days=800)),
    }
    resp = await client.post("/api/animals", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def breed(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    doe_id: int,
    buck_id: int,
    breeding_date: date,
) -> dict[str, Any]:
    resp = await client.post(
        "/api/breeding",
        json={
            "doe_id": doe_id,
            "buck_id": buck_id,
            "breeding_date": iso(breeding_date),
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def confirm_pregnancy(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    breeding_id: int,
    *,
    kid_count: int = 2,
) -> dict[str, Any]:
    detail = (await client.get(f"/api/breeding/{breeding_id}", headers=headers)).json()
    scan = await client.post(
        f"/api/breeding/{breeding_id}/ultrasound",
        json={
            "pregnant": True,
            "kid_count": kid_count,
            "date": detail["ultrasound_date"],
        },
        headers=headers,
    )
    assert scan.status_code == 200, scan.text
    return json_object((await client.get(f"/api/breeding/{breeding_id}", headers=headers)).json())


async def confirmed_pregnancy(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    tag: str,
    bred_days_ago: int,
    kid_count: int = 2,
) -> tuple[JsonObject, JsonObject, JsonObject]:
    """Doe + buck, service `bred_days_ago` back, ultrasound-confirmed."""
    doe = await make_animal(client, headers, f"{tag}-F", sex="F")
    buck = await make_animal(client, headers, f"{tag}-M", sex="M")
    br = await breed(
        client, headers, doe["id"], buck["id"], today() - timedelta(days=bred_days_ago)
    )
    detail = await confirm_pregnancy(client, headers, br["id"], kid_count=kid_count)
    return doe, buck, detail


async def post_kidding(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    breeding_id: int,
    on: str,
    **overrides: Any,
) -> httpx.Response:
    payload: dict[str, Any] = {
        "breeding_record_id": breeding_id,
        "date": on,
        "ease": "NORMAL",
        "kids": [{"sex": "F"}],
    } | overrides
    return await client.post("/api/kidding", json=payload, headers=headers)


async def breeding_tasks(farm_id: int, breeding_record_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.breeding_record_id == breeding_record_id,
                    )
                )
            ).scalars()
        )


# ---------------------------------------------------------------------------
# Backward compatibility: legacy payloads and server-owned parity
# ---------------------------------------------------------------------------


async def test_legacy_payload_gets_wave1a_defaults(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-1", bred_days_ago=160)
    legacy = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert legacy.status_code == 201, legacy.text
    body = legacy.json()
    assert body["parity"] == 1
    assert body["placenta_passed"] is None
    assert body["mastitis_suspected"] is False
    assert [kid["colostrum_within_2h"] for kid in body["kids"]] == [None, None]
    assert [kid["navel_dipped"] for kid in body["kids"]] == [None, None]
    assert [kid["dam_rejected"] for kid in body["kids"]] == [False, False]


def test_parity_is_not_client_writable() -> None:
    with pytest.raises(ValidationError):
        KiddingCreateIn.model_validate(
            {
                "breeding_record_id": 1,
                "date": "2026-01-01",
                "parity": 3,
                "kids": [{"sex": "F"}],
            }
        )


async def test_parity_increments_across_two_kiddings(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal(client, headers, "HUSP-2-F", sex="F")
    buck = await make_animal(client, headers, "HUSP-2-M", sex="M")

    # First pregnancy: kidded 190 days ago with a stillborn litter (no
    # survivors → the doe recovers through her postpartum duty, not weaning).
    br1 = await breed(client, headers, doe["id"], buck["id"], today() - timedelta(days=340))
    detail1 = await confirm_pregnancy(client, headers, br1["id"], kid_count=1)
    first = await post_kidding(
        client,
        headers,
        br1["id"],
        detail1["expected_kidding_date"],
        kids=[{"sex": "F", "status": "STILLBORN"}],
    )
    assert first.status_code == 201, first.text
    assert first.json()["parity"] == 1

    async with get_sessionmaker()() as db:
        recovery = (
            await db.execute(
                select(Task).where(
                    Task.farm_id == farm_id,
                    Task.breeding_record_id == br1["id"],
                    Task.category == TaskCategory.BUCKET_MOVE.value,
                    Task.status == TaskStatus.PENDING.value,
                )
            )
        ).scalar_one()
    done = await client.post(f"/api/tasks/{recovery.id}/complete", headers=headers)
    assert done.status_code == 200, done.text
    # Completing the duty today stamps the RESTING entry with today's date
    # (task completion is an event on the farm's business calendar), but the
    # paper timeline has the doe resting since her recovery due date —
    # kidding day + postpartum_recovery_days, 176 days ago. Backdate the
    # entry like any late-recorded fact; the rest-and-flush window is
    # effective-date based, so the re-breed move below reflects the real
    # calendar instead of being blocked for a 0-day residency.
    kidding_day = date.fromisoformat(detail1["expected_kidding_date"])
    async with get_sessionmaker()() as db:
        resting_entry = (
            await db.execute(
                select(BucketMove)
                .where(
                    BucketMove.farm_id == farm_id,
                    BucketMove.animal_id == doe["id"],
                    BucketMove.to_bucket == Bucket.RESTING.value,
                )
                .order_by(BucketMove.id.desc())
                .limit(1)
            )
        ).scalar_one()
        resting_entry.effective_date = kidding_day + timedelta(
            days=GOAT_PROFILE.postpartum_recovery_days
        )
        await db.commit()
    moved = await client.post(
        f"/api/animals/{doe['id']}/move",
        json={"to_bucket": "BREEDING", "reason": "re-breed after recovery"},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text

    # Second pregnancy (well past the 14-day voluntary waiting period).
    br2 = await breed(client, headers, doe["id"], buck["id"], today() - timedelta(days=170))
    detail2 = await confirm_pregnancy(client, headers, br2["id"], kid_count=1)
    second = await post_kidding(client, headers, br2["id"], detail2["expected_kidding_date"])
    assert second.status_code == 201, second.text
    assert second.json()["parity"] == 2


# ---------------------------------------------------------------------------
# Stillborn litter validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "care_field",
    [
        {"colostrum_within_2h": True},
        {"navel_dipped": True},
        {"dam_rejected": True},
    ],
)
async def test_stillborn_kid_rejects_neonatal_care_fields(
    client: httpx.AsyncClient, care_field: dict[str, bool]
) -> None:
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-3", bred_days_ago=160)
    resp = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        kids=[{"sex": "F", "status": "STILLBORN"} | care_field],
    )
    assert resp.status_code == 422, resp.text


async def test_stillborn_kid_without_care_fields_records_nulls(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-4", bred_days_ago=160)
    resp = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        kids=[{"sex": "F", "status": "STILLBORN"}],
    )
    assert resp.status_code == 201, resp.text
    kid = resp.json()["kids"][0]
    assert kid["colostrum_within_2h"] is None
    assert kid["navel_dipped"] is None
    assert kid["dam_rejected"] is False


# ---------------------------------------------------------------------------
# CAESAREAN ease and postpartum dam facts
# ---------------------------------------------------------------------------


async def test_caesarean_ease_accepted_and_persisted(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-5", bred_days_ago=160)
    resp = await post_kidding(
        client, headers, br["id"], br["expected_kidding_date"], ease="CAESAREAN"
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["ease"] == "CAESAREAN"
    async with get_sessionmaker()() as db:
        row = (
            await db.execute(select(KiddingRecord).where(KiddingRecord.id == resp.json()["id"]))
        ).scalar_one()
    assert row.ease == "CAESAREAN"


async def test_postpartum_dam_facts_persisted(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-6", bred_days_ago=160)
    resp = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        placenta_passed=True,
        mastitis_suspected=True,
        kids=[{"sex": "F", "colostrum_within_2h": True, "navel_dipped": True}],
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["placenta_passed"] is True
    assert body["mastitis_suspected"] is True
    async with get_sessionmaker()() as db:
        record = (
            await db.execute(select(KiddingRecord).where(KiddingRecord.id == body["id"]))
        ).scalar_one()
        entry = (
            await db.execute(select(KidEntry).where(KidEntry.kidding_record_id == record.id))
        ).scalar_one()
    assert record.placenta_passed is True
    assert record.mastitis_suspected is True
    assert entry.colostrum_within_2h is True
    assert entry.navel_dipped is True
    assert entry.dam_rejected is False


@pytest.mark.parametrize(
    "coerced", [1, 0, "true", "false"], ids=["int-one", "int-zero", "str-true", "str-false"]
)
async def test_kidding_care_booleans_answer_422_for_coerced_values(
    client: httpx.AsyncClient, coerced: object
) -> None:
    """Kidding care facts used plain bool, so 1/"true" posed as recorded care
    while every sibling strict endpoint 422s (2026-10-01 audit, 04-3)."""
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-6C", bred_days_ago=160)

    rejected = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        placenta_passed=coerced,
        kids=[{"sex": "F", "dam_rejected": coerced}],
    )
    assert rejected.status_code == 422, rejected.text

    # The same shape with genuine JSON booleans is the happy path: the fix
    # tightens coercion only, never the accepted value set.
    accepted = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        placenta_passed=True,
        mastitis_suspected=False,
        kids=[{"sex": "F", "colostrum_within_2h": True, "navel_dipped": False}],
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["placenta_passed"] is True
    assert accepted.json()["kids"][0]["colostrum_within_2h"] is True


# ---------------------------------------------------------------------------
# Generated postpartum duties
# ---------------------------------------------------------------------------


async def test_postpartum_dam_check_and_stall_cleanout_duties(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-7", bred_days_ago=160)
    kidding_date = date.fromisoformat(br["expected_kidding_date"])
    resp = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        kids=[
            {"sex": "M", "colostrum_within_2h": True, "navel_dipped": True},
            {"sex": "F", "colostrum_within_2h": True},
        ],
    )
    assert resp.status_code == 201, resp.text

    tasks = await breeding_tasks(int(headers["X-Farm-Id"]), br["id"])
    due = kidding_date + timedelta(days=GOAT_PROFILE.postpartum_care_lead_days)

    # health-03 adds the litter's two parasite checks (HEALTH_CHECK too);
    # they are pinned in test_kidding_schedules_litter_coccidiosis_and_weaning_parasite_checks.
    dam_checks = [
        t
        for t in tasks
        if t.category == TaskCategory.HEALTH_CHECK.value
        and t.title_key not in {"kid_coccidiosis_check", "kid_weaning_parasite_check"}
    ]
    assert len(dam_checks) == 1
    dam_check = dam_checks[0]
    assert dam_check.title == (
        f"Post-kidding dam check: {doe['tag_number']} — placenta passed? "
        "udder/mastitis check, warm water, light feed, clean hindquarters"
    )
    assert dam_check.due_date == due
    assert dam_check.animal_id == doe["id"]
    assert dam_check.breeding_record_id == br["id"]
    assert dam_check.auto_generated is True

    cleanings = [t for t in tasks if t.category == TaskCategory.CLEANING.value]
    assert len(cleanings) == 1
    cleaning = cleanings[0]
    assert cleaning.title == (
        f"Clean & disinfect kidding stall: {doe['tag_number']} — "
        "remove soiled bedding, disinfect, re-bed dry"
    )
    assert cleaning.due_date == due
    assert cleaning.animal_id == doe["id"]
    assert cleaning.breeding_record_id == br["id"]
    assert cleaning.auto_generated is True

    # Healthy litter (colostrum inside 2h, dam nursing) → no support duty.
    assert not any(t.title.startswith("Kid support:") for t in tasks)


@pytest.mark.parametrize(
    ("kid", "expect_support"),
    [
        ({"sex": "M", "colostrum_within_2h": False}, True),
        ({"sex": "M", "colostrum_within_2h": True, "dam_rejected": True}, True),
        ({"sex": "M", "colostrum_within_2h": True}, False),
        ({"sex": "M"}, False),  # unrecorded colostrum is not a missed feeding
    ],
)
async def test_kid_support_duty_follows_colostrum_and_rejection(
    client: httpx.AsyncClient, kid: dict[str, Any], expect_support: bool
) -> None:
    headers = await owner_with_farm(client)
    doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-8", bred_days_ago=160)
    kidding_date = date.fromisoformat(br["expected_kidding_date"])
    resp = await post_kidding(client, headers, br["id"], br["expected_kidding_date"], kids=[kid])
    assert resp.status_code == 201, resp.text

    tasks = await breeding_tasks(int(headers["X-Farm-Id"]), br["id"])
    support = [t for t in tasks if t.title.startswith("Kid support:")]
    if not expect_support:
        assert support == []
        return
    assert len(support) == 1
    duty = support[0]
    assert duty.title == (
        f"Kid support: bottle-feed / colostrum replacer for {doe['tag_number']}'s litter"
    )
    assert duty.category == TaskCategory.HEALTH_CHECK.value
    assert duty.due_date == kidding_date + timedelta(days=GOAT_PROFILE.postpartum_care_lead_days)
    assert duty.animal_id == doe["id"]
    assert duty.breeding_record_id == br["id"]


async def test_kid_support_duty_ignores_non_alive_kids(client: httpx.AsyncClient) -> None:
    """A kid that died after birth never triggers the bottle-feed plan."""
    headers = await owner_with_farm(client)
    kidding_day = today() - timedelta(days=10)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-9", bred_days_ago=170)
    resp = await post_kidding(
        client,
        headers,
        br["id"],
        iso(kidding_day),
        kids=[
            {
                "sex": "M",
                "status": "DIED",
                "colostrum_within_2h": False,
                "mortality_reported_at": iso(today() - timedelta(days=5)),
            }
        ],
    )
    assert resp.status_code == 201, resp.text
    tasks = await breeding_tasks(int(headers["X-Farm-Id"]), br["id"])
    assert not any(t.title.startswith("Kid support:") for t in tasks)


# ---------------------------------------------------------------------------
# health-03: per-litter early-life parasite checks
# ---------------------------------------------------------------------------


async def change_status(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, status: str
) -> None:
    resp = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": status, "date": iso(today())},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


def litter_checks(tasks: list[Task]) -> dict[str, Task]:
    return {
        str(task.title_key): task
        for task in tasks
        if task.title_key in {"kid_coccidiosis_check", "kid_weaning_parasite_check"}
    }


async def test_kidding_schedules_litter_coccidiosis_and_weaning_parasite_checks(
    client: httpx.AsyncClient,
) -> None:
    """domain-osmanabadi-telangana-3: a live litter gets a 4-week coccidiosis
    check (scours, pen dung sample, coccidiostat per the vet plan) and a
    weaning-day parasite check (FAMACHA + pooled egg count, drench by result).
    Both are litter duties linked to the pregnancy, not to the dam."""
    headers = await owner_with_farm(client)
    doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-10", bred_days_ago=160)
    kidding_date = date.fromisoformat(br["expected_kidding_date"])
    resp = await post_kidding(
        client, headers, br["id"], br["expected_kidding_date"], kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert resp.status_code == 201, resp.text

    checks = litter_checks(await breeding_tasks(int(headers["X-Farm-Id"]), br["id"]))
    assert set(checks) == {"kid_coccidiosis_check", "kid_weaning_parasite_check"}
    tag = doe["tag_number"]
    # kidding-litter-and-colostrum re-baseline (register LITTER-CHECKS): the
    # checks state the decided rules (scours from 3 weeks: the coccidiosis
    # drug and fluids the same day; 5,000 oocysts/g without scours: new
    # bedding and a recount in 7 days; 400 eggs/g at weaning: drench every
    # kid, else only FAMACHA 3 or more).
    expected = {
        "kid_coccidiosis_check": (
            kidding_date + timedelta(days=28),
            f"Kid coccidiosis check: {tag}'s litter at 4 weeks — pooled kid dung for "
            "oocysts; watery/bloody scours: coccidiosis drug + fluids today; "
            "5,000+/g, no scours: new bedding, recount in 7 days",
        ),
        "kid_weaning_parasite_check": (
            kidding_date + timedelta(days=GOAT_PROFILE.weaning_days),
            f"Weaning parasite check: {tag}'s kids — FAMACHA every kid, pooled dung sample "
            "for worm eggs and coccidia; 400+ eggs/g: deworm every kid, else only "
            "FAMACHA 3+; coccidia as at 4 weeks",
        ),
    }
    for key, (due, title) in expected.items():
        duty = checks[key]
        assert duty.category == TaskCategory.HEALTH_CHECK.value, key
        assert duty.status == TaskStatus.PENDING.value, key
        assert duty.due_date == due, key
        assert duty.title == title, key
        assert duty.title_args == {"tag": tag, "due_date": due.isoformat()}, key
        assert duty.breeding_record_id == br["id"], key
        # A litter duty: the dam's death or sale (which early-weans the kids)
        # must not cancel the kids' checks.
        assert duty.animal_id is None, key
        assert duty.purchase_batch_id is None, key
        assert duty.auto_generated is True, key


async def test_stillborn_litter_gets_no_litter_checks(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-11", bred_days_ago=160)
    resp = await post_kidding(
        client,
        headers,
        br["id"],
        br["expected_kidding_date"],
        kids=[{"sex": "F", "status": "STILLBORN"}],
    )
    assert resp.status_code == 201, resp.text
    assert litter_checks(await breeding_tasks(int(headers["X-Farm-Id"]), br["id"])) == {}


async def test_litter_checks_are_skipped_when_no_kid_of_the_litter_is_left(
    client: httpx.AsyncClient,
) -> None:
    """The first kid's death leaves the checks for its sibling; the last kid's
    death (replan_dam_after_last_kid_death's case) skips both."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    kidding_day = today() - timedelta(days=10)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-12", bred_days_ago=160)
    resp = await post_kidding(
        client, headers, br["id"], iso(kidding_day), kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert resp.status_code == 201, resp.text
    kid_ids = [int(kid["animal_id"]) for kid in resp.json()["kids"]]

    await change_status(client, headers, kid_ids[0], "DEAD")
    checks = litter_checks(await breeding_tasks(farm_id, br["id"]))
    assert {task.status for task in checks.values()} == {TaskStatus.PENDING.value}

    await change_status(client, headers, kid_ids[1], "DEAD")
    checks = litter_checks(await breeding_tasks(farm_id, br["id"]))
    assert len(checks) == 2
    for task in checks.values():
        assert task.status == TaskStatus.SKIPPED.value
        assert task.skip_reason == "No kid of this litter is left in the herd"
        assert task.skipped_by_id is None
    # The weaning plan was replaced as before (no survivor to wean).
    weaning = [
        task for task in await breeding_tasks(farm_id, br["id"]) if task.title_key == "wean_kids"
    ]
    assert [task.status for task in weaning] == [TaskStatus.SKIPPED.value]


async def test_litter_checks_survive_the_dams_death(client: httpx.AsyncClient) -> None:
    """An orphaned litter still needs its coccidiosis and weaning checks (the
    dam's own pending duties are cancelled and her kids are early-weaned)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    kidding_day = today() - timedelta(days=10)
    doe, _buck, br = await confirmed_pregnancy(client, headers, tag="HUSP-13", bred_days_ago=160)
    resp = await post_kidding(client, headers, br["id"], iso(kidding_day), kids=[{"sex": "F"}])
    assert resp.status_code == 201, resp.text

    await change_status(client, headers, doe["id"], "DEAD")
    tasks = await breeding_tasks(farm_id, br["id"])
    checks = litter_checks(tasks)
    assert {task.status for task in checks.values()} == {TaskStatus.PENDING.value}
    assert len(checks) == 2
    dam_check = [task for task in tasks if task.title_key == "post_kidding_dam_check"]
    assert [task.status for task in dam_check] == [TaskStatus.SKIPPED.value]
