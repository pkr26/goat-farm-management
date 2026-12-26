"""One Bakrid guard (register CAL-BAKRID, decided 18 December 2026).

The males sold for Bakrid (Eid al-Adha) are slaughtered for it, so the
owner's research register keeps four things away from them before the day:

- no vaccine in the ``BAKRID_NO_VACCINE_DAYS`` (28) days before Bakrid, the
  no-handling weeks before a Qurbani sale;
- no FMD in the ``BAKRID_NO_FMD_DAYS`` (60) days before it: the oil FMD
  vaccine leaves a carcass blemish unless given at least two months before
  slaughter (the IIL Raksha-Ovac leaflet). For this lot the rule is a hard
  exclusion, because Qurbani buyers inspect the live animal;
- no product whose meat withdrawal still runs on Bakrid day. Closantel's 56
  days stop it from 22 March for Bakrid on 17 May 2027, so there is no
  closantel constant of its own: the withdrawal helpers below give every
  product's cut-off from its withdrawal days (the medicine table itself is
  medicine-register's);
- no routine FAMACHA scoring in the ``BAKRID_LAST_ROUTINE_SCORING_DAYS`` (28)
  days before it. A male scoring 4-5, with bottle jaw or a body condition
  below 2 is still treated; if the drug's withdrawal passes Bakrid he leaves
  the lot. Treatment is never withheld.

What the guard held back is given at a catch-up ``BAKRID_CATCH_UP_DAYS`` (7)
days after Bakrid to the males still on the farm.

The lot (``qurbani_cohort``) is the males the dashboard's Bakrid advice
counts as of Qurbani age: ACTIVE, male, date of birth known (or estimated),
not in BREEDING, not kept as a sire, 12 to under 24 months old on Bakrid day.
It is built from the dashboard's own clauses (``bakrid_advice_males`` and
``of_qurbani_age`` in services/dashboard.py), so the advice and the guard
cannot drift.

Every date is counted from ``next_bakrid_date`` (services/dashboard.py, the
embedded India calendar in simulation/market.py), never from a list of years:
Bakrid moves about 11 days earlier each year and falls in April from 2029,
when the 1 March FMD round lands inside the 60 days. A "from" date below is
the first day a rule holds: Bakrid day less its days (so "the 28 days before
Bakrid" are Bakrid - 28 to Bakrid - 1). The guard adds no margin for the
moon sighting: the register's dates are the calendar's. The owner confirms
the local date each year (one of the register's owner actions); a different
date is a correction to the embedded calendar, which moves every hold here.

Where the register is silent this module takes its most cautious reading: a
hold, once open, lasts through Bakrid day and the six days after it, up to
the catch-up day, and until then the lot is that Bakrid's (``guarded_bakrid``).
The sacrifice is offered over the festival's days, not on Bakrid day alone,
and the register puts the catch-up, not the end of the hold, a week after it.

The medicine register (services/medicines, medicine-register) is its first
reader: a record whose withdrawal still runs on the guarded Bakrid day is
cautioned for a male of the lot (BAKRID_WITHDRAWAL), whatever names that
row's hold, judged from its first dose day (the lot clause's own day) against
every Bakrid the hold reaches, and once he is dosed he leaves the lot:
``qurbani_cohort`` and the dashboard's Qurbani count share one withdrawal
clause (``withdrawal_clear_on``). Treatment is never withheld.

Since herd-round-deferrals-and-spacing every vaccine list reads it through
the one deferral rule (services/vaccine_deferrals: BAKRID_FMD and
BAKRID_VACCINE): the herd rounds, the kids' and booster rounds, the owed-dose
rounds, a purchase batch's protocol duties, a goat's own vaccine duty and a
one-goat or pen record leave a male of the lot out of FMD from
``vaccine_hold_bakrid``'s 60 days and of every other vaccine from its 28
days, and his doses are owed on ``bakrid_catch_up_day``, when the sweep's
owed-dose round of that day asks them (services/cadence). The routine-FAMACHA
hold (no routine scoring from Bakrid - 28 to the catch-up) belongs to
tst-scores. All dates are the farm's business dates, which callers supply.

dated-repeats-and-young-stock-guards reads it directly in three places: the
kids' ET booster and repeat round pulls a lot male's ET forward into the last
round whose week is clear of the 28-day hold (services/young_stock
``et_pull_forward``, over ``vaccine_hold_bakrid``, ``bakrid_catch_up_day`` and
``qurbani_cohort``); the kids' second-dose round leaves out a male ready for
market unless he is in the lot the festival hold keeps (``festival_hold_bakrid``);
and the whole-herd FMD credit keeps hfu-08's reach floor for a lot male whose
FMD date falls inside his Bakrid's FMD hold (services/health_rounds
``fmd_hold_festivals``), so the last herd FMD round before the hold gives it.

Its repair 1 (owner research item R37, building R2) keeps the lot's last FMD
dose before the 60-day hold, through two more readers: the one deferral rule
turns the FMD-clostridial order round for a lot male in the week before the
hold (services/vaccine_deferrals ``lot_festival`` and ``fmd_first_from``, over
``festival_hold_bakrid`` and ``no_fmd_from``), and the cadence lists his owed
FMD on each day after the last regular FMD session before the hold
(services/cadence ``_pre_hold_fmd_festival``, over ``guarded_bakrid`` and
``no_fmd_from``).
"""

from collections.abc import Callable
from datetime import date, timedelta

from sqlalchemy import ColumnElement, and_

from .dashboard import (
    bakrid_advice_festival,
    bakrid_advice_males,
    next_bakrid_date,
    of_qurbani_age,
    withdrawal_clear_on,
)

# Register CAL-BAKRID: BAKRID_NO_VACCINE_DAYS / _NO_FMD_DAYS /
# _LAST_ROUTINE_SCORING_DAYS / _CATCH_UP_DAYS: none -> 28 / 60 / 28 / 7.
BAKRID_NO_VACCINE_DAYS = 28
BAKRID_NO_FMD_DAYS = 60
BAKRID_LAST_ROUTINE_SCORING_DAYS = 28
BAKRID_CATCH_UP_DAYS = 7


def guarded_bakrid(day: date) -> date | None:
    """The Bakrid the guard counts ``day`` against.

    The first Bakrid after ``day - BAKRID_CATCH_UP_DAYS``: the coming one,
    or, on Bakrid day and the six days after it, that Bakrid, whose holds
    last until its catch-up. From the catch-up day the next Bakrid is the
    one. None past the embedded calendar's last date, where there is no
    honest next Bakrid and so nothing to guard.
    """
    return next_bakrid_date(day - timedelta(days=BAKRID_CATCH_UP_DAYS))


def bakrid_catch_up_day(festival: date) -> date:
    """The catch-up day of Bakrid ``festival``: 7 days after it (24 May 2027
    for 17 May 2027). The guard no longer holds that day."""
    return festival + timedelta(days=BAKRID_CATCH_UP_DAYS)


def no_vaccine_from(festival: date) -> date:
    """The first day no vaccine is given to the lot: 28 days before Bakrid
    (19 April 2027)."""
    return festival - timedelta(days=BAKRID_NO_VACCINE_DAYS)


def no_fmd_from(festival: date) -> date:
    """The first day no FMD vaccine is given to the lot: 60 days before
    Bakrid (18 March 2027, so the 1 March round is the 2027 lot's last)."""
    return festival - timedelta(days=BAKRID_NO_FMD_DAYS)


def no_routine_scoring_from(festival: date) -> date:
    """The first day the lot gets no routine FAMACHA scoring: 28 days before
    Bakrid (19 April 2027). The last routine scoring falls before it."""
    return festival - timedelta(days=BAKRID_LAST_ROUTINE_SCORING_DAYS)


def withdrawal_cutoff(festival: date, withdrawal_days: int) -> date:
    """The first dose day whose meat withdrawal still runs on Bakrid day.

    A record's ``withdrawal_until`` is its last dose day + the withdrawal
    days, and the sale fence (``api/animals.py``, ``api/finance.py``) holds
    the animal through that day. A dose clears Bakrid only when its
    withdrawal ends before Bakrid day, so the cut-off is Bakrid less the
    withdrawal days: 22 March 2027 for closantel's 56 days. A course counts
    from its last dose.
    """
    if withdrawal_days < 0:
        raise ValueError(f"a withdrawal cannot be negative ({withdrawal_days} days)")
    return festival - timedelta(days=withdrawal_days)


def withdrawal_runs_into_bakrid(withdrawal_until: date, festival: date) -> bool:
    """Whether a record's ``withdrawal_until`` still holds the animal on Bakrid
    day ``festival`` (the fence holds him through that day)."""
    return withdrawal_until >= festival


def _held(day: date, opens: Callable[[date], date]) -> date | None:
    """The guarded Bakrid when ``day`` falls in its hold, which opens on
    ``opens(festival)`` and lasts to the day before the catch-up."""
    festival = guarded_bakrid(day)
    if festival is None or day < opens(festival):
        return None
    return festival


def vaccine_hold_bakrid(day: date, *, fmd: bool) -> date | None:
    """The Bakrid whose hold keeps a vaccine from the lot on ``day``, or None.

    ``fmd`` for an FMD dose (any dose that includes FMD): held from 60 days
    before Bakrid; any other vaccine from 28 days before. Either hold lasts
    to the day before the catch-up. Callers leave out only the lot of the
    Bakrid returned (``qurbani_cohort``); other animals are dosed.
    """
    return _held(day, no_fmd_from if fmd else no_vaccine_from)


def routine_scoring_hold_bakrid(day: date) -> date | None:
    """The Bakrid whose hold keeps routine FAMACHA scoring from the lot on
    ``day`` (from 28 days before it to the day before the catch-up), or
    None. Scoring a sick male is never held."""
    return _held(day, no_routine_scoring_from)


def withdrawal_hold_bakrid(dose_day: date, withdrawal_days: int) -> date | None:
    """The Bakrid a dose given on ``dose_day`` would still be withdrawing on,
    or None.

    Counted against the guarded Bakrid of the dose day, the first one its
    withdrawal can reach: a dose on or after ``withdrawal_cutoff`` runs into
    it, and so does any dose from Bakrid day to the day before the catch-up.
    The male it is given to leaves that Bakrid's lot; the dose is never
    withheld for it.
    """
    if withdrawal_days < 0:
        raise ValueError(f"a withdrawal cannot be negative ({withdrawal_days} days)")
    return _held(dose_day, lambda festival: withdrawal_cutoff(festival, withdrawal_days))


def festival_hold_bakrid(day: date) -> date | None:
    """The Bakrid the lot is being kept for on ``day``, or None.

    The projection's default festival hold (5 calendar months): before
    Bakrid it is the dashboard's advice window itself
    (``bakrid_advice_festival``, which reads ``DEFAULT_FESTIVAL_HOLD_MONTHS``
    when called), and, like every hold here, it lasts through Bakrid day to
    the day before the catch-up. Register CAL-BAKRID E: a male of a lot
    within this hold is dosed under this guard, not left out as
    market-ready.
    """
    festival = guarded_bakrid(day)
    if festival is None or day >= festival:
        return festival
    # Before Bakrid the guarded Bakrid is the next one, the advice's own.
    return bakrid_advice_festival(day)


def qurbani_cohort(festival: date) -> ColumnElement[bool]:
    """The lot of Bakrid ``festival``, on any farm (callers add theirs).

    The dashboard's Qurbani-age males (register CAL-BAKRID A): ACTIVE, male,
    date of birth known (or estimated), not in BREEDING, not kept as a sire,
    12 to under 24 months old on Bakrid day, and (medicine-register) with no
    live record dosed before the catch-up day whose withdrawal still holds
    him on Bakrid day: a male treated with a long-withdrawal drug leaves the
    lot. Pass the Bakrid a hold helper returned, so the lot is that Bakrid's
    until its catch-up.
    """
    return and_(
        bakrid_advice_males(),
        of_qurbani_age(festival),
        withdrawal_clear_on(festival, dosed_before=bakrid_catch_up_day(festival)),
    )
