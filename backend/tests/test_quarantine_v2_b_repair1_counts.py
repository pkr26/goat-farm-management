"""quarantine-v2 round B, repair 1: the worm-count story and the drench
chains (D4, D5, D6; IR5-IR8, IR17, IR20) through the API on pinned days."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import Task

from .medicine_register_helpers import register_product
from .quarantine_v2_b_helpers import (
    SAMPLES,
    bars_of,
    buy_on,
    count,
    force_created_at,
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
    pin,
    record,
    record_reviewed,
    review,
    step,
    steps,
    sweep,
)
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)


def d(number: int) -> date:
    return day_of(BOUGHT, number)


async def _counted(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    epg: dict[int, int | None],
    *,
    on: int = 18,
) -> dict[str, Any]:
    """The day-18 counts form: each goat's count (None: 'no sample today')."""
    pin(monkeypatch, d(on))
    counts = await step(batch_id, "quarantine_dung_counts")
    rows: list[dict[str, object]] = []
    for goat, value in epg.items():
        if value is None:
            rows.append({"animal_id": goat, "kind": "FEC", "no_sample_reason": "No dung today"})
        else:
            rows.append({"animal_id": goat, "kind": "FEC", "results": [count(value)]})
    return await samples(client, headers, counts.id, rows, on=d(on))


def _result_of(taken: dict[str, Any], goat: int) -> int:
    return int(sample_of(taken, goat, "FEC")["results"][0]["id"])


async def _redrench_for(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch, batch_id: int
) -> Task:
    redrench = await step(batch_id, "quarantine_redrench")
    pin(monkeypatch, redrench.due_date)
    recorded = await record_reviewed(client, headers, batch_id, redrench, on=redrench.due_date)
    assert recorded.status_code == 201, recorded.text
    return redrench


# ---------------------------------------------------------------------------
# RB-05: the re-drench keeps every live cause (IR1, IR7)
# ---------------------------------------------------------------------------
async def test_rb05_voiding_one_of_two_positive_counts_keeps_the_redrench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3)
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    taken = await _counted(
        client, headers, monkeypatch, batch_id, {does[0]: 100, does[1]: 200, does[2]: 0}
    )
    (redrench,) = await goat_steps(batch_id, "quarantine_redrench")
    assert sorted(redrench.title_args["sources"]) == sorted(
        [f"result:{_result_of(taken, does[0])}", f"result:{_result_of(taken, does[1])}"]
    )
    await void_result(client, headers, _result_of(taken, does[0]))
    again = await task_by_id(redrench.id)
    assert again.status == "PENDING"
    assert again.title_args["sources"] == [f"result:{_result_of(taken, does[1])}"]
    assert again.title_args["trigger_on"] == d(19).isoformat()
    await void_result(client, headers, _result_of(taken, does[1]))
    gone = await task_by_id(redrench.id)
    assert gone.status == "SKIPPED"
    assert gone.skip_reason == "The record or result that asked for it was corrected"


# ---------------------------------------------------------------------------
# RB-08, RB-09, RB-88: meat only is judged on her own re-drench (IR6)
# ---------------------------------------------------------------------------
async def test_rb08_a_late_drenched_goats_first_count_is_no_after_redrench_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-08 (the reviewer's probe): doe2 drenched on day 12; the group
    re-drench is marked done without dosing her; her day-26 first count is
    positive: no EGGS_AFTER_REDRENCH, and her own re-drench catch-up
    (redrench, trigger day 27) lists her. (Set-up, repair 5, W9: she is given
    all four drugs; only a goat that had them is ever re-drenched.)"""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3)
    pin(monkeypatch, d(4))
    drench = await step(batch_id, "quarantine_deworm")
    reviewed = await review(client, headers, batch_id, drench, event_date=d(4).isoformat())
    targets = [goat for goat in reviewed["target_animal_ids"] if goat != does[2]]
    response = await record(
        client, headers, batch_id, drench, targets, on=d(4), drench_later_ids=[does[2]]
    )
    assert response.status_code == 201, response.text
    await treat(
        farm_id,
        does[2],
        ["fenbendazole", "levamisole", "ivermectin", "closantel"],
        d(12),
        product="The four drugs",
        event_type="DEWORMING",
    )
    await _counted(client, headers, monkeypatch, batch_id, {does[0]: 150, does[1]: 0})
    (redrench,) = await goat_steps(batch_id, "quarantine_redrench")
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == redrench.id)
            .values(status="DONE", completed_at=datetime(2027, 3, 25, 6, 0))
        )
        await db.commit()
    (late,) = [
        task
        for task in await goat_steps(batch_id, "quarantine_count_catch_up")
        if does[2] in task.title_args["animal_ids"]
    ]
    assert late.due_date == d(26)
    pin(monkeypatch, d(26))
    own = await samples(client, headers, late.id, [{"animal_id": does[2], "kind": "FEC"}], on=d(26))
    await results(client, headers, own["samples"][0]["id"], [count(100)])
    assert [bar.reason for bar in await bars_of(does[2]) if bar.voided_at is None] == []
    catch = [
        task
        for task in await goat_steps(batch_id, "quarantine_drench_catch_up")
        if does[2] in task.title_args["animal_ids"] and task.title_args.get("redrench")
    ]
    assert len(catch) == 1 and catch[0].title_args["trigger_on"] == d(27).isoformat()


async def test_rb09_a_count_the_day_after_her_redrench_is_refused_and_moved(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-09: B gave no sample on day 18; the re-drench doses A and B on day
    25: B's day-19 catch-up is skipped ('her count moved'), both are on the
    re-drench counts on day 39, and B's positive count there makes her meat
    only. RB-88: a count 14 or more days after her re-drench decides it."""
    headers, _farm_id = await farm(client)
    batch_id, (a, b) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    await _counted(client, headers, monkeypatch, batch_id, {a: 200, b: None})
    (catch_up,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    assert catch_up.title_args["animal_ids"] == [b]
    assert catch_up.title_args["source"] == "counts"
    redrench = await _redrench_for(client, headers, monkeypatch, batch_id)
    skipped = await task_by_id(catch_up.id)
    assert skipped.status == "SKIPPED"
    assert skipped.skip_reason == f"Her count moved to {d(39).isoformat()}: a later drench"
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    assert sorted(after.title_args["animal_ids"]) == sorted([a, b])
    assert after.due_date == redrench.due_date + timedelta(days=14) == d(39)
    pin(monkeypatch, d(39))
    taken = await samples(
        client,
        headers,
        after.id,
        [
            {"animal_id": a, "kind": "FEC", "results": [count(0)]},
            {"animal_id": b, "kind": "FEC", "results": [count(50)]},
        ],
        on=d(39),
    )
    assert taken["task_status"] == "DONE"
    assert [bar.reason for bar in await bars_of(b) if bar.voided_at is None] == [
        "EGGS_AFTER_REDRENCH"
    ]
    assert [bar.reason for bar in await bars_of(a) if bar.voided_at is None] == []


# ---------------------------------------------------------------------------
# RB-10, RB-11 (counts), RB-13, RB-75: floors on each sample's own date (IR5)
# ---------------------------------------------------------------------------
async def test_rb10_rb13_rb75_post_drench_floors(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-10: a 'no sample today' row on day 12 is refused SAMPLE_NOT_DUE
    {tag, from: day 18}; the duty stays PENDING. RB-13: the fluke drench
    recorded on day 18 before the samples moves no floor. RB-75: a drench
    catch-up recorded on day 18 never refuses that day's count, and her next
    count is owed at day 32."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    counts = await step(batch_id, "quarantine_dung_counts")
    pin(monkeypatch, d(12))
    early = await client.post(
        SAMPLES,
        json={
            "task_id": counts.id,
            "sampled_on": d(12).isoformat(),
            "rows": [{"animal_id": goats[0], "kind": "FEC", "no_sample_reason": "None yet"}],
        },
        headers=headers,
    )
    assert early.status_code == 422, early.text
    assert early.json()["reason"] == "SAMPLE_NOT_DUE"
    assert early.json()["params"] == {
        "tag": early.json()["params"]["tag"],
        "from": d(18).isoformat(),
    }
    assert (await task_by_id(counts.id)).status == "PENDING"
    await treat(
        farm_id,
        goats[0],
        ["triclabendazole"],
        d(18),
        product="Triclabendazole",
        event_type="DEWORMING",
    )
    await treat(
        farm_id, goats[1], ["fenbendazole"], d(18), product="Fenbendazole", event_type="DEWORMING"
    )
    taken = await _counted(client, headers, monkeypatch, batch_id, {goats[0]: 0, goats[1]: 0})
    assert taken["task_status"] == "DONE"
    (owed,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    assert owed.title_args["animal_ids"] == [goats[1]]
    assert owed.due_date == d(32) and owed.title_args["not_before"] == d(32).isoformat()


async def test_rb14_rb15_rb65_a_later_drench_owes_one_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-14: a mange ivermectin injection on day 16: she is not asked on
    day 18; once the day-18 form closes she owes one count at day 30.
    RB-15: a first drench on day 20 after the form closed owes a count at
    day 34. RB-65: an injection dated day 10 entered on day 20 makes her
    day-18 count no post-drench count: she owes one at day 24."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=4, sex="M")
    pin(monkeypatch, d(4))
    drench = await step(batch_id, "quarantine_deworm")
    reviewed = await review(client, headers, batch_id, drench, event_date=d(4).isoformat())
    late = goats[3]
    targets = [goat for goat in reviewed["target_animal_ids"] if goat != late]
    response = await record(
        client, headers, batch_id, drench, targets, on=d(4), drench_later_ids=[late]
    )
    assert response.status_code == 201, response.text
    await treat(
        farm_id, goats[1], ["ivermectin"], d(16), product="Ivermectin injection", route="SC"
    )
    taken = await _counted(client, headers, monkeypatch, batch_id, {goats[0]: 0, goats[2]: 0})
    assert taken["task_status"] == "DONE"
    pin(monkeypatch, d(20))
    await treat(
        farm_id, late, ["fenbendazole"], d(20), product="Fenbendazole", event_type="DEWORMING"
    )
    await treat(
        farm_id, goats[2], ["ivermectin"], d(10), product="Ivermectin injection", route="SC"
    )
    await sweep(monkeypatch, farm_id, d(20))
    owed = {
        task.title_args["animal_ids"][0]: task.due_date
        for task in await goat_steps(batch_id, "quarantine_count_catch_up")
    }
    assert owed == {goats[1]: d(30), late: d(34), goats[2]: d(24)}


# ---------------------------------------------------------------------------
# RB-16, RB-17, RB-55: the drench chains' catch-up variants (IR7, IR17)
# ---------------------------------------------------------------------------
async def test_rb16_rb17_a_goat_not_drinking_on_the_redrench_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-17: the re-drench under pinned business days with the four-group
    day-4 products lists every goat (its stored trigger, never created_at).
    RB-16: B not drinking: her re-drench catch-up stays PENDING and lists
    her; recorded, she owes the re-drench counts at dose + 14."""
    headers, _farm_id = await farm(client)
    batch_id, (a, b) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    products = await drench_products(client, headers)
    four = [products[name] for name in ("fenbendazole", "levamisole", "ivermectin", "closantel")]
    pin(monkeypatch, d(4))
    drench = await step(batch_id, "quarantine_deworm")
    reviewed = await review(client, headers, batch_id, drench, event_date=d(4).isoformat())
    recorded = await record(
        client, headers, batch_id, drench, reviewed["target_animal_ids"], on=d(4), product_ids=four
    )
    assert recorded.status_code == 201, recorded.text
    await _counted(client, headers, monkeypatch, batch_id, {a: 150, b: 0})
    redrench = await step(batch_id, "quarantine_redrench")
    await force_created_at(redrench.id, datetime(2026, 1, 1, 6, 0))
    pin(monkeypatch, redrench.due_date)
    reviewed = await review(
        client, headers, batch_id, redrench, event_date=redrench.due_date.isoformat()
    )
    assert sorted(reviewed["target_animal_ids"]) == sorted([a, b])
    response = await record(
        client,
        headers,
        batch_id,
        redrench,
        [a],
        on=redrench.due_date,
        drench_later_ids=[b],
        product_ids=four,
    )
    assert response.status_code == 201, response.text
    await sweep(monkeypatch, _farm_id, redrench.due_date)
    (catch,) = [
        task
        for task in await goat_steps(batch_id, "quarantine_drench_catch_up")
        if task.title_args.get("redrench")
    ]
    assert catch.title_args["animal_ids"] == [b]
    assert catch.title_args["trigger_on"] == d(19).isoformat()
    later = catch.due_date
    pin(monkeypatch, later)
    given = await record_reviewed(client, headers, batch_id, catch, on=later, product_ids=four)
    assert given.status_code == 201, given.text
    owed = [
        task
        for task in await goat_steps(batch_id, "quarantine_redrench_counts")
        if b in task.title_args["animal_ids"]
    ]
    assert [task.due_date for task in owed] == [later + timedelta(days=14)]


async def test_rb55_a_goat_not_drinking_on_the_fluke_drench_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-55 (the verifier's probe): B not drinking on the fluke-drench day
    gets a fluke catch-up (triclabendazole only) that stays PENDING, lists
    her and closes only on triclabendazole."""
    headers, farm_id = await farm(client)
    pin(monkeypatch, BOUGHT)
    batch_id, (a, b) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [a, b]}],
        on=BOUGHT,
    )
    pooled = sample_of(taken, None, "FEC_POOLED")
    await results(
        client, headers, pooled["id"], [count(0, sedimentation_done=True, fasciola_epg=30)]
    )
    products = await drench_products(client, headers)
    four = [products[name] for name in ("fenbendazole", "levamisole", "ivermectin", "closantel")]
    pin(monkeypatch, d(4))
    drench = await step(batch_id, "quarantine_deworm")
    reviewed = await review(client, headers, batch_id, drench, event_date=d(4).isoformat())
    assert (
        await record(
            client,
            headers,
            batch_id,
            drench,
            reviewed["target_animal_ids"],
            on=d(4),
            product_ids=four,
        )
    ).status_code == 201
    fluke = await step(batch_id, "quarantine_fluke_drench")
    tricla = await register_product(
        client, headers, "Triclabendazole 10%", ingredients=[("triclabendazole", 100)]
    )
    pin(monkeypatch, fluke.due_date)
    response = await record(
        client,
        headers,
        batch_id,
        fluke,
        [a],
        on=fluke.due_date,
        drench_later_ids=[b],
        product_ids=[int(tricla["id"])],
    )
    assert response.status_code == 201, response.text
    await sweep(monkeypatch, farm_id, d(19))
    (catch,) = [
        task
        for task in await goat_steps(batch_id, "quarantine_drench_catch_up")
        if task.title_args.get("fluke")
    ]
    assert catch.title_args["animal_ids"] == [b]
    assert "triclabendazole only" in catch.title
    reviewed = await review(client, headers, batch_id, catch, event_date=d(19).isoformat())
    assert reviewed["target_animal_ids"] == [b]
    given = await record(
        client, headers, batch_id, catch, [b], on=d(19), product_ids=[int(tricla["id"])]
    )
    assert given.status_code == 201, given.text
    assert (await task_by_id(catch.id)).status == "DONE"


# ---------------------------------------------------------------------------
# RB-38: the oxyclozanide flag follows the live amphistome evidence
# ---------------------------------------------------------------------------
async def test_rb38_the_oxyclozanide_flag_follows_the_amphistome_result(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _farm_id = await farm(client)
    pin(monkeypatch, BOUGHT)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    pooled = sample_of(taken, None, "FEC_POOLED")
    entered = await results(
        client, headers, pooled["id"], [count(0, sedimentation_done=True, amphistome_epg=40)]
    )
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    await _counted(client, headers, monkeypatch, batch_id, {goats[0]: 100, goats[1]: 0})
    (redrench,) = await goat_steps(batch_id, "quarantine_redrench")
    assert redrench.title_args.get("oxyclozanide") is True
    assert "amphistome eggs were found" in redrench.title
    await void_result(client, headers, result_id_of(entered), "Wrong pot")
    gone = await task_by_id(redrench.id)
    assert "oxyclozanide" not in gone.title_args and "oxyclozanide" not in gone.title
    await results(
        client, headers, pooled["id"], [count(0, sedimentation_done=True, amphistome_epg=40)]
    )
    again = await task_by_id(redrench.id)
    assert again.title_args.get("oxyclozanide") is True


# ---------------------------------------------------------------------------
# RB-51, RB-52: one re-drench per goat; a person's skip honoured (IR7, IR8)
# ---------------------------------------------------------------------------
async def test_rb51_a_late_result_after_the_redrench_dosed_her_books_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    x, y = goats
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    pin(monkeypatch, d(18))
    counts = await step(batch_id, "quarantine_dung_counts")
    taken = await samples(
        client,
        headers,
        counts.id,
        [{"animal_id": x, "kind": "FEC"}, {"animal_id": y, "kind": "FEC"}],
        on=d(18),
    )
    pin(monkeypatch, d(20))
    await results(client, headers, sample_of(taken, x, "FEC")["id"], [count(150)])
    redrench = await _redrench_for(client, headers, monkeypatch, batch_id)
    pin(monkeypatch, d(27))
    await results(client, headers, sample_of(taken, y, "FEC")["id"], [count(100)])
    assert not [
        task
        for task in await goat_steps(batch_id, "quarantine_drench_catch_up")
        if task.title_args.get("redrench")
    ]
    assert [bar for bar in await bars_of(y) if bar.voided_at is None] == []
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    assert after.due_date == redrench.due_date + timedelta(days=14)


async def test_rb52_a_persons_skip_is_honoured(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-52 (a): the owner skips G's count catch-up: no new ask at that
    floor after a sweep. (b): the owner skips the re-drench on day 26: a
    positive count sampled on day 18 resulted on day 28 books nothing."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, sex="M")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    pin(monkeypatch, d(18))
    counts = await step(batch_id, "quarantine_dung_counts")
    taken = await samples(
        client,
        headers,
        counts.id,
        [
            {"animal_id": goats[0], "kind": "FEC", "results": [count(100)]},
            {"animal_id": goats[1], "kind": "FEC"},
            {"animal_id": goats[2], "kind": "FEC", "no_sample_reason": "Scouring, no pellets"},
        ],
        on=d(18),
    )
    (catch_up,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    pin(monkeypatch, d(19))
    skipped = await client.post(
        f"/api/tasks/{catch_up.id}/skip", json={"reason": "Scouring, no pellets"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    await sweep(monkeypatch, farm_id, d(20))
    assert await goat_steps(batch_id, "quarantine_count_catch_up") == []
    redrench = await step(batch_id, "quarantine_redrench")
    pin(monkeypatch, d(26))
    owner_skip = await client.post(
        f"/api/tasks/{redrench.id}/skip", json={"reason": "Vet says not needed"}, headers=headers
    )
    assert owner_skip.status_code == 200, owner_skip.text
    pin(monkeypatch, d(28))
    await results(client, headers, sample_of(taken, goats[1], "FEC")["id"], [count(80)])
    assert [
        task.status for task in await steps(batch_id) if task.title_key == "quarantine_redrench"
    ] == ["SKIPPED"]


# ---------------------------------------------------------------------------
# RB-62: the pooled baseline's window and the presumptive fluke drench (IR20)
# ---------------------------------------------------------------------------
async def test_rb62_the_pooled_baseline_is_taken_before_any_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A day-1 pool entered on day 5 is accepted; a pool sampled on day 6 is
    refused SAMPLE_TOO_LATE {until: day 3}; a batch whose pool is marked 'no
    sample today' after the drench gets the presumptive fluke drench, due day
    18, triggered from the purchase + 1, with the missed-baseline clause."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    other_id, others = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    await drench_all(client, headers, other_id, d(4))
    dung = await step(batch_id, "quarantine_dung_sample")
    pin(monkeypatch, d(6))
    late = await client.post(
        SAMPLES,
        json={
            "task_id": dung.id,
            "sampled_on": d(6).isoformat(),
            "rows": [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        },
        headers=headers,
    )
    assert late.status_code == 422 and late.json()["reason"] == "SAMPLE_TOO_LATE"
    assert late.json()["params"] == {"until": d(3).isoformat()}
    pin(monkeypatch, d(5))
    await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    assert not [t for t in await steps(batch_id) if t.title_key == "quarantine_fluke_drench"]
    other_dung = await step(other_id, "quarantine_dung_sample")
    await samples(
        client,
        headers,
        other_dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "no_sample_reason": "Forgot before the drench"}],
        on=d(5),
    )
    (fluke,) = [t for t in await steps(other_id) if t.title_key == "quarantine_fluke_drench"]
    assert fluke.due_date == d(18)
    assert fluke.title_args["baseline_missed"] is True
    assert fluke.title_args["trigger_on"] == d(2).isoformat()
    assert "so it is given to be safe" in fluke.title
    del others


# ---------------------------------------------------------------------------
# RB-76, RB-77, RB-78
# ---------------------------------------------------------------------------
async def test_rb76_a_voided_redrench_record_unmakes_the_after_redrench_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-76: G's re-drench record voided and not re-entered: her later
    positive count is a failed first count (no bar)."""
    headers, _farm_id = await farm(client)
    batch_id, (a, g) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    await _counted(client, headers, monkeypatch, batch_id, {a: 150, g: 0})
    redrench = await step(batch_id, "quarantine_redrench")
    pin(monkeypatch, redrench.due_date)
    recorded = await record_reviewed(client, headers, batch_id, redrench, on=redrench.due_date)
    assert recorded.status_code == 201, recorded.text
    g_event = next(int(row["id"]) for row in recorded.json() if row["animal_id"] == g)
    voided = await client.post(
        f"/api/health/events/{g_event}/void",
        json={
            "reason": "Wrong goat",
            "scope": "event",
            "ask_again": False,
            "lift_withdrawal_acknowledged": True,
        },
        headers={**headers, "Idempotency-Key": "void-g-redrench"},
    )
    assert voided.status_code == 200, voided.text
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    assert g not in after.title_args["animal_ids"]
    assert [bar for bar in await bars_of(g) if bar.voided_at is None] == []


async def test_rb78_an_unlinked_injection_before_release_owes_a_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-78 (IR16): an ivermectin injection recorded unlinked on day 44,
    after the day-18 form closed, re-plans her batch: she owes a count at
    day 58."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    await _counted(client, headers, monkeypatch, batch_id, {goats[0]: 0, goats[1]: 0})
    product = await register_product(
        client, headers, "Ivermectin injection 1%", route="SC", ingredients=[("ivermectin", 10)]
    )
    pin(monkeypatch, d(44))
    await record_event(
        client,
        headers,
        scope="animal",
        animal_id=goats[0],
        type="TREATMENT",
        date=d(44).isoformat(),
        product_ids=[int(product["id"])],
        vet_name="Dr Rao",
        prescription_ref="RX-44",
    )
    (owed,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    assert owed.title_args["animal_ids"] == [goats[0]] and owed.due_date == d(58)
