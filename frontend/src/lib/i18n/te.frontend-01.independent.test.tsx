/**
 * frontend-01 independent verification (round 1): the Telugu catalog as a
 * whole. The cluster's glossary test holds each term to its farm word only in
 * the keys whose English mentions the term; these checks go wider. A
 * mistranslation that means something else entirely (a crowbar, clumps, a
 * window frame) must not survive in ANY string, the duty templates must keep
 * every argument the English carries, and the spec's exact replacements must
 * render as written.
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";

import en, { type MessageKey } from "./en";
import { translate } from "./index";
import te from "./te";
import { TE_PEN } from "./te-glossary";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE_ENTRIES = Object.entries(te as Readonly<Partial<Record<MessageKey, string>>>) as [
  MessageKey,
  string,
][];

function placeholders(value: string): string[] {
  return [...new Set([...value.matchAll(/\{(\w+)\}/g)].map((match) => match[1]))].sort();
}

describe("Telugu catalog: words that mean something else are gone everywhere", () => {
  // None of these is ever a correct rendering in a goat-farm app, whatever the
  // English says: each was a machine-translation slip for a husbandry noun.
  const NEVER: readonly [string | RegExp, string][] = [
    ["గడ్డపార", "crowbar (was: bedding)"],
    ["దుబ్బులు", "bush clumps (was: feed bunks)"],
    ["బరువు వేలు", "'weight finger' (was: weigh sling)"],
    [/కొల[ోొ]?స్ట్రమ్/, "transliterated colostrum; workers say జున్ను పాలు"],
    ["జరాయు", "bookish placenta; farmers say మాయ"],
    ["ప్లాసెంటా", "transliterated placenta; farmers say మాయ"],
    ["పాలు తొలగ", "'remove the milk' (was: wean)"],
    ["గిట్టు", "misspelt hoof"],
    ["దృఢమేత", "invented 'firm feed' (was: concentrate)"],
    ["కిటకీ", "a window frame (was: flushing window)"],
    ["కిల్డ్", "transliterated 'killed'"],
    ["చివరగా నడపండి", "'walk them last' (was: handle quarantine animals last)"],
    ["గోరు శెడ్", "'nail shed'"],
    [/సెటప్ చేయం(?!డ)/, "the negative 'we won't set up'"],
    ["ట్యాబ్లెట్", "tablet is spelled టాబ్లెట్"],
    [/\bPINs?\b/, "PIN is spelled పిన్"],
    [/\b[A-Z]+_[A-Z_]*EXAM\b/, "a raw event code"],
    [/తొక(?!్క)/, "peel (was: tail)"],
  ];

  it("has none of them in any Telugu value", () => {
    const problems: string[] = [];
    for (const [key, value] of TE_ENTRIES) {
      for (const [pattern, why] of NEVER) {
        const hit = typeof pattern === "string" ? value.includes(pattern) : pattern.test(value);
        if (hit) problems.push(`${key}: ${String(pattern)} — ${why}`);
      }
    }
    expect(problems).toEqual([]);
  });

  it("uses జొన్న only where the English means sorghum or maize, never for the udder", () => {
    const misuse = TE_ENTRIES.filter(
      ([key, value]) => value.includes("జొన్న") && !/sorghum|jowar|maize|corn/i.test(EN[key]),
    ).map(([key, value]) => `${key}: ${value}`);
    expect(misuse).toEqual([]);
  });

  it("labels the weaning, hoof-trimming and fecal-exam chips with the same words as the duties", () => {
    expect(enumLabel("taskCategory", "WEANING", "te")).toBe("పాలు మాన్పించడం");
    expect(enumLabel("taskCategory", "HOOF_TRIMMING", "te")).toBe("గిట్టల కత్తిరింపు");
    expect(translate("te", "taskGen.hoof_trimming_round")).toContain("గిట్టల కత్తిరింపు");
    // The kidding dialog's note names the weaning duty the crew will see.
    for (const key of ["kidding.dialog.outcomeNoteWithDam", "kidding.dialog.outcomeNotePens"] as const) {
      expect(translate("te", key), key).toContain("పాలు మాన్పించే పని");
    }
    // quarantine-v2 re-baseline: the day-13 fecal exam duty is gone; the
    // day-18 dung counts send each goat's dung sample to the lab.
    expect(translate("te", "taskGen.quarantine_dung_counts")).toContain("పేడ నమూనా");
  });

  it("records placenta, colostrum and mastitis on the kidding form in farm words", () => {
    expect(translate("te", "kidding.form.placenta")).toBe("మాయ పడింది");
    expect(translate("te", "kidding.history.placentaYes")).toContain("మాయ");
    expect(translate("te", "kidding.history.placentaNo")).toContain("మాయ");
    expect(translate("te", "kidding.history.colostrumYes")).toContain("జున్ను పాలు");
    expect(translate("te", "kidding.history.colostrumNo")).toContain("జున్ను పాలు");
    // Yes and No must not read the same.
    expect(translate("te", "kidding.history.colostrumYes")).not.toBe(
      translate("te", "kidding.history.colostrumNo"),
    );
    expect(translate("te", "kidding.history.placentaYes")).not.toBe(
      translate("te", "kidding.history.placentaNo"),
    );
    expect(translate("te", "kidding.form.mastitis")).toContain("పొదుగు వాపు");
    expect(translate("te", "kidding.dialog.colostrumLabel", { young: "పిల్ల", index: 1 })).toContain(
      "జున్ను పాలు",
    );
  });
});

describe("Telugu duty templates keep every argument the English carries", () => {
  it("has the same {placeholders} as English in every taskGen title", () => {
    const mismatches = Object.keys(EN)
      .filter((key): key is MessageKey => key.startsWith("taskGen."))
      .map((key) => {
        const value = translate("te", key);
        return { key, en: placeholders(EN[key]), te: placeholders(value), value };
      })
      .filter(({ en: english, te: telugu }) => english.join() !== telugu.join())
      .map(({ key, en: english, te: telugu }) => `${key}: en ${english.join()} / te ${telugu.join()}`);
    expect(mismatches).toEqual([]);
  });

  it("keeps the arguments of every other string this cluster touched", () => {
    const touched: MessageKey[] = [
      "feeding.shiftsLine",
      "feeding.plan.weaningOverdue",
      "worker.login.description",
      // worker.login.unpinTitle / unpinBody left with the roster's one-tap
      // "Change farm" (security-02, UI-046).
      "worker.setup.title",
      "worker.setup.description",
      "kidding.history.placentaYes",
      "kidding.history.placentaNo",
      "kidding.history.mastitisFact",
      "kidding.history.colostrumYes",
      "kidding.history.colostrumNo",
      "kidding.form.placenta",
      "kidding.form.mastitis",
      "kidding.dialog.colostrumLabel",
      "kidding.dialog.outcomeNoteWithDam",
      "kidding.dialog.outcomeNotePens",
    ];
    for (const key of touched) {
      expect(placeholders(translate("te", key)), key).toEqual(placeholders(EN[key]));
    }
  });
});

describe("the spec's exact replacements", () => {
  it("renders the corrected shed, tablet-setup and shift strings exactly", () => {
    expect(translate("te", "taskGen.shed_disinfection_round")).toBe(
      `షెడ్ క్రిమిసంహారక రౌండ్ — క్రిమిసంహారక మందు + సున్నం; ప్రసూతి ${TE_PEN.onMany} ప్రత్యేక శ్రద్ధ`,
    );
    expect(translate("te", "worker.setup.title")).toBe("ఈ టాబ్లెట్‌ను సెటప్ చేయండి");
    expect(EN["feeding.shiftsLine"]).toBe(
      "Shifts: {morning} 6:30 AM (sweep bunks first) · {afternoon} 1:30 PM · {night} 7:30 PM.",
    );
    expect(translate("te", "feeding.shiftsLine")).toBe(
      "షిఫ్టులు: {morning} 6:30 (ముందు దాణా తొట్లు ఊడ్చండి) · {afternoon} 1:30 · {night} 7:30.",
    );
  });

  it("says each period word once, before its own time, when the shift labels fill in", () => {
    const vars = (language: "en" | "te") => ({
      morning: enumLabel("shift", "MORNING", language),
      afternoon: enumLabel("shift", "AFTERNOON", language),
      night: enumLabel("shift", "NIGHT", language),
    });
    const telugu = translate("te", "feeding.shiftsLine", vars("te"));
    expect(telugu).toBe(
      "షిఫ్టులు: ఉదయం 6:30 (ముందు దాణా తొట్లు ఊడ్చండి) · మధ్యాహ్నం 1:30 · రాత్రి 7:30.",
    );
    for (const word of ["ఉదయం", "మధ్యాహ్నం", "రాత్రి"]) {
      expect(telugu.split(word).length - 1, word).toBe(1);
    }
    // Same three times in both languages, in the same order.
    const times = (line: string) => line.match(/\d{1,2}:\d{2}/g);
    const english = translate("en", "feeding.shiftsLine", vars("en"));
    expect(times(telugu)).toEqual(times(english));
    expect(english).toBe("Shifts: Morning 6:30 AM (sweep bunks first) · Afternoon 1:30 PM · Night 7:30 PM.");
  });

  it("writes PIN and tablet one way across the worker sign-in strings", () => {
    const tabletKeys = Object.keys(EN).filter(
      (key): key is MessageKey => /\btablets?\b/i.test(EN[key as MessageKey]),
    );
    const pinKeys = Object.keys(EN).filter((key): key is MessageKey => /\bPINs?\b/.test(EN[key as MessageKey]));
    expect(tabletKeys.length).toBeGreaterThan(0);
    expect(pinKeys.length).toBeGreaterThan(0);
    for (const key of tabletKeys) expect(translate("te", key), key).toContain("టాబ్లెట్");
    for (const key of pinKeys) expect(translate("te", key), key).toContain("పిన్");
    expect(translate("te", "worker.login.description")).toBe(
      "మీ పేరు నొక్కండి, తర్వాత పిన్ నమోదు చేయండి.",
    );
  });
});
