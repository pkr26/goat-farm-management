"""herd-vaccines-01-cadence: the Bakrid catch-up and the one deferral rule on
the new rounds.

The SPEC's 'Bakrid catch-up round' (register CAL-BAKRID: no vaccine 28 days
and no FMD 60 days before Bakrid, catch-up at Bakrid + 7) is
herd-round-deferrals' owed-dose round on Bakrid + 7: every vaccine list
writes a BAKRID_VACCINE or BAKRID_FMD row of the one rule for the Qurbani lot
(the May ET round, the 15 December rounds, a first round, the kids' and
booster rounds, and through the sweep's refresh the open rounds a hold
reaches mid-round), and the catch-up day's owed round asks each held dose.
No 'Bakrid sale lot' reason string is ever read. Every Bakrid date comes from
the guard (bakrid_guard, the embedded calendar). The pregnancy, quiet-period
and season rules judge the new HERD lists at the snapshot and, through the
refresh, when a reason starts mid-round.

Matrix: HV-B08, HV-B09, HV-B10, HV-B13, HV-B15, HV-B40, HV-B41, HV-B42,
HV-B43.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HealthRoundExclusion
from app.services.bakrid_guard import bakrid_catch_up_day, no_vaccine_from
from app.services.dashboard import next_bakrid_date
from app.services.health import ET_FINISHER_NEXT_DUE_AUTHORITY

from . import herd_round_deferrals_helpers as hrd
from . import herd_vaccines_01_helpers as hv
from .dated_repeats_helpers import coverage, credit, deferrals, dose, goat

D = date
ET = hv.ET
PPR = hv.PPR
GOAT_POX = hv.GOAT_POX


def _bakrid(year: int, after: date | None = None) -> date:
    festival = next_bakrid_date(after or D(year, 1, 1))
    assert festival is not None and festival.year == year
    return festival


async def _owed_on(farm_id: int, day: date) -> dict[tuple[str, ...], list[int]]:
    return await hrd.owed_on(farm_id, day)


async def _sold(animal_id: int, on: date) -> None:
    await hrd.set_status(animal_id, "SOLD", on)


# ---------------------------------------------------------------------------
# HV-B08: Bakrid 2027 on the May ET round
# ---------------------------------------------------------------------------
async def test_the_2027_lot_is_held_off_the_may_round_and_asked_on_bakrid_plus_7(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B08 (R8, R9): Bakrid 17 May 2027 (hold from 19 April, catch-up
    24 May). On the 1 May ET round a lot male due ET is deferred
    BAKRID_VACCINE (festival 2027-05-17, owed from 2027-05-24), one whose
    stamped protocol ET date is 1 August is covered, an adult doe is listed,
    and a lot male sold on 20 May is deferred too; no owed round from 19 to
    23 May; on 24 May the catch-up round (festival 2027-05-17) lists the
    first male for ET only, not the sold one."""
    hrd.place_bakrid_calendar(monkeypatch)
    festival = _bakrid(2027)
    assert festival == D(2027, 5, 17)
    assert no_vaccine_from(festival) == D(2027, 4, 19)
    assert bakrid_catch_up_day(festival) == D(2027, 5, 24)
    headers, farm_id = await hv.farm(client)
    m1 = await goat(client, headers, "BK-M1", sex="M", born=D(2026, 3, 1))
    m2 = await goat(client, headers, "BK-M2", sex="M", born=D(2026, 3, 1))
    a1 = await hv.adult(client, headers, "BK-A1")
    m3 = await goat(client, headers, "BK-M3", sex="M", born=D(2026, 3, 1))
    await hv.stocked(farm_id, D(2027, 4, 1))
    for male in (m1, m3):
        await dose(farm_id, male, ET, D(2026, 5, 1))
        await dose(farm_id, male, ET, D(2026, 11, 1))
    await dose(farm_id, m2, ET, D(2026, 5, 1))
    await dose(
        farm_id,
        m2,
        ET,
        D(2027, 4, 10),
        next_due=D(2027, 8, 1),
        authority=ET_FINISHER_NEXT_DUE_AUTHORITY,
    )
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    rows = await deferrals(may)
    for male in (m1, m3):
        held = rows[(male, ET)]
        assert held.reason == "BAKRID_VACCINE"
        assert held.give_from == D(2027, 5, 24)
        assert held.detail.get("festival") == "2027-05-17"
    assert (m2, ET) in await coverage(may)
    assert a1 in await hv.listed(may) and (a1, ET) not in rows
    await _sold(m3, D(2027, 5, 20))
    for day in range(19, 24):
        await hrd.sweep(monkeypatch, farm_id, D(2027, 5, day))
        assert await _owed_on(farm_id, D(2027, 5, day)) == {}
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 24))
    owed = await hrd.owed_rounds(farm_id)
    catch_up = [task for task in owed if task.title_args.get("session") == "2027-05-24"]
    assert catch_up and all(task.title_args.get("festival") == "2027-05-17" for task in catch_up)
    assert await _owed_on(farm_id, D(2027, 5, 24)) == {(ET,): [m1]}


# ---------------------------------------------------------------------------
# HV-B09: later years, from the calendar
# ---------------------------------------------------------------------------
async def test_the_2028_lot_is_caught_up_on_12_may(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B09: Bakrid 5 May 2028 (hold from 7 April, catch-up 12 May): the
    lot male is held off the 1 May 2028 ET round and asked on 12 May for ET
    only."""
    hrd.place_bakrid_calendar(monkeypatch)
    festival = _bakrid(2028)
    catch_up = bakrid_catch_up_day(festival)
    assert (festival, catch_up) == (D(2028, 5, 5), D(2028, 5, 12))
    headers, farm_id = await hv.farm(client)
    male = await goat(client, headers, "B28-M", sex="M", born=D(2027, 2, 1))
    await hv.stocked(farm_id, D(2028, 1, 10))
    await dose(farm_id, male, ET, D(2027, 4, 1))
    await dose(farm_id, male, ET, D(2027, 4, 29))
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2028, 5, 1))
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    assert (await deferrals(may))[(male, ET)].reason == "BAKRID_VACCINE"
    await hrd.sweep(monkeypatch, farm_id, catch_up)
    assert await _owed_on(farm_id, catch_up) == {(ET,): [male]}


async def test_in_2029_the_catch_up_is_1_may_and_fmd_waits_a_week_after_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B09: Bakrid 24 April 2029 (catch-up 1 May): a lot male with no FMD
    or ET is held off the 1 March FMD round (BAKRID_FMD, owed 1 May); the
    1 May ET round lists him (the hold is over); that day's owed list does
    not ask his FMD (it waits 7 days after the ET listed for him); with ET
    recorded on 1 May the 15 May owed list asks his FMD."""
    hrd.place_bakrid_calendar(monkeypatch)
    festival = _bakrid(2029)
    assert (festival, bakrid_catch_up_day(festival)) == (D(2029, 4, 24), D(2029, 5, 1))
    headers, farm_id = await hv.farm(client)
    male = await goat(client, headers, "B29-M", sex="M", born=D(2028, 1, 1))
    await hv.stocked(farm_id, D(2029, 2, 1))
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2029, 3, 1))
    (march,) = [
        task
        for task in await hv.rounds(farm_id, hv.FMD_KEY)
        if task.title_args.get("month") == "March"
    ]
    held = (await deferrals(march))[(male, "FMD")]
    assert held.reason == "BAKRID_FMD" and held.give_from == D(2029, 5, 1)
    await hrd.sweep(monkeypatch, farm_id, D(2029, 5, 1))
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    assert male in await hv.listed(may) and (male, ET) not in await deferrals(may)
    assert male not in await hrd.listed_for(farm_id, D(2029, 5, 1), "FMD")
    await dose(farm_id, male, ET, D(2029, 5, 1))
    await credit(farm_id, [male], D(2029, 5, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2029, 5, 15))
    assert male in await hrd.listed_for(farm_id, D(2029, 5, 15), "FMD")


# ---------------------------------------------------------------------------
# HV-B10, HV-B13: pregnancy and the quiet period on the new rounds
# ---------------------------------------------------------------------------
async def test_the_may_round_keeps_does_in_their_quiet_period_off_and_owes_them(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B10 (R8, I9): a doe due 10 May 2027 and a doe that kidded 25 April
    are deferred QUIET_PERIOD on the 1 May round, never credited."""
    headers, farm_id = await hv.farm(client)
    due = await hv.adult(client, headers, "QP-DUE")
    kidded = await hv.adult(client, headers, "QP-KID")
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.service(farm_id, due, D(2026, 12, 11), expected=D(2027, 5, 10))
    record = await hrd.service(farm_id, kidded, D(2026, 11, 26), expected=D(2027, 4, 25))
    await hrd.kidded(farm_id, kidded, D(2027, 4, 25), record)
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    rows = await deferrals(may)
    for doe in (due, kidded):
        assert rows[(doe, ET)].reason == "QUIET_PERIOD"
    assert not {due, kidded} & {animal for animal, _c in await coverage(may)}


async def test_the_15_december_rounds_defer_each_pregnancy_by_the_one_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B13 (R8, I9), 15 December 2027: D1 served 20 September (day 86),
    never PPR-vaccinated: PPR listed, goat pox deferred; D2 the same with an
    adult PPR dose: PPR_POSSIBLE_PREGNANCY; D3 served 10 November:
    EARLY_PREGNANCY for PPR; D4 kidded 25 November: listed for both; D5
    kidded 5 December: QUIET_PERIOD for both. Goat pox:
    LIVE_VACCINE_POSSIBLE_PREGNANCY for D1, D2, D3. Nobody deferred is
    credited."""
    headers, farm_id = await hv.farm(client)
    d1, d2, d3, d4, d5 = [await hv.adult(client, headers, f"PG-D{n}") for n in range(1, 6)]
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.service(farm_id, d1, D(2027, 9, 20))
    await hrd.service(farm_id, d2, D(2027, 9, 20))
    await dose(farm_id, d2, PPR, D(2025, 9, 1))
    await hrd.service(farm_id, d3, D(2027, 11, 10))
    for doe, kidding in ((d4, D(2027, 11, 25)), (d5, D(2027, 12, 5))):
        record = await hrd.service(farm_id, doe, kidding - timedelta(days=150), expected=kidding)
        await hrd.kidded(farm_id, doe, kidding, record)
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (ppr,) = await hv.rounds(farm_id, hv.PPR_KEY)
    (pox,) = await hv.rounds(farm_id, hv.GOAT_POX_KEY)
    ppr_rows = await deferrals(ppr)
    pox_rows = await deferrals(pox)
    assert (d1, PPR) not in ppr_rows and d1 in await hv.listed(ppr)
    assert ppr_rows[(d2, PPR)].reason == "PPR_POSSIBLE_PREGNANCY"
    assert ppr_rows[(d3, PPR)].reason == "EARLY_PREGNANCY"
    assert (d4, PPR) not in ppr_rows and (d4, GOAT_POX) not in pox_rows
    assert ppr_rows[(d5, PPR)].reason == "QUIET_PERIOD"
    assert pox_rows[(d5, GOAT_POX)].reason == "QUIET_PERIOD"
    for doe in (d1, d2, d3):
        assert pox_rows[(doe, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    deferred = {doe for doe, _p in ppr_rows} | {doe for doe, _p in pox_rows}
    covered = {animal for animal, _c in await coverage(ppr)} | {
        animal for animal, _c in await coverage(pox)
    }
    assert not deferred & covered


async def test_a_doe_reaching_day_90_mid_round_is_deferred_by_the_refresh(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B41 (R8): D1 is at day 86 on the 15 December PPR round; the sweep
    of 19 December (day 90) writes a PPR_LATE_PREGNANCY row on the open
    round."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "MID-D1")
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.service(farm_id, doe, D(2027, 9, 20))
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (ppr,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert (doe, PPR) not in await deferrals(ppr)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 19))
    assert (await deferrals(ppr))[(doe, PPR)].reason == "PPR_LATE_PREGNANCY"


async def test_a_doe_entering_her_quiet_period_mid_may_round_is_deferred_by_the_refresh(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B41 (R8): a doe due 3 June 2027 enters her quiet period (EKD-13)
    on 21 May; the sweep that day writes a QUIET_PERIOD row on the open May
    round."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "MID-QP")
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.service(farm_id, doe, D(2027, 1, 4), expected=D(2027, 6, 3))
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    assert (doe, ET) not in await deferrals(may)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 21))
    assert (await deferrals(may))[(doe, ET)].reason == "QUIET_PERIOD"


# ---------------------------------------------------------------------------
# HV-B15: the 15 December round and the kids' second-dose round
# ---------------------------------------------------------------------------
async def test_a_kid_on_the_second_dose_round_and_the_december_round_is_asked_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B15 (R7, T32): a kid born 1 May 2027 dosed PPR and goat pox at
    4 months is on December's second-dose round and on the 15 December
    rounds; a PPR dose recorded for her credits both rounds' PPR units."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "SD-A")
    kid = await goat(client, headers, "SD-KID", sex="F", born=D(2027, 5, 1))
    await hv.stocked(farm_id, D(2027, 1, 10))
    for programme in (PPR, GOAT_POX):
        await dose(farm_id, kid, programme, D(2027, 9, 1))
    hv.no_first_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 1))
    seconds = await hv.rounds(farm_id, "young_stock_second_dose_round")
    assert seconds and kid in await hv.listed(seconds[0])
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (ppr,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert kid in await hv.listed(ppr)
    await dose(farm_id, kid, PPR, D(2027, 12, 15))
    await credit(farm_id, [kid], D(2027, 12, 15))
    assert (kid, PPR) in await coverage(ppr)
    assert (kid, PPR) in await coverage(seconds[0])


# ---------------------------------------------------------------------------
# HV-B40: December Bakrid years
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("year", "deferred"),
    [(2039, True), (2040, True), (2041, False)],
)
async def test_a_december_bakrid_holds_the_lot_off_the_15_december_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, year: int, deferred: bool
) -> None:
    """HV-B40 (R9): from the calendar, Bakrid 26 December 2039 and
    15 December 2040 hold a never-vaccinated lot male off the 15 December
    PPR and goat pox rounds and their catch-up days (2 January 2040,
    22 December 2040) list him; Bakrid 4 December 2041's hold ended on
    10 December, so the 15 December 2041 rounds list him."""
    hrd.place_bakrid_calendar(monkeypatch)
    festival = next_bakrid_date(D(year, 11, 1))
    assert festival is not None and festival.year == year
    headers, farm_id = await hv.farm(client)
    male = await goat(client, headers, f"DB-{year}", sex="M", born=festival - timedelta(days=500))
    await hv.stocked(farm_id, D(year, 1, 10))
    for programme in (PPR, GOAT_POX):
        await hv.seed_series_row(farm_id, programme, D(year - 1, 12, 15))
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(year, 12, 15))
    for key, programme in ((hv.PPR_KEY, PPR), (hv.GOAT_POX_KEY, GOAT_POX)):
        task = next(
            task for task in await hv.rounds(farm_id, key) if task.title_args.get("year") == year
        )
        rows = await deferrals(task)
        if deferred:
            assert rows[(male, programme)].reason == "BAKRID_VACCINE"
        else:
            assert male in await hv.listed(task) and (male, programme) not in rows
    if deferred:
        catch_up = bakrid_catch_up_day(festival)
        await hrd.sweep(monkeypatch, farm_id, catch_up)
        listed = await hrd.listed_for(farm_id, catch_up, PPR) | await hrd.listed_for(
            farm_id, catch_up, GOAT_POX
        )
        assert male in listed


# ---------------------------------------------------------------------------
# HV-B42, HV-B43: the dose-day guard writes rows of the one rule
# ---------------------------------------------------------------------------
async def test_a_hold_reaching_an_open_kids_round_writes_a_bakrid_row_never_an_exclusion(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B42 (R9, I18): a lot male on the 1 April 2027 booster and repeat
    round (his ET pulled forward before the hold) is not dosed; the sweep of
    19 April (the hold opens) writes a BAKRID_VACCINE row (owed 24 May) on
    that round, never an exclusion; the 1 May ET round defers him too; the
    24 May catch-up asks his ET once."""
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await hv.farm(client)
    male = await goat(client, headers, "PF-M", sex="M", born=D(2025, 10, 1))
    await hv.stocked(farm_id, D(2027, 1, 10))
    await dose(farm_id, male, ET, D(2025, 12, 1))
    await dose(farm_id, male, ET, D(2025, 12, 29), next_due=D(2027, 5, 5))
    hv.no_first_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = [
        task
        for task in await hv.rounds(farm_id, "young_stock_booster_round")
        if task.title_args.get("month") == "April" and ET in task.title_args.get("components", [])
    ]
    assert april and male in await hv.listed(april[0])
    assert (male, ET) not in await deferrals(april[0])
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 19))
    held = (await deferrals(april[0]))[(male, ET)]
    assert held.reason == "BAKRID_VACCINE" and held.give_from == D(2027, 5, 24)
    async with get_sessionmaker()() as db:
        exclusions = (
            (
                await db.execute(
                    select(HealthRoundExclusion).where(HealthRoundExclusion.animal_id == male)
                )
            )
            .scalars()
            .all()
        )
    assert list(exclusions) == []
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    (may,) = await hv.rounds(farm_id, hv.ET_KEY)
    if male in await hv.listed(may):
        assert (await deferrals(may))[(male, ET)].reason == "BAKRID_VACCINE"
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 24))
    owed = await _owed_on(farm_id, D(2027, 5, 24))
    assert sum(ids.count(male) for components, ids in owed.items() if ET in components) == 1


async def test_a_held_fmd_booster_on_a_kids_round_is_asked_on_the_catch_up_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B43 (R9; plan D6): the kids' booster round lists a lot male's FMD
    booster during the hold and the one rule writes a BAKRID_FMD row there
    (no membership hold), so the 24 May catch-up lists his FMD."""
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await hv.farm(client)
    male = await goat(client, headers, "FB-M", sex="M", born=D(2025, 11, 1))
    await hv.stocked(farm_id, D(2027, 1, 10))
    await dose(farm_id, male, "FMD", D(2027, 3, 1))
    # His ET course is on record with the vet's yearly date, so no ET list
    # holds his FMD a week (FMD_CLOSTRIDIAL_SPACING) on the catch-up day.
    await dose(farm_id, male, ET, D(2026, 12, 1))
    await dose(farm_id, male, ET, D(2026, 12, 29), next_due=D(2027, 12, 1))
    hv.no_first_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    boosters = [
        task
        for task in await hv.rounds(farm_id, "young_stock_booster_round")
        if task.title_args.get("month") == "April"
        and "FMD" in task.title_args.get("components", [])
    ]
    assert boosters and male in await hv.listed(boosters[0])
    assert (await deferrals(boosters[0]))[(male, "FMD")].reason == "BAKRID_FMD"
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 24))
    assert male in await hrd.listed_for(farm_id, D(2027, 5, 24), "FMD")
