"""quarantine-v2 round B: the day-1 arrival check and its findings (plan
design 9-10; R2, R3, R28, R38, R43, R58, R59, R61, R62; matrix QV-S01..S11).

Every flow runs through the API on pinned business days: the arrival form,
the samples form, the treatment step's Done (409 TREATMENT_RECORD_REQUIRED
until a live treatment of its drug class covers every goat it lists), the
vet's clearance of a finding, and the batch release's round-B refusals.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    QuarantineFinding,
    QuarantineGoatCheck,
    QuarantineInspection,
    Task,
    WeightRecord,
)

from .quarantine_v2_b_helpers import (
    arrival,
    duties,
    goat_row,
    investigations_of,
    page,
    results,
    samples,
    task_by_id,
    treat,
)
from .quarantine_v2_helpers import buy, day_of, farm, goat_steps, own_age, pin, step, steps, sweep

BOUGHT = date(2027, 3, 1)


async def buy_on(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    on: date,
    **extra: Any,
) -> tuple[int, list[int]]:
    """Buy a batch on ``on`` with the business day pinned there."""
    pin(monkeypatch, on)
    return await buy(client, headers, on, **extra)


async def _complete(
    client: httpx.AsyncClient, headers: dict[str, str], task_id: int
) -> httpx.Response:
    return await client.post(f"/api/tasks/{task_id}/complete", headers=headers)


async def test_s05_the_arrival_check_records_weights_footbath_sexes_and_closes_its_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S05: weights are written as WeightRecords, the footbath and the
    sexes-apart answers are stored, the arrival duty closes, and a goat at
    40.5 C with mouth sores gets the vet within 24 hours with the signs
    named (round C places the ward hold)."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3)
    pin(monkeypatch, BOUGHT)
    duty = await step(batch_id, "quarantine_arrival_inspection")
    body = await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(goats[0], weight_kg="21.0"),
            goat_row(goats[1], weight_kg="23.5"),
            goat_row(goats[2], temperature_c="40.5", hold_signs=["MOUTH_SORES"]),
        ],
        on=BOUGHT,
        task_id=duty.id,
        footbath_done=True,
        sexes_apart=True,
    )
    assert body["inspection"]["footbath_done"] is True
    assert body["inspection"]["sexes_apart"] is True
    assert (await task_by_id(duty.id)).status == "DONE"
    async with get_sessionmaker()() as db:
        weights = {
            row.animal_id: row.weight_kg
            for row in (
                await db.execute(select(WeightRecord).where(WeightRecord.farm_id == farm_id))
            ).scalars()
        }
    assert weights[goats[0]] == 21.0 and weights[goats[1]] == 23.5
    (fever,) = await duties(farm_id, "quarantine_fever_vet")
    assert fever.animal_id == goats[2]
    assert fever.title_args["signs"] == ["MOUTH_SORES"]
    assert "scheduled disease" in fever.title
    # A feverish goat also gets a blood smear for tick fever (R61).
    (smear,) = await goat_steps(batch_id, "quarantine_blood_smear")
    assert smear.title_args["animal_ids"] == [goats[2]]


async def test_the_arrival_check_names_exactly_the_batch_goats_and_is_recorded_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, BOUGHT)
    await arrival(client, headers, batch_id, [goat_row(goats[0])], on=BOUGHT, expect=409)
    await arrival(client, headers, batch_id, [goat_row(goats[0]), goat_row(goats[1])], on=BOUGHT)
    again = await arrival(
        client, headers, batch_id, [goat_row(goats[0]), goat_row(goats[1])], on=BOUGHT, expect=409
    )
    assert "already has an arrival check" in again["detail"]
    # A re-take is only for a goat at 40.0 C or more.
    other_batch, other = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    await arrival(
        client,
        headers,
        other_batch,
        [goat_row(other[0], recheck_temperature_c="39.0")],
        on=BOUGHT,
        expect=422,
    )


async def test_s08_a_hot_goat_breathing_fast_is_retaken_and_signs_make_it_a_suspect(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S08 (round B half): G hot and breathing fast, cool at 39.6: nothing.
    H hot and breathing fast, still 40.2: the vet and a smear, no signs. J at
    40.2 with a cough: the vet with the signs named and a smear."""
    headers, farm_id = await farm(client)
    april = date(2027, 4, 5)
    batch_id, goats = await buy_on(client, headers, monkeypatch, april, count=3)
    pin(monkeypatch, april)
    g, h, j = goats
    await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(
                g, temperature_c="40.3", hold_signs=["FAST_BREATHING"], recheck_temperature_c="39.6"
            ),
            goat_row(
                h, temperature_c="40.4", hold_signs=["FAST_BREATHING"], recheck_temperature_c="40.2"
            ),
            goat_row(j, temperature_c="40.2", hold_signs=["COUGH"]),
        ],
        on=april,
    )
    fevers = {task.animal_id: task for task in await duties(farm_id, "quarantine_fever_vet")}
    assert set(fevers) == {h, j}
    assert fevers[h].title_args["signs"] == []
    assert "scheduled disease" not in fevers[h].title
    assert fevers[j].title_args["signs"] == ["COUGH"]
    (smear,) = await goat_steps(batch_id, "quarantine_blood_smear")
    assert sorted(smear.title_args["animal_ids"]) == sorted([h, j])


async def test_s04_an_arrival_with_no_skin_finding_books_no_skin_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, BOUGHT)
    await arrival(client, headers, batch_id, [goat_row(goat) for goat in goats], on=BOUGHT)
    keys = {task.title_key for task in await steps(batch_id)}
    assert not keys & {
        "quarantine_skin_treatment",
        "quarantine_skin_scraping",
        "quarantine_blood_smear",
    }


async def test_s01_ticks_book_one_ward_treatment_that_closes_only_on_every_goats_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S01: ticks on one goat give one WARD skin treatment listing every
    goat in the shed (another batch's too). Done is refused until a live
    acaricide treatment covers each; then it is accepted and the repeat is
    dated from the latest dose day + 14."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    _other_batch, others = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    pin(monkeypatch, BOUGHT)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goats[0], findings=["TICKS"]), goat_row(goats[1])],
        on=BOUGHT,
    )
    (skin,) = [
        task
        for task in await steps(batch_id)
        if task.title_key == "quarantine_skin_treatment" and task.status == "PENDING"
    ]
    pin(monkeypatch, day_of(BOUGHT, 2))
    refused = await _complete(client, headers, skin.id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "TREATMENT_RECORD_REQUIRED"
    await treat(farm_id, goats[0], ["deltamethrin"], day_of(BOUGHT, 2))
    pin(monkeypatch, day_of(BOUGHT, 6))
    partly = await _complete(client, headers, skin.id)
    assert partly.status_code == 409
    # The goat treated on day 2 is covered; her batch-mate and the other
    # batch's goat in the shed are not.
    assert len(partly.json()["params"]["tags"]) == 2
    await treat(farm_id, goats[1], ["cypermethrin"], day_of(BOUGHT, 5))
    await treat(farm_id, others[0], ["deltamethrin"], day_of(BOUGHT, 6))
    done = await _complete(client, headers, skin.id)
    assert done.status_code == 200, done.text
    (repeat,) = [
        task
        for task in await steps(batch_id)
        if task.title_key == "quarantine_skin_repeat" and task.status == "PENDING"
    ]
    assert repeat.due_date == day_of(BOUGHT, 6) + timedelta(days=14)
    # The repeat needs treatments after the first round: the first ones never count.
    pin(monkeypatch, repeat.due_date)
    again = await _complete(client, headers, repeat.id)
    assert again.status_code == 409
    assert again.json()["reason"] == "TREATMENT_RECORD_REQUIRED"


async def test_s11_a_late_joiner_gets_a_second_treatment_and_a_kid_left_out_is_covered(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S11: a goat that came after the first treatment gets it on the
    ward's repeat, then her own second 14 days later; a goat left out with a
    reason (a kid under the label's age) counts as covered."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, BOUGHT)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goats[0], findings=["LICE"]), goat_row(goats[1])],
        on=BOUGHT,
    )
    skin = next(t for t in await steps(batch_id) if t.title_key == "quarantine_skin_treatment")
    pin(monkeypatch, day_of(BOUGHT, 2))
    for goat in goats:
        await treat(farm_id, goat, ["deltamethrin"], day_of(BOUGHT, 2))
    assert (await _complete(client, headers, skin.id)).status_code == 200
    late_batch, late = await buy_on(client, headers, monkeypatch, day_of(BOUGHT, 5), count=2)
    repeat = next(
        t
        for t in await steps(batch_id)
        if t.title_key == "quarantine_skin_repeat" and t.status == "PENDING"
    )
    pin(monkeypatch, repeat.due_date)
    for goat in [*goats, late[0]]:
        await treat(farm_id, goat, ["deltamethrin"], repeat.due_date)
    left = await client.post(
        f"/api/quarantine/steps/{repeat.id}/leave-out",
        json={"animal_id": late[1], "reason": "2-day-old kid: under the label's age"},
        headers=headers,
    )
    assert left.status_code == 200, left.text
    assert (await _complete(client, headers, repeat.id)).status_code == 200
    (second,) = await goat_steps(late_batch, "quarantine_skin_repeat_late")
    assert second.title_args["animal_ids"] == [late[0]]
    assert second.due_date == repeat.due_date + timedelta(days=14)


async def test_s02_mange_scraping_treatments_and_a_positive_rescraping(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S02: itchy crusted skin: the vet's scraping; positive: a mange
    treatment (ivermectin), its repeat 14 days later, then the re-scraping;
    positive again: the third treatment."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2)
    pin(monkeypatch, BOUGHT)
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goats[0], findings=["ITCHY_CRUSTED"]), goat_row(goats[1])],
        on=BOUGHT,
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    assert scraping.title_args["animal_ids"] == [goats[0]]
    out = await samples(
        client,
        headers,
        scraping.id,
        [
            {
                "animal_id": goats[0],
                "kind": "SKIN_SCRAPING",
                "results": [{"test": "SKIN_SCRAPING", "result": "POSITIVE"}],
            }
        ],
        on=BOUGHT,
    )
    assert out["task_status"] == "DONE"
    (first,) = await goat_steps(batch_id, "quarantine_mange_treatment")
    # Repair 1 (amendment (b), R59 (2)): the vet's ivermectin INJECTION.
    await treat(
        farm_id, goats[0], ["ivermectin"], BOUGHT, product="Ivermectin injection", route="SC"
    )
    assert (await _complete(client, headers, first.id)).status_code == 200
    (repeat,) = await goat_steps(batch_id, "quarantine_mange_repeat")
    assert repeat.due_date == BOUGHT + timedelta(days=14)
    pin(monkeypatch, repeat.due_date)
    refused = await _complete(client, headers, repeat.id)
    assert refused.status_code == 409 and refused.json()["reason"] == "TREATMENT_RECORD_REQUIRED"
    await treat(
        farm_id,
        goats[0],
        ["ivermectin"],
        repeat.due_date,
        product="Ivermectin injection",
        route="SC",
    )
    assert (await _complete(client, headers, repeat.id)).status_code == 200
    (rescrape,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    assert rescrape.title_args.get("recheck") is True
    assert rescrape.due_date == repeat.due_date + timedelta(days=14)
    pin(monkeypatch, rescrape.due_date)
    await samples(
        client,
        headers,
        rescrape.id,
        [
            {
                "animal_id": goats[0],
                "kind": "SKIN_SCRAPING",
                "results": [{"test": "SKIN_SCRAPING", "result": "POSITIVE"}],
            }
        ],
        on=rescrape.due_date,
    )
    (third,) = await goat_steps(batch_id, "quarantine_mange_repeat")
    assert third.title_args.get("treatment") == 3


async def test_s03_a_positive_smear_needs_a_tick_fever_drug_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    pin(monkeypatch, BOUGHT)
    await arrival(client, headers, batch_id, [goat_row(goats[0], findings=["PALE"])], on=BOUGHT)
    (smear,) = await goat_steps(batch_id, "quarantine_blood_smear")
    taken = await samples(
        client, headers, smear.id, [{"animal_id": goats[0], "kind": "BLOOD_SMEAR"}], on=BOUGHT
    )
    await results(
        client, headers, taken["samples"][0]["id"], [{"test": "BLOOD_SMEAR", "result": "POSITIVE"}]
    )
    (treatment,) = await goat_steps(batch_id, "quarantine_tick_fever_treatment")
    refused = await _complete(client, headers, treatment.id)
    assert refused.status_code == 409 and refused.json()["reason"] == "TREATMENT_RECORD_REQUIRED"
    # An acaricide is not a tick-fever drug.
    await treat(farm_id, goats[0], ["deltamethrin"], BOUGHT)
    assert (await _complete(client, headers, treatment.id)).status_code == 409
    await treat(farm_id, goats[0], ["buparvaquone"], BOUGHT, product="Buparvaquone")
    assert (await _complete(client, headers, treatment.id)).status_code == 200


async def test_s07_findings_hold_the_release_until_cleared_and_orchitis_is_investigated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S07: orf, an abscess and lameness each get the vet's look; the
    batch release waits until the vet clears them (round B holds the whole
    batch; round C, per goat). A buck's swollen testicle starts a
    brucellosis investigation: kept apart, an RBPT now."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3)
    pin(monkeypatch, BOUGHT)
    out = await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(goats[0], findings=["ORF"]),
            goat_row(goats[1], findings=["ABSCESS"]),
            goat_row(goats[2], findings=["LAMENESS"]),
        ],
        on=BOUGHT,
    )
    vet = await duties(farm_id, "quarantine_finding_vet")
    assert {task.animal_id for task in vet} == set(goats)
    # Every other prerequisite done (round A's release by the batch's Done).
    release = await step(batch_id, "quarantine_release")
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.purchase_batch_id == batch_id, Task.id != release.id)
            .values(status="DONE", completed_at=text("timezone('UTC', now())"))
        )
        await db.commit()
    pin(monkeypatch, day_of(BOUGHT, 45))
    held = await _complete(client, headers, release.id)
    assert held.status_code == 409, held.text
    assert "clear" in held.json()["detail"]
    for finding in out["findings"]:
        cleared = await client.post(
            f"/api/quarantine/findings/{finding['id']}/clear",
            json={
                "clearance_kind": "VET_NOTE",
                "reference": "Healed, seen today",
                "vet_name": "Dr Rao",
            },
            headers=headers,
        )
        assert cleared.status_code == 200, cleared.text
    assert not await duties(farm_id, "quarantine_finding_vet")
    assert (await _complete(client, headers, release.id)).status_code == 200
    # A buck's swollen testicle.
    male_batch, males = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    await arrival(
        client, headers, male_batch, [goat_row(males[0], findings=["ORCHITIS"])], on=BOUGHT
    )
    (investigation,) = await investigations_of(males[0])
    assert investigation.kind == "ORCHITIS" and investigation.status == "OPEN"
    (rbpt,) = await goat_steps(male_batch, "quarantine_brucellosis_rbpt")
    assert rbpt.title_args["animal_ids"] == [males[0]]
    assert [t.animal_id for t in await duties(farm_id, "brucellosis_isolate")] == [males[0]]


async def test_s06_a_stub_of_batch_average_age_counts_as_unknown_until_its_own_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S06 (R28): a batch bought at an average of 5 months: before the
    arrival check records their ages, the day-30 visit asks every female for
    the brucellosis test (age unknown counts as 6 months+); the arrival
    check's own ages correct estimated_dob and stamp own_age_recorded_on, and
    a 4-month doe is then out of the brucellosis cohort but still scanned."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=5)
    visit = await step(batch_id, "quarantine_vet_visit")
    pin(monkeypatch, day_of(BOUGHT, 30))
    before = await page(client, headers, visit.id)
    asked = {(ask["animal_id"], ask["kind"]) for ask in before["asks"]}
    assert {(goat, "SERUM") for goat in goats} <= asked
    pin(monkeypatch, BOUGHT)
    await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(goats[0], age_months="8"),
            goat_row(goats[1], age_months="9"),
            goat_row(goats[2], age_months="4"),
        ],
        on=BOUGHT,
    )
    async with get_sessionmaker()() as db:
        rows = {
            goat.id: goat
            for goat in (await db.execute(select(Animal).where(Animal.id.in_(goats)))).scalars()
        }
        checks = list((await db.execute(select(QuarantineGoatCheck))).scalars())
    for goat in goats:
        assert rows[goat].own_age_recorded_on == BOUGHT
    own_dob = rows[goats[0]].estimated_dob
    assert own_dob is not None and own_dob < BOUGHT
    assert all(check.estimated_dob_after is not None for check in checks)
    pin(monkeypatch, day_of(BOUGHT, 30))
    after = await page(client, headers, visit.id)
    asked = {(ask["animal_id"], ask["kind"]) for ask in after["asks"]}
    assert (goats[0], "SERUM") in asked and (goats[1], "SERUM") in asked
    assert (goats[2], "SERUM") not in asked
    assert (goats[2], "PREGNANCY_SCAN") in asked


async def test_s10_voiding_a_wrong_arrival_check_skips_what_it_alone_asked_for(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-S10: a mistaken 'ticks' answer voided the same day: the skin
    treatment it booked is skipped, no withdrawal is set, the findings are
    voided and a corrected check can be recorded."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    pin(monkeypatch, BOUGHT)
    out = await arrival(
        client, headers, batch_id, [goat_row(goats[0], findings=["TICKS"])], on=BOUGHT
    )
    voided = await client.post(
        f"/api/quarantine/arrival-inspections/{out['inspection']['id']}/void",
        json={"reason": "Wrong goat ticked"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    skin = [t for t in await steps(batch_id) if t.title_key == "quarantine_skin_treatment"]
    assert [t.status for t in skin] == ["SKIPPED"]
    async with get_sessionmaker()() as db:
        findings = list((await db.execute(select(QuarantineFinding))).scalars())
        inspections = list((await db.execute(select(QuarantineInspection))).scalars())
    assert all(finding.voided_at is not None for finding in findings)
    assert all(inspection.voided_at is not None for inspection in inspections)
    await arrival(client, headers, batch_id, [goat_row(goats[0])], on=BOUGHT)


async def test_a_male_reaching_four_months_with_females_in_the_shed_is_penned_apart(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2 (11): the cadence's separation check gives the Mover one duty for a
    male of the shed turning 4 months while a female 3 months+ is there; its
    Done moves nobody."""
    headers, farm_id = await farm(client)
    _female_batch, _females = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    male_batch, males = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_age_months=3
    )
    await own_age(males[0], BOUGHT - timedelta(days=100), BOUGHT)
    await sweep(monkeypatch, farm_id, day_of(BOUGHT, 10))
    assert not await duties(farm_id, "quarantine_separate_male")
    turned = BOUGHT - timedelta(days=100) + timedelta(days=125)
    await sweep(monkeypatch, farm_id, turned)
    (duty,) = await duties(farm_id, "quarantine_separate_male")
    assert duty.animal_id == males[0] and duty.category == "BUCKET_MOVE"
    pin(monkeypatch, turned)
    assert (await _complete(client, headers, duty.id)).status_code == 200
    async with get_sessionmaker()() as db:
        male = await db.get(Animal, males[0])
        assert male is not None and male.current_bucket == "QUARANTINE"
    del male_batch


async def test_the_arrival_routes_are_farm_scoped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-M05 (round B half): another farm's batch, check or finding is 404
    with nothing written."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1)
    pin(monkeypatch, BOUGHT)
    out = await arrival(
        client, headers, batch_id, [goat_row(goats[0], findings=["ORF"])], on=BOUGHT
    )
    from .conftest import create_farm

    other = await create_farm(client, {"Authorization": headers["Authorization"]}, name="Other")
    other_headers = {**headers, "X-Farm-Id": other["X-Farm-Id"]}
    for path, body in (
        (
            f"/api/quarantine/batches/{batch_id}/arrival-inspection",
            {"footbath_done": True, "sexes_apart": True, "goats": [goat_row(goats[0])]},
        ),
        (f"/api/quarantine/arrival-inspections/{out['inspection']['id']}/void", {"reason": "x"}),
        (
            f"/api/quarantine/findings/{out['findings'][0]['id']}/clear",
            {"clearance_kind": "VET_NOTE", "reference": "ok", "vet_name": "Dr"},
        ),
    ):
        response = await client.post(path, json=body, headers=other_headers)
        assert response.status_code == 404, (path, response.text)
    assert (
        await client.get(f"/api/quarantine/batches/{batch_id}", headers=other_headers)
    ).status_code == 404
    view = await client.get(f"/api/quarantine/batches/{batch_id}", headers=headers)
    assert view.status_code == 200
    assert view.json()["goats"][0]["findings"][0]["kind"] == "ORF"
    assert Decimal(view.json()["inspections"][0]["checks"][0]["temperature_c"]) == Decimal("39.2")
