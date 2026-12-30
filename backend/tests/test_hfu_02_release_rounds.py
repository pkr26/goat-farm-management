"""hfu-02: a purchase batch's release joins the open herd rounds and catches
up the vaccines the herd had while the batch was in quarantine.

health-02 leaves a batch's animals in QUARANTINE out of every herd round:
their 45-day protocol gives day-4 deworming, day-10 PPR, day-20 ET+TT,
day-30 Goat Pox and day-40 FMD. Nothing gave them CCPP or HS, though, and
nothing added them to a round after release, so a batch that sat out the
1 January CCPP round (or the 1 May ET + HS round) went a whole year without
it. The release now

* joins every open whole-herd round its rule admits the released animals to,
  attributed to the releasing user and credited with the protocol doses
  (PPR covered, a lone ET+TT dose only while its booster is still ahead),
  closing a round the evidence now completes;
* for whole-herd rounds that were declared and closed DONE while the batch
  was in quarantine, issues one herd-level catch-up round for what the
  protocol never gives (CCPP, HS), listing only the batch's animals;
* never touches a young-stock course round, a SKIPPED round, or a round
  declared and closed before the batch arrived (hfu-13: a round still open
  on the arrival day counts as one the batch sat out).

Every business date is pinned: the release route through
``app.api.tasks.today``, snapshots through an explicit ``snapshot_day`` and
``snapshot_at``, and recorded doses through fixed past dates.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.main import create_app
from app.models import (
    Animal,
    Farm,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundTarget,
    Task,
    User,
)
from app.services.cadence import CADENCE_HERD_ROUND_KEYS
from app.services.health import programme_components_for_task, target_matches_programme
from app.services.health_rounds import ensure_round_snapshot, round_cohort_for_task, round_counts
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .test_cadence import farm_tasks, make_animal, purchase_batch
from .type_helpers import Headers, json_int, json_object, json_objects

# services/health.QUARANTINE_CATCH_UP_ROUND_KEY, spelled out so this module
# also runs (and fails on its assertions) against the code before hfu-02.
QUARANTINE_CATCH_UP_ROUND_KEY = "quarantine_release_catch_up_round"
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
# The spec's scenario: a batch bought on 20 December. Its protocol duties fall
# on day N = arrival + (N - 1): deworm 23 Dec, PPR 29 Dec, ET+TT 8 Jan,
# Goat Pox 18 Jan, FMD 28 Jan; the release is due on day 45, 2 February.
ARRIVAL = date(2025, 12, 20)
RELEASE_DUE = ARRIVAL + timedelta(days=44)


def release_reason(batch_id: int) -> str:
    return f"Released from quarantine (batch #{batch_id})"


def pin_release_day(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    """The release route's business date (its due fence and movement date)."""
    monkeypatch.setattr("app.api.tasks.today", lambda *_args, **_kwargs: day)


async def batch_animals(batch_id: int) -> list[int]:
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


async def owner_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm.owner_id


async def herd(client: httpx.AsyncClient, headers: Headers, count: int = 2) -> list[int]:
    """The established herd: adults in FOUNDATION, outside any batch."""
    return [
        json_int((await make_animal(client, headers, f"HERD-{index}"))["id"])
        for index in range(count)
    ]


async def work_protocol(
    client: httpx.AsyncClient,
    headers: Headers,
    farm_id: int,
    batch_id: int,
    *,
    late_days: dict[str, int] | None = None,
) -> tuple[dict[str, dict[int, int]], int]:
    """Do every protocol duty but the release, the way the crew does.

    Each vaccine/deworming duty is closed by a batch-scoped health event
    linked to it, dated on its due day (plus ``late_days[title_key]``).
    Returns the protocol event id per animal by duty title_key, and the
    release duty's id.
    """
    duties = sorted(
        (task for task in await farm_tasks(farm_id) if task.purchase_batch_id == batch_id),
        key=lambda task: (task.due_date, task.id),
    )
    events: dict[str, dict[int, int]] = {}
    release_id: int | None = None
    for duty in duties:
        if duty.category == "BUCKET_MOVE":
            release_id = duty.id
        elif duty.category == "QUARANTINE":
            done = await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)
            assert done.status_code == 200, done.text
        else:
            assert duty.title_key is not None
            given = duty.due_date + timedelta(days=(late_days or {}).get(duty.title_key, 0))
            preview = await client.post(
                "/api/health/events/preview",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": duty.id,
                    # herd-round-deferrals-and-spacing: reviewed on the day it is
                    # recorded, as the writer judges the deferrals.
                    "event_date": given.isoformat(),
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
                    "date": given.isoformat(),
                },
                headers=headers,
            )
            assert recorded.status_code == 201, recorded.text
            events[duty.title_key] = {
                json_int(row["animal_id"]): json_int(row["id"])
                for row in json_objects(recorded.json())
            }
    assert release_id is not None
    return events, release_id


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


async def herd_round(
    farm_id: int,
    *,
    title_key: str,
    title: str,
    snapshot_day: date,
    snapshot_at: datetime | None = None,
    title_args: dict[str, object] | None = None,
) -> int:
    """A PENDING herd round declared on ``snapshot_day`` (snapshot pinned too).

    The pre-credit applies, but nothing closes the round here, so a round
    whose herd members already hold a recent dose stays open for the batch.
    The declaration is append-only, so a pinned ``snapshot_at`` is the clock
    the snapshot reads, never a later update.
    """
    with ExitStack() as stack:
        if snapshot_at is not None:
            stack.enter_context(
                patch("app.services.health_rounds.utcnow", return_value=snapshot_at)
            )
        return await _declare(farm_id, title_key, title, snapshot_day, title_args)


async def _declare(
    farm_id: int,
    title_key: str,
    title: str,
    snapshot_day: date,
    title_args: dict[str, object] | None,
) -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title.format(year=snapshot_day.year),
            title_key=title_key,
            title_args=title_args
            or {"year": snapshot_day.year, "month": "January", "due_date": str(snapshot_day)},
            due_date=snapshot_day,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=snapshot_day)
        await db.commit()
        return task.id


def ist_morning(day: date) -> datetime:
    """06:00 IST on ``day`` as the naive UTC instant the snapshot stores."""
    return datetime(day.year, day.month, day.day, 0, 30)


async def dose(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    template: str,
    on: date,
) -> int:
    """One individual off-round dose (a camp dose, an earlier vet visit)."""
    recorded = await client.post(
        "/api/health/events",
        headers=headers,
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "disease_target": template,
            "schedule_template_name": template,
            "product_name": "Earlier dose",
            "date": on.isoformat(),
        },
    )
    assert recorded.status_code == 201, recorded.text
    return json_int(json_objects(recorded.json())[0]["id"])


async def dose_through_round(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    component: str,
    on: date,
    bucket: str = "FOUNDATION",
) -> httpx.Response:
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
    return await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": preview.json()["target_animal_ids"],
            "type": "VACCINE",
            "disease_target": component,
            "product_name": "Round dose",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )


async def targets(task_id: int) -> dict[int, HealthRoundTarget]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundTarget)
                .where(HealthRoundTarget.task_id == task_id)
                .order_by(HealthRoundTarget.animal_id)
            )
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


async def catch_up_rounds(farm_id: int) -> list[Task]:
    return [
        task
        for task in await farm_tasks(farm_id)
        if task.title_key == QUARANTINE_CATCH_UP_ROUND_KEY
    ]


async def required_components(task_id: int) -> list[str]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return list(round_.required_components)


async def counts(task_id: int) -> tuple[int, int, int, int]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return await round_counts(db, round_)


# ---------------------------------------------------------------------------
# (a) Rounds still open at release
# ---------------------------------------------------------------------------
async def test_premonsoon_round_open_at_release_credits_et_by_its_booster_and_asks_hs(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """quarantine-v2 round A, repair 1 re-baseline (S1, S9): the ET course is
    complete in quarantine (ET + TT on days 4 and 25), so the ET + HS round
    open at the release credits each arrival's ET by the day-25 booster and
    still asks HS, which the protocol never gives (v1's lone day-20 dose was
    credited only while its booster date was ahead: the parametrised
    et-booster-due-on-release-day and et-booster-ahead cases)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animals(batch_id)
    protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    et_hs = await herd_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 15),
    )
    assert not set(arrivals) & set(await targets(et_hs))

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE + timedelta(days=3))

    joined = await targets(et_hs)
    assert set(arrivals) <= set(joined)
    covered = await coverage(et_hs)
    for animal_id in arrivals:
        assert joined[animal_id].inclusion_reason == release_reason(batch_id)
        # HS is never given in quarantine: the round still asks for it.
        assert (animal_id, HS) not in covered
        assert covered[(animal_id, ET)] == protocol["quarantine_et_booster"][animal_id]
    assert (await task_row(et_hs)).status == "PENDING"
    # Nothing was DONE during quarantine, so no catch-up round is issued.
    assert await catch_up_rounds(farm_id) == []


async def test_release_never_joins_a_young_stock_round_even_when_its_rule_admits_them(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A February ET booster round, declared on 1 Feb while the batch is in
    quarantine. On release day (2 Feb) the arrivals' lone ET + TT dose has
    its booster due, inside the round's window, so the round's own rule
    would take them; the course is out of scope for the release (next
    month's round takes released stock), so it is left alone.
    quarantine-v2 round A, repair 1 re-baseline (S9): the protocol completes
    the ET course on days 4 and 25, so for the premise the day-25 booster's
    records are voided (a lone day-4 dose, its booster overdue)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    (kid,) = await herd(client, headers, count=1)
    await dose(client, headers, kid, ET, date(2026, 1, 5))
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animals(batch_id)
    protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(HealthEvent)
            .where(HealthEvent.id.in_(list(protocol["quarantine_et_booster"].values())))
            .values(
                voided_at=utcnow(),
                voided_by_id=None,
                void_reason="Premise: the booster was never given",
            )
        )
        await db.commit()
    booster = await herd_round(
        farm_id,
        title_key="young_stock_booster_round",
        title="Booster round (February 2026): Enterotoxaemia (ET)",
        snapshot_day=date(2026, 2, 1),
        title_args={
            "month": "February",
            "year": 2026,
            "components": [ET],
            "due_date": "2026-02-01",
        },
    )
    assert set(await targets(booster)) == {kid}

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    # The premise: the round's own rule admits the released animals today.
    async with get_sessionmaker()() as db:
        task = await db.get(Task, booster)
        assert task is not None
        cohort = await round_cohort_for_task(db, task)
        admitted = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.id.in_(arrivals),
                        cohort.member_clause(RELEASE_DUE, task_id=booster),
                    )
                )
            ).scalars()
        )
    assert admitted == set(arrivals)
    assert set(await targets(booster)) == {kid}
    assert await catch_up_rounds(farm_id) == []


# ---------------------------------------------------------------------------
# (b) Rounds that closed while the batch was in quarantine
# ---------------------------------------------------------------------------
async def test_ccpp_round_done_during_quarantine_issues_one_catch_up_round_for_the_batch(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The spec's scenario: 2 adults plus a 3-head batch bought on 20 Dec. The
    1 Jan CCPP round snapshots the adults and is DONE on 10 Jan. The batch is
    released on 3 Feb: exactly one catch-up round, due that day, asks the
    released animals (only) for CCPP; a replayed release adds nothing."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animals(batch_id)
    _protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=date(2026, 1, 1),
        snapshot_at=ist_morning(date(2026, 1, 1)),
    )
    assert set(await targets(ccpp)) == set(adults)
    done = await dose_through_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    assert done.status_code == 201, done.text
    assert (await task_row(ccpp)).status == "DONE"

    released_on = date(2026, 2, 3)
    await release(client, headers, monkeypatch, release_id, released_on)

    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.status == "PENDING"
    assert catch_up.due_date == released_on
    assert catch_up.category == "VACCINE"
    assert catch_up.auto_generated is True
    assert (catch_up.animal_id, catch_up.purchase_batch_id) == (None, None)
    assert catch_up.title_args == {
        "batch_id": batch_id,
        "components": ["CCPP"],
        # health-07: CCPP's own first-dose age (its placeholder 3 months).
        "min_age_months": 3,
        "source_task_ids": [ccpp],
        "due_date": released_on.isoformat(),
    }
    assert catch_up.title.startswith(f"Catch-up after quarantine (batch #{batch_id}): CCPP")
    assert programme_components_for_task(catch_up) == ("CCPP",)
    assert await required_components(catch_up.id) == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(arrivals)
    assert await counts(catch_up.id) == (3, 0, 0, 3)
    # The source round is history: it is not reopened or re-listed.
    assert set(await targets(ccpp)) == set(adults)

    # A replayed release changes nothing.
    replay = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert replay.status_code == 409, replay.text
    from app.services.health_rounds import add_released_animals_to_open_rounds

    async with get_sessionmaker()() as db:
        user = await db.get(User, await owner_id(farm_id))
        assert (
            await add_released_animals_to_open_rounds(
                db, farm_id, batch_id, arrivals, released_on, user
            )
            == []
        )
        await db.commit()
    assert [task.id for task in await catch_up_rounds(farm_id)] == [catch_up.id]

    # The crew works it like any herd round: the released pen, CCPP, once.
    worked = await dose_through_round(client, headers, catch_up.id, "CCPP", date(2026, 2, 4))
    assert worked.status_code == 201, worked.text
    assert (await task_row(catch_up.id)).status == "DONE"


async def test_premonsoon_round_done_during_quarantine_catches_up_hs_only_past_its_age_gate(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ET + HS round's ET is given by the protocol (day-20 ET+TT); only HS
    is owed. The round's 4-month gate (HS's first-dose age since health-07;
    ET's is 2) still applies: a 3-month-old in the batch waits, like the
    herd's own kids."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animals(batch_id)
    young = arrivals[0]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == young)
            .values(date_of_birth=date(2025, 11, 1), estimated_dob=None)
        )
        await db.commit()
    # quarantine-v2 round B, repair 5: the protocol is worked on the real
    # clock, where she is over 6 months, so her blood test is done too.
    await negative_rbpt(farm_id, young, ARRIVAL + timedelta(days=29))
    _protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    et_hs = await herd_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 2),
        snapshot_at=ist_morning(date(2026, 1, 2)),
    )
    for component in (ET, HS):
        recorded = await dose_through_round(client, headers, et_hs, component, date(2026, 1, 3))
        assert recorded.status_code == 201, recorded.text
    assert (await task_row(et_hs)).status == "DONE"

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == [HS]
    assert catch_up.title_args["min_age_months"] == 4
    assert catch_up.title_args["source_task_ids"] == [et_hs]
    assert await required_components(catch_up.id) == [HS]
    assert set(await targets(catch_up.id)) == set(arrivals[1:])


async def test_catch_up_round_already_covered_by_a_recorded_dose_closes_at_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The vet gave the batch CCPP on day 30 of quarantine, recorded on each
    animal. The catch-up round the release issues for the herd's January CCPP
    round is pre-credited from those doses and closes at once, unattributed,
    so the crew is never asked for a second CCPP dose.

    hfu-08 re-baseline (register Q1): the vet's dose was on day 15, 30 days
    before the release. CCPP has no whole-herd series on a farm that has not
    enabled it, so a round credits only its doses from the 28 days before it
    (the reach rule's tolerance): the day-15 dose would be asked again, as a
    booster, and the day-30 dose, 15 days before the release, is credited."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers)
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=2)
    arrivals = await batch_animals(batch_id)
    _protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    vet_doses = {
        animal_id: await dose(client, headers, animal_id, "CCPP", ARRIVAL + timedelta(days=29))
        for animal_id in arrivals
    }
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=date(2026, 1, 1),
        snapshot_at=ist_morning(date(2026, 1, 1)),
    )
    done = await dose_through_round(client, headers, ccpp, "CCPP", date(2026, 1, 10))
    assert done.status_code == 201, done.text
    assert (await task_row(ccpp)).status == "DONE"

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    (catch_up,) = await catch_up_rounds(farm_id)
    assert (catch_up.status, catch_up.completed_by_id) == ("DONE", None)
    assert await coverage(catch_up.id) == {
        (animal_id, "CCPP"): event_id for animal_id, event_id in vet_doses.items()
    }


@pytest.mark.parametrize("case", ["skipped-source", "declared-before-arrival"])
async def test_no_catch_up_for_a_skipped_round_or_one_declared_before_the_batch_arrived(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await herd(client, headers)
    if case == "declared-before-arrival":
        # 15 Dec CCPP round, DONE on 16 Dec; the batch arrives on 20 Dec, so
        # it waits for next January's round like any later purchase.
        ccpp = await herd_round(
            farm_id,
            title_key="ccpp_round",
            title=CCPP_TITLE,
            snapshot_day=date(2025, 12, 15),
            snapshot_at=ist_morning(date(2025, 12, 15)),
        )
        # hfu-13 re-baseline: a round open on the batch's arrival day is a
        # catch-up source, so the round must really close on 16 Dec (its
        # completed_at, which otherwise reads the test's wall clock).
        with patch("app.services.tasks.utcnow", return_value=ist_morning(date(2025, 12, 16))):
            done = await dose_through_round(client, headers, ccpp, "CCPP", date(2025, 12, 16))
        assert done.status_code == 201, done.text
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    _protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    if case == "skipped-source":
        # The herd skipped the round too: there is nothing to catch up.
        ccpp = await herd_round(
            farm_id,
            title_key="ccpp_round",
            title=CCPP_TITLE,
            snapshot_day=date(2026, 1, 1),
            snapshot_at=ist_morning(date(2026, 1, 1)),
        )
        skipped = await client.post(
            f"/api/tasks/{ccpp}/skip", json={"reason": "Vaccine out of stock"}, headers=headers
        )
        assert skipped.status_code == 200, skipped.text

    await release(client, headers, monkeypatch, release_id, RELEASE_DUE)

    assert await catch_up_rounds(farm_id) == []
    assert not set(await batch_animals(batch_id)) & set(await targets(ccpp))


# ---------------------------------------------------------------------------
# Lock order (health-13 style)
# ---------------------------------------------------------------------------
async def wait_for_lock_waiters(minimum: int, timeout_seconds: float = 10.0) -> None:
    from sqlalchemy import text

    for _ in range(int(timeout_seconds / 0.01)):
        async with get_sessionmaker()() as db:
            blocked = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if blocked >= minimum:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {minimum} lock-waiting requests")


async def test_release_racing_a_dose_on_the_same_round_does_not_deadlock(
    client: httpx.AsyncClient,
) -> None:
    """The release takes ANIMAL(batch) -> release TASK -> round TASKs; a dose
    recorded through the round takes ANIMAL(herd) -> round TASK. With the
    round row parked, both queue on it and both then finish; whichever wins,
    the released animals end up asked for CCPP (joined, or caught up)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers)
    batch_day = today() - timedelta(days=44)
    batch_id = await purchase_batch(client, headers, batch_day, count=2)
    arrivals = await batch_animals(batch_id)
    _protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=today() - timedelta(days=5),
    )
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": ccpp,
            "round_component": "CCPP",
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    assert sorted(preview.json()["target_animal_ids"]) == adults

    holder = get_sessionmaker()()
    await holder.execute(select(Task.id).where(Task.id == ccpp).with_for_update())
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as release_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as dose_client,
    ):
        releasing = asyncio.create_task(
            release_client.post(f"/api/tasks/{release_id}/complete", headers=headers)
        )
        dosing: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            dosing = asyncio.create_task(
                dose_client.post(
                    "/api/health/events",
                    json={
                        "scope": "bucket",
                        "bucket": "FOUNDATION",
                        "expected_animal_ids": adults,
                        "type": "VACCINE",
                        "disease_target": "CCPP",
                        "product_name": "Round dose",
                        "task_id": ccpp,
                    },
                    headers=headers,
                )
            )
            await wait_for_lock_waiters(2)
            await holder.rollback()
            async with asyncio.timeout(20):
                released = await releasing
                dosed = await dosing
        finally:
            await holder.rollback()
            await holder.close()
            for pending in (releasing, dosing):
                if pending is not None and not pending.done():
                    pending.cancel()

    assert released.status_code == 200, released.text
    assert dosed.status_code == 201, dosed.text
    joined = await targets(ccpp)
    if set(arrivals) <= set(joined):
        assert (await task_row(ccpp)).status == "PENDING"
        assert await catch_up_rounds(farm_id) == []
    else:
        (catch_up,) = await catch_up_rounds(farm_id)
        assert set(await targets(catch_up.id)) == set(arrivals)


# ---------------------------------------------------------------------------
# Contracts the catch-up round relies on
# ---------------------------------------------------------------------------
def test_catch_up_round_is_kept_by_retention_and_records_by_its_server_owned_components() -> None:
    assert QUARANTINE_CATCH_UP_ROUND_KEY in CADENCE_HERD_ROUND_KEYS
    task = Task(
        farm_id=1,
        # The display title names HS only by accident of wording; the args decide.
        title="Catch-up after quarantine (batch #7): CCPP, HS — listed animals only",
        title_key=QUARANTINE_CATCH_UP_ROUND_KEY,
        title_args={"batch_id": 7, "components": ["CCPP", HS], "source_task_ids": [3]},
        category="VACCINE",
        due_date=date(2026, 2, 3),
    )
    assert programme_components_for_task(task) == ("CCPP", HS)
    assert target_matches_programme("CCPP", task)
    assert target_matches_programme("HS", task)
    assert not target_matches_programme("PPR", task)


@pytest.mark.parametrize(
    "title_args",
    [
        {"components": ["CCPP"], "source_task_ids": [3]},
        {"batch_id": "7", "components": ["CCPP"], "source_task_ids": [3]},
        {"batch_id": 7, "components": [], "source_task_ids": [3]},
        {"batch_id": 7, "components": ["CCPP"], "source_task_ids": []},
        {"batch_id": 7, "components": ["CCPP"], "source_task_ids": [3], "min_age_months": "4"},
    ],
)
async def test_malformed_catch_up_args_never_snapshot_a_guessed_cohort(
    client: httpx.AsyncClient, title_args: dict[str, object]
) -> None:
    del client
    task = Task(
        farm_id=1,
        title="Catch-up after quarantine (batch #7): CCPP",
        title_key=QUARANTINE_CATCH_UP_ROUND_KEY,
        title_args=title_args,
        category="VACCINE",
        due_date=date(2026, 2, 3),
    )
    async with get_sessionmaker()() as db:
        cohort = await round_cohort_for_task(db, task)
    assert cohort.components == ()


async def test_round_progress_says_which_rounds_the_release_joins_and_counts_only_present_batches(
    client: httpx.AsyncClient,
) -> None:
    """The panel's quarantine note depends on two facts: whether this round
    takes the batch on release (a whole-herd round) or leaves it to a later
    round (young-stock and catch-up rounds), and, for a closed round, which
    quarantine animals were really left off it (hfu-13 re-baseline: their
    batch had arrived by the day a DONE round closed, as the release's
    catch-up rule reads it)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers)
    await dose(client, headers, adults[0], ET, today() - timedelta(days=30))
    earlier = await purchase_batch(client, headers, today() - timedelta(days=20), count=2)
    assert len(await batch_animals(earlier)) == 2
    snapshot_day = today() - timedelta(days=10)
    closed_ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=snapshot_day,
        snapshot_at=ist_morning(snapshot_day),
    )
    # hfu-13 re-baseline: the round closes on its snapshot day (completed_at
    # pinned there; it otherwise reads the wall clock, after the later batch).
    with patch("app.services.tasks.utcnow", return_value=ist_morning(snapshot_day)):
        done = await dose_through_round(client, headers, closed_ccpp, "CCPP", snapshot_day)
    assert done.status_code == 201, done.text
    # Declared after the herd's dose: credited, but left open by the helper.
    open_ccpp = await herd_round(
        farm_id, title_key="ccpp_round", title=CCPP_TITLE, snapshot_day=snapshot_day
    )
    # A second batch arrives after the closed round was declared.
    later = await purchase_batch(client, headers, today() - timedelta(days=5), count=3)
    assert len(await batch_animals(later)) == 3

    async def progress(task_id: int) -> dict[str, object]:
        read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
        assert read.status_code == 200, read.text
        return json_object(read.json())

    pending = await progress(open_ccpp)
    assert (pending["task_status"], pending["quarantine_animals"]) == ("PENDING", 5)
    assert pending["quarantine_joins_on_release"] is True
    closed = await progress(closed_ccpp)
    assert (closed["task_status"], closed["quarantine_animals"]) == ("DONE", 2)
    assert closed["quarantine_joins_on_release"] is True

    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="Booster round: Enterotoxaemia (ET)",
            title_key="young_stock_booster_round",
            title_args={
                "month": _month_name(today()),
                "year": today().year,
                "components": [ET],
                "due_date": today().replace(day=1).isoformat(),
            },
            due_date=today().replace(day=1),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        booster = task.id
    kids_round = await progress(booster)
    assert kids_round["quarantine_animals"] == 5
    assert kids_round["quarantine_joins_on_release"] is False

    # A whole-herd duty not started yet declares the batch once released;
    # skipped before it started, it has no cohort for the release to catch up.
    async with get_sessionmaker()() as db:
        unstarted = Task(
            farm_id=farm_id,
            title=CCPP_TITLE.format(year=today().year),
            title_key="ccpp_round",
            title_args={"year": today().year, "month": "January", "due_date": str(today())},
            due_date=today(),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(unstarted)
        await db.commit()
        unstarted_id = unstarted.id
    before = await progress(unstarted_id)
    assert (before["initialized"], before["quarantine_joins_on_release"]) == (False, True)
    skipped = await client.post(
        f"/api/tasks/{unstarted_id}/skip", json={"reason": "Vaccine out of stock"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    after = await progress(unstarted_id)
    assert (after["task_status"], after["quarantine_joins_on_release"]) == ("SKIPPED", False)


def _month_name(day: date) -> str:
    return (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    )[day.month - 1]
