"""herd-round-deferrals-and-spacing, verification round 3: one decision
stops every open list (RI12 as revised).

A person's 'Not eligible' or 'No dose owed' is taken on whichever vaccine
list it is recorded, an owed list or not. For each of that list's vaccines
the goat has no coverage of there, every other open herd-level list that took
her in before the decision stops asking her for it
(services/health_rounds.ended_by_decision_clause, read wherever a round's
unit is settled): its pen review leaves her out of that vaccine, its writer
refuses a set read before the decision, its panel says why
(HealthRoundTargetOut.ended_elsewhere), the refresh writes no row there (a
row would owe a dose the decision ended), and a void's catch-up does not ask
her again past it. The list's other vaccines are still asked, and a list
that takes her in after the decision asks again. Repair 1's refusal (409
OWED_ROUND_LISTS_HER_DETAIL, 'record it on the owed list instead') is gone:
its redirect left the other list asking her and, on a combined [ET, TT]
owed list, ended her tetanus too (the round-3 tester's findings, whose own
tests in test_herd_round_deferrals_and_spacing_independent.py guard them).

Verification round 4: a crew's 'not found' (OTHER) exclusion recorded on a
list whose ask a decision had already ended owes nothing for the vaccines the
decision ended (services/health_rounds._exclusions_on_ended_asks, the same
rule as the ended ask's missing row); the list's other vaccines stay owed,
and a list that took her in after the decision still owes its own.

These run on the farm's real business date (the routes record nothing in the
future), the herd rounds declared that day. The goats are adult males in the
male kids' pen with no weight recorded: no pregnancy, sale or Bakrid rule
leaves them out of FMD or PPR.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, Farm, HealthRoundExclusion, Task
from app.services.cadence import WORM_CHECK_MONTHS
from app.services.health_rounds import (
    EXCLUDED_REASON,
    ROUND_DECISION_ENDED_DETAIL,
    excluded_by_open_round_clause,
    owed_doses,
    refresh_round_deferrals,
)
from app.utils import today, utcnow

from .herd_round_deferrals_helpers import (
    animal,
    declared_round,
    deferral_rows,
    exclude,
    exclusion_of,
    farm,
    listed_for,
    no_other_herd_rounds,
    pen_record,
    sweep,
)
from .type_helpers import Headers

FMD = "FMD"
PPR = "PPR"
PEN = "MALE_KIDS"
EVENTS = "/api/health/events"
PREVIEW = "/api/health/events/preview"
NOT_ELIGIBLE_REASON = "Vet: no FMD for him (a reaction last season)"


def farm_today() -> date:
    return today("Asia/Kolkata")


async def review(
    client: httpx.AsyncClient, headers: Headers, task_id: int, component: str
) -> list[int]:
    """The goats a round's male-kids pen review lists for ``component`` (a
    pen with nobody left to dose answers 400, as when all are covered or
    excluded)."""
    resp = await client.post(
        PREVIEW,
        json={"scope": "bucket", "bucket": PEN, "task_id": task_id, "round_component": component},
        headers=headers,
    )
    if resp.status_code == 400:
        assert resp.json()["detail"] == "No active animals match the given scope", resp.text
        return []
    assert resp.status_code == 200, resp.text
    return [int(item) for item in resp.json()["target_animal_ids"]]


def record(task_id: int, ids: list[int]) -> dict[str, object]:
    """An FMD pen record of these males on a declared FMD round (its title
    names the programme the record is linked to)."""
    return pen_record(task_id, ids, farm_today(), bucket=PEN)


async def progress(client: httpx.AsyncClient, headers: Headers, task_id: int) -> dict[str, object]:
    resp = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert isinstance(body, dict)
    return body


def ended_of(body: dict[str, object], animal_id: int) -> list[tuple[str, int, str, str]]:
    targets = body["targets"]
    assert isinstance(targets, list)
    (row,) = [item for item in targets if item["animal_id"] == animal_id]
    return [
        (item["component"], item["task_id"], item["exclusion_kind"], item["reason"])
        for item in row["ended_elsewhere"]
    ]


async def status_of(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def males(client: httpx.AsyncClient) -> tuple[Headers, int, int, int]:
    headers, farm_id = await farm(client)
    decided = await animal(client, headers, "D-DECIDED", sex="M")
    other = await animal(client, headers, "O-OTHER", sex="M")
    return headers, farm_id, decided, other


async def test_one_decision_ends_every_open_lists_ask_for_its_vaccines_only(
    client: httpx.AsyncClient,
) -> None:
    """Three open lists ask male D for FMD: R1 [FMD], R2 [FMD] and R3 [FMD,
    PPR]. The vet's 'Not eligible' for D on R1 (200) ends R2's and R3's FMD
    asks of him and nothing else: their FMD reviews leave him out, R3's PPR
    review lists him, R3's panel names R1's decision for FMD (never as a
    deferral) and three of its four units are still to do. A record naming
    him on R2 with the set read before the decision is refused (409); O is
    recorded there. A list declared after the decision (R4) asks him for FMD
    again. owed_doses owes him nothing.

    matrix: HRDS-X-DECISION-HERD-TO-HERD, HRDS-X-DECISION-LATER-LIST, HRDS-X-DECISION-STALE-REVIEW
    """
    headers, farm_id, decided, other = await males(client)
    day = farm_today()
    both = [decided, other]
    first = await declared_round(farm_id, [FMD], day, both, title="Vet's FMD round")
    second = await declared_round(farm_id, [FMD], day, both, title="Owner's FMD round")
    third = await declared_round(farm_id, [FMD, PPR], day, both, title="Owner's FMD + PPR round")
    read_before = await review(client, headers, second, FMD)
    assert read_before == both
    resp = await exclude(
        client, headers, first, [decided], NOT_ELIGIBLE_REASON, exclusion_kind="NOT_ELIGIBLE"
    )
    assert resp.status_code == 200, resp.text
    for task_id in (second, third):
        assert await review(client, headers, task_id, FMD) == [other], task_id
    assert await review(client, headers, third, PPR) == both
    body = await progress(client, headers, third)
    assert ended_of(body, decided) == [(FMD, first, "NOT_ELIGIBLE", NOT_ELIGIBLE_REASON)]
    assert ended_of(body, other) == []
    assert (body["remaining_units"], body["deferred_units"], body["excluded_targets"]) == (3, 0, 0)
    stale = await client.post(EVENTS, json=record(second, read_before), headers=headers)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == ROUND_DECISION_ENDED_DETAIL
    dosed = await client.post(EVENTS, json=record(second, [other]), headers=headers)
    assert dosed.status_code == 201, dosed.text
    assert await status_of(second) == "DONE", "D's FMD ask there ended, O is covered"
    assert await status_of(third) == "PENDING", "D and O are still asked for PPR"
    later = await declared_round(farm_id, [FMD], day, both, title="Later FMD round")
    # Declared directly (no pre-credit), so O is listed too; D is what counts.
    assert decided in await review(client, headers, later, FMD), (
        "a list that takes him in after the decision asks again"
    )
    assert ended_of(await progress(client, headers, later), decided) == []
    async with get_sessionmaker()() as db:
        assert await owed_doses(db, farm_id, animal_ids=[decided], programmes=[FMD, PPR]) == {}


async def test_a_decision_on_the_later_list_ends_the_earlier_ones_last_ask_and_closes_it(
    client: httpx.AsyncClient,
) -> None:
    """R1 [FMD] (the lower task id) and R2 [FMD] list D and O. O's FMD is
    recorded on R1 (credited to R2 too), so R1 asks only D. The owner's 'No
    dose owed' for D on R2 ends R1's last ask: R1 closes DONE, attributed to
    the owner (its task locked in ascending id before R2's), and its panel
    names R2's decision; R2, left with nothing to ask, closes too. The same
    decision again is refused as a change to a closed round (409).

    matrix: HRDS-X-DECISION-CLOSES
    """
    headers, farm_id, decided, other = await males(client)
    day = farm_today()
    both = [decided, other]
    first = await declared_round(farm_id, [FMD], day, both, title="Vet's FMD round")
    second = await declared_round(farm_id, [FMD], day, both, title="Owner's FMD round")
    assert first < second
    dosed = await client.post(EVENTS, json=record(first, [other]), headers=headers)
    assert dosed.status_code == 201, dosed.text
    assert await status_of(first) == "PENDING", "D is still asked on R1"
    resp = await exclude(
        client,
        headers,
        second,
        [decided],
        "Owner: dosed at the camp",
        exclusion_kind="NO_DOSE_OWED",
    )
    assert resp.status_code == 200, resp.text
    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        for task_id in (first, second):
            task = await db.get(Task, task_id)
            assert task is not None
            assert (task.status, task.completed_by_id) == ("DONE", farm_row.owner_id), task_id
    assert ended_of(await progress(client, headers, first), decided) == [
        (FMD, second, "NO_DOSE_OWED", "Owner: dosed at the camp")
    ]
    again = await exclude(
        client,
        headers,
        second,
        [decided],
        "Owner: dosed at the camp",
        exclusion_kind="NO_DOSE_OWED",
    )
    assert again.status_code == 409, again.text


async def test_an_ended_ask_gets_no_row_and_a_void_reads_the_decision(
    client: httpx.AsyncClient,
) -> None:
    """After the vet's 'Not eligible' for D on R1 [FMD], D gets a task-less
    fever mark the same day. The refresh writes D's FITNESS row on R2 [FMD,
    PPR] for PPR only (his FMD ask there ended: a row would owe the dose the
    decision ended), so owed_doses owes him PPR and not FMD. Once R1 closes,
    excluded_by_open_round_clause still finds D for FMD through R2's ended
    ask (a void's catch-up reports the gap rather than asking him again) and
    never for PPR, nor O for either.

    matrix: HRDS-X-DECISION-REFRESH-NO-ROW, HRDS-X-DECISION-VOID
    """
    headers, farm_id, decided, other = await males(client)
    day = farm_today()
    first = await declared_round(farm_id, [FMD], day, [decided, other], title="Vet's FMD round")
    second = await declared_round(
        farm_id, [FMD, PPR], day, [decided, other], title="Owner's FMD + PPR round"
    )
    resp = await exclude(
        client, headers, first, [decided], NOT_ELIGIBLE_REASON, exclusion_kind="NOT_ELIGIBLE"
    )
    assert resp.status_code == 200, resp.text
    marked = await client.post(
        "/api/health/fitness-marks",
        json={"animal_ids": [decided], "signs": ["FEVER"], "temperature_c": 40.6},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    async with get_sessionmaker()() as db:
        await refresh_round_deferrals(db, farm_id, day)
        await db.commit()
    rows = await deferral_rows(second)
    assert {key: row.reason for key, row in rows.items()} == {(decided, PPR): "FITNESS"}
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[decided], programmes=[FMD, PPR])
    assert set(owed) == {(decided, PPR)}, sorted(owed)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task).where(Task.id == first).values(status="DONE", completed_at=utcnow())
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        for component, expected in ((FMD, {decided}), (PPR, set())):
            found = set(
                (
                    await db.execute(
                        select(Animal.id).where(
                            Animal.farm_id == farm_id,
                            Animal.id.in_([decided, other]),
                            excluded_by_open_round_clause(component),
                        )
                    )
                ).scalars()
            )
            assert found == expected, (component, found)


async def decided_at(
    farm_id: int, task_id: int, animal_id: int, kind: str, reason: str, at: datetime
) -> None:
    """A person's ending decision on a round, recorded by the owner at ``at``
    (what POST /rounds/{id}/exclusions stores, on an earlier farm day)."""
    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        db.add(
            HealthRoundExclusion(
                farm_id=farm_id,
                task_id=task_id,
                animal_id=animal_id,
                reason=reason,
                recorded_by_id=farm_row.owner_id,
                recorded_at=at,
                exclusion_kind=kind,
            )
        )
        await db.commit()


def next_session(after: date) -> date:
    """The first 1st or 15th after ``after`` on which owed PPR and FMD rounds
    may be issued (R27: never the 1st of a worm-check month)."""
    day = after + timedelta(days=1)
    while not (day.day == 15 or (day.day == 1 and day.month not in WORM_CHECK_MONTHS)):
        day += timedelta(days=1)
    return day


async def test_a_not_found_exclusion_after_a_decision_owes_only_what_the_list_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verification round 4 (RI12 against R26's OTHER exclusion). Calendar,
    PPR and young-stock rounds off. Male D is listed by the herd's combined
    round H [FMD, PPR] and by the vet's list V [FMD], both of which took him
    in three days ago. Two days ago the vet recorded on V that D is not
    eligible for FMD: that ended H's FMD ask of him and nothing else (H's FMD
    review lists only O, its PPR review lists both, its panel names V's
    decision), and nothing is owed.

    Today the crew, working H, leave D out as 'not found' (OTHER, the
    default kind). That exclusion owes him PPR, the vaccine H still asked
    him, and not FMD, whose ask the decision had already ended: owed_doses
    owes him PPR only (anchored on H's exclusion), and the next owed session
    lists him for PPR and on no FMD list, so the crew never doses a goat the
    vet ruled out. A list declared afterwards (L [FMD], taking him in after
    the decision) asks him again, and the crew's 'tag unreadable' there owes
    his FMD: the decision is never stretched to a later list.

    matrix: HRDS-X-DECISION-OTHER-EXCLUSION, HRDS-X-DECISION-OTHER-EXCLUSION-COMBINED
    matrix: HRDS-X-DECISION-OTHER-EXCLUSION-LATER-LIST
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id, decided, other = await males(client)
    day = farm_today()
    both = [decided, other]
    taken_in = utcnow() - timedelta(days=3)
    herd = await declared_round(
        farm_id,
        [FMD, PPR],
        day - timedelta(days=3),
        both,
        title="Owner's FMD + PPR round",
        taken_in=taken_in,
    )
    vets = await declared_round(
        farm_id, [FMD], day - timedelta(days=3), both, title="Vet's FMD list", taken_in=taken_in
    )
    await decided_at(
        farm_id, vets, decided, "NOT_ELIGIBLE", NOT_ELIGIBLE_REASON, utcnow() - timedelta(days=2)
    )
    assert await review(client, headers, herd, FMD) == [other]
    assert await review(client, headers, herd, PPR) == both
    assert ended_of(await progress(client, headers, herd), decided) == [
        (FMD, vets, "NOT_ELIGIBLE", NOT_ELIGIBLE_REASON)
    ]
    async with get_sessionmaker()() as db:
        assert await owed_doses(db, farm_id, animal_ids=both, programmes=[FMD, PPR]) == {}

    not_found = await exclude(client, headers, herd, [decided], "Not found in the pen")
    assert not_found.status_code == 200, not_found.text
    left_out = await exclusion_of(herd, decided)
    assert left_out is not None and left_out.exclusion_kind == "OTHER"
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=both, programmes=[FMD, PPR])
    assert set(owed) == {(decided, PPR)}, (
        "the 'not found' owes the vaccine the list still asked, never the one the vet ended",
        sorted(owed),
    )
    assert (owed[(decided, PPR)].anchor_task_id, owed[(decided, PPR)].reason) == (
        herd,
        EXCLUDED_REASON,
    )
    session = next_session(day)
    await sweep(monkeypatch, farm_id, session)
    assert decided in await listed_for(farm_id, session, PPR)
    assert decided not in await listed_for(farm_id, session, FMD), (
        f"the {session} owed FMD round lists D, whom the vet ruled not eligible"
    )

    later = await declared_round(farm_id, [FMD], day, [decided], title="Later FMD round")
    assert await review(client, headers, later, FMD) == [decided], (
        "a list that takes him in after the decision asks again"
    )
    unreadable = await exclude(client, headers, later, [decided], "Tag unreadable")
    assert unreadable.status_code == 200, unreadable.text
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[decided], programmes=[FMD])
    assert set(owed) == {(decided, FMD)}, sorted(owed)
    assert owed[(decided, FMD)].anchor_task_id == later
