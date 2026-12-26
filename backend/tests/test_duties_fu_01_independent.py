"""Independent verification of duties-fu-01 (round 1).

The monthly weighing round must not close with a bare Done while the farm has
no weight recorded for it. These tests come at the guard from angles the
implementer's suite does not, on a pinned farm calendar (a June weigh day in
Nizamabad) so every window edge is exact:

* the whole weigh day on the shared tablet: a refused Done has no side
  effects, the cadence sweep does not duplicate the open round however often
  it runs, and the Mover's own weights then close it under his name;
* every edge of the evidence window on an overdue round, including a weight
  dated after the farm's today;
* the tablet outbox's retry of the SAME Idempotency-Key once weights exist;
* a round left open past its month next to the next month's round;
* the duties that must keep closing with a bare Done (FAMACHA, spraying,
  hoof trimming, disinfection, animal-linked weighing rows; since duties-fu-03
  a legacy manual herd-level weighing row is guarded like the round);
* skip on the tablet with its Telugu canned reason, and the blank-reason
  refusal;
* assignment answering before the weights rule, and the handover the docs
  rely on (another role records the weigh sheet, the Mover taps Done);
* tenancy with the farm's own stale weight beside another farm's fresh ones.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app.api.tasks import WEIGHING_EVIDENCE_LEAD_DAYS, WEIGHING_NEEDS_WEIGHTS_DETAIL
from app.db import get_sessionmaker
from app.models import Farm, Task, TaskCategory, TaskStatus, WeightRecord
from app.services.cadence import ensure_cadence_tasks

from .conftest import owner_with_farm, provisioned_worker_login
from .type_helpers import JsonObject, json_int, json_object, json_objects

# A hot-season weigh day; the farm's business date is pinned to it (and moved
# explicitly) so the window edges never depend on the wall clock.
WEIGH_DAY = date(2026, 6, 15)
GROWER_DOB = date(2025, 12, 1)
WORKER_PW = "workerpass123"
# The worker tablet's canned skip reason in Telugu (te.ts worker.skipReason):
# the tablet sends it, the worker types nothing.
TABLET_SKIP_REASON_TE = "టాబ్లెట్‌లో దాటవేశారు"

_PINNED_TODAY_TARGETS = (
    "app.api.tasks.today",
    "app.api.animals.today",
    "app.services.chronology.today",
    "app.services.cadence.today",
    "app.services.tasks.today",
)


@dataclass
class FarmClock:
    day: date


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FarmClock:
    pinned = FarmClock(WEIGH_DAY)

    def _today(*_args: object, **_kwargs: object) -> date:
        return pinned.day

    for target in _PINNED_TODAY_TARGETS:
        monkeypatch.setattr(target, _today)
    return pinned


@pytest.fixture
def _clear_pin_limiters() -> Iterator[None]:
    from app.api.auth import worker_roster_farm_limiter
    from app.ratelimit import auth_limiter

    auth_limiter.clear()
    worker_roster_farm_limiter.clear()
    yield
    auth_limiter.clear()
    worker_roster_farm_limiter.clear()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _role_id(client: httpx.AsyncClient, owner: dict[str, str], code: str) -> int:
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    return json_int(next(r["id"] for r in json_objects(team.json()["roles"]) if r["code"] == code))


async def _mover_tablet(
    client: httpx.AsyncClient, owner: dict[str, str]
) -> tuple[dict[str, str], int]:
    """The shared tablet with the Animal Mover signed in by PIN; (headers, user id)."""
    farm_id = int(owner["X-Farm-Id"])
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Srinu",
            "email": "srinu-mover@farm.in",
            "role_id": await _role_id(client, owner, "MOVER"),
            "pin": "2468",
        },
        headers={**owner, "Idempotency-Key": "create-srinu-mover"},
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": created.json()["id"], "pin": "2468"},
    )
    assert login.status_code == 200, login.text
    tablet = {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Farm-Id": str(farm_id),
    }
    me = await client.get("/api/auth/me", headers=tablet)
    assert me.status_code == 200, me.text
    return tablet, json_int(me.json()["id"])


async def _password_worker(
    client: httpx.AsyncClient, owner: dict[str, str], code: str, email: str
) -> dict[str, str]:
    created = await client.post(
        "/api/team/workers",
        json={
            "name": code.title(),
            "email": email,
            "password": WORKER_PW,
            "role_id": await _role_id(client, owner, code),
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    headers, _ = await provisioned_worker_login(client, email, WORKER_PW)
    return headers | {"X-Farm-Id": owner["X-Farm-Id"]}


async def _animal(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    tag: str,
    *,
    bucket: str = "FEMALE_KIDS",
    sex: str = "F",
) -> int:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            "current_bucket": bucket,
            "date_of_birth": GROWER_DOB.isoformat(),
            "historical_import_reason": "Existing-herd test fixture",
        },
        headers=owner | {"Idempotency-Key": f"animal-{tag}"},
    )
    assert resp.status_code == 201, resp.text
    return json_int(resp.json()["id"])


async def _sweep(farm_id: int) -> None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await ensure_cadence_tasks(db, farm)
        await db.commit()


async def _rounds(farm_id: int, category: str = TaskCategory.WEIGHING.value) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.category == category)
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def _the_round(farm_id: int, category: str = TaskCategory.WEIGHING.value) -> Task:
    rounds = await _rounds(farm_id, category)
    assert len(rounds) == 1, [(r.id, r.due_date, r.status) for r in rounds]
    return rounds[0]


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def _task_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count()).select_from(Task).where(Task.farm_id == farm_id)
                )
            ).scalar_one()
        )


async def _weight_count(farm_id: int) -> int:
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


async def _weigh(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    animal_id: int,
    kg: float,
    on: date | None = None,
) -> JsonObject:
    body: dict[str, object] = {"weight_kg": kg}
    if on is not None:
        body["date"] = on.isoformat()
    resp = await client.post(f"/api/animals/{animal_id}/weight", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def _insert_weight(farm_id: int, animal_id: int, on: date, kg: float) -> None:
    """A weight row the API could never write (e.g. dated after the farm's today)."""
    async with get_sessionmaker()() as db:
        db.add(WeightRecord(farm_id=farm_id, animal_id=animal_id, date=on, weight_kg=kg))
        await db.commit()


async def _insert_task(
    farm_id: int,
    *,
    category: str,
    due: date,
    auto_generated: bool,
    animal_id: int | None = None,
) -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="Weigh this one",
            title_args={},
            due_date=due,
            category=category,
            auto_generated=auto_generated,
            animal_id=animal_id,
        )
        db.add(task)
        await db.commit()
        return task.id


async def _board(client: httpx.AsyncClient, headers: dict[str, str]) -> list[JsonObject]:
    resp = await client.get("/api/tasks", params={"view": "worker"}, headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = json_object(resp.json())
    return json_objects(tabs["today"] + tabs["overdue"])


def _assert_needs_weights(resp: httpx.Response) -> None:
    assert resp.status_code == 409, resp.text
    body = json_object(resp.json())
    assert body["detail"] == WEIGHING_NEEDS_WEIGHTS_DETAIL
    assert body["code"] == "LIFECYCLE_CONFLICT"


def _assert_untouched(task: Task) -> None:
    assert task.status == TaskStatus.PENDING.value
    assert task.completed_by_id is None
    assert task.completed_at is None
    assert task.skipped_by_id is None
    assert task.skip_reason is None


# ---------------------------------------------------------------------------
# The weigh day on the shared tablet
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_weigh_day_on_the_tablet_refuses_a_bare_done_then_closes_on_the_movers_weights(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet, mover_id = await _mover_tablet(client, owner)
    doeling = await _animal(client, owner, "NZB-D1")
    male = await _animal(client, owner, "NZB-M1", bucket="MALE_KIDS", sex="M")
    await _animal(client, owner, "NZB-F1", bucket="FOUNDATION")
    await _sweep(farm_id)
    weighing = await _the_round(farm_id)
    assert weighing.title_key == "monthly_weighing_round"
    assert weighing.due_date == WEIGH_DAY
    on_board = [d for d in await _board(client, tablet) if d["id"] == weighing.id]
    assert len(on_board) == 1 and on_board[0]["assigned_role_name"] == "Animal Mover"
    tasks_before = await _task_count(farm_id)

    # The Mover weighed on the platform scale but taps Done before recording.
    refused = await client.post(
        f"/api/tasks/{weighing.id}/complete",
        headers=tablet | {"Idempotency-Key": "tablet-done-1"},
    )
    _assert_needs_weights(refused)
    _assert_untouched(await _task(weighing.id))
    assert await _weight_count(farm_id) == 0
    assert await _task_count(farm_id) == tasks_before  # nothing spawned by the refusal
    # The round is still on the tablet's board, still today's work.
    assert [d["status"] for d in await _board(client, tablet) if d["id"] == weighing.id] == [
        "PENDING"
    ]

    # The background sweep runs every few minutes: an open, refused round is
    # not re-issued beside itself.
    for _ in range(3):
        await _sweep(farm_id)
    assert [r.id for r in await _rounds(farm_id)] == [weighing.id]

    await _weigh(client, tablet, doeling, 19.6)
    await _weigh(client, tablet, male, 22.8)
    done = await client.post(
        f"/api/tasks/{weighing.id}/complete",
        headers=tablet | {"Idempotency-Key": "tablet-done-2"},
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == TaskStatus.DONE.value
    closed = await _task(weighing.id)
    assert closed.status == TaskStatus.DONE.value
    assert closed.completed_by_id == mover_id
    assert await _weight_count(farm_id) == 2

    # Closed today: the next sweeps do not issue another round this month.
    await _sweep(farm_id)
    await _sweep(farm_id)
    assert [r.id for r in await _rounds(farm_id)] == [weighing.id]


# ---------------------------------------------------------------------------
# The evidence window: due - 7 days through the farm's today
# ---------------------------------------------------------------------------

OVERDUE_BY = 5


@pytest.mark.parametrize(
    ("offset_from_due", "closes"),
    [
        pytest.param(-(WEIGHING_EVIDENCE_LEAD_DAYS + 1), False, id="due-8-too-early"),
        pytest.param(-WEIGHING_EVIDENCE_LEAD_DAYS, True, id="due-7-first-day-in"),
        pytest.param(0, True, id="on-the-due-date"),
        pytest.param(OVERDUE_BY, True, id="today-on-an-overdue-round"),
        pytest.param(OVERDUE_BY + 1, False, id="after-the-farms-today"),
    ],
)
async def test_the_evidence_window_on_an_overdue_round(
    client: httpx.AsyncClient, clock: FarmClock, offset_from_due: int, closes: bool
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _animal(client, owner, "NZB-W1")
    await _sweep(farm_id)
    weighing = await _the_round(farm_id)
    assert weighing.due_date == WEIGH_DAY
    clock.day = WEIGH_DAY + timedelta(days=OVERDUE_BY)  # the round is now 5 days overdue

    weighed_on = WEIGH_DAY + timedelta(days=offset_from_due)
    if weighed_on <= clock.day:
        await _weigh(client, owner, grower, 18.0, on=weighed_on)
    else:
        # The API refuses a future weight; a row dated after today (clock skew,
        # an import) must still not count.
        await _insert_weight(farm_id, grower, weighed_on, 18.0)
    assert await _weight_count(farm_id) == 1

    resp = await client.post(f"/api/tasks/{weighing.id}/complete", headers=owner)

    if closes:
        assert resp.status_code == 200, resp.text
        assert (await _task(weighing.id)).status == TaskStatus.DONE.value
    else:
        _assert_needs_weights(resp)
        _assert_untouched(await _task(weighing.id))


async def test_the_lead_days_take_a_weigh_day_just_before_the_sweep_issued_the_round(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    """A farm that weighed three days before the round appeared closes it on
    the day it appears: the lead runs back from the due date, not from the
    moment the round was created."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _animal(client, owner, "NZB-L1")
    clock.day = WEIGH_DAY - timedelta(days=3)
    await _weigh(client, owner, grower, 17.2)  # dated by default: the farm's today
    clock.day = WEIGH_DAY
    await _sweep(farm_id)
    weighing = await _the_round(farm_id)
    assert weighing.due_date == WEIGH_DAY

    done = await client.post(f"/api/tasks/{weighing.id}/complete", headers=owner)
    assert done.status_code == 200, done.text


# ---------------------------------------------------------------------------
# Repeat runs: the outbox's retry and a round left open past its month
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_the_outbox_retry_of_a_refused_key_closes_once_the_weights_exist(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    """A refusal is not stored against its Idempotency-Key: the same key sent
    again after the weights are recorded performs the close, and replays of
    that success stay one close."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet, mover_id = await _mover_tablet(client, owner)
    grower = await _animal(client, owner, "NZB-K1")
    await _sweep(farm_id)
    weighing = await _the_round(farm_id)
    keyed = tablet | {"Idempotency-Key": "outbox-weigh-done"}

    _assert_needs_weights(await client.post(f"/api/tasks/{weighing.id}/complete", headers=keyed))
    _assert_needs_weights(await client.post(f"/api/tasks/{weighing.id}/complete", headers=keyed))
    _assert_untouched(await _task(weighing.id))

    await _weigh(client, tablet, grower, 20.4)
    first = await client.post(f"/api/tasks/{weighing.id}/complete", headers=keyed)
    assert first.status_code == 200, first.text
    replay = await client.post(f"/api/tasks/{weighing.id}/complete", headers=keyed)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    closed = await _task(weighing.id)
    assert closed.status == TaskStatus.DONE.value and closed.completed_by_id == mover_id

    # A fresh tap (new key) on the closed round is the ordinary "not pending".
    again = await client.post(
        f"/api/tasks/{weighing.id}/complete", headers=tablet | {"Idempotency-Key": "other"}
    )
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == "Task is not pending"


async def test_a_round_left_open_past_its_month_and_the_next_round_close_on_one_weigh_day(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _animal(client, owner, "NZB-O1")
    await _sweep(farm_id)
    june = await _the_round(farm_id)
    _assert_needs_weights(await client.post(f"/api/tasks/{june.id}/complete", headers=owner))

    # Nobody weighed in June; a month later the sweep issues July's round.
    clock.day = WEIGH_DAY + timedelta(days=31)
    await _sweep(farm_id)
    await _sweep(farm_id)
    rounds = await _rounds(farm_id)
    assert [(r.id, r.due_date) for r in rounds] == [
        (june.id, WEIGH_DAY),
        (rounds[1].id, clock.day),
    ]
    july = rounds[1]
    for task_id in (june.id, july.id):
        _assert_needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))
        _assert_untouched(await _task(task_id))

    await _weigh(client, owner, grower, 21.5)
    for task_id in (july.id, june.id):
        resp = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
        assert resp.status_code == 200, resp.text
    assert {r.status for r in await _rounds(farm_id)} == {TaskStatus.DONE.value}


# ---------------------------------------------------------------------------
# Neighbouring duties keep their bare Done
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "category",
    [
        TaskCategory.FAMACHA.value,
        TaskCategory.SPRAYING.value,
        TaskCategory.HOOF_TRIMMING.value,
        TaskCategory.DISINFECTION.value,
    ],
)
async def test_the_other_interval_rounds_of_the_same_sweep_close_with_a_bare_done(
    client: httpx.AsyncClient, clock: FarmClock, category: str
) -> None:
    # health-08-worm-checks: the 15 June sweep issues the June worm check,
    # which is that fortnight's FAMACHA scoring, and the external-parasite
    # check comes in February and October only; those two are swept on a
    # day that issues them.
    clock.day = {
        TaskCategory.FAMACHA.value: date(2026, 7, 15),
        TaskCategory.SPRAYING.value: date(2026, 10, 1),
    }.get(category, WEIGH_DAY)
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _animal(client, owner, "NZB-N1", bucket="FOUNDATION")
    await _sweep(farm_id)
    duty = await _the_round(farm_id, category)
    assert duty.auto_generated and duty.animal_id is None and duty.purchase_batch_id is None

    done = await client.post(f"/api/tasks/{duty.id}/complete", headers=owner)

    assert done.status_code == 200, done.text
    assert await _weight_count(farm_id) == 0
    # The weighing round of the same sweep is still bound to weights.
    _assert_needs_weights(
        await client.post(f"/api/tasks/{(await _the_round(farm_id)).id}/complete", headers=owner)
    )


@pytest.mark.parametrize(
    "shape",
    ["legacy-manual-weighing-duty-for-one-animal", "generated-weighing-duty-for-one-animal"],
)
async def test_weighing_rows_that_are_not_the_herd_round_keep_their_bare_done(
    client: httpx.AsyncClient, clock: FarmClock, shape: str
) -> None:
    """Only a herd-level weighing duty (no animal, no batch) is guarded: one
    linked to an animal keeps its bare Done, manual or generated."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _animal(client, owner, "NZB-S1")
    task_id = await _insert_task(
        farm_id,
        category=TaskCategory.WEIGHING.value,
        due=WEIGH_DAY,
        auto_generated=shape.startswith("generated"),
        animal_id=grower,
    )

    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)

    assert done.status_code == 200, done.text
    assert (await _task(task_id)).status == TaskStatus.DONE.value


async def test_a_legacy_manual_herd_weighing_row_is_guarded_too(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    """duties-fu-03 (re-baselined from duties-fu-01's bare-Done case): a
    manual herd-level WEIGHING duty records weights just like the generated
    round, so it too waits for a weight in its window."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _animal(client, owner, "NZB-S2")
    task_id = await _insert_task(
        farm_id, category=TaskCategory.WEIGHING.value, due=WEIGH_DAY, auto_generated=False
    )
    _assert_needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))
    _assert_untouched(await _task(task_id))

    await _weigh(client, owner, grower, 18.2)
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert (await _task(task_id)).status == TaskStatus.DONE.value


async def test_a_generated_herd_weighing_row_outside_the_sweep_is_guarded_too(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    """The guard is the row's shape, not its title: a generated herd-level
    WEIGHING duty with another title (an older release's wording) is bound to
    weights as well."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grower = await _animal(client, owner, "NZB-G1")
    task_id = await _insert_task(
        farm_id, category=TaskCategory.WEIGHING.value, due=WEIGH_DAY, auto_generated=True
    )
    _assert_needs_weights(await client.post(f"/api/tasks/{task_id}/complete", headers=owner))
    await _weigh(client, owner, grower, 18.9)
    done = await client.post(f"/api/tasks/{task_id}/complete", headers=owner)
    assert done.status_code == 200, done.text


# ---------------------------------------------------------------------------
# Skip stays the honest close
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_skip_on_the_tablet_with_its_telugu_reason_closes_the_round_honestly(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet, mover_id = await _mover_tablet(client, owner)
    await _animal(client, owner, "NZB-K2")
    await _sweep(farm_id)
    weighing = await _the_round(farm_id)
    _assert_needs_weights(await client.post(f"/api/tasks/{weighing.id}/complete", headers=tablet))

    blank = await client.post(
        f"/api/tasks/{weighing.id}/skip", json={"reason": "   "}, headers=tablet
    )
    assert blank.status_code == 422, blank.text
    _assert_untouched(await _task(weighing.id))

    skipped = await client.post(
        f"/api/tasks/{weighing.id}/skip",
        json={"reason": TABLET_SKIP_REASON_TE},
        headers=tablet | {"Idempotency-Key": "tablet-skip-1"},
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == TaskStatus.SKIPPED.value
    row = await _task(weighing.id)
    assert row.status == TaskStatus.SKIPPED.value
    assert row.skip_reason == TABLET_SKIP_REASON_TE
    assert row.skipped_by_id == mover_id
    assert row.completed_by_id is None
    assert await _weight_count(farm_id) == 0

    # A Done after the skip is the ordinary "not pending", never a DONE.
    late = await client.post(f"/api/tasks/{weighing.id}/complete", headers=tablet)
    assert late.status_code == 409, late.text
    assert late.json()["detail"] == "Task is not pending"
    # The skipped round is this month's record: the sweep does not re-issue it.
    await _sweep(farm_id)
    assert [r.id for r in await _rounds(farm_id)] == [weighing.id]


# ---------------------------------------------------------------------------
# Who may close it, and the documented handover
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_clear_pin_limiters")
async def test_assignment_answers_before_the_weights_rule_and_the_tablet_closes_after_handover(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    """The Feeder is told the duty is not his, not to go and weigh. The weigh
    sheet's numbers can be recorded by a Farm Manager on the web app; the
    Mover's round is then closed by the Mover's Done on the tablet."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    tablet, mover_id = await _mover_tablet(client, owner)
    feeder = await _password_worker(client, owner, "FEEDER", "feeder-fu01@farm.in")
    manager = await _password_worker(client, owner, "MANAGER", "manager-fu01@farm.in")
    doeling = await _animal(client, owner, "NZB-H1")
    male = await _animal(client, owner, "NZB-H2", bucket="MALE_KIDS", sex="M")
    await _sweep(farm_id)
    weighing = await _the_round(farm_id)

    not_his = await client.post(f"/api/tasks/{weighing.id}/complete", headers=feeder)
    assert not_his.status_code == 403, not_his.text
    assert not_his.json()["detail"] == "This duty is not assigned to you"
    # The Feeder must not set the weights his rations are sized from.
    feeder_weight = await client.post(
        f"/api/animals/{doeling}/weight", json={"weight_kg": 19.0}, headers=feeder
    )
    assert feeder_weight.status_code == 403, feeder_weight.text
    _assert_untouched(await _task(weighing.id))

    # The weigh sheet goes to the Farm Manager, who records it.
    await _weigh(client, manager, doeling, 19.0)
    await _weigh(client, manager, male, 23.1)
    # The round is the Mover's: it is not on the manager's own board.
    assert weighing.id not in [d["id"] for d in await _board(client, manager)]

    done = await client.post(f"/api/tasks/{weighing.id}/complete", headers=tablet)
    assert done.status_code == 200, done.text
    closed = await _task(weighing.id)
    assert closed.status == TaskStatus.DONE.value and closed.completed_by_id == mover_id


# ---------------------------------------------------------------------------
# Tenancy
# ---------------------------------------------------------------------------


async def test_a_stale_own_weight_and_another_farms_fresh_weights_do_not_close_the_round(
    client: httpx.AsyncClient, clock: FarmClock
) -> None:
    owner_a = await owner_with_farm(client, email="nizamabad@farm.in", farm_name="Nizamabad")
    farm_a = int(owner_a["X-Farm-Id"])
    grower_a = await _animal(client, owner_a, "NZB-T1")
    # Last month's weigh day: outside this round's window.
    await _weigh(client, owner_a, grower_a, 16.1, on=WEIGH_DAY - timedelta(days=30))
    await _sweep(farm_a)
    weighing = await _the_round(farm_a)

    owner_b = await owner_with_farm(client, email="armoor@farm.in", farm_name="Armoor")
    farm_b = int(owner_b["X-Farm-Id"])
    for index in range(3):
        animal = await _animal(client, owner_b, f"ARM-{index}")
        await _weigh(client, owner_b, animal, 20.0 + index)
    assert await _weight_count(farm_b) == 3

    _assert_needs_weights(await client.post(f"/api/tasks/{weighing.id}/complete", headers=owner_a))
    # Farm B cannot reach farm A's round at all.
    foreign = await client.post(
        f"/api/tasks/{weighing.id}/complete", headers=owner_b | {"X-Farm-Id": str(farm_b)}
    )
    assert foreign.status_code == 404, foreign.text
    _assert_untouched(await _task(weighing.id))

    await _weigh(client, owner_a, grower_a, 18.3)
    done = await client.post(f"/api/tasks/{weighing.id}/complete", headers=owner_a)
    assert done.status_code == 200, done.text
