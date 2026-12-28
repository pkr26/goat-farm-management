"""herd-round-deferrals-and-spacing: purchase-batch duties and vaccine records.

Every vaccine record is judged by the one deferral rule on its dose day
(its dosed_on when later than its date), by its list's kind: a batch duty
leaves out the quarantine goats the rule defers and closes with the rest
(empty: no event), writing an author-less row per goat left out (R14); a
record naming a deferred goat is refused with 409 VACCINE_DEFERRED unless
vaccine_deferral_given_ids names her ('Vaccinated anyway'), and then her
record keeps the reasons it overrode (R15, I1). A seller's earlier dose is
never checked. These run on the farm's real business date (the routes
record nothing in the future), with dates counted from it.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, HealthRoundCoverage
from app.services.health_rounds import refresh_round_deferrals

from .herd_round_deferrals_helpers import (
    ARRIVED_DAYS_AGO,
    ET,
    animal,
    batch_with_duties,
    deferral_rows,
    farm,
    farm_other,
    farm_today,
    linked_review,
    one_animal,
    quiet_doe,
    record_duty,
    service,
    set_animal,
    set_bucket,
    task_of,
)
from .test_hfu_02_release_rounds import herd_round
from .test_young_stock_course import seed_dose

PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
CHECK = "/api/health/events/vaccine-deferral-check"


# ---------------------------------------------------------------------------
# B-GOATPOX-DUTY, B-EXACT-SET, B-PPR-DUTY
# ---------------------------------------------------------------------------
async def test_b_goat_pox_duty_closes_empty_for_the_default_all_female_batch(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-B-GOATPOX-DUTY
    """
    headers, farm_id = await farm(client)
    batch_id, animals, duties = await batch_with_duties(client, headers, farm_id)
    duty = duties["quarantine_goat_pox_vaccine"]
    review = await linked_review(client, headers, batch_id, duty)
    assert review["target_animal_ids"] == []
    assert sorted(item["animal_id"] for item in review["deferred"]) == animals
    assert {item["reason"] for item in review["deferred"]} == {"LIVE_VACCINE_POSSIBLE_PREGNANCY"}
    assert {item["programme"] for item in review["deferred"]} == {"Goat Pox"}
    assert all(not item["stored"] for item in review["deferred"])
    recorded = await record_duty(client, headers, batch_id, duty, [])
    assert recorded.status_code == 201, recorded.text
    assert recorded.json() == []
    assert (await task_of(duty.id)).status == "DONE"
    rows = await deferral_rows(duty.id)
    assert sorted(animal_id for animal_id, _programme in rows) == animals
    for row in rows.values():
        assert row.programme == "Goat Pox"
        assert row.round_task_id is None
        assert row.reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
        assert row.deferred_on == farm_today()


async def test_b_goat_pox_duty_doses_males_and_young_females(client: httpx.AsyncClient) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-B-GOATPOX-DUTY
    """
    headers, farm_id = await farm(client)
    batch_id, animals, duties = await batch_with_duties(client, headers, farm_id, count=3)
    adult_female, male, young_female = animals
    arrived = farm_today() - timedelta(days=ARRIVED_DAYS_AGO)
    await set_animal(male, sex="M")
    # quarantine-v2 round A, repair 1 re-baseline (S6, R28): bought under 3
    # months (85 days old, by her own birth date): never possibly pregnant
    # from her purchase; old enough for Goat Pox by today.
    await set_animal(young_female, date_of_birth=arrived - timedelta(days=85), estimated_dob=None)
    duty = duties["quarantine_goat_pox_vaccine"]
    review = await linked_review(client, headers, batch_id, duty)
    assert review["target_animal_ids"] == sorted([male, young_female])
    assert [item["animal_id"] for item in review["deferred"]] == [adult_female]
    recorded = await record_duty(client, headers, batch_id, duty, review["target_animal_ids"])
    assert recorded.status_code == 201, recorded.text
    assert sorted(row["animal_id"] for row in recorded.json()) == sorted([male, young_female])
    assert set(await deferral_rows(duty.id)) == {(adult_female, "Goat Pox")}


async def test_b_exact_set_the_full_set_names_the_deferred_female(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-B-EXACT-SET
    """
    headers, farm_id = await farm(client)
    batch_id, animals, duties = await batch_with_duties(client, headers, farm_id, count=2)
    female, male = animals
    await set_animal(male, sex="M")
    duty = duties["quarantine_goat_pox_vaccine"]
    refused = await record_duty(client, headers, batch_id, duty, animals)
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["reason"] == "VACCINE_DEFERRED"
    assert body["params"]["animal_ids"] == [str(female)]
    assert body["params"]["reasons"] == ["LIVE_VACCINE_POSSIBLE_PREGNANCY"]
    assert body["params"]["count"] == 1
    # Named as given anyway (a dose the vet gave before the app left her out).
    given = await record_duty(
        client, headers, batch_id, duty, animals, vaccine_deferral_given_ids=[female]
    )
    assert given.status_code == 201, given.text
    by_animal = {row["animal_id"]: row for row in given.json()}
    assert by_animal[female]["deferral_reasons"] == ["LIVE_VACCINE_POSSIBLE_PREGNANCY"]
    assert by_animal[male]["deferral_reasons"] == []
    assert await deferral_rows(duty.id) == {}


async def test_b_exact_set_a_given_id_outside_the_record_is_refused(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-B-EXACT-SET
    """
    headers, farm_id = await farm(client)
    outsider = await animal(client, headers, "OUTSIDER")
    batch_id, animals, duties = await batch_with_duties(client, headers, farm_id, count=1)
    duty = duties["quarantine_goat_pox_vaccine"]
    refused = await record_duty(
        client, headers, batch_id, duty, animals, vaccine_deferral_given_ids=[*animals, outsider]
    )
    assert refused.status_code == 422, refused.text


async def test_b_ppr_duty_judges_each_doe_by_her_ppr_history_and_gestation(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-B-PPR-DUTY
    """
    headers, farm_id = await farm(client)
    batch_id, animals, duties = await batch_with_duties(client, headers, farm_id, count=4)
    late, carded, male, unknown = animals
    arrived = farm_today() - timedelta(days=ARRIVED_DAYS_AGO)
    duty = duties["quarantine_ppr_vaccine"]
    day = farm_today()
    await set_animal(male, sex="M")
    await service(farm_id, late, day - timedelta(days=95))
    # The seller's card: an adult PPR dose before the purchase.
    await seed_dose(farm_id, carded, "PPR", arrived - timedelta(days=30))
    review = await linked_review(client, headers, batch_id, duty)
    deferred = {item["animal_id"]: item["reason"] for item in review["deferred"]}
    assert deferred == {late: "PPR_LATE_PREGNANCY", carded: "PPR_POSSIBLE_PREGNANCY"}
    # The batch list doses a possibly pregnant doe with no adult dose (Q14).
    assert review["target_animal_ids"] == sorted([male, unknown])
    recorded = await record_duty(client, headers, batch_id, duty, review["target_animal_ids"])
    assert recorded.status_code == 201, recorded.text
    assert {key[0] for key in await deferral_rows(duty.id)} == {late, carded}


# ---------------------------------------------------------------------------
# R-SINGLE-ANIMAL, R-GUARD-ORDER
# ---------------------------------------------------------------------------


async def test_r_single_animal_a_quiet_doe_is_refused_unless_named_as_given(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-R-SINGLE-ANIMAL
    """
    headers, farm_id = await farm(client)
    doe = await quiet_doe(client, headers, farm_id)
    refused = await one_animal(client, headers, doe)
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["reason"] == "VACCINE_DEFERRED"
    assert body["params"] == {
        "animal_ids": [str(doe)],
        "tags": ["QUIET-DOE"],
        "reasons": ["QUIET_PERIOD"],
        "give_from": [(farm_today() + timedelta(days=19)).isoformat()],
        "count": 1,
    }
    given = await one_animal(client, headers, doe, vaccine_deferral_given_ids=[doe])
    assert given.status_code == 201, given.text
    assert given.json()[0]["deferral_reasons"] == ["QUIET_PERIOD"]
    async with get_sessionmaker()() as db:
        stored = (
            await db.execute(
                select(HealthEvent.deferral_reasons).where(HealthEvent.animal_id == doe)
            )
        ).scalar_one()
    assert stored == ["QUIET_PERIOD"]


async def test_r_single_animal_the_given_ids_scope(client: httpx.AsyncClient) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-R-SINGLE-ANIMAL
    """
    headers, farm_id = await farm(client)
    doe = await quiet_doe(client, headers, farm_id)
    other = await animal(client, headers, "OTHER")
    # Another animal named as given: 422.
    assert (
        await one_animal(client, headers, doe, vaccine_deferral_given_ids=[other])
    ).status_code == 422
    # A drench takes no given ids.
    drench = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "DEWORMING",
            "product_name": "Fenbendazole",
            "date": farm_today().isoformat(),
            "vaccine_deferral_given_ids": [doe],
        },
        headers=headers,
    )
    assert drench.status_code == 422, drench.text
    # A seller's earlier dose is never checked; it takes no given ids.
    await set_animal(doe, purchase_date=farm_today() - timedelta(days=10))
    seller = {
        "given_before_purchase": True,
        "date": (farm_today() - timedelta(days=40)).isoformat(),
    }
    assert (await one_animal(client, headers, doe, **seller)).status_code == 201
    assert (
        await one_animal(client, headers, doe, vaccine_deferral_given_ids=[doe], **seller)
    ).status_code == 422


async def test_r_guard_order_the_deferral_refusal_comes_before_the_et_repeat(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-R-GUARD-ORDER
    """
    headers, farm_id = await farm(client)
    doe = await quiet_doe(client, headers, farm_id)
    await seed_dose(farm_id, doe, ET, farm_today() - timedelta(days=5))
    et = {"disease_target": ET, "schedule_template_name": ET}
    first = await one_animal(client, headers, doe, **et)
    assert first.status_code == 409 and first.json()["reason"] == "VACCINE_DEFERRED"
    second = await one_animal(client, headers, doe, vaccine_deferral_given_ids=[doe], **et)
    assert second.status_code == 409 and second.json()["reason"] == "ET_REPEAT", second.text
    async with get_sessionmaker()() as db:
        events = (
            await db.execute(select(HealthEvent.id).where(HealthEvent.animal_id == doe))
        ).all()
    assert len(events) == 1  # the seeded dose only: nothing written before a refusal


# ---------------------------------------------------------------------------
# R-UNLINKED-PEN, R-CHECK-ENDPOINT
# ---------------------------------------------------------------------------
async def test_r_unlinked_pen_review_leaves_out_the_quiet_doe_and_the_writer_refuses_her(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-R-UNLINKED-PEN
    """
    headers, farm_id = await farm(client)
    doe = await quiet_doe(client, headers, farm_id)
    open_doe = await animal(client, headers, "LATE-OPEN")
    ekd = farm_today() + timedelta(days=40)
    await service(farm_id, open_doe, ekd - timedelta(days=150), expected=ekd)
    for goat in (doe, open_doe):
        await set_bucket(goat, "PREGNANCY_LATE")
    vaccine = {"date": farm_today().isoformat(), "schedule_template_name": "FMD"}
    reviewed = await client.post(
        PREVIEW,
        json={"scope": "bucket", "bucket": "PREGNANCY_LATE", "vaccine": vaccine},
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    body = reviewed.json()
    assert body["target_animal_ids"] == [open_doe]
    assert [(item["animal_id"], item["reason"]) for item in body["deferred"]] == [
        (doe, "QUIET_PERIOD")
    ]
    write = {
        "scope": "bucket",
        "bucket": "PREGNANCY_LATE",
        "type": "VACCINE",
        "disease_target": "FMD",
        "schedule_template_name": "FMD",
        "date": farm_today().isoformat(),
    }
    both = await client.post(
        EVENTS, json={**write, "expected_animal_ids": sorted([doe, open_doe])}, headers=headers
    )
    assert both.status_code == 409 and both.json()["reason"] == "VACCINE_DEFERRED"
    named = await client.post(
        EVENTS,
        json={
            **write,
            "expected_animal_ids": sorted([doe, open_doe]),
            "vaccine_deferral_given_ids": [doe],
        },
        headers=headers,
    )
    assert named.status_code == 201, named.text
    reasons = {row["animal_id"]: row["deferral_reasons"] for row in named.json()}
    assert reasons == {doe: ["QUIET_PERIOD"], open_doe: []}
    # An old client's review (no vaccine field) leaves nobody out.
    old = await client.post(
        PREVIEW, json={"scope": "bucket", "bucket": "PREGNANCY_LATE"}, headers=headers
    )
    assert old.status_code == 200
    assert old.json()["target_animal_ids"] == sorted([doe, open_doe])
    assert old.json()["deferred"] == []


async def test_r_check_endpoint_answers_before_a_one_animal_record(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-R-CHECK-ENDPOINT
    """
    headers, farm_id = await farm(client)
    doe = await quiet_doe(client, headers, farm_id)
    open_goat = await animal(client, headers, "DOSABLE")
    breeding = await animal(client, headers, "BREEDING")
    await set_bucket(breeding, "BREEDING")
    base = {"type": "VACCINE", "schedule_template_name": "FMD"}
    quiet = await client.post(CHECK, json={**base, "animal_id": doe}, headers=headers)
    assert quiet.status_code == 200, quiet.text
    assert quiet.json()["applies"] is True
    assert [item["reason"] for item in quiet.json()["deferrals"]] == ["QUIET_PERIOD"]
    dosable = await client.post(CHECK, json={**base, "animal_id": open_goat}, headers=headers)
    assert dosable.json() == {"applies": True, "deferrals": []}
    # A typed brand naming no programme: an unnamed vaccine, judged as any
    # vaccine could be (a BREEDING female may be in kid).
    unnamed = await client.post(
        CHECK,
        json={"type": "VACCINE", "animal_id": breeding, "product_name": "Brand X"},
        headers=headers,
    )
    assert [item["reason"] for item in unnamed.json()["deferrals"]] == [
        "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    ]
    assert unnamed.json()["deferrals"][0]["programme"] is None
    drench = await client.post(CHECK, json={"type": "DEWORMING", "animal_id": doe}, headers=headers)
    assert drench.json() == {"applies": False, "deferrals": []}
    future = await client.post(
        CHECK,
        json={**base, "animal_id": doe, "date": (farm_today() + timedelta(days=3)).isoformat()},
        headers=headers,
    )
    assert future.json() == {"applies": False, "deferrals": []}
    unknown = await client.post(CHECK, json={**base, "animal_id": 99_999}, headers=headers)
    other_headers, _other_farm = await farm_other(client)
    foreign = await client.post(CHECK, json={**base, "animal_id": doe}, headers=other_headers)
    assert unknown.status_code == foreign.status_code == 200
    assert unknown.content == foreign.content


# ---------------------------------------------------------------------------
# S-WRITER-STALE, R-DOSED-ON: a herd round's stored rows and the dose day
# ---------------------------------------------------------------------------
FMD_TITLE = "FMD vaccination round (March {year}) — listed animals only"


async def test_s_writer_stale_a_stored_row_stops_a_dose_day_on_or_after_it(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-WRITER-STALE
    """
    headers, farm_id = await farm(client)
    day0 = farm_today() - timedelta(days=4)
    early = await animal(client, headers, "DOSED-EARLY")
    late = await animal(client, headers, "DOSED-LATE")
    # Still asked, so the round stays open.
    await animal(client, headers, "STILL-ASKED")
    # Both quiet from day0 + 2 (EKD - 13): the refresh writes their rows then.
    ekd = day0 + timedelta(days=15)
    for doe in (early, late):
        await service(farm_id, doe, ekd - timedelta(days=150), expected=ekd)
    task_id = await herd_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title=FMD_TITLE,
        snapshot_day=day0,
        title_args={"year": day0.year, "month": "March", "due_date": day0.isoformat()},
    )
    assert await deferral_rows(task_id) == {}
    async with get_sessionmaker()() as db:
        inserted, _completed = await refresh_round_deferrals(db, farm_id, day0 + timedelta(days=2))
        await db.commit()
    assert inserted == 2
    rows = await deferral_rows(task_id)
    assert rows[(early, "FMD")].deferred_on == day0 + timedelta(days=2)
    pen = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "type": "VACCINE",
        "disease_target": "FMD",
        "schedule_template_name": "FMD",
        "task_id": task_id,
    }
    # A dose day before the row's day (entered late): the row does not stop it.
    before = await client.post(
        EVENTS,
        json={
            **pen,
            "expected_animal_ids": [early],
            "date": (day0 + timedelta(days=1)).isoformat(),
        },
        headers=headers,
    )
    assert before.status_code == 201, before.text
    assert before.json()[0]["deferral_reasons"] == []
    # On or after it: refused, then saved when named as given.
    refused = await client.post(
        EVENTS,
        json={**pen, "expected_animal_ids": [late], "date": farm_today().isoformat()},
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json().get("params", {}).get("animal_ids") == [str(late)], refused.text
    given = await client.post(
        EVENTS,
        json={
            **pen,
            "expected_animal_ids": [late],
            "date": farm_today().isoformat(),
            "vaccine_deferral_given_ids": [late],
        },
        headers=headers,
    )
    assert given.status_code == 201, given.text
    assert given.json()[0]["deferral_reasons"] == ["QUIET_PERIOD"]
    assert {(early, "FMD"), (late, "FMD")} <= await coverage_of(task_id)


async def test_r_dosed_on_moves_the_day_a_review_is_judged(client: httpx.AsyncClient) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-R-DOSED-ON
    """
    headers, farm_id = await farm(client)
    day0 = farm_today() - timedelta(days=6)
    doe = await animal(client, headers, "DOSED-LATER")
    await animal(client, headers, "HERD")
    # Quiet from day0 + 3.
    ekd = day0 + timedelta(days=16)
    await service(farm_id, doe, ekd - timedelta(days=150), expected=ekd)
    task_id = await herd_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title=FMD_TITLE,
        snapshot_day=day0,
        title_args={"year": day0.year, "month": "March", "due_date": day0.isoformat()},
    )
    target = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "task_id": task_id,
        "round_component": "FMD",
        "event_date": day0.isoformat(),
    }
    on_date = await client.post(PREVIEW, json=target, headers=headers)
    assert on_date.status_code == 200, on_date.text
    assert doe in on_date.json()["target_animal_ids"]
    later = await client.post(
        PREVIEW,
        json={**target, "dosed_on": (day0 + timedelta(days=4)).isoformat()},
        headers=headers,
    )
    assert later.status_code == 200, later.text
    assert doe not in later.json()["target_animal_ids"]
    assert [(item["animal_id"], item["reason"]) for item in later.json()["deferred"]] == [
        (doe, "QUIET_PERIOD")
    ]


async def coverage_of(task_id: int) -> set[tuple[int, str]]:
    async with get_sessionmaker()() as db:
        return {
            (row.animal_id, row.component)
            for row in (
                await db.execute(
                    select(HealthRoundCoverage).where(HealthRoundCoverage.task_id == task_id)
                )
            ).scalars()
        }


async def test_s_round_closes_a_dose_named_as_given_covers_a_deferred_unit_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-ROUND-CLOSES
    """
    headers, farm_id = await farm(client)
    day0 = farm_today() - timedelta(days=2)
    doe = await quiet_doe(client, headers, farm_id)
    herd_goat = await animal(client, headers, "HERD-GOAT")
    task_id = await herd_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title=FMD_TITLE,
        snapshot_day=day0,
        title_args={"year": day0.year, "month": "March", "due_date": day0.isoformat()},
    )
    assert (doe, "FMD") in await deferral_rows(task_id)
    reviewed = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": "FMD",
        },
        headers=headers,
    )
    assert reviewed.json()["target_animal_ids"] == [herd_goat]
    assert [item["stored"] for item in reviewed.json()["deferred"]] == [True]
    # The camp team dosed her: a one-animal record naming her as given.
    camp = await one_animal(client, headers, doe, vaccine_deferral_given_ids=[doe])
    assert camp.status_code == 201, camp.text
    assert (doe, "FMD") in await coverage_of(task_id)
    recorded = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": [herd_goat],
            "type": "VACCINE",
            "disease_target": "FMD",
            "schedule_template_name": "FMD",
            "task_id": task_id,
            "date": farm_today().isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    assert (await task_of(task_id)).status == "DONE"


async def test_the_bulk_review_pages_past_goats_deferred_live(
    client: httpx.AsyncClient,
) -> None:
    """S-PEN-REVIEW-EMPTY: a pen whose remaining goats are all deferred
    answers an empty set with who was left out (not 400).

    matrix: HRDS-S-PEN-REVIEW-PAGING
    """
    headers, farm_id = await farm(client)
    doe = await quiet_doe(client, headers, farm_id)
    await set_bucket(doe, "PREGNANCY_LATE")
    reviewed = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "PREGNANCY_LATE",
            "vaccine": {"date": farm_today().isoformat(), "schedule_template_name": "FMD"},
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["target_animal_ids"] == []
    assert [item["animal_id"] for item in reviewed.json()["deferred"]] == [doe]


async def test_a_released_quarantine_doe_bought_in_kid_is_possibly_pregnant(
    client: httpx.AsyncClient,
) -> None:
    """R2 (c): bought at 6 months or older, she may be in kid for 213 days
    after her purchase unless scanned open from quarantine day 30.

    matrix: HRDS-S-RELEASE-JOIN
    """
    headers, farm_id = await farm(client)
    batch_id, animals, _duties = await batch_with_duties(client, headers, farm_id, count=1)
    (doe,) = animals
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == doe).values(current_bucket="FOUNDATION"))
        await db.commit()
    checked = await client.post(
        CHECK,
        json={"type": "VACCINE", "animal_id": doe, "schedule_template_name": "Goat Pox"},
        headers=headers,
    )
    assert [item["reason"] for item in checked.json()["deferrals"]] == [
        "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    ]
    assert checked.json()["deferrals"][0]["detail"]["clause"] == "purchase"
    assert batch_id > 0
