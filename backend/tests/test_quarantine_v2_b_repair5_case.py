"""quarantine-v2 round B, repair 5: brucellosis and Johne's (R39-R45, OD-19).

Each goat's case, her shed mates' retest, the home herd's one test and the
Johne's pair follow the live laboratory evidence: a result that is missing,
unreadable or taken back answers nothing (IR27), a confirmed positive stays one
(IR28), and everyone who shared the shed with her is bled again (IR29).
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal
from app.services.exits import breeding_problem
from app.utils import add_months

from .quarantine_v2_b_helpers import goat_row, lab, sample_of, task_by_id
from .quarantine_v2_b_world import BOUGHT, POOL_OK, World, pregnant, purge
from .quarantine_v2_helpers import listed_on
from .test_breeding_extended import worker_headers
from .type_helpers import JsonObject

RBPT = "quarantine_brucellosis_rbpt"
CONFIRM = "quarantine_brucellosis_confirm"
RECONFIRM = "quarantine_brucellosis_reconfirm"
RETEST = "quarantine_brucellosis_retest"
RESAMPLE = "quarantine_resample"
HERD = "herd_test_sample"
HOME_HERD = "brucellosis_home_herd_test"
DVO_REPORT = "brucellosis_dvo_report"
JOHNES = "quarantine_johnes_retest"
JOHNES_DUTIES = ("johnes_report", "johnes_segregate", "johnes_source_goats")
CASE_ASKS = (RBPT, CONFIRM, RECONFIRM, RESAMPLE)


def rbpt(outcome: str, **extra: object) -> JsonObject:
    return lab("RBPT", outcome, **extra)


async def _suspect(w: World) -> tuple[int, int]:
    """Two bucks bought for breeding, one with a swollen testicle."""
    _batch, (g1, g2) = await w.buy(purpose="BREEDING_SIRE")
    await w.arrival([goat_row(g1, findings=["ORCHITIS"]), goat_row(g2)])
    return g1, g2


async def _reactor(w: World, count: int = 2) -> tuple[list[int], JsonObject]:
    """Does; the first one's day-30 RBPT is positive."""
    _batch, goats = await w.buy(count, "F", 24)
    w.at(30)
    return goats, await w.visit(rbpt={goats[0]: "POSITIVE"})


async def _herd_goat(
    w: World, tag: str, *, sex: str = "F", months: int = 24, bucket: str = "FOUNDATION"
) -> int:
    """A goat born on the farm."""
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
        return int(goat.id)


# ---------------------------------------------------------------------------
# One ask at a time (V10, RC12, B9, B11, F6, F7)
# ---------------------------------------------------------------------------
async def test_a_suspects_first_blood_typed_again_leaves_one_ask(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-56 (V10): the laboratory number put right asks nothing new."""
    w = await World.start(client, monkeypatch)
    g1, _g2 = await _suspect(w)
    taken = await w.sampled(RBPT, g1, "SERUM", rbpt("NEGATIVE"))
    w.at(5)
    await w.enter_again(taken, rbpt("NEGATIVE", lab_reference="B-2"))
    assert await w.asked(*CASE_ASKS) == [(RBPT, 31)]


async def test_a_suspect_who_reacts_after_all_is_asked_the_confirmation_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-50 (RC12): the RBPT ask of day 31 goes when the case asks the iELISA."""
    w = await World.start(client, monkeypatch)
    g1, _g2 = await _suspect(w)
    taken = await w.sampled(RBPT, g1, "SERUM", rbpt("NEGATIVE"))
    await w.enter_again(taken, rbpt("POSITIVE"))
    assert await w.asked(*CASE_ASKS) == [(CONFIRM, 1)]


async def test_a_no_sample_row_taken_back_asks_nothing_once_she_is_bled(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-24, P5-56 (V10): 'no sample' ticked for the wrong goat."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(2, "F", 20)
    w.at(30)
    duty = await w.one("quarantine_vet_visit")
    wrong = await w.samples(
        duty.id,
        [{"animal_id": g1, "kind": "SERUM", "no_sample_reason": "Not caught"}],
        sexes_apart=True,
    )
    await w.void_sample(int(wrong["samples"][0]["id"]), "It was the other goat")
    await w.visit()
    assert await w.asked(RESAMPLE, RBPT) == []


async def test_a_reactor_corrected_to_negative_is_asked_no_confirmation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-50, P5-56 (V10): the put-off confirmation goes with its reason, and
    the release waits for nothing."""
    w = await World.start(client, monkeypatch)
    (g1, _g2), seen = await _reactor(w)
    await w.no_sample(CONFIRM, g1, "SERUM", "Vein not found")
    await w.enter_again(sample_of(seen, g1, "SERUM"), rbpt("NEGATIVE"))
    assert await w.asked(*CASE_ASKS) == []
    w.at(45)
    await w.rest_done()
    released = await w.release()
    assert released.status_code == 200, released.text


async def test_a_missed_confirmation_is_asked_again_the_next_day_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-24 (IR27): the case's own ask, not a second 'sample again'."""
    w = await World.start(client, monkeypatch)
    (g1, _g2), _seen = await _reactor(w)
    await w.no_sample(CONFIRM, g1, "SERUM", "Vein not found")
    await w.sweep(31)
    assert await w.asked(*CASE_ASKS) == [(CONFIRM, 31)]
    await w.no_sample(CONFIRM, g1, "SERUM", "Vein not found again")
    await w.sweep(33)
    assert await w.asked(*CASE_ASKS) == [(CONFIRM, 32)]


async def test_a_doeling_with_no_blood_taken_is_asked_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-24 (F7): the re-sample stands for the visit's ask; the day-30 rule
    for goats that joined later asks nothing beside it."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy(2, "F", 24)
    w.at(30)
    duty = await w.one("quarantine_vet_visit")
    scan = lab("PREGNANCY_SCAN", "OPEN", scan_route="TRANSRECTAL")
    await w.samples(
        duty.id,
        [
            {"animal_id": g1, "kind": "SERUM", "no_sample_reason": "Vein not found"},
            {"animal_id": g1, "kind": "PREGNANCY_SCAN", "results": [scan]},
            {"animal_id": g2, "kind": "SERUM", "results": [rbpt("NEGATIVE")]},
            {"animal_id": g2, "kind": "PREGNANCY_SCAN", "results": [scan]},
        ],
        sexes_apart=True,
    )
    await w.sweep(31)
    assert await w.asked(RESAMPLE, RBPT) == [(RESAMPLE, 31)]


async def test_a_doeling_who_turned_six_months_and_was_missed_is_asked_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-24 (F7): she turns 6 months after the visit; her blood of day 39 is
    not taken: one ask on day 40, not two."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(2, "F", 24)
    async with get_sessionmaker()() as db:
        young = await db.get_one(Animal, g1)
        young.estimated_dob = w.d(36) - timedelta(days=184)
        young.own_age_recorded_on = BOUGHT
        await db.commit()
    w.at(30)
    duty = await w.one("quarantine_vet_visit")
    asked = {row["animal_id"] for row in (await w.page(duty.id))["asks"] if row["kind"] == "SERUM"}
    assert g1 not in asked
    await w.rest_done()
    await w.sweep(37)
    ask = await w.one(RBPT, goat=g1)
    assert w.n(ask.due_date) == 39
    w.at(39)
    await w.no_sample(RBPT, g1, "SERUM", "Not caught")
    await w.sweep(39)
    assert await w.asked(RBPT, RESAMPLE) == [(RESAMPLE, 40)]


@pytest.mark.parametrize(
    ("cft", "asked"),
    [("SAMPLE_FAILED", (RECONFIRM, 60)), ("INCONCLUSIVE", (CONFIRM, 31))],
)
async def test_what_a_cft_says_beside_a_negative_ielisa(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, cft: str, asked: tuple[str, int]
) -> None:
    """P5-23 (F6, IR27): an unreadable CFT is no result (WOAH 3.1.4: the test
    needs its anti-complementary control), so the negative iELISA counts as the
    first of the two; an inconclusive one is a result, and starts the pair
    again."""
    w = await World.start(client, monkeypatch)
    (g1, _g2), _seen = await _reactor(w)
    await w.sampled(CONFIRM, g1, "SERUM", lab("IELISA", "NEGATIVE"), lab("CFT", cft))
    assert await w.asked(*CASE_ASKS) == [asked]


async def test_a_confirmation_the_laboratory_could_not_read_is_asked_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-23 (IR27): both tests failed: neither a negative nor a positive."""
    w = await World.start(client, monkeypatch)
    (g1, _g2), _seen = await _reactor(w)
    failed = (lab("IELISA", "SAMPLE_FAILED"), lab("CFT", "SAMPLE_FAILED"))
    await w.sampled(CONFIRM, g1, "SERUM", *failed)
    assert await w.asked(*CASE_ASKS) == [(CONFIRM, 31)]
    assert await w.cases(g1) == [("RBPT_REACTOR", "OPEN")]


async def test_un_keeping_a_buck_drops_his_tests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-50 (B11, EC17): his blood test and his dung sample, also after a 'no
    sample today'."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(age=14)
    keep = await client.patch(
        f"/api/animals/{g1}", json={"retain_as_sire": True}, headers=w.headers
    )
    assert keep.status_code == 200, keep.text
    w.at(30)
    await w.no_sample(RBPT, g1, "SERUM")
    assert await w.asked(RBPT, RESAMPLE) == [(RESAMPLE, 31)]
    keep = await client.patch(
        f"/api/animals/{g1}", json={"retain_as_sire": False}, headers=w.headers
    )
    assert keep.status_code == 200, keep.text
    assert await w.asked(RBPT, RESAMPLE, JOHNES) == []


# ---------------------------------------------------------------------------
# A confirmed positive stays one (B9, IR28, V12)
# ---------------------------------------------------------------------------
async def test_a_confirmed_positive_is_never_bled_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-49 (B9, IR28): confirmed on day 1, she is on no later form, and a
    negative typed for her later changes nothing."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3) = await w.buy(3, purpose="BREEDING_SIRE")
    await w.arrival([goat_row(g1, findings=["ORCHITIS"]), goat_row(g2), goat_row(g3)])
    await w.sampled(RBPT, g1, "SERUM", rbpt("POSITIVE"))
    await w.confirm(g1, "POSITIVE")
    w.at(30)
    visit = await w.one("quarantine_vet_visit")
    assert sorted({row["animal_id"] for row in (await w.page(visit.id))["asks"]}) == [g2, g3]
    assert await w.cases(g1) == [("ORCHITIS", "POSITIVE")]
    assert await w.bars(g1) == ["BRUCELLOSIS_POSITIVE"]
    assert len(await w.tasks(DVO_REPORT)) == 1
    assert await w.asked(*CASE_ASKS, RETEST) == []


async def test_a_true_positive_after_a_corrected_one_is_reported(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-58 (V12): the report done for a mistyped iELISA stands for that
    sample; a new positive sample asks its own, and the same sample typed
    again asks none."""
    w = await World.start(client, monkeypatch)
    (g1, _g2), _seen = await _reactor(w)
    first = await w.confirm(g1, "POSITIVE")
    await w.finish(DVO_REPORT)
    w.at(33)
    await w.enter_again(first, lab("IELISA", "NEGATIVE"))
    w.at(61)
    second = await w.confirm(g1, "POSITIVE", key="reconfirm")
    await w.finish(DVO_REPORT)
    await w.enter_again(second, lab("IELISA", "POSITIVE", lab_reference="E-9"))
    assert await w.tasks(DVO_REPORT) == []


# ---------------------------------------------------------------------------
# Her shed mates (F2, V3, V11, B1, IR29)
# ---------------------------------------------------------------------------
async def test_a_suspects_retest_survives_another_goats_correction(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-38 (S1, V2): she died on day 3; the check is corrected without her."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3) = await w.buy(3, purpose="BREEDING_SIRE")
    rows = [goat_row(g1, findings=["ORCHITIS"]), goat_row(g2), goat_row(g3)]
    check = await w.arrival(rows)
    w.at(3)
    await w.dies(g1)
    await w.void_check(check, "The second goat's weight was mistyped")
    await w.arrival(rows[1:], on=BOUGHT)
    await w.sweep(33)
    retest = await w.one(RETEST)
    assert (listed_on(retest), w.n(retest.due_date)) == ([g2, g3], 33)


async def test_a_half_done_retest_names_only_the_goat_not_bled(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-57 (V11): the reactor's result typed again starts nothing over."""
    w = await World.start(client, monkeypatch)
    (g1, g2, g3), seen = await _reactor(w, 3)
    w.at(32)
    await w.dies(g1)
    w.at(62)
    retest = await w.one(RETEST)
    await w.samples(retest.id, [{"animal_id": g2, "kind": "SERUM"}])
    await w.enter_again(sample_of(seen, g1, "SERUM"), rbpt("POSITIVE", lab_reference="B-7"))
    asks = [
        ask["animal_id"]
        for task in await w.tasks(RETEST)
        for ask in (await w.page(task.id))["open_asks"]
    ]
    assert asks == [g3]


async def test_a_retest_whose_cause_was_corrected_closes_naming_who_was_bled(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-77 (RC4): the dead goat was no reactor: the open retest closes as
    done, naming the one goat it bled."""
    w = await World.start(client, monkeypatch)
    (g1, g2, _g3, _g4), seen = await _reactor(w, 4)
    w.at(32)
    await w.dies(g1)
    w.at(62)
    retest = await w.one(RETEST)
    await w.samples(retest.id, [{"animal_id": g2, "kind": "SERUM"}])
    await w.enter_again(sample_of(seen, g1, "SERUM"), rbpt("NEGATIVE"))
    closed = await task_by_id(retest.id)
    assert (closed.status, listed_on(closed)) == ("DONE", [g2])


async def test_a_dead_goats_blood_at_the_laboratory_holds_the_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-19 (F2): refused naming her; free once she is negative."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(2, "F", 24)
    w.at(30)
    seen = await w.visit(rbpt={g1: None})
    w.at(40)
    await w.dies(g1)
    w.at(45)
    await w.rest_done()
    held = await w.release()
    tag = (await w.goat(g1)).tag_number
    assert held.status_code == 409 and tag in held.text and "brucellosis" in held.text
    await w.results(int(sample_of(seen, g1, "SERUM")["id"]), [rbpt("NEGATIVE")])
    await w.rest_done()
    released = await w.release()
    assert released.status_code == 200, released.text


async def test_a_late_positive_of_a_dead_goat_reaches_every_released_shed_mate(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-19 (V3, EC11, IR29): bought on another day or released since, each
    goat of the cohort that shared the shed with her is bled 30 or more days
    after the last shared day."""
    w = await World.start(client, monkeypatch)
    first, (g1, g2) = await w.buy(2, "F", 24)
    w.at(9)
    second, others = await w.buy(2, "F", 24)
    w.batch, w.goats = first, [g1, g2]
    w.at(30)
    seen = await w.visit(rbpt={g1: None})
    w.at(40)
    await w.dies(g1)
    first_read = await w.results(int(sample_of(seen, g1, "SERUM")["id"]), [rbpt("NEGATIVE")])
    for number, batch in ((45, first), (53, second)):
        w.at(number)
        w.batch = batch
        await w.rest_done()
        released = await w.release()
        assert released.status_code == 200, released.text
    w.at(60)
    await w.enter_again(first_read["sample"], rbpt("POSITIVE"))
    await w.sweep(83)
    asked = {
        task.animal_id: w.n(task.due_date)
        for task in await w.tasks(HERD)
        if (task.title_args or {}).get("ask_key") == RETEST
    }
    assert set(asked) == {g2, *others}
    assert all(day is not None and day >= 70 for day in asked.values()), asked


@pytest.mark.parametrize(("second_on", "still_owed"), [(63, False), (60, True)])
async def test_a_reactors_own_negative_ielisa_answers_her_cohort_retest_from_its_day_on(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    second_on: int,
    still_owed: bool,
) -> None:
    """P5-86 (RCm2): a goat dies on day 32 with her case open, so her mates are
    bled again from day 62. A mate who reacted too is cleared by two negative
    iELISAs: the second on day 63 answers that retest, one on day 60 does
    not."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3) = await w.buy(3, "F", 24)
    w.at(30)
    await w.visit(rbpt={g1: "POSITIVE", g2: "POSITIVE"})
    await w.confirm(g2, "NEGATIVE")
    w.at(32)
    await w.dies(g1)
    w.at(second_on)
    await w.confirm(g2, "NEGATIVE", key="reconfirm")
    assert await w.cases(g2) == [("RBPT_REACTOR", "NEGATIVE")]
    await w.sweep(64)
    named = sorted(goat for task in await w.tasks(RETEST) for goat in listed_on(task))
    assert named == ([g2, g3] if still_owed else [g3])


async def test_a_confirmed_goats_report_and_herd_test_outlast_her_and_every_write(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR22, IR28: she died on day 33. Weeks later a write about other goats,
    and more than a year later the sweep, leave the report nobody sent and the
    half-done test of the home herd as they are."""
    w = await World.start(client, monkeypatch)
    doe, _other = await _herd_goat(w, "HD-1"), await _herd_goat(w, "HD-2")
    (g1, _g2), _seen = await _reactor(w)
    await w.confirm(g1, "POSITIVE")
    duty, report = await w.one(HOME_HERD), await w.one(DVO_REPORT)
    await w.samples(duty.id, [{"animal_id": doe, "kind": "SERUM", "results": [rbpt("NEGATIVE")]}])
    w.at(33)
    await w.dies(g1)
    for number in (70, 470):
        w.at(number)
        await w.buy(1)
        await w.sweep(number)
        assert [task.id for task in await w.tasks(DVO_REPORT)] == [report.id], number
        assert [task.id for task in await w.tasks(HOME_HERD)] == [duty.id], number


@pytest.mark.parametrize("released", [True, False])
async def test_a_doeling_born_beside_a_confirmed_goat_is_bled_at_six_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, released: bool
) -> None:
    """IR29, IR42: too young on the day her dam is bled again, and no purchase
    asks her first test; she may not be bred without it, so she is asked it the
    day she is 6 months old, on a duty of her own, in the herd or still in the
    shed. Her sale waits for it, and a negative frees her."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, dam) = await w.buy(2, "F", 24)
    await w.seller_says(dam, 130)
    w.at(20)
    (kid,) = await w.kids(dam, "F")
    w.at(30)
    await w.visit(rbpt={g1: "POSITIVE"})
    await w.confirm(g1, "POSITIVE")
    w.at(32)
    await w.dies(g1)
    await w.sweep(62)
    retest = await w.one(RETEST)
    assert listed_on(retest) == [dam]
    await w.samples(retest.id, [{"animal_id": dam, "kind": "SERUM", "results": [rbpt("NEGATIVE")]}])
    if released:
        await w.rest_done()
        out = await w.release()
        assert out.status_code == 200, out.text
    old_enough = add_months(w.d(20), 6)
    await w.sweep((old_enough - BOUGHT).days)
    assert await w.asked_of(kid, HERD) == []
    w.at((old_enough - BOUGHT).days + 1)
    await w.sweep()
    asked = await w.one(HERD, goat=kid)
    assert (asked.due_date, (asked.title_args or {})["ask_key"]) == (old_enough, RETEST)
    async with get_sessionmaker()() as db:
        assert await breeding_problem(db, await db.get_one(Animal, kid)) == "BRUCELLOSIS_PENDING"
    sold = await w.exit(kid, {"new_status": "SOLD", "sale_price": 6000})
    assert sold.status_code == 409, sold.text
    await w.samples(asked.id, [{"animal_id": kid, "kind": "SERUM", "results": [rbpt("NEGATIVE")]}])
    await w.sweep()
    assert await w.asked_of(kid, HERD) == []
    async with get_sessionmaker()() as db:
        assert await breeding_problem(db, await db.get_one(Animal, kid)) is None


# ---------------------------------------------------------------------------
# A reactor beside a goat the laboratory confirmed (RR5)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("confirmed_first", [True, False])
async def test_a_reactor_beside_a_laboratory_confirmed_goat_is_not_cleared(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, confirmed_first: bool
) -> None:
    """P5-100 (WOAH Manual 3.1.4, Table 1 note (c)): in an infected flock any
    reactor is taken as infected. Two negative iELISAs do not clear her,
    whichever result came first; once the confirmed goat's result is voided
    they do."""
    w = await World.start(client, monkeypatch)
    _batch, (a, b) = await w.buy(2, "F", 24)
    w.at(30)
    await w.visit(rbpt={a: "POSITIVE", b: "POSITIVE"})
    sure: JsonObject = {}
    if confirmed_first:
        sure = await w.confirm(a, "POSITIVE")
    await w.confirm(b, "NEGATIVE")
    w.at(61)
    await w.confirm(b, "NEGATIVE", key="reconfirm")
    if not confirmed_first:
        assert await w.cases(b) == [("RBPT_REACTOR", "NEGATIVE")]
        sure = await w.confirm(a, "POSITIVE")
    assert await w.cases(b) == [("RBPT_REACTOR", "POSITIVE")]
    assert await w.bars(b) == ["BRUCELLOSIS_POSITIVE"]
    await w.void_result(int(sure["results"][0]["id"]))
    assert await w.cases(b) == [("RBPT_REACTOR", "NEGATIVE")]
    assert await w.bars(b) == []


async def test_a_reactor_beside_a_mere_reactor_is_cleared_as_the_register_says(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-100 (R40): the rule never spreads from reactor to reactor."""
    w = await World.start(client, monkeypatch)
    _batch, (a, b) = await w.buy(2, "F", 24)
    w.at(30)
    await w.visit(rbpt={a: "POSITIVE", b: "POSITIVE"})
    await w.confirm(b, "NEGATIVE")
    w.at(61)
    await w.confirm(b, "NEGATIVE", key="reconfirm")
    assert await w.cases(a) == [("RBPT_REACTOR", "OPEN")]
    assert await w.cases(b) == [("RBPT_REACTOR", "NEGATIVE")]


# ---------------------------------------------------------------------------
# The home herd's one test (F3, B8, EC12)
# ---------------------------------------------------------------------------
async def test_the_home_herds_test_lists_the_herd_and_takes_its_blood(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-20 (F3, B8): females of 6 months or more and breeding males in the
    herd pens; saved in parts; a herd doe's own positive opens her case; the
    missed goat is asked on her own duty; no bare Done."""
    w = await World.start(client, monkeypatch)
    doe = await _herd_goat(w, "HD-1")
    other = await _herd_goat(w, "HD-2")
    young = await _herd_goat(w, "HD-3", months=3)
    fattening = await _herd_goat(w, "HM-1", sex="M", bucket="MALE_KIDS")
    sire = await _herd_goat(w, "HB-1", sex="M", bucket="BREEDING")
    (g1, g2), _seen = await _reactor(w)
    await w.confirm(g1, "POSITIVE")
    duty = await w.one(HOME_HERD)
    asks = [row["animal_id"] for row in (await w.page(duty.id))["asks"]]
    assert sorted(asks) == sorted([doe, other, sire])
    assert not {young, fattening, g1, g2} & set(asks)
    refused = await w.done(duty.id)
    assert refused.status_code == 409, refused.text
    half = await w.samples(
        duty.id, [{"animal_id": doe, "kind": "SERUM", "results": [rbpt("POSITIVE")]}]
    )
    assert half["task_status"] == "PENDING"
    assert await w.cases(doe) == [("RBPT_REACTOR", "OPEN")]
    sold = await w.exit(doe, {"new_status": "SOLD", "sale_price": 9000})
    assert sold.status_code == 409, sold.text
    rest = await w.samples(
        duty.id,
        [
            {"animal_id": other, "kind": "SERUM", "no_sample_reason": "Not caught"},
            {"animal_id": sire, "kind": "SERUM", "results": [rbpt("NEGATIVE")]},
        ],
    )
    assert rest["task_status"] == "DONE"
    again = [task for task in await w.tasks(HERD) if task.animal_id == other]
    assert [w.n(task.due_date) for task in again] == [31]


async def test_a_doe_that_just_kidded_gives_her_blood_from_day_30(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-20 (WOAH Code 8.4.10: females at least 30 days after they gave
    birth)."""
    from app.models import BreedingRecord, KiddingRecord

    w = await World.start(client, monkeypatch)
    fresh, plain = await _herd_goat(w, "HD-1"), await _herd_goat(w, "HD-2")
    async with get_sessionmaker()() as db:
        service = BreedingRecord(
            farm_id=w.farm_id,
            doe_id=fresh,
            breeding_date=w.d(20) - timedelta(days=150),
            method="NATURAL",
            service_origin="EXTERNAL",
            service_date_estimated=True,
            external_sire_note="Neighbour's buck",
            outcome="CONFIRMED_PREGNANT",
            pregnant=True,
            ultrasound_done=True,
            ultrasound_date=w.d(20) - timedelta(days=100),
            ultrasound_result_date=w.d(20) - timedelta(days=100),
            expected_kidding_date=w.d(20),
        )
        db.add(service)
        await db.flush()
        db.add(
            KiddingRecord(
                farm_id=w.farm_id, breeding_record_id=service.id, doe_id=fresh, date=w.d(20)
            )
        )
        await db.commit()
    (g1, _g2), _seen = await _reactor(w)
    await w.confirm(g1, "POSITIVE")
    duty = await w.one(HOME_HERD)
    assert [row["animal_id"] for row in (await w.page(duty.id))["asks"]] == [plain]
    own = [task for task in await w.tasks(HERD) if task.animal_id == fresh]
    assert [w.n(task.due_date) for task in own] == [50]


async def test_a_shed_mate_that_just_kidded_is_asked_her_retest_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40 (3) and (4): both were released on day 45 and she kidded on day 62. On
    day 70 the blood of the doe she shared the shed with is read again, and
    confirmed. She owes that retest; the home herd's test, which would wait for
    day 92, asks her nothing beside it, not even until the next sweep."""
    w = await World.start(client, monkeypatch)
    _batch, (sick, doe) = await w.buy(2, "F", 24)
    await w.seller_says(doe, 90)
    w.at(30)
    seen = await w.visit(scans={doe: pregnant(119, 1)})
    await w.rest_done()
    w.at(45)
    released = await w.release()
    assert released.status_code == 200, released.text
    w.at(62)
    await w.kids(doe, "F")
    w.at(70)
    await w.enter_again(sample_of(seen, sick, "SERUM"), rbpt("POSITIVE"))
    await w.sampled(HERD, sick, "SERUM", lab("IELISA", "POSITIVE"))
    for _again in range(2):
        hers = [task for task in await w.tasks(HERD, status=None) if task.animal_id == doe]
        assert [(task.title_args or {})["ask_key"] for task in hers] == [RETEST]
        await w.sweep()


async def test_one_round_of_the_home_herd_answers_every_positive_near_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-93 (EC12, R40 (3)): a second positive read while the duty is open, or
    sampled within 30 days of the round, asks no new one; one sampled later
    does."""
    w = await World.start(client, monkeypatch)
    doe = await _herd_goat(w, "HD-1")
    _batch, (a, b, c, _d) = await w.buy(4, "F", 24)
    w.at(30)
    await w.visit(rbpt={a: "POSITIVE", b: "POSITIVE"})
    await w.confirm(a, "POSITIVE")
    w.at(32)
    await w.confirm(b, "POSITIVE")
    duty = await w.one(HOME_HERD)
    assert sorted((duty.title_args or {})["sources"]) == sorted([f"case:{a}", f"case:{b}"])
    await w.samples(duty.id, [{"animal_id": doe, "kind": "SERUM", "results": [rbpt("NEGATIVE")]}])
    await w.sweep(33)
    assert await w.tasks(HOME_HERD) == []
    for goat in (a, b):
        gone = await w.exit(
            goat,
            {
                "new_status": "DEAD",
                "mortality_cause_code": "PUT_DOWN",
                "removal_reference": "Vet order 4",
            },
        )
        assert gone.status_code == 200, gone.text
    w.at(63)
    retest = await w.one(RETEST)
    await w.samples(retest.id, [{"animal_id": c, "kind": "SERUM", "results": [rbpt("POSITIVE")]}])
    await w.confirm(c, "POSITIVE")
    assert len(await w.tasks(HOME_HERD)) == 1


async def test_a_farm_with_no_goat_to_bleed_is_left_no_home_herd_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-93 (EC12): the first batch's positive on a new farm: the next sweep
    closes the duty with its reason, once."""
    w = await World.start(client, monkeypatch)
    (g1, _g2), _seen = await _reactor(w)
    await w.confirm(g1, "POSITIVE")
    for number in (30, 31, 32):
        await w.sweep(number)
        assert await w.tasks(HOME_HERD) == []
    closed = await w.tasks(HOME_HERD, status=None)
    assert [(task.status, task.skip_reason) for task in closed] == [
        ("SKIPPED", "No goat of the home herd is left to test")
    ]


async def test_the_herds_test_ends_with_the_last_goat_it_could_bleed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40 (3): the only goats of the farm are the positive doe and a fattening
    male. When she dies nobody is left to bleed, and a farm that empties is swept
    no more: her death closes the duty nobody may skip."""
    w = await World.start(client, monkeypatch)
    await _herd_goat(w, "HM-1", sex="M", bucket="MALE_KIDS")
    _batch, (doe,) = await w.buy(1, "F", 24)
    w.at(30)
    await w.visit(rbpt={doe: "POSITIVE"})
    await w.confirm(doe, "POSITIVE")
    duty = await w.one(HOME_HERD)
    w.at(31)
    await w.dies(doe)
    closed = await task_by_id(duty.id)
    assert (closed.status, closed.skipped_by_id) == ("SKIPPED", None)
    await w.sweep(32)
    assert await w.tasks(HOME_HERD) == []


async def test_the_count_that_makes_a_buck_meat_only_ends_his_blood_test_at_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R35, R44: kept for breeding on day 30, he owes his blood test. The count
    after his re-drench finds eggs: he is meat only, and from that very result on
    his blood is not asked. The count taken back, it is asked again at once."""
    w = await World.start(client, monkeypatch)
    _batch, (buck, mate) = await w.buy(age=16)
    shelf = await w.shelf()
    w.at(4)
    await w.drench(shelf.four)
    w.at(18)
    await w.counted({buck: 400, mate: 0})
    await w.sweep(25)
    await w.drench(shelf.four, "quarantine_redrench")
    w.at(30)
    keep = await client.patch(
        f"/api/animals/{buck}", json={"retain_as_sire": True}, headers=w.headers
    )
    assert keep.status_code == 200, keep.text
    assert await w.asked_of(buck, RBPT) == [(RBPT, 30)]
    await w.sweep(39)
    pots = await w.counted({buck: 400, mate: 0}, "quarantine_redrench_counts")
    assert await w.bars(buck) == ["EGGS_AFTER_REDRENCH"]
    assert await w.asked_of(buck, RBPT) == []
    (eggs,) = sample_of(pots, buck, "FEC")["results"]
    await w.void_result(int(eggs["id"]))
    assert await w.bars(buck) == []
    assert len(await w.asked_of(buck, RBPT)) == 1


# ---------------------------------------------------------------------------
# Johne's (V9, VR12, B12, RR8)
# ---------------------------------------------------------------------------
async def _johnes_read(w: World) -> tuple[int, int, JsonObject]:
    """Both does' day-1 dung PCR negative; the first one's day-30 ELISA is
    positive. (her, her mate, the day-1 samples)."""
    _batch, (g1, g2) = await w.buy(2, "F", 24)
    day_1 = await w.pool(POOL_OK, johnes=True)
    w.at(30)
    await w.visit(elisa={g1: "POSITIVE"})
    return g1, g2, day_1


async def _pair(w: World, goat: int, pcr: str, elisa: str) -> None:
    duty = await w.one(JOHNES, goat=goat)
    await w.samples(
        duty.id,
        [
            {
                "animal_id": goat,
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", pcr)],
            },
            {
                "animal_id": goat,
                "kind": "SERUM",
                "tests": ["JOHNES_ELISA"],
                "results": [lab("JOHNES_ELISA", elisa)],
            },
        ],
    )


async def test_a_pcr_typed_again_leaves_one_johnes_pair(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-55 (V9): her positive ELISA asks one pair, however often the day-1
    result is put right."""
    w = await World.start(client, monkeypatch)
    g1, _g2, day_1 = await _johnes_read(w)
    pcr = lab("JOHNES_PCR", "NEGATIVE", lab_reference="P-21")
    await w.enter_again(sample_of(day_1, g1, "JOHNES_FAECES"), pcr)
    assert await w.asked(JOHNES) == [(JOHNES, 30)]


async def test_the_pairs_own_positive_elisa_makes_a_reactor_and_asks_no_more(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-55 (VR12; OD-19 part 3): an ELISA positive again beside a negative
    PCR is an unconfirmed reactor, never a third pair."""
    w = await World.start(client, monkeypatch)
    g1, _g2, _day_1 = await _johnes_read(w)
    await _pair(w, g1, "NEGATIVE", "POSITIVE")
    await w.sweep(40)
    assert await w.bars(g1) == ["JOHNES_REACTOR"]
    assert await w.asked(JOHNES, RESAMPLE) == []


async def test_a_half_done_pair_asks_the_blood_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-77 (RC4): the dung saved on day 31 stays on the same duty, which
    waits for the blood and then closes."""
    w = await World.start(client, monkeypatch)
    g1, _g2, _day_1 = await _johnes_read(w)
    w.at(31)
    duty = await w.one(JOHNES)
    await w.samples(
        duty.id,
        [{"animal_id": g1, "kind": "JOHNES_FAECES", "results": [lab("JOHNES_PCR", "NEGATIVE")]}],
    )
    await w.sweep(33)
    assert (await w.one(JOHNES)).id == duty.id
    assert [ask["kind"] for ask in (await w.page(duty.id))["open_asks"]] == ["SERUM"]
    await w.samples(
        duty.id,
        [
            {
                "animal_id": g1,
                "kind": "SERUM",
                "tests": ["JOHNES_ELISA"],
                "results": [lab("JOHNES_ELISA", "NEGATIVE")],
            }
        ],
    )
    assert (await task_by_id(duty.id)).status == "DONE"


async def test_a_johnes_suspect_has_both_tests_again_six_months_after_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-85 (RR8, OD-19 part 3): the ELISA did not repeat: she is a suspect,
    shown on the batch page and her own (to a reader of health records), and both
    tests are asked once, 6 months after she left quarantine."""
    w = await World.start(client, monkeypatch)
    g1, g2, _day_1 = await _johnes_read(w)
    w.at(40)
    await _pair(w, g1, "NEGATIVE", "NEGATIVE")
    rows = {row["animal_id"]: row for row in (await w.batch_page())["goats"]}
    assert (rows[g1]["johnes_suspect"], rows[g2]["johnes_suspect"]) == (True, False)
    vet = await worker_headers(client, w.headers, "VET", "vet@farm.example")
    mover = await worker_headers(client, w.headers, "MOVER", "mover@farm.example")
    for headers, goat, said in ((vet, g1, True), (vet, g2, None), (mover, g1, None)):
        hers = await client.get(f"/api/animals/{goat}", headers=headers)
        assert hers.status_code == 200, hers.text
        assert hers.json().get("johnes_suspect") is said
    w.at(45)
    await w.rest_done()
    released = await w.release()
    assert released.status_code == 200, released.text
    await w.sweep(200)
    assert [task for task in await w.tasks(HERD) if task.animal_id == g1] == []
    await w.sweep(240)
    (own,) = [task for task in await w.tasks(HERD) if task.animal_id == g1]
    kinds = [ask["kind"] for ask in (await w.page(own.id))["asks"]]
    assert sorted(kinds) == ["JOHNES_FAECES", "SERUM"]
    await w.samples(
        own.id,
        [
            {
                "animal_id": g1,
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            },
            {
                "animal_id": g1,
                "kind": "SERUM",
                "tests": ["JOHNES_ELISA"],
                "results": [lab("JOHNES_ELISA", "NEGATIVE")],
            },
        ],
    )
    await w.sweep(420)
    assert [task for task in await w.tasks(HERD) if task.animal_id == g1] == []


async def _both_positive(w: World, goat: int) -> None:
    """Her Johne's pair: dung and blood positive."""
    pair = await w.one(JOHNES)
    await w.samples(
        pair.id,
        [
            {
                "animal_id": goat,
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "POSITIVE")],
            },
            {
                "animal_id": goat,
                "kind": "SERUM",
                "tests": ["JOHNES_ELISA"],
                "results": [lab("JOHNES_ELISA", "POSITIVE")],
            },
        ],
    )


async def test_each_positive_johnes_sample_is_reported_and_segregated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """V12, IR19: a mistyped dung result was reported, then corrected. When her
    own later sample is positive she is segregated and reported again, and her
    flock is checked again."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(2, "F", 24)
    dung = await w.pool(johnes=True)
    w.at(10)
    await w.enter_again(sample_of(dung, g1, "JOHNES_FAECES"), lab("JOHNES_PCR", "POSITIVE"))
    for key in JOHNES_DUTIES:
        await w.finish(key)
    w.at(12)
    (mistyped,) = await w.results_of(g1, "JOHNES_FAECES")
    await w.enter_again(mistyped, lab("JOHNES_PCR", "NEGATIVE"))
    assert await w.bars(g1) == []
    w.at(30)
    await w.visit(elisa={g1: "POSITIVE"})
    await _both_positive(w, g1)
    assert await w.bars(g1) == ["JOHNES_POSITIVE"]
    assert sorted(key for key, _day in await w.asked(*JOHNES_DUTIES)) == sorted(JOHNES_DUTIES)


async def test_nothing_of_a_goat_that_left_is_asked_again_after_the_purge(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR33: a Johne's positive and a confirmed brucellosis goat died on day 33,
    their duties finished but for the report of the second. More than a year
    later, the finished duties deleted, that report alone is still asked."""
    w = await World.start(client, monkeypatch)
    herd = await _herd_goat(w, "HD-1")
    _batch, (johnes, sick, _well) = await w.buy(3, "F", 24)
    await w.pool(johnes=True)
    w.at(30)
    await w.visit(rbpt={sick: "POSITIVE"}, elisa={johnes: "POSITIVE"})
    await _both_positive(w, johnes)
    for key in JOHNES_DUTIES:
        await w.finish(key)
    await w.confirm(sick, "POSITIVE")
    bled = await w.one(HOME_HERD)
    await w.samples(bled.id, [{"animal_id": herd, "kind": "SERUM", "results": [rbpt("NEGATIVE")]}])
    w.at(33)
    for goat in (johnes, sick):
        await w.dies(goat)
    w.at(470)
    await purge(w)
    await w.sweep(470)
    assert await w.asked(*JOHNES_DUTIES, HOME_HERD, DVO_REPORT) == [(DVO_REPORT, 30)]


async def test_a_shed_mate_who_reacts_much_later_brings_no_old_report_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR33: both positives of day 30 were reported and died on day 33. The third
    doe's retest, taken only on day 470, reacts: who shared the shed with her is
    read again, and no report whose finished duty is deleted by now is asked."""
    w = await World.start(client, monkeypatch)
    _batch, (johnes, sick, well) = await w.buy(3, "F", 24)
    await w.pool(johnes=True)
    w.at(30)
    await w.visit(rbpt={sick: "POSITIVE"}, elisa={johnes: "POSITIVE"})
    await _both_positive(w, johnes)
    await w.confirm(sick, "POSITIVE")
    for key in (*JOHNES_DUTIES, DVO_REPORT):
        await w.finish(key)
    w.at(33)
    for goat in (johnes, sick):
        await w.dies(goat)
    w.at(470)
    await purge(w)
    await w.sampled(RETEST, well, "SERUM", rbpt("POSITIVE"))
    assert await w.asked(CONFIRM) == [(CONFIRM, 470)]
    await w.sweep(471)
    assert await w.asked(*JOHNES_DUTIES, DVO_REPORT) == []


async def test_a_johnes_positive_read_after_her_death_asks_the_reports_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-51 (B12): the report and the source flock, no segregation of a dead
    goat."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy(2, "F", 24)
    duty = await w.one("quarantine_dung_sample")
    taken = await w.samples(
        duty.id,
        [
            {
                "animal_id": None,
                "kind": "FEC_POOLED",
                "pool_animal_ids": [g1, g2],
                "results": [POOL_OK],
            },
            {"animal_id": g1, "kind": "JOHNES_FAECES"},
            {"animal_id": g2, "kind": "JOHNES_FAECES"},
        ],
    )
    w.at(5)
    await w.dies(g1)
    w.at(12)
    await w.results(
        int(sample_of(taken, g1, "JOHNES_FAECES")["id"]), [lab("JOHNES_PCR", "POSITIVE")]
    )
    asked = {str(task.title_key) for task in await w.tasks()}
    assert {"johnes_report", "johnes_source_goats"} <= asked
    assert "johnes_segregate" not in asked
