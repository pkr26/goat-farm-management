"""Repair 5 of quarantine-v2 round B: the shed's skin treatments, mange and tick fever.

Each goat's course is read from her own live doses and the live findings
(services/quarantine_settle), so a correction, a late Done, an early dose, a
second load or a kid born in the shed never asks a dose twice, and never
loses one (R58, R59, R61; IR22 to IR26).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import HealthEvent, TickCheck
from app.utils import utcnow

from .quarantine_v2_b_helpers import goat_row, lab
from .quarantine_v2_b_world import BOUGHT, MANGE_KEYS, SKIN_KEYS, World
from .quarantine_v2_helpers import listed_on
from .type_helpers import JsonObject

FIRST, REPEAT = SKIN_KEYS[:2]


async def _due_by_goat(w: World, *keys: str) -> dict[int, list[int | None]]:
    due: dict[int, list[int | None]] = {}
    for task in await w.tasks(*(keys or SKIN_KEYS)):
        for goat in listed_on(task):
            due.setdefault(goat, []).append(w.n(task.due_date))
    return due


async def _tick_check_failed(w: World, events: list[int], *, counted_on: date) -> None:
    """The pen's treatment recorded as one entry, its tick recheck FAILED."""
    async with get_sessionmaker()() as db:
        rows = [await db.get(HealthEvent, event) for event in events]
        treated = next(row for row in rows if row is not None)
        for row in rows:
            assert row is not None
            row.entry_id = min(events)
        await db.flush()
        db.add(
            TickCheck(
                farm_id=w.farm_id,
                entry_id=min(events),
                bucket="QUARANTINE",
                treated_on=treated.date,
                substances=["deltamethrin"],
                classes=["PYRETHROID"],
                answer="COUNTED",
                recheck_from=treated.date + timedelta(days=5),
                recheck_to=treated.date + timedelta(days=7),
                result="FAILED",
                efficacy_percent=Decimal("20"),
                counted_on=counted_on,
                application_ok=True,
                rechecked_at=utcnow(),
            )
        )
        await db.commit()


# ---------------------------------------------------------------------------
# The course follows the live finding and the live doses (S1, S3, S4, V2, V6)
# ---------------------------------------------------------------------------
async def test_ticks_of_a_goat_that_died_still_treat_the_shed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-38 (S1, V2): correcting a pen-mate's weight after she died."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    rows = [goat_row(g1, findings=["TICKS"]), goat_row(g2)]
    check = await w.arrival(rows)
    w.at(2)
    await w.dies(g1)
    await w.void_check(check, "g2's weight mistyped")
    await w.arrival(rows[1:], on=BOUGHT)
    assert listed_on(await w.one("quarantine_skin_treatment")) == [g2]


@pytest.mark.parametrize("case", ["both treatments given", "the ticks were a mistake"])
async def test_a_corrected_check_never_adds_a_shed_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """P5-40 (S3, S4, V6)."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    rows = [goat_row(g1, findings=["TICKS"]), goat_row(g2)]
    check = await w.arrival(rows)
    w.at(2)
    await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    assert await w.asked(*SKIN_KEYS) == [("quarantine_skin_repeat", 16)]
    if case == "both treatments given":
        w.at(16)
        await w.pour_on()
        await w.finish("quarantine_skin_repeat")
    w.at(17)
    await w.void_check(check)
    if case != "both treatments given":
        rows[0] = goat_row(g1)
    await w.arrival(rows, on=BOUGHT)
    assert await w.asked(*SKIN_KEYS) == []


async def test_the_other_loads_late_check_starts_no_new_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-40 (S3): two batches bought the same day; the second one's day-1
    check is typed on day 17, after the shed had both treatments."""
    w = await World.start(client, monkeypatch)
    first, males = await w.buy()
    second, others = await w.buy()
    await w.arrival([goat_row(males[0], findings=["TICKS"]), goat_row(males[1])], batch=first)
    for day, key in ((2, "quarantine_skin_treatment"), (16, "quarantine_skin_repeat")):
        w.at(day)
        await w.pour_on(*males, *others)
        await w.finish(key)
    w.at(17)
    await w.arrival(
        [goat_row(others[0], findings=["LICE"]), goat_row(others[1])], on=BOUGHT, batch=second
    )
    assert await w.asked(*SKIN_KEYS) == []


async def test_the_repeat_follows_the_corrected_treatment_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-52 (V6): the first treatment was typed for day 5 and given on day 9."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    w.at(9)
    events = await w.pour_on(on=w.d(5))
    await w.finish("quarantine_skin_treatment")
    for event in events:
        await w.void_event(event, "It was given on day 9")
    await w.pour_on(on=w.d(9))
    await w.sweep(10)
    assert await w.asked(*SKIN_KEYS) == [("quarantine_skin_repeat", 23)]


async def test_a_late_done_after_both_treatments_asks_no_third(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-52 (V6): dosed and recorded on days 2 and 16, Done tapped on day 16."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    w.at(2)
    await w.pour_on()
    w.at(16)
    await w.pour_on()
    for task in await w.tasks(*SKIN_KEYS):
        assert (await w.done(task.id)).status_code in (200, 409)
    await w.sweep(17)
    assert await w.asked(*SKIN_KEYS) == []


@pytest.mark.parametrize(
    ("closed_by", "status", "answer"),
    [("both goats treated", "DONE", 200), ("the ticks were a mistake", "SKIPPED", 409)],
)
async def test_a_tablets_done_that_arrives_after_the_duty_was_closed(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    closed_by: str,
    status: str,
    answer: int,
) -> None:
    """P5-70 (RRm11): the Done tapped offline on day 2 reaches the server on day
    3, after the sweep closed the duty. It is done when its goats were seen to,
    and still refused when nobody was owed it."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    check = await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    duty = await w.one("quarantine_skin_treatment")
    w.at(2)
    if status == "DONE":
        await w.pour_on()
    else:
        await w.void_check(check)
    await w.sweep(3)
    [closed] = await w.tasks("quarantine_skin_treatment", status=status)
    assert (closed.id, closed.completed_by_id) == (duty.id, None), closed_by
    late = await w.done(duty.id)
    assert late.status_code == answer, late.text
    if answer == 200:
        assert late.json()["status"] == "DONE"


async def test_a_corrected_check_dated_today_keeps_the_doses_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-40 (V7): the day-2 pour-on still counts for a check typed on day 5."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    rows = [goat_row(g1, findings=["TICKS"]), goat_row(g2)]
    check = await w.arrival(rows)
    w.at(2)
    await w.pour_on()
    w.at(5)
    await w.void_check(check)
    again = await client.post(
        f"/api/quarantine/batches/{w.batch}/arrival-inspection",
        json={"footbath_done": True, "sexes_apart": True, "goats": rows},
        headers=w.headers,
    )
    assert again.status_code == 200, again.text
    assert (await w.asked(*SKIN_KEYS))[-1] == ("quarantine_skin_repeat", 16)


async def test_a_mistaken_tick_answer_takes_its_repeat_with_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-40 (S4)."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    check = await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    w.at(2)
    await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    await w.void_check(check)
    assert await w.asked(*SKIN_KEYS) == []


async def test_a_dose_date_put_right_moves_the_repeat_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-52 (V6): typed for day 3, given on day 2."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    w.at(3)
    events = await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    assert await w.asked(*SKIN_KEYS) == [("quarantine_skin_repeat", 17)]
    for event in events:
        await w.void_event(event, "Given on 2 March")
    await w.pour_on(on=w.d(2))
    await w.sweep(4)
    assert await w.asked(*SKIN_KEYS) == [("quarantine_skin_repeat", 16)]


# ---------------------------------------------------------------------------
# No goat is asked twice within 14 days (S2, S6; IR25)
# ---------------------------------------------------------------------------
async def test_a_second_load_with_lice_is_treated_and_the_first_waits_its_14_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-39 (S2)."""
    w = await World.start(client, monkeypatch)
    _first, old = await w.buy()
    await w.arrival([goat_row(old[0], findings=["TICKS"]), goat_row(old[1])])
    w.at(2)
    await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    w.at(9)
    _second, new = await w.buy()
    await w.arrival([goat_row(new[0], findings=["LICE"]), goat_row(new[1])])
    assert await _due_by_goat(w) == {old[0]: [16], old[1]: [16], new[0]: [9], new[1]: [9]}


async def test_a_load_with_no_parasites_joins_the_sheds_repeat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-39 (S2): and gets its own second treatment 14 days after it."""
    w = await World.start(client, monkeypatch)
    _first, old = await w.buy()
    await w.arrival([goat_row(old[0], findings=["TICKS"]), goat_row(old[1])])
    w.at(2)
    await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    w.at(9)
    _second, new = await w.buy()
    await w.arrival([goat_row(goat) for goat in new])
    assert await _due_by_goat(w) == {goat: [16] for goat in (*old, *new)}
    w.at(16)
    await w.pour_on(*old, *new)
    await w.finish("quarantine_skin_repeat")
    assert await _due_by_goat(w) == {goat: [30] for goat in new}


async def test_the_treatment_at_unloading_is_the_first_of_the_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-39 (S2): poured on in the evening of day 1, checked on day 2."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.pour_on()
    w.at(2)
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    assert await _due_by_goat(w) == {g1: [15], g2: [15]}
    w.at(15)
    await w.pour_on()
    for task in await w.tasks(*SKIN_KEYS):
        assert (await w.done(task.id)).status_code == 200
    await w.sweep(16)
    assert await w.asked(*SKIN_KEYS) == []


async def test_mange_confirmed_after_the_signs_joined_a_repeat_starts_no_second_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-39 (S2): her itchy skin joined the shed's repeat on day 9; the
    scraping read positive on day 17 asks no goat of the shed again early."""
    w = await World.start(client, monkeypatch)
    _first, old = await w.buy()
    await w.arrival([goat_row(old[0], findings=["TICKS"]), goat_row(old[1])])
    w.at(2)
    await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    w.at(9)
    _second, new = await w.buy()
    await w.arrival([goat_row(new[0], findings=["ITCHY_CRUSTED"]), goat_row(new[1])])
    scraping = await w.sampled("quarantine_skin_scraping", new[0], "SKIN_SCRAPING")
    await w.pour_on(*new)
    for task in await w.tasks("quarantine_skin_treatment"):
        assert (await w.done(task.id)).status_code == 200
    w.at(16)
    await w.pour_on(*old)
    for task in await w.tasks("quarantine_skin_repeat"):
        if set(listed_on(task)) == set(old):
            assert (await w.done(task.id)).status_code == 200
    w.at(17)
    await w.results(scraping["id"], [lab("SKIN_SCRAPING", "POSITIVE")])
    due = await _due_by_goat(w)
    assert all(day is not None and day >= 23 for days in due.values() for day in days), due


async def test_a_repeat_given_early_is_asked_again_14_days_after_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-42 (S6): dosed on day 2 and again on day 15; the next is day 29."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    w.at(2)
    await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    w.at(15)
    await w.pour_on()
    await w.sweep(16)
    assert await _due_by_goat(w) == {g1: [29], g2: [29]}


async def _her_treatment(
    w: World, goat: int, product: str, route: str, **extra: object
) -> httpx.Response:
    """A treatment recorded today on her own page."""
    return await w.client.post(
        "/api/health/events",
        json={
            "animal_id": goat,
            "type": "TREATMENT",
            "date": w.day.isoformat(),
            "product_name": product,
            "route": route,
            **extra,
        },
        headers=w.headers,
    )


async def test_the_pen_form_asks_before_a_treatment_too_soon_after_the_last(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-42 (S6, VR11): dipped on day 2 and again on day 15: the form names each
    goat, her last dose and the next good day, and the record waits for the
    vet's tick. On day 16 there is nothing to ask."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy()
    await w.arrival([goat_row(goats[0], findings=["TICKS"]), goat_row(goats[1])])
    w.at(2)
    await _dip(w, goats, "NOT_COUNTED")
    await w.finish("quarantine_skin_treatment")
    repeat = await w.one("quarantine_skin_repeat")
    w.at(15)
    body: JsonObject = {
        "scope": "bucket",
        "bucket": "QUARANTINE",
        "type": "TREATMENT",
        "date": w.day.isoformat(),
        "product_name": "Deltamethrin 1.25% dip",
        "route": "TOPICAL",
        "expected_animal_ids": goats,
        "tick_check": {"answer": "NOT_COUNTED"},
    }
    asked = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "treats_task_id": repeat.id,
            "repeat_check": {
                "type": "TREATMENT",
                "date": w.day.isoformat(),
                "product_name": body["product_name"],
            },
        },
        headers=w.headers,
    )
    assert asked.status_code == 200, asked.text
    assert [
        (row["animal_id"], row["kind"], row["last_on"], row["next_on"])
        for row in asked.json()["early_repeats"]
    ] == [(goat, "ACARICIDE", w.d(2).isoformat(), w.d(16).isoformat()) for goat in goats]
    refused = await client.post("/api/health/events", json=body, headers=w.headers)
    assert (refused.status_code, refused.json()["reason"]) == (409, "RECENT_DOSE"), refused.text
    params = refused.json()["params"]
    assert (params["last"], params["next"]) == (
        [w.d(2).isoformat()] * 2,
        [w.d(16).isoformat()] * 2,
    )
    w.at(16)
    given = await client.post(
        "/api/health/events", json=body | {"date": w.day.isoformat()}, headers=w.headers
    )
    assert given.status_code == 201, given.text
    await w.finish("quarantine_skin_repeat")
    assert await w.asked(*SKIN_KEYS) == []


@pytest.mark.parametrize(
    ("product", "route", "days", "asked"),
    [
        ("Ivermectin 1% injection", "SC", 7, True),
        ("Ivermectin 1% injection", "SC", 14, False),
        ("Diminazene aceturate", "IM", 7, True),
        ("Imidocarb", "SC", 7, True),
        # The vet's own courses: buparvaquone again after 48 hours, and a daily
        # antibiotic.
        ("Buparvaquone", "IM", 2, False),
        ("Oxytetracycline", "IM", 1, False),
    ],
)
async def test_her_own_page_asks_before_the_same_drug_too_soon(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    product: str,
    route: str,
    days: int,
    asked: bool,
) -> None:
    """P5-42 (S6, RRm4): a one-goat record in the shed asks as the pen's does,
    and the vet's tick sends it."""
    w = await World.start(client, monkeypatch)
    _batch, (goat, _mate) = await w.buy()
    vet: JsonObject = {"vet_name": "Dr Rao", "prescription_ref": "RX-7"}
    w.at(2)
    first = await _her_treatment(w, goat, product, route, **vet)
    assert first.status_code == 201, first.text
    w.at(2 + days)
    again = await _her_treatment(w, goat, product, route, **vet)
    if not asked:
        assert again.status_code == 201, again.text
        return
    assert (again.status_code, again.json().get("reason")) == (409, "RECENT_DOSE"), again.text
    assert again.json()["params"]["next"] == [w.d(16).isoformat()]
    ordered = await _her_treatment(w, goat, product, route, recent_dose_acknowledged=True, **vet)
    assert ordered.status_code == 201, ordered.text


async def test_one_goat_dosed_two_days_late_has_the_round_follow_the_last_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Design 3: a round's repeat is dated from its latest dose."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2, g3) = await w.buy(3)
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2), goat_row(g3)])
    w.at(2)
    await w.pour_on(g1, g2)
    w.at(4)
    await w.pour_on(g3)
    await w.finish("quarantine_skin_treatment")
    assert await _due_by_goat(w) == {g1: [18], g2: [18], g3: [18]}


async def test_the_goat_dosed_late_joins_the_sheds_own_repeat_at_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Design 3 (IR27): the shed's repeat, booked for the two goats of day 2,
    moves to day 18 and takes the third with it when her own treatment of day 4
    is recorded: never a second duty beside it."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3)
    await w.arrival([goat_row(goats[0], findings=["TICKS"]), *map(goat_row, goats[1:])])
    w.at(2)
    await _dip(w, goats[:2], "NOT_COUNTED")
    assert await w.asked(*SKIN_KEYS) == [(FIRST, 1), (REPEAT, 16)]
    w.at(4)
    given = await _her_treatment(w, goats[2], "Deltamethrin 1.25% dip", "TOPICAL")
    assert given.status_code == 201, given.text
    (repeat,) = await w.tasks(REPEAT)
    assert (w.n(repeat.due_date), listed_on(repeat)) == (18, goats)


async def test_the_shed_has_one_treatment_duty_whoever_was_dosed_before(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR27: a goat dosed on day 2, before any tick was seen, stands on the same
    duty as the others when the check of day 17 is typed on day 20."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3)
    w.at(2)
    await w.pour_on(goats[0])
    w.at(20)
    await w.arrival(
        [goat_row(goats[1], findings=["TICKS"]), goat_row(goats[0]), goat_row(goats[2])], on=w.d(17)
    )
    (duty,) = await w.tasks(*SKIN_KEYS)
    assert (w.n(duty.due_date), listed_on(duty)) == (17, goats)


async def _on_the_form(w: World, duty: int) -> JsonObject:
    """The pen form opened from the shed's duty (?duty=): whom it lists."""
    shown = await w.client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "QUARANTINE", "treats_task_id": duty},
        headers=w.headers,
    )
    assert shown.status_code == 200, shown.text
    form: JsonObject = shown.json()
    return form


async def _dip(w: World, goats: list[int], answer: str) -> None:
    """The pen's dip recorded for the goats ticked on that form."""
    given = await w.client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "type": "TREATMENT",
            "date": w.day.isoformat(),
            "product_name": "Deltamethrin 1.25% dip",
            "route": "TOPICAL",
            "expected_animal_ids": goats,
            "tick_check": {"answer": answer},
        },
        headers=w.headers,
    )
    assert given.status_code == 201, given.text


async def test_the_shed_is_dipped_five_goats_first_and_the_rest_the_next_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-41 (S5, RR1): the form lists the duty's own goats, a kid left out is
    named with the reason and never recorded, and only the goats ticked are.
    First treatment: five dipped the day before. Repeat: five on the due day,
    seven the next: every dose counts, and no third is asked."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(12)
    kid, treated = goats[-1], goats[:-1]
    await w.arrival([goat_row(goats[0], findings=["TICKS"]), *(goat_row(g) for g in goats[1:])])
    first = await w.one("quarantine_skin_treatment")
    left = await w.leave_out(first.id, [kid], "Under the label's age")
    assert left.status_code == 200, left.text
    form = await _on_the_form(w, first.id)
    assert form["target_animal_ids"] == treated
    assert [(row["animal_id"], row["reason"]) for row in form["treats_left_out"]] == [
        (kid, "Under the label's age")
    ]
    await _dip(w, treated[:5], "TEST_DIP")
    early = await w.done(first.id)
    assert early.status_code == 409 and early.json()["reason"] == "TREATMENT_RECORD_REQUIRED"
    w.at(2)
    await _dip(w, treated[5:], "NOT_COUNTED")
    await w.finish("quarantine_skin_treatment")

    # The kid may join the round that is booked anyway; still too young, it is
    # left out again.
    repeat = await w.one("quarantine_skin_repeat")
    assert (listed_on(repeat), w.n(repeat.due_date)) == (goats, 16)
    w.at(16)
    again = await w.leave_out(repeat.id, [kid], "Under the label's age")
    assert again.status_code == 200, again.text
    assert (await _on_the_form(w, repeat.id))["target_animal_ids"] == treated
    await _dip(w, treated[:5], "TEST_DIP")
    halfway = await w.done(repeat.id)
    assert halfway.status_code == 409, halfway.text
    assert len(halfway.json()["params"]["tags"]) == 6
    w.at(17)
    await _dip(w, treated[5:], "NOT_COUNTED")
    await w.finish("quarantine_skin_repeat")
    for day in (18, 31, 45):
        await w.sweep(day)
        assert await w.asked(*SKIN_KEYS) == []


# ---------------------------------------------------------------------------
# Kids born in the shed (R11)
# ---------------------------------------------------------------------------
async def test_a_goat_put_off_is_on_the_sheds_form_again_on_her_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R58: put off from day 1 to day 4 while the shed's treatment stays open.
    On day 4 its form lists her and says nothing of the put-off any more; still
    weak, she is put off again."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    duty = await w.one(FIRST)
    put_off = await w.leave_out(duty.id, [g1], "Too weak", again_on=w.d(4).isoformat())
    assert put_off.status_code == 200, put_off.text
    form = await _on_the_form(w, duty.id)
    assert (form["target_animal_ids"], len(form["treats_left_out"])) == ([g2], 1)
    await w.sweep(4)
    form = await _on_the_form(w, duty.id)
    assert (form["target_animal_ids"], form["treats_left_out"]) == ([g1, g2], [])
    again = await w.leave_out(duty.id, [g1], "Still weak", again_on=w.d(6).isoformat())
    assert again.status_code == 200, again.text
    assert await w.asked_of(g1, *SKIN_KEYS) == [(FIRST, 6)]


async def test_twins_first_treated_with_the_repeat_get_their_second_on_their_own_forms(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-14 (R11): the record form their second treatment opens lists them,
    never their dam's batch."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 30)
    await w.seller_says(doe, 137)
    await w.arrival(
        [goat_row(doe, findings=["TICKS"], age_months="30"), goat_row(mate, age_months="30")]
    )
    w.at(2)
    await w.pour_on()
    await w.finish("quarantine_skin_treatment")
    w.at(14)
    twins = await w.kids(doe, "F", "M")
    w.at(16)
    await w.pour_on(doe, mate, *twins)
    await w.finish("quarantine_skin_repeat")
    second = await w.one("quarantine_skin_repeat_late")
    assert listed_on(second) == twins and w.n(second.due_date) == 30
    board = (await client.get("/api/tasks", headers=w.headers)).json()
    link = next(
        item["treatment_record_url"]
        for item in (*board["overdue"], *board["today"], *board["upcoming"])
        if item["id"] == second.id
    )
    assert "purchase_batch_id" not in link and f"duty={second.id}" in link


# ---------------------------------------------------------------------------
# Mange (R8, V6, V8; R59)
# ---------------------------------------------------------------------------
async def _mange(w: World) -> tuple[int, int, JsonObject]:
    """A buck's scraping read positive on day 1."""
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["ITCHY_CRUSTED"]), goat_row(g2)])
    scraping = await w.sampled(
        "quarantine_skin_scraping", g1, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "POSITIVE")
    )
    return g1, g2, scraping


async def test_the_course_ends_with_its_only_positive_scraping(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-02 (R8, T2): corrected to negative on day 4, no injection is asked
    again, now or through day 60."""
    w = await World.start(client, monkeypatch)
    g1, _g2, scraping = await _mange(w)
    w.at(2)
    await w.inject(g1)
    await w.finish("quarantine_mange_treatment")
    w.at(4)
    await w.enter_again(scraping, lab("SKIN_SCRAPING", "NEGATIVE"))
    for day in (4, 16, 30, 60):
        await w.sweep(day)
        assert await w.asked(*MANGE_KEYS) == []


async def test_a_positive_entered_again_asks_no_second_injection(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-54 (V8): a corrected laboratory number."""
    w = await World.start(client, monkeypatch)
    g1, _g2, scraping = await _mange(w)
    w.at(2)
    await w.inject(g1)
    await w.finish("quarantine_mange_treatment")
    w.at(3)
    await w.enter_again(scraping, lab("SKIN_SCRAPING", "POSITIVE", lab_reference="L-71"))
    assert await w.asked(*MANGE_KEYS) == [("quarantine_mange_repeat", 16)]


async def test_a_duplicate_injection_voided_leaves_the_second_still_owed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-52 (V6): day 2's injection entered again for day 9 by mistake."""
    w = await World.start(client, monkeypatch)
    g1, _g2, _scraping = await _mange(w)
    w.at(2)
    await w.inject(g1)
    w.at(9)
    again = await w.inject(g1)
    await w.finish("quarantine_mange_treatment")
    await w.void_event(again, "Entered twice")
    assert await w.asked(*MANGE_KEYS) == [("quarantine_mange_repeat", 16)]


async def test_an_injection_entered_late_counts_on_its_own_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-52 (V6): the day-2 injection is typed after the day-16 one: two
    treatments are on record, so the next step is the re-scraping."""
    w = await World.start(client, monkeypatch)
    g1, _g2, _scraping = await _mange(w)
    w.at(16)
    await w.inject(g1)
    await w.inject(g1, on=w.d(2))
    await w.sweep(17)
    assert await w.asked(*MANGE_KEYS) == []
    assert await w.asked("quarantine_skin_scraping") == [("quarantine_skin_scraping", 30)]


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        (1, [("quarantine_mange_repeat", 29)]),
        (13, [("quarantine_mange_repeat", 17)]),
        (14, [("quarantine_mange_treatment", 16)]),
    ],
)
async def test_an_injection_given_on_sight_is_the_first_treatment(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    before: int,
    expected: list[tuple[str, int]],
) -> None:
    """P5-83 (RC13, EC21): ivermectin injected 1 or 13 days before the
    positive scraping counts (the next is 14 days after it); 14 days before,
    she is treated now."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["ITCHY_CRUSTED"]), goat_row(g2)])
    w.at(16)
    await w.inject(g1, on=w.d(16 - before))
    await w.sampled(
        "quarantine_skin_scraping", g1, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "POSITIVE")
    )
    assert await w.asked(*MANGE_KEYS) == expected


async def test_a_missed_second_scraping_is_asked_once_the_next_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-76 (EC17)."""
    w = await World.start(client, monkeypatch)
    g1, _g2, _scraping = await _mange(w)
    for day, key in ((2, "quarantine_mange_treatment"), (16, "quarantine_mange_repeat")):
        w.at(day)
        await w.inject(g1)
        await w.finish(key)
    await w.sweep(30)
    await w.no_sample("quarantine_skin_scraping", g1, "SKIN_SCRAPING")
    await w.sweep(31)
    assert await w.asked("quarantine_skin_scraping", "quarantine_resample") == [
        ("quarantine_skin_scraping", 31)
    ]


# ---------------------------------------------------------------------------
# Tick fever (R6, V8; R61)
# ---------------------------------------------------------------------------
async def test_a_positive_smear_entered_again_asks_no_second_drug(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-54 (V8): diminazene has a narrow margin."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["PALE"]), goat_row(g2)])
    smear = await w.sampled(
        "quarantine_blood_smear", g1, "BLOOD_SMEAR", lab("BLOOD_SMEAR", "POSITIVE")
    )
    w.at(2)
    await w.treat(g1, ["diminazene"], product="Berenil", route="IM")
    await w.finish("quarantine_tick_fever_treatment")
    w.at(3)
    await w.enter_again(smear, lab("BLOOD_SMEAR", "POSITIVE", lab_reference="L-71"))
    assert await w.asked("quarantine_tick_fever_treatment") == []


async def test_a_drug_given_on_sight_the_day_before_the_smear_answers_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-83 (EC21, RC13): and a later positive smear asks a new course."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, temperature_c="40.9"), goat_row(g2)])
    await w.treat(g1, ["diminazene"], product="Berenil", route="IM")
    w.at(2)
    first = await w.sampled(
        "quarantine_blood_smear",
        g1,
        "BLOOD_SMEAR",
        lab("BLOOD_SMEAR", "POSITIVE", smear_organism="BABESIA"),
    )
    assert await w.asked("quarantine_tick_fever_treatment") == []
    del first


async def test_the_vet_treated_between_the_sample_and_its_result(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-54 (V8)."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["PALE", "ITCHY_CRUSTED"]), goat_row(g2)])
    smear = await w.sampled("quarantine_blood_smear", g1, "BLOOD_SMEAR")
    scraping = await w.sampled("quarantine_skin_scraping", g1, "SKIN_SCRAPING")
    w.at(2)
    await w.treat(g1, ["diminazene"], product="Berenil", route="IM")
    await w.inject(g1)
    w.at(4)
    await w.results(smear["id"], [lab("BLOOD_SMEAR", "POSITIVE")])
    await w.results(scraping["id"], [lab("SKIN_SCRAPING", "POSITIVE")])
    assert await w.asked("quarantine_tick_fever_treatment", *MANGE_KEYS) == [
        ("quarantine_mange_repeat", 16)
    ]


@pytest.mark.parametrize("sign", ["PALE", "ITCHY_CRUSTED"])
async def test_a_rewritten_check_asks_no_second_sample_or_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, sign: str
) -> None:
    """P5-06 (R6, T6): a pen-mate's temperature put right on day 2."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    rows = [goat_row(g1, findings=[sign]), goat_row(g2)]
    check = await w.arrival(rows)
    key, kind, treatment = (
        ("quarantine_blood_smear", "BLOOD_SMEAR", "quarantine_tick_fever_treatment")
        if sign == "PALE"
        else ("quarantine_skin_scraping", "SKIN_SCRAPING", "quarantine_mange_treatment")
    )
    await w.sampled(key, g1, kind, lab(kind, "POSITIVE"))
    w.at(2)
    await w.void_check(check)
    await w.arrival([rows[0], goat_row(g2, temperature_c="38.9")], on=BOUGHT)
    assert await w.asked(key) == []
    assert await w.asked(treatment) == [(treatment, 1)]


# ---------------------------------------------------------------------------
# A treatment voided after its duty closed is owed again (R3, T5; IR26)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("which", ["skin", "mange", "tick"])
async def test_a_treatment_voided_after_its_done_is_asked_again_at_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """P5-05: and the release is refused while it is owed."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    sign = {"skin": "TICKS", "mange": "ITCHY_CRUSTED", "tick": "PALE"}[which]
    key = {
        "skin": "quarantine_skin_treatment",
        "mange": "quarantine_mange_treatment",
        "tick": "quarantine_tick_fever_treatment",
    }[which]
    await w.arrival([goat_row(g1, findings=[sign]), goat_row(g2)])
    if which == "mange":
        await w.sampled(
            "quarantine_skin_scraping", g1, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "POSITIVE")
        )
    if which == "tick":
        await w.sampled("quarantine_blood_smear", g1, "BLOOD_SMEAR", lab("BLOOD_SMEAR", "POSITIVE"))
    w.at(2)
    if which == "skin":
        events = await w.pour_on()
    elif which == "mange":
        events = [await w.inject(g1)]
    else:
        events = [await w.treat(g1, ["diminazene"], product="Berenil", route="IM")]
    await w.finish(key)
    w.at(4)
    for event in events:
        await w.void_event(event)
    due = await _due_by_goat(w, key)
    assert set(due) == ({g1, g2} if which == "skin" else {g1})
    assert all(day is not None and day <= 4 for days in due.values() for day in days)
    await w.rest_done()
    w.at(45)
    refused = await w.release()
    assert refused.status_code == 409, refused.text


async def test_a_goat_cleared_of_dry_skin_brings_no_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-88 (RCm6): the scraping is negative and the vet clears her on day 1."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    check = await w.arrival([goat_row(g1, findings=["ITCHY_CRUSTED"]), goat_row(g2)])
    await w.sampled(
        "quarantine_skin_scraping", g1, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "NEGATIVE")
    )
    await w.clear(check["findings"][0]["id"], "Dry skin, no parasites")
    await w.sweep(2)
    assert await w.asked(*SKIN_KEYS) == []


async def test_a_dose_whose_tick_check_failed_never_counts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-87 (RR1; R60): treated on day 2, ticks still there on day 8, amitraz
    the same day, which nothing questions (the recheck ordered it): the next
    treatment is 14 days after the amitraz."""
    w = await World.start(client, monkeypatch)
    _batch, (g1, g2) = await w.buy()
    await w.arrival([goat_row(g1, findings=["TICKS"]), goat_row(g2)])
    w.at(2)
    await _tick_check_failed(w, await w.pour_on(), counted_on=w.d(8))
    w.at(8)
    for goat in (g1, g2):
        ordered = await _her_treatment(w, goat, "Amitraz 12.5% dip", "TOPICAL")
        assert ordered.status_code == 201, ordered.text
    await w.sweep(9)
    assert await _due_by_goat(w) == {g1: [22], g2: [22]}
    w.at(22)
    await w.pour_on()
    for task in await w.tasks(*SKIN_KEYS):
        assert (await w.done(task.id)).status_code == 200
    await w.sweep(23)
    assert await w.asked(*SKIN_KEYS) == []
