"""Repair 6 of quarantine-v2 round B: a drench still owed and the week around it.

R11 and I5: no PPR, goat pox or FMD on or within 6 days after a quarantine
drench, while one is owed, or in the 6 days before one. ``coming_drenches`` is
the one answer to "when is she still to be drenched", read by the dose plan and
by every record form: a fluke drench or re-drench whose day has passed is still
owed, and a goat only her last closantel keeps off the shed's re-drench has a
day of her own already. R8 (2) and (3): a drench typed on every goat's own page
finishes the batch's duty.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date

import httpx
import pytest

from app.models import Task
from app.services.quarantine_steps import GIVEN_SINCE_CLOSURE, GIVEN_SINCE_NOTE

from .quarantine_v2_b_helpers import count, goat_row, lab, sample_of, task_by_id
from .quarantine_v2_b_world import FLUKE_POOL, POOL_OK, Shelf, World
from .quarantine_v2_helpers import listed_on, mark, review, step
from .test_quarantine_v2_b_repair5_drench import _day_4, _shed

FLUKE = "quarantine_fluke_drench"
REDRENCH = "quarantine_redrench"
CATCH_UP = "quarantine_drench_catch_up"
AFTER_COUNTS = "quarantine_redrench_counts"
PPR, POX, FMD = (
    "quarantine_ppr_vaccine",
    "quarantine_goat_pox_vaccine",
    "quarantine_fmd_vaccine",
)
LATER_PPR, LATER_POX = "quarantine_catch_up_ppr", "quarantine_catch_up_goat_pox"
SPACING = "QUARANTINE_DRENCH_SPACING"


async def _pale_on_day_11(w: World, *goats: int) -> None:
    """Their PPR and goat pox are put off on day 11 (pale eyelids); the others
    get theirs."""
    w.at(11)
    for key in (PPR, POX):
        await mark(w.client, w.headers, await step(w.batch, key), list(goats), ["FAMACHA_4_5"])
        await w.vaccinate(key)
    await w.vaccinate(FMD)


async def _held(w: World, duty: Task) -> dict[int, tuple[str, str | None, Mapping[str, object]]]:
    """{goat: (reason, give from, detail)} of the goats a vaccine step's form
    leaves out today."""
    shown = await review(w.client, w.headers, w.batch, duty, event_date=w.day.isoformat())
    return {
        int(row["animal_id"]): (row["reason"], row["give_from"], row["detail"] or {})
        for row in shown["deferred"]
    }


async def _own_ppr(w: World, goat: int) -> httpx.Response:
    """A PPR dose typed today on her own page."""
    return await w.client.post(
        "/api/health/events",
        json={
            "animal_id": goat,
            "type": "VACCINE",
            "date": w.day.isoformat(),
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
        },
        headers=w.headers,
    )


async def _due(w: World, goat: int, *keys: str) -> dict[str, int | None]:
    return dict(await w.asked_of(goat, *keys))


# ---------------------------------------------------------------------------
# A goat off the shed's re-drench only for her closantel (issues 3 and 5)
# ---------------------------------------------------------------------------
async def _late_drinker(w: World, shelf: Shelf) -> int:
    """The last buck does not drink on day 4 and has his four drugs on day 5; his
    pen mate's day-18 count finds eggs: the shed's re-drench is due day 25, his
    own on day 26, when his closantel is 21 days old."""
    late = w.goats[-1]
    await _day_4(w, shelf, later=[late])
    w.at(5)
    given = await w.drench_these(await w.one(CATCH_UP), [late], shelf.four)
    assert given.status_code == 201, given.text
    await _pale_on_day_11(w, late)
    await w.sweep(18)
    await w.counted({w.goats[0]: 400})
    return late


async def test_his_own_re_drench_day_holds_his_vaccines_before_its_duty_exists(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-11 (blocking issues 3 and 5, A): on the morning of day 25 the shed's
    re-drench leaves him out for his closantel alone. The plan has moved his PPR
    and goat pox past day 26 + 7, his own page refuses a PPR and says why with
    the day of his own drench, and the re-drench worked first or last gives the
    same day."""
    w, shelf = await _shed(client, monkeypatch, 2, age=12)
    late = await _late_drinker(w, shelf)
    await w.sweep(25)
    redrench = await w.one(REDRENCH)
    listed, left = await w.listed(redrench)
    assert (listed, left) == ([w.goats[0]], {late: "FIRST_DRENCH_RECENT"})
    vaccines = await _due(w, late, LATER_PPR, LATER_POX)
    assert set(vaccines) == {LATER_PPR, LATER_POX}
    assert all(day is not None and day >= 33 for day in vaccines.values()), vaccines
    refused = await _own_ppr(w, late)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["reasons"] == [SPACING]
    reason, give_from, detail = (await _held(w, await w.one(LATER_PPR, goat=late)))[late]
    assert (reason, give_from) == (SPACING, w.d(33).isoformat())
    assert (detail["variant"], detail["due"]) == ("listed", w.d(26).isoformat())

    given = await w.drench_these(redrench, listed, shelf.four)
    assert given.status_code == 201, given.text
    assert w.n((await w.one(CATCH_UP, goat=late)).due_date) == 26
    assert await _due(w, late, LATER_PPR, LATER_POX) == vaccines
    assert await w.settle_now() == 0


async def test_a_count_of_his_own_still_to_come_puts_no_drench_in_the_plan(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-11: a buck whose first four drugs are under 14 days old on the
    re-drench's day has a count of his own to come: nothing says he will be
    drenched, so his vaccines wait only for the drench he had."""
    w, shelf = await _shed(client, monkeypatch, 2, age=12)
    late = w.goats[-1]
    await _day_4(w, shelf, later=[late])
    w.at(12)
    given = await w.drench_these(await w.one(CATCH_UP), [late], shelf.four)
    assert given.status_code == 201, given.text
    await w.sweep(18)
    await w.counted({w.goats[0]: 400})
    await w.sweep(25)
    _listed, left = await w.listed(await w.one(REDRENCH))
    assert left == {late: "FIRST_DRENCH_RECENT"}
    allowed = await _own_ppr(w, late)
    assert allowed.status_code == 201, allowed.text


# ---------------------------------------------------------------------------
# A drench whose day has passed (issues 3 and 5, B)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("overdue", [FLUKE, REDRENCH])
async def test_an_overdue_drench_holds_the_live_vaccines_and_says_its_missed_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, overdue: str
) -> None:
    """RB6-12: the drugs are not here yet. Two days after the drench's day the
    form refuses a PPR and names the day that was missed; nothing is due for the
    buck before the drench is given."""
    fluke = overdue == FLUKE
    w, shelf = await _shed(client, monkeypatch, 2, age=12, pool=FLUKE_POOL if fluke else POOL_OK)
    pale = w.goats[-1]
    await _day_4(w, shelf)
    await _pale_on_day_11(w, pale)
    await w.sweep(18)
    if not fluke:
        await w.counted({w.goats[0]: 400})
    missed = 18 if fluke else 25
    for day in range(missed, missed + 5):
        await w.sweep(day)
        due = await _due(w, pale, LATER_PPR, LATER_POX)
        assert due and all(on is not None and on >= day + 7 for on in due.values()), (day, due)
    refused = await _own_ppr(w, pale)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["reasons"] == [SPACING]
    duty = await w.one(LATER_PPR, goat=pale)
    held = await _held(w, duty)
    assert held[pale][0] == SPACING and held[pale][1] == w.d(missed + 11).isoformat()
    assert held[pale][2]["variant"] == "overdue"
    assert held[pale][2]["due"] == w.d(missed).isoformat()


async def test_the_owners_skip_of_an_overdue_drench_frees_the_vaccines(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-12: the fluke drench of a load whose pool was never read is given to be
    safe. While it stands overdue the doe's PPR waits; the owner skips it, and
    the PPR is due the same day."""
    w, shelf = await _shed(client, monkeypatch, 2, sex="F", age=18, pool=None)
    pale = w.goats[-1]
    await _day_4(w, shelf)
    await _pale_on_day_11(w, pale)
    await w.sweep(18)
    duty = await w.one(FLUKE)
    assert (duty.title_args or {})["baseline_missed"] is True
    await w.sweep(25)
    held_until = (await _due(w, pale, LATER_PPR))[LATER_PPR]
    assert held_until is not None and held_until >= 32
    skipped = await w.skip(duty.id, "The laboratory found no fluke in the pond snails")
    assert skipped.status_code == 200, skipped.text
    await w.sweep(25)
    assert await _due(w, pale, LATER_PPR) == {LATER_PPR: 25}
    assert await w.vaccinate(LATER_PPR) == [pale]


async def test_the_day_a_drench_is_given_late_starts_the_vaccines_week(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-12 (IR24): the shed's day-25 re-drench given on day 29: his PPR comes
    at least 7 days after it, and no sweep between moves it before."""
    w, shelf = await _shed(client, monkeypatch, 2, age=12)
    pale = w.goats[-1]
    await _day_4(w, shelf)
    await _pale_on_day_11(w, pale)
    await w.sweep(18)
    await w.counted({w.goats[0]: 400})
    await w.sweep(29)
    await w.drench(shelf.four, REDRENCH)
    due = (await _due(w, pale, LATER_PPR))[LATER_PPR]
    assert due is not None and due >= 36
    for day in range(30, due):
        await w.sweep(day)
        assert (await _due(w, pale, LATER_PPR))[LATER_PPR] == due, day
    w.at(due)
    assert await w.listed(await w.one(LATER_PPR, goat=pale)) == ([pale], {})


async def test_a_mange_injection_holds_the_vaccines_once_given_not_while_only_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-14 (H08-GAP; the owner's choice for sign-off): two bucks with mange,
    injected on days 1 and 15. The day-11 vaccines go first, whatever is due on
    day 15; the injection given on day 15 holds the pale one's PPR to day 25."""
    w = await World.start(client, monkeypatch)
    _batch, (buck, pale) = await w.buy(2, "M", 12)
    await w.arrival([goat_row(goat, findings=["ITCHY_CRUSTED"]) for goat in (buck, pale)])
    for goat in (buck, pale):
        await w.sampled(
            "quarantine_skin_scraping", goat, "SKIN_SCRAPING", lab("SKIN_SCRAPING", "POSITIVE")
        )
        await w.inject(goat)
    await _day_4(w, await w.shelf())
    w.at(11)
    assert await w.asked_of(buck, "quarantine_mange_repeat") == [("quarantine_mange_repeat", 15)]
    assert set((await w.listed(await step(w.batch, PPR)))[0]) == {buck, pale}
    await _pale_on_day_11(w, pale)
    await w.sweep(15)
    await w.inject(pale)
    await w.sweep(18)
    assert (await _due(w, pale, LATER_PPR))[LATER_PPR] == 25
    refused = await _own_ppr(w, pale)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["reasons"] == [SPACING]


# ---------------------------------------------------------------------------
# The batch's drench typed on the goats' own pages (issue 6)
# ---------------------------------------------------------------------------
async def _own_page(w: World, goat: int, products: list[int], on: date | None = None) -> int:
    typed = await w.own_record(goat, products, on)
    assert typed.status_code == 201, typed.text
    body = typed.json()
    return int((body[0] if isinstance(body, list) else body)["id"])


@pytest.mark.parametrize("goats", [1, 3])
@pytest.mark.parametrize("which", [FLUKE, REDRENCH])
async def test_a_drench_on_every_goats_own_page_finishes_the_batchs_duty_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, which: str, goats: int
) -> None:
    """RB6-13 (blocking issue 6): the duty is done by nobody, on the day of the
    last of those doses, with the note that it was given since; it never comes
    back, and nothing of it holds the release."""
    fluke = which == FLUKE
    w, shelf = await _shed(
        client, monkeypatch, goats, age=12, pool=FLUKE_POOL if fluke else POOL_OK
    )
    await _day_4(w, shelf)
    await w.sweep(18)
    if not fluke:
        await w.counted(dict.fromkeys(w.goats, 400))
        await w.sweep(25)
    duty = await w.one(which)
    for index, goat in enumerate(w.goats):
        standing = await task_by_id(duty.id)
        assert (standing.status, standing.due_date) == ("PENDING", duty.due_date), index
        await _own_page(w, goat, shelf.of("triclabendazole") if fluke else shelf.four)
    closed = await task_by_id(duty.id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    args = closed.title_args or {}
    assert (args["closure"], args["system_note"]) == (GIVEN_SINCE_CLOSURE, GIVEN_SINCE_NOTE)
    assert args["recorded_on"] == w.day.isoformat()
    for day in range(int(w.n(w.day) or 0) + 1, 48, 3):
        await w.sweep(day)
        assert await w.asked(which, CATCH_UP) == [], day
    if not fluke:
        counts = await w.tasks(AFTER_COUNTS, status=None)
        assert [listed_on(task) for task in counts] == [w.goats]
        assert w.n(counts[0].due_date) == 25 + 14
    assert await w.settle_now() == 0


async def test_the_goats_left_keep_the_duty_and_its_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-13: two of three typed on their own pages: the duty stays on day 25
    for the third (it went to day 46, 21 days after their new closantel, when
    all three were), and the crew's record of it closes it."""
    w, shelf = await _shed(client, monkeypatch, 3, age=12)
    await _day_4(w, shelf)
    await w.sweep(18)
    await w.counted(dict.fromkeys(w.goats, 400))
    await w.sweep(25)
    for goat in w.goats[:2]:
        await _own_page(w, goat, shelf.four)
    await w.sweep(26)
    duty = await w.one(REDRENCH)
    assert w.n(duty.due_date) == 25
    listed, left = await w.listed(duty)
    assert listed == w.goats[2:]
    assert left == dict.fromkeys(w.goats[:2], "FULL_COMBINATION")
    given = await w.drench_these(duty, listed, shelf.four)
    assert given.status_code == 201, given.text
    await w.sweep(27)
    assert await w.asked(REDRENCH, CATCH_UP) == []


async def test_a_goat_too_soon_after_her_closantel_gets_her_own_once_the_others_had_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-13: the third goat had her four drugs on day 9. The two others'
    re-drench is typed on their own pages on day 25: the batch's duty is done,
    and hers is asked alone on day 30, 21 days after her closantel."""
    w, shelf = await _shed(client, monkeypatch, 3, age=12)
    late = w.goats[2]
    await _day_4(w, shelf, later=[late])
    w.at(9)
    given = await w.drench_these(await w.one(CATCH_UP), [late], shelf.four)
    assert given.status_code == 201, given.text
    await w.sweep(18)
    await w.counted(dict.fromkeys(w.goats[:2], 400))
    await w.sweep(25)
    duty = await w.one(REDRENCH)
    for goat in w.goats[:2]:
        await _own_page(w, goat, shelf.four)
    assert (await task_by_id(duty.id)).status == "DONE"
    hers = await w.one(CATCH_UP)
    assert (listed_on(hers), w.n(hers.due_date)) == ([late], 30)
    w.at(30)
    assert await w.cautions(hers, [late], shelf.four) == []
    assert await w.settle_now() == 0


async def test_a_result_read_after_the_drench_books_no_second_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-13 (IR24): the pots of day 18 are at the laboratory; the vet drenches
    every goat on day 25, on their own pages; the counts come back on day 27 with
    eggs. The drench they ask for was given: none is booked, and the counts after
    it are due 14 days after that drench."""
    w, shelf = await _shed(client, monkeypatch, 2, age=12)
    await _day_4(w, shelf)
    await w.sweep(18)
    pots = await w.counted(dict.fromkeys(w.goats, None))
    await w.sweep(25)
    for goat in w.goats:
        await _own_page(w, goat, shelf.four)
    w.at(27)
    for goat in w.goats:
        await w.results(int(sample_of(pots, goat, "FEC")["id"]), [count(400)])
    for day in (27, 28, 46):
        await w.sweep(day)
        assert await w.asked(REDRENCH, CATCH_UP) == [], day
    after = await w.one(AFTER_COUNTS)
    assert (listed_on(after), w.n(after.due_date)) == (w.goats, 39)


async def test_an_own_page_drench_voided_after_it_closed_the_duty_is_owed_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-13 (IR26): the dose was typed for the wrong goat: hers alone is asked
    again the next day, on a duty of her own."""
    w, shelf = await _shed(client, monkeypatch, 3, age=12)
    await _day_4(w, shelf)
    await w.sweep(18)
    await w.counted(dict.fromkeys(w.goats, 400))
    await w.sweep(25)
    typed = [await _own_page(w, goat, shelf.four) for goat in w.goats]
    assert await w.asked(REDRENCH, CATCH_UP) == []
    w.at(26)
    await w.void_event(typed[0], "Typed for the wrong goat")
    hers = await w.one(CATCH_UP)
    assert (listed_on(hers), (hers.title_args or {}).get("redrench")) == ([w.goats[0]], True)
    assert w.n(hers.due_date) == 27
    assert await w.asked(REDRENCH) == []


async def test_a_drench_on_her_own_page_that_lacks_a_drug_finishes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-13: fenbendazole alone is not the re-drench: the duty stays, on its
    day, for her."""
    w, shelf = await _shed(client, monkeypatch, 2, age=12)
    await _day_4(w, shelf)
    await w.sweep(18)
    await w.counted(dict.fromkeys(w.goats, 400))
    await w.sweep(25)
    await _own_page(w, w.goats[0], shelf.of("fenbendazole"))
    await _own_page(w, w.goats[1], shelf.four)
    await w.sweep(26)
    duty = await w.one(REDRENCH)
    assert w.n(duty.due_date) == 25
    assert (await w.listed(duty))[0] == w.goats[:1]


async def test_a_fluke_drench_that_lists_nobody_closes_with_no_dose_and_stays_closed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-15 (R8 (3), CAL-BAKRID): the pool was never taken and both bucks are
    held for Bakrid: the drench given to be safe lists nobody. It holds no
    vaccine, the crew closes it with no dose, and it never comes back."""
    w, shelf = await _shed(client, monkeypatch, 2, age=12, pool=None)
    pale = w.goats[-1]
    await _day_4(w, shelf)
    await _pale_on_day_11(w, pale)
    await w.sweep(25)
    duty = await w.one(FLUKE)
    assert await w.listed(duty) == ([], dict.fromkeys(w.goats, "BAKRID_HOLD"))
    assert await _due(w, pale, LATER_PPR) == {LATER_PPR: 25}
    assert await w.vaccinate(LATER_PPR) == [pale]
    closed = await w.drench_these(duty, [], shelf.of("triclabendazole"))
    assert closed.status_code == 201, closed.text
    assert (await task_by_id(duty.id)).status == "DONE"
    for day in (26, 32, 45):
        await w.sweep(day)
        assert await w.asked(FLUKE, CATCH_UP) == [], day
