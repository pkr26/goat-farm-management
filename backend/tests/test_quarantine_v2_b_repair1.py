"""quarantine-v2 round B, repair 1: the API rows of the repair plan's test
matrix for pools, the brucellosis case replay, bars, sample and inspection
voids, validation, scans and lawful slaughter (RB-01 to RB-89; the counts
and drench chains are in test_quarantine_v2_b_repair1_counts.py, treatments
and weights in test_quarantine_v2_b_repair1_treat.py).

Every flow runs through the API on pinned business days; a fact no route
writes is set straight in the database.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text

from app.db import get_sessionmaker
from app.models import AnimalTestSample, Task, WeightRecord

from .conftest import owner_with_farm
from .quarantine_v2_b_helpers import (
    SAMPLES,
    arrival,
    bars_of,
    buy_on,
    duties,
    goat_row,
    investigations_of,
    lab,
    page,
    result_id_of,
    results,
    samples,
    task_by_id,
    void_result,
    void_sample,
)
from .quarantine_v2_helpers import day_of, farm, goat_steps, pin, set_goat, step
from .test_cadence import age_farm_creation
from .test_rbac import worker_headers
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)
DAY30 = day_of(BOUGHT, 30)


async def _sires(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    count: int = 2,
) -> tuple[int, list[int]]:
    return await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=count,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )


async def _serum(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    goat: int,
    on: date,
    *found: dict[str, object],
    tests: list[str] | None = None,
    expect: int = 200,
    **extra: object,
) -> dict[str, Any]:
    row: dict[str, object] = {"animal_id": goat, "kind": "SERUM", "results": list(found)}
    if tests is not None:
        row["tests"] = tests
    return await samples(client, headers, task_id, [row], on=on, expect=expect, **extra)


def _result(response: dict[str, Any], test: str) -> int:
    for sample in response["samples"]:
        for row in sample["results"]:
            if row["test"] == test and row["voided_at"] is None:
                return int(row["id"])
    raise AssertionError((test, response))


async def _live_cases(animal_id: int) -> list[tuple[str, str, date]]:
    return [
        (row.kind, row.status, row.started_on)
        for row in await investigations_of(animal_id)
        if row.voided_at is None
    ]


async def _pending(batch_id: int, key: str, animal_id: int) -> list[Task]:
    return [
        task
        for task in await goat_steps(batch_id, key)
        if animal_id in (task.title_args or {}).get("animal_ids", [])
    ]


async def _second_farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email="repair-other@farm.in", farm_name="Beta Farm")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def _task_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(select(func.count(Task.id)).where(Task.farm_id == farm_id))
            ).scalar_one()
        )


# ---------------------------------------------------------------------------
# RB-01 to RB-04, RB-53: the owner's Johne's pool (IR10)
# ---------------------------------------------------------------------------
async def test_rb01_rb02_rb04_an_owner_pool_names_only_this_steps_asked_goats(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-01: a pool naming farm B's goat: 422, nothing written, farm B's
    tasks unchanged. RB-02: a goat of another batch of this farm, or a herd
    goat: 422; a valid pool of 4 asked goats answers exactly its 4 asks and
    its positive PCR books one goat-by-goat retest listing all 4 on this
    batch only. RB-04: an out-of-range id is a 422, not a later 500."""
    other, other_farm = await _second_farm(client)
    _their_batch, theirs = await buy_on(client, other, monkeypatch, BOUGHT, count=1)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=4, avg_age_months=24)
    _batch2, others = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    _herd_batch, herd = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24
    )
    await set_goat(herd[0], current_bucket="FOUNDATION")
    dung = await step(batch_id, "quarantine_dung_sample")
    before = await _task_count(other_farm)
    for pool in ([goats[0], theirs[0]], [goats[0], others[0]], [goats[0], herd[0]]):
        await samples(
            client,
            headers,
            dung.id,
            [{"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": pool}],
            on=BOUGHT,
            expect=422,
        )
    await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": [goats[0], 2147483648]}],
        on=BOUGHT,
        expect=422,
    )
    assert await _task_count(other_farm) == before
    async with get_sessionmaker()() as db:
        written = (await db.execute(select(func.count(AnimalTestSample.id)))).scalar_one()
    assert written == 0
    out = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    view = await page(client, headers, dung.id)
    assert not [ask for ask in view["open_asks"] if ask["kind"] == "JOHNES_FAECES"]
    pooled = next(row for row in out["samples"] if row["kind"] == "JOHNES_FAECES")
    positive = await results(client, headers, pooled["id"], [lab("JOHNES_PCR", "POSITIVE")])
    (retest,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    assert sorted(retest.title_args["animal_ids"]) == sorted(goats)
    assert retest.title_args["source"] == f"result:{result_id_of(positive)}"
    assert await _task_count(other_farm) == before


async def test_rb03_the_database_refuses_a_pool_member_of_another_farm_or_batch(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-03 (IR10): trg_animal_test_samples_pool_members (23503)."""
    other, _other_farm = await _second_farm(client)
    _their_batch, theirs = await buy_on(client, other, monkeypatch, BOUGHT, count=1)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    _batch2, others = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    async with get_sessionmaker()() as db:
        owner = (
            await db.execute(text("SELECT owner_id FROM farms WHERE id = :id"), {"id": farm_id})
        ).scalar_one()
    insert = text(
        "INSERT INTO animal_test_samples (farm_id, purchase_batch_id, kind, sampled_on, "
        "pool_animal_ids, tests_requested, recorded_by_id) VALUES (:farm, :batch, "
        "'JOHNES_FAECES', :on, CAST(:pool AS jsonb), '[\"JOHNES_PCR\"]'::jsonb, :user)"
    )
    for pool in ([goats[0], theirs[0]], [goats[0], others[0]]):
        async with get_sessionmaker()() as db:
            with pytest.raises(Exception, match="own farm and batch"):
                await db.execute(
                    insert,
                    {
                        "farm": farm_id,
                        "batch": batch_id,
                        "on": BOUGHT,
                        "pool": str(pool),
                        "user": owner,
                    },
                )
            await db.rollback()
    async with get_sessionmaker()() as db:
        await db.execute(
            insert,
            {"farm": farm_id, "batch": batch_id, "on": BOUGHT, "pool": str(goats), "user": owner},
        )
        await db.commit()


async def test_rb53_a_pool_is_refused_on_a_retest_a_resample_and_a_herd_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-53 (R5 (2)): a positive pool's retest is goat by goat."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=4, avg_age_months=24)
    dung = await step(batch_id, "quarantine_dung_sample")
    out = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    pool = next(row for row in out["samples"] if row["kind"] == "JOHNES_FAECES")
    await results(client, headers, pool["id"], [lab("JOHNES_PCR", "POSITIVE")])
    (retest,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    await samples(
        client,
        headers,
        retest.id,
        [{"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats[:2]}],
        on=BOUGHT,
        expect=422,
    )


# ---------------------------------------------------------------------------
# The brucellosis case replay (IR3, IR4, IR18)
# ---------------------------------------------------------------------------
async def test_rb18_an_orchitis_reactor_closes_only_on_two_confirmations(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-18 (R40 (2), R43): RBPT negative day 1, positive day 30, negative
    day 31: OPEN and a reactor; iELISA negatives on days 31 and 50 (refused:
    the reconfirmation is due day 61) keep it OPEN with the RECONFIRM not
    before day 61; the day-61 iELISA negative closes it NEGATIVE. (Repair 5,
    RC12: a case asks one test at a time, so his second RBPT's own duty ends
    with the reaction; day 31's RBPT is read on the confirmation's serum.)"""
    headers, _farm_id = await farm(client)
    batch_id, (swollen, mate) = await _sires(client, headers, monkeypatch)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), goat_row(mate)],
        on=BOUGHT,
    )
    (first,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    await _serum(client, headers, first.id, swollen, BOUGHT, lab("RBPT", "NEGATIVE"))
    (second,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    assert second.title_args["confirm"] is True
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": swollen, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]},
            {"animal_id": mate, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        ],
        on=DAY30,
        sexes_apart=True,
    )
    assert (await task_by_id(second.id)).status == "SKIPPED"
    day31 = pin(monkeypatch, day_of(BOUGHT, 31))
    (confirm,) = await _pending(batch_id, "quarantine_brucellosis_confirm", swollen)
    bled = await _serum(
        client,
        headers,
        confirm.id,
        swollen,
        day31,
        lab("RBPT", "NEGATIVE"),
        tests=["IELISA", "RBPT"],
    )
    view = await client.get(f"/api/quarantine/batches/{batch_id}", headers=headers)
    goat = next(row for row in view.json()["goats"] if row["animal_id"] == swollen)
    assert goat["investigation"]["kind"] == "ORCHITIS" and goat["investigation"]["reactor"]
    await results(client, headers, bled["samples"][0]["id"], [lab("IELISA", "NEGATIVE")])
    (reconfirm,) = await _pending(batch_id, "quarantine_brucellosis_reconfirm", swollen)
    assert reconfirm.due_date == day_of(BOUGHT, 61)
    assert reconfirm.title_args["not_before"] == day_of(BOUGHT, 61).isoformat()
    day50 = pin(monkeypatch, day_of(BOUGHT, 50))
    refused = await client.post(
        SAMPLES,
        json={
            "task_id": reconfirm.id,
            "sampled_on": day50.isoformat(),
            "rows": [{"animal_id": swollen, "kind": "SERUM", "tests": ["IELISA"]}],
        },
        headers=headers,
    )
    assert refused.status_code == 422 and refused.json()["reason"] == "SAMPLE_NOT_DUE"
    assert await _live_cases(swollen) == [("ORCHITIS", "OPEN", BOUGHT)]
    day61 = pin(monkeypatch, day_of(BOUGHT, 61))
    closing = await _serum(
        client, headers, reconfirm.id, swollen, day61, lab("IELISA", "NEGATIVE"), tests=["IELISA"]
    )
    rows = [row for row in await investigations_of(swollen) if row.voided_at is None]
    assert [(row.status, row.closed_on) for row in rows] == [("NEGATIVE", day61)]
    assert rows[0].closed_by_result_id == _result(closing, "IELISA")


async def test_rb19_rb71_a_suspect_leaving_the_ward_retests_the_arrival_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-19, RB-71 (IR4, design 12): an orchitis sire dies on day 10: his
    case closes LEFT_HERD; each batch of his arrival group with a cohort
    member gets one retest listing its cohort, due 30 days after he left,
    not before then (source case-retest:<id>)."""
    headers, _farm_id = await farm(client)
    batch_id, sires = await _sires(client, headers, monkeypatch, count=3)
    batch2, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    swollen = sires[0]
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), *(goat_row(goat) for goat in sires[1:])],
        on=BOUGHT,
    )
    died = pin(monkeypatch, day_of(BOUGHT, 10))
    dead = await client.post(
        f"/api/animals/{swollen}/status",
        json={"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"},
        headers=headers,
    )
    assert dead.status_code == 200, dead.text
    assert await _live_cases(swollen) == [("ORCHITIS", "LEFT_HERD", BOUGHT)]
    for batch, cohort in ((batch_id, sires[1:]), (batch2, does)):
        (retest,) = await goat_steps(batch, "quarantine_brucellosis_retest")
        assert sorted(retest.title_args["animal_ids"]) == sorted(cohort)
        assert retest.due_date == died + timedelta(days=30)
        assert retest.title_args["not_before"] == (died + timedelta(days=30)).isoformat()
        assert retest.title_args["source"] == f"case-retest:{swollen}"


async def test_rb72_rb73_a_reactor_result_entered_after_she_died(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-72: a goat's day-30 RBPT POSITIVE is entered after she died on day
    35: her case closes LEFT_HERD at day 35, the retest is due day 65, and
    nothing goat-linked is booked for her. RB-73: voiding that RBPT skips the
    untouched retest."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    rows: list[dict[str, object]] = []
    for doe in does:
        rows.append({"animal_id": doe, "kind": "SERUM", "tests": ["RBPT"]})
        rows.append(
            {
                "animal_id": doe,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        )
    taken = await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)
    serum = next(
        row for row in taken["samples"] if row["animal_id"] == does[0] and row["kind"] == "SERUM"
    )
    for doe in does[1:]:
        other = next(
            row for row in taken["samples"] if row["animal_id"] == doe and row["kind"] == "SERUM"
        )
        await results(client, headers, other["id"], [lab("RBPT", "NEGATIVE")])
    died = pin(monkeypatch, day_of(BOUGHT, 35))
    dead = await client.post(
        f"/api/animals/{does[0]}/status",
        json={"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"},
        headers=headers,
    )
    assert dead.status_code == 200, dead.text
    pin(monkeypatch, day_of(BOUGHT, 40))
    entered = await results(client, headers, serum["id"], [lab("RBPT", "POSITIVE")])
    assert [(row[1], row[2]) for row in await _live_cases(does[0])] == [("LEFT_HERD", DAY30)]
    (retest,) = await goat_steps(batch_id, "quarantine_brucellosis_retest")
    assert retest.due_date == died + timedelta(days=30)
    assert not [
        task
        for task in await duties(farm_id, "brucellosis_isolate", status=None)
        if task.animal_id == does[0] and task.status == "PENDING"
    ]
    await void_result(client, headers, result_id_of(entered), "Misread")
    assert (await task_by_id(retest.id)).status == "SKIPPED"


async def _visit_reactor(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch, count: int = 1
) -> tuple[int, list[int], int]:
    """A doe batch whose day-30 visit finds the first doe an RBPT reactor:
    (batch, does, the reactor's RBPT result id)."""
    batch_id, does = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=count, avg_age_months=24
    )
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    rows: list[dict[str, object]] = []
    for index, doe in enumerate(does):
        rows.append(
            {
                "animal_id": doe,
                "kind": "SERUM",
                "results": [lab("RBPT", "POSITIVE" if index == 0 else "NEGATIVE")],
            }
        )
        rows.append(
            {
                "animal_id": doe,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        )
    taken = await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)
    r1 = next(
        int(row["results"][0]["id"])
        for row in taken["samples"]
        if row["animal_id"] == does[0] and row["kind"] == "SERUM"
    )
    return batch_id, does, r1


async def _fact_serum(
    farm_id: int, animal_id: int, batch_id: int, on: date, test: str, outcome: str
) -> int:
    """A serum sample and its result written straight to the log (the vet's
    own lab run, a fact no duty asked): the result id."""
    from app.models import AnimalTestResult

    async with get_sessionmaker()() as db:
        owner = (
            await db.execute(text("SELECT owner_id FROM farms WHERE id = :id"), {"id": farm_id})
        ).scalar_one()
        sample = AnimalTestSample(
            farm_id=farm_id,
            animal_id=animal_id,
            purchase_batch_id=batch_id,
            kind="SERUM",
            sampled_on=on,
            tests_requested=[test],
            recorded_by_id=owner,
        )
        db.add(sample)
        await db.flush()
        result = AnimalTestResult(
            farm_id=farm_id,
            sample_id=sample.id,
            test=test,
            result=outcome,
            resulted_on=on,
            recorded_by_id=owner,
        )
        db.add(result)
        await db.commit()
        return int(result.id)


async def test_rb21_a_void_re_anchors_the_case_on_the_next_reactor_rbpt(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-21: a reactor case from RBPT R1 (day 30) and a second live reactor
    RBPT R2 (day 31): voiding R1 re-anchors the case on R2 (a new row), with
    exactly one pending CONFIRM ask re-pointed to it; voiding R2 leaves no
    open case and skips its asks."""
    headers, farm_id = await farm(client)
    batch_id, does, r1 = await _visit_reactor(client, headers, monkeypatch)
    reactor = does[0]
    r2 = await _fact_serum(farm_id, reactor, batch_id, day_of(BOUGHT, 31), "RBPT", "POSITIVE")
    pin(monkeypatch, day_of(BOUGHT, 31))
    await void_result(client, headers, r1, "Misread")
    assert await _live_cases(reactor) == [("RBPT_REACTOR", "OPEN", day_of(BOUGHT, 31))]
    (open_row,) = [row for row in await investigations_of(reactor) if row.voided_at is None]
    asks = await _pending(batch_id, "quarantine_brucellosis_confirm", reactor)
    assert len(asks) == 1 and asks[0].title_args["investigation_id"] == open_row.id
    await void_result(client, headers, r2, "Misread")
    assert await _live_cases(reactor) == []
    assert not await _pending(batch_id, "quarantine_brucellosis_confirm", reactor)
    assert not [
        task for task in await duties(farm_id, "brucellosis_isolate") if task.animal_id == reactor
    ]


async def test_rb74_a_reopened_case_books_a_new_keep_apart_duty_and_its_ask(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-74: a reactor case closed NEGATIVE (its keep-apart duty done) is
    reopened by the void of the closing negative: a new keep-apart duty and
    the RECONFIRM are PENDING."""
    headers, farm_id = await farm(client)
    batch_id, does, _r1 = await _visit_reactor(client, headers, monkeypatch)
    reactor = does[0]
    (isolate,) = [t for t in await duties(farm_id, "brucellosis_isolate") if t.animal_id == reactor]
    done = await client.post(f"/api/tasks/{isolate.id}/complete", headers=headers)
    assert done.status_code == 200, done.text
    (confirm,) = await _pending(batch_id, "quarantine_brucellosis_confirm", reactor)
    await _serum(
        client, headers, confirm.id, reactor, DAY30, lab("IELISA", "NEGATIVE"), tests=["IELISA"]
    )
    (reconfirm,) = await _pending(batch_id, "quarantine_brucellosis_reconfirm", reactor)
    day61 = pin(monkeypatch, day_of(BOUGHT, 61))
    closing = await _serum(
        client, headers, reconfirm.id, reactor, day61, lab("IELISA", "NEGATIVE"), tests=["IELISA"]
    )
    assert [row[1] for row in await _live_cases(reactor)] == ["NEGATIVE"]
    await void_result(client, headers, _result(closing, "IELISA"), "Wrong plate")
    assert [row[1] for row in await _live_cases(reactor)] == ["OPEN"]
    pending = [t for t in await duties(farm_id, "brucellosis_isolate") if t.animal_id == reactor]
    assert len(pending) == 1 and pending[0].id != isolate.id
    assert len(await _pending(batch_id, "quarantine_brucellosis_reconfirm", reactor)) == 1


async def test_rb22_voiding_the_closing_negative_keeps_a_remaining_pair(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-22: voiding the negative that closed a reactor case while another
    confirmed-negative pair 30+ days apart remains keeps it NEGATIVE, now
    closed by the later of that pair (the row replaced)."""
    headers, farm_id = await farm(client)
    batch_id, does, _r1 = await _visit_reactor(client, headers, monkeypatch)
    doe = does[0]
    (confirm,) = await _pending(batch_id, "quarantine_brucellosis_confirm", doe)
    day31 = pin(monkeypatch, day_of(BOUGHT, 31))
    await _serum(
        client, headers, confirm.id, doe, day31, lab("IELISA", "NEGATIVE"), tests=["IELISA"]
    )
    (reconfirm,) = await _pending(batch_id, "quarantine_brucellosis_reconfirm", doe)
    day61 = pin(monkeypatch, day_of(BOUGHT, 61))
    closing = await _serum(
        client, headers, reconfirm.id, doe, day61, lab("IELISA", "NEGATIVE"), tests=["IELISA"]
    )
    later = await _fact_serum(farm_id, doe, batch_id, day_of(BOUGHT, 62), "CFT", "NEGATIVE")
    pin(monkeypatch, day_of(BOUGHT, 62))
    await void_result(client, headers, _result(closing, "IELISA"), "Wrong plate")
    live = [row for row in await investigations_of(doe) if row.voided_at is None]
    assert [(row.status, row.closed_by_result_id) for row in live] == [("NEGATIVE", later)]


async def test_rb83_an_inconclusive_confirmation_restarts_the_pair(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-83: iELISA negative day 31, a CFT inconclusive day 45, iELISA
    negative day 61: still OPEN, with a RECONFIRM due day 91."""
    headers, farm_id = await farm(client)
    batch_id, does, _r1 = await _visit_reactor(client, headers, monkeypatch)
    doe = does[0]
    (confirm,) = await _pending(batch_id, "quarantine_brucellosis_confirm", doe)
    day31 = pin(monkeypatch, day_of(BOUGHT, 31))
    await _serum(
        client, headers, confirm.id, doe, day31, lab("IELISA", "NEGATIVE"), tests=["IELISA"]
    )
    (reconfirm,) = await _pending(batch_id, "quarantine_brucellosis_reconfirm", doe)
    await _fact_serum(farm_id, doe, batch_id, day_of(BOUGHT, 45), "CFT", "INCONCLUSIVE")
    day61 = pin(monkeypatch, day_of(BOUGHT, 61))
    await _serum(
        client, headers, reconfirm.id, doe, day61, lab("IELISA", "NEGATIVE"), tests=["IELISA"]
    )
    assert [row[1] for row in await _live_cases(doe)] == ["OPEN"]
    (again,) = await _pending(batch_id, "quarantine_brucellosis_reconfirm", doe)
    assert again.due_date == day_of(BOUGHT, 91)


async def test_rb63_an_orchitis_only_case_needs_a_confirmed_second_serology_and_clearance(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-63 (R43 read strictly, R62): RBPT negative day 1 and an RBPT-only
    negative on day 31 keep the case OPEN and ask the iELISA or CFT; a
    confirmed negative closes it NEGATIVE, but the release still waits for
    the vet's referenced clearance of the swollen testicle. Variant: the
    second serum's iELISA positive: POSITIVE, the slaughter-only bar, the
    DVO report and the home-herd test once."""
    headers, farm_id = await farm(client)
    batch_id, (swollen, mate) = await _sires(client, headers, monkeypatch)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), goat_row(mate)],
        on=BOUGHT,
    )
    (vet,) = [t for t in await duties(farm_id, "quarantine_finding_vet") if t.animal_id == swollen]
    assert vet.title_args["findings"] == ["ORCHITIS"]
    (first,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    await _serum(client, headers, first.id, swollen, BOUGHT, lab("RBPT", "NEGATIVE"))
    (second,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    day31 = pin(monkeypatch, day_of(BOUGHT, 31))
    await _serum(client, headers, second.id, swollen, day31, lab("RBPT", "NEGATIVE"))
    assert await _live_cases(swollen) == [("ORCHITIS", "OPEN", BOUGHT)]
    (confirm,) = await _pending(batch_id, "quarantine_brucellosis_confirm", swollen)
    await _serum(
        client,
        headers,
        confirm.id,
        swollen,
        day31,
        lab("RBPT", "NEGATIVE"),
        lab("IELISA", "POSITIVE"),
        tests=["IELISA", "RBPT"],
    )
    assert [(row[1]) for row in await _live_cases(swollen)] == ["POSITIVE"]
    assert [bar.reason for bar in await bars_of(swollen) if bar.voided_at is None] == [
        "BRUCELLOSIS_POSITIVE"
    ]
    assert len(await duties(farm_id, "brucellosis_dvo_report")) == 1
    assert len(await duties(farm_id, "brucellosis_home_herd_test")) == 1


async def test_rb20_rb46a_voids_never_break_the_one_open_index(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-46 (a): after the RB-20 case (the tester's amended test), voiding
    the day-32 RBPT too leaves one OPEN suspect-only case from day 1 with its
    second-serology ask, and the release still refused."""
    headers, _farm_id = await farm(client)
    batch_id, (swollen, mate) = await _sires(client, headers, monkeypatch)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), goat_row(mate)],
        on=BOUGHT,
    )
    (first,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    await _serum(client, headers, first.id, swollen, BOUGHT, lab("RBPT", "NEGATIVE"))
    (second,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    day31 = pin(monkeypatch, second.due_date)
    closing = await _serum(
        client,
        headers,
        second.id,
        swollen,
        day31,
        lab("RBPT", "NEGATIVE"),
        lab("IELISA", "NEGATIVE"),
        tests=["RBPT", "IELISA"],
    )
    visit = await step(batch_id, "quarantine_vet_visit")
    day32 = pin(monkeypatch, day31 + timedelta(days=1))
    visited = await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": swollen, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]},
            {"animal_id": mate, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        ],
        on=day32,
        sexes_apart=True,
    )
    await void_result(client, headers, _result(closing, "IELISA"), "Wrong goat's serum")
    day32_rbpt = next(
        int(row["results"][0]["id"]) for row in visited["samples"] if row["animal_id"] == swollen
    )
    await void_result(client, headers, day32_rbpt, "Wrong goat's serum")
    assert await _live_cases(swollen) == [("ORCHITIS", "OPEN", BOUGHT)]
    asks = await _pending(batch_id, "quarantine_brucellosis_confirm", swollen)
    assert len(asks) == 1


async def test_rb07_rb57_a_bar_re_sources_and_once_only_duties_stay_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-07 (IR2): iELISA and CFT positive: voiding the iELISA re-sources
    the bar from the CFT (still slaughter only; the case still POSITIVE);
    voiding both lifts the bar, reopens the case with a CONFIRM ask and skips
    the untouched DVO report. RB-57 (IR19): a second positive confirmation
    after the DVO report was done books no new one."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    reactor = does[0]
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    rows: list[dict[str, object]] = []
    for doe, outcome in zip(does, ("POSITIVE", "NEGATIVE"), strict=True):
        rows.append({"animal_id": doe, "kind": "SERUM", "results": [lab("RBPT", outcome)]})
        rows.append(
            {
                "animal_id": doe,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        )
    await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)
    (confirm,) = await _pending(batch_id, "quarantine_brucellosis_confirm", reactor)
    both = await _serum(
        client,
        headers,
        confirm.id,
        reactor,
        DAY30,
        lab("IELISA", "POSITIVE"),
        tests=["IELISA", "CFT"],
    )
    sample_id = both["samples"][0]["id"]
    (report,) = await duties(farm_id, "brucellosis_dvo_report")
    done = await client.post(f"/api/tasks/{report.id}/complete", headers=headers)
    assert done.status_code == 200, done.text
    await results(client, headers, sample_id, [lab("CFT", "POSITIVE")])
    assert len(await duties(farm_id, "brucellosis_dvo_report", status=None)) == 1
    await void_result(client, headers, _result(both, "IELISA"), "Wrong plate")
    live = [bar for bar in await bars_of(reactor) if bar.voided_at is None]
    assert [bar.reason for bar in live] == ["BRUCELLOSIS_POSITIVE"]
    assert [(row[1]) for row in await _live_cases(reactor)] == ["POSITIVE"]
    sold = await client.post(
        f"/api/animals/{reactor}/status",
        json={"new_status": "SOLD", "sale_price": 9000},
        headers=headers,
    )
    assert sold.status_code == 409 and sold.json()["reason"] == "SLAUGHTER_ONLY"
    cft = next(
        int(row["id"])
        for row in (await page(client, headers, confirm.id))["samples"][0]["results"]
        if row["test"] == "CFT" and row["voided_at"] is None
    )
    await void_result(client, headers, cft, "Wrong plate")
    assert [bar for bar in await bars_of(reactor) if bar.voided_at is None] == []
    assert [(row[1]) for row in await _live_cases(reactor)] == ["OPEN"]
    assert len(await _pending(batch_id, "quarantine_brucellosis_confirm", reactor)) == 1


# ---------------------------------------------------------------------------
# RB-31, RB-58, RB-84: sample voids and their re-asks (D8)
# ---------------------------------------------------------------------------
async def test_rb31_rb84_rb58_a_voided_serum_asks_her_again_with_its_tests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-31, RB-84: the day-30 serum (RBPT and the optional Johne's ELISA)
    voided after the visit closed: a re-sample asks RBPT, offers the ELISA
    as optional, due today and not before day 30, and takes an RBPT alone.
    RB-58: can_void follows the void route's rule (the recording vet that
    day: true; the next day: false; the owner: true). ('The same farm day'
    reads the row's real recorded_at, so day 30 is the farm's real today.)"""
    from app.utils import today as farm_today

    real = farm_today("Asia/Kolkata")
    bought = real - timedelta(days=29)
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, bought, count=2, avg_age_months=24)
    vet, _vet_id = await worker_headers(client, headers, "VET", "repair-vet@farm.in")
    visit = await step(batch_id, "quarantine_vet_visit")
    day30 = pin(monkeypatch, real)
    rows: list[dict[str, object]] = []
    for doe in does:
        rows.append({"animal_id": doe, "kind": "SERUM", "tests": ["RBPT", "JOHNES_ELISA"]})
        rows.append(
            {
                "animal_id": doe,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        )
    taken = await samples(client, vet, visit.id, rows, on=day30, sexes_apart=True)
    serum = next(
        row for row in taken["samples"] if row["animal_id"] == does[1] and row["kind"] == "SERUM"
    )
    assert serum["can_void"] is True
    next_day = pin(monkeypatch, real + timedelta(days=1))
    view = await page(client, vet, visit.id)
    assert not next(row for row in view["samples"] if row["id"] == serum["id"])["can_void"]
    owner_view = await page(client, headers, visit.id)
    assert next(row for row in owner_view["samples"] if row["id"] == serum["id"])["can_void"]
    refused = await client.post(
        f"/api/health/test-results/samples/{serum['id']}/void",
        json={"reason": "Wrong tube"},
        headers=vet,
    )
    assert refused.status_code == 403
    await void_sample(client, headers, serum["id"], "The tube held doe A's blood")
    (again,) = await _pending(batch_id, "quarantine_resample", does[1])
    assert again.title_args["kind"] == "SERUM"
    assert again.title_args["tests"] == ["RBPT"]
    assert again.title_args["optional"] == ["JOHNES_ELISA"]
    assert again.title_args["not_before"] == day30.isoformat()
    assert again.due_date == next_day
    accepted = await _serum(client, headers, again.id, does[1], next_day, tests=["RBPT"])
    assert accepted["task_status"] == "DONE"


# ---------------------------------------------------------------------------
# RB-32 to RB-35: validation
# ---------------------------------------------------------------------------
async def test_rb32_rb33_rb34_rb35_validation_of_scores_findings_frozen_and_the_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-32: a goat scored twice: 422. RB-33: a swollen testicle on a female:
    422 naming her, nothing written. RB-34: keep-frozen by a vet: 403; by the
    owner: accepted, and the release never waits for that PCR. RB-35: an
    arrival check without task_id closes the batch's arrival duty."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    female = await client.post(
        f"/api/quarantine/batches/{batch_id}/arrival-inspection",
        json={
            "inspected_on": BOUGHT.isoformat(),
            "footbath_done": True,
            "sexes_apart": True,
            "goats": [goat_row(does[0], findings=["ORCHITIS"]), goat_row(does[1])],
        },
        headers=headers,
    )
    assert female.status_code == 422 and "male" in female.text
    assert await investigations_of(does[0]) == []
    await arrival(client, headers, batch_id, [goat_row(doe) for doe in does], on=BOUGHT)
    arrival_duty = await step(batch_id, "quarantine_arrival_inspection", status=None)
    assert arrival_duty.status == "DONE"
    vet, _vet_id = await worker_headers(client, headers, "VET", "repair-vet2@farm.in")
    dung = await step(batch_id, "quarantine_dung_sample")
    frozen = await client.post(
        SAMPLES,
        json={
            "task_id": dung.id,
            "sampled_on": BOUGHT.isoformat(),
            "rows": [{"animal_id": does[0], "kind": "JOHNES_FAECES", "stored_frozen": True}],
        },
        headers=vet,
    )
    assert frozen.status_code == 403
    await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": does[0], "kind": "JOHNES_FAECES", "stored_frozen": True}],
        on=BOUGHT,
    )
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    twice = await client.post(
        SAMPLES,
        json={
            "task_id": visit.id,
            "sampled_on": DAY30.isoformat(),
            "rows": [{"animal_id": does[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
            "sexes_apart": True,
            "scores": [
                {"animal_id": does[0], "famacha": 2, "bcs": "3.0"},
                {"animal_id": does[0], "famacha": 3, "bcs": "2.5"},
            ],
        },
        headers=headers,
    )
    assert twice.status_code == 422


# ---------------------------------------------------------------------------
# RB-36, RB-50: the arrival check's void (D8, IR11)
# ---------------------------------------------------------------------------
async def test_rb36_rb50_voiding_the_arrival_check_restores_age_and_weights(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-36, RB-50: the check typed a doe 2 months old and 95 kg (a 9.5 kg
    stub, confirmed); its void restores her estimated birth date and clears
    her own-age stamp, deletes the check's weight records (her stub weight
    stays), sends the arrival duty back with the note, and a corrected check
    sets her own age and weight again."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=20, avg_weight_kg=9.5
    )
    (doe,) = does
    async with get_sessionmaker()() as db:
        from app.models import Animal

        stub = await db.get(Animal, doe)
        assert stub is not None
        stub_dob = stub.estimated_dob
    checked = await arrival(
        client,
        headers,
        batch_id,
        [goat_row(doe, age_months="2", weight_kg="95", weight_confirmed=True)],
        on=BOUGHT,
    )
    inspection_id = checked["inspection"]["id"]
    voided = await client.post(
        f"/api/quarantine/inspections/{inspection_id}/void",
        json={"reason": "Wrong goat's row"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    async with get_sessionmaker()() as db:
        from app.models import Animal

        goat = await db.get(Animal, doe)
        assert goat is not None
        assert goat.estimated_dob == stub_dob and goat.own_age_recorded_on is None
        weights = list(
            (
                await db.execute(
                    select(WeightRecord.weight_kg).where(WeightRecord.animal_id == doe)
                )
            ).scalars()
        )
    assert weights == [9.5]
    duty = await step(batch_id, "quarantine_arrival_inspection")
    assert duty.verification_note == "The arrival check was voided: record it again"
    view = await client.get(f"/api/quarantine/batches/{batch_id}", headers=headers)
    assert view.json()["inspections"] == []
    await arrival(
        client, headers, batch_id, [goat_row(doe, age_months="20", weight_kg="9.8")], on=BOUGHT
    )
    async with get_sessionmaker()() as db:
        from app.models import Animal

        goat = await db.get(Animal, doe)
        assert goat is not None and goat.own_age_recorded_on == BOUGHT


# ---------------------------------------------------------------------------
# RB-37, RB-61, RB-81, RB-89: lawful slaughter and the scan review (IR13)
# ---------------------------------------------------------------------------
async def _bar(animal_id: int, farm_id: int, reason: str) -> None:
    from app.models import AnimalBreedingBar
    from app.models.quarantine_results import SLAUGHTER_ONLY_BARS

    async with get_sessionmaker()() as db:
        db.add(
            AnimalBreedingBar(
                farm_id=farm_id,
                animal_id=animal_id,
                reason=reason,
                slaughter_only=reason in SLAUGHTER_ONLY_BARS,
                placed_on=BOUGHT,
            )
        )
        await db.commit()


async def test_rb37_rb89_known_pregnancy_and_kids_refuse_slaughter(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-37: a slaughter-only doe visibly late-pregnant at arrival: CULLED
    refused PREGNANT whatever the reference; a nursing doe: KID_UNDER_3_MONTHS
    until arrival + 3 months. RB-89: her day-30 OPEN scan books the vet's
    scan review (OPEN_BUT_ARRIVAL_LATE_PREGNANT) and lifts the flag."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    heavy, nursing = does
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(heavy, visibly_late_pregnant=True), goat_row(nursing, nursing_count=1)],
        on=BOUGHT,
    )
    for doe in does:
        await _bar(doe, farm_id, "JOHNES_POSITIVE")
    cull = {
        "new_status": "CULLED",
        "cull_destination": "LICENSED_SLAUGHTERHOUSE",
        "removal_reference": "DVO letter 9/2027",
    }
    pin(monkeypatch, day_of(BOUGHT, 10))
    refused = await client.post(f"/api/animals/{heavy}/status", json=cull, headers=headers)
    assert refused.status_code == 409 and refused.json()["params"]["problem"] == "PREGNANT"
    kid = await client.post(f"/api/animals/{nursing}/status", json=cull, headers=headers)
    assert kid.status_code == 409 and kid.json()["params"]["problem"] == "KID_UNDER_3_MONTHS"
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    await samples(
        client,
        headers,
        visit.id,
        [
            {
                "animal_id": heavy,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        ],
        on=DAY30,
        sexes_apart=True,
    )
    (review,) = [
        task for task in await duties(farm_id, "quarantine_scan_review") if task.animal_id == heavy
    ]
    assert review.title_args["problem"] == "OPEN_BUT_ARRIVAL_LATE_PREGNANT"
    lifted = await client.post(f"/api/animals/{heavy}/status", json=cull, headers=headers)
    assert lifted.status_code == 200, lifted.text
    later = pin(monkeypatch, BOUGHT + timedelta(days=93))
    del later
    nursed = await client.post(f"/api/animals/{nursing}/status", json=cull, headers=headers)
    assert nursed.status_code == 200, nursed.text


async def test_rb61_rb81_own_age_and_unknown_facts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-61 (r. 3(2)(iii)): a 2-month kid with a slaughter-only bar: CULLED
    refused OWN_AGE_UNDER_3_MONTHS, a put-down needs the order's reference.
    RB-81: a never-scanned bought doe within 213 days: CULLED needs the
    vet's certificate (the reference): with it, accepted."""
    headers, farm_id = await farm(client)
    batch_id, kids = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    young = kids[0]
    await set_goat(young, estimated_dob=BOUGHT - timedelta(days=60), own_age_recorded_on=BOUGHT)
    await _bar(young, farm_id, "JOHNES_REACTOR")
    cull = {
        "new_status": "CULLED",
        "cull_destination": "LICENSED_SLAUGHTERHOUSE",
        "removal_reference": "DVO letter 1/2027",
    }
    pin(monkeypatch, day_of(BOUGHT, 5))
    refused = await client.post(f"/api/animals/{young}/status", json=cull, headers=headers)
    assert refused.status_code == 409
    assert refused.json()["params"]["problem"] == "OWN_AGE_UNDER_3_MONTHS"
    put_down = await client.post(
        f"/api/animals/{young}/status",
        json={"new_status": "DEAD", "mortality_cause_code": "PUT_DOWN"},
        headers=headers,
    )
    assert put_down.status_code == 409
    assert put_down.json()["params"]["problem"] == "PUT_DOWN_OWN_AGE_UNDER_3_MONTHS"
    ordered = await client.post(
        f"/api/animals/{young}/status",
        json={
            "new_status": "DEAD",
            "mortality_cause_code": "PUT_DOWN",
            "removal_reference": "Vet order 3",
        },
        headers=headers,
    )
    assert ordered.status_code == 200, ordered.text
    _does_batch, does = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24
    )
    await _bar(does[0], farm_id, "JOHNES_POSITIVE")
    pin(monkeypatch, day_of(BOUGHT, 50))
    certified = await client.post(f"/api/animals/{does[0]}/status", json=cull, headers=headers)
    assert certified.status_code == 200, certified.text
    del batch_id


# ---------------------------------------------------------------------------
# RB-48: the herd duty twin (IR21)
# ---------------------------------------------------------------------------
async def test_rb48_a_released_goats_johnes_pair_and_confirm_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-48 (a): a released goat's ELISA+ PCR- retest pair: the herd duty
    asks dung for the PCR and blood for the ELISA, the pair's results are
    accepted, and PCR negative with ELISA positive places JOHNES_REACTOR.
    (b): a released kept sire's reactor RBPT: the herd confirm duty carries
    investigation_id, ask_key and not_before."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    (goat,) = goats
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            {"animal_id": goat, "kind": "JOHNES_FAECES", "stored_frozen": True},
        ],
        on=BOUGHT,
    )
    faeces = next(row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES")
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    out = await samples(
        client,
        headers,
        visit.id,
        [
            {
                "animal_id": goat,
                "kind": "SERUM",
                "tests": ["RBPT", "JOHNES_ELISA"],
                "stored_frozen": True,
                "results": [lab("RBPT", "NEGATIVE")],
            },
            {
                "animal_id": goat,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            },
        ],
        on=DAY30,
        sexes_apart=True,
    )
    serum = next(row["id"] for row in out["samples"] if row["kind"] == "SERUM")
    await set_goat(goat, current_bucket="FOUNDATION")
    later = pin(monkeypatch, day_of(BOUGHT, 70))
    await results(client, headers, faeces, [lab("JOHNES_PCR", "NEGATIVE")])
    await results(client, headers, serum, [lab("JOHNES_ELISA", "POSITIVE")])
    (duty,) = await duties(farm_id, "herd_test_sample")
    assert duty.title_args["ask_key"] == "quarantine_johnes_retest"
    view = await page(client, headers, duty.id)
    assert sorted(ask["kind"] for ask in view["asks"]) == ["JOHNES_FAECES", "SERUM"]
    pair = await samples(
        client,
        headers,
        duty.id,
        [
            {
                "animal_id": goat,
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            },
            {"animal_id": goat, "kind": "SERUM", "results": [lab("JOHNES_ELISA", "POSITIVE")]},
        ],
        on=later,
    )
    assert pair["task_status"] == "DONE"
    assert [bar.reason for bar in await bars_of(goat) if bar.voided_at is None] == [
        "JOHNES_REACTOR"
    ]
    # (b) A released kept sire's reactor RBPT.
    _batch, males = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=14
    )
    await set_goat(males[0], current_bucket="FOUNDATION")
    pin(monkeypatch, later)
    kept = await client.patch(
        f"/api/animals/{males[0]}", json={"retain_as_sire": True}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    (sire_duty,) = [t for t in await duties(farm_id, "herd_test_sample") if t.animal_id == males[0]]
    sampled = await samples(
        client, headers, sire_duty.id, [{"animal_id": males[0], "kind": "SERUM"}], on=later
    )
    await results(client, headers, sampled["samples"][0]["id"], [lab("RBPT", "POSITIVE")])
    (case,) = await investigations_of(males[0])
    (confirm,) = [
        t
        for t in await duties(farm_id, "herd_test_sample")
        if t.animal_id == males[0]
        and t.title_args.get("ask_key") == "quarantine_brucellosis_confirm"
    ]
    assert confirm.title_args["investigation_id"] == case.id
    assert confirm.title_args["not_before"] == later.isoformat()


# ---------------------------------------------------------------------------
# RB-69: the day-30 visit's void (D8)
# ---------------------------------------------------------------------------
async def test_rb69_voiding_the_day30_visit_stops_its_certification(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-69: a transrectal OPEN scan with the sexes apart certifies a doe;
    the owner voids the visit's record: she is no longer certified and the
    visit is asked again (repair 5, V14: its question is unanswered; it used to
    stay DONE); a vet on a later day gets 403."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    await arrival(client, headers, batch_id, [goat_row(does[0])], on=BOUGHT)
    vet, _vet_id = await worker_headers(client, headers, "VET", "repair-vet3@farm.in")
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    await samples(
        client,
        vet,
        visit.id,
        [
            {"animal_id": does[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
            {
                "animal_id": does[0],
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            },
        ],
        on=DAY30,
        sexes_apart=True,
    )
    from app.services.test_results import certifying_open_scans

    async with get_sessionmaker()() as db:
        assert await certifying_open_scans(db, farm_id, does) == {does[0]: [DAY30]}
    view = await client.get(f"/api/quarantine/batches/{batch_id}", headers=headers)
    record = next(row for row in view.json()["inspections"] if row["kind"] == "VET_VISIT")
    pin(monkeypatch, day_of(BOUGHT, 31))
    refused = await client.post(
        f"/api/quarantine/inspections/{record['id']}/void",
        json={"reason": "Mistaken yes"},
        headers=vet,
    )
    assert refused.status_code == 403
    voided = await client.post(
        f"/api/quarantine/inspections/{record['id']}/void",
        json={"reason": "Mistaken yes"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    async with get_sessionmaker()() as db:
        assert await certifying_open_scans(db, farm_id, does) == {}
    assert (await task_by_id(visit.id)).status == "PENDING"


async def test_rb12_a_scan_certifies_only_from_quarantine_day_30(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-12 (the purchase clause's own floor): a transrectal OPEN scan on
    purchase + 5 with both sexes-apart answers never certifies; the same on
    purchase + 29 does."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    await arrival(client, headers, batch_id, [goat_row(does[0])], on=BOUGHT)
    visit = await step(batch_id, "quarantine_vet_visit")
    from app.models import AnimalTestResult, QuarantineInspection
    from app.services.test_results import certifying_open_scans

    async with get_sessionmaker()() as db:
        owner = (
            await db.execute(text("SELECT owner_id FROM farms WHERE id = :id"), {"id": farm_id})
        ).scalar_one()
        for on in (day_of(BOUGHT, 6), day_of(BOUGHT, 30)):
            db.add(
                QuarantineInspection(
                    farm_id=farm_id,
                    purchase_batch_id=batch_id,
                    task_id=visit.id,
                    kind="VET_VISIT",
                    inspected_on=on,
                    sexes_apart=True,
                    recorded_by_id=owner,
                )
            )
        early = AnimalTestSample(
            farm_id=farm_id,
            animal_id=does[0],
            purchase_batch_id=batch_id,
            kind="PREGNANCY_SCAN",
            sampled_on=day_of(BOUGHT, 6),
            tests_requested=["PREGNANCY_SCAN"],
            recorded_by_id=owner,
        )
        db.add(early)
        await db.flush()
        db.add(
            AnimalTestResult(
                farm_id=farm_id,
                sample_id=early.id,
                test="PREGNANCY_SCAN",
                result="OPEN",
                scan_route="TRANSRECTAL",
                resulted_on=day_of(BOUGHT, 6),
                recorded_by_id=owner,
            )
        )
        await db.commit()
        assert await certifying_open_scans(db, farm_id, does) == {}
        on_day30 = AnimalTestSample(
            farm_id=farm_id,
            animal_id=does[0],
            purchase_batch_id=batch_id,
            kind="PREGNANCY_SCAN",
            sampled_on=day_of(BOUGHT, 30),
            tests_requested=["PREGNANCY_SCAN"],
            recorded_by_id=owner,
        )
        db.add(on_day30)
        await db.flush()
        db.add(
            AnimalTestResult(
                farm_id=farm_id,
                sample_id=on_day30.id,
                test="PREGNANCY_SCAN",
                result="OPEN",
                scan_route="TRANSRECTAL",
                resulted_on=day_of(BOUGHT, 30),
                recorded_by_id=owner,
            )
        )
        await db.commit()
        assert await certifying_open_scans(db, farm_id, does) == {does[0]: [day_of(BOUGHT, 30)]}


async def test_rb40_a_male_kept_as_sire_in_a_visitless_batch_gets_his_rbpt_from_day_30(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-40 (the reviewer's probe; R39, R44): an all-male fattening batch
    has no day-30 visit; a male set retain_as_sire on day 10 gets an RBPT
    step on day 30 (not before day 30), and is refused as a sire until a
    negative RBPT is on file."""
    headers, _farm_id = await farm(client)
    batch_id, males = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=12
    )
    pin(monkeypatch, day_of(BOUGHT, 10))
    kept = await client.patch(
        f"/api/animals/{males[0]}", json={"retain_as_sire": True}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    (rbpt,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    assert rbpt.title_args["animal_ids"] == [males[0]]
    assert rbpt.due_date == DAY30 and rbpt.title_args["not_before"] == DAY30.isoformat()
    early = await client.post(
        SAMPLES,
        json={
            "task_id": rbpt.id,
            "sampled_on": day_of(BOUGHT, 10).isoformat(),
            "rows": [{"animal_id": males[0], "kind": "SERUM"}],
        },
        headers=headers,
    )
    assert early.status_code == 422 and early.json()["reason"] == "SAMPLE_NOT_DUE"
    async with get_sessionmaker()() as db:
        from app.models import Animal
        from app.services.bars import breeding_refusal

        male = await db.get(Animal, males[0])
        assert male is not None
        assert await breeding_refusal(db, male) == "SIRE_RBPT_REQUIRED"
    pin(monkeypatch, DAY30)
    await _serum(client, headers, rbpt.id, males[0], DAY30, lab("RBPT", "NEGATIVE"))
    async with get_sessionmaker()() as db:
        from app.models import Animal
        from app.services.bars import breeding_refusal

        male = await db.get(Animal, males[0])
        assert male is not None
        assert await breeding_refusal(db, male) is None


async def test_rb11_the_day30_visit_and_a_rescan_are_refused_before_their_floor(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-11 (the reviewer's early-visit probe): the day-30 visit sampled on
    day 6 is refused SAMPLE_NOT_DUE (the page publishes the floor); a re-scan
    is refused before the not-sure scan + 14 and accepted on it."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    visit = await step(batch_id, "quarantine_vet_visit")
    view = await page(client, headers, visit.id)
    assert {ask["not_before"] for ask in view["asks"]} == {DAY30.isoformat()}
    pin(monkeypatch, day_of(BOUGHT, 6))
    early = await client.post(
        SAMPLES,
        json={
            "task_id": visit.id,
            "sampled_on": day_of(BOUGHT, 6).isoformat(),
            "rows": [{"animal_id": does[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
            "sexes_apart": True,
        },
        headers=headers,
    )
    assert early.status_code == 422, early.text
    assert early.json()["params"]["from"] == DAY30.isoformat()
    pin(monkeypatch, DAY30)
    await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": does[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
            {
                "animal_id": does[0],
                "kind": "PREGNANCY_SCAN",
                "results": [{"test": "PREGNANCY_SCAN", "result": "NOT_SURE"}],
            },
        ],
        on=DAY30,
        sexes_apart=True,
    )
    (rescan,) = await goat_steps(batch_id, "quarantine_rescan")
    assert rescan.due_date == DAY30 + timedelta(days=14)
    pin(monkeypatch, DAY30 + timedelta(days=10))
    refused = await client.post(
        SAMPLES,
        json={
            "task_id": rescan.id,
            "sampled_on": (DAY30 + timedelta(days=10)).isoformat(),
            "rows": [{"animal_id": does[0], "kind": "PREGNANCY_SCAN"}],
        },
        headers=headers,
    )
    assert refused.status_code == 422 and refused.json()["reason"] == "SAMPLE_NOT_DUE"
