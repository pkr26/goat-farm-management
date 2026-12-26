"""hfu-03 independent verification: a vet-dated lone dose reaches the booster rounds.

Written by the independent tester (round 1) from the hfu-03 spec, not from
the implementer's tests. The defect: young_stock._booster_due required the
lone dose to carry no vet-set next-due date, so a kid's first FMD, ET or Goat
Pox dose with the vet's date never entered any booster round, and the herd
rounds credited it until that date: the first ask was the next whole-herd
round. The fix reads the booster date as coalesce(vet's date, dose +
booster interval) against the round's cohort window.

These cases aim at what the implementer's tests do not reach:

* the spec's scenario end to end through the API: the dose recorded with
  the vet's date on the health form, the schedule page's next due, the
  December round's progress read, the booster recorded through the round,
  and no later round asking again;
* the window's edges on the vet's date: the 8th (this month) and the 9th
  (next month); the catch-up's first day and the day before it, which
  stays out even though the computed date would be inside (240 days since
  hfu-08, register Q2 and Q6; 120 before);
* the vet's date moving the booster to an earlier or a later month than
  the computed date, against controls without a vet date;
* ET and Goat Pox as well as FMD, one programme's vet date never moving
  another's booster, and PPR (no booster interval) never getting a booster
  round from its vet date;
* doses that do not count: an early (invalid) dose carrying the vet's date,
  an early dose before a valid vet-dated one, a boosted animal, and a primed
  animal's vet-dated repeat (the known gap, unchanged);
* the kids' first-dose round and the booster round in the same month: each
  asks for its own dose only;
* the March FMD herd round against the March booster round as the cadence
  sweep declares them: exactly one round asks for the dose on the 1st, on
  the 5th, and (with the vet's date after the 8th) none in March and the
  April booster round after;
* the herd round's panel count of animals left to the course;
* an exclusion: the excluded kid comes back in next month's round;
* hand additions at the lead's exact edge (vet's date 7 vs 8 days off);
* an adult with one recorded dose and the vet's 6-month date;
* repeat sweeps, and two farms.

Business dates are frozen (``freeze_business_date``). Doses recorded through
the API are dated in 2025, before the real farm date; other doses are seeded
as recorded facts.

health-07 re-baseline (register H07-VALUES, Q6): FMD, PPR and Goat Pox are
first given at 4 months, ET at 2; FMD and ET are boosted 28 days later, Goat
Pox (a live vaccine) never. The kids' birth dates move to the new ages.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import exists, select, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
)

from .conftest import owner_with_farm
from .test_cadence import (
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_coverage,
    round_target_ids,
    run_ensure,
)
from .test_young_stock_course import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    components_of,
    declare_herd_fmd_round,
    make_kid,
    record_round_component,
    seed_dose,
    task_by_id,
    young_stock_rounds,
)
from .type_helpers import Headers, json_int, json_object, json_objects

GOAT_POX = "Goat Pox"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def new_farm(
    client: httpx.AsyncClient, email: str = "owner@farm.in", name: str = "Alpha Farm"
) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email, name)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


async def booster_round(farm_id: int, programme: str, month: str, year: int) -> Task | None:
    """The one booster round of ``programme`` declared for that month, if any."""
    rounds = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == [programme]
        and task.title_args.get("month") == month
        and task.title_args.get("year") == year
    ]
    assert len(rounds) <= 1, [task.title for task in rounds]
    return rounds[0] if rounds else None


async def listed_by_booster_round(farm_id: int, programme: str, month: str, year: int) -> list[int]:
    """The targets of that month's booster round of ``programme`` ([] if none)."""
    found = await booster_round(farm_id, programme, month, year)
    return [] if found is None else await round_target_ids(found.id)


async def booster_rounds_of(farm_id: int, programme: str) -> list[Task]:
    return [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == [programme]
    ]


async def asking_rounds(animal_id: int, component: str) -> list[int]:
    """PENDING snapshotted rounds that list the animal for ``component``, hold
    no coverage of it for the animal and have not excluded it: the rounds
    that really ask the crew to give the animal that dose."""
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(HealthRoundTarget.task_id)
            .join(HealthRound, HealthRound.task_id == HealthRoundTarget.task_id)
            .join(Task, Task.id == HealthRoundTarget.task_id)
            .where(
                HealthRoundTarget.animal_id == animal_id,
                Task.status == "PENDING",
                HealthRound.required_components.contains([component]),
                ~exists().where(
                    HealthRoundCoverage.task_id == HealthRoundTarget.task_id,
                    HealthRoundCoverage.animal_id == animal_id,
                    HealthRoundCoverage.component == component,
                ),
                ~exists().where(
                    HealthRoundExclusion.task_id == HealthRoundTarget.task_id,
                    HealthRoundExclusion.animal_id == animal_id,
                ),
            )
            .order_by(HealthRoundTarget.task_id)
        )
        return list(rows.scalars())


async def covered(task_id: int, component: str) -> set[int]:
    return {row.animal_id for row in await round_coverage(task_id) if row.component == component}


async def kid(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    born: date,
    sex: str = "F",
) -> int:
    return json_int((await make_kid(client, headers, tag, sex=sex, born=born))["id"])


async def primed_4_month_doses(farm_id: int, animal_id: int, on: date) -> None:
    """The 4-month PPR and Goat Pox doses, so the 4-month kids' round credits
    them and only FMD is under test.

    herd-round-deferrals-and-spacing re-baseline: and the kid's ET course
    (2 months and its booster, weeks before), so no kids' ET round asks her
    ET in the FMD rounds' month: the one deferral rule would hold her FMD
    until 7 days after that ET (register CAL-FMD), which is not under test."""
    for name in ("PPR", GOAT_POX):
        await seed_dose(farm_id, animal_id, name, on)
    await et_course(farm_id, animal_id, on)


async def et_course(farm_id: int, animal_id: int, four_months: date) -> None:
    """A complete ET course, at 2 months and 28 days later (both before the
    4-month doses of ``four_months``).

    dated-repeats-and-young-stock-guards re-baseline: the booster carries the
    vet's yearly date, so no farm-protocol ET repeat (a young female's 4
    months on: register KNOWN-GAP) lists her ET in an FMD round's month, and
    holds that FMD to the next month (Q6), while only FMD is under test."""
    await seed_dose(farm_id, animal_id, ET, four_months - timedelta(days=60))
    await seed_dose(
        farm_id,
        animal_id,
        ET,
        four_months - timedelta(days=32),
        next_due=four_months - timedelta(days=32) + timedelta(days=365),
    )


async def api_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    template: str,
    on: date,
    *,
    vet_next_due: date | None = None,
) -> int:
    """One animal's dose as the health form records it, with the vet's date
    in "Next due date" and "Next-due authority" when given."""
    payload: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": "VACCINE",
        "disease_target": template,
        "schedule_template_name": template,
        "product_name": "hfu-03 check dose",
        "date": on.isoformat(),
    }
    if vet_next_due is not None:
        payload["next_due_date"] = vet_next_due.isoformat()
        payload["next_due_authority"] = "Farm vet visit note"
    recorded = await client.post("/api/health/events", headers=headers, json=payload)
    assert recorded.status_code == 201, recorded.text
    return json_int(json_objects(recorded.json())[0]["id"])


async def schedule_row(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, template: str
) -> dict[str, Any]:
    resp = await client.get(f"/api/health/schedule/{animal_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    (row,) = [
        json_object(item)
        for item in json_object(resp.json())["rows"]
        if json_object(item)["template_name"] == template
    ]
    return row


async def sweep(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    freeze_business_date(monkeypatch, day)
    await run_ensure(farm_id)


async def herd_fmd_round(farm_id: int, month: str, year: int) -> Task:
    (found,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == month and task.title_args.get("year") == year
    ]
    return found


# ---------------------------------------------------------------------------
# The spec's scenario, end to end through the API
# ---------------------------------------------------------------------------
async def test_spec_scenario_through_the_api_from_the_vets_date_to_the_recorded_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid's first FMD dose on 5 Nov 2025 is recorded on the health form
    with the vet's next-due date of 3 Dec. The schedule page shows 3 Dec as
    next due. No November booster round asks for it (its window ends 8 Nov);
    December's lists it, asked and not credited, beside a kid dosed the same
    day without a vet date (computed booster 3 Dec, 28 days). The booster is
    recorded through December's round on 3 Dec, the round closes, and
    January's sweep asks neither kid again. Before hfu-03 December's round
    listed the plain kid only."""
    headers, farm_id = await new_farm(client)
    vet = await kid(client, headers, "SPEC-VET-3DEC", born=date(2025, 7, 1))
    plain = await kid(client, headers, "SPEC-PLAIN", born=date(2025, 7, 1))
    for animal in (vet, plain):
        for name in ("PPR", GOAT_POX):
            await api_dose(client, headers, animal, name, date(2025, 11, 5))
        # herd-round-deferrals-and-spacing re-baseline: her ET course, so no
        # kids' ET round holds her FMD booster (see primed_4_month_doses).
        await et_course(farm_id, animal, date(2025, 11, 5))
    await api_dose(client, headers, vet, "FMD", date(2025, 11, 5), vet_next_due=date(2025, 12, 3))
    await api_dose(client, headers, plain, "FMD", date(2025, 11, 5))

    row = await schedule_row(client, headers, vet, "FMD")
    assert row["next_due"] == "2025-12-03"
    assert row["last_done"] == "2025-11-05"

    await sweep(monkeypatch, farm_id, date(2025, 11, 6))
    assert await listed_by_booster_round(farm_id, "FMD", "November", 2025) == []

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == sorted([vet, plain])
    assert await round_coverage(december.id) == []
    assert await asking_rounds(vet, "FMD") == [december.id]

    progress = await client.get(f"/api/health/rounds/{december.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    targets = {
        json_int(item["animal_id"]): item
        for item in json_objects(json_object(progress.json())["targets"])
    }
    assert targets[vet]["covered_components"] == []
    assert targets[vet]["earlier_dose_components"] == []

    recorded = await record_round_component(
        client, headers, december.id, bucket="FEMALE_KIDS", component="FMD", on=date(2025, 12, 3)
    )
    assert recorded.status_code == 201, recorded.text
    assert await covered(december.id, "FMD") == {vet, plain}
    assert (await task_by_id(december.id)).status == "DONE"

    await sweep(monkeypatch, farm_id, date(2026, 1, 1))
    assert await listed_by_booster_round(farm_id, "FMD", "January", 2026) == []
    assert await asking_rounds(vet, "FMD") == []
    assert await asking_rounds(plain, "FMD") == []


# ---------------------------------------------------------------------------
# The window's edges, on the vet's date
# ---------------------------------------------------------------------------
async def test_the_vets_date_meets_the_window_edges_and_repeat_sweeps_add_no_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """December 2025's window is 5 Apr to 8 Dec (the 1st less 240 days, plus
    7 days; hfu-08 re-baseline, register Q2 and Q6: 3 Aug, 120 days, before,
    and the catch-up kids' dates below moved back with it). The vet's 8 Dec
    is in December's round and 9 Dec in January's. The vet's 5 Apr (the
    catch-up's first day) is in December's round; the vet's 4 Apr is in no
    round, although the computed booster of that dose (12 Apr) would be
    inside: the vet's date replaces it. Sweeps repeated on the 1st and later
    in the month declare one round per month."""
    headers, farm_id = await new_farm(client)
    edge_8 = await kid(client, headers, "EDGE-8DEC", born=date(2025, 7, 1))
    edge_9 = await kid(client, headers, "EDGE-9DEC", born=date(2025, 7, 1))
    catch_3 = await kid(client, headers, "CATCH-5APR", born=date(2024, 11, 10))
    catch_2 = await kid(client, headers, "CATCH-4APR", born=date(2024, 11, 10))
    for animal, dosed, vet_date in (
        (edge_8, date(2025, 11, 10), date(2025, 12, 8)),
        (edge_9, date(2025, 11, 10), date(2025, 12, 9)),
        (catch_3, date(2025, 3, 15), date(2025, 4, 5)),
        (catch_2, date(2025, 3, 15), date(2025, 4, 4)),
    ):
        await primed_4_month_doses(farm_id, animal, dosed)
        await seed_dose(farm_id, animal, "FMD", dosed, next_due=vet_date)

    for day in (date(2025, 12, 1), date(2025, 12, 1), date(2025, 12, 20)):
        await sweep(monkeypatch, farm_id, day)
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == sorted([edge_8, catch_3])
    assert await round_coverage(december.id) == []

    for day in (date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 15)):
        await sweep(monkeypatch, farm_id, day)
    january = await booster_round(farm_id, "FMD", "January", 2026)
    assert january is not None
    # 8 Dec stays with December's open round (January's could take it);
    # 5 Apr is past January's window (from 6 May) and stays with December's.
    assert await round_target_ids(january.id) == [edge_9]
    assert await round_coverage(january.id) == []
    assert len(await booster_rounds_of(farm_id, "FMD")) == 2

    assert await asking_rounds(edge_8, "FMD") == [december.id]
    assert await asking_rounds(edge_9, "FMD") == [january.id]
    assert await asking_rounds(catch_3, "FMD") == [december.id]
    # Past the catch-up on its vet's date: the next whole-herd round asks.
    assert await asking_rounds(catch_2, "FMD") == []


async def test_the_vets_date_moves_the_booster_to_an_earlier_or_later_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each vet-dated kid is paired with a kid dosed the same day and no vet
    date (the computed booster, dose + 28 days):

    * dosed 15 Oct: computed 12 Nov (December's round); the vet's 5 Nov puts
      it in November's round instead (on 1 Nov, 17 days after the dose);
    * dosed 1 Oct: computed 29 Oct (November's round); the vet's 20 Nov
      keeps it out of November's and puts it in December's.

    hfu-08 re-baseline (register Q2 and Q6: a booster on a vet's date is
    never asked before BOOSTER_COUNT_MIN_DAYS, 14, after the first dose):
    the early pair was dosed 20 Oct before, and 1 Nov is day 12 of that
    dose, so November's round would leave it to December's."""
    headers, farm_id = await new_farm(client)
    born = date(2025, 6, 1)
    early_vet = await kid(client, headers, "EARLY-VET", born=born)
    early_plain = await kid(client, headers, "EARLY-PLAIN", born=born)
    late_vet = await kid(client, headers, "LATE-VET", born=born)
    late_plain = await kid(client, headers, "LATE-PLAIN", born=born)
    for animal, dosed, vet_date in (
        (early_vet, date(2025, 10, 15), date(2025, 11, 5)),
        (early_plain, date(2025, 10, 15), None),
        (late_vet, date(2025, 10, 1), date(2025, 11, 20)),
        (late_plain, date(2025, 10, 1), None),
    ):
        await primed_4_month_doses(farm_id, animal, dosed)
        await seed_dose(farm_id, animal, "FMD", dosed, next_due=vet_date)

    await sweep(monkeypatch, farm_id, date(2025, 11, 1))
    assert await listed_by_booster_round(farm_id, "FMD", "November", 2025) == sorted(
        [early_vet, late_plain]
    )

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    # November's open round keeps its two (January's could still take them).
    assert await listed_by_booster_round(farm_id, "FMD", "December", 2025) == sorted(
        [early_plain, late_vet]
    )
    for animal in (early_vet, early_plain, late_vet, late_plain):
        assert len(await asking_rounds(animal, "FMD")) == 1


# ---------------------------------------------------------------------------
# Other programmes
# ---------------------------------------------------------------------------
async def test_et_follows_its_own_date_and_ppr_and_goat_pox_get_no_booster_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One kid (born 1 Jun 2025) with one dose of each course programme:

    * FMD 5 Nov, vet's date 3 Dec: December's FMD booster round;
    * Goat Pox 5 Nov: live Goat Pox has no booster since health-07 (register
      Q3), so no Goat Pox booster round is declared;
    * ET 5 Oct, vet's date 20 Dec: not December's ET booster round (its
      computed 2 Nov would be), January's;
    * PPR 5 Nov with the vet's yearly date: PPR has no booster interval, so
      no PPR booster round is ever declared."""
    headers, farm_id = await new_farm(client)
    animal = await kid(client, headers, "ALL-PROGRAMMES", born=date(2025, 6, 1))
    await seed_dose(farm_id, animal, "FMD", date(2025, 11, 5), next_due=date(2025, 12, 3))
    await seed_dose(farm_id, animal, GOAT_POX, date(2025, 11, 5))
    await seed_dose(farm_id, animal, ET, date(2025, 10, 5), next_due=date(2025, 12, 20))
    await seed_dose(farm_id, animal, "PPR", date(2025, 11, 5), next_due=date(2026, 11, 5))

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    assert await listed_by_booster_round(farm_id, "FMD", "December", 2025) == [animal]
    assert await listed_by_booster_round(farm_id, GOAT_POX, "December", 2025) == []
    assert await listed_by_booster_round(farm_id, ET, "December", 2025) == []

    await sweep(monkeypatch, farm_id, date(2026, 1, 1))
    january_et = await booster_round(farm_id, ET, "January", 2026)
    assert january_et is not None
    assert await round_target_ids(january_et.id) == [animal]
    assert await round_coverage(january_et.id) == []
    # FMD stays with December's open round; Goat Pox has none.
    assert await listed_by_booster_round(farm_id, "FMD", "January", 2026) == []
    assert await booster_rounds_of(farm_id, GOAT_POX) == []

    assert await booster_rounds_of(farm_id, "PPR") == []
    # dated-repeats-and-young-stock-guards re-baseline (register Q17): PPR and
    # Goat Pox were given at 5 months, under 6, so January's kids' round of
    # the second dose (7 months) asks both; still never a booster round.
    (second,) = await young_stock_rounds(farm_id, "young_stock_second_dose_round")
    assert await asking_rounds(animal, "PPR") == [second.id]
    assert await asking_rounds(animal, GOAT_POX) == [second.id]


async def test_a_kids_round_and_a_booster_round_each_ask_only_their_own_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 1 Aug 2025 reaches 4 months on 1 Dec. Its FMD dose of
    17 Nov (at a camp, valid from 17 Nov) carries the vet's date of 5 Dec;
    it has no PPR or Goat Pox. December's 4-month kids' round lists it for
    PPR and Goat Pox and credits FMD; December's FMD booster round lists it
    for the booster (the computed 15 Dec would have been January's).
    (hfu-08 re-baseline, register Q6: the dose was of 20 Nov before; a
    booster on a vet's date is asked from day 14 after the dose, so 1 Dec,
    day 11 of it, would leave it to January's.)"""
    headers, farm_id = await new_farm(client)
    animal = await kid(client, headers, "CAMP-FMD", born=date(2025, 8, 1))
    await seed_dose(farm_id, animal, "FMD", date(2025, 11, 17), next_due=date(2025, 12, 5))
    # herd-round-deferrals-and-spacing re-baseline: her ET course (see
    # primed_4_month_doses), so no kids' ET round holds her FMD booster.
    await et_course(farm_id, animal, date(2025, 12, 1))

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    (kids_round,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ]
    assert animal in await round_target_ids(kids_round.id)
    assert animal in await covered(kids_round.id, "FMD")
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == [animal]
    assert await asking_rounds(animal, "FMD") == [december.id]
    assert await asking_rounds(animal, "PPR") == [kids_round.id]
    assert await asking_rounds(animal, GOAT_POX) == [kids_round.id]


# ---------------------------------------------------------------------------
# Doses that do not count
# ---------------------------------------------------------------------------
async def test_only_a_valid_lone_dose_carries_the_vets_date_to_the_booster_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """* EARLY-ONLY: an FMD dose at under 3 months (25 Oct, born 1 Aug; valid
      from 17 Nov) with the vet's 20 Nov, a dated booster 26 days on. hfu-08
      re-baseline (register Q6): the schedule page's early-course rule (a
      dated booster 14 to 42 days on) reaches the kids' rounds, so it is an
      early course's primary: December's booster round lists it for the
      vet's 20 Nov and December's 4-month kids' round credits its FMD.
      Before, it was no primary dose for the kids' rounds, no booster round
      listed it, and the 4-month round asked it for FMD.
    * EARLY-THEN-VALID: an early dose without a vet date, then a valid dose
      (25 Aug) with the vet's 20 Dec. The valid dose is the lone one: not
      December's round (its computed 22 Sep would be), January's. The
      schedule page shows the same 20 Dec.
    * BOOSTED: a dose with the vet's 26 Oct and the booster that day: no
      booster round.
    * PRIMED-REPEAT: two doses, the second with the vet's 3 Dec: no booster
      round (hfu-01's known gap, unchanged).

    dated-repeats-and-young-stock-guards re-baseline (register KNOWN-GAP):
    the gap is closed. A boosted FMD course's vet-dated repeat joins the
    booster-and-repeat round of its month (the vet's 3 Dec is by the 8th),
    so December's round lists PRIMED-REPEAT too and still asks it in
    January."""
    headers, farm_id = await new_farm(client)
    early_only = await kid(client, headers, "EARLY-ONLY", born=date(2025, 8, 1))
    await seed_dose(farm_id, early_only, "FMD", date(2025, 10, 25), next_due=date(2025, 11, 20))
    # herd-round-deferrals-and-spacing re-baseline: her ET course (see
    # primed_4_month_doses), so no kids' ET round holds her FMD booster.
    await et_course(farm_id, early_only, date(2025, 12, 1))
    then_valid = await kid(client, headers, "EARLY-THEN-VALID", born=date(2025, 4, 20))
    await seed_dose(farm_id, then_valid, "FMD", date(2025, 7, 20))
    await seed_dose(farm_id, then_valid, "FMD", date(2025, 8, 25), next_due=date(2025, 12, 20))
    await primed_4_month_doses(farm_id, then_valid, date(2025, 8, 25))
    boosted = await kid(client, headers, "BOOSTED", born=date(2025, 6, 1))
    await seed_dose(farm_id, boosted, "FMD", date(2025, 10, 1), next_due=date(2025, 10, 26))
    await seed_dose(farm_id, boosted, "FMD", date(2025, 10, 26))
    await primed_4_month_doses(farm_id, boosted, date(2025, 10, 1))
    primed = await kid(client, headers, "PRIMED-REPEAT", born=date(2025, 6, 1))
    await seed_dose(farm_id, primed, "FMD", date(2025, 10, 1))
    await seed_dose(farm_id, primed, "FMD", date(2025, 10, 26), next_due=date(2025, 12, 3))
    await primed_4_month_doses(farm_id, primed, date(2025, 10, 1))

    assert (await schedule_row(client, headers, then_valid, "FMD"))["next_due"] == "2025-12-20"

    for day in (date(2025, 11, 1), date(2025, 12, 1)):
        await sweep(monkeypatch, farm_id, day)
    assert await listed_by_booster_round(farm_id, "FMD", "November", 2025) == []
    assert await listed_by_booster_round(farm_id, "FMD", "December", 2025) == sorted(
        [early_only, primed]
    )
    (kids_round,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4 and task.title_args.get("month") == "December"
    ]
    assert early_only in await round_target_ids(kids_round.id)
    assert early_only in await covered(kids_round.id, "FMD")
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await asking_rounds(early_only, "FMD") == [december.id]

    await sweep(monkeypatch, farm_id, date(2026, 1, 1))
    assert await listed_by_booster_round(farm_id, "FMD", "January", 2026) == [then_valid]
    assert await asking_rounds(boosted, "FMD") == []
    assert await asking_rounds(primed, "FMD") == [december.id]


# ---------------------------------------------------------------------------
# Whole-herd rounds against the booster rounds
# ---------------------------------------------------------------------------
async def _march_farm(
    client: httpx.AsyncClient, name: str, vet_date: date
) -> tuple[Headers, int, int, int]:
    """An adult and a kid (born 1 Oct 2025) with its 4-month doses on 5 Feb
    2026, the FMD dose carrying ``vet_date``."""
    headers, farm_id = await new_farm(client, f"{name.lower()}@farm.in", f"Farm {name}")
    adult = json_int((await make_animal(client, headers, f"ADULT-{name}"))["id"])
    animal = await kid(client, headers, f"KID-{name}", born=date(2025, 10, 1))
    await primed_4_month_doses(farm_id, animal, date(2026, 2, 5))
    await seed_dose(farm_id, animal, "FMD", date(2026, 2, 5), next_due=vet_date)
    return headers, farm_id, adult, animal


async def test_the_march_herd_and_booster_rounds_ask_the_vets_booster_exactly_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sweep declares the March FMD herd round before the March FMD
    booster round. A kid's FMD dose of 5 Feb 2026 carries the vet's date:

    * 3 Mar, swept on 1 Mar: the herd round credits the dose (the vet's date
      is ahead) and the booster round asks for the booster. Before hfu-03 no
      booster round listed it and the September herd round was the first ask.
    * 3 Mar, first swept on 5 Mar: the herd round asks (the vet's date has
      passed) and the booster round leaves it to the herd round.
    * 20 Mar, swept on 1 Mar: the herd round credits it, March's booster
      round does not take it (its window ends 8 Mar) and nothing asks in
      March, which is the vet's order; April's booster round asks."""
    _h, on_first, adult_a, kid_a = await _march_farm(client, "A", date(2026, 3, 3))
    await sweep(monkeypatch, on_first, date(2026, 3, 1))
    herd_a = await herd_fmd_round(on_first, "March", 2026)
    assert await round_target_ids(herd_a.id) == sorted([adult_a, kid_a])
    assert await covered(herd_a.id, "FMD") == {kid_a}
    booster_a = await booster_round(on_first, "FMD", "March", 2026)
    assert booster_a is not None
    assert await round_target_ids(booster_a.id) == [kid_a]
    assert await asking_rounds(kid_a, "FMD") == [booster_a.id]
    # The sweep runs every few minutes: later visits that month add nothing.
    for day in (date(2026, 3, 1), date(2026, 3, 10)):
        await sweep(monkeypatch, on_first, day)
    assert (await herd_fmd_round(on_first, "March", 2026)).id == herd_a.id
    assert len(await booster_rounds_of(on_first, "FMD")) == 1
    assert await asking_rounds(kid_a, "FMD") == [booster_a.id]

    _h, on_fifth, adult_b, kid_b = await _march_farm(client, "B", date(2026, 3, 3))
    await sweep(monkeypatch, on_fifth, date(2026, 3, 5))
    herd_b = await herd_fmd_round(on_fifth, "March", 2026)
    assert await round_target_ids(herd_b.id) == sorted([adult_b, kid_b])
    assert await covered(herd_b.id, "FMD") == set()
    assert await listed_by_booster_round(on_fifth, "FMD", "March", 2026) == []
    assert await asking_rounds(kid_b, "FMD") == [herd_b.id]

    _h, late_vet, adult_c, kid_c = await _march_farm(client, "C", date(2026, 3, 20))
    await sweep(monkeypatch, late_vet, date(2026, 3, 1))
    herd_c = await herd_fmd_round(late_vet, "March", 2026)
    assert await round_target_ids(herd_c.id) == sorted([adult_c, kid_c])
    assert await covered(herd_c.id, "FMD") == {kid_c}
    assert await listed_by_booster_round(late_vet, "FMD", "March", 2026) == []
    assert await asking_rounds(kid_c, "FMD") == []
    await sweep(monkeypatch, late_vet, date(2026, 4, 1))
    april = await booster_round(late_vet, "FMD", "April", 2026)
    assert april is not None
    assert await round_target_ids(april.id) == [kid_c]
    assert await asking_rounds(kid_c, "FMD") == [april.id]


async def test_the_herd_rounds_panel_counts_a_vet_dated_kid_left_to_its_booster_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """December's FMD booster round asks a kid for the vet's 3 Dec booster.
    An FMD herd round declared that day leaves the kid to it, and its panel
    counts the kid among the animals the kids' and booster rounds vaccinate
    (so the crew does not dose it from a shared pen)."""
    headers, farm_id = await new_farm(client)
    adult = json_int((await make_animal(client, headers, "PANEL-ADULT"))["id"])
    animal = await kid(client, headers, "PANEL-KID", born=date(2025, 7, 1))
    await primed_4_month_doses(farm_id, animal, date(2025, 11, 5))
    await seed_dose(farm_id, animal, "FMD", date(2025, 11, 5), next_due=date(2025, 12, 3))

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == [animal]
    herd = await declare_herd_fmd_round(farm_id, date(2025, 12, 1))
    assert await round_target_ids(herd) == [adult]

    monkeypatch.setattr("app.api.health.today", lambda _tz=None: date(2025, 12, 1))
    panel = await client.get(f"/api/health/rounds/{herd}", headers=headers)
    assert panel.status_code == 200, panel.text
    body = json_object(panel.json())
    assert body["young_stock_animals"] == 1
    assert body["available_additions"] == 0
    assert await asking_rounds(animal, "FMD") == [december.id]


# ---------------------------------------------------------------------------
# Exclusions and hand additions
# ---------------------------------------------------------------------------
async def test_a_vet_dated_kid_excluded_from_its_booster_round_comes_back_next_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid too weak for its booster on the vet's 3 Dec is excluded from
    December's FMD booster round with a reason; January's round lists it
    again (3 Dec is inside January's catch-up)."""
    headers, farm_id = await new_farm(client)
    animal = await kid(client, headers, "WEAK-KID", born=date(2025, 7, 1))
    other = await kid(client, headers, "OTHER-KID", born=date(2025, 7, 1))
    for member in (animal, other):
        await primed_4_month_doses(farm_id, member, date(2025, 11, 5))
        await seed_dose(farm_id, member, "FMD", date(2025, 11, 5), next_due=date(2025, 12, 3))

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == sorted([animal, other])
    excluded = await client.post(
        f"/api/health/rounds/{december.id}/exclusions",
        json={"animal_ids": [animal], "reason": "Weak after scours; vet to review"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    assert await asking_rounds(animal, "FMD") == []

    await sweep(monkeypatch, farm_id, date(2026, 1, 1))
    january = await booster_round(farm_id, "FMD", "January", 2026)
    assert january is not None
    assert await round_target_ids(january.id) == [animal]
    assert await asking_rounds(animal, "FMD") == [january.id]
    assert await asking_rounds(other, "FMD") == [december.id]


async def test_hand_added_vet_dated_doses_at_the_leads_edge_and_their_next_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 10 Dec two adults with one FMD dose each (20 Nov) are added by hand
    to December's FMD booster round. The vet's 17 Dec (10 Dec plus the
    7-day lead) is asked at once; the vet's 18 Dec is credited, never asked
    8 days early. January's round then asks the 18-Dec adult (the credit
    and the cohort read the same date) and leaves the 17-Dec adult with
    December's, which still asks it."""
    headers, farm_id = await new_farm(client)
    member = await kid(client, headers, "DEC-MEMBER", born=date(2025, 7, 1))
    await primed_4_month_doses(farm_id, member, date(2025, 11, 5))
    await seed_dose(farm_id, member, "FMD", date(2025, 11, 5))  # booster 3 Dec
    edge = json_int((await make_animal(client, headers, "VET-17DEC"))["id"])
    beyond = json_int((await make_animal(client, headers, "VET-18DEC"))["id"])
    await seed_dose(farm_id, edge, "FMD", date(2025, 11, 20), next_due=date(2025, 12, 17))
    beyond_dose = await seed_dose(
        farm_id, beyond, "FMD", date(2025, 11, 20), next_due=date(2025, 12, 18)
    )

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == [member]

    monkeypatch.setattr("app.api.health.today", lambda _tz=None: date(2025, 12, 10))
    added = await client.post(
        f"/api/health/rounds/{december.id}/targets",
        json={"animal_ids": sorted([edge, beyond]), "reason": "Bought with one FMD dose"},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    coverage = {
        (row.animal_id, row.component): row.health_event_id
        for row in await round_coverage(december.id)
    }
    assert coverage == {(beyond, "FMD"): beyond_dose}
    assert await asking_rounds(edge, "FMD") == [december.id]

    await sweep(monkeypatch, farm_id, date(2026, 1, 1))
    january = await booster_round(farm_id, "FMD", "January", 2026)
    assert january is not None
    assert await round_target_ids(january.id) == [beyond]
    assert await round_coverage(january.id) == []
    assert await asking_rounds(edge, "FMD") == [december.id]
    assert await asking_rounds(beyond, "FMD") == [january.id]


# ---------------------------------------------------------------------------
# Adults, and tenancy
# ---------------------------------------------------------------------------
async def test_an_adult_with_one_recorded_dose_follows_the_vets_six_month_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two bought-in adults (no birth date) each have one FMD dose recorded.
    The one dosed on 1 Jun 2025 with the vet's 1 Dec is in December's FMD
    booster round; the one dosed on 1 Mar 2025 without (computed 29 Mar,
    past the 240-day catch-up from 5 Apr) is in no booster round. (hfu-08
    re-baseline, register Q2: both were dosed on 1 Jun before, whose
    computed 29 Jun is inside the 240-day window.)"""
    headers, farm_id = await new_farm(client)
    with_vet = json_int((await make_animal(client, headers, "ADULT-VET-1DEC"))["id"])
    without = json_int((await make_animal(client, headers, "ADULT-PLAIN"))["id"])
    await seed_dose(farm_id, with_vet, "FMD", date(2025, 6, 1), next_due=date(2025, 12, 1))
    await seed_dose(farm_id, without, "FMD", date(2025, 3, 1))

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    assert await listed_by_booster_round(farm_id, "FMD", "December", 2025) == [with_vet]
    assert await asking_rounds(without, "FMD") == []


async def test_each_farms_booster_round_lists_only_its_own_vet_dated_kid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two farms, each with a kid of the same tag and the vet's 3 Dec on its
    lone FMD dose: each farm's December round lists its own kid only."""
    kids: dict[int, int] = {}
    for email in ("one@farm.in", "two@farm.in"):
        headers, farm_id = await new_farm(client, email, f"Farm {email}")
        animal = await kid(client, headers, "SAME-TAG", born=date(2025, 7, 1))
        await primed_4_month_doses(farm_id, animal, date(2025, 11, 5))
        await seed_dose(farm_id, animal, "FMD", date(2025, 11, 5), next_due=date(2025, 12, 3))
        kids[farm_id] = animal
    for farm_id, animal in kids.items():
        await sweep(monkeypatch, farm_id, date(2025, 12, 1))
        assert await listed_by_booster_round(farm_id, "FMD", "December", 2025) == [animal]


# ---------------------------------------------------------------------------
# Purchased stock: the vet's date on the quarantine FMD dose
# ---------------------------------------------------------------------------
async def work_protocol_with_vet_fmd_date(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, batch_id: int, vet_date: date
) -> None:
    """Work the batch's 45-day protocol as the farm does (test_cadence's
    work_quarantine_protocol), recording the day-40 FMD dose with the vet's
    next-due date, then release the batch."""
    duties = sorted(
        (task for task in await farm_tasks(farm_id) if task.purchase_batch_id == batch_id),
        key=lambda task: (task.due_date, task.id),
    )
    for duty in duties:
        if duty.category == "QUARANTINE":
            done = await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)
            assert done.status_code == 200, done.text
        elif duty.category in ("VACCINE", "DEWORMING"):
            preview = await client.post(
                "/api/health/events/preview",
                json={
                    "scope": "batch",
                    "purchase_batch_id": batch_id,
                    "task_id": duty.id,
                    # herd-round-deferrals-and-spacing: reviewed on the day it is
                    # recorded, as the writer judges the deferrals.
                    "event_date": duty.due_date.isoformat(),
                },
                headers=headers,
            )
            assert preview.status_code == 200, preview.text
            payload: dict[str, Any] = {
                "scope": "batch",
                "purchase_batch_id": batch_id,
                "expected_animal_ids": preview.json()["target_animal_ids"],
                "type": duty.category,
                "product_name": "Protocol dose",
                "task_id": duty.id,
                "date": duty.due_date.isoformat(),
            }
            if duty.title_key == "quarantine_fmd_vaccine":
                payload["schedule_template_name"] = "FMD"
                payload["next_due_date"] = vet_date.isoformat()
                payload["next_due_authority"] = "Farm vet: booster on this date"
            recorded = await client.post("/api/health/events", json=payload, headers=headers)
            assert recorded.status_code == 201, recorded.text
    release = next(duty for duty in duties if duty.category == "BUCKET_MOVE")
    released = await client.post(f"/api/tasks/{release.id}/complete", headers=headers)
    assert released.status_code == 200, released.text


async def test_a_released_batchs_vet_dated_fmd_dose_gets_the_booster_round_of_the_vets_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch bought on 1 Sep 2025 gets its day-40 FMD dose on 11 Oct with
    the vet's next-due date of 3 Dec (the computed booster, 8 Nov, would be
    November's round) and is released on 16 Oct. November's FMD booster
    round does not list the batch; December's lists all three animals. Their
    protocol ET+TT doses (no vet date) keep the computed date, in November's
    ET booster round."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 8, 1))
    batch_id = await purchase_batch(client, headers, date(2025, 9, 1))
    await work_protocol_with_vet_fmd_date(client, headers, farm_id, batch_id, date(2025, 12, 3))
    async with get_sessionmaker()() as db:
        batch_animals = sorted(
            (
                await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        )
    assert len(batch_animals) == 3

    await sweep(monkeypatch, farm_id, date(2025, 11, 1))
    assert await listed_by_booster_round(farm_id, "FMD", "November", 2025) == []
    # The protocol's ET+TT dose (20 Sep, no vet date) keeps its computed
    # booster (18 Oct) in November's ET booster round. Its Goat Pox dose is
    # the whole course since health-07: the November Goat Pox herd round
    # credits it, and nothing asks again.
    assert await listed_by_booster_round(farm_id, ET, "November", 2025) == batch_animals
    for animal in batch_animals:
        assert await asking_rounds(animal, GOAT_POX) == []
    # herd-round-deferrals-and-spacing re-baseline: the crew records
    # November's ET boosters (the round closes): while it still asked them,
    # the one deferral rule would hold their FMD booster until 7 days after
    # that ET (register CAL-FMD), which is not under test.
    et_round = await booster_round(farm_id, ET, "November", 2025)
    assert et_round is not None
    for animal in batch_animals:
        await seed_dose(farm_id, animal, ET, date(2025, 11, 3))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == et_round.id)
            .values(status="DONE", completed_at=datetime(2025, 11, 3))
        )
        await db.commit()

    await sweep(monkeypatch, farm_id, date(2025, 12, 1))
    december = await booster_round(farm_id, "FMD", "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == batch_animals
    assert await round_coverage(december.id) == []
    for animal in batch_animals:
        assert await asking_rounds(animal, "FMD") == [december.id]
