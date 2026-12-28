"""kidding-litter-and-colostrum: independent verification (tester, round 1).

Written from the owner's research register of 18 December 2026 (Q4, Q6,
H06-PARTIAL, Q14 and LITTER-CHECKS) and the cluster's SPEC, not from the
implementer's tests. It aims at what those leave open:

* the edges of the dam's BOOSTED rule (the one-year priming horizon measured
  on EKD-44, a kidding with no expected date, a dose after the kidding, a
  late kidder 14-56 days after her dose) and of the course-complete rule;
* both pre-kidding ET + TT duties recorded through the API: ET and tetanus
  BOOSTED, the suckled kid protected, the rejected kid not;
* a bought doe whose quarantine day-20 ET + Tetanus came days before she
  kidded: a lone dose, so she owes her second at the first 1st/15th session
  from kidding + 14, and her kid gets ET at 7 days old;
* the quarantine booster duty on the day the batch's release is due;
* which doses answer which kidding duty (a tetanus dose never closes a kid's
  early ET; an ET-only dose never closes the dam's tetanus; a dose dated
  before the kidding never closes the dam's owed dose), and a kid's duty
  leaves the board when the kid dies;
* a kid of an unprotected dam born on the 2nd: its booster is asked by the
  month-after-next's booster round, and the 2-month ET round leaves it out
  while it lists a protected kid born the same day;
* the coccidiosis problem window at its 46-day edges, this year and next,
  with two confirmations, a check already done, another farm, and a replay;
* the long-tag titles and the kidding list's read path.

Verification round 2 (tester) appends a section at the end, aimed at the
round-1 repair: the reviewer's own litters end to end, the case litter's
3-week boundary, a corrected confirmation date, a next-year litter with a case
of its own, a check left open past 6 weeks; a kid's early ET from a
product-only record on its own page and from one mixed whole-pen record
(twins with and without a dose, a protected kid, an unprotected kid of a
BOOSTED dam), that pen entry's void; and the dam's tetanus follow-up after an
ET-only answer (a replay, the ET + TT vial that closes it, the quiet period).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.api.health import QUARANTINE_PEN_VACCINE_DETAIL
from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, KiddingRecord, Task, VaccineTemplate
from app.services.health import (
    ET_FINISHER_NEXT_DUE_AUTHORITY,
    KID_EARLY_ET_BOOSTER_KEY,
    KID_EARLY_ET_KEY,
    KID_EARLY_ET_NEXT_DUE_AUTHORITY,
    POST_KIDDING_ET_TT_KEY,
    POST_KIDDING_TT_KEY,
    template_names_for_task,
    vaccination_schedule_for_animal,
)
from app.services.kidding import (
    KID_COCCIDIOSIS_CHECK_KEY,
    KID_ET_UNPROTECTED_DAM_DAY,
    KID_WEANING_PARASITE_CHECK_KEY,
    coccidiosis_check_title,
)
from app.services.vaccine_course import (
    course_complete_at_kidding,
    dam_boosted,
    next_vaccination_session,
)
from app.services.young_stock import POSTPARTUM_VACCINE_DELAY_DAYS
from app.utils import today

from .business_day import pin_business_day
from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import post_vaccine_answering
from .test_breeding_01_independent import buy_batch, pregnancy, tasks_of_batch
from .test_cadence import age_farm_creation, run_ensure
from .test_hfu_08_independent import BOOSTER_KEY, FIRST_DOSE_KEY, month_round_targets
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"
MAX_TITLE = 200


def iso(day: date) -> str:
    return day.isoformat()


# ---------------------------------------------------------------------------
# Helpers (own copies: this file must not lean on the implementer's module)
# ---------------------------------------------------------------------------
async def parent(
    client: httpx.AsyncClient, headers: Headers, tag: str, *, sex: str, born: date
) -> JsonObject:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            "current_bucket": "BREEDING" if sex == "M" else "FOUNDATION",
            "date_of_birth": iso(born),
            "historical_import_reason": "kidding-litter-and-colostrum independent fixture",
            "weight_kg": 33.0 if sex == "M" else 29.0,
            "weight_date": iso(born + timedelta(days=400)),
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def confirmed_pregnancy(
    client: httpx.AsyncClient, headers: Headers, tag: str, bred: date
) -> tuple[int, JsonObject]:
    """A doe served on ``bred`` and scanned pregnant: (doe id, breeding record)."""
    born = bred - timedelta(days=900)
    doe = await parent(client, headers, tag, sex="F", born=born)
    buck = await parent(client, headers, f"{tag[:40]}-BUCK", sex="M", born=born)
    resp = await client.post(
        "/api/breeding",
        json={"doe_id": doe["id"], "buck_id": buck["id"], "breeding_date": iso(bred)},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    breeding_id = json_int(json_object(resp.json())["id"])
    detail = json_object((await client.get(f"/api/breeding/{breeding_id}", headers=headers)).json())
    scan = await client.post(
        f"/api/breeding/{breeding_id}/ultrasound",
        json={"pregnant": True, "kid_count": 2, "date": detail["ultrasound_date"]},
        headers=headers,
    )
    assert scan.status_code == 200, scan.text
    record = json_object((await client.get(f"/api/breeding/{breeding_id}", headers=headers)).json())
    return json_int(doe["id"]), record


async def deliver(
    client: httpx.AsyncClient,
    headers: Headers,
    breeding_id: object,
    on: date,
    kids: list[dict[str, Any]],
) -> JsonObject:
    resp = await client.post(
        "/api/kidding",
        json={"breeding_record_id": breeding_id, "date": iso(on), "ease": "NORMAL", "kids": kids},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


def kids_in(kidding: JsonObject) -> list[JsonObject]:
    return json_objects(kidding["kids"])


async def seed_vaccine(farm_id: int, animal_id: int, template_name: str, on: date) -> None:
    """A recorded, template-linked dose (a round, a camp, a seller's record)."""
    from app.models import HealthEvent, VaccineTemplate

    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
        ).scalar_one()
        db.add(
            HealthEvent(
                farm_id=farm_id,
                animal_id=animal_id,
                date=on,
                type="VACCINE",
                disease_target=template_name,
                schedule_template_name=template.name,
                schedule_template_id=template.id,
            )
        )
        await db.commit()


async def duties(farm_id: int, title_key: str, *, status: str | None = "PENDING") -> list[Task]:
    async with get_sessionmaker()() as db:
        stmt = select(Task).where(Task.farm_id == farm_id, Task.title_key == title_key)
        if status is not None:
            stmt = stmt.where(Task.status == status)
        return list((await db.execute(stmt.order_by(Task.due_date, Task.id))).scalars())


async def task_by_id(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def vaccinate(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    *,
    given_anyway: Mapping[int, Collection[str]] | None = None,
    **fields: Any,
) -> httpx.Response:
    """A one-goat VACCINE record. herd-round-deferrals-and-spacing repair 1
    (RI9): a deferral refusal is answered only at a call that documents the
    goat and the reason (``given_anyway``, e.g. QUIET_PERIOD for a dam dosed
    between EKD-13 and kidding + 13); any other refusal fails the test."""
    payload: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": "VACCINE",
        "date": iso(on),
    } | fields
    if "vaccine_deferral_given_ids" in payload:
        return await client.post("/api/health/events", json=payload, headers=headers)
    return await post_vaccine_answering(client, headers, payload, given_anyway=given_anyway or {})


# ---------------------------------------------------------------------------
# The rules as pure functions: the edges the register's values set
# ---------------------------------------------------------------------------
EKD = date(2027, 3, 1)
EKD_44 = EKD - timedelta(days=44)
HORIZON = EKD_44 - timedelta(days=365)  # the oldest an earlier dose may be


@pytest.mark.parametrize(
    ("earlier", "boosted"),
    [
        # The earlier dose given exactly 365 days before EKD-44 still primes.
        (HORIZON, True),
        # One day older: a lapsed record, so the window dose primes her again.
        (HORIZON - timedelta(days=1), False),
    ],
)
def test_a_window_dose_boosts_only_after_a_dose_within_a_year_of_ekd_minus_44(
    earlier: date, boosted: bool
) -> None:
    window_dose = EKD - timedelta(days=30)
    assert (
        dam_boosted([earlier, window_dose], kidding_date=EKD, expected_kidding_date=EKD) is boosted
    )


KIDDED = date(2027, 6, 20)


@pytest.mark.parametrize(
    ("days_before_kidding", "boosted"),
    [(56, True), (57, False), (14, True), (13, False), (30, True)],
)
def test_with_no_expected_date_only_14_to_56_days_before_the_kidding_count(
    days_before_kidding: int, boosted: bool
) -> None:
    doses = [KIDDED - timedelta(days=200), KIDDED - timedelta(days=days_before_kidding)]
    assert dam_boosted(doses, kidding_date=KIDDED, expected_kidding_date=None) is boosted


def test_a_dose_given_after_she_kidded_never_boosts_her_or_completes_her_course() -> None:
    """An early kidder (30 days before her expected date): a dose dated 20
    days before EKD lies in EKD-44..EKD-14 but came 10 days after she kidded."""
    kidded = EKD - timedelta(days=30)
    after = EKD - timedelta(days=20)
    assert not dam_boosted(
        [EKD - timedelta(days=200), after], kidding_date=kidded, expected_kidding_date=EKD
    )
    assert not course_complete_at_kidding(
        [EKD - timedelta(days=70), after], kidding_date=kidded, expected_kidding_date=EKD
    )


@pytest.mark.parametrize(
    ("doses", "complete"),
    [
        # Primed on EKD-44: the latest dose exactly a year before it.
        ([HORIZON - timedelta(days=20), HORIZON], True),
        # Both doses older than that: a lapsed record.
        ([HORIZON - timedelta(days=21), HORIZON - timedelta(days=1)], False),
        # The 14-day least gap of a course, and 13 days (one dose).
        ([EKD - timedelta(days=100), EKD - timedelta(days=86)], True),
        ([EKD - timedelta(days=100), EKD - timedelta(days=87)], False),
        # Dose 1 within a year of EKD-44 and her window dose complete a course;
        # a dose 1 a day older does not.
        ([HORIZON, EKD - timedelta(days=30)], True),
        ([HORIZON - timedelta(days=1), EKD - timedelta(days=30)], False),
    ],
)
def test_the_course_complete_rule_at_its_edges(doses: list[date], complete: bool) -> None:
    assert (
        course_complete_at_kidding(doses, kidding_date=EKD, expected_kidding_date=EKD) is complete
    )


@pytest.mark.parametrize(
    ("kidding", "session"),
    [
        (date(2027, 3, 1), date(2027, 3, 15)),
        (date(2027, 3, 2), date(2027, 4, 1)),
        (date(2027, 2, 15), date(2027, 3, 1)),
        (date(2028, 2, 15), date(2028, 3, 1)),
        (date(2027, 12, 18), date(2028, 1, 1)),
        (date(2027, 1, 31), date(2027, 2, 15)),
    ],
)
def test_a_dose_owed_after_kidding_is_due_at_the_first_session_from_kidding_plus_14(
    kidding: date, session: date
) -> None:
    owed = next_vaccination_session(kidding + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS))
    assert owed == session
    assert owed.day in (1, 15)
    assert owed >= kidding + timedelta(days=14)


# ---------------------------------------------------------------------------
# Q4: the dam's status from doses recorded through her pre-kidding duties
# ---------------------------------------------------------------------------
async def test_both_pre_kidding_duties_done_boost_et_and_tetanus_and_protect_the_suckled_kid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A doe with no earlier dose has her pre-kidding ET + TT and its booster
    recorded through the two duties (15 days apart, both in EKD-44..EKD-14):
    the booster completes her course in the window, so she is BOOSTED for ET
    and tetanus. Her kid that had colostrum within 2 h is protected; the one
    she rejected is not and gets ET at 7 days old. Her course is complete:
    she owes nothing after kidding."""
    kidding_day = pin_business_day(monkeypatch, date(2027, 3, 1))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await confirmed_pregnancy(
        client, headers, "IND-PK", kidding_day - timedelta(days=150)
    )
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    async with get_sessionmaker()() as db:
        pre_kidding = list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.breeding_record_id == br["id"],
                        Task.title_key.in_(["pre_kidding_vaccine", "pre_kidding_vaccine_booster"]),
                    )
                    .order_by(Task.due_date)
                )
            ).scalars()
        )
    assert len(pre_kidding) == 2
    for index, duty in enumerate(pre_kidding):
        resp = await vaccinate(
            client,
            headers,
            doe,
            duty.due_date,
            task_id=duty.id,
            disease_target="ET + TT",
            product_name=f"Raksha ET + TT lot {index}",
        )
        assert resp.status_code == 201, resp.text
    kidding = await deliver(
        client,
        headers,
        br["id"],
        ekd,
        [
            {"sex": "F", "colostrum_within_2h": True},
            {"sex": "M", "colostrum_within_2h": True, "dam_rejected": True},
        ],
    )
    assert (kidding["dam_et_status"], kidding["dam_tt_status"]) == ("BOOSTED", "BOOSTED")
    suckled, rejected = kids_in(kidding)
    assert (suckled["colostral_et_protected"], rejected["colostral_et_protected"]) == (True, False)
    early = await duties(farm_id, KID_EARLY_ET_KEY)
    assert [task.animal_id for task in early] == [rejected["animal_id"]]
    assert early[0].due_date == ekd + timedelta(days=KID_ET_UNPROTECTED_DAM_DAY)
    assert await duties(farm_id, POST_KIDDING_ET_TT_KEY) == []
    assert await duties(farm_id, POST_KIDDING_TT_KEY) == []


@pytest.mark.parametrize(("kidded_after_ekd", "boosted"), [(10, True), (5, False)])
async def test_a_late_kidder_is_boosted_by_a_dose_14_to_56_days_before_she_kidded(
    client: httpx.AsyncClient, kidded_after_ekd: int, boosted: bool
) -> None:
    """A primed doe dosed 8 days before her expected date (past EKD-14, so
    outside its window) kids late: 10 days after EKD puts the dose 18 days
    before the kidding, in the 14-56-day window, and she is BOOSTED; 5 days
    after EKD puts it 13 days before, and she is not (her kid then gets ET at
    7 days old)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    kidding_day = today()
    doe, br = await confirmed_pregnancy(
        client, headers, "IND-LATE", kidding_day - timedelta(days=150 + kidded_after_ekd)
    )
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    assert (kidding_day - ekd).days == kidded_after_ekd
    await seed_vaccine(farm_id, doe, ET, ekd - timedelta(days=200))
    await seed_vaccine(farm_id, doe, PRE_KIDDING, ekd - timedelta(days=8))
    kidding = await deliver(
        client, headers, br["id"], kidding_day, [{"sex": "F", "colostrum_within_2h": True}]
    )
    assert kidding["dam_et_status"] == ("BOOSTED" if boosted else "NOT_BOOSTED")
    (kid,) = kids_in(kidding)
    assert kid["colostral_et_protected"] is boosted
    assert len(await duties(farm_id, KID_EARLY_ET_KEY)) == (0 if boosted else 1)
    # Primed (two doses 14+ days apart, the latest within a year of EKD-44)
    # either way: nothing is owed after kidding.
    assert await duties(farm_id, POST_KIDDING_ET_TT_KEY) == []


# ---------------------------------------------------------------------------
# Q14 / Q4: a bought doe whose day-20 dose came days before she kidded
# ---------------------------------------------------------------------------
BOUGHT = date(2027, 2, 1)


async def batch_dose(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, duty: Task, **fields: Any
) -> None:
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "task_id": duty.id,
            # herd-round-deferrals-and-spacing: reviewed on the day it is
            # recorded, as the writer judges the deferrals.
            "event_date": iso(duty.due_date),
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    given = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": preview.json()["target_animal_ids"],
            "type": "VACCINE",
            "product_name": "Raksha ET + TT",
            "task_id": duty.id,
            "date": iso(duty.due_date),
        }
        | fields,
        headers=headers,
    )
    assert given.status_code == 201, given.text


async def test_a_bought_doe_whose_day_20_dose_came_before_she_kidded_owes_her_second_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q14 and Q4: her only ET + TT is the batch's day-4 dose 1, 22
    days before she kidded on quarantine day 26: a lone dose, so she is
    NOT_BOOSTED for ET and tetanus, her kid (colostrum within 2 h or not) gets
    ET at 7 days old, and she owes her second dose, one ET + TT, at the first
    1st/15th session from kidding + 14 (15 March 2027). The batch's day-25
    booster falls in her quiet period, so it will not dose her: this one is
    hers. quarantine-v2 round A, repair 1 re-baseline (S1, INV8): v1's day-20
    ET + Tetanus came 5 days before she kidded."""
    pin_business_day(monkeypatch, BOUGHT)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id, (dam,) = await buy_batch(client, headers, BOUGHT)
    body = await pregnancy(client, headers, dam, BOUGHT - timedelta(days=120), BOUGHT)
    (dose_1,) = [
        task for task in await tasks_of_batch(batch_id) if task.title_key == "quarantine_et_dose1"
    ]
    pin_business_day(monkeypatch, dose_1.due_date)
    await batch_dose(client, headers, batch_id, dose_1, et_repeat_acknowledged=True)
    kidded = pin_business_day(monkeypatch, BOUGHT + timedelta(days=25))
    kidding = await deliver(
        client, headers, body["id"], kidded, [{"sex": "F", "colostrum_within_2h": True}]
    )
    assert (kidding["dam_et_status"], kidding["dam_tt_status"]) == ("NOT_BOOSTED", "NOT_BOOSTED")
    (kid,) = kids_in(kidding)
    assert kid["colostral_et_protected"] is False
    (early,) = await duties(farm_id, KID_EARLY_ET_KEY)
    assert early.animal_id == kid["animal_id"]
    (owed,) = await duties(farm_id, POST_KIDDING_ET_TT_KEY)
    assert (owed.animal_id, owed.due_date) == (dam, date(2027, 3, 15))
    assert owed.breeding_record_id == body["id"]
    assert await duties(farm_id, POST_KIDDING_TT_KEY) == []


@pytest.mark.parametrize(("kidded_day", "booster_duty"), [(8, True), (9, False)])
async def test_the_quarantine_booster_duty_stops_on_the_day_the_release_is_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, kidded_day: int, booster_duty: bool
) -> None:
    """The batch's release is due on quarantine day 45 (17 March 2027). A kid
    born 8 days after purchase has its day-7 ET on 16 February and its booster
    dated 16 March, the day before the release: a booster duty of its own on
    that date. Born a day later, its booster falls on the release day itself:
    the monthly booster round asks for it, as for any kid."""
    pin_business_day(monkeypatch, BOUGHT)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id, (dam,) = await buy_batch(client, headers, BOUGHT)
    release = [task for task in await tasks_of_batch(batch_id) if task.category == "BUCKET_MOVE"]
    assert [task.due_date for task in release] == [date(2027, 3, 17)]
    body = await pregnancy(client, headers, dam, BOUGHT - timedelta(days=120), BOUGHT)
    born = pin_business_day(monkeypatch, BOUGHT + timedelta(days=kidded_day))
    kidding = await deliver(client, headers, body["id"], born, [{"sex": "M"}])
    (kid,) = kids_in(kidding)
    kid_id = json_int(kid["animal_id"])
    (early,) = await duties(farm_id, KID_EARLY_ET_KEY)
    assert early.animal_id == kid_id
    pin_business_day(monkeypatch, early.due_date)
    resp = await vaccinate(
        client, headers, kid_id, early.due_date, task_id=early.id, disease_target="ET"
    )
    assert resp.status_code == 201, resp.text
    (event,) = json_objects(resp.json())
    booster_on = early.due_date + timedelta(days=28)
    assert event["next_due_date"] == iso(booster_on)
    boosters = await duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    if booster_duty:
        (booster,) = boosters
        assert (booster.animal_id, booster.due_date) == (kid_id, booster_on)
        assert booster.breeding_record_id == body["id"]
    else:
        assert boosters == []


async def test_a_blank_target_on_the_kids_duty_still_records_et_with_its_dated_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A form that sends the kid's early ET with no disease target (the
    tablet's blank box): the duty names the vaccine, so the record is an ET
    dose, and its booster is dated 28 days later on the farm protocol."""
    born = pin_business_day(monkeypatch, date(2027, 2, 20))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _doe, br = await confirmed_pregnancy(client, headers, "IND-BLANK", born - timedelta(days=150))
    kidding = await deliver(client, headers, br["id"], born, [{"sex": "F"}])
    (kid,) = kids_in(kidding)
    (early,) = await duties(farm_id, KID_EARLY_ET_KEY)
    pin_business_day(monkeypatch, early.due_date)
    resp = await vaccinate(
        client, headers, json_int(kid["animal_id"]), early.due_date, task_id=early.id
    )
    assert resp.status_code == 201, resp.text
    (event,) = json_objects(resp.json())
    assert event["schedule_template_name"] == ET
    assert event["disease_target"] == ET
    assert event["next_due_date"] == iso(early.due_date + timedelta(days=28))
    assert event["next_due_authority"] == "Farm protocol: dam not protected"
    assert (await task_by_id(early.id)).status == "DONE"


async def test_a_vet_dated_booster_on_the_kids_duty_is_kept_and_dates_its_quarantine_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The vet sets the booster 30 days after the kid's early ET, on their
    own authority: the record keeps that date and authority (the server's
    28-day default never overwrites a date the form gave), and the kid, still
    in quarantine on that date, gets its booster duty on it."""
    pin_business_day(monkeypatch, BOUGHT)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _batch, (dam,) = await buy_batch(client, headers, BOUGHT)
    body = await pregnancy(client, headers, dam, BOUGHT - timedelta(days=120), BOUGHT)
    born = pin_business_day(monkeypatch, BOUGHT + timedelta(days=2))
    kidding = await deliver(client, headers, body["id"], born, [{"sex": "F"}])
    (kid,) = kids_in(kidding)
    kid_id = json_int(kid["animal_id"])
    (early,) = await duties(farm_id, KID_EARLY_ET_KEY)
    pin_business_day(monkeypatch, early.due_date)
    vet_date = early.due_date + timedelta(days=30)
    resp = await vaccinate(
        client,
        headers,
        kid_id,
        early.due_date,
        task_id=early.id,
        disease_target="ET",
        next_due_date=iso(vet_date),
        next_due_authority="Dr Rao, farm vet",
        schedule_template_name=ET,
    )
    assert resp.status_code == 201, resp.text
    (event,) = json_objects(resp.json())
    assert (event["next_due_date"], event["next_due_authority"]) == (
        iso(vet_date),
        "Dr Rao, farm vet",
    )
    (booster,) = await duties(farm_id, KID_EARLY_ET_BOOSTER_KEY)
    assert (booster.animal_id, booster.due_date) == (kid_id, vet_date)


async def test_an_unvaccinated_doe_given_et_only_in_her_window_owes_et_tt_not_tetanus_alone(
    client: httpx.AsyncClient,
) -> None:
    """H06-PARTIAL with an unprimed doe: her only dose, an ET-only vial 30
    days before kidding, is dose 1 of her course (NOT_BOOSTED). She owes her
    second dose as one ET + TT after kidding, which gives the tetanus too: no
    separate tetanus duty."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await confirmed_pregnancy(
        client, headers, "IND-UNP-ET", today() - timedelta(days=150)
    )
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await seed_vaccine(farm_id, doe, ET, ekd - timedelta(days=30))
    kidding = await deliver(
        client, headers, br["id"], ekd, [{"sex": "M", "colostrum_within_2h": True}]
    )
    assert (kidding["dam_et_status"], kidding["dam_tt_status"]) == ("NOT_BOOSTED", "NOT_BOOSTED")
    (owed,) = await duties(farm_id, POST_KIDDING_ET_TT_KEY)
    assert owed.animal_id == doe
    assert await duties(farm_id, POST_KIDDING_TT_KEY) == []
    assert len(await duties(farm_id, KID_EARLY_ET_KEY)) == 1


async def test_a_litter_that_died_after_birth_starts_the_udder_checks_after_the_last_death(
    client: httpx.AsyncClient,
) -> None:
    """Both live-born kids died, 1 and 3 days after the kidding: no kid
    suckles her from the last death, so her 14 daily udder checks run from the
    day after it. No kid of hers gets a day-7 ET."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await confirmed_pregnancy(client, headers, "IND-DIED", today() - timedelta(days=155))
    kidded = today() - timedelta(days=5)
    await deliver(
        client,
        headers,
        br["id"],
        kidded,
        [
            {
                "sex": "F",
                "status": "DIED",
                "mortality_reported_at": iso(kidded + timedelta(days=1)),
            },
            {
                "sex": "M",
                "status": "DIED",
                "mortality_reported_at": iso(kidded + timedelta(days=3)),
            },
        ],
    )
    checks = await duties(farm_id, "dry_off_udder_check")
    last_death = kidded + timedelta(days=3)
    assert [task.due_date for task in checks] == [
        last_death + timedelta(days=day) for day in range(1, 15)
    ]
    assert {task.animal_id for task in checks} == {doe}
    assert await duties(farm_id, KID_EARLY_ET_KEY) == []


# ---------------------------------------------------------------------------
# Which dose answers which kidding duty
# ---------------------------------------------------------------------------
async def test_a_tetanus_dose_never_closes_a_kids_early_et_and_its_death_takes_it_off_the_board(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _doe, br = await confirmed_pregnancy(
        client, headers, "IND-TT-KID", today() - timedelta(days=160)
    )
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    kidding = await deliver(client, headers, br["id"], ekd, [{"sex": "F"}, {"sex": "M"}])
    first, second = (json_int(kid["animal_id"]) for kid in kids_in(kidding))
    resp = await vaccinate(
        client,
        headers,
        first,
        ekd + timedelta(days=7),
        schedule_template_name=TT,
        disease_target=TT,
        product_name="Tetanus toxoid",
    )
    assert resp.status_code == 201, resp.text
    early = {task.animal_id: task for task in await duties(farm_id, KID_EARLY_ET_KEY)}
    assert set(early) == {first, second}
    died = await client.post(
        f"/api/animals/{second}/status",
        json={"new_status": "DEAD", "date": iso(today()), "mortality_cause": "UNKNOWN"},
        headers=headers,
    )
    assert died.status_code == 200, died.text
    assert (await task_by_id(early[second].id)).status == "SKIPPED"
    assert (await task_by_id(early[first].id)).status == "PENDING"


async def primed_doe_with_et_only_window_dose(
    client: httpx.AsyncClient, headers: Headers, tag: str
) -> tuple[int, int, date]:
    """H06-PARTIAL: a primed doe given an ET-only vial in her window while her
    pre-kidding ET + TT duties stay open: (farm id, doe id, kidding day)."""
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await confirmed_pregnancy(client, headers, tag, today() - timedelta(days=180))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await seed_vaccine(farm_id, doe, ET, ekd - timedelta(days=250))
    await seed_vaccine(farm_id, doe, ET, ekd - timedelta(days=30))
    kidding = await deliver(
        client, headers, br["id"], ekd, [{"sex": "F", "colostrum_within_2h": True}]
    )
    assert (kidding["dam_et_status"], kidding["dam_tt_status"]) == ("BOOSTED", "NOT_BOOSTED")
    return farm_id, doe, ekd


async def test_the_dams_tetanus_after_kidding_closes_on_a_tetanus_dose_only(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id, doe, kidded = await primed_doe_with_et_only_window_dose(client, headers, "IND-H06")
    (owed,) = await duties(farm_id, POST_KIDDING_TT_KEY)
    assert owed.due_date == next_vaccination_session(kidded + timedelta(days=14))
    # An ET-only dose after the kidding gives no tetanus: still owed.
    resp = await vaccinate(
        client,
        headers,
        doe,
        kidded + timedelta(days=20),
        schedule_template_name=ET,
        disease_target=ET,
        product_name="Raksha ET",
    )
    assert resp.status_code == 201, resp.text
    assert (await task_by_id(owed.id)).status == "PENDING"
    # Tetanus toxoid answers it.
    resp = await vaccinate(
        client,
        headers,
        doe,
        kidded + timedelta(days=22),
        schedule_template_name=TT,
        disease_target=TT,
        product_name="Tetanus toxoid",
    )
    assert resp.status_code == 201, resp.text
    closed = await task_by_id(owed.id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)


async def test_a_dose_dated_before_the_kidding_never_answers_the_dams_owed_et_tt(
    client: httpx.AsyncClient,
) -> None:
    """An unvaccinated doe owes ET + TT after kidding. A dose entered later but
    dated the day before she kidded is no dose after the kidding: the duty
    stays. One dated after the kidding answers it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await confirmed_pregnancy(client, headers, "IND-OWED", today() - timedelta(days=175))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await deliver(client, headers, br["id"], ekd, [{"sex": "M"}])
    (owed,) = await duties(farm_id, POST_KIDDING_ET_TT_KEY)
    # EKD - 1: inside her quiet period from EKD - 13 (QUIET_PERIOD).
    resp = await vaccinate(
        client,
        headers,
        doe,
        ekd - timedelta(days=1),
        given_anyway={doe: {"QUIET_PERIOD"}},
        disease_target="ET + TT",
        schedule_template_name=ET,
        product_name="Raksha ET + TT (late entry)",
    )
    assert resp.status_code == 201, resp.text
    assert (await task_by_id(owed.id)).status == "PENDING"
    resp = await vaccinate(
        client,
        headers,
        doe,
        ekd + timedelta(days=15),
        disease_target="ET + TT",
        schedule_template_name=ET,
        product_name="Raksha ET + TT",
        et_repeat_acknowledged=True,
    )
    assert resp.status_code == 201, resp.text
    assert (await task_by_id(owed.id)).status == "DONE"


# ---------------------------------------------------------------------------
# Q6: an unprotected kid born on the 2nd, through the monthly rounds
# ---------------------------------------------------------------------------
async def test_a_kid_born_on_the_2nd_gets_its_booster_from_the_month_after_next(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two litters born 2 February 2027: one of a doe with no ET dose (kid
    unprotected), one of a BOOSTED doe whose kid had colostrum (protected).
    The unprotected kid's day-7 ET (9 February, ET only) is dated a booster on
    9 March, after the March round's 7-day lead: the March booster round
    leaves it out and April's asks for it. The 2-month ET round in April (the
    kids are 2 months old on 2 April) lists the protected kid only."""
    born = pin_business_day(monkeypatch, date(2027, 2, 2))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    kid_of: dict[str, int] = {}
    for tag, vaccinated in (("IND-R-UNP", False), ("IND-R-PRO", True)):
        doe, br = await confirmed_pregnancy(client, headers, tag, born - timedelta(days=150))
        if vaccinated:
            await seed_vaccine(farm_id, doe, ET, born - timedelta(days=210))
            await seed_vaccine(farm_id, doe, PRE_KIDDING, born - timedelta(days=30))
        kidding = await deliver(
            client, headers, br["id"], born, [{"sex": "M", "colostrum_within_2h": True}]
        )
        (kid,) = kids_in(kidding)
        assert kid["colostral_et_protected"] is vaccinated
        kid_of[tag] = json_int(kid["animal_id"])
    (early,) = await duties(farm_id, KID_EARLY_ET_KEY)
    assert early.animal_id == kid_of["IND-R-UNP"]
    day_7 = pin_business_day(monkeypatch, date(2027, 2, 9))
    resp = await vaccinate(
        client,
        headers,
        kid_of["IND-R-UNP"],
        day_7,
        task_id=early.id,
        disease_target="ET",
        product_name="Raksha ET",
    )
    assert resp.status_code == 201, resp.text
    (event,) = json_objects(resp.json())
    assert event["next_due_date"] == "2027-03-09"

    march = pin_business_day(monkeypatch, date(2027, 3, 1))
    await run_ensure(farm_id)
    assert kid_of["IND-R-UNP"] not in await month_round_targets(farm_id, BOOSTER_KEY, [ET], march)
    april = pin_business_day(monkeypatch, date(2027, 4, 1))
    await run_ensure(farm_id)
    assert kid_of["IND-R-UNP"] in await month_round_targets(farm_id, BOOSTER_KEY, [ET], april)
    first_dose = await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], april)
    assert kid_of["IND-R-PRO"] in first_dose
    assert kid_of["IND-R-UNP"] not in first_dose


# ---------------------------------------------------------------------------
# LITTER-CHECKS: the problem window at its edges
# ---------------------------------------------------------------------------
async def litter_on(
    client: httpx.AsyncClient, headers: Headers, tag: str, kidded: date
) -> JsonObject:
    _doe, br = await confirmed_pregnancy(client, headers, tag, kidded - timedelta(days=150))
    return await deliver(client, headers, br["id"], kidded, [{"sex": "F"}])


async def day_28_check(farm_id: int, litter: JsonObject) -> Task:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(Task).where(
                    Task.farm_id == farm_id,
                    Task.breeding_record_id == litter["breeding_record_id"],
                    Task.title_key == KID_COCCIDIOSIS_CHECK_KEY,
                )
            )
        ).scalar_one()


async def confirm_coccidiosis(
    client: httpx.AsyncClient, headers: Headers, kidding_id: object, on: date | None
) -> httpx.Response:
    return await client.post(
        f"/api/kidding/{kidding_id}/coccidiosis",
        json={"confirmed_on": None if on is None else iso(on)},
        headers=headers,
    )


def gives_toltrazuril(check: Task) -> bool:
    # Re-baselined by the verification round 1 repair (register LITTER-CHECKS:
    # toltrazuril once, for kids up to 6 weeks and 20 kg): the flagged title
    # is per kid, never "to every kid".
    flagged = (check.title_args or {}).get("toltrazuril") is True
    assert flagged == ("toltrazuril 20 mg/kg once, kids to 6 weeks/20 kg" in check.title), (
        check.title
    )
    return flagged


CONFIRMED_LITTER_DAY = date(2027, 5, 1)


async def test_the_problem_window_reaches_46_days_either_side_of_the_confirmed_litter(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Litters kidded 46 days after the confirmed litter are in its window
    (their day-28 checks, still pending, give toltrazuril); 47 days after is
    another window. A check already done keeps its title.

    Re-baselined by the verification round 1 repair (register LITTER-CHECKS:
    toltrazuril only for kids up to 6 weeks). Judged on 30 June 2027, the
    litters kidded 46 and 47 days before the confirmed litter (16 and 15
    March) are over 100 days old: past toltrazuril's age, so the sample rule.
    The confirmed litter ZERO (kidded 1 May, its case at 24 days old) is 60
    days old on the judging day, so its check is decided by the age guard
    too; the case litter's own rule (the sample rule, unless its case came
    before its kids were 3 weeks old) is pinned by
    tests/test_kidding_litter_and_colostrum_round2.py R2-PW-01, R2-PW-02
    and R2-PW-08."""
    pin_business_day(monkeypatch, date(2027, 6, 30))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    offsets = {"M47": -47, "M46": -46, "DONE": -20, "ZERO": 0, "P46": 46, "P47": 47}
    litters = {
        name: await litter_on(
            client, headers, f"IND-W-{name}", CONFIRMED_LITTER_DAY + timedelta(days=offset)
        )
        for name, offset in offsets.items()
    }
    done = await day_28_check(farm_id, litters["DONE"])
    completed = await client.post(f"/api/tasks/{done.id}/complete", headers=headers)
    assert completed.status_code == 200, completed.text
    resp = await confirm_coccidiosis(
        client, headers, litters["ZERO"]["id"], CONFIRMED_LITTER_DAY + timedelta(days=24)
    )
    assert resp.status_code == 200, resp.text
    flags = {
        name: gives_toltrazuril(await day_28_check(farm_id, litter))
        for name, litter in litters.items()
    }
    assert flags == {
        "M47": False,
        "M46": False,
        "DONE": False,
        "ZERO": False,
        "P46": True,
        "P47": False,
    }
    assert (await day_28_check(farm_id, litters["DONE"])).status == "DONE"
    # The weaning check is not the day-28 check: never touched.
    async with get_sessionmaker()() as db:
        weaning = (
            await db.execute(
                select(Task).where(
                    Task.farm_id == farm_id,
                    Task.breeding_record_id == litters["P46"]["breeding_record_id"],
                    Task.title_key == KID_WEANING_PARASITE_CHECK_KEY,
                )
            )
        ).scalar_one()
    assert "toltrazuril" not in (weaning.title_args or {})


async def test_the_same_window_next_year_reaches_46_days_either_side(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A case confirmed in a litter kidded 1 May 2027: in 2028 (a leap year)
    the litters kidded from 16 March to 16 June get toltrazuril at day 28 (46
    days either side of 1 May 2027 a year on); 15 March and 17 June do not.

    Re-baselined by the verification round 1 repair (register LITTER-CHECKS:
    toltrazuril only for kids up to 6 weeks): each kidding is recorded on its
    own day, so the window's reach is what the test measures, not the
    litter's age on a later recording day."""
    pin_business_day(monkeypatch, date(2027, 6, 30))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    confirmed = await litter_on(client, headers, "IND-NY-0", CONFIRMED_LITTER_DAY)
    resp = await confirm_coccidiosis(client, headers, confirmed["id"], date(2027, 5, 25))
    assert resp.status_code == 200, resp.text
    expected = {
        date(2028, 3, 15): False,
        date(2028, 3, 16): True,
        date(2028, 6, 16): True,
        date(2028, 6, 17): False,
    }
    for index, (kidded, toltrazuril) in enumerate(expected.items()):
        pin_business_day(monkeypatch, kidded)
        litter = await litter_on(client, headers, f"IND-NY-{index + 1}", kidded)
        assert gives_toltrazuril(await day_28_check(farm_id, litter)) is toltrazuril, kidded


async def test_withdrawing_one_of_two_confirmations_keeps_the_window_open(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_business_day(monkeypatch, date(2027, 6, 30))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    first = await litter_on(client, headers, "IND-TWO-A", date(2027, 6, 1))
    second = await litter_on(client, headers, "IND-TWO-B", date(2027, 6, 5))
    waiting = await litter_on(client, headers, "IND-TWO-C", date(2027, 6, 20))
    for litter in (first, second):
        resp = await confirm_coccidiosis(client, headers, litter["id"], date(2027, 6, 28))
        assert resp.status_code == 200, resp.text
    assert gives_toltrazuril(await day_28_check(farm_id, waiting))
    resp = await confirm_coccidiosis(client, headers, first["id"], None)
    assert resp.status_code == 200, resp.text
    assert gives_toltrazuril(await day_28_check(farm_id, waiting))
    resp = await confirm_coccidiosis(client, headers, second["id"], None)
    assert resp.status_code == 200, resp.text
    assert not gives_toltrazuril(await day_28_check(farm_id, waiting))


async def test_a_confirmation_never_reaches_another_farms_litters_or_records(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_business_day(monkeypatch, date(2027, 6, 30))
    alpha = await owner_with_farm(client)
    beta = await owner_with_farm(client, "beta-owner@farm.in", "Beta Farm")
    beta_farm = int(beta["X-Farm-Id"])
    alpha_litter = await litter_on(client, alpha, "IND-T-A", date(2027, 6, 10))
    beta_litter = await litter_on(client, beta, "IND-T-B", date(2027, 6, 12))
    resp = await confirm_coccidiosis(client, alpha, alpha_litter["id"], date(2027, 6, 29))
    assert resp.status_code == 200, resp.text
    assert not gives_toltrazuril(await day_28_check(beta_farm, beta_litter))
    # Beta cannot reach Alpha's record, either way.
    assert (
        await confirm_coccidiosis(client, beta, alpha_litter["id"], date(2027, 6, 29))
    ).status_code == 404
    assert (await confirm_coccidiosis(client, beta, alpha_litter["id"], None)).status_code == 404
    listing = await client.get("/api/kidding", headers=alpha)
    assert listing.status_code == 200, listing.text
    (stored,) = [
        record
        for record in json_objects(listing.json()["records"])
        if record["id"] == alpha_litter["id"]
    ]
    assert stored["coccidiosis_confirmed_on"] == "2027-06-29"


async def test_a_replayed_confirmation_answers_from_its_first_response(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_business_day(monkeypatch, date(2027, 6, 30))
    headers = await owner_with_farm(client)
    litter = await litter_on(client, headers, "IND-IDEM", date(2027, 6, 10))
    keyed = headers | {"Idempotency-Key": "klc-independent-coccidiosis-1"}
    body = {"confirmed_on": "2027-06-29"}
    first = await client.post(f"/api/kidding/{litter['id']}/coccidiosis", json=body, headers=keyed)
    assert first.status_code == 200, first.text
    again = await client.post(f"/api/kidding/{litter['id']}/coccidiosis", json=body, headers=keyed)
    assert again.status_code == 200, again.text
    assert again.json() == first.json()
    # The same key with another payload is refused, never applied.
    other = await client.post(
        f"/api/kidding/{litter['id']}/coccidiosis", json={"confirmed_on": None}, headers=keyed
    )
    assert other.status_code in (409, 422), other.text
    listing = await client.get("/api/kidding", headers=headers)
    (stored,) = [
        record for record in json_objects(listing.json()["records"]) if record["id"] == litter["id"]
    ]
    assert stored["coccidiosis_confirmed_on"] == "2027-06-29"


# ---------------------------------------------------------------------------
# Long tags and the read path
# ---------------------------------------------------------------------------
async def test_fifty_character_tags_keep_every_kidding_duty_title_in_its_column(
    client: httpx.AsyncClient,
) -> None:
    """A 50-character doe tag and a 50-character explicit kid tag: every duty
    the kidding adds fits the 200-character title column, and the kid's early
    ET still reads as an ET dose (a tag naming another disease never decides
    it)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe_tag = ("PPR-FMD-TT-" + "D" * 50)[:50]
    kid_tag = ("TT-PPR-" + "K" * 50)[:50]
    _doe, br = await confirmed_pregnancy(client, headers, doe_tag, today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await deliver(client, headers, br["id"], ekd, [{"sex": "F", "tag": kid_tag}])
    async with get_sessionmaker()() as db:
        added = list(
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.breeding_record_id == br["id"],
                        Task.status == "PENDING",
                    )
                )
            ).scalars()
        )
    assert added
    assert all(len(task.title) <= MAX_TITLE for task in added)
    (early,) = [task for task in added if task.title_key == KID_EARLY_ET_KEY]
    assert template_names_for_task(early.title, early.category) == (ET,)
    assert early.title_args["tag"] == kid_tag
    assert early.title_args["dam_tag"] == doe_tag
    (owed,) = [task for task in added if task.title_key == POST_KIDDING_ET_TT_KEY]
    assert template_names_for_task(owed.title, owed.category) == (ET,)


async def test_the_kidding_list_carries_the_stored_statuses_and_flags(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, br = await confirmed_pregnancy(client, headers, "IND-LIST", today() - timedelta(days=150))
    ekd = date.fromisoformat(str(br["expected_kidding_date"]))
    await seed_vaccine(farm_id, doe, ET, ekd - timedelta(days=150))
    await seed_vaccine(farm_id, doe, PRE_KIDDING, ekd - timedelta(days=35))
    created = await deliver(
        client,
        headers,
        br["id"],
        ekd,
        [
            {"sex": "F", "colostrum_within_2h": True},
            {"sex": "M", "colostrum_within_2h": False},
            {"sex": "M", "status": "STILLBORN"},
        ],
    )
    listing = await client.get("/api/kidding", headers=headers)
    assert listing.status_code == 200, listing.text
    (stored,) = [
        record
        for record in json_objects(listing.json()["records"])
        if record["id"] == created["id"]
    ]
    assert (stored["dam_et_status"], stored["dam_tt_status"]) == ("BOOSTED", "NOT_BOOSTED")
    assert stored["coccidiosis_confirmed_on"] is None
    assert [kid["colostral_et_protected"] for kid in kids_in(stored)] == [True, False, None]


# ===========================================================================
# Verification round 2 (tester): the round-1 repair, from the register
# ===========================================================================
EN_CATALOG = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "i18n" / "en.ts"
# The round-2 kid scenarios: two litters born on 20 February 2027 (window A).
R2T_BORN = date(2027, 2, 20)
R2T_DAY_7 = R2T_BORN + timedelta(days=KID_ET_UNPROTECTED_DAM_DAY)
R2T_DAY_35 = R2T_BORN + timedelta(days=35)
# The farm's single-vaccine ET and the ET + TT vial (register H06-PARTIAL).
ET_ONLY_DOSE: dict[str, Any] = {
    "disease_target": ET,
    "product_name": "Raksha ET",
    "schedule_template_name": ET,
}
ET_TT_VIAL: dict[str, Any] = {
    "disease_target": "Enterotoxaemia (ET) + Tetanus (TT)",
    "product_name": "Raksha ET + TT",
    "schedule_template_name": ET,
}


def english(key: str, **args: str) -> str:
    """The duty board's English title for ``taskGen.<key>``, filled with
    ``args`` (frontend/src/lib/i18n/en.ts)."""
    if not EN_CATALOG.exists():  # a backend-only checkout
        pytest.skip("frontend/src/lib/i18n/en.ts not present")
    found = re.search(
        rf'^\s*"taskGen\.{re.escape(key)}":\s*\n?\s*"((?:[^"\\]|\\.)*)",',
        EN_CATALOG.read_text(encoding="utf-8"),
        re.M,
    )
    assert found is not None, key
    text = found.group(1)
    for name, value in args.items():
        text = text.replace("{" + name + "}", value)
    return text


async def farm_since_2024(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, day: date, email: str
) -> tuple[Headers, int]:
    """A farm created in 2024 (its rounds and records may reach back), on
    business day ``day``."""
    pin_business_day(monkeypatch, day)
    headers = await owner_with_farm(client, email, f"Farm of {email}")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def litter_recorded_on(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    tag: str,
    kidded: date,
) -> JsonObject:
    """A one-kid litter recorded on its own kidding day, so its day-28 check
    is first judged when it is born."""
    pin_business_day(monkeypatch, kidded)
    return await litter_on(client, headers, tag, kidded)


async def problem_window(farm_id: int, litter: JsonObject) -> bool:
    """The litter's PENDING day-28 check states the problem-window
    toltrazuril, and its stored title is exactly the duty board's English for
    the rule it states (the standard check otherwise)."""
    check = await day_28_check(farm_id, litter)
    assert check.status == "PENDING", check.status
    toltrazuril = (check.title_args or {}).get("toltrazuril") is True
    tag = str(check.title_args["tag"])
    key = "kid_coccidiosis_check_problem_window" if toltrazuril else "kid_coccidiosis_check"
    assert check.title == english(key, tag=tag), check.title
    assert check.title == coccidiosis_check_title(tag, toltrazuril=toltrazuril)
    return toltrazuril


async def windows(farm_id: int, litters: dict[str, JsonObject]) -> dict[str, bool]:
    return {name: await problem_window(farm_id, body) for name, body in litters.items()}


async def confirmed(
    client: httpx.AsyncClient, headers: Headers, litter: JsonObject, on: date | None
) -> JsonObject:
    resp = await confirm_coccidiosis(client, headers, litter["id"], on)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assert body["coccidiosis_confirmed_on"] == (None if on is None else iso(on))
    return body


async def test_r2t_the_reviewers_litters_end_to_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer round 1, p1, through the API: a litter kidded 30 November
    2026 has coccidiosis confirmed on 21 December, at 21 days old, so its
    kids were treated with the pen (3 weeks to 6 months): its own check keeps
    the sample rule. The register gives the window's remaining litters
    toltrazuril at day 28: one 25 days old (pen-treated too: the per-kid
    title leaves out kids already given a coccidiosis drug, never 'every
    kid') and one 10 days old. One 43 days old is past toltrazuril's 6 weeks
    and keeps the sample rule. Each stored title is the board's English."""
    headers, farm_id = await farm_since_2024(
        client, monkeypatch, date(2026, 11, 8), "r2t-p1@farm.in"
    )
    kidded = {
        "OLD": date(2026, 11, 8),
        "MATE": date(2026, 11, 26),
        "P1": date(2026, 11, 30),
        "YOUNG": date(2026, 12, 11),
    }
    litters = {
        name: await litter_recorded_on(client, headers, monkeypatch, f"R2T-{name}", day)
        for name, day in kidded.items()
    }
    assert await windows(farm_id, litters) == dict.fromkeys(kidded, False)
    pin_business_day(monkeypatch, date(2026, 12, 21))
    await confirmed(client, headers, litters["P1"], date(2026, 12, 21))
    assert await windows(farm_id, litters) == {
        "OLD": False,
        "MATE": True,
        "P1": False,
        "YOUNG": True,
    }
    mate = await day_28_check(farm_id, litters["MATE"])
    assert "not yet treated" in mate.title
    assert "amprolium if no toltrazuril" in mate.title
    assert "every kid" not in mate.title


async def test_r2t_a_case_litter_gets_the_toltrazuril_for_its_own_case_only_under_3_weeks(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repair's D1 at its edge (register LITTER-CHECKS: the pen treatment
    covers kids from 3 weeks, 21 days): a case confirmed at 20 days old
    leaves its litter's kids untreated, so its own check gets the per-kid
    toltrazuril; a litter flagged by that case, then confirmed itself at 21
    days old, goes back to the sample rule. A window litter with no case
    stays flagged throughout."""
    judging = date(2027, 6, 30)
    headers, farm_id = await farm_since_2024(
        client, monkeypatch, judging - timedelta(days=21), "r2t-d1@farm.in"
    )
    litters = {
        name: await litter_recorded_on(
            client, headers, monkeypatch, f"R2T-{name}", judging - timedelta(days=ago)
        )
        for name, ago in (("AGE21", 21), ("AGE20", 20), ("AGE5", 5))
    }
    pin_business_day(monkeypatch, judging)
    await confirmed(client, headers, litters["AGE20"], judging)
    assert await windows(farm_id, litters) == {"AGE21": True, "AGE20": True, "AGE5": True}
    await confirmed(client, headers, litters["AGE21"], judging)
    assert await windows(farm_id, litters) == {"AGE21": False, "AGE20": True, "AGE5": True}


async def test_r2t_correcting_the_confirmation_date_rejudges_the_litters_own_check(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The vet first enters the day the lab report came (the litter 25 days
    old), then corrects it to the post-mortem a week earlier (18 days old):
    the litter's own check follows each date, the stored date is the
    corrected one, and a withdrawal leaves no window at all."""
    judging = date(2027, 6, 30)
    headers, farm_id = await farm_since_2024(
        client, monkeypatch, judging - timedelta(days=25), "r2t-fix@farm.in"
    )
    litters = {
        "CASE": await litter_recorded_on(
            client, headers, monkeypatch, "R2T-CASE", judging - timedelta(days=25)
        ),
        "NEXT": await litter_recorded_on(
            client, headers, monkeypatch, "R2T-NEXT", judging - timedelta(days=3)
        ),
    }
    pin_business_day(monkeypatch, judging)
    await confirmed(client, headers, litters["CASE"], judging)
    assert await windows(farm_id, litters) == {"CASE": False, "NEXT": True}
    await confirmed(client, headers, litters["CASE"], judging - timedelta(days=7))
    assert await windows(farm_id, litters) == {"CASE": True, "NEXT": True}
    async with get_sessionmaker()() as db:
        record = await db.get(KiddingRecord, json_int(litters["CASE"]["id"]))
        assert record is not None
        assert record.coccidiosis_confirmed_on == judging - timedelta(days=7)
    await confirmed(client, headers, litters["CASE"], judging)
    assert await windows(farm_id, litters) == {"CASE": False, "NEXT": True}
    await confirmed(client, headers, litters["CASE"], None)
    assert await windows(farm_id, litters) == {"CASE": False, "NEXT": False}


async def test_r2t_a_next_year_litter_with_a_case_of_its_own_keeps_the_sample_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A case in a litter kidded 1 May 2027 flags the litter kidded 1 May
    2028 (the same window next year). That litter's own case, confirmed at
    25 days old, means its kids were treated with the pen: the sample rule.
    Withdrawn, last year's case flags it again (25 days old, under 6 weeks)."""
    headers, farm_id = await farm_since_2024(
        client, monkeypatch, date(2027, 5, 1), "r2t-ny@farm.in"
    )
    first = await litter_recorded_on(client, headers, monkeypatch, "R2T-NY27", date(2027, 5, 1))
    pin_business_day(monkeypatch, date(2027, 5, 25))
    await confirmed(client, headers, first, date(2027, 5, 25))
    second = await litter_recorded_on(client, headers, monkeypatch, "R2T-NY28", date(2028, 5, 1))
    assert await problem_window(farm_id, second) is True
    pin_business_day(monkeypatch, date(2028, 5, 26))
    await confirmed(client, headers, second, date(2028, 5, 26))
    assert await problem_window(farm_id, second) is False
    await confirmed(client, headers, second, None)
    assert await problem_window(farm_id, second) is True


async def test_r2t_a_flagged_check_left_open_past_6_weeks_is_judged_again_by_its_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A litter flagged at 20 days old whose day-28 check is still open when
    the next confirmation comes, at 43 days old: its kids are past
    toltrazuril's 6 weeks, so that judgement gives it the sample rule (a
    scouring kid then gets amprolium by the scours rule). The new case
    litter, confirmed at 20 days old, gets the toltrazuril at its own check."""
    start = date(2027, 6, 1)
    headers, farm_id = await farm_since_2024(
        client, monkeypatch, start - timedelta(days=25), "r2t-open@farm.in"
    )
    litters = {
        "B": await litter_recorded_on(
            client, headers, monkeypatch, "R2T-OB", start - timedelta(days=25)
        ),
        "A": await litter_recorded_on(
            client, headers, monkeypatch, "R2T-OA", start - timedelta(days=20)
        ),
    }
    pin_business_day(monkeypatch, start)
    await confirmed(client, headers, litters["B"], start)
    assert await windows(farm_id, litters) == {"B": False, "A": True}
    litters["C"] = await litter_recorded_on(
        client, headers, monkeypatch, "R2T-OC", start + timedelta(days=3)
    )
    assert await problem_window(farm_id, litters["C"]) is True
    pin_business_day(monkeypatch, start + timedelta(days=23))
    await confirmed(client, headers, litters["C"], start + timedelta(days=23))
    assert await windows(farm_id, litters) == {"B": False, "A": False, "C": True}


# ---------------------------------------------------------------------------
# Round 2: a kid's early ET on every path (register Q6)
# ---------------------------------------------------------------------------
async def schedule_rows(animal_id: int) -> dict[str, dict[str, Any]]:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return {
            row["template"].name: dict(row)
            for row in await vaccination_schedule_for_animal(db, animal)
        }


async def event_row(event_id: object) -> HealthEvent:
    async with get_sessionmaker()() as db:
        event = await db.get(HealthEvent, json_int(event_id))
        assert event is not None
        return event


async def template_id_of(name: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(select(VaccineTemplate.id).where(VaccineTemplate.name == name))
            ).scalar_one()
        )


async def kid_duty(farm_id: int, title_key: str, kid_id: int, *, status: str = "PENDING") -> Task:
    (found,) = [
        task for task in await duties(farm_id, title_key, status=status) if task.animal_id == kid_id
    ]
    return found


async def round_lists(
    monkeypatch: pytest.MonkeyPatch, farm_id: int, anchor: date, animal_ids: dict[str, int]
) -> dict[str, tuple[bool, bool]]:
    """After ``anchor``'s sweep: per animal, (the month's ET booster round
    lists it, the month's 2-month ET first-dose round lists it)."""
    pin_business_day(monkeypatch, anchor)
    await run_ensure(farm_id)
    booster = await month_round_targets(farm_id, BOOSTER_KEY, [ET], anchor)
    first = await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], anchor)
    return {name: (animal in booster, animal in first) for name, animal in animal_ids.items()}


async def test_r2t_a_product_only_dose_from_the_kids_own_page_is_its_early_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer round 1, p6, by the plainest entry: the vet records the kid's
    day-7 vial from its own page naming only the product (no target, no
    schedule, no duty, no next-due date). Register Q6: ET at 7 days with a
    dated booster 28 days later, and no 2-month ET step. So the record is
    dated on the farm protocol and linked to ET by id and name; the kid's ET
    row counts it, with the booster as its next due; its 7-day duty closes,
    attributed to nobody; April's booster round asks for the kid and the
    2-month round never does."""
    headers, farm_id = await farm_since_2024(client, monkeypatch, R2T_BORN, "r2t-own@farm.in")
    _doe, br = await confirmed_pregnancy(client, headers, "R2T-OWN", R2T_BORN - timedelta(days=150))
    kidding = await deliver(
        client, headers, br["id"], R2T_BORN, [{"sex": "M", "colostrum_within_2h": True}]
    )
    (kid,) = kids_in(kidding)
    assert (kidding["dam_et_status"], kid["colostral_et_protected"]) == ("NOT_BOOSTED", False)
    kid_id = json_int(kid["animal_id"])
    duty = await kid_duty(farm_id, KID_EARLY_ET_KEY, kid_id)
    pin_business_day(monkeypatch, R2T_DAY_7)
    resp = await vaccinate(client, headers, kid_id, R2T_DAY_7, product_name="Raksha ET + TT")
    assert resp.status_code == 201, resp.text
    (event,) = json_objects(resp.json())
    booster_on = R2T_DAY_7 + timedelta(days=28)
    assert (
        event["next_due_date"],
        event["next_due_authority"],
        event["schedule_template_name"],
    ) == (iso(booster_on), KID_EARLY_ET_NEXT_DUE_AUTHORITY, ET)
    assert (await event_row(event["id"])).schedule_template_id == await template_id_of(ET)
    rows = await schedule_rows(kid_id)
    assert (
        rows[ET]["latest_dose_id"],
        rows[ET]["below_min_age_dose"],
        rows[ET]["next_due"],
    ) == (event["id"], False, booster_on)
    closed = await task_by_id(duty.id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    april = await round_lists(monkeypatch, farm_id, date(2027, 4, 1), {"kid": kid_id})
    assert april == {"kid": (True, False)}
    may = await round_lists(monkeypatch, farm_id, date(2027, 5, 1), {"kid": kid_id})
    assert may["kid"][1] is False


async def mixed_recovery_pen(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, email: str
) -> tuple[Headers, int, dict[str, int], dict[int, JsonObject]]:
    """RECOVERY on day 35 (27 March 2027) of two litters born 20 February:

    * D, an unvaccinated doe, with twins T1 (its day-7 ET recorded through
      its duty) and T2 (its 7-day duty skipped: no vial that day);
    * E, a doe BOOSTED before kidding, with P (colostrum within 2 h:
      protected) and N (colostrum not recorded: not protected, its 7-day
      duty still open).

    One unlinked whole-pen ET record of the reviewed pen on day 35, ₹600, no
    next-due date: (headers, farm id, {name: animal id}, {animal id: its
    event})."""
    headers, farm_id = await farm_since_2024(client, monkeypatch, R2T_BORN, email)
    dam_d, br_d = await confirmed_pregnancy(
        client, headers, "R2T-MIX-D", R2T_BORN - timedelta(days=150)
    )
    dam_e, br_e = await confirmed_pregnancy(
        client, headers, "R2T-MIX-E", R2T_BORN - timedelta(days=150)
    )
    await seed_vaccine(farm_id, dam_e, ET, R2T_BORN - timedelta(days=200))
    await seed_vaccine(farm_id, dam_e, PRE_KIDDING, R2T_BORN - timedelta(days=30))
    litter_d = await deliver(
        client,
        headers,
        br_d["id"],
        R2T_BORN,
        [{"sex": "M", "colostrum_within_2h": True}, {"sex": "F", "colostrum_within_2h": True}],
    )
    litter_e = await deliver(
        client,
        headers,
        br_e["id"],
        R2T_BORN,
        [{"sex": "F", "colostrum_within_2h": True}, {"sex": "M"}],
    )
    assert (litter_d["dam_et_status"], litter_e["dam_et_status"]) == ("NOT_BOOSTED", "BOOSTED")
    kids = kids_in(litter_d) + kids_in(litter_e)
    assert [kid["colostral_et_protected"] for kid in kids] == [False, False, True, False]
    ids = {"D": dam_d, "E": dam_e} | {
        name: json_int(kid["animal_id"])
        for name, kid in zip(("T1", "T2", "P", "N"), kids, strict=True)
    }
    pin_business_day(monkeypatch, R2T_DAY_7)
    t1_duty = await kid_duty(farm_id, KID_EARLY_ET_KEY, ids["T1"])
    resp = await vaccinate(
        client, headers, ids["T1"], R2T_DAY_7, task_id=t1_duty.id, **ET_ONLY_DOSE
    )
    assert resp.status_code == 201, resp.text
    (first,) = json_objects(resp.json())
    assert first["next_due_date"] == iso(R2T_DAY_35)
    t2_duty = await kid_duty(farm_id, KID_EARLY_ET_KEY, ids["T2"])
    skipped = await client.post(
        f"/api/tasks/{t2_duty.id}/skip", json={"reason": "No ET vial today"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    pin_business_day(monkeypatch, R2T_DAY_35)
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "RECOVERY"},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    pen = [json_int(animal_id) for animal_id in preview.json()["target_animal_ids"]]
    assert sorted(pen) == sorted(ids.values())
    resp = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "RECOVERY",
            "type": "VACCINE",
            "date": iso(R2T_DAY_35),
            "expected_animal_ids": pen,
            "cost": 600,
        }
        | ET_ONLY_DOSE,
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    events = {json_int(event["animal_id"]): event for event in json_objects(resp.json())}
    assert set(events) == set(ids.values())
    return headers, farm_id, ids, events


async def test_r2t_one_mixed_pen_record_dates_each_kid_by_its_own_facts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One whole-pen ET record (register Q6, decided per kid, never by the
    record's shape): T2 and N, unprotected with no ET dose yet, get their
    first dose dated 28 days on the farm protocol (N's open duty closes; T2's
    skip stands); T1's dose is its booster (28 days after its day-7 dose), P
    is protected and the dams are adults: all stored as entered. One entry.
    D's ET + TT after kidding is answered by ET without tetanus, so she owes
    the tetanus (H06-PARTIAL). Rounds: T1's course is complete; T2 and N are
    asked their booster in May and never the 2-month dose; P, whose dose
    below the window cannot count, is on May's 2-month round.

    dated-repeats-and-young-stock-guards re-baseline (owner sign-off R30,
    register Q6, KNOWN-GAP): T1's day-35 dose completes an early course,
    which does not start the farm protocol's clock, so the record stamps the
    protocol's date on it: 1 May 2027, the month T1 turns 2 months (raised
    to the first 1st at least 15 days after the dose), as a meat male
    ('Farm protocol: finisher ET'), and May's booster-and-repeat round asks
    T1 for it (never the 2-month first-dose round).

    herd-vaccines-01-cadence re-baseline (plan HV-B05 K3, one ask per dose):
    the 1 May round asks ET only and gates at ET's 2 months, so it lists T1,
    T2 and N (their dose is due by 1 May and no open booster round asks them
    when it is listed) and May's booster-and-repeat round, declared after
    it, leaves them out; P is still left to May's 2-month round. Before, the
    ET + HS round's 4-month gate (HS) left the 2-month-old kids to the kids'
    rounds."""
    _headers, farm_id, ids, events = await mixed_recovery_pen(
        client, monkeypatch, "r2t-mix@farm.in"
    )
    booster_on = R2T_DAY_35 + timedelta(days=28)
    dated = {
        name: (events[ids[name]]["next_due_date"], events[ids[name]]["next_due_authority"])
        for name in ids
    }
    assert dated == {
        "D": (None, None),
        "E": (None, None),
        "T1": (iso(date(2027, 5, 1)), ET_FINISHER_NEXT_DUE_AUTHORITY),
        "T2": (iso(booster_on), KID_EARLY_ET_NEXT_DUE_AUTHORITY),
        "P": (None, None),
        "N": (iso(booster_on), KID_EARLY_ET_NEXT_DUE_AUTHORITY),
    }
    assert {name: events[ids[name]]["schedule_template_name"] for name in ids} == dict.fromkeys(
        ids, ET
    )
    assert len({(await event_row(event["id"])).entry_id for event in events.values()}) == 1
    assert (await kid_duty(farm_id, KID_EARLY_ET_KEY, ids["N"], status="DONE")).completed_by_id is (
        None
    )
    assert await kid_duty(farm_id, KID_EARLY_ET_KEY, ids["T2"], status="SKIPPED")
    assert [task.animal_id for task in await duties(farm_id, KID_EARLY_ET_KEY)] == []
    (owed,) = await duties(farm_id, POST_KIDDING_ET_TT_KEY, status=None)
    assert (owed.animal_id, owed.status) == (ids["D"], "DONE")
    (tetanus,) = await duties(farm_id, POST_KIDDING_TT_KEY)
    assert (tetanus.animal_id, tetanus.due_date) == (
        ids["D"],
        next_vaccination_session(max(owed.due_date, R2T_DAY_35)),
    )
    for name in ("T1", "T2", "N"):
        assert (await schedule_rows(ids[name]))[ET]["below_min_age_dose"] is False, name
    assert (await schedule_rows(ids["P"]))[ET]["below_min_age_dose"] is True
    kids = {name: ids[name] for name in ("T1", "T2", "P", "N")}
    april = await round_lists(monkeypatch, farm_id, date(2027, 4, 1), kids)
    assert april == dict.fromkeys(kids, (False, False))
    may = await round_lists(monkeypatch, farm_id, date(2027, 5, 1), kids)
    assert may == {
        "T1": (False, False),
        "T2": (False, False),
        "P": (False, True),
        "N": (False, False),
    }
    may_round = await month_round_targets(farm_id, "et_hs_premonsoon_round", [ET], date(2027, 5, 1))
    assert {name for name, animal in kids.items() if animal in may_round} == {"T1", "T2", "N"}


async def test_r2t_voiding_the_mixed_pen_entry_gives_the_7_day_et_back_to_the_kids_left_owing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole pen entry was a mistake: voided three days later (30 March,
    T2 and N still below ET's valid window, 6 April), 'ask again' ticked.
    T2 and N are left with no ET dose, so each gets its 7-day ET duty back,
    due the void's day, and is never reported AGE (register Q6: owed now);
    T1 keeps its day-7 dose and gets no 7-day duty. The preview says the
    same as the void and keeps nothing."""
    headers, farm_id, ids, events = await mixed_recovery_pen(
        client, monkeypatch, "r2t-mixvoid@farm.in"
    )
    void_day = pin_business_day(monkeypatch, R2T_DAY_35 + timedelta(days=3))
    any_event = events[ids["T2"]]["id"]
    preview = await client.post(
        f"/api/health/events/{any_event}/void-preview", json={"scope": "entry"}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    previewed = json_object(preview.json())
    assert previewed["target_count"] == len(ids)

    def kid_lines(body: JsonObject, key: str) -> set[tuple[int, str, str]]:
        return {
            (json_int(line["animal_id"]), str(line["component"]), str(line["reason"]))
            for line in json_objects(body[key])
            if json_int(line["animal_id"]) in (ids["T2"], ids["N"])
        }

    assert kid_lines(previewed, "unasked") == set()
    assert kid_lines(previewed, "unasked_without_ask_again") == {
        (ids["T2"], ET, "ASK_AGAIN_OFF"),
        (ids["N"], ET, "ASK_AGAIN_OFF"),
    }
    assert await duties(farm_id, KID_EARLY_ET_KEY) == []
    resp = await client.post(
        f"/api/health/events/{any_event}/void",
        json={"reason": "Wrong pen entered", "scope": "entry", "ask_again": True},
        headers=headers | {"Idempotency-Key": "r2t-mixed-pen-void"},
    )
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    assert len(json_objects(body["voided"])) == len(ids)
    assert kid_lines(body, "unasked") == set()
    assert all(
        str(line["reason"]) != "AGE"
        for line in json_objects(body["unasked"])
        if json_int(line["animal_id"]) in (ids["T2"], ids["N"])
    )
    again = sorted(
        (json_int(task.animal_id), task.due_date)
        for task in await duties(farm_id, KID_EARLY_ET_KEY)
    )
    assert again == sorted([(ids["T2"], void_day), (ids["N"], void_day)])
    rows = await schedule_rows(ids["T1"])
    assert rows[ET]["below_min_age_dose"] is False


# ---------------------------------------------------------------------------
# Round 2: the dam's tetanus after an ET-only answer (register H06-PARTIAL)
# ---------------------------------------------------------------------------
async def dam_owing_et_tt(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, email: str, tag: str
) -> tuple[Headers, int, int, Task]:
    """An unvaccinated doe kids on 20 February 2027: she owes 'ET + TT after
    kidding' at the first 1st/15th session from kidding + 14. (headers, farm
    id, doe id, that duty)."""
    headers, farm_id = await farm_since_2024(client, monkeypatch, R2T_BORN, email)
    doe, br = await confirmed_pregnancy(client, headers, tag, R2T_BORN - timedelta(days=150))
    await deliver(client, headers, br["id"], R2T_BORN, [{"sex": "F"}])
    (owed,) = await duties(farm_id, POST_KIDDING_ET_TT_KEY)
    assert owed.animal_id == doe
    assert owed.due_date == next_vaccination_session(
        R2T_BORN + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS)
    )
    return headers, farm_id, doe, owed


async def test_r2t_the_et_tt_vial_closes_the_dams_tetanus_follow_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Her ET + TT answered by ET alone leaves 'Tetanus (TT) after kidding';
    its title says 'else her next ET + TT', and that vial, given at the next
    session, closes it (attributed to nobody) with nothing owed after."""
    headers, farm_id, doe, owed = await dam_owing_et_tt(
        client, monkeypatch, "r2t-vial@farm.in", "R2T-VIAL"
    )
    pin_business_day(monkeypatch, owed.due_date)
    resp = await vaccinate(client, headers, doe, owed.due_date, **ET_ONLY_DOSE)
    assert resp.status_code == 201, resp.text
    assert (await task_by_id(owed.id)).status == "DONE"
    (follow_up,) = await duties(farm_id, POST_KIDDING_TT_KEY)
    assert follow_up.due_date == owed.due_date
    assert "else her next ET + TT" in follow_up.title
    later = pin_business_day(monkeypatch, next_vaccination_session(owed.due_date + timedelta(1)))
    assert (later - owed.due_date).days >= 14  # no ET-repeat question
    resp = await vaccinate(client, headers, doe, later, **ET_TT_VIAL)
    assert resp.status_code == 201, resp.text
    closed = await task_by_id(follow_up.id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    assert await duties(farm_id, POST_KIDDING_TT_KEY) == []
    assert len(await duties(farm_id, POST_KIDDING_TT_KEY, status=None)) == 1


async def test_r2t_a_replayed_or_repeated_et_only_answer_leaves_one_tetanus_follow_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tablet's retry replays the ET-only answer with its key: the first
    response, one follow-up. A second ET-only record two days later (the
    vet's acknowledged repeat) answers nothing new: still one follow-up."""
    headers, farm_id, doe, owed = await dam_owing_et_tt(
        client, monkeypatch, "r2t-replay@farm.in", "R2T-REPLAY"
    )
    pin_business_day(monkeypatch, owed.due_date)
    keyed = headers | {"Idempotency-Key": "r2t-et-only-answer"}
    payload: dict[str, Any] = {
        "scope": "animal",
        "animal_id": doe,
        "type": "VACCINE",
        "date": iso(owed.due_date),
    } | ET_ONLY_DOSE
    first = await client.post("/api/health/events", json=payload, headers=keyed)
    assert first.status_code == 201, first.text
    again = await client.post("/api/health/events", json=payload, headers=keyed)
    assert again.status_code == 201, again.text
    assert again.json() == first.json()
    assert len(await duties(farm_id, POST_KIDDING_TT_KEY, status=None)) == 1
    later = pin_business_day(monkeypatch, owed.due_date + timedelta(days=2))
    resp = await vaccinate(client, headers, doe, later, et_repeat_acknowledged=True, **ET_ONLY_DOSE)
    assert resp.status_code == 201, resp.text
    follow_ups = await duties(farm_id, POST_KIDDING_TT_KEY, status=None)
    assert [(task.animal_id, task.status) for task in follow_ups] == [(doe, "PENDING")]


async def test_r2t_an_et_only_answer_inside_the_quiet_period_owes_the_tetanus_after_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q4/H06-PARTIAL: no vaccine from EKD-14 to kidding + 14. The
    farm gave her ET alone 5 days after kidding anyway: it answers her ET +
    TT after kidding, and the tetanus she still owes is due at her own
    session after the quiet period, never inside it."""
    headers, farm_id, doe, owed = await dam_owing_et_tt(
        client, monkeypatch, "r2t-quiet@farm.in", "R2T-QUIET"
    )
    early = pin_business_day(monkeypatch, R2T_BORN + timedelta(days=5))
    # Five days after her kidding: her quiet period (QUIET_PERIOD).
    resp = await vaccinate(
        client, headers, doe, early, given_anyway={doe: {"QUIET_PERIOD"}}, **ET_ONLY_DOSE
    )
    assert resp.status_code == 201, resp.text
    assert (await task_by_id(owed.id)).status == "DONE"
    (follow_up,) = await duties(farm_id, POST_KIDDING_TT_KEY)
    assert follow_up.due_date == owed.due_date
    assert follow_up.due_date >= R2T_BORN + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS)


async def test_r2t_a_quarantine_pen_dose_and_its_entry_void_move_the_kids_booster_duty_with_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q6: 'a second litter duty at day 35 if still in quarantine'.
    A doe bought in kid with a second doe kids on quarantine day 3; on her
    kid's 7th day the crew means to dose the whole quarantine pen with ET.

    quarantine-v2 round A, repair 1 re-baseline (S4): an unlinked pen record
    of a vaccine on QUARANTINE is refused while the batch's goats are there
    (their vaccines come from their steps), so the crew doses the kid on her
    own: her dose is dated 28 days on and, as the batch's release (day 45)
    comes after that date, its own booster duty follows. The entry was a
    mistake and is voided, 'ask again' ticked: the booster duty is skipped by
    the voiding user (its first dose is gone), the kid gets its 7-day ET duty
    back, due the void's day, and is never reported AGE."""
    headers, farm_id = await farm_since_2024(client, monkeypatch, BOUGHT, "r2t-qpen@farm.in")
    batch_id, (dam, other) = await buy_batch(client, headers, BOUGHT, count=2)
    del batch_id
    body = await pregnancy(client, headers, dam, BOUGHT - timedelta(days=120), BOUGHT)
    born = pin_business_day(monkeypatch, BOUGHT + timedelta(days=3))
    kidding = await deliver(client, headers, body["id"], born, [{"sex": "F"}])
    (kid,) = kids_in(kidding)
    kid_id = json_int(kid["animal_id"])
    assert kid["colostral_et_protected"] is False
    early = await kid_duty(farm_id, KID_EARLY_ET_KEY, kid_id)
    dose_day = pin_business_day(monkeypatch, early.due_date)
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "QUARANTINE"},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    pen = [json_int(animal_id) for animal_id in preview.json()["target_animal_ids"]]
    assert sorted(pen) == sorted([dam, other, kid_id])
    refused = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "type": "VACCINE",
            "date": iso(dose_day),
            "expected_animal_ids": pen,
            "vaccine_deferral_given_ids": [dam],
        }
        | ET_ONLY_DOSE,
        headers=headers,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == QUARANTINE_PEN_VACCINE_DETAIL
    resp = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": kid_id,
            "type": "VACCINE",
            "date": iso(dose_day),
        }
        | ET_ONLY_DOSE,
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    events = {json_int(event["animal_id"]): event for event in json_objects(resp.json())}
    booster_on = dose_day + timedelta(days=28)
    assert events[kid_id]["next_due_date"] == iso(booster_on)
    assert (await task_by_id(early.id)).status == "DONE"
    booster = await kid_duty(farm_id, KID_EARLY_ET_BOOSTER_KEY, kid_id)
    assert (booster.due_date, booster.title_args["dose_date"], booster.breeding_record_id) == (
        booster_on,
        iso(dose_day),
        body["id"],
    )
    void_day = pin_business_day(monkeypatch, dose_day + timedelta(days=2))
    voided = await client.post(
        f"/api/health/events/{events[kid_id]['id']}/void",
        json={"reason": "Wrong vial batch entered", "scope": "entry", "ask_again": True},
        headers=headers | {"Idempotency-Key": "r2t-quarantine-pen-void"},
    )
    assert voided.status_code == 200, voided.text
    result = json_object(voided.json())
    assert len(json_objects(result["voided"])) == 1
    assert [
        str(line["reason"])
        for line in json_objects(result["unasked"])
        if json_int(line["animal_id"]) == kid_id
    ] == []
    skipped = await task_by_id(booster.id)
    assert (skipped.status, skipped.skip_reason) == ("SKIPPED", "Its first ET dose was voided")
    assert await duties(farm_id, KID_EARLY_ET_BOOSTER_KEY) == []
    again = await kid_duty(farm_id, KID_EARLY_ET_KEY, kid_id)
    assert again.due_date == void_day
    rows = await schedule_rows(kid_id)
    assert rows[ET]["latest_dose_id"] is None
