"""health-03: farm-born kids' primary course and boosters on the duty board.

The seeded VaccineTemplates carry the primary course (health-07, register
H07-VALUES and Q6: ET at 2 months; FMD, PPR and Goat Pox at 4 months; FMD and ET
boosted 28 days after the first dose; PPR and Goat Pox, live vaccines, have no
booster). Before health-03 these ages fed only the read-only
per-animal schedule page: a farm-born kid got whatever whole-herd round came
next (FMD at 2 months, no booster; ET at about 10 months) and a purchased
animal's single quarantine FMD/ET dose was never boosted
(domain-osmanabadi-telangana-3).

The cadence sweep now issues monthly young-stock cohort rounds: a first-dose
round per first-dose age for the animals reaching it (no later than the 1st
plus 7 days, at most 120 days back), and one booster round per boosted
programme for the animals with exactly one valid dose whose booster date falls
in the same window. Whole-herd rounds leave out kids below a component's
first-dose age and animals the course is dosing that month.

Dates are fixed in the past so linked health events can be recorded against
the rounds (an event cannot postdate the real farm date).
"""

from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import HealthEvent, HealthRound, Task, VaccineTemplate
from app.services.health_rounds import ensure_round_snapshot
from app.services.young_stock import MONTH_NAMES
from app.utils import today

from .conftest import owner_with_farm
from .test_cadence import (
    FMD_TITLE_TEMPLATE,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_counts_for,
    round_coverage,
    round_target_ids,
    run_ensure,
    work_quarantine_protocol,
)
from .type_helpers import Headers, JsonObject, json_int, json_object

FIRST_DOSE = "young_stock_first_dose_round"
BOOSTER = "young_stock_booster_round"
ET = "Enterotoxaemia (ET)"


async def make_kid(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    sex: str,
    born: date,
) -> JsonObject:
    """A farm-born kid already in its grow-out pen (historical entry)."""
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "BORN",
            "current_bucket": "MALE_KIDS" if sex == "M" else "FEMALE_KIDS",
            "date_of_birth": born.isoformat(),
            "historical_import_reason": "Farm-born kid fixture",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def seed_dose(
    farm_id: int,
    animal_id: int,
    template_name: str,
    on: date,
    *,
    next_due: date | None = None,
) -> int:
    """A recorded, template-linked vaccine dose (camp, off-round or protocol)."""
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
        ).scalar_one()
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type="VACCINE",
            disease_target=template_name,
            schedule_template_name=template.name,
            schedule_template_id=template.id,
            next_due_date=next_due,
            next_due_authority="Farm vet" if next_due is not None else None,
        )
        db.add(event)
        await db.commit()
        return event.id


async def young_stock_rounds(farm_id: int, title_key: str) -> list[Task]:
    return await herd_rounds(farm_id, title_key)


def components_of(task: Task) -> list[str]:
    components = task.title_args["components"]
    assert isinstance(components, list)
    return [str(item) for item in components]


FOUR_MONTH = ["FMD", "PPR", "Goat Pox"]


async def first_dose_rounds(farm_id: int, components: list[str]) -> list[Task]:
    """The first-dose rounds of one course age (health-07: ET at 2 months,
    FMD, PPR and Goat Pox at 4), by the components they ask."""
    return [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == components
    ]


async def record_round_component(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    *,
    bucket: str,
    component: str,
    on: date,
    **extra: object,
) -> httpx.Response:
    """Close one component of a herd round for one pen, as the health form does.
    ``extra`` joins the record (health-fu-03: et_repeat_acknowledged).

    dated-repeats-and-young-stock-guards re-baseline: the review is read on
    the record's date (event_date), as the health form sends it, so the pen
    it records leaves out a goat the one deferral rule defers that day (a
    kid given an ET dose earlier that month: register Q6)."""
    reviewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
            "event_date": on.isoformat(),
        },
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
            "disease_target": component,
            "schedule_template_name": component,
            "task_id": task_id,
            "date": on.isoformat(),
            **extra,
        },
        headers=headers,
    )


async def task_by_id(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def farm_with_kids(
    client: httpx.AsyncClient, born: date, *, adult: bool = True, et_course: bool = False
) -> tuple[Headers, int, JsonObject, JsonObject]:
    """Two kids born ``born``; with ``et_course`` (herd-round-deferrals-and-
    spacing re-baseline) their ET course is on record (2 months and 28 days
    later), so no kids' ET round asks them while their 4-month FMD is under
    test (the one deferral rule holds FMD 7 days after an ET ask, CAL-FMD)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    if adult:
        await make_animal(client, headers, "ADULT-DOE")
    buckling = await make_kid(client, headers, "KID-M", sex="M", born=born)
    doeling = await make_kid(client, headers, "KID-F", sex="F", born=born)
    if et_course:
        for kid in (buckling, doeling):
            await seed_dose(farm_id, json_int(kid["id"]), ET, born + timedelta(days=60))
            await seed_dose(farm_id, json_int(kid["id"]), ET, born + timedelta(days=88))
    return headers, farm_id, buckling, doeling


async def test_first_dose_round_waits_for_the_cohort_window_then_targets_the_kids(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kids born 26 Jul reach 4 months on 26 Nov: not in the 1 Nov round
    (26 Nov is after 1 Nov + 7 days), in the 1 Dec round with the three
    4-month first doses. Their 2-month ET (due 26 Sep) is November's ET round
    (health-07). A second sweep that month creates nothing."""
    headers, farm_id, buckling, doeling = await farm_with_kids(client, date(2025, 7, 26))

    freeze_business_date(monkeypatch, date(2025, 11, 1))
    await run_ensure(farm_id)
    assert await first_dose_rounds(farm_id, FOUR_MONTH) == []
    (et_round,) = await first_dose_rounds(farm_id, [ET])
    assert et_round.title_args["age_months"] == 2
    assert await round_target_ids(et_round.id) == sorted([buckling["id"], doeling["id"]])

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    (first,) = await first_dose_rounds(farm_id, FOUR_MONTH)
    assert first.category == "VACCINE"
    assert first.status == "PENDING"
    assert first.due_date == date(2025, 12, 1)
    assert components_of(first) == ["FMD", "PPR", "Goat Pox"]
    assert first.title_args["age_months"] == 4
    assert first.title_args["month"] == "December"
    assert first.title_args["year"] == 2025
    assert first.title_args["due_date"] == "2025-12-01"
    # The English fallback is the en catalog's taskGen title byte for byte
    # (frontend/src/lib/task-title.young-stock.test.ts). It shares the kids'
    # pens with kids just under the age, so it names who to dose.
    assert first.title == (
        "Kids' first vaccinations at 4 months (December 2025): FMD, PPR, Goat Pox"
        " — listed kids only (younger kids get theirs in a later month's round)"
    )
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, first.id)
        assert round_ is not None
        assert round_.required_components == ["FMD", "PPR", "Goat Pox"]
    # Only the kids: the adult (no birth date) is the herd rounds' business.
    assert await round_target_ids(first.id) == sorted([buckling["id"], doeling["id"]])
    # herd-round-deferrals-and-spacing re-baseline: November's open ET round
    # still asks both kids' ET, so the one deferral rule defers their FMD here
    # (FMD 7 days after an ET dose or ask, register CAL-FMD): two of the six
    # units are deferred, owed at a 1st or 15th session.
    assert await round_counts_for(first.id) == (2, 0, 0, 4)
    # November's open ET round keeps the kids: December issues no second one.
    assert [components_of(task) for task in await young_stock_rounds(farm_id, FIRST_DOSE)] == [
        [ET],
        ["FMD", "PPR", "Goat Pox"],
    ]
    # The board serves the localization key with the English fallback title.
    tasks = await client.get("/api/tasks", headers=headers, params={"view": "overdue"})
    assert tasks.status_code == 200, tasks.text
    (served,) = [row for row in tasks.json()["overdue"] if row["id"] == first.id]
    assert served["title_key"] == FIRST_DOSE
    assert served["title_args"]["components"] == ["FMD", "PPR", "Goat Pox"]
    assert served["action_url"] == f"/health/new?task_id={first.id}"


async def test_one_component_per_pen_event_covers_only_that_component(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bucket-scoped PPR event in MALE_KIDS covers only PPR for the buckling;
    the round closes only once every kid has every first dose."""
    headers, farm_id, buckling, doeling = await farm_with_kids(
        client, date(2025, 7, 26), et_course=True
    )
    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    (first,) = await first_dose_rounds(farm_id, FOUR_MONTH)

    ppr = await record_round_component(
        client, headers, first.id, bucket="MALE_KIDS", component="PPR", on=date(2025, 12, 2)
    )
    assert ppr.status_code == 201, ppr.text
    assert [(row.animal_id, row.component) for row in await round_coverage(first.id)] == [
        (buckling["id"], "PPR")
    ]
    assert (await task_by_id(first.id)).status == "PENDING"

    # A programme outside the round is refused, never silently recorded.
    wrong = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": first.id,
            "round_component": ET,
        },
        headers=headers,
    )
    assert wrong.status_code == 422, wrong.text

    for bucket in ("MALE_KIDS", "FEMALE_KIDS"):
        for component in ("FMD", "PPR", "Goat Pox"):
            if (bucket, component) == ("MALE_KIDS", "PPR"):
                continue
            recorded = await record_round_component(
                client, headers, first.id, bucket=bucket, component=component, on=date(2025, 12, 2)
            )
            assert recorded.status_code == 201, (bucket, component, recorded.text)
    assert (await task_by_id(first.id)).status == "DONE"
    assert await round_counts_for(first.id) == (2, 0, 2, 0)
    assert {row.animal_id for row in await round_coverage(first.id)} == {
        buckling["id"],
        doeling["id"],
    }


async def test_booster_and_et_rounds_follow_the_first_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kids given ET at 2 months (26 Sep) and FMD, PPR and Goat Pox on 1 Dec
    have their ET booster due on 24 Oct and their FMD booster on 29 Dec (28
    days, health-07): the 1 Jan sweep issues one booster round per programme
    for exactly the kids still owing it. PPR and Goat Pox, live vaccines, have
    no booster. A kid already boosted is not asked again."""
    _headers, farm_id, buckling, doeling = await farm_with_kids(client, date(2025, 7, 26))
    for kid in (buckling, doeling):
        await seed_dose(farm_id, json_int(kid["id"]), ET, date(2025, 9, 26))
        for name in ("FMD", "PPR", "Goat Pox"):
            await seed_dose(farm_id, json_int(kid["id"]), name, date(2025, 12, 1))
    # The doeling already had her ET and FMD boosters.
    await seed_dose(farm_id, json_int(doeling["id"]), ET, date(2025, 10, 24))
    await seed_dose(farm_id, json_int(doeling["id"]), "FMD", date(2025, 12, 27))

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    boosters = {components_of(task)[0]: task for task in await young_stock_rounds(farm_id, BOOSTER)}
    assert set(boosters) == {"FMD", ET}
    for task in boosters.values():
        assert len(components_of(task)) == 1
        assert task.title_args["month"] == "January"
        assert task.title_args["year"] == 2026
    # The booster round is declared on the same 1st as the kids' round and
    # shares its pens: a kid that round doses has "had one" dose the next day
    # but is weeks from its booster, so the duty names the listed animals.
    # dated-repeats-and-young-stock-guards re-baseline (register KNOWN-GAP):
    # it is the 'booster and repeat round', which also lists dated repeats.
    assert boosters["FMD"].title == (
        "Booster and repeat round (January 2026): FMD — listed animals only "
        "(their second dose or a dated repeat is due; animals first dosed in the last few "
        "weeks are not due yet)"
    )
    assert await round_target_ids(boosters["FMD"].id) == [buckling["id"]]
    assert await round_target_ids(boosters[ET].id) == [buckling["id"]]
    # Every first dose is recorded, so no first-dose round.
    assert await young_stock_rounds(farm_id, FIRST_DOSE) == []

    await run_ensure(farm_id)
    assert len(await young_stock_rounds(farm_id, BOOSTER)) == 2
    assert await young_stock_rounds(farm_id, FIRST_DOSE) == []


async def test_first_dose_round_credits_doses_given_since_the_minimum_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A department-camp PPR dose given after the minimum age is credited;
    an FMD dose given at 3 months (more than 14 days below the 4-month
    minimum, health-07) is not a valid first dose, so the round still asks
    for FMD."""
    _headers, farm_id, buckling, doeling = await farm_with_kids(
        client, date(2025, 7, 26), et_course=True
    )
    await seed_dose(farm_id, json_int(buckling["id"]), "PPR", date(2025, 11, 27))
    await seed_dose(farm_id, json_int(buckling["id"]), "FMD", date(2025, 10, 26))

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    (first,) = await first_dose_rounds(farm_id, FOUR_MONTH)
    coverage = [(row.animal_id, row.component) for row in await round_coverage(first.id)]
    assert coverage == [(buckling["id"], "PPR")]
    assert await round_counts_for(first.id) == (2, 0, 0, 5)
    assert doeling["id"] in await round_target_ids(first.id)


async def test_purchased_animal_gets_the_booster_its_quarantine_fmd_dose_needs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The quarantine protocol gives one FMD dose on day 40 (19 Dec for a
    10 Nov batch), booster due 13 Jan. That is after 1 Jan + 7 days, so the
    January sweep leaves it; the February sweep puts the released animals in
    an FMD booster round, and no other round asks them for FMD."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 10, 1))
    batch_id = await purchase_batch(client, headers, date(2025, 11, 10))
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    assert protocol["quarantine_fmd_vaccine"]

    freeze_business_date(monkeypatch, date(2026, 1, 5))
    await run_ensure(farm_id)
    assert [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == ["FMD"]
    ] == []
    # herd-round-deferrals-and-spacing re-baseline: January's ET booster round
    # asks the released animals' ET booster; while it is open and asking, the
    # one deferral rule holds their FMD until 7 days after it (register
    # CAL-FMD). The crew gives that ET booster on 10 Jan (the round closes),
    # so the February FMD booster round asks every FMD dose.
    (et_booster,) = [
        task for task in await young_stock_rounds(farm_id, BOOSTER) if components_of(task) == [ET]
    ]
    for animal_id in await round_target_ids(et_booster.id):
        await seed_dose(farm_id, animal_id, ET, date(2026, 1, 10))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == et_booster.id)
            .values(status="DONE", completed_at=datetime(2026, 1, 10))
        )
        await db.commit()

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # in February, a worm-check month, the kids' FMD steps come from the 10th.
    freeze_business_date(monkeypatch, date(2026, 2, 10))
    await run_ensure(farm_id)
    (fmd_booster,) = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == ["FMD"]
    ]
    released = await round_target_ids(fmd_booster.id)
    assert len(released) == 3
    assert await round_counts_for(fmd_booster.id) == (3, 0, 0, 3)
    # No other open round claims these animals for FMD.
    async with get_sessionmaker()() as db:
        other_fmd = [
            task
            for task in await farm_tasks(farm_id, "VACCINE")
            if task.id != fmd_booster.id
            and task.status == "PENDING"
            and (round_ := await db.get(HealthRound, task.id)) is not None
            and "FMD" in round_.required_components
        ]
    for task in other_fmd:
        assert set(await round_target_ids(task.id)).isdisjoint(released), task.title


async def test_herd_rounds_exclude_kids_below_component_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 15 December Goat Pox round leaves out a 3-month kid (Goat Pox is
    first given at 4 months since health-07), and so does the PPR round.

    herd-vaccines-01-cadence re-baseline: the Goat Pox round moved from
    November to 15 December (so the kid is born 1 September, not 1 August,
    to be 3 months old on it), and the May round asks ET only, gated at ET's
    2 months: a 5-month kid with no ET dose and a kid under 4 months are
    both left to the course (next month's 2-month ET round could still take
    them), so May's 2-month ET round lists both and the herd round neither.
    Before, the ET + HS round's 4-month gate (HS) took the 5-month kid (ET
    as its first dose, plus HS) and left only the younger one to the
    course."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    adult = await make_animal(client, headers, "ADULT-1")
    young = await make_kid(client, headers, "KID-3M", sex="M", born=date(2025, 9, 1))

    freeze_business_date(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    (goat_pox,) = await herd_rounds(farm_id, "goat_pox_round")
    assert await round_target_ids(goat_pox.id) == [adult["id"]]
    (ppr,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert await round_target_ids(ppr.id) == [adult["id"]]
    assert young["id"] not in await round_target_ids(goat_pox.id)

    five_month = await make_kid(client, headers, "KID-5M", sex="F", born=date(2025, 12, 1))
    under_four = await make_kid(client, headers, "KID-UNDER-4M", sex="M", born=date(2026, 1, 10))
    freeze_business_date(monkeypatch, date(2026, 5, 4))
    await run_ensure(farm_id)
    (et_round,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert et_round.title_args["components"] == [ET]
    targets = await round_target_ids(et_round.id)
    assert adult["id"] in targets
    assert five_month["id"] not in targets
    assert under_four["id"] not in targets
    # Both kids get their first ET from May's 2-month ET round (the course
    # then asks the booster), so the herd round asks neither.
    (may_et,) = [
        task
        for task in await first_dose_rounds(farm_id, [ET])
        if task.title_args.get("month") == "May"
    ]
    assert five_month["id"] in await round_target_ids(may_et.id)
    assert under_four["id"] in await round_target_ids(may_et.id)


async def test_kids_the_course_is_dosing_are_not_asked_again_by_a_herd_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 1 Mar a kid that reached 4 months on 20 Feb is old enough for the
    March FMD round, but the young-stock course gives it FMD with PPR and Goat
    Pox that month: it is in the first-dose round and not in the FMD round."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    adult = await make_animal(client, headers, "ADULT-FMD")
    kid = await make_kid(client, headers, "KID-FEB", sex="M", born=date(2025, 10, 20))

    freeze_business_date(monkeypatch, date(2026, 3, 1))
    await run_ensure(farm_id)
    (march,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "March"
    ]
    assert await round_target_ids(march.id) == [adult["id"]]
    (first,) = await first_dose_rounds(farm_id, FOUR_MONTH)
    assert await round_target_ids(first.id) == [kid["id"]]


async def test_a_kid_due_its_et_booster_gets_it_in_the_premonsoon_round_with_hs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 7-month kid with a lone ET dose whose booster is due joins the May
    ET+HS round (ET as its booster, plus HS) and is left out of the ET booster
    round, so nobody is asked for ET twice."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    kid = await make_kid(client, headers, "KID-ET", sex="M", born=date(2025, 10, 1))
    await seed_dose(farm_id, json_int(kid["id"]), ET, date(2026, 4, 2))

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    (et_hs,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert await round_target_ids(et_hs.id) == [kid["id"]]
    assert [
        task for task in await young_stock_rounds(farm_id, BOOSTER) if components_of(task) == [ET]
    ] == []


async def test_vet_set_next_due_date_replaces_the_computed_booster_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A vet-set next-due date on the lone dose is authoritative (as on the
    schedule page): the computed booster date (8 Dec, 28 days) does not put
    the kid in December's FMD booster round, and the vet's date (10 May) puts
    it in the booster round of the month that takes it (June's: May's window
    ends on 8 May). Before hfu-03 no booster round ever listed it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    kid = await make_kid(client, headers, "KID-VET", sex="F", born=date(2025, 7, 1))
    for name in ("PPR", "Goat Pox"):
        await seed_dose(farm_id, json_int(kid["id"]), name, date(2025, 11, 10))
    await seed_dose(
        farm_id, json_int(kid["id"]), "FMD", date(2025, 11, 10), next_due=date(2026, 5, 10)
    )
    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    # No FMD booster round (PPR and Goat Pox have no booster since health-07).
    assert await fmd_booster_round(farm_id, "December", 2025) is None

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    assert await fmd_booster_round(farm_id, "May", 2026) is None
    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # June is a worm-check month, so the FMD booster round comes on the 10th.
    freeze_business_date(monkeypatch, date(2026, 6, 10))
    await run_ensure(farm_id)
    june = await fmd_booster_round(farm_id, "June", 2026)
    assert june is not None
    assert await round_target_ids(june.id) == [kid["id"]]
    assert await round_coverage(june.id) == []


# ---------------------------------------------------------------------------
# hfu-03: the vet's next-due date on a lone dose is its booster date
# ---------------------------------------------------------------------------
async def fmd_booster_round(farm_id: int, month: str, year: int) -> Task | None:
    rounds = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == ["FMD"]
        and task.title_args.get("month") == month
        and task.title_args.get("year") == year
    ]
    assert len(rounds) <= 1, [task.title for task in rounds]
    return rounds[0] if rounds else None


async def kid_with_lone_fmd_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    born: date,
    dosed: date,
    vet_next_due: date | None,
) -> int:
    """A kid with its 4-month PPR and Goat Pox doses and one valid FMD dose.

    herd-round-deferrals-and-spacing re-baseline: and her ET course (2
    months and 28 days later), so no kids' ET round asks her ET in her FMD
    booster's month: the one deferral rule would hold the FMD booster until
    7 days after that ET (register CAL-FMD), which is not under test."""
    farm_id = int(headers["X-Farm-Id"])
    kid = json_int((await make_kid(client, headers, tag, sex="F", born=born))["id"])
    for name in ("PPR", "Goat Pox"):
        await seed_dose(farm_id, kid, name, dosed)
    await seed_dose(farm_id, kid, "FMD", dosed, next_due=vet_next_due)
    await seed_dose(farm_id, kid, ET, born + timedelta(days=60))
    await seed_dose(farm_id, kid, ET, born + timedelta(days=88))
    return kid


async def declare_herd_fmd_round(farm_id: int, snapshot_day: date) -> int:
    """A PENDING whole-herd FMD round snapshotted on ``snapshot_day``, by the
    same rule the cadence sweep applies (round_cohort_for_task)."""
    month = MONTH_NAMES[snapshot_day.month - 1]
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=FMD_TITLE_TEMPLATE.format(month=month, year=snapshot_day.year),
            title_key="fmd_vaccination_round",
            title_args={
                "year": snapshot_day.year,
                "month": month,
                "due_date": snapshot_day.isoformat(),
            },
            due_date=snapshot_day,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=snapshot_day)
        await db.commit()
        return task.id


async def test_a_vet_dated_lone_fmd_dose_joins_the_booster_round_of_the_vets_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid's first FMD dose on 5 Nov 2026 carries the vet's next-due date
    of 3 Dec. The booster rounds take the vet's date in place of the
    computed one: not November's round (its window ends on 8 Nov), but
    December's. Before hfu-03 no booster round listed a vet-dated lone dose,
    and the herd rounds credited it until the vet's date, so the first ask
    was the March 2027 FMD herd round. Lone doses without a vet date keep
    their computed date (28 days, health-07): 5 Oct (booster 2 Nov) in
    November's round, 5 Nov (booster 3 Dec) in December's."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    october = await kid_with_lone_fmd_dose(
        client,
        headers,
        "KID-OCT",
        born=date(2026, 6, 1),
        dosed=date(2026, 10, 5),
        vet_next_due=None,
    )
    vet = await kid_with_lone_fmd_dose(
        client,
        headers,
        "KID-VET-3DEC",
        born=date(2026, 7, 1),
        dosed=date(2026, 11, 5),
        vet_next_due=date(2026, 12, 3),
    )
    plain = await kid_with_lone_fmd_dose(
        client,
        headers,
        "KID-PLAIN",
        born=date(2026, 7, 1),
        dosed=date(2026, 11, 5),
        vet_next_due=None,
    )

    freeze_business_date(monkeypatch, date(2026, 11, 6))
    await run_ensure(farm_id)
    november = await fmd_booster_round(farm_id, "November", 2026)
    assert november is not None
    assert await round_target_ids(november.id) == [october]

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, "December", 2026)
    assert december is not None
    # The October kid stays with November's open round (January's could
    # still take it, were that round skipped).
    assert await round_target_ids(december.id) == sorted([vet, plain])
    # Asked, never credited by the lone dose: the vet's date is two days off.
    assert await round_coverage(december.id) == []


async def test_a_vet_date_past_the_windows_lead_waits_for_the_next_months_booster_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The vet's next-due date of 20 Dec falls after December's window
    (the 1st plus 7 days, 8 Dec), so December's FMD booster round leaves the
    kid out and January 2027's lists it. Before hfu-03 neither did."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    vet = await kid_with_lone_fmd_dose(
        client,
        headers,
        "KID-VET-20DEC",
        born=date(2026, 7, 1),
        dosed=date(2026, 11, 5),
        vet_next_due=date(2026, 12, 20),
    )
    plain = await kid_with_lone_fmd_dose(
        client,
        headers,
        "KID-PLAIN",
        born=date(2026, 7, 1),
        dosed=date(2026, 11, 5),
        vet_next_due=None,
    )

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, "December", 2026)
    assert december is not None
    assert await round_target_ids(december.id) == [plain]

    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    january = await fmd_booster_round(farm_id, "January", 2027)
    assert january is not None
    # The plain kid stays with December's open round.
    assert await round_target_ids(january.id) == [vet]
    assert await round_coverage(january.id) == []


async def test_a_herd_fmd_round_leaves_a_vet_dated_booster_only_while_next_months_round_takes_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 1 Dec 2026 December's FMD booster round asks two vet-dated lone
    doses: the vet's date of 3 Dec, and one of 20 Apr at the end of its
    240-day catch-up (hfu-08, register Q6; January's window opens on 6 May).
    An FMD herd round snapshotted that day leaves out the 3-Dec kid, which
    January's booster round could still take, and lists the other, which
    nothing else would ask if December's round were skipped. Skipping
    December's round then puts the 3-Dec kid in January's."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    adult = json_int((await make_animal(client, headers, "ADULT-FMD"))["id"])
    vet = await kid_with_lone_fmd_dose(
        client,
        headers,
        "KID-VET-3DEC",
        born=date(2026, 7, 1),
        dosed=date(2026, 11, 5),
        vet_next_due=date(2026, 12, 3),
    )
    catch_up_end = await kid_with_lone_fmd_dose(
        client,
        headers,
        "KID-VET-20APR",
        born=date(2025, 11, 1),
        dosed=date(2026, 3, 20),
        vet_next_due=date(2026, 4, 20),
    )

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, "December", 2026)
    assert december is not None
    assert await round_target_ids(december.id) == sorted([vet, catch_up_end])

    herd = await declare_herd_fmd_round(farm_id, date(2026, 12, 1))
    assert await round_target_ids(herd) == sorted([adult, catch_up_end])
    # The 20-Apr kid's vet date has passed: the herd round asks it too.
    assert await round_coverage(herd) == []

    skipped = await client.post(
        f"/api/tasks/{december.id}/skip",
        json={"reason": "Vaccine out of stock this month"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    january = await fmd_booster_round(farm_id, "January", 2027)
    assert january is not None
    assert await round_target_ids(january.id) == [vet]


async def test_kidding_feeds_the_course_end_to_end(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kids recorded through the kidding form (born ~150 days ago) are in the
    current month's 4-month first-dose round."""
    from .test_kidding_husbandry import confirmed_pregnancy, post_kidding

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    real_today = today()
    kidding_day = real_today - timedelta(days=150)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="YS-DOE", bred_days_ago=300)
    born = await post_kidding(
        client,
        headers,
        json_int(br["id"]),
        kidding_day.isoformat(),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert born.status_code == 201, born.text
    kid_ids = sorted(json_int(row["animal_id"]) for row in born.json()["kids"])

    freeze_business_date(monkeypatch, real_today.replace(day=1))
    await run_ensure(farm_id)
    four_month = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ]
    assert len(four_month) == 1
    assert await round_target_ids(four_month[0].id) == kid_ids
