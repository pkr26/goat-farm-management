"""quarantine-v2 round B, repair 5: who may leave the shed, leave the farm
alive, or be bred (R40, R44, R45, R70, R72; IR30, IR42).

One rule (services/exits) answers for the release, a sale, a cull, a joining, a
service, the breeding candidates, the dashboard and the re-breed duty: a goat
waits for her own tests and, by the days they shared the shed, for her mates'.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, select

from app.db import get_sessionmaker
from app.models import (
    Animal,
    AnimalBreedingBar,
    AnimalTestResult,
    AnimalTestSample,
    Farm,
    Task,
    Transaction,
    WeightRecord,
)
from app.utils import add_months

from .quarantine_v2_b_helpers import count, goat_row, lab, sample_of
from .quarantine_v2_b_world import BOUGHT, NOT_SURE_SCAN, POOL_OK, World, pregnant
from .quarantine_v2_helpers import listed_on, own_age, set_goat
from .test_breeding_extended import worker_headers
from .type_helpers import JsonObject

RBPT = "quarantine_brucellosis_rbpt"
RETEST = "quarantine_brucellosis_retest"
JOHNES = "quarantine_johnes_retest"
HERD = "herd_test_sample"
SLAUGHTERHOUSE: JsonObject = {
    "cull_destination": "LICENSED_SLAUGHTERHOUSE",
    "removal_reference": "SH-114",
}


async def _herd_goat(
    w: World, tag: str, *, sex: str = "F", months: int = 24, bucket: str = "FOUNDATION"
) -> int:
    """A goat born on the farm, of breeding age and weight."""
    async with get_sessionmaker()() as db:
        goat = Animal(
            farm_id=w.farm_id,
            tag_number=tag,
            sex=sex,
            source="BORN",
            status="ACTIVE",
            current_bucket=bucket,
            date_of_birth=w.day - timedelta(days=30 * months),
        )
        db.add(goat)
        await db.commit()
        goat_id = int(goat.id)
    await _weighs(w, goat_id)
    return goat_id


async def _weighs(w: World, *goats: int, kg: float = 42.0) -> None:
    async with get_sessionmaker()() as db:
        for goat in goats:
            db.add(WeightRecord(farm_id=w.farm_id, animal_id=goat, date=w.day, weight_kg=kg))
        await db.commit()


async def _released(w: World, number: int, *goats: int, bucket: str = "FOUNDATION") -> None:
    """Day ``number``: the crew's other steps are done, the batch is released,
    and these goats stand in a herd pen, of age and weight for breeding."""
    w.at(number)
    await w.rest_done()
    released = await w.release()
    assert released.status_code == 200, released.text
    for goat in goats:
        await set_goat(goat, current_bucket=bucket)
    await _weighs(w, *goats)


async def _candidates(w: World, kind: str) -> list[int]:
    found = await w.client.get(
        "/api/breeding/candidates", params={"kind": kind, "limit": 50}, headers=w.headers
    )
    assert found.status_code == 200, found.text
    return sorted(int(row["id"]) for row in found.json()["candidates"])


async def _advice(w: World, to: str = "BREEDING") -> list[int]:
    """The goats the dashboard suggests moving there."""
    board = await w.client.get("/api/dashboard", headers=w.headers)
    assert board.status_code == 200, board.text
    return sorted(
        int(item["animal"]["id"]) for item in board.json()["suggestions"] if item["to"] == to
    )


async def _move(w: World, goat: int, to: str = "BREEDING") -> httpx.Response:
    return await w.client.post(
        f"/api/animals/{goat}/move",
        json={"to_bucket": to, "reason": "Joining"},
        headers=w.headers,
    )


async def _service(w: World, doe: int, buck: int, **extra: object) -> httpx.Response:
    return await w.client.post(
        "/api/breeding",
        json={"doe_id": doe, "buck_id": buck, "breeding_date": w.day.isoformat(), **extra},
        headers=w.headers,
    )


def _why(answer: httpx.Response) -> tuple[int, str | None]:
    """A refusal's status and what it names: the bar or the missing test."""
    body = answer.json()
    params = body.get("params") or {}
    return answer.status_code, params.get("bar") or body.get("reason")


# ---------------------------------------------------------------------------
# Who shared the shed with her (B1, EC11, RCm1, RC9)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("state", ["reactor", "unread", "confirmed and culled"])
@pytest.mark.parametrize("group", ["does", "breeding bucks", "meat males"])
async def test_a_shed_mate_waits_by_the_days_they_shared(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, group: str, state: str
) -> None:
    """P5-43: a doe of load A reacts (or her blood is unread, or she is
    confirmed and culled). Loads bought the same day and 8 days later shared
    the shed with her: their does and breeding bucks wait, whatever day they
    were bought; meat males leave."""
    w = await World.start(client, monkeypatch)
    kind: dict[str, Any] = {
        "does": {"sex": "F", "age": 24},
        "breeding bucks": {"sex": "M", "age": 16, "purpose": "BREEDING_SIRE"},
        "meat males": {"sex": "M", "age": 16},
    }[group]
    first, (a1, a2) = await w.buy(2, "F", 24)
    same_day = await w.buy(2, **kind)
    w.at(9)
    later = await w.buy(2, **kind)
    w.at(30)
    if group != "meat males":
        w.batch, w.goats = same_day
        await w.visit()
    w.batch, w.goats = first, [a1, a2]
    await w.visit(rbpt={a1: None if state == "unread" else "POSITIVE"})
    if state == "confirmed and culled":
        await w.confirm(a1, "POSITIVE")
        w.at(33)
        gone = await w.exit(a1, {"new_status": "CULLED", **SLAUGHTERHOUSE})
        assert gone.status_code == 200, gone.text
        await w.sweep(33)
        asked = {
            goat: w.n(task.due_date) for task in await w.tasks(RETEST) for goat in listed_on(task)
        }
        others = [] if group == "meat males" else [*same_day[1], *later[1]]
        assert asked == dict.fromkeys([a2, *others], 63)
    w.at(38)
    if group != "meat males":
        w.batch, w.goats = later
        await w.visit()
    tag = (await w.goat(a1)).tag_number
    for number, (batch, goats) in ((45, same_day), (53, later)):
        w.at(number)
        w.batch, w.goats = batch, goats
        await w.rest_done()
        answer = await w.release()
        if group == "meat males":
            assert answer.status_code == 200, answer.text
            continue
        assert answer.status_code == 409, answer.text
        assert state == "confirmed and culled" or tag in answer.text
        assert {(await w.goat(goat)).current_bucket for goat in goats} == {"QUARANTINE"}


async def test_the_meat_only_goat_of_the_other_load_waits_too(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-43 (RCm1): the meat-only sale out of the shed reads the same rule. A
    doe with eggs after the re-drench is sold for meat after day 45, but not
    beside a reactor of a load bought 8 days before her."""
    w = await World.start(client, monkeypatch)
    first = await w.buy(2, "F", 24)
    w.at(9)
    second, (doe, mate) = await w.buy(2, "F", 24)
    await _re_drenched_and_counted(w, doe, mate, 300, first_drench=12)
    assert await w.bars(doe) == ["EGGS_AFTER_REDRENCH"]
    w.batch, w.goats = first
    await w.visit(rbpt={first[1][0]: "POSITIVE"})
    w.batch, w.goats = second, [doe, mate]
    await w.visit()
    w.at(100)
    certified = {"new_status": "SOLD", "sale_price": 6000, "removal_reference": "VET-7"}
    held = await w.exit(doe, certified)
    assert held.status_code == 409, held.text
    params = held.json()["params"]
    assert params["problem"] == "BRUCELLOSIS_PENDING"
    assert params["mates"] == [(await w.goat(first[1][0])).tag_number]


async def _re_drenched_and_counted(
    w: World, goat: int, mate: int, epg: int, *, first_drench: int = 4
) -> JsonObject:
    """Four drugs, eggs 14 days later, the re-drench, and her count 14 days
    after that (R35): her pot of that day."""
    w.at(first_drench)
    await w.treated_all(first_drench)
    await w.sweep(first_drench + 14)
    (counts,) = [
        task
        for task in await w.tasks("quarantine_dung_counts")
        if task.purchase_batch_id == w.batch
    ]
    await _pots(w, counts.id, {goat: 500, mate: 0})
    again = first_drench + 21
    w.at(again)
    await w.treated_all(again)
    await w.sweep(again + 14)
    (after,) = [
        task
        for task in await w.tasks("quarantine_redrench_counts", "quarantine_count_catch_up")
        if goat in listed_on(task)
    ]
    read = await _pots(
        w, after.id, {listed: epg if listed == goat else 0 for listed in listed_on(after)}
    )
    return sample_of(read, goat, "FEC")


async def _pots(w: World, task_id: int, epg: Mapping[int, int]) -> JsonObject:
    return await w.samples(
        task_id,
        [
            {"animal_id": goat, "kind": "FEC", "results": [count(found)]}
            for goat, found in epg.items()
        ],
    )


# ---------------------------------------------------------------------------
# A cull never passes what a sale refuses (B2, B7, RC10, RR7, VR13)
# ---------------------------------------------------------------------------
async def _held_goat(w: World, state: str) -> int:
    """One goat no live sale takes, for the reason ``state`` names."""
    _batch, (g1, g2) = await w.buy(2, "F", 24)
    if state == "a meat-only doe in kid, in a herd pen":
        pot = await _re_drenched_and_counted(w, g1, g2, 0)
        w.at(41)
        await w.visit(scans={g1: pregnant(60)})
        await _released(w, 70)
        await w.enter_again(pot, count(300))
        assert await w.bars(g1) == ["EGGS_AFTER_REDRENCH"]
        assert (await w.goat(g1)).current_bucket == "PREGNANCY_EARLY"
        return g1
    if state == "a Johne's retest due":
        await w.pool(johnes=True)
    w.at(30)
    if "Johne's" in state:
        await w.visit(elisa={g1: "POSITIVE"})
        await w.sweep(31)
        return g1
    if state == "blood at the laboratory":
        await w.visit(rbpt={g1: None})
        return g1
    await w.visit(rbpt={g2: "POSITIVE"})
    assert state == "beside a reactor"
    return g1


@pytest.mark.parametrize(
    ("state", "problem"),
    [
        ("a Johne's retest due", "JOHNES_PENDING"),
        ("a positive Johne's ELISA and her dung never taken", "JOHNES_PENDING"),
        ("blood at the laboratory", "BRUCELLOSIS_PENDING"),
        ("beside a reactor", "GROUP_BRUCELLOSIS"),
        ("a meat-only doe in kid, in a herd pen", "PREGNANT"),
    ],
)
async def test_a_cull_is_no_way_round_a_refused_sale(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, state: str, problem: str
) -> None:
    """P5-44: sold, culled with a price, with a buyer, or with both left blank,
    she is refused, and the refusal says what may be done: a licensed
    slaughterhouse with its reference, only while slaughter is lawful, or her
    death."""
    w = await World.start(client, monkeypatch)
    goat = await _held_goat(w, state)
    sold = await w.exit(goat, {"new_status": "SOLD", "sale_price": 7000})
    assert sold.status_code == 409, sold.text
    for blanks in ({"sale_price": 7000}, {"buyer_name": "Raju"}, {"notes": "Old"}, {}):
        culled = await w.exit(goat, {"new_status": "CULLED", **blanks})
        assert culled.status_code == 409, (blanks, culled.text)
        body = culled.json()
        assert body["reason"] == "SLAUGHTER_ONLY"
        assert body["params"]["bar"] == problem or body["params"]["problem"] == problem, body
        assert "licensed slaughterhouse" in body["detail"]
        assert "dead or put down" in body["detail"]
    referenced = await w.exit(goat, {"new_status": "CULLED", **SLAUGHTERHOUSE})
    if problem == "PREGNANT":
        assert referenced.status_code == 409, referenced.text
        assert referenced.json()["params"]["problem"] == "PREGNANT"
        dead = await w.exit(goat, {"new_status": "DEAD", "mortality_cause_code": "UNKNOWN"})
        assert dead.status_code == 200, dead.text
    else:
        assert referenced.status_code == 200, referenced.text


async def test_the_vets_answer_to_the_look_makes_a_reactors_slaughter_lawful(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR39: a reactor who looked late in pregnancy at arrival goes to no
    slaughterhouse while the look stands. The vet's referenced 'she is not late'
    ends it for this rule too, and his certificate answers the rest."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 24)
    check = await w.arrival(
        [
            goat_row(doe, age_months="24", visibly_late_pregnant=True),
            goat_row(mate, age_months="24"),
        ]
    )
    w.at(30)
    await w.visit(rbpt={doe: "POSITIVE"}, scans={doe: NOT_SURE_SCAN})
    slaughter = {"new_status": "CULLED", **SLAUGHTERHOUSE}
    refused = await w.exit(doe, slaughter)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["problem"] == "PREGNANT"
    (look,) = [row for row in check["findings"] if row["kind"] == "LATE_PREGNANT"]
    await w.clear(look["id"], "Examined on day 30: not in kid")
    gone = await w.exit(doe, slaughter)
    assert gone.status_code == 200, gone.text


async def test_a_plain_cull_on_day_5_is_accepted_and_never_priced(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-44 (VR13): the day-30 visit still to come refuses no cull on day 5,
    but the 45 days are no market: no price then, and none in Finance later."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, other) = await w.buy(2, "F", 24)
    w.at(5)
    priced = await w.exit(doe, {"new_status": "CULLED", "sale_price": 4000})
    assert (priced.status_code, priced.json()["reason"]) == (409, "IN_QUARANTINE")
    plain = await w.exit(doe, {"new_status": "CULLED"})
    assert plain.status_code == 200, plain.text
    lawful = await w.exit(other, {"new_status": "CULLED", "sale_price": 4000, **SLAUGHTERHOUSE})
    assert lawful.status_code == 200, lawful.text
    async with get_sessionmaker()() as db:
        booked = {
            int(row.source_id or 0): int(row.id)
            for row in (
                await db.execute(
                    select(Transaction).where(Transaction.source_type == "ANIMAL_SALE")
                )
            ).scalars()
        }
    answers = {}
    for goat in (doe, other):
        answers[goat] = await client.post(
            f"/api/finance/transactions/{booked[goat]}/correct",
            json={
                "date": w.day.isoformat(),
                "type": "INCOME",
                "category": "ANIMAL_SALE",
                "amount": 9000,
                "reason": "Paid later",
            },
            headers=w.headers,
        )
    assert (answers[doe].status_code, answers[doe].json()["reason"]) == (409, "CULL_NOT_PRICED")
    assert answers[other].status_code in (200, 201), answers[other].text


# ---------------------------------------------------------------------------
# A bought goat is bred only after a negative blood test (B3, RR6, RRm8)
# ---------------------------------------------------------------------------
async def _herd_blood(w: World, goat: int, outcome: str | None) -> JsonObject:
    """Her blood on the duty the herd asks it with (None: at the laboratory)."""
    readings = [lab("RBPT", outcome)] if outcome is not None else []
    return await w.sampled(HERD, goat, "SERUM", *readings, tests=["RBPT"])


async def _asked_in_the_herd(w: World, goat: int) -> list[tuple[str, int | None]]:
    """The herd's duties for her own sample: (what they ask, farm day due)."""
    return [
        (str((task.title_args or {}).get("ask_key")), w.n(task.due_date))
        for task in await w.tasks(HERD)
        if task.animal_id == goat
    ]


async def test_a_bought_goat_is_bred_only_after_a_negative_blood_test(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-45: a meat male kept as a sire after his release and a doeling bought
    at 4 months are no candidates, are not suggested, and are refused at the
    pen and at the service, with what to do. After a negative RBPT they are
    bred. Goats born on the farm, or entered as already on it, never wait."""
    w = await World.start(client, monkeypatch)
    _batch, (buck, _other) = await w.buy(2, "M", 12)
    second, (doe, _twin) = await w.buy(2, "F", 4)
    w.batch, w.goats = _batch, [buck, _other]
    await _released(w, 46, buck, bucket="MALE_KIDS")
    w.batch, w.goats = second, [doe, _twin]
    await _released(w, 46, doe)
    w.at(300)
    own_doe = await _herd_goat(w, "HOME-D")
    own_buck = await _herd_goat(w, "HOME-B", sex="M", bucket="BREEDING")
    entered = await client.post(
        "/api/animals",
        json={
            "tag_number": "OLD-B",
            "sex": "M",
            "source": "PURCHASED",
            "current_bucket": "BREEDING",
            "historical_import_reason": "On the farm before the app",
            "date_of_birth": (w.day - timedelta(days=900)).isoformat(),
            "weight_kg": 45,
        },
        headers=w.headers,
    )
    assert entered.status_code == 201, entered.text
    imported = int(entered.json()["id"])
    await _weighs(w, buck, doe)
    kept = await client.patch(
        f"/api/animals/{buck}", json={"retain_as_sire": True}, headers=w.headers
    )
    assert kept.status_code == 200, kept.text
    await w.sweep(300)

    assert await _candidates(w, "doe") == [own_doe]
    assert await _candidates(w, "buck") == sorted([own_buck, imported])
    assert not {buck, doe} & set(await _advice(w))
    for goat in (buck, doe):
        refused = await _move(w, goat)
        assert _why(refused) == (409, "SIRE_RBPT_REQUIRED")
        assert "take the blood first" in refused.json()["detail"]
    await set_goat(doe, current_bucket="BREEDING")
    refused = await _service(w, doe, own_buck)
    assert _why(refused) == (409, "SIRE_RBPT_REQUIRED")
    await set_goat(doe, current_bucket="FOUNDATION")

    for goat in (buck, doe):
        await _herd_blood(w, goat, "NEGATIVE")
    assert await _candidates(w, "doe") == sorted([own_doe, doe])
    assert {buck, doe} <= set(await _advice(w))
    for goat in (buck, doe):
        joined = await _move(w, goat)
        assert joined.status_code == 200, joined.text
    assert await _candidates(w, "buck") == sorted([buck, own_buck, imported])
    served = await _service(w, doe, buck)
    assert served.status_code == 201, served.text


async def test_a_move_the_shed_forbids_keeps_its_own_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-45 (EC20): a goat still in the shed is refused for the 45 days, not
    for the test she has not had yet; one whose own case is open, for her
    case."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 24)
    w.at(30)
    await w.visit(rbpt={mate: "POSITIVE"})
    assert _why(await _move(w, doe)) == (409, "IN_QUARANTINE")
    assert _why(await _move(w, mate)) == (409, "INVESTIGATION_OPEN")


# ---------------------------------------------------------------------------
# A male kept for breeding, and a doeling, are asked their blood (B4, RCm7)
# ---------------------------------------------------------------------------
async def _keep(w: World, *goats: int) -> None:
    for goat in goats:
        kept = await w.client.patch(
            f"/api/animals/{goat}", json={"retain_as_sire": True}, headers=w.headers
        )
        assert kept.status_code == 200, kept.text


async def test_a_buck_ticked_in_the_shed_or_after_it_is_asked_his_tests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-46: ticked on day 10, he is asked his Johne's dung at once and his
    RBPT with the day-30 visit; one ticked after a bare Done of that visit, the
    next day; one ticked after the release, in the herd; one bought at 4
    months, the day he is 6 months old."""
    w = await World.start(client, monkeypatch)
    _batch, (early, late) = await w.buy(2, "M", 16)
    young_batch, (young, _twin) = await w.buy(2, "M", 4)
    born = BOUGHT - timedelta(days=120)
    await own_age(young, born, BOUGHT)
    turns = w.n(add_months(born, 6))
    assert turns is not None and turns > 50
    w.batch, w.goats = _batch, [early, late]
    await w.pool()
    w.at(10)
    await _keep(w, early)
    asked = {key for key, _day in await w.asked_of(early)}
    assert JOHNES in asked or "quarantine_resample" in asked, asked
    await w.sweep(30)
    blood = [
        (key, day)
        for key, day in await w.asked_of(early, "quarantine_vet_visit", RBPT)
        if day is not None and day >= 30
    ]
    assert blood == [(RBPT, 30)] or blood == [("quarantine_vet_visit", 30)], blood
    await _released(w, 46)
    w.batch, w.goats = young_batch, [young, _twin]
    await _released(w, 46)
    w.at(50)
    await _keep(w, late, young)
    await w.sweep(50)
    assert await _asked_in_the_herd(w, late) == [(RBPT, 50)]
    await w.sweep(turns)
    assert await _asked_in_the_herd(w, young) == [(RBPT, turns)]


@pytest.mark.parametrize("bar", ["JOHNES_POSITIVE", "EGGS_AFTER_REDRENCH", "MEAT_ONLY_LITTER"])
async def test_a_barred_male_ticked_for_breeding_is_asked_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, bar: str
) -> None:
    """P5-46: a male that may never be bred has no breeding test."""
    w = await World.start(client, monkeypatch)
    _batch, (male, _mate) = await w.buy(2, "M", 16)
    async with get_sessionmaker()() as db:
        db.add(
            AnimalBreedingBar(
                farm_id=w.farm_id,
                animal_id=male,
                reason=bar,
                slaughter_only=bar == "JOHNES_POSITIVE",
                placed_on=w.day,
            )
        )
        await db.commit()
    w.at(10)
    await _keep(w, male)
    assert await w.asked_of(male, RBPT, JOHNES, "quarantine_resample") == []


async def test_a_purchase_for_breeding_keeps_the_male_from_day_1(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-46 (R44): one buck through 'New purchase', bought for breeding."""
    w = await World.start(client, monkeypatch)
    bought = await client.post(
        "/api/animals",
        json={
            "tag_number": "SIRE-01",
            "sex": "M",
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "purchase_date": w.day.isoformat(),
            "purchase_price": 18000,
            "estimated_dob": (w.day - timedelta(days=500)).isoformat(),
            "purpose": "BREEDING_SIRE",
        },
        headers=w.headers,
    )
    assert bought.status_code == 201, bought.text
    sire = await w.goat(int(bought.json()["id"]))
    assert sire.retain_as_sire is True
    w.batch, w.goats = int(sire.purchase_batch_id or 0), [sire.id]
    (visit,) = await w.tasks("quarantine_vet_visit")
    form = await w.page(visit.id)
    assert "RBPT" in {test for ask in form["asks"] for test in ask["tests"]}


async def test_a_doeling_released_before_6_months_is_asked_her_blood_then(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-46: she is asked it the day she turns 6 months. Her sale is free
    while it is only asked, and refused while it is at the laboratory."""
    w = await World.start(client, monkeypatch)
    _batch, (first, second) = await w.buy(2, "F", 4)
    born = BOUGHT - timedelta(days=120)
    for goat in (first, second):
        await own_age(goat, born, BOUGHT)
    turns = w.n(add_months(born, 6))
    assert turns is not None and turns > 47
    await _released(w, 46)
    await w.sweep(turns - 1)
    assert await _asked_in_the_herd(w, first) in ([], [(RBPT, turns)])
    await w.sweep(turns)
    assert await _asked_in_the_herd(w, first) == [(RBPT, turns)]
    sold = await w.exit(second, {"new_status": "SOLD", "sale_price": 5000})
    assert sold.status_code == 200, sold.text
    await _herd_blood(w, first, None)
    held = await w.exit(first, {"new_status": "SOLD", "sale_price": 5000})
    assert _why(held) == (409, "BRUCELLOSIS_PENDING")


# ---------------------------------------------------------------------------
# Tests not finished (B5), and the re-breeding prompt (B6, EC7)
# ---------------------------------------------------------------------------
async def test_a_doe_whose_test_is_not_finished_is_neither_suggested_nor_bred(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-47: the owner's pool is corrected to positive after the release, so
    each doe's own dung is asked; then it is at the laboratory. She is refused
    for the Johne's test until it is read, and for the blood of the cohort
    retest while that is at the laboratory."""
    w = await World.start(client, monkeypatch)
    batch, (doe, mate) = await w.buy(2, "F", 24)
    (dung,) = await w.tasks("quarantine_dung_sample")
    taken = await w.samples(
        dung.id,
        [
            {"animal_id": None, "kind": "FEC_POOLED", "pool_animal_ids": [doe, mate]},
            {
                "animal_id": None,
                "kind": "JOHNES_FAECES",
                "pool_animal_ids": [doe, mate],
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            },
        ],
    )
    await w.results(int(sample_of(taken, None, "FEC_POOLED")["id"]), [POOL_OK])
    w.at(30)
    await w.visit()
    await _released(w, 46, doe, mate)
    buck = await _herd_goat(w, "HOME-B", sex="M", bucket="BREEDING")
    assert await _candidates(w, "doe") == [doe, mate]
    w.at(60)
    await w.enter_again(sample_of(taken, None, "JOHNES_FAECES"), lab("JOHNES_PCR", "POSITIVE"))

    async def refused(code: str) -> None:
        assert doe not in await _candidates(w, "doe")
        assert doe not in await _advice(w)
        assert _why(await _move(w, doe)) == (409, code)
        await set_goat(doe, current_bucket="BREEDING")
        served = await _service(w, doe, buck)
        assert _why(served) == (409, code)
        assert "wait for its result" in served.json()["detail"]
        await set_goat(doe, current_bucket="FOUNDATION")

    await refused("JOHNES_PENDING")
    (own,) = [task for task in await w.tasks(HERD) if task.animal_id == doe]
    pot = await w.samples(own.id, [{"animal_id": doe, "kind": "JOHNES_FAECES"}])
    await refused("JOHNES_PENDING")
    await w.results(
        int(sample_of(pot, doe, "JOHNES_FAECES")["id"]), [lab("JOHNES_PCR", "NEGATIVE")]
    )
    assert doe in await _candidates(w, "doe")
    async with get_sessionmaker()() as db:
        farm = await db.get_one(Farm, w.farm_id)
        db.add(
            AnimalTestSample(
                farm_id=w.farm_id,
                animal_id=doe,
                kind="SERUM",
                sampled_on=w.day,
                tests_requested=["RBPT"],
                recorded_by_id=farm.owner_id,
            )
        )
        await db.commit()
    await refused("BRUCELLOSIS_PENDING")
    assert batch == w.batch


async def _weaned(w: World, doe: int, *, day30: Mapping[int, JsonObject]) -> int:
    """She was released in kid, kidded, and her kids are weaned: she rests.
    The day she went to rest."""
    w.at(30)
    await w.visit(scans=day30)
    await _released(w, 46)
    (record,) = await w.pregnancies(doe)
    born_on = w.n(record.breeding_date + timedelta(days=150))
    assert born_on is not None
    await w.sweep(born_on)
    await w.kids(doe, "F")
    (weaning,) = [
        task for task in await w.tasks() if task.category == "WEANING" and task.animal_id == doe
    ]
    rests_on = w.n(weaning.due_date)
    assert rests_on is not None
    w.at(rests_on)
    return rests_on


async def _prompts(w: World, doe: int, status: str = "PENDING") -> list[int | None]:
    return [
        w.n(task.due_date)
        for task in await w.tasks(status=status)
        if task.category == "REBREED" and task.animal_id == doe
    ]


@pytest.mark.parametrize("purged", [False, True])
async def test_a_doe_that_may_not_be_bred_has_no_re_breeding_prompt(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, purged: bool
) -> None:
    """P5-48: her day-30 blood is corrected to positive while she still nurses:
    her weaning books no prompt. Corrected back, it returns on the first day of
    her next heat, or today when that has passed, also when the finished rows
    were purged meanwhile; corrected again, the open prompt goes."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, _mate) = await w.buy(2, "F", 24)
    rests_on = await _weaned(w, doe, day30={doe: pregnant(60)})
    async with get_sessionmaker()() as db:
        serum = (
            await db.execute(
                select(AnimalTestSample.id).where(
                    AnimalTestSample.animal_id == doe, AnimalTestSample.kind == "SERUM"
                )
            )
        ).scalar_one()
    await _typed_again(w, serum, "POSITIVE")
    assert await w.cases(doe) == [("RBPT_REACTOR", "OPEN")]
    (weaning,) = [
        task for task in await w.tasks() if task.category == "WEANING" and task.animal_id == doe
    ]
    weaned = await w.done(weaning.id)
    assert weaned.status_code == 200, weaned.text
    assert (await w.goat(doe)).current_bucket == "RESTING"
    assert await _prompts(w, doe) == []
    if purged:
        await _purge_finished(w)
    w.at(rests_on + 40)
    await _typed_again(w, serum, "NEGATIVE")
    assert await w.cases(doe) == []
    assert await _prompts(w, doe) == [rests_on + 40]
    await _typed_again(w, serum, "POSITIVE")
    assert await _prompts(w, doe) == []


@pytest.mark.parametrize("released", [False, True])
async def test_a_doe_that_lost_her_pregnancy_in_the_shed_is_prompted_once_tested(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, released: bool
) -> None:
    """P5-48 (design 7): bought in kid, she aborts on day 5 with no blood test
    yet, so she is not to be bred and gets no prompt. Her negative brings it
    back for the day her rest ends, 30 days after the loss, or for today when
    that has passed: also when she was released to FOUNDATION before it."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, _mate) = await w.buy(2, "F", 24)
    record = await w.seller_says(doe, 60)
    w.at(5)
    lost = await client.post(
        f"/api/breeding/{record['id']}/abort",
        json={"loss_date": w.day.isoformat(), "cause": "UNKNOWN"},
        headers=w.headers,
    )
    assert lost.status_code == 200, lost.text
    assert (await w.goat(doe)).current_bucket == "QUARANTINE"
    assert await _prompts(w, doe) == []
    if released:
        await set_goat(doe, current_bucket="FOUNDATION")
        await w.sweep(50)
        await w.sampled(HERD, doe, "SERUM", lab("RBPT", "NEGATIVE"))
    else:
        w.at(30)
        await w.visit()
    assert await _prompts(w, doe) == [50 if released else 35]


async def _typed_again(w: World, sample_id: int, outcome: str) -> None:
    """The live RBPT of that sample was typed wrong: it says ``outcome``."""
    async with get_sessionmaker()() as db:
        live = (
            await db.execute(
                select(AnimalTestResult.id).where(
                    AnimalTestResult.sample_id == sample_id,
                    AnimalTestResult.voided_at.is_(None),
                )
            )
        ).scalar_one()
    await w.void_result(int(live), "Typed wrong")
    await w.results(sample_id, [lab("RBPT", outcome)])


async def _purge_finished(w: World) -> None:
    """The retention sweep 400 days on removed the finished duties."""
    async with get_sessionmaker()() as db:
        await db.execute(
            delete(Task).where(
                Task.farm_id == w.farm_id,
                Task.category == "REBREED",
                Task.status.in_(["DONE", "SKIPPED"]),
            )
        )
        await db.commit()


# ---------------------------------------------------------------------------
# A shed mate already released (RC9, IR42)
# ---------------------------------------------------------------------------
async def test_a_released_shed_mate_waits_for_the_unread_blood(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-82: load A was released on day 45. The blood of a doe of load B, in
    the shed with them from day 20, is unread: A's does and bucks are not bred
    while it is, nor while her case is open; free after her negative; after her
    positive only with their own negative 30 days after the last shared day."""
    w = await World.start(client, monkeypatch)
    first, (doe, buck) = await w.buy(2, "F", 24)
    await set_goat(buck, sex="M", retain_as_sire=True)
    w.at(20)
    second, (late, _mate) = await w.buy(2, "F", 24)
    w.batch, w.goats = first, [doe, buck]
    w.at(30)
    await w.visit()
    await _released(w, 45, doe, buck)
    assert doe in await _candidates(w, "doe") and buck in await _candidates(w, "buck")
    w.batch, w.goats = second, [late, _mate]
    w.at(49)
    seen = await w.visit(rbpt={late: None})

    async def both_refused(code: str = "GROUP_BRUCELLOSIS") -> None:
        assert doe not in await _candidates(w, "doe")
        assert buck not in await _candidates(w, "buck")
        for goat in (doe, buck):
            assert _why(await _move(w, goat)) == (409, code)
        await set_goat(doe, current_bucket="BREEDING")
        assert _why(await _service(w, doe, buck)) == (409, code)
        await set_goat(doe, current_bucket="FOUNDATION")

    await both_refused()
    read = await w.results(int(sample_of(seen, late, "SERUM")["id"]), [lab("RBPT", "NEGATIVE")])
    assert doe in await _candidates(w, "doe") and buck in await _candidates(w, "buck")
    await w.enter_again(read["sample"], lab("RBPT", "POSITIVE"))
    await both_refused()
    await w.confirm(late, "POSITIVE")
    await both_refused("BRUCELLOSIS_PENDING")
    for goat in (doe, buck):
        assert await _asked_in_the_herd(w, goat) == [(RETEST, 75)]
    w.at(75)
    await _herd_blood(w, doe, "NEGATIVE")
    assert doe in await _candidates(w, "doe")
    assert buck not in await _candidates(w, "buck")
    await _herd_blood(w, buck, "NEGATIVE")
    assert buck in await _candidates(w, "buck")


# ---------------------------------------------------------------------------
# A mating that already happened (ECm9)
# ---------------------------------------------------------------------------
async def test_a_mating_nobody_chose_is_recorded_by_the_owner_and_both_are_tested(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-98: a fattening male jumped the fence. The refusal says to test first
    and enter the service with its real date; the owner alone may record it
    now. No bar changes; the male's blood is asked at once, hers 30 days after
    the service."""
    w = await World.start(client, monkeypatch)
    batch, (male, _other) = await w.buy(2, "M", 16)
    await _released(w, 46, male, bucket="BREEDING")
    doe = await _herd_goat(w, "HOME-D", bucket="BREEDING")
    w.at(60)
    refused = await _service(w, doe, male)
    assert _why(refused) == (409, "SIRE_RBPT_REQUIRED")
    assert "entered afterwards with its real date" in refused.json()["detail"]
    manager = await worker_headers(client, w.headers, "MANAGER", "manager@farm.example")
    by_manager = await client.post(
        "/api/breeding",
        json={
            "doe_id": doe,
            "buck_id": male,
            "breeding_date": w.day.isoformat(),
            "already_happened": True,
        },
        headers=manager,
    )
    assert by_manager.status_code == 403, by_manager.text
    recorded = await _service(w, doe, male, already_happened=True)
    assert recorded.status_code == 201, recorded.text
    assert await w.bars(male) == [] and await w.bars(doe) == []
    await w.sweep(60)
    assert await _asked_in_the_herd(w, male) == [(RBPT, 60)]
    await w.sweep(90)
    assert await _asked_in_the_herd(w, doe) == [(RBPT, 90)]
    assert batch == w.batch


async def test_a_service_during_the_home_herds_test_is_entered_after_the_negative(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-98: a herd doe's blood of the home-herd test is at the laboratory
    during the joining season; once it is negative the service is accepted
    with the day it happened."""
    w = await World.start(client, monkeypatch)
    doe = await _herd_goat(w, "HOME-D", bucket="BREEDING")
    buck = await _herd_goat(w, "HOME-B", sex="M", bucket="BREEDING")
    _batch, (reactor, _mate) = await w.buy(2, "F", 24)
    w.at(30)
    await w.visit(rbpt={reactor: "POSITIVE"})
    await w.confirm(reactor, "POSITIVE")
    herd = await w.one("brucellosis_home_herd_test")
    taken = await w.samples(
        herd.id,
        [{"animal_id": goat, "kind": "SERUM", "tests": ["RBPT"]} for goat in (doe, buck)],
    )
    w.at(32)
    served_on = w.day.isoformat()
    refused = await _service(w, doe, buck)
    assert _why(refused) == (409, "BRUCELLOSIS_PENDING")
    assert "wait for its result" in refused.json()["detail"]
    w.at(35)
    for goat in (doe, buck):
        await w.results(int(sample_of(taken, goat, "SERUM")["id"]), [lab("RBPT", "NEGATIVE")])
    late = await client.post(
        "/api/breeding",
        json={"doe_id": doe, "buck_id": buck, "breeding_date": served_on},
        headers=w.headers,
    )
    assert late.status_code == 201, late.text


# ---------------------------------------------------------------------------
# A result corrected after she left (ECm13)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("gone", ["released", "died"])
async def test_a_result_corrected_after_she_left_asks_nothing_nobody_can_do(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    """P5-99: her smear, scraping, scan and dung PCR were negative in the
    shed; each is corrected after she left it. No treatment of hers is asked,
    and nothing at all of a dead goat (her mate, still in the shed they
    shared, is treated against her mange); for the released one her bar and her
    pregnancy follow the corrected results."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 24)
    check = await w.arrival([goat_row(doe, findings=["PALE", "ITCHY_CRUSTED"]), goat_row(mate)])
    smear = await w.sampled(
        "quarantine_blood_smear", doe, "BLOOD_SMEAR", lab("BLOOD_SMEAR", "NEGATIVE")
    )
    scraping = await w.sampled(
        "quarantine_skin_scraping", doe, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "NEGATIVE")
    )
    dung = await w.pool(johnes=True)
    for finding in check["findings"]:
        if finding["kind"] == "ITCHY_CRUSTED":
            await w.clear(int(finding["id"]), "Dry skin")
    w.at(30)
    visit = await w.visit(elisa={})
    if gone == "released":
        await _released(w, 46)
    else:
        w.at(46)
        await w.dies(doe)
    w.at(50)
    await w.enter_again(smear, lab("BLOOD_SMEAR", "POSITIVE"))
    await w.enter_again(scraping, lab("SKIN_SCRAPING", "POSITIVE"))
    await w.enter_again(sample_of(visit, doe, "PREGNANCY_SCAN"), pregnant(60))
    await w.enter_again(sample_of(dung, doe, "JOHNES_FAECES"), lab("JOHNES_PCR", "POSITIVE"))
    await w.sweep(51)
    treatments = [
        (str(task.title_key), listed_on(task), w.n(task.due_date))
        for task in await w.tasks()
        if "treatment" in str(task.title_key)
    ]
    assert treatments == ([] if gone == "released" else [("quarantine_skin_treatment", [mate], 1)])
    records = [row.outcome for row in await w.pregnancies(doe)]
    if gone == "died":
        assert [task for task in await w.tasks() if task.animal_id == doe] == []
        assert {key for key, _day in await w.asked_of(doe)} == {
            "johnes_report",
            "johnes_source_goats",
        }
        assert records in ([], ["UNASSESSED"])
        return
    assert await w.bars(doe) == ["JOHNES_POSITIVE"]
    assert records == ["CONFIRMED_PREGNANT"]
    for task in await w.tasks():
        if task.animal_id == doe and str(task.title_key).startswith("quarantine"):
            raise AssertionError(f"a duty of the shed for a goat of the herd: {task.title_key}")


# ---------------------------------------------------------------------------
# One rule: the per-goat answer and the list filters (IR30)
# ---------------------------------------------------------------------------
_STATES: tuple[str, ...] = (
    "clean",
    "never tested",
    "blood unread",
    "blood unreadable",
    "reactor",
    "confirmed",
    "dung unread",
    "dung frozen",
    "positive ELISA",
    "Johne's positive",
    "carrier",
    "meat only",
    "litter of a positive doe",
)


async def _lab_row(
    w: World,
    goat: int,
    kind: str,
    test: str,
    outcome: str | None,
    *,
    on: int = 30,
    frozen: bool = False,
) -> None:
    """A sample of that day with its result (None: at the laboratory)."""
    async with get_sessionmaker()() as db:
        farm = await db.get_one(Farm, w.farm_id)
        sample = AnimalTestSample(
            farm_id=w.farm_id,
            animal_id=goat,
            kind=kind,
            sampled_on=w.d(on),
            tests_requested=[test],
            stored_frozen=frozen,
            recorded_by_id=farm.owner_id,
        )
        db.add(sample)
        await db.flush()
        if outcome is not None:
            db.add(
                AnimalTestResult(
                    farm_id=w.farm_id,
                    sample_id=sample.id,
                    test=test,
                    result=outcome,
                    resulted_on=w.d(on),
                    recorded_by_id=farm.owner_id,
                )
            )
        await db.commit()


async def _put_in_state(w: World, goat: int, state: str) -> None:
    if state not in ("never tested", "blood unread", "blood unreadable", "reactor", "confirmed"):
        await _lab_row(w, goat, "SERUM", "RBPT", "NEGATIVE")
    bars = {
        "carrier": ("CCPP_CARRIER", True),
        "meat only": ("EGGS_AFTER_REDRENCH", False),
        "litter of a positive doe": ("MEAT_ONLY_LITTER", False),
    }
    if state == "blood unread":
        await _lab_row(w, goat, "SERUM", "RBPT", None)
    if state == "blood unreadable":
        await _lab_row(w, goat, "SERUM", "RBPT", "SAMPLE_FAILED")
    if state in ("reactor", "confirmed"):
        await _lab_row(w, goat, "SERUM", "RBPT", "POSITIVE")
    if state == "confirmed":
        await _lab_row(w, goat, "SERUM", "IELISA", "POSITIVE", on=31)
    if state in ("dung unread", "dung frozen"):
        await _lab_row(w, goat, "JOHNES_FAECES", "JOHNES_PCR", None, frozen=state == "dung frozen")
    if state == "positive ELISA":
        await _lab_row(w, goat, "SERUM", "JOHNES_ELISA", "POSITIVE", on=31)
    if state == "Johne's positive":
        await _lab_row(w, goat, "JOHNES_FAECES", "JOHNES_PCR", "POSITIVE")
    if state in bars:
        reason, slaughter = bars[state]
        async with get_sessionmaker()() as db:
            db.add(
                AnimalBreedingBar(
                    farm_id=w.farm_id,
                    animal_id=goat,
                    reason=reason,
                    slaughter_only=slaughter,
                    placed_on=w.d(30),
                )
            )
            await db.commit()


@pytest.mark.parametrize("beside_a_reactor", [False, True])
async def test_the_answer_for_one_goat_and_the_filter_of_the_lists_agree(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, beside_a_reactor: bool
) -> None:
    """P5-63: a doe and a buck in each state, in every pen: what refuses her
    alone is what leaves her off the breeding lists, and a sale the app
    refuses is one it never suggests."""
    from app.models.quarantine_results import MEAT_ONLY_BARS
    from app.services import exits

    w = await World.start(client, monkeypatch)
    states = [
        state
        for state in _STATES
        if beside_a_reactor or state not in ("reactor", "confirmed", "blood unread")
    ]
    goats: dict[int, tuple[str, str]] = {}
    for sex in ("F", "M"):
        _batch, bought = await w.buy(len(states), sex, 24)
        for goat, state in zip(bought, states, strict=True):
            goats[goat] = (sex, state)
    w.at(40)
    for goat, (_sex, state) in goats.items():
        await _put_in_state(w, goat, state)
    for sex in ("F", "M"):
        goats[await _herd_goat(w, f"HOME-{sex}", sex=sex)] = (sex, "home-bred")
    await _weighs(w, *goats)
    await w.sweep(40)
    pens = {"F": ("FOUNDATION", "BREEDING", "RESTING"), "M": ("MALE_KIDS", "BREEDING")}
    refused: dict[int, str] = {}
    for place in range(3):
        for goat, (sex, _state) in goats.items():
            await set_goat(goat, current_bucket=pens[sex][min(place, len(pens[sex]) - 1)])
        await w.sweep(41 + place)
        async with get_sessionmaker()() as db:
            herd = list(
                (await db.execute(select(Animal).where(Animal.id.in_(list(goats))))).scalars()
            )
            alone = await exits.breeding_problems(db, w.farm_id, herd)
            shed = await exits.breeding_exposed(db, w.farm_id)
            listed = set(
                (
                    await db.execute(
                        select(Animal.id).where(
                            Animal.farm_id == w.farm_id, exits.may_breed_clause(shed)
                        )
                    )
                ).scalars()
            )
        assert {goat: goat not in alone for goat in goats} == {
            goat: goat in listed for goat in goats
        }
        refused = alone
    expected = {
        "clean": None,
        "never tested": "SIRE_RBPT_REQUIRED",
        "blood unread": "BRUCELLOSIS_PENDING",
        "blood unreadable": "BRUCELLOSIS_PENDING",
        "reactor": "INVESTIGATION_OPEN",
        "confirmed": "BRUCELLOSIS_POSITIVE",
        "dung unread": "JOHNES_PENDING",
        "dung frozen": None,
        "positive ELISA": "JOHNES_PENDING",
        "Johne's positive": "JOHNES_POSITIVE",
        "carrier": "CCPP_CARRIER",
        "meat only": "EGGS_AFTER_REDRENCH",
        "litter of a positive doe": "MEAT_ONLY_LITTER",
        "home-bred": None,
    }
    for goat, (sex, state) in goats.items():
        answer = refused.get(goat)
        wanted = expected[state]
        if state == "blood unreadable" and sex == "M":
            # Nobody keeps him for breeding: his blood is not asked again.
            wanted = "SIRE_RBPT_REQUIRED"
        if beside_a_reactor and state not in ("home-bred", "reactor", "confirmed"):
            assert answer in {wanted, "GROUP_BRUCELLOSIS"} - {None}, (state, answer)
        else:
            assert answer == wanted, (state, answer)
    async with get_sessionmaker()() as db:
        never_live = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == w.farm_id,
                        exits.live_sale_refused_clause(Animal.id, Animal.farm_id),
                    )
                )
            ).scalars()
        )
    for goat, (_sex, state) in goats.items():
        sold = await w.exit(goat, {"new_status": "SOLD", "sale_price": 6000})
        never = (
            sold.status_code == 409
            and sold.json()["reason"] == "SLAUGHTER_ONLY"
            # A meat-only goat is sold for meat with the vet's certificate.
            and sold.json()["params"]["bar"] not in MEAT_ONLY_BARS
        )
        assert (goat in never_live) == never, (state, sold.text)
