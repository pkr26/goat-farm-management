"""hfu-13 independent verification: a released batch is caught up for every
whole-herd round that ran while it was on the farm, and the round panel says
so truthfully.

Written by the cluster's independent tester from the spec, not from the
implementation. It drives the real routes (purchase, the batch protocol's
health events, the release, round doses, additions, exclusions, skips and
the progress read) and aims at what the implementer's own tests leave out:

* every purchase day around a round's declaration and close, with the
  panel's closed-round count agreeing with the release each time;
* a farm outside India, so the close is judged by the farm's own calendar
  and not by IST or UTC;
* a VERIFIED source declared before the arrival;
* the ET + HS round's catch-up of a batch bought while it was open, with a
  young kid left to its age gate;
* two batches, one bought before the round and one while it was open;
* a source round that listed one batch animal by the vet's order;
* a SKIPPED round with a batch bought after its snapshot;
* D4: an open round of another programme settles nothing; an open round
  that already lists every batch animal (the vet's additions) settles
  nothing either (health-fu-01 re-baseline: under D4 it settled the
  vaccine); an open ET + HS round that leaves a young kid out still leaves
  HS owed, and one dose counts in both;
* repeated cadence sweeps after the release;
* the herd's last dose closing a round declared before the arrival while
  the release waits behind it on the round's row.

Every business date is pinned through ``FarmCalendar`` (the farm's ``today``
in every app module), snapshots through an explicit ``snapshot_at``, and the
instant a round closes through a pinned ``utcnow`` in services/tasks. The
race test, like hfu-02's, runs on dates relative to the real business date
(two app instances race on real locks); both of its outcomes are checked.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select, update

from app import utils as app_utils
from app.db import get_sessionmaker
from app.main import create_app
from app.models import Farm, Task
from app.utils import business_date
from app.utils import today as real_today

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import farm_tasks, purchase_batch, run_ensure
from .test_hfu_02_independent import set_birth_date
from .test_hfu_02_release_rounds import (
    CCPP_TITLE,
    ET,
    ET_HS_TITLE,
    HS,
    PPR_TITLE,
    batch_animals,
    catch_up_rounds,
    coverage,
    herd,
    herd_round,
    owner_id,
    release_reason,
    required_components,
    targets,
    task_row,
    wait_for_lock_waiters,
    work_protocol,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

IST = timedelta(hours=5, minutes=30)
# The CCPP round of the spec: declared 1 Jan 2027, the herd's last dose on
# 10 Jan (17:00 IST).
DECLARED = date(2027, 1, 1)
CLOSED = date(2027, 1, 10)
PANEL_DAY = date(2027, 1, 20)
_REAL_TODAY = app_utils.today


@dataclass
class FarmCalendar:
    """The farm's business date, as every app module reads it."""

    day: date

    def today(self, timezone_name: str = app_utils.DEFAULT_BUSINESS_TIMEZONE) -> date:
        del timezone_name
        return self.day


@pytest.fixture()
def calendar(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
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
def closes_at(instant: datetime | None) -> Iterator[None]:
    """The instant a round closed by this request records as ``completed_at``."""
    if instant is None:
        yield
        return
    with patch("app.services.tasks.utcnow", return_value=instant):
        yield


async def record(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_ids: list[int],
    component: str,
    on: date,
    *,
    closing: datetime | None = None,
    bucket: str = "FOUNDATION",
) -> list[int]:
    """Record ``component`` of a round for the given listed animals of one pen."""
    with closes_at(closing):
        recorded = await client.post(
            "/api/health/events",
            json={
                "scope": "bucket",
                "bucket": bucket,
                "expected_animal_ids": sorted(animal_ids),
                "type": "VACCINE",
                "disease_target": component,
                "product_name": "Round dose",
                "task_id": task_id,
                "date": on.isoformat(),
            },
            headers=headers,
        )
    assert recorded.status_code == 201, recorded.text
    return [json_int(row["id"]) for row in json_objects(recorded.json())]


async def progress(client: httpx.AsyncClient, headers: Headers, task_id: int) -> JsonObject:
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    return json_object(read.json())


async def add_by_vet(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_ids: list[int]
) -> None:
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": animal_ids, "reason": "Vet ordered", "quarantine_acknowledged": True},
        headers=headers,
    )
    assert added.status_code == 200, added.text


async def exclude(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_ids: list[int]
) -> None:
    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": animal_ids, "reason": "Vet: not this round"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text


async def release_on(
    client: httpx.AsyncClient,
    headers: Headers,
    calendar: FarmCalendar,
    farm_id: int,
    batch_id: int,
    day: date,
) -> None:
    """Work the batch's protocol on its due days, then release it on ``day``."""
    calendar.day = day
    _events, release_id = await work_protocol(client, headers, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text


async def set_farm_timezone(farm_id: int, timezone_name: str) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(timezone=timezone_name))
        await db.commit()


async def new_farm(client: httpx.AsyncClient, calendar: FarmCalendar) -> tuple[Headers, int]:
    calendar.day = date(2026, 12, 1)
    headers = await owner_with_farm(client)
    return headers, int(headers["X-Farm-Id"])


async def ccpp_round(farm_id: int, declared: date = DECLARED) -> int:
    return await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=declared,
        snapshot_at=ist(declared, 6),
    )


# ---------------------------------------------------------------------------
# D1 + (c): every purchase day, the panel and the release agree
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("bought", "is_source"),
    [
        # In quarantine on the snapshot (the hfu-02 case).
        (date(2026, 12, 20), True),
        # Bought on the declaration day, after the snapshot.
        (DECLARED, True),
        # The spec's day: the round is open, the herd not dosed yet.
        (date(2027, 1, 5), True),
        # Bought on the day the round closed (farm-local dates only).
        (CLOSED, True),
        # The day after the close: never on the farm for this round.
        (CLOSED + timedelta(days=1), False),
    ],
    ids=["before-declared", "declared-day", "while-open", "close-day", "day-after-close"],
)
async def test_every_purchase_day_the_closed_round_panel_and_the_release_agree(
    client: httpx.AsyncClient, calendar: FarmCalendar, bought: date, is_source: bool
) -> None:
    headers, farm_id = await new_farm(client, calendar)
    adults = await herd(client, headers, count=3)
    batch_id: int | None = None
    if bought < DECLARED:
        calendar.day = bought
        batch_id = await purchase_batch(client, headers, bought, count=3)
    calendar.day = DECLARED
    ccpp = await ccpp_round(farm_id)
    assert set(await targets(ccpp)) == set(adults)
    if batch_id is None and bought < CLOSED:
        calendar.day = bought
        batch_id = await purchase_batch(client, headers, bought, count=3)
    calendar.day = CLOSED
    await record(client, headers, ccpp, adults, "CCPP", CLOSED, closing=ist(CLOSED, 17))
    closed = await task_row(ccpp)
    assert closed.status == "DONE"
    assert closed.completed_at is not None
    assert business_date(closed.completed_at) == CLOSED
    if batch_id is None:
        calendar.day = bought
        batch_id = await purchase_batch(client, headers, bought, count=3)
    arrivals = await batch_animals(batch_id)
    assert len(arrivals) == 3

    calendar.day = PANEL_DAY
    panel = await progress(client, headers, ccpp)
    assert panel["task_status"] == "DONE"
    assert panel["quarantine_joins_on_release"] is True
    assert panel["quarantine_animals"] == (3 if is_source else 0)

    released_on = bought + timedelta(days=45)
    await release_on(client, headers, calendar, farm_id, batch_id, released_on)

    issued = await catch_up_rounds(farm_id)
    if not is_source:
        assert issued == []
        return
    (catch_up,) = issued
    assert catch_up.status == "PENDING"
    assert catch_up.due_date == released_on
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == ["CCPP"]
    assert catch_up.title_args["source_task_ids"] == [ccpp]
    assert await required_components(catch_up.id) == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(arrivals)
    # The closed source is history: not reopened, not re-listed.
    assert (await task_row(ccpp)).status == "DONE"
    assert set(await targets(ccpp)) == set(adults)


async def test_the_close_is_judged_by_the_farms_own_calendar_outside_india(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """A farm in Los Angeles (UTC-8 in January). Its round closes at 23:30 on
    4 Jan, farm time: 07:30 UTC and 13:00 IST on 5 Jan, the batch's arrival.
    By the farm's calendar the round had closed before the batch came, so
    neither the panel nor the release may treat the batch as left off it. A
    second farm's round closing at 00:30 on 5 Jan, farm time, is a source."""
    outcomes: list[tuple[int, int]] = []
    for email, closing in (
        ("evening@farm.in", datetime(2027, 1, 5, 7, 30)),
        ("midnight@farm.in", datetime(2027, 1, 5, 8, 30)),
    ):
        calendar.day = date(2026, 12, 1)
        headers = await owner_with_farm(client, email=email, farm_name=email.split("@")[0])
        farm_id = int(headers["X-Farm-Id"])
        await set_farm_timezone(farm_id, "America/Los_Angeles")
        adults = await herd(client, headers, count=2)
        calendar.day = DECLARED
        # 10:00 on 1 Jan, farm time.
        ccpp = await herd_round(
            farm_id,
            title_key="ccpp_round",
            title=CCPP_TITLE,
            snapshot_day=DECLARED,
            snapshot_at=datetime(2027, 1, 1, 18, 0),
        )
        calendar.day = date(2027, 1, 4)
        await record(client, headers, ccpp, adults, "CCPP", date(2027, 1, 4), closing=closing)
        assert (await task_row(ccpp)).status == "DONE"
        calendar.day = date(2027, 1, 5)
        batch_id = await purchase_batch(client, headers, date(2027, 1, 5), count=3)
        calendar.day = PANEL_DAY
        panel = await progress(client, headers, ccpp)
        assert panel["quarantine_joins_on_release"] is True
        await release_on(client, headers, calendar, farm_id, batch_id, date(2027, 2, 19))
        outcomes.append(
            (json_int(panel["quarantine_animals"]), len(await catch_up_rounds(farm_id)))
        )
    assert outcomes == [(0, 0), (3, 1)]


async def test_a_verified_round_declared_before_the_arrival_is_a_source(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """A VERIFIED whole-herd round counts like a DONE one (its completed_at
    stays the day it closed)."""
    headers, farm_id = await new_farm(client, calendar)
    adults = await herd(client, headers, count=2)
    calendar.day = DECLARED
    ccpp = await ccpp_round(farm_id)
    calendar.day = date(2027, 1, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 1, 5), count=3)
    calendar.day = CLOSED
    await record(client, headers, ccpp, adults, "CCPP", CLOSED, closing=ist(CLOSED, 17))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == ccpp)
            .values(
                status="VERIFIED",
                verified_by_id=await owner_id(farm_id),
                verified_at=ist(date(2027, 1, 12), 9),
            )
        )
        await db.commit()

    calendar.day = PANEL_DAY
    panel = await progress(client, headers, ccpp)
    assert panel["task_status"] == "VERIFIED"
    assert panel["quarantine_animals"] == 3
    assert panel["quarantine_joins_on_release"] is True

    await release_on(client, headers, calendar, farm_id, batch_id, date(2027, 2, 19))
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == ["CCPP"]
    assert catch_up.title_args["source_task_ids"] == [ccpp]
    assert set(await targets(catch_up.id)) == set(await batch_animals(batch_id))


async def test_et_hs_round_open_on_arrival_catches_up_hs_past_its_age_gate(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The 1 May ET + HS round, a batch bought on 5 May while it is open
    (one kid in it born 1 March), the round DONE on 10 May, the release on
    19 June. The protocol gave ET + TT, so the catch-up asks HS alone, of
    the two past the 4-month gate; the kid, 3.6 months old, is left out."""
    headers, farm_id = await new_farm(client, calendar)
    adults = await herd(client, headers, count=2)
    declared = date(2027, 5, 1)
    calendar.day = declared
    et_hs = await herd_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=declared,
        snapshot_at=ist(declared, 6),
    )
    assert set(await targets(et_hs)) == set(adults)
    calendar.day = date(2027, 5, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 5, 5), count=3)
    arrivals = await batch_animals(batch_id)
    kid = arrivals[0]
    await set_birth_date(kid, date(2027, 3, 1))
    closed = date(2027, 5, 10)
    calendar.day = closed
    for component in (ET, HS):
        await record(client, headers, et_hs, adults, component, closed, closing=ist(closed, 17))
    assert (await task_row(et_hs)).status == "DONE"

    calendar.day = date(2027, 5, 20)
    panel = await progress(client, headers, et_hs)
    assert panel["quarantine_animals"] == 3
    assert panel["quarantine_joins_on_release"] is True

    released_on = date(2027, 6, 19)
    await release_on(client, headers, calendar, farm_id, batch_id, released_on)
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.due_date == released_on
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == [HS]
    assert catch_up.title_args["min_age_months"] == 4
    assert catch_up.title_args["source_task_ids"] == [et_hs]
    assert await required_components(catch_up.id) == [HS]
    assert set(await targets(catch_up.id)) == set(arrivals[1:])


async def test_two_batches_bought_before_and_during_the_open_round_each_get_their_own(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Batch A in quarantine on the snapshot, batch B bought while the round
    was open: the closed round's panel counts both, and each release puts
    its own catch-up round on the board for its own animals."""
    headers, farm_id = await new_farm(client, calendar)
    adults = await herd(client, headers, count=2)
    calendar.day = date(2026, 12, 20)
    batch_a = await purchase_batch(client, headers, date(2026, 12, 20), count=2)
    calendar.day = DECLARED
    ccpp = await ccpp_round(farm_id)
    calendar.day = date(2027, 1, 5)
    batch_b = await purchase_batch(client, headers, date(2027, 1, 5), count=3)
    calendar.day = CLOSED
    await record(client, headers, ccpp, adults, "CCPP", CLOSED, closing=ist(CLOSED, 17))

    calendar.day = PANEL_DAY
    assert (await progress(client, headers, ccpp))["quarantine_animals"] == 5

    await release_on(client, headers, calendar, farm_id, batch_a, date(2027, 2, 3))
    (first,) = await catch_up_rounds(farm_id)
    assert set(await targets(first.id)) == set(await batch_animals(batch_a))
    calendar.day = date(2027, 2, 4)
    assert (await progress(client, headers, ccpp))["quarantine_animals"] == 3

    await release_on(client, headers, calendar, farm_id, batch_b, date(2027, 2, 19))
    rounds = await catch_up_rounds(farm_id)
    assert len(rounds) == 2
    assert rounds[0].id == first.id
    second = rounds[1]
    assert second.title_args is not None
    assert second.title_args["batch_id"] == batch_b
    assert second.title_args["components"] == ["CCPP"]
    assert set(await targets(second.id)) == set(await batch_animals(batch_b))
    assert set(await targets(first.id)) == set(await batch_animals(batch_a))


async def test_a_batch_animal_the_vet_put_on_the_source_round_is_not_caught_up(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Bought 26 Dec, before the round is declared; the vet lists one of the
    three on the round on 6 Jan and then excludes it there (his decision
    stands). The panel counts the other two, and the release catches up
    exactly those two. quarantine-v2 round A, repair 1 re-baseline (S3): a
    herd-round addition of a quarantine goat comes a week or more after her
    recorded day-4 drench (29 Dec), so the batch is bought before the round
    (v1: bought 5 Jan, added on its day 2)."""
    headers, farm_id = await new_farm(client, calendar)
    adults = await herd(client, headers, count=2)
    calendar.day = date(2026, 12, 26)
    batch_id = await purchase_batch(client, headers, date(2026, 12, 26), count=3)
    arrivals = await batch_animals(batch_id)
    await seed_quarantine_drench(batch_id)
    calendar.day = DECLARED
    ccpp = await ccpp_round(farm_id)
    calendar.day = date(2027, 1, 6)
    await add_by_vet(client, headers, ccpp, [arrivals[0]])
    await exclude(client, headers, ccpp, [arrivals[0]])
    calendar.day = CLOSED
    await record(client, headers, ccpp, adults, "CCPP", CLOSED, closing=ist(CLOSED, 17))
    assert (await task_row(ccpp)).status == "DONE"

    calendar.day = PANEL_DAY
    assert (await progress(client, headers, ccpp))["quarantine_animals"] == 2

    await release_on(client, headers, calendar, farm_id, batch_id, date(2027, 2, 19))
    (catch_up,) = await catch_up_rounds(farm_id)
    assert set(await targets(catch_up.id)) == set(arrivals[1:])


async def test_a_round_skipped_after_a_purchase_promises_nothing_and_owes_nothing(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Declared 1 Jan, a batch bought 5 Jan, the round SKIPPED on 12 Jan
    (vaccine out of stock). The batch came after its snapshot, so the
    SKIPPED round's panel counts no one, promises no catch-up, and the
    release issues none."""
    headers, farm_id = await new_farm(client, calendar)
    await herd(client, headers, count=2)
    calendar.day = DECLARED
    ccpp = await ccpp_round(farm_id)
    calendar.day = date(2027, 1, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 1, 5), count=3)
    calendar.day = date(2027, 1, 12)
    skipped = await client.post(
        f"/api/tasks/{ccpp}/skip", json={"reason": "Vaccine out of stock"}, headers=headers
    )
    assert skipped.status_code == 200, skipped.text

    calendar.day = PANEL_DAY
    panel = await progress(client, headers, ccpp)
    assert panel["task_status"] == "SKIPPED"
    assert panel["quarantine_animals"] == 0
    assert panel["quarantine_joins_on_release"] is False

    await release_on(client, headers, calendar, farm_id, batch_id, date(2027, 2, 19))
    assert await catch_up_rounds(farm_id) == []


# ---------------------------------------------------------------------------
# D4: what an open round settles, and what it does not (health-fu-01: an
# open round settles nothing; the catch-up asks and one dose counts in both)
# ---------------------------------------------------------------------------
async def test_an_open_round_of_another_programme_settles_no_ccpp(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The PPR round is still open at release and takes the batch; it asks
    no CCPP, so the CCPP round that closed during the quarantine still owes
    the batch a catch-up."""
    headers, farm_id = await new_farm(client, calendar)
    adults = await herd(client, headers, count=2)
    calendar.day = DECLARED
    ccpp = await ccpp_round(farm_id)
    ppr = await herd_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title=PPR_TITLE,
        snapshot_day=DECLARED,
        snapshot_at=ist(DECLARED, 6, 5),
    )
    calendar.day = date(2027, 1, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 1, 5), count=3)
    arrivals = await batch_animals(batch_id)
    calendar.day = CLOSED
    await record(client, headers, ccpp, adults, "CCPP", CLOSED, closing=ist(CLOSED, 17))
    assert (await task_row(ccpp)).status == "DONE"
    assert (await task_row(ppr)).status == "PENDING"

    await release_on(client, headers, calendar, farm_id, batch_id, date(2027, 2, 19))
    assert set(arrivals) <= set(await targets(ppr))
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(arrivals)


async def last_years_ccpp_round(
    client: httpx.AsyncClient, headers: Headers, calendar: FarmCalendar, farm_id: int
) -> tuple[list[int], int]:
    """Last January's CCPP round, still PENDING: one adult never dosed."""
    calendar.day = date(2026, 1, 1)
    adults = await herd(client, headers, count=3)
    last_year = await ccpp_round(farm_id, date(2026, 1, 1))
    calendar.day = date(2026, 1, 5)
    await record(client, headers, last_year, adults[:2], "CCPP", date(2026, 1, 5))
    assert (await task_row(last_year)).status == "PENDING"
    return adults, last_year


async def test_an_open_round_the_vet_already_listed_the_batch_on_still_leaves_the_catch_up(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The vet put all three batch animals on last year's still-open CCPP
    round during the quarantine. The release adds no one there (all listed),
    and that round still asks each of them for CCPP; this year's round,
    closed during the quarantine, still gets its CCPP catch-up round, so a
    skip of last year's overdue round cannot leave the batch unasked.
    health-fu-01 re-baseline: under hfu-13's D4 rule no catch-up was issued."""
    calendar.day = date(2026, 1, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults, last_year = await last_years_ccpp_round(client, headers, calendar, farm_id)
    calendar.day = DECLARED
    this_year = await ccpp_round(farm_id)
    calendar.day = date(2027, 1, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 1, 5), count=3)
    arrivals = await batch_animals(batch_id)
    calendar.day = date(2027, 1, 8)
    await exclude(client, headers, this_year, [adults[2]])
    calendar.day = CLOSED
    await record(client, headers, this_year, adults[:2], "CCPP", CLOSED, closing=ist(CLOSED, 17))
    assert (await task_row(this_year)).status == "DONE"
    assert (await task_row(last_year)).status == "PENDING"
    # quarantine-v2 round A, repair 1 re-baseline (S3): the vet's addition to
    # last year's open round comes on day 11 (15 Jan), a week after the
    # batch's recorded day-4 drench (v1: on day 4).
    await seed_quarantine_drench(batch_id)
    calendar.day = date(2027, 1, 15)
    await add_by_vet(client, headers, last_year, arrivals)

    await release_on(client, headers, calendar, farm_id, batch_id, date(2027, 2, 19))

    listed = await targets(last_year)
    assert set(arrivals) <= set(listed)
    # Still the vet's additions: the release had no one left to add.
    for animal_id in arrivals:
        assert listed[animal_id].inclusion_reason != release_reason(batch_id)
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == ["CCPP"]
    assert catch_up.title_args["source_task_ids"] == [this_year]
    assert set(await targets(catch_up.id)) == set(arrivals)
    assert (await task_row(last_year)).status == "PENDING"


async def test_an_open_et_hs_round_that_leaves_a_kid_out_leaves_hs_owed_and_one_dose_counts_twice(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Last May's ET + HS round is still open (one adult never dosed); this
    May's closed during the quarantine of a batch bought on 5 May with a kid
    born 1 March. The release lists the two older batch animals on last
    year's round, not the kid (4-month gate), so HS stays owed and the
    catch-up asks it of those two. One HS dose through the catch-up must
    count on last year's round too, so nobody doses them twice."""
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
        await record(client, headers, last_year, adults[:2], component, date(2026, 5, 5))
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
    calendar.day = date(2027, 5, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 5, 5), count=3)
    arrivals = await batch_animals(batch_id)
    kid, older = arrivals[0], arrivals[1:]
    await set_birth_date(kid, date(2027, 3, 1))
    calendar.day = date(2027, 5, 8)
    await exclude(client, headers, this_year, [adults[2]])
    closed = date(2027, 5, 10)
    calendar.day = closed
    for component in (ET, HS):
        await record(
            client, headers, this_year, adults[:2], component, closed, closing=ist(closed, 17)
        )
    assert (await task_row(this_year)).status == "DONE"
    assert (await task_row(last_year)).status == "PENDING"

    released_on = date(2027, 6, 19)
    await release_on(client, headers, calendar, farm_id, batch_id, released_on)

    joined = await targets(last_year)
    assert set(older) <= set(joined)
    assert kid not in joined
    (catch_up,) = await catch_up_rounds(farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == [HS]
    assert catch_up.title_args["source_task_ids"] == [this_year]
    assert set(await targets(catch_up.id)) == set(older)

    # quarantine-v2 round A, repair 1 re-baseline (S8, amendment A1): no
    # vaccine on the release day; the catch-up doses them the next day.
    calendar.day = released_on + timedelta(days=1)
    events = await record(client, headers, catch_up.id, older, HS, calendar.day)
    assert len(events) == 2
    caught_up = await coverage(catch_up.id)
    last_years = await coverage(last_year)
    for animal_id in older:
        assert last_years[(animal_id, HS)] == caught_up[(animal_id, HS)]
    assert (await task_row(catch_up.id)).status == "DONE"


# ---------------------------------------------------------------------------
# Repeat runs
# ---------------------------------------------------------------------------
async def test_cadence_sweeps_after_the_release_add_no_second_catch_up(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The sweep runs every few minutes: after the release it must neither
    duplicate the catch-up round nor change whom it lists."""
    headers, farm_id = await new_farm(client, calendar)
    adults = await herd(client, headers, count=2)
    calendar.day = DECLARED
    ccpp = await ccpp_round(farm_id)
    calendar.day = date(2027, 1, 5)
    batch_id = await purchase_batch(client, headers, date(2027, 1, 5), count=3)
    calendar.day = CLOSED
    await record(client, headers, ccpp, adults, "CCPP", CLOSED, closing=ist(CLOSED, 17))
    released_on = date(2027, 2, 19)
    await release_on(client, headers, calendar, farm_id, batch_id, released_on)
    (catch_up,) = await catch_up_rounds(farm_id)
    listed = set(await targets(catch_up.id))

    for day in (released_on, released_on, released_on + timedelta(days=1)):
        calendar.day = day
        await run_ensure(farm_id)
    rounds = await catch_up_rounds(farm_id)
    assert [task.id for task in rounds] == [catch_up.id]
    assert set(await targets(catch_up.id)) == listed
    assert (await task_row(ccpp)).status == "DONE"
    vaccine_duties_for_ccpp = [
        task
        for task in await farm_tasks(farm_id)
        if task.status == "PENDING"
        and task.title_key == "quarantine_release_catch_up_round"
        and task.animal_id is None
    ]
    assert [task.id for task in vaccine_duties_for_ccpp] == [catch_up.id]


# ---------------------------------------------------------------------------
# A dose closing the round while the release waits for it
# ---------------------------------------------------------------------------
async def test_a_round_closed_by_a_dose_the_release_queued_behind_still_catches_the_batch_up(
    client: httpx.AsyncClient,
) -> None:
    """The CCPP round was declared before the batch arrived and is still
    open on release day. The herd's last dose and the release queue on the
    round's row; the dose is first in line. Whichever wins, the released
    animals end up asked for CCPP: listed on the open round, or (the round
    closed first, the hfu-13 case) on a catch-up round. Before hfu-13 a
    dose winning the race left the batch with no CCPP at all."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers)
    declared = real_today() - timedelta(days=50)
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=declared,
        snapshot_at=ist(declared, 6),
    )
    batch_id = await purchase_batch(client, headers, real_today() - timedelta(days=44), count=2)
    arrivals = await batch_animals(batch_id)
    _protocol, release_id = await work_protocol(client, headers, farm_id, batch_id)
    assert (await task_row(ccpp)).status == "PENDING"

    holder = get_sessionmaker()()
    await holder.execute(select(Task.id).where(Task.id == ccpp).with_for_update())
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as release_client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
        ) as dose_client,
    ):
        dosing = asyncio.create_task(
            dose_client.post(
                "/api/health/events",
                json={
                    "scope": "bucket",
                    "bucket": "FOUNDATION",
                    "expected_animal_ids": adults,
                    "type": "VACCINE",
                    "disease_target": "CCPP",
                    "product_name": "Round dose",
                    "task_id": ccpp,
                },
                headers=headers,
            )
        )
        releasing: asyncio.Task[httpx.Response] | None = None
        try:
            await wait_for_lock_waiters(1)
            releasing = asyncio.create_task(
                release_client.post(f"/api/tasks/{release_id}/complete", headers=headers)
            )
            await wait_for_lock_waiters(2)
            await holder.rollback()
            async with asyncio.timeout(20):
                dosed = await dosing
                released = await releasing
        finally:
            await holder.rollback()
            await holder.close()
            for pending in (dosing, releasing):
                if pending is not None and not pending.done():
                    pending.cancel()

    assert dosed.status_code == 201, dosed.text
    assert released.status_code == 200, released.text
    joined = await targets(ccpp)
    if set(arrivals) <= set(joined):
        assert (await task_row(ccpp)).status == "PENDING"
        assert await catch_up_rounds(farm_id) == []
    else:
        assert (await task_row(ccpp)).status == "DONE"
        (catch_up,) = await catch_up_rounds(farm_id)
        assert catch_up.title_args is not None
        assert catch_up.title_args["components"] == ["CCPP"]
        assert catch_up.title_args["source_task_ids"] == [ccpp]
        assert set(await targets(catch_up.id)) == set(arrivals)
