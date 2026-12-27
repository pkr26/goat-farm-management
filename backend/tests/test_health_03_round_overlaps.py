"""health-03 remediation: overlapping rounds never cost an animal a dose.

Verification round 1 found that the "owed by another open round" rule left
an animal out of a whole round when another open round still asked it for
just one of the round's programmes:

* an open April ET booster round kept a kid out of the May ET + HS round, so
  nothing asked it for HS that year;
* an FMD herd round asking a kid for its FMD booster kept it out of the
  3-month round, delaying its PPR and Goat Pox;
* a dose recorded outside the open round (a department camp) kept the
  animal "owed" and held back its booster round.

A round now leaves an animal out only when every dose it would ask for is
asked elsewhere (or a course round still to be declared gives it), and
every recorded dose is credited to each other open round that lists the
animal, so an overlap that remains is reconciled by the evidence.

Business dates are frozen in the past (2025-2026) so health events can be
recorded through the API without postdating the farm's real date.

herd-vaccines-01-cadence re-baseline: the cadence's 1 May round asks ET only
and leaves a kid an open booster round asks to it, so the ET + HS round of
these cases is one the farm declares on 1 May (gated at HS's 4 months, no
programme of it left to the course), and the adult's PPR round is the
15 December one.
"""

from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HealthEvent, HealthRoundCoverage, Task

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import et_course
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_counts_for,
    round_coverage,
    round_target_ids,
    run_ensure,
)
from .test_hfu_02_independent import declare_round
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
from .type_helpers import Headers, JsonObject, json_int

HS = "Haemorrhagic Septicaemia (HS)"


async def new_farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


async def et_booster_round(farm_id: int, month: str) -> Task:
    (task,) = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == [ET] and task.title_args.get("month") == month
    ]
    return task


async def coverage_of(task_id: int) -> dict[tuple[int, str], int]:
    """(animal, component) -> the health event the coverage points at."""
    return {
        (row.animal_id, row.component): row.health_event_id for row in await round_coverage(task_id)
    }


async def record_for_animal(
    client: httpx.AsyncClient,
    headers: Headers,
    animal: JsonObject,
    component: str,
    on: date,
) -> httpx.Response:
    """A per-animal dose recorded outside any round (a department camp)."""
    return await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": json_int(animal["id"]),
            "type": "VACCINE",
            "disease_target": component,
            "schedule_template_name": component,
            "date": on.isoformat(),
        },
        headers=headers,
    )


async def kid_with_open_april_et_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[Headers, int, JsonObject, JsonObject, Task, Task]:
    """An 8-month kid with one valid ET dose (10 Mar 2026, booster due 4 Apr).

    The 1 Apr sweep puts it in the April ET booster round, which is left
    open; the 1 May sweep issues the ET + HS pre-monsoon round.
    (herd-vaccines-01-cadence: the 1 May sweep's round asks ET only and
    leaves the kid to the open April round; the farm declares the ET + HS
    round that day.)"""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "KID-8M", sex="M", born=date(2025, 9, 1))
    await seed_dose(farm_id, json_int(kid["id"]), ET, date(2026, 3, 10))

    freeze_business_date(monkeypatch, date(2026, 4, 1))
    await run_ensure(farm_id)
    april = await et_booster_round(farm_id, "April")
    assert await round_target_ids(april.id) == [kid["id"]]

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    (may,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert await round_target_ids(may.id) == [adult["id"]]
    et_hs = await declared_et_hs_round(farm_id)
    return headers, farm_id, adult, kid, april, et_hs


async def declared_et_hs_round(farm_id: int) -> Task:
    """An ET + HS round the farm declares on 1 May 2026 (no title key: its
    programmes come from its title)."""
    return await task_by_id(
        await declare_round(
            farm_id,
            title_key=None,
            title="ET + HS pre-monsoon round ({year})",
            snapshot_day=date(2026, 5, 1),
        )
    )


async def test_an_open_et_booster_round_does_not_cost_the_kid_its_hs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kid still owed ET by the open April booster round joins the May
    ET + HS round, which is the only round asking it for HS. Its ET dose,
    recorded through the ET + HS round, is its booster: the April round is
    credited by the same event and closes, and only HS is left to give."""
    headers, _farm_id, adult, kid, april, et_hs = await kid_with_open_april_et_booster(
        client, monkeypatch
    )
    kid_id = json_int(kid["id"])
    assert await round_target_ids(et_hs.id) == sorted([adult["id"], kid_id])
    # ET + HS asks the kid for both (the lone March dose is past its booster
    # date, so it is not credited).
    assert (kid_id, ET) not in await coverage_of(et_hs.id)

    recorded = await record_round_component(
        client, headers, et_hs.id, bucket="MALE_KIDS", component=ET, on=date(2026, 5, 2)
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = recorded.json()
    et_hs_coverage = await coverage_of(et_hs.id)
    assert et_hs_coverage[(kid_id, ET)] == event["id"]
    assert (kid_id, HS) not in et_hs_coverage
    # The same dose is the April round's booster: credited, pointing at the
    # real event, and the round (whose only target it was) is closed by it.
    assert await coverage_of(april.id) == {(kid_id, ET): event["id"]}
    closed = await task_by_id(april.id)
    assert closed.status == "DONE"
    assert closed.completed_by_id is None
    assert (await task_by_id(et_hs.id)).status == "PENDING"
    # The ET + HS round still asks the kid for HS (and the adult for both).
    assert await round_counts_for(et_hs.id) == (2, 0, 0, 3)


async def test_an_et_booster_recorded_in_its_own_round_is_credited_to_et_hs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other way round: the booster recorded through the April round
    also covers ET in the open ET + HS round, which keeps asking only HS."""
    headers, _farm_id, _adult, kid, april, et_hs = await kid_with_open_april_et_booster(
        client, monkeypatch
    )
    kid_id = json_int(kid["id"])
    recorded = await record_round_component(
        client, headers, april.id, bucket="MALE_KIDS", component=ET, on=date(2026, 5, 3)
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = recorded.json()
    assert (await task_by_id(april.id)).status == "DONE"
    et_hs_coverage = await coverage_of(et_hs.id)
    assert et_hs_coverage == {(kid_id, ET): event["id"]}
    # The ET + HS round's pen review no longer offers the kid for ET: it is
    # done, so nobody is asked to give it a third dose.
    again = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": et_hs.id,
            "round_component": ET,
        },
        headers=headers,
    )
    assert again.status_code == 400, again.text
    assert again.json()["detail"] == "No active animals match the given scope"
    still_hs = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": et_hs.id,
            "round_component": HS,
        },
        headers=headers,
    )
    assert still_hs.status_code == 200, still_hs.text
    assert still_hs.json()["target_animal_ids"] == [kid_id]


async def test_a_kid_boostered_by_the_fmd_herd_round_still_gets_ppr_and_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid (4 months on 15 Feb) had a valid department-camp FMD dose on
    1 Feb. On 1 Mar the March FMD round asks it for the FMD booster (the
    camp dose's booster date, 28 days on, has come), the 4-month round still takes it
    for PPR and Goat Pox (FMD credited from the camp dose), and the FMD
    booster round leaves it to the herd round, so FMD is asked once."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "KID-CAMP", sex="F", born=date(2025, 10, 15))
    kid_id = json_int(kid["id"])
    camp = await seed_dose(farm_id, kid_id, "FMD", date(2026, 2, 1))

    freeze_business_date(monkeypatch, date(2026, 3, 1))
    await run_ensure(farm_id)
    (march_fmd,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "March"
    ]
    assert await round_target_ids(march_fmd.id) == sorted([adult["id"], kid_id])
    assert (kid_id, "FMD") not in await coverage_of(march_fmd.id)
    (first,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ]
    assert await round_target_ids(first.id) == [kid_id]
    assert await coverage_of(first.id) == {(kid_id, "FMD"): camp}
    assert await round_counts_for(first.id) == (1, 0, 0, 2)
    for task in await young_stock_rounds(farm_id, BOOSTER):
        if components_of(task) == ["FMD"]:
            assert kid_id not in await round_target_ids(task.id)


async def test_a_camp_dose_recorded_outside_the_round_credits_it_and_frees_the_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kids in the December 4-month round. A department camp gives the
    buckling FMD on 2 Dec, recorded per animal with no task: the round counts
    it (so it no longer asks the buckling for FMD), and in January the
    buckling's FMD booster round takes it on its booster date instead of
    waiting for the December round. An adult's per-animal camp dose likewise
    covers it in an open herd round, which then closes by that evidence.
    (herd-vaccines-01-cadence re-baseline: that herd round is the
    15 December PPR round, so the adult's camp dose is on 15 December.)"""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    buckling = await make_kid(client, headers, "KID-M", sex="M", born=date(2025, 7, 26))
    doeling = await make_kid(client, headers, "KID-F", sex="F", born=date(2025, 7, 26))
    buckling_id = json_int(buckling["id"])
    # herd-round-deferrals-and-spacing re-baseline: their ET courses are on
    # record, so no kids' ET round asks their ET while the 4-month round asks
    # their FMD (the one deferral rule holds FMD 7 days after an ET ask).
    for kid in (buckling, doeling):
        await et_course(farm_id, json_int(kid["id"]), date(2025, 7, 26))

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    (first,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ]
    assert await round_target_ids(first.id) == sorted([buckling_id, doeling["id"]])
    assert await herd_rounds(farm_id, "ppr_vaccination_round") == []

    camp = await record_for_animal(client, headers, buckling, "FMD", date(2025, 12, 2))
    assert camp.status_code == 201, camp.text
    (camp_event,) = camp.json()
    assert await coverage_of(first.id) == {(buckling_id, "FMD"): camp_event["id"]}
    assert await round_counts_for(first.id) == (2, 0, 0, 5)

    freeze_business_date(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    (ppr,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert await round_target_ids(ppr.id) == [adult["id"]]
    adult_camp = await record_for_animal(client, headers, adult, "PPR", date(2025, 12, 15))
    assert adult_camp.status_code == 201, adult_camp.text
    (adult_event,) = adult_camp.json()
    assert await coverage_of(ppr.id) == {(adult["id"], "PPR"): adult_event["id"]}
    closed = await task_by_id(ppr.id)
    assert closed.status == "DONE"
    assert closed.completed_by_id is None

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    (fmd_booster,) = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == ["FMD"]
    ]
    assert await round_target_ids(fmd_booster.id) == [buckling_id]


async def test_an_old_dose_recorded_late_is_not_credited_as_a_current_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Crediting applies each round's own rule: an FMD dose dated eight months
    back (entered late) is no current FMD dose for the open March round, so
    the round keeps asking the adult for FMD."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    freeze_business_date(monkeypatch, date(2026, 3, 1))
    await run_ensure(farm_id)
    (march_fmd,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "March"
    ]
    late = await record_for_animal(client, headers, adult, "FMD", date(2025, 7, 1))
    assert late.status_code == 201, late.text
    assert await coverage_of(march_fmd.id) == {}
    assert (await task_by_id(march_fmd.id)).status == "PENDING"


async def test_two_pens_recorded_at_once_through_two_overlapping_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two kids, each owed ET by both the April booster round and the May
    ET + HS round. The buckling's pen is recorded through ET + HS while the
    doeling's is recorded through the April round, concurrently: both
    events lock the two rounds in the same order, so both succeed and each
    dose is credited to both rounds. (herd-vaccines-01-cadence re-baseline:
    the ET + HS round is the farm's own, declared on 1 May; the cadence's
    ET round leaves both kids to the open April round and, with nobody
    else to list, is not issued.)"""
    headers, farm_id = await new_farm(client)
    buckling = await make_kid(client, headers, "KID-M", sex="M", born=date(2025, 9, 1))
    doeling = await make_kid(client, headers, "KID-F", sex="F", born=date(2025, 9, 1))
    for kid in (buckling, doeling):
        await seed_dose(farm_id, json_int(kid["id"]), ET, date(2026, 3, 10))
    freeze_business_date(monkeypatch, date(2026, 4, 1))
    await run_ensure(farm_id)
    april = await et_booster_round(farm_id, "April")
    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "et_hs_premonsoon_round") == []
    et_hs = await declared_et_hs_round(farm_id)
    kid_ids = sorted([json_int(buckling["id"]), json_int(doeling["id"])])
    assert await round_target_ids(april.id) == kid_ids
    assert await round_target_ids(et_hs.id) == kid_ids

    async def post(task_id: int, bucket: str) -> httpx.Response:
        reviewed = await client.post(
            "/api/health/events/preview",
            json={"scope": "bucket", "bucket": bucket, "task_id": task_id, "round_component": ET},
            headers=headers,
        )
        assert reviewed.status_code == 200, reviewed.text
        return await client.post(
            "/api/health/events",
            json={
                "scope": "bucket",
                "bucket": bucket,
                "expected_animal_ids": reviewed.json()["target_animal_ids"],
                "type": "VACCINE",
                "disease_target": ET,
                "schedule_template_name": ET,
                "task_id": task_id,
                "date": date(2026, 5, 2).isoformat(),
            },
            headers=headers,
        )

    first, second = await asyncio.gather(post(et_hs.id, "MALE_KIDS"), post(april.id, "FEMALE_KIDS"))
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    for task_id in (april.id, et_hs.id):
        assert {animal for animal, component in await coverage_of(task_id) if component == ET} == (
            set(kid_ids)
        )
    assert (await task_by_id(april.id)).status == "DONE"
    async with get_sessionmaker()() as db:
        events = (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.farm_id == farm_id, HealthEvent.date == date(2026, 5, 2)
                )
            )
        ).all()
        assert len(events) == 2
        pointing = (
            await db.execute(
                select(HealthRoundCoverage.health_event_id).where(
                    HealthRoundCoverage.farm_id == farm_id,
                    HealthRoundCoverage.task_id.in_([april.id, et_hs.id]),
                )
            )
        ).scalars()
        assert set(pointing) == {row.id for row in events}
