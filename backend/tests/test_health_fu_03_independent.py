"""health-fu-03, independent tests: pregnant arrivals on quarantine duties.

Written by the cluster's independent tester, to break what the
implementer's own tests (test_health_fu_03_pregnant_arrivals.py) leave
alone:

* the day-45 benzimidazole boundary on the dose day, mixed batches, and
  pregnancies that are no longer open (a recorded loss);
* the live-vaccine mark late in pregnancy, and no other mark on that list;
* the exact 14-day edges of the PRE_KIDDING_ET mark and of the pre-kidding
  duty's ``batch_et_due`` clause (gestation day 76/77 and 121/122 on
  arrival), and the ``recent_et_dose`` clause after the batch dose was given;
* the ET-repeat guard's window edges on both sides, what does and does not
  count as an ET dose, a refused duty-linked record writing nothing, and the
  bounded refusal through the route;
* a herd deworming round: the day-45 edge, and the mark dropping once the
  doe is dosed;
* rider 9 with the day-4 deworming duty: a round dose after a backdated
  record keeps the animal, one before it still leaves it out;
* tenancy of the new readers.

Every date is an offset from the farm's today or from the purchase date, so
each gestation and quarantine day below is exact whatever day the suite runs.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import Animal, Farm, HealthEvent, Role, Task
from app.services.breeding import open_pregnancy_days, record_unrecorded_service_pregnancy
from app.services.health import et_dose_dates
from app.services.health_rounds import ensure_round_snapshot, pregnancy_notes
from app.utils import today

from .conftest import owner_with_farm
from .quarantine_v2_helpers import drench_all
from .test_breeding_unrecorded_service import batch_tasks, buy_batch, by_key, recorded
from .test_health_extended import make_animal
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
ET = "Enterotoxaemia (ET)"
PRE_KIDDING_ET = "ET + TT pre-kidding"
TETANUS = "Tetanus (TT)"
DEWORMING = "Deworming"
ET_REPEAT_TAIL = (
    ". Record it again with et_repeat_acknowledged only if the vet ordered another dose"
)


def iso(day: date) -> str:
    return day.isoformat()


def farm_of(headers: Headers) -> int:
    return int(headers["X-Farm-Id"])


async def protocol_duty(headers: Headers, batch_id: int, key: str) -> Task:
    (task,) = by_key(await batch_tasks(farm_of(headers), batch_id), key)
    return task


async def pregnant_on_arrival(doe_id: int, *, gestation_day: int, recorded_on: date) -> int:
    """Record ``doe_id`` pregnant on ``recorded_on`` at ``gestation_day``
    (breeding-01's service, as the route calls it); the breeding record id."""
    async with get_sessionmaker()() as db:
        doe = await db.get(Animal, doe_id)
        assert doe is not None
        farm = await db.get(Farm, doe.farm_id)
        assert farm is not None
        br = await record_unrecorded_service_pregnancy(
            db,
            farm,
            doe,
            None,
            estimated_service_date=recorded_on - timedelta(days=gestation_day),
            confirmed_on=recorded_on,
            recorded_on=recorded_on,
            kid_count=None,
            external_sire_note=None,
            external_sire_breed=None,
            has_open_breeding=False,
        )
        await db.commit()
        return br.id


async def pre_kidding(farm_id: int, doe_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.farm_id == farm_id,
                        Task.animal_id == doe_id,
                        Task.title_key.in_(("pre_kidding_vaccine", "pre_kidding_vaccine_booster")),
                    )
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def task_row(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def event_count(animal_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .where(HealthEvent.animal_id == animal_id)
                )
            ).scalar_one()
        )


async def batch_review(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, task: Task, **extra: object
) -> JsonObject:
    resp = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": task.id, **extra},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def marks(body: JsonObject) -> list[tuple[int, str, int, str | None]]:
    return [
        (json_int(n["animal_id"]), n["kind"], json_int(n["gestation_day"]), n.get("due_date"))
        for n in json_objects(body.get("pregnancy_notes", []))
    ]


async def record_batch_duty(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    task: Task,
    expected: list[int],
    on: date,
    **extra: object,
) -> httpx.Response:
    return await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": expected,
            "type": task.category,
            "product_name": "Protocol dose",
            "task_id": task.id,
            "date": iso(on),
            **extra,
        },
        headers=headers,
    )


async def vaccine(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    *,
    template: str | None = ET,
    event_type: str = "VACCINE",
    **extra: object,
) -> httpx.Response:
    body: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": event_type,
        "date": iso(on),
        **extra,
    }
    if template is not None:
        body["schedule_template_name"] = template
        body["disease_target"] = "ET + TT" if template == PRE_KIDDING_ET else template
    return await client.post(EVENTS, json=body, headers=headers)


async def herd_round(farm_id: int, title: str, category: str, due: date) -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=due,
            status="PENDING",
            category=category,
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task)
        await db.commit()
        return task.id


async def record_round_set(
    client: httpx.AsyncClient,
    headers: Headers,
    round_id: int,
    *,
    bucket: str,
    component: str,
    event_type: str,
    ids: list[int],
    on: date,
) -> httpx.Response:
    """Record one reviewed set of a herd round's pen (any subset of its
    uncovered targets), as the health form does."""
    reviewed = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": round_id,
            "round_component": component,
            "allow_partial": True,
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert set(ids) <= set(reviewed.json()["target_animal_ids"])
    return await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": ids,
            "type": event_type,
            "disease_target": component,
            "schedule_template_name": component,
            "task_id": round_id,
            "date": iso(on),
        },
        headers=headers,
    )


async def round_rows(
    client: httpx.AsyncClient, headers: Headers, round_id: int
) -> dict[int, JsonObject]:
    read = await client.get(f"/api/health/rounds/{round_id}", headers=headers)
    assert read.status_code == 200, read.text
    return {json_int(row["animal_id"]): row for row in json_objects(read.json()["targets"])}


# ---------------------------------------------------------------------------
# D2: the day-4 deworming, the live vaccines
# ---------------------------------------------------------------------------
async def test_the_deworm_review_marks_only_does_below_day_45_on_the_dose_day(
    client: httpx.AsyncClient,
) -> None:
    """Five does on the day-4 duty (bought three days ago): gestation 30, 44,
    45 and 103 today, and one not pregnant. Only the first two are marked,
    in listed order, with today's gestation day; nobody is left out, and the
    deworming list carries no ET or live-vaccine mark."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=3)
    batch_id, (g30, g44, g45, g103, open_doe) = await buy_batch(client, owner, bought, count=5)
    for doe, gestation in ((g30, 27), (g44, 41), (g45, 42), (g103, 100)):
        await pregnant_on_arrival(doe, gestation_day=gestation, recorded_on=bought)
    deworm = await protocol_duty(owner, batch_id, "quarantine_deworm")
    assert deworm.due_date == today()

    body = await batch_review(client, owner, batch_id, deworm)
    assert body["target_animal_ids"] == [g30, g44, g45, g103, open_doe]
    assert marks(body) == [
        (g30, "NO_BENZIMIDAZOLE", 30, None),
        (g44, "NO_BENZIMIDAZOLE", 44, None),
    ]
    assert body["recent_et_doses"] == []
    # The record still goes to every listed animal: the vet decides.
    given = await record_batch_duty(
        client, owner, batch_id, deworm, [g30, g44, g45, g103, open_doe], today()
    )
    assert given.status_code == 201, given.text


async def test_a_lost_pregnancy_is_no_longer_marked(client: httpx.AsyncClient) -> None:
    """A doe recorded at gestation 30 on arrival whose pregnancy was then
    recorded lost: the day-4 review no longer marks her; her batch mate,
    still pregnant, is marked."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=3)
    batch_id, (lost, kept) = await buy_batch(client, owner, bought, count=2)
    lost_br = await pregnant_on_arrival(lost, gestation_day=30, recorded_on=bought)
    await pregnant_on_arrival(kept, gestation_day=30, recorded_on=bought)
    aborted = await client.post(
        f"/api/breeding/{lost_br}/abort",
        json={"loss_date": iso(today()), "cause": "UNKNOWN"},
        headers=owner,
    )
    assert aborted.status_code == 200, aborted.text
    body = await batch_review(
        client, owner, batch_id, await protocol_duty(owner, batch_id, "quarantine_deworm")
    )
    assert lost in body["target_animal_ids"]
    assert marks(body) == [(kept, "NO_BENZIMIDAZOLE", 33, None)]


async def test_the_live_vaccine_mark_reads_late_gestation_and_nothing_else(
    client: httpx.AsyncClient,
) -> None:
    """A doe bought at gestation 129 is at day 139 on the day-11 PPR. The PPR
    list marks her LIVE_VACCINE only: no benzimidazole mark, and no
    pre-kidding mark although her first pre-kidding dose is overdue.
    Re-baselined by quarantine-v2 round A, repair 1 (S1, S2): PPR on day 11,
    after the day-4 drench."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=129, recorded_on=bought)
    await drench_all(client, owner, batch_id, bought + timedelta(days=3))
    first, *_rest = await pre_kidding(farm_of(owner), doe)
    assert first.status == "PENDING" and first.due_date == bought
    ppr = await protocol_duty(owner, batch_id, "quarantine_ppr_vaccine")
    assert ppr.due_date == today()
    body = await batch_review(client, owner, batch_id, ppr)
    # herd-round-deferrals-and-spacing re-baseline: at day 139 she is due to
    # kid within 2 weeks, so the one deferral rule leaves her out of every
    # vaccine (QUIET_PERIOD, before PPR_LATE_PREGNANCY in its order): the
    # review lists her under its left-out goats, and the LIVE_VACCINE mark the
    # rule replaced is gone; still no benzimidazole and no pre-kidding mark.
    assert body["target_animal_ids"] == [mate]
    assert [(d["animal_id"], d["reason"]) for d in body["deferred"]] == [(doe, "QUIET_PERIOD")]
    assert marks(body) == []
    assert body["recent_et_doses"] == []


# ---------------------------------------------------------------------------
# D1: the day-20 ET + Tetanus and the pre-kidding ET + TT
# ---------------------------------------------------------------------------
async def test_the_overlap_mark_and_clause_end_exactly_at_14_days(
    client: httpx.AsyncClient,
) -> None:
    """Bought 3 days ago (the ET + TT dose 1 is due today). At gestation 93 on
    arrival her first pre-kidding dose is due in 14 days: the review marks
    her and the duty names the batch dose. At 92 it is due in 15 days:
    nothing. The bought-at-138 doe's only dose falls before the batch dose
    (her booster is dropped): nothing either; and at 137 her only dose (her
    booster is dropped too) is three days before it, but day 4 is in her
    quiet period (from EKD-13), so the step will not dose her and no clause
    names it (INV8). Re-baselined by quarantine-v2
    round A, repair 1 (S1): the day-4 ET + TT dose 1 takes the old day-20
    dose's place, 16 days earlier, so the arrival and her gestation day on it
    move 16 days on and every date relative to today is unchanged."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=3)
    batch_id, (g77, g76, g121, g122) = await buy_batch(client, owner, bought, count=4)
    for doe, gestation in ((g77, 93), (g76, 92), (g121, 137), (g122, 138)):
        await pregnant_on_arrival(doe, gestation_day=gestation, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    assert et_duty.due_date == today()

    first_77, booster_77 = await pre_kidding(farm_id, g77)
    assert first_77.due_date == today() + timedelta(days=14)
    assert first_77.title_args.get("batch_et_due") == iso(et_duty.due_date)
    assert "batch_et_due" not in booster_77.title_args
    for task in await pre_kidding(farm_id, g76):
        assert set(task.title_args) == {"tag", "due_date"}, task.title_args
    clauses_121 = [task.title_args.get("batch_et_due") for task in await pre_kidding(farm_id, g121)]
    assert clauses_121 == [None]
    only_122 = await pre_kidding(farm_id, g122)
    assert len(only_122) == 1
    assert set(only_122[0].title_args) == {"tag", "due_date"}

    body = await batch_review(client, owner, batch_id, et_duty)
    # herd-round-deferrals-and-spacing re-baseline: g121 and g122 are at
    # gestation 140 and 141, due to kid within 2 weeks: the one deferral rule
    # leaves them out of every vaccine (QUIET_PERIOD), so the review lists them
    # under its left-out goats, still with their pre-kidding marks.
    assert body["target_animal_ids"] == [g77, g76]
    # (Each is left out of both of the duty's vaccines, ET and tetanus.)
    assert sorted({(d["animal_id"], d["reason"]) for d in body["deferred"]}) == [
        (g121, "QUIET_PERIOD"),
        (g122, "QUIET_PERIOD"),
    ]
    pre_kidding_marks = [m for m in marks(body) if m[1] == "PRE_KIDDING_ET"]
    # g121's first dose (on arrival) is still pending and overdue, and her
    # booster is due four days ago: both marked; g122's lone dose too.
    assert (g77, "PRE_KIDDING_ET", 96, iso(today() + timedelta(days=14))) in pre_kidding_marks
    assert all(m[0] != g76 for m in pre_kidding_marks), pre_kidding_marks


async def test_a_batch_dose_already_given_is_named_on_a_later_pre_kidding_duty(
    client: httpx.AsyncClient,
) -> None:
    """Bought 5 days ago; the batch's ET + TT dose 1 was given two days ago
    (re-baselined, S1: the day-4 dose in the old day-20 dose's place).
    Recorded pregnant today at gestation 100, her first pre-kidding dose is
    due in 10 days, 12 days after the batch dose: the duty says 'had ET on
    <date>: ask the vet first', not 'batch ET due'. Her booster (in 25 days)
    carries nothing. A second ET dose for her today is refused."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=5)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    given_on = bought + timedelta(days=3)
    assert given_on == et_duty.due_date
    given = await record_batch_duty(client, owner, batch_id, et_duty, [doe, mate], given_on)
    assert given.status_code == 201, given.text

    await recorded(client, owner, doe, today() - timedelta(days=100), today())
    first, booster = await pre_kidding(farm_id, doe)
    assert first.due_date == today() + timedelta(days=10)
    assert first.title_args.get("recent_et_dose") == iso(given_on)
    assert "batch_et_due" not in first.title_args
    assert booster.due_date == today() + timedelta(days=25)
    # quarantine-v2 (round A): her dose 1 makes the batch's day-25 ET + TT
    # booster hers too, six days before her own booster: give one dose.
    et_booster = await protocol_duty(owner, batch_id, "quarantine_et_booster")
    assert booster.title_args == {
        "tag": booster.title_args["tag"],
        "due_date": iso(booster.due_date),
        "batch_et_due": iso(et_booster.due_date),
    }

    again = await vaccine(client, owner, doe, today(), template=PRE_KIDDING_ET)
    assert again.status_code == 409, again.text
    assert again.json()["reason"] == "ET_REPEAT"
    assert again.json()["params"] == {
        "tags": [(await task_row(first.id)).title_args["tag"]],
        "dates": [iso(given_on)],
        "more": 0,
    }


async def test_a_refused_pre_kidding_record_writes_nothing_and_leaves_the_duty_open(
    client: httpx.AsyncClient,
) -> None:
    """A doe on the farm had ET five days ago and is recorded pregnant today
    at gestation 120: her first pre-kidding duty is due today. Recording it
    through the duty is refused (nothing written, the duty stays PENDING);
    with the vet's tick it is saved and the duty is DONE."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="PK-REFUSE"))["id"])
    five_days_ago = today() - timedelta(days=5)
    assert (await vaccine(client, owner, doe, five_days_ago)).status_code == 201
    await recorded(client, owner, doe, today() - timedelta(days=120), today())
    first, _booster = await pre_kidding(farm_id, doe)
    assert first.due_date == today()
    assert first.title_args.get("recent_et_dose") == iso(five_days_ago)
    before = await event_count(doe)

    body: dict[str, Any] = {
        "scope": "animal",
        "animal_id": doe,
        "type": "VACCINE",
        "task_id": first.id,
        "product_name": "Raksha ET+TT",
        "date": iso(today()),
    }
    refused = await client.post(EVENTS, json=body, headers=owner)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == (
        "Already had an ET dose within 14 days of this date: "
        f"PK-REFUSE on {iso(five_days_ago)}{ET_REPEAT_TAIL}"
    )
    assert await event_count(doe) == before
    assert (await task_row(first.id)).status == "PENDING"

    saved = await client.post(EVENTS, json={**body, "et_repeat_acknowledged": True}, headers=owner)
    assert saved.status_code == 201, saved.text
    assert await event_count(doe) == before + 1
    assert (await task_row(first.id)).status == "DONE"


# ---------------------------------------------------------------------------
# The ET-repeat guard
# ---------------------------------------------------------------------------
async def test_the_guard_window_is_14_days_on_either_side(client: httpx.AsyncClient) -> None:
    """14 days apart is a repeat, 15 days a course, before and after the
    existing dose alike."""
    owner = await owner_with_farm(client)
    cases = (("W-B14", -14, 409), ("W-B15", -15, 201), ("W-A14", 14, 409), ("W-A15", 15, 201))
    for tag, offset, expected in cases:
        animal = json_int((await make_animal(client, owner, tag=tag))["id"])
        # The existing dose sits ``offset`` days from the new record's date;
        # both lie on or before today.
        existing = today() if offset > 0 else today() + timedelta(days=offset)
        new = existing - timedelta(days=offset)
        assert (await vaccine(client, owner, animal, existing)).status_code == 201, tag
        second = await vaccine(client, owner, animal, new, template=PRE_KIDDING_ET)
        assert second.status_code == expected, (tag, second.text)


async def test_only_et_vaccines_trigger_and_count(client: httpx.AsyncClient) -> None:
    """A tetanus-only vaccine, a deworming, or an HS vaccine after an ET dose
    is not an ET repeat; a TREATMENT whose product names ET is not an ET dose;
    another animal's ET dose does not count for this one."""
    owner = await owner_with_farm(client)
    dosed = json_int((await make_animal(client, owner, tag="ONLY-ET"))["id"])
    neighbour = json_int((await make_animal(client, owner, tag="NEIGHBOUR"))["id"])
    treated = json_int((await make_animal(client, owner, tag="TREATED"))["id"])
    two_days_ago = today() - timedelta(days=2)
    assert (await vaccine(client, owner, dosed, two_days_ago)).status_code == 201

    tt = await vaccine(client, owner, dosed, today(), template=TETANUS)
    assert tt.status_code == 201, tt.text
    worm = await vaccine(client, owner, dosed, today(), template=DEWORMING, event_type="DEWORMING")
    assert worm.status_code == 201, worm.text
    hs = await vaccine(client, owner, dosed, today(), template="Haemorrhagic Septicaemia (HS)")
    assert hs.status_code == 201, hs.text

    neighbour_et = await vaccine(client, owner, neighbour, today())
    assert neighbour_et.status_code == 201, neighbour_et.text

    treatment = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": treated,
            "type": "TREATMENT",
            "product_name": "Raksha ET",
            "disease_target": "Enterotoxaemia",
            "date": iso(two_days_ago),
        },
        headers=owner,
    )
    assert treatment.status_code == 201, treatment.text
    treated_et = await vaccine(client, owner, treated, today())
    assert treated_et.status_code == 201, treated_et.text


async def test_a_pen_refusal_lists_ten_tags_in_animal_order_and_counts_the_rest(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    three_days_ago = today() - timedelta(days=3)
    ids: list[int] = []
    for n in range(1, 13):
        animal = json_int(
            (await make_animal(client, owner, tag=f"P{n:02d}", bucket="FOUNDATION"))["id"]
        )
        ids.append(animal)
        assert (await vaccine(client, owner, animal, three_days_ago)).status_code == 201
    clean = json_int((await make_animal(client, owner, tag="P99", bucket="FOUNDATION"))["id"])
    reviewed = await client.post(
        PREVIEW, json={"scope": "bucket", "bucket": "FOUNDATION"}, headers=owner
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["target_animal_ids"] == [*ids, clean]
    payload: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": [*ids, clean],
        "type": "VACCINE",
        "schedule_template_name": ET,
        "disease_target": ET,
        "date": iso(today()),
    }
    refused = await client.post(EVENTS, json=payload, headers=owner)
    assert refused.status_code == 409, refused.text
    listed = [f"P{n:02d}" for n in range(1, 11)]
    assert refused.json()["params"] == {
        "tags": listed,
        "dates": [iso(three_days_ago)] * 10,
        "more": 2,
    }
    animals = ", ".join(f"{tag} on {iso(three_days_ago)}" for tag in listed)
    assert refused.json()["detail"] == (
        f"Already had an ET dose within 14 days of this date: {animals} and 2 more{ET_REPEAT_TAIL}"
    )
    # Nothing was written for anyone, the clean animal included.
    assert await event_count(clean) == 0
    saved = await client.post(
        EVENTS, json={**payload, "et_repeat_acknowledged": True}, headers=owner
    )
    assert saved.status_code == 201, saved.text
    assert len(saved.json()) == 13


# ---------------------------------------------------------------------------
# A herd deworming round
# ---------------------------------------------------------------------------
async def test_a_herd_deworming_round_marks_day_44_not_45_and_drops_the_mark_once_dosed(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    d44 = json_int((await make_animal(client, owner, tag="R-44"))["id"])
    d45 = json_int((await make_animal(client, owner, tag="R-45"))["id"])
    await recorded(client, owner, d44, today() - timedelta(days=44), today())
    await recorded(client, owner, d45, today() - timedelta(days=45), today())
    # Another pen keeps the round open after the pregnant pen is dosed.
    await make_animal(client, owner, tag="R-OPEN")
    round_id = await herd_round(farm_id, "Deworming round (test)", "DEWORMING", today())

    rows = await round_rows(client, owner, round_id)
    assert [(n["kind"], n["gestation_day"]) for n in rows[d44]["pregnancy_notes"]] == [
        ("NO_BENZIMIDAZOLE", 44)
    ]
    assert rows[d45]["pregnancy_notes"] == []

    async with get_sessionmaker()() as db:
        pen = (await db.get(Animal, d44)).current_bucket  # type: ignore[union-attr]
    assert pen is not None
    dosed = await record_round_set(
        client,
        owner,
        round_id,
        bucket=pen,
        component=DEWORMING,
        event_type="DEWORMING",
        ids=[d44],
        on=today(),
    )
    assert dosed.status_code == 201, dosed.text
    assert (await task_row(round_id)).status == "PENDING"
    rows = await round_rows(client, owner, round_id)
    assert rows[d44]["pregnancy_notes"] == []


# ---------------------------------------------------------------------------
# Rider 9 on the day-4 deworming duty
# ---------------------------------------------------------------------------
async def test_the_deworm_duty_reads_round_doses_up_to_the_records_date(
    client: httpx.AsyncClient,
) -> None:
    """Bought six days ago (the deworming duty was due three days ago). The
    vet put two animals on an open herd deworming round: the first was dosed
    there the day before the duty, the second two days after it.
    Re-baselined by quarantine-v2 round A, repair 1 (S7, Q18 (1)): the
    quarantine drench keeps every goat listed and marks an earlier drench.
    Recorded with the duty's own date it marks only the first; reviewed for
    today, both; the writer reads the same list on the record's date."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=6)
    batch_id, (before, after, plain) = await buy_batch(client, owner, bought, count=3)
    await make_animal(client, owner, tag="HERD-1")
    round_id = await herd_round(farm_id, "Deworming round (test)", "DEWORMING", bought)
    added = await client.post(
        f"/api/health/rounds/{round_id}/targets",
        json={
            "animal_ids": [before, after],
            "reason": "Vet ordered it: heavy worm load at the market",
            "quarantine_acknowledged": True,
        },
        headers=owner,
    )
    assert added.status_code == 200, added.text
    deworm = await protocol_duty(owner, batch_id, "quarantine_deworm")
    duty_day = deworm.due_date
    assert duty_day == bought + timedelta(days=3)
    for animal, on in (
        (before, duty_day - timedelta(days=1)),
        (after, duty_day + timedelta(days=2)),
    ):
        given = await record_round_set(
            client,
            owner,
            round_id,
            bucket="QUARANTINE",
            component=DEWORMING,
            event_type="DEWORMING",
            ids=[animal],
            on=on,
        )
        assert given.status_code == 201, given.text

    for_today = await batch_review(client, owner, batch_id, deworm)
    assert for_today["target_animal_ids"] == [before, after, plain]
    assert [
        (json_int(d["animal_id"]), d["left_out"]) for d in json_objects(for_today["already_dosed"])
    ] == [(before, False), (after, False)]
    dated = await batch_review(client, owner, batch_id, deworm, event_date=iso(duty_day))
    assert dated["target_animal_ids"] == [before, after, plain]
    assert [
        (json_int(d["animal_id"]), d["left_out"]) for d in json_objects(dated["already_dosed"])
    ] == [(before, False)]
    # The writer reads the same list: leaving the marked goats out is stale.
    stale = await record_batch_duty(client, owner, batch_id, deworm, [after, plain], duty_day)
    assert stale.status_code == 409, stale.text
    saved = await record_batch_duty(
        client, owner, batch_id, deworm, [before, after, plain], duty_day
    )
    assert saved.status_code == 201, saved.text
    assert sorted(json_int(row["animal_id"]) for row in json_objects(saved.json())) == [
        before,
        after,
        plain,
    ]


async def test_a_review_date_past_tomorrow_is_refused_and_tomorrow_reads_today(
    client: httpx.AsyncClient,
) -> None:
    """The schema keeps one day of headroom past the UTC date (east-of-UTC
    farms): a review dated tomorrow is read as the farm's today (the marks
    on today's gestation day), and one dated later is refused."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=3)
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    await pregnant_on_arrival(doe, gestation_day=41, recorded_on=bought)
    deworm = await protocol_duty(owner, batch_id, "quarantine_deworm")

    async def dated(offset: int) -> httpx.Response:
        return await client.post(
            PREVIEW,
            json={
                "scope": "batch",
                "purchase_batch_id": batch_id,
                "task_id": deworm.id,
                "event_date": iso(today() + timedelta(days=offset)),
            },
            headers=owner,
        )

    assert (await dated(2)).status_code == 422
    tomorrow = await dated(1)
    assert tomorrow.status_code == 200, tomorrow.text
    # Gestation 44 today: tomorrow would be 45 and unmarked.
    assert marks(json_object(tomorrow.json())) == [(doe, "NO_BENZIMIDAZOLE", 44, None)]


# ---------------------------------------------------------------------------
# Tenancy
# ---------------------------------------------------------------------------
async def test_the_new_readers_never_cross_farms(client: httpx.AsyncClient) -> None:
    """Another farm's id reads nothing of this farm's pregnant doe: no
    gestation day, no ET dose, no mark."""
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Beta Farm")
    # Re-baselined (S1): bought 3 days ago at gestation 106, at 109 today.
    bought = today() - timedelta(days=3)
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    await pregnant_on_arrival(doe, gestation_day=106, recorded_on=bought)
    assert (await vaccine(client, owner, doe, today())).status_code == 201
    async with get_sessionmaker()() as db:
        assert await open_pregnancy_days(db, farm_of(owner), [doe], today()) == {doe: 109}
        assert await open_pregnancy_days(db, farm_of(other), [doe], today()) == {}
        window = (today() - timedelta(days=14), today())
        mine = await et_dose_dates(
            db, farm_id=farm_of(owner), animal_ids=[doe], start=window[0], end=window[1]
        )
        assert mine == {doe: [today()]}
        theirs = await et_dose_dates(
            db, farm_id=farm_of(other), animal_ids=[doe], start=window[0], end=window[1]
        )
        assert theirs == {}
        assert (
            await pregnancy_notes(
                db,
                farm_id=farm_of(other),
                animals=[(doe, "X")],
                kinds=frozenset({"NO_BENZIMIDAZOLE", "LIVE_VACCINE", "PRE_KIDDING_ET"}),
                on=today(),
            )
            == []
        )
    # Through the route: the other farm cannot review this batch's duty.
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    foreign = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": et_duty.id},
        headers=other,
    )
    assert foreign.status_code in (400, 404, 409), foreign.text
    assert "pregnancy_notes" not in foreign.text


# ---------------------------------------------------------------------------
# Round 2: the planned pre-kidding course after a dose given late
# ---------------------------------------------------------------------------
async def record_duty_dose(
    client: httpx.AsyncClient, headers: Headers, task: Task, on: date
) -> httpx.Response:
    """Record ``task`` (a pre-kidding ET + TT duty) for its doe on ``on``, as
    the duty's Record button does: linked, no ET-repeat tick."""
    return await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": task.animal_id,
            "type": "VACCINE",
            "task_id": task.id,
            "product_name": "Raksha ET+TT",
            "date": iso(on),
        },
        headers=headers,
    )


@pytest.mark.parametrize("days_late", [0, 1, 3])
async def test_the_planned_pre_kidding_booster_is_saved_after_a_late_first_dose(
    client: httpx.AsyncClient, days_late: int
) -> None:
    """A doe on the farm recorded pregnant 30 days ago at gestation 96 (she
    kids in 24 days): her first pre-kidding ET + TT was due 16 days ago and
    the booster the app scheduled 15 days later, yesterday. The crew gives the
    first dose ``days_late`` days late, then the booster on its own day.

    The spec's premise for the 14-day ET-repeat guard is that "normal flows
    never hit it: ... the pre-kidding booster [comes] 15 days after". The
    booster duty's date does not move when the first dose is late, so a
    first dose one day late puts the planned booster 14 days after it. The
    booster is the course the app itself scheduled, not "another ET dose":
    recording it must not need the vet's "another dose" tick (before
    health-fu-03 it was saved)."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag=f"PK-LATE-{days_late}"))["id"])
    await pregnant_on_arrival(doe, gestation_day=96, recorded_on=today() - timedelta(days=30))
    first, booster = await pre_kidding(farm_id, doe)
    assert first.due_date == today() - timedelta(days=16)
    assert booster.due_date == today() - timedelta(days=1)

    given_first = await record_duty_dose(
        client, owner, first, first.due_date + timedelta(days=days_late)
    )
    assert given_first.status_code == 201, given_first.text
    given_booster = await record_duty_dose(client, owner, booster, booster.due_date)
    assert given_booster.status_code == 201, (days_late, given_booster.text)
    assert (await task_row(booster.id)).status == "DONE"


@pytest.mark.parametrize(("gestation", "batch_days_late"), [(106, 2), (108, 0)])
async def test_one_dose_for_the_overlap_then_her_booster_on_its_day(
    client: httpx.AsyncClient, gestation: int, batch_days_late: int
) -> None:
    """D1 followed as the marks say: her batch's day-20 ET + Tetanus
    (arrival + 19) and her first pre-kidding ET + TT overlap, so the crew
    gives ONE dose, the batch's, and records it once; the first pre-kidding
    duty is then refused unmarked, as it should be. Her pre-kidding booster
    is the second dose of her course (the batch dose stood in for the first),
    scheduled when she was recorded:

    - gestation 106 on arrival: booster on arrival + 19; the batch dose given
      two days late (arrival + 5) leaves it 14 days after;
    - gestation 108 on arrival: booster on arrival + 17; the batch dose given
      ON TIME (arrival + 3) already leaves it 14 days after.

    Recording that booster on its own day must not need the vet's "another
    ET dose" tick. Re-baselined by quarantine-v2 round A, repair 1 (S1): the
    day-4 ET + TT dose 1 takes the old day-20 dose's place, 16 days earlier,
    so arrival and gestation move 16 days on."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    booster_day = 19 if gestation == 106 else 17
    bought = today() - timedelta(days=booster_day)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=gestation, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    assert et_duty.due_date == bought + timedelta(days=3)
    first, booster = await pre_kidding(farm_id, doe)
    assert first.title_args.get("batch_et_due") == iso(et_duty.due_date)
    assert booster.due_date == today()

    batch_dose_day = et_duty.due_date + timedelta(days=batch_days_late)
    assert (booster.due_date - batch_dose_day).days == 14
    reviewed = await batch_review(client, owner, batch_id, et_duty, event_date=iso(batch_dose_day))
    assert reviewed["recent_et_doses"] == []
    given = await record_batch_duty(client, owner, batch_id, et_duty, [doe, mate], batch_dose_day)
    assert given.status_code == 201, given.text
    # "Record it once": the first pre-kidding duty is refused unmarked.
    again = await record_duty_dose(client, owner, first, max(first.due_date, batch_dose_day))
    assert again.status_code == 409, again.text

    booster_given = await record_duty_dose(client, owner, booster, booster.due_date)
    assert booster_given.status_code == 201, booster_given.text


# ---------------------------------------------------------------------------
# Round 2: a herd deworming round's excluded and closed rows
# ---------------------------------------------------------------------------
async def test_an_excluded_doe_carries_no_mark_and_her_pen_mate_keeps_hers(
    client: httpx.AsyncClient,
) -> None:
    """Two does at gestation 30 on an open herd deworming round: the one the
    vet left out (exclusion with a reason) carries no mark on the round panel
    and is not on the pen review; the other is marked in both."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    left_out = json_int((await make_animal(client, owner, tag="EX-30"))["id"])
    kept = json_int((await make_animal(client, owner, tag="KEPT-30"))["id"])
    for doe in (left_out, kept):
        await recorded(client, owner, doe, today() - timedelta(days=30), today())
    round_id = await herd_round(farm_id, "Deworming round (test)", "DEWORMING", today())
    excluded = await client.post(
        f"/api/health/rounds/{round_id}/exclusions",
        json={"animal_ids": [left_out], "reason": "Vet: no albendazole for her this round"},
        headers=owner,
    )
    assert excluded.status_code == 200, excluded.text

    rows = await round_rows(client, owner, round_id)
    assert rows[left_out]["pregnancy_notes"] == []
    assert [(n["kind"], n["gestation_day"]) for n in rows[kept]["pregnancy_notes"]] == [
        ("NO_BENZIMIDAZOLE", 30)
    ]
    async with get_sessionmaker()() as db:
        pen = (await db.get(Animal, kept)).current_bucket  # type: ignore[union-attr]
    reviewed = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": pen,
            "task_id": round_id,
            "round_component": DEWORMING,
            "allow_partial": True,
        },
        headers=owner,
    )
    assert reviewed.status_code == 200, reviewed.text
    body = json_object(reviewed.json())
    assert left_out not in body["target_animal_ids"]
    assert marks(body) == [(kept, "NO_BENZIMIDAZOLE", 30, None)]


# ---------------------------------------------------------------------------
# Round 3: an ET dose recorded after her pre-kidding duties were scheduled
# ---------------------------------------------------------------------------
async def pen_of(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None and animal.current_bucket is not None
        return animal.current_bucket


async def round_review(
    client: httpx.AsyncClient, headers: Headers, round_id: int, bucket: str, component: str
) -> JsonObject:
    resp = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": round_id,
            "round_component": component,
            "allow_partial": True,
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def test_a_herd_et_dose_before_her_pre_kidding_dose_is_named_before_that_dose(
    client: httpx.AsyncClient,
) -> None:
    """The common order the spec's 'normal flows never hit it' misses: the
    herd's ET round first, then her own pre-kidding ET + TT within 14 days.

    A doe on the farm recorded pregnant 60 days ago (gestation 50 then): her
    pre-kidding duties were scheduled then, first dose due today, booster in
    15 days, and neither carries an ET clause (no ET dose existed yet). The
    herd ET + HS round's ET was given to her pen five days ago. Nothing warns
    the crew before either dose:

    - the round's ET review lists her with no mark (PRE_KIDDING_ET is read on
      the quarantine's ET + Tetanus duty only), and
    - her pre-kidding duty's clause was stored when it was scheduled, so the
      board still shows the bare title, while the field guide promises 'A
      pre-kidding duty dated close after an ET dose says so on the board'.

    So the crew gives her pre-kidding dose as the board says, and only then
    is the record refused (409 ET_REPEAT: 'Tick the box only if the vet
    ordered another'). The base saved it. Either a warning before one of the
    two doses, or a record that is not refused after the fact, is needed."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="HERD-PK"))["id"])
    await pregnant_on_arrival(doe, gestation_day=50, recorded_on=today() - timedelta(days=60))
    first, booster = await pre_kidding(farm_id, doe)
    assert first.due_date == today()
    assert booster.due_date == today() + timedelta(days=15)
    assert set(first.title_args) == {"tag", "due_date"}

    round_day = today() - timedelta(days=5)
    round_id = await herd_round(farm_id, "ET + HS pre-monsoon round (test)", "VACCINE", round_day)
    pen = await pen_of(doe)
    review = await round_review(client, owner, round_id, pen, ET)
    assert doe in review["target_animal_ids"]
    assert review["recent_et_doses"] == []
    warned_at_round = any(m[0] == doe and m[1] == "PRE_KIDDING_ET" for m in marks(review))
    given = await record_round_set(
        client,
        owner,
        round_id,
        bucket=pen,
        component=ET,
        event_type="VACCINE",
        ids=[json_int(i) for i in review["target_animal_ids"]],
        on=round_day,
    )
    assert given.status_code == 201, given.text

    board_args = (await task_row(first.id)).title_args
    warned_on_duty = board_args.get("recent_et_dose") == iso(round_day)

    dosed = await record_duty_dose(client, owner, first, today())
    saved = dosed.status_code == 201
    assert warned_at_round or warned_on_duty or saved, (
        "no warning before either ET dose, and the dose already given is refused afterwards: "
        f"round marks={marks(review)}, duty title_args={board_args}, record={dosed.status_code} "
        f"{dosed.text}"
    )


async def test_a_backdated_et_tetanus_review_and_record_agree_on_her_pre_kidding_dose(
    client: httpx.AsyncClient,
) -> None:
    """Rider 9 with the ET guard. Re-baselined (S1): the day-4 ET + TT dose 1,
    so bought 9 days ago at gestation 104, the dates below unchanged. Bought
    25 days ago at gestation 88: her
    first pre-kidding ET + TT (due three days ago) was given on its day; the
    batch's ET + Tetanus (due six days ago) is recorded only now, dated on
    its day. Dated so, the review does not count her later pre-kidding dose
    as 'already had' (it came after the record's date), but lists it as an
    ET dose within 14 days, and the record needs the vet's tick. Reviewed for
    today, she is marked with the dose she had, and with her pending booster
    (due in 12 days)."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=9)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=104, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    first, booster = await pre_kidding(farm_id, doe)
    assert et_duty.due_date == today() - timedelta(days=6)
    assert first.due_date == today() - timedelta(days=3)
    assert booster.due_date == today() + timedelta(days=12)
    assert first.title_args.get("batch_et_due") == iso(et_duty.due_date)
    pre_kidding_dose = await record_duty_dose(client, owner, first, first.due_date)
    assert pre_kidding_dose.status_code == 201, pre_kidding_dose.text

    dated = await batch_review(client, owner, batch_id, et_duty, event_date=iso(et_duty.due_date))
    assert dated["target_animal_ids"] == [doe, mate]
    assert dated["already_dosed"] == []
    assert [
        (json_int(d["animal_id"]), d["date"]) for d in json_objects(dated["recent_et_doses"])
    ] == [(doe, iso(first.due_date))]
    # Her booster is 18 days after the record's date: no overlap mark.
    assert marks(dated) == []

    for_today = await batch_review(client, owner, batch_id, et_duty)
    assert [
        (json_int(d["animal_id"]), d["component"], d["date"], d["left_out"])
        for d in json_objects(for_today["already_dosed"])
    ] == [(doe, PRE_KIDDING_ET, iso(first.due_date), False)]
    assert marks(for_today) == [(doe, "PRE_KIDDING_ET", 113, iso(booster.due_date))]

    refused = await record_batch_duty(
        client, owner, batch_id, et_duty, [doe, mate], et_duty.due_date
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ET_REPEAT"
    assert refused.json()["params"]["dates"] == [iso(first.due_date)]
    assert await event_count(mate) == 0
    saved = await record_batch_duty(
        client,
        owner,
        batch_id,
        et_duty,
        [doe, mate],
        et_duty.due_date,
        et_repeat_acknowledged=True,
    )
    assert saved.status_code == 201, saved.text
    assert (await task_row(et_duty.id)).status == "DONE"


async def test_only_the_live_vaccines_carry_the_live_vaccine_mark(
    client: httpx.AsyncClient,
) -> None:
    """Bought 10 days ago at gestation 38 (48 today): the day-11 FMD dose 1
    (killed) and the day-4 ET + TT (toxoid) carry no mark; the day-11 Goat
    Pox leaves her out; the day-4 deworming, reviewed for its own day, marks
    her at gestation 41 and, reviewed for today, not at all. Re-baselined by
    quarantine-v2 round A, repair 1 (S1)."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=38, recorded_on=bought)

    fmd = await protocol_duty(owner, batch_id, "quarantine_fmd_vaccine")
    assert fmd.due_date == today()
    assert marks(await batch_review(client, owner, batch_id, fmd)) == []
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    assert marks(await batch_review(client, owner, batch_id, et_duty)) == []

    pox = await protocol_duty(owner, batch_id, "quarantine_goat_pox_vaccine")
    on_its_day = await batch_review(client, owner, batch_id, pox, event_date=iso(pox.due_date))
    # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
    # replaced the LIVE_VACCINE mark: a doe that is, or may be, in kid is left
    # out of goat pox (LIVE_VACCINE_POSSIBLE_PREGNANCY), she at gestation 48
    # and her batch mate, bought as an adult with no open scan yet.
    assert marks(on_its_day) == []
    assert on_its_day["target_animal_ids"] == []
    assert sorted((d["animal_id"], d["reason"]) for d in on_its_day["deferred"]) == [
        (doe, "LIVE_VACCINE_POSSIBLE_PREGNANCY"),
        (mate, "LIVE_VACCINE_POSSIBLE_PREGNANCY"),
    ]

    deworm = await protocol_duty(owner, batch_id, "quarantine_deworm")
    assert marks(
        await batch_review(client, owner, batch_id, deworm, event_date=iso(deworm.due_date))
    ) == [(doe, "NO_BENZIMIDAZOLE", 41, None)]
    assert marks(await batch_review(client, owner, batch_id, deworm)) == []


async def test_open_pregnancy_days_leaves_out_departed_does_and_later_services(
    client: httpx.AsyncClient,
) -> None:
    """A doe recorded pregnant (served 40 days ago) reads 40 today; read on a
    day before her service she has no open pregnancy; once she is SOLD she
    has none either; a buck and an animal with no record are never listed."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="OPD-1"))["id"])
    open_doe = json_int((await make_animal(client, owner, tag="OPD-2"))["id"])
    buck = json_int((await make_animal(client, owner, tag="OPD-M", sex="M"))["id"])
    await recorded(client, owner, doe, today() - timedelta(days=40), today())
    async with get_sessionmaker()() as db:
        assert await open_pregnancy_days(db, farm_id, [doe, open_doe, buck], today()) == {doe: 40}
        assert await open_pregnancy_days(db, farm_id, [doe], today() - timedelta(days=41)) == {}
        assert await open_pregnancy_days(db, farm_id, [], today()) == {}
        row = await db.get(Animal, doe)
        assert row is not None
        row.status = "SOLD"
        row.status_date = today()
        await db.commit()
    async with get_sessionmaker()() as db:
        assert await open_pregnancy_days(db, farm_id, [doe], today()) == {}


async def test_her_pre_kidding_duty_stops_asking_for_a_dose_once_the_batch_dose_stood_in(
    client: httpx.AsyncClient,
) -> None:
    """D1 at gestation 106 on arrival (re-baselined, S1: the day-4 ET + TT
    dose 1 in the old day-20 dose's place), followed as the marks say. Bought
    4 days ago: the batch's ET + TT dose 1 was due yesterday, her first
    pre-kidding ET + TT is due today. The batch review marked her
    PRE_KIDDING_ET ('Give one ET dose, record it once'); the vet chose the
    batch's dose and it was recorded yesterday for her and her mate.

    Her first pre-kidding duty is still PENDING on the board today, and its
    stored clause still reads '(her batch's ET + Tetanus is due <yesterday>:
    give one dose)', written when nothing had been given. Read on its due
    day, after the one dose was given, that tells the crew to give a dose;
    the record is then refused only after it was given (409 ET_REPEAT). The
    duty should either be closed or say she had ET on that date (the
    recent_et_dose clause), before anyone doses."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=4)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=106, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    first, _booster = await pre_kidding(farm_id, doe)
    assert et_duty.due_date == today() - timedelta(days=1)
    assert first.due_date == today()
    assert first.title_args.get("batch_et_due") == iso(et_duty.due_date)
    reviewed = await batch_review(
        client, owner, batch_id, et_duty, event_date=iso(et_duty.due_date)
    )
    assert (doe, "PRE_KIDDING_ET", 109, iso(first.due_date)) in marks(reviewed)
    given = await record_batch_duty(client, owner, batch_id, et_duty, [doe, mate], et_duty.due_date)
    assert given.status_code == 201, given.text

    on_board = await task_row(first.id)
    refused = await record_duty_dose(client, owner, first, today())
    assert refused.status_code == 409, refused.text
    assert on_board.status != "PENDING" or (
        "batch_et_due" not in on_board.title_args
        and on_board.title_args.get("recent_et_dose") == iso(et_duty.due_date)
    ), (
        "after the one dose was given, her open pre-kidding duty still reads 'her batch's "
        f"ET + Tetanus is due {iso(et_duty.due_date)}: give one dose': {on_board.title_args}"
    )


# ---------------------------------------------------------------------------
# Round 4: the warning comes from current data, before the dose; a dose
# really given is recorded truthfully; the course the app planned still
# goes through
# ---------------------------------------------------------------------------
ET_CHECK = "/api/health/events/et-repeat-check"
ET_HS_ROUND = "ET + HS pre-monsoon round (test)"


async def et_check(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, **params: object
) -> list[tuple[int, str]]:
    """GET the one-animal ET check, as the health form asks it before Save:
    the (animal, dose date) pairs it names."""
    resp = await client.get(
        ET_CHECK,
        params={"animal_id": str(animal_id), **{k: str(v) for k, v in params.items()}},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    return [
        (json_int(d["animal_id"]), str(d["date"])) for d in json_objects(body["recent_et_doses"])
    ]


async def vet_check_duties(farm_id: int, animal_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.farm_id == farm_id,
                        Task.animal_id == animal_id,
                        Task.title_key == "et_repeat_vet_check",
                    )
                    .order_by(Task.id)
                )
            ).scalars()
        )


def et_clause(task: Task) -> dict[str, object]:
    return {
        key: value
        for key, value in (task.title_args or {}).items()
        if key in ("batch_et_due", "recent_et_dose")
    }


@pytest.mark.parametrize(("days_late", "warned"), [(0, False), (5, False), (6, True), (7, True)])
async def test_her_upcoming_boosters_board_title_warns_exactly_when_the_record_would_ask(
    client: httpx.AsyncClient, days_late: int, warned: bool
) -> None:
    """Recorded pregnant 20 days ago at gestation 97: her first pre-kidding
    ET + TT was due 7 days ago, the booster is due in 8 days. The first dose
    is given ``days_late`` days late (today at most). The booster's board
    title must say '(had ET on ...: ask the vet first)' exactly when its
    record on its own day would be refused unanswered: a first dose 6 or more
    days late leaves the booster under ET_COURSE_BOOSTER_MIN_GAP_DAYS (10)
    after it. Up to 5 days late it stays bare, so nobody is asked to tick
    'the vet ordered another' for the course the app planned."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag=f"R4-BST-{days_late}"))["id"])
    await pregnant_on_arrival(doe, gestation_day=97, recorded_on=today() - timedelta(days=20))
    first, booster = await pre_kidding(farm_id, doe)
    assert first.due_date == today() - timedelta(days=7)
    assert booster.due_date == today() + timedelta(days=8)
    given_on = first.due_date + timedelta(days=days_late)
    given = await record_duty_dose(client, owner, first, given_on)
    assert given.status_code == 201, given.text

    clause = et_clause(await task_row(booster.id))
    assert clause == ({"recent_et_dose": iso(given_on)} if warned else {}), clause


async def test_an_overdue_first_dose_after_todays_herd_et_is_named_and_can_be_recorded_as_given(
    client: httpx.AsyncClient,
) -> None:
    """Recorded pregnant 20 days ago at gestation 93: her first pre-kidding
    ET + TT has been due since 3 days ago, the booster in 12 days. The herd
    ET + HS round gives ET today. Its ET review marks her PRE_KIDDING_ET with
    her overdue duty's date before anyone doses; once its ET is recorded for
    her, her first duty names today's dose on the board, the booster stays
    bare (12 days after that one dose), and the form's check names the dose
    before Save. The crew gives the pre-kidding dose anyway: it is saved
    truthfully as already given (no 'vet ordered' tick), the duty closes, the
    vet gets one check, and now that she had two ET doses today the booster
    (12 days on) says so on the board. A pregnant pen mate the round did not
    dose keeps her own duty untouched."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="R4-OVD"))["id"])
    mate = json_int((await make_animal(client, owner, tag="R4-OVD-MATE"))["id"])
    await pregnant_on_arrival(doe, gestation_day=93, recorded_on=today() - timedelta(days=20))
    await pregnant_on_arrival(mate, gestation_day=93, recorded_on=today() - timedelta(days=20))
    first, booster = await pre_kidding(farm_id, doe)
    mate_first, _mate_booster = await pre_kidding(farm_id, mate)
    assert first.due_date == today() - timedelta(days=3)
    assert booster.due_date == today() + timedelta(days=12)
    mate_args_before = dict(mate_first.title_args)

    round_id = await herd_round(farm_id, ET_HS_ROUND, "VACCINE", today())
    pen = await pen_of(doe)
    review = await round_review(client, owner, round_id, pen, ET)
    assert (doe, "PRE_KIDDING_ET", 113, iso(first.due_date)) in marks(review)
    given = await record_round_set(
        client,
        owner,
        round_id,
        bucket=pen,
        component=ET,
        event_type="VACCINE",
        ids=[doe],
        on=today(),
    )
    assert given.status_code == 201, given.text

    first_now = await task_row(first.id)
    assert first_now.title_args == {
        "tag": "R4-OVD",
        "due_date": iso(first.due_date),
        "recent_et_dose": iso(today()),
    }
    assert et_clause(await task_row(booster.id)) == {}
    assert (await task_row(mate_first.id)).title_args == mate_args_before
    assert await et_check(client, owner, doe, task_id=first.id) == [(doe, iso(today()))]

    refused = await record_duty_dose(client, owner, first, today())
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ET_REPEAT"
    # A retry with no answer is refused again: nothing is saved unanswered.
    retried = await record_duty_dose(client, owner, first, today())
    assert retried.status_code == 409, retried.text
    assert await vet_check_duties(farm_id, doe) == []
    honest = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "task_id": first.id,
            "product_name": "Raksha ET+TT",
            "date": iso(today()),
            "et_repeat_already_given": True,
        },
        headers=owner,
    )
    assert honest.status_code == 201, honest.text
    assert (await task_row(first.id)).status == "DONE"
    (flag,) = await vet_check_duties(farm_id, doe)
    assert flag.title_args == {
        "tag": "R4-OVD",
        "dose_date": iso(today()),
        "other_date": iso(today()),
    }
    assert et_clause(await task_row(booster.id)) == {"recent_et_dose": iso(today())}


async def test_a_herd_et_round_marks_her_first_dose_14_days_on_but_not_15(
    client: httpx.AsyncClient,
) -> None:
    """Two does recorded pregnant today, at gestation 96 (first pre-kidding
    ET + TT due in 14 days) and 95 (due in 15 days). The herd ET + HS round's
    ET, reviewed today, marks the first and not the second, on its pen review
    and on its panel; its HS review marks neither."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    near = json_int((await make_animal(client, owner, tag="R4-14"))["id"])
    far = json_int((await make_animal(client, owner, tag="R4-15"))["id"])
    await pregnant_on_arrival(near, gestation_day=96, recorded_on=today())
    await pregnant_on_arrival(far, gestation_day=95, recorded_on=today())
    near_first = (await pre_kidding(farm_id, near))[0]
    far_first = (await pre_kidding(farm_id, far))[0]
    assert near_first.due_date == today() + timedelta(days=14)
    assert far_first.due_date == today() + timedelta(days=15)

    round_id = await herd_round(farm_id, ET_HS_ROUND, "VACCINE", today())
    et_marks: list[tuple[int, str, int, str | None]] = []
    hs_marks: list[tuple[int, str, int, str | None]] = []
    for pen in sorted({await pen_of(near), await pen_of(far)}):
        et_marks += marks(await round_review(client, owner, round_id, pen, ET))
        hs_marks += marks(
            await round_review(client, owner, round_id, pen, "Haemorrhagic Septicaemia (HS)")
        )
    assert [m for m in et_marks if m[1] == "PRE_KIDDING_ET"] == [
        (near, "PRE_KIDDING_ET", 96, iso(near_first.due_date))
    ]
    assert [m for m in hs_marks if m[1] == "PRE_KIDDING_ET"] == []
    rows = await round_rows(client, owner, round_id)
    assert [(n["kind"], n["due_date"]) for n in json_objects(rows[near]["pregnancy_notes"])] == [
        ("PRE_KIDDING_ET", iso(near_first.due_date))
    ]
    assert json_objects(rows[far]["pregnancy_notes"]) == []


async def test_a_herd_pen_set_already_given_flags_only_the_doe_that_had_et_and_replays_once(
    client: httpx.AsyncClient,
) -> None:
    """A doe had an ET + TT dose five days ago, recorded without its
    vaccine's template (it does not stand in for the round's ET, so the
    round still asks her); her pen mate had none. The herd ET + HS round's
    ET pen review lists her dose before anyone doses. (hfu-08 re-baseline,
    register Q1 and Q4: the dose was her pre-kidding ET + TT before; a
    linked pre-kidding or ET dose now credits the round, which then does
    not ask her, so the dose here is the unlinked kind the sign-off page
    names.) The
    set, recorded as already given (the crew dosed the pen before reading
    the review), is saved for both, covers both on the round, and gives the
    vet one check for her only, routed to the farm's VET role and closed
    with a plain Done. Replaying the same request (the tablet's retry) adds
    no second event and no second check."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="R4-SET-A"))["id"])
    mate = json_int((await make_animal(client, owner, tag="R4-SET-B"))["id"])
    assert await pen_of(doe) == await pen_of(mate)
    five_days_ago = today() - timedelta(days=5)
    assert (
        await vaccine(client, owner, doe, five_days_ago, template=None, disease_target="ET + TT")
    ).status_code == 201

    round_id = await herd_round(farm_id, ET_HS_ROUND, "VACCINE", today())
    pen = await pen_of(doe)
    review = await round_review(client, owner, round_id, pen, ET)
    assert [
        (json_int(d["animal_id"]), d["date"]) for d in json_objects(review["recent_et_doses"])
    ] == [(doe, iso(five_days_ago))]
    body = {
        "scope": "bucket",
        "bucket": pen,
        "expected_animal_ids": [doe, mate],
        "type": "VACCINE",
        "disease_target": ET,
        "schedule_template_name": ET,
        "task_id": round_id,
        "date": iso(today()),
    }
    refused = await client.post(EVENTS, json=body, headers=owner)
    assert refused.status_code == 409, refused.text
    key = {"Idempotency-Key": "r4-already-given-pen-set"}
    saved = await client.post(
        EVENTS, json={**body, "et_repeat_already_given": True}, headers=owner | key
    )
    assert saved.status_code == 201, saved.text
    replay = await client.post(
        EVENTS, json={**body, "et_repeat_already_given": True}, headers=owner | key
    )
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert await event_count(doe) == 2
    assert await event_count(mate) == 1

    (flag,) = await vet_check_duties(farm_id, doe)
    assert await vet_check_duties(farm_id, mate) == []
    assert flag.category == "HEALTH_CHECK"
    assert flag.title_args == {
        "tag": "R4-SET-A",
        "dose_date": iso(today()),
        "other_date": iso(five_days_ago),
    }
    async with get_sessionmaker()() as db:
        vet_role = (
            await db.execute(select(Role.id).where(Role.farm_id == farm_id, Role.code == "VET"))
        ).scalar_one()
    assert flag.assigned_role_id == vet_role
    done = await client.post(f"/api/tasks/{flag.id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert (await task_row(flag.id)).status == "DONE"

    rows = await round_rows(client, owner, round_id)
    assert {
        animal_id: sorted(str(c) for c in row.get("covered_components", []))
        for animal_id, row in rows.items()
        if animal_id in (doe, mate)
    } == {doe: [ET], mate: [ET]}


async def test_an_honest_double_at_the_overlap_leaves_her_booster_saved_on_its_day(
    client: httpx.AsyncClient,
) -> None:
    """Re-baselined (S1): bought 19 days ago at gestation 106, the day-4 ET +
    TT dose 1 in the old day-20 dose's place, every date below unchanged.
    The batch's ET + Tetanus was given
    on its day (16 days ago) for her and her mate; the next day the crew gave
    her first pre-kidding ET + TT anyway. Refused unanswered, it is recorded
    truthfully as already given (the vet gets a check naming the batch dose).
    Her booster, due today, must not be held back by the double dose: its
    board title is bare, the form's check names nothing, and it is saved on
    its day with no answer at all."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=19)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=106, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    first, booster = await pre_kidding(farm_id, doe)
    assert et_duty.due_date == today() - timedelta(days=16)
    assert first.due_date == today() - timedelta(days=15)
    assert booster.due_date == today()
    batch_dose = await record_batch_duty(
        client, owner, batch_id, et_duty, [doe, mate], et_duty.due_date
    )
    assert batch_dose.status_code == 201, batch_dose.text
    assert (await record_duty_dose(client, owner, first, first.due_date)).status_code == 409
    honest = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "task_id": first.id,
            "product_name": "Raksha ET+TT",
            "date": iso(first.due_date),
            "et_repeat_already_given": True,
        },
        headers=owner,
    )
    assert honest.status_code == 201, honest.text
    (flag,) = await vet_check_duties(farm_id, doe)
    assert flag.title_args["other_date"] == iso(et_duty.due_date)

    # quarantine-v2 (round A): the batch's day-25 ET + TT booster comes five
    # days after her own booster, so its board title says give one dose (it
    # holds no record back); the form's check names nothing.
    et_booster = await protocol_duty(owner, batch_id, "quarantine_et_booster")
    assert et_clause(await task_row(booster.id)) == {"batch_et_due": iso(et_booster.due_date)}
    assert await et_check(client, owner, doe, task_id=booster.id) == []
    given = await record_duty_dose(client, owner, booster, booster.due_date)
    assert given.status_code == 201, given.text
    assert (await task_row(booster.id)).status == "DONE"


@pytest.mark.parametrize(("days_late", "asked"), [(3, False), (6, True)])
async def test_the_one_animal_check_on_her_booster_follows_the_course_rule(
    client: httpx.AsyncClient, days_late: int, asked: bool
) -> None:
    """The form's check for her booster duty (task_id sent) reads the
    course rule the record route reads: after a first dose 3 days late it
    asks nothing (the booster is the planned second dose, saved with no
    answer); 6 days late it names the first dose, and so does the refusal."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag=f"R4-CHK-{days_late}"))["id"])
    await pregnant_on_arrival(doe, gestation_day=96, recorded_on=today() - timedelta(days=30))
    first, booster = await pre_kidding(farm_id, doe)
    assert booster.due_date == today() - timedelta(days=1)
    first_day = first.due_date + timedelta(days=days_late)
    assert (await record_duty_dose(client, owner, first, first_day)).status_code == 201

    named = await et_check(client, owner, doe, task_id=booster.id, on=iso(booster.due_date))
    assert named == ([(doe, iso(first_day))] if asked else [])
    # Without the duty the same dose is a plain repeat: the check names it.
    assert await et_check(
        client, owner, doe, schedule_template_name=PRE_KIDDING_ET, on=iso(booster.due_date)
    ) == [(doe, iso(first_day))]
    recorded_booster = await record_duty_dose(client, owner, booster, booster.due_date)
    assert recorded_booster.status_code == (409 if asked else 201), recorded_booster.text


async def test_the_check_ignores_a_duty_of_another_doe(client: httpx.AsyncClient) -> None:
    """Another doe's booster duty id sent with this doe's check does not lend
    her its course rule: her dose 12 days ago is still named."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    other = json_int((await make_animal(client, owner, tag="R4-OTHER"))["id"])
    doe = json_int((await make_animal(client, owner, tag="R4-SELF"))["id"])
    await pregnant_on_arrival(other, gestation_day=96, recorded_on=today() - timedelta(days=30))
    _first, other_booster = await pre_kidding(farm_id, other)
    twelve_days_ago = today() - timedelta(days=12)
    assert (await vaccine(client, owner, doe, twelve_days_ago)).status_code == 201
    assert await et_check(
        client,
        owner,
        doe,
        task_id=other_booster.id,
        schedule_template_name=PRE_KIDDING_ET,
    ) == [(doe, iso(twelve_days_ago))]


async def test_the_round_panel_keeps_her_et_mark_after_her_hs_and_drops_it_after_her_et(
    client: httpx.AsyncClient,
) -> None:
    """A doe recorded pregnant today at gestation 105 (first pre-kidding
    ET + TT due in 5 days) on the herd ET + HS round: once the round's HS is
    recorded for her she still needs its ET, so the panel still names her
    pre-kidding dose; once its ET is recorded too, the mark is gone and her
    duty names that ET dose."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="R4-PANEL"))["id"])
    await pregnant_on_arrival(doe, gestation_day=105, recorded_on=today())
    first = (await pre_kidding(farm_id, doe))[0]
    assert first.due_date == today() + timedelta(days=5)
    round_id = await herd_round(farm_id, ET_HS_ROUND, "VACCINE", today())
    pen = await pen_of(doe)
    hs = "Haemorrhagic Septicaemia (HS)"
    given_hs = await record_round_set(
        client,
        owner,
        round_id,
        bucket=pen,
        component=hs,
        event_type="VACCINE",
        ids=[doe],
        on=today(),
    )
    assert given_hs.status_code == 201, given_hs.text
    assert et_clause(await task_row(first.id)) == {}
    row = (await round_rows(client, owner, round_id))[doe]
    assert [(n["kind"], n["due_date"]) for n in json_objects(row["pregnancy_notes"])] == [
        ("PRE_KIDDING_ET", iso(first.due_date))
    ]
    given_et = await record_round_set(
        client,
        owner,
        round_id,
        bucket=pen,
        component=ET,
        event_type="VACCINE",
        ids=[doe],
        on=today(),
    )
    assert given_et.status_code == 201, given_et.text
    rows = await round_rows(client, owner, round_id)
    assert doe not in rows or json_objects(rows[doe]["pregnancy_notes"]) == []
    assert et_clause(await task_row(first.id)) == {"recent_et_dose": iso(today())}
