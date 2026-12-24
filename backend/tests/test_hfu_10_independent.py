"""hfu-10 independent verification: an unlinked pen treatment above 250 in sets.

An unlinked whole-bucket review that names the event's type, date and product
(``repeat_check``) may be partial: the animals already recorded with that
product that day drop out of the next review, and the writer refuses an
unlinked pen write that would record the same product twice the same day for
an animal unless ``same_day_repeat_acknowledged``. These cases aim at what the
implementer's own file does not pin:

* the spec's scenario at 300 head, with set 1 recorded by the vet and set 2 by
  the owner from a fresh (reopened) review: every animal is held from sale
  AND cull, and a third review is empty;
* the left-out count reads only ACTIVE animals still in this pen: a culled
  animal and one moved out are not counted, one treated elsewhere today and
  moved in is left out;
* a single-animal entry and a herd round's linked dose both count as
  recorded, for the review and for the writer;
* a backdated pen treatment is tracked by its own date;
* the exact cap boundary after animals are left out (251 and 250 remaining),
  with and without allow_partial;
* another farm's events, an event with no product and an event of another
  type never count; a Telugu product name and Unicode-space padding match the
  way the writer stores them;
* a refused repeat books no expense; a role without health.manage can do
  neither; the acknowledgement is harmless where no check applies.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select, update

from app.api import health as health_api
from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Transaction
from app.utils import today

from .conftest import owner_with_farm
from .test_health_extended import get_batch, make_batch, worker_with_role
from .test_health_safety import _seed_herd_round_task

OXY = "Oxytetracycline LA"
CAP_DETAIL = "Bulk health scope exceeds 250 animals; split it into smaller reviewed sets"
WITHDRAWAL_DAYS = 28


def _iso(value: date) -> str:
    return value.isoformat()


async def _seed(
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


def _check(
    product: str = OXY, *, kind: str = "TREATMENT", on: date | None = None
) -> dict[str, str]:
    return {"type": kind, "date": _iso(on or today()), "product_name": product}


def _review(bucket: str = "MALE_KIDS", *, partial: bool = True, **check: Any) -> dict[str, object]:
    payload: dict[str, object] = {
        "scope": "bucket",
        "bucket": bucket,
        "repeat_check": _check(**check),
    }
    if partial:
        payload["allow_partial"] = True
    return payload


def _write(
    ids: list[int],
    bucket: str = "MALE_KIDS",
    *,
    product: str | None = OXY,
    kind: str = "TREATMENT",
    on: date | None = None,
    withdrawal: bool = True,
    **extra: object,
) -> dict[str, object]:
    event_date = on or today()
    payload: dict[str, object] = {
        "scope": "bucket",
        "bucket": bucket,
        "type": kind,
        "date": _iso(event_date),
        "expected_animal_ids": ids,
        # medicine-fu-01 (pa-22): an antibiotic or NSAID record names the
        # prescribing vet and the prescription's reference (ignored on the
        # other products' rows).
        "vet_name": "Dr Rao",
        "prescription_ref": "Rx 1",
        **extra,
    }
    if product is not None:
        payload["product_name"] = product
    if withdrawal:
        payload["withdrawal_until"] = _iso(event_date + timedelta(days=WITHDRAWAL_DAYS))
    return payload


async def _preview(
    client: httpx.AsyncClient, headers: dict[str, str], payload: dict[str, object]
) -> dict[str, Any]:
    response = await client.post("/api/health/events/preview", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


async def _post(
    client: httpx.AsyncClient, headers: dict[str, str], payload: dict[str, object]
) -> httpx.Response:
    return await client.post("/api/health/events", headers=headers, json=payload)


async def _event_counts(farm_id: int) -> dict[int, int]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent.animal_id, func.count())
                .where(HealthEvent.farm_id == farm_id, HealthEvent.animal_id.is_not(None))
                .group_by(HealthEvent.animal_id)
            )
        ).all()
    return {int(animal_id): int(count) for animal_id, count in rows}


async def _transaction_count(farm_id: int) -> int:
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


async def test_300_male_kids_recorded_by_the_vet_and_the_owner_in_two_sets_hold_sale_and_cull(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-300@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    vet = await worker_with_role(client, owner, "VET", "hfu10-ind-vet@farm.in")
    pen = await _seed(farm_id, 300, prefix="MK")

    # The vet reviews set 1; reviewing is side-effect free (same answer twice).
    first = await _preview(client, vet, _review())
    assert first == await _preview(client, vet, _review())
    assert first["target_animal_ids"] == pen[:250]
    assert first["has_more"] is True
    assert first["matching_count"] == 300
    assert first["already_recorded_count"] == 0
    assert (await _post(client, vet, _write(first["target_animal_ids"]))).status_code == 201

    # The owner opens a fresh dialog: the vet's set drops out, whoever recorded it.
    second = await _preview(client, owner, _review())
    assert second["target_animal_ids"] == pen[250:]
    assert second["target_count"] == 50
    assert second["has_more"] is False
    assert second["matching_count"] == 50
    assert second["already_recorded_count"] == 250
    assert (await _post(client, owner, _write(second["target_animal_ids"]))).status_code == 201

    # Everyone once; nothing is left to review.
    assert await _event_counts(farm_id) == dict.fromkeys(pen, 1)
    done = await _preview(client, owner, _review())
    assert done["target_animal_ids"] == [] and done["target_count"] == 0
    assert done["has_more"] is False
    assert done["already_recorded_count"] == 300

    until = _iso(today() + timedelta(days=WITHDRAWAL_DAYS))
    for animal_id, status in (
        (pen[0], "SOLD"),
        (pen[249], "CULLED"),
        (pen[250], "SOLD"),
        (pen[299], "CULLED"),
    ):
        refused = await client.post(
            f"/api/animals/{animal_id}/status", headers=owner, json={"new_status": status}
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == (
            f"Sale/cull is blocked by medicine withdrawal through {until}"
        )


async def test_the_left_out_count_reads_only_active_animals_still_in_this_pen(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-moves@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    does = await _seed(farm_id, 7, prefix="FD", bucket="FOUNDATION", sex="F")
    bred = await _seed(farm_id, 1, prefix="BR", bucket="BREEDING", sex="F")
    product = "Meloxicam"

    # Treated today (no typed withdrawal): six of the Foundation does and the
    # Breeding doe; does[6] is not treated.
    for bucket, ids in (("FOUNDATION", does[:6]), ("BREEDING", bred)):
        listed = await _preview(client, owner, _review(bucket, product=product))
        assert set(ids) <= set(listed["target_animal_ids"])
        written = await _post(client, owner, _write(ids, bucket, product=product, withdrawal=False))
        assert written.status_code == 201, written.text

    # medicine-register (CAL-BAKRID): meloxicam now holds 28 days (the goat
    # table), so no treated doe can be culled today; does[0] leaves the herd by
    # dying instead (a death is never held), still an animal no longer active.
    culled = await client.post(
        f"/api/animals/{does[0]}/status", headers=owner, json={"new_status": "DEAD"}
    )
    assert culled.status_code == 200, culled.text
    # The pens swap one doe each (only current_bucket matters to a review).
    async with get_sessionmaker()() as db:
        for animal_id, to_bucket in ((does[1], "BREEDING"), (bred[0], "FOUNDATION")):
            await db.execute(
                update(Animal).where(Animal.id == animal_id).values(current_bucket=to_bucket)
            )
        await db.commit()

    # Foundation now: does[2..5] and the moved-in Breeding doe have it
    # recorded; the dead doe and the one moved out are not counted.
    foundation = await _preview(client, owner, _review("FOUNDATION", product=product))
    assert foundation["target_animal_ids"] == [does[6]]
    assert foundation["already_recorded_count"] == 5
    assert foundation["has_more"] is False

    # Breeding now holds only does[1], treated in Foundation this morning.
    breeding = await _preview(client, owner, _review("BREEDING", product=product))
    assert breeding["target_animal_ids"] == []
    assert breeding["already_recorded_count"] == 1
    # And the writer refuses to record it again there without the box.
    again = await _post(
        client, owner, _write([does[1]], "BREEDING", product=product, withdrawal=False)
    )
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL


async def test_a_single_animal_entry_counts_as_recorded_for_the_review_and_the_writer(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-single@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 260, prefix="SG")

    single = await _post(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": pen[0],
            "type": "TREATMENT",
            "product_name": "oxytetracycline la",
            "date": _iso(today()),
            "withdrawal_until": _iso(today() + timedelta(days=WITHDRAWAL_DAYS)),
            # medicine-fu-01 (pa-22): the antibiotic's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        },
    )
    assert single.status_code == 201, single.text

    first = await _preview(client, owner, _review())
    assert first["target_animal_ids"] == pen[1:251]
    assert first["has_more"] is True
    assert first["matching_count"] == 259
    assert first["already_recorded_count"] == 1

    # A single-animal entry for one of the reviewed set lands between the
    # review and the write (a second tablet): the whole set is refused.
    interleaved = await _post(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": pen[200],
            "type": "TREATMENT",
            "product_name": OXY,
            "date": _iso(today()),
            "withdrawal_until": _iso(today() + timedelta(days=WITHDRAWAL_DAYS)),
            # medicine-fu-01 (pa-22): the antibiotic's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        },
    )
    assert interleaved.status_code == 201, interleaved.text
    stale = await _post(client, owner, _write(first["target_animal_ids"]))
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL
    assert await _event_counts(farm_id) == {pen[0]: 1, pen[200]: 1}

    # Re-reviewed, both single entries are left out and the set completes.
    again = await _preview(client, owner, _review())
    assert again["already_recorded_count"] == 2
    assert pen[0] not in again["target_animal_ids"]
    assert pen[200] not in again["target_animal_ids"]
    assert again["target_animal_ids"] == [*pen[1:200], *pen[201:252]]
    assert (await _post(client, owner, _write(again["target_animal_ids"]))).status_code == 201
    last = await _preview(client, owner, _review())
    assert last["target_animal_ids"] == pen[252:]
    assert last["already_recorded_count"] == 252
    assert (await _post(client, owner, _write(last["target_animal_ids"]))).status_code == 201
    assert await _event_counts(farm_id) == dict.fromkeys(pen, 1)


async def test_a_herd_round_dose_counts_as_recorded_for_an_unlinked_review(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-round@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    does = await _seed(farm_id, 3, prefix="RD", bucket="FOUNDATION", sex="F")
    round_id = await _seed_herd_round_task(owner, "PPR round")

    reviewed = await _preview(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": "PPR",
            "allow_partial": True,
        },
    )
    assert reviewed["target_animal_ids"] == does
    # A linked round's own write is unchanged (the acknowledgement is ignored).
    linked = await _post(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "expected_animal_ids": does,
            "type": "VACCINE",
            "disease_target": "PPR",
            "product_name": "Raksha PPR",
            "same_day_repeat_acknowledged": True,
        },
    )
    assert linked.status_code == 201, linked.text

    # An unlinked pen review for the same vaccine today leaves them out.
    unlinked = await _preview(
        client, owner, _review("FOUNDATION", product="  raksha ppr ", kind="VACCINE")
    )
    assert unlinked["target_animal_ids"] == []
    assert unlinked["already_recorded_count"] == 3
    # Another type with the same product name is not that event.
    other_type = await _preview(
        client, owner, _review("FOUNDATION", product="Raksha PPR", kind="TREATMENT")
    )
    assert other_type["target_animal_ids"] == does
    assert other_type["already_recorded_count"] == 0
    # An old client's unlinked pen write for the vaccine is refused.
    repeat = await _post(
        client,
        owner,
        _write(does, "FOUNDATION", product="RAKSHA PPR", kind="VACCINE", withdrawal=False),
    )
    assert repeat.status_code == 409, repeat.text
    assert repeat.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL
    assert await _event_counts(farm_id) == dict.fromkeys(does, 1)


async def test_a_backdated_pen_treatment_is_tracked_by_its_own_date(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-backdated@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 260, prefix="BD")
    given = today() - timedelta(days=3)

    first = await _preview(client, owner, _review(on=given))
    assert first["target_animal_ids"] == pen[:250]
    recorded = await _post(client, owner, _write(first["target_animal_ids"], on=given))
    assert recorded.status_code == 201, recorded.text

    rest = await _preview(client, owner, _review(on=given))
    assert rest["target_animal_ids"] == pen[250:]
    assert rest["already_recorded_count"] == 250
    # Today's review is another treatment: nobody is left out.
    today_review = await _preview(client, owner, _review())
    assert today_review["target_animal_ids"] == pen[:250]
    assert today_review["matching_count"] == 260
    assert today_review["already_recorded_count"] == 0

    # Recording set 1 again for its date is refused; the rest completes.
    again = await _post(client, owner, _write(pen[:250], on=given))
    assert again.status_code == 409, again.text
    finished = await _post(client, owner, _write(rest["target_animal_ids"], on=given))
    assert finished.status_code == 201, finished.text
    assert await _event_counts(farm_id) == dict.fromkeys(pen, 1)


async def test_the_cap_boundary_counts_only_the_animals_not_yet_recorded(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-boundary@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 300, prefix="CB")
    opened = await _preview(client, owner, _review())
    assert opened["target_animal_ids"] == pen[:250]
    # The writer accepts any reviewed subset: record 49 of them.
    assert (await _post(client, owner, _write(pen[:49]))).status_code == 201

    # 251 not yet recorded: one set and one more.
    partial = await _preview(client, owner, _review())
    assert partial["target_animal_ids"] == pen[49:299]
    assert partial["has_more"] is True
    assert partial["matching_count"] == 251
    assert partial["already_recorded_count"] == 49
    whole = await client.post(
        "/api/health/events/preview", headers=owner, json=_review(partial=False)
    )
    assert whole.status_code == 409, whole.text
    assert whole.json()["detail"] == CAP_DETAIL

    # One more recorded: exactly 250 left, a whole review fits too.
    assert (await _post(client, owner, _write([pen[49]]))).status_code == 201
    exact = await _preview(client, owner, _review())
    assert exact["target_animal_ids"] == pen[50:]
    assert exact["has_more"] is False
    assert exact["matching_count"] == 250
    assert exact["already_recorded_count"] == 50
    exact_whole = await _preview(client, owner, _review(partial=False))
    assert exact_whole["target_animal_ids"] == pen[50:]
    assert exact_whole["has_more"] is False
    assert exact_whole["matching_count"] is None
    assert exact_whole["already_recorded_count"] == 50


async def test_other_farms_unnamed_events_and_other_types_never_count(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="hfu10-ind-a@farm.in", farm_name="Alpha")
    owner_b = await owner_with_farm(client, email="hfu10-ind-b@farm.in", farm_name="Beta")
    farm_a = int(owner_a["X-Farm-Id"])
    farm_b = int(owner_b["X-Farm-Id"])
    pen_a = await _seed(farm_a, 3, prefix="A")
    pen_b = await _seed(farm_b, 3, prefix="B")

    # Farm B records the product for its own pen; farm A records an unnamed
    # treatment and a vitamin with the same product name.
    assert (await _post(client, owner_b, _write(pen_b))).status_code == 201
    unnamed = await _post(client, owner_a, _write(pen_a, product=None, withdrawal=False))
    assert unnamed.status_code == 201, unnamed.text
    vitamin = await _post(client, owner_a, _write(pen_a, kind="VITAMIN", withdrawal=False))
    assert vitamin.status_code == 201, vitamin.text

    review_a = await _preview(client, owner_a, _review())
    assert review_a["target_animal_ids"] == pen_a
    assert review_a["already_recorded_count"] == 0
    written_a = await _post(client, owner_a, _write(review_a["target_animal_ids"]))
    assert written_a.status_code == 201, written_a.text
    assert (await _post(client, owner_a, _write(pen_a))).status_code == 409

    # Farm B's review is its own: all three left out, none of farm A's.
    review_b = await _preview(client, owner_b, _review())
    assert review_b["target_animal_ids"] == []
    assert review_b["already_recorded_count"] == 3
    # Farm A cannot write farm B's animals at all.
    foreign = await _post(client, owner_a, _write(pen_b, same_day_repeat_acknowledged=True))
    assert foreign.status_code == 409, foreign.text
    assert foreign.json()["detail"] == "Reviewed target snapshot is stale"
    assert await _event_counts(farm_b) == dict.fromkeys(pen_b, 1)
    assert await _event_counts(farm_a) == dict.fromkeys(pen_a, 3)


async def test_telugu_and_unicode_padded_product_names_match_as_the_writer_stores_them(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-telugu@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 4, prefix="TE")
    telugu = "ఆక్సీటెట్రాసైక్లిన్ ఎల్‌ఏ"

    assert (await _post(client, owner, _write(pen[:2], product=telugu))).status_code == 201
    review = await _preview(client, owner, _review(product=f" {telugu}\u00a0"))
    assert review["target_animal_ids"] == pen[2:]
    assert review["already_recorded_count"] == 2
    repeat = await _post(client, owner, _write(pen[:1], product=f"\u00a0{telugu}\t"))
    assert repeat.status_code == 409, repeat.text
    assert repeat.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL

    # An English name recorded with no-break spaces around it is stored
    # trimmed, and a plain review matches it.
    padded = await _post(client, owner, _write(pen[2:], product=f"\u00a0{OXY}\u00a0"))
    assert padded.status_code == 201, padded.text
    plain = await _preview(client, owner, _review())
    # The Telugu-named two are another product.
    assert plain["target_animal_ids"] == pen[:2]
    assert plain["already_recorded_count"] == 2
    async with get_sessionmaker()() as db:
        stored = set(
            (
                await db.execute(
                    select(HealthEvent.product_name).where(HealthEvent.farm_id == farm_id)
                )
            ).scalars()
        )
    assert stored == {telugu, OXY}


async def test_a_refused_repeat_books_no_expense_and_writes_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-cost@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 3, prefix="CO")
    before = await _transaction_count(farm_id)
    first = await _post(client, owner, _write(pen, cost=300))
    assert first.status_code == 201, first.text
    booked = await _transaction_count(farm_id)
    assert booked > before

    repeat = await _post(client, owner, _write(pen, cost=300, notes="second tablet"))
    assert repeat.status_code == 409, repeat.text
    assert repeat.json()["detail"] == health_api.SAME_DAY_REPEAT_DETAIL
    assert await _transaction_count(farm_id) == booked
    assert await _event_counts(farm_id) == dict.fromkeys(pen, 1)

    # A real second dose, acknowledged, books its own expense.
    acknowledged = await _post(
        client, owner, _write(pen, cost=300, same_day_repeat_acknowledged=True)
    )
    assert acknowledged.status_code == 201, acknowledged.text
    assert await _transaction_count(farm_id) > booked
    assert await _event_counts(farm_id) == dict.fromkeys(pen, 2)


async def test_a_role_without_health_manage_can_neither_review_nor_record_pen_sets(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-perm@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 3, prefix="PM")
    buyer = await worker_with_role(client, owner, "BUYER", "hfu10-ind-buyer@farm.in")
    preview = await client.post("/api/health/events/preview", headers=buyer, json=_review())
    assert preview.status_code == 403, preview.text
    write = await _post(client, buyer, _write(pen, same_day_repeat_acknowledged=True))
    assert write.status_code == 403, write.text
    assert await _event_counts(farm_id) == {}


async def test_the_acknowledgement_is_harmless_where_no_check_applies(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="hfu10-ind-ack@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 3, prefix="AK")

    # Animal scope, an unnamed pen write and a batch write accept it.
    single = await _post(
        client,
        owner,
        {
            "scope": "animal",
            "animal_id": pen[0],
            "type": "TREATMENT",
            "product_name": OXY,
            "same_day_repeat_acknowledged": True,
            # medicine-fu-01 (pa-22): the antibiotic's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        },
    )
    assert single.status_code == 201, single.text
    unnamed = await _post(
        client,
        owner,
        _write(pen, product=None, withdrawal=False, same_day_repeat_acknowledged=True),
    )
    assert unnamed.status_code == 201, unnamed.text
    batch = await make_batch(client, owner, count=2)
    detail = await get_batch(client, owner, batch["id"])
    ids = sorted(int(row["id"]) for row in detail["animals"])
    for _ in (1, 2):
        batch_write = await _post(
            client,
            owner,
            {
                "scope": "batch",
                "purchase_batch_id": batch["id"],
                "type": "TREATMENT",
                "product_name": OXY,
                "expected_animal_ids": ids,
                "same_day_repeat_acknowledged": True,
                # medicine-fu-01 (pa-22): the antibiotic's prescription.
                "vet_name": "Dr Rao",
                "prescription_ref": "Rx 1",
            },
        )
        assert batch_write.status_code == 201, batch_write.text

    # The single entry for pen[0] makes an unacknowledged pen write a repeat.
    pen_write = await _post(client, owner, _write(pen))
    assert pen_write.status_code == 409, pen_write.text
    # A whole "second dose" review with nothing recorded before lists the pen
    # and reports nothing left out.
    repeat_review = await _preview(
        client,
        owner,
        {
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "repeat_check": _check(),
            "include_same_day_repeats": True,
        },
    )
    assert repeat_review["target_animal_ids"] == pen
    assert repeat_review["already_recorded_count"] == 0
    assert repeat_review["has_more"] is False
