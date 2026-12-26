"""health-04 independent verification (fe-health-screening-1), API level.

health-04 is a frontend fix: Enter in the herd-round reason field must run
the cohort exclusion instead of submitting the immutable record write. These
tests pin the server contract that fix relies on, through the real API:

* After G-004 is excluded, a record that still carries the pre-exclusion
  reviewed set [G-003, G-004] is refused and writes nothing, and a fresh
  review lists only G-003, so recording it doses G-003 alone.
* The exclusion the Enter key now sends is safe to repeat: the same
  operator re-sending the same reason is a no-op, never a second row.
* The exclusion endpoint stays tenant-scoped and gated on health.manage,
  so moving the action onto a key press widens nobody's reach.

Business dates follow the seeded duty: the round is due ``today()`` and every
dose is recorded on that same day.
"""

import httpx
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import HealthEvent, HealthRoundCoverage, HealthRoundExclusion, Task
from app.utils import today

from .conftest import owner_with_farm, provisioned_worker_login
from .test_animals_extended import make_animal
from .test_health_safety import _seed_herd_round_task
from .test_tasks_extended import WORKER_PW, add_worker, make_custom_role
from .type_helpers import Headers, json_int, json_object, json_objects

PPR_ROUND = "PPR vaccination round — all animals"
SICK = "Sick - vet deferred"


async def _herd(client: httpx.AsyncClient, headers: Headers) -> tuple[int, int, int]:
    """The finding's cohort: G-003 and G-004 in Breeding, a snapshotted PPR round.

    herd-round-deferrals-and-spacing re-baseline: bucks, since a doe in
    BREEDING may be in kid and the one deferral rule leaves her out of PPR
    until her service, scan or kidding is recorded (the round would close)."""
    g3 = json_int(
        (await make_animal(client, headers, tag="G-003", sex="M", bucket="BREEDING"))["id"]
    )
    g4 = json_int(
        (await make_animal(client, headers, tag="G-004", sex="M", bucket="BREEDING"))["id"]
    )
    task_id = await _seed_herd_round_task(headers, PPR_ROUND)
    return g3, g4, task_id


async def _preview(client: httpx.AsyncClient, headers: Headers, task_id: int) -> list[int]:
    response = await client.post(
        "/api/health/events/preview",
        headers=headers,
        json={
            "scope": "bucket",
            "bucket": "BREEDING",
            "task_id": task_id,
            "round_component": "PPR",
        },
    )
    assert response.status_code == 200, response.text
    return [json_int(value) for value in response.json()["target_animal_ids"]]


async def _record(
    client: httpx.AsyncClient, headers: Headers, task_id: int, expected: list[int]
) -> httpx.Response:
    """The body the health form sends for a reviewed herd-round dose."""
    return await client.post(
        "/api/health/events",
        headers=headers,
        json={
            "scope": "bucket",
            "bucket": "BREEDING",
            "task_id": task_id,
            "expected_animal_ids": expected,
            "type": "VACCINE",
            "product_name": "Raksha PPR",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "date": today().isoformat(),
        },
    )


async def _exclude(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_ids: list[int], reason: str
) -> httpx.Response:
    return await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        headers=headers,
        json={"animal_ids": animal_ids, "reason": reason},
    )


async def _ppr_events(animal_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(
                select(func.count())
                .select_from(HealthEvent)
                .where(HealthEvent.animal_id == animal_id, HealthEvent.type == "VACCINE")
            )
            or 0
        )


async def _exclusion_rows(task_id: int) -> list[tuple[int, str]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundExclusion.animal_id, HealthRoundExclusion.reason)
                .where(HealthRoundExclusion.task_id == task_id)
                .order_by(HealthRoundExclusion.animal_id)
            )
        ).all()
        return [(int(animal_id), str(reason)) for animal_id, reason in rows]


async def _covered(task_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return sorted(
            int(animal_id)
            for animal_id in (
                await db.execute(
                    select(HealthRoundCoverage.animal_id).where(
                        HealthRoundCoverage.task_id == task_id
                    )
                )
            ).scalars()
        )


async def _task_status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def test_excluded_goat_is_never_dosed_by_the_stale_review_and_a_fresh_review_doses_the_rest(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="h04-flow@farm.in")
    g3, g4, task_id = await _herd(client, headers)
    reviewed = await _preview(client, headers, task_id)
    assert reviewed == [g3, g4]

    # The Enter key now sends the exclusion instead of the record.
    excluded = await _exclude(client, headers, task_id, [g4], SICK)
    assert excluded.status_code == 200, excluded.text
    body = json_object(excluded.json())
    assert body["task_status"] == "PENDING"
    assert body["excluded_targets"] == 1
    by_id = {json_int(row["animal_id"]): row for row in json_objects(body["targets"])}
    assert by_id[g4]["exclusion_reason"] == SICK
    assert by_id[g3]["exclusion_reason"] is None

    # A client still holding the pre-exclusion "Confirm for 2" is refused
    # whole: no event for either goat, no coverage, the round stays open.
    stale = await _record(client, headers, task_id, reviewed)
    assert stale.status_code == 409, stale.text
    assert await _ppr_events(g3) == 0
    assert await _ppr_events(g4) == 0
    assert await _covered(task_id) == []
    assert await _task_status(task_id) == "PENDING"

    # The fresh review the form now forces lists G-003 only.
    fresh = await _preview(client, headers, task_id)
    assert fresh == [g3]
    recorded = await _record(client, headers, task_id, fresh)
    assert recorded.status_code == 201, recorded.text
    events = json_objects(recorded.json())
    assert [json_int(event["animal_id"]) for event in events] == [g3]
    assert await _ppr_events(g3) == 1
    assert await _ppr_events(g4) == 0
    assert await _covered(task_id) == [g3]
    # Every remaining target is covered or excluded, so the round closes,
    # and the excluded goat's reason is kept, not overwritten.
    assert await _task_status(task_id) == "DONE"
    assert await _exclusion_rows(task_id) == [(g4, SICK)]

    # A closed round refuses further cohort edits; nothing changes.
    late = await _exclude(client, headers, task_id, [g3], "Too late")
    assert late.status_code == 409, late.text
    assert await _exclusion_rows(task_id) == [(g4, SICK)]


async def test_a_repeated_exclusion_from_a_second_enter_is_a_no_op(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client, email="h04-repeat@farm.in")
    g3, g4, task_id = await _herd(client, headers)
    first = await _exclude(client, headers, task_id, [g4], SICK)
    assert first.status_code == 200, first.text
    again = await _exclude(client, headers, task_id, [g4], SICK)
    assert again.status_code == 200, again.text
    assert json_object(again.json())["excluded_targets"] == 1
    assert await _exclusion_rows(task_id) == [(g4, SICK)]
    # A different reason for the same goat is a conflict, not a silent rewrite.
    other = await _exclude(client, headers, task_id, [g4], "Lame")
    assert other.status_code == 409, other.text
    assert await _exclusion_rows(task_id) == [(g4, SICK)]
    assert await _preview(client, headers, task_id) == [g3]


async def test_exclusion_stays_tenant_scoped_and_needs_health_manage(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="h04-owner@farm.in")
    g3, g4, task_id = await _herd(client, owner)

    # Another farm's owner cannot reach this farm's round or its goats.
    stranger = await owner_with_farm(client, email="h04-stranger@farm.in", farm_name="Bodhan Farm")
    foreign = await _exclude(client, stranger, task_id, [g4], SICK)
    assert foreign.status_code == 404, foreign.text

    # A viewer can read the round but cannot change its cohort.
    role_id = await make_custom_role(client, owner, "Health viewer", ["health.view"])
    await add_worker(client, owner, role_id, "h04-viewer@farm.in", "Viewer")
    viewer_bearer, _ = await provisioned_worker_login(client, "h04-viewer@farm.in", WORKER_PW)
    viewer = viewer_bearer | {"X-Farm-Id": owner["X-Farm-Id"]}
    read = await client.get(f"/api/health/rounds/{task_id}", headers=viewer)
    assert read.status_code == 200, read.text
    denied = await _exclude(client, viewer, task_id, [g4], SICK)
    assert denied.status_code == 403, denied.text

    assert await _exclusion_rows(task_id) == []
    assert await _preview(client, owner, task_id) == [g3, g4]
