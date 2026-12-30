"""quarantine-v2 round B: an independent tester's cases (results and chains).

Written by the round-B tester, separately from the implementer's own tests
(test_quarantine_v2_round_b_*.py). Every flow runs through the API on pinned
business days; a fact a scenario needs and no route writes (a goat's kid,
a bar placed by an earlier result) is set straight in the database.

Aimed at what the implementer's matrix tests leave out: the timing floors of
the post-drench counts (R16 (1)), the drug class AND route a treatment step
reads (R59 (2): the vet's ivermectin injection), a count taken right after
the re-drench (R35), the cohort retest after a suspected-brucellosis goat
leaves (design 12), tenancy of every new route and of the owner's Johne's
pool (R83), the void and permission rules (R38), idempotent replays and
sweeps, the slaughter-only exit boundaries (R40 (3), R45 (1)), the breeding
bar readers (R72), a frozen Johne's sample resulted after release (R45 (7),
QV-B10), and the round-B revision over realistic rows in both directions
(R84).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text

from app.db import get_sessionmaker
from app.models import (
    Animal,
    AnimalBreedingBar,
    AnimalTestResult,
    QuarantineFinding,
    QuarantineInspection,
    Task,
)

from .conftest import owner_with_farm
from .medicine_register_helpers import register_product
from .quarantine_v2_b_helpers import (
    RESULTS,
    SAMPLES,
    VOID_RESULT,
    arrival,
    bars_of,
    buy_on,
    count,
    duties,
    goat_row,
    investigations_of,
    lab,
    negative_rbpt,
    page,
    result_id_of,
    results,
    sample_of,
    samples,
    samples_of,
    task_by_id,
    treat,
    void_result,
)
from .quarantine_v2_helpers import (
    EVENTS,
    day_of,
    drench_all,
    farm,
    goat_steps,
    mark,
    pin,
    record,
    record_reviewed,
    review,
    set_goat,
    step,
    steps,
    sweep,
)
from .test_cadence import age_farm_creation
from .test_rbac import worker_headers
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)
DAY4 = day_of(BOUGHT, 4)
DAY18 = day_of(BOUGHT, 18)
DAY25 = day_of(BOUGHT, 25)
DAY30 = day_of(BOUGHT, 30)


# ---------------------------------------------------------------------------
# Small helpers (this file's own)
# ---------------------------------------------------------------------------
async def _complete(client: httpx.AsyncClient, headers: Headers, task_id: int) -> httpx.Response:
    return await client.post(f"/api/tasks/{task_id}/complete", headers=headers)


async def _second_farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email="other-owner@farm.in", farm_name="Beta Farm")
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


async def _row_counts() -> dict[str, int]:
    """Rows of every round-B table (a cross-farm call must write none)."""
    out: dict[str, int] = {}
    async with get_sessionmaker()() as db:
        for table in (
            "animal_test_samples",
            "animal_test_results",
            "quarantine_inspections",
            "quarantine_goat_checks",
            "quarantine_findings",
            "animal_breeding_bars",
            "brucellosis_investigations",
        ):
            out[table] = int((await db.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())
    return out


async def _sample_rows(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    rows: list[dict[str, object]],
    *,
    on: date,
    **extra: object,
) -> httpx.Response:
    body: dict[str, object] = {"task_id": task_id, "sampled_on": on.isoformat(), "rows": rows}
    body.update(extra)
    return await client.post(SAMPLES, json=body, headers=headers)


async def _drench_counts_asked(
    client: httpx.AsyncClient, headers: Headers, task_id: int
) -> list[int]:
    body = await page(client, headers, task_id)
    return sorted(int(ask["animal_id"]) for ask in body["open_asks"] if ask["animal_id"])


async def _place_bar(animal_id: int, farm_id: int, reason: str, on: date) -> None:
    """A bar an earlier confirmed result placed (a fact for the exit rules)."""
    from app.models.quarantine_results import SLAUGHTER_ONLY_BARS

    async with get_sessionmaker()() as db:
        db.add(
            AnimalBreedingBar(
                farm_id=farm_id,
                animal_id=animal_id,
                reason=reason,
                slaughter_only=reason in SLAUGHTER_ONLY_BARS,
                placed_on=on,
            )
        )
        await db.commit()


async def _weigh(farm_id: int, animal_id: int, on: date, kg: float) -> None:
    """A weighing (a fact the breeding gates read)."""
    from app.models import WeightRecord

    async with get_sessionmaker()() as db:
        db.add(WeightRecord(farm_id=farm_id, animal_id=animal_id, date=on, weight_kg=kg))
        await db.commit()


async def _kid_of(dam_id: int, farm_id: int, born: date, tag: str) -> int:
    """An ACTIVE kid of ``dam_id`` born on ``born`` (a fact: her litter)."""
    async with get_sessionmaker()() as db:
        dam = await db.get(Animal, dam_id)
        assert dam is not None
        kid = Animal(
            farm_id=farm_id,
            tag_number=tag,
            sex="F",
            source="BORN",
            status="ACTIVE",
            current_bucket="FEMALE_KIDS",
            date_of_birth=born,
            dam_id=dam_id,
        )
        db.add(kid)
        await db.commit()
        return int(kid.id)


# ---------------------------------------------------------------------------
# R16 (1): each goat's own count is taken 14+ days after her drench
# ---------------------------------------------------------------------------
async def test_a_day18_count_sampled_8_days_after_the_drench_is_not_her_post_drench_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16 (1) ('each goat's own post-drench dung count, for goats drenched
    14+ days earlier'), register day-18 row. The day-4 drench is recorded;
    on day 12 (8 days later) the crew opens the day-18 count duty early and
    sends dung for every goat. A count 8 days after a drench that includes a
    macrocyclic lactone can read zero while resistant worms survive (WAAVP:
    14-17 days for MLs), so it is no post-drench count: the samples form
    refuses it and the duty stays open for the day-18 count."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    counts = await step(batch_id, "quarantine_dung_counts")
    early = pin(monkeypatch, day_of(BOUGHT, 12))
    response = await _sample_rows(
        client,
        headers,
        counts.id,
        [{"animal_id": goat, "kind": "FEC", "results": [count(0)]} for goat in goats],
        on=early,
    )
    assert response.status_code in (409, 422), (
        f"a count sampled {(early - DAY4).days} days after the drench was accepted as the "
        f"post-drench count: {response.status_code} {response.text}"
    )
    assert (await task_by_id(counts.id)).status == "PENDING"


async def test_a_re_drench_count_sampled_before_14_days_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R18 (2), R16 (1): the re-drench counts duty (re-drench dose day + 14)
    is the post-re-drench count that decides meat-only (R35). Sampled 5 days
    after the re-drench (eggs not yet cleared or still suppressed), it is
    refused and the duty stays open."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    pin(monkeypatch, DAY18)
    counts = await step(batch_id, "quarantine_dung_counts")
    taken = await samples(
        client,
        headers,
        counts.id,
        [
            {"animal_id": goats[0], "kind": "FEC", "results": [count(150)]},
            {"animal_id": goats[1], "kind": "FEC", "results": [count(0)]},
        ],
        on=DAY18,
    )
    assert taken["task_status"] == "DONE"
    redrench = await step(batch_id, "quarantine_redrench")
    pin(monkeypatch, redrench.due_date)
    recorded = await record_reviewed(client, headers, batch_id, redrench, on=redrench.due_date)
    assert recorded.status_code == 201, recorded.text
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    assert after.due_date == redrench.due_date + timedelta(days=14)
    early = pin(monkeypatch, redrench.due_date + timedelta(days=5))
    response = await _sample_rows(
        client,
        headers,
        after.id,
        [{"animal_id": goat, "kind": "FEC", "results": [count(0)]} for goat in goats],
        on=early,
    )
    assert response.status_code in (409, 422), (
        f"a re-drench count 5 days after the re-drench was accepted: "
        f"{response.status_code} {response.text}"
    )
    assert (await task_by_id(after.id)).status == "PENDING"


# ---------------------------------------------------------------------------
# R35: meat only is decided by her count 14+ days after HER re-drench
# ---------------------------------------------------------------------------
async def test_a_catch_up_count_the_day_after_the_re_drench_never_makes_her_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R35 ('a goat still passing strongyle-type eggs on her count after the
    re-drench is meat only'), R18 (2). Goat A's day-18 count shows eggs, so
    the batch is re-drenched on day 25 (B included). B gave no sample on day
    18 and her count catch-up is taken on day 26, one day after the
    re-drench: eggs are still there a day after any drench. That is her
    first post-drench count, not her count 14 days after the re-drench (which
    is booked for day 39): she must not get the durable EGGS_AFTER_REDRENCH
    bar (never bred, never released, meat only)."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    a, b = goats
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    pin(monkeypatch, DAY18)
    counts = await step(batch_id, "quarantine_dung_counts")
    await samples(
        client,
        headers,
        counts.id,
        [
            {"animal_id": a, "kind": "FEC", "results": [count(200)]},
            {"animal_id": b, "kind": "FEC", "no_sample_reason": "No dung passed today"},
        ],
        on=DAY18,
    )
    (catch_up,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    assert catch_up.title_args["animal_ids"] == [b]
    redrench = await step(batch_id, "quarantine_redrench")
    pin(monkeypatch, redrench.due_date)
    recorded = await record_reviewed(client, headers, batch_id, redrench, on=redrench.due_date)
    assert recorded.status_code == 201, recorded.text
    assert b in [int(row["animal_id"]) for row in recorded.json()]
    next_day = pin(monkeypatch, redrench.due_date + timedelta(days=1))
    # Repair 1, amendment (a) (IR6, IR8): her re-drench moved her count to 14
    # days after it, so her day-19 catch-up was taken off her (skipped: 'her
    # count moved'); a sample the day after the re-drench is refused, and
    # the count that decides meat-only is her re-drench counts duty.
    early = await _sample_rows(
        client,
        headers,
        catch_up.id,
        [{"animal_id": b, "kind": "FEC", "results": [count(100)]}],
        on=next_day,
    )
    assert early.status_code in (409, 422), early.text
    assert [bar.reason for bar in await bars_of(b) if bar.voided_at is None] == [], (
        "a count taken one day after the re-drench branded her meat only"
    )
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    assert b in after.title_args["animal_ids"]
    assert after.due_date == redrench.due_date + timedelta(days=14)


# ---------------------------------------------------------------------------
# R59 (2): the mange step is the vet's ivermectin INJECTION
# ---------------------------------------------------------------------------
async def test_the_routine_oral_ivermectin_drench_does_not_close_the_mange_injection_step(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R59 (2) ('a positive scraping gets ivermectin injections by the vet's
    dose'), design 10, the step's own title ('the vet's ivermectin
    injection'). An itchy, crusted goat's scraping is positive on day 2; on
    day 4 the batch gets its routine four-group drench with ORAL ivermectin
    (14-day meat withdrawal; the injection's is 28). The mange step's Done
    must still be refused TREATMENT_RECORD_REQUIRED: otherwise the vet's
    injection can go unrecorded (its longer withdrawal never set) and the
    repeat is dated from the drench."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    itchy = goats[0]
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(itchy, findings=["ITCHY_CRUSTED"]), goat_row(goats[1])],
        on=BOUGHT,
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    day2 = pin(monkeypatch, day_of(BOUGHT, 2))
    await samples(
        client,
        headers,
        scraping.id,
        [
            {
                "animal_id": itchy,
                "kind": "SKIN_SCRAPING",
                "results": [lab("SKIN_SCRAPING", "POSITIVE")],
            }
        ],
        on=day2,
    )
    (mange,) = await goat_steps(batch_id, "quarantine_mange_treatment")
    oral = await register_product(
        client, headers, "Ivermectin oral 0.08%", ingredients=[("ivermectin", 0.8)]
    )
    pin(monkeypatch, DAY4)
    drench = await step(batch_id, "quarantine_deworm")
    drenched = await record_reviewed(
        client, headers, batch_id, drench, on=DAY4, product_ids=[int(oral["id"])]
    )
    assert drenched.status_code == 201, drenched.text
    done = await _complete(client, headers, mange.id)
    assert done.status_code == 409, (
        "the mange injection step closed on the routine oral drench: "
        f"{done.status_code} {done.text}"
    )
    assert done.json().get("reason") == "TREATMENT_RECORD_REQUIRED"


# ---------------------------------------------------------------------------
# R58: the ward's skin treatment through the real pen-scope record
# ---------------------------------------------------------------------------
async def test_a_pen_scope_quarantine_acaricide_record_covers_the_ward_skin_step(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58 ('recorded as pen-scope TREATMENT records on QUARANTINE so the
    medicine register sets the withdrawals'). The implementer's tests write
    the treatment rows straight to the log; here the crew records one
    pen-scope TREATMENT of a registered deltamethrin pour-on on QUARANTINE
    through POST /api/health/events: the ward step's Done is then accepted,
    every goat in the shed carries the record (with a withdrawal date), and
    the repeat is dated 14 days after the dose."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goats[0], findings=["TICKS"]), goat_row(goats[1])],
        on=BOUGHT,
    )
    skin = await step(batch_id, "quarantine_skin_treatment")
    refused = await _complete(client, headers, skin.id)
    assert refused.status_code == 409 and refused.json()["reason"] == "TREATMENT_RECORD_REQUIRED"
    pour_on = await register_product(
        client,
        headers,
        "Deltamethrin 1.25% pour-on",
        route="TOPICAL",
        ingredients=[("deltamethrin", 12.5)],
        goat=7,
    )
    day2 = pin(monkeypatch, day_of(BOUGHT, 2))
    pen = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": goats,
            "type": "TREATMENT",
            "date": day2.isoformat(),
            "product_ids": [int(pour_on["id"])],
            "tick_check": {"answer": "NOT_COUNTED"},
        },
        headers=headers,
    )
    assert pen.status_code == 201, pen.text
    assert sorted(int(row["animal_id"]) for row in pen.json()) == sorted(goats)
    assert all(row["withdrawal_until"] for row in pen.json()), pen.json()
    done = await _complete(client, headers, skin.id)
    assert done.status_code == 200, done.text
    (repeat,) = [t for t in await steps(batch_id) if t.title_key == "quarantine_skin_repeat"]
    assert repeat.due_date == day2 + timedelta(days=14)
    del farm_id


# ---------------------------------------------------------------------------
# R83: tenancy of the owner's Johne's pool and of every new route
# ---------------------------------------------------------------------------
async def test_an_owner_johnes_pool_naming_another_farms_goat_writes_nothing_there(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R83 ('every route resolves client ids within CurrentFarm and answers
    404 otherwise, with nothing written'). Farm A's owner records a priced
    Johne's pool naming one of her own goats and a goat of farm B (an id she
    typed or guessed). The pool must be refused, and when its PCR is entered
    positive no duty or step may appear on farm B."""
    headers, _farm_id = await farm(client)
    other, other_farm = await _second_farm(client)
    _their_batch, theirs = await buy_on(client, other, monkeypatch, BOUGHT, count=1)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    dung = await step(batch_id, "quarantine_dung_sample")
    before = await _task_count(other_farm)
    pooled = await _sample_rows(
        client,
        headers,
        dung.id,
        [
            {
                "animal_id": None,
                "kind": "JOHNES_FAECES",
                "tests": ["JOHNES_PCR"],
                "pool_animal_ids": [goats[0], theirs[0]],
            }
        ],
        on=BOUGHT,
    )
    if pooled.status_code == 200:
        sample = next(item for item in pooled.json()["samples"] if item["kind"] == "JOHNES_FAECES")
        await client.post(
            RESULTS.format(sample=sample["id"]),
            json={"results": [lab("JOHNES_PCR", "POSITIVE")]},
            headers=headers,
        )
    async with get_sessionmaker()() as db:
        written = [
            (task.title_key, task.purchase_batch_id, task.animal_id)
            for task in (
                await db.execute(
                    select(Task).where(Task.farm_id == other_farm).order_by(Task.id).offset(before)
                )
            ).scalars()
        ]
    assert await _task_count(other_farm) == before, f"farm A's pool wrote on farm B: {written}"
    assert pooled.status_code in (404, 409, 422), (
        f"a pool naming another farm's goat was saved: {pooled.status_code} {pooled.text}"
    )


async def test_every_round_b_route_answers_404_for_another_farms_ids_and_writes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-M05: one cross-farm call per new route (batch, inspection, finding,
    step, sample, result, goat): 404 each time, with nothing written."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    checked = await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goats[0], findings=["ORF", "ITCHY_CRUSTED"]), goat_row(goats[1])],
        on=BOUGHT,
    )
    inspection_id = int(checked["inspection"]["id"])
    finding_id = int(next(f["id"] for f in checked["findings"] if f["kind"] == "ORF"))
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    taken = await samples(
        client,
        headers,
        scraping.id,
        [
            {
                "animal_id": goats[0],
                "kind": "SKIN_SCRAPING",
                "results": [lab("SKIN_SCRAPING", "POSITIVE")],
            }
        ],
        on=BOUGHT,
    )
    sample_id = int(taken["samples"][0]["id"])
    result_id = int(taken["samples"][0]["results"][0]["id"])
    (mange,) = await goat_steps(batch_id, "quarantine_mange_treatment")
    dung = await step(batch_id, "quarantine_dung_sample")
    other, other_farm = await _second_farm(client)
    _their_batch, theirs = await buy_on(client, other, monkeypatch, BOUGHT, count=1)
    (their_dung,) = [
        t for t in await steps(_their_batch) if t.title_key == "quarantine_dung_sample"
    ]
    before_rows = await _row_counts()
    before_tasks = (await _task_count(farm_id), await _task_count(other_farm))
    calls: list[tuple[str, str, dict[str, object] | None]] = [
        ("GET", f"/api/quarantine/batches/{batch_id}", None),
        (
            "POST",
            f"/api/quarantine/batches/{batch_id}/arrival-inspection",
            {
                "footbath_done": True,
                "sexes_apart": True,
                "goats": [goat_row(goat) for goat in goats],
            },
        ),
        ("POST", f"/api/quarantine/arrival-inspections/{inspection_id}/void", {"reason": "x"}),
        (
            "POST",
            f"/api/quarantine/findings/{finding_id}/clear",
            {"clearance_kind": "VET_NOTE", "reference": "R1", "vet_name": "Dr K"},
        ),
        (
            "POST",
            f"/api/quarantine/steps/{mange.id}/leave-out",
            {"animal_id": goats[0], "reason": "x"},
        ),
        ("GET", f"/api/health/test-results?task_id={dung.id}", None),
        ("GET", f"/api/health/test-results?animal_id={goats[0]}", None),
        (
            "POST",
            SAMPLES,
            {
                "task_id": dung.id,
                "rows": [{"animal_id": goats[0], "kind": "JOHNES_FAECES"}],
            },
        ),
        (
            "POST",
            RESULTS.format(sample=sample_id),
            {"results": [lab("SKIN_SCRAPING", "NEGATIVE")]},
        ),
        ("POST", VOID_RESULT.format(result=result_id), {"reason": "x"}),
        ("POST", f"/api/health/test-results/samples/{sample_id}/void", {"reason": "x"}),
    ]
    for method, url, body in calls:
        response = await client.request(method, url, json=body, headers=other)
        assert response.status_code == 404, (method, url, response.status_code, response.text)
    # Farm B's own duty naming farm A's goat: refused, nothing written.
    named = await client.post(
        SAMPLES,
        json={
            "task_id": their_dung.id,
            "rows": [{"animal_id": goats[0], "kind": "JOHNES_FAECES"}],
        },
        headers=other,
    )
    assert named.status_code in (404, 409, 422), named.text
    assert await _row_counts() == before_rows
    assert (await _task_count(farm_id), await _task_count(other_farm)) == before_tasks
    del theirs


# ---------------------------------------------------------------------------
# Permissions and the void rule (R38)
# ---------------------------------------------------------------------------
async def test_sample_and_result_routes_need_health_manage_and_the_batch_view_health_view(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Buyer (health.view only) reads the batch and a duty's samples page
    but cannot record samples, results, an arrival check or a leave-out; a
    Mover (no health.view) cannot read the batch page."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    dung = await step(batch_id, "quarantine_dung_sample")
    buyer, _buyer_id = await worker_headers(client, headers, "BUYER", "buyer@farm.in")
    mover, _mover_id = await worker_headers(client, headers, "MOVER", "mover@farm.in")
    assert (
        await client.get(f"/api/quarantine/batches/{batch_id}", headers=buyer)
    ).status_code == 200
    assert (
        await client.get(f"/api/health/test-results?task_id={dung.id}", headers=buyer)
    ).status_code == 200
    denied = [
        await client.post(
            SAMPLES,
            json={"task_id": dung.id, "rows": [{"animal_id": goats[0], "kind": "JOHNES_FAECES"}]},
            headers=buyer,
        ),
        await client.post(
            f"/api/quarantine/batches/{batch_id}/arrival-inspection",
            json={"footbath_done": True, "sexes_apart": True, "goats": [goat_row(goats[0])]},
            headers=buyer,
        ),
    ]
    assert [response.status_code for response in denied] == [403, 403]
    assert (
        await client.get(f"/api/quarantine/batches/{batch_id}", headers=mover)
    ).status_code == 403


async def test_only_the_owner_or_the_same_day_recorder_voids_a_result(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38 (1), design 8: a result is voided by the owner, or by whoever
    entered it on the same farm day. Another vet is refused (403); the
    recorder may that day and is refused the next; the owner may any day; a
    second void is a conflict. ('The same farm day' is read from the row's
    recorded_at, the real clock, so the business day is pinned to the farm's
    real date here.)"""
    from app.utils import today as farm_today

    real = farm_today("Asia/Kolkata")
    bought = real - timedelta(days=1)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, bought, count=2, sex="M")
    pin(monkeypatch, real)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goat, findings=["ITCHY_CRUSTED"]) for goat in goats],
        on=real,
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    vet, _vet_id = await worker_headers(client, headers, "VET", "vet1@farm.in")
    other_vet, _other_id = await worker_headers(client, headers, "VET", "vet2@farm.in")
    taken = await samples(
        client,
        vet,
        scraping.id,
        [
            {
                "animal_id": goat,
                "kind": "SKIN_SCRAPING",
                "results": [lab("SKIN_SCRAPING", "NEGATIVE")],
            }
            for goat in goats
        ],
        on=real,
    )
    first, second = (int(item["results"][0]["id"]) for item in taken["samples"])
    by_other = await client.post(
        VOID_RESULT.format(result=first), json={"reason": "Not mine"}, headers=other_vet
    )
    assert by_other.status_code == 403, by_other.text
    same_day = await client.post(
        VOID_RESULT.format(result=first), json={"reason": "Misread"}, headers=vet
    )
    assert same_day.status_code == 200, same_day.text
    pin(monkeypatch, real + timedelta(days=1))
    late = await client.post(
        VOID_RESULT.format(result=second), json={"reason": "Late"}, headers=vet
    )
    assert late.status_code == 403, late.text
    owner = await client.post(
        VOID_RESULT.format(result=second), json={"reason": "Owner's correction"}, headers=headers
    )
    assert owner.status_code == 200, owner.text
    again = await client.post(
        VOID_RESULT.format(result=second), json={"reason": "Twice"}, headers=headers
    )
    assert again.status_code == 409, again.text


# ---------------------------------------------------------------------------
# Idempotency: a replayed form and repeated sweeps never duplicate
# ---------------------------------------------------------------------------
async def test_a_replayed_samples_form_with_its_key_writes_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    await arrival(
        client, headers, batch_id, [goat_row(goats[0], findings=["ITCHY_CRUSTED"])], on=BOUGHT
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    body = {
        "task_id": scraping.id,
        "sampled_on": BOUGHT.isoformat(),
        "rows": [
            {
                "animal_id": goats[0],
                "kind": "SKIN_SCRAPING",
                "results": [lab("SKIN_SCRAPING", "POSITIVE")],
            }
        ],
    }
    keyed = headers | {"Idempotency-Key": "qv2b-independent-replay-1"}
    first = await client.post(SAMPLES, json=body, headers=keyed)
    second = await client.post(SAMPLES, json=body, headers=keyed)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json() == second.json()
    assert len(await samples_of(goats[0])) == 1
    assert len(await goat_steps(batch_id, "quarantine_mange_treatment")) == 1


async def test_the_cadence_checks_run_twice_book_one_separation_duty_and_one_rbpt_step(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sweep's quarantine checks are idempotent: a male kid reaching 4
    months among females gets one Mover duty however often the sweep runs,
    and a female turning 6 months after day 30 gets one RBPT step."""
    headers, farm_id = await farm(client)
    females, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=12)
    _males, bucks = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    from .quarantine_v2_helpers import own_age

    await own_age(bucks[0], BOUGHT - timedelta(days=100), BOUGHT)
    await own_age(does[1], date(2026, 10, 3), BOUGHT)  # 6 months on 3 Apr (day 34)
    await own_age(does[0], BOUGHT - timedelta(days=400), BOUGHT)
    visit = await step(females, "quarantine_vet_visit")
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
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            },
            {
                "animal_id": does[1],
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            },
        ],
        on=DAY30,
        sexes_apart=True,
    )
    assert (await task_by_id(visit.id)).status == "DONE"
    later = day_of(BOUGHT, 36)
    for _ in range(3):
        await sweep(monkeypatch, farm_id, later)
    assert len(await duties(farm_id, "quarantine_separate_male", status=None)) == 1
    rbpt = [
        task
        for task in await steps(females)
        if task.title_key == "quarantine_brucellosis_rbpt" and task.status == "PENDING"
    ]
    assert len(rbpt) == 1 and rbpt[0].title_args["animal_ids"] == [does[1]]


# ---------------------------------------------------------------------------
# Design 12: a suspected-brucellosis goat leaving the shed early
# ---------------------------------------------------------------------------
async def test_an_orchitis_sire_dying_before_his_tests_has_his_cohort_retested_30_days_later(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Design 12 ('LEFT_HERD in a cycle: the cohort retest 30+ days after'),
    R43 (orchitis starts the brucellosis investigation), WOAH 3.1.4 (orchitis
    is suspected brucellosis). In a batch of bought breeding sires, one has a
    swollen testicle at arrival and dies on day 10 before any RBPT result.
    His investigation closes LEFT_HERD; his pen-mates (the brucellosis
    cohort) must be retested 30+ days after he left (day 40), as after a
    reactor's exit (R40 (4)) or an aborting doe's (R42); otherwise they can
    be released on day 45 with only the day-30 test, 20 days after the
    exposure ended."""
    headers, _farm_id = await farm(client)
    batch_id, sires = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=3,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )
    swollen = sires[0]
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), goat_row(sires[1]), goat_row(sires[2])],
        on=BOUGHT,
    )
    (investigation,) = await investigations_of(swollen)
    assert investigation.kind == "ORCHITIS" and investigation.status == "OPEN"
    died = pin(monkeypatch, day_of(BOUGHT, 10))
    dead = await client.post(
        f"/api/animals/{swollen}/status",
        json={"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"},
        headers=headers,
    )
    assert dead.status_code == 200, dead.text
    (closed,) = await investigations_of(swollen)
    assert closed.status == "LEFT_HERD"
    retests = await goat_steps(batch_id, "quarantine_brucellosis_retest")
    assert [(task.due_date, sorted(task.title_args["animal_ids"])) for task in retests] == [
        (died + timedelta(days=30), sorted(sires[1:]))
    ], "the cohort of a suspected-brucellosis sire who left was never retested"


# ---------------------------------------------------------------------------
# R40 (3), R45 (1), I15: the slaughter-only exits at their boundaries
# ---------------------------------------------------------------------------
async def test_a_slaughter_only_doe_with_a_kid_under_3_months_waits_and_exactly_3_months_goes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PCA (Slaughter House) Rules 2001 r. 3(2) as the plan reads it: no
    slaughter of a goat with a kid under 3 months. A JOHNES_REACTOR doe
    whose kid is 3 months less a day is refused KID_UNDER_3_MONTHS; the next
    day (exactly 3 months) the referenced cull to a licensed slaughterhouse
    is accepted. An ordinary (unbarred) goat's cull needs no destination."""
    headers, farm_id = await farm(client)
    # The kid is born 16 Mar 2027: on 15 Jun she is 3 months less a day, on
    # 16 Jun exactly 3 months.
    exit_day = date(2027, 6, 16)
    pin(monkeypatch, date(2026, 12, 1))
    _batch, goats = await buy_on(client, headers, monkeypatch, date(2026, 12, 1), count=2)
    reactor, plain = goats
    await set_goat(reactor, current_bucket="FOUNDATION")
    await set_goat(plain, current_bucket="FOUNDATION")
    await _place_bar(reactor, farm_id, "JOHNES_REACTOR", date(2027, 1, 10))
    await _kid_of(reactor, farm_id, date(2027, 3, 16), "KID-R1")
    status = f"/api/animals/{reactor}/status"
    cull = {
        "new_status": "CULLED",
        "cull_destination": "LICENSED_SLAUGHTERHOUSE",
        "removal_reference": "Slaughterhouse slip 41",
        "date": (exit_day - timedelta(days=1)).isoformat(),
    }
    pin(monkeypatch, exit_day)
    early = await client.post(status, json=cull, headers=headers)
    assert early.status_code == 409, early.text
    assert early.json()["params"]["problem"] == "KID_UNDER_3_MONTHS"
    sold = await client.post(
        status, json={"new_status": "SOLD", "sale_price": 7000}, headers=headers
    )
    assert sold.status_code == 409 and sold.json()["params"]["problem"] == "LIVE_SALE"
    on_time = await client.post(
        status, json={**cull, "date": exit_day.isoformat()}, headers=headers
    )
    assert on_time.status_code == 200, on_time.text
    ordinary = await client.post(
        f"/api/animals/{plain}/status", json={"new_status": "CULLED"}, headers=headers
    )
    assert ordinary.status_code == 200, ordinary.text


async def test_a_barred_buck_is_no_sire_candidate_and_his_service_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R72 (1): the bar refuses the service record whichever side carries it.
    A CCPP_CARRIER buck is left off the sire candidates and a service naming
    him is refused BREEDING_BARRED; an unbarred buck is listed."""
    headers, farm_id = await farm(client)
    day = date(2027, 6, 1)
    pin(monkeypatch, date(2026, 12, 1))
    _bucks, bucks = await buy_on(
        client, headers, monkeypatch, date(2026, 12, 1), count=2, sex="M", avg_age_months=20
    )
    _does, does = await buy_on(client, headers, monkeypatch, date(2026, 12, 1), count=1)
    for buck in bucks:
        await set_goat(buck, current_bucket="BREEDING", date_of_birth=date(2025, 1, 1))
        await _weigh(farm_id, buck, date(2027, 5, 20), 45.0)
    await set_goat(does[0], current_bucket="FOUNDATION", date_of_birth=date(2025, 1, 1))
    await _place_bar(bucks[0], farm_id, "CCPP_CARRIER", date(2027, 1, 20))
    # Repair 5 (B3): a bought goat is a candidate only once tested negative.
    await negative_rbpt(farm_id, bucks[1], date(2026, 12, 30))
    pin(monkeypatch, day)
    monkeypatch.setattr("app.api.breeding.today", lambda *_a, **_k: day)
    listed = await client.get(
        "/api/breeding/candidates", params={"kind": "buck", "limit": 50}, headers=headers
    )
    assert listed.status_code == 200, listed.text
    sire_ids = {int(row["id"]) for row in listed.json()["candidates"]}
    assert bucks[0] not in sire_ids and bucks[1] in sire_ids, listed.json()
    service = await client.post(
        "/api/breeding",
        json={"doe_id": does[0], "buck_id": bucks[0], "breeding_date": day.isoformat()},
        headers=headers,
    )
    assert service.status_code == 409, service.text
    assert service.json()["reason"] == "BREEDING_BARRED"
    assert service.json()["params"]["bar"] == "CCPP_CARRIER"


# ---------------------------------------------------------------------------
# Correcting a confirmation (R72: a void voids the bar it alone set)
# ---------------------------------------------------------------------------
async def _reactor_batch(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, list[int]]:
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    await arrival(client, headers, batch_id, [goat_row(goat) for goat in goats], on=BOUGHT)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    rows: list[dict[str, object]] = []
    for index, goat in enumerate(goats):
        rows.append(
            {
                "animal_id": goat,
                "kind": "SERUM",
                "results": [lab("RBPT", "POSITIVE" if index == 0 else "NEGATIVE")],
            }
        )
        rows.append(
            {
                "animal_id": goat,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        )
    await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)
    return batch_id, goats


async def test_voiding_a_positive_confirmation_lifts_its_bar_and_reopens_the_investigation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R72 ('a positive result's void voids the bar it alone set'), design 8
    ('skips a pending report duty'): an iELISA entered POSITIVE by mistake
    is voided: the BRUCELLOSIS_POSITIVE bar is voided, the DVO report and
    the home-herd test duties it asked for are skipped, and the reactor's
    investigation is OPEN again (her RBPT is still positive), so the batch
    stays held; the right result then goes on the same serum."""
    headers, farm_id = await farm(client)
    batch_id, goats = await _reactor_batch(client, headers, monkeypatch)
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    taken = await samples(
        client,
        headers,
        confirm.id,
        [{"animal_id": goats[0], "kind": "SERUM", "tests": ["IELISA"]}],
        on=DAY30,
    )
    serum = taken["samples"][0]
    entered = await results(client, headers, serum["id"], [lab("IELISA", "POSITIVE")])
    result_id = int(entered["sample"]["results"][0]["id"])
    assert [bar.reason for bar in await bars_of(goats[0])] == ["BRUCELLOSIS_POSITIVE"]
    voided = await client.post(
        VOID_RESULT.format(result=result_id), json={"reason": "Wrong goat's serum"}, headers=headers
    )
    assert voided.status_code == 200, voided.text
    assert [bar.voided_at is not None for bar in await bars_of(goats[0])] == [True]
    assert await duties(farm_id, "brucellosis_dvo_report") == []
    assert await duties(farm_id, "brucellosis_home_herd_test") == []
    live = [row for row in await investigations_of(goats[0]) if row.voided_at is None]
    assert [(row.kind, row.status) for row in live] == [("RBPT_REACTOR", "OPEN")]
    redo = await results(client, headers, serum["id"], [lab("IELISA", "NEGATIVE")])
    assert redo["sample"]["results"][-1]["result"] == "NEGATIVE"


# ---------------------------------------------------------------------------
# Result validation (R17 and the scan fields)
# ---------------------------------------------------------------------------
async def test_results_that_do_not_fit_their_sample_are_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A result dated before its sample, or in the farm's future; a count
    called POSITIVE with no strongyle eggs; fluke eggs without sedimentation;
    a count with no method: each 422, nothing saved."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    dung = await step(batch_id, "quarantine_dung_sample")
    pin(monkeypatch, day_of(BOUGHT, 3))
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats, "tests": ["FEC"]}],
        on=day_of(BOUGHT, 2),
    )
    pool = taken["samples"][0]["id"]
    bad: list[dict[str, object]] = [
        count(0, resulted_on=BOUGHT.isoformat()),
        count(100, result="NEGATIVE"),
        count(0, fasciola_epg=20),
        {"test": "FEC", "result": "NEGATIVE", "strongyle_epg": 0, "eggs_counted": 0},
    ]
    for row in bad:
        refused = await client.post(
            RESULTS.format(sample=pool), json={"results": [row]}, headers=headers
        )
        assert refused.status_code == 422, (row, refused.status_code, refused.text)
    future = await client.post(
        RESULTS.format(sample=pool),
        json={"results": [count(0, resulted_on=day_of(BOUGHT, 9).isoformat())]},
        headers=headers,
    )
    assert future.status_code == 422, future.text
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(
                select(func.count(AnimalTestResult.id)).where(AnimalTestResult.sample_id == pool)
            )
        ).scalar_one() == 0


# ---------------------------------------------------------------------------
# R45 (7), QV-B10: a frozen Johne's sample tested after the goat left the shed
# ---------------------------------------------------------------------------
async def test_a_frozen_johnes_sample_positive_after_release_bars_and_segregates_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OD-19 part 9 and R45 (7): 'Johne's test not available': the day-1
    dung is kept frozen and the release does not wait for it. Months later
    a lab tests it PCR POSITIVE: the released doe gets the JOHNES_POSITIVE
    bar, a segregation duty for today and the written report duty; no
    movement restriction is placed on her (R5 (7): no hold), and a live sale
    is refused SLAUGHTER_ONLY."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    doe = goats[0]
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [doe], "tests": ["FEC"]},
            {"animal_id": doe, "kind": "JOHNES_FAECES", "stored_frozen": True},
        ],
        on=BOUGHT,
    )
    frozen = next(item for item in taken["samples"] if item["kind"] == "JOHNES_FAECES")
    assert frozen["stored_frozen"] is True
    from app.services.test_results import pending_result_goats

    async with get_sessionmaker()() as db:
        waiting = await pending_result_goats(db, farm_id, [doe], None)
    assert waiting == {}, "a frozen Johne's sample held the release"
    await set_goat(doe, current_bucket="FOUNDATION")
    later = pin(monkeypatch, date(2027, 7, 1))
    await results(
        client,
        headers,
        frozen["id"],
        [lab("JOHNES_PCR", "POSITIVE", resulted_on=later.isoformat())],
    )
    assert [bar.reason for bar in await bars_of(doe)] == ["JOHNES_POSITIVE"]
    (segregate,) = await duties(farm_id, "johnes_segregate")
    assert segregate.animal_id == doe and segregate.due_date == later
    assert len(await duties(farm_id, "johnes_report")) == 1
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, doe)
        assert animal is not None
        assert animal.movement_restricted is False and animal.suspected_scheduled_disease is False
    sold = await client.post(
        f"/api/animals/{doe}/status",
        json={"new_status": "SOLD", "sale_price": 8000},
        headers=headers,
    )
    assert sold.status_code == 409 and sold.json()["reason"] == "SLAUGHTER_ONLY"


# ---------------------------------------------------------------------------
# I9: every reader filters voided rows
# ---------------------------------------------------------------------------
async def test_reads_after_an_arrival_check_never_include_voided_rows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I9 (every reader filters voids): after a voided arrival check and a
    corrected one, the batch page shows only the live inspection and its
    findings, and the voided finding no longer holds the release guard."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    wrong = await arrival(
        client, headers, batch_id, [goat_row(goats[0], findings=["ABSCESS"])], on=BOUGHT
    )
    voided = await client.post(
        f"/api/quarantine/arrival-inspections/{wrong['inspection']['id']}/void",
        json={"reason": "Wrong goat"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    await arrival(client, headers, batch_id, [goat_row(goats[0])], on=BOUGHT)
    shown = await client.get(f"/api/quarantine/batches/{batch_id}", headers=headers)
    assert shown.status_code == 200, shown.text
    body: dict[str, Any] = shown.json()
    assert len(body["inspections"]) == 1
    assert body["goats"][0]["findings"] == []
    async with get_sessionmaker()() as db:
        findings = list(
            (
                await db.execute(
                    select(QuarantineFinding).where(QuarantineFinding.animal_id == goats[0])
                )
            ).scalars()
        )
        inspections = list(
            (
                await db.execute(
                    select(QuarantineInspection).where(
                        QuarantineInspection.purchase_batch_id == batch_id
                    )
                )
            ).scalars()
        )
    assert [finding.voided_at is not None for finding in findings] == [True]
    assert sorted(inspection.voided_at is None for inspection in inspections) == [False, True]


# ---------------------------------------------------------------------------
# R40 (1)-(2): an RBPT reactor's investigation closes only on confirmations
# ---------------------------------------------------------------------------
async def test_an_orchitis_sire_who_reacts_on_rbpt_is_not_cleared_by_two_negative_rbpts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40 (1)-(2) ('an RBPT positive or inconclusive goat is ... confirmed by
    iELISA or CFT ... released only with two negative confirmations 30+ days
    apart'), R43. A bought sire with a swollen testicle is RBPT negative on
    day 1; on the day-30 visit his RBPT is POSITIVE (a reactor: the iELISA
    step is booked); on day 31 an RBPT of his is negative. Two
    negative RBPTs 30 days apart must not close his investigation while he
    is a reactor with no negative confirmation: he stays OPEN (barred from
    breeding, the batch held) until two negative iELISA/CFT 30+ days apart.
    (Repair 5, RC12: a case asks one test at a time, so day 31's RBPT is read
    on the confirmation's serum, its iELISA still at the laboratory.)"""
    headers, _farm_id = await farm(client)
    batch_id, sires = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )
    swollen, mate = sires
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), goat_row(mate)],
        on=BOUGHT,
    )
    (first_rbpt,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    await samples(
        client,
        headers,
        first_rbpt.id,
        [{"animal_id": swollen, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
        on=BOUGHT,
    )
    (second_rbpt,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    assert second_rbpt.due_date == BOUGHT + timedelta(days=30)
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
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    assert confirm.title_args["animal_ids"] == [swollen]
    day31 = pin(monkeypatch, second_rbpt.due_date)
    await samples(
        client,
        headers,
        confirm.id,
        [
            {
                "animal_id": swollen,
                "kind": "SERUM",
                "tests": ["IELISA", "RBPT"],
                "results": [lab("RBPT", "NEGATIVE")],
            }
        ],
        on=day31,
    )
    live = [row for row in await investigations_of(swollen) if row.voided_at is None]
    assert [row.status for row in live] == ["OPEN"], (
        "an RBPT reactor's investigation closed NEGATIVE on two negative RBPTs, with his "
        f"iELISA not yet done: {[(row.kind, row.status, row.closed_on) for row in live]}"
    )


# ---------------------------------------------------------------------------
# R39, R28: the cohort and the scan list at their age lines
# ---------------------------------------------------------------------------
async def test_the_day30_visit_asks_rbpt_from_6_months_and_scans_from_3_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R39 (females 6 months+), R19 (2) (scan every female 3 months+), with
    their own ages recorded at arrival (R28): on the day-30 visit a doe
    exactly 6 months old is asked an RBPT and a scan; one a day short of 6
    months only a scan; one a day short of 3 months nothing; a doe of
    unknown age (batch average only) both."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=4, avg_age_months=8)
    from app.utils import add_months

    from .quarantine_v2_helpers import own_age

    six, almost_six, almost_three, unknown = does
    await own_age(six, add_months(DAY30, -6), BOUGHT)
    await own_age(almost_six, add_months(DAY30, -6) + timedelta(days=1), BOUGHT)
    await own_age(almost_three, add_months(DAY30, -3) + timedelta(days=1), BOUGHT)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    asked = (await page(client, headers, visit.id))["asks"]
    kinds: dict[int, set[str]] = {}
    for ask in asked:
        kinds.setdefault(int(ask["animal_id"]), set()).add(str(ask["kind"]))
    assert kinds == {
        six: {"SERUM", "PREGNANCY_SCAN"},
        almost_six: {"PREGNANCY_SCAN"},
        unknown: {"SERUM", "PREGNANCY_SCAN"},
    }, kinds
    assert almost_three not in kinds


# ---------------------------------------------------------------------------
# 'No row fails the form' (design 8, QV-T05)
# ---------------------------------------------------------------------------
async def test_a_pregnant_scan_the_records_cannot_take_is_saved_with_a_vet_review(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PREGNANT scan of five kids (the schema allows 5; the goat profile's
    litter cap is 4) cannot become a pregnancy record: the form still saves
    every row (200), the vet gets the records review, and no breeding record
    is written."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    rows: list[dict[str, object]] = [
        {"animal_id": doe, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]} for doe in does
    ]
    rows.append(
        {
            "animal_id": does[0],
            "kind": "PREGNANCY_SCAN",
            "results": [
                {
                    "test": "PREGNANCY_SCAN",
                    "result": "PREGNANT",
                    "scan_route": "TRANSABDOMINAL",
                    "gestation_day": 60,
                    "kid_count": 5,
                }
            ],
        }
    )
    rows.append(
        {
            "animal_id": does[1],
            "kind": "PREGNANCY_SCAN",
            "results": [{"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}],
        }
    )
    saved = await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)
    assert saved["task_status"] == "DONE"
    (review,) = await duties(farm_id, "quarantine_scan_review")
    assert review.animal_id == does[0]
    from app.models import BreedingRecord

    async with get_sessionmaker()() as db:
        records = (
            await db.execute(
                select(func.count(BreedingRecord.id)).where(BreedingRecord.doe_id == does[0])
            )
        ).scalar_one()
    assert records == 0


# ---------------------------------------------------------------------------
# R84: the round-B revision over realistic rows, both directions
# ---------------------------------------------------------------------------
async def test_the_round_b_revision_downgrades_over_rows_in_every_table_and_upgrades_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-M01 (round B's half), repo rule 3. With rows in all seven new
    tables (an arrival check with findings and an orchitis investigation, a
    sample with its result, a bar) and four deaths: PUT_DOWN with the vet's
    words, CCPP_SUSPECTED with none, and a PREDATION and an OTHER death that
    must not be touched, the downgrade drops the tables and source_flock,
    remaps only the two new causes to OTHER (keeping words, filling them
    only when empty) and restores the narrower CHECK; the upgrade brings the
    tables, the column and the wider CHECK back."""
    from sqlalchemy.exc import DBAPIError

    from .test_quarantine_v2_results_migration import TABLES, _apply, _rolled_back, _tables

    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, sex="M", purpose="BREEDING_SIRE"
    )
    _other_batch, more = await buy_on(client, headers, monkeypatch, BOUGHT, count=3)
    await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(goats[0], findings=["ORCHITIS", "ABSCESS"]),
            goat_row(goats[1]),
            goat_row(goats[2]),
        ],
        on=BOUGHT,
    )
    (rbpt,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    await samples(
        client,
        headers,
        rbpt.id,
        [{"animal_id": goats[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
        on=BOUGHT,
    )
    await _place_bar(goats[1], farm_id, "CCPP_CARRIER", BOUGHT)
    before = await _row_counts()
    assert all(rows > 0 for rows in before.values()), before
    put_down, ccpp, predation, other = more[0], more[1], more[2], goats[2]
    async with _rolled_back() as connection:
        for animal_id, code, words in (
            (put_down, "PUT_DOWN", "Vet's injection after a broken leg"),
            (ccpp, "CCPP_SUSPECTED", None),
            (predation, "PREDATION", "Leopard at night"),
            (other, "OTHER", "Snake bite"),
        ):
            await connection.execute(
                text(
                    "UPDATE animals SET status = 'DEAD', status_date = :day, "
                    "mortality_cause_code = :code, mortality_cause = :words WHERE id = :id"
                ),
                {"day": BOUGHT, "code": code, "words": words, "id": animal_id},
            )
        await connection.execute(
            text("UPDATE animals SET source_flock = 'Bodhan flock' WHERE id = :id"),
            {"id": goats[0]},
        )
        await connection.run_sync(_apply, "downgrade")
        assert not set(TABLES) & await _tables(connection)
        columns = {
            str(row[0])
            for row in await connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'animals'"
                )
            )
        }
        assert "source_flock" not in columns
        causes = {
            int(row[0]): (row[1], row[2])
            for row in await connection.execute(
                text(
                    "SELECT id, mortality_cause_code, mortality_cause FROM animals "
                    "WHERE id = ANY(:ids)"
                ),
                {"ids": [put_down, ccpp, predation, other]},
            )
        }
        assert causes == {
            put_down: ("OTHER", "Vet's injection after a broken leg"),
            ccpp: ("OTHER", "CCPP suspected"),
            predation: ("PREDATION", "Leopard at night"),
            other: ("OTHER", "Snake bite"),
        }
        savepoint = await connection.begin_nested()
        with pytest.raises(DBAPIError):
            await connection.execute(
                text("UPDATE animals SET mortality_cause_code = 'PUT_DOWN' WHERE id = :id"),
                {"id": put_down},
            )
        await savepoint.rollback()
        await connection.run_sync(_apply, "upgrade")
        assert set(TABLES) <= await _tables(connection)
        await connection.execute(
            text("UPDATE animals SET mortality_cause_code = 'PUT_DOWN' WHERE id = :id"),
            {"id": put_down},
        )
        empty = (
            await connection.execute(text("SELECT count(*) FROM animal_breeding_bars"))
        ).scalar_one()
        assert empty == 0
    assert await _row_counts() == before


async def test_voiding_the_result_that_closed_an_investigation_never_fails_on_a_newer_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Design 8 (a correction voids the result and enters a new one) and the
    one-open-investigation index. A sire's orchitis investigation closes on
    two negative serologies 30 days apart, the later confirmed (day 1 RBPT;
    day 31 RBPT and iELISA on one serum: R43 read strictly, repair 1 (RB-20)
    amends this test, which closed it on two RBPTs alone); on day 32 his
    visit RBPT is positive (a new reactor investigation, OPEN). The owner
    then voids the day-31 iELISA (wrong goat's serum): the void must answer
    cleanly (no 500) and leave exactly one OPEN investigation for him: his
    case replayed from day 1 (the orchitis), a reactor since day 32, with its
    confirmation asked; the closed row and the day-32 row are voided."""
    headers, _farm_id = await farm(client)
    batch_id, sires = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )
    swollen, mate = sires
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), goat_row(mate)],
        on=BOUGHT,
    )
    (first_rbpt,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    await samples(
        client,
        headers,
        first_rbpt.id,
        [{"animal_id": swollen, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
        on=BOUGHT,
    )
    (second_rbpt,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    day31 = pin(monkeypatch, second_rbpt.due_date)
    closing = await samples(
        client,
        headers,
        second_rbpt.id,
        [
            {
                "animal_id": swollen,
                "kind": "SERUM",
                "tests": ["RBPT", "IELISA"],
                "results": [lab("RBPT", "NEGATIVE"), lab("IELISA", "NEGATIVE")],
            }
        ],
        on=day31,
    )
    closing_result = next(
        int(row["id"]) for row in closing["samples"][0]["results"] if row["test"] == "IELISA"
    )
    assert [row.status for row in await investigations_of(swollen)] == ["NEGATIVE"]
    visit = await step(batch_id, "quarantine_vet_visit")
    day32 = pin(monkeypatch, day31 + timedelta(days=1))
    await samples(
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
    assert [row.status for row in await investigations_of(swollen)] == ["NEGATIVE", "OPEN"]
    voided = await client.post(
        VOID_RESULT.format(result=closing_result),
        json={"reason": "Wrong goat's serum"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    rows = await investigations_of(swollen)
    live_open = [row for row in rows if row.voided_at is None and row.status == "OPEN"]
    assert len(live_open) == 1
    (case,) = live_open
    assert (case.started_on, case.kind) == (BOUGHT, "ORCHITIS")
    assert all(row.voided_at is not None for row in rows if row.id != case.id)
    async with get_sessionmaker()() as db:
        from app.services.brucellosis_case import is_reactor_case

        assert await is_reactor_case(db, case)
    asks = [
        task
        for task in await goat_steps(batch_id, "quarantine_brucellosis_confirm")
        if swollen in task.title_args["animal_ids"]
    ]
    assert len(asks) == 1 and asks[0].title_args["investigation_id"] == case.id


async def test_voiding_a_mislabelled_sample_asks_that_goat_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /api/health/test-results/samples/{id}/void (its own contract:
    'the duty it answered is not reopened; its goat is asked again by a
    re-sample'), R39 (every cohort member needs her own RBPT). On the day-30
    visit both does' blood goes to the lab; the visit closes. Doe B's tube
    turns out to hold doe A's blood and is voided before any result: B must
    be asked for blood again, or she is left with no brucellosis test and
    nothing on the board asks for one."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    await arrival(client, headers, batch_id, [goat_row(doe) for doe in does], on=BOUGHT)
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
    assert taken["task_status"] == "DONE"
    serum_b = next(
        item
        for item in taken["samples"]
        if item["animal_id"] == does[1] and item["kind"] == "SERUM"
    )
    voided = await client.post(
        f"/api/health/test-results/samples/{serum_b['id']}/void",
        json={"reason": "The tube held doe A's blood"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    asking = [
        task
        for task in await steps(batch_id)
        if task.status == "PENDING"
        and does[1] in (task.title_args or {}).get("animal_ids", [])
        and task.title_key
        in ("quarantine_resample", "quarantine_brucellosis_rbpt", "quarantine_vet_visit")
    ]
    assert asking, "a voided sample's goat was never asked for her blood again"


async def test_an_arrival_weight_above_the_species_cap_is_refused_like_any_weight(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The arrival check writes each goat's weight as her WeightRecord, and
    the day-4 drench doses read it ('a quarantined goat's arrival weight
    counts' for levamisole). POST /api/animals/{id}/weight refuses a weight
    above the goat profile's credible adult cap (150 kg: 'a 999 kg reading on
    a 30-kg doe is not data, and it would poison every eligibility gate');
    the arrival check must refuse it too. A slip of the decimal point (245
    for 24.5 kg) would otherwise put a tenfold levamisole dose on the
    medicine check the crew doses from."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    typo = await client.post(
        f"/api/quarantine/batches/{batch_id}/arrival-inspection",
        json={
            "inspected_on": BOUGHT.isoformat(),
            "footbath_done": True,
            "sexes_apart": True,
            "goats": [goat_row(goats[0], weight_kg="245"), goat_row(goats[1])],
        },
        headers=headers,
    )
    detail = ""
    if typo.status_code == 200:
        levamisole = await register_product(
            client, headers, "Levamisole 3%", ingredients=[("levamisole", 30)]
        )
        pin(monkeypatch, DAY4)
        check = await client.post(
            "/api/health/events/medicine-check",
            json={
                "type": "DEWORMING",
                "animal_ids": [goats[0]],
                "product_ids": [int(levamisole["id"])],
                "route": "ORAL",
            },
            headers=headers,
        )
        detail = f"; the day-4 levamisole line then reads {check.json().get('doses')}"
    assert typo.status_code == 422, f"a 245 kg arrival weight was saved{detail}"
    with_weights = await client.get(f"/api/animals/{goats[0]}", headers=headers)
    assert with_weights.status_code == 200, with_weights.text


async def _pen_acaricide(
    client: httpx.AsyncClient, headers: Headers, goats: list[int], product_id: int, on: date
) -> httpx.Response:
    return await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": goats,
            "type": "TREATMENT",
            "date": on.isoformat(),
            "product_ids": [product_id],
            "tick_check": {"answer": "NOT_COUNTED"},
            "recent_dose_acknowledged": True,
        },
        headers=headers,
    )


async def test_the_skin_repeat_is_not_closed_by_a_treatment_days_after_the_first(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58 (2)-(3) ('the repeat is dated from the latest treatment dose day +
    14'; 'two treatments 14+ days apart'), MLA lice guidelines (a pyrethroid
    does not kill eggs: the second treatment catches the lice that hatch
    after the first). The shed is treated on day 2; rain washes the pour-on
    off and the crew treats again on day 5. The day-5 dose is no repeat: the
    repeat duty (due day 16) must still refuse Done until a treatment 14+
    days after the first."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goats[0], findings=["LICE"]), goat_row(goats[1])],
        on=BOUGHT,
    )
    pour_on = await register_product(
        client,
        headers,
        "Deltamethrin 1.25% pour-on",
        route="TOPICAL",
        ingredients=[("deltamethrin", 12.5)],
        goat=7,
    )
    day2 = pin(monkeypatch, day_of(BOUGHT, 2))
    first = await _pen_acaricide(client, headers, goats, int(pour_on["id"]), day2)
    assert first.status_code == 201, first.text
    skin = await step(batch_id, "quarantine_skin_treatment")
    done = await _complete(client, headers, skin.id)
    assert done.status_code == 200, done.text
    (repeat,) = [t for t in await steps(batch_id) if t.title_key == "quarantine_skin_repeat"]
    assert repeat.due_date == day2 + timedelta(days=14)
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    again = await _pen_acaricide(client, headers, goats, int(pour_on["id"]), day5)
    assert again.status_code == 201, again.text
    # Before its due day the board refuses the Done ('not due yet').
    early = await _complete(client, headers, repeat.id)
    assert early.status_code == 409, early.text
    # On its due day, with no treatment given that day, the crew taps Done:
    # the day-5 re-treatment must not stand in for the 14-day repeat.
    pin(monkeypatch, repeat.due_date)
    on_time = await _complete(client, headers, repeat.id)
    assert on_time.status_code == 409, (
        "the skin repeat closed on its due day with no treatment 14+ days after the first "
        f"(only the day-5 re-treatment): {on_time.status_code} {on_time.text}"
    )
    assert on_time.json().get("reason") == "TREATMENT_RECORD_REQUIRED"


async def test_a_fluke_result_after_day_11_moves_a_fever_goats_day18_catch_ups_off_the_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16 (2)-(3), I5 ('no goat in batch quarantine gets PPR, goat pox,
    FMD ... on or within 6 days after a drench, ... or 6 days before a
    listed drench'). Round A's planner books a fever goat's catch-ups on day
    18; on day 12 the day-1 pooled count comes back with Fasciola eggs, and
    round B's hook books the batch's triclabendazole on day 18. The result
    must re-date her catch-ups off the drench day, as QV-C03 has them when
    the fluke drench is known first: PPR and goat pox on day 25, FMD dose 1
    on day 32 (never on the ET day)."""
    from .quarantine_v2_helpers import listed_on, mark, progress

    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, sex="M")
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats, "tests": ["FEC"]}],
        on=BOUGHT,
    )
    pool_id = int(taken["samples"][0]["id"])
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    hot = goats[0]
    await mark(
        client,
        headers,
        await step(batch_id, "quarantine_ppr_vaccine"),
        [hot],
        ["FEVER"],
        temperature_c=40.6,
    )
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        duty = await step(batch_id, key)
        recorded = await record_reviewed(client, headers, batch_id, duty, on=day11)
        assert recorded.status_code == 201, (key, recorded.text)
    assert [task.due_date for task in await goat_steps(batch_id, "quarantine_catch_up_ppr")] == [
        DAY18
    ]
    day12 = pin(monkeypatch, day_of(BOUGHT, 12))
    await results(
        client,
        headers,
        pool_id,
        [count(0, sedimentation_done=True, fasciola_epg=60, resulted_on=day12.isoformat())],
    )
    fluke = await step(batch_id, "quarantine_fluke_drench")
    assert fluke.due_date == DAY18
    expected = {
        "quarantine_catch_up_ppr": 25,
        "quarantine_catch_up_goat_pox": 25,
        "quarantine_catch_up_fmd": 32,
    }
    for key, day in expected.items():
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, day), [hot])
        ], (key, [(task.due_date, listed_on(task)) for task in booked])


async def test_an_open_scan_never_certifies_without_both_sexes_apart_answers(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R20 (2) ('while no intact male 4 months+ reached her (sexes apart
    confirmed at arrival and day 30 ...)'): a transrectal OPEN scan on day 30
    certifies a bought doe open only when her batch's live arrival check AND
    the day-30 visit both said the sexes were apart. Arrival 'no', visit
    'no', or no arrival check at all: nobody is certified."""
    from app.services.test_results import certifying_open_scans

    headers, farm_id = await farm(client)
    outcomes: dict[str, list[int]] = {}
    for label, at_arrival, at_visit in (
        ("both", True, True),
        ("arrival_no", False, True),
        ("visit_no", True, False),
        ("no_arrival", None, True),
    ):
        batch_id, does = await buy_on(
            client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24
        )
        if at_arrival is not None:
            await arrival(
                client,
                headers,
                batch_id,
                [goat_row(doe) for doe in does],
                on=BOUGHT,
                sexes_apart=at_arrival,
            )
        visit = await step(batch_id, "quarantine_vet_visit")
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
                    "results": [
                        {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                    ],
                },
            ],
            on=DAY30,
            sexes_apart=at_visit,
        )
        outcomes[label] = does
    async with get_sessionmaker()() as db:
        certified = await certifying_open_scans(
            db, farm_id, [doe for does in outcomes.values() for doe in does]
        )
    assert certified == {outcomes["both"][0]: [DAY30]}


# ===========================================================================
# Verification round 2 (the tester's second pass, after repair 1)
# ===========================================================================
DAY20 = day_of(BOUGHT, 20)
DAY39 = day_of(BOUGHT, 39)


async def _counts_form(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    epg: dict[int, int | None],
    *,
    on: date = DAY18,
) -> dict[str, Any]:
    """The batch's day-18 counts form: each goat's count (None: 'no sample
    today'), sampled and resulted on ``on``."""
    pin(monkeypatch, on)
    counts = await step(batch_id, "quarantine_dung_counts")
    rows: list[dict[str, object]] = []
    for goat, value in epg.items():
        if value is None:
            rows.append({"animal_id": goat, "kind": "FEC", "no_sample_reason": "No dung today"})
        else:
            rows.append({"animal_id": goat, "kind": "FEC", "results": [count(value)]})
    return await samples(client, headers, counts.id, rows, on=on)


async def test_an_emptied_one_goat_batchs_positive_count_still_redrenches_its_arrival_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R18 (2): 'If any goat's strongyle EPG on her day-18 count is above 0:
    re-drench the arrival group (every batch of that arrival day)'. A buck
    bought alone (a one-goat batch) at the same market on the same day as
    two does shares their quarantine shed; his day-18 count shows 1,500 EPG,
    so both batches get the day-25 re-drench. He then dies of the worms on
    day 20 (his batch is empty). The does were exposed to the same worms:
    their re-drench must stay (and nothing the farm recorded about it was
    corrected), whatever happened to the goat whose count found them."""
    headers, farm_id = await farm(client)
    buck_batch, (buck,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=18
    )
    doe_batch, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, buck_batch, DAY4)
    await drench_all(client, headers, doe_batch, DAY4)
    await _counts_form(client, headers, monkeypatch, buck_batch, {buck: 1500})
    await _counts_form(client, headers, monkeypatch, doe_batch, {does[0]: 0, does[1]: 0})
    (theirs,) = await goat_steps(doe_batch, "quarantine_redrench")
    assert theirs.due_date == DAY25
    pin(monkeypatch, DAY20)
    dead = await client.post(
        f"/api/animals/{buck}/status",
        json={"new_status": "DEAD", "mortality_cause_code": "PARASITISM"},
        headers=headers,
    )
    assert dead.status_code == 200, dead.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 21))
    again = await task_by_id(theirs.id)
    assert again.status == "PENDING", (
        "the does' re-drench was dropped once the goat whose count found the worms left: "
        f"{again.status} ({again.skip_reason})"
    )


async def test_a_dose_entered_after_the_day18_form_closed_still_owes_her_own_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16 (1) and OD-9 (each goat's own post-drench count, 14+ days after
    her drench). Goat L is ticked 'drench later' on the day-4 record; the
    crew drenches her that evening once she drinks, but her dose (dated day
    4) is entered only on day 20, after the day-18 counts form closed with
    the other goats' counts. She was never asked on day 18 (no drench of hers
    was on file then), so nobody decided against her count: she must be
    owed one (a count catch-up from day 20). Only a person's decision about
    her may stand in for it."""
    headers, farm_id = await farm(client)
    batch_id, (a, b, late) = await buy_on(client, headers, monkeypatch, BOUGHT, count=3)
    pin(monkeypatch, DAY4)
    drench = await step(batch_id, "quarantine_deworm")
    reviewed = await review(client, headers, batch_id, drench, event_date=DAY4.isoformat())
    targets = [goat for goat in reviewed["target_animal_ids"] if goat != late]
    response = await record(
        client, headers, batch_id, drench, targets, on=DAY4, drench_later_ids=[late]
    )
    assert response.status_code == 201, response.text
    taken = await _counts_form(client, headers, monkeypatch, batch_id, {a: 0, b: 0})
    assert taken["task_status"] == "DONE"
    pin(monkeypatch, DAY20)
    await treat(
        farm_id, late, ["fenbendazole"], DAY4, product="Fenbendazole", event_type="DEWORMING"
    )
    await sweep(monkeypatch, farm_id, DAY20)
    owed = [
        task
        for key in ("quarantine_count_catch_up", "quarantine_redrench_counts")
        for task in await goat_steps(batch_id, key)
        if late in (task.title_args or {}).get("animal_ids", [])
    ]
    assert [task.due_date for task in owed] == [DAY20], (
        "a goat whose drench reached the records after the day-18 form closed is never counted"
    )


async def test_eggs_after_the_redrench_still_make_her_meat_only_after_the_finder_batch_emptied(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R18 (2) and R35 together. The one-goat buck batch's day-18 count
    (1,500 EPG) re-drenches both batches of the arrival day; the does are
    re-drenched on day 25 and the buck dies on day 26. Doe 0's own count
    after the re-drench (day 39) still shows eggs: she is meat only
    (EGGS_AFTER_REDRENCH), whatever became of the goat whose count started
    the re-drench, and her count is the re-drench's count, not a first
    failed count that books her yet another drench."""
    headers, farm_id = await farm(client)
    buck_batch, (buck,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=18
    )
    doe_batch, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, buck_batch, DAY4)
    await drench_all(client, headers, doe_batch, DAY4)
    await _counts_form(client, headers, monkeypatch, buck_batch, {buck: 1500})
    await _counts_form(client, headers, monkeypatch, doe_batch, {does[0]: 0, does[1]: 0})
    (redrench,) = await goat_steps(doe_batch, "quarantine_redrench")
    pin(monkeypatch, DAY25)
    given = await record_reviewed(client, headers, doe_batch, redrench, on=DAY25)
    assert given.status_code == 201, given.text
    pin(monkeypatch, day_of(BOUGHT, 26))
    dead = await client.post(
        f"/api/animals/{buck}/status",
        json={"new_status": "DEAD", "mortality_cause_code": "PARASITISM"},
        headers=headers,
    )
    assert dead.status_code == 200, dead.text
    await sweep(monkeypatch, farm_id, DAY39)
    asks = [
        task
        for key in ("quarantine_redrench_counts", "quarantine_count_catch_up")
        for task in await goat_steps(doe_batch, key)
        if does[0] in (task.title_args or {}).get("animal_ids", [])
    ]
    assert len(asks) == 1, [(task.title_key, task.due_date) for task in asks]
    taken = await samples(
        client,
        headers,
        asks[0].id,
        [{"animal_id": does[0], "kind": "FEC", "results": [count(400)]}],
        on=DAY39,
    )
    assert sample_of(taken, does[0], "FEC")["results"][0]["result"] == "POSITIVE"
    assert [bar.reason for bar in await bars_of(does[0]) if bar.voided_at is None] == [
        "EGGS_AFTER_REDRENCH"
    ], "eggs on her count after the re-drench did not make her meat only (R35)"


async def test_an_after_redrench_count_corrected_to_positive_after_release_makes_her_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R35 and design 8 ('a correction voids the result and enters a new one
    on the same sample'), as R45 (7) reads a late Johne's result: a result
    entered after she left the shed applies the same rules. Doe 0's day-18
    count (300 EPG) re-drenches the batch on day 25; her re-drench count on
    day 39 is entered as 0 by mistake and the does leave quarantine. On day
    47 the vet corrects it: the lab slip said 400. She is still passing eggs
    after the re-drench, so she is meat only and never bred
    (EGGS_AFTER_REDRENCH), wherever she is now; voiding a positive lifts the
    bar, so entering one must place it."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await _counts_form(client, headers, monkeypatch, batch_id, {does[0]: 300, does[1]: 0})
    (redrench,) = await goat_steps(batch_id, "quarantine_redrench")
    pin(monkeypatch, DAY25)
    given = await record_reviewed(client, headers, batch_id, redrench, on=DAY25)
    assert given.status_code == 201, given.text
    await sweep(monkeypatch, farm_id, DAY39)
    (after,) = [
        task
        for task in await goat_steps(batch_id, "quarantine_redrench_counts")
        if does[0] in (task.title_args or {}).get("animal_ids", [])
    ]
    taken = await samples(
        client,
        headers,
        after.id,
        [{"animal_id": does[0], "kind": "FEC", "results": [count(0)]}],
        on=DAY39,
    )
    misread = sample_of(taken, does[0], "FEC")
    assert [bar for bar in await bars_of(does[0]) if bar.voided_at is None] == []
    # They leave the quarantine shed (the pens the batch release moves them to).
    for doe in does:
        await set_goat(doe, current_bucket="FOUNDATION")
    pin(monkeypatch, day_of(BOUGHT, 47))
    await void_result(client, headers, int(misread["results"][0]["id"]), "The slip read 400, not 0")
    corrected = await results(client, headers, int(misread["id"]), [count(400)])
    assert result_id_of(corrected) != int(misread["results"][0]["id"])
    assert [bar.reason for bar in await bars_of(does[0]) if bar.voided_at is None] == [
        "EGGS_AFTER_REDRENCH"
    ], "a positive count after the re-drench, entered once she left the shed, placed no bar"
    service = await client.post(
        f"/api/animals/{does[0]}/move", json={"to_bucket": "BREEDING"}, headers=headers
    )
    assert service.status_code == 409 and service.json()["reason"] == "BREEDING_BARRED"


async def test_a_feverish_arrival_with_no_fast_breathing_is_not_discounted_by_a_cooler_retake(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2 (1) ('A 40.0 C+ reading with fast breathing alone is re-taken once
    the goat is cool') and the plan's crew procedure P2 (3) ('A hot goat
    breathing fast but with no other sign: take it again once it is cool').
    The re-take is the heat-stress exception for a goat panting after the
    journey. A goat at 40.6 C that is NOT breathing fast is feverish
    whatever a later reading says: the vet within 24 hours and a blood smear
    for tick fever (R61: 'a blood smear for any pale or feverish arrival').
    The panting goat re-taken at 39.6 C stays the exception (QV-S08). The
    server may refuse the re-take of a goat that was not breathing fast (422,
    the form then sends her reading alone) or keep it as a note: either way
    her fever counts."""
    headers, farm_id = await farm(client)
    batch_id, (quiet, panting, well) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24
    )
    panting_row = goat_row(
        panting, temperature_c="40.3", recheck_temperature_c="39.6", hold_signs=["FAST_BREATHING"]
    )
    body: dict[str, object] = {
        "inspected_on": BOUGHT.isoformat(),
        "footbath_done": True,
        "sexes_apart": True,
        "goats": [
            goat_row(quiet, temperature_c="40.6", recheck_temperature_c="39.7"),
            panting_row,
            goat_row(well),
        ],
    }
    path = f"/api/quarantine/batches/{batch_id}/arrival-inspection"
    first = await client.post(path, json=body, headers=headers)
    if first.status_code == 422:
        # The re-take refused for a goat not breathing fast: her reading alone.
        body["goats"] = [goat_row(quiet, temperature_c="40.6"), panting_row, goat_row(well)]
        first = await client.post(path, json=body, headers=headers)
    assert first.status_code == 200, first.text
    fever = await duties(farm_id, "quarantine_fever_vet")
    assert [task.animal_id for task in fever] == [quiet], (
        "a goat at 40.6 C with no fast breathing had her fever discounted by a re-take"
    )
    smears = await goat_steps(batch_id, "quarantine_blood_smear")
    assert [sorted(task.title_args["animal_ids"]) for task in smears] == [[quiet]]


# ===========================================================================
# Verification round 3 (the tester's third pass, after repair 2)
# ===========================================================================
_MEAT_SALE = {"new_status": "SOLD", "sale_price": 8000, "removal_reference": "Vet cert 4/2027"}
_TO_SLAUGHTER = {
    "new_status": "CULLED",
    "cull_destination": "LICENSED_SLAUGHTERHOUSE",
    "removal_reference": "DVO letter 12/2027",
}


async def _status_change(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, body: dict[str, object]
) -> httpx.Response:
    return await client.post(f"/api/animals/{animal_id}/status", json=body, headers=headers)


async def _redrench_given(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch, batch_id: int
) -> date:
    """The batch's PENDING re-drench recorded on its due day (its reviewed
    goats)."""
    (redrench,) = await goat_steps(batch_id, "quarantine_redrench")
    pin(monkeypatch, redrench.due_date)
    given = await record_reviewed(client, headers, batch_id, redrench, on=redrench.due_date)
    assert given.status_code == 201, given.text
    return redrench.due_date


async def _day30_visit(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    rbpt: dict[int, str],
) -> dict[str, Any]:
    """The day-30 visit: each doe's RBPT and an OPEN transrectal scan, the
    sexes kept apart."""
    pin(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    rows: list[dict[str, object]] = []
    for goat, outcome in rbpt.items():
        rows.append(
            {
                "animal_id": goat,
                "kind": "SERUM",
                "tests": ["RBPT"],
                "results": [lab("RBPT", outcome)],
            }
        )
        rows.append(
            {
                "animal_id": goat,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
        )
    return await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)


async def _after_redrench_counts(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    epg: dict[int, int],
) -> None:
    """The batch's re-drench counts (14 days after the re-drench)."""
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    pin(monkeypatch, after.due_date)
    rows: list[dict[str, object]] = [
        {"animal_id": goat, "kind": "FEC", "results": [count(value)]} for goat, value in epg.items()
    ]
    await samples(client, headers, after.id, rows, on=after.due_date)


async def _past_day45_and_withdrawals(animal_ids: list[int]) -> date:
    from app.models import HealthEvent

    async with get_sessionmaker()() as db:
        held = (
            await db.execute(
                select(func.max(HealthEvent.withdrawal_until)).where(
                    HealthEvent.animal_id.in_(animal_ids)
                )
            )
        ).scalar_one()
    floor = day_of(BOUGHT, 50)
    return max(floor, held + timedelta(days=1)) if held is not None else floor


async def test_a_cohort_doe_is_not_sold_live_while_a_confirmed_positive_pen_mate_is_in_the_shed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40 (2)-(4) and repair 2's meat-sale rule. Two 24-month does share the
    quarantine shed. Doe 0 still passes worm eggs after the re-drench (meat
    only, R35); doe 1 reacts on her day-30 RBPT and her iELISA comes back
    POSITIVE: a confirmed brucellosis positive, still in the shed awaiting
    the DVO's slaughter order. Doe 0 is in the brucellosis cohort (a female
    6 months+), exposed to a confirmed Brucella melitensis shedder: by R40
    (4) the cohort is retested 30+ days after the positive left and only
    then released. Repair 2 holds her meat sale while a pen-mate's case is
    OPEN; a CONFIRMED pen-mate is the stronger exposure, so her live sale
    must wait too (BRUCELLOSIS_PENDING), at least until the positive has
    left and the cohort retest is negative."""
    headers, _farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await _counts_form(client, headers, monkeypatch, batch_id, {does[0]: 150, does[1]: 0})
    await _redrench_given(client, headers, monkeypatch, batch_id)
    await _day30_visit(
        client, headers, monkeypatch, batch_id, {does[0]: "NEGATIVE", does[1]: "POSITIVE"}
    )
    await _after_redrench_counts(client, headers, monkeypatch, batch_id, {does[0]: 50, does[1]: 0})
    assert [bar.reason for bar in await bars_of(does[0]) if bar.voided_at is None] == [
        "EGGS_AFTER_REDRENCH"
    ]
    # Doe 1's confirmation: iELISA POSITIVE.
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    confirmed_on = pin(monkeypatch, day_of(BOUGHT, 40))
    taken = await samples(
        client,
        headers,
        confirm.id,
        [{"animal_id": does[1], "kind": "SERUM", "tests": ["IELISA"]}],
        on=confirmed_on,
    )
    await results(client, headers, taken["samples"][0]["id"], [lab("IELISA", "POSITIVE")])
    assert [row.status for row in await investigations_of(does[1]) if row.voided_at is None] == [
        "POSITIVE"
    ]
    assert [bar.reason for bar in await bars_of(does[1]) if bar.voided_at is None] == [
        "BRUCELLOSIS_POSITIVE"
    ]
    # Past day 45 and every withdrawal; doe 1 is still in the shed.
    pin(monkeypatch, await _past_day45_and_withdrawals(does))
    sold = await _status_change(client, headers, does[0], _MEAT_SALE)
    assert sold.status_code == 409, (
        "a cohort doe was sold live while a confirmed brucellosis positive shared her shed "
        f"and before any cohort retest: {sold.status_code} {sold.text}"
    )
    assert sold.json()["reason"] == "SLAUGHTER_ONLY", sold.text
    assert sold.json()["params"]["problem"] == "BRUCELLOSIS_PENDING", sold.text


async def test_a_finders_count_resulted_after_her_one_goat_batch_emptied_redrenches_the_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R18 (2) and repair 2's D4 fix, from the other side: the buck bought
    alone (a one-goat batch) gives his day-18 dung on day 18, but the lab's
    count (1,500 EPG) comes back only on day 21, after he died of the worms
    on day 20 (his batch is empty). The does bought with him on the same day
    shared his shed: the result, entered on his empty batch's step, still
    books their day-25 re-drench."""
    headers, farm_id = await farm(client)
    buck_batch, (buck,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=18
    )
    doe_batch, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, buck_batch, DAY4)
    await drench_all(client, headers, doe_batch, DAY4)
    pin(monkeypatch, DAY18)
    his = await step(buck_batch, "quarantine_dung_counts")
    taken = await samples(
        client, headers, his.id, [{"animal_id": buck, "kind": "FEC", "tests": ["FEC"]}], on=DAY18
    )
    await _counts_form(client, headers, monkeypatch, doe_batch, {does[0]: 0, does[1]: 0})
    assert await goat_steps(doe_batch, "quarantine_redrench") == []
    pin(monkeypatch, DAY20)
    dead = await _status_change(
        client, headers, buck, {"new_status": "DEAD", "mortality_cause_code": "PARASITISM"}
    )
    assert dead.status_code == 200, dead.text
    pin(monkeypatch, day_of(BOUGHT, 21))
    await results(client, headers, sample_of(taken, buck, "FEC")["id"], [count(1500)])
    theirs = await goat_steps(doe_batch, "quarantine_redrench")
    assert [task.due_date for task in theirs] == [DAY25], (
        "a count resulted after the finder's batch emptied never re-drenched the goats "
        f"bought with him: {[(task.title_key, task.due_date) for task in theirs]}"
    )
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 22))
    (again,) = await goat_steps(doe_batch, "quarantine_redrench")
    assert again.id == theirs[0].id


def _pin_everywhere(monkeypatch: pytest.MonkeyPatch, day: date) -> date:
    """One business day for every app module that imported the farm clock
    (the kidding and breeding routes too), on top of round A's ``pin``."""
    import sys

    from app import utils

    def frozen(*_args: object, **_kwargs: object) -> date:
        return day

    frozen.herdly_frozen = True  # type: ignore[attr-defined]
    # The clock every module imported, read before the loop replaces
    # app.utils' own (round 4: the later modules were left on the real day).
    imported = utils.today
    for name, module in list(sys.modules.items()):
        if not name.startswith("app.") or module is None:
            continue
        clock = getattr(module, "today", None)
        if clock is imported or getattr(clock, "herdly_frozen", False):
            monkeypatch.setattr(module, "today", frozen)
    return pin(monkeypatch, day)


async def _live_bar_reasons(animal_id: int) -> list[str]:
    return [bar.reason for bar in await bars_of(animal_id) if bar.voided_at is None]


async def test_kids_born_in_the_ward_after_their_dams_johnes_positive_are_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R45 (4) ('Kids born in the ward before she left are meat only') and
    the repair plan's D3 (MEAT_ONLY_LITTER on her ward-born kids while she
    carries a live JOHNES_POSITIVE). A doe bought heavily pregnant gives her
    own day-1 dung for the Johne's PCR; the lab's POSITIVE comes back on day
    10. A Johne's positive cannot go for slaughter while she is pregnant
    (PCA r. 3(2)), so she stays in the ward and kids there on day 21: the
    usual way a positive's kids come to be born in the ward. Her kids are
    meat only from birth (MAP passes to kids in the womb and in colostrum):
    each carries MEAT_ONLY_LITTER, so none is ever bred."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    from .quarantine_v2_helpers import buy

    batch_id, does = await buy(client, headers, BOUGHT, count=2, avg_age_months=24)
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": does[0],
            "estimated_service_date": (BOUGHT - timedelta(days=130)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": does},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in does),
        ],
        on=BOUGHT,
    )
    own = {
        row["animal_id"]: row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES"
    }
    _pin_everywhere(monkeypatch, day_of(BOUGHT, 10))
    await results(client, headers, own[does[0]], [lab("JOHNES_PCR", "POSITIVE")])
    assert await _live_bar_reasons(does[0]) == ["JOHNES_POSITIVE"]
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 21))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": kidded_on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "M"}, {"sex": "F"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        kids = list(
            (
                await db.execute(select(Animal).where(Animal.dam_id == does[0]).order_by(Animal.id))
            ).scalars()
        )
    assert len(kids) == 2
    assert {kid.current_bucket for kid in kids} == {"QUARANTINE"}
    # The next day's cadence sweep has run too: the bar is not merely late.
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 22))
    found = {kid.tag_number: await _live_bar_reasons(kid.id) for kid in kids}
    assert all(reasons == ["MEAT_ONLY_LITTER"] for reasons in found.values()), (
        f"kids born in the ward to a Johne's positive dam carry no meat-only bar: {found}"
    )


async def test_kids_born_in_the_ward_before_their_dams_johnes_result_are_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control of the case above (R45 (4), D3): the doe kids on day 5,
    before her Johne's PCR comes back POSITIVE on day 10; the result places
    MEAT_ONLY_LITTER on both kids, and voiding it (a mislabelled pot) lifts
    their bars with hers."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    from .quarantine_v2_helpers import buy

    batch_id, does = await buy(client, headers, BOUGHT, count=2, avg_age_months=24)
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": does[0],
            "estimated_service_date": (BOUGHT - timedelta(days=145)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": does},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in does),
        ],
        on=BOUGHT,
    )
    own = {
        row["animal_id"]: row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES"
    }
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 5))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": kidded_on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "M"}, {"sex": "F"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    _pin_everywhere(monkeypatch, day_of(BOUGHT, 10))
    positive = await results(client, headers, own[does[0]], [lab("JOHNES_PCR", "POSITIVE")])
    async with get_sessionmaker()() as db:
        kids = list(
            (
                await db.execute(
                    select(Animal.id).where(Animal.dam_id == does[0]).order_by(Animal.id)
                )
            ).scalars()
        )
    assert len(kids) == 2
    assert [await _live_bar_reasons(kid) for kid in kids] == [["MEAT_ONLY_LITTER"]] * 2
    await void_result(client, headers, result_id_of(positive), "Pot 4 was another goat's")
    assert await _live_bar_reasons(does[0]) == []
    assert [await _live_bar_reasons(kid) for kid in kids] == [[], []]


async def test_a_retake_for_a_goat_breathing_fast_with_a_cough_is_refused_and_her_fever_counts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2 (1) 'fast breathing alone' (repair 2): a hot goat breathing fast
    AND coughing is no heat-stress case. Her re-take once cool is refused
    (422 naming her, nothing written); sent alone, her 40.4 C reading with
    the signs counts: the vet within 24 hours with the scheduled-disease
    warning, and a blood smear."""
    headers, farm_id = await farm(client)
    batch_id, (coughing, well) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    tags = {}
    async with get_sessionmaker()() as db:
        for goat in (coughing, well):
            animal = await db.get(Animal, goat)
            assert animal is not None
            tags[goat] = animal.tag_number
    before = await _row_counts()
    path = f"/api/quarantine/batches/{batch_id}/arrival-inspection"
    hot = goat_row(
        coughing,
        temperature_c="40.4",
        recheck_temperature_c="39.5",
        hold_signs=["FAST_BREATHING", "COUGH"],
    )
    body: dict[str, object] = {
        "inspected_on": BOUGHT.isoformat(),
        "footbath_done": True,
        "sexes_apart": True,
        "goats": [hot, goat_row(well)],
    }
    refused = await client.post(path, json=body, headers=headers)
    assert refused.status_code == 422, refused.text
    assert tags[coughing] in refused.text
    assert await _row_counts() == before
    hot.pop("recheck_temperature_c")
    taken = await client.post(path, json=body, headers=headers)
    assert taken.status_code == 200, taken.text
    fever = await duties(farm_id, "quarantine_fever_vet")
    assert [(task.animal_id, task.title_key) for task in fever] == [
        (coughing, "quarantine_fever_vet")
    ]
    assert fever[0].title_args.get("signs"), fever[0].title_args
    smears = await goat_steps(batch_id, "quarantine_blood_smear")
    assert [sorted(task.title_args["animal_ids"]) for task in smears] == [[coughing]]


async def test_a_reactor_in_the_other_batch_of_the_arrival_day_holds_a_cohort_doe_meat_sale(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repair 2's group rule across batches (R40 (2), OD-3: a batch is the
    arrival group). Doe X (batch B1) and does Y, Z (batch B2) are bought at
    the same market on the same day and share the shed. Y still passes worm
    eggs after the re-drench (meat only); X reacts on her day-30 RBPT and
    her confirmation is not in. Y is in the brucellosis cohort, so her live
    meat sale waits (BRUCELLOSIS_PENDING) while X's case is open, whichever
    batch X was bought in."""
    headers, _farm_id = await farm(client)
    b1, (x,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    b2, (y, z) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, b1, DAY4)
    await drench_all(client, headers, b2, DAY4)
    await _counts_form(client, headers, monkeypatch, b1, {x: 0})
    await _counts_form(client, headers, monkeypatch, b2, {y: 150, z: 0})
    await _redrench_given(client, headers, monkeypatch, b1)
    await _redrench_given(client, headers, monkeypatch, b2)
    await _day30_visit(client, headers, monkeypatch, b1, {x: "POSITIVE"})
    await _day30_visit(client, headers, monkeypatch, b2, {y: "NEGATIVE", z: "NEGATIVE"})
    await _after_redrench_counts(client, headers, monkeypatch, b1, {x: 0})
    await _after_redrench_counts(client, headers, monkeypatch, b2, {y: 50, z: 0})
    assert await _live_bar_reasons(y) == ["EGGS_AFTER_REDRENCH"]
    assert [row.status for row in await investigations_of(x) if row.voided_at is None] == ["OPEN"]
    pin(monkeypatch, await _past_day45_and_withdrawals([x, y, z]))
    sold = await _status_change(client, headers, y, _MEAT_SALE)
    assert sold.status_code == 409, sold.text
    assert sold.json()["params"]["problem"] == "BRUCELLOSIS_PENDING", sold.text


async def test_a_conception_found_in_the_shed_withdraws_a_certified_does_live_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R20 (2): a female is certified open only 'while no intact male 4
    months+ reached her (... no conception after purchase in the cycle)'.
    Doe 0's transrectal OPEN scan on day 30 certifies her, so her live goat
    pox catch-up is booked in quarantine. Later that day doe 1's scan shows
    her PREGNANT at gestation day 26: a service on day 5, after the purchase:
    a male reached the females in the shed. Doe 0 may then be in very early
    pregnancy (a scan cannot see it yet), so her OPEN scan no longer
    certifies her: her untouched live goat pox catch-up is withdrawn (owed
    after release), never given in quarantine."""
    from .quarantine_v2_helpers import listed_on, progress

    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    await arrival(client, headers, batch_id, [goat_row(goat) for goat in does], on=BOUGHT)
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=25)
    await sweep(monkeypatch, farm_id, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    open_scan = {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
    await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": does[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
            {"animal_id": does[0], "kind": "PREGNANCY_SCAN", "results": [open_scan]},
        ],
        on=DAY30,
        sexes_apart=True,
    )
    (catch_up,) = await goat_steps(batch_id, "quarantine_catch_up_goat_pox")
    assert listed_on(catch_up) == [does[0]]
    pregnant = {
        "test": "PREGNANCY_SCAN",
        "result": "PREGNANT",
        "scan_route": "TRANSRECTAL",
        "gestation_day": 26,
    }
    await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": does[1], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
            {"animal_id": does[1], "kind": "PREGNANCY_SCAN", "results": [pregnant]},
        ],
        on=DAY30,
        sexes_apart=True,
    )
    assert [task.title_key for task in await duties(farm_id, "quarantine_record_pregnancy_owner")]
    async with get_sessionmaker()() as db:
        from app.services.test_results import certifying_open_scans

        assert await certifying_open_scans(db, farm_id, does) == {}
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 31))
    still = [
        task
        for task in await goat_steps(batch_id, "quarantine_catch_up_goat_pox")
        if does[0] in listed_on(task)
    ]
    assert still == [], (
        "a live goat pox dose stays booked in quarantine for a doe whose open scan no longer "
        f"certifies her (a conception was found in the shed): {[(t.id, t.due_date) for t in still]}"
    )


async def test_a_pooled_baseline_without_its_fluke_test_never_stands_for_no_fluke_eggs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R4 and the register's day-1 row: the pooled dung sample from 10 goats
    before any drench is tested for worm eggs per gram, BY SEDIMENTATION
    (Fasciola, amphistome) and for oocysts; Fasciola eggs mean triclabendazole
    12 mg/kg from day 18 (R16 (2)). The repair plan's IR20 treats a batch
    with no pre-drench baseline presumptively (the fluke drench, owner-
    skippable), the conservative reading where the register is silent. Here
    the lab returns the day-1 pool with a strongyle count only: no
    sedimentation was done, so nobody knows whether the batch carries liver
    fluke. That result must not stand for 'no Fasciola eggs': either the
    server refuses a pooled baseline without its sedimentation (422), or the
    batch gets the presumptive fluke drench like a batch whose baseline was
    missed."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24)
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": does},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in does),
        ],
        on=BOUGHT,
    )
    pool = sample_of(taken, None, "FEC_POOLED")
    pin(monkeypatch, day_of(BOUGHT, 3))
    entered = await client.post(
        RESULTS.format(sample=pool["id"]),
        json={"results": [count(300, sedimentation_done=False)]},
        headers=headers,
    )
    if entered.status_code == 422:
        return  # the server asks for the sedimentation test: no silent 'no fluke'.
    assert entered.status_code == 200, entered.text
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await sweep(monkeypatch, farm_id, DAY18)
    fluke = [
        task
        for task in await steps(batch_id)
        if task.title_key == "quarantine_fluke_drench" and task.status == "PENDING"
    ]
    assert fluke, (
        "a pooled baseline with no sedimentation (Fasciola never looked for) was taken as "
        "'no fluke eggs': no fluke drench, not even the presumptive one"
    )


async def test_an_arrival_with_white_eyelids_on_the_famacha_card_gets_the_blood_smear(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R61 and pa-02 (6): 'A blood smear for any pale or feverish arrival'
    (tick fevers: babesiosis, anaplasmosis and theileriosis all make a goat
    anaemic). The arrival check scores every goat's eyelid on the FAMACHA
    card (R2 (2)): 4 is pale pink and 5 white, the card's own anaemia
    scores. A goat scored FAMACHA 5 is pale, whether or not the crew also
    ticked the 'pale eyelids' box: she gets the smear. A goat scored 2 with
    no finding gets none."""
    headers, _farm_id = await farm(client)
    batch_id, (white, red) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(white, famacha=5), goat_row(red, famacha=2)],
        on=BOUGHT,
    )
    smears = await goat_steps(batch_id, "quarantine_blood_smear")
    assert [sorted(task.title_args["animal_ids"]) for task in smears] == [[white]], (
        "a goat with FAMACHA 5 (white eyelids) at arrival gets no blood smear for tick fever: "
        f"{[(task.id, task.title_args.get('animal_ids')) for task in smears]}"
    )


# ===========================================================================
# Verification round 4 (the tester's fourth pass, after repair 3)
# ===========================================================================
_PPR_SUSPECTED = {
    "movement_restricted": True,
    "restriction_reason": "PPR suspected in the shed",
    "suspected_scheduled_disease": True,
    "suspected_disease": "PPR",
}
_CASE_ROUND_B_TABLES = ("brucellosis_investigations", "animal_breeding_bars")


async def _live_cases(animal_id: int) -> list[tuple[str, str]]:
    return [
        (row.kind, row.status)
        for row in await investigations_of(animal_id)
        if row.voided_at is None
    ]


async def _status_of(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.status


async def test_r4_a_released_sire_whose_herd_rbpt_reacts_is_never_culled_alive_under_a_ppr_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repair 3's fence (I15 with INVESTIGATION_OPEN) from the herd side:
    the round-3 probe was a quarantine sire with a swollen testicle. Here a
    bought buck released into the herd is kept as a sire (R44); his herd
    RBPT reacts (an open reactor case, the herd duty twin), and then a PPR
    suspicion puts him under a movement restriction. A referenced cull to a
    licensed slaughterhouse must still be refused 409 MOVEMENT_RESTRICTED (a
    suspected PPR goat is never carried alive off the farm while his
    brucellosis case is only open); the vet's put-down is accepted."""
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
    assert await _live_cases(buck) == [("RBPT_REACTOR", "OPEN")]
    await set_goat(buck, **_PPR_SUSPECTED)
    culled = await _status_change(client, headers, buck, {**_TO_SLAUGHTER})
    assert culled.status_code == 409, (
        "a herd sire with an open brucellosis case and a suspected PPR was culled alive to a "
        f"slaughterhouse: {culled.status_code} {culled.text}"
    )
    assert culled.json()["reason"] == "MOVEMENT_RESTRICTED", culled.text
    assert await _status_of(buck) == "ACTIVE"
    put_down = await _status_change(
        client,
        headers,
        buck,
        {"new_status": "DEAD", "mortality_cause_code": "PUT_DOWN", "removal_reference": "VO 11"},
    )
    assert put_down.status_code == 200, put_down.text


async def test_r4_a_positive_of_the_other_same_day_batch_holds_a_cohort_doe_until_her_retest(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repair 3's hold (a confirmed positive still in the ward holds her
    arrival group's cohort, R40 (2)) across two batches bought the same day
    (the arrival group, OD-3): doe X (batch 1, alone) reacts on day 30 and
    her iELISA is POSITIVE; doe Y (batch 2) still passes worm eggs after the
    re-drench (meat only, R35). Y's live meat sale waits while X is in the
    shed; X then leaves CULLED to a licensed slaughterhouse (not put down),
    and the cohort retest 30 days later lands on Y's batch (R40 (4): the
    cohort is retested 30+ days after the reactor left, whatever her exit)
    and holds Y's sale until it is negative."""
    headers, _farm_id = await farm(client)
    first, (doe_x,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_age_months=24)
    second, (doe_y, doe_z) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, first, DAY4)
    await drench_all(client, headers, second, DAY4)
    await _counts_form(client, headers, monkeypatch, first, {doe_x: 0})
    await _counts_form(client, headers, monkeypatch, second, {doe_y: 150, doe_z: 0})
    await _redrench_given(client, headers, monkeypatch, second)
    await _day30_visit(client, headers, monkeypatch, first, {doe_x: "POSITIVE"})
    await _day30_visit(client, headers, monkeypatch, second, {doe_y: "NEGATIVE", doe_z: "NEGATIVE"})
    await _after_redrench_counts(client, headers, monkeypatch, second, {doe_y: 50, doe_z: 0})
    assert await _live_bar_reasons(doe_y) == ["EGGS_AFTER_REDRENCH"]
    (confirm,) = await goat_steps(first, "quarantine_brucellosis_confirm")
    confirmed_on = pin(monkeypatch, day_of(BOUGHT, 40))
    taken = await samples(
        client,
        headers,
        confirm.id,
        [{"animal_id": doe_x, "kind": "SERUM", "tests": ["IELISA"]}],
        on=confirmed_on,
    )
    await results(client, headers, taken["samples"][0]["id"], [lab("IELISA", "POSITIVE")])
    assert [status for _kind, status in await _live_cases(doe_x)] == ["POSITIVE"]
    sale_day = pin(monkeypatch, await _past_day45_and_withdrawals([doe_x, doe_y, doe_z]))
    held = await _status_change(client, headers, doe_y, _MEAT_SALE)
    assert held.status_code == 409, (
        "a cohort doe was sold live while a confirmed positive of her arrival group (the other "
        f"batch bought that day) was in the shed: {held.status_code} {held.text}"
    )
    assert held.json()["params"]["problem"] == "BRUCELLOSIS_PENDING", held.text
    culled = await _status_change(client, headers, doe_x, {**_TO_SLAUGHTER})
    assert culled.status_code == 200, culled.text
    retests = await goat_steps(second, "quarantine_brucellosis_retest")
    assert [sorted(task.title_args["animal_ids"]) for task in retests] == [
        sorted([doe_y, doe_z])
    ], (
        "no cohort retest on the other batch of the arrival group after the confirmed positive "
        f"was culled: {[(task.id, task.title_args) for task in retests]}"
    )
    assert retests[0].due_date == sale_day + timedelta(days=30)
    still = await _status_change(client, headers, doe_y, _MEAT_SALE)
    assert still.status_code == 409, still.text
    assert still.json()["params"]["problem"] == "BRUCELLOSIS_PENDING", still.text
    pin(monkeypatch, retests[0].due_date)
    await samples(
        client,
        headers,
        retests[0].id,
        [
            {"animal_id": goat, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}
            for goat in (doe_y, doe_z)
        ],
        on=retests[0].due_date,
    )
    sold = await _status_change(client, headers, doe_y, _MEAT_SALE)
    assert sold.status_code == 200, sold.text


async def test_r4_a_corrected_pool_with_its_fluke_count_withdraws_the_presumptive_fluke_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repair 3's fluke baseline (R4, R16 (2), IR20) when the lab's
    sedimentation comes in after the strongyle count. The day-1 pool is
    first entered with the strongyle count only, so the drenched batch gets
    the presumptive fluke drench (baseline_missed). The owner then voids it
    and enters the full result: Fasciola 0 means no fluke drench at all (the
    presumptive one is withdrawn, untouched, and never holds the release),
    while Fasciola eggs (a second correction) give the real fluke drench,
    sourced from that result and without the 'given to be safe' clause."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24)
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": does},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in does),
        ],
        on=BOUGHT,
    )
    pool = sample_of(taken, None, "FEC_POOLED")
    pin(monkeypatch, day_of(BOUGHT, 3))
    strongyle_only = await results(
        client, headers, pool["id"], [count(300, sedimentation_done=False)]
    )
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 5))

    def fluke_steps(tasks: list[Task]) -> list[Task]:
        return [task for task in tasks if task.title_key == "quarantine_fluke_drench"]

    (presumptive,) = fluke_steps(await steps(batch_id))
    assert presumptive.status == "PENDING"
    assert (presumptive.title_args or {}).get("baseline_missed") is True
    pin(monkeypatch, day_of(BOUGHT, 6))
    await void_result(
        client, headers, result_id_of(strongyle_only), "The lab's sedimentation came in"
    )
    full = await results(
        client,
        headers,
        pool["id"],
        [count(300, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0)],
    )
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 7))
    after = fluke_steps(await steps(batch_id))
    assert [(task.id, task.status) for task in after] == [(presumptive.id, "SKIPPED")], (
        "the presumptive fluke drench stayed booked after the pool's sedimentation found no "
        f"Fasciola eggs: {[(task.id, task.status, task.title_args) for task in after]}"
    )
    assert after[0].skip_reason == "The record or result that asked for it was corrected"
    await sweep(monkeypatch, farm_id, DAY18)
    assert [task.status for task in fluke_steps(await steps(batch_id))] == ["SKIPPED"]
    # A second correction: the sedimentation did see liver fluke eggs.
    pin(monkeypatch, day_of(BOUGHT, 19))
    await void_result(client, headers, result_id_of(full), "Wrong line of the lab slip")
    fluke_found = await results(
        client,
        headers,
        pool["id"],
        [count(300, sedimentation_done=True, fasciola_epg=200, amphistome_epg=0)],
    )
    real = [task for task in fluke_steps(await steps(batch_id)) if task.status == "PENDING"]
    assert len(real) == 1, [(task.id, task.status) for task in fluke_steps(await steps(batch_id))]
    args = real[0].title_args or {}
    assert not args.get("baseline_missed"), args
    assert args.get("sources") == [f"result:{result_id_of(fluke_found)}"], args


async def test_r4_a_famacha_smear_goes_with_its_voided_arrival_check(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38 (1) with repair 3's FAMACHA smear (R61): a smear booked from a
    FAMACHA 4 score alone (no pale-eyelids finding) is the arrival check's
    own ask, so voiding that check (the card was read for the wrong goat)
    skips it, and the corrected check (FAMACHA 3) books none."""
    headers, _farm_id = await farm(client)
    batch_id, (pale, red) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pin(monkeypatch, BOUGHT)
    out = await arrival(
        client,
        headers,
        batch_id,
        [goat_row(pale, famacha=4), goat_row(red, famacha=2)],
        on=BOUGHT,
    )
    (smear,) = await goat_steps(batch_id, "quarantine_blood_smear")
    assert smear.title_args["animal_ids"] == [pale]
    voided = await client.post(
        f"/api/quarantine/arrival-inspections/{out['inspection']['id']}/void",
        json={"reason": "FAMACHA card read for the wrong goat"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    assert (await task_by_id(smear.id)).status == "SKIPPED"
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(pale, famacha=3), goat_row(red, famacha=2)],
        on=BOUGHT,
    )
    assert await goat_steps(batch_id, "quarantine_blood_smear") == []


async def test_r4_ward_born_kids_recorded_after_their_johnes_positive_dam_left_are_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R45 (4) ('Kids born in the ward before she left are meat only') and
    R45 (7) (a frozen Johne's sample resulted after release), with the
    kidding entered late. A doe bought in kid kids in the quarantine ward on
    day 21, but the kidding is not entered then. The owner had chosen
    'Johne's test not available' (her dung kept frozen), so she was released
    on day 45. On day 50 the frozen sample is PCR POSITIVE (her JOHNES_POSITIVE
    bar). On day 55 the crew enter the kidding with its true date, day 21:
    her two kids were born in the ward, before she left, to a Johne's
    positive dam: each must carry MEAT_ONLY_LITTER (never bred), as it would
    have had the kidding been entered on the day."""
    from app.models import BucketMove

    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    from .quarantine_v2_helpers import buy

    batch_id, (dam, mate) = await buy(client, headers, BOUGHT, count=2, avg_age_months=24)
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": dam,
            "estimated_service_date": (BOUGHT - timedelta(days=130)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [dam, mate]},
            {"animal_id": dam, "kind": "JOHNES_FAECES", "stored_frozen": True},
            {"animal_id": mate, "kind": "JOHNES_FAECES", "stored_frozen": True},
        ],
        on=BOUGHT,
    )
    frozen = {
        row["animal_id"]: row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES"
    }
    # The day-45 release, as the release duty moves them out of QUARANTINE:
    # a doe with an open pregnancy to the pen of her gestation day (174:
    # DELIVERY, pregnancy_bucket_for), her pen-mate to FOUNDATION.
    released_on = day_of(BOUGHT, 45)
    async with get_sessionmaker()() as db:
        for goat, pen in ((dam, "DELIVERY"), (mate, "FOUNDATION")):
            db.add(
                BucketMove(
                    farm_id=farm_id,
                    animal_id=goat,
                    from_bucket="QUARANTINE",
                    to_bucket=pen,
                    effective_date=released_on,
                )
            )
        await db.commit()
    await set_goat(dam, current_bucket="DELIVERY")
    await set_goat(mate, current_bucket="FOUNDATION")
    resulted = _pin_everywhere(monkeypatch, day_of(BOUGHT, 50))
    await results(
        client,
        headers,
        frozen[dam],
        [lab("JOHNES_PCR", "POSITIVE", resulted_on=resulted.isoformat())],
    )
    assert await _live_bar_reasons(dam) == ["JOHNES_POSITIVE"]
    _pin_everywhere(monkeypatch, day_of(BOUGHT, 55))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": day_of(BOUGHT, 21).isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "M"}, {"sex": "F"}],
        },
        headers=headers,
    )
    if kidding.status_code != 201:
        pytest.skip(f"a late kidding dated before the release is refused: {kidding.text}")
    async with get_sessionmaker()() as db:
        kids = list(
            (
                await db.execute(select(Animal.id).where(Animal.dam_id == dam).order_by(Animal.id))
            ).scalars()
        )
    assert len(kids) == 2
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 56))
    found = [await _live_bar_reasons(kid) for kid in kids]
    assert found == [["MEAT_ONLY_LITTER"]] * 2, (
        "kids born in the ward to a Johne's positive dam, entered after she left, carry no "
        f"meat-only bar: {found}"
    )


async def _round_b_rows(farm_id: int) -> dict[str, int]:
    out: dict[str, int] = {}
    async with get_sessionmaker()() as db:
        for table in _CASE_ROUND_B_TABLES:
            out[table] = int(
                (
                    await db.execute(
                        text(f"SELECT count(*) FROM {table} WHERE farm_id = :farm"),
                        {"farm": farm_id},
                    )
                ).scalar_one()
            )
    return out


async def _task_snapshot(farm_id: int) -> list[tuple[int, str, str, str, str]]:
    import json

    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task.id, Task.title_key, Task.status, Task.due_date, Task.title_args)
                .where(Task.farm_id == farm_id)
                .order_by(Task.id)
            )
        ).all()
    return [
        (
            int(task_id),
            str(key),
            str(status),
            due.isoformat() if due is not None else "",
            json.dumps(args or {}, sort_keys=True),
        )
        for task_id, key, status, due, args in rows
    ]


async def test_r4_sweeps_run_again_write_no_case_bar_or_duty_churn(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idempotency of the derived chains (IR16, IR2, IR3): the cadence sweep
    runs every few minutes and re-settles round B's chains. Over a batch with
    every chain live (an open RBPT reactor case with its keep-apart duty and
    confirmation ask, a Johne's positive with her bar and once-only duties,
    a failing count and its re-drench, the presumptive fluke drench, the
    ward skin step and a FAMACHA smear), sweeps run again on the same day
    change nothing at all, and sweeps on the next days add no case or bar
    row (an append-only table re-judged in a loop would grow without end)
    and no second duty of any round-B key."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(does[0]), goat_row(does[1], famacha=5), goat_row(does[2], findings=["TICKS"])],
        on=BOUGHT,
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": does},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in does),
        ],
        on=BOUGHT,
    )
    own = {
        row["animal_id"]: row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES"
    }
    pin(monkeypatch, day_of(BOUGHT, 3))
    await results(
        client,
        headers,
        sample_of(taken, None, "FEC_POOLED")["id"],
        [count(300, sedimentation_done=False)],
    )
    await results(client, headers, own[does[0]], [lab("JOHNES_PCR", "POSITIVE")])
    for goat in does[1:]:
        await results(client, headers, own[goat], [lab("JOHNES_PCR", "NEGATIVE")])
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await _counts_form(
        client, headers, monkeypatch, batch_id, {does[0]: 150, does[1]: 0, does[2]: 0}
    )
    await _day30_visit(
        client,
        headers,
        monkeypatch,
        batch_id,
        {does[0]: "NEGATIVE", does[1]: "POSITIVE", does[2]: "NEGATIVE"},
    )
    assert await _live_cases(does[1]) == [("RBPT_REACTOR", "OPEN")]
    assert await _live_bar_reasons(does[0]) == ["JOHNES_POSITIVE"]
    day31 = day_of(BOUGHT, 31)
    await sweep(monkeypatch, farm_id, day31)
    rows = await _round_b_rows(farm_id)
    tasks = await _task_snapshot(farm_id)
    for _again in range(2):
        await sweep(monkeypatch, farm_id, day31)
        assert await _round_b_rows(farm_id) == rows
        assert await _task_snapshot(farm_id) == tasks, "a same-day sweep changed round B's duties"
    keys = {
        key
        for _id, key, _status, _due, _args in tasks
        if key.startswith(("quarantine_", "brucellosis_", "johnes_", "herd_test"))
    }
    live_before = {
        key: sum(
            1 for _id, other, status, _due, _args in tasks if other == key and status == "PENDING"
        )
        for key in keys
    }
    for later in (day_of(BOUGHT, 32), day_of(BOUGHT, 33)):
        await sweep(monkeypatch, farm_id, later)
        assert await _round_b_rows(farm_id) == rows, "a later sweep re-wrote case or bar rows"
    after = await _task_snapshot(farm_id)
    known = {task_id for task_id, *_rest in tasks}
    new_round_b = [
        (task_id, key, status)
        for task_id, key, status, _due, _args in after
        if task_id not in known and key in keys
    ]
    assert new_round_b == [], f"later sweeps booked round-B duties again: {new_round_b}"
    live_after = {
        key: sum(
            1 for _id, other, status, _due, _args in after if other == key and status == "PENDING"
        )
        for key in keys
    }
    assert live_after == live_before


async def test_r4_qv_b10_a_frozen_positive_after_release_bars_her_ward_born_kids(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B10, the control of the late-entered kidding above: the kidding in
    the ward is entered on the day (day 21, kids in QUARANTINE with her); the
    batch is released on day 45 (the dam and her kids to RECOVERY); her
    frozen Johne's sample is PCR POSITIVE on day 50. Her ward-born kids get
    MEAT_ONLY_LITTER with her bar (R45 (4), (7)). (Whether a pen-mate's kid
    born in the ward before the positive left is meat only too, as OD-19 part
    5's own line reads, is left to the orchestrator: no assertion here.)"""
    from app.models import BucketMove

    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    from .quarantine_v2_helpers import buy

    batch_id, (dam, mate) = await buy(client, headers, BOUGHT, count=2, avg_age_months=24)
    pregnancies = {}
    for goat in (dam, mate):
        made = await client.post(
            "/api/breeding/unrecorded-service",
            json={
                "doe_id": goat,
                "estimated_service_date": (BOUGHT - timedelta(days=130)).isoformat(),
                "confirmed_on": BOUGHT.isoformat(),
            },
            headers=headers,
        )
        assert made.status_code == 201, made.text
        pregnancies[goat] = int(made.json()["id"])
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [dam, mate]},
            {"animal_id": dam, "kind": "JOHNES_FAECES", "stored_frozen": True},
            {"animal_id": mate, "kind": "JOHNES_FAECES", "stored_frozen": True},
        ],
        on=BOUGHT,
    )
    frozen = {
        row["animal_id"]: row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES"
    }
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 21))
    for goat in (dam, mate):
        kidding = await client.post(
            "/api/kidding",
            json={
                "breeding_record_id": pregnancies[goat],
                "date": kidded_on.isoformat(),
                "ease": "NORMAL",
                "kids": [{"sex": "F"}],
            },
            headers=headers,
        )
        assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        kids = {
            goat: [
                int(kid)
                for kid in (
                    await db.execute(
                        select(Animal.id).where(Animal.dam_id == goat).order_by(Animal.id)
                    )
                ).scalars()
            ]
            for goat in (dam, mate)
        }
    released_on = day_of(BOUGHT, 45)
    async with get_sessionmaker()() as db:
        for goat in (dam, mate, *kids[dam], *kids[mate]):
            db.add(
                BucketMove(
                    farm_id=farm_id,
                    animal_id=goat,
                    from_bucket="QUARANTINE",
                    to_bucket="RECOVERY",
                    effective_date=released_on,
                )
            )
        await db.commit()
    for goat in (dam, mate, *kids[dam], *kids[mate]):
        await set_goat(goat, current_bucket="RECOVERY")
    resulted = _pin_everywhere(monkeypatch, day_of(BOUGHT, 50))
    await results(
        client,
        headers,
        frozen[dam],
        [lab("JOHNES_PCR", "POSITIVE", resulted_on=resulted.isoformat())],
    )
    await results(
        client,
        headers,
        frozen[mate],
        [lab("JOHNES_PCR", "NEGATIVE", resulted_on=resulted.isoformat())],
    )
    assert await _live_bar_reasons(dam) == ["JOHNES_POSITIVE"]
    assert [await _live_bar_reasons(kid) for kid in kids[dam]] == [["MEAT_ONLY_LITTER"]]


@pytest.mark.parametrize("missed", ["no_sample_today", "spoiled"])
async def test_r4_a_pool_missed_before_the_drench_still_gets_the_presumptive_fluke_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, missed: str
) -> None:
    """R4 ('before any drench, one pooled dung sample') and IR20 (a batch
    drenched with no live pre-drench baseline gets the presumptive fluke
    drench, owner-skippable; plan D5: 'a missed baseline: a goat of the
    batch has a live farm drench, and no live pooled sample sampled before
    the batch's first drench day carries a result other than SAMPLE_FAILED
    or still awaits one'). On day 1 the crew mark the pool 'no sample today'
    (no dung in the pen that morning), or its pot comes back spoiled on day 3
    (SAMPLE_FAILED); either way the pooled sample is asked again, but nobody
    takes it before the day-4 drench. From the drench on, a pool can no
    longer be the baseline (SAMPLE_TOO_LATE), so the batch's fluke status is
    never established: it must get the presumptive fluke drench from day 18
    (R16 (2)), not wait on a pooled ask that can never be met."""
    headers, farm_id = await farm(client)
    batch_id, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24)
    dung = await step(batch_id, "quarantine_dung_sample")
    pool_row: dict[str, object] = (
        {"animal_id": None, "kind": "FEC_POOLED", "no_sample_reason": "No dung in the pen"}
        if missed == "no_sample_today"
        else {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": does}
    )
    taken = await samples(
        client,
        headers,
        dung.id,
        [pool_row, *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in does)],
        on=BOUGHT,
    )
    if missed == "spoiled":
        pin(monkeypatch, day_of(BOUGHT, 3))
        await results(
            client,
            headers,
            sample_of(taken, None, "FEC_POOLED")["id"],
            [{"test": "FEC", "result": "SAMPLE_FAILED"}],
        )
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await sweep(monkeypatch, farm_id, DAY18)
    fluke = [
        task
        for task in await steps(batch_id)
        if task.title_key == "quarantine_fluke_drench" and task.status == "PENDING"
    ]
    pooled_asks = []
    for task in await steps(batch_id):
        if task.status != "PENDING" or task.title_key not in (
            "quarantine_dung_sample",
            "quarantine_resample",
        ):
            continue
        body = await page(client, headers, task.id)
        if any(ask["kind"] == "FEC_POOLED" for ask in body["open_asks"]):
            pooled_asks.append((task.id, task.title_key, task.due_date.isoformat()))
    assert fluke, (
        "a batch whose day-1 pool was missed and never taken before the drench gets no fluke "
        f"drench on day 18 (pooled asks still open that no sample can meet now: {pooled_asks})"
    )
    assert (fluke[0].title_args or {}).get("baseline_missed") is True


async def test_r4_a_kid_born_in_the_ward_after_its_dams_corrected_move_is_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R45 (4) judged on where the dam was when the kid was born. On day 1
    the owner moves a doe out of quarantine by mistake and straight back (the
    owner's pristine correction, health-09: nothing done yet). She is then
    recorded as bought in kid, her own dung is PCR POSITIVE for Johne's on day
    10, and she kids in the ward on day 21. Her kids were born in the ward to
    a Johne's positive: each carries MEAT_ONLY_LITTER. (The day-1 move out
    and back is no departure from the ward: she kidded there.)"""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    from .quarantine_v2_helpers import buy

    batch_id, (dam, mate) = await buy(client, headers, BOUGHT, count=2, avg_age_months=24)
    for pen in ("FOUNDATION", "QUARANTINE"):
        moved = await client.post(
            f"/api/animals/{dam}/move",
            json={"to_bucket": pen, "history_override": True, "reason": "Wrong pen ticked"},
            headers=headers,
        )
        if moved.status_code != 200:
            pytest.skip(f"the owner's pristine correction is refused here: {moved.text}")
    pin_day2 = _pin_everywhere(monkeypatch, day_of(BOUGHT, 2))
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": dam,
            "estimated_service_date": (BOUGHT - timedelta(days=130)).isoformat(),
            "confirmed_on": pin_day2.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [dam, mate]},
            {"animal_id": dam, "kind": "JOHNES_FAECES"},
            {"animal_id": mate, "kind": "JOHNES_FAECES"},
        ],
        on=pin_day2,
    )
    own = {
        row["animal_id"]: row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES"
    }
    _pin_everywhere(monkeypatch, day_of(BOUGHT, 10))
    await results(client, headers, own[dam], [lab("JOHNES_PCR", "POSITIVE")])
    assert await _live_bar_reasons(dam) == ["JOHNES_POSITIVE"]
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 21))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": kidded_on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "M"}, {"sex": "F"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        kids = list(
            (
                await db.execute(select(Animal).where(Animal.dam_id == dam).order_by(Animal.id))
            ).scalars()
        )
    assert [kid.current_bucket for kid in kids] == ["QUARANTINE", "QUARANTINE"]
    found = [await _live_bar_reasons(kid.id) for kid in kids]
    assert found == [["MEAT_ONLY_LITTER"]] * 2, (
        "kids born in the quarantine ward to a Johne's positive dam carry no meat-only bar "
        f"because the owner once corrected her pen on day 1: {found}"
    )


# ---------------------------------------------------------------------------
# Round 4, second part: a re-drench given the day the failing count is read,
# the shed's one skin treatment across two same-day batches, facts the
# arrival check records and the dosing rules must read, the dashboard's
# suggestions, a Johne's reactor's litter, live exits with a Johne's test
# still open, a fluke finding dated by the lab, a cleared sire, and the
# repair plan's matrix rows that had no test (RB-46 b-e, RB-52 b-c, RB-77)
# ---------------------------------------------------------------------------
async def _four_group_products(client: httpx.AsyncClient, headers: Headers) -> list[int]:
    from .quarantine_v2_helpers import drench_products

    products = await drench_products(client, headers)
    return [products[name] for name in ("fenbendazole", "levamisole", "ivermectin", "closantel")]


async def _pending_of(batch_id: int, *keys: str) -> list[Task]:
    return [
        task
        for task in await steps(batch_id)
        if task.status == "PENDING" and (task.title_key or "") in keys
    ]


def _ids_of(task: Task) -> list[int]:
    return [int(item) for item in (task.title_args or {}).get("animal_ids", [])]


async def _every_other_step_done(batch_id: int) -> None:
    """The crew worked every other prerequisite of the batch's release."""
    from datetime import datetime

    from sqlalchemy import update

    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(
                Task.purchase_batch_id == batch_id,
                Task.status == "PENDING",
                Task.category != "BUCKET_MOVE",
            )
            .values(status="DONE", completed_at=datetime(2027, 4, 10, 6, 0))
        )
        await db.commit()


@pytest.mark.parametrize("counted_on", [25, 28])
async def test_r4_a_re_drench_given_on_its_due_day_is_never_asked_again_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, counted_on: int
) -> None:
    """R18 (2) and R35 when the failing count is sampled and read on the farm
    the same day, on or after day 25 (the day-18 counts taken a week late, or
    a late-drenched goat's own count). The re-drench is then due that very
    day, and the crew gives all four drugs that day, as the duty says. That
    is her re-drench: she must not be asked the four drugs again the same day
    (levamisole 12 mg/kg twice: its safety margin is narrow), and her count
    14 days later is the count after the re-drench, so eggs there make her
    meat only (EGGS_AFTER_REDRENCH), never one more re-drench."""
    headers, farm_id = await farm(client)
    batch_id, (wormy, clean) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=9
    )
    four = await _four_group_products(client, headers)
    pin(monkeypatch, DAY4)
    drench = await step(batch_id, "quarantine_deworm")
    first = await record(
        client, headers, batch_id, drench, [wormy, clean], on=DAY4, product_ids=four
    )
    assert first.status_code == 201, first.text
    read_on = day_of(BOUGHT, counted_on)
    await _counts_form(client, headers, monkeypatch, batch_id, {wormy: 100, clean: 0}, on=read_on)
    redrench = await step(batch_id, "quarantine_redrench")
    given_on = pin(monkeypatch, max(redrench.due_date, read_on))
    given = await record(
        client, headers, batch_id, redrench, [wormy, clean], on=given_on, product_ids=four
    )
    assert given.status_code == 201, given.text
    await sweep(monkeypatch, farm_id, given_on)
    again = [
        (task.title_key, task.due_date.isoformat(), _ids_of(task))
        for task in await _pending_of(
            batch_id, "quarantine_redrench", "quarantine_drench_catch_up", "quarantine_deworm"
        )
    ]
    assert again == [], (
        f"the re-drench was given on {given_on} (its due day {redrench.due_date}, its trigger "
        f"{redrench.title_args.get('trigger_on')}), and the four drugs are asked again: {again}"
    )
    asks = await _pending_of(batch_id, "quarantine_redrench_counts", "quarantine_count_catch_up")
    assert [(task.title_key, sorted(_ids_of(task))) for task in asks] == [
        ("quarantine_redrench_counts", sorted([wormy, clean]))
    ], [(task.title_key, _ids_of(task)) for task in asks]
    after = pin(monkeypatch, asks[0].due_date)
    await samples(
        client,
        headers,
        asks[0].id,
        [
            {"animal_id": wormy, "kind": "FEC", "results": [count(0)]},
            {"animal_id": clean, "kind": "FEC", "results": [count(300)]},
        ],
        on=after,
    )
    assert await _live_bar_reasons(clean) == ["EGGS_AFTER_REDRENCH"]


async def _two_batches_with_ticks(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int, list[int]]:
    """A buck bought alone and two does, the same day; both arrival checks
    find ticks. Returns (buck's batch, buck, does' batch, does)."""
    buck_batch, (buck,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=14
    )
    doe_batch, does = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    await arrival(client, headers, buck_batch, [goat_row(buck, findings=["TICKS"])], on=BOUGHT)
    await arrival(
        client,
        headers,
        doe_batch,
        [goat_row(does[0], findings=["TICKS"]), goat_row(does[1])],
        on=BOUGHT,
    )
    return buck_batch, buck, doe_batch, does


async def _skin_steps(farm_id: int, status: str | None = "PENDING") -> list[Task]:
    found = [
        *await duties(farm_id, "quarantine_skin_treatment", status=status),
        *await duties(farm_id, "quarantine_skin_repeat", status=status),
    ]
    return sorted(found, key=lambda task: task.id)


async def test_r4_a_batch_found_with_ticks_is_not_released_before_the_sheds_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pa-02's acceptance check: 'a batch with one tick-infested goat gets a
    treatment duty and a repeat, and release is refused until both are done'
    (R58). A buck's batch and two does' batch arrive the same day, and each
    arrival check finds ticks. The shed gets one skin treatment (IR1: the
    does' finding joins the step the buck's check booked). Nobody ever treats
    the shed. On day 45 the does' other steps are all done: their release is
    still refused, as it was when each batch had its own step: ticks found on
    one of them were never treated."""
    headers, farm_id = await farm(client)
    _buck_batch, _buck, doe_batch, does = await _two_batches_with_ticks(
        client, headers, monkeypatch
    )
    assert await _skin_steps(farm_id), "no skin treatment was booked"
    from sqlalchemy import update

    pending_before = {task.id for task in await _skin_steps(farm_id)}
    pin(monkeypatch, day_of(BOUGHT, 45))
    await _every_other_step_done(doe_batch)
    # The shed's skin treatment itself was never done, whichever batch holds it.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id.in_(pending_before))
            .values(status="PENDING", completed_at=None)
        )
        await db.commit()
    release = await step(doe_batch, "quarantine_release")
    answer = await _complete(client, headers, release.id)
    async with get_sessionmaker()() as db:
        pens = [(await db.get_one(Animal, doe)).current_bucket for doe in does]
    assert answer.status_code == 409, (
        "a batch whose arrival check found ticks was released into "
        f"{pens} with the shed's skin treatment never done"
    )
    assert pens == ["QUARANTINE", "QUARANTINE"]


async def test_r4_an_emptied_batch_never_takes_away_the_other_batchs_skin_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR1 ('a task is system-skipped only when no cause remains') and R57
    (a shed step survives the batch it is linked to). The same two batches,
    each found with ticks: the buck, alone in his batch, dies on day 2. The
    does' own tick finding still stands, so a skin treatment of the shed is
    still due for them."""
    headers, farm_id = await farm(client)
    _buck_batch, buck, _doe_batch, _does = await _two_batches_with_ticks(
        client, headers, monkeypatch
    )
    pin(monkeypatch, day_of(BOUGHT, 2))
    died = await _status_change(
        client, headers, buck, {"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"}
    )
    assert died.status_code == 200, died.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 3))
    left = await _skin_steps(farm_id)
    assert left, (
        "the does were found with ticks, and the shed's only skin treatment went with the buck's "
        "emptied batch: "
        f"{[(task.id, task.status, task.title_args.get('sources'), task.skip_reason) for task in await _skin_steps(farm_id, None)]}"  # noqa: E501
    )


async def test_r4_a_doe_seen_late_pregnant_at_arrival_gets_no_levamisole_and_no_ppr(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The register's day-4 row ('levamisole 12 mg/kg (not for a doe at day
    100+ or with a filling udder)') and day-11 row ('PPR for every goat ...
    except a doe at day 90+'). The vet ticks 'Visibly late pregnant' for a
    doe on the day-1 arrival check; no pregnancy record exists (the seller
    said nothing). The app already reads that tick as pregnant for a
    slaughter (IR13) and for a scan (D13), so its day-4 dose check marks
    levamisole for her, and the day-11 PPR leaves her out, as both do for a
    doe recorded as bought in kid. An unmarked pen-mate gets both."""
    headers, _farm_id = await farm(client)
    batch_id, (late, plain) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=30
    )
    await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(late, visibly_late_pregnant=True, age_months="30"),
            goat_row(plain, age_months="30"),
        ],
        on=BOUGHT,
    )
    levamisole = await register_product(
        client, headers, "Levamisole 3%", ingredients=[("levamisole", 30)]
    )
    pin(monkeypatch, DAY4)
    drench = await step(batch_id, "quarantine_deworm")
    check = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "animal_ids": [late, plain],
            "task_id": drench.id,
            "product_ids": [int(levamisole["id"])],
            "route": "ORAL",
        },
        headers=headers,
    )
    assert check.status_code == 200, check.text
    marked = [
        caution["animal_id"]
        for caution in check.json()["cautions"]
        if caution["kind"] == "LEVAMISOLE_LATE_PREGNANCY"
    ]
    await drench_all(client, headers, batch_id, DAY4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    listed = await review(client, headers, batch_id, ppr, event_date=day11.isoformat())
    assert (marked, listed["target_animal_ids"]) == ([late], [plain]), (
        "a doe the vet marked visibly late pregnant on day 1: levamisole marked for "
        f"{marked} (expected [{late}]), PPR given to {listed['target_animal_ids']} "
        f"(expected [{plain}])"
    )


async def test_r4_the_dashboard_never_suggests_breeding_or_selling_a_barred_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R72 and design 14: a barred goat is never bred and a slaughter-only
    one never sold live. The dashboard's 'Ready to move' list ('Suggestions
    must never contradict the authoritative write paths', services/dashboard)
    must not send a Johne's positive doe, a meat-only doeling or a kept sire
    with no brucellosis test to BREEDING, nor a Johne's positive male to
    SELL: every one of those is refused when tried. Their unbarred pen-mates
    are still suggested."""
    headers, farm_id = await farm(client)
    _batch, (barred, mate, doeling) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=20
    )
    _males, (sire, sick, market) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, sex="M", avg_age_months=7
    )
    later = _pin_everywhere(monkeypatch, day_of(BOUGHT, 60))
    weighed = later - timedelta(days=1)
    for goat, pen, born, kg in (
        (barred, "FOUNDATION", date(2025, 7, 1), 30.0),
        (mate, "FOUNDATION", date(2025, 7, 1), 30.0),
        (doeling, "FEMALE_KIDS", date(2026, 4, 1), 24.0),
        (sire, "MALE_KIDS", date(2025, 10, 1), 32.0),
        (sick, "MALE_KIDS", date(2026, 8, 20), 26.0),
        (market, "MALE_KIDS", date(2026, 8, 20), 26.0),
    ):
        await set_goat(goat, current_bucket=pen, estimated_dob=born, own_age_recorded_on=BOUGHT)
        await _weigh(farm_id, goat, weighed, kg)
    await _place_bar(barred, farm_id, "JOHNES_POSITIVE", weighed)
    await _place_bar(doeling, farm_id, "MEAT_ONLY_LITTER", weighed)
    await _place_bar(sick, farm_id, "JOHNES_POSITIVE", weighed)
    # Repair 5 (B3): the healthy pen-mate is bred only once tested negative.
    await negative_rbpt(farm_id, mate, DAY30)
    kept = await client.patch(
        f"/api/animals/{sire}", json={"retain_as_sire": True}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    # Every one of them is refused by the write path.
    for goat in (barred, doeling, sire):
        moved = await client.post(
            f"/api/animals/{goat}/move", json={"to_bucket": "BREEDING"}, headers=headers
        )
        assert moved.status_code == 409 and moved.json()["reason"] == "BREEDING_BARRED"
    sold = await _status_change(client, headers, sick, {"new_status": "SOLD", "sale_price": 9000})
    assert sold.status_code == 409 and sold.json()["reason"] == "SLAUGHTER_ONLY"
    board = await client.get("/api/dashboard", headers=headers)
    assert board.status_code == 200, board.text
    suggested = {
        (int(item["animal"]["id"]), str(item["to"])) for item in board.json()["suggestions"]
    }
    assert {(mate, "BREEDING"), (market, "SELL")} <= suggested, suggested
    wrong = sorted(suggested & {(barred, "BREEDING"), (doeling, "BREEDING"), (sire, "BREEDING")})
    wrong += sorted(suggested & {(sick, "SELL")})
    assert wrong == [], (
        "the dashboard suggests moves the app itself refuses for a barred goat: "
        f"{[item for item in board.json()['suggestions'] if int(item['animal']['id']) in {goat for goat, _to in wrong}]}"  # noqa: E501
    )


async def _johnes_visit_rows(goat: int) -> list[dict[str, object]]:
    return [
        {
            "animal_id": goat,
            "kind": "SERUM",
            "tests": ["RBPT", "JOHNES_ELISA"],
            "results": [lab("RBPT", "NEGATIVE"), lab("JOHNES_ELISA", "POSITIVE")],
        }
    ]


async def test_r4_a_johnes_reactors_ward_born_kids_are_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OD-19's register row, part 6 ('An unconfirmed reactor ... A pregnant
    reactor kids apart, and her kids are raised for meat') and the plan's R34
    (4) ('A kid of a slaughter-only dam carries the MEAT_ONLY_LITTER bar').
    A doe bought in kid kids in the ward on day 21. Her day-1 PCR is
    negative; her day-30 ELISA is positive, and the retest pair reads PCR
    negative, ELISA positive again: JOHNES_REACTOR (slaughter only). Her
    ward-born kids are raised for meat, so each carries MEAT_ONLY_LITTER."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (dam, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": dam,
            "estimated_service_date": (BOUGHT - timedelta(days=130)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [dam, mate]},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in (dam, mate)),
        ],
        on=BOUGHT,
    )
    _pin_everywhere(monkeypatch, day_of(BOUGHT, 10))
    for goat in (dam, mate):
        await results(
            client,
            headers,
            sample_of(taken, goat, "JOHNES_FAECES")["id"],
            [lab("JOHNES_PCR", "NEGATIVE")],
        )
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 21))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": kidded_on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "M"}, {"sex": "F"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    _pin_everywhere(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    await samples(
        client, headers, visit.id, await _johnes_visit_rows(dam), on=DAY30, sexes_apart=True
    )
    (retest,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    await samples(
        client,
        headers,
        retest.id,
        [
            {
                "animal_id": dam,
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            },
            {
                "animal_id": dam,
                "kind": "SERUM",
                "tests": ["JOHNES_ELISA"],
                "results": [lab("JOHNES_ELISA", "POSITIVE")],
            },
        ],
        on=DAY30,
    )
    assert await _live_bar_reasons(dam) == ["JOHNES_REACTOR"]
    async with get_sessionmaker()() as db:
        kids = list(
            (
                await db.execute(select(Animal.id).where(Animal.dam_id == dam).order_by(Animal.id))
            ).scalars()
        )
    found = [await _live_bar_reasons(kid) for kid in kids]
    assert found == [["MEAT_ONLY_LITTER"]] * 2, (
        f"a Johne's reactor's ward-born kids carry no meat-only bar: {found}"
    )


@pytest.mark.parametrize("open_test", ["pcr_at_the_lab", "retest_due"])
async def test_r4_the_meat_only_sale_waits_for_her_own_johnes_tests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, open_test: str
) -> None:
    """OD-19's register row, part 2 ('Release per goat (day 45 or later) also
    needs every Johne's result back, and the goat is not a confirmed
    positive, not an unconfirmed reactor and not waiting for a retest. A goat
    still waiting stays in quarantine, as for brucellosis') and part 6 (a
    reactor is 'sold only for slaughter, never live to a farm or a market').
    A doe with eggs after the re-drench may be sold for meat out of
    quarantine after day 45 (R35), but not while her own day-1 PCR is still
    at the lab, or after a positive ELISA whose retest is still due: a live
    sale out of the ward would let a possible Johne's positive go live."""
    headers, _farm_id = await farm(client)
    batch_id, (doe, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [doe, mate]},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in (doe, mate)),
        ],
        on=BOUGHT,
    )
    pin(monkeypatch, day_of(BOUGHT, 3))
    await results(
        client,
        headers,
        sample_of(taken, None, "FEC_POOLED")["id"],
        [count(300, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0)],
    )
    if open_test == "retest_due":
        for goat in (doe, mate):
            await results(
                client,
                headers,
                sample_of(taken, goat, "JOHNES_FAECES")["id"],
                [lab("JOHNES_PCR", "NEGATIVE")],
            )
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await _counts_form(client, headers, monkeypatch, batch_id, {doe: 150, mate: 0})
    await _redrench_given(client, headers, monkeypatch, batch_id)
    await _day30_visit(client, headers, monkeypatch, batch_id, {mate: "NEGATIVE"})
    visit = await step(batch_id, "quarantine_vet_visit")
    serum: dict[str, object] = {
        "animal_id": doe,
        "kind": "SERUM",
        "tests": ["RBPT"],
        "results": [lab("RBPT", "NEGATIVE")],
    }
    if open_test == "retest_due":
        (serum,) = await _johnes_visit_rows(doe)
    await samples(
        client,
        headers,
        visit.id,
        [
            serum,
            {
                "animal_id": doe,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            },
        ],
        on=DAY30,
        sexes_apart=True,
    )
    retests = [_ids_of(task) for task in await goat_steps(batch_id, "quarantine_johnes_retest")]
    assert retests == ([[doe]] if open_test == "retest_due" else [])
    await _after_redrench_counts(client, headers, monkeypatch, batch_id, {doe: 50, mate: 0})
    assert await _live_bar_reasons(doe) == ["EGGS_AFTER_REDRENCH"]
    pin(monkeypatch, await _past_day45_and_withdrawals([doe, mate]))
    sold = await _status_change(client, headers, doe, _MEAT_SALE)
    assert sold.status_code == 409, (
        f"a doe with her Johne's test still open ({open_test}) was sold live out of quarantine: "
        f"{sold.status_code} {await _status_of(doe)}"
    )
    assert await _status_of(doe) == "ACTIVE"


@pytest.mark.parametrize("slip_dated", ["left_blank", "the_labs_date"])
async def test_r4_fluke_eggs_found_after_the_owner_skipped_the_safety_drench_are_treated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, slip_dated: str
) -> None:
    """R16 (2) ('If Fasciola eggs were found on day 1: triclabendazole') and
    D5 ('a person's skip is honoured unless a newer cause arrives'). The lab
    first reports the day-1 pool's strongyle count alone, so the drenched
    batch gets the fluke drench 'to be safe' (repair 3); the owner skips it
    on day 18. On day 20 the full slip arrives with 200 Fasciola eggs per
    gram: the owner corrects the result. Those eggs were never what the
    owner skipped, so the batch gets its fluke drench, whether the form's
    'Result date' is left blank or carries the lab's own date (day 5)."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, sex="M", avg_age_months=9
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    pool = int(sample_of(taken, None, "FEC_POOLED")["id"])
    pin(monkeypatch, day_of(BOUGHT, 3))
    partial = await results(client, headers, pool, [count(300, sedimentation_done=False)])
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    (safety,) = await _pending_of(batch_id, "quarantine_fluke_drench")
    assert (safety.title_args or {}).get("baseline_missed") is True
    pin(monkeypatch, DAY18)
    skipped = await client.post(
        f"/api/tasks/{safety.id}/skip",
        json={"reason": "No fluke where they came from"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    pin(monkeypatch, day_of(BOUGHT, 20))
    await void_result(client, headers, result_id_of(partial), "The full slip came")
    dated = {"resulted_on": day_of(BOUGHT, 5).isoformat()} if slip_dated == "the_labs_date" else {}
    found = await results(
        client,
        headers,
        pool,
        [count(300, sedimentation_done=True, fasciola_epg=200, amphistome_epg=0, **dated)],
    )
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 21))
    pending = await _pending_of(batch_id, "quarantine_fluke_drench")
    assert [(task.title_args or {}).get("sources") for task in pending] == [
        [f"result:{result_id_of(found)}"]
    ], "the lab found liver fluke eggs and the batch gets no fluke drench"


async def test_r4_a_sire_cleared_by_two_negative_confirmations_may_be_bred(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The register's day-45 row: 'brucellosis negative (or RBPT+ with iELISA
    negative twice 30+ days apart)'. A bought breeding sire is RBPT positive
    on day 30, and iELISA negative on days 31 and 61: a false-positive
    reactor, his case closed NEGATIVE (R40 (2)). He is brucellosis negative
    by the register's own rule, so once released he may enter BREEDING like
    his pen-mate; the app must not keep refusing him 'only after a negative
    brucellosis test' while no duty asks him for one."""
    headers, farm_id = await farm(client)
    batch_id, (cleared, mate) = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )
    pin(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": cleared, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]},
            {"animal_id": mate, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        ],
        on=DAY30,
        sexes_apart=True,
    )
    for key, day in (
        ("quarantine_brucellosis_confirm", 31),
        ("quarantine_brucellosis_reconfirm", 61),
    ):
        (ask,) = await goat_steps(batch_id, key)
        on = pin(monkeypatch, day_of(BOUGHT, day))
        await samples(
            client,
            headers,
            ask.id,
            [
                {
                    "animal_id": cleared,
                    "kind": "SERUM",
                    "tests": ["IELISA"],
                    "results": [lab("IELISA", "NEGATIVE")],
                }
            ],
            on=on,
        )
    assert await _live_cases(cleared) == [("RBPT_REACTOR", "NEGATIVE")]
    released = pin(monkeypatch, day_of(BOUGHT, 70))
    answers: dict[int, tuple[int, object]] = {}
    for buck in (mate, cleared):
        await set_goat(buck, current_bucket="MALE_KIDS")
        await _weigh(farm_id, buck, released - timedelta(days=1), 34.0)
        moved = await client.post(
            f"/api/animals/{buck}/move", json={"to_bucket": "BREEDING"}, headers=headers
        )
        answers[buck] = (moved.status_code, moved.json().get("params"))
    asked = [task.title for task in await duties(farm_id, "herd_test_sample")]
    assert answers[mate][0] == 200, answers
    assert answers[cleared][0] == 200, (
        "a sire cleared by two negative iELISAs 30 days apart is refused breeding "
        f"({answers[cleared][1]}), and no duty asks another test of him: {asked}"
    )


async def _sire_batch(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch, heads: int
) -> tuple[int, list[int]]:
    return await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=heads,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )


def _result_id(answer: dict[str, Any], goat: int, test: str) -> int:
    return next(
        int(row["id"])
        for sample in answer["samples"]
        if sample["animal_id"] == goat
        for row in sample["results"]
        if row["test"] == test and row["voided_at"] is None
    )


async def _case_rows(animal_id: int) -> list[tuple[str, str, date]]:
    return [
        (row.kind, row.status, row.started_on)
        for row in await investigations_of(animal_id)
        if row.voided_at is None
    ]


async def _asks_naming(batch_id: int, key: str, animal_id: int) -> list[Task]:
    return [task for task in await goat_steps(batch_id, key) if animal_id in _ids_of(task)]


async def test_r4_rb46b_an_earlier_reactor_result_entered_later_keeps_the_case_after_a_void(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-46 (b): a pen-mate leaves with a swollen testicle, so the cohort is
    retested on day 31. Y's day-31 RBPT is read first (POSITIVE); his day-30
    serum comes back later, POSITIVE too; the day-31 reading is then voided.
    His case stays OPEN, now from day 30, with one confirmation ask and one
    keep-apart duty."""
    headers, farm_id = await farm(client)
    batch_id, (gone, y, z) = await _sire_batch(client, headers, monkeypatch, 3)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(gone, findings=["ORCHITIS"]), goat_row(y), goat_row(z)],
        on=BOUGHT,
    )
    left = await _status_change(
        client,
        headers,
        gone,
        {"new_status": "DEAD", "mortality_cause_code": "PUT_DOWN", "removal_reference": "VO 1"},
    )
    assert left.status_code == 200, left.text
    (retest,) = await goat_steps(batch_id, "quarantine_brucellosis_retest")
    pin(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    waiting = await samples(
        client,
        headers,
        visit.id,
        [{"animal_id": goat, "kind": "SERUM"} for goat in (y, z)],
        on=DAY30,
        sexes_apart=True,
    )
    day31 = pin(monkeypatch, day_of(BOUGHT, 31))
    assert retest.due_date == day31
    read_first = await samples(
        client,
        headers,
        retest.id,
        [
            {"animal_id": y, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]},
            {"animal_id": z, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        ],
        on=day31,
    )
    assert await _case_rows(y) == [("RBPT_REACTOR", "OPEN", day31)]
    pin(monkeypatch, day_of(BOUGHT, 33))
    await results(client, headers, sample_of(waiting, y, "SERUM")["id"], [lab("RBPT", "POSITIVE")])
    assert await _case_rows(y) == [("RBPT_REACTOR", "OPEN", DAY30)]
    await void_result(client, headers, _result_id(read_first, y, "RBPT"), "Wrong tube")
    assert await _case_rows(y) == [("RBPT_REACTOR", "OPEN", DAY30)]
    assert len(await _asks_naming(batch_id, "quarantine_brucellosis_confirm", y)) == 1
    isolate = [t.animal_id for t in await duties(farm_id, "brucellosis_isolate")]
    assert isolate.count(y) == 1


async def test_r4_rb46c_a_late_entered_orchitis_carries_the_case_when_the_rbpt_is_voided(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-46 (c): the arrival check is entered on day 32 with its true day 1
    and a swollen testicle, for a buck whose reactor case started on day 30.
    The day-30 RBPT is then voided: one OPEN suspect case remains, from day
    1, with a first blood test asked; he is still not bred."""
    headers, _farm_id = await farm(client)
    batch_id, (buck, mate) = await _sire_batch(client, headers, monkeypatch, 2)
    pin(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    taken = await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": buck, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]},
            {"animal_id": mate, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        ],
        on=DAY30,
        sexes_apart=True,
    )
    pin(monkeypatch, day_of(BOUGHT, 32))
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(buck, findings=["ORCHITIS"]), goat_row(mate)],
        on=BOUGHT,
    )
    assert await _case_rows(buck) == [("ORCHITIS", "OPEN", BOUGHT)]
    await void_result(client, headers, _result_id(taken, buck, "RBPT"), "Wrong tube")
    assert await _case_rows(buck) == [("ORCHITIS", "OPEN", BOUGHT)]
    assert await _asks_naming(batch_id, "quarantine_brucellosis_confirm", buck) == []
    assert len(await _asks_naming(batch_id, "quarantine_brucellosis_rbpt", buck)) == 1
    from app.services.bars import breeding_refusal

    async with get_sessionmaker()() as db:
        assert await breeding_refusal(db, await db.get_one(Animal, buck)) == "INVESTIGATION_OPEN"


async def test_r4_rb46d_e_voiding_a_first_negative_reopens_with_the_right_next_test(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-46 (d): a reactor from day 30 is closed by iELISA negatives on days
    31 and 61; the day-31 one is voided: OPEN again, the second confirmation
    due day 91, with a fresh keep-apart duty. RB-46 (e): an orchitis buck's
    first RBPT is voided: still OPEN, and a first blood test asked again."""
    headers, farm_id = await farm(client)
    batch_id, (reactor, swollen) = await _sire_batch(client, headers, monkeypatch, 2)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(reactor), goat_row(swollen, findings=["ORCHITIS"])],
        on=BOUGHT,
    )
    (first_ask,) = await _asks_naming(batch_id, "quarantine_brucellosis_rbpt", swollen)
    first = await samples(
        client,
        headers,
        first_ask.id,
        [{"animal_id": swollen, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
        on=BOUGHT,
    )
    pin(monkeypatch, day_of(BOUGHT, 2))
    await void_result(client, headers, _result_id(first, swollen, "RBPT"), "Wrong tube")
    assert await _case_rows(swollen) == [("ORCHITIS", "OPEN", BOUGHT)]
    first_again = [
        task
        for task in await _asks_naming(batch_id, "quarantine_brucellosis_rbpt", swollen)
        if not (task.title_args or {}).get("confirm")
    ]
    assert len(first_again) == 1 and first_again[0].due_date == day_of(BOUGHT, 2)
    pin(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    await samples(
        client,
        headers,
        visit.id,
        [{"animal_id": reactor, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]}],
        on=DAY30,
        sexes_apart=True,
    )
    answers = {}
    for key, day in (
        ("quarantine_brucellosis_confirm", 31),
        ("quarantine_brucellosis_reconfirm", 61),
    ):
        (ask,) = await _asks_naming(batch_id, key, reactor)
        on = pin(monkeypatch, day_of(BOUGHT, day))
        answers[day] = await samples(
            client,
            headers,
            ask.id,
            [
                {
                    "animal_id": reactor,
                    "kind": "SERUM",
                    "tests": ["IELISA"],
                    "results": [lab("IELISA", "NEGATIVE")],
                }
            ],
            on=on,
        )
    assert await _case_rows(reactor) == [("RBPT_REACTOR", "NEGATIVE", DAY30)]
    await void_result(client, headers, _result_id(answers[31], reactor, "IELISA"), "Wrong tube")
    assert await _case_rows(reactor) == [("RBPT_REACTOR", "OPEN", DAY30)]
    (again,) = await _asks_naming(batch_id, "quarantine_brucellosis_reconfirm", reactor)
    assert again.due_date == day_of(BOUGHT, 91)
    isolate = [task.animal_id for task in await duties(farm_id, "brucellosis_isolate")]
    assert isolate.count(reactor) == 1


async def test_r4_rb52_a_new_failing_count_after_a_skipped_re_drench_books_a_new_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-52 (b), second half: the owner skips the re-drench on day 26; a
    count sampled on day 30 finds eggs in another goat: that is a newer
    cause, so a new re-drench is booked. (c): the owner's skip of a count ask
    covers that floor only: a later ivermectin injection moves her floor, and
    her count is asked again 14 days after it."""
    headers, farm_id = await farm(client)
    batch_id, (wormy, later_found, scouring) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, sex="M"
    )
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await _counts_form(
        client, headers, monkeypatch, batch_id, {wormy: 100, later_found: None, scouring: None}
    )
    (catch_up,) = await goat_steps(batch_id, "quarantine_count_catch_up")
    redrench = await step(batch_id, "quarantine_redrench")
    pin(monkeypatch, day_of(BOUGHT, 26))
    refused = await client.post(
        f"/api/tasks/{redrench.id}/skip", json={"reason": "The vet says wait"}, headers=headers
    )
    assert refused.status_code == 200, refused.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 27))
    assert await _pending_of(batch_id, "quarantine_redrench") == []
    pin(monkeypatch, DAY30)
    await samples(
        client,
        headers,
        catch_up.id,
        [{"animal_id": later_found, "kind": "FEC", "results": [count(200)]}],
        on=DAY30,
    )
    (new_one,) = await _pending_of(batch_id, "quarantine_redrench")
    assert new_one.id != redrench.id
    asked = await client.post(
        f"/api/tasks/{catch_up.id}/skip", json={"reason": "Scouring, no pellets"}, headers=headers
    )
    assert asked.status_code == 200, asked.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 31))
    assert await _asks_naming(batch_id, "quarantine_count_catch_up", scouring) == []
    injected = day_of(BOUGHT, 32)
    pin(monkeypatch, injected)
    await treat(farm_id, scouring, ["ivermectin"], injected, product="Ivermectin 1%", route="SC")
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 33))
    (moved,) = await _asks_naming(batch_id, "quarantine_count_catch_up", scouring)
    assert moved.due_date == injected + timedelta(days=14)


async def test_r4_rb77_one_goat_never_has_two_conditional_drenches_due_on_one_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-77 (IR7, D5): B missed the group's re-drench and her own first
    count, on day 26, finds eggs: her own re-drench catch-up would fall on
    the batch's fluke-drench day (day 26: the pooled result came late), so it
    moves to day 27. She then does not drink on the fluke-drench day: her
    fluke catch-up would fall on her re-drench day (27), so it moves to 28."""
    from datetime import datetime

    from sqlalchemy import update

    headers, _farm_id = await farm(client)
    batch_id, (a, b) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [a, b]}],
        on=BOUGHT,
    )
    pin(monkeypatch, DAY4)
    drench = await step(batch_id, "quarantine_deworm")
    given = await record(client, headers, batch_id, drench, [a], on=DAY4, drench_later_ids=[b])
    assert given.status_code == 201, given.text
    (late,) = await goat_steps(batch_id, "quarantine_drench_catch_up")
    day12 = pin(monkeypatch, day_of(BOUGHT, 12))
    drunk = await record_reviewed(client, headers, batch_id, late, on=day12)
    assert drunk.status_code == 201, drunk.text
    await _counts_form(client, headers, monkeypatch, batch_id, {a: 150})
    redrench = await step(batch_id, "quarantine_redrench")
    # The group's re-drench is closed without dosing B.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == redrench.id)
            .values(status="DONE", completed_at=datetime(2027, 3, 25, 6, 0))
        )
        await db.commit()
    day26 = pin(monkeypatch, day_of(BOUGHT, 26))
    await results(
        client,
        headers,
        sample_of(taken, None, "FEC_POOLED")["id"],
        [count(0, sedimentation_done=True, fasciola_epg=30)],
    )
    fluke = await step(batch_id, "quarantine_fluke_drench")
    assert fluke.due_date == day26
    (own_count,) = await _asks_naming(batch_id, "quarantine_count_catch_up", b)
    await samples(
        client,
        headers,
        own_count.id,
        [{"animal_id": b, "kind": "FEC", "results": [count(100)]}],
        on=day26,
    )

    async def catch_ups(variant: str) -> list[date]:
        return [
            task.due_date
            for task in await _asks_naming(batch_id, "quarantine_drench_catch_up", b)
            if (task.title_args or {}).get(variant)
        ]

    assert await catch_ups("redrench") == [day_of(BOUGHT, 27)]
    triclabendazole = await register_product(
        client, headers, "Triclabendazole 10%", ingredients=[("triclabendazole", 100)]
    )
    dosed = await record(
        client,
        headers,
        batch_id,
        fluke,
        [a],
        on=day26,
        drench_later_ids=[b],
        product_ids=[int(triclabendazole["id"])],
    )
    assert dosed.status_code == 201, dosed.text
    assert await catch_ups("redrench") == [day_of(BOUGHT, 27)]
    assert await catch_ups("fluke") == [day_of(BOUGHT, 28)]


async def test_r4_a_kid_born_between_the_two_skin_treatments_gets_its_second(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S11 ('a cohort group or newborn kid arriving between the skin
    treatment and its repeat ... gets its first treatment on the repeat round
    and a goat-list repeat 14 days later') and R58 (3) ('each goat in the
    ward ... needs two treatments 14+ days apart before release'). Lice are
    found on day 1 and the shed is treated on day 2. A doe kids in the shed
    on day 8; her kid is treated for the first time with the repeat. One
    pyrethroid treatment kills no louse eggs, so the kid still owes a second
    treatment 14 days later (a duty that lists it, or a new round of the
    whole shed)."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (dam, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": dam,
            "estimated_service_date": (BOUGHT - timedelta(days=140)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    await arrival(
        client, headers, batch_id, [goat_row(dam, findings=["LICE"]), goat_row(mate)], on=BOUGHT
    )
    treated = _pin_everywhere(monkeypatch, day_of(BOUGHT, 2))
    for goat in (dam, mate):
        await treat(farm_id, goat, ["deltamethrin"], treated)
    (first,) = await duties(farm_id, "quarantine_skin_treatment")
    assert (await _complete(client, headers, first.id)).status_code == 200
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 8))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": kidded_on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "F"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        kid = (await db.execute(select(Animal.id).where(Animal.dam_id == dam))).scalar_one()
    (repeat,) = await duties(farm_id, "quarantine_skin_repeat")
    second_round = _pin_everywhere(monkeypatch, repeat.due_date)
    for goat in (dam, mate, kid):
        await treat(farm_id, goat, ["deltamethrin"], second_round)
    assert (await _complete(client, headers, repeat.id)).status_code == 200
    owed = [
        *(
            task
            for task in await duties(farm_id, "quarantine_skin_repeat_late")
            if kid in _ids_of(task)
        ),
        *await _skin_steps(farm_id),
    ]
    assert [task.due_date for task in owed] == [second_round + timedelta(days=14)], (
        "a kid born in the shed after the first skin treatment was treated once, with the "
        f"repeat, and owes no second treatment: {[(t.title_key, t.due_date) for t in owed]}"
    )


async def test_r4_mange_on_one_goat_gets_the_whole_shed_treated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58: 'If any ward goat has ticks, lice or mange signs: one ward
    treatment duty listing every goat in the ward'. pa-02 (3): 'if any goat
    has ticks, lice or mange, a batch treatment duty ... and a repeat'. The
    decided OD-3 row: 'lice, ticks or mange on any goat: the treatment and
    its repeat cover the whole cohort'. The crew's procedure P13 (1) and the
    duty's own title ('Ticks, lice or mange found: treat every goat in the
    quarantine shed') say the same.

    One of two bucks arrives itchy and crusted, and his scraping finds mange.
    He gets his own ivermectin course; his pen-mate, who shares the shed with
    a mange case, must be on the shed's treatment too. (Asserted once the
    scraping is POSITIVE, so a fix may book it on the signs or on the
    result.)"""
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
    found_on = pin(monkeypatch, day_of(BOUGHT, 3))
    await results(
        client,
        headers,
        sample_of(taken, itchy, "SKIN_SCRAPING")["id"],
        [lab("SKIN_SCRAPING", "POSITIVE")],
    )
    await sweep(monkeypatch, farm_id, found_on)
    (course,) = await goat_steps(batch_id, "quarantine_mange_treatment")
    assert _ids_of(course) == [itchy]
    booked = [
        (task.title_key, task.status, _ids_of(task))
        for task in await steps(batch_id)
        if "mange" in str(task.title_key) or "skin" in str(task.title_key)
    ]
    ward = [task.title_key for task in await _skin_steps(farm_id)]
    assert ward == ["quarantine_skin_treatment"], (
        "mange is confirmed in the quarantine shed and no duty treats the goats that share it "
        f"with him: {booked}"
    )


# ---------------------------------------------------------------------------
# Verification round 5: a goat not drinking on the re-drench day, the PPR of a
# doe whose late-pregnant look was settled after day 11, voided conditional
# drenches, half-answered goat-list sample duties, the vet's clearance of a
# mange finding, and a kid too young for the shed's skin treatment
# ---------------------------------------------------------------------------
_DRENCH_ASKS = ("quarantine_redrench", "quarantine_drench_catch_up", "quarantine_deworm")


async def _day4_drenched(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    goats: list[int],
    products: list[int],
    **extra: object,
) -> None:
    """The day-4 drench of ``goats`` with four registered products."""
    pin(monkeypatch, DAY4)
    drench = await step(batch_id, "quarantine_deworm")
    given = await record(
        client, headers, batch_id, drench, goats, on=DAY4, product_ids=products, **extra
    )
    assert given.status_code == 201, given.text


async def _asked_doses(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, on: date, *keys: str
) -> dict[int, list[str]]:
    """Each goat a PENDING drench duty of ``keys`` lists in its review on
    ``on``: the duties that ask her."""
    asked: dict[int, list[str]] = {}
    for task in await _pending_of(batch_id, *keys):
        listed = await review(client, headers, batch_id, task, event_date=on.isoformat())
        for animal_id in listed["target_animal_ids"]:
            asked.setdefault(int(animal_id), []).append(f"{task.title_key} #{task.id}")
    return asked


async def _dies(client: httpx.AsyncClient, headers: Headers, animal_id: int) -> None:
    died = await _status_change(
        client, headers, animal_id, {"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"}
    )
    assert died.status_code == 200, died.text


async def test_r5_a_failing_goat_not_drinking_on_the_re_drench_day_is_asked_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R10 ('a goat not drinking ... is drenched once she drinks, on a drench
    catch-up the next day') and IR7 ('every failing goat is re-drenched ...
    once'). On day 25 the batch's re-drench is recorded for the clean goat,
    and the wormy goat, the one whose count found the worms, is ticked 'not
    drinking: drench later'. One duty may ask her the four drugs, tomorrow.
    The next day the crew gives them and records the first duty on the board
    (the drugs written as text, the form's 'other product'); no duty may ask
    them again a day later: levamisole 12 mg/kg on two days running."""
    headers, farm_id = await farm(client)
    batch_id, (wormy, clean) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=9
    )
    four = await _four_group_products(client, headers)
    await _day4_drenched(client, headers, monkeypatch, batch_id, [wormy, clean], four)
    await _counts_form(client, headers, monkeypatch, batch_id, {wormy: 100, clean: 0})
    redrench = await step(batch_id, "quarantine_redrench")
    day = pin(monkeypatch, redrench.due_date)
    given = await record(
        client,
        headers,
        batch_id,
        redrench,
        [clean],
        on=day,
        product_ids=four,
        drench_later_ids=[wormy],
    )
    assert given.status_code == 201, given.text
    await sweep(monkeypatch, farm_id, day)
    asks = [
        (task.title_key, task.due_date, _ids_of(task))
        for task in await _pending_of(batch_id, *_DRENCH_ASKS)
    ]
    tomorrow = pin(monkeypatch, day + timedelta(days=1))
    hers = min(
        await _pending_of(batch_id, *_DRENCH_ASKS), key=lambda task: (task.due_date, task.id)
    )
    dosed = await record(
        client, headers, batch_id, hers, [wormy], on=tomorrow, product_name="Re-drench, all four"
    )
    assert dosed.status_code == 201, dosed.text
    after = day + timedelta(days=2)
    await sweep(monkeypatch, farm_id, after)
    again = await _asked_doses(client, headers, batch_id, after, *_DRENCH_ASKS)
    assert (asks, again) == ([("quarantine_drench_catch_up", tomorrow, [wormy])], {}), (
        f"not drinking on {day}: asked the four drugs by {asks}; dosed on {tomorrow}, and on "
        f"{after} asked again by {again}"
    )


@pytest.mark.parametrize("settled", ["check_voided", "recorded_60_days"])
async def test_r5_ppr_is_owed_again_once_the_late_pregnant_look_is_settled(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, settled: str
) -> None:
    """IR12: a stored pregnancy-guard row is judged again 'when under her
    current facts the row's own reason no longer applied on the row's own
    day', and Q14: 'PPR to day 89'. The arrival check ticks a doe 'visibly
    late pregnant', so the day-11 PPR leaves her out. On day 12 the look is
    settled: the check named the wrong doe and is voided and written again,
    or the vet answers the app's own duty and records her 60 days in kid
    (59 on day 11). Either way she could have had PPR on day 11, and she
    must get it before the release: a doe not vaccinated leaves quarantine
    open to PPR, the disease the 21-day rule exists for."""
    headers, farm_id = await farm(client)
    batch_id, (ticked, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=30
    )
    check = await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(ticked, visibly_late_pregnant=True, age_months="30"),
            goat_row(mate, age_months="30"),
        ],
        on=BOUGHT,
    )
    _pin_everywhere(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    day11 = _pin_everywhere(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    given = await record_reviewed(client, headers, batch_id, ppr, on=day11)
    assert given.status_code == 201, given.text
    assert [row["animal_id"] for row in given.json()] == [mate]
    day12 = _pin_everywhere(monkeypatch, day_of(BOUGHT, 12))
    if settled == "check_voided":
        voided = await client.post(
            f"/api/quarantine/arrival-inspections/{check['inspection']['id']}/void",
            json={"reason": "Ticked the wrong doe"},
            headers=headers,
        )
        assert voided.status_code == 200, voided.text
        await arrival(
            client,
            headers,
            batch_id,
            [goat_row(ticked, age_months="30"), goat_row(mate, age_months="30")],
            on=BOUGHT,
        )
    else:
        recorded = await client.post(
            "/api/breeding/unrecorded-service",
            json={
                "doe_id": ticked,
                "estimated_service_date": (day12 - timedelta(days=60)).isoformat(),
                "confirmed_on": day12.isoformat(),
            },
            headers=headers,
        )
        assert recorded.status_code == 201, recorded.text
    owed: list[tuple[str, date, list[int]]] = []
    for day in (day12, DAY18, DAY25, DAY39):
        _pin_everywhere(monkeypatch, day)
        await sweep(monkeypatch, farm_id, day)
        owed = [
            (task.status, task.due_date, _ids_of(task))
            for task in await steps(batch_id)
            if task.title_key == "quarantine_catch_up_ppr" and ticked in _ids_of(task)
        ]
        if owed:
            break
    assert owed, (
        f"the late-pregnant look was settled on day 12 ({settled}), and no duty asks her PPR "
        "through day 39 of the quarantine"
    )


@pytest.mark.parametrize("voided", ["one_goat", "whole_entry"])
@pytest.mark.parametrize("drench", ["fluke", "redrench"])
async def test_r5_a_voided_conditional_drench_is_owed_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, drench: str, voided: str
) -> None:
    """The plan's derived rule ('the plan is derived from live records, so a
    voided dose becomes owed again'; hfu-09: 'voided doses re-open owed
    doses') and IR16 ('health-event voids for quarantine goats' re-settle the
    fluke drench and the re-drench). Fluke eggs in the day-1 pool (or a
    failing day-18 count) book the drench; it is recorded for the batch, and
    the record is then voided for one goat, or for all of them: not dosed
    after all. A duty must ask the drench again for each of them, as the
    day-4 drench and every vaccine of the quarantine do, before the batch
    may leave."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, sex="M", avg_age_months=9
    )
    products = await _four_group_products(client, headers)
    if drench == "fluke":
        dung = await step(batch_id, "quarantine_dung_sample")
        pooled = count(50, sedimentation_done=True, fasciola_epg=20, amphistome_epg=0)
        await samples(
            client,
            headers,
            dung.id,
            [
                {
                    "animal_id": None,
                    "kind": "FEC_POOLED",
                    "pool_animal_ids": goats,
                    "results": [pooled],
                }
            ],
            on=BOUGHT,
        )
        await _day4_drenched(client, headers, monkeypatch, batch_id, goats, products)
        flukicide = await register_product(
            client, headers, "Triclabendazole 10%", ingredients=[("triclabendazole", 100)]
        )
        products = [int(flukicide["id"])]
        key = "quarantine_fluke_drench"
    else:
        await _day4_drenched(client, headers, monkeypatch, batch_id, goats, products)
        await _counts_form(
            client, headers, monkeypatch, batch_id, {goats[0]: 100, goats[1]: 0, goats[2]: 0}
        )
        key = "quarantine_redrench"
    booked = await step(batch_id, key)
    day = pin(monkeypatch, booked.due_date)
    given = await record(client, headers, batch_id, booked, goats, on=day, product_ids=products)
    assert given.status_code == 201, given.text
    (record_id,) = [row["id"] for row in given.json() if row["animal_id"] == goats[1]]
    undone = await client.post(
        f"/api/health/events/{record_id}/void",
        json={
            "reason": "Not dosed after all",
            "scope": "event" if voided == "one_goat" else "entry",
            "lift_withdrawal_acknowledged": True,
        },
        headers=headers,
    )
    assert undone.status_code == 200, undone.text
    tomorrow = day + timedelta(days=1)
    await sweep(monkeypatch, farm_id, tomorrow)
    asked = await _asked_doses(
        client, headers, batch_id, tomorrow, key, "quarantine_drench_catch_up"
    )
    owed = [goats[1]] if voided == "one_goat" else goats
    assert sorted(asked) == sorted(owed), (
        f"the {drench} drench of {owed} was voided and is asked again for {asked}; the step is "
        f"{(await task_by_id(booked.id)).status}"
    )


@pytest.mark.parametrize(
    "duty", ["smear", "scraping", "count_catch_up", "johnes_retest", "cohort_retest"]
)
async def test_r5_a_half_answered_sample_duty_ends_when_its_other_goat_dies(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, duty: str
) -> None:
    """Design 8: 'a step closes when every listed goat is sampled or marked no
    sample today', and a step none of whose goats is left is skipped. A
    goat-list sample duty names two goats; the first is sampled through its
    form, and the second dies before hers. Every goat it still lists is
    sampled: the duty has nothing left to ask, its form takes no more
    samples and its Done is refused ('Use the linked form'), so it must
    close, or the batch's release waits for it for ever."""
    headers, farm_id = await farm(client)
    batch_id, (sampled, dying, third) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24
    )
    row: dict[str, object]
    day = BOUGHT
    if duty in ("smear", "scraping"):
        sign = "PALE" if duty == "smear" else "ITCHY_CRUSTED"
        await arrival(
            client,
            headers,
            batch_id,
            [goat_row(sampled, findings=[sign]), goat_row(dying, findings=[sign]), goat_row(third)],
            on=BOUGHT,
        )
        key = "quarantine_blood_smear" if duty == "smear" else "quarantine_skin_scraping"
        row = {
            "animal_id": sampled,
            "kind": "BLOOD_SMEAR" if duty == "smear" else "SKIN_SCRAPING",
        }
    elif duty == "count_catch_up":
        four = await _four_group_products(client, headers)
        await _day4_drenched(
            client, headers, monkeypatch, batch_id, [third], four, drench_later_ids=[sampled, dying]
        )
        late = await step(batch_id, "quarantine_drench_catch_up")
        day5 = pin(monkeypatch, late.due_date)
        given = await record(
            client, headers, batch_id, late, [sampled, dying], on=day5, product_ids=four
        )
        assert given.status_code == 201, given.text
        await _counts_form(client, headers, monkeypatch, batch_id, {third: 0})
        key = "quarantine_count_catch_up"
        row = {"animal_id": sampled, "kind": "FEC", "results": [count(0)]}
    elif duty == "johnes_retest":
        dung = await step(batch_id, "quarantine_dung_sample")
        cohort = [sampled, dying, third]
        clear = count(0, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0)
        taken = await samples(
            client,
            headers,
            dung.id,
            [
                {
                    "animal_id": None,
                    "kind": "FEC_POOLED",
                    "pool_animal_ids": cohort,
                    "results": [clear],
                },
                {"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": cohort},
            ],
            on=BOUGHT,
        )
        pool = sample_of(taken, None, "JOHNES_FAECES")
        day = pin(monkeypatch, day_of(BOUGHT, 9))
        await results(client, headers, pool["id"], [lab("JOHNES_PCR", "POSITIVE")])
        key = "quarantine_johnes_retest"
        row = {"animal_id": sampled, "kind": "JOHNES_FAECES", "tests": ["JOHNES_PCR"]}
    else:
        await _day30_visit(
            client,
            headers,
            monkeypatch,
            batch_id,
            {sampled: "NEGATIVE", dying: "NEGATIVE", third: "POSITIVE"},
        )
        pin(monkeypatch, day_of(BOUGHT, 31))
        put_down = await _status_change(
            client,
            headers,
            third,
            {
                "new_status": "DEAD",
                "mortality_cause_code": "PUT_DOWN",
                "removal_reference": "DVO order 7",
            },
        )
        assert put_down.status_code == 200, put_down.text
        key = "quarantine_brucellosis_retest"
        row = {"animal_id": sampled, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}
    asks = await step(batch_id, key)
    day = pin(monkeypatch, max(asks.due_date, day))
    await samples(
        client,
        headers,
        asks.id,
        [
            row,
            *(
                {**row, "animal_id": other}
                for other in _ids_of(asks)
                if duty == "johnes_retest" and other == third
            ),
        ],
        on=day,
    )
    await _dies(client, headers, dying)
    await sweep(monkeypatch, farm_id, day + timedelta(days=1))
    now = await task_by_id(asks.id)
    left = (await page(client, headers, asks.id))["open_asks"]
    done = await _complete(client, headers, asks.id)
    assert now.status in ("DONE", "VERIFIED", "SKIPPED"), (
        f"{key} is still {now.status} naming {_ids_of(now)}, asks {len(left)} samples, and its "
        f"Done answers {done.status_code}: {done.text[:120]}"
    )


@pytest.mark.parametrize("finding", ["ORF", "ITCHY_CRUSTED"])
async def test_r5_the_vets_clearance_a_release_waits_for_is_asked_by_a_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, finding: str
) -> None:
    """R59 (3) ('release needs the vet's recorded clearance after the course:
    a negative re-scraping or healed skin') and R62 ('each open finding
    blocks release until the vet clears it'). The only screen that records a
    clearance is the batch's page (/health/quarantine/{batch}), and the only
    way to that page is the finding's own vet duty. An orf goat gets one; an
    itchy goat whose scraping found no mange waits for the same clearance,
    and nothing asks for it: the release answers 'waits for the vet to
    clear' and no board leads to the button. (Asserted once the scraping is
    NEGATIVE, so a fix may book the duty on the finding, on the result, or
    clear the finding with it.)"""
    headers, farm_id = await farm(client)
    batch_id, (seen, mate) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await arrival(
        client, headers, batch_id, [goat_row(seen, findings=[finding]), goat_row(mate)], on=BOUGHT
    )
    if finding == "ITCHY_CRUSTED":
        (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
        await samples(
            client,
            headers,
            scraping.id,
            [
                {
                    "animal_id": seen,
                    "kind": "SKIN_SCRAPING",
                    "results": [lab("SKIN_SCRAPING", "NEGATIVE")],
                }
            ],
            on=BOUGHT,
        )
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 2))
    async with get_sessionmaker()() as db:
        open_findings = [
            row.kind
            for row in (
                await db.execute(
                    select(QuarantineFinding).where(QuarantineFinding.animal_id == seen)
                )
            ).scalars()
            if row.cleared_on is None and row.voided_at is None
        ]
        pending = (
            await db.execute(
                select(Task.id).where(Task.farm_id == farm_id, Task.status == "PENDING")
            )
        ).scalars()
        pending_ids = list(pending)
    links = []
    for task_id in pending_ids:
        shown = await client.get(f"/api/tasks/{task_id}", headers=headers)
        assert shown.status_code == 200, shown.text
        duty = shown.json()
        links += [
            duty["title_key"]
            for link in (duty["action_url"], duty["treatment_record_url"])
            if link is not None and link.split("?")[0] == f"/health/quarantine/{batch_id}"
        ]
    assert not open_findings or links, (
        f"{open_findings} of goat {seen} wait for the vet's clearance, and none of the "
        f"{len(pending_ids)} pending duties leads to the page that records it"
    )


async def test_r5_a_kid_too_young_for_the_label_is_left_out_of_the_sheds_treatment_with_a_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58 ('kids too young for the drug label are left out with a reason') and
    the crew's procedure P13. A kid is born in the shed on day 3, before the
    lice treatment is given. With her reason noted, the shed's pour-on is
    recorded without her and the duty closes; without the note, its Done is
    refused and names her. The repeat, 14 days later, asks her again: a
    leave-out answers one treatment, never the course."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (dam, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": dam,
            "estimated_service_date": (BOUGHT - timedelta(days=145)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    await arrival(
        client, headers, batch_id, [goat_row(dam, findings=["LICE"]), goat_row(mate)], on=BOUGHT
    )
    day3 = _pin_everywhere(monkeypatch, day_of(BOUGHT, 3))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": day3.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "M"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        kid, kid_tag = (
            await db.execute(select(Animal.id, Animal.tag_number).where(Animal.dam_id == dam))
        ).one()
    (treatment,) = await duties(farm_id, "quarantine_skin_treatment")
    for goat in (dam, mate):
        await treat(farm_id, goat, ["deltamethrin"], day3)
    refused = await _complete(client, headers, treatment.id)
    assert refused.status_code == 409, refused.text
    assert kid_tag in refused.text
    noted = await client.post(
        f"/api/quarantine/steps/{treatment.id}/leave-out",
        json={"animal_id": kid, "reason": "Born today: the label starts at 1 month"},
        headers=headers,
    )
    assert noted.status_code == 200, noted.text
    closed = await _complete(client, headers, treatment.id)
    assert closed.status_code == 200, closed.text
    (repeat,) = await duties(farm_id, "quarantine_skin_repeat")
    second = _pin_everywhere(monkeypatch, repeat.due_date)
    for goat in (dam, mate):
        await treat(farm_id, goat, ["deltamethrin"], second)
    asked = await _complete(client, headers, repeat.id)
    assert (asked.status_code, kid_tag in asked.text) == (409, True), asked.text


async def test_r5_twins_born_in_the_shed_are_on_the_form_their_second_skin_treatment_opens(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58 (3) and QV-S11: a kid born after the shed's first skin treatment
    gets its first with the repeat and its second 14 days later, on a duty
    that names it. The duty's 'Record a treatment' link has to open a form
    that lists the goats it names. Twins (the common Osmanabadi litter) are
    named together, and the link opens their dam's purchase batch, which
    lists the bought goats and not the kids: the crew records (and gives) the
    pour-on to goats that had both treatments, and the duty's Done is still
    refused for the twins."""
    from urllib.parse import parse_qs, urlsplit

    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (dam, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": dam,
            "estimated_service_date": (BOUGHT - timedelta(days=140)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    await arrival(
        client, headers, batch_id, [goat_row(dam, findings=["LICE"]), goat_row(mate)], on=BOUGHT
    )
    treated = _pin_everywhere(monkeypatch, day_of(BOUGHT, 2))
    for goat in (dam, mate):
        await treat(farm_id, goat, ["deltamethrin"], treated)
    (first,) = await duties(farm_id, "quarantine_skin_treatment")
    assert (await _complete(client, headers, first.id)).status_code == 200
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 8))
    kidding = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": pregnancy.json()["id"],
            "date": kidded_on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "M"}, {"sex": "F"}],
        },
        headers=headers,
    )
    assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        twins = sorted((await db.execute(select(Animal.id).where(Animal.dam_id == dam))).scalars())
    (repeat,) = await duties(farm_id, "quarantine_skin_repeat")
    second_round = _pin_everywhere(monkeypatch, repeat.due_date)
    for goat in (dam, mate, *twins):
        await treat(farm_id, goat, ["deltamethrin"], second_round)
    assert (await _complete(client, headers, repeat.id)).status_code == 200
    late = await duties(farm_id, "quarantine_skin_repeat_late")
    assert sorted(goat for task in late for goat in _ids_of(task)) == twins
    _pin_everywhere(monkeypatch, late[0].due_date)
    for task in late:
        shown = await client.get(f"/api/tasks/{task.id}", headers=headers)
        assert shown.status_code == 200, shown.text
        link = shown.json()["treatment_record_url"]
        opened = {key: value[0] for key, value in parse_qs(urlsplit(link).query).items()}
        if "animal_id" in opened:
            listed = [int(opened["animal_id"])]
        else:
            target: dict[str, object] = (
                {"scope": "bucket", "bucket": opened["bucket"]}
                if "bucket" in opened
                else {"scope": "batch", "purchase_batch_id": int(opened["purchase_batch_id"])}
            )
            form = await client.post("/api/health/events/preview", json=target, headers=headers)
            assert form.status_code == 200, form.text
            listed = form.json()["target_animal_ids"]
        assert set(_ids_of(task)) <= set(listed), (
            f"the duty names the twins {_ids_of(task)}, and its link {link} opens a form that "
            f"lists {listed} (the dam {dam} and her pen-mate {mate})"
        )


async def test_r5_a_mange_course_ends_once_its_scraping_is_corrected_to_negative(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R59 ('repeated 14 days later'; at most 4 treatments, then the vet) and
    IR16 (a voided result re-settles what it started). A buck's scraping is
    entered POSITIVE and he gets his first ivermectin injection. Two days
    later the lab corrects it: another goat's slide; his is NEGATIVE. His
    course is over (at most the repeat already booked is still given). It
    must not go on for ever: an injection every 14 days for as long as he is
    in the shed, each with 28 days of meat withdrawal and a new worm count to
    wait for, so that his batch can never leave."""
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
        [
            {
                "animal_id": itchy,
                "kind": "SKIN_SCRAPING",
                "results": [lab("SKIN_SCRAPING", "POSITIVE")],
            }
        ],
        on=BOUGHT,
    )
    slide = sample_of(taken, itchy, "SKIN_SCRAPING")
    (first,) = await goat_steps(batch_id, "quarantine_mange_treatment")
    injected = pin(monkeypatch, day_of(BOUGHT, 2))
    await treat(farm_id, itchy, ["ivermectin"], injected, product="Ivermectin inj", route="SC")
    assert (await _complete(client, headers, first.id)).status_code == 200
    corrected = pin(monkeypatch, DAY4)
    await void_result(client, headers, slide["results"][0]["id"], "Another goat's slide")
    await results(client, headers, slide["id"], [lab("SKIN_SCRAPING", "NEGATIVE")])
    await sweep(monkeypatch, farm_id, corrected)
    more: list[date] = []
    while len(more) < 4:
        asked = await _pending_of(batch_id, "quarantine_mange_treatment", "quarantine_mange_repeat")
        if not asked:
            break
        again = pin(monkeypatch, max(asked[0].due_date, corrected))
        await treat(farm_id, itchy, ["ivermectin"], again, product="Ivermectin inj", route="SC")
        given = await _complete(client, headers, asked[0].id)
        assert given.status_code == 200, given.text
        await sweep(monkeypatch, farm_id, again)
        more.append(again)
    assert len(more) <= 1, (
        f"his only scraping is NEGATIVE since {corrected}, and the vet is asked an ivermectin "
        f"injection again on {[day.isoformat() for day in more]} (stopped looking after four)"
    )


@pytest.mark.parametrize("since_purchase", ["kidded", "lost_her_pregnancy"])
@pytest.mark.parametrize("scan", ["OPEN", "no_sample_today"])
async def test_r5_the_day30_visit_is_saved_for_a_doe_that_kidded_or_aborted_in_the_shed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, since_purchase: str, scan: str
) -> None:
    """Design 8: 'A samples form saves every row; a row that conflicts with
    records (a doe with a loss or kidding since purchase) is saved with an
    outcome note and an owner/vet duty, never a 500 or a whole-form refusal.'
    A doe bought in kid kids in the shed on day 10 (or loses her pregnancy).
    On day 30 the vet bleeds and scans the batch and saves the visit's form:
    every row is saved, hers with the note, and the visit closes."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (doe, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    day10 = day_of(BOUGHT, 10)
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": doe,
            "estimated_service_date": (day10 - timedelta(days=150)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    _pin_everywhere(monkeypatch, day10)
    if since_purchase == "kidded":
        ended = await client.post(
            "/api/kidding",
            json={
                "breeding_record_id": pregnancy.json()["id"],
                "date": day10.isoformat(),
                "ease": "NORMAL",
                "kids": [{"sex": "F"}],
            },
            headers=headers,
        )
        assert ended.status_code == 201, ended.text
    else:
        ended = await client.post(
            f"/api/breeding/{pregnancy.json()['id']}/abort",
            json={"loss_date": day10.isoformat(), "cause": "UNKNOWN"},
            headers=headers,
        )
        assert ended.status_code == 200, ended.text
    _pin_everywhere(monkeypatch, DAY30)
    visit = await step(batch_id, "quarantine_vet_visit")
    rows: list[dict[str, object]] = []
    for goat in (doe, mate):
        rows.append({"animal_id": goat, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]})
        if goat == doe and scan == "no_sample_today":
            rows.append(
                {"animal_id": goat, "kind": "PREGNANCY_SCAN", "no_sample_reason": "Just kidded"}
            )
        else:
            rows.append(
                {
                    "animal_id": goat,
                    "kind": "PREGNANCY_SCAN",
                    "results": [
                        {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                    ],
                }
            )
    saved = await client.post(
        SAMPLES,
        json={
            "task_id": visit.id,
            "sampled_on": DAY30.isoformat(),
            "rows": rows,
            "sexes_apart": True,
        },
        headers=headers,
    )
    assert saved.status_code == 200, (
        f"the whole day-30 visit is refused because {doe} {since_purchase} since her purchase: "
        f"{saved.status_code} {saved.text}"
    )
    assert saved.json()["task_status"] == "DONE"
    hers = sample_of(saved.json(), doe, "PREGNANCY_SCAN")
    if scan == "OPEN":
        assert "kidding or a pregnancy loss" in str(hers["outcome_note"])


@pytest.mark.parametrize("treated", ["not_yet", "already"])
@pytest.mark.parametrize("sign", ["ITCHY_CRUSTED", "PALE"])
async def test_r5_a_rewritten_arrival_check_never_doubles_a_goats_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, sign: str, treated: str
) -> None:
    """R38 (1): an arrival check is corrected by voiding it and writing it
    again. On day 1 the vet finds one buck itchy (or pale), takes his scraping
    (or smear), and it is positive: his mange (or tick-fever) treatment is
    booked. On day 2 the check is voided for a pen-mate's mistyped temperature
    and written again, with the same sign on the same buck. His day-1 sample
    still stands, so he owes no second one; and whatever the vet does with a
    duty that asks for it, he must not be asked the treatment twice: an
    ivermectin injection, or a tick-fever drug with a narrow margin
    (diminazene, imidocarb), on two days running."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (sick, mate) = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    kind, asked_by, drug, courses = {
        "ITCHY_CRUSTED": (
            "SKIN_SCRAPING",
            "quarantine_skin_scraping",
            "ivermectin",
            ("quarantine_mange_treatment", "quarantine_mange_repeat"),
        ),
        "PALE": (
            "BLOOD_SMEAR",
            "quarantine_blood_smear",
            "oxytetracycline",
            ("quarantine_tick_fever_treatment",),
        ),
    }[sign]
    positive: dict[str, object] = {
        "animal_id": sick,
        "kind": kind,
        "results": [lab(kind, "POSITIVE")],
    }
    check = await arrival(
        client,
        headers,
        batch_id,
        [goat_row(sick, findings=[sign]), goat_row(mate, temperature_c="38.9")],
        on=BOUGHT,
    )
    (ask,) = await goat_steps(batch_id, asked_by)
    await samples(client, headers, ask.id, [positive], on=BOUGHT)
    (course,) = await goat_steps(batch_id, courses[0])
    assert _ids_of(course) == [sick]
    if treated == "already":
        await treat(farm_id, sick, [drug], BOUGHT, product="Vet's injection", route="SC")
        assert (await _complete(client, headers, course.id)).status_code == 200
    day2 = _pin_everywhere(monkeypatch, day_of(BOUGHT, 2))
    voided = await client.post(
        f"/api/quarantine/arrival-inspections/{check['inspection']['id']}/void",
        json={"reason": "The mate's temperature was typed wrong"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(sick, findings=[sign]), goat_row(mate, temperature_c="39.8")],
        on=BOUGHT,
    )
    again = [task for task in await _pending_of(batch_id, asked_by) if sick in _ids_of(task)]
    for task in again:
        await samples(client, headers, task.id, [positive], on=day2)
    await sweep(monkeypatch, farm_id, day2)
    treatments = [
        (task.title_key, task.status, task.due_date.isoformat())
        for task in await steps(batch_id)
        if task.title_key in courses and sick in _ids_of(task) and task.status != "SKIPPED"
    ]
    first_doses = [row for row in treatments if row[0] == courses[0]]
    pending = [row for row in treatments if row[1] == "PENDING"]
    assert len(first_doses) == 1 and len(pending) <= 1, (
        f"his {kind} was asked {len(again)} more time(s) after the rewritten check, and his "
        f"treatments are {treatments}"
    )


@pytest.mark.parametrize("fasciola_epg", [0, 20])
async def test_r5_the_fluke_drench_never_stands_for_a_kids_own_four_drug_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, fasciola_epg: int
) -> None:
    """R7: a goat under 2 months on day 4 is left out of that day's drench and
    gets the four drugs on the first handling day after she turns 2 months, by
    day 25. A kid turns 2 months on day 12, so hers is due on day 18, with or
    without fluke eggs in the batch's day-1 pool. Triclabendazole treats liver
    fluke only: the fluke drench due the same day is not her quarantine
    drench, and roundworms no drug has touched must not leave quarantine with
    her. (The crew records every drench duty the day it falls due.)"""
    from .quarantine_v2_helpers import own_age

    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, sex="M", avg_age_months=9
    )
    kid = goats[-1]
    await own_age(kid, date(2027, 1, 12), BOUGHT)
    four = await _four_group_products(client, headers)
    flukicide = await register_product(
        client, headers, "Triclabendazole 10%", ingredients=[("triclabendazole", 100)]
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    pooled = count(50, sedimentation_done=True, fasciola_epg=fasciola_epg, amphistome_epg=0)
    await samples(
        client,
        headers,
        dung.id,
        [
            {
                "animal_id": None,
                "kind": "FEC_POOLED",
                "pool_animal_ids": goats,
                "results": [pooled],
            }
        ],
        on=BOUGHT,
    )
    drench = await step(batch_id, "quarantine_deworm")
    pin(monkeypatch, DAY4)
    listed = await review(client, headers, batch_id, drench, event_date=DAY4.isoformat())
    assert listed["target_animal_ids"] == goats[:-1]
    await _day4_drenched(client, headers, monkeypatch, batch_id, goats[:-1], four)
    given: list[tuple[str, str]] = []
    for number in (5, 11, 18, 19, 25, 26, 30, 39, 45):
        day = pin(monkeypatch, day_of(BOUGHT, number))
        await sweep(monkeypatch, farm_id, day)
        for task in await _pending_of(batch_id, "quarantine_fluke_drench", *_DRENCH_ASKS):
            if task.due_date > day:
                continue
            asked = await review(client, headers, batch_id, task, event_date=day.isoformat())
            if not asked["target_animal_ids"]:
                continue
            fluke = task.title_key == "quarantine_fluke_drench" or bool(
                (task.title_args or {}).get("fluke")
            )
            dosed = await record(
                client,
                headers,
                batch_id,
                task,
                asked["target_animal_ids"],
                on=day,
                product_ids=[int(flukicide["id"])] if fluke else four,
            )
            assert dosed.status_code == 201, dosed.text
            if kid in asked["target_animal_ids"]:
                given.append((day.isoformat(), "triclabendazole" if fluke else "four drugs"))
    assert [drugs for _day, drugs in given].count("four drugs") == 1, (
        f"the kid turned 2 months on day 12; through day 45 she was asked only {given}"
    )


# ---------------------------------------------------------------------------
# Verification round 6: the week between a live vaccine and a drench the goat
# is still owed (her own re-drench, a day after the shed's, and a drench duty
# that is overdue), and the batch's re-drench duty once every goat's own page
# has the dose
# ---------------------------------------------------------------------------
_R6_DAY_11_LIVE = ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine")
_R6_GAP_VACCINES = (
    *_R6_DAY_11_LIVE,
    "quarantine_fmd_vaccine",
    "quarantine_fmd_booster",
    "quarantine_catch_up_ppr",
    "quarantine_catch_up_goat_pox",
    "quarantine_catch_up_fmd",
    "quarantine_catch_up_fmd_booster",
)
_R6_DRENCHES = ("quarantine_fluke_drench", *_DRENCH_ASKS)
_R6_ET = ("quarantine_et_dose1", "quarantine_et_booster")


async def _r6_dose_days(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    fluke_eggs: bool,
    failed_count: bool,
    drinks_on_day_4: bool,
    pale_on_day_11: bool,
    worked_first: str = "VACCINE",
    not_before: Mapping[str, int] | None = None,
) -> dict[str, list[int]]:
    """Two bucks of 12 months bought on day 1. The crew works every dose duty
    of days 4 to 44 on its day, the duties of ``worked_first`` before the
    others, each for the goats its review lists; a key of ``not_before`` waits
    until that day. The days the second buck was given each duty's dose."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=12
    )
    mate, buck = goats
    four = await _four_group_products(client, headers)
    flukicide = await register_product(
        client, headers, "Triclabendazole 10%", ingredients=[("triclabendazole", 100)]
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    pooled = count(
        50, sedimentation_done=True, fasciola_epg=20 if fluke_eggs else 0, amphistome_epg=0
    )
    pool: dict[str, object] = {
        "animal_id": None,
        "kind": "FEC_POOLED",
        "pool_animal_ids": goats,
        "results": [pooled],
    }
    await samples(client, headers, dung.id, [pool], on=BOUGHT)
    given: dict[str, list[int]] = {}
    for number in range(4, 45):
        day = pin(monkeypatch, day_of(BOUGHT, number))
        await sweep(monkeypatch, farm_id, day)
        if number == 18:
            epg: dict[int, int | None] = {mate: 200 if failed_count else 0}
            await _counts_form(client, headers, monkeypatch, batch_id, epg)
        worked: set[int] = set()
        while True:
            # Read again after every record: it may move the other duties.
            due = [
                task
                for task in await _pending_of(batch_id, *_R6_GAP_VACCINES, *_R6_DRENCHES, *_R6_ET)
                if task.due_date <= day
                and task.id not in worked
                and number >= (not_before or {}).get(task.title_key or "", 0)
            ]
            if not due:
                break
            task = min(due, key=lambda t: (t.category != worked_first, t.due_date, t.id))
            worked.add(task.id)
            key = task.title_key or ""
            if number == 11 and pale_on_day_11 and key in _R6_DAY_11_LIVE:
                await mark(client, headers, task, [buck], ["FAMACHA_4_5"])
            asked = await review(client, headers, batch_id, task, event_date=day.isoformat())
            dosed = [int(animal_id) for animal_id in asked["target_animal_ids"]]
            extra: dict[str, object] = {}
            if key in _R6_ET:
                extra["disease_target"] = "ET + TT"
            elif key == "quarantine_fluke_drench":
                extra["product_ids"] = [int(flukicide["id"])]
            elif key in _DRENCH_ASKS:
                extra["product_ids"] = four
            if number == 4 and key == "quarantine_deworm" and not drinks_on_day_4:
                dosed.remove(buck)
                extra["drench_later_ids"] = [buck]
            answer = await record(client, headers, batch_id, task, dosed, on=day, **extra)
            assert answer.status_code == 201, (number, key, answer.text)
            if buck in dosed:
                given.setdefault(key, []).append(number)
    return given


def _r6_within_a_week_of_a_drench(given: Mapping[str, list[int]]) -> list[tuple[str, int, int]]:
    """(vaccine duty, its day, the drench day) for each PPR, goat pox or FMD
    dose fewer than 7 days from a drench of his, before it or after it."""
    drenched = sorted(day for key in _R6_DRENCHES for day in given.get(key, []))
    return [
        (key, day, drench)
        for key in _R6_GAP_VACCINES
        for day in given.get(key, [])
        for drench in drenched
        if abs(day - drench) < 7
    ]


@pytest.mark.parametrize("worked_first", ["VACCINE", "DEWORMING"])
@pytest.mark.parametrize("put_off_by", ["fluke_drench_on_day_18", "pale_on_day_11"])
async def test_r6_live_vaccines_keep_their_week_before_his_own_re_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, put_off_by: str, worked_first: str
) -> None:
    """The register's day-25 row ('if fit and not re-drenched, PPR + goat pox
    today, otherwise day 40'), H08-GAP ('quarantine keeps 7 days', R11 (b), I5)
    and IR24 (the order of entry changes nothing). A buck does not drink on day
    4 and gets his four drugs on day 5, so the day-11 vaccines come too soon
    after them; the fluke drench of day 18, or pale eyelids on day 11, move
    his PPR and goat pox to day 25. His pen mate's day-18 count finds eggs: the
    shed is re-drenched on day 25, and he, whose closantel is then 20 days old,
    on day 26 (IR43). No live vaccine may be asked of him or taken the day
    before that drench, whichever of the day-25 duties the crew works first."""
    given = await _r6_dose_days(
        client,
        monkeypatch,
        fluke_eggs=put_off_by == "fluke_drench_on_day_18",
        failed_count=True,
        drinks_on_day_4=False,
        pale_on_day_11=put_off_by == "pale_on_day_11",
        worked_first=worked_first,
    )
    assert given["quarantine_drench_catch_up"] == [5, 26], f"{given}"
    assert {"quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox"} <= set(given), f"{given}"
    near = _r6_within_a_week_of_a_drench(given)
    assert near == [], f"within a week of a drench: {near}; every dose of his: {given}"


@pytest.mark.parametrize("overdue", ["quarantine_redrench", "quarantine_fluke_drench"])
async def test_r6_live_vaccines_wait_for_a_drench_of_the_shed_that_is_overdue(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, overdue: str
) -> None:
    """I5: no PPR, goat pox or FMD 'on or within 6 days after a drench, while a
    drench is owed, or 6 days before a listed drench'. The drugs come late: the
    shed's re-drench of day 25 is given on day 33, or the fluke drench of day 18
    on day 26, and its duty stands overdue on the board until then. A buck
    whose PPR and goat pox were put off on day 11 (pale eyelids) is still owed
    that drench, so his vaccines wait for it."""
    fluke = overdue == "quarantine_fluke_drench"
    given = await _r6_dose_days(
        client,
        monkeypatch,
        fluke_eggs=fluke,
        failed_count=not fluke,
        drinks_on_day_4=True,
        pale_on_day_11=True,
        not_before={overdue: 26 if fluke else 33},
    )
    assert given[overdue] == [26 if fluke else 33], f"{given}"
    near = _r6_within_a_week_of_a_drench(given)
    assert near == [], f"within a week of a drench: {near}; every dose of his: {given}"


@pytest.mark.parametrize("bought", [1, 3])
async def test_r6_a_re_drench_typed_on_the_goats_own_pages_finishes_the_batchs_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, bought: int
) -> None:
    """R8 (2) and (3): a goat whose own record since the failed count gave her
    all four drugs is left out of the re-drench ('FULL_COMBINATION'), and 'an
    all-excluded duty closes with no dose'. On day 25 the vet drenches every
    goat of the batch (one buck bought alone, or three) and types it on each
    goat's own page. The batch's duty lists nobody, so the crew can close it
    that day or the next; it must not come back three weeks later, asking for
    the four drugs again and holding the release of day 45."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=bought, sex="M", avg_age_months=14
    )
    four = await _four_group_products(client, headers)
    await _day4_drenched(client, headers, monkeypatch, batch_id, goats, four)
    await _counts_form(client, headers, monkeypatch, batch_id, dict.fromkeys(goats, 200))
    redrench = await step(batch_id, "quarantine_redrench")
    assert redrench.due_date == DAY25
    pin(monkeypatch, DAY25)
    for goat in goats:
        typed = await client.post(
            EVENTS,
            json={
                "scope": "animal",
                "animal_id": goat,
                "type": "DEWORMING",
                "date": DAY25.isoformat(),
                "product_ids": four,
            },
            headers=headers,
        )
        assert typed.status_code == 201, typed.text
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 26))
    duty = await task_by_id(redrench.id)
    closing = "closed by itself"
    if duty.status == "PENDING":
        day = day_of(BOUGHT, 26)
        listed = await review(client, headers, batch_id, duty, event_date=day.isoformat())
        assert listed["target_animal_ids"] == []
        answer = await record(client, headers, batch_id, duty, [], on=day, product_ids=four)
        closing = f"closing it with no dose: {answer.status_code} {answer.text}"
        duty = await task_by_id(redrench.id)
    assert duty.status == "DONE", (
        f"every goat had the four drugs on {DAY25}; the batch's re-drench is {duty.status}, due "
        f"{duty.due_date} ({closing})"
    )


# ---------------------------------------------------------------------------
# Verification round 7: a load typed days after it came, a mange goat's worm
# count, a treatment whose cause a correction took away, and the requests the
# pages themselves send
# ---------------------------------------------------------------------------
async def _r7_buy(world: Any, bought: date, *, count: int, sex: str, age: float) -> list[int]:
    """A load typed on the world's day with the earlier day it came."""
    answer = await world.client.post(
        "/api/purchases/new",
        json={
            "date": bought.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": count,
            "avg_age_months": age,
            "create_animals": True,
            "sex": sex,
        },
        headers=world.headers,
    )
    assert answer.status_code == 201, answer.text
    world.batch = int(answer.json()["id"])
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(Animal.id).where(Animal.purchase_batch_id == world.batch).order_by(Animal.id)
        )
        world.goats = [int(goat) for goat in rows.scalars()]
    return list(world.goats)


@pytest.mark.parametrize("typed_on", [3, 10, 20])
async def test_r7_a_load_typed_days_late_keeps_every_gap_of_the_protocol(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, typed_on: int
) -> None:
    """The load came on day 1 and is typed on day 3, 10 or 20, its first drench
    given that day (or on day 4). Every later step counts from the dose, not
    from the calendar of a load typed in time: PPR, goat pox and FMD 7 or more
    days from every drench (R11, H08-GAP), each goat's own count 14 or more days
    after her drench (R16), the re-drench 21 or more days after the closantel
    (R18), its count 14 or more days after it (R35), and no release before."""
    from .quarantine_v2_b_world import World

    w = await World.start(client, monkeypatch)
    w.at(typed_on)
    goats = await _r7_buy(w, w.d(1), count=2, sex="M", age=14)
    shelf = await w.shelf()
    await w.arrival([goat_row(goat, age_months="14") for goat in goats])
    pool: dict[str, object] = {
        "animal_id": None,
        "kind": "FEC_POOLED",
        "pool_animal_ids": goats,
        "results": [count(0, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0)],
        # Dung of the drench day says whether it came before the drench.
        **({"taken_before_drench": True} if typed_on >= 4 else {}),
    }
    await w.samples((await w.one("quarantine_dung_sample")).id, [pool])
    asks = ("quarantine_dung_counts", "quarantine_redrench_counts", "quarantine_count_catch_up")
    drenches = ("quarantine_deworm", "quarantine_redrench", "quarantine_drench_catch_up")
    given: dict[str, list[int]] = {}
    counted_on: list[int] = []
    released_on: int | None = None
    for number in range(typed_on, typed_on + 60):
        await w.sweep(number)
        worked: set[int] = set()
        while True:
            due = [
                task
                for task in await w.tasks()
                if task.purchase_batch_id == w.batch
                and task.due_date <= w.day
                and task.id not in worked
                and (task.category in ("DEWORMING", "VACCINE") or task.title_key in asks)
            ]
            if not due:
                break
            task = due[0]
            worked.add(task.id)
            key = task.title_key or ""
            if key in asks:
                open_asks = (await w.page(task.id))["open_asks"]
                if open_asks:
                    eggs = 200 if not counted_on else 0
                    counted_on.append(number)
                    readings = {int(ask["animal_id"]): eggs for ask in open_asks}
                    await w.counted(readings, key)
                continue
            listed, _left = await w.listed(task)
            extra: dict[str, object] = {}
            if task.category == "DEWORMING":
                extra["product_ids"] = shelf.four
            elif "_et_" in key or key.endswith("_et"):
                extra["disease_target"] = "ET + TT"
            dosed = await record(client, w.headers, w.batch, task, listed, on=w.day, **extra)
            assert dosed.status_code == 201, (number, key, dosed.text)
            if listed:
                kind = "drench" if key in drenches else key
                given.setdefault(kind, []).append(number)
        for task in await w.tasks("quarantine_rest", "quarantine_liver_tonic"):
            await w.done(task.id)
        if released_on is None and number >= 45:
            released_on = number if (await w.release()).status_code == 200 else None
    first, second = given["drench"]
    assert first == max(4, typed_on)
    assert second - first >= 21, given
    for part in ("ppr", "goat_pox", "fmd"):
        days = [day for key, own in given.items() if part in key for day in own]
        assert days, f"{part} was never asked: {given}"
        assert all(abs(day - drench) >= 7 for day in days for drench in (first, second)), given
    assert counted_on[0] >= first + 14, (counted_on, given)
    assert counted_on[1] >= second + 14, (counted_on, given)
    assert released_on is not None
    assert released_on >= counted_on[1], (released_on, counted_on)


async def test_r7_a_mange_goats_worm_count_waits_for_her_last_ivermectin_injection(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16 (1): a count is read 14 or more days after the last drug that kills
    worms. A buck with mange has his second ivermectin injection on day 15: a pot
    of his on day 18 would show no eggs whatever survived the four drugs of day
    4. His shed mates give theirs on day 18, he gives his on day 29."""
    from .quarantine_v2_b_world import World

    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3, "M", 14)
    itchy, *mates = goats
    shelf = await w.shelf()
    await w.arrival(
        [
            goat_row(goat, age_months="14", findings=["ITCHY_CRUSTED"] if goat == itchy else [])
            for goat in goats
        ]
    )
    await w.pool()
    await w.sampled(
        "quarantine_skin_scraping", itchy, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "POSITIVE")
    )
    for number in (1, 15):
        await w.sweep(number)
        await w.pour_on()
        await w.inject(itchy)
        await w.settle_now()
        if number == 1:
            await w.sweep(4)
            await w.drench(shelf.four)
    await w.sweep(18)
    duty = await w.one("quarantine_dung_counts")
    shown = await w.page(duty.id)
    assert {ask["animal_id"] for ask in shown["open_asks"]} == set(mates)
    assert [(ask["animal_id"], ask["not_before"]) for ask in shown["not_due"]] == [
        (itchy, w.d(29).isoformat())
    ]
    await w.counted(dict.fromkeys(mates, 0))
    await w.sweep(19)
    assert await w.asked_of(itchy, "quarantine_count_catch_up") == [
        ("quarantine_count_catch_up", 29)
    ]
    await w.sweep(29)
    late = await w.counted({itchy: 0}, "quarantine_count_catch_up", goat=itchy)
    assert late["task_status"] == "DONE"


async def test_r7_a_treatment_whose_cause_was_corrected_away_asks_nobody_and_ends_overnight(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38, IR24: ticks were typed on the wrong goat. The manager had already
    left the late-pregnant doe out of the shed's treatment when the check is
    voided and written again with no ticks. Nobody is owed a treatment any more:
    the form of the duty lists no goat, the duty is gone by the next morning, and
    no repeat follows it."""
    from .quarantine_v2_b_world import SKIN_KEYS, World

    w = await World.start(client, monkeypatch)
    _batch, (wrong, late, other) = await w.buy(3, "F", 16)
    plain = [goat_row(goat, age_months="16") for goat in (wrong, late, other)]
    check = await w.arrival([{**plain[0], "findings": ["TICKS"]}, *plain[1:]])
    duty = await w.one("quarantine_skin_treatment")
    left = await w.leave_out(duty.id, [late], "Vet: spot treatment is enough")
    assert left.status_code == 200, left.text
    await w.void_check(check)
    await w.arrival(plain)
    for task in await w.tasks(*SKIN_KEYS):
        shown = await client.post(
            "/api/health/events/preview",
            json={"scope": "bucket", "bucket": "QUARANTINE", "treats_task_id": task.id},
            headers=w.headers,
        )
        assert shown.status_code == 200, shown.text
        assert shown.json()["target_animal_ids"] == []
    await w.sweep(2)
    assert await w.asked(*SKIN_KEYS) == []
    await w.sweep(16)
    assert await w.asked(*SKIN_KEYS) == []


def _r7_record(**filled: object) -> dict[str, object]:
    """The health record form's own request: every field, blank ones null."""
    blank = (
        "animal_id",
        "bucket",
        "purchase_batch_id",
        "product_name",
        "disease_target",
        "dose",
        "route",
        "vet_name",
        "cost",
        "next_due_date",
        "schedule_template_name",
        "next_due_authority",
        "product_lot",
        "product_manufactured_on",
        "product_expires_on",
        "vaccine_valid_until",
        "certificate_number",
        "official_tag_number",
        "administered_by",
        "withdrawal_until",
        "authority_notified_at",
        "isolation_started_at",
        "notes",
        "task_id",
    )
    return {**dict.fromkeys(blank), "suspected_scheduled_disease": False, **filled}


async def test_r7_the_requests_the_pages_send_are_taken_as_they_are(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The arrival page, the samples page, the pen form, the batch form and the
    leave-out dialog, driven against this server, sent exactly these bodies for a
    load with ticks: numbers as text, blank fields as null, the samples first and
    each result alone. The forms and the server are tested apart, each against
    its own mock, so this holds the two together over the first days."""
    from .quarantine_v2_b_world import World

    w = await World.start(client, monkeypatch)
    batch, (ticky, plain, kept_out) = await w.buy(3, "F", 16)
    shelf = await w.shelf()
    pour = await register_product(
        client,
        w.headers,
        "Deltamethrin 1.25% pour-on",
        ingredients=[("deltamethrin", 12.5)],
        route="TOPICAL",
    )

    async def post(path: str, body: dict[str, object], expect: int = 200) -> Any:
        answer = await client.post(path, json=body, headers=w.headers)
        assert answer.status_code == expect, (path, body, answer.text)
        return answer.json()

    def seen(goat: int, weight: str, *findings: str) -> dict[str, object]:
        return {
            "animal_id": goat,
            "temperature_c": "39.2",
            "weight_kg": weight,
            "famacha": 2,
            "bcs": "3",
            "visibly_late_pregnant": False,
            "hold_signs": [],
            "findings": list(findings),
            "age_months": "16",
        }

    checked = await w.one("quarantine_arrival_inspection")
    await post(
        f"/api/quarantine/batches/{batch}/arrival-inspection",
        {
            "task_id": checked.id,
            "footbath_done": True,
            "sexes_apart": True,
            "goats": [seen(ticky, "24.5", "TICKS"), seen(plain, "26"), seen(kept_out, "24.5")],
        },
    )
    dung = await w.one("quarantine_dung_sample")
    taken = await post(
        SAMPLES,
        {
            "task_id": dung.id,
            "rows": [
                {
                    "animal_id": None,
                    "kind": "FEC_POOLED",
                    "tests": ["FEC"],
                    "pool_animal_ids": [ticky, plain, kept_out],
                },
                *(
                    {"animal_id": goat, "kind": "JOHNES_FAECES", "tests": ["JOHNES_PCR"]}
                    for goat in (ticky, plain, kept_out)
                ),
            ],
        },
    )
    assert taken["task_status"] == "DONE"
    pooled = {
        "test": "FEC",
        "result": "POSITIVE",
        "fec_method": "MCMASTER",
        "multiplication_factor": 50,
        "eggs_counted": 4,
        "strongyle_epg": 200,
        "sedimentation_done": True,
        "fasciola_epg": 20,
        "amphistome_epg": 0,
    }
    for sample in taken["samples"]:
        read = (
            pooled if sample["animal_id"] is None else {"test": "JOHNES_PCR", "result": "NEGATIVE"}
        )
        await post(RESULTS.format(sample=sample["id"]), {"results": [read]})
    assert await w.asked("quarantine_fluke_drench") == [("quarantine_fluke_drench", 18)]

    skin = await w.one("quarantine_skin_treatment")
    await post(
        f"/api/quarantine/steps/{skin.id}/leave-out",
        {"animal_ids": [kept_out], "reason": "Vet: spot treatment is enough"},
    )
    shown = await post(
        "/api/health/events/preview",
        {
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "treats_task_id": skin.id,
            "repeat_check": {
                "type": "TREATMENT",
                "date": w.day.isoformat(),
                "product_ids": [int(pour["id"])],
            },
            "include_same_day_repeats": False,
            "allow_partial": True,
        },
    )
    assert shown["target_animal_ids"] == [ticky, plain]
    assert [row["animal_id"] for row in shown["treats_left_out"]] == [kept_out]
    await post(
        EVENTS,
        _r7_record(
            scope="bucket",
            bucket="QUARANTINE",
            date=w.day.isoformat(),
            type="TREATMENT",
            expected_animal_ids=[ticky, plain],
            product_ids=[int(pour["id"])],
            tick_check={"answer": "NOT_COUNTED", "marked": []},
        ),
        201,
    )
    await w.finish("quarantine_skin_treatment")
    assert await w.asked("quarantine_skin_repeat") == [("quarantine_skin_repeat", 15)]

    await w.sweep(4)
    drench = await w.one("quarantine_deworm")
    listed = await post(
        "/api/health/events/preview",
        {
            "scope": "batch",
            "purchase_batch_id": batch,
            "task_id": drench.id,
            "event_date": w.day.isoformat(),
        },
    )
    assert listed["target_animal_ids"] == [ticky, plain, kept_out]
    weighed = await post(
        "/api/health/events/medicine-check",
        {
            "type": "DEWORMING",
            "scope": "batch",
            "animal_ids": listed["target_animal_ids"],
            "date": w.day.isoformat(),
            "disease_target": "Deworming",
            "task_id": drench.id,
            "purchase_batch_id": batch,
            "product_ids": shelf.four,
        },
    )
    assert {
        (row["animal_id"], row["weight_kg"], row["weight_source"]) for row in weighed["doses"]
    } == {
        (ticky, 24.5, "ARRIVAL_CHECK"),
        (plain, 26.0, "ARRIVAL_CHECK"),
        (kept_out, 24.5, "ARRIVAL_CHECK"),
    }
    await post(
        EVENTS,
        _r7_record(
            scope="batch",
            purchase_batch_id=batch,
            date=w.day.isoformat(),
            type="DEWORMING",
            disease_target="Deworming",
            task_id=drench.id,
            expected_animal_ids=[ticky, plain, kept_out],
            product_ids=shelf.four,
        ),
        201,
    )
    assert await w.tasks("quarantine_deworm") == []


@pytest.mark.parametrize("which", ["mange", "tick fever", "lice"])
async def test_r7_a_goat_left_out_of_her_own_treatment_is_not_asked_it_the_rest_of_the_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """R58, R59, R61: 'a goat left out with a recorded reason', and the owner's
    leave-out 'ends the ask'. The vet says she may not have it, and the owner
    leaves her out of the mange injection, the tick-fever treatment, or the
    shed's skin drug on the day she was put off to. Each of these duties names
    her alone, so nobody is left to treat. The crew works from the board that
    day: it may not go on saying 'the vet's ivermectin injection: <her>, record
    the treatment for every goat it lists first, then tap Done'."""
    from .quarantine_v2_b_world import World

    w = await World.start(client, monkeypatch)
    _batch, (weak, mate) = await w.buy(2, "F", 16)
    signs: dict[str, dict[str, object]] = {
        "mange": {"findings": ["ITCHY_CRUSTED"]},
        "tick fever": {"famacha": 5},
        "lice": {"findings": ["LICE"]},
    }
    sign = signs[which]
    key = {
        "mange": "quarantine_mange_treatment",
        "tick fever": "quarantine_tick_fever_treatment",
        "lice": "quarantine_skin_treatment",
    }[which]
    await w.arrival([goat_row(weak, age_months="16", **sign), goat_row(mate, age_months="16")])
    if which == "mange":
        reading = lab("SKIN_SCRAPING", "POSITIVE")
        await w.sampled("quarantine_skin_scraping", weak, "SKIN_SCRAPING", reading)
    elif which == "tick fever":
        reading = lab("BLOOD_SMEAR", "POSITIVE", smear_organism="BABESIA")
        await w.sampled("quarantine_blood_smear", weak, "BLOOD_SMEAR", reading)
    else:
        duty = await w.one(key)
        put_off = await w.leave_out(duty.id, [weak], "Sick today", again_on=w.d(4).isoformat())
        assert put_off.status_code == 200, put_off.text
        await w.pour_on(mate)
        await w.settle_now()
        await w.finish(key, goat=mate)
        await w.sweep(4)
    duty = await w.one(key, goat=weak)
    assert (duty.title_args or {})["animal_ids"] == [weak]
    left = await w.leave_out(duty.id, [weak], "Vet: too weak for it")
    assert left.status_code == 200, left.text
    shown = await client.get("/api/tasks", params={"view": "today"}, headers=w.headers)
    assert shown.status_code == 200, shown.text
    still = [
        (task["title"], task["treatment_record_url"])
        for task in shown.json()["today"]
        if task["title_key"] == key
    ]
    assert still == [], f"left out ('Vet: too weak for it'), and the board still says {still}"


async def _r7_treat_the_shed(
    w: Any, goats: list[int], product: Mapping[str, Any], tick_check: dict[str, object]
) -> None:
    """The quarantine pen's treatment, recorded through the health form."""
    saved = await w.client.post(
        EVENTS,
        json=_r7_record(
            scope="bucket",
            bucket="QUARANTINE",
            date=w.day.isoformat(),
            type="TREATMENT",
            expected_animal_ids=goats,
            product_ids=[int(product["id"])],
            tick_check=tick_check,
        ),
        headers=w.headers,
    )
    assert saved.status_code == 201, saved.text


async def _r7_ticks_survive_the_dip(w: Any, treated: list[int]) -> None:
    """Day 1: five goats' ticks counted, deltamethrin on ``treated``, Done. Day
    6: the ticks are still alive and the crew confirms it: the drug failed."""
    pour = await register_product(
        w.client,
        w.headers,
        "Deltamethrin 1.25% pour-on",
        ingredients=[("deltamethrin", 12.5)],
        route="TOPICAL",
    )
    counted = treated[:5]
    before = [{"animal_id": goat, "ticks": 30} for goat in counted]
    await _r7_treat_the_shed(w, treated, pour, {"answer": "COUNTED", "marked": before})
    await w.finish("quarantine_skin_treatment")
    checks = await w.client.get("/api/health/tick-checks", headers=w.headers)
    (check,) = checks.json()["checks"]
    await w.sweep(6)
    recheck = await w.client.post(
        f"/api/health/tick-checks/{check['id']}/recheck",
        json={
            "goats": [{"animal_id": goat, "ticks": 28} for goat in counted],
            "failure_confirmed": True,
            "application_ok": True,
        },
        headers=w.headers,
    )
    assert recheck.status_code == 200, recheck.text
    assert recheck.json()["result"] == "FAILED"


async def _r7_dips_on_the_board(w: Any) -> list[dict[str, Any]]:
    """The duties, overdue or due today, that ask to treat the shed's skin."""
    from .quarantine_v2_b_world import SKIN_KEYS

    asked: list[dict[str, Any]] = []
    for view in ("overdue", "today"):
        board = await w.client.get(
            "/api/tasks", params={"view": view, "active_limit": 200}, headers=w.headers
        )
        assert board.status_code == 200, board.text
        asked += [
            {"view": view, **task}
            for task in board.json()[view]
            if task["title_key"] in {"tick_retreat", *SKIN_KEYS}
        ]
    return asked


async def test_r7_a_failed_tick_recheck_asks_the_shed_for_one_dip_not_two(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R60, IR25: 'No goat is asked two skin treatments within 14 days', but for
    the one re-treat a failed tick recheck orders. The crew pours deltamethrin on
    the shed and finds the ticks alive on day 6, all through the routes the pages
    use. The shed is owed one dip: the board may not ask for it twice, as the
    shed's own treatment (by now 'overdue', with no word that its drug failed)
    and as 'Re-treat QUARANTINE now, use amitraz': two crews, or two shifts,
    would dip the same goats twice."""
    from .quarantine_v2_b_world import SKIN_KEYS, World

    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(6, "F", 16)
    await w.arrival([goat_row(goat, age_months="16", findings=["TICKS"]) for goat in goats])
    dip = await register_product(
        client, w.headers, "Amitraz 12.5% EC", ingredients=[("amitraz", 125)], route="TOPICAL"
    )
    await _r7_ticks_survive_the_dip(w, list(goats))

    asked = await _r7_dips_on_the_board(w)
    said = [(task["view"], task["due_date"], task["title"]) for task in asked]
    assert len(asked) == 1, f"one dip is owed, and the board asks for it {len(asked)} times: {said}"

    await _r7_treat_the_shed(w, list(goats), dip, {"answer": "NOT_COUNTED", "marked": []})
    await w.done(asked[0]["id"])
    await w.sweep(7)
    assert await _r7_dips_on_the_board(w) == []
    assert await w.asked(*SKIN_KEYS) == [("quarantine_skin_repeat", 20)]


async def test_r7_a_kid_left_out_of_the_dip_stays_out_of_the_re_treat_it_leads_to(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58: 'a kid under the label's age is left out', and the dialog says 'No
    day: they are not treated for this finding'. The ticks survive the dip and
    the shed is treated again for the same finding. Whatever duty asks for it,
    the form behind its link may not list her as a goat to treat."""
    from .quarantine_v2_b_world import World

    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(7, "F", 16)
    does, kid = list(goats[:6]), goats[6]
    await w.arrival(
        [goat_row(doe, age_months="16", findings=["TICKS"]) for doe in does]
        + [goat_row(kid, age_months="1.5", weight_kg="6.5")]
    )
    duty = await w.one("quarantine_skin_treatment")
    left = await w.leave_out(duty.id, [kid], "Too young for the drug's label")
    assert left.status_code == 200, left.text
    await _r7_ticks_survive_the_dip(w, does)

    asked = await _r7_dips_on_the_board(w)
    assert asked, "the ticks are alive: the shed is owed a new dip"
    for task in asked:
        link = str(task["treatment_record_url"])
        own = {"treats_task_id": task["id"]} if "duty=" in link else {}
        shown = await client.post(
            "/api/health/events/preview",
            json={"scope": "bucket", "bucket": "QUARANTINE", **own},
            headers=w.headers,
        )
        assert shown.status_code == 200, shown.text
        assert kid not in shown.json()["target_animal_ids"], (
            f"left out as too young, and the form behind {task['title']!r} lists her again"
        )


# ---------------------------------------------------------------------------
# Verification round 8: the shed's skin course when two tick drugs fail in a
# row, read back from the doses themselves, and a leave-out taken back by the
# wrong person, from another farm, or twice
# ---------------------------------------------------------------------------
async def _r8_dips(goats: list[int]) -> dict[int, list[date]]:
    """Each goat's days of a tick or mite treatment that worked, oldest first: read
    from the raw rows (a pen's dip whose recheck FAILED did not work)."""
    from app.models import HealthEvent, TickCheck
    from app.models.medicine_reference import ACARICIDES

    async with get_sessionmaker()() as db:
        failed = set(
            (
                await db.execute(
                    select(TickCheck.treated_on).where(
                        TickCheck.result == "FAILED", TickCheck.voided_at.is_(None)
                    )
                )
            ).scalars()
        )
        events = (
            await db.execute(
                select(HealthEvent)
                .where(HealthEvent.animal_id.in_(goats), HealthEvent.voided_at.is_(None))
                .order_by(HealthEvent.date, HealthEvent.id)
            )
        ).scalars()
        worked: dict[int, list[date]] = {goat: [] for goat in goats}
        for event in events:
            if set(event.substances or ()) & set(ACARICIDES) and event.date not in failed:
                worked[int(event.animal_id or 0)].append(event.date)
    return worked


async def test_r8_two_tick_drugs_fail_and_every_goat_still_has_two_dips_that_worked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58 (3), R60, IR25: 'each goat in the ward from the first treatment day needs
    two treatments 14+ days apart before release'. A load comes with ticks and its
    kid is left out as too young; a clean load joins it on day 3. Deltamethrin
    fails, then amitraz. The crew does what the board says each day, with the drug
    it names, and the vet lets the kid be dipped at the shed's repeat. No goat is
    ever on two duties; none is dipped within 14 days of a dip that worked; and
    when nothing is asked any more, every goat has had two dips that worked, 14 or
    more days apart. The load does not leave while the kid still owes her second."""
    from .quarantine_v2_b_ticks import RETREAT, Shed, asks
    from .quarantine_v2_b_world import SKIN_KEYS, World

    w = await World.start(client, monkeypatch)
    first, (doe, mate, third, kid) = await w.buy(4, "F", 16)
    await w.arrival(
        [
            goat_row(doe, age_months="16", findings=["TICKS"]),
            goat_row(mate, age_months="16"),
            goat_row(third, age_months="16"),
            goat_row(kid, age_months="1.5", weight_kg="6.5"),
        ]
    )
    shed = Shed(w)
    duty = await w.one("quarantine_skin_treatment")
    left = await w.leave_out(duty.id, [kid], "Too young for the drug's label")
    assert left.status_code == 200, left.text
    drugs = {None: "deltamethrin", "AMITRAZ": "amitraz", "VET": "fipronil"}
    goats = [doe, mate, third, kid]
    story: list[tuple[int, str, list[int]]] = []

    async def work(number: int) -> None:
        """The crew treats whoever the board asks today, and taps Done."""
        for task in await w.tasks(*SKIN_KEYS, RETREAT):
            if task.due_date > w.day:
                continue
            who = asks(task)
            assert (await shed.form(task.id))["target_animal_ids"] == who
            drug = drugs[(task.title_args or {}).get("next")]
            await shed.dip(who, drug)
            story.append((number, drug, who))
            done = await w.done(task.id)
            assert done.status_code == 200, done.text

    for number in (1, 3, 6, 11, 16, 20, 25, 30, 39):
        await w.sweep(number)
        if number == 3:
            _second, more = await w.buy(2, "F", 16)
            await w.arrival([goat_row(goat, age_months="16") for goat in more])
            goats += more
        for check in await shed.checks():
            due = str(check["recheck_from"]) <= str(w.day) <= str(check["recheck_to"])
            if check["result"] is None and check["answer"] == "COUNTED" and due:
                treated = w.n(date.fromisoformat(str(check["treated_on"])))
                assert treated is not None
                # Deltamethrin and amitraz fail; the drug the vet names works.
                await shed.recheck(treated, ticks=28 if treated in (1, 6) else 0)
        named = [goat for task in await w.tasks(*SKIN_KEYS, RETREAT) for goat in asks(task)]
        assert len(named) == len(set(named)), (number, named, story)
        if number < 39:
            await work(number)
    assert sorted({(number, drug) for number, drug, _who in story}) == [
        (1, "deltamethrin"),
        (6, "amitraz"),
        (11, "fipronil"),
        (25, "fipronil"),
    ]
    # The kid stayed out until the repeat asked about her; her second is owed on day 39.
    assert [number for number, _drug, who in story if kid in who] == [25]
    owed = await w.one("quarantine_skin_repeat")
    assert (asks(owed), w.n(owed.due_date)) == ([kid], 39)

    w.at(45)
    await _every_other_step_done(first)
    async with get_sessionmaker()() as db:
        still = await db.get_one(Task, owed.id)
        still.status, still.completed_at = "PENDING", None
        await db.commit()
    w.batch = first
    refused = await w.release()
    assert refused.status_code == 409, refused.text
    await work(45)
    await w.sweep(46)
    assert await w.tasks(*SKIN_KEYS, RETREAT) == []
    for goat, days in (await _r8_dips(goats)).items():
        assert len(days) == 2, (goat, days, story)
        assert (days[1] - days[0]).days >= 14, (goat, days, story)
    await _every_other_step_done(first)
    released = await w.release()
    assert released.status_code == 200, released.text


async def test_r8_a_leave_out_is_taken_back_once_by_whoever_may_and_on_her_own_farm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R82, R83, R88, IR34: 'Take back in' on a duty that closed because its only
    goat was left out. Another farm's owner gets 404; a worker without the health
    permission, and the vet on the owner's mange decision, get 403; nothing is
    written by any of them. The owner's own request sent twice with one key books
    one duty, and the first word stays on record."""
    from .quarantine_v2_b_world import World

    other = await World.start(client, monkeypatch, email="other-r8@farm.in")
    w = await World.start(client, monkeypatch)
    _batch, (itchy, mate) = await w.buy(2, "F", 16)
    rows = [goat_row(itchy, age_months="16", findings=["ITCHY_CRUSTED"])]
    await w.arrival([*rows, goat_row(mate, age_months="16")])
    reading = lab("SKIN_SCRAPING", "POSITIVE")
    await w.sampled("quarantine_skin_scraping", itchy, "SKIN_SCRAPING", reading)
    duty = await w.one("quarantine_mange_treatment")
    left = await w.leave_out(duty.id, [itchy], "Heavy in kid")
    assert left.status_code == 200, left.text
    assert (await task_by_id(duty.id)).status == "SKIPPED"
    said = (await task_by_id(duty.id)).title_args

    path = f"/api/quarantine/steps/{duty.id}/leave-out"
    body = {"animal_ids": [itchy], "reason": "A mistake", "again_on": w.day.isoformat()}
    vet, _vet_id = await worker_headers(client, w.headers, "VET", "vet-r8@farm.in")
    cleaner, _cleaner_id = await worker_headers(client, w.headers, "CLEANER", "cleaner-r8@farm.in")
    for headers, expected in ((other.headers, 404), (cleaner, 403), (vet, 403)):
        refused = await client.post(path, json=body, headers=headers)
        assert refused.status_code == expected, (expected, refused.text)
    assert (await task_by_id(duty.id)).title_args == said
    assert await w.tasks("quarantine_mange_treatment") == []

    keyed = {**w.headers, "Idempotency-Key": "take-back-r8"}
    answers = [await client.post(path, json=body, headers=keyed) for _ in range(2)]
    assert [answer.status_code for answer in answers] == [200, 200], answers[1].text
    assert answers[0].json() == answers[1].json()
    again = await w.one("quarantine_mange_treatment")
    assert (again.id != duty.id, again.due_date) == (True, w.day)
    (row,) = ((await task_by_id(duty.id)).title_args or {})["left_out"]
    assert (row["reason"], row["taken_back"]["reason"]) == ("A mistake", "Heavy in kid")
    # Sent again without the key, there is nothing left to take back.
    late = await client.post(path, json=body, headers=w.headers)
    assert late.status_code == 409, late.text
    assert len(await w.tasks("quarantine_mange_treatment")) == 1
