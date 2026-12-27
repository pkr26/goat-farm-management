"""cadence-jan27, independent tests: no January CCPP round, no January drench.

The owner's research register of 18 December 2026 (CAL-CCPP, Q5, Q8,
CAL-DEWORMING, Q7) removes the two January herd rounds: no CCPP vaccine is
licensed in India, and no goat is drenched because a date has come. The key
``ccpp_round`` stays a registered herd series so the rows a farm holds are
kept as history. These tests aim at what the implementer's own file
(tests/test_cadence_jan27.py) does not reach:

* the production entry point (ensure_cadence_farm_batch) and the duty board
  read through GET /api/tasks, for a new farm first stocked in January;
* every business day of January 2027 and the next new year, swept again and
  again (idempotency: nothing January-shaped ever appears);
* the late backfill of a farm whose only stock was a purchase batch in
  quarantine over January (the deferred-round path), and the kids' rounds of
  1 January, which must still come;
* retention keeping a retired CCPP round together with its evidence (targets,
  dose coverage, exclusions), and purging an unregistered series of the same
  age;
* the read-only suppressed-round diagnostic on the local new year;
* Q7's other half as the sign-off page now words it: an HS round still
  leaves a batch bought while it was open an HS catch-up, never CCPP (since
  herd-vaccines-01-cadence the HS round is one the farm declares: the May
  round asks ET only);
* the pages the cluster changed (docs/domain.md, docs/field-workflows.md).

The assertions are this cluster's invariants (nothing January-shaped, no
CCPP), not the rest of today's calendar, which later clusters of the same
register change. Every business date is pinned (``FarmCalendar``: ``today``
in every loaded app module, or the cadence's own ``today``), and every
instant the rules read (created_at, snapshot_at, completed_at, the retention
clock) is set explicitly, so nothing depends on the wall clock.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select, update

from app import utils as app_utils
from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    TaskStatus,
    VaccineTemplate,
)
from app.services.cadence import (
    _CALENDAR_ROUNDS,
    _MONTH_NAMES,
    CADENCE_HERD_ROUND_KEYS,
    RETIRED_HERD_ROUND_KEYS,
    ensure_cadence_farm_batch,
)
from app.services.health import QUARANTINE_CATCH_UP_ROUND_KEY, YOUNG_STOCK_FIRST_DOSE_ROUND_KEY
from app.services.screening.s3 import ScreeningStorage

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    herd_health_rounds,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
)
from .test_health_01_independent import (
    diagnose,
    established_farm,
    freeze_cadence_date,
    freeze_retention_clock,
    run_retention,
    run_sweep,
    seed_batch,
    seed_task,
)
from .test_hfu_02_independent import declare_round, dose_round
from .test_hfu_02_release_rounds import (
    ET,
    HS,
    batch_animals,
    catch_up_rounds,
    owner_id,
    required_components,
)
from .test_hfu_13_release_catch_up import FarmCalendar, release_batch
from .test_young_stock_course import make_kid
from .type_helpers import Headers, JsonObject, json_int, json_objects

_REAL_TODAY = app_utils.today
_REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(name="farm_day")
def pinned_farm_day(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
    """Pin ``today`` in every loaded app module (``client`` builds the app)."""
    del client
    pinned = FarmCalendar(date(2027, 1, 1))
    for name, module in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if getattr(module, "today", None) is _REAL_TODAY:
            monkeypatch.setattr(module, "today", pinned.today)
    return pinned


@contextmanager
def snapshots_at(instant: datetime) -> Iterator[None]:
    """The instant a herd round's snapshot (its declaration) records."""
    with patch("app.services.health_rounds.utcnow", return_value=instant):
        yield


@contextmanager
def rounds_close_at(instant: datetime) -> Iterator[None]:
    """The instant a round a request completes records as ``completed_at``."""
    with patch("app.services.tasks.utcnow", return_value=instant):
        yield


def ist(day: date, hour: int) -> datetime:
    """``hour``:00 IST on ``day`` as the naive UTC instant the app stores."""
    return datetime(day.year, day.month, day.day, hour) - timedelta(hours=5, minutes=30)


async def set_created(animal_id: int, introduced: date) -> None:
    """One animal's registration instant (06:00 IST on ``introduced``)."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == animal_id).values(created_at=ist(introduced, 6))
        )
        await db.commit()


def january_shaped(task: Task) -> bool:
    """A row standing for a January herd occurrence: the retired CCPP series,
    or any herd round whose server-owned month is January."""
    return task.title_key in RETIRED_HERD_ROUND_KEYS or task.title_args.get("month") == "January"


async def board(client: httpx.AsyncClient, headers: Headers) -> list[JsonObject]:
    """Every duty on GET /api/tasks, across its tabs."""
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = resp.json()
    return json_objects(
        tabs["today"] + tabs["overdue"] + tabs["upcoming"] + tabs["awaiting"] + tabs["completed"]
    )


async def components_by_round(farm_id: int) -> dict[int, list[str]]:
    """Every herd round that holds a snapshot, and the components it asks."""
    found: dict[int, list[str]] = {}
    async with get_sessionmaker()() as db:
        for task in await herd_health_rounds(farm_id):
            round_ = await db.get(HealthRound, task.id)
            if round_ is not None:
                found[task.id] = list(round_.required_components)
    return found


async def herd_round_ids(farm_id: int) -> set[int]:
    return {task.id for task in await herd_health_rounds(farm_id)}


# ---------------------------------------------------------------------------
# The calendar itself
# ---------------------------------------------------------------------------


def test_no_calendar_series_runs_in_january_and_none_is_ccpp() -> None:
    """CAL-CCPP and CAL-DEWORMING: no calendar entry falls in month 1, none
    issues the CCPP key or names CCPP, and no DEWORMING series runs in
    January. Every key the calendar issues is a registered herd series (so
    retention keeps it); the retired CCPP key is registered too, and nothing
    the calendar issues is retired."""
    assert _CALENDAR_ROUNDS, "the calendar is empty"
    for month, category, key, template in _CALENDAR_ROUNDS:
        assert month != 1, (month, category, key)
        assert 1 <= month <= 12, (month, key)
        assert key != "ccpp_round" and "CCPP" not in template, (month, key, template)
    issued_keys = {key for _month, _category, key, _template in _CALENDAR_ROUNDS}
    assert issued_keys <= CADENCE_HERD_ROUND_KEYS
    assert "ccpp_round" in CADENCE_HERD_ROUND_KEYS
    assert not RETIRED_HERD_ROUND_KEYS & issued_keys
    assert len({(month, key) for month, _c, key, _t in _CALENDAR_ROUNDS}) == len(_CALENDAR_ROUNDS)


# ---------------------------------------------------------------------------
# The sweep across January
# ---------------------------------------------------------------------------


async def test_every_day_of_january_and_the_next_new_year_adds_no_herd_round(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    """An adult herd (two does) standing since 1 Dec 2026, swept on every day
    from 28 Dec 2026 to 10 Feb 2027 (twice on 1 January), then over the next
    new year. From 1 to 31 January not one herd vaccination or deworming
    round is added, however often the sweep runs; no row the farm ever holds
    names January (no late January round in February either); and the
    2028 new-year sweeps add nothing to what 31 Dec 2027 left."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "J27I-DOE-1", date_of_birth="2023-03-01")
    await make_animal(client, headers, "J27I-DOE-2", date_of_birth="2022-11-15")
    await age_farm_creation(farm_id, date(2026, 12, 1))
    await age_animal_introduction(farm_id, date(2026, 12, 1))

    day = date(2026, 12, 28)
    seen: dict[date, set[int]] = {}
    while day <= date(2027, 2, 10):
        farm_day.day = day
        await run_ensure(farm_id)
        if day == date(2027, 1, 1):
            await run_ensure(farm_id)
        seen[day] = await herd_round_ids(farm_id)
        day += timedelta(days=1)

    on_new_years_eve = seen[date(2026, 12, 31)]
    for swept, ids in seen.items():
        if swept.year == 2027 and swept.month == 1:
            assert ids == on_new_years_eve, (swept, ids - on_new_years_eve)
    assert not [task for task in await herd_health_rounds(farm_id) if january_shaped(task)]

    farm_day.day = date(2027, 12, 31)
    await run_ensure(farm_id)
    before_new_year = await herd_round_ids(farm_id)
    for new_year_day in (date(2028, 1, 1), date(2028, 1, 1), date(2028, 1, 2)):
        farm_day.day = new_year_day
        await run_ensure(farm_id)
        assert await herd_round_ids(farm_id) == before_new_year, new_year_day
    rows = await herd_health_rounds(farm_id)
    assert not [task for task in rows if january_shaped(task)]
    assert not [task for task in rows if task.due_date.month == 1]
    assert await herd_rounds(farm_id, "ccpp_round") == []


async def test_a_new_farm_stocked_in_mid_january_gets_no_january_round_and_its_seasonal_rounds(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    """The farm the owner is about to start: registered on 10 Jan 2027, its
    first goats recorded on 15 Jan. Production's background entry point
    (ensure_cadence_farm_batch) runs twice a day on 15, 16 and 31 January:
    the duty board (GET /api/tasks) never shows a drench or CCPP duty (the
    old calendar put both on it 'due today' on 15 January). Its seasonal
    rounds still come on their 1sts: FMD on 1 March, the May round on 1 May
    and the June deworming round on 1 June."""
    farm_day.day = date(2027, 1, 15)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "NEW-DOE-1", date_of_birth="2025-08-01")
    await make_animal(client, headers, "NEW-DOE-2", date_of_birth="2025-09-12")
    await age_farm_creation(farm_id, date(2027, 1, 10))
    await age_animal_introduction(farm_id, date(2027, 1, 15))

    async def background_sweep(day: date) -> None:
        farm_day.day = day
        for _ in range(2):
            async with get_sessionmaker()() as db:
                visited, last = await ensure_cadence_farm_batch(db, batch_size=10)
            assert visited >= 1 and last >= farm_id

    for day in (date(2027, 1, 15), date(2027, 1, 16), date(2027, 1, 31)):
        await background_sweep(day)
        duties = await board(client, headers)
        assert duties, f"the board is empty on {day}"
        assert not [duty for duty in duties if duty["category"] == "DEWORMING"], day
        assert not [
            duty
            for duty in duties
            if duty["title_key"] in RETIRED_HERD_ROUND_KEYS or "CCPP" in str(duty["title"])
        ], day
        assert not [
            duty
            for duty in duties
            if duty["category"] == "VACCINE"
            and isinstance(duty["title_args"], dict)
            and duty["title_args"].get("month") == "January"
        ], day

    for day in (date(2027, 2, 1), date(2027, 3, 1), date(2027, 5, 1), date(2027, 6, 1)):
        await background_sweep(day)

    issued = {
        (str(task.title_key), str(task.title_args.get("month")), task.due_date)
        for task in await herd_health_rounds(farm_id)
    }
    assert {
        ("fmd_vaccination_round", "March", date(2027, 3, 1)),
        ("et_hs_premonsoon_round", "May", date(2027, 5, 1)),
        ("deworming_round", "June", date(2027, 6, 1)),
    } <= issued, issued
    assert not [entry for entry in issued if entry[1] == "January"], issued
    assert await herd_rounds(farm_id, "ccpp_round") == []


async def test_a_batch_only_farm_quarantined_over_january_gets_no_january_round_late(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    """A farm whose first and only stock is a batch bought on 20 Dec 2026:
    the sweep defers every herd round while the batch is in quarantine, and
    the first sweeps after its release (3 Feb, day 46) backfill the series
    occurrences it missed. January has none any more, so the batch is never
    asked for CCPP (Q7) or given a January drench (Q8): the old calendar
    issued a January CCPP round due 31 Jan, overdue on release day and asking
    every arrival, next to a January deworming round."""
    farm_day.day = date(2026, 12, 20)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 12, 15))
    batch_id = await purchase_batch(client, headers, date(2026, 12, 20))
    arrivals = await batch_animals(batch_id)
    assert len(arrivals) == 3
    await age_animal_introduction(farm_id, date(2026, 12, 20))

    for day in (date(2026, 12, 20), date(2027, 1, 1), date(2027, 1, 15), date(2027, 2, 1)):
        farm_day.day = day
        await run_ensure(farm_id)
        assert await herd_health_rounds(farm_id) == [], day

    await release_batch(client, headers, farm_day, farm_id, batch_id, date(2027, 2, 3))
    for day in (date(2027, 2, 3), date(2027, 2, 3), date(2027, 2, 4), date(2027, 3, 1)):
        farm_day.day = day
        await run_ensure(farm_id)

    rows = await herd_health_rounds(farm_id)
    assert rows, "no herd round reached the released batch"
    assert not [task for task in rows if january_shaped(task)], [
        (task.title_key, task.title_args) for task in rows
    ]
    assert not [task for task in rows if task.due_date.year == 2027 and task.due_date.month == 1]
    assert await herd_rounds(farm_id, "deworming_round") == []
    assert await catch_up_rounds(farm_id) == []
    listed: set[int] = set()
    for task_id, components in (await components_by_round(farm_id)).items():
        assert "CCPP" not in components, (task_id, components)
        listed |= set(await round_target_ids(task_id))
    # The released animals did reach the herd's rounds.
    assert set(arrivals) <= listed


async def test_1_january_still_issues_the_kids_rounds_and_asks_no_one_for_ccpp_or_a_drench(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    """The neighbouring duty of the day: removing the January herd rounds
    must not take the young-stock course with them. On 1 Jan 2027 a kid born
    on 1 Oct 2026 (3 months that day) is listed in one of January's kids'
    first-dose rounds, for course vaccines; a kid born on 28 Dec 2026 is in
    no round; no round asks anyone for CCPP, and no deworming round comes."""
    farm_day.day = date(2027, 1, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = json_int(
        (await make_animal(client, headers, "J27K-DOE", date_of_birth="2023-01-05"))["id"]
    )
    three_months = json_int(
        (await make_kid(client, headers, "J27K-3M", sex="F", born=date(2026, 10, 1)))["id"]
    )
    newborn = json_int(
        (await make_kid(client, headers, "J27K-NEW", sex="M", born=date(2026, 12, 28)))["id"]
    )
    # Registered on 1 Dec 2026: no earlier series occurrence is backfilled.
    await age_farm_creation(farm_id, date(2026, 12, 1))
    await set_created(doe, date(2026, 12, 1))
    await set_created(three_months, date(2026, 12, 1))
    await set_created(newborn, date(2026, 12, 28))

    await run_ensure(farm_id)
    await run_ensure(farm_id)

    kids_rounds = [
        task
        for task in await herd_rounds(farm_id, YOUNG_STOCK_FIRST_DOSE_ROUND_KEY)
        if task.title_args.get("month") == "January" and task.title_args.get("year") == 2027
    ]
    listing = [task for task in kids_rounds if three_months in await round_target_ids(task.id)]
    assert len(listing) == 1, [(task.title_args, task.status) for task in kids_rounds]
    asked = await required_components(listing[0].id)
    assert asked and set(asked) <= {"FMD", "PPR", "Goat Pox", ET}, asked
    for task_id, components in (await components_by_round(farm_id)).items():
        assert "CCPP" not in components, (task_id, components)
        assert newborn not in await round_target_ids(task_id), task_id
    assert await herd_rounds(farm_id, "ccpp_round") == []
    assert await herd_rounds(farm_id, "deworming_round") == []


# ---------------------------------------------------------------------------
# The key kept for history
# ---------------------------------------------------------------------------


async def _record_dose(farm_id: int, animal_id: int, on: date) -> int:
    """A CCPP dose on the animal's record (the history the round points at)."""
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == "CCPP"))
        ).scalar_one()
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type="VACCINE",
            disease_target="CCPP",
            schedule_template_name=template.name,
            schedule_template_id=template.id,
        )
        db.add(event)
        await db.commit()
        return event.id


async def test_retention_keeps_a_ccpp_round_with_its_evidence_and_purges_an_unregistered_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAL-CCPP 'key kept for history'. A January 2026 CCPP round that ran
    under the old calendar (one adult dosed, one excluded with a reason)
    closed DONE 500 days before the retention pass: past the 400-day terminal
    horizon, inside the 1,200-day cadence horizon. Retention keeps the duty
    and every piece of its evidence: the snapshot, both targets, the dose's
    coverage row and the attributed exclusion. The same round under a key
    that is no registered series is purged with its evidence (the protection
    is the registry, not the programme or the shape of the row)."""
    monkeypatch.setattr(ScreeningStorage, "delete_permanently", lambda _storage, _keys: None)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    dosed = json_int((await make_animal(client, headers, "HIST-DOSED"))["id"])
    excluded = json_int((await make_animal(client, headers, "HIST-EXCLUDED"))["id"])
    await age_animal_introduction(farm_id, date(2025, 6, 1))
    owner = await owner_id(farm_id)

    kept = await declare_round(
        farm_id, title_key="ccpp_round", title="CCPP round ({year})", snapshot_day=date(2026, 1, 1)
    )
    stray = await declare_round(
        farm_id,
        title_key="ccpp_camp_round",
        title="CCPP camp round ({year})",
        snapshot_day=date(2026, 1, 1),
    )
    dose = await _record_dose(farm_id, dosed, date(2026, 1, 2))
    now = datetime(2027, 6, 1, 12, 0)
    finished = now - timedelta(days=500)
    async with get_sessionmaker()() as db:
        for task_id in (kept, stray):
            assert sorted(
                (
                    await db.execute(
                        select(HealthRoundTarget.animal_id).where(
                            HealthRoundTarget.task_id == task_id
                        )
                    )
                ).scalars()
            ) == sorted([dosed, excluded])
            db.add(
                HealthRoundCoverage(
                    farm_id=farm_id,
                    task_id=task_id,
                    animal_id=dosed,
                    component="CCPP",
                    health_event_id=dose,
                )
            )
            db.add(
                HealthRoundExclusion(
                    farm_id=farm_id,
                    task_id=task_id,
                    animal_id=excluded,
                    reason="Lame: the vet said after recovery",
                    recorded_by_id=owner,
                )
            )
        await db.execute(
            update(Task)
            .where(Task.id.in_([kept, stray]))
            .values(status=TaskStatus.DONE.value, completed_at=finished)
        )
        await db.commit()
    freeze_retention_clock(monkeypatch, now)

    await run_retention()

    async with get_sessionmaker()() as db:
        assert await db.get(Task, kept) is not None
        assert await db.get(HealthRound, kept) is not None
        assert await db.get(Task, stray) is None
        assert await db.get(HealthRound, stray) is None
        targets = (
            await db.execute(
                select(HealthRoundTarget.task_id, HealthRoundTarget.animal_id).where(
                    HealthRoundTarget.task_id.in_([kept, stray])
                )
            )
        ).all()
        coverage = (
            await db.execute(
                select(
                    HealthRoundCoverage.task_id,
                    HealthRoundCoverage.animal_id,
                    HealthRoundCoverage.health_event_id,
                ).where(HealthRoundCoverage.task_id.in_([kept, stray]))
            )
        ).all()
        exclusions = (
            await db.execute(
                select(
                    HealthRoundExclusion.task_id,
                    HealthRoundExclusion.animal_id,
                    HealthRoundExclusion.recorded_by_id,
                ).where(HealthRoundExclusion.task_id.in_([kept, stray]))
            )
        ).all()
        # The dose itself is the animal's record, kept whatever the round.
        assert await db.get(HealthEvent, dose) is not None
    assert sorted(tuple(row) for row in targets) == sorted([(kept, dosed), (kept, excluded)])
    assert [tuple(row) for row in coverage] == [(kept, dosed, dose)]
    assert [tuple(row) for row in exclusions] == [(kept, excluded, owner)]


# ---------------------------------------------------------------------------
# The read-only diagnostic on the local new year
# ---------------------------------------------------------------------------


async def test_the_diagnostic_predicts_no_round_on_the_local_new_year_and_the_sweep_agrees(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pinned at 19:00 UTC on 31 Dec 2026, already 00:30 IST on 1 Jan 2027,
    for a herd whose latest occurrence of every calendar series is on the
    board. Two January 2027 rows carry the year in their titles (a doe's
    skipped pre-kidding vaccine and a batch's drench): under the old rule
    they hid the January CCPP and deworming rounds, and the diagnostic listed
    both as 'due today'. With no January series it lists nothing, and the
    1 January sweeps create no herd round: prediction and sweep agree."""
    _headers, farm_id, animals = await established_farm(
        client, "j27i-diag@farm.in", since=datetime(2024, 1, 1)
    )
    batch_id = await seed_batch(farm_id, date(2026, 12, 28))
    await seed_task(
        farm_id,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine: OSM-2027-01",
        due_date=date(2027, 1, 20),
        status=TaskStatus.SKIPPED.value,
        title_key="pre_kidding_vaccine",
        animal_id=animals[0],
    )
    await seed_task(
        farm_id,
        category="DEWORMING",
        title="[Batch #2027] Day 4: deworm",
        due_date=date(2027, 1, 5),
        title_key="quarantine_deworm",
        purchase_batch_id=batch_id,
    )
    # Each series' latest occurrence before 1 Jan 2027, already on the board.
    for month, category, key, template in _CALENDAR_ROUNDS:
        name = _MONTH_NAMES[month - 1]
        await seed_task(
            farm_id,
            category=category.value,
            title=template.format(month=name, year=2026),
            due_date=date(2026, month, 1),
            status=TaskStatus.DONE.value,
            title_key=key,
            title_args={"month": name, "year": 2026, "due_date": f"2026-{month:02d}-01"},
        )
    await seed_task(
        farm_id,
        category="VACCINE",
        title="PPR annual vaccination round (2026)",
        due_date=date(2026, 9, 1),
        status=TaskStatus.DONE.value,
        title_key="ppr_vaccination_round",
        title_args={"year": 2026, "due_date": "2026-09-01"},
    )

    predicted = [
        row for row in await diagnose("2026-12-31 19:00:00+00") if row["farm_id"] == farm_id
    ]
    assert predicted == []

    before = await herd_round_ids(farm_id)
    freeze_cadence_date(monkeypatch, date(2027, 1, 1))
    await run_sweep(farm_id)
    await run_sweep(farm_id)
    assert await herd_round_ids(farm_id) == before
    assert not [task for task in await herd_health_rounds(farm_id) if january_shaped(task)]


# ---------------------------------------------------------------------------
# Q7's other half: HS still caught up, CCPP never
# ---------------------------------------------------------------------------


async def test_q7_a_batch_bought_while_the_may_round_was_open_gets_an_hs_catch_up_only(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    """docs/clinical-signoff.md Q7 and docs/domain.md as this cluster words
    them while the May round still gives ET + HS: 'the ET + HS round is
    declared on 1 May 2027, a batch is bought on 5 May, the herd's last dose
    closes the round on 10 May, and the batch is released on 19 June: the
    release puts an HS catch-up round on the board on 19 June.' Through the
    real sweep: exactly one catch-up round, due 19 June, asking HS only (the
    protocol gives ET), listing the batch; no round on the farm ever asks for
    CCPP, and later sweeps add no second catch-up.

    herd-vaccines-01-cadence re-baseline: the 1 May round asks ET only, so
    the pages' example is now 'the farm's HS round is declared on 1 May
    2027': the sweep's ET round and an HS round the farm declares the same
    day both list the herd, close on 10 May, and only the HS round leaves the
    batch a catch-up (the protocol gives ET)."""
    farm_day.day = date(2027, 4, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = [
        json_int((await make_animal(client, headers, tag, date_of_birth="2024-02-01"))["id"])
        for tag in ("MAY-DOE-1", "MAY-DOE-2")
    ]
    await age_farm_creation(farm_id, date(2027, 4, 1))
    await age_animal_introduction(farm_id, date(2027, 4, 1))

    farm_day.day = date(2027, 5, 1)
    with snapshots_at(ist(date(2027, 5, 1), 6)):
        await run_ensure(farm_id)
    (et_round,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert et_round.title_args["components"] == [ET]
    assert await round_target_ids(et_round.id) == sorted(herd)
    hs_round = await declare_round(
        farm_id, title_key=None, title="HS round ({year})", snapshot_day=date(2027, 5, 1)
    )
    assert await required_components(hs_round) == [HS]
    assert await round_target_ids(hs_round) == sorted(herd)

    farm_day.day = date(2027, 5, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 5, 5), count=2)
    arrivals = await batch_animals(batch_id)

    farm_day.day = date(2027, 5, 10)
    with rounds_close_at(ist(date(2027, 5, 10), 10)):
        await dose_round(client, headers, et_round.id, ET, date(2027, 5, 10))
        await dose_round(client, headers, hs_round, HS, date(2027, 5, 10))
    async with get_sessionmaker()() as db:
        for task_id in (et_round.id, hs_round):
            closed = await db.get(Task, task_id)
            assert closed is not None and closed.status == TaskStatus.DONE.value

    farm_day.day = date(2027, 6, 1)
    with snapshots_at(ist(date(2027, 6, 1), 6)):
        await run_ensure(farm_id)
    await release_batch(client, headers, farm_day, farm_id, batch_id, date(2027, 6, 19))
    for _ in range(2):
        await run_ensure(farm_id)

    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_key == QUARANTINE_CATCH_UP_ROUND_KEY
    assert catch_up.due_date == date(2027, 6, 19)
    assert await required_components(catch_up.id) == [HS]
    assert await round_target_ids(catch_up.id) == arrivals
    for task_id, components in (await components_by_round(farm_id)).items():
        assert "CCPP" not in components, (task_id, components)
    assert await herd_rounds(farm_id, "ccpp_round") == []


# ---------------------------------------------------------------------------
# The pages the cluster changed
# ---------------------------------------------------------------------------


def _squash(text: str) -> str:
    return " ".join(text.split())


def test_the_domain_and_field_pages_name_no_january_round() -> None:
    """docs/domain.md's cadence list and docs/field-workflows.md's kids'
    section follow the calendar: no 'CCPP Jan', no 'Jun/Jan' or
    'June/January' deworming, and no 'CCPP and deworming rounds take every
    age' (no CCPP round comes)."""
    domain = _squash((_REPO / "docs" / "domain.md").read_text(encoding="utf-8"))
    cadence = domain.split("**Cadence rounds**", 1)[1].split(" - **", 1)[0]
    assert "CCPP Jan" not in cadence and "Jun/Jan" not in cadence, cadence
    assert "no January round" in cadence, cadence
    assert "(June/January)" not in domain
    field = _squash((_REPO / "docs" / "field-workflows.md").read_text(encoding="utf-8"))
    assert "the CCPP and deworming rounds take every age" not in field
