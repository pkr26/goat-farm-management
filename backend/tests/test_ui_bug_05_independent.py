"""ui-bug-05, independent tester (round 1): purchase batches take the goats'
real ear tags, or number them B{batch}-01 …, while the B<n>-<n> shape stays
reserved from every typed tag.

These cases aim at what the implementer's own file leaves out: the database
trigger that holds a stillborn kid's tag against animals, departed goats that
still own their tag, look-alike legacy rows, a skip that crosses a digit
boundary, idempotent replays, permissions, the 409 race backstop on both tag
namespaces, concurrent batches fighting over one ear tag, kidding by the vet,
and that a batch with ear tags creates exactly what a numbered batch creates.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import func, select, update

from app.db import get_sessionmaker
from app.main import create_app
from app.models import Animal, KiddingRecord, KidEntry, PurchaseBatch, Task, WeightRecord
from app.utils import today

from .conftest import owner_with_farm, provisioned_worker_login
from .test_kidding_husbandry import confirmed_pregnancy, post_kidding
from .test_tasks_extended import WORKER_PW, add_worker, make_custom_role, worker_headers
from .type_helpers import json_int

TAG_RESERVED_DETAIL = "Tags like B12-01 are reserved for purchase batches"


async def new_batch(
    client: httpx.AsyncClient, headers: dict[str, str], **body: object
) -> httpx.Response:
    payload: dict[str, object] = {
        "date": today().isoformat(),
        "count": 1,
        "create_animals": True,
    } | body
    return await client.post("/api/purchases/new", json=payload, headers=headers)


async def tags_of_batch(batch_id: int) -> list[str]:
    """The batch's tags in creation order (the i-th goat is the i-th row)."""
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.tag_number)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def batch_rows(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        count = (
            await db.execute(
                select(func.count(PurchaseBatch.id)).where(PurchaseBatch.farm_id == farm_id)
            )
        ).scalar_one()
        return int(count)


async def animals_tagged(farm_id: int, tag: str) -> int:
    async with get_sessionmaker()() as db:
        count = (
            await db.execute(
                select(func.count(Animal.id)).where(
                    Animal.farm_id == farm_id, Animal.tag_number == tag
                )
            )
        ).scalar_one()
        return int(count)


async def legacy_row(farm_id: int, tag: str, *, status: str = "ACTIVE", sex: str = "F") -> None:
    """A row written before the reservation existed (old import or batch)."""
    async with get_sessionmaker()() as db:
        db.add(
            Animal(
                farm_id=farm_id,
                tag_number=tag,
                breed="Osmanabadi",
                sex=sex,
                source="PURCHASED",
                current_bucket="FOUNDATION",
                status=status,
                status_date=None if status == "ACTIVE" else today(),
            )
        )
        await db.commit()


async def next_batch_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    """Burn one animal-less batch and return the id the next one will take."""
    first = await new_batch(client, headers, create_animals=False)
    assert first.status_code == 201, first.text
    return json_int(first.json()["id"]) + 1


async def stillborn_kid_tag(
    client: httpx.AsyncClient, headers: dict[str, str], *, doe_tag: str, tag: str
) -> None:
    """Record a stillborn kid that keeps ``tag`` (it has no animal row)."""
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag=doe_tag, bred_days_ago=150)
    recorded = await post_kidding(
        client,
        headers,
        br["id"],
        today().isoformat(),
        kids=[{"sex": "F", "tag": tag, "status": "STILLBORN"}],
    )
    assert recorded.status_code == 201, recorded.text


# ---------------------------------------------------------------------------
# Generated numbers: end to end, per batch, and around legacy rows
# ---------------------------------------------------------------------------


async def test_each_batch_numbers_its_own_goats_from_01(client: httpx.AsyncClient) -> None:
    """Two numbered batches in a row: each starts at 01 under its own id, and
    each goat's own page carries the short tag the worker reads in the shed."""
    headers = await owner_with_farm(client)
    first = await new_batch(client, headers, count=20)
    second = await new_batch(client, headers, count=2, sex="M")
    assert first.status_code == second.status_code == 201, (first.text, second.text)
    first_id = json_int(first.json()["id"])
    second_id = json_int(second.json()["id"])
    assert second_id > first_id

    first_tags = await tags_of_batch(first_id)
    assert first_tags == [f"B{first_id}-{n:02d}" for n in range(1, 21)]
    assert all(len(tag) <= len(f"B{first_id}-20") for tag in first_tags)
    assert await tags_of_batch(second_id) == [f"B{second_id}-01", f"B{second_id}-02"]

    detail = await client.get(f"/api/purchases/{first_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    fourth = next(
        animal for animal in detail.json()["animals"] if animal["tag_number"] == f"B{first_id}-04"
    )
    page = await client.get(f"/api/animals/{fourth['id']}", headers=headers)
    assert page.status_code == 200, page.text
    assert page.json()["animal"]["tag_number"] == f"B{first_id}-04"
    assert page.json()["animal"]["current_bucket"] == "QUARANTINE"


async def test_a_legacy_stillborn_kid_tag_is_skipped_not_a_409(
    client: httpx.AsyncClient,
) -> None:
    """A stillborn kid keeps its tag with no animal row, and the database
    trigger refuses any animal that takes it. A legacy stillborn tag in the
    next batch's B{id}-01 shape must shift the numbers, not fail the batch."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await stillborn_kid_tag(client, headers, doe_tag="LSB", tag="LSB-STILL")
    next_id = await next_batch_id(client, headers)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(KidEntry)
            .where(KidEntry.farm_id == farm_id, KidEntry.tag == "LSB-STILL")
            .values(tag=f"B{next_id}-01")
        )
        await db.commit()

    created = await new_batch(client, headers, count=2)
    assert created.status_code == 201, created.text
    assert json_int(created.json()["id"]) == next_id
    assert await tags_of_batch(next_id) == [f"B{next_id}-02", f"B{next_id}-03"]


async def test_a_departed_goat_still_holds_its_number(client: httpx.AsyncClient) -> None:
    """A sold or dead goat keeps its tag in the farm's namespace (the unique
    index covers every status), so generation skips it too."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    next_id = await next_batch_id(client, headers)
    await legacy_row(farm_id, f"B{next_id}-01", status="SOLD")
    await legacy_row(farm_id, f"B{next_id}-02", status="DEAD")

    created = await new_batch(client, headers, count=2)
    assert created.status_code == 201, created.text
    assert await tags_of_batch(next_id) == [f"B{next_id}-03", f"B{next_id}-04"]


async def test_look_alike_legacy_rows_do_not_shift_the_numbers(
    client: httpx.AsyncClient,
) -> None:
    """Only a row that is exactly B{this id}-<number> holds a number. A kid
    of a numbered goat, another batch id that starts with the same digits, a
    lettered suffix and a prefixed tag are different tags; the batch's legacy
    hex goats stay as they were."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    next_id = await next_batch_id(client, headers)
    look_alikes = [
        f"B{next_id}-01-K1",
        f"B{next_id}5-01",
        f"B{next_id}-01A",
        f"XB{next_id}-02",
        f"B{next_id}-3f9a1c2b7d4e-0001",
    ]
    for tag in look_alikes:
        await legacy_row(farm_id, tag)

    created = await new_batch(client, headers, count=3)
    assert created.status_code == 201, created.text
    assert await tags_of_batch(next_id) == [
        f"B{next_id}-01",
        f"B{next_id}-02",
        f"B{next_id}-03",
    ]
    for tag in look_alikes:
        assert await animals_tagged(farm_id, tag) == 1  # never rewritten


async def test_odd_legacy_paddings_and_cases_all_hold_their_number(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    next_id = await next_batch_id(client, headers)
    for tag in (f"B{next_id}-1", f"b{next_id}-0002", f"B{next_id}-00004"):
        await legacy_row(farm_id, tag)

    created = await new_batch(client, headers, count=3)
    assert created.status_code == 201, created.text
    assert await tags_of_batch(next_id) == [
        f"B{next_id}-03",
        f"B{next_id}-05",
        f"B{next_id}-06",
    ]


async def test_a_skip_past_the_count_keeps_one_width_per_batch(
    client: httpx.AsyncClient,
) -> None:
    """Nine goats with number 4 held reach number 10: still two digits. With
    99 goats and one number held the batch reaches 100, and every tag of the
    batch takes three digits, so the batch's tags sort in number order."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])

    nine_id = await next_batch_id(client, headers)
    await legacy_row(farm_id, f"B{nine_id}-04")
    nine = await new_batch(client, headers, count=9)
    assert nine.status_code == 201, nine.text
    assert json_int(nine.json()["id"]) == nine_id
    assert await tags_of_batch(nine_id) == [
        f"B{nine_id}-{n:02d}" for n in (1, 2, 3, 5, 6, 7, 8, 9, 10)
    ]

    big_id = await next_batch_id(client, headers)
    await legacy_row(farm_id, f"B{big_id}-50")
    big = await new_batch(client, headers, count=99)
    assert big.status_code == 201, big.text
    assert json_int(big.json()["id"]) == big_id
    tags = await tags_of_batch(big_id)
    assert len(tags) == 99
    assert tags[0] == f"B{big_id}-001"
    assert tags[-1] == f"B{big_id}-100"
    assert f"B{big_id}-050" not in tags
    assert len({len(tag) for tag in tags}) == 1
    assert tags == sorted(tags)


# ---------------------------------------------------------------------------
# Ear tags: a batch with them creates exactly what a numbered batch creates
# ---------------------------------------------------------------------------


async def test_ear_tags_change_only_the_tags(client: httpx.AsyncClient) -> None:
    """Same purchase twice, once numbered and once with ear tags: the same
    head count, sex, pen, price split, arrival weights and quarantine
    duties. Only the tag differs."""
    headers = await owner_with_farm(client)
    common: dict[str, object] = {
        "count": 3,
        "sex": "M",
        "total_price": 10000.0,
        "individual_weights_kg": [18.0, 19.5, 21.0],
        "avg_age_months": 6,
        "supplier": "Bodhan shandy",
    }
    numbered = await new_batch(client, headers, **common)
    tagged = await new_batch(client, headers, **common, ear_tags=["NZB 7", "NZB 8", "NZB 9"])
    assert numbered.status_code == tagged.status_code == 201, (numbered.text, tagged.text)
    numbered_out = numbered.json()
    tagged_out = tagged.json()
    assert tagged_out["animals_created"] == numbered_out["animals_created"] == 3
    assert tagged_out["open_tasks"] == numbered_out["open_tasks"] > 0

    async def shape(batch_id: int) -> list[tuple[object, ...]]:
        async with get_sessionmaker()() as db:
            rows = (
                await db.execute(
                    select(
                        Animal.sex,
                        Animal.current_bucket,
                        Animal.status,
                        Animal.source,
                        Animal.purchase_price,
                        Animal.purchase_date,
                        Animal.estimated_dob,
                        WeightRecord.weight_kg,
                    )
                    .join(WeightRecord, WeightRecord.animal_id == Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).all()
            return [tuple(row) for row in rows]

    async def duties(batch_id: int) -> list[tuple[object, ...]]:
        async with get_sessionmaker()() as db:
            rows = (
                await db.execute(
                    select(Task.category, Task.due_date, Task.status)
                    .where(Task.purchase_batch_id == batch_id)
                    .order_by(Task.due_date, Task.category)
                )
            ).all()
            return [tuple(row) for row in rows]

    numbered_id = json_int(numbered_out["id"])
    tagged_id = json_int(tagged_out["id"])
    assert await shape(tagged_id) == await shape(numbered_id)
    prices = [row[4] for row in await shape(tagged_id)]
    assert sum(Decimal(str(price)) for price in prices) == Decimal("10000.00")
    assert await duties(tagged_id) == await duties(numbered_id)
    assert await tags_of_batch(tagged_id) == ["NZB 7", "NZB 8", "NZB 9"]


async def test_an_ear_tag_held_by_a_generated_g_tag_is_422(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    auto = await client.post(
        "/api/animals",
        json={
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "Goats already on the farm",
        },
        headers=headers,
    )
    assert auto.status_code == 201, auto.text
    g_tag = auto.json()["tag_number"]
    assert g_tag.startswith("G-")

    refused = await new_batch(client, headers, count=2, ear_tags=["OSM-1", g_tag.lower()])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == f"Ear tag '{g_tag.lower()}' already exists on this farm"


async def test_an_ear_tag_held_by_a_sold_goat_is_422_and_writes_nothing(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await legacy_row(farm_id, "SOLD-11", status="SOLD")
    refused = await new_batch(client, headers, count=1, ear_tags=["SOLD-11"])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Ear tag 'SOLD-11' already exists on this farm"
    assert await batch_rows(farm_id) == 0
    assert await animals_tagged(farm_id, "SOLD-11") == 1


async def test_an_empty_ear_tag_list_is_a_count_mismatch_not_numbering(
    client: httpx.AsyncClient,
) -> None:
    """Omitted (or null) means 'number them'; an empty list is a list of the
    wrong length."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    refused = await new_batch(client, headers, count=2, ear_tags=[])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Enter exactly 2 ear tags, one per goat — 0 given"
    assert await batch_rows(farm_id) == 0

    numbered = await new_batch(client, headers, count=2, ear_tags=None)
    assert numbered.status_code == 201, numbered.text
    batch_id = json_int(numbered.json()["id"])
    assert await tags_of_batch(batch_id) == [f"B{batch_id}-01", f"B{batch_id}-02"]


@pytest.mark.parametrize(
    "bad_tag",
    [
        "OSM\t5",  # tab: identifiers refuse line-oriented breaks
        "OSM\n5",
        "OSM‮5",  # right-to-left override: visual spoofing
        "T" * 51,
    ],
)
async def test_an_ear_tag_post_api_animals_would_refuse_is_422(
    client: httpx.AsyncClient, bad_tag: str
) -> None:
    """The ear tags are checked like POST /api/animals checks a tag."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    as_animal = await client.post(
        "/api/animals",
        json={
            "tag_number": bad_tag,
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "Goats already on the farm",
        },
        headers=headers,
    )
    assert as_animal.status_code == 422, as_animal.text

    refused = await new_batch(client, headers, count=2, ear_tags=["OSM-4", bad_tag])
    assert refused.status_code == 422, refused.text
    assert await batch_rows(farm_id) == 0


async def test_a_fifty_character_ear_tag_is_kept_verbatim(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    tag = "Pashu Aadhaar " + "7" * 36
    assert len(tag) == 50
    created = await new_batch(client, headers, count=1, ear_tags=[tag])
    assert created.status_code == 201, created.text
    assert await tags_of_batch(json_int(created.json()["id"])) == [tag]


# ---------------------------------------------------------------------------
# Idempotency, permissions and the 409 backstop
# ---------------------------------------------------------------------------


async def test_a_replayed_ear_tag_batch_is_one_batch(client: httpx.AsyncClient) -> None:
    """A phone that resends the same request (same Idempotency-Key) gets the
    same batch back, not a 422 'already on this farm' or a second batch."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    keyed = headers | {"Idempotency-Key": "ui-bug-05-replay"}
    body: dict[str, object] = {"count": 2, "ear_tags": ["RPL-1", "RPL-2"]}
    first = await new_batch(client, keyed, **body)
    again = await new_batch(client, keyed, **body)
    assert first.status_code == 201, first.text
    assert again.status_code == 201, again.text
    assert again.json()["id"] == first.json()["id"]
    assert await batch_rows(farm_id) == 1
    assert await tags_of_batch(json_int(first.json()["id"])) == ["RPL-1", "RPL-2"]

    changed = await new_batch(client, keyed, count=2, ear_tags=["RPL-3", "RPL-4"])
    assert changed.status_code != 201, changed.text
    assert await batch_rows(farm_id) == 1


async def test_a_purchases_only_role_cannot_write_ear_tags(client: httpx.AsyncClient) -> None:
    """Ear tags write animal rows, so they need animals.create like any stub."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    role_id = await make_custom_role(
        client, owner, "Buyer only", ["purchases.view", "purchases.manage"]
    )
    await add_worker(client, owner, role_id, "buyer-ui05@example.com")
    buyer, _buyer_id = await provisioned_worker_login(client, "buyer-ui05@example.com", WORKER_PW)
    buyer = buyer | {"X-Farm-Id": owner["X-Farm-Id"]}

    denied = await new_batch(client, buyer, count=1, ear_tags=["BUY-1"])
    assert denied.status_code == 403, denied.text
    assert await batch_rows(farm_id) == 0


async def test_a_manager_is_refused_the_reserved_shape_too(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    manager, _manager_id = await worker_headers(client, owner, "MANAGER", "mgr-ui05@example.com")
    for tag in ("B3-01", " b3-1 ", " B3-001 "):
        refused = await client.post(
            "/api/animals",
            json={
                "tag_number": tag,
                "sex": "F",
                "source": "PURCHASED",
                "current_bucket": "QUARANTINE",
            },
            headers=manager,
        )
        assert refused.status_code == 422, (tag, refused.text)
        assert refused.json()["detail"] == TAG_RESERVED_DETAIL
    refused = await new_batch(client, manager, count=1, ear_tags=[" B3-01 "])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == TAG_RESERVED_DETAIL
    assert await batch_rows(int(owner["X-Farm-Id"])) == 0


async def test_an_ear_tag_won_by_a_concurrent_animal_is_a_clean_409(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-check cannot see a write that lands after it; the unique index
    then refuses the insert, and the batch rolls back as a retryable 409."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await legacy_row(farm_id, "RACE-1")

    async def blind(*_args: object) -> None:
        return None

    monkeypatch.setattr("app.services.purchases._ear_tag_already_on_farm", blind)
    lost = await new_batch(client, headers, count=2, ear_tags=["RACE-0", "RACE-1"])
    assert lost.status_code == 409, lost.text
    assert lost.json()["detail"] == (
        "One of these ear tags was just used on this farm — please retry."
    )
    assert await batch_rows(farm_id) == 0
    assert await animals_tagged(farm_id, "RACE-0") == 0


async def test_an_ear_tag_won_by_a_concurrent_stillborn_kid_is_a_clean_409(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same race against the stillborn-kid namespace trigger
    (uq_stillborn_tag_farm_namespace): a 409, never an opaque 500."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await stillborn_kid_tag(client, headers, doe_tag="RSB", tag="RACE-SB")

    async def blind(*_args: object) -> None:
        return None

    monkeypatch.setattr("app.services.purchases._ear_tag_already_on_farm", blind)
    lost = await new_batch(client, headers, count=1, ear_tags=["RACE-SB"])
    assert lost.status_code == 409, lost.text
    assert "ear tags" in lost.json()["detail"]
    assert await batch_rows(farm_id) == 0


async def test_two_batches_racing_for_one_ear_tag_never_both_win(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    app = create_app()
    payload = {
        "date": today().isoformat(),
        "count": 2,
        "create_animals": True,
    }
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as one,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as two,
    ):
        first, second = await asyncio.gather(
            one.post(
                "/api/purchases/new",
                json=payload | {"ear_tags": ["DUP-500", "ONE-2"]},
                headers=owner | {"Idempotency-Key": "ui05-race-a"},
            ),
            two.post(
                "/api/purchases/new",
                json=payload | {"ear_tags": ["TWO-2", "DUP-500"]},
                headers=owner | {"Idempotency-Key": "ui05-race-b"},
            ),
        )
    statuses = sorted([first.status_code, second.status_code])
    assert statuses[0] == 201, (first.text, second.text)
    assert statuses[1] in {409, 422}, (first.text, second.text)
    assert await animals_tagged(farm_id, "DUP-500") == 1
    assert await batch_rows(farm_id) == 1


# ---------------------------------------------------------------------------
# Kidding: the vet types kid tags, and the shape is refused there too
# ---------------------------------------------------------------------------


async def test_the_vet_cannot_give_a_kid_a_batch_shaped_tag(client: httpx.AsyncClient) -> None:
    """The vet records kiddings (no animals.create). A stillborn kid's tag in
    the reserved shape is refused like a live kid's, and a litter with one
    such tag writes nothing: the doe stays pregnant for the corrected entry."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    vet, _vet_id = await worker_headers(client, owner, "VET", "vet-ui05@example.com")
    _doe, _buck, br = await confirmed_pregnancy(client, owner, tag="VK5", bred_days_ago=150)

    for kids in (
        [{"sex": "F", "tag": "b7-02", "status": "STILLBORN"}],
        [{"sex": "F", "tag": "VK5-K1"}, {"sex": "M", "tag": " B7-3 "}],
    ):
        refused = await post_kidding(client, vet, br["id"], today().isoformat(), kids=kids)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == TAG_RESERVED_DETAIL

    async with get_sessionmaker()() as db:
        assert (
            await db.execute(
                select(func.count(KiddingRecord.id)).where(KiddingRecord.farm_id == farm_id)
            )
        ).scalar_one() == 0
        assert (
            await db.execute(select(func.count(KidEntry.id)).where(KidEntry.farm_id == farm_id))
        ).scalar_one() == 0

    recorded = await post_kidding(
        client,
        vet,
        br["id"],
        today().isoformat(),
        kids=[{"sex": "F", "tag": "VK5-K1"}, {"sex": "M"}],
    )
    assert recorded.status_code == 201, recorded.text


async def test_a_full_thousand_goat_batch_takes_its_ear_tags(client: httpx.AsyncClient) -> None:
    """At the batch cap, a tag already on the farm at the very last line is
    still found (and named), and the corrected list is stored in order."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await legacy_row(farm_id, "NZB-1000")
    tags = [f"NZB-{n:04d}" for n in range(1, 1001)]
    tags[-1] = "nzb-1000"
    refused = await new_batch(client, headers, count=1000, ear_tags=tags)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Ear tag 'nzb-1000' already exists on this farm"
    assert await batch_rows(farm_id) == 0

    tags[-1] = "NZB-1001"
    created = await new_batch(client, headers, count=1000, ear_tags=tags)
    assert created.status_code == 201, created.text
    assert created.json()["animals_created"] == 1000
    assert await tags_of_batch(json_int(created.json()["id"])) == tags


# ---------------------------------------------------------------------------
# Round 2: a numbered goat's own kids, another farm's stillborn tags, and a
# replayed numbered batch
# ---------------------------------------------------------------------------


async def test_a_batch_numbered_doe_kids_under_tags_built_on_hers(
    client: httpx.AsyncClient,
) -> None:
    """A bought doe keeps her B{id}-NN tag after quarantine and is bred like
    any doe. Her kids' tags are built on hers (B{id}-07-K1, typed or left to
    the app), which is not the reserved B<n>-<n> shape: the reservation must
    never block a bought doe's kidding."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    source = await new_batch(client, headers, create_animals=False)
    assert source.status_code == 201, source.text
    batch_id = json_int(source.json()["id"])
    doe, _buck, br = await confirmed_pregnancy(client, headers, tag="NUMDOE", bred_days_ago=150)
    doe_tag = f"B{batch_id}-07"
    async with get_sessionmaker()() as db:
        # Stands in for batch goat number 07, released to Foundation and bred.
        await db.execute(
            update(Animal)
            .where(Animal.id == json_int(doe["id"]))
            .values(tag_number=doe_tag, purchase_batch_id=batch_id)
        )
        await db.commit()

    refused = await post_kidding(
        client,
        headers,
        br["id"],
        today().isoformat(),
        kids=[{"sex": "F", "tag": f"B{batch_id}-08"}],
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == TAG_RESERVED_DETAIL

    recorded = await post_kidding(
        client,
        headers,
        br["id"],
        today().isoformat(),
        kids=[{"sex": "F"}, {"sex": "M", "tag": f" {doe_tag}-K2 "}],
    )
    assert recorded.status_code == 201, recorded.text
    async with get_sessionmaker()() as db:
        kid_tags = set(
            (
                await db.execute(
                    select(Animal.tag_number).where(
                        Animal.farm_id == farm_id, Animal.dam_id == json_int(doe["id"])
                    )
                )
            ).scalars()
        )
    assert kid_tags == {f"{doe_tag}-K1", f"{doe_tag}-K2"}


async def test_another_farms_stillborn_tags_neither_block_nor_shift(
    client: httpx.AsyncClient,
) -> None:
    """The stillborn-kid tag namespace is per farm, like the animals' one:
    another farm's stillborn kid tagged like this farm's next batch number,
    or like an ear tag this farm buys in, changes nothing here."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    other = await owner_with_farm(client, email="sb-other@farm.in", farm_name="Other Farm")
    other_farm_id = int(other["X-Farm-Id"])
    await stillborn_kid_tag(client, other, doe_tag="OSB1", tag="SB-EAR-1")
    await stillborn_kid_tag(client, other, doe_tag="OSB2", tag="SB-RENAME")
    next_id = await next_batch_id(client, headers)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(KidEntry)
            .where(KidEntry.farm_id == other_farm_id, KidEntry.tag == "SB-RENAME")
            .values(tag=f"B{next_id}-01")
        )
        await db.commit()

    numbered = await new_batch(client, headers, count=2)
    assert numbered.status_code == 201, numbered.text
    assert json_int(numbered.json()["id"]) == next_id
    assert await tags_of_batch(next_id) == [f"B{next_id}-01", f"B{next_id}-02"]

    tagged = await new_batch(client, headers, count=1, ear_tags=["sb-ear-1"])
    assert tagged.status_code == 201, tagged.text
    assert await tags_of_batch(json_int(tagged.json()["id"])) == ["sb-ear-1"]
    assert await animals_tagged(farm_id, "sb-ear-1") == 1


async def test_a_replayed_numbered_batch_keeps_its_numbers(client: httpx.AsyncClient) -> None:
    """A phone resending a numbered batch (same Idempotency-Key) gets the
    first answer back: no second batch, and no goat renumbered or added."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    keyed = headers | {"Idempotency-Key": "ui-bug-05-r2-numbered-replay"}
    first = await new_batch(client, keyed, count=3, individual_weights_kg=[20.0, 21.0, 22.0])
    again = await new_batch(client, keyed, count=3, individual_weights_kg=[20.0, 21.0, 22.0])
    assert first.status_code == again.status_code == 201, (first.text, again.text)
    assert again.json() == first.json()
    batch_id = json_int(first.json()["id"])
    assert await batch_rows(farm_id) == 1
    assert await tags_of_batch(batch_id) == [f"B{batch_id}-0{n}" for n in (1, 2, 3)]
    async with get_sessionmaker()() as db:
        weights = (
            await db.execute(
                select(func.count(WeightRecord.id))
                .join(Animal, Animal.id == WeightRecord.animal_id)
                .where(Animal.purchase_batch_id == batch_id)
            )
        ).scalar_one()
    assert weights == 3
