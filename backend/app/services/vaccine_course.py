"""One counting rule for a vaccination programme's course (health-07).

The owner's research register of 18 December 2026 (H07-VALUES, Q2, Q3, Q6;
docs/clinical-decisions-2026-12.md) decides which recorded doses count and
when a course is complete. This module holds those rules as pure functions,
so the schedule page (services/health.schedule_standing) and the kids' course
(services/young_stock) read one rule, and the herd credit
(services/health_rounds, hfu-08) its near-duplicate and booster parts:

* **Valid dose.** A dose counts when it was given no earlier than the
  tolerance before the programme's first-dose age:
  ``VALID_DOSE_EARLY_DAYS`` (14) for an inactivated vaccine,
  ``VALID_DOSE_EARLY_DAYS_LIVE`` (7) for a live one (PPR and Goat Pox:
  maternal PPR antibody can be detectable up to 6 months, so only a round's
  own early doses count, from 3 months 23 days). An animal with no recorded
  birth date has no age to check, so every dose counts.
* **Early course.** A dose below that window still counts as the primary
  dose of an inactivated programme with a booster (FMD, ET; HS where it is
  enabled) when it carries a dated booster 14 to 42 days after it
  (``BOOSTER_COUNT_MIN_DAYS`` to ``BOOSTER_DATE_MAX_DAYS``: an early course
  started in the first week for kids of unvaccinated dams), and for ET only
  when the animal's dam was not protected or is not recorded
  (``dam_et_protected``). The later doses of a course so begun count too:
  its dated booster (the kid's day-35 ET) also falls below the window
  (``counted_course_doses``). A live vaccine never counts below its window.
* **Near-duplicates.** Doses of one programme less than
  ``BOOSTER_COUNT_MIN_DAYS`` apart are one dose: the earliest
  (``merge_near_duplicates``). A dose entered twice, or a second dose days
  after the first, never stands in for the booster.
* **Boosted.** A later valid dose at least ``BOOSTER_COUNT_MIN_DAYS`` after
  the earliest valid dose completes the primary course (``course_boosted``).
  Rounds still aim at 28 days; 14 is only the least gap that counts.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, timedelta

from ..utils import add_months

# A dose given this many days before an inactivated programme's first-dose
# age still counts as the primary dose (the round's 7-day lead plus a week).
VALID_DOSE_EARLY_DAYS = 14
# The same tolerance for a live vaccine (PPR, Goat Pox): only the kids'
# round's own early doses count.
VALID_DOSE_EARLY_DAYS_LIVE = 7
# Doses less than this many days apart are one dose (the earliest); a later
# dose at least this many days after the earliest completes the course; the
# least gap of a dated booster that makes an early dose a course's primary.
BOOSTER_COUNT_MIN_DAYS = 14
# The most days a dated booster may follow an early dose for that dose to
# count as an early course's primary (Merck: a clostridial primary course is
# two doses 2-6 weeks apart).
BOOSTER_DATE_MAX_DAYS = 42
# The live vaccines: no booster, the 7-day tolerance, and the pregnancy
# marks of services/health_rounds.
LIVE_VACCINE_PROGRAMMES: frozenset[str] = frozenset({"PPR", "Goat Pox"})
# A dam protects her kids against ET through her colostrum when she had an
# ET-containing dose this many days before kidding (inclusive) that came at
# least BOOSTER_COUNT_MIN_DAYS after an earlier ET-containing dose (register
# Q6, the kidding test).
DAM_ET_COLOSTRUM_WINDOW_DAYS: tuple[int, int] = (14, 56)


def valid_dose_tolerance_days(programme: str) -> int:
    """How many days before the first-dose age a dose of ``programme`` counts."""
    if programme in LIVE_VACCINE_PROGRAMMES:
        return VALID_DOSE_EARLY_DAYS_LIVE
    return VALID_DOSE_EARLY_DAYS


def valid_dose_from(
    programme: str, first_dose_age_months: float | None, dob: date | None
) -> date | None:
    """The earliest date a dose of ``programme`` counts for an animal born on
    ``dob``, or None when every dose counts (no birth date, or a programme
    with no first-dose age)."""
    if dob is None or first_dose_age_months is None:
        return None
    first_due = add_months(dob, first_dose_age_months)
    return first_due - timedelta(days=valid_dose_tolerance_days(programme))


def dated_booster_in_course_range(
    dose_date: date, next_due_date: date | None, next_due_authority: str | None
) -> bool:
    """The dose carries a dated booster (a next-due date with its authority)
    ``BOOSTER_COUNT_MIN_DAYS`` to ``BOOSTER_DATE_MAX_DAYS`` days after it:
    the second dose of an early course, not a repeat."""
    if next_due_date is None or not (next_due_authority or "").strip():
        return False
    gap = (next_due_date - dose_date).days
    return BOOSTER_COUNT_MIN_DAYS <= gap <= BOOSTER_DATE_MAX_DAYS


def early_course_dose_counts(
    programme: str,
    *,
    booster_weeks: float | None,
    dose_date: date,
    next_due_date: date | None,
    next_due_authority: str | None,
    et_programme: bool,
    dam_et_protected: bool | None,
) -> bool:
    """A dose below ``programme``'s valid window counts as the primary dose.

    Only an inactivated programme with a booster interval, only a dose with
    a dated booster 14 to 42 days after it, and for ET (``et_programme``)
    only when the dam is not known to have protected the kid
    (``dam_et_protected`` is not True: unprotected, or no dam recorded).
    """
    if programme in LIVE_VACCINE_PROGRAMMES or not booster_weeks:
        return False
    if not dated_booster_in_course_range(dose_date, next_due_date, next_due_authority):
        return False
    return not (et_programme and dam_et_protected is True)


def counted_course_doses[T](
    doses: Sequence[T],
    *,
    dose_date: Callable[[T], date],
    valid_from: date | None,
    early_primary: Callable[[T], bool],
) -> list[T]:
    """The doses (oldest first) that count for the course.

    Every dose from ``valid_from`` (or every dose when it is None); below it,
    a dose ``early_primary`` admits (early_course_dose_counts) and every later
    dose once such a primary has counted: the booster an early course's
    dated primary asks for comes before the valid window too.
    """
    counted: list[T] = []
    early_course = False
    for dose in doses:
        if valid_from is None or dose_date(dose) >= valid_from:
            counted.append(dose)
        elif early_course or early_primary(dose):
            counted.append(dose)
            early_course = True
    return counted


def merge_near_duplicates[T](doses: Sequence[T], dose_date: Callable[[T], date]) -> list[list[T]]:
    """``doses`` (oldest first) in groups that count as one dose each.

    A dose less than ``BOOSTER_COUNT_MIN_DAYS`` after its group's first dose
    joins that group; the group stands for its first (earliest) dose.
    """
    groups: list[list[T]] = []
    for dose in doses:
        if groups and (dose_date(dose) - dose_date(groups[-1][0])).days < BOOSTER_COUNT_MIN_DAYS:
            groups[-1].append(dose)
        else:
            groups.append([dose])
    return groups


def course_boosted(dose_dates: Sequence[date]) -> bool:
    """The valid doses complete a primary course: a dose at least
    ``BOOSTER_COUNT_MIN_DAYS`` after the earliest. Otherwise the course is
    unboosted (one dose once near-duplicates merge) or empty."""
    if not dose_dates:
        return False
    return (max(dose_dates) - min(dose_dates)).days >= BOOSTER_COUNT_MIN_DAYS


def dam_et_protected(dose_dates: Sequence[date], kidding_date: date) -> bool:
    """The dam's ET-containing doses protected her kids born on ``kidding_date``.

    Protected: a dose ``DAM_ET_COLOSTRUM_WINDOW_DAYS`` (14 to 56) days before
    kidding that came at least ``BOOSTER_COUNT_MIN_DAYS`` after an earlier
    ET-containing dose (a primed doe's pre-kidding dose, or the second dose
    of a pre-kidding pair).
    """
    nearest, farthest = DAM_ET_COLOSTRUM_WINDOW_DAYS
    for dose in dose_dates:
        before = (kidding_date - dose).days
        if not nearest <= before <= farthest:
            continue
        if any((dose - earlier).days >= BOOSTER_COUNT_MIN_DAYS for earlier in dose_dates):
            return True
    return False
