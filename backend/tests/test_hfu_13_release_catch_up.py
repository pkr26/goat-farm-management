"""hfu-13: a released batch is caught up for every herd round it sat out.

hfu-02 caught up CCPP/HS on release only from a DONE/VERIFIED whole-herd
round *declared* (farm-local snapshot date) on or after the batch's arrival,
and joined the batch to a round only while it was still PENDING. A batch
bought after a round's snapshot while that round was still open therefore got
the dose if the herd was slow (the round still PENDING at release, joined) and
nothing if the herd was quick (the round closed first): no other path asks a
quarantine animal for CCPP, so the batch went a year without it. The round
panel meanwhile promised the release would take care of it, and its count
disappeared once the round closed.

Now a closed whole-herd round is a source when it ran while the batch was on
the farm: declared on or after the arrival, or still open on the arrival day
(closed, farm time, on or after it). The panel counts a closed round's
quarantine animals by the day it closed (a SKIPPED round, which the herd sat
out too, by its snapshot day) and says a SKIPPED round leaves them to a later
round. When an open whole-herd round declaring the component lists every
released animal (last year's CCPP round still PENDING), the release joins
them there and still issues the catch-up round (health-fu-01 re-baseline:
hfu-13's D4 rule left the dose to that round alone, and a skip of it left
the batch unasked until the next cycle); a dose recorded in either counts in
both.

Every business date is pinned through ``FarmCalendar`` (the farm's ``today``
in every app module), snapshots through a pinned ``utcnow`` in
health_rounds, and the instant a round closes through a pinned ``utcnow`` in
services/tasks: the round's ``completed_at`` is the fact this rule reads.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from unittest.mock import patch

import httpx
import pytest

from app import utils as app_utils
from app.db import get_sessionmaker
from app.models import User
from app.services.health_rounds import add_released_animals_to_open_rounds
from app.utils import business_date

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import farm_tasks, make_animal, purchase_batch
from .test_hfu_02_independent import declare_round
from .test_hfu_02_release_rounds import (
    CCPP_TITLE,
    ET,
    ET_HS_TITLE,
    HS,
    batch_animals,
    catch_up_rounds,
    counts,
    coverage,
    dose,
    herd,
    herd_round,
    ist_morning,
    owner_id,
    release_reason,
    required_components,
    targets,
    task_row,
    work_protocol,
)
from .type_helpers import Headers, JsonObject, json_int, json_object

# The spec's scenario: the 1 January 2027 CCPP round, a 3-head batch bought on
# 5 January (pre-Bakrid stocking), the herd dosed 8-10 January, the release
# on 19 February (day 46; the release falls due on day 45, 18 February).
DECLARED = date(2027, 1, 1)
BOUGHT = date(2027, 1, 5)
CLOSED = date(2027, 1, 10)
RELEASED = date(2027, 2, 19)

_REAL_TODAY = app_utils.today
IST_OFFSET = timedelta(hours=5, minutes=30)


@dataclass
class FarmCalendar:
    """The farm's business date, as every app module reads it."""

    day: date

    def today(self, timezone_name: str = app_utils.DEFAULT_BUSINESS_TIMEZONE) -> date:
        del timezone_name
        return self.day


@pytest.fixture()
def calendar(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
    """Pin ``today`` in every loaded app module (the app is built by ``client``)."""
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
    return datetime(day.year, day.month, day.day, hour, minute) - IST_OFFSET


@contextmanager
def round_closes_at(instant: datetime | None) -> Iterator[None]:
    """The instant a round this request completes records as ``completed_at``."""
    if instant is None:
        yield
        return
    with patch("app.services.tasks.utcnow", return_value=instant):
        yield


async def dose_listed(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_ids: list[int],
    component: str,
    on: date,
    *,
    closes_at: datetime | None = None,
) -> None:
    """Record a round's component for some of the pen's listed animals."""
    with round_closes_at(closes_at):
        recorded = await client.post(
            "/api/health/events",
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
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


async def exclude(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_ids: list[int]
) -> None:
    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": animal_ids, "reason": "Lame, the vet said after recovery"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text


async def progress(client: httpx.AsyncClient, headers: Headers, task_id: int) -> JsonObject:
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    return json_object(read.json())


async def release_batch(
    client: httpx.AsyncClient,
    headers: Headers,
    calendar: FarmCalendar,
    farm_id: int,
    batch_id: int,
    day: date,
) -> None:
    """Work the batch's 45-day protocol on its due days, then release it on ``day``."""
    calendar.day = day
    _events, release_id = await work_protocol(client, headers, farm_id, batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text


@dataclass
class Scenario:
    headers: Headers
    farm_id: int
    herd: list[int]
    ccpp: int
    batch_id: int
    arrivals: list[int]


async def ccpp_round_closed_after_purchase(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> Scenario:
    """The spec's scenario up to the round's close: declared 1 Jan for the
    herd, a batch bought 5 Jan while it is open, the herd dosed 8, 9 and
    10 Jan, and the round DONE on 10 Jan (farm time)."""
    calendar.day = DECLARED
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=3)
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=DECLARED,
        snapshot_at=ist_morning(DECLARED),
    )
    assert set(await targets(ccpp)) == set(adults)
    calendar.day = BOUGHT
    batch_id = await purchase_batch(client, headers, BOUGHT, count=3)
    arrivals = await batch_animals(batch_id)
    assert len(arrivals) == 3
    for day, animal_id in zip((date(2027, 1, 8), date(2027, 1, 9), CLOSED), adults, strict=True):
        calendar.day = day
        await dose_listed(
            client,
            headers,
            ccpp,
            [animal_id],
            "CCPP",
            day,
            closes_at=ist(CLOSED, 17) if day == CLOSED else None,
        )
    closed = await task_row(ccpp)
    assert closed.status == "DONE"
    assert closed.completed_at is not None
    assert business_date(closed.completed_at) == CLOSED
    return Scenario(headers, farm_id, adults, ccpp, batch_id, arrivals)


# ---------------------------------------------------------------------------
# D1: the batch bought while the round was open
# ---------------------------------------------------------------------------
async def test_batch_bought_while_the_round_was_open_is_caught_up_when_it_closed_first(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The spec's scenario: the release on 19 Feb puts exactly one CCPP
    catch-up round on the board for the three, pre-credited (the vet's
    CCPP dose to one of them in quarantine counts), and a replayed release
    adds no second one."""
    scenario = await ccpp_round_closed_after_purchase(client, calendar)
    vet_dosed = scenario.arrivals[0]
    # quarantine-v2 round A, repair 1 re-baseline (S2): the vet's CCPP comes
    # after the batch's day-4 drench.
    await seed_quarantine_drench(scenario.batch_id)
    calendar.day = date(2027, 1, 25)
    vet_dose = await dose(client, scenario.headers, vet_dosed, "CCPP", date(2027, 1, 25))

    await release_batch(
        client, scenario.headers, calendar, scenario.farm_id, scenario.batch_id, RELEASED
    )

    (catch_up,) = await catch_up_rounds(scenario.farm_id)
    assert catch_up.status == "PENDING"
    assert catch_up.due_date == RELEASED
    assert catch_up.title_args == {
        "batch_id": scenario.batch_id,
        "components": ["CCPP"],
        # health-07: CCPP's own first-dose age (its placeholder 3 months).
        "min_age_months": 3,
        "source_task_ids": [scenario.ccpp],
        "due_date": RELEASED.isoformat(),
    }
    assert await required_components(catch_up.id) == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(scenario.arrivals)
    assert await coverage(catch_up.id) == {(vet_dosed, "CCPP"): vet_dose}
    assert await counts(catch_up.id) == (3, 0, 1, 2)
    # The source round is history: it is not reopened or re-listed.
    assert set(await targets(scenario.ccpp)) == set(scenario.herd)

    async with get_sessionmaker()() as db:
        user = await db.get(User, await owner_id(scenario.farm_id))
        assert (
            await add_released_animals_to_open_rounds(
                db, scenario.farm_id, scenario.batch_id, scenario.arrivals, RELEASED, user
            )
            == []
        )
        await db.commit()
    assert [task.id for task in await catch_up_rounds(scenario.farm_id)] == [catch_up.id]


async def test_closed_round_panel_counts_a_batch_bought_before_it_closed_and_promises_the_catch_up(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """On 20 Jan the closed round still counts the three (bought 5 Jan, before
    it closed) and says the release catches them up. A second batch bought on
    15 Jan, after it closed, was never on the farm for it: not counted, and
    its own release gets no catch-up."""
    scenario = await ccpp_round_closed_after_purchase(client, calendar)
    calendar.day = date(2027, 1, 15)
    later = await purchase_batch(client, scenario.headers, date(2027, 1, 15), count=2)
    assert len(await batch_animals(later)) == 2

    calendar.day = date(2027, 1, 20)
    panel = await progress(client, scenario.headers, scenario.ccpp)
    assert panel["task_status"] == "DONE"
    assert panel["quarantine_animals"] == 3
    assert panel["quarantine_joins_on_release"] is True

    await release_batch(
        client, scenario.headers, calendar, scenario.farm_id, scenario.batch_id, RELEASED
    )
    (catch_up,) = await catch_up_rounds(scenario.farm_id)
    assert set(await targets(catch_up.id)) == set(scenario.arrivals)
    calendar.day = date(2027, 3, 1)
    panel = await progress(client, scenario.headers, scenario.ccpp)
    assert panel["quarantine_animals"] == 0

    await release_batch(
        client, scenario.headers, calendar, scenario.farm_id, later, date(2027, 3, 1)
    )
    assert [task.id for task in await catch_up_rounds(scenario.farm_id)] == [catch_up.id]


@pytest.mark.parametrize(
    ("closed_at", "is_source"),
    [
        # 23:30 IST on 4 Jan: closed the evening before the batch arrived.
        (ist(date(2027, 1, 4), 23, 30), False),
        # 00:15 IST on 5 Jan, still 4 Jan in UTC: open on the arrival day.
        (ist(date(2027, 1, 5), 0, 15), True),
    ],
    ids=["closed-the-evening-before-arrival", "closed-just-after-midnight-on-arrival-day"],
)
async def test_the_close_is_judged_by_the_farm_local_date_and_the_panel_agrees(
    client: httpx.AsyncClient, calendar: FarmCalendar, closed_at: datetime, is_source: bool
) -> None:
    calendar.day = DECLARED
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=2)
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=DECLARED,
        snapshot_at=ist_morning(DECLARED),
    )
    calendar.day = date(2027, 1, 4)
    await dose_listed(client, headers, ccpp, adults, "CCPP", date(2027, 1, 4), closes_at=closed_at)
    assert (await task_row(ccpp)).status == "DONE"
    calendar.day = BOUGHT
    batch_id = await purchase_batch(client, headers, BOUGHT, count=3)
    arrivals = await batch_animals(batch_id)

    calendar.day = date(2027, 1, 20)
    panel = await progress(client, headers, ccpp)
    assert panel["quarantine_animals"] == (3 if is_source else 0)

    await release_batch(client, headers, calendar, farm_id, batch_id, RELEASED)

    issued = await catch_up_rounds(farm_id)
    if is_source:
        (catch_up,) = issued
        assert set(await targets(catch_up.id)) == set(arrivals)
    else:
        assert issued == []


async def test_a_round_declared_and_closed_before_arrival_still_owes_nothing(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """Declared 15 Dec, DONE 16 Dec, batch bought 20 Dec: it waits for the
    next cycle like any later purchase, and the closed round never counts it."""
    calendar.day = date(2026, 12, 15)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=2)
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=date(2026, 12, 15),
        snapshot_at=ist_morning(date(2026, 12, 15)),
    )
    calendar.day = date(2026, 12, 16)
    await dose_listed(
        client,
        headers,
        ccpp,
        adults,
        "CCPP",
        date(2026, 12, 16),
        closes_at=ist(date(2026, 12, 16), 18),
    )
    calendar.day = date(2026, 12, 20)
    batch_id = await purchase_batch(client, headers, date(2026, 12, 20), count=3)

    calendar.day = date(2027, 1, 2)
    assert (await progress(client, headers, ccpp))["quarantine_animals"] == 0

    await release_batch(client, headers, calendar, farm_id, batch_id, date(2027, 2, 3))

    assert await catch_up_rounds(farm_id) == []
    assert not set(await batch_animals(batch_id)) & set(await targets(ccpp))


# ---------------------------------------------------------------------------
# D2: a SKIPPED round promises no catch-up
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("closing", "joins"), [("skip", False), ("dose", True)])
async def test_a_started_round_the_herd_skipped_leaves_the_batch_to_a_later_round(
    client: httpx.AsyncClient, calendar: FarmCalendar, closing: str, joins: bool
) -> None:
    """A SKIPPED round is never a source (the herd sat it out too), so its
    panel says a later round lists the batch; a DONE round still promises the
    catch-up. Both count the batch that was in quarantine on the snapshot."""
    calendar.day = date(2026, 12, 20)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=2)
    batch_id = await purchase_batch(client, headers, date(2026, 12, 20), count=3)
    calendar.day = DECLARED
    ccpp = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=DECLARED,
        snapshot_at=ist_morning(DECLARED),
    )
    calendar.day = date(2027, 1, 12)
    if closing == "skip":
        with round_closes_at(ist(date(2027, 1, 12), 9)):
            skipped = await client.post(
                f"/api/tasks/{ccpp}/skip", json={"reason": "Vaccine out of stock"}, headers=headers
            )
        assert skipped.status_code == 200, skipped.text
    else:
        await dose_listed(
            client,
            headers,
            ccpp,
            adults,
            "CCPP",
            date(2027, 1, 12),
            closes_at=ist(date(2027, 1, 12), 9),
        )

    calendar.day = date(2027, 1, 20)
    panel = await progress(client, headers, ccpp)
    assert panel["task_status"] == ("SKIPPED" if closing == "skip" else "DONE")
    assert panel["quarantine_animals"] == 3
    assert panel["quarantine_joins_on_release"] is joins

    await release_batch(client, headers, calendar, farm_id, batch_id, date(2027, 2, 3))
    assert len(await catch_up_rounds(farm_id)) == (1 if joins else 0)


# ---------------------------------------------------------------------------
# D4 (reverted by health-fu-01): last year's round still open asks the same
# dose, and the catch-up round asks it too
# ---------------------------------------------------------------------------
@dataclass
class TwoSeasons:
    headers: Headers
    farm_id: int
    last_year: int
    this_year: int
    batch_id: int
    arrivals: list[int]


async def last_years_ccpp_round_still_open(
    client: httpx.AsyncClient, calendar: FarmCalendar, bought: date
) -> TwoSeasons:
    """Last January's CCPP round is still PENDING (one adult never dosed).
    This January's CCPP round is declared on 1 Jan, that adult excluded (lame),
    and the others dosed: DONE on 10 Jan, while the batch is in quarantine."""
    calendar.day = date(2026, 1, 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adults = await herd(client, headers, count=3)
    last_year = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=date(2026, 1, 1),
        snapshot_at=ist_morning(date(2026, 1, 1)),
    )
    calendar.day = date(2026, 1, 5)
    await dose_listed(client, headers, last_year, adults[:2], "CCPP", date(2026, 1, 5))
    assert (await task_row(last_year)).status == "PENDING"

    batch_id: int | None = None
    if bought < DECLARED:
        calendar.day = bought
        batch_id = await purchase_batch(client, headers, bought, count=3)
    calendar.day = DECLARED
    this_year = await herd_round(
        farm_id,
        title_key="ccpp_round",
        title=CCPP_TITLE,
        snapshot_day=DECLARED,
        snapshot_at=ist_morning(DECLARED),
    )
    assert set(await targets(this_year)) == set(adults)
    if batch_id is None:
        calendar.day = bought
        batch_id = await purchase_batch(client, headers, bought, count=3)
    calendar.day = date(2027, 1, 8)
    await exclude(client, headers, this_year, [adults[2]])
    calendar.day = CLOSED
    await dose_listed(
        client, headers, this_year, adults[:2], "CCPP", CLOSED, closes_at=ist(CLOSED, 17)
    )
    assert (await task_row(this_year)).status == "DONE"
    assert (await task_row(last_year)).status == "PENDING"
    return TwoSeasons(
        headers, farm_id, last_year, this_year, batch_id, await batch_animals(batch_id)
    )


@pytest.mark.parametrize(
    "bought",
    [date(2026, 12, 20), BOUGHT],
    ids=["bought-before-this-years-round", "bought-while-this-years-round-was-open"],
)
async def test_an_open_round_asking_the_same_dose_takes_the_batch_and_the_catch_up_still_asks(
    client: httpx.AsyncClient, calendar: FarmCalendar, bought: date
) -> None:
    """The release joins the batch to last year's open CCPP round, and
    still issues the CCPP catch-up for this year's closed round.
    health-fu-01 re-baseline: under hfu-13's D4 rule the open round took the
    batch with no catch-up round, so a skip of that year-old overdue duty
    left nothing asking the batch for CCPP until the next January
    (test_health_fu_01_release_catch_up.py)."""
    seasons = await last_years_ccpp_round_still_open(client, calendar, bought)
    await release_batch(
        client, seasons.headers, calendar, seasons.farm_id, seasons.batch_id, RELEASED
    )

    joined = await targets(seasons.last_year)
    assert set(seasons.arrivals) <= set(joined)
    for animal_id in seasons.arrivals:
        assert joined[animal_id].inclusion_reason == release_reason(seasons.batch_id)
    assert (await task_row(seasons.last_year)).status == "PENDING"
    (catch_up,) = await catch_up_rounds(seasons.farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == ["CCPP"]
    assert catch_up.title_args["source_task_ids"] == [seasons.this_year]
    assert set(await targets(catch_up.id)) == set(seasons.arrivals)
    ccpp_duties = [
        task
        for task in await farm_tasks(seasons.farm_id)
        if task.status == "PENDING" and task.category == "VACCINE" and task.animal_id is None
    ]
    assert [task.id for task in ccpp_duties] == sorted([seasons.last_year, catch_up.id])


async def test_an_open_round_settles_no_component_of_a_merged_catch_up(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The open CCPP round takes the batch for CCPP; this year's CCPP round
    and an ET + HS round both closed during the quarantine, so the catch-up
    asks CCPP and HS and names both sources, at the more inclusive age gate
    (CCPP's none). health-fu-01 re-baseline: under hfu-13's D4 rule the open
    round settled CCPP and the catch-up asked HS alone, from the ET + HS
    round only, gated at 4 months."""
    seasons = await last_years_ccpp_round_still_open(client, calendar, date(2026, 12, 20))
    calendar.day = date(2027, 1, 12)
    et_hs = await herd_round(
        seasons.farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2027, 1, 12),
        snapshot_at=ist_morning(date(2027, 1, 12)),
    )
    listed = sorted(await targets(et_hs))
    for component in (ET, HS):
        await dose_listed(
            client,
            seasons.headers,
            et_hs,
            listed,
            component,
            date(2027, 1, 12),
            closes_at=ist(date(2027, 1, 12), 18),
        )
    assert (await task_row(et_hs)).status == "DONE"

    await release_batch(
        client, seasons.headers, calendar, seasons.farm_id, seasons.batch_id, RELEASED
    )

    (catch_up,) = await catch_up_rounds(seasons.farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == ["CCPP", HS]
    assert catch_up.title_args["source_task_ids"] == sorted([seasons.this_year, et_hs])
    # health-07: the oldest gate of the merged sources (HS's 4 months).
    assert catch_up.title_args["min_age_months"] == 4
    assert await required_components(catch_up.id) == ["CCPP", HS]
    assert set(await targets(catch_up.id)) == set(seasons.arrivals)
    assert set(seasons.arrivals) <= set(await targets(seasons.last_year))


async def test_an_open_round_missing_one_released_animal_leaves_the_catch_up_to_ask_all(
    client: httpx.AsyncClient, calendar: FarmCalendar
) -> None:
    """The vet added one batch animal to an open CCPP camp round during the
    quarantine and then excluded it there. That round no longer asks it, so
    CCPP stays owed: the catch-up round lists the whole batch, and its dose
    counts for the camp round too, so nobody doses the other two twice."""
    scenario = await ccpp_round_closed_after_purchase(client, calendar)
    calendar.day = date(2027, 1, 20)
    # An adult bought straight into the herd keeps the camp round open.
    newcomer = json_int((await make_animal(client, scenario.headers, "BOUGHT-DIRECT"))["id"])
    camp = await declare_round(
        scenario.farm_id,
        title_key=None,
        title="CCPP camp round",
        snapshot_day=date(2027, 1, 20),
        title_args={},
    )
    hand_listed = scenario.arrivals[0]
    # quarantine-v2 round A, repair 1 re-baseline (S3): an addition comes a
    # week or more after the batch's recorded day-4 drench.
    await seed_quarantine_drench(scenario.batch_id)
    added = await client.post(
        f"/api/health/rounds/{camp}/targets",
        json={
            "animal_ids": [hand_listed],
            "reason": "Vet camp",
            "quarantine_acknowledged": True,
        },
        headers=scenario.headers,
    )
    assert added.status_code == 200, added.text
    await exclude(client, scenario.headers, camp, [hand_listed])

    assert (await task_row(camp)).status == "PENDING"

    await release_batch(
        client, scenario.headers, calendar, scenario.farm_id, scenario.batch_id, RELEASED
    )

    (catch_up,) = await catch_up_rounds(scenario.farm_id)
    assert catch_up.title_args is not None
    assert catch_up.title_args["components"] == ["CCPP"]
    assert set(await targets(catch_up.id)) == set(scenario.arrivals)
    assert set(await targets(camp)) == {*scenario.herd, newcomer, *scenario.arrivals}
    # quarantine-v2 round A, repair 1 re-baseline (S8, amendment A1): no
    # vaccine on the release day; the catch-up doses them the next day.
    calendar.day = RELEASED + timedelta(days=1)
    await dose_listed(
        client, scenario.headers, catch_up.id, scenario.arrivals, "CCPP", calendar.day
    )
    assert (await task_row(catch_up.id)).status == "DONE"
    camp_coverage = await coverage(camp)
    caught_up = await coverage(catch_up.id)
    for animal_id in scenario.arrivals[1:]:
        assert camp_coverage[(animal_id, "CCPP")] == caught_up[(animal_id, "CCPP")]
    assert (await task_row(camp)).status == "PENDING"
