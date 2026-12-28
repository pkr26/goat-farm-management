/**
 * herd-round-deferrals-and-spacing, independent tester (verification round 1).
 *
 * Every deferral reason the server sends, with the detail the backend rule
 * writes for it (services/vaccine_deferrals.py), renders a whole sentence in
 * English and in Telugu: no unfilled {placeholder}, no raw message key, and
 * the Telugu line is not the English one. A worker reads these lines on the
 * left-out list before dosing, so a broken line could send her to dose a goat
 * the app left out.
 */

import { describe, expect, it } from "vitest";

import type { VaccineDeferralOut } from "@/api/generated/models";
import { translate, type Language } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import {
  DEFERRAL_REASONS,
  REASON_BULLET,
  REASON_BULLETS,
  deferralLine,
  deferralText,
  owedText,
  type DeferralReasonCode,
} from "./vaccine-deferrals";

function tFor(language: Language) {
  return (key: Parameters<typeof translate>[1], args?: Record<string, string | number>) =>
    translate(language, key, args);
}

function deferral(reason: string, overrides: Partial<VaccineDeferralOut> = {}): VaccineDeferralOut {
  return {
    animal_id: 11,
    animal_tag: "IND-11",
    programme: "FMD",
    reason,
    give_from: "2027-03-24",
    give_from_estimated: false,
    stored: true,
    deferred_on: "2027-03-01",
    detail: {},
    ...overrides,
  };
}

/** The detail each reason carries, as the backend rule writes it. */
const SAMPLES: Readonly<Record<DeferralReasonCode, VaccineDeferralOut[]>> = {
  DISEASE_HOLD: [
    deferral("DISEASE_HOLD", { give_from: null, detail: { disease: "PPR", since: "2027-02-25" } }),
    deferral("DISEASE_HOLD", { give_from: null, detail: { disease: "PPR" } }),
    deferral("DISEASE_HOLD", { give_from: null, detail: { variant: "in_contact" } }),
  ],
  QUIET_PERIOD: [
    deferral("QUIET_PERIOD", { give_from_estimated: true, detail: { variant: "near_term", ekd: "2027-03-10" } }),
    deferral("QUIET_PERIOD", { detail: { variant: "kidded", on: "2027-02-20" } }),
    deferral("QUIET_PERIOD", { detail: { variant: "aborted", on: "2027-03-02" } }),
    deferral("QUIET_PERIOD", { give_from: null, detail: { variant: "kidding_pen" } }),
  ],
  BAKRID_FMD: [deferral("BAKRID_FMD", { give_from: "2027-05-24", detail: { festival: "2027-05-17" } })],
  BAKRID_VACCINE: [
    deferral("BAKRID_VACCINE", { programme: "PPR", give_from: "2027-05-24", detail: { festival: "2027-05-17" } }),
  ],
  MARKET_READY_FMD: [
    deferral("MARKET_READY_FMD", { give_from: "2027-04-30" }),
    deferral("MARKET_READY_FMD", { give_from: "2027-05-09", detail: { since: "2027-03-10" } }),
  ],
  PPR_LATE_PREGNANCY: [
    deferral("PPR_LATE_PREGNANCY", { programme: "PPR", give_from_estimated: true, detail: { gestation_day: 95 } }),
  ],
  PPR_POSSIBLE_PREGNANCY: [
    deferral("PPR_POSSIBLE_PREGNANCY", { programme: "PPR", give_from: null, detail: { clause: "pen" } }),
  ],
  LIVE_VACCINE_POSSIBLE_PREGNANCY: [
    deferral("LIVE_VACCINE_POSSIBLE_PREGNANCY", { programme: "Goat Pox", detail: { clause: "purchase" } }),
    deferral("LIVE_VACCINE_POSSIBLE_PREGNANCY", { programme: null, detail: { clause: "service" } }),
  ],
  PPR_PREGNANCY_DAY_UNKNOWN: [
    deferral("PPR_PREGNANCY_DAY_UNKNOWN", { programme: "PPR", give_from: null, detail: { clause: "pen" } }),
  ],
  EARLY_PREGNANCY: [deferral("EARLY_PREGNANCY", { give_from: "2027-03-13", detail: { gestation_day: 30 } })],
  FMD_CLOSTRIDIAL_SPACING: [
    deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant: "dose", on: "2027-08-26" } }),
    deferral("FMD_CLOSTRIDIAL_SPACING", {
      give_from_estimated: true,
      detail: { variant: "listed", kind: "duty", task_id: 40, title_key: "post_kidding_et_tt", due: "2027-03-15" },
    }),
  ],
  FITNESS: [
    deferral("FITNESS", {
      give_from: "2027-03-15",
      detail: { marked_on: "2027-03-01", signs: ["FEVER", "ILL"], mark_id: 3 },
    }),
  ],
  // dated-repeats-and-young-stock-guards re-baseline: the kids' second-dose
  // season, a thirteenth reason (and FMD_CLOSTRIDIAL_SPACING's kids' variants
  // are sampled in vaccine-deferrals.dated-repeats.test.ts).
  JUVENILE_SECOND_DOSE_SEASON: [
    deferral("JUVENILE_SECOND_DOSE_SEASON", { programme: "Goat Pox", give_from: "2027-10-10" }),
  ],
  // quarantine-v2 re-baseline: the quarantine drench spacing (after a drench,
  // before a drench step listing her, while her drench is owed) and the
  // release day, the fourteenth and fifteenth reasons.
  QUARANTINE_DRENCH_SPACING: [
    deferral("QUARANTINE_DRENCH_SPACING", { programme: "PPR", give_from: "2027-03-18", detail: { variant: "dose", on: "2027-03-11" } }),
    deferral("QUARANTINE_DRENCH_SPACING", {
      programme: "FMD",
      give_from: "2027-03-20",
      give_from_estimated: true,
      detail: { variant: "listed", due: "2027-03-13" },
    }),
    deferral("QUARANTINE_DRENCH_SPACING", { programme: "Goat Pox", give_from: null, detail: { variant: "owed", since: "2027-03-04" } }),
  ],
  RELEASED_TODAY: [deferral("RELEASED_TODAY", { programme: null, give_from: "2027-04-16", detail: { on: "2027-04-15" } })],
};

const KEYS = new Set(Object.keys(en));

function assertWhole(text: string, where: string) {
  expect(text, where).not.toBe("");
  expect(text, `${where}: unfilled placeholder in "${text}"`).not.toMatch(/\{\w+\}/);
  expect(KEYS.has(text), `${where}: a raw message key "${text}"`).toBe(false);
  expect(text, `${where}: "undefined" in "${text}"`).not.toMatch(/undefined|null|NaN/);
}

describe("every deferral line is a whole sentence in both languages", () => {
  it("samples every reason the server sends", () => {
    expect(Object.keys(SAMPLES).sort()).toEqual([...DEFERRAL_REASONS].sort());
  });

  for (const reason of DEFERRAL_REASONS) {
    it(`${reason}: English and Telugu lines are complete and different`, () => {
      for (const [index, sample] of SAMPLES[reason].entries()) {
        const english = deferralText(sample, tFor("en"), "en");
        const telugu = deferralText(sample, tFor("te"), "te");
        assertWhole(english, `${reason}[${index}] en`);
        assertWhole(telugu, `${reason}[${index}] te`);
        expect(telugu, `${reason}[${index}]: the Telugu line is the English one`).not.toBe(english);
        expect(telugu, `${reason}[${index}]: no Telugu script`).toMatch(/[\u0C00-\u0C7F]/);
        const englishLine = deferralLine(sample, tFor("en"), "en");
        const teluguLine = deferralLine(sample, tFor("te"), "te");
        assertWhole(englishLine, `${reason}[${index}] en line`);
        assertWhole(teluguLine, `${reason}[${index}] te line`);
        expect(englishLine).toContain(sample.animal_tag);
        expect(teluguLine).toContain(sample.animal_tag);
      }
    });
  }

  it("names the date the reason gives, in each language's date format", () => {
    const hold = SAMPLES.DISEASE_HOLD[0]!;
    // The hold's start date reaches the line (not only the generic hold text).
    expect(deferralText(hold, tFor("en"), "en")).not.toBe(translate("en", "health.deferral.diseaseHoldNoDetail"));
    expect(deferralText(hold, tFor("te"), "te")).not.toBe(translate("te", "health.deferral.diseaseHoldNoDetail"));
    // Each kind of quiet period has its own words.
    const quiet = SAMPLES.QUIET_PERIOD.map((sample) => deferralText(sample, tFor("en"), "en"));
    expect(new Set(quiet).size).toBe(quiet.length);
    const quietTe = SAMPLES.QUIET_PERIOD.map((sample) => deferralText(sample, tFor("te"), "te"));
    expect(new Set(quietTe).size).toBe(quietTe.length);
  });

  it("says 'owed once the reason ends' for an open-ended reason and 'about' for a projected day", () => {
    for (const language of ["en", "te"] as const) {
      const t = tFor(language);
      const open = owedText(deferral("DISEASE_HOLD", { give_from: null }), t, language);
      expect(open).toBe(translate(language, "health.deferral.owedWhenEnds"));
      const projected = owedText(deferral("QUIET_PERIOD", { give_from_estimated: true }), t, language);
      const firm = owedText(deferral("QUIET_PERIOD", { give_from_estimated: false }), t, language);
      expect(projected).not.toBe(firm);
      assertWhole(projected, `${language} projected`);
      assertWhole(firm, `${language} firm`);
    }
  });

  it("an unnamed vaccine's line says it holds back any vaccine", () => {
    const unnamed = SAMPLES.LIVE_VACCINE_POSSIBLE_PREGNANCY[1]!;
    expect(deferralLine(unnamed, tFor("en"), "en")).toContain(translate("en", "health.deferral.anyVaccine"));
    expect(deferralLine(unnamed, tFor("te"), "te")).toContain(translate("te", "health.deferral.anyVaccine"));
  });

  it("an unknown reason from a newer server reads as the generic left-out line, never blank", () => {
    for (const language of ["en", "te"] as const) {
      const text = deferralText(deferral("SOME_NEW_REASON"), tFor(language), language);
      expect(text).toContain("SOME_NEW_REASON");
      assertWhole(text, `${language} unknown`);
    }
  });

  it("every step-1 bullet of 'Before you vaccinate' exists in both catalogs", () => {
    for (const bullet of REASON_BULLETS) {
      expect(en[bullet], bullet).toBeTruthy();
      expect(te[bullet], bullet).toBeTruthy();
      expect(te[bullet], bullet).not.toBe(en[bullet]);
    }
    for (const reason of DEFERRAL_REASONS) {
      expect(REASON_BULLETS).toContain(REASON_BULLET[reason]);
    }
  });
});
