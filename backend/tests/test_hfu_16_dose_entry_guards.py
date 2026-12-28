"""hfu-16: recording doses.

D1. A vet next-due date only days after the dose. Since hfu-03 a lone
dose's vet-set next-due date is its booster date in the young-stock booster
rounds, whose cohort takes booster dates up to the 1st plus 7 days. An FMD
first dose recorded on 28 Nov with the vet's date typed as 30 Nov instead of
30 Dec put the kid in the 1 Dec booster round, three days after its first
dose, and the app then counted it as primed. On the computed path the
earliest ask is 18 days after the dose (25-day booster less the 7-day lead).
The record route now refuses (409) a VACCINE or DEWORMING next-due date
closer to the dose than that (14 days for a programme with no booster
interval) unless next_due_short_acknowledged says the vet set it.

D2. A seller's earlier dose. A historical import stores its purchase date
verbatim and enters no quarantine, and the kids' first-dose rounds take
every round-eligible animal by its effective birth date. A grower bought on
10 Nov with an estimated birth date of 10 Jun had FMD, PPR and Goat Pox on
15 Sep by the seller's card, but a health event could not predate the
purchase date, so December's 3-month kids' round listed him for a second
live PPR and Goat Pox dose. given_before_purchase now records such a dose
(one animal, an unlinked vaccine or deworming record, no cost; since
health-fu-04 a bought animal's dose dated before its purchase, which may
carry the seller's withdrawal date), and every reader counts it as a normal
dose.

D3. The schedule page's booster date for a lone dose with the vet's date
was the dose plus 3.5 weeks while next due and the rounds followed the
vet's date.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.api.health import NEXT_DUE_SHORT_GAP_DETAIL
from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Transaction
from app.schemas.health import GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL
from app.services.young_stock import lacks_valid_dose, load_course, with_early_courses

from .conftest import owner_with_farm
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    round_coverage,
    round_target_ids,
    run_ensure,
)
from .test_finance_extended import correction_payload
from .test_young_stock_course import (
    FIRST_DOSE,
    components_of,
    make_kid,
    young_stock_rounds,
)
from .type_helpers import Headers, json_int, json_object, json_objects

CHRONOLOGY_DETAIL = "Health event cannot predate {tag}'s recorded purchase date"
VET = "Farm vet visit note"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def new_farm(client: httpx.AsyncClient, email: str = "hfu16@farm.in") -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


async def kid(client: httpx.AsyncClient, headers: Headers, tag: str, *, born: date) -> int:
    return json_int((await make_kid(client, headers, tag, sex="F", born=born))["id"])


async def grower(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str = "GR-SELLER",
    *,
    purchased: date = date(2026, 11, 10),
    estimated_dob: date = date(2026, 6, 10),
    price: float | None = None,
) -> int:
    """A grower imported at go-live: purchase date stored verbatim, no
    quarantine (historical import), estimated birth date."""
    payload: dict[str, Any] = {
        "tag_number": tag,
        "sex": "M",
        "source": "PURCHASED",
        "current_bucket": "MALE_KIDS",
        "estimated_dob": estimated_dob.isoformat(),
        "purchase_date": purchased.isoformat(),
        "historical_import_reason": "Go-live import of the existing herd",
    }
    keyed = dict(headers)
    if price is not None:
        payload["purchase_price"] = price
        keyed["Idempotency-Key"] = f"hfu16-{uuid4()}"
    resp = await client.post("/api/animals", json=payload, headers=keyed)
    assert resp.status_code == 201, resp.text
    return json_int(json_object(resp.json())["id"])


def dose(
    animal_id: int,
    template: str,
    on: date,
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
        "date": on.isoformat(),
    }
    if vet_next_due is not None:
        payload["next_due_date"] = vet_next_due.isoformat()
        payload["next_due_authority"] = VET
    return payload | extra


async def post(
    client: httpx.AsyncClient, headers: Headers, payload: dict[str, Any]
) -> httpx.Response:
    return await client.post("/api/health/events", headers=headers, json=payload)


async def event_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .where(HealthEvent.farm_id == farm_id)
                )
            ).scalar_one()
        )


async def transaction_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Transaction)
                    .where(Transaction.farm_id == farm_id)
                )
            ).scalar_one()
        )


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


async def lacks(animal_id: int, programme_name: str, snapshot_day: date) -> bool:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        course = await with_early_courses(db, animal.farm_id, await load_course(db))
        (programme,) = [item for item in course if item.name == programme_name]
        found = (
            await db.execute(
                select(Animal.id).where(
                    Animal.id == animal_id, lacks_valid_dose(programme, snapshot_day)
                )
            )
        ).scalar_one_or_none()
    return found is not None


async def four_month_round(farm_id: int) -> int:
    (found,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == ["FMD", "PPR", "Goat Pox"]
        and task.title_args.get("month") == "December"
        and task.title_args.get("year") == 2026
    ]
    return found.id


def validation_messages(resp: httpx.Response) -> list[str]:
    detail = resp.json()["detail"]
    assert isinstance(detail, list), detail
    return [str(json_object(item)["msg"]) for item in detail]


# ---------------------------------------------------------------------------
# D1: a vet next-due date days after the dose needs a confirmation
# ---------------------------------------------------------------------------
async def test_a_vet_date_two_days_after_a_first_fmd_dose_is_refused_until_confirmed(
    client: httpx.AsyncClient,
) -> None:
    """The spec's slip: FMD on 28 Nov with the vet's date typed as 30 Nov.
    Refused with 409 and nothing written (no event, no expense); confirmed,
    it is recorded as given."""
    headers, farm_id = await new_farm(client)
    animal = await kid(client, headers, "FMD-30NOV", born=date(2026, 8, 20))
    slip = dose(animal, "FMD", date(2026, 11, 28), vet_next_due=date(2026, 11, 30), cost=120.0)

    refused = await post(client, headers, slip)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    assert NEXT_DUE_SHORT_GAP_DETAIL == (
        "The next-due date is very close to the dose date; confirm that the vet set it"
    )
    assert await event_count(farm_id) == 0
    assert await transaction_count(farm_id) == 0

    confirmed = await post(client, headers, slip | {"next_due_short_acknowledged": True})
    assert confirmed.status_code == 201, confirmed.text
    (event,) = json_objects(confirmed.json())
    assert event["next_due_date"] == "2026-11-30"
    assert await event_count(farm_id) == 1


async def test_a_plausible_vet_date_and_a_three_week_drench_need_no_confirmation(
    client: httpx.AsyncClient,
) -> None:
    """30 Dec (32 days) for the same FMD dose, and a DEWORMING repeat 21 days
    later (no booster interval: 14-day floor), record without the flag."""
    headers, _farm_id = await new_farm(client)
    animal = await kid(client, headers, "FMD-30DEC", born=date(2026, 8, 20))
    fmd = await post(
        client, headers, dose(animal, "FMD", date(2026, 11, 28), vet_next_due=date(2026, 12, 30))
    )
    assert fmd.status_code == 201, fmd.text
    drench = await post(
        client,
        headers,
        dose(
            animal,
            "Deworming",
            date(2026, 11, 1),
            event_type="DEWORMING",
            vet_next_due=date(2026, 11, 22),
        ),
    )
    assert drench.status_code == 201, drench.text


@pytest.mark.parametrize(
    ("template", "event_type", "threshold", "booster_round"),
    [
        ("FMD", "VACCINE", 21, True),
        # health-07: live Goat Pox has no booster, so the 14-day floor.
        ("Goat Pox", "VACCINE", 14, False),
        ("Enterotoxaemia (ET)", "VACCINE", 21, True),
        # HS has a booster interval but no young-stock booster round.
        ("Haemorrhagic Septicaemia (HS)", "VACCINE", 21, False),
        ("PPR", "VACCINE", 14, False),
        ("ET + TT pre-kidding", "VACCINE", 14, False),
        ("Deworming", "DEWORMING", 14, False),
    ],
)
async def test_the_threshold_is_the_booster_less_the_lead_or_fourteen_days(
    client: httpx.AsyncClient,
    template: str,
    event_type: str,
    threshold: int,
    booster_round: bool,
) -> None:
    """A gap one day under the threshold is refused, the threshold itself
    records. A booster programme's threshold is its 28-day booster less the
    7-day cohort lead (health-07); a programme without a booster interval takes 14 days
    (the pre-kidding ET + TT course's second dose 15 days later passes). The
    schedule-templates list carries the same number for the health form."""
    headers, _farm_id = await new_farm(client)
    animal = await kid(client, headers, "EDGE", born=date(2025, 6, 1))
    given = date(2026, 10, 1)
    short = await post(
        client,
        headers,
        dose(
            animal,
            template,
            given,
            event_type=event_type,
            vet_next_due=given + timedelta(days=threshold - 1),
        ),
    )
    assert short.status_code == 409, short.text
    assert short.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    edge = await post(
        client,
        headers,
        dose(
            animal,
            template,
            given,
            event_type=event_type,
            vet_next_due=given + timedelta(days=threshold),
        ),
    )
    assert edge.status_code == 201, edge.text

    listed = await client.get("/api/health/schedule-templates", headers=headers)
    assert listed.status_code == 200, listed.text
    (item,) = [row for row in json_objects(listed.json()["templates"]) if row["name"] == template]
    assert item["next_due_short_gap_days"] == threshold
    # The form words its warning by this: a booster round lists the animal
    # from a week before the date, a herd round asks again from the date.
    assert item["booster_round"] is booster_round


async def test_a_pen_record_with_a_short_vet_date_writes_nothing_until_confirmed(
    client: httpx.AsyncClient,
) -> None:
    """A pen-scope record applies the date to every reviewed animal (up to
    250): the whole set is refused, then recorded once confirmed."""
    headers, farm_id = await new_farm(client)
    first = await kid(client, headers, "PEN-1", born=date(2026, 8, 20))
    second = await kid(client, headers, "PEN-2", born=date(2026, 8, 20))
    reviewed = await client.post(
        "/api/health/events/preview",
        headers=headers,
        json={"scope": "bucket", "bucket": "FEMALE_KIDS"},
    )
    assert reviewed.status_code == 200, reviewed.text
    assert sorted(reviewed.json()["target_animal_ids"]) == sorted([first, second])
    payload: dict[str, Any] = {
        "scope": "bucket",
        "bucket": "FEMALE_KIDS",
        "expected_animal_ids": reviewed.json()["target_animal_ids"],
        "type": "VACCINE",
        "disease_target": "FMD",
        "schedule_template_name": "FMD",
        "date": "2026-11-28",
        "next_due_date": "2026-11-30",
        "next_due_authority": VET,
    }
    refused = await post(client, headers, payload)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    assert await event_count(farm_id) == 0

    confirmed = await post(client, headers, payload | {"next_due_short_acknowledged": True})
    assert confirmed.status_code == 201, confirmed.text
    assert len(json_objects(confirmed.json())) == 2


async def test_a_short_follow_up_on_a_treatment_is_not_checked(
    client: httpx.AsyncClient,
) -> None:
    """Only VACCINE and DEWORMING next-due dates drive the rounds; a
    treatment's 3-day follow-up records as before."""
    headers, _farm_id = await new_farm(client)
    animal = await kid(client, headers, "TREAT", born=date(2026, 6, 1))
    resp = await post(
        client,
        headers,
        {
            "scope": "animal",
            "animal_id": animal,
            "type": "TREATMENT",
            "product_name": "Oxytetracycline LA",
            "date": "2026-11-20",
            "next_due_date": "2026-11-23",
            "schedule_template_name": "Vet treatment plan",
            "next_due_authority": VET,
            # medicine-fu-01 (pa-22): the antibiotic's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        },
    )
    assert resp.status_code == 201, resp.text


# ---------------------------------------------------------------------------
# D2: a seller's earlier dose can be recorded
# ---------------------------------------------------------------------------
async def test_a_sellers_dose_before_the_purchase_date_needs_the_flag_and_then_counts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The spec's grower: purchase 10 Nov 2026, estimated birth 10 Jun 2026,
    PPR on 15 Oct 2026 by the seller's card (at 4 months; since health-07 a
    live dose counts from 7 days before the 4-month age). Without the flag
    the chronology refusal is unchanged; with it the dose is recorded, the
    course counts it as a valid PPR dose and December's 4-month kids' round
    credits it, so it asks him only for FMD and Goat Pox."""
    headers, farm_id = await new_farm(client)
    animal = await grower(client, headers)
    seller_ppr = dose(animal, "PPR", date(2026, 10, 15), notes="Seller's vaccination card")

    refused = await post(client, headers, seller_ppr)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == CHRONOLOGY_DETAIL.format(tag="GR-SELLER")
    assert await event_count(farm_id) == 0
    assert await lacks(animal, "PPR", date(2026, 12, 1))

    # quarantine-v2 round A, repair 1 re-baseline (S5): a seller's vaccine
    # counts only with its card seen.
    recorded = await post(
        client,
        headers,
        seller_ppr | {"given_before_purchase": True, "seller_card_seen": True},
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = json_objects(recorded.json())
    assert event["date"] == "2026-10-15"
    assert not await lacks(animal, "PPR", date(2026, 12, 1))
    assert await lacks(animal, "FMD", date(2026, 12, 1))

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await four_month_round(farm_id)
    assert animal in await round_target_ids(december)
    assert [
        (row.animal_id, row.component, row.health_event_id)
        for row in await round_coverage(december)
    ] == [(animal, "PPR", event["id"])]

    row = await schedule_row(client, headers, animal, "PPR")
    assert row["last_done"] == "2026-10-15"
    assert row["status"] == "DONE"


async def test_a_sellers_doses_recorded_after_the_round_opened_are_credited_to_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round is on the board first and lists the grower for all three
    vaccines. Recording the seller's FMD, PPR and Goat Pox doses credits
    each to the open round (credit_open_rounds), which then closes: nobody
    gives him a second live dose."""
    headers, farm_id = await new_farm(client)
    animal = await grower(client, headers)
    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await four_month_round(farm_id)
    assert await round_target_ids(december) == [animal]
    assert await round_coverage(december) == []

    for name in ("FMD", "PPR", "Goat Pox"):
        # quarantine-v2 round A, repair 1 re-baseline (S5): the card seen.
        recorded = await post(
            client,
            headers,
            dose(
                animal,
                name,
                date(2026, 10, 15),
                given_before_purchase=True,
                seller_card_seen=True,
            ),
        )
        assert recorded.status_code == 201, recorded.text
    assert sorted(row.component for row in await round_coverage(december)) == [
        "FMD",
        "Goat Pox",
        "PPR",
    ]
    rounds = await client.get(f"/api/health/rounds/{december}", headers=headers)
    assert rounds.status_code == 200, rounds.text
    assert rounds.json()["task_status"] == "DONE"


async def test_the_flag_keeps_the_birth_date_and_future_checks(
    client: httpx.AsyncClient,
) -> None:
    """A dose before the effective (estimated) birth date, or in the farm's
    future, is still refused with the flag."""
    headers, _farm_id = await new_farm(client)
    animal = await grower(client, headers)
    before_birth = await post(
        client,
        headers,
        dose(animal, "PPR", date(2026, 6, 1), given_before_purchase=True),
    )
    assert before_birth.status_code == 422, before_birth.text
    assert before_birth.json()["detail"] == (
        "Health event cannot predate GR-SELLER's recorded birth date"
    )
    future = await post(
        client,
        headers,
        dose(animal, "PPR", date.today() + timedelta(days=2), given_before_purchase=True),
    )
    assert future.status_code == 422, future.text


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"task_id": 1}, id="linked-duty"),
        pytest.param({"cost": 150.0}, id="cost"),
        pytest.param({"cost": 0.0}, id="zero-cost"),
        # health-fu-04: a seller's record carries the card's withdrawal date
        # (test_health_fu_04_sellers_dose.py), so it is no longer refused here.
        pytest.param({"type": "TREATMENT", "schedule_template_name": None}, id="treatment"),
        pytest.param({"suspected_scheduled_disease": True}, id="suspected-scheduled-disease"),
        pytest.param(
            {"scope": "batch", "animal_id": None, "purchase_batch_id": 1}, id="batch-scope"
        ),
        pytest.param(
            {"scope": "bucket", "animal_id": None, "bucket": "MALE_KIDS"}, id="bucket-scope"
        ),
    ],
)
async def test_the_flag_applies_only_to_an_unlinked_dose_for_one_animal(
    client: httpx.AsyncClient, change: dict[str, Any]
) -> None:
    headers, farm_id = await new_farm(client)
    animal = await grower(client, headers)
    payload = dose(animal, "PPR", date(2026, 9, 15), given_before_purchase=True) | change
    refused = await post(client, headers, payload)
    assert refused.status_code == 422, refused.text
    assert any(
        GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL in message for message in validation_messages(refused)
    ), refused.text
    # health-fu-04: the withdrawal left the list (a seller's card may carry one).
    assert GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL == (
        "given_before_purchase applies only to an unlinked vaccine or deworming record for "
        "one animal, with no cost or suspected scheduled disease"
    )
    assert await event_count(farm_id) == 0


async def test_a_sellers_dose_does_not_freeze_the_purchase_date(
    client: httpx.AsyncClient,
) -> None:
    """A purchase-date correction may not follow an on-farm fact. A seller's
    dose dated before the purchase is no on-farm fact: correcting the
    purchase from 10 to 12 Nov stays possible after it is recorded, while a
    weight recorded on 11 Nov still blocks a move to 12 Nov."""
    headers, _farm_id = await new_farm(client)
    animal = await grower(client, headers, price=4200.0)
    recorded = await post(
        client, headers, dose(animal, "PPR", date(2026, 9, 15), given_before_purchase=True)
    )
    assert recorded.status_code == 201, recorded.text
    rows = (await client.get("/api/finance", headers=headers)).json()["transactions"]
    (booked,) = [row for row in rows if row["source_type"] == "ANIMAL_PURCHASE"]
    corrected = await client.post(
        f"/api/finance/transactions/{booked['id']}/correct",
        json=correction_payload(
            date="2026-11-12", type="EXPENSE", category="ANIMAL_PURCHASE", amount=4200.0
        ),
        headers=headers,
    )
    assert corrected.status_code == 201, corrected.text
    profile = await client.get(f"/api/animals/{animal}", headers=headers)
    assert profile.json()["animal"]["purchase_date"] == "2026-11-12"

    weighed = await client.post(
        f"/api/animals/{animal}/weight",
        json={"date": "2026-11-13", "weight_kg": 18},
        headers=headers,
    )
    assert weighed.status_code == 201, weighed.text
    rows = (await client.get("/api/finance", headers=headers)).json()["transactions"]
    (current,) = [
        row
        for row in rows
        if row["source_type"] == "ANIMAL_PURCHASE" and row.get("voided_at") is None
    ]
    blocked = await client.post(
        f"/api/finance/transactions/{current['id']}/correct",
        json=correction_payload(
            date="2026-11-14", type="EXPENSE", category="ANIMAL_PURCHASE", amount=4200.0
        ),
        headers=headers,
    )
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["detail"] == (
        "Purchase date cannot follow GR-SELLER's earliest recorded lifecycle event on 2026-11-13"
    )


# ---------------------------------------------------------------------------
# D3: the schedule page shows the vet's booster date
# ---------------------------------------------------------------------------
async def test_the_schedule_shows_the_vets_date_as_the_booster_date_of_a_lone_dose(
    client: httpx.AsyncClient,
) -> None:
    """FMD on 5 Nov 2025 with the vet's date of 15 Jan 2026: Booster due and
    Next due both read 15 Jan (before: Booster due 3 Dec, the computed
    28 days). A dose without the vet's date keeps the computed booster date,
    and PPR (no booster interval) has no booster date even with a vet date."""
    headers, _farm_id = await new_farm(client)
    vet = await kid(client, headers, "VET-15JAN", born=date(2025, 7, 1))
    plain = await kid(client, headers, "PLAIN", born=date(2025, 7, 1))
    recorded = await post(
        client, headers, dose(vet, "FMD", date(2025, 11, 5), vet_next_due=date(2026, 1, 15))
    )
    assert recorded.status_code == 201, recorded.text
    assert (await post(client, headers, dose(plain, "FMD", date(2025, 11, 5)))).status_code == 201
    ppr = await post(
        client, headers, dose(vet, "PPR", date(2025, 11, 5), vet_next_due=date(2026, 11, 5))
    )
    assert ppr.status_code == 201, ppr.text

    row = await schedule_row(client, headers, vet, "FMD")
    assert row["booster_due"] == "2026-01-15"
    assert row["next_due"] == "2026-01-15"
    plain_row = await schedule_row(client, headers, plain, "FMD")
    assert plain_row["booster_due"] == "2025-12-03"
    assert plain_row["next_due"] == "2025-12-03"
    ppr_row = await schedule_row(client, headers, vet, "PPR")
    assert ppr_row["booster_due"] is None
    assert ppr_row["next_due"] == "2026-11-05"


# ---------------------------------------------------------------------------
# Remediation round 1: when the go-live checklist records a seller's dose
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[2]


def _squash(value: str) -> str:
    return " ".join(value.split())


def _section(path: Path, heading: str) -> str:
    """The body of ``heading`` up to the next heading of the same or a higher level."""
    source = path.read_text(encoding="utf-8")
    level = heading.split(" ", 1)[0]
    match = re.search(
        rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{len(level)}}} |\Z)", source, re.M | re.S
    )
    assert match is not None, f"{path.name}: no {heading!r}"
    return match.group(1)


def _step(section: str, number: int) -> str:
    """The text of numbered step ``number`` of a top-level list in ``section``."""
    match = re.search(rf"^{number}\. (.*?)(?=^{number + 1}\. |\Z)", section, re.M | re.S)
    assert match is not None, f"no step {number}"
    return match.group(1)


def _english(key: str) -> str:
    source = (REPO_ROOT / "frontend" / "src" / "lib" / "i18n" / "en.ts").read_text(encoding="utf-8")
    match = re.search(rf'^\s*"{re.escape(key)}":\s*"([^"]*)",', source, re.M)
    assert match is not None, key
    return match.group(1)


def test_the_checklist_records_a_sellers_dose_on_the_new_release() -> None:
    """Step 1 of the go-live checklist records the earlier doses on the
    release still serving, before the first sweep. That release has no
    given_before_purchase (its StrictInputModel refuses the field) and
    refuses any health event dated before the purchase date, and the gap
    report does not flag a grower the sweep listed for a dose his seller
    gave (he is on an open round's list, and his first-dose date is
    months back). So the checklist must say to record a seller's dose
    right after the upgrade, on the new release, before the repair and
    before the crew works a round, which credits the open rounds that list
    him (test_a_sellers_doses_recorded_after_the_round_opened_are_credited_to_it)."""
    label = _english("health.form.givenBeforePurchase")
    checklist = _section(
        REPO_ROOT / "docs" / "field-workflows.md", "## Going live with health records"
    )
    step_one = _step(checklist, 1)
    (seller,) = [_squash(paragraph) for paragraph in step_one.split("\n\n") if label in paragraph]
    for sentence in (
        "the release still serving refuses any health record dated before the animal's "
        "purchase date, and it has no box for a seller's dose.",
        "Record those doses right after the upgrade, on the new release, before you run the "
        "repair (step 2) and before the crew works any kids' or herd round.",
        f'tick "{label}"',
        "As soon as the dose is recorded, each open round that lists the animal credits it by "
        "that rule: a kids' round stops asking for it",
        "tell the crew not to dose that animal in those rounds",
        # hfu-08 re-baseline (register Q2: undocumented claims are vaccinated,
        # not excluded): health-fu-05 D2's exclusion over a seller's dose with
        # no card, naming only the claimed vaccine, is gone from step 1.
        "A seller's dose with no card or no reliable date is not recorded, and the animal is "
        "vaccinated, not excluded",
        "whose seller says he gave PPR but has no card gets all three vaccines through the round",
    ):
        assert sentence in seller, sentence
    for gone in (
        "exclude it with a reason naming only the claimed vaccine",
        'with the reason "PPR given by the seller on <date>, no card"',
    ):
        assert gone not in seller, gone
    # The on-farm doses still go in before the upgrade, in their own paragraph.
    assert "Do it before the upgrade, on the release still serving" not in seller
    assert "Do it before the upgrade, on the release still serving" in _squash(step_one)

    notes = _section(REPO_ROOT / "docs" / "deployment.md", "### Vaccination records at go-live")
    before = _squash(_step(notes, 1))
    assert "while the old release is still serving" in before
    assert (
        "A dose a seller gave before the animal was bought waits for the new release: the old "
        "one refuses a health record dated before the animal's purchase date (see step 2)."
    ) in before
    rollout = _squash(_step(notes, 2))
    assert (
        "Right after the rollout, before the repair and before the crew works any kids' or "
        "herd round, the owner records the doses sellers gave before the purchase"
    ) in rollout
    assert f'"{label}"' in rollout
