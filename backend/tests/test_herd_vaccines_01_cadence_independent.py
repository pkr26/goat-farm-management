"""herd-vaccines-01-cadence, independent tests (verification rounds 1 and 2).

The cluster derives the whole-herd vaccine calendar from
herd_series.WHOLE_HERD_SERIES (FMD on 1 March and 1 September, the 1 May
round asking ET only, PPR and Goat Pox on 15 December), deletes the
anniversary PPR round, and gives a farm with no 15 December round yet its
first PPR and Goat Pox rounds at its 1st and 15th vaccination sessions (the
15th only in February, June, August and October; none from 17 November),
each listing the goats no earlier first round (not skipped) listed and no
other open round asks, and issued only when one of them is not covered by the
reach rule. These tests aim at what the implementer's own files do not reach:

* the session rule for every day of two years, and the next first-round day
  the gap report reads, against an independent derivation;
* a farm whose goats are recorded across a whole year and swept on every
  session: each goat is asked once, at the first session after she is
  recorded, nothing comes from 17 November, and the 15 December rounds credit
  the doses the first rounds gave;
* two first rounds of one programme open at once when a batch is released
  (I5: no goat on two non-skipped first rounds of one programme);
* a first round still open when the 15 December round comes: each list
  names the other (also asked by), and one dose recorded through the record
  route closes the goat's ask on both lists;
* a service recorded while a first round is open: the sweep's refresh defers
  the doe, and the record route refuses her with 409 VACCINE_DEFERRED unless
  'Vaccinated anyway' is ticked;
* the probe that decides whether a first round is issued honours the
  juvenile credit rule (register Q1: a PPR or goat pox dose given under
  6 months counts only while the animal is under 7 months);
* goats left out of a first round (not fit, or by hand) are owed at the next
  session and never listed by a later first round; a doe held off an open
  first goat pox round is owed after kidding + 14;
* a second dose put off into June (a juvenile-only kid) is held on the
  June first rounds and every other list until October;
* a Bakrid lot male on a 1 May 2027 first round is held and asked on
  Bakrid + 7 (register CAL-BAKRID);
* a kid on October's second-dose round is left to it by the 15 October first
  round;
* a PENDING 15 December row stops first rounds; a batch's row of the series
  key does not; a December issued late on a session day stops that same
  sweep's first rounds;
* retention keeps a first round (and who it listed) past the terminal purge;
* the gap report on a day after 15 December names that day's series round;
* the notes revision over rows it must not touch.

Every business date is pinned (herd_round_deferrals_helpers.pin_day /
pin_routes); dates the API must accept as past are in 2026.

Verification round 2 (the round-1 repair: health_rounds.first_round_hold_clause,
a person's 'Not eligible' or 'No dose owed' outlives a skip) adds:

* the field guide's remedy for a doe the vet left out as 'Not eligible' whose
  pregnancy is then recorded, on a farm where no first round opens for her:
  the guide's fallback ('declare a PPR or goat pox round for her') must be
  something the owner can do in the app;
* a decision on a list the owner then skipped still holds her (any status),
  the owed rule agrees, and the 15 December round asks her again;
* the owner's add by hand of a held goat is recorded through the record
  route (RI12 does not refuse it), closes her ask, and holds her after;
* a voided dose neither stops a farm's first round nor is credited on it;
* two sweeps of one session at the same moment issue one first round each;
* daily sweeps (twice a day) from October to January issue every first and
  series round once, on its day;
* a farm going live between 16 and 31 December gets that month's
  15 December rounds at its first sweep; goats recorded after it are counted
  as additions and the owner's add by hand puts them on the list.
"""

from __future__ import annotations

import asyncio
import os
import re
import runpy
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import asyncpg
import httpx
import pytest
from sqlalchemy import func, select, update

from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthEvent,
    HealthRound,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    TaskStatus,
)
from app.services import retention
from app.services.bakrid_guard import bakrid_catch_up_day, no_vaccine_from
from app.services.cadence import first_round_session, next_first_round_day
from app.services.dashboard import next_bakrid_date
from app.services.health_rounds import add_released_animals_to_open_rounds
from app.services.retention import run_retention_sweep
from app.services.screening.s3 import ScreeningStorage

from . import herd_round_deferrals_helpers as hrd
from . import herd_vaccines_01_helpers as hv
from .conftest import ADMIN_URL, BACKEND_DIR, TEST_DB, database_direct_url
from .dated_repeats_helpers import close, coverage, credit, deferrals, dose, goat
from .test_cadence import seed_purchase_batch
from .type_helpers import Headers

D = date
PPR = hv.PPR
GOAT_POX = hv.GOAT_POX
LIVE = (PPR, GOAT_POX)
FIRST_KEYS = {PPR: hv.PPR_FIRST, GOAT_POX: hv.GOAT_POX_FIRST}
SERIES_KEYS = {PPR: hv.PPR_KEY, GOAT_POX: hv.GOAT_POX_KEY}
WORM_CHECK_MONTHS = frozenset({2, 6, 8, 10})
SCRIPT = BACKEND_DIR / "scripts" / "report_vaccination_gaps.py"
PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def _coming_15_december(day: date) -> date:
    """The 15 December round on or after ``day``."""
    this_year = D(day.year, 12, 15)
    return this_year if day <= this_year else D(day.year + 1, 12, 15)


def _is_session(day: date) -> bool:
    """The register's first-round days, derived here without the app: a 1st
    or a 15th, the 15th only in a worm-check month, and never while the
    coming 15 December round is 28 days away or less."""
    if day.day not in (1, 15):
        return False
    if day.day == 1 and day.month in WORM_CHECK_MONTHS:
        return False
    return (_coming_15_december(day) - day).days > 28


async def _first_round_on(farm_id: int, programme: str, session: date) -> Task | None:
    found = [
        task
        for task in await hv.rounds(farm_id, FIRST_KEYS[programme])
        if task.title_args.get("session") == session.isoformat()
    ]
    assert len(found) <= 1, found
    return found[0] if found else None


async def _first_rounds(farm_id: int, programme: str) -> list[tuple[str, set[int]]]:
    """(session, listed goats) of every first round of ``programme``."""
    return [
        (str(task.title_args.get("session")), await hv.listed(task))
        for task in await hv.rounds(farm_id, FIRST_KEYS[programme])
    ]


async def _covered(task: Task, programme: str) -> set[int]:
    return {animal for animal, component in await coverage(task) if component == programme}


async def _record_round(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    programme: str,
    animal_ids: list[int],
    on: date,
) -> list[dict[str, Any]]:
    """Review and record one vaccine of a herd round for the FOUNDATION pen,
    as the crew does (bucket scope, the round's component)."""
    reviewed = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": programme,
            "event_date": on.isoformat(),
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert sorted(reviewed.json()["target_animal_ids"]) == sorted(animal_ids), reviewed.text
    recorded = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": sorted(animal_ids),
            "type": "VACCINE",
            "disease_target": programme,
            "schedule_template_name": programme,
            "product_name": f"{programme} vaccine",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    rows: list[dict[str, Any]] = recorded.json()
    return rows


async def _status(task: Task) -> str:
    return (await hrd.task_of(task.id)).status


async def _purchase_adult_males(
    client: httpx.AsyncClient, headers: Headers, on: date, *, count: int
) -> int:
    """A purchase batch of 2-year-old males (stub animals in quarantine with
    the protocol): past every kids' round's catch-up window, so on release
    the whole-herd rounds are theirs."""
    response = await client.post(
        "/api/purchases/new",
        json={
            "date": on.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": count,
            "avg_age_months": 24,
            "create_animals": True,
            "sex": "M",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    batch_id = response.json()["id"]
    assert isinstance(batch_id, int)
    return batch_id


async def _vaccine_events(animal_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .where(HealthEvent.animal_id == animal_id, HealthEvent.type == "VACCINE")
                )
            ).scalar_one()
        )


# ---------------------------------------------------------------------------
# The session rule, every day of two years
# ---------------------------------------------------------------------------
def test_first_round_sessions_for_every_day_of_two_years_match_the_register() -> None:
    """R16, I17: first_round_session is true exactly on the derived days, the
    same for PPR and goat pox, and next_first_round_day (what the gap report
    tells the owner) is the first of them on or after the day, or None when
    the 15 December round comes first."""
    horizon = _days(D(2027, 1, 1), D(2029, 12, 31))
    expected = sorted(day for day in horizon if _is_session(day))
    assert [day for day in expected if day.year == 2027] == [
        D(2027, 1, 1),
        D(2027, 1, 15),
        D(2027, 2, 15),
        D(2027, 3, 1),
        D(2027, 3, 15),
        D(2027, 4, 1),
        D(2027, 4, 15),
        D(2027, 5, 1),
        D(2027, 5, 15),
        D(2027, 6, 15),
        D(2027, 7, 1),
        D(2027, 7, 15),
        D(2027, 8, 15),
        D(2027, 9, 1),
        D(2027, 9, 15),
        D(2027, 10, 15),
        D(2027, 11, 1),
        D(2027, 11, 15),
    ]
    checked = _days(D(2027, 1, 1), D(2028, 12, 31))
    for programme in LIVE:
        assert [day for day in checked if first_round_session(day, programme)] == [
            day for day in expected if day <= D(2028, 12, 31)
        ], programme
        for day in checked:
            following = next(session for session in expected if session >= day)
            wanted = following if following < _coming_15_december(day) else None
            assert next_first_round_day(day, programme) == wanted, (programme, day)


# ---------------------------------------------------------------------------
# A herd recorded across a whole year
# ---------------------------------------------------------------------------
async def test_a_herd_recorded_through_the_year_is_asked_once_at_its_next_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5, R16, I5, I8, I17 end to end: goats recorded on 2 January,
    15 January (after that session's sweep), 20 February, 2 June,
    16 November and 1 December 2027, the farm swept on every 1st and 15th of
    the year. Each of the first four is listed once, by the first round of
    the first session after she was recorded (15 January, 15 February: the
    15th in a worm-check month, 1 March, 15 June); a same-day re-sweep
    issues nothing more; no first round comes on a session with no new goat,
    or from 17 November; the 15 December rounds list every goat and credit
    the dose the first round gave."""
    headers, farm_id = await hv.farm(client)
    first = await hv.adult(client, headers, "YR-1")
    await hv.stocked(farm_id, D(2027, 1, 2))
    goats = {first: D(2027, 1, 2)}
    later = {
        D(2027, 2, 20): "YR-2",
        D(2027, 6, 2): "YR-3",
        D(2027, 11, 16): "YR-4",
        D(2027, 12, 1): "YR-5",
    }
    hv.no_young_stock_rounds(monkeypatch)
    sweep_days = sorted(
        {D(2027, 1, 2)}
        | {day for day in _days(D(2027, 1, 2), D(2027, 12, 15)) if day.day in (1, 15)}
        | set(later)
    )
    for day in sweep_days:
        if day in later:
            goats[await hv.adult(client, headers, later[day], recorded=day)] = day
        await hrd.sweep(monkeypatch, farm_id, day)
        if day == D(2027, 1, 2):
            for key in FIRST_KEYS.values():
                assert await hv.rounds(farm_id, key) == [], "2 January is no session"
        if day == D(2027, 1, 15):
            # The crew gives the first goat both vaccines that day; the
            # rounds close.
            for programme in LIVE:
                await dose(farm_id, first, programme, day)
            for task in await credit(farm_id, [first], day):
                await close(task)
            # A goat recorded after the session's sweep waits for the next
            # session (1 February is a worm-check 1st: the 15th).
            goats[await hv.adult(client, headers, "YR-1B", recorded=day)] = day
            await hrd.sweep(monkeypatch, farm_id, day)
            for programme in LIVE:
                assert await _first_rounds(farm_id, programme) == [("2027-01-15", {first})], (
                    programme
                )
        if day == D(2027, 3, 1):
            for programme in LIVE:
                march = await _first_round_on(farm_id, programme, day)
                assert march is not None
                progress = await client.get(f"/api/health/rounds/{march.id}", headers=headers)
                assert progress.status_code == 200, progress.text
                # Goats an earlier first round listed are not 'left to the
                # kids' rounds'.
                assert progress.json()["young_stock_animals"] == 0
    ids = sorted(goats)
    assert len(ids) == 6 and ids[0] == first
    for programme in LIVE:
        assert await _first_rounds(farm_id, programme) == [
            ("2027-01-15", {ids[0]}),
            ("2027-02-15", {ids[1]}),
            ("2027-03-01", {ids[2]}),
            ("2027-06-15", {ids[3]}),
        ], programme
        (series,) = await hv.rounds(farm_id, SERIES_KEYS[programme])
        assert series.due_date == D(2027, 12, 15)
        assert await hv.listed(series) == set(ids)
        assert await _covered(series, programme) == {first}
    # Nothing PPR- or goat-pox-shaped came on any other day.
    for key in (*FIRST_KEYS.values(), *SERIES_KEYS.values()):
        for task in await hv.rounds(farm_id, key):
            assert task.due_date in {
                D(2027, 1, 15),
                D(2027, 2, 15),
                D(2027, 3, 1),
                D(2027, 6, 15),
                D(2027, 12, 15),
            }, (key, task.due_date)
    # R2, I3: across the whole year no list asked HS, CCPP or anthrax, and the
    # May round asked ET alone.
    async with get_sessionmaker()() as db:
        asked = (
            await db.execute(
                select(Task.title_key, HealthRound.required_components)
                .join(HealthRound, HealthRound.task_id == Task.id)
                .where(Task.farm_id == farm_id)
            )
        ).all()
    assert asked
    for title_key, components in asked:
        assert not {
            "Haemorrhagic Septicaemia (HS)",
            "CCPP",
            "Anthrax",
        } & set(components), (title_key, components)
        if title_key == hv.ET_KEY:
            assert list(components) == [hv.ET]


# ---------------------------------------------------------------------------
# I5 under a release, with two first rounds open
# ---------------------------------------------------------------------------
async def test_a_batch_released_while_two_first_rounds_are_open_joins_only_one_of_them(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5, I5: the 15 March and 1 April first rounds are both still open
    when a batch bought on 21 March is released on 5 May; each released goat
    joins exactly one first round of each programme (the release join reads
    the first-round clause), and no herd goat is on two."""
    headers, farm_id = await hv.farm(client)
    herd_1 = await hv.adult(client, headers, "I5-A1")
    await hv.stocked(farm_id, D(2027, 3, 10))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    herd_2 = await hv.adult(client, headers, "I5-A2", recorded=D(2027, 3, 20))
    hrd.pin_routes(monkeypatch, D(2027, 3, 21))
    batch_id = await _purchase_adult_males(client, headers, D(2027, 3, 21), count=2)
    async with get_sessionmaker()() as db:
        arrivals = sorted(
            (
                await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        )
    assert len(arrivals) == 2
    for arrival in arrivals:
        await hv.recorded_on(arrival, D(2027, 3, 21))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    for programme in LIVE:
        rounds = await hv.rounds(farm_id, FIRST_KEYS[programme])
        assert [task.title_args["session"] for task in rounds] == ["2027-03-15", "2027-04-01"]
        assert [await hv.listed(task) for task in rounds] == [{herd_1}, {herd_2}]
    for arrival in arrivals:
        await hrd.set_bucket(arrival, "MALE_KIDS", moved_on=D(2027, 5, 5))
    async with get_sessionmaker()() as db:
        await add_released_animals_to_open_rounds(
            db, farm_id, batch_id, arrivals, D(2027, 5, 5), None
        )
        await db.commit()
    for programme in LIVE:
        rounds = await hv.rounds(farm_id, FIRST_KEYS[programme])
        assert all(task.status == TaskStatus.PENDING.value for task in rounds)
        listed: Counter[int] = Counter()
        for task in rounds:
            listed.update(await hv.listed(task))
        assert {animal: listed[animal] for animal in (herd_1, herd_2, *arrivals)} == {
            herd_1: 1,
            herd_2: 1,
            arrivals[0]: 1,
            arrivals[1]: 1,
        }, programme


# ---------------------------------------------------------------------------
# A first round still open on 15 December: one dose closes both asks
# ---------------------------------------------------------------------------
async def test_one_dose_recorded_on_an_open_first_round_closes_the_15_december_ask_too(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5, R7 (no second dose): the 15 November 2026 first rounds are still
    open when the 15 December rounds list the same goat. A PPR dose recorded
    through the record route on the first round credits the 15 December PPR
    round; a goat pox dose recorded on the 15 December round credits the
    first goat pox round. Every list closes and the goat got one dose of
    each."""
    headers, farm_id = await hv.farm(client)
    goat_id = await hv.adult(client, headers, "OVL-1")
    await hv.stocked(farm_id, D(2026, 11, 1))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2026, 11, 15))
    firsts = {
        programme: await _first_round_on(farm_id, programme, D(2026, 11, 15)) for programme in LIVE
    }
    await hrd.sweep(monkeypatch, farm_id, D(2026, 12, 15))
    series: dict[str, Task] = {}
    for programme in LIVE:
        found = firsts[programme]
        assert found is not None and found.status == TaskStatus.PENDING.value
        (series[programme],) = await hv.rounds(farm_id, SERIES_KEYS[programme])
        assert goat_id in await hv.listed(found)
        assert goat_id in await hv.listed(series[programme])
    first_ppr, first_pox = firsts[PPR], firsts[GOAT_POX]
    assert first_ppr is not None and first_pox is not None
    # hfu-04's marker on both lists: the crew sees the other ask and gives
    # the dose once.
    for here, there, programme in (
        (series[PPR], first_ppr, PPR),
        (first_ppr, series[PPR], PPR),
        (series[GOAT_POX], first_pox, GOAT_POX),
        (first_pox, series[GOAT_POX], GOAT_POX),
    ):
        progress = await client.get(f"/api/health/rounds/{here.id}", headers=headers)
        assert progress.status_code == 200, progress.text
        (row,) = [item for item in progress.json()["targets"] if item["animal_id"] == goat_id]
        assert {(ask["task_id"], ask["component"]) for ask in row["also_asked_by"]} == {
            (there.id, programme)
        }, (here.title, row["also_asked_by"])
    day = hrd.pin_routes(monkeypatch, D(2026, 12, 16))
    await _record_round(client, headers, first_ppr.id, PPR, [goat_id], day)
    assert goat_id in await _covered(series[PPR], PPR)
    await _record_round(client, headers, series[GOAT_POX].id, GOAT_POX, [goat_id], day)
    assert goat_id in await _covered(first_pox, GOAT_POX)
    for task in (first_ppr, first_pox, series[PPR], series[GOAT_POX]):
        assert await _status(task) == TaskStatus.DONE.value, task.title
    assert await _vaccine_events(goat_id) == 2


# ---------------------------------------------------------------------------
# A reason that starts while a first round is open
# ---------------------------------------------------------------------------
async def test_a_service_recorded_while_a_first_round_is_open_defers_her_and_the_record_refuses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R8, I9 (HV-B41 on a first round): a doe on the open 1 March 2026 first
    rounds is served on 2 March; the 3 March sweep's refresh defers her
    (goat pox: LIVE_VACCINE_POSSIBLE_PREGNANCY; PPR, never vaccinated, at
    gestation day 1: EARLY_PREGNANCY); the record route refuses her with
    409 VACCINE_DEFERRED and writes nothing, and saves her dose only with
    'Vaccinated anyway'."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "MIDF-DOE")
    other = await hv.adult(client, headers, "MIDF-OK")
    buck = await hv.adult(client, headers, "MIDF-BUCK", sex="M")
    await hv.stocked(farm_id, D(2026, 2, 10))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2026, 3, 1))
    pox = await _first_round_on(farm_id, GOAT_POX, D(2026, 3, 1))
    ppr = await _first_round_on(farm_id, PPR, D(2026, 3, 1))
    assert pox is not None and ppr is not None
    assert {doe, other, buck} <= await hv.listed(pox)
    assert (doe, GOAT_POX) not in await deferrals(pox)
    await hrd.service(farm_id, doe, D(2026, 3, 2), outcome="PENDING", buck_id=buck)
    await hrd.sweep(monkeypatch, farm_id, D(2026, 3, 3))
    assert (await deferrals(pox))[(doe, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    assert (await deferrals(ppr))[(doe, PPR)].reason == "EARLY_PREGNANCY"
    assert doe not in await _covered(pox, GOAT_POX)
    day = hrd.pin_routes(monkeypatch, D(2026, 3, 3))
    body = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "expected_animal_ids": sorted([doe, other]),
        "type": "VACCINE",
        "disease_target": GOAT_POX,
        "schedule_template_name": GOAT_POX,
        "product_name": "Goat pox vaccine",
        "task_id": pox.id,
        "date": day.isoformat(),
    }
    refused = await client.post(EVENTS, json=body, headers=headers)
    assert hrd.deferred_refusal(refused) == {doe: "LIVE_VACCINE_POSSIBLE_PREGNANCY"}, refused.text
    assert await _vaccine_events(doe) == 0 and await _vaccine_events(other) == 0
    given = await client.post(
        EVENTS, json={**body, "vaccine_deferral_given_ids": [doe]}, headers=headers
    )
    assert given.status_code == 201, given.text
    assert {other, doe} <= await _covered(pox, GOAT_POX)


# ---------------------------------------------------------------------------
# The probe and the juvenile credit rule
# ---------------------------------------------------------------------------
async def test_a_goat_whose_only_dose_came_before_6_months_brings_a_first_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5, R7, I8 (register Q1's juvenile rule in the issue probe): the farm's
    one goat, 26 months old, had PPR only at 4 months (a juvenile dose: it
    counts only while she is under 7 months) and goat pox at 4 and 8 months
    (an adult dose within the 3-year reach). On 1 March 2027 a first PPR
    round lists her uncovered, and no first goat pox round is issued (the
    probe finds nobody uncovered)."""
    headers, farm_id = await hv.farm(client)
    doe = await goat(client, headers, "JUV-1", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, doe, PPR, D(2025, 5, 1))
    await dose(farm_id, doe, GOAT_POX, D(2025, 5, 1))
    await dose(farm_id, doe, GOAT_POX, D(2025, 9, 1))
    await hv.stocked(farm_id, D(2027, 2, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 1))
    ppr = await _first_round_on(farm_id, PPR, D(2027, 3, 1))
    assert ppr is not None, "a juvenile-only PPR dose must not count as covering an adult"
    assert doe in await hv.listed(ppr)
    assert doe not in await _covered(ppr, PPR)
    assert (doe, PPR) not in await deferrals(ppr)
    assert await hv.rounds(farm_id, hv.GOAT_POX_FIRST) == []


# ---------------------------------------------------------------------------
# Left out of a first round: owed at the next session, never listed again
# ---------------------------------------------------------------------------
async def test_goats_left_out_of_a_first_round_are_owed_at_the_next_session_never_relisted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5, R8, R18, pa-23 part 4 on the new list: on the 15 March 2027 first
    rounds a goat marked not fit on 12 March is deferred FITNESS (from
    26 March) and a goat left out by hand ('tag unreadable', OTHER) is
    excluded; the rounds close once the third goat is dosed. On 1 April the
    first rounds list only the goat recorded since, and the owed-dose round
    asks the other two for both vaccines."""
    headers, farm_id = await hv.farm(client)
    unfit = await hv.adult(client, headers, "OWE-UNFIT")
    missing = await hv.adult(client, headers, "OWE-MISSING")
    dosed = await hv.adult(client, headers, "OWE-DOSED")
    await hv.stocked(farm_id, D(2027, 3, 10))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.mark(farm_id, unfit, D(2027, 3, 12), ["FAMACHA_4_5"])
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    hrd.pin_routes(monkeypatch, D(2027, 3, 15))
    march: dict[str, Task] = {}
    for programme in LIVE:
        found = await _first_round_on(farm_id, programme, D(2027, 3, 15))
        assert found is not None
        march[programme] = found
        assert {unfit, missing, dosed} <= await hv.listed(found)
        row = (await deferrals(found))[(unfit, programme)]
        assert row.reason == "FITNESS" and row.give_from == D(2027, 3, 26)
        excluded = await hrd.exclude(client, headers, found.id, [missing], "Tag unreadable")
        assert excluded.status_code == 200, excluded.text
        await dose(farm_id, dosed, programme, D(2027, 3, 15))
    done = await credit(farm_id, [dosed], D(2027, 3, 15))
    assert {task.id for task in done} >= {task.id for task in march.values()}
    for task in march.values():
        await close(task)
    late = await hv.adult(client, headers, "OWE-LATE", recorded=D(2027, 3, 20))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    for programme in LIVE:
        april = await _first_round_on(farm_id, programme, D(2027, 4, 1))
        assert april is not None
        assert await hv.listed(april) == {late}, programme
        owed = await hrd.listed_for(farm_id, D(2027, 4, 1), programme)
        assert {unfit, missing} <= owed, programme
        assert not {dosed, late} & owed, programme


async def test_a_doe_held_off_an_open_first_goat_pox_round_is_owed_after_kidding_plus_14(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R8, R18, I9 (HV-B39's open-round doe; register CAL-GOAT-POX: owed
    after kidding + 14): a doe served on 14 January 2027 (scanned in kid) is
    held off the 15 March first goat pox round (and listed for PPR at
    gestation day 60, never vaccinated). The round is left open. She kids on
    13 June: the 15 June session does not ask her (her quiet period); the
    first session after kidding + 14, 1 July, asks her goat pox on the
    owed-dose round, and no first round lists her again."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "OPEN-DOE")
    buck = await hv.adult(client, headers, "OPEN-BUCK", sex="M")
    await hv.stocked(farm_id, D(2027, 1, 10))
    hv.no_young_stock_rounds(monkeypatch)
    record_id = await hrd.service(
        farm_id, doe, D(2027, 1, 14), expected=D(2027, 6, 13), buck_id=buck
    )
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    pox = await _first_round_on(farm_id, GOAT_POX, D(2027, 3, 15))
    ppr = await _first_round_on(farm_id, PPR, D(2027, 3, 15))
    assert pox is not None and ppr is not None
    assert (await deferrals(pox))[(doe, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    assert doe in await hv.listed(ppr) and (doe, PPR) not in await deferrals(ppr)
    await hrd.kidded(farm_id, doe, D(2027, 6, 13), record_id)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 6, 15))
    assert doe not in await hrd.listed_for(farm_id, D(2027, 6, 15), GOAT_POX)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 7, 1))
    assert doe in await hrd.listed_for(farm_id, D(2027, 7, 1), GOAT_POX)
    assert (await hrd.task_of(pox.id)).status == TaskStatus.PENDING.value
    for programme in LIVE:
        for session, listed in await _first_rounds(farm_id, programme):
            if session != "2027-03-15":
                assert doe not in listed, (programme, session)


async def test_a_second_dose_put_off_into_june_is_never_asked_before_october(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R17, I16 (HV-B38's owed second dose; register Q6, Q17: a second PPR or
    goat pox dose after a juvenile one, never June to September): a kid born
    1 October 2026, dosed PPR and goat pox at 4 months, is on May 2027's
    second-dose round; marked not fit on 20 May, her doses are owed from
    3 June. Swept on every session to 15 October: the 15 June first rounds
    (the farm has no 15 December round yet) list her but hold her
    (JUVENILE_SECOND_DOSE_SEASON, owed from 10 October), no list asks her
    PPR or goat pox from June to September without holding her, no owed
    round lists her then, and in October a list asks her."""
    headers, farm_id = await hv.farm(client)
    born = D(2026, 10, 1)
    kid = await goat(client, headers, "SEASON-KID", sex="F", born=born)
    adult = await hv.adult(client, headers, "SEASON-ADULT")
    # First recorded on 2 January 2027: no December 2026 round falls inside
    # the farm's floor, so its first rounds run through 2027.
    await hv.stocked(farm_id, D(2027, 1, 2))
    await hrd.et_course(farm_id, kid, born)
    await dose(farm_id, kid, "FMD", D(2027, 2, 10))
    await dose(farm_id, kid, "FMD", D(2027, 3, 10))
    for programme in LIVE:
        await dose(farm_id, kid, programme, D(2027, 2, 10))
        await dose(farm_id, adult, programme, D(2027, 1, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    second = [
        task
        for task in await hv.rounds(farm_id, "young_stock_second_dose_round")
        if task.title_args.get("month") == "May"
    ]
    assert len(second) == 1 and kid in await hv.listed(second[0])
    await hrd.mark(farm_id, kid, D(2027, 5, 20), ["FAMACHA_4_5"])
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 21))
    assert (await deferrals(second[0]))[(kid, PPR)].reason == "FITNESS"
    season = [
        day
        for day in _days(D(2027, 6, 1), D(2027, 9, 30))
        if day.day in (1, 15) or day == D(2027, 6, 10) or day == D(2027, 8, 10)
    ]
    for day in season:
        await hrd.sweep(monkeypatch, farm_id, day)
        for programme in LIVE:
            assert kid not in await hrd.listed_for(farm_id, day, programme), (programme, day)
    async with get_sessionmaker()() as db:
        summer_rounds = list(
            (
                await db.execute(
                    select(Task)
                    .join(HealthRoundTarget, HealthRoundTarget.task_id == Task.id)
                    .where(
                        Task.farm_id == farm_id,
                        HealthRoundTarget.animal_id == kid,
                        Task.due_date >= D(2027, 6, 1),
                        Task.due_date <= D(2027, 9, 30),
                    )
                )
            ).scalars()
        )
    june = {
        programme: await _first_round_on(farm_id, programme, D(2027, 6, 15)) for programme in LIVE
    }
    for programme, found in june.items():
        assert found is not None and kid in await hv.listed(found), programme
    assert {task.id for task in summer_rounds} >= {
        task.id for task in june.values() if task is not None
    }
    for task in summer_rounds:
        rows = await deferrals(task)
        async with get_sessionmaker()() as db:
            round_ = await db.get(HealthRound, task.id)
            assert round_ is not None
            components = set(round_.required_components)
        for programme in LIVE:
            if programme in components:
                held = rows.get((kid, programme))
                assert held is not None, (task.title, programme)
                assert held.reason == "JUVENILE_SECOND_DOSE_SEASON", (task.title, held.reason)
                assert held.give_from is not None and held.give_from >= D(2027, 10, 1)
        assert kid not in {animal for animal, _component in await coverage(task)}
    for day in (D(2027, 10, 1), D(2027, 10, 10), D(2027, 10, 15)):
        await hrd.sweep(monkeypatch, farm_id, day)
    october_second = [
        task
        for task in await hv.rounds(farm_id, "young_stock_second_dose_round")
        if task.title_args.get("month") == "October"
    ]
    asked_by_kids_round = bool(october_second) and kid in await hv.listed(october_second[0])
    if asked_by_kids_round:
        assert (kid, PPR) not in await deferrals(october_second[0])
    asked_owed = kid in await hrd.listed_for(farm_id, D(2027, 10, 15), PPR)
    assert asked_by_kids_round or asked_owed, "nobody asks her second dose in October"


# ---------------------------------------------------------------------------
# The Bakrid lot on a first round
# ---------------------------------------------------------------------------
async def test_a_bakrid_lot_male_on_a_may_2027_first_round_is_held_and_asked_on_bakrid_plus_7(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R8, R9, I18 (register CAL-BAKRID): Bakrid 2027 is 17 May (the embedded
    calendar), no vaccine for the Qurbani lot from 19 April. A farm first
    stocked on 20 April has its first rounds on 1 May: the lot male (15
    months on Bakrid day, never vaccinated) is on them, held by a
    BAKRID_VACCINE row owed on 24 May; the 15 May session's owed round does
    not ask him; the 24 May catch-up round asks him for PPR and goat pox. An
    adult outside the lot is listed and not held."""
    hrd.place_bakrid_calendar(monkeypatch)
    bakrid = next_bakrid_date(D(2027, 1, 1))
    assert bakrid is not None and bakrid.year == 2027
    catch_up = bakrid_catch_up_day(bakrid)
    assert no_vaccine_from(bakrid) < D(2027, 5, 1) < bakrid
    headers, farm_id = await hv.farm(client)
    lot = await goat(client, headers, "LOT-M1", sex="M", born=D(2026, 2, 1))
    adult = await hv.adult(client, headers, "LOT-ADULT")
    await hv.stocked(farm_id, D(2027, 4, 20))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    for programme in LIVE:
        found = await _first_round_on(farm_id, programme, D(2027, 5, 1))
        assert found is not None, programme
        assert {lot, adult} <= await hv.listed(found)
        rows = await deferrals(found)
        held = rows[(lot, programme)]
        assert held.reason == "BAKRID_VACCINE", programme
        assert held.give_from == catch_up, programme
        assert (adult, programme) not in rows
        assert lot not in await _covered(found, programme)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 15))
    for programme in LIVE:
        assert lot not in await hrd.listed_for(farm_id, D(2027, 5, 15), programme)
    await hrd.sweep(monkeypatch, farm_id, catch_up)
    for programme in LIVE:
        assert lot in await hrd.listed_for(farm_id, catch_up, programme), programme


# ---------------------------------------------------------------------------
# The kids' second-dose round keeps its kid
# ---------------------------------------------------------------------------
async def test_the_15_october_first_round_leaves_a_kid_to_the_open_second_dose_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Design 2b (first rounds run after the kids' rounds): a kid born 1 March
    2027, dosed PPR and goat pox at 4 months, is on October's second-dose
    round from the 10th; the 15 October first rounds (the 15th: a worm-check
    month) list the adult recorded on 1 October and leave the kid to the
    kids' round."""
    headers, farm_id = await hv.farm(client)
    kid = await goat(client, headers, "OCT-KID", sex="F", born=D(2027, 3, 1))
    for programme in LIVE:
        await dose(farm_id, kid, programme, D(2027, 7, 1))
    await hv.stocked(farm_id, D(2027, 3, 1))
    adult = await hv.adult(client, headers, "OCT-ADULT", recorded=D(2027, 10, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 10, 10))
    seconds = [
        task
        for task in await hv.rounds(farm_id, "young_stock_second_dose_round")
        if task.status == TaskStatus.PENDING.value
    ]
    second_dose_lists = [await hv.listed(task) for task in seconds]
    assert any(kid in listed for listed in second_dose_lists)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 10, 15))
    for programme in LIVE:
        found = await _first_round_on(farm_id, programme, D(2027, 10, 15))
        assert found is not None, programme
        listed = await hv.listed(found)
        assert adult in listed
        assert kid not in listed, programme


# ---------------------------------------------------------------------------
# Which rows stop the first rounds
# ---------------------------------------------------------------------------
async def test_a_pending_15_december_row_stops_first_rounds_and_a_batch_row_of_the_key_does_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5, I5: a PENDING (not yet worked) 15 December PPR row stops the PPR
    first rounds; a purchase batch's own duty carrying the goat pox series
    key is no herd round and stops nothing."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "STOP-1")
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hv.seed_series_row(farm_id, PPR, D(2026, 12, 15), status=TaskStatus.PENDING.value)
    batch_id = await seed_purchase_batch(farm_id, D(2026, 11, 1))
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title=f"[Batch #{batch_id}] " + hv.series_title(hv.GOAT_POX_KEY, D(2026, 12, 15)),
                title_key=hv.GOAT_POX_KEY,
                title_args={"month": "December", "year": 2026, "due_date": "2026-12-15"},
                due_date=D(2026, 12, 15),
                category="VACCINE",
                purchase_batch_id=batch_id,
                status=TaskStatus.DONE.value,
                completed_at=datetime(2026, 12, 15, 6, 0),
                auto_generated=True,
            )
        )
        await db.commit()
    hv.first_rounds_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 1, 15))
    assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
    (pox,) = await hv.rounds(farm_id, hv.GOAT_POX_FIRST)
    assert pox.title_args["session"] == "2027-01-15"


async def test_a_december_issued_late_on_a_session_day_brings_no_first_round_in_that_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R3, R5, I5 within one sweep: a farm stocked since 1 June 2026 with no
    December 2026 row is first swept on 15 January 2027, a session day. The
    sweep issues the missed December 2026 rounds late (due 31 December) and,
    seeing them, no first round, so no goat is asked PPR or goat pox twice;
    a second sweep that day adds nothing."""
    headers, farm_id = await hv.farm(client)
    goat_id = await hv.adult(client, headers, "LATE-DEC-1")
    await hv.stocked(farm_id, D(2026, 6, 1))
    hv.no_young_stock_rounds(monkeypatch)
    for _ in range(2):
        await hrd.sweep(monkeypatch, farm_id, D(2027, 1, 15))
    for programme in LIVE:
        (late,) = await hv.rounds(farm_id, SERIES_KEYS[programme])
        assert late.due_date == D(2026, 12, 31)
        assert late.title_args["month"] == "December" and late.title_args["year"] == 2026
        assert goat_id in await hv.listed(late)
        assert await hv.rounds(farm_id, FIRST_KEYS[programme]) == [], programme


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------
async def test_retention_keeps_a_first_round_past_the_terminal_purge_and_its_goat_stays_listed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B22 (R5, I5): a first round closed on 15 March 2027 outlives the
    terminal-task purge of 1 May 2028 (413 days later; first-round keys are
    cadence herd series), with its snapshot, so the 1 May 2028 sweep (no
    15 December row in this fixture) lists its goat on no new first round.
    An ordinary duty closed the same day is purged by the same sweep."""
    monkeypatch.setattr(ScreeningStorage, "delete_permanently", lambda _storage, _keys: None)
    headers, farm_id = await hv.farm(client)
    goat_id = await hv.adult(client, headers, "RET-1")
    await hv.stocked(farm_id, D(2027, 3, 10))
    hv.first_rounds_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    march = [await _first_round_on(farm_id, programme, D(2027, 3, 15)) for programme in LIVE]
    ids = [task.id for task in march if task is not None]
    assert len(ids) == 2
    closed_at = datetime(2027, 3, 15, 4, 30)  # 10:00 IST
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id.in_(ids))
            .values(status=TaskStatus.DONE.value, completed_at=closed_at)
        )
        ordinary = Task(
            farm_id=farm_id,
            title="Fix the shed gate",
            due_date=D(2027, 3, 15),
            category="OTHER",
            status=TaskStatus.DONE.value,
            completed_at=closed_at,
        )
        db.add(ordinary)
        await db.commit()
        ordinary_id = ordinary.id
    monkeypatch.setattr(retention, "utcnow", lambda: datetime(2028, 5, 1, 6, 30))
    async with get_sessionmaker()() as db:
        await run_retention_sweep(db, Settings(environment="development", s3_bucket="test-bucket"))
    async with get_sessionmaker()() as db:
        assert await db.get(Task, ordinary_id) is None, "the purge did not run"
        for task_id in ids:
            assert await db.get(Task, task_id) is not None
            assert await db.get(HealthRound, task_id) is not None
            assert await db.get(HealthRoundTarget, (task_id, goat_id)) is not None
    await hrd.sweep(monkeypatch, farm_id, D(2028, 5, 1))
    for programme in LIVE:
        assert await _first_rounds(farm_id, programme) == [("2027-03-15", {goat_id})]


# ---------------------------------------------------------------------------
# The gap report after 15 December
# ---------------------------------------------------------------------------
async def test_the_gap_report_names_that_days_15_december_round_for_a_farm_stocked_after_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R4, R16, HV-B25: a farm first stocked on 16 December 2027 with no
    15 December row: the gap report's next herd round for PPR and goat pox is
    that day's series round (the sweep issues it now), not 1 January's first
    round, and the sweep bears it out; on 1 January 2028 no first round
    comes."""
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_hv01_independent")
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "GAP16-1")
    await hv.stocked(farm_id, D(2027, 12, 16))
    async with get_sessionmaker()() as db:
        found = await script["next_herd_rounds"](db, farm_id, D(2027, 12, 16), LIVE)
    for programme in LIVE:
        assert (found[programme].on, found[programme].title_key) == (
            D(2027, 12, 16),
            SERIES_KEYS[programme],
        ), programme
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 16))
    for programme in LIVE:
        (series,) = await hv.rounds(farm_id, SERIES_KEYS[programme])
        assert series.due_date == D(2027, 12, 16)
        assert series.title_args["month"] == "December" and series.title_args["year"] == 2027
    await hrd.sweep(monkeypatch, farm_id, D(2028, 1, 1))
    for programme in LIVE:
        assert await hv.rounds(farm_id, FIRST_KEYS[programme]) == []


# ---------------------------------------------------------------------------
# The notes revision over rows it must not touch
# ---------------------------------------------------------------------------
REVISION = "c9e1a3b5d7f0"
PARENT = "b9d1f3a5c7e2"


def _notes_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / f"{REVISION}_vaccine_note_needle_rule.py"
    spec = spec_from_file_location("hv01_independent_notes_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _admin(sql: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


async def _alembic(database: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    url = database_direct_url(database).replace("postgresql://", "postgresql+asyncpg://", 1)
    env["GOATFARM_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    return await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


async def _all_notes(connection: asyncpg.Connection) -> dict[str, str | None]:
    rows = await connection.fetch("SELECT name, timing_note FROM vaccine_templates ORDER BY name")
    return {str(row["name"]): row["timing_note"] for row in rows}


async def test_the_notes_revision_never_touches_rows_it_was_not_guarded_on() -> None:
    """I14 over realistic pre-existing rows: at the parent revision the seven
    names hold their earlier seeded notes, except Tetanus (TT) (already the
    new note, typed by hand) and HS (its earlier note with a trailing space);
    farm-made templates hold the earlier PPR and ET notes word for word, one
    template has no note, and the untouched programmes (FMD, Black Quarter)
    hold theirs. The upgrade rewrites exactly the five guarded rows and
    widens the column; the downgrade restores exactly those five and
    Tetanus (TT) (it holds the new note), leaves every other row as it was,
    and narrows the column again."""
    module = _notes_migration()
    database = f"{TEST_DB}_hv01ind_notes"
    assert re.fullmatch(r"[A-Za-z0-9_]+", database) and "_test" in database
    await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    await _admin(f'CREATE DATABASE "{database}"')
    notes: dict[str, tuple[str, str]] = module.NOTES
    before: dict[str, str | None] = {name: earlier for name, (earlier, _new) in notes.items()}
    before["Tetanus (TT)"] = notes["Tetanus (TT)"][1]
    before["Haemorrhagic Septicaemia (HS)"] = notes["Haemorrhagic Septicaemia (HS)"][0] + " "
    before["Our PPR booster"] = notes["PPR"][0]
    before["Our ET (farm copy)"] = notes["Enterotoxaemia (ET)"][0]
    before["Our dip"] = None
    before["FMD"] = (
        "Kids at 4 months with PPR and Goat Pox, booster 4 weeks later; then every 6 months "
        "(1 March, 1 September). 1 ml deep into the neck muscle; goat vaccine kept at 2–8 °C, "
        "never frozen; a new needle for every goat."
    )
    before["Black Quarter"] = (
        "Advisory only: a cattle and sheep disease, seldom of goats. Not given on this farm."
    )
    rewritten = {"Enterotoxaemia (ET)", "PPR", "Goat Pox", "Anthrax", "ET + TT pre-kidding"}
    url = database_direct_url(database)
    try:
        result = await _alembic(database, "upgrade", PARENT)
        assert result.returncode == 0, result.stdout + result.stderr
        connection = await asyncpg.connect(url)
        try:
            for name, note in before.items():
                await connection.execute(
                    "INSERT INTO vaccine_templates (name, timing_note) VALUES ($1, $2)", name, note
                )
        finally:
            await connection.close()

        result = await _alembic(database, "upgrade", REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"rewrote {len(rewritten)} vaccine template note(s)" in result.stdout + result.stderr
        connection = await asyncpg.connect(url)
        try:
            after = await _all_notes(connection)
            width = await connection.fetchval(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_name = 'vaccine_templates' AND column_name = 'timing_note'"
            )
        finally:
            await connection.close()
        assert width == 500
        assert set(after) == set(before)
        for name, note in before.items():
            expected = notes[name][1] if name in rewritten else note
            assert after[name] == expected, name

        result = await _alembic(database, "downgrade", PARENT)
        assert result.returncode == 0, result.stdout + result.stderr
        connection = await asyncpg.connect(url)
        try:
            restored = await _all_notes(connection)
            width = await connection.fetchval(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_name = 'vaccine_templates' AND column_name = 'timing_note'"
            )
        finally:
            await connection.close()
        assert width == 255
        for name, note in before.items():
            expected = notes[name][0] if name == "Tetanus (TT)" else note
            assert restored[name] == expected, name
    finally:
        await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


# ---------------------------------------------------------------------------
# A person's decision on a first round that is then skipped
# ---------------------------------------------------------------------------
async def test_a_decision_that_ended_a_dose_on_a_skipped_first_round_is_not_undone_by_the_next(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R18 and the plan's design 10(b) ('Not eligible (vet)' or 'No dose
    owed' still ends a goat's dose; docs/field-workflows.md P2 step 3): on the
    15 March 2027 first PPR round the vet leaves one goat out as 'Not
    eligible' and the owner another as 'No dose owed'; a third is left out as
    not found (OTHER). The owner then skips the round (no vaccine in stock),
    which puts it off. The 1 April first round lists the put-off goats again
    (the one not found, and the one nobody decided about), but it must not
    ask the two goats whose dose a person's decision ended: the skip of the
    list never undoes the vet's or the owner's decision about one goat (the
    owed rule reads such a waiver on any list, skipped or not)."""
    headers, farm_id = await hv.farm(client)
    vetted = await hv.adult(client, headers, "DEC-VET")
    waived = await hv.adult(client, headers, "DEC-OWNER")
    missing = await hv.adult(client, headers, "DEC-MISSING")
    plain = await hv.adult(client, headers, "DEC-PLAIN")
    await hv.stocked(farm_id, D(2027, 3, 10))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    hrd.pin_routes(monkeypatch, D(2027, 3, 15))
    march = await _first_round_on(farm_id, PPR, D(2027, 3, 15))
    assert march is not None
    assert {vetted, waived, missing, plain} <= await hv.listed(march)
    for animal_id, reason, kind in (
        (vetted, "Vet: not eligible for PPR", "NOT_ELIGIBLE"),
        (waived, "Had PPR at the camp, slip lost", "NO_DOSE_OWED"),
        (missing, "Not found in the pen", "OTHER"),
    ):
        left_out = await hrd.exclude(
            client, headers, march.id, [animal_id], reason, exclusion_kind=kind
        )
        assert left_out.status_code == 200, left_out.text
    await hv.skip(march)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await _first_round_on(farm_id, PPR, D(2027, 4, 1))
    assert april is not None
    listed = await hv.listed(april)
    assert {missing, plain} <= listed, "a skipped first round is put off"
    async with get_sessionmaker()() as db:
        april_exclusions = {
            int(row.animal_id)
            for row in (
                await db.execute(
                    select(HealthRoundExclusion).where(HealthRoundExclusion.task_id == april.id)
                )
            ).scalars()
        }
    rows = await deferrals(april)
    asked = {
        animal for animal in listed if animal not in april_exclusions and (animal, PPR) not in rows
    }
    # What the crew is told to dose: the pen review of the 1 April list.
    hrd.pin_routes(monkeypatch, D(2027, 4, 1))
    reviewed = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": april.id,
            "round_component": PPR,
            "event_date": "2027-04-01",
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    to_dose = set(reviewed.json()["target_animal_ids"])
    assert vetted not in asked and vetted not in to_dose, (
        "the vet's 'Not eligible' was undone by the owner's skip",
        sorted(to_dose),
    )
    assert waived not in asked and waived not in to_dose, (
        "the owner's 'No dose owed' was undone by the skip",
        sorted(to_dose),
    )


# ---------------------------------------------------------------------------
# Verification round 2: the round-1 repair (first_round_hold_clause)
# ---------------------------------------------------------------------------
FIELD_GUIDE = BACKEND_DIR.parent / "docs" / "field-workflows.md"
V2_STOCKED = D(2027, 3, 10)
V2_MARCH_15 = D(2027, 3, 15)
V2_APRIL_1 = D(2027, 4, 1)
V2_APRIL_15 = D(2027, 4, 15)


def _v2_pin_breeding(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    """pin_routes, and the breeding route's and service's own clocks."""
    hrd.pin_routes(monkeypatch, day)

    def frozen(*_args: object, **_kwargs: object) -> date:
        return day

    for module in ("app.api.breeding", "app.services.breeding"):
        if hasattr(sys.modules.get(module), "today"):
            monkeypatch.setattr(f"{module}.today", frozen)


async def _v2_skip_by_route(client: httpx.AsyncClient, headers: Headers, task_id: int) -> None:
    """A person skips the duty through POST /api/tasks/{id}/skip."""
    resp = await client.post(
        f"/api/tasks/{task_id}/skip", json={"reason": "No vaccine in stock"}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    row = await hrd.task_of(task_id)
    assert row.status == TaskStatus.SKIPPED.value and row.skipped_by_id is not None


async def _v2_decide(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_id: int,
    kind: str,
    reason: str,
) -> None:
    resp = await hrd.exclude(client, headers, task_id, [animal_id], reason, exclusion_kind=kind)
    assert resp.status_code == 200, resp.text


async def _v2_owed(farm_id: int, animal_id: int) -> set[str]:
    """The programmes owed_doses owes this goat."""
    from app.services.health_rounds import owed_doses

    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[animal_id])
    return {programme for (animal, programme) in owed if animal == animal_id}


def _squashed(text: str) -> str:
    return " ".join(text.split())


async def test_the_field_guide_never_tells_the_owner_to_declare_a_round_the_app_cannot_make(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verification round 2 (the repair's crew text, docs/field-workflows.md
    P2 step 3 and go-live step 7; register CAL-GOAT-POX: a doe's goat pox is
    owed after kidding + 14). The vet leaves doe D out of both 15 March 2027
    first rounds as 'Not eligible' (she may be in kid); the other goat is
    dosed, so both rounds close. On 16 March the owner records D's pregnancy
    (an estimated service on 1 December 2026). The guide then says: 'record
    her pregnancy, then add her by hand to the next first round (when none is
    open, declare a PPR or goat pox round for her)'. No first round opens on
    1 or 15 April (D is held and nobody else is uncovered), so there is no
    round to add her to; and the owner cannot declare a vaccine round: the
    duty route refuses a VACCINE duty, and the only duty she can make (OTHER)
    is no vaccine list (its round cannot be started). Nothing owes D's PPR or
    goat pox after kidding, and the guide's fallback cannot be followed: the
    owner is told to make a round the app has no way to make."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "V2-GUIDE-DOE")
    other = await hv.adult(client, headers, "V2-GUIDE-OTHER", sex="M")
    await hv.stocked(farm_id, V2_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, V2_MARCH_15)
    hrd.pin_routes(monkeypatch, V2_MARCH_15)
    for programme in LIVE:
        march = await _first_round_on(farm_id, programme, V2_MARCH_15)
        assert march is not None, programme
        assert {doe, other} <= await hv.listed(march)
        await _v2_decide(client, headers, march.id, doe, "NOT_ELIGIBLE", "Vet: in kid, not today")
        await dose(farm_id, other, programme, V2_MARCH_15)
    for task in await credit(farm_id, [other], V2_MARCH_15):
        await close(task)
    for programme in LIVE:
        march = await _first_round_on(farm_id, programme, V2_MARCH_15)
        assert march is not None and await _status(march) == TaskStatus.DONE.value, programme
    # The owner records her pregnancy (expected kidding 30 April 2027).
    _v2_pin_breeding(monkeypatch, D(2027, 3, 16))
    from .test_breeding_unrecorded_service import recorded

    pregnancy = await recorded(client, headers, doe, D(2026, 12, 1), D(2027, 3, 16))
    record_id = pregnancy["id"]
    assert isinstance(record_id, int)
    # 'add her by hand to the next first round': none opens.
    for day in (V2_APRIL_1, V2_APRIL_15):
        await hrd.sweep(monkeypatch, farm_id, day)
        for programme in LIVE:
            assert await _first_round_on(farm_id, programme, day) is None, (programme, day)
    # '(when none is open, declare a PPR or goat pox round for her)'.
    hrd.pin_routes(monkeypatch, V2_APRIL_15)
    declared = await client.post(
        "/api/tasks",
        json={
            "title": "PPR and goat pox round for V2-GUIDE-DOE",
            "due_date": V2_APRIL_15.isoformat(),
            "category": "VACCINE",
        },
        headers=headers,
    )
    if declared.status_code == 201:
        # A later release lets a farm declare a vaccine duty: the remedy exists.
        return
    assert declared.status_code == 422, declared.text
    made = await client.post(
        "/api/tasks",
        json={
            "title": "PPR and goat pox round for V2-GUIDE-DOE",
            "due_date": V2_APRIL_15.isoformat(),
            "category": "OTHER",
        },
        headers=headers,
    )
    assert made.status_code == 201, made.text
    started = await client.post(f"/api/health/rounds/{made.json()['id']}/start", headers=headers)
    assert started.status_code == 404, started.text
    # She kids on 30 April: from kidding + 14 nothing asks or owes her PPR or
    # goat pox (the 15 May session, the 15 June one: a worm-check month).
    await hrd.kidded(farm_id, doe, D(2027, 4, 30), record_id)
    for day in (D(2027, 5, 15), D(2027, 6, 15)):
        await hrd.sweep(monkeypatch, farm_id, day)
        for programme in LIVE:
            assert await _first_round_on(farm_id, programme, day) is None, (programme, day)
            assert doe not in await hrd.listed_for(farm_id, day, programme), (programme, day)
    assert not {PPR, GOAT_POX} & await _v2_owed(farm_id, doe)
    guide = _squashed(FIELD_GUIDE.read_text(encoding="utf-8")).lower()
    assert "declare a ppr or goat pox round" not in guide, (
        "docs/field-workflows.md tells the owner to 'declare a PPR or goat pox round for her' "
        "when no first round is open, but the app has no way to declare a vaccine round "
        "(POST /api/tasks refuses category VACCINE; an OTHER duty is no vaccine list), so a doe "
        "left out as 'Not eligible' whose pregnancy is then recorded is owed nothing after "
        "kidding and waits for the 15 December round"
    )


async def test_a_decision_on_a_list_the_owner_skipped_still_holds_her_off_the_first_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I19 (B), I22 ('in any status'), R18, RI12: males G and O are on the
    15 March 2027 first PPR round. A PPR round the farm declares the next day
    lists G, the vet leaves him out there as 'Not eligible' (a severe
    reaction to his last PPR dose), and the owner then skips that declared
    round and the first PPR round. The 1 April first PPR round lists O and
    not G; no owed list asks G for PPR on 1 or 15 April (a waiver on any list,
    skipped or not); the 15 December round lists G again, undeferred."""
    headers, farm_id = await hv.farm(client)
    held = await hv.adult(client, headers, "V2-SKIPDECL-G", sex="M")
    other = await hv.adult(client, headers, "V2-SKIPDECL-O", sex="M")
    await hv.stocked(farm_id, V2_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, V2_MARCH_15)
    first = await _first_round_on(farm_id, PPR, V2_MARCH_15)
    assert first is not None and {held, other} <= await hv.listed(first)
    # The declared round lists O too, so it is still open (and can be
    # skipped) once G is left out.
    declared = await hrd.declared_round(farm_id, [PPR], D(2027, 3, 16), [held, other])
    hrd.pin_routes(monkeypatch, D(2027, 3, 16))
    await _v2_decide(
        client,
        headers,
        declared,
        held,
        "NOT_ELIGIBLE",
        "Vet: severe reaction to his last PPR dose",
    )
    await _v2_skip_by_route(client, headers, declared)
    await _v2_skip_by_route(client, headers, first.id)
    await hrd.sweep(monkeypatch, farm_id, V2_APRIL_1)
    april = await _first_round_on(farm_id, PPR, V2_APRIL_1)
    assert april is not None
    assert await hv.listed(april) == {other}
    for session in (V2_APRIL_1, V2_APRIL_15):
        if session != V2_APRIL_1:
            await hrd.sweep(monkeypatch, farm_id, session)
        assert held not in await hrd.listed_for(farm_id, session, PPR), session
    assert PPR not in await _v2_owed(farm_id, held)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (series,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert held in await hv.listed(series)
    assert (held, PPR) not in await deferrals(series)


async def test_the_owners_hand_add_of_a_held_goat_is_recorded_and_holds_her_after(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I24, RI12 at the record route: the vet leaves V out of the 15 March
    2027 first PPR round as 'Not eligible' and the round is skipped; the
    1 April first round lists P only. The owner adds V by hand ('the vet
    re-examined her'); the pen review asks V and P and the crew's record of
    both is accepted (the decision came before this list took V in, so it
    does not end her ask here); the round closes with both covered; no first
    round comes on 15 April, and the 15 December round credits both doses."""
    headers, farm_id = await hv.farm(client)
    vetted = await hv.adult(client, headers, "V2-ADD-V")
    plain = await hv.adult(client, headers, "V2-ADD-P")
    await hv.stocked(farm_id, V2_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, V2_MARCH_15)
    hrd.pin_routes(monkeypatch, V2_MARCH_15)
    march = await _first_round_on(farm_id, PPR, V2_MARCH_15)
    assert march is not None and {vetted, plain} <= await hv.listed(march)
    await _v2_decide(
        client, headers, march.id, vetted, "NOT_ELIGIBLE", "Vet: sick on the day, not now"
    )
    await _v2_skip_by_route(client, headers, march.id)
    await hrd.sweep(monkeypatch, farm_id, V2_APRIL_1)
    hrd.pin_routes(monkeypatch, V2_APRIL_1)
    april = await _first_round_on(farm_id, PPR, V2_APRIL_1)
    assert april is not None and await hv.listed(april) == {plain}
    added = await client.post(
        f"/api/health/rounds/{april.id}/targets",
        json={"animal_ids": [vetted], "reason": "Vet re-examined her: give PPR"},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    rows = await _record_round(client, headers, april.id, PPR, [vetted, plain], V2_APRIL_1)
    assert {int(row["animal_id"]) for row in rows} == {vetted, plain}
    assert await _covered(april, PPR) == {vetted, plain}
    assert await _status(april) == TaskStatus.DONE.value
    await hrd.sweep(monkeypatch, farm_id, V2_APRIL_15)
    assert await _first_round_on(farm_id, PPR, V2_APRIL_15) is None
    assert vetted not in await hrd.listed_for(farm_id, V2_APRIL_15, PPR)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (series,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert {vetted, plain} <= await _covered(series, PPR)


async def test_a_voided_dose_neither_stops_a_first_round_nor_is_credited_on_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-09 on the new probe and snapshot (round_cohort_has_uncredited_member,
    live records only): the farm's one adult has a camp PPR dose of
    1 February 2027 that was voided (entered on the wrong goat) and a live
    goat pox dose the same day. On 15 March the first PPR round lists her
    uncovered; no first goat pox round comes (her live dose covers her)."""
    headers, farm_id = await hv.farm(client)
    adult = await hv.adult(client, headers, "V2-VOID-1")
    voided = await dose(farm_id, adult, PPR, D(2027, 2, 1))
    await dose(farm_id, adult, GOAT_POX, D(2027, 2, 1))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(HealthEvent)
            .where(HealthEvent.id == voided)
            .values(voided_at=datetime(2027, 2, 2, 6, 0), void_reason="Entered on the wrong goat")
        )
        await db.commit()
    await hv.stocked(farm_id, V2_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, V2_MARCH_15)
    ppr = await _first_round_on(farm_id, PPR, V2_MARCH_15)
    assert ppr is not None, "a voided dose stopped the first PPR round"
    assert adult in await hv.listed(ppr)
    assert adult not in await _covered(ppr, PPR)
    assert await _status(ppr) == TaskStatus.PENDING.value
    assert await _first_round_on(farm_id, GOAT_POX, V2_MARCH_15) is None


async def test_two_sweeps_of_one_session_at_the_same_moment_issue_one_first_round_each(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I5 under concurrency: two sweeps of 15 March 2027 run at once (the
    background sweep and a second worker); the farm's sweep lock serialises
    them, so each programme has one first round for the session, listing
    both goats once."""
    headers, farm_id = await hv.farm(client)
    goats = {
        await hv.adult(client, headers, "V2-RACE-1"),
        await hv.adult(client, headers, "V2-RACE-2"),
    }
    await hv.stocked(farm_id, V2_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    hrd.pin_day(monkeypatch, V2_MARCH_15)
    from .test_cadence import run_ensure

    await asyncio.gather(run_ensure(farm_id), run_ensure(farm_id))
    for programme in LIVE:
        rounds = await hv.rounds(farm_id, FIRST_KEYS[programme])
        assert [task.title_args.get("session") for task in rounds] == ["2027-03-15"], programme
        assert await hv.listed(rounds[0]) == goats, programme


async def test_daily_sweeps_from_october_to_january_issue_each_round_once_on_its_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R3, R5, R16, I5, I6, I8, I17 under the background sweep's real rhythm
    (twice a day, every day): a farm first stocked on 20 October 2027 (A),
    with goats recorded on 3 November (B), 18 November (C) and 16 December
    (E). The first rounds come on 1 November (A) and 15 November (B) only;
    nothing PPR- or goat-pox-shaped comes on any other day; the 15 December
    rounds come once each, that day, listing A, B and C; no first round comes
    after them (1 January 2028 included); no FMD or ET round of a month
    before the farm's first goat is issued late."""
    headers, farm_id = await hv.farm(client)
    goat_a = await hv.adult(client, headers, "V2-DAY-A")
    await hv.stocked(farm_id, D(2027, 10, 20))
    hv.no_young_stock_rounds(monkeypatch)
    arrivals = {
        D(2027, 11, 3): "V2-DAY-B",
        D(2027, 11, 18): "V2-DAY-C",
        D(2027, 12, 16): "V2-DAY-E",
    }
    recorded: dict[str, int] = {"V2-DAY-A": goat_a}
    for day in _days(D(2027, 10, 20), D(2028, 1, 3)):
        if day in arrivals:
            recorded[arrivals[day]] = await hv.adult(client, headers, arrivals[day], recorded=day)
        await hrd.sweep(monkeypatch, farm_id, day)
        await hrd.sweep(monkeypatch, farm_id, day)
    goat_b, goat_c = recorded["V2-DAY-B"], recorded["V2-DAY-C"]
    for programme in LIVE:
        assert await _first_rounds(farm_id, programme) == [
            ("2027-11-01", {goat_a}),
            ("2027-11-15", {goat_b}),
        ], programme
        (series,) = await hv.rounds(farm_id, SERIES_KEYS[programme])
        assert series.due_date == D(2027, 12, 15), programme
        assert (series.title_args["month"], series.title_args["year"]) == ("December", 2027)
        assert await hv.listed(series) == {goat_a, goat_b, goat_c}, programme
    for key in (*FIRST_KEYS.values(), *SERIES_KEYS.values()):
        for task in await hv.rounds(farm_id, key):
            assert task.due_date in {D(2027, 11, 1), D(2027, 11, 15), D(2027, 12, 15)}, (
                key,
                task.due_date,
            )
    assert await hv.rounds(farm_id, hv.FMD_KEY) == []
    assert await hv.rounds(farm_id, hv.ET_KEY) == []


async def test_goats_recorded_after_a_late_december_first_sweep_can_join_its_15_december_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R3, R15 (a new farm going live between 16 and 31 December): the
    first sweep after the first goat is recorded issues that month's
    15 December rounds at once (the current month), listing only her. Two
    goats recorded later that day are on neither round and no first round
    comes for them (the farm holds its 15 December rounds); each round's
    panel counts them as available additions, and the owner's add by hand
    puts them on the list the crew is told to dose."""
    headers, farm_id = await hv.farm(client)
    first = await hv.adult(client, headers, "V2-LATE-1")
    await hv.stocked(farm_id, D(2027, 12, 20))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 20))
    later = {
        await hv.adult(client, headers, "V2-LATE-2", recorded=D(2027, 12, 20)),
        await hv.adult(client, headers, "V2-LATE-3", recorded=D(2027, 12, 20)),
    }
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 20))
    await hrd.sweep(monkeypatch, farm_id, D(2028, 1, 1))
    hrd.pin_routes(monkeypatch, D(2028, 1, 1))
    for programme in LIVE:
        (series,) = await hv.rounds(farm_id, SERIES_KEYS[programme])
        assert series.due_date == D(2027, 12, 20), programme
        assert await hv.listed(series) == {first}, programme
        assert await hv.rounds(farm_id, FIRST_KEYS[programme]) == [], programme
        panel = await client.get(f"/api/health/rounds/{series.id}", headers=headers)
        assert panel.status_code == 200, panel.text
        assert panel.json()["available_additions"] == len(later), programme
        added = await client.post(
            f"/api/health/rounds/{series.id}/targets",
            json={"animal_ids": sorted(later), "reason": "Recorded after the round was declared"},
            headers=headers,
        )
        assert added.status_code == 200, added.text
        reviewed = await client.post(
            PREVIEW,
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "task_id": series.id,
                "round_component": programme,
                "event_date": "2028-01-01",
            },
            headers=headers,
        )
        assert reviewed.status_code == 200, reviewed.text
        assert set(reviewed.json()["target_animal_ids"]) == {first, *later}, programme


# ---------------------------------------------------------------------------
# Verification round 3: the round-2 remedies, run through the real routes
# ---------------------------------------------------------------------------
V3_CHECK = "/api/health/events/vaccine-deferral-check"
V3_STOCKED = D(2027, 3, 10)
V3_MARCH_15 = D(2027, 3, 15)
V3_APRIL_1 = D(2027, 4, 1)
V3_APRIL_15 = D(2027, 4, 15)


async def _v3_bucket(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        row = await db.get(Animal, animal_id)
        assert row is not None
        return str(row.current_bucket)


async def _v3_to_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    programme: str,
    on: date,
    bucket: str,
) -> set[int]:
    """Who the crew is told to dose in ``bucket``: the round's pen review (a
    400, nobody left to dose there, is the empty set)."""
    resp = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": programme,
            "event_date": on.isoformat(),
        },
        headers=headers,
    )
    if resp.status_code == 400:
        return set()
    assert resp.status_code == 200, resp.text
    return {int(item) for item in resp.json()["target_animal_ids"]}


async def _v3_record_pen(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    programme: str,
    bucket: str,
    animal_ids: set[int],
    on: date,
) -> httpx.Response:
    """The crew's record of the round's vaccine for the reviewed goats of one pen."""
    return await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": sorted(animal_ids),
            "type": "VACCINE",
            "disease_target": programme,
            "schedule_template_name": programme,
            "product_name": f"{programme} vaccine",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )


async def _v3_form(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str, on: date
) -> dict[str, str | None]:
    """What her own record's vaccine form names before the dose: {reason:
    owed-from day} of the one deferral rule for ``programme`` on ``on`` (empty:
    the form lets the vet dose her)."""
    resp = await client.post(
        V3_CHECK,
        json={
            "type": "VACCINE",
            "animal_id": animal_id,
            "schedule_template_name": programme,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["applies"] is True, body
    return {str(item["reason"]): item["give_from"] for item in body["deferrals"]}


async def _v3_own_record(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str, on: date
) -> httpx.Response:
    """The vet's dose on the goat's own record (no list linked)."""
    return await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "schedule_template_name": programme,
            "disease_target": programme,
            "product_name": f"{programme} vaccine",
            "date": on.isoformat(),
        },
        headers=headers,
    )


async def _v3_owed_from(farm_id: int, animal_id: int) -> dict[str, date | None]:
    """{programme: owed-from day} owed_doses owes this goat."""
    from app.services.health_rounds import owed_doses

    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[animal_id])
    return {
        programme: entry.give_from
        for (animal, programme), entry in owed.items()
        if animal == animal_id
    }


@pytest.mark.parametrize(
    "adult_ppr_dose",
    [None, D(2023, 1, 10)],
    ids=["never-vaccinated-for-ppr", "adult-ppr-dose-on-record"],
)
async def test_a_held_doe_added_to_an_open_first_round_is_judged_as_a_doe_in_kid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, adult_ppr_dose: date | None
) -> None:
    """Verification round 3, the round-2 remedy text (docs/field-workflows.md
    P2 step 3): 'if a first round of that vaccine is open and does not list
    her, add her to it by hand: it judges her as a doe in kid, leaving her out
    of a dose she may not have now and owing it from kidding + 14'; and 'the
    form names the reason ... and when her dose is owed'.

    Doe D is on the 15 March 2027 first rounds; the vet leaves her out as 'Not
    eligible' (she may be in kid) and the male there is dosed, so both rounds
    close. On 16 March the owner records her pregnancy from an estimated
    service on 1 February 2027 (expected kidding 1 July). Goat L, recorded on
    20 March, brings the 1 April first rounds, which do not list D; the owner
    adds her to both by hand. On 1 April D is at gestation day 59:

    * goat pox: left out (LIVE_VACCINE_POSSIBLE_PREGNANCY: register
      CAL-GOAT-POX), owed from 15 July 2027 (kidding + 14), and her own
      record's form names that reason and that day;
    * PPR, never vaccinated: asked, since register Q17 allows a doe with no
      adult PPR dose from day 42 to 89, and the crew's record of it on the
      round is saved and counted;
    * PPR, with an adult dose on record (January 2023, past its reach): left
      out (PPR_POSSIBLE_PREGNANCY: a previously vaccinated doe waits while she
      may be in kid) and owed from 15 July."""
    from .test_breeding_unrecorded_service import recorded

    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "V3-HELD-DOE")
    male = await hv.adult(client, headers, "V3-HELD-MALE", sex="M")
    if adult_ppr_dose is not None:
        await dose(farm_id, doe, PPR, adult_ppr_dose)
    await hv.stocked(farm_id, V3_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, V3_MARCH_15)
    hrd.pin_routes(monkeypatch, V3_MARCH_15)
    for programme in LIVE:
        march = await _first_round_on(farm_id, programme, V3_MARCH_15)
        assert march is not None, programme
        assert {doe, male} <= await hv.listed(march), programme
        assert doe not in await _covered(march, programme), programme
        await _v2_decide(
            client, headers, march.id, doe, "NOT_ELIGIBLE", "Vet: may be in kid, not today"
        )
        await dose(farm_id, male, programme, V3_MARCH_15)
    for task in await credit(farm_id, [male], V3_MARCH_15):
        await close(task)
    for programme in LIVE:
        march = await _first_round_on(farm_id, programme, V3_MARCH_15)
        assert march is not None and await _status(march) == TaskStatus.DONE.value, programme
    _v2_pin_breeding(monkeypatch, D(2027, 3, 16))
    await recorded(client, headers, doe, D(2027, 2, 1), D(2027, 3, 16))
    late = await hv.adult(client, headers, "V3-HELD-LATE", recorded=D(2027, 3, 20))
    await hrd.sweep(monkeypatch, farm_id, V3_APRIL_1)
    hrd.pin_routes(monkeypatch, V3_APRIL_1)
    april: dict[str, Task] = {}
    for programme in LIVE:
        found = await _first_round_on(farm_id, programme, V3_APRIL_1)
        assert found is not None, programme
        assert await hv.listed(found) == {late}, programme
        april[programme] = found
        added = await client.post(
            f"/api/health/rounds/{found.id}/targets",
            json={
                "animal_ids": [doe],
                "reason": "Pregnancy now recorded: judge her as a doe in kid",
            },
            headers=headers,
        )
        assert added.status_code == 200, added.text
    pen = await _v3_bucket(doe)
    kidding_plus_14 = D(2027, 7, 15)
    # Goat pox: never in a possible pregnancy; owed from kidding + 14.
    pox = april[GOAT_POX]
    assert (await deferrals(pox))[(doe, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    assert doe not in await _v3_to_dose(client, headers, pox.id, GOAT_POX, V3_APRIL_1, pen)
    owed = await _v3_owed_from(farm_id, doe)
    assert owed.get(GOAT_POX) == kidding_plus_14, owed
    form = await _v3_form(client, headers, doe, GOAT_POX, V3_APRIL_1)
    assert form.get("LIVE_VACCINE_POSSIBLE_PREGNANCY") == kidding_plus_14.isoformat(), form
    # PPR: by her own PPR history.
    ppr = april[PPR]
    ppr_rows = await deferrals(ppr)
    to_dose = await _v3_to_dose(client, headers, ppr.id, PPR, V3_APRIL_1, pen)
    if adult_ppr_dose is None:
        assert (doe, PPR) not in ppr_rows, ppr_rows
        assert doe in to_dose, (pen, to_dose)
        assert PPR not in owed, owed
        saved = await _v3_record_pen(client, headers, ppr.id, PPR, pen, to_dose, V3_APRIL_1)
        assert saved.status_code == 201, saved.text
        assert doe in await _covered(ppr, PPR)
    else:
        assert ppr_rows[(doe, PPR)].reason == "PPR_POSSIBLE_PREGNANCY", ppr_rows
        assert doe not in to_dose, (pen, to_dose)
        assert owed.get(PPR) == kidding_plus_14, owed


async def test_a_goat_held_by_not_eligible_is_dosed_on_his_own_record_and_asked_by_nothing_after(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verification round 3, the round-2 skip dialog line (tasks.skip.
    firstRoundHint: 'To dose her sooner, add her by hand to an open first
    round, or have the vet give the dose on her own record') and P2 step 4.
    Male V is left out of both 15 March 2027 first rounds as 'Not eligible'
    ('Vet: sick on the day, not now') and the owner skips both; the 1 April
    first rounds list only the put-off male P. On 10 April, recovered, the vet
    gives V PPR and goat pox on his own record: the form names no reason and
    both records save (a person's decision refuses no dose on the goat's own
    record). Nothing asks V again at the 15 April session (no first round, no
    owed list), and the 15 December rounds credit both doses."""
    headers, farm_id = await hv.farm(client)
    vetted = await hv.adult(client, headers, "V3-OWN-V", sex="M")
    plain = await hv.adult(client, headers, "V3-OWN-P", sex="M")
    await hv.stocked(farm_id, V3_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, V3_MARCH_15)
    hrd.pin_routes(monkeypatch, V3_MARCH_15)
    for programme in LIVE:
        march = await _first_round_on(farm_id, programme, V3_MARCH_15)
        assert march is not None and {vetted, plain} <= await hv.listed(march), programme
        await _v2_decide(
            client, headers, march.id, vetted, "NOT_ELIGIBLE", "Vet: sick on the day, not now"
        )
        await _v2_skip_by_route(client, headers, march.id)
    await hrd.sweep(monkeypatch, farm_id, V3_APRIL_1)
    for programme in LIVE:
        april = await _first_round_on(farm_id, programme, V3_APRIL_1)
        assert april is not None and await hv.listed(april) == {plain}, programme
    day = hrd.pin_routes(monkeypatch, D(2027, 4, 10))
    for programme in LIVE:
        assert await _v3_form(client, headers, vetted, programme, day) == {}, programme
        saved = await _v3_own_record(client, headers, vetted, programme, day)
        assert saved.status_code == 201, (programme, saved.text)
    await hrd.sweep(monkeypatch, farm_id, V3_APRIL_15)
    for programme in LIVE:
        assert await _first_round_on(farm_id, programme, V3_APRIL_15) is None, programme
        assert vetted not in await hrd.listed_for(farm_id, V3_APRIL_15, programme), programme
        for listed_on, listed in await _first_rounds(farm_id, programme):
            assert vetted not in listed or listed_on == "2027-03-15", (programme, listed_on)
    assert not {PPR, GOAT_POX} & set(await _v3_owed_from(farm_id, vetted))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    for programme in LIVE:
        (series,) = await hv.rounds(farm_id, SERIES_KEYS[programme])
        assert vetted in await hv.listed(series), programme
        assert vetted in await _covered(series, programme), programme


async def test_a_first_round_whose_only_uncovered_goat_is_a_doe_in_kid_closes_and_owes_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5 ('That member may be dosed or deferred'), R8, I8, I9, CAL-GOAT-POX,
    Q17: the farm's male has PPR and goat pox from 1 February 2027 (covered
    by reach); its doe is in kid (an estimated service on 1 December 2026,
    expected kidding 30 April 2027). The issue probe finds her uncovered, so
    the 15 March first rounds are issued; the one rule leaves her out of
    both (PPR at gestation day 104: PPR_LATE_PREGNANCY; goat pox:
    LIVE_VACCINE_POSSIBLE_PREGNANCY), every unit is settled, and both rounds
    close at once. Her doses are owed from 14 May (kidding + 14). No first
    round comes on 1 April or 15 May (the closed rounds hold her); she kids
    on 30 April, the 1 May session does not ask her (her quiet period), and
    the 15 May owed lists ask her both vaccines."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "V3-CLOSE-DOE")
    male = await hv.adult(client, headers, "V3-CLOSE-MALE", sex="M")
    for programme in LIVE:
        await dose(farm_id, male, programme, D(2027, 2, 1))
    record_id = await hrd.service(
        farm_id, doe, D(2026, 12, 1), outcome="CONFIRMED_PREGNANT", expected=D(2027, 4, 30)
    )
    await hv.stocked(farm_id, V3_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, V3_MARCH_15)
    reasons = {PPR: "PPR_LATE_PREGNANCY", GOAT_POX: "LIVE_VACCINE_POSSIBLE_PREGNANCY"}
    for programme in LIVE:
        march = await _first_round_on(farm_id, programme, V3_MARCH_15)
        assert march is not None, programme
        assert await hv.listed(march) == {doe, male}, programme
        assert await _covered(march, programme) == {male}, programme
        assert (await deferrals(march))[(doe, programme)].reason == reasons[programme]
        assert await _status(march) == TaskStatus.DONE.value, programme
    owed = await _v3_owed_from(farm_id, doe)
    assert owed.get(PPR) == D(2027, 5, 14) and owed.get(GOAT_POX) == D(2027, 5, 14), owed
    await hrd.sweep(monkeypatch, farm_id, V3_APRIL_1)
    for programme in LIVE:
        assert await _first_round_on(farm_id, programme, V3_APRIL_1) is None, programme
    await hrd.kidded(farm_id, doe, D(2027, 4, 30), record_id)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    for programme in LIVE:
        assert doe not in await hrd.listed_for(farm_id, D(2027, 5, 1), programme), programme
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 15))
    for programme in LIVE:
        assert await _first_round_on(farm_id, programme, D(2027, 5, 15)) is None, programme
        assert doe in await hrd.listed_for(farm_id, D(2027, 5, 15), programme), programme


@pytest.mark.parametrize(
    ("stocked_on", "session", "quiet", "next_day"),
    [
        (D(2027, 1, 10), D(2027, 1, 15), D(2027, 2, 1), D(2027, 2, 15)),
        (D(2027, 11, 5), D(2027, 11, 15), D(2027, 12, 1), D(2027, 12, 15)),
    ],
    ids=["skipped-15-january-comes-15-february", "skipped-15-november-comes-15-december"],
)
async def test_a_skipped_first_round_comes_back_on_the_day_the_skip_dialog_names(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    stocked_on: date,
    session: date,
    quiet: date,
    next_day: date,
) -> None:
    """Verification round 3, the skip dialog line (tasks.skip.firstRoundHint)
    and P2 step 4: 'the next 1st or 15th lists its goats again, a goat added
    by hand too (the 15th in February, June, August and October; from
    17 November, the 15 December round). A goat left out as 'Not eligible' or
    'No dose owed' stays off the first rounds, and the 15 December round asks
    her again.' On the first rounds of ``session`` the owner adds goat H,
    recorded after the session's sweep, by hand; the vet leaves V out as 'Not
    eligible' and the owner W as 'No dose owed'; then the owner skips both
    rounds. Nothing comes on ``quiet`` (the 1st of a worm-check month, or
    inside the 15 December round's 28 days); on ``next_day`` the goats come
    back: the first rounds of 15 February list A, B and H (never V or W), or
    the 15 December rounds list and ask all five (V and W too: the series
    round takes them in after their decisions)."""
    headers, farm_id = await hv.farm(client)
    goat_a = await hv.adult(client, headers, "V3-SKIP-A", sex="M")
    goat_b = await hv.adult(client, headers, "V3-SKIP-B", sex="M")
    vetted = await hv.adult(client, headers, "V3-SKIP-V", sex="M")
    waived = await hv.adult(client, headers, "V3-SKIP-W", sex="M")
    await hv.stocked(farm_id, stocked_on)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, session)
    hand = await hv.adult(client, headers, "V3-SKIP-H", sex="M", recorded=session)
    hrd.pin_routes(monkeypatch, session)
    for programme in LIVE:
        first = await _first_round_on(farm_id, programme, session)
        assert first is not None, programme
        assert await hv.listed(first) == {goat_a, goat_b, vetted, waived}, programme
        added = await client.post(
            f"/api/health/rounds/{first.id}/targets",
            json={"animal_ids": [hand], "reason": "Recorded after the round was declared"},
            headers=headers,
        )
        assert added.status_code == 200, added.text
        await _v2_decide(client, headers, first.id, vetted, "NOT_ELIGIBLE", "Vet: not this time")
        await _v2_decide(
            client, headers, first.id, waived, "NO_DOSE_OWED", "Sold: leaves the farm this week"
        )
        await _v2_skip_by_route(client, headers, first.id)
    await hrd.sweep(monkeypatch, farm_id, quiet)
    for programme in LIVE:
        assert await _first_round_on(farm_id, programme, quiet) is None, (programme, quiet)
        assert await hv.rounds(farm_id, SERIES_KEYS[programme]) == [], (programme, quiet)
    await hrd.sweep(monkeypatch, farm_id, next_day)
    for programme in LIVE:
        if next_day.month == 12:
            assert await _first_round_on(farm_id, programme, next_day) is None, programme
            (series,) = await hv.rounds(farm_id, SERIES_KEYS[programme])
            assert series.due_date == next_day, programme
            everyone = {goat_a, goat_b, hand, vetted, waived}
            assert await hv.listed(series) == everyone, programme
            assert await _covered(series, programme) == set(), programme
            assert not {key for key in await deferrals(series) if key[0] in everyone}, programme
        else:
            back = await _first_round_on(farm_id, programme, next_day)
            assert back is not None, programme
            assert await hv.listed(back) == {goat_a, goat_b, hand}, programme


async def test_a_not_eligible_on_an_owed_list_holds_her_off_the_first_rounds_after_a_skip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I19 (B) through a real owed list (the earlier tests decide on rounds a
    test declares): goat G, marked not fit on 12 March 2027, is deferred
    (FITNESS) on the 15 March first PPR round, which stays open with P still
    to dose. On 1 April the owed PPR list asks G; the vet leaves her out
    there as 'Not eligible' ('Vet: chronic illness, no live vaccine this
    year'), and the owner then skips the 15 March round. The 15 April first
    PPR round lists the put-off P and never G (a person's decision on any
    list declaring PPR, with no list taking her in since); no owed list asks
    G for PPR; her goat pox, which nobody decided about, is still owed; the
    gap report names the 15 December round for her PPR; and the 15 December
    round lists her again, undeferred."""
    headers, farm_id = await hv.farm(client)
    held = await hv.adult(client, headers, "V3-OWED-G")
    plain = await hv.adult(client, headers, "V3-OWED-P")
    await hv.stocked(farm_id, V3_STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.mark(farm_id, held, D(2027, 3, 12), ["FAMACHA_4_5"])
    await hrd.sweep(monkeypatch, farm_id, V3_MARCH_15)
    march = await _first_round_on(farm_id, PPR, V3_MARCH_15)
    assert march is not None and {held, plain} <= await hv.listed(march)
    assert (await deferrals(march))[(held, PPR)].reason == "FITNESS"
    await hrd.sweep(monkeypatch, farm_id, V3_APRIL_1)
    assert await _first_round_on(farm_id, PPR, V3_APRIL_1) is None
    owed_ppr = [
        task
        for task in await hrd.owed_rounds(farm_id)
        if task.title_args.get("session") == V3_APRIL_1.isoformat()
        and list(task.title_args.get("components", [])) == [PPR]
    ]
    assert len(owed_ppr) == 1, owed_ppr
    assert held in await hv.listed(owed_ppr[0])
    hrd.pin_routes(monkeypatch, V3_APRIL_1)
    await _v2_decide(
        client,
        headers,
        owed_ppr[0].id,
        held,
        "NOT_ELIGIBLE",
        "Vet: chronic illness, no live vaccine this year",
    )
    await _v2_skip_by_route(client, headers, march.id)
    await hrd.sweep(monkeypatch, farm_id, V3_APRIL_15)
    april = await _first_round_on(farm_id, PPR, V3_APRIL_15)
    assert april is not None, "the skip puts the 15 March round off to 15 April"
    assert await hv.listed(april) == {plain}, "the vet's 'Not eligible' on the owed list holds her"
    assert held not in await hrd.listed_for(farm_id, V3_APRIL_15, PPR)
    owed = await _v3_owed_from(farm_id, held)
    assert PPR not in owed and GOAT_POX in owed, owed
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_v3_owed")
    import warnings

    from sqlalchemy.exc import SAWarning

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SAWarning)
        (gaps,) = await script["report"](
            get_sessionmaker(), farm_ids=[farm_id], as_of=D(2027, 4, 20), emit=lambda _line: None
        )
    lines = {
        item.animal_id: item.next_round
        for item in gaps.missed
        if item.programme == PPR and item.animal_id in (held, plain)
    }
    assert held in lines, lines
    nxt = lines[held]
    assert nxt is not None and (nxt.on, nxt.title_key) == (D(2027, 12, 15), hv.PPR_KEY), nxt
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (series,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert held in await hv.listed(series)
    assert (held, PPR) not in await deferrals(series)
