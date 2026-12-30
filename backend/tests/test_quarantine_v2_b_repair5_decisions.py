"""quarantine-v2 round B, repair 5: what a person decided (R38, R57, R58, R81;
IR26, IR33, IR34).

A skip, a goat left out, a vet's Done and a voided record 'not asked again' are
answers about the facts of that day. They hold while those facts stand, however
often they are entered again, and through the retention purge; a new sign, a new
goat or another outcome is a new question.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import Animal, AnimalTestSample, Farm, Task

from .quarantine_v2_b_helpers import count, goat_row, lab, sample_of
from .quarantine_v2_b_world import (
    BOUGHT,
    FLUKE_POOL,
    NOT_SURE_SCAN,
    OPEN_SCAN,
    SKIN_KEYS,
    VISIT_KEY,
    World,
    purge,
)
from .quarantine_v2_helpers import listed_on, own_age, set_goat, step
from .test_breeding_extended import worker_headers
from .type_helpers import Headers, JsonObject

SMEAR = "quarantine_blood_smear"
SCRAPING = "quarantine_skin_scraping"
FEVER = "quarantine_fever_vet"
FINDING = "quarantine_finding_vet"
FIRST = "quarantine_skin_treatment"
REPEAT = "quarantine_skin_repeat"
RESAMPLE = "quarantine_resample"
RESCAN = "quarantine_rescan"
RBPT = "quarantine_brucellosis_rbpt"
CONFIRM = "quarantine_brucellosis_confirm"
RECONFIRM = "quarantine_brucellosis_reconfirm"
RETEST = "quarantine_brucellosis_retest"
JOHNES = "quarantine_johnes_retest"
FLUKE = "quarantine_fluke_drench"
HERD = "herd_test_sample"


def _goats_of(task: Task) -> list[int]:
    """The goats a duty is for: those it names, or the one it is linked to."""
    return listed_on(task) or ([task.animal_id] if task.animal_id is not None else [])


# ---------------------------------------------------------------------------
# Who may skip what (R10, F4, B10; design 8)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("key", "args", "rule", "instead"),
    [
        (RBPT, {}, "NEVER", "TEST"),
        (CONFIRM, {}, "NEVER", "TEST"),
        (RECONFIRM, {}, "NEVER", "TEST"),
        (RETEST, {}, "NEVER", "TEST"),
        (JOHNES, {}, "NEVER", "TEST"),
        (RESAMPLE, {"kind": "SERUM", "tests": ["RBPT"]}, "NEVER", "TEST"),
        (RESAMPLE, {"kind": "JOHNES_FAECES", "tests": ["JOHNES_PCR"]}, "NEVER", "TEST"),
        (RESAMPLE, {"kind": "BLOOD_SMEAR", "tests": ["BLOOD_SMEAR"]}, "OWNER", ""),
        (RESAMPLE, {"kind": "FEC", "tests": ["FEC"]}, "OWNER", ""),
        (HERD, {"ask_key": RETEST}, "NEVER", "TEST"),
        (HERD, {"ask_key": JOHNES}, "NEVER", "TEST"),
        (HERD, {"ask_key": RESCAN}, "OWNER", ""),
        ("brucellosis_home_herd_test", {}, "NEVER", "TEST"),
        (FINDING, {}, "NEVER", "CLEARANCE"),
        ("brucellosis_dvo_report", {}, "NEVER", "REPORT"),
        ("johnes_report", {}, "NEVER", "REPORT"),
        (VISIT_KEY, {}, "NEVER", "SCHEDULED"),
        ("quarantine_dung_sample", {}, "NEVER", "SCHEDULED"),
        ("quarantine_release", {}, "NEVER", "SCHEDULED"),
        ("quarantine_release_males", {}, "NEVER", "SCHEDULED"),
        (SMEAR, {}, "OWNER", ""),
        (SCRAPING, {}, "OWNER", ""),
        (RESCAN, {}, "OWNER", ""),
        (FIRST, {}, "OWNER", ""),
        (REPEAT, {}, "OWNER", ""),
        ("quarantine_mange_treatment", {}, "OWNER", ""),
        ("quarantine_tick_fever_treatment", {}, "OWNER", ""),
        (FLUKE, {}, "OWNER", ""),
        ("quarantine_redrench", {}, "OWNER", ""),
        ("quarantine_count_catch_up", {}, "OWNER", ""),
        ("quarantine_footbath", {}, "OWNER", ""),
        ("quarantine_separate_male", {}, "OWNER", ""),
        ("quarantine_kid_scours_vet", {}, "OWNER", ""),
        (FEVER, {}, "OWNER", ""),
        ("johnes_segregate", {}, "OWNER", ""),
        ("johnes_source_goats", {}, "OWNER", ""),
        ("daily_water_check", {}, "ANYONE", ""),
        (None, {}, "ANYONE", ""),
    ],
)
def test_who_may_skip_a_duty_follows_the_test_it_asks(
    key: str | None, args: dict[str, object], rule: str, instead: str
) -> None:
    """P5-21: the herd twin of a step and its 'sample again' follow the step."""
    from app.services.tasks import SkipRule, skip_rule

    assert skip_rule(key, args) == (SkipRule(rule), instead)


async def _roles(w: World) -> dict[str, Headers]:
    return {
        "owner": w.headers,
        "manager": await worker_headers(w.client, w.headers, "MANAGER", "manager@farm.example"),
        "vet": await worker_headers(w.client, w.headers, "VET", "vet@farm.example"),
    }


async def _skip_as(w: World, headers: Headers, task_id: int) -> httpx.Response:
    return await w.client.post(
        f"/api/tasks/{task_id}/skip", json={"reason": "Not needed"}, headers=headers
    )


async def test_nobody_skips_a_disease_test_and_the_owner_alone_the_other_steps(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-21: the confirmation blood of a reactor, the vet's look at an orf,
    the written report and the home herd's test are refused to everybody, each
    saying what to do instead; the smear is the owner's to skip."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 24)
    await w.arrival([goat_row(doe, findings=["ORF", "PALE"]), goat_row(mate)])
    w.at(30)
    await w.visit(rbpt={doe: "POSITIVE", mate: "POSITIVE"})
    await w.confirm(doe, "POSITIVE")
    async with get_sessionmaker()() as db:
        db.add(
            Animal(
                farm_id=w.farm_id,
                tag_number="HOME-1",
                sex="F",
                source="BORN",
                status="ACTIVE",
                current_bucket="FOUNDATION",
                date_of_birth=w.day - timedelta(days=700),
            )
        )
        await db.commit()
    await w.sweep(31)
    roles = await _roles(w)
    never = {
        CONFIRM: ("TEST", "no sample today"),
        FINDING: ("CLEARANCE", "clears the finding"),
        "brucellosis_dvo_report": ("REPORT", "send it"),
        "brucellosis_home_herd_test": ("TEST", "no sample today"),
    }
    for key, (instead, words) in never.items():
        duty = await w.one(key)
        for role, headers in roles.items():
            refused = await _skip_as(w, headers, duty.id)
            if key == "brucellosis_dvo_report" and role != "owner":
                # The report is the owner's duty: nobody else acts on it.
                assert refused.status_code == 403, (key, role, refused.text)
                continue
            assert refused.status_code == 409, (key, role, refused.text)
            body = refused.json()
            assert (body["reason"], body["params"]) == ("SKIP_NEVER", {"instead": instead})
            assert words in body["detail"], (key, body["detail"])
    smear = await w.one(SMEAR)
    for role in ("manager", "vet"):
        refused = await _skip_as(w, roles[role], smear.id)
        assert (refused.status_code, refused.json()["reason"]) == (409, "SKIP_OWNER_ONLY"), role
    skipped = await _skip_as(w, roles["owner"], smear.id)
    assert skipped.status_code == 200, skipped.text
    assert await w.asked(SMEAR) == []


async def test_a_scheduled_step_of_an_emptied_batch_can_still_be_closed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-21: as today."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(2)
    (rest,) = await w.tasks("quarantine_rest")
    refused = await w.skip(rest.id)
    assert refused.status_code == 409, refused.text
    w.at(3)
    for goat in goats:
        await w.dies(goat)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == rest.id)
            .values(
                status="PENDING",
                skipped_at=None,
                skip_reason=None,
                skipped_by_id=None,
                completed_at=None,
                completed_by_id=None,
            )
        )
        await db.commit()
    closed = await w.skip(rest.id)
    assert closed.status_code == 200, closed.text


# ---------------------------------------------------------------------------
# A skip answers the facts of its day, however often they are entered (IR34)
# ---------------------------------------------------------------------------
async def test_a_skipped_shed_treatment_stays_skipped_until_a_new_load_brings_lice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-72 (R10, EC5): the owner skipped the first treatment, so there is no
    repeat; nothing is asked again when the check is corrected with the same
    ticks, for a clean load that arrives on day 8, or for a kid born in the
    shed. A load with lice is a new reason, and its goats are treated."""
    w = await World.start(client, monkeypatch)
    batch, (doe, mate) = await w.buy(2, "F", 24)
    rows = [goat_row(doe, findings=["TICKS"]), goat_row(mate)]
    check = await w.arrival(rows)
    skipped = await w.skip((await w.one(FIRST)).id, "Dipped at the market")
    assert skipped.status_code == 200, skipped.text
    assert await w.asked(*SKIN_KEYS) == []
    w.at(2)
    await w.void_check(check, "A weight mistyped")
    await w.arrival([rows[0], goat_row(mate, weight_kg="26.5")], on=BOUGHT)
    assert await w.asked(*SKIN_KEYS) == []
    await w.seller_says(doe, 136)
    w.at(8)
    _clean, (calm, _other) = await w.buy(2)
    await w.arrival([goat_row(calm), goat_row(_other)])
    w.batch, w.goats = batch, [doe, mate]
    await w.sweep(14)
    await w.kids(doe, "F")
    await w.sweep(15)
    assert await w.asked(*SKIN_KEYS) == []
    w.at(18)
    _lousy, (lousy, twin) = await w.buy(2)
    await w.arrival([goat_row(lousy, findings=["LICE"]), goat_row(twin)])
    asked = {goat for task in await w.tasks(FIRST) for goat in listed_on(task)}
    assert {lousy, twin} <= asked


async def test_after_a_skip_or_a_done_a_new_sign_is_asked_and_the_same_one_is_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-75 (RC2, EC6, VR4): the corrected check shows lice on another goat
    after the shed's treatment was skipped for one, a fever with a cough after
    a smear skipped for paleness, mouth sores after a finished fever visit, and
    an abscess after a cleared orf: the vet or the crew is asked in each."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3, g4) = await w.buy(4)
    rows: dict[int, JsonObject] = {
        g1: goat_row(g1, findings=["TICKS"]),
        g2: goat_row(g2, findings=["PALE"]),
        g3: goat_row(g3, temperature_c="40.6", hold_signs=["COUGH"]),
        g4: goat_row(g4, findings=["ORF"]),
    }
    check = await w.arrival(list(rows.values()))
    for key in (FIRST, SMEAR):
        for task in await w.tasks(key):
            assert (await w.skip(task.id)).status_code == 200
    await w.finish(FEVER, goat=g3)
    (orf,) = [item for item in check["findings"] if item["kind"] == "ORF"]
    await w.clear(int(orf["id"]))
    assert await w.asked(FIRST, SMEAR, FEVER, FINDING) == []

    w.at(2)
    await w.void_check(check, "A weight mistyped")
    check = await w.arrival(
        [*(rows[goat] for goat in (g1, g2, g3)), goat_row(g4, findings=["ORF"], weight_kg="26.5")],
        on=BOUGHT,
    )
    assert await w.asked(FIRST, SMEAR, FEVER, FINDING) == [], "the same facts, asked again"

    await w.void_check(check, "Looked at them again")
    await w.arrival(
        [
            rows[g1],
            goat_row(g2, findings=["PALE", "LICE"], temperature_c="41.0", hold_signs=["COUGH"]),
            goat_row(g3, temperature_c="40.6", hold_signs=["COUGH", "MOUTH_SORES"]),
            goat_row(g4, findings=["ORF", "ABSCESS"]),
        ],
        on=BOUGHT,
    )
    assert {goat for task in await w.tasks(FIRST) for goat in listed_on(task)} >= {g2}
    assert [_goats_of(task) for task in await w.tasks(SMEAR)] == [[g2]]
    assert {goat for task in await w.tasks(FEVER) for goat in _goats_of(task)} == {g2, g3}
    assert [_goats_of(task) for task in await w.tasks(FINDING)] == [[g4]]


async def test_crusted_skin_on_another_goat_is_a_new_reason_to_treat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-75: after a skipped treatment for one goat's ticks."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    check = await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    assert (await w.skip((await w.one(FIRST)).id)).status_code == 200
    w.at(2)
    await w.void_check(check, "Looked again")
    await w.arrival(
        [goat_row(g1, findings=["TICKS"]), goat_row(g2, findings=["ITCHY_CRUSTED"])], on=BOUGHT
    )
    assert len(await w.asked(FIRST)) == 1


async def test_a_skipped_fluke_drench_is_asked_again_only_by_fluke_eggs_it_did_not_answer(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-75 (VR4): the owner skipped the drench the pool's fluke eggs ask. The
    pool entered again with the laboratory's number, or with another worm count
    beside the same fluke eggs, asks nothing. Skipped where it was only 'to be
    safe' (no pool from before the first drench), it is asked once the pool is
    read with eggs."""
    w = await World.start(client, monkeypatch)
    read, _goats = await w.buy(2, "M", 12)
    pool = sample_of(await w.pool(FLUKE_POOL), None, "FEC_POOLED")
    late, others = await w.buy(2, "M", 12)
    await w.treated_all(4)
    w.batch, w.goats = read, _goats
    await w.treated_all(4)
    await w.sweep(18)
    duties = {task.purchase_batch_id: task for task in await w.tasks(FLUKE)}
    assert set(duties) == {read, late}
    for duty in duties.values():
        assert (await w.skip(duty.id, "The vet says no fluke here")).status_code == 200
    again = await w.enter_again(pool, {**FLUKE_POOL, "lab_reference": "L-2210"})
    await w.enter_again(
        again["sample"], count(200, sedimentation_done=True, fasciola_epg=20, amphistome_epg=0)
    )
    await w.sweep(19)
    assert await w.asked(FLUKE) == []
    w.batch, w.goats = late, others
    w.at(20)
    (dung,) = await w.tasks("quarantine_dung_sample")
    await w.samples(
        dung.id,
        [
            {
                "animal_id": None,
                "kind": "FEC_POOLED",
                "pool_animal_ids": others,
                "results": [FLUKE_POOL],
            }
        ],
        on=BOUGHT,
    )
    await w.sweep(21)
    assert [task.purchase_batch_id for task in await w.tasks(FLUKE)] == [late]


async def test_a_skipped_re_drench_is_asked_again_only_by_a_later_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-75 (VR4): a failing count entered again with the laboratory's number
    asks nothing; the late-drenched pen-mate's own failing count, taken after
    the skip, does."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy(2, "M", 12)
    await w.pool()
    shelf = await w.shelf()
    w.at(4)
    drench = await w.one("quarantine_deworm")
    given = await w.drench_these(drench, [g1], shelf.four, drench_later_ids=[g2])
    assert given.status_code == 201, given.text
    w.at(14)
    own = await w.own_record(g2, shelf.four)
    assert own.status_code == 201, own.text
    await w.sweep(18)
    first = sample_of(await w.counted({g1: 400}), g1, "FEC")
    await w.sweep(25)
    redrench = await w.one("quarantine_redrench")
    assert (await w.skip(redrench.id, "The vet wants to wait")).status_code == 200
    await w.enter_again(first, count(400, lab_reference="L-31"))
    await w.sweep(26)
    assert await w.asked("quarantine_redrench", "quarantine_drench_catch_up") == []
    await w.sweep(28)
    await w.counted({g2: 500}, "quarantine_count_catch_up", goat=g2)
    await w.sweep(35)
    (asked,) = await w.tasks("quarantine_redrench", "quarantine_drench_catch_up")
    assert asked.id != redrench.id
    listed, _left = await w.listed(asked)
    assert g2 in listed


# ---------------------------------------------------------------------------
# Put off, then the reason goes (RC3, VR7, EC17, EC19, VRm9, VRm14)
# ---------------------------------------------------------------------------
async def test_a_smear_put_off_for_a_goat_marked_by_mistake_is_dropped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-76: 'no sample today' twice, then the paleness proves a mistake."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    check = await w.arrival([goat_row(g1, findings=["PALE"]), goat_row(g2)])
    await w.no_sample(SMEAR, g1, "BLOOD_SMEAR")
    await w.sweep(2)
    await w.no_sample(RESAMPLE, g1, "BLOOD_SMEAR")
    await w.sweep(3)
    assert [key for key, _day in await w.asked_of(g1, SMEAR, RESAMPLE)] == [RESAMPLE]
    await w.void_check(check, "The wrong ear tag")
    await w.arrival([goat_row(g1), goat_row(g2)], on=BOUGHT)
    assert await w.asked_of(g1, SMEAR, RESAMPLE) == []


async def test_a_smear_asked_in_the_shed_ends_when_she_leaves_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-76 (EC17): no smear is asked of a goat of the herd."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["PALE"]), goat_row(g2)])
    assert await w.asked_of(g1, SMEAR) != []
    await set_goat(g1, current_bucket="MALE_KIDS")
    await w.sweep(2)
    assert await w.asked_of(g1, SMEAR, RESAMPLE, HERD) == []


async def test_a_re_scan_put_off_ends_with_the_corrected_scan_and_with_a_kidding(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-76 (EC19): two does whose day-30 scans were not sure, both put off
    twice. One scan was really empty; the other doe, bought in kid, kids on day
    50. Neither is asked a re-scan any more."""
    w = await World.start(client, monkeypatch)
    _batch, (empty, late) = await w.buy(2, "F", 24)
    await w.seller_says(late, 100)
    w.at(30)
    seen = await w.visit(scans={empty: NOT_SURE_SCAN, late: NOT_SURE_SCAN})
    await w.sweep(44)
    for number, key in ((44, RESCAN), (45, RESCAN)):
        w.at(number)
        for doe in (empty, late):
            if await w.asked_of(doe, key):
                await w.no_sample(key, doe, "PREGNANCY_SCAN")
        await w.sweep(number + 1)
    assert await w.asked_of(empty, RESCAN, RESAMPLE) != []
    await w.enter_again(sample_of(seen, empty, "PREGNANCY_SCAN"), OPEN_SCAN)
    assert await w.asked_of(empty, RESCAN, RESAMPLE) == []
    await w.sweep(50)
    await w.kids(late, "F")
    await w.sweep(51)
    assert await w.asked_of(late, RESCAN, RESAMPLE) == []


async def test_a_cohort_retest_put_off_goes_with_its_cause(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-76 (VR7): the dead goat's reaction was read wrong."""
    w = await World.start(client, monkeypatch)
    _batch, (gone, doe) = await w.buy(2, "F", 24)
    w.at(30)
    seen = await w.visit(rbpt={gone: "POSITIVE"})
    w.at(32)
    await w.dies(gone)
    for number in (62, 63):
        await w.sweep(number)
        key = RETEST if await w.asked_of(doe, RETEST) else RESAMPLE
        await w.no_sample(key, doe, "SERUM")
    await w.sweep(64)
    assert await w.asked_of(doe, RETEST, RESAMPLE) != []
    await w.enter_again(sample_of(seen, gone, "SERUM"), lab("RBPT", "NEGATIVE"))
    assert await w.asked_of(doe, RETEST, RESAMPLE) == []


async def test_a_blood_test_put_off_goes_with_her_own_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-76 (VRm14): put off on day 30 as a grown goat; her own age proves she
    is 4 months old, so the cohort's blood test is not hers yet."""
    w = await World.start(client, monkeypatch)
    _batch, (young, doe) = await w.buy(2, "F", 24)
    w.at(30)
    visit = await w.one(VISIT_KEY)
    await w.samples(
        visit.id,
        [
            {"animal_id": young, "kind": "SERUM", "no_sample_reason": "Not caught"},
            {"animal_id": young, "kind": "PREGNANCY_SCAN", "results": [OPEN_SCAN]},
            {"animal_id": doe, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
            {"animal_id": doe, "kind": "PREGNANCY_SCAN", "results": [OPEN_SCAN]},
        ],
        sexes_apart=True,
    )
    await w.sweep(31)
    assert await w.asked_of(young, RBPT, RESAMPLE) != []
    await own_age(young, w.day - timedelta(days=125), w.day)
    await w.sweep(32)
    assert await w.asked_of(young, RBPT, RESAMPLE) == []


# ---------------------------------------------------------------------------
# A goat left out of a treatment (R58; EC4, RRm2, ECm12)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("again", [None, 30])
async def test_a_newborn_left_out_of_the_repeat_has_a_duty_only_when_put_off(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, again: int | None
) -> None:
    """P5-90: a 2-day-old kid is under the label's age on day 16. Left out,
    nothing is booked for her alone; put off with a day, she has one duty of
    her own on that day."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 24)
    await w.arrival([goat_row(doe, findings=["TICKS"]), goat_row(mate)])
    await w.seller_says(doe, 136)
    w.at(2)
    await w.pour_on()
    await w.finish(FIRST)
    await w.sweep(14)
    (kid,) = await w.kids(doe, "F")
    await w.sweep(16)
    repeat = await w.one(REPEAT)
    assert kid in listed_on(repeat)
    extra: dict[str, object] = {"again_on": w.d(again).isoformat()} if again else {}
    left = await w.leave_out(repeat.id, [kid], "Two days old", **extra)
    assert left.status_code == 200, left.text
    await w.pour_on(doe, mate)
    if await w.tasks(REPEAT):
        await w.finish(REPEAT, goat=doe)
    await w.sweep(17)
    assert await w.asked_of(kid, *SKIN_KEYS) == ([(FIRST, 30)] if again else [])
    await w.sweep(30)
    assert await w.asked_of(doe, *SKIN_KEYS) == []
    assert len(await w.asked_of(kid, *SKIN_KEYS)) == (1 if again else 0)


async def test_a_goat_not_fit_today_is_asked_again_on_the_day_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-90 (RRm2): two days later, on a duty of her own; the others' Done
    does not wait for her."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["LICE"]), goat_row(g2)])
    first = await w.one(FIRST)
    left = await w.leave_out(first.id, [g2], "Not fit today", again_on=w.d(3).isoformat())
    assert left.status_code == 200, left.text
    await w.pour_on(g1)
    await w.finish(FIRST, goat=g1)
    assert await w.asked_of(g2, FIRST) == [(FIRST, 3)]
    w.at(3)
    await w.pour_on(g2)
    await w.finish(FIRST, goat=g2)
    assert await w.asked(FIRST) == []


@pytest.mark.parametrize("which", ["mange", "tick fever"])
async def test_the_owner_alone_leaves_a_goat_out_of_her_own_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """P5-90: it then ends until a new positive."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    sign, key, kind, treatment = (
        ("ITCHY_CRUSTED", SCRAPING, "SKIN_SCRAPING", "quarantine_mange_treatment")
        if which == "mange"
        else ("PALE", SMEAR, "BLOOD_SMEAR", "quarantine_tick_fever_treatment")
    )
    await w.arrival([goat_row(g1, findings=[sign]), goat_row(g2)])
    await w.sampled(key, g1, kind, lab(kind, "POSITIVE"))
    duty = await w.one(treatment)
    manager = await worker_headers(client, w.headers, "MANAGER", "manager@farm.example")
    refused = await client.post(
        f"/api/quarantine/steps/{duty.id}/leave-out",
        json={"animal_ids": [g1], "reason": "In late pregnancy"},
        headers=manager,
    )
    assert refused.status_code == 403, refused.text
    left = await w.leave_out(duty.id, [g1], "The vet decided against it")
    assert left.status_code == 200, left.text
    for number in (2, 16, 20):
        await w.sweep(number)
        assert await w.asked(treatment, "quarantine_mange_repeat") == []


@pytest.mark.parametrize("which", ["mange", "tick fever"])
async def test_a_goat_put_off_from_her_own_treatment_is_asked_on_the_day_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """P5-90: 'Too weak today, again on day 4' moves her treatment to day 4: it
    is neither asked today again nor forgotten, and day 4 settles it."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    sign, key, kind, treatment = (
        ("ITCHY_CRUSTED", SCRAPING, "SKIN_SCRAPING", "quarantine_mange_treatment")
        if which == "mange"
        else ("PALE", SMEAR, "BLOOD_SMEAR", "quarantine_tick_fever_treatment")
    )
    await w.arrival([goat_row(g1, findings=[sign]), goat_row(g2)])
    await w.sampled(key, g1, kind, lab(kind, "POSITIVE"))
    duty = await w.one(treatment)
    left = await w.leave_out(duty.id, [g1], "Too weak today", again_on=w.d(4).isoformat())
    assert left.status_code == 200, left.text
    assert await w.asked_of(g1, treatment) == [(treatment, 4)]
    for number in (2, 4):
        await w.sweep(number)
        assert await w.asked_of(g1, treatment) == [(treatment, 4)]


async def test_leaving_every_goat_out_of_the_shed_treatment_needs_the_owner(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-90 (ECm12): that is a skip."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy()
    await w.arrival([goat_row(goats[0], findings=["TICKS"]), goat_row(goats[1])])
    duty = await w.one(FIRST)
    manager = await worker_headers(client, w.headers, "MANAGER", "manager@farm.example")
    path = f"/api/quarantine/steps/{duty.id}/leave-out"
    body = {"animal_ids": goats, "reason": "Rain today"}
    refused = await client.post(path, json=body, headers=manager)
    assert refused.status_code == 403, refused.text
    one = await client.post(
        path, json={"animal_ids": goats[:1], "reason": "Not fit"}, headers=manager
    )
    assert one.status_code == 200, one.text


# ---------------------------------------------------------------------------
# The shed is not one batch (R57, ECm11)
# ---------------------------------------------------------------------------
async def test_a_herd_goat_isolated_in_the_shed_is_treated_with_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-73: a goat of the herd put in the shed on day 3 joins its treatment;
    when only her second is still owed, it is asked on her own duty."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    async with get_sessionmaker()() as db:
        home = Animal(
            farm_id=w.farm_id,
            tag_number="HOME-1",
            sex="F",
            source="BORN",
            status="ACTIVE",
            current_bucket="FOUNDATION",
            date_of_birth=w.day - timedelta(days=700),
        )
        db.add(home)
        await db.commit()
        doe = int(home.id)
    moved = await client.post(
        f"/api/animals/{doe}/move",
        json={"to_bucket": "QUARANTINE", "reason": "Coughing", "history_override": True},
        headers=w.headers,
    )
    assert moved.status_code == 200, moved.text
    await w.arrival([goat_row(g1, findings=["LICE"]), goat_row(g2)])
    assert doe in listed_on(await w.one(FIRST))
    w.at(2)
    await w.pour_on(g1, g2, doe)
    await w.finish(FIRST)
    await w.sweep(16)
    await w.pour_on(g1, g2)
    await w.sweep(17)
    asked = [task for task in await w.tasks(REPEAT) if doe in listed_on(task)]
    assert [(listed_on(task), w.n(task.due_date)) for task in asked] == [([doe], 17)]
    w.batch, w.goats = _batch, [g1, g2]
    await w.pour_on(doe)
    await w.finish(REPEAT, goat=doe)
    assert await w.asked(*SKIN_KEYS) == []


async def test_the_sheds_duty_goes_on_under_the_batch_that_is_left(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-73: the batch that brought the lice is emptied before the first
    treatment; the other load, exposed to them, is still treated."""
    w = await World.start(client, monkeypatch)
    first, (g1,) = await w.buy(1)
    second, others = await w.buy(2)
    w.batch = first
    await w.arrival([goat_row(g1, findings=["LICE"])])
    duty = await w.one(FIRST)
    assert duty.purchase_batch_id == first
    await w.dies(g1)
    await w.sweep(2)
    asked = await w.one(FIRST)
    assert (asked.purchase_batch_id, listed_on(asked)) == (second, others)


# ---------------------------------------------------------------------------
# After the retention purge (IR33, RC14, EC7, VR8, RRm10)
# ---------------------------------------------------------------------------
# The duties the arrival check, the counts and the laboratory make.
_EVIDENCE_KEYS = (
    SMEAR,
    SCRAPING,
    FEVER,
    FINDING,
    *SKIN_KEYS,
    RESAMPLE,
    RESCAN,
    RBPT,
    CONFIRM,
    RECONFIRM,
    RETEST,
    JOHNES,
    HERD,
    "quarantine_kid_scours_vet",
    "quarantine_footbath",
    "quarantine_separate_male",
    "quarantine_mange_treatment",
    "quarantine_mange_repeat",
    "quarantine_tick_fever_treatment",
    "quarantine_brucellosis_isolate",
    "brucellosis_dvo_report",
    "brucellosis_home_herd_test",
    "johnes_segregate",
    "johnes_report",
    "johnes_source_goats",
)


async def _evidence_asks(w: World) -> list[tuple[str, tuple[int, ...]]]:
    """Every open duty the evidence made, with its goats."""
    return sorted(
        (str(task.title_key), tuple(listed_on(task) or [task.animal_id or 0]))
        for task in await w.tasks(*_EVIDENCE_KEYS)
    )


async def _shed_with_every_sign(w: World) -> None:
    """Two grown does, a grown buck and a scouring kid, each with a sign the
    arrival check asks about; both answers of its header were 'No'."""
    _batch, (doe, mate, buck, kid) = await w.buy(4, "F", 24)
    await set_goat(buck, sex="M")
    await own_age(buck, BOUGHT - timedelta(days=500), BOUGHT)
    await own_age(kid, BOUGHT - timedelta(days=100), BOUGHT)
    await w.arrival(
        [
            goat_row(doe, findings=["PALE", "TICKS"], temperature_c="40.8"),
            goat_row(mate, findings=["ITCHY_CRUSTED"]),
            goat_row(buck, weight_confirmed=True),
            goat_row(kid, weight_kg="9", weight_confirmed=True, hold_signs=["DIARRHOEA"]),
        ],
        footbath_done=False,
        sexes_apart=False,
    )


async def test_every_duty_the_owner_may_skip_stays_skipped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-66 (RC14, VR8): each is skipped once; three sweeps, and one after the
    retention purge, ask none of them again."""
    w = await World.start(client, monkeypatch)
    await _shed_with_every_sign(w)
    owned = {
        SMEAR,
        SCRAPING,
        FIRST,
        FEVER,
        "quarantine_kid_scours_vet",
        "quarantine_footbath",
        "quarantine_separate_male",
    }
    assert owned <= {key for key, _goats in await _evidence_asks(w)}
    for task in await w.tasks(*sorted(owned)):
        done = await w.skip(task.id, "The vet decided")
        assert done.status_code == 200, (task.title_key, done.text)
    for number in (1, 2, 3, 4):
        await w.sweep(number)
        assert [ask for ask in await _evidence_asks(w) if ask[0] in owned] == []
    await purge(w)
    await w.sweep(5)
    assert [ask for ask in await _evidence_asks(w) if ask[0] in owned] == []


@pytest.mark.parametrize("answer", ["the vet's Done", "the owner's skip"])
async def test_the_doses_no_day_can_give_are_decided_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    """R25 (2), R38, IR34: she did not drink on day 4 and the owner skips her
    drench, so the vaccines that wait for it have no day left and the vet is
    asked to decide. Answered, that duty never comes back, sweep after sweep."""
    w = await World.start(client, monkeypatch)
    _batch, (first, second) = await w.buy(2, "M", 16)
    shelf = await w.shelf()
    w.at(4)
    duty = await step(w.batch, "quarantine_deworm")
    given = await w.drench_these(duty, [first], shelf.four, drench_later_ids=[second])
    assert given.status_code == 201, given.text
    w.at(5)
    assert (await w.skip((await w.one("quarantine_drench_catch_up")).id)).status_code == 200
    await w.worked(11)
    await w.sweep(11)
    decide = await w.one("quarantine_unplanned_dose_vet", goat=second)
    assert (decide.title_args or {})["programmes"] == ["FMD", "Goat Pox", "PPR"]
    vet = await worker_headers(client, w.headers, "VET", "vet@farm.example")
    if answer == "the vet's Done":
        said = await client.post(f"/api/tasks/{decide.id}/complete", headers=vet)
    else:
        said = await w.skip(decide.id, "The vet gives them after the release")
    assert said.status_code == 200, said.text
    for number in (11, 12, 18, 30, 44):
        await w.sweep(number)
        assert await w.tasks("quarantine_unplanned_dose_vet") == [], number


async def test_a_skipped_count_is_asked_again_only_of_a_pot_nobody_could_read(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38 (IR8): of three goats to count after their re-drench one was not
    caught, so she is asked again the next day on a duty of her own; one has her
    pot at the laboratory and one was not reached. The owner skips both duties:
    nobody is asked again, until the laboratory cannot read the pot."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3, "F", 24)
    shelf = await w.shelf()
    w.at(4)
    await w.drench(shelf.four)
    w.at(18)
    await w.counted(dict.fromkeys(goats, 400))
    await w.sweep(25)
    await w.drench(shelf.four, "quarantine_redrench")
    await w.sweep(39)
    duty = await w.one("quarantine_redrench_counts")
    missed = {"animal_id": goats[0], "kind": "FEC", "no_sample_reason": "Not caught"}
    saved = await w.samples(duty.id, [missed, {"animal_id": goats[1], "kind": "FEC"}])
    counts = ("quarantine_redrench_counts", "quarantine_count_catch_up")
    asked = {tuple(listed_on(task)): task for task in await w.tasks(*counts)}
    assert {who: w.n(task.due_date) for who, task in asked.items()} == {
        tuple(goats): 39,
        (goats[0],): 40,
    }
    for task in asked.values():
        assert (await w.skip(task.id)).status_code == 200
    for number in (39, 40, 41):
        await w.sweep(number)
        assert await w.asked(*counts) == [], number
    await w.results(sample_of(saved, goats[1], "FEC")["id"], [lab("FEC", "SAMPLE_FAILED")])
    (again,) = await w.tasks(*counts)
    assert listed_on(again) == [goats[1]]


async def test_a_herd_goats_own_duty_the_owner_skips_stays_skipped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR34, design 8: released, her scan is corrected to 'not sure', so she is
    scanned again on a duty of her own. The owner's skip of it holds, also after
    the purge."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, _mate) = await w.buy(2, "F", 24)
    w.at(30)
    seen = await w.visit()
    await w.rest_done()
    w.at(45)
    released = await w.release()
    assert released.status_code == 200, released.text
    w.at(50)
    await w.enter_again(sample_of(seen, doe, "PREGNANCY_SCAN"), NOT_SURE_SCAN)
    again = await w.one(HERD, goat=doe)
    assert (await w.skip(again.id, "The vet comes on day 70")).status_code == 200
    for number in (50, 51, 70):
        await w.sweep(number)
        assert await w.asked_of(doe, HERD) == [], number
    await purge(w)
    await w.sweep(71)
    assert await w.asked_of(doe, HERD) == []


async def test_answers_outlive_the_retention_purge(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-66 (IR33, VR8): a Johne's reactor, a confirmed brucellosis positive
    with her report sent and the home herd bled, a goat left out of the shed's
    treatment and a re-scan the owner skipped. After the purge the bars, the
    cases and the asks are the same, and nothing is booked again. A later
    result of the reactor's changes nothing about her bar."""
    w = await World.start(client, monkeypatch)
    async with get_sessionmaker()() as db:
        db.add(
            Animal(
                farm_id=w.farm_id,
                tag_number="HOME-1",
                sex="F",
                source="BORN",
                status="ACTIVE",
                current_bucket="FOUNDATION",
                date_of_birth=w.day - timedelta(days=700),
            )
        )
        await db.commit()
    _batch, (johnes, sick, unsure, lousy) = await w.buy(4, "F", 24)
    await w.arrival([goat_row(lousy, findings=["LICE"]), *map(goat_row, (johnes, sick, unsure))])
    await w.pool(johnes=True)
    first = await w.one(FIRST)
    left = await w.leave_out(first.id, [unsure], "Two weeks from kidding, says the seller")
    assert left.status_code == 200, left.text
    w.at(2)
    await w.pour_on(johnes, sick, lousy)
    await w.finish(FIRST)
    w.at(16)
    await w.pour_on(johnes, sick, lousy)
    await w.sweep(17)
    w.at(30)
    await w.visit(
        rbpt={sick: "POSITIVE"}, scans={unsure: NOT_SURE_SCAN}, elisa={johnes: "POSITIVE"}
    )
    await w.confirm(sick, "POSITIVE")
    pair = await w.one(JOHNES)
    await w.samples(
        pair.id,
        [
            {
                "animal_id": johnes,
                "kind": "JOHNES_FAECES",
                "results": [lab("JOHNES_PCR", "NEGATIVE")],
            },
            {
                "animal_id": johnes,
                "kind": "SERUM",
                "tests": ["JOHNES_ELISA"],
                "results": [lab("JOHNES_ELISA", "POSITIVE")],
            },
        ],
    )
    await w.finish("brucellosis_dvo_report")
    herd = await w.one("brucellosis_home_herd_test")
    home = [ask["animal_id"] for ask in (await w.page(herd.id))["asks"]]
    await w.samples(
        herd.id,
        [
            {"animal_id": goat, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]}
            for goat in home
        ],
    )
    await w.sweep(44)
    rescan = await w.one(RESCAN)
    assert (await w.skip(rescan.id, "The vet comes on day 60")).status_code == 200
    for key in ("johnes_segregate", "quarantine_brucellosis_isolate"):
        for task in await w.tasks(key):
            assert (await w.done(task.id)).status_code == 200
    await w.sweep(45)
    asks = await _evidence_asks(w)
    bars = {goat: await w.bars(goat) for goat in w.goats}
    assert bars[johnes] == ["JOHNES_REACTOR"] and bars[sick] == ["BRUCELLOSIS_POSITIVE"]
    await purge(w)
    await w.sweep(46)
    assert await _evidence_asks(w) == asks
    assert {goat: await w.bars(goat) for goat in w.goats} == bars
    async with get_sessionmaker()() as db:
        farm = await db.get_one(Farm, w.farm_id)
        serum = AnimalTestSample(
            farm_id=w.farm_id,
            animal_id=johnes,
            kind="SERUM",
            sampled_on=w.day,
            tests_requested=["JOHNES_ELISA"],
            recorded_by_id=farm.owner_id,
        )
        db.add(serum)
        await db.commit()
        serum_id = int(serum.id)
    await w.results(serum_id, [lab("JOHNES_ELISA", "NEGATIVE")])
    await w.sweep(47)
    assert await w.bars(johnes) == ["JOHNES_REACTOR"]
