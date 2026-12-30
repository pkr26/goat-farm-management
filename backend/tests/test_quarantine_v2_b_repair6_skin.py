"""Repair 6 of quarantine-v2 round B: goats left out of the shed's skin treatment.

A leave-out answers one treatment, never the course (R58 (3): two treatments for
every goat). The repeat asks about her again, and says so with the first reason:
on the duty's title, its form, the batch page and the refusal of a Done. Her
late first dose starts a round of her own, so it never moves the others' second
treatment. The last decision about a goat is the one that stands.
"""

from __future__ import annotations

from collections.abc import Sequence

import httpx
import pytest

from app.models import Task
from app.services import quarantine_wants

from .quarantine_v2_b_helpers import goat_row, lab
from .quarantine_v2_b_world import SKIN_KEYS, World
from .quarantine_v2_helpers import listed_on
from .test_breeding_extended import worker_headers
from .type_helpers import JsonObject

FIRST, REPEAT, LATE = SKIN_KEYS
TOO_YOUNG = "Too young for the drug's label"


async def _lice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, count: int = 3
) -> tuple[World, list[int]]:
    """A load of does on day 1, the last one with lice."""
    w = await World.start(client, monkeypatch)
    _batch, goats = await w.buy(count, "F", 18)
    await w.arrival([goat_row(goats[-1], findings=["LICE"]), *(goat_row(g) for g in goats[:-1])])
    return w, goats


async def _form(w: World, duty: Task) -> JsonObject:
    """The pen form opened from the shed's duty."""
    shown = await w.client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "QUARANTINE", "treats_task_id": duty.id},
        headers=w.headers,
    )
    assert shown.status_code == 200, shown.text
    form: JsonObject = shown.json()
    return form


async def _dipped(w: World, *goats: int) -> None:
    """The shed's dip recorded today on the pen form for these goats."""
    given = await w.client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "type": "TREATMENT",
            "date": w.day.isoformat(),
            "product_name": "Deltamethrin 1.25% dip",
            "route": "TOPICAL",
            "expected_animal_ids": list(goats),
            "tick_check": {"answer": "NOT_COUNTED"},
        },
        headers=w.headers,
    )
    assert given.status_code == 201, given.text


async def _out(
    w: World, duty: Task, goats: Sequence[int], reason: str = TOO_YOUNG, **extra: object
) -> None:
    left = await w.leave_out(duty.id, goats, reason, **extra)
    assert left.status_code == 200, left.text


async def _due(w: World) -> dict[int, list[int | None]]:
    """{goat: the farm days her skin duties are due}."""
    days: dict[int, list[int | None]] = {}
    for task in await w.tasks(*SKIN_KEYS):
        for goat in listed_on(task):
            days.setdefault(goat, []).append(w.n(task.due_date))
    return days


async def _tag(w: World, goat: int) -> str:
    return (await w.goat(goat)).tag_number


# ---------------------------------------------------------------------------
# The repeat asks about her again, and says why she was left out
# ---------------------------------------------------------------------------
async def test_a_kid_left_out_of_the_first_dip_is_asked_about_at_the_repeat_with_the_reason(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-01 (blocking issue 1): the reviewer's farm. The first duty names the
    kid it leaves out; the repeat names her as one to ask the manager about, its
    form and the batch page carry the first reason and its day, the refused Done
    says what to do, and leaving her out there too ends it."""
    w, (doe, mate, kid) = await _lice(client, monkeypatch)
    tag = await _tag(w, kid)
    first = await w.one(FIRST)
    assert "every goat" in first.title and "leave out" not in first.title
    await _out(w, first, [kid])
    first = await w.one(FIRST)
    assert first.title.endswith(f" — leave out: {tag}"), first.title
    await _dipped(w, doe, mate)
    await w.finish(FIRST)

    await w.sweep(15)
    repeat = await w.one(REPEAT)
    assert (listed_on(repeat), w.n(repeat.due_date)) == ([doe, mate, kid], 15)
    before = {"animal_id": kid, "tag": tag, "reason": TOO_YOUNG, "on": w.d(1).isoformat()}
    assert (repeat.title_args or {})["left_out_before"] == [before]
    assert repeat.title.endswith(f" — ask first about: {tag}"), repeat.title
    form = await _form(w, repeat)
    assert form["treats_left_out"] == []
    assert form["treats_left_out_before"] == [
        {
            "animal_id": kid,
            "animal_tag": tag,
            "reason": TOO_YOUNG,
            "again_on": None,
            "on": w.d(1).isoformat(),
        }
    ]
    shown = next(step for step in (await w.batch_page())["steps"] if step["id"] == repeat.id)
    assert shown["title_args"]["left_out_before"] == [before]

    await _dipped(w, doe, mate)
    refused = await w.done(repeat.id)
    assert refused.status_code == 409, refused.text
    params = refused.json()["params"]
    assert (params["tags"], params["needs"]) == ([tag], ["LEFT_OUT_BEFORE"]), params

    await _out(w, repeat, [kid], "Still under a month and a half old")
    left = await w.one(REPEAT)
    assert left.title.endswith(f" — leave out: {tag}"), left.title
    assert "left_out_before" not in (left.title_args or {})
    await w.finish(REPEAT)
    for day in (16, 29, 44):
        await w.sweep(day)
        assert await w.asked(*SKIN_KEYS) == [], day
    assert await w.settle_now() == 0


async def test_a_goat_the_manager_takes_back_in_gets_both_her_treatments(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-01: dipped with the repeat, she is no longer asked about, and her own
    second comes 14 days later with nothing said of the first leave-out."""
    w, (doe, mate, kid) = await _lice(client, monkeypatch)
    first = await w.one(FIRST)
    await _out(w, first, [kid])
    await _dipped(w, doe, mate)
    await w.finish(FIRST)
    await w.sweep(15)
    await _dipped(w, doe, mate, kid)
    await w.finish(REPEAT, goat=doe)
    await w.sweep(16)
    hers = await w.one(REPEAT)
    assert (listed_on(hers), w.n(hers.due_date)) == ([kid], 29)
    assert "left_out_before" not in (hers.title_args or {})
    assert "ask first" not in hers.title


async def test_a_goat_left_out_by_mistake_and_dipped_the_same_day_is_not_asked_about(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-01: her dose on or after the leave-out's day answers it."""
    w, (doe, mate, kid) = await _lice(client, monkeypatch)
    first = await w.one(FIRST)
    await _out(w, first, [kid])
    await _dipped(w, doe, mate, kid)
    await w.finish(FIRST)
    await w.sweep(15)
    repeat = await w.one(REPEAT)
    assert listed_on(repeat) == [doe, mate, kid]
    assert "left_out_before" not in (repeat.title_args or {})
    assert "ask first" not in repeat.title


# ---------------------------------------------------------------------------
# Her late first dose never moves the others' second
# ---------------------------------------------------------------------------
async def test_five_goats_dipped_on_the_repeats_day_leave_the_other_seven_due_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-02 (blocking issue 2): the reviewer's farm. Goat 1 missed the first
    dip and is among the five dipped on day 15; the other seven stay due day 15
    and are dipped on day 16; hers comes 14 days after her own first."""
    w, goats = await _lice(client, monkeypatch, 12)
    late, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    await _out(w, first, [late], "The vet said not today")
    await _dipped(w, *others)
    await w.finish(FIRST)

    await w.sweep(15)
    await _dipped(w, late, *others[:4])
    await w.sweep(16)
    due = await _due(w)
    assert {goat: due[goat] for goat in others} == {goat: [15] for goat in others}
    # The day-15 duty shows her as treated; her second is a duty of her own.
    assert due[late] == [15, 29]
    assert listed_on(await w.one(REPEAT, goat=others[-1])) == goats
    repeat = await w.one(REPEAT, goat=others[-1])
    form = await _form(w, repeat)
    assert set(others[4:]) <= set(form["target_animal_ids"])
    await _dipped(w, *others[4:])
    await w.finish(REPEAT, goat=others[-1])
    await w.sweep(17)
    assert await _due(w) == {late: [29]}


@pytest.mark.parametrize("put_off_to", [9, 12, 14])
async def test_a_goat_put_off_for_more_than_a_week_moves_nobody(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, put_off_to: int
) -> None:
    """RB6-02: the reviewer's second farm (put off to day 14 and dipped then: the
    other eleven went from day 15 to day 28)."""
    w, goats = await _lice(client, monkeypatch, 4)
    weak, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    await _out(w, first, [weak], "Too weak", again_on=w.d(put_off_to).isoformat())
    await _dipped(w, *others)
    await w.finish(FIRST, goat=others[0])
    await w.sweep(put_off_to)
    await _dipped(w, weak)
    await w.sweep(put_off_to + 1)
    expected = {goat: [15] for goat in others} | {weak: [put_off_to + 14]}
    assert await _due(w) == expected


@pytest.mark.parametrize(
    ("last_first_dose", "expected"),
    [
        # Within a week: one dip for all, 14 days after the last of them, so
        # nobody waits more than 21 days for her second.
        (2, {"others": 16, "late": 16}),
        (6, {"others": 20, "late": 20}),
        (8, {"others": 22, "late": 22}),
        # Later: a round of her own.
        (9, {"others": 15, "late": 23}),
    ],
)
async def test_goats_first_dipped_within_a_week_share_one_repeat(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    last_first_dose: int,
    expected: dict[str, int],
) -> None:
    """RB6-03 (the owner's choice for sign-off): the week a shed takes to finish
    its first treatment. Each goat's second falls 14 to 21 days after her first."""
    assert quarantine_wants.ROUND_SPREAD.days == 7
    w, goats = await _lice(client, monkeypatch, 4)
    late, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    await _out(w, first, [late], "Too weak", again_on=w.d(last_first_dose).isoformat())
    await _dipped(w, *others)
    await w.finish(FIRST, goat=others[0])
    await w.sweep(last_first_dose)
    await _dipped(w, late)
    await w.sweep(last_first_dose + 1)
    due = await _due(w)
    assert due == {**{goat: [expected["others"]] for goat in others}, late: [expected["late"]]}
    # One round is one duty; two rounds are two.
    rounds = {tuple(listed_on(task)) for task in await w.tasks(*SKIN_KEYS)}
    assert len(rounds) == (1 if expected["others"] == expected["late"] else 2)
    assert await w.settle_now() == 0


async def test_a_first_dose_typed_late_never_moves_a_repeat_already_begun(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-02: goat 1's dip of day 7 is typed on day 16, after half the shed had
    its second on day 15: the rest stay due day 15."""
    w, goats = await _lice(client, monkeypatch, 5)
    late, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    await _out(w, first, [late], "Not caught", again_on=w.d(7).isoformat())
    await _dipped(w, *others)
    await w.finish(FIRST, goat=others[0])
    await w.sweep(15)
    await _dipped(w, *others[:2])
    w.at(16)
    await w.pour_on(late, on=w.d(7))
    await w.sweep(16)
    due = await _due(w)
    assert {goat: due[goat] for goat in others[2:]} == {goat: [15] for goat in others[2:]}
    assert due[late] == [21]


# ---------------------------------------------------------------------------
# The last word about a goat stands
# ---------------------------------------------------------------------------
async def test_a_goat_put_off_then_left_out_for_good_is_not_asked_again_before_the_repeat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-04: she came back on a duty of her own on day 4; the vet then says no.
    That duty closes and no new one replaces it, today or tomorrow; the shed's
    repeat asks about her with the vet's reason, not the first one."""
    w, goats = await _lice(client, monkeypatch, 4)
    weak, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    await _out(w, first, [weak], "Too weak", again_on=w.d(4).isoformat())
    await _dipped(w, *others)
    await w.finish(FIRST, goat=others[0])
    await w.sweep(4)
    hers = await w.one(FIRST, goat=weak)
    await _out(w, hers, [weak], "The vet says never this drug")
    assert (await w.done(hers.id)).status_code == 200
    for day in (4, 5, 9):
        await w.sweep(day)
        assert await w.asked_of(weak, FIRST) == [], day
    await w.sweep(15)
    repeat = await w.one(REPEAT)
    assert listed_on(repeat) == goats
    (said,) = (repeat.title_args or {})["left_out_before"]
    assert (said["animal_id"], said["reason"], said["on"]) == (
        weak,
        "The vet says never this drug",
        w.d(4).isoformat(),
    )


async def test_a_goat_put_off_may_be_asked_for_earlier(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-04: put off to day 12, better on day 3: her new day is day 5."""
    w, goats = await _lice(client, monkeypatch, 4)
    weak, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    await _out(w, first, [weak], "Too weak", again_on=w.d(12).isoformat())
    await _dipped(w, *others)
    await w.finish(FIRST, goat=others[0])
    assert (await _due(w))[weak] == [12]
    w.at(3)
    hers = await w.one(FIRST, goat=weak)
    await _out(w, hers, [weak], "Better already", again_on=w.d(5).isoformat())
    assert (await _due(w))[weak] == [5]
    await w.sweep(4)
    assert (await _due(w))[weak] == [5]


async def test_a_goat_out_of_both_treatments_and_then_dipped_is_owed_her_second(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-04: left out of the first and of the repeat, nothing more is asked of
    her. Dipped on day 22 all the same, she has started a course: one dose alone
    leaves the eggs, so her second is asked on day 36."""
    w, goats = await _lice(client, monkeypatch, 4)
    kid, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    await _out(w, first, [kid])
    await _dipped(w, *others)
    await w.finish(FIRST)
    await w.sweep(15)
    repeat = await w.one(REPEAT)
    await _out(w, repeat, [kid], "Still too young")
    await _dipped(w, *others)
    await w.finish(REPEAT)
    await w.sweep(22)
    assert await _due(w) == {}
    await _dipped(w, kid)
    await w.sweep(23)
    assert await _due(w) == {kid: [36]}


async def test_a_goat_dipped_again_too_early_waits_alone_once_the_others_are_done(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-05: one goat dipped again on day 10, too early to count: hers is due
    14 days after that (day 24), on a duty of her own, and the others' stays on
    day 15, before and after they were dipped."""
    w, goats = await _lice(client, monkeypatch, 4)
    twice, others = goats[0], goats[1:]
    await _dipped(w, *goats)
    await w.finish(FIRST)
    w.at(10)
    await w.pour_on(twice)
    await w.sweep(11)
    assert await _due(w) == {**{goat: [15] for goat in others}, twice: [24]}
    await w.sweep(15)
    await _dipped(w, *others)
    await w.finish(REPEAT, goat=others[0])
    await w.sweep(16)
    assert await _due(w) == {twice: [24]}


async def test_the_manager_may_leave_out_the_last_goat_once_the_shed_was_treated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RB6-06: only the owner may say that nobody of the shed is treated. A goat
    put off to a duty of her own is not the shed: it had the treatment, so the
    manager may leave her out of it. Before the shed was treated, 403 stands."""
    w, goats = await _lice(client, monkeypatch, 3)
    weak, others = goats[0], goats[1:]
    manager = await worker_headers(client, w.headers, "MANAGER", "manager@farm.example")

    async def by_manager(duty: Task, who: Sequence[int]) -> int:
        answer = await client.post(
            f"/api/quarantine/steps/{duty.id}/leave-out",
            json={"animal_ids": list(who), "reason": "The vet's word"},
            headers=manager,
        )
        return answer.status_code

    first = await w.one(FIRST)
    assert await by_manager(first, goats) == 403
    await _out(w, first, [weak], "Too weak", again_on=w.d(4).isoformat())
    await _dipped(w, *others)
    await w.finish(FIRST, goat=others[0])
    await w.sweep(4)
    assert await by_manager(await w.one(FIRST, goat=weak), [weak]) == 200
    await w.sweep(15)
    repeat = await w.one(REPEAT)
    # At the repeat nobody has had the second yet: all of them out is the
    # owner's word again; the one goat is the manager's.
    assert await by_manager(repeat, listed_on(repeat)) == 403
    assert await by_manager(repeat, [weak]) == 200


@pytest.mark.parametrize("which", ["mange", "tick fever"])
@pytest.mark.parametrize("then", ["another day", "for good"])
async def test_the_owners_last_word_about_a_mange_or_tick_fever_treatment_stands(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, which: str, then: str
) -> None:
    """RB6-04 (R59, R61): his own treatment put off to day 12, then to day 5, or
    not at all."""
    w = await World.start(client, monkeypatch)
    _batch, (buck, mate) = await w.buy(2, "M", 14)
    sign, key, kind, treatment = {
        "mange": (
            "ITCHY_CRUSTED",
            "quarantine_skin_scraping",
            "SKIN_SCRAPING",
            "quarantine_mange_treatment",
        ),
        "tick fever": (
            "PALE",
            "quarantine_blood_smear",
            "BLOOD_SMEAR",
            "quarantine_tick_fever_treatment",
        ),
    }[which]
    await w.arrival([goat_row(buck, findings=[sign]), goat_row(mate)])
    await w.sampled(key, buck, kind, lab(kind, "POSITIVE"))
    await _out(w, await w.one(treatment), [buck], "Too weak", again_on=w.d(12).isoformat())
    await w.sweep(2)
    assert await w.asked(treatment) == [(treatment, 12)]
    w.at(3)
    if then == "another day":
        await _out(w, await w.one(treatment), [buck], "Better", again_on=w.d(5).isoformat())
        await w.sweep(4)
        assert await w.asked(treatment) == [(treatment, 5)]
        return
    await _out(w, await w.one(treatment), [buck], "The vet says no")
    for day in (4, 5, 12):
        await w.sweep(day)
        assert await w.asked(treatment) == [], day


@pytest.mark.parametrize("order", ["left out first", "dipped first"])
async def test_the_order_of_entry_changes_no_skin_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, order: str
) -> None:
    """RB6-07 (IR22, IR24): the leave-out typed before or after the others' dip
    of the same morning gives the same duties, and a sweep adds nothing."""
    w, goats = await _lice(client, monkeypatch, 4)
    kid, others = goats[0], goats[1:]
    first = await w.one(FIRST)
    if order == "left out first":
        await _out(w, first, [kid])
        await _dipped(w, *others)
    else:
        await _dipped(w, *others)
        await _out(w, await w.one(FIRST), [kid])
    await w.finish(FIRST)
    repeat = await w.one(REPEAT)
    assert (listed_on(repeat), w.n(repeat.due_date)) == (goats, 15)
    assert [row["animal_id"] for row in (repeat.title_args or {})["left_out_before"]] == [kid]
    assert await w.settle_now() == 0
