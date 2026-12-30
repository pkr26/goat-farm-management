"""quarantine-v2 round B, repair 4: the bars, a Johne's test still open, the
cleared sire and the dashboard, each through the API on pinned business days.

* OD-19 parts 5 and 6, R34 (4), R45 (4): MEAT_ONLY_LITTER on every kid born in
  the ward while a confirmed Johne's positive was there (a pen-mate's too), and
  on a slaughter-only dam's own kids; a kid born once the positive had left
  carries none; voiding the result lifts the bar, or another positive keeps it.
* OD-19 parts 2 and 3: a goat with a Johne's result at the lab (her own, or the
  owner's pool that names her) or a retest due is not sold; a positive ELISA is
  never left unread against her PCR: a stored sample is tested, a negative pool
  is her negative PCR and both tests are taken again.
* R44 with the register's day-45 row: a sire whose reactor case closed NEGATIVE
  is a candidate again and is asked no further test; a new reaction refuses him.
* R40, R45, R72: the Bakrid count and the 'ready to move' list leave out a goat
  the app never sells live, and a kept sire with his test is still suggested.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, AnimalBreedingBar, WeightRecord

from .quarantine_v2_b_helpers import (
    bars_of,
    buy_on,
    complete,
    count,
    duties,
    investigations_of,
    lab,
    result_id_of,
    results,
    sample_of,
    samples,
    task_by_id,
    void_result,
)
from .quarantine_v2_helpers import (
    day_of,
    drench_all,
    farm,
    goat_steps,
    listed_on,
    pin,
    record_reviewed,
    set_goat,
    step,
    sweep,
)
from .test_quarantine_v2_b_repair4 import _bought_in_kid, _kids, _others_done, _pin_everywhere
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)
MEAT_SALE: dict[str, object] = {
    "new_status": "SOLD",
    "sale_price": 8000,
    "removal_reference": "Vet cert 4/2027",
}
TO_SLAUGHTER: dict[str, object] = {
    "new_status": "CULLED",
    "cull_destination": "LICENSED_SLAUGHTERHOUSE",
    "removal_reference": "DVO letter 12/2027",
}


def d(number: int) -> date:
    return day_of(BOUGHT, number)


async def _live(animal_id: int) -> list[AnimalBreedingBar]:
    return [bar for bar in await bars_of(animal_id) if bar.voided_at is None]


async def _reasons(animal_id: int) -> list[str]:
    return [bar.reason for bar in await _live(animal_id)]


async def _status(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, body: dict[str, object]
) -> httpx.Response:
    return await client.post(f"/api/animals/{animal_id}/status", json=body, headers=headers)


async def _own_dung(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, goats: list[int], **extra: object
) -> dict[int, int]:
    """The day-1 dung step: the pool, and each goat's own Johne's sample.
    (goat: its sample's id)."""
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            *({"animal_id": goat, "kind": "JOHNES_FAECES", **extra} for goat in goats),
        ],
        on=BOUGHT,
    )
    return {goat: int(sample_of(taken, goat, "JOHNES_FAECES")["id"]) for goat in goats}


async def _elisa_visit(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, elisa: dict[int, str]
) -> None:
    """The day-30 visit: each goat's RBPT NEGATIVE and her Johne's ELISA."""
    visit = await step(batch_id, "quarantine_vet_visit")
    await samples(
        client,
        headers,
        visit.id,
        [
            {
                "animal_id": goat,
                "kind": "SERUM",
                "tests": ["RBPT", "JOHNES_ELISA"],
                "results": [lab("RBPT", "NEGATIVE"), lab("JOHNES_ELISA", outcome)],
            }
            for goat, outcome in elisa.items()
        ],
        on=d(30),
        sexes_apart=True,
    )


# ---------------------------------------------------------------------------
# OD-19 parts 5 and 6, R34 (4), R45 (4): the kids
# ---------------------------------------------------------------------------
async def test_a_kid_born_once_the_positive_had_left_carries_no_bar(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three does share the ward. The first is PCR POSITIVE on day 10. Her
    pen-mate kids on day 12, while she is there: meat only, naming her. She
    leaves for the slaughterhouse on day 20. The third doe kids on day 21: her
    kid was never in the ward with a positive, and carries no bar."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (positive, early, later) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24
    )
    pregnancies = {
        doe: await _bought_in_kid(client, headers, doe, days=130, on=BOUGHT)
        for doe in (early, later)
    }
    own = await _own_dung(client, headers, batch_id, [positive, early, later])
    _pin_everywhere(monkeypatch, d(10))
    confirmed = await results(client, headers, own[positive], [lab("JOHNES_PCR", "POSITIVE")])
    beside = _pin_everywhere(monkeypatch, d(21))
    (first,) = await _kids(client, headers, early, pregnancies[early], beside)
    (bar,) = await _live(first)
    assert (bar.reason, bar.source_animal_id, bar.source_result_id) == (
        "MEAT_ONLY_LITTER",
        positive,
        result_id_of(confirmed),
    )
    assert bar.slaughter_only is False
    _pin_everywhere(monkeypatch, d(22))
    gone = await _status(client, headers, positive, TO_SLAUGHTER)
    assert gone.status_code == 200, gone.text
    apart = _pin_everywhere(monkeypatch, d(23))
    (second,) = await _kids(client, headers, later, pregnancies[later], apart)
    assert await _live(second) == []
    # The kid born beside her keeps its bar once she has left.
    assert await _reasons(first) == ["MEAT_ONLY_LITTER"]


async def test_the_bar_follows_the_results_that_stand(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two positives share the ward with the doe that kids on day 21. The kid's
    bar names the first; voiding that result moves it to the second; voiding
    the second too lifts it."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (one, two, doe) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=3, avg_age_months=24
    )
    pregnancy = await _bought_in_kid(client, headers, doe, days=130, on=BOUGHT)
    own = await _own_dung(client, headers, batch_id, [one, two, doe])
    _pin_everywhere(monkeypatch, d(10))
    found = {
        goat: result_id_of(
            await results(client, headers, own[goat], [lab("JOHNES_PCR", "POSITIVE")])
        )
        for goat in (one, two)
    }
    kidded = _pin_everywhere(monkeypatch, d(21))
    (kid,) = await _kids(client, headers, doe, pregnancy, kidded)
    assert [bar.source_result_id for bar in await _live(kid)] == [found[one]]
    await void_result(client, headers, found[one], "The other goat's pot")
    assert [(bar.source_animal_id, bar.source_result_id) for bar in await _live(kid)] == [
        (two, found[two])
    ]
    await void_result(client, headers, found[two], "Contaminated run")
    assert await _live(kid) == []


async def test_an_unconfirmed_reactor_bars_her_own_kids_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OD-19 part 6 is about her own kids ('her kids are raised for meat');
    part 5's ward line is about a confirmed positive. The reactor's kid is meat
    only, her pen-mate's kid is not."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (reactor, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancies = {
        doe: await _bought_in_kid(client, headers, doe, days=130, on=BOUGHT)
        for doe in (reactor, mate)
    }
    own = await _own_dung(client, headers, batch_id, [reactor, mate])
    _pin_everywhere(monkeypatch, d(10))
    for goat in (reactor, mate):
        await results(client, headers, own[goat], [lab("JOHNES_PCR", "NEGATIVE")])
    kidded = _pin_everywhere(monkeypatch, d(21))
    kids = {
        doe: (await _kids(client, headers, doe, pregnancies[doe], kidded))[0]
        for doe in (reactor, mate)
    }
    _pin_everywhere(monkeypatch, d(30))
    await _elisa_visit(client, headers, batch_id, {reactor: "POSITIVE", mate: "NEGATIVE"})
    (retest,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    assert (listed_on(retest), (retest.title_args or {}).get("with_elisa")) == ([reactor], True)
    await samples(
        client,
        headers,
        retest.id,
        [
            {
                "animal_id": reactor,
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            },
            {
                "animal_id": reactor,
                "kind": "SERUM",
                "tests": ["JOHNES_ELISA"],
                "results": [lab("JOHNES_ELISA", "POSITIVE")],
            },
        ],
        on=d(30),
    )
    assert await _reasons(reactor) == ["JOHNES_REACTOR"]
    assert await _reasons(kids[reactor]) == ["MEAT_ONLY_LITTER"]
    assert await _reasons(kids[mate]) == []


async def test_a_brucellosis_positive_dams_ward_born_kid_is_meat_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R34 (4): 'A kid of a slaughter-only dam carries the MEAT_ONLY_LITTER
    bar', whichever result made her slaughter only. The doe kids on day 21 and
    is confirmed brucellosis positive on day 31; her pen-mate's kid is not
    barred for it."""
    headers, _farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (dam, mate) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancies = {
        doe: await _bought_in_kid(client, headers, doe, days=130, on=BOUGHT) for doe in (dam, mate)
    }
    kidded = _pin_everywhere(monkeypatch, d(21))
    kids = {
        doe: (await _kids(client, headers, doe, pregnancies[doe], kidded))[0] for doe in (dam, mate)
    }
    _pin_everywhere(monkeypatch, d(30))
    visit = await step(batch_id, "quarantine_vet_visit")
    await samples(
        client,
        headers,
        visit.id,
        [
            {"animal_id": dam, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]},
            {"animal_id": mate, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        ],
        on=d(30),
        sexes_apart=True,
    )
    (confirm,) = await goat_steps(batch_id, "quarantine_brucellosis_confirm")
    _pin_everywhere(monkeypatch, d(31))
    await samples(
        client,
        headers,
        confirm.id,
        [
            {
                "animal_id": dam,
                "kind": "SERUM",
                "tests": ["IELISA"],
                "results": [lab("IELISA", "POSITIVE")],
            }
        ],
        on=d(31),
    )
    assert await _reasons(dam) == ["BRUCELLOSIS_POSITIVE"]
    assert await _reasons(kids[dam]) == ["MEAT_ONLY_LITTER"]
    assert await _reasons(kids[mate]) == []


# ---------------------------------------------------------------------------
# OD-19 parts 2 and 3: a Johne's test still open
# ---------------------------------------------------------------------------
async def test_the_owners_pool_at_the_lab_holds_each_of_its_goats_meat_sale(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner's priced pool of the day-1 dung is still at the lab: a goat of
    it still passing worm eggs after the re-drench is not sold for meat until
    the pool is read (JOHNES_PENDING), and is sold once it is negative."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    doe, mate = goats
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            {"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats},
        ],
        on=BOUGHT,
    )
    pool = int(sample_of(taken, None, "JOHNES_FAECES")["id"])
    pin(monkeypatch, d(4))
    await drench_all(client, headers, batch_id, d(4))
    pin(monkeypatch, d(18))
    await samples(
        client,
        headers,
        (await step(batch_id, "quarantine_dung_counts")).id,
        [
            {"animal_id": doe, "kind": "FEC", "results": [count(150)]},
            {"animal_id": mate, "kind": "FEC", "results": [count(0)]},
        ],
        on=d(18),
    )
    redrench = await step(batch_id, "quarantine_redrench")
    given_on = pin(monkeypatch, redrench.due_date)
    given = await record_reviewed(client, headers, batch_id, redrench, on=given_on)
    assert given.status_code == 201, given.text
    pin(monkeypatch, d(30))
    await _elisa_visit(client, headers, batch_id, {doe: "NEGATIVE", mate: "NEGATIVE"})
    (after,) = await goat_steps(batch_id, "quarantine_redrench_counts")
    pin(monkeypatch, after.due_date)
    await samples(
        client,
        headers,
        after.id,
        [
            {"animal_id": doe, "kind": "FEC", "results": [count(50)]},
            {"animal_id": mate, "kind": "FEC", "results": [count(0)]},
        ],
        on=after.due_date,
    )
    assert await _reasons(doe) == ["EGGS_AFTER_REDRENCH"]
    # Past day 45 and every withdrawal of the two drenches.
    _pin_everywhere(monkeypatch, d(90))
    held = await _status(client, headers, doe, MEAT_SALE)
    assert held.status_code == 409, held.text
    assert (held.json()["reason"], held.json()["params"]["problem"]) == (
        "SLAUGHTER_ONLY",
        "JOHNES_PENDING",
    )
    await results(client, headers, pool, [lab("JOHNES_PCR", "NEGATIVE")])
    sold = await _status(client, headers, doe, MEAT_SALE)
    assert sold.status_code == 200, sold.text


async def test_a_released_goat_with_a_johnes_retest_due_is_not_sold_from_the_herd(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R45 (7): the owner's pool, read after the release, is positive. Each of
    its goats, by now in the herd, is asked her own stored sample: none is sold
    while it is unread (part 5: a positive is never sold live). Hers comes back
    negative: she may go."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            {"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats},
        ],
        on=BOUGHT,
    )
    pool = int(sample_of(taken, None, "JOHNES_FAECES")["id"])
    for goat in goats:
        await set_goat(goat, current_bucket="FOUNDATION", retain_as_sire=False)
    later = _pin_everywhere(monkeypatch, d(60))
    waiting = await _status(client, headers, goats[0], {"new_status": "SOLD", "sale_price": 9000})
    assert waiting.status_code == 409, waiting.text
    assert waiting.json()["params"]["problem"] == "JOHNES_PENDING"
    await results(client, headers, pool, [lab("JOHNES_PCR", "POSITIVE")])
    asked = {task.animal_id: task for task in await duties(farm_id, "herd_test_sample")}
    assert set(asked) == set(goats)
    still = await _status(client, headers, goats[0], {"new_status": "SOLD", "sale_price": 9000})
    assert still.status_code == 409, still.text
    assert still.json()["params"]["problem"] == "JOHNES_PENDING"
    await samples(
        client,
        headers,
        asked[goats[0]].id,
        [
            {
                "animal_id": goats[0],
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            }
        ],
        on=later,
    )
    sold = await _status(client, headers, goats[0], {"new_status": "SOLD", "sale_price": 9000})
    assert sold.status_code == 200, sold.text
    # Her pen-mate, whose own sample is still unread, waits.
    mate = await _status(client, headers, goats[1], {"new_status": "SOLD", "sale_price": 9000})
    assert mate.status_code == 409, mate.text


async def test_a_positive_elisa_has_the_stored_sample_tested_and_holds_the_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """'Johne's test not available': both does' day-1 dung is kept frozen. Doe
    A's ELISA is positive on day 30: her stored sample is asked for ('only a
    PCR ... confirms'), and the batch's release waits for it although frozen
    samples never wait. Read NEGATIVE on the stored sample itself, that ask is
    answered and both tests are taken again (OD-19 part 3)."""
    headers, _farm_id = await farm(client)
    batch_id, (a, b) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    own = await _own_dung(client, headers, batch_id, [a, b], stored_frozen=True)
    pin(monkeypatch, d(30))
    await _elisa_visit(client, headers, batch_id, {a: "POSITIVE", b: "NEGATIVE"})
    (first,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    args = first.title_args or {}
    assert (listed_on(first), args.get("from_stored"), args.get("with_elisa")) == ([a], True, None)
    pin(monkeypatch, d(45))
    await _others_done(batch_id)
    release = await step(batch_id, "quarantine_release")
    refused = await complete(client, headers, release.id)
    assert refused.status_code == 409, refused.text
    assert "test results still at the lab" in refused.json()["detail"]
    pin(monkeypatch, d(46))
    await results(client, headers, own[a], [lab("JOHNES_PCR", "NEGATIVE")])
    (both,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    assert (listed_on(both), (both.title_args or {}).get("with_elisa")) == ([a], True)


async def test_a_stored_sample_read_in_time_answers_the_ask_for_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored sample's PCR is entered on that sample, not through the ask:
    the ask is closed by the system, positive or negative."""
    headers, _farm_id = await farm(client)
    batch_id, (a, b) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    own = await _own_dung(client, headers, batch_id, [a, b], stored_frozen=True)
    pin(monkeypatch, d(30))
    await _elisa_visit(client, headers, batch_id, {a: "POSITIVE", b: "NEGATIVE"})
    (first,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    pin(monkeypatch, d(33))
    await results(client, headers, own[a], [lab("JOHNES_PCR", "POSITIVE")])
    closed = await task_by_id(first.id)
    assert (closed.status, closed.skipped_by_id, closed.skip_reason) == (
        "SKIPPED",
        None,
        "Her Johne's PCR has been read since",
    )
    assert await goat_steps(batch_id, "quarantine_johnes_retest") == []
    assert await _reasons(a) == ["JOHNES_POSITIVE"]


@pytest.mark.parametrize("pool_first", [True, False], ids=["pool_first", "elisa_first"])
async def test_a_negative_pool_with_a_positive_elisa_takes_both_tests_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, pool_first: bool
) -> None:
    """OD-19 part 3 ('An ELISA positive with a negative PCR: retest at once
    with a fresh faecal PCR and a fresh serum ELISA') when her PCR was the
    owner's priced pool (part 2), whichever of the two is read first. Her
    pen-mate, ELISA negative, is asked nothing."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24)
    doe, mate = goats
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            {"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats},
        ],
        on=BOUGHT,
    )
    pool = int(sample_of(taken, None, "JOHNES_FAECES")["id"])
    if pool_first:
        pin(monkeypatch, d(12))
        await results(client, headers, pool, [lab("JOHNES_PCR", "NEGATIVE")])
    pin(monkeypatch, d(30))
    await _elisa_visit(client, headers, batch_id, {doe: "POSITIVE", mate: "NEGATIVE"})
    if not pool_first:
        # Her PCR is on its way: nothing is asked of her yet.
        assert await goat_steps(batch_id, "quarantine_johnes_retest") == []
        pin(monkeypatch, d(32))
        await results(client, headers, pool, [lab("JOHNES_PCR", "NEGATIVE")])
    (both,) = await goat_steps(batch_id, "quarantine_johnes_retest")
    assert (listed_on(both), (both.title_args or {}).get("with_elisa")) == ([doe], True)


# ---------------------------------------------------------------------------
# R44 and the register's day-45 row: the cleared sire
# ---------------------------------------------------------------------------
async def test_a_cleared_sire_is_a_candidate_with_no_further_test_until_he_reacts_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RBPT positive on day 30, iELISA negative on days 31 and 61: his case
    closes NEGATIVE. Released and kept as a sire he is asked no herd test and
    the breeding form lists him. Voiding the second negative reopens his case:
    he is on the list no more."""
    headers, farm_id = await farm(client)
    batch_id, (cleared, untested) = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )
    pin(monkeypatch, d(30))
    visit = await step(batch_id, "quarantine_vet_visit")
    await samples(
        client,
        headers,
        visit.id,
        [{"animal_id": cleared, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]}],
        on=d(30),
        sexes_apart=True,
    )
    last = 0
    for key, number in (
        ("quarantine_brucellosis_confirm", 31),
        ("quarantine_brucellosis_reconfirm", 61),
    ):
        (ask,) = await goat_steps(batch_id, key)
        on = pin(monkeypatch, d(number))
        taken = await samples(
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
        last = int(taken["samples"][0]["results"][0]["id"])
    assert [row.status for row in await investigations_of(cleared) if row.voided_at is None] == [
        "NEGATIVE"
    ]
    later = _pin_everywhere(monkeypatch, d(70))
    async with get_sessionmaker()() as db:
        for buck in (cleared, untested):
            db.add(
                WeightRecord(
                    farm_id=farm_id, animal_id=buck, date=later - timedelta(days=1), weight_kg=40.0
                )
            )
        await db.commit()
    for buck in (cleared, untested):
        await set_goat(buck, current_bucket="BREEDING", retain_as_sire=False)
        kept = await client.patch(
            f"/api/animals/{buck}", json={"retain_as_sire": True}, headers=headers
        )
        assert kept.status_code == 200, kept.text
    assert [task.animal_id for task in await duties(farm_id, "herd_test_sample")] == [untested]

    async def bucks() -> list[int]:
        page = await client.get(
            "/api/breeding/candidates", params={"kind": "buck", "limit": 50}, headers=headers
        )
        assert page.status_code == 200, page.text
        return [int(row["id"]) for row in page.json()["candidates"]]

    assert await bucks() == [cleared]
    await void_result(client, headers, last, "The other buck's tube")
    assert [row.status for row in await investigations_of(cleared) if row.voided_at is None] == [
        "OPEN"
    ]
    assert await bucks() == []


# ---------------------------------------------------------------------------
# R40, R45, R72: the dashboard
# ---------------------------------------------------------------------------
async def test_the_bakrid_count_leaves_out_a_male_never_sold_live(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four bought males of Qurbani age in March 2027 (Bakrid is 17 May): one
    is a Johne's positive and one has an open brucellosis case. The app refuses
    both a live sale, so the advice counts the other two, a meat-only one
    (eggs after the re-drench) among them: he may be sold for meat."""
    from app.models import BrucellosisInvestigation

    headers, farm_id = await farm(client)
    _batch, (positive, suspect, meat_only, plain) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=4, sex="M", avg_age_months=12
    )
    later = _pin_everywhere(monkeypatch, d(20))
    for buck in (positive, suspect, meat_only, plain):
        await set_goat(
            buck,
            current_bucket="MALE_KIDS",
            estimated_dob=date(2026, 3, 1),
            own_age_recorded_on=BOUGHT,
        )

    async def advice() -> tuple[str, int]:
        board = await client.get("/api/dashboard", headers=headers)
        assert board.status_code == 200, board.text
        advisory = board.json()["advisory"]
        return str(advisory["key"]), int(advisory["args"]["count"])

    assert await advice() == ("bakrid_hold", 4)
    async with get_sessionmaker()() as db:
        for buck, reason, slaughter in (
            (positive, "JOHNES_POSITIVE", True),
            (meat_only, "EGGS_AFTER_REDRENCH", False),
        ):
            db.add(
                AnimalBreedingBar(
                    farm_id=farm_id,
                    animal_id=buck,
                    reason=reason,
                    slaughter_only=slaughter,
                    placed_on=later,
                )
            )
        db.add(
            BrucellosisInvestigation(
                farm_id=farm_id,
                animal_id=suspect,
                kind="ORCHITIS",
                status="OPEN",
                started_on=later,
            )
        )
        await db.commit()
    assert await advice() == ("bakrid_hold", 2)


async def test_the_ready_list_follows_an_open_case_and_a_negative_test(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A market-weight male with an open brucellosis case is not suggested for
    sale until it closes; a kept sire is suggested for the breeding pen once
    his RBPT is negative, not before."""
    from app.models import BrucellosisInvestigation

    headers, farm_id = await farm(client)
    _batch, (suspect, sire) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, sex="M", avg_age_months=8
    )
    later = _pin_everywhere(monkeypatch, d(60))
    for buck, born, kg in (
        (suspect, date(2026, 8, 20), 26.0),
        (sire, date(2025, 10, 1), 36.0),
    ):
        await set_goat(
            buck, current_bucket="MALE_KIDS", estimated_dob=born, own_age_recorded_on=BOUGHT
        )
        async with get_sessionmaker()() as db:
            db.add(
                WeightRecord(
                    farm_id=farm_id, animal_id=buck, date=later - timedelta(days=1), weight_kg=kg
                )
            )
            await db.commit()
    kept = await client.patch(
        f"/api/animals/{sire}", json={"retain_as_sire": True}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    async with get_sessionmaker()() as db:
        case = BrucellosisInvestigation(
            farm_id=farm_id,
            animal_id=suspect,
            kind="ORCHITIS",
            status="OPEN",
            started_on=later,
        )
        db.add(case)
        await db.commit()

    async def suggested() -> set[tuple[int, str]]:
        board = await client.get("/api/dashboard", headers=headers)
        assert board.status_code == 200, board.text
        return {
            (int(item["animal"]["id"]), str(item["to"])) for item in board.json()["suggestions"]
        }

    assert await suggested() == set()
    (duty,) = [task for task in await duties(farm_id, "herd_test_sample") if task.animal_id == sire]
    await samples(
        client,
        headers,
        duty.id,
        [{"animal_id": sire, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}],
        on=later,
    )
    assert await suggested() == {(sire, "BREEDING")}


async def test_a_male_waiting_for_his_johnes_test_is_not_suggested_for_sale(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sale of a goat whose Johne's test is open is refused, so the ready
    list never sends him to the market: not while the owner's pool that names
    him is at the lab, nor (the pool positive) while his own stored sample is
    asked for. Read negative, he is suggested, and the sale is taken."""
    headers, farm_id = await farm(client)
    batch_id, goats = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=7,
    )
    dung = await step(batch_id, "quarantine_dung_sample")
    taken = await samples(
        client,
        headers,
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": goats},
            {"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats},
        ],
        on=BOUGHT,
    )
    later = _pin_everywhere(monkeypatch, d(50))
    for buck in goats:
        await set_goat(
            buck,
            current_bucket="MALE_KIDS",
            retain_as_sire=False,
            estimated_dob=date(2026, 8, 10),
            own_age_recorded_on=BOUGHT,
        )
        async with get_sessionmaker()() as db:
            db.add(
                WeightRecord(
                    farm_id=farm_id, animal_id=buck, date=later - timedelta(days=1), weight_kg=26.0
                )
            )
            await db.commit()

    async def to_market() -> list[int]:
        board = await client.get("/api/dashboard", headers=headers)
        assert board.status_code == 200, board.text
        return sorted(
            int(item["animal"]["id"])
            for item in board.json()["suggestions"]
            if item["to"] == "SELL"
        )

    assert await to_market() == []
    pool = int(sample_of(taken, None, "JOHNES_FAECES")["id"])
    await results(client, headers, pool, [lab("JOHNES_PCR", "POSITIVE")])
    asked = {task.animal_id: task for task in await duties(farm_id, "herd_test_sample")}
    assert set(asked) == set(goats)
    assert await to_market() == []
    await samples(
        client,
        headers,
        asked[goats[0]].id,
        [
            {
                "animal_id": goats[0],
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            }
        ],
        on=later,
    )
    assert await to_market() == [goats[0]]
    sold = await _status(client, headers, goats[0], {"new_status": "SOLD", "sale_price": 9000})
    assert sold.status_code == 200, sold.text


async def test_a_sweep_leaves_the_kids_bars_as_they_are(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An append-only table re-judged in a loop would grow without end: sweeps
    on the next days write no bar row for the kids of the ward."""
    headers, farm_id = await farm(client)
    _pin_everywhere(monkeypatch, BOUGHT)
    batch_id, (positive, doe) = await buy_on(
        client, headers, monkeypatch, BOUGHT, count=2, avg_age_months=24
    )
    pregnancy = await _bought_in_kid(client, headers, doe, days=130, on=BOUGHT)
    own = await _own_dung(client, headers, batch_id, [positive, doe])
    _pin_everywhere(monkeypatch, d(10))
    await results(client, headers, own[positive], [lab("JOHNES_PCR", "POSITIVE")])
    kidded = _pin_everywhere(monkeypatch, d(21))
    (kid,) = await _kids(client, headers, doe, pregnancy, kidded)
    before = [(bar.id, bar.voided_at) for bar in await bars_of(kid)]
    assert len(before) == 1
    for number in (22, 23, 24):
        _pin_everywhere(monkeypatch, d(number))
        await sweep(monkeypatch, farm_id, d(number))
    assert [(bar.id, bar.voided_at) for bar in await bars_of(kid)] == before
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(Animal.dam_id).where(Animal.id == kid))).scalar_one() == doe
