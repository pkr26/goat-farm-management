/**
 * hfu-09 (F07): the native-review packet carries every new void string,
 * flagged, and the three void refusals in the refusal section; the committed
 * markdown is the fresh build.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  MEDICINE_FU_01_NEW_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  REVIEW_PACKET_PATH,
} from "./review-packet";

// medicine-fu-01 added void lines of its own (flagged as new there).
const LATER = new Set<string>(MEDICINE_FU_01_NEW_KEYS);
const NEW_KEYS = (Object.keys(en) as MessageKey[]).filter(
  (key) =>
    (key.startsWith("health.void.") && !LATER.has(key)) ||
    key === "health.round.combinedHint" ||
    key === "health.table.actions" ||
    key === "taskGen.health_record_void_catch_up_round" ||
    [
      "taskGen.programme.tt",
      "taskGen.programme.pre_kidding",
      "taskGen.programme.black_quarter",
      "taskGen.programme.johnes",
      "taskGen.programme.anthrax",
      "taskGen.programme.anti_coccidial",
    ].includes(key),
);

describe("the hfu-09 rows of the packet (F07)", () => {
  it("flags every new key as new in hfu-09", () => {
    expect(NEW_KEYS.length).toBeGreaterThanOrEqual(30);
    for (const key of NEW_KEYS) {
      const notes = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key).map((flag) => flag.note);
      expect(notes.some((note) => note.includes("New in hfu-09")), key).toBe(true);
    }
  });

  it("lists the void refusals with the other refusals", () => {
    for (const key of [
      "serverErrors.withdrawalVoidAck",
      "serverErrors.healthAlreadyVoided",
      "serverErrors.healthVoidOwnerOnly",
    ] as const) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS).toContain(key);
    }
  });

  it("fills the voiding section of the committed packet", () => {
    const packet = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");
    const start = packet.indexOf("Voiding a health record");
    expect(start).toBeGreaterThan(-1);
    const section = packet.slice(start, packet.indexOf("\n## ", start + 1));
    expect(section).toContain("`health.void.action`");
    expect(section).toContain("నమోదు రద్దు చేయండి");
    expect(section).toContain("New in hfu-09");
    expect(packet).toContain("`serverErrors.healthVoidOwnerOnly`");
  });
});
