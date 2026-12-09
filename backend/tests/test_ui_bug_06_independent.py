"""ui-bug-06 independent tester: the API contract the Animals list now leans on.

The page (frontend/src/app/(app)/animals/page.tsx) changed what it asks for:

- a bare /animals sends ``status=ACTIVE&limit=50&offset=0`` (no
  ``include_all_statuses``), and its header prints the response's ``total``;
- ``?status=ALL`` sends ``include_all_statuses=true`` and no status;
- the sort headers stand down whenever ``total`` exceeds the page size (50);
- the search box now says it finds a goat by tag OR name.

These tests replay exactly those requests against the real endpoint over a
herd that keeps sold, dead and culled goats in their last pen, so the header
count, the sort guard's input and the placeholder's promise are checked
against the server, not a mock.
"""

import httpx

from .conftest import owner_with_farm
from .test_animals_extended import make_animal, mark_status
from .type_helpers import JsonObject, json_int, json_object, json_objects

PAGE_SIZE = 50


async def _page(
    client: httpx.AsyncClient, headers: dict[str, str], **params: str
) -> tuple[list[JsonObject], int]:
    """GET /api/animals with the page's own paging window."""
    query = {"limit": str(PAGE_SIZE), "offset": "0"} | params
    resp = await client.get("/api/animals", headers=headers, params=query)
    assert resp.status_code == 200, resp.text
    body = json_object(resp.json())
    return json_objects(body["animals"]), json_int(body["total"])


async def _herd_with_departures(
    client: httpx.AsyncClient, owner: dict[str, str]
) -> dict[str, JsonObject]:
    """Three active does and one sold, one dead, one culled — all six in the
    FOUNDATION pen, the departed ones still carrying it as their last pen."""
    herd: dict[str, JsonObject] = {}
    herd["lakshmi"] = await make_animal(client, owner, tag="D-01", name="Lakshmi")
    herd["ganga"] = await make_animal(client, owner, tag="D-02", name="Ganga")
    herd["d03"] = await make_animal(client, owner, tag="D-03")
    for key, tag, status in (
        ("sold", "D-04", "SOLD"),
        ("dead", "D-05", "DEAD"),
        ("culled", "D-06", "CULLED"),
    ):
        animal = await make_animal(client, owner, tag=tag, name=f"Gone {status.title()}")
        extra: dict[str, object] = {"sale_price": 6000} if status == "SOLD" else {}
        resp = await mark_status(client, owner, animal["id"], status, **extra)
        assert resp.status_code == 200, resp.text
        herd[key] = animal
    return herd


async def test_default_request_counts_only_the_goats_on_the_farm(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await _herd_with_departures(client, owner)

    # What a bare /animals now sends, pen rows and the header count.
    rows, total = await _page(client, owner, status="ACTIVE")
    assert total == 3
    assert {r["tag_number"] for r in rows} == {"D-01", "D-02", "D-03"}
    assert {r["status"] for r in rows} == {"ACTIVE"}

    # Same answer as the pen filter the dashboard links with (bucket + ACTIVE).
    rows, total = await _page(client, owner, status="ACTIVE", bucket="FOUNDATION")
    assert total == 3
    assert {r["status"] for r in rows} == {"ACTIVE"}


async def test_status_all_request_lists_every_status_for_audits(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await _herd_with_departures(client, owner)

    rows, total = await _page(client, owner, include_all_statuses="true")
    assert total == 6
    assert {r["status"] for r in rows} == {"ACTIVE", "SOLD", "DEAD", "CULLED"}

    # Each explicit status the filter offers counts only that status.
    for status in ("SOLD", "DEAD", "CULLED"):
        rows, total = await _page(client, owner, status=status)
        assert total == 1, status
        assert [r["status"] for r in rows] == [status]


async def test_search_finds_a_goat_by_name_as_the_placeholder_promises(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    await _herd_with_departures(client, owner)

    # "Search tag or name…": a part of the name, any case, finds her.
    rows, total = await _page(client, owner, status="ACTIVE", q="laksh")
    assert total == 1
    assert [r["tag_number"] for r in rows] == ["D-01"]
    rows, _ = await _page(client, owner, status="ACTIVE", q="GANGA")
    assert [r["tag_number"] for r in rows] == ["D-02"]

    # A departed goat's name is not in the default (active) list ...
    rows, total = await _page(client, owner, status="ACTIVE", q="Gone Sold")
    assert (rows, total) == ([], 0)
    # ... and the empty state's "All statuses" escape (include_all) finds it.
    rows, total = await _page(client, owner, include_all_statuses="true", q="Gone Sold")
    assert total == 1
    assert [r["tag_number"] for r in rows] == ["D-04"]


async def test_total_is_what_the_sort_guard_reads_across_the_page_boundary(
    client: httpx.AsyncClient,
) -> None:
    """51 active goats span two pages: ``total`` must say 51 on page 1 (so the
    page stands its sort down) and page 2 must carry the last goat. A sold
    doe tagged like them must not push the active count over or under."""
    owner = await owner_with_farm(client)
    for index in range(PAGE_SIZE):
        await make_animal(client, owner, tag=f"M-{index:03d}", sex="M")
    await make_animal(client, owner, tag="X-050", sex="M")
    sold = await make_animal(client, owner, tag="M-999", sex="F")
    resp = await mark_status(client, owner, sold["id"], "SOLD", sale_price=7000)
    assert resp.status_code == 200, resp.text

    rows, total = await _page(client, owner, status="ACTIVE")
    assert total == PAGE_SIZE + 1
    assert len(rows) == PAGE_SIZE
    rows, total = await _page(client, owner, status="ACTIVE", offset=str(PAGE_SIZE))
    assert total == PAGE_SIZE + 1
    assert [r["tag_number"] for r in rows] == ["X-050"]

    # Filtering to exactly one page's worth is sortable (total == 50); the
    # sold M-999 matches the text but not the default status.
    rows, total = await _page(client, owner, status="ACTIVE", q="M-")
    assert total == PAGE_SIZE
    assert len(rows) == PAGE_SIZE

    # Every status: 52, still more than a page.
    _, total = await _page(client, owner, include_all_statuses="true")
    assert total == PAGE_SIZE + 2


async def test_default_count_stays_inside_the_selected_farm(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="a@farm.in", farm_name="Alpha Farm")
    owner_b = await owner_with_farm(client, email="b@farm.in", farm_name="Beta Farm")
    await _herd_with_departures(client, owner_a)
    await make_animal(client, owner_b, tag="D-01", name="Lakshmi")

    _, total = await _page(client, owner_b, status="ACTIVE")
    assert total == 1
    _, total = await _page(client, owner_b, include_all_statuses="true")
    assert total == 1
    rows, total = await _page(client, owner_b, status="ACTIVE", q="Gone")
    assert (rows, total) == ([], 0)
