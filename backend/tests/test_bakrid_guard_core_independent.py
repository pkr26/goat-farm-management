"""bakrid-guard-core, independent verification (round 1).

The cluster adds services/bakrid_guard.py, the one Bakrid guard of the
owner's research register (CAL-BAKRID, 18 December 2026): no vaccine in the 28
days before Bakrid, no FMD in the 60 days before it, no product whose meat
withdrawal still runs on Bakrid day (closantel 56: none from 22 March 2027),
no routine FAMACHA from 28 days before, a catch-up 7 days after it. Its lot is
the dashboard's Qurbani-age males, so the dashboard's advice query was split
into two shared clauses (bakrid_advice_males, of_qurbani_age).

These tests check the module from outside, with oracles of their own:

- the register's 2027 dates, and each goat-table withdrawal's 2027 cut-off,
  one by one as literal dates;
- every hold, swept over every day of the embedded calendar, as a window read
  straight from the calendar table (simulation/market.BAKRID_DATES_BY_YEAR),
  not through next_bakrid_date as the module does; holds nest, and a longer
  withdrawal never clears sooner;
- Bakrids that cross the new year and the year with two of them, an April
  Bakrid not in the implementer's tests (2030), a March one in a leap year
  (2032), and an empty or ended calendar;
- the lot against a Python reading of the register's cohort for every Bakrid
  from 2027 to 2032 over a seeded mixed herd (sexes, statuses, pens, kept
  sires, recorded and estimated birth dates, the age edges), the dashboard's
  advice against the same reading (the refactor changed no count), the
  recorded birth date read before the estimate, and each farm's lot and
  advice kept to that farm;
- end to end through the API: GET /api/dashboard counts the guard's lot, and
  the guard's withdrawal cut-off is the day the sale fence
  (POST /api/animals/{id}/status) starts refusing a sale on Bakrid day.
"""

import calendar
import random
from dataclasses import dataclass
from datetime import date, timedelta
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
from app.services.dashboard import bakrid_hold_advisory
from app.simulation import market
from app.utils import today

from .conftest import owner_with_farm
from .test_domain_audit_fixes import _treat
from .test_finance_extended import make_animal as make_finance_animal

# The register's values, written out (CAL-BAKRID: 28 / 60 / 28 / 7).
NO_VACCINE = 28
NO_FMD = 60
LAST_ROUTINE_SCORING = 28
CATCH_UP = 7
# The projection's default festival hold (register CAL-BAKRID E: 5 months).
FESTIVAL_HOLD_MONTHS = 5
B2027 = date(2027, 5, 17)
B2028 = date(2028, 5, 5)
# The register's goat table (CAL-BAKRID B), days of meat withdrawal.
GOAT_TABLE_WITHDRAWALS = (0, 3, 4, 14, 16, 17, 28, 42, 56, 84, 116)
SWEEP_FIRST = date(2026, 1, 1)
SWEEP_LAST = date(2051, 1, 31)


def _raw_calendar() -> list[date]:
    """The embedded Bakrid dates read straight from the calendar table (at
    call time, so a patched table is honoured)."""
    return sorted(
        date(year, month, day)
        for year, occurrences in market.BAKRID_DATES_BY_YEAR.items()
        for month, day in occurrences
    )


def _months_back(day: date, months: int) -> date:
    """``months`` calendar months before ``day``, clamped to the month's end."""
    index = day.year * 12 + (day.month - 1) - months
    year, month_index = divmod(index, 12)
    last = calendar.monthrange(year, month_index + 1)[1]
    return date(year, month_index + 1, min(day.day, last))


def _window_owner(
    day: date, opens: dict[date, date], festivals: list[date] | None = None
) -> date | None:
    """The one Bakrid whose window [opens[festival], festival + 6] holds
    ``day``, or None. Windows of two Bakrids must never overlap."""
    owners = [
        festival
        for festival in (festivals if festivals is not None else _raw_calendar())
        if opens[festival] <= day < festival + timedelta(days=CATCH_UP)
    ]
    assert len(owners) <= 1, (day, owners)
    return owners[0] if owners else None


def _withdrawal_owner(dose_day: date, withdrawal_days: int, festivals: list[date]) -> date | None:
    """The first Bakrid a dose's withdrawal reaches (withdrawal_until = dose
    day + W, held through that day by the sale fence) among those whose
    catch-up has not come by the dose day."""
    until = dose_day + timedelta(days=withdrawal_days)
    reached = [
        festival
        for festival in festivals
        if dose_day < festival + timedelta(days=CATCH_UP) and until >= festival
    ]
    return reached[0] if reached else None


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]


# ---------------------------------------------------------------------------
# The register's 2027 dates, literally
# ---------------------------------------------------------------------------
def test_the_constants_and_the_registers_2027_dates_one_by_one() -> None:
    assert BAKRID_NO_VACCINE_DAYS == NO_VACCINE
    assert BAKRID_NO_FMD_DAYS == NO_FMD
    assert BAKRID_LAST_ROUTINE_SCORING_DAYS == LAST_ROUTINE_SCORING
    assert BAKRID_CATCH_UP_DAYS == CATCH_UP
    assert date(2027, 5, 17) in _raw_calendar()
    # Today (19 December 2026) and the next weeks count against Bakrid 2027,
    # whose 5-month festival hold opened on 17 December 2026.
    assert guarded_bakrid(date(2026, 12, 19)) == B2027
    assert festival_hold_bakrid(date(2026, 12, 16)) is None
    assert festival_hold_bakrid(date(2026, 12, 17)) == B2027
    # FMD: the 1 March 2027 round doses the lot, and so does an owed-FMD
    # session on 15 March; from 18 March nothing, through the 23rd of May.
    for allowed in (date(2027, 3, 1), date(2027, 3, 15), date(2027, 3, 17)):
        assert vaccine_hold_bakrid(allowed, fmd=True) is None, allowed
    for held in (
        date(2027, 3, 18),
        date(2027, 4, 1),
        date(2027, 4, 15),
        date(2027, 5, 1),
        B2027,
        date(2027, 5, 23),
    ):
        assert vaccine_hold_bakrid(held, fmd=True) == B2027, held
    assert no_fmd_from(B2027) == date(2027, 3, 18)
    # Every other vaccine: 18 April is the last day; the 1 May ET round and
    # the 15 May session leave the lot out; the catch-up on 24 May doses it,
    # and so does the rest of the ET round (done by 31 May).
    assert vaccine_hold_bakrid(date(2027, 4, 18), fmd=False) is None
    for held in (date(2027, 4, 19), date(2027, 5, 1), date(2027, 5, 15), date(2027, 5, 23)):
        assert vaccine_hold_bakrid(held, fmd=False) == B2027, held
    for after in _days(date(2027, 5, 24), date(2027, 5, 31)):
        assert vaccine_hold_bakrid(after, fmd=False) is None, after
        assert vaccine_hold_bakrid(after, fmd=True) is None, after
        assert routine_scoring_hold_bakrid(after) is None, after
    assert no_vaccine_from(B2027) == date(2027, 4, 19)
    # Routine FAMACHA: none from 19 April.
    assert routine_scoring_hold_bakrid(date(2027, 4, 18)) is None
    assert routine_scoring_hold_bakrid(date(2027, 4, 19)) == B2027
    assert no_routine_scoring_from(B2027) == date(2027, 4, 19)
    assert bakrid_catch_up_day(B2027) == date(2027, 5, 24)
    # 2028 (5 May): the 1 March FMD round still doses the lot; the hold
    # opens on 6 March (a leap year), the 1 May ET round leaves it out.
    assert vaccine_hold_bakrid(date(2028, 3, 1), fmd=True) is None
    assert vaccine_hold_bakrid(date(2028, 3, 5), fmd=True) is None
    assert vaccine_hold_bakrid(date(2028, 3, 6), fmd=True) == B2028
    assert vaccine_hold_bakrid(date(2028, 5, 1), fmd=False) == B2028
    assert bakrid_catch_up_day(B2028) == date(2028, 5, 12)


@pytest.mark.parametrize(
    ("withdrawal_days", "first_held_dose_day"),
    [
        # closantel 56 (the register's own date: none from 22 March 2027)
        (56, date(2027, 3, 22)),
        # triclabendazole 84
        (84, date(2027, 2, 22)),
        # toltrazuril 116
        (116, date(2027, 1, 21)),
        # tylosin injection 42
        (42, date(2027, 4, 5)),
        # oxytetracycline, meloxicam, flunixin, the 28-day default
        (28, date(2027, 4, 19)),
        # moxidectin 17
        (17, date(2027, 4, 30)),
        # fenbendazole 16
        (16, date(2027, 5, 1)),
        # enrofloxacin, albendazole, oral ivermectin 14
        (14, date(2027, 5, 3)),
        # levamisole 4
        (4, date(2027, 5, 13)),
        # cypermethrin 3
        (3, date(2027, 5, 14)),
    ],
)
def test_each_goat_table_withdrawal_has_its_2027_cut_off(
    withdrawal_days: int, first_held_dose_day: date
) -> None:
    """A dose whose withdrawal_until (dose day + W) falls on Bakrid day or
    later runs into it; one the day before clears it."""
    last_clear = first_held_dose_day - timedelta(days=1)
    assert withdrawal_cutoff(B2027, withdrawal_days) == first_held_dose_day
    assert withdrawal_hold_bakrid(last_clear, withdrawal_days) is None
    assert withdrawal_hold_bakrid(first_held_dose_day, withdrawal_days) == B2027
    assert not withdrawal_runs_into_bakrid(last_clear + timedelta(days=withdrawal_days), B2027)
    assert withdrawal_runs_into_bakrid(first_held_dose_day + timedelta(days=withdrawal_days), B2027)
    # Bakrid day and the six days after it all run into it; the catch-up
    # day counts against 2028.
    for late in _days(B2027, date(2027, 5, 23)):
        assert withdrawal_hold_bakrid(late, withdrawal_days) == B2027, late
    assert withdrawal_hold_bakrid(date(2027, 5, 24), withdrawal_days) is None


# ---------------------------------------------------------------------------
# Every day of the calendar, against the raw calendar table
# ---------------------------------------------------------------------------
def test_every_hold_is_a_window_of_the_raw_calendar() -> None:
    """For every day from 1 January 2026 to 31 January 2051: each hold is
    the one Bakrid whose window [Bakrid - N, Bakrid + 6] holds the day (the
    register's N, then through Bakrid day to the day before the catch-up);
    a withdrawal is held by the first Bakrid its withdrawal_until reaches
    before that Bakrid's catch-up; the festival hold opens 5 calendar months
    before Bakrid. Windows of two Bakrids never overlap."""
    festivals = _raw_calendar()
    assert len(festivals) == 26
    vaccine_opens = {f: f - timedelta(days=NO_VACCINE) for f in festivals}
    fmd_opens = {f: f - timedelta(days=NO_FMD) for f in festivals}
    scoring_opens = {f: f - timedelta(days=LAST_ROUTINE_SCORING) for f in festivals}
    festival_opens = {f: _months_back(f, FESTIVAL_HOLD_MONTHS) for f in festivals}
    for day in _days(SWEEP_FIRST, SWEEP_LAST):
        assert vaccine_hold_bakrid(day, fmd=False) == _window_owner(
            day, vaccine_opens, festivals
        ), day
        assert vaccine_hold_bakrid(day, fmd=True) == _window_owner(day, fmd_opens, festivals), day
        assert routine_scoring_hold_bakrid(day) == _window_owner(day, scoring_opens, festivals), day
        assert festival_hold_bakrid(day) == _window_owner(day, festival_opens, festivals), day
        for withdrawal_days in GOAT_TABLE_WITHDRAWALS:
            assert withdrawal_hold_bakrid(day, withdrawal_days) == _withdrawal_owner(
                day, withdrawal_days, festivals
            ), (day, withdrawal_days)
    for festival in festivals:
        assert no_vaccine_from(festival) == vaccine_opens[festival]
        assert no_fmd_from(festival) == fmd_opens[festival]
        assert no_routine_scoring_from(festival) == scoring_opens[festival]
        assert bakrid_catch_up_day(festival) == festival + timedelta(days=CATCH_UP)
        assert guarded_bakrid(festival - timedelta(days=1)) == festival
        assert guarded_bakrid(festival + timedelta(days=CATCH_UP - 1)) == festival
        assert guarded_bakrid(festival + timedelta(days=CATCH_UP)) != festival


def test_the_holds_nest_and_a_longer_withdrawal_never_clears_sooner() -> None:
    """The FMD hold contains every other vaccine's, the routine-scoring hold
    is the vaccine hold, a 28-day withdrawal's cut-off is the vaccine hold's
    first day and a 60-day one the FMD hold's, and on any dose day a product
    with a longer withdrawal is held whenever a shorter one is, against the
    same Bakrid."""
    for festival in _raw_calendar():
        assert withdrawal_cutoff(festival, NO_VACCINE) == no_vaccine_from(festival)
        assert withdrawal_cutoff(festival, NO_FMD) == no_fmd_from(festival)
        assert withdrawal_cutoff(festival, 0) == festival
    for day in _days(date(2026, 1, 1), date(2033, 12, 31)):
        vaccine = vaccine_hold_bakrid(day, fmd=False)
        fmd = vaccine_hold_bakrid(day, fmd=True)
        if vaccine is not None:
            assert fmd == vaccine, day
        assert routine_scoring_hold_bakrid(day) == vaccine, day
        held_by: date | None = None
        for withdrawal_days in range(0, 130):
            holding = withdrawal_hold_bakrid(day, withdrawal_days)
            if held_by is not None:
                assert holding == held_by, (day, withdrawal_days)
            held_by = holding if holding is not None else held_by
        assert withdrawal_hold_bakrid(day, NO_VACCINE) == vaccine, day
        assert withdrawal_hold_bakrid(day, NO_FMD) == fmd, day


def test_bakrids_across_the_new_year_in_a_leap_february_and_in_april_2030() -> None:
    """Dates read straight from the register's day counts for Bakrids the
    implementer's tests do not spell out."""
    april_2030 = date(2030, 4, 14)
    assert april_2030 in _raw_calendar()
    assert no_fmd_from(april_2030) == date(2030, 2, 13)
    assert no_vaccine_from(april_2030) == date(2030, 3, 17)
    assert bakrid_catch_up_day(april_2030) == date(2030, 4, 21)
    # The 1 March 2030 FMD round leaves the lot out; a 12 February dose is
    # its last FMD; closantel stops on 17 February.
    assert vaccine_hold_bakrid(date(2030, 2, 12), fmd=True) is None
    assert vaccine_hold_bakrid(date(2030, 3, 1), fmd=True) == april_2030
    assert vaccine_hold_bakrid(date(2030, 3, 1), fmd=False) is None
    assert withdrawal_hold_bakrid(date(2030, 2, 16), 56) is None
    assert withdrawal_hold_bakrid(date(2030, 2, 17), 56) == april_2030
    # The 1 May 2030 round is past the catch-up: nothing held.
    assert vaccine_hold_bakrid(date(2030, 5, 1), fmd=True) is None

    # 22 March 2032, a leap year: 60 days back crosses 29 February.
    march_2032 = date(2032, 3, 22)
    assert no_fmd_from(march_2032) == date(2032, 1, 22)
    assert no_vaccine_from(march_2032) == date(2032, 2, 23)
    assert vaccine_hold_bakrid(date(2032, 2, 29), fmd=False) == march_2032
    assert vaccine_hold_bakrid(date(2032, 2, 22), fmd=False) is None
    assert vaccine_hold_bakrid(date(2032, 3, 1), fmd=True) == march_2032

    # 15 January 2038: the 15 December 2037 round is not held, a 1 January
    # 2038 round is; the FMD hold opened in November 2037.
    january_2038 = date(2038, 1, 15)
    assert vaccine_hold_bakrid(date(2037, 12, 17), fmd=False) is None
    assert vaccine_hold_bakrid(date(2037, 12, 18), fmd=False) == january_2038
    assert vaccine_hold_bakrid(date(2038, 1, 1), fmd=False) == january_2038
    assert no_fmd_from(january_2038) == date(2037, 11, 16)
    assert festival_hold_bakrid(date(2037, 8, 15)) == january_2038
    assert festival_hold_bakrid(date(2037, 8, 14)) is None

    # 2039 has two Bakrids. 5 January: the 15 December 2038 round is held
    # and the catch-up is 12 January. 26 December: the catch-up crosses into
    # 2040, so 1 January 2040 is still held and 2 January is not.
    january_2039 = date(2039, 1, 5)
    december_2039 = date(2039, 12, 26)
    assert vaccine_hold_bakrid(date(2038, 12, 15), fmd=False) == january_2039
    assert vaccine_hold_bakrid(date(2039, 1, 11), fmd=True) == january_2039
    assert vaccine_hold_bakrid(date(2039, 1, 12), fmd=True) is None
    assert guarded_bakrid(date(2039, 1, 12)) == december_2039
    assert vaccine_hold_bakrid(date(2039, 10, 26), fmd=True) is None
    assert vaccine_hold_bakrid(date(2039, 10, 27), fmd=True) == december_2039
    assert vaccine_hold_bakrid(date(2039, 11, 28), fmd=False) == december_2039
    assert vaccine_hold_bakrid(date(2040, 1, 1), fmd=False) == december_2039
    assert bakrid_catch_up_day(december_2039) == date(2040, 1, 2)
    assert vaccine_hold_bakrid(date(2040, 1, 2), fmd=True) is None
    assert guarded_bakrid(date(2040, 1, 2)) == date(2040, 12, 15)


def test_an_empty_or_ended_calendar_holds_nothing_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no next Bakrid there is nothing to guard: every helper answers
    None rather than failing, and a calendar that ends holds nothing after
    its last catch-up."""
    monkeypatch.setattr("app.simulation.market.BAKRID_DATES_BY_YEAR", {})
    for day in (date(2026, 12, 19), date(2027, 3, 18), date(2027, 5, 17)):
        assert guarded_bakrid(day) is None
        assert vaccine_hold_bakrid(day, fmd=True) is None
        assert vaccine_hold_bakrid(day, fmd=False) is None
        assert routine_scoring_hold_bakrid(day) is None
        assert withdrawal_hold_bakrid(day, 116) is None
        assert festival_hold_bakrid(day) is None
    monkeypatch.setattr("app.simulation.market.BAKRID_DATES_BY_YEAR", {2027: ((5, 17),)})
    assert vaccine_hold_bakrid(date(2027, 5, 23), fmd=True) == B2027
    assert festival_hold_bakrid(date(2027, 5, 23)) == B2027
    for day in (date(2027, 5, 24), date(2028, 3, 1), date(2030, 1, 1)):
        assert guarded_bakrid(day) is None
        assert vaccine_hold_bakrid(day, fmd=True) is None
        assert withdrawal_hold_bakrid(day, 116) is None
        assert festival_hold_bakrid(day) is None


def test_a_record_is_judged_against_every_bakrid_it_reaches() -> None:
    """withdrawal_hold_bakrid names the first Bakrid a dose reaches; a
    record's withdrawal_until is judged against any Bakrid with
    withdrawal_runs_into_bakrid, including a later one a very long
    withdrawal (the record API accepts up to 730 days) also reaches."""
    dose_day = date(2027, 4, 1)
    until = dose_day + timedelta(days=400)
    assert withdrawal_hold_bakrid(dose_day, 400) == B2027
    assert withdrawal_runs_into_bakrid(until, B2027)
    assert withdrawal_runs_into_bakrid(until, B2028)
    assert not withdrawal_runs_into_bakrid(B2028 - timedelta(days=1), B2028)
    assert withdrawal_runs_into_bakrid(B2028, B2028)
    with pytest.raises(ValueError, match="withdrawal"):
        withdrawal_cutoff(B2027, -28)
    with pytest.raises(ValueError, match="withdrawal"):
        withdrawal_hold_bakrid(B2027, -1)


# ---------------------------------------------------------------------------
# The lot (database)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _Spec:
    tag: str
    sex: str
    status: str
    bucket: str
    born: date | None
    estimated: date | None
    retain: bool


def _counted_male(spec: _Spec) -> bool:
    """The register's cohort apart from age: ACTIVE, male, a known (or
    estimated) birth date, not in BREEDING, not kept as a sire."""
    return (
        spec.status == "ACTIVE"
        and spec.sex == "M"
        and spec.bucket != "BREEDING"
        and not spec.retain
        and (spec.born or spec.estimated) is not None
    )


def _birth(spec: _Spec) -> date:
    born = spec.born or spec.estimated
    assert born is not None
    return born


def _oracle_lot(specs: list[_Spec], festival: date) -> set[str]:
    """12 to under 24 months old on Bakrid day, the recorded birth date read
    before the estimate."""
    return {
        spec.tag
        for spec in specs
        if _counted_male(spec)
        and _months_back(festival, 24) < _birth(spec) <= _months_back(festival, 12)
    }


def _oracle_too_young(specs: list[_Spec], festival: date) -> int:
    """Past the 9-month finish on Bakrid day but under 12 (the advice's
    too_young_count, unchanged by this cluster)."""
    return sum(
        1
        for spec in specs
        if _counted_male(spec)
        and _months_back(festival, 12) < _birth(spec) <= _months_back(festival, 9)
    )


LOT_FESTIVALS = (
    date(2027, 5, 17),
    date(2028, 5, 5),
    date(2029, 4, 24),
    date(2030, 4, 14),
    date(2031, 4, 3),
    date(2032, 3, 22),
)
MALE_BUCKETS = ("MALE_KIDS", "MALE_KIDS", "MALE_KIDS", "QUARANTINE", "BREEDING", "RECOVERY")
FEMALE_BUCKETS = ("FOUNDATION", "FEMALE_KIDS", "PREGNANCY_EARLY", "QUARANTINE", "BREEDING")
STATUSES = ("ACTIVE", "ACTIVE", "ACTIVE", "ACTIVE", "SOLD", "DEAD", "CULLED")


def _herd(prefix: str, seed: int, count: int) -> list[_Spec]:
    """A seeded mixed herd plus, for every Bakrid 2027-2032, ACTIVE males
    born on each age edge (recorded and estimate-only)."""
    rng = random.Random(seed)
    specs: list[_Spec] = []
    for index in range(count):
        sex = rng.choice("MMMF")
        born = date(2024, 9, 1) + timedelta(days=rng.randrange(0, 365 * 7))
        kind = rng.randrange(4)
        specs.append(
            _Spec(
                tag=f"{prefix}R{index:03d}",
                sex=sex,
                status=rng.choice(STATUSES),
                bucket=rng.choice(MALE_BUCKETS if sex == "M" else FEMALE_BUCKETS),
                born=born if kind in (0, 2) else None,
                # Both recorded and estimated, disagreeing by up to 13 months
                # either way: the recorded date must win.
                estimated=(
                    born + timedelta(days=rng.randrange(-400, 400)) if kind in (1, 2) else None
                ),
                retain=sex == "M" and rng.random() < 0.15,
            )
        )
    for festival in LOT_FESTIVALS:
        edges = {
            "12": _months_back(festival, 12),
            "12m1": _months_back(festival, 12) + timedelta(days=1),
            "24": _months_back(festival, 24),
            "24m1": _months_back(festival, 24) + timedelta(days=1),
            "9": _months_back(festival, 9),
            "9m1": _months_back(festival, 9) + timedelta(days=1),
        }
        for name, edge in edges.items():
            for dated_by in ("D", "E"):
                specs.append(
                    _Spec(
                        tag=f"{prefix}{festival.year}-{name}{dated_by}",
                        sex="M",
                        status="ACTIVE",
                        bucket="MALE_KIDS",
                        born=edge if dated_by == "D" else None,
                        estimated=edge if dated_by == "E" else None,
                        retain=False,
                    )
                )
    return specs


def _animal(farm_id: int, spec: _Spec) -> Animal:
    return Animal(
        farm_id=farm_id,
        tag_number=spec.tag,
        sex=spec.sex,
        status=spec.status,
        status_date=None if spec.status == "ACTIVE" else date(2026, 11, 1),
        source="PURCHASED",
        current_bucket=spec.bucket,
        date_of_birth=spec.born,
        estimated_dob=spec.estimated,
        retain_as_sire=spec.retain,
    )


async def _store(farm_id: int, specs: list[_Spec]) -> None:
    async with get_sessionmaker()() as db:
        db.add_all([_animal(farm_id, spec) for spec in specs])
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


def _expected_advice(specs: list[_Spec], festival: date) -> dict[str, Any] | None:
    lot = len(_oracle_lot(specs, festival))
    too_young = _oracle_too_young(specs, festival)
    if lot:
        return {
            "key": "bakrid_hold",
            "args": {
                "count": lot,
                "festival_date": festival.isoformat(),
                "min_age_months": 12,
                "too_young_count": too_young,
            },
        }
    if too_young:
        return {
            "key": "bakrid_too_young",
            "args": {
                "count": too_young,
                "festival_date": festival.isoformat(),
                "min_age_months": 12,
            },
        }
    return None


async def test_the_lot_is_the_registers_cohort_and_the_advice_counts_it_2027_to_2032(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two farms with seeded mixed herds. For every Bakrid from 2027 to 2032
    each farm's lot is exactly the register's cohort read in Python (age on
    Bakrid day, recorded birth date before the estimate, the edges), and
    the dashboard's advice, frozen 20 days before that Bakrid, counts
    exactly the lot and the too-young males of that farm only."""
    alpha = int((await owner_with_farm(client))["X-Farm-Id"])
    beta = int(
        (await owner_with_farm(client, email="beta@farm.in", farm_name="Beta Farm"))["X-Farm-Id"]
    )
    alpha_herd = _herd("A", seed=20261219, count=160)
    beta_herd = _herd("B", seed=17052027, count=60)
    await _store(alpha, alpha_herd)
    await _store(beta, beta_herd)
    seen_lots = 0
    for festival in LOT_FESTIVALS:
        for farm_id, specs in ((alpha, alpha_herd), (beta, beta_herd)):
            expected = _oracle_lot(specs, festival)
            assert await _lot(farm_id, festival) == expected, (farm_id, festival)
            seen_lots += len(expected)
            _freeze_dashboard(monkeypatch, festival - timedelta(days=20))
            assert await _advice(farm_id) == _expected_advice(specs, festival), (
                farm_id,
                festival,
            )
        # The edge males: exactly 12 months and a day short of 24 are in
        # the lot, a day short of 12 and exactly 24 are not, recorded or
        # estimated.
        lot = await _lot(alpha, festival)
        year = festival.year
        for kind in ("D", "E"):
            assert f"A{year}-12{kind}" in lot
            assert f"A{year}-24m1{kind}" in lot
            assert f"A{year}-12m1{kind}" not in lot
            assert f"A{year}-24{kind}" not in lot
            assert f"A{year}-9{kind}" not in lot
    assert seen_lots > 100


async def test_the_recorded_birth_date_is_read_before_the_estimate(
    client: httpx.AsyncClient,
) -> None:
    """A male whose recorded birth date puts him out of the 2027 lot is out
    whatever his estimate says, and the other way round."""
    farm_id = int((await owner_with_farm(client))["X-Farm-Id"])
    await _store(
        farm_id,
        [
            # Recorded 30 months old on Bakrid day; estimated 15.
            _Spec(
                "ADULT-REC",
                "M",
                "ACTIVE",
                "MALE_KIDS",
                date(2024, 11, 17),
                date(2026, 2, 17),
                False,
            ),
            # Recorded 15 months; estimated 30.
            _Spec(
                "LOT-REC", "M", "ACTIVE", "MALE_KIDS", date(2026, 2, 17), date(2024, 11, 17), False
            ),
            # Recorded 10 months; estimated 18.
            _Spec(
                "YOUNG-REC",
                "M",
                "ACTIVE",
                "MALE_KIDS",
                date(2026, 7, 17),
                date(2025, 11, 17),
                False,
            ),
            # Estimate only, 18 months.
            _Spec("LOT-EST", "M", "ACTIVE", "QUARANTINE", None, date(2025, 11, 17), False),
        ],
    )
    assert await _lot(farm_id, B2027) == {"LOT-REC", "LOT-EST"}


async def test_the_lot_follows_the_hold_until_the_catch_up_for_an_april_bakrid(
    client: httpx.AsyncClient,
) -> None:
    """24 April 2029: on 30 April (Bakrid + 6) the guard still holds the 2029
    lot; on 1 May, the catch-up and the May round's day, it counts against
    14 April 2030 and the 2030 lot."""
    farm_id = int((await owner_with_farm(client))["X-Farm-Id"])
    april_2029 = date(2029, 4, 24)
    april_2030 = date(2030, 4, 14)
    await _store(
        farm_id,
        [
            # 23 months on 24 April 2029; an adult by 14 April 2030.
            _Spec("LOT-2029", "M", "ACTIVE", "MALE_KIDS", date(2027, 5, 20), None, False),
            # 10 months on 24 April 2029; 22 months on 14 April 2030.
            _Spec("LOT-2030", "M", "ACTIVE", "MALE_KIDS", date(2028, 6, 1), None, False),
        ],
    )
    last_held = date(2029, 4, 30)
    held = vaccine_hold_bakrid(last_held, fmd=False)
    assert held == april_2029
    assert await _lot(farm_id, held) == {"LOT-2029"}
    assert vaccine_hold_bakrid(date(2029, 5, 1), fmd=True) is None
    following = guarded_bakrid(date(2029, 5, 1))
    assert following == april_2030
    assert await _lot(farm_id, following) == {"LOT-2030"}


# ---------------------------------------------------------------------------
# End to end through the API
# ---------------------------------------------------------------------------
async def test_the_dashboard_api_counts_the_guards_lot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/dashboard on the 1 March 2027 FMD round's day: the Bakrid
    advice counts exactly the males the guard's lot holds back."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    specs = _herd("D", seed=1032027, count=80)
    await _store(farm_id, specs)
    _freeze_dashboard(monkeypatch, date(2027, 3, 1))
    lot = await _lot(farm_id, B2027)
    assert lot == _oracle_lot(specs, B2027)
    assert lot
    response = await client.get("/api/dashboard", headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["advisory"] == _expected_advice(specs, B2027)
    assert response.json()["advisory"]["args"]["count"] == len(lot)


async def test_the_guards_withdrawal_cut_off_is_the_day_the_sale_fence_starts_refusing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard says a dose runs into Bakrid when its withdrawal_until falls
    on Bakrid day or later. The sale fence agrees: with Bakrid (the calendar
    corrected to a recent day, so a sale on it is not in the future) a male
    whose closantel (56 days) or zero-day record the guard clears is sold on
    Bakrid day, and one the guard holds is refused for WITHDRAWAL."""
    owner = await owner_with_farm(client)
    festival = today() - timedelta(days=3)
    monkeypatch.setattr(
        "app.simulation.market.BAKRID_DATES_BY_YEAR",
        {festival.year: ((festival.month, festival.day),)},
    )
    for withdrawal_days in (56, 0):
        cleared = festival - timedelta(days=withdrawal_days + 1)
        held = festival - timedelta(days=withdrawal_days)
        assert withdrawal_hold_bakrid(cleared, withdrawal_days) is None
        assert withdrawal_hold_bakrid(held, withdrawal_days) == festival
        for label, dose_day, expected in (("CLR", cleared, 200), ("HLD", held, 409)):
            male = await make_finance_animal(
                client,
                owner,
                tag=f"{label}-{withdrawal_days}",
                sex="M",
                date_of_birth=(festival - timedelta(days=430)).isoformat(),
                purchase_date=(festival - timedelta(days=200)).isoformat(),
            )
            until = dose_day + timedelta(days=withdrawal_days)
            await _treat(client, owner, int(male["id"]), dose_day, until)
            assert withdrawal_runs_into_bakrid(until, festival) is (expected == 409)
            sold = await client.post(
                f"/api/animals/{male['id']}/status",
                json={"new_status": "SOLD", "date": festival.isoformat(), "sale_price": 9000},
                headers=owner,
            )
            assert sold.status_code == expected, (label, withdrawal_days, sold.text)
            if expected == 409:
                assert sold.json()["reason"] == "WITHDRAWAL"
                assert sold.json()["params"] == {"until": festival.isoformat()}
