"""hfu-02 independent verification: a purchase batch's release joins the open
herd rounds and catches up the CCPP/HS the herd had while it was in quarantine.

Written by the cluster's independent tester, from the spec rather than the
implementation. It drives the real routes (purchase, protocol health events,
release, round reads and doses) and, end to end, the real cadence sweep, and
aims at what a narrower test would miss:

* the spec scenario through the sweep, with repeat sweeps after the release;
* the farm-local snapshot date at both ends of the quarantine window (a round
  declared just after midnight IST on arrival day is still the previous day
  in UTC), and the panel's closed-round count agreeing with the release;
* batch animals a source round already listed (added by hand), dead batch
  animals, an open round's own age gate, an operator's own entry kept;
* two batches, two farms, a MOVER (no health permission) releasing;
* the catch-up round and an open round asking the same dose crediting each
  other (health-fu-01 restored this after hfu-13's D4 rule had left the
  dose to the open round alone), a merged two-source catch-up recorded
  component by component;
* protocol-only rounds that owe nothing;
* the release queueing behind the manual-duty mutex a round start holds, so
  a round declared concurrently still takes the batch;
* retention keeping the catch-up round past the terminal-duty horizon.

Every business date is pinned: the release route through
``app.api.tasks.today``, the sweep through ``app.services.cadence.today``,
snapshots through an explicit ``snapshot_day`` and a pinned ``utcnow``, and
recorded doses through fixed past dates.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select, text, update

from app.api._shared import task_action_url
from app.core.config import Settings
from app.db import get_sessionmaker
from app.main import create_app
from app.models import Animal, Farm, HealthRound, HealthRoundCoverage, HealthRoundTarget, Task
from app.services.health_rounds import ensure_round_snapshot, round_counts
from app.services.retention import run_retention_sweep
from app.services.tasks import lock_manual_task_queue
from app.utils import utcnow

from .conftest import owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    make_animal,
    purchase_batch,
    run_ensure,
)
from .test_tasks_extended import worker_headers
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

CATCH_UP_KEY = "quarantine_release_catch_up_round"
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
CCPP_TITLE = "CCPP round ({year})"
PPR_TITLE = (
    "PPR annual vaccination round ({year}) — listed animals only "
    "(young kids get it in the kids' rounds)"
)
ET_HS_TITLE = (
    "ET + HS pre-monsoon round ({year}) — listed animals only "
    "(kids too young for ET get it in the kids' rounds)"
)
DEWORM_TITLE = "Deworming round ({month} {year}) — adults; kids 1–6 months every 3 months"
# The spec scenario: a batch bought on 20 December 2025. Its protocol duties
# fall on day N = arrival + (N - 1); the release is due on day 45, 2 February.
ARRIVAL = date(2025, 12, 20)
RELEASE_DUE = ARRIVAL + timedelta(days=44)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def ist_morning(day: date) -> datetime:
    """06:00 IST on ``day`` as the naive UTC instant a snapshot stores."""
    return datetime(day.year, day.month, day.day, 0, 30)


def release_reason(batch_id: int) -> str:
    return f"Released from quarantine (batch #{batch_id})"


@contextmanager
def pinned_round_clock(instant: datetime) -> Iterator[None]:
    """The instant a snapshot (and its pre-credit) records."""
    with patch("app.services.health_rounds.utcnow", return_value=instant):
        yield


async def sweep(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    """Run the cadence sweep as on ``day`` (snapshots stamped that morning)."""
    freeze_business_date(monkeypatch, day)
    with pinned_round_clock(ist_morning(day)):
        await run_ensure(farm_id)


async def herd(client: httpx.AsyncClient, headers: Headers, prefix: str, count: int) -> list[int]:
    return [
        json_int((await make_animal(client, headers, f"{prefix}-{index}"))["id"])
        for index in range(count)
    ]


async def batch_animal_ids(batch_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def owner_user_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm.owner_id


async def work_protocol(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, batch_id: int
) -> int:
    """Close every protocol duty but the release on its due day; return the release id."""
    duties = sorted(
        (task for task in await farm_tasks(farm_id) if task.purchase_batch_id == batch_id),
        key=lambda task: (task.due_date, task.id),
    )
    release_id: int | None = None
    for duty in duties:
        if duty.category == "BUCKET_MOVE":
            release_id = duty.id
        elif duty.status != "PENDING":
            # quarantine-v2 round A, repair 1: a step already worked (or
            # closed by the protocol itself) is left as it is.
            continue
        elif duty.category == "QUARANTINE":
            done = await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)
            assert done.status_code == 200, done.text
        else:
            preview = await client.post(
                "/api/health/events/preview",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": duty.id,
                    # herd-round-deferrals-and-spacing: reviewed on the day it is
                    # recorded, as the writer judges the deferrals.
                    "event_date": duty.due_date.isoformat(),
                },
                headers=headers,
            )
            assert preview.status_code == 200, preview.text
            recorded = await client.post(
                "/api/health/events",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "expected_animal_ids": preview.json()["target_animal_ids"],
                    "type": duty.category,
                    "product_name": "Protocol dose",
                    "task_id": duty.id,
                    "date": duty.due_date.isoformat(),
                },
                headers=headers,
            )
            assert recorded.status_code == 201, recorded.text
    assert release_id is not None
    return release_id


def pin_release_day(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    monkeypatch.setattr("app.api.tasks.today", lambda *_args, **_kwargs: day)


async def release(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    release_id: int,
    day: date,
) -> None:
    pin_release_day(monkeypatch, day)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text


async def declare_round(
    farm_id: int,
    *,
    title_key: str | None,
    title: str,
    snapshot_day: date,
    snapshot_at: datetime | None = None,
    category: str = "VACCINE",
    title_args: dict[str, object] | None = None,
) -> int:
    """A PENDING herd round declared on ``snapshot_day``, its snapshot instant pinned.

    The pre-credit applies; nothing closes the round here.
    """
    with pinned_round_clock(snapshot_at or ist_morning(snapshot_day)):
        async with get_sessionmaker()() as db:
            task = Task(
                farm_id=farm_id,
                title=title.format(year=snapshot_day.year, month="January"),
                title_key=title_key,
                title_args=title_args
                if title_args is not None
                else {
                    "year": snapshot_day.year,
                    "month": "January",
                    "due_date": snapshot_day.isoformat(),
                },
                due_date=snapshot_day,
                category=category,
                status="PENDING",
                auto_generated=title_key is not None,
            )
            db.add(task)
            await db.flush()
            await ensure_round_snapshot(db, task, snapshot_day=snapshot_day)
            await db.commit()
            return task.id


async def dose_round(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    component: str,
    on: date,
    *,
    bucket: str = "FOUNDATION",
    event_type: str = "VACCINE",
) -> list[int]:
    """Record the round's dose for every animal it still asks in one pen."""
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    asked = [json_int(item) for item in preview.json()["target_animal_ids"]]
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": asked,
            "type": event_type,
            "disease_target": component,
            "product_name": "Round dose",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    return [json_int(row["id"]) for row in json_objects(recorded.json())]


async def asked_in_pen(
    client: httpx.AsyncClient, headers: Headers, task_id: int, component: str
) -> list[int]:
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": component,
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    return sorted(json_int(item) for item in preview.json()["target_animal_ids"])


async def targets(task_id: int) -> dict[int, HealthRoundTarget]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(HealthRoundTarget).where(HealthRoundTarget.task_id == task_id))
        ).scalars()
        return {row.animal_id: row for row in rows}


async def coverage(task_id: int) -> dict[tuple[int, str], int]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundCoverage).where(HealthRoundCoverage.task_id == task_id)
            )
        ).scalars()
        return {(row.animal_id, row.component): row.health_event_id for row in rows}


async def task_row(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def catch_ups(farm_id: int) -> list[Task]:
    return [task for task in await farm_tasks(farm_id) if task.title_key == CATCH_UP_KEY]


async def round_components(task_id: int) -> list[str]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return list(round_.required_components)


async def counts(task_id: int) -> tuple[int, int, int, int]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return await round_counts(db, round_)


async def progress(client: httpx.AsyncClient, headers: Headers, task_id: int) -> JsonObject:
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    return json_object(read.json())


async def set_birth_date(animal_id: int, born: date) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(date_of_birth=born, estimated_dob=None)
        )
        await db.commit()


async def held_lock_waiters(locktype: str, minimum: int = 1, wait_seconds: float = 10.0) -> None:
    """Wait until ``minimum`` other backends wait on an ungranted lock of ``locktype``."""
    for _ in range(int(wait_seconds / 0.01)):
        async with get_sessionmaker()() as db:
            waiting = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a "
                        "ON a.pid = l.pid WHERE NOT l.granted AND l.locktype = :locktype "
                        "AND a.datname = current_database()"
                    ),
                    {"locktype": locktype},
                )
            ).scalar_one()
        if waiting >= minimum:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {minimum} request(s) waiting on a {locktype} lock")


# ---------------------------------------------------------------------------
# The spec scenario, end to end through the cadence sweep
# ---------------------------------------------------------------------------
async def test_spec_scenario_through_the_sweep_catches_up_ccpp_once_and_joins_open_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adults plus a 3-head batch bought on 20 Dec. The sweep declares the
    1 Jan rounds while the batch is in quarantine; the CCPP round is DONE on
    10 Jan; the batch is released on 3 Feb. The release puts exactly one
    CCPP catch-up round on the board for the three, lists them in every round
    still open (attributed, protocol doses credited), and the sweeps that run
    after it never add a second catch-up or a second CCPP round.

    cadence-jan27 re-baseline: the sweep issues no CCPP round any more
    (register CAL-CCPP). The CCPP round here is one the farm declared on
    1 Jan under the old key (a round from before the removal is the same
    row), so the release's catch-up path is still run end to end."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await owner_user_id(farm_id)
    await age_farm_creation(farm_id, date(2025, 10, 1))
    adults = await herd(client, headers, "ADULT", 3)
    await age_animal_introduction(farm_id, date(2025, 10, 1))
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animal_ids(batch_id)
    assert len(arrivals) == 3

    await sweep(monkeypatch, farm_id, date(2026, 1, 1))
    rounds = {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.category in ("VACCINE", "DEWORMING")
        and task.animal_id is None
        and task.purchase_batch_id is None
    }
    assert "ccpp_round" not in rounds
    ccpp = await task_row(
        await declare_round(
            farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
        )
    )
    assert ccpp.status == "PENDING"
    assert set(await targets(ccpp.id)) == set(adults)

    release_id = await work_protocol(client, headers, farm_id, batch_id)
    dose_round_ids = await dose_round(client, headers, ccpp.id, "CCPP", date(2026, 1, 10))
    assert len(dose_round_ids) == 3
    assert (await task_row(ccpp.id)).status == "DONE"
    # The closed round's panel counts the batch it left off and says the
    # release takes care of it.
    closed = await progress(client, headers, ccpp.id)
    assert (closed["quarantine_animals"], closed["quarantine_joins_on_release"]) == (3, True)

    still_open = [
        task.id
        for task in await farm_tasks(farm_id)
        if task.category in ("VACCINE", "DEWORMING")
        and task.animal_id is None
        and task.purchase_batch_id is None
        and task.status == "PENDING"
        and task.title_key not in ("young_stock_first_dose_round", "young_stock_booster_round")
    ]
    assert still_open, "the 1 January sweep left no other whole-herd round open"
    for task_id in still_open:
        assert not set(arrivals) & set(await targets(task_id))

    released_on = date(2026, 2, 3)
    await release(client, headers, monkeypatch, release_id, released_on)

    (catch_up,) = await catch_ups(farm_id)
    assert (catch_up.status, catch_up.due_date, catch_up.category) == (
        "PENDING",
        released_on,
        "VACCINE",
    )
    assert (catch_up.animal_id, catch_up.purchase_batch_id) == (None, None)
    assert catch_up.title_args["batch_id"] == batch_id
    assert catch_up.title_args["components"] == ["CCPP"]
    assert catch_up.title_args["source_task_ids"] == [ccpp.id]
    # health-07: CCPP's own first-dose age (its placeholder 3 months).
    assert catch_up.title_args["min_age_months"] == 3
    assert await round_components(catch_up.id) == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(arrivals)
    assert set(await targets(ccpp.id)) == set(adults)
    # Every whole-herd round still open lists the released animals, with the
    # release's reason and the releasing user (or closed on their evidence).
    for task_id in still_open:
        listed = await targets(task_id)
        assert set(arrivals) <= set(listed), (await task_row(task_id)).title
        for animal_id in arrivals:
            assert listed[animal_id].inclusion_reason == release_reason(batch_id)
            assert listed[animal_id].added_by_id == owner_id

    # The duty board: a form-linked herd vaccine duty, closed only through
    # the health form.
    assert task_action_url(catch_up) is not None
    bare = await client.post(f"/api/tasks/{catch_up.id}/complete", headers=headers)
    assert bare.status_code == 409, bare.text
    panel = await progress(client, headers, catch_up.id)
    assert panel["quarantine_joins_on_release"] is False
    assert (panel["total_targets"], panel["remaining_units"]) == (3, 3)

    # The sweeps that keep running after the release add nothing of the kind.
    for day in (released_on, released_on, date(2026, 2, 4), date(2026, 3, 1)):
        await sweep(monkeypatch, farm_id, day)
    assert [task.id for task in await catch_ups(farm_id)] == [catch_up.id]
    assert [task.id for task in await farm_tasks(farm_id) if task.title_key == "ccpp_round"] == [
        ccpp.id
    ]

    # Worked once in the released pen, it closes; later sweeps leave it be.
    worked = await dose_round(client, headers, catch_up.id, "CCPP", date(2026, 2, 4))
    assert len(worked) == 3
    assert (await task_row(catch_up.id)).status == "DONE"
    await sweep(monkeypatch, farm_id, date(2026, 3, 2))
    assert [task.id for task in await catch_ups(farm_id)] == [catch_up.id]


# ---------------------------------------------------------------------------
# The quarantine window, in farm time
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("snapshot_at", "snapshot_day", "released_on", "is_source"),
    [
        # 23:30 IST on 19 Dec: declared (and closed) before the batch arrived.
        (datetime(2025, 12, 19, 18, 0), date(2025, 12, 19), RELEASE_DUE, False),
        # 00:15 IST on 20 Dec, still 19 Dec in UTC: arrival day.
        (datetime(2025, 12, 19, 18, 45), date(2025, 12, 20), RELEASE_DUE, True),
        # 06:00 IST on release day, closed before the release that afternoon.
        (ist_morning(RELEASE_DUE), RELEASE_DUE, RELEASE_DUE, True),
    ],
    ids=["evening-before-arrival", "just-after-midnight-on-arrival-day", "release-day"],
)
async def test_window_uses_the_farm_local_snapshot_date_and_the_panel_agrees(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    snapshot_at: datetime,
    snapshot_day: date,
    released_on: date,
    is_source: bool,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=snapshot_day,
        snapshot_at=snapshot_at,
    )
    # hfu-13 re-baseline: a round still open on the arrival day is a source
    # too, so each case closes the round 15 minutes after its snapshot (its
    # completed_at otherwise reads the test's wall clock, long after the
    # arrival). The evening-before case thus closes at 23:45 IST on 19 Dec.
    with patch("app.services.tasks.utcnow", return_value=snapshot_at + timedelta(minutes=15)):
        await dose_round(client, headers, ccpp, "CCPP", max(snapshot_day, ARRIVAL))
    assert (await task_row(ccpp)).status == "DONE"
    # The closed round's note counts exactly the batches the release will
    # catch up for it.
    closed = await progress(client, headers, ccpp)
    assert closed["quarantine_animals"] == (3 if is_source else 0)

    await release(client, headers, monkeypatch, release_id, released_on)

    issued = await catch_ups(farm_id)
    if is_source:
        (catch_up,) = issued
        assert catch_up.title_args["source_task_ids"] == [ccpp]
        assert set(await targets(catch_up.id)) == set(arrivals)
    else:
        assert issued == []


# ---------------------------------------------------------------------------
# Who the catch-up and the joins take
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("hand_listed", [1, 3], ids=["one-hand-listed", "all-hand-listed"])
async def test_batch_animals_a_closed_round_already_listed_are_not_caught_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, hand_listed: int
) -> None:
    """The vet added some quarantine animals to the January CCPP round by
    hand and dosed them there. The release catches up only the others; when
    the round listed the whole batch there is nothing to catch up."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    added = await client.post(
        f"/api/health/rounds/{ccpp}/targets",
        # hfu-04: a batch animal still in quarantine needs the vet's order.
        json={
            "animal_ids": arrivals[:hand_listed],
            "reason": "Vet gave CCPP in the shed",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert added.status_code == 200, added.text
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10), bucket="QUARANTINE")
    assert (await task_row(ccpp)).status == "DONE"

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    issued = await catch_ups(farm_id)
    if hand_listed == len(arrivals):
        assert issued == []
    else:
        (catch_up,) = issued
        assert set(await targets(catch_up.id)) == set(arrivals[hand_listed:])


async def test_open_rounds_apply_their_own_rule_keep_an_operator_entry_and_unstarted_duties(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three rounds are open at release: a CCPP round (no age gate) the
    manager already added one batch animal to by hand, an ET + HS round
    (4-month gate, ET's first-dose age) and a whole-herd duty nobody started.
    The release keeps the hand entry as it was, lists a 3-month-old kid in
    CCPP but not in ET + HS, and the unstarted duty, started afterwards,
    lists the released animals as ordinary members."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await owner_user_id(farm_id)
    adults = await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animal_ids(batch_id)
    kid = arrivals[2]
    await set_birth_date(kid, date(2025, 11, 1))
    # quarantine-v2 round B, repair 5: the protocol is worked on the real
    # clock, where she is over 6 months, so her blood test is done too.
    await negative_rbpt(farm_id, kid, ARRIVAL + timedelta(days=29))
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 15)
    )
    by_hand = await client.post(
        f"/api/health/rounds/{ccpp}/targets",
        # hfu-04: a batch animal still in quarantine needs the vet's order.
        json={
            "animal_ids": [arrivals[0]],
            "reason": "Vet asked for it early",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert by_hand.status_code == 200, by_hand.text
    et_hs = await declare_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 15),
    )
    async with get_sessionmaker()() as db:
        unstarted_task = Task(
            farm_id=farm_id,
            title=PPR_TITLE.format(year=2026),
            title_key="ppr_vaccination_round",
            title_args={"year": 2026, "due_date": "2026-01-20"},
            due_date=date(2026, 1, 20),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(unstarted_task)
        await db.commit()
        unstarted = unstarted_task.id

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    listed = await targets(ccpp)
    assert set(listed) == set(adults) | set(arrivals)
    assert listed[arrivals[0]].inclusion_reason == "Vet asked for it early"
    for animal_id in arrivals[1:]:
        assert listed[animal_id].inclusion_reason == release_reason(batch_id)
        assert listed[animal_id].added_by_id == owner_id
    assert set(await targets(et_hs)) == set(adults) | {arrivals[0], arrivals[1]}
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, unstarted) is None
    started = await client.post(f"/api/health/rounds/{unstarted}/start", headers=headers)
    assert started.status_code == 200, started.text
    members = await targets(unstarted)
    assert set(arrivals) <= set(members)
    assert all(members[animal_id].inclusion_reason is None for animal_id in arrivals)
    assert await catch_ups(farm_id) == []


async def test_a_batch_animal_that_died_in_quarantine_is_neither_joined_nor_caught_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animal_ids(batch_id)
    died = await client.post(
        f"/api/animals/{arrivals[2]}/status",
        json={"new_status": "DEAD", "date": "2025-12-22", "mortality_cause": "Bloat"},
        headers=headers,
    )
    assert died.status_code == 200, died.text
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    et_hs = await declare_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 15),
    )

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    assert set(await targets(et_hs)) == set(adults) | set(arrivals[:2])
    (catch_up,) = await catch_ups(farm_id)
    assert set(await targets(catch_up.id)) == set(arrivals[:2])


# ---------------------------------------------------------------------------
# Several batches, several farms, a releasing worker
# ---------------------------------------------------------------------------
async def test_two_batches_each_get_their_own_catch_up_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Batches A (20 Dec) and B (22 Dec) both sat out the January CCPP round.
    A's release catches up A only; its catch-up round, worked DONE, is never a
    source for B, and B's release neither lists B in A's round nor merges
    into it: B gets its own round, for B's animals only."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_a = await purchase_batch(client, headers, ARRIVAL, count=2)
    batch_b = await purchase_batch(client, headers, ARRIVAL + timedelta(days=2), count=2)
    animals_a = await batch_animal_ids(batch_a)
    animals_b = await batch_animal_ids(batch_b)
    release_a = await work_protocol(client, headers, farm_id, batch_a)
    release_b = await work_protocol(client, headers, farm_id, batch_b)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    assert (await task_row(ccpp)).status == "DONE"

    await release(client, headers, monkeypatch, release_a, RELEASE_DUE)
    (catch_up_a,) = await catch_ups(farm_id)
    assert catch_up_a.title_args["batch_id"] == batch_a
    assert set(await targets(catch_up_a.id)) == set(animals_a)
    # B, still in quarantine, is left to a later round by A's catch-up.
    panel = await progress(client, headers, catch_up_a.id)
    assert (panel["quarantine_animals"], panel["quarantine_joins_on_release"]) == (2, False)
    # quarantine-v2 round A, repair 1 re-baseline (S8, amendment A1): no
    # vaccine on the release day; the catch-up doses them the next day.
    await dose_round(client, headers, catch_up_a.id, "CCPP", RELEASE_DUE + timedelta(days=1))
    assert (await task_row(catch_up_a.id)).status == "DONE"

    await release(client, headers, monkeypatch, release_b, RELEASE_DUE + timedelta(days=2))
    issued = {task.title_args["batch_id"]: task for task in await catch_ups(farm_id)}
    assert set(issued) == {batch_a, batch_b}
    catch_up_b = issued[batch_b]
    assert catch_up_b.title_args["source_task_ids"] == [ccpp]
    assert catch_up_b.title_args["components"] == ["CCPP"]
    assert set(await targets(catch_up_b.id)) == set(animals_b)
    assert set(await targets(catch_up_a.id)) == set(animals_a)


@dataclass(frozen=True)
class FarmSetup:
    headers: Headers
    farm_id: int
    adults: list[int]
    batch: list[int]
    release_id: int
    ccpp: int
    et_hs: int


async def farm_with_closed_and_open_rounds(
    client: httpx.AsyncClient, headers: Headers
) -> FarmSetup:
    """Adults, a 2-head batch bought on 20 Dec, its protocol worked, the
    January CCPP round DONE and an ET + HS round open."""
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, f"F{farm_id}-ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=2)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    et_hs = await declare_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 15),
    )
    return FarmSetup(
        headers, farm_id, adults, await batch_animal_ids(batch_id), release_id, ccpp, et_hs
    )


async def test_another_farms_rounds_and_batches_are_untouched(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    alpha = await farm_with_closed_and_open_rounds(client, await owner_with_farm(client))
    beta = await farm_with_closed_and_open_rounds(
        client, await owner_with_farm(client, email="beta-owner@farm.in", farm_name="Beta Farm")
    )

    await release(client, alpha.headers, monkeypatch, alpha.release_id, RELEASE_DUE)

    assert set(await targets(beta.et_hs)) == set(beta.adults)
    assert set(await targets(beta.ccpp)) == set(beta.adults)
    assert await catch_ups(beta.farm_id) == []
    assert set(await targets(alpha.et_hs)) == set(alpha.adults) | set(alpha.batch)
    (alpha_catch_up,) = await catch_ups(alpha.farm_id)
    assert alpha_catch_up.title_args["source_task_ids"] == [alpha.ccpp]
    assert set(await targets(alpha_catch_up.id)) == set(alpha.batch)
    # Beta's own batch, still in quarantine, is released later on its own.
    await release(client, beta.headers, monkeypatch, beta.release_id, RELEASE_DUE)
    (beta_catch_up,) = await catch_ups(beta.farm_id)
    assert beta_catch_up.title_args["source_task_ids"] == [beta.ccpp]
    assert set(await targets(beta_catch_up.id)) == set(beta.batch)
    assert [task.id for task in await catch_ups(alpha.farm_id)] == [alpha_catch_up.id]


async def test_a_mover_releases_and_the_joins_are_attributed_to_the_mover(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The release duty routes to the MOVER, who holds no health permission.
    The release still joins the open rounds (attributed to the mover) and
    issues the catch-up round, routed to the VET like every herd round."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await herd(client, owner, "ADULT", 2)
    batch_id = await purchase_batch(client, owner, ARRIVAL, count=2)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, owner, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    await dose_round(client, owner, ccpp, "CCPP", date(2026, 1, 10))
    et_hs = await declare_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 15),
    )
    mover, mover_id = await worker_headers(client, owner, "MOVER", "mover@farm.in", "Ravi")

    await release(client, mover, monkeypatch, release_id, RELEASE_DUE)

    listed = await targets(et_hs)
    for animal_id in arrivals:
        assert listed[animal_id].added_by_id == mover_id
        assert listed[animal_id].inclusion_reason == release_reason(batch_id)
    (catch_up,) = await catch_ups(farm_id)
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    vet_role = next(role["id"] for role in team.json()["roles"] if role["code"] == "VET")
    assert catch_up.assigned_role_id == vet_role


# ---------------------------------------------------------------------------
# What the catch-up round asks, and how it is recorded
# ---------------------------------------------------------------------------
async def test_catch_up_and_an_open_round_asking_the_same_dose_credit_each_other(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A vet's CCPP camp duty is still open at release while the January CCPP
    round closed during quarantine: the release lists the batch in the camp
    round and issues a catch-up round. One CCPP dose through the catch-up
    round must count for the camp round too, so nobody doses the batch twice.
    health-fu-01 re-baseline, back to hfu-02's expectation: hfu-13's D4 rule
    issued no catch-up here (the camp round asked every released animal), so
    a skip of the camp duty left nothing asking the batch for CCPP."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    newcomer = json_int((await make_animal(client, headers, "BOUGHT-DIRECT"))["id"])
    camp = await declare_round(
        farm_id,
        title_key=None,
        title="CCPP camp round",
        snapshot_day=date(2026, 1, 20),
        title_args={},
    )
    assert await asked_in_pen(client, headers, camp, "CCPP") == [newcomer]

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    (catch_up,) = await catch_ups(farm_id)
    assert set(arrivals) <= set(await targets(camp))
    assert await asked_in_pen(client, headers, camp, "CCPP") == sorted([newcomer, *arrivals])
    events = await dose_round(client, headers, catch_up.id, "CCPP", RELEASE_DUE + timedelta(days=1))
    assert len(events) == 3
    assert (await task_row(catch_up.id)).status == "DONE"
    camp_coverage = await coverage(camp)
    assert {camp_coverage[(animal_id, "CCPP")] for animal_id in arrivals} == set(events)
    assert await asked_in_pen(client, headers, camp, "CCPP") == [newcomer]
    assert (await task_row(camp)).status == "PENDING"


async def test_two_closed_rounds_merge_into_one_catch_up_recorded_component_by_component(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The January CCPP round and an ET + HS round both closed during the
    quarantine: one catch-up round asks CCPP and HS (not ET, which the day-20
    ET+TT dose gave), and it closes only once both are recorded."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    et_hs = await declare_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 15),
    )
    for component in (ET, HS):
        await dose_round(client, headers, et_hs, component, date(2026, 1, 16))
    assert (await task_row(et_hs)).status == "DONE"

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    (catch_up,) = await catch_ups(farm_id)
    assert catch_up.title_args["components"] == ["CCPP", HS]
    assert catch_up.title_args["source_task_ids"] == sorted([ccpp, et_hs])
    assert catch_up.title.startswith(f"Catch-up after quarantine (batch #{batch_id}): CCPP, {HS}")
    assert sorted(await round_components(catch_up.id)) == sorted(["CCPP", HS])
    assert set(await targets(catch_up.id)) == set(arrivals)

    on = RELEASE_DUE + timedelta(days=1)
    await dose_round(client, headers, catch_up.id, "CCPP", on)
    assert (await task_row(catch_up.id)).status == "PENDING"
    assert await counts(catch_up.id) == (3, 0, 0, 3)
    await dose_round(client, headers, catch_up.id, HS, on)
    assert (await task_row(catch_up.id)).status == "DONE"
    assert await counts(catch_up.id) == (3, 0, 3, 0)


@pytest.mark.parametrize("with_ccpp", [False, True], ids=["protocol-only", "plus-ccpp"])
async def test_rounds_the_protocol_settles_owe_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, with_ccpp: bool
) -> None:
    """A PPR round and a deworming round that closed during the quarantine
    owe the batch nothing (day-10 PPR, day-4 deworming). Next to a closed
    CCPP round, only the CCPP round is named as the catch-up's source."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=2)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ppr = await declare_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title=PPR_TITLE,
        snapshot_day=date(2026, 1, 1),
        title_args={"year": 2026, "due_date": "2026-01-01"},
    )
    await dose_round(client, headers, ppr, "PPR", date(2026, 1, 5))
    deworm = await declare_round(
        farm_id,
        title_key="deworming_round",
        title=DEWORM_TITLE,
        snapshot_day=date(2026, 1, 1),
        category="DEWORMING",
    )
    await dose_round(client, headers, deworm, "Deworming", date(2026, 1, 6), event_type="DEWORMING")
    assert {(await task_row(ppr)).status, (await task_row(deworm)).status} == {"DONE"}
    ccpp: int | None = None
    if with_ccpp:
        ccpp = await declare_round(
            farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 2)
        )
        await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    issued = await catch_ups(farm_id)
    if ccpp is None:
        assert issued == []
    else:
        (catch_up,) = issued
        assert catch_up.title_args["source_task_ids"] == [ccpp]
        assert catch_up.title_args["components"] == ["CCPP"]
        assert set(await targets(catch_up.id)) == set(arrivals)


# ---------------------------------------------------------------------------
# Concurrency: a round declared while the release runs still takes the batch
# ---------------------------------------------------------------------------
async def test_release_queues_behind_a_round_start_and_then_joins_that_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A round start holds the manual-duty queue mutex while it snapshots
    the herd (the batch, still in quarantine, is left off). A release that
    ran past it would not see the uncommitted round and the batch would miss
    it for good; queued behind the mutex, it sees the committed round and
    lists the released animals."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=2)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    pin_release_day(monkeypatch, RELEASE_DUE)

    starter = get_sessionmaker()()
    try:
        farm = await starter.get(Farm, farm_id)
        assert farm is not None
        await lock_manual_task_queue(starter, farm)
        round_task = Task(
            farm_id=farm_id,
            title=CCPP_TITLE.format(year=2026),
            title_key="ccpp_round",
            title_args={"year": 2026, "month": "January", "due_date": "2026-01-31"},
            due_date=date(2026, 1, 31),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        starter.add(round_task)
        await starter.flush()
        with pinned_round_clock(ist_morning(RELEASE_DUE)):
            await ensure_round_snapshot(starter, round_task, snapshot_day=RELEASE_DUE)
        round_id = round_task.id
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as release_client:
            releasing = asyncio.create_task(
                release_client.post(f"/api/tasks/{release_id}/complete", headers=headers)
            )
            try:
                await held_lock_waiters("advisory")
                assert not releasing.done()
                await starter.commit()
                async with asyncio.timeout(20):
                    released = await releasing
            finally:
                if not releasing.done():
                    releasing.cancel()
    finally:
        await starter.rollback()
        await starter.close()

    assert released.status_code == 200, released.text
    listed = await targets(round_id)
    assert set(listed) == set(adults) | set(arrivals)
    for animal_id in arrivals:
        assert listed[animal_id].inclusion_reason == release_reason(batch_id)


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------
async def test_catch_up_round_outlives_the_terminal_duty_purge_with_its_evidence(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Like the herd's own rounds, a worked catch-up round is kept past the
    ordinary terminal-duty horizon (it is the batch's CCPP record and the
    proof its catch-up was issued); a plain herd duty of the same age goes."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers, "ADULT", 2)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=2)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=date(2026, 1, 1)
    )
    await dose_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)
    (catch_up,) = await catch_ups(farm_id)
    # quarantine-v2 round A, repair 1 re-baseline (S8, amendment A1): dosed the
    # day after the release.
    await dose_round(client, headers, catch_up.id, "CCPP", RELEASE_DUE + timedelta(days=1))
    assert (await task_row(catch_up.id)).status == "DONE"

    aged = utcnow() - timedelta(days=500)
    async with get_sessionmaker()() as db:
        plain = Task(
            farm_id=farm_id,
            title="Herd note: check the shed roof",
            title_args={},
            due_date=date(2025, 6, 1),
            category="OTHER",
            status="DONE",
            completed_at=aged,
        )
        db.add(plain)
        await db.flush()
        plain_id = plain.id
        await db.execute(update(Task).where(Task.id == catch_up.id).values(completed_at=aged))
        await db.commit()

    async with get_sessionmaker()() as db:
        await run_retention_sweep(db, Settings(environment="development", s3_bucket="test-bucket"))

    async with get_sessionmaker()() as db:
        assert await db.get(Task, plain_id) is None
        assert await db.get(Task, catch_up.id) is not None
    assert set(await targets(catch_up.id)) == set(arrivals)
    assert {animal_id for animal_id, _component in await coverage(catch_up.id)} == set(arrivals)
