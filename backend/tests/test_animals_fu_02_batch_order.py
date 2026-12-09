"""animals-fu-02: a purchase batch's goats are listed in the order they were
entered, and the two lost-race sentences of POST /api/purchases/new reach the
worker in their own language.

The batch detail listed its goats by tag text, so ear tags typed as OSM-9,
OSM-10 came back as OSM-10, OSM-9: the list no longer matched the paper the
buyer typed from, nor the order of the arrival weights (the i-th weight is the
i-th goat entered). Animal ids are entry order for ear tags, and for generated
tags (B12-01, B12-02 …, numbered in id order) they give the same order the tag
text did.

The two 409 sentences (a tag won by a concurrent save) are pinned: the
frontend maps them byte-exact (lib/server-error-phrases.ts) to
serverErrors.earTagRace and serverErrors.generatedTagRace.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.api.purchases import EAR_TAG_RACE_DETAIL, GENERATED_TAG_RACE_DETAIL

from .conftest import owner_with_farm
from .test_ui_bug_05_independent import batch_rows, legacy_row, new_batch, next_batch_id
from .type_helpers import json_int, json_object, json_objects

SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


async def detail_tags(
    client: httpx.AsyncClient, headers: dict[str, str], batch_id: int
) -> list[str]:
    resp = await client.get(f"/api/purchases/{batch_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return [
        str(animal["tag_number"]) for animal in json_objects(json_object(resp.json())["animals"])
    ]


async def test_ear_tags_are_listed_in_the_order_they_were_entered(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    created = await new_batch(
        client,
        headers,
        count=3,
        ear_tags=["OSM-9", "OSM-10", "AB-2"],
        individual_weights_kg=[21.0, 23.5, 19.0],
    )
    assert created.status_code == 201, created.text
    batch_id = json_int(created.json()["id"])
    # Tag-text order would be AB-2, OSM-10, OSM-9.
    assert await detail_tags(client, headers, batch_id) == ["OSM-9", "OSM-10", "AB-2"]


async def test_entry_order_holds_across_animal_pages(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    tags = [f"T-{n}" for n in range(12, 0, -1)]  # T-12, T-11 … T-1
    created = await new_batch(client, headers, count=len(tags), ear_tags=tags)
    assert created.status_code == 201, created.text
    batch_id = json_int(created.json()["id"])
    pages: list[str] = []
    for offset in (0, 5, 10):
        resp = await client.get(
            f"/api/purchases/{batch_id}",
            headers=headers,
            params={"animals_limit": 5, "animals_offset": offset},
        )
        assert resp.status_code == 200, resp.text
        pages.extend(
            str(animal["tag_number"])
            for animal in json_objects(json_object(resp.json())["animals"])
        )
    assert pages == tags


async def test_generated_tags_still_list_in_number_order(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    created = await new_batch(client, headers, count=11)
    assert created.status_code == 201, created.text
    batch_id = json_int(created.json()["id"])
    assert await detail_tags(client, headers, batch_id) == [
        f"B{batch_id}-{n:02d}" for n in range(1, 12)
    ]


async def test_a_generated_tag_lost_to_a_concurrent_write_is_the_pinned_409(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batch's read of held numbers cannot see a write that lands after
    it; the unique index refuses the insert with the pinned sentence."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id = await next_batch_id(client, headers)
    await legacy_row(farm_id, f"B{batch_id}-01")

    async def nothing_held(*_args: object) -> set[int]:
        return set()

    monkeypatch.setattr("app.services.purchases._taken_batch_tag_numbers", nothing_held)
    before = await batch_rows(farm_id)
    lost = await new_batch(client, headers, count=2)
    assert lost.status_code == 409, lost.text
    assert lost.json()["detail"] == GENERATED_TAG_RACE_DETAIL
    assert await batch_rows(farm_id) == before


def test_the_race_sentences_are_pinned_for_the_frontend() -> None:
    assert EAR_TAG_RACE_DETAIL == (
        "One of these ear tags was just used on this farm — please retry."
    )
    assert GENERATED_TAG_RACE_DETAIL == (
        "A generated animal tag already exists on this farm — please retry."
    )
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text(encoding="utf-8")
    assert f'"{EAR_TAG_RACE_DETAIL}"' in source
    assert f'"{GENERATED_TAG_RACE_DETAIL}"' in source
