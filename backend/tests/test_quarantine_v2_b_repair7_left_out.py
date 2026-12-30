"""Repair 7 of quarantine-v2 round B: a leave-out holds from the moment it is saved
(R58, R59, R61).

Whatever the treatment (the shed's skin course, a mange injection, tick fever), a
goat somebody left out of it is asked by no duty, listed by no form and named by no
title from then on. A duty whose every goat is left out closes at once, in the
words of whoever left them out; the batch page lists who is left out, and there a
wrong leave-out is taken back. A goat already treated is not asked again either.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, Task

from .quarantine_v2_b_helpers import goat_row, lab, task_by_id
from .quarantine_v2_b_ticks import Shed, asked, asks
from .quarantine_v2_b_world import MANGE_KEYS, SKIN_KEYS, World
from .quarantine_v2_helpers import listed_on
from .test_breeding_extended import worker_headers
from .type_helpers import JsonObject

FIRST, REPEAT, LATE = SKIN_KEYS
MANGE, MANGE_AGAIN = MANGE_KEYS
TICK_FEVER = "quarantine_tick_fever_treatment"
TREATMENTS = (*SKIN_KEYS, *MANGE_KEYS, TICK_FEVER)
WHY = "The vet: too weak for it"


async def _herd_goat(w: World, tag: str = "HOME-1") -> int:
    """A goat of the herd isolated in the shed today: her duties are her own."""
    async with get_sessionmaker()() as db:
        home = Animal(
            farm_id=w.farm_id,
            tag_number=tag,
            sex="F",
            source="BORN",
            status="ACTIVE",
            current_bucket="FOUNDATION",
            date_of_birth=w.day - timedelta(days=700),
        )
        db.add(home)
        await db.commit()
        goat = int(home.id)
    moved = await w.client.post(
        f"/api/animals/{goat}/move",
        json={"to_bucket": "QUARANTINE", "reason": "Coughing", "history_override": True},
        headers=w.headers,
    )
    assert moved.status_code == 200, moved.text
    return goat


async def _asked_of_her(w: World, treatment: str) -> int:
    """A farm on the day ``treatment`` is asked of one goat, by a duty of hers alone;
    that goat."""
    _batch, (goat, mate) = await w.buy(2, "F", 18)
    if treatment in MANGE_KEYS:
        await w.arrival([goat_row(goat, findings=["ITCHY_CRUSTED"]), goat_row(mate)])
        positive = lab("SKIN_SCRAPING", "POSITIVE")
        await w.sampled("quarantine_skin_scraping", goat, "SKIN_SCRAPING", positive)
        if treatment == MANGE_AGAIN:
            await w.inject(goat)
            await w.settle_now()
            await w.finish(MANGE)
            await w.sweep(15)
        return goat
    if treatment == TICK_FEVER:
        await w.arrival([goat_row(goat, findings=["PALE"]), goat_row(mate)])
        await w.sampled(
            "quarantine_blood_smear", goat, "BLOOD_SMEAR", lab("BLOOD_SMEAR", "POSITIVE")
        )
        return goat
    herd = await _herd_goat(w)
    await w.arrival([goat_row(goat, findings=["TICKS"]), goat_row(mate)])
    dipped = [goat, mate]
    if treatment == REPEAT:
        await w.pour_on(*dipped, herd)
        await w.settle_now()
        await w.finish(FIRST)
        await w.sweep(15)
    await w.pour_on(*dipped)
    await w.settle_now()
    assert (await w.one(treatment, goat=herd)).animal_id == herd
    return herd


async def _open(w: World, goat: int) -> list[str]:
    """The treatments the duties page still asks of her, whichever duty."""
    found = []
    for view in ("overdue", "today", "upcoming"):
        shown = await w.client.get(
            "/api/tasks", params={"view": view, "active_limit": 200}, headers=w.headers
        )
        assert shown.status_code == 200, shown.text
        found += [
            str(row["title_key"])
            for row in shown.json()[view]
            if row["title_key"] in TREATMENTS and goat in row["title_args"]["animal_ids"]
        ]
    return found


# ---------------------------------------------------------------------------
# Closed at once, and put right
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("treatment", [FIRST, REPEAT, MANGE, MANGE_AGAIN, TICK_FEVER])
async def test_a_duty_whose_every_goat_is_left_out_closes_at_once_and_opens_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, treatment: str
) -> None:
    """RB7-20 (blocking issue 1): left out, she is on no list of that day. The duty
    says why, in the words of whoever left her out; a Done tapped late is taken; a
    second settle changes nothing. Left out by mistake, she is taken back on that
    very duty: asked from today on a new one, and who had left her out stays on
    record."""
    w = await World.start(client, monkeypatch)
    goat = await _asked_of_her(w, treatment)
    duty = await w.one(treatment, goat=goat)
    left = await w.leave_out(duty.id, [goat], WHY)
    assert left.status_code == 200, left.text
    assert left.json()["status"] == "SKIPPED"
    assert left.json()["treatment_record_url"] is None

    closed = await task_by_id(duty.id)
    tag = (await w.goat(goat)).tag_number
    assert (closed.skipped_by_id, closed.skip_reason) == (None, f"{tag}: {WHY}")
    assert (closed.title_args or {})["closure"] == "left_out"
    # The shed's repeat may still ask about a goat left out of its first dip.
    later = await _open(w, goat)
    assert treatment not in later
    assert set(later) <= ({REPEAT} if treatment == FIRST else {FIRST, REPEAT})
    assert await w.settle_now() == 0
    assert (await w.done(duty.id)).status_code == 200
    assert (await task_by_id(duty.id)).status == "SKIPPED"

    back = await w.leave_out(duty.id, [goat], "Left out by mistake", again_on=w.day.isoformat())
    assert back.status_code == 200, back.text
    again = await w.one(treatment, goat=goat)
    assert (again.id != duty.id, again.due_date, asks(again)) == (True, w.day, [goat])
    assert await w.settle_now() == 0
    ((row),) = ((await task_by_id(duty.id)).title_args or {})["left_out"]
    assert row["again_on"] == w.day.isoformat()
    assert row["taken_back"]["reason"] == WHY and row["taken_back"]["on"] == w.day.isoformat()
    # Said once more, on the new duty, it holds again.
    assert (await w.leave_out(again.id, [goat], WHY)).status_code == 200
    assert treatment not in await _open(w, goat)


async def test_a_leave_out_is_taken_back_from_a_day_to_come_and_only_while_it_stands(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-21: she is asked from the day given, not before. A leave-out a later word
    or a dose has overtaken cannot be taken back, nor can one of another goat; and
    a finished duty is no place to leave somebody out."""
    w = await World.start(client, monkeypatch)
    goat = await _asked_of_her(w, MANGE)
    duty = await w.one(MANGE)
    assert (await w.leave_out(duty.id, [goat], WHY)).status_code == 200
    late = await w.leave_out(duty.id, [goat], "Another word")
    assert (late.status_code, late.json()["detail"]) == (409, "This duty is not pending")

    from_day_4 = await w.leave_out(duty.id, [goat], "She is up", again_on=w.d(4).isoformat())
    assert from_day_4.status_code == 200, from_day_4.text
    assert await w.asked(MANGE) == [(MANGE, 4)]
    # It no longer stands: there is nothing to take back.
    again = await w.leave_out(duty.id, [goat], "She is up", again_on=w.d(2).isoformat())
    assert again.status_code == 409, again.text

    w.at(4)
    second = await w.one(MANGE)
    assert (await w.leave_out(second.id, [goat], WHY)).status_code == 200
    await w.inject(goat)
    await w.settle_now()
    treated = await w.leave_out(second.id, [goat], "She is up", again_on=w.d(4).isoformat())
    assert treated.status_code == 409, treated.text
    # Injected all the same, her course goes on: one injection alone is no cure.
    assert await w.asked(*MANGE_KEYS) == [(MANGE_AGAIN, 18)]


async def test_a_goat_treated_on_a_duty_is_none_to_leave_out_of_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-31: a page opened before the dip was recorded may still offer a goat that
    has had it. The server says so, and the duty stays the crew's to finish."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(2, "F", 18)
    await w.arrival([goat_row(goat, findings=["TICKS"]) for goat in goats])
    duty = await w.one(FIRST)
    await w.pour_on(goats[0])
    await w.settle_now()
    refused = await w.leave_out(duty.id, goats[:1], WHY)
    assert refused.status_code == 422, refused.text
    assert "does not list that goat" in refused.json()["detail"]
    # The other may be: the shed was treated, and nobody is left to dip.
    assert (await w.leave_out(duty.id, goats[1:], WHY)).status_code == 200
    assert (await w.done(duty.id)).status_code == 200
    assert await asked(w) == [(REPEAT, 15, goats)]


async def test_who_may_leave_a_goat_out_may_take_her_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-22 (R59, R61): mange and tick fever are the owner's, both ways; the
    shed's skin treatment is whoever manages health's."""
    w = await World.start(client, monkeypatch)
    goat = await _asked_of_her(w, MANGE)
    helper = await worker_headers(client, w.headers, "VET", "vet-r7@farm.in")
    duty = await w.one(MANGE)
    assert (await w.leave_out(duty.id, [goat], WHY)).status_code == 200
    body = {"animal_ids": [goat], "reason": "A mistake", "again_on": w.day.isoformat()}
    refused = await client.post(
        f"/api/quarantine/steps/{duty.id}/leave-out", json=body, headers=helper
    )
    assert refused.status_code == 403, refused.text
    skin = await w.one(FIRST)
    assert (await w.leave_out(skin.id, [goat], WHY)).status_code == 200
    taken = await client.post(
        f"/api/quarantine/steps/{skin.id}/leave-out", json=body, headers=helper
    )
    assert taken.status_code == 200, taken.text
    assert goat in asks(await w.one(FIRST))


# ---------------------------------------------------------------------------
# The batch page and every record form
# ---------------------------------------------------------------------------
async def test_the_batch_page_lists_who_is_left_out_until_the_word_no_longer_stands(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-23: a bought goat, the kid of another born in the shed and a herd goat
    isolated beside them are left out of the dip; a fourth is only put off, and
    another load's goat is on her own page. Each word is listed with the day the
    app asks again, and goes once she is dipped."""
    w = await World.start(client, monkeypatch)
    first, (doe, weak, mate, late) = await w.buy(4, "F", 30)
    await w.seller_says(doe, 149)
    herd = await _herd_goat(w)
    await w.arrival([goat_row(doe, findings=["TICKS"]), *(goat_row(g) for g in (weak, mate, late))])
    w.at(2)
    (kid,) = await w.kids(doe, "F")
    second, (other,) = await w.buy(1, "F", 18)
    await w.settle_now()
    duty = await w.one(FIRST)
    out = [weak, kid, herd, other]
    assert (await w.leave_out(duty.id, out, WHY)).status_code == 200
    put_off = await w.leave_out(duty.id, [late], "Fever", again_on=w.d(5).isoformat())
    assert put_off.status_code == 200, put_off.text
    await w.pour_on(doe, mate)
    await w.settle_now()

    def said(page: JsonObject) -> list[tuple[int, str, str | None]]:
        return [(row["animal_id"], row["reason"], row["asked_on"]) for row in page["left_out"]]

    repeat = w.d(16).isoformat()
    mine = [(goat, WHY, repeat) for goat in sorted([weak, kid, herd])]
    assert said(await w.batch_page(first)) == mine
    assert said(await w.batch_page(second)) == [
        (goat, WHY, repeat) for goat in sorted([herd, other])
    ]
    row = (await w.batch_page(first))["left_out"][0]
    assert (row["task_id"], row["title_key"], row["on"]) == (duty.id, FIRST, w.d(2).isoformat())

    # Dipped all the same: the word no longer stands.
    await w.pour_on(weak)
    await w.settle_now()
    assert [goat for goat, *_rest in said(await w.batch_page(first))] == sorted([kid, herd])


async def test_every_form_that_gives_the_treatment_says_who_was_left_out_of_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-24: the pen's own form and the batch's, opened by no duty, start without
    the kid, with the reason; the medicine check says so on any form that would
    treat her, and not of another medicine, nor of a drench of ivermectin by mouth
    to a goat left out of the mange injection."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(4, "F", 18)
    kid, itchy, tired = goats[1], goats[2], goats[3]
    await w.arrival(
        [
            goat_row(goats[0], findings=["TICKS"]),
            goat_row(kid),
            goat_row(itchy, findings=["ITCHY_CRUSTED"]),
            goat_row(tired),
        ]
    )
    positive = lab("SKIN_SCRAPING", "POSITIVE")
    await w.sampled("quarantine_skin_scraping", itchy, "SKIN_SCRAPING", positive)
    shed = Shed(w)

    async def somebody_left_out() -> bool:
        """What the batch's form is told before it says what it gives."""
        body = {"scope": "batch", "purchase_batch_id": w.batch}
        shown = await client.post("/api/health/events/preview", json=body, headers=w.headers)
        assert shown.status_code == 200, shown.text
        assert shown.json()["treats_left_out_before"] == []
        return bool(shown.json()["leave_outs_stand"])

    assert not await somebody_left_out()
    duty = await w.one(FIRST)
    assert (await w.leave_out(duty.id, [kid], "Too young")).status_code == 200
    assert await somebody_left_out()
    put_off = await w.leave_out(duty.id, [tired], "Fever", again_on=w.d(4).isoformat())
    assert put_off.status_code == 200, put_off.text
    mange = await w.one(MANGE)
    assert (await w.leave_out(mange.id, [itchy], "Heavy in kid")).status_code == 200

    async def form(**record: object) -> list[tuple[int, str, str | None]]:
        """What the pen's own form shows, and the batch's, which must agree."""
        gives = {"type": "TREATMENT", "date": w.day.isoformat(), **record}
        pen = {"scope": "bucket", "bucket": "QUARANTINE", "repeat_check": gives}
        batch = {"scope": "batch", "purchase_batch_id": w.batch, "treatment_check": gives}
        told = [await left_out_of(pen), await left_out_of(batch)]
        assert told[0] == told[1]
        # Also when the animals already recorded that day are listed again.
        assert await left_out_of({**pen, "include_same_day_repeats": True}) == told[0]
        return told[0]

    async def left_out_of(body: JsonObject) -> list[tuple[int, str, str | None]]:
        shown = await client.post("/api/health/events/preview", json=body, headers=w.headers)
        assert shown.status_code == 200, shown.text
        assert shown.json()["target_animal_ids"] == goats, "a person may still tick her"
        return [
            (row["animal_id"], row["reason"], row["again_on"])
            for row in shown.json()["treats_left_out_before"]
        ]

    dip = [await shed.product("deltamethrin")]
    assert await form(product_ids=dip) == [
        (kid, "Too young", None),
        (tired, "Fever", w.d(4).isoformat()),
    ]
    assert await form(product_name="Oxytetracycline 20% injection") == []
    for wrong in (
        {"scope": "bucket", "bucket": "QUARANTINE"},
        {"scope": "batch", "purchase_batch_id": w.batch, "task_id": duty.id},
    ):
        gives = {"type": "TREATMENT", "date": w.day.isoformat(), "product_ids": dip}
        refused = await client.post(
            "/api/health/events/preview",
            json={**wrong, "treatment_check": gives},
            headers=w.headers,
        )
        assert refused.status_code == 422, refused.text

    async def notes(goats_: list[int], **record: object) -> list[tuple[int, str]]:
        shown = await client.post(
            "/api/health/events/medicine-check",
            json={
                "scope": "bucket",
                "bucket": "QUARANTINE",
                "type": "TREATMENT",
                "date": w.day.isoformat(),
                "animal_ids": goats_,
                **record,
            },
            headers=w.headers,
        )
        assert shown.status_code == 200, shown.text
        return [
            (row["animal_id"], row["params"]["reason"])
            for row in shown.json()["notes"]
            if row["kind"] == "LEFT_OUT"
        ]

    assert await notes(goats, product_ids=dip) == [(kid, "Too young"), (tired, "Fever")]
    assert await notes([goats[0]], product_ids=dip) == []
    injection = {"product_name": "Ivermectin 1% injection", "route": "SC"}
    assert await notes(goats, **injection) == [(itchy, "Heavy in kid")]
    assert await notes(goats, product_name="Ivermectin 0.08% oral drench", route="ORAL") == []
    # Her own page asks the same check about her alone.
    own = await client.post(
        "/api/health/events/medicine-check",
        json={
            "scope": "animal",
            "animal_ids": [kid],
            "type": "TREATMENT",
            "date": w.day.isoformat(),
            "product_ids": dip,
        },
        headers=w.headers,
    )
    assert own.status_code == 200, own.text
    assert [row["kind"] for row in own.json()["notes"] if row["kind"] == "LEFT_OUT"] == ["LEFT_OUT"]


async def test_the_form_forgets_a_left_out_goat_that_died(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-25: load 1's kid was left out of the dip and load 1 is gone; the duty goes
    on under load 2 with its own goat left out, and names no dead one."""
    w = await World.start(client, monkeypatch)
    _first, (doe, kid) = await w.buy(2, "F", 18)
    await w.arrival([goat_row(doe, findings=["LICE"]), goat_row(kid)])
    second, (weak, mate) = await w.buy(2, "F", 18)
    await w.arrival([goat_row(weak), goat_row(mate)])
    duty = await w.one(FIRST)
    assert (await w.leave_out(duty.id, [kid, weak], WHY)).status_code == 200
    for goat in (doe, kid):
        await w.dies(goat)
    moved = await w.one(FIRST)
    assert (moved.purchase_batch_id, asks(moved)) == (second, [mate])
    form = await Shed(w).form(moved.id)
    assert form["target_animal_ids"] == [mate]
    assert [row["animal_id"] for row in form["treats_left_out"]] == [weak]
    assert [row["animal_id"] for row in (await w.batch_page())["left_out"]] == [weak]


# ---------------------------------------------------------------------------
# Whose word stands, and since when
# ---------------------------------------------------------------------------
async def test_a_word_said_the_day_of_the_dose_before_it_is_kept(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-26: on the day of the first dip the manager already leaves a doe out of
    the repeat (she kids that week), and the owner a mangy goat out of her second
    injection on the day of her first. Neither is asked when the day comes; the
    page lists both words. The first dip fails: the doe is not dipped again."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(5, "F", 18)
    doe, itchy = goats[3], goats[4]
    rows = [goat_row(goat, findings=["TICKS"]) for goat in goats[:4]]
    await w.arrival([*rows, goat_row(itchy, findings=["ITCHY_CRUSTED"])])
    positive = lab("SKIN_SCRAPING", "POSITIVE")
    await w.sampled("quarantine_skin_scraping", itchy, "SKIN_SCRAPING", positive)
    shed = Shed(w)
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.inject(itchy)
    await w.settle_now()
    await w.finish(MANGE)
    repeat, again = await w.one(REPEAT), await w.one(MANGE_AGAIN)
    assert (await w.leave_out(repeat.id, [doe], "Kids that week")).status_code == 200
    assert (await w.leave_out(again.id, [itchy], "Sold on day 14")).status_code == 200
    assert await w.tasks(MANGE_AGAIN) == []
    listed = [(row["animal_id"], row["title_key"]) for row in (await w.batch_page())["left_out"]]
    assert listed == [(doe, REPEAT), (itchy, MANGE_AGAIN)]

    await w.sweep(6)
    await shed.recheck(1)
    assert await asked(w) == [(FIRST, 6, [goat for goat in goats if goat != doe])]
    await w.sweep(15)
    assert await w.tasks(MANGE_AGAIN) == []


async def test_another_loads_lice_do_not_undo_a_leave_out_before_the_dip_is_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-27: before the shed is dipped, one goat is put off to day 9 (fever) and one
    is left out. A load that comes with lice on day 5 joins the same dip: neither
    is asked for it, by the duty or its form. Once the shed is dipped, the repeat
    asks about the one left out; a finding after that asks about her at once, and
    says she was left out."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, tired, weak) = await w.buy(3, "F", 18)
    await w.arrival([goat_row(doe, findings=["TICKS"]), goat_row(tired), goat_row(weak)])
    duty = await w.one(FIRST)
    put_off = await w.leave_out(duty.id, [tired], "Fever", again_on=w.d(9).isoformat())
    assert put_off.status_code == 200, put_off.text
    assert (await w.leave_out(duty.id, [weak], WHY)).status_code == 200
    w.at(5)
    _second, more = await w.buy(2, "F", 18)
    await w.arrival([goat_row(more[0], findings=["LICE"]), goat_row(more[1])])
    assert await asked(w) == [(FIRST, 1, [doe, *more]), (FIRST, 9, [tired])]
    now = await w.one(FIRST, goat=doe)
    assert "left_out_before" not in (now.title_args or {})
    assert (await Shed(w).form(now.id))["target_animal_ids"] == [doe, *more]

    await w.pour_on(doe, *more)
    await w.settle_now()
    assert (await w.done(now.id)).status_code == 200
    assert await asked(w) == [(FIRST, 9, [tired]), (REPEAT, 19, [doe, weak, *more])]
    w.at(7)
    _third, (last,) = await w.buy(1, "F", 18)
    await w.arrival([goat_row(last, findings=["LICE"])])
    again = await w.one(FIRST, goat=weak)
    assert (w.n(again.due_date), asks(again)) == (7, [weak, last])
    assert [row["animal_id"] for row in (again.title_args or {})["left_out_before"]] == [weak]


async def test_a_goat_dipped_all_the_same_is_asked_her_next_treatment(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-28: left out of the first dip, a goat stands on the shed's repeat with her
    reason. Then she is dipped with the others after all: that was her first, and
    the repeat asks her second like theirs, on the board and on its form."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(4, "F", 18)
    await w.arrival([goat_row(goat, findings=["TICKS"]) for goat in goats])
    duty = await w.one(FIRST)
    assert (await w.leave_out(duty.id, goats[3:], WHY)).status_code == 200
    await w.pour_on(*goats[:3])
    await w.settle_now()
    assert await asked(w) == [(FIRST, 1, []), (REPEAT, 15, goats)]
    await w.pour_on(goats[3])
    await w.settle_now()
    repeat = await w.one(REPEAT)
    assert (listed_on(repeat), asks(repeat)) == (goats, goats)
    assert "treated_ids" not in (repeat.title_args or {})
    assert "left_out_before" not in (repeat.title_args or {})
    await w.finish(FIRST)
    await w.sweep(15)
    assert (await Shed(w).form(repeat.id))["target_animal_ids"] == goats


async def test_a_herd_goat_first_dipped_late_is_asked_her_second(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-32 (R58 (3)): a herd goat isolated in the shed after its first dip joins the
    repeat on day 15. Her own second is due on day 29, on a duty of her own: she
    has no batch, and nothing asked it before."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(2, "F", 18)
    await w.arrival([goat_row(goat, findings=["TICKS"]) for goat in goats])
    await w.pour_on(*goats)
    await w.settle_now()
    await w.finish(FIRST)
    w.at(4)
    herd = await _herd_goat(w)
    await w.sweep(15)
    assert await asked(w) == [(REPEAT, 15, [*goats, herd])]
    repeat = await w.one(REPEAT)
    await w.pour_on(*goats, herd)
    await w.settle_now()
    assert (await w.done(repeat.id)).status_code == 200
    hers = await w.one(REPEAT)
    assert (hers.animal_id, w.n(hers.due_date), asks(hers)) == (herd, 29, [herd])
    assert "HOME-1" in hers.title
    await w.sweep(29)
    await w.pour_on(herd)
    await w.finish(REPEAT)
    assert await asked(w) == []


# ---------------------------------------------------------------------------
# Whoever else reads the duty
# ---------------------------------------------------------------------------
async def test_the_mornings_message_does_not_cut_off_who_is_left_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-29: the daily SMS cuts a duty's line short; not the one of a dip that
    leaves a goat out, or the crew would dip her."""
    from app.services.notifications.service import _digest_text_for_recipient

    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3, "F", 18)
    await w.arrival([goat_row(goat, findings=["TICKS"]) for goat in goats])
    recipient = await _recipient(w)

    async def message() -> str:
        from app.models import Farm

        async with get_sessionmaker()() as db:
            farm = await db.get(Farm, w.farm_id)
            assert farm is not None
            text = await _digest_text_for_recipient(db, farm, recipient, w.day)
        assert text is not None
        return text

    tag = (await w.goat(goats[2])).tag_number
    assert f"leave out: {tag}" not in await message()
    duty = await w.one(FIRST)
    assert (await w.leave_out(duty.id, goats[2:], WHY)).status_code == 200
    assert f"leave out: {tag}" in await message()


async def _recipient(w: World) -> Any:
    """A crew member with the shed's duties, to be messaged every morning."""
    from sqlalchemy import select

    from app.models import FarmMembership, NotificationRecipient

    await worker_headers(w.client, w.headers, "VET", "morning-r7@farm.in")
    async with get_sessionmaker()() as db:
        member = (
            await db.execute(select(FarmMembership.id).where(FarmMembership.farm_id == w.farm_id))
        ).scalar_one()
        return NotificationRecipient(farm_id=w.farm_id, membership_id=member)


async def test_voiding_a_dose_offers_to_ask_only_the_goats_nobody_left_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-30: the void of the shed's dip answers which duties ask for its goats
    again. A goat left out of the dip since is not among them."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(3, "F", 18)
    await w.arrival([goat_row(goat, findings=["TICKS"]) for goat in goats])
    entry = await Shed(w).dip(goats, ticks=None)
    await w.finish(FIRST)
    repeat = await w.one(REPEAT)
    assert (await w.leave_out(repeat.id, goats[2:], WHY)).status_code == 200
    w.at(2)
    told = await w.void_event(entry, "Never given", scope="entry")
    named: dict[str, list[Any]] = {
        str(row["title_key"]): list(row["animal_ids"])
        for row in told["quarantine_duties"]
        if "animal_ids" in row
    }
    for goats_ in named.values():
        assert goats[2] not in goats_
    open_now: list[Task] = await w.tasks(*SKIN_KEYS)
    assert [asks(task) for task in open_now] == [goats[:2]]
