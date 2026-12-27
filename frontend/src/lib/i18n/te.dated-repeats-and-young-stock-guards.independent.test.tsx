/**
 * dated-repeats-and-young-stock-guards (independent tester): the crew-facing
 * words this cluster changed, in English and Telugu.
 *
 * - REQ-21: one timing sentence, repeated word for word in both next-due
 *   warnings (en and te alike), naming the 8th and the two-week floor, never
 *   the old 'from a week before that date' wording;
 * - Q17 / live-vaccine handling: the vaccination guide's step 3 carries the
 *   1-hour vial rule and a new needle for every goat in both languages;
 * - Q6: the kids' FMD spacing bullet and its deferral lines say FMD waits for
 *   next month's kids' round, the second-dose season bullet names 10 October;
 * - the server's next-due authorities read in Telugu, a typed one as typed.
 */

import { describe, expect, it } from "vitest";

import type { VaccineDeferralOut } from "@/api/generated/models";
import { translate, type Language } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { nextDueAuthorityLabel } from "@/lib/next-due-authority";
import { deferralText } from "@/lib/vaccine-deferrals";

const EN_SENTENCE =
  "The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose.";
const TE_SENTENCE =
  "ఆ తేదీ ఉన్న నెల బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్ ఈ మేకను లిస్టులో చూపిస్తుంది (తేదీ 8వ తారీఖు తర్వాత అయితే వచ్చే నెల రౌండ్), కానీ డోసు పడిన రెండు వారాల లోపు ఎప్పుడూ చూపించదు.";

function tFor(language: Language) {
  return (key: Parameters<typeof translate>[1], args?: Record<string, string | number>) =>
    translate(language, key, args);
}

function deferral(reason: string, overrides: Partial<VaccineDeferralOut> = {}): VaccineDeferralOut {
  return {
    animal_id: 7,
    animal_tag: "KID-7",
    programme: "FMD",
    reason,
    give_from: "2027-10-10",
    give_from_estimated: false,
    stored: true,
    deferred_on: "2027-06-03",
    detail: {},
    ...overrides,
  };
}

describe("the one timing sentence (REQ-21)", () => {
  it("is repeated word for word in both next-due warnings, in English and Telugu", () => {
    for (const key of ["health.form.nextDueShortWarning", "health.form.nextDueShortWarningOne"] as const) {
      expect(en[key]).toContain(EN_SENTENCE);
      expect(te[key]).toContain(TE_SENTENCE);
      // The old wording ('lists the animal from a week before that date') is gone.
      expect(en[key]).not.toContain("from a week before");
      expect(te[key]).not.toContain("వారం ముందు నుంచే");
    }
    expect(translate("te", "health.form.nextDueShortWarning", { days: 10 })).toContain("10 రోజులకే");
    expect(translate("en", "health.form.nextDueShortWarning", { days: 10 })).toContain("only 10 days");
  });
});

describe("the vaccination guide's live-vaccine handling", () => {
  // herd-vaccines-01-cadence re-baseline (pa-23 part 1): the vial and needle
  // rules moved from step 3 to step 5's bullets, one wording each.
  it("names the 1-hour vial rule and a new needle for every goat in both languages", () => {
    expect(en["health.vaxGuide.step5Live"]).toContain("within 1 hour (never after 2 hours)");
    expect(en["health.vaxGuide.step5Needle"]).toContain("a new needle for every goat");
    const live = te["health.vaxGuide.step5Live"] ?? "";
    expect(live).toContain("1 గంట లోపు");
    expect(live).toContain("2 గంటల తర్వాత");
    expect(te["health.vaxGuide.step5Needle"] ?? "").toContain("కొత్త సూది");
    for (const telugu of [live, te["health.vaxGuide.step5Needle"] ?? ""]) {
      expect(telugu).not.toMatch(/within|needle/);
    }
  });
});

describe("the kids' FMD spacing and the second-dose season", () => {
  it("says FMD waits for next month's kids' round, never the 7-day line, in Telugu", () => {
    for (const [variant, field, value] of [
      ["month_dose", "on", "2027-05-03"],
      ["month_listed", "due", "2027-05-01"],
      ["month_hold", "until", "2027-06-10"],
    ] as const) {
      const sample = deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant, [field]: value } });
      const telugu = deferralText(sample, tFor("te"), "te");
      expect(telugu).toMatch(/[\u0C00-\u0C7F]/);
      expect(telugu).not.toMatch(/\{\w+\}|undefined|null/);
      expect(telugu).not.toContain("7 రోజులు");
      expect(telugu).toContain("గాలికుంటు");
      const english = deferralText(sample, tFor("en"), "en");
      expect(english).not.toContain("7 days");
      expect(english).toContain("kids' round");
    }
  });

  it("names both juvenile vaccines when a season row carries none, and 10 October", () => {
    const sample = deferral("JUVENILE_SECOND_DOSE_SEASON", { programme: null });
    const english = deferralText(sample, tFor("en"), "en");
    expect(english).toContain("PPR");
    expect(english).toMatch(/goat pox/i);
    expect(english).toContain("June to September");
    const telugu = deferralText(sample, tFor("te"), "te");
    expect(telugu).toContain("PPR");
    expect(telugu).toContain("మేకల మశూచి");
    expect(telugu).toContain("జూన్ నుంచి సెప్టెంబర్");
    expect(en["health.vaxGuide.reason.secondDoseSeason"]).toContain("10 October");
    expect(te["health.vaxGuide.reason.secondDoseSeason"]).toContain("10 అక్టోబర్");
  });
});

describe("the server's next-due authorities", () => {
  it("reads each in Telugu and leaves a typed authority as typed", () => {
    const tTe = tFor("te");
    const tEn = tFor("en");
    for (const authority of [
      "Farm protocol: finisher ET",
      "Farm protocol: grower ET",
      "Farm protocol: dam not protected",
    ]) {
      expect(nextDueAuthorityLabel(authority, tEn)).toBe(authority);
      const telugu = nextDueAuthorityLabel(authority, tTe);
      expect(telugu).not.toBe(authority);
      expect(telugu).toMatch(/^ఫారం నియమం: /);
    }
    expect(nextDueAuthorityLabel("Dr. Rao (DVO Nizamabad)", tTe)).toBe("Dr. Rao (DVO Nizamabad)");
    // A near miss is a person's text, never mistaken for the protocol's.
    expect(nextDueAuthorityLabel("Farm protocol: finisher", tTe)).toBe("Farm protocol: finisher");
  });
});
