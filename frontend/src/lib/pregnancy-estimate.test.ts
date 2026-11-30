/**
 * breeding-01: the estimated service date of a pregnancy the farm did not see
 * start, from each thing the crew may know, and the checks the server makes.
 */

import { describe, expect, it } from "vitest";

import {
  estimateProblem,
  estimateServiceDate,
  expectedKiddingFrom,
  gestationDayOn,
  needsOwner,
  pregnancyBucketFor,
} from "./pregnancy-estimate";

describe("estimateServiceDate", () => {
  const confirmedOn = "2026-11-20";

  it("takes a service date as it is", () => {
    expect(estimateServiceDate("serviceDate", { confirmedOn, serviceDate: "2026-09-25" })).toBe(
      "2026-09-25",
    );
    expect(estimateServiceDate("serviceDate", { confirmedOn, serviceDate: "" })).toBeNull();
  });

  it("counts the seller's months pregnant back from the confirmation day", () => {
    // 2 months = 61 days (2 x 30.4, rounded); 2.5 months = 76 days.
    expect(estimateServiceDate("monthsPregnant", { confirmedOn, monthsPregnant: 2 })).toBe(
      "2026-09-20",
    );
    expect(estimateServiceDate("monthsPregnant", { confirmedOn, monthsPregnant: 2.5 })).toBe(
      "2026-09-05",
    );
    expect(estimateServiceDate("monthsPregnant", { confirmedOn, monthsPregnant: 0 })).toBeNull();
    expect(estimateServiceDate("monthsPregnant", { confirmedOn, monthsPregnant: null })).toBeNull();
    expect(
      estimateServiceDate("monthsPregnant", { confirmedOn: "", monthsPregnant: 2 }),
    ).toBeNull();
  });

  it("takes 150 days off an expected kidding date", () => {
    expect(
      estimateServiceDate("expectedKidding", { confirmedOn, expectedKidding: "2027-02-22" }),
    ).toBe("2026-09-25");
  });

  it("counts a scan's foetal age back from the scan day", () => {
    expect(estimateServiceDate("foetalAge", { confirmedOn, foetalAgeDays: 56 })).toBe(
      "2026-09-25",
    );
    expect(estimateServiceDate("foetalAge", { confirmedOn, foetalAgeDays: 4.5 })).toBeNull();
    expect(estimateServiceDate("foetalAge", { confirmedOn, foetalAgeDays: -3 })).toBeNull();
  });
});

describe("placement and the server's checks", () => {
  it("places by gestation day like the server", () => {
    expect(pregnancyBucketFor(0)).toBe("PREGNANCY_EARLY");
    expect(pregnancyBucketFor(99)).toBe("PREGNANCY_EARLY");
    expect(pregnancyBucketFor(100)).toBe("PREGNANCY_LATE");
    expect(pregnancyBucketFor(134)).toBe("PREGNANCY_LATE");
    expect(pregnancyBucketFor(135)).toBe("DELIVERY");
    expect(expectedKiddingFrom("2026-09-25")).toBe("2027-02-22");
    expect(gestationDayOn("2026-09-25", "2026-11-20")).toBe(56);
  });

  it("refuses what the server refuses", () => {
    const today = "2026-11-30";
    expect(estimateProblem("2026-09-25", "2026-11-20", today, "2026-10-25")).toBeNull();
    expect(estimateProblem("2026-11-21", "2026-11-20", today, null)).toBe("afterConfirmation");
    expect(estimateProblem("2026-11-01", "2026-11-20", today, null)).toBe("tooSoonToConfirm");
    expect(estimateProblem("2026-05-13", "2026-11-20", today, null)).toBe("tooLongAgo");
    expect(estimateProblem("2026-09-25", "2026-10-20", today, "2026-10-25")).toBe(
      "confirmedBeforePurchase",
    );
    expect(estimateProblem("2026-09-25", "2026-12-01", today, null)).toBe("confirmedInFuture");
  });

  it("leaves a manager only the doe bought already pregnant", () => {
    expect(needsOwner("2026-09-25", "2026-10-25", false)).toBe(false);
    expect(needsOwner("2026-10-25", "2026-10-25", false)).toBe(true);
    expect(needsOwner("2026-09-25", null, false)).toBe(true);
    expect(needsOwner("2026-09-25", "2026-10-25", true)).toBe(true);
  });
});
