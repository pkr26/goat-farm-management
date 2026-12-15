"""Calendar-aware price and production helpers for the simulation engine."""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from .assumptions import FeedAssumptions, SalesAssumptions, SimulationAssumptions

_YEAR_MONTH_PATTERN = re.compile(r"(\d{4})-(\d{2})")

# English month abbreviations for the run's own narrative and warnings (the
# frontend translates the whole sentence; see simulation-evidence-text.ts).
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def parse_year_month(year_month: str) -> tuple[int, int]:
    """``"2027-01"`` → ``(2027, 1)``; raises on anything malformed."""
    match = _YEAR_MONTH_PATTERN.fullmatch(year_month)
    if match is None or not 1 <= int(match.group(2)) <= 12:
        raise ValueError(f"{year_month!r} is not a real YYYY-MM (e.g. '2027-01')")
    year = int(match.group(1))
    if not 1900 <= year <= 2200:
        raise ValueError(f"{year_month!r} is not a real YYYY-MM (e.g. '2027-01')")
    return year, int(match.group(2))


def month_label(start_year_month: str, month: int) -> str:
    """Engine month → calendar ``"YYYY-MM"`` (month 1 = the start month)."""
    y, m = parse_year_month(start_year_month)
    total = y * 12 + (m - 1) + (month - 1)
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def months_between(from_year_month: str, to_year_month: str) -> int:
    """Signed whole months from one calendar month to another (2026-11 →
    2027-03 is 4): the shift that keeps a simulation-month number on the same
    calendar month when the start month moves."""
    from_year, from_month = parse_year_month(from_year_month)
    to_year, to_month = parse_year_month(to_year_month)
    return (to_year - from_year) * 12 + (to_month - from_month)


def calendar_month_name(start_year_month: str, month: int) -> str:
    """Engine month → ``"May 2027"`` (month 1 = the start month).

    Built on ``month_label``, so only the START month is parsed and held to
    the schema's 1900-2200 range. The months a run reaches from it are plain
    arithmetic and are never checked against that range: a run may start as
    late as 2200-12 and last 240 months, so its months run to Nov 2220, and
    re-reading one with ``parse_year_month`` refused a valid run."""
    year, calendar_month = month_label(start_year_month, month).split("-")
    return f"{_MONTH_NAMES[int(calendar_month) - 1]} {int(year)}"


def festival_month_labels(start_year_month: str, months: Sequence[int]) -> list[str]:
    """Simulation months as the calendar months they fall in, keeping the
    number the tables use: ``"May 2027 (month 7)"``. Never refuses a month a
    valid run reaches (see ``calendar_month_name``)."""
    return [f"{calendar_month_name(start_year_month, month)} (month {month})" for month in months]


def active_festival_months(assumptions: SimulationAssumptions) -> list[int]:
    """Simulation months that carry the festival price, exactly as
    ``is_festival_month`` decides: the explicit (lunar) month list, or the
    legacy recurring Gregorian ``eid_month`` while the list is None."""
    sales = assumptions.sales
    if sales.festival_sale_months is not None:
        return sorted(sales.festival_sale_months)
    if sales.eid_month > 0:
        start = int(assumptions.meta.start_year_month.split("-")[1])
        return [
            month
            for month in range(1, assumptions.meta.horizon_months + 1)
            if (start - 1 + (month - 1)) % 12 + 1 == sales.eid_month
        ]
    return []


def annual_growth_multiplier(annual_rate: float, simulation_month: int) -> float:
    """Compound an annual nominal growth rate from month 1's base price."""
    return math.pow(1.0 + annual_rate, (simulation_month - 1) / 12.0)


def calendar_multiplier(values: Sequence[float], calendar_month: int) -> float:
    """Return a January-indexed twelve-month multiplier."""
    return values[calendar_month - 1]


def is_festival_month(
    sales: SalesAssumptions, *, simulation_month: int, calendar_month: int
) -> bool:
    """Whether the Bakrid uplift is active in this projection month: the one
    festival rule the price, the engine's hold and its records share.

    Explicit festival simulation months replace the legacy recurring Gregorian
    ``eid_month``. This prevents an old saved calendar month from creating extra
    festivals after a user supplies the accurate lunar-calendar dates.
    """
    # An explicitly EMPTY list means "no festival sales at all" — testing the list's truthiness fell
    # through to the legacy eid_month branch and fired the Gregorian uplift the user just disabled.
    if sales.festival_sale_months is not None:
        return simulation_month in sales.festival_sale_months
    return sales.eid_month > 0 and calendar_month == sales.eid_month


def festival_price_applies(sales: SalesAssumptions, *, male: bool, age_months: int | None) -> bool:
    """Whether an animal sold in a festival month takes the festival price
    (planning-02): Qurbani buyers pay the Bakrid premium only for an animal of
    at least ``sales.festival_min_age_months`` (a goat must have completed one
    year under the Hanafi rule), and by default only for males
    (``festival_uplift_scope`` 'males'; 'all' adds females).

    ``age_months`` is the animal's age in the month it is sold; ``None`` is an
    adult cull, taken to be past the minimum age (a spent buck or doe is years
    old). The engine prices with this rule and 'Use farm records' strips the
    premium from the same observations, so the two cannot disagree.
    """
    if not male and sales.festival_uplift_scope != "all":
        return False
    return age_months is None or age_months >= sales.festival_min_age_months


def festival_eligibility_phrase(sales: SalesAssumptions) -> str:
    """Who the Bakrid premium is paid for, in the words the run's narrative
    and warnings use: "males at least 12 months old", "animals of any age".
    The frontend translates the sentences around it by these exact phrases
    (lib/simulation-evidence-text.ts), so change both together."""
    who = "males" if sales.festival_uplift_scope == "males" else "animals"
    age = sales.festival_min_age_months
    if age == 0:
        return f"{who} of any age"
    return f"{who} at least {age} month{'' if age == 1 else 's'} old"


def meat_price_for_month(
    sales: SalesAssumptions,
    *,
    simulation_month: int,
    calendar_month: int,
    shock_multiplier: float = 1.0,
    apply_festival: bool = True,
) -> float:
    """Gross live-weight market price for one projection month.

    In a festival month (``is_festival_month``) the price carries the Bakrid
    uplift unless ``apply_festival`` is False: the engine asks for both and
    pays the festival price only for the animals it applies to
    (``festival_price_applies``), the base price for the rest.
    """
    festival = apply_festival and is_festival_month(
        sales, simulation_month=simulation_month, calendar_month=calendar_month
    )
    uplift = 1.0 + sales.eid_price_uplift if festival else 1.0
    return (
        sales.meat_price_per_kg
        * calendar_multiplier(sales.monthly_meat_price_multipliers, calendar_month)
        * annual_growth_multiplier(sales.annual_livestock_price_growth_rate, simulation_month)
        * uplift
        * shock_multiplier
    )


def other_revenue_growth(sales: SalesAssumptions, simulation_month: int) -> float:
    """Nominal growth factor for cull, milk and manure prices."""
    return annual_growth_multiplier(sales.annual_livestock_price_growth_rate, simulation_month)


def feed_prices_for_month(
    feed: FeedAssumptions,
    *,
    simulation_month: int,
    calendar_month: int,
    shock_multiplier: float = 1.0,
) -> tuple[float, float, float, float]:
    """Home green, purchased green, dry and concentrate prices for a month."""
    growth = annual_growth_multiplier(feed.annual_feed_price_growth_rate, simulation_month)
    green_factor = calendar_multiplier(feed.monthly_green_price_multipliers, calendar_month)
    return (
        feed.green_price_per_kg * green_factor * growth,
        feed.purchased_green_price_per_kg * green_factor * growth * shock_multiplier,
        feed.dry_price_per_kg
        * calendar_multiplier(feed.monthly_dry_price_multipliers, calendar_month)
        * growth
        * shock_multiplier,
        feed.concentrate_price_per_kg
        * calendar_multiplier(feed.monthly_concentrate_price_multipliers, calendar_month)
        * growth
        * shock_multiplier,
    )


def cultivated_green_supply_kg_dm_for_month(
    feed: FeedAssumptions,
    calendar_month: int,
    *,
    yield_multiplier: float = 1.0,
) -> float:
    """Cultivated green-fodder DM for a month while preserving annual yield.

    The twelve user multipliers are normalized by their sum. This lets users
    describe monsoon seasonality without accidentally changing the stated
    tonnes-DM-per-acre annual yield.
    """
    annual_kg_dm = feed.cultivated_fodder_acres * feed.fodder_yield_t_dm_per_acre_year * 1000.0
    seasonal = feed.monthly_fodder_yield_multipliers
    return annual_kg_dm * seasonal[calendar_month - 1] / sum(seasonal) * yield_multiplier


# Embedded Bakrid (Eid al-Adha) Gregorian calendar for India. Historical
# source comparisons extend through 2032, but every date after 2026 is a
# projection rather than a local observed fact; 2033-2050 are extrapolations
# (the festival drifts ~10.7-11 days earlier per Gregorian year) and are
# marked tentative — moon sighting moves the day, rarely the month. The
# simulation only needs the month: month resolution makes a ±1-day estimate
# uncertain near a month boundary; explicit user overrides take precedence.
# A lunar holiday may occur twice in a Gregorian year. 2039/2040 follow
# https://www.al-habib.info/islamic-calendar/global_pdf/global-islamic-calendar-year-2039-ce.pdf
# and its 2040 counterpart (global projections, not local observations).
# 2041-2045 are from the Fiqh Council of North America calendar /
# datehijri.com (the tentative India date in 2044 is Nov 1: unlike Oct 31,
# that changes the model month); 2046-2050 follow the
# documented ~10.7-11 day annual drift and are month-resolution estimates
# only.
BAKRID_DATES_BY_YEAR: dict[int, tuple[tuple[int, int], ...]] = {
    2026: ((5, 28),),
    2027: ((5, 17),),
    2028: ((5, 5),),
    2029: ((4, 24),),
    2030: ((4, 14),),
    2031: ((4, 3),),
    2032: ((3, 22),),
    2033: ((3, 11),),  # tentative
    2034: ((2, 28),),  # tentative
    2035: ((2, 17),),  # tentative
    2036: ((2, 6),),  # tentative
    2037: ((1, 26),),  # tentative
    2038: ((1, 15),),  # tentative
    2039: ((1, 5), (12, 26)),  # global crescent probability; both tentative
    2040: ((12, 15),),  # global crescent probability; tentative
    2041: ((12, 4),),  # tentative (FCNA calendar)
    2042: ((11, 23),),  # tentative (FCNA calendar)
    2043: ((11, 12),),  # tentative (FCNA calendar)
    2044: ((11, 1),),  # India projection; a one-day shift can cross a month boundary
    2045: ((10, 21),),  # tentative; India moon sighting Oct 22 — same month
    2046: ((10, 10),),  # tentative (drift projection ~10.7 d/yr)
    2047: ((9, 29),),  # tentative (drift projection)
    2048: ((9, 18),),  # tentative (drift projection)
    2049: ((9, 7),),  # tentative (drift projection)
    2050: ((8, 28),),  # tentative (drift projection)
}


@dataclass(frozen=True)
class FestivalOccurrence:
    observed_on: date
    region: str
    source: str
    projected: bool
    uncertainty_days: int = 1


def bakrid_occurrences() -> list[FestivalOccurrence]:
    """Dated occurrences with the uncertainty retained alongside each date."""
    return [
        FestivalOccurrence(
            observed_on=date(year, month, day),
            region="Global crescent projection" if year in (2039, 2040) else "India",
            source=(
                "https://www.al-habib.info/islamic-calendar/global_pdf/"
                f"global-islamic-calendar-year-{year}-ce.pdf"
                if year in (2039, 2040)
                else "Embedded India calendar; future dates require local confirmation"
            ),
            projected=year > 2026,
        )
        for year, occurrences in sorted(BAKRID_DATES_BY_YEAR.items())
        for month, day in sorted(occurrences)
    ]


def festival_coverage_last_year() -> int:
    """Last calendar year the embedded Bakrid calendar covers.

    Runs whose horizon extends beyond this year carry no festival uplift in
    the uncovered months (see ``bakrid_festival_months``); the public result
    surfaces a warning so a 2055-ending plan does not silently read as a
    no-Bakrid world.
    """
    return max(BAKRID_DATES_BY_YEAR)


def bakrid_festival_months(start_year_month: str, horizon_months: int) -> list[int]:
    """1-based simulation months whose calendar month contains Bakrid.

    Returns only months inside the embedded calendar rather than a guessed
    extrapolation: a wrong festival month silently mis-times a planned sale,
    which is worse than no festival at all (the public run reports a warning
    when the horizon extends past ``festival_coverage_last_year``).
    """
    try:
        year, month = int(start_year_month[:4]), int(start_year_month[5:7])
    except (ValueError, IndexError):
        return []
    result: list[int] = []
    for occurrence in bakrid_occurrences():
        simulation_month = (
            (occurrence.observed_on.year - year) * 12 + (occurrence.observed_on.month - month) + 1
        )
        if 1 <= simulation_month <= horizon_months:
            result.append(simulation_month)
    return sorted(set(result))
