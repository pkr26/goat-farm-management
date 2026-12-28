"""health-fu-04: a seller's dose is a bought animal's dose dated before its purchase.

hfu-16 let a vaccine or deworming record for one animal carry
given_before_purchase, which let it predate the animal's purchase date. The
record route used the flag only to relax the chronology check: nothing
checked that the animal was bought, or that the dose was dated before the
purchase. The form offered the box on every one-animal vaccine or deworming
record, farm-born kids included, and a ticked record could not carry a
withdrawal date. A farm dewormer saved that way therefore had no
withdrawal_until, and the sale and cull guards (api/animals.py,
api/finance.py), which read max(withdrawal_until), then allowed a sale inside
the meat withdrawal. The r1 probe: a grower bought on 10 Nov 2026 got a
DEWORMING dose dated 20 Nov 2026 with the flag, and the server answered 201.

Now:
- the record route refuses the flag (422, GIVEN_BEFORE_PURCHASE_DATE_DETAIL)
  unless the animal has a purchase date and the dose is dated before it (a
  seller's dose on the purchase day needs no flag: chronology accepts it);
- a seller's record may carry the card's withdrawal date: one that runs past
  the purchase holds the sale through the existing guards, an earlier one
  never matches a sale date;
- GET /api/health/animals names each animal's purchase date, so the form
  offers the box only where it applies.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx

from app.schemas.health import GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL
from app.utils import today

from .test_animals_status_husbandry import change_status
from .test_finance_extended import make_animal as make_finance_animal
from .test_hfu_16_independent import (
    SELLER_DETAIL,
    bought,
    dose,
    event_ids,
    new_farm,
    post,
)
from .test_young_stock_course import make_kid
from .type_helpers import Headers, json_int, json_object, json_objects

GROWER_BOUGHT = date(2026, 11, 10)
# Byte-pinned to schemas/health.py GIVEN_BEFORE_PURCHASE_DATE_DETAIL (the
# frontend's server-error-phrases.ts maps it to serverErrors.beforePurchaseNotBought).
# quarantine-v2 round A, repair 1 re-baseline (S5): the flag is accepted on
# or before the purchase date (Q18 (2)), so the detail says so.
GIVEN_BEFORE_PURCHASE_DATE_DETAIL = (
    "given_before_purchase applies only to a bought animal's dose dated on or before its "
    "purchase date"
)


def iso(value: date) -> str:
    return value.isoformat()


def deworming(animal_id: int, on: date, **extra: object) -> dict[str, Any]:
    return (
        dose(
            animal_id,
            "Deworming",
            on,
            event_type="DEWORMING",
            product_name="Albendazole",
        )
        | extra
    )


async def animal_option(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> Any:
    resp = await client.get(
        "/api/health/animals", headers=headers, params={"q": f"#{animal_id}", "limit": 1}
    )
    assert resp.status_code == 200, resp.text
    (option,) = json_object(resp.json())["animals"]
    return json_object(option)


# ---------------------------------------------------------------------------
# (a) the flag needs a bought animal and a dose dated before its purchase
# ---------------------------------------------------------------------------
def test_the_refusal_is_byte_pinned() -> None:
    from app.schemas import health as health_schemas

    assert (
        getattr(health_schemas, "GIVEN_BEFORE_PURCHASE_DATE_DETAIL", None)
        == GIVEN_BEFORE_PURCHASE_DATE_DETAIL
    )


async def test_the_flag_on_a_farm_born_kid_is_refused(client: httpx.AsyncClient) -> None:
    """A farm-born kid has no purchase date, so no seller ever dosed it."""
    headers, farm_id = await new_farm(client, "hfu04-born@farm.in")
    kid = json_int(
        (await make_kid(client, headers, "BORN-1", sex="F", born=date(2026, 6, 1)))["id"]
    )
    for payload in (
        dose(kid, "PPR", date(2026, 9, 5), given_before_purchase=True),
        deworming(kid, date(2026, 11, 20), given_before_purchase=True),
    ):
        refused = await post(client, headers, payload)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == GIVEN_BEFORE_PURCHASE_DATE_DETAIL
    assert await event_ids(farm_id) == []
    # Unticked, the farm's own dose is recorded as before.
    recorded = await post(client, headers, dose(kid, "PPR", date(2026, 9, 5)))
    assert recorded.status_code == 201, recorded.text


async def test_the_r1_probe_a_farm_dewormer_after_the_purchase_is_refused_with_the_flag(
    client: httpx.AsyncClient,
) -> None:
    """The grower bought on 10 Nov gets a DEWORMING dose dated 20 Nov with the
    flag: the farm gave it, so it is refused (it was 201)."""
    headers, farm_id = await new_farm(client, "hfu04-probe@farm.in")
    grower = await bought(client, headers, "GR-PROBE", purchased=GROWER_BOUGHT)
    refused = await post(
        client, headers, deworming(grower, date(2026, 11, 20), given_before_purchase=True)
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == GIVEN_BEFORE_PURCHASE_DATE_DETAIL
    assert await event_ids(farm_id) == []


async def test_the_flag_on_the_purchase_day_is_accepted_and_the_farms_dose_needs_none(
    client: httpx.AsyncClient,
) -> None:
    """quarantine-v2 round A, repair 1 re-baseline (S5, Q18 (2)): a seller's
    dose is recorded with the flag on or before the purchase date, so a dose
    dated on the purchase day takes it (the seller's, history only); without
    it, chronology accepts the farm's own dose that day. A day after the
    purchase the flag is refused (this test was
    test_the_flag_on_the_purchase_day_is_refused_and_the_dose_needs_no_flag)."""
    headers, farm_id = await new_farm(client, "hfu04-sameday@farm.in")
    seller = await bought(client, headers, "GR-SAMEDAY", purchased=GROWER_BOUGHT)
    farms = await bought(client, headers, "GR-SAMEDAY-2", purchased=GROWER_BOUGHT)
    flagged = await post(
        client, headers, dose(seller, "PPR", GROWER_BOUGHT, given_before_purchase=True)
    )
    assert flagged.status_code == 201, flagged.text
    (event,) = json_objects(flagged.json())
    assert event["given_before_purchase"] is True
    plain = await post(client, headers, dose(farms, "PPR", GROWER_BOUGHT))
    assert plain.status_code == 201, plain.text
    assert json_objects(plain.json())[0]["given_before_purchase"] is False
    day_after = GROWER_BOUGHT + timedelta(days=1)
    refused = await post(client, headers, dose(farms, "PPR", day_after, given_before_purchase=True))
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == GIVEN_BEFORE_PURCHASE_DATE_DETAIL
    assert len(await event_ids(farm_id)) == 2


async def test_a_sellers_dose_the_day_before_the_purchase_still_takes_the_flag(
    client: httpx.AsyncClient,
) -> None:
    """The boundary: one day before the purchase needs the flag, and with it
    the dose is recorded."""
    headers, _farm_id = await new_farm(client, "hfu04-daybefore@farm.in")
    grower = await bought(client, headers, "GR-EVE", purchased=GROWER_BOUGHT)
    day_before = GROWER_BOUGHT - timedelta(days=1)
    unflagged = await post(client, headers, dose(grower, "PPR", day_before))
    assert unflagged.status_code == 422, unflagged.text
    assert unflagged.json()["detail"] == SELLER_DETAIL.format(tag="GR-EVE")
    flagged = await post(
        client, headers, dose(grower, "PPR", day_before, given_before_purchase=True)
    )
    assert flagged.status_code == 201, flagged.text


# ---------------------------------------------------------------------------
# (b) a seller's record carries the card's withdrawal date
# ---------------------------------------------------------------------------
def test_the_scope_refusal_no_longer_names_the_withdrawal() -> None:
    assert GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL == (
        "given_before_purchase applies only to an unlinked vaccine or deworming record for "
        "one animal, with no cost or suspected scheduled disease"
    )


async def test_a_sellers_withdrawal_past_the_purchase_holds_the_sale(
    client: httpx.AsyncClient,
) -> None:
    """The seller dewormed a doe 30 days ago with a meat withdrawal running
    to 5 days ago; she was bought 20 days ago. The record keeps the
    withdrawal, a sale dated inside it gets the existing 409 withdrawal
    refusal, and a sale after it goes through."""
    owner = await owner_with_farm_headers(client, "hfu04-withdrawal@farm.in")
    purchased = today() - timedelta(days=20)
    doe = await make_finance_animal(client, owner, tag="WD-SELLER", purchase_date=iso(purchased))
    last_day = today() - timedelta(days=5)
    recorded = await post(
        client,
        owner,
        deworming(
            json_int(doe["id"]),
            today() - timedelta(days=30),
            given_before_purchase=True,
            withdrawal_until=iso(last_day),
            # medicine-register: the card's date, shorter than the farm's
            # rule, entered on the vet's confirmation.
            withdrawal_authority="Seller's card, vet confirmed",
            notes="Seller's card",
        ),
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = json_objects(recorded.json())
    assert event["withdrawal_until"] == iso(last_day)

    inside = await change_status(
        client,
        owner,
        json_int(doe["id"]),
        "SOLD",
        sale_price=5000,
        date=iso(today() - timedelta(days=10)),
    )
    assert inside.status_code == 409, inside.text
    assert inside.json()["detail"] == (
        f"Sale/cull is blocked by medicine withdrawal through {iso(last_day)}"
    )
    assert inside.json()["reason"] == "WITHDRAWAL"
    assert inside.json()["params"] == {"until": iso(last_day)}

    after = await change_status(
        client,
        owner,
        json_int(doe["id"]),
        "SOLD",
        sale_price=5000,
        date=iso(last_day + timedelta(days=1)),
    )
    assert after.status_code == 200, after.text


async def test_a_sellers_withdrawal_over_before_the_purchase_never_holds_a_sale(
    client: httpx.AsyncClient,
) -> None:
    """A withdrawal that ended before the purchase matches no sale date: the
    doe can be sold on the day she was bought."""
    owner = await owner_with_farm_headers(client, "hfu04-oldwithdrawal@farm.in")
    purchased = today() - timedelta(days=20)
    doe = await make_finance_animal(client, owner, tag="WD-OLD", purchase_date=iso(purchased))
    recorded = await post(
        client,
        owner,
        deworming(
            json_int(doe["id"]),
            today() - timedelta(days=40),
            given_before_purchase=True,
            withdrawal_until=iso(purchased - timedelta(days=1)),
            withdrawal_authority="Seller's card, vet confirmed",
        ),
    )
    assert recorded.status_code == 201, recorded.text
    sold = await change_status(
        client, owner, json_int(doe["id"]), "SOLD", sale_price=5000, date=iso(purchased)
    )
    assert sold.status_code == 200, sold.text


async def test_cost_and_suspected_disease_stay_refused_on_a_sellers_dose(
    client: httpx.AsyncClient,
) -> None:
    headers, farm_id = await new_farm(client, "hfu04-scope@farm.in")
    grower = await bought(client, headers, "GR-SCOPE", purchased=GROWER_BOUGHT)
    for change in ({"cost": 80.0}, {"suspected_scheduled_disease": True}):
        refused = await post(
            client,
            headers,
            dose(grower, "PPR", date(2026, 9, 15), given_before_purchase=True) | change,
        )
        assert refused.status_code == 422, refused.text
        messages = [str(json_object(item)["msg"]) for item in refused.json()["detail"]]
        assert any(GIVEN_BEFORE_PURCHASE_SCOPE_DETAIL in message for message in messages)
    assert await event_ids(farm_id) == []


# ---------------------------------------------------------------------------
# (c) the health animal options name the purchase date
# ---------------------------------------------------------------------------
async def test_the_health_animal_options_name_the_purchase_date(
    client: httpx.AsyncClient,
) -> None:
    headers, _farm_id = await new_farm(client, "hfu04-options@farm.in")
    grower = await bought(client, headers, "GR-OPT", purchased=GROWER_BOUGHT)
    kid = json_int(
        (await make_kid(client, headers, "BORN-OPT", sex="F", born=date(2026, 6, 1)))["id"]
    )
    assert (await animal_option(client, headers, grower))["purchase_date"] == iso(GROWER_BOUGHT)
    assert (await animal_option(client, headers, kid))["purchase_date"] is None


async def owner_with_farm_headers(client: httpx.AsyncClient, email: str) -> Headers:
    headers, _farm_id = await new_farm(client, email)
    return headers
