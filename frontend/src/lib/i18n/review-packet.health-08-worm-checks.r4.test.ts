/**
 * health-08-worm-checks, verification round 4 repair: every surface that tells
 * the crew to exclude a worm check's goats keeps a pen's goats on the check
 * until its egg count is back from the lab, in English and Telugu, and the
 * native-review packet flags each changed or new Telugu string.
 *
 * A pen's drench is decided by its pooled egg count, which comes back from the
 * lab after the check day (register CAL-DEWORMING: at or over its limit a pen
 * is dewormed, all but its spared healthy adult does; kid pens by the 3rd,
 * every pen by the 5th). A herd round's exclusion is final and the check
 * closes once every listed goat is dewormed or excluded, so a goat excluded on
 * the check day could never get its pen's drench (backend
 * tests/test_health_08_worm_checks_independent.py::test_r4_a_pens_egg_count_
 * comes_back_after_the_check_day_and_an_exclusion_is_final). Round 3 told the
 * crew to exclude "first" on the guide's closing line, the round panel's
 * explainer, the scope hint and the pen review's note, with no word of when.
 * Round 4 ties every one of them, and a new note beside Exclude, to the pen's
 * egg count, says the exclusion is final, and sends a goat dewormed before
 * then (at once on the check day, by the eyelid rules) to its own record on
 * the goat, which counts for the open check. The exclusions still come before
 * the pen's record (round 3).
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_FLAGS,
  REVIEW_PACKET_PATH,
  buildTeluguReviewPacket,
  reviewSections,
} from "./review-packet";
import te from "./te";

type Language = "en" | "te";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const MARKER = "New in health-08-worm-checks";

/** Every surface that tells the crew to exclude a worm check's goats. */
const SURFACES: readonly MessageKey[] = [
  "health.wormCheck.close",
  "health.round.explainerWormCheck",
  "health.form.herdRoundScopeHintWormCheck",
  "health.form.wormCheckReviewNote",
  "health.round.excludeWormCheck",
];
/** The surfaces that also say how the check is recorded (all but the note
 *  beside Exclude, which says only when to exclude). */
const RECORDING: readonly MessageKey[] = SURFACES.filter((key) => key !== "health.round.excludeWormCheck");

const WORDS: Record<Language, {
  exclude: RegExp;
  count: RegExp;
  final: RegExp;
  onTheGoat: RegExp;
  penRecord: RegExp;
}> = {
  en: {
    exclude: /\bexclud(?:e|es|ed|ing)\b/i,
    count: /\begg count\b[^.]*\bfrom the lab\b|\begg count is back from the lab\b/i,
    final: /\bcannot be undone\b/i,
    onTheGoat: /\brecord[^.;]*\bon the goat itself\b/i,
    penRecord: /\bpen's record\b|\brecording this pen\b/i,
  },
  te: {
    exclude: /తీసివే/,
    count: /గుడ్ల లెక్క ల్యాబ్ నుంచి/,
    final: /మళ్లీ (?:ఈ పరీక్ష )?లిస్టులో చేర్చలేరు/,
    onTheGoat: /ఆ మేక మీదే నమోదు/,
    penRecord: /దొడ్డి నమోదు చేస్తే|ఇప్పుడు నమోదు చేస్తే/,
  },
};

function value(key: MessageKey, language: Language): string {
  return language === "en" ? EN[key] : TE[key] ?? "";
}

function sentences(text: string): string[] {
  return text.split(/(?<=[.!?])\s+/);
}

describe("a worm check's goats stay on the check until their pen's egg count is back (round 4)", () => {
  for (const language of ["en", "te"] as const) {
    it.each(SURFACES)(`%s: the first exclusion it asks for waits for the pen's egg count (${language})`, (key) => {
      const text = value(key, language);
      const parts = sentences(text);
      const at = parts.findIndex((part) => WORDS[language].exclude.test(part));
      expect(at, text).toBeGreaterThan(-1);
      // The sentence that first asks for an exclusion, or the one before it.
      expect(parts.slice(Math.max(at - 1, 0), at + 1).join(" ")).toMatch(WORDS[language].count);
      expect(text).toMatch(WORDS[language].final);
    });

    it.each(RECORDING)(`%s: a goat dewormed before then is recorded on the goat itself (${language})`, (key) => {
      const text = value(key, language);
      expect(text).toMatch(WORDS[language].onTheGoat);
      // And it still says why: a pen's record writes a deworming for every
      // goat its review lists (round 3).
      expect(text).toMatch(WORDS[language].penRecord);
    });
  }

  it("tells no surface to exclude on the check day or before the count", () => {
    for (const key of SURFACES) {
      expect(EN[key], key).not.toMatch(/^First exclude/);
      expect(EN[key], key).not.toMatch(/on the check day[^.]*\bexclud/i);
      expect(TE[key] ?? "", key).not.toMatch(/^ముందుగా/);
    }
  });

  it("keeps the guide's order: the check day, the wait, the exclusions, and only then the pen's record", () => {
    const english = EN["health.wormCheck.close"];
    const order = [
      "On the check day, deworm at once each listed goat the eyelid rules pick and record it on the goat itself",
      "Wait for each pen's egg count from the lab before you exclude any of its goats",
      "When a pen's count is back, first exclude",
      "'Checked — no drench needed'",
      "Only then review each pen and record",
    ].map((phrase) => english.indexOf(phrase));
    expect(order.every((at) => at > -1), english).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    // The pen limits decide the exclusions, and the crew is pointed at them.
    expect(english).toContain("under the limit, the goats the eyelid rules did not pick");
    expect(english).toContain("at or over it, the healthy adult does the pen limits spare");

    const telugu = TE["health.wormCheck.close"] ?? "";
    const teOrder = [
      "పరీక్ష రోజునే",
      "ఆ మేక మీదే నమోదు",
      "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చే వరకు",
      "ఒక దొడ్డి లెక్క వచ్చాక, ముందుగా",
      "పరీక్షించాం — మందు అవసరం లేదు",
      "ఆ తర్వాతే ఒక్కో దొడ్డి లిస్టును సమీక్షించి",
    ].map((phrase) => telugu.indexOf(phrase));
    expect(teOrder.every((at) => at > -1), telugu).toBe(true);
    expect([...teOrder].sort((a, b) => a - b)).toEqual(teOrder);
  });
});

/** Round 4's flags: [key, the Telugu each watches]. */
const ROUND_4: readonly (readonly [MessageKey, string])[] = [
  ["health.wormCheck.close", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చే వరకు"],
  ["health.round.explainerWormCheck", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే"],
  ["health.form.wormCheckReviewNote", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చే వరకు"],
  ["health.form.herdRoundScopeHintWormCheck", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే"],
  ["health.round.excludeWormCheck", "గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చిన తర్వాతే"],
];

describe("the health-08-worm-checks round-4 rows of the packet", () => {
  it("flags each changed or new string once, as round 4, its watch words still in the Telugu", () => {
    expect(ROUND_4.map(([key]) => key).sort()).toEqual([...SURFACES].sort());
    for (const [key, watch] of ROUND_4) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes(MARKER) && flag.note.includes("Round 4"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBe(watch);
      expect(TE[key], key).toContain(watch);
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("keeps round 3's flags on the four strings it changed, their watch words still live", () => {
    for (const key of RECORDING) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes(MARKER) && flag.note.includes("Round 3"),
      );
      expect(flags, key).toHaveLength(1);
      expect(TE[key], key).toContain(flags[0]!.watch ?? "");
    }
  });

  it("lists the note beside Exclude under Herd rounds", () => {
    const herdRounds = reviewSections().find((section) => section.title === "Herd rounds");
    const row = herdRounds?.rows.find((entry) => entry.key === "health.round.excludeWormCheck");
    expect(row?.te).toBe(TE["health.round.excludeWormCheck"]);
  });

  it("is in the committed packet, the fresh build", () => {
    const packet = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");
    expect(packet).toBe(buildTeluguReviewPacket());
    for (const [key] of ROUND_4) expect(packet, key).toContain(`| \`${key}\` |`);
  });
});
