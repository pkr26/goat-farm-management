/**
 * breeding-05: the last day a pregnancy check result or a pregnancy loss can
 * be dated. record_ultrasound_result() and mark_aborted() refuse a date after
 * the service + max_gestation_days (200), and the DB CHECKs
 * ck_breeding_records_result_within_max_gestation and
 * ck_breeding_loss_within_max_gestation hold the same line.
 */

import { describe, expect, it } from "vitest";

import { farmVocabulary } from "./farm-vocabulary";
import { addDays } from "./format";
import {
  gestationCeiling,
  latestPregnancyFactDate,
  latestPregnantScanDate,
  pastGestationCeiling,
} from "./gestation-ceiling";

const MAX = farmVocabulary.facts.gestationWindowDays.max;

describe("gestationCeiling", () => {
  it("is the service date plus the longest goat gestation", () => {
    expect(MAX).toBe(200);
    expect(gestationCeiling("2026-03-01")).toBe("2026-09-17");
    expect(gestationCeiling("2025-12-31")).toBe(addDays("2025-12-31", 200));
  });
});

describe("latestPregnancyFactDate", () => {
  it("is today while the pregnancy is inside the window", () => {
    expect(latestPregnancyFactDate("2026-06-01", "2026-12-01")).toBe("2026-12-01");
  });

  it("is today on the ceiling day itself", () => {
    expect(latestPregnancyFactDate("2026-03-01", "2026-09-17")).toBe("2026-09-17");
  });

  it("is the ceiling once the pregnancy has run past it", () => {
    // A doe bred on 1 March and still open on 16 October (day 229).
    expect(latestPregnancyFactDate("2026-03-01", "2026-10-16")).toBe("2026-09-17");
  });

  it("reads the farm's today when none is given", () => {
    const longAgo = "2020-01-01";
    expect(latestPregnancyFactDate(longAgo)).toBe(gestationCeiling(longAgo));
  });
});

describe("pastGestationCeiling", () => {
  it("is false inside the window and on the ceiling day", () => {
    expect(pastGestationCeiling("2026-03-01", "2026-09-16")).toBe(false);
    expect(pastGestationCeiling("2026-03-01", "2026-09-17")).toBe(false);
  });

  it("is true from the day after the ceiling", () => {
    expect(pastGestationCeiling("2026-03-01", "2026-09-18")).toBe(true);
  });

  it("reads the farm's today when none is given", () => {
    expect(pastGestationCeiling("2020-01-01")).toBe(true);
    expect(pastGestationCeiling("2999-01-01")).toBe(false);
  });
});

describe("latestPregnantScanDate", () => {
  it("is latestPregnancyFactDate up to and on the ceiling day", () => {
    // Day 170 and day 200 of a service on 1 March: she may still be carrying.
    expect(latestPregnantScanDate("2026-03-01", "2026-08-18")).toBe("2026-08-18");
    expect(latestPregnantScanDate("2026-03-01", "2026-09-17")).toBe("2026-09-17");
  });

  it("is her expected kidding day (service + 150) once the pregnancy has run past the ceiling", () => {
    // From day 201 every answer is an old scan: 1 March + 150 = 29 July.
    expect(latestPregnantScanDate("2026-03-01", "2026-09-18")).toBe("2026-07-29");
    expect(latestPregnantScanDate("2026-03-01", "2026-10-16")).toBe("2026-07-29");
  });

  it("reads the farm's today when none is given", () => {
    expect(latestPregnantScanDate("2020-01-01")).toBe(addDays("2020-01-01", 150));
  });
});
