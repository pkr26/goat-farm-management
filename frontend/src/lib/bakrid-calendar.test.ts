/**
 * The client copy of the embedded Bakrid calendar (planning-01). The editor
 * names, and Customize copies, the months an auto festival list prices from
 * it, so it must give what the server's bakrid_festival_months gives for the
 * same start month and horizon (the backend's
 * test_bakrid_calendar_frontend_copy.py checks the table itself).
 *
 * Months counted from the start month (month 1 = start):
 * - 2026-08: May 2027 = 10, May 2028 = 22, Apr 2029 = 33, ..., Feb 2036 =
 *   115, Jan 2037 = 126, ..., Oct 2045 = 231 (the last inside 240 months);
 * - 2027-06: May 2028 = 12, ..., Feb 2036 = 105, Jan 2037 = 116.
 */

import { describe, expect, it } from "vitest";

import { BAKRID_YEAR_MONTHS, bakridFestivalMonths } from "./bakrid-calendar";
import { bakridYearMonths } from "./festival-months";

describe("bakridFestivalMonths", () => {
  it("gives the preset's own list for its 2026-08 start and 10-year horizon", () => {
    expect(bakridFestivalMonths("2026-08", 120)).toEqual([
      10, 22, 33, 45, 57, 68, 80, 91, 103, 115,
    ]);
  });

  it("reaches every Bakrid a 20-year horizon holds, the two of 2039 included", () => {
    const months = bakridFestivalMonths("2026-08", 240);
    expect(months).toHaveLength(20);
    expect(months.slice(10, 14)).toEqual([126, 138, 150, 161]);
    expect(months.at(-1)).toBe(231);
  });

  it("counts from a later start, dropping the Bakrids before it", () => {
    expect(bakridFestivalMonths("2027-06", 120)).toEqual([
      12, 23, 35, 47, 58, 70, 81, 93, 105, 116,
    ]);
  });

  it("keeps a Bakrid in the start month (month 1) and none past the horizon", () => {
    expect(bakridFestivalMonths("2027-05", 12)).toEqual([1]);
    expect(bakridFestivalMonths("2027-05", 13)).toEqual([1, 13]);
    expect(bakridFestivalMonths("2026-11", 36)).toEqual([7, 19, 30]);
  });

  it("has nothing past the end of the embedded calendar", () => {
    expect(BAKRID_YEAR_MONTHS.at(-1)).toBe("2050-08");
    expect(bakridFestivalMonths("2050-09", 240)).toEqual([]);
  });
});

describe("bakridYearMonths", () => {
  it("names the calendar months the plan's own window holds", () => {
    expect(bakridYearMonths("2026-11", 36)).toEqual(["2027-05", "2028-05", "2029-04"]);
    expect(bakridYearMonths("2027-06", 120).at(-1)).toBe("2037-01");
  });

  it("names nothing while the start month is half-typed", () => {
    expect(bakridYearMonths("2026-1", 120)).toEqual([]);
    expect(bakridYearMonths(undefined, 120)).toEqual([]);
  });
});
