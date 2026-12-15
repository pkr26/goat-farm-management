"""The simulation editor's copy of the embedded Bakrid calendar (planning-01).

The editor names the months an auto festival list prices, and Customize
copies them as the user's own list, from frontend/src/lib/bakrid-calendar.ts
for any start month and horizon. The server works the same list out for the
run from app/simulation/market.py (BAKRID_DATES_BY_YEAR, through
bakrid_festival_months). The two tables must hold the same months, or the
editor names, and Customize copies, months the run does not price.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.simulation.market import BAKRID_DATES_BY_YEAR, bakrid_festival_months, bakrid_occurrences

COPY = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "bakrid-calendar.ts"


def _copied_months() -> list[str]:
    if not COPY.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/bakrid-calendar.ts not present")
    source = COPY.read_text(encoding="utf-8")
    table = re.search(r"BAKRID_YEAR_MONTHS: readonly string\[\] = \[(.*?)\];", source, re.DOTALL)
    assert table is not None, "BAKRID_YEAR_MONTHS not found in the frontend copy"
    return re.findall(r'"(\d{4}-\d{2})"', table.group(1))


def test_the_frontend_copy_holds_every_bakrid_month_of_the_embedded_calendar() -> None:
    server = [
        f"{occurrence.observed_on.year:04d}-{occurrence.observed_on.month:02d}"
        for occurrence in bakrid_occurrences()
    ]
    # One entry per dated Bakrid (2039 has two), none in the same month.
    assert len(server) == sum(len(dates) for dates in BAKRID_DATES_BY_YEAR.values())
    assert len(set(server)) == len(server)
    assert _copied_months() == sorted(server)


@pytest.mark.parametrize(
    ("start", "horizon"),
    [("2026-08", 120), ("2026-08", 240), ("2027-06", 120), ("2026-11", 36), ("2050-09", 240)],
)
def test_the_copy_counts_the_months_the_run_prices(start: str, horizon: int) -> None:
    """The editor's bakridFestivalMonths counts each copied month from the
    start month and keeps 1..horizon, as bakrid_festival_months does; its
    Vitest cases (bakrid-calendar.test.ts) pin these same plans."""
    start_year, start_month = int(start[:4]), int(start[5:7])
    counted = sorted(
        {
            month
            for month in (
                (int(year_month[:4]) - start_year) * 12 + (int(year_month[5:7]) - start_month) + 1
                for year_month in _copied_months()
            )
            if 1 <= month <= horizon
        }
    )
    assert counted == bakrid_festival_months(start, horizon)
