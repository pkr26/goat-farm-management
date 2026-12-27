"""herd-vaccines-01-cadence: the whole-herd vaccine calendar from one table.

The owner's research register of 18 December 2026 (Q1, Q5, Q17, CAL-ET-HS,
CAL-GOAT-POX, CAL-FMD) gives the herd's vaccine rounds one series table,
herd_series.WHOLE_HERD_SERIES: FMD on 1 March and 1 September, ET on 1 May,
PPR and Goat Pox together on 15 December, and HS, CCPP and Anthrax only on a
farm that enables them. The cadence now issues exactly that table
(cadence._CALENDAR_ROUNDS from series_calendar_rounds): the May round asks
ET only (key et_hs_premonsoon_round kept, gated at 2 months), the PPR and
Goat Pox rounds come on 15 December (never November, never on a PPR
anniversary: _ensure_ppr_round is deleted), and each series round declares
its one component, which the server holds to its key (fail closed).

Matrix: HV-B01 to HV-B07, HV-B11, HV-B11b, HV-B11c, HV-B12, HV-B14, HV-B16,
HV-B21, HV-B23, HV-B26.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text

from app.db import get_sessionmaker
from app.models import HealthRound, Task, TaskStatus
from app.services import cadence
from app.services.cadence import (
    _CALENDAR_ROUNDS,
    _FIRST_ROUND_TITLES,
    _PPR_TITLE_KEY,
    _SERIES_ROUND_TITLES,
    CADENCE_HERD_ROUND_KEYS,
    _latest_occurrence,
    calendar_round_args,
    calendar_round_day,
    series_calendar_rounds,
)
from app.services.health import (
    PREMONSOON_ET_ROUND_TITLE,
    programme_components_for_task,
    template_names_for_task,
)
from app.services.health_rounds import round_cohort_for_task, round_cohort_has_members
from app.services.herd_series import (
    FIRST_ROUND_KEYS,
    HERD_PROGRAMME_ROUND_KEYS,
    WHOLE_HERD_SERIES,
    has_whole_herd_series,
    next_whole_herd_round_date,
    series_round_programme,
)

from . import herd_round_deferrals_helpers as hrd
from . import herd_vaccines_01_helpers as hv
from .dated_repeats_helpers import MONTHS, coverage, dose, goat
from .test_cadence import purchase_batch, run_ensure, work_quarantine_protocol

ET = hv.ET
D = date
BACKEND = Path(__file__).resolve().parents[1]


def _task(key: str, title: str, args: dict[str, object]) -> Task:
    return Task(
        farm_id=1,
        title=title,
        due_date=D(2027, 12, 15),
        category="VACCINE",
        title_key=key,
        title_args=args,
    )


# ---------------------------------------------------------------------------
# HV-B01, HV-B02: the calendar is the series table
# ---------------------------------------------------------------------------
def test_the_calendar_is_derived_from_the_series_table_with_no_november_round() -> None:
    """HV-B01: the vaccine entries are FMD (March, September), the May ET
    round and the December PPR and Goat Pox rounds; the worm checks are
    unchanged; the December rounds come on the 15th, every other on the 1st;
    retention keeps every series key and both first-round keys."""
    vaccine = {
        (month, key) for month, category, key, _title in _CALENDAR_ROUNDS if category == "VACCINE"
    }
    assert vaccine == {
        (3, "fmd_vaccination_round"),
        (9, "fmd_vaccination_round"),
        (5, "et_hs_premonsoon_round"),
        (12, "ppr_vaccination_round"),
        (12, "goat_pox_round"),
    }
    assert not [month for month, *_rest in _CALENDAR_ROUNDS if month == 11]
    worm = [
        (month, key) for month, category, key, _title in _CALENDAR_ROUNDS if category == "DEWORMING"
    ]
    assert worm == [
        (2, "prekidding_worm_check"),
        (6, "deworming_round"),
        (8, "deworming_round"),
        (10, "deworming_round"),
    ]
    for month, _category, key, _title in _CALENDAR_ROUNDS:
        assert calendar_round_day(key, month) == (15 if month == 12 else 1), key
    assert WHOLE_HERD_SERIES["PPR"].round_key == _PPR_TITLE_KEY
    series_keys = {s.round_key for s in WHOLE_HERD_SERIES.values() if s.round_key is not None}
    assert series_keys | set(FIRST_ROUND_KEYS.values()) <= CADENCE_HERD_ROUND_KEYS
    assert set(FIRST_ROUND_KEYS.values()) == {"ppr_first_round", "goat_pox_first_round"}


def test_the_issued_rounds_are_the_series_and_conditional_series_issue_none() -> None:
    """HV-B02 (I1, I3): {(programme, (month, day))} of the keyed series the
    farm runs equals the calendar's; no HS, CCPP or Anthrax round, even with
    HS 'enabled' (it has no round key until herd-vaccines-02-conditional)."""
    issued = {
        (series_round_programme(key), (month, calendar_round_day(key, month)))
        for month, category, key, _title in _CALENDAR_ROUNDS
        if category == "VACCINE"
    }
    series = {
        (programme, date_)
        for programme, entry in WHOLE_HERD_SERIES.items()
        if entry.round_key is not None and has_whole_herd_series(programme)
        for date_ in entry.dates
    }
    assert issued == series
    for enabled in (frozenset(), frozenset({"Haemorrhagic Septicaemia (HS)", "CCPP", "Anthrax"})):
        programmes = {
            series_round_programme(key) for _m, _c, key, _t in series_calendar_rounds(enabled)
        }
        assert programmes == {"FMD", ET, "PPR", "Goat Pox"}
    assert set(HERD_PROGRAMME_ROUND_KEYS.values()) == {"FMD", ET, "PPR", "Goat Pox"}


# ---------------------------------------------------------------------------
# HV-B03: titles
# ---------------------------------------------------------------------------
def test_every_series_and_first_round_title_fits_and_names_its_own_programme() -> None:
    """HV-B03 (I2, I12): for every month name and an ISO session date each
    title is at most 120 characters, maps to its own programme only, the Goat
    Pox titles never name PPR, and the May title starts with the fixed
    phrase, maps to ET and names neither ET + TT, 'vaccinate ' nor HS."""
    for key, template in _SERIES_ROUND_TITLES.items():
        programme = HERD_PROGRAMME_ROUND_KEYS[key]
        for month in MONTHS:
            title = template.format(month=month, year=2027)
            if key != "fmd_vaccination_round":
                # The FMD title (unchanged) is 147: the form's prefilled
                # target waits for a component pick, as before.
                assert len(title) <= 120, (key, len(title))
            assert len(title) <= 200
            assert template_names_for_task(title, "VACCINE") == (programme,), title
            assert "vaccinate " not in title.lower()
            assert "et + tt" not in title.lower()
    may = _SERIES_ROUND_TITLES["et_hs_premonsoon_round"].format(year=2027)
    assert may.startswith(PREMONSOON_ET_ROUND_TITLE)
    assert re.search(r"\bHS\b", may) is None
    assert may.endswith("finish by 31 May")
    for key, template in _FIRST_ROUND_TITLES.items():
        title = template.format(session="2027-09-15")
        assert len(title) <= 120, (key, len(title))
        assert template_names_for_task(title, "VACCINE") == (HERD_PROGRAMME_ROUND_KEYS[key],)
    for title in (
        _SERIES_ROUND_TITLES["goat_pox_round"].format(month="December", year=2027),
        _FIRST_ROUND_TITLES["goat_pox_first_round"].format(session="2027-03-15"),
    ):
        assert "PPR" not in title


# ---------------------------------------------------------------------------
# HV-B04: server-owned components, failing closed
# ---------------------------------------------------------------------------
def test_a_series_row_declares_its_programme_and_any_other_declaration_fails_closed() -> None:
    """HV-B04 (I2): calendar_round_args gives the key's programme; a Goat Pox
    row declaring PPR, an empty list or a non-list gives no programme; a
    key-less-components ET + HS row keeps the title rule."""
    for key in ("fmd_vaccination_round", "et_hs_premonsoon_round", "ppr_vaccination_round"):
        programme = HERD_PROGRAMME_ROUND_KEYS[key]
        args = calendar_round_args(key, D(2027, 5, 1), D(2027, 5, 1))
        assert args["components"] == [programme]
        task = _task(key, hv.series_title(key, D(2027, 5, 1)), args)
        assert programme_components_for_task(task) == (programme,)
    title = hv.series_title("goat_pox_round", D(2027, 12, 15))
    for bad in (["PPR"], [], "Goat Pox", ["Goat Pox", "PPR"]):
        task = _task(
            "goat_pox_round", title, {"month": "December", "year": 2027, "components": bad}
        )
        assert programme_components_for_task(task) == (), bad
    legacy = _task(
        "et_hs_premonsoon_round",
        "ET + HS pre-monsoon round (2026) — listed animals only",
        {"year": 2026, "due_date": "2026-05-01"},
    )
    assert programme_components_for_task(legacy) == (ET, "Haemorrhagic Septicaemia (HS)")
    first = _task(
        "ppr_first_round",
        hv.first_title("ppr_first_round", D(2027, 3, 15)),
        {"session": "2027-03-15", "due_date": "2027-03-15", "components": ["Goat Pox"]},
    )
    assert programme_components_for_task(first) == ()


async def test_a_round_declaring_another_programme_snapshots_nobody_and_refuses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B04: the cohort of a Goat Pox row declaring PPR is empty (no
    snapshot); POST /rounds/{id}/start answers 422; a record linked to it
    answers 409 (no HealthRound)."""
    headers, farm_id = await hv.farm(client)
    goat_id = await hv.adult(client, headers, "FC-1")
    hrd.pin_routes(monkeypatch, D(2026, 12, 15))
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=hv.series_title("goat_pox_round", D(2026, 12, 15)),
            title_key="goat_pox_round",
            title_args={
                "month": "December",
                "year": 2026,
                "due_date": "2026-12-15",
                "components": ["PPR"],
            },
            due_date=D(2026, 12, 15),
            category="VACCINE",
            status=TaskStatus.PENDING.value,
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        task_id = task.id
        cohort = await round_cohort_for_task(db, task)
        assert cohort.components == ()
        assert not await round_cohort_has_members(db, cohort, D(2026, 12, 15))
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 422, started.text
    assert "Declare a recognized vaccine/deworming programme" in started.text
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": [goat_id],
            "type": "VACCINE",
            "disease_target": "Goat Pox",
            "task_id": task_id,
            "date": "2026-12-15",
        },
        headers=headers,
    )
    assert recorded.status_code == 409, recorded.text
    assert "Start the herd round before recording its components" in recorded.text
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, task_id) is None


# ---------------------------------------------------------------------------
# HV-B05, HV-B06: the 1 May ET round
# ---------------------------------------------------------------------------
async def test_the_may_round_asks_et_only_from_two_months_and_leaves_young_kids_to_their_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B05 (R1, R2, I4): on 1 May 2027 one et_hs_premonsoon_round, due
    1 May, components ['Enterotoxaemia (ET)'], gated at 2 months: an adult is
    listed; a kid of 1 month is not (the gate); a kid turning 2 months is
    left to May's 2-month kids' round; a kid with one ET dose on 1 April
    (booster due late April, asked by no open round) is listed on the herd
    round and not on May's booster round. No round names HS."""
    headers, farm_id = await hv.farm(client)
    adult = await hv.adult(client, headers, "MAY-A")
    k1 = await goat(client, headers, "MAY-K1", sex="F", born=D(2027, 4, 1))
    k2 = await goat(client, headers, "MAY-K2", sex="F", born=D(2027, 3, 1))
    k3 = await goat(client, headers, "MAY-K3", sex="F", born=D(2027, 2, 1))
    await hv.stocked(farm_id, D(2027, 1, 10))
    await dose(farm_id, k3, ET, D(2027, 4, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    assert may.due_date == D(2027, 5, 1)
    assert may.title == hv.series_title(hv.ET_KEY, D(2027, 5, 1))
    assert may.title_args["components"] == [ET]
    assert await hv.components_of(may) == [ET]
    listed = await hv.listed(may)
    assert adult in listed and k3 in listed
    assert k1 not in listed and k2 not in listed
    async with get_sessionmaker()() as db:
        row = await db.get(Task, may.id)
        assert row is not None
        assert (await round_cohort_for_task(db, row)).min_age_months == 2
    progress = await client.get(f"/api/health/rounds/{may.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["young_stock_animals"] == 2
    boosters = await hv.rounds(farm_id, "young_stock_booster_round")
    for booster in boosters:
        assert k3 not in await hv.listed(booster)
    async with get_sessionmaker()() as db:
        components = (await db.execute(select(HealthRound.required_components))).scalars().all()
    assert all("Haemorrhagic Septicaemia (HS)" not in list(c) for c in components)


async def test_the_may_round_is_recorded_for_et_and_refuses_hs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B06: a pen review and record with round_component ET covers the
    goats and closes the round; HS is refused at review (422)."""
    headers, farm_id = await hv.farm(client)
    goats = [await hv.adult(client, headers, f"MR-{n}") for n in range(2)]
    await hv.stocked(farm_id, D(2026, 1, 10))
    hv.calendar_only(monkeypatch)
    hrd.pin_routes(monkeypatch, D(2026, 5, 4))
    await run_ensure(farm_id)
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    hs = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": may.id,
            "round_component": "Haemorrhagic Septicaemia (HS)",
            "event_date": "2026-05-04",
        },
        headers=headers,
    )
    assert hs.status_code == 422, hs.text
    reviewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": may.id,
            "round_component": ET,
            "event_date": "2026-05-04",
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert sorted(reviewed.json()["target_animal_ids"]) == sorted(goats)
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": reviewed.json()["target_animal_ids"],
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "product_name": "ET + TT vaccine",
            "task_id": may.id,
            "date": "2026-05-04",
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    assert {animal for animal, _c in await coverage(may)} == set(goats)
    (closed,) = await hv.rounds(farm_id, hv.ET_KEY)
    assert closed.status == TaskStatus.DONE.value


async def test_a_batch_quarantined_across_may_gets_no_catch_up_from_its_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B07 (R2): ET is a protocol programme and no cadence round asks HS,
    so a batch bought 20 April and released after the May round closed gets
    no catch-up round (before, the ET + HS round left it an HS catch-up)."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "Q-ADULT")
    hv.calendar_only(monkeypatch)
    hrd.pin_routes(monkeypatch, D(2026, 4, 20))
    batch_id = await purchase_batch(client, headers, D(2026, 4, 20), count=2, sex="M")
    await hv.stocked(farm_id, D(2026, 1, 10))
    hrd.pin_routes(monkeypatch, D(2026, 5, 1))
    await run_ensure(farm_id)
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    assert await hv.components_of(may) == [ET]
    await hv.set_status(may, TaskStatus.DONE.value)
    hrd.pin_routes(monkeypatch, D(2026, 6, 10))
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    assert await hv.rounds(farm_id, "quarantine_release_catch_up_round") == []


# ---------------------------------------------------------------------------
# HV-B11, HV-B11b, HV-B11c, HV-B23: 15 December
# ---------------------------------------------------------------------------
async def test_the_ppr_and_goat_pox_rounds_come_on_15_december_never_before(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B11 (R3, I5, I6, I8, I17): on a farm stocked 10 January 2027,
    sweeps on 1 and 14 December 2027 issue no PPR or Goat Pox round of any
    key; 15 December issues one of each, due that day, month December, year
    2027, with its component; a same-day re-sweep creates nothing; there is
    never a November round."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "DEC-1")
    await hv.stocked(farm_id, D(2027, 1, 10))
    for day in (D(2027, 11, 1), D(2027, 11, 20)):
        await hrd.sweep(monkeypatch, farm_id, day)
    first_rounds_before = len(await hv.rounds(farm_id, hv.PPR_FIRST))
    for day in (D(2027, 12, 1), D(2027, 12, 14)):
        await hrd.sweep(monkeypatch, farm_id, day)
        assert await hv.rounds(farm_id, hv.PPR_KEY) == []
        assert await hv.rounds(farm_id, hv.GOAT_POX_KEY) == []
        assert len(await hv.rounds(farm_id, hv.PPR_FIRST)) == first_rounds_before
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    for key, programme in ((hv.PPR_KEY, "PPR"), (hv.GOAT_POX_KEY, "Goat Pox")):
        (task,) = await hv.rounds(farm_id, key)
        assert task.due_date == D(2027, 12, 15)
        assert task.title_args["month"] == "December" and task.title_args["year"] == 2027
        assert task.title_args["components"] == [programme]
        assert task.title == hv.series_title(key, D(2027, 12, 15))
        assert await hv.components_of(task) == [programme]
    every = [task for tasks in (await hv.vaccine_rounds(farm_id)).values() for task in tasks]
    assert not [task for task in every if task.title_args.get("month") == "November"]


async def test_a_farm_first_stocked_after_15_december_gets_both_rounds_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B11: a farm first stocked 18 December 2027 and first swept on the
    20th gets both December rounds due 20 December, and no first round."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "LATE-1")
    await hv.stocked(farm_id, D(2027, 12, 18))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 20))
    for key in (hv.PPR_KEY, hv.GOAT_POX_KEY):
        (task,) = await hv.rounds(farm_id, key)
        assert task.due_date == D(2027, 12, 20)
    assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
    assert await hv.rounds(farm_id, hv.GOAT_POX_FIRST) == []


async def test_a_missed_december_is_issued_late_once_and_stops_first_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B11b: a farm stocked since 1 June 2026 with no December 2026 rows,
    first swept 2 January 2027, gets one 'December 2026' PPR and one Goat Pox
    round due 31 December 2026, issued once; on 15 January no first round
    comes (a series row exists)."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "BF-1")
    await hv.stocked(farm_id, D(2026, 6, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 1, 2))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 1, 3))
    for key in (hv.PPR_KEY, hv.GOAT_POX_KEY):
        (task,) = await hv.rounds(farm_id, key)
        assert task.due_date == D(2026, 12, 31)
        assert (task.title_args["month"], task.title_args["year"]) == ("December", 2026)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 1, 15))
    assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
    assert await hv.rounds(farm_id, hv.GOAT_POX_FIRST) == []


async def test_a_skipped_december_round_stands_for_its_year_and_first_rounds_never_resume(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B11c (R3, R18, I5): the 15 December 2027 rounds SKIPPED; sweeps on
    20 and 31 December and 15 January 2028 re-issue neither and issue no
    first round."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "SK-1")
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    for key in (hv.PPR_KEY, hv.GOAT_POX_KEY):
        (task,) = await hv.rounds(farm_id, key)
        await hv.skip(task)
    firsts = len(await hv.rounds(farm_id, hv.PPR_FIRST))
    for day in (D(2027, 12, 20), D(2027, 12, 31), D(2028, 1, 15)):
        await hrd.sweep(monkeypatch, farm_id, day)
    for key in (hv.PPR_KEY, hv.GOAT_POX_KEY):
        assert len(await hv.rounds(farm_id, key)) == 1
    assert len(await hv.rounds(farm_id, hv.PPR_FIRST)) == firsts
    owed = await hrd.owed_rounds(farm_id)
    assert not [
        task for task in owed if {"PPR", "Goat Pox"} & set(task.title_args.get("components", []))
    ]


async def test_the_december_rounds_follow_the_farms_own_calendar_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B23: a sweep at 19:00 UTC on 14 December (00:30 IST on the 15th)
    issues the rounds due 15 December; one at 17:00 UTC (22:30 IST on the
    14th) issues none."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "TZ-1")
    await hv.stocked(farm_id, D(2027, 1, 10))
    from app.utils import business_date

    def clock(instant: datetime) -> None:
        def frozen(timezone_name: str) -> date:
            return business_date(instant, timezone_name)

        for module in ("app.services.cadence", "app.services.health_rounds"):
            monkeypatch.setattr(f"{module}.today", frozen)

    clock(datetime(2027, 12, 14, 17, 0))
    await run_ensure(farm_id)
    assert await hv.rounds(farm_id, hv.PPR_KEY) == []
    clock(datetime(2027, 12, 14, 19, 0))
    await run_ensure(farm_id)
    for key in (hv.PPR_KEY, hv.GOAT_POX_KEY):
        (task,) = await hv.rounds(farm_id, key)
        assert task.due_date == D(2027, 12, 15)


# ---------------------------------------------------------------------------
# HV-B12, HV-B14: who the 15 December rounds list
# ---------------------------------------------------------------------------
async def test_the_december_rounds_credit_by_the_reach_rule_and_count_camp_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B12 (R7): on 15 December 2027 an adult dosed 17 November 2025 is
    covered and one dosed 16 November 2025 listed; a camp dose of 1 November
    2026 covers; a kid of 9.5 months whose dose came at 4 months is asked
    again, one of 6.5 months is covered (juvenile doses count under 7
    months). The Goat Pox round alike."""
    headers, farm_id = await hv.farm(client)
    covered_adult = await hv.adult(client, headers, "CR-COV")
    asked_adult = await hv.adult(client, headers, "CR-ASK")
    camp = await hv.adult(client, headers, "CR-CAMP")
    older_kid = await goat(client, headers, "CR-K9", sex="F", born=D(2027, 3, 1))
    younger_kid = await goat(client, headers, "CR-K6", sex="F", born=D(2027, 6, 1))
    await hv.stocked(farm_id, D(2027, 1, 10))
    for programme in ("PPR", "Goat Pox"):
        await dose(farm_id, covered_adult, programme, D(2025, 11, 17))
        await dose(farm_id, asked_adult, programme, D(2025, 11, 16))
        await dose(farm_id, camp, programme, D(2026, 11, 1))
        await dose(farm_id, older_kid, programme, D(2027, 7, 1))
        await dose(farm_id, younger_kid, programme, D(2027, 10, 1))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    for key, programme in ((hv.PPR_KEY, "PPR"), (hv.GOAT_POX_KEY, "Goat Pox")):
        (task,) = await hv.rounds(farm_id, key)
        targets = await hv.listed(task)
        assert {covered_adult, asked_adult, camp, older_kid, younger_kid} <= targets
        covered = {animal for animal, component in await coverage(task) if component == programme}
        assert covered == {covered_adult, camp, younger_kid}, key


async def test_young_kids_are_left_to_their_rounds_on_15_december(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B14 (R3, I4): a 3-month kid and a kid whose 4-month first dose is
    due in January's kids' round are not targets of the 15 December rounds
    and are counted as left to the kids' rounds; January's kids' round lists
    the second kid."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "YK-A")
    young = await goat(client, headers, "YK-3M", sex="F", born=D(2027, 9, 15))
    january = await goat(client, headers, "YK-4M", sex="F", born=D(2027, 8, 12))
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    for key in (hv.PPR_KEY, hv.GOAT_POX_KEY):
        (task,) = await hv.rounds(farm_id, key)
        assert not {young, january} & await hv.listed(task)
        progress = await client.get(f"/api/health/rounds/{task.id}", headers=headers)
        assert progress.json()["young_stock_animals"] == 2
    await hrd.sweep(monkeypatch, farm_id, D(2028, 1, 1))
    kids = [
        task
        for task in await hv.rounds(farm_id, "young_stock_first_dose_round")
        if task.title_args.get("month") == "January"
        and "PPR" in task.title_args.get("components", [])
    ]
    assert kids and january in await hv.listed(kids[0])


# ---------------------------------------------------------------------------
# HV-B16, HV-B21: no anniversary, nothing else is 'next'
# ---------------------------------------------------------------------------
async def test_there_is_no_anniversary_ppr_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B16 (R4, I6): a farm stocked 10 March 2027 gets first rounds on
    15 March 2027 and series rounds on 15 December 2027 and 2028, and no PPR
    round of any key on 15 March, 15 June or 14 December 2028."""
    assert not hasattr(cadence, "_ensure_ppr_round")
    assert not hasattr(cadence, "_PPR_TITLE_TEMPLATE")
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "AN-1")
    await hv.stocked(farm_id, D(2027, 3, 10))

    async def ppr_rows() -> list[tuple[str | None, date]]:
        rows = [
            (task.title_key, task.due_date)
            for key in (hv.PPR_KEY, hv.PPR_FIRST)
            for task in await hv.rounds(farm_id, key)
        ]
        return sorted(rows)

    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    assert await ppr_rows() == [(hv.PPR_FIRST, D(2027, 3, 15))]
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    after_first_december = await ppr_rows()
    assert (hv.PPR_KEY, D(2027, 12, 15)) in after_first_december
    for day in (D(2028, 3, 15), D(2028, 6, 15), D(2028, 12, 14)):
        await hrd.sweep(monkeypatch, farm_id, day)
        assert await ppr_rows() == after_first_december, day
    await hrd.sweep(monkeypatch, farm_id, D(2028, 12, 15))
    assert (hv.PPR_KEY, D(2028, 12, 15)) in await ppr_rows()


def test_the_next_whole_herd_round_reads_only_the_series() -> None:
    """HV-B21 (I7): the next PPR round after 15 March 2027 is 15 December
    2027, after 15 December 2027 is 15 December 2028; ET's after 1 May 2027
    is 1 May 2028. The first-round keys are not series dates."""
    assert next_whole_herd_round_date("PPR", D(2027, 3, 15), 36) == D(2027, 12, 15)
    assert next_whole_herd_round_date("PPR", D(2027, 12, 15), 36) == D(2028, 12, 15)
    assert next_whole_herd_round_date("Goat Pox", D(2027, 11, 15), 36) == D(2027, 12, 15)
    assert next_whole_herd_round_date(ET, D(2027, 5, 1), 12) == D(2028, 5, 1)
    for key in FIRST_ROUND_KEYS.values():
        assert all(key != entry.round_key for entry in WHOLE_HERD_SERIES.values())


def test_the_latest_occurrence_counts_from_the_series_day() -> None:
    """The December rounds' latest occurrence is last year's until the 15th."""
    assert _latest_occurrence(12, D(2027, 12, 14), 15) == D(2026, 12, 15)
    assert _latest_occurrence(12, D(2027, 12, 15), 15) == D(2027, 12, 15)
    assert _latest_occurrence(5, D(2027, 5, 1)) == D(2027, 5, 1)
    assert _latest_occurrence(5, D(2027, 4, 30)) == D(2026, 5, 1)


# ---------------------------------------------------------------------------
# HV-B26: the pre-deploy diagnostic mirrors the calendar and its day
# ---------------------------------------------------------------------------
SQL = BACKEND / "scripts" / "diagnose_suppressed_herd_rounds.sql"


def test_the_diagnostic_lists_the_calendar_with_its_days() -> None:
    sql = SQL.read_text(encoding="utf-8")
    block = re.search(
        r"series \(round_month, round_day, category, title_key\) AS \(\s*VALUES(.*?)\n\)",
        sql,
        re.S,
    )
    assert block is not None
    stated = {
        (int(month), int(day), category, key)
        for month, day, category, key in re.findall(
            r"\((\d+), (\d+), '([A-Z_]+)', '([a-z_]+)'\)", block.group(1)
        )
    }
    assert stated == {
        (month, calendar_round_day(key, month), category.value, key)
        for month, category, key, _title in _CALENDAR_ROUNDS
    }
    assert "first PPR and Goat Pox rounds" in sql


async def test_the_diagnostic_predicts_no_december_round_before_the_15th(
    client: httpx.AsyncClient,
) -> None:
    """A farm-local 10 December predicts no December round due today; the
    15th predicts both (masked under the old rule by a doe's own duty naming
    the year, which the server-owned identity never takes for the round)."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "NZB-2027-014")
    await hv.stocked(farm_id, D(2027, 1, 10))
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                animal_id=doe,
                title="Pre-kidding ET+TT vaccine: NZB-2027-014",
                title_key="pre_kidding_vaccine",
                due_date=D(2027, 12, 2),
                category="VACCINE",
                auto_generated=True,
            )
        )
        await db.commit()

    async def predicted(as_of: str) -> list[str]:
        sql = SQL.read_text(encoding="utf-8").replace(
            "SELECT now() AS as_of", f"SELECT TIMESTAMPTZ '{as_of}' AS as_of"
        )
        async with get_sessionmaker()() as db:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            connection = await db.connection()
            rows = (await connection.exec_driver_sql(sql)).mappings().all()
            await db.rollback()
        return sorted(
            row["series"]
            for row in rows
            if row["farm_id"] == farm_id and row["appears_as"] == "due today"
        )

    assert await predicted("2027-12-10 06:00:00+00") == []
    assert await predicted("2027-12-15 06:00:00+00") == ["goat_pox_round", "ppr_vaccination_round"]
