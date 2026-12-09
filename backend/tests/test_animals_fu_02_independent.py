"""animals-fu-02, independent tester (round 1).

The batch detail lists a purchase batch's goats in the order they were
entered (Animal.id), the two lost-race 409s of POST /api/purchases/new are the
byte-pinned sentences the frontend maps, and the purchase form's new client
rules (no stubs: no tags or weights sent; a hidden character refused on its
line; the count sentence for one goat) stay in step with what the server
accepts and says.

These cases aim at what the implementer's own file leaves out: the typed
order paired with the typed weights, the purchases-only reader (no
animals.view), a full 1,000-goat batch paged at the 200 cap in a scrambled
typed order, a legacy-skipped numbering padded to the largest number used,
two batches and another farm, the wire shape of both race 409s (no reason
that would pre-empt the phrase), the server's real count sentences against
the frontend's EAR_TAG_COUNT_PATTERN, and the stub-less contract the form now
relies on.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import update

from app.api.purchases import EAR_TAG_RACE_DETAIL, GENERATED_TAG_RACE_DETAIL
from app.db import get_sessionmaker
from app.models import Animal

from .conftest import owner_with_farm, provisioned_worker_login
from .test_tasks_extended import WORKER_PW, add_worker, make_custom_role
from .test_ui_bug_05_independent import batch_rows, legacy_row, new_batch, next_batch_id
from .type_helpers import JsonObject, json_int, json_object, json_objects

SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


async def batch_detail(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    *,
    limit: int | None = None,
    offset: int | None = None,
) -> JsonObject:
    params: dict[str, int] = {}
    if limit is not None:
        params["animals_limit"] = limit
    if offset is not None:
        params["animals_offset"] = offset
    resp = await client.get(f"/api/purchases/{batch_id}", headers=headers, params=params)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def listed_tags(detail: JsonObject) -> list[str]:
    return [str(animal["tag_number"]) for animal in json_objects(detail["animals"])]


async def created_batch_id(response: httpx.Response) -> int:
    assert response.status_code == 201, response.text
    return json_int(json_object(response.json())["id"])


# ---------------------------------------------------------------------------
# Spec 4: entry order
# ---------------------------------------------------------------------------


async def test_typed_order_is_kept_and_each_goat_shows_the_weight_typed_on_its_line(
    client: httpx.AsyncClient,
) -> None:
    """Tag text would list 10, A-1, B-2, OSM-10, osm-9, Z-100 (or another
    collation's order); the buyer typed them as on the seller's paper, and the
    i-th weight is the i-th goat's."""
    headers = await owner_with_farm(client)
    tags = ["OSM-10", "osm-9", "Z-100", "A-1", "10", "B-2"]
    weights = [21.5, 18.0, 25.25, 19.5, 22.0, 17.75]
    batch_id = await created_batch_id(
        await new_batch(
            client, headers, count=len(tags), ear_tags=tags, individual_weights_kg=weights
        )
    )
    detail = await batch_detail(client, headers, batch_id)
    animals = json_objects(detail["animals"])
    assert [str(a["tag_number"]) for a in animals] == tags
    assert [a["latest_weight_kg"] for a in animals] == weights
    assert detail["animals_total"] == len(tags)


async def test_a_purchases_only_reader_sees_the_same_entry_order(
    client: httpx.AsyncClient,
) -> None:
    """Without animals.view the batch detail serves the slim quarantine rows;
    their order is the same entry order."""
    owner = await owner_with_farm(client)
    tags = ["OSM-9", "OSM-10", "OSM-1", "OSM-100"]
    batch_id = await created_batch_id(
        await new_batch(client, owner, count=len(tags), ear_tags=tags)
    )
    role_id = await make_custom_role(client, owner, "Buyer reader", ["purchases.view"])
    await add_worker(client, owner, role_id, "reader-afu02@example.com")
    reader, _reader_id = await provisioned_worker_login(
        client, "reader-afu02@example.com", WORKER_PW
    )
    reader = reader | {"X-Farm-Id": owner["X-Farm-Id"]}
    detail = await batch_detail(client, reader, batch_id)
    rows = json_objects(detail["animals"])
    # The slim DTO: no register fields leak with the new ordering.
    assert all("latest_weight_kg" not in row for row in rows)
    assert [str(row["tag_number"]) for row in rows] == tags


async def test_a_full_thousand_goat_batch_pages_in_its_typed_order(
    client: httpx.AsyncClient,
) -> None:
    """MAX_BATCH_COUNT goats typed in a scrambled order, read back in pages
    of the 200 cap: every page continues the typed list, none repeats or
    skips a goat, and an offset past the end is empty with the real total."""
    headers = await owner_with_farm(client)
    # A fixed permutation of 1..1000 (7919 is prime to 1000).
    tags = [f"NZB-{(n * 7919) % 1000 + 1}" for n in range(1000)]
    assert len(set(tags)) == 1000
    batch_id = await created_batch_id(await new_batch(client, headers, count=1000, ear_tags=tags))
    paged: list[str] = []
    for offset in range(0, 1000, 200):
        detail = await batch_detail(client, headers, batch_id, limit=200, offset=offset)
        assert detail["animals_total"] == 1000
        page = listed_tags(detail)
        assert len(page) == 200
        paged.extend(page)
    assert paged == tags
    past_end = await batch_detail(client, headers, batch_id, limit=200, offset=1000)
    assert listed_tags(past_end) == []
    assert past_end["animals_total"] == 1000


async def test_a_numbering_past_a_legacy_hold_lists_by_number_padded_to_the_largest(
    client: httpx.AsyncClient,
) -> None:
    """docs/domain.md (spec 6): padded to the digits of the largest number
    used. Nine goats with number 03 held by a legacy row take 01, 02, 04 … 10
    and list in that order."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id = await next_batch_id(client, headers)
    await legacy_row(farm_id, f"B{batch_id}-03")
    assert await created_batch_id(await new_batch(client, headers, count=9)) == batch_id
    expected = [f"B{batch_id}-{n:02d}" for n in (1, 2, 4, 5, 6, 7, 8, 9, 10)]
    assert listed_tags(await batch_detail(client, headers, batch_id)) == expected


async def test_ninety_nine_goats_past_a_hold_are_padded_to_three_digits(
    client: httpx.AsyncClient,
) -> None:
    """99 goats with 01 held end at number 100, so every tag takes three
    digits (the largest number used, not the count), in number order."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id = await next_batch_id(client, headers)
    await legacy_row(farm_id, f"B{batch_id}-01")
    assert await created_batch_id(await new_batch(client, headers, count=99)) == batch_id
    listed = listed_tags(await batch_detail(client, headers, batch_id, limit=200))
    assert listed == [f"B{batch_id}-{n:03d}" for n in range(2, 101)]


async def test_each_batch_lists_only_its_own_goats_and_another_farm_gets_404(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    first = await created_batch_id(
        await new_batch(client, headers, count=2, ear_tags=["X-2", "X-1"])
    )
    second = await created_batch_id(
        await new_batch(client, headers, count=3, ear_tags=["Y-1", "Y-3", "Y-2"])
    )
    assert listed_tags(await batch_detail(client, headers, first)) == ["X-2", "X-1"]
    assert listed_tags(await batch_detail(client, headers, second)) == ["Y-1", "Y-3", "Y-2"]

    other = await owner_with_farm(client, email="other-afu02@farm.in", farm_name="Beta Farm")
    foreign = await client.get(f"/api/purchases/{second}", headers=other)
    assert foreign.status_code == 404, foreign.text


async def test_a_retagged_goat_keeps_its_place_in_the_batch(client: httpx.AsyncClient) -> None:
    """Entry order is the id, not the tag: a tag corrected later (the API has
    no re-tag route; an operator's repair stands in for it) does not move the
    goat in its batch's list."""
    headers = await owner_with_farm(client)
    tags = ["OSM-1", "OSM-2", "OSM-3"]
    batch_id = await created_batch_id(await new_batch(client, headers, count=3, ear_tags=tags))
    animals = json_objects((await batch_detail(client, headers, batch_id))["animals"])
    middle = json_int(animals[1]["id"])
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == middle).values(tag_number="AAA-0"))
        await db.commit()
    assert listed_tags(await batch_detail(client, headers, batch_id)) == [
        "OSM-1",
        "AAA-0",
        "OSM-3",
    ]


# ---------------------------------------------------------------------------
# Spec 5: the two race 409s as the frontend receives them
# ---------------------------------------------------------------------------


async def test_the_ear_tag_race_409_carries_the_pinned_sentence_and_no_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mapServerError checks a reason before the pinned phrase: a reason on
    this 409 would hide serverErrors.earTagRace. The body carries the
    lifecycle family code, which the exact phrase outranks."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await legacy_row(farm_id, "RACE-7")

    async def blind(*_args: object) -> None:
        return None

    monkeypatch.setattr("app.services.purchases._ear_tag_already_on_farm", blind)
    lost = await new_batch(client, headers, count=2, ear_tags=["RACE-6", "RACE-7"])
    assert lost.status_code == 409, lost.text
    body = json_object(lost.json())
    assert body["detail"] == EAR_TAG_RACE_DETAIL
    assert body.get("code") == "LIFECYCLE_CONFLICT"
    assert body.get("reason") is None
    assert await batch_rows(farm_id) == 0


async def test_the_generated_tag_race_409_carries_the_pinned_sentence_and_no_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id = await next_batch_id(client, headers)
    await legacy_row(farm_id, f"B{batch_id}-02")

    async def nothing_held(*_args: object) -> set[int]:
        return set()

    monkeypatch.setattr("app.services.purchases._taken_batch_tag_numbers", nothing_held)
    before = await batch_rows(farm_id)
    lost = await new_batch(client, headers, count=3)
    assert lost.status_code == 409, lost.text
    body = json_object(lost.json())
    assert body["detail"] == GENERATED_TAG_RACE_DETAIL
    assert body.get("code") == "LIFECYCLE_CONFLICT"
    assert body.get("reason") is None
    assert await batch_rows(farm_id) == before


async def test_both_race_sentences_are_the_frontend_constants_byte_for_byte() -> None:
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text(encoding="utf-8")
    ear = re.search(r'export const EAR_TAG_RACE_DETAIL =\s*"([^"]*)";', source)
    generated = re.search(r'export const GENERATED_TAG_RACE_DETAIL =\s*"([^"]*)";', source)
    assert ear is not None and generated is not None
    assert ear.group(1) == EAR_TAG_RACE_DETAIL
    assert generated.group(1) == GENERATED_TAG_RACE_DETAIL


# ---------------------------------------------------------------------------
# Spec 1: the server's count sentence against the frontend's pattern
# ---------------------------------------------------------------------------


def frontend_count_pattern() -> re.Pattern[str]:
    source = SERVER_ERROR_PHRASES_TS.read_text(encoding="utf-8")
    found = re.search(r"export const EAR_TAG_COUNT_PATTERN = /(.+)/;", source)
    assert found is not None, "EAR_TAG_COUNT_PATTERN not found"
    return re.compile(found.group(1))


@pytest.mark.parametrize(("count", "given"), [(1, 2), (1, 0), (3, 2), (2, 1000)])
async def test_the_servers_count_refusal_matches_the_frontend_pattern(
    client: httpx.AsyncClient, count: int, given: int
) -> None:
    """The frontend reads the count and the number given from the server's
    sentence (count 1 picks countMismatch_one); a sentence it cannot match
    would reach the worker in English."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    tags = [f"CNT-{n}" for n in range(given)]
    refused = await new_batch(client, headers, count=count, ear_tags=tags)
    assert refused.status_code == 422, refused.text
    detail = json_object(refused.json())["detail"]
    assert isinstance(detail, str), detail
    match = frontend_count_pattern().match(detail)
    assert match is not None, detail
    assert (int(match.group(1)), int(match.group(2))) == (count, given)
    assert await batch_rows(farm_id) == 0


# ---------------------------------------------------------------------------
# Spec 2 and 3: what the form now sends is what the server takes
# ---------------------------------------------------------------------------


async def test_a_stubless_batch_sent_with_null_tags_and_weights_is_created(
    client: httpx.AsyncClient,
) -> None:
    """The unticked form sends ear_tags and individual_weights_kg as null; the
    server books the batch with no goats. Sent with values, it would refuse
    (the reason the form must drop them)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    created = await new_batch(
        client,
        headers,
        count=2,
        create_animals=False,
        ear_tags=None,
        individual_weights_kg=None,
        total_price=9000,
    )
    batch_id = await created_batch_id(created)
    assert json_object(created.json())["animals_created"] == 0
    detail = await batch_detail(client, headers, batch_id)
    assert listed_tags(detail) == []
    assert detail["animals_total"] == 0

    before = await batch_rows(farm_id)
    with_tags = await new_batch(
        client, headers, count=2, create_animals=False, ear_tags=["S-1", "S-2"]
    )
    assert with_tags.status_code == 422, with_tags.text
    with_weights = await new_batch(
        client, headers, count=2, create_animals=False, individual_weights_kg=[20.0, 21.0]
    )
    assert with_weights.status_code == 422, with_weights.text
    assert await batch_rows(farm_id) == before


@pytest.mark.parametrize(
    "tag",
    ["OSM-1\t21.5", "OSM\u00852", "OSM-\u007f2", "OSM-\u00012", "OSM-1\r2"],
)
async def test_a_tag_with_a_hidden_character_is_refused_by_the_server_too(
    client: httpx.AsyncClient, tag: str
) -> None:
    """The form refuses these lines before any request (spec 3); the server,
    reached another way, refuses them as well and writes nothing."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    refused = await new_batch(client, headers, count=2, ear_tags=["OK-1", tag])
    assert refused.status_code == 422, refused.text
    assert await batch_rows(farm_id) == 0
