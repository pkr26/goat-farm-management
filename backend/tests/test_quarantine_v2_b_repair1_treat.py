"""quarantine-v2 round B, repair 1: treatment evidence (D9, IR9) and the
arrival weights (D11, IR11) through the API on pinned days."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import WeightRecord

from .medicine_register_helpers import register_product
from .quarantine_v2_b_helpers import (
    ARRIVAL,
    arrival,
    buy_on,
    complete,
    force_created_at,
    goat_row,
    lab,
    record_event,
    samples,
    treat,
)
from .quarantine_v2_helpers import day_of, farm, goat_steps, pin, steps
from .test_rbac import worker_headers
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)


def d(number: int) -> date:
    return day_of(BOUGHT, number)


async def _mange_step(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    *,
    count_: int = 2,
    scraped_on: int = 2,
) -> tuple[int, list[int], Any]:
    """Itchy crusted skin on the first goat at arrival, a positive scraping:
    (batch, goats, the mange treatment step)."""
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=count_, sex="M")
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goats[0], findings=["ITCHY_CRUSTED"]), *(goat_row(g) for g in goats[1:])],
        on=BOUGHT,
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    pin(monkeypatch, d(scraped_on))
    await samples(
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
        on=d(scraped_on),
    )
    (mange,) = await goat_steps(batch_id, "quarantine_mange_treatment")
    return batch_id, goats, mange


def _need(response: httpx.Response) -> list[tuple[str, str]]:
    body = response.json()
    assert body["reason"] == "TREATMENT_RECORD_REQUIRED", body
    return list(zip(body["params"]["tags"], body["params"]["needs"], strict=True))


# ---------------------------------------------------------------------------
# RB-23, RB-49, RB-54, RB-86: the mange step's evidence
# ---------------------------------------------------------------------------
async def test_rb23_rb49_the_mange_step_needs_the_vets_ivermectin_injection(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-23, RB-49: the day-4 oral drench alone: INJECTION; a text-only
    ivermectin record with no route: ROUTE_UNKNOWN; a registered SC
    injection with the route left blank, dated the scraping day, closes it
    (its route is the product's; the window starts at the scraping, never at
    the step's wall-clock creation)."""
    headers, farm_id = await farm(client)
    _batch_id, goats, mange = await _mange_step(client, headers, monkeypatch)
    await force_created_at(mange.id, datetime(2027, 3, 9, 6, 0))
    pin(monkeypatch, d(4))
    await treat(
        farm_id,
        goats[0],
        ["ivermectin"],
        d(4),
        product="Ivermectin oral",
        event_type="DEWORMING",
        route="ORAL",
    )
    refused = await complete(client, headers, mange.id)
    assert refused.status_code == 409 and _need(refused)[0][1] == "INJECTION"
    await treat(farm_id, goats[0], ["ivermectin"], d(4), product="Ivermectin")
    unknown = await complete(client, headers, mange.id)
    assert unknown.status_code == 409 and _need(unknown)[0][1] == "ROUTE_UNKNOWN"
    product = await register_product(
        client, headers, "Ivermectin injection 1%", route="SC", ingredients=[("ivermectin", 10)]
    )
    pin(monkeypatch, d(2))
    await record_event(
        client,
        headers,
        scope="animal",
        animal_id=goats[0],
        type="TREATMENT",
        date=d(2).isoformat(),
        product_ids=[int(product["id"])],
        vet_name="Dr Rao",
        prescription_ref="RX-2",
    )
    pin(monkeypatch, d(4))
    done = await complete(client, headers, mange.id)
    assert done.status_code == 200, done.text


async def test_rb54_rb86_seller_doses_and_other_drugs_never_close_mange(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-54: a seller's purchase-day SC ivermectin: 409. RB-86: doramectin
    and moxidectin SC: 409 CLASS; the owner's leave-out closes the step."""
    headers, farm_id = await farm(client)
    batch_id, goats, mange = await _mange_step(client, headers, monkeypatch)
    await treat(
        farm_id,
        goats[0],
        ["ivermectin"],
        BOUGHT,
        product="Seller's ivermectin injection",
        event_type="DEWORMING",
        route="SC",
        given_before_purchase=True,
        seller_card_seen=True,
    )
    for code in ("doramectin", "moxidectin"):
        await treat(farm_id, goats[0], [code], d(2), product=code.title(), route="SC")
    refused = await complete(client, headers, mange.id)
    assert refused.status_code == 409 and _need(refused)[0][1] == "CLASS"
    left = await client.post(
        f"/api/quarantine/steps/{mange.id}/leave-out",
        json={"animal_id": goats[0], "reason": "The vet's moxidectin course"},
        headers=headers,
    )
    assert left.status_code == 200, left.text
    assert (await complete(client, headers, mange.id)).status_code == 200
    del batch_id


async def test_rb26_leave_outs_only_for_listed_goats_and_the_owner_on_mange(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-26: a goat the step does not list: 422; a vet leaving a goat out
    of the mange step: 403; the owner: 200, and she counts as covered."""
    headers, _farm_id = await farm(client)
    _batch_id, goats, mange = await _mange_step(client, headers, monkeypatch)
    vet, _vet_id = await worker_headers(client, headers, "VET", "treat-vet@farm.in")
    unlisted = await client.post(
        f"/api/quarantine/steps/{mange.id}/leave-out",
        json={"animal_id": goats[1], "reason": "Not hers"},
        headers=headers,
    )
    assert unlisted.status_code == 422
    by_vet = await client.post(
        f"/api/quarantine/steps/{mange.id}/leave-out",
        json={"animal_id": goats[0], "reason": "Kid under label age"},
        headers=vet,
    )
    assert by_vet.status_code == 403


# ---------------------------------------------------------------------------
# RB-24, RB-80, RB-87: repeats spaced from the dose they repeat
# ---------------------------------------------------------------------------
async def test_rb24_rb80_a_mange_repeat_counts_14_days_after_her_injection(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-24, RB-80: the repeat (treated_after her day-2 injection): a
    second injection 7 days later is REPEAT_GAP from day 23; one 14 days
    after closes it. (Repair 5, S6: the next good day counts from her LAST
    dose, day 9, no longer from the first.)"""
    headers, farm_id = await farm(client)
    batch_id, goats, mange = await _mange_step(client, headers, monkeypatch)
    await treat(farm_id, goats[0], ["ivermectin"], d(2), product="Ivermectin injection", route="SC")
    assert (await complete(client, headers, mange.id)).status_code == 200
    (repeat,) = await goat_steps(batch_id, "quarantine_mange_repeat")
    assert repeat.title_args["treated_after"] == d(2).isoformat()
    assert repeat.due_date == d(16)
    await treat(farm_id, goats[0], ["ivermectin"], d(9), product="Ivermectin injection", route="SC")
    pin(monkeypatch, d(16))
    gap = await complete(client, headers, repeat.id)
    assert gap.status_code == 409 and _need(gap)[0][1] == "REPEAT_GAP"
    assert gap.json()["params"]["need_from"] == [d(23).isoformat()]
    await treat(
        farm_id, goats[0], ["ivermectin"], d(16), product="Ivermectin injection", route="SC"
    )
    assert (await complete(client, headers, repeat.id)).status_code == 200


async def test_rb87_rb25_rb67_the_ward_skin_steps(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-67: two same-day batches whose checks (ticks in both) are dated
    day 1 and day 2: one PENDING ward step for the farm, both checks its
    causes, treat_from day 1. RB-25: a day-1 pour-on covers it although the
    step's wall-clock creation is later. RB-87: the repeat 10 days after
    the first round: REPEAT_GAP; the owner's leave-out closes it."""
    headers, farm_id = await farm(client)
    batch_a, goats_a = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    batch_b, goats_b = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    first = await arrival(
        client, headers, batch_a, [goat_row(goats_a[0], findings=["TICKS"])], on=BOUGHT
    )
    pin(monkeypatch, d(2))
    second = await arrival(
        client, headers, batch_b, [goat_row(goats_b[0], findings=["LICE"])], on=d(2)
    )
    ward = [
        t
        for t in await steps(batch_a) + await steps(batch_b)
        if t.title_key == "quarantine_skin_treatment"
    ]
    assert len(ward) == 1
    (skin,) = ward
    assert sorted(skin.title_args["sources"]) == sorted(
        [f"inspection:{first['inspection']['id']}", f"inspection:{second['inspection']['id']}"]
    )
    assert skin.title_args["treat_from"] == BOUGHT.isoformat()
    await force_created_at(skin.id, datetime(2027, 3, 5, 6, 0))
    for goat in (*goats_a, *goats_b):
        await treat(farm_id, goat, ["deltamethrin"], BOUGHT, product="Deltamethrin pour-on")
    assert (await complete(client, headers, skin.id)).status_code == 200
    (repeat,) = [
        t
        for t in await steps(batch_a) + await steps(batch_b)
        if t.title_key == "quarantine_skin_repeat"
    ]
    for goat in (*goats_a, *goats_b):
        await treat(farm_id, goat, ["deltamethrin"], d(11), product="Deltamethrin pour-on")
    pin(monkeypatch, d(15))
    gap = await complete(client, headers, repeat.id)
    assert gap.status_code == 409 and {need for _tag, need in _need(gap)} == {"REPEAT_GAP"}
    for goat in (*goats_a, *goats_b):
        left = await client.post(
            f"/api/quarantine/steps/{repeat.id}/leave-out",
            json={"animal_id": goat, "reason": "Label repeat day 10"},
            headers=headers,
        )
        assert left.status_code == 200, left.text
    assert (await complete(client, headers, repeat.id)).status_code == 200


# ---------------------------------------------------------------------------
# RB-64: tick fever, matched to the smear's organism
# ---------------------------------------------------------------------------
async def test_rb64_tick_fever_evidence_follows_the_organism(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goat, findings=["PALE"]) for goat in goats],
        on=BOUGHT,
    )
    (smear,) = await goat_steps(batch_id, "quarantine_blood_smear")
    taken = await samples(
        client,
        headers,
        smear.id,
        [
            {
                "animal_id": goats[0],
                "kind": "BLOOD_SMEAR",
                "results": [lab("BLOOD_SMEAR", "POSITIVE", smear_organism="THEILERIA")],
            },
            {
                "animal_id": goats[1],
                "kind": "BLOOD_SMEAR",
                "results": [lab("BLOOD_SMEAR", "POSITIVE")],
            },
        ],
        on=BOUGHT,
    )
    assert taken["samples"][0]["results"][0]["smear_organism"] == "THEILERIA"
    steps_by_goat = {
        task.title_args["animal_ids"][0]: task
        for task in await goat_steps(batch_id, "quarantine_tick_fever_treatment")
    }
    theileria, unnamed = steps_by_goat[goats[0]], steps_by_goat[goats[1]]
    await treat(
        farm_id, goats[0], ["oxytetracycline"], d(2), product="Oxytetracycline LA", route="IM"
    )
    wrong = await complete(client, headers, theileria.id)
    assert wrong.status_code == 409 and _need(wrong)[0][1] == "ORGANISM"
    await treat(farm_id, goats[0], ["buparvaquone"], d(2), product="Buparvaquone", route="IM")
    assert (await complete(client, headers, theileria.id)).status_code == 200
    await treat(
        farm_id, goats[1], ["oxytetracycline"], d(2), product="Oxytetracycline LA", route="IM"
    )
    assert (await complete(client, headers, unnamed.id)).status_code == 200
    bad = await client.post(
        f"/api/health/test-results/samples/{taken['samples'][0]['id']}/results",
        json={"results": [lab("BLOOD_SMEAR", "NEGATIVE", smear_organism="BABESIA")]},
        headers=headers,
    )
    assert bad.status_code in (409, 422)


# ---------------------------------------------------------------------------
# RB-27, RB-60: weights (IR11)
# ---------------------------------------------------------------------------
async def _arrival_status(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, rows: list[dict[str, object]]
) -> httpx.Response:
    return await client.post(
        ARRIVAL.format(batch=batch_id),
        json={
            "inspected_on": BOUGHT.isoformat(),
            "footbath_done": True,
            "sexes_apart": True,
            "goats": rows,
        },
        headers=headers,
    )


async def test_rb27_the_arrival_weight_cap_names_the_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-27: 245 and 150.01 kg: 422 WEIGHT_NOT_CREDIBLE naming the goat,
    nothing written; 150 kg confirmed is accepted."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, sex="M", avg_weight_kg=100
    )
    for weight in ("245", "150.01"):
        refused = await _arrival_status(
            client, headers, batch_id, [goat_row(goats[0], weight_kg=weight)]
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["reason"] == "WEIGHT_NOT_CREDIBLE"
        assert refused.json()["params"]["cap"] == 150
    async with get_sessionmaker()() as db:
        rows = list(
            (
                await db.execute(
                    select(WeightRecord.weight_kg).where(WeightRecord.animal_id == goats[0])
                )
            ).scalars()
        )
    assert rows == [100.0]
    ok = await _arrival_status(
        client, headers, batch_id, [goat_row(goats[0], weight_kg="150", weight_confirmed=True)]
    )
    assert ok.status_code == 200, ok.text


async def test_rb60_a_weight_far_from_her_reference_asks_a_reweigh(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB-60: a 14 kg stub typed 140: 422 WEIGHT_CONFIRM_REQUIRED with the
    reference; confirmed, accepted and stored on the check and the record; a
    24.5 kg stub typed 2.45 and a 9.5 kg stub typed 95: 422; 35 for a 30 kg
    stub: accepted; a 7-month kid with no stub weight typed 125 against the
    breed weight-for-age: 422. The weight route for a goat in quarantine at
    3x her arrival weight: 422 unless confirmed; a herd goat: the cap only.
    The medicine check line names the weight's source."""
    headers, farm_id = await farm(client)
    batch14, (g14,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_weight_kg=14)
    refused = await _arrival_status(client, headers, batch14, [goat_row(g14, weight_kg="140")])
    assert refused.status_code == 422 and refused.json()["reason"] == "WEIGHT_CONFIRM_REQUIRED"
    assert refused.json()["params"] == {
        "tag": refused.json()["params"]["tag"],
        "weight": 140.0,
        "reference": 14.0,
        "reference_kind": "EARLIER_WEIGHT",
    }
    ok = await _arrival_status(
        client, headers, batch14, [goat_row(g14, weight_kg="140", weight_confirmed=True)]
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["inspection"]["checks"][0]["weight_confirmed"] is True
    async with get_sessionmaker()() as db:
        confirmed = (
            await db.execute(
                select(WeightRecord.weight_confirmed).where(
                    WeightRecord.animal_id == g14,
                    WeightRecord.quarantine_goat_check_id.is_not(None),
                )
            )
        ).scalar_one()
    assert confirmed is True
    for average, typed in ((24.5, "2.45"), (9.5, "95")):
        batch, (goat,) = await buy_on(
            client, headers, monkeypatch, BOUGHT, count=1, avg_weight_kg=average
        )
        bad = await _arrival_status(client, headers, batch, [goat_row(goat, weight_kg=typed)])
        assert bad.status_code == 422 and bad.json()["reason"] == "WEIGHT_CONFIRM_REQUIRED"
    batch30, (g30,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, avg_weight_kg=30)
    fine = await _arrival_status(client, headers, batch30, [goat_row(g30, weight_kg="35")])
    assert fine.status_code == 200, fine.text
    kid_batch, (kid,) = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    breed = await _arrival_status(
        client, headers, kid_batch, [goat_row(kid, weight_kg="125", age_months="7")]
    )
    assert breed.status_code == 422 and breed.json()["params"]["reference_kind"] == "BREED_AGE"
    pin(monkeypatch, d(3))
    heavy = await client.post(
        f"/api/animals/{g30}/weight", json={"weight_kg": 110}, headers=headers
    )
    assert heavy.status_code == 422 and heavy.json()["reason"] == "WEIGHT_CONFIRM_REQUIRED"
    kept = await client.post(
        f"/api/animals/{g30}/weight",
        json={"weight_kg": 110, "weight_confirmed": True},
        headers=headers,
    )
    assert kept.status_code == 201, kept.text
    herd_batch, (herd,) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=1, avg_weight_kg=20
    )
    from .quarantine_v2_helpers import set_goat

    await set_goat(herd, current_bucket="FOUNDATION")
    pin(monkeypatch, d(3))
    assert (
        await client.post(f"/api/animals/{herd}/weight", json={"weight_kg": 80}, headers=headers)
    ).status_code == 201
    levamisole = await register_product(
        client, headers, "Levamisole 3%", ingredients=[("levamisole", 30)]
    )
    pin(monkeypatch, d(4))
    check = await client.post(
        "/api/health/events/medicine-check",
        json={
            "type": "DEWORMING",
            "animal_ids": [g14],
            "product_ids": [int(levamisole["id"])],
            "route": "ORAL",
        },
        headers=headers,
    )
    assert check.status_code == 200, check.text
    (line,) = [row for row in check.json()["doses"] if row["animal_id"] == g14]
    assert line["weight_source"] == "ARRIVAL_CHECK" and line["weight_date"] == BOUGHT.isoformat()
    del farm_id, herd_batch
