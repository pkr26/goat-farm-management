"""health-fu-04 independent verification: a seller's dose.

The implementer's tests pin the spec's own scenarios (the flag on a farm-born
kid, on the purchase day and after it, a seller's withdrawal holding a status
sale, the options' purchase date). These cases aim at what they leave open:

(a) the flag needs a bought animal and a date before its purchase
- a record with no date is checked against the farm's today, so the flag is
  refused on it;
- a purchase-batch animal (its purchase date is the batch date) takes the flag
  for a dose before the batch date, and is refused it on the batch date;
- a refused flag writes nothing and leaves its idempotency key free for the
  corrected resend, which then replays once;
- another farm's animal neither takes the flag nor reveals its purchase date.

(b) a seller's withdrawal holds the sale and cull like any other
- a cull inside it is refused with the WITHDRAWAL reason;
- a sale-date correction (api/finance.py) into it is refused;
- one that ends on the purchase day still holds a sale that day, and the
  next day is free;
- a withdrawal still running today keeps a market-ready male kid out of the
  dashboard's sale suggestions, and his sale today is refused;
- a withdrawal before the dose date is still refused on a seller's record.

(c) GET /api/health/animals names a batch animal's purchase date.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal
from app.schemas.health import GIVEN_BEFORE_PURCHASE_DATE_DETAIL
from app.utils import today

from .test_animals_status_husbandry import change_status
from .test_cadence import purchase_batch
from .test_domain_audit_fixes import _sell, _source_transaction
from .test_finance_extended import correction_payload
from .test_finance_extended import make_animal as make_finance_animal
from .test_hfu_16_independent import SELLER_DETAIL, bought, dose, event_ids, new_farm, post
from .type_helpers import Headers, json_int, json_object, json_objects

# quarantine-v2 round A, repair 1 re-baseline (S5): on or before.
DATE_DETAIL = (
    "given_before_purchase applies only to a bought animal's dose dated on or before its "
    "purchase date"
)
WITHDRAWAL_DETAIL = "Sale/cull is blocked by medicine withdrawal through {until}"


def iso(value: date) -> str:
    return value.isoformat()


def sellers_dewormer(
    animal_id: int, on: date | None, *, withdrawal: date | None = None, **extra: object
) -> dict[str, Any]:
    payload = dose(
        animal_id,
        "Deworming",
        on,
        event_type="DEWORMING",
        product_name="Ivermectin",
        given_before_purchase=True,
        notes="Seller's card",
    )
    if withdrawal is not None:
        payload["withdrawal_until"] = iso(withdrawal)
        # medicine-register: the server fills the dose's hold from the
        # seller's dose date by the farm's rule (CAL-BAKRID B); a card's
        # shorter date is entered on authority. These tests are about the
        # card's date and the fences that read it.
        payload["withdrawal_authority"] = "Seller's card, vet confirmed"
    return payload | extra


async def batch_animal_ids(farm_id: int, batch_id: int) -> list[int]:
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


async def options_for(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> list[Any]:
    resp = await client.get(
        "/api/health/animals", headers=headers, params={"q": f"#{animal_id}", "limit": 1}
    )
    assert resp.status_code == 200, resp.text
    return list(json_objects(json_object(resp.json())["animals"]))


# ---------------------------------------------------------------------------
# (a) the flag needs a bought animal and a date before its purchase
# ---------------------------------------------------------------------------
def test_the_frontend_pin_matches_the_server_detail() -> None:
    assert GIVEN_BEFORE_PURCHASE_DATE_DETAIL == DATE_DETAIL


async def test_the_flag_on_a_record_with_no_date_is_refused(client: httpx.AsyncClient) -> None:
    """No date means the farm's today, which is after any purchase: the farm's
    own dose, never the seller's."""
    headers, farm_id = await new_farm(client, "hfu04-ind-nodate@farm.in")
    grower = await bought(
        client, headers, "GR-NODATE", purchased=today() - timedelta(days=20), estimated_dob=None
    )
    refused = await post(client, headers, sellers_dewormer(grower, None))
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == DATE_DETAIL
    assert await event_ids(farm_id) == []
    # Without the tick today's dose is the farm's and is recorded.
    payload = sellers_dewormer(grower, None)
    payload.pop("given_before_purchase")
    recorded = await post(client, headers, payload)
    assert recorded.status_code == 201, recorded.text


async def test_a_batch_animal_takes_the_flag_on_or_before_the_batch_date(
    client: httpx.AsyncClient,
) -> None:
    """A purchase-batch animal's purchase date is the batch date: the seller's
    dose the week before takes the flag. quarantine-v2 round A, repair 1
    re-baseline (S5, Q18 (2)): a dose on the batch day takes it too (the
    seller's, history only), and a dose the day after is refused with it
    (this test was test_a_batch_animal_takes_the_flag_only_before_the_batch_date)."""
    headers, farm_id = await new_farm(client, "hfu04-ind-batch@farm.in")
    batch_day = today() - timedelta(days=10)
    batch_id = await purchase_batch(client, headers, batch_day, count=2)
    first, second = await batch_animal_ids(farm_id, batch_id)
    (option,) = await options_for(client, headers, first)
    assert option["purchase_date"] == iso(batch_day)

    day_after = await post(client, headers, sellers_dewormer(first, batch_day + timedelta(days=1)))
    assert day_after.status_code == 422, day_after.text
    assert day_after.json()["detail"] == DATE_DETAIL
    assert await event_ids(farm_id) == []
    on_batch_day = await post(client, headers, sellers_dewormer(first, batch_day))
    assert on_batch_day.status_code == 201, on_batch_day.text
    assert json_objects(on_batch_day.json())[0]["given_before_purchase"] is True

    week_before = batch_day - timedelta(days=7)
    recorded = await post(
        client, headers, sellers_dewormer(second, week_before, withdrawal=batch_day + timedelta(3))
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = json_objects(recorded.json())
    assert event["animal_id"] == second
    assert event["date"] == iso(week_before)
    assert event["withdrawal_until"] == iso(batch_day + timedelta(days=3))


async def test_a_refused_flag_leaves_its_idempotency_key_free(client: httpx.AsyncClient) -> None:
    """The 422 writes nothing and does not burn the key: the corrected resend
    (no tick) under the same key records the farm's dose once."""
    headers, farm_id = await new_farm(client, "hfu04-ind-idem@farm.in")
    purchased = today() - timedelta(days=20)
    grower = await bought(client, headers, "GR-IDEM", purchased=purchased, estimated_dob=None)
    keyed = dict(headers) | {"Idempotency-Key": "hfu04-ind-idem-1"}
    on = today() - timedelta(days=2)
    refused = await client.post(
        "/api/health/events", headers=keyed, json=sellers_dewormer(grower, on)
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == DATE_DETAIL
    assert await event_ids(farm_id) == []

    corrected = sellers_dewormer(grower, on, withdrawal=on + timedelta(days=14))
    corrected.pop("given_before_purchase")
    first = await client.post("/api/health/events", headers=keyed, json=corrected)
    assert first.status_code == 201, first.text
    replay = await client.post("/api/health/events", headers=keyed, json=corrected)
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert len(await event_ids(farm_id)) == 1


async def test_another_farms_animal_neither_takes_the_flag_nor_shows_its_purchase_date(
    client: httpx.AsyncClient,
) -> None:
    owner_a, farm_a = await new_farm(client, "hfu04-ind-tenant-a@farm.in")
    purchased = today() - timedelta(days=20)
    theirs = await bought(client, owner_a, "GR-TENANT", purchased=purchased, estimated_dob=None)
    owner_b, farm_b = await new_farm(client, "hfu04-ind-tenant-b@farm.in")

    assert await options_for(client, owner_b, theirs) == []
    attempt = await post(client, owner_b, sellers_dewormer(theirs, purchased - timedelta(days=5)))
    # The target lookup is farm-scoped: no animal matches on farm B.
    assert attempt.status_code == 400, attempt.text
    assert attempt.json()["detail"] == "No active animals match the given scope"
    assert iso(purchased) not in attempt.text
    assert "GR-TENANT" not in attempt.text
    assert await event_ids(farm_a) == []
    assert await event_ids(farm_b) == []


async def test_the_flag_still_cannot_predate_the_birth(client: httpx.AsyncClient) -> None:
    """A bought animal's seller's dose before its recorded birth is refused by
    the birth check, and the day after the birth is accepted."""
    headers, _farm_id = await new_farm(client, "hfu04-ind-birth@farm.in")
    born = today() - timedelta(days=120)
    grower = await bought(
        client, headers, "GR-BIRTH", purchased=today() - timedelta(days=20), estimated_dob=born
    )
    before_birth = await post(client, headers, sellers_dewormer(grower, born - timedelta(days=1)))
    assert before_birth.status_code == 422, before_birth.text
    assert before_birth.json()["detail"] == (
        "Health event cannot predate GR-BIRTH's recorded birth date"
    )
    after_birth = await post(client, headers, sellers_dewormer(grower, born + timedelta(days=60)))
    assert after_birth.status_code == 201, after_birth.text
    # Unticked, the same date is the chronology's refusal naming the animal.
    unticked = sellers_dewormer(grower, born + timedelta(days=61))
    unticked.pop("given_before_purchase")
    refused = await post(client, headers, unticked)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == SELLER_DETAIL.format(tag="GR-BIRTH")


# ---------------------------------------------------------------------------
# (b) a seller's withdrawal holds the sale and cull like any other
# ---------------------------------------------------------------------------
async def test_a_cull_inside_a_sellers_withdrawal_is_refused(client: httpx.AsyncClient) -> None:
    headers, _farm_id = await new_farm(client, "hfu04-ind-cull@farm.in")
    purchased = today() - timedelta(days=15)
    doe = json_int(
        (await make_finance_animal(client, headers, tag="WD-CULL", purchase_date=iso(purchased)))[
            "id"
        ]
    )
    last_day = today() - timedelta(days=4)
    recorded = await post(
        client,
        headers,
        sellers_dewormer(doe, purchased - timedelta(days=6), withdrawal=last_day),
    )
    assert recorded.status_code == 201, recorded.text
    culled = await change_status(client, headers, doe, "CULLED", date=iso(last_day))
    assert culled.status_code == 409, culled.text
    assert culled.json()["detail"] == WITHDRAWAL_DETAIL.format(until=iso(last_day))
    assert culled.json()["reason"] == "WITHDRAWAL"
    assert culled.json()["params"] == {"until": iso(last_day)}
    after = await change_status(
        client, headers, doe, "CULLED", date=iso(last_day + timedelta(days=1))
    )
    assert after.status_code == 200, after.text


async def test_a_sale_correction_into_a_sellers_withdrawal_is_refused(
    client: httpx.AsyncClient,
) -> None:
    """The finance sale-date correction reads the same max(withdrawal_until)."""
    headers, _farm_id = await new_farm(client, "hfu04-ind-correct@farm.in")
    purchased = today() - timedelta(days=25)
    doe = json_int(
        (
            await make_finance_animal(
                client, headers, tag="WD-CORRECT", purchase_date=iso(purchased)
            )
        )["id"]
    )
    last_day = today() - timedelta(days=10)
    recorded = await post(
        client,
        headers,
        sellers_dewormer(doe, purchased - timedelta(days=3), withdrawal=last_day),
    )
    assert recorded.status_code == 201, recorded.text
    await _sell(client, headers, doe, today())
    booked = await _source_transaction(client, headers, "ANIMAL_SALE")
    blocked = await client.post(
        f"/api/finance/transactions/{booked['id']}/correct",
        json=correction_payload(
            date=iso(last_day - timedelta(days=2)),
            type="INCOME",
            category="ANIMAL_SALE",
            amount=5000.0,
        ),
        headers=headers,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == WITHDRAWAL_DETAIL.format(until=iso(last_day))
    profile = await client.get(f"/api/animals/{doe}", headers=headers)
    assert profile.json()["animal"]["status_date"] == iso(today())


async def test_a_sellers_withdrawal_ending_on_the_purchase_day_holds_that_days_sale(
    client: httpx.AsyncClient,
) -> None:
    """The withdrawal's last day is inclusive: a seller's withdrawal ending on
    the purchase day still holds a sale that day; the next day is free."""
    headers, _farm_id = await new_farm(client, "hfu04-ind-edge@farm.in")
    purchased = today() - timedelta(days=12)
    doe = json_int(
        (await make_finance_animal(client, headers, tag="WD-EDGE", purchase_date=iso(purchased)))[
            "id"
        ]
    )
    recorded = await post(
        client,
        headers,
        sellers_dewormer(doe, purchased - timedelta(days=21), withdrawal=purchased),
    )
    assert recorded.status_code == 201, recorded.text
    same_day = await change_status(
        client, headers, doe, "SOLD", sale_price=5000, date=iso(purchased)
    )
    assert same_day.status_code == 409, same_day.text
    assert same_day.json()["reason"] == "WITHDRAWAL"
    next_day = await change_status(
        client, headers, doe, "SOLD", sale_price=5000, date=iso(purchased + timedelta(days=1))
    )
    assert next_day.status_code == 200, next_day.text


async def test_a_running_sellers_withdrawal_keeps_a_market_ready_kid_off_the_sale_list(
    client: httpx.AsyncClient,
) -> None:
    """Two market-ready male kids bought five days ago. The seller dewormed
    one ten days ago with a meat withdrawal running five more days: he is not
    suggested for sale and his sale today is refused; his pen-mate is
    suggested."""
    headers, _farm_id = await new_farm(client, "hfu04-ind-market@farm.in")
    purchased = today() - timedelta(days=5)

    async def market_ready_kid(tag: str) -> int:
        return json_int(
            (
                await make_finance_animal(
                    client,
                    headers,
                    tag=tag,
                    sex="M",
                    bucket="MALE_KIDS",
                    purchase_date=iso(purchased),
                    estimated_dob=iso(today() - timedelta(days=300)),
                    weight_kg=27.0,
                    weight_date=iso(purchased),
                )
            )["id"]
        )

    held = await market_ready_kid("MK-HELD")
    free = await market_ready_kid("MK-FREE")
    last_day = today() + timedelta(days=5)
    recorded = await post(
        client, headers, sellers_dewormer(held, today() - timedelta(days=10), withdrawal=last_day)
    )
    assert recorded.status_code == 201, recorded.text

    dashboard = await client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    suggested = {
        json_int(json_object(json_object(row)["animal"])["id"])
        for row in json_objects(json_object(dashboard.json())["suggestions"])
    }
    assert free in suggested
    assert held not in suggested

    sale = await change_status(client, headers, held, "SOLD", sale_price=6000, date=iso(today()))
    assert sale.status_code == 409, sale.text
    assert sale.json()["detail"] == WITHDRAWAL_DETAIL.format(until=iso(last_day))


async def test_a_sellers_withdrawal_before_its_dose_is_still_refused(
    client: httpx.AsyncClient,
) -> None:
    headers, farm_id = await new_farm(client, "hfu04-ind-wdorder@farm.in")
    purchased = today() - timedelta(days=20)
    grower = await bought(client, headers, "GR-WDORDER", purchased=purchased, estimated_dob=None)
    on = purchased - timedelta(days=5)
    refused = await post(
        client, headers, sellers_dewormer(grower, on, withdrawal=on - timedelta(days=1))
    )
    assert refused.status_code == 422, refused.text
    assert await event_ids(farm_id) == []
    # The withdrawal on the dose day itself is a valid (one-day) withdrawal.
    recorded = await post(client, headers, sellers_dewormer(grower, on, withdrawal=on))
    assert recorded.status_code == 201, recorded.text
