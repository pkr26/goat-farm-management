/**
 * breeding-04 (verification round 1): the first planned pregnancy check is
 * the floor for Pregnant and Not sure, however a recheck moved the record's
 * planned check (mirrors first_planned_check_date in
 * backend/app/services/breeding.py).
 */

import { describe, expect, it } from "vitest";

import {
  defaultRecheckDate,
  firstPlannedCheckDate,
  latestRecheckDate,
  plannedCheckDate,
} from "./pregnancy-recheck";

const BRED = "2026-07-01";

describe("pregnancy recheck dates", () => {
  it("plans the first check on day 32 after the service", () => {
    expect(plannedCheckDate(BRED)).toBe("2026-08-02");
  });

  it("keeps the first planned check after a recheck moved the planned check later", () => {
    expect(firstPlannedCheckDate({ breeding_date: BRED, ultrasound_date: "2026-08-02" })).toBe(
      "2026-08-02",
    );
    expect(firstPlannedCheckDate({ breeding_date: BRED, ultrasound_date: "2026-08-16" })).toBe(
      "2026-08-02",
    );
    // A record planned earlier than day 32 keeps its own (earlier) check.
    expect(firstPlannedCheckDate({ breeding_date: BRED, ultrasound_date: "2026-07-20" })).toBe(
      "2026-07-20",
    );
    // A legacy record with no planned check has none to wait for.
    expect(firstPlannedCheckDate({ breeding_date: BRED, ultrasound_date: null })).toBeNull();
  });

  it("checks again 14 days after the scan, never after day 60", () => {
    expect(defaultRecheckDate(BRED, "2026-08-02")).toBe("2026-08-16");
    expect(latestRecheckDate(BRED)).toBe("2026-08-30");
    expect(defaultRecheckDate(BRED, "2026-08-25")).toBe("2026-08-30");
  });
});
