"""quarantine-v2 round B: the brucellosis and Johne's chains, breeding bars
and slaughter-only exits (plan design 12-14; R5, R39-R45, R72; OD-19;
matrix QV-B02..B13, QV-X11, QV-A15).

Through the API on pinned business days: an RBPT reactor's investigation,
isolation and iELISA chain (two negatives 30+ days apart close it; a
positive bars her for life and asks the DVO report and the home-herd test
once); the slaughter-only exits; the cohort retest after a reactor left;
the Johne's PCR, pool and ELISA readings; a bar that a later pregnancy never
clears; and a bought male kept as a sire who is no breeding candidate until a
negative RBPT is on file.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal

from .quarantine_v2_b_helpers import (
    VOID_RESULT,
    arrival,
    bars_of,
    buy_on,
    count,
    duties,
    goat_row,
    investigations_of,
    lab,
    results,
    samples,
    treat,
)
from .quarantine_v2_helpers import (
    day_of,
    drench_all,
    farm,
    goat_steps,
    own_age,
    pin,
    set_goat,
    step,
    steps,
    sweep,
)

BOUGHT = date(2027, 3, 1)
DAY30 = date(2027, 3, 30)


async def _visit_with(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    rbpt: dict[int, str],
    *,
    count_: int = 3,
    sex: str = "F",
    **buy: object,
) -> tuple[int, list[int]]:
    """A batch whose day-30 visit records each goat's RBPT (``rbpt`` by goat
    index; NEGATIVE otherwise) and scans every female open (transrectal)."""
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=count_, sex=sex, avg_age_months=24, **buy
    )
    await arrival(client, headers, batch_id, [goat_row(goat) for goat in goats], on=BOUGHT)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    rows: list[dict[str, object]] = []
    for index, goat in enumerate(goats):
        rows.append(
            {
                "animal_id": goat,
                "kind": "SERUM",
                "results": [lab("RBPT", rbpt.get(index, "NEGATIVE"))],
            }
        )
        if sex == "F":
            rows.append(
                {
                    "animal_id": goat,
                    "kind": "PREGNANCY_SCAN",
                    "results": [
                        {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                    ],
                }
            )
    out = await samples(client, headers, visit.id, rows, on=DAY30, sexes_apart=True)
    assert out["task_status"] == "DONE"
    return batch_id, goats


async def _confirm(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    task_id: int,
    goat: int,
    on: date,
    result: str,
) -> dict[str, object]:
    taken = await samples(
        client, headers, task_id, [{"animal_id": goat, "kind": "SERUM", "tests": ["IELISA"]}], on=on
    )
    return await results(client, headers, taken["samples"][0]["id"], [lab("IELISA", result)])


async def test_b02_an_rbpt_reactor_is_kept_apart_and_confirmed_and_holds_the_batch(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B02: RBPT positive: her RBPT_REACTOR investigation, the keep-apart
    duty and the iELISA/CFT confirmation step; the batch is not released
    while it is open (round C: per goat, the meat males leave on day 45)."""
    headers, farm_id = await farm(client)
    batch_id, goats = await _visit_with(client, headers, monkeypatch, {0: "POSITIVE"})
    (investigation,) = await investigations_of(goats[0])
    assert investigation.kind == "RBPT_REACTOR" and investigation.status == "OPEN"
    assert [task.animal_id for task in await duties(farm_id, "brucellosis_isolate")] == [goats[0]]
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    assert confirm.title_args["animal_ids"] == [goats[0]] and confirm.due_date == DAY30
    # An INCONCLUSIVE RBPT is a reactor too (the plan's conservative reading).
    _other, more = await _visit_with(client, headers, monkeypatch, {1: "INCONCLUSIVE"}, count_=2)
    (second,) = await investigations_of(more[1])
    assert second.status == "OPEN"


async def test_b03_two_negative_confirmations_30_days_apart_close_the_investigation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B03: iELISA negative books the second at +30; a second negative 31
    days later closes it NEGATIVE; an INCONCLUSIVE confirmation is retested."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await _visit_with(client, headers, monkeypatch, {0: "POSITIVE"})
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    await _confirm(client, headers, confirm.id, goats[0], DAY30, "INCONCLUSIVE")
    (again,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    assert again.id != confirm.id
    pin(monkeypatch, again.due_date)
    await _confirm(client, headers, again.id, goats[0], again.due_date, "NEGATIVE")
    (reconfirm,) = await goat_steps(batch_id, "quarantine_brucellosis_reconfirm")
    assert reconfirm.due_date == again.due_date + timedelta(days=30)
    later = again.due_date + timedelta(days=31)
    pin(monkeypatch, later)
    await _confirm(client, headers, reconfirm.id, goats[0], later, "NEGATIVE")
    (investigation,) = await investigations_of(goats[0])
    assert investigation.status == "NEGATIVE" and investigation.closed_on == later


async def test_b04_a_confirmed_positive_is_barred_reported_and_leaves_only_for_slaughter(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B04: iELISA positive: the BRUCELLOSIS_POSITIVE bar (slaughter
    only), the DVO report and the home-herd test once. SOLD is refused
    (SLAUGHTER_ONLY); a cull needs the licensed slaughterhouse and a
    reference, and the withdrawal fence still applies; DEAD (put down) is
    accepted, and the batch's cohort is retested 30 days after she left."""
    headers, farm_id = await farm(client)
    batch_id, goats = await _visit_with(client, headers, monkeypatch, {0: "POSITIVE"})
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    await _confirm(client, headers, confirm.id, goats[0], DAY30, "POSITIVE")
    (bar,) = await bars_of(goats[0])
    assert bar.reason == "BRUCELLOSIS_POSITIVE" and bar.slaughter_only is True
    (investigation,) = await investigations_of(goats[0])
    assert investigation.status == "POSITIVE"
    (report,) = await duties(farm_id, "brucellosis_dvo_report")
    assert report.animal_id is None and report.title_args["tag"]
    assert len(await duties(farm_id, "brucellosis_home_herd_test")) == 1
    status = f"/api/animals/{goats[0]}/status"
    sold = await client.post(
        status, json={"new_status": "SOLD", "sale_price": 9000}, headers=headers
    )
    assert sold.status_code == 409 and sold.json()["reason"] == "SLAUGHTER_ONLY"
    assert sold.json()["params"]["problem"] == "LIVE_SALE"
    culled = await client.post(status, json={"new_status": "CULLED"}, headers=headers)
    assert (
        culled.status_code == 409 and culled.json()["params"]["problem"] == "DESTINATION_REQUIRED"
    )
    await treat(
        farm_id, goats[0], ["closantel"], DAY30, product="Closantel", event_type="DEWORMING"
    )
    async with get_sessionmaker()() as db:
        from sqlalchemy import update

        from app.models import HealthEvent

        await db.execute(
            update(HealthEvent)
            .where(HealthEvent.animal_id == goats[0], HealthEvent.product_name == "Closantel")
            .values(withdrawal_until=DAY30 + timedelta(days=28))
        )
        await db.commit()
    withheld = await client.post(
        status,
        json={
            "new_status": "CULLED",
            "cull_destination": "LICENSED_SLAUGHTERHOUSE",
            "removal_reference": "DVO letter 12/2027",
        },
        headers=headers,
    )
    assert withheld.status_code == 409 and withheld.json()["reason"] == "WITHDRAWAL"
    left_on = DAY30 + timedelta(days=20)
    pin(monkeypatch, left_on)
    blank = await client.post(
        status,
        json={"new_status": "DEAD", "mortality_cause_code": "PUT_DOWN", "removal_reference": "  "},
        headers=headers,
    )
    assert blank.status_code == 422
    dead = await client.post(
        status,
        json={
            "new_status": "DEAD",
            "mortality_cause_code": "PUT_DOWN",
            "removal_reference": " Vet order ",
        },
        headers=headers,
    )
    assert dead.status_code == 200, dead.text
    assert (dead.json()["status_notes"] or "").startswith("Reference: Vet order")
    (retest,) = await goat_steps(batch_id, "quarantine_brucellosis_retest")
    assert retest.due_date == left_on + timedelta(days=30)
    assert sorted(retest.title_args["animal_ids"]) == sorted(goats[1:])


async def test_a15_a_bar_survives_a_later_pregnancy_and_refuses_a_service(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-A15 (round B half): a confirmed positive keeps her bar and stays on
    the cull list; a service with her is refused BREEDING_BARRED, and a
    BREEDING move too. Recorded pregnant later, she keeps the bar; her cull
    is refused PREGNANT and a put-down needs the vet's order."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await _visit_with(client, headers, monkeypatch, {0: "POSITIVE"})
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    await _confirm(client, headers, confirm.id, goats[0], DAY30, "POSITIVE")
    await set_goat(goats[0], current_bucket="FOUNDATION", cull_candidate=False)
    _buck_batch, bucks = await buy_on(client, headers, monkeypatch, DAY30, count=1, sex="M")
    await set_goat(bucks[0], current_bucket="FOUNDATION")
    service = await client.post(
        "/api/breeding",
        json={"doe_id": goats[0], "buck_id": bucks[0], "breeding_date": DAY30.isoformat()},
        headers=headers,
    )
    assert service.status_code == 409, service.text
    assert service.json()["reason"] == "BREEDING_BARRED"
    assert service.json()["params"]["bar"] == "BRUCELLOSIS_POSITIVE"
    moved = await client.post(
        f"/api/animals/{goats[0]}/move", json={"to_bucket": "BREEDING"}, headers=headers
    )
    assert moved.status_code == 409 and moved.json()["reason"] == "BREEDING_BARRED"
    board = await client.get("/api/dashboard", headers=headers)
    assert board.status_code == 200, board.text
    assert goats[0] in [row["id"] for row in board.json()["cull_candidates"]]
    assert len(await bars_of(goats[0])) == 1
    # Recorded pregnant later (in kid when bought): the bar stays, and her
    # slaughter is unlawful: a cull is refused, and so is a put-down without
    # the vet's or veterinary officer's order.
    in_kid = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": goats[0],
            "estimated_service_date": (BOUGHT - timedelta(days=40)).isoformat(),
            "confirmed_on": DAY30.isoformat(),
        },
        headers=headers,
    )
    assert in_kid.status_code == 201, in_kid.text
    assert len(await bars_of(goats[0])) == 1
    status = f"/api/animals/{goats[0]}/status"
    culled = await client.post(
        status,
        json={
            "new_status": "CULLED",
            "cull_destination": "LICENSED_SLAUGHTERHOUSE",
            "removal_reference": "DVO letter 3/2027",
        },
        headers=headers,
    )
    assert culled.status_code == 409 and culled.json()["params"]["problem"] == "PREGNANT"
    put_down = await client.post(
        status, json={"new_status": "DEAD", "mortality_cause_code": "PUT_DOWN"}, headers=headers
    )
    assert put_down.status_code == 409, put_down.text
    assert put_down.json()["params"]["problem"] == "PUT_DOWN_PREGNANT"
    ordered = await client.post(
        status,
        json={
            "new_status": "DEAD",
            "mortality_cause_code": "PUT_DOWN",
            "removal_reference": "VO order 7",
        },
        headers=headers,
    )
    assert ordered.status_code == 200, ordered.text


async def test_t03_voiding_a_positive_rbpt_voids_its_investigation_and_skips_its_steps(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-T03 (RBPT half): the reactor's investigation is voided, its
    confirmation step and keep-apart duty are skipped; the right result goes
    on the same serum sample."""
    headers, farm_id = await farm(client)
    batch_id, goats = await _visit_with(client, headers, monkeypatch, {0: "POSITIVE"})
    from .quarantine_v2_b_helpers import samples_of

    serum = next(sample for sample in await samples_of(goats[0]) if sample.kind == "SERUM")
    from app.models import AnimalTestResult

    async with get_sessionmaker()() as db:
        result_id = (
            await db.execute(
                select(AnimalTestResult.id).where(AnimalTestResult.sample_id == serum.id)
            )
        ).scalar_one()
    voided = await client.post(
        VOID_RESULT.format(result=result_id), json={"reason": "Misread"}, headers=headers
    )
    assert voided.status_code == 200, voided.text
    (investigation,) = await investigations_of(goats[0])
    assert investigation.voided_at is not None
    assert [
        t.status for t in await steps(batch_id) if t.title_key == "quarantine_brucellosis_confirm"
    ] == ["SKIPPED"]
    assert not await duties(farm_id, "brucellosis_isolate")
    await results(client, headers, serum.id, [lab("RBPT", "NEGATIVE")])


async def test_b11_a_failed_rbpt_sample_is_taken_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _farm_id = await farm(client)
    batch_id, goats = await _visit_with(
        client, headers, monkeypatch, {0: "SAMPLE_FAILED"}, count_=1
    )
    (again,) = await goat_steps(batch_id, "quarantine_resample")
    assert again.title_args["animal_ids"] == goats and again.title_args["kind"] == "SERUM"
    assert again.title_args["tests"] == ["RBPT"]


async def test_b08_johnes_pcr_positive_elisa_retest_and_an_unconfirmed_reactor(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B08: a PCR positive: the JOHNES_POSITIVE bar (slaughter only), the
    written report, segregation and the source flock's other goats listed;
    an ELISA positive with a negative PCR retests both; positive again with
    the PCR negative: the JOHNES_REACTOR bar. No result here holds a vaccine
    or a pen-mate."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24)
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            *({"animal_id": goat, "kind": "JOHNES_FAECES"} for goat in goats),
        ],
        on=BOUGHT,
    )
    own = {
        row["animal_id"]: row["id"] for row in taken["samples"] if row["kind"] == "JOHNES_FAECES"
    }
    pin(monkeypatch, day_of(BOUGHT, 10))
    await results(client, headers, own[goats[0]], [lab("JOHNES_PCR", "POSITIVE")])
    (bar,) = await bars_of(goats[0])
    assert bar.reason == "JOHNES_POSITIVE" and bar.slaughter_only
    assert len(await duties(farm_id, "johnes_report")) == 1
    assert [t.animal_id for t in await duties(farm_id, "johnes_segregate")] == [goats[0]]
    (source,) = await duties(farm_id, "johnes_source_goats")
    assert len(source.title_args["tags"]) == 2
    await results(client, headers, own[goats[1]], [lab("JOHNES_PCR", "NEGATIVE")])
    await results(client, headers, own[goats[2]], [lab("JOHNES_PCR", "NEGATIVE")])
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    out = await samples(
        client,
        headers,
        visit.id,
        [{"animal_id": goat, "kind": "SERUM", "tests": ["RBPT", "JOHNES_ELISA"]} for goat in goats]
        + [
            {
                "animal_id": goat,
                "kind": "PREGNANCY_SCAN",
                "results": [
                    {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                ],
            }
            for goat in goats
        ],
        on=DAY30,
        sexes_apart=True,
    )
    serum = {row["animal_id"]: row["id"] for row in out["samples"] if row["kind"] == "SERUM"}
    await results(
        client, headers, serum[goats[1]], [lab("RBPT", "NEGATIVE"), lab("JOHNES_ELISA", "POSITIVE")]
    )
    (retest,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    assert (
        retest.title_args["animal_ids"] == [goats[1]]
        and retest.title_args.get("with_elisa") is True
    )
    again = await samples(
        client,
        headers,
        retest.id,
        [
            {"animal_id": goats[1], "kind": "JOHNES_FAECES"},
            {"animal_id": goats[1], "kind": "SERUM", "tests": ["JOHNES_ELISA"]},
        ],
        on=DAY30,
    )
    by_kind = {row["kind"]: row["id"] for row in again["samples"]}
    await results(client, headers, by_kind["JOHNES_FAECES"], [lab("JOHNES_PCR", "NEGATIVE")])
    await results(client, headers, by_kind["SERUM"], [lab("JOHNES_ELISA", "POSITIVE")])
    reasons = {bar.reason for bar in await bars_of(goats[1])}
    assert reasons == {"JOHNES_REACTOR"}


async def test_b09_an_owner_pool_of_johnes_samples_and_its_member_retests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B09: the owner's priced pool of 4 answers each member; a positive
    pool asks each member's own result from the stored samples."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=4, avg_age_months=24)
    dung = await step(batch_id, "quarantine_dung_sample")
    out = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            {"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats},
        ],
        on=BOUGHT,
    )
    assert out["task_status"] == "DONE"
    pool = next(row for row in out["samples"] if row["kind"] == "JOHNES_FAECES")
    await results(client, headers, pool["id"], [lab("JOHNES_PCR", "POSITIVE")])
    retests = await goat_steps(batch_id, "quarantine_johnes_retest")
    assert sorted(goat for task in retests for goat in task.title_args["animal_ids"]) == goats
    assert all(task.title_args.get("from_stored") is True for task in retests)
    for goat in goats:
        assert await bars_of(goat) == []


async def test_x11_an_egg_shedder_after_the_re_drench_is_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-X11 (round B half): eggs on her count after the re-drench: the
    EGGS_AFTER_REDRENCH bar; she may be sold for meat out of QUARANTINE after
    the batch's day 45 (refused on day 44); a normal quarantine goat keeps
    the existing refusal."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=10
    )
    pin(monkeypatch, day_of(BOUGHT, 4))
    await drench_all(client, headers, batch_id, day_of(BOUGHT, 4))
    pin(monkeypatch, day_of(BOUGHT, 18))
    counts = await step(batch_id, "quarantine_dung_counts")
    out = await samples(
        client,
        headers,
        counts.id,
        [{"animal_id": goat, "kind": "FEC"} for goat in goats],
        on=day_of(BOUGHT, 18),
    )
    await results(client, headers, out["samples"][0]["id"], [count(150)])
    redrench = next(t for t in await steps(batch_id) if t.title_key == "quarantine_redrench")
    pin(monkeypatch, redrench.due_date)
    from .quarantine_v2_helpers import record_reviewed

    recorded = await record_reviewed(client, headers, batch_id, redrench, on=redrench.due_date)
    assert recorded.status_code == 201, recorded.text
    (counts_after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    assert counts_after.due_date == redrench.due_date + timedelta(days=14)
    pin(monkeypatch, counts_after.due_date)
    taken = await samples(
        client,
        headers,
        counts_after.id,
        [{"animal_id": goat, "kind": "FEC"} for goat in goats],
        on=counts_after.due_date,
    )
    shedder = taken["samples"][0]["animal_id"]
    await results(client, headers, taken["samples"][0]["id"], [count(50)])
    assert [bar.reason for bar in await bars_of(shedder)] == ["EGGS_AFTER_REDRENCH"]
    status = f"/api/animals/{shedder}/status"
    pin(monkeypatch, day_of(BOUGHT, 44))
    early = await client.post(
        status,
        json={"new_status": "SOLD", "sale_price": 8000, "date": day_of(BOUGHT, 44).isoformat()},
        headers=headers,
    )
    assert early.status_code == 409
    # Past day 45 and past the re-drench's withdrawal.
    from app.models import HealthEvent

    async with get_sessionmaker()() as db:
        from sqlalchemy import func

        held = (
            await db.execute(
                select(func.max(HealthEvent.withdrawal_until)).where(
                    HealthEvent.animal_id.in_(goats)
                )
            )
        ).scalar_one()
    sale_day = max(day_of(BOUGHT, 50), (held or day_of(BOUGHT, 50)) + timedelta(days=1))
    pin(monkeypatch, sale_day)
    other = next(goat for goat in goats if goat != shedder)
    normal = await client.post(
        f"/api/animals/{other}/status",
        json={"new_status": "SOLD", "sale_price": 8000},
        headers=headers,
    )
    assert normal.status_code == 409 and normal.json()["reason"] == "IN_QUARANTINE", normal.text
    # Repair 1 (IR13; PCA (Slaughter House) Rules 2001 r. 3(2)(iv)): a stub
    # of batch-average age is of unknown age, so his meat sale needs the
    # vet's certificate reference.
    uncertified = await client.post(
        status, json={"new_status": "SOLD", "sale_price": 8000}, headers=headers
    )
    assert uncertified.status_code == 409, uncertified.text
    assert uncertified.json()["params"]["problem"] == "AGE_UNKNOWN"
    sold = await client.post(
        status,
        json={"new_status": "SOLD", "sale_price": 8000, "removal_reference": "Vet cert 4/2027"},
        headers=headers,
    )
    assert sold.status_code == 200, sold.text


async def test_b13_a_bought_male_kept_as_a_sire_waits_for_a_negative_rbpt(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B13 (R44): a male released without an RBPT, then kept as a sire:
    an RBPT duty is created; he is no buck candidate and refused as a sire
    (BREEDING_BARRED, SIRE_RBPT_REQUIRED) until a live negative RBPT is on
    file."""
    headers, farm_id = await farm(client)
    _batch, males = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=14
    )
    await set_goat(males[0], current_bucket="FOUNDATION")
    later = day_of(BOUGHT, 60)
    pin(monkeypatch, later)
    kept = await client.patch(
        f"/api/animals/{males[0]}", json={"retain_as_sire": True}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    (duty,) = await duties(farm_id, "herd_test_sample")
    assert duty.animal_id == males[0] and duty.title_args["tests"] == ["RBPT"]
    candidates = await client.get(
        "/api/breeding/candidates", params={"kind": "buck"}, headers=headers
    )
    assert candidates.status_code == 200, candidates.text
    assert males[0] not in [row["id"] for row in candidates.json()["candidates"]]
    _does_batch, does = await buy_on(
        client, headers, monkeypatch, later, count=1, avg_age_months=20
    )
    await set_goat(does[0], current_bucket="FOUNDATION")
    service = await client.post(
        "/api/breeding",
        json={"doe_id": does[0], "buck_id": males[0], "breeding_date": later.isoformat()},
        headers=headers,
    )
    assert service.status_code == 409 and service.json()["params"]["bar"] == "SIRE_RBPT_REQUIRED"
    taken = await samples(
        client, headers, duty.id, [{"animal_id": males[0], "kind": "SERUM"}], on=later
    )
    await results(client, headers, taken["samples"][0]["id"], [lab("RBPT", "NEGATIVE")])
    async with get_sessionmaker()() as db:
        from app.services.bars import breeding_refusal

        male = await db.get(Animal, males[0])
        assert male is not None
        assert await breeding_refusal(db, male) is None


async def test_b12_a_female_turning_6_months_after_day_30_gets_her_rbpt_on_the_next_handling_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-B12: a female who turns 6 months on day 36 joins the brucellosis
    cohort then; the cadence books her RBPT on day 39."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=12)
    young = goats[1]
    born = day_of(BOUGHT, 36) - timedelta(days=183)
    await own_age(young, born, BOUGHT)
    await own_age(goats[0], BOUGHT - timedelta(days=400), BOUGHT)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, DAY30)
    await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": goats[0], "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
            *(
                {
                    "animal_id": goat,
                    "kind": "PREGNANCY_SCAN",
                    "results": [
                        {"test": "PREGNANCY_SCAN", "result": "OPEN", "scan_route": "TRANSRECTAL"}
                    ],
                }
                for goat in goats
            ),
        ],
        on=DAY30,
        sexes_apart=True,
    )
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 33))
    assert not await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 37))
    (rbpt,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    assert rbpt.title_args["animal_ids"] == [young]
    assert rbpt.due_date == day_of(BOUGHT, 39)
