"""Repair 7 of quarantine-v2 round B: a treatment the ticks survived is asked again
by ONE duty (R60, IR25; medicine-fu-01 R19).

In the quarantine shed that duty is the shed's own: it names the goats of the
failed treatment, less those left out of it, the drug that failed and the farm's
next one, and is due the day the ticks were found alive, never within 14 days of a
dose that worked. The tick re-treat of medicine-fu-01 asks it only where no skin
course reaches those goats, and in the herd's pens.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal

from .quarantine_v2_b_helpers import goat_row
from .quarantine_v2_b_ticks import RETREAT, Shed, asked
from .quarantine_v2_b_world import SKIN_KEYS, World
from .quarantine_v2_helpers import listed_on, set_goat

FIRST, REPEAT, LATE = SKIN_KEYS
TOO_YOUNG = "Too young for the drug's label"


async def _ticks(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    count: int = 5,
    *,
    found: bool = True,
) -> tuple[World, Shed, list[int]]:
    """A load of does on day 1, each with ticks (``found``)."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(count, "F", 18)
    await w.arrival([goat_row(goat, findings=["TICKS"] if found else []) for goat in goats])
    return w, Shed(w), goats


# ---------------------------------------------------------------------------
# One dip owed, one duty
# ---------------------------------------------------------------------------
async def test_a_first_dip_the_ticks_survived_is_asked_again_by_the_sheds_own_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-01 (blocking issues 2 and 3): six does are dipped, a kid is left out,
    the ticks live on day 6. One duty asks for one dip: the six, now, with the
    drug to use; its form lists the six. Dipped again, the shed's repeat comes 14
    days after that dose, and asks about the kid with her reason."""
    w, shed, goats = await _ticks(client, monkeypatch, 7)
    does, kid = goats[:6], goats[6]
    first = await w.one(FIRST)
    assert (await w.leave_out(first.id, [kid], TOO_YOUNG)).status_code == 200
    await shed.dip(does)
    await w.finish(FIRST)
    await w.sweep(6)
    check = await shed.recheck(1)
    assert check["result"] == "FAILED"

    (again,) = await shed.board()
    assert (again["title_key"], again["due_date"]) == (FIRST, w.d(6).isoformat())
    args = again["title_args"]
    assert args["animal_ids"] == does
    assert (args["failed"], args["failed_on"], args["next"], args["retreat"]) == (
        ["deltamethrin"],
        w.d(6).isoformat(),
        "AMITRAZ",
        True,
    )
    assert "Ticks survived deltamethrin" in again["title"] and "amitraz" in again["title"]
    assert (await w.goat(kid)).tag_number not in again["title"]
    # The recheck's page leads to that duty.
    assert again["id"] in check["follow_up_task_ids"]
    assert await w.tasks(RETREAT, status=None) == []
    assert (await shed.form(again["id"]))["target_animal_ids"] == does
    assert await w.settle_now() == 0

    await shed.dip(does, "amitraz")
    await w.finish(FIRST)
    assert await asked(w) == [(REPEAT, 20, goats)]
    await w.sweep(20)
    repeat = await w.one(REPEAT)
    args = repeat.title_args or {}
    assert [row["reason"] for row in args["left_out_before"]] == [TOO_YOUNG]
    # An ordinary repeat, with the drug that works here: not "the ticks survived".
    assert (args["next"], "retreat" in args) == ("AMITRAZ", False)


async def test_the_dip_asked_again_waits_14_days_after_a_dose_that_worked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-02 (IR25): the dip of day 1 worked; the shed is dipped again too early,
    on day 9, by a person's word, and that one the ticks survive. Found on day 14,
    the dip is asked again from day 15, not on day 14; given then, it is the shed's
    second, and nothing more is asked."""
    w, shed, goats = await _ticks(client, monkeypatch)
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.sweep(6)
    assert (await shed.recheck(1, ticks=0))["result"] == "WORKED"
    await w.sweep(9)
    await shed.dip(goats, early=True)
    assert await asked(w) == [(REPEAT, 23, goats)]
    await w.sweep(14)
    assert (await shed.recheck(9))["result"] == "FAILED"
    assert await shed.board() == []
    assert await asked(w) == [(REPEAT, 15, goats)]
    again = await w.one(REPEAT)
    assert (again.title_args or {})["retreat"] is True
    await w.sweep(15)
    await shed.dip(goats, "amitraz", ticks=None)
    await w.finish(REPEAT)
    assert await asked(w) == []


async def test_half_a_shed_dipped_again_leaves_the_others_on_the_same_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-03: two of the five are dipped again on day 6. The duty goes on asking
    for the other three, by name and on its form, and not for the two; they are
    asked their own repeat 14 days later. The day after the last one is dipped,
    nobody having tapped Done, the sweep closes it."""
    w, shed, goats = await _ticks(client, monkeypatch)
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.sweep(6)
    await shed.recheck(1)
    await shed.dip(goats[:2], "amitraz", answer="TEST_DIP")
    duty = await w.one(FIRST)
    assert await asked(w) == [(FIRST, 6, goats[2:]), (REPEAT, 20, goats[:2])]
    assert (duty.title_args or {})["treated_ids"] == goats[:2]
    tags = [(await w.goat(goat)).tag_number for goat in goats]
    assert duty.title.endswith(f": {', '.join(tags[2:])}"), duty.title
    assert (await shed.form(duty.id))["target_animal_ids"] == goats[2:]

    await w.sweep(7)
    await shed.dip(goats[2:], "amitraz")
    (row,) = await shed.board()
    assert row["treatment_record_url"] is None, "nobody is left to treat on it"
    await w.sweep(8)
    assert await shed.board() == []
    (closed,) = [task for task in await w.tasks(FIRST, status=None) if task.id == duty.id]
    assert (closed.status, (closed.title_args or {})["closure"]) == ("DONE", "answered")
    assert await asked(w) == [(REPEAT, 21, goats)]


async def test_a_goat_left_out_of_the_dip_given_again_is_asked_about_at_the_repeat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-18: the last of the five is left out of the dip given again on day 6. The
    repeat of day 20 asks about her with the reason, in the repeat's own words: an
    upcoming duty that said 'ticks survived: treat again' would have the others
    dipped two weeks early."""
    w, shed, goats = await _ticks(client, monkeypatch)
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.sweep(6)
    await shed.recheck(1)
    again = await w.one(FIRST)
    assert (await w.leave_out(again.id, goats[4:], "Kids this week")).status_code == 200
    await shed.dip(goats[:4], "amitraz", ticks=None)
    await w.finish(FIRST)
    assert await asked(w) == [(REPEAT, 20, goats)]
    repeat = await w.one(REPEAT)
    args = repeat.title_args or {}
    assert [row["animal_id"] for row in args["left_out_before"]] == goats[4:]
    assert "Skin parasite treatment again" in repeat.title and "survived" not in repeat.title
    assert "retreat" not in args and not any(row.startswith("tick:") for row in args["sources"])


async def test_a_test_dip_the_day_before_is_part_of_the_treatment_that_failed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-04 (R60): three goats are test-dipped on day 1, the other five on day 2
    with their ticks counted. The recount of the five judges the drug for the
    whole treatment: all eight are asked again, on one duty."""
    w, shed, goats = await _ticks(client, monkeypatch, 8)
    await shed.dip(goats[:3], answer="TEST_DIP")
    await w.sweep(2)
    await shed.dip(goats[3:])
    await w.finish(FIRST)
    await w.sweep(7)
    await shed.recheck(2)
    assert await asked(w) == [(FIRST, 7, goats)]
    # A dose of three days later is another treatment.
    await shed.dip(goats[:1], "amitraz", ticks=None)
    assert await asked(w) == [(FIRST, 7, goats[1:]), (REPEAT, 21, goats[:1])]


@pytest.mark.parametrize("scope", ["pen", "batch"])
async def test_a_second_load_dipped_apart_keeps_its_own_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    """RB7-05: load 2 comes with lice on day 4 and is dipped by itself. Load 1's
    dip of day 1 is found to have failed on day 6: only load 1 is dipped again,
    whichever way its record was made, and load 2 waits for its second."""
    w, shed, goats = await _ticks(client, monkeypatch, 4)
    first = w.batch
    await shed.dip(goats, batch=first if scope == "batch" else None)
    await w.finish(FIRST)
    w.at(4)
    _second, more = await w.buy(2, "F", 18)
    await w.arrival([goat_row(more[0], findings=["LICE"]), goat_row(more[1])])
    await shed.dip(more, answer="TEST_DIP")
    await w.finish(FIRST)
    await w.sweep(6)
    check = await shed.recheck(1)
    assert check["purchase_batch_id"] == (first if scope == "batch" else None)
    assert await asked(w) == [(FIRST, 6, goats), (REPEAT, 18, more)]
    await shed.dip(goats, "amitraz", ticks=None)
    await w.finish(FIRST)
    assert await asked(w) == [(REPEAT, 20, [*goats, *more])]


async def test_goats_that_came_after_the_failed_dip_are_treated_with_the_others(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-06: a clean load of day 3 waits for the shed's repeat. On day 6 the
    first dip is found to have failed: the whole shed is dipped, on one duty of
    that day, never overdue since day 3. When the crew dips the first load only,
    the others stay on that duty."""
    w, shed, goats = await _ticks(client, monkeypatch, 4)
    await shed.dip(goats)
    await w.finish(FIRST)
    w.at(3)
    _batch, more = await w.buy(2, "F", 18)
    await w.arrival([goat_row(goat) for goat in more])
    assert await asked(w) == [(REPEAT, 15, [*goats, *more])]
    await w.sweep(6)
    await shed.recheck(1)
    assert await asked(w) == [(FIRST, 6, [*goats, *more])]
    duty = await w.one(FIRST)
    await shed.dip(goats, "amitraz", ticks=None)
    assert await asked(w) == [(FIRST, 6, more), (REPEAT, 20, goats)]
    assert (await w.one(FIRST)).id == duty.id
    await w.sweep(7)
    assert await asked(w) == [(FIRST, 6, more), (REPEAT, 20, goats)]


async def test_a_kid_born_in_the_shed_is_dipped_again_with_her_dam(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-07: a doe kids on day 14; the twins have their first dip with the shed's
    second on day 15, and the ticks survive it. The does are owed their second
    again and the twins their first: one dip, one duty. Left out of it, the twins
    are asked nothing more."""
    w = await World.start(client, monkeypatch)
    _batch, (doe, mate) = await w.buy(2, "F", 30)
    await w.seller_says(doe, 137)
    await w.arrival([goat_row(doe, findings=["TICKS"]), goat_row(mate)])
    shed = Shed(w)
    await shed.dip([doe, mate])
    await w.finish(FIRST)
    await w.sweep(6)
    await shed.recheck(1, ticks=0)
    w.at(14)
    twins = await w.kids(doe, "F", "M")
    await w.sweep(15)
    everyone = [doe, mate, *twins]
    assert await asked(w) == [(REPEAT, 15, everyone)]
    await shed.dip(everyone)
    await w.finish(REPEAT)
    assert await asked(w) == [(LATE, 29, twins)]
    await w.sweep(20)
    await shed.recheck(15)
    assert await asked(w) == [(REPEAT, 20, everyone)]
    assert [row["title_key"] for row in await shed.board()] == [REPEAT]
    duty = await w.one(REPEAT)
    assert (await w.leave_out(duty.id, twins, TOO_YOUNG)).status_code == 200
    assert (await shed.form(duty.id))["target_animal_ids"] == [doe, mate]
    await shed.dip([doe, mate], "amitraz", ticks=None)
    await w.finish(REPEAT)
    await w.sweep(34)
    assert await asked(w) == []


# ---------------------------------------------------------------------------
# The drug, the day, and a person's word
# ---------------------------------------------------------------------------
async def test_every_duty_of_the_shed_names_the_farms_next_drug(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-08 (OD-7, R60): one goat is put off to day 9, the others are dipped and
    the drug fails. Her own duty says so too: deltamethrin no longer works here.
    When amitraz fails as well, the duty asks for the drug the vet names."""
    w, shed, goats = await _ticks(client, monkeypatch, 6)
    late = goats[5]
    duty = await w.one(FIRST)
    put_off = await w.leave_out(duty.id, [late], "Fever today", again_on=w.d(9).isoformat())
    assert put_off.status_code == 200, put_off.text
    await shed.dip(goats[:5])
    assert (await w.done(duty.id)).status_code == 200
    await w.sweep(8)
    await shed.recheck(1)
    hers = await w.one(FIRST, goat=late)
    args = hers.title_args or {}
    assert (args["next"], args["failed"], "retreat" in args) == ("AMITRAZ", ["deltamethrin"], False)
    assert await asked(w) == [(FIRST, 8, goats[:5]), (FIRST, 9, [late])]

    await w.sweep(9)
    # One dip is owed by today: one duty, of the first of their days.
    assert await asked(w) == [(FIRST, 8, goats)]
    await shed.dip(goats, "amitraz")
    await w.finish(FIRST)
    await w.sweep(14)
    assert (await shed.recheck(9))["tick_drug"]["drug"] == "VET"
    (again,) = await shed.board()
    assert (again["title_args"]["failed"], again["title_args"]["next"]) == (["amitraz"], "VET")
    assert "the drug the vet names" in again["title"]
    assert await asked(w) == [(FIRST, 14, goats)]


async def test_a_recount_put_right_takes_the_second_dip_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-09: the owner voids the wrong recount and types the right one: no tick
    alive. The dip of day 1 counts, nobody is dipped again on day 6, and the
    repeat is due on day 15 as before."""
    w, shed, goats = await _ticks(client, monkeypatch)
    await shed.dip(goats)
    await w.finish(FIRST)
    before = await asked(w)
    await w.sweep(6)
    wrong = await shed.recheck(1)
    assert await asked(w) == [(FIRST, 6, goats)]
    assert (await shed.void_recheck(wrong, worked=True))["result"] == "WORKED"
    assert await asked(w) == before == [(REPEAT, 15, goats)]
    assert await shed.board() == []
    assert await w.settle_now() == 0


async def test_the_dip_given_again_and_voided_is_asked_from_the_next_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-10 (EC18): the amitraz of day 6 was never given; its record is voided on
    day 7. The shed is owed it from day 7, still on one duty."""
    w, shed, goats = await _ticks(client, monkeypatch)
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.sweep(6)
    await shed.recheck(1)
    given = await shed.dip(goats, "amitraz", ticks=None)
    await w.finish(FIRST)
    w.at(7)
    await w.void_event(given, "Never given", scope="entry")
    assert await asked(w) == [(FIRST, 7, goats)]
    assert len(await shed.board()) == 1


async def test_ticks_counted_days_ago_are_asked_for_today(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-11: the count of day 6 is typed on day 9: the dip is due the day the app
    knows of it, and says when the ticks were found alive."""
    w, shed, goats = await _ticks(client, monkeypatch)
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.sweep(9)
    await shed.recheck(1, counted=6)
    (again,) = await shed.board()
    assert (again["due_date"], again["title_args"]["failed_on"]) == (
        w.d(9).isoformat(),
        w.d(6).isoformat(),
    )


async def test_the_owners_skip_of_the_re_treat_is_not_asked_again_beside_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-12 (IR34): the owner skips the shed's duty with a reason. No other duty
    takes its place, on that day or on the next."""
    w, shed, goats = await _ticks(client, monkeypatch)
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.sweep(6)
    await shed.recheck(1)
    skipped = await w.skip((await w.one(FIRST)).id, "The vet will spray them himself")
    assert skipped.status_code == 200, skipped.text
    assert await shed.board() == []
    await w.sweep(7)
    assert await shed.board() == []


# ---------------------------------------------------------------------------
# Where no skin course reaches them: medicine-fu-01's own duty, once
# ---------------------------------------------------------------------------
async def test_a_shed_with_no_finding_is_re_treated_by_one_tick_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-13: the arrival check found no parasite, the crew dips all the same and
    the ticks survive: the tick re-treat asks the shed. Ticks typed late on the
    check start the shed's course, which takes over. A kid left out of that stays
    out when the finding is voided and the tick re-treat asks again."""
    w, shed, goats = await _ticks(client, monkeypatch, 6, found=False)
    await shed.dip(goats)
    await w.sweep(6)
    failed = await shed.recheck(1)
    (duty,) = await shed.board()
    assert (duty["title_key"], duty["due_date"]) == (RETREAT, w.d(6).isoformat())
    assert duty["id"] in failed["follow_up_task_ids"]
    assert await w.settle_now() == 0

    page = await w.batch_page()
    await w.void_check({"inspection": page["inspections"][0]})
    late = await w.arrival([goat_row(goat, findings=["TICKS"]) for goat in goats], on=w.d(1))
    assert await asked(w) == [(FIRST, 6, goats)]
    (hers,) = await shed.board()
    assert hers["title_key"] == FIRST
    closed = [task for task in await w.tasks(RETREAT, status=None) if task.id == duty["id"]]
    assert [(task.status, task.skipped_by_id) for task in closed] == [("SKIPPED", None)]

    kid = goats[5]
    assert (await w.leave_out(hers["id"], [kid], TOO_YOUNG)).status_code == 200
    await w.void_check(late)
    (again,) = await shed.board()
    assert again["title_key"] == RETREAT
    assert [row["animal_id"] for row in again["title_args"]["left_out"]] == [kid]
    assert again["title"].endswith(f" — leave out: {(await w.goat(kid)).tag_number}")
    form = await shed.form(again["id"])
    assert (form["target_animal_ids"], [row["reason"] for row in form["treats_left_out"]]) == (
        goats[:5],
        [TOO_YOUNG],
    )
    # Dipped again and never tapped: like the shed's own duty, the next day's
    # sweep closes it.
    await shed.dip(goats[:5], "amitraz", ticks=None)
    await w.sweep(7)
    assert await shed.board() == []


async def test_two_failed_dips_of_one_shed_are_one_re_treat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-14: no finding; three goats are dipped on day 1 and the other three on
    day 3, each set counted, and both fail. The whole pen is re-treated: one duty,
    whose form lists the six. When its check no longer stands, the other's asks."""
    w, shed, goats = await _ticks(client, monkeypatch, 6, found=False)
    await shed.dip(goats[:3])
    w.at(3)
    await shed.dip(goats[3:])
    await w.sweep(8)
    first = await shed.recheck(1)
    second = await shed.recheck(3)
    assert (first["result"], second["result"]) == ("FAILED", "FAILED")
    (duty,) = await shed.board()
    assert (duty["title_key"], duty["title_args"]["check_id"]) == (RETREAT, first["id"])
    assert (await shed.form(duty["id"]))["target_animal_ids"] == goats

    await shed.void_recheck(first, worked=True)
    (other,) = await shed.board()
    assert other["title_args"]["check_id"] == second["id"]
    assert (await shed.form(other["id"]))["target_animal_ids"] == goats[3:]


async def test_the_last_goat_left_out_ends_the_sheds_tick_re_treat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-15: the finding is voided after every goat was left out of the shed's
    re-treat: nobody is asked, by any duty."""
    w, shed, goats = await _ticks(client, monkeypatch, 3)
    check = {"inspection": (await w.batch_page())["inspections"][0]}
    await shed.dip(goats)
    await w.finish(FIRST)
    await w.sweep(6)
    await shed.recheck(1)
    duty = await w.one(FIRST)
    assert (await w.leave_out(duty.id, goats, "The vet sprays them")).status_code == 200
    assert await shed.board() == []
    await w.void_check(check)
    assert await shed.board() == []
    assert await w.settle_now() == 0


# ---------------------------------------------------------------------------
# Goats that left the shed since
# ---------------------------------------------------------------------------
async def test_goats_released_since_are_re_treated_where_they_are(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-16 (R19): the shed is dipped on day 40, one doe left out by the vet's
    word. Four goats have left it when the ticks are found alive on day 45: their
    pen is re-treated, without the doe, by name and on its form; those still in the
    shed by the shed's own duty."""
    w, shed, goats = await _ticks(client, monkeypatch)
    doe = goats[3]
    w.at(40)
    duty = await w.one(FIRST)
    assert (await w.leave_out(duty.id, [doe], "Weak after kidding")).status_code == 200
    treated = [goat for goat in goats if goat != doe]
    await shed.dip(treated)
    await w.finish(FIRST)
    w.at(45)
    for goat in goats[:4]:
        await set_goat(goat, current_bucket="BREEDING")
    await shed.recheck(40)
    herd = [row for row in await shed.board() if row["title_key"] == RETREAT]
    assert [row["title_args"]["bucket"] for row in herd] == ["BREEDING"]
    tag = (await w.goat(doe)).tag_number
    assert herd[0]["title"].endswith(f" — leave out: {tag}"), herd[0]["title"]
    link = herd[0]["treatment_record_url"]
    assert f"bucket=BREEDING&duty={herd[0]['id']}" in link
    form = await shed.form(herd[0]["id"], "BREEDING")
    assert form["target_animal_ids"] == goats[:3]
    assert [row["animal_id"] for row in form["treats_left_out"]] == [doe]


async def test_the_next_load_is_not_dipped_twice_for_goats_that_left_for_a_kidding_pen(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-19 (R19): the shed was dipped on day 40 and all its does went to kid. By
    day 45, when the ticks are found alive, another load stands in the shed and is
    owed its own first dip. That load is asked it once; the does, only ever spot
    treated, are re-treated by their batch, less the one left out of the dip, and
    that duty waits for them: the new load's dip does not close it. No pen's form
    lists them, so its link opens a blank record."""
    w, shed, does = await _ticks(client, monkeypatch, 4)
    first, weak = w.batch, does[3]
    w.at(40)
    duty_40 = await w.one(FIRST)
    assert (await w.leave_out(duty_40.id, [weak], "Weak, the vet says no")).status_code == 200
    await shed.dip(does[:3])
    await w.finish(FIRST)
    w.at(44)
    second, more = await w.buy(2, "F", 18)
    await w.arrival([goat_row(goat, findings=["TICKS"]) for goat in more])
    for doe in does:
        await set_goat(doe, current_bucket="DELIVERY")
    w.at(45)
    await w.settle_now()
    failed = await shed.recheck(40)
    assert await asked(w) == [(FIRST, 44, more)]

    async def their_own() -> list[int]:
        rows = [row for row in await shed.board() if row["title_key"] == RETREAT]
        assert [row["title_args"].get("batch") for row in rows] == [first]
        assert [goat["animal_id"] for goat in rows[0]["title_args"]["left_out"]] == [weak]
        assert rows[0]["treatment_record_url"] == "/health/new?create=1&type=TREATMENT"
        return [int(row["id"]) for row in rows]

    (duty,) = await their_own()
    assert duty in failed["follow_up_task_ids"]
    assert (await w.one(FIRST)).purchase_batch_id == second
    await shed.dip(more, "amitraz", ticks=None)
    await w.finish(FIRST)
    await w.sweep(46)
    assert await their_own() == [duty]


async def test_a_herd_goat_isolated_in_the_shed_has_her_own_words(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB7-17: only a herd goat isolated in the shed is still owed the dip again:
    her own duty names her, the drug that failed and the one to use."""
    w, shed, goats = await _ticks(client, monkeypatch, 2)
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
    await shed.dip([*goats, doe])
    await w.finish(FIRST)
    await w.sweep(6)
    await shed.recheck(1)
    assert await asked(w) == [(FIRST, 6, [*goats, doe])]
    await shed.dip(goats, "amitraz", ticks=None)
    hers = await w.one(FIRST, goat=doe)
    assert (hers.purchase_batch_id, hers.animal_id, listed_on(hers)) == (None, doe, [doe])
    assert hers.title.startswith("Ticks survived deltamethrin") and "HOME-1" in hers.title
    assert "amitraz" in hers.title
