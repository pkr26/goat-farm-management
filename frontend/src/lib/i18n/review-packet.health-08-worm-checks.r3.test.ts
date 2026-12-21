/**
 * health-08-worm-checks, verification round 3 repair: the native-review packet
 * carries the four Telugu strings that now say how a worm check is recorded,
 * in that order (the goats checked and not dewormed are taken off the list
 * first; only then is a pen recorded, because a pen's record marks every goat
 * its review lists as dewormed): the guide's closing line (changed), the round
 * panel's worm-check explainer, the pen review's note and the scope hint
 * (new). Each is flagged once with what the reviewer must check, its watch
 * words still in the Telugu, and the committed packet is the fresh build.
 * Round 4 (review-packet.health-08-worm-checks.r4.test.ts) adds the wait for
 * each pen's egg count before any goat comes off the list.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  REVIEW_PACKET_PATH,
  buildTeluguReviewPacket,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<string, string>>>;
const EN = en as Readonly<Record<string, string>>;
const MARKER = "New in health-08-worm-checks";

/** [key, the Telugu its round-3 flag watches]. */
const ROUND_3: readonly (readonly [string, string])[] = [
  ["health.wormCheck.close", "ఆ తర్వాతే ఒక్కో దొడ్డి లిస్టును సమీక్షించి"],
  ["health.round.explainerWormCheck", "దొడ్డి నమోదు చేసే ముందు"],
  ["health.form.wormCheckReviewNote", "ఇంకా నమోదు చేయకండి"],
  ["health.form.herdRoundScopeHintWormCheck", "దొడ్డి వారీగా"],
];

/** The two new strings outside the sections: the pen review's note and the
 *  scope hint. */
const NEW_FORM_KEYS: readonly MessageKey[] = [
  "health.form.wormCheckReviewNote",
  "health.form.herdRoundScopeHintWormCheck",
];

/** The Telugu words that take a goat off the list, and that record. */
const TAKE_OFF = "తీసివే";
const RECORD = "నమోదు";

describe("the health-08-worm-checks round-3 rows of the packet", () => {
  it("flags each string once, as round 3, its watch words still in the Telugu", () => {
    for (const [key, watch] of ROUND_3) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes(MARKER) && flag.note.includes("Round 3"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBe(watch);
      expect(TE[key], key).toContain(watch);
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("keeps the close line's earlier flag: the exclusion reason the crew types", () => {
    const reason = NATIVE_REVIEW_FLAGS.filter(
      (flag) => flag.key === "health.wormCheck.close" && flag.watch === "పరీక్షించాం — మందు అవసరం లేదు",
    );
    expect(reason).toHaveLength(1);
    expect(TE["health.wormCheck.close"]).toContain("పరీక్షించాం — మందు అవసరం లేదు");
  });

  it("says in Telugu that the goats come off the list before the pen is recorded", () => {
    // The close line: 'ముందుగా' (first) … taken off the list … 'ఆ తర్వాతే'
    // (only then) … recorded. Round 4 puts two steps before it: the check
    // day's drenches recorded on the goat itself ('ఆ మేక మీదే నమోదు'), and
    // the wait for each pen's egg count from the lab before any goat comes
    // off the list.
    const close = TE["health.wormCheck.close"] ?? "";
    const onTheGoat = close.indexOf("ఆ మేక మీదే నమోదు");
    const wait = close.indexOf("గుడ్ల లెక్క ల్యాబ్ నుంచి వచ్చే వరకు");
    const first = close.indexOf("ముందుగా");
    expect(onTheGoat).toBeGreaterThan(-1);
    expect(wait).toBeGreaterThan(onTheGoat);
    expect(first).toBeGreaterThan(wait);
    const takenOff = close.indexOf(`${TAKE_OFF}యండి`, first);
    expect(takenOff).toBeGreaterThan(first);
    const onlyThen = close.indexOf("ఆ తర్వాతే");
    expect(onlyThen).toBeGreaterThan(takenOff);
    expect(close.indexOf(RECORD, onlyThen)).toBeGreaterThan(onlyThen);
    // The panel's explainer: before the pen is recorded, take them off.
    const explainer = TE["health.round.explainerWormCheck"] ?? "";
    expect(explainer.indexOf(TAKE_OFF)).toBeGreaterThan(explainer.indexOf("నమోదు చేసే ముందు"));
    // The review note and the hint: 'ముందుగా' (first) before taking them off.
    for (const key of NEW_FORM_KEYS) {
      const value = TE[key] ?? "";
      const first = value.indexOf("ముందుగా");
      expect(first, key).toBeGreaterThan(-1);
      expect(value.indexOf(TAKE_OFF, first), key).toBeGreaterThan(first);
    }
  });

  it("enters the two new form strings after the guide's lines, before te-fu-03's tail", () => {
    const scours = NATIVE_REVIEW_EXTRA_KEYS.indexOf("health.wormCheck.scours");
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(scours).toBeGreaterThan(-1);
    expect(tail).toBeGreaterThan(scours);
    for (const key of NEW_FORM_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      const at = NATIVE_REVIEW_EXTRA_KEYS.indexOf(key);
      expect(at, key).toBeGreaterThan(scours);
      expect(at, key).toBeLessThan(tail);
    }
  });

  it("lists the round panel's worm-check explainer under Herd rounds", () => {
    const herdRounds = reviewSections().find((section) => section.title === "Herd rounds");
    expect(herdRounds?.rows.map((row) => row.key)).toContain("health.round.explainerWormCheck");
  });

  it("is in the committed packet, the fresh build", () => {
    const packet = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");
    expect(packet).toBe(buildTeluguReviewPacket());
    for (const [key] of ROUND_3) expect(packet, key).toContain(`| \`${key}\` |`);
  });
});
