/**
 * breeding-fu-01, independent tests (tester, round 1): the young-doe check's
 * month arithmetic matches the backend's Animal.age_months_on (a month
 * completes on the birth day's date; no clamping to the month's end), and
 * the check is null outside its range.
 */

import { describe, expect, it } from "vitest";

import { YOUNG_DOE_CONFIRM_MONTHS, wholeMonthsOn, youngDoeMonthsOn } from "@/lib/pregnancy-estimate";

describe("wholeMonthsOn (breeding-fu-01, independent)", () => {
  it.each([
    // dob, onDate, months (backend: (y2-y1)*12 + (m2-m1) - (d2 < d1))
    ["2026-01-31", "2026-02-28", 0],
    ["2026-01-31", "2026-03-30", 1],
    ["2026-01-31", "2026-03-31", 2],
    ["2024-02-29", "2024-07-28", 4],
    ["2024-02-29", "2024-07-29", 5],
    ["2025-12-15", "2026-01-15", 1],
    ["2025-12-16", "2026-01-15", 0],
    ["2026-09-01", "2026-08-01", 0],
  ])("%s to %s is %i whole months", (dob, onDate, months) => {
    expect(wholeMonthsOn(dob, onDate)).toBe(months);
  });
});

describe("youngDoeMonthsOn (breeding-fu-01, independent)", () => {
  it("asks below 5 whole months and not from the day she turns 5", () => {
    expect(YOUNG_DOE_CONFIRM_MONTHS).toBe(5);
    expect(youngDoeMonthsOn("2026-04-02", "2026-09-01")).toBe(4);
    expect(youngDoeMonthsOn("2026-04-01", "2026-09-01")).toBeNull();
    expect(youngDoeMonthsOn("2026-08-01", "2026-09-01")).toBe(1);
  });

  it("is null for an unknown birth date, an unknown estimate, or garbage", () => {
    expect(youngDoeMonthsOn(null, "2026-09-01")).toBeNull();
    expect(youngDoeMonthsOn("2026-04-02", null)).toBeNull();
    expect(youngDoeMonthsOn("2026-4-2", "2026-09-01")).toBeNull();
    expect(youngDoeMonthsOn("2026-04-02", "yesterday")).toBeNull();
  });

  it("is null when the estimate is on or before her birth (the server refuses that)", () => {
    expect(youngDoeMonthsOn("2026-09-01", "2026-09-01")).toBeNull();
    expect(youngDoeMonthsOn("2026-09-02", "2026-09-01")).toBeNull();
  });
});
