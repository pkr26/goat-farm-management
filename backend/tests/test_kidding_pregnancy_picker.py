"""ui-bug-08: GET /api/kidding/pregnancies, the Kidding page's doe picker.

The Kidding page could start a kidding only from an Overdue or Upcoming row
(expected within the next 30 days) or from a duty link. A doe that kids early,
before she enters the 30-day list (gestation day 100-119 is inside the goat
band record_kidding accepts), could not be recorded from the page at all, so
health-03 never scheduled her kids' first vaccines and parasite checks.

The picker lists every confirmed pregnancy still waiting for its kidding,
whatever its expected date, ordered by that date, searchable by the doe's tag
or name and paged within the usual bounds. Every row it lists resolves through
GET /api/kidding/pregnancies/{id}, the deep link the page opens the dialog
from.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import Animal
from app.schemas.common import MAX_PAGE_OFFSET
from app.utils import today

from .conftest import owner_with_farm, provisioned_worker_login
from .test_breeding_extended import (
    WORKER_PW,
    bred_doe,
    fail_cycle,
    kid_on_ekd,
    post_abort,
    post_kidding,
    pregnant_doe,
)
from .type_helpers import JsonObject, json_object, json_objects

PICKER = "/api/kidding/pregnancies"


async def picker_page(
    client: httpx.AsyncClient, headers: dict[str, str], **params: str | int
) -> JsonObject:
    response = await client.get(PICKER, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


def listed_ids(page: JsonObject) -> list[int]:
    return [int(row["id"]) for row in json_objects(page["pregnancies"])]


async def custom_role_headers(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    permissions: list[str],
    email: str,
) -> dict[str, Any]:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Role {email}", "permissions": permissions},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Picker Worker",
            "email": email,
            "password": WORKER_PW,
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


async def test_a_doe_due_in_45_days_is_listed_and_her_early_kidding_can_be_recorded(
    client: httpx.AsyncClient,
) -> None:
    """The defect: bred 105 days ago, she is due in 45 days, outside the
    30-day Upcoming queue, yet a kidding today (gestation day 105) is inside
    the goat band. The picker is how the page reaches her."""
    owner = await owner_with_farm(client)
    doe, _buck, early = await pregnant_doe(client, owner, tag="EARLY", gestation_days=105)
    assert early["expected_kidding_date"] == (today() + timedelta(days=45)).isoformat()

    queues = await client.get("/api/kidding", headers=owner)
    assert queues.status_code == 200, queues.text
    queued = [row["id"] for row in queues.json()["upcoming"] + queues.json()["overdue"]]
    assert early["id"] not in queued

    page = await picker_page(client, owner)
    assert listed_ids(page) == [early["id"]]
    row = json_objects(page["pregnancies"])[0]
    assert row["doe_id"] == doe["id"]
    assert row["doe_tag"] == "EARLY"
    assert row["expected_kidding_date"] == early["expected_kidding_date"]
    assert row["breeding_date"] == early["breeding_date"]
    assert row["outcome"] == "CONFIRMED_PREGNANT"
    assert row["has_kidding"] is False
    assert (page["total"], page["limit"], page["offset"]) == (1, 30, 0)

    # The deep link the page opens the dialog from resolves the same record.
    linked = await client.get(f"{PICKER}/{early['id']}", headers=owner)
    assert linked.status_code == 200, linked.text
    assert linked.json()["id"] == early["id"]

    kidded = await post_kidding(client, owner, early["id"], kids=[{"sex": "F"}])
    assert kidded.status_code == 201, kidded.text
    assert listed_ids(await picker_page(client, owner)) == []


async def test_only_live_unkidded_confirmed_pregnancies_are_listed(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, live = await pregnant_doe(client, owner, tag="LIVE", gestation_days=35)
    _doe, _buck, kidded = await pregnant_doe(client, owner, tag="KIDDED", gestation_days=160)
    await kid_on_ekd(client, owner, kidded)
    _doe, _buck, failed = await bred_doe(client, owner, tag="FAILED")
    await fail_cycle(client, owner, failed["id"])
    _doe, _buck, pending = await bred_doe(client, owner, tag="PENDING")
    _doe, _buck, aborted = await pregnant_doe(client, owner, tag="ABORTED", gestation_days=60)
    loss = await post_abort(client, owner, aborted["id"])
    assert loss.status_code == 200, loss.text
    # A legacy phantom: the doe left the herd but her pregnancy was never
    # resolved. The due queues never list her; neither may the picker.
    departed_doe, _buck, departed = await pregnant_doe(
        client, owner, tag="DEPARTED", gestation_days=70
    )
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == departed_doe["id"])
            .values(status="SOLD", status_date=today())
        )
        await db.commit()

    page = await picker_page(client, owner)
    assert listed_ids(page) == [live["id"]]
    assert page["total"] == 1
    for excluded in (kidded, failed, pending, aborted, departed):
        assert excluded["id"] not in listed_ids(page)


async def test_another_farms_pregnancies_never_list(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, ours = await pregnant_doe(client, owner, tag="OURS", gestation_days=40)
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Beta Farm")
    _doe, _buck, theirs = await pregnant_doe(client, other, tag="THEIRS", gestation_days=40)

    assert listed_ids(await picker_page(client, owner)) == [ours["id"]]
    assert listed_ids(await picker_page(client, other)) == [theirs["id"]]
    # Nor does a search for the other farm's tag reach across.
    assert listed_ids(await picker_page(client, owner, q="THEIRS")) == []


async def test_the_picker_requires_kidding_view(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, live = await pregnant_doe(client, owner, tag="PERM", gestation_days=40)
    breeding_only = await custom_role_headers(
        client, owner, ["breeding.view"], "breeding-reader@farm.in"
    )
    refused = await client.get(PICKER, headers=breeding_only)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "Missing permission: kidding.view"

    kidding_reader = await custom_role_headers(
        client, owner, ["kidding.view"], "kidding-reader@farm.in"
    )
    assert listed_ids(await picker_page(client, kidding_reader)) == [live["id"]]


async def test_rows_are_ordered_by_expected_date_and_paged(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    # Overdue (expected 10 days ago), upcoming (in 20 days) and far off (in 100).
    _doe, _buck, overdue = await pregnant_doe(client, owner, tag="P-OVER", gestation_days=160)
    _doe, _buck, far = await pregnant_doe(client, owner, tag="P-FAR", gestation_days=50)
    _doe, _buck, soon = await pregnant_doe(client, owner, tag="P-SOON", gestation_days=130)

    page = await picker_page(client, owner)
    assert listed_ids(page) == [overdue["id"], soon["id"], far["id"]]

    first = await picker_page(client, owner, limit=2, offset=0)
    assert listed_ids(first) == [overdue["id"], soon["id"]]
    assert (first["total"], first["limit"], first["offset"]) == (3, 2, 0)
    second = await picker_page(client, owner, limit=2, offset=2)
    assert listed_ids(second) == [far["id"]]
    assert second["total"] == 3


@pytest.mark.parametrize(
    "params,status",
    [
        ({"limit": 100}, 200),
        ({"limit": 101}, 422),
        ({"limit": 0}, 422),
        ({"offset": MAX_PAGE_OFFSET}, 200),
        ({"offset": MAX_PAGE_OFFSET + 1}, 422),
        ({"offset": -1}, 422),
        ({"q": "x" * 60}, 200),
        ({"q": "x" * 61}, 422),
    ],
)
async def test_page_and_search_bounds(
    client: httpx.AsyncClient, params: dict[str, str | int], status: int
) -> None:
    owner = await owner_with_farm(client)
    response = await client.get(PICKER, params=params, headers=owner)
    assert response.status_code == status, response.text


async def test_search_matches_tag_or_name_literally(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    lakshmi_doe, _buck, lakshmi = await pregnant_doe(
        client, owner, tag="NZB-101", gestation_days=40
    )
    _doe, _buck, other = await pregnant_doe(client, owner, tag="NZB_2", gestation_days=45)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == lakshmi_doe["id"]).values(name="Lakshmi")
        )
        await db.commit()

    assert listed_ids(await picker_page(client, owner, q="nzb-1")) == [lakshmi["id"]]
    assert listed_ids(await picker_page(client, owner, q="laksh")) == [lakshmi["id"]]
    # A blank search is no search; NZB_2 is due first (bred 45 days ago, not 40).
    assert listed_ids(await picker_page(client, owner, q="  ")) == [other["id"], lakshmi["id"]]
    # LIKE wildcards are literal characters, never patterns.
    assert listed_ids(await picker_page(client, owner, q="_")) == [other["id"]]
    assert listed_ids(await picker_page(client, owner, q="%")) == []
    searched = await picker_page(client, owner, q="NZB")
    assert searched["total"] == 2
