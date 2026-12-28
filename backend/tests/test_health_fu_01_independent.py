"""health-fu-01 independent verification: a release always issues the CCPP/HS
catch-up for a batch that missed a closed herd round, even when an open
whole-herd round (last year's, still PENDING for one straggler) also lists
the batch.

Written by the cluster's independent tester from the spec, not from the
implementation. It drives the real routes (purchase, the batch protocol's
health events, the release, round doses, exclusions, skips, departures, the
duty board and the round progress read) and aims at what the implementer's
own tests leave out:

* the spec's scenario end to end through the duty board: after the owner
  skips last year's overdue round and the cadence sweeps run, the catch-up
  is still on the board, and dosing the batch through its pen review gives
  each arrival exactly one CCPP dose;
* the HS season: last May's ET + HS round still open, this May's closed
  during the quarantine, an all-adult batch (under hfu-13's D4 rule no HS
  catch-up at all);
* a stale second record through the other duty is refused, in both
  directions, so the duplicate ask never becomes a second dose;
* arrivals the vet already dosed in quarantine: the catch-up is issued
  but closes at once, so nothing asks them again;
* an arrival that dies after release leaves both duties;
* two batches, one catch-up each, a replayed release and repeated cadence
  sweeps adding nothing, and another farm left untouched;
* no catch-up while the source round of this cycle is itself still open;
* Q7's rider: "closed" is the day the round's last dose was recorded, or
  its last asked animal excluded, in the app.

Every business date is pinned through ``FarmCalendar`` (the farm's ``today``
in every app module), snapshots through an explicit ``snapshot_at``, and the
instant a round closes through a pinned ``utcnow`` in services/tasks.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import func, select

from app import utils as app_utils
from app.db import get_sessionmaker
from app.models import HealthEvent, HealthRound, HealthRoundExclusion, Task, User, VaccineTemplate
from app.services.health_rounds import add_released_animals_to_open_rounds

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import farm_tasks, purchase_batch, run_ensure
from .test_hfu_02_release_rounds import (
    CCPP_TITLE,
    ET,
    ET_HS_TITLE,
    HS,
    batch_animals,
    catch_up_rounds,
    coverage,
    dose,
    herd,
    herd_round,
    owner_id,
    release_reason,
    targets,
    task_row,
)
from .test_hfu_13_release_catch_up import (
    CLOSED,
    DECLARED,
    FarmCalendar,
    TwoSeasons,
    dose_listed,
    last_years_ccpp_round_still_open,
    progress,
    release_batch,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

_REAL_TODAY = app_utils.today
IST = timedelta(hours=5, minutes=30)
# The spec's scenario: the batch bought on 20 December 2026, its release due
# on day 45, 2 February 2027.
BOUGHT = date(2026, 12, 20)
RELEASE_DAY = BOUGHT + timedelta(days=44)


@pytest.fixture(name="calendar")
def farm_calendar(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
    """Pin ``today`` in every loaded app module (``client`` builds the app)."""
    del client
    pinned = FarmCalendar(DECLARED)
    for name, module in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if getattr(module, "today", None) is _REAL_TODAY:
            monkeypatch.setattr(module, "today", pinned.today)
    return pinned


def ist(day: date, hour: int, minute: int = 0) -> datetime:
    """``hour:minute`` IST on ``day`` as the naive UTC instant the app stores."""
    return datetime(day.year, day.month, day.day, hour, minute) - IST


@contextmanager
def closes_at(instant: datetime) -> Iterator[None]:
    """The instant a round this request completes records as ``completed_at``."""
    with patch("app.services.tasks.utcnow", return_value=instant):
        yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def vaccine_doses(animal_ids: list[int], component: str) -> dict[int, int]:
    """How many doses of ``component`` each animal has on record (0 if none)."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent.animal_id, func.count())
                .join(VaccineTemplate, VaccineTemplate.id == HealthEvent.schedule_template_id)
                .where(
                    HealthEvent.animal_id.in_(animal_ids),
                    HealthEvent.type == "VACCINE",
                    VaccineTemplate.name == component,
                )
                .group_by(HealthEvent.animal_id)
            )
        ).all()
    found = {int(animal_id): int(count) for animal_id, count in rows if animal_id is not None}
    return {animal_id: found.get(animal_id, 0) for animal_id in animal_ids}


async def pending_duties_asking(farm_id: int, component: str) -> list[int]:
    """Every PENDING herd-level round whose required components name ``component``."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task.id, HealthRound.required_components)
                .join(HealthRound, HealthRound.task_id == Task.id)
                .where(Task.farm_id == farm_id, Task.status == "PENDING")
                .order_by(Task.id)
            )
        ).all()
    return [int(task_id) for task_id, components in rows if component in list(components)]


async def exclusion_reasons(task_id: int) -> dict[int, str]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundExclusion).where(HealthRoundExclusion.task_id == task_id)
            )
        ).scalars()
        return {row.animal_id: row.reason for row in rows}


async def asked_in_pen(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    component: str,
    bucket: str = "FOUNDATION",
) -> list[int]:
    """The animals the round's pen review still asks for ``component``."""
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
        },
        headers=headers,
    )
    if review.status_code == 400:  # nobody in the pen still needs it
        return []
    assert review.status_code == 200, review.text
    return sorted(int(item) for item in review.json()["target_animal_ids"])


async def dose_the_pen_review(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    component: str,
    on: date,
) -> list[int]:
    """Record what the round's pen review lists, as the crew does on the tablet."""
    listed = await asked_in_pen(client, headers, task_id, component)
    assert listed, "the pen review lists nobody"
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": listed,
            "type": "VACCINE",
            "disease_target": component,
            "product_name": "Round dose",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    return [json_int(row["animal_id"]) for row in json_objects(recorded.json())]


async def skip(client: httpx.AsyncClient, headers: Headers, task_id: int) -> None:
    skipped = await client.post(
        f"/api/tasks/{task_id}/skip",
        json={"reason": "Last year's round: clearing the duty board"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text


async def board(client: httpx.AsyncClient, headers: Headers) -> JsonObject:
    read = await client.get("/api/tasks", params={"view": "all"}, headers=headers)
    assert read.status_code == 200, read.text
    return json_object(read.json())


def tab_ids(tabs: JsonObject, *names: str) -> set[int]:
    return {json_int(row["id"]) for name in names for row in json_objects(tabs[name])}


async def straggler_of(seasons: TwoSeasons) -> int:
    """The adult last year's round still asks: never dosed there."""
    dosed = await coverage(seasons.last_year)
    (straggler,) = [
        animal_id
        for animal_id in await targets(seasons.last_year)
        if animal_id not in seasons.arrivals and (animal_id, "CCPP") not in dosed
    ]
    return straggler


async def released_spec_scenario(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> tuple[TwoSeasons, Task]:
    """The spec's steps 1-3: released on 2 Feb 2027, one catch-up round."""
    seasons = await last_years_ccpp_round_still_open(client, calendar, BOUGHT)
    await release_batch(
        client, seasons.headers, calendar, seasons.farm_id, seasons.batch_id, RELEASE_DAY
    )
    (catch_up,) = await catch_up_rounds(seasons.farm_id)
    return seasons, catch_up


# ---------------------------------------------------------------------------
# The spec's scenario, end to end through the duty board
# ---------------------------------------------------------------------------
async def test_after_the_skip_the_board_still_asks_the_batch_and_each_arrival_gets_one_dose(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Steps 1-5 of the spec: after the owner skips the 2026 round as
    clean-up and the sweeps run, the catch-up is still on the board (due on
    release day, overdue the day after), the crew doses through its pen
    review, and each arrival has exactly one CCPP dose on record."""
    seasons, catch_up = await released_spec_scenario(client, calendar)
    assert catch_up.status == "PENDING"
    assert catch_up.due_date == RELEASE_DAY
    tabs = await board(client, seasons.headers)
    assert catch_up.id in tab_ids(tabs, "today")
    assert seasons.last_year in tab_ids(tabs, "overdue")

    calendar.day = RELEASE_DAY + timedelta(days=1)
    await skip(client, seasons.headers, seasons.last_year)
    # The cadence sweep runs every few minutes.
    for _ in range(2):
        await run_ensure(seasons.farm_id)

    assert (await task_row(catch_up.id)).status == "PENDING"
    tabs = await board(client, seasons.headers)
    assert catch_up.id in tab_ids(tabs, "overdue")
    assert seasons.last_year not in tab_ids(tabs, "today", "overdue", "upcoming")
    assert await pending_duties_asking(seasons.farm_id, "CCPP") == [catch_up.id]
    assert await asked_in_pen(client, seasons.headers, catch_up.id, "CCPP") == sorted(
        seasons.arrivals
    )
    assert [task.id for task in await catch_up_rounds(seasons.farm_id)] == [catch_up.id]

    dosed = await dose_the_pen_review(
        client, seasons.headers, catch_up.id, "CCPP", RELEASE_DAY + timedelta(days=1)
    )
    assert sorted(dosed) == sorted(seasons.arrivals)
    assert (await task_row(catch_up.id)).status == "DONE"
    assert await vaccine_doses(seasons.arrivals, "CCPP") == dict.fromkeys(seasons.arrivals, 1)
    assert await pending_duties_asking(seasons.farm_id, "CCPP") == []


async def test_the_hs_catch_up_is_issued_although_last_mays_open_round_lists_every_arrival(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The HS season of the same defect: last May's ET + HS round is still
    open (one adult never dosed), this May's closed during the quarantine of
    an all-adult batch, so last year's round lists every arrival for HS on
    release. The release still issues the HS catch-up (gated at 4 months,
    from this May's round), each duty names the other, and after a skip of
    last year's round the catch-up still asks every arrival for HS."""
    calendar.day = date(2026, 5, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=3)
    last_year = await herd_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 5, 1),
        snapshot_at=ist(date(2026, 5, 1), 6),
    )
    calendar.day = date(2026, 5, 5)
    for component in (ET, HS):
        await dose_listed(client, headers, last_year, adults[:2], component, date(2026, 5, 5))
    assert (await task_row(last_year)).status == "PENDING"

    declared = date(2027, 5, 1)
    calendar.day = declared
    this_year = await herd_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=declared,
        snapshot_at=ist(declared, 6),
    )
    bought = date(2027, 5, 5)
    calendar.day = bought
    batch_id = await purchase_batch(client, headers, bought, count=3)
    arrivals = await batch_animals(batch_id)
    calendar.day = date(2027, 5, 8)
    excluded = await client.post(
        f"/api/health/rounds/{this_year}/exclusions",
        json={"animal_ids": [adults[2]], "reason": "Lame, the vet said after recovery"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    closed = date(2027, 5, 10)
    calendar.day = closed
    for component in (ET, HS):
        await dose_listed(
            client,
            headers,
            this_year,
            adults[:2],
            component,
            closed,
            closes_at=ist(closed, 17),
        )
    assert (await task_row(this_year)).status == "DONE"

    released_on = bought + timedelta(days=44)
    await release_batch(client, headers, calendar, farm_id, batch_id, released_on)

    joined = await targets(last_year)
    assert set(arrivals) <= set(joined)
    for animal_id in arrivals:
        assert joined[animal_id].inclusion_reason == release_reason(batch_id)
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.status == "PENDING"
    assert catch_up.due_date == released_on
    assert catch_up.title_args == {
        "batch_id": batch_id,
        "components": [HS],
        "min_age_months": 4,
        "source_task_ids": [this_year],
        "due_date": released_on.isoformat(),
    }
    assert set(await targets(catch_up.id)) == set(arrivals)
    panel = await progress(client, headers, catch_up.id)
    for row in json_objects(panel["targets"]):
        asks = [
            (json_int(ask["task_id"]), str(ask["component"]))
            for ask in json_objects(row["also_asked_by"])
        ]
        assert (last_year, HS) in asks, row

    calendar.day = released_on + timedelta(days=1)
    await skip(client, headers, last_year)
    assert (await task_row(catch_up.id)).status == "PENDING"
    assert await pending_duties_asking(farm_id, HS) == [catch_up.id]
    assert await asked_in_pen(client, headers, catch_up.id, HS) == sorted(arrivals)
    await dose_the_pen_review(client, headers, catch_up.id, HS, calendar.day)
    assert (await task_row(catch_up.id)).status == "DONE"
    assert await vaccine_doses(arrivals, HS) == dict.fromkeys(arrivals, 1)


# ---------------------------------------------------------------------------
# The duplicate ask never becomes a second dose
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("first", ["catch_up", "last_year"])
async def test_a_stale_second_record_through_the_other_duty_is_refused(
    client: httpx.AsyncClient, calendar: FarmCalendar, first: str
) -> None:
    """Two tablets: one crew records the batch's CCPP through one duty, the
    other, from a review loaded before that, through the other duty. The
    second write must be refused and write nothing, so no arrival gets a
    second CCPP dose on record."""
    seasons, catch_up = await released_spec_scenario(client, calendar)
    first_id, second_id = (
        (catch_up.id, seasons.last_year)
        if first == "catch_up"
        else (seasons.last_year, catch_up.id)
    )
    # quarantine-v2 round A, repair 1 re-baseline (S8, amendment A1): no
    # vaccine on the release day; the crews dose the next day.
    dose_day = RELEASE_DAY + timedelta(days=1)
    calendar.day = dose_day
    await dose_listed(client, seasons.headers, first_id, seasons.arrivals, "CCPP", dose_day)
    stale = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": sorted(seasons.arrivals),
            "type": "VACCINE",
            "disease_target": "CCPP",
            "product_name": "Round dose",
            "task_id": second_id,
            "date": dose_day.isoformat(),
        },
        headers=seasons.headers,
    )
    assert stale.status_code == 409, stale.text
    assert await vaccine_doses(seasons.arrivals, "CCPP") == dict.fromkeys(seasons.arrivals, 1)
    assert (await task_row(catch_up.id)).status == "DONE"
    assert await pending_duties_asking(seasons.farm_id, "CCPP") == [seasons.last_year]
    assert await asked_in_pen(client, seasons.headers, seasons.last_year, "CCPP") == [
        await straggler_of(seasons)
    ]


async def test_arrivals_the_vet_dosed_in_quarantine_get_a_catch_up_that_closes_at_once(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The vet gave the batch CCPP at a camp during the quarantine (individual
    records). The release lists them on last year's open round already
    credited, and the catch-up it now issues is credited with the same
    doses and closes at once: no PENDING duty asks them for CCPP again."""
    seasons = await last_years_ccpp_round_still_open(client, calendar, BOUGHT)
    # quarantine-v2 round A, repair 1 re-baseline (S2): the camp dose comes
    # after the batch's day-4 drench.
    await seed_quarantine_drench(seasons.batch_id)
    calendar.day = date(2027, 1, 20)
    vet = {
        animal_id: await dose(client, seasons.headers, animal_id, "CCPP", date(2027, 1, 20))
        for animal_id in seasons.arrivals
    }
    await release_batch(
        client, seasons.headers, calendar, seasons.farm_id, seasons.batch_id, RELEASE_DAY
    )

    (catch_up,) = await catch_up_rounds(seasons.farm_id)
    assert (await task_row(catch_up.id)).status == "DONE"
    assert await coverage(catch_up.id) == {
        (animal_id, "CCPP"): event for animal_id, event in vet.items()
    }
    last_years = await coverage(seasons.last_year)
    for animal_id, event in vet.items():
        assert last_years[(animal_id, "CCPP")] == event
    assert await pending_duties_asking(seasons.farm_id, "CCPP") == [seasons.last_year]
    assert await asked_in_pen(client, seasons.headers, seasons.last_year, "CCPP") == [
        await straggler_of(seasons)
    ]
    assert await vaccine_doses(seasons.arrivals, "CCPP") == dict.fromkeys(seasons.arrivals, 1)


async def test_an_arrival_that_dies_after_release_leaves_both_duties(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """hfu-07 with the two duties: a released animal that dies leaves the
    catch-up and last year's round alike; the other arrivals stay asked by
    both, and after the skip by the catch-up alone, which closes once they
    are dosed."""
    seasons, catch_up = await released_spec_scenario(client, calendar)
    straggler = await straggler_of(seasons)
    dead, *alive = seasons.arrivals
    calendar.day = RELEASE_DAY + timedelta(days=1)
    died = await client.post(
        f"/api/animals/{dead}/status", json={"new_status": "DEAD"}, headers=seasons.headers
    )
    assert died.status_code == 200, died.text

    for round_id in (catch_up.id, seasons.last_year):
        reasons = await exclusion_reasons(round_id)
        assert reasons[dead].startswith("Left the herd: dead on "), reasons
    assert await asked_in_pen(client, seasons.headers, catch_up.id, "CCPP") == sorted(alive)
    assert await asked_in_pen(client, seasons.headers, seasons.last_year, "CCPP") == sorted(
        [straggler, *alive]
    )

    await skip(client, seasons.headers, seasons.last_year)
    assert await asked_in_pen(client, seasons.headers, catch_up.id, "CCPP") == sorted(alive)
    await dose_the_pen_review(client, seasons.headers, catch_up.id, "CCPP", calendar.day)
    assert (await task_row(catch_up.id)).status == "DONE"
    assert await vaccine_doses(alive, "CCPP") == dict.fromkeys(alive, 1)


# ---------------------------------------------------------------------------
# Two batches, repeat runs, another farm
# ---------------------------------------------------------------------------
async def test_two_batches_get_one_catch_up_each_and_repeats_add_nothing(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """A second batch bought on the day this year's round closed (a source:
    it was on the farm that day). Each release issues its own catch-up
    listing only its own animals, both batches join last year's round, a
    replayed release and repeated sweeps add nothing, a skip of last year's
    round leaves both catch-ups asking, and another farm with the same open
    round and a batch in quarantine is untouched."""
    seasons = await last_years_ccpp_round_still_open(client, calendar, BOUGHT)
    calendar.day = CLOSED
    second = await purchase_batch(client, seasons.headers, CLOSED, count=2)
    second_arrivals = await batch_animals(second)
    assert len(second_arrivals) == 2

    other_headers = await owner_with_farm(client, "beta-owner@farm.in", "Beta Farm")
    other_farm = int(other_headers["X-Farm-Id"])
    other_herd = await herd(client, other_headers, count=2)
    other_round = await herd_round(
        other_farm,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=date(2026, 1, 1),
        snapshot_at=ist(date(2026, 1, 1), 6),
    )
    other_batch = await purchase_batch(client, other_headers, CLOSED, count=2)

    await release_batch(
        client, seasons.headers, calendar, seasons.farm_id, seasons.batch_id, RELEASE_DAY
    )
    second_release = CLOSED + timedelta(days=44)
    await release_batch(client, seasons.headers, calendar, seasons.farm_id, second, second_release)

    by_batch: dict[int, Task] = {}
    for task in await catch_up_rounds(seasons.farm_id):
        assert task.title_args is not None
        by_batch[json_int(task.title_args["batch_id"])] = task
    assert sorted(by_batch) == sorted([seasons.batch_id, second])
    first_catch_up, second_catch_up = by_batch[seasons.batch_id], by_batch[second]
    assert set(await targets(first_catch_up.id)) == set(seasons.arrivals)
    assert set(await targets(second_catch_up.id)) == set(second_arrivals)
    assert second_catch_up.due_date == second_release
    listed_last_year = await targets(seasons.last_year)
    assert set(seasons.arrivals) | set(second_arrivals) <= set(listed_last_year)

    async with get_sessionmaker()() as db:
        user = await db.get(User, await owner_id(seasons.farm_id))
        assert (
            await add_released_animals_to_open_rounds(
                db, seasons.farm_id, second, second_arrivals, second_release, user
            )
            == []
        )
        await db.commit()
    for _ in range(2):
        await run_ensure(seasons.farm_id)
    assert sorted(task.id for task in await catch_up_rounds(seasons.farm_id)) == sorted(
        [first_catch_up.id, second_catch_up.id]
    )
    assert set(await targets(seasons.last_year)) == set(listed_last_year)
    assert set(await targets(second_catch_up.id)) == set(second_arrivals)

    calendar.day = second_release + timedelta(days=1)
    await skip(client, seasons.headers, seasons.last_year)
    assert await pending_duties_asking(seasons.farm_id, "CCPP") == sorted(
        [first_catch_up.id, second_catch_up.id]
    )
    assert await asked_in_pen(client, seasons.headers, first_catch_up.id, "CCPP") == sorted(
        seasons.arrivals
    )
    assert await asked_in_pen(client, seasons.headers, second_catch_up.id, "CCPP") == sorted(
        second_arrivals
    )

    # The other farm: nothing issued, its round still lists only its herd,
    # and its batch is still in quarantine.
    assert await catch_up_rounds(other_farm) == []
    assert set(await targets(other_round)) == set(other_herd)
    assert (await task_row(other_round)).status == "PENDING"
    assert not set(await batch_animals(other_batch)) & set(await targets(other_round))
    assert [
        task.id
        for task in await farm_tasks(other_farm)
        if task.title_args and task.title_args.get("batch_id") == seasons.batch_id
    ] == []


async def test_no_catch_up_while_this_cycles_round_is_itself_still_open(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Removing D4 must not invent a source: with last year's round and this
    year's round both still PENDING at release, both list the batch and no
    catch-up round is issued."""
    calendar.day = date(2026, 1, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=3)
    last_year = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=date(2026, 1, 1),
        snapshot_at=ist(date(2026, 1, 1), 6),
    )
    calendar.day = date(2026, 1, 5)
    await dose_listed(client, headers, last_year, adults[:2], "CCPP", date(2026, 1, 5))
    calendar.day = BOUGHT
    batch_id = await purchase_batch(client, headers, BOUGHT, count=3)
    arrivals = await batch_animals(batch_id)
    calendar.day = DECLARED
    this_year = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=DECLARED,
        snapshot_at=ist(DECLARED, 6),
    )
    calendar.day = CLOSED
    await dose_listed(client, headers, this_year, adults[:2], "CCPP", CLOSED)
    assert (await task_row(this_year)).status == "PENDING"

    await release_batch(client, headers, calendar, farm_id, batch_id, RELEASE_DAY)

    assert await catch_up_rounds(farm_id) == []
    for round_id in (last_year, this_year):
        listed = await targets(round_id)
        assert set(arrivals) <= set(listed)
        for animal_id in arrivals:
            assert listed[animal_id].inclusion_reason == release_reason(batch_id)
    assert await pending_duties_asking(farm_id, "CCPP") == sorted([last_year, this_year])


# ---------------------------------------------------------------------------
# Q7's rider: "closed" is the day the round closed in the app
# ---------------------------------------------------------------------------
ARRIVAL = date(2027, 1, 5)


@pytest.mark.parametrize(
    ("how", "closed_on", "is_source"),
    [
        # Dosed on 3 Jan, recorded on 7 Jan (after the 5 Jan arrival).
        ("last-dose-recorded", date(2027, 1, 7), True),
        # Dosed on 3 Jan, recorded on 4 Jan (the day before the arrival).
        ("last-dose-recorded", date(2027, 1, 4), False),
        # The herd dosed on 3 Jan, the last asked adult excluded after it.
        ("last-animal-excluded", date(2027, 1, 8), True),
        ("last-animal-excluded", date(2027, 1, 4), False),
    ],
    ids=[
        "dose-recorded-after-arrival",
        "dose-recorded-before-arrival",
        "excluded-after-arrival",
        "excluded-before-arrival",
    ],
)
async def test_closed_means_the_day_the_round_closed_in_the_app(
    client: httpx.AsyncClient,
    calendar: FarmCalendar,
    how: str,
    closed_on: date,
    is_source: bool,
) -> None:
    """Q7 and domain.md (health-fu-01 rider): a round declared before the
    arrival and dosed before it is open on the arrival day when its last
    dose was recorded after it, or its last asked animal excluded after it:
    the closed round's panel counts the batch and the release issues the
    catch-up. Closed in the app before the arrival, neither."""
    calendar.day = date(2026, 12, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=3)
    calendar.day = DECLARED
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=DECLARED,
        snapshot_at=ist(DECLARED, 6),
    )
    dosed_on = date(2027, 1, 3)

    async def close_round() -> None:
        calendar.day = closed_on
        if how == "last-dose-recorded":
            await dose_listed(
                client, headers, ccpp, adults, "CCPP", dosed_on, closes_at=ist(closed_on, 18)
            )
            return
        with closes_at(ist(closed_on, 18)):
            excluded = await client.post(
                f"/api/health/rounds/{ccpp}/exclusions",
                json={"animal_ids": [adults[2]], "reason": "Lame, the vet said after recovery"},
                headers=headers,
            )
        assert excluded.status_code == 200, excluded.text

    if how == "last-animal-excluded":
        calendar.day = dosed_on
        await dose_listed(client, headers, ccpp, adults[:2], "CCPP", dosed_on)
        assert (await task_row(ccpp)).status == "PENDING"
    if closed_on < ARRIVAL:
        await close_round()
    calendar.day = ARRIVAL
    batch_id = await purchase_batch(client, headers, ARRIVAL, count=3)
    arrivals = await batch_animals(batch_id)
    if closed_on >= ARRIVAL:
        await close_round()
    closed = await task_row(ccpp)
    assert closed.status == "DONE"

    calendar.day = date(2027, 1, 20)
    panel = await progress(client, headers, ccpp)
    assert panel["quarantine_animals"] == (3 if is_source else 0)

    await release_batch(client, headers, calendar, farm_id, batch_id, ARRIVAL + timedelta(days=44))
    issued = await catch_up_rounds(farm_id)
    if is_source:
        (catch_up,) = issued
        assert catch_up.title_args is not None
        assert catch_up.title_args["source_task_ids"] == [ccpp]
        assert set(await targets(catch_up.id)) == set(arrivals)
    else:
        assert issued == []
