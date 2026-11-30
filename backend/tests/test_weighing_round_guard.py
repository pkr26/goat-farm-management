"""duties-fu-01: a monthly weighing round cannot be closed with a bare Done.

duties-08 gave the Animal Mover animals.weight, but nothing tied closing the
monthly weighing round to weights being recorded: the round is not a
form-linked duty, so POST /api/tasks/{id}/complete answered 200 for it. On
weigh day the Mover weighed 60 growers on the platform scale, tapped Done on
the tablet, the round showed DONE and weight_records gained nothing. Doelings
never reached the 22 kg readiness line, males never reached the 24 kg sale
line, and rations kept sizing from old weights.

The generated herd round (auto_generated, WEIGHING, no animal, no purchase
batch) now completes only once the farm has at least one weight dated from
WEIGHING_EVIDENCE_LEAD_DAYS before its due date up to today. Skipping it
with a reason stays open, so a farm with a broken scale closes the round
honestly.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select, update

from app.api.tasks import WEIGHING_EVIDENCE_LEAD_DAYS, WEIGHING_NEEDS_WEIGHTS_DETAIL
from app.db import get_sessionmaker
from app.models import Farm, Task, TaskStatus, WeightRecord
from app.services.cadence import ensure_cadence_tasks
from app.utils import today

from .conftest import owner_with_farm
from .type_helpers import JsonObject, json_int, json_object, json_objects

SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)

SPEC_DETAIL = (
    "Record the weights first (animal page › Record weight), or skip this round with a reason"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def _clear_pin_limiters() -> Iterator[None]:
    from app.api.auth import worker_roster_farm_limiter
    from app.ratelimit import auth_limiter

    auth_limiter.clear()
    worker_roster_farm_limiter.clear()
    yield
    auth_limiter.clear()
    worker_roster_farm_limiter.clear()


async def _mover_tablet(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, str]:
    """The shared farm tablet: the Animal Mover signed in with his PIN."""
    farm_id = int(owner["X-Farm-Id"])
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    mover_role = next(r for r in json_objects(team.json()["roles"]) if r["code"] == "MOVER")
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Ramesh",
            "email": "ramesh-weigh@farm.in",
            "role_id": json_int(mover_role["id"]),
            "pin": "4321",
        },
        headers={**owner, "Idempotency-Key": "create-ramesh-weigh"},
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": created.json()["id"], "pin": "4321"},
    )
    assert login.status_code == 200, login.text
    return {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Farm-Id": str(farm_id),
    }


async def _grower(
    client: httpx.AsyncClient, owner: dict[str, str], tag: str, *, bucket: str = "FEMALE_KIDS"
) -> int:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": bucket,
            # Old enough that a weight dated weeks back is not before birth.
            "date_of_birth": (today() - timedelta(days=200)).isoformat(),
            "historical_import_reason": "Existing-herd test fixture",
        },
        headers=owner | {"Idempotency-Key": f"animal-{tag}"},
    )
    assert resp.status_code == 201, resp.text
    return json_int(resp.json()["id"])


async def _run_cadence(farm_id: int) -> None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await ensure_cadence_tasks(db, farm)
        await db.commit()


async def _farm_today(farm_id: int) -> date:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return today(farm.timezone)


async def _duty(client: httpx.AsyncClient, headers: dict[str, str], category: str) -> JsonObject:
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = json_object(resp.json())
    duties = json_objects(tabs["today"] + tabs["overdue"])
    return next(t for t in duties if t["category"] == category)


async def _weighing_round(client: httpx.AsyncClient, headers: dict[str, str]) -> JsonObject:
    duty = await _duty(client, headers, "WEIGHING")
    # The generated herd round, exactly as the cadence sweep issues it.
    assert duty["title_key"] == "monthly_weighing_round"
    assert duty["auto_generated"] is True
    assert duty["animal_id"] is None
    assert duty["purchase_batch_id"] is None
    assert duty["action_url"] is None
    return duty


async def _status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def _weight_rows(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(WeightRecord)
                    .where(WeightRecord.farm_id == farm_id)
                )
            ).scalar_one()
        )


async def _redate(task_id: int, due: date) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == task_id).values(due_date=due))
        await db.commit()


async def _weigh(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    animal_id: int,
    kg: float,
    on: date | None = None,
) -> None:
    body: dict[str, object] = {"weight_kg": kg}
    if on is not None:
        body["date"] = on.isoformat()
    resp = await client.post(f"/api/animals/{animal_id}/weight", json=body, headers=headers)
    assert resp.status_code == 201, resp.text


def _refused_for_missing_weights(resp: httpx.Response) -> None:
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == WEIGHING_NEEDS_WEIGHTS_DETAIL
    assert resp.json()["code"] == "LIFECYCLE_CONFLICT"


# ---------------------------------------------------------------------------
# The weigh day on the shared tablet
# ---------------------------------------------------------------------------


def test_the_refusal_sentence_and_the_evidence_window_are_the_specified_ones() -> None:
    assert WEIGHING_NEEDS_WEIGHTS_DETAIL == SPEC_DETAIL
    assert WEIGHING_EVIDENCE_LEAD_DAYS == 7


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_a_bare_done_without_weights_is_refused_and_the_round_stays_open(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    await _grower(client, owner, "NZB-201")
    await _run_cadence(farm_id)
    duty = await _weighing_round(client, tablet)
    assert duty["assigned_role_name"] == "Animal Mover"

    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=tablet)

    _refused_for_missing_weights(done)
    assert await _status(json_int(duty["id"])) == TaskStatus.PENDING.value
    assert await _weight_rows(farm_id) == 0
    # The owner's bare Done is refused the same way: the rule is about the
    # data, not the role.
    owner_done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=owner)
    _refused_for_missing_weights(owner_done)
    assert await _status(json_int(duty["id"])) == TaskStatus.PENDING.value


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_the_round_closes_once_a_weight_is_recorded_today(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    grower = await _grower(client, owner, "NZB-202")
    await _run_cadence(farm_id)
    duty = await _weighing_round(client, tablet)
    refused = await client.post(f"/api/tasks/{duty['id']}/complete", headers=tablet)
    _refused_for_missing_weights(refused)

    await _weigh(client, tablet, grower, 18.4)  # dated today by default
    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=tablet)

    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value
    assert await _status(json_int(duty["id"])) == TaskStatus.DONE.value


async def test_a_weight_counts_from_seven_days_before_the_due_date(
    client: httpx.AsyncClient,
) -> None:
    """The window is anchored on the round's due date, not on today: an
    overdue round (due 10 days ago) takes a weight from 17 days ago but not
    from 18, and a weight recorded after its due date counts too."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-203")
    await _run_cadence(farm_id)
    duty = await _weighing_round(client, owner)
    due = await _farm_today(farm_id) - timedelta(days=10)
    await _redate(json_int(duty["id"]), due)

    await _weigh(client, owner, grower, 16.0, on=due - timedelta(days=8))
    too_early = await client.post(f"/api/tasks/{duty['id']}/complete", headers=owner)
    _refused_for_missing_weights(too_early)
    assert await _status(json_int(duty["id"])) == TaskStatus.PENDING.value

    await _weigh(client, owner, grower, 16.5, on=due - timedelta(days=7))
    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value


async def test_a_weight_recorded_after_an_overdue_rounds_due_date_counts(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-204")
    await _run_cadence(farm_id)
    duty = await _weighing_round(client, owner)
    due = await _farm_today(farm_id) - timedelta(days=10)
    await _redate(json_int(duty["id"]), due)

    await _weigh(client, owner, grower, 17.0, on=due + timedelta(days=4))
    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=owner)
    assert done.status_code == 200, done.text


async def test_another_farms_weights_do_not_close_this_farms_round(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client)
    farm_a = int(owner_a["X-Farm-Id"])
    await _grower(client, owner_a, "NZB-301")
    await _run_cadence(farm_a)
    duty = await _weighing_round(client, owner_a)

    # A second owner's farm weighs its whole pen today.
    owner_b = await owner_with_farm(client, email="other-owner@farm.in", farm_name="Bodhan Farm")
    for index in range(3):
        animal = await _grower(client, owner_b, f"BDN-{index}")
        await _weigh(client, owner_b, animal, 20.0 + index)
    assert await _weight_rows(int(owner_b["X-Farm-Id"])) == 3
    assert await _weight_rows(farm_a) == 0

    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=owner_a)
    _refused_for_missing_weights(done)
    assert await _status(json_int(duty["id"])) == TaskStatus.PENDING.value


async def test_the_same_owner_cannot_close_one_farms_round_with_another_farms_weights(
    client: httpx.AsyncClient,
) -> None:
    """Tenancy is the farm, not the account: one owner running two farms."""
    owner_a = await owner_with_farm(client, email="two-farms@farm.in")
    farm_a = int(owner_a["X-Farm-Id"])
    await _grower(client, owner_a, "NZB-401")
    await _run_cadence(farm_a)
    duty = await _weighing_round(client, owner_a)
    second = await client.post(
        "/api/auth/farms",
        json={"name": "Armoor Farm"},
        headers={k: v for k, v in owner_a.items() if k != "X-Farm-Id"},
    )
    assert second.status_code == 201, second.text
    owner_b = owner_a | {"X-Farm-Id": str(second.json()["id"])}
    animal = await _grower(client, owner_b, "ARM-1")
    await _weigh(client, owner_b, animal, 21.0)

    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=owner_a)
    _refused_for_missing_weights(done)


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_a_round_that_cannot_be_weighed_is_skipped_with_a_reason(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet = await _mover_tablet(client, owner)
    await _grower(client, owner, "NZB-501")
    await _run_cadence(farm_id)
    duty = await _weighing_round(client, tablet)
    _refused_for_missing_weights(
        await client.post(f"/api/tasks/{duty['id']}/complete", headers=tablet)
    )

    skipped = await client.post(
        f"/api/tasks/{duty['id']}/skip",
        json={"reason": "Platform scale broken; weigh after repair"},
        headers=tablet,
    )

    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == TaskStatus.SKIPPED.value
    assert skipped.json()["skip_reason"] == "Platform scale broken; weigh after repair"
    assert await _status(json_int(duty["id"])) == TaskStatus.SKIPPED.value
    assert await _weight_rows(farm_id) == 0


async def test_other_interval_rounds_still_close_with_a_bare_done(
    client: httpx.AsyncClient,
) -> None:
    """Only the weighing round is bound to weights: the hoof-trimming round
    the same sweep issues records no data and still completes as before."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _grower(client, owner, "NZB-601")
    await _run_cadence(farm_id)
    hoof = await _duty(client, owner, "HOOF_TRIMMING")
    assert hoof["auto_generated"] is True

    done = await client.post(f"/api/tasks/{hoof['id']}/complete", headers=owner)
    assert done.status_code == 200, done.text


async def test_the_not_yet_due_fence_still_answers_first(client: httpx.AsyncClient) -> None:
    """A future round is refused as not due, not as missing weights: the
    weighing guard sits after the due-date fence."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _grower(client, owner, "NZB-701")
    await _run_cadence(farm_id)
    duty = await _weighing_round(client, owner)
    await _redate(json_int(duty["id"]), await _farm_today(farm_id) + timedelta(days=3))

    done = await client.post(f"/api/tasks/{duty['id']}/complete", headers=owner)
    assert done.status_code == 409, done.text
    assert done.json()["detail"] == "This duty is not due yet"


async def test_a_refused_done_is_not_replayed_after_the_weights_arrive(
    client: httpx.AsyncClient,
) -> None:
    """The tablet keeps one Idempotency-Key per logical action. A refused
    Done is a settled answer for that key; once the weights are recorded a
    NEW Done (a new key) closes the round."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _grower(client, owner, "NZB-801")
    await _run_cadence(farm_id)
    duty = await _weighing_round(client, owner)
    first = await client.post(
        f"/api/tasks/{duty['id']}/complete",
        headers=owner | {"Idempotency-Key": "weigh-done-1"},
    )
    _refused_for_missing_weights(first)

    await _weigh(client, owner, grower, 19.0)
    second = await client.post(
        f"/api/tasks/{duty['id']}/complete",
        headers=owner | {"Idempotency-Key": "weigh-done-2"},
    )
    assert second.status_code == 200, second.text


def test_the_refusal_sentence_is_pinned_for_the_frontend() -> None:
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text()
    assert f'"{WEIGHING_NEEDS_WEIGHTS_DETAIL}"' in source


def test_the_field_workflows_explain_weigh_day() -> None:
    doc = Path(__file__).resolve().parent.parent.parent / "docs" / "field-workflows.md"
    if not doc.exists():  # backend-only checkout
        pytest.skip("docs/field-workflows.md not present")
    source = doc.read_text(encoding="utf-8")
    start = source.index("## Monthly weigh day")
    end = source.index("\n## ", start + 1)
    flat = " ".join(source[start:end].split())
    assert "before the morning feed" in flat
    assert '"Record weight"' in flat
    assert "Record each weight before closing the round" in flat
    assert f"{WEIGHING_EVIDENCE_LEAD_DAYS} days before the round's date up to today" in flat
    assert "skip it with a reason" in flat
    # The tablet board cannot record weights yet: a manager closes the round.
    assert "ask a manager to record them and close the round" in flat
    assert '"Weigh a pen" (UI-015)' in flat
