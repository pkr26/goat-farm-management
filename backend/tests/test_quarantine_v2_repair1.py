"""quarantine-v2 round A, repair 1: the API rows of the repair plan's matrix.

Verification round 1 found the round's decisions re-derived by each consumer.
The repair gives each one owner, and these rows pin them through the API:

* INV2 closability: ``quarantine_steps.closes_without_dose`` is the only
  definition of an empty set that closes a step; the review publishes it
  (``closes_without_dose``) for a linked batch step on or after its due date,
  the writer applies it (deferred goats and drench-later ticks included);
* INV1/INV6 step closure: ``settle_goat_list_steps`` skips a goat-list step
  nobody it names is left in quarantine for, in the departure's own
  transaction, closes as done ('given since') one whose goats all had its
  dose, and trims the goats a step names to those still owed;
* INV3: RELEASED_TODAY is judged live only and never stored;
* INV4/INV5: the planner judges each candidate day by the rule itself; a
  quarantine tetanus follow-up is never an FMD-spacing ask, while an
  ET-containing ask keeps FMD waiting (and unbooked while it is overdue);
* INV7: an owed drench is booked for the next day; an owner's skip of it
  leaves her vaccines to the vet; one owner per goat-list row;
* INV8: per-goat readers (kidding, breeding) read the batch steps by the list
  rule and the deferral rule on each step's own dose day;
* INV9: an undated stored row is re-judged once its reason ends;
* INV10: no unlinked batch-scope vaccine record reaches a goat in quarantine.

Every date is pinned (quarantine_v2_helpers.pin); records go through the API.
A test that kills a ward goat and then releases records an explained cause.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, PurchaseBatch, Task, VaccineDeferral
from app.services.quarantine_plan import PLAN_CLOSED_SKIP_REASON, refresh_quarantine_plans
from app.services.quarantine_steps import (
    GIVEN_SINCE_CLOSURE,
    GIVEN_SINCE_NOTE,
    GOAT_LIST_EMPTY_SKIP_REASON,
    add_goat_list_step,
)

from .quarantine_v2_helpers import (
    EVENTS,
    PREVIEW,
    buy,
    day_of,
    deferral_rows,
    dose,
    drench_all,
    drench_products,
    farm,
    goat_steps,
    listed_on,
    mark,
    own_age,
    pin,
    record,
    record_reviewed,
    review,
    set_goat,
    step,
    steps,
    sweep,
    tasks_by_key,
)
from .test_animals_extended import post_animal
from .test_quarantine_v2_independent import _animal, _release, _task, _work

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
BOUGHT = date(2026, 10, 1)
NON_EMPTY = "Bulk health events require a non-empty reviewed target snapshot"
NOT_DUE = "This linked health duty is not due yet"
PEN_VACCINE = (
    "The quarantine pen's bought goats take their vaccines from their batch's quarantine "
    "steps: record the dose through the step, or one goat at a time"
)


def _left(body: dict[str, Any]) -> dict[int, tuple[str, str | None]]:
    return {
        int(item["animal_id"]): (str(item["reason"]), item.get("date"))
        for item in body["not_listed"]
    }


def _deferred(body: dict[str, Any]) -> dict[int, str]:
    return {int(item["animal_id"]): str(item["reason"]) for item in body["deferred"]}


async def _one_goat(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, on: date, **extra: object
) -> httpx.Response:
    return await client.post(
        EVENTS,
        json={"scope": "animal", "animal_id": animal_id, "date": on.isoformat(), **extra},
        headers=headers,
    )


async def _vaccinate(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, on: date, template: str
) -> None:
    """One goat's own vaccine record (the vet's per-goat path)."""
    saved = await _one_goat(
        client,
        headers,
        animal_id,
        on,
        type="VACCINE",
        product_name=f"{template} vaccine",
        disease_target=template,
        schedule_template_name=template,
    )
    assert saved.status_code == 201, saved.text


async def _die(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    animal_id: int,
    on: date,
    cause: str = "ACCIDENT",
) -> None:
    died = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": "DEAD", "date": on.isoformat(), "mortality_cause_code": cause},
        headers=headers,
    )
    assert died.status_code == 200, died.text


async def _pending(batch_id: int) -> list[tuple[str | None, date, list[int]]]:
    return [
        (task.title_key, task.due_date, listed_on(task))
        for task in await steps(batch_id)
        if task.status == "PENDING"
    ]


async def _day_4(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    monkeypatch: pytest.MonkeyPatch,
    bought: date = BOUGHT,
    **et_extra: object,
) -> None:
    """Days 1-3 Done; day 4: the drench for its reviewed set, then ET + TT dose
    1 for its reviewed set (``et_extra``: a one-vaccine record)."""
    await _work(client, headers, batch_id, monkeypatch, through=day_of(bought, 3))
    day4 = pin(monkeypatch, day_of(bought, 4))
    await drench_all(client, headers, batch_id, day4)
    et = await step(batch_id, "quarantine_et_dose1")
    extra: dict[str, object] = et_extra or {"disease_target": "ET + TT"}
    saved = await record_reviewed(client, headers, batch_id, et, on=day4, **extra)
    assert saved.status_code == 201, saved.text


async def _plan(batch_id: int, day: date) -> None:
    """The batch's catch-up plan on ``day`` (ensure_catch_ups)."""
    from app.services.quarantine_plan import ensure_catch_ups

    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        await ensure_catch_ups(db, batch, business_day=day)
        await db.commit()


# ---------------------------------------------------------------------------
# INV2: closability (blocking issue 2)
# ---------------------------------------------------------------------------
async def test_ra_01_a_young_doelings_day_11_steps_close_with_no_dose_and_she_is_caught_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-01 (R8 (3), R27, I3): a single New purchase of a doeling with her own
    age entered (3 months; born 1 December 2026), bought 1 March 2027. On day
    11 every vaccine step lists nobody: PPR and goat pox below their age until
    25 March (both templates' 4 months less the live vaccines' 7 days), FMD
    until 18 March (4 months less 14 days). Each review closes with no dose
    (closes_without_dose); each empty record saves no event and closes the
    step. The planner books FMD dose 1 on day 18, its booster on day 39 and PPR
    on day 25; her goat pox is excused (a bought female of 3 months may be in
    kid: owed after release). The day-45 release then succeeds."""
    bought = date(2027, 3, 1)
    pin(monkeypatch, bought)
    headers, _farm_id = await farm(client)
    created = await post_animal(
        client,
        headers,
        {
            "tag_number": "DL-1",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "FOUNDATION",
            "purchase_date": bought.isoformat(),
            "estimated_dob": "2026-12-01",
        },
    )
    assert created.status_code == 201, created.text
    goat = int(created.json()["id"])
    batch_id = int((await _animal(goat)).purchase_batch_id or 0)
    assert batch_id and (await _animal(goat)).own_age_recorded_on == bought
    await _day_4(client, headers, batch_id, monkeypatch, bought)
    day11 = pin(monkeypatch, day_of(bought, 11))
    expected = {
        "quarantine_ppr_vaccine": ("BELOW_AGE", "2027-03-25"),
        "quarantine_goat_pox_vaccine": ("BELOW_AGE", "2027-03-25"),
        "quarantine_fmd_vaccine": ("BELOW_AGE", "2027-03-18"),
    }
    for key, left in expected.items():
        duty = await step(batch_id, key)
        body = await review(client, headers, batch_id, duty, event_date=day11.isoformat())
        assert (body["target_animal_ids"], _left(body), body["deferred"]) == (
            [],
            {goat: left},
            [],
        ), key
        assert body["closes_without_dose"] is True, key
        saved = await record(client, headers, batch_id, duty, [], on=day11)
        assert saved.status_code == 201, (key, saved.text)
        assert saved.json() == []
        assert (await _task(duty.id)).status == "DONE"
    booked = {
        key: [(task.due_date, listed_on(task)) for task in await goat_steps(batch_id, key)]
        for key in (
            "quarantine_catch_up_fmd",
            "quarantine_catch_up_fmd_booster",
            "quarantine_catch_up_ppr",
            "quarantine_catch_up_goat_pox",
        )
    }
    assert booked == {
        "quarantine_catch_up_fmd": [(day_of(bought, 18), [goat])],
        "quarantine_catch_up_fmd_booster": [(day_of(bought, 39), [goat])],
        "quarantine_catch_up_ppr": [(day_of(bought, 25), [goat])],
        "quarantine_catch_up_goat_pox": [],
    }
    await _work(client, headers, batch_id, monkeypatch, through=day_of(bought, 44))
    async with get_sessionmaker()() as db:
        given = {
            (str(name), day)
            for name, day in (
                await db.execute(
                    select(HealthEvent.schedule_template_name, HealthEvent.date).where(
                        HealthEvent.animal_id == goat, HealthEvent.type == "VACCINE"
                    )
                )
            ).all()
        }
    assert {
        ("FMD", day_of(bought, 18)),
        ("FMD", day_of(bought, 39)),
        ("PPR", day_of(bought, 25)),
    } <= given
    released = await _release(client, headers, batch_id, monkeypatch, day_of(bought, 45))
    assert released.status_code == 200, released.text
    assert (await _animal(goat)).current_bucket == "FOUNDATION"


async def test_ra_02_a_booster_step_nobody_is_due_closes_and_never_holds_the_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-02 (R26): Qurbani-age males bought 1 April 2027 get no FMD in
    quarantine (Bakrid on 17 May: the 60-day hold, and the batch is released
    before Bakrid + 6), so on day 39 nobody is due an FMD booster: every goat
    is BOOSTER_NOT_DUE with no date, the review closes with no dose and the
    empty record closes the step; the day-45 release is not held by it."""
    from .herd_round_deferrals_helpers import place_bakrid_calendar

    place_bakrid_calendar(monkeypatch)
    bought = date(2027, 4, 1)
    pin(monkeypatch, bought)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, bought, count=2, sex="M", avg_age_months=14)
    for goat in goats:
        await own_age(goat, date(2026, 2, 1), bought)
    await _work(client, headers, batch_id, monkeypatch, through=day_of(bought, 38))
    assert await goat_steps(batch_id, "quarantine_catch_up_fmd") == []
    day39 = pin(monkeypatch, day_of(bought, 39))
    booster = await step(batch_id, "quarantine_fmd_booster")
    body = await review(client, headers, batch_id, booster, event_date=day39.isoformat())
    assert body["target_animal_ids"] == []
    assert _left(body) == dict.fromkeys(goats, ("BOOSTER_NOT_DUE", None))
    assert body["closes_without_dose"] is True
    saved = await record(client, headers, batch_id, booster, [], on=day39)
    assert saved.status_code == 201, saved.text
    assert (await _task(booster.id)).status == "DONE"
    await _work(client, headers, batch_id, monkeypatch, through=day_of(bought, 44))
    released = await _release(client, headers, batch_id, monkeypatch, day_of(bought, 45))
    assert released.status_code == 200, released.text
    assert {(await _animal(goat)).current_bucket for goat in goats} == {"MALE_KIDS"}


async def test_ra_03_a_full_pen_drench_closes_the_day_4_step_and_dates_the_spacing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-03 (QV-D08, R8 (2)): an unlinked QUARANTINE pen record of the four
    drug groups on day 4 (closantel left out for one goat by a caution) leaves
    every goat off the day-4 step as FULL_COMBINATION; its review closes with
    no dose and the empty record closes it. That pen record is their drench:
    PPR lists every goat on day 11."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    products = await drench_products(client, headers)
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    pen = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": goats,
            "type": "DEWORMING",
            "date": day4.isoformat(),
            "product_ids": [
                products["fenbendazole"],
                products["levamisole"],
                products["ivermectin"],
                products["closantel"],
            ],
            "omitted_products": [{"animal_id": goats[0], "product_id": products["closantel"]}],
        },
        headers=headers,
    )
    assert pen.status_code == 201, pen.text
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == []
    assert {animal: left[0] for animal, left in _left(body).items()} == dict.fromkeys(
        goats, "FULL_COMBINATION"
    )
    assert body["closes_without_dose"] is True
    closed = await record(client, headers, batch_id, drench, [], on=day4)
    assert closed.status_code == 201, closed.text
    assert (await _task(drench.id)).status == "DONE"
    et = await step(batch_id, "quarantine_et_dose1")
    saved = await record_reviewed(client, headers, batch_id, et, on=day4, disease_target="ET + TT")
    assert saved.status_code == 201, saved.text
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    body = await review(client, headers, batch_id, ppr, event_date=day11.isoformat())
    assert (body["target_animal_ids"], body["deferred"]) == (goats, [])


async def test_ra_04_a_goat_list_step_naming_nobody_in_quarantine_is_never_closed_empty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-04 (INV2, I3): a drench catch-up naming only a goat no longer in
    QUARANTINE (inserted directly, past the departure's own closure): its
    review answers 400; an empty linked record is refused (409, no empty
    close for a step whose goats left); the sweep skips it
    (GOAT_LIST_EMPTY_SKIP_REASON)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (stays, gone) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch)
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == gone).values(status="DEAD", status_date=day5)
        )
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        gone_tag = (await db.get(Animal, gone) or Animal()).tag_number
        created = await add_goat_list_step(
            db, batch, "quarantine_drench_catch_up", day5, [(gone, gone_tag)]
        )
        assert created is not None
        catch_up = int(created.id)
        await db.commit()
    task = await _task(catch_up)
    review_body = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": catch_up},
        headers=headers,
    )
    assert review_body.status_code == 400, review_body.text
    assert review_body.json()["detail"] == "No active animals match the given scope"
    empty = await record(client, headers, batch_id, task, [], on=day5)
    assert empty.status_code == 409, empty.text
    assert empty.json()["detail"] == NON_EMPTY
    assert (await _task(catch_up)).status == "PENDING"
    await sweep(monkeypatch, farm_id, day5)
    closed = await _task(catch_up)
    assert (closed.status, closed.skip_reason, closed.skipped_by_id) == (
        "SKIPPED",
        GOAT_LIST_EMPTY_SKIP_REASON,
        None,
    )
    assert (await _animal(stays)).current_bucket == "QUARANTINE"


async def test_ra_06_departures_close_and_trim_the_steps_in_their_own_transaction(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-06 (INV1): G1, not drinking on days 4 and 5 (the vet's duty) and
    drenched on day 6, is spaced off the day-11 doses: her PPR, goat pox and
    FMD catch-ups name her alone on day 18. G2 and G3, marked FAMACHA on day
    11, have PPR and goat pox catch-ups on day 25. G1 dies (PREDATION): her
    day-18 steps close (GOAT_LIST_EMPTY_SKIP_REASON) in that request, and her
    vet duty is swept. G2 dies (ACCIDENT): the day-25 steps stay PENDING,
    naming only G3 in title_args and the English title. The owner's history
    correction moving G3 out of QUARANTINE is refused once a goat-list step
    exists (the protocol has started)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (first, second, third) = await buy(client, headers, BOUGHT, count=3, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    saved = await record(
        client, headers, batch_id, drench, [second, third], on=day4, drench_later_ids=[first]
    )
    assert saved.status_code == 201, saved.text
    et = await step(batch_id, "quarantine_et_dose1")
    saved = await record_reviewed(client, headers, batch_id, et, on=day4, disease_target="ET + TT")
    assert saved.status_code == 201, saved.text
    for number in (5, 6):
        day = pin(monkeypatch, day_of(BOUGHT, number))
        [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
        extra: dict[str, object] = {"drench_later_ids": [first]} if number == 5 else {}
        saved = await record(
            client, headers, batch_id, catch_up, [] if number == 5 else [first], on=day, **extra
        )
        assert saved.status_code == 201, saved.text
    [vet] = await tasks_by_key(farm_id, "quarantine_not_drinking_vet")
    assert vet.animal_id == first
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    await mark(client, headers, ppr, [second, third], ["FAMACHA_4_5"])
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        saved = await record_reviewed(
            client, headers, batch_id, await step(batch_id, key), on=day11
        )
        assert saved.status_code == 201, (key, saved.text)
    lone = {
        key: await goat_steps(batch_id, key)
        for key in (
            "quarantine_catch_up_ppr",
            "quarantine_catch_up_goat_pox",
            "quarantine_catch_up_fmd",
        )
    }
    assert [(task.due_date, listed_on(task)) for task in lone["quarantine_catch_up_fmd"]] == [
        (day_of(BOUGHT, 18), [first])
    ]
    for key in ("quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox"):
        assert [(task.due_date, listed_on(task)) for task in lone[key]] == [
            (day_of(BOUGHT, 18), [first]),
            (day_of(BOUGHT, 25), [second, third]),
        ], key
    day12 = pin(monkeypatch, day_of(BOUGHT, 12))
    await _die(client, headers, first, day12, "PREDATION")
    for key, tasks in lone.items():
        mine = await _task(tasks[0].id)
        assert (mine.status, mine.skip_reason) == ("SKIPPED", GOAT_LIST_EMPTY_SKIP_REASON), key
    assert (await _task(vet.id)).status == "SKIPPED"
    await _die(client, headers, second, day12)
    third_tag = (await _animal(third)).tag_number
    second_tag = (await _animal(second)).tag_number
    for key in ("quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox"):
        left = await _task(lone[key][1].id)
        assert left.status == "PENDING", key
        assert ((left.title_args or {})["animal_ids"], (left.title_args or {})["tags"]) == (
            [third],
            [third_tag],
        ), key
        assert third_tag in left.title and second_tag not in left.title, key
    corrected = await client.post(
        f"/api/animals/{third}/move",
        json={"to_bucket": "MALE_KIDS", "history_override": True, "reason": "Entered wrongly"},
        headers=headers,
    )
    assert corrected.status_code == 409, corrected.text
    assert "protocol has started" in corrected.json()["detail"]
    assert (await _animal(third)).current_bucket == "QUARANTINE"


async def test_ra_07e_a_drench_owed_on_day_44_is_booked_for_day_45_and_holds_the_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-07 (e) (INV7): G2's day-4 drench is voided on day 44: her drench is
    owed again and no step lists her, so the sweep books it for the next
    calendar day, day 45 (planner-owned). The day-45 release is refused while
    it is pending and goes ahead once it is recorded."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (first, second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 43))
    day44 = pin(monkeypatch, day_of(BOUGHT, 44))
    async with get_sessionmaker()() as db:
        drench_id = (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.animal_id == second, HealthEvent.type == "DEWORMING"
                )
            )
        ).scalar_one()
    voided = await client.post(
        f"/api/health/events/{drench_id}/void",
        json={"reason": "Recorded on the wrong goat", "ask_again": False},
        headers=headers | {"Idempotency-Key": f"ra-07e-{uuid4()}"},
    )
    assert voided.status_code == 200, voided.text
    await sweep(monkeypatch, farm_id, day44)
    [owed] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert (owed.due_date, listed_on(owed), (owed.title_args or {}).get("late_drench")) == (
        day_of(BOUGHT, 45),
        [second],
        True,
    )
    refused = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert refused.status_code == 409, refused.text
    day45 = pin(monkeypatch, day_of(BOUGHT, 45))
    saved = await record_reviewed(client, headers, batch_id, owed, on=day45)
    assert saved.status_code == 201, saved.text
    assert [row["animal_id"] for row in saved.json()] == [second]
    released = await _release(client, headers, batch_id, monkeypatch, day45)
    assert released.status_code == 200, released.text
    assert {(await _animal(goat)).current_bucket for goat in (first, second)} == {"MALE_KIDS"}


async def test_ra_08_a_planner_drench_and_a_not_drinking_drench_never_share_a_row(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-08 (INV7, R10): a 6-week kid's late drench is the planner's booking
    on day 25; G, not drinking on day 4, is on the record route's day-5
    catch-up, recorded late on day 24 with nobody drinking. The record books
    G's next catch-up on day 25 as its own row (never merged into the kid's)
    and G's vet duty; a sweep leaves both rows with their goats."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (kid, thirsty, adult) = await buy(client, headers, BOUGHT, count=3, sex="M")
    await own_age(kid, BOUGHT - timedelta(days=42), BOUGHT)
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    saved = await record(
        client, headers, batch_id, drench, [adult], on=day4, drench_later_ids=[thirsty]
    )
    assert saved.status_code == 201, saved.text
    [late, catch_up] = sorted(
        await goat_steps(batch_id, "quarantine_drench_catch_up"), key=lambda task: task.due_date
    )[::-1]
    assert (late.due_date, listed_on(late), (late.title_args or {}).get("late_drench")) == (
        day_of(BOUGHT, 25),
        [kid],
        True,
    )
    assert (catch_up.due_date, listed_on(catch_up)) == (day_of(BOUGHT, 5), [thirsty])
    day24 = pin(monkeypatch, day_of(BOUGHT, 24))
    again = await record(
        client, headers, batch_id, catch_up, [], on=day24, drench_later_ids=[thirsty]
    )
    assert again.status_code == 201, again.text
    await sweep(monkeypatch, farm_id, day24)
    rows = [
        (
            listed_on(task),
            bool((task.title_args or {}).get("late_drench")),
            (task.title_args or {}).get("not_drinking_ids"),
        )
        for task in await goat_steps(batch_id, "quarantine_drench_catch_up")
        if task.due_date == day_of(BOUGHT, 25)
    ]
    assert sorted(rows, key=lambda row: row[1]) == [
        ([thirsty], False, [thirsty]),
        ([kid], True, None),
    ]
    vet = await tasks_by_key(farm_id, "quarantine_not_drinking_vet")
    assert [(task.animal_id, task.status) for task in vet] == [(thirsty, "PENDING")]


async def test_ra_09_an_et_follow_up_given_since_closes_done_with_its_note(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-09 (INV6, R24 (2)): day 4's ET + TT dose 1 recorded with TT alone
    puts both goats on a day-5 ET follow-up; each gets ET on her own record
    on day 5. The day-6 sweep closes the follow-up as done by nobody, with
    title_args closure 'given_since' and the system note."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch, schedule_components=[TT])
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    for goat in goats:
        await _vaccinate(client, headers, goat, day5, ET)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 6))
    closed = await _task(follow_up.id)
    assert (closed.status, closed.completed_by_id, closed.skip_reason) == ("DONE", None, None)
    assert (closed.title_args or {})["closure"] == GIVEN_SINCE_CLOSURE
    assert (closed.title_args or {})["system_note"] == GIVEN_SINCE_NOTE
    assert listed_on(closed) == goats


async def test_ra_10_et_follow_up_holds_fmd_tt_follow_up_never_does(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-10 (INV5, R24; QV-H603 restated). Batch 1: day 4 recorded TT-only,
    so an ET follow-up due day 5. Day 11's FMD step defers both goats (the
    listed ET ask, owed from day 18) and closes empty; no FMD catch-up while
    the follow-up is open. ET on each goat's own record on day 11: the sweep
    closes the follow-up (given since) and books FMD dose 1 on day 18; the
    day-25 booster lists them (their ET is 14 days old). Batch 2: day 4
    recorded ET-only, so a tetanus follow-up: FMD dose 1 is listed on day 11
    (no FMD ask), and the day-25 ET + TT booster's own record closes the
    tetanus follow-up."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    first, first_goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    second, second_goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, first, monkeypatch, schedule_components=[TT])
    await _day_4(client, headers, second, monkeypatch, schedule_components=[ET])
    [et_follow_up] = await goat_steps(first, "quarantine_et_follow_up")
    [tt_follow_up] = await goat_steps(second, "quarantine_tt_follow_up")
    leave = {et_follow_up.id, tt_follow_up.id}
    for batch_id in (first, second):
        await _work(
            client,
            headers,
            batch_id,
            monkeypatch,
            through=day_of(BOUGHT, 10),
            leave=lambda task: task.id in leave,
        )
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    fmd = await step(first, "quarantine_fmd_vaccine")
    body = await review(client, headers, first, fmd, event_date=day11.isoformat())
    assert body["target_animal_ids"] == []
    assert {
        int(item["animal_id"]): (item["reason"], item["give_from"], item["detail"]["variant"])
        for item in body["deferred"]
    } == dict.fromkeys(
        first_goats, ("FMD_CLOSTRIDIAL_SPACING", day_of(BOUGHT, 18).isoformat(), "listed")
    )
    assert body["closes_without_dose"] is True
    assert (await record(client, headers, first, fmd, [], on=day11)).status_code == 201
    await sweep(monkeypatch, farm_id, day11)
    assert await goat_steps(first, "quarantine_catch_up_fmd") == []
    for goat in first_goats:
        await _vaccinate(client, headers, goat, day11, ET)
    await sweep(monkeypatch, farm_id, day11)
    closed = await _task(et_follow_up.id)
    assert (closed.status, (closed.title_args or {}).get("closure")) == ("DONE", "given_since")
    assert [
        (task.due_date, listed_on(task))
        for task in await goat_steps(first, "quarantine_catch_up_fmd")
    ] == [(day_of(BOUGHT, 18), first_goats)]
    other = await step(second, "quarantine_fmd_vaccine")
    body = await review(client, headers, second, other, event_date=day11.isoformat())
    assert (body["target_animal_ids"], body["deferred"]) == (second_goats, [])
    await _work(
        client,
        headers,
        second,
        monkeypatch,
        through=day_of(BOUGHT, 24),
        leave=lambda task: task.id in leave,
    )
    await _work(client, headers, first, monkeypatch, through=day_of(BOUGHT, 24))
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    booster = await step(first, "quarantine_et_booster")
    body = await review(client, headers, first, booster, event_date=day25.isoformat())
    assert body["target_animal_ids"] == first_goats
    tt_booster = await step(second, "quarantine_et_booster")
    saved = await record_reviewed(
        client, headers, second, tt_booster, on=day25, disease_target="ET + TT"
    )
    assert saved.status_code == 201, saved.text
    closed = await _task(tt_follow_up.id)
    assert (closed.status, (closed.title_args or {}).get("closure")) == ("DONE", "given_since")


async def test_ra_11_the_release_settles_a_tt_follow_up_given_since_before_closing_the_rest(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-11 (INV6, R24 (4)): at the release, (a) a tetanus follow-up whose
    goat had tetanus since (the day-25 ET + TT booster), with no sweep since,
    closes as done 'given since', never 'Not given in quarantine'; (b) one
    whose tetanus was never given closes SKIPPED 'Not given in quarantine';
    (c) a release refused for a pending step rolls both back."""
    from app.services.tasks import TT_NOT_GIVEN_IN_QUARANTINE_SKIP_REASON

    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (given, never) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        tags = {
            animal.id: animal.tag_number
            for animal in (
                await db.execute(select(Animal).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        }
        since_booster = await add_goat_list_step(
            db,
            batch,
            "quarantine_tt_follow_up",
            day_of(BOUGHT, 44),
            [(given, tags[given])],
            since=day_of(BOUGHT, 20).isoformat(),
        )
        not_since = await add_goat_list_step(
            db,
            batch,
            "quarantine_tt_follow_up",
            day_of(BOUGHT, 43),
            [(never, tags[never])],
            since=day_of(BOUGHT, 43).isoformat(),
        )
        # A drench catch-up still to give (round A's release waits for it).
        pending = await add_goat_list_step(
            db, batch, "quarantine_drench_catch_up", day_of(BOUGHT, 44), [(never, tags[never])]
        )
        assert since_booster is not None and not_since is not None and pending is not None
        ids = (int(since_booster.id), int(not_since.id), int(pending.id))
        await db.commit()
    assert ids[0] != ids[1]
    refused = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert refused.status_code == 409, refused.text
    assert [(await _task(task_id)).status for task_id in ids] == ["PENDING"] * 3
    day45 = pin(monkeypatch, day_of(BOUGHT, 45))
    # The owner skips the drench catch-up (R38 (2)); no record runs the plan,
    # so the release's own closure rule settles the follow-ups.
    skipped = await client.post(
        f"/api/tasks/{ids[2]}/skip",
        json={"reason": "The vet drenches him after release"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    assert (await _task(ids[0])).status == "PENDING"
    released = await _release(client, headers, batch_id, monkeypatch, day45)
    assert released.status_code == 200, released.text
    done = await _task(ids[0])
    assert (done.status, (done.title_args or {}).get("closure"), done.skip_reason) == (
        "DONE",
        "given_since",
        None,
    )
    closed_tt = await _task(ids[1])
    assert (closed_tt.status, closed_tt.skip_reason) == (
        "SKIPPED",
        TT_NOT_GIVEN_IN_QUARANTINE_SKIP_REASON,
    )


# ---------------------------------------------------------------------------
# INV4, INV5: FMD and the clostridial asks (blocking issue 8)
# ---------------------------------------------------------------------------
async def test_ra_13_et_out_of_stock_fmd_waits_unbooked_then_follows_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-13 (I4, INV4, INV5): ET out of stock: day 4 recorded TT-only, so an
    ET follow-up due day 5, left open to day 20. Day 11's FMD step defers both
    goats (the listed ET ask, owed from day 18) and closes empty; while the
    follow-up is overdue no FMD catch-up is booked, sweep after sweep. ET is
    recorded through the follow-up on day 20: then the ET booster catch-up on
    day 39, FMD dose 1 on day 30 (25 is the ET day) and the FMD booster on
    day 53; each FMD catch-up lists its goats on its own day; the round-A
    release on day 45 waits for them."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch, schedule_components=[TT])
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")

    def open_follow_up(task: Task) -> bool:
        return task.id == follow_up.id

    await _work(
        client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 10), leave=open_follow_up
    )
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    fmd = await step(batch_id, "quarantine_fmd_vaccine")
    body = await review(client, headers, batch_id, fmd, event_date=day11.isoformat())
    assert _deferred(body) == dict.fromkeys(goats, "FMD_CLOSTRIDIAL_SPACING")
    assert {item["give_from"] for item in body["deferred"]} == {day_of(BOUGHT, 18).isoformat()}
    assert body["closes_without_dose"] is True
    assert (await record(client, headers, batch_id, fmd, [], on=day11)).status_code == 201
    await _work(
        client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 19), leave=open_follow_up
    )
    for number in (12, 18, 19):
        await sweep(monkeypatch, farm_id, day_of(BOUGHT, number))
        assert await goat_steps(batch_id, "quarantine_catch_up_fmd") == [], number
    day20 = pin(monkeypatch, day_of(BOUGHT, 20))
    saved = await record_reviewed(
        client, headers, batch_id, await _task(follow_up.id), on=day20, disease_target=ET
    )
    assert saved.status_code == 201, saved.text
    booked = {
        key: [(task.due_date, listed_on(task)) for task in await goat_steps(batch_id, key)]
        for key in (
            "quarantine_catch_up_et_booster",
            "quarantine_catch_up_fmd",
            "quarantine_catch_up_fmd_booster",
        )
    }
    assert booked == {
        "quarantine_catch_up_et_booster": [(day_of(BOUGHT, 39), goats)],
        "quarantine_catch_up_fmd": [(day_of(BOUGHT, 30), goats)],
        "quarantine_catch_up_fmd_booster": [(day_of(BOUGHT, 53), goats)],
    }
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 29))
    day30 = pin(monkeypatch, day_of(BOUGHT, 30))
    [catch_up] = await goat_steps(batch_id, "quarantine_catch_up_fmd")
    body = await review(client, headers, batch_id, catch_up, event_date=day30.isoformat())
    assert (body["target_animal_ids"], body["deferred"]) == (goats, [])
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    refused = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert refused.status_code == 409, refused.text


async def test_ra_13b_an_open_et_tt_step_holds_fmd_unbooked_until_it_is_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-13B (I4, INV4): ET + TT and ET both out of stock: the day-4 ET + TT
    step stays PENDING to day 20 and is recorded ET + TT then. Day 11's FMD
    is deferred and no FMD catch-up is booked before day 20; then FMD dose 1
    on day 30, the ET booster on day 39 and the FMD booster on day 53, and no
    FMD catch-up is refused on its own day."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et = await step(batch_id, "quarantine_et_dose1")

    def no_et(task: Task) -> bool:
        return task.id == et.id

    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 10), leave=no_et)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    fmd = await step(batch_id, "quarantine_fmd_vaccine")
    body = await review(client, headers, batch_id, fmd, event_date=day11.isoformat())
    assert _deferred(body) == dict.fromkeys(goats, "FMD_CLOSTRIDIAL_SPACING")
    assert (await record(client, headers, batch_id, fmd, [], on=day11)).status_code == 201
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 19), leave=no_et)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 19))
    assert await goat_steps(batch_id, "quarantine_catch_up_fmd") == []
    day20 = pin(monkeypatch, day_of(BOUGHT, 20))
    saved = await record_reviewed(client, headers, batch_id, et, on=day20, disease_target="ET + TT")
    assert saved.status_code == 201, saved.text
    booked = {
        key: [task.due_date for task in await goat_steps(batch_id, key)]
        for key in (
            "quarantine_catch_up_fmd",
            "quarantine_catch_up_et_booster",
            "quarantine_catch_up_fmd_booster",
        )
    }
    assert booked == {
        "quarantine_catch_up_fmd": [day_of(BOUGHT, 30)],
        "quarantine_catch_up_et_booster": [day_of(BOUGHT, 39)],
        "quarantine_catch_up_fmd_booster": [day_of(BOUGHT, 53)],
    }
    for key in ("quarantine_catch_up_fmd", "quarantine_catch_up_fmd_booster"):
        [task] = await goat_steps(batch_id, key)
        await _work(
            client,
            headers,
            batch_id,
            monkeypatch,
            through=task.due_date - timedelta(days=1),
        )
        pin(monkeypatch, task.due_date)
        body = await review(client, headers, batch_id, task, event_date=task.due_date.isoformat())
        assert (body["target_animal_ids"], body["deferred"]) == (goats, []), key
        saved = await record(client, headers, batch_id, task, goats, on=task.due_date)
        assert saved.status_code == 201, saved.text


async def test_ra_13c_an_overdue_et_booster_holds_the_fmd_booster_until_it_is_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-13C (I4, INV5): FMD dose 1 given on day 11; the day-25 ET booster
    left unrecorded (stock-out) until day 41. The day-39 FMD booster step
    defers the goats (the listed, overdue ET booster) and closes empty; no FMD
    booster catch-up exists until day 41; after the ET booster on day 41 the
    FMD booster catch-up is booked on day 53."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    booster = None
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 24))
    booster = await step(batch_id, "quarantine_et_booster")

    def no_et(task: Task) -> bool:
        return booster is not None and task.id == booster.id

    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 38), leave=no_et)
    day39 = pin(monkeypatch, day_of(BOUGHT, 39))
    fmd_booster = await step(batch_id, "quarantine_fmd_booster")
    body = await review(client, headers, batch_id, fmd_booster, event_date=day39.isoformat())
    assert _deferred(body) == dict.fromkeys(goats, "FMD_CLOSTRIDIAL_SPACING")
    assert body["closes_without_dose"] is True
    assert (await record(client, headers, batch_id, fmd_booster, [], on=day39)).status_code == 201
    for number in (39, 40):
        await sweep(monkeypatch, farm_id, day_of(BOUGHT, number))
        assert await goat_steps(batch_id, "quarantine_catch_up_fmd_booster") == [], number
    day41 = pin(monkeypatch, day_of(BOUGHT, 41))
    saved = await record_reviewed(
        client, headers, batch_id, booster, on=day41, disease_target="ET + TT"
    )
    assert saved.status_code == 201, saved.text
    assert [
        (task.due_date, listed_on(task))
        for task in await goat_steps(batch_id, "quarantine_catch_up_fmd_booster")
    ] == [(day_of(BOUGHT, 53), goats)]


async def test_ra_13e_an_overdue_et_catch_up_closes_the_fmd_booking_until_et_is_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-13E (INV4): G1, feverish on days 4 and 11, owes ET dose 1 on a
    day-18 catch-up, and her FMD dose 1 (deferred on day 11) is booked on day
    39 (a week clear of her ET doses on days 18 and 32). On day 18 the
    catch-up is touched (a FAMACHA mark, which never stops ET) and left
    unrecorded (no ET vial): on day 19 it is overdue, the sweep
    closes the untouched FMD booking (PLAN_CLOSED) and her FMD waits. (An
    untouched catch-up of the planner's would be re-dated instead.) ET is
    given on day 22 through the catch-up: FMD dose 1 on day 30 and its
    booster on day 53, and day 30's FMD review lists her."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (hot, cool) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et = await step(batch_id, "quarantine_et_dose1")
    await mark(client, headers, et, [hot], ["FEVER"], temperature_c=40.4)
    saved = await record_reviewed(client, headers, batch_id, et, on=day4, disease_target="ET + TT")
    assert saved.status_code == 201, saved.text
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 10))
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    fmd = await step(batch_id, "quarantine_fmd_vaccine")
    saved = await record_reviewed(client, headers, batch_id, fmd, on=day11)
    assert saved.status_code == 201, saved.text
    assert hot not in {row["animal_id"] for row in saved.json()}
    [et_catch_up] = await goat_steps(batch_id, "quarantine_catch_up_et")
    assert et_catch_up.due_date == day11
    await mark(client, headers, et_catch_up, [hot], ["FEVER"], temperature_c=40.2)
    closed = await record(
        client, headers, batch_id, et_catch_up, [], on=day11, disease_target="ET + TT"
    )
    assert closed.status_code == 201, closed.text
    [et_again] = await goat_steps(batch_id, "quarantine_catch_up_et")
    assert (et_again.due_date, listed_on(et_again)) == (day_of(BOUGHT, 18), [hot])
    # Her ET booster is booked 14 days after the day-18 dose 1 (day 32), so
    # her FMD dose 1 keeps a week from both: day 39.
    [fmd_booking] = await goat_steps(batch_id, "quarantine_catch_up_fmd")
    assert (fmd_booking.due_date, listed_on(fmd_booking)) == (day_of(BOUGHT, 39), [hot])

    def keep_et(task: Task) -> bool:
        return task.id == et_again.id

    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 17), leave=keep_et)
    pin(monkeypatch, day_of(BOUGHT, 18))
    await mark(client, headers, et_again, [hot], ["FAMACHA_4_5"])
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 19))
    gone = await _task(fmd_booking.id)
    assert (gone.status, gone.skip_reason) == ("SKIPPED", PLAN_CLOSED_SKIP_REASON)
    assert await goat_steps(batch_id, "quarantine_catch_up_fmd") == []
    assert (await _task(et_again.id)).due_date == day_of(BOUGHT, 18)
    day22 = pin(monkeypatch, day_of(BOUGHT, 22))
    saved = await record_reviewed(
        client, headers, batch_id, et_again, on=day22, disease_target="ET + TT"
    )
    assert saved.status_code == 201, saved.text
    assert [row["animal_id"] for row in saved.json()] == [hot]
    assert [
        (task.due_date, listed_on(task))
        for task in await goat_steps(batch_id, "quarantine_catch_up_fmd")
    ] == [(day_of(BOUGHT, 30), [hot])]
    assert [
        task.due_date for task in await goat_steps(batch_id, "quarantine_catch_up_fmd_booster")
    ] == [day_of(BOUGHT, 53)]
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 29))
    day30 = pin(monkeypatch, day_of(BOUGHT, 30))
    [fmd_catch_up] = await goat_steps(batch_id, "quarantine_catch_up_fmd")
    body = await review(client, headers, batch_id, fmd_catch_up, event_date=day30.isoformat())
    assert (body["target_animal_ids"], body["deferred"]) == ([hot], [])
    assert cool not in body["target_animal_ids"]


async def test_ra_16a_the_loader_counts_an_et_follow_up_never_a_tt_follow_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-16 (a) (INV5): goats on a pending ET follow-up (day 4's ET + TT
    recorded TT-only) and a pending tetanus follow-up that lists them (its
    tetanus asked since day 5), both due day 5, judged on day 11: the facts
    loader's clostridial asks hold the ET follow-up and never the tetanus
    follow-up."""
    from app.services.health_rounds import load_deferral_facts
    from app.services.vaccine_deferrals import ListKind

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch, schedule_components=[TT])
    [et_follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    assert listed_on(et_follow_up) == goats
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        await add_goat_list_step(
            db,
            batch,
            "quarantine_tt_follow_up",
            day_of(BOUGHT, 5),
            [(goat, f"T{goat}") for goat in goats],
            since=day_of(BOUGHT, 5).isoformat(),
        )
        await db.commit()
    [tt_follow_up] = await goat_steps(batch_id, "quarantine_tt_follow_up")
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    tt_review = await review(client, headers, batch_id, tt_follow_up, event_date=day11.isoformat())
    assert tt_review["target_animal_ids"] == goats
    async with get_sessionmaker()() as db:
        facts = await load_deferral_facts(
            db, farm_id, goats, [day11], ["FMD"], today=day11, kind=ListKind.BATCH
        )
    for goat in goats:
        assert {ask.title_key for ask in facts[goat].clostridial_asks} == {
            "quarantine_et_follow_up"
        }, goat


async def test_ra_17_no_released_today_row_is_stored_and_released_goats_are_dosed_next_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-17 (INV3, R32, amendment A1; QV-R08 restated): a batch released on
    day 45 while a CCPP round (a programme the protocol does not give) is
    open. On the release day the round lists the released goats but stores
    no RELEASED_TODAY row: its review leaves them out live (RELEASED_TODAY,
    owed from day 46), an unlinked vaccine record for one of them is refused
    (409), and the cadence refresh writes no row. A fitness mark on the round
    stores FITNESS. From day 46 the round lists and doses the others."""
    from .herd_round_deferrals_helpers import animal as herd_animal
    from .test_hfu_02_release_rounds import herd_round

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    await herd_animal(client, headers, "HERD-1")
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    day45 = day_of(BOUGHT, 45)
    round_id = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title="CCPP round ({year})",
        snapshot_day=day_of(BOUGHT, 40),
    )
    released = await _release(client, headers, batch_id, monkeypatch, day45)
    assert released.status_code == 200, released.text
    rows = await deferral_rows(round_id)
    assert [row for row in rows if row.reason == "RELEASED_TODAY"] == []
    pin(monkeypatch, day45)
    body = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": round_id,
            "round_component": "CCPP",
            "event_date": day45.isoformat(),
        },
        headers=headers,
    )
    assert body.status_code == 200, body.text
    left = {
        int(item["animal_id"]): (item["reason"], item["give_from"], item["stored"])
        for item in body.json()["deferred"]
    }
    assert left == dict.fromkeys(goats, ("RELEASED_TODAY", day_of(BOUGHT, 46).isoformat(), False))
    refused = await _one_goat(
        client,
        headers,
        goats[0],
        day45,
        type="VACCINE",
        product_name="CCPP vaccine",
        disease_target="CCPP",
        schedule_template_name="CCPP",
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["reasons"] == ["RELEASED_TODAY"]
    await sweep(monkeypatch, farm_id, day45)
    assert [row for row in await deferral_rows(round_id) if row.reason == "RELEASED_TODAY"] == []
    pin(monkeypatch, day45)
    marked = await mark(
        client, headers, await _task(round_id), [goats[1]], ["FEVER"], temperature_c=40.3
    )
    assert marked
    stored = {(row.animal_id, row.reason) for row in await deferral_rows(round_id)}
    assert (goats[1], "FITNESS") in stored
    assert not any(reason == "RELEASED_TODAY" for _animal_id, reason in stored)
    day46 = pin(monkeypatch, day_of(BOUGHT, 46))
    body = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": round_id,
            "round_component": "CCPP",
            "event_date": day46.isoformat(),
        },
        headers=headers,
    )
    assert body.status_code == 200, body.text
    assert set(body.json()["target_animal_ids"]) >= {goats[0], goats[2]}
    assert goats[1] not in body.json()["target_animal_ids"]


async def test_ra_22_a_sweep_with_nothing_to_change_reports_no_change(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-22: two sweeps in a row with a pending, unchanged catch-up: the
    second refresh_quarantine_plans returns 0 (the cadence commits only on a
    real change)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (hot, _cool) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    await mark(client, headers, ppr, [hot], ["FEVER"], temperature_c=40.5)
    saved = await record_reviewed(client, headers, batch_id, ppr, on=day11)
    assert saved.status_code == 201, saved.text
    assert await goat_steps(batch_id, "quarantine_catch_up_ppr")
    day12 = day_of(BOUGHT, 12)
    counts: list[int] = []
    for _sweep in range(2):
        async with get_sessionmaker()() as db:
            counts.append(await refresh_quarantine_plans(db, farm_id, day12))
            await db.commit()
    assert counts[1] == 0, counts


# ---------------------------------------------------------------------------
# INV2 edges (RA-29 to RA-31)
# ---------------------------------------------------------------------------
async def test_ra_29_a_not_drinking_record_saves_with_no_drench_and_books_tomorrow(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-29 (INV2, R10): a one-goat batch whose goat is not drinking on day 4:
    the day-4 review lists her (closes_without_dose false); the record with
    nobody dosed and her ticked 'drench later' saves (201), as does the day-5
    catch-up's with the same tick; the day-5 and day-6 catch-ups are booked
    and she gets the vet's look."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (goat,) = await buy(client, headers, BOUGHT, count=1, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert (body["target_animal_ids"], body["closes_without_dose"]) == ([goat], False)
    saved = await record(client, headers, batch_id, drench, [], on=day4, drench_later_ids=[goat])
    assert saved.status_code == 201, saved.text
    assert saved.json() == []
    [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert catch_up.due_date == day_of(BOUGHT, 5)
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    again = await record(client, headers, batch_id, catch_up, [], on=day5, drench_later_ids=[goat])
    assert again.status_code == 201, again.text
    [next_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert (next_up.due_date, listed_on(next_up)) == (day_of(BOUGHT, 6), [goat])
    vet = await tasks_by_key(farm_id, "quarantine_not_drinking_vet")
    assert [(task.animal_id, task.status) for task in vet] == [(goat, "PENDING")]


async def test_ra_30_an_all_deferred_goat_pox_step_closes_with_no_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-30 (INV2; HRDS-B-GOATPOX-DUTY): the default all-female batch's day-11
    goat pox step defers every goat (bought females may be in kid): the review
    closes with no dose, and the empty record saves and closes the step."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="F")
    await _day_4(client, headers, batch_id, monkeypatch)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    pox = await step(batch_id, "quarantine_goat_pox_vaccine")
    body = await review(client, headers, batch_id, pox, event_date=day11.isoformat())
    assert body["target_animal_ids"] == []
    assert _deferred(body) == dict.fromkeys(goats, "LIVE_VACCINE_POSSIBLE_PREGNANCY")
    assert body["closes_without_dose"] is True
    saved = await record(client, headers, batch_id, pox, [], on=day11)
    assert saved.status_code == 201, saved.text
    assert (await _task(pox.id)).status == "DONE"


async def test_ra_31_a_step_reviewed_before_its_day_never_offers_a_close(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-31 (INV2): the day-39 FMD booster reviewed on day 11, when every goat
    is BOOSTER_NOT_DUE: closes_without_dose false; an empty record that day
    is refused (the duty is not due yet)."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    booster = await step(batch_id, "quarantine_fmd_booster")
    body = await review(client, headers, batch_id, booster, event_date=day11.isoformat())
    assert body["target_animal_ids"] == []
    assert {reason for reason, _date in _left(body).values()} == {"BOOSTER_NOT_DUE"}
    assert set(_left(body)) == set(goats)
    assert body["closes_without_dose"] is False
    early = await record(client, headers, batch_id, booster, [], on=day11)
    assert early.status_code == 409, early.text
    assert early.json()["detail"] == NOT_DUE
    assert (await _task(booster.id)).status == "PENDING"


# ---------------------------------------------------------------------------
# INV9: undated rows (RA-32, RA-33) and INV7 owner skips (RA-44)
# ---------------------------------------------------------------------------
async def _drench_late(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    monkeypatch: pytest.MonkeyPatch,
    late: int,
    on_time: list[int],
) -> None:
    """Day 4: ``late`` not drinking (drench later); ET + TT dose 1 for all."""
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    saved = await record(
        client, headers, batch_id, drench, on_time, on=day4, drench_later_ids=[late]
    )
    assert saved.status_code == 201, saved.text
    et = await step(batch_id, "quarantine_et_dose1")
    saved = await record_reviewed(client, headers, batch_id, et, on=day4, disease_target="ET + TT")
    assert saved.status_code == 201, saved.text


async def _day_11_steps(
    client: httpx.AsyncClient, headers: dict[str, str], batch_id: int, day11: date
) -> None:
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        saved = await record_reviewed(
            client, headers, batch_id, await step(batch_id, key), on=day11
        )
        assert saved.status_code == 201, (key, saved.text)


async def test_ra_32_an_owed_drench_row_is_rejudged_once_she_is_drenched(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-32 (INV9, R25): G2 not drinking on day 4; the day-11 steps store
    owed-drench rows with no give_from for her; she is drenched on day 12.
    Sweeps on days 12 and 13 book her PPR and goat pox on day 25 (day 18 is
    within 6 days of the drench), FMD dose 1 on day 32 (25 is the ET day; 30
    within 6 days after the day-25 booster) and its booster on day 53."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (first, second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _drench_late(client, headers, batch_id, monkeypatch, second, [first])
    [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    await _work(
        client,
        headers,
        batch_id,
        monkeypatch,
        through=day_of(BOUGHT, 10),
        leave=lambda task: task.id == catch_up.id,
    )
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    await _day_11_steps(client, headers, batch_id, day11)
    rows = [
        (row.animal_id, row.reason, row.give_from)
        for key in ("quarantine_ppr_vaccine", "quarantine_fmd_vaccine")
        for row in await deferral_rows((await step(batch_id, key, status=None)).id)
    ]
    assert rows == [(second, "QUARANTINE_DRENCH_SPACING", None)] * 2
    day12 = pin(monkeypatch, day_of(BOUGHT, 12))
    saved = await record(client, headers, batch_id, catch_up, [second], on=day12)
    assert saved.status_code == 201, saved.text
    await sweep(monkeypatch, farm_id, day12)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 13))
    hers = {
        key: [
            task.due_date for task in await goat_steps(batch_id, key) if second in listed_on(task)
        ]
        for key in (
            "quarantine_catch_up_ppr",
            "quarantine_catch_up_goat_pox",
            "quarantine_catch_up_fmd",
            "quarantine_catch_up_fmd_booster",
        )
    }
    assert hers == {
        "quarantine_catch_up_ppr": [day_of(BOUGHT, 25)],
        "quarantine_catch_up_goat_pox": [day_of(BOUGHT, 25)],
        "quarantine_catch_up_fmd": [day_of(BOUGHT, 32)],
        "quarantine_catch_up_fmd_booster": [day_of(BOUGHT, 53)],
    }


async def test_ra_33_a_hold_row_is_rejudged_once_the_hold_is_lifted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-33 (INV9, R25, R37): G2 held (movement_restricted) on day 11: the
    day-11 steps store DISEASE_HOLD rows with no date for her, and nothing is
    booked while she is held. The hold is lifted on day 15: PPR, goat pox and
    FMD dose 1 catch-ups on day 18, the FMD booster on day 39."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (_first, second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch)
    await set_goat(second, movement_restricted=True, restriction_reason="Vet hold: cough")
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    await _day_11_steps(client, headers, batch_id, day11)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 12))
    assert [entry for entry in await _pending(batch_id) if second in entry[2]] == []
    await set_goat(second, movement_restricted=False, restriction_reason=None)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 15))
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 16))
    hers = {
        key: [
            task.due_date for task in await goat_steps(batch_id, key) if second in listed_on(task)
        ]
        for key in (
            "quarantine_catch_up_ppr",
            "quarantine_catch_up_goat_pox",
            "quarantine_catch_up_fmd",
            "quarantine_catch_up_fmd_booster",
        )
    }
    assert hers == {
        "quarantine_catch_up_ppr": [day_of(BOUGHT, 18)],
        "quarantine_catch_up_goat_pox": [day_of(BOUGHT, 18)],
        "quarantine_catch_up_fmd": [day_of(BOUGHT, 18)],
        "quarantine_catch_up_fmd_booster": [day_of(BOUGHT, 39)],
    }


async def test_ra_44_an_owner_skipped_drench_catch_up_leaves_her_vaccines_to_the_vet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-44 (INV7, R25 (2), R38 (2)): G2 not drinking on day 4; the owner
    skips her day-5 drench catch-up. Worked to day 44 with sweeps: G2 gets a
    PENDING unplanned-dose vet duty naming PPR, Goat Pox and FMD; no drench
    catch-up is booked again; her day-11 rows stay (owed after release); the
    round-A release accepts the skip."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (first, second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _drench_late(client, headers, batch_id, monkeypatch, second, [first])
    pin(monkeypatch, day_of(BOUGHT, 5))
    [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    skipped = await client.post(
        f"/api/tasks/{catch_up.id}/skip",
        json={"reason": "Vet: weak, no drench in quarantine"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    for number in (11, 18, 25, 32, 39, 44):
        await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, number))
        await sweep(monkeypatch, farm_id, day_of(BOUGHT, number))
    assert await goat_steps(batch_id, "quarantine_drench_catch_up") == []
    [vet] = await tasks_by_key(farm_id, "quarantine_unplanned_dose_vet")
    assert (vet.animal_id, vet.status) == (second, "PENDING")
    assert sorted((vet.title_args or {})["programmes"]) == ["FMD", "Goat Pox", "PPR"]
    async with get_sessionmaker()() as db:
        kept = (
            (
                await db.execute(
                    select(VaccineDeferral.programme).where(VaccineDeferral.animal_id == second)
                )
            )
            .scalars()
            .all()
        )
    assert {"PPR", "Goat Pox", "FMD"} <= set(kept)
    released = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert released.status_code == 200, released.text


# ---------------------------------------------------------------------------
# INV10: no unlinked batch-scope vaccine record (RA-34)
# ---------------------------------------------------------------------------
async def test_ra_34_an_unlinked_batch_scope_vaccine_record_is_refused_in_quarantine(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-34 (INV10, R11): an unlinked batch-scope PPR record on day 11 for a
    batch with a kid PPR is not applicable to: 422 (its doses come through the
    steps), nobody dosed. After the release, batch scope has no quarantine
    target: the review finds nobody and an empty record is refused."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (kid, adult) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await own_age(kid, BOUGHT - timedelta(days=50), BOUGHT)
    await _day_4(client, headers, batch_id, monkeypatch)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    linked = await review(
        client,
        headers,
        batch_id,
        await step(batch_id, "quarantine_ppr_vaccine"),
        event_date=day11.isoformat(),
    )
    assert _left(linked)[kid][0] == "NOT_APPLICABLE"
    unlinked = {
        "scope": "batch",
        "purchase_batch_id": batch_id,
        "type": "VACCINE",
        "date": day11.isoformat(),
        "product_name": "Raksha PPR",
        "disease_target": "PPR",
        "schedule_template_name": "PPR",
    }
    saved = await client.post(
        EVENTS, json={**unlinked, "expected_animal_ids": [kid, adult]}, headers=headers
    )
    assert saved.status_code == 422, saved.text
    assert saved.json()["detail"] == PEN_VACCINE
    async with get_sessionmaker()() as db:
        dosed = (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.purchase_batch_id == batch_id,
                    HealthEvent.schedule_template_name == "PPR",
                )
            )
        ).all()
    assert dosed == []
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    day45 = day_of(BOUGHT, 45)
    assert (await _release(client, headers, batch_id, monkeypatch, day45)).status_code == 200
    pin(monkeypatch, day_of(BOUGHT, 46))
    after = await client.post(
        PREVIEW, json={"scope": "batch", "purchase_batch_id": batch_id}, headers=headers
    )
    assert after.status_code == 400, after.text
    empty = await client.post(
        EVENTS,
        json={**unlinked, "date": day_of(BOUGHT, 46).isoformat(), "expected_animal_ids": []},
        headers=headers,
    )
    assert empty.status_code == 409, empty.text
    assert empty.json()["detail"] == NON_EMPTY


# ---------------------------------------------------------------------------
# INV6: settle (RA-35, RA-36, RA-38, RA-39)
# ---------------------------------------------------------------------------
async def test_ra_35_settle_trims_a_mixed_step_and_an_open_step(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-35 (INV6, INV1): a tetanus follow-up naming three goats: one dies,
    the other two get tetanus on their own records: it closes as done 'given
    since', naming the two still there. An ET follow-up naming two goats, one
    given ET on her own record: it stays PENDING, naming (title_args and its
    English title) only the goat still owed."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    tt_batch, (one, two, three) = await buy(client, headers, BOUGHT, count=3, sex="M")
    et_batch, (owed, dosed) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, tt_batch, monkeypatch, schedule_components=[ET])
    await _day_4(client, headers, et_batch, monkeypatch, schedule_components=[TT])
    [tt_follow_up] = await goat_steps(tt_batch, "quarantine_tt_follow_up")
    [et_follow_up] = await goat_steps(et_batch, "quarantine_et_follow_up")
    assert listed_on(tt_follow_up) == [one, two, three]
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    await _die(client, headers, three, day5)
    trimmed = await _task(tt_follow_up.id)
    assert (trimmed.status, listed_on(trimmed)) == ("PENDING", [one, two])
    for goat in (one, two):
        await _vaccinate(client, headers, goat, day5, TT)
    await _vaccinate(client, headers, dosed, day5, ET)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 6))
    closed = await _task(tt_follow_up.id)
    assert (closed.status, (closed.title_args or {}).get("closure"), listed_on(closed)) == (
        "DONE",
        "given_since",
        [one, two],
    )
    still = await _task(et_follow_up.id)
    owed_tag = (await _animal(owed)).tag_number
    dosed_tag = (await _animal(dosed)).tag_number
    assert (still.status, listed_on(still), (still.title_args or {})["tags"]) == (
        "PENDING",
        [owed],
        [owed_tag],
    )
    assert owed_tag in still.title and dosed_tag not in still.title


async def test_ra_36_settle_never_closes_a_scheduled_step(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-36 (INV6, R38): every goat got PPR on her own record (a camp dose)
    before day 11; sweeps on days 11 and 12 leave the day-11 PPR step PENDING
    (every goat ALREADY_DOSED, closes_without_dose true); the crew's empty
    record closes it, attributed to its recorder."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch)
    for goat in goats:
        await dose(farm_id, goat, "PPR", day_of(BOUGHT, 2))
    for number in (11, 12):
        await sweep(monkeypatch, farm_id, day_of(BOUGHT, number))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    day12 = pin(monkeypatch, day_of(BOUGHT, 12))
    body = await review(client, headers, batch_id, ppr, event_date=day12.isoformat())
    assert {animal: left[0] for animal, left in _left(body).items()} == dict.fromkeys(
        goats, "ALREADY_DOSED"
    )
    assert body["closes_without_dose"] is True
    saved = await record(client, headers, batch_id, ppr, [], on=day12)
    assert saved.status_code == 201, saved.text
    closed = await _task(ppr.id)
    assert closed.status == "DONE" and closed.completed_by_id is not None


async def test_ra_38_a_touched_et_catch_up_closes_once_her_et_is_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-38 (INV6, S15): G1's dose-1 ET catch-up (feverish on day 4) is
    touched on day 11 (a FAMACHA mark, which never stops ET); she then gets
    ET + TT on her own record. The catch-up leaves her out ALREADY_DOSED, and
    the sweep closes it as done 'given since'; the round-A release is not held
    by it."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (hot, cool) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et = await step(batch_id, "quarantine_et_dose1")
    await mark(client, headers, et, [hot], ["FEVER"], temperature_c=40.4)
    saved = await record_reviewed(client, headers, batch_id, et, on=day4, disease_target="ET + TT")
    assert saved.status_code == 201, saved.text
    [catch_up] = await goat_steps(batch_id, "quarantine_catch_up_et")
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    await mark(client, headers, catch_up, [hot], ["FAMACHA_4_5"])
    # Her ET dose from another list (a camp's, entered as a fact: her day-4
    # fever keeps a record list off her for 14 days).
    await dose(farm_id, hot, ET, day11)
    body = await review(client, headers, batch_id, catch_up, event_date=day11.isoformat())
    assert {animal: left[0] for animal, left in _left(body).items()} == {hot: "ALREADY_DOSED"}
    await sweep(monkeypatch, farm_id, day11)
    closed = await _task(catch_up.id)
    assert (closed.status, (closed.title_args or {}).get("closure")) == ("DONE", "given_since")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    released = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert released.status_code == 200, released.text
    assert {(await _animal(goat)).current_bucket for goat in (hot, cool)} == {"MALE_KIDS"}


async def test_ra_39_a_void_after_settle_reasks_et_never_tetanus(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-39 (INV6, hfu-09): the ET dose that closed an ET follow-up is
    voided: the planner books her dose-1 ET catch-up (the day-4 step's closed
    path). The tetanus dose that closed a tetanus follow-up is voided: the
    follow-up stays DONE with its note, no tetanus step is made again, and
    the release is not held."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    et_batch, (et_goat,) = await buy(client, headers, BOUGHT, count=1, sex="M")
    tt_batch, (tt_goat,) = await buy(client, headers, BOUGHT, count=1, sex="M")
    await _day_4(client, headers, et_batch, monkeypatch, schedule_components=[TT])
    await _day_4(client, headers, tt_batch, monkeypatch, schedule_components=[ET])
    [et_follow_up] = await goat_steps(et_batch, "quarantine_et_follow_up")
    [tt_follow_up] = await goat_steps(tt_batch, "quarantine_tt_follow_up")
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    await _vaccinate(client, headers, et_goat, day5, ET)
    await _vaccinate(client, headers, tt_goat, day5, TT)
    await sweep(monkeypatch, farm_id, day5)
    for task in (et_follow_up, tt_follow_up):
        assert (await _task(task.id)).status == "DONE"
    pin(monkeypatch, day_of(BOUGHT, 6))
    async with get_sessionmaker()() as db:
        voidable = {
            goat: (
                await db.execute(
                    select(HealthEvent.id).where(
                        HealthEvent.animal_id == goat,
                        HealthEvent.date == day5,
                        HealthEvent.type == "VACCINE",
                    )
                )
            ).scalar_one()
            for goat in (et_goat, tt_goat)
        }
    for goat, event_id in voidable.items():
        voided = await client.post(
            f"/api/health/events/{event_id}/void",
            json={"reason": "Wrong goat", "ask_again": False},
            headers=headers | {"Idempotency-Key": f"ra-39-{goat}-{uuid4()}"},
        )
        assert voided.status_code == 200, voided.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 6))
    assert [
        (task.due_date, listed_on(task))
        for task in await goat_steps(et_batch, "quarantine_catch_up_et")
    ] == [(day_of(BOUGHT, 11), [et_goat])]
    tt_closed = await _task(tt_follow_up.id)
    assert (tt_closed.status, (tt_closed.title_args or {}).get("closure")) == (
        "DONE",
        "given_since",
    )
    assert await goat_steps(tt_batch, "quarantine_tt_follow_up") == []
    await _work(client, headers, tt_batch, monkeypatch, through=day_of(BOUGHT, 44))
    released = await _release(client, headers, tt_batch, monkeypatch, day_of(BOUGHT, 45))
    assert released.status_code == 200, released.text


async def test_ra_40_not_drinking_twice_from_a_planner_booking_gets_the_vet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-40 (R10, INV7): the first 'not drinking' tick on a kid's planner
    late-drench booking (day 25), the second on the record route's catch-up
    it books (day 26): the vet's look at the second tick, and the record
    route's row is never merged into a planner booking."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (kid, adult) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await own_age(kid, BOUGHT - timedelta(days=42), BOUGHT)
    await _day_4(client, headers, batch_id, monkeypatch)
    [late] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert (late.due_date, (late.title_args or {}).get("late_drench")) == (
        day_of(BOUGHT, 25),
        True,
    )
    await _work(
        client,
        headers,
        batch_id,
        monkeypatch,
        through=day_of(BOUGHT, 24),
    )
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    saved = await record(client, headers, batch_id, late, [], on=day25, drench_later_ids=[kid])
    assert saved.status_code == 201, saved.text
    assert await tasks_by_key(farm_id, "quarantine_not_drinking_vet") == []
    [record_route] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert (
        record_route.due_date,
        listed_on(record_route),
        bool((record_route.title_args or {}).get("late_drench")),
        (record_route.title_args or {}).get("not_drinking_ids"),
    ) == (day_of(BOUGHT, 26), [kid], False, [kid])
    day26 = pin(monkeypatch, day_of(BOUGHT, 26))
    again = await record(
        client, headers, batch_id, record_route, [], on=day26, drench_later_ids=[kid]
    )
    assert again.status_code == 201, again.text
    vet = await tasks_by_key(farm_id, "quarantine_not_drinking_vet")
    assert [(task.animal_id, task.status) for task in vet] == [(kid, "PENDING")]
    del adult


# ---------------------------------------------------------------------------
# INV8: per-goat readers of the batch steps (RA-19, RA-20)
# ---------------------------------------------------------------------------
async def _gives_et(farm_id: int, doe_id: int, *, tetanus: bool = False) -> bool:
    """The kidding's reader: does a pending batch step give her ET (tetanus)?"""
    from app.models import Farm
    from app.services.kidding import _batch_gives_et_pending

    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        doe = await db.get(Animal, doe_id)
        assert farm_row is not None and doe is not None
        return await _batch_gives_et_pending(db, farm_row, doe, tetanus=tetanus)


async def test_ra_19_a_quarantine_dam_keeps_her_own_post_kidding_et_unless_a_step_doses_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-19 (INV8, I3; Q4, H06-PARTIAL): the kidding asks a dam in quarantine
    for her post-kidding ET + TT unless a pending batch step will dose her: it
    lists her by the one list rule and the one deferral rule does not defer
    her, on the step's own dose day. (i) and (ii): her ET was excused on day 4
    (she was near term), so only the day-25 booster (she is BOOSTER_NOT_DUE)
    and another goat's ET catch-up are pending: they stand in for nothing.
    (iii) she had dose 1 on day 4 and kids on day 18: the booster lists her
    but its day 25 is in her quiet period (to day 31): nothing stands in.
    Control: she kids on day 5, so the booster lists her and doses her. A
    tetanus answer needs a combined ET + TT step: an ET-only follow-up that
    lists her never gives her tetanus."""
    from .herd_round_deferrals_helpers import kidded, service

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (near, late, early, other) = await buy(client, headers, BOUGHT, count=4, sex="F")
    near_record = await service(
        farm_id, near, day_of(BOUGHT, 9) - timedelta(days=150), expected=day_of(BOUGHT, 9)
    )
    late_record = await service(
        farm_id, late, day_of(BOUGHT, 30) - timedelta(days=150), expected=day_of(BOUGHT, 30)
    )
    early_record = await service(
        farm_id, early, day_of(BOUGHT, 30) - timedelta(days=150), expected=day_of(BOUGHT, 30)
    )
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et = await step(batch_id, "quarantine_et_dose1")
    await mark(client, headers, et, [other], ["FEVER"], temperature_c=40.4)
    body = await review(client, headers, batch_id, et, event_date=day4.isoformat())
    assert _deferred(body) == {near: "QUIET_PERIOD", other: "FITNESS"}
    saved = await record(
        client, headers, batch_id, et, body["target_animal_ids"], on=day4, disease_target="ET + TT"
    )
    assert saved.status_code == 201, saved.text
    [other_catch_up] = await goat_steps(batch_id, "quarantine_catch_up_et")
    assert listed_on(other_catch_up) == [other]
    # (i), (ii): she kids on day 6; nothing pending will give her ET.
    pin(monkeypatch, day_of(BOUGHT, 6))
    await kidded(farm_id, near, day_of(BOUGHT, 6), near_record)
    assert await _gives_et(farm_id, near) is False
    # (iii): kids on day 18, inside the booster's quiet days.
    pin(monkeypatch, day_of(BOUGHT, 18))
    await kidded(farm_id, late, day_of(BOUGHT, 18), late_record)
    assert await _gives_et(farm_id, late) is False
    # Control: kids on day 5; the day-25 booster doses her.
    pin(monkeypatch, day_of(BOUGHT, 5))
    await kidded(farm_id, early, day_of(BOUGHT, 5), early_record)
    assert await _gives_et(farm_id, early) is True
    # The booster is a combined ET + TT step: it gives her tetanus too.
    assert await _gives_et(farm_id, early, tetanus=True) is True
    # Tetanus: only an ET-only follow-up lists her: no tetanus from it.
    tt_batch, (dam,) = await buy(client, headers, BOUGHT, count=1, sex="F")
    await _day_4(client, headers, tt_batch, monkeypatch, schedule_components=[TT])
    [follow_up] = await goat_steps(tt_batch, "quarantine_et_follow_up")
    assert listed_on(follow_up) == [dam]
    pin(monkeypatch, day_of(BOUGHT, 5))
    assert await _gives_et(farm_id, dam) is True
    assert await _gives_et(farm_id, dam, tetanus=True) is False
    del early_record


async def test_ra_20_the_pre_kidding_clause_reads_a_batch_step_only_when_it_doses_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-20 (INV8): a pregnant arrival's pre-kidding ET + TT duty is marked
    'batch_et_due' only by a pending batch ET step that will dose her, judged
    on the step's own dose day: (a) the day-25 booster does not list her (no
    dose 1: BOOSTER_NOT_DUE; the owner skipped her dose-1 catch-up): no
    clause; (b) it lists her, but day 25 falls in
    her quiet period (EKD day 35): no clause; (c) it lists her, day 25 is
    outside the quiet period (EKD day 60) and within 14 days of the duty: the
    clause is kept."""
    from app.services.breeding import _pre_kidding_et_overlap

    from .herd_round_deferrals_helpers import service

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (unprimed, quiet, clear) = await buy(client, headers, BOUGHT, count=3, sex="F")
    await service(
        farm_id, quiet, day_of(BOUGHT, 35) - timedelta(days=150), expected=day_of(BOUGHT, 35)
    )
    await service(
        farm_id, clear, day_of(BOUGHT, 60) - timedelta(days=150), expected=day_of(BOUGHT, 60)
    )
    await service(
        farm_id, unprimed, day_of(BOUGHT, 60) - timedelta(days=150), expected=day_of(BOUGHT, 60)
    )
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et = await step(batch_id, "quarantine_et_dose1")
    await mark(client, headers, et, [unprimed], ["FEVER"], temperature_c=40.6)
    saved = await record_reviewed(client, headers, batch_id, et, on=day4, disease_target="ET + TT")
    assert saved.status_code == 201, saved.text
    assert unprimed not in {row["animal_id"] for row in saved.json()}
    # Her own dose-1 catch-up (she was feverish on day 4) is skipped by the
    # owner: no pending step but the booster names her.
    [catch_up] = await goat_steps(batch_id, "quarantine_catch_up_et")
    pin(monkeypatch, catch_up.due_date)
    skipped = await client.post(
        f"/api/tasks/{catch_up.id}/skip",
        json={"reason": "Her pre-kidding ET + TT gives it"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    as_of = pin(monkeypatch, day_of(BOUGHT, 20))
    clauses: dict[int, list[dict[str, str]]] = {}
    async with get_sessionmaker()() as db:
        for doe_id, due in ((unprimed, 27), (quiet, 20), (clear, 27)):
            doe = await db.get(Animal, doe_id)
            assert doe is not None
            clauses[doe_id] = await _pre_kidding_et_overlap(
                db, doe, [(day_of(BOUGHT, due), False)], as_of=as_of
            )
    assert clauses[unprimed] == [{}]
    assert clauses[quiet] == [{}]
    assert clauses[clear] == [{"batch_et_due": day_of(BOUGHT, 25).isoformat()}]


# ---------------------------------------------------------------------------
# The drench marks (RA-21; R7)
# ---------------------------------------------------------------------------
async def test_ra_21_the_fluke_drench_carries_no_benzimidazole_mark_the_four_drug_drench_does(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-21 (R7; repair 1 step 10): a doe at gestation day 38 in quarantine
    is marked NO_BENZIMIDAZOLE on the day-4 four-drug drench (its
    fenbendazole is never given alone there), but not on a fluke drench
    (triclabendazole: the mark would steer the crew to a benzimidazole, which
    is no flukicide). The medicine check still cautions levamisole for a doe
    at gestation day 105 in quarantine (LEVAMISOLE_LATE_PREGNANCY). Herd
    deworming rounds keep the mark (health-07's and health-fu-03's tests)."""
    from app.services.quarantine_steps import add_conditional_step

    from .herd_round_deferrals_helpers import service

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (doe, late_doe, _mate) = await buy(client, headers, BOUGHT, count=3, sex="F")
    day4 = day_of(BOUGHT, 4)
    await service(farm_id, doe, day4 - timedelta(days=38))
    await service(farm_id, late_doe, day_of(BOUGHT, 9) - timedelta(days=105))
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    pin(monkeypatch, day4)
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    marks = {(int(note["animal_id"]), note["kind"]) for note in body["pregnancy_notes"]}
    assert (doe, "NO_BENZIMIDAZOLE") in marks
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        fluke = await add_conditional_step(db, batch, "quarantine_fluke_drench", day4)
        await db.commit()
        fluke_id = int(fluke.id)
    body = await review(
        client, headers, batch_id, await _task(fluke_id), event_date=day4.isoformat()
    )
    assert doe in body["target_animal_ids"]
    assert [note for note in body["pregnancy_notes"] if note["kind"] == "NO_BENZIMIDAZOLE"] == []
    day9 = pin(monkeypatch, day_of(BOUGHT, 9))
    levamisole = await _one_goat(
        client, headers, late_doe, day9, type="DEWORMING", product_name="Levamisole"
    )
    assert levamisole.status_code == 409, levamisole.text
    assert levamisole.json()["params"]["kinds"] == ["LEVAMISOLE_LATE_PREGNANCY"]


# ---------------------------------------------------------------------------
# RA-37: lock order (R89; Animal -> Batch -> Task on every new call site)
# ---------------------------------------------------------------------------
async def test_ra_37a_an_owners_skip_racing_the_release_waits_at_the_batch_row(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-37 (a): with the batch row held, the day-45 release (animals, then
    the batch FOR UPDATE) and the owner's skip of a pending drench catch-up
    (the batch FOR SHARE, then the step) both wait at the batch row, never on
    each other's task rows: no deadlock. The release, first in the queue,
    is refused for the pending catch-up; the skip then sees that committed
    state and closes it."""
    import asyncio

    from .test_lock_order_hardening import finish_pair, second_client, wait_for_lock_waiters

    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (first, _second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        pending = await add_goat_list_step(
            db, batch, "quarantine_drench_catch_up", day_of(BOUGHT, 44), [(first, "B1-01")]
        )
        assert pending is not None
        catch_up = int(pending.id)
        await db.commit()
    pin(monkeypatch, day_of(BOUGHT, 45))
    release = next(task for task in await steps(batch_id) if task.category == "BUCKET_MOVE")
    holder = get_sessionmaker()()
    await holder.execute(
        select(PurchaseBatch.id).where(PurchaseBatch.id == batch_id).with_for_update()
    )
    async with second_client() as release_client, second_client() as skip_client:
        released = asyncio.create_task(
            release_client.post(f"/api/tasks/{release.id}/complete", headers=headers)
        )
        skipped: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            skipped = asyncio.create_task(
                skip_client.post(
                    f"/api/tasks/{catch_up}/skip",
                    json={"reason": "The vet drenches him after release"},
                    headers=headers,
                )
            )
            await wait_for_lock_waiters(2)
            await holder.rollback()
            release_response, skip_response = await finish_pair(released, skipped)
        finally:
            await holder.rollback()
            await holder.close()
            if not released.done():
                released.cancel()
            if skipped is not None and not skipped.done():
                skipped.cancel()
    assert release_response.status_code in (200, 409), release_response.text
    assert skip_response.status_code == 200, skip_response.text
    assert (await _task(catch_up)).status == "SKIPPED"


async def test_ra_37b_a_death_racing_another_goats_catch_up_record_serializes_on_the_animals(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-37 (b): G2's day-18 FMD catch-up is being recorded (its task row
    held, so the record waits on it holding the batch's animals and the batch
    row) while G1, named alone on the day-25 PPR and goat pox catch-ups, dies:
    the death waits on G1's animal row, then settles her steps. No deadlock;
    both commit."""
    import asyncio

    from .test_lock_order_hardening import finish_pair, second_client, wait_for_lock_waiters

    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (famacha, hot, _well) = await buy(client, headers, BOUGHT, count=3, sex="M")
    await _day_4(client, headers, batch_id, monkeypatch)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    await mark(client, headers, ppr, [famacha], ["FAMACHA_4_5"])
    await mark(client, headers, ppr, [hot], ["FEVER"], temperature_c=40.5)
    await _day_11_steps(client, headers, batch_id, day11)
    [fmd_catch_up] = await goat_steps(batch_id, "quarantine_catch_up_fmd")
    assert (fmd_catch_up.due_date, listed_on(fmd_catch_up)) == (day_of(BOUGHT, 18), [hot])
    hers = [
        task
        for key in ("quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox")
        for task in await goat_steps(batch_id, key)
        if listed_on(task) == [famacha]
    ]
    assert [task.due_date for task in hers] == [day_of(BOUGHT, 25)] * 2
    day18 = pin(monkeypatch, day_of(BOUGHT, 18))
    holder = get_sessionmaker()()
    await holder.execute(select(Task.id).where(Task.id == fmd_catch_up.id).with_for_update())
    async with second_client() as health_client, second_client() as status_client:
        recorded = asyncio.create_task(
            health_client.post(
                EVENTS,
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "expected_animal_ids": [hot],
                    "type": "VACCINE",
                    "product_name": "FMD vaccine",
                    "task_id": fmd_catch_up.id,
                    "date": day18.isoformat(),
                },
                headers=headers,
            )
        )
        died: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            died = asyncio.create_task(
                status_client.post(
                    f"/api/animals/{famacha}/status",
                    json={
                        "new_status": "DEAD",
                        "date": day18.isoformat(),
                        "mortality_cause_code": "ACCIDENT",
                    },
                    headers=headers,
                )
            )
            await wait_for_lock_waiters(2)
            await holder.rollback()
            health_response, status_response = await finish_pair(recorded, died)
        finally:
            await holder.rollback()
            await holder.close()
            if not recorded.done():
                recorded.cancel()
            if died is not None and not died.done():
                died.cancel()
    assert health_response.status_code == 201, health_response.text
    assert status_response.status_code == 200, status_response.text
    assert (await _task(fmd_catch_up.id)).status == "DONE"
    for task in hers:
        closed = await _task(task.id)
        assert (closed.status, closed.skip_reason) == ("SKIPPED", GOAT_LIST_EMPTY_SKIP_REASON)


# ---------------------------------------------------------------------------
# RA-42 (S9): the dated ET repeats after a course completed in quarantine
# ---------------------------------------------------------------------------
async def test_ra_42_the_dated_et_repeats_still_follow_the_course_given_in_quarantine(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S9 re-baseline guard: the quarantine courses are complete (ET + TT on
    days 4 and 25), and the farm protocol's dated ET repeat is still dated
    from the dose that completed the course. A released meat male (MALE_KIDS,
    a finisher) is repeated ET_FINISHER_FIRST_REPEAT_MONTHS (3) after his
    day-25 dose, on the 1st of that month; a released doeling (FOUNDATION, a
    grower) every ET_GROWER_REPEAT_MONTHS (4), by her grower group."""
    from app.services.health import ET_FINISHER_FIRST_REPEAT_MONTHS, ET_GROWER_REPEAT_MONTHS
    from app.utils import add_months

    from .test_cadence import purchase_batch, work_quarantine_protocol

    headers, farm_id = await farm(client)
    bought = date(2025, 11, 10)
    released: dict[str, int] = {}
    for sex in ("M", "F"):
        batch_id = await purchase_batch(client, headers, bought, count=1, sex=sex)
        protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
        async with get_sessionmaker()() as db:
            (goat,) = list(
                (
                    await db.execute(select(Animal).where(Animal.purchase_batch_id == batch_id))
                ).scalars()
            )
            booster = await db.get(HealthEvent, protocol["quarantine_et_booster"][0])
            assert booster is not None and booster.date == day_of(bought, 25)
        released[sex] = goat.id
        assert goat.current_bucket == ("MALE_KIDS" if sex == "M" else "FOUNDATION")
    monkeypatch.setattr("app.services.health.today", lambda *_args, **_kwargs: date(2026, 1, 20))
    day_25 = day_of(bought, 25)
    for sex, months in (("M", ET_FINISHER_FIRST_REPEAT_MONTHS), ("F", ET_GROWER_REPEAT_MONTHS)):
        read = await client.get(f"/api/health/schedule/{released[sex]}", headers=headers)
        assert read.status_code == 200, read.text
        (row,) = [row for row in read.json()["rows"] if row["template_name"] == ET]
        assert row["last_done"] == day_25.isoformat(), (sex, row)
        assert row["next_due"] == add_months(day_25, months).replace(day=1).isoformat(), (
            sex,
            row,
        )
    assert (ET_FINISHER_FIRST_REPEAT_MONTHS, ET_GROWER_REPEAT_MONTHS) == (3, 4)
