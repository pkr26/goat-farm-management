/**
 * dated-repeats-and-young-stock-guards: the words of its deferral lines and
 * its two round titles.
 *
 * - FMD_CLOSTRIDIAL_SPACING's kids' variants (register Q6: a kid listed for
 *   an ET step in a month gets its FMD the next month) read their own
 *   sentence with the detail the backend writes (services/vaccine_deferrals
 *   ._spacing: month_dose {on}, month_listed {due}, month_hold {until}), never
 *   the 7-day line with an empty date;
 * - the kids' second-dose season (JUVENILE_SECOND_DOSE_SEASON) names its
 *   vaccine and its step-1 bullet, in English and Telugu;
 * - the booster-and-repeat round and the second-dose round render the
 *   server's English title byte for byte (services/cadence.py) and a whole
 *   Telugu one.
 */

import { describe, expect, it } from "vitest";

import type { VaccineDeferralOut } from "@/api/generated/models";
import { formatDate } from "@/lib/format";
import { translate, type Language } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";

import { REASON_BULLET, REASON_BULLETS, deferralLine, deferralText } from "./vaccine-deferrals";

function tFor(language: Language) {
  return (key: Parameters<typeof translate>[1], args?: Record<string, string | number>) =>
    translate(language, key, args);
}

function deferral(reason: string, overrides: Partial<VaccineDeferralOut> = {}): VaccineDeferralOut {
  return {
    animal_id: 21,
    animal_tag: "KID-21",
    programme: "FMD",
    reason,
    give_from: "2027-06-10",
    give_from_estimated: false,
    stored: true,
    deferred_on: "2027-05-01",
    detail: {},
    ...overrides,
  };
}

function whole(text: string): void {
  expect(text).not.toMatch(/\{\w+\}/);
  expect(text).not.toMatch(/undefined|null|NaN/);
  expect(text.length).toBeGreaterThan(10);
}

describe("a kid's FMD after an ET step", () => {
  it("names next month's kids' round for a dose given this month", () => {
    const sample = deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant: "month_dose", on: "2027-05-03" } });
    const english = deferralText(sample, tFor("en"), "en");
    expect(english).toMatch(/^ET or tetanus dose on .+: a kid's FMD waits for next month's kids' round$/);
    expect(english).not.toContain("7 days");
    const telugu = deferralText(sample, tFor("te"), "te");
    whole(telugu);
    expect(telugu).toContain("వచ్చే నెల పిల్లల రౌండ్‌లో");
  });

  it("names the due day for an ET dose still listed, and the round day for the hold", () => {
    const listed = deferral("FMD_CLOSTRIDIAL_SPACING", {
      give_from_estimated: true,
      detail: { variant: "month_listed", kind: "round", task_id: 9, title_key: "young_stock_booster_round", due: "2027-05-01" },
    });
    const held = deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant: "month_hold", until: "2027-06-10" } });
    for (const language of ["en", "te"] as const) {
      for (const sample of [listed, held]) {
        const text = deferralText(sample, tFor(language), language);
        whole(text);
        whole(deferralLine(sample, tFor(language), language));
      }
    }
    expect(deferralText(listed, tFor("en"), "en")).toContain("next month's kids' round");
    expect(deferralText(held, tFor("en"), "en")).toMatch(/waits for the kids' round on .+\d/);
    // The herd lists keep the 7-day lines.
    expect(
      deferralText(deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant: "dose", on: "2027-05-03" } }), tFor("en"), "en"),
    ).toContain("FMD waits 7 days after it");
  });
});

describe("the kids' second-dose season", () => {
  it("names the vaccine and its bullet, in both languages", () => {
    const sample = deferral("JUVENILE_SECOND_DOSE_SEASON", { programme: "Goat Pox", give_from: "2027-10-10" });
    // Repair 1 (R39): any goat whose first dose was under 6 months, and a camp
    // or outbreak team's dose already given is ticked 'Vaccinated anyway'.
    expect(deferralText(sample, tFor("en"), "en")).toBe(
      "A second Goat Pox dose after a first one under 6 months: never given from June to September (a camp or outbreak team's dose already given: tick 'Vaccinated anyway')",
    );
    const telugu = deferralText(sample, tFor("te"), "te");
    whole(telugu);
    expect(telugu).toContain("మేకల మశూచి");
    expect(REASON_BULLET.JUVENILE_SECOND_DOSE_SEASON).toBe("health.vaxGuide.reason.secondDoseSeason");
    // Before the last bullet, which closes the list with a full stop.
    expect(REASON_BULLETS.at(-2)).toBe("health.vaxGuide.reason.secondDoseSeason");
    expect(en["health.vaxGuide.reason.secondDoseSeason"]).toContain("10 October");
    expect(te["health.vaxGuide.reason.secondDoseSeason"]).toContain("10 అక్టోబర్");
    whole(deferralText(deferral("JUVENILE_SECOND_DOSE_SEASON", { programme: null }), tFor("en"), "en"));
  });
});

describe("the dated-repeats round titles", () => {
  const booster = {
    title:
      "Booster and repeat round (June 2027): Enterotoxaemia (ET) — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)",
    title_key: "young_stock_booster_round",
    title_args: { components: ["Enterotoxaemia (ET)"], month: "June", year: 2027 },
  };
  const second = {
    title:
      "Kids' second PPR and goat pox at 7 months (October 2027): PPR, Goat Pox — listed kids only (first dosed young; a kid missing one of them gets its first dose)",
    title_key: "young_stock_second_dose_round",
    title_args: { components: ["PPR", "Goat Pox"], age_months: 7, month: "October", year: 2027 },
  };

  it("renders the server's English titles byte for byte", () => {
    expect(resolveTaskTitle(booster, "en")).toBe(booster.title);
    expect(resolveTaskTitle(second, "en")).toBe(second.title);
  });

  it("renders whole Telugu titles", () => {
    const teBooster = resolveTaskTitle(booster, "te");
    const teSecond = resolveTaskTitle(second, "te");
    for (const text of [teBooster, teSecond]) {
      whole(text);
      expect(text).toMatch(/[\u0C00-\u0C7F]/);
      expect(text).not.toMatch(/listed|Booster|second/);
    }
    expect(teBooster).toContain("మళ్లీ వేసే");
    expect(teSecond).toContain("7 నెలలకు");
    expect(teSecond).toContain("అక్టోబర్ 2027");
  });
});

describe("repair 1: a Bakrid sale male's FMD first, and an unknown spacing variant", () => {
  it("names his FMD dose's day, or the days his FMD is due, in both languages", () => {
    const given = deferral("FMD_CLOSTRIDIAL_SPACING", {
      programme: "Enterotoxaemia (ET)",
      detail: { variant: "fmd_first_dose", fmd_on: "2028-03-02", festival: "2028-05-05" },
    });
    const due = deferral("FMD_CLOSTRIDIAL_SPACING", {
      programme: "Enterotoxaemia (ET)",
      give_from_estimated: true,
      detail: { variant: "fmd_first_due", fmd_due: "2028-03-01", fmd_by: "2028-03-05", festival: "2028-05-05" },
    });
    expect(deferralText(given, tFor("en"), "en")).toBe(
      translate("en", "health.deferral.spacingFmdFirstDose", { fmd_on: formatDate("2028-03-02", "en") }),
    );
    expect(deferralText(due, tFor("en"), "en")).toBe(
      translate("en", "health.deferral.spacingFmdFirstDue", {
        fmd_due: formatDate("2028-03-01", "en"),
        fmd_by: formatDate("2028-03-05", "en"),
      }),
    );
    for (const language of ["en", "te"] as const) {
      for (const sample of [given, due]) {
        whole(deferralText(sample, tFor(language), language));
        whole(deferralLine(sample, tFor(language), language));
      }
    }
    expect(deferralText(due, tFor("te"), "te")).toContain("బక్రీద్ అమ్మకం మేక");
  });

  it("keeps the 7-day line for 'dose' and reads an unknown variant as the generic line", () => {
    const dose = deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant: "dose", on: "2027-05-03" } });
    expect(deferralText(dose, tFor("en"), "en")).toBe(
      translate("en", "health.deferral.spacingDose", { on: formatDate("2027-05-03", "en") }),
    );
    const unknown = deferral("FMD_CLOSTRIDIAL_SPACING", { detail: { variant: "a_newer_variant" } });
    for (const language of ["en", "te"] as const) {
      expect(deferralText(unknown, tFor(language), language)).toBe(
        translate(language, "health.deferral.unknown", { reason: "FMD_CLOSTRIDIAL_SPACING" }),
      );
    }
    // A row with no variant at all (none the server writes) keeps the reason's
    // own 7-day line (vaccine-deferrals.test.ts: every reason has its sentence).
    expect(deferralText(deferral("FMD_CLOSTRIDIAL_SPACING"), tFor("en"), "en")).toBe(
      translate("en", "health.deferral.spacingDose", { on: "" }),
    );
  });
});
