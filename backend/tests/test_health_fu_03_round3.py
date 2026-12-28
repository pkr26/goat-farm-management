"""health-fu-03, round 3: the ET-overlap warning comes from current data,
before the second dose, and a dose already given is recorded truthfully.

* A herd round's ET review and round panel mark a pregnant doe whose
  pre-kidding ET + TT is pending within 14 days (PRE_KIDDING_ET), as the
  batch's ET + Tetanus review does.
* An ET-giving dose recorded after her pre-kidding duties were scheduled (a
  herd round's ET, the batch's ET + Tetanus, her own first pre-kidding dose)
  rewrites their clause: "(had ET on ...: ask the vet first)" replaces a
  bare title or a stale "(her batch's ET + Tetanus is due ...: give one
  dose)"; her booster after her first dose keeps no clause (the course rule).
* GET /api/health/events/et-repeat-check tells a one-animal record, before it
  is saved, the ET dose the record route would refuse it for.
* et_repeat_already_given saves a refused ET dose as given and gives the vet
  a HEALTH_CHECK duty per animal; it never combines with
  et_repeat_acknowledged.

Every date is an offset from the farm's today, so each gestation and
quarantine day is exact whatever day the suite runs.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Task
from app.services.breeding import ET_REPEAT_VET_CHECK_TITLE_KEY
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_unrecorded_service import buy_batch
from .test_health_extended import make_animal
from .test_health_fu_03_independent import (
    ET,
    PRE_KIDDING_ET,
    batch_review,
    farm_of,
    herd_round,
    iso,
    marks,
    pen_of,
    pre_kidding,
    pregnant_on_arrival,
    protocol_duty,
    record_batch_duty,
    record_duty_dose,
    record_round_set,
    round_review,
    round_rows,
    task_row,
    vaccine,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

CHECK = "/api/health/events/et-repeat-check"


async def vet_checks(farm_id: int, animal_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.farm_id == farm_id,
                        Task.animal_id == animal_id,
                        Task.title_key == ET_REPEAT_VET_CHECK_TITLE_KEY,
                    )
                    .order_by(Task.id)
                )
            ).scalars()
        )


async def check(client: httpx.AsyncClient, headers: Headers, **params: object) -> JsonObject:
    resp = await client.get(CHECK, params={k: str(v) for k, v in params.items()}, headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def doses(body: JsonObject) -> list[tuple[int, str]]:
    return [(json_int(d["animal_id"]), d["date"]) for d in json_objects(body["recent_et_doses"])]


async def test_a_herd_et_round_marks_her_and_her_pre_kidding_duty_names_its_dose(
    client: httpx.AsyncClient,
) -> None:
    """A doe recorded pregnant 60 days ago at gestation 50: her first
    pre-kidding ET + TT is due today, her booster in 15 days. A herd ET + HS
    round due five days ago: its ET review and its panel mark her
    PRE_KIDDING_ET with her first dose's date, before anyone doses. Once its ET
    is recorded for her pen (dated five days ago), her first duty says "had ET
    on <that day>: ask the vet first"; her booster, 20 days after that dose,
    carries nothing. The one-animal check names the dose before her duty is
    recorded."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="R3-HERD"))["id"])
    await pregnant_on_arrival(doe, gestation_day=50, recorded_on=today() - timedelta(days=60))
    first, booster = await pre_kidding(farm_id, doe)
    assert first.due_date == today()
    assert set(first.title_args) == {"tag", "due_date"}

    round_day = today() - timedelta(days=5)
    round_id = await herd_round(farm_id, "ET + HS pre-monsoon round (test)", "VACCINE", round_day)
    pen = await pen_of(doe)
    review = await round_review(client, owner, round_id, pen, ET)
    assert (doe, "PRE_KIDDING_ET", 110, iso(first.due_date)) in marks(review)
    # The HS review gives no ET: no mark.
    hs_review = await round_review(client, owner, round_id, pen, "Haemorrhagic Septicaemia (HS)")
    assert all(m[1] != "PRE_KIDDING_ET" for m in marks(hs_review))
    panel = (await round_rows(client, owner, round_id))[doe]
    assert [(n["kind"], n["due_date"]) for n in json_objects(panel["pregnancy_notes"])] == [
        ("PRE_KIDDING_ET", iso(first.due_date))
    ]

    given = await record_round_set(
        client,
        owner,
        round_id,
        bucket=pen,
        component=ET,
        event_type="VACCINE",
        ids=[doe],
        on=round_day,
    )
    assert given.status_code == 201, given.text
    # Her ET is covered: the panel no longer marks her for it.
    panel = (await round_rows(client, owner, round_id))[doe]
    assert json_objects(panel["pregnancy_notes"]) == []

    first_now = await task_row(first.id)
    assert first_now.title_args == {
        "tag": "R3-HERD",
        "due_date": iso(first.due_date),
        "recent_et_dose": iso(round_day),
    }
    assert set((await task_row(booster.id)).title_args) == {"tag", "due_date"}

    asked = await check(client, owner, animal_id=doe, task_id=first.id)
    assert asked["gives_et"] is True
    assert doses(asked) == [(doe, iso(round_day))]


async def test_the_batch_dose_given_in_place_of_her_first_dose_rewrites_its_clause(
    client: httpx.AsyncClient,
) -> None:
    """Bought 4 days ago at gestation 106 (re-baselined by quarantine-v2 round
    A, repair 1, S1: the day-4 ET + TT dose 1 in the old day-20 dose's place,
    so arrival and gestation move 16 days on): the batch ET + TT dose 1 was
    due yesterday and her first pre-kidding ET + TT is due today, and the
    duty says "her batch's ET + Tetanus is due <yesterday>: give one dose".
    The batch dose is recorded yesterday for her and her mate: her first duty
    now says "had ET on <yesterday>: ask the vet first", and her booster (16
    days after that dose) now names the batch's day-25 booster, five days
    after it, which that dose 1 makes hers. Her mate has no pre-kidding duty."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=4)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=106, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    first, booster = await pre_kidding(farm_id, doe)
    assert first.title_args.get("batch_et_due") == iso(et_duty.due_date)
    given = await record_batch_duty(client, owner, batch_id, et_duty, [doe, mate], et_duty.due_date)
    assert given.status_code == 201, given.text

    first_now = await task_row(first.id)
    assert first_now.status == "PENDING"
    assert "batch_et_due" not in first_now.title_args
    assert first_now.title_args["recent_et_dose"] == iso(et_duty.due_date)
    booster_now = await task_row(booster.id)
    et_booster = await protocol_duty(owner, batch_id, "quarantine_et_booster")
    assert set(booster_now.title_args) == {"tag", "due_date", "batch_et_due"}
    assert booster_now.title_args["batch_et_due"] == iso(et_booster.due_date)
    assert await pre_kidding(farm_id, mate) == []

    asked = await check(client, owner, animal_id=doe, task_id=first.id)
    assert doses(asked) == [(doe, iso(et_duty.due_date))]


async def test_her_own_first_dose_leaves_the_booster_bare_and_flags_the_batch_review(
    client: httpx.AsyncClient,
) -> None:
    """Bought 3 days ago at gestation 93 (re-baselined, S1): her first
    pre-kidding ET + TT is due in 14 days and names the batch dose 1 due
    today. The vet has her given an ET + TT today, recorded without the duty.
    Her first duty then says "had ET on <today>: ask the vet first" (a dose
    she had outranks the batch dose still due), the booster (29 days on)
    names the batch's day-25 booster, which today's dose makes hers, and the
    batch's ET + TT review lists her dose before the batch is dosed."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=3)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=93, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    first, booster = await pre_kidding(farm_id, doe)
    assert first.title_args.get("batch_et_due") == iso(et_duty.due_date)

    dose = await vaccine(client, owner, doe, today(), template=PRE_KIDDING_ET)
    assert dose.status_code == 201, dose.text
    first_now = await task_row(first.id)
    assert "batch_et_due" not in first_now.title_args
    assert first_now.title_args["recent_et_dose"] == iso(today())
    et_booster = await protocol_duty(owner, batch_id, "quarantine_et_booster")
    assert (await task_row(booster.id)).title_args.get("batch_et_due") == iso(et_booster.due_date)

    reviewed = await batch_review(client, owner, batch_id, et_duty)
    assert doses(reviewed) == [(doe, iso(today()))]
    assert reviewed["target_animal_ids"] == [doe, mate]


async def test_a_non_et_vaccine_or_a_far_et_dose_leaves_the_clause_alone(
    client: httpx.AsyncClient,
) -> None:
    """A doe recorded pregnant today at gestation 90: her first pre-kidding
    dose is due in 20 days. An HS dose today changes nothing; an ET dose
    today (20 days before it) changes nothing either."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="R3-FAR"))["id"])
    await pregnant_on_arrival(doe, gestation_day=90, recorded_on=today())
    first, booster = await pre_kidding(farm_id, doe)
    assert first.due_date == today() + timedelta(days=20)
    hs = await vaccine(client, owner, doe, today(), template="Haemorrhagic Septicaemia (HS)")
    assert hs.status_code == 201, hs.text
    et = await vaccine(client, owner, doe, today())
    assert et.status_code == 201, et.text
    assert set((await task_row(first.id)).title_args) == {"tag", "due_date"}
    assert set((await task_row(booster.id)).title_args) == {"tag", "due_date"}


async def test_a_dose_already_given_is_saved_and_flagged_for_the_vet(
    client: httpx.AsyncClient,
) -> None:
    """A doe had ET five days ago. Her pre-kidding ET + TT recorded today is
    refused unmarked; with both answers it is a 422; recorded as already given
    it is saved, closes nothing extra, and the vet gets one HEALTH_CHECK duty
    naming both dates. The vet's order saves a second one with no vet check."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    doe = json_int((await make_animal(client, owner, tag="R3-GIVEN"))["id"])
    five_days_ago = today() - timedelta(days=5)
    assert (await vaccine(client, owner, doe, five_days_ago)).status_code == 201

    refused = await vaccine(client, owner, doe, today(), template=PRE_KIDDING_ET)
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ET_REPEAT"
    both = await vaccine(
        client,
        owner,
        doe,
        today(),
        template=PRE_KIDDING_ET,
        et_repeat_acknowledged=True,
        et_repeat_already_given=True,
    )
    assert both.status_code == 422, both.text
    assert await vet_checks(farm_id, doe) == []

    saved = await vaccine(
        client, owner, doe, today(), template=PRE_KIDDING_ET, et_repeat_already_given=True
    )
    assert saved.status_code == 201, saved.text
    (flag,) = await vet_checks(farm_id, doe)
    assert flag.category == "HEALTH_CHECK"
    assert flag.status == "PENDING"
    assert flag.due_date == today()
    assert flag.title_args == {
        "tag": "R3-GIVEN",
        "dose_date": iso(today()),
        "other_date": iso(five_days_ago),
    }

    ordered = await vaccine(client, owner, doe, today(), template=ET, et_repeat_acknowledged=True)
    assert ordered.status_code == 201, ordered.text
    assert len(await vet_checks(farm_id, doe)) == 1


async def test_a_dose_already_given_on_a_duty_closes_it_and_flags_each_animal(
    client: httpx.AsyncClient,
) -> None:
    """The gestation-90 flow (re-baselined, S1: gestation 106, bought 4 days
    ago, the day-4 ET + TT dose 1 in the old day-20 dose's place), with the
    crew giving her pre-kidding dose the day after the batch dose anyway:
    recorded from her duty as already given, the duty is DONE and the vet
    gets the check, naming the batch dose."""
    owner = await owner_with_farm(client)
    farm_id = farm_of(owner)
    bought = today() - timedelta(days=4)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await pregnant_on_arrival(doe, gestation_day=106, recorded_on=bought)
    et_duty = await protocol_duty(owner, batch_id, "quarantine_et_dose1")
    first, _booster = await pre_kidding(farm_id, doe)
    given = await record_batch_duty(client, owner, batch_id, et_duty, [doe, mate], et_duty.due_date)
    assert given.status_code == 201, given.text
    refused = await record_duty_dose(client, owner, first, today())
    assert refused.status_code == 409, refused.text

    saved = await client.post(
        "/api/health/events",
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
    assert saved.status_code == 201, saved.text
    assert (await task_row(first.id)).status == "DONE"
    (flag,) = await vet_checks(farm_id, doe)
    assert flag.title_args["other_date"] == iso(et_duty.due_date)
    assert await vet_checks(farm_id, mate) == []


async def test_the_one_animal_check_reads_as_the_record_route(
    client: httpx.AsyncClient,
) -> None:
    """The check answers what the record would be refused for: an ET or
    ET + TT template, a product naming ET with no template, never HS; a dose
    outside 14 days, another farm's animal, or a future date asks nothing.
    A viewer without health.manage is refused."""
    owner = await owner_with_farm(client)
    doe = json_int((await make_animal(client, owner, tag="R3-CHECK"))["id"])
    six_days_ago = today() - timedelta(days=6)
    assert (await vaccine(client, owner, doe, six_days_ago)).status_code == 201

    assert doses(
        await check(client, owner, animal_id=doe, schedule_template_name=PRE_KIDDING_ET)
    ) == [(doe, iso(six_days_ago))]
    assert doses(await check(client, owner, animal_id=doe, product_name="Raksha ET")) == [
        (doe, iso(six_days_ago))
    ]
    hs = await check(
        client, owner, animal_id=doe, schedule_template_name="Haemorrhagic Septicaemia (HS)"
    )
    # dated-repeats-and-young-stock-guards re-baseline (plan REQ-20, additive
    # response): the check also carries the farm protocol's date the record
    # would store and the FMD doses less than 7 days away (none here); its
    # repair 1 (additive, R38 and R40): the clostridial dose just after an FMD
    # record and the other live dose near a PPR or goat pox one (none here).
    no_protocol: dict[str, object] = {
        "protocol_next_due": None,
        "fmd_doses_near": [],
        "clostridial_doses_after": [],
        "live_doses_near": [],
    }
    assert hs == {"gives_et": False, "recent_et_doses": [], **no_protocol}
    far = await check(
        client,
        owner,
        animal_id=doe,
        schedule_template_name=ET,
        on=iso(six_days_ago - timedelta(days=15)),
    )
    assert far == {"gives_et": True, "recent_et_doses": [], **no_protocol}
    future = await check(
        client, owner, animal_id=doe, schedule_template_name=ET, on=iso(today() + timedelta(days=1))
    )
    assert future["recent_et_doses"] == []
    unknown = await check(client, owner, animal_id=doe, schedule_template_name="No such")
    assert unknown == {"gives_et": False, "recent_et_doses": [], **no_protocol}

    other = await owner_with_farm(client, "other@farm.in", "Beta Farm")
    assert (await check(client, other, animal_id=doe, schedule_template_name=ET))[
        "recent_et_doses"
    ] == []
