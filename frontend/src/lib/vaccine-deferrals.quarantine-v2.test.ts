/**
 * quarantine-v2 round A (QV-V01, QV-F08 part): the one deferral rule's two new
 * reasons in the worker's words. QUARANTINE_DRENCH_SPACING (H08-GAP, R11) has
 * three variants, after a drench, before a drench step listing her and while
 * her quarantine drench is owed; RELEASED_TODAY (OD-18 3.3, R32) is the day
 * she leaves quarantine. Each has its 'Before you vaccinate' bullet, and the
 * guide states the quarantine re-check days, the catch-up lists and the
 * registered vet's supervision of the live vaccines.
 */

import { describe, expect, it } from "vitest";

import type { VaccineDeferralOut } from "@/api/generated/models";
import { translate, type TFn } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { DEFERRAL_REASONS, REASON_BULLET, REASON_BULLETS, deferralLine, deferralText } from "./vaccine-deferrals";

const tFor = (language: "en" | "te"): TFn => ((key, params) => translate(language, key, params)) as TFn;

function deferral(reason: string, overrides: Partial<VaccineDeferralOut> = {}): VaccineDeferralOut {
  return {
    animal_id: 3,
    animal_tag: "B7-03",
    programme: "PPR",
    reason,
    give_from: "2027-03-18",
    give_from_estimated: false,
    stored: false,
    deferred_on: null,
    detail: {},
    ...overrides,
  };
}

describe("the quarantine drench spacing and the release day (quarantine-v2)", () => {
  it("lists both reasons after the backend's earlier ones, each with its own bullet", () => {
    expect(DEFERRAL_REASONS.slice(-2)).toEqual(["QUARANTINE_DRENCH_SPACING", "RELEASED_TODAY"]);
    expect(REASON_BULLET.QUARANTINE_DRENCH_SPACING).toBe("health.vaxGuide.reason.quarantineDrench");
    expect(REASON_BULLET.RELEASED_TODAY).toBe("health.vaxGuide.reason.releasedToday");
    for (const bullet of [REASON_BULLET.QUARANTINE_DRENCH_SPACING, REASON_BULLET.RELEASED_TODAY]) {
      expect(REASON_BULLETS).toContain(bullet);
    }
    // The 'Not fit today' bullet stays last: it ends the list.
    expect(REASON_BULLETS.at(-1)).toBe("health.vaxGuide.reason.notFit");
  });

  it("says each variant of the drench spacing with its date, in both languages", () => {
    const en_ = tFor("en");
    expect(deferralText(deferral("QUARANTINE_DRENCH_SPACING", { detail: { variant: "dose", on: "2027-03-11" } }), en_, "en"))
      .toContain("drenched on");
    expect(
      deferralText(deferral("QUARANTINE_DRENCH_SPACING", { detail: { variant: "listed", due: "2027-03-13" } }), en_, "en"),
    ).toContain("her drench is due");
    const owed = deferral("QUARANTINE_DRENCH_SPACING", { give_from: null, detail: { variant: "owed", since: "2027-03-04" } });
    expect(deferralText(owed, en_, "en")).toContain("her quarantine drench is owed");
    expect(deferralLine(owed, en_, "en")).toContain("owed once the reason ends");
    for (const variant of ["dose", "listed", "owed"]) {
      const row = deferral("QUARANTINE_DRENCH_SPACING", {
        detail: { variant, on: "2027-03-11", due: "2027-03-13", since: "2027-03-04" },
      });
      const telugu = deferralText(row, tFor("te"), "te");
      expect(telugu, variant).toMatch(/[\u0C00-\u0C7F]/);
      expect(telugu, variant).toContain("క్వారంటైన్");
      expect(telugu, variant).not.toMatch(/\{\w+\}|2027-03/);
    }
    // A variant this client does not know reads as the generic line.
    expect(deferralText(deferral("QUARANTINE_DRENCH_SPACING", { detail: { variant: "new" } }), en_, "en")).toBe(
      "Left out of this vaccine today (QUARANTINE_DRENCH_SPACING)",
    );
  });

  it("says the release day leaves her unvaccinated that day", () => {
    const row = deferral("RELEASED_TODAY", { programme: null, give_from: "2027-04-16", detail: { on: "2027-04-15" } });
    expect(deferralText(row, tFor("en"), "en")).toContain("Left quarantine today");
    expect(deferralText(row, tFor("te"), "te")).toContain("విడుదల రోజున ఏ టీకా వద్దు");
  });

  it("states the quarantine facts in the one procedure, in both languages", () => {
    expect(en["health.vaxGuide.reason.quarantineDrench"]).toContain("PPR, goat pox, FMD, HS or CCPP");
    expect(en["health.vaxGuide.reason.releasedToday"]).toContain("no vaccine on her release day");
    expect(en["health.vaxGuide.step4"]).toContain("days 11 → 25 → 32 → 39");
    expect(te["health.vaxGuide.step4"]).toContain("11 → 25 → 32 → 39");
    expect(en["health.vaxGuide.step5Live"]).toContain("registered vet's supervision");
    expect(te["health.vaxGuide.step5Live"]).toContain("రిజిస్టర్డ్ పశువైద్యుడి పర్యవేక్షణలోనే");
    expect(en["health.vaxGuide.step6"]).toContain("catch-up list on the batch's next handling day");
    expect(en["health.vaxGuide.step8"]).toContain("11, 18, 25, 30, 32, 39 or 53, then every 7 days");
    expect(en["health.vaxGuide.reason.notFit"]).toContain("fever or illness on a batch dose");
  });
});
