"""ui-bug-08 (independent tester): GET /api/kidding/pregnancies and the
Kidding page's two new paths, driven through the API.

* The header's Record kidding picks from every confirmed pregnancy still
  awaiting its kidding, whatever the expected date. The cases that matter
  most on the farm: a doe that kids at gestation day 100-119, before her
  pregnancy enters the 30-day Upcoming queue, and a doe bought in kid at the
  shandy whose seller's estimate was weeks off, kidding in quarantine. Each
  must be listed, open through GET /api/kidding/pregnancies/{id}, take her
  kidding (so health-03 has the farm-born kids to schedule), then leave the
  picker.
* The picker never pre-filters by the gestation band: a doe at day 99 is
  listed (the kidding form explains the band) and the server still refuses
  a day-99 kidding.
* An overdue row's Record loss posts to POST /api/breeding/{id}/abort, which
  needs breeding.manage, not a kidding permission; the closed pregnancy then
  leaves the queues, the picker and the deep link.
* Tenancy (the same owner's two farms), preset roles, ordering ties, paging
  past the end and search edges (buck tags, padding, LIKE metacharacters,
  NUL, Telugu names).
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import Animal
from app.utils import today

from .conftest import create_farm, owner_with_farm, provisioned_worker_login
from .test_breeding_extended import (
    WORKER_PW,
    bred_doe,
    confirm,
    get_animal,
    kidding_list,
    make_breeding,
    make_buck,
    make_doe,
    post_abort,
    post_kidding,
    pregnant_doe,
    set_status,
    worker_headers,
)
from .test_breeding_unrecorded_service import buy_batch, recorded
from .type_helpers import JsonObject, json_object, json_objects

PICKER = "/api/kidding/pregnancies"


async def picker(
    client: httpx.AsyncClient, headers: dict[str, str], **params: str | int
) -> JsonObject:
    response = await client.get(PICKER, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return json_object(response.json())


def ids_of(page: JsonObject) -> list[int]:
    return [int(row["id"]) for row in json_objects(page["pregnancies"])]


async def queued_ids(client: httpx.AsyncClient, headers: dict[str, str]) -> set[int]:
    queues = await kidding_list(client, headers)
    return {int(row["id"]) for row in json_objects(queues["upcoming"] + queues["overdue"])}


# ---------------------------------------------------------------------------
# The exact scenario, end to end
# ---------------------------------------------------------------------------
async def test_an_early_kidding_picked_from_the_header_creates_her_kids(
    client: httpx.AsyncClient,
) -> None:
    """Gestation day 103: due in 47 days, in no queue. Picked, opened through
    the deep link, recorded: her kids exist as farm-born animals of hers."""
    owner = await owner_with_farm(client)
    doe, buck, early = await pregnant_doe(client, owner, tag="NZB-EARLY", gestation_days=103)
    assert early["expected_kidding_date"] == (today() + timedelta(days=47)).isoformat()
    assert early["id"] not in await queued_ids(client, owner)

    page = await picker(client, owner, q="nzb-early")
    assert ids_of(page) == [early["id"]]
    row = json_objects(page["pregnancies"])[0]
    assert row["doe_tag"] == "NZB-EARLY"
    assert row["buck_tag"] == buck["tag_number"]
    # The pen the doe is in now, not the one she was entered in.
    current = await get_animal(client, owner, doe["id"])
    assert row["doe_current_bucket"] == current["current_bucket"]

    linked = await client.get(f"{PICKER}/{early['id']}", headers=owner)
    assert linked.status_code == 200, linked.text

    kidded = await post_kidding(
        client, owner, early["id"], kids=[{"sex": "F"}, {"sex": "M"}], ease="ASSISTED"
    )
    assert kidded.status_code == 201, kidded.text
    kids = json_objects(kidded.json()["kids"])
    assert len(kids) == 2
    for kid in kids:
        assert kid["animal_id"] is not None
        animal = await get_animal(client, owner, int(kid["animal_id"]))
        assert animal["source"] == "BORN"
        assert animal["dam_id"] == doe["id"]
        assert animal["date_of_birth"] == today().isoformat()

    assert ids_of(await picker(client, owner)) == []
    gone = await client.get(f"{PICKER}/{early['id']}", headers=owner)
    assert gone.status_code == 404, gone.text
    # Picking her again from a stale list cannot record a second kidding.
    again = await post_kidding(client, owner, early["id"])
    assert again.status_code == 409, again.text


async def test_a_doe_bought_in_kid_kids_in_quarantine_from_the_picker(
    client: httpx.AsyncClient,
) -> None:
    """The seller said 'two months gone' 70 days ago; she kids today, 80 days
    before the estimate's due date and in no queue. Her window is anchored on
    the confirmation, so the kidding is valid and the picker is the only way
    to reach her from the Kidding page."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=45)
    _batch, (doe_id,) = await buy_batch(client, owner, bought)
    pregnancy = await recorded(
        client, owner, doe_id, today() - timedelta(days=70), today() - timedelta(days=44)
    )
    assert pregnancy["service_date_estimated"] is True
    assert pregnancy["expected_kidding_date"] == (today() + timedelta(days=80)).isoformat()
    assert pregnancy["id"] not in await queued_ids(client, owner)

    page = await picker(client, owner)
    assert ids_of(page) == [pregnancy["id"]]
    row = json_objects(page["pregnancies"])[0]
    assert row["doe_current_bucket"] == "QUARANTINE"
    assert row["service_date_estimated"] is True

    kidded = await post_kidding(client, owner, pregnancy["id"], kids=[{"sex": "F"}])
    assert kidded.status_code == 201, kidded.text
    assert ids_of(await picker(client, owner)) == []
    kid_id = json_objects(kidded.json()["kids"])[0]["animal_id"]
    assert kid_id is not None
    assert (await get_animal(client, owner, int(kid_id)))["current_bucket"] == "QUARANTINE"


async def test_the_picker_does_not_prefilter_the_gestation_band(
    client: httpx.AsyncClient,
) -> None:
    """Day 99 is listed (expected date 51 days ahead) but the server refuses a
    kidding today; day 100 is listed and accepted. A just-confirmed day-33
    pregnancy is listed too, last."""
    owner = await owner_with_farm(client)
    _doe, _buck, day99 = await pregnant_doe(client, owner, tag="D099", gestation_days=99)
    _doe, _buck, day100 = await pregnant_doe(client, owner, tag="D100", gestation_days=100)
    _doe, _buck, day33 = await pregnant_doe(client, owner, tag="D033", gestation_days=33)

    assert ids_of(await picker(client, owner)) == [day100["id"], day99["id"], day33["id"]]

    refused = await post_kidding(client, owner, day99["id"], kids=[{"sex": "F"}])
    assert refused.status_code == 422, refused.text
    accepted = await post_kidding(client, owner, day100["id"], kids=[{"sex": "F"}])
    assert accepted.status_code == 201, accepted.text

    assert ids_of(await picker(client, owner)) == [day99["id"], day33["id"]]


async def test_every_queued_pregnancy_is_in_the_picker_and_each_row_deep_links(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    expected: list[int] = []
    for tag, day in (("Q-OVER", 175), ("Q-SOON", 140), ("Q-EDGE", 120), ("Q-FAR", 60)):
        _doe, _buck, br = await pregnant_doe(client, owner, tag=tag, gestation_days=day)
        expected.append(int(br["id"]))

    page = await picker(client, owner)
    assert ids_of(page) == expected
    assert await queued_ids(client, owner) <= set(ids_of(page))
    for breeding_id in ids_of(page):
        linked = await client.get(f"{PICKER}/{breeding_id}", headers=owner)
        assert linked.status_code == 200, linked.text


# ---------------------------------------------------------------------------
# Record loss from an overdue row
# ---------------------------------------------------------------------------
async def test_an_overdue_rows_loss_closes_the_pregnancy_everywhere(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, overdue = await pregnant_doe(client, owner, tag="LATE-1", gestation_days=172)
    queues = await kidding_list(client, owner)
    assert overdue["id"] in [row["id"] for row in queues["overdue"]]

    loss = await post_abort(client, owner, overdue["id"], notes=None)
    assert loss.status_code == 200, loss.text
    body = json_object(loss.json())
    assert body["outcome"] == "ABORTED"
    assert body["loss_date"] == today().isoformat()

    assert overdue["id"] not in await queued_ids(client, owner)
    assert ids_of(await picker(client, owner)) == []
    linked = await client.get(f"{PICKER}/{overdue['id']}", headers=owner)
    assert linked.status_code == 404, linked.text
    # A second Record loss (a double tap, or a second device) is refused.
    twice = await post_abort(client, owner, overdue["id"])
    assert twice.status_code == 409, twice.text
    # And no kidding can follow the loss.
    after = await post_kidding(client, owner, overdue["id"])
    assert after.status_code == 409, after.text


async def test_a_loss_past_day_200_is_dated_on_its_ceiling(client: httpx.AsyncClient) -> None:
    """The dialog defaults the loss date to min(today, service + 200): the
    server takes that day and refuses today for a doe 210 days from service."""
    owner = await owner_with_farm(client)
    _doe, _buck, overdue = await pregnant_doe(client, owner, tag="LATE-210", gestation_days=210)
    ceiling = today() - timedelta(days=10)

    refused = await post_abort(client, owner, overdue["id"])
    assert refused.status_code == 422, refused.text
    accepted = await post_abort(client, owner, overdue["id"], loss_date=ceiling.isoformat())
    assert accepted.status_code == 200, accepted.text
    assert ids_of(await picker(client, owner)) == []


async def test_the_loss_needs_breeding_manage_not_a_kidding_permission(
    client: httpx.AsyncClient,
) -> None:
    """The Kidding page shows Record loss only with breeding.manage: a role
    that can record kiddings but not manage breeding is refused the loss."""
    owner = await owner_with_farm(client)
    _doe, _buck, overdue = await pregnant_doe(client, owner, tag="LATE-P", gestation_days=165)

    kidding_only = await _custom_role(
        client, owner, ["kidding.view", "kidding.manage"], "kidding-only@farm.in"
    )
    refused = await post_abort(client, kidding_only, overdue["id"])
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "Missing permission: breeding.manage"
    assert ids_of(await picker(client, kidding_only)) == [overdue["id"]]

    breeding_manager = await _custom_role(
        client, owner, ["breeding.view", "breeding.manage"], "breeding-mgr@farm.in"
    )
    # Without kidding.view the picker is closed to this role...
    closed = await client.get(PICKER, headers=breeding_manager)
    assert closed.status_code == 403, closed.text
    # ...but the loss it records is the breeding module's.
    saved = await post_abort(client, breeding_manager, overdue["id"])
    assert saved.status_code == 200, saved.text


async def _custom_role(
    client: httpx.AsyncClient, owner: dict[str, str], permissions: list[str], email: str
) -> dict[str, str]:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Role {email}", "permissions": permissions},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Independent Worker",
            "email": email,
            "password": WORKER_PW,
            "role_id": role.json()["id"],
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    headers, _user_id = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


# ---------------------------------------------------------------------------
# What the picker leaves out
# ---------------------------------------------------------------------------
async def test_a_doe_that_died_or_was_culled_leaves_the_picker(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    dead_doe, _buck, dead = await pregnant_doe(client, owner, tag="GONE-DEAD", gestation_days=80)
    culled_doe, _buck, culled = await pregnant_doe(
        client, owner, tag="GONE-CULL", gestation_days=90
    )
    _doe, _buck, live = await pregnant_doe(client, owner, tag="STAYS", gestation_days=70)
    assert set(ids_of(await picker(client, owner))) == {dead["id"], culled["id"], live["id"]}

    await set_status(client, owner, dead_doe["id"], "DEAD")
    await set_status(client, owner, culled_doe["id"], "CULLED")
    assert ids_of(await picker(client, owner)) == [live["id"]]
    for gone in (dead, culled):
        linked = await client.get(f"{PICKER}/{gone['id']}", headers=owner)
        assert linked.status_code == 404, linked.text


async def test_a_superseded_unconfirmed_service_never_lists(client: httpx.AsyncClient) -> None:
    """A PENDING service (no scan yet) and a FAILED one stay out; once the same
    doe is re-bred and confirmed, only the confirmed record lists."""
    owner = await owner_with_farm(client)
    doe, buck, first = await bred_doe(
        client, owner, tag="REBRED", breeding_date=today() - timedelta(days=90)
    )
    assert ids_of(await picker(client, owner)) == []
    scan = await client.post(
        f"/api/breeding/{first['id']}/ultrasound",
        json={"pregnant": False, "kid_count": None, "date": first["ultrasound_date"]},
        headers=owner,
    )
    assert scan.status_code == 200, scan.text
    assert ids_of(await picker(client, owner)) == []
    second = await make_breeding(
        client,
        owner,
        doe["id"],
        buck["id"],
        breeding_date=(today() - timedelta(days=40)).isoformat(),
    )
    assert ids_of(await picker(client, owner)) == []
    await confirm(client, owner, second["id"])
    assert ids_of(await picker(client, owner)) == [second["id"]]


# ---------------------------------------------------------------------------
# Tenancy and roles
# ---------------------------------------------------------------------------
async def test_the_same_owners_two_farms_never_mix(client: httpx.AsyncClient) -> None:
    alpha = await owner_with_farm(client)
    _doe, _buck, ours = await pregnant_doe(client, alpha, tag="FARM-A", gestation_days=60)
    beta = await create_farm(client, {k: v for k, v in alpha.items() if k != "X-Farm-Id"}, "Beta")
    _doe, _buck, theirs = await pregnant_doe(client, beta, tag="FARM-B", gestation_days=60)

    assert ids_of(await picker(client, alpha)) == [ours["id"]]
    assert ids_of(await picker(client, beta)) == [theirs["id"]]
    assert ids_of(await picker(client, alpha, q="FARM-B")) == []
    # The deep link refuses the other farm's record, either way round.
    cross = await client.get(f"{PICKER}/{theirs['id']}", headers=alpha)
    assert cross.status_code == 404, cross.text
    cross = await client.get(f"{PICKER}/{ours['id']}", headers=beta)
    assert cross.status_code == 404, cross.text


async def test_a_worker_cannot_read_a_farm_they_do_not_belong_to(
    client: httpx.AsyncClient,
) -> None:
    alpha = await owner_with_farm(client)
    vet = await worker_headers(client, alpha, "VET", "vet@farm.in")
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other Farm")
    await pregnant_doe(client, other, tag="NOT-YOURS", gestation_days=60)

    response = await client.get(PICKER, headers=vet | {"X-Farm-Id": other["X-Farm-Id"]})
    assert response.status_code in (403, 404), response.text
    assert "NOT-YOURS" not in response.text


@pytest.mark.parametrize(
    "preset,status",
    [("VET", 200), ("MANAGER", 200), ("VIEWER", 200), ("MOVER", 403), ("FEEDER", 403)],
)
async def test_preset_roles(client: httpx.AsyncClient, preset: str, status: int) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, live = await pregnant_doe(client, owner, tag="PRESET", gestation_days=60)
    headers = await worker_headers(client, owner, preset, f"{preset.lower()}@farm.in")
    response = await client.get(PICKER, headers=headers)
    assert response.status_code == status, response.text
    if status == 200:
        assert ids_of(json_object(response.json())) == [live["id"]]
    else:
        assert response.json()["detail"] == "Missing permission: kidding.view"


async def test_signed_out_is_refused(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    response = await client.get(PICKER, headers={"X-Farm-Id": owner["X-Farm-Id"]})
    assert response.status_code == 401, response.text


# ---------------------------------------------------------------------------
# Ordering, paging and search edges
# ---------------------------------------------------------------------------
async def test_same_day_services_page_without_gaps_or_repeats(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bred_on = today() - timedelta(days=70)
    ids: list[int] = []
    buck = await make_buck(client, owner, "TIE-BUCK")
    for n in range(5):
        doe = await make_doe(client, owner, f"TIE-{n}")
        br = await make_breeding(
            client, owner, doe["id"], buck["id"], breeding_date=bred_on.isoformat()
        )
        await confirm(client, owner, br["id"])
        ids.append(int(br["id"]))

    whole = await picker(client, owner)
    assert ids_of(whole) == sorted(ids)
    walked: list[int] = []
    for offset in range(0, 6, 2):
        page = await picker(client, owner, limit=2, offset=offset)
        assert page["total"] == 5
        walked.extend(ids_of(page))
    assert walked == sorted(ids)

    past = await picker(client, owner, limit=2, offset=10)
    assert ids_of(past) == []
    assert (past["total"], past["limit"], past["offset"]) == (5, 2, 10)


async def test_search_reads_the_doe_not_the_buck(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    # pregnant_doe names the buck "<doe tag>-BUCK".
    _doe, buck, br = await pregnant_doe(client, owner, tag="ALPHA", gestation_days=60)
    assert buck["tag_number"] == "ALPHA-BUCK"

    assert ids_of(await picker(client, owner, q="BUCK")) == []
    assert ids_of(await picker(client, owner, q="alpha")) == [br["id"]]
    assert ids_of(await picker(client, owner, q="  ALPHA  ")) == [br["id"]]
    # The count follows the filter, not the farm's whole list.
    assert (await picker(client, owner, q="BUCK"))["total"] == 0


async def test_search_by_telugu_name_and_metacharacters(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    named_doe, _buck, named = await pregnant_doe(client, owner, tag="TE-1", gestation_days=60)
    _doe, _buck, other = await pregnant_doe(client, owner, tag="TE-2", gestation_days=61)
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == named_doe["id"]).values(name="లక్ష్మి 50%"))
        await db.commit()

    assert ids_of(await picker(client, owner, q="లక్ష్")) == [named["id"]]
    assert ids_of(await picker(client, owner, q="50%")) == [named["id"]]
    assert ids_of(await picker(client, owner, q="%")) == [named["id"]]
    assert ids_of(await picker(client, owner, q="\\")) == []
    assert ids_of(await picker(client, owner, q="TE-")) == [other["id"], named["id"]]


@pytest.mark.parametrize("q", ["\x00", "TE\x00-1"])
async def test_a_nul_in_the_search_is_refused_not_a_server_error(
    client: httpx.AsyncClient, q: str
) -> None:
    owner = await owner_with_farm(client)
    response = await client.get(PICKER, params={"q": q}, headers=owner)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("params", [{"limit": "ten"}, {"offset": "1.5"}, {"limit": ""}])
async def test_non_integer_paging_is_a_422(
    client: httpx.AsyncClient, params: dict[str, str]
) -> None:
    owner = await owner_with_farm(client)
    response = await client.get(PICKER, params=params, headers=owner)
    assert response.status_code == 422, response.text


async def test_reading_the_picker_changes_nothing(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    _doe, _buck, br = await pregnant_doe(client, owner, tag="READ-ONLY", gestation_days=110)
    before = await client.get(f"/api/breeding/{br['id']}", headers=owner)
    tasks_before = await client.get("/api/tasks", headers=owner)
    for _ in range(3):
        assert ids_of(await picker(client, owner)) == [br["id"]]
    after = await client.get(f"/api/breeding/{br['id']}", headers=owner)
    tasks_after = await client.get("/api/tasks", headers=owner)
    assert before.json() == after.json()
    assert tasks_before.json() == tasks_after.json()
