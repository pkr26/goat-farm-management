/**
 * The embedded India Bakrid (Eid al-Adha) calendar, by month (planning-01).
 *
 * A copy of the months in the server's table (backend
 * app/simulation/market.py, BAKRID_DATES_BY_YEAR; 2039 holds two), so the
 * simulation editor can name the months an auto festival list prices, and
 * Customize can copy them, for any start month and horizon without asking
 * the server: the server works an auto list out from the same table for the
 * run's own start month and horizon on every run and save.
 * backend/tests/test_bakrid_calendar_frontend_copy.py fails when the two
 * tables differ, so change both together. Every month after 2026 is a
 * projection (moon sighting moves the day, rarely the month); confirmed
 * festival dates in the editor replace the calendar.
 */

/** "YYYY-MM" of every Bakrid the server's calendar holds, in order. */
export const BAKRID_YEAR_MONTHS: readonly string[] = [
  "2026-05",
  "2027-05",
  "2028-05",
  "2029-04",
  "2030-04",
  "2031-04",
  "2032-03",
  "2033-03",
  "2034-02",
  "2035-02",
  "2036-02",
  "2037-01",
  "2038-01",
  "2039-01",
  "2039-12",
  "2040-12",
  "2041-12",
  "2042-11",
  "2043-11",
  "2044-11",
  "2045-10",
  "2046-10",
  "2047-09",
  "2048-09",
  "2049-09",
  "2050-08",
];

/**
 * The 1-based simulation months (month 1 = `start`, a "YYYY-MM") that hold a
 * Bakrid, inside 1..`horizon`, sorted: what the server's
 * bakrid_festival_months returns, so what an auto list prices in that plan.
 */
export function bakridFestivalMonths(start: string, horizon: number): number[] {
  const startYear = Number(start.slice(0, 4));
  const startMonth = Number(start.slice(5, 7));
  const months = new Set<number>();
  for (const yearMonth of BAKRID_YEAR_MONTHS) {
    const month =
      (Number(yearMonth.slice(0, 4)) - startYear) * 12 +
      (Number(yearMonth.slice(5, 7)) - startMonth) +
      1;
    if (month >= 1 && month <= horizon) months.add(month);
  }
  return [...months].sort((a, b) => a - b);
}
