/**
 * planning-02: the report's Bakrid sentences name who the premium is paid
 * for (backend market.festival_eligibility_phrase: "males at least 12 months
 * old", "animals at least 13 months old", "males of any age", "animals of any
 * age") and count only the head sold at it; two new warnings say when the
 * premium reaches no animal and when the hold is too short to carry a
 * finisher to the minimum age; and 'Use farm records' names the sales it
 * strips the premium from. Each must translate completely into Telugu, and
 * stay byte-identical in English.
 */

import { describe, expect, it } from "vitest";

import type { CalibrationEvidence, ReportSection } from "@/api/generated/models";
import { translate, type TFn } from "@/lib/i18n";

import { calibrationEvidenceText, narrativeSectionText } from "./simulation-evidence-text";

const te: TFn = (key, vars) => translate("te", key, vars);
const en: TFn = (key, vars) => translate("en", key, vars);

function section(key: string, paragraph: string): ReportSection {
  return { key, title: "Server heading", paragraphs: [paragraph] };
}

function teluguOf(key: string, paragraph: string): string {
  const result = narrativeSectionText(section(key, paragraph), te, "te");
  expect(result.complete, paragraph).toBe(true);
  expect(narrativeSectionText(section(key, paragraph), en, "en").paragraphs[0]).toBe(paragraph);
  return result.paragraphs[0];
}

const MONTHS = "May 2027 (month 10), May 2028 (month 22)";

describe("the Bakrid sentences at Qurbani age (planning-02)", () => {
  it.each([
    ["males at least 12 months old", "కనీసం 12 నెలల వయస్సు ఉన్న మగ మేకలు"],
    ["animals at least 13 months old", "కనీసం 13 నెలల వయస్సు ఉన్న మేకలు"],
    ["males at least 1 month old", "కనీసం 1 నెలల వయస్సు ఉన్న మగ మేకలు"],
    ["males of any age", "ఏ వయస్సు మగ మేకలైనా"],
    ["animals of any age", "ఏ వయస్సు మేకలైనా"],
  ])("names %s in both festival sentences", (phrase, telugu) => {
    const sold = teluguOf(
      "revenue_mix",
      `Bakrid pricing (+35% on the base rate) applies in ${MONTHS} to ${phrase}; 89 such head sell inside them.`,
    );
    expect(sold).toContain(telugu);
    expect(sold).toContain("89");
    expect(sold).toContain("+35%");
    expect(sold).not.toMatch(/males|animals|month/);
    const none = teluguOf(
      "revenue_mix",
      `Bakrid pricing (+35% on the base rate) applies in ${MONTHS} to ${phrase}, but no such animal sells in those months — timing sales into the festival is the single largest pricing lever available.`,
    );
    expect(none).toContain(telugu);
    expect(none).toContain("అలాంటివి ఏవీ అమ్మడం లేదు");
  });

  it("translates both warnings with every number", () => {
    const noEligible = teluguOf(
      "risks",
      "Bakrid pricing is on, but none of the animals it applies to (males at least 12 months old) sells in a festival month, so the premium adds nothing to this plan.",
    );
    expect(noEligible).toContain("కనీసం 12 నెలల వయస్సు ఉన్న మగ మేకలు");
    expect(noEligible).toContain("ఏ పండుగ నెలలోనూ అమ్మడం లేదు");
    const shortHold = teluguOf(
      "risks",
      "A festival hold of 2 month(s) holds no male: males finishing at 9 months need a hold of at least 3 months to be 12 months old at the festival.",
    );
    for (const fact of ["2 నెలల పండుగ నిలుపుదల", "9 నెలలకు", "12 నెలల వయస్సుకు", "కనీసం 3 నెలలు"]) {
      expect(shortHold).toContain(fact);
    }
  });

  it("never half-translates an unknown phrase for who the premium applies to", () => {
    const odd =
      `Bakrid pricing (+35% on the base rate) applies in ${MONTHS} to bucks of any breed; 3 such head sell inside them.`;
    expect(narrativeSectionText(section("revenue_mix", odd), te, "te").complete).toBe(false);
  });

  it("translates the calibration's two evidence lines by their exact sentences", () => {
    const evidence = (path: string, method: string): CalibrationEvidence => ({
      path,
      previous_value: 370,
      calibrated_value: 400,
      sample_size: 5,
      confidence: "low",
      method,
      source: "animals/weight_records",
      period_start: "2025-06-15",
      period_end: "2026-06-15",
    });
    const sale = calibrationEvidenceText(
      evidence(
        "sales.meat_price_per_kg",
        "Median sale amount divided by latest pre-sale recorded live weight, scaled by the mean of the fitted seasonal curve when available (Bakrid-month sales of the animals the Bakrid price applies to deflated to the plain market level when festival pricing will re-apply the premium)",
      ),
      te,
      "te",
    );
    expect(sale.method).toBe(te("simulation.evidence.method.salePrice"));
    const cull = calibrationEvidenceText(
      evidence(
        "sales.cull_buck_price_per_kg",
        "Median cull sale amount divided by latest pre-sale live weight (Bakrid-month culls the Bakrid price applies to deflated to the plain market level when festival pricing will re-apply the premium)",
      ),
      te,
      "te",
    );
    expect(cull.method).toBe(te("simulation.evidence.method.cullPrice"));
  });
});
