"""quarantine-v2 round A: the one list rule of the protocol steps, the batch
review and the writer (services/quarantine_steps.batch_duty_list; api/health).

QV-D01-D10, QV-L01-L08, QV-R07, QV-PP06 (round A's parts). The day-4 drench
keeps a goat with an earlier drench listed and marked (Q18); a farm record
that gave the four drug groups since arrival leaves her out with
FULL_COMBINATION; a goat under 2 months is left off the drench; a seller's
dose (given_before_purchase, now accepted on the purchase day) never counts
toward a protocol step, and an uncarded seller vaccine counts for nothing.
Each vaccine step lists the goats of valid age on the record's dose day,
its boosters the goats due them. The review and the writer read one rule.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HealthEvent, Transaction
from app.services.health_rounds import vaccine_dose_lines
from app.utils import add_months

from .herd_round_deferrals_helpers import service
from .quarantine_v2_b_helpers import count, samples
from .quarantine_v2_helpers import (
    EVENTS,
    buy,
    day_of,
    dose,
    drench_products,
    farm,
    goat_steps,
    listed_on,
    mark,
    own_age,
    pin,
    progress,
    record,
    review,
    set_goat,
    step,
    tasks_by_key,
)
from .type_helpers import Headers

BOUGHT = date(2026, 10, 1)


def _left(body: dict[str, Any]) -> dict[int, str]:
    return {int(item["animal_id"]): str(item["reason"]) for item in body["not_listed"]}


def _marked(body: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(item["animal_id"]): item for item in body["already_dosed"] if not item["left_out"]}


async def _no_fluke_eggs(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, goats: list[int]
) -> None:
    """The day-1 pooled dung sample found no liver fluke, so the batch owes no
    fluke drench (repair 6 of round B: one left undone past its day 18 holds
    its goats' vaccines, R11)."""
    clean = count(0, sedimentation_done=True, fasciola_epg=0, amphistome_epg=0)
    pool: dict[str, object] = {
        "animal_id": None,
        "kind": "FEC_POOLED",
        "pool_animal_ids": goats,
        "results": [clean],
    }
    dung = await step(batch_id, "quarantine_dung_sample")
    await samples(client, headers, dung.id, [pool], on=BOUGHT)


async def _one_goat(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, on: date, **extra: object
) -> httpx.Response:
    return await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "date": on.isoformat(),
            **extra,
        },
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Drenches (Q18, R7, R8, R10)
# ---------------------------------------------------------------------------
async def test_qv_d01_an_earlier_drench_keeps_her_listed_and_marked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D01: G had albendazole alone on day 2; the day-4 drench lists her,
    marked with that dose, and the record with every goat closes the duty."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    pin(monkeypatch, day_of(BOUGHT, 2))
    single = await _one_goat(
        client,
        headers,
        goats[0],
        day_of(BOUGHT, 2),
        type="DEWORMING",
        product_name="Albendazole",
    )
    assert single.status_code == 201, single.text
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == goats
    marked = _marked(body)
    assert set(marked) == {goats[0]}
    assert marked[goats[0]]["date"] == day_of(BOUGHT, 2).isoformat()
    assert marked[goats[0]]["product_name"] == "Albendazole"
    recorded = await record(client, headers, batch_id, drench, goats, on=day4)
    assert recorded.status_code == 201, recorded.text
    assert (await step(batch_id, "quarantine_deworm", status=None)).status == "DONE"


async def test_qv_d02_a_seller_dose_on_the_purchase_day_is_flagged_and_never_exempts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D02 (R9 (1), Q18 (2)): 'Given before this animal was bought' is
    accepted on the purchase date and stored; the next day it is refused;
    no purchase-day dose (the seller's or the farm's) takes a goat off day 4."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    seller = await _one_goat(
        client,
        headers,
        goats[0],
        BOUGHT,
        type="DEWORMING",
        product_name="Fenbendazole",
        given_before_purchase=True,
    )
    assert seller.status_code == 201, seller.text
    assert seller.json()[0]["given_before_purchase"] is True
    pin(monkeypatch, day_of(BOUGHT, 2))
    late = await _one_goat(
        client,
        headers,
        goats[1],
        day_of(BOUGHT, 2),
        type="DEWORMING",
        product_name="Fenbendazole",
        given_before_purchase=True,
    )
    assert late.status_code == 422, late.text
    pin(monkeypatch, BOUGHT)
    own = await _one_goat(
        client,
        headers,
        goats[2],
        BOUGHT,
        type="DEWORMING",
        product_name="Fenbendazole + Levamisole + Ivermectin + Closantel",
        alternatives_given=["fenbendazole", "levamisole", "ivermectin", "closantel"],
    )
    assert own.status_code in (201, 422), own.text
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == goats
    assert _left(body) == {}


async def test_qv_d05_drench_later_only_on_a_linked_quarantine_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D05 (R10): drench_later_ids on an unlinked record or a batch vaccine
    step is refused 422."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    unlinked = await _one_goat(
        client,
        headers,
        goats[0],
        day4,
        type="DEWORMING",
        product_name="Fenbendazole",
        drench_later_ids=[goats[0]],
    )
    assert unlinked.status_code == 422, unlinked.text
    et = await step(batch_id, "quarantine_et_dose1")
    on_vaccine = await record(
        client, headers, batch_id, et, goats[1:], on=day4, drench_later_ids=[goats[0]]
    )
    assert on_vaccine.status_code == 422, on_vaccine.text


async def test_qv_d07_a_kid_under_2_months_drenches_on_the_first_handling_day_after(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D07 (R7): a 6-week bought kid is left off the day-4 drench
    (BELOW_DRENCH_AGE); turning 2 months on day 22 she is on a drench
    catch-up on day 25."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    kid = goats[0]
    # Two months old on day 22.
    born = day_of(BOUGHT, 22) - (date(2026, 12, 22) - date(2026, 10, 22))
    await own_age(kid, born, BOUGHT)
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == goats[1:]
    assert _left(body) == {kid: "BELOW_DRENCH_AGE"}
    recorded = await record(client, headers, batch_id, drench, goats[1:], on=day4)
    assert recorded.status_code == 201, recorded.text
    booked = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert [(task.due_date, listed_on(task)) for task in booked] == [(day_of(BOUGHT, 25), [kid])]


async def test_qv_d08_a_full_combination_since_arrival_leaves_her_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D08 (R8 (2), R8 (3)): an unlinked QUARANTINE pen record of the four
    groups on day 4 (closantel left out for one goat by a caution) leaves
    every goat off the day-4 step as FULL_COMBINATION; the step closes with
    no dose; a lone albendazole would stay listed and marked."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    products = await drench_products(client, headers)
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    pen = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": goats,
            "type": "DEWORMING",
            "date": day4.isoformat(),
            "product_ids": [
                products["fenbendazole"],
                products["levamisole"],
                products["ivermectin"],
                products["closantel"],
            ],
            "omitted_products": [{"animal_id": goats[0], "product_id": products["closantel"]}],
        },
        headers=headers,
    )
    assert pen.status_code == 201, pen.text
    drench = await step(batch_id, "quarantine_deworm")
    body = await review(client, headers, batch_id, drench, event_date=day4.isoformat())
    assert body["target_animal_ids"] == []
    assert _left(body) == dict.fromkeys(goats, "FULL_COMBINATION")
    closed = await record(client, headers, batch_id, drench, [], on=day4)
    assert closed.status_code == 201, closed.text
    assert closed.json() == []
    assert (await step(batch_id, "quarantine_deworm", status=None)).status == "DONE"


async def test_qv_d10_not_drinking_twice_running_gets_the_vet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D04 and QV-D10 (R10): G2 left out of the day-4 drench as not
    drinking is on a drench catch-up on day 5; left out again there, she gets
    the vet's look (and another catch-up)."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    thirsty = goats[1]
    drinking = [goat for goat in goats if goat != thirsty]
    recorded = await record(
        client, headers, batch_id, drench, drinking, on=day4, drench_later_ids=[thirsty]
    )
    assert recorded.status_code == 201, recorded.text
    [catch_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert catch_up.due_date == day_of(BOUGHT, 5) and listed_on(catch_up) == [thirsty]
    day5 = pin(monkeypatch, day_of(BOUGHT, 5))
    again = await record(
        client, headers, batch_id, catch_up, [], on=day5, drench_later_ids=[thirsty]
    )
    assert again.status_code == 201, again.text
    vet = await tasks_by_key(_farm_id, "quarantine_not_drinking_vet")
    assert [(task.animal_id, task.status) for task in vet] == [(thirsty, "PENDING")]
    [next_up] = await goat_steps(batch_id, "quarantine_drench_catch_up")
    assert next_up.due_date == day_of(BOUGHT, 6) and listed_on(next_up) == [thirsty]


# ---------------------------------------------------------------------------
# Day-11 lists, ages and boosters (R14, R21, R27, R28)
# ---------------------------------------------------------------------------
async def test_qv_l01_the_day_11_lists(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L01 (R14): PPR lists all but the doe at gestation day 91
    (PPR_LATE_PREGNANCY) and the possibly pregnant female with a carded adult
    PPR dose (PPR_POSSIBLE_PREGNANCY); goat pox lists the males only (the
    4-month female by the 3-month line); FMD lists every goat of valid age."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=5, sex="F")
    late_doe, carded, never, young, male = goats
    day11 = day_of(BOUGHT, 11)
    await service(farm_id, late_doe, day11 - timedelta(days=91))
    await dose(
        farm_id,
        carded,
        "PPR",
        BOUGHT - timedelta(days=200),
        given_before_purchase=True,
        seller_card_seen=True,
    )
    await own_age(never, BOUGHT - timedelta(days=240), BOUGHT)
    await own_age(young, BOUGHT - timedelta(days=122), BOUGHT)
    await set_goat(male, sex="M")
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    pin(monkeypatch, day11)
    ppr = await review(client, headers, batch_id, await step(batch_id, "quarantine_ppr_vaccine"))
    assert sorted(ppr["target_animal_ids"]) == sorted([never, young, male])
    deferred = {item["animal_id"]: item["reason"] for item in ppr["deferred"]}
    assert deferred == {late_doe: "PPR_LATE_PREGNANCY", carded: "PPR_POSSIBLE_PREGNANCY"}
    pox = await review(
        client, headers, batch_id, await step(batch_id, "quarantine_goat_pox_vaccine")
    )
    assert pox["target_animal_ids"] == [male]
    assert {item["reason"] for item in pox["deferred"]} == {"LIVE_VACCINE_POSSIBLE_PREGNANCY"}
    fmd = await review(client, headers, batch_id, await step(batch_id, "quarantine_fmd_vaccine"))
    assert sorted(fmd["target_animal_ids"]) == sorted(goats)


async def test_qv_l02_below_age_kids_are_owed_in_quarantine_or_not_at_all(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L02 (R27): a bought kid of 3 m 10 d on day 11 is BELOW_AGE for PPR
    and goat pox (catch-ups on day 25, the first handling day after 3 m 23
    d) and for FMD (on day 18); one of 1 m 20 d reaches the ages only after
    day 39: NOT_APPLICABLE, nothing booked."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    older, younger, adult = goats
    day11 = day_of(BOUGHT, 11)
    # 3 months 10 days and 1 month 20 days old on day 11.
    await own_age(older, add_months(day11, -3) - timedelta(days=10), BOUGHT)
    await own_age(younger, add_months(day11, -1) - timedelta(days=20), BOUGHT)
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    pin(monkeypatch, day11)
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        duty = await step(batch_id, key)
        body = await review(client, headers, batch_id, duty)
        assert body["target_animal_ids"] == [adult], key
        assert _left(body) == {older: "BELOW_AGE", younger: "NOT_APPLICABLE"}, key
        recorded = await record(client, headers, batch_id, duty, [adult], on=day11)
        assert recorded.status_code == 201, recorded.text
    for key, day in (
        ("quarantine_catch_up_ppr", 25),
        ("quarantine_catch_up_goat_pox", 25),
        ("quarantine_catch_up_fmd", 18),
    ):
        booked = await goat_steps(batch_id, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [
            (day_of(BOUGHT, day), [older])
        ], key


async def test_qv_l03_famacha_holds_the_live_vaccines_and_a_fever_all_three(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L03 (R14, OD-18 3.1): G1 marked FAMACHA 4-5 only is listed for FMD
    dose 1 and held from PPR and goat pox to day 25; G2 marked FEVER 40.3 is
    held from all three to day 18."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    anaemic, hot, _well = goats
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    await mark(client, headers, ppr, [anaemic], ["FAMACHA_4_5"])
    await mark(client, headers, ppr, [hot], ["FEVER"], temperature_c=40.3)
    fmd = await review(client, headers, batch_id, await step(batch_id, "quarantine_fmd_vaccine"))
    assert anaemic in fmd["target_animal_ids"] and hot not in fmd["target_animal_ids"]
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine"):
        body = await review(client, headers, batch_id, await step(batch_id, key))
        owed = {item["animal_id"]: item["give_from"] for item in body["deferred"]}
        assert owed == {
            anaemic: day_of(BOUGHT, 25).isoformat(),
            hot: day_of(BOUGHT, 18).isoformat(),
        }, key
    del day11


async def test_qv_l04_the_day_39_fmd_booster_list(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L04 (R21, R22): listed: dose 1 on day 11, dose 1 on day 18, only a
    herd-round dose 25 days earlier (marked), dose 1 on day 11 with a herd
    dose on day 20; not listed: no dose (BOOSTER_NOT_DUE), only a herd dose
    15 days earlier (BOOSTER_NOT_DUE, with a booster catch-up on day 53)."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=6, sex="M")
    await _no_fluke_eggs(client, headers, batch_id, goats)
    day11, day18, none, herd25, herd15, twice = goats
    await progress(
        client,
        headers,
        batch_id,
        BOUGHT,
        monkeypatch,
        through=25,
        skip=frozenset({"quarantine_fmd_vaccine"}),
    )
    await dose(farm_id, day11, "FMD", day_of(BOUGHT, 11), batch_id=batch_id)
    await dose(farm_id, day18, "FMD", day_of(BOUGHT, 18), batch_id=batch_id)
    await dose(farm_id, herd25, "FMD", day_of(BOUGHT, 14))
    await dose(farm_id, herd15, "FMD", day_of(BOUGHT, 24))
    await dose(farm_id, twice, "FMD", day_of(BOUGHT, 11), batch_id=batch_id)
    await dose(farm_id, twice, "FMD", day_of(BOUGHT, 20))
    day39 = pin(monkeypatch, day_of(BOUGHT, 39))
    booster = await step(batch_id, "quarantine_fmd_booster")
    body = await review(client, headers, batch_id, booster, event_date=day39.isoformat())
    assert sorted(body["target_animal_ids"]) == sorted([day11, day18, herd25, twice])
    assert _left(body) == {none: "BOOSTER_NOT_DUE", herd15: "BOOSTER_NOT_DUE"}
    assert set(_marked(body)) == {herd25, twice}
    recorded = await record(client, headers, batch_id, booster, body["target_animal_ids"], on=day39)
    assert recorded.status_code == 201, recorded.text
    booked = await goat_steps(batch_id, "quarantine_catch_up_fmd_booster")
    assert [(task.due_date, listed_on(task)) for task in booked] == [(day_of(BOUGHT, 53), [herd15])]


async def test_qv_l05_the_reviewed_set_saves_the_full_set_names_the_left_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L05 (I3): for an age gate and a booster scope the reviewed set
    saves; the full set is refused (stale: the writer reads the same list);
    a set with an extra goat is refused 409."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=3, sex="M")
    await _no_fluke_eggs(client, headers, batch_id, goats)
    kid, adult, dosed = goats
    await own_age(kid, day_of(BOUGHT, 11) - timedelta(days=50), BOUGHT)
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day11 = pin(monkeypatch, day_of(BOUGHT, 11))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    refused = await record(client, headers, batch_id, ppr, goats, on=day11)
    assert refused.status_code == 409, refused.text
    body = await review(client, headers, batch_id, ppr)
    assert body["target_animal_ids"] == [adult, dosed]
    saved = await record(client, headers, batch_id, ppr, body["target_animal_ids"], on=day11)
    assert saved.status_code == 201, saved.text
    await dose(farm_id, dosed, "FMD", day_of(BOUGHT, 11), batch_id=batch_id)
    await dose(farm_id, adult, "FMD", day_of(BOUGHT, 11), batch_id=batch_id)
    await progress(
        client,
        headers,
        batch_id,
        BOUGHT,
        monkeypatch,
        through=25,
        skip=frozenset({"quarantine_fmd_vaccine", "quarantine_goat_pox_vaccine"}),
    )
    day39 = pin(monkeypatch, day_of(BOUGHT, 39))
    booster = await step(batch_id, "quarantine_fmd_booster")
    review_39 = await review(client, headers, batch_id, booster, event_date=day39.isoformat())
    assert review_39["target_animal_ids"] == [adult, dosed]
    stale = await record(client, headers, batch_id, booster, goats, on=day39)
    assert stale.status_code == 409, stale.text
    ok = await record(client, headers, batch_id, booster, [adult, dosed], on=day39)
    assert ok.status_code == 201, ok.text


async def test_qv_l06_the_day_25_et_booster_lists_goats_due_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L06 (R12, R24): the day-25 booster lists the goat dosed on day 4;
    the goat dosed on day 18 is BOOSTER_NOT_DUE (a booster catch-up on day
    32); the goat with no dose is BOOSTER_NOT_DUE (an ET catch-up); a doe
    whose pre-kidding doses completed her course is COURSE_COMPLETE."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=4, sex="M")
    on4, on18, none, planner = goats
    await dose(farm_id, planner, "ET + TT pre-kidding", BOUGHT + timedelta(days=1))
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    et = await step(batch_id, "quarantine_et_dose1")
    await mark(client, headers, et, [on18, none], ["FEVER"], temperature_c=40.5)
    first_dose = await record(
        client,
        headers,
        batch_id,
        et,
        [on4, planner],
        on=day4,
        disease_target="ET + TT",
        et_repeat_acknowledged=True,
    )
    assert first_dose.status_code == 201, first_dose.text
    await dose(farm_id, on18, "Enterotoxaemia (ET)", day_of(BOUGHT, 18), batch_id=batch_id)
    await dose(farm_id, planner, "ET + TT pre-kidding", day_of(BOUGHT, 17))
    day25 = pin(monkeypatch, day_of(BOUGHT, 25))
    booster = await step(batch_id, "quarantine_et_booster")
    body = await review(client, headers, batch_id, booster, event_date=day25.isoformat())
    assert body["target_animal_ids"] == [on4]
    assert _left(body) == {
        on18: "BOOSTER_NOT_DUE",
        none: "BOOSTER_NOT_DUE",
        planner: "COURSE_COMPLETE",
    }
    recorded = await record(
        client, headers, batch_id, booster, [on4], on=day25, disease_target="ET + TT"
    )
    assert recorded.status_code == 201, recorded.text
    # The day-18 goat's booster on day 32; the goat with no dose gets her
    # dose 1 on the next handling day (today) and its booster 14 days later.
    boosters = await goat_steps(batch_id, "quarantine_catch_up_et_booster")
    assert [(task.due_date, listed_on(task)) for task in boosters] == [
        (day_of(BOUGHT, 32), [on18]),
        (day_of(BOUGHT, 39), [none]),
    ]
    first = await goat_steps(batch_id, "quarantine_catch_up_et")
    assert [(task.due_date, listed_on(task)) for task in first] == [(day25, [none])]


async def test_qv_l07_a_bought_kid_gets_et_from_7_days_old(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L07 (R12 (3), R27): a 5-week bought kid is on the day-4 ET + TT dose
    1; a 4-day-old kid is BELOW_AGE and gets an ET catch-up on day 11."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    five_weeks, newborn = goats
    day4 = day_of(BOUGHT, 4)
    await own_age(five_weeks, day4 - timedelta(days=35), BOUGHT)
    await own_age(newborn, day4 - timedelta(days=4), BOUGHT)
    pin(monkeypatch, day4)
    et = await step(batch_id, "quarantine_et_dose1")
    body = await review(client, headers, batch_id, et, event_date=day4.isoformat())
    assert body["target_animal_ids"] == [five_weeks]
    assert _left(body) == {newborn: "BELOW_AGE"}
    recorded = await record(
        client, headers, batch_id, et, [five_weeks], on=day4, disease_target="ET + TT"
    )
    assert recorded.status_code == 201, recorded.text
    catch_up = await goat_steps(batch_id, "quarantine_catch_up_et")
    assert [(task.due_date, listed_on(task)) for task in catch_up] == [
        (day_of(BOUGHT, 11), [newborn])
    ]


async def test_qv_l08_the_age_is_judged_on_the_dose_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-L08 (R27): the day-11 PPR step recorded on day 14 lists a kid who
    reaches the valid age on day 13; the review and the writer agree."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    kid, _adult = goats
    # 3 months 23 days old on day 13 (4 months less 7 days).
    born = date(2026, 6, 20)
    await own_age(kid, born, BOUGHT)
    await progress(client, headers, batch_id, BOUGHT, monkeypatch, through=4)
    day14 = pin(monkeypatch, day_of(BOUGHT, 14))
    ppr = await step(batch_id, "quarantine_ppr_vaccine")
    late = await review(client, headers, batch_id, ppr, event_date=day14.isoformat())
    assert kid in late["target_animal_ids"]
    on11 = await review(client, headers, batch_id, ppr, event_date=day_of(BOUGHT, 11).isoformat())
    assert kid not in on11["target_animal_ids"]
    recorded = await record(client, headers, batch_id, ppr, late["target_animal_ids"], on=day14)
    assert recorded.status_code == 201, recorded.text


# ---------------------------------------------------------------------------
# The spacing on other lists (R11, Q18 (3))
# ---------------------------------------------------------------------------
async def test_qv_r07_vaccines_keep_a_week_from_a_quarantine_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-R07 (R11): an unlinked one-goat PPR for a quarantine goat 3 days
    after her drench is refused VACCINE_DEFERRED (QUARANTINE_DRENCH_SPACING);
    a pen-scope vaccine record on QUARANTINE is refused 422."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    recorded = await record(client, headers, batch_id, drench, goats, on=day4)
    assert recorded.status_code == 201, recorded.text
    day7 = pin(monkeypatch, day_of(BOUGHT, 7))
    single = await _one_goat(
        client,
        headers,
        goats[0],
        day7,
        type="VACCINE",
        disease_target="PPR",
        schedule_template_name="PPR",
    )
    assert single.status_code == 409, single.text
    assert single.json()["reason"] == "VACCINE_DEFERRED"
    assert single.json()["params"]["reasons"] == ["QUARANTINE_DRENCH_SPACING"]
    pen = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": goats,
            "type": "VACCINE",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "date": day7.isoformat(),
        },
        headers=headers,
    )
    assert pen.status_code == 422, pen.text


# ---------------------------------------------------------------------------
# Seller doses (R9, pa-41 (6))
# ---------------------------------------------------------------------------
async def test_qv_pp06_an_uncarded_seller_vaccine_is_history_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-PP06 and QV-D06 (R9 (2)(3)): a seller's ET dose with no card, with a
    certificate number, with 'card seen', and a seller's drench with no card
    are all saved. The uncarded vaccine gives no programme; the carded ones
    do; none of them takes a goat off a protocol step."""
    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=4, sex="M")
    uncarded, certified, seen, drenched = goats
    before = BOUGHT - timedelta(days=10)
    for goat, extra in (
        (uncarded, {}),
        (certified, {"certificate_number": "AHD-2026-118"}),
        (seen, {"seller_card_seen": True}),
    ):
        saved = await _one_goat(
            client,
            headers,
            goat,
            before,
            type="VACCINE",
            disease_target="ET",
            schedule_template_name="Enterotoxaemia (ET)",
            given_before_purchase=True,
            **extra,
        )
        assert saved.status_code == 201, saved.text
    drench = await _one_goat(
        client,
        headers,
        drenched,
        before,
        type="DEWORMING",
        product_name="Closantel",
        given_before_purchase=True,
    )
    assert drench.status_code == 201, drench.text
    async with get_sessionmaker()() as db:
        lines = await vaccine_dose_lines(db, farm_id, goats)
    by_goat = {line.animal_id: line for line in lines}
    assert by_goat[uncarded].programmes == frozenset()
    assert "Enterotoxaemia (ET)" in by_goat[certified].programmes
    assert "Enterotoxaemia (ET)" in by_goat[seen].programmes
    assert all(line.seller for line in lines)
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    et = await review(client, headers, batch_id, await step(batch_id, "quarantine_et_dose1"))
    assert et["target_animal_ids"] == goats
    del day4


async def test_qv_d03_a_sellers_closantel_spaces_the_day_4_closantel(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D03 (R7, R9 (2)): a seller's closantel 10 days before the purchase
    cautions the day-4 closantel for her (SALICYLANILIDE_REPEAT); the record
    saves with closantel left out for her."""
    pin(monkeypatch, BOUGHT)
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy(client, headers, BOUGHT, count=2, sex="M")
    products = await drench_products(client, headers)
    seller = await _one_goat(
        client,
        headers,
        goats[0],
        BOUGHT - timedelta(days=10),
        type="DEWORMING",
        product_name="Closantel",
        given_before_purchase=True,
    )
    assert seller.status_code == 201, seller.text
    day4 = pin(monkeypatch, day_of(BOUGHT, 4))
    drench = await step(batch_id, "quarantine_deworm")
    four = [
        products["fenbendazole"],
        products["levamisole"],
        products["ivermectin"],
        products["closantel"],
    ]
    cautioned = await record(client, headers, batch_id, drench, goats, on=day4, product_ids=four)
    assert cautioned.status_code == 409, cautioned.text
    assert "SALICYLANILIDE_REPEAT" in cautioned.text
    saved = await record(
        client,
        headers,
        batch_id,
        drench,
        goats,
        on=day4,
        product_ids=four,
        omitted_products=[{"animal_id": goats[0], "product_id": products["closantel"]}],
    )
    assert saved.status_code == 201, saved.text


async def test_qv_d09_a_purchase_date_never_moves_before_a_sellers_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QV-D09 (R9 (4)(5)): a seller's ivermectin flagged on an imported
    goat's purchase date gets the server's withdrawal; a finance correction
    moving her purchase date to the day before it is refused."""
    bought = date(2026, 11, 20)
    pin(monkeypatch, bought + timedelta(days=5))
    headers, farm_id = await farm(client)
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": "IMP-1",
            "sex": "M",
            "source": "PURCHASED",
            "current_bucket": "MALE_KIDS",
            "estimated_dob": "2025-11-01",
            "purchase_date": bought.isoformat(),
            "purchase_price": 9000,
            "historical_import_reason": "Bought before the app",
        },
        headers={**headers, "Idempotency-Key": "qv-d09-import-1"},
    )
    assert created.status_code == 201, created.text
    goat_id = int(created.json()["id"])
    seller = await _one_goat(
        client,
        headers,
        goat_id,
        bought,
        type="DEWORMING",
        product_name="Ivermectin",
        route="ORAL",
        given_before_purchase=True,
    )
    assert seller.status_code == 201, seller.text
    row = seller.json()[0]
    assert row["given_before_purchase"] is True
    assert row["withdrawal_until"] is not None and row["withdrawal_until"] > bought.isoformat()
    async with get_sessionmaker()() as db:
        txn = (
            await db.execute(
                select(Transaction).where(
                    Transaction.farm_id == farm_id, Transaction.source_type == "ANIMAL_PURCHASE"
                )
            )
        ).scalar_one()
    moved = await client.post(
        f"/api/finance/transactions/{txn.id}/correct",
        json={
            "date": (bought - timedelta(days=1)).isoformat(),
            "type": "EXPENSE",
            "category": "ANIMAL_PURCHASE",
            "amount": 9000,
            "related_animal_id": goat_id,
            "reason": "Bought a day earlier",
        },
        headers={**headers, "Idempotency-Key": "qv-d09-correct-1"},
    )
    assert moved.status_code == 422, moved.text
    async with get_sessionmaker()() as db:
        stored = (
            await db.execute(select(HealthEvent).where(HealthEvent.animal_id == goat_id))
        ).scalar_one()
        assert stored.given_before_purchase is True


async def test_the_seller_flags_are_written_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R9: given_before_purchase and seller_card_seen are set at insert; an
    update that changes either is refused by the database."""
    from sqlalchemy import update
    from sqlalchemy.exc import DBAPIError

    pin(monkeypatch, BOUGHT)
    headers, farm_id = await farm(client)
    _batch_id, goats = await buy(client, headers, BOUGHT, count=1, sex="M")
    event_id = await dose(farm_id, goats[0], "PPR", BOUGHT, given_before_purchase=True)
    async with get_sessionmaker()() as db:
        with pytest.raises(DBAPIError):
            await db.execute(
                update(HealthEvent)
                .where(HealthEvent.id == event_id)
                .values(given_before_purchase=False)
            )
            await db.commit()
