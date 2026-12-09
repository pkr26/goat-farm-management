"""animals-01 (fe-livestock-4, product-ux-gaps-4): adding goats the farm
already owns.

* A born-on-farm historical import into QUARANTINE is refused with 422: it
  would sit in the quarantine pen with no protocol and no release duty, on
  the quarantine ration, unsellable, and a male kid could never reach
  MALE_KIDS.
* A goat bought earlier is an owner-attested PURCHASED historical import into
  its chosen production bucket: no purchase batch, no quarantine duties, and
  an ANIMAL_PURCHASE expense dated on its purchase date only when priced.
  FOUNDATION, the doelings' pen, takes no new male (UI decision 7).
* An animal already stranded in QUARANTINE with no purchase batch can be
  moved by hand to its kid pen (QUARANTINE -> MALE_KIDS / FEMALE_KIDS), while
  a batch animal still leaves only through its guarded day-45 duty.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import Animal, PurchaseBatch, Task, Transaction
from app.utils import today

from .conftest import owner_with_farm
from .test_e2e_lifecycle_audit import get_animal, try_move
from .type_helpers import json_object


def iso(days_ago: int) -> str:
    return (today() - timedelta(days=days_ago)).isoformat()


async def import_animal(
    client: httpx.AsyncClient, headers: dict[str, str], **fields: Any
) -> httpx.Response:
    payload: dict[str, Any] = {
        "sex": "F",
        "source": "PURCHASED",
        "current_bucket": "FOUNDATION",
        "historical_import_reason": "Bought last year; on the farm before Herdly",
        "date_of_birth": iso(500),
    }
    payload.update(fields)
    return await client.post("/api/animals", json=payload, headers=headers)


async def counts(farm_id: int) -> tuple[int, int, int, int]:
    async with get_sessionmaker()() as db:
        animals = (
            await db.execute(select(func.count()).where(Animal.farm_id == farm_id))
        ).scalar_one()
        batches = (
            await db.execute(select(func.count()).where(PurchaseBatch.farm_id == farm_id))
        ).scalar_one()
        tasks = (
            await db.execute(
                select(func.count()).where(Task.farm_id == farm_id, Task.auto_generated.is_(True))
            )
        ).scalar_one()
        expenses = (
            await db.execute(
                select(func.count()).where(
                    Transaction.farm_id == farm_id,
                    Transaction.category == "ANIMAL_PURCHASE",
                )
            )
        ).scalar_one()
    return int(animals), int(batches), int(tasks), int(expenses)


@pytest.mark.parametrize("sex", ["F", "M"])
async def test_born_historical_import_refuses_quarantine(
    client: httpx.AsyncClient, sex: str
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    refused = await import_animal(
        client,
        owner,
        tag_number=f"HOME-{sex}",
        sex=sex,
        source="BORN",
        current_bucket="QUARANTINE",
        historical_import_reason="Old paper register",
        date_of_birth=iso(150),
    )
    assert refused.status_code == 422, refused.text
    assert "never enters purchase quarantine" in refused.text
    assert (await counts(farm_id))[0] == 0


async def test_born_historical_import_into_its_kid_pen_still_works(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    created = await import_animal(
        client,
        owner,
        tag_number="HOME-M",
        sex="M",
        source="BORN",
        current_bucket="MALE_KIDS",
        historical_import_reason="Old paper register",
        date_of_birth=iso(150),
    )
    assert created.status_code == 201, created.text
    assert created.json()["current_bucket"] == "MALE_KIDS"


@pytest.mark.parametrize(("sex", "bucket"), [("F", "FOUNDATION"), ("M", "MALE_KIDS")])
async def test_existing_purchased_import_uses_chosen_bucket_without_protocol(
    client: httpx.AsyncClient, sex: str, bucket: str
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought_on = iso(400)

    priced = await import_animal(
        client,
        owner | {"Idempotency-Key": f"animals-01-priced-{sex}-{bucket}"},
        tag_number=f"OLD-{sex}-1",
        sex=sex,
        current_bucket=bucket,
        purchase_date=bought_on,
        purchase_price=6500,
        seller_name="Bodhan shandy trader",
    )
    assert priced.status_code == 201, priced.text
    animal = json_object(priced.json())
    assert animal["current_bucket"] == bucket
    assert animal["source"] == "PURCHASED"
    assert animal["purchase_date"] == bought_on
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, int(animal["id"]))
        assert row is not None and row.purchase_batch_id is None
    # No batch, no protocol duties; one expense on the purchase date.
    assert await counts(farm_id) == (1, 0, 0, 1)
    async with get_sessionmaker()() as db:
        expense = (
            await db.execute(select(Transaction).where(Transaction.farm_id == farm_id))
        ).scalar_one()
    assert expense.date.isoformat() == bought_on
    assert float(expense.amount) == 6500
    assert expense.related_animal_id == animal["id"]

    unpriced = await import_animal(
        client,
        owner,
        tag_number=f"OLD-{sex}-2",
        sex=sex,
        current_bucket=bucket,
        purchase_date=bought_on,
    )
    assert unpriced.status_code == 201, unpriced.text
    assert unpriced.json()["current_bucket"] == bucket
    # Still no batch or duties, and no second expense.
    assert await counts(farm_id) == (2, 0, 0, 1)


async def test_no_male_newly_enters_foundation_by_import_move_or_override(
    client: httpx.AsyncClient,
) -> None:
    """UI decision 7: FOUNDATION is the doelings' pen, so the server refuses a
    male's new entry however it is asked: the owner's 'already on the farm'
    import, a hand move of a no-batch male out of QUARANTINE, and the owner's
    history override alike. Nothing is written."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    for source, extra in (
        ("PURCHASED", {"purchase_date": iso(400)}),
        ("BORN", {"date_of_birth": iso(200)}),
    ):
        refused = await import_animal(
            client,
            owner,
            tag_number=f"BUCK-{source}",
            sex="M",
            source=source,
            current_bucket="FOUNDATION",
            **extra,
        )
        assert refused.status_code == 422, refused.text
        assert "Only female animals may enter FOUNDATION" in refused.text
    assert await counts(farm_id) == (0, 0, 0, 0)

    stranded = await import_animal(
        client,
        owner,
        tag_number="MIDQ-BUCK",
        sex="M",
        current_bucket="QUARANTINE",
        purchase_date=iso(20),
    )
    assert stranded.status_code == 201, stranded.text
    stranded_id = int(json_object(stranded.json())["id"])
    by_hand = await try_move(client, owner, stranded_id, "FOUNDATION")
    assert by_hand.status_code == 409, by_hand.text
    assert "Only female animals may enter FOUNDATION" in by_hand.text
    overridden = await client.post(
        f"/api/animals/{stranded_id}/move",
        json={
            "to_bucket": "FOUNDATION",
            "reason": "Quarantine done on paper before Herdly",
            "history_override": True,
        },
        headers=owner,
    )
    assert overridden.status_code == 409, overridden.text
    assert "Only female animals may enter FOUNDATION" in overridden.text
    assert (await get_animal(client, owner, stranded_id))["current_bucket"] == "QUARANTINE"


async def test_a_historical_price_needs_its_purchase_date(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    refused = await import_animal(
        client,
        owner | {"Idempotency-Key": "animals-01-price-no-date"},
        tag_number="OLD-NODATE",
        purchase_price=5000,
    )
    assert refused.status_code == 422, refused.text
    assert "purchase_date is required" in refused.text


@pytest.mark.parametrize(("sex", "pen"), [("M", "MALE_KIDS"), ("F", "FEMALE_KIDS")])
async def test_a_stranded_no_batch_quarantine_animal_moves_to_its_kid_pen(
    client: httpx.AsyncClient, sex: str, pen: str
) -> None:
    """The repair path for animals the old dialog stranded in QUARANTINE."""
    owner = await owner_with_farm(client)
    stranded = await import_animal(
        client,
        owner,
        tag_number=f"STRANDED-{sex}",
        sex=sex,
        current_bucket="QUARANTINE",
        historical_import_reason="Mid-quarantine import",
        date_of_birth=iso(150),
    )
    assert stranded.status_code == 201, stranded.text
    animal_id = int(stranded.json()["id"])

    moved = await try_move(client, owner, animal_id, pen)
    assert moved.status_code == 200, moved.text
    assert (await get_animal(client, owner, animal_id))["current_bucket"] == pen


@pytest.mark.parametrize(("sex", "pen"), [("M", "MALE_KIDS"), ("F", "FEMALE_KIDS")])
async def test_a_batch_animal_still_leaves_quarantine_only_through_its_duty(
    client: httpx.AsyncClient, sex: str, pen: str
) -> None:
    owner = await owner_with_farm(client)
    batch = await client.post(
        "/api/purchases/new",
        json={"date": iso(3), "count": 1, "sex": sex, "create_animals": True},
        headers=owner,
    )
    assert batch.status_code == 201, batch.text
    async with get_sessionmaker()() as db:
        animal_id = (
            await db.execute(
                select(Animal.id).where(Animal.purchase_batch_id == int(batch.json()["id"]))
            )
        ).scalar_one()
    refused = await try_move(client, owner, animal_id, pen)
    assert refused.status_code == 409, refused.text
    assert "guarded batch task" in refused.text
    assert (await get_animal(client, owner, animal_id))["current_bucket"] == "QUARANTINE"
