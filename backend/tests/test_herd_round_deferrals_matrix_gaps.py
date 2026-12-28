"""herd-round-deferrals-and-spacing repair 1: the matrix scenarios no test held.

Each test carries its matrix ids ('matrix: HRDS-<id>') for the census
(tests/test_herd_round_deferrals_matrix.py). Sweep tests run on pinned days;
a route that records a dated dose on a pinned 2027 day pins the schemas'
clock too (pin_routes); route tests that need no session run on the farm's
real today. Every docstring says which cadence pieces run.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import QUARANTINE_STEP_BY_KEY, Task
from app.services.health import PRE_KIDDING_VACCINE_TITLE
from app.services.health_rounds import load_deferral_facts
from app.services.vaccine_deferrals import ListKind, deferral_for
from app.simulation import market as _market

from .herd_round_deferrals_helpers import (
    ET,
    TT,
    animal,
    declared_round,
    farm,
    farm_today,
    fmd_round,
    latest_round,
    listed_for,
    mark,
    no_other_herd_rounds,
    owed_on,
    owed_rounds,
    pin_day,
    pin_routes,
    place_bakrid_calendar,
    rows_of,
    service,
    sweep,
    weigh,
)
from .test_cadence import round_target_ids
from .test_hfu_02_release_rounds import herd_round
from .test_young_stock_course import seed_dose
from .test_young_stock_course import young_stock_rounds as herd_rounds_of

FMD = "FMD"
PPR = "PPR"
GOAT_POX = "Goat Pox"
HS = "Haemorrhagic Septicaemia (HS)"
EVENTS = "/api/health/events"
PREVIEW = "/api/health/events/preview"
CHECK = "/api/health/events/vaccine-deferral-check"
MARKS = "/api/health/fitness-marks"


def d(year: int, month: int, day: int) -> date:
    return date(year, month, day)


async def session_rounds(farm_id: int, session: date) -> list[Task]:
    return [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == session.isoformat()
    ]


# ---------------------------------------------------------------------------
# O-BAKRID-CATCHUP-CORRECTED and O-BAKRID-CATCHUP-SESSION
# ---------------------------------------------------------------------------
async def test_the_catch_up_gives_a_held_lot_males_et_first_and_his_fmd_at_a_later_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tester's O-BAKRID-CATCHUP farm (Bakrid calendar placed; the
    calendar, PPR and young-stock rounds run). On the 24 May 2027 catch-up
    the owed ET round lists held_et; his owed FMD waits for that same-day ET
    ask (FMD_CLOSTRIDIAL_SPACING, owed from 31 May, estimated; R7, MC3) while
    had_et is listed for FMD. held_et's ET is recorded on the owed ET round;
    1 Jun is a worm-check 1st (no owed FMD round); 15 Jun lists his FMD.

    matrix: HRDS-O-BAKRID-CATCHUP-CORRECTED, HRDS-O-BAKRID-CATCHUP
    """
    place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    born = d(2026, 1, 1)
    held_et = await animal(client, headers, "LOT-HELD-ET", sex="M", born=born)
    had_et = await animal(client, headers, "LOT-HAD-ET", sex="M", born=born)
    await animal(client, headers, "ADULT-F")
    for goat in (held_et, had_et):
        await seed_dose(farm_id, goat, FMD, d(2026, 5, 1))
        await seed_dose(farm_id, goat, FMD, d(2026, 5, 29))
        await seed_dose(farm_id, goat, ET, d(2026, 3, 1))
        await seed_dose(farm_id, goat, ET, d(2026, 3, 29))
        await weigh(farm_id, goat, d(2027, 1, 10), 30.0)
    await seed_dose(farm_id, had_et, ET, d(2027, 4, 10))
    april = await fmd_round(monkeypatch, farm_id, d(2027, 4, 1))
    for goat in (held_et, had_et):
        assert (await rows_of(april))[(goat, FMD)].reason == "BAKRID_FMD"
    for day in (d(2027, 5, 1), d(2027, 5, 15), d(2027, 5, 24)):
        await sweep(monkeypatch, farm_id, day)
    catch_up = await owed_on(farm_id, d(2027, 5, 24))
    assert held_et in {goat for key, ids in catch_up.items() if ET in key for goat in ids}
    assert had_et in await listed_for(farm_id, d(2027, 5, 24), FMD)
    assert held_et not in await listed_for(farm_id, d(2027, 5, 24), FMD)
    async with get_sessionmaker()() as db:
        facts = await load_deferral_facts(
            db,
            farm_id,
            [held_et],
            [d(2027, 5, 24)],
            [FMD],
            today=d(2027, 5, 24),
            kind=ListKind.OWED,
        )
    waiting = deferral_for(facts[held_et], FMD, d(2027, 5, 24), ListKind.OWED)
    assert waiting is not None and waiting.reason.value == "FMD_CLOSTRIDIAL_SPACING"
    assert (waiting.give_from, waiting.estimated) == (d(2027, 5, 31), True)
    et_round = next(
        task
        for task in await session_rounds(farm_id, d(2027, 5, 24))
        if ET in (task.title_args or {}).get("components", [])
    )
    components = list((et_round.title_args or {})["components"])
    pin_routes(monkeypatch, d(2027, 5, 24))
    saved = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": held_et,
            "type": "VACCINE",
            "schedule_template_name": components[0],
            "disease_target": components[0] if len(components) == 1 else "ET + TT",
            "date": "2027-05-24",
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    await sweep(monkeypatch, farm_id, d(2027, 6, 1))
    assert not [
        task
        for task in await session_rounds(farm_id, d(2027, 6, 1))
        if FMD in (task.title_args or {}).get("components", [])
    ]
    await sweep(monkeypatch, farm_id, d(2027, 6, 15))
    assert held_et in await listed_for(farm_id, d(2027, 6, 15), FMD)


async def test_a_catch_up_on_a_session_day_is_one_round_with_the_festival(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off; a made-up Bakrid on 8 Jul
    2027, so its catch-up (Bakrid + 7) is 15 Jul, a session day. A lot male
    left out of a real 15 Jun ET round (BAKRID_VACCINE) and a goat marked
    FEVER on it (FITNESS) are listed by one owed [ET] round keyed 15 Jul
    with title_args festival 2027-07-08; the repeat sweep adds nothing (R11,
    R27, I9).

    matrix: HRDS-O-BAKRID-CATCHUP-SESSION
    """
    no_other_herd_rounds(monkeypatch)
    monkeypatch.setattr(_market, "BAKRID_DATES_BY_YEAR", {2027: ((7, 8),)})
    headers, farm_id = await farm(client)
    lot_male = await animal(client, headers, "LOT-JUL", sex="M", born=d(2026, 1, 1))
    regular = await animal(client, headers, "REGULAR")
    await weigh(farm_id, lot_male, d(2027, 6, 1), 30.0)
    june = await declared_round(farm_id, [ET], d(2027, 6, 15), [lot_male, regular])
    pin_day(monkeypatch, d(2027, 6, 15))
    marked = await client.post(
        MARKS,
        json={"task_id": june, "animal_ids": [regular], "signs": ["FEVER"], "temperature_c": 40.4},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    await sweep(monkeypatch, farm_id, d(2027, 6, 15))
    rows = await rows_of(june)
    assert (rows[(lot_male, ET)].reason, rows[(lot_male, ET)].give_from) == (
        "BAKRID_VACCINE",
        d(2027, 7, 15),
    )
    assert rows[(regular, ET)].reason == "FITNESS"
    await sweep(monkeypatch, farm_id, d(2027, 7, 15))
    issued = await session_rounds(farm_id, d(2027, 7, 15))
    assert len(issued) == 1
    args = issued[0].title_args or {}
    assert args["components"] == [ET]
    assert sorted(args["animal_ids"]) == sorted([lot_male, regular])
    assert args["festival"] == "2027-07-08"
    await sweep(monkeypatch, farm_id, d(2027, 7, 15))
    assert len(await session_rounds(farm_id, d(2027, 7, 15))) == 1


# ---------------------------------------------------------------------------
# R-CHECK-ENDPOINT-REST: the one-goat check judges the writer's dose day
# ---------------------------------------------------------------------------
async def test_the_one_goat_check_judges_the_dose_day_and_reads_registered_products(
    client: httpx.AsyncClient,
) -> None:
    """On the farm's real today. A doe quiet on her dose day (dosed_on today)
    but not on her record date (5 days back) is refused only when dosed_on is
    sent (QUIET_PERIOD); a registered FMD vaccine sent as product_ids
    resolves to FMD; another farm's task id and an unknown one answer byte
    for byte the same (R24, R15, X-TENANCY).

    matrix: HRDS-R-CHECK-ENDPOINT-REST, HRDS-R-CHECK-ENDPOINT
    """
    from .conftest import owner_with_farm
    from .medicine_register_helpers import register_product

    headers, farm_id = await farm(client)
    today = farm_today()
    doe = await animal(client, headers, "QUIET-ON-DOSE-DAY")
    ekd = today + timedelta(days=10)
    await service(farm_id, doe, ekd - timedelta(days=150), expected=ekd)
    base = {"type": "VACCINE", "schedule_template_name": FMD, "animal_id": doe}
    late = (today - timedelta(days=5)).isoformat()
    dosed = await client.post(
        CHECK, json={**base, "date": late, "dosed_on": today.isoformat()}, headers=headers
    )
    assert dosed.status_code == 200, dosed.text
    assert [item["reason"] for item in dosed.json()["deferrals"]] == ["QUIET_PERIOD"]
    undated = await client.post(CHECK, json={**base, "date": late}, headers=headers)
    assert undated.json() == {"applies": True, "deferrals": []}
    product = await register_product(
        client, headers, "Raksha FMD (repair test)", kind="VACCINE", route="SC", programmes=[FMD]
    )
    by_product = await client.post(
        CHECK,
        json={"type": "VACCINE", "animal_id": doe, "product_ids": [product["id"]]},
        headers=headers,
    )
    assert by_product.status_code == 200, by_product.text
    assert [(item["programme"], item["reason"]) for item in by_product.json()["deferrals"]] == [
        (FMD, "QUIET_PERIOD")
    ]
    other = await owner_with_farm(client, email="other.check@example.com", farm_name="Other")
    other_farm = int(other["X-Farm-Id"])
    foreign_task = await declared_round(other_farm, [FMD], today, [])
    foreign = await client.post(CHECK, json={**base, "task_id": foreign_task}, headers=headers)
    unknown = await client.post(CHECK, json={**base, "task_id": 999_999}, headers=headers)
    assert foreign.status_code == unknown.status_code
    assert foreign.content == unknown.content


# ---------------------------------------------------------------------------
# S-BOOSTER-EARLY and S-KIDS-SPACING: the young-stock lists
# ---------------------------------------------------------------------------
async def test_a_booster_round_defers_an_early_pregnancy_and_the_next_one_asks_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Young-stock rounds on; calendar and PPR rounds off. Doe D (born 1 Nov
    2026, complete kid ET course) has a single FMD dose on 3 Mar 2027
    (booster 31 Mar) and a PENDING service on 20 Mar. 1 Apr: the April
    booster round leaves her out (EARLY_PREGNANCY, owed from 1 May) and,
    with her its only unit, closes DONE. 15 Apr: no owed FMD round lists
    her. 1 May: May's booster round asks her FMD (its 240-day window), and
    the owed listing leaves her to it (R5, R13, R12, I4).

    matrix: HRDS-S-BOOSTER-EARLY
    """
    no_other_herd_rounds(monkeypatch, keep=("_ensure_young_stock_rounds",))
    headers, farm_id = await farm(client)
    buck = await animal(client, headers, "BUCK-BE", sex="M", born=d(2023, 1, 1))
    born = d(2026, 11, 1)
    doe = await animal(client, headers, "D-EARLY", born=born)
    await seed_dose(farm_id, doe, ET, d(2027, 1, 1))
    await seed_dose(farm_id, doe, ET, d(2027, 1, 29))
    await seed_dose(farm_id, doe, PPR, d(2027, 3, 3))
    await seed_dose(farm_id, doe, GOAT_POX, d(2027, 3, 3))
    await seed_dose(farm_id, doe, FMD, d(2027, 3, 3))
    await service(farm_id, doe, d(2027, 3, 20), outcome="PENDING", buck_id=buck)
    await sweep(monkeypatch, farm_id, d(2027, 4, 1))
    april = await latest_round(farm_id, "young_stock_booster_round")
    row = (await rows_of(april.id))[(doe, FMD)]
    assert (row.reason, row.give_from) == ("EARLY_PREGNANCY", d(2027, 5, 1))
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, april.id)
        assert closed is not None
    if closed.status != "DONE":
        from app.models import HealthRoundTarget

        async with get_sessionmaker()() as db:
            targets = list(
                (
                    await db.execute(
                        select(HealthRoundTarget.animal_id).where(
                            HealthRoundTarget.task_id == april.id
                        )
                    )
                ).scalars()
            )
        assert targets != [doe], "her only unit is deferred: the round closes"
    await sweep(monkeypatch, farm_id, d(2027, 4, 15))
    assert doe not in await listed_for(farm_id, d(2027, 4, 15), FMD)
    await sweep(monkeypatch, farm_id, d(2027, 5, 1))
    may = await latest_round(farm_id, "young_stock_booster_round")
    assert may.due_date == d(2027, 5, 1)
    assert (doe, FMD) not in await rows_of(may.id)
    assert doe not in await listed_for(farm_id, d(2027, 5, 1), FMD)


async def test_a_kids_fmd_waits_7_days_after_the_et_step_listed_with_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Young-stock rounds and the calendar on (PPR off). Kid K (born 1 May
    2027) has ET dose 1 on 5 Aug (booster 2 Sep). The 1 Sep sweep issues the
    kids' 4-month round and the September ET booster round: K's FMD on the
    kids' round waits FMD_CLOSTRIDIAL_SPACING (owed from 8 Sep, estimated);
    PPR and Goat Pox are asked. His ET is recorded on 3 Sep. Daily sweeps:
    no owed round on 2-14 Sep or 16 Sep; the 15 Sep owed FMD round lists
    him. This pins the interim generic 7-day spacing:
    dated-repeats-and-young-stock-guards replaces it with the register's
    'FMD a month later if an ET step lists the kid' (rows 130 and 767) and
    changes this test.

    dated-repeats-and-young-stock-guards re-baseline (register Q6): the
    September ET booster round lists K, so his FMD on the kids' round is
    owed from October's kids' round day (10 Oct, a worm-check month's
    round), estimated; no owed session lists it in September (15 Sep
    included) or on 1 October, and the 10 October kids' round asks it.

    matrix: HRDS-S-KIDS-SPACING
    """
    no_other_herd_rounds(
        monkeypatch, keep=("_ensure_young_stock_rounds", "_ensure_calendar_rounds")
    )
    pin_routes(monkeypatch, d(2027, 5, 2))
    headers, farm_id = await farm(client)
    kid = await animal(client, headers, "K-SPACING", sex="M", born=d(2027, 5, 1))
    await animal(client, headers, "ADULT")
    await seed_dose(farm_id, kid, ET, d(2027, 8, 5))
    await sweep(monkeypatch, farm_id, d(2027, 9, 1))
    kids = await latest_round(farm_id, "young_stock_first_dose_round")
    rows = await rows_of(kids.id)
    row = rows[(kid, FMD)]
    assert (row.reason, row.give_from, row.give_from_estimated) == (
        "FMD_CLOSTRIDIAL_SPACING",
        d(2027, 10, 10),
        True,
    )
    assert (row.detail or {}).get("variant") == "month_listed"
    assert (kid, PPR) not in rows and (kid, GOAT_POX) not in rows
    pin_routes(monkeypatch, d(2027, 9, 3))
    saved = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": kid,
            "type": "VACCINE",
            "schedule_template_name": ET,
            "disease_target": ET,
            "date": "2027-09-03",
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    for day in range(2, 17):
        await sweep(monkeypatch, farm_id, d(2027, 9, day))
        assert await session_rounds(farm_id, d(2027, 9, day)) == [], day
    await sweep(monkeypatch, farm_id, d(2027, 10, 1))
    assert kid not in await listed_for(farm_id, d(2027, 10, 1), FMD)
    await sweep(monkeypatch, farm_id, d(2027, 10, 10))
    october = [
        task
        for task in await herd_rounds_of(farm_id, "young_stock_first_dose_round")
        if (task.title_args or {}).get("month") == "October"
    ]
    assert len(october) == 1, october
    assert kid in await round_target_ids(october[0].id)
    assert (kid, FMD) not in await rows_of(october[0].id)


# ---------------------------------------------------------------------------
# S-ET-MAY-LOT: the May ET list holds the Qurbani lot to the catch-up
# ---------------------------------------------------------------------------
async def test_the_may_et_list_holds_the_qurbani_lot_to_the_catch_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The calendar on with the Bakrid calendar placed (2027: 17 May). A lot
    male (born 1 Jan 2026, 30 kg) and a non-lot male (born 1 Jan 2024), both
    with full ET courses. Each May ET list that lists the lot male holds one
    BAKRID_VACCINE row per component it gives (owed from 24 May, festival
    2027-05-17); the non-lot male is asked; no owed round lists the lot male
    on 15 May; the 24 May catch-up round lists him for ET (R11, I15).

    matrix: HRDS-S-ET-MAY-LOT
    """
    no_other_herd_rounds(monkeypatch, keep=("_ensure_calendar_rounds",))
    place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot_male = await animal(client, headers, "LOT-MAY", sex="M", born=d(2026, 1, 1))
    old = await animal(client, headers, "OLD-MALE", sex="M", born=d(2024, 1, 1))
    await weigh(farm_id, lot_male, d(2027, 4, 1), 30.0)
    await weigh(farm_id, old, d(2027, 4, 1), 40.0)
    await seed_dose(farm_id, lot_male, ET, d(2026, 3, 1))
    await seed_dose(farm_id, lot_male, ET, d(2026, 3, 29))
    await seed_dose(farm_id, old, ET, d(2024, 3, 1))
    await seed_dose(farm_id, old, ET, d(2024, 3, 29))
    await seed_dose(farm_id, old, ET, d(2026, 4, 20))
    await sweep(monkeypatch, farm_id, d(2027, 5, 1))
    may_et = await latest_round(farm_id, "et_hs_premonsoon_round")
    async with get_sessionmaker()() as db:
        from app.models import HealthRound

        round_ = await db.get(HealthRound, may_et.id)
        assert round_ is not None
        components = list(round_.required_components)
    rows = await rows_of(may_et.id)
    for component in components:
        row = rows[(lot_male, component)]
        assert (row.reason, row.give_from) == ("BAKRID_VACCINE", d(2027, 5, 24)), component
        assert dict(row.detail) == {"festival": "2027-05-17"}
        assert (old, component) not in rows
    await sweep(monkeypatch, farm_id, d(2027, 5, 15))
    listed = await owed_on(farm_id, d(2027, 5, 15))
    assert not [key for key, ids in listed.items() if lot_male in ids]
    await sweep(monkeypatch, farm_id, d(2027, 5, 24))
    catch_up = await owed_on(farm_id, d(2027, 5, 24))
    assert lot_male in {goat for key, ids in catch_up.items() if ET in key for goat in ids}


# ---------------------------------------------------------------------------
# O-SESSION-DAILY-FEVER, O-ORDER-SPACING, S-LATE-ROUNDS-OVERDUE
# ---------------------------------------------------------------------------
async def test_a_mark_made_while_owed_waits_for_the_first_session_after_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. A doe served on 6 Feb 2027
    is left out of the real 1 Mar FMD round (EARLY_PREGNANCY, owed from 20
    Mar); a task-less FEVER mark on 16 Mar holds her to 29 Mar. Daily sweeps
    from 15 Mar to 1 Apr: no owed round on 15 Mar nor on 16-31 Mar; the 1
    Apr session lists her (R27, I9, R8).

    matrix: HRDS-O-SESSION-DAILY-FEVER, HRDS-O-SESSION-DAILY
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    buck = await animal(client, headers, "BUCK-SD", sex="M", born=d(2023, 1, 1))
    doe = await animal(client, headers, "EARLY-DOE")
    await service(farm_id, doe, d(2027, 2, 6), outcome="PENDING", buck_id=buck)
    source = await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    row = (await rows_of(source))[(doe, FMD)]
    assert (row.reason, row.give_from) == ("EARLY_PREGNANCY", d(2027, 3, 20))
    for day in range(15, 32):
        if day == 16:
            await mark(farm_id, doe, d(2027, 3, 16), ["FEVER"])
        await sweep(monkeypatch, farm_id, d(2027, 3, day))
    assert await owed_rounds(farm_id) == []
    await sweep(monkeypatch, farm_id, d(2027, 4, 1))
    assert doe in await listed_for(farm_id, d(2027, 4, 1), FMD)


async def test_an_owed_fmd_dose_waits_for_the_same_days_owed_et_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. A real FMD round and a
    declared ET round of 1 Mar 2027 both list goat G; she is marked FEVER on
    the FMD round. The FMD list's row is FMD_CLOSTRIDIAL_SPACING (the ET
    list's same-day ask outranks the mark), the ET list's FITNESS (owed from
    15 Mar, by the sweep's refresh). 15 Mar: the owed ET round lists
    her, the owed FMD round does not (the same-day ET ask, owed from 22 Mar,
    estimated); her ET is recorded on the owed ET round. 1 Apr: the owed FMD
    round lists her (R7, R12, MC3).

    matrix: HRDS-O-ORDER-SPACING
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "G-ORDER")
    fmd = await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    et_round = await declared_round(farm_id, [ET], d(2027, 3, 1), [goat])
    marked = await client.post(
        MARKS,
        json={"task_id": fmd, "animal_ids": [goat], "signs": ["FEVER"], "temperature_c": 40.5},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    await sweep(monkeypatch, farm_id, d(2027, 3, 1))
    # Deviation from the matrix text ('FITNESS rows on both rounds'): the
    # FMD list's row is FMD_CLOSTRIDIAL_SPACING (owed from 8 Mar, estimated),
    # because the ET list asks her ET that same day and SPACING outranks
    # FITNESS in DEFERRAL_RULES; the ET list's row is FITNESS, owed from 15
    # Mar. The sessions' outcome is the matrix's.
    fmd_row = (await rows_of(fmd))[(goat, FMD)]
    assert (fmd_row.reason, fmd_row.give_from, fmd_row.give_from_estimated) == (
        "FMD_CLOSTRIDIAL_SPACING",
        d(2027, 3, 8),
        True,
    )
    et_row = (await rows_of(et_round))[(goat, ET)]
    assert (et_row.reason, et_row.give_from) == ("FITNESS", d(2027, 3, 15))
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    assert goat in await listed_for(farm_id, d(2027, 3, 15), ET)
    assert goat not in await listed_for(farm_id, d(2027, 3, 15), FMD)
    async with get_sessionmaker()() as db:
        facts = await load_deferral_facts(
            db, farm_id, [goat], [d(2027, 3, 15)], [FMD], today=d(2027, 3, 15), kind=ListKind.OWED
        )
    waiting = deferral_for(facts[goat], FMD, d(2027, 3, 15), ListKind.OWED)
    assert waiting is not None and waiting.reason.value == "FMD_CLOSTRIDIAL_SPACING"
    assert (waiting.give_from, waiting.estimated) == (d(2027, 3, 22), True)
    owed_et = next(
        task
        for task in await session_rounds(farm_id, d(2027, 3, 15))
        if (task.title_args or {}).get("components") == [ET]
    )
    pin_routes(monkeypatch, d(2027, 3, 15))
    saved = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "type": "VACCINE",
            "schedule_template_name": ET,
            "disease_target": ET,
            "task_id": owed_et.id,
            "expected_animal_ids": [goat],
            "date": "2027-03-15",
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    await sweep(monkeypatch, farm_id, d(2027, 4, 1))
    assert goat in await listed_for(farm_id, d(2027, 4, 1), FMD)


async def test_an_overdue_clostridial_duty_holds_fmd_on_a_new_round_for_7_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S-LATE-ROUNDS (overdue part): a pending pre-kidding ET + TT duty 10
    days overdue for a target of a new FMD round: her FMD row is
    FMD_CLOSTRIDIAL_SPACING, owed from today + 7 (an abandoned duty holds FMD
    while it stays pending, R7), and no IntegrityError.

    matrix: HRDS-S-LATE-ROUNDS-OVERDUE
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    doe = await animal(client, headers, "OVERDUE-DOE")
    day = d(2027, 3, 20)
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                animal_id=doe,
                title=f"{PRE_KIDDING_VACCINE_TITLE}: OVERDUE-DOE",
                title_key="pre_kidding_vaccine",
                title_args={"due_date": (day - timedelta(days=10)).isoformat()},
                due_date=day - timedelta(days=10),
                category="VACCINE",
                status="PENDING",
                auto_generated=True,
            )
        )
        await db.commit()
    source = await fmd_round(monkeypatch, farm_id, day)
    row = (await rows_of(source))[(doe, FMD)]
    assert (row.reason, row.give_from) == ("FMD_CLOSTRIDIAL_SPACING", day + timedelta(days=7))
    assert row.give_from_estimated


# ---------------------------------------------------------------------------
# Real-today route scenarios: helpers
# ---------------------------------------------------------------------------
async def own_duty(farm_id: int, animal_id: int, title: str, key: str, due: date) -> int:
    """A goat's own pending VACCINE duty (the kidding and pregnancy duties'
    titles, so its programmes parse as the real duty's)."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            animal_id=animal_id,
            title=title,
            title_key=key,
            title_args={"due_date": due.isoformat()},
            due_date=due,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        return task.id


def refused_reasons(response: httpx.Response) -> list[str]:
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["reason"] == "VACCINE_DEFERRED", body
    return [str(item) for item in body["params"]["reasons"]]


async def event_count(farm_id: int) -> int:
    from sqlalchemy import func

    from app.models import HealthEvent

    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .where(HealthEvent.farm_id == farm_id)
                )
            ).scalar_one()
        )


# ---------------------------------------------------------------------------
# R-ANIMAL-DUTY-REST, R-SINGLE-ANIMAL-CAMP-PPR, R-GUARD-ORDER-REST
# ---------------------------------------------------------------------------
async def test_a_goats_own_duties_are_judged_by_the_rule_on_their_dose_day(
    client: httpx.AsyncClient,
) -> None:
    """On the farm's real today, records of a goat's own duties with no
    'Vaccinated anyway': the post-kidding ET + TT duty at kidding + 14 and a
    kid's day-7 early ET duty answer 201 with no reasons; a pre-kidding ET +
    TT duty at EKD - 30 within 14 days of a task-less FEVER mark is refused
    [FITNESS], then 201 with the goat named and deferral_reasons ['FITNESS'];
    the same doe under a hold is refused [DISEASE_HOLD], then 201 named
    (R15, R6, R8, R25).

    matrix: HRDS-R-ANIMAL-DUTY-AFTER-KIDDING, HRDS-R-ANIMAL-DUTY-KID-ET
    matrix: HRDS-R-ANIMAL-DUTY-FEVER, HRDS-R-ANIMAL-DUTY-HOLD, HRDS-R-ANIMAL-DUTY-REST
    """
    from app.services.health import (
        KID_EARLY_ET_KEY,
        KID_EARLY_ET_TITLE,
        POST_KIDDING_ET_TT_KEY,
        POST_KIDDING_ET_TT_TITLE,
    )

    from .herd_round_deferrals_helpers import kidded, place_hold

    headers, farm_id = await farm(client)
    today = farm_today()
    buck = await animal(client, headers, "BUCK-RA", sex="M", born=d(2023, 1, 1))
    dam = await animal(client, headers, "DAM-K14")
    record = await service(farm_id, dam, today - timedelta(days=164), buck_id=buck)
    await kidded(farm_id, dam, today - timedelta(days=14), record)
    kid = await animal(client, headers, "KID-D7", born=today - timedelta(days=7))
    after_kidding = await own_duty(
        farm_id, dam, f"{POST_KIDDING_ET_TT_TITLE}: DAM-K14", POST_KIDDING_ET_TT_KEY, today
    )
    early_et = await own_duty(
        farm_id, kid, f"{KID_EARLY_ET_TITLE}: KID-D7", KID_EARLY_ET_KEY, today
    )
    base = {"scope": "animal", "type": "VACCINE", "date": today.isoformat()}
    dam_dose = await client.post(
        EVENTS,
        json={
            **base,
            "animal_id": dam,
            "task_id": after_kidding,
            "schedule_template_name": ET,
            "disease_target": "ET + TT",
        },
        headers=headers,
    )
    assert dam_dose.status_code == 201, dam_dose.text
    assert [row["deferral_reasons"] for row in dam_dose.json()] == [[]]
    kid_dose = await client.post(
        EVENTS,
        json={**base, "animal_id": kid, "task_id": early_et, "schedule_template_name": ET},
        headers=headers,
    )
    assert kid_dose.status_code == 201, kid_dose.text
    assert [row["deferral_reasons"] for row in kid_dose.json()] == [[]]
    pregnant = await animal(client, headers, "PREKID-FEVER")
    ekd = today + timedelta(days=30)
    await service(farm_id, pregnant, ekd - timedelta(days=150), expected=ekd)
    fever = await client.post(
        MARKS,
        json={"animal_ids": [pregnant], "signs": ["FEVER"], "temperature_c": 40.6},
        headers=headers,
    )
    assert fever.status_code == 200, fever.text
    pre_kidding = await own_duty(
        farm_id,
        pregnant,
        f"{PRE_KIDDING_VACCINE_TITLE}: PREKID-FEVER",
        "pre_kidding_vaccine",
        today,
    )
    body = {
        **base,
        "animal_id": pregnant,
        "task_id": pre_kidding,
        "schedule_template_name": "ET + TT pre-kidding",
    }
    before = await event_count(farm_id)
    assert refused_reasons(await client.post(EVENTS, json=body, headers=headers)) == ["FITNESS"]
    assert await event_count(farm_id) == before
    given = await client.post(
        EVENTS, json={**body, "vaccine_deferral_given_ids": [pregnant]}, headers=headers
    )
    assert given.status_code == 201, given.text
    assert [row["deferral_reasons"] for row in given.json()] == [["FITNESS"]]
    held = await animal(client, headers, "PREKID-HOLD")
    await service(farm_id, held, ekd - timedelta(days=150), expected=ekd)
    await place_hold(farm_id, held, today - timedelta(days=1))
    held_duty = await own_duty(
        farm_id, held, f"{PRE_KIDDING_VACCINE_TITLE}: PREKID-HOLD", "pre_kidding_vaccine", today
    )
    held_body = {**body, "animal_id": held, "task_id": held_duty}
    assert refused_reasons(await client.post(EVENTS, json=held_body, headers=headers)) == [
        "DISEASE_HOLD"
    ]
    named = await client.post(
        EVENTS, json={**held_body, "vaccine_deferral_given_ids": [held]}, headers=headers
    )
    assert named.status_code == 201, named.text


async def test_a_camp_ppr_dose_near_kidding_asks_the_vaccinated_anyway_tick(
    client: httpx.AsyncClient,
) -> None:
    """pa-23 part 3: a camp PPR dose on a one-animal record for a
    never-vaccinated doe at EKD - 10 (gestation day 140) is refused with
    params {animal_ids, tags, reasons ['QUIET_PERIOD'], give_from [EKD +
    14], count 1}; named as given anyway it answers 201 with
    deferral_reasons starting ['QUIET_PERIOD', 'PPR_LATE_PREGNANCY'], and
    the open PPR round is credited (R15, R6, R4).

    matrix: HRDS-R-SINGLE-ANIMAL-CAMP-PPR, HRDS-R-SINGLE-ANIMAL
    """
    from app.models import HealthRoundCoverage

    headers, farm_id = await farm(client)
    today = farm_today()
    doe = await animal(client, headers, "CAMP-PPR-DOE")
    ekd = today + timedelta(days=10)
    await service(farm_id, doe, today - timedelta(days=140), expected=ekd)
    ppr_round = await herd_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title="PPR vaccination round (repair test) — listed animals only",
        snapshot_day=today,
        title_args={"year": today.year, "due_date": today.isoformat()},
    )
    body = {
        "scope": "animal",
        "animal_id": doe,
        "type": "VACCINE",
        "schedule_template_name": PPR,
        "disease_target": PPR,
        "date": today.isoformat(),
        "notes": "Government PPR camp",
    }
    refused = await client.post(EVENTS, json=body, headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"] == {
        "animal_ids": [str(doe)],
        "tags": ["CAMP-PPR-DOE"],
        "reasons": ["QUIET_PERIOD"],
        "give_from": [(ekd + timedelta(days=14)).isoformat()],
        "count": 1,
    }
    given = await client.post(
        EVENTS, json={**body, "vaccine_deferral_given_ids": [doe]}, headers=headers
    )
    assert given.status_code == 201, given.text
    (row,) = given.json()
    assert row["deferral_reasons"][:2] == ["QUIET_PERIOD", "PPR_LATE_PREGNANCY"]
    async with get_sessionmaker()() as db:
        covered = (
            await db.execute(
                select(HealthRoundCoverage.health_event_id).where(
                    HealthRoundCoverage.task_id == ppr_round,
                    HealthRoundCoverage.animal_id == doe,
                )
            )
        ).scalar_one_or_none()
    assert covered == row["id"]


async def test_the_deferral_refusal_comes_first_and_nothing_is_written_before_the_last_answer(
    client: httpx.AsyncClient,
) -> None:
    """(1) A one-goat ET record for a quiet doe who had ET 5 days earlier,
    with a vet's next-due date 10 days after the dose: 409 VACCINE_DEFERRED;
    named, 409 next-due-short; acknowledged, 409 ET_REPEAT; acknowledged,
    201. (2) A pen record of the same product for the quiet doe and a goat
    dosed with it the day before: VACCINE_DEFERRED first, then the
    recent-dose refusal. Nothing is written before the final 201 (R22, R15,
    design G).

    matrix: HRDS-R-GUARD-ORDER-REST, HRDS-R-GUARD-ORDER
    """
    from app.api.health import NEXT_DUE_SHORT_GAP_DETAIL

    headers, farm_id = await farm(client)
    today = farm_today()
    doe = await animal(client, headers, "QUIET-ET")
    ekd = today + timedelta(days=5)
    await service(farm_id, doe, ekd - timedelta(days=150), expected=ekd)
    await seed_dose(farm_id, doe, ET, today - timedelta(days=5))
    body = {
        "scope": "animal",
        "animal_id": doe,
        "type": "VACCINE",
        "schedule_template_name": ET,
        "disease_target": ET,
        "product_name": "Raksha ET",
        "date": today.isoformat(),
        "next_due_date": (today + timedelta(days=10)).isoformat(),
        "next_due_authority": "Farm vet",
    }
    before = await event_count(farm_id)
    assert refused_reasons(await client.post(EVENTS, json=body, headers=headers)) == [
        "QUIET_PERIOD"
    ]
    body["vaccine_deferral_given_ids"] = [doe]
    short = await client.post(EVENTS, json=body, headers=headers)
    assert short.status_code == 409 and short.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    body["next_due_short_acknowledged"] = True
    repeat = await client.post(EVENTS, json=body, headers=headers)
    assert repeat.status_code == 409 and repeat.json().get("reason") == "ET_REPEAT", repeat.text
    assert await event_count(farm_id) == before
    body["et_repeat_acknowledged"] = True
    saved = await client.post(EVENTS, json=body, headers=headers)
    assert saved.status_code == 201, saved.text
    second = await animal(client, headers, "DOSED-YESTERDAY")
    quiet = await animal(client, headers, "QUIET-PEN")
    await service(farm_id, quiet, ekd - timedelta(days=150), expected=ekd)
    yesterday = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": second,
            "type": "VACCINE",
            "schedule_template_name": FMD,
            "product_name": "Raksha FMD",
            "date": (today - timedelta(days=1)).isoformat(),
        },
        headers=headers,
    )
    assert yesterday.status_code == 201, yesterday.text
    preview = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "vaccine": {"date": today.isoformat(), "schedule_template_name": FMD},
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    pen = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "type": "VACCINE",
        "schedule_template_name": FMD,
        "product_name": "Raksha FMD",
        "date": today.isoformat(),
        "expected_animal_ids": sorted([second, quiet]),
    }
    before = await event_count(farm_id)
    first = await client.post(EVENTS, json=pen, headers=headers)
    assert "QUIET_PERIOD" in refused_reasons(first)
    named = await client.post(
        EVENTS, json={**pen, "vaccine_deferral_given_ids": [quiet]}, headers=headers
    )
    assert named.status_code == 409, named.text
    assert named.json().get("reason") != "VACCINE_DEFERRED", named.text
    assert await event_count(farm_id) == before


# ---------------------------------------------------------------------------
# S-HOLD-LIFECYCLE-REST (B-F) and S-HOLD-BANNER-REST
# ---------------------------------------------------------------------------
async def test_each_held_goat_is_owed_at_the_first_session_after_her_own_clearance(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(B) Calendar, PPR and young-stock rounds off. G and G2, both held, are
    left out of the real 1 Mar 2027 FMD round (DISEASE_HOLD); G is cleared
    on 10 Mar and G2 on 16 Mar: G is listed on 15 Mar, G2 not until 1 Apr
    (R25, R12).

    matrix: HRDS-S-HOLD-LIFECYCLE-B, HRDS-S-HOLD-LIFECYCLE-REST
    """
    from .herd_round_deferrals_helpers import hold_action

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    first = await animal(client, headers, "G-CLEARED-10")
    second = await animal(client, headers, "G2-CLEARED-16")
    for goat in (first, second):
        await hold_action(farm_id, goat, "PLACED", d(2027, 2, 25), held=True)
    source = await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    rows = await rows_of(source)
    assert {rows[(goat, FMD)].reason for goat in (first, second)} == {"DISEASE_HOLD"}
    await hold_action(farm_id, first, "CLEARED", d(2027, 3, 10), held=False)
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    listed = await listed_for(farm_id, d(2027, 3, 15), FMD)
    assert first in listed and second not in listed
    await hold_action(farm_id, second, "CLEARED", d(2027, 3, 16), held=False)
    await sweep(monkeypatch, farm_id, d(2027, 4, 1))
    assert second in await listed_for(farm_id, d(2027, 4, 1), FMD)


async def test_a_hold_judges_each_record_by_its_dose_day_and_the_episode_start(
    client: httpx.AsyncClient,
) -> None:
    """On the farm's real today. (C) A one-goat FMD record dated the day
    before a goat's hold was keyed in answers 201. (D) A suspicion record
    dated 3 days back (entered today) starts her episode then: an FMD record
    dated 2 days back is refused DISEASE_HOLD, since 3 days back. (F) A hold
    placed between a pen review and its write: the write is refused naming
    her (R25, R24).

    matrix: HRDS-S-HOLD-LIFECYCLE-C, HRDS-S-HOLD-LIFECYCLE-D, HRDS-S-HOLD-LIFECYCLE-F
    """
    from .herd_round_deferrals_helpers import place_hold, suspicion_record

    headers, farm_id = await farm(client)
    today = farm_today()
    base = {
        "scope": "animal",
        "type": "VACCINE",
        "schedule_template_name": FMD,
        "disease_target": FMD,
    }
    keyed = await animal(client, headers, "HELD-FROM-TODAY")
    await place_hold(farm_id, keyed, today)
    before_hold = await client.post(
        EVENTS,
        json={**base, "animal_id": keyed, "date": (today - timedelta(days=1)).isoformat()},
        headers=headers,
    )
    assert before_hold.status_code == 201, before_hold.text
    suspected = await animal(client, headers, "SUSPECTED-3")
    await suspicion_record(client, headers, suspected, today - timedelta(days=3), "PPR")
    refused = await client.post(
        EVENTS,
        json={**base, "animal_id": suspected, "date": (today - timedelta(days=2)).isoformat()},
        headers=headers,
    )
    assert refused_reasons(refused) == ["DISEASE_HOLD"]
    check = await client.post(
        CHECK,
        json={
            "animal_id": suspected,
            "type": "VACCINE",
            "schedule_template_name": FMD,
            "date": (today - timedelta(days=2)).isoformat(),
        },
        headers=headers,
    )
    (deferral,) = check.json()["deferrals"]
    assert deferral["detail"]["since"] == (today - timedelta(days=3)).isoformat()
    pen_goat = await animal(client, headers, "PEN-HELD-LATER")
    round_id = await declared_round(farm_id, [FMD], today, [pen_goat])
    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": FMD,
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert pen_goat in review.json()["target_animal_ids"]
    await place_hold(farm_id, pen_goat, today)
    written = await client.post(
        EVENTS,
        json={
            **base,
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "expected_animal_ids": review.json()["target_animal_ids"],
            "date": today.isoformat(),
        },
        headers=headers,
    )
    assert written.status_code == 409, written.text
    assert str(pen_goat) in written.json()["params"]["animal_ids"]


async def test_a_hold_on_a_half_covered_goat_defers_only_what_is_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(E) Goat E is the only target of an FMD + PPR round whose FMD unit is
    covered; she is then held. The sweep's refresh writes her PPR row only
    (DISEASE_HOLD), round_counts leaves no unit, and the round closes DONE
    by nobody; her death later writes no exclusion (R25, R12).

    matrix: HRDS-S-HOLD-LIFECYCLE-E, HRDS-S-HOLD-LIFECYCLE
    """
    from app.models import HealthRound, HealthRoundCoverage, HealthRoundExclusion
    from app.services.health_rounds import round_counts

    from .herd_round_deferrals_helpers import place_hold, set_status, task_of

    headers, farm_id = await farm(client)
    today = farm_today()
    goat = await animal(client, headers, "E-HALF")
    round_id = await declared_round(farm_id, [FMD, PPR], today, [goat])
    dose = await seed_dose(farm_id, goat, FMD, today)
    async with get_sessionmaker()() as db:
        db.add(
            HealthRoundCoverage(
                farm_id=farm_id,
                task_id=round_id,
                animal_id=goat,
                component=FMD,
                health_event_id=dose,
            )
        )
        await db.commit()
    await place_hold(farm_id, goat, today)
    await sweep(monkeypatch, farm_id, today)
    rows = await rows_of(round_id)
    assert set(rows) == {(goat, PPR)} and rows[(goat, PPR)].reason == "DISEASE_HOLD"
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, round_id)
        assert round_ is not None
        _total, _excluded, _covered, remaining = await round_counts(db, round_)
    assert remaining == 0
    closed = await task_of(round_id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    await set_status(goat, "DEAD", today)
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRoundExclusion, (round_id, goat)) is None


async def test_every_vaccine_review_shows_the_open_holds_until_they_are_cleared(
    client: httpx.AsyncClient,
) -> None:
    """On the farm's real today: H in FOUNDATION held for suspected PPR 3
    days back, and a dead goat whose suspicion record placed a hold. The
    MALE_KIDS pen review of an FMD round, an unlinked vaccine review and the
    round's progress each list both (count 2), H with FOUNDATION, PPR and her
    episode's start; after both are cleared every read shows none (R25,
    R22).

    matrix: HRDS-S-HOLD-BANNER-REST, HRDS-S-HOLD-BANNER
    """
    from .herd_round_deferrals_helpers import (
        clear_hold_route,
        set_status,
        suspicion_record,
    )

    headers, farm_id = await farm(client)
    today = farm_today()
    held = await animal(client, headers, "H-BANNER")
    dead = await animal(client, headers, "DEAD-HELD")
    male = await animal(client, headers, "MK-MALE", sex="M", born=today - timedelta(days=200))
    from .herd_round_deferrals_helpers import set_bucket

    await set_bucket(male, "MALE_KIDS", moved_on=today - timedelta(days=30))
    await suspicion_record(client, headers, held, today - timedelta(days=3), "PPR")
    await suspicion_record(client, headers, dead, today - timedelta(days=2), "PPR")
    await set_status(dead, "DEAD", today - timedelta(days=1))
    round_id = await declared_round(farm_id, [FMD], today, [male])

    async def reads() -> list[tuple[int, list[tuple[int, str | None]]]]:
        found = []
        for body in (
            {"scope": "bucket", "bucket": "MALE_KIDS", "task_id": round_id, "round_component": FMD},
            {
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "vaccine": {"date": today.isoformat(), "schedule_template_name": FMD},
            },
        ):
            review = await client.post(PREVIEW, json=body, headers=headers)
            assert review.status_code == 200, review.text
            payload = review.json()
            found.append(
                (
                    payload["open_disease_hold_count"],
                    [(item["animal_id"], item["since"]) for item in payload["open_disease_holds"]],
                )
            )
        progress = await client.get(f"/api/health/rounds/{round_id}", headers=headers)
        assert progress.status_code == 200, progress.text
        found.append(
            (
                progress.json()["open_disease_hold_count"],
                [
                    (item["animal_id"], item["since"])
                    for item in progress.json()["open_disease_holds"]
                ],
            )
        )
        return found

    for count, holds in await reads():
        assert count == 2
        assert dict(holds)[held] == (today - timedelta(days=3)).isoformat()
        assert dead in dict(holds)
    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": round_id,
            "round_component": FMD,
        },
        headers=headers,
    )
    (entry,) = [item for item in review.json()["open_disease_holds"] if item["animal_id"] == held]
    assert (entry["current_bucket"], entry["disease"]) == ("FOUNDATION", "PPR")
    await clear_hold_route(client, headers, held)
    await clear_hold_route(client, headers, dead)
    for count, holds in await reads():
        assert (count, holds) == (0, [])


# ---------------------------------------------------------------------------
# S-RELEASE-JOIN, S-PEN-REVIEW-PAGING, S-PEN-REVIEW-EMPTY-HERD
# ---------------------------------------------------------------------------
async def test_goats_joining_an_open_round_are_judged_on_the_day_they_join(
    client: httpx.AsyncClient,
) -> None:
    """On the farm's real today. Adult females of unknown age released from
    a purchase batch while a herd Goat Pox round is open join it with
    LIVE_VACCINE_POSSIBLE_PREGNANCY rows dated the release day, owed from
    purchase + 214 (estimated); a doe with EKD in 8 days added by hand to an
    open FMD round gets QUIET_PERIOD, owed from EKD + 14 (estimated). Both
    are under deferred in their pen review and in neither set (R2, R6, D5).

    matrix: HRDS-S-RELEASE-JOIN
    """
    from sqlalchemy import update

    from app.models import Animal

    from .test_animals_01_release_by_sex import finish_prerequisites, new_batch

    headers, farm_id = await farm(client)
    today = farm_today()
    await animal(client, headers, "HERD-DOE")
    goat_pox = await herd_round(
        farm_id,
        title_key="goat_pox_round",
        title="Goat pox round (repair test) — listed animals only",
        snapshot_day=today,
        title_args={"year": today.year, "due_date": today.isoformat()},
    )
    fmd = await herd_round(
        farm_id,
        title_key="fmd_vaccination_round",
        title="FMD vaccination round (repair test) — listed animals only",
        snapshot_day=today,
        title_args={
            "year": today.year,
            "month": today.strftime("%B"),
            "due_date": today.isoformat(),
        },
    )
    bought = today - timedelta(days=44)
    batch_id = await new_batch(client, headers, sex="F", count=2, batch_date=bought)
    async with get_sessionmaker()() as db:
        females = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
        await db.execute(
            update(Animal)
            .where(Animal.id.in_(females))
            .values(estimated_dob=None, date_of_birth=None)
        )
        await db.commit()
    release_id = await finish_prerequisites(batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text
    rows = await rows_of(goat_pox)
    for goat in females:
        row = rows[(goat, GOAT_POX)]
        assert (row.reason, row.deferred_on) == ("LIVE_VACCINE_POSSIBLE_PREGNANCY", today)
        assert (row.give_from, row.give_from_estimated) == (bought + timedelta(days=214), True)
    near = await animal(client, headers, "EKD-PLUS-8")
    ekd = today + timedelta(days=8)
    await service(farm_id, near, ekd - timedelta(days=150), expected=ekd)
    added = await client.post(
        f"/api/health/rounds/{fmd}/targets",
        json={"animal_ids": [near], "reason": "Bought from a neighbour"},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    row = (await rows_of(fmd))[(near, FMD)]
    assert (row.reason, row.give_from, row.give_from_estimated) == (
        "QUIET_PERIOD",
        ekd + timedelta(days=14),
        True,
    )
    for task_id, component, goats in ((goat_pox, GOAT_POX, females), (fmd, FMD, [near])):
        review = await client.post(
            PREVIEW,
            json={
                "scope": "bucket",
                "bucket": "FOUNDATION",
                "task_id": task_id,
                "round_component": component,
            },
            headers=headers,
        )
        assert review.status_code == 200, review.text
        listed = set(review.json()["target_animal_ids"])
        deferred = {item["animal_id"] for item in review.json()["deferred"]}
        assert set(goats) <= deferred
        assert not set(goats) & listed


async def test_a_pen_review_in_sets_lists_the_unmarked_and_names_every_marked_goat(
    client: httpx.AsyncClient,
) -> None:
    """400 goats in one pen on a started herd FMD round; the 260 lowest ids
    got task-less FEVER marks today (no rows written yet). A linked review in
    sets (allow_partial) answers 200: the 140 highest ids, the 260 marked
    goats under deferred (FITNESS, not stored), has_more false, matching_count
    140 (R22, MC12).

    matrix: HRDS-S-PEN-REVIEW-PAGING
    """
    from app.models import Animal, Farm, VaccineFitnessMark

    headers, farm_id = await farm(client)
    today = farm_today()
    async with get_sessionmaker()() as db:
        owner = (await db.get(Farm, farm_id)).owner_id  # type: ignore[union-attr]
        goats = [
            Animal(
                farm_id=farm_id,
                tag_number=f"PEN-{index:03d}",
                sex="F",
                source="PURCHASED",
                status="ACTIVE",
                current_bucket="FOUNDATION",
                estimated_dob=d(2022, 1, 1),
            )
            for index in range(400)
        ]
        db.add_all(goats)
        await db.commit()
        ids = sorted(goat.id for goat in goats)
    round_id = await declared_round(farm_id, [FMD], today, ids)
    async with get_sessionmaker()() as db:
        db.add_all(
            [
                VaccineFitnessMark(
                    farm_id=farm_id,
                    animal_id=goat,
                    marked_on=today,
                    signs=["FEVER"],
                    temperature_c=40.5,
                    recorded_by_id=owner,
                )
                for goat in ids[:260]
            ]
        )
        await db.commit()
    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": FMD,
            "allow_partial": True,
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == ids[260:]
    assert sorted(item["animal_id"] for item in body["deferred"]) == ids[:260]
    assert {(item["reason"], item["stored"]) for item in body["deferred"]} == {("FITNESS", False)}
    assert body["has_more"] is False
    assert body["matching_count"] == 140


async def test_a_pen_whose_every_target_is_deferred_reviews_empty_never_400(
    client: httpx.AsyncClient,
) -> None:
    """A herd round's pen whose remaining targets are all deferred, two by
    stored rows and one live today: 200 with target_animal_ids [] and the
    three under deferred (stored true, true, false), never 400 (R22).

    matrix: HRDS-S-PEN-REVIEW-EMPTY-HERD, HRDS-S-PEN-REVIEW-EMPTY
    """
    headers, farm_id = await farm(client)
    today = farm_today()
    goats = [await animal(client, headers, f"EMPTY-{index}") for index in range(3)]
    round_id = await declared_round(farm_id, [FMD], today, goats)
    stored = await client.post(
        MARKS,
        json={
            "task_id": round_id,
            "animal_ids": goats[:2],
            "signs": ["FEVER"],
            "temperature_c": 40.2,
        },
        headers=headers,
    )
    assert stored.status_code == 200, stored.text
    live = await client.post(
        MARKS, json={"animal_ids": [goats[2]], "signs": ["ILL"]}, headers=headers
    )
    assert live.status_code == 200, live.text
    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": FMD,
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == []
    assert {item["animal_id"]: item["stored"] for item in review.json()["deferred"]} == {
        goats[0]: True,
        goats[1]: True,
        goats[2]: False,
    }


# ---------------------------------------------------------------------------
# S-FITNESS-MARK-STORED (A, B, C) and S-FITNESS-ROUTE-REST
# ---------------------------------------------------------------------------
async def test_a_stored_mark_defers_on_every_list_its_signs_stop(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. (A) Male G owes PPR from a
    FITNESS row (owed from 12 Mar); a FAMACHA 4-5 mark on an FMD-only round
    on 10 Mar is stored with no FMD row, and holds his PPR: not listed on 15
    Mar (owed from 24 Mar), listed on 1 Apr. (B) A target already covered on
    an FMD round is marked FEVER 40.3 there: no row; a herd Goat Pox round
    started 3 days later writes her FITNESS row. (C) A task-less FEVER mark
    from the one-animal form; an ET list made later lists her, and the
    sweep's refresh writes her FITNESS row there (R8). (Deviation: C's list
    is an owner-declared ET round, not a young-stock booster round.)

    matrix: HRDS-S-FITNESS-MARK-STORED-A, HRDS-S-FITNESS-MARK-STORED-B
    matrix: HRDS-S-FITNESS-MARK-STORED-C, HRDS-S-FITNESS-MARK-STORED
    """
    from .herd_round_deferrals_helpers import marks_of

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    male = await animal(client, headers, "G-STORED", sex="M", born=d(2024, 1, 1))
    ppr_source = await declared_round(farm_id, [PPR], d(2027, 2, 26), [male])
    pin_day(monkeypatch, d(2027, 2, 26))
    first = await client.post(
        MARKS,
        json={"task_id": ppr_source, "animal_ids": [male], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    assert (await rows_of(ppr_source))[(male, PPR)].give_from == d(2027, 3, 12)
    fmd_only = await declared_round(farm_id, [FMD], d(2027, 3, 10), [male])
    pin_day(monkeypatch, d(2027, 3, 10))
    second = await client.post(
        MARKS,
        json={"task_id": fmd_only, "animal_ids": [male], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json()["deferred"] == []
    assert len(await marks_of(male)) == 2
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    assert male not in await listed_for(farm_id, d(2027, 3, 15), PPR)
    await sweep(monkeypatch, farm_id, d(2027, 4, 1))
    assert male in await listed_for(farm_id, d(2027, 4, 1), PPR)
    covered = await animal(client, headers, "COVERED-FEVER")
    await seed_dose(farm_id, covered, FMD, d(2027, 6, 1))
    round_b = await fmd_round(monkeypatch, farm_id, d(2027, 6, 1))
    fever = await client.post(
        MARKS,
        json={
            "task_id": round_b,
            "animal_ids": [covered],
            "signs": ["FEVER"],
            "temperature_c": 40.3,
        },
        headers=headers,
    )
    assert fever.status_code == 200, fever.text
    assert (covered, FMD) not in await rows_of(round_b)
    pin_day(monkeypatch, d(2027, 6, 4))
    goat_pox = await herd_round(
        farm_id,
        title_key="goat_pox_round",
        title="Goat pox round (repair test) — listed animals only",
        snapshot_day=d(2027, 6, 4),
        title_args={"year": 2027, "due_date": "2027-06-04"},
    )
    assert (await rows_of(goat_pox))[(covered, GOAT_POX)].reason == "FITNESS"
    lone = await animal(client, headers, "TASKLESS-FEVER")
    pin_day(monkeypatch, d(2027, 7, 5))
    taskless = await client.post(
        MARKS,
        json={"animal_ids": [lone], "signs": ["FEVER"], "temperature_c": 40.1},
        headers=headers,
    )
    assert taskless.status_code == 200, taskless.text
    et_list = await declared_round(farm_id, [ET], d(2027, 7, 5), [lone])
    await sweep(monkeypatch, farm_id, d(2027, 7, 5))
    assert (await rows_of(et_list))[(lone, ET)].reason == "FITNESS"


async def test_the_mark_route_refuses_lists_that_ask_no_dose_today_and_stores_nothing(
    client: httpx.AsyncClient,
) -> None:
    """POST /api/health/fitness-marks on a round not started, a DONE round,
    a round due tomorrow, a batch day-10 PPR duty naming an animal outside
    its batch, and a pre-kidding ET + TT duty naming another goat: 409, and
    no mark is stored. On the pre-kidding duty's own doe: 200, the mark keeps
    the duty and writes no row (her own duty is no round). A view-only user:
    403 (R8, D8).

    matrix: HRDS-S-FITNESS-ROUTE-REST, HRDS-S-FITNESS-ROUTE
    """
    from sqlalchemy import func

    from app.models import VaccineFitnessMark

    from .herd_round_deferrals_helpers import batch_with_duties
    from .test_feeding_extended import worker_headers

    headers, farm_id = await farm(client)
    today = farm_today()
    goat = await animal(client, headers, "ROUTE-GOAT")
    async with get_sessionmaker()() as db:
        unstarted = Task(
            farm_id=farm_id,
            title="Owner's herd round (not started)",
            title_key="deferral_test_round",
            title_args={"due_date": today.isoformat()},
            due_date=today,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(unstarted)
        await db.commit()
        unstarted_id = unstarted.id
    done = await declared_round(farm_id, [FMD], today, [goat])
    async with get_sessionmaker()() as db:
        from datetime import datetime

        from sqlalchemy import update

        await db.execute(
            update(Task)
            .where(Task.id == done)
            .values(status="DONE", completed_at=datetime(2026, 12, 1, 6, 30))
        )
        await db.commit()
    tomorrow = await declared_round(farm_id, [FMD], today + timedelta(days=1), [goat])
    batch_id, batch_goats, duties = await batch_with_duties(client, headers, farm_id, count=2)
    doe = await animal(client, headers, "PREKID-OWN")
    duty = await own_duty(
        farm_id, doe, f"{PRE_KIDDING_VACCINE_TITLE}: PREKID-OWN", "pre_kidding_vaccine", today
    )
    del batch_id, batch_goats
    for task_id, animal_id in (
        (unstarted_id, goat),
        (done, goat),
        (tomorrow, goat),
        (duties["quarantine_ppr_vaccine"].id, goat),
        (duty, goat),
    ):
        refused = await client.post(
            MARKS,
            json={"task_id": task_id, "animal_ids": [animal_id], "signs": ["FAMACHA_4_5"]},
            headers=headers,
        )
        assert refused.status_code == 409, (task_id, refused.text)
    async with get_sessionmaker()() as db:
        count = (
            await db.execute(
                select(func.count())
                .select_from(VaccineFitnessMark)
                .where(VaccineFitnessMark.farm_id == farm_id)
            )
        ).scalar_one()
    assert count == 0
    own = await client.post(
        MARKS,
        json={"task_id": duty, "animal_ids": [doe], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert own.status_code == 200, own.text
    assert [mark["task_id"] for mark in own.json()["marks"]] == [duty]
    assert own.json()["deferred"] == []
    viewer = await worker_headers(client, headers, "VIEWER", "viewer.route@example.com")
    forbidden = await client.post(
        MARKS, json={"animal_ids": [goat], "signs": ["ILL"]}, headers=viewer
    )
    assert forbidden.status_code == 403, forbidden.text


# ---------------------------------------------------------------------------
# R-BACKDATED-A and B-EXACT-SET-REST
# ---------------------------------------------------------------------------
async def test_a_backdated_pen_record_before_her_quiet_row_doses_her_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 2026 timeline (calendar, PPR and young-stock rounds off). A doe on
    the real 1 Mar FMD round enters her quiet period on 3 Mar (EKD 16 Mar);
    the 3 Mar refresh writes her QUIET row. On 4 Mar a pen review with
    event_date 2 Mar lists her, and the pen record dated 2 Mar answers 201:
    coverage of her deferred unit is counted once, and her owed dose is
    settled by that coverage (R24, R12).

    matrix: HRDS-R-BACKDATED-A, HRDS-R-BACKDATED
    """
    from app.models import HealthRound
    from app.services.health_rounds import owed_doses, round_counts

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    doe = await animal(client, headers, "BACKDATED-DOE")
    other = await animal(client, headers, "OTHER-ON-ROUND")
    ekd = d(2026, 3, 16)
    await service(farm_id, doe, ekd - timedelta(days=150), expected=ekd)
    source = await fmd_round(monkeypatch, farm_id, d(2026, 3, 1))
    assert (doe, FMD) not in await rows_of(source)
    await sweep(monkeypatch, farm_id, d(2026, 3, 3))
    row = (await rows_of(source))[(doe, FMD)]
    assert (row.reason, row.deferred_on) == ("QUIET_PERIOD", d(2026, 3, 3))
    pin_day(monkeypatch, d(2026, 3, 4))
    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": source,
            "round_component": FMD,
            "event_date": "2026-03-02",
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert doe in review.json()["target_animal_ids"]
    saved = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "type": "VACCINE",
            "schedule_template_name": FMD,
            "disease_target": FMD,
            "task_id": source,
            "expected_animal_ids": review.json()["target_animal_ids"],
            "date": "2026-03-02",
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    assert {row["animal_id"] for row in saved.json()} == {doe, other}
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, source)
        assert round_ is not None
        total, excluded, covered_count, remaining = await round_counts(db, round_)
        owed = await owed_doses(db, farm_id, animal_ids=[doe], programmes=[FMD])
    assert (total, excluded, covered_count, remaining) == (2, 0, 2, 0)
    assert owed == {}


async def test_a_linked_batch_duty_takes_exactly_its_reviews_set(
    client: httpx.AsyncClient,
) -> None:
    """The linked goat pox duty: with the reviewed set (the bought adult
    female left out) 201, plus her author-less row; with an unlinked
    preview's set reused for the linked write, 409 (stale); with a listed
    male marked FEVER between the review and the write, 409
    VACCINE_DEFERRED naming him (R14, R22, R24).

    matrix: HRDS-B-EXACT-SET-REST, HRDS-B-EXACT-SET
    """
    from .herd_round_deferrals_helpers import (
        batch_with_duties,
        deferral_rows,
        linked_review,
        record_duty,
        set_animal,
    )

    headers, farm_id = await farm(client)
    batch_id, (female, male), duties = await batch_with_duties(client, headers, farm_id, count=2)
    await set_animal(male, sex="M")
    duty = duties["quarantine_goat_pox_vaccine"]
    review = await linked_review(client, headers, batch_id, duty)
    assert review["target_animal_ids"] == [male]
    unlinked = await client.post(
        PREVIEW, json={"scope": "batch", "purchase_batch_id": batch_id}, headers=headers
    )
    assert unlinked.status_code == 200, unlinked.text
    reused = await record_duty(
        client, headers, batch_id, duty, unlinked.json()["target_animal_ids"]
    )
    assert reused.status_code == 409, reused.text
    marked = await client.post(
        MARKS,
        json={"animal_ids": [male], "signs": ["FEVER"], "temperature_c": 40.4},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    refused = await record_duty(client, headers, batch_id, duty, [male])
    assert refused.status_code == 409, refused.text
    assert refused.json()["params"]["animal_ids"] == [str(male)]
    second_id, (second_female, second_male), second_duties = await batch_with_duties(
        client, headers, farm_id, count=2
    )
    await set_animal(second_male, sex="M")
    second_duty = second_duties["quarantine_goat_pox_vaccine"]
    second_review = await linked_review(client, headers, second_id, second_duty)
    assert second_review["target_animal_ids"] == [second_male]
    saved = await record_duty(client, headers, second_id, second_duty, [second_male])
    assert saved.status_code == 201, saved.text
    rows = await deferral_rows(second_duty.id)
    assert set(rows) == {(second_female, GOAT_POX)}
    assert rows[(second_female, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    del female


# ---------------------------------------------------------------------------
# O-RELEASED-PPR: the day-unknown rule on owed lists, and its end
# ---------------------------------------------------------------------------
async def test_a_possibly_pregnant_doe_with_no_adult_ppr_is_owed_once_her_day_is_known(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(b) Calendar, PPR and young-stock rounds off. A doe in BREEDING with
    no service and no adult PPR dose is left out of a real 1 Mar 2027 PPR
    round (PPR_PREGNANCY_DAY_UNKNOWN). No session lists her while she has no
    service; a service on 20 Mar makes her day known: not listed before
    gestation day 42 (15 Apr is day 26), listed at the first session on days
    42-89 (1 May, day 42), never from day 90 (R3, R4, R12, R27).

    matrix: HRDS-O-RELEASED-PPR
    """
    from .herd_round_deferrals_helpers import set_bucket

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    buck = await animal(client, headers, "BUCK-RP", sex="M", born=d(2023, 1, 1))
    doe = await animal(client, headers, "BREEDING-NO-PPR")
    await set_bucket(doe, "BREEDING", moved_on=d(2027, 2, 1))
    pin_day(monkeypatch, d(2027, 3, 1))
    source = await herd_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title="PPR vaccination round (repair test) — listed animals only",
        snapshot_day=d(2027, 3, 1),
        title_args={"year": 2027, "due_date": "2027-03-01"},
    )
    assert (await rows_of(source))[(doe, PPR)].reason == "PPR_PREGNANCY_DAY_UNKNOWN"
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    assert doe not in await listed_for(farm_id, d(2027, 3, 15), PPR)
    await service(farm_id, doe, d(2027, 3, 20), outcome="PENDING", buck_id=buck)
    for session in (d(2027, 4, 1), d(2027, 4, 15)):
        await sweep(monkeypatch, farm_id, session)
        assert doe not in await listed_for(farm_id, session, PPR), session
    await sweep(monkeypatch, farm_id, d(2027, 5, 1))
    assert doe in await listed_for(farm_id, d(2027, 5, 1), PPR)
    async with get_sessionmaker()() as db:
        facts = await load_deferral_facts(
            db, farm_id, [doe], [d(2027, 6, 18)], [PPR], today=d(2027, 6, 18), kind=ListKind.OWED
        )
    late = deferral_for(facts[doe], PPR, d(2027, 6, 18), ListKind.OWED)
    assert late is not None and late.reason.value == "PPR_LATE_PREGNANCY"


# ---------------------------------------------------------------------------
# S-VOID-CATCHUP-1 and O-SETTLE-BY-SOURCE-BOOSTER
# ---------------------------------------------------------------------------
async def test_a_voided_dose_asked_again_is_judged_by_its_catch_up_list(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 2026 timeline (calendar, PPR and young-stock rounds off). Doe D is
    dosed ET from an owner's 1 Mar ET round, which closes DONE. On 20 Mar
    (EKD 30 Mar) the dose is voided with 'ask again'. Deviation from the
    matrix text: the void ladder as built (hfu-09, health-07) issues no
    catch-up round here (it reports NOT_ASKED_AGAIN), so the list that asks
    her again is the next herd round: an ET round of 1 Apr, whose refresh
    leaves her out after her kidding (30 Mar, recorded directly: no
    post-kidding duty holds her) as QUIET_PERIOD, owed from 13 Apr; the 15
    Apr owed ET round lists her (R12, R6, R21, D11).

    matrix: HRDS-S-VOID-CATCHUP-1, HRDS-S-VOID-CATCHUP
    """
    from .herd_round_deferrals_helpers import kidded, task_of
    from .test_health_event_void import void

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    doe = await animal(client, headers, "D-VOIDED")
    ekd = d(2026, 3, 30)
    # An off-farm service (no herd buck on the round): she is its only goat.
    record = await service(farm_id, doe, ekd - timedelta(days=150), expected=ekd)
    source = await declared_round(farm_id, [ET], d(2026, 3, 1), [doe])
    pin_day(monkeypatch, d(2026, 3, 1))
    dosed = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "type": "VACCINE",
            "schedule_template_name": ET,
            "disease_target": ET,
            "task_id": source,
            "expected_animal_ids": [doe],
            "date": "2026-03-01",
        },
        headers=headers,
    )
    assert dosed.status_code == 201, dosed.text
    assert (await task_of(source)).status == "DONE"
    event_id = dosed.json()[0]["id"]
    pin_day(monkeypatch, d(2026, 3, 20))
    voided = await void(client, headers, event_id, ask_again=True, key="repair-void-1")
    assert voided.status_code == 200, voided.text
    assert voided.json()["catch_ups"] == []
    assert [item["reason"] for item in voided.json()["unasked"]] == ["NOT_ASKED_AGAIN"]
    await kidded(farm_id, doe, ekd, record)
    april = await declared_round(farm_id, [ET], d(2026, 4, 1), [doe])
    for session in (d(2026, 4, 1), d(2026, 4, 15)):
        await sweep(monkeypatch, farm_id, session)
    row = (await rows_of(april))[(doe, ET)]
    assert (row.reason, row.give_from) == ("QUIET_PERIOD", d(2026, 4, 13))
    assert doe not in await listed_for(farm_id, d(2026, 4, 1), ET)
    assert doe in await listed_for(farm_id, d(2026, 4, 15), ET)


async def test_a_booster_rounds_late_camp_dose_settles_what_its_course_admits(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Young-stock rounds on (calendar and PPR off). Kids K1 and K2 (born 1
    Oct 2026, complete kid ET courses, one FMD dose on 1 Feb 2027) are listed
    by the 1 Mar booster round and marked FEVER on it (FITNESS, owed from 15
    Mar). On 10 Mar K1's camp FMD booster dated 27 Feb is entered: the
    booster round's own course admits it as of 1 Mar, so his owed FMD is
    settled and the 15 Mar session lists K2 only (R12 settlement (ii)).

    matrix: HRDS-O-SETTLE-BY-SOURCE-BOOSTER
    """
    no_other_herd_rounds(monkeypatch, keep=("_ensure_young_stock_rounds",))
    headers, farm_id = await farm(client)
    born = d(2026, 10, 1)
    kids = [await animal(client, headers, f"K{index}-BOOST", born=born) for index in (1, 2)]
    for kid in kids:
        await seed_dose(farm_id, kid, ET, d(2026, 12, 1))
        await seed_dose(farm_id, kid, ET, d(2026, 12, 29))
        await seed_dose(farm_id, kid, FMD, d(2027, 2, 1))
        await seed_dose(farm_id, kid, PPR, d(2027, 2, 1))
        await seed_dose(farm_id, kid, GOAT_POX, d(2027, 2, 1))
    await sweep(monkeypatch, farm_id, d(2027, 3, 1))
    booster = await latest_round(farm_id, "young_stock_booster_round")
    marked = await client.post(
        MARKS,
        json={"task_id": booster.id, "animal_ids": kids, "signs": ["FEVER"], "temperature_c": 40.3},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    rows = await rows_of(booster.id)
    assert {rows[(kid, FMD)].reason for kid in kids} == {"FITNESS"}
    pin_routes(monkeypatch, d(2027, 3, 10))
    camp = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": kids[0],
            "type": "VACCINE",
            "schedule_template_name": FMD,
            "disease_target": FMD,
            "date": "2027-02-27",
            "notes": "Camp booster, slip found late",
        },
        headers=headers,
    )
    assert camp.status_code == 201, camp.text
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    listed = await listed_for(farm_id, d(2027, 3, 15), FMD)
    assert kids[1] in listed and kids[0] not in listed


# ---------------------------------------------------------------------------
# S-PROGRESS: the round's progress carries every deferral
# ---------------------------------------------------------------------------
async def test_the_rounds_progress_shows_stored_and_live_deferrals_and_counts_them(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The S-FMD-MARCH farm swept on 1 Mar 2027 (full calendar). The FMD
    round's progress: each target with a row carries it (stored), and
    deferred_targets and deferred_units match the rows; a task-less FEVER
    mark on an asked adult shows a live FITNESS line (stored false) before
    the next sweep and a stored one after; no target carries a LIVE_VACCINE
    pregnancy note; once the round is DONE it shows stored rows only (R1,
    R13, D12).

    matrix: HRDS-S-PROGRESS
    """
    from datetime import datetime

    from sqlalchemy import update

    from .herd_round_deferrals_helpers import march_farm_with_headers, mark

    goats, headers = await march_farm_with_headers(client, monkeypatch)
    farm_id = goats["farm"]
    await sweep(monkeypatch, farm_id, d(2027, 3, 1))
    fmd = await latest_round(farm_id, "fmd_vaccination_round")
    rows = await rows_of(fmd.id)

    async def progress() -> dict[str, object]:
        read = await client.get(f"/api/health/rounds/{fmd.id}?limit=200", headers=headers)
        assert read.status_code == 200, read.text
        body: dict[str, object] = read.json()
        return body

    body = await progress()
    targets = {item["animal_id"]: item for item in body["targets"]}  # type: ignore[attr-defined]
    for (animal_id, programme), row in rows.items():
        lines = [line for line in targets[animal_id]["deferrals"] if line["programme"] == programme]
        assert [(line["reason"], line["stored"]) for line in lines] == [(row.reason, True)]
    assert body["deferred_targets"] == len({animal_id for animal_id, _p in rows})
    assert body["deferred_units"] == len(rows)
    for item in targets.values():
        assert not [note for note in item.get("pregnancy_notes") or [] if "LIVE" in note["kind"]]
    adult = goats["adult_a"]
    await mark(farm_id, adult, d(2027, 3, 1), ["FEVER"])
    pin_day(monkeypatch, d(2027, 3, 1))
    before = {item["animal_id"]: item for item in (await progress())["targets"]}  # type: ignore[attr-defined]
    assert [(line["reason"], line["stored"]) for line in before[adult]["deferrals"]] == [
        ("FITNESS", False)
    ]
    await sweep(monkeypatch, farm_id, d(2027, 3, 1))
    after = {item["animal_id"]: item for item in (await progress())["targets"]}  # type: ignore[attr-defined]
    assert [(line["reason"], line["stored"]) for line in after[adult]["deferrals"]] == [
        ("FITNESS", True)
    ]
    await mark(farm_id, goats["adult_b"], d(2027, 3, 1), ["FEVER"])
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == fmd.id)
            .values(status="DONE", completed_at=datetime(2027, 3, 1, 6, 30))
        )
        await db.commit()
    done = {item["animal_id"]: item for item in (await progress())["targets"]}  # type: ignore[attr-defined]
    assert done[goats["adult_b"]]["deferrals"] == []
    assert all(line["stored"] for item in done.values() for line in item["deferrals"])


# ---------------------------------------------------------------------------
# S-VET-REVIEW-REST: one review per streak, routed to the vet
# ---------------------------------------------------------------------------
async def test_the_vet_is_asked_once_per_streak_and_only_the_vet_sees_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Young-stock rounds on (calendar and PPR off). Kid K is marked FAMACHA
    4-5 on the 1 Jul 2027 kids' round and again on the 15 Jul owed PPR round
    (one vet review), and on 1 Aug with a task-less mark (no second review).
    His PPR and Goat Pox are given; FEVER marks on two FMD lists (10 and 20
    Aug) start a new streak whose second day adds a second review, with a
    treatment record link (type=TREATMENT, animal_id). A goat with the
    longest tag gets a review whose title fits MAX_TASK_TITLE_LENGTH
    with its tag cut to 50 (tags are at most 50 characters, so a 50-character
    tag is the longest case). A VET-preset user sees the reviews in /api/tasks;
    a FEEDER sees neither the reviews nor any VACCINE duty (R9, F8 server
    side).

    matrix: HRDS-S-VET-REVIEW-REST, HRDS-S-VET-REVIEW
    """
    from app.models import MAX_TASK_TITLE_LENGTH
    from app.services.health import VACCINE_FITNESS_VET_REVIEW_KEY

    from .test_feeding_extended import worker_headers

    no_other_herd_rounds(monkeypatch, keep=("_ensure_young_stock_rounds",))
    pin_routes(monkeypatch, d(2027, 7, 1))
    headers, farm_id = await farm(client)
    vet = await worker_headers(client, headers, "VET", "vet.review@example.com")
    feeder = await worker_headers(client, headers, "FEEDER", "feeder.review@example.com")
    kid = await animal(client, headers, "K-REVIEW", sex="M", born=d(2027, 3, 1))
    # Tags are at most 50 characters (the schema): the longest tag's title
    # still fits, with the whole tag (the 60-character case cannot arise).
    long_tag = "L" * 50
    long_goat = await animal(client, headers, long_tag)
    await sweep(monkeypatch, farm_id, d(2027, 7, 1))
    kids_round = await latest_round(farm_id, "young_stock_first_dose_round")
    pin_day(monkeypatch, d(2027, 7, 1))
    first = await client.post(
        MARKS,
        json={"task_id": kids_round.id, "animal_ids": [kid], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert first.status_code == 200 and first.json()["vet_review_task_ids"] == []
    await sweep(monkeypatch, farm_id, d(2027, 7, 15))
    owed_ppr = next(
        task
        for task in await session_rounds(farm_id, d(2027, 7, 15))
        if (task.title_args or {}).get("components") == [PPR]
    )
    pin_day(monkeypatch, d(2027, 7, 15))
    second = await client.post(
        MARKS,
        json={"task_id": owed_ppr.id, "animal_ids": [kid], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert len(second.json()["vet_review_task_ids"]) == 1
    pin_day(monkeypatch, d(2027, 8, 1))
    third = await client.post(
        MARKS, json={"animal_ids": [kid], "signs": ["FAMACHA_4_5"]}, headers=headers
    )
    assert third.json()["vet_review_task_ids"] == []
    await seed_dose(farm_id, kid, PPR, d(2027, 8, 5))
    await seed_dose(farm_id, kid, GOAT_POX, d(2027, 8, 5))
    reviews: list[int] = []
    for day in (d(2027, 8, 10), d(2027, 8, 20)):
        fmd_list = await declared_round(farm_id, [FMD], day, [kid, long_goat])
        pin_day(monkeypatch, day)
        fever = await client.post(
            MARKS,
            json={
                "task_id": fmd_list,
                "animal_ids": [kid, long_goat],
                "signs": ["FEVER"],
                "temperature_c": 40.4,
            },
            headers=headers,
        )
        assert fever.status_code == 200, fever.text
        reviews += fever.json()["vet_review_task_ids"]
    assert len(reviews) == 2
    async with get_sessionmaker()() as db:
        found = list(
            (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id, Task.title_key == VACCINE_FITNESS_VET_REVIEW_KEY
                    )
                )
            ).scalars()
        )
    assert len(found) == 3
    long_review = next(task for task in found if task.animal_id == long_goat)
    assert len(long_review.title) <= MAX_TASK_TITLE_LENGTH
    assert (long_review.title_args or {})["tag"] == long_tag[:50]
    board = await client.get("/api/tasks", headers=vet)
    assert board.status_code == 200, board.text
    rows = [
        row
        for tab in ("today", "overdue", "upcoming", "awaiting", "completed")
        for row in board.json()[tab]
    ]
    fever_review = next(
        row
        for row in rows
        if row["title_key"] == VACCINE_FITNESS_VET_REVIEW_KEY
        and row["animal_id"] == kid
        and "FEVER" in (row.get("title_args") or {}).get("signs", [])
    )
    link = fever_review["treatment_record_url"]
    assert "type=TREATMENT" in link and f"animal_id={kid}" in link
    feeder_board = await client.get("/api/tasks", headers=feeder)
    assert feeder_board.status_code == 200, feeder_board.text
    feeder_rows = [
        row
        for tab in ("today", "overdue", "upcoming", "awaiting", "completed")
        for row in feeder_board.json()[tab]
    ]
    assert not [
        row
        for row in feeder_rows
        if row["category"] == "VACCINE" or row["title_key"] == VACCINE_FITNESS_VET_REVIEW_KEY
    ]


# ---------------------------------------------------------------------------
# S-HOLD-QUARANTINE-RELEASE, B-ET-DUTY-HFU17, O-RELEASED-PPR (a)
# ---------------------------------------------------------------------------
def next_session(after: date, *, live_vaccine: bool = False) -> date:
    """The first 1st or 15th on or after ``after`` (for PPR, goat pox, FMD,
    HS or CCPP, never a worm-check month's 1st: those wait for the 15th)."""
    from app.services.cadence import WORM_CHECK_MONTHS

    day = after
    while day.day not in (1, 15) or (
        live_vaccine and day.day == 1 and day.month in WORM_CHECK_MONTHS
    ):
        day += timedelta(days=1)
    return day


async def batch_task_list(batch_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(Task.purchase_batch_id == batch_id)
                    .order_by(Task.due_date, Task.id)
                )
            ).scalars()
        )


async def test_a_held_arrival_is_left_out_of_every_batch_vaccine_and_owed_after_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. A one-goat batch: adult
    male Q bought on 1 Jul 2027 at 14 months, 20 kg (no pen-mates, so no
    in-contact is vaccinated; the in-contact gate is pa-06's and
    quarantine-v2's). A suspected-PPR hold is placed on day 3. Each protocol
    vaccine step's review leaves Q out (DISEASE_HOLD, owed when cleared), but
    a booster step, which does not list him (BOOSTER_NOT_DUE: he never had
    dose 1), and the step closes DONE with no event; the deworming duty lists
    him. quarantine-v2 round A, repair 1 re-baseline (S1): v2's ET + TT dose 1
    falls on day 4, so the hold comes on day 3 (v1: day 8), and its booster
    steps list only goats due a booster. The
    release before clearance is refused; once cleared (20 Aug) it places him
    in MALE_KIDS. 1 Sep lists his [ET, TT], PPR and Goat Pox on owed rounds
    while his FMD waits for that same-day ET ask; his ET + TT is recorded,
    and 15 Sep lists his FMD (R25, R14, R27, R7).

    matrix: HRDS-S-HOLD-QUARANTINE-RELEASE, HRDS-S-HOLD-QUARANTINE
    """
    from sqlalchemy import update

    from app.models import Animal

    from .herd_round_deferrals_helpers import (
        clear_hold_route,
        linked_review,
        record_duty,
        suspicion_record,
    )
    from .test_animals_01_release_by_sex import finish_prerequisites, new_batch

    no_other_herd_rounds(monkeypatch)
    pin_routes(monkeypatch, d(2027, 7, 1))
    headers, farm_id = await farm(client)
    batch_id = await new_batch(client, headers, sex="M", count=1, batch_date=d(2027, 7, 1))
    tasks = await batch_task_list(batch_id)
    async with get_sessionmaker()() as db:
        (male,) = list(
            (
                await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        )
        await db.execute(
            update(Animal)
            .where(Animal.id == male)
            .values(date_of_birth=d(2026, 5, 1), estimated_dob=None)
        )
        await db.commit()
    await weigh(farm_id, male, d(2027, 7, 1), 20.0)
    deworm = next(task for task in tasks if task.category == "DEWORMING")
    pin_routes(monkeypatch, max(deworm.due_date, d(2027, 7, 1)))
    drench_review = await linked_review(client, headers, batch_id, deworm)
    assert drench_review["target_animal_ids"] == [male]
    pin_routes(monkeypatch, d(2027, 7, 3))
    await suspicion_record(client, headers, male, d(2027, 7, 3), "PPR")
    for duty in [task for task in tasks if task.category == "VACCINE"]:
        pin_routes(monkeypatch, duty.due_date)
        review = await linked_review(client, headers, batch_id, duty)
        assert review["target_animal_ids"] == [], duty.title
        assert duty.title_key is not None
        if QUARANTINE_STEP_BY_KEY[duty.title_key].booster_of is not None:
            assert review["deferred"] == [], duty.title
            assert {(item["animal_id"], item["reason"]) for item in review["not_listed"]} == {
                (male, "BOOSTER_NOT_DUE")
            }, duty.title
        else:
            assert {(item["reason"], item["give_from"]) for item in review["deferred"]} == {
                ("DISEASE_HOLD", None)
            }, duty.title
        saved = await record_duty(
            client, headers, batch_id, duty, [], date=duty.due_date.isoformat()
        )
        assert saved.status_code == 201, (duty.title, saved.text)
        assert saved.json() == []
        async with get_sessionmaker()() as db:
            closed = await db.get(Task, duty.id)
            assert closed is not None and closed.status == "DONE", duty.title
    release_id = await finish_prerequisites(batch_id)
    pin_routes(monkeypatch, d(2027, 8, 15))
    early = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert early.status_code == 409, early.text
    assert early.json()["detail"] == (
        "Quarantine release is blocked by a recorded movement restriction or disease hold"
    )
    pin_routes(monkeypatch, d(2027, 8, 20))
    await clear_hold_route(client, headers, male)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text
    async with get_sessionmaker()() as db:
        placed = await db.get(Animal, male)
        assert placed is not None and placed.current_bucket == "MALE_KIDS"
    await sweep(monkeypatch, farm_id, d(2027, 9, 1))
    listed = await owed_on(farm_id, d(2027, 9, 1))
    assert {key for key, ids in listed.items() if male in ids} >= {(ET, TT), (PPR,), (GOAT_POX,)}
    assert male not in await listed_for(farm_id, d(2027, 9, 1), FMD)
    combined = next(
        task
        for task in await session_rounds(farm_id, d(2027, 9, 1))
        if (task.title_args or {}).get("components") == [ET, TT]
    )
    pin_routes(monkeypatch, d(2027, 9, 1))
    vial = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "type": "VACCINE",
            "schedule_template_name": ET,
            "disease_target": "Enterotoxaemia (ET) + Tetanus (TT)",
            "task_id": combined.id,
            "expected_animal_ids": [male],
            "date": "2027-09-01",
        },
        headers=headers,
    )
    assert vial.status_code == 201, vial.text
    await sweep(monkeypatch, farm_id, d(2027, 9, 15))
    assert male in await listed_for(farm_id, d(2027, 9, 15), FMD)


async def test_the_day_20_vial_leaves_a_near_term_doe_out_and_her_own_duty_answers_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the farm's real dates. The day-20 ET + Tetanus duty with doe A
    (her ET recorded after arrival by the vet's one-goat record) and doe Q
    at EKD - 9: the review lists A (already dosed, not left out) and leaves
    Q out for ET and Tetanus; the record with A closes DONE and writes Q's
    QUIET rows. Q kids in quarantine; the batch is released; while her
    post-kidding ET + TT duty is pending and due before the next session no
    owed round lists her ET or TT; once it is recorded both are settled and
    never listed (R14, R6, R12, hfu-17). Calendar, PPR and young-stock
    rounds off.

    matrix: HRDS-B-ET-DUTY-HFU17, HRDS-B-ET-DUTY
    """
    from app.services.health import POST_KIDDING_ET_TT_KEY, POST_KIDDING_ET_TT_TITLE

    from .herd_round_deferrals_helpers import (
        ARRIVED_DAYS_AGO,
        batch_with_duties,
        deferral_rows,
        kidded,
        linked_review,
        record_duty,
    )
    from .test_animals_01_release_by_sex import finish_prerequisites

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    today = farm_today()
    arrived = today - timedelta(days=ARRIVED_DAYS_AGO)
    batch_id, (dosed, near), duties = await batch_with_duties(client, headers, farm_id, count=2)
    vet_dose = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": dosed,
            "type": "VACCINE",
            "schedule_template_name": ET,
            "disease_target": ET,
            "date": (arrived + timedelta(days=5)).isoformat(),
            "vet_name": "Dr. Rao",
        },
        headers=headers,
    )
    assert vet_dose.status_code == 201, vet_dose.text
    ekd = today + timedelta(days=9)
    record = await service(farm_id, near, ekd - timedelta(days=150), expected=ekd)
    # quarantine-v2 round A, repair 1 re-baseline (S1): the day-4 ET + TT
    # dose 1 step took the day-20 duty's place.
    duty = duties["quarantine_et_dose1"]
    review = await linked_review(client, headers, batch_id, duty)
    assert review["target_animal_ids"] == [dosed]
    assert {(item["animal_id"], item["programme"]) for item in review["deferred"]} == {
        (near, ET),
        (near, TT),
    }
    saved = await record_duty(client, headers, batch_id, duty, [dosed])
    assert saved.status_code == 201, saved.text
    rows = await deferral_rows(duty.id)
    assert {key: row.reason for key, row in rows.items()} == {
        (near, ET): "QUIET_PERIOD",
        (near, TT): "QUIET_PERIOD",
    }
    await kidded(farm_id, near, ekd, record)
    after = ekd + timedelta(days=14)
    own = await own_duty(
        farm_id, near, f"{POST_KIDDING_ET_TT_TITLE}: NEAR", POST_KIDDING_ET_TT_KEY, after
    )
    release_id = await finish_prerequisites(batch_id)
    pin_routes(monkeypatch, max(today, arrived + timedelta(days=45)))
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text
    first = next_session(after)
    await sweep(monkeypatch, farm_id, first)
    for programme in (ET, TT):
        assert near not in await listed_for(farm_id, first, programme), programme
    pin_routes(monkeypatch, first)
    answered = await client.post(
        EVENTS,
        json={
            "scope": "animal",
            "animal_id": near,
            "type": "VACCINE",
            "task_id": own,
            "schedule_template_name": ET,
            "disease_target": "ET + TT",
            "date": first.isoformat(),
        },
        headers=headers,
    )
    assert answered.status_code == 201, answered.text
    second = next_session(first + timedelta(days=1))
    await sweep(monkeypatch, farm_id, second)
    for programme in (ET, TT):
        assert near not in await listed_for(farm_id, second, programme), programme


async def test_a_bought_doe_with_no_adult_ppr_is_owed_once_an_open_scan_ends_her_purchase_clause(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) On the farm's real dates. A bought, never PPR-vaccinated
    24-month doe with no service is marked FEVER on her day-10 PPR duty and
    released on day 45. Sessions after the release do not list her for PPR
    while the purchase clause holds (PPR_PREGNANCY_DAY_UNKNOWN on an owed
    list); an open scan (a FAILED record after purchase + 29) ends it, and
    the next session lists her (R3, R4, R12, R27). Calendar, PPR and
    young-stock rounds off (a PPR round asking her would take her ask).

    matrix: HRDS-O-RELEASED-PPR
    """
    from .herd_round_deferrals_helpers import linked_review, record_duty
    from .test_animals_01_release_by_sex import finish_prerequisites, new_batch

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    today = farm_today()
    bought = today - timedelta(days=46)
    buck = await animal(client, headers, "BUCK-OS", sex="M", born=d(2023, 1, 1))
    batch_id = await new_batch(client, headers, sex="F", count=1, batch_date=bought)
    tasks = await batch_task_list(batch_id)
    ppr_duty = next(task for task in tasks if task.title_key == "quarantine_ppr_vaccine")
    from app.models import Animal

    async with get_sessionmaker()() as db:
        (doe,) = list(
            (
                await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        )
    marked = await client.post(
        MARKS,
        json={
            "task_id": ppr_duty.id,
            "animal_ids": [doe],
            "signs": ["FEVER"],
            "temperature_c": 40.6,
        },
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    review = await linked_review(client, headers, batch_id, ppr_duty)
    assert review["target_animal_ids"] == []
    closed = await record_duty(client, headers, batch_id, ppr_duty, [])
    assert closed.status_code == 201, closed.text
    release_id = await finish_prerequisites(batch_id)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text
    first = next_session(today + timedelta(days=8), live_vaccine=True)
    await sweep(monkeypatch, farm_id, first)
    assert doe not in await listed_for(farm_id, first, PPR)
    await service(
        farm_id,
        doe,
        bought + timedelta(days=1),
        outcome="FAILED",
        buck_id=buck,
        result_date=bought + timedelta(days=35),
    )
    second = next_session(first + timedelta(days=1), live_vaccine=True)
    await sweep(monkeypatch, farm_id, second)
    assert doe in await listed_for(farm_id, second, PPR)
