"""quarantine-v2 round B, repair 4: the drenches, the shed's skin treatment and
the late-pregnant doe, each through the API on pinned business days.

* R8 (2), R18 (2): the four drugs given on the failing count's own day are her
  re-drench, however the record was made; a goat's first four drugs that day
  are not.
* R4, R16 (2), IR20: a batch drenched with no pooled dung sample gets the
  safety fluke drench, the day-1 ask still open or a re-sample never taken;
  the ask that can no longer be met is closed; the owner's skip covers only
  the cause the skipped drench named.
* R57, R58: the shed's one skin treatment goes on under another batch when the
  batch it is linked to empties, stays for a kid left in the shed, closes with
  the shed's last goat, holds every batch's release and shows on every batch's
  page. The signs of mange book it, a positive scraping keeps it.
* R58 (3): a kid first treated with the repeat owes its second on its dam's
  batch, whose release waits for it.
* The register's days 4 and 11, P2 (8): a doe ticked visibly late pregnant is
  dosed as a late-pregnant doe until her records settle it, and the vet is
  asked to record her as bought in kid.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, Task

from .medicine_register_helpers import register_product
from .quarantine_v2_b_helpers import (
    arrival,
    bars_of,
    buy_on,
    complete,
    count,
    duties,
    goat_row,
    lab,
    page,
    record_event,
    result_id_of,
    results,
    sample_of,
    samples,
    task_by_id,
    treat,
    void_result,
)
from .quarantine_v2_helpers import (
    day_of,
    drench_all,
    drench_products,
    farm,
    goat_steps,
    listed_on,
    pin,
    record,
    review,
    step,
    steps,
    sweep,
)
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)
FOUR = ("fenbendazole", "levamisole", "ivermectin", "closantel")


def d(number: int) -> date:
    return day_of(BOUGHT, number)


def _pin_everywhere(monkeypatch: pytest.MonkeyPatch, day: date) -> date:
    """One business day for every app module that imported the farm clock (the
    kidding and breeding routes too), on top of round A's ``pin``."""
    import sys

    from app import utils

    def frozen(*_args: object, **_kwargs: object) -> date:
        return day

    frozen.herdly_frozen = True  # type: ignore[attr-defined]
    imported = utils.today
    for name, module in list(sys.modules.items()):
        if not name.startswith("app.") or module is None:
            continue
        clock = getattr(module, "today", None)
        if clock is imported or getattr(clock, "herdly_frozen", False):
            monkeypatch.setattr(module, "today", frozen)
    return pin(monkeypatch, day)


async def _of(batch_id: int, key: str, *, status: str | None = "PENDING") -> list[Task]:
    return [
        task
        for task in await steps(batch_id)
        if task.title_key == key and (status is None or task.status == status)
    ]


async def _skin_steps(farm_id: int, status: str | None = "PENDING") -> list[Task]:
    found = [
        *await duties(farm_id, "quarantine_skin_treatment", status=status),
        *await duties(farm_id, "quarantine_skin_repeat", status=status),
    ]
    return sorted(found, key=lambda task: task.id)


async def _dies(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> None:
    gone = await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"},
        headers=headers,
    )
    assert gone.status_code == 200, gone.text


async def _others_done(batch_id: int, *, keep: tuple[str, ...] = ()) -> None:
    """The crew worked every other prerequisite of the batch's release."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(
                Task.purchase_batch_id == batch_id,
                Task.status == "PENDING",
                Task.category != "BUCKET_MOVE",
                Task.title_key.not_in(keep or ("",)),
            )
            .values(status="DONE", completed_at=datetime(2027, 4, 10, 6, 0))
        )
        await db.commit()


async def _bought_in_kid(
    client: httpx.AsyncClient, headers: Headers, doe: int, *, days: int, on: date
) -> int:
    made = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": doe,
            "estimated_service_date": (on - timedelta(days=days)).isoformat(),
            "confirmed_on": on.isoformat(),
        },
        headers=headers,
    )
    assert made.status_code == 201, made.text
    return int(made.json()["id"])


async def _kids(
    client: httpx.AsyncClient, headers: Headers, dam: int, pregnancy: int, on: date
) -> list[int]:
    made = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy,
            "date": on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "F"}],
        },
        headers=headers,
    )
    assert made.status_code == 201, made.text
    async with get_sessionmaker()() as db:
        return [
            int(kid)
            for kid in (
                await db.execute(select(Animal.id).where(Animal.dam_id == dam).order_by(Animal.id))
            ).scalars()
        ]


# ---------------------------------------------------------------------------
# R8 (2), R18 (2): the four drugs on the failing count's own day
# ---------------------------------------------------------------------------
async def test_the_four_drugs_given_that_day_outside_the_step_are_her_re_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On day 28 the wormy goat's count is read on the farm, and the vet gives
    her the four drugs there and then, on a record of her own (not the batch's
    re-drench duty). That is her re-drench: the group's duty lists her pen-mate
    only, she is asked nothing again, and the count 14 days later is the one
    after it."""
    headers, farm_id = await farm(client)
    batch_id, (wormy, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=9
    )
    products = await drench_products(client, headers)
    four = [products[name] for name in FOUR]
    pin(monkeypatch, d(4))
    first = await record(
        client,
        headers,
        batch_id,
        await step(batch_id, "quarantine_deworm"),
        [wormy, mate],
        on=d(4),
        product_ids=four,
    )
    assert first.status_code == 201, first.text
    # The daily sweeps: the unanswered day-1 pool's safety drench is due day 18.
    await sweep(monkeypatch, farm_id, d(18))
    read_on = pin(monkeypatch, d(28))
    counts = await step(batch_id, "quarantine_dung_counts")
    await samples(
        client,
        headers,
        counts.id,
        [
            {"animal_id": wormy, "kind": "FEC", "results": [count(150)]},
            {"animal_id": mate, "kind": "FEC", "results": [count(0)]},
        ],
        on=read_on,
    )
    await record_event(
        client,
        headers,
        scope="animal",
        animal_id=wormy,
        type="DEWORMING",
        product_ids=four,
        route="ORAL",
        date=read_on.isoformat(),
    )
    redrench = await step(batch_id, "quarantine_redrench")
    listed = await review(client, headers, batch_id, redrench, event_date=read_on.isoformat())
    assert listed["target_animal_ids"] == [mate]
    assert [(row["animal_id"], row["reason"]) for row in listed["not_listed"]] == [
        (wormy, "FULL_COMBINATION")
    ]
    given = await record(client, headers, batch_id, redrench, [mate], on=read_on, product_ids=four)
    assert given.status_code == 201, given.text
    await sweep(monkeypatch, farm_id, d(29))
    assert await _of(batch_id, "quarantine_drench_catch_up") == []
    (after,) = await _of(batch_id, "quarantine_redrench_counts")
    assert (listed_on(after), after.due_date) == ([wormy, mate], d(42))


async def test_a_first_drench_on_the_failing_counts_day_keeps_her_on_the_re_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Goat B did not drink on day 4 and takes her first four drugs on day 18,
    the day goat A's count finds eggs. Hers is the protocol drench, no
    re-drench: seven days later the group's re-drench leaves her out
    (FIRST_DRENCH_RECENT; repair 5, W5: it used to list her, the same four drugs
    twice in a week) and her own count, 14 days after her drench, decides."""
    headers, _farm_id = await farm(client)
    batch_id, (a, b) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=9
    )
    products = await drench_products(client, headers)
    four = [products[name] for name in FOUR]
    pin(monkeypatch, d(4))
    drench = await step(batch_id, "quarantine_deworm")
    given = await record(
        client, headers, batch_id, drench, [a], on=d(4), drench_later_ids=[b], product_ids=four
    )
    assert given.status_code == 201, given.text
    counted = pin(monkeypatch, d(18))
    counts = await step(batch_id, "quarantine_dung_counts")
    await samples(
        client,
        headers,
        counts.id,
        [{"animal_id": a, "kind": "FEC", "results": [count(200)]}],
        on=counted,
    )
    (late,) = await goat_steps(batch_id, "quarantine_drench_catch_up")
    drunk = await record(client, headers, batch_id, late, [b], on=counted, product_ids=four)
    assert drunk.status_code == 201, drunk.text
    redrench = await step(batch_id, "quarantine_redrench")
    pin(monkeypatch, redrench.due_date)
    listed = await review(
        client, headers, batch_id, redrench, event_date=redrench.due_date.isoformat()
    )
    assert listed["target_animal_ids"] == [a]
    assert [(row["animal_id"], row["reason"]) for row in listed["not_listed"]] == [
        (b, "FIRST_DRENCH_RECENT")
    ]
    (own,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    assert (listed_on(own), own.due_date) == ([b], d(32))


# ---------------------------------------------------------------------------
# R4, R16 (2), IR20: the missed pooled baseline
# ---------------------------------------------------------------------------
async def test_an_unanswered_day_1_pool_counts_as_missed_from_the_fluke_drenchs_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody opens the day-1 dung duty; the batch is drenched on day 4. Up to
    day 17 a pool taken in time may still be entered; on day 18 the safety
    fluke drench is due. The day-1 pool, entered on day 19 with its fluke count
    of 0, withdraws it."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, sex="M")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    await sweep(monkeypatch, farm_id, d(17))
    assert await _of(batch_id, "quarantine_fluke_drench", status=None) == []
    await sweep(monkeypatch, farm_id, d(18))
    (safety,) = await _of(batch_id, "quarantine_fluke_drench")
    assert safety.due_date == d(18)
    assert (safety.title_args or {}).get("baseline_missed") is True
    # The day-1 duty itself is never closed for the crew.
    dung = await step(batch_id, "quarantine_dung_sample")
    pin(monkeypatch, d(19))
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    await results(
        client,
        headers,
        sample_of(taken, None, "FEC_POOLED")["id"],
        [count(100, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0)],
    )
    await sweep(monkeypatch, farm_id, d(20))
    assert [
        (task.id, task.status, task.skipped_by_id)
        for task in await _of(batch_id, "quarantine_fluke_drench", status=None)
    ] == [(safety.id, "SKIPPED", None)]


async def test_a_re_sample_that_can_no_longer_be_met_is_closed_and_never_holds_the_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pool is marked 'no sample today' on day 1 and not taken again before
    the day-4 drench. The safety fluke drench is booked at once, due day 18.
    The re-sample stays open until then (a pool taken on day 2 or 3 may still
    be entered), then the system closes it with the reason: it never holds the
    day-45 release."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, sex="M")
    dung = await step(batch_id, "quarantine_dung_sample")
    await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "no_sample_reason": "No dung in the pen"}],
        on=BOUGHT,
    )
    (again,) = await goat_steps(batch_id, "quarantine_resample")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    await sweep(monkeypatch, farm_id, d(5))
    (safety,) = await _of(batch_id, "quarantine_fluke_drench")
    assert (safety.due_date, (safety.title_args or {}).get("baseline_missed")) == (d(18), True)
    assert (await task_by_id(again.id)).status == "PENDING"
    refused = await client.post(
        "/api/health/test-results/samples",
        json={
            "task_id": again.id,
            "sampled_on": d(5).isoformat(),
            "rows": [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        },
        headers=headers,
    )
    assert (refused.status_code, refused.json()["reason"]) == (422, "SAMPLE_TOO_LATE")
    await sweep(monkeypatch, farm_id, d(17))
    assert (await task_by_id(again.id)).status == "PENDING"
    await sweep(monkeypatch, farm_id, d(18))
    closed = await task_by_id(again.id)
    assert (closed.status, closed.skipped_by_id) == ("SKIPPED", None)
    assert "drenched before this pooled sample" in str(closed.skip_reason)
    assert [task.id for task in await _of(batch_id, "quarantine_fluke_drench")] == [safety.id]


async def test_the_owners_skip_covers_only_the_cause_the_skipped_drench_named(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner skips the safety drench on day 18: later sweeps honour it.
    The lab's fluke eggs, on a slip dated day 5, are a new cause: the drench is
    booked again, naming that result. The owner skips that one too, and no
    sweep brings it back."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, sex="M")
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    pool = int(sample_of(taken, None, "FEC_POOLED")["id"])
    pin(monkeypatch, d(3))
    partial = await results(client, headers, pool, [count(300, sedimentation_done=False)])
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))

    async def skip(task: Task, on: date) -> None:
        pin(monkeypatch, on)
        done = await client.post(
            f"/api/tasks/{task.id}/skip", json={"reason": "No fluke here"}, headers=headers
        )
        assert done.status_code == 200, done.text

    (safety,) = await _of(batch_id, "quarantine_fluke_drench")
    await skip(safety, d(18))
    await sweep(monkeypatch, farm_id, d(19))
    assert await _of(batch_id, "quarantine_fluke_drench") == []
    pin(monkeypatch, d(20))
    await void_result(client, headers, result_id_of(partial), "The full slip came")
    found = await results(
        client,
        headers,
        pool,
        [
            count(
                300,
                sedimentation_done=True,
                fasciola_epg=200,
                amphistome_epg=0,
                resulted_on=d(5).isoformat(),
            )
        ],
    )
    (real,) = await _of(batch_id, "quarantine_fluke_drench")
    assert (real.title_args or {}).get("sources") == [f"result:{result_id_of(found)}"]
    assert not (real.title_args or {}).get("baseline_missed")
    await skip(real, d(21))
    await sweep(monkeypatch, farm_id, d(22))
    assert await _of(batch_id, "quarantine_fluke_drench") == []


# ---------------------------------------------------------------------------
# R57, R58: the shed's one skin treatment belongs to the shed
# ---------------------------------------------------------------------------
async def _buck_and_does(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    *,
    does_findings: list[str] | None = None,
) -> tuple[int, int, int, list[int]]:
    """A buck bought alone, found with ticks, and two does the same day.
    (his batch, the buck, their batch, the does)."""
    his, (buck,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=14
    )
    theirs, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    await arrival(client, headers, his, [goat_row(buck, findings=["TICKS"])], on=BOUGHT)
    await arrival(
        client,
        headers,
        theirs,
        [goat_row(does[0], findings=does_findings or []), goat_row(does[1])],
        on=BOUGHT,
    )
    return his, buck, theirs, does


async def test_the_sheds_treatment_goes_on_under_another_batch_when_its_own_empties(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The buck's check booked the shed's treatment; the does have no ticks of
    their own, but share the shed (R58: every goat in the ward). The buck dies
    on day 2: the treatment goes on under the does' batch, with its due day and
    causes, and the old row says where it went. Treated on day 3, the shed's
    repeat (day 17) is the does' too, and their release waits for it."""
    headers, farm_id = await farm(client)
    his, buck, theirs, does = await _buck_and_does(client, headers, monkeypatch)
    (first,) = await _skin_steps(farm_id)
    assert first.purchase_batch_id == his
    pin(monkeypatch, d(2))
    await _dies(client, headers, buck)
    old = await task_by_id(first.id)
    assert (old.status, old.skipped_by_id) == ("SKIPPED", None)
    assert f"batch #{theirs}" in str(old.skip_reason)
    (moved,) = await _skin_steps(farm_id)
    assert (moved.purchase_batch_id, moved.due_date) == (theirs, first.due_date)
    assert (moved.title_args or {})["batch_id"] == theirs
    assert (moved.title_args or {}).get("sources") == (first.title_args or {}).get("sources")
    treated = pin(monkeypatch, d(3))
    for doe in does:
        await treat(farm_id, doe, ["deltamethrin"], treated)
    done = await complete(client, headers, moved.id)
    assert done.status_code == 200, done.text
    (repeat,) = await _skin_steps(farm_id)
    assert (repeat.purchase_batch_id, repeat.due_date) == (theirs, d(17))


async def test_the_sheds_repeat_moves_too_and_closes_with_the_sheds_last_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shed is treated on day 2; the buck dies on day 5: the PENDING repeat
    goes on under the does' batch. When the does leave the herd as well, nobody
    is left in the shed and it closes with their other duties."""
    headers, farm_id = await farm(client)
    _his, buck, theirs, does = await _buck_and_does(client, headers, monkeypatch)
    treated = pin(monkeypatch, d(2))
    for goat in (buck, *does):
        await treat(farm_id, goat, ["deltamethrin"], treated)
    (first,) = await _skin_steps(farm_id)
    assert (await complete(client, headers, first.id)).status_code == 200
    (repeat,) = await _skin_steps(farm_id)
    pin(monkeypatch, d(5))
    await _dies(client, headers, buck)
    (moved,) = await _skin_steps(farm_id)
    assert moved.id != repeat.id
    assert (moved.title_key, moved.purchase_batch_id, moved.due_date) == (
        "quarantine_skin_repeat",
        theirs,
        d(16),
    )
    for doe in does:
        await _dies(client, headers, doe)
    assert await _skin_steps(farm_id) == []
    last = await task_by_id(moved.id)
    assert (last.status, last.skipped_by_id) == ("SKIPPED", None)


async def test_the_sheds_treatment_holds_and_shows_on_a_batch_with_no_ticks_of_its_own(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58 (3): every goat in the ward from the first treatment day needs both
    treatments before release. The does' check found nothing; the treatment is
    linked to the buck's batch. It is on the does' batch page, and their
    release is refused while it is open, naming the batch whose duty it is."""
    headers, farm_id = await farm(client)
    his, _buck, theirs, does = await _buck_and_does(client, headers, monkeypatch)
    (shed,) = await _skin_steps(farm_id)
    assert shed.purchase_batch_id == his
    shown = await client.get(f"/api/quarantine/batches/{theirs}", headers=headers)
    assert shown.status_code == 200, shown.text
    assert [row["id"] for row in shown.json()["steps"] if row["id"] == shed.id] == [shed.id]
    pin(monkeypatch, d(45))
    await _others_done(theirs)
    release = await step(theirs, "quarantine_release")
    refused = await complete(client, headers, release.id)
    assert refused.status_code == 409, refused.text
    assert f"batch #{his}" in refused.json()["detail"]
    async with get_sessionmaker()() as db:
        assert {(await db.get_one(Animal, doe)).current_bucket for doe in does} == {"QUARANTINE"}


async def test_the_sheds_treatment_stays_for_a_kid_left_behind(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The doe kids in the shed on day 3 and dies on day 6: the kid is still
    there, so the shed's treatment stays open for it (R58 lists every goat in
    the shed)."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (dam,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24
    )
    pregnancy = await _bought_in_kid(client, headers, dam, days=145, on=BOUGHT)
    await arrival(client, headers, batch_id, [goat_row(dam, findings=["LICE"])], on=BOUGHT)
    (shed,) = await _skin_steps(farm_id)
    kidded = _pin_everywhere(monkeypatch, d(3))
    await _kids(client, headers, dam, pregnancy, kidded)
    _pin_everywhere(monkeypatch, d(6))
    await _dies(client, headers, dam)
    (still,) = await _skin_steps(farm_id)
    assert (still.id, still.purchase_batch_id) == (shed.id, batch_id)


async def test_the_signs_of_mange_book_one_shed_treatment_with_her_scraping(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58 ('ticks, lice or mange signs') on the arrival day itself: an itchy,
    crusted goat books the shed's treatment and her own scraping. Ticks on her
    pen-mate join the same step. Her scraping, positive on day 3, joins it as
    well; when the arrival check is then voided the treatment stays, on the
    scraping alone, from the day it was taken."""
    headers, farm_id = await farm(client)
    batch_id, (itchy, mate) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    out = await arrival(
        client,
        headers,
        batch_id,
        [goat_row(itchy, findings=["ITCHY_CRUSTED"]), goat_row(mate, findings=["TICKS"])],
        on=BOUGHT,
    )
    (shed,) = await _skin_steps(farm_id)
    assert (shed.title_key, shed.due_date) == ("quarantine_skin_treatment", BOUGHT)
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    assert listed_on(scraping) == [itchy]
    scraped = pin(monkeypatch, d(2))
    taken = await samples(
        client,
        headers,
        scraping.id,
        [{"animal_id": itchy, "kind": "SKIN_SCRAPING"}],
        on=scraped,
    )
    pin(monkeypatch, d(3))
    positive = await results(
        client,
        headers,
        sample_of(taken, itchy, "SKIN_SCRAPING")["id"],
        [lab("SKIN_SCRAPING", "POSITIVE")],
    )
    joined = await task_by_id(shed.id)
    check = f"inspection:{out['inspection']['id']}"
    result = f"result:{result_id_of(positive)}"
    assert (joined.title_args or {})["sources"] == [check, result]
    voided = await client.post(
        f"/api/quarantine/arrival-inspections/{out['inspection']['id']}/void",
        json={"reason": "Read for the wrong pen"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    (kept,) = await _skin_steps(farm_id)
    assert kept.id == shed.id
    assert (kept.title_args or {})["sources"] == [result]
    assert (kept.title_args or {})["treat_from"] == scraped.isoformat()


@pytest.mark.parametrize("skipped", [False, True], ids=["treated", "skipped"])
async def test_a_confirmed_mange_starts_no_second_course_but_undoes_an_earlier_skip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, skipped: bool
) -> None:
    """The shed was treated on day 2 for her signs: her scraping, positive on
    day 5, restarts nothing (the repeat, still open, takes it as a cause). Or
    the owner skipped the treatment before the mange was confirmed: the
    positive scraping books it, for the whole shed."""
    headers, farm_id = await farm(client)
    batch_id, (itchy, mate) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(itchy, findings=["ITCHY_CRUSTED"]), goat_row(mate)],
        on=BOUGHT,
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    taken = await samples(
        client,
        headers,
        scraping.id,
        [{"animal_id": itchy, "kind": "SKIN_SCRAPING"}],
        on=BOUGHT,
    )
    (shed,) = await _skin_steps(farm_id)
    treated = pin(monkeypatch, d(2))
    if skipped:
        closed = await client.post(
            f"/api/tasks/{shed.id}/skip", json={"reason": "Only dry skin"}, headers=headers
        )
    else:
        for goat in (itchy, mate):
            await treat(farm_id, goat, ["deltamethrin"], treated)
        closed = await complete(client, headers, shed.id)
    assert closed.status_code == 200, closed.text
    pin(monkeypatch, d(5))
    positive = await results(
        client,
        headers,
        sample_of(taken, itchy, "SKIN_SCRAPING")["id"],
        [lab("SKIN_SCRAPING", "POSITIVE")],
    )
    (now,) = await _skin_steps(farm_id)
    assert (now.title_key, now.due_date) == (
        ("quarantine_skin_treatment", BOUGHT) if skipped else ("quarantine_skin_repeat", d(16))
    )
    assert f"result:{result_id_of(positive)}" in (now.title_args or {})["sources"]


# ---------------------------------------------------------------------------
# R58 (3): the kid's second treatment is its dam's batch's
# ---------------------------------------------------------------------------
async def test_a_ward_born_kids_second_treatment_survives_the_sweep_and_holds_its_dams_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kid, born on day 8, is first treated with the shed's repeat on day
    16. Its second treatment (day 30) is a step of its dam's batch naming the
    kid: a sweep keeps it (the kid is no goat of the batch, but it is in the
    shed), the dam's day-45 release is refused while it is open, and the kid's
    treatment record closes it."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (dam, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancy = await _bought_in_kid(client, headers, dam, days=140, on=BOUGHT)
    await arrival(
        client, headers, batch_id, [goat_row(dam, findings=["LICE"]), goat_row(mate)], on=BOUGHT
    )
    treated = _pin_everywhere(monkeypatch, d(2))
    for goat in (dam, mate):
        await treat(farm_id, goat, ["deltamethrin"], treated)
    (first,) = await _skin_steps(farm_id)
    assert (await complete(client, headers, first.id)).status_code == 200
    kidded = _pin_everywhere(monkeypatch, d(8))
    (kid,) = await _kids(client, headers, dam, pregnancy, kidded)
    (repeat,) = await _skin_steps(farm_id)
    round_two = _pin_everywhere(monkeypatch, repeat.due_date)
    for goat in (dam, mate, kid):
        await treat(farm_id, goat, ["deltamethrin"], round_two)
    assert (await complete(client, headers, repeat.id)).status_code == 200
    (owed,) = await goat_steps(batch_id, "quarantine_skin_repeat_late")
    assert (listed_on(owed), owed.due_date) == ([kid], round_two + timedelta(days=14))
    await sweep(monkeypatch, farm_id, d(20))
    assert (await task_by_id(owed.id)).status == "PENDING"
    _pin_everywhere(monkeypatch, d(45))
    await _others_done(batch_id, keep=("quarantine_skin_repeat_late",))
    release = await step(batch_id, "quarantine_release")
    refused = await complete(client, headers, release.id)
    assert refused.status_code == 409, refused.text
    await treat(farm_id, kid, ["deltamethrin"], d(45))
    done = await complete(client, headers, owed.id)
    assert done.status_code == 200, done.text


# ---------------------------------------------------------------------------
# The register's days 4 and 11, P2 (8): seen late in pregnancy at arrival
# ---------------------------------------------------------------------------
async def _late_and_plain(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int, int]:
    """Two does; the vet ticks the first visibly late pregnant on day 1.
    (batch, late, plain, the check's id)."""
    batch_id, (late, plain) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=30
    )
    out = await arrival(
        client,
        headers,
        batch_id,
        [goat_row(late, visibly_late_pregnant=True), goat_row(plain)],
        on=BOUGHT,
    )
    return batch_id, late, plain, int(out["inspection"]["id"])


async def _asks_of(farm_id: int, animal_id: int, *, status: str | None = "PENDING") -> list[Task]:
    return [
        task
        for task in await duties(farm_id, "quarantine_scan_review", status=status)
        if task.animal_id == animal_id
    ]


async def _deferred_for_ppr(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, on: date
) -> dict[int, dict[str, object]]:
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    shown = await review(client, headers, batch_id, ppr, event_date=on.isoformat())
    return {
        int(row["animal_id"]): {"reason": row["reason"], **(row["detail"] or {})}
        for row in shown["deferred"]
    }


async def test_the_vet_is_asked_to_record_her_as_bought_in_kid_and_her_record_takes_over(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tick books the vet's duty for her alone. Until it is done PPR leaves
    her out for the look, with the day she was seen. Recorded as bought in kid
    at 110 days, the duty is done by whoever recorded her and the list names
    her own gestation day."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, late, plain, _check = await _late_and_plain(client, headers, monkeypatch)
    (ask,) = await _asks_of(farm_id, late)
    assert (ask.title_args or {})["problem"] == "ARRIVAL_LATE_PREGNANT"
    assert ask.due_date == BOUGHT and await _asks_of(farm_id, plain) == []
    _pin_everywhere(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    day11 = _pin_everywhere(monkeypatch, d(11))
    assert await _deferred_for_ppr(client, headers, batch_id, day11) == {
        late: {"reason": "PPR_LATE_PREGNANCY", "variant": "arrival_look", "on": BOUGHT.isoformat()}
    }
    await _bought_in_kid(client, headers, late, days=120, on=day11)
    done = await task_by_id(ask.id)
    assert done.status == "DONE" and done.completed_by_id is not None
    deferred = await _deferred_for_ppr(client, headers, batch_id, day11)
    assert deferred == {late: {"reason": "PPR_LATE_PREGNANCY", "gestation_day": 120}}


async def test_a_voided_check_takes_the_look_and_its_ask_away(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wrong doe was ticked: the check is voided on day 1 and entered again
    without the tick. The vet's ask is withdrawn and PPR lists both does."""
    headers, farm_id = await farm(client)
    batch_id, late, plain, check = await _late_and_plain(client, headers, monkeypatch)
    (ask,) = await _asks_of(farm_id, late)
    voided = await client.post(
        f"/api/quarantine/arrival-inspections/{check}/void",
        json={"reason": "The wrong doe was ticked"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    assert (await task_by_id(ask.id)).status == "SKIPPED"
    await arrival(client, headers, batch_id, [goat_row(late), goat_row(plain)], on=BOUGHT)
    assert await _asks_of(farm_id, late) == []
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    day11 = pin(monkeypatch, d(11))
    assert await _deferred_for_ppr(client, headers, batch_id, day11) == {}


async def test_an_empty_scan_settles_the_look(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scanned empty on day 30: the look was wrong, or she lost it. The ask to
    record a pregnancy is closed by the system, the vet gets the duty that asks
    which it was, and from that day levamisole is no longer marked for her."""
    headers, farm_id = await farm(client)
    batch_id, late, plain, _check = await _late_and_plain(client, headers, monkeypatch)
    levamisole = await register_product(
        client, headers, "Levamisole 3%", ingredients=[("levamisole", 30)]
    )

    async def marked(on: date) -> list[int]:
        pin(monkeypatch, on)
        shown = await client.post(
            "/api/health/events/medicine-check",
            json={
                "type": "DEWORMING",
                "animal_ids": [late, plain],
                "product_ids": [int(levamisole["id"])],
                "route": "ORAL",
                "date": on.isoformat(),
            },
            headers=headers,
        )
        assert shown.status_code == 200, shown.text
        return [
            row["animal_id"]
            for row in shown.json()["cautions"]
            if row["kind"] == "LEVAMISOLE_LATE_PREGNANCY"
        ]

    assert await marked(d(4)) == [late]
    (ask,) = await _asks_of(farm_id, late)
    pin(monkeypatch, d(30))
    visit = await step(batch_id, "quarantine_vet_visit")
    await samples(
        client,
        headers,
        visit.id,
        [
            {
                "animal_id": late,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        ],
        on=d(30),
        sexes_apart=True,
    )
    closed = await task_by_id(ask.id)
    assert (closed.status, closed.skipped_by_id) == ("SKIPPED", None)
    (which,) = await _asks_of(farm_id, late)
    assert (which.title_args or {})["problem"] == "OPEN_BUT_ARRIVAL_LATE_PREGNANT"
    assert await marked(d(31)) == []


async def test_a_doe_already_recorded_in_kid_gets_no_second_ask(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Her pregnancy was recorded at the purchase: the tick asks nothing more
    of the vet."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (doe,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=30
    )
    await _bought_in_kid(client, headers, doe, days=115, on=BOUGHT)
    await arrival(client, headers, batch_id, [goat_row(doe, visibly_late_pregnant=True)], on=BOUGHT)
    assert await _asks_of(farm_id, doe, status=None) == []


async def test_the_look_reaches_the_tick_treatment_and_the_tick_fever_drugs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q14 for the skin and the tick fever too: on the shed's pour-on she is
    never one of the goats counted (spot treatment only), and buparvaquone is
    marked for her, with no gestation day to name."""
    headers, _farm_id = await farm(client)
    _batch, late, plain, _check = await _late_and_plain(client, headers, monkeypatch)
    pin(monkeypatch, d(2))
    pour_on = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "TREATMENT",
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "animal_ids": [late, plain],
            "product_name": "Cypermethrin 1% pour-on",
            "route": "TOPICAL",
        },
        headers=headers,
    )
    assert pour_on.status_code == 200, pour_on.text
    ask = pour_on.json()["tick_check"]
    assert ask["ineligible"] == [{"animal_id": late, "why": "LATE_PREGNANT"}]
    assert ask["eligible_animal_ids"] == [plain]
    fever = await register_product(
        client, headers, "Buparvaquone 5%", ingredients=[("buparvaquone", 50)]
    )
    shown = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "TREATMENT",
            "animal_ids": [late, plain],
            "product_ids": [int(fever["id"])],
            "route": "IM",
        },
        headers=headers,
    )
    assert shown.status_code == 200, shown.text
    assert [
        (row["animal_id"], row["params"])
        for row in shown.json()["cautions"]
        if row["kind"] == "TICK_FEVER_PREGNANCY"
    ] == [(late, {"substance": "buparvaquone"})]


async def test_the_open_asks_page_and_the_bars_are_untouched_by_the_look(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The look only doses and asks: it places no bar, and the day-1 samples
    are asked of both does as before."""
    headers, _farm_id = await farm(client)
    batch_id, late, plain, _check = await _late_and_plain(client, headers, monkeypatch)
    assert await bars_of(late) == []
    dung = await step(batch_id, "quarantine_dung_sample")
    asked = await page(client, headers, dung.id)
    assert {row["animal_id"] for row in asked["open_asks"] if row["kind"] == "JOHNES_FAECES"} == {
        late,
        plain,
    }


# ---------------------------------------------------------------------------
# R9, Q14: the re-drench catch-up's own words
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("amphistomes", [0, 40], ids=["plain", "oxyclozanide"])
async def test_a_goat_who_did_not_drink_the_re_drench_gets_the_levamisole_rule_with_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, amphistomes: int
) -> None:
    """The doe does not drink on the group's re-drench day: her own catch-up,
    due the next day, says 'no levamisole for a doe whose udder is filling' as
    every other four-drug duty does (no pregnancy of hers is on record, so the
    duty's words are all the crew has), and with amphistome eggs in the day-1
    pool it still names the oxyclozanide swap whole."""
    headers, _farm_id = await farm(client)
    batch_id, (wormy, doe) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [wormy, doe]},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in (wormy, doe)),
        ],
        on=BOUGHT,
    )
    pin(monkeypatch, d(3))
    await results(
        client,
        headers,
        sample_of(taken, None, "FEC_POOLED")["id"],
        [count(300, sedimentation_done=True, fasciola_epg=0, amphistome_epg=amphistomes)],
    )
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    pin(monkeypatch, d(18))
    counts = await step(batch_id, "quarantine_dung_counts")
    await samples(
        client,
        headers,
        counts.id,
        [
            {"animal_id": wormy, "kind": "FEC", "results": [count(150)]},
            {"animal_id": doe, "kind": "FEC", "results": [count(0)]},
        ],
        on=d(18),
    )
    redrench = await step(batch_id, "quarantine_redrench")
    assert bool((redrench.title_args or {}).get("oxyclozanide")) is bool(amphistomes)
    given_on = pin(monkeypatch, redrench.due_date)
    given = await record(
        client, headers, batch_id, redrench, [wormy], on=given_on, drench_later_ids=[doe]
    )
    assert given.status_code == 201, given.text
    (own,) = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert (listed_on(own), own.due_date) == ([doe], given_on + timedelta(days=1))
    assert (own.title_args or {}).get("redrench") is True
    assert "no levamisole for a doe whose udder is filling" in own.title
    swap = "oxyclozanide 15 mg/kg in place of closantel, not both"
    assert (swap in own.title) is bool(amphistomes)
    assert len(own.title) <= 200
