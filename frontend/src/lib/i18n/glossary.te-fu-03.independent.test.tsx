/**
 * te-fu-03 independent verification (round 1): the glossary's weaning and
 * deworming patterns, applied to the catalogs by the spec's own regexes
 * rather than by glossary.test.ts's rule table.
 *
 * - Weaning: the bare stem మాన is inside అనుమానం ('suspicion'), so every
 *   English string about weaning must carry a real weaning form in Telugu
 *   (/మాన(?:ిన|్పి|్ప|ే|క)/u), never only a suspicion.
 * - Deworming: పురుగుల మందు alone is insecticide in every spacing; no Telugu
 *   value or enum label may say it, while the canonical నులిపురుగుల మందు may.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import te from "./te";
import { TE_CORE_TERMS } from "./te-glossary";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const KEYS = Object.keys(EN) as MessageKey[];

/** The spec's weaning pattern (te-fu-03 item 4). */
const WEAN = /మాన(?:ిన|్పి|్ప|ే|క)/u;
/** The spec's widened insecticide pattern (te-fu-03 item 4). */
const INSECTICIDE = /(?<!నులి)పురుగు(?:ల)?\s*మందు/u;

const ENUM_SOURCE = readFileSync(join(import.meta.dirname, "..", "enum-labels.ts"), "utf8");
/** Every Telugu string literal in enum-labels.ts. */
const ENUM_TELUGU = [...ENUM_SOURCE.matchAll(/"([^"]*[ఀ-౿][^"]*)"/gu)].map((match) => match[1]!);

describe("the weaning word (te-fu-03)", () => {
  it("carries a real weaning form in every Telugu string whose English is about weaning", () => {
    const sources = KEYS.filter((key) => /\bwean(?:s|ed|ing|ers?)?\b/i.test(EN[key]));
    expect(sources.length).toBeGreaterThan(5);
    const problems = sources
      .filter((key) => TE[key] !== undefined && !WEAN.test(TE[key]!))
      .map((key) => `${key}: ${TE[key]}`);
    expect(problems).toEqual([]);
  });

  it("is not passed by suspicion or the other words that hold the stem మాన", () => {
    for (const word of [
      "పిల్లల అనుమానం",
      "పొదుగు వాపు అనుమానం",
      "అనుమానించారు",
      "అనుమానిత కేసు",
      "సమానంగా పంచండి",
      "మానవ వనరులు",
      "విమానం",
    ]) {
      expect(word, word).toContain("మాన");
      expect(WEAN.test(word), word).toBe(false);
    }
    for (const word of ["పాలు మాన్పించండి", "పాలు మానిన పిల్ల", "పాలు మానే వయసు", "పాలు మానక ముందు", "పాలు మాన్పడం"]) {
      expect(WEAN.test(word), word).toBe(true);
    }
  });
});

describe("the deworming word (te-fu-03)", () => {
  const { deworm } = TE_CORE_TERMS;

  it("rejects the insecticide word in each spelling, and the pattern catches each one", () => {
    for (const variant of ["పురుగుల మందు", "పురుగు మందు", "పురుగుమందు", "పురుగులమందు"]) {
      expect(deworm.rejected, variant).toContain(variant);
    }
    for (const word of [
      ...deworm.rejected,
      "పురుగుమందుల ఖర్చు",
      "పురుగు  మందు",
      "పురుగుల మందులు",
      "టీకా లేదా పురుగుమందు",
    ]) {
      expect(INSECTICIDE.test(word), word).toBe(true);
    }
    for (const word of [deworm.word, `${deworm.word}లు`, `${deworm.word}ల ఖర్చు`, "పురుగుల పరీక్ష", "మందు"]) {
      expect(INSECTICIDE.test(word), word).toBe(false);
    }
    // The canonical word is never one of the rejected spellings.
    expect(deworm.rejected).not.toContain(deworm.word);
    expect(deworm.rejected).not.toContain(deworm.alternative);
  });

  it("appears in no Telugu catalog value and no enum label in any rejected spelling", () => {
    const problems = KEYS.filter((key) => INSECTICIDE.test(TE[key] ?? "")).map((key) => `${key}: ${TE[key]}`);
    expect(ENUM_TELUGU.length).toBeGreaterThan(50);
    for (const literal of ENUM_TELUGU) if (INSECTICIDE.test(literal)) problems.push(`enum-labels.ts: ${literal}`);
    expect(problems).toEqual([]);
  });

  it("is what the health record type, the duty chip and the programme say", () => {
    expect(ENUM_SOURCE).toContain(`DEWORMING: "${deworm.word}"`);
    expect(TE["taskGen.programme.deworming"]).toBe(deworm.word);
  });

  it("is stated in te.ts's header comment, with the insecticide warning", () => {
    const source = readFileSync(join(import.meta.dirname, "te.ts"), "utf8");
    const header = source
      .slice(0, source.indexOf("*/"))
      .split("\n")
      .map((line) => line.replace(/^\s*\/?\*+\s?/, ""))
      .join(" ")
      .replace(/\s+/g, " ");
    expect(header).toContain(
      "deworming నులిపురుగుల మందు (provisional until the crew word test; never పురుగుల మందు, insecticide)",
    );
    // The rest of the glossary sentence survived the insertion.
    for (const word of ["dip ముంచడం", "ఫారం for the farm only", "Each sidebar label equals the title"]) {
      expect(header, word).toContain(word);
    }
  });
});
