"""quarantine-v2 round B, repair 3: the five blocking items of verification
round 3, each through the API on pinned business days.

* The movement-restriction fence (I15): only a slaughter-only goat's
  referenced cull to a licensed slaughterhouse passes a movement restriction.
  A goat whose brucellosis case is open (repair 2's INVESTIGATION_OPEN exit
  rule) is no such goat: with a recorded scheduled-disease suspicion she is
  refused 409 MOVEMENT_RESTRICTED (never carried alive off the farm), and is
  still put down on the vet's order.
* R40 (2) and (4): a confirmed brucellosis positive still in the ward holds
  her arrival group's cohort like an open case does (BRUCELLOSIS_PENDING on a
  meat-only pen-mate's live sale); once she has left, the cohort retest 30
  days later holds it until it is negative.
* R45 (4), D3: kids born in the ward to a Johne's positive dam are meat only
  (MEAT_ONLY_LITTER) from the kidding itself, whether they are born before
  or after her result. Repair 4 (the tester's round-4 ruling, OD-19 part 5):
  so are the kids a pen-mate bears there before the positive goat leaves.
* R4, R16 (2), IR20: a day-1 pooled result is the batch's fluke baseline only
  when its sedimentation counted the Fasciola eggs (0 included); a pool with
  no sedimentation, or with no Fasciola count, stands for no 'no fluke': the
  drenched batch gets the presumptive fluke drench.
* R61, pa-02 (6): an arrival scored FAMACHA 4 or 5 (the card's anaemic,
  pale-to-white scores) gets the blood smear for tick fever, the pale-eyelids
  box ticked or not; FAMACHA 3 alone does not.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal

from .quarantine_v2_b_helpers import (
    arrival,
    bars_of,
    buy_on,
    count,
    goat_row,
    investigations_of,
    lab,
    result_id_of,
    results,
    sample_of,
    samples,
)
from .quarantine_v2_helpers import (
    buy,
    day_of,
    drench_all,
    farm,
    goat_steps,
    pin,
    set_goat,
    step,
    steps,
    sweep,
)
from .test_quarantine_v2_b_independent import _pin_everywhere
from .test_quarantine_v2_b_repair2 import (
    _METER,
    _TO_SLAUGHTER,
    _meat_only_doe,
    _refused,
    _sale_day,
    _status,
)
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)
DAY4 = day_of(BOUGHT, 4)
DAY18 = day_of(BOUGHT, 18)

_PPR_SUSPECTED = {
    "movement_restricted": True,
    "restriction_reason": "PPR suspected in the shed",
    "suspected_scheduled_disease": True,
    "suspected_disease": "PPR",
}


async def _live_bars(animal_id: int) -> list[str]:
    return [bar.reason for bar in await bars_of(animal_id) if bar.voided_at is None]


async def _live_cases(animal_id: int) -> list[tuple[str, str]]:
    return [
        (row.kind, row.status)
        for row in await investigations_of(animal_id)
        if row.voided_at is None
    ]


# ---------------------------------------------------------------------------
# I15: only a slaughter-only bar admits the referenced cull past the fence
# ---------------------------------------------------------------------------
async def test_an_open_case_never_carries_a_restricted_goat_alive_to_a_slaughterhouse(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's probe: a bought sire with a swollen testicle at arrival
    (an open brucellosis suspect case) is then placed under a suspected-PPR
    movement restriction. A referenced cull to a licensed slaughterhouse is
    refused 409 MOVEMENT_RESTRICTED (the fence's own refusal: record an
    authorised clearance first), as it was before repair 2; he is still put
    down on the vet's order (a death is no movement off the farm)."""
    headers, _farm_id = await farm(client)
    batch_id, males = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        avg_age_months=24,
        purpose="BREEDING_SIRE",
    )
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(males[0], findings=["ORCHITIS"]), goat_row(males[1])],
        on=BOUGHT,
    )
    assert await _live_cases(males[0]) == [("ORCHITIS", "OPEN")]
    await set_goat(males[0], **_PPR_SUSPECTED)
    pin(monkeypatch, day_of(BOUGHT, 3))
    culled = await _status(
        client, headers, males[0], **{**_TO_SLAUGHTER, "removal_reference": "Slaughterhouse 9"}
    )
    assert culled.status_code == 409, culled.text
    assert culled.json()["reason"] == "MOVEMENT_RESTRICTED", culled.text
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, males[0])
        assert animal is not None and animal.status == "ACTIVE"
    # His live sale stays refused by the exit rule itself, restriction or not.
    sold = await _status(client, headers, males[0], new_status="SOLD", sale_price=9000)
    assert sold.status_code == 409, sold.text
    assert sold.json()["reason"] in {"SLAUGHTER_ONLY", "MOVEMENT_RESTRICTED"}, sold.text
    put_down = await _status(
        client,
        headers,
        males[0],
        new_status="DEAD",
        mortality_cause_code="PUT_DOWN",
        removal_reference="Vet order 7",
    )
    assert put_down.status_code == 200, put_down.text


async def test_a_slaughter_only_goat_under_a_restriction_keeps_her_referenced_cull(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The regression guard of the fix above (I15 unchanged): a Johne's
    positive buck bought as a sire (slaughter only) under a movement
    restriction still leaves
    by the referenced cull to a licensed slaughterhouse; without the
    destination and reference he is refused as before."""
    headers, _farm_id = await farm(client)
    batch_id, (buck,) = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=1,
        sex="M",
        avg_age_months=24,
        purpose="BREEDING_SIRE",
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [buck]},
            {"animal_id": buck, "kind": "JOHNES_FAECES"},
        ],
        on=BOUGHT,
    )
    pin(monkeypatch, day_of(BOUGHT, 10))
    await results(
        client,
        headers,
        sample_of(taken, buck, "JOHNES_FAECES")["id"],
        [lab("JOHNES_PCR", "POSITIVE")],
    )
    assert await _live_bars(buck) == ["JOHNES_POSITIVE"]
    await set_goat(buck, **_PPR_SUSPECTED)
    plain = await _status(client, headers, buck, new_status="CULLED")
    assert plain.status_code == 409, plain.text
    culled = await _status(client, headers, buck, **_TO_SLAUGHTER)
    assert culled.status_code == 200, culled.text
    assert culled.json()["status"] == "CULLED"


# ---------------------------------------------------------------------------
# R40 (2), (4): a confirmed positive in the ward holds the cohort
# ---------------------------------------------------------------------------
async def test_a_confirmed_positive_holds_her_cohort_in_the_ward_and_until_the_retest(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doe 0 is meat only (eggs after the re-drench), in the brucellosis
    cohort; doe 1 reacts on her day-30 RBPT and her iELISA is POSITIVE (case
    closed POSITIVE, the slaughter-only bar), still in the shed. Doe 0's live
    meat sale waits (BRUCELLOSIS_PENDING) while doe 1 is in the ward; after
    doe 1 is put down, the cohort retest 30 days later is booked for doe 0
    and holds the sale; a negative retest lets her go."""
    headers, _farm_id = await farm(client)
    batch_id, does, _visit = await _meat_only_doe(
        client, headers, monkeypatch, rbpt={0: "NEGATIVE", 1: "POSITIVE"}
    )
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
    assert [status for _kind, status in await _live_cases(does[1])] == ["POSITIVE"]
    assert await _live_bars(does[1]) == ["BRUCELLOSIS_POSITIVE"]
    sale_day = pin(monkeypatch, await _sale_day(does))
    held = await _status(client, headers, does[0], new_status="SOLD", **_METER)
    _refused(held, "BRUCELLOSIS_PENDING")
    gone = await _status(
        client,
        headers,
        does[1],
        new_status="DEAD",
        mortality_cause_code="PUT_DOWN",
        removal_reference="DVO order 3",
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


# ---------------------------------------------------------------------------
# R45 (4), D3: a Johne's positive dam's ward-born kids, from the kidding
# ---------------------------------------------------------------------------
async def _bought_pregnant(
    client: httpx.AsyncClient, headers: Headers, doe: int, *, days_in_kid: int
) -> int:
    pregnancy = await client.post(
        "/api/breeding/unrecorded-service",
        json={
            "doe_id": doe,
            "estimated_service_date": (BOUGHT - timedelta(days=days_in_kid)).isoformat(),
            "confirmed_on": BOUGHT.isoformat(),
        },
        headers=headers,
    )
    assert pregnancy.status_code == 201, pregnancy.text
    return int(pregnancy.json()["id"])


async def _kids_of(dam: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return [
            int(kid)
            for kid in (
                await db.execute(select(Animal.id).where(Animal.dam_id == dam).order_by(Animal.id))
            ).scalars()
        ]


async def test_a_johnes_positive_dams_ward_born_kids_are_meat_only_from_the_kidding(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two does bought in kid give their own day-1 dung for the Johne's PCR:
    doe 0 comes back POSITIVE and doe 1 NEGATIVE on day 10. Both kid in the
    ward on day 21. The kidding itself (no sweep needed) bars doe 0's kids
    MEAT_ONLY_LITTER (sourced from her positive, naming her).

    Repair 4 re-baseline: this test first asserted no bar for doe 1's kids,
    the narrow reading. OD-19 part 5 and R45 (4) name every kid 'born in the
    ward before the positive goat left' (the kids of a positive doe are a rule
    of their own), and doe 0 still stands in the ward on day 21: so doe 1's
    kids carry the bar too, naming doe 0 and her positive."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, does = await buy(client, headers, BOUGHT, count=2, avg_age_months=24)
    pregnancies = [await _bought_pregnant(client, headers, doe, days_in_kid=130) for doe in does]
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
    _pin_everywhere(monkeypatch, day_of(BOUGHT, 10))
    positive = await results(
        client,
        headers,
        sample_of(taken, does[0], "JOHNES_FAECES")["id"],
        [lab("JOHNES_PCR", "POSITIVE")],
    )
    await results(
        client,
        headers,
        sample_of(taken, does[1], "JOHNES_FAECES")["id"],
        [lab("JOHNES_PCR", "NEGATIVE")],
    )
    kidded_on = _pin_everywhere(monkeypatch, day_of(BOUGHT, 21))
    for pregnancy in pregnancies:
        kidding = await client.post(
            "/api/kidding",
            json={
                "breeding_record_id": pregnancy,
                "date": kidded_on.isoformat(),
                "ease": "NORMAL",
                "kids": [{"sex": "M"}, {"sex": "F"}],
            },
            headers=headers,
        )
        assert kidding.status_code == 201, kidding.text
    positive_kids = await _kids_of(does[0])
    clean_kids = await _kids_of(does[1])
    assert len(positive_kids) == 2 and len(clean_kids) == 2
    for kid in [*positive_kids, *clean_kids]:
        (bar,) = [item for item in await bars_of(kid) if item.voided_at is None]
        assert bar.reason == "MEAT_ONLY_LITTER"
        assert bar.source_animal_id == does[0]
        assert bar.source_result_id == result_id_of(positive)
    # The clean doe herself carries none.
    assert await _live_bars(does[1]) == []


# ---------------------------------------------------------------------------
# R4, R16 (2), IR20: the fluke baseline is a pooled sedimentation count
# ---------------------------------------------------------------------------
async def _pool_result(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    batch_id: int,
    goats: list[int],
    result: dict[str, object],
) -> None:
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [{"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats}],
        on=BOUGHT,
    )
    pin(monkeypatch, day_of(BOUGHT, 3))
    await results(client, headers, sample_of(taken, None, "FEC_POOLED")["id"], [result])


async def _fluke_steps(batch_id: int) -> list[str]:
    return [
        task.status for task in await steps(batch_id) if task.title_key == "quarantine_fluke_drench"
    ]


async def test_a_pool_without_its_fasciola_count_gives_the_presumptive_fluke_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three batches bought the same day, each with its day-1 pool resulted
    on day 3: A by McMaster only (no sedimentation), B with sedimentation but
    the Fasciola eggs not counted (amphistome eggs only), C with sedimentation
    and Fasciola 0. Before the day-4 drench nothing is booked. Once each batch
    is drenched, A and B get the presumptive fluke drench (owner-skippable,
    from the purchase + 1, with the clause saying there is no fluke egg count
    from before the first drench); C, whose baseline found no fluke eggs,
    gets none."""
    headers, farm_id = await farm(client)
    a_id, a_goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    b_id, b_goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    c_id, c_goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await _pool_result(client, headers, monkeypatch, a_id, a_goats, count(300))
    await _pool_result(
        client,
        headers,
        monkeypatch,
        b_id,
        b_goats,
        count(300, sedimentation_done=True, amphistome_epg=20),
    )
    await _pool_result(
        client,
        headers,
        monkeypatch,
        c_id,
        c_goats,
        count(300, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0),
    )
    for batch_id in (a_id, b_id, c_id):
        assert await _fluke_steps(batch_id) == []
    pin(monkeypatch, DAY4)
    for batch_id in (a_id, b_id, c_id):
        await drench_all(client, headers, batch_id, DAY4)
    await sweep(monkeypatch, farm_id, DAY18)
    for batch_id in (a_id, b_id):
        (fluke,) = [
            task for task in await steps(batch_id) if task.title_key == "quarantine_fluke_drench"
        ]
        assert fluke.status == "PENDING"
        assert fluke.due_date == DAY18
        assert fluke.title_args["baseline_missed"] is True
        assert fluke.title_args["trigger_on"] == day_of(BOUGHT, 2).isoformat()
        assert (
            "no fluke egg count from before the first drench, so it is given to be safe"
            in fluke.title
        )
    assert await _fluke_steps(c_id) == []


async def test_a_pool_with_fluke_eggs_on_its_sedimentation_still_books_the_fluke_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control: a sedimentation count with Fasciola eggs books the fluke
    drench from its own result (no missed-baseline clause)."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await _pool_result(
        client,
        headers,
        monkeypatch,
        batch_id,
        goats,
        count(0, sedimentation_done=True, fasciola_epg=40),
    )
    pin(monkeypatch, DAY4)
    await drench_all(client, headers, batch_id, DAY4)
    await sweep(monkeypatch, farm_id, DAY18)
    (fluke,) = [
        task for task in await steps(batch_id) if task.title_key == "quarantine_fluke_drench"
    ]
    assert fluke.status == "PENDING"
    assert "baseline_missed" not in fluke.title_args
    assert fluke.title_args["trigger_on"] == day_of(BOUGHT, 2).isoformat()


# ---------------------------------------------------------------------------
# R61, pa-02 (6): FAMACHA 4 or 5 at arrival is pale
# ---------------------------------------------------------------------------
async def test_famacha_4_or_5_at_arrival_books_the_smear_and_3_does_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boundary of the card's anaemic band: FAMACHA 4 (pale pink) gets
    the blood smear with no box ticked; FAMACHA 3 (pink) with no finding gets
    none; a FAMACHA 2 goat with the pale-eyelids box still gets it."""
    headers, _farm_id = await farm(client)
    batch_id, (four, three, ticked) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24
    )
    await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(four, famacha=4),
            goat_row(three, famacha=3),
            goat_row(ticked, famacha=2, findings=["PALE"]),
        ],
        on=BOUGHT,
    )
    (smear,) = await goat_steps(batch_id, "quarantine_blood_smear")
    assert sorted(smear.title_args["animal_ids"]) == sorted([four, ticked])
