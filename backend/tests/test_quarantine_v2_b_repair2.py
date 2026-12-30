"""quarantine-v2 round B, repair 2: the six blocking items of verification
round 2, each through the API on pinned business days.

* R40 (1)-(3), R35: a goat whose brucellosis case is open is never sold live
  (out of quarantine or from the herd pens); she leaves only to a licensed
  slaughterhouse with the reference, or put down. The meat-only sale out of
  quarantine (EGGS_AFTER_REDRENCH) also waits for her own brucellosis
  serology at the lab, a brucellosis test still asked of her, and a case open
  on a goat of her arrival group while she is in the brucellosis cohort (R40
  (2): 'until then the cohort's females 6m+ and breeding males stay held';
  R40 (4): the cohort retest after the reactor left).
* D4, R18 (2): the count story reads every same-farm batch bought that day,
  whether or not a goat of it is still in the ward (a batch that emptied
  keeps re-drenching its arrival group and keeps the meat-only bar of a goat
  of the other batch).
* IR8: a count ask closed by the counts form, or a Done after part of the
  form, is no decision about a goat with no sample through it; only a
  person's skip is.
* IR2, IR16: a worm count entered once she left the ward still places her
  meat-only bar.
* R2 (1), P2 (3): a re-take once cool is only for a hot goat breathing fast
  with no other sign.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import HealthEvent, PurchaseBatch
from app.services.quarantine_plan import ensure_catch_ups

from .quarantine_v2_b_helpers import (
    ARRIVAL,
    bars_of,
    buy_on,
    complete,
    count,
    duties,
    goat_row,
    investigations_of,
    lab,
    results,
    sample_of,
    samples,
    task_by_id,
)
from .quarantine_v2_helpers import (
    day_of,
    drench_all,
    farm,
    goat_steps,
    pin,
    record_reviewed,
    set_goat,
    step,
    steps,
    sweep,
)
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)
DAY4 = day_of(BOUGHT, 4)
DAY18 = day_of(BOUGHT, 18)
DAY30 = day_of(BOUGHT, 30)


def _open_scan() -> dict[str, object]:
    return {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}


async def _counts(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    epg: dict[int, int],
    *,
    on: date = DAY18,
    key: str = "quarantine_dung_counts",
) -> dict[str, Any]:
    """A counts form of the batch's ``key`` step: each goat's count."""
    pin(monkeypatch, on)
    if key == "quarantine_dung_counts":
        task = await step(batch_id, key)
    else:
        (task,) = [
            item
            for item in await goat_steps(batch_id, key)
            if set(epg) <= set((item.title_args or {}).get("animal_ids", []))
        ]
    rows = [
        {"animal_id": goat, "kind": "FEC", "results": [count(value)]} for goat, value in epg.items()
    ]
    return await samples(client, headers, task.id, rows, on=on)


async def _redrench(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch, batch_id: int
) -> date:
    """The batch's re-drench recorded on its due day (its reviewed goats)."""
    (redrench,) = [t for t in await steps(batch_id) if t.title_key == "quarantine_redrench"]
    pin(monkeypatch, redrench.due_date)
    recorded = await record_reviewed(client, headers, batch_id, redrench, on=redrench.due_date)
    assert recorded.status_code == 201, recorded.text
    return redrench.due_date


async def _visit(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    rbpt: dict[int, str | None],
) -> dict[str, Any]:
    """The day-30 vet visit: each doe's RBPT (None: still at the lab) and an
    OPEN transrectal scan, the sexes apart."""
    pin(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    rows: list[dict[str, object]] = []
    for goat, outcome in rbpt.items():
        serum: dict[str, object] = {"animal_id": goat, "kind": "SERUM", "tests": ["RBPT"]}
        if outcome is not None:
            serum["results"] = [lab("RBPT", outcome)]
        rows.append(serum)
        rows.append({"animal_id": goat, "kind": "PREGNANCY_SCAN", "results": [_open_scan()]})
    return await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)


async def _meat_only_doe(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    rbpt: dict[int, str | None] | None = None,
) -> tuple[int, list[int], dict[str, Any]]:
    """Two 24-month does: doe 0's day-18 count (150 EPG) re-drenches the
    batch; the day-30 visit (``rbpt`` by doe index, default both NEGATIVE);
    doe 0's count after the re-drench (50 EPG) makes her meat only. Returns
    (batch, does, the visit's samples form answer)."""
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await _counts(client, headers, monkeypatch, batch_id, {does[0]: 150, does[1]: 0})
    await _redrench(client, headers, monkeypatch, batch_id)
    outcomes = rbpt or {0: "NEGATIVE", 1: "NEGATIVE"}
    visit = await _visit(
        client, headers, monkeypatch, batch_id, {does[i]: outcomes[i] for i in (0, 1)}
    )
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    await _counts(
        client,
        headers,
        monkeypatch,
        batch_id,
        {does[0]: 50, does[1]: 0},
        on=after.due_date,
        key="quarantine_redrench_counts",
    )
    assert [bar.reason for bar in await bars_of(does[0]) if bar.voided_at is None] == [
        "EGGS_AFTER_REDRENCH"
    ]
    return batch_id, does, visit


async def _sale_day(does: list[int]) -> date:
    """Past the batch's day 45 and every withdrawal of its goats."""
    async with get_sessionmaker()() as db:
        held = (
            await db.execute(
                select(func.max(HealthEvent.withdrawal_until)).where(
                    HealthEvent.animal_id.in_(does)
                )
            )
        ).scalar_one()
    return max(day_of(BOUGHT, 50), (held or day_of(BOUGHT, 50)) + timedelta(days=1))


async def _status(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, **body: object
) -> httpx.Response:
    return await client.post(f"/api/animals/{animal_id}/status", json=body, headers=headers)


def _refused(response: httpx.Response, problem: str) -> None:
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["reason"] == "SLAUGHTER_ONLY", body
    assert body["params"]["problem"] == problem, body


_METER = {"sale_price": 8000, "removal_reference": "Vet cert 4/2027"}
_TO_SLAUGHTER = {
    "new_status": "CULLED",
    "cull_destination": "LICENSED_SLAUGHTERHOUSE",
    "removal_reference": "DVO letter 12/2027",
}


# ---------------------------------------------------------------------------
# R40, R35: an open brucellosis case is never sold live
# ---------------------------------------------------------------------------
async def test_a_meat_only_reactor_with_an_open_case_is_never_sold_live(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's probe: doe 0 is meat only (eggs after the re-drench)
    and an RBPT reactor whose iELISA or CFT confirmation is not in. After day
    45 and the withdrawal, her live sale is refused (INVESTIGATION_OPEN, the
    vet's certificate notwithstanding); a cull needs the licensed
    slaughterhouse and its reference, and then leaves."""
    headers, _farm_id = await farm(client)
    _batch_id, does, _visit_out = await _meat_only_doe(
        client, headers, monkeypatch, rbpt={0: "POSITIVE", 1: "NEGATIVE"}
    )
    assert [row.status for row in await investigations_of(does[0]) if row.voided_at is None] == [
        "OPEN"
    ]
    pin(monkeypatch, await _sale_day(does))
    sold = await _status(client, headers, does[0], new_status="SOLD", **_METER)
    _refused(sold, "INVESTIGATION_OPEN")
    assert sold.json()["params"]["bar"] == "INVESTIGATION_OPEN"
    assert sold.json()["params"]["tag"]
    plain_cull = await _status(client, headers, does[0], new_status="CULLED")
    _refused(plain_cull, "DESTINATION_REQUIRED")
    culled = await _status(client, headers, does[0], **_TO_SLAUGHTER)
    assert culled.status_code == 200, culled.text
    assert [row.status for row in await investigations_of(does[0]) if row.voided_at is None] == [
        "LEFT_HERD"
    ]


async def test_a_released_goat_with_an_open_case_is_never_sold_live(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every SOLD: a released buck kept as a sire whose herd RBPT reacts is
    under investigation; his live sale is refused, the put-down on the vet's
    order is accepted."""
    headers, farm_id = await farm(client)
    _batch, (buck,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=14
    )
    await set_goat(buck, current_bucket="FOUNDATION")
    later = pin(monkeypatch, day_of(BOUGHT, 70))
    kept = await client.patch(
        f"/api/animals/{buck}", json={"retain_as_sire": True}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    (duty,) = [task for task in await duties(farm_id, "herd_test_sample") if task.animal_id == buck]
    taken = await samples(
        client, headers, duty.id, [{"animal_id": buck, "kind": "SERUM"}], on=later
    )
    await results(client, headers, taken["samples"][0]["id"], [lab("RBPT", "POSITIVE")])
    sold = await _status(client, headers, buck, new_status="SOLD", sale_price=9000)
    _refused(sold, "INVESTIGATION_OPEN")
    put_down = await _status(
        client,
        headers,
        buck,
        new_status="DEAD",
        mortality_cause_code="PUT_DOWN",
        removal_reference="Vet order 5",
    )
    assert put_down.status_code == 200, put_down.text


async def test_the_meat_only_sale_waits_for_her_own_serology_at_the_lab(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doe 0's day-30 RBPT is still at the lab: her meat sale waits
    (BRUCELLOSIS_PENDING); once it is in and negative, she is sold."""
    headers, _farm_id = await farm(client)
    _batch_id, does, visit = await _meat_only_doe(
        client, headers, monkeypatch, rbpt={0: None, 1: "NEGATIVE"}
    )
    pin(monkeypatch, await _sale_day(does))
    waiting = await _status(client, headers, does[0], new_status="SOLD", **_METER)
    _refused(waiting, "BRUCELLOSIS_PENDING")
    serum = sample_of(visit, does[0], "SERUM")
    await results(client, headers, serum["id"], [lab("RBPT", "NEGATIVE")])
    sold = await _status(client, headers, does[0], new_status="SOLD", **_METER)
    assert sold.status_code == 200, sold.text


async def test_the_meat_only_sale_waits_for_her_groups_brucellosis_case_and_retest(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40 (2) and (4): doe 1 is an RBPT reactor; doe 0 (meat only, in the
    brucellosis cohort) is held with the cohort while doe 1's case is open,
    and after doe 1 left until her cohort retest 30 days later is negative."""
    headers, _farm_id = await farm(client)
    batch_id, does, _visit_out = await _meat_only_doe(
        client, headers, monkeypatch, rbpt={0: "NEGATIVE", 1: "POSITIVE"}
    )
    sale_day = pin(monkeypatch, await _sale_day(does))
    held = await _status(client, headers, does[0], new_status="SOLD", **_METER)
    _refused(held, "BRUCELLOSIS_PENDING")
    gone = await _status(
        client,
        headers,
        does[1],
        new_status="DEAD",
        mortality_cause_code="PUT_DOWN",
        removal_reference="Vet order 9",
    )
    assert gone.status_code == 200, gone.text
    (retest,) = await goat_steps(batch_id, "quarantine_brucellosis_retest")
    assert retest.title_args["animal_ids"] == [does[0]]
    assert retest.due_date == sale_day + timedelta(days=30)
    still = await _status(client, headers, does[0], new_status="SOLD", **_METER)
    _refused(still, "BRUCELLOSIS_PENDING")
    pin(monkeypatch, retest.due_date)
    await samples(
        client,
        headers,
        retest.id,
        [{"animal_id": does[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
        on=retest.due_date,
    )
    sold = await _status(client, headers, does[0], new_status="SOLD", **_METER)
    assert sold.status_code == 200, sold.text


async def test_a_meat_male_outside_the_cohort_is_sold_while_a_doe_of_his_group_is_tested(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40 (4) 'Meat males and females under 6 months are released on time':
    a meat-only fattening male is no brucellosis cohort member, so a doe's
    open case in his arrival group does not hold his meat sale."""
    headers, _farm_id = await farm(client)
    male_batch, males = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=10
    )
    doe_batch, (doe,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24
    )
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, male_batch, DAY4)
    await drench_all(client, headers, doe_batch, DAY4)
    await _counts(client, headers, monkeypatch, male_batch, {males[0]: 150, males[1]: 0})
    await _counts(client, headers, monkeypatch, doe_batch, {doe: 0})
    await _redrench(client, headers, monkeypatch, male_batch)
    await _redrench(client, headers, monkeypatch, doe_batch)
    await _visit(client, headers, monkeypatch, doe_batch, {doe: "POSITIVE"})
    (after,) = await goat_steps(male_batch, "quarantine_redrench_counts")
    await _counts(
        client,
        headers,
        monkeypatch,
        male_batch,
        {males[0]: 50, males[1]: 0},
        on=after.due_date,
        key="quarantine_redrench_counts",
    )
    assert [bar.reason for bar in await bars_of(males[0])] == ["EGGS_AFTER_REDRENCH"]
    pin(monkeypatch, await _sale_day([*males, doe]))
    sold = await _status(client, headers, males[0], new_status="SOLD", **_METER)
    assert sold.status_code == 200, sold.text


# ---------------------------------------------------------------------------
# D4: the count story keeps every same-day batch
# ---------------------------------------------------------------------------
async def test_the_other_batchs_redrench_survives_the_failing_goats_death(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's probe: X (a one-goat batch) fails his day-18 count; B2's
    does pass theirs; X dies on day 20. B2's re-drench (the arrival group's)
    stays PENDING, naming X's count as its cause."""
    headers, _farm_id = await farm(client)
    b1, (x,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    b2, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, b1, DAY4)
    await drench_all(client, headers, b2, DAY4)
    found = await _counts(client, headers, monkeypatch, b1, {x: 300})
    await _counts(client, headers, monkeypatch, b2, {does[0]: 0, does[1]: 0})
    (theirs,) = [t for t in await steps(b2) if t.title_key == "quarantine_redrench"]
    cause = f"result:{sample_of(found, x, 'FEC')['results'][0]['id']}"
    assert theirs.status == "PENDING" and theirs.title_args["sources"] == [cause]
    pin(monkeypatch, day_of(BOUGHT, 20))
    dead = await _status(client, headers, x, new_status="DEAD", mortality_cause_code="UNKNOWN")
    assert dead.status_code == 200, dead.text
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, b2)
        assert batch is not None
        await ensure_catch_ups(db, batch, business_day=day_of(BOUGHT, 20))
        await db.commit()
    again = await task_by_id(theirs.id)
    assert again.status == "PENDING", (again.status, again.skip_reason)
    assert again.title_args["sources"] == [cause]
    assert again.title_args["trigger_on"] == day_of(BOUGHT, 19).isoformat()


async def test_releasing_the_other_batch_keeps_her_meat_only_bar(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's probe: both same-day batches are re-drenched (X's
    day-18 count failed); Y (B2) still shows eggs after the re-drench, so she
    is meat only. X's batch leaving the ward (its release) neither voids her
    bar nor books her another drench."""
    headers, _farm_id = await farm(client)
    b1, (x,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    b2, (y, z) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, b1, DAY4)
    await drench_all(client, headers, b2, DAY4)
    await _counts(client, headers, monkeypatch, b1, {x: 300})
    await _counts(client, headers, monkeypatch, b2, {y: 0, z: 0})
    await _redrench(client, headers, monkeypatch, b1)
    await _redrench(client, headers, monkeypatch, b2)
    for batch_id, epg in ((b1, {x: 0}), (b2, {y: 50, z: 0})):
        (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
        await _counts(
            client,
            headers,
            monkeypatch,
            batch_id,
            epg,
            on=after.due_date,
            key="quarantine_redrench_counts",
        )
    (bar,) = [item for item in await bars_of(y) if item.voided_at is None]
    assert bar.reason == "EGGS_AFTER_REDRENCH"
    release_day = pin(monkeypatch, day_of(BOUGHT, 45))
    await set_goat(x, current_bucket="FOUNDATION")
    async with get_sessionmaker()() as db:
        batch = await db.get(PurchaseBatch, b2)
        assert batch is not None
        await ensure_catch_ups(db, batch, business_day=release_day)
        await db.commit()
    assert [(item.id, item.voided_at) for item in await bars_of(y)] == [(bar.id, None)]
    assert not [
        task
        for task in await goat_steps(b2, "quarantine_drench_catch_up")
        if y in (task.title_args or {}).get("animal_ids", [])
    ]


# ---------------------------------------------------------------------------
# IR8: only a person's skip stands in for a goat's own count
# ---------------------------------------------------------------------------
async def test_a_done_after_part_of_the_counts_form_still_owes_the_uncounted_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A is counted on the day-18 form and a person then taps Done on the
    step without B's count: no one decided against B's own count (OD-9), so
    she is owed a count catch-up; the owner's skip of it, with a reason, is
    honoured (no new ask at the same floor)."""
    headers, farm_id = await farm(client)
    batch_id, (a, b) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    taken = await _counts(client, headers, monkeypatch, batch_id, {a: 0})
    assert taken["task_status"] == "PENDING"
    done = await complete(client, headers, taken["task_id"])
    assert done.status_code == 200, done.text
    day19 = day_of(BOUGHT, 19)
    await sweep(monkeypatch, farm_id, day19)
    owed = [
        task
        for task in await goat_steps(batch_id, "quarantine_count_catch_up")
        if b in (task.title_args or {}).get("animal_ids", [])
    ]
    assert [(task.due_date, task.title_args["not_before"]) for task in owed] == [
        (day19, DAY18.isoformat())
    ]
    assert not [
        task
        for task in await goat_steps(batch_id, "quarantine_count_catch_up")
        if a in (task.title_args or {}).get("animal_ids", [])
    ]
    skipped = await client.post(
        f"/api/tasks/{owed[0].id}/skip", json={"reason": "Scouring, no pellets"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 20))
    assert not [
        task
        for task in await goat_steps(batch_id, "quarantine_count_catch_up")
        if b in (task.title_args or {}).get("animal_ids", [])
    ]


async def test_a_bare_done_of_the_day18_step_never_decides_the_counts_after_a_redrench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round B keeps the day-18 step's bare Done: tapped with no count at all,
    it decided the batch's first post-drench counts, so no goat is asked a
    count catch-up. It decided nothing about a count it could not have asked:
    once X's failing count (the other same-day batch) re-drenches B2 on day
    25, B2's does are owed their counts after the re-drench (R35) on day 39."""
    headers, farm_id = await farm(client)
    b1, (x,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    b2, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, b1, DAY4)
    await drench_all(client, headers, b2, DAY4)
    await _counts(client, headers, monkeypatch, b1, {x: 300})
    bare = await complete(client, headers, (await step(b2, "quarantine_dung_counts")).id)
    assert bare.status_code == 200, bare.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 19))
    assert await goat_steps(b2, "quarantine_count_catch_up") == []
    given = await _redrench(client, headers, monkeypatch, b2)
    await sweep(monkeypatch, farm_id, given + timedelta(days=1))
    (after,) = await goat_steps(b2, "quarantine_redrench_counts")
    assert sorted(after.title_args["animal_ids"]) == sorted(does)
    assert after.due_date == given + timedelta(days=14)
    assert after.title_args["after_redrench"] is True


# ---------------------------------------------------------------------------
# IR2, IR16: a count result entered after she left the ward
# ---------------------------------------------------------------------------
async def test_a_count_after_the_redrench_resulted_once_she_left_the_ward_bars_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doe 0's count after the re-drench is sampled on its day; its result
    comes from the lab only after the does left the ward: 400 EPG still makes
    her meat only (EGGS_AFTER_REDRENCH), and a BREEDING move is refused."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await _counts(client, headers, monkeypatch, batch_id, {does[0]: 300, does[1]: 0})
    await _redrench(client, headers, monkeypatch, batch_id)
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    pin(monkeypatch, after.due_date)
    taken = await samples(
        client,
        headers,
        after.id,
        [{"animal_id": goat, "kind": "FEC"} for goat in does],
        on=after.due_date,
    )
    for doe in does:
        await set_goat(doe, current_bucket="FOUNDATION")
    pin(monkeypatch, day_of(BOUGHT, 47))
    await results(client, headers, sample_of(taken, does[0], "FEC")["id"], [count(400)])
    assert [bar.reason for bar in await bars_of(does[0]) if bar.voided_at is None] == [
        "EGGS_AFTER_REDRENCH"
    ]
    moved = await client.post(
        f"/api/animals/{does[0]}/move", json={"to_bucket": "BREEDING"}, headers=headers
    )
    assert moved.status_code == 409 and moved.json()["reason"] == "BREEDING_BARRED"


# ---------------------------------------------------------------------------
# R2 (1): the re-take once cool is only for a hot goat breathing fast alone
# ---------------------------------------------------------------------------
async def test_a_retake_is_refused_for_a_goat_not_breathing_fast_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-take sent for a goat at 40.6 C with no sign, or one breathing fast
    with a cough too, is refused (422 naming the goat); nothing is written.
    Sent alone, each reading counts: the vet within 24 hours and a smear for
    both, with the cough named."""
    headers, farm_id = await farm(client)
    batch_id, (quiet, coughing) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    path = ARRIVAL.format(batch=batch_id)

    def body(rows: list[dict[str, object]]) -> dict[str, object]:
        return {
            "inspected_on": BOUGHT.isoformat(),
            "footbath_done": True,
            "sexes_apart": True,
            "goats": rows,
        }

    quiet_row = goat_row(quiet, temperature_c="40.6")
    cough_row = goat_row(coughing, temperature_c="40.4", hold_signs=["FAST_BREATHING", "COUGH"])
    for rows, tag_of in (
        ([{**quiet_row, "recheck_temperature_c": "39.7"}, cough_row], quiet),
        ([quiet_row, {**cough_row, "recheck_temperature_c": "39.5"}], coughing),
    ):
        refused = await client.post(path, json=body(rows), headers=headers)
        assert refused.status_code == 422, refused.text
        async with get_sessionmaker()() as db:
            from app.models import Animal

            animal = await db.get(Animal, tag_of)
            assert animal is not None
            assert animal.tag_number in refused.json()["detail"]
    assert await duties(farm_id, "quarantine_fever_vet") == []
    saved = await client.post(path, json=body([quiet_row, cough_row]), headers=headers)
    assert saved.status_code == 200, saved.text
    fevers = {task.animal_id: task for task in await duties(farm_id, "quarantine_fever_vet")}
    assert set(fevers) == {quiet, coughing}
    assert fevers[coughing].title_args["signs"] == ["COUGH"]
    (smear,) = await goat_steps(batch_id, "quarantine_blood_smear")
    assert sorted(smear.title_args["animal_ids"]) == sorted([quiet, coughing])


def test_a_retake_discounts_a_fever_only_for_fast_breathing_alone() -> None:
    """counted_fever: the heat-stress exception is exactly 'hot and breathing
    fast, with no other sign' (R2 (1)); a goat with no sign at all, or with
    another sign, keeps her fever whatever a re-take says."""
    from app.services.quarantine_arrival import GoatArrivalInput, counted_fever

    def goat(signs: list[str], retake: str | None) -> GoatArrivalInput:
        return GoatArrivalInput(
            animal_id=1,
            temperature_c=Decimal("40.5"),
            weight_kg=Decimal("24"),
            famacha=2,
            bcs=Decimal("3"),
            recheck_temperature_c=Decimal(retake) if retake is not None else None,
            hold_signs=signs,
        )

    assert counted_fever(goat(["FAST_BREATHING"], "39.6")) is False
    assert counted_fever(goat(["FAST_BREATHING"], "40.1")) is True
    assert counted_fever(goat(["FAST_BREATHING"], None)) is True
    assert counted_fever(goat([], "39.6")) is True
    assert counted_fever(goat(["FAST_BREATHING", "COUGH"], "39.6")) is True
    assert counted_fever(goat(["NASAL_DISCHARGE"], "39.6")) is True
