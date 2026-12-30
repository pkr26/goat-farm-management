"""quarantine-v2 round B, repair 1: the remaining rows of the repair plan's
test matrix.

* RB-06: voids replay a goat's brucellosis case (the arrival check's
  orchitis, then the RBPT that made her a reactor).
* RB-42: the inspection and sample void routes keep to their farm (404,
  nothing written).
* RB-59 (IR17): no round-B rule reads a step's wall-clock creation time; a
  drench step's trigger and a treatment step's first day are its stored days.
* RB-66 (IR16): an arrival group's re-drench re-plans the other batch's
  live catch-ups in the same request.
* RB-68: the mange course counts her live injection days (a same-day
  duplicate and a leave-out are no treatment).
* RB-79: a mange repeat's refusal names each goat's need (INJECTION,
  REPEAT_GAP with the day doses count from).
* RB-82: the real health records (a pen pour-on with its tick count, a
  goat's injection) close the ward skin step and the mange step.
* RB-85 (pure): a false-positive reactor's later RBPT with a negative
  confirmation on the same serum leaves no OPEN case; a day later it opens a
  post-false-positive case that one negative confirmation closes.

Every flow runs through the API on pinned business days.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import AnimalTestSample, PurchaseBatch, QuarantineInspection, Task
from app.services.brucellosis_case import CaseEvidence, Serology, judge_serum, replay
from app.services.quarantine_steps import drench_trigger
from app.services.quarantine_treatments import mange_injection_days, treat_from

from .conftest import owner_with_farm
from .quarantine_v2_b_helpers import (
    arrival,
    buy_on,
    complete,
    duties,
    force_created_at,
    goat_row,
    investigations_of,
    lab,
    record_event,
    samples,
    treat,
    void_result,
)
from .quarantine_v2_helpers import day_of, farm, goat_steps, pin
from .test_cadence import age_farm_creation
from .type_helpers import Headers

BOUGHT = date(2027, 3, 1)
BACKEND = Path(__file__).resolve().parents[1]


def d(number: int) -> date:
    return day_of(BOUGHT, number)


def _result(response: dict[str, Any], test: str) -> int:
    for sample in response["samples"]:
        for row in sample["results"]:
            if row["test"] == test and row["voided_at"] is None:
                return int(row["id"])
    raise AssertionError((test, response))


async def _confirmation_asks(batch_id: int, animal_id: int) -> list[Task]:
    """Her PENDING confirmation-type asks (a confirmation, a reconfirmation,
    or an RBPT step asking the confirmation with it)."""
    found: list[Task] = []
    for key in (
        "quarantine_brucellosis_confirm",
        "quarantine_brucellosis_reconfirm",
        "quarantine_brucellosis_rbpt",
    ):
        for task in await goat_steps(batch_id, key):
            args = task.title_args or {}
            if animal_id not in args.get("animal_ids", []):
                continue
            if key == "quarantine_brucellosis_rbpt" and args.get("confirm") is not True:
                continue
            found.append(task)
    return found


# ---------------------------------------------------------------------------
# RB-06: voids replay the case
# ---------------------------------------------------------------------------
async def test_rb06_voids_replay_an_orchitis_reactor_case(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ORCHITIS at arrival, then RBPT POSITIVE on day 2. Voiding the arrival
    check leaves one OPEN reactor case from day 2, with its keep-apart duty
    and one pending confirmation ask; voiding the RBPT then leaves no live
    case, and its untouched keep-apart duty and asks are skipped."""
    headers, farm_id = await farm(client)
    batch_id, (swollen, mate) = await buy_on(
        client,
        headers,
        monkeypatch,
        BOUGHT,
        count=2,
        sex="M",
        purpose="BREEDING_SIRE",
        avg_age_months=18,
    )
    checked = await arrival(
        client,
        headers,
        batch_id,
        [goat_row(swollen, findings=["ORCHITIS"]), goat_row(mate)],
        on=BOUGHT,
    )
    (first,) = await goat_steps(batch_id, "quarantine_brucellosis_rbpt")
    day2 = pin(monkeypatch, d(2))
    taken = await samples(
        client,
        headers,
        first.id,
        [{"animal_id": swollen, "kind": "SERUM", "results": [lab("RBPT", "POSITIVE")]}],
        on=day2,
    )
    rbpt = _result(taken, "RBPT")

    voided = await client.post(
        f"/api/quarantine/inspections/{checked['inspection']['id']}/void",
        json={"reason": "Wrong buck's row"},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    live = [row for row in await investigations_of(swollen) if row.voided_at is None]
    assert [(row.status, row.started_on) for row in live] == [("OPEN", day2)]
    (case,) = live
    async with get_sessionmaker()() as db:
        from app.services.brucellosis_case import is_reactor_case

        assert await is_reactor_case(db, case)
    isolate = [
        task for task in await duties(farm_id, "brucellosis_isolate") if task.animal_id == swollen
    ]
    assert len(isolate) == 1
    assert isolate[0].title_args["investigation_id"] == case.id
    asks = await _confirmation_asks(batch_id, swollen)
    assert len(asks) == 1, [(task.title_key, task.title_args) for task in asks]
    assert asks[0].title_args["investigation_id"] == case.id

    await void_result(client, headers, rbpt)
    assert [row for row in await investigations_of(swollen) if row.voided_at is None] == []
    assert not [t for t in await duties(farm_id, "brucellosis_isolate") if t.animal_id == swollen]
    skipped = [
        task
        for task in await duties(farm_id, "brucellosis_isolate", status="SKIPPED")
        if task.animal_id == swollen
    ]
    assert len(skipped) == 1
    assert await _confirmation_asks(batch_id, swollen) == []


# ---------------------------------------------------------------------------
# RB-42: the void routes keep to their farm
# ---------------------------------------------------------------------------
async def test_rb42_another_farms_inspection_and_sample_voids_are_404(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Farm B's owner voiding farm A's arrival check (either route) or farm
    A's sample: 404, and nothing is written."""
    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=1, sex="M")
    checked = await arrival(
        client, headers, batch_id, [goat_row(goats[0], findings=["ITCHY_CRUSTED"])], on=BOUGHT
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    taken = await samples(
        client,
        headers,
        scraping.id,
        [{"animal_id": goats[0], "kind": "SKIN_SCRAPING", "tests": ["SKIN_SCRAPING"]}],
        on=BOUGHT,
    )
    sample_id = int(taken["samples"][0]["id"])
    inspection_id = int(checked["inspection"]["id"])
    other: Headers = await owner_with_farm(
        client, email="rb42-other@farm.in", farm_name="Beta Farm"
    )
    await age_farm_creation(int(other["X-Farm-Id"]), date(2024, 1, 1))
    for path in (
        f"/api/quarantine/inspections/{inspection_id}/void",
        f"/api/quarantine/arrival-inspections/{inspection_id}/void",
        f"/api/health/test-results/samples/{sample_id}/void",
    ):
        answer = await client.post(path, json={"reason": "Not mine"}, headers=other)
        assert answer.status_code == 404, (path, answer.text)
    async with get_sessionmaker()() as db:
        inspection = await db.get(QuarantineInspection, inspection_id)
        assert inspection is not None and inspection.voided_at is None
        sample = await db.get(AnimalTestSample, sample_id)
        assert sample is not None and sample.voided_at is None


# ---------------------------------------------------------------------------
# RB-59: no rule reads a step's wall-clock creation time (IR17)
# ---------------------------------------------------------------------------
_ROUND_B_SERVICES = (
    "app/services/test_results.py",
    "app/services/bars.py",
    "app/services/brucellosis_case.py",
    "app/services/quarantine_arrival.py",
    "app/services/quarantine_counts.py",
    "app/services/quarantine_drench_chains.py",
    "app/services/quarantine_plan.py",
    "app/services/quarantine_steps.py",
    "app/services/quarantine_treatments.py",
    "app/services/quarantine_ward_checks.py",
    "app/services/weights.py",
)


def test_rb59_no_round_b_rule_reads_created_at() -> None:
    """A census: the round-B services never read a row's created_at (a step
    made late, or on another day's sweep, judges exactly as one made on its
    business day)."""
    offenders = [
        f"{path}:{number}"
        for path in _ROUND_B_SERVICES
        for number, line in enumerate((BACKEND / path).read_text().splitlines(), start=1)
        if re.search(r"\bcreated_at\b", line)
    ]
    assert offenders == []


def test_rb59_stored_days_decide_triggers_and_first_days() -> None:
    """A re-drench and a fluke drench count from their stored trigger, else
    their due date; a treatment step's first day is its stored treat_from,
    else its due date: never the wall-clock creation time."""
    batch = PurchaseBatch(date=BOUGHT)
    late = datetime(2027, 4, 30, 6, 0)
    redrench = Task(
        title_key="quarantine_redrench",
        due_date=d(25),
        created_at=late,
        title_args={"trigger_on": d(19).isoformat()},
    )
    assert drench_trigger(redrench, batch, "Asia/Kolkata") == d(19)
    fluke = Task(
        title_key="quarantine_fluke_drench", due_date=d(18), created_at=late, title_args={}
    )
    assert drench_trigger(fluke, batch, "Asia/Kolkata") == d(18)
    catch_up = Task(title_key="quarantine_drench_catch_up", due_date=d(11), created_at=late)
    assert drench_trigger(catch_up, batch, "Asia/Kolkata") == BOUGHT + timedelta(days=1)
    skin = Task(
        title_key="quarantine_skin_treatment",
        due_date=d(2),
        created_at=late,
        title_args={"treat_from": BOUGHT.isoformat()},
    )
    assert treat_from(skin) == BOUGHT
    mange = Task(title_key="quarantine_mange_treatment", due_date=d(3), created_at=late)
    assert treat_from(mange) == d(3)


# ---------------------------------------------------------------------------
# RB-68, RB-79: the mange course and the repeat's needs
# ---------------------------------------------------------------------------
async def _mange_pair(
    client: httpx.AsyncClient, headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, list[int], dict[int, Task]]:
    """Two bucks with itchy crusted skin and positive scrapings on day 2:
    each one's mange treatment step (one per positive scraping)."""
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    await arrival(
        client,
        headers,
        batch_id,
        [goat_row(goat, findings=["ITCHY_CRUSTED"]) for goat in goats],
        on=BOUGHT,
    )
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    pin(monkeypatch, d(2))
    await samples(
        client,
        headers,
        scraping.id,
        [
            {
                "animal_id": goat,
                "kind": "SKIN_SCRAPING",
                "results": [lab("SKIN_SCRAPING", "POSITIVE")],
            }
            for goat in goats
        ],
        on=d(2),
    )
    mange = {
        task.title_args["animal_ids"][0]: task
        for task in await goat_steps(batch_id, "quarantine_mange_treatment")
    }
    assert sorted(mange) == sorted(goats)
    return batch_id, goats, mange


async def _repeats(batch_id: int) -> dict[int, Task]:
    found: dict[int, Task] = {}
    for task in await goat_steps(batch_id, "quarantine_mange_repeat"):
        for goat in task.title_args["animal_ids"]:
            found[goat] = task
    return found


async def test_rb68_the_mange_course_counts_her_injection_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two injections on one day are one treatment: her repeat is treatment
    2, due 14 days after it. A goat the owner left out of her DONE step has
    no treatment and no repeat. Her live injection days are the course
    count."""
    headers, farm_id = await farm(client)
    batch_id, (treated, left_out), mange = await _mange_pair(client, headers, monkeypatch)
    for product in ("Ivermectin injection 1%", "Ivomec"):
        await treat(farm_id, treated, ["ivermectin"], d(2), product=product, route="SC")
    assert (await complete(client, headers, mange[treated].id)).status_code == 200
    left = await client.post(
        f"/api/quarantine/steps/{mange[left_out].id}/leave-out",
        json={"animal_id": left_out, "reason": "Under the label's minimum age"},
        headers=headers,
    )
    assert left.status_code == 200, left.text
    done = await complete(client, headers, mange[left_out].id)
    assert done.status_code == 200, done.text
    repeats = await _repeats(batch_id)
    assert sorted(repeats) == [treated]
    assert repeats[treated].title_args["treatment"] == 2
    assert repeats[treated].due_date == d(16)
    async with get_sessionmaker()() as db:
        from app.models import Animal

        goat = await db.get(Animal, treated)
        other = await db.get(Animal, left_out)
        assert goat is not None and other is not None
        assert await mange_injection_days(db, goat) == [d(2)]
        assert await mange_injection_days(db, other) == []


async def test_rb79_a_mange_repeat_names_each_goats_need(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G and H, both injected on day 2, each have a repeat. G then has only
    an oral ivermectin drench: INJECTION. H has a second injection 7 days
    after her first: REPEAT_GAP, counted from day 23 (repair 5, S6: her LAST
    dose + 14, no longer her first's), with the step's wall-clock creation
    moved later (IR17)."""
    headers, farm_id = await farm(client)
    batch_id, (g, h), mange = await _mange_pair(client, headers, monkeypatch)
    for goat in (g, h):
        await treat(farm_id, goat, ["ivermectin"], d(2), product="Ivermectin injection", route="SC")
        assert (await complete(client, headers, mange[goat].id)).status_code == 200
    repeats = await _repeats(batch_id)
    assert sorted(repeats) == sorted([g, h])
    await treat(
        farm_id,
        g,
        ["ivermectin"],
        d(16),
        product="Ivermectin oral",
        event_type="DEWORMING",
        route="ORAL",
    )
    await treat(farm_id, h, ["ivermectin"], d(9), product="Ivermectin injection", route="SC")
    pin(monkeypatch, d(16))
    found: dict[int, tuple[str, str]] = {}
    for goat in (g, h):
        await force_created_at(repeats[goat].id, datetime(2027, 4, 2, 6, 0))
        refused = await complete(client, headers, repeats[goat].id)
        assert refused.status_code == 409, refused.text
        body = refused.json()
        assert body["reason"] == "TREATMENT_RECORD_REQUIRED"
        params = body["params"]
        assert len(params["tags"]) == len(params["needs"]) == len(params["need_from"]) == 1
        found[goat] = (params["needs"][0], params["need_from"][0])
    assert found[g][0] == "INJECTION"
    assert found[h] == ("REPEAT_GAP", d(23).isoformat())


# ---------------------------------------------------------------------------
# RB-85 (pure): a known false-positive reactor's later RBPT
# ---------------------------------------------------------------------------
def _day(number: int) -> date:
    return d(number)


def _serum(sample: int, on: int, *found: tuple[str, str]) -> Serology:
    return judge_serum(
        sample,
        _day(on),
        [(test, outcome, sample * 10 + index) for index, (test, outcome) in enumerate(found)],
    )


def test_rb85_a_false_positive_reactors_later_rbpt() -> None:
    """RBPT positive on day 30, iELISA negatives on days 31 and 61: closed
    NEGATIVE. (Her kidding on day 40 is no evidence of the case.) A
    post-partum RBPT positive on day 75 with an iELISA negative on the same
    serum leaves no OPEN case; with the iELISA a day later it opens a
    post-false-positive case that the one negative confirmation closes (no
    new 30-day pair either way)."""
    first = (
        _serum(1, 30, ("RBPT", "POSITIVE")),
        _serum(2, 31, ("IELISA", "NEGATIVE")),
        _serum(3, 61, ("IELISA", "NEGATIVE")),
    )
    same = replay(
        CaseEvidence(
            serologies=(*first, _serum(4, 75, ("RBPT", "POSITIVE"), ("IELISA", "NEGATIVE")))
        )
    )
    # The same-day trigger opens her post-false-positive case and its own
    # negative confirmation closes it the same day: nothing stays open.
    assert not [episode for episode in same if episode.is_open]
    assert [(episode.status, episode.start, episode.closed_on) for episode in same] == [
        ("NEGATIVE", _day(30), _day(61)),
        ("NEGATIVE", _day(75), _day(75)),
    ]
    later = replay(
        CaseEvidence(
            serologies=(
                *first,
                _serum(4, 75, ("RBPT", "POSITIVE")),
                _serum(5, 76, ("IELISA", "NEGATIVE")),
            )
        )
    )
    assert [(episode.status, episode.start) for episode in later] == [
        ("NEGATIVE", _day(30)),
        ("NEGATIVE", _day(75)),
    ]
    assert later[1].post_false_positive
    assert later[1].closed_on == _day(76)
    pending = replay(CaseEvidence(serologies=(*first, _serum(4, 75, ("RBPT", "POSITIVE")))))
    assert [(episode.status, episode.start) for episode in pending] == [
        ("NEGATIVE", _day(30)),
        ("OPEN", _day(75)),
    ]


# ---------------------------------------------------------------------------
# RB-82: the real records close the ward and mange steps
# ---------------------------------------------------------------------------
async def test_rb82_real_health_records_close_the_ward_and_mange_steps(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ward's pour-on recorded on the quarantine pen (bucket scope, with
    its tick count) and the mange injection recorded on the goat (animal
    scope), both through POST /api/health/events: coverage reads those rows
    (route, substances, dose day, the farm's own dose) and both steps close."""
    from .medicine_fu_01_helpers import counted, cypermethrin_product
    from .medicine_register_helpers import register_product
    from .quarantine_v2_helpers import steps

    headers, _farm_id = await farm(client)
    batch_id, goats = await buy_on(client, headers, monkeypatch, BOUGHT, count=5, sex="M")
    await arrival(
        client,
        headers,
        batch_id,
        [
            goat_row(goats[0], findings=["TICKS", "ITCHY_CRUSTED"]),
            *(goat_row(goat) for goat in goats[1:]),
        ],
        on=BOUGHT,
    )
    (skin,) = [
        task for task in await steps(batch_id) if task.title_key == "quarantine_skin_treatment"
    ]
    (scraping,) = await goat_steps(batch_id, "quarantine_skin_scraping")
    day2 = pin(monkeypatch, d(2))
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
        on=day2,
    )
    (mange,) = await goat_steps(batch_id, "quarantine_mange_treatment")
    pour_on = await cypermethrin_product(client, headers)
    injection = await register_product(
        client, headers, "Ivermectin injection 1%", route="SC", ingredients=[("ivermectin", 10)]
    )
    pen = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": sorted(goats),
            "type": "TREATMENT",
            "date": day2.isoformat(),
            "route": "TOPICAL",
            "tick_check": counted(goats, [10, 8, 6, 9, 7]),
            "product_ids": [pour_on],
        },
        headers=headers,
    )
    assert pen.status_code == 201, pen.text
    await record_event(
        client,
        headers,
        scope="animal",
        animal_id=goats[0],
        type="TREATMENT",
        date=day2.isoformat(),
        product_ids=[int(injection["id"])],
        vet_name="Dr Rao",
        prescription_ref="RX-2",
    )
    for task in (skin, mange):
        done = await complete(client, headers, task.id)
        assert done.status_code == 200, (task.title_key, done.text)


# ---------------------------------------------------------------------------
# RB-66: the arrival group is re-planned in the same request (IR16)
# ---------------------------------------------------------------------------
async def test_rb66_a_group_redrench_re_dates_the_other_batchs_live_catch_ups(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B1 and B2 are bought the same day. B2's goat marked FAMACHA 4-5 on
    day 11 is owed PPR and goat pox on day 25. B1's positive day-18 count
    books the group's re-drench on B1 and B2 (day 25), and the same samples
    request moves B2's live catch-ups off the drench to day 32."""
    from .quarantine_v2_b_helpers import count
    from .quarantine_v2_helpers import drench_all, listed_on, mark, record_reviewed, step

    headers, _farm_id = await farm(client)
    b1, ones = await buy_on(client, headers, monkeypatch, BOUGHT, count=2, sex="M")
    b2, twos = await buy_on(client, headers, monkeypatch, BOUGHT, count=3, sex="M")
    pin(monkeypatch, d(4))
    for batch in (b1, b2):
        await drench_all(client, headers, batch, d(4))
    day11 = pin(monkeypatch, d(11))
    anaemic = twos[0]
    await mark(
        client, headers, await step(b2, "quarantine_ppr_vaccine"), [anaemic], ["FAMACHA_4_5"]
    )
    for key in ("quarantine_ppr_vaccine", "quarantine_goat_pox_vaccine", "quarantine_fmd_vaccine"):
        duty = await step(b2, key)
        recorded = await record_reviewed(client, headers, b2, duty, on=day11)
        assert recorded.status_code == 201, (key, recorded.text)
    live = ("quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox")
    for key in live:
        booked = await goat_steps(b2, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [(d(25), [anaemic])], key
    day18 = pin(monkeypatch, d(18))
    counts = await step(b1, "quarantine_dung_counts")
    await samples(
        client,
        headers,
        counts.id,
        [
            {"animal_id": ones[0], "kind": "FEC", "results": [count(600)]},
            {"animal_id": ones[1], "kind": "FEC", "results": [count(0)]},
        ],
        on=day18,
    )
    for batch in (b1, b2):
        (redrench,) = await goat_steps(batch, "quarantine_redrench")
        assert redrench.due_date == d(25), batch
    for key in live:
        booked = await goat_steps(b2, key)
        assert [(task.due_date, listed_on(task)) for task in booked] == [(d(32), [anaemic])], key
