"""health-fu-03: pregnant arrivals on quarantine duties.

breeding-01 lets a doe bought in kid be recorded pregnant on arrival, from
gestation day 25 (MIN_CONFIRMATION_GESTATION_DAYS) on. Her purchase batch's
45-day protocol (models/helpers._QUARANTINE_PROTOCOL) knew nothing of it:

* D2: the day-4 duty reads "deworm — Albendazole/Closantel oral + Ivermectin
  SC", and a doe below gestation day 45 is inside the window benzimidazole
  labels warn against; the day-10 PPR and day-30 Goat Pox are live vaccines.
  No health review read pregnancy.
* D1: her pre-kidding ET + TT (services/breeding._schedule_pregnancy_duties)
  falls within days of the batch's day-20 ET + Tetanus for a doe recorded at
  about gestation day 76-121 (at day 90 both are due on about quarantine day
  20), nothing linked the two duties, and the crew gave both.

Now the batch review and a herd deworming round mark such a doe
(``pregnancy_notes``: NO_BENZIMIDAZOLE, LIVE_VACCINE, PRE_KIDDING_ET), the
pre-kidding duties name the batch's ET dose (``title_args.batch_et_due``) or
a recent one (``recent_et_dose``), the ET + Tetanus review marks a doe that
already had her pre-kidding dose, and a second ET dose within 14 days is
refused unless the vet ordered it (``et_repeat_acknowledged``). Nobody is
left off a list: the vet decides (docs/clinical-signoff.md Q14).

Every date is an offset from today or from the purchase date, so each
gestation and quarantine day below is exact whatever day the suite runs.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.api.health import ET_REPEAT_DETAIL, ET_REPEAT_LISTED, et_repeat_refusal
from app.db import get_sessionmaker
from app.models import QUARANTINE_STEP_BY_KEY, Animal, Farm, HealthEvent, Task
from app.schemas.common import ReasonedHTTPException
from app.services.breeding import (
    MIN_CONFIRMATION_GESTATION_DAYS,
    open_pregnancy_days,
    record_unrecorded_service_pregnancy,
)
from app.services.health import (
    ET_COURSE_BOOSTER_MIN_GAP_DAYS,
    ET_REPEAT_WINDOW_DAYS,
    dose_gives_et,
)
from app.services.health_rounds import (
    NO_ALBENDAZOLE_BEFORE_GESTATION_DAY,
    ensure_round_snapshot,
    pregnancy_note_kinds,
)
from app.utils import today

from .conftest import owner_with_farm
from .quarantine_v2_helpers import drench_all
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_breeding_extended import post_kidding
from .test_breeding_unrecorded_service import batch_tasks, buy_batch, by_key, recorded
from .test_health_extended import make_animal
from .test_young_stock_course import record_round_component
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
ET = "Enterotoxaemia (ET)"
PRE_KIDDING_ET = "ET + TT pre-kidding"


def iso(day: date) -> str:
    return day.isoformat()


async def farm_id_of(headers: Headers) -> int:
    return int(headers["X-Farm-Id"])


async def duty(headers: Headers, batch_id: int, key: str) -> Task:
    (task,) = by_key(await batch_tasks(await farm_id_of(headers), batch_id), key)
    return task


async def tag_of(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.tag_number


async def record_on_arrival(doe_id: int, *, gestation_day: int, recorded_on: date) -> int:
    """A pregnancy recorded for ``doe_id`` on ``recorded_on`` (her purchase
    day: the route records on the farm's today), at ``gestation_day``.
    Returns the breeding record id."""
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


async def pre_kidding_duties(farm_id: int, doe_id: int) -> list[Task]:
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


async def review(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    task: Task,
    **extra: object,
) -> JsonObject:
    resp = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": task.id, **extra},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def notes_of(body: JsonObject) -> list[tuple[int, str, int]]:
    return [
        (json_int(note["animal_id"]), note["kind"], json_int(note["gestation_day"]))
        for note in json_objects(body.get("pregnancy_notes", []))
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


async def et_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    *,
    template: str = ET,
    **extra: object,
) -> httpx.Response:
    return await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "schedule_template_name": template,
            "disease_target": "ET + TT" if template == PRE_KIDDING_ET else template,
            "date": iso(on),
            **extra,
        },
        headers=headers,
    )


# ---------------------------------------------------------------------------
# D2. No unmarked albendazole in early pregnancy; live vaccines flagged
# ---------------------------------------------------------------------------
async def test_the_day_4_deworming_review_marks_a_doe_below_gestation_day_45(
    client: httpx.AsyncClient,
) -> None:
    """Test 1: one doe of three recorded on arrival at gestation 30. On day 4
    (gestation 33) the deworming review marks her NO_BENZIMIDAZOLE, and her
    batch mates are not marked. She stays on the list."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=3)
    batch_id, (doe, mate_1, mate_2) = await buy_batch(client, owner, bought, count=3)
    await record_on_arrival(doe, gestation_day=30, recorded_on=bought)
    deworm = await duty(owner, batch_id, "quarantine_deworm")
    assert deworm.due_date == today()

    body = await review(client, owner, batch_id, deworm)
    assert body["target_animal_ids"] == [doe, mate_1, mate_2]
    assert notes_of(body) == [(doe, "NO_BENZIMIDAZOLE", 33)]
    (note,) = json_objects(body["pregnancy_notes"])
    assert note["animal_tag"] == await tag_of(doe)
    assert note["due_date"] is None


async def test_a_doe_past_gestation_day_45_is_marked_only_for_the_live_vaccines(
    client: httpx.AsyncClient,
) -> None:
    """Test 1, continued: at gestation 50 on arrival (53 on day 4) the
    deworming review marks nobody, but the day-10 PPR and day-30 Goat Pox
    reviews mark her LIVE_VACCINE; the day-40 FMD (killed) marks nobody.
    Re-baselined by quarantine-v2 round A, repair 1 (S1, S2): the vaccines are
    the day-11 steps, reviewed on day 11 after the day-4 drench."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await record_on_arrival(doe, gestation_day=50, recorded_on=bought)

    assert (
        notes_of(
            await review(client, owner, batch_id, await duty(owner, batch_id, "quarantine_deworm"))
        )
        == []
    )
    await drench_all(client, owner, batch_id, bought + timedelta(days=3))
    # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
    # replaced the LIVE_VACCINE mark. The day-11 PPR lists her unmarked (PPR
    # waits only from gestation day 90); the day-11 Goat Pox leaves her out,
    # in kid (LIVE_VACCINE_POSSIBLE_PREGNANCY), and her batch mate too, bought
    # as an adult and not yet scanned open.
    ppr = await review(
        client, owner, batch_id, await duty(owner, batch_id, "quarantine_ppr_vaccine")
    )
    assert notes_of(ppr) == []
    assert ppr["target_animal_ids"] == [doe, mate]
    pox = await review(
        client, owner, batch_id, await duty(owner, batch_id, "quarantine_goat_pox_vaccine")
    )
    assert notes_of(pox) == []
    assert sorted((d["animal_id"], d["reason"]) for d in pox["deferred"]) == [
        (doe, "LIVE_VACCINE_POSSIBLE_PREGNANCY"),
        (mate, "LIVE_VACCINE_POSSIBLE_PREGNANCY"),
    ]
    fmd = await duty(owner, batch_id, "quarantine_fmd_vaccine")
    assert notes_of(await review(client, owner, batch_id, fmd)) == []


async def test_the_marks_read_the_records_date(client: httpx.AsyncClient) -> None:
    """The review's event_date (the form's date box) is the dose day: a doe
    at gestation day 46 today was at day 44 two days ago."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=5)
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    await record_on_arrival(doe, gestation_day=41, recorded_on=bought)
    deworm = await duty(owner, batch_id, "quarantine_deworm")
    assert notes_of(await review(client, owner, batch_id, deworm)) == []
    two_days_ago = today() - timedelta(days=2)
    body = await review(client, owner, batch_id, deworm, event_date=iso(two_days_ago))
    assert notes_of(body) == [(doe, "NO_BENZIMIDAZOLE", NO_ALBENDAZOLE_BEFORE_GESTATION_DAY - 1)]


async def test_a_herd_deworming_round_marks_an_early_pregnant_doe(
    client: httpx.AsyncClient,
) -> None:
    """Test 2: a PREGNANCY_EARLY doe at gestation day 40 is marked on an open
    herd DEWORMING round's targets (the round panel) and its pen review. A
    doe at day 60 and an open doe are not; once excluded, she is not."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    early = json_int((await make_animal(client, owner, tag="PE-40"))["id"])
    later = json_int((await make_animal(client, owner, tag="PE-60"))["id"])
    open_doe = json_int((await make_animal(client, owner, tag="OPEN-1"))["id"])
    await recorded(client, owner, early, today() - timedelta(days=40), today())
    await recorded(client, owner, later, today() - timedelta(days=60), today())
    async with get_sessionmaker()() as db:
        assert (await db.get(Animal, early)).current_bucket == "PREGNANCY_EARLY"  # type: ignore[union-attr]
        round_task = Task(
            farm_id=farm_id,
            title="Deworming round (test)",
            due_date=today(),
            status="PENDING",
            category="DEWORMING",
            auto_generated=True,
        )
        db.add(round_task)
        await db.flush()
        await ensure_round_snapshot(db, round_task)
        await db.commit()
        round_id = round_task.id

    read = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
    assert read.status_code == 200, read.text
    rows = {row["animal_id"]: row for row in read.json()["targets"]}
    assert set(rows) >= {early, later, open_doe}
    assert [(n["kind"], n["gestation_day"]) for n in rows[early]["pregnancy_notes"]] == [
        ("NO_BENZIMIDAZOLE", 40)
    ]
    assert rows[later]["pregnancy_notes"] == []
    assert rows[open_doe]["pregnancy_notes"] == []

    pen = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "PREGNANCY_EARLY",
            "task_id": round_id,
            "round_component": "Deworming",
            "allow_partial": True,
        },
        headers=owner,
    )
    assert pen.status_code == 200, pen.text
    assert notes_of(json_object(pen.json())) == [(early, "NO_BENZIMIDAZOLE", 40)]

    excluded = await client.post(
        f"/api/health/rounds/{round_id}/exclusions",
        json={"animal_ids": [early], "reason": "Pregnant, day 40: vet says closantel later"},
        headers=owner,
    )
    assert excluded.status_code == 200, excluded.text
    read = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
    rows = {row["animal_id"]: row for row in read.json()["targets"]}
    assert rows[early]["pregnancy_notes"] == []


async def test_a_vaccine_round_carries_no_deworming_mark(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    early = json_int((await make_animal(client, owner, tag="PE-30"))["id"])
    await recorded(client, owner, early, today() - timedelta(days=30), today())
    async with get_sessionmaker()() as db:
        round_task = Task(
            farm_id=farm_id,
            title="FMD round (test)",
            due_date=today(),
            status="PENDING",
            category="VACCINE",
            auto_generated=True,
        )
        db.add(round_task)
        await db.flush()
        await ensure_round_snapshot(db, round_task)
        await db.commit()
        round_id = round_task.id
    read = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
    assert read.status_code == 200, read.text
    assert all(row["pregnancy_notes"] == [] for row in read.json()["targets"])


def test_the_mark_kinds_follow_the_programmes() -> None:
    assert pregnancy_note_kinds(["Deworming"], batch_duty=True) == {"NO_BENZIMIDAZOLE"}
    assert pregnancy_note_kinds(["Deworming"], batch_duty=False) == {"NO_BENZIMIDAZOLE"}
    # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
    # replaced the LIVE_VACCINE mark (a doe in kid is left out of a live
    # vaccine), so a live vaccine's review carries no pregnancy mark.
    assert pregnancy_note_kinds(["PPR"], batch_duty=True) == frozenset()
    assert pregnancy_note_kinds(["Goat Pox"], batch_duty=True) == frozenset()
    assert pregnancy_note_kinds([ET], batch_duty=True) == {"PRE_KIDDING_ET"}
    assert pregnancy_note_kinds(["FMD"], batch_duty=True) == frozenset()
    # Herd vaccine rounds carry no live-vaccine mark (Q14); a herd round's ET
    # marks a doe whose pre-kidding ET + TT is near (round 3: the May ET + HS
    # round can come days before it).
    assert pregnancy_note_kinds(["PPR", "Goat Pox"], batch_duty=False) == frozenset()
    assert pregnancy_note_kinds(["PPR", "Goat Pox", ET], batch_duty=False) == {"PRE_KIDDING_ET"}
    assert NO_ALBENDAZOLE_BEFORE_GESTATION_DAY == 45
    # The earliest a pregnancy can be recorded falls inside that window.
    assert MIN_CONFIRMATION_GESTATION_DAYS < NO_ALBENDAZOLE_BEFORE_GESTATION_DAY


async def test_open_pregnancy_days_reads_open_confirmed_unkidded_pregnancies(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today() - timedelta(days=10)
    _batch, (pregnant, kidded, plain) = await buy_batch(client, owner, bought, count=3)
    await record_on_arrival(pregnant, gestation_day=60, recorded_on=bought)
    br = await record_on_arrival(kidded, gestation_day=140, recorded_on=bought)
    kidding = await post_kidding(client, owner, br, date=iso(bought + timedelta(days=4)))
    assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        days = await open_pregnancy_days(db, farm_id, [pregnant, kidded, plain], today())
        # Served after the reference day: not yet a pregnancy on it.
        before = await open_pregnancy_days(db, farm_id, [pregnant], bought - timedelta(days=61))
    assert days == {pregnant: 70}
    assert before == {}


# ---------------------------------------------------------------------------
# D1. The day-20 ET + Tetanus and the pre-kidding ET + TT
# ---------------------------------------------------------------------------
async def test_at_gestation_90_on_arrival_both_duties_carry_the_overlap(
    client: httpx.AsyncClient,
) -> None:
    """Test 3: recorded on arrival at gestation 106, her first pre-kidding
    dose is due on arrival + 4 (expected kidding - 40), the batch's ET + TT
    dose 1 on arrival + 3 (quarantine-v2 round A, repair 1, S1: the day-4
    dose in the old day-20 dose's place, 16 days earlier, so she is 16 days
    further on). The pre-kidding duty names the batch dose's date, and the
    batch review marks her PRE_KIDDING_ET with her duty's date. Her booster
    (arrival + 19) is 16 days after the batch dose: no clause."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today() - timedelta(days=3)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await record_on_arrival(doe, gestation_day=106, recorded_on=bought)
    et_duty = await duty(owner, batch_id, "quarantine_et_dose1")
    assert et_duty.due_date == bought + timedelta(days=3) == today()

    first, booster = await pre_kidding_duties(farm_id, doe)
    assert first.due_date == bought + timedelta(days=4)
    assert first.title_args == {
        "tag": await tag_of(doe),
        "due_date": iso(first.due_date),
        "batch_et_due": iso(et_duty.due_date),
    }
    assert booster.due_date == bought + timedelta(days=19)
    assert "batch_et_due" not in booster.title_args
    assert "recent_et_dose" not in booster.title_args
    # The English title keeps its text; the clients render the clause.
    assert first.title == f"Pre-kidding ET+TT vaccine: {await tag_of(doe)}"

    body = await review(client, owner, batch_id, et_duty)
    assert body["target_animal_ids"] == [doe, mate]
    (note,) = json_objects(body["pregnancy_notes"])
    assert note == {
        "animal_id": doe,
        "animal_tag": await tag_of(doe),
        "gestation_day": 109,
        "kind": "PRE_KIDDING_ET",
        "due_date": iso(first.due_date),
    }


async def test_the_route_records_the_batch_overlap_on_the_pre_kidding_duty(
    client: httpx.AsyncClient,
) -> None:
    """Test 3 through the route (recorded on the farm's today): bought today
    at gestation 106, the batch's ET + TT dose 1 is due today + 3 and her
    first pre-kidding dose today + 4 (re-baselined, S1)."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today()
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    await recorded(client, owner, doe, bought - timedelta(days=106), bought)
    et_duty = await duty(owner, batch_id, "quarantine_et_dose1")
    first, _booster = await pre_kidding_duties(farm_id, doe)
    assert first.due_date == today() + timedelta(days=4)
    assert first.title_args["batch_et_due"] == iso(et_duty.due_date)
    assert et_duty.due_date == today() + timedelta(days=3)


async def test_a_doe_outside_the_window_gets_no_clause_and_no_mark(
    client: httpx.AsyncClient,
) -> None:
    """At gestation 76 on arrival her first pre-kidding dose is due on
    arrival + 34, 31 days after the batch's day-4 dose (re-baselined, S1):
    nothing links them."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today() - timedelta(days=3)
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    await record_on_arrival(doe, gestation_day=76, recorded_on=bought)
    for task in await pre_kidding_duties(farm_id, doe):
        assert set(task.title_args) == {"tag", "due_date"}
    et_duty = await duty(owner, batch_id, "quarantine_et_dose1")
    assert notes_of(await review(client, owner, batch_id, et_duty)) == []


async def test_her_pre_kidding_dose_is_marked_on_the_batch_review_and_a_repeat_needs_the_vet(
    client: httpx.AsyncClient,
) -> None:
    """Tests 4 and 5: bought 5 days ago at gestation 106 (re-baselined, S1:
    the day-4 ET + TT dose 1 in the old day-20 dose's place), her first
    pre-kidding dose (arrival + 4, yesterday) is recorded through its duty.
    The batch's overdue ET + TT dose 1 review keeps her, marks her "had
    pre-kidding ET + TT" with that date, and still marks her booster due in
    14 days. Recording the batch dose today is refused for her (one day after
    her ET + TT) unless the vet ordered it."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today() - timedelta(days=5)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await record_on_arrival(doe, gestation_day=106, recorded_on=bought)
    first, booster = await pre_kidding_duties(farm_id, doe)
    yesterday = today() - timedelta(days=1)
    assert first.due_date == yesterday
    given = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "task_id": first.id,
            "date": iso(yesterday),
            "product_name": "Raksha ET+TT",
        },
        headers=owner,
    )
    assert given.status_code == 201, given.text

    et_duty = await duty(owner, batch_id, "quarantine_et_dose1")
    body = await review(client, owner, batch_id, et_duty)
    assert body["target_animal_ids"] == [doe, mate]
    assert body["already_dosed"] == [
        {
            "animal_id": doe,
            "animal_tag": await tag_of(doe),
            "component": PRE_KIDDING_ET,
            "date": iso(yesterday),
            "left_out": False,
            # quarantine-v2 (round A): a drench mark's product; none here.
            "product_name": None,
        }
    ]
    assert booster.due_date == today() + timedelta(days=14)
    assert [(note["kind"], note["due_date"]) for note in body["pregnancy_notes"]] == [
        ("PRE_KIDDING_ET", iso(booster.due_date))
    ]
    # Before anyone doses, the review says the record will need the vet's word.
    assert body["recent_et_doses"] == [
        {"animal_id": doe, "animal_tag": await tag_of(doe), "date": iso(yesterday)}
    ]

    refused = await record_batch_duty(client, owner, batch_id, et_duty, [doe, mate], today())
    assert refused.status_code == 409, refused.text
    tag = await tag_of(doe)
    assert refused.json()["detail"] == ET_REPEAT_DETAIL.format(animals=f"{tag} on {iso(yesterday)}")
    assert refused.json()["reason"] == "ET_REPEAT"
    assert refused.json()["params"] == {"tags": [tag], "dates": [iso(yesterday)], "more": 0}
    async with get_sessionmaker()() as db:
        written = (
            await db.execute(select(HealthEvent.id).where(HealthEvent.animal_id == mate))
        ).all()
    assert written == []

    acked = await record_batch_duty(
        client, owner, batch_id, et_duty, [doe, mate], today(), et_repeat_acknowledged=True
    )
    assert acked.status_code == 201, acked.text
    assert sorted(row["animal_id"] for row in acked.json()) == [doe, mate]


async def test_a_recent_et_dose_is_named_on_the_pre_kidding_duty(
    client: httpx.AsyncClient,
) -> None:
    """A doe on the farm had ET five days ago (the herd's ET + HS round) and
    is recorded pregnant today at gestation 120: her first pre-kidding dose
    is due today, five days after it, so the duty names it. Her booster
    (today + 15) is 20 days after it: no clause."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    doe = json_int((await make_animal(client, owner, tag="ON-FARM-1"))["id"])
    five_days_ago = today() - timedelta(days=5)
    assert (await et_dose(client, owner, doe, five_days_ago)).status_code == 201
    await recorded(client, owner, doe, today() - timedelta(days=120), today())
    first, booster = await pre_kidding_duties(farm_id, doe)
    assert first.due_date == today()
    assert first.title_args["recent_et_dose"] == iso(five_days_ago)
    assert "batch_et_due" not in first.title_args
    assert booster.due_date == today() + timedelta(days=15)
    assert set(booster.title_args) == {"tag", "due_date"}


# ---------------------------------------------------------------------------
# 5. The ET-repeat recording guard
# ---------------------------------------------------------------------------
async def test_a_second_et_dose_five_days_later_needs_the_vets_word(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = json_int((await make_animal(client, owner, tag="ET-1"))["id"])
    first_day = today() - timedelta(days=5)
    assert (await et_dose(client, owner, animal, first_day)).status_code == 201

    refused = await et_dose(client, owner, animal, today(), template=PRE_KIDDING_ET)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == (
        f"Already had an ET dose within 14 days of this date: ET-1 on {iso(first_day)}. "
        "Record it again with et_repeat_acknowledged only if the vet ordered another dose"
    )
    assert refused.json()["code"] == "LIFECYCLE_CONFLICT"
    assert refused.json()["reason"] == "ET_REPEAT"

    # The same ET programme again, or a record dated before the first one.
    assert (await et_dose(client, owner, animal, today())).status_code == 409
    assert (await et_dose(client, owner, animal, first_day - timedelta(days=3))).status_code == 409

    acked = await et_dose(
        client, owner, animal, today(), template=PRE_KIDDING_ET, et_repeat_acknowledged=True
    )
    assert acked.status_code == 201, acked.text


async def test_a_kids_et_booster_18_days_later_is_not_blocked(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    kid = json_int((await make_animal(client, owner, tag="KID-1"))["id"])
    assert (await et_dose(client, owner, kid, today() - timedelta(days=18))).status_code == 201
    booster = await et_dose(client, owner, kid, today())
    assert booster.status_code == 201, booster.text
    # The window is 14 days either side: 15 days apart is a course.
    other = json_int((await make_animal(client, owner, tag="DOE-15"))["id"])
    assert (await et_dose(client, owner, other, today() - timedelta(days=15))).status_code == 201
    assert (
        await et_dose(client, owner, other, today(), template=PRE_KIDDING_ET)
    ).status_code == 201
    assert ET_REPEAT_WINDOW_DAYS == 14


async def test_other_vaccines_and_an_hs_only_record_are_not_guarded(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = json_int((await make_animal(client, owner, tag="HS-1"))["id"])
    assert (await et_dose(client, owner, animal, today() - timedelta(days=2))).status_code == 201
    hs = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": animal,
            "type": "VACCINE",
            "schedule_template_name": "Haemorrhagic Septicaemia (HS)",
            "disease_target": "Haemorrhagic Septicaemia (HS)",
            "date": iso(today()),
        },
        headers=owner,
    )
    assert hs.status_code == 201, hs.text


async def test_an_unlinked_et_record_without_a_template_is_guarded_by_its_text(
    client: httpx.AsyncClient,
) -> None:
    """A templateless dose whose product names ET (an ambiguous 'ET + HS'
    product binds no template) counts both ways."""
    owner = await owner_with_farm(client)
    animal = json_int((await make_animal(client, owner, tag="TXT-1"))["id"])
    first = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": animal,
            "type": "VACCINE",
            "product_name": "Raksha ET + HS",
            "date": iso(today() - timedelta(days=3)),
        },
        headers=owner,
    )
    assert first.status_code == 201, first.text
    assert first.json()[0]["schedule_template_name"] is None
    assert (await et_dose(client, owner, animal, today())).status_code == 409


async def test_a_pen_record_names_every_flagged_animal(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    ids = [
        json_int((await make_animal(client, owner, tag=f"PEN-{n}", bucket="FOUNDATION"))["id"])
        for n in (1, 2, 3)
    ]
    two_days_ago = today() - timedelta(days=2)
    for animal in ids[:2]:
        assert (await et_dose(client, owner, animal, two_days_ago)).status_code == 201
    reviewed = await client.post(
        PREVIEW, json={"scope": "bucket", "bucket": "FOUNDATION"}, headers=owner
    )
    assert reviewed.status_code == 200, reviewed.text
    payload: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": reviewed.json()["target_animal_ids"],
        "type": "VACCINE",
        "schedule_template_name": ET,
        "disease_target": ET,
        "date": iso(today()),
    }
    refused = await client.post(EVENTS, json=payload, headers=owner)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"] == {
        "tags": ["PEN-1", "PEN-2"],
        "dates": [iso(two_days_ago)] * 2,
        "more": 0,
    }
    assert (
        await client.post(EVENTS, json={**payload, "et_repeat_acknowledged": True}, headers=owner)
    ).status_code == 201


async def test_a_herd_et_round_review_marks_a_doe_after_her_pre_kidding_dose(
    client: httpx.AsyncClient,
) -> None:
    """Q4's example: a doe's pre-kidding booster six days before the May
    ET + HS round. hfu-08 re-baseline (register Q4: the pre-kidding dose
    counts as ET everywhere): the round credits her ET from that dose, so it
    asks her for HS only. The review's mark still guards an ET-containing
    dose the round's credit cannot read: a pen mate's ET + TT dose recorded
    six days ago without its template (the credit reads linked doses only).
    The round's ET review names that goat before anyone doses (its HS review
    does not), and the round's ET record for her pen needs the vet's word."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    doe = json_int((await make_animal(client, owner, tag="Q4-DOE"))["id"])
    typed = json_int((await make_animal(client, owner, tag="Q4-TYPED"))["id"])
    other = json_int((await make_animal(client, owner, tag="Q4-OTHER"))["id"])
    six_days_ago = today() - timedelta(days=6)
    assert (
        await et_dose(client, owner, doe, six_days_ago, template=PRE_KIDDING_ET)
    ).status_code == 201
    assert (await unlinked_et_dose(client, owner, typed, six_days_ago)).status_code == 201
    async with get_sessionmaker()() as db:
        round_task = Task(
            farm_id=farm_id,
            title="ET + HS pre-monsoon round (test)",
            due_date=today(),
            status="PENDING",
            category="VACCINE",
            auto_generated=True,
        )
        db.add(round_task)
        await db.flush()
        await ensure_round_snapshot(db, round_task)
        await db.commit()
        round_id = round_task.id

    async def pen_review(component: str) -> JsonObject:
        resp = await client.post(
            PREVIEW,
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "task_id": round_id,
                "round_component": component,
                "allow_partial": True,
            },
            headers=owner,
        )
        assert resp.status_code == 200, resp.text
        return json_object(resp.json())

    et_review = await pen_review(ET)
    assert et_review["target_animal_ids"] == [typed, other]
    assert et_review["recent_et_doses"] == [
        {"animal_id": typed, "animal_tag": "Q4-TYPED", "date": iso(six_days_ago)}
    ]
    assert (await pen_review("Haemorrhagic Septicaemia (HS)"))["recent_et_doses"] == []
    refused = await record_round_component(
        client, owner, round_id, bucket="FOUNDATION", component=ET, on=today()
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["tags"] == ["Q4-TYPED"]
    hs = await record_round_component(
        client,
        owner,
        round_id,
        bucket="FOUNDATION",
        component="Haemorrhagic Septicaemia (HS)",
        on=today(),
    )
    assert hs.status_code == 201, hs.text


async def unlinked_et_dose(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, on: date
) -> httpx.Response:
    """An ET + TT dose recorded without a schedule template: its text names
    ET and TT, so the record stays unlinked, and the herd rounds' credit
    (linked doses only) cannot read it, while the ET repeat guard does."""
    return await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "disease_target": "ET + TT",
            "date": iso(on),
        },
        headers=headers,
    )


async def q4_round(client: httpx.AsyncClient) -> tuple[Headers, int, int, int]:
    """Q4's example on a fresh farm: a doe (FOUNDATION) whose ET + TT dose
    was six days ago, a pen mate, and a started ET + HS round due today.
    Returns (owner, doe, other, round id). hfu-08 re-baseline: her dose is
    recorded without its template, so the round still asks her for ET (a
    linked pre-kidding dose is her ET dose since hfu-08, register Q4, and
    the round credits it)."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    doe = json_int((await make_animal(client, owner, tag="Q4-DOE"))["id"])
    other = json_int((await make_animal(client, owner, tag="Q4-OTHER"))["id"])
    assert (
        await unlinked_et_dose(client, owner, doe, today() - timedelta(days=6))
    ).status_code == 201
    async with get_sessionmaker()() as db:
        round_task = Task(
            farm_id=farm_id,
            title="ET + HS pre-monsoon round (test)",
            due_date=today(),
            status="PENDING",
            category="VACCINE",
            auto_generated=True,
        )
        db.add(round_task)
        await db.flush()
        await ensure_round_snapshot(db, round_task)
        await db.commit()
        return owner, doe, other, round_task.id


async def leave_out(
    client: httpx.AsyncClient, headers: Headers, round_id: int, animal_id: int
) -> None:
    resp = await client.post(
        f"/api/health/rounds/{round_id}/exclusions",
        json={"animal_ids": [animal_id], "reason": "Vet: no second ET, had pre-kidding ET + TT"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


async def test_her_hs_is_recorded_before_she_is_left_out_of_the_rounds_et(
    client: httpx.AsyncClient,
) -> None:
    """R1 (docs/field-workflows.md, Q4): when the vet says no second ET for a
    doe on the May ET + HS round, the HS for her pen is recorded first and she
    is left out before the ET record. She keeps her HS dose, her pen mate gets
    both, and the round closes without a second ET for her."""
    owner, doe, other, round_id = await q4_round(client)
    hs = await record_round_component(
        client,
        owner,
        round_id,
        bucket="FOUNDATION",
        component="Haemorrhagic Septicaemia (HS)",
        on=today(),
    )
    assert hs.status_code == 201, hs.text
    await leave_out(client, owner, round_id, doe)
    et = await record_round_component(
        client, owner, round_id, bucket="FOUNDATION", component=ET, on=today()
    )
    assert et.status_code == 201, et.text
    assert [json_int(event["animal_id"]) for event in json_objects(et.json())] == [other]
    progress = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
    assert progress.status_code == 200, progress.text
    body = json_object(progress.json())
    assert body["task_status"] == "DONE"
    targets = {json_int(row["animal_id"]): row for row in json_objects(body["targets"])}
    assert targets[doe]["covered_components"] == ["Haemorrhagic Septicaemia (HS)"]
    assert targets[doe]["exclusion_reason"] is not None
    assert sorted(targets[other]["covered_components"]) == sorted(
        [ET, "Haemorrhagic Septicaemia (HS)"]
    )


async def test_leaving_her_out_first_drops_her_from_the_rounds_hs_too(
    client: httpx.AsyncClient,
) -> None:
    """Why the guide orders it so: an exclusion has no component, so a doe
    left out before the HS is recorded is off the HS review as well, and the
    round can close without her HS dose."""
    owner, doe, other, round_id = await q4_round(client)
    await leave_out(client, owner, round_id, doe)
    resp = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": "Haemorrhagic Septicaemia (HS)",
            "allow_partial": True,
        },
        headers=owner,
    )
    assert resp.status_code == 200, resp.text
    assert json_object(resp.json())["target_animal_ids"] == [other]


async def test_a_pen_set_review_of_an_et_product_lists_recent_et_doses(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    animal = json_int((await make_animal(client, owner, tag="SET-1"))["id"])
    assert (await et_dose(client, owner, animal, today() - timedelta(days=3))).status_code == 201

    async def pen(product: str, kind: str = "VACCINE") -> JsonObject:
        resp = await client.post(
            PREVIEW,
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "repeat_check": {"type": kind, "date": iso(today()), "product_name": product},
                "allow_partial": True,
            },
            headers=owner,
        )
        assert resp.status_code == 200, resp.text
        return json_object(resp.json())

    assert [row["animal_id"] for row in (await pen("Raksha ET"))["recent_et_doses"]] == [animal]
    assert (await pen("Raksha HS"))["recent_et_doses"] == []
    assert (await pen("Albendazole", "DEWORMING"))["recent_et_doses"] == []


def test_the_refusal_is_bounded() -> None:
    day = date(2026, 5, 10)
    flagged = [(f"B9-{n:02d}", day) for n in range(1, ET_REPEAT_LISTED + 4)]
    refusal = et_repeat_refusal(flagged)
    assert isinstance(refusal, ReasonedHTTPException)
    assert refusal.status_code == 409
    listed = ", ".join(f"B9-{n:02d} on 2026-05-10" for n in range(1, ET_REPEAT_LISTED + 1))
    assert refusal.detail == ET_REPEAT_DETAIL.format(animals=f"{listed} and 3 more")
    assert refusal.params == {
        "tags": [f"B9-{n:02d}" for n in range(1, ET_REPEAT_LISTED + 1)],
        "dates": ["2026-05-10"] * ET_REPEAT_LISTED,
        "more": 3,
    }


def test_which_doses_give_et() -> None:
    assert dose_gives_et(
        template_name=ET, schedule_template_name=None, product_name=None, disease_target=None
    )
    assert dose_gives_et(
        template_name=PRE_KIDDING_ET,
        schedule_template_name=None,
        product_name=None,
        disease_target=None,
    )
    # A linked template decides, whatever the text says.
    assert not dose_gives_et(
        template_name="Haemorrhagic Septicaemia (HS)",
        schedule_template_name=None,
        product_name="ET + HS",
        disease_target=None,
    )
    assert dose_gives_et(
        template_name=None,
        schedule_template_name=None,
        product_name="Raksha-ET",
        disease_target=None,
    )
    assert not dose_gives_et(
        template_name=None,
        schedule_template_name=None,
        product_name="Raksha PPR",
        disease_target=None,
    )


# ---------------------------------------------------------------------------
# Review r2. The pre-kidding booster duty is her course's second dose
# ---------------------------------------------------------------------------
async def record_duty(
    client: httpx.AsyncClient, headers: Headers, task: Task, on: date, **extra: object
) -> httpx.Response:
    """Record a pre-kidding duty for its doe on ``on``, as its Record button
    does (one animal, linked to the duty)."""
    return await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": task.animal_id,
            "type": "VACCINE",
            "task_id": task.id,
            "product_name": "ET+Tetanus",
            "date": iso(on),
            **extra,
        },
        headers=headers,
    )


async def scanned_pregnancy(
    client: httpx.AsyncClient, headers: Headers, tag: str, *, bred_days_ago: int
) -> tuple[int, Task, Task]:
    """A doe served on the farm ``bred_days_ago`` days ago and scanned
    pregnant on her scan day (the scan path); her (id, first pre-kidding
    duty, booster duty)."""
    from .test_e2e_lifecycle_audit import breed, confirm_pregnancy
    from .test_e2e_lifecycle_audit import make_animal as farm_animal

    doe = json_int((await farm_animal(client, headers, tag))["id"])
    buck = json_int((await farm_animal(client, headers, f"{tag}-B", sex="M"))["id"])
    bred = await breed(client, headers, doe, buck, today() - timedelta(days=bred_days_ago))
    await confirm_pregnancy(client, headers, json_int(bred["id"]))
    first, booster = await pre_kidding_duties(await farm_id_of(headers), doe)
    return doe, first, booster


async def task_status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


@pytest.mark.parametrize("days_late", [1, 2, 5])
async def test_the_scan_paths_booster_on_its_day_after_a_late_first_dose_is_saved(
    client: httpx.AsyncClient, days_late: int
) -> None:
    """Served 125 days ago: the first pre-kidding dose was due 15 days ago and
    the booster today. The record route never takes a linked dose before its
    date, so a first dose can only be late, and the booster's date does not
    move: given 1-5 days late, the booster on its own day is 14-10 days after
    it. That is the course the app scheduled, not a second ET dose, so it is
    saved without the vet's tick (the base saved it too)."""
    owner = await owner_with_farm(client)
    _doe, first, booster = await scanned_pregnancy(
        client, owner, f"SCAN-{days_late}", bred_days_ago=125
    )
    assert first.due_date == today() - timedelta(days=15)
    assert booster.due_date == today()
    given = await record_duty(client, owner, first, first.due_date + timedelta(days=days_late))
    assert given.status_code == 201, given.text
    boosted = await record_duty(client, owner, booster, booster.due_date)
    assert boosted.status_code == 201, (days_late, boosted.text)
    assert await task_status(booster.id) == "DONE"
    assert ET_COURSE_BOOSTER_MIN_GAP_DAYS == 10


async def test_a_booster_closer_than_10_days_after_the_first_dose_still_needs_the_vet(
    client: httpx.AsyncClient,
) -> None:
    """A first dose 6 days late leaves the booster 9 days after it: closer
    than any course, so the guard asks for the vet's word as before."""
    owner = await owner_with_farm(client)
    _doe, first, booster = await scanned_pregnancy(client, owner, "SCAN-6", bred_days_ago=125)
    given_on = first.due_date + timedelta(days=6)
    assert (await record_duty(client, owner, first, given_on)).status_code == 201
    refused = await record_duty(client, owner, booster, booster.due_date)
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ET_REPEAT"
    assert refused.json()["params"]["dates"] == [iso(given_on)]
    assert await task_status(booster.id) == "PENDING"
    acked = await record_duty(client, owner, booster, booster.due_date, et_repeat_acknowledged=True)
    assert acked.status_code == 201, acked.text


async def test_a_booster_that_would_be_her_third_et_dose_still_needs_the_vet(
    client: httpx.AsyncClient,
) -> None:
    """First dose on its day (15 days ago), then another ET dose 3 days later
    on the vet's word: today's booster is 12 days after that one, and would
    be her third ET dose in 15 days, so it is refused unmarked."""
    owner = await owner_with_farm(client)
    doe, first, booster = await scanned_pregnancy(client, owner, "SCAN-3RD", bred_days_ago=125)
    assert (await record_duty(client, owner, first, first.due_date)).status_code == 201
    extra_day = first.due_date + timedelta(days=3)
    extra = await et_dose(client, owner, doe, extra_day, et_repeat_acknowledged=True)
    assert extra.status_code == 201, extra.text
    refused = await record_duty(client, owner, booster, booster.due_date)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["dates"] == [iso(extra_day)]


async def test_a_booster_after_the_batch_dose_that_stood_in_for_it_still_needs_the_vet(
    client: httpx.AsyncClient,
) -> None:
    """Re-baselined by quarantine-v2 round A, repair 1 (S1): the batch's ET +
    TT is dose 1 on day 4 and the booster on day 25. Recorded on arrival at
    gestation 100: her first pre-kidding dose is due on day 11 and her booster
    on day 26, the day after the batch's booster. She had the batch's dose 1,
    her first pre-kidding dose (on the vet's word, 7 days later) and the
    batch's booster (on the vet's word, 14 days after that): the batch
    booster was her third ET dose. Her own booster given late, 11 days after
    the batch booster, would be her fourth, so it is refused unmarked."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today() - timedelta(days=35)
    batch_id, (doe, mate) = await buy_batch(client, owner, bought, count=2)
    await record_on_arrival(doe, gestation_day=100, recorded_on=bought)
    first, booster = await pre_kidding_duties(farm_id, doe)
    dose1 = await duty(owner, batch_id, "quarantine_et_dose1")
    et_booster = await duty(owner, batch_id, "quarantine_et_booster")
    assert (first.due_date, et_booster.due_date, booster.due_date) == (
        bought + timedelta(days=10),
        bought + timedelta(days=24),
        bought + timedelta(days=25),
    )
    batch_given = await record_batch_duty(
        client, owner, batch_id, dose1, [doe, mate], dose1.due_date, disease_target="ET + TT"
    )
    assert batch_given.status_code == 201, batch_given.text
    # Her dose 1 makes the day-25 booster hers too: her booster duty names it.
    refreshed = {task.id: task for task in await pre_kidding_duties(farm_id, doe)}
    assert refreshed[booster.id].title_args.get("batch_et_due") == iso(et_booster.due_date)
    first_given = await record_duty(
        client, owner, first, first.due_date, et_repeat_acknowledged=True
    )
    assert first_given.status_code == 201, first_given.text
    booster_given = await record_batch_duty(
        client,
        owner,
        batch_id,
        et_booster,
        [doe, mate],
        et_booster.due_date,
        disease_target="ET + TT",
        et_repeat_acknowledged=True,
    )
    assert booster_given.status_code == 201, booster_given.text
    refused = await record_duty(client, owner, booster, today())
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["dates"] == [iso(et_booster.due_date)]


async def test_only_the_booster_duty_counts_as_the_courses_second_dose(
    client: httpx.AsyncClient,
) -> None:
    """The same dose 13 days after the first, recorded without the booster
    duty, is guarded as before; and an ET dose dated after the booster's
    record date is never the course's first dose."""
    owner = await owner_with_farm(client)
    doe, first, _booster = await scanned_pregnancy(client, owner, "SCAN-FREE", bred_days_ago=125)
    given_on = first.due_date + timedelta(days=2)
    assert (await record_duty(client, owner, first, given_on)).status_code == 201
    unlinked = await et_dose(client, owner, doe, today(), template=PRE_KIDDING_ET)
    assert unlinked.status_code == 409, unlinked.text
    assert unlinked.json()["params"]["dates"] == [iso(given_on)]

    # Her first dose never given; one ET dose two days after the date the
    # booster is recorded under.
    other, _other_first, other_booster = await scanned_pregnancy(
        client, owner, "SCAN-AFTER", bred_days_ago=130
    )
    assert other_booster.due_date == today() - timedelta(days=5)
    later = today() - timedelta(days=3)
    assert (await et_dose(client, owner, other, later)).status_code == 201
    backdated = await record_duty(client, owner, other_booster, other_booster.due_date)
    assert backdated.status_code == 409, backdated.text
    assert backdated.json()["params"]["dates"] == [iso(later)]


# ---------------------------------------------------------------------------
# Rider 9. The batch-duty review takes the record's date
# ---------------------------------------------------------------------------
async def test_a_round_dose_after_a_backdated_duty_record_keeps_the_animal_on_it(
    client: httpx.AsyncClient,
) -> None:
    """Test 6: batch bought 35 days ago. The first animal joined the open Goat
    Pox round on the vet's order and was dosed there on quarantine day 33.
    The day-11 Goat Pox duty (re-baselined, S1) recorded with date day 11 gave
    it the batch dose before that: the review for day 11 and the record keep
    it."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today() - timedelta(days=35)
    # herd-round-deferrals-and-spacing re-baseline: bucks, since a doe bought
    # as an adult may be in kid for 213 days and the one deferral rule leaves
    # her out of goat pox (a live vaccine) on the round and the duty alike.
    batch_id, animals = await buy_batch(client, owner, bought, count=2, sex="M")
    # quarantine-v2 round A, repair 1 (S2, S3): the day-4 drench first.
    await seed_quarantine_drench(batch_id)
    # The round needs a member of its own; the batch is in quarantine.
    await make_animal(client, owner, tag="HERD-1")
    async with get_sessionmaker()() as db:
        round_task = Task(
            farm_id=farm_id,
            title="Goat Pox round (test)",
            due_date=bought,
            status="PENDING",
            category="VACCINE",
            auto_generated=True,
        )
        db.add(round_task)
        await db.flush()
        await ensure_round_snapshot(db, round_task)
        await db.commit()
        round_id = round_task.id
    added = await client.post(
        f"/api/health/rounds/{round_id}/targets",
        json={
            "animal_ids": animals[:1],
            "reason": "Vet ordered it: outbreak in the village",
            "quarantine_acknowledged": True,
        },
        headers=owner,
    )
    assert added.status_code == 200, added.text
    day_33 = bought + timedelta(days=32)
    dosed = await record_round_component(
        client, owner, round_id, bucket="QUARANTINE", component="Goat Pox", on=day_33
    )
    assert dosed.status_code == 201, dosed.text

    goat_pox = await duty(owner, batch_id, "quarantine_goat_pox_vaccine")
    day_30 = bought + timedelta(days=10)
    assert goat_pox.due_date == day_30
    # Reviewed for today, the animal dosed on day 33 is left out (hfu-17).
    today_review = await review(client, owner, batch_id, goat_pox)
    assert today_review["target_animal_ids"] == animals[1:]
    # Reviewed for the record's date, day 11, it is not.
    dated = await review(client, owner, batch_id, goat_pox, event_date=iso(day_30))
    assert dated["target_animal_ids"] == animals
    assert dated["already_dosed"] == []
    recorded_ = await record_batch_duty(client, owner, batch_id, goat_pox, animals, day_30)
    assert recorded_.status_code == 201, recorded_.text
    assert sorted(row["animal_id"] for row in recorded_.json()) == animals


async def test_event_date_belongs_to_a_linked_duty_review(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    await make_animal(client, owner, tag="X-1")
    resp = await client.post(
        PREVIEW,
        json={"scope": "bucket", "bucket": "FOUNDATION", "event_date": iso(today())},
        headers=owner,
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.parametrize("gestation_day", [92, 93, 106, 121, 133, 134])
async def test_the_documented_overlap_range_is_what_the_code_gives(
    client: httpx.AsyncClient, gestation_day: int
) -> None:
    """Recorded on arrival anywhere in about gestation 93-133, one of her
    pre-kidding doses falls within 14 days of the batch's day-4 ET + TT dose
    1. Re-baselined by quarantine-v2 round A, repair 1 (S1, INV8): the day-4
    dose took the day-20 dose's place, and a batch step counts only when it
    will dose her, so from gestation day 134 on arrival (her quiet period from
    EKD-13 holds day 4) no clause names it."""
    owner = await owner_with_farm(client)
    farm_id = await farm_id_of(owner)
    bought = today() - timedelta(days=1)
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    await record_on_arrival(doe, gestation_day=gestation_day, recorded_on=bought)
    et_due = (await duty(owner, batch_id, "quarantine_et_dose1")).due_date
    clauses = [
        task.title_args.get("batch_et_due") for task in await pre_kidding_duties(farm_id, doe)
    ]
    assert (iso(et_due) in clauses) is (93 <= gestation_day <= 133)


def test_q14_states_each_mark_with_the_codes_numbers() -> None:
    """docs/clinical-signoff.md Q14 gains one sentence per mark; its options
    stay on the page (signoff-answers: decided on 18 December 2026)."""
    from .test_clinical_signoff_doc import decision_fields, squash

    current = squash(decision_fields("Q14")["Current behaviour"])
    for phrase in (
        # health-07 (register H07-VALUES): the farm's drug in the albendazole's place.
        f"a doe below gestation day {NO_ALBENDAZOLE_BEFORE_GESTATION_DAY} on the dose day "
        "is marked \"no albendazole for this doe: fenbendazole in its place, with the farm's "
        'second dewormer"',
        # herd-round-deferrals-and-spacing re-baseline: the one deferral rule
        # replaced the live-vaccine mark. quarantine-v2 round A, repair 1 (S10):
        # PPR and Goat Pox share their protocol day.
        f"On the day-{QUARANTINE_STEP_BY_KEY['quarantine_ppr_vaccine'].day} PPR and Goat Pox "
        "no mark is shown any more: the deferral rule above leaves her out of the live vaccine "
        "instead, and the review lists why",
        f"pending and due within {ET_REPEAT_WINDOW_DAYS} days of the dose day, or overdue, is "
        "marked with its date: give one ET dose and record it once",
        f"within {ET_REPEAT_WINDOW_DAYS} days of another, before or after it",
        "`_pre_kidding_et_overlap` in `backend/app/services/breeding.py`",
        "recorded on arrival at about gestation day 93 to 133",
    ):
        assert phrase in current, f"Q14 lacks {phrase!r}"
    assert "nothing links it to her pregnancy" not in current
    options = squash(decision_fields("Q14")["Options"])
    assert "Leave a doe recorded pregnant out of the quarantine's albendazole" in options
    assert decision_fields("Q14")["Answer"].strip().startswith("Decided 2026-12-18: ")


def test_q14_and_the_field_guide_say_the_booster_after_a_late_first_dose_is_saved() -> None:
    """Review r2: Q14 states the course-booster rule with the code's number,
    lists the constant, and keeps the spacing an open question; the field
    guide tells the crew the booster is saved on its day."""
    from pathlib import Path

    from .test_clinical_signoff_doc import checked_rows, decision_fields, squash

    current = squash(decision_fields("Q14")["Current behaviour"])
    for phrase in (
        "The pre-kidding booster recorded from its duty is her course's second dose, not a repeat",
        f"the only ET dose of her course came at least {ET_COURSE_BOOSTER_MIN_GAP_DAYS} days "
        "before it (`ET_COURSE_BOOSTER_MIN_GAP_DAYS` in `backend/app/services/health.py`)",
        "or one that would be her third ET dose, still needs the box",
    ):
        assert phrase in current, f"Q14 lacks {phrase!r}"
    options = squash(decision_fields("Q14")["Options"])
    assert "move the booster to 15 days after a late first dose instead" in options
    stated = {row[0]: row[1] for row in checked_rows("constants")}
    assert stated["ET_COURSE_BOOSTER_MIN_GAP_DAYS"] == str(ET_COURSE_BOOSTER_MIN_GAP_DAYS)
    assert stated["ET_REPEAT_WINDOW_DAYS"] == str(ET_REPEAT_WINDOW_DAYS)

    guide = (Path(__file__).resolve().parents[2] / "docs" / "field-workflows.md").read_text()
    section = guide.split("## A pregnant doe in quarantine", 1)[1].split("\n## ", 1)[0]
    flat = " ".join(section.split())
    assert "Her pre-kidding booster is saved on its day." in flat
    assert f"at least {ET_COURSE_BOOSTER_MIN_GAP_DAYS} days before" in flat


def test_the_field_guide_explains_the_marks() -> None:
    """docs/field-workflows.md says what each mark means to the crew."""
    from pathlib import Path

    guide = (Path(__file__).resolve().parents[2] / "docs" / "field-workflows.md").read_text()
    section = guide.split("## A pregnant doe in quarantine", 1)[1].split("\n## ", 1)[0]
    flat = " ".join(section.split())
    for phrase in (
        f"below day {NO_ALBENDAZOLE_BEFORE_GESTATION_DAY} of her pregnancy",
        # herd-round-deferrals-and-spacing re-baseline: the guide's P4 says
        # which vaccines wait for her, in place of the live-vaccine mark.
        "She gets no Goat Pox while she is, or may be, in kid, no PPR from day 90 of her "
        "pregnancy, and no vaccine at all from 2 weeks before kidding to 2 weeks after",
        "Give one ET dose, record it once, and ask the vet which",
        f"within {ET_REPEAT_WINDOW_DAYS} days of another",
        "The vet ordered another ET dose",
        "Had pre-kidding ET + TT on",
        # R1: an exclusion is round-wide, so the guide orders the other
        # vaccines first. herd-vaccines-01-cadence re-baseline: the May round
        # asks ET only, so the guide's example is a round of two vaccines.
        "leaving her out of a round leaves her out of every vaccine in it",
        "record the round's other vaccines for her first, then leave her out, then record the "
        "vaccine she is kept off for the rest of the pen",
    ):
        assert phrase in flat, phrase
    assert "Confirm waits: leave her out of a round with a reason" not in flat


def test_q4_says_an_exclusion_leaves_her_out_of_the_rounds_hs_too() -> None:
    """R1: the Q4 sentence on the ET-repeat guard says what leaving her out
    of the round does, and the order that keeps her HS dose."""
    from .test_clinical_signoff_doc import decision_fields, squash

    current = squash(decision_fields("Q4")["Current behaviour"])
    for phrase in (
        "Leaving her out of the round instead leaves her out of every vaccine in it "
        "(`HealthRoundExclusion` in `backend/app/models/health.py` has no component)",
        "the round's HS is recorded for her pen first and she is left out before its ET is "
        "recorded",
    ):
        assert phrase in current, f"Q4 lacks {phrase!r}"
