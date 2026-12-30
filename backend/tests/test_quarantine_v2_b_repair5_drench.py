"""quarantine-v2 round B, repair 5: the drenches, the worm counts and what was
left out of a drench (R4, R7, R8, R10, R16, R18, R35, Q14, Q18, CAL-BAKRID).

A goat had a drench when a live dose of hers gives it, whatever day it was typed
for; a drug the app's own mark told the crew to leave out counts as given
(IR31); a re-drench and a failing count exist only after her own four drugs
(IR32); and no goat is asked closantel twice within 21 days (IR43).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date

import httpx
import pytest

from app.simulation import market
from app.utils import add_months

from .medicine_register_helpers import register_product
from .quarantine_v2_b_helpers import count, goat_row, lab, sample_of, task_by_id
from .quarantine_v2_b_world import BOUGHT, FLUKE_POOL, POOL_OK, Shelf, World, pregnant
from .quarantine_v2_helpers import listed_on, own_age, step
from .type_helpers import JsonObject

DEWORM = "quarantine_deworm"
CATCH_UP = "quarantine_drench_catch_up"
FLUKE = "quarantine_fluke_drench"
REDRENCH = "quarantine_redrench"
COUNTS = "quarantine_dung_counts"
COUNT_CATCH_UP = "quarantine_count_catch_up"
AFTER_COUNTS = "quarantine_redrench_counts"
DRENCHES = (DEWORM, CATCH_UP, FLUKE, REDRENCH)


async def _shed(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    goats: int = 3,
    *,
    sex: str = "M",
    age: float = 8,
    born: Mapping[int, date] | None = None,
    pool: JsonObject | None = POOL_OK,
) -> tuple[World, Shelf]:
    """A batch with its day-1 pool read (None: not taken yet) and the medicines
    registered. ``born``: the own birth date of the goat at that place."""
    w = await World.start(client, monkeypatch)
    await w.buy(goats, sex, age)
    for place, day in (born or {}).items():
        await own_age(w.goats[place], day, BOUGHT)
    if pool is not None:
        await w.pool(pool)
    return w, await w.shelf()


def _bakrid(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    calendar = {**market.BAKRID_DATES_BY_YEAR, day.year: ((day.month, day.day),)}
    monkeypatch.setattr(market, "BAKRID_DATES_BY_YEAR", calendar)


async def _day_4(w: World, shelf: Shelf, *, later: Sequence[int] = ()) -> None:
    """The four drugs on day 4 for every listed goat but ``later``."""
    w.at(4)
    duty = await step(w.batch, DEWORM)
    listed, _left = await w.listed(duty)
    given = await w.drench_these(
        duty,
        [goat for goat in listed if goat not in later],
        shelf.four,
        drench_later_ids=list(later),
    )
    assert given.status_code == 201, given.text


async def _failing(w: World, shelf: Shelf, day: int = 25) -> None:
    """Drenched on day 4; the first goat still has eggs on day 18; ``day``."""
    await _day_4(w, shelf)
    w.at(18)
    await w.counted({goat: 0 if index else 400 for index, goat in enumerate(w.goats)})
    await w.sweep(day)


# ---------------------------------------------------------------------------
# The day-18 counts (R13, RC11, V5, W4)
# ---------------------------------------------------------------------------
async def test_a_late_drench_moves_the_count_step_and_the_re_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-15 (R13, RR2): the whole batch drenched on day 6. The count step is
    due on day 20 and its form says so on day 18; a failing count's re-drench
    waits until day 27, 21 days after their closantel, and takes all four drugs
    with no mark."""
    w, shelf = await _shed(client, monkeypatch)
    w.at(6)
    await w.drench(shelf.four)
    await w.sweep(18)
    duty = await w.one(COUNTS)
    assert w.n(duty.due_date) == 20 and "Day 18" not in duty.title
    form = await w.page(duty.id)
    assert {ask["not_before"] for ask in form["asks"]} == {w.d(20).isoformat()}
    assert form["first_day"] == w.d(20).isoformat()
    w.at(20)
    await w.counted({goat: 0 if index else 400 for index, goat in enumerate(w.goats)})
    again = await w.one(REDRENCH)
    assert w.n(again.due_date) == 27
    w.at(27)
    assert await w.cautions(again, w.goats, shelf.four) == []
    given = await w.drench_these(again, w.goats, shelf.four)
    assert given.status_code == 201, given.text


async def test_a_done_of_the_count_step_stands_for_the_goats_due_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-15 (RC11, VR10): one goat drenched on day 4, two on day 5, one on day
    8. The bare Done of day 18 decides for the first alone; the others are
    asked 14 days after their own drench."""
    w, shelf = await _shed(client, monkeypatch, 4)
    first, *others = w.goats
    await _day_4(w, shelf, later=others)
    w.at(5)
    duty = await w.one(CATCH_UP)
    given = await w.drench_these(duty, others[:2], shelf.four, drench_later_ids=others[2:])
    assert given.status_code == 201, given.text
    w.at(8)
    last = await w.own_record(others[2], shelf.four)
    assert last.status_code == 201, last.text
    await w.sweep(18)
    await w.finish(COUNTS)
    await w.sweep(18)
    asked = {
        goat: w.n(task.due_date)
        for task in await w.tasks(COUNT_CATCH_UP)
        for goat in listed_on(task)
    }
    assert asked == {others[0]: 19, others[1]: 19, others[2]: 22}
    assert first not in asked


async def test_a_goat_not_caught_is_counted_the_next_day_while_the_others_wait(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F7, R16 (1): not caught on day 18, while the step stays open for the two
    others. The next day she has an ask of her own and her pot is taken; the
    step then waits for the others alone."""
    w, shelf = await _shed(client, monkeypatch)
    await _day_4(w, shelf)
    w.at(18)
    missed, *others = w.goats
    step_18 = await w.one(COUNTS)
    row = {"animal_id": missed, "kind": "FEC", "no_sample_reason": "Not caught"}
    await w.samples(step_18.id, [row])
    assert await w.asked_of(missed, COUNT_CATCH_UP) == [(COUNT_CATCH_UP, 19)]
    await w.sweep(19)
    await w.counted({missed: 0}, COUNT_CATCH_UP)
    assert await w.asked(COUNT_CATCH_UP, COUNTS) == [(COUNTS, 18)]
    assert [ask["animal_id"] for ask in (await w.page(step_18.id))["open_asks"]] == others
    await w.counted(dict.fromkeys(others, 0))
    await w.sweep(20)
    assert await w.asked(COUNT_CATCH_UP, COUNTS) == []


async def test_a_goat_whose_drench_was_voided_is_counted_after_her_next_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16 (1), IR27: she missed the count of day 18, so she is on an ask of day
    19; then her drench of day 4 turns out never to have been given. Nothing can
    be counted, so the ask goes with it; the count comes back 14 days after the
    drench she is owed."""
    w, shelf = await _shed(client, monkeypatch)
    w.at(4)
    given = await w.drench(shelf.four)
    first, *others = w.goats
    w.at(18)
    await w.counted(dict.fromkeys(others, 0))
    await w.finish(COUNTS)
    await w.sweep(19)
    assert await w.asked_of(first, COUNT_CATCH_UP) == [(COUNT_CATCH_UP, 19)]
    (hers,) = [row["id"] for row in given["events"] if row["animal_id"] == first]
    await w.void_event(int(hers))
    assert await w.asked(COUNT_CATCH_UP) == []
    await w.sweep(20)
    drenched = await w.drench_these(await w.one(CATCH_UP, goat=first), [first], shelf.four)
    assert drenched.status_code == 201, drenched.text
    assert await w.asked_of(first, COUNT_CATCH_UP) == [(COUNT_CATCH_UP, 34)]


async def test_a_drench_of_the_last_goat_leaves_the_one_not_caught_her_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16 (1), IR27: two goats share a count ask; one is not caught, the other
    is drenched again, so her count moves and the ask closes. The first keeps
    hers, in the same write."""
    w, shelf = await _shed(client, monkeypatch)
    await _day_4(w, shelf)
    w.at(18)
    first, second, third = w.goats
    await w.counted({third: 0})
    await w.finish(COUNTS)
    await w.sweep(19)
    assert listed_on(await w.one(COUNT_CATCH_UP)) == [first, second]
    await w.no_sample(COUNT_CATCH_UP, first, "FEC")
    given = await w.own_record(second, shelf.of("fenbendazole"))
    assert given.status_code == 201, given.text
    assert await w.asked_of(first, COUNT_CATCH_UP) == [(COUNT_CATCH_UP, 20)]
    assert await w.asked_of(second, COUNT_CATCH_UP) == [(COUNT_CATCH_UP, 33)]


@pytest.mark.parametrize("goats", [1, 3])
async def test_every_voided_pot_is_asked_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, goats: int
) -> None:
    """P5-31 (W4, V5): the pots of another batch, entered here by mistake."""
    w, shelf = await _shed(client, monkeypatch, goats)
    await _day_4(w, shelf)
    w.at(18)
    taken = await w.counted(dict.fromkeys(w.goats))
    for row in taken["samples"]:
        await w.void_sample(int(row["id"]), "The other batch's pots")
    await w.sweep(19)
    asked = sorted(goat for task in await w.tasks(COUNT_CATCH_UP) for goat in listed_on(task))
    assert asked == w.goats


# ---------------------------------------------------------------------------
# Kids' own drench (W3)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("turns_on", "owed"), [(25, True), (26, False)])
async def test_a_kid_that_reaches_two_months_by_day_25_stays_owed_until_drenched(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, turns_on: int, owed: bool
) -> None:
    """P5-30 (W3, R7): booked on the first handling day after, and still on the
    board days later; one that turns 2 months on day 26 has the weaning check
    after the release instead."""
    turning = add_months(date(2027, 3, turns_on), -2)
    w, shelf = await _shed(client, monkeypatch, born={2: turning})
    kid = w.goats[2]
    await _day_4(w, shelf)
    await w.sweep(26)
    asked = await w.asked_of(kid, CATCH_UP)
    assert [key for key, _day in asked] == ([CATCH_UP] if owed else [])
    await w.sweep(35)
    assert await w.asked_of(kid, CATCH_UP) == asked
    if owed:
        given = await w.drench_these(await w.one(CATCH_UP), [kid], shelf.four)
        assert given.status_code == 201, given.text
        assert await w.asked_of(kid, CATCH_UP) == []


@pytest.mark.parametrize("sampled_on", [18, 25])
async def test_a_kids_first_drench_never_counts_as_a_re_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, sampled_on: int
) -> None:
    """P5-36 (W9, IR32): two ordinary wormers on day 4 are not the four drugs.
    Her eggs after her own first drench make no meat-only goat, and before it
    decide no re-drench of the clean ones."""
    w, shelf = await _shed(client, monkeypatch, born={2: add_months(date(2027, 3, 22), -2)})
    kid = w.goats[2]
    await _day_4(w, shelf)
    wormed = await w.own_record(kid, shelf.of("fenbendazole", "levamisole"))
    assert wormed.status_code == 201, wormed.text
    if sampled_on == 18:
        w.at(18)
        duty = await w.one(COUNTS)
        asks = [row["animal_id"] for row in (await w.page(duty.id))["asks"]]
        await w.counted({goat: 400 if goat == kid else 0 for goat in asks})
        assert await w.tasks(REDRENCH) == []
        return
    w.at(18)
    await w.counted({w.goats[0]: 100, w.goats[1]: 0, kid: 0})
    await w.sweep(25)
    group = await w.one(REDRENCH)
    listed, _left = await w.listed(group)
    given = await w.drench_these(group, listed, shelf.four)
    assert given.status_code == 201, given.text
    assert kid in listed and await w.asked_of(kid, CATCH_UP) == []
    await w.sweep(39)
    counted = await w.one(COUNT_CATCH_UP, goat=kid)
    await w.samples(counted.id, [{"animal_id": kid, "kind": "FEC", "results": [count(100)]}])
    assert await w.bars(kid) == []


# ---------------------------------------------------------------------------
# The re-drench keeps its distance (W5, RR2, IR43)
# ---------------------------------------------------------------------------
async def test_the_re_drench_lists_only_goats_clear_of_their_last_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-32 (W5, IR43): on the day-25 re-drench, a goat drenched on day 4 is
    listed; one first drenched 13 days before waits for her own count; those
    drenched 14 and 20 days before get their own four drugs 21 days after their
    closantel, and their count 14 days later. Nothing given is marked."""
    w, shelf = await _shed(client, monkeypatch, 5)
    wormy, clear, days_13, days_14, days_20 = w.goats
    late = {days_20: 5, days_14: 11, days_13: 12}
    await _day_4(w, shelf, later=list(late))
    for goat, day in sorted(late.items(), key=lambda item: item[1]):
        w.at(day)
        given = await w.own_record(goat, shelf.four)
        assert given.status_code == 201, given.text
    w.at(18)
    await w.counted({wormy: 400, clear: 0})
    await w.sweep(25)
    group = await w.one(REDRENCH)
    assert w.n(group.due_date) == 25
    listed, left = await w.listed(group)
    assert (listed, left[days_13]) == ([wormy, clear], "FIRST_DRENCH_RECENT")
    given = await w.drench_these(group, listed, shelf.four)
    assert given.status_code == 201, given.text
    await w.sweep(25)
    own = {goat: w.n(task.due_date) for task in await w.tasks(CATCH_UP) for goat in listed_on(task)}
    assert own == {days_20: 26, days_14: 32}
    assert await w.asked_of(days_13, COUNT_CATCH_UP) == [(COUNT_CATCH_UP, 26)]
    w.at(26)
    duty = await w.one(CATCH_UP, goat=days_20)
    assert await w.cautions(duty, [days_20], shelf.four) == []
    given = await w.drench_these(duty, [days_20], shelf.four)
    assert given.status_code == 201, given.text
    assert await w.asked_of(days_20, AFTER_COUNTS) == [(AFTER_COUNTS, 40)]


async def test_a_first_drench_after_the_failing_sample_is_no_re_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR32, P5-32: one goat had her first four drugs on day 22, after the pot of
    day 18 that the laboratory read only on day 45. The group's re-drench of day
    45 lists her with the others, and once it is given no sweep asks more."""
    w, shelf = await _shed(client, monkeypatch)
    wormy, clear, late = w.goats
    await _day_4(w, shelf, later=[late])
    w.at(18)
    pots = await w.counted({wormy: None, clear: 0})
    w.at(22)
    given = await w.own_record(late, shelf.four)
    assert given.status_code == 201, given.text
    w.at(45)
    await w.results(sample_of(pots, wormy, "FEC")["id"], [count(400)])
    group = await w.one(REDRENCH)
    assert await w.listed(group) == (w.goats, {})
    given = await w.drench_these(group, w.goats, shelf.four)
    assert given.status_code == 201, given.text
    for _again in range(2):
        await w.sweep()
        assert await w.tasks(CATCH_UP, REDRENCH) == []


# ---------------------------------------------------------------------------
# A cause taken back, a dose taken back (W6, R3, EC1, EC18)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["redrench", "fluke"])
async def test_a_corrected_cause_takes_back_the_not_drinking_catch_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """P5-33 (W6): the eggs were a misreading: nobody is drenched for them any
    more."""
    w, shelf = await _shed(client, monkeypatch, pool=None)
    pool = await w.pool(FLUKE_POOL if kind == "fluke" else POOL_OK)
    await _day_4(w, shelf)
    w.at(18)
    if kind == "fluke":
        duty, products = await w.one(FLUKE), shelf.of("triclabendazole")
        wrong, right = sample_of(pool, None, "FEC_POOLED"), POOL_OK
    else:
        taken = await w.counted({w.goats[0]: 100, w.goats[1]: 0, w.goats[2]: 0})
        w.at(25)
        duty, products = await w.one(REDRENCH), shelf.four
        wrong, right = sample_of(taken, w.goats[0], "FEC"), count(0)
    given = await w.drench_these(duty, w.goats[:2], products, drench_later_ids=w.goats[2:])
    assert given.status_code == 201, given.text
    assert await w.asked_of(w.goats[2], CATCH_UP) != []
    await w.enter_again(wrong, right)
    await w.sweep()
    assert await w.asked_of(w.goats[2], CATCH_UP) == []


@pytest.mark.parametrize("kind", ["redrench", "fluke"])
async def test_a_goat_not_drinking_twice_running_is_asked_once_a_day_and_seen_by_the_vet(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """P5-04 (R7, T4, R10): not drinking on the drench's own day she is on one
    catch-up, the next day; not drinking then either, on one again the day
    after, and the vet sees her."""
    w, shelf = await _shed(client, monkeypatch, pool=FLUKE_POOL if kind == "fluke" else POOL_OK)
    if kind == "fluke":
        await _day_4(w, shelf)
        w.at(18)
        await w.counted(dict.fromkeys(w.goats, 0))
        day, key, products = 18, FLUKE, shelf.of("triclabendazole")
    else:
        await _failing(w, shelf)
        day, key, products = 25, REDRENCH, shelf.four
    goat, others = w.goats[0], w.goats[1:]
    given = await w.drench_these(await w.one(key), others, products, drench_later_ids=[goat])
    assert given.status_code == 201, given.text
    await w.sweep()
    assert await w.asked(*DRENCHES) == [(CATCH_UP, day + 1)]
    assert await w.tasks("quarantine_not_drinking_vet") == []
    w.at(day + 1)
    nobody = await w.drench_these(await w.one(CATCH_UP), [], products, drench_later_ids=[goat])
    assert nobody.status_code == 201, nobody.text
    await w.sweep()
    assert await w.asked(*DRENCHES) == [(CATCH_UP, day + 2)]
    (seen,) = await w.tasks("quarantine_not_drinking_vet")
    assert seen.animal_id == goat
    w.at(day + 2)
    drunk = await w.drench_these(await w.one(CATCH_UP), [goat], products)
    assert drunk.status_code == 201, drunk.text
    await w.sweep(day + 4)
    assert await w.asked(*DRENCHES) == []


async def test_two_goats_not_drinking_share_one_catch_up_whenever_their_eggs_were_found(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R10, T4: one goat's eggs were found on day 18, the other's in her pot of
    day 20; neither drank on the re-drench day. One duty names both the next day,
    from the crew's own record on."""
    w, shelf = await _shed(client, monkeypatch)
    await _day_4(w, shelf)
    first, second, third = w.goats
    w.at(18)
    await w.counted({first: 400, third: 0})
    w.at(20)
    await w.counted({second: 400})
    await w.sweep(25)
    duty = await w.one(REDRENCH)
    given = await w.drench_these(duty, [third], shelf.four, drench_later_ids=[first, second])
    assert given.status_code == 201, given.text
    (catch_up,) = await w.tasks(CATCH_UP)
    assert (w.n(catch_up.due_date), listed_on(catch_up)) == (26, [first, second])


async def test_an_overdue_catch_up_stays_the_same_sweep_after_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR27: two goats did not drink on the re-drench day. One was given the
    drugs on her own page on day 26 and the record was voided on day 27, so she
    is owed them again from day 28. While the other still waits, no sweep makes,
    moves or closes a duty."""
    w, shelf = await _shed(client, monkeypatch)
    await _failing(w, shelf)
    first, second, third = w.goats
    given = await w.drench_these(
        await w.one(REDRENCH), [third], shelf.four, drench_later_ids=[first, second]
    )
    assert given.status_code == 201, given.text
    w.at(26)
    own = await w.own_record(first, shelf.four)
    assert own.status_code == 201, own.text
    w.at(27)
    await w.void_event(int(own.json()[0]["id"]))

    async def on_file() -> list[tuple[int, str, int | None, list[int]]]:
        return [
            (task.id, str(task.status), w.n(task.due_date), listed_on(task))
            for task in await w.tasks(CATCH_UP, status=None)
        ]

    await w.sweep(28)
    asked = await on_file()
    assert {tuple(goats): day for _id, _said, day, goats in asked} == {(second,): 26, (first,): 28}
    for _again in range(4):
        await w.sweep()
        assert await on_file() == asked


@pytest.mark.parametrize("kind", ["redrench", "fluke"])
@pytest.mark.parametrize("through", ["batch", "own page"])
async def test_a_drench_date_put_right_asks_nothing_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, kind: str, through: str
) -> None:
    """P5-89 (EC1, VR2): given on one day, typed for the next, voided and
    entered for its true day: no goat is drenched twice, and no duty changes
    over three sweeps."""
    w, shelf = await _shed(client, monkeypatch, pool=FLUKE_POOL if kind == "fluke" else POOL_OK)
    if kind == "fluke":
        await _day_4(w, shelf)
        typed, key, products = 19, FLUKE, shelf.of("triclabendazole")
        w.at(18)
        await w.counted(dict.fromkeys(w.goats, 0))
    else:
        await _failing(w, shelf)
        typed, key, products = 26, REDRENCH, shelf.four
    w.at(typed)
    duty = await w.one(key)
    given = await w.drench_these(duty, w.goats, products)
    assert given.status_code == 201, given.text
    await w.void_event(int(given.json()[0]["id"]), "Given the day before", scope="entry")
    again = await w.one(CATCH_UP)
    assert (listed_on(again), w.n(again.due_date)) == (w.goats, typed + 1)
    true_day = w.d(typed - 1)
    if through == "batch":
        entered = await client.post(
            "/api/health/events",
            json={
                "scope": "batch",
                "purchase_batch_id": w.batch,
                "expected_animal_ids": w.goats,
                "type": "DEWORMING",
                "date": true_day.isoformat(),
                "product_ids": products,
            },
            headers=w.headers,
        )
        assert entered.status_code == 201, entered.text
    else:
        for goat in w.goats:
            own = await w.own_record(goat, products, true_day)
            assert own.status_code == 201, own.text
    await w.sweep(typed + 1)
    before = [(task.id, task.due_date) for task in await w.tasks()]
    assert await w.asked(FLUKE, REDRENCH, CATCH_UP) == []
    for _run in range(3):
        await w.sweep()
    assert [(task.id, task.due_date) for task in await w.tasks()] == before


async def test_a_voided_group_re_drench_is_one_duty_naming_every_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-89 (VRm7): twelve goats, one entry, nobody drenched after all."""
    w, shelf = await _shed(client, monkeypatch, 12)
    await _failing(w, shelf)
    given = await w.drench_these(await w.one(REDRENCH), w.goats, shelf.four)
    assert given.status_code == 201, given.text
    await w.void_event(int(given.json()[0]["id"]), "Nobody was drenched", scope="entry")
    again = await w.one(CATCH_UP)
    assert (listed_on(again), w.n(again.due_date)) == (w.goats, 26)
    for number in (26, 27, 28):
        await w.sweep(number)
        assert (await w.one(CATCH_UP)).id == again.id


async def test_the_crews_own_record_of_the_duty_stands_whatever_it_held(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-89 (R3): the shop had no levamisole on the re-drench day: the crew's
    record of the duty is the re-drench."""
    w, shelf = await _shed(client, monkeypatch)
    await _failing(w, shelf)
    given = await w.drench_these(await w.one(REDRENCH), w.goats, shelf.but("levamisole"))
    assert given.status_code == 201, given.text
    await w.sweep(27)
    assert await w.asked(REDRENCH, CATCH_UP) == []


@pytest.mark.parametrize("ask_again", [True, False])
async def test_the_void_dialog_the_answer_and_the_board_name_the_same_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, ask_again: bool
) -> None:
    """P5-96 (EC18): one goat's re-drench is voided. With 'ask again' the
    preview, the answer and the board name her catch-up of the next day; without
    it nothing asks her, after the sweep either."""
    w, shelf = await _shed(client, monkeypatch, 2)
    await _failing(w, shelf)
    given = await w.drench_these(await w.one(REDRENCH), w.goats, shelf.four)
    assert given.status_code == 201, given.text
    event = next(row for row in given.json() if row["animal_id"] == w.goats[1])
    shown = await client.post(
        f"/api/health/events/{event['id']}/void-preview",
        json={"scope": "event"},
        headers=w.headers,
    )
    assert shown.status_code == 200, shown.text
    preview = shown.json()
    assert await w.asked(CATCH_UP) == [], "a preview writes nothing"

    def said(duties: Sequence[JsonObject]) -> list[tuple[str, str, list[int]]]:
        return [(row["title_key"], row["due_date"], row["animal_ids"]) for row in duties]

    tomorrow = [(CATCH_UP, w.d(26).isoformat(), [w.goats[1]])]
    assert said(preview["quarantine_duties"]) == tomorrow
    assert preview["quarantine_duties_without_ask_again"] == []
    assert [row["component"] for row in preview["unasked"]] == []
    assert [row["component"] for row in preview["unasked_without_ask_again"]] == ["Deworming"]
    answer = await w.void_event(int(event["id"]), "Not given after all", ask_again=ask_again)
    assert said(answer["quarantine_duties"]) == (tomorrow if ask_again else [])
    await w.sweep(26)
    assert await w.asked(CATCH_UP) == ([(CATCH_UP, 26)] if ask_again else [])


# ---------------------------------------------------------------------------
# A drug the app told the crew to leave out (W2, RC5, EC2, IR31)
# ---------------------------------------------------------------------------
MARKS: dict[str, tuple[str, str]] = {
    # the mark: (the drug it leaves out, who has it)
    "LEVAMISOLE_LATE_PREGNANCY": ("levamisole", "a doe the vet saw late in pregnancy"),
    "IMIDOCARB_SAME_DAY": ("levamisole", "a goat given imidocarb that day"),
    "LEVAMISOLE_WITH_ORGANOPHOSPHATE": ("levamisole", "a goat dipped in diazinon"),
    "SALICYLANILIDE_REPEAT": ("closantel", "a goat given closantel on arrival"),
    "CLOSANTEL_YEARLY_LIMIT": ("closantel", "a goat at her yearly limit"),
    "BAKRID_WITHDRAWAL": ("closantel", "a male that reaches Bakrid"),
}


async def _marked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, mark: str
) -> tuple[World, Shelf, int]:
    """Day 4 of a shed whose first goat has this mark."""
    if mark == "BAKRID_WITHDRAWAL":
        _bakrid(monkeypatch, date(2027, 4, 20))
        born = {0: add_months(BOUGHT, -16), 1: add_months(BOUGHT, -6), 2: add_months(BOUGHT, -6)}
        w, shelf = await _shed(client, monkeypatch, born=born)
    else:
        w, shelf = await _shed(client, monkeypatch, sex="F", age=30)
    goat = w.goats[0]
    if mark == "LEVAMISOLE_LATE_PREGNANCY":
        await w.arrival(
            [goat_row(own, age_months="30", visibly_late_pregnant=own == goat) for own in w.goats]
        )
    elif mark in ("SALICYLANILIDE_REPEAT", "CLOSANTEL_YEARLY_LIMIT"):
        earlier = [w.d(1)]
        if mark == "CLOSANTEL_YEARLY_LIMIT":
            earlier = [date(2026, 5, 1), date(2026, 8, 1), date(2026, 11, 1)]
        for day in earlier:
            await w.treat(goat, ["closantel"], day, product="Closantel", event_type="DEWORMING")
    w.at(4)
    if mark == "IMIDOCARB_SAME_DAY":
        await w.treat(goat, ["imidocarb"], product="Imidocarb 12%", route="SC")
    elif mark == "LEVAMISOLE_WITH_ORGANOPHOSPHATE":
        await w.treat(goat, ["diazinon"], product="Diazinon dip", route="TOPICAL")
    return w, shelf, goat


@pytest.mark.parametrize("mark", sorted(MARKS))
async def test_a_drug_left_out_for_the_apps_own_mark_counts_as_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, mark: str
) -> None:
    """P5-78 (W2, VR3, RR3; IR31): the medicine check marks one drug for her;
    the other three on her own page are her protocol drench, the same day and
    after every later sweep."""
    w, shelf, goat = await _marked(client, monkeypatch, mark)
    drug, _who = MARKS[mark]
    duty = await w.one(DEWORM)
    assert (mark, goat) in await w.cautions(duty, w.goats, shelf.four)
    given = await w.own_record(goat, shelf.but(drug))
    assert given.status_code == 201, given.text
    listed, left = await w.listed(duty)
    assert goat not in listed and goat in left
    rest = await w.drench_these(duty, listed, shelf.four)
    assert rest.status_code == 201, rest.text
    await w.sweep(6)
    assert await w.asked_of(goat, *DRENCHES) == []


@pytest.mark.parametrize("day_of_pregnancy", [99, 100])
async def test_levamisole_left_out_a_day_too_early_is_still_owed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, day_of_pregnancy: int
) -> None:
    """P5-29 (IR31): at 100 days the app withholds it; at 99 it does not, so
    three drugs are not her four."""
    w, shelf = await _shed(client, monkeypatch, 2, sex="F", age=30)
    doe = w.goats[0]
    await w.seller_says(doe, day_of_pregnancy - 3)
    await _day_4(w, shelf, later=[doe])
    given = await w.own_record(doe, shelf.but("levamisole"))
    assert given.status_code == 201, given.text
    await w.sweep(5)
    assert bool(await w.asked_of(doe, CATCH_UP)) is (day_of_pregnancy == 99)


@pytest.mark.parametrize("later", ["scan of 60 days", "scanned empty", "the other doe was late"])
async def test_a_later_fact_never_takes_back_a_correct_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, later: str
) -> None:
    """P5-78 (RC5, EC2; IR31): the look withheld her levamisole on day 4;
    whatever is learnt on day 30, her three drugs stay her drench."""
    w, shelf = await _shed(client, monkeypatch, 2, sex="F", age=30)
    doe, other = w.goats
    rows = [
        goat_row(doe, age_months="30", visibly_late_pregnant=True),
        goat_row(other, age_months="30"),
    ]
    check = await w.arrival(rows)
    await _day_4(w, shelf, later=[doe])
    given = await w.own_record(doe, shelf.but("levamisole"))
    assert given.status_code == 201, given.text
    await w.sweep(5)
    assert await w.asked_of(doe, *DRENCHES) == []
    w.at(18)
    await w.counted({doe: 0, other: 0})
    if later == "the other doe was late":
        w.at(20)
        await w.void_check(check)
        await w.arrival(
            [
                goat_row(doe, age_months="30"),
                goat_row(other, age_months="30", visibly_late_pregnant=True),
            ],
            on=BOUGHT,
        )
    else:
        w.at(30)
        await w.visit(scans={doe: pregnant(60)} if later == "scan of 60 days" else None)
    await w.sweep(31)
    assert await w.asked_of(doe, *DRENCHES) == []


async def test_a_closantel_voided_later_leaves_the_drench_it_withheld(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-78 (IR31): her closantel of day 1 was another goat's; the drench less
    closantel it caused on day 4 stays her drench."""
    w, shelf = await _shed(client, monkeypatch, 2, sex="F", age=30)
    doe, other = w.goats
    first = await w.treat(doe, ["closantel"], product="Closantel", event_type="DEWORMING")
    w.at(4)
    given = await w.own_record(doe, shelf.but("closantel"))
    assert given.status_code == 201, given.text
    rest = await w.drench_these(await w.one(DEWORM), [other], shelf.four)
    assert rest.status_code == 201, rest.text
    w.at(6)
    await w.void_event(first, "Another goat's")
    await w.sweep(7)
    assert await w.asked_of(doe, *DRENCHES) == []


# ---------------------------------------------------------------------------
# The fluke drench 'to be safe' and Bakrid (W7)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("eggs", "bakrid", "left_out"),
    [
        (False, date(2027, 5, 17), True),  # held to 10 June: he misses Bakrid
        (False, date(2027, 6, 11), False),  # the hold ends the day before
        (True, date(2027, 5, 17), False),  # eggs were found: he is treated, and warned
    ],
)
async def test_a_bakrid_male_and_the_fluke_drench(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    eggs: bool,
    bakrid: date,
    left_out: bool,
) -> None:
    """P5-34 (W7, CAL-BAKRID): no eggs were found because no pool was taken: the
    drench given only to be safe leaves the Qurbani-age male out when its
    84-day hold reaches Bakrid."""
    _bakrid(monkeypatch, bakrid)
    born = {0: add_months(BOUGHT, -16), 1: add_months(BOUGHT, -6), 2: add_months(BOUGHT, -6)}
    w, shelf = await _shed(client, monkeypatch, born=born, pool=None)
    male = w.goats[0]
    if eggs:
        await w.pool(FLUKE_POOL)
    else:
        duty = await w.one("quarantine_dung_sample")
        missed = {"animal_id": None, "kind": "FEC_POOLED", "no_sample_reason": "No dung"}
        await w.samples(duty.id, [missed])
    await _day_4(w, shelf)
    w.at(18)
    fluke = await w.one(FLUKE)
    listed, left = await w.listed(fluke)
    assert (male in listed, left.get(male)) == (not left_out, "BAKRID_HOLD" if left_out else None)
    marks = await w.cautions(fluke, [male], shelf.of("triclabendazole"))
    assert marks == ([] if bakrid.month == 6 else [("BAKRID_WITHDRAWAL", male)])
    seen = [{"kind": kind, "animal_id": goat} for kind, goat in marks]
    extra: JsonObject = {"medicine_cautions_acknowledged": seen} if male in listed and seen else {}
    given = await w.drench_these(fluke, listed, shelf.of("triclabendazole"), **extra)
    assert given.status_code == 201, given.text
    await w.sweep(19)
    assert await w.asked_of(male, FLUKE, CATCH_UP) == []


async def test_the_male_left_out_is_owed_it_once_eggs_are_found(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-34 (ECm5): the pool is typed late, after the drench, and it had
    eggs."""
    _bakrid(monkeypatch, date(2027, 5, 17))
    born = {0: add_months(BOUGHT, -16), 1: add_months(BOUGHT, -6), 2: add_months(BOUGHT, -6)}
    w, shelf = await _shed(client, monkeypatch, born=born, pool=None)
    male = w.goats[0]
    await _day_4(w, shelf)
    await w.sweep(18)
    fluke = await w.one(FLUKE)
    listed, _left = await w.listed(fluke)
    given = await w.drench_these(fluke, listed, shelf.of("triclabendazole"))
    assert given.status_code == 201, given.text
    duty = await w.one("quarantine_dung_sample")
    row: JsonObject = {
        "animal_id": None,
        "kind": "FEC_POOLED",
        "pool_animal_ids": w.goats,
        "results": [FLUKE_POOL],
    }
    await w.samples(duty.id, [row], on=BOUGHT)
    await w.sweep(19)
    owed = await w.one(CATCH_UP)
    assert listed_on(owed) == [male]


# ---------------------------------------------------------------------------
# The pool of the drench morning (W8, RCm5)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("drench_first", [True, False])
async def test_a_pool_taken_on_the_drench_day_says_whether_it_was_before(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, before: bool, drench_first: bool
) -> None:
    """P5-35 (W8; SCOPS samples on day 0 before dosing): it is asked, never
    guessed, and reads the same whichever was typed first: a baseline only when
    it was taken before."""
    w, shelf = await _shed(client, monkeypatch, pool=None)
    w.at(4)
    if drench_first:
        await w.drench(shelf.four)
    duty = await w.one("quarantine_dung_sample")
    row: JsonObject = {
        "animal_id": None,
        "kind": "FEC_POOLED",
        "pool_animal_ids": w.goats,
        "results": [POOL_OK],
    }
    unsaid = await client.post(
        "/api/health/test-results/samples",
        json={"task_id": duty.id, "sampled_on": w.day.isoformat(), "rows": [row]},
        headers=w.headers,
    )
    assert unsaid.status_code == 422, unsaid.text
    assert unsaid.json()["reason"] == "POOL_BEFORE_DRENCH_REQUIRED"
    await w.samples(duty.id, [{**row, "taken_before_drench": before}])
    if not drench_first:
        await w.drench(shelf.four)
    await w.sweep(18)
    to_be_safe = [task.title_args["baseline_missed"] for task in await w.tasks(FLUKE)]
    assert to_be_safe == ([] if before else [True])


# ---------------------------------------------------------------------------
# Nobody left to drench (F5)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("pool", [FLUKE_POOL, None])
async def test_no_drench_is_booked_for_a_batch_with_no_bought_goat_left(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, pool: JsonObject | None
) -> None:
    """P5-22 (F5): the batch's one doe kids on day 9 and dies on day 12, with
    fluke eggs or no pool on record: her kid leaves on day 45 with no duty that
    nobody can do."""
    w, shelf = await _shed(client, monkeypatch, 1, sex="F", age=30, pool=pool)
    doe = w.goats[0]
    await w.seller_says(doe, 140)
    w.at(4)
    given = await w.drench_these(await w.one(DEWORM), [doe], shelf.but("levamisole"))
    assert given.status_code == 201, given.text
    w.at(9)
    (kid,) = await w.kids(doe, "F")
    w.at(12)
    await w.dies(doe)
    await w.sweep(18)
    assert await w.asked(FLUKE, REDRENCH, CATCH_UP) == []
    w.at(45)
    released = await w.release()
    assert released.status_code == 200, released.text
    assert (await w.goat(kid)).current_bucket != "QUARANTINE"


async def test_the_late_drench_is_never_on_the_fluke_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5-03 (R4): a kid that turns 2 months on day 18 gets her four drugs on
    another day than the batch's fluke drench, and the fluke drench never
    stands for them."""
    w, shelf = await _shed(
        client, monkeypatch, born={2: add_months(date(2027, 3, 18), -2)}, pool=FLUKE_POOL
    )
    kid = w.goats[2]
    await _day_4(w, shelf)
    await w.sweep(17)
    fluke, own = await w.one(FLUKE), await w.one(CATCH_UP, goat=kid)
    assert w.n(fluke.due_date) == 18 and own.due_date != fluke.due_date
    w.at(18)
    listed, _left = await w.listed(fluke)
    given = await w.drench_these(fluke, listed, shelf.of("triclabendazole"))
    assert given.status_code == 201, given.text
    await w.sweep(19)
    assert (await task_by_id(own.id)).status == "PENDING"


async def test_a_registered_flukicide_alone_is_never_the_quarantine_drench(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR31: triclabendazole on her own page before day 4 leaves her on the
    four-drug list."""
    w, _shelf = await _shed(client, monkeypatch, 2)
    other = await register_product(
        client, w.headers, "Fasinex 10%", ingredients=[("triclabendazole", 100)]
    )
    w.at(3)
    given = await w.own_record(w.goats[0], [int(other["id"])])
    assert given.status_code == 201, given.text
    w.at(4)
    listed, _left = await w.listed(await w.one(DEWORM))
    assert listed == w.goats


def test_every_mark_that_leaves_a_drug_out_is_read_from_the_medicine_check() -> None:
    """P5-69 (IR31): there is no second list: the marks tried above are exactly
    those the withheld rule reads."""
    from app.services.drench_exclusions import LEAVE_IT_OUT

    assert set(MARKS) == set(LEAVE_IT_OUT)
    assert lab("RBPT", "NEGATIVE")["test"] == "RBPT"
