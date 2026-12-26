"""health-fu-02: a pen treatment's sets continued another day, or retyped, are flagged.

hfu-10 tracks an unlinked pen treatment's sets by their type, date and
product: an animal with the product recorded for the review's date drops out.
Its date box defaults to today, so a pen of 400 male kids whose set 1 (250)
was recorded as Oxytetracycline LA yesterday reviewed today lists the same
250 again as "not yet recorded", with no left-out line: dosing the list gives
them a second dose and leaves 150 untreated. The same happens on one day when
set 2's product is typed another way ("Oxytet LA").

Now a pen-set review reports, for the animals it lists, the latest dose of the
same type and product within 7 days of its date, before or after it
(``recent_doses``), and the other products of the same type recorded on its
date (``same_day_other_products``). The writer refuses an unlinked pen write
whose animals have the product recorded in that window unless the operator
says the vet ordered the repeat (``recent_dose_acknowledged``). Another product
the same day is only reported.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.api import health as health_api
from app.db import get_sessionmaker
from app.models import HealthEvent
from app.utils import today

from .conftest import owner_with_farm
from .test_health_extended import get_batch, make_batch
from .test_health_pen_sets import PRODUCT, _seed_pen
from .test_health_safety import _seed_herd_round_task

RECENT_DOSE_DETAIL = (
    "Some of these animals already have this product recorded in the last 7 days; "
    "confirm the vet ordered a repeat"
)


def _iso(value: date) -> str:
    return value.isoformat()


def _review(
    on: date, *, product: str = PRODUCT, kind: str = "TREATMENT", partial: bool = True
) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "repeat_check": {"type": kind, "date": _iso(on), "product_name": product},
        **({"allow_partial": True} if partial else {}),
    }


def _write(
    animal_ids: list[int], on: date, *, product: str | None = PRODUCT, **extra: object
) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "type": "TREATMENT",
        "product_name": product,
        "date": _iso(on),
        "withdrawal_until": _iso(on + timedelta(days=28)),
        "expected_animal_ids": animal_ids,
        # medicine-fu-01 (pa-22): an antibiotic or NSAID record names the
        # prescribing vet and the prescription's reference (ignored on the
        # other products' rows).
        "vet_name": "Dr Rao",
        "prescription_ref": "Rx 1",
        **extra,
    }


async def _preview(
    client: httpx.AsyncClient, owner: dict[str, str], payload: dict[str, object]
) -> dict[str, Any]:
    response = await client.post("/api/health/events/preview", headers=owner, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


async def _post(
    client: httpx.AsyncClient, owner: dict[str, str], payload: dict[str, object]
) -> httpx.Response:
    return await client.post("/api/health/events", headers=owner, json=payload)


async def _event_count(farm_id: int) -> int:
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


async def _record_set_one(
    client: httpx.AsyncClient, owner: dict[str, str], pen: list[int], on: date
) -> list[int]:
    first = await _preview(client, owner, _review(on))
    assert first["target_animal_ids"] == pen[:250]
    assert first["recent_doses"] == [] and first["same_day_other_products"] == []
    recorded = await _post(client, owner, _write(first["target_animal_ids"], on))
    assert recorded.status_code == 201, recorded.text
    return list(first["target_animal_ids"])


async def test_a_set_continued_the_next_day_flags_the_animals_dosed_the_day_before(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-next-day@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 400, prefix="MK")
    d1, d2 = today() - timedelta(days=1), today()
    set_one = await _record_set_one(client, owner, pen, d1)

    # D2, same pen, type and product: nobody is left out (another date), and
    # the review lists the same 250 again. Each is flagged with its D1 dose.
    reopened = await _preview(client, owner, _review(d2))
    assert reopened["target_animal_ids"] == set_one
    assert reopened["already_recorded_count"] == 0
    assert reopened["matching_count"] == 400
    assert reopened["recent_doses"] == [
        {"animal_id": animal_id, "date": _iso(d1), "product_name": PRODUCT} for animal_id in set_one
    ]
    assert reopened["same_day_other_products"] == []

    # Without the vet's confirmation nothing is written.
    before = await _event_count(farm_id)
    refused = await _post(client, owner, _write(set_one, d2))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL == health_api.RECENT_DOSE_DETAIL
    assert await _event_count(farm_id) == before
    # One flagged animal in a set refuses the whole set.
    mixed = await _post(client, owner, _write([*pen[250:260], set_one[0]], d2))
    assert mixed.status_code == 409, mixed.text
    assert mixed.json()["detail"] == RECENT_DOSE_DETAIL
    assert await _event_count(farm_id) == before

    # "Use D1": the 250 drop out, the review lists the 150 not yet dosed, and
    # they have no recent dose.
    finish = await _preview(client, owner, _review(d1))
    assert finish["target_animal_ids"] == pen[250:]
    assert finish["already_recorded_count"] == 250
    assert finish["recent_doses"] == []
    finished = await _post(client, owner, _write(finish["target_animal_ids"], d1))
    assert finished.status_code == 201, finished.text

    # A repeat the vet ordered (the next dose of a course) records with the box.
    acknowledged = await _post(client, owner, _write(set_one, d2, recent_dose_acknowledged=True))
    assert acknowledged.status_code == 201, acknowledged.text
    assert len(acknowledged.json()) == 250
    assert await _event_count(farm_id) == 650


async def test_a_vet_ordered_repeat_on_day_three_records_after_the_tick(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-course@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 40, prefix="CRS")
    day_one = today() - timedelta(days=2)
    first = await _preview(client, owner, _review(day_one))
    assert (
        await _post(client, owner, _write(first["target_animal_ids"], day_one))
    ).status_code == 201

    third = await _preview(client, owner, _review(today()))
    assert third["target_animal_ids"] == pen
    assert [dose["date"] for dose in third["recent_doses"]] == [_iso(day_one)] * 40
    refused = await _post(client, owner, _write(pen, today()))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    recorded = await _post(client, owner, _write(pen, today(), recent_dose_acknowledged=True))
    assert recorded.status_code == 201, recorded.text
    assert await _event_count(farm_id) == 80


async def test_set_two_retyped_under_another_name_is_reported_but_not_blocked(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-retyped@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 400, prefix="RT")
    d1 = today() - timedelta(days=1)
    set_one = await _record_set_one(client, owner, pen, d1)

    retyped = await _preview(client, owner, _review(d1, product="Oxytet LA"))
    assert retyped["target_animal_ids"] == set_one
    assert retyped["already_recorded_count"] == 0
    assert retyped["recent_doses"] == []
    assert retyped["same_day_other_products"] == [
        {"animal_id": animal_id, "product_name": PRODUCT} for animal_id in set_one
    ]
    written = await _post(client, owner, _write(set_one, d1, product="Oxytet LA"))
    assert written.status_code == 201, written.text


async def test_the_window_is_the_seven_days_either_side_of_the_review_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-window@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 5, prefix="WIN")
    eight, seven = today() - timedelta(days=8), today() - timedelta(days=7)
    assert (await _post(client, owner, _write(pen[:2], eight))).status_code == 201
    assert (await _post(client, owner, _write(pen[2:3], seven))).status_code == 201

    # A dose 8 days earlier is not recent; 7 days earlier is.
    review = await _preview(client, owner, _review(today()))
    assert review["target_animal_ids"] == pen
    assert review["recent_doses"] == [
        {"animal_id": pen[2], "date": _iso(seven), "product_name": PRODUCT}
    ]
    assert (await _post(client, owner, _write(pen[:2], today()))).status_code == 201
    refused = await _post(client, owner, _write(pen[2:], today()))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL
    assert (await _post(client, owner, _write(pen[4:], today()))).status_code == 201

    # The window is anchored on the review's date, not on today, and looks
    # both ways: a review dated back (the client's "Use <date>") still sees the
    # doses recorded after its date, each animal's latest one. A dose 7 days
    # after it is in the window.
    backdated = await _preview(client, owner, _review(seven))
    assert backdated["target_animal_ids"] == [pen[0], pen[1], pen[3], pen[4]]
    assert backdated["already_recorded_count"] == 1
    assert backdated["recent_doses"] == [
        {"animal_id": animal_id, "date": _iso(today()), "product_name": PRODUCT}
        for animal_id in (pen[0], pen[1], pen[4])
    ]
    later_dose = await _post(client, owner, _write([pen[3], pen[4]], seven))
    assert later_dose.status_code == 409, later_dose.text
    assert later_dose.json()["detail"] == RECENT_DOSE_DETAIL

    # A dose 8 days after the review's date is not in the window.
    earlier = await _preview(client, owner, _review(eight))
    assert earlier["target_animal_ids"] == pen[2:]
    assert earlier["already_recorded_count"] == 2
    assert earlier["recent_doses"] == [
        {"animal_id": pen[2], "date": _iso(seven), "product_name": PRODUCT}
    ]
    before = await _event_count(farm_id)
    clear = await _post(client, owner, _write([pen[3], pen[4]], eight))
    assert clear.status_code == 201, clear.text
    assert await _event_count(farm_id) == before + 2


async def test_only_the_latest_same_type_same_product_dose_of_this_farm_is_reported(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-latest@farm.in", farm_name="Alpha")
    other = await owner_with_farm(client, email="hfu-fu02-other@farm.in", farm_name="Beta")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 3, prefix="LT")
    await _seed_pen(int(other["X-Farm-Id"]), 3, prefix="LT-B")
    five, two = today() - timedelta(days=5), today() - timedelta(days=2)
    assert (await _post(client, owner, _write(pen, five))).status_code == 201
    # The same product typed another way (case, padding) is the same product.
    retyped = _write(pen[:1], two, product="  OXYTETRACYCLINE la ", recent_dose_acknowledged=True)
    assert (await _post(client, owner, retyped)).status_code == 201
    # Another type, another product or no product is not this treatment.
    vitamin = _write(pen[1:2], two, type="VITAMIN", withdrawal_until=None)
    assert (await _post(client, owner, vitamin)).status_code == 201
    assert (
        await _post(client, owner, _write(pen[1:2], two, product="Meloxicam"))
    ).status_code == 201
    assert (
        await _post(client, owner, _write(pen[2:], two, product=None, withdrawal_until=None))
    ).status_code == 201

    review = await _preview(client, owner, _review(today()))
    assert review["recent_doses"] == [
        {"animal_id": pen[0], "date": _iso(two), "product_name": "OXYTETRACYCLINE la"},
        {"animal_id": pen[1], "date": _iso(five), "product_name": PRODUCT},
        {"animal_id": pen[2], "date": _iso(five), "product_name": PRODUCT},
    ]
    # Another farm's pen sees none of it.
    foreign = await _preview(client, other, _review(today()))
    assert foreign["recent_doses"] == []


async def test_other_products_the_same_day_are_listed_once_per_animal_and_name(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-others@farm.in")
    pen = await _seed_pen(int(owner["X-Farm-Id"]), 3, prefix="OT")
    on = today()
    for product in ("Oxytet LA", "oxytet la", "Meloxicam"):
        written_other = await _post(
            client, owner, _write(pen[:1], on, product=product, same_day_repeat_acknowledged=True)
        )
        assert written_other.status_code == 201, written_other.text
    # An unnamed treatment, another type and another day are not listed.
    assert (
        await _post(client, owner, _write(pen[1:2], on, product=None, withdrawal_until=None))
    ).status_code == 201
    vitamin = _write(pen[1:2], on, product="Vitamin AD3", type="VITAMIN", withdrawal_until=None)
    assert (await _post(client, owner, vitamin)).status_code == 201
    earlier = today() - timedelta(days=1)
    assert (
        await _post(client, owner, _write(pen[2:], earlier, product="Oxytet LA"))
    ).status_code == 201

    review = await _preview(client, owner, _review(on))
    assert review["target_animal_ids"] == pen
    others = review["same_day_other_products"]
    assert [row["animal_id"] for row in others] == [pen[0], pen[0]]
    assert sorted(row["product_name"].lower() for row in others) == ["meloxicam", "oxytet la"]
    assert review["recent_doses"] == []
    # None of it blocks the write.
    written = await _post(client, owner, _write(pen, on))
    assert written.status_code == 201, written.text


async def test_old_clients_and_other_scopes_keep_their_rules(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-scopes@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 5, prefix="SC")
    yesterday = today() - timedelta(days=1)
    assert (await _post(client, owner, _write(pen, yesterday))).status_code == 201

    # A review without repeat_check (an old client) reports nothing, but the
    # writer still refuses the repeat.
    plain = await _preview(client, owner, {"scope": "bucket", "bucket": "MALE_KIDS"})
    assert plain["recent_doses"] == [] and plain["same_day_other_products"] == []
    refused = await _post(client, owner, _write(plain["target_animal_ids"], today()))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == RECENT_DOSE_DETAIL

    # A second dose the same day is the vet's own repeat: its review lists the
    # whole pen and reports no recent dose, and its acknowledgement covers it.
    assert (
        await _post(client, owner, _write(pen, today(), recent_dose_acknowledged=True))
    ).status_code == 201
    repeat_review = await _preview(
        client,
        owner,
        {**_review(today(), partial=False), "include_same_day_repeats": True},
    )
    assert repeat_review["target_animal_ids"] == pen
    assert repeat_review["recent_doses"] == []
    repeat = await _post(client, owner, _write(pen, today(), same_day_repeat_acknowledged=True))
    assert repeat.status_code == 201, repeat.text

    # A pen write without a product has nothing to compare.
    for _ in (1, 2):
        unnamed = await _post(
            client, owner, _write(pen[:2], today(), product=None, withdrawal_until=None)
        )
        assert unnamed.status_code == 201, unnamed.text

    # Batch scope (its exact quarantine set) is not a pen set.
    batch = await make_batch(client, owner, count=2, date=_iso(yesterday))
    detail = await get_batch(client, owner, batch["id"])
    ids = sorted(int(row["id"]) for row in detail["animals"])
    batch_write = {
        "scope": "batch",
        "purchase_batch_id": batch["id"],
        "type": "TREATMENT",
        "product_name": PRODUCT,
        "expected_animal_ids": ids,
        # medicine-fu-01 (pa-22): the antibiotic's prescription.
        "vet_name": "Dr Rao",
        "prescription_ref": "Rx 1",
    }
    assert (await _post(client, owner, {**batch_write, "date": _iso(yesterday)})).status_code == 201
    assert (await _post(client, owner, {**batch_write, "date": _iso(today())})).status_code == 201


async def test_a_linked_herd_round_set_is_never_flagged(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-round@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _seed_pen(farm_id, 3, prefix="RND", bucket="FOUNDATION", sex="F")
    round_id = await _seed_herd_round_task(owner, "PPR round")
    preview = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": "PPR",
            "allow_partial": True,
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["target_count"] == 3
    assert body["recent_doses"] == [] and body["same_day_other_products"] == []


async def test_the_acknowledgement_is_a_strict_boolean(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="hfu-fu02-strict@farm.in")
    coerced = await _post(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": 1,
            "type": "TREATMENT",
            "recent_dose_acknowledged": "true",
        },
    )
    assert coerced.status_code == 422, coerced.text


def test_the_window_is_seven_days() -> None:
    assert health_api.RECENT_DOSE_WINDOW_DAYS == 7


SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


def test_the_recent_dose_refusal_is_pinned_byte_exact_for_the_telugu_crew() -> None:
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text("utf-8")
    assert json.dumps(health_api.RECENT_DOSE_DETAIL) in source
