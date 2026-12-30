"""quarantine-v2 round B, repair 5: the arrival check, the day-30 answer and the
goats that left (F8, F9, S1, V2, V4, V7, V13, V14, W10, EC13-EC16; IR35, IR41).

A form takes every goat that was in the shed on the day of the work; one that
left since is never waited for, and what was seen on her is never lost by a
correction. A 'No' on the check, a scouring kid and an uncleared finding each
ask somebody to act.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, Task, WeightRecord
from app.utils import add_months

from .quarantine_v2_b_helpers import count, goat_row, lab, sample_of, task_by_id
from .quarantine_v2_b_world import BOUGHT, OPEN_SCAN, POOL_OK, World, pregnant
from .quarantine_v2_helpers import listed_on, own_age, step
from .test_animals_extended import worker_headers
from .type_helpers import JsonObject

FEVER = "quarantine_fever_vet"
FINDING = "quarantine_finding_vet"
SCOURS = "quarantine_kid_scours_vet"
SEPARATE = "quarantine_separate_male"
FOOTBATH = "quarantine_footbath"
VISIT = "quarantine_vet_visit"


async def _void_visit(w: World, batch: int | None = None) -> httpx.Response:
    page = await w.batch_page(batch)
    visit = next(row for row in page["inspections"] if row["kind"] == "VET_VISIT")
    return await w.client.post(
        f"/api/quarantine/inspections/{visit['id']}/void",
        json={"reason": "The males were apart"},
        headers=w.headers,
    )


async def _pending_of(animal_id: int) -> list[Task]:
    """The PENDING duties linked to that goat."""
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.animal_id == animal_id, Task.status == "PENDING")
                )
            ).scalars()
        )


# ---------------------------------------------------------------------------
# Work typed after a goat left (F8, V4, EC13-EC15)
# ---------------------------------------------------------------------------
async def test_a_pot_taken_before_she_died_is_entered_and_never_waited_for(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-25 (V4): the day-18 form takes her pot of that day, shows her as gone
    and closes without her; her eggs still ask the re-drench."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    w.at(4)
    await w.drench(await w.four_drugs())
    w.at(19)
    await w.dies(g1)
    w.at(20)
    duty = await w.one("quarantine_dung_counts")
    shown = await client.get(
        "/api/health/test-results",
        params={"task_id": duty.id, "on": w.d(18).isoformat()},
        headers=w.headers,
    )
    assert shown.status_code == 200, shown.text
    left = {row["animal_id"]: row["left"] for row in shown.json()["asks"]}
    assert left == {g1: True, g2: False}
    rows: list[JsonObject] = [
        {"animal_id": g1, "kind": "FEC", "results": [count(400)]},
        {"animal_id": g2, "kind": "FEC", "results": [count(0)]},
    ]
    saved = await w.samples(duty.id, rows, on=w.d(18))
    assert saved["task_status"] == "DONE"
    assert len(await w.tasks("quarantine_redrench")) == 1


async def test_the_form_closes_without_the_goat_that_died(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-25 (IR35): nobody waits for a dead goat's dung."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    w.at(4)
    await w.drench(await w.four_drugs())
    w.at(18)
    await w.dies(g1)
    saved = await w.counted({g2: 0})
    assert saved["task_status"] == "DONE"


async def test_a_goat_bought_after_that_day_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-25: the day-1 check of another load names nobody of this one."""
    w = await World.start(client, monkeypatch)
    first, (g1, g2) = await w.buy()
    w.at(5)
    _second, (later, _mate) = await w.buy()
    wrong = [goat_row(g1), goat_row(g2), goat_row(later)]
    await w.arrival(wrong, on=BOUGHT, batch=first, expect=409)


async def test_the_dead_reactors_blood_of_that_morning_is_typed_on_her_closed_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-25 (EC14): taken in the morning, she died in the evening and her
    duties closed: the next day the closed duty still takes the sample, and its
    positive asks the report. A sample dated after her death is refused."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2, _g3) = await w.buy(3, "F", 24)
    w.at(30)
    await w.visit(rbpt={g1: "POSITIVE"})
    confirm = await w.one("quarantine_brucellosis_confirm")
    w.at(33)
    await w.dies(g1)
    assert (await task_by_id(confirm.id)).status == "SKIPPED"
    w.at(34)
    row: JsonObject = {
        "animal_id": g1,
        "kind": "SERUM",
        "tests": ["IELISA"],
        "results": [lab("IELISA", "POSITIVE", resulted_on=w.day.isoformat())],
    }
    late = await client.post(
        "/api/health/test-results/samples",
        json={"task_id": confirm.id, "sampled_on": w.day.isoformat(), "rows": [row]},
        headers=w.headers,
    )
    assert late.status_code in (409, 422), late.text
    await w.samples(confirm.id, [row], on=w.d(33))
    assert await w.cases(g1) == [("RBPT_REACTOR", "POSITIVE")]
    assert len(await w.tasks("brucellosis_dvo_report")) == 1


async def _late_duties(w: World) -> dict[int, str]:
    """The duties 'Waiting for the lab' offers for a sample taken before the
    goat left: {duty: the last day it counts}."""
    shown = await w.client.get(
        "/api/health/test-results", params={"waiting": True}, headers=w.headers
    )
    assert shown.status_code == 200, shown.text
    return {int(row["task_id"]): str(row["until"]) for row in shown.json()["late_duties"]}


async def test_blood_taken_before_the_duty_fell_due_is_typed_after_she_died(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR35: missed on the morning of day 30, so asked again for day 31; caught
    and bled that afternoon, dead that evening. Her closed duty takes the blood
    of day 30, its form opens on that day, and 'Waiting for the lab' leads to
    it for a month."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy(2, "F", 24)
    w.at(30)
    visit = await w.one(VISIT)
    rows: list[JsonObject] = [
        {"animal_id": g1, "kind": "SERUM", "no_sample_reason": "Not caught"},
        {"animal_id": g2, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        *(
            {"animal_id": goat, "kind": "PREGNANCY_SCAN", "results": [OPEN_SCAN]}
            for goat in (g1, g2)
        ),
    ]
    await w.samples(visit.id, rows, sexes_apart=True)
    again = await w.one("quarantine_resample", goat=g1)
    assert w.n(again.due_date) == 31
    await w.dies(g1)
    w.at(31)
    assert await _late_duties(w) == {again.id: w.d(30).isoformat()}
    form = await w.page(again.id)
    assert (form["late_until"], form["on"]) == (w.d(30).isoformat(), w.d(30).isoformat())
    assert [(row["animal_id"], row["left"]) for row in form["open_asks"]] == [(g1, True)]
    await w.samples(
        again.id,
        [{"animal_id": g1, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]}],
        on=w.d(30),
    )
    assert await w.cases(g1) == [("RBPT_REACTOR", "LEFT_HERD")]
    assert await _late_duties(w) == {}


async def test_a_duty_of_several_goats_takes_the_blood_of_one_that_died(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR35: three does are bled again on the morning of day 62; one dies that
    evening, so the duty names the other two. Typed the next day for all three,
    it is accepted; and when only the two were typed and the third died last,
    the duty the app closed still takes hers."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3, g4) = await w.buy(4, "F", 24)
    w.at(30)
    await w.visit(rbpt={g1: "POSITIVE"})
    w.at(32)
    await w.dies(g1)
    await w.sweep(62)
    retest = await w.one("quarantine_brucellosis_retest")
    assert listed_on(retest) == [g2, g3, g4]
    await w.dies(g3)
    assert listed_on(await w.one("quarantine_brucellosis_retest")) == [g2, g4]
    w.at(63)
    blood = [lab("RBPT", "NEGATIVE", resulted_on=w.day.isoformat())]
    await w.samples(
        retest.id,
        [{"animal_id": goat, "kind": "SERUM", "results": blood} for goat in (g2, g3)],
        on=w.d(62),
    )
    assert (await task_by_id(retest.id)).status == "PENDING"
    await w.dies(g4)
    closed = await task_by_id(retest.id)
    assert (closed.status, closed.completed_by_id, listed_on(closed)) == ("DONE", None, [g2])
    w.at(64)
    assert (await _late_duties(w))[retest.id] == w.d(63).isoformat()
    await w.samples(
        retest.id,
        [{"animal_id": g4, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]}],
        on=w.d(63),
    )
    assert await w.cases(g4) == [("RBPT_REACTOR", "LEFT_HERD")]
    refused = await client.post(
        "/api/health/test-results/samples",
        json={
            "task_id": retest.id,
            "sampled_on": w.day.isoformat(),
            "rows": [{"animal_id": g4, "kind": "SERUM"}],
        },
        headers=w.headers,
    )
    assert refused.status_code == 409, refused.text


async def test_the_late_list_leaves_out_what_nobody_misses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR35: a duty the evidence had stopped asking before she died is not
    offered, nor one closed when the goat left more than a month ago."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(2, "F", 24)
    w.at(30)
    seen = await w.visit(rbpt={g1: "POSITIVE"})
    confirm = await w.one("quarantine_brucellosis_confirm")
    await w.enter_again(sample_of(seen, g1, "SERUM"), lab("RBPT", "NEGATIVE"))
    assert (await task_by_id(confirm.id)).status == "SKIPPED"
    w.at(31)
    await w.enter_again(
        (await w.results_of(g1, "SERUM"))[-1],
        lab("RBPT", "POSITIVE", resulted_on=w.day.isoformat()),
    )
    second = await w.one("quarantine_brucellosis_confirm")
    w.at(33)
    await w.dies(g1)
    assert set(await _late_duties(w)) == {second.id}
    w.at(63)
    assert set(await _late_duties(w)) == {second.id}
    w.at(64)
    assert await _late_duties(w) == {}


async def test_a_scan_typed_after_she_kidded_conflicts_with_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F8: scanned on day 30 at 145 days, she kids on day 34 and the form is
    typed on day 35. The scan came before the kidding: no note, no review."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(2, "F", 24)
    await w.seller_says(g1, 115)
    w.at(34)
    await w.kids(g1, "F")
    w.at(35)
    saved = await w.visit(scans={g1: pregnant(145, 1)}, on=w.d(30))
    assert saved["notes"] == {}
    assert await w.asked_of(g1, "quarantine_scan_review") == []


async def test_no_duty_is_linked_to_a_dead_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-94 (EC13, IR41): her day-30 scan, blood and findings typed after she
    died are saved and ask nothing of her."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy(2, "F", 30)
    w.at(2)
    await w.arrival([goat_row(g1, age_months="30"), goat_row(g2, age_months="30")], on=BOUGHT)
    w.at(31)
    await w.dies(g1)
    w.at(32)
    duty = await w.one(VISIT)
    rows: list[JsonObject] = [
        {"animal_id": g1, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]},
        {"animal_id": g1, "kind": "PREGNANCY_SCAN", "results": [pregnant(90)]},
        {"animal_id": g2, "kind": "SERUM", "results": [lab("RBPT", "NEGATIVE")]},
        {"animal_id": g2, "kind": "PREGNANCY_SCAN", "results": [OPEN_SCAN]},
    ]
    saved = await w.samples(duty.id, rows, on=w.d(30), sexes_apart=True)
    assert saved["task_status"] == "DONE"
    assert await _pending_of(g1) == []


async def test_the_day_1_check_of_a_goat_that_died_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-94 (EC13): late in pregnancy, feverish, with mouth sores, and dead
    before the check was typed: her row is kept, and no duty is hers."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3) = await w.buy(3, "F", 24)
    w.at(2)
    await w.dies(g1)
    seen = goat_row(
        g1,
        age_months="24",
        visibly_late_pregnant=True,
        findings=["ORF"],
        temperature_c="40.8",
        hold_signs=["COUGH"],
    )
    check = await w.arrival([seen, goat_row(g2), goat_row(g3)], on=BOUGHT)
    assert g1 in {row["animal_id"] for row in check["inspection"]["checks"]}
    assert await _pending_of(g1) == []


@pytest.mark.parametrize("with_her", [False, True])
async def test_the_pool_of_the_goats_left_after_a_day_1_death(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, with_her: bool
) -> None:
    """P5-95 (EC15): three arrived, one died: a pool of the two that are left is
    a pool of 'every goat', and she may be named in it too."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3) = await w.buy(3)
    w.at(2)
    await w.dies(g3)
    duty = await w.one("quarantine_dung_sample")
    shown = await client.get(
        "/api/health/test-results",
        params={"task_id": duty.id, "on": BOUGHT.isoformat()},
        headers=w.headers,
    )
    (ask,) = [row for row in shown.json()["asks"] if row["animal_id"] is None]
    assert (ask["pool_size"], ask["pool_left"]) == (2, [g3])
    pooled = [g1, g2, g3] if with_her else [g1, g2]
    row: JsonObject = {
        "animal_id": None,
        "kind": "FEC_POOLED",
        "pool_animal_ids": pooled,
        "results": [POOL_OK],
    }
    named = await w.samples(duty.id, [row], on=BOUGHT)
    assert named["samples"][-1]["pool_animal_ids"] == pooled


# ---------------------------------------------------------------------------
# A corrected check (S1, V2, V7, V13)
# ---------------------------------------------------------------------------
async def test_a_corrected_check_keeps_what_was_seen_on_the_goat_that_left(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-38 (V2, ECm1): her weight, her own age, her findings and the vet's
    clearance come over from the voided check."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    rows = [goat_row(g1, age_months="14", weight_kg="25.5", findings=["TICKS"]), goat_row(g2)]
    check = await w.arrival(rows)
    w.at(2)
    await w.dies(g1)
    await w.void_check(check, "The second goat's weight was mistyped")
    page = await w.batch_page()
    assert page["voided_arrival"]["id"] == check["inspection"]["id"]
    assert page["voided_arrival"]["inspected_on"] == BOUGHT.isoformat()
    again = await w.arrival([goat_row(g2, weight_kg="26")], on=BOUGHT)
    assert {row["animal_id"] for row in again["inspection"]["checks"]} == {g1, g2}
    assert [row["kind"] for row in again["findings"]] == ["TICKS"]
    async with get_sessionmaker()() as db:
        weights = list(
            (
                await db.execute(select(WeightRecord.weight_kg).where(WeightRecord.animal_id == g1))
            ).scalars()
        )
    assert [float(weight) for weight in weights] == [25.5]
    assert (await w.goat(g1)).own_age_recorded_on == BOUGHT
    assert len(await w.tasks("quarantine_skin_treatment")) == 1


async def test_a_voided_check_gives_back_the_age_known_before_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-53 (V7): a kid entered with her own age of 40 days keeps it when the
    check that typed an age is voided: she is not on the four-drug list."""
    w = await World.start(client, monkeypatch)
    bought = await client.post(
        "/api/animals",
        json={
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "estimated_dob": (BOUGHT - timedelta(days=40)).isoformat(),
            "purchase_date": BOUGHT.isoformat(),
            "purchase_price": 3000,
            "seller_name": "Market",
        },
        headers=w.headers,
    )
    assert bought.status_code == 201, bought.text
    kid = int(bought.json()["id"])
    batch = (await w.goat(kid)).purchase_batch_id
    assert batch is not None
    w.batch, w.goats = batch, [kid]
    row = goat_row(kid, weight_kg="7.5", weight_confirmed=True)
    check = await w.arrival([{**row, "age_months": "1.3"}])
    await w.void_check(check)
    await w.arrival([row], on=BOUGHT)
    w.at(4)
    listed, _left = await w.listed(await step(batch, "quarantine_deworm"))
    assert listed == []


@pytest.mark.parametrize("new_sign", [False, True])
async def test_the_vets_answers_survive_a_correction(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, new_sign: bool
) -> None:
    """P5-59 (V13, IR34): the fever visit done and the lameness cleared stand
    for the same facts; a cough added by the correction asks the vet again."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    row = goat_row(g1, temperature_c="40.6", findings=["LAMENESS"])
    check = await w.arrival([row, goat_row(g2)])
    await w.finish(FEVER)
    await w.clear(int(check["findings"][0]["id"]), "Sound")
    await w.void_check(check, "The second goat's weight was mistyped")
    signs: JsonObject = {"hold_signs": ["COUGH"]} if new_sign else {}
    await w.arrival([{**row, **signs}, goat_row(g2, weight_kg="25.5")], on=BOUGHT)
    assert [key for key, _day in await w.asked(FEVER, FINDING)] == ([FEVER] if new_sign else [])


async def test_a_check_and_a_visit_stay_once_the_batch_has_left(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-38 (VRm1): nothing of a released batch comes back on the board."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(2, "F", 24)
    check = await w.arrival([goat_row(goat, age_months="24") for goat in goats])
    w.at(30)
    await w.visit()
    w.at(45)
    await w.rest_done()
    released = await w.release()
    assert released.status_code == 200, released.text
    page = await w.batch_page()
    assert [row["can_void"] for row in page["inspections"]] == [False, False]
    assert {row["left_on"] for row in page["goats"]} == {w.day.isoformat()}
    refused = await client.post(
        f"/api/quarantine/arrival-inspections/{check['inspection']['id']}/void",
        json={"reason": "Too late"},
        headers=w.headers,
    )
    assert refused.status_code == 409, refused.text
    assert (await _void_visit(w)).status_code == 409
    assert await w.tasks("quarantine_arrival_inspection", VISIT) == []


# ---------------------------------------------------------------------------
# The day-30 answer put right (V14, EC16)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("dated", [True, False])
async def test_the_visits_wrong_answer_is_put_right_for_its_own_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, dated: bool
) -> None:
    """P5-60 (V14, EC16): voided on day 33 and answered again, with day 30 or
    with no date sent: the visit keeps its day, so its empty scans still certify
    the does and their goat pox is planned. No row is asked again."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(2, "F", 20)
    await w.arrival([goat_row(goat, age_months="20") for goat in goats])
    await w.worked(25)
    w.at(30)
    await w.visit(apart=False)
    w.at(33)
    assert (await _void_visit(w)).status_code == 200
    duty = await w.one(VISIT)
    form = await w.page(duty.id)
    assert (form["open_asks"], form["needs_sexes_apart"], form["visit_on"]) == (
        [],
        True,
        w.d(30).isoformat(),
    )
    body: JsonObject = {"task_id": duty.id, "rows": [], "sexes_apart": True}
    if dated:
        body["sampled_on"] = w.d(30).isoformat()
    answered = await client.post("/api/health/test-results/samples", json=body, headers=w.headers)
    assert answered.status_code == 200, answered.text
    assert answered.json()["task_status"] == "DONE"
    (visit,) = [row for row in (await w.batch_page())["inspections"] if row["kind"] == "VET_VISIT"]
    assert (visit["inspected_on"], visit["sexes_apart"]) == (w.d(30).isoformat(), True)
    await w.sweep(34)
    pox = await w.tasks("quarantine_catch_up_goat_pox", "quarantine_goat_pox_open_females")
    assert sorted(goat for task in pox for goat in listed_on(task)) == goats


async def test_no_other_duty_is_answered_without_a_sample(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-60: an empty form is the visit's answer alone."""
    w = await World.start(client, monkeypatch)
    await w.buy()
    duty = await w.one("quarantine_dung_sample")
    empty = await client.post(
        "/api/health/test-results/samples",
        json={"task_id": duty.id, "sampled_on": w.day.isoformat(), "rows": []},
        headers=w.headers,
    )
    assert empty.status_code == 422, empty.text


# ---------------------------------------------------------------------------
# A 'No' asks somebody to act (F9)
# ---------------------------------------------------------------------------
async def test_a_no_to_males_apart_pens_the_grown_males(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-27 (F9, R3, OD-3): males of 14 and 5 months beside a grown doe, not
    the one of 3 months; the corrected answer takes the duties back; the
    day-30 'No' asks again."""
    w = await World.start(client, monkeypatch)
    _males, (old, five, three) = await w.buy(3)
    for goat, months in ((old, 14), (five, 5), (three, 3)):
        await own_age(goat, add_months(BOUGHT, -months), BOUGHT)
    males = w.batch
    does, (doe,) = await w.buy(1, "F", 24)
    rows = [goat_row(goat, weight_confirmed=True) for goat in (old, five, three)]
    check = await w.arrival(rows, batch=males, sexes_apart=False)
    assert sorted(task.animal_id or 0 for task in await w.tasks(SEPARATE)) == [old, five]
    await w.void_check(check, "They were apart")
    await w.arrival(rows, batch=males, sexes_apart=True)
    assert await w.tasks(SEPARATE) == []
    w.at(30)
    w.batch, w.goats = does, [doe]
    await w.visit(apart=False)
    assert {old, five} <= {task.animal_id for task in await w.tasks(SEPARATE)}


async def test_a_no_to_males_apart_asks_nothing_of_a_shed_of_males(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-27 (F9): there is no female to keep them from."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy()
    await w.arrival([goat_row(goat) for goat in goats], sexes_apart=False)
    assert await w.tasks(SEPARATE) == []


async def test_a_no_to_the_footbath_asks_it_the_next_morning(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-27, P5-97 (F9): due the next day, the crew's Done, and the release
    waits for it; the corrected answer takes it back."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy()
    rows = [goat_row(goat) for goat in goats]
    check = await w.arrival(rows, footbath_done=False)
    assert await w.asked(FOOTBATH) == [(FOOTBATH, 2)]
    await w.void_check(check, "It was done")
    await w.arrival(rows, footbath_done=True)
    assert await w.tasks(FOOTBATH) == []
    check = await w.batch_page()
    live = next(row for row in check["inspections"] if row["kind"] == "ARRIVAL")
    await w.void_check({"inspection": live}, "It was not done after all")
    await w.arrival(rows, footbath_done=False)
    duty = await w.one(FOOTBATH)
    w.at(45)
    async with get_sessionmaker()() as db:
        for task in (
            await db.execute(
                select(Task).where(
                    Task.purchase_batch_id == w.batch,
                    Task.status == "PENDING",
                    Task.id != duty.id,
                    Task.title_key != "quarantine_release_males",
                )
            )
        ).scalars():
            task.status = "DONE"
            task.completed_at = task.created_at
        await db.commit()
    held = await w.release()
    assert held.status_code == 409, held.text
    done = await w.done(duty.id)
    assert done.status_code == 200, done.text
    assert await w.tasks(FOOTBATH) == []


# ---------------------------------------------------------------------------
# Scouring kids (W10)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("days", "asked"),
    [(20, False), (21, True), (150, True), (190, False), (None, True)],
)
async def test_a_scouring_bought_kid_is_shown_to_the_vet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, days: int | None, asked: bool
) -> None:
    """P5-37 (W10, R4): from 3 weeks to under 6 months; one of unknown age is
    asked for her age first."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy(2, "F", 3)
    if days is not None:
        await own_age(g1, BOUGHT - timedelta(days=days), BOUGHT)
    sick = goat_row(g1, weight_kg="8", weight_confirmed=True, hold_signs=["DIARRHOEA"])
    await w.arrival([sick, goat_row(g2, weight_kg="8", weight_confirmed=True)])
    duties = await w.tasks(SCOURS)
    assert [task.animal_id for task in duties] == ([g1] if asked else [])
    if asked:
        (duty,) = duties
        args = duty.title_args or {}
        assert (duty.due_date, args["batch_id"]) == (BOUGHT, w.batch)
        assert bool(args.get("age_unknown")) is (days is None)
        assert ("her age is not known" in duty.title) is (days is None)
        board = (await client.get("/api/tasks", headers=w.headers)).json()
        row = next(
            item
            for item in (*board["overdue"], *board["today"], *board["upcoming"])
            if item["id"] == duty.id
        )
        assert (
            row["treatment_record_url"]
            == f"/health/quarantine/{w.batch}?task_id={duty.id}&goat={duty.animal_id}"
        )
        assert row["requires_form"] is False


async def test_two_scouring_kids_have_the_pen_treated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-37 (W10): the kid programme's own rule: two or more, the whole pen."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3, "M", 3)
    rows = [
        goat_row(
            goat,
            age_months="3",
            weight_kg="8",
            weight_confirmed=True,
            hold_signs=[] if index == 2 else ["DIARRHOEA"],
        )
        for index, goat in enumerate(goats)
    ]
    await w.arrival(rows)
    duties = await w.tasks(SCOURS)
    assert [task.animal_id for task in duties] == goats[:2]
    assert [(task.title_args or {}).get("pen") for task in duties] == [True, True]


# ---------------------------------------------------------------------------
# Findings and the shed's treatment (R12, RCm6)
# ---------------------------------------------------------------------------
async def test_an_itchy_goat_the_vet_cleared_brings_no_shed_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-88 (RCm6): the scraping was negative and the vet cleared her; with a
    live positive scraping the course stands whatever was cleared."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    check = await w.arrival([goat_row(g1, findings=["ITCHY_CRUSTED"]), goat_row(g2)])
    read = await w.sampled(
        "quarantine_skin_scraping", g1, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "NEGATIVE")
    )
    asked = await w.one(FINDING)
    assert asked.animal_id == g1
    await w.clear(int(check["findings"][0]["id"]), "Dry skin only")
    assert await w.tasks("quarantine_skin_treatment", FINDING) == []
    await w.enter_again(read, lab("SKIN_SCRAPING", "POSITIVE"))
    assert len(await w.tasks("quarantine_skin_treatment")) == 1


async def test_the_day_30_form_takes_her_eyelid_and_body_score(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-84 (RC15): the visit's scores are saved with the samples and shown."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, _g2) = await w.buy(2, "F", 24)
    w.at(30)
    await w.visit(scores=[{"animal_id": g1, "famacha": 4, "bcs": 2.0}])
    page = await w.batch_page()
    (visit,) = [row for row in page["inspections"] if row["kind"] == "VET_VISIT"]
    scores = {row["animal_id"]: (row["famacha"], float(row["bcs"])) for row in visit["checks"]}
    assert scores == {g1: (4, 2.0)}


async def test_only_the_owner_pools_dung_for_johnes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-84 (RR9, OD-19 part 2): his choice for five goats; a positive pool
    asks each member her own stored sample."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(5, "F", 24)
    duty = await w.one("quarantine_dung_sample")
    pool: JsonObject = {"animal_id": None, "kind": "JOHNES_FAECES", "pool_animal_ids": goats}
    manager = await worker_headers(client, w.headers, "MANAGER", "manager@farm.in")
    body = {"task_id": duty.id, "sampled_on": w.day.isoformat(), "rows": [pool]}
    refused = await client.post("/api/health/test-results/samples", json=body, headers=manager)
    assert refused.status_code == 422 and "owner" in refused.text
    taken = await w.samples(duty.id, [pool])
    w.at(12)
    await w.results(
        int(sample_of(taken, None, "JOHNES_FAECES")["id"]), [lab("JOHNES_PCR", "POSITIVE")]
    )
    retests = await w.tasks("quarantine_johnes_retest")
    assert sorted(goat for task in retests for goat in listed_on(task)) == goats


async def test_the_goats_of_a_batch_are_read_in_id_order(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batch page lists the goats that left too, with the day."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3)
    w.at(4)
    await w.dies(goats[1])
    rows = (await w.batch_page())["goats"]
    assert [row["animal_id"] for row in rows] == goats
    assert [row["left_on"] for row in rows] == [None, w.day.isoformat(), None]
    async with get_sessionmaker()() as db:
        assert (await db.get_one(Animal, goats[1])).status == "DEAD"
