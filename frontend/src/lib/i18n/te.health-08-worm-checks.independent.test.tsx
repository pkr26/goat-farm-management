/**
 * health-08-worm-checks independent verification (round 3): the Telugu of
 * every string this cluster added or changed says what its English says.
 *
 * No native speaker is available to the agents, so these are mechanical
 * guards, written by the cluster's independent tester, on the 34 keys the
 * cluster added or changed (a diff of en.ts and te.ts against the cluster's
 * base snapshot):
 * - every key has its own Telugu, not the English;
 * - the Telugu carries the same numbers as the English (eggs per gram, ages,
 *   eyelid scores, drench-by days, the 9-11 morning window, the 7-day spacing)
 *   and the same placeholders, so no limit, age or day is lost or changed in
 *   translation;
 * - the Telugu keeps the glossary's words wherever the English says deworm,
 *   isolate, withdrawal, quarantine, FAMACHA, Five Point Check or bottle jaw;
 * - none of the English says "heat" (the glossary maps it to oestrus);
 * - every key is a row of the native-review packet with its Telugu.
 * The Telugu strings await the owner's native-speaker review.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "@/lib/i18n/en";
import { reviewSections } from "@/lib/i18n/review-packet";
import te from "@/lib/i18n/te";

const CLUSTER_KEYS: readonly MessageKey[] = [
  "health.form.drenchGapAnimalDrench",
  "health.form.drenchGapAnimalDrenchNoProduct",
  "health.form.drenchGapAnimalVaccine",
  "health.form.drenchGapDrenchWarning",
  "health.form.drenchGapDrenchWarningOne",
  "health.form.drenchGapVaccineWarning",
  "health.form.drenchGapVaccineWarningOne",
  "health.review.drenchGapDrench",
  "health.review.drenchGapDrenchNoProduct",
  "health.review.drenchGapVaccine",
  "health.round.quarantineNoteWetCheck",
  "health.round.quarantineNoteWetCheckOne",
  "health.round.quarantineNoteWormCheck",
  "health.round.quarantineNoteWormCheckOne",
  "health.round.youngStockNoteWetCheck",
  "health.round.youngStockNoteWetCheckOne",
  "health.wormCheck.bakridLot",
  "health.wormCheck.close",
  "health.wormCheck.drugs",
  "health.wormCheck.limits",
  "health.wormCheck.nose",
  "health.wormCheck.sample",
  "health.wormCheck.scores",
  "health.wormCheck.scours",
  "health.wormCheck.title",
  "health.wormCheck.wetSeason",
  "health.wormCheck.youngKid",
  "taskGen.deworming_round",
  "taskGen.ectoparasite_check_round",
  "taskGen.famacha_doe_pens_round",
  "taskGen.famacha_round",
  "taskGen.famacha_wet_season_round",
  "taskGen.kid_pen_worm_count",
  "taskGen.prekidding_worm_check",
];

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;

const PLACEHOLDER = /\{(\w+)\}/g;

function placeholders(text: string): string[] {
  return [...text.matchAll(PLACEHOLDER)].map((match) => match[1] ?? "").sort();
}

/** The numbers a string states, sorted, placeholders left out. */
function numbers(text: string): string[] {
  return [...text.replace(PLACEHOLDER, "").matchAll(/\d+(?:\.\d+)?/g)].map((match) => match[0]).sort();
}

/** English word (as a pattern) -> the glossary's Telugu for it. */
const GLOSSARY: readonly (readonly [RegExp, string])[] = [
  [/\bdeworm/i, "నులిపురుగుల మందు"],
  [/\bisolate/i, "విడదీ"],
  [/\bwithdrawal/i, "మందు అవశేష కాలం"],
  [/\bquarantine\b/i, "క్వారంటైన్"],
  [/\bFAMACHA\b/, "ఫామాచా"],
  [/Five Point Check/, "ఐదు అంశాల పరీక్ష"],
  [/bottle jaw/i, "దవడ కింద వాపు"],
];

describe("the cluster's Telugu says what its English says (round 3)", () => {
  it("covers every key the cluster added or changed, each once", () => {
    expect(new Set(CLUSTER_KEYS).size).toBe(CLUSTER_KEYS.length);
    for (const key of CLUSTER_KEYS) {
      expect(EN[key], key).toBeTruthy();
    }
  });

  it.each(CLUSTER_KEYS)("%s: its own Telugu, with the English's numbers and placeholders", (key) => {
    const telugu = TE[key];
    expect(telugu, key).toBeTruthy();
    expect(telugu).not.toBe(EN[key]);
    expect(numbers(telugu ?? ""), key).toEqual(numbers(EN[key]));
    expect(placeholders(telugu ?? ""), key).toEqual(placeholders(EN[key]));
  });

  it.each(CLUSTER_KEYS)("%s: the glossary's words wherever the English uses the term", (key) => {
    const telugu = TE[key] ?? "";
    for (const [term, word] of GLOSSARY) {
      if (term.test(EN[key])) {
        expect(telugu, `${key}: ${String(term)}`).toContain(word);
      }
    }
    expect(EN[key], key).not.toMatch(/\bheat\b/i);
  });

  it("every key is a row of the native-review packet, with its Telugu", () => {
    const rows = new Map(
      reviewSections()
        .flatMap((section) => section.rows)
        .map((row) => [row.key, row] as const),
    );
    for (const key of CLUSTER_KEYS) {
      const row = rows.get(key);
      expect(row, key).toBeDefined();
      expect(row?.te, key).toBe(TE[key]);
      expect(row?.en, key).toBe(EN[key]);
    }
  });
});

// ---------------------------------------------------------------------------
// Verification round 5 (independent tester)
// ---------------------------------------------------------------------------
// Rounds 3 and 4 added four keys that tell the crew how a worm check is
// recorded (the round panel's explainer and its note beside Exclude, the scope
// hint under 'Apply to', the pen review's note) and reworded the close line.
// The round-3 checks above cover the keys of that day; these run them on the
// four new keys too. The five strings also send the crew to named controls on
// the screen ('Linked duty' set to none, 'Single animal', the 'Herd round
// progress' panel, 'Exclude selected targets', the guide 'How to work this
// worm check'): a quoted name that is not the screen's own label, in either
// language, leaves the crew looking for a control that is not there.
const RECORDING_KEYS: readonly MessageKey[] = [
  "health.round.explainerWormCheck",
  "health.round.excludeWormCheck",
  "health.form.herdRoundScopeHintWormCheck",
  "health.form.wormCheckReviewNote",
];

describe("the recording instructions' Telugu says what the English says (round 5)", () => {
  it.each(RECORDING_KEYS)("%s: its own Telugu, with the English's numbers and placeholders", (key) => {
    const telugu = TE[key];
    expect(telugu, key).toBeTruthy();
    expect(telugu).not.toBe(EN[key]);
    expect(numbers(telugu ?? ""), key).toEqual(numbers(EN[key]));
    expect(placeholders(telugu ?? ""), key).toEqual(placeholders(EN[key]));
  });

  it.each(RECORDING_KEYS)("%s: the glossary's words wherever the English uses the term", (key) => {
    const telugu = TE[key] ?? "";
    for (const [term, word] of GLOSSARY) {
      if (term.test(EN[key])) expect(telugu, `${key}: ${String(term)}`).toContain(word);
    }
    expect(EN[key], key).not.toMatch(/\bheat\b/i);
  });

  it("every key is a row of the native-review packet, with its Telugu", () => {
    const rows = new Map(
      reviewSections()
        .flatMap((section) => section.rows)
        .map((row) => [row.key, row] as const),
    );
    for (const key of RECORDING_KEYS) {
      expect(rows.get(key)?.te, key).toBe(TE[key]);
      expect(rows.get(key)?.en, key).toBe(EN[key]);
    }
  });
});

/** Which screen labels each recording instruction names (the controls the
 *  crew must find). The English names 'none' bare; the Telugu quotes the
 *  option as the list shows it. */
const QUOTED_LABELS: Readonly<Partial<Record<MessageKey, readonly MessageKey[]>>> = {
  "health.wormCheck.close": [
    "health.form.linkedDutyLabel", "health.form.scopeAnimal", "health.round.title", "health.round.exclude",
  ],
  "health.round.explainerWormCheck": [
    "health.form.linkedDutyLabel", "health.form.scopeAnimal", "health.wormCheck.title",
  ],
  "health.form.herdRoundScopeHintWormCheck": [
    "health.form.linkedDutyLabel", "health.form.scopeAnimal", "health.round.title",
  ],
  "health.form.wormCheckReviewNote": [
    "health.form.linkedDutyLabel", "health.form.scopeAnimal", "health.round.title",
  ],
};

describe("the recording instructions name the screen's own controls (round 5)", () => {
  for (const [key, labels] of Object.entries(QUOTED_LABELS) as [MessageKey, readonly MessageKey[]][]) {
    it(`${key} names each control by its label, in English and Telugu`, () => {
      for (const label of labels) {
        expect(EN[key], `${key} en: ${label}`).toContain(EN[label]);
        expect(TE[key] ?? "", `${key} te: ${label}`).toContain(TE[label] ?? "<missing>");
      }
      if (labels.includes("health.form.linkedDutyLabel")) {
        // Linked duty is set to the list's "none" option.
        expect(EN[key], key).toMatch(/Linked duty to none/);
        expect(TE[key] ?? "", key).toContain(`'${TE["common.none"] ?? "<missing>"}'`);
      }
    });
  }
});
