"""ui-bug-05: purchase batches take the goats' real ear tags, or number them
B12-01, B12-02 …, without losing the pre-claim protection.

Before this fix every batch goat was tagged ``B{batch}-{12 random hex}-{NNNN}``
(20 characters). Those tags are the goat's identity in pickers, duty titles
and the health log, so a worker or vet had to match '…dc391be343a9-0004' to a
goat in the shed, inviting treatments (and their withdrawal periods) on the
wrong goat. The hex nonce only existed so a lower-privilege animal creator
could not pre-claim ``B{next batch}-001``; the namespace is now reserved
instead: no manual tag entry may take the ``B<number>-<number>`` shape.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, PurchaseBatch, WeightRecord
from app.utils import today

from .conftest import owner_with_farm
from .test_kidding_husbandry import confirmed_pregnancy, post_kidding

# The refusal's wording is pinned: the frontend maps it to the worker's language
# (lib/server-error-phrases.ts).
TAG_RESERVED_DETAIL = "Tags like B12-01 are reserved for purchase batches"


def iso(value: date) -> str:
    return value.isoformat()


async def create_batch(
    client: httpx.AsyncClient, headers: dict[str, str], **body: object
) -> httpx.Response:
    payload: dict[str, object] = {
        "date": iso(today()),
        "count": 1,
        "create_animals": True,
    } | body
    return await client.post("/api/purchases/new", json=payload, headers=headers)


async def batch_tags_in_entry_order(batch_id: int) -> list[str]:
    """The batch's tags in the order its animals were created (one per head)."""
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


async def batch_count(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    listing = await client.get("/api/purchases", headers=headers)
    assert listing.status_code == 200, listing.text
    total = listing.json()["total"]
    assert isinstance(total, int)
    return total


async def legacy_animal(farm_id: int, tag: str) -> None:
    """A row written before the reservation (an old import or batch)."""
    async with get_sessionmaker()() as db:
        db.add(
            Animal(
                farm_id=farm_id,
                tag_number=tag,
                breed="Osmanabadi",
                sex="F",
                source="PURCHASED",
                current_bucket="FOUNDATION",
                status="ACTIVE",
            )
        )
        await db.commit()


async def historical_import(
    client: httpx.AsyncClient, headers: dict[str, str], tag: str
) -> httpx.Response:
    return await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "historical_import_reason": "Goats already on the farm",
        },
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Blank ear tags: short sequential numbers
# ---------------------------------------------------------------------------


async def test_a_twenty_goat_batch_is_numbered_b_id_01_to_20(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    created = await create_batch(client, headers, count=20)
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]

    assert await batch_tags_in_entry_order(batch_id) == [
        f"B{batch_id}-{number:02d}" for number in range(1, 21)
    ]
    # The batch screen lists them in the same order (it sorts by tag).
    detail = await client.get(f"/api/purchases/{batch_id}", headers=headers)
    assert [animal["tag_number"] for animal in detail.json()["animals"]] == [
        f"B{batch_id}-{number:02d}" for number in range(1, 21)
    ]


@pytest.mark.parametrize(
    ("count", "first", "last"), [(1, "01", "01"), (9, "01", "09"), (100, "001", "100")]
)
async def test_the_number_is_padded_to_the_digits_of_the_count_and_at_least_two(
    client: httpx.AsyncClient, count: int, first: str, last: str
) -> None:
    headers = await owner_with_farm(client)
    created = await create_batch(client, headers, count=count)
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]
    tags = await batch_tags_in_entry_order(batch_id)
    assert len(tags) == count
    assert tags[0] == f"B{batch_id}-{first}"
    assert tags[-1] == f"B{batch_id}-{last}"
    assert tags == sorted(tags)  # one width per batch, so the tag order is the number order


async def test_generation_skips_numbers_a_legacy_row_already_holds(
    client: httpx.AsyncClient,
) -> None:
    """A row written before the reservation may already hold B{id}-01 (any
    case, any zero padding). The batch skips those numbers rather than
    failing or giving two goats the same-looking tag."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    first = await create_batch(client, headers, count=1, create_animals=False)
    assert first.status_code == 201, first.text
    next_id = first.json()["id"] + 1
    await legacy_animal(farm_id, f"B{next_id}-01")
    await legacy_animal(farm_id, f"b{next_id}-003")
    # A legacy hex tag of the same batch number is no number of this scheme.
    await legacy_animal(farm_id, f"B{next_id}-deadbeefcafe-0002")

    created = await create_batch(client, headers, count=3)
    assert created.status_code == 201, created.text
    assert created.json()["id"] == next_id
    assert await batch_tags_in_entry_order(next_id) == [
        f"B{next_id}-02",
        f"B{next_id}-04",
        f"B{next_id}-05",
    ]


async def test_a_legacy_row_of_another_farm_does_not_shift_the_numbers(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other Farm")
    first = await create_batch(client, headers, count=1, create_animals=False)
    next_id = first.json()["id"] + 1
    await legacy_animal(int(other["X-Farm-Id"]), f"B{next_id}-01")

    created = await create_batch(client, headers, count=2)
    assert created.status_code == 201, created.text
    assert created.json()["id"] == next_id
    assert await batch_tags_in_entry_order(next_id) == [f"B{next_id}-01", f"B{next_id}-02"]


# ---------------------------------------------------------------------------
# Ear tags given: used verbatim (trimmed), one per goat, paired with weights
# ---------------------------------------------------------------------------


async def test_ear_tags_are_used_verbatim_and_pair_with_the_weights_in_order(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    created = await create_batch(
        client,
        headers,
        count=3,
        ear_tags=["  OSM-101 ", "OSM-102", "Pashu 4412"],
        individual_weights_kg=[21.0, 22.5, 23.0],
    )
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]
    assert created.json()["animals_created"] == 3

    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Animal.tag_number, WeightRecord.weight_kg)
                .join(WeightRecord, WeightRecord.animal_id == Animal.id)
                .where(Animal.purchase_batch_id == batch_id)
                .order_by(Animal.id)
            )
        ).all()
    assert [(tag, float(weight)) for tag, weight in rows] == [
        ("OSM-101", 21.0),
        ("OSM-102", 22.5),
        ("Pashu 4412", 23.0),
    ]


async def test_an_ear_tag_count_that_does_not_match_the_goats_is_422(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    for tags in (["OSM-1", "OSM-2"], ["OSM-1", "OSM-2", "OSM-3", "OSM-4"]):
        refused = await create_batch(client, headers, count=3, ear_tags=tags)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == (
            f"Enter exactly 3 ear tags, one per goat — {len(tags)} given"
        )
    assert await batch_count(client, headers) == 0


async def test_an_ear_tag_entered_twice_is_422_naming_it(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    refused = await create_batch(client, headers, count=3, ear_tags=["OSM-7", "OSM-8", " osm-7"])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Ear tag 'osm-7' is entered twice"
    assert await batch_count(client, headers) == 0


async def test_an_ear_tag_already_on_the_farm_is_422_naming_it(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    existing = await historical_import(client, headers, "TG-55")
    assert existing.status_code == 201, existing.text

    for clash in ("TG-55", "tg-55"):
        refused = await create_batch(client, headers, count=2, ear_tags=["TG-54", clash])
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == f"Ear tag '{clash}' already exists on this farm"
    assert await batch_count(client, headers) == 0

    # The same tag on another farm is no clash.
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other Farm")
    created = await create_batch(client, other, count=1, ear_tags=["TG-55"])
    assert created.status_code == 201, created.text


async def test_a_blank_ear_tag_is_422(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    refused = await create_batch(client, headers, count=2, ear_tags=["OSM-1", "   "])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Ear tag 2 is blank — enter one tag per goat"
    assert await batch_count(client, headers) == 0


async def test_a_reserved_ear_tag_is_422(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    refused = await create_batch(client, headers, count=2, ear_tags=["OSM-1", "b4-07"])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == TAG_RESERVED_DETAIL
    assert await batch_count(client, headers) == 0


async def test_ear_tags_need_the_goats_created(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    refused = await create_batch(client, headers, count=1, create_animals=False, ear_tags=["OSM-1"])
    assert refused.status_code == 422, refused.text
    assert "ear_tags requires create_animals to be true" in refused.text
    assert await batch_count(client, headers) == 0


# ---------------------------------------------------------------------------
# The reservation: no manual tag entry takes the B<number>-<number> shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "reserved"),
    [
        ("B12-01", True),
        ("b12-01", True),
        ("B99-0001", True),
        (" B7-3 ", True),
        ("B1-deadbeefcafe-0001", False),
        ("B12-01A", False),
        ("B-12-01", False),
        ("B12", False),
        ("OSM-12", False),
        ("G-7KP2D", False),
        ("B12-01-K1", False),
    ],
)
def test_the_reserved_shape(tag: str, reserved: bool) -> None:
    from app.services import TAG_RESERVED_DETAIL as detail
    from app.services import is_reserved_batch_tag

    assert detail == TAG_RESERVED_DETAIL
    assert is_reserved_batch_tag(tag) is reserved


@pytest.mark.parametrize("tag", ["B99-01", "b99-01"])
async def test_a_manual_tag_in_the_batch_shape_is_refused(
    client: httpx.AsyncClient, tag: str
) -> None:
    """The pre-claim the hex nonce used to stop: an animal creator knows the
    next batch id, so B{next}-01 is refused at entry instead."""
    headers = await owner_with_farm(client)
    refused = await historical_import(client, headers, tag)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == TAG_RESERVED_DETAIL

    managed = await client.post(
        "/api/animals",
        json={"tag_number": tag, "sex": "F", "source": "PURCHASED", "current_bucket": "QUARANTINE"},
        headers=headers,
    )
    assert managed.status_code == 422, managed.text
    assert managed.json()["detail"] == TAG_RESERVED_DETAIL

    born = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "BORN",
            "current_bucket": "FEMALE_KIDS",
            "date_of_birth": iso(today() - timedelta(days=60)),
            "historical_import_reason": "Born before the app",
        },
        headers=headers,
    )
    assert born.status_code == 422, born.text
    assert born.json()["detail"] == TAG_RESERVED_DETAIL

    async with get_sessionmaker()() as db:
        assert (await db.execute(select(Animal.id))).first() is None
        assert (await db.execute(select(PurchaseBatch.id))).first() is None


async def test_tags_near_the_batch_shape_are_still_accepted(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    for tag in ("B99-01A", "B-99-01", "B99"):
        created = await historical_import(client, headers, tag)
        assert created.status_code == 201, (tag, created.text)


async def test_a_kid_tag_in_the_batch_shape_is_refused(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="UB05", bred_days_ago=150)
    refused = await post_kidding(
        client,
        headers,
        br["id"],
        iso(today()),
        kids=[{"sex": "F", "tag": "B5-01"}],
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == TAG_RESERVED_DETAIL

    recorded = await post_kidding(
        client,
        headers,
        br["id"],
        iso(today()),
        kids=[{"sex": "F", "tag": "UB05-K1"}],
    )
    assert recorded.status_code == 201, recorded.text


async def test_an_ear_tag_held_by_a_stillborn_kid_is_422_naming_it(
    client: httpx.AsyncClient,
) -> None:
    """A stillborn kid keeps its tag with no animal row; the farm's tag
    namespace (uq_stillborn_tag_farm_namespace) still holds it."""
    headers = await owner_with_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="UB05S", bred_days_ago=150)
    recorded = await post_kidding(
        client,
        headers,
        br["id"],
        iso(today()),
        kids=[{"sex": "M", "tag": "SB-9", "status": "STILLBORN"}],
    )
    assert recorded.status_code == 201, recorded.text

    refused = await create_batch(client, headers, count=1, ear_tags=["sb-9"])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Ear tag 'sb-9' already exists on this farm"
    assert await batch_count(client, headers) == 0
