"""quarantine-v2 round B: samples and results (plan design 8 and 11; R4,
R16-R20, R38; OD-9 per-goat counts; matrix QV-T01..T09).

Through the API on pinned business days: the day-1 pooled dung sample and
its fluke and amphistome eggs, each goat's own day-18 count and the
arrival group's one re-drench, 'no sample today', the result correction by
void, the database's append-only triggers, and the day-30 scans (a
pregnancy recorded from a scan, the owner's duty for a service after the
purchase, the vet's review of an empty scan of a doe recorded pregnant, a
not-sure scan's re-scan, and the open scans that certify).
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import get_engine, get_sessionmaker
from app.models import BreedingRecord
from app.services.test_results import certifying_open_scans

from .quarantine_v2_b_helpers import (
    VOID_RESULT,
    arrival,
    buy_on,
    count,
    duties,
    goat_row,
    lab,
    page,
    results,
    sample_of,
    samples,
)
from .quarantine_v2_helpers import day_of, drench_all, farm, goat_steps, pin, step, steps
from .test_breeding_unrecorded_service import record_pregnancy

BOUGHT = date(2027, 3, 1)


async def _drenched_counts(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
) -> None:
    pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day_of(BOUGHT, 4))


async def test_t01_the_pooled_dung_sample_names_its_goats_and_fluke_eggs_book_the_fluke_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T01: a pooled sample from 10 of 12 goats (the pool ids stored, 9
    refused); Fasciola eggs give the fluke drench on day 18; amphistome eggs
    give a later re-drench oxyclozanide; the day-1 step closes once each
    cohort goat's own Johne's sample is taken too."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=12)
    dung = await step(batch_id, "quarantine_dung_sample")
    view = await page(client, headers, dung.id)
    (pool,) = [ask for ask in view["asks"] if ask["animal_id"] is None]
    assert pool["pool_size"] == 10 and sorted(pool["pool_candidates"]) == goats
    assert {ask["animal_id"] for ask in view["asks"] if ask["kind"] == "JOHNES_FAECES"} == set(
        goats
    )
    await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats[:9]}],
        on=BOUGHT,
        expect=422,
    )
    rows: list[dict[str, object]] = [
        {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats[:10]}
    ]
    out = await samples(client, headers, dung.id, rows, on=BOUGHT)
    assert out["task_status"] == "PENDING"
    pooled = sample_of(out, None, "FEC_POOLED")
    assert pooled["pool_animal_ids"] == sorted(goats[:10])
    johnes = [{"animal_id": goat, "kind": "JOHNES_FAECES", "stored_frozen": True} for goat in goats]
    closed = await samples(client, headers, dung.id, johnes, on=BOUGHT)
    assert closed["task_status"] == "DONE"
    pin(monkeypatch, day_of(BOUGHT, 5))
    await results(
        client,
        headers,
        pooled["id"],
        [count(0, sedimentation_done=True, fasciola_epg=30, amphistome_epg=20, opg=6000)],
    )
    (fluke,) = [
        task for task in await steps(batch_id) if task.title_key == "quarantine_fluke_drench"
    ]
    assert fluke.due_date == day_of(BOUGHT, 18)
    # A positive own count on day 18 re-drenches with oxyclozanide.
    await _drenched_counts(client, headers, monkeypatch, batch_id)
    pin(monkeypatch, day_of(BOUGHT, 18))
    counts = await step(batch_id, "quarantine_dung_counts")
    taken = await samples(
        client,
        headers,
        counts.id,
        [{"animal_id": goat, "kind": "FEC"} for goat in goats],
        on=day_of(BOUGHT, 18),
    )
    await results(client, headers, sample_of(taken, goats[0], "FEC")["id"], [count(50)])
    (redrench,) = [
        task for task in await steps(batch_id) if task.title_key == "quarantine_redrench"
    ]
    assert redrench.due_date == day_of(BOUGHT, 25)
    assert redrench.title_args.get("oxyclozanide") is True


async def test_t02_own_counts_no_sample_today_and_one_re_drench_for_the_arrival_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T02: the day-18 counts close with one goat 'no sample today' (her
    count catch-up tomorrow); strongyle eggs in one goat of the F batch give
    one re-drench to each batch bought that day (the arrival group); Moniezia
    alone gives none; a count with no method is refused."""
    headers, _farm_id = await farm(client)
    batch_f, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3)
    batch_m, _bucks = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await _drenched_counts(client, headers, monkeypatch, batch_f)
    await drench_all(client, headers, batch_m, day_of(BOUGHT, 4))
    day18 = day_of(BOUGHT, 18)
    pin(monkeypatch, day18)
    counts = await step(batch_f, "quarantine_dung_counts")
    view = await page(client, headers, counts.id)
    assert sorted(ask["animal_id"] for ask in view["asks"]) == does
    out = await samples(
        client,
        headers,
        counts.id,
        [
            {"animal_id": does[0], "kind": "FEC", "pot_number": "P1"},
            {"animal_id": does[1], "kind": "FEC", "pot_number": "P2"},
            {"animal_id": does[2], "kind": "FEC", "no_sample_reason": "Gave no dung"},
        ],
        on=day18,
    )
    assert out["task_status"] == "DONE"
    (catch_up,) = await goat_steps(batch_f, "quarantine_count_catch_up")
    assert catch_up.title_args["animal_ids"] == [does[2]]
    assert catch_up.due_date == day18 + timedelta(days=1)
    first = sample_of(out, does[0], "FEC")
    second = sample_of(out, does[1], "FEC")
    await results(
        client,
        headers,
        second["id"],
        [{"test": "FEC", "result": "NEGATIVE", "strongyle_epg": 0}],
        expect=422,
    )
    await results(client, headers, second["id"], [count(0, moniezia_epg=100)])
    assert not [task for task in await steps(batch_f) if task.title_key == "quarantine_redrench"]
    await results(client, headers, first["id"], [count(50)])
    for batch_id in (batch_f, batch_m):
        found = [task for task in await steps(batch_id) if task.title_key == "quarantine_redrench"]
        assert [task.due_date for task in found] == [day_of(BOUGHT, 25)], batch_id


async def test_t03_a_corrected_count_skips_the_re_drench_it_booked_and_takes_a_new_result(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T03 (count half): voiding the positive count skips the re-drench it
    alone booked; the right result goes on the same sample (no new dung
    sample); a second live result for the same test is refused."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    await _drenched_counts(client, headers, monkeypatch, batch_id)
    pin(monkeypatch, day_of(BOUGHT, 18))
    counts = await step(batch_id, "quarantine_dung_counts")
    out = await samples(
        client, headers, counts.id, [{"animal_id": does[0], "kind": "FEC"}], on=day_of(BOUGHT, 18)
    )
    sample_id = out["samples"][0]["id"]
    entered = await results(client, headers, sample_id, [count(100)])
    result_id = entered["sample"]["results"][0]["id"]
    await results(client, headers, sample_id, [count(0)], expect=409)
    voided = await client.post(
        VOID_RESULT.format(result=result_id), json={"reason": "Wrong pot read"}, headers=headers
    )
    assert voided.status_code == 200, voided.text
    redrench = [task for task in await steps(batch_id) if task.title_key == "quarantine_redrench"]
    assert [task.status for task in redrench] == ["SKIPPED"]
    again = await results(client, headers, sample_id, [count(0)])
    assert [row["result"] for row in again["sample"]["results"] if row["voided_at"] is None] == [
        "NEGATIVE"
    ]
    assert len([t for t in await steps(batch_id) if t.title_key == "quarantine_redrench"]) == 1


async def test_t04_samples_and_results_are_append_only_in_the_database(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T04: a direct UPDATE of a result or of a sample's day is refused;
    only a single void passes; nothing is deleted."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    await _drenched_counts(client, headers, monkeypatch, batch_id)
    pin(monkeypatch, day_of(BOUGHT, 18))
    counts = await step(batch_id, "quarantine_dung_counts")
    out = await samples(
        client, headers, counts.id, [{"animal_id": does[0], "kind": "FEC"}], on=day_of(BOUGHT, 18)
    )
    sample_id = out["samples"][0]["id"]
    entered = await results(client, headers, sample_id, [count(0)])
    result_id = entered["sample"]["results"][0]["id"]
    for sql in (
        "UPDATE animal_test_results SET result = 'POSITIVE', strongyle_epg = 50 "
        f"WHERE id = {result_id}",
        f"UPDATE animal_test_samples SET sampled_on = sampled_on - 1 WHERE id = {sample_id}",
        f"DELETE FROM animal_test_results WHERE id = {result_id}",
        f"DELETE FROM animal_test_samples WHERE id = {sample_id}",
    ):
        async with get_engine().connect() as connection:
            with pytest.raises(DBAPIError) as caught:
                await connection.execute(text(sql))
            assert "append-only" in str(caught.value)
    async with get_engine().begin() as connection:
        await connection.execute(
            text(
                "UPDATE animal_test_results SET voided_at = now(), void_reason = 'x' "
                f"WHERE id = {result_id}"
            )
        )
    async with get_engine().connect() as connection:
        with pytest.raises(DBAPIError):
            await connection.execute(
                text(f"UPDATE animal_test_results SET void_reason = 'y' WHERE id = {result_id}")
            )


async def _visit(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    count_: int = 3,
) -> tuple[int, list[int], int]:
    batch_id, does = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=count_, avg_age_months=24
    )
    await arrival(client, headers, batch_id, [goat_row(goat) for goat in does], on=BOUGHT)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, day_of(BOUGHT, 30))
    return batch_id, does, visit.id


def _serum(goat: int, result: str = "NEGATIVE") -> dict[str, object]:
    return {"animal_id": goat, "kind": "SERUM", "results": [lab("RBPT", result)]}


def _scan(
    goat: int, result: str, route: str | None = "TRANSABDOMINAL", **extra: object
) -> dict[str, object]:
    row: dict[str, object] = {"test": "PREGNANCY_SCAN", "result": result, **extra}
    if route is not None:
        row["scan_route"] = route
    return {"animal_id": goat, "kind": "PREGNANCY_SCAN", "results": [row]}


async def test_t05_day30_scans_record_a_pregnancy_or_ask_the_owner_or_the_vet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T05: PREGNANT at day 60 for an unrecorded doe: an estimated
    CONFIRMED_PREGNANT record (service = scan - 60); PREGNANT implying a
    service after the purchase: saved, the owner's duty; OPEN for a doe
    recorded pregnant on the seller's word: saved, the vet's review. No row
    fails the form, and the vet visit needs the sexes-apart answer."""
    headers, farm_id = await farm(client)
    _batch_id, does, visit_id = await _visit(client, headers, monkeypatch)
    pin(monkeypatch, BOUGHT)
    seller = await record_pregnancy(client, headers, does[2], BOUGHT - timedelta(days=60), BOUGHT)
    assert seller.status_code == 201, seller.text
    pin(monkeypatch, day_of(BOUGHT, 30))
    day30 = day_of(BOUGHT, 30)
    rows = [
        *(_serum(goat) for goat in does),
        _scan(does[0], "PREGNANT", gestation_day=60, kid_count=2),
        _scan(does[1], "PREGNANT", gestation_day=20),
        _scan(does[2], "OPEN", route="TRANSRECTAL"),
    ]
    await samples(client, headers, visit_id, rows, on=day30, expect=422)
    out = await samples(client, headers, visit_id, rows, on=day30, sexes_apart=True)
    assert out["task_status"] == "DONE"
    async with get_sessionmaker()() as db:
        records = {
            record.doe_id: record
            for record in (
                await db.execute(select(BreedingRecord).where(BreedingRecord.farm_id == farm_id))
            ).scalars()
        }
    assert records[does[0]].outcome == "CONFIRMED_PREGNANT"
    assert records[does[0]].service_date_estimated is True
    assert records[does[0]].breeding_date == day30 - timedelta(days=60)
    assert does[1] not in records
    (owner,) = await duties(farm_id, "quarantine_record_pregnancy_owner")
    assert owner.animal_id == does[1]
    (review,) = await duties(farm_id, "quarantine_scan_review")
    assert review.animal_id == does[2]
    assert review.title_args["problem"] == "OPEN_BUT_RECORDED_PREGNANT"


async def test_t06_only_a_certifying_open_scan_lifts_the_possible_pregnancy_guard(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T06: a transrectal OPEN scan on day 30 certifies her open (sexes
    apart at arrival and at the visit, no conception after the purchase); a
    transabdominal one on day 30 does not (45 days after her last possible
    service only); a batch where a male reached the females certifies
    nobody."""
    headers, farm_id = await farm(client)
    _batch_id, does, visit_id = await _visit(client, headers, monkeypatch, count_=2)
    day30 = day_of(BOUGHT, 30)
    await samples(
        client,
        headers,
        visit_id,
        [
            *(_serum(goat) for goat in does),
            _scan(does[0], "OPEN", route="TRANSRECTAL"),
            _scan(does[1], "OPEN", route="TRANSABDOMINAL"),
        ],
        on=day30,
        sexes_apart=True,
    )
    async with get_sessionmaker()() as db:
        certified = await certifying_open_scans(db, farm_id, does)
    assert certified == {does[0]: [day30]}
    # Another batch: a scan implying a service after the purchase breaks it.
    _second, other, other_visit = await _visit(client, headers, monkeypatch, count_=2)
    await samples(
        client,
        headers,
        other_visit,
        [
            *(_serum(goat) for goat in other),
            _scan(other[0], "OPEN", route="TRANSRECTAL"),
            _scan(other[1], "PREGNANT", gestation_day=25),
        ],
        on=day30,
        sexes_apart=True,
    )
    async with get_sessionmaker()() as db:
        assert await certifying_open_scans(db, farm_id, other) == {}


async def test_t07_t08_a_certifying_open_scan_books_her_goat_pox_catch_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T07/T08 (round B's form, deviation: the planner's goat pox catch-up
    in place of an open-females step): adult females bought, walked through
    day 25. Before the day-30 scans no goat pox duty exists for them (their
    goat pox waits on the possible-pregnancy guard). The scans recorded on day
    30 book a quarantine_catch_up_goat_pox on a later handling day, listing
    only the doe whose OPEN scan certifies her (transrectal, sexes apart);
    the transabdominal OPEN scan on day 30 certifies nobody."""
    from .quarantine_v2_helpers import listed_on, progress, sweep

    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    await arrival(client, headers, batch_id, [goat_row(goat) for goat in does], on=BOUGHT)
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=25)
    day30 = day_of(BOUGHT, 30)
    await sweep(monkeypatch, farm_id, day30)
    assert await goat_steps(batch_id, "quarantine_catch_up_goat_pox") == []
    visit = await step(batch_id, "quarantine_vet_visit")
    out = await samples(
        client,
        headers,
        visit.id,
        [
            *(_serum(goat) for goat in does),
            _scan(does[0], "OPEN", route="TRANSRECTAL"),
            _scan(does[1], "OPEN", route="TRANSABDOMINAL"),
        ],
        on=day30,
        sexes_apart=True,
    )
    assert out["task_status"] == "DONE"
    (catch_up,) = await goat_steps(batch_id, "quarantine_catch_up_goat_pox")
    assert listed_on(catch_up) == [does[0]]
    assert day30 <= catch_up.due_date < day_of(BOUGHT, 45)


async def test_t09_a_not_sure_scan_books_a_rescan_14_days_later(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await farm(client)
    batch_id, does, visit_id = await _visit(client, headers, monkeypatch, count_=1)
    day30 = day_of(BOUGHT, 30)
    await samples(
        client,
        headers,
        visit_id,
        [_serum(does[0]), _scan(does[0], "NOT_SURE", route=None)],
        on=day30,
        sexes_apart=True,
    )
    (rescan,) = await goat_steps(batch_id, "quarantine_rescan")
    assert rescan.due_date == day30 + timedelta(days=14)
    assert rescan.title_args["animal_ids"] == does
    async with get_sessionmaker()() as db:
        assert await certifying_open_scans(db, farm_id, does) == {}


async def test_a_sample_duty_closes_only_through_its_form_and_its_page_is_farm_scoped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sample duty a missed sample asked for (a count catch-up) is
    form-only (requires_form, its Record link), while the scheduled day-18
    step keeps its Done in round B; another farm's duty, sample or result is
    404."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    await _drenched_counts(client, headers, monkeypatch, batch_id)
    pin(monkeypatch, day_of(BOUGHT, 18))
    counts = await step(batch_id, "quarantine_dung_counts")
    out = await samples(
        client,
        headers,
        counts.id,
        [{"animal_id": does[0], "kind": "FEC", "no_sample_reason": "none"}],
        on=day_of(BOUGHT, 18),
    )
    (catch_up,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    board = await client.get(f"/api/tasks/{catch_up.id}", headers=headers)
    assert board.status_code == 200, board.text
    assert board.json()["requires_form"] is True
    assert board.json()["action_url"] == f"/health/samples?task_id={catch_up.id}"
    pin(monkeypatch, catch_up.due_date)
    bare = await client.post(f"/api/tasks/{catch_up.id}/complete", headers=headers)
    assert bare.status_code == 409
    from .conftest import create_farm

    other = await create_farm(client, {"Authorization": headers["Authorization"]}, name="Other")
    other_headers = {**headers, "X-Farm-Id": other["X-Farm-Id"]}
    sample_id = out["samples"][0]["id"]
    for method, path, body in (
        ("GET", f"/api/health/test-results?task_id={catch_up.id}", None),
        (
            "POST",
            "/api/health/test-results/samples",
            {"task_id": catch_up.id, "rows": [{"animal_id": does[0], "kind": "FEC"}]},
        ),
        ("POST", f"/api/health/test-results/samples/{sample_id}/results", {"results": [count(0)]}),
        ("POST", f"/api/health/test-results/samples/{sample_id}/void", {"reason": "x"}),
    ):
        response = await client.request(method, path, json=body, headers=other_headers)
        assert response.status_code == 404, (path, response.text)
