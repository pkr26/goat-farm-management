"""quarantine-v2 round A (the protocol core): the independent tester's cases.

Written against the approved plan (scratchpad plans/quarantine-v2.json) and
the register rows H08-QUARANTINE, Q18, Q7 and H06-PARTIAL, aimed at what the
implementer's own files leave out:

* a goat-list step whose goats all left quarantine never holds the batch's
  release (design 3: close_empty_goat_list_steps, 'No listed goat is left in
  quarantine'), and a follow-up whose vaccine every goat it names has had
  since closes itself (R24 (2), design 7: system DONE 'given since');
* the owner alone skips a conditional or goat-list step, with a reason; the
  release accepts it, the planner never books the dose again and the dose
  stays owed (R38 (2));
* the round-A release (the existing whole-batch release) waits for a pending
  catch-up, keeps a refused release from touching the tetanus follow-up, and
  closes a still-open tetanus follow-up when the goats leave (R24 (4));
* QV-D04 end to end: a goat not drinking on day 4, drenched on day 6, is
  spaced 7 days from that drench on day 11 and caught up on day 18;
* the drench spacing's exact edges on the record list (day 10 refused, day 11
  not), its owed variant, and a goat outside batch quarantine never held by it;
* a seller's ET dose never refuses the day-4 ET + TT step (R9 (2));
* the pen-scope VACCINE refusal leaves a pen drench and other pens alone, and
  three of the four drench groups are no full combination (R8 (2), R11);
* QV-R05: the revision's downgrade over real rows of the two new reasons
  removes exactly those, keeps the older reasons' rows and record reasons,
  restores the narrower CHECKs and the append-only trigger, and upgrades
  again;
* tenancy: another farm can neither review, record, mark nor skip a batch's
  quarantine step.

Every date is pinned (quarantine_v2_helpers.pin); records go through the API.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import get_engine, get_sessionmaker
from app.models import Animal, Task, VaccineDeferral
from app.models.helpers import QUARANTINE_RELEASE_DAY
from app.services.quarantine_steps import GOAT_LIST_EMPTY_SKIP_REASON

from .conftest import owner_with_farm
from .quarantine_v2_helpers import (
    EVENTS,
    MARKS,
    PREVIEW,
    buy,
    day_of,
    farm,
    goat_steps,
    listed_on,
    mark,
    pin,
    record,
    review,
    step,
    steps,
    sweep,
)
from .test_animals_extended import worker_headers

BACKEND_DIR = Path(__file__).resolve().parent.parent
MIGRATION_FILE = "e7a9c1d3f5b8_quarantine_v2_protocol.py"

# A batch bought on a Monday in August 2026: day 45 is 16 September, long
# before the 2027 Bakrid guard, and every date stays in the past.
BOUGHT = date(2026, 8, 3)
ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
ET_TT_KEYS = frozenset(
    {
        "quarantine_et_dose1",
        "quarantine_et_booster",
        "quarantine_catch_up_et",
        "quarantine_catch_up_et_booster",
    }
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        row = await db.get(Task, task_id)
        assert row is not None
        return row


async def _animal(animal_id: int) -> Animal:
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, animal_id)
        assert row is not None
        return row


async def _one_goat(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, on: date, **extra: object
) -> httpx.Response:
    return await client.post(
        EVENTS,
        json={"scope": "animal", "animal_id": animal_id, "date": on.isoformat(), **extra},
        headers=headers,
    )


async def _work(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    monkeypatch: pytest.MonkeyPatch,
    *,
    through: date,
    leave: Callable[[Task], bool] = lambda _task: False,
) -> None:
    """Work the batch's PENDING steps due by ``through`` (the release
    excepted) as the crew does, each on its own due day: a dose step for its
    reviewed set (an empty set closes it), every other step Done. A step
    nobody is left to dose (the review finds no goat) is passed over, as is
    every step ``leave`` names."""
    passed: set[int] = set()
    for _round in range(300):
        todo = sorted(
            (
                task
                for task in await steps(batch_id)
                if task.status == "PENDING"
                and task.due_date <= through
                and task.category != "BUCKET_MOVE"
                and task.id not in passed
                and not leave(task)
            ),
            key=lambda task: (task.due_date, task.id),
        )
        if not todo:
            return
        task = todo[0]
        passed.add(task.id)
        pin(monkeypatch, task.due_date)
        if task.category in ("VACCINE", "DEWORMING"):
            response = await client.post(
                PREVIEW,
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": task.id,
                    "event_date": task.due_date.isoformat(),
                },
                headers=headers,
            )
            if response.status_code == 400:
                continue
            assert response.status_code == 200, (task.title_key, response.text)
            extra: dict[str, object] = (
                {"disease_target": "ET + TT"} if task.title_key in ET_TT_KEYS else {}
            )
            saved = await record(
                client,
                headers,
                batch_id,
                task,
                response.json()["target_animal_ids"],
                on=task.due_date,
                **extra,
            )
            assert saved.status_code == 201, (task.title_key, saved.text)
        else:
            done = await client.post(f"/api/tasks/{task.id}/complete", headers=headers)
            assert done.status_code == 200, (task.title_key, done.text)
    raise AssertionError("the protocol never settled")


async def _release_duty(batch_id: int) -> Task:
    found = [task for task in await steps(batch_id) if task.category == "BUCKET_MOVE"]
    assert len(found) == 1, [(task.title_key, task.status) for task in found]
    return found[0]


async def _release(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    batch_id: int,
    monkeypatch: pytest.MonkeyPatch,
    on: date,
) -> httpx.Response:
    pin(monkeypatch, on)
    duty = await _release_duty(batch_id)
    return await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)


async def _deferral_rows(animal_id: int) -> list[VaccineDeferral]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(VaccineDeferral)
                    .where(VaccineDeferral.animal_id == animal_id)
                    .order_by(VaccineDeferral.id)
                )
            ).scalars()
        )


# ---------------------------------------------------------------------------
# 1. A goat-list step whose goats left quarantine (design 3, R38)
# ---------------------------------------------------------------------------
async def test_a_dead_goats_drench_catch_up_is_closed_and_never_holds_the_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plan (design 3): close_empty_goat_list_steps system-skips a GOATS
    step whose computed list is empty, 'No listed goat is left in
    quarantine', which the release accepts. G2 is not drinking on day 4, so
    the record lists her on a day-5 drench catch-up; she dies on day 5 before
    she drinks. The catch-up names nobody left in quarantine: it must close,
    and G1's release on day 45 must not wait for it (nobody can record it:
    its review finds no goat)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (first, second) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == [first, second]
    saved = await record(
        client, headers, batch_id, drench, [first], on=day4, drench_later_ids=[second]
    )
    assert saved.status_code == 201, saved.text
    [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert (catch_up.due_date, listed_on(catch_up)) == (day_of(BOUGHT, 5), [second])

    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    # Round A, repair 1 (step 18 (d)): an explained death (round C makes an
    # unexplained ward death a batch hold that no release passes).
    died = await client.post(
        f"/api/animals/{second}/status",
        json={"new_status": "DEAD", "date": day5.isoformat(), "mortality_cause_code": "ACCIDENT"},
        headers=headers,
    )
    assert died.status_code == 200, died.text
    # The departure's own transaction closed it (settle_goat_list_steps,
    # INV1): nobody it names is left in quarantine.
    gone = await _task(catch_up.id)
    assert (gone.status, gone.skip_reason) == ("SKIPPED", GOAT_LIST_EMPTY_SKIP_REASON)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 6))
    # Nobody can record it any more: a closed step is no linked duty to review.
    pin(monkeypatch, day_of(BOUGHT, 6))
    empty = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": catch_up.id},
        headers=headers,
    )
    assert empty.status_code == 409, empty.text
    assert empty.json()["detail"] == "Linked health task is not pending or compatible"

    # Work G1's protocol, then release her on day 45.
    await _work(
        client,
        headers,
        batch_id,
        monkeypatch,
        through=day_of(BOUGHT, 44),
        leave=lambda task: task.id == catch_up.id,
    )
    released = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    closed = await _task(catch_up.id)
    assert (closed.status, closed.skip_reason) == ("SKIPPED", GOAT_LIST_EMPTY_SKIP_REASON), (
        "the dead goat's drench catch-up is still "
        f"{closed.status}; the release answered {released.status_code}: {released.text}"
    )
    assert released.status_code == 200, released.text
    assert (await _animal(first)).current_bucket == "MALE_KIDS"


# ---------------------------------------------------------------------------
# 2. H06-PARTIAL: a follow-up closes once its vaccine is given (R24 (2))
# ---------------------------------------------------------------------------
async def test_an_et_follow_up_closes_itself_once_every_goat_it_lists_had_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R24 (2) and design 7: 'a goat drops off a follow-up, and an empty
    follow-up closes (system DONE "given since"), once any later live dose
    gives that vaccine'. Day 4's ET + TT dose 1 is recorded with TT alone (no
    ET vial), so both goats are on a day-5 ET follow-up; the vet gives each an
    ET dose on day 5 on her own record. The follow-up then lists nobody and
    must close by itself: left PENDING it holds the batch's release."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    saved = await record(client, headers, batch_id, drench, goats, on=day4)
    assert saved.status_code == 201, saved.text
    et = await step(batch_id, "quarantine_et_dose1")
    body = await review(client, headers, batch_id, et, event_date=day4.isoformat())
    saved = await record(
        client,
        headers,
        batch_id,
        et,
        body["target_animal_ids"],
        on=day4,
        schedule_components=[TT],
    )
    assert saved.status_code == 201, saved.text
    assert {row["schedule_template_name"] for row in saved.json()} == {TT}
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(BOUGHT, 5), goats)

    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    for goat in goats:
        given = await _one_goat(
            client,
            headers,
            goat,
            day5,
            type="VACCINE",
            product_name="ET vaccine",
            disease_target=ET,
            schedule_template_name=ET,
        )
        assert given.status_code == 201, given.text
    body = await review(client, headers, batch_id, follow_up, event_date=day5.isoformat())
    assert body["target_animal_ids"] == []
    assert {int(item["animal_id"]): item["reason"] for item in body["not_listed"]} == dict.fromkeys(
        goats, "ALREADY_DOSED"
    )
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 6))
    closed = await _task(follow_up.id)
    assert closed.status == "DONE", (
        f"the ET follow-up every goat of which had ET since is still {closed.status}"
    )


# ---------------------------------------------------------------------------
# 3. The owner's skip of a goat-list step (R38 (2))
# ---------------------------------------------------------------------------
async def test_only_the_owner_skips_a_catch_up_and_its_dose_is_neither_rebooked_nor_lost(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38 (2): the owner can skip a conditional or goat-list step with a
    reason, and the release rule accepts the skip; a skipped dose catch-up
    leaves the dose owed (after release). Scheduled steps are never skipped,
    not even by the owner, and the Farm Manager skips no catch-up."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    manager = await worker_headers(client, headers, "MANAGER", "manager@farm.in")
    batch_id, (sick, well) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 10))
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    await mark(client, headers, ppr, [sick], ["FEVER"], temperature_c=40.4)
    await _work(client, headers, batch_id, monkeypatch, through=day11)
    [catch_up] = await goat_steps(batch_id, "quarantine_catch_up_ppr")
    assert (catch_up.due_date, listed_on(catch_up)) == (day_of(BOUGHT, 18), [sick])

    pin(monkeypatch, day_of(BOUGHT, 18))
    reason = {"reason": "The vet gives her PPR after release"}
    by_manager = await client.post(f"/api/tasks/{catch_up.id}/skip", json=reason, headers=manager)
    assert by_manager.status_code in (403, 409), by_manager.text
    assert (await _task(catch_up.id)).status == "PENDING"
    blank = await client.post(
        f"/api/tasks/{catch_up.id}/skip", json={"reason": "  "}, headers=headers
    )
    assert blank.status_code == 422, blank.text
    scheduled = await step(batch_id, "quarantine_et_booster")
    refused = await client.post(f"/api/tasks/{scheduled.id}/skip", json=reason, headers=headers)
    assert refused.status_code == 409, refused.text
    skipped = await client.post(f"/api/tasks/{catch_up.id}/skip", json=reason, headers=headers)
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["status"] == "SKIPPED"
    # Her goat pox and FMD dose 1 catch-ups are given on their day.
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 18))

    # The planner never books the skipped dose again, sweep after sweep.
    for number in (19, 25, 32):
        await sweep(monkeypatch, farm_id, day_of(BOUGHT, number))
    assert await goat_steps(batch_id, "quarantine_catch_up_ppr") == []
    # Her PPR is still owed: the day-11 deferral row stays, with no PPR dose.
    assert any(
        row.programme == "PPR" and row.reason == "FITNESS" for row in await _deferral_rows(sick)
    )
    # The rest of the protocol, then the release accepts the skipped step.
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 44))
    released = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert released.status_code == 200, released.text
    assert {(await _animal(goat)).current_bucket for goat in (sick, well)} == {"MALE_KIDS"}


# ---------------------------------------------------------------------------
# 4. H06-PARTIAL and FMD: an open tetanus follow-up (R14 (3), R24, R25)
# ---------------------------------------------------------------------------
async def test_an_open_tt_follow_up_never_keeps_fmd_dose_1_from_the_batch(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H06-PARTIAL in quarantine: with no TT vial on day 4 the crew gives ET
    alone (R24 (1)); the tetanus follow-up is booked for day 5 and may stay
    open until the release closes it (R24 (4)). FMD dose 1 is withheld only
    for a fever or visible illness (R14 (3), OD-18 3.1), and the register
    holds FMD for an ET-containing dose only (CAL-FMD (3) gap-fill: 'given or
    listed for an ET-containing dose within 7 days'; OD-18 row 8: 'FMD never
    within 7 days of an ET dose'): so an open tetanus follow-up is no FMD ask
    at all. Round A, repair 1 (step 18 (d), RA-12): the day-11 FMD step lists
    both goats with nothing deferred, both are dosed on day 11, no FMD
    catch-up exists, and the day-39 booster lists both: TT waiting for stock
    never costs FMD dose 1 a week."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    assert (await record(client, headers, batch_id, drench, goats, on=day4)).status_code == 201
    et = await step(batch_id, "quarantine_et_dose1")
    saved = await record(client, headers, batch_id, et, goats, on=day4, schedule_components=[ET])
    assert saved.status_code == 201, saved.text
    [tt_follow_up] = await goat_steps(batch_id, "quarantine_tt_follow_up")
    assert (tt_follow_up.due_date, listed_on(tt_follow_up)) == (day_of(BOUGHT, 5), goats)

    def no_tt_in_stock(task: Task) -> bool:
        return task.id == tt_follow_up.id

    await _work(
        client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 10), leave=no_tt_in_stock
    )
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    fmd = await step(batch_id, "quarantine_fmd_vaccine")
    body = await review(client, headers, batch_id, fmd, event_date=day11.isoformat())
    held = {int(item["animal_id"]): (item["reason"], item["detail"]) for item in body["deferred"]}
    assert (body["target_animal_ids"], held) == (goats, {}), (
        f"FMD dose 1 is held on day 11 by the open tetanus follow-up: {held}"
    )
    saved = await record(client, headers, batch_id, fmd, goats, on=day11)
    assert saved.status_code == 201, saved.text
    await _work(
        client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 38), leave=no_tt_in_stock
    )
    assert await goat_steps(batch_id, "quarantine_catch_up_fmd") == []
    day39 = pin(monkeypatch, day_of(BOUGHT, 39))
    booster = await step(batch_id, "quarantine_fmd_booster")
    body = await review(client, headers, batch_id, booster, event_date=day39.isoformat())
    assert (body["target_animal_ids"], body["deferred"]) == (goats, [])


# ---------------------------------------------------------------------------
# 5. The round-A release: catch-ups first, the tetanus follow-up (R24 (4))
# ---------------------------------------------------------------------------
async def test_the_release_waits_for_a_booked_catch_up_and_closes_an_open_tt_follow_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A goat's FMD booster held by a fever on day 39 is booked on day 53: the
    batch's day-45 release is refused while it is pending, and the refusal
    leaves an open tetanus follow-up (of the other goat, whose FMD course is
    complete) as it was: the transaction is rolled back. Once the catch-up is
    recorded the release goes ahead, the open tetanus follow-up closes as not
    given in quarantine (R24 (4)), and both goats leave."""
    from app.models import PurchaseBatch
    from app.services.quarantine_steps import add_goat_list_step

    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (hot, cool) = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 38))
    day39 = pin(monkeypatch, day_of(BOUGHT, 39))
    booster = await step(batch_id, "quarantine_fmd_booster")
    await mark(client, headers, booster, [hot], ["FEVER"], temperature_c=40.3)
    await _work(client, headers, batch_id, monkeypatch, through=day39)
    [fmd_catch_up] = await goat_steps(batch_id, "quarantine_catch_up_fmd_booster")
    assert (fmd_catch_up.due_date, listed_on(fmd_catch_up)) == (day_of(BOUGHT, 53), [hot])
    # The other goat's one-vaccine record left her a tetanus follow-up (what
    # the record route books after an ET-only dose).
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        follow_up = await add_goat_list_step(
            db,
            batch,
            "quarantine_tt_follow_up",
            day_of(BOUGHT, 44),
            [(cool, (await db.get(Animal, cool) or Animal()).tag_number)],
            since=day_of(BOUGHT, 43).isoformat(),
        )
        assert follow_up is not None
        tt_follow_up = int(follow_up.id)
        await db.commit()

    refused = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 45))
    assert refused.status_code == 409, refused.text
    assert (await _task(tt_follow_up)).status == "PENDING"
    assert (await _animal(cool)).current_bucket == "QUARANTINE"

    def keep_tt(task: Task) -> bool:
        return task.id == tt_follow_up

    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 53), leave=keep_tt)
    assert (await _task(fmd_catch_up.id)).status == "DONE"
    released = await _release(client, headers, batch_id, monkeypatch, day_of(BOUGHT, 54))
    assert released.status_code == 200, released.text
    closed = await _task(tt_follow_up)
    assert closed.status == "SKIPPED" and closed.skipped_by_id is None
    assert "Not given in quarantine" in (closed.skip_reason or "")
    assert {(await _animal(goat)).current_bucket for goat in (hot, cool)} == {"MALE_KIDS"}


# ---------------------------------------------------------------------------
# 6. QV-D04 end to end (R10, R11, R25)
# ---------------------------------------------------------------------------
async def test_qv_d04_a_goat_drenched_on_day_6_waits_7_days_and_is_caught_up_on_day_18(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D04: G2 is not drinking on day 4 (drench catch-up on day 5) and
    drinks on day 6, when the catch-up is recorded for her. On day 11 the
    one deferral rule holds her off PPR, goat pox and FMD for 7 days after
    that drench (QUARANTINE_DRENCH_SPACING, give_from day 13), so the plan
    books her three catch-ups on day 18; her FMD booster then comes on day 39
    (21 days after it)."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (drinking, thirsty) = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    saved = await record(
        client, headers, batch_id, drench, [drinking], on=day4, drench_later_ids=[thirsty]
    )
    assert saved.status_code == 201, saved.text
    et = await step(batch_id, "quarantine_et_dose1")
    saved = await record(
        client, headers, batch_id, et, [drinking, thirsty], on=day4, disease_target="ET + TT"
    )
    assert saved.status_code == 201, saved.text
    [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    day6 = pin(monkeypatch, day_of(BOUGHT, 6))
    saved = await record(client, headers, batch_id, catch_up, [thirsty], on=day6)
    assert saved.status_code == 201, saved.text
    assert (await _task(catch_up.id)).status == "DONE"

    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        duty = await step(batch_id, key)
        body = await review(client, headers, batch_id, duty, event_date=day11.isoformat())
        assert body["target_animal_ids"] == [drinking], key
        held = {int(item["animal_id"]): item for item in body["deferred"]}
        assert set(held) == {thirsty}, key
        assert held[thirsty]["reason"] == "QUARANTINE_DRENCH_SPACING", key
        assert held[thirsty]["give_from"] == day_of(BOUGHT, 13).isoformat(), key
        saved = await record(client, headers, batch_id, duty, [drinking], on=day11)
        assert saved.status_code == 201, (key, saved.text)
    for key in (
        "quarantine_catch_up_ppr",
        "quarantine_catch_up_goat_pox",
        "quarantine_catch_up_fmd",
    ):
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, 18), [thirsty])
        ], key
    # Her FMD dose 1 on day 18: the day-39 booster lists her (21 days on).
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 38))
    day39 = pin(monkeypatch, day_of(BOUGHT, 39))
    booster = await step(batch_id, "quarantine_fmd_booster")
    body = await review(client, headers, batch_id, booster, event_date=day39.isoformat())
    assert body["target_animal_ids"] == [drinking, thirsty]


# ---------------------------------------------------------------------------
# 7. The drench spacing's edges on the record list (R11)
# ---------------------------------------------------------------------------
async def test_the_drench_spacing_holds_six_days_after_a_drench_and_while_it_is_owed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R11 (a) and (c) on the record list: after a day-4 drench an unlinked
    PPR for the goat is refused on day 10 (6 days on, owed from day 11) and
    not held by the spacing on day 11; a goat whose day-4 drench is still
    unrecorded on day 6 is refused while it is owed (no date), and after a
    day-6 drench until day 13. A goat outside purchase-batch quarantine is
    never held by this reason."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (goat,) = await buy(client, headers, BOUGHT, count=1, sex="M")
    late_batch, (late,) = await buy(client, headers, BOUGHT, count=1, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    assert (await record(client, headers, batch_id, drench, [goat], on=day4)).status_code == 201
    ppr: dict[str, object] = {
        "type": "VACCINE",
        "product_name": "PPR vaccine",
        "disease_target": "PPR",
        "schedule_template_name": "PPR",
    }

    day6 = pin(monkeypatch, day_of(BOUGHT, 6))
    owed = await _one_goat(client, headers, late, day6, **ppr)
    assert owed.status_code == 409, owed.text
    assert owed.json()["params"]["reasons"] == ["QUARANTINE_DRENCH_SPACING"]
    assert owed.json()["params"]["give_from"] == [""]
    late_drench = await step(late_batch, "quarantine_deworm")
    saved = await record(client, headers, late_batch, late_drench, [late], on=day6)
    assert saved.status_code == 201, saved.text

    day10 = pin(monkeypatch, day_of(BOUGHT, 10))
    refused = await _one_goat(client, headers, goat, day10, **ppr)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["reasons"] == ["QUARANTINE_DRENCH_SPACING"]
    assert refused.json()["params"]["give_from"] == [day_of(BOUGHT, 11).isoformat()]
    day12 = pin(monkeypatch, day_of(BOUGHT, 12))
    still = await _one_goat(client, headers, late, day12, **ppr)
    assert still.status_code == 409, still.text
    assert still.json()["params"]["reasons"] == ["QUARANTINE_DRENCH_SPACING"]
    assert still.json()["params"]["give_from"] == [day_of(BOUGHT, 13).isoformat()]

    # Day 11 for the day-4 goat: the batch step lists her, with no spacing.
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr_step = await step(batch_id, "quarantine_ppr_vaccine")
    body = await review(client, headers, batch_id, ppr_step, event_date=day11.isoformat())
    assert body["target_animal_ids"] == [goat]
    assert body["deferred"] == []

    # A home-bred buck, drenched yesterday, is never held by this reason.
    pin(monkeypatch, day10)
    born = await client.post(
        "/api/animals",
        json={
            "tag_number": "HOME-1",
            "sex": "M",
            "source": "BORN",
            "date_of_birth": "2025-06-01",
            "current_bucket": "MALE_KIDS",
            "historical_import_reason": "Born on the farm before the app",
        },
        headers=headers,
    )
    assert born.status_code == 201, born.text
    home = int(born.json()["id"])
    drenched = await _one_goat(
        client, headers, home, day_of(BOUGHT, 9), type="DEWORMING", product_name="Fenbendazole"
    )
    assert drenched.status_code == 201, drenched.text
    given = await _one_goat(client, headers, home, day10, **ppr)
    if given.status_code != 201:
        reasons = (given.json().get("params") or {}).get("reasons", [])
        assert "QUARANTINE_DRENCH_SPACING" not in reasons, given.text


# ---------------------------------------------------------------------------
# 8. A seller's ET dose and the day-4 ET + TT step (R9 (2))
# ---------------------------------------------------------------------------
async def test_a_sellers_et_dose_eight_days_before_never_refuses_the_day_4_et_tt_step(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R9 (2): a seller row never counts toward a protocol duty, and on the
    ET-repeat check of batch duties it is a mark that never refuses. A
    carded seller ET dose 5 days before the purchase is 8 days before day 4:
    the ET + TT dose 1 step lists the goat and saves without an ET-repeat
    acknowledgement, and the farm's dose is her dose 1 (the day-25 booster
    lists her)."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (goat, other) = await buy(client, headers, BOUGHT, count=2, sex="M")
    seller = await _one_goat(
        client,
        headers,
        goat,
        BOUGHT - timedelta(days=5),
        type="VACCINE",
        product_name="ET vaccine",
        disease_target=ET,
        schedule_template_name=ET,
        given_before_purchase=True,
        certificate_number="AHD-ET-0042",
    )
    assert seller.status_code == 201, seller.text
    assert seller.json()[0]["given_before_purchase"] is True
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    assert (
        await record(client, headers, batch_id, drench, [goat, other], on=day4)
    ).status_code == 201
    et = await step(batch_id, "quarantine_et_dose1")
    body = await review(client, headers, batch_id, et, event_date=day4.isoformat())
    assert body["target_animal_ids"] == [goat, other]
    saved = await record(
        client, headers, batch_id, et, [goat, other], on=day4, disease_target="ET + TT"
    )
    assert saved.status_code == 201, saved.text
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 24))
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    booster = await step(batch_id, "quarantine_et_booster")
    body = await review(client, headers, batch_id, booster, event_date=day25.isoformat())
    assert body["target_animal_ids"] == [goat, other]


# ---------------------------------------------------------------------------
# 9. The quarantine pen's records (R8 (2), R11)
# ---------------------------------------------------------------------------
async def test_a_pen_drench_of_three_groups_is_no_full_combination_and_pen_vaccines_are_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R11: a pen-scope VACCINE record on QUARANTINE is refused while the pen
    holds batch goats (their batch steps give those doses), and a pen drench
    there is not. R8 (2): a pen drench of fenbendazole, levamisole and oral
    ivermectin with no closantel gave three of the four groups: the day-4
    drench keeps every goat listed and marked (not FULL_COMBINATION)."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    day2 = pin(monkeypatch, day_of(BOUGHT, 2))
    pen_vaccine = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": goats,
            "type": "VACCINE",
            "product_name": "ET vaccine",
            "disease_target": ET,
            "schedule_template_name": ET,
            "date": day2.isoformat(),
        },
        headers=headers,
    )
    assert pen_vaccine.status_code == 422, pen_vaccine.text
    pen_drench = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": goats,
            "type": "DEWORMING",
            "product_name": "Fenbendazole + Levamisole + Ivermectin oral",
            "date": day2.isoformat(),
        },
        headers=headers,
    )
    assert pen_drench.status_code == 201, pen_drench.text
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == goats
    assert body["not_listed"] == []
    marked = {int(item["animal_id"]) for item in body["already_dosed"] if not item["left_out"]}
    assert marked == set(goats)


# ---------------------------------------------------------------------------
# 10. Tenancy
# ---------------------------------------------------------------------------
async def test_another_farm_can_neither_review_record_mark_nor_skip_a_batch_step(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch's quarantine step answers another farm's owner as unknown: no
    review, no record (drench_later_ids included), no fitness mark, no skip."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    intruder = await owner_with_farm(client, "intruder@farm.in", "Other Farm")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    preview = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": drench.id},
        headers=intruder,
    )
    no_such = await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": 2_000_000_000},
        headers=intruder,
    )
    assert preview.status_code in (400, 404, 409, 422), preview.text
    assert (preview.status_code, preview.json()["detail"]) == (
        no_such.status_code,
        no_such.json()["detail"],
    )
    written = await record(
        client, intruder, batch_id, drench, [goats[0]], on=day4, drench_later_ids=[goats[1]]
    )
    # Exactly the answer to a duty id no farm has: nothing about this one leaks.
    unknown = Task(
        id=2_000_000_000,
        farm_id=0,
        title="",
        category="DEWORMING",
        due_date=day4,
    )
    nobody = await record(
        client, intruder, batch_id, unknown, [goats[0]], on=day4, drench_later_ids=[goats[1]]
    )
    assert written.status_code in (400, 404, 409, 422), written.text
    assert (written.status_code, written.json()["detail"]) == (
        nobody.status_code,
        nobody.json()["detail"],
    )
    pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    marked = await client.post(
        MARKS,
        json={"animal_ids": [goats[0]], "signs": ["FAMACHA_4_5"], "task_id": ppr.id},
        headers=intruder,
    )
    assert marked.status_code == 404, marked.text
    skipped = await client.post(
        f"/api/tasks/{drench.id}/skip", json={"reason": "not mine"}, headers=intruder
    )
    assert skipped.status_code == 404, skipped.text
    for task in await steps(batch_id):
        assert task.status == "PENDING", task.title_key
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(select(VaccineDeferral).where(VaccineDeferral.animal_id.in_(goats)))
        ).first() is None


async def test_drench_later_names_only_goats_the_drench_lists_and_one_vaccine_needs_a_tick(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R10: drench_later_ids may name only goats the drench step lists today:
    a goat of another batch, or one the full quarantine drench already left
    out, is refused 422 and nothing is written. R24: a quarantine ET + TT
    step's record must give at least one of its two vaccines (an empty
    schedule_components is refused), and the step stays open."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, (left, kept) = await buy(client, headers, BOUGHT, count=2, sex="M")
    _other_batch, (stranger,) = await buy(client, headers, BOUGHT, count=1, sex="M")
    day2 = pin(monkeypatch, day_of(BOUGHT, 2))
    full = await _one_goat(
        client,
        headers,
        left,
        day2,
        type="DEWORMING",
        product_name="Fenbendazole + Levamisole + Ivermectin oral + Closantel",
    )
    assert full.status_code == 201, full.text
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == [kept]
    assert [(int(item["animal_id"]), item["reason"]) for item in body["not_listed"]] == [
        (left, "FULL_COMBINATION")
    ]
    for named in ([stranger], [left]):
        refused = await record(
            client, headers, batch_id, drench, [kept], on=day4, drench_later_ids=named
        )
        assert refused.status_code == 422, refused.text
    assert (await _task(drench.id)).status == "PENDING"
    assert await goat_steps(batch_id, "quarantine_drench_catch_up") == []

    et = await step(batch_id, "quarantine_et_dose1")
    nothing = await record(
        client, headers, batch_id, et, [left, kept], on=day4, schedule_components=[]
    )
    assert nothing.status_code == 422, nothing.text
    assert (await _task(et.id)).status == "PENDING"
    assert await goat_steps(batch_id, "quarantine_tt_follow_up") == []
    assert await goat_steps(batch_id, "quarantine_et_follow_up") == []


# ---------------------------------------------------------------------------
# 11. QV-R05: the revision over real rows of the two new reasons
# ---------------------------------------------------------------------------
def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("quarantine_v2_independent_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


@asynccontextmanager
async def _rolled_back() -> AsyncIterator[AsyncConnection]:
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


async def _scalar(connection: AsyncConnection, sql: str, **params: object) -> Any:
    return (await connection.execute(text(sql), params)).scalar_one()


async def test_qv_r05_the_downgrade_removes_only_the_new_reasons_and_upgrades_again(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """QV-R05: rows written with QUARANTINE_DRENCH_SPACING and RELEASED_TODAY
    (a deferral row of each, and the given-anyway reasons of two vaccine
    records) leave on the downgrade, while an older reason's deferral row and
    the older reasons in the same records stay; the downgrade restores the
    narrower CHECKs (a new reason is refused) and the append-only trigger;
    a seller's dose stays, without its flag; the second upgrade succeeds and
    accepts the new reasons again."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    bought = date.today() - timedelta(days=40)
    created = await client.post(
        "/api/purchases/new",
        json={
            "date": bought.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": 2,
            "avg_age_months": 10,
            "create_animals": True,
            "sex": "M",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    batch_id = int(created.json()["id"])
    async with get_sessionmaker()() as db:
        goats = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
        duties = {
            str(task.title_key): int(task.id)
            for task in (
                await db.execute(select(Task).where(Task.purchase_batch_id == batch_id))
            ).scalars()
        }
    first, second = goats
    ppr, fmd = duties["quarantine_ppr_vaccine"], duties["quarantine_fmd_vaccine"]
    deferral = (
        "INSERT INTO vaccine_deferrals (farm_id, task_id, animal_id, programme, reason, "
        "deferred_on, give_from, give_from_estimated, detail, recorded_at) VALUES "
        "(:farm, :task, :animal, :programme, :reason, :on, :give_from, false, "
        "CAST(:detail AS jsonb), now()) RETURNING id"
    )
    event = (
        "INSERT INTO health_events (farm_id, animal_id, date, type, product_name, "
        "deferral_reasons, given_before_purchase, seller_card_seen, "
        "suspected_scheduled_disease, created_at) VALUES (:farm, :animal, :on, :type, "
        ":product, CAST(:reasons AS jsonb), :seller, false, false, now()) RETURNING id"
    )
    on = bought + timedelta(days=10)
    async with _rolled_back() as connection:
        spacing = await _scalar(
            connection,
            deferral,
            farm=farm_id,
            task=ppr,
            animal=first,
            programme="PPR",
            reason="QUARANTINE_DRENCH_SPACING",
            on=on,
            give_from=on + timedelta(days=3),
            detail=json.dumps({"variant": "dose"}),
        )
        released = await _scalar(
            connection,
            deferral,
            farm=farm_id,
            task=fmd,
            animal=first,
            programme="FMD",
            reason="RELEASED_TODAY",
            on=on,
            give_from=on + timedelta(days=1),
            detail="{}",
        )
        kept = await _scalar(
            connection,
            deferral,
            farm=farm_id,
            task=ppr,
            animal=second,
            programme="PPR",
            reason="FITNESS",
            on=on,
            give_from=on + timedelta(days=14),
            detail="{}",
        )
        both = await _scalar(
            connection,
            event,
            farm=farm_id,
            animal=first,
            on=on,
            type="VACCINE",
            product="PPR vaccine",
            reasons=json.dumps(["FITNESS", "QUARANTINE_DRENCH_SPACING"]),
            seller=False,
        )
        only_new = await _scalar(
            connection,
            event,
            farm=farm_id,
            animal=second,
            on=on,
            type="VACCINE",
            product="FMD vaccine",
            reasons=json.dumps(["RELEASED_TODAY"]),
            seller=False,
        )
        only_old = await _scalar(
            connection,
            event,
            farm=farm_id,
            animal=second,
            on=on,
            type="VACCINE",
            product="Goat pox vaccine",
            reasons=json.dumps(["FITNESS"]),
            seller=False,
        )
        seller = await _scalar(
            connection,
            event,
            farm=farm_id,
            animal=second,
            on=bought - timedelta(days=3),
            type="DEWORMING",
            product="Fenbendazole",
            reasons="[]",
            seller=True,
        )
        caplog.set_level(logging.INFO)
        await connection.run_sync(_apply, "downgrade")

        remaining = {
            int(row[0])
            for row in await connection.execute(
                text("SELECT id FROM vaccine_deferrals WHERE id IN (:a, :b, :c)"),
                {"a": spacing, "b": released, "c": kept},
            )
        }
        assert remaining == {kept}
        reasons = {
            int(row[0]): list(row[1])
            for row in await connection.execute(
                text("SELECT id, deferral_reasons FROM health_events WHERE id IN (:a, :b, :c)"),
                {"a": both, "b": only_new, "c": only_old},
            )
        }
        assert reasons == {both: ["FITNESS"], only_new: [], only_old: ["FITNESS"]}
        assert (
            await _scalar(
                connection, "SELECT count(*) FROM health_events WHERE id = :id", id=seller
            )
            == 1
        )
        enabled = await _scalar(
            connection,
            "SELECT tgenabled::text FROM pg_trigger "
            "WHERE tgname = 'trg_vaccine_deferrals_immutable'",
        )
        assert enabled == "O"
        savepoint = await connection.begin_nested()
        with pytest.raises(DBAPIError) as caught:
            await connection.execute(
                text(deferral),
                {
                    "farm": farm_id,
                    "task": fmd,
                    "animal": second,
                    "programme": "FMD",
                    "reason": "RELEASED_TODAY",
                    "on": on,
                    "give_from": on + timedelta(days=1),
                    "detail": "{}",
                },
            )
        await savepoint.rollback()
        assert "ck_vaccine_deferrals_reason" in str(caught.value)

        await connection.run_sync(_apply, "upgrade")
        again = await _scalar(
            connection,
            deferral,
            farm=farm_id,
            task=fmd,
            animal=second,
            programme="FMD",
            reason="RELEASED_TODAY",
            on=on,
            give_from=on + timedelta(days=1),
            detail="{}",
        )
        assert again
        flag = await _scalar(
            connection,
            "SELECT given_before_purchase FROM health_events WHERE id = :id",
            id=seller,
        )
        assert flag is False


# ===========================================================================
# Verification round 2 (the tester's cases after repair 1)
# ===========================================================================
async def _pending(batch_id: int) -> list[Task]:
    return [task for task in await steps(batch_id) if task.status == "PENDING"]


# ---------------------------------------------------------------------------
# 12. H06-PARTIAL: a tetanus-only ET + TT booster (R24 (1), design 7)
# ---------------------------------------------------------------------------
async def test_a_tt_only_et_booster_asks_her_et_booster_once_and_never_a_second_tetanus(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H06-PARTIAL in quarantine (R24 (1), design 7): with no ET vial on day 25
    the crew records the ET + TT booster with tetanus alone, and the missing
    ET becomes the ET follow-up, due tomorrow, for the same goats. That
    follow-up is each goat's ET booster (her one ET dose was day 4): it is the
    only duty that may ask it. No other ET + TT step may list her that day:
    she had her tetanus this morning. (Found: the planner also books an 'ET +
    TT booster catch-up' due the same day for the same goats; its review lists
    them again and a second tetanus-only record of it saves 201, a second
    tetanus dose the same day, after which the planner books yet another.)"""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 24))
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    booster = await step(batch_id, "quarantine_et_booster")
    body = await review(client, headers, batch_id, booster, event_date=day25.isoformat())
    assert body["target_animal_ids"] == goats
    saved = await record(
        client, headers, batch_id, booster, goats, on=day25, schedule_components=[TT]
    )
    assert saved.status_code == 201, saved.text
    assert {row["schedule_template_name"] for row in saved.json()} == {TT}
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(BOUGHT, 26), goats)
    await sweep(monkeypatch, farm_id, day25)
    pin(monkeypatch, day25)
    asked_again: list[tuple[str | None, date, list[int]]] = []
    for task in await _pending(batch_id):
        if task.category != "VACCINE" or task.id == follow_up.id or task.due_date > day25:
            continue
        listed = await review(client, headers, batch_id, task, event_date=day25.isoformat())
        if set(listed["target_animal_ids"]) & set(goats):
            asked_again.append((task.title_key, task.due_date, listed["target_animal_ids"]))
    assert asked_again == [], (
        "after a tetanus-only booster record the goats are asked their ET + TT booster again "
        f"today, besides tomorrow's ET follow-up: {asked_again}"
    )
    # The follow-up then gives the booster: her ET course is complete.
    day26 = pin(monkeypatch, day_of(BOUGHT, 26))
    given = await record(
        client,
        headers,
        batch_id,
        follow_up,
        goats,
        on=day26,
        product_name="ET vaccine",
        disease_target=ET,
    )
    assert given.status_code == 201, given.text
    await sweep(monkeypatch, farm_id, day26)
    assert [
        (task.title_key, task.due_date)
        for task in await _pending(batch_id)
        if task.title_key in ("quarantine_catch_up_et", "quarantine_catch_up_et_booster")
    ] == []


# ---------------------------------------------------------------------------
# 13. RA-13D: a pregnant arrival's overdue pre-kidding ET + TT duty (INV4)
# ---------------------------------------------------------------------------
async def _pregnant_arrival_past_her_pre_kidding_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, str], int, int, int, int]:
    """A female batch; one doe recorded on arrival at gestation day 98, so her
    pre-kidding ET + TT dose 1 is due on quarantine day 13 (EKD - 40; EKD is
    day 53) and is left unrecorded (no ET + TT in stock for it). The batch's
    days 1-11 are worked. Returns (headers, farm, batch, doe, other)."""
    from .test_health_fu_03_pregnant_arrivals import pre_kidding_duties, record_on_arrival

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (doe, other) = await buy(client, headers, BOUGHT, count=2, sex="F")
    await record_on_arrival(doe, gestation_day=98, recorded_on=BOUGHT)
    first_dose = [
        task
        for task in await pre_kidding_duties(farm_id, doe)
        if task.title_key == "pre_kidding_vaccine"
    ]
    assert [task.due_date for task in first_dose] == [day_of(BOUGHT, 13)]
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 10))
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    fmd = await step(batch_id, "quarantine_fmd_vaccine")
    body = await review(client, headers, batch_id, fmd, event_date=day11.isoformat())
    held = {int(item["animal_id"]): item for item in body["deferred"]}
    assert body["target_animal_ids"] == [other]
    assert held[doe]["reason"] == "FMD_CLOSTRIDIAL_SPACING"
    assert held[doe]["detail"]["title_key"] == "pre_kidding_vaccine"
    await _work(client, headers, batch_id, monkeypatch, through=day11)
    return headers, farm_id, batch_id, doe, other


async def _fmd_bookings(batch_id: int, animal_id: int) -> list[tuple[str | None, date]]:
    return [
        (task.title_key, task.due_date)
        for task in await _pending(batch_id)
        if task.title_key in ("quarantine_catch_up_fmd", "quarantine_catch_up_fmd_booster")
        and animal_id in listed_on(task)
    ]


async def test_ra_13d_an_overdue_pre_kidding_duty_books_no_fmd_catch_up_for_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-13D of the repair plan (INV4, INV5): while her own pre-kidding ET +
    TT duty is overdue, no FMD catch-up is booked for her (the rule would
    hold it on every later day), no vet duty asks her doses, and the batch's
    release is never held by an FMD duty of hers."""
    from .quarantine_v2_helpers import tasks_by_key

    _headers, farm_id, batch_id, doe, _other = await _pregnant_arrival_past_her_pre_kidding_day(
        client, monkeypatch
    )
    for number in (14, 18, 25, 30, 32, 39, 40, 44):
        await sweep(monkeypatch, farm_id, day_of(BOUGHT, number))
        assert await _fmd_bookings(batch_id, doe) == [], number
    assert [
        task.title_args
        for task in await tasks_by_key(farm_id, "quarantine_unplanned_dose_vet")
        if task.animal_id == doe
    ] == []


async def test_ra_13d_from_her_quiet_period_her_owed_fmd_is_excused_by_the_guard(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RA-13D of the repair plan: 'From EKD-14 her FMD items are EXCUSED
    (QUIET_PERIOD), owed after release.' Her kidding is due on day 53: from
    day 40 (EKD - 13) no vaccine may be given until kidding + 14, so FMD dose 1
    can no longer be given in quarantine and is a guard's dose (I11: owed
    after release, never a release block), not a dose still owed in
    quarantine. (Found: the plan keeps it OWED, FMD_CLOSTRIDIAL_SPACING,
    for as long as her pre-kidding duty stays open: the overdue-ask wait is
    judged before the guard.)"""
    from app.models import PurchaseBatch
    from app.services.quarantine_plan import PlanState, ensure_catch_ups

    _headers, farm_id, batch_id, doe, _other = await _pregnant_arrival_past_her_pre_kidding_day(
        client, monkeypatch
    )
    day41 = day_of(BOUGHT, 41)
    await sweep(monkeypatch, farm_id, day41)
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, batch_id)
        assert batch is not None
        result = await ensure_catch_ups(db, batch, business_day=day41)
        item = result.plans[doe]["FMD"]
        await db.rollback()
    assert (item.state, item.reason) == (PlanState.EXCUSED, "QUIET_PERIOD"), item


# ---------------------------------------------------------------------------
# 14. A not-drinking goat drenched on her own record (R8 (2), R10, INV6, INV7)
# ---------------------------------------------------------------------------
async def test_a_drench_catch_up_closes_once_the_vet_drenches_her_on_her_own_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G3 does not drink on day 4 and is on the day-5 drench catch-up; G2 too.
    On day 5 the vet gives G3 the four drugs on her own record (her full
    quarantine drench, R8 (2)) and G2 fenbendazole alone. The sweep then
    trims the catch-up to G2 (INV6 (iii): a tablet title never asks G3 a
    second drench), who stays listed and marked; G3's drench is no longer
    owed, so on day 11 she is held 7 days after her day-5 drench (give_from
    day 12), not for an owed drench; G2's drench is still owed (no date)."""
    from .quarantine_v2_helpers import drench_products

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (drinking, partial, full) = await buy(client, headers, BOUGHT, count=3, sex="M")
    products = await drench_products(client, headers)
    await _work(client, headers, batch_id, monkeypatch, through=day_of(BOUGHT, 3))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    saved = await record(
        client,
        headers,
        batch_id,
        drench,
        [drinking],
        on=day4,
        drench_later_ids=[partial, full],
    )
    assert saved.status_code == 201, saved.text
    [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert (catch_up.due_date, listed_on(catch_up)) == (day_of(BOUGHT, 5), [partial, full])

    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    four = await _one_goat(
        client,
        headers,
        full,
        day5,
        type="DEWORMING",
        product_ids=[
            products["fenbendazole"],
            products["levamisole"],
            products["ivermectin"],
            products["closantel"],
        ],
    )
    assert four.status_code == 201, four.text
    one = await _one_goat(
        client, headers, partial, day5, type="DEWORMING", product_ids=[products["fenbendazole"]]
    )
    assert one.status_code == 201, one.text
    await sweep(monkeypatch, farm_id, day5)
    trimmed = await _task(catch_up.id)
    assert (trimmed.status, listed_on(trimmed)) == ("PENDING", [partial])
    assert full not in (trimmed.title_args or {}).get("animal_ids", [])
    pin(monkeypatch, day5)
    body = await review(client, headers, batch_id, trimmed, event_date=day5.isoformat())
    assert body["target_animal_ids"] == [partial]
    assert {int(item["animal_id"]) for item in body["already_dosed"] if not item["left_out"]} == {
        partial
    }

    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    body = await review(client, headers, batch_id, ppr, event_date=day11.isoformat())
    held = {int(item["animal_id"]): item for item in body["deferred"]}
    assert body["target_animal_ids"] == [drinking]
    assert held[full]["reason"] == "QUARANTINE_DRENCH_SPACING"
    assert held[full]["give_from"] == day_of(BOUGHT, 12).isoformat()
    assert held[partial]["reason"] == "QUARANTINE_DRENCH_SPACING"
    assert held[partial]["give_from"] is None


# ---------------------------------------------------------------------------
# Verification round 3 (the independent tester).
#
# 15. H06-PARTIAL (R24 (1), register 'TT only: it counts only as tetanus'): a
#     one-vaccine record on a quarantine ET + TT step must count for the one
#     vaccine its ticks (schedule_components) confirm, whatever else the record
#     carries. The herd rounds already refuse a target that names other
#     vaccines than the ticks (SCHEDULE_COMPONENTS_TARGET_DETAIL); before
#     quarantine-v2 a one-vaccine record on these steps was refused outright.
# ---------------------------------------------------------------------------
async def _day_4_partial(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    **extra: object,
) -> tuple[int, int, list[int], httpx.Response]:
    """Two males bought on BOUGHT; the day-4 drench recorded, then the day-4
    ET + TT step recorded for its reviewed set with ``extra``. Returns
    (farm, batch, goats, the record's response)."""
    from .quarantine_v2_helpers import drench_all

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    product = extra.pop("_product", None)
    if isinstance(product, tuple):
        from .medicine_register_helpers import register_product

        name, programmes = product
        made = await register_product(
            client, headers, str(name), kind="VACCINE", route="SC", programmes=list(programmes)
        )
        extra["product_ids"] = [int(made["id"])]
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et_step = await step(batch_id, "quarantine_et_dose1")
    reviewed = await review(client, headers, batch_id, et_step, event_date=day4.isoformat())
    saved = await record(
        client, headers, batch_id, et_step, reviewed["target_animal_ids"], on=day4, **extra
    )
    return farm_id, batch_id, goats, saved


async def _credited(farm_id: int, goats: list[int]) -> dict[int, set[str]]:
    """The programmes the dose-evidence reader credits each goat with."""
    from app.services.health_rounds import vaccine_dose_lines

    async with get_sessionmaker()() as db:
        lines = await vaccine_dose_lines(db, farm_id, goats)
    credited: dict[int, set[str]] = {goat: set() for goat in goats}
    for line in lines:
        credited.setdefault(line.animal_id, set()).update(line.programmes)
    return credited


@pytest.mark.parametrize(
    ("given", "missing", "follow_up_key", "extra"),
    [
        pytest.param(
            TT,
            ET,
            "quarantine_et_follow_up",
            {"disease_target": "Enterotoxaemia (ET) + Tetanus (TT)"},
            id="tt-only-with-the-steps-canonical-target",
        ),
        pytest.param(
            ET,
            TT,
            "quarantine_tt_follow_up",
            {"disease_target": "ET + TT"},
            id="et-only-with-a-typed-et-tt-target",
        ),
        pytest.param(
            TT,
            ET,
            "quarantine_et_follow_up",
            {"disease_target": TT, "_product": ("Raksha ET + TT", (ET, TT))},
            id="tt-only-with-the-combined-vial-picked",
        ),
    ],
)
async def test_a_one_vaccine_record_counts_only_the_vaccine_its_ticks_confirm(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    given: str,
    missing: str,
    follow_up_key: str,
    extra: dict[str, object],
) -> None:
    """H06-PARTIAL (R24 (1)): the crew records the day-4 ET + TT step with only
    ``given`` ticked (schedule_components), while the record's target text
    or its registered product names both vaccines: the step's own canonical
    target (what the health page prefills for this step,
    QUARANTINE_STEP_TARGETS), a typed 'ET + TT', or the combined ET + TT vial
    picked from the medicine register (the health page then sends the ticked
    vaccine as the target).

    Either the server refuses the contradiction (422: the crew corrects the
    ticks or the product), or it saves a record that counts for ``given``
    alone and lists both goats on the follow-up for ``missing``. It must
    never save a record every dose reader credits with ``missing`` too: a
    tetanus-only dose counted as ET dose 1 closes the ET follow-up 'given
    since' and leaves the goat with one real ET dose of the course the
    release needs (register H06-PARTIAL: 'TT only: it counts only as
    tetanus'; ET is the release condition)."""
    payload = dict(extra)
    payload["schedule_components"] = [given]
    farm_id, batch_id, goats, saved = await _day_4_partial(client, monkeypatch, **payload)
    if saved.status_code == 422:
        return
    assert saved.status_code == 201, saved.text
    credited = await _credited(farm_id, goats)
    assert all(missing not in programmes for programmes in credited.values()), (
        f"a record confirming only {given} is credited with {missing} too: {credited}; "
        f"stored targets {[row['disease_target'] for row in saved.json()]}"
    )
    assert [listed_on(task) for task in await goat_steps(batch_id, follow_up_key)] == [goats]


async def test_a_one_vaccine_record_with_its_own_vaccines_target_still_counts_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control for the case above: the health page's own payload with no
    product (the ticked vaccine as the target) counts for that vaccine alone
    and lists both goats on the other's follow-up."""
    farm_id, batch_id, goats, saved = await _day_4_partial(
        client, monkeypatch, schedule_components=[TT], disease_target=TT
    )
    assert saved.status_code == 201, saved.text
    credited = await _credited(farm_id, goats)
    assert credited == {goat: {TT} for goat in goats}
    assert [listed_on(task) for task in await goat_steps(batch_id, "quarantine_et_follow_up")] == [
        goats
    ]


# ---------------------------------------------------------------------------
# 16. The protocol worked day by day, as the crew and the 5-minute sweep do
#     (I4, I5, INV4, INV5, INV7, INV9): every planner booking lists its goats
#     on its own day, every dose step due today records or closes, no PPR,
#     goat pox or FMD falls within 6 days after a drench, no FMD within 6 days
#     after an ET-giving or tetanus dose, every goat leaves with her courses
#     done, and the batch is released.
# ---------------------------------------------------------------------------
_PLANNER_KEYS = frozenset(
    {
        "quarantine_catch_up_ppr",
        "quarantine_catch_up_goat_pox",
        "quarantine_catch_up_fmd",
        "quarantine_catch_up_fmd_booster",
        "quarantine_catch_up_et",
        "quarantine_catch_up_et_booster",
    }
)
_LIVE_OR_FMD = frozenset({"PPR", "Goat Pox", "FMD"})
_CLOSTRIDIAL = frozenset({ET, TT, "ET + TT pre-kidding"})


def _number(day: date) -> int:
    return (day - BOUGHT).days + 1


async def _walk_batch(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    sex: str = "M",
    last_day: int = 75,
    partial: dict[str, list[str]] | None = None,
    held_until: dict[str, int] | None = None,
    not_drinking: frozenset[tuple[int, int]] = frozenset(),
    fever: frozenset[tuple[int, int]] = frozenset(),
    void_drench: frozenset[tuple[int, int]] = frozenset(),
) -> tuple[list[str], int | None, list[int], int]:
    """Walk a 3-goat batch bought on BOUGHT to ``last_day``: each day the
    sweep runs, then every PENDING VACCINE or DEWORMING step due by today is
    reviewed and recorded for its reviewed set (``partial``: a step key
    recorded with those vaccines ticked; ``held_until``: a step key left
    unrecorded before that day, a vaccine out of stock), every other step is
    Done on its day, and from day 45 the release is tried. ``not_drinking``
    and ``fever`` are (day, goat index) pairs: ticked 'not drinking' on that
    day's drench, marked FEVER 40.6 on that day's vaccine steps.
    ``void_drench``: the owner voids that goat's latest drench that day.
    Returns (problems, release day, goats, batch)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex=sex)
    problems: list[str] = []
    released: int | None = None
    for number in range(1, last_day + 1):
        today_ = day_of(BOUGHT, number)
        await sweep(monkeypatch, farm_id, today_)
        for day, index in sorted(void_drench):
            if day != number:
                continue
            async with get_sessionmaker()() as db:
                from app.models import HealthEvent, live_health_event

                event_id = (
                    await db.execute(
                        select(HealthEvent.id)
                        .where(
                            HealthEvent.animal_id == goats[index],
                            HealthEvent.type == "DEWORMING",
                            live_health_event(),
                        )
                        .order_by(HealthEvent.id.desc())
                        .limit(1)
                    )
                ).scalar_one()
            voided = await client.post(
                f"/api/health/events/{event_id}/void",
                json={
                    "reason": "Recorded on the wrong goat",
                    "ask_again": True,
                    "lift_withdrawal_acknowledged": True,
                },
                headers=headers | {"Idempotency-Key": f"qv2-test3-void-{batch_id}-{number}"},
            )
            assert voided.status_code == 200, voided.text
            await sweep(monkeypatch, farm_id, today_)
        marked_today = {goats[index] for day, index in fever if day == number}
        passed: set[int] = set()
        for _round in range(80):
            todo = sorted(
                (
                    task
                    for task in await steps(batch_id)
                    if task.status == "PENDING"
                    and task.due_date <= today_
                    and task.category != "BUCKET_MOVE"
                    and task.id not in passed
                ),
                key=lambda task: (task.due_date, task.id),
            )
            if not todo:
                break
            task = todo[0]
            passed.add(task.id)
            key = task.title_key or ""
            if held_until is not None and number < held_until.get(key, 0):
                continue
            if task.category not in ("VACCINE", "DEWORMING"):
                if task.due_date == today_:
                    done = await client.post(f"/api/tasks/{task.id}/complete", headers=headers)
                    assert done.status_code == 200, (key, done.text)
                continue
            if task.category == "VACCINE":
                named = set(listed_on(task)) if "catch_up" in key or "follow_up" in key else None
                sick = sorted(goat for goat in marked_today if named is None or goat in named)
                if sick:
                    await mark(client, headers, task, sick, ["FEVER"], temperature_c=40.6)
            response = await client.post(
                PREVIEW,
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": task.id,
                    "event_date": today_.isoformat(),
                },
                headers=headers,
            )
            if response.status_code != 200:
                problems.append(f"day {number}: review of {key} answered {response.status_code}")
                continue
            body = response.json()
            targets = [int(item) for item in body["target_animal_ids"]]
            if key in _PLANNER_KEYS and task.due_date == today_:
                missing = sorted(set(listed_on(task)) - set(targets) - marked_today)
                if missing:
                    problems.append(
                        f"day {number}: I4: {key} names {listed_on(task)}, lists {targets}: "
                        f"{[(item['animal_id'], item['reason']) for item in body['deferred']]}"
                    )
            later = [
                goats[index]
                for day, index in sorted(not_drinking)
                if day == number and goats[index] in targets and task.category == "DEWORMING"
            ]
            expected = [goat for goat in targets if goat not in later]
            if not expected and not later and not body.get("closes_without_dose"):
                if task.due_date == today_:
                    problems.append(f"day {number}: {key} lists nobody and cannot close")
                continue
            extra: dict[str, object] = {}
            if key in ET_TT_KEYS:
                extra["disease_target"] = "ET + TT"
            components = (partial or {}).get(key)
            if components is not None and expected:
                extra["schedule_components"] = components
                extra["disease_target"] = components[0] if len(components) == 1 else "ET + TT"
            if later:
                extra["drench_later_ids"] = later
            if body.get("recent_et_doses"):
                extra["et_repeat_acknowledged"] = True
            saved = await record(client, headers, batch_id, task, expected, on=today_, **extra)
            if saved.status_code != 201:
                problems.append(f"day {number}: {key} record {saved.status_code} {saved.text}")
        if number >= QUARANTINE_RELEASE_DAY and released is None:
            duty = await _release_duty(batch_id)
            if duty.status == "PENDING":
                pin(monkeypatch, today_)
                done = await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)
                if done.status_code == 200:
                    released = number
    return problems, released, goats, batch_id


async def _dose_problems(goats: list[int], released: int | None) -> list[str]:
    """The dose log's spacing and courses (live farm doses after purchase)."""
    from app.models import HealthEvent, live_health_event

    async with get_sessionmaker()() as db:
        events = list(
            (
                await db.execute(
                    select(HealthEvent)
                    .where(HealthEvent.animal_id.in_(goats), live_health_event())
                    .order_by(HealthEvent.date, HealthEvent.id)
                )
            ).scalars()
        )
    problems: list[str] = []
    for goat in goats:
        mine = [event for event in events if event.animal_id == goat]
        drenches = [event.date for event in mine if event.type == "DEWORMING"]
        vaccines = [
            (event.date, event.schedule_template_name or "")
            for event in mine
            if event.type == "VACCINE"
        ]
        for day, name in vaccines:
            if name in _LIVE_OR_FMD and any(
                drench <= day <= drench + timedelta(days=6) for drench in drenches
            ):
                problems.append(f"goat {goat}: {name} on day {_number(day)}, near a drench")
            if name == "FMD" and any(
                other in _CLOSTRIDIAL and other_day <= day <= other_day + timedelta(days=6)
                for other_day, other in vaccines
            ):
                problems.append(f"goat {goat}: FMD on day {_number(day)}, near a clostridial dose")
            if released is not None and _number(day) > released:
                problems.append(f"goat {goat}: {name} on day {_number(day)}, after release")
        et_days = sorted(day for day, name in vaccines if name == ET)
        fmd_days = sorted(day for day, name in vaccines if name == "FMD")
        if not (et_days and et_days[-1] - et_days[0] >= timedelta(days=14)):
            problems.append(f"goat {goat}: ET course not complete: {et_days}")
        if not (fmd_days and fmd_days[-1] - fmd_days[0] >= timedelta(days=21)):
            problems.append(f"goat {goat}: FMD course not complete: {fmd_days}")
        if not any(name == "PPR" for _day, name in vaccines):
            problems.append(f"goat {goat}: no PPR")
    return problems


async def test_a_batch_with_a_thirsty_goat_and_a_feverish_one_is_worked_to_its_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G2 does not drink on day 4 (drenched on day 5); G1 has a fever on day
    11 and again on day 18 (PPR and goat pox on day 25, FMD dose 1 on day 32
    after her day-25 ET booster, its booster on day 53). Every booking lists
    its goats on its own day and the batch leaves with every course done."""
    problems, released, goats, batch_id = await _walk_batch(
        client,
        monkeypatch,
        not_drinking=frozenset({(4, 1)}),
        fever=frozenset({(11, 0), (18, 0)}),
    )
    problems += await _dose_problems(goats, released)
    assert problems == []
    assert released == 53
    assert [
        (task.title_key, _number(task.due_date), listed_on(task))
        for task in await goat_steps(batch_id, "quarantine_catch_up_fmd", status="DONE")
    ] == [
        ("quarantine_catch_up_fmd", 18, [goats[1]]),
        ("quarantine_catch_up_fmd", 32, [goats[0]]),
    ]


async def test_an_et_stock_out_from_day_4_to_day_20_is_worked_to_its_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A female batch: the day-4 ET + TT recorded tetanus-only (no ET in
    stock) and its ET follow-up left until day 20 (RA-13's dates): ET dose 1
    on day 20, FMD dose 1 on day 30, the ET booster on day 39 and the FMD
    booster on day 53, with no FMD in the week either side of an ET dose."""
    problems, released, goats, _batch_id = await _walk_batch(
        client,
        monkeypatch,
        sex="F",
        partial={"quarantine_et_dose1": [TT]},
        held_until={"quarantine_et_follow_up": 20},
    )
    problems += await _dose_problems(goats, released)
    assert problems == []
    assert released == 53


async def test_a_voided_drench_on_day_37_is_given_again_before_the_fmd_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INV7 (repair 2): the owner voids G1's day-4 drench on day 37 (recorded
    on the wrong goat); her drench is booked for day 38 and stays due there
    on every sweep, and her day-39 FMD booster waits the week after it (day
    53). The other goats are released with her."""
    problems, released, goats, batch_id = await _walk_batch(
        client, monkeypatch, void_drench=frozenset({(37, 0)})
    )
    problems += await _dose_problems(goats, released)
    assert problems == []
    assert released == 53
    assert [
        (_number(task.due_date), listed_on(task))
        for task in await goat_steps(batch_id, "quarantine_drench_catch_up", status="DONE")
    ] == [(38, [goats[0]])]


# ---------------------------------------------------------------------------
# Verification round 4 (the independent tester).
#
# 17. Whole batches worked day by day by the crew and the 5-minute sweep, for
#     the batch shapes the earlier walks leave out: bought kids whose own ages
#     are recorded (R7, R12 (3), R27, R28), a Qurbani-age male batch bought
#     for Bakrid 2027 (R26, CAL-BAKRID), females of unknown age with a thirsty
#     and a feverish goat, and a day-4 handling done two days late. Every
#     dose step is recorded for the set its review lists on its own day (an
#     empty set closes it when the review says so), every other step is Done
#     on its day, the release is tried from day 45, and after each day's work
#     the sweep runs twice more (the second run changes nothing). The dose
#     log is then read with the evidence rule (health_rounds.vaccine_dose_lines)
#     and judged against the register: the drench spacing both ways (I5), FMD
#     clear of clostridial doses and the ET day, no dose after the release,
#     the courses each goat leaves with, and the Bakrid guard's windows.
# ---------------------------------------------------------------------------
_R4_GAP_PROGRAMMES = frozenset({"PPR", "Goat Pox", "FMD", "Haemorrhagic Septicaemia (HS)", "CCPP"})
_R4_CLOSTRIDIAL = frozenset({ET, TT, "ET + TT pre-kidding", "Black Quarter"})


@dataclass(frozen=True)
class _R4Walk:
    """What a walked batch left: problems met on the way, its release day
    (protocol day number, None: not released), its goats, batch and farm."""

    problems: list[str]
    released: int | None
    goats: list[int]
    batch_id: int
    farm_id: int
    headers: dict[str, str]
    reviews: list[tuple[int, str, list[int], dict[int, str], dict[int, str]]]


async def _r4_batch_state(batch_id: int) -> list[tuple[object, ...]]:
    """The batch's steps as the planner and the board read them."""
    return [
        (task.id, task.title_key, task.status, task.due_date, json.dumps(task.title_args or {}))
        for task in await steps(batch_id)
    ]


async def _r4_walk(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    bought: date,
    sex: str,
    count: int,
    avg_age_months: float,
    last_day: int,
    setup: Callable[[dict[str, str], int, int, list[int]], Awaitable[None]] | None = None,
    not_drinking: frozenset[tuple[int, int]] = frozenset(),
    fever: frozenset[tuple[int, int]] = frozenset(),
    held_until: dict[str, int] | None = None,
) -> _R4Walk:
    """Buy ``count`` goats on ``bought`` and work the batch day by day to
    ``last_day`` (or two days past its release). Each day the sweep runs
    first; then every PENDING VACCINE or DEWORMING step due by today is
    reviewed on today and recorded for exactly its reviewed set (the
    review's empty set only when it says closes_without_dose), every other
    step due today is Done, and from day 45 the release is tried.
    ``not_drinking`` and ``fever`` are (day, goat index) pairs: ticked 'not
    drinking: drench later' on that day's drench steps; marked FEVER 40.6 on
    that day's vaccine steps that list her. ``held_until``: a step key the
    crew records only from that protocol day (late, dated the day it is
    given). After each day's work the planner's sweep runs twice more: the
    second run must change nothing (it returns 0 and leaves every step as
    it was), so no booking flaps between runs."""
    from app.services.quarantine_plan import refresh_quarantine_plans

    pin(monkeypatch, bought)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(
        client, headers, bought, count=count, sex=sex, avg_age_months=avg_age_months
    )
    if setup is not None:
        await setup(headers, farm_id, batch_id, goats)
    problems: list[str] = []
    reviews: list[tuple[int, str, list[int], dict[int, str], dict[int, str]]] = []
    released: int | None = None
    for number in range(1, last_day + 1):
        today_ = day_of(bought, number)
        await sweep(monkeypatch, farm_id, today_)
        sick = {goats[index] for day, index in fever if day == number}
        thirsty = {goats[index] for day, index in not_drinking if day == number}
        passed: set[int] = set()
        for _round in range(80):
            todo = sorted(
                (
                    task
                    for task in await steps(batch_id)
                    if task.status == "PENDING"
                    and task.due_date <= today_
                    and task.category != "BUCKET_MOVE"
                    and task.id not in passed
                ),
                key=lambda task: (task.due_date, task.id),
            )
            if not todo:
                break
            task = todo[0]
            passed.add(task.id)
            key = task.title_key or ""
            if held_until is not None and number < held_until.get(key, 0):
                continue
            if task.category not in ("VACCINE", "DEWORMING"):
                if task.due_date == today_:
                    pin(monkeypatch, today_)
                    done = await client.post(f"/api/tasks/{task.id}/complete", headers=headers)
                    if done.status_code != 200:
                        problems.append(f"day {number}: {key} Done {done.status_code} {done.text}")
                continue
            pin(monkeypatch, today_)

            async def reviewed(duty: Task = task, on: date = today_) -> dict[str, Any]:
                response = await client.post(
                    PREVIEW,
                    json={
                        "scope": "batch",
                        "purchase_batch_id": batch_id,
                        "task_id": duty.id,
                        "event_date": on.isoformat(),
                    },
                    headers=headers,
                )
                if response.status_code != 200:
                    return {}
                body: dict[str, Any] = response.json()
                return body

            body = await reviewed()
            if not body:
                problems.append(f"day {number}: review of {key} failed")
                continue
            if task.category == "VACCINE":
                marked = sorted(sick & {int(item) for item in body["target_animal_ids"]})
                if marked:
                    await mark(client, headers, task, marked, ["FEVER"], temperature_c=40.6)
                    body = await reviewed()
            targets = [int(item) for item in body["target_animal_ids"]]
            reviews.append(
                (
                    number,
                    key,
                    targets,
                    {int(item["animal_id"]): str(item["reason"]) for item in body["deferred"]},
                    {int(item["animal_id"]): str(item["reason"]) for item in body["not_listed"]},
                )
            )
            later = sorted(thirsty & set(targets)) if task.category == "DEWORMING" else []
            expected = [goat for goat in targets if goat not in later]
            if not expected and not later and not body.get("closes_without_dose"):
                if task.due_date == today_:
                    problems.append(f"day {number}: {key} lists nobody and cannot close")
                continue
            extra: dict[str, object] = {}
            if key in ET_TT_KEYS:
                extra["disease_target"] = "ET + TT"
            if body.get("recent_et_doses"):
                extra["et_repeat_acknowledged"] = True
            if later:
                extra["drench_later_ids"] = later
            saved = await record(client, headers, batch_id, task, expected, on=today_, **extra)
            if saved.status_code != 201:
                problems.append(f"day {number}: {key} record {saved.status_code} {saved.text}")
        if number >= QUARANTINE_RELEASE_DAY and released is None:
            duty = await _release_duty(batch_id)
            if duty.status == "PENDING":
                pin(monkeypatch, today_)
                done = await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)
                if done.status_code == 200:
                    released = number
        # The 5-minute sweep again, twice: the second run changes nothing.
        pin(monkeypatch, today_)
        async with get_sessionmaker()() as db:
            await refresh_quarantine_plans(db, farm_id, today_)
            await db.commit()
        before = await _r4_batch_state(batch_id)
        async with get_sessionmaker()() as db:
            again = await refresh_quarantine_plans(db, farm_id, today_)
            await db.commit()
        after = await _r4_batch_state(batch_id)
        if again or before != after:
            problems.append(
                f"day {number}: a repeated sweep changed {again} steps: "
                f"{sorted(set(after) - set(before))}"
            )
        if released is not None and number >= released + 2:
            break
    return _R4Walk(problems, released, goats, batch_id, farm_id, headers, reviews)


async def _r4_dose_days(
    farm_id: int, goats: list[int], bought: date
) -> dict[int, dict[str, list[int]]]:
    """Each goat's live farm doses since her purchase as protocol day numbers,
    by programme as the evidence rule credits them, and 'Deworming' for her
    drench records (seller rows left out)."""
    from app.models import HealthEvent, live_health_event
    from app.services.health_rounds import vaccine_dose_lines

    found: dict[int, dict[str, list[int]]] = {goat: {} for goat in goats}
    async with get_sessionmaker()() as db:
        for line in await vaccine_dose_lines(db, farm_id, goats, since=bought):
            if line.seller:
                continue
            for programme in line.programmes:
                found[line.animal_id].setdefault(programme, []).append(
                    (line.dose_day - bought).days + 1
                )
        drenches = (
            await db.execute(
                select(HealthEvent.animal_id, HealthEvent.date, HealthEvent.dosed_on)
                .where(
                    HealthEvent.farm_id == farm_id,
                    HealthEvent.animal_id.in_(goats),
                    HealthEvent.type == "DEWORMING",
                    HealthEvent.given_before_purchase.is_(False),
                    live_health_event(),
                )
                .order_by(HealthEvent.date, HealthEvent.id)
            )
        ).all()
    for animal_id, on, dosed_on in drenches:
        if animal_id is None:
            continue
        day = dosed_on or on
        found[int(animal_id)].setdefault("Deworming", []).append((day - bought).days + 1)
    return {
        goat: {name: sorted(set(days)) for name, days in by_programme.items()}
        for goat, by_programme in found.items()
    }


def _r4_spacing_problems(doses: dict[int, dict[str, list[int]]], released: int | None) -> list[str]:
    """The register's spacing in the dose log (I5, INV5, R18 (4), R32): no
    PPR, goat pox, FMD, HS or CCPP from 6 days before to 6 days after a
    drench; no FMD on, or in the 6 days after, a clostridial dose; no FMD on
    the ET day (day 25); no dose after the release day (round A's release is
    the whole-batch one: a catch-up recorded on the release morning is
    allowed; round C's VACCINE_TODAY floor, R32 (1), moves such a release to
    the next day)."""
    problems: list[str] = []
    for goat, by_programme in doses.items():
        drenches = by_programme.get("Deworming", [])
        clostridial = sorted(
            {day for name in _R4_CLOSTRIDIAL for day in by_programme.get(name, [])}
        )
        for name, days in by_programme.items():
            for day in days:
                if name in _R4_GAP_PROGRAMMES and any(
                    abs(day - drench) <= 6 for drench in drenches
                ):
                    problems.append(f"goat {goat}: {name} on day {day}, within 6 days of a drench")
                if name == "FMD" and any(0 <= day - other <= 6 for other in clostridial):
                    problems.append(f"goat {goat}: FMD on day {day}, near a clostridial dose")
                if name == "FMD" and day == 25:
                    problems.append(f"goat {goat}: FMD on the ET day")
                if released is not None and name != "Deworming" and day > released:
                    problems.append(f"goat {goat}: {name} on day {day}, after release")
    return problems


async def test_r4_bought_kids_of_recorded_ages_are_worked_to_their_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three doelings with their own ages recorded at arrival (R28), bought on
    BOUGHT (3 Aug 2026):

    * K1, 2 months 20 days: drenched on day 4 (2 months+, R7); ET dose 1 on
      day 4 and its booster on day 25; she reaches FMD's valid age (4 months
      less 14 days) on day 30, but the 6 days after her day-25 ET booster
      keep FMD off day 30, so FMD dose 1 on day 32 and its booster on day 53
      (R27: owed in quarantine, the release floors apply); PPR and goat pox
      (4 months less 7 days, day 37) on day 39; bought under 3 months, she is
      no possible pregnancy, so she gets goat pox. Released on day 53.
    * K2, 1 month 15 days: under 2 months on day 4 (BELOW_DRENCH_AGE), she
      turns 2 months on day 17 and is drenched on the first handling day
      after, day 18 (R7, by day 25); ET from 7 days old (R12 (3)) on days 4
      and 25; PPR, goat pox and FMD only after day 39 (NOT_APPLICABLE: the
      kids' course, never a release block).
    * K3, 3 months 10 days: FMD's valid age on day 9, so FMD on day 11 and
      its booster on day 39; PPR's on day 16, so PPR on day 18; bought at 3
      months or older she is a possible pregnancy (the 3-month line): no
      goat pox in quarantine (owed after release).
    """
    from app.utils import add_months

    k1_born = BOUGHT - timedelta(days=80)
    k2_born = BOUGHT - timedelta(days=45)
    k3_born = BOUGHT - timedelta(days=100)

    async def ages(headers: dict[str, str], farm_id: int, batch_id: int, goats: list[int]) -> None:
        del headers, farm_id, batch_id
        from .quarantine_v2_helpers import own_age

        for goat, born in zip(goats, (k1_born, k2_born, k3_born), strict=True):
            await own_age(goat, born, BOUGHT)

    walk = await _r4_walk(
        client,
        monkeypatch,
        bought=BOUGHT,
        sex="F",
        count=3,
        avg_age_months=3,
        last_day=70,
        setup=ages,
    )
    k1, k2, k3 = walk.goats
    # The ages the expectations rest on (protocol day numbers).
    assert _number(add_months(k1_born, 4) - timedelta(days=14)) == 30
    assert _number(add_months(k1_born, 4) - timedelta(days=7)) == 37
    assert _number(add_months(k2_born, 2)) == 17
    assert _number(add_months(k3_born, 4) - timedelta(days=14)) == 9
    assert _number(add_months(k3_born, 4) - timedelta(days=7)) == 16
    doses = await _r4_dose_days(walk.farm_id, walk.goats, BOUGHT)
    problems = walk.problems + _r4_spacing_problems(doses, walk.released)
    assert problems == []
    assert doses[k1] == {
        ET: [4, 25],
        TT: [4, 25],
        "FMD": [32, 53],
        "PPR": [39],
        "Goat Pox": [39],
        "Deworming": [4],
    }
    assert doses[k2] == {ET: [4, 25], TT: [4, 25], "Deworming": [18]}
    assert doses[k3] == {
        ET: [4, 25],
        TT: [4, 25],
        "FMD": [11, 39],
        "PPR": [18],
        "Deworming": [4],
    }
    assert walk.released == 53


async def test_r4_a_qurbani_age_male_batch_bought_for_bakrid_is_worked_to_its_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R26 and CAL-BAKRID: three males of 14 months bought on 1 Apr 2027 for
    Bakrid on 17 May 2027 (15 months on the day: the Qurbani lot). Their
    day 45 (15 May) is before Bakrid + 6, so the guard binds the batch's
    lists: no FMD from 18 Mar (60 days before), no vaccine from 19 Apr (28
    days before). So: drench and ET + TT dose 1 on day 4 (4 Apr); PPR and
    goat pox on day 11 (11 Apr); FMD dose 1 left out on day 11 (BAKRID_FMD)
    and owed after the festival, never in quarantine; the day-25 ET booster
    (25 Apr) would fall in the 28-day window, so it is pulled to the last
    handling day before it 14+ days after dose 1: day 18 (18 Apr), and the
    day-25 step leaves them out as course-complete. No vaccine is given
    from 19 Apr; the batch is released on day 45, and FMD is owed after
    the festival (owed_doses, from 24 May)."""
    from app.services.health_rounds import owed_doses

    from .herd_round_deferrals_helpers import place_bakrid_calendar

    place_bakrid_calendar(monkeypatch)
    bought = date(2027, 4, 1)
    walk = await _r4_walk(
        client, monkeypatch, bought=bought, sex="M", count=3, avg_age_months=14, last_day=60
    )
    doses = await _r4_dose_days(walk.farm_id, walk.goats, bought)
    problems = walk.problems + _r4_spacing_problems(doses, walk.released)
    assert problems == []
    for goat in walk.goats:
        assert doses[goat] == {
            ET: [4, 18],
            TT: [4, 18],
            "PPR": [11],
            "Goat Pox": [11],
            "Deworming": [4],
        }, goat
    window = (date(2027, 4, 19) - bought).days + 1
    assert all(
        day < window
        for by_programme in doses.values()
        for name, days in by_programme.items()
        if name != "Deworming"
        for day in days
    )
    assert walk.released == QUARANTINE_RELEASE_DAY
    fmd_day11 = [entry for entry in walk.reviews if entry[1] == "quarantine_fmd_vaccine"]
    assert fmd_day11 and all(
        entry[3] == dict.fromkeys(walk.goats, "BAKRID_FMD") and entry[2] == []
        for entry in fmd_day11
    ), fmd_day11
    booster_day25 = [entry for entry in walk.reviews if entry[1] == "quarantine_et_booster"]
    assert booster_day25 and booster_day25[-1][4] == dict.fromkeys(walk.goats, "COURSE_COMPLETE"), (
        booster_day25
    )
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, walk.farm_id, animal_ids=walk.goats, programmes=["FMD"])
    assert sorted(animal for animal, _programme in owed) == walk.goats
    assert {entry.reason for entry in owed.values()} == {"BAKRID_FMD"}
    assert {entry.give_from for entry in owed.values()} == {date(2027, 5, 24)}


async def test_r4_the_bakrid_guard_binds_a_batch_only_when_its_day_45_is_by_bakrid_plus_6(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R26's batch scope at its edge (Bakrid 17 May 2027; Bakrid + 6 is 23
    May): a male batch bought 9 Apr 2027 has its day 45 on 23 May, so its
    day-11 lists (19 Apr, the first day of the 28-day window) leave the
    Qurbani-age males out of PPR, goat pox (BAKRID_VACCINE) and FMD
    (BAKRID_FMD); one bought 10 Apr has its day 45 on 24 May (the catch-up
    day), is sold at none of this festival, and its day-11 lists give all
    three."""
    from .herd_round_deferrals_helpers import place_bakrid_calendar
    from .quarantine_v2_helpers import progress

    place_bakrid_calendar(monkeypatch)
    keys = ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine")
    expected: dict[date, dict[str, str | None]] = {
        date(2027, 4, 9): {
            "quarantine_ppr_vaccine": "BAKRID_VACCINE",
            "quarantine_goat_pox_vaccine": "BAKRID_VACCINE",
            "quarantine_fmd_vaccine": "BAKRID_FMD",
        },
        date(2027, 4, 10): dict.fromkeys(keys),
    }
    from .test_cadence import age_farm_creation

    for number, (bought, reasons) in enumerate(expected.items()):
        # One batch per farm: each farm's quarantine pen holds one batch.
        pin(monkeypatch, bought)
        headers = await owner_with_farm(
            client, email=f"owner{number}@farm.in", farm_name=f"Farm {number}"
        )
        await age_farm_creation(int(headers["X-Farm-Id"]), date(2024, 1, 1))
        batch_id, goats = await buy(client, headers, bought, count=2, sex="M", avg_age_months=14)
        assert day_of(bought, QUARANTINE_RELEASE_DAY) == bought + timedelta(days=44)
        # The day-4 drench and ET + TT dose 1, each for its reviewed set.
        await progress(client, headers, batch_id, bought, monkeypatch, through=4)
        day11 = pin(monkeypatch, day_of(bought, 11))
        for key in keys:
            body = await review(
                client, headers, batch_id, await step(batch_id, key), event_date=day11.isoformat()
            )
            reason = reasons[key]
            deferred = {int(item["animal_id"]): item["reason"] for item in body["deferred"]}
            if reason is None:
                assert (body["target_animal_ids"], deferred) == (goats, {}), (bought, key)
            else:
                assert body["target_animal_ids"] == [], (bought, key)
                assert deferred == dict.fromkeys(goats, reason), (bought, key)


# ---------------------------------------------------------------------------
# 18. H06-PARTIAL (R24 (1)(2)): a follow-up stands for the vaccine its
#     one-vaccine record left out, so only a vial that gives that vaccine
#     closes it; the vial of the vaccine already given is refused and credits
#     nothing.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("given", "follow_up_key"),
    [
        pytest.param(TT, "quarantine_et_follow_up", id="tt-given-so-the-et-follow-up"),
        pytest.param(ET, "quarantine_tt_follow_up", id="et-given-so-the-tt-follow-up"),
    ],
)
async def test_r4_a_follow_up_closes_only_with_a_vial_giving_its_own_vaccine(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    given: str,
    follow_up_key: str,
) -> None:
    """The day-4 ET + TT step recorded with the single-vaccine vial of
    ``given`` (that box ticked) lists both goats on the follow-up for the
    other vaccine on day 5. On day 5 the follow-up recorded with that same
    vial again is refused (422) and changes nothing: the follow-up stays
    PENDING and the goats are credited with ``given`` alone. Recorded with
    the other vaccine's vial it saves, the goats are credited with both and
    the follow-up is DONE."""
    from .medicine_register_helpers import register_product
    from .quarantine_v2_helpers import drench_all

    missing = ET if given == TT else TT
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    vials = {
        name: int(
            (
                await register_product(
                    client, headers, label, kind="VACCINE", route="SC", programmes=[name]
                )
            )["id"]
        )
        for name, label in ((ET, "Raksha ET"), (TT, "Tetanus toxoid"))
    }
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    saved = await record(
        client,
        headers,
        batch_id,
        await step(batch_id, "quarantine_et_dose1"),
        goats,
        on=day4,
        schedule_components=[given],
        product_ids=[vials[given]],
    )
    assert saved.status_code == 201, saved.text
    [follow_up] = await goat_steps(batch_id, follow_up_key)
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(BOUGHT, 5), goats)
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    wrong = await record(
        client, headers, batch_id, follow_up, goats, on=day5, product_ids=[vials[given]]
    )
    assert wrong.status_code == 422, wrong.text
    assert (await _task(follow_up.id)).status == "PENDING"
    assert await _credited(farm_id, goats) == {goat: {given} for goat in goats}
    right = await record(
        client, headers, batch_id, follow_up, goats, on=day5, product_ids=[vials[missing]]
    )
    assert right.status_code == 201, right.text
    assert await _credited(farm_id, goats) == {goat: {ET, TT} for goat in goats}
    assert (await _task(follow_up.id)).status == "DONE"


async def test_r4_a_female_batch_of_unknown_age_with_a_thirsty_and_a_feverish_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three bought females with no own age recorded (R28: of unknown age, so
    each counts as a possible pregnancy by the 3-month line and of valid
    vaccine age). G2 does not drink on day 4 (drenched on day 5, R10); G1 has
    a fever on day 11 (OD-18 3.1: a 7-day re-check on batch lists).

    * Goat pox: no goat of the batch gets it in quarantine (possibly
      pregnant, R14 (2)); each is owed it after release (owed_doses).
    * G1: PPR and FMD dose 1 caught up on day 18, FMD booster on day 39.
    * G2: her live doses wait 7 days from her day-5 drench: PPR and FMD dose
      1 on day 18, FMD booster on day 39; her ET + TT dose 1 is not held by
      the drench (day 4).
    * G3: PPR and FMD on day 11, FMD booster on day 39.
    * Everyone: ET + TT on days 4 and 25; released on day 45."""
    from app.services.health_rounds import owed_doses

    walk = await _r4_walk(
        client,
        monkeypatch,
        bought=BOUGHT,
        sex="F",
        count=3,
        avg_age_months=10,
        last_day=60,
        not_drinking=frozenset({(4, 1)}),
        fever=frozenset({(11, 0)}),
    )
    g1, g2, g3 = walk.goats
    doses = await _r4_dose_days(walk.farm_id, walk.goats, BOUGHT)
    problems = walk.problems + _r4_spacing_problems(doses, walk.released)
    assert problems == []
    assert doses == {
        g1: {ET: [4, 25], TT: [4, 25], "PPR": [18], "FMD": [18, 39], "Deworming": [4]},
        g2: {ET: [4, 25], TT: [4, 25], "PPR": [18], "FMD": [18, 39], "Deworming": [5]},
        g3: {ET: [4, 25], TT: [4, 25], "PPR": [11], "FMD": [11, 39], "Deworming": [4]},
    }
    assert walk.released == QUARANTINE_RELEASE_DAY
    pox_day11 = [entry for entry in walk.reviews if entry[1] == "quarantine_goat_pox_vaccine"]
    assert pox_day11 and pox_day11[-1][2] == []
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, walk.farm_id, animal_ids=walk.goats, programmes=["Goat Pox"])
    assert sorted(animal for animal, _programme in owed) == walk.goats


async def test_r4_the_one_vaccine_refusal_holds_on_the_planners_et_catch_up_too(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repair 3 (H06-PARTIAL, R24 (1)) on a step the planner books: G1 has a
    fever on day 4, so her ET + TT dose 1 waits a week and the planner books
    'ET + TT dose 1 catch-up' for her on day 11. Recorded there with tetanus
    alone ticked but the combined ET + TT vial picked, it is refused (422,
    the product detail) before any write: no dose, the catch-up still
    PENDING, no ET follow-up. With the tetanus vial it saves, counts for
    tetanus alone, and lists her on the ET follow-up for day 12."""
    from app.services.health import SCHEDULE_COMPONENTS_PRODUCT_DETAIL

    from .medicine_register_helpers import register_product
    from .quarantine_v2_helpers import drench_all

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (sick, well) = await buy(client, headers, BOUGHT, count=2, sex="M")
    combined = await register_product(
        client, headers, "Raksha ET + TT", kind="VACCINE", route="SC", programmes=[ET, TT]
    )
    tetanus = await register_product(
        client, headers, "Tetanus toxoid", kind="VACCINE", route="SC", programmes=[TT]
    )
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day4)
    et_step = await step(batch_id, "quarantine_et_dose1")
    await mark(client, headers, et_step, [sick], ["FEVER"], temperature_c=40.6)
    body = await review(client, headers, batch_id, et_step, event_date=day4.isoformat())
    assert body["target_animal_ids"] == [well]
    saved = await record(
        client, headers, batch_id, et_step, [well], on=day4, product_ids=[int(combined["id"])]
    )
    assert saved.status_code == 201, saved.text
    await sweep(monkeypatch, farm_id, day4)
    [catch_up] = await goat_steps(batch_id, "quarantine_catch_up_et")
    assert (catch_up.due_date, listed_on(catch_up)) == (day_of(BOUGHT, 11), [sick])
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    refused = await record(
        client,
        headers,
        batch_id,
        catch_up,
        [sick],
        on=day11,
        schedule_components=[TT],
        product_ids=[int(combined["id"])],
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == SCHEDULE_COMPONENTS_PRODUCT_DETAIL
    assert (await _task(catch_up.id)).status == "PENDING"
    assert await goat_steps(batch_id, "quarantine_et_follow_up") == []
    assert (await _credited(farm_id, [sick]))[sick] == set()
    saved = await record(
        client,
        headers,
        batch_id,
        catch_up,
        [sick],
        on=day11,
        schedule_components=[TT],
        product_ids=[int(tetanus["id"])],
    )
    assert saved.status_code == 201, saved.text
    assert (await _credited(farm_id, [sick]))[sick] == {TT}
    [follow_up] = await goat_steps(batch_id, "quarantine_et_follow_up")
    assert (follow_up.due_date, listed_on(follow_up)) == (day_of(BOUGHT, 12), [sick])


async def test_r4_only_a_carded_seller_ppr_dose_keeps_a_possibly_pregnant_female_off_day_11(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R9 (3) with R14 (1), through the record route: four bought females of
    unknown age (possibly pregnant by the 3-month line). A seller's adult PPR
    dose entered 'Given before this animal was bought' with no certificate
    number and no 'card seen' tick is history only: on day 11 she is listed
    for PPR like a goat with no seller dose. One with the card seen, or
    with its certificate number, shows an adult PPR dose: she is left out
    (PPR_POSSIBLE_PREGNANCY) and owed after release. Goat pox lists none of
    them; FMD lists all four."""
    from .quarantine_v2_helpers import progress

    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=4, sex="F", avg_age_months=18)
    uncarded, seen, certified, none = goats
    before = BOUGHT - timedelta(days=200)
    for goat, extra in (
        (uncarded, {}),
        (seen, {"seller_card_seen": True}),
        (certified, {"certificate_number": "AHD-NZB-2026-0118"}),
    ):
        saved = await _one_goat(
            client,
            headers,
            goat,
            before,
            type="VACCINE",
            disease_target="PPR",
            schedule_template_name="PPR",
            product_name="Raksha PPR",
            given_before_purchase=True,
            **extra,
        )
        assert saved.status_code == 201, saved.text
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await review(
        client,
        headers,
        batch_id,
        await step(batch_id, "quarantine_ppr_vaccine"),
        event_date=day11.isoformat(),
    )
    assert sorted(ppr["target_animal_ids"]) == sorted([uncarded, none])
    assert {int(item["animal_id"]): item["reason"] for item in ppr["deferred"]} == {
        seen: "PPR_POSSIBLE_PREGNANCY",
        certified: "PPR_POSSIBLE_PREGNANCY",
    }
    pox = await review(
        client,
        headers,
        batch_id,
        await step(batch_id, "quarantine_goat_pox_vaccine"),
        event_date=day11.isoformat(),
    )
    assert pox["target_animal_ids"] == []
    fmd = await review(
        client,
        headers,
        batch_id,
        await step(batch_id, "quarantine_fmd_vaccine"),
        event_date=day11.isoformat(),
    )
    assert sorted(fmd["target_animal_ids"]) == sorted(goats)


async def test_r4_a_day_4_handling_done_two_days_late_moves_every_live_dose_a_week_from_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The crew could not handle the batch on day 4: the drench and ET + TT
    dose 1 are given and recorded on day 6, on the day-4 steps (overdue). The
    drench spacing then runs from day 6 (I5, H08-GAP): the day-11 PPR, goat
    pox and FMD steps leave every goat out to day 13 and close with no dose;
    the catch-ups give all three on day 18, and the FMD booster on day 39.
    The day-25 ET booster lists them (dose 1 is 19 days old). Released on
    day 45, with every course done and nothing within a week of the drench
    or of an ET dose."""
    walk = await _r4_walk(
        client,
        monkeypatch,
        bought=BOUGHT,
        sex="M",
        count=3,
        avg_age_months=10,
        last_day=60,
        held_until={"quarantine_deworm": 6, "quarantine_et_dose1": 6},
    )
    doses = await _r4_dose_days(walk.farm_id, walk.goats, BOUGHT)
    problems = walk.problems + _r4_spacing_problems(doses, walk.released)
    assert problems == []
    for goat in walk.goats:
        assert doses[goat] == {
            ET: [6, 25],
            TT: [6, 25],
            "PPR": [18],
            "Goat Pox": [18],
            "FMD": [18, 39],
            "Deworming": [6],
        }, goat
    day11 = {
        entry[1]: entry
        for entry in walk.reviews
        if entry[0] == 11
        and entry[1]
        in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine")
    }
    assert sorted(day11) == [
        "quarantine_fmd_vaccine",
        "quarantine_goat_pox_vaccine",
        "quarantine_ppr_vaccine",
    ]
    # FMD's first reason is its spacing from the same day-6 ET dose (the rule's
    # order); the drench spacing would give the same day.
    expected = {
        "quarantine_ppr_vaccine": "QUARANTINE_DRENCH_SPACING",
        "quarantine_goat_pox_vaccine": "QUARANTINE_DRENCH_SPACING",
        "quarantine_fmd_vaccine": "FMD_CLOSTRIDIAL_SPACING",
    }
    for key, entry in day11.items():
        assert entry[2] == []
        assert entry[3] == dict.fromkeys(walk.goats, expected[key]), entry
    assert walk.released == QUARANTINE_RELEASE_DAY


async def test_r4_day_11_ppr_stops_at_gestation_day_90_and_for_a_doe_with_an_adult_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R14 (1), register Q14 ('PPR to day 89 only for does without an adult
    dose'), at its edges on the day-11 list: a doe bought in kid at gestation
    day 89 on day 11 is listed for PPR; one at day 90 is left out
    (PPR_LATE_PREGNANCY, owed after kidding); one at day 89 whose seller card
    (seen) shows an adult PPR dose is left out (PPR_POSSIBLE_PREGNANCY); none
    of them is listed for goat pox, and all three are listed for FMD (a
    killed vaccine, outside their quiet period)."""
    from .herd_round_deferrals_helpers import service
    from .quarantine_v2_helpers import progress

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (at_89, at_90, carded) = await buy(
        client, headers, BOUGHT, count=3, sex="F", avg_age_months=20
    )
    day11 = day_of(BOUGHT, 11)
    for doe, gestation in ((at_89, 89), (at_90, 90), (carded, 89)):
        await service(farm_id, doe, day11 - timedelta(days=gestation))
    seller = await _one_goat(
        client,
        headers,
        carded,
        BOUGHT - timedelta(days=150),
        type="VACCINE",
        disease_target="PPR",
        schedule_template_name="PPR",
        given_before_purchase=True,
        seller_card_seen=True,
    )
    assert seller.status_code == 201, seller.text
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    pin(monkeypatch, day11)

    async def day_11(key: str) -> tuple[list[int], dict[int, str]]:
        body = await review(
            client, headers, batch_id, await step(batch_id, key), event_date=day11.isoformat()
        )
        return (
            sorted(int(item) for item in body["target_animal_ids"]),
            {int(item["animal_id"]): str(item["reason"]) for item in body["deferred"]},
        )

    assert await day_11("quarantine_ppr_vaccine") == (
        [at_89],
        {at_90: "PPR_LATE_PREGNANCY", carded: "PPR_POSSIBLE_PREGNANCY"},
    )
    pox_listed, pox_deferred = await day_11("quarantine_goat_pox_vaccine")
    assert pox_listed == []
    assert set(pox_deferred) == {at_89, at_90, carded}
    fmd_listed, fmd_deferred = await day_11("quarantine_fmd_vaccine")
    assert (fmd_listed, fmd_deferred) == (sorted([at_89, at_90, carded]), {})


async def test_r4_the_3_month_purchase_line_decides_a_doelings_goat_pox_catch_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R14 (2), R27 and OD-2 (design 4 (f)) at the 3-month line: two doelings
    with their own ages recorded, too young for every day-11 vaccine. A,
    exactly 3 months old on the purchase day, counts as a possible pregnancy
    (bought at 3 months or older): no goat pox catch-up is booked for her
    (owed after release). B, one day younger, is not: her goat pox is caught
    up on day 30 (the first handling day after 4 months less 7 days, day 26),
    with her PPR. A gets PPR on day 25, the day she reaches its age (no adult
    PPR dose on a card, so her possible pregnancy does not hold it). FMD: A
    on day 18 (4 months less 14 days is day 18), B on day 32 (day 25 is the
    ET day and day 30 within a week of the day-25 ET booster)."""
    from app.utils import add_months

    from .quarantine_v2_helpers import own_age, progress

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, (older, younger) = await buy(
        client, headers, BOUGHT, count=2, sex="F", avg_age_months=3
    )
    await own_age(older, add_months(BOUGHT, -3), BOUGHT)
    await own_age(younger, add_months(BOUGHT, -3) + timedelta(days=1), BOUGHT)
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=11)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 11))

    def booked(key: str) -> Awaitable[list[Task]]:
        return goat_steps(batch_id, key)

    assert [
        (_number(task.due_date), listed_on(task))
        for task in await booked("quarantine_catch_up_goat_pox")
    ] == [(30, [younger])]
    assert [
        (_number(task.due_date), listed_on(task))
        for task in await booked("quarantine_catch_up_ppr")
    ] == [(25, [older]), (30, [younger])]
    assert [
        (_number(task.due_date), listed_on(task))
        for task in await booked("quarantine_catch_up_fmd")
    ] == [(18, [older]), (32, [younger])]
