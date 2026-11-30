/**
 * breeding-09 (fe-livestock-7): who sired a breeding record.
 *
 * buck_id is NULL for an AI / AI_SEXED service (the sire is the semen buck
 * named on the straw, when it was written down), and breeding-01's off-farm
 * pregnancies keep method NATURAL with no herd buck. The register used to
 * print `Buck #${buck_id}` and link `/animals/${buck_id}` for every record,
 * so such a record read "Buck #null" and opened /animals/null.
 */

import { describe, expect, it } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { translate, type Language, type TFn } from "@/lib/i18n";

import { sireDisplay } from "./breeding-sire";

type SireFields = Pick<
  BreedingRecordOut,
  "buck_id" | "buck_tag" | "method" | "semen_sire_name"
>;

const HERD: SireFields = { buck_id: 20, buck_tag: "G-020", method: "NATURAL", semen_sire_name: null };

function tFor(language: Language): TFn {
  return (key, vars) => translate(language, key, vars);
}

function show(overrides: Partial<SireFields>, language: Language = "en") {
  return sireDisplay({ ...HERD, ...overrides }, tFor(language), language);
}

describe("sireDisplay", () => {
  it("links a herd buck by his tag, with no method chip for natural cover", () => {
    expect(show({})).toEqual({
      kind: "herd",
      label: "G-020",
      href: "/animals/20",
      methodLabel: null,
    });
  });

  it("keeps the 'Buck #id' fallback, linked, for a herd buck without a tag", () => {
    expect(show({ buck_tag: null })).toEqual({
      kind: "herd",
      label: "Buck #20",
      href: "/animals/20",
      methodLabel: null,
    });
  });

  it("names the semen buck of an AI record and links nowhere", () => {
    const sire = show({ buck_id: null, buck_tag: null, method: "AI", semen_sire_name: "Boer straw 114" });
    expect(sire).toEqual({
      kind: "semen",
      label: "Boer straw 114",
      href: null,
      methodLabel: "AI",
    });
    expect(sire.label).not.toContain("null");
  });

  it("says the semen buck was not recorded when an AI record names none", () => {
    expect(show({ buck_id: null, buck_tag: null, method: "AI_SEXED", semen_sire_name: null })).toEqual({
      kind: "semen",
      label: "Semen buck not recorded",
      href: null,
      methodLabel: "AI (sexed)",
    });
  });

  it("treats a blank semen buck name as not recorded", () => {
    expect(show({ buck_id: null, buck_tag: null, method: "AI", semen_sire_name: "   " }).label).toBe(
      "Semen buck not recorded",
    );
  });

  it("shows an off-farm buck, unlinked, for a natural service with no herd buck", () => {
    // breeding-01's pregnancy from an unrecorded service keeps method
    // NATURAL and buck_id NULL.
    expect(show({ buck_id: null, buck_tag: null, method: "NATURAL" })).toEqual({
      kind: "offFarm",
      label: "Off-farm buck",
      href: null,
      methodLabel: null,
    });
  });

  it("keeps the herd buck's link and adds the method chip for an AI record with a herd buck", () => {
    expect(show({ method: "AI" })).toEqual({
      kind: "herd",
      label: "G-020",
      href: "/animals/20",
      methodLabel: "AI",
    });
  });

  it("resolves every label in Telugu", () => {
    expect(show({ buck_id: null, buck_tag: null, method: "AI", semen_sire_name: null }, "te")).toEqual({
      kind: "semen",
      label: "వీర్యం ఇచ్చిన మగ మేక పేరు నమోదు కాలేదు",
      href: null,
      methodLabel: "AI",
    });
    expect(show({ buck_id: null, buck_tag: null, method: "NATURAL" }, "te").label).toBe("బయటి మగ మేక");
    expect(show({ buck_tag: null }, "te").label).toBe("మగ మేక #20");
  });
});
