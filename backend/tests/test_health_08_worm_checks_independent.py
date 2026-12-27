"""health-08-worm-checks, independent tester (verification round 1).

Tries to break the cluster against the owner's research register of 18
December 2026 (Q8, CAL-DEWORMING, H08-GAP, CAL-FAMACHA, CAL-ECTOPARASITE, Q1,
LITTER-CHECKS):

* A year of sweeps gives each worm check (1 February for the five pre-kidding
  pens; 1 June, 1 August and 1 October for every pen) and each
  external-parasite check (1 February, 1 October) exactly once, in its own
  month, and the kid-pen count only where the 75-day rule asks for it.
* A check skipped or done is never issued again; a check whose pens fill only
  later in the month comes that day, never in a later month.
* Worm checks list goats from exactly 2 months and credit no earlier drench,
  however recent or however far its next-due date reaches.
* The kid-pen count's 75-day boundary, a skipped count, and a count that
  itself listed the kid pens.
* FAMACHA every 14 days across the season boundaries (October to November,
  May to June) and around the pre-kidding check; a skipped round still
  stands for its fortnight.
* The drench-vaccine warning: the 7-day boundary in both orders, the nearest
  record and a tie, voided records, macrocyclic lactones, the clostridial
  exemption, HS and CCPP, tenancy, permissions, and never a block.
"""

from __future__ import annotations

import asyncio
import calendar
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from itertools import pairwise

import asyncpg
import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    MAX_TASK_TITLE_LENGTH,
    Animal,
    HealthEvent,
    HealthRoundCoverage,
    Task,
    TaskStatus,
    VaccineTemplate,
)
from app.services.cadence import (
    ECTOPARASITE_CHECK_ROUND_KEY,
    FAMACHA_DOE_PENS_ROUND_KEY,
    FAMACHA_ROUND_KEY,
    FAMACHA_WET_SEASON_ROUND_KEY,
    _famacha_title,
)
from app.services.health import template_names_for_task
from app.services.health_rounds import (
    KID_PEN_WORM_COUNT_KEY,
    PREKIDDING_WORM_CHECK_KEY,
    WORM_CHECK_ROUND_KEY,
    ensure_round_snapshot,
)

from .conftest import ADMIN_URL, BACKEND_DIR, TEST_DB, database_direct_url, owner_with_farm
from .test_animals_extended import worker_headers
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
    seed_history_task,
)
from .test_clinical_signoff_doc import FIELD_WORKFLOWS, squash
from .test_hfu_02_release_rounds import batch_animals
from .test_hfu_13_release_catch_up import FarmCalendar, release_batch
from .test_young_stock_course import seed_dose
from .type_helpers import Headers, json_int, json_object, json_objects

MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
WORM_CHECK_KEYS = (WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY)


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------
@pytest.fixture(name="clock")
def pinned_clock(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
    """Pin ``today`` in every loaded app module (``client`` builds the app):
    the sweep, the round snapshots and the record routes all read this day."""
    del client
    import app.utils as app_utils

    real_today = app_utils.today
    pinned = FarmCalendar(date(2027, 1, 1))
    for name, module in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if getattr(module, "today", None) is real_today:
            monkeypatch.setattr(module, "today", pinned.today)
    return pinned


async def stocked_farm(
    client: httpx.AsyncClient, since: date, *, email: str = "owner@farm.in"
) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email=email)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, since)
    return headers, farm_id


async def goat(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    bucket: str,
    *,
    sex: str = "F",
    born: date | None = None,
    estimated: date | None = None,
) -> int:
    """An ACTIVE animal in ``bucket`` with these birth dates (set directly:
    some pens are workflow pens, and the scenarios lie after the real today)."""
    animal_id = json_int((await make_animal(client, headers, tag, sex=sex))["id"])
    await place(animal_id, bucket, born=born, estimated=estimated)
    return animal_id


async def place(
    animal_id: int, bucket: str, *, born: date | None = None, estimated: date | None = None
) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(current_bucket=bucket, date_of_birth=born, estimated_dob=estimated)
        )
        await db.commit()


async def move(animal_id: int, bucket: str) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == animal_id).values(current_bucket=bucket))
        await db.commit()


async def sweep(farm_id: int, clock: FarmCalendar, *days: date) -> None:
    for day in days:
        clock.day = day
        await run_ensure(farm_id)


def days_from(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


async def set_status(task_id: int, status: str) -> None:
    async with get_sessionmaker()() as db:
        values: dict[str, object] = {"status": status}
        if status == TaskStatus.SKIPPED.value:
            values["skipped_at"] = datetime(2027, 1, 1)
            values["skip_reason"] = "Owner skipped it (test)"
        if status == TaskStatus.DONE.value:
            values["completed_at"] = datetime(2027, 1, 1)
        await db.execute(update(Task).where(Task.id == task_id).values(**values))
        await db.commit()


async def record(
    farm_id: int,
    animal_id: int,
    on: date,
    *,
    event_type: str = "DEWORMING",
    template: str | None = "Deworming",
    product: str | None = "Fenbendazole",
    target: str | None = None,
    next_due: date | None = None,
    voided: bool = False,
) -> int:
    """A stored health record of one goat (an off-round dose or treatment)."""
    async with get_sessionmaker()() as db:
        template_id = None
        if template is not None:
            template_id = (
                await db.execute(select(VaccineTemplate.id).where(VaccineTemplate.name == template))
            ).scalar_one()
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type=event_type,
            product_name=product,
            disease_target=target if target is not None else template,
            schedule_template_name=template,
            schedule_template_id=template_id,
            next_due_date=next_due,
            next_due_authority="Dr. Rao (vet)" if next_due is not None else None,
            voided_at=datetime(on.year, on.month, on.day, 12) if voided else None,
            void_reason="Recorded on the wrong goat" if voided else None,
        )
        db.add(event)
        await db.commit()
        return event.id


async def covered(task_id: int) -> set[int]:
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(
                    select(HealthRoundCoverage.animal_id).where(
                        HealthRoundCoverage.task_id == task_id
                    )
                )
            ).scalars()
        )


async def herd_check(farm_id: int, title_key: str, month: str) -> Task:
    rounds = [
        task for task in await herd_rounds(farm_id, title_key) if task.title_args["month"] == month
    ]
    assert len(rounds) == 1, [(task.title, task.title_args) for task in rounds]
    return rounds[0]


async def snapshot_round(
    farm_id: int, due: date, *, title: str, category: str, title_key: str | None = None
) -> int:
    """A PENDING herd round due on ``due``, snapshotted as of ``due``."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_key=title_key,
            title_args=(
                {"month": MONTHS[due.month - 1], "year": due.year, "due_date": due.isoformat()}
                if title_key
                else {}
            ),
            due_date=due,
            category=category,
            status=TaskStatus.PENDING.value,
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=due)
        await db.commit()
        return task.id


async def pen_review(
    client: httpx.AsyncClient,
    headers: Headers,
    *,
    task_id: int,
    bucket: str,
    component: str,
    on: date,
) -> dict[str, object]:
    resp = await client.post(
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
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def gaps_of(body: dict[str, object]) -> dict[int, tuple[str, str, object]]:
    return {
        json_int(row["animal_id"]): (str(row["date"]), str(row["kind"]), row.get("name"))
        for row in json_objects(body.get("drench_vaccine_gaps", []))
    }


async def gap_check(
    client: httpx.AsyncClient, headers: Headers, **params: str
) -> tuple[int, dict[str, object]]:
    resp = await client.get("/api/health/events/drench-gap-check", params=params, headers=headers)
    return resp.status_code, json_object(resp.json())


# ---------------------------------------------------------------------------
# The calendar over a whole year (Q8, CAL-DEWORMING, CAL-ECTOPARASITE)
# ---------------------------------------------------------------------------
async def test_a_year_of_sweeps_issues_every_check_once_in_its_own_month(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Sweeps on the 1st, 2nd, 3rd, 10th, 15th, 20th, 28th and last day of
    every month of 2027: four worm checks (February's five pens, then June,
    August and October for every pen), each due on the 1st and issued once;
    two external-parasite checks (1 February, 1 October); no worm check in
    January or any other month; never the old 182-day spray round. The
    kid-pen count comes on 15 January (never counted) and 15 May (the
    1 February check is 103 days old), and nowhere else: February's, June's
    and August's checks count the kid pens."""
    headers, farm_id = await stocked_farm(client, date(2026, 12, 1))
    adult = await goat(client, headers, "YR-ADULT", "FOUNDATION")
    buck = await goat(client, headers, "YR-BUCK", "BREEDING", sex="M")
    late = await goat(client, headers, "YR-LATE", "PREGNANCY_LATE")
    kid = await goat(client, headers, "YR-KID", "FEMALE_KIDS", born=date(2026, 9, 1))
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    days: list[date] = []
    for month in range(1, 13):
        last_day = calendar.monthrange(2027, month)[1]
        for day in sorted({1, 2, 3, 10, 15, 20, 28, last_day}):
            days.append(date(2027, month, day))
    await sweep(farm_id, clock, *days)

    tasks = await farm_tasks(farm_id)
    checks = sorted(
        (
            (task.due_date, task.title_key, task.title_args.get("month"))
            for task in tasks
            if task.category == "DEWORMING"
            and task.animal_id is None
            and task.purchase_batch_id is None
            and task.title_key in WORM_CHECK_KEYS
        ),
        key=lambda row: row[0],
    )
    assert checks == [
        (date(2027, 2, 1), PREKIDDING_WORM_CHECK_KEY, "February"),
        (date(2027, 6, 1), WORM_CHECK_ROUND_KEY, "June"),
        (date(2027, 8, 1), WORM_CHECK_ROUND_KEY, "August"),
        (date(2027, 10, 1), WORM_CHECK_ROUND_KEY, "October"),
    ]
    february = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    assert february.title.startswith("Pre-kidding worm check (February 2027)")
    assert set(await round_target_ids(february.id)) == {late, kid}
    for month_name in ("June", "August", "October"):
        check = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, month_name)
        assert check.title.startswith(f"Worm check ({month_name} 2027)")
        assert set(await round_target_ids(check.id)) == {adult, buck, late, kid}

    spraying = sorted(
        (task.due_date, task.title_key, task.title_args.get("month"))
        for task in tasks
        if task.category == "SPRAYING"
    )
    assert spraying == [
        (date(2027, 2, 1), ECTOPARASITE_CHECK_ROUND_KEY, "February"),
        (date(2027, 10, 1), ECTOPARASITE_CHECK_ROUND_KEY, "October"),
    ]
    assert not [task for task in tasks if task.title_key == "ectoparasite_spray_round"]

    counts = sorted(task.due_date for task in await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY))
    assert counts == [date(2027, 1, 15), date(2027, 5, 15)]


async def test_a_skipped_or_done_check_is_not_issued_again_that_month(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "SK-LATE", "PREGNANCY_LATE")
    await goat(client, headers, "SK-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    await sweep(farm_id, clock, date(2027, 2, 1))
    pre_kidding = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    (external,) = await farm_tasks(farm_id, "SPRAYING")
    await set_status(pre_kidding.id, TaskStatus.SKIPPED.value)
    await set_status(external.id, TaskStatus.DONE.value)
    await sweep(farm_id, clock, date(2027, 2, 2), date(2027, 2, 14), date(2027, 2, 28))
    assert len(await herd_rounds(farm_id, PREKIDDING_WORM_CHECK_KEY)) == 1
    assert len(await farm_tasks(farm_id, "SPRAYING")) == 1

    # The October check, done on the 1st, is not issued again on the 31st.
    await sweep(farm_id, clock, date(2027, 10, 1))
    october = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "October")
    await set_status(october.id, TaskStatus.DONE.value)
    await sweep(farm_id, clock, date(2027, 10, 2), date(2027, 10, 31))
    assert [
        task.title_args["month"] for task in await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY)
    ] == ["October"]
    assert len(await farm_tasks(farm_id, "SPRAYING")) == 2


async def test_a_check_comes_the_day_its_pens_fill_but_never_in_a_later_month(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """On 1 February the farm has no goat in the five pre-kidding pens, so
    there is no one to list: no check yet. A doe moved into the late-pregnant
    pen on 20 February brings the check that day, listing her. A second farm
    whose doe moves in on 1 March never gets February's check."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "FILL-ADULT", "FOUNDATION")
    doe = await goat(client, headers, "FILL-DOE", "PREGNANCY_EARLY")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    await sweep(farm_id, clock, date(2027, 2, 1), date(2027, 2, 10))
    assert await herd_rounds(farm_id, PREKIDDING_WORM_CHECK_KEY) == []
    await move(doe, "PREGNANCY_LATE")
    await sweep(farm_id, clock, date(2027, 2, 20))
    check = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    assert check.due_date == date(2027, 2, 20)
    assert await round_target_ids(check.id) == [doe]

    other_headers, other_farm = await stocked_farm(
        client, date(2027, 1, 1), email="late-fill@farm.in"
    )
    await goat(client, other_headers, "LATE-ADULT", "FOUNDATION")
    late_doe = await goat(client, other_headers, "LATE-DOE", "PREGNANCY_EARLY")
    await age_animal_introduction(other_farm, date(2027, 1, 1))
    await sweep(other_farm, clock, date(2027, 2, 1))
    await move(late_doe, "PREGNANCY_LATE")
    await sweep(other_farm, clock, date(2027, 3, 1), date(2027, 3, 15))
    assert await herd_rounds(other_farm, PREKIDDING_WORM_CHECK_KEY) == []


async def test_a_farm_whose_first_goats_come_in_october_gets_only_octobers_checks(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    first = await goat(client, headers, "OCT-1", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 10, 20))
    await sweep(farm_id, clock, date(2027, 10, 20))
    check = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "October")
    assert check.due_date == date(2027, 10, 20)
    assert await round_target_ids(check.id) == [first]
    assert [
        task.title_args["month"] for task in await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY)
    ] == ["October"]
    assert await herd_rounds(farm_id, PREKIDDING_WORM_CHECK_KEY) == []
    spraying = await farm_tasks(farm_id, "SPRAYING")
    assert [(task.title_key, task.due_date) for task in spraying] == [
        (ECTOPARASITE_CHECK_ROUND_KEY, date(2027, 10, 20))
    ]


async def test_a_worm_check_lists_goats_from_exactly_2_months(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 5, 1))
    two_months = await goat(client, headers, "AGE-2M", "MALE_KIDS", sex="M", born=date(2027, 6, 1))
    a_day_short = await goat(
        client, headers, "AGE-2M-1D", "MALE_KIDS", sex="M", born=date(2027, 6, 2)
    )
    estimated_young = await goat(
        client, headers, "AGE-EST", "FEMALE_KIDS", estimated=date(2027, 6, 15)
    )
    estimated_old = await goat(
        client, headers, "AGE-EST-OLD", "FEMALE_KIDS", estimated=date(2027, 5, 1)
    )
    unknown = await goat(client, headers, "AGE-NONE", "RESTING")
    await age_animal_introduction(farm_id, date(2027, 5, 1))
    await sweep(farm_id, clock, date(2027, 8, 1))
    check = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    listed = set(await round_target_ids(check.id))
    assert {two_months, estimated_old, unknown} <= listed
    assert not {a_day_short, estimated_young} & listed


# ---------------------------------------------------------------------------
# No credit for an earlier drench (Q1); a drench given while open counts
# ---------------------------------------------------------------------------
async def test_no_worm_check_credits_an_earlier_drench_however_recent(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """A drench the day before, one with a vet's next-due date months ahead,
    and one 3 months back (the old 'fraction' window) are all asked again:
    every listed goat is scored. A drench recorded on the goat's own record
    while the check is open covers it there; a vaccine does not."""
    headers, farm_id = await stocked_farm(client, date(2027, 4, 1))
    yesterday = await goat(client, headers, "CR-YDAY", "FOUNDATION")
    dated = await goat(client, headers, "CR-DATED", "BREEDING")
    window = await goat(client, headers, "CR-WINDOW", "RESTING")
    later = await goat(client, headers, "CR-LATER", "FOUNDATION")
    vaccinated = await goat(client, headers, "CR-VACC", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 4, 1))
    await record(farm_id, yesterday, date(2027, 5, 31))
    await record(farm_id, dated, date(2027, 5, 25), next_due=date(2027, 11, 25))
    await record(farm_id, window, date(2027, 3, 2))
    await sweep(farm_id, clock, date(2027, 6, 1))
    june = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "June")
    assert {yesterday, dated, window, later, vaccinated} <= set(await round_target_ids(june.id))
    assert await covered(june.id) == set()

    clock.day = date(2027, 6, 3)
    drenched = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": later,
            "type": "DEWORMING",
            "product_name": "Fenbendazole",
            "schedule_template_name": "Deworming",
            "date": "2027-06-03",
        },
        headers=headers,
    )
    assert drenched.status_code == 201, drenched.text
    ppr = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": vaccinated,
            "type": "VACCINE",
            "product_name": "Raksha PPR",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "date": "2027-06-03",
        },
        headers=headers,
    )
    assert ppr.status_code == 201, ppr.text
    assert await covered(june.id) == {later}


async def test_the_pre_kidding_check_and_the_kid_pen_count_credit_no_earlier_drench(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    doe = await goat(client, headers, "CR2-DOE", "PREGNANCY_LATE")
    kid = await goat(client, headers, "CR2-KID", "MALE_KIDS", sex="M", born=date(2026, 10, 1))
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    await record(farm_id, doe, date(2027, 1, 30), next_due=date(2027, 7, 30))
    await record(farm_id, kid, date(2027, 1, 14), next_due=date(2027, 4, 14))
    await sweep(farm_id, clock, date(2027, 1, 15))
    (count,) = await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY)
    assert await round_target_ids(count.id) == [kid]
    assert await covered(count.id) == set()
    await sweep(farm_id, clock, date(2027, 2, 1))
    february = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    assert set(await round_target_ids(february.id)) == {doe, kid}
    assert await covered(february.id) == set()


async def test_a_goat_moved_into_a_pre_kidding_pen_after_the_snapshot_can_join_it(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The round panel offers the goats the rule would list today: a doe moved
    into the late-pregnant pen after 1 February, never one moved between two
    pens the check does not list."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "ADD-LATE", "PREGNANCY_LATE")
    joining = await goat(client, headers, "ADD-JOIN", "PREGNANCY_EARLY")
    staying_out = await goat(client, headers, "ADD-OUT", "PREGNANCY_EARLY")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    await sweep(farm_id, clock, date(2027, 2, 1))
    check = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    await move(joining, "PREGNANCY_LATE")
    await move(staying_out, "RESTING")
    clock.day = date(2027, 2, 3)
    read = await client.get(f"/api/health/rounds/{check.id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["available_additions"] == 1


# ---------------------------------------------------------------------------
# The kid-pen count (LITTER-CHECKS)
# ---------------------------------------------------------------------------
async def test_the_kid_pen_count_comes_only_when_the_last_count_is_over_75_days_old(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """A male kid born 25 December 2026 turns 4 months on 25 April, so June's
    kids' round still owes it its 4-month vaccines (no dose recorded). A worm
    check that listed it on 1 March is 75 days old on 15 May: no count. On a
    farm whose check listed it on 28 February (76 days): the count comes."""
    counted: dict[date, int] = {}
    for checked_on, email in (
        (date(2027, 3, 1), "kp75@farm.in"),
        (date(2027, 2, 28), "kp76@farm.in"),
    ):
        headers, farm_id = await stocked_farm(client, date(2027, 1, 1), email=email)
        kid = await goat(
            client, headers, f"KP-{checked_on.day}", "MALE_KIDS", sex="M", born=date(2026, 12, 25)
        )
        await age_animal_introduction(farm_id, date(2027, 1, 1))
        check = await snapshot_round(
            farm_id,
            checked_on,
            title=f"Worm check ({MONTHS[checked_on.month - 1]} 2027)",
            category="DEWORMING",
            title_key=WORM_CHECK_ROUND_KEY,
        )
        assert await round_target_ids(check) == [kid]
        await sweep(farm_id, clock, date(2027, 5, 15), date(2027, 5, 31))
        counted[checked_on] = len(await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY))
    assert counted == {date(2027, 3, 1): 0, date(2027, 2, 28): 1}


async def test_a_skipped_kid_pen_count_stands_for_its_month_but_counted_nothing(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """15 April: never counted and May's round owes the older kid its
    4-month vaccines, so the count comes. Skipped, it is not issued again in
    April; on 15 May it did not count the kid pens, so June's 4-month kid
    gets a count. A farm that worked April's count gets none in May."""
    results: dict[str, list[date]] = {}
    for mode in ("skipped", "worked"):
        headers, farm_id = await stocked_farm(client, date(2027, 3, 1), email=f"{mode}@farm.in")
        await goat(client, headers, f"{mode}-OLD", "MALE_KIDS", sex="M", born=date(2026, 12, 20))
        await goat(client, headers, f"{mode}-YOUNG", "FEMALE_KIDS", born=date(2027, 1, 20))
        await age_animal_introduction(farm_id, date(2027, 3, 1))
        await sweep(farm_id, clock, date(2027, 4, 15))
        (april,) = await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY)
        assert april.due_date == date(2027, 4, 15)
        if mode == "skipped":
            await set_status(april.id, TaskStatus.SKIPPED.value)
        await sweep(farm_id, clock, date(2027, 4, 16), date(2027, 4, 30), date(2027, 5, 15))
        results[mode] = sorted(
            task.due_date for task in await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY)
        )
    assert results == {
        "skipped": [date(2027, 4, 15), date(2027, 5, 15)],
        "worked": [date(2027, 4, 15)],
    }


async def test_no_kid_pen_count_before_the_15th_or_for_kids_still_with_their_dams(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """A kid that would get its 4-month vaccines next month but is still in
    the nursing pen is not in a kid pen: no count. Moved to the kid pen, the
    count comes, but only from the 15th."""
    headers, farm_id = await stocked_farm(client, date(2027, 3, 1))
    kid = await goat(client, headers, "DAM-KID", "RECOVERY", sex="M", born=date(2026, 12, 20))
    await goat(client, headers, "DAM-DOE", "RECOVERY")
    await age_animal_introduction(farm_id, date(2027, 3, 1))
    await sweep(farm_id, clock, date(2027, 4, 15), date(2027, 4, 20))
    assert await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY) == []
    await move(kid, "MALE_KIDS")
    await sweep(farm_id, clock, date(2027, 4, 21))
    (count,) = await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY)
    assert count.due_date == date(2027, 4, 21)
    assert await round_target_ids(count.id) == [kid]

    other_headers, other_farm = await stocked_farm(client, date(2027, 3, 1), email="early@farm.in")
    await goat(client, other_headers, "EARLY-KID", "MALE_KIDS", sex="M", born=date(2027, 1, 20))
    await age_animal_introduction(other_farm, date(2027, 3, 1))
    await sweep(other_farm, clock, *days_from(date(2027, 5, 1), date(2027, 5, 14)))
    assert await herd_rounds(other_farm, KID_PEN_WORM_COUNT_KEY) == []
    await sweep(other_farm, clock, date(2027, 5, 15))
    assert len(await herd_rounds(other_farm, KID_PEN_WORM_COUNT_KEY)) == 1


# ---------------------------------------------------------------------------
# FAMACHA every 14 days, by season and pen (CAL-FAMACHA)
# ---------------------------------------------------------------------------
async def famacha(farm_id: int) -> list[tuple[str | None, date]]:
    return sorted(
        ((task.title_key, task.due_date) for task in await farm_tasks(farm_id, "FAMACHA")),
        key=lambda row: row[1],
    )


async def test_famacha_from_the_wet_season_into_november(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Daily sweeps from 1 October: the October worm check is the first
    fortnight's scoring, every goat is then scored on 15 and 29 October;
    from November the doe pens 14 days after that (12 November) and every
    pen 28 days after it (26 November)."""
    headers, farm_id = await stocked_farm(client, date(2027, 9, 1))
    await goat(client, headers, "WD-ADULT", "FOUNDATION")
    await goat(client, headers, "WD-LATE", "PREGNANCY_LATE")
    await age_animal_introduction(farm_id, date(2027, 9, 1))
    await sweep(farm_id, clock, *days_from(date(2027, 10, 1), date(2027, 11, 27)))
    assert await famacha(farm_id) == [
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 10, 15)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 10, 29)),
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 11, 12)),
        (FAMACHA_ROUND_KEY, date(2027, 11, 26)),
    ]
    wet, *_rest = sorted(await farm_tasks(farm_id, "FAMACHA"), key=lambda task: task.due_date)
    assert "from 1 month" in wet.title


async def test_famacha_from_may_into_the_wet_season(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Last scorings: the doe pens on 15 April, every pen on 29 April. The
    doe pens come again on 13 May, every pen on 27 May; the 1 June worm
    check is June's first scoring, then every goat on 15 and 29 June, with
    no doe-pen round in the wet season."""
    headers, farm_id = await stocked_farm(client, date(2027, 4, 1))
    await goat(client, headers, "DW-ADULT", "FOUNDATION")
    await goat(client, headers, "DW-LATE", "PREGNANCY_LATE")
    await age_animal_introduction(farm_id, date(2027, 4, 1))
    for key, due in (
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 4, 15)),
        (FAMACHA_ROUND_KEY, date(2027, 4, 29)),
    ):
        await seed_history_task(
            farm_id, category="FAMACHA", title="FAMACHA (history)", due_date=due, title_key=key
        )
    await sweep(farm_id, clock, *days_from(date(2027, 5, 1), date(2027, 6, 30)))
    assert await famacha(farm_id) == [
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 4, 15)),
        (FAMACHA_ROUND_KEY, date(2027, 4, 29)),
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 5, 13)),
        (FAMACHA_ROUND_KEY, date(2027, 5, 27)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 6, 15)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 6, 29)),
    ]


async def test_the_pre_kidding_check_scores_the_doe_pens_but_not_every_pen(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Last scorings: the doe pens on 15 January, every pen on 29 January.
    The 1 February pre-kidding check scores the doe pens, so their next
    round is 15 February (not 12 February); it does not score every pen, so
    the all-pen round still comes 28 days after 29 January (26 February)."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "PKF-ADULT", "FOUNDATION")
    await goat(client, headers, "PKF-LATE", "PREGNANCY_LATE")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    for key, due in (
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 1, 15)),
        (FAMACHA_ROUND_KEY, date(2027, 1, 29)),
    ):
        await seed_history_task(
            farm_id, category="FAMACHA", title="FAMACHA (history)", due_date=due, title_key=key
        )
    await sweep(farm_id, clock, *days_from(date(2027, 2, 1), date(2027, 2, 28)))
    assert len(await herd_rounds(farm_id, PREKIDDING_WORM_CHECK_KEY)) == 1
    assert [row for row in await famacha(farm_id) if row[1] >= date(2027, 2, 1)] == [
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 2, 15)),
        (FAMACHA_ROUND_KEY, date(2027, 2, 26)),
    ]


async def test_a_skipped_famacha_round_still_stands_for_its_fortnight(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 5, 20))
    await goat(client, headers, "FS-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 5, 20))
    await sweep(farm_id, clock, *days_from(date(2027, 6, 1), date(2027, 6, 15)))
    (first,) = await farm_tasks(farm_id, "FAMACHA")
    assert first.due_date == date(2027, 6, 15)
    await set_status(first.id, TaskStatus.SKIPPED.value)
    await sweep(farm_id, clock, *days_from(date(2027, 6, 16), date(2027, 7, 13)))
    assert [due for _key, due in await famacha(farm_id)] == [
        date(2027, 6, 15),
        date(2027, 6, 29),
        date(2027, 7, 13),
    ]


# ---------------------------------------------------------------------------
# H08-GAP: the drench-vaccine warning
# ---------------------------------------------------------------------------
async def test_the_vaccine_side_warns_under_7_days_either_way_and_names_the_nearest(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    day = date(2027, 3, 10)
    clock.day = date(2027, 3, 20)
    tag = iter(range(1, 100))

    async def drenched(
        *offsets: int, treatment: str | None = None, voided: bool = False, product: bool = True
    ) -> int:
        """A goat with a drench (or, with ``treatment``, a TREATMENT record of
        that product) ``offsets`` days from ``day``."""
        animal = await goat(client, headers, f"VS-{next(tag)}", "FOUNDATION")
        for offset in offsets:
            if treatment is not None:
                await record(
                    farm_id,
                    animal,
                    day + timedelta(days=offset),
                    event_type="TREATMENT",
                    template=None,
                    product=treatment,
                )
            else:
                await record(
                    farm_id,
                    animal,
                    day + timedelta(days=offset),
                    product="Fenbendazole" if product else None,
                    voided=voided,
                )
        return animal

    seven_before = await drenched(-7)
    six_before = await drenched(-6)
    six_after = await drenched(6)
    seven_after = await drenched(7)
    tie = await drenched(-3, 3)
    nearest_after = await drenched(-5, 2)
    voided = await drenched(-1, voided=True)
    doramectin = await drenched(-2, treatment="Dectomax (DORAMECTIN) pour-on")
    moxidectin = await drenched(-2, treatment="Cydectin moxidectin 1%")
    antibiotic = await drenched(-1, treatment="Oxytetracycline LA")
    no_product = await drenched(-1, product=False)
    expected = {
        six_before: (str(day - timedelta(days=6)), "DRENCH", "Fenbendazole"),
        six_after: (str(day + timedelta(days=6)), "DRENCH", "Fenbendazole"),
        tie: (str(day - timedelta(days=3)), "DRENCH", "Fenbendazole"),
        nearest_after: (str(day + timedelta(days=2)), "DRENCH", "Fenbendazole"),
        doramectin: (str(day - timedelta(days=2)), "DRENCH", "Dectomax (DORAMECTIN) pour-on"),
        moxidectin: (str(day - timedelta(days=2)), "DRENCH", "Cydectin moxidectin 1%"),
        no_product: (str(day - timedelta(days=1)), "DRENCH", None),
    }
    none_expected = {seven_before, seven_after, voided, antibiotic}

    # The one-animal check before a PPR dose dated ``day``.
    for animal in (*expected, *none_expected):
        status, body = await gap_check(
            client,
            headers,
            animal_id=str(animal),
            type="VACCINE",
            schedule_template_name="PPR",
            on=day.isoformat(),
        )
        assert status == 200
        assert body["applies"] is True
        assert gaps_of(body) == ({animal: expected[animal]} if animal in expected else {}), animal

    # The same marks on a PPR round's pen review dated ``day``.
    ppr_round = await snapshot_round(
        farm_id, day, title="PPR vaccination round (test)", category="VACCINE"
    )
    preview = await pen_review(
        client, headers, task_id=ppr_round, bucket="FOUNDATION", component="PPR", on=day
    )
    assert gaps_of(preview) == expected


async def test_the_drench_side_spaces_live_vaccines_hs_and_ccpp_but_never_a_toxoid(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    day = date(2027, 3, 10)
    clock.day = date(2027, 3, 20)
    tag = iter(range(1, 100))

    async def vaccinated(
        offset: int, template: str | None, *, product: str | None = None, voided: bool = False
    ) -> int:
        """A goat with a VACCINE record ``offset`` days from ``day``."""
        animal = await goat(client, headers, f"DS-{next(tag)}", "FOUNDATION")
        await record(
            farm_id,
            animal,
            day + timedelta(days=offset),
            event_type="VACCINE",
            template=template,
            product=product,
            voided=voided,
        )
        return animal

    pre_kidding = await vaccinated(-1, "ET + TT pre-kidding")
    tetanus = await vaccinated(-1, "Tetanus (TT)")
    enterotoxaemia = await vaccinated(-1, ET)
    hs = await vaccinated(2, HS)
    ccpp = await vaccinated(-6, "CCPP")
    goat_pox_week = await vaccinated(-7, "Goat Pox")
    # An unlinked record whose product names PPR (a camp dose typed by hand).
    ppr_by_product = await vaccinated(-1, None, product="Raksha PPR")
    voided_fmd = await vaccinated(0, "FMD", voided=True)
    fmd_after = await vaccinated(6, "FMD")
    expected = {
        hs: (str(day + timedelta(days=2)), "VACCINE", HS),
        ccpp: (str(day - timedelta(days=6)), "VACCINE", "CCPP"),
        ppr_by_product: (str(day - timedelta(days=1)), "VACCINE", "PPR"),
        fmd_after: (str(day + timedelta(days=6)), "VACCINE", "FMD"),
    }
    quiet = {pre_kidding, tetanus, enterotoxaemia, goat_pox_week, voided_fmd}

    worm_check = await snapshot_round(
        farm_id,
        day,
        title="Worm check (March 2027)",
        category="DEWORMING",
        title_key=WORM_CHECK_ROUND_KEY,
    )
    preview = await pen_review(
        client, headers, task_id=worm_check, bucket="FOUNDATION", component="Deworming", on=day
    )
    assert gaps_of(preview) == expected
    for animal in (*expected, *quiet):
        status, body = await gap_check(
            client, headers, animal_id=str(animal), type="DEWORMING", on=day.isoformat()
        )
        assert status == 200 and body["applies"] is True
        assert gaps_of(body) == ({animal: expected[animal]} if animal in expected else {}), animal


async def test_a_one_goat_vaccine_is_read_from_its_duty_product_or_target(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The one-animal check reads a VACCINE record as every dose reader does:
    a herd FMD round's linked record with no template, an FMD vial whose
    brand names no programme but whose target is FMD; never an ET dose; a
    date after today or an unknown type reads as nothing to warn."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    day = date(2027, 3, 3)
    clock.day = day
    animal = await goat(client, headers, "ONE-1", "FOUNDATION")
    await record(farm_id, animal, day - timedelta(days=2))
    fmd_round = await snapshot_round(
        farm_id,
        date(2027, 3, 1),
        title=(
            "FMD vaccination round (March 2027) — listed animals only "
            "(young kids get it in the kids' rounds); close via a bucket/batch vaccine health event"
        ),
        category="VACCINE",
        title_key="fmd_vaccination_round",
    )
    linked_status, linked = await gap_check(
        client, headers, animal_id=str(animal), type="VACCINE", task_id=str(fmd_round)
    )
    assert linked_status == 200 and linked["applies"] is True
    assert gaps_of(linked) == {animal: (str(day - timedelta(days=2)), "DRENCH", "Fenbendazole")}
    _status, by_target = await gap_check(
        client,
        headers,
        animal_id=str(animal),
        type="VACCINE",
        product_name="Raksha Ovac",
        disease_target="FMD",
    )
    assert by_target["applies"] is True and set(gaps_of(by_target)) == {animal}
    _status, et = await gap_check(
        client, headers, animal_id=str(animal), type="VACCINE", product_name="Raksha ET"
    )
    assert et == {"applies": False, "drench_vaccine_gaps": []}
    _status, future = await gap_check(
        client,
        headers,
        animal_id=str(animal),
        type="VACCINE",
        schedule_template_name="PPR",
        on=(day + timedelta(days=1)).isoformat(),
    )
    assert future == {"applies": False, "drench_vaccine_gaps": []}
    _status, exam = await gap_check(client, headers, animal_id=str(animal), type="EXAM")
    assert exam == {"applies": False, "drench_vaccine_gaps": []}


async def test_the_gap_check_is_farm_scoped_and_needs_health_manage(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    owner, farm_id = await stocked_farm(client, date(2027, 1, 1))
    day = date(2027, 3, 10)
    clock.day = day
    animal = await goat(client, owner, "TEN-1", "FOUNDATION")
    await record(farm_id, animal, day - timedelta(days=1))
    params = {"animal_id": str(animal), "type": "VACCINE", "schedule_template_name": "PPR"}

    stranger, _other_farm = await stocked_farm(client, date(2027, 1, 1), email="stranger@farm.in")
    status, body = await gap_check(client, stranger, **params)
    assert status == 200
    assert body == {"applies": False, "drench_vaccine_gaps": []}

    vet = await worker_headers(client, owner, "VET", "vet@farm.in")
    status, body = await gap_check(client, vet, **params)
    assert status == 200 and set(gaps_of(body)) == {animal}

    cleaner = await worker_headers(client, owner, "CLEANER", "cleaner@farm.in")
    resp = await client.get("/api/health/events/drench-gap-check", params=params, headers=cleaner)
    assert resp.status_code == 403, resp.text


async def test_the_warning_never_holds_a_record_back(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """A goat vaccinated against PPR yesterday is drenched today (a FAMACHA 5
    is drenched at once): the record is saved, and the check still says
    how close the vaccine was."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    day = date(2027, 3, 10)
    clock.day = day
    animal = await goat(client, headers, "BLOCK-1", "FOUNDATION")
    await record(
        farm_id,
        animal,
        day - timedelta(days=1),
        event_type="VACCINE",
        template="PPR",
        product="Raksha PPR",
    )
    _status, body = await gap_check(
        client, headers, animal_id=str(animal), type="DEWORMING", product_name="Levamisole"
    )
    assert gaps_of(body) == {animal: (str(day - timedelta(days=1)), "VACCINE", "PPR")}
    saved = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal,
            "type": "DEWORMING",
            "product_name": "Levamisole",
            "schedule_template_name": "Deworming",
            "date": day.isoformat(),
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text


async def test_the_kid_pen_count_review_marks_kids_vaccinated_this_week(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 3, 1))
    kid = await goat(client, headers, "KR-KID", "MALE_KIDS", sex="M", born=date(2026, 12, 20))
    other = await goat(client, headers, "KR-OTHER", "MALE_KIDS", sex="M", born=date(2027, 1, 5))
    await age_animal_introduction(farm_id, date(2027, 3, 1))
    await record(
        farm_id, kid, date(2027, 4, 12), event_type="VACCINE", template="Goat Pox", product=None
    )
    await sweep(farm_id, clock, date(2027, 4, 15))
    (count,) = await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY)
    assert set(await round_target_ids(count.id)) == {kid, other}
    preview = await pen_review(
        client,
        headers,
        task_id=count.id,
        bucket="MALE_KIDS",
        component="Deworming",
        on=date(2027, 4, 15),
    )
    assert gaps_of(preview) == {kid: ("2027-04-12", "VACCINE", "Goat Pox")}


async def test_a_combined_round_is_spaced_by_the_component_reviewed(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The ET + HS round asks two vaccines: its ET review marks nobody (a
    clostridial toxoid is never spaced), its HS review marks the goat drenched
    two days before; a one-animal ET record linked to the round is not
    spaced either once its template is chosen."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    day = date(2027, 5, 3)
    clock.day = day
    animal = await goat(client, headers, "ETHS-1", "FOUNDATION")
    await record(farm_id, animal, day - timedelta(days=2))
    task_id = await snapshot_round(
        farm_id,
        date(2027, 5, 1),
        title=(
            "ET + HS pre-monsoon round (2027) — listed animals only "
            "(kids too young for ET get it in the kids' rounds)"
        ),
        category="VACCINE",
        title_key="et_hs_premonsoon_round",
    )
    et = await pen_review(
        client, headers, task_id=task_id, bucket="FOUNDATION", component=ET, on=day
    )
    assert gaps_of(et) == {}
    hs = await pen_review(
        client, headers, task_id=task_id, bucket="FOUNDATION", component=HS, on=day
    )
    assert gaps_of(hs) == {animal: (str(day - timedelta(days=2)), "DRENCH", "Fenbendazole")}
    _status, one = await gap_check(
        client,
        headers,
        animal_id=str(animal),
        type="VACCINE",
        task_id=str(task_id),
        schedule_template_name=ET,
    )
    assert one == {"applies": False, "drench_vaccine_gaps": []}


# ---------------------------------------------------------------------------
# Migration c8e0a2b4d6f9 over realistic rows, both ways (register Q1)
# ---------------------------------------------------------------------------
MIGRATION = "c8e0a2b4d6f9"
MIGRATION_PARENT = "a7c9e1b3d5f8"
TEMPLATE_COLUMNS = (
    "name, first_dose_age_months, booster_weeks, repeat_months, timing_note, "
    "programme_tier, max_age_months, event_type, precredit_rule, juvenile_revaccination"
)


async def _admin_sql(sql: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


async def _migrate(database: str, *args: str) -> None:
    env = os.environ.copy()
    url = database_direct_url(database).replace("postgresql://", "postgresql+asyncpg://", 1)
    env["GOATFARM_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr


async def _templates(url: str) -> dict[str, tuple[object, ...]]:
    connection = await asyncpg.connect(url)
    try:
        rows = await connection.fetch(f"SELECT {TEMPLATE_COLUMNS} FROM vaccine_templates")
    finally:
        await connection.close()
    return {str(row["name"]): tuple(row.values()) for row in rows}


async def _refuses(url: str, rule: str) -> bool:
    connection = await asyncpg.connect(url)
    try:
        await connection.execute(
            "UPDATE vaccine_templates SET precredit_rule = $1 WHERE name = 'FMD'", rule
        )
    except asyncpg.CheckViolationError:
        return True
    finally:
        await connection.close()
    return False


async def test_the_fraction_migration_moves_only_fraction_rows_and_reverses_cleanly() -> None:
    """Seeded-looking templates (FMD 'reach', Deworming 'none', the pre-kidding
    course with no rule) and two hand-edited 'fraction' rows: the upgrade moves
    only the two to 'none', changes no other column of any row, and narrows
    the CHECK; the downgrade rewrites nothing and admits 'fraction' again; a
    value outside the rule set is refused either way."""
    database = f"{TEST_DB}_h08wc_ind_mig"
    # A throwaway database of this test run only, never a real one.
    assert "_test" in database and database.replace("_", "").isalnum()
    await _admin_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    await _admin_sql(f'CREATE DATABASE "{database}"')
    url = database_direct_url(database)
    try:
        await _migrate(database, "upgrade", MIGRATION_PARENT)
        connection = await asyncpg.connect(url)
        try:
            await connection.executemany(
                f"INSERT INTO vaccine_templates ({TEMPLATE_COLUMNS}) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
                [
                    ("FMD", 4, 4, 6, "1 ml deep IM", "CORE", None, "VACCINE", "reach", False),
                    (
                        "Deworming",
                        2,
                        None,
                        None,
                        None,
                        "TRIGGERED",
                        None,
                        "DEWORMING",
                        "none",
                        False,
                    ),
                    (
                        "ET + TT pre-kidding",
                        None,
                        None,
                        None,
                        "EKD-44",
                        "CORE",
                        None,
                        "VACCINE",
                        None,
                        False,
                    ),
                    (
                        "Hand wormer",
                        3,
                        None,
                        6,
                        "by weight",
                        "TRIGGERED",
                        6,
                        "DEWORMING",
                        "fraction",
                        False,
                    ),
                    ("Hand PPR", 4, None, 36, None, "CORE", None, "VACCINE", "fraction", True),
                ],
            )
        finally:
            await connection.close()
        before = await _templates(url)

        await _migrate(database, "upgrade", MIGRATION)
        after = await _templates(url)
        rule = TEMPLATE_COLUMNS.split(", ").index("precredit_rule")
        moved = {"Hand wormer", "Hand PPR"}
        for name, row in before.items():
            expected = (*row[:rule], "none", *row[rule + 1 :]) if name in moved else row
            assert after[name] == expected, name
        assert await _refuses(url, "fraction")
        assert await _refuses(url, "bogus")
        assert not await _refuses(url, "none")
        assert not await _refuses(url, "reach")

        await _migrate(database, "downgrade", MIGRATION_PARENT)
        downgraded = await _templates(url)
        assert {name: row for name, row in downgraded.items() if name != "FMD"} == {
            name: row for name, row in after.items() if name != "FMD"
        }
        assert not await _refuses(url, "fraction")
        assert await _refuses(url, "bogus")

        await _migrate(database, "upgrade", "head")
        assert (await _templates(url))["FMD"][rule] == "none"
    finally:
        await _admin_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


# ===========================================================================
# Verification round 2 (independent tester)
# ===========================================================================
# Round 2 aims at the round-1 repair (every FAMACHA title keeps the nose rule;
# a skipped worm check scored nobody; the kid-pen count reads the checks due up
# to the sweep's day; the round panel's worm-check notes state server facts)
# and at the whole change over a year of the sweeps a farm really runs: every
# few minutes, every day, the same day again after a skip.
FAMACHA_NOSE = "runny nose + fever: isolate, report"
WET_SEASON = frozenset({6, 7, 8, 9, 10})
FAMACHA_KEYS = (FAMACHA_ROUND_KEY, FAMACHA_WET_SEASON_ROUND_KEY, FAMACHA_DOE_PENS_ROUND_KEY)


def _herd_worm_check(task: Task, *keys: str) -> bool:
    return (
        task.category == "DEWORMING"
        and task.animal_id is None
        and task.purchase_batch_id is None
        and task.title_key in keys
    )


def _scores_every_pen(task: Task) -> bool:
    """An all-pen FAMACHA duty in any status, or a worm check of every pen
    that was not skipped (CAL-FAMACHA: a worm check counts as that
    fortnight's round; a skipped check scored nobody)."""
    if task.category == "FAMACHA":
        return task.title_key != FAMACHA_DOE_PENS_ROUND_KEY
    return _herd_worm_check(task, WORM_CHECK_ROUND_KEY) and task.status != "SKIPPED"


def _scores_doe_pens(task: Task) -> bool:
    """Any FAMACHA duty, or a worm check of either key that was not skipped."""
    if task.category == "FAMACHA":
        return True
    return (
        _herd_worm_check(task, WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY)
        and task.status != "SKIPPED"
    )


def _gaps(days: list[date], end: date) -> list[tuple[date, date, int]]:
    """(earlier scoring, the next one or ``end``, days between them)."""
    points = sorted(set(days))
    return [(earlier, later, (later - earlier).days) for earlier, later in pairwise([*points, end])]


def _assert_famacha_rows(rows: list[Task]) -> None:
    """Every stored FAMACHA duty: its key's server title, ending with the nose
    rule, within the title column, in its own season, never a PPR duty, at
    most one a day."""
    days = [task.due_date for task in rows]
    assert len(days) == len(set(days)), sorted(days)
    for task in rows:
        assert task.title_key in FAMACHA_KEYS, task.title_key
        assert task.title == _famacha_title(task.title_key)
        assert task.title.endswith(FAMACHA_NOSE), task.title
        assert len(task.title) <= MAX_TASK_TITLE_LENGTH
        assert template_names_for_task(task.title, "FAMACHA") == ()
        in_wet_season = task.due_date.month in WET_SEASON
        assert (task.title_key == FAMACHA_WET_SEASON_ROUND_KEY) == in_wet_season, (
            task.due_date,
            task.title_key,
        )
        if task.title_key == FAMACHA_DOE_PENS_ROUND_KEY:
            assert "no levamisole near kidding" in task.title


async def test_r2_a_year_of_daily_sweeps_keeps_every_famacha_gap_with_skipped_checks(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Daily sweeps through 2027 on a farm with an adult doe, a buck, a
    late-pregnant doe (the does' pens are never empty) and a male kid. The
    1 February pre-kidding check and the 1 August worm check are skipped the
    day they come, and the sweep runs again that day; the June and October
    checks stay open, unworked. Every FAMACHA duty keeps its rules in its
    stored title and comes in its own season, at most once a day and never on
    a day a worm check of every pen stands for it. Every pen is scored at most
    14 days apart inside June-October and at most 28 days apart otherwise; the
    does' pens at most 14 days apart all year. Each worm check and
    external-parasite check comes once, in its own month."""
    headers, farm_id = await stocked_farm(client, date(2026, 11, 1))
    await goat(client, headers, "Y2-ADULT", "FOUNDATION")
    await goat(client, headers, "Y2-BUCK", "BREEDING", sex="M")
    await goat(client, headers, "Y2-LATE", "PREGNANCY_LATE")
    await goat(client, headers, "Y2-KID", "MALE_KIDS", sex="M", born=date(2026, 9, 1))
    await age_animal_introduction(farm_id, date(2026, 11, 1))
    skipped_on = {
        date(2027, 2, 1): PREKIDDING_WORM_CHECK_KEY,
        date(2027, 8, 1): WORM_CHECK_ROUND_KEY,
    }
    year_end = date(2027, 12, 31)
    for day in days_from(date(2027, 1, 1), year_end):
        clock.day = day
        await run_ensure(farm_id)
        if day in skipped_on:
            (check,) = [
                task for task in await herd_rounds(farm_id, skipped_on[day]) if task.due_date == day
            ]
            await set_status(check.id, TaskStatus.SKIPPED.value)
            # The sweep runs again minutes later, the same day.
            await run_ensure(farm_id)
            await run_ensure(farm_id)

    tasks = await farm_tasks(farm_id)
    rows = sorted(
        (task for task in tasks if task.category == "FAMACHA"), key=lambda task: task.due_date
    )
    _assert_famacha_rows(rows)
    standing = {
        task.due_date for task in tasks if task.category == "DEWORMING" and _scores_every_pen(task)
    }
    assert standing == {date(2027, 6, 1), date(2027, 10, 1)}
    assert not standing & {task.due_date for task in rows}
    every_pen = [task.due_date for task in tasks if _scores_every_pen(task)]
    assert min(every_pen) == date(2027, 1, 1)
    for earlier, later, gap in _gaps(every_pen, year_end):
        wet = earlier.month in WET_SEASON and later.month in WET_SEASON
        assert gap <= (14 if wet else 28), (earlier, later, gap)
    # From 1 June to 31 October a fortnight never passes unscored.
    wet_days = [day for day in every_pen if day.month in WET_SEASON]
    assert min(wet_days) == date(2027, 6, 1)
    assert (date(2027, 10, 31) - max(wet_days)).days < 14
    doe_pens = [task.due_date for task in tasks if _scores_doe_pens(task)]
    for earlier, later, gap in _gaps(doe_pens, year_end):
        assert gap <= 14, (earlier, later, gap)
    # The skipped August check scored nobody: every pen was last scored on
    # 27 July, so the wet-season round comes 14 days after it, on 10 August.
    assert [(task.title_key, task.due_date) for task in rows if task.due_date.month == 8] == [
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 8, 10)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 8, 24)),
    ]
    checks = sorted(
        (task.due_date, task.title_key, task.title_args["month"], task.status)
        for task in tasks
        if _herd_worm_check(task, WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY)
    )
    assert checks == [
        (date(2027, 2, 1), PREKIDDING_WORM_CHECK_KEY, "February", "SKIPPED"),
        (date(2027, 6, 1), WORM_CHECK_ROUND_KEY, "June", "PENDING"),
        (date(2027, 8, 1), WORM_CHECK_ROUND_KEY, "August", "SKIPPED"),
        (date(2027, 10, 1), WORM_CHECK_ROUND_KEY, "October", "PENDING"),
    ]
    external = sorted(
        (task.due_date, task.title_args["month"])
        for task in tasks
        if task.title_key == ECTOPARASITE_CHECK_ROUND_KEY
    )
    assert external == [(date(2027, 2, 1), "February"), (date(2027, 10, 1), "October")]
    counts = [task.due_date for task in tasks if _herd_worm_check(task, KID_PEN_WORM_COUNT_KEY)]
    assert len({(day.year, day.month) for day in counts}) == len(counts)
    assert all(day.day >= 15 for day in counts)


async def test_r2_a_farm_stocked_mid_july_follows_its_own_checks_not_another_farms_skip(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Two farms stocked and swept daily from 15 July 2027: the first skips its
    1 August worm check the day it comes, the second leaves its own open. Each
    farm's scorings follow its own duties: the skipped check scored nobody,
    so the first farm's next round is 14 days after its 29 July round (12 and
    26 August); the second farm's open check stood for its fortnight (15 and
    29 August). Neither gets June's check (a month already past) nor a
    does'-pen round in the wet season."""
    farms: dict[str, int] = {}
    for name in ("skips", "works"):
        headers, farm = await stocked_farm(client, date(2027, 7, 15), email=f"{name}@farm.in")
        await goat(client, headers, f"MJ-{name.upper()}", "FOUNDATION")
        await goat(client, headers, f"MJ-{name.upper()}-LATE", "PREGNANCY_LATE")
        await age_animal_introduction(farm, date(2027, 7, 15))
        farms[name] = farm
    for day in days_from(date(2027, 7, 15), date(2027, 8, 31)):
        clock.day = day
        for name, farm in farms.items():
            await run_ensure(farm)
            if name == "skips" and day == date(2027, 8, 1):
                await set_status(
                    (await herd_check(farm, WORM_CHECK_ROUND_KEY, "August")).id,
                    TaskStatus.SKIPPED.value,
                )
                await run_ensure(farm)
    expected = {
        "skips": [date(2027, 7, 15), date(2027, 7, 29), date(2027, 8, 12), date(2027, 8, 26)],
        "works": [date(2027, 7, 15), date(2027, 7, 29), date(2027, 8, 15), date(2027, 8, 29)],
    }
    for name, farm in farms.items():
        rows = await farm_tasks(farm, "FAMACHA")
        _assert_famacha_rows(rows)
        assert sorted(task.due_date for task in rows) == expected[name], name
        assert {task.title_key for task in rows} == {FAMACHA_WET_SEASON_ROUND_KEY}
        checks = [
            task.title_args["month"]
            for task in await farm_tasks(farm, "DEWORMING")
            if _herd_worm_check(task, WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY)
        ]
        assert checks == ["August"], name


async def test_r2_a_batch_released_into_the_open_pre_kidding_check_joins_only_in_its_pens(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The round panel's note on an open worm check says a released batch
    joins it 'if 2 months or older and in one of its pens', with no earlier
    deworming counted. A batch of three bought 5 January 2027 (one male) is in
    quarantine over the 1 February pre-kidding check; released on day 45
    (18 February) while the check is open, the male goes to the male kids'
    pen, one of the check's five pens, and joins it uncovered by his day-4
    drench; the two females go to the Foundation pen, which the check does
    not list, and stay off it."""
    bought = date(2027, 1, 5)
    clock.day = bought
    headers = await owner_with_farm(client, email="prekidding-release@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 12, 1))
    doe = await goat(client, headers, "PKR-LATE", "PREGNANCY_LATE")
    await goat(client, headers, "PKR-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    batch_id = await purchase_batch(client, headers, bought)
    arrivals = await batch_animals(batch_id)
    assert len(arrivals) == 3
    male, *females = arrivals
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == male).values(sex="M"))
        await db.commit()
    await sweep(farm_id, clock, bought, date(2027, 1, 15), date(2027, 2, 1))
    check = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    assert await round_target_ids(check.id) == [doe]
    read = await client.get(f"/api/health/rounds/{check.id}", headers=headers)
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["quarantine_animals"] == 3
    assert body["quarantine_joins_on_release"] is True
    assert body["task_status"] == "PENDING"

    await release_batch(client, headers, clock, farm_id, batch_id, bought + timedelta(days=44))
    await run_ensure(farm_id)
    async with get_sessionmaker()() as db:
        placed: dict[int, str] = {
            int(row.id): str(row.current_bucket)
            for row in (
                await db.execute(
                    select(Animal.id, Animal.current_bucket).where(Animal.id.in_(arrivals))
                )
            ).all()
        }
        day_four = (
            await db.execute(
                select(HealthEvent.date).where(
                    HealthEvent.animal_id == male, HealthEvent.type == "DEWORMING"
                )
            )
        ).scalars()
        drenched_on = sorted(day_four)
    assert placed[male] == "MALE_KIDS"
    assert {placed[female] for female in females} == {"FOUNDATION"}
    assert drenched_on == [bought + timedelta(days=3)]
    assert set(await round_target_ids(check.id)) == {doe, male}
    assert male not in await covered(check.id)


async def test_r2_famacha_and_external_parasite_duties_close_with_done_a_worm_check_by_its_form(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The FAMACHA and external-parasite duties are plain duties (their title
    is the only text the crew sees, so it carries the rules): Done is offered
    and accepted. The worm check is a herd round: it is closed only through
    its record form, never by a bare Done."""
    headers, farm_id = await stocked_farm(client, date(2027, 9, 1))
    await goat(client, headers, "PD-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 9, 1))
    await sweep(farm_id, clock, date(2027, 10, 1), date(2027, 10, 15))
    (external,) = await farm_tasks(farm_id, "SPRAYING")
    (scoring,) = await farm_tasks(farm_id, "FAMACHA")
    october = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "October")
    assert scoring.title_key == FAMACHA_WET_SEASON_ROUND_KEY
    assert scoring.due_date == date(2027, 10, 15)
    for task, plain in ((external, True), (scoring, True), (october, False)):
        read = await client.get(f"/api/tasks/{task.id}", headers=headers)
        assert read.status_code == 200, read.text
        assert read.json()["requires_form"] is (not plain), task.title_key
        done = await client.post(f"/api/tasks/{task.id}/complete", headers=headers)
        assert (done.status_code == 200) is plain, (task.title_key, done.status_code, done.text)
    assert (await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "October")).status == "PENDING"


async def test_r2_the_august_checks_pen_drench_never_reaches_the_kid_under_2_months(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The round panel's June-October note says the kids under 2 months are
    'never dewormed from this round or with their pen', and that the check
    still scores them. On the 1 August check the nursing pen holds a dam, a
    kid of 6 weeks and one of 10 weeks: the pen's review lists the dam and
    the older kid only, the round reports the young one to the panel, and
    drenching the pen through the round records nothing on the young kid,
    which stays off the list (a 2-month kid joins only through its own
    record)."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    dam = await goat(client, headers, "PD2-DAM", "RECOVERY")
    young = await goat(client, headers, "PD2-YOUNG", "RECOVERY", born=date(2027, 6, 20))
    older = await goat(client, headers, "PD2-OLDER", "RECOVERY", born=date(2027, 5, 20))
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    await sweep(farm_id, clock, date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert set(await round_target_ids(august.id)) == {dam, older}
    read = await client.get(f"/api/health/rounds/{august.id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["young_stock_animals"] == 1

    clock.day = date(2027, 8, 2)
    reviewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "RECOVERY",
            "task_id": august.id,
            "round_component": "Deworming",
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    listed = [json_int(animal) for animal in reviewed.json()["target_animal_ids"]]
    assert sorted(listed) == sorted([dam, older])
    saved = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "RECOVERY",
            "expected_animal_ids": listed,
            "type": "DEWORMING",
            "product_name": "Fenbendazole",
            "disease_target": "Deworming",
            "schedule_template_name": "Deworming",
            "task_id": august.id,
            "date": "2027-08-02",
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    async with get_sessionmaker()() as db:
        drenched = set(
            (
                await db.execute(
                    select(HealthEvent.animal_id).where(
                        HealthEvent.farm_id == farm_id, HealthEvent.type == "DEWORMING"
                    )
                )
            ).scalars()
        )
    assert drenched == {dam, older}
    assert await covered(august.id) == {dam, older}
    assert young not in await round_target_ids(august.id)


def test_r2_the_field_guide_keeps_the_quarantine_rule_where_it_sends_the_crew_to_the_batch() -> (
    None
):
    """docs/field-workflows.md is the crew's field guide (the repair's T13 pins
    it to the duties). Its worm-check bullet now sends the crew to score the
    goats in purchase-batch quarantine from June to October; where it does,
    it must keep the farm's quarantine rule, as the batch's own arrival duty
    states it: handle quarantine animals last, with their own boots and
    tools."""
    text = FIELD_WORKFLOWS.read_text(encoding="utf-8")
    start = text.index("- **Worm checks, not calendar drenches.**")
    end = text.find("\n- **", start + 1)
    bullet = squash(text[start : end if end != -1 else len(text)])
    assert "goats in purchase-batch quarantine" in bullet
    assert re.search(r"\blast\b", bullet), bullet
    assert re.search(r"\b(boots|tools)\b", bullet), bullet


# ===========================================================================
# Verification round 3 (independent tester)
# ===========================================================================
# Round 3 works a check end to end as the crew does on the health page (the
# pen review, the round's exclusions, a goat's own record) and asks what it
# then stands for; the pre-kidding check's own pens on the round panel's
# counts; every worm-check and FAMACHA kind on the tablet's Done; the
# drench-vaccine mark on the kids' round that shares the check's week; and a
# skipped June check before the kid-pen count.
CHECKED = "Checked — no drench needed"


async def exclude(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_ids: list[int],
    reason: str = CHECKED,
) -> dict[str, object]:
    resp = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": animal_ids, "reason": reason},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


async def record_pen(
    client: httpx.AsyncClient,
    headers: Headers,
    *,
    task_id: int,
    bucket: str,
    on: date,
    listed: list[int],
) -> None:
    """Record the round's deworming for the reviewed set of one pen, as the
    health page's Record does after a pen review."""
    resp = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": listed,
            "type": "DEWORMING",
            "product_name": "Fenbendazole",
            "disease_target": "Deworming",
            "schedule_template_name": "Deworming",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


async def drenched_goats(farm_id: int) -> set[int]:
    async with get_sessionmaker()() as db:
        return {
            int(animal_id)
            for animal_id in (
                await db.execute(
                    select(HealthEvent.animal_id).where(
                        HealthEvent.farm_id == farm_id,
                        HealthEvent.type == "DEWORMING",
                        HealthEvent.voided_at.is_(None),
                    )
                )
            ).scalars()
            if animal_id is not None
        }


async def task_row(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def test_r3_a_pen_record_through_the_check_covers_every_goat_its_review_lists(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """How the crew records a worm check on the health page: a pen's record
    through the round writes a deworming for every goat its review lists (the
    review has no way to leave a listed goat out). In the Foundation pen
    nobody was excluded first, so all three does are recorded as dewormed; in
    the breeding pen the two goats checked and not dewormed were excluded
    first, so the review lists the one the rules picked and only she is
    recorded. The check then closes, every listed goat dewormed or excluded."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    foundation = [await goat(client, headers, f"PR-F{index}", "FOUNDATION") for index in range(3)]
    picked = await goat(client, headers, "PR-PICKED", "BREEDING")
    spared = [await goat(client, headers, f"PR-B{index}", "BREEDING") for index in range(2)]
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    await sweep(farm_id, clock, date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert set(await round_target_ids(august.id)) == {*foundation, picked, *spared}

    clock.day = date(2027, 8, 2)
    reviewed = await pen_review(
        client,
        headers,
        task_id=august.id,
        bucket="FOUNDATION",
        component="Deworming",
        on=clock.day,
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert sorted(listed) == sorted(foundation)
    await record_pen(
        client, headers, task_id=august.id, bucket="FOUNDATION", on=clock.day, listed=listed
    )
    assert await drenched_goats(farm_id) == set(foundation)

    await exclude(client, headers, august.id, spared)
    reviewed = await pen_review(
        client, headers, task_id=august.id, bucket="BREEDING", component="Deworming", on=clock.day
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert listed == [picked]
    await record_pen(
        client, headers, task_id=august.id, bucket="BREEDING", on=clock.day, listed=listed
    )
    assert await drenched_goats(farm_id) == {*foundation, picked}
    assert (await task_row(august.id)).status == "DONE"


def json_objects_ids(body: dict[str, object]) -> list[object]:
    ids = body["target_animal_ids"]
    assert isinstance(ids, list)
    return list(ids)


async def test_r3_a_june_check_worked_as_a_check_closes_and_stands_for_its_fortnight(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The 1 June 2027 check of two adult does and a weaned kid, worked as a
    check: the doe the eyelid rules picked is dewormed on 2 June and recorded
    on her own (her record counts for the open check); the other doe and the
    kid are excluded on 3 June with 'Checked — no drench needed'. The check
    closes (DONE) with the doe covered and the others excluded, is not
    issued again in June, stands for that fortnight's scoring (the next
    FAMACHA duty comes on 15 June, 14 days after it, never before) and,
    having listed the kid pen's goat, is the kid pens' count (no kid-pen
    count on 15 June)."""
    headers, farm_id = await stocked_farm(client, date(2027, 5, 1))
    doe = await goat(client, headers, "WK-DOE", "FOUNDATION")
    other = await goat(client, headers, "WK-OTHER", "FOUNDATION")
    kid = await goat(client, headers, "WK-KID", "MALE_KIDS", sex="M", born=date(2027, 2, 1))
    await age_animal_introduction(farm_id, date(2027, 5, 1))
    await sweep(farm_id, clock, date(2027, 6, 1))
    june = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "June")
    assert set(await round_target_ids(june.id)) == {doe, other, kid}
    assert await farm_tasks(farm_id, "FAMACHA") == []

    clock.day = date(2027, 6, 2)
    own = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "DEWORMING",
            "product_name": "Fenbendazole",
            "schedule_template_name": "Deworming",
            "date": "2027-06-02",
        },
        headers=headers,
    )
    assert own.status_code == 201, own.text
    assert await covered(june.id) == {doe}
    clock.day = date(2027, 6, 3)
    body = await exclude(client, headers, june.id, [other, kid])
    assert body["task_status"] == "DONE"
    assert json_int(body["excluded_targets"]) == 2
    assert json_int(body["covered_targets"]) == 1

    await sweep(farm_id, clock, *days_from(date(2027, 6, 3), date(2027, 6, 30)))
    assert [task.id for task in await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY)] == [june.id]
    scorings = await farm_tasks(farm_id, "FAMACHA")
    assert [(task.title_key, task.due_date) for task in scorings] == [
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 6, 15)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 6, 29)),
    ]
    assert await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY) == []


async def test_r3_the_pre_kidding_check_counts_only_its_own_pens_young_kids_and_additions(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The 1 February 2027 pre-kidding check lists the late-pregnant doe, the
    nursing dam and the kid pen's 4-month kid. The round panel's counts are
    of its own five pens only: the nursing pen's kid of 6 weeks and the kid
    pen's orphan of 5 weeks are its young kids (2); the doeling of 7 weeks a
    release put in the Foundation pen is not (that pen is not checked), and
    the Foundation adult is no possible addition. Once that adult is moved
    into the late-pregnant pen she is one (1), and the young kids stay 2."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    late = await goat(client, headers, "PKP-LATE", "PREGNANCY_LATE")
    dam = await goat(client, headers, "PKP-DAM", "RECOVERY")
    await goat(client, headers, "PKP-SUCKLING", "RECOVERY", born=date(2026, 12, 20))
    weaned = await goat(client, headers, "PKP-KID", "MALE_KIDS", sex="M", born=date(2026, 10, 1))
    await goat(client, headers, "PKP-ORPHAN", "MALE_KIDS", sex="M", born=date(2026, 12, 25))
    await goat(client, headers, "PKP-DOELING", "FOUNDATION", born=date(2026, 12, 15))
    adult = await goat(client, headers, "PKP-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    await sweep(farm_id, clock, date(2027, 2, 1))
    check = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    assert set(await round_target_ids(check.id)) == {late, dam, weaned}
    read = await client.get(f"/api/health/rounds/{check.id}", headers=headers)
    assert read.status_code == 200, read.text
    body = json_object(read.json())
    assert json_int(body["young_stock_animals"]) == 2
    assert json_int(body["available_additions"]) == 0
    assert body["young_stock_gap_components"] == ["Deworming"]
    assert body["young_stock_min_age_months"] == 2

    clock.day = date(2027, 2, 3)
    await move(adult, "PREGNANCY_LATE")
    read = await client.get(f"/api/health/rounds/{check.id}", headers=headers)
    assert read.status_code == 200, read.text
    body = json_object(read.json())
    assert json_int(body["available_additions"]) == 1
    assert json_int(body["young_stock_animals"]) == 2


async def test_r3_every_worm_check_kind_needs_its_form_and_every_famacha_kind_closes_with_done(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Daily sweeps from 1 January to 15 April 2027 on a farm with a
    late-pregnant doe, a Foundation adult and a male kid born on
    20 December 2026 (6 weeks on 1 February, so the pre-kidding check does
    not list it; 4 months on 20 April, so a kid-pen count comes on 15 April
    before May's kids' round). Every FAMACHA kind (the dry-season round of
    every pen and the does' pens' round) and the external-parasite check are
    plain duties: no form, and Done closes them. The pre-kidding check and
    the kid-pen count are herd rounds worked through the health form: the
    tablet is told so, and a bare Done is refused."""
    headers, farm_id = await stocked_farm(client, date(2026, 12, 1))
    await goat(client, headers, "KIND-LATE", "PREGNANCY_LATE")
    await goat(client, headers, "KIND-ADULT", "FOUNDATION")
    await goat(client, headers, "KIND-KID", "MALE_KIDS", sex="M", born=date(2026, 12, 20))
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    await sweep(farm_id, clock, *days_from(date(2027, 1, 1), date(2027, 4, 15)))
    tasks = await farm_tasks(farm_id)
    first: dict[str, Task] = {}
    for task in sorted(tasks, key=lambda row: (row.due_date, row.id)):
        if task.title_key is not None and task.animal_id is None:
            first.setdefault(task.title_key, task)
    plain = (FAMACHA_ROUND_KEY, FAMACHA_DOE_PENS_ROUND_KEY, ECTOPARASITE_CHECK_ROUND_KEY)
    forms = (PREKIDDING_WORM_CHECK_KEY, KID_PEN_WORM_COUNT_KEY)
    assert set(plain) | set(forms) <= set(first), sorted(first)
    assert first[KID_PEN_WORM_COUNT_KEY].due_date == date(2027, 4, 15)
    for key in (*plain, *forms):
        task = first[key]
        read = await client.get(f"/api/tasks/{task.id}", headers=headers)
        assert read.status_code == 200, read.text
        assert read.json()["requires_form"] is (key in forms), key
        done = await client.post(f"/api/tasks/{task.id}/complete", headers=headers)
        assert (done.status_code == 200) is (key in plain), (key, done.status_code, done.text)
        assert (await task_row(task.id)).status == ("DONE" if key in plain else "PENDING"), key


async def test_r3_a_kids_round_review_marks_a_kid_dewormed_at_the_worm_check_that_week(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """1 June 2027: the June check lists the male kid born on 1 February. The
    kid pen is dewormed through the check late, on 6 June (kid pens by the
    3rd); the kids' round of 4-month vaccines comes on 10 June and lists the
    kid, and reviewing its PPR for that pen on 10 June marks the kid with
    that drench (H08-GAP: under 7 days, in either order), and so does its
    FMD; on 13 June, 7 days on, nothing is marked. A warning only: the kids'
    round still lists the kid.

    dated-repeats-and-young-stock-guards re-baseline: in a worm-check month
    the kids' round of FMD, PPR and Goat Pox is given from the 10th
    (H08-GAP), so it is no longer issued on 1 June beside the check; a drench
    by the 3rd is then 7 days before it and marks nothing, and the drench
    moves to a late 6 June (dates moved from 3, 5 and 10 June)."""
    headers, farm_id = await stocked_farm(client, date(2027, 5, 1))
    await goat(client, headers, "KR-DOE", "FOUNDATION")
    kid = await goat(client, headers, "KR-KID", "MALE_KIDS", sex="M", born=date(2027, 2, 1))
    # herd-round-deferrals-and-spacing re-baseline: his ET course is on record,
    # so no kids' ET round asks his ET while the kids' round asks his FMD (the
    # one deferral rule holds FMD 7 days after an ET ask, CAL-FMD).
    await seed_dose(farm_id, kid, ET, date(2027, 4, 2))
    await seed_dose(farm_id, kid, ET, date(2027, 4, 30))
    await age_animal_introduction(farm_id, date(2027, 5, 1))
    await sweep(farm_id, clock, date(2027, 6, 1))
    june = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "June")
    assert [
        task
        for task in await herd_rounds(farm_id, "young_stock_first_dose_round")
        if task.title_args.get("month") == "June"
    ] == []
    assert kid in await round_target_ids(june.id)

    clock.day = date(2027, 6, 6)
    reviewed = await pen_review(
        client, headers, task_id=june.id, bucket="MALE_KIDS", component="Deworming", on=clock.day
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert listed == [kid]
    assert gaps_of(reviewed) == {}
    await record_pen(
        client, headers, task_id=june.id, bucket="MALE_KIDS", on=clock.day, listed=listed
    )

    await sweep(farm_id, clock, date(2027, 6, 10))
    kids_round = [
        task
        for task in await herd_rounds(farm_id, "young_stock_first_dose_round")
        if task.title_args.get("month") == "June"
    ]
    assert len(kids_round) == 1, [(task.title, task.title_args) for task in kids_round]
    assert kid in await round_target_ids(kids_round[0].id)
    for component in ("PPR", "FMD"):
        marked = await pen_review(
            client,
            headers,
            task_id=kids_round[0].id,
            bucket="MALE_KIDS",
            component=component,
            on=clock.day,
        )
        assert [json_int(animal) for animal in json_objects_ids(marked)] == [kid]
        assert gaps_of(marked) == {kid: ("2027-06-06", "DRENCH", "Fenbendazole")}, component
    clock.day = date(2027, 6, 13)
    later = await pen_review(
        client,
        headers,
        task_id=kids_round[0].id,
        bucket="MALE_KIDS",
        component="PPR",
        on=clock.day,
    )
    assert [json_int(animal) for animal in json_objects_ids(later)] == [kid]
    assert gaps_of(later) == {}


async def test_r3_a_skipped_june_check_did_not_count_the_kid_pens(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Two farms, each with an adult doe and a male kid born on 15 March 2027
    (2.5 months on 1 June, so the June check lists it; 4 months on 15 July,
    so August's kids' round gives it its live vaccines). The first farm
    skips its June check: on 15 July its kid pens were never counted, so the
    kid-pen count comes. The second works its check: counted on 1 June, 44
    days before, so no count comes."""
    farms: dict[str, int] = {}
    for name in ("skips", "works"):
        headers, farm = await stocked_farm(client, date(2027, 5, 1), email=f"kp-{name}@farm.in")
        await goat(client, headers, f"KPJ-{name.upper()}-DOE", "FOUNDATION")
        await goat(
            client, headers, f"KPJ-{name.upper()}-KID", "MALE_KIDS", sex="M", born=date(2027, 3, 15)
        )
        await age_animal_introduction(farm, date(2027, 5, 1))
        farms[name] = farm
    for name, farm in farms.items():
        await sweep(farm, clock, date(2027, 6, 1))
        if name == "skips":
            june = await herd_check(farm, WORM_CHECK_ROUND_KEY, "June")
            await set_status(june.id, TaskStatus.SKIPPED.value)
    for farm in farms.values():
        await sweep(farm, clock, date(2027, 7, 15), date(2027, 7, 20))
    (count,) = await herd_rounds(farms["skips"], KID_PEN_WORM_COUNT_KEY)
    assert count.due_date == date(2027, 7, 15)
    assert await herd_rounds(farms["works"], KID_PEN_WORM_COUNT_KEY) == []


def test_r3_the_field_guide_tells_the_crew_to_exclude_the_goats_it_did_not_drench_first() -> None:
    """The field guide's worm-check bullet ends with how a check is recorded.
    A pen's record through the round writes a drench for every goat the pen's
    review lists (test_r3_a_pen_record_through_the_check_covers_every_goat_
    its_review_lists): below the pen limit the eyelid rules pick a few goats,
    and at or over it the healthy adult does of four pens are spared, so the
    goats checked and not drenched have to be excluded before the pen is
    recorded. Told to record first and exclude after, the crew records the
    whole pen as drenched (or drenches it): the blanket drench the register
    retired (Q8: only the goats and pens the rules pick are drenched)."""
    text = FIELD_WORKFLOWS.read_text(encoding="utf-8")
    start = text.index("- **Worm checks, not calendar drenches.**")
    end = text.find("\n- **", start + 1)
    bullet = squash(text[start : end if end != -1 else len(text)])
    sentences = [part for part in re.split(r"(?<=\.)\s+", bullet) if "no drench needed" in part]
    assert sentences, bullet
    closing = " ".join(sentences)
    assert _excludes_before_recording(closing), closing


def _excludes_before_recording(text: str) -> bool:
    """The text puts the exclusion of the goats not drenched before the
    record: 'exclude ... first, then record', or 'before you record ...,
    exclude', or records each drench on the goat itself (a goat's own record
    counts for the open check), never on the pen."""
    lowered = text.lower()
    exclude_at = lowered.find("exclud")
    record_at = lowered.find("record")
    if exclude_at == -1 or record_at == -1:
        return False
    if re.search(r"before (you |they )?record", lowered) or re.search(
        r"record[^.;]*\bon the goat\b", lowered
    ):
        return True
    return (
        exclude_at < record_at and re.search(r"\b(first|before)\b", lowered[:record_at]) is not None
    )


async def test_r3_the_checks_pen_review_marks_a_kid_given_its_4_month_ppr_that_week(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The other order: the kids' round's PPR is given to the male kid on
    10 June 2027, two days before the June check deworms the kid pen late.
    The check's review of that pen on 12 June marks the kid with its PPR
    dose (H08-GAP: under 7 days, in either order), and still lists it (a
    warning only); reviewed on 17 June, 7 days on, the kid is not marked.

    dated-repeats-and-young-stock-guards re-baseline: in a worm-check month
    the kids' round of FMD, PPR and Goat Pox is given from the 10th
    (H08-GAP), so the PPR moves from 2 June to 10 June and the check's
    drench and reviews from 3 and 9 June to 12 and 17 June.

    herd-vaccines-01-cadence re-baseline: the May round asks ET only and
    leaves a kid who has had no ET to the kids' rounds, so June also has the
    kids' 2-month ET round (it lists him); the round this test works is the
    4-month one (FMD, PPR, Goat Pox), picked by its PPR."""
    headers, farm_id = await stocked_farm(client, date(2027, 5, 1))
    await goat(client, headers, "KRV-DOE", "FOUNDATION")
    kid = await goat(client, headers, "KRV-KID", "MALE_KIDS", sex="M", born=date(2027, 2, 1))
    await age_animal_introduction(farm_id, date(2027, 5, 1))
    await sweep(farm_id, clock, date(2027, 6, 1), date(2027, 6, 10))
    june = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "June")
    (kids_round,) = [
        task
        for task in await herd_rounds(farm_id, "young_stock_first_dose_round")
        if task.title_args.get("month") == "June" and "PPR" in task.title_args["components"]
    ]
    clock.day = date(2027, 6, 10)
    reviewed = await pen_review(
        client, headers, task_id=kids_round.id, bucket="MALE_KIDS", component="PPR", on=clock.day
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert listed == [kid]
    vaccinated = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "expected_animal_ids": listed,
            "type": "VACCINE",
            "product_name": "Raksha PPR",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "task_id": kids_round.id,
            "date": "2027-06-10",
        },
        headers=headers,
    )
    assert vaccinated.status_code == 201, vaccinated.text

    clock.day = date(2027, 6, 12)
    marked = await pen_review(
        client, headers, task_id=june.id, bucket="MALE_KIDS", component="Deworming", on=clock.day
    )
    assert [json_int(animal) for animal in json_objects_ids(marked)] == [kid]
    assert gaps_of(marked) == {kid: ("2027-06-10", "VACCINE", "PPR")}
    clock.day = date(2027, 6, 17)
    later = await pen_review(
        client, headers, task_id=june.id, bucket="MALE_KIDS", component="Deworming", on=clock.day
    )
    assert [json_int(animal) for animal in json_objects_ids(later)] == [kid]
    assert gaps_of(later) == {}


# ===========================================================================
# Verification round 4 (independent tester)
# ===========================================================================
# Round 4 works the two recording paths the round-3 guide names (a pen's
# record after the exclusions, and a goat recorded on its own with no linked
# duty) against the register's order of work: every listed goat is scored and
# each pen sampled on the check day, a goat at eyelid score 4-5 or with bottle
# jaw is drenched at once (CAL-FAMACHA), and a pen is drenched by its pooled
# egg count, which comes back from the lab after the check day (kid pens by
# the 3rd, every pen by the 5th: CAL-DEWORMING). It also checks the guide's
# young-kid path, a drench recorded late, and the drench-vaccine marks of a
# review made for an earlier date.
async def record_alone(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    **fields: str,
) -> None:
    """A one-goat DEWORMING record with no linked duty: the guide's 'Single
    animal, with Linked duty left at none'. ``fields`` are the boxes the crew
    filled in besides the type, the goat and the date."""
    resp = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "DEWORMING",
            "date": on.isoformat(),
            **fields,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


async def deworming_records(farm_id: int) -> list[tuple[int, date]]:
    """Every live DEWORMING record of the farm, as (goat, date), in id order."""
    async with get_sessionmaker()() as db:
        return [
            (int(animal_id), day)
            for animal_id, day in (
                await db.execute(
                    select(HealthEvent.animal_id, HealthEvent.date)
                    .where(
                        HealthEvent.farm_id == farm_id,
                        HealthEvent.type == "DEWORMING",
                        HealthEvent.voided_at.is_(None),
                    )
                    .order_by(HealthEvent.id)
                )
            ).all()
            if animal_id is not None
        ]


async def test_r4_a_goat_dewormed_alone_counts_for_the_open_check_however_little_is_typed(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The guide's other path: 'A goat dewormed on its own may instead be
    recorded on the goat (Single animal, with Linked duty left at none); it
    counts for this check.' The 1 August 2027 check lists four Foundation
    does. On 2 August one is recorded on her own with only the drug typed (no
    programme picked) and another with nothing but the record's type. Both
    count for the open check, so the pen's review lists only the other two,
    and its record closes the check: each doe has exactly one deworming
    record, none is dewormed twice."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    does = [await goat(client, headers, f"ALONE-{index}", "FOUNDATION") for index in range(4)]
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    await sweep(farm_id, clock, date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert set(await round_target_ids(august.id)) == set(does)

    clock.day = date(2027, 8, 2)
    await record_alone(client, headers, does[0], clock.day, product_name="Fenbendazole")
    await record_alone(client, headers, does[1], clock.day)
    assert await covered(august.id) == {does[0], does[1]}

    reviewed = await pen_review(
        client, headers, task_id=august.id, bucket="FOUNDATION", component="Deworming", on=clock.day
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert sorted(listed) == sorted(does[2:])
    await record_pen(
        client, headers, task_id=august.id, bucket="FOUNDATION", on=clock.day, listed=listed
    )
    assert (await task_row(august.id)).status == "DONE"
    assert sorted(animal for animal, _day in await deworming_records(farm_id)) == sorted(does)


async def test_r4_a_drench_recorded_late_counts_only_if_given_on_or_after_the_check_day(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """Records are often entered days after the work. On 4 August 2027 two
    drenches are entered on their own: one given on 31 July, the day before
    the August check (no worm check credits an earlier drench, Q1), and one
    given on 2 August, while the check was open. Only the second counts: the
    first doe is still listed, and the pen's review lists her alone."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    before = await goat(client, headers, "LATE-BEFORE", "FOUNDATION")
    during = await goat(client, headers, "LATE-DURING", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    await sweep(farm_id, clock, date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")

    clock.day = date(2027, 8, 4)
    await record_alone(client, headers, before, date(2027, 7, 31), product_name="Fenbendazole")
    await record_alone(client, headers, during, date(2027, 8, 2), product_name="Fenbendazole")
    assert await covered(august.id) == {during}
    reviewed = await pen_review(
        client, headers, task_id=august.id, bucket="FOUNDATION", component="Deworming", on=clock.day
    )
    assert [json_int(animal) for animal in json_objects_ids(reviewed)] == [before]
    assert (await task_row(august.id)).status == "PENDING"


async def test_r4_a_kid_under_2_months_dewormed_on_its_own_is_recorded_and_stays_off_the_check(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The guide's young-kid rule: a kid under 2 months at eyelid score 4-5
    or with bottle jaw is dewormed on its own and recorded on the kid, not on
    the round: fenbendazole, then levamisole. On 3 August 2027 the 6-week B
    kid in the nursing pen scores 4 at the August check. Both drugs are
    recorded on the kid (the record route takes a deworming of a kid under
    the programme's 2-month age); the check still lists only the dam and the
    Foundation doe, neither is covered by the kid's records, and the round
    panel still counts the kid among the young kids it leaves off."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    dam = await goat(client, headers, "YK-DAM", "RECOVERY")
    kid = await goat(client, headers, "YK-KID", "RECOVERY", born=date(2027, 6, 20))
    doe = await goat(client, headers, "YK-DOE", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    await sweep(farm_id, clock, date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")
    assert set(await round_target_ids(august.id)) == {dam, doe}

    clock.day = date(2027, 8, 3)
    for drug in ("Fenbendazole", "Levamisole"):
        await record_alone(client, headers, kid, clock.day, product_name=drug)
    assert await deworming_records(farm_id) == [(kid, clock.day), (kid, clock.day)]
    assert set(await round_target_ids(august.id)) == {dam, doe}
    assert await covered(august.id) == set()
    read = await client.get(f"/api/health/rounds/{august.id}", headers=headers)
    assert read.status_code == 200, read.text
    body = json_object(read.json())
    assert json_int(body["young_stock_animals"]) == 1
    assert body["task_status"] == "PENDING"


async def test_r4_a_pens_egg_count_comes_back_after_the_check_day_and_an_exclusion_is_final(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """How the register's order of work meets the round's rules. Two farms,
    each with three Foundation does and a buck: one doe the eyelid rules
    pick on the check day (score 4: drenched at once), a 10-month doeling
    (under 18 months: never spared by a pen drench), a healthy adult (spared)
    and a buck the eyelid rules do not pick. On 3 August 2027 the lab's
    counts are back: Foundation at or over its 400 limit (the doeling must be
    dewormed too), Breeding under its limit.

    * Farm 'pen' works the check on its day as the guide's closing line
      orders it: first exclude every listed goat checked and not dewormed,
      then review each pen and record. An exclusion cannot be taken back
      (adding the doeling again is refused), and with both pens worked the
      check closes on 1 August. On 3 August nothing on the board asks for
      Foundation's drench, the closed check refuses the pen's review, and
      only the picked doe was ever dewormed.
    * Farm 'goat' records the picked doe on her own on the check day and
      leaves each pen open until its count is back: on 3 August the crew
      excludes the spared adult and the buck, the Foundation review lists the
      doeling, and her record closes the check."""
    farms: dict[str, tuple[Headers, int, int, int, int, int]] = {}
    for name in ("pen", "goat"):
        headers, farm_id = await stocked_farm(client, date(2027, 7, 1), email=f"egg-{name}@farm.in")
        picked = await goat(
            client, headers, f"EGG-{name}-PICKED", "FOUNDATION", born=date(2024, 2, 1)
        )
        doeling = await goat(
            client, headers, f"EGG-{name}-DOELING", "FOUNDATION", born=date(2026, 10, 1)
        )
        adult = await goat(
            client, headers, f"EGG-{name}-ADULT", "FOUNDATION", born=date(2023, 3, 1)
        )
        buck = await goat(
            client, headers, f"EGG-{name}-BUCK", "BREEDING", sex="M", born=date(2023, 1, 1)
        )
        await age_animal_introduction(farm_id, date(2027, 7, 1))
        farms[name] = (headers, farm_id, picked, doeling, adult, buck)
    checks: dict[str, Task] = {}
    for name, (_headers, farm_id, *_goats) in farms.items():
        await sweep(farm_id, clock, date(2027, 8, 1))
        checks[name] = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")

    # 1 August, farm 'pen': the guide's closing line, pen by pen.
    headers, farm_id, picked, doeling, adult, buck = farms["pen"]
    august = checks["pen"]
    clock.day = date(2027, 8, 1)
    await exclude(client, headers, august.id, [doeling, adult])
    reviewed = await pen_review(
        client, headers, task_id=august.id, bucket="FOUNDATION", component="Deworming", on=clock.day
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert listed == [picked]
    await record_pen(
        client, headers, task_id=august.id, bucket="FOUNDATION", on=clock.day, listed=listed
    )
    assert (await task_row(august.id)).status == "PENDING"
    again = await client.post(
        f"/api/health/rounds/{august.id}/targets",
        json={"animal_ids": [doeling], "reason": "Owed a drench after all"},
        headers=headers,
    )
    assert again.status_code == 409, again.text
    await exclude(client, headers, august.id, [buck])
    assert (await task_row(august.id)).status == "DONE"
    # 3 August: Foundation's count is back over its limit.
    clock.day = date(2027, 8, 3)
    refused = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": august.id,
            "round_component": "Deworming",
            "event_date": clock.day.isoformat(),
        },
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    asked = [
        task
        for task in await farm_tasks(farm_id, "DEWORMING")
        if task.status == TaskStatus.PENDING.value
    ]
    assert asked == []
    assert await deworming_records(farm_id) == [(picked, date(2027, 8, 1))]

    # Farm 'goat': the picked doe on her own, each pen open for its count.
    headers, farm_id, picked, doeling, adult, buck = farms["goat"]
    august = checks["goat"]
    clock.day = date(2027, 8, 1)
    await record_alone(client, headers, picked, clock.day, product_name="Fenbendazole")
    assert (await task_row(august.id)).status == "PENDING"
    clock.day = date(2027, 8, 3)
    await exclude(client, headers, august.id, [adult, buck])
    reviewed = await pen_review(
        client, headers, task_id=august.id, bucket="FOUNDATION", component="Deworming", on=clock.day
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert listed == [doeling]
    await record_pen(
        client, headers, task_id=august.id, bucket="FOUNDATION", on=clock.day, listed=listed
    )
    assert (await task_row(august.id)).status == "DONE"
    assert await deworming_records(farm_id) == [
        (picked, date(2027, 8, 1)),
        (doeling, date(2027, 8, 3)),
    ]


# The words that tie a pen's exclusions to its egg count from the lab.
EGG_COUNT_WORDS = re.compile(
    r"\begg counts?\b|\blab\b|\bresults?\b|\bcounts? (?:is|are) back\b", re.IGNORECASE
)


def test_r4_the_field_guide_keeps_a_pens_goats_on_the_check_until_its_egg_count_is_back() -> None:
    """The field guide's worm-check bullet says how a check is recorded:
    'First exclude each listed goat you checked and will not drench ... and
    only then record each pen's drench on the round'. A pen at or over its
    egg limit is drenched, all but its healthy adult does, and the pooled
    count comes back from the lab after the check day (kid pens by the 3rd,
    every pen by the 5th). A goat excluded before its pen's count is back can
    never be dewormed through the check (test_r4_a_pens_egg_count_comes_back_
    after_the_check_day_and_an_exclusion_is_final), and once every pen is
    worked that way the check closes with the pen drench never asked for. So
    the sentence that orders the exclusions, or the one before it, must keep
    a pen's goats on the check until its egg count is back (and so record a
    goat drenched before then on the goat alone)."""
    text = FIELD_WORKFLOWS.read_text(encoding="utf-8")
    start = text.index("- **Worm checks, not calendar drenches.**")
    end = text.find("\n- **", start + 1)
    bullet = squash(text[start : end if end != -1 else len(text)])
    sentences = re.split(r"(?<=\.)\s+", bullet)
    at = next(index for index, part in enumerate(sentences) if "no drench needed" in part)
    around = " ".join(sentences[max(at - 1, 0) : at + 1])
    assert EGG_COUNT_WORDS.search(around), around


async def test_r4_a_checks_pen_review_marks_the_drench_vaccine_gap_on_the_records_own_date(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """H08-GAP on a review dated back: the August 2027 check's Foundation pen
    is dewormed on 2 August and entered on 10 August. A doe had her PPR
    vaccine on 28 July, 5 days before the drench. Reviewed for the record's
    own date (event_date 2 August) the server marks her; reviewed for today
    (no event_date: 13 days from the 28th) it does not. The health page's
    review of a herd round's pen sends no event_date, so a record dated back
    is marked for the day it is entered, not the day it carries."""
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    doe = await goat(client, headers, "BACK-DOE", "FOUNDATION")
    await goat(client, headers, "BACK-OTHER", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    await record(
        farm_id,
        doe,
        date(2027, 7, 28),
        event_type="VACCINE",
        template="PPR",
        product="Raksha PPR",
    )
    await sweep(farm_id, clock, date(2027, 8, 1))
    august = await herd_check(farm_id, WORM_CHECK_ROUND_KEY, "August")

    clock.day = date(2027, 8, 10)
    dated = await pen_review(
        client,
        headers,
        task_id=august.id,
        bucket="FOUNDATION",
        component="Deworming",
        on=date(2027, 8, 2),
    )
    assert gaps_of(dated) == {doe: ("2027-07-28", "VACCINE", "PPR")}
    today_review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": august.id,
            "round_component": "Deworming",
            "allow_partial": True,
        },
        headers=headers,
    )
    assert today_review.status_code == 200, today_review.text
    assert gaps_of(json_object(today_review.json())) == {}


# ===========================================================================
# Verification round 5 (independent tester)
# ===========================================================================
# Round 4 tells the crew, on the guide's close line, the round panel's
# explainer and its note beside Exclude, the scope hint and the pen review's
# note, to record a goat dewormed on the check day on the goat itself ("set
# Linked duty to none, then pick Single animal: it counts for this check"),
# to wait for a pen's egg count before excluding any of its goats ("an
# exclusion cannot be undone ... the check closes once every listed goat is
# dewormed or excluded"), and only then to record the pen. The guide shows
# those lines on all three worm checks; round 4 proved them on the August
# check. Round 5 works them on the other two: the 1 February pre-kidding
# check and the kid-pen count.
async def readd(client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int) -> int:
    """Try to put an excluded goat back on a check; the status code."""
    resp = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [animal_id], "reason": "Its pen's count came back over the limit"},
        headers=headers,
    )
    return resp.status_code


async def test_r5_the_pre_kidding_check_follows_the_close_lines_order_of_work(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The 1 February 2027 pre-kidding check lists the three late-pregnant
    does, not the Foundation doe. On the check day one late-pregnant doe
    scores 4 and is dewormed at once on her own: her record covers her on the
    check at once. The Foundation doe dewormed on her own the same day changes
    nothing on the check. On 3 February the pen's count is back under 200:
    the other two does are excluded 'Checked — no drench needed', which
    closes the check; neither can be put back on it afterwards. Each doe the
    rules picked has exactly one deworming record."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    picked = await goat(client, headers, "PKO-PICKED", "PREGNANCY_LATE", born=date(2023, 1, 1))
    fine = [
        await goat(client, headers, f"PKO-FINE-{index}", "PREGNANCY_LATE", born=date(2023, 1, 1))
        for index in range(2)
    ]
    outside = await goat(client, headers, "PKO-FOUNDATION", "FOUNDATION", born=date(2023, 1, 1))
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    await sweep(farm_id, clock, date(2027, 2, 1))
    check = await herd_check(farm_id, PREKIDDING_WORM_CHECK_KEY, "February")
    assert set(await round_target_ids(check.id)) == {picked, *fine}

    await record_alone(client, headers, picked, clock.day, product_name="Fenbendazole")
    await record_alone(client, headers, outside, clock.day, product_name="Fenbendazole")
    assert await covered(check.id) == {picked}
    assert set(await round_target_ids(check.id)) == {picked, *fine}
    assert (await task_row(check.id)).status == "PENDING"

    clock.day = date(2027, 2, 3)
    await exclude(client, headers, check.id, fine)
    assert (await task_row(check.id)).status == "DONE"
    for doe in fine:
        assert await readd(client, headers, check.id, doe) == 409
    assert sorted(await deworming_records(farm_id)) == sorted(
        [(picked, date(2027, 2, 1)), (outside, date(2027, 2, 1))]
    )


async def test_r5_the_kid_pen_count_follows_the_close_lines_order_of_work(
    client: httpx.AsyncClient, clock: FarmCalendar
) -> None:
    """The kid-pen count of 15 April 2027 lists the two weaned kids due their
    4-month vaccines in May. The male kid scores 4 and is dewormed at once on
    its own: its record covers it on the count. On 18 April the kid pens'
    count is back at or over 400 eggs per gram (a kid pen spares nobody): the
    doeling's pen is reviewed and recorded, which lists her alone and closes
    the count. Each kid has exactly one deworming record."""
    headers, farm_id = await stocked_farm(client, date(2027, 3, 1))
    kid = await goat(client, headers, "KPO-KID", "MALE_KIDS", sex="M", born=date(2026, 12, 20))
    doeling = await goat(client, headers, "KPO-DOELING", "FEMALE_KIDS", born=date(2027, 1, 1))
    await age_animal_introduction(farm_id, date(2027, 3, 1))
    await sweep(farm_id, clock, date(2027, 4, 15))
    count = await herd_check(farm_id, KID_PEN_WORM_COUNT_KEY, "April")
    assert set(await round_target_ids(count.id)) == {kid, doeling}

    await record_alone(client, headers, kid, clock.day, product_name="Fenbendazole")
    assert await covered(count.id) == {kid}

    clock.day = date(2027, 4, 18)
    reviewed = await pen_review(
        client, headers, task_id=count.id, bucket="FEMALE_KIDS", component="Deworming", on=clock.day
    )
    listed = [json_int(animal) for animal in json_objects_ids(reviewed)]
    assert listed == [doeling]
    await record_pen(
        client, headers, task_id=count.id, bucket="FEMALE_KIDS", on=clock.day, listed=listed
    )
    assert (await task_row(count.id)).status == "DONE"
    assert sorted(await deworming_records(farm_id)) == sorted(
        [(kid, date(2027, 4, 15)), (doeling, date(2027, 4, 18))]
    )
