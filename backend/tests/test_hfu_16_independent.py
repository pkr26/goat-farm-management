"""hfu-16 independent verification: recording doses.

The implementer's own tests pin the spec's scenarios. These cases aim at what
they leave open:

D1 (a vet next-due date days after the dose needs the vet's confirmation)
- every programme the schedule-templates list offers carries the threshold the
  record route really applies, one day under it refused and the threshold
  itself recorded;
- the threshold helpers at their edges (a booster interval at or under the
  week's lead, a sub-day interval);
- a record with no date is checked against the farm's own today;
- a linked quarantine duty (batch scope) and a herd round's pen record refused
  with the duty still pending and no coverage or event written, then recorded
  once confirmed;
- a refused write leaves its idempotency key free for the confirmed resend,
  which then replays once;
- a seller's dose with a close next-due date from the seller's card needs both
  flags.

D2 (a seller's earlier dose can be recorded)
- a seller's dose from last season is not credited to this season's herd
  round, while a recent one is;
- a seller's dose given before the course's minimum age does not count as the
  course's dose: the kids' round still asks;
- the flag on a farm-born animal changes nothing and keeps the birth check;
- an estimated birth date stamped at sale still cannot follow a seller's
  dose;
- a purchase-date correction is still held back by an on-farm dose (only the
  seller's records before the purchase date are left out);
- the flags are strict booleans.

D3 (the schedule page shows the vet's booster date)
- once the booster is given, the booster date stays the computed one;
- a lone dose whose vet date has passed reads that date as booster and next
  due, overdue;
- HS (a booster interval, no young-stock booster round) follows the same
  rule.
"""

from __future__ import annotations

import runpy
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.api.health import NEXT_DUE_SHORT_GAP_DETAIL
from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Task
from app.schemas.health import GIVEN_BEFORE_PURCHASE_DATE_DETAIL
from app.services.young_stock import (
    NEXT_DUE_SHORT_GAP_FLOOR_DAYS,
    has_booster_round,
    lacks_valid_dose,
    load_course,
    next_due_short_gap_days,
    with_early_courses,
)

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import post_vaccine_answering
from .quarantine_v2_helpers import drench_all, record_reviewed, step
from .test_animals_status_husbandry import change_status
from .test_cadence import (
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    make_animal,
    purchase_batch,
    round_coverage,
    round_target_ids,
    run_ensure,
)
from .test_finance_extended import correction_payload
from .test_young_stock_course import (
    BOOSTER,
    FIRST_DOSE,
    components_of,
    declare_herd_fmd_round,
    fmd_booster_round,
    make_kid,
    young_stock_rounds,
)
from .type_helpers import Headers, json_int, json_object, json_objects

VET = "Farm vet visit note"
SELLER_DETAIL = "Health event cannot predate {tag}'s recorded purchase date"
BIRTH_DETAIL = "Health event cannot predate {tag}'s recorded birth date"
# health-07: the 28-day boosters (FMD, ET and HS); live Goat Pox has none.
BOOSTER_PROGRAMMES = {
    "FMD",
    "Enterotoxaemia (ET)",
    "Haemorrhagic Septicaemia (HS)",
}
COURSE_BOOSTER_PROGRAMMES = {"FMD", "Enterotoxaemia (ET)"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def new_farm(client: httpx.AsyncClient, email: str) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


async def bought(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    purchased: date = date(2026, 11, 10),
    estimated_dob: date | None = date(2026, 6, 10),
    sex: str = "M",
    bucket: str = "MALE_KIDS",
    price: float | None = None,
) -> int:
    """A go-live import of a bought animal: purchase date verbatim, no
    quarantine."""
    payload: dict[str, Any] = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        "current_bucket": bucket,
        "purchase_date": purchased.isoformat(),
        "historical_import_reason": "Go-live import of the existing herd",
    }
    if estimated_dob is not None:
        payload["estimated_dob"] = estimated_dob.isoformat()
    keyed = dict(headers)
    if price is not None:
        payload["purchase_price"] = price
        keyed["Idempotency-Key"] = f"hfu16-ind-{tag}"
    resp = await client.post("/api/animals", json=payload, headers=keyed)
    assert resp.status_code == 201, resp.text
    return json_int(json_object(resp.json())["id"])


def dose(
    animal_id: int,
    template: str,
    on: date | None,
    *,
    event_type: str = "VACCINE",
    vet_next_due: date | None = None,
    **extra: object,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": event_type,
        "disease_target": template,
        "schedule_template_name": template,
        "product_name": f"{template} vaccine",
    }
    if on is not None:
        payload["date"] = on.isoformat()
    if vet_next_due is not None:
        payload["next_due_date"] = vet_next_due.isoformat()
        payload["next_due_authority"] = VET
    return payload | extra


async def post(
    client: httpx.AsyncClient,
    headers: Headers,
    payload: dict[str, Any],
) -> httpx.Response:
    return await client.post("/api/health/events", headers=headers, json=payload)


async def event_ids(farm_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthEvent.id)
                    .where(HealthEvent.farm_id == farm_id)
                    .order_by(HealthEvent.id)
                )
            ).scalars()
        )


async def task_status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return str(task.status)


async def lacks(animal_id: int, programme_name: str, snapshot_day: date) -> bool:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        course = await with_early_courses(db, animal.farm_id, await load_course(db))
        (programme,) = [item for item in course if item.name == programme_name]
        found = (
            await db.execute(
                select(func.count())
                .select_from(Animal)
                .where(Animal.id == animal_id, lacks_valid_dose(programme, snapshot_day))
            )
        ).scalar_one()
    return int(found) == 1


async def schedule_row(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, template: str
) -> dict[str, Any]:
    resp = await client.get(f"/api/health/schedule/{animal_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    (row,) = [
        json_object(item)
        for item in json_object(resp.json())["rows"]
        if json_object(item)["template_name"] == template
    ]
    return row


async def purchase_transaction_id(client: httpx.AsyncClient, headers: Headers) -> int:
    rows = json_objects((await client.get("/api/finance", headers=headers)).json()["transactions"])
    (current,) = [
        row
        for row in rows
        if row["source_type"] == "ANIMAL_PURCHASE" and row.get("voided_at") is None
    ]
    return json_int(current["id"])


async def correct_purchase(client: httpx.AsyncClient, headers: Headers, on: date) -> httpx.Response:
    return await client.post(
        f"/api/finance/transactions/{await purchase_transaction_id(client, headers)}/correct",
        json=correction_payload(
            date=on.isoformat(), type="EXPENSE", category="ANIMAL_PURCHASE", amount=4200.0
        ),
        headers=headers,
    )


# ---------------------------------------------------------------------------
# D1: the threshold, as listed and as applied
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("booster_weeks", "expected"),
    [
        (None, 14),
        (0.0, 14),
        # A booster interval within the week's lead (7 - 7 = 0, 21 - 7 = 14)
        # never drops the threshold under the floor.
        (1.0, 14),
        (3.0, 14),
        (3.5, 18),
        (4.0, 21),
        # 0.01 weeks rounds to no interval at all.
        (0.01, 14),
    ],
)
def test_the_threshold_never_drops_under_the_floor(
    booster_weeks: float | None, expected: int
) -> None:
    assert NEXT_DUE_SHORT_GAP_FLOOR_DAYS == 14
    assert next_due_short_gap_days(booster_weeks) == expected


def test_only_a_course_programme_with_a_booster_interval_has_a_booster_round() -> None:
    assert has_booster_round("FMD", 3, 3.5)
    assert has_booster_round("Enterotoxaemia (ET)", 4, 3.5)
    # HS has a booster interval but is no course programme.
    assert not has_booster_round("Haemorrhagic Septicaemia (HS)", 6, 3.5)
    # A course programme without a booster interval or a first-dose age.
    assert not has_booster_round("PPR", 3, None)
    assert not has_booster_round("FMD", None, 3.5)
    assert not has_booster_round("FMD", 3, 0.01)


async def test_every_listed_programme_is_refused_under_its_listed_threshold(
    client: httpx.AsyncClient,
) -> None:
    """The health form warns by the list's next_due_short_gap_days; the
    record route must refuse exactly there, for every programme it offers
    (CCPP, Tetanus, Black Quarter and the rest, not only the spec's FMD and
    deworming). One day under the threshold is a 409 that writes nothing;
    the threshold itself records without the flag. The coccidiosis drench
    is a TREATMENT programme since health-07: the guard reads vaccine and
    deworming dates only (as the form does), so its short date records."""
    headers, farm_id = await new_farm(client, "hfu16-ind-list@farm.in")
    animal = json_int(
        (await make_kid(client, headers, "LIST-ALL", sex="F", born=date(2024, 1, 1)))["id"]
    )
    listed = await client.get("/api/health/schedule-templates", headers=headers)
    assert listed.status_code == 200, listed.text
    templates = json_objects(listed.json()["templates"])
    assert {row["name"] for row in templates} >= {"FMD", "PPR", "Deworming", "CCPP"}
    given = date(2026, 9, 1)
    for row in templates:
        name = str(row["name"])
        threshold = json_int(row["next_due_short_gap_days"])
        assert threshold == (21 if name in BOOSTER_PROGRAMMES else 14), name
        assert row["booster_round"] is (name in COURSE_BOOSTER_PROGRAMMES), name
        if row["event_type"] == "TREATMENT":
            treated = await post(
                client,
                headers,
                dose(
                    animal,
                    name,
                    given,
                    event_type="TREATMENT",
                    vet_next_due=given + timedelta(days=threshold - 1),
                ),
            )
            assert treated.status_code == 201, (name, treated.text)
            continue
        before = await event_ids(farm_id)
        # herd-round-deferrals-and-spacing repair 1 (RI9): every programme is
        # dosed on one day, so FMD falls within the week after the day's ET
        # and Black Quarter doses, which the one deferral rule refuses before
        # the next-due gap (FMD_CLOSTRIDIAL_SPACING); only that documented
        # refusal is answered (the animal named as already given it), so the
        # gap is what is tested.
        given_anyway: dict[int, set[str]] = (
            {animal: {"FMD_CLOSTRIDIAL_SPACING"}} if row["event_type"] == "VACCINE" else {}
        )
        short = await post_vaccine_answering(
            client,
            headers,
            dose(
                animal,
                name,
                given,
                event_type=str(row["event_type"]),
                vet_next_due=given + timedelta(days=threshold - 1),
            ),
            given_anyway=given_anyway,
        )
        assert short.status_code == 409, (name, short.text)
        assert short.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL, name
        assert await event_ids(farm_id) == before, name
        edge = await post_vaccine_answering(
            client,
            headers,
            dose(
                animal,
                name,
                given,
                event_type=str(row["event_type"]),
                vet_next_due=given + timedelta(days=threshold),
                # health-fu-03: this animal gets every programme on one day,
                # so its second ET-giving programme (ET, the pre-kidding
                # ET + TT) is a second ET dose that day, which now needs the
                # vet's word. The next-due threshold is what is tested here.
                et_repeat_acknowledged=True,
            ),
            given_anyway=given_anyway,
        )
        assert edge.status_code == 201, (name, edge.text)


async def test_a_record_without_a_date_is_checked_against_the_farms_today(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blank date box means the farm's today (resolved by the route, not
    the schema): the gap is measured from that date."""
    headers, farm_id = await new_farm(client, "hfu16-ind-today@farm.in")
    animal = json_int(
        (await make_kid(client, headers, "NO-DATE", sex="F", born=date(2026, 6, 1)))["id"]
    )

    def farm_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return date(2026, 11, 28)

    monkeypatch.setattr("app.api.health.today", farm_today)
    slip = dose(animal, "FMD", None, vet_next_due=date(2026, 12, 3))
    refused = await post(client, headers, slip)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    assert await event_ids(farm_id) == []

    plausible = await post(client, headers, slip | {"next_due_date": "2026-12-19"})
    assert plausible.status_code == 201, plausible.text
    (event,) = json_objects(plausible.json())
    assert event["date"] == "2026-11-28"


async def test_a_refused_write_leaves_its_key_free_for_the_confirmed_resend(
    client: httpx.AsyncClient,
) -> None:
    """The client resends after the refusal with the confirmation. The
    refusal must not hold the idempotency key (a replayed 409, or a
    payload-mismatch refusal, would leave the dose unrecordable), and the
    confirmed write then replays as itself."""
    headers, farm_id = await new_farm(client, "hfu16-ind-key@farm.in")
    animal = json_int(
        (await make_kid(client, headers, "KEYED", sex="F", born=date(2026, 8, 20)))["id"]
    )
    keyed = headers | {"Idempotency-Key": "hfu16-ind-short-gap-1"}
    slip = dose(animal, "FMD", date(2026, 11, 28), vet_next_due=date(2026, 11, 30))
    refused = await post(client, keyed, slip)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL

    confirmed_payload = slip | {"next_due_short_acknowledged": True}
    confirmed = await post(client, keyed, confirmed_payload)
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.headers.get("Idempotency-Replayed") != "true"
    replay = await post(client, keyed, confirmed_payload)
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert [row["id"] for row in json_objects(replay.json())] == [
        row["id"] for row in json_objects(confirmed.json())
    ]
    assert len(await event_ids(farm_id)) == 1


async def test_a_linked_quarantine_duty_with_a_close_vet_date_stays_pending_until_confirmed(
    client: httpx.AsyncClient,
) -> None:
    """The batch's FMD protocol step, recorded for the whole batch with the
    vet's date ten days on: refused with the step still pending and no dose
    on any animal; confirmed, the batch is dosed and the step closes.
    quarantine-v2 round A, repair 1 re-baseline (S1, S2): the day-11 FMD dose
    1 step, after the day-4 drench and ET + TT dose 1 are recorded."""
    headers, farm_id = await new_farm(client, "hfu16-ind-batch@farm.in")
    batch_id = await purchase_batch(client, headers, date(2026, 9, 1), count=3)
    day_4 = date(2026, 9, 4)
    await drench_all(client, headers, batch_id, day_4)
    dose_1 = await record_reviewed(
        client,
        headers,
        batch_id,
        await step(batch_id, "quarantine_et_dose1"),
        on=day_4,
        disease_target="ET + TT",
    )
    assert dose_1.status_code == 201, dose_1.text
    before = await event_ids(farm_id)
    (duty,) = [
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == "quarantine_fmd_vaccine"
    ]
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "task_id": duty.id,
            # herd-round-deferrals-and-spacing: reviewed on the day it is
            # recorded, as the writer judges the deferrals.
            "event_date": duty.due_date.isoformat(),
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    targets = preview.json()["target_animal_ids"]
    assert len(targets) == 3
    payload: dict[str, Any] = {
        "scope": "batch",
        "purchase_batch_id": batch_id,
        "expected_animal_ids": targets,
        "type": "VACCINE",
        "disease_target": "FMD",
        "schedule_template_name": "FMD",
        "product_name": "Raksha FMD",
        "task_id": duty.id,
        "date": duty.due_date.isoformat(),
        "next_due_date": (duty.due_date + timedelta(days=10)).isoformat(),
        "next_due_authority": VET,
    }
    refused = await post(client, headers, payload)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    assert await event_ids(farm_id) == before
    assert await task_status(duty.id) == "PENDING"

    confirmed = await post(client, headers, payload | {"next_due_short_acknowledged": True})
    assert confirmed.status_code == 201, confirmed.text
    assert sorted(row["animal_id"] for row in json_objects(confirmed.json())) == sorted(targets)
    assert await task_status(duty.id) == "DONE"


async def test_a_herd_round_pen_record_with_a_close_vet_date_covers_nobody_until_confirmed(
    client: httpx.AsyncClient,
) -> None:
    """A whole-herd FMD round worked pen by pen: the pen's write with the
    vet's date five days on is refused before any coverage, the round still
    open; confirmed, the pen is covered and the round closes."""
    headers, farm_id = await new_farm(client, "hfu16-ind-round@farm.in")
    does = [
        json_int(
            (await make_animal(client, headers, f"HERD-{n}", date_of_birth="2024-01-01"))["id"]
        )
        for n in (1, 2)
    ]
    round_id = await declare_herd_fmd_round(farm_id, date(2026, 11, 1))
    assert await round_target_ids(round_id) == sorted(does)
    reviewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": "FMD",
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    payload: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": reviewed.json()["target_animal_ids"],
        "type": "VACCINE",
        "disease_target": "FMD",
        "schedule_template_name": "FMD",
        "task_id": round_id,
        "date": "2026-11-20",
        "next_due_date": "2026-11-25",
        "next_due_authority": VET,
    }
    refused = await post(client, headers, payload)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    assert await round_coverage(round_id) == []
    assert await event_ids(farm_id) == []
    assert await task_status(round_id) == "PENDING"

    confirmed = await post(client, headers, payload | {"next_due_short_acknowledged": True})
    assert confirmed.status_code == 201, confirmed.text
    assert sorted(row.animal_id for row in await round_coverage(round_id)) == sorted(does)
    assert await task_status(round_id) == "DONE"


async def test_a_sellers_dose_with_a_close_card_date_needs_both_flags(
    client: httpx.AsyncClient,
) -> None:
    """The seller's card can carry a next-due date as well: the confirmation
    applies to a seller's dose as to any other, and the pre-purchase flag
    does not stand in for it."""
    headers, farm_id = await new_farm(client, "hfu16-ind-both@farm.in")
    animal = await bought(client, headers, "GR-BOTH")
    seller = dose(
        animal,
        "FMD",
        date(2026, 9, 15),
        vet_next_due=date(2026, 9, 25),
        given_before_purchase=True,
        notes="Seller's card",
    )
    refused = await post(client, headers, seller)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    assert await event_ids(farm_id) == []
    without_seller_flag = await post(
        client,
        headers,
        seller | {"given_before_purchase": False, "next_due_short_acknowledged": True},
    )
    assert without_seller_flag.status_code == 422, without_seller_flag.text
    assert without_seller_flag.json()["detail"] == SELLER_DETAIL.format(tag="GR-BOTH")
    both = await post(client, headers, seller | {"next_due_short_acknowledged": True})
    assert both.status_code == 201, both.text
    (event,) = json_objects(both.json())
    assert (event["date"], event["next_due_date"]) == ("2026-09-15", "2026-09-25")


# ---------------------------------------------------------------------------
# D2: a seller's dose counts as a dose, no more
# ---------------------------------------------------------------------------
async def test_a_sellers_dose_from_last_season_is_not_credited_to_this_herd_round(
    client: httpx.AsyncClient,
) -> None:
    """An adult bought on 10 Nov is in the November FMD herd round. The
    seller's FMD dose of March (eight months back, outside half the 6-month
    repeat) is recorded but does not close his place in the round; the
    seller's dose of October (recent) does."""
    headers, farm_id = await new_farm(client, "hfu16-ind-season@farm.in")
    adult = await bought(
        client,
        headers,
        "AD-SELLER",
        sex="F",
        bucket="FOUNDATION",
        estimated_dob=date(2024, 1, 1),
    )
    other = json_int(
        (await make_animal(client, headers, "AD-OTHER", date_of_birth="2024-01-01"))["id"]
    )
    round_id = await declare_herd_fmd_round(farm_id, date(2026, 11, 15))
    assert await round_target_ids(round_id) == sorted([adult, other])

    # quarantine-v2 round A, repair 1 re-baseline (S5): a seller's vaccine
    # counts only with its card seen.
    old = await post(
        client,
        headers,
        dose(adult, "FMD", date(2026, 3, 1), given_before_purchase=True, seller_card_seen=True),
    )
    assert old.status_code == 201, old.text
    assert await round_coverage(round_id) == []

    recent = await post(
        client,
        headers,
        dose(adult, "FMD", date(2026, 10, 1), given_before_purchase=True, seller_card_seen=True),
    )
    assert recent.status_code == 201, recent.text
    (recent_event,) = json_objects(recent.json())
    assert [
        (row.animal_id, row.component, row.health_event_id)
        for row in await round_coverage(round_id)
    ] == [(adult, "FMD", recent_event["id"])]
    # The other doe is still asked: the round stays open.
    assert await task_status(round_id) == "PENDING"


async def test_a_sellers_dose_given_too_young_does_not_count_for_the_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The D2 grower (estimated birth 10 Jun) with a seller's PPR dose of
    1 Jul, at three weeks old: the record is kept, but it is no valid dose
    (more than 14 days before the 3-month first-dose age), so December's
    3-month kids' round still asks him for PPR."""
    headers, farm_id = await new_farm(client, "hfu16-ind-young@farm.in")
    animal = await bought(client, headers, "GR-YOUNG")
    early = await post(
        client, headers, dose(animal, "PPR", date(2026, 7, 1), given_before_purchase=True)
    )
    assert early.status_code == 201, early.text
    assert await lacks(animal, "PPR", date(2026, 12, 1))

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    # The sweep runs every few minutes: a second pass adds no second round.
    await run_ensure(farm_id)
    (december,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == ["FMD", "PPR", "Goat Pox"]
        and task.title_args.get("month") == "December"
    ]
    assert animal in await round_target_ids(december.id)
    assert await round_coverage(december.id) == []


async def test_the_flag_on_a_farm_born_kid_is_refused(
    client: httpx.AsyncClient,
) -> None:
    """A farm-born kid has no purchase date, so no seller dosed it.
    health-fu-04: the flag is refused (it used to record the dose as any
    other); the dose without it is recorded, and a date before the birth is
    still refused."""
    headers, farm_id = await new_farm(client, "hfu16-ind-born@farm.in")
    kid = json_int(
        (await make_kid(client, headers, "BORN-1", sex="F", born=date(2026, 6, 1)))["id"]
    )
    flagged = await post(
        client, headers, dose(kid, "PPR", date(2026, 9, 5), given_before_purchase=True)
    )
    assert flagged.status_code == 422, flagged.text
    assert flagged.json()["detail"] == GIVEN_BEFORE_PURCHASE_DATE_DETAIL
    assert await event_ids(farm_id) == []
    recorded = await post(client, headers, dose(kid, "PPR", date(2026, 9, 5)))
    assert recorded.status_code == 201, recorded.text
    before_birth = await post(client, headers, dose(kid, "PPR", date(2026, 5, 20)))
    assert before_birth.status_code == 422, before_birth.text
    assert before_birth.json()["detail"] == BIRTH_DETAIL.format(tag="BORN-1")


async def test_an_estimated_birth_date_at_sale_cannot_follow_a_sellers_dose(
    client: httpx.AsyncClient,
) -> None:
    """A bought male with no birth date: the seller's dose may predate the
    purchase, and the estimate the sale stamps later must still come before
    that dose (an animal is not dosed before it is born)."""
    headers, _farm_id = await new_farm(client, "hfu16-ind-sale@farm.in")
    male = await bought(client, headers, "SALE-M", estimated_dob=None, purchased=date(2026, 11, 10))
    recorded = await post(
        client, headers, dose(male, "PPR", date(2026, 9, 15), given_before_purchase=True)
    )
    assert recorded.status_code == 201, recorded.text
    refused = await change_status(
        client,
        headers,
        male,
        "SOLD",
        sale_price=5000,
        estimated_dob="2026-10-01",
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == (
        "Estimated birth date cannot follow SALE-M's earliest recorded lifecycle event "
        "on 2026-09-15"
    )


async def test_an_on_farm_dose_still_holds_back_a_purchase_date_correction(
    client: httpx.AsyncClient,
) -> None:
    """Only the seller's records (dated before the current purchase date) are
    left out of the purchase-correction bound: a dose the farm gave on 12 Nov
    still refuses a purchase date moved to 13 Nov, while a move to 11 Nov
    passes the seller's 15 Sep dose and the farm's dose alike."""
    headers, _farm_id = await new_farm(client, "hfu16-ind-correct@farm.in")
    animal = await bought(client, headers, "GR-CORR", price=4200.0)
    seller = await post(
        client, headers, dose(animal, "PPR", date(2026, 9, 15), given_before_purchase=True)
    )
    assert seller.status_code == 201, seller.text
    on_farm = await post(client, headers, dose(animal, "FMD", date(2026, 11, 12)))
    assert on_farm.status_code == 201, on_farm.text

    blocked = await correct_purchase(client, headers, date(2026, 11, 13))
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["detail"] == (
        "Purchase date cannot follow GR-CORR's earliest recorded lifecycle event on 2026-11-12"
    )
    moved = await correct_purchase(client, headers, date(2026, 11, 11))
    assert moved.status_code == 201, moved.text
    profile = await client.get(f"/api/animals/{animal}", headers=headers)
    assert profile.json()["animal"]["purchase_date"] == "2026-11-11"


@pytest.mark.parametrize("flag", ["given_before_purchase", "next_due_short_acknowledged"])
@pytest.mark.parametrize("value", ["true", 1])
async def test_the_flags_are_strict_booleans(
    client: httpx.AsyncClient, flag: str, value: object
) -> None:
    headers, farm_id = await new_farm(client, "hfu16-ind-strict@farm.in")
    animal = await bought(client, headers, "GR-STRICT")
    resp = await post(
        client,
        headers,
        dose(animal, "PPR", date(2026, 9, 15), vet_next_due=date(2026, 9, 20)) | {flag: value},
    )
    assert resp.status_code == 422, resp.text
    assert await event_ids(farm_id) == []


# ---------------------------------------------------------------------------
# D3: the schedule page's booster date
# ---------------------------------------------------------------------------
async def test_the_schedule_keeps_the_computed_booster_once_the_booster_is_given(
    client: httpx.AsyncClient,
) -> None:
    """Two FMD doses, the second with the vet's 6-month date: the booster date
    stays the first dose plus 28 days (it was given), next due follows the
    vet."""
    headers, _farm_id = await new_farm(client, "hfu16-ind-two@farm.in")
    kid = json_int(
        (await make_kid(client, headers, "TWO-FMD", sex="F", born=date(2025, 7, 1)))["id"]
    )
    first = await post(client, headers, dose(kid, "FMD", date(2025, 11, 5)))
    assert first.status_code == 201, first.text
    second = await post(
        client,
        headers,
        dose(kid, "FMD", date(2025, 11, 30), vet_next_due=date(2026, 5, 30)),
    )
    assert second.status_code == 201, second.text
    row = await schedule_row(client, headers, kid, "FMD")
    assert row["booster_due"] == "2025-12-03"
    assert row["next_due"] == "2026-05-30"


async def test_a_lone_dose_whose_vet_date_passed_reads_that_date_and_is_overdue(
    client: httpx.AsyncClient,
) -> None:
    """The vet's date of 20 Dec 2025 on a lone FMD dose of 5 Nov 2025 has
    passed with no booster: booster due and next due both read 20 Dec, and
    the row is overdue. HS (a booster interval, no young-stock booster
    round) reads its vet's date the same way."""
    headers, _farm_id = await new_farm(client, "hfu16-ind-passed@farm.in")
    kid = json_int(
        (await make_kid(client, headers, "PASSED", sex="F", born=date(2025, 4, 1)))["id"]
    )
    fmd = await post(
        client, headers, dose(kid, "FMD", date(2025, 11, 5), vet_next_due=date(2025, 12, 20))
    )
    assert fmd.status_code == 201, fmd.text
    hs = await post(
        client,
        headers,
        dose(
            kid,
            "Haemorrhagic Septicaemia (HS)",
            date(2025, 11, 5),
            vet_next_due=date(2026, 1, 10),
        ),
    )
    assert hs.status_code == 201, hs.text
    row = await schedule_row(client, headers, kid, "FMD")
    assert (row["booster_due"], row["next_due"], row["status"]) == (
        "2025-12-20",
        "2025-12-20",
        "OVERDUE",
    )
    hs_row = await schedule_row(client, headers, kid, "Haemorrhagic Septicaemia (HS)")
    assert (hs_row["booster_due"], hs_row["next_due"]) == ("2026-01-10", "2026-01-10")


# ---------------------------------------------------------------------------
# Verification round 2
# ---------------------------------------------------------------------------
GAP_REPORT_SCRIPT = str(
    Path(__file__).resolve().parents[1] / "scripts" / "report_vaccination_gaps.py"
)
COURSE_FIRST_DOSES = {"FMD", "PPR", "Goat Pox"}


async def animals_of_batch(farm_id: int, batch_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.farm_id == farm_id, Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def still_asked(task: Task, animal_id: int, components: set[str]) -> set[str]:
    """The round's components among ``components`` it still asks
    ``animal_id`` for: listed, not covered (an exclusion would also end the
    ask; none is made here)."""
    if animal_id not in await round_target_ids(task.id):
        return set()
    covered = {row.component for row in await round_coverage(task.id) if row.animal_id == animal_id}
    return (set(components_of(task)) & components) - covered


async def test_the_spec_slip_and_its_correction_reach_the_booster_rounds_they_say(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end through the booster rounds. Three kids born 20 Jul 2026
    get their first FMD dose on 28 Nov (with PPR and Goat Pox, at 4 months).
    The slip (the vet's 30 Dec typed as 30 Nov) is refused and writes
    nothing. Once the operator confirms the vet really set 30 Nov,
    December's FMD booster round lists that kid, as the vet asked. The
    corrected date (30 Dec) needs no confirmation and, like the dose with
    no vet date (booster 26 Dec), waits for January's booster round:
    neither is boosted days after its first dose. A second sweep the same
    day changes nothing.

    hfu-08 re-baseline (register Q2 and Q6: a booster on a vet's date is
    never asked before BOOSTER_COUNT_MIN_DAYS, 14, after the first dose):
    on 1 Dec the SLIP dose is 3 days old, so the 1 Dec sweep issues no
    December FMD booster round; the sweep of 12 Dec, day 14, declares it
    with that kid. Before, the 1 Dec sweep did."""
    headers, farm_id = await new_farm(client, "hfu16-r2-e2e@farm.in")
    kids: dict[str, int] = {}
    for tag in ("SLIP", "CORRECTED", "PLAIN"):
        kids[tag] = json_int(
            (await make_kid(client, headers, f"R2-{tag}", sex="F", born=date(2026, 7, 20)))["id"]
        )
        for name in ("PPR", "Goat Pox"):
            given = await post(client, headers, dose(kids[tag], name, date(2026, 11, 28)))
            assert given.status_code == 201, given.text
        # herd-round-deferrals-and-spacing re-baseline: and their ET course
        # (2 months and 28 days later), so no kids' ET round asks their ET
        # while a booster round asks their FMD: the one deferral rule holds
        # FMD 7 days after an ET ask, and the next month's round asks again.
        for on in (date(2026, 9, 18), date(2026, 10, 16)):
            given = await post(client, headers, dose(kids[tag], "Enterotoxaemia (ET)", on))
            assert given.status_code == 201, given.text

    slip = dose(kids["SLIP"], "FMD", date(2026, 11, 28), vet_next_due=date(2026, 11, 30))
    before = await event_ids(farm_id)
    refused = await post(client, headers, slip)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    assert await event_ids(farm_id) == before
    confirmed = await post(client, headers, slip | {"next_due_short_acknowledged": True})
    assert confirmed.status_code == 201, confirmed.text
    corrected = await post(
        client,
        headers,
        dose(kids["CORRECTED"], "FMD", date(2026, 11, 28), vet_next_due=date(2026, 12, 30)),
    )
    assert corrected.status_code == 201, corrected.text
    plain = await post(client, headers, dose(kids["PLAIN"], "FMD", date(2026, 11, 28)))
    assert plain.status_code == 201, plain.text

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    assert await fmd_booster_round(farm_id, "December", 2026) is None
    freeze_business_date(monkeypatch, date(2026, 12, 12))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, "December", 2026)
    assert december is not None
    assert await round_target_ids(december.id) == [kids["SLIP"]]
    assert await round_coverage(december.id) == []
    # None of them is listed again for a first dose.
    for task in await young_stock_rounds(farm_id, FIRST_DOSE):
        for kid_id in kids.values():
            assert not await still_asked(task, kid_id, COURSE_FIRST_DOSES), task.title

    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    january = await fmd_booster_round(farm_id, "January", 2027)
    assert january is not None
    assert await round_target_ids(january.id) == sorted([kids["CORRECTED"], kids["PLAIN"]])


async def test_a_herd_round_declared_after_a_sellers_dose_starts_with_it_credited(
    client: httpx.AsyncClient,
) -> None:
    """precredit_recent_coverage (a round's snapshot) reads a seller's dose
    like any other. Two does bought on 10 Nov: one with the seller's FMD dose
    of 1 Nov (its booster date, 26 Nov, still ahead of the 15 Nov snapshot),
    one with the seller's dose of 1 Mar (outside half the 6-month repeat).
    An FMD herd round declared on 15 Nov after both were recorded starts with
    the first doe covered by her seller's dose and still asks the second."""
    headers, farm_id = await new_farm(client, "hfu16-r2-precredit@farm.in")
    recent = await bought(
        client, headers, "AD-NOV", sex="F", bucket="FOUNDATION", estimated_dob=date(2024, 1, 1)
    )
    old = await bought(
        client, headers, "AD-MAR", sex="F", bucket="FOUNDATION", estimated_dob=date(2024, 1, 1)
    )
    # quarantine-v2 round A, repair 1 re-baseline (S5): the card seen.
    recent_dose = await post(
        client,
        headers,
        dose(
            recent,
            "FMD",
            date(2026, 11, 1),
            given_before_purchase=True,
            seller_card_seen=True,
            notes="Seller's card",
        ),
    )
    assert recent_dose.status_code == 201, recent_dose.text
    (recent_event,) = json_objects(recent_dose.json())
    old_dose = await post(
        client,
        headers,
        dose(
            old,
            "FMD",
            date(2026, 3, 1),
            given_before_purchase=True,
            seller_card_seen=True,
            notes="Seller's card",
        ),
    )
    assert old_dose.status_code == 201, old_dose.text

    round_id = await declare_herd_fmd_round(farm_id, date(2026, 11, 15))
    assert await round_target_ids(round_id) == sorted([recent, old])
    assert [
        (row.animal_id, row.component, row.health_event_id)
        for row in await round_coverage(round_id)
    ] == [(recent, "FMD", recent_event["id"])]
    assert await task_status(round_id) == "PENDING"


async def test_a_go_live_growers_seller_doses_leave_only_his_boosters_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The D2 grower at go-live (the checklist's order). The first sweep runs
    on 29 Nov; the owner then records the seller's FMD, PPR and Goat Pox
    doses of 15 Oct (at 4 months, valid since health-07) with the box, and
    the sweeps go on every few minutes. No kids' first-dose round, then or
    on 1 Dec, still asks him for any of the three (no second live PPR or
    Goat Pox dose), and the 2-month ET round may ask only ET. His lone FMD
    dose still needs its booster (Goat Pox has none since health-07): the
    gap report of 29 Nov lists it in its booster lists, as the checklist
    says, and he is in no section 1 'missed' line for them."""
    script = runpy.run_path(GAP_REPORT_SCRIPT, run_name="report_vaccination_gaps_hfu16_r2")
    headers, farm_id = await new_farm(client, "hfu16-r2-golive@farm.in")
    grower_id = await bought(client, headers, "GR-GOLIVE")
    freeze_business_date(monkeypatch, date(2026, 11, 29))
    await run_ensure(farm_id)
    for name in ("FMD", "PPR", "Goat Pox"):
        recorded = await post(
            client,
            headers,
            dose(
                grower_id,
                name,
                date(2026, 10, 15),
                given_before_purchase=True,
                # quarantine-v2 round A, repair 1 re-baseline (S5).
                seller_card_seen=True,
                notes="Seller's vaccination card",
            ),
        )
        assert recorded.status_code == 201, recorded.text
    await run_ensure(farm_id)
    await run_ensure(farm_id)

    printed: list[str] = []
    emit: Callable[[str], None] = printed.append
    (gaps,) = await script["report"](
        get_sessionmaker(), farm_ids=[farm_id], as_of=date(2026, 11, 29), emit=emit
    )
    assert not [
        item
        for item in gaps.missed
        if item.animal_id == grower_id and item.programme in COURSE_FIRST_DOSES
    ], gaps.missed
    booster_listed = {
        item.programme
        for item in (*gaps.boosters, *gaps.past_boosters)
        if item.animal_id == grower_id
    }
    assert booster_listed == {"FMD"}, (gaps.boosters, gaps.past_boosters)

    for day in (date(2026, 11, 29), date(2026, 12, 1)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
        for task in await young_stock_rounds(farm_id, FIRST_DOSE):
            assert not await still_asked(task, grower_id, COURSE_FIRST_DOSES), task.title
    # Every booster round that lists him asks only its own booster.
    for task in await young_stock_rounds(farm_id, BOOSTER):
        if grower_id in await round_target_ids(task.id):
            assert set(components_of(task)) <= {"FMD"}, task.title


async def test_a_quarantined_arrivals_sellers_dose_leaves_its_protocol_duty_to_the_farm(
    client: httpx.AsyncClient,
) -> None:
    """A managed purchase on 1 Nov 2026: its animals are in QUARANTINE with
    the 45-day protocol. The seller's FMD dose of 20 Oct is refused without
    the box (unchanged) and recorded with it, for the one animal. The batch's
    FMD protocol duty stays pending: only a dose recorded through that duty
    for the batch completes it, never a seller's record."""
    headers, farm_id = await new_farm(client, "hfu16-r2-quarantine@farm.in")
    batch_id = await purchase_batch(client, headers, date(2026, 11, 1), count=2)
    first, _second = await animals_of_batch(farm_id, batch_id)
    (duty,) = [
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == "quarantine_fmd_vaccine"
    ]
    seller = dose(first, "FMD", date(2026, 10, 20), notes="Seller's card")
    refused = await post(client, headers, seller)
    assert refused.status_code == 422, refused.text
    assert "recorded purchase date" in refused.json()["detail"]
    assert await event_ids(farm_id) == []

    recorded = await post(client, headers, seller | {"given_before_purchase": True})
    assert recorded.status_code == 201, recorded.text
    (event,) = json_objects(recorded.json())
    assert (event["animal_id"], event["date"], event["purchase_batch_id"]) == (
        first,
        "2026-10-20",
        None,
    )
    assert await task_status(duty.id) == "PENDING"


async def test_the_sellers_box_cannot_reach_another_farms_animal(
    client: httpx.AsyncClient,
) -> None:
    """Tenancy: the flag widens no target. Another farm's grower is no
    active animal of this farm, and nothing is written on either farm."""
    other_headers, other_farm = await new_farm(client, "hfu16-r2-other@farm.in")
    theirs = await bought(client, other_headers, "GR-THEIRS")
    headers, farm_id = await new_farm(client, "hfu16-r2-mine@farm.in")
    resp = await post(
        client,
        headers,
        dose(theirs, "PPR", date(2026, 9, 15), given_before_purchase=True),
    )
    assert resp.status_code == 400, resp.text
    assert await event_ids(farm_id) == []
    assert await event_ids(other_farm) == []


async def test_a_sellers_lone_dose_with_its_cards_next_due_is_the_schedules_booster_date(
    client: httpx.AsyncClient,
) -> None:
    """D2 and D3 together: the seller's card gives FMD on 15 Sep with the
    vet's next-due date of 20 Oct. Recorded with the box, the schedule page
    shows 20 Oct as both booster due and next due (the date the booster
    rounds read), not 15 Sep plus 3.5 weeks."""
    headers, _farm_id = await new_farm(client, "hfu16-r2-card@farm.in")
    animal = await bought(client, headers, "GR-CARD")
    recorded = await post(
        client,
        headers,
        dose(
            animal,
            "FMD",
            date(2026, 9, 15),
            vet_next_due=date(2026, 10, 20),
            given_before_purchase=True,
            # quarantine-v2 round A, repair 1 re-baseline (S5).
            seller_card_seen=True,
            notes="Seller's card",
        ),
    )
    assert recorded.status_code == 201, recorded.text
    row = await schedule_row(client, headers, animal, "FMD")
    assert (row["last_done"], row["booster_due"], row["next_due"]) == (
        "2026-09-15",
        "2026-10-20",
        "2026-10-20",
    )
