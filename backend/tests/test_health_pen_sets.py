"""hfu-10: a pen treatment of more than 250 animals with no round is recorded in sets.

A reviewed bulk set carries at most 250 animals (MAX_BULK_BUCKET_TARGETS). A
herd round's pen is reviewed set by set (health-05), but an unlinked review of
a pen above the cap was refused with "split it into smaller reviewed sets",
and allow_partial needed a herd duty. The vet orders oxytetracycline LA (a
meat withdrawal) for 300 male kids in MALE_KIDS: the only path was 300
single-animal entries, the treatment went unrecorded, and the sale checks
read only recorded withdrawal_until, so the males could be sold mid-withdrawal.

Now an unlinked bucket review that names the event's type, date and product
(``repeat_check``) can be partial: the animals already recorded with that
product that day drop out of the next review, so a dialog closed after set 1
and reopened lists only the rest. The writer refuses an unlinked pen write
that would record the same product twice the same day for an animal unless
the operator says it is a real second dose (``same_day_repeat_acknowledged``).
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.api import health as health_api
from app.db import get_sessionmaker
from app.models import Animal, HealthEvent
from app.utils import today

from .conftest import owner_with_farm
from .test_health_extended import get_batch, make_animal, make_batch
from .test_health_safety import _seed_herd_round_task, wait_for_lock_waiter
from .type_helpers import Headers

PRODUCT = "Oxytetracycline LA"
CAP_DETAIL = "Bulk health scope exceeds 250 animals; split it into smaller reviewed sets"


def _iso(value: date) -> str:
    return value.isoformat()


async def _seed_pen(
    farm_id: int, count: int, *, prefix: str, bucket: str = "MALE_KIDS", sex: str = "M"
) -> list[int]:
    async with get_sessionmaker()() as db:
        animals = [
            Animal(
                farm_id=farm_id,
                tag_number=f"{prefix}-{number:03d}",
                breed="Osmanabadi",
                sex=sex,
                source="PURCHASED",
                current_bucket=bucket,
                status="ACTIVE",
            )
            for number in range(count)
        ]
        db.add_all(animals)
        await db.commit()
        return [animal.id for animal in animals]


def _repeat_check(
    product: str = PRODUCT, *, kind: str = "TREATMENT", on: date | None = None
) -> dict[str, object]:
    return {"type": kind, "date": _iso(on or today()), "product_name": product}


def _pen_preview(**extra: object) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "repeat_check": _repeat_check(),
        "allow_partial": True,
        **extra,
    }


def _pen_record(animal_ids: list[int], **extra: object) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "type": "TREATMENT",
        "product_name": PRODUCT,
        "date": _iso(today()),
        "withdrawal_until": _iso(today() + timedelta(days=28)),
        "expected_animal_ids": animal_ids,
        # medicine-fu-01 (pa-22): an antibiotic or NSAID record names the
        # prescribing vet and the prescription's reference.
        "vet_name": "Dr Rao",
        "prescription_ref": "Rx 1",
        **extra,
    }


async def _preview(
    client: httpx.AsyncClient, owner: Headers, payload: dict[str, object]
) -> dict[str, Any]:
    response = await client.post("/api/health/events/preview", headers=owner, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


async def _record(
    client: httpx.AsyncClient, owner: Headers, payload: dict[str, object]
) -> httpx.Response:
    return await client.post("/api/health/events", headers=owner, json=payload)


async def _events_per_animal(farm_id: int) -> dict[int, int]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent.animal_id, func.count())
                .where(HealthEvent.farm_id == farm_id, HealthEvent.animal_id.is_not(None))
                .group_by(HealthEvent.animal_id)
            )
        ).all()
    return {int(animal_id): int(count) for animal_id, count in rows}


async def test_an_unlinked_pen_treatment_above_the_cap_is_recorded_in_sets_and_holds_the_sale(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-oxytet@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 260, prefix="MK")

    # Without allow_partial the whole-scope review keeps its cap.
    whole = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={"scope": "bucket", "bucket": "MALE_KIDS", "repeat_check": _repeat_check()},
    )
    assert whole.status_code == 409, whole.text
    assert whole.json()["detail"] == CAP_DETAIL

    first = await _preview(client, owner, _pen_preview())
    assert first["target_animal_ids"] == pen[:250]
    assert first["target_count"] == first["max_targets"] == 250
    assert first["has_more"] is True
    assert first["matching_count"] == 260
    assert first["already_recorded_count"] == 0
    assert first["task_id"] is None
    recorded = await _record(client, owner, _pen_record(first["target_animal_ids"]))
    assert recorded.status_code == 201, recorded.text
    assert len(recorded.json()) == 250

    # The animals just recorded drop out: the next review is the rest of the pen.
    second = await _preview(client, owner, _pen_preview())
    assert second["target_animal_ids"] == pen[250:]
    assert second["target_count"] == 10
    assert second["has_more"] is False
    assert second["matching_count"] == 10
    assert second["already_recorded_count"] == 250
    finished = await _record(client, owner, _pen_record(second["target_animal_ids"]))
    assert finished.status_code == 201, finished.text
    assert len(finished.json()) == 10

    # Every male has the treatment exactly once, with its withdrawal.
    assert await _events_per_animal(farm_id) == dict.fromkeys(pen, 1)
    async with get_sessionmaker()() as db:
        withdrawals = set(
            (
                await db.execute(
                    select(HealthEvent.withdrawal_until).where(HealthEvent.farm_id == farm_id)
                )
            ).scalars()
        )
    assert withdrawals == {today() + timedelta(days=28)}
    for animal_id in (pen[0], pen[249], pen[250], pen[-1]):
        sold = await client.post(
            f"/api/animals/{animal_id}/status", headers=owner, json={"new_status": "SOLD"}
        )
        assert sold.status_code == 409, sold.text
        assert sold.json()["detail"] == (
            "Sale/cull is blocked by medicine withdrawal through "
            f"{_iso(today() + timedelta(days=28))}"
        )


async def test_a_reopened_dialog_reviews_only_the_animals_not_yet_recorded_that_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-reopen@farm.in")
    pen = await _seed_pen(int(owner["X-Farm-Id"]), 260, prefix="RE")
    first = await _preview(client, owner, _pen_preview())
    recorded = await _record(client, owner, _pen_record(first["target_animal_ids"]))
    assert recorded.status_code == 201, recorded.text

    # A fresh review with no client state (the dialog was closed after set 1
    # and reopened), even a whole-scope one, lists only the 10.
    reopened = await _preview(
        client,
        owner,
        {"scope": "bucket", "bucket": "MALE_KIDS", "repeat_check": _repeat_check()},
    )
    assert reopened["target_animal_ids"] == pen[250:]
    assert reopened["has_more"] is False
    assert reopened["matching_count"] is None
    assert reopened["already_recorded_count"] == 250

    # The product is matched without case or surrounding spaces.
    padded = await _preview(
        client, owner, _pen_preview(repeat_check=_repeat_check("  oxytetracycline la  "))
    )
    assert padded["target_animal_ids"] == pen[250:]
    assert padded["already_recorded_count"] == 250

    # Another product, another type or another date is not a repeat.
    for other in (
        _repeat_check("Meloxicam"),
        _repeat_check(kind="VITAMIN"),
        _repeat_check(on=today() - timedelta(days=1)),
    ):
        fresh = await _preview(client, owner, _pen_preview(repeat_check=other))
        assert fresh["target_animal_ids"] == pen[:250], other
        assert fresh["has_more"] is True and fresh["matching_count"] == 260
        assert fresh["already_recorded_count"] == 0

    # Without repeat_check the whole-scope review keeps its cap.
    whole = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={"scope": "bucket", "bucket": "MALE_KIDS"},
    )
    assert whole.status_code == 409, whole.text
    assert whole.json()["detail"] == CAP_DETAIL


async def test_a_pen_fully_recorded_reviews_as_empty_with_its_left_out_count(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-done@farm.in")
    pen = await _seed_pen(int(owner["X-Farm-Id"]), 3, prefix="DONE")
    first = await _preview(client, owner, _pen_preview())
    assert first["target_animal_ids"] == pen
    recorded = await _record(client, owner, _pen_record(pen))
    assert recorded.status_code == 201, recorded.text

    # Nothing is left to record: the review says how many were left out
    # instead of "No active animals match the given scope".
    again = await _preview(client, owner, _pen_preview())
    assert again["target_animal_ids"] == []
    assert again["target_animals"] == []
    assert again["target_count"] == 0
    assert again["has_more"] is False
    assert again["matching_count"] == 0
    assert again["already_recorded_count"] == 3

    # An empty pen is still refused as before.
    empty = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={"scope": "bucket", "bucket": "FEMALE_KIDS", "repeat_check": _repeat_check()},
    )
    assert empty.status_code == 400, empty.text
    assert empty.json()["detail"] == "No active animals match the given scope"


async def test_a_second_dose_the_same_day_needs_the_box_and_is_reviewed_whole(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-repeat@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 200, prefix="BID")
    first = await _preview(client, owner, _pen_preview())
    assert first["target_animal_ids"] == pen and first["has_more"] is False
    assert first["matching_count"] == 200
    recorded = await _record(client, owner, _pen_record(pen))
    assert recorded.status_code == 201, recorded.text

    # include_same_day_repeats lists the pen from the start.
    repeat_payload = {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "repeat_check": _repeat_check(),
        "include_same_day_repeats": True,
    }
    repeat = await _preview(client, owner, repeat_payload)
    assert repeat["target_animal_ids"] == pen
    assert repeat["has_more"] is False
    assert repeat["already_recorded_count"] == 0

    refused = await _record(client, owner, _pen_record(repeat["target_animal_ids"]))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL
    assert refused.json()["code"] == "STALE_STATE_CONFLICT"
    assert await _events_per_animal(farm_id) == dict.fromkeys(pen, 1)

    acknowledged = await _record(
        client,
        owner,
        _pen_record(repeat["target_animal_ids"], same_day_repeat_acknowledged=True),
    )
    assert acknowledged.status_code == 201, acknowledged.text
    assert len(acknowledged.json()) == 200
    assert await _events_per_animal(farm_id) == dict.fromkeys(pen, 2)

    # A repeat review is one whole set: in sets it would list the same first
    # 250 animals after every set (nothing drops out), so the crew would dose
    # them again. Above the cap it is refused with its own reason.
    await _seed_pen(farm_id, 60, prefix="BID-MORE")
    whole = await client.post("/api/health/events/preview", headers=owner, json=repeat_payload)
    assert whole.status_code == 409, whole.text
    assert whole.json()["detail"] == health_api.SAME_DAY_REPEAT_SCOPE_DETAIL
    partial = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={**repeat_payload, "allow_partial": True},
    )
    assert partial.status_code == 422, partial.text


async def test_animals_recorded_between_review_and_write_refuse_the_whole_set(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-interleaved@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 260, prefix="IL")
    first = await _preview(client, owner, _pen_preview())
    reviewed = first["target_animal_ids"]
    assert reviewed == pen[:250]

    # Another tablet records five of the reviewed set meanwhile.
    other = await _record(client, owner, _pen_record(reviewed[100:105]))
    assert other.status_code == 201, other.text

    stale = await _record(client, owner, _pen_record(reviewed))
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL
    # Nothing of the stale set was written.
    assert await _events_per_animal(farm_id) == dict.fromkeys(reviewed[100:105], 1)

    # The next review leaves the five out.
    again = await _preview(client, owner, _pen_preview())
    assert again["target_animal_ids"] == [*pen[:100], *pen[105:255]]
    assert again["has_more"] is True
    assert again["matching_count"] == 255
    assert again["already_recorded_count"] == 5


async def test_two_tablets_recording_the_same_set_at_once_write_it_once(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-race@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 20, prefix="RACE")
    first = await _preview(client, owner, _pen_preview())
    reviewed = first["target_animal_ids"]

    # Both writes queue on the first animal's lock; the second one to get the
    # locks sees the first one's committed events.
    holder = get_sessionmaker()()
    await holder.execute(select(Animal.id).where(Animal.id == pen[0]).with_for_update())
    requests = [asyncio.create_task(_record(client, owner, _pen_record(reviewed))) for _ in (1, 2)]
    try:
        await wait_for_lock_waiter(2)
        await holder.rollback()
        async with asyncio.timeout(10):
            responses = await asyncio.gather(*requests)
    finally:
        await holder.rollback()
        await holder.close()
        for request in requests:
            if not request.done():
                request.cancel()
    assert sorted(response.status_code for response in responses) == [201, 409]
    refused = next(response for response in responses if response.status_code == 409)
    assert refused.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL
    assert await _events_per_animal(farm_id) == dict.fromkeys(pen, 1)


async def test_an_unlinked_pen_write_that_repeats_the_same_day_is_refused_without_the_box(
    client: httpx.AsyncClient,
) -> None:
    """An old client reviews without repeat_check; the writer still refuses."""
    owner = await owner_with_farm(client, email="pen-sets-old-client@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed_pen(farm_id, 200, prefix="OLD")
    plain: dict[str, object] = {"scope": "bucket", "bucket": "MALE_KIDS"}
    reviewed = (await _preview(client, owner, plain))["target_animal_ids"]
    assert reviewed == pen
    first = await _record(client, owner, _pen_record(reviewed))
    assert first.status_code == 201, first.text

    for repeat in (
        _pen_record(reviewed),
        _pen_record(reviewed, product_name="  OXYTETRACYCLINE la "),
        # An omitted date is the farm's business date.
        {key: value for key, value in _pen_record(reviewed).items() if key != "date"},
        _pen_record(reviewed[:1]),
    ):
        refused = await _record(client, owner, repeat)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL
    assert await _events_per_animal(farm_id) == dict.fromkeys(pen, 1)

    # Another product or another type is not a repeat.
    for other in (
        _pen_record(reviewed[:1], product_name="Meloxicam"),
        _pen_record(reviewed[:1], type="VITAMIN", withdrawal_until=None),
    ):
        accepted = await _record(client, owner, other)
        assert accepted.status_code == 201, accepted.text
    # Another day is not a same-day repeat, but since health-fu-02 a dose of
    # the product within 7 days of it (here the day after) needs the vet's
    # word: without recent_dose_acknowledged the set dated back would record
    # the animal dosed today a second time.
    another_day = _pen_record(
        reviewed[:1],
        date=_iso(today() - timedelta(days=1)),
        withdrawal_until=_iso(today() + timedelta(days=27)),
    )
    refused_recent = await _record(client, owner, another_day)
    assert refused_recent.status_code == 409, refused_recent.text
    assert refused_recent.json()["detail"] == health_api.RECENT_DOSE_DETAIL
    accepted_recent = await _record(
        client, owner, {**another_day, "recent_dose_acknowledged": True}
    )
    assert accepted_recent.status_code == 201, accepted_recent.text

    # A pen write without a product has nothing to compare: unchanged.
    for _ in (1, 2):
        unnamed = await _record(
            client, owner, _pen_record(reviewed[1:3], product_name=None, withdrawal_until=None)
        )
        assert unnamed.status_code == 201, unnamed.text
        blank = await _record(
            client, owner, _pen_record(reviewed[3:5], product_name="   ", withdrawal_until=None)
        )
        assert blank.status_code == 201, blank.text


async def test_animal_and_batch_scope_writes_keep_their_rules(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-other-scopes@farm.in")
    animal = await make_animal(client, owner, tag="SINGLE-1")
    single = {
        "scope": "animal",
        "animal_id": animal["id"],
        "type": "TREATMENT",
        "product_name": PRODUCT,
        "date": _iso(today()),
        # medicine-fu-01 (pa-22): the antibiotic's prescription.
        "vet_name": "Dr Rao",
        "prescription_ref": "Rx 1",
    }
    for _ in (1, 2):
        response = await _record(client, owner, single)
        assert response.status_code == 201, response.text

    batch = await make_batch(client, owner, count=2)
    detail = await get_batch(client, owner, batch["id"])
    ids = sorted(int(row["id"]) for row in detail["animals"])
    for _ in (1, 2):
        response = await _record(
            client,
            owner,
            {
                "scope": "batch",
                "purchase_batch_id": batch["id"],
                "type": "TREATMENT",
                "product_name": PRODUCT,
                "date": _iso(today()),
                "expected_animal_ids": ids,
                # medicine-fu-01 (pa-22): the antibiotic's prescription.
                "vet_name": "Dr Rao",
                "prescription_ref": "Rx 1",
            },
        )
        assert response.status_code == 201, response.text


async def test_repeat_review_inputs_are_refused_outside_an_unlinked_pen_review(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-refusals@farm.in")
    await _seed_pen(int(owner["X-Farm-Id"]), 3, prefix="REF", bucket="FOUNDATION", sex="F")
    round_id = await _seed_herd_round_task(owner, "PPR round")
    batch = await make_batch(client, owner, count=2)
    bucket = {"scope": "bucket", "bucket": "FOUNDATION"}
    refused: list[dict[str, object]] = [
        # repeat_check with a linked duty (its coverage already drops dosed animals).
        {**bucket, "task_id": round_id, "round_component": "PPR", "repeat_check": _repeat_check()},
        {
            **bucket,
            "task_id": round_id,
            "round_component": "PPR",
            "repeat_check": _repeat_check(),
            "allow_partial": True,
        },
        {**bucket, "task_id": round_id, "include_same_day_repeats": True},
        # An unlinked partial review needs repeat_check.
        {**bucket, "allow_partial": True},
        # Batch scope keeps its whole-batch snapshot.
        {"scope": "batch", "purchase_batch_id": batch["id"], "allow_partial": True},
        {
            "scope": "batch",
            "purchase_batch_id": batch["id"],
            "repeat_check": _repeat_check(),
            "allow_partial": True,
        },
        {"scope": "batch", "purchase_batch_id": batch["id"], "repeat_check": _repeat_check()},
        # A blank, missing, oversized or future product check.
        {**bucket, "repeat_check": _repeat_check("   "), "allow_partial": True},
        {**bucket, "repeat_check": _repeat_check(""), "allow_partial": True},
        {**bucket, "repeat_check": {"type": "TREATMENT", "date": _iso(today())}},
        {**bucket, "repeat_check": _repeat_check("x" * 121)},
        {**bucket, "repeat_check": _repeat_check(on=today() + timedelta(days=5))},
        {**bucket, "repeat_check": {**_repeat_check(), "type": "SURGERY"}},
        {**bucket, "repeat_check": {**_repeat_check(), "extra": 1}},
        # include_same_day_repeats modifies a repeat check, as one whole set.
        {**bucket, "include_same_day_repeats": True},
        {
            **bucket,
            "repeat_check": _repeat_check(),
            "include_same_day_repeats": True,
            "allow_partial": True,
        },
        {**bucket, "repeat_check": _repeat_check(), "include_same_day_repeats": "true"},
    ]
    for payload in refused:
        response = await client.post("/api/health/events/preview", headers=owner, json=payload)
        assert response.status_code == 422, (payload, response.text)

    # The product's wire limit is accepted.
    longest = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={**bucket, "repeat_check": _repeat_check("x" * 120), "allow_partial": True},
    )
    assert longest.status_code == 200, longest.text
    # The acknowledgement is a strict boolean.
    coerced = await _record(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": 1,
            "type": "TREATMENT",
            "same_day_repeat_acknowledged": "true",
        },
    )
    assert coerced.status_code == 422, coerced.text


async def test_already_recorded_count_is_bounded(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="pen-sets-bound@farm.in")
    pen = await _seed_pen(int(owner["X-Farm-Id"]), 260, prefix="BND")
    first = await _preview(client, owner, _pen_preview())
    recorded = await _record(client, owner, _pen_record(first["target_animal_ids"]))
    assert recorded.status_code == 201, recorded.text

    monkeypatch.setattr(health_api, "MAX_PARTIAL_PREVIEW_MATCH_COUNT", 250)
    exact = await _preview(client, owner, _pen_preview())
    assert exact["already_recorded_count"] == 250
    assert exact["target_animal_ids"] == pen[250:]

    # Past the bound the count is unknown, never a wrong figure.
    monkeypatch.setattr(health_api, "MAX_PARTIAL_PREVIEW_MATCH_COUNT", 249)
    beyond = await _preview(client, owner, _pen_preview())
    assert beyond["already_recorded_count"] is None
    assert beyond["target_animal_ids"] == pen[250:]


async def test_a_plain_review_reports_nothing_left_out(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="pen-sets-plain@farm.in")
    await _seed_pen(int(owner["X-Farm-Id"]), 2, prefix="PLAIN")
    plain = await _preview(client, owner, {"scope": "bucket", "bucket": "MALE_KIDS"})
    assert plain["already_recorded_count"] == 0
    assert plain["has_more"] is False and plain["matching_count"] is None


SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


def test_the_pen_set_refusals_are_pinned_byte_exact_for_the_telugu_crew() -> None:
    """The client localizes the cap (still sent to old clients), the same-day
    repeat and the repeat-review cap by their exact English detail."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text("utf-8")
    assert json.dumps(health_api.SAME_DAY_REPEAT_DETAIL) in source
    assert json.dumps(health_api.SAME_DAY_REPEAT_SCOPE_DETAIL) in source
    assert json.dumps(CAP_DETAIL) in source
