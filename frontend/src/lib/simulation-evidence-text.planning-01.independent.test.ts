/**
 * Independent tests for planning-01 (x-time-money-units-1): the backend now
 * names Bakrid months by calendar month, "May 2027 (month 7)", in the revenue
 * paragraph and in a user list's caveat (backend market.festival_month_labels:
 * English three-letter month, year, simulation-month number). Every month
 * name, three-digit month numbers, the 2039 double Bakrid and long lists must
 * translate completely into Telugu and stay byte-identical in English.
 */

import { describe, expect, it } from "vitest";

import type { ReportSection } from "@/api/generated/models";
import { translate, type TFn } from "@/lib/i18n";

import { narrativeSectionText } from "./simulation-evidence-text";

const te: TFn = (key, vars) => translate("te", key, vars);
const en: TFn = (key, vars) => translate("en", key, vars);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function teMonth(year: number, month: number): string {
  return new Intl.DateTimeFormat("te-IN", { month: "short", year: "numeric", timeZone: "UTC" }).format(
    new Date(Date.UTC(year, month - 1, 1)),
  );
}

function section(key: string, paragraph: string): ReportSection {
  return { key, title: "Server heading", paragraphs: [paragraph] };
}

describe("narrative Bakrid calendar labels (planning-01, independent)", () => {
  it.each(MONTHS.map((name, index) => [name, index + 1] as const))(
    "translates %s in the revenue paragraph",
    (name, month) => {
      const paragraph =
        `Bakrid pricing (+35% on the base rate) applies in ${name} 2031 (month 57), ` +
        // planning-02 names who the price applies to.
        "Mar 2032 (month 68) to males at least 12 months old; 12 such head sell inside them.";
      const result = narrativeSectionText(section("revenue_mix", paragraph), te, "te");
      expect(result.complete).toBe(true);
      expect(result.paragraphs[0]).toContain(`${teMonth(2031, month)} (57వ నెల)`);
      expect(result.paragraphs[0]).toContain(`${teMonth(2032, 3)} (68వ నెల)`);
      expect(result.paragraphs[0]).not.toMatch(/\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b/);
      expect(narrativeSectionText(section("revenue_mix", paragraph), en, "en").paragraphs[0]).toBe(
        paragraph,
      );
    },
  );

  it("translates the 2039 double Bakrid and three-digit months when no animal sells then", () => {
    const paragraph =
      "Bakrid pricing (+35% on the base rate) applies in Jan 2039 (month 150), Dec 2039 (month 161), " +
      "Dec 2040 (month 173) to males at least 12 months old, but no such animal sells in those " +
      "months — timing sales into the festival is the single largest pricing lever available.";
    const result = narrativeSectionText(section("revenue_mix", paragraph), te, "te");
    expect(result.complete).toBe(true);
    expect(result.paragraphs[0]).toContain(
      `${teMonth(2039, 1)} (150వ నెల), ${teMonth(2039, 12)} (161వ నెల), ${teMonth(2040, 12)} (173వ నెల)`,
    );
    expect(result.paragraphs[0]).toContain("35");
  });

  it("translates the custom-list caveat with every month it names", () => {
    const labels = MONTHS.map((name, index) => `${name} 2027 (month ${index + 3})`).join(", ");
    const warning = `Custom festival months are tied to ${labels}; re-check them after moving the start month.`;
    const result = narrativeSectionText(section("risks", warning), te, "te");
    expect(result.complete).toBe(true);
    expect(result.paragraphs[0]).toContain("మళ్లీ సరిచూడండి");
    for (let month = 1; month <= 12; month += 1)
      expect(result.paragraphs[0]).toContain(`${teMonth(2027, month)} (${month + 2}వ నెల)`);
    expect(narrativeSectionText(section("risks", warning), en, "en").paragraphs[0]).toBe(warning);
  });

  it("does not half-translate a paragraph whose month label is not a calendar month", () => {
    // An old backend's wording ("in months 10, 22") must fall back as a whole,
    // never be shown with a broken month list.
    const old =
      "Bakrid pricing (+35% on the base rate) applies in months 10, 22; 12 head sell inside them.";
    const result = narrativeSectionText(section("revenue_mix", old), te, "te");
    expect(result.complete).toBe(false);
    expect(result.paragraphs[0]).not.toContain("simulation.narrative.");
  });
});

describe("narrative Bakrid calendar labels past 2200 (planning-01 round 4, independent)", () => {
  // Round 3: the backend now names every month a valid run reaches, and the
  // latest valid run (start 2200-12, 240 months) reaches Nov 2220. Those
  // labels must translate completely too, not fall back to the untranslated
  // English report.
  const LATE = "Dec 2200 (month 1), Jan 2201 (month 2), Nov 2220 (month 240)";

  it("translates the revenue paragraph of the latest valid run", () => {
    const paragraph = `Bakrid pricing (+35% on the base rate) applies in ${LATE} to males at least 12 months old; 7 such head sell inside them.`;
    const result = narrativeSectionText(section("revenue_mix", paragraph), te, "te");
    expect(result.complete).toBe(true);
    expect(result.paragraphs[0]).toContain(
      `${teMonth(2200, 12)} (1వ నెల), ${teMonth(2201, 1)} (2వ నెల), ${teMonth(2220, 11)} (240వ నెల)`,
    );
    expect(result.paragraphs[0]).not.toMatch(/\b(?:Jan|Nov|Dec)\b/);
    expect(narrativeSectionText(section("revenue_mix", paragraph), en, "en").paragraphs[0]).toBe(
      paragraph,
    );
  });

  it("translates the custom-list caveat of the latest valid run", () => {
    const warning = `Custom festival months are tied to ${LATE}; re-check them after moving the start month.`;
    const result = narrativeSectionText(section("risks", warning), te, "te");
    expect(result.complete).toBe(true);
    expect(result.paragraphs[0]).toContain(`${teMonth(2220, 11)} (240వ నెల)`);
    expect(narrativeSectionText(section("risks", warning), en, "en").paragraphs[0]).toBe(warning);
  });
});
