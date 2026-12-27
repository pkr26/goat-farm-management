"""health-03 remediation round 3: a round leaves an animal to another round only safely.

Verification round 3 found that a kid a whole-herd round left to the
young-stock course could end up with no round asking it at all: the 1 Sep
PPR and FMD herd rounds left out an unvaccinated 7-month kid because the
3-month kids' round, declared next in the same sweep, would dose it; the
manager skipped that kids' round, the kid's 120-day catch-up had passed by
October, and the next PPR ask was a year away. (hfu-08 re-baseline,
register Q2: the catch-up is 240 days, so each kid below is born four months
earlier than before, to stay at the same catch-up edge.)

The same hole had other doors: a herd round leaving a kid to last month's
still-open kids' round or booster round, and a kids' round leaving a kid to
an older open kids' round of the same step, each skipped afterwards. The
rule is now one (services/young_stock.py, next_month_round_takes): a round
leaves an animal out for a dose another open round asks for, or that a
young-stock round still to be declared will give, only while next month's
young-stock round could still take the animal. An animal in the last month
of its catch-up is listed by every round that would ask for the dose, and
the dose recorded in one is credited to the others.

The whole-herd round panel also reports how many animals it leaves to the
kids' and booster rounds (young_stock_animals), so nobody doses them from a
shared pen.

Business dates are frozen in the past (2025) so health events can be
recorded through the API without postdating the farm's real date.

herd-vaccines-01-cadence re-baseline: there is no anniversary PPR round, so
the 1 Sep PPR herd round below is the farm's first PPR round
(ppr_first_round: these farms have had no 15 December round yet). Its cohort
is the PPR herd round's (the same age gate and course rule) less the goats
another open round still asks for PPR (first_round_clause): it comes after
the kids' rounds of the same sweep, so a kid one of them asks is left to it,
and if that ask ends, the next session's first round (the 1st or 15th) lists
the kid. The gap is one session, not the year the old rule guarded against.
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from app.models import Task

from .test_cadence import (
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_target_ids,
    run_ensure,
)
from .test_health_03_independent import new_farm, rounds_asking
from .test_young_stock_course import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    components_of,
    make_kid,
    record_round_component,
    seed_dose,
    task_by_id,
    young_stock_rounds,
)
from .type_helpers import Headers, json_int


async def course_round(farm_id: int, title_key: str, components: list[str], month: str) -> Task:
    rounds = [
        task
        for task in await young_stock_rounds(farm_id, title_key)
        if components_of(task) == components and task.title_args.get("month") == month
    ]
    assert len(rounds) == 1, [task.title for task in await young_stock_rounds(farm_id, title_key)]
    return rounds[0]


async def herd_round(farm_id: int, title_key: str, month: str | None = None) -> Task:
    rounds = [
        task
        for task in await herd_rounds(farm_id, title_key)
        if month is None or task.title_args.get("month") == month
    ]
    assert len(rounds) == 1, [task.title for task in rounds]
    return rounds[0]


async def skip(client: httpx.AsyncClient, headers: Headers, task_id: int) -> None:
    skipped = await client.post(
        f"/api/tasks/{task_id}/skip",
        json={"reason": "Overdue; the herd rounds cover it"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    assert (await task_by_id(task_id)).status == "SKIPPED"


async def test_a_herd_round_lists_a_kid_last_months_open_kids_round_asks_at_its_catch_up_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid 4 months on 10 Dec 2024 is in August's 4-month round (its window
    reaches back to 4 Dec) but past September's (4 Jan). On 1 Sep the
    August round is still open. The September FMD herd round must still
    list the kid: next month's round cannot take it, so if the August round
    is skipped (as it was, in September), nothing else would ask the kid for
    FMD until March."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid = json_int(
        (await make_kid(client, headers, "KID-DEC", sex="M", born=date(2024, 8, 10)))["id"]
    )
    # A department-camp PPR dose: only FMD and Goat Pox are still missing.
    await seed_dose(farm_id, kid, "PPR", date(2025, 4, 20))

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # in a worm-check month the kids' FMD, PPR and Goat Pox steps come from
    # the 10th.
    freeze_business_date(monkeypatch, date(2025, 8, 10))
    await run_ensure(farm_id)
    august = await course_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], "August")
    assert await round_target_ids(august.id) == [kid]

    freeze_business_date(monkeypatch, date(2025, 9, 1))
    await run_ensure(farm_id)
    september_fmd = await herd_round(farm_id, "fmd_vaccination_round", "September")
    assert await round_target_ids(september_fmd.id) == sorted([adult["id"], kid])

    await skip(client, headers, august.id)
    assert [task.id for task in await rounds_asking(farm_id, kid, "FMD", pending_only=True)] == [
        september_fmd.id
    ]


async def test_a_kids_round_lists_a_kid_an_older_open_kids_round_asks_at_its_catch_up_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ET is first given at 2 months (health-07). A kid 2 months on 20 Jan is
    in the August and September ET rounds' windows but not October's (3 Feb). The
    August round, never worked, is still open on 1 Sep: September's ET round
    must list the kid anyway, or skipping the August round would leave it
    with no ET ask until next May's ET + HS round, through its fattening
    months, when ET kills most."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    kid = json_int(
        (await make_kid(client, headers, "KID-NOV", sex="F", born=date(2024, 11, 20)))["id"]
    )
    # Its 4-month course is complete (FMD boosted), so only ET is still owed.
    for name in ("FMD", "PPR", "Goat Pox"):
        await seed_dose(farm_id, kid, name, date(2025, 7, 15))
    await seed_dose(farm_id, kid, "FMD", date(2025, 7, 30))

    freeze_business_date(monkeypatch, date(2025, 8, 1))
    await run_ensure(farm_id)
    august = await course_round(farm_id, FIRST_DOSE, [ET], "August")
    assert await round_target_ids(august.id) == [kid]

    freeze_business_date(monkeypatch, date(2025, 9, 1))
    await run_ensure(farm_id)
    september = await course_round(farm_id, FIRST_DOSE, [ET], "September")
    assert await round_target_ids(september.id) == [kid]

    await skip(client, headers, august.id)
    asking = await rounds_asking(farm_id, kid, ET, pending_only=True)
    assert [task.id for task in asking] == [september.id]

    # The dose recorded in September's round is the kid's first ET dose.
    recorded = await record_round_component(
        client, headers, september.id, bucket="FEMALE_KIDS", component=ET, on=date(2025, 9, 2)
    )
    assert recorded.status_code == 201, recorded.text
    assert (await task_by_id(september.id)).status == "DONE"


async def test_a_herd_round_lists_a_booster_last_months_booster_round_asks_at_its_catch_up_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid's lone FMD dose of 1 Jan puts its booster on 29 Jan (28 days):
    inside the August and September booster windows, not October's. On 1 Sep the
    August FMD booster round is still open. The September FMD herd round
    lists the kid (the October booster round could not take it back), so
    skipping the August round still leaves the booster asked; the booster
    recorded in the herd round satisfies every round that lists the kid."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid = json_int(
        (await make_kid(client, headers, "KID-AUG", sex="M", born=date(2024, 8, 15)))["id"]
    )
    # Its 4-month doses (live Goat Pox and PPR need no booster).
    for name in ("FMD", "PPR", "Goat Pox"):
        await seed_dose(farm_id, kid, name, date(2025, 1, 1))

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # in a worm-check month the kids' FMD, PPR and Goat Pox steps come from
    # the 10th.
    freeze_business_date(monkeypatch, date(2025, 8, 10))
    await run_ensure(farm_id)
    august = await course_round(farm_id, BOOSTER, ["FMD"], "August")
    assert await round_target_ids(august.id) == [kid]

    freeze_business_date(monkeypatch, date(2025, 9, 1))
    await run_ensure(farm_id)
    september_fmd = await herd_round(farm_id, "fmd_vaccination_round", "September")
    assert await round_target_ids(september_fmd.id) == sorted([adult["id"], kid])

    await skip(client, headers, august.id)
    asking = await rounds_asking(farm_id, kid, "FMD", pending_only=True)
    assert september_fmd.id in [task.id for task in asking]

    recorded = await record_round_component(
        client, headers, september_fmd.id, bucket="MALE_KIDS", component="FMD", on=date(2025, 9, 2)
    )
    assert recorded.status_code == 201, recorded.text
    assert await rounds_asking(farm_id, kid, "FMD", pending_only=True) == []


async def test_kids_excluded_from_the_kids_round_are_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both kids of the round-3 scenario are excluded from September's
    4-month round ("scouring, vaccinate when recovered"). The kid in its
    last catch-up month is still on the PPR and FMD herd pen lists; the
    younger one, which the herd rounds left to the course, is in October's
    round.

    herd-vaccines-01-cadence re-baseline: the farm's first PPR round of
    1 Sep leaves the older kid to the kids' round that asks him
    (first_round_clause); once he is excluded there, the 15 Sep session's
    first PPR round lists him (the younger one stays left to the course)."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    older = json_int(
        (await make_kid(client, headers, "KID-JAN", sex="M", born=date(2024, 9, 15)))["id"]
    )
    younger = json_int(
        (await make_kid(client, headers, "KID-AUG", sex="M", born=date(2025, 4, 20)))["id"]
    )

    freeze_business_date(monkeypatch, date(2025, 9, 1))
    await run_ensure(farm_id)
    september = await course_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], "September")
    assert await round_target_ids(september.id) == sorted([older, younger])
    ppr = await herd_round(farm_id, "ppr_first_round")
    fmd = await herd_round(farm_id, "fmd_vaccination_round", "September")
    assert await round_target_ids(fmd.id) == sorted([adult["id"], older])
    assert await round_target_ids(ppr.id) == [adult["id"]]

    excluded = await client.post(
        f"/api/health/rounds/{september.id}/exclusions",
        json={"animal_ids": [older, younger], "reason": "Scouring, vaccinate when recovered"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    asking = await rounds_asking(farm_id, older, "FMD", pending_only=True)
    assert [task.id for task in asking] == [fmd.id]
    assert await rounds_asking(farm_id, younger, "FMD", pending_only=True) == []
    # The next session's first PPR round asks the older kid; the younger one
    # is still left to the course.
    freeze_business_date(monkeypatch, date(2025, 9, 15))
    await run_ensure(farm_id)
    (second,) = [
        task
        for task in await herd_rounds(farm_id, "ppr_first_round")
        if task.title_args.get("session") == "2025-09-15"
    ]
    asking = await rounds_asking(farm_id, older, "PPR", pending_only=True)
    assert [task.id for task in asking] == [second.id]
    # The younger kid's PPR is owed from his exclusion (herd-round-deferrals:
    # the session's owed-dose round asks it, as before this cluster), never
    # by a first round.
    asking = await rounds_asking(farm_id, younger, "PPR", pending_only=True)
    assert [task.title_key for task in asking] == ["owed_vaccine_dose_session"]

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # in a worm-check month the kids' FMD, PPR and Goat Pox steps come from
    # the 10th.
    freeze_business_date(monkeypatch, date(2025, 10, 10))
    await run_ensure(farm_id)
    october = await course_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], "October")
    assert await round_target_ids(october.id) == [younger]


async def test_the_herd_round_panel_counts_the_animals_it_leaves_to_the_kids_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The September PPR round leaves out a 2-month kid (too young) and a
    kid 4 months on 20 Aug (October's 4-month round can still take it): the
    panel reports both as left to the kids' rounds, and neither as a
    possible addition. The kids' round itself reports nobody.

    herd-vaccines-01-cadence re-baseline: the farm's first PPR round also
    leaves the older kid to the kids' round that asks him (first_round_clause:
    not a possible addition either, and not counted as left to the course)."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    older = json_int(
        (await make_kid(client, headers, "KID-JAN", sex="M", born=date(2024, 9, 15)))["id"]
    )
    await make_kid(client, headers, "KID-AUG", sex="M", born=date(2025, 4, 20))
    await make_kid(client, headers, "KID-JUL", sex="F", born=date(2025, 7, 1))

    freeze_business_date(monkeypatch, date(2025, 9, 1))
    # The panel reads the farm's business date too.
    monkeypatch.setattr("app.api.health.today", lambda _timezone=None: date(2025, 9, 1))
    await run_ensure(farm_id)
    ppr = await herd_round(farm_id, "ppr_first_round")
    assert await round_target_ids(ppr.id) == [adult["id"]]
    assert older not in await round_target_ids(ppr.id)
    progress = await client.get(f"/api/health/rounds/{ppr.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert (body["young_stock_animals"], body["available_additions"]) == (2, 0)

    september = await course_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], "September")
    kids_round = await client.get(f"/api/health/rounds/{september.id}", headers=headers)
    assert kids_round.status_code == 200, kids_round.text
    assert kids_round.json()["young_stock_animals"] == 0
