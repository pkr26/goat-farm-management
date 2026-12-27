"""bakrid-guard-core: the one Bakrid guard module (register CAL-BAKRID).

The owner's research register of 18 December 2026 decided one guard for the
males sold for Bakrid: no vaccine in the 28 days before Bakrid and no FMD in
the 60 days before it, no product whose meat withdrawal still runs on Bakrid
day (closantel's 56 days: none from 22 March 2027), no routine FAMACHA in the
28 days before it, and a catch-up 7 days after it. The lot is the dashboard's
Qurbani-age males: ACTIVE, male, date of birth known, not in BREEDING, not
kept as a sire, 12 to under 24 months old on Bakrid day.

services/bakrid_guard.py holds those rules for the rounds, duties and records
later clusters build on it; nothing reads it yet. These tests pin:

- the register's dates for Bakrid 2027 (17 May): FMD only in the 1 March
  round (none from 18 March), no closantel from 22 March, no vaccine and no
  routine FAMACHA from 19 April, catch-up 24 May;
- April Bakrids (24 April 2029, 3 April 2031), when the 1 March FMD round
  falls inside the 60 days and the 2029 catch-up is the 1 May round's day;
- that a hold, once open, lasts until the catch-up day, Bakrid day and the
  six days after it included, and that every day of the embedded calendar
  is counted against exactly one Bakrid;
- that every date follows the embedded calendar (no year list);
- that the lot is the one the dashboard's Bakrid advice counts, read from one
  definition, and stays the past Bakrid's lot until its catch-up.
"""

import ast
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, Farm
from app.services.bakrid_guard import (
    BAKRID_CATCH_UP_DAYS,
    BAKRID_LAST_ROUTINE_SCORING_DAYS,
    BAKRID_NO_FMD_DAYS,
    BAKRID_NO_VACCINE_DAYS,
    bakrid_catch_up_day,
    festival_hold_bakrid,
    guarded_bakrid,
    no_fmd_from,
    no_routine_scoring_from,
    no_vaccine_from,
    qurbani_cohort,
    routine_scoring_hold_bakrid,
    vaccine_hold_bakrid,
    withdrawal_cutoff,
    withdrawal_hold_bakrid,
    withdrawal_runs_into_bakrid,
)
from app.services.dashboard import (
    bakrid_advice_festival,
    bakrid_hold_advisory,
    next_bakrid_date,
)
from app.simulation.market import bakrid_occurrences
from app.utils import add_months

from .conftest import owner_with_farm

BAKRID_2027 = date(2027, 5, 17)
BAKRID_2028 = date(2028, 5, 5)
BAKRID_2029 = date(2029, 4, 24)
BAKRID_2031 = date(2031, 4, 3)
# The goat reference table's closantel withdrawal (register CAL-BAKRID B).
CLOSANTEL_MEAT_WITHDRAWAL_DAYS = 56
APP = Path(__file__).resolve().parents[1] / "app"
GUARD_MODULE = "backend/app/services/bakrid_guard.py"


def days(first: date, last: date) -> list[date]:
    """Every day from ``first`` to ``last``, both included."""
    return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]


# ---------------------------------------------------------------------------
# The register's values and dates
# ---------------------------------------------------------------------------
def test_the_guard_constants_are_the_registers() -> None:
    """Register CAL-BAKRID: BAKRID_NO_VACCINE_DAYS / _NO_FMD_DAYS /
    _LAST_ROUTINE_SCORING_DAYS / _CATCH_UP_DAYS: none -> 28 / 60 / 28 / 7."""
    assert (
        BAKRID_NO_VACCINE_DAYS,
        BAKRID_NO_FMD_DAYS,
        BAKRID_LAST_ROUTINE_SCORING_DAYS,
        BAKRID_CATCH_UP_DAYS,
    ) == (28, 60, 28, 7)
    for value in (
        BAKRID_NO_VACCINE_DAYS,
        BAKRID_NO_FMD_DAYS,
        BAKRID_LAST_ROUTINE_SCORING_DAYS,
        BAKRID_CATCH_UP_DAYS,
    ):
        assert type(value) is int


def test_bakrid_2027_gives_the_registers_dates() -> None:
    """The register's local fit for the 2027 Bakrid lot (17 May 2027): FMD
    only in the 1 March round (none from 18 March); no closantel from 22
    March; no vaccine and no routine FAMACHA from 19 April; catch-up 24 May.
    Its first-affected dates are the same four: 1 Mar, 22 Mar, 19 Apr and
    24 May 2027."""
    assert next_bakrid_date(date(2026, 12, 18)) == BAKRID_2027
    assert guarded_bakrid(date(2026, 12, 18)) == BAKRID_2027
    assert no_fmd_from(BAKRID_2027) == date(2027, 3, 18)
    assert withdrawal_cutoff(BAKRID_2027, CLOSANTEL_MEAT_WITHDRAWAL_DAYS) == date(2027, 3, 22)
    assert no_vaccine_from(BAKRID_2027) == date(2027, 4, 19)
    assert no_routine_scoring_from(BAKRID_2027) == date(2027, 4, 19)
    assert bakrid_catch_up_day(BAKRID_2027) == date(2027, 5, 24)


def test_2027_fmd_only_in_the_1_march_round() -> None:
    """The 1 March 2027 FMD round doses the lot; from 18 March nothing may,
    until the catch-up on 24 May. Every other vaccine is still allowed on 18
    March."""
    assert vaccine_hold_bakrid(date(2027, 3, 1), fmd=True) is None
    assert vaccine_hold_bakrid(date(2027, 3, 15), fmd=True) is None
    assert vaccine_hold_bakrid(date(2027, 3, 17), fmd=True) is None
    assert vaccine_hold_bakrid(date(2027, 3, 18), fmd=True) == BAKRID_2027
    assert vaccine_hold_bakrid(date(2027, 3, 18), fmd=False) is None
    for day in days(date(2027, 2, 1), date(2027, 6, 30)):
        held = date(2027, 3, 18) <= day < date(2027, 5, 24)
        assert (vaccine_hold_bakrid(day, fmd=True) == BAKRID_2027) is held, day
        assert (vaccine_hold_bakrid(day, fmd=True) is None) is not held, day


def test_2027_no_vaccine_and_no_routine_famacha_from_19_april_until_the_catch_up() -> None:
    """From 19 April 2027 no vaccine and no routine FAMACHA for the lot: the
    1 May ET round and the 15 May session both fall inside. The hold runs
    through Bakrid day and the six days after it; the catch-up on 24 May is
    the first day without it, and from that day the next Bakrid (5 May 2028)
    is the one the guard counts against."""
    for day in days(date(2027, 3, 1), date(2027, 6, 30)):
        held = date(2027, 4, 19) <= day < date(2027, 5, 24)
        expected = BAKRID_2027 if held else None
        assert vaccine_hold_bakrid(day, fmd=False) == expected, day
        assert routine_scoring_hold_bakrid(day) == expected, day
    for round_day in (date(2027, 5, 1), date(2027, 5, 15), BAKRID_2027, date(2027, 5, 23)):
        assert vaccine_hold_bakrid(round_day, fmd=False) == BAKRID_2027, round_day
    assert guarded_bakrid(date(2027, 5, 23)) == BAKRID_2027
    assert guarded_bakrid(date(2027, 5, 24)) == BAKRID_2028
    assert vaccine_hold_bakrid(date(2027, 5, 24), fmd=True) is None


def test_2027_closantel_is_refused_from_22_march() -> None:
    """No product whose meat withdrawal still runs on Bakrid day. A dose's
    withdrawal_until is the last dose day + W, and the sale fence holds the
    animal through that day, so closantel (56 days) on 21 March 2027 ends on
    16 May and he can go on Bakrid day; on 22 March it ends on Bakrid day
    itself and he cannot."""
    last_clear = date(2027, 3, 21)
    first_held = date(2027, 3, 22)
    assert withdrawal_hold_bakrid(last_clear, CLOSANTEL_MEAT_WITHDRAWAL_DAYS) is None
    assert withdrawal_hold_bakrid(first_held, CLOSANTEL_MEAT_WITHDRAWAL_DAYS) == BAKRID_2027
    in_may = date(2027, 5, 1)
    assert withdrawal_hold_bakrid(in_may, CLOSANTEL_MEAT_WITHDRAWAL_DAYS) == BAKRID_2027
    until = timedelta(days=CLOSANTEL_MEAT_WITHDRAWAL_DAYS)
    assert last_clear + until == date(2027, 5, 16)
    assert not withdrawal_runs_into_bakrid(last_clear + until, BAKRID_2027)
    assert first_held + until == BAKRID_2027
    assert withdrawal_runs_into_bakrid(first_held + until, BAKRID_2027)
    # The register's 28-day default (and oxytetracycline, meloxicam,
    # flunixin): the same cut-off as the vaccines, 19 April.
    assert withdrawal_cutoff(BAKRID_2027, 28) == no_vaccine_from(BAKRID_2027)
    assert withdrawal_hold_bakrid(date(2027, 4, 18), 28) is None
    assert withdrawal_hold_bakrid(date(2027, 4, 19), 28) == BAKRID_2027
    # A 0-day withdrawal recorded as withdrawal_until = the dose day holds
    # the animal through that day, so given on Bakrid day it runs into it.
    assert withdrawal_hold_bakrid(date(2027, 5, 16), 0) is None
    assert withdrawal_hold_bakrid(BAKRID_2027, 0) == BAKRID_2027
    # A long withdrawal counts against the first Bakrid it reaches.
    assert withdrawal_hold_bakrid(date(2027, 1, 1), 116) is None
    assert withdrawal_hold_bakrid(date(2027, 1, 21), 116) == BAKRID_2027
    with pytest.raises(ValueError, match="withdrawal"):
        withdrawal_cutoff(BAKRID_2027, -1)
    with pytest.raises(ValueError, match="withdrawal"):
        withdrawal_hold_bakrid(date(2027, 3, 1), -1)


def test_an_april_bakrid_holds_the_1_march_fmd_round() -> None:
    """From 2029 Bakrid falls in April. On 24 April 2029 the FMD hold opens
    on 23 February, so the 1 March 2029 FMD round leaves the lot out; the
    vaccine hold opens on 27 March and the catch-up is 1 May, the day of the
    May ET round, which the hold no longer reaches. Closantel stops on 27
    February."""
    assert next_bakrid_date(date(2029, 3, 1)) == BAKRID_2029
    assert no_fmd_from(BAKRID_2029) == date(2029, 2, 23)
    assert no_vaccine_from(BAKRID_2029) == date(2029, 3, 27)
    assert no_routine_scoring_from(BAKRID_2029) == date(2029, 3, 27)
    assert bakrid_catch_up_day(BAKRID_2029) == date(2029, 5, 1)
    assert withdrawal_cutoff(BAKRID_2029, CLOSANTEL_MEAT_WITHDRAWAL_DAYS) == date(2029, 2, 27)
    assert vaccine_hold_bakrid(date(2029, 2, 22), fmd=True) is None
    assert vaccine_hold_bakrid(date(2029, 2, 23), fmd=True) == BAKRID_2029
    assert vaccine_hold_bakrid(date(2029, 3, 1), fmd=True) == BAKRID_2029
    assert vaccine_hold_bakrid(date(2029, 3, 1), fmd=False) is None
    assert vaccine_hold_bakrid(date(2029, 3, 26), fmd=False) is None
    assert vaccine_hold_bakrid(date(2029, 3, 27), fmd=False) == BAKRID_2029
    assert vaccine_hold_bakrid(date(2029, 4, 30), fmd=True) == BAKRID_2029
    assert vaccine_hold_bakrid(date(2029, 5, 1), fmd=False) is None
    assert vaccine_hold_bakrid(date(2029, 5, 1), fmd=True) is None
    assert guarded_bakrid(date(2029, 5, 1)) == date(2030, 4, 14)


def test_an_early_april_bakrid_opens_its_fmd_hold_in_february() -> None:
    """3 April 2031: the FMD hold opens on 2 February, so a 1 February dose
    is the lot's last FMD and the 1 March round leaves it out; every other
    vaccine stops on 6 March and the catch-up is 10 April."""
    assert next_bakrid_date(date(2031, 1, 1)) == BAKRID_2031
    assert no_fmd_from(BAKRID_2031) == date(2031, 2, 2)
    assert no_vaccine_from(BAKRID_2031) == date(2031, 3, 6)
    assert bakrid_catch_up_day(BAKRID_2031) == date(2031, 4, 10)
    assert vaccine_hold_bakrid(date(2031, 2, 1), fmd=True) is None
    assert vaccine_hold_bakrid(date(2031, 3, 1), fmd=True) == BAKRID_2031
    assert vaccine_hold_bakrid(date(2031, 3, 1), fmd=False) is None
    assert vaccine_hold_bakrid(date(2031, 4, 9), fmd=False) == BAKRID_2031
    assert vaccine_hold_bakrid(date(2031, 4, 10), fmd=False) is None


# ---------------------------------------------------------------------------
# The calendar
# ---------------------------------------------------------------------------
def test_every_day_of_the_calendar_is_counted_against_one_bakrid() -> None:
    """Every day from mid-2025 to past the calendar's last Bakrid (the two
    2039 festivals included). The guard counts a day against the first
    Bakrid on or after the day six days before it, so Bakrid day and the six
    days after it still belong to that Bakrid and the catch-up day belongs
    to the next. Each hold opens its number of days before Bakrid and runs
    to the day before the catch-up, with no gap and no overlap."""
    occurrences = [occurrence.observed_on for occurrence in bakrid_occurrences()]
    held: dict[str, dict[date, int]] = {"vaccine": {}, "fmd": {}, "scoring": {}}
    day = date(2025, 6, 1)
    while day <= date(2050, 9, 30):
        festival = guarded_bakrid(day)
        assert festival == next_bakrid_date(day - timedelta(days=BAKRID_CATCH_UP_DAYS)), day
        if festival is None:
            assert day >= bakrid_catch_up_day(occurrences[-1]), day
        else:
            assert festival in occurrences, day
            assert day < bakrid_catch_up_day(festival), day
            earlier = [past for past in occurrences if past < festival]
            if earlier:
                assert day >= bakrid_catch_up_day(earlier[-1]), day
        for name, holding, opens in (
            ("vaccine", vaccine_hold_bakrid(day, fmd=False), no_vaccine_from),
            ("fmd", vaccine_hold_bakrid(day, fmd=True), no_fmd_from),
            ("scoring", routine_scoring_hold_bakrid(day), no_routine_scoring_from),
        ):
            inside = festival is not None and opens(festival) <= day
            assert holding == (festival if inside else None), (name, day)
            if holding is not None:
                held[name][holding] = held[name].get(holding, 0) + 1
        day += timedelta(days=1)
    assert len(occurrences) == 26
    for name, length in (
        ("vaccine", BAKRID_NO_VACCINE_DAYS),
        ("fmd", BAKRID_NO_FMD_DAYS),
        ("scoring", BAKRID_LAST_ROUTINE_SCORING_DAYS),
    ):
        assert held[name] == dict.fromkeys(occurrences, length + BAKRID_CATCH_UP_DAYS), name
    assert guarded_bakrid(date(2050, 9, 3)) == occurrences[-1]
    assert guarded_bakrid(date(2050, 9, 4)) is None
    assert vaccine_hold_bakrid(date(2050, 9, 4), fmd=True) is None


def test_the_festival_hold_is_the_dashboards_advice_window_until_the_catch_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lot of a Bakrid within the 5-month festival hold (register
    CAL-BAKRID E: such males are dosed under this guard, not left out as
    market-ready). The hold opens with the dashboard's Bakrid advice, 5
    calendar months before Bakrid, and, like every hold here, runs to the
    day before the catch-up: on Bakrid day and the six days after it the
    advice has moved on and the guard has not."""
    assert festival_hold_bakrid(date(2026, 12, 16)) is None
    assert festival_hold_bakrid(date(2026, 12, 17)) == BAKRID_2027
    assert festival_hold_bakrid(date(2027, 3, 1)) == BAKRID_2027
    assert festival_hold_bakrid(date(2027, 5, 23)) == BAKRID_2027
    assert festival_hold_bakrid(date(2027, 5, 24)) is None
    day = date(2025, 6, 1)
    while day <= date(2050, 9, 30):
        advice = bakrid_advice_festival(day)
        holding = festival_hold_bakrid(day)
        if advice is not None:
            assert holding == advice, day
        elif holding is not None:
            assert holding <= day < bakrid_catch_up_day(holding), day
        else:
            festival = guarded_bakrid(day)
            assert festival is None or day < add_months(festival, -5), day
        day += timedelta(days=1)
    # One window: the hold reads the dashboard's advice window when called.
    monkeypatch.setattr("app.services.dashboard.DEFAULT_FESTIVAL_HOLD_MONTHS", 6)
    assert festival_hold_bakrid(date(2026, 11, 16)) is None
    assert festival_hold_bakrid(date(2026, 11, 17)) == BAKRID_2027


def test_every_date_follows_the_embedded_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard keeps no year list: Bakrid moves about 11 days earlier
    each year, and a calendar correction (the owner confirms the local
    date) moves every hold with it."""
    monkeypatch.setattr(
        "app.simulation.market.BAKRID_DATES_BY_YEAR",
        {2027: ((6, 10),), 2028: ((5, 30),)},
    )
    corrected = date(2027, 6, 10)
    assert next_bakrid_date(date(2027, 5, 1)) == corrected
    assert guarded_bakrid(date(2027, 5, 1)) == corrected
    assert vaccine_hold_bakrid(date(2027, 5, 12), fmd=False) is None
    assert vaccine_hold_bakrid(date(2027, 5, 13), fmd=False) == corrected
    assert vaccine_hold_bakrid(date(2027, 4, 11), fmd=True) == corrected
    assert vaccine_hold_bakrid(date(2027, 4, 10), fmd=True) is None
    assert vaccine_hold_bakrid(date(2027, 6, 16), fmd=True) == corrected
    assert guarded_bakrid(date(2027, 6, 17)) == date(2028, 5, 30)
    assert guarded_bakrid(date(2028, 6, 6)) is None


# ---------------------------------------------------------------------------
# The lot: the dashboard's Qurbani-age males
# ---------------------------------------------------------------------------
def _male(farm_id: int, tag: str, born: date | None, **fields: Any) -> Animal:
    values: dict[str, Any] = {
        "farm_id": farm_id,
        "tag_number": tag,
        "sex": "M",
        "status": "ACTIVE",
        "source": "PURCHASED",
        "current_bucket": "MALE_KIDS",
        "date_of_birth": born,
    }
    values.update(fields)
    return Animal(**values)


async def _store(rows: list[Animal]) -> None:
    async with get_sessionmaker()() as db:
        db.add_all(rows)
        await db.commit()


async def _lot(farm_id: int, festival: date) -> set[str]:
    async with get_sessionmaker()() as db:
        return set(
            await db.scalars(
                select(Animal.tag_number).where(Animal.farm_id == farm_id, qurbani_cohort(festival))
            )
        )


async def _advice(farm_id: int) -> dict[str, Any] | None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await bakrid_hold_advisory(db, farm)


def _freeze_dashboard(monkeypatch: pytest.MonkeyPatch, frozen: date) -> None:
    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setattr("app.services.dashboard.today", frozen_today)


def _planning_02_herd(farm_id: int) -> list[Animal]:
    """planning-02's herd for Bakrid 2027, plus a male whose age is known
    only as an estimate."""
    return [
        # Exactly 12 months on 17 May 2027: completed a year, in the lot.
        _male(farm_id, "Q-EDGE", date(2026, 5, 17)),
        # A day short of 24 months on the day: still in the lot.
        _male(farm_id, "Q-OLD", date(2025, 5, 18)),
        # In quarantine today: bought for the festival, in the lot.
        _male(farm_id, "Q-QUAR", date(2026, 2, 1), current_bucket="QUARANTINE"),
        # Only an estimated date of birth: the dashboard counts it.
        _male(farm_id, "Q-EST", None, estimated_dob=date(2026, 1, 15)),
        # Exactly 24 months: an adult.
        _male(farm_id, "A-24", date(2025, 5, 17)),
        # A day short of 12 months: too young for Qurbani.
        _male(farm_id, "Y-EDGE", date(2026, 5, 18)),
        # Exactly 9 months: finished, still too young.
        _male(farm_id, "Y-FIN", date(2026, 8, 17)),
        _male(farm_id, "KID", date(2026, 8, 18)),
        # Sires: the BREEDING pen, and a male kept for breeding.
        _male(farm_id, "SIRE-PEN", date(2026, 1, 1), current_bucket="BREEDING"),
        _male(farm_id, "KEPT", date(2026, 1, 1), retain_as_sire=True),
        _male(farm_id, "DOE", date(2026, 1, 1), sex="F", current_bucket="FOUNDATION"),
        _male(farm_id, "SOLD", date(2026, 1, 1), status="SOLD", status_date=date(2027, 2, 1)),
        _male(farm_id, "NO-DOB", None),
    ]


async def test_the_lot_is_the_males_the_dashboard_counts_as_of_qurbani_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The register's cohort: ACTIVE, male, date of birth known (or
    estimated), not in BREEDING, not kept as a sire, 12 to under 24 months
    on Bakrid day: exactly the males the dashboard's advice counts as of
    Qurbani age on the 1 March 2027 FMD round's day."""
    _freeze_dashboard(monkeypatch, date(2027, 3, 1))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(_planning_02_herd(farm_id))
    lot = await _lot(farm_id, BAKRID_2027)
    assert lot == {"Q-EDGE", "Q-OLD", "Q-QUAR", "Q-EST"}
    assert await _advice(farm_id) == {
        "key": "bakrid_hold",
        "args": {
            "count": len(lot),
            "festival_date": BAKRID_2027.isoformat(),
            "min_age_months": 12,
            "too_young_count": 2,
        },
    }


async def test_the_lot_and_the_advice_read_one_age_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard keeps no copy of the age band: the dashboard's rule is read
    when the lot is asked for, so a change to it moves the advice and the
    lot together."""
    _freeze_dashboard(monkeypatch, date(2027, 3, 1))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(_planning_02_herd(farm_id))
    monkeypatch.setattr("app.services.dashboard.BAKRID_ADVICE_MAX_AGE_MONTHS", 18)
    lot = await _lot(farm_id, BAKRID_2027)
    assert lot == {"Q-EDGE", "Q-QUAR", "Q-EST"}
    advice = await _advice(farm_id)
    assert advice is not None and advice["args"]["count"] == len(lot)
    monkeypatch.setattr("app.services.dashboard.QURBANI_MIN_AGE_MONTHS", 13)
    lot = await _lot(farm_id, BAKRID_2027)
    assert lot == {"Q-QUAR", "Q-EST"}
    advice = await _advice(farm_id)
    assert advice is not None and advice["args"]["count"] == len(lot)


async def test_until_the_catch_up_the_lot_is_the_past_bakrids(
    client: httpx.AsyncClient,
) -> None:
    """On 20 May 2027, three days after Bakrid, the guard still holds the
    2027 lot: a male 23 months old on 17 May 2027 is in it, and a male who
    was 11 then (and will be 23 on 5 May 2028) is not. On the catch-up day,
    24 May, the guard counts against 2028 and the two swap."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await _store(
        [
            _male(farm_id, "LOT-2027", date(2025, 5, 20)),
            _male(farm_id, "LOT-2028", date(2026, 6, 1)),
        ]
    )
    during = date(2027, 5, 20)
    festival = vaccine_hold_bakrid(during, fmd=False)
    assert festival is not None
    assert festival == BAKRID_2027 == guarded_bakrid(during)
    assert await _lot(farm_id, festival) == {"LOT-2027"}
    catch_up = bakrid_catch_up_day(BAKRID_2027)
    assert vaccine_hold_bakrid(catch_up, fmd=True) is None
    following = guarded_bakrid(catch_up)
    assert following is not None
    assert following == BAKRID_2028
    assert await _lot(farm_id, following) == {"LOT-2028"}


# ---------------------------------------------------------------------------
# The sign-off page
# ---------------------------------------------------------------------------
def _modules_reading_the_guard() -> list[str]:
    """The app modules that import services/bakrid_guard.py."""
    readers: set[str] = set()
    for path in sorted(APP.rglob("*.py")):
        if path.name == "bakrid_guard.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = {alias.name for alias in node.names}
                if (node.module or "").endswith("bakrid_guard") or "bakrid_guard" in names:
                    readers.add(str(path.relative_to(APP)))
            elif isinstance(node, ast.Import):
                if any(alias.name.endswith("bakrid_guard") for alias in node.names):
                    readers.add(str(path.relative_to(APP)))
    return sorted(readers)


def test_the_signoff_page_states_the_module_and_marks_it_built() -> None:
    """docs/clinical-signoff.md, CAL-BAKRID: the Answer marks the module and
    its constants built by bakrid-guard-core (the other building clusters
    still build the rounds, records and sale paths that use it); Current
    behaviour names the module, says nothing reads it while that is true,
    and states the cautious reading of how long a hold lasts; the checked
    constants table states the four constants, which
    test_clinical_signoff_doc compares with the code."""
    from .test_clinical_signoff_doc import checked_rows, further_sections, squash

    section = further_sections()["CAL-BAKRID"]
    current = squash(section.split("**Current behaviour.**", 1)[1].split("**Answer.**", 1)[0])
    answer = squash(section.split("**Answer.**", 1)[1])
    assert f"`{GUARD_MODULE}`" in current, current
    assert "lasts through Bakrid day and the six days after it, to the catch-up day" in current
    says_unread = "one module that nothing reads yet" in current
    assert says_unread == (_modules_reading_the_guard() == []), _modules_reading_the_guard()
    assert "the guard module and its constants built by bakrid-guard-core." in answer, answer
    # medicine-register is the guard's first reader and marks its part built
    # (deliberate: the server-filled withdrawal, the refused drugs and the
    # Bakrid lot's withdrawal caution), placed before bakrid-guard-core's.
    assert "built by medicine-register; the guard module" in answer, answer
    # herd-round-deferrals-and-spacing re-baseline (R17): it marks built only
    # the holds on every vaccine list and the catch-up owed round.
    assert (
        "The holds on every vaccine list (no FMD for 60 days and no vaccine for 28 days before "
        "Bakrid for the lot) and the owed round on the day after the holds end built by "
        "herd-round-deferrals-and-spacing."
    ) in answer, answer
    # dated-repeats-and-young-stock-guards re-baseline: it marks built the
    # Qurbani lot's ET pulled forward and the second dose's Bakrid exemption.
    assert (
        "The Qurbani lot's ET pulled forward into the last kids' round before the 28 day hold, "
        "and the kids' second dose for a male ready for market only while he is held for "
        "Bakrid, built by dated-repeats-and-young-stock-guards."
    ) in answer, answer
    # herd-vaccines-01-cadence re-baseline: that cluster has now built its
    # part (the May, 15 December and first rounds' lot males held by the one
    # rule and asked on Bakrid + 7), and says so.
    assert "built by herd-vaccines-01-cadence" in answer
    stated = {row[0]: (row[1], row[2]) for row in checked_rows("constants")}
    for name, value in (
        ("BAKRID_NO_VACCINE_DAYS", BAKRID_NO_VACCINE_DAYS),
        ("BAKRID_NO_FMD_DAYS", BAKRID_NO_FMD_DAYS),
        ("BAKRID_LAST_ROUTINE_SCORING_DAYS", BAKRID_LAST_ROUTINE_SCORING_DAYS),
        ("BAKRID_CATCH_UP_DAYS", BAKRID_CATCH_UP_DAYS),
    ):
        assert stated[name] == (str(value), GUARD_MODULE), name
