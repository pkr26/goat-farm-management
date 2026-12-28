"""quarantine-v2 round A, repair 2: the API rows of verification round 2.

* INV7: an owed quarantine drench is booked once, for the next calendar
  day; the cadence sweep (every 5 minutes in production) never moves the
  booking on, so it is due on its own day, and once missed it stays on that
  day (overdue) and is still recorded; her vaccines then follow 7 days after
  the drench (RA-07e with the day-45 sweep; a void before day 11).
* H06-PARTIAL (R24 (1)): the ET follow-up of a tetanus-only booster record is
  the booster's only duty: an owner's skip of it leaves the booster owed and
  never booked again (R38 (2)), and a Qurbani-age male's pulled-forward
  booster catch-up recorded with tetanus alone is not booked a second time
  (R26).

Every date is pinned (quarantine_v2_helpers.pin); records go through the API.
"""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HealthEvent, PurchaseBatch, Task

from .quarantine_v2_helpers import (
    buy,
    day_of,
    farm,
    goat_steps,
    listed_on,
    own_age,
    pin,
    record,
    record_reviewed,
    review,
    step,
    steps,
    sweep,
)
from .test_quarantine_v2_independent import _animal, _release, _task, _work

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
BOUGHT = date(2026, 10, 1)
DRENCH_CATCH_UP = "quarantine_drench_catch_up"
ET_TT_KEYS = frozenset(
    {
        "quarantine_et_dose1",
        "quarantine_et_booster",
        "quarantine_catch_up_et",
        "quarantine_catch_up_et_booster",
    }
)


async def _void_drench(client: httpx.AsyncClient, headers: dict[str, str], animal_id: int) -> None:
    """The owner voids her day-4 drench ('Recorded on the wrong goat'),
    confirming that it lifts the drench's withdrawal if one still runs."""
    async with get_sessionmaker()() as db:
        drench_id = (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.animal_id == animal_id, HealthEvent.type == "DEWORMING"
                )
            )
        ).scalar_one()
    voided = await client.post(
        f"/api/health/events/{drench_id}/void",
        json={
            "reason": "Recorded on the wrong goat",
            "ask_again": False,
            "lift_withdrawal_acknowledged": True,
        },
        headers=headers | {"Idempotency-Key": f"r2-{uuid4()}"},
    )
    assert voided.status_code == 200, voided.text


async def _drench_bookings(batch_id: int) -> list[tuple[date, list[int], bool]]:
    return [
        (task.due_date, listed_on(task), bool((task.title_args or {}).get("late_drench")))
        for task in await goat_steps(batch_id, DRENCH_CATCH_UP)
    ]


# ---------------------------------------------------------------------------
# INV7: the owed drench's booking keeps its day
# ---------------------------------------------------------------------------
async def test_r2_07e_the_day_45_sweep_keeps_the_drench_due_and_the_release_follows_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-07 (e) with the sweep production runs first on day 45: G2's day-4
    drench voided on day 44 is booked for day 45; the day-45 sweep keeps it
    due on day 45 (before repair 2 it moved it to day 46, where the record
    was refused 'not due yet' and the release waited for ever); the release
    is refused while it is pending, the crew records it on day 45, and the
    release goes ahead."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (first, second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 43))
    day44 = pin(monkeypatch, day_of(BOUGHT, 44))
    await _void_drench(client, headers, second)
    await sweep(monkeypatch, farm_id, day44)
    assert await _drench_bookings(batch_id) == [(day_of(BOUGHT, 45), [second], True)]
    day45 = day_of(BOUGHT, 45)
    await sweep(monkeypatch, farm_id, day45)
    await sweep(monkeypatch, farm_id, day45)
    assert await _drench_bookings(batch_id) == [(day45, [second], True)]
    refused = await _release(client, headers, batch_id, monkeypatch, day45)
    assert refused.status_code == 409, refused.text
    [owed] = await goat_steps(batch_id, DRENCH_CATCH_UP)
    pin(monkeypatch, day45)
    saved = await record_reviewed(client, headers, batch_id, owed, on=day45)
    assert saved.status_code == 201, saved.text
    assert [row["animal_id"] for row in saved.json()] == [second]
    released = await _release(client, headers, batch_id, monkeypatch, day45)
    assert released.status_code == 200, released.text
    assert {(await _animal(goat)).current_bucket for goat in (first, second)} == {"MALE_KIDS"}


async def test_r2_a_missed_drench_booking_stays_overdue_and_her_vaccines_follow_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G2's day-4 drench is voided on day 9: the day-9 sweep books it for day
    10, the day-10 sweep keeps it there, and nobody gives it. The day-11 sweep
    leaves it on day 10, overdue (never moved on), and the crew records it on
    day 11. The day-11 PPR, goat pox and FMD steps then hold G2 7 days after
    that drench (give_from day 18), and her catch-ups are booked on day 18."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (first, second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 8))
    day9 = pin(monkeypatch, day_of(BOUGHT, 9))
    await _void_drench(client, headers, second)
    day10 = day_of(BOUGHT, 10)
    await sweep(monkeypatch, farm_id, day9)
    assert await _drench_bookings(batch_id) == [(day10, [second], True)]
    await sweep(monkeypatch, farm_id, day10)
    assert await _drench_bookings(batch_id) == [(day10, [second], True)]
    day11 = day_of(BOUGHT, 11)
    await sweep(monkeypatch, farm_id, day11)
    assert await _drench_bookings(batch_id) == [(day10, [second], True)]
    [owed] = await goat_steps(batch_id, DRENCH_CATCH_UP)
    pin(monkeypatch, day11)
    saved = await record_reviewed(client, headers, batch_id, owed, on=day11)
    assert saved.status_code == 201, saved.text
    assert [row["animal_id"] for row in saved.json()] == [second]
    assert (await _task(owed.id)).status == "DONE"
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        duty = await step(batch_id, key)
        body = await review(client, headers, batch_id, duty, event_date=day11.isoformat())
        assert body["target_animal_ids"] == [first], key
        held = {int(item["animal_id"]): item for item in body["deferred"]}
        assert held[second]["reason"] == "QUARANTINE_DRENCH_SPACING", key
        assert held[second]["give_from"] == day_of(BOUGHT, 18).isoformat(), key
        given = await record(client, headers, batch_id, duty, body["target_animal_ids"], on=day11)
        assert given.status_code == 201, (key, given.text)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 12))
    for key in (
        "quarantine_catch_up_ppr",
        "quarantine_catch_up_goat_pox",
        "quarantine_catch_up_fmd",
    ):
        assert [(task.due_date, listed_on(task)) for task in await goat_steps(batch_id, key)] == [
            (day_of(BOUGHT, 18), [second])
        ], key
    assert await goat_steps(batch_id, DRENCH_CATCH_UP) == []


# ---------------------------------------------------------------------------
# H06-PARTIAL: the ET follow-up is the booster's only duty
# ---------------------------------------------------------------------------
async def _tt_only_booster(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    goats: list[int],
    monkeypatch: pytest.MonkeyPatch,
    task: Task,
    on: date,
) -> Task:
    """Record ``task`` (an ET + TT booster step) with tetanus alone on
    ``on``; returns the ET follow-up it books for the next day."""
    pin(monkeypatch, on)
    body = await review(client, headers, batch_id, task, event_date=on.isoformat())
    assert body["target_animal_ids"] == goats
    saved = await record(client, headers, batch_id, task, goats, on=on, schedule_components=[TT])
    assert saved.status_code == 201, saved.text
    assert {row["schedule_template_name"] for row in saved.json()} == {TT}
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    return follow_up


async def _asked_again(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    goats: list[int],
    on: date,
    *,
    besides: int,
) -> list[tuple[str | None, date, list[int]]]:
    """Every PENDING vaccine step due by ``on`` (the follow-up ``besides``
    excepted) whose review lists one of ``goats`` on ``on``."""
    found: list[tuple[str | None, date, list[int]]] = []
    for task in await steps(batch_id):
        if task.status != "PENDING" or task.category != "VACCINE" or task.id == besides:
            continue
        if task.due_date > on:
            continue
        body = await review(client, headers, batch_id, task, event_date=on.isoformat())
        if set(body["target_animal_ids"]) & set(goats):
            found.append((task.title_key, task.due_date, body["target_animal_ids"]))
    return found


async def test_r2_an_owner_skipped_booster_follow_up_leaves_the_booster_owed_never_rebooked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38 (2) with H06-PARTIAL: the day-25 booster recorded with tetanus
    alone books the ET follow-up for day 26, which is each goat's ET booster.
    The owner skips it with a reason: the planner never books the booster
    again (before repair 2 the skip read as her dose 1, already given, and the
    next sweep booked an ET + TT booster catch-up, asking her tetanus again);
    the booster stays owed and the release accepts the skip."""
    from app.services.quarantine_plan import ET_BOOSTER, PlanState, ensure_catch_ups

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 24))
    day25 = day_of(BOUGHT, 25)
    booster = await step(batch_id, "quarantine_et_booster")
    follow_up = await _tt_only_booster(
        client, headers, batch_id, goats, monkeypatch, booster, day25
    )
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(BOUGHT, 26), goats)
    day26 = pin(monkeypatch, day_of(BOUGHT, 26))
    skipped = await client.post(
        f"/api/tasks/{follow_up.id}/skip",
        json={"reason": "No ET vial this week: the vet gives the booster after release"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    for number in (26, 27, 30, 32, 39):
        await sweep(monkeypatch, farm_id, day_of(BOUGHT, number))
        assert await goat_steps(batch_id, "quarantine_catch_up_et_booster") == [], number
        assert await goat_steps(batch_id, "quarantine_catch_up_et") == [], number
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        result = await ensure_catch_ups(db, batch, business_day=day26)
        items = {goat: result.plans[goat][ET_BOOSTER] for goat in goats}
        await db.rollback()
    assert {(item.state, item.reason) for item in items.values()} == {
        (PlanState.OWED, "OWNER_SKIPPED")
    }
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    released = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert released.status_code == 200, released.text


async def test_r2_a_bakrid_males_tetanus_only_pulled_forward_booster_is_not_booked_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R26 with H06-PARTIAL: Qurbani-age males bought 26 March 2027 (day 25,
    19 April, is Bakrid (17 May) - 28, inside the guard; released on day 45,
    9 May, before Bakrid + 6) have their ET booster pulled forward to day 18.
    That catch-up recorded with tetanus alone books the ET follow-up for day
    19, their booster's only duty: no second booster catch-up is booked for
    day 18 (before repair 2 the pull-forward booked one, so the same goats
    were asked their tetanus twice that day). The follow-up's ET then
    completes their course."""
    from .herd_round_deferrals_helpers import place_bakrid_calendar

    place_bakrid_calendar(monkeypatch)
    bought = date(2027, 3, 26)
    pin(monkeypatch, bought)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, bought, count=2, sex="M", avg_age_months=14)
    for goat in goats:
        await own_age(goat, date(2026, 2, 1), bought)
    await _work(client, headers, batch_id, monkeypatch, through=day_of(bought, 11))
    await sweep(monkeypatch, farm_id, day_of(bought, 12))
    [pulled] = await goat_steps(batch_id, "quarantine_catch_up_et_booster")
    assert (pulled.due_date, listed_on(pulled)) == (day_of(bought, 18), goats)
    day18 = day_of(bought, 18)
    follow_up = await _tt_only_booster(client, headers, batch_id, goats, monkeypatch, pulled, day18)
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(bought, 19), goats)
    await sweep(monkeypatch, farm_id, day18)
    pin(monkeypatch, day18)
    assert await goat_steps(batch_id, "quarantine_catch_up_et_booster") == []
    assert await _asked_again(client, headers, batch_id, goats, day18, besides=follow_up.id) == []
    day19 = pin(monkeypatch, day_of(bought, 19))
    given = await record(
        client,
        headers,
        batch_id,
        follow_up,
        goats,
        on=day19,
        product_name="ET vaccine",
        disease_target=ET,
    )
    assert given.status_code == 201, given.text
    await sweep(monkeypatch, farm_id, day19)
    assert [
        task.title_key
        for task in await steps(batch_id)
        if task.status == "PENDING"
        and task.title_key in ("quarantine_catch_up_et", "quarantine_catch_up_et_booster")
    ] == []
    day25 = pin(monkeypatch, day_of(bought, 25))
    scheduled = await step(batch_id, "quarantine_et_booster")
    body = await review(client, headers, batch_id, scheduled, event_date=day25.isoformat())
    assert body["target_animal_ids"] == []
    assert {item["reason"] for item in body["not_listed"]} == {"COURSE_COMPLETE"}
