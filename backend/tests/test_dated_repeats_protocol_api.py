"""dated-repeats-and-young-stock-guards: the farm protocol's ET date on the
record route, and every reader deriving it from the live doses.

The record route is the only writer of a protocol date (register KNOWN-GAP,
CAL-ET-HS; plan REQ-02, B4): with no next-due date typed, an ET dose of a meat
male (a finisher: male, not in BREEDING, never served) or a young female (a
grower: the kid or foundation pen with no open service, or a kid with her dam)
that is the animal's latest live ET dose and the first of its dose group is
stored with the 1st of the month in which 'group first dose + 3 months' (the
dose completing a finisher's course) or '+ 4 months' (later doses; every
grower dose) falls, never before the first 1st at least 15 days after the
dose, authority 'Farm protocol: finisher ET' or 'Farm protocol: grower ET'. A
typed date (one animal or a pen) is the vet's and is never replaced; a lone
first dose, a repeat within its dose group and a pre-kidding ET + TT record get
none. Every reader (the schedule page, the kids' rounds, the herd credit)
derives the date from the live doses, so a void or an out-of-order entry never
leaves a stale or missing date (REQ-04), and a protocol date is never a
booster date.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent
from app.services import health as health_service
from app.services.health import (
    ET_FINISHER_NEXT_DUE_AUTHORITY,
    ET_GROWER_NEXT_DUE_AUTHORITY,
    KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    DoseRecord,
    et_protocol_due,
    load_dated_repeat_inputs,
    vaccination_schedule_for_animal,
)

from . import herd_round_deferrals_helpers as hrd
from .dated_repeats_helpers import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    close,
    dose,
    farm,
    goat,
    sweep,
    targets,
    young_round,
    young_stock_only,
)
from .test_cadence import age_farm_creation
from .type_helpers import Headers, JsonObject, json_int, json_objects

D = date
ET_RECORD: dict[str, Any] = {
    "type": "VACCINE",
    "disease_target": ET,
    "product_name": "Raksha ET",
    "schedule_template_name": ET,
}


def iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def pin(monkeypatch: pytest.MonkeyPatch, day: date) -> date:
    """The routes', the sweep's and the schedule page's business day."""
    hrd.pin_routes(monkeypatch, day)
    monkeypatch.setattr(health_service, "today", lambda *_args, **_kwargs: day)
    return day


async def record(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    **fields: Any,
) -> JsonObject:
    """A one-animal ET record (no deferral is expected for these goats)."""
    response = await hrd.post_vaccine_answering(
        client,
        headers,
        {"scope": "animal", "animal_id": animal_id, "date": on.isoformat(), **ET_RECORD, **fields},
        given_anyway={},
    )
    assert response.status_code == 201, response.text
    (event,) = json_objects(response.json())
    return event


async def record_pen(
    client: httpx.AsyncClient, headers: Headers, bucket: str, on: date, **fields: Any
) -> dict[int, JsonObject]:
    """An unlinked pen record of ET by its schedule template (reviewed
    first, as the form does; no product named, so no same-day check)."""
    review = await client.post(
        "/api/health/events/preview", json={"scope": "bucket", "bucket": bucket}, headers=headers
    )
    assert review.status_code == 200, review.text
    response = await hrd.post_vaccine_answering(
        client,
        headers,
        {
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": review.json()["target_animal_ids"],
            "date": on.isoformat(),
            **{key: value for key, value in ET_RECORD.items() if key != "product_name"},
            **fields,
        },
        given_anyway={},
    )
    assert response.status_code == 201, response.text
    return {json_int(event["animal_id"]): event for event in json_objects(response.json())}


async def second_farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    """A second farm of another owner, as old as the first."""
    headers, farm_id = await hrd.farm_other(client)
    await age_farm_creation(farm_id, D(2024, 1, 1))
    return headers, farm_id


def dated(event: JsonObject) -> tuple[object, object]:
    return event["next_due_date"], event["next_due_authority"]


async def schedule_et(animal_id: int) -> dict[str, Any]:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        (row,) = [
            dict(row)
            for row in await vaccination_schedule_for_animal(db, animal)
            if row["template"].name == ET
        ]
        return row


async def stored(event_id: object) -> HealthEvent:
    async with get_sessionmaker()() as db:
        row = await db.get(HealthEvent, json_int(event_id))
        assert row is not None
        return row


# ---------------------------------------------------------------------------
# T18, T36: the stamp on one animal's record, a replay included
# ---------------------------------------------------------------------------
async def test_the_record_route_dates_a_finishers_and_a_growers_next_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T18 (must fail before this fix: no record route wrote a protocol
    date). A meat male (MALE_KIDS, DOB 1 Jul 2026) with ET on 1 Sep 2026:
    his booster on 1 Oct completes the course, 1 Oct + 3 months is 1 Jan 2027;
    his next dose on 15 Dec 2026 is a later group, + 4 months: 1 Apr 2027. A
    young female's booster on 20 Oct 2026 (+ 4 months, 20 Feb): 1 Feb 2027.
    T36: each record is entered after the day it was given (a replay of an
    offline or old client's payload, no new field): the group is read at the
    replay, and the template link is ET."""
    pin(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "FIN-1", sex="M", born=D(2026, 7, 1))
    doeling = await goat(client, headers, "GRO-1", sex="F", born=D(2026, 7, 20))
    await dose(farm_id, male, ET, D(2026, 9, 1))
    await dose(farm_id, doeling, ET, D(2026, 9, 20))

    booster = await record(client, headers, male, D(2026, 10, 1))
    assert dated(booster) == ("2027-01-01", ET_FINISHER_NEXT_DUE_AUTHORITY)
    assert booster["schedule_template_name"] == ET
    assert (await stored(booster["id"])).schedule_template_id is not None
    third = await record(client, headers, male, D(2026, 12, 15))
    assert dated(third) == ("2027-04-01", ET_FINISHER_NEXT_DUE_AUTHORITY)
    grower = await record(client, headers, doeling, D(2026, 10, 20))
    assert dated(grower) == ("2027-02-01", ET_GROWER_NEXT_DUE_AUTHORITY)
    # The schedule page shows the same date the record stored.
    assert (await schedule_et(male))["next_due"] == D(2027, 4, 1)
    assert (await schedule_et(doeling))["next_due"] == D(2027, 2, 1)


# ---------------------------------------------------------------------------
# T19: no stamp without a date to give, and a typed date is the vet's
# ---------------------------------------------------------------------------
async def test_no_protocol_date_on_a_lone_dose_a_repeat_in_its_group_or_a_typed_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T19. Paired with the positive case (a booster is dated): a lone first
    dose is not (its next date is its booster); a second dose 5 days after
    the booster is the same dose group, not dated; a date typed for one
    animal is stored as typed with its authority; a date typed for a pen is
    every listed animal's, whatever their course (the vet's, never
    replaced)."""
    pin(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    lone = await goat(client, headers, "LONE", sex="M", born=D(2026, 7, 1))
    boosted = await goat(client, headers, "BOOST", sex="M", born=D(2026, 7, 1))
    typed = await goat(client, headers, "TYPED", sex="M", born=D(2026, 7, 1))
    await dose(farm_id, boosted, ET, D(2026, 9, 1))
    await dose(farm_id, typed, ET, D(2026, 9, 1))

    assert dated(await record(client, headers, lone, D(2026, 10, 1))) == (None, None)
    positive = await record(client, headers, boosted, D(2026, 10, 1))
    assert dated(positive) == ("2027-01-01", ET_FINISHER_NEXT_DUE_AUTHORITY)
    repeat = await record(client, headers, boosted, D(2026, 10, 6), et_repeat_acknowledged=True)
    assert dated(repeat) == (None, None)
    vet = await record(
        client,
        headers,
        typed,
        D(2026, 10, 1),
        next_due_date="2027-02-01",
        next_due_authority="Farm vet",
    )
    assert dated(vet) == ("2027-02-01", "Farm vet")

    pen_headers, pen_farm = await second_farm(client)
    first = await goat(client, pen_headers, "PEN-A", sex="F", born=D(2026, 7, 1))
    second = await goat(client, pen_headers, "PEN-B", sex="F", born=D(2026, 7, 1))
    await dose(pen_farm, second, ET, D(2026, 10, 1))
    pen = await record_pen(
        client,
        pen_headers,
        "FEMALE_KIDS",
        D(2026, 12, 1),
        next_due_date="2027-03-01",
        next_due_authority="Vet visit note",
    )
    assert {animal_id: dated(event) for animal_id, event in pen.items()} == {
        first: ("2027-03-01", "Vet visit note"),
        second: ("2027-03-01", "Vet visit note"),
    }


# ---------------------------------------------------------------------------
# T20: one pen record, each animal dated by its own group and position
# ---------------------------------------------------------------------------
async def test_a_pen_record_dates_each_animal_by_its_own_group_and_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T20. A male kids' pen record of 20 Dec 2026: the male whose dose
    completes his course is dated 1 Mar 2027 (+3), one already boosted
    1 Apr 2027 (+4), a kid with no ET before none (a lone first dose). A
    breeding male's dose and a doe's pre-kidding ET + TT record are never
    dated."""
    pin(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    completing = await goat(client, headers, "M-POS1", sex="M", born=D(2026, 7, 1))
    later = await goat(client, headers, "M-POS2", sex="M", born=D(2026, 4, 1))
    first_dose = await goat(client, headers, "M-NEW", sex="M", born=D(2026, 9, 1))
    buck = await goat(client, headers, "BUCK", sex="M", born=D(2024, 1, 1), bucket="BREEDING")
    doe = await goat(client, headers, "DOE", sex="F", born=D(2024, 1, 1), bucket="FOUNDATION")
    await dose(farm_id, completing, ET, D(2026, 11, 20))
    for on in (D(2026, 6, 1), D(2026, 7, 1)):
        await dose(farm_id, later, ET, on)
        await dose(farm_id, buck, ET, on)
        await dose(farm_id, doe, ET, on)

    pen = await record_pen(client, headers, "MALE_KIDS", D(2026, 12, 20))
    assert {animal_id: dated(event) for animal_id, event in pen.items()} == {
        completing: ("2027-03-01", ET_FINISHER_NEXT_DUE_AUTHORITY),
        later: ("2027-04-01", ET_FINISHER_NEXT_DUE_AUTHORITY),
        first_dose: (None, None),
    }
    assert dated(await record(client, headers, buck, D(2026, 12, 20))) == (None, None)
    pre_kidding = await record(
        client,
        headers,
        doe,
        D(2026, 12, 20),
        schedule_template_name="ET + TT pre-kidding",
        disease_target="ET + TT pre-kidding",
        product_name="ET + TT vial",
    )
    assert dated(pre_kidding) == (None, None)


# ---------------------------------------------------------------------------
# T21: an early course restarts the protocol's clock (owner sign-off R30)
# ---------------------------------------------------------------------------
async def test_an_early_course_kid_is_asked_again_in_the_month_it_turns_two_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T21. Kids of an unprotected dam born 1 Mar 2027 (male and female),
    their early ET course on day 7 and day 35 (8 Mar, 5 Apr): the day-35 dose
    is dated 1 May 2027 (the month they turn 2 months; basis early_course),
    May's ET booster and repeat round lists both, and the 3 May dose counts
    as the course-completing one: the male 1 Aug 2027 (+3), the female
    1 Sep 2027 (+4). With ET_EARLY_COURSE_RESTARTS_PROTOCOL False the day-35
    dose would complete the course (male 1 Jul, female 1 Aug). The edge: a
    kid born 31 Jan with its day-35 dose on 7 Mar is dated 1 Apr (1 Mar is
    under 15 days after the dose)."""
    young_stock_only(monkeypatch)
    pin(monkeypatch, D(2027, 4, 6))
    headers, farm_id = await farm(client)
    dam = await goat(client, headers, "DAM", sex="F", born=D(2024, 1, 1), bucket="FOUNDATION")
    male = await goat(
        client, headers, "EK-M", sex="M", born=D(2027, 3, 1), bucket="RECOVERY", dam_id=dam
    )
    female = await goat(
        client, headers, "EK-F", sex="F", born=D(2027, 3, 1), bucket="RECOVERY", dam_id=dam
    )
    for kid in (male, female):
        # The litter duty's day-7 dose, dated 28 days on (kid-early ET).
        await dose(
            farm_id,
            kid,
            ET,
            D(2027, 3, 8),
            next_due=D(2027, 4, 5),
            authority=KID_EARLY_ET_NEXT_DUE_AUTHORITY,
        )
    # The day-35 dose through the record route (the kid's own page).
    day_35 = {kid: await record(client, headers, kid, D(2027, 4, 5)) for kid in (male, female)}
    assert dated(day_35[male]) == ("2027-05-01", ET_FINISHER_NEXT_DUE_AUTHORITY)
    assert dated(day_35[female]) == ("2027-05-01", ET_GROWER_NEXT_DUE_AUTHORITY)
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id)
    repeat = inputs.repeat_of(ET, male, D(2027, 4, 6))
    assert repeat is not None and (repeat.basis, repeat.due) == ("early_course", D(2027, 5, 1))
    # Literal reading (False): the day-35 group completes the course.
    literal = et_protocol_due(
        inputs.counted(ET, male, D(2027, 4, 6)),
        valid_from=D(2027, 4, 17),
        dob=D(2027, 3, 1),
        et_first_dose_age_months=2,
        group_now="finisher",
        restarts=False,
    )
    assert literal is not None and literal.due == D(2027, 7, 1)

    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, BOOSTER, [ET], D(2027, 5, 1))
    assert {male, female} <= await targets(may)
    # Never the 2-month first-dose round: their course is complete.
    assert {male, female}.isdisjoint(
        await targets(await young_round(farm_id, FIRST_DOSE, [ET], D(2027, 5, 1)))
    )
    pin(monkeypatch, D(2027, 5, 3))
    given = {kid: await record(client, headers, kid, D(2027, 5, 3)) for kid in (male, female)}
    assert dated(given[male]) == ("2027-08-01", ET_FINISHER_NEXT_DUE_AUTHORITY)
    assert dated(given[female]) == ("2027-09-01", ET_GROWER_NEXT_DUE_AUTHORITY)

    edge = await goat(
        client, headers, "EK-EDGE", sex="M", born=D(2027, 1, 31), bucket="RECOVERY", dam_id=dam
    )
    await dose(
        farm_id,
        edge,
        ET,
        D(2027, 2, 7),
        next_due=D(2027, 3, 7),
        authority=KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    )
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id, animal_ids=[edge])
    counted = inputs.counted(ET, edge, D(2027, 3, 7))
    with_day_35 = [*counted, DoseRecord(10**9, D(2027, 3, 7), None, None)]
    found = et_protocol_due(
        with_day_35,
        valid_from=D(2027, 3, 17),
        dob=D(2027, 1, 31),
        et_first_dose_age_months=2,
        group_now="finisher",
    )
    assert found is not None and (found.basis, found.due) == ("early_course", D(2027, 4, 1))


# ---------------------------------------------------------------------------
# T37: a void that leaves a stamped course unboosted asks its booster
# ---------------------------------------------------------------------------
async def test_a_void_that_leaves_a_stamped_course_unboosted_asks_its_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T37 (must fail before this fix: a stored next-due on an unboosted
    course was read as its booster date). A meat male's course of 1 Sep and
    1 Oct 2026 (the 1 Oct dose stamped 1 Jan 2027); the 1 Sep record is
    voided (a sibling's). His course is now one dose: the booster is 1 Oct +
    28 days, 29 Oct (the protocol date is never a booster date), the schedule
    shows it, and November's ET booster and repeat round lists him."""
    young_stock_only(monkeypatch)
    pin(monkeypatch, D(2026, 10, 20))
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "VOID-M", sex="M", born=D(2026, 7, 1))
    first = await record(client, headers, male, D(2026, 9, 1))
    second = await record(client, headers, male, D(2026, 10, 1))
    assert dated(second) == ("2027-01-01", ET_FINISHER_NEXT_DUE_AUTHORITY)
    voided = await client.post(
        f"/api/health/events/{json_int(first['id'])}/void",
        json={"reason": "A sibling's dose", "scope": "event", "ask_again": False},
        headers=headers | {"Idempotency-Key": "t37-void"},
    )
    assert voided.status_code == 200, voided.text
    row = await schedule_et(male)
    assert row["next_due"] == D(2026, 10, 29)
    assert row["booster_due"] == D(2026, 10, 29)
    await sweep(monkeypatch, farm_id, D(2026, 11, 1))
    november = await young_round(farm_id, BOOSTER, [ET], D(2026, 11, 1))
    assert male in await targets(november)
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id)
    # An unboosted course has no dated repeat.
    assert inputs.repeat_of(ET, male, D(2026, 11, 1)) is None


# ---------------------------------------------------------------------------
# T38: an out-of-order entry is dated by the live doses
# ---------------------------------------------------------------------------
async def test_an_out_of_order_entry_gets_its_protocol_date_from_the_live_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T38. A meat male's 1 Oct 2026 ET dose is entered first (a lone first
    dose: not dated), then his 1 Sep dose (not the latest: not dated). Every
    reader derives his date from the live doses: 1 Oct + 3 months, 1 Jan
    2027 (unstamped), so January's booster and repeat round lists him and the
    schedule shows it."""
    young_stock_only(monkeypatch)
    pin(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "ORDER-M", sex="M", born=D(2026, 7, 1))
    assert dated(await record(client, headers, male, D(2026, 10, 1))) == (None, None)
    assert dated(await record(client, headers, male, D(2026, 9, 1))) == (None, None)
    assert (await schedule_et(male))["next_due"] == D(2027, 1, 1)
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id)
    repeat = inputs.repeat_of(ET, male, D(2027, 1, 1))
    assert repeat is not None
    assert (repeat.kind, repeat.stamped, repeat.due) == ("protocol", False, D(2027, 1, 1))
    await sweep(monkeypatch, farm_id, D(2027, 1, 1))
    january = await young_round(farm_id, BOOSTER, [ET], D(2027, 1, 1))
    assert male in await targets(january)


# ---------------------------------------------------------------------------
# T39: a bought female's quarantine course is dated after her release
# ---------------------------------------------------------------------------
async def test_a_bought_females_course_is_dated_once_she_is_released(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T39. A bought female's ET course of 4 and 25 March 2027 is recorded in
    batch quarantine (no dam on the farm: not a grower there, so neither dose
    is dated). Released to FOUNDATION, her date is derived from her live
    doses in her group now: 25 Mar + 4 months, 1 Jul 2027, and July's ET
    booster and repeat round lists her."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    bought = await goat(
        client,
        headers,
        "BOUGHT",
        sex="F",
        born=D(2026, 3, 1),
        bucket="QUARANTINE",
        moved_on=D(2027, 3, 1),
    )
    await dose(farm_id, bought, ET, D(2027, 3, 4))
    await dose(farm_id, bought, ET, D(2027, 3, 25))
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id)
    assert inputs.group_now(bought) is None
    assert inputs.repeat_of(ET, bought, D(2027, 4, 1)) is None
    await hrd.set_bucket(bought, "FOUNDATION", moved_on=D(2027, 4, 15))
    await sweep(monkeypatch, farm_id, D(2027, 7, 1))
    july = await young_round(farm_id, BOOSTER, [ET], D(2027, 7, 1))
    assert bought in await targets(july)
    await close(july)
    async with get_sessionmaker()() as db:
        repeat = (await load_dated_repeat_inputs(db, farm_id)).repeat_of(ET, bought, D(2027, 7, 1))
    assert repeat is not None and (repeat.group, repeat.due) == ("grower", D(2027, 7, 1))


async def test_every_stamped_record_is_live_and_farm_scoped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T50 (tenancy). Two farms with the same history: the loader of farm A
    holds only farm A's animals, and farm B's records never date farm A's."""
    pin(monkeypatch, D(2026, 12, 20))
    headers_a, farm_a = await farm(client)
    headers_b, farm_b = await second_farm(client)
    male_a = await goat(client, headers_a, "TEN-A", sex="M", born=D(2026, 7, 1))
    male_b = await goat(client, headers_b, "TEN-B", sex="M", born=D(2026, 7, 1))
    for farm_id, male in ((farm_a, male_a), (farm_b, male_b)):
        await dose(farm_id, male, ET, D(2026, 9, 1))
    assert dated(await record(client, headers_a, male_a, D(2026, 10, 1)))[0] == "2027-01-01"
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_a)
        assert inputs.animal_ids == [male_a]
        assert set(inputs.repeats(ET, D(2026, 12, 20))) == {male_a}
        other = (
            await db.execute(select(HealthEvent).where(HealthEvent.animal_id == male_b))
        ).scalars()
        assert all(row.next_due_date is None for row in other)
    # Farm B cannot record for farm A's animal.
    refused = await client.post(
        "/api/health/events",
        json={"scope": "animal", "animal_id": male_a, "date": "2026-12-15", **ET_RECORD},
        headers=headers_b,
    )
    assert refused.status_code in (400, 404, 422), refused.text


# ---------------------------------------------------------------------------
# T22: the one-animal check and the pen review show the date beforehand
# ---------------------------------------------------------------------------
async def test_the_checks_show_the_protocol_date_the_record_would_store(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T22 (must fail before this fix: no such field). GET et-repeat-check
    for a meat male before his ET booster returns the date the record would
    store (1 Jan 2027, 3 months, finisher, basis course); none for a lone
    first dose or a breeding male. An unlinked pen review of an ET record
    lists each animal it would date; an FMD review lists none. A hand-typed
    protocol authority is accepted and read as the protocol's (R15)."""
    pin(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "CHK-M", sex="M", born=D(2026, 7, 1))
    lone = await goat(client, headers, "CHK-L", sex="M", born=D(2026, 7, 1))
    buck = await goat(client, headers, "CHK-B", sex="M", born=D(2024, 1, 1), bucket="BREEDING")
    for animal_id in (male, buck):
        await dose(farm_id, animal_id, ET, D(2026, 9, 1))

    async def check(animal_id: int, on: date) -> JsonObject:
        response = await client.get(
            "/api/health/events/et-repeat-check",
            params={
                "animal_id": animal_id,
                "on": on.isoformat(),
                "schedule_template_name": ET,
                "disease_target": ET,
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body: JsonObject = response.json()
        return body

    found = await check(male, D(2026, 10, 1))
    assert found["gives_et"] is True
    assert found["protocol_next_due"] == {
        "animal_id": male,
        "animal_tag": "CHK-M",
        "next_due_date": "2027-01-01",
        "group": "finisher",
        "authority": ET_FINISHER_NEXT_DUE_AUTHORITY,
        "basis": "course",
        "months": 3,
        "age_months": None,
    }
    assert (await check(lone, D(2026, 10, 1)))["protocol_next_due"] is None
    assert (await check(buck, D(2026, 10, 1)))["protocol_next_due"] is None

    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "repeat_check": {
                "type": "VACCINE",
                "product_name": "Raksha ET",
                "date": "2026-12-20",
            },
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert [
        (row["animal_id"], row["next_due_date"], row["basis"])
        for row in review.json()["protocol_next_dues"]
    ] == [(male, "2027-03-01", "course")]
    fmd_review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "repeat_check": {
                "type": "VACCINE",
                "product_name": "Raksha FMD",
                "date": "2026-12-20",
            },
        },
        headers=headers,
    )
    assert fmd_review.status_code == 200, fmd_review.text
    assert fmd_review.json()["protocol_next_dues"] == []

    typed = await record(
        client,
        headers,
        male,
        D(2026, 10, 1),
        next_due_date="2027-01-01",
        next_due_authority=ET_FINISHER_NEXT_DUE_AUTHORITY,
    )
    assert dated(typed) == ("2027-01-01", ET_FINISHER_NEXT_DUE_AUTHORITY)
    async with get_sessionmaker()() as db:
        repeat = (await load_dated_repeat_inputs(db, farm_id)).repeat_of(ET, male, D(2026, 10, 1))
    assert repeat is not None and (repeat.kind, repeat.stamped) == ("protocol", True)


# ---------------------------------------------------------------------------
# T58 (REQ-27, R33): FMD less than a week from an ET record, a warning only
# ---------------------------------------------------------------------------
async def test_an_et_record_near_an_fmd_dose_warns_and_still_saves(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T58 (must fail before this fix: no such field). A goat given FMD on
    17 Dec 2026 is about to get ET on 20 Dec: the one-animal check and the
    pen review name her FMD dose (less than 7 days away; the deferral rule
    only keeps FMD a week after ET, never this order). A goat whose FMD was
    a week before (13 Dec) is not named. The ET record saves, unrefused."""
    pin(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    near = await goat(client, headers, "FMD-NEAR", sex="F", born=D(2025, 1, 1))
    far = await goat(client, headers, "FMD-FAR", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, near, "FMD", D(2026, 12, 17))
    await dose(farm_id, far, "FMD", D(2026, 12, 13))
    check = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": near, "on": "2026-12-20", "schedule_template_name": ET},
        headers=headers,
    )
    assert check.status_code == 200, check.text
    assert check.json()["fmd_doses_near"] == [
        {"animal_id": near, "animal_tag": "FMD-NEAR", "date": "2026-12-17"}
    ]
    far_check = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": far, "on": "2026-12-20", "schedule_template_name": ET},
        headers=headers,
    )
    assert far_check.json()["fmd_doses_near"] == []
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FEMALE_KIDS",
            "repeat_check": {"type": "VACCINE", "product_name": "Raksha ET", "date": "2026-12-20"},
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["fmd_doses_near"] == [
        {"animal_id": near, "animal_tag": "FMD-NEAR", "date": "2026-12-17"}
    ]
    saved = await record(client, headers, near, D(2026, 12, 20))
    assert saved["animal_id"] == near
