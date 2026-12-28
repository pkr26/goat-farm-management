"""herd-round-deferrals-and-spacing repair 1: the market-ready FMD hold.

R10 as revised (register CAL-FMD (5), CAL-BAKRID E; RI1-RI3): one hold per
FMD chain, the earliest give_from among the chain's MARKET_READY_FMD rows on
live source lists dated on or before the day judged, binding every herd,
kids', booster and owed list; the register's four conditions
(dashboard.fmd_sale_stock_clause); a weigh-in dip or a short withdrawal never
lifts a hold, a withdrawal that rules out any sale within it does. The
loader builds every market input itself (RI2).

Setup rules (repair plan step 3): real snapshots write the chain rows (only
the owed_doses reading test inserts rows directly); every male a herd round
must list has complete kid FMD and ET courses; March-May 2027 males are born
after 17 May 2026 (outside the 2027 Qurbani lot); no owed PPR, goat pox, FMD,
HS or CCPP round is expected on a worm-check 1st (1 Feb, 1 Jun, 1 Aug,
1 Oct); with the calendar on, an owed FMD expectation on or after 1 May
seeds a May ET dose. Each docstring says which cadence pieces run.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    Farm,
    HealthRoundCoverage,
    HealthRoundExclusion,
    Task,
    VaccineDeferral,
)
from app.services.health import OWED_DOSE_SESSION_ROUND_KEY
from app.services.health_rounds import load_deferral_facts, owed_doses
from app.services.vaccine_deferrals import ListKind

from .herd_round_deferrals_helpers import (
    ET,
    animal,
    declared_round,
    defer,
    farm,
    fmd_round,
    kid_courses,
    listed_for,
    no_other_herd_rounds,
    owed_rounds,
    pin_day,
    rows_of,
    set_animal,
    set_bucket,
    set_status,
    sweep,
    weigh,
    withdrawal_record,
)
from .test_young_stock_course import seed_dose

FMD = "FMD"
MARKET = "MARKET_READY_FMD"


def d(year: int, month: int, day: int) -> date:
    return date(year, month, day)


async def sale_male(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    farm_id: int,
    tag: str,
    *,
    born: date = date(2026, 7, 1),
    kilograms: float | None = 24.0,
    weighed: date = date(2027, 2, 20),
) -> int:
    """A male in MALE_KIDS from 1 Oct 2026 with complete kid FMD and ET
    courses, weighed ``kilograms`` on ``weighed``."""
    male = await animal(client, headers, tag, sex="M", born=born)
    await set_bucket(male, "MALE_KIDS", moved_on=d(2026, 10, 1))
    await kid_courses(farm_id, male, born)
    if kilograms is not None:
        await weigh(farm_id, male, weighed, kilograms)
    return male


async def owed_market_holds(farm_id: int, animal_id: int) -> tuple[tuple[date, date], ...] | None:
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[animal_id], programmes=[FMD])
    dose = owed.get((animal_id, FMD))
    return dose.market_holds if dose is not None else None


async def sessions_on(farm_id: int) -> set[str]:
    return {str((task.title_args or {}).get("session")) for task in await owed_rounds(farm_id)}


# ---------------------------------------------------------------------------
# OWED-DOSES-MARKET-HOLDS: how owed_doses reads the chain's dated holds
# ---------------------------------------------------------------------------
async def test_owed_doses_reads_the_chains_dated_holds_from_live_source_lists_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off; rows inserted directly on
    declared rounds (the one test that does). M owes FMD with MARKET rows on
    three non-owed FMD rounds (1 Mar, 1 Apr, 1 May 2027; give_from 30 Apr,
    31 May, 30 Jun), a re-deferral on an open owed round and an older
    FITNESS source. The owed round's row never counts; a person's skip of
    the 1 Mar round, then a NOT_ELIGIBLE exclusion of M on the 1 Apr round,
    take their rows out; a live FMD dose on 2 May settles the chain.

    matrix: HRDS-OWED-DOSES-MARKET-HOLDS
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    male = await sale_male(client, headers, farm_id, "HOLDS")
    older = await declared_round(farm_id, [FMD], d(2027, 2, 1), [male])
    await defer(farm_id, older, male, FMD, d(2027, 2, 1), d(2027, 2, 15))
    rounds = {}
    for due, give_from in (
        (d(2027, 3, 1), d(2027, 4, 30)),
        (d(2027, 4, 1), d(2027, 5, 31)),
        (d(2027, 5, 1), d(2027, 6, 30)),
    ):
        rounds[due] = await declared_round(farm_id, [FMD], due, [male])
        await defer(farm_id, rounds[due], male, FMD, due, give_from, reason=MARKET)
    owed_round = await declared_round(farm_id, [FMD], d(2027, 3, 15), [male])
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == owed_round)
            .values(
                title_key=OWED_DOSE_SESSION_ROUND_KEY,
                title_args={
                    "session": "2027-03-15",
                    "components": [FMD],
                    "animal_ids": [male],
                    "part": 1,
                    "due_date": "2027-03-15",
                },
            )
        )
        await db.commit()
    await defer(farm_id, owed_round, male, FMD, d(2027, 3, 1), d(2027, 4, 30), reason=MARKET)
    assert await owed_market_holds(farm_id, male) == (
        (d(2027, 3, 1), d(2027, 4, 30)),
        (d(2027, 4, 1), d(2027, 5, 31)),
        (d(2027, 5, 1), d(2027, 6, 30)),
    )
    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        owner = farm_row.owner_id
        await db.execute(
            update(Task)
            .where(Task.id == rounds[d(2027, 3, 1)])
            .values(
                status="SKIPPED",
                skipped_by_id=owner,
                skipped_at=datetime(2027, 3, 2, 6, 30),
                skip_reason="Owner skipped the round",
            )
        )
        await db.commit()
    assert await owed_market_holds(farm_id, male) == (
        (d(2027, 4, 1), d(2027, 5, 31)),
        (d(2027, 5, 1), d(2027, 6, 30)),
    )
    async with get_sessionmaker()() as db:
        db.add(
            HealthRoundExclusion(
                farm_id=farm_id,
                task_id=rounds[d(2027, 4, 1)],
                animal_id=male,
                reason="Vet: not eligible",
                recorded_by_id=owner,
                exclusion_kind="NOT_ELIGIBLE",
            )
        )
        await db.commit()
    assert await owed_market_holds(farm_id, male) == ((d(2027, 5, 1), d(2027, 6, 30)),)
    await seed_dose(farm_id, male, FMD, d(2027, 5, 2))
    assert await owed_market_holds(farm_id, male) is None


# ---------------------------------------------------------------------------
# O-MARKET-OWED-CHAIN: the first hold binds the owed list to its give_from
# ---------------------------------------------------------------------------
async def test_a_held_male_is_owed_at_the_first_session_on_or_after_his_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. Males M and twin T (born 1
    Jul 2026, MALE_KIDS from 1 Oct, 24.0 kg on 20 Feb, complete kid courses)
    are left out of the real 1 Mar 2027 FMD round as market-ready (give_from
    30 Apr). No owed round lists them before 1 May; none is created mid-half-
    month; the 1 May owed FMD round lists M only (T was sold on 20 Apr); M's
    dose on it needs no 'Vaccinated anyway' and the 2 May refresh writes no
    MARKET row for him.

    matrix: HRDS-O-MARKET-OWED-CHAIN, HRDS-O-MARKET-OWED
    """
    from .herd_round_deferrals_helpers import pin_routes

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    male = await sale_male(client, headers, farm_id, "M-CHAIN")
    twin = await sale_male(client, headers, farm_id, "T-CHAIN")
    source = await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    rows = await rows_of(source)
    for goat in (male, twin):
        assert rows[(goat, FMD)].reason == MARKET
        assert rows[(goat, FMD)].give_from == d(2027, 4, 30)
    assert await owed_market_holds(farm_id, male) == ((d(2027, 3, 1), d(2027, 4, 30)),)
    days = [d(2027, 3, day) for day in (13, 14, 15, 16)]
    days += [d(2027, 4, 1), d(2027, 4, 15)]
    days += [d(2027, 4, 28), d(2027, 4, 29), d(2027, 4, 30)]
    for day in days:
        if day == d(2027, 4, 28):
            await set_status(twin, "SOLD", d(2027, 4, 20))
        await sweep(monkeypatch, farm_id, day)
    for session in (d(2027, 3, 15), d(2027, 4, 1), d(2027, 4, 15)):
        assert not (await listed_for(farm_id, session, FMD)) & {male, twin}, session
    await sweep(monkeypatch, farm_id, d(2027, 5, 1))
    assert await listed_for(farm_id, d(2027, 5, 1), FMD) == {male}
    owed = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2027-05-01"
    ]
    assert len(owed) == 1
    pin_routes(monkeypatch, d(2027, 5, 1))
    saved = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "type": "VACCINE",
            "disease_target": FMD,
            "schedule_template_name": FMD,
            "task_id": owed[0].id,
            "expected_animal_ids": [male],
            "date": "2027-05-01",
        },
        headers=headers,
    )
    assert saved.status_code == 201, saved.text
    assert [row["deferral_reasons"] for row in saved.json()] == [[]]
    await sweep(monkeypatch, farm_id, d(2027, 5, 2))
    assert (male, FMD) not in await rows_of(owed[0].id)
    assert await sessions_on(farm_id) <= {"2027-05-01"}


# ---------------------------------------------------------------------------
# O-MARKET-OWED-BOOSTER and O-MARKET-OWED-KIDS: monthly re-listing never
# extends the hold (production sweep)
# ---------------------------------------------------------------------------
async def market_kid(
    client: httpx.AsyncClient, *, fmd_doses: int
) -> tuple[int, int, dict[str, str]]:
    headers, farm_id = await farm(client)
    male = await animal(client, headers, "RELIST", sex="M", born=d(2026, 7, 1))
    await set_bucket(male, "MALE_KIDS", moved_on=d(2026, 10, 1))
    await seed_dose(farm_id, male, ET, d(2026, 9, 1))
    await seed_dose(farm_id, male, ET, d(2026, 9, 29))
    # His yearly ET before the 1 May ET + HS round (which credits it), so no
    # open ET ask holds his FMD on 1 May (R7) and no ET falls within 7 days.
    await seed_dose(farm_id, male, ET, d(2027, 4, 20))
    await seed_dose(farm_id, male, "PPR", d(2026, 11, 1))
    await seed_dose(farm_id, male, "Goat Pox", d(2026, 11, 1))
    if fmd_doses:
        await seed_dose(farm_id, male, FMD, d(2026, 11, 1))
    await weigh(farm_id, male, d(2027, 2, 20), 24.0)
    return farm_id, male, headers


async def market_rows(farm_id: int, male: int) -> list[tuple[str | None, date, date | None]]:
    async with get_sessionmaker()() as db:
        return [
            (task.title_key, row.deferred_on, row.give_from)
            for row, task in (
                await db.execute(
                    select(VaccineDeferral, Task)
                    .join(Task, Task.id == VaccineDeferral.task_id)
                    .where(
                        VaccineDeferral.farm_id == farm_id,
                        VaccineDeferral.animal_id == male,
                        VaccineDeferral.programme == FMD,
                        VaccineDeferral.reason == MARKET,
                    )
                    .order_by(VaccineDeferral.deferred_on, VaccineDeferral.id)
                )
            ).all()
        ]


async def asks_fmd(farm_id: int, key: str, due: date, male: int) -> bool:
    """Whether the ``key`` round due ``due`` asks his FMD (a target, no row,
    no coverage)."""
    from app.models import HealthRoundTarget

    async with get_sessionmaker()() as db:
        task = (
            (
                await db.execute(
                    select(Task)
                    .where(Task.farm_id == farm_id, Task.title_key == key, Task.due_date == due)
                    .order_by(Task.id)
                )
            )
            .scalars()
            .first()
        )
        assert task is not None, (key, due)
        target = await db.get(HealthRoundTarget, (task.id, male))
        row = (
            await db.execute(
                select(VaccineDeferral.id).where(
                    VaccineDeferral.task_id == task.id,
                    VaccineDeferral.animal_id == male,
                    VaccineDeferral.programme == FMD,
                )
            )
        ).scalar_one_or_none()
        covered = (
            await db.execute(
                select(HealthRoundCoverage.animal_id).where(
                    HealthRoundCoverage.task_id == task.id,
                    HealthRoundCoverage.animal_id == male,
                    HealthRoundCoverage.component == FMD,
                )
            )
        ).scalar_one_or_none()
        return target is not None and row is None and covered is None


SESSIONS = [d(2027, month, day) for month in range(3, 8) for day in (1, 15)][:-1]


@pytest.mark.parametrize(
    ("fmd_doses", "key"),
    [(1, "young_stock_booster_round"), (0, "young_stock_first_dose_round")],
    ids=["booster", "kids"],
)
async def test_monthly_young_stock_relisting_never_extends_the_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, fmd_doses: int, key: str
) -> None:
    """The production sweep (calendar, PPR and young-stock rounds on), every
    1st and 15th from 1 Mar to 1 Jul 2027. A market-ready male (born 1 Jul
    2026, MALE_KIDS, 24.0 kg on 20 Feb) whose FMD course lacks its booster
    (booster) or its first dose (kids): the 1 Mar FMD herd round leaves him
    to the course (no row); the 1 Mar and 1 Apr young-stock rounds write
    MARKET rows both owed from 30 Apr (the first hold, not each round + 60);
    no owed FMD round lists him on or before 1 May; the 1 May young-stock
    round asks his FMD with no row, and the 1 May owed listing leaves him to
    it (asked elsewhere).

    matrix: HRDS-O-MARKET-OWED-BOOSTER, HRDS-O-MARKET-OWED-KIDS
    """
    farm_id, male, _headers = await market_kid(client, fmd_doses=fmd_doses)
    for session in SESSIONS:
        await sweep(monkeypatch, farm_id, session)
    rows = await market_rows(farm_id, male)
    assert (key, d(2027, 3, 1), d(2027, 4, 30)) in rows, rows
    assert (key, d(2027, 4, 1), d(2027, 4, 30)) in rows, rows
    # Every list that left him out owes his FMD from the first hold's day.
    # (Deviation from the matrix text: a male with a lone FMD dose is a
    # target of the 1 Mar whole-herd round too, which writes the same
    # 30 Apr row; only a male with no FMD dose is left to the kids' course.)
    assert {give_from for _key, _on, give_from in rows} == {d(2027, 4, 30)}, rows
    herd = [row for row in rows if row[0] == "fmd_vaccination_round"]
    assert herd == (
        [] if fmd_doses == 0 else [("fmd_vaccination_round", d(2027, 3, 1), d(2027, 4, 30))]
    )
    assert not [row for row in rows if row[1] >= d(2027, 5, 1)], rows
    for session in SESSIONS:
        if session <= d(2027, 5, 1):
            assert male not in await listed_for(farm_id, session, FMD), session
    assert await asks_fmd(farm_id, key, d(2027, 5, 1), male)


# ---------------------------------------------------------------------------
# O-MARKET-DIP: a weigh-in dip never lifts the hold; a sire or a pen move does
# ---------------------------------------------------------------------------
async def test_a_dip_never_lifts_the_hold_but_a_sire_or_a_move_out_of_male_kids_does(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. Four males held by the real
    1 Mar FMD round (give_from 30 Apr): DIP weighs 23.8 kg on 10 Mar (24.4 on
    20 Mar), SIRE is kept as a sire and PEN moves to BREEDING on 10 Mar, CTRL
    has nothing else. 15 Mar lists SIRE and PEN only; DIP and CTRL wait
    through 15 Apr and are listed on 1 May.

    matrix: HRDS-O-MARKET-DIP
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    goats = {
        tag: await sale_male(client, headers, farm_id, tag)
        for tag in ("DIP", "SIRE", "PEN", "CTRL")
    }
    await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    await weigh(farm_id, goats["DIP"], d(2027, 3, 10), 23.8)
    await weigh(farm_id, goats["DIP"], d(2027, 3, 20), 24.4)
    await set_animal(goats["SIRE"], retain_as_sire=True)
    await set_bucket(goats["PEN"], "BREEDING", moved_on=d(2027, 3, 10))
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    assert await listed_for(farm_id, d(2027, 3, 15), FMD) == {goats["SIRE"], goats["PEN"]}
    for session in (d(2027, 4, 1), d(2027, 4, 15)):
        await sweep(monkeypatch, farm_id, session)
        assert not (await listed_for(farm_id, session, FMD)) & {goats["DIP"], goats["CTRL"]}
    await sweep(monkeypatch, farm_id, d(2027, 5, 1))
    assert {goats["DIP"], goats["CTRL"]} <= await listed_for(farm_id, d(2027, 5, 1), FMD)


# ---------------------------------------------------------------------------
# O-MARKET-WITHDRAWAL: only a withdrawal ruling out a sale within the hold
# ---------------------------------------------------------------------------
async def test_a_short_withdrawal_keeps_the_hold_and_a_long_one_doses_him_now(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. HELD (held to 30 Apr; a
    closantel record dosed 10 Mar, withdrawal to 5 May) waits to 1 May.
    SINCE (23.0 kg on 20 Feb, marked FEVER on the 1 Mar round, 24.3 kg on 10
    Mar, an ivermectin withdrawal 20 Mar to 17 Apr) is owed from 9 May (his
    first market-ready day + 60) and listed on 15 May. LONG (held to 30 Apr;
    withdrawal to 30 Jun, no sale possible within 60 days) is listed on 15
    Mar.

    matrix: HRDS-O-MARKET-WITHDRAWAL
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    held = await sale_male(client, headers, farm_id, "HELD")
    since = await sale_male(client, headers, farm_id, "SINCE", kilograms=23.0)
    long = await sale_male(client, headers, farm_id, "LONG")
    source = await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    marked = await client.post(
        "/api/health/fitness-marks",
        json={"task_id": source, "animal_ids": [since], "signs": ["FEVER"], "temperature_c": 40.5},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    rows = await rows_of(source)
    assert rows[(since, FMD)].reason == "FITNESS"
    assert rows[(since, FMD)].give_from == d(2027, 3, 15)
    assert rows[(held, FMD)].reason == rows[(long, FMD)].reason == MARKET
    await withdrawal_record(farm_id, held, d(2027, 3, 10), d(2027, 5, 5))
    await withdrawal_record(farm_id, long, d(2027, 3, 10), d(2027, 6, 30))
    await weigh(farm_id, since, d(2027, 3, 10), 24.3)
    await withdrawal_record(farm_id, since, d(2027, 3, 20), d(2027, 4, 17))
    listed: dict[date, set[int]] = {}
    for session in (
        d(2027, 3, 15),
        d(2027, 4, 1),
        d(2027, 4, 15),
        d(2027, 5, 1),
        d(2027, 5, 15),
    ):
        await sweep(monkeypatch, farm_id, session)
        listed[session] = await listed_for(farm_id, session, FMD)
    assert long in listed[d(2027, 3, 15)]
    for session in (d(2027, 3, 15), d(2027, 4, 1), d(2027, 4, 15)):
        assert held not in listed[session], session
    assert held in listed[d(2027, 5, 1)]
    for session in (d(2027, 3, 15), d(2027, 4, 1), d(2027, 4, 15), d(2027, 5, 1)):
        assert since not in listed[session], session
    assert since in listed[d(2027, 5, 15)]


# ---------------------------------------------------------------------------
# O-MARKET-SKIPPED-SOURCE: a list a person skipped holds nothing
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("skipped", [True, False], ids=["S", "K"])
async def test_a_skipped_list_holds_nothing_and_an_open_one_holds_him(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, skipped: bool
) -> None:
    """Calendar, PPR and young-stock rounds off; the September 2027 cycle,
    clear of any Bakrid hold. Male B (born 1 Nov 2026, MALE_KIDS from 1 Mar
    2027, complete kid courses) is marked FEVER on a declared 3 Jun FMD round
    at 7 months (a FITNESS source); he is 8 months on 1 Jul at 24.5 kg, so an
    owed list holds him to 30 Aug. The real 1 Sep FMD round writes his
    MARKET row (give_from 31 Oct). S: the owner skips that round on 2 Sep;
    the 15 Sep owed FMD round lists him (a skipped list holds nothing, R12).
    K: the round stays open and holds him to 31 Oct. (Deviation: the
    matrix's FITNESS source is a purchase batch's day-40 duty; a real round's
    FEVER mark gives the same kind of source with a shorter setup.)

    matrix: HRDS-O-MARKET-SKIPPED-SOURCE
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    born = d(2026, 11, 1)
    male = await animal(client, headers, "B-SKIP", sex="M", born=born)
    await set_bucket(male, "MALE_KIDS", moved_on=d(2027, 3, 1))
    await kid_courses(farm_id, male, born)
    # The FITNESS source: an owner's declared FMD round (his kid course
    # would pre-credit a whole-herd series round on 3 Jun); the mark route's
    # rule writes the row.
    june = await declared_round(farm_id, [FMD], d(2027, 6, 3), [male])
    pin_day(monkeypatch, d(2027, 6, 3))
    marked = await client.post(
        "/api/health/fitness-marks",
        json={"task_id": june, "animal_ids": [male], "signs": ["FEVER"], "temperature_c": 40.4},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    assert (await rows_of(june))[(male, FMD)].reason == "FITNESS"
    await weigh(farm_id, male, d(2027, 7, 1), 24.5)
    september = await fmd_round(monkeypatch, farm_id, d(2027, 9, 1))
    row = (await rows_of(september))[(male, FMD)]
    assert (row.reason, row.give_from) == (MARKET, d(2027, 10, 31))
    if skipped:
        async with get_sessionmaker()() as db:
            farm_row = await db.get(Farm, farm_id)
            assert farm_row is not None
            await db.execute(
                update(Task)
                .where(Task.id == september)
                .values(
                    status="SKIPPED",
                    skipped_by_id=farm_row.owner_id,
                    skipped_at=datetime(2027, 9, 2, 6, 30),
                    skip_reason="Owner skipped the September round",
                )
            )
            await db.commit()
    await sweep(monkeypatch, farm_id, d(2027, 9, 15))
    listed = male in await listed_for(farm_id, d(2027, 9, 15), FMD)
    assert listed is skipped


# ---------------------------------------------------------------------------
# O-CORRECTIONS-SIRE: kept as a sire mid-hold, and released again
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("released", [False, True], ids=["kept", "released"])
async def test_a_male_kept_as_a_sire_is_owed_now_and_rejoins_his_hold_if_released(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, released: bool
) -> None:
    """Calendar, PPR and young-stock rounds off. SALE-A and SIRE-B are held
    by the real 1 Mar FMD round (give_from 30 Apr). On 10 Mar SIRE-B is kept
    as a sire: the 15 Mar owed FMD round lists him only; on 1 May SALE-A is
    listed and SIRE-B, still asked by the open 15 Mar owed round, is not
    listed again. Variant (released): his flag is cleared on 20 Mar, not
    dosed; the 20 Mar refresh re-defers him on the 15 Mar owed round
    (variant 'hold', give_from 30 Apr) and 1 May lists him (the known limit:
    retain_as_sire has no dated history).

    matrix: HRDS-O-CORRECTIONS-SIRE, HRDS-O-CORRECTIONS
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    sale = await sale_male(client, headers, farm_id, "SALE-A")
    sire = await sale_male(client, headers, farm_id, "SIRE-B")
    await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    await set_animal(sire, retain_as_sire=True)
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    assert await listed_for(farm_id, d(2027, 3, 15), FMD) == {sire}
    march_owed = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2027-03-15"
    ]
    assert len(march_owed) == 1
    if released:
        await set_animal(sire, retain_as_sire=False)
        await sweep(monkeypatch, farm_id, d(2027, 3, 20))
        row = (await rows_of(march_owed[0].id))[(sire, FMD)]
        assert (row.reason, row.deferred_on, row.give_from) == (
            MARKET,
            d(2027, 3, 20),
            d(2027, 4, 30),
        )
        assert dict(row.detail) == {"variant": "hold"}
    await sweep(monkeypatch, farm_id, d(2027, 5, 1))
    may = await listed_for(farm_id, d(2027, 5, 1), FMD)
    assert sale in may
    assert (sire in may) is released


# ---------------------------------------------------------------------------
# LOADER-OWED-HOLDS and R-BACKDATED-OWED: every entry point gets the hold
# ---------------------------------------------------------------------------
LOADER_SESSIONS = (
    d(2027, 5, 15),
    d(2027, 6, 1),
    d(2027, 6, 15),
    d(2027, 7, 1),
    d(2027, 7, 15),
    d(2027, 8, 1),
    d(2027, 8, 15),
)


async def loader_farm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, str], int, int, int, int]:
    """The May-September 2027 cycle (calendar, PPR and young-stock rounds
    off). Male M (born 1 Oct 2026, MALE_KIDS, complete kid courses) is marked
    FEVER on a declared 3 May FMD round at 7 months (FITNESS, owed from 17
    May); 8 months on 1 Jun at 24.0 kg, so an owed list holds him to 31 Jul.
    Sessions to 15 Aug; then the real 1 Sep FMD round. A doe left out of a
    declared 20 Jul FMD list near kidding (kidded 31 Jul) shares the 15 Aug
    owed round and keeps it open after M's re-deferral (a round whose last
    unit is deferred closes). Returns (headers, farm, M, 15 Aug owed round,
    1 Sep round)."""
    from .herd_round_deferrals_helpers import confirmed_pregnancy, record_kidding

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    born = d(2026, 10, 1)
    male = await animal(client, headers, "M-LOADER", sex="M", born=born)
    await set_bucket(male, "MALE_KIDS", moved_on=d(2027, 2, 1))
    await kid_courses(farm_id, male, born)
    # The FITNESS source: an owner's declared FMD round (his kid course
    # would pre-credit a whole-herd series round on 3 May); the mark route's
    # rule writes the row.
    may = await declared_round(farm_id, [FMD], d(2027, 5, 3), [male])
    pin_day(monkeypatch, d(2027, 5, 3))
    marked = await client.post(
        "/api/health/fitness-marks",
        json={"task_id": may, "animal_ids": [male], "signs": ["FEVER"], "temperature_c": 40.2},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    row = (await rows_of(may))[(male, FMD)]
    assert (row.reason, row.give_from) == ("FITNESS", d(2027, 5, 17))
    await weigh(farm_id, male, d(2027, 5, 25), 24.0)
    buck = await animal(client, headers, "BUCK-L", sex="M", born=d(2023, 1, 1))
    await set_bucket(buck, "BREEDING", moved_on=d(2026, 10, 1))
    doe = await animal(client, headers, "DOE-L")
    pregnancy = await confirmed_pregnancy(farm_id, doe, buck, d(2027, 3, 3), d(2027, 7, 31))
    july = await declared_round(farm_id, [FMD], d(2027, 7, 20), [doe])
    for session in LOADER_SESSIONS:
        if session == d(2027, 8, 1):
            await sweep(monkeypatch, farm_id, d(2027, 7, 20))
            assert (await rows_of(july))[(doe, FMD)].reason == "QUIET_PERIOD"
            await record_kidding(farm_id, doe, d(2027, 7, 31), pregnancy)
        await sweep(monkeypatch, farm_id, session)
    for session in LOADER_SESSIONS[:-1]:
        assert male not in await listed_for(farm_id, session, FMD), session
    assert d(2027, 8, 1).isoformat() not in await sessions_on(farm_id)
    assert {male, doe} <= await listed_for(farm_id, d(2027, 8, 15), FMD)
    owed = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2027-08-15"
    ]
    assert len(owed) == 1
    september = await fmd_round(monkeypatch, farm_id, d(2027, 9, 1))
    row = (await rows_of(september))[(male, FMD)]
    assert (row.reason, row.deferred_on, row.give_from) == (MARKET, d(2027, 9, 1), d(2027, 10, 31))
    return headers, farm_id, male, owed[0].id, september


async def test_every_entry_point_reads_the_dated_hold_the_loader_builds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LOADER-OWED-HOLDS. (a) load_deferral_facts on an owed list, given no
    holds, builds them: ((1 Sep, 31 Oct),). (b) The 1 Sep sweep's refresh
    writes his MARKET row on the 15 Aug owed round (deferred_on 1 Sep,
    give_from 31 Oct), reporting one row; the repeat sweep writes nothing.
    (c) The owed round's pen review on 2 Sep leaves him out, listed under
    deferred (stored). (d) A pen record naming him is refused (409
    VACCINE_DEFERRED) until he is named as given anyway; then 201 with
    deferral_reasons ['MARKET_READY_FMD'].

    matrix: HRDS-LOADER-OWED-HOLDS
    """
    from app.services import cadence
    from app.services import health_rounds as rounds_module

    from .herd_round_deferrals_helpers import deferred_refusal, pin_routes

    headers, farm_id, male, owed_id, _september = await loader_farm(client, monkeypatch)
    async with get_sessionmaker()() as db:
        facts = await load_deferral_facts(
            db, farm_id, [male], [d(2027, 9, 1)], [FMD], today=d(2027, 9, 1), kind=ListKind.OWED
        )
    assert facts[male].market_holds == ((d(2027, 9, 1), d(2027, 10, 31)),)
    reports: list[int] = []
    original = rounds_module.refresh_round_deferrals

    async def counting(*args: object, **kwargs: object) -> tuple[int, list[Task]]:
        found = await original(*args, **kwargs)  # type: ignore[arg-type]
        reports.append(found[0])
        return found

    monkeypatch.setattr(cadence, "refresh_round_deferrals", counting)
    await sweep(monkeypatch, farm_id, d(2027, 9, 1))
    await sweep(monkeypatch, farm_id, d(2027, 9, 1))
    assert reports == [1, 0]
    row = (await rows_of(owed_id))[(male, FMD)]
    assert (row.reason, row.deferred_on, row.give_from) == (MARKET, d(2027, 9, 1), d(2027, 10, 31))
    pin_routes(monkeypatch, d(2027, 9, 2))
    body = {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "type": "VACCINE",
        "disease_target": FMD,
        "schedule_template_name": FMD,
        "task_id": owed_id,
        "date": "2027-09-02",
    }
    review = await client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "MALE_KIDS", "task_id": owed_id, "round_component": FMD},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert male not in review.json()["target_animal_ids"]
    deferred = [item for item in review.json()["deferred"] if item["animal_id"] == male]
    assert [(item["reason"], item["stored"]) for item in deferred] == [(MARKET, True)]
    refused = await client.post(
        "/api/health/events", json={**body, "expected_animal_ids": [male]}, headers=headers
    )
    assert deferred_refusal(refused) == {male: MARKET}, refused.text
    given = await client.post(
        "/api/health/events",
        json={**body, "expected_animal_ids": [male], "vaccine_deferral_given_ids": [male]},
        headers=headers,
    )
    assert given.status_code == 201, given.text
    assert [row["deferral_reasons"] for row in given.json()] == [[MARKET]]


async def test_a_dose_backdated_before_the_hold_row_is_judged_on_its_own_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R-BACKDATED-OWED (the LOADER-OWED-HOLDS farm). The crew dosed M on 16
    Aug from the 15 Aug owed round, entered on 2 Sep after the 1 Sep round
    and the refresh wrote rows dated 1 Sep. The review with event_date 16
    Aug lists him (no row dated on or before 16 Aug; his since + 60, 31 Jul,
    has passed); the record answers 201 with no reasons and covers his unit;
    the 1 Sep round credits him by its reach (16 Feb reaches 1 Mar less 28
    days); owed_doses owes him nothing.

    matrix: HRDS-R-BACKDATED-OWED
    """
    from .herd_round_deferrals_helpers import pin_routes

    headers, farm_id, male, owed_id, september = await loader_farm(client, monkeypatch)
    await sweep(monkeypatch, farm_id, d(2027, 9, 1))
    pin_routes(monkeypatch, d(2027, 9, 2))
    body = {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "type": "VACCINE",
        "disease_target": FMD,
        "schedule_template_name": FMD,
        "task_id": owed_id,
        "date": "2027-08-16",
    }
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": owed_id,
            "round_component": FMD,
            "event_date": "2027-08-16",
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert male in review.json()["target_animal_ids"]
    saved = await client.post(
        "/api/health/events", json={**body, "expected_animal_ids": [male]}, headers=headers
    )
    assert saved.status_code == 201, saved.text
    assert [row["deferral_reasons"] for row in saved.json()] == [[]]
    async with get_sessionmaker()() as db:
        covered = {
            (int(task_id), component)
            for task_id, component in (
                await db.execute(
                    select(HealthRoundCoverage.task_id, HealthRoundCoverage.component).where(
                        HealthRoundCoverage.animal_id == male
                    )
                )
            ).all()
        }
        owed = await owed_doses(db, farm_id, animal_ids=[male], programmes=[FMD])
    assert (owed_id, FMD) in covered
    assert (september, FMD) in covered
    assert owed == {}


# ---------------------------------------------------------------------------
# O-SESSION-TIMING-MARKET: the S-FMD-MARCH farm's owed FMD sessions
# ---------------------------------------------------------------------------
async def test_the_march_farm_is_owed_at_each_goats_first_session_and_the_male_after_his_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The S-FMD-MARCH farm with the full calendar, swept on 1 Mar 2027,
    plus the market male's twin. The grower's ET is recorded on 2 Mar; the
    EKD-10-Mar doe's kidding is recorded on 8 Mar (directly: no post-kidding
    duty). 15 Mar lists the doe served 30 Jan, the doe that kidded 20 Feb and
    the grower; 1 Apr the EKD doe; 15 Apr the doe served 20 Feb. The market
    male waits for his hold (30 Apr); on 1 May the ET + HS round's same-day
    ET ask holds his FMD (R7); his ET is recorded that day, and 15 May lists
    him. The twin, sold on 20 Apr, is never listed. Each owed FMD round is
    due on its session day with no batch link.

    matrix: HRDS-O-SESSION-TIMING-MARKET, HRDS-O-SESSION-TIMING
    """
    from app.models import BreedingRecord

    from .herd_round_deferrals_helpers import kidded, march_farm_with_headers, pin_routes

    goats, twin_headers = await march_farm_with_headers(client, monkeypatch)
    farm_id = goats["farm"]
    twin = await animal(client, twin_headers, "TWIN", sex="M", born=d(2026, 7, 1))
    await weigh(farm_id, twin, d(2027, 2, 20), 24.0)
    await seed_dose(farm_id, twin, FMD, d(2026, 11, 1))
    await seed_dose(farm_id, twin, FMD, d(2026, 11, 29))
    # Setup rule: both males' kid ET courses are complete too, so no kids'
    # ET round asks them (an ET ask would hold their FMD by R7 instead).
    for male in (goats["market"], twin):
        await seed_dose(farm_id, male, ET, d(2026, 9, 1))
        await seed_dose(farm_id, male, ET, d(2026, 9, 29))
    await sweep(monkeypatch, farm_id, d(2027, 3, 1))
    pin_routes(monkeypatch, d(2027, 3, 2))
    grower_et = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": goats["grower"],
            "type": "VACCINE",
            "schedule_template_name": ET,
            "disease_target": ET,
            "date": "2027-03-02",
        },
        headers=twin_headers,
    )
    assert grower_et.status_code == 201, grower_et.text
    async with get_sessionmaker()() as db:
        record = (
            await db.execute(
                select(BreedingRecord.id).where(BreedingRecord.doe_id == goats["ekd_mar10"])
            )
        ).scalar_one()
    await kidded(farm_id, goats["ekd_mar10"], d(2027, 3, 8), record)
    listed: dict[date, set[int]] = {}
    for session in (d(2027, 3, 15), d(2027, 4, 1), d(2027, 4, 15)):
        await sweep(monkeypatch, farm_id, session)
        listed[session] = await listed_for(farm_id, session, FMD)
    assert listed[d(2027, 3, 15)] == {
        goats["served_jan30"],
        goats["kidded_feb20"],
        goats["grower"],
    }
    assert listed[d(2027, 4, 1)] == {goats["ekd_mar10"]}
    assert listed[d(2027, 4, 15)] == {goats["served_feb20"]}
    await set_status(twin, "SOLD", d(2027, 4, 20))
    await sweep(monkeypatch, farm_id, d(2027, 5, 1))
    listed[d(2027, 5, 1)] = await listed_for(farm_id, d(2027, 5, 1), FMD)
    assert goats["market"] not in listed[d(2027, 5, 1)]
    pin_routes(monkeypatch, d(2027, 5, 1))
    market_et = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": goats["market"],
            "type": "VACCINE",
            "schedule_template_name": ET,
            "disease_target": ET,
            "date": "2027-05-01",
        },
        headers=twin_headers,
    )
    assert market_et.status_code == 201, market_et.text
    await sweep(monkeypatch, farm_id, d(2027, 5, 15))
    listed[d(2027, 5, 15)] = await listed_for(farm_id, d(2027, 5, 15), FMD)
    assert goats["market"] in listed[d(2027, 5, 15)]
    for session, ids in listed.items():
        assert twin not in ids, session
        if session < d(2027, 5, 15):
            assert goats["market"] not in ids, session
    for task in await owed_rounds(farm_id):
        args = task.title_args or {}
        if args.get("components") == [FMD]:
            assert task.due_date.isoformat() == args["session"]
            assert task.purchase_batch_id is None and task.animal_id is None


# ---------------------------------------------------------------------------
# S-LATE-ROUNDS-REFRESH: a hold started by the refresh of an open round
# ---------------------------------------------------------------------------
async def test_a_male_turning_market_ready_on_an_open_round_is_held_from_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off. Male N (born 1 Jul 2026,
    MALE_KIDS, complete kid courses) weighs 23.0 kg on 20 Feb and is asked by
    the open 1 Mar FMD round; he weighs 24.2 kg on 5 May. The 5 May refresh
    writes his MARKET row on the 1 Mar round (deferred_on 5 May, give_from 4
    Jul); no owed FMD round lists him on 15 May, 15 Jun or 1 Jul (1 Jun is a
    worm-check 1st: no owed FMD round at all); 15 Jul lists him.

    matrix: HRDS-S-LATE-ROUNDS-REFRESH, HRDS-S-LATE-ROUNDS
    """
    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    male = await sale_male(client, headers, farm_id, "N-LATE", kilograms=23.0)
    source = await fmd_round(monkeypatch, farm_id, d(2027, 3, 1))
    assert (male, FMD) not in await rows_of(source)
    await weigh(farm_id, male, d(2027, 5, 5), 24.2)
    await sweep(monkeypatch, farm_id, d(2027, 5, 5))
    row = (await rows_of(source))[(male, FMD)]
    assert (row.reason, row.deferred_on, row.give_from) == (MARKET, d(2027, 5, 5), d(2027, 7, 4))
    for session in (d(2027, 5, 15), d(2027, 6, 1), d(2027, 6, 15), d(2027, 7, 1)):
        await sweep(monkeypatch, farm_id, session)
        assert male not in await listed_for(farm_id, session, FMD), session
    assert "2027-06-01" not in await sessions_on(farm_id)
    await sweep(monkeypatch, farm_id, d(2027, 7, 15))
    assert male in await listed_for(farm_id, d(2027, 7, 15), FMD)


# ---------------------------------------------------------------------------
# D-DASH: the dashboard's sell-now rule, the FMD sale stock and the rule
# ---------------------------------------------------------------------------
async def test_the_fmd_sale_stock_is_the_dashboard_rule_without_its_withdrawal_filter(
    client: httpx.AsyncClient,
) -> None:
    """On the farm's real today: a market-ready male, one at 23.9 kg, one 7.9
    months old, one kept as a sire, one whose withdrawal ends in 20 days, one
    whose withdrawal ends in 100 days, one under a disease hold and one in
    another pen. The dashboard suggests the market-ready male only;
    market_ready_male_clause is those plus the held male (its sell-now rule
    reads no hold); fmd_sale_stock_clause adds both withdrawing males; the
    rule leaves out the market-ready and the 20-day male as MARKET_READY_FMD,
    doses the 100-day male (no sale within 60 days), and holds the held male
    for his DISEASE_HOLD.

    matrix: HRDS-D-DASH
    """
    from app.models import Animal
    from app.services.dashboard import (
        fmd_sale_stock_clause,
        market_ready_male_clause,
        ready_to_move_suggestions,
    )
    from app.services.health_rounds import vaccine_deferrals_for
    from app.utils import add_months, today

    from .herd_round_deferrals_helpers import place_hold

    headers, farm_id = await farm(client)
    day = today("Asia/Kolkata")
    born = add_months(day, -9)
    goats: dict[str, int] = {}
    for tag in ("READY", "LIGHT", "YOUNG", "SIRE", "W20", "W100", "HELD", "OTHER"):
        birth = add_months(day, -8) + timedelta(days=3) if tag == "YOUNG" else born
        goats[tag] = await animal(client, headers, tag, sex="M", born=birth)
        await set_bucket(
            goats[tag],
            "FOUNDATION" if tag == "OTHER" else "MALE_KIDS",
            moved_on=day - timedelta(days=60),
        )
        await weigh(farm_id, goats[tag], day - timedelta(days=2), 23.9 if tag == "LIGHT" else 26.0)
    await set_animal(goats["SIRE"], retain_as_sire=True)
    await withdrawal_record(
        farm_id, goats["W20"], day - timedelta(days=3), day + timedelta(days=20)
    )
    await withdrawal_record(
        farm_id, goats["W100"], day - timedelta(days=3), day + timedelta(days=100)
    )
    await place_hold(farm_id, goats["HELD"], day - timedelta(days=1))
    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        suggestions, _total = await ready_to_move_suggestions(
            db, farm_row, limit=50, include_breeding=False
        )
        suggested = {item["animal"]["id"] for item in suggestions if item["to"] == "SELL"}

        async def members(clause: object) -> set[int]:
            return set(
                (
                    await db.execute(
                        select(Animal.id).where(Animal.farm_id == farm_id, clause)  # type: ignore[arg-type]
                    )
                ).scalars()
            )

        dashboard = await members(market_ready_male_clause(day, bucket=Animal.current_bucket))
        stock = await members(fmd_sale_stock_clause(day, bucket=Animal.current_bucket))
        found = await vaccine_deferrals_for(
            db, farm_id, list(goats.values()), [FMD], day, ListKind.HERD, today=day, round_due=day
        )
    assert suggested == {goats["READY"]}
    assert dashboard == suggested | {goats["HELD"]}
    assert stock == dashboard | {goats["W20"], goats["W100"]}
    reasons = {animal_id: deferral.reason.value for (animal_id, _p), deferral in found.items()}
    assert reasons == {
        goats["READY"]: MARKET,
        goats["W20"]: MARKET,
        goats["HELD"]: "DISEASE_HOLD",
    }


# ---------------------------------------------------------------------------
# O-SETTLE-OPEN-OWED: a late camp slip closes an open owed round's ask
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("last_unit", [False, True], ids=["shared", "last-unit"])
async def test_a_late_entered_earlier_dose_closes_the_open_owed_rounds_ask(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, last_unit: bool
) -> None:
    """The full calendar on a 2026 timeline (routes on real past dates). Doe
    Q (and, shared, doe P) is QUIET on the 1 Sep 2026 FMD round and kids on 10
    Sep; the 15 Oct owed FMD round lists her. On 20 Oct her camp FMD dose of
    25 Aug 2026 is entered on a one-animal record: owed_doses owes her
    nothing, and the open owed round holds coverage for her pointing at the
    camp event, so it no longer asks her (RI10). With Q as its last unit the
    round closes DONE, attributed to nobody.

    matrix: HRDS-O-SETTLE-OPEN-OWED
    """
    from .conftest import owner_with_farm
    from .herd_round_deferrals_helpers import (
        age_animal_introduction,
        age_farm_creation,
        confirmed_pregnancy,
        pin,
        record_kidding,
    )

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await animal(client, headers, "BUCK", sex="M", born=d(2023, 1, 1))
    does = [await animal(client, headers, "Q-CAMP")]
    if not last_unit:
        does.append(await animal(client, headers, "P-OTHER"))
    await animal(client, headers, "ADULT")
    await age_farm_creation(farm_id, d(2026, 8, 20))
    await age_animal_introduction(farm_id, d(2026, 8, 20))
    records = [
        await confirmed_pregnancy(farm_id, doe, buck, d(2026, 4, 13), d(2026, 9, 10))
        for doe in does
    ]
    await sweep(monkeypatch, farm_id, d(2026, 9, 1))
    for doe, record in zip(does, records, strict=True):
        await record_kidding(farm_id, doe, d(2026, 9, 10), record)
    for day in (d(2026, 9, 15), d(2026, 10, 1), d(2026, 10, 15)):
        await sweep(monkeypatch, farm_id, day)
    assert set(does) <= await listed_for(farm_id, d(2026, 10, 15), FMD)
    pin(monkeypatch, d(2026, 10, 20))
    camp = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": does[0],
            "type": "VACCINE",
            "schedule_template_name": FMD,
            "disease_target": FMD,
            "date": "2026-08-25",
            "notes": "Government camp dose, slip found late",
        },
        headers=headers,
    )
    assert camp.status_code == 201, camp.text
    event_id = camp.json()[0]["id"] if isinstance(camp.json(), list) else camp.json()["id"]
    owed_round = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2026-10-15"
        and (task.title_args or {}).get("components") == [FMD]
    ]
    assert len(owed_round) == 1
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[does[0]], programmes=[FMD])
        coverage = (
            await db.execute(
                select(HealthRoundCoverage.health_event_id).where(
                    HealthRoundCoverage.task_id == owed_round[0].id,
                    HealthRoundCoverage.animal_id == does[0],
                    HealthRoundCoverage.component == FMD,
                )
            )
        ).scalar_one_or_none()
        task = await db.get(Task, owed_round[0].id)
        assert task is not None
    assert owed == {}
    assert coverage == event_id
    if last_unit:
        assert (task.status, task.completed_by_id) == ("DONE", None)
    else:
        assert task.status == "PENDING"


# ---------------------------------------------------------------------------
# X-ENDING-AFTER-ISSUE: an ending decision on the source list after an owed
# list was issued ends the owed list's ask too (RI12, verification round 3)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "scenario",
    ["not-eligible", "no-dose-owed", "other", "before-issue"],
)
async def test_an_ending_exclusion_is_recorded_on_the_owed_list_that_asks_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    """A 2026 timeline (calendar, PPR and young-stock rounds off). Doe Q is
    QUIET on a real 1 Mar 2026 FMD round R that stays open for another goat;
    she kids on 5 Mar and the 1 Apr owed FMD round lists her (she is its only
    goat). On 2 Apr the owner leaves her out of R:

    * 'Not eligible' or 'No dose owed': 200. The owed round no longer asks
      her (its last unit: it closes DONE, attributed to the owner, and its
      panel says which list's decision ended her FMD there); owed_doses owes
      her nothing and the next session lists her nowhere. R stays open.
    * OTHER: 200, and the owed round still asks her (an OTHER exclusion is
      owed at the next session: it ends nothing elsewhere).
    * Variant: 'Not eligible' on R on 20 Mar, before any owed round asks her:
      200, never listed.

    Verification round 3 replaced repair 1's RI12 refusal (409
    OWED_ROUND_LISTS_HER_DETAIL, 'record it on the owed list instead'),
    whose redirect left another open list asking the goat and, on a combined
    [ET, TT] owed list, ended her tetanus too: the decision is taken where it
    is made and ends that vaccine's ask on every other open list.

    matrix: HRDS-X-ENDING-AFTER-ISSUE, HRDS-X-DECISION-HERD-TO-OWED, HRDS-X-DECISION-CLOSES
    """
    from .herd_round_deferrals_helpers import (
        confirmed_pregnancy,
        exclude,
        pin,
        record_kidding,
    )

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    buck = await animal(client, headers, "BUCK", sex="M", born=d(2023, 1, 1))
    doe = await animal(client, headers, "Q-END")
    other = await animal(client, headers, "OTHER")
    pregnancy = await confirmed_pregnancy(farm_id, doe, buck, d(2025, 10, 7), d(2026, 3, 6))
    source = await fmd_round(monkeypatch, farm_id, d(2026, 3, 1))
    assert (await rows_of(source))[(doe, FMD)].reason == "QUIET_PERIOD"
    assert (other, FMD) not in await rows_of(source)
    await record_kidding(farm_id, doe, d(2026, 3, 5), pregnancy)
    if scenario == "before-issue":
        pin(monkeypatch, d(2026, 3, 20))
        early = await exclude(
            client, headers, source, [doe], "Vet: not eligible", exclusion_kind="NOT_ELIGIBLE"
        )
        assert early.status_code == 200, early.text
        for session in (d(2026, 4, 1), d(2026, 4, 15)):
            await sweep(monkeypatch, farm_id, session)
            assert doe not in await listed_for(farm_id, session, FMD)
        return
    await sweep(monkeypatch, farm_id, d(2026, 3, 15))
    await sweep(monkeypatch, farm_id, d(2026, 4, 1))
    assert doe in await listed_for(farm_id, d(2026, 4, 1), FMD)
    owed_round = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2026-04-01"
    ]
    assert len(owed_round) == 1
    owed_id = owed_round[0].id
    pin(monkeypatch, d(2026, 4, 2))
    kind = {"not-eligible": "NOT_ELIGIBLE", "no-dose-owed": "NO_DOSE_OWED", "other": "OTHER"}[
        scenario
    ]
    decided = await exclude(client, headers, source, [doe], "Not this time", exclusion_kind=kind)
    assert decided.status_code == 200, decided.text
    async with get_sessionmaker()() as db:
        assert (await db.get(HealthRoundExclusion, (source, doe))) is not None
        assert await db.get(HealthRoundExclusion, (owed_id, doe)) is None, (
            "the owed list keeps her as a target; only its ask ends"
        )
        owed_task = await db.get(Task, owed_id)
        source_task = await db.get(Task, source)
        assert owed_task is not None and source_task is not None
        owed_status, completed_by = owed_task.status, owed_task.completed_by_id
        assert source_task.status == "PENDING", "goat OTHER still asks R"
        still_owed = await owed_doses(db, farm_id, animal_ids=[doe], programmes=[FMD])
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        owner_id = farm_row.owner_id
    progress = await client.get(f"/api/health/rounds/{owed_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    (row,) = [item for item in progress.json()["targets"] if item["animal_id"] == doe]
    if kind == "OTHER":
        assert owed_status == "PENDING"
        assert (doe, FMD) in still_owed
        assert row["ended_elsewhere"] == []
        return
    assert (owed_status, completed_by) == ("DONE", owner_id)
    assert still_owed == {}
    assert [
        (item["component"], item["task_id"], item["exclusion_kind"], item["reason"])
        for item in row["ended_elsewhere"]
    ] == [(FMD, source, kind, "Not this time")]
    await sweep(monkeypatch, farm_id, d(2026, 4, 15))
    assert doe not in await listed_for(farm_id, d(2026, 4, 15), FMD)


# ---------------------------------------------------------------------------
# O-PARTS: an owed group split into parts says how many
# ---------------------------------------------------------------------------
async def test_an_owed_group_in_parts_says_how_many_and_a_later_goat_adds_no_part(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar, PPR and young-stock rounds off; one owed list holds two
    goats (cadence.MAX_BATCH_COUNT patched to 2). Three goats owe FMD from a
    1 Mar FEVER mark: the 15 Mar session issues parts 1 and 2, each with
    title_args parts 2, part 1's English title ending '(part 1)'. A fourth
    goat (held that morning, cleared the same day) becomes listable later
    that day: the repeat sweep adds no round and no part (R27).

    matrix: HRDS-O-PARTS
    """
    from app.services import cadence

    from .herd_round_deferrals_helpers import hold_action

    no_other_herd_rounds(monkeypatch)
    monkeypatch.setattr(cadence, "MAX_BATCH_COUNT", 2)
    headers, farm_id = await farm(client)
    goats = [await animal(client, headers, f"PART-{index}") for index in range(4)]
    source = await declared_round(farm_id, [FMD], d(2027, 3, 1), goats)
    pin_day(monkeypatch, d(2027, 3, 1))
    marked = await client.post(
        "/api/health/fitness-marks",
        json={"task_id": source, "animal_ids": goats, "signs": ["FEVER"], "temperature_c": 40.6},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    await hold_action(farm_id, goats[3], "PLACED", d(2027, 3, 14), held=True)
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    parts = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2027-03-15"
    ]
    assert sorted(int((task.title_args or {})["part"]) for task in parts) == [1, 2]
    assert all((task.title_args or {}).get("parts") == 2 for task in parts)
    first = next(task for task in parts if (task.title_args or {})["part"] == 1)
    assert first.title.endswith("(part 1)")
    assert await listed_for(farm_id, d(2027, 3, 15), FMD) == set(goats[:3])
    await hold_action(farm_id, goats[3], "CLEARED", d(2027, 3, 15), held=False)
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    again = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2027-03-15"
    ]
    assert sorted(task.id for task in again) == sorted(task.id for task in parts)


# ---------------------------------------------------------------------------
# S-SWEEP-ORDER and S-SWEEP-LOCKS: the refresh is the sweep's last step
# ---------------------------------------------------------------------------
SWEEP_STEPS = (
    "_ensure_calendar_rounds",
    # herd-vaccines-01-cadence: a farm's first PPR and Goat Pox rounds come
    # after the kids' rounds (the anniversary PPR round is gone).
    "_ensure_young_stock_rounds",
    "_ensure_first_rounds",
    "_ensure_owed_dose_sessions",
    "_ensure_kid_pen_worm_count",
    "_ensure_calendar_checks",
    "_ensure_interval_rounds",
    "_ensure_famacha_rounds",
    "_ensure_daily_feed_routine",
    "_ensure_daily_water_check",
    "sync_feed_reorder_duty",
    "_ensure_buck_rotations",
    "refresh_round_deferrals",
)


async def test_the_refresh_runs_last_and_the_rounds_it_completes_close_by_nobody(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a session day every materializer and the refresh are wrapped to
    record their order: refresh_round_deferrals runs last, after
    _ensure_buck_rotations (RI11). A round whose only open unit the refresh
    defers (a task-less FEVER mark today) closes DONE, attributed to nobody,
    and the sweep commits it.

    matrix: HRDS-S-SWEEP-ORDER
    """
    from app.services import cadence

    from .herd_round_deferrals_helpers import mark, task_of

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "ORDER")
    source = await declared_round(farm_id, [FMD], d(2027, 3, 10), [goat])
    await mark(farm_id, goat, d(2027, 3, 15), ["FEVER"])
    order: list[str] = []
    for name in SWEEP_STEPS:
        original = getattr(cadence, name)

        def wrap(step: object, label: str) -> object:
            async def recorded(*args: object, **kwargs: object) -> object:
                order.append(label)
                return await step(*args, **kwargs)  # type: ignore[operator]

            return recorded

        monkeypatch.setattr(cadence, name, wrap(original, name))
    await sweep(monkeypatch, farm_id, d(2027, 3, 15))
    assert order[-2:] == ["_ensure_buck_rotations", "refresh_round_deferrals"]
    assert order.count("refresh_round_deferrals") == 1
    closed = await task_of(source)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    assert (await rows_of(source))[(goat, FMD)].reason == "FITNESS"


async def test_the_sweep_never_waits_on_a_lock_while_it_holds_a_round_task(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S-SWEEP-LOCKS, 15 Sep 2027 (calendar, PPR and young-stock rounds
    off): goat X owes a dose listable today, so today's owed snapshot locks
    X; goat Y on an open FMD round T has a task-less FEVER mark today, so the
    refresh would lock T. Session A locks X FOR UPDATE; the sweep runs in
    session B. Once pg_stat_activity shows B waiting on a lock, A takes T FOR
    UPDATE with a 5 s lock timeout and commits: A gets T with no timeout and
    no deadlock, and B finishes, writing Y's FITNESS row on T and the owed
    round (RI11: the refresh's SKIP LOCKED task locks are taken last).

    matrix: HRDS-S-SWEEP-LOCKS
    """
    import asyncio

    from sqlalchemy import text

    from app.models import Animal

    from .herd_round_deferrals_helpers import mark
    from .test_cadence import run_ensure

    no_other_herd_rounds(monkeypatch)
    headers, farm_id = await farm(client)
    owing = await animal(client, headers, "X-OWES")
    marked = await animal(client, headers, "Y-MARKED")
    source = await declared_round(farm_id, [FMD], d(2027, 9, 1), [owing])
    pin_day(monkeypatch, d(2027, 9, 1))
    first = await client.post(
        "/api/health/fitness-marks",
        json={"task_id": source, "animal_ids": [owing], "signs": ["FEVER"], "temperature_c": 40.6},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    round_t = await declared_round(farm_id, [FMD], d(2027, 9, 10), [marked])
    await mark(farm_id, marked, d(2027, 9, 15), ["FEVER"])
    pin_day(monkeypatch, d(2027, 9, 15))
    maker = get_sessionmaker()
    async with maker() as holder:
        await holder.execute(select(Animal.id).where(Animal.id == owing).with_for_update())
        sweep_task = asyncio.create_task(run_ensure(farm_id))
        async with maker() as watcher:
            for _ in range(200):
                waiting = (
                    await watcher.execute(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                        )
                    )
                ).scalar_one()
                await watcher.rollback()
                if waiting:
                    break
                await asyncio.sleep(0.05)
            assert waiting, "the sweep never waited on the held goat"
        await holder.execute(text("SET LOCAL lock_timeout = '5s'"))
        got = (
            await holder.execute(select(Task.id).where(Task.id == round_t).with_for_update())
        ).scalar_one()
        assert got == round_t
        await holder.commit()
    await asyncio.wait_for(sweep_task, timeout=60)
    assert (await rows_of(round_t))[(marked, FMD)].reason == "FITNESS"
    assert owing in await listed_for(farm_id, d(2027, 9, 15), FMD)


# ---------------------------------------------------------------------------
# LOADER-COST: the market inputs cost the same whatever the herd's size
# ---------------------------------------------------------------------------
async def loader_statements(
    farm_id: int, ids: list[int], programmes: list[str | None], monkeypatch: pytest.MonkeyPatch
) -> tuple[int, list[tuple[list[int], list[str] | None]]]:
    from sqlalchemy import event

    from app.db import get_engine
    from app.services import health_rounds as rounds_module

    calls: list[tuple[list[int], list[str] | None]] = []
    original = rounds_module.owed_doses

    async def spy(db: object, farm: int, **kwargs: object) -> object:
        animal_ids = kwargs.get("animal_ids")
        programmes_arg = kwargs.get("programmes")
        calls.append(
            (
                sorted(animal_ids) if animal_ids is not None else [],  # type: ignore[call-overload]
                list(programmes_arg) if programmes_arg is not None else None,  # type: ignore[call-overload]
            )
        )
        return await original(db, farm, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(rounds_module, "owed_doses", spy)
    statements: list[str] = []

    def capture(*args: object) -> None:
        statements.append(str(args[2]))

    engine = get_engine().sync_engine
    async with get_sessionmaker()() as db:
        await db.execute(select(Task.id).limit(1))
        event.listen(engine, "before_cursor_execute", capture)
        try:
            await load_deferral_facts(
                db,
                farm_id,
                ids,
                [d(2027, 3, 1)],
                programmes,
                today=d(2027, 3, 1),
                kind=ListKind.HERD,
            )
        finally:
            event.remove(engine, "before_cursor_execute", capture)
    monkeypatch.setattr(rounds_module, "owed_doses", original)
    return len(statements), calls


async def test_the_loaders_market_inputs_cost_a_fixed_number_of_statements(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """load_deferral_facts for FMD on a herd list, on herds of 50 and 250
    (40% males in MALE_KIDS, ORM bulk inserts): the same statement count for
    both; owed_doses called once per load for the market inputs, with only
    the sale-stream males and programmes ['FMD'] (and, since
    dated-repeats-and-young-stock-guards, once more for every judged goat's
    owed FMD from a kids' spacing hold: two fixed reads, never one per
    animal); a judgement with no FMD makes no owed_doses call (RI2).

    matrix: HRDS-LOADER-COST
    """
    from app.models import Animal

    counts: list[int] = []
    _headers, farm_id = await farm(client)
    ids: list[int] = []
    males: list[int] = []
    for size in (50, 250):
        async with get_sessionmaker()() as db:
            rows = [
                Animal(
                    farm_id=farm_id,
                    tag_number=f"COST-{index}",
                    sex="M" if index % 5 < 2 else "F",
                    source="PURCHASED",
                    status="ACTIVE",
                    current_bucket="MALE_KIDS" if index % 5 < 2 else "FOUNDATION",
                    date_of_birth=d(2026, 6, 1),
                )
                for index in range(len(ids), size)
            ]
            db.add_all(rows)
            await db.commit()
            ids += [row.id for row in rows]
            males = sorted([*males, *(row.id for row in rows if row.sex == "M")])
        assert len(ids) == size
        count, calls = await loader_statements(farm_id, ids, [FMD], monkeypatch)
        counts.append(count)
        # dated-repeats-and-young-stock-guards re-baseline (register Q6, plan
        # REQ-12 and REQ-24): a second fixed read, every judged goat's owed
        # FMD from a kids' or booster list's spacing hold (the month-later
        # spacing applies once per dose); never one per animal.
        assert calls == [(males, [FMD]), (sorted(ids), [FMD])], calls
        _count, none = await loader_statements(farm_id, ids, ["PPR"], monkeypatch)
        assert none == []
    assert counts[0] == counts[1], counts
    assert counts[0] < 40, counts


# ---------------------------------------------------------------------------
# S-HOLD-BANNER-SINCE: the banner dates the open hold episode
# ---------------------------------------------------------------------------
async def test_the_open_holds_banner_dates_the_open_episode(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Goat H's hold was placed on 1 Jan 2026 and cleared on 10 Jan, then
    placed again on 1 Mar and still open; a legacy goat carries the flags
    with no PLACED action. A vaccine review read on 5 Mar shows H since 1
    Mar (the open episode, hold_spans and hold_since) and the legacy goat
    with no date (RI5).

    matrix: HRDS-S-HOLD-BANNER-SINCE
    """
    from .herd_round_deferrals_helpers import hold_action, pin

    headers, farm_id = await farm(client)
    held = await animal(client, headers, "H-AGAIN")
    legacy = await animal(client, headers, "LEGACY")
    await hold_action(farm_id, held, "PLACED", d(2026, 1, 1), held=True, version=1)
    await hold_action(farm_id, held, "CLEARED", d(2026, 1, 10), held=False, version=1)
    await hold_action(farm_id, held, "PLACED", d(2026, 3, 1), held=True, version=2)
    await set_animal(
        legacy,
        movement_restricted=True,
        suspected_scheduled_disease=True,
        suspected_disease="PPR",
        restriction_reason="Legacy flag",
    )
    pin(monkeypatch, d(2026, 3, 5))
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "vaccine": {"date": "2026-03-05", "schedule_template_name": FMD},
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    banner = {item["animal_id"]: item["since"] for item in review.json()["open_disease_holds"]}
    assert banner == {held: "2026-03-01", legacy: None}


# ---------------------------------------------------------------------------
# S-FITNESS-MARKS-LIST: the open marks every panel lists, with can_void
# ---------------------------------------------------------------------------
async def test_the_open_marks_list_says_who_may_void_each_mark(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the farm's real today: the owner marks A FEVER on an FMD round and
    C FAMACHA 4-5 on it (an FMD-only round writes no row for that sign); a
    VET-preset recorder marks B task-less; a mark on D is voided; E's mark
    is 20 days old. GET /api/health/fitness-marks lists every non-voided
    mark of the last 14 days, newest first; can_void is true for the owner,
    true for the recorder's own mark on its farm day only, false for another
    manager and a view-only user; another farm's id answers like an unknown
    one (no marks); the POST response's marks carry can_void true and the
    void response false; an old client reads the default false (RI6, R29).

    matrix: HRDS-S-FITNESS-MARKS-LIST, HRDS-X-TENANCY
    """
    from uuid import uuid4

    from app.models import VaccineFitnessMark
    from app.schemas.health import FitnessMarkSummaryOut
    from app.utils import today

    from .conftest import owner_with_farm
    from .test_feeding_extended import worker_headers

    headers, farm_id = await farm(client)
    vet = await worker_headers(client, headers, "VET", "vet.marks@example.com")
    manager = await worker_headers(client, headers, "MANAGER", "manager.marks@example.com")
    viewer = await worker_headers(client, headers, "VIEWER", "viewer.marks@example.com")
    goats = {tag: await animal(client, headers, f"MK-{tag}") for tag in "ABCDE"}
    day = today("Asia/Kolkata")
    source = await declared_round(farm_id, [FMD], day, [goats["A"], goats["C"]])
    url = "/api/health/fitness-marks"
    owner_mark = await client.post(
        url,
        json={
            "task_id": source,
            "animal_ids": [goats["A"]],
            "signs": ["FEVER"],
            "temperature_c": 40.3,
        },
        headers=headers,
    )
    assert owner_mark.status_code == 200, owner_mark.text
    assert [mark["can_void"] for mark in owner_mark.json()["marks"]] == [True]
    famacha = await client.post(
        url,
        json={"task_id": source, "animal_ids": [goats["C"]], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert famacha.status_code == 200, famacha.text
    assert famacha.json()["deferred"] == []
    vet_mark = await client.post(
        url, json={"animal_ids": [goats["B"]], "signs": ["ILL"]}, headers=vet
    )
    assert vet_mark.status_code == 200, vet_mark.text
    assert [mark["can_void"] for mark in vet_mark.json()["marks"]] == [True]
    voided = await client.post(
        url, json={"animal_ids": [goats["D"]], "signs": ["BOTTLE_JAW"]}, headers=headers
    )
    mark_id = voided.json()["marks"][0]["id"]
    void = await client.post(
        f"{url}/{mark_id}/void",
        json={"reason": "Wrong goat"},
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )
    assert void.status_code == 200, void.text
    assert void.json()["can_void"] is False
    async with get_sessionmaker()() as db:
        farm_row = await db.get(Farm, farm_id)
        assert farm_row is not None
        db.add(
            VaccineFitnessMark(
                farm_id=farm_id,
                animal_id=goats["E"],
                marked_on=day - timedelta(days=20),
                signs=["FEVER"],
                temperature_c=40.5,
                recorded_by_id=farm_row.owner_id,
            )
        )
        await db.commit()
    query = "&".join(f"animal_id={goat}" for goat in goats.values())

    async def listing(who: dict[str, str]) -> list[tuple[int, bool]]:
        found = await client.get(f"{url}?{query}", headers=who)
        assert found.status_code == 200, found.text
        return [(mark["animal_id"], mark["can_void"]) for mark in found.json()["marks"]]

    owner_view = await listing(headers)
    assert sorted(animal_id for animal_id, _can in owner_view) == sorted(
        [goats["A"], goats["B"], goats["C"]]
    )
    assert all(can for _animal, can in owner_view)
    assert dict(await listing(vet)) == {goats["A"]: False, goats["B"]: True, goats["C"]: False}
    assert not any(can for _animal, can in await listing(manager))
    assert not any(can for _animal, can in await listing(viewer))
    pin_day(monkeypatch, day + timedelta(days=1))
    assert dict(await listing(vet))[goats["B"]] is False
    other = await owner_with_farm(client, email="other.marks@example.com", farm_name="Other")
    other_goat = await animal(client, other, "OTHER-GOAT")
    foreign = await client.get(f"{url}?animal_id={other_goat}", headers=headers)
    unknown = await client.get(f"{url}?animal_id=999999", headers=headers)
    assert foreign.status_code == unknown.status_code == 200
    assert foreign.content == unknown.content
    assert foreign.json() == {"marks": []}
    assert FitnessMarkSummaryOut.model_fields["can_void"].default is False


# ---------------------------------------------------------------------------
# O-SETTLE-BY-SOURCE-KIDS: the kids' round's own course admits a late dose
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("entered", ["after-session", "before-session"])
async def test_a_kids_rounds_late_camp_dose_settles_only_what_its_course_admits(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, entered: str
) -> None:
    """Young-stock rounds on (calendar and PPR rounds off). The July 2027
    kids' 4-month round (due 1 Jul) lists kid K and his twin (born 1 Mar
    2027); both are marked FAMACHA 4-5 on 1 Jul (FITNESS for PPR and Goat
    Pox, owed from 15 Jul). Camp PPR doses are entered later: K's dated one
    day under the course's live-dose tolerance before the first-dose age
    (23 Jun), the twin's exactly at it (24 Jun). Entered on 20 Jul, after
    the 15 Jul session listed both: the twin's PPR unit on the 15 Jul owed
    round is covered by her camp event and she is never listed for PPR
    again; K stays asked. Entered on 10 Jul: the 15 Jul session lists K for
    PPR but not the twin.

    matrix: HRDS-O-SETTLE-BY-SOURCE-KIDS, HRDS-O-SETTLE-BY-SOURCE
    """
    from .herd_round_deferrals_helpers import latest_round, pin_routes

    no_other_herd_rounds(monkeypatch, keep=("_ensure_young_stock_rounds",))
    pin_routes(monkeypatch, d(2027, 7, 1))
    headers, farm_id = await farm(client)
    born = d(2027, 3, 1)
    kid = await animal(client, headers, "K-KID", sex="M", born=born)
    twin = await animal(client, headers, "TWIN-KID", born=born)
    await animal(client, headers, "DAM")
    await sweep(monkeypatch, farm_id, d(2027, 7, 1))
    kids_round = await latest_round(farm_id, "young_stock_first_dose_round")
    pin_routes(monkeypatch, d(2027, 7, 1))
    marked = await client.post(
        "/api/health/fitness-marks",
        json={"task_id": kids_round.id, "animal_ids": [kid, twin], "signs": ["FAMACHA_4_5"]},
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    rows = await rows_of(kids_round.id)
    for goat in (kid, twin):
        for programme in ("PPR", "Goat Pox"):
            assert rows[(goat, programme)].reason == "FITNESS"
            assert rows[(goat, programme)].give_from == d(2027, 7, 15)

    async def camp(goat: int, on: date, recorded: date) -> None:
        pin_routes(monkeypatch, recorded)
        saved = await client.post(
            "/api/health/events",
            json={
                "scope": "animal",
                "animal_id": goat,
                "type": "VACCINE",
                "schedule_template_name": "PPR",
                "disease_target": "PPR",
                "date": on.isoformat(),
                "notes": "Camp slip entered late",
            },
            headers=headers,
        )
        assert saved.status_code == 201, saved.text

    if entered == "before-session":
        await camp(kid, d(2027, 6, 23), d(2027, 7, 10))
        await camp(twin, d(2027, 6, 24), d(2027, 7, 10))
        await sweep(monkeypatch, farm_id, d(2027, 7, 15))
        listed = await listed_for(farm_id, d(2027, 7, 15), "PPR")
        assert kid in listed and twin not in listed, listed
        return
    await sweep(monkeypatch, farm_id, d(2027, 7, 15))
    assert {kid, twin} <= await listed_for(farm_id, d(2027, 7, 15), "PPR")
    await camp(kid, d(2027, 6, 23), d(2027, 7, 20))
    await camp(twin, d(2027, 6, 24), d(2027, 7, 20))
    ppr_round = [
        task
        for task in await owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2027-07-15"
        and (task.title_args or {}).get("components") == ["PPR"]
    ]
    assert len(ppr_round) == 1
    async with get_sessionmaker()() as db:
        covered = {
            int(animal_id)
            for animal_id in (
                await db.execute(
                    select(HealthRoundCoverage.animal_id).where(
                        HealthRoundCoverage.task_id == ppr_round[0].id,
                        HealthRoundCoverage.component == "PPR",
                    )
                )
            ).scalars()
        }
        owed = await owed_doses(db, farm_id, animal_ids=[kid, twin], programmes=["PPR"])
    assert covered == {twin}
    assert set(owed) == {(kid, "PPR")}
    await sweep(monkeypatch, farm_id, d(2027, 8, 15))
    assert twin not in await listed_for(farm_id, d(2027, 8, 15), "PPR")


# ---------------------------------------------------------------------------
# S-LATE-ROUNDS-BACKFILL: a round issued late judges from the day it is issued
# ---------------------------------------------------------------------------
async def test_a_late_issued_round_holds_a_market_male_from_the_day_it_is_issued(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Calendar on; PPR and young-stock rounds off. A farm created on 10 Feb
    2027 buys its first stock on 15 Feb: two males of 7 months (born 15 Jul
    2026) whose seller's cards show a full FMD course (15 Nov and 13 Dec
    2026). On the day-11 FMD dose 1 step R is marked FEVER 40.6 (a BATCH
    FITNESS row owed 7 days later) and left out; the other is dosed and the
    step closes. Every other protocol duty is done (no withdrawal recorded), R
    weighs 24.5 kg on 1 Apr and the release is completed on 2 Apr. The 2 Apr
    sweep issues the March FMD round late and leaves R out as market-ready,
    owed from 1 Jun (MARKET outranks FITNESS on a herd list); the batch's
    FITNESS row stays; the sweep commits (rows read back in a fresh session,
    no IntegrityError). 15 Apr lists R on no owed FMD round. Mechanics only:
    quarantine-v2's release conditions (the OD-18 re-check) must gate a
    feverish goat's release. quarantine-v2 round A, repair 1 re-baseline (S1,
    S2, S5): the FMD step is day 11's; the day-4 drench and ET + TT dose 1 are
    recorded first (an open or unrecorded one would hold the FMD dose by R7 and
    R11 instead of the fever, and the planner books what was not given), and
    the seller's FMD doses carry their card (an uncarded seller dose counts for
    nothing).

    matrix: HRDS-S-LATE-ROUNDS-BACKFILL
    """
    from app.models import Animal

    from .conftest import owner_with_farm
    from .herd_round_deferrals_helpers import (
        age_farm_creation,
        latest_round,
        pin_routes,
        record_reviewed_batch_duty,
    )
    from .test_animals_01_release_by_sex import batch_tasks, finish_prerequisites, new_batch

    no_other_herd_rounds(monkeypatch, keep=("_ensure_calendar_rounds",))
    pin_routes(monkeypatch, d(2027, 2, 15))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, d(2027, 2, 10))
    batch_id = await new_batch(client, headers, sex="M", count=2, batch_date=d(2027, 2, 15))
    async with get_sessionmaker()() as db:
        males = list(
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
            .where(Animal.id.in_(males))
            .values(date_of_birth=d(2026, 7, 15), estimated_dob=None)
        )
        await db.commit()
    feverish, other = males
    for goat in males:
        for on in (d(2026, 11, 15), d(2026, 12, 13)):
            seller = await client.post(
                "/api/health/events",
                json={
                    "scope": "animal",
                    "animal_id": goat,
                    "type": "VACCINE",
                    "schedule_template_name": FMD,
                    "disease_target": FMD,
                    "date": on.isoformat(),
                    "given_before_purchase": True,
                    "seller_card_seen": True,
                },
                headers=headers,
            )
            assert seller.status_code == 201, seller.text
    (fmd_duty,) = [
        task for task in await batch_tasks(batch_id) if task.title_key == "quarantine_fmd_vaccine"
    ]
    # The earlier protocol duties are done by day 11: the day-4 drench and
    # ET + TT dose 1 recorded on day 4, the rest marked done.
    day_4 = d(2027, 2, 18)
    pin_routes(monkeypatch, day_4)
    for key in ("quarantine_deworm", "quarantine_et_dose1"):
        (step,) = [task for task in await batch_tasks(batch_id) if task.title_key == key]
        done = await record_reviewed_batch_duty(
            client,
            headers,
            {
                "scope": "batch",
                "purchase_batch_id": batch_id,
                "task_id": step.id,
                "type": step.category,
                "product_name": "Fenbendazole" if step.category == "DEWORMING" else "ET + TT",
                **(
                    {"disease_target": "Enterotoxaemia (ET) + Tetanus (TT)"}
                    if step.category == "VACCINE"
                    else {}
                ),
                "date": day_4.isoformat(),
            },
        )
        assert done.status_code == 201, (key, done.text)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(
                Task.purchase_batch_id == batch_id,
                Task.due_date < fmd_duty.due_date,
                Task.category == "QUARANTINE",
                Task.status == "PENDING",
            )
            .values(status="DONE", completed_at=datetime(2027, 3, 20, 6, 30))
        )
        await db.commit()
    pin_routes(monkeypatch, fmd_duty.due_date)
    marked = await client.post(
        "/api/health/fitness-marks",
        json={
            "task_id": fmd_duty.id,
            "animal_ids": [feverish],
            "signs": ["FEVER"],
            "temperature_c": 40.6,
        },
        headers=headers,
    )
    assert marked.status_code == 200, marked.text
    batch_row = (await rows_of(fmd_duty.id))[(feverish, FMD)]
    assert (batch_row.reason, batch_row.give_from) == (
        "FITNESS",
        fmd_duty.due_date + timedelta(days=7),
    )
    dosed = await record_reviewed_batch_duty(
        client,
        headers,
        {
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "task_id": fmd_duty.id,
            "type": "VACCINE",
            "schedule_template_name": FMD,
            "disease_target": FMD,
            "date": fmd_duty.due_date.isoformat(),
        },
    )
    assert dosed.status_code == 201, dosed.text
    assert [row["animal_id"] for row in dosed.json()] == [other]
    release_id = await finish_prerequisites(batch_id)
    await weigh(farm_id, feverish, d(2027, 4, 1), 24.5)
    pin_routes(monkeypatch, d(2027, 4, 2))
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert released.status_code == 200, released.text
    await sweep(monkeypatch, farm_id, d(2027, 4, 2))
    march = await latest_round(farm_id, "fmd_vaccination_round")
    row = (await rows_of(march.id))[(feverish, FMD)]
    assert (row.reason, row.give_from) == (MARKET, d(2027, 6, 1))
    assert (await rows_of(fmd_duty.id))[(feverish, FMD)].reason == "FITNESS"
    await sweep(monkeypatch, farm_id, d(2027, 4, 15))
    assert feverish not in await listed_for(farm_id, d(2027, 4, 15), FMD)
