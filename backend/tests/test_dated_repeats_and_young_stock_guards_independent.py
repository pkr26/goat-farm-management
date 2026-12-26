"""dated-repeats-and-young-stock-guards: the independent tester's cases.

Aimed at what the implementer's tests leave out (plan T07, T24, T32, T47,
T48 and the REQ-15, REQ-27 edges):

* REQ-15 and the plan's invariant: no second live PPR or goat pox dose is
  asked sooner than JUVENILE_SECOND_DOSE_MIN_GAP_DAYS (28) after the last dose
  of that vaccine, judged per vaccine, also when a kid's two juvenile doses
  were given on different days.
* Register Q6 / Q17: the kids' second PPR and goat pox dose is never given in
  June to September, also from a May round still open in June (the dose-day
  reading every other hold of the one deferral rule uses).
* REQ-27 (R33): an ET or tetanus record a week either side of a goat's FMD
  dose warns, never refuses, as the docs and the strings say.
* The give-from day moves the round's day, never its window (plan H, T48).
* One dose credits every open round asking it (REQ-17, T47).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import get_engine, get_sessionmaker
from app.models import Animal, DeferralReason, HealthEvent
from app.services.bakrid_guard import festival_hold_bakrid, no_fmd_from, no_vaccine_from
from app.services.health import load_dated_repeat_inputs
from app.services.health_rounds import open_round_task_ids
from app.services.vaccine_deferrals import (
    Deferral,
    DeferralFacts,
    ListedAsk,
    ListKind,
    deferral_for,
    fmd_first_from,
)
from app.services.young_stock import (
    JUVENILE_DOSE_MAX_AGE_MONTHS,
    JUVENILE_SECOND_DOSE_MIN_GAP_DAYS,
    course_steps,
    load_course,
    next_month_round_takes,
    with_early_courses,
)
from app.utils import add_months

from . import herd_round_deferrals_helpers as hrd
from .dated_repeats_helpers import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    FOUR_MONTH,
    SECOND_DOSE,
    coverage,
    credit,
    deferrals,
    dose,
    farm,
    goat,
    sweep,
    targets,
    young_round,
    young_stock_only,
)
from .test_cadence import herd_rounds
from .type_helpers import Headers

D = date
FMD = "FMD"
PPR = "PPR"
GOAT_POX = "Goat Pox"
TT = "Tetanus (TT)"
JUVENILE = [PPR, GOAT_POX]


async def et_course(farm_id: int, animal_id: int, born: date) -> None:
    """A kid's ET course at 2 months and 28 days later, the booster dated by
    the vet a year on (no farm-protocol repeat puts it on an ET list, nor
    holds its FMD, while these tests run)."""
    await dose(farm_id, animal_id, ET, born + timedelta(days=61))
    await dose(
        farm_id,
        animal_id,
        ET,
        born + timedelta(days=89),
        next_due=born + timedelta(days=89 + 365),
    )


async def fmd_course(farm_id: int, animal_id: int, first: date) -> None:
    """A complete FMD course from ``first`` (no FMD ask while the test runs:
    the booster carries the vet's date six months on)."""
    await dose(farm_id, animal_id, FMD, first)
    await dose(
        farm_id,
        animal_id,
        FMD,
        first + timedelta(days=28),
        next_due=first + timedelta(days=28 + 183),
    )


def asks(
    component: str,
    animal_id: int,
    covered: dict[tuple[int, str], int],
    deferred: dict[tuple[int, str], Any],
) -> bool:
    """The round asks ``animal_id`` for ``component``: no dose credits it and
    no deferral row holds it."""
    return (animal_id, component) not in covered and (animal_id, component) not in deferred


async def deferral_reasons(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    programme: str,
    *,
    task_id: int | None = None,
) -> list[str]:
    """The one deferral rule's reasons for a ``programme`` dose on ``on``
    (POST /api/health/events/vaccine-deferral-check), judged on the list of
    ``task_id`` when given (a kids' round is a KIDS list), else as a record."""
    body: dict[str, Any] = {
        "animal_id": animal_id,
        "date": on.isoformat(),
        "type": "VACCINE",
        "schedule_template_name": programme,
        "disease_target": programme,
    }
    if task_id is not None:
        body["task_id"] = task_id
    response = await client.post(
        "/api/health/events/vaccine-deferral-check", json=body, headers=headers
    )
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    assert found["applies"] is True, found
    return [str(row["reason"]) for row in found["deferrals"]]


# ---------------------------------------------------------------------------
# REQ-15: the 28-day floor between two live doses holds for each vaccine
# ---------------------------------------------------------------------------
async def test_the_second_dose_round_never_asks_a_live_vaccine_within_28_days_of_its_last_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-15 / invariant 'No second live PPR or goat pox dose is asked
    sooner than 28 days after the last dose of that vaccine' (R35, CDC's four
    weeks between live doses).

    A kid born 8 Apr 2027 had PPR at 4 months (8 Aug) and its goat pox only
    on 7 Oct, a day before it turned 6 months: both are juvenile doses, so
    it owes both second doses (its 7-month date 8 Nov is in November's and
    December's windows). Its goat pox is 25 days old on 1 Nov.

    Repair 1 (owner research items R35, R38; the tester's expectation is
    kept, its listing restated by the conservative floor): the step lists a
    kid only 28 days or more after its latest live dose, PPR or goat pox,
    either one, so both are given in one handling. November's round therefore
    has none of SPLIT, AT-SIX (goat pox at exactly 6 months on 7 Oct, PPR on
    7 Aug) and BOTH (both on 7 Oct) as a target, and may not exist at all; no
    list asks SPLIT's goat pox before 4 Nov. December lists SPLIT (PPR and
    goat pox asked), AT-SIX (PPR asked, goat pox credited: its 6-month dose)
    and BOTH (both asked)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    split = await goat(client, headers, "SPLIT", sex="F", born=D(2027, 4, 8))
    at_six = await goat(client, headers, "AT-SIX", sex="F", born=D(2027, 4, 7))
    both = await goat(client, headers, "BOTH", sex="F", born=D(2027, 4, 8))
    for animal_id, born in ((split, D(2027, 4, 8)), (at_six, D(2027, 4, 7)), (both, D(2027, 4, 8))):
        await et_course(farm_id, animal_id, born)
        await fmd_course(farm_id, animal_id, D(2027, 8, 8))
    await dose(farm_id, split, PPR, D(2027, 8, 8))
    await dose(farm_id, split, GOAT_POX, D(2027, 10, 7))
    await dose(farm_id, at_six, PPR, D(2027, 8, 7))
    await dose(farm_id, at_six, GOAT_POX, D(2027, 10, 7))
    for name in JUVENILE:
        await dose(farm_id, both, name, D(2027, 10, 7))
    # The juvenile cut-off is the birth date + 6 months: 8 Oct for SPLIT,
    # 7 Oct for AT-SIX (whose goat pox on 7 Oct is therefore not juvenile).
    assert add_months(D(2027, 4, 8), JUVENILE_DOSE_MAX_AGE_MONTHS) == D(2027, 10, 8)
    assert add_months(D(2027, 4, 7), JUVENILE_DOSE_MAX_AGE_MONTHS) == D(2027, 10, 7)

    await sweep(monkeypatch, farm_id, D(2027, 11, 1))
    november = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 11, 1))
    assert not {split, at_six, both} & await targets(november)
    # The goat pox of 7 Oct is 25 days old on 1 Nov (< 28): no list asks it.
    assert (D(2027, 11, 1) - D(2027, 10, 7)).days < JUVENILE_SECOND_DOSE_MIN_GAP_DAYS
    async with get_sessionmaker()() as db:
        open_ids = await open_round_task_ids(db, farm_id, [split], "VACCINE")
    for task_id in open_ids:
        task = await hrd.task_of(task_id)
        if split in await targets(task) and task.due_date < D(2027, 11, 4):
            assert not asks(GOAT_POX, split, await coverage(task), await deferrals(task)), (
                "a list asks SPLIT's second goat pox 25 days after its first",
                task.title,
            )

    await sweep(monkeypatch, farm_id, D(2027, 12, 1))
    december = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 12, 1))
    assert december is not None
    listed = await targets(december)
    assert {split, at_six, both} <= listed
    covered = await coverage(december)
    deferred = await deferrals(december)
    assert asks(PPR, split, covered, deferred) and asks(GOAT_POX, split, covered, deferred)
    assert asks(PPR, at_six, covered, deferred)
    assert not asks(GOAT_POX, at_six, covered, deferred), "AT-SIX's 6-month goat pox counts"
    assert asks(PPR, both, covered, deferred) and asks(GOAT_POX, both, covered, deferred)


# ---------------------------------------------------------------------------
# Q6 / Q17: never a second dose in June to September, also from an open round
# ---------------------------------------------------------------------------
async def test_a_may_second_dose_round_still_open_in_june_asks_no_second_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register Q6 / Q17: the juvenile second PPR and goat pox dose 'never
    June-September'. A kid born 5 Oct 2026, first dosed at 4 months (5 Feb
    2027), is listed by May's second-dose round (7 months on 5 May). The round
    is still open on 3 June: from 1 June the one deferral rule must hold its
    second dose (as every other dose-day hold does on an open list: the
    Bakrid holds, the quiet period), or a crew working the May list in June
    gives it in the monsoon. The pre-save check on the May list says so too;
    the dose is owed from 10 October (JUVENILE_SECOND_DOSE_SEASON)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid = await goat(client, headers, "MAY-KID", sex="M", born=D(2026, 10, 5))
    await et_course(farm_id, kid, D(2026, 10, 5))
    for name in FOUR_MONTH:
        await dose(farm_id, kid, name, D(2027, 2, 5))
    await dose(farm_id, kid, FMD, D(2027, 3, 5), next_due=D(2027, 9, 5))
    # Repair 1 (R39): a second kid on the May round, female, with a juvenile
    # PPR dose and no goat pox. Her first goat pox (a first dose, never held)
    # is still asked on 3 June, so the May round stays PENDING and the check
    # and the record below still reach an open list (without her the sweep's
    # rows would settle the kid's two doses and close the round).
    sister = await goat(client, headers, "MAY-KID2", sex="F", born=D(2026, 10, 5))
    await et_course(farm_id, sister, D(2026, 10, 5))
    await dose(farm_id, sister, PPR, D(2027, 2, 5))
    await dose(farm_id, sister, FMD, D(2027, 2, 5))
    await dose(farm_id, sister, FMD, D(2027, 3, 5), next_due=D(2027, 9, 5))

    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 5, 1))
    assert may is not None and {kid, sister} <= await targets(may)
    assert await deferrals(may) == {}, "nothing holds the kid's second dose in May"

    hrd.pin_routes(monkeypatch, D(2027, 6, 3))
    await sweep(monkeypatch, farm_id, D(2027, 6, 3))
    # The May list is still open on the board in June (nobody worked it).
    assert (await hrd.task_of(may.id)).status == "PENDING"
    assert kid in await targets(may)
    covered = await coverage(may)
    held = await deferrals(may)
    problems: list[object] = [
        f"the open May list still asks the kid's {name} on 3 June (no deferral row)"
        for name in JUVENILE
        if asks(name, kid, covered, held)
    ]
    for name in JUVENILE:
        reasons = await deferral_reasons(client, headers, kid, D(2027, 6, 3), name, task_id=may.id)
        if DeferralReason.JUVENILE_SECOND_DOSE_SEASON.value not in reasons:
            problems.append((f"pre-save check on the May list for {name}", reasons))
    # The crew working the May list records the kid's second PPR on 3 June.
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": may.id,
            "round_component": PPR,
            "event_date": "2027-06-03",
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    if kid in review.json()["target_animal_ids"]:
        recorded = await client.post(
            "/api/health/events",
            json={
                "scope": "bucket",
                "bucket": "MALE_KIDS",
                "type": "VACCINE",
                "disease_target": PPR,
                "schedule_template_name": PPR,
                "task_id": may.id,
                "expected_animal_ids": review.json()["target_animal_ids"],
                "date": "2027-06-03",
            },
            headers=headers,
        )
        if recorded.status_code == 201:
            problems.append("a second PPR dose through the May list is saved on 3 June")
    assert not problems, problems


# ---------------------------------------------------------------------------
# REQ-27 (R33): a tetanus record a week from an FMD dose warns
# ---------------------------------------------------------------------------
async def test_a_tetanus_record_near_an_fmd_dose_warns_like_an_et_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-27 (plan: 'a record that gives ET or TT with a live FMD dose less
    than 7 days from its date ... a soft warning'); docs/clinical-signoff.md
    CAL-FMD: 'an ET or tetanus record shows, before it is saved, a goat's FMD
    dose less than 7 days from its date, either side (fmd_doses_near)'; and
    the warning strings name 'an ET or tetanus vaccine'.

    A goat given FMD on 17 Dec 2026 is about to get a tetanus toxoid on
    20 Dec. The pen review of the tetanus record and the one-animal check of
    a record under Tetanus (TT) name her FMD dose, as they do for ET
    (control: the same review for an ET product)."""
    hrd.pin_routes(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    near = await goat(client, headers, "TT-NEAR", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, near, FMD, D(2026, 12, 17))
    expected = [{"animal_id": near, "animal_tag": "TT-NEAR", "date": "2026-12-17"}]

    et_review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FEMALE_KIDS",
            "repeat_check": {"type": "VACCINE", "product_name": "Raksha ET", "date": "2026-12-20"},
        },
        headers=headers,
    )
    assert et_review.status_code == 200, et_review.text
    assert et_review.json()["fmd_doses_near"] == expected

    tt_review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FEMALE_KIDS",
            "repeat_check": {
                "type": "VACCINE",
                "product_name": "Tetanus toxoid (TT)",
                "date": "2026-12-20",
            },
        },
        headers=headers,
    )
    assert tt_review.status_code == 200, tt_review.text
    assert tt_review.json().get("fmd_doses_near") == expected, (
        "a tetanus pen review does not warn of an FMD dose 3 days before"
    )


async def test_a_one_animal_tetanus_record_near_an_fmd_dose_warns_like_an_et_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-27, the one-animal path: the health form reads the warning from
    the one-animal pre-save check (et-repeat-check's fmd_doses_near, the
    only one the cluster added). For a record under Tetanus (TT) a goat's
    FMD dose 3 days before is named as for an ET record (control)."""
    hrd.pin_routes(monkeypatch, D(2026, 12, 20))
    headers, farm_id = await farm(client)
    near = await goat(client, headers, "TT-ONE", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, near, FMD, D(2026, 12, 17))
    expected = [{"animal_id": near, "animal_tag": "TT-ONE", "date": "2026-12-17"}]
    et_check = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": near, "on": "2026-12-20", "schedule_template_name": ET},
        headers=headers,
    )
    assert et_check.status_code == 200, et_check.text
    assert et_check.json()["fmd_doses_near"] == expected
    check = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": near, "on": "2026-12-20", "schedule_template_name": TT},
        headers=headers,
    )
    assert check.status_code == 200, check.text
    assert check.json().get("fmd_doses_near") == expected, (
        "the one-animal check of a tetanus record does not warn of the FMD dose",
        check.json(),
    )


# ---------------------------------------------------------------------------
# Plan H, T48: the give-from day moves the round's day, never its window
# ---------------------------------------------------------------------------
async def test_a_give_from_month_round_comes_on_the_10th_and_takes_due_dates_to_the_8th(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan H ('The cohort window stays anchored on the 1st (dates by the
    8th)') and T48. February 2027 is a worm-check month: the 4-month round
    comes on the 10th, due that day, and lists the kid whose 4-month date is
    8 February; the kid whose 4-month date is 12 February is March's (the
    window still ends on the 8th, whatever the round's day). Each is listed
    by exactly one month's round (never unasked, never twice)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    eighth = await goat(client, headers, "DUE-8", sex="F", born=D(2026, 10, 8))
    twelfth = await goat(client, headers, "DUE-12", sex="F", born=D(2026, 10, 12))
    for animal_id, born in ((eighth, D(2026, 10, 8)), (twelfth, D(2026, 10, 12))):
        await et_course(farm_id, animal_id, born)

    await sweep(monkeypatch, farm_id, D(2027, 2, 1))
    assert await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 2, 1)) is None
    await sweep(monkeypatch, farm_id, D(2027, 2, 10))
    february = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 2, 1))
    assert february is not None and february.due_date == D(2027, 2, 10)
    assert await targets(february) == {eighth}

    await sweep(monkeypatch, farm_id, D(2027, 3, 1))
    march = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 3, 1))
    assert march is not None and march.due_date == D(2027, 3, 1)
    # The February round still asks DUE-8, so March leaves it to that round
    # (next month's round could still take it) and asks DUE-12.
    assert twelfth in await targets(march)


# ---------------------------------------------------------------------------
# T47, REQ-17: a missing vaccine asked by two rounds, one dose credits both
# ---------------------------------------------------------------------------
async def test_a_kid_missing_goat_pox_is_asked_once_by_dose_and_one_dose_credits_both_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T47. A kid born 1 Sep 2026 was given PPR at 4 months (5 Jan 2027) and
    no goat pox. April's 4-month round (its 4-month date is inside the
    240-day catch-up) asks its goat pox, and April's second-dose round (7
    months on 1 April) asks its second PPR and, as the title says, its first
    goat pox. One goat pox dose given on 2 April covers it on every open
    round asking it; May lists it on neither."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid = await goat(client, headers, "NO-POX", sex="F", born=D(2026, 9, 1))
    await et_course(farm_id, kid, D(2026, 9, 1))
    await fmd_course(farm_id, kid, D(2027, 1, 5))
    await dose(farm_id, kid, PPR, D(2027, 1, 5))

    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    four = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 4, 1))
    second = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 4, 1))
    assert second is not None and kid in await targets(second)
    second_covered = await coverage(second)
    assert asks(PPR, kid, second_covered, await deferrals(second))
    assert asks(GOAT_POX, kid, second_covered, await deferrals(second))
    rounds = [task for task in (four, second) if task is not None and kid in await targets(task)]
    assert rounds, "no round asks the kid's missing goat pox"

    pox = await dose(farm_id, kid, GOAT_POX, D(2027, 4, 2))
    ppr = await dose(farm_id, kid, PPR, D(2027, 4, 2))
    await credit(farm_id, [kid], D(2027, 4, 2))
    for task in rounds:
        covered = await coverage(task)
        assert covered.get((kid, GOAT_POX)) == pox, task.title
    assert (await coverage(second)).get((kid, PPR)) == ppr

    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    for key, components in ((FIRST_DOSE, FOUR_MONTH), (SECOND_DOSE, JUVENILE)):
        assert kid not in await targets(await young_round(farm_id, key, components, D(2027, 5, 1)))


# ---------------------------------------------------------------------------
# REQ-17: next month's second-dose round across the June-September block
# ---------------------------------------------------------------------------
async def test_the_second_dose_mirror_reads_october_on_its_10th_after_the_block(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-17 (next_month_round_takes mirrors next month's round day and the
    28-day floor; False when next month is blocked). A kid born 20 Jan 2027,
    first dosed at 4 months on 20 May, turns 7 months on 20 Aug, inside the
    June-September block: on 15 Sep the mirror says October's round takes it
    (its catch-up window holds 20 Aug; judged on 10 Oct, long after its live
    dose); on 15 May the June round does not exist, so the mirror is False
    for a kid whose 7-month date is in June."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    autumn = await goat(client, headers, "AUG7", sex="F", born=D(2027, 1, 20))
    june = await goat(client, headers, "JUN7", sex="F", born=D(2026, 11, 28))
    await dose(farm_id, autumn, PPR, D(2027, 5, 20))
    await dose(farm_id, june, PPR, D(2027, 3, 28))
    async with get_sessionmaker()() as db:
        course = await with_early_courses(db, farm_id, await load_course(db))
        (step,) = [step for step in course_steps(course) if step.kind == "second_dose"]
        (ppr,) = [programme for programme in step.programmes if programme.name == PPR]
        october = (
            await db.execute(
                select(Animal.id).where(
                    Animal.id == autumn, next_month_round_takes(step, ppr, D(2027, 9, 15))
                )
            )
        ).scalar_one_or_none()
        blocked = (
            await db.execute(
                select(Animal.id).where(
                    Animal.id == june, next_month_round_takes(step, ppr, D(2027, 5, 15))
                )
            )
        ).scalar_one_or_none()
    assert october == autumn
    assert blocked is None


# ---------------------------------------------------------------------------
# KNOWN-GAP: the booster and repeat round title and the ET booster key
# ---------------------------------------------------------------------------
async def test_the_et_booster_and_repeat_round_lists_a_vet_dated_adult_repeat_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register KNOWN-GAP's own example ('a breeding buck gets ET in the May
    round with a vet next-due date 6 months later; no duty appears in
    November' before this fix). A breeding buck boosted in 2026 and given
    ET on 1 May 2027 with the vet's date 1 Nov 2027 is listed by November's
    ET booster and repeat round (the vet's date by the 8th), not October's
    nor December's once dosed; the round's English title is the new one."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    buck = await goat(client, headers, "BUCK-ET", sex="M", born=D(2024, 1, 1), bucket="BREEDING")
    await dose(farm_id, buck, ET, D(2026, 5, 1))
    await dose(farm_id, buck, ET, D(2026, 5, 29))
    await dose(farm_id, buck, ET, D(2027, 5, 1), next_due=D(2027, 11, 1))

    await sweep(monkeypatch, farm_id, D(2027, 10, 1))
    assert buck not in await targets(await young_round(farm_id, BOOSTER, [ET], D(2027, 10, 1)))
    await sweep(monkeypatch, farm_id, D(2027, 11, 1))
    november = await young_round(farm_id, BOOSTER, [ET], D(2027, 11, 1))
    assert november is not None and buck in await targets(november)
    assert november.title.startswith("Booster and repeat round (November 2027): ")
    assert await coverage(november) == {}
    given = await dose(farm_id, buck, ET, D(2027, 11, 3))
    await credit(farm_id, [buck], D(2027, 11, 3))
    assert (await coverage(november)).get((buck, ET)) == given
    await sweep(monkeypatch, farm_id, D(2027, 12, 1))
    assert buck not in await targets(await young_round(farm_id, BOOSTER, [ET], D(2027, 12, 1)))


# ---------------------------------------------------------------------------
# REQ-02 on the main recording path: the round panel's linked pen record
# ---------------------------------------------------------------------------
async def test_the_round_panel_record_of_a_repeat_stamps_each_member_by_its_group(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recording paths ('Round-panel pen record of an ET booster-and-repeat
    round, linked to the task, listed animal_ids, no typed date'). A meat
    male (born 20 Dec 2026, ET 20 Feb and 20 Mar 2027, unstamped: derived
    1 June) is listed by June's ET booster and repeat round. Its pen record
    on 2 June, linked to the round, stores the protocol's next date on his
    dose (2 Jun + 4 months, the 1st of that month: 1 Oct 2027, 'Farm
    protocol: finisher ET'), covers him in the round and completes it."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "FIN-RP", sex="M", born=D(2026, 12, 20))
    await dose(farm_id, male, ET, D(2027, 2, 20))
    await dose(farm_id, male, ET, D(2027, 3, 20))
    await sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    assert june is not None and await targets(june) == {male}

    hrd.pin_routes(monkeypatch, D(2027, 6, 2))
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": june.id,
            "round_component": ET,
            "event_date": "2027-06-02",
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [male]
    stamps = review.json().get("protocol_next_dues")
    assert stamps == [
        {
            "animal_id": male,
            "animal_tag": "FIN-RP",
            "next_due_date": "2027-10-01",
            "group": "finisher",
            "authority": "Farm protocol: finisher ET",
            "basis": "course",
            "months": 4,
            "age_months": None,
        }
    ], stamps
    response = await hrd.post_vaccine_answering(
        client,
        headers,
        {
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "task_id": june.id,
            "expected_animal_ids": [male],
            "date": "2027-06-02",
        },
        given_anyway={},
    )
    assert response.status_code == 201, response.text
    (event,) = response.json()
    assert (event["next_due_date"], event["next_due_authority"]) == (
        "2027-10-01",
        "Farm protocol: finisher ET",
    )
    assert (await coverage(june)).get((male, ET)) == int(event["id"])
    done = await hrd.task_of(june.id)
    assert done.status == "DONE", done.status


# ---------------------------------------------------------------------------
# T29, REQ-17: a repeat member in its last catch-up month is asked by both
# ---------------------------------------------------------------------------
async def test_a_repeat_in_its_last_catch_up_month_stays_on_the_repeat_round_too(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T29. A breeding doe's boosted ET course carries the vet's repeat date
    5 Oct 2026, 239 days before 1 June 2027: June's booster and repeat round
    is the last whose catch-up window holds it. The whole-herd May ET round
    (declared 1 May, still open) asks her too, but next month's round could
    not take her, so June's round lists her as well (never unasked); one
    dose on 3 June credits both rounds."""
    headers, farm_id = await farm(client)
    doe = await goat(client, headers, "LAST-CU", sex="F", born=D(2023, 1, 1), bucket="BREEDING")
    await dose(farm_id, doe, ET, D(2025, 9, 1))
    await dose(farm_id, doe, ET, D(2025, 9, 29))
    await dose(farm_id, doe, ET, D(2026, 4, 5), next_due=D(2026, 10, 5))
    assert (D(2027, 6, 1) - D(2026, 10, 5)).days == 239

    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    (may_herd,) = [
        task
        for task in await herd_rounds(farm_id, "et_hs_premonsoon_round")
        if task.title_args.get("year") == 2027
    ]
    assert doe in await targets(may_herd)
    await sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    assert june is not None and doe in await targets(june), "June's repeat round leaves her out"
    given = await dose(farm_id, doe, ET, D(2027, 6, 3))
    await credit(farm_id, [doe], D(2027, 6, 3))
    assert (await coverage(june)).get((doe, ET)) == given
    assert (await coverage(may_herd)).get((doe, ET)) == given


# ---------------------------------------------------------------------------
# Migration b9d1f3a5c7e2 over realistic rows, both ways
# ---------------------------------------------------------------------------
MIGRATION_FILE = "b9d1f3a5c7e2_dated_repeats_template_notes_and_season.py"
SEASON = "JUVENILE_SECOND_DOSE_SEASON"


def _season_migration() -> ModuleType:
    path = Path(__file__).resolve().parent.parent / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("dated_repeats_season_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(connection: Connection, direction: str) -> None:
    with Operations.context(MigrationContext.configure(connection)):
        getattr(_season_migration(), direction)()


async def _deferral_reasons_of(connection: AsyncConnection, task_id: int) -> dict[int, str]:
    rows = await connection.execute(
        text("SELECT animal_id, reason FROM vaccine_deferrals WHERE task_id = :task ORDER BY id"),
        {"task": task_id},
    )
    return {int(animal_id): str(reason) for animal_id, reason in rows.all()}


async def _given_reasons(connection: AsyncConnection, event_id: int) -> list[str]:
    value = (
        await connection.execute(
            text("SELECT deferral_reasons FROM health_events WHERE id = :id"), {"id": event_id}
        )
    ).scalar_one()
    return [str(item) for item in value]


async def test_the_season_revision_round_trips_over_rows_of_both_reasons(
    client: httpx.AsyncClient,
) -> None:
    """Repo rule 3 (a data or schema revision is reversible and tested over
    realistic rows, the rows it must not touch included). A kid's owed second
    dose held by JUVENILE_SECOND_DOSE_SEASON, a goat's FITNESS row on the same
    round, a PPR record given anyway for both reasons and one given anyway for
    FITNESS alone. Downgrade deletes only the season row (the append-only
    trigger enabled again afterwards), drops only the season reason from the
    given-anyway reasons and narrows both CHECKs;
    upgrade widens them again so the reason can be stored."""
    headers, farm_id = await farm(client)
    kid = await goat(client, headers, "MIG-KID", sex="F", born=D(2026, 1, 5))
    other = await goat(client, headers, "MIG-FIT", sex="F", born=D(2026, 1, 5))
    task_id = await hrd.declared_round(farm_id, JUVENILE, D(2026, 12, 15), [kid, other])
    await hrd.defer(farm_id, task_id, kid, PPR, D(2026, 12, 15), D(2027, 10, 10), reason=SEASON)
    await hrd.defer(farm_id, task_id, other, PPR, D(2026, 12, 15), D(2026, 12, 29))
    async with get_sessionmaker()() as db:
        both = HealthEvent(
            farm_id=farm_id,
            animal_id=kid,
            date=D(2026, 12, 16),
            type="VACCINE",
            disease_target=PPR,
            deferral_reasons=["FITNESS", SEASON],
        )
        fitness = HealthEvent(
            farm_id=farm_id,
            animal_id=other,
            date=D(2026, 12, 16),
            type="VACCINE",
            disease_target=PPR,
            deferral_reasons=["FITNESS"],
        )
        db.add_all([both, fitness])
        await db.commit()
        both_id, fitness_id = both.id, fitness.id

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            assert await _deferral_reasons_of(connection, task_id) == {
                kid: SEASON,
                other: "FITNESS",
            }
            await connection.run_sync(_run, "downgrade")
            assert await _deferral_reasons_of(connection, task_id) == {other: "FITNESS"}
            assert await _given_reasons(connection, both_id) == ["FITNESS"]
            assert await _given_reasons(connection, fitness_id) == ["FITNESS"]
            enabled = (
                await connection.execute(
                    text(
                        "SELECT tgenabled::text FROM pg_trigger "
                        "WHERE tgname = 'trg_vaccine_deferrals_immutable'"
                    )
                )
            ).scalar_one()
            assert enabled == "O", enabled
            for check in ("ck_vaccine_deferrals_reason", "ck_health_events_deferral_reasons"):
                definition = str(
                    (
                        await connection.execute(
                            text(
                                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                                "WHERE conname = :name"
                            ),
                            {"name": check},
                        )
                    ).scalar_one()
                )
                assert SEASON not in definition, check
                assert "FITNESS" in definition, check
            await connection.run_sync(_run, "upgrade")
            await connection.execute(
                text(
                    "UPDATE health_events SET deferral_reasons = :reasons WHERE id = :id"
                ).bindparams(bindparam("reasons", type_=JSONB)),
                {"reasons": ["FITNESS", SEASON], "id": fitness_id},
            )
            assert await _given_reasons(connection, fitness_id) == ["FITNESS", SEASON]
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# T24, REQ-04: voiding the dose that answered a dated repeat asks it again
# ---------------------------------------------------------------------------
async def _record_through_round(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int, on: date
) -> dict[str, Any]:
    """The round panel's pen record of one listed animal (reviewed first)."""
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": task_id,
            "round_component": ET,
            "event_date": on.isoformat(),
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert animal_id in review.json()["target_animal_ids"]
    response = await hrd.post_vaccine_answering(
        client,
        headers,
        {
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "task_id": task_id,
            "expected_animal_ids": review.json()["target_animal_ids"],
            "date": on.isoformat(),
        },
        given_anyway={},
    )
    assert response.status_code == 201, response.text
    (event,) = [item for item in response.json() if item["animal_id"] == animal_id]
    found: dict[str, Any] = event
    return found


async def test_voiding_the_dose_that_answered_a_repeat_asks_the_repeat_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T24 / REQ-04 (hfu-09: every reader re-derives a dated repeat from the
    live doses; a void re-checks the credit it gave). The T01 meat male is
    listed by June 2027's ET booster and repeat round for his derived 1 June
    repeat; his 2 June dose through the round is stamped 1 Oct and completes
    the round. That record was the wrong goat's: voided on 3 June (asked
    again), his repeat is owed once more. Some open round asks him ET, and
    the dated repeat he owes is 1 June again (the voided stamp is gone)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "VOID-REP", sex="M", born=D(2026, 12, 20))
    await dose(farm_id, male, ET, D(2027, 2, 20))
    await dose(farm_id, male, ET, D(2027, 3, 20))
    await sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    assert june is not None and male in await targets(june)
    hrd.pin_routes(monkeypatch, D(2027, 6, 2))
    event = await _record_through_round(client, headers, june.id, male, D(2027, 6, 2))
    assert (event["next_due_date"], event["next_due_authority"]) == (
        "2027-10-01",
        "Farm protocol: finisher ET",
    )
    assert (await hrd.task_of(june.id)).status == "DONE"

    hrd.pin_routes(monkeypatch, D(2027, 6, 3))
    voided = await client.post(
        f"/api/health/events/{int(event['id'])}/void",
        json={"reason": "Recorded on the wrong goat", "scope": "event", "ask_again": True},
        headers=headers | {"Idempotency-Key": "independent-void-repeat"},
    )
    assert voided.status_code == 200, voided.text
    async with get_sessionmaker()() as db:
        inputs = await load_dated_repeat_inputs(db, farm_id)
        repeat = inputs.repeat_of(ET, male, D(2027, 6, 3))
        open_ids = await open_round_task_ids(db, farm_id, [male], "VACCINE")
    assert repeat is not None and repeat.due == D(2027, 6, 1), repeat
    asking = []
    for task_id in open_ids:
        task = await hrd.task_of(task_id)
        if ET in (task.title_args or {}).get("components", []) and (male, ET) not in (
            await coverage(task)
        ):
            asking.append(task.title_key)
    assert asking, ("no open round asks the voided repeat again", open_ids)


# ===========================================================================
# Verification round 2 (the independent tester's second round), aimed at the
# round-1 repair (owner research items R37-R40): what its matrix leaves out.
# ===========================================================================
# The reviewer's A27: an early A-window 2027 male, 14 months on 5 May 2028.
LOT_2028_BORN = D(2027, 3, 1)


async def lot_male_2028(
    client: httpx.AsyncClient,
    headers: Headers,
    farm_id: int,
    tag: str,
    *,
    sex: str = "M",
    born: date = LOT_2028_BORN,
    retained: bool = False,
) -> int:
    """A 2028 Bakrid sale male (12 to 24 months on 5 May 2028) with the
    reviewer's history: ET 1 May, 1 Jun, 1 Sep 2027 and 1 Jan 2028; FMD 1 Jul
    and 10 Aug 2027; PPR and goat pox 1 Jul and 10 Oct 2027. ``sex``,
    ``born`` and ``retained`` build the controls outside the lot."""
    animal_id = await goat(client, headers, tag, sex=sex, born=born, retained=retained)
    for day in (D(2027, 5, 1), D(2027, 6, 1), D(2027, 9, 1), D(2028, 1, 1)):
        await dose(farm_id, animal_id, ET, day)
    for name in FOUR_MONTH:
        await dose(farm_id, animal_id, name, D(2027, 7, 1))
    await dose(farm_id, animal_id, FMD, D(2027, 8, 10))
    for name in JUVENILE:
        await dose(farm_id, animal_id, name, D(2027, 10, 10))
    return animal_id


async def owed_fmd_rounds_of(farm_id: int, animal_id: int) -> dict[int, str]:
    """{task id: session} of every owed-dose round (any status) listing
    ``animal_id`` for FMD."""
    found: dict[int, str] = {}
    for task in await hrd.owed_rounds(farm_id):
        args: dict[str, Any] = task.title_args or {}
        if FMD in args.get("components", []) and animal_id in [
            int(item) for item in args.get("animal_ids", [])
        ]:
            found[task.id] = str(args.get("session"))
    return found


def every_day(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


async def test_r2_each_lot_male_is_on_one_pre_hold_list_and_repeat_sweeps_add_none(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R37 (repair plan C2 and rule I4): every owed FMD dose of a 2028 lot
    male with a give_from from 2 to 5 Mar is listed on the pre-hold list of
    its first listable day, and stays listed there to the eve: the next
    pre-hold days never list him again, and a sweep run twice the same day
    (the background sweep runs every few minutes) issues nothing new. ET on
    24, 25 and 27 Feb puts his FMD on the herd round's 'dose' row to 2, 3
    and 5 Mar."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    expected: dict[int, date] = {}
    for tag, given in (
        ("PH24", D(2028, 2, 24)),
        ("PH25", D(2028, 2, 25)),
        ("PH27", D(2028, 2, 27)),
    ):
        male = await lot_male_2028(client, headers, farm_id, tag)
        await dose(farm_id, male, ET, given)
        expected[male] = given + timedelta(days=7)
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    for day in every_day(D(2028, 3, 2), D(2028, 3, 5)):
        await sweep(monkeypatch, farm_id, day)
        before = len(await hrd.owed_rounds(farm_id))
        await sweep(monkeypatch, farm_id, day)
        assert len(await hrd.owed_rounds(farm_id)) == before, ("a repeat sweep issued more", day)
    for male, first_day in expected.items():
        listed = await owed_fmd_rounds_of(farm_id, male)
        assert list(listed.values()) == [first_day.isoformat()], (male, listed)
    # The herd round keeps its row for each: it never asks them a second time.
    rows = await deferrals(await hrd.task_of(herd_id))
    for male, owed_from in expected.items():
        assert rows[(male, FMD)].give_from == owed_from, male


async def test_r2_goats_outside_the_lot_get_no_pre_hold_list_and_wait_for_the_15th(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R37: 'No goat outside the lot gets a pre-hold list.' With the same
    history and an ET on 25 Feb 2028 (FMD owed from 3 Mar), a female, a male
    too old for the 2028 lot (26 months on Bakrid day) and a male kept as a
    sire are listed by no owed round from 2 to 5 Mar; the 15 Mar session
    lists their FMD. The lot male beside them is listed on 3 Mar."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await lot_male_2028(client, headers, farm_id, "IN-LOT")
    outside = [
        await lot_male_2028(client, headers, farm_id, "DOE", sex="F"),
        await lot_male_2028(client, headers, farm_id, "OLD", born=D(2026, 3, 1)),
        await lot_male_2028(client, headers, farm_id, "SIRE", retained=True),
    ]
    for animal_id in (lot, *outside):
        await dose(farm_id, animal_id, ET, D(2028, 2, 25))
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    rows = await deferrals(await hrd.task_of(herd_id))
    for animal_id in (lot, *outside):
        assert rows[(animal_id, FMD)].give_from == D(2028, 3, 3), animal_id
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    for day in every_day(D(2028, 3, 2), D(2028, 3, 5)):
        await sweep(monkeypatch, farm_id, day)
        listed = await hrd.listed_for(farm_id, day, FMD)
        assert not listed & set(outside), (day, listed)
        assert listed == ({lot} if day == D(2028, 3, 3) else set()), (day, listed)
    await sweep(monkeypatch, farm_id, D(2028, 3, 15))
    assert set(outside) <= await hrd.listed_for(farm_id, D(2028, 3, 15), FMD)


async def test_r2_an_unworked_pre_hold_list_closes_at_the_hold_and_the_catch_up_asks_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R37 (repair plan C2: 'On D the refresh's BAKRID_FMD row closes what
    was not given, owed at C'). A lot male listed on the 2 Mar 2028 pre-hold
    list that nobody works: from 6 Mar (Bakrid - 60) the list holds him with
    BAKRID_FMD, owed on the catch-up day (12 May), and the round, left with
    nothing to record, is closed. No session in the 60 days asks his FMD; the
    12 May catch-up round does, once."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    male = await lot_male_2028(client, headers, farm_id, "UNWORKED")
    await dose(farm_id, male, ET, D(2028, 2, 24))
    await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    await sweep(monkeypatch, farm_id, D(2028, 3, 2))
    (pre_hold_id,) = (await owed_fmd_rounds_of(farm_id, male)).keys()
    await sweep(monkeypatch, farm_id, D(2028, 3, 6))
    rows = await deferrals(await hrd.task_of(pre_hold_id))
    assert (rows[(male, FMD)].reason, rows[(male, FMD)].give_from) == (
        DeferralReason.BAKRID_FMD.value,
        D(2028, 5, 12),
    )
    assert (await hrd.task_of(pre_hold_id)).status == "DONE"
    for day in (D(2028, 3, 15), D(2028, 4, 1), D(2028, 4, 15), D(2028, 5, 1)):
        await sweep(monkeypatch, farm_id, day)
        assert male not in await hrd.listed_for(farm_id, day, FMD), day
    await sweep(monkeypatch, farm_id, D(2028, 5, 12))
    assert male in await hrd.listed_for(farm_id, D(2028, 5, 12), FMD)
    sessions = sorted((await owed_fmd_rounds_of(farm_id, male)).values())
    assert sessions == ["2028-03-02", "2028-05-12"], sessions


BAKRIDS_2027_2035 = (
    D(2027, 5, 17),
    D(2028, 5, 5),
    D(2029, 4, 24),
    D(2030, 4, 14),
    D(2031, 4, 3),
    D(2032, 3, 22),
    D(2033, 3, 11),
    D(2034, 2, 28),
    D(2035, 2, 17),
)
_SPACED_LISTS = (
    ListKind.HERD,
    ListKind.KIDS,
    ListKind.BOOSTER,
    ListKind.OWED,
    ListKind.BATCH,
    ListKind.RECORD,
    ListKind.OUTBREAK,
)


# The asks' due days, 0 to 6 days after the day judged (the rule's reach).
_ASK_OFFSETS = (0, 2, 4, 6)


def _spacing_wait(found: Deferral | None) -> bool:
    return found is not None and found.reason == DeferralReason.FMD_CLOSTRIDIAL_SPACING


def test_r2_fmd_and_et_asked_the_same_day_never_both_wait_and_never_both_go() -> None:
    """R37's one-predicate invariant (repair plan C3: 'no state has both
    doses waiting on each other, and no state asks both in one handling'),
    checked for every Bakrid 2027-2035 on every day from 10 days before the
    FMD-first week to the eve of the 60-day hold, on every spaced list, for
    every kind of clostridial ask (a round, a batch duty, the judged list's
    own, his own duty): with his FMD and his ET both asked that day exactly
    one of them waits; with the two asks due 0 to 6 days ahead they never
    both wait. Outside the lot the FMD always waits and the ET never does.
    A held ET is always owed before the 28-day hold."""
    for festival in BAKRIDS_2027_2035:
        assert festival_hold_bakrid(festival) == festival
        deadline = no_fmd_from(festival)
        start = fmd_first_from(festival)
        for day in every_day(start - timedelta(days=10), deadline - timedelta(days=1)):
            for et_kind in ("round", "batch", "own", "duty"):
                for et_offset in _ASK_OFFSETS:
                    for fmd_offset in _ASK_OFFSETS:
                        et_due = day + timedelta(days=et_offset)
                        fmd_due = day + timedelta(days=fmd_offset)
                        facts = DeferralFacts(
                            animal_id=1,
                            sex="M",
                            dob=add_months(festival, -18),
                            current_bucket="MALE_KIDS",
                            qurbani_lots=frozenset({festival}),
                            clostridial_asks=(ListedAsk(et_due, et_kind, 11, "et"),),
                            fmd_asks=(ListedAsk(fmd_due, "round", 12, "fmd"),),
                            today=day,
                        )
                        fmd_waits = _spacing_wait(deferral_for(facts, FMD, day, ListKind.HERD))
                        for kind in _SPACED_LISTS:
                            et_found = deferral_for(facts, ET, day, kind)
                            et_waits = _spacing_wait(et_found)
                            case = (festival, day, et_kind, et_offset, fmd_offset, kind)
                            assert not (fmd_waits and et_waits), ("both wait", case)
                            if et_offset == 0 and fmd_offset == 0:
                                assert fmd_waits != et_waits, ("one handling or none", case)
                            if et_waits:
                                assert et_found is not None and et_found.give_from is not None
                                assert et_found.give_from < no_vaccine_from(festival), case
                                assert et_found.give_from <= deadline + timedelta(days=6), case
                        outside = replace(facts, qurbani_lots=frozenset())
                        if et_offset == 0:
                            assert _spacing_wait(deferral_for(outside, FMD, day, ListKind.HERD)), (
                                festival,
                                day,
                                et_kind,
                            )
                        assert not _spacing_wait(
                            deferral_for(outside, ET, day, ListKind.BOOSTER)
                        ), (festival, day, et_kind)


async def one_animal_vaccine(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    programme: str,
    on: date,
    **extra: object,
) -> httpx.Response:
    """A one-animal VACCINE record of ``programme`` dated ``on``."""
    return await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "disease_target": programme,
            "schedule_template_name": programme,
            "date": on.isoformat(),
            **extra,
        },
        headers=headers,
    )


async def test_r2_the_full_sweep_gives_the_2028_lot_fmd_on_1_march_and_others_et_first(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2 / R37 through the real cadence (no round switched off, no round
    declared by the test): on 1 Mar 2028 the sweep issues the calendar FMD
    round and the kids' March ET booster and repeat round itself, in its own
    order. The lot male (the reviewer's A27) is asked his FMD with no row,
    and the round's pulled-forward ET waits to 8 Mar (fmd_first_due). A male
    outside the lot (31 months on Bakrid day) with a protocol ET that day
    keeps today's order: his ET is asked on 1 Mar and his FMD waits to 8 Mar
    ('listed'). The lot male's FMD record on 2 Mar is saved and credits the
    calendar round; the 15 Mar session asks his ET and the other's FMD."""
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await lot_male_2028(client, headers, farm_id, "A27-FULL")
    other = await goat(client, headers, "OUT-31", sex="M", born=D(2025, 10, 1))
    for day in (D(2027, 7, 1), D(2027, 8, 1), D(2027, 11, 1)):
        await dose(farm_id, other, ET, day)
    for day in (D(2027, 3, 1), D(2027, 9, 1)):
        await dose(farm_id, other, FMD, day)
    for name in JUVENILE:
        await dose(farm_id, other, name, D(2027, 3, 1))
    # The goats stand on the farm from 28 Feb 2028 (whatever the real date
    # of the run), so the sweep's backfill floor is fixed: it issues the 1 Mar
    # calendar round and no late round of 2027.
    await hrd.introduce(farm_id, D(2028, 2, 28))
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    calendar = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.due_date == D(2028, 3, 1)
    ]
    assert len(calendar) == 1, calendar
    fmd_round = calendar[0]
    assert {lot, other} <= await targets(fmd_round)
    march = await young_round(farm_id, BOOSTER, [ET], D(2028, 3, 1))
    assert march is not None and {lot, other} <= await targets(march)
    fmd_rows = await deferrals(fmd_round)
    et_rows = await deferrals(march)
    assert (lot, FMD) not in fmd_rows, "the lot male's FMD waits for nothing"
    held = et_rows[(lot, ET)]
    assert (held.reason, held.give_from, dict(held.detail or {})["variant"]) == (
        DeferralReason.FMD_CLOSTRIDIAL_SPACING.value,
        D(2028, 3, 8),
        "fmd_first_due",
    )
    assert (other, ET) not in et_rows, "ET first for a goat outside the lot"
    spaced = fmd_rows[(other, FMD)]
    assert (spaced.reason, spaced.give_from, dict(spaced.detail or {})["variant"]) == (
        DeferralReason.FMD_CLOSTRIDIAL_SPACING.value,
        D(2028, 3, 8),
        "listed",
    )
    # The crew works the ET list on 1 Mar: the other male's ET is given.
    hrd.pin_routes(monkeypatch, D(2028, 3, 1))
    given = await one_animal_vaccine(client, headers, other, ET, D(2028, 3, 1))
    assert given.status_code == 201, given.text
    assert (other, ET) in await coverage(march)
    hrd.pin_routes(monkeypatch, D(2028, 3, 2))
    saved = await one_animal_vaccine(client, headers, lot, FMD, D(2028, 3, 2))
    assert saved.status_code == 201, saved.text
    assert (lot, FMD) in await coverage(fmd_round)
    for day in every_day(D(2028, 3, 2), D(2028, 3, 15)):
        await sweep(monkeypatch, farm_id, day)
    assert lot in await hrd.listed_for(farm_id, D(2028, 3, 15), ET)
    assert lot not in await hrd.listed_for(farm_id, D(2028, 3, 15), FMD)
    assert other in await hrd.listed_for(farm_id, D(2028, 3, 15), FMD)
    assert not await owed_fmd_rounds_of(farm_id, lot), "no pre-hold list doubles his FMD"


async def test_r2_the_october_round_on_the_10th_reads_the_28_day_floor_on_its_own_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R35 / R38 (repair plan D) on a give-from month: October's second-dose
    round is due and snapshotted on the 10th, so the step's floor over both
    live vaccines is read against 10 Oct, not the 1st. Three kids born 1 Mar
    2027 had PPR at 4 months (1 Jul: juvenile) and their first goat pox late,
    at 6.4 months (an adult dose): on 12 Sep (exactly 28 days before the 10th:
    listed), 13 Sep (27 days: not listed) and 15 Sep (25 days: not listed).
    November's round (1 Nov) lists the two left out, asks their second PPR
    and credits their goat pox; the 10 Oct mirror says November takes them."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    born = D(2027, 3, 1)
    kids: dict[date, int] = {}
    for given in (D(2027, 9, 12), D(2027, 9, 13), D(2027, 9, 15)):
        kid = await goat(client, headers, f"OCT-{given.day}", sex="F", born=born)
        await et_course(farm_id, kid, born)
        await fmd_course(farm_id, kid, D(2027, 7, 1))
        await dose(farm_id, kid, PPR, D(2027, 7, 1))
        await dose(farm_id, kid, GOAT_POX, given)
        kids[given] = kid
    assert add_months(born, JUVENILE_DOSE_MAX_AGE_MONTHS) <= D(2027, 9, 12)
    await sweep(monkeypatch, farm_id, D(2027, 10, 1))
    await sweep(monkeypatch, farm_id, D(2027, 10, 10))
    october = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 10, 1))
    assert october is not None and october.due_date == D(2027, 10, 10)
    listed = await targets(october)
    assert kids[D(2027, 9, 12)] in listed
    assert not {kids[D(2027, 9, 13)], kids[D(2027, 9, 15)]} & listed
    left_out = [kids[D(2027, 9, 13)], kids[D(2027, 9, 15)]]
    async with get_sessionmaker()() as db:
        course = await with_early_courses(db, farm_id, await load_course(db))
        (step,) = [item for item in course_steps(course) if item.kind == "second_dose"]
        (ppr,) = [programme for programme in step.programmes if programme.name == PPR]
        mirrored = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.id.in_(left_out),
                        next_month_round_takes(step, ppr, D(2027, 10, 10)),
                    )
                )
            ).scalars()
        )
    assert mirrored == set(left_out), "November's round takes the two left out"
    await sweep(monkeypatch, farm_id, D(2027, 11, 1))
    november = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 11, 1))
    assert november is not None and set(left_out) <= await targets(november)
    covered = await coverage(november)
    deferred = await deferrals(november)
    for kid in left_out:
        assert asks(PPR, kid, covered, deferred), kid
        assert not asks(GOAT_POX, kid, covered, deferred), ("its adult goat pox counts", kid)


async def et_check(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, **params: Any
) -> dict[str, Any]:
    """GET /api/health/events/et-repeat-check for one goat."""
    response = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": animal_id, **params},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def near_dates(rows: list[dict[str, Any]]) -> list[str]:
    return [str(row["date"]) for row in rows]


async def test_r2_the_spacing_warnings_stop_exactly_at_their_day_counts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R33, R38, R40 boundaries on the one-animal check (today pinned to 23
    Dec 2026). An ET record 6 days from an FMD dose warns, 7 days does not
    (either side); an FMD record warns of a clostridial dose 1 to 6 days
    after it, not 7, and never of one before it (the rule's refusal); a PPR
    or goat pox record warns of another live dose 1 to 27 days away, not 28
    and not the same day (one handling). Every answer is a warning: nothing
    here refuses."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 23))
    fmd_goat = await goat(client, headers, "FMD-10", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, fmd_goat, FMD, D(2026, 12, 10))
    for on, expected in (
        (D(2026, 12, 4), ["2026-12-10"]),
        (D(2026, 12, 3), []),
        (D(2026, 12, 16), ["2026-12-10"]),
        (D(2026, 12, 17), []),
    ):
        found = await et_check(
            client, headers, fmd_goat, on=on.isoformat(), schedule_template_name=ET
        )
        assert near_dates(found["fmd_doses_near"]) == expected, on
    et_goat = await goat(client, headers, "ET-10", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, et_goat, ET, D(2026, 12, 10))
    for on, expected in (
        (D(2026, 12, 4), ["2026-12-10"]),
        (D(2026, 12, 3), []),
        (D(2026, 12, 10), []),
        (D(2026, 12, 14), []),
    ):
        found = await et_check(
            client, headers, et_goat, on=on.isoformat(), schedule_template_name=FMD
        )
        assert near_dates(found["clostridial_doses_after"]) == expected, on
        assert found["gives_et"] is False
    live_goat = await goat(client, headers, "POX-24", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, live_goat, GOAT_POX, D(2026, 11, 24))
    for on, expected in (
        (D(2026, 12, 21), ["2026-11-24"]),
        (D(2026, 12, 22), []),
        (D(2026, 11, 24), []),
        (D(2026, 10, 28), ["2026-11-24"]),
        (D(2026, 10, 27), []),
    ):
        found = await et_check(
            client, headers, live_goat, on=on.isoformat(), schedule_template_name=PPR
        )
        assert near_dates(found["live_doses_near"]) == expected, on
        assert found["fmd_doses_near"] == [] and found["clostridial_doses_after"] == []


async def test_r2_the_one_animal_check_ignores_a_dose_day_it_would_not_store(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38 / R40 (repair plan F, design (d)): the one-animal check judges its
    spacing warnings on ``dosed_on`` only when the record route would keep it
    (after the record's date, at most DOSED_ON_MAX_LAG_DAYS (30) later, never
    in the future); any other dosed_on leaves the record's own date. Today is
    pinned to 23 Dec 2026. A goat with FMD on 8 Dec: an ET record dated 14 Dec
    (6 days: warned) given on 16 Dec (8 days: not warned); a dosed_on before
    the date or in the future reads as 14 Dec. A goat with FMD on 26 Oct: an
    ET record dated 1 Nov (6 days: warned) given on 3 Nov (8 days: not
    warned); one given 34 days later, past the lag, reads as 1 Nov."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 23))
    recent = await goat(client, headers, "LAG", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, recent, FMD, D(2026, 12, 8))
    base = {"on": "2026-12-14", "schedule_template_name": ET}
    found = await et_check(client, headers, recent, **base)
    assert near_dates(found["fmd_doses_near"]) == ["2026-12-08"]
    judged_later = await et_check(client, headers, recent, **base, dosed_on="2026-12-16")
    assert judged_later["fmd_doses_near"] == []
    for ignored in ("2026-12-13", "2026-12-24"):
        found = await et_check(client, headers, recent, **base, dosed_on=ignored)
        assert near_dates(found["fmd_doses_near"]) == ["2026-12-08"], ignored
    older = await goat(client, headers, "LAG-OLD", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, older, FMD, D(2026, 10, 26))
    early = {"on": "2026-11-01", "schedule_template_name": ET}
    found = await et_check(client, headers, older, **early)
    assert near_dates(found["fmd_doses_near"]) == ["2026-10-26"]
    found = await et_check(client, headers, older, **early, dosed_on="2026-11-03")
    assert found["fmd_doses_near"] == []
    found = await et_check(client, headers, older, **early, dosed_on="2026-12-05")
    assert near_dates(found["fmd_doses_near"]) == ["2026-10-26"], "past the lag: the record's date"


async def test_r2_a_dose_below_the_valid_window_never_makes_a_july_first_dose_a_second(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R39 with Q6 ('A kids keep their July-August PPR and goat pox'): the
    season reads only valid doses, as the course does. A kid born 5 Mar 2027
    given PPR at 2 months (5 May: below PPR's valid window, which opens 7
    days before 4 months) is asked PPR by the July 4-month round as a first
    dose, and the round holds nothing of hers for the season. A kid whose
    PPR on 29 Jun counts (inside the window, juvenile) has it credited
    there, and a second PPR on 12 Jul is held by the season."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    born = D(2027, 3, 5)
    early = await goat(client, headers, "EARLY-PPR", sex="F", born=born)
    counted = await goat(client, headers, "IN-WINDOW", sex="F", born=born)
    for kid in (early, counted):
        await et_course(farm_id, kid, born)
    await dose(farm_id, early, PPR, D(2027, 5, 5))
    await dose(farm_id, counted, PPR, D(2027, 6, 29))
    await sweep(monkeypatch, farm_id, D(2027, 7, 1))
    july = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 7, 1))
    assert july is not None and {early, counted} <= await targets(july)
    covered = await coverage(july)
    rows = await deferrals(july)
    assert asks(PPR, early, covered, rows), "a dose below the window is no dose"
    assert not [
        key
        for key, row in rows.items()
        if row.reason == DeferralReason.JUVENILE_SECOND_DOSE_SEASON.value
    ]
    assert (counted, PPR) in covered
    hrd.pin_routes(monkeypatch, D(2027, 7, 12))
    assert DeferralReason.JUVENILE_SECOND_DOSE_SEASON.value not in await deferral_reasons(
        client, headers, early, D(2027, 7, 12), PPR, task_id=july.id
    )
    assert DeferralReason.JUVENILE_SECOND_DOSE_SEASON.value in await deferral_reasons(
        client, headers, counted, D(2027, 7, 12), PPR
    )


async def test_r2_an_unnamed_vaccine_for_a_juvenile_primed_kid_in_july_is_held(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R39 (repair plan E: 'An unnamed vaccine is judged as any vaccine could
    be'), through the record route: a one-animal record of a vaccine the app
    cannot name, on 12 Jul 2027, for a male kid whose only PPR was juvenile is
    refused for the season, and saved when named as given anyway (a camp's
    dose). The same record for a kid with no PPR or goat pox is saved."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2027, 7, 12))
    primed = await goat(client, headers, "PRIMED", sex="M", born=D(2026, 12, 15))
    await et_course(farm_id, primed, D(2026, 12, 15))
    await dose(farm_id, primed, PPR, D(2027, 4, 15))
    unvaccinated = await goat(client, headers, "NONE-LIVE", sex="M", born=D(2026, 12, 15))
    await et_course(farm_id, unvaccinated, D(2026, 12, 15))
    body = {
        "scope": "animal",
        "type": "VACCINE",
        "product_name": "Camp multi vaccine",
        "disease_target": "Camp vaccine",
        "date": "2027-07-12",
    }
    refused = await client.post(
        "/api/health/events", json={**body, "animal_id": primed}, headers=headers
    )
    assert hrd.deferred_refusal(refused) == {
        primed: DeferralReason.JUVENILE_SECOND_DOSE_SEASON.value
    }, refused.text
    named = await client.post(
        "/api/health/events",
        json={**body, "animal_id": primed, "vaccine_deferral_given_ids": [primed]},
        headers=headers,
    )
    assert named.status_code == 201, named.text
    plain = await client.post(
        "/api/health/events", json={**body, "animal_id": unvaccinated}, headers=headers
    )
    assert plain.status_code == 201, plain.text


async def test_r2_a_kid_the_floor_keeps_off_the_may_round_is_asked_once_in_october(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R35 / R38 with R39 and REQ-17 ('never unasked'): a kid born 1 Oct
    2026 had its PPR young (10 Feb 2027, at 4 months) and its goat pox on
    10 Apr (an adult dose, 21 days before 1 May). Its 7-month date (1 May)
    is May's, but the both-vaccine floor keeps it off the May round; June to
    September issue no second-dose round and no list asks its PPR; October's
    round (the 10th) lists it inside the catch-up window, asks its second PPR
    once and credits its goat pox."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    born = D(2026, 10, 1)
    kid = await goat(client, headers, "MAY-FLOOR", sex="F", born=born)
    await et_course(farm_id, kid, born)
    await fmd_course(farm_id, kid, D(2027, 2, 10))
    await dose(farm_id, kid, PPR, D(2027, 2, 10))
    await dose(farm_id, kid, GOAT_POX, D(2027, 4, 10))
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 5, 1))
    assert kid not in await targets(may)
    for day in (D(2027, 6, 10), D(2027, 7, 1), D(2027, 8, 10), D(2027, 9, 1)):
        await sweep(monkeypatch, farm_id, day)
        assert await young_round(farm_id, SECOND_DOSE, JUVENILE, day) is None, day
        async with get_sessionmaker()() as db:
            open_ids = await open_round_task_ids(db, farm_id, [kid], "VACCINE")
        for task_id in open_ids:
            task = await hrd.task_of(task_id)
            assert not asks(PPR, kid, await coverage(task), await deferrals(task)) or (
                PPR not in (task.title_args or {}).get("components", [])
            ), (day, task.title)
    await sweep(monkeypatch, farm_id, D(2027, 10, 1))
    await sweep(monkeypatch, farm_id, D(2027, 10, 10))
    october = await young_round(farm_id, SECOND_DOSE, JUVENILE, D(2027, 10, 1))
    assert october is not None and kid in await targets(october)
    covered = await coverage(october)
    deferred = await deferrals(october)
    assert asks(PPR, kid, covered, deferred)
    assert not asks(GOAT_POX, kid, covered, deferred)
    async with get_sessionmaker()() as db:
        open_ids = await open_round_task_ids(db, farm_id, [kid], "VACCINE")
    asking: list[int] = []
    for task_id in open_ids:
        task = await hrd.task_of(task_id)
        if PPR in (task.title_args or {}).get("components", []) and asks(
            PPR, kid, await coverage(task), await deferrals(task)
        ):
            asking.append(task_id)
    assert asking == [october.id], asking
