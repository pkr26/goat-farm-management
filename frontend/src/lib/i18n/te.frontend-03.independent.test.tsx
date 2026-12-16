/**
 * frontend-03 independent verification (round 1): the Telugu core-term
 * glossary, checked from the outside.
 *
 * The cluster's glossary test keys each rule on the English source text. These
 * checks come at it from the other side: the spec's own words (not the
 * glossary file's), every Telugu string literal in enum-labels.ts (not a slice
 * of it), the reverse direction (a farm word must not turn up where the English
 * means something else), the meaning of the yes/no kidding facts, placeholder
 * parity, and a dry run of the documented pen-word fallback swap.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { BucketBoardRowBucket, TaskOutCategory } from "@/api/generated/models";
import { enumLabel } from "@/lib/enum-labels";

import en, { type MessageKey } from "./en";
import te from "./te";
import { TE_CORE_TERMS, TE_PEN } from "./te-glossary";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const TE_ENTRIES = Object.entries(TE) as [MessageKey, string][];

/** Telugu vowel signs, virama, anusvara and visarga: a stem followed by one
 * of these is another word (మంద herd / మందు medicine / మందం thickness). */
const SIGN = "[\\u0C00-\\u0C03\\u0C3C-\\u0C56]";
const TELUGU_LETTER = "[\\u0C00-\\u0C7F]";

function word(stem: string): RegExp {
  return new RegExp(`${stem}(?!${SIGN})`, "u");
}

/** Every quoted string literal in enum-labels.ts that carries Telugu. */
const ENUM_SOURCE = readFileSync(join(import.meta.dirname, "..", "enum-labels.ts"), "utf8");
const ENUM_TELUGU_LITERALS = [...ENUM_SOURCE.matchAll(/"([^"\n]*)"/g)]
  .map((match) => match[1]!)
  .filter((literal) => /[ఀ-౿]/u.test(literal));

function teOf(key: MessageKey): string {
  const value = TE[key];
  if (value === undefined) throw new Error(`${key}: no Telugu value`);
  return value;
}

describe("frontend-03 glossary: the spec's words", () => {
  it("chooses the words the spec and UI decision 8 name", () => {
    expect(TE_CORE_TERMS.herd.word).toBe("మంద");
    expect(TE_CORE_TERMS.heat.word).toBe("ఎద");
    expect(TE_CORE_TERMS.withdrawal.word).toBe("మందు అవశేష కాలం");
    expect(TE_CORE_TERMS.duty.word).toBe("పని");
    expect(TE_CORE_TERMS.duty.many).toBe("పనులు");
    expect(TE_CORE_TERMS.farm.word).toBe("ఫారం");
    expect(TE_CORE_TERMS.recordDetails.word).toBe("వివరాలు నమోదు చేయండి");
    // The pen is provisional: దొడ్డి / దొడ్లు, or the crew-test fallback.
    expect([
      ["దొడ్డి", "దొడ్లు"],
      ["కొట్టం", "కొట్టాలు"],
    ]).toContainEqual([TE_PEN.one, TE_PEN.many]);
  });

  it("keeps the English 'Buckets' and 'Tasks' names (the English rename is redesign step 6)", () => {
    expect(EN["nav.buckets"]).toBe("Buckets");
    expect(EN["buckets.title"]).toBe("Buckets");
    expect(EN["doc.title.buckets"]).toBe("Buckets");
    expect(EN["nav.tasks"]).toBe("Tasks");
    expect(EN["tasks.title"]).toBe("Tasks");
    // duties-05 (UI-012) renamed only the tablet's fallback button, whose
    // Telugu already said 'Record details'; the board's link keeps its name.
    expect(EN["worker.openForm"]).toBe("Record details");
    expect(EN["tasks.openForm"]).toBe("Open form");
  });
});

describe("frontend-03 glossary: rejected renderings are gone from every screen string", () => {
  const REJECTED: readonly [RegExp, string][] = [
    [/పెంట/u, "పెంట is a dung heap, not a pen"],
    [/బకెట్/u, "బకెట్ is a pail"],
    [/పెన్(?!షన్)/u, "పెన్ is a writing pen"],
    [/మందం|మందాన/u, "మందం is thickness, not the herd"],
    [/తప్తు/u, "తప్తు is not a farm word for heat"],
    [/విత్‌?\s?డ్రా/u, "the bank loanword for withdrawal"],
    [/విధు|విధి(?!ంచ|గా)/u, "విధి / విధులు for a duty (decision 8: పని / పనులు)"],
    [/టాస్క్/u, "the loanword for a duty"],
    [/డిప్/u, "the loanword for dipping"],
    [/కొల[ొో]?స్ట్ర/u, "transliterated colostrum; workers say జున్ను పాలు"],
    [/ఫారమ్(?!‌ల)/u, "the farm is spelled ఫారం in the singular"],
  ];

  it("in no Telugu catalog value", () => {
    const problems: string[] = [];
    for (const [key, value] of TE_ENTRIES) {
      for (const [pattern, why] of REJECTED) {
        if (pattern.test(value)) problems.push(`${key}: ${why} — ${value}`);
      }
    }
    expect(problems).toEqual([]);
  });

  it("in no Telugu string anywhere in enum-labels.ts", () => {
    expect(ENUM_TELUGU_LITERALS.length).toBeGreaterThan(50);
    const problems: string[] = [];
    for (const literal of ENUM_TELUGU_LITERALS) {
      for (const [pattern, why] of REJECTED) {
        if (pattern.test(literal)) problems.push(`${literal}: ${why}`);
      }
    }
    expect(problems).toEqual([]);
  });

  it("in no Telugu task-category or pen label the API can send", () => {
    const problems: string[] = [];
    const labels = [
      ...Object.values(TaskOutCategory).map((code) => enumLabel("taskCategory", code, "te")),
      ...Object.values(BucketBoardRowBucket).map((code) => enumLabel("bucket", code, "te")),
    ];
    for (const label of labels) {
      for (const [pattern, why] of REJECTED) {
        if (pattern.test(label)) problems.push(`${label}: ${why}`);
      }
    }
    expect(problems).toEqual([]);
    expect(enumLabel("taskCategory", "BUCKET_MOVE", "te")).toBe(`${TE_PEN.one} మార్పు`);
    expect(enumLabel("taskCategory", "HEAT_WATCH", "te")).toMatch(word("ఎద"));
  });
});

describe("frontend-03 glossary: each farm word appears only where the English means it", () => {
  const PEN_FORMS = Object.values(TE_PEN) as string[];
  const PEN_STEM = (() => {
    let stem = PEN_FORMS[0]!;
    for (const form of PEN_FORMS) while (!form.startsWith(stem)) stem = stem.slice(0, -1);
    return stem;
  })();

  it("uses the pen word only where the English names a bucket or pen", () => {
    const problems = TE_ENTRIES.filter(([, value]) => value.includes(PEN_STEM))
      .filter(([key]) => !/\b(?:buckets?|pens?)\b/i.test(EN[key]))
      .map(([key, value]) => `${key}: ${EN[key]} — ${value}`);
    expect(problems).toEqual([]);
  });

  it("does not turn the photo-storage bucket into a goat pen", () => {
    const value = teOf("screening.empty.description");
    expect(value).not.toContain(PEN_STEM);
    expect(value).toContain("raw/<farm>/<date>/");
  });

  it("uses ఎద (heat) only where the English is about a return to heat", () => {
    const heat = word("ఎద");
    const sources = TE_ENTRIES.filter(([, value]) => heat.test(value));
    expect(sources.length).toBeGreaterThanOrEqual(3);
    for (const [key] of sources) expect(EN[key], key).toMatch(/\bheat\b/i);
    // Heat stress is the weather: never ఎద.
    expect(enumLabel("mortalityCause", "HEAT_STRESS", "te")).not.toMatch(heat);
  });

  it("uses మందు అవశేష కాలం only for the medicine withdrawal, and every withdrawal string uses it", () => {
    const { word: withdrawal } = TE_CORE_TERMS.withdrawal;
    const withWord = TE_ENTRIES.filter(([, value]) => value.includes(withdrawal)).map(([key]) => key);
    const withdrawalKeys = (Object.keys(EN) as MessageKey[]).filter((key) =>
      /\bwithdrawal\b/i.test(EN[key]),
    );
    expect(withdrawalKeys.length).toBeGreaterThanOrEqual(5);
    expect(new Set(withWord)).toEqual(new Set(withdrawalKeys));
    expect(teOf("animalDetail.healthEvents.traceWithdrawal")).toBe(`${withdrawal} {date} వరకు`);
  });

  it("names the herd మంద wherever a farm screen (not planning help) says herd", () => {
    const herd = word("మంద");
    const problems = (Object.keys(EN) as MessageKey[])
      .filter((key) => !key.startsWith("simulation.help."))
      .filter((key) => /\bherds?\b/i.test(EN[key]))
      .filter((key) => !herd.test(teOf(key)))
      .map((key) => `${key}: ${TE[key]}`);
    expect(problems).toEqual([]);
    expect(teOf("nav.group.herd")).toBe("మంద");
    expect(teOf("dashboard.suggestions.viewHerd")).toBe("మందను చూడండి");
  });

  it("says పని / పనులు on every worker-tablet string about duties or tasks", () => {
    const duty = new RegExp(`పను|పని(?!${SIGN})|పనిని|పనికి`, "u");
    const problems = (Object.keys(EN) as MessageKey[])
      .filter((key) => key.startsWith("worker.") || key.startsWith("serverErrors."))
      .filter((key) => /\b(?:dut(?:y|ies)|tasks?)\b/i.test(EN[key]))
      .filter((key) => TE[key] !== undefined && !duty.test(teOf(key)))
      .map((key) => `${key}: ${TE[key]}`);
    expect(problems).toEqual([]);
    expect(teOf("worker.title")).toBe("నా పనులు");
    expect(teOf("worker.empty.title")).toBe("ప్రస్తుతం పనులు లేవు");
    expect(teOf("nav.tasks")).toBe("పనులు");
    expect(teOf("doc.title.worker")).toContain("పనులు");
  });
});

describe("frontend-03 glossary: kidding facts keep their meaning", () => {
  it("records the navel dip and the colostrum feed in the crew's words, yes as yes and no as no", () => {
    const { word: dip } = TE_CORE_TERMS.dip;
    const navel = teOf("kidding.dialog.navelLabel");
    expect(navel).toContain("{young} {index}");
    expect(navel).toContain("బొడ్డు");
    expect(navel).toContain(dip);
    expect(navel).toContain("7% అయోడిన్");

    const navelYes = teOf("kidding.history.navelYes");
    const navelNo = teOf("kidding.history.navelNo");
    expect(navelYes).toContain(dip);
    expect(navelNo).toContain(dip);
    // The negative is ముంచలేదు ('not dipped'); the positive must not carry it.
    expect(navelNo).toMatch(/ముంచలేదు/u);
    expect(navelYes).not.toMatch(/లేదు|కాదు/u);
    expect(navelYes).not.toBe(navelNo);

    expect(teOf("kidding.dialog.colostrumLabel")).toContain("జున్ను పాలు");
    expect(teOf("kidding.history.colostrumYes")).toBe("2 గంటల్లో జున్ను పాలు తాగింది");
    expect(teOf("kidding.history.colostrumNo")).toBe("2 గంటల్లో జున్ను పాలు తాగలేదు");
  });

  it("puts the born kids in the pen the RECOVERY label names", () => {
    const recovery = enumLabel("bucket", "RECOVERY", "te");
    expect(teOf("kidding.dialog.outcomeNoteWithDam")).toContain(`${recovery} ${TE_PEN.in}`);
    expect(teOf("kidding.dialog.outcomeNotePens")).toContain(
      `${enumLabel("bucket", "MALE_KIDS", "te").replace(/లు$/u, "ల")} ${TE_PEN.in}`,
    );
  });
});

describe("frontend-03 glossary: ఫారం means the farm", () => {
  /** Keys whose Telugu says 'farm' although the English leaves it implicit. */
  const IMPLICIT_FARM: Readonly<Partial<Record<MessageKey, string>>> = {
    "simulation.help.field.costs.vet_per_animal_per_year": "'check against your farm's costs'",
  };

  it("writes ఫారం / ఫారమ్ only in values whose English is about a farm", () => {
    const problems = TE_ENTRIES.filter(([, value]) => /ఫార[ంమ]/u.test(value))
      .filter(([key]) => !/\bfarms?\b|farm-|\bfarm's\b/i.test(EN[key]))
      .filter(([key]) => IMPLICIT_FARM[key] === undefined)
      .map(([key, value]) => `${key}: ${EN[key]} — ${value}`);
    expect(problems).toEqual([]);
  });

  it("never writes a form as ఫార్మ్ either (only ఫార్ములా, a feed formula)", () => {
    const problems = TE_ENTRIES.filter(([, value]) => /ఫార్మ(?!ులా)/u.test(value)).map(
      ([key, value]) => `${key}: ${value}`,
    );
    expect(problems).toEqual([]);
  });

  it("gives every form an action, and 'Open form' can no longer read as 'Open farm'", () => {
    const formKeys = (Object.keys(EN) as MessageKey[]).filter((key) => /\bforms?\b/i.test(EN[key]));
    expect(formKeys.length).toBeGreaterThanOrEqual(8);
    for (const key of formKeys) {
      expect(teOf(key), key).not.toMatch(/ఫార/u);
      expect(teOf(key), key).toMatch(/నమోదు/u);
    }
    for (const key of ["worker.openForm", "tasks.openForm"] as const) {
      expect(teOf(key)).toBe("వివరాలు నమోదు చేయండి");
      expect(teOf(key)).not.toBe(teOf("owner.overview.open"));
    }
    expect(teOf("owner.overview.open")).toBe("ఫారం తెరవండి");
  });
});

describe("frontend-03 glossary: catalog integrity", () => {
  function placeholders(value: string): string[] {
    return [...new Set([...value.matchAll(/\{(\w+)\}/g)].map((match) => match[1]!))].sort();
  }

  it("keeps every placeholder the English carries, so no tag, pen or date drops off a screen", () => {
    const problems = TE_ENTRIES.filter(
      ([key, value]) => placeholders(value).join(",") !== placeholders(EN[key]).join(","),
    ).map(([key, value]) => `${key}: en ${placeholders(EN[key]).join(",")} / te ${placeholders(value).join(",")} — ${value}`);
    expect(problems).toEqual([]);
  });

  it("writes every pen word as a whole word that starts after a space or punctuation", () => {
    const PEN_FORMS = Object.values(TE_PEN) as string[];
    let stem = PEN_FORMS[0]!;
    for (const form of PEN_FORMS) while (!form.startsWith(stem)) stem = stem.slice(0, -1);
    const glued = new RegExp(`${TELUGU_LETTER}${stem}`, "u");
    const problems = TE_ENTRIES.filter(([, value]) => glued.test(value)).map(
      ([key, value]) => `${key}: ${value}`,
    );
    expect(problems).toEqual([]);
  });
});

describe("frontend-03 glossary: the documented fallback swap is search-and-replace", () => {
  // te-glossary.ts's fallback for each pen form, if the crew rejects దొడ్డి.
  const FALLBACK: Readonly<Record<keyof typeof TE_PEN, string>> = {
    one: "కొట్టం",
    in: "కొట్టంలో",
    into: "కొట్టంలోకి",
    to: "కొట్టానికి",
    many: "కొట్టాలు",
    ofMany: "కొట్టాల",
    inMany: "కొట్టాల్లో",
    toMany: "కొట్టాలకు",
    onMany: "కొట్టాలపై",
  };
  const FORM_KEYS = Object.keys(TE_PEN) as (keyof typeof TE_PEN)[];

  it("documents exactly this fallback in te-glossary.ts", () => {
    const glossarySource = readFileSync(join(import.meta.dirname, "te-glossary.ts"), "utf8");
    for (const key of FORM_KEYS) {
      expect(glossarySource, key).toContain(`${key}: "${FALLBACK[key]}"`);
    }
  });

  it("swaps every pen word, longest form first, with no word half-replaced and none left behind", () => {
    const longestFirst = [...FORM_KEYS].sort((a, b) => TE_PEN[b].length - TE_PEN[a].length);
    const stemOf = (forms: readonly string[]): string => {
      let stem = forms[0]!;
      for (const form of forms) while (!form.startsWith(stem)) stem = stem.slice(0, -1);
      return stem;
    };
    const oldStem = stemOf(Object.values(TE_PEN));
    const wordPattern = new RegExp(`${oldStem}${TELUGU_LETTER}*`, "gu");
    const byForm = new Map(FORM_KEYS.map((key) => [TE_PEN[key] as string, FALLBACK[key]]));
    const swapped = TE_PEN.one === FALLBACK.one;

    const problems: string[] = [];
    for (const [key, value] of TE_ENTRIES) {
      if (!value.includes(oldStem) || swapped) continue;
      let replaced = value;
      for (const form of longestFirst) replaced = replaced.split(TE_PEN[form]).join(FALLBACK[form]);
      // The same swap word by word: each pen word maps to its own fallback form.
      const wordByWord = value.replace(wordPattern, (match) => byForm.get(match) ?? `<?${match}>`);
      if (replaced !== wordByWord) problems.push(`${key}: ${replaced} ≠ ${wordByWord}`);
      if (replaced.includes(oldStem)) problems.push(`${key}: ${oldStem} left in ${replaced}`);
    }
    expect(problems).toEqual([]);
  });
});
