/**
 * planning-02 (domain-osmanabadi-telangana-9), independent check of the
 * report's Bakrid sentences. Every input below is a sentence the backend
 * engine actually produced (backend/app/simulation/explain.py and the run
 * warnings in engine.py) for the reference unit under one of the new
 * settings: the default rule, the 'all' scope, a minimum age of 0, 1 or 13
 * months, and an older saved scenario's 2-month hold. Each must translate
 * completely into Telugu, with every number kept and no English left over,
 * and stay byte-identical in English. The implementer's own test writes its
 * inputs by hand; these are taken from real runs so the two sides cannot
 * drift apart unnoticed.
 */

import { describe, expect, it } from "vitest";

import type { ReportSection } from "@/api/generated/models";
import { translate, type TFn } from "@/lib/i18n";

import { narrativeSectionText } from "./simulation-evidence-text";

const te: TFn = (key, vars) => translate("te", key, vars);
const en: TFn = (key, vars) => translate("en", key, vars);

// The reference unit's ten Bakrid months, as the backend labels them.
const MONTHS =
  "May 2027 (month 10), May 2028 (month 22), Apr 2029 (month 33), Apr 2030 (month 45), " +
  "Apr 2031 (month 57), Mar 2032 (month 68), Mar 2033 (month 80), Feb 2034 (month 91), " +
  "Feb 2035 (month 103), Feb 2036 (month 115)";

function sold(phrase: string, head: number): string {
  return `Bakrid pricing (+35% on the base rate) applies in ${MONTHS} to ${phrase}; ${head} such head sell inside them.`;
}

function telugu(key: string, paragraph: string): string {
  const section: ReportSection = { key, title: "Server heading", paragraphs: [paragraph] };
  const english = narrativeSectionText(section, en, "en");
  expect(english.paragraphs).toEqual([paragraph]);
  const result = narrativeSectionText(section, te, "te");
  expect(result.complete, paragraph).toBe(true);
  expect(result.paragraphs).toHaveLength(1);
  // Not a single English word survives in the Telugu sentence.
  expect(result.paragraphs[0], paragraph).not.toMatch(/[A-Za-z]/);
  return result.paragraphs[0];
}

describe("the backend's own Bakrid sentences in Telugu (planning-02, independent)", () => {
  it.each([
    ["defaults", "males at least 12 months old", 89, "కనీసం 12 నెలల వయస్సు ఉన్న మగ మేకలు"],
    ["scope all", "animals at least 12 months old", 117, "కనీసం 12 నెలల వయస్సు ఉన్న మేకలు"],
    ["minimum 0", "males of any age", 183, "ఏ వయస్సు మగ మేకలైనా"],
    ["minimum 0, scope all", "animals of any age", 211, "ఏ వయస్సు మేకలైనా"],
    ["minimum 1", "males at least 1 month old", 183, "కనీసం 1 నెలల వయస్సు ఉన్న మగ మేకలు"],
    ["minimum 13, scope all", "animals at least 13 months old", 13, "కనీసం 13 నెలల వయస్సు ఉన్న మేకలు"],
  ])("translates the sold-head sentence under %s", (_label, phrase, head, eligible) => {
    const text = telugu("revenue_mix", sold(phrase, head));
    expect(text).toContain(eligible);
    expect(text).toContain(`${head}`);
    expect(text).toContain("+35%");
    // Every festival month is still named, by its Telugu label.
    for (const index of [10, 22, 33, 45, 57, 68, 80, 91, 103, 115]) {
      expect(text).toContain(`(${index}వ నెల)`);
    }
  });

  it("translates the paragraph and both warnings of an older scenario's 2-month hold", () => {
    const none = telugu(
      "revenue_mix",
      `Bakrid pricing (+35% on the base rate) applies in ${MONTHS} to males at least 12 months old, but no such animal sells in those months — timing sales into the festival is the single largest pricing lever available.`,
    );
    expect(none).toContain("కనీసం 12 నెలల వయస్సు ఉన్న మగ మేకలు");
    expect(none).toContain("అలాంటివి ఏవీ అమ్మడం లేదు");

    const noEligible = telugu(
      "risks",
      "Bakrid pricing is on, but none of the animals it applies to (males at least 12 months old) sells in a festival month, so the premium adds nothing to this plan.",
    );
    expect(noEligible).toBe(
      translate("te", "simulation.narrative.festivalNoEligible", {
        eligible: translate("te", "simulation.narrative.eligibleMales", { age: "12" }),
      }),
    );

    const shortHold = telugu(
      "risks",
      "A festival hold of 2 month(s) holds no male: males finishing at 9 months need a hold of at least 3 months to be 12 months old at the festival.",
    );
    expect(shortHold).toBe(
      translate("te", "simulation.narrative.festivalShortHold", {
        hold: "2",
        saleAge: "9",
        needed: "3",
        minAge: "12",
      }),
    );
  });

  it("keeps every number of a short-hold warning under a raised minimum age", () => {
    const text = telugu(
      "risks",
      "A festival hold of 1 month(s) holds no male: males finishing at 9 months need a hold of at least 4 months to be 13 months old at the festival.",
    );
    for (const fact of ["1 నెలల పండుగ నిలుపుదల", "9 నెలలకు", "13 నెలల వయస్సుకు", "కనీసం 4 నెలలు"]) {
      expect(text).toContain(fact);
    }
  });

  it("does not pass an older server's pre-planning-02 sentence off as the new one", () => {
    // A result computed before planning-02 counted every head sold in the
    // festival months, 9-month finishers included. Its sentence is no longer
    // a template the client knows, so the Telugu report marks it incomplete
    // rather than presenting it as 'such head' of Qurbani age.
    const old = `Bakrid pricing (+35% on the base rate) applies in ${MONTHS}; 120 head sell inside them.`;
    const section: ReportSection = { key: "revenue_mix", title: "Revenue", paragraphs: [old] };
    const result = narrativeSectionText(section, te, "te");
    expect(result.complete).toBe(false);
    expect(result.paragraphs[0]).not.toContain(translate("te", "simulation.narrative.eligibleMales", { age: "12" }));
  });
});
