/**
 * quarantine-v2 round B, repair 4: the native-review packet carries the
 * Telugu strings the repair added (a doe that looked late in pregnancy at the
 * arrival check, a sale with a Johne's test open), each once and flagged as
 * new, and the three it changed (the re-drench catch-up's levamisole rule and
 * the two second skin treatments' late-pregnancy rule), each flagged as
 * changed with a live watch, with today's Telugu in the committed packet.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  QV2B_R4_CHANGED_KEYS,
  QV2B_R4_EXTRA_KEYS,
  QV2B_R4_NEW_KEYS,
  REVIEW_PACKET_PATH,
  markdownCell,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const ROWS = reviewSections().flatMap((section) => section.rows);
const PACKET = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");

describe("quarantine-v2 round B, repair 4: the packet", () => {
  it("enters each new string once, with its Telugu, the extras before te-fu-03's tail", () => {
    expect(QV2B_R4_NEW_KEYS).toEqual([
      "health.deferral.pprLateLook",
      "health.medicine.caution.tickFeverLateLook",
      "taskGen.quarantine_scan_review_looks_pregnant",
      "serverErrors.slaughterOnly.JOHNES_PENDING",
    ]);
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of QV2B_R4_NEW_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
      expect(ROWS.find((row) => row.key === key)?.te, key).toBe(TE[key]);
    }
    for (const key of QV2B_R4_EXTRA_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of QV2B_R4_NEW_KEYS.filter((item) => item.startsWith("serverErrors."))) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((refusal) => refusal === key), key).toHaveLength(1);
    }
  });

  it("flags each new string as new in the fourth repair, and each changed one with a live watch", () => {
    for (const key of QV2B_R4_NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in quarantine-v2 round B's fourth repair"),
      );
      expect(flags, key).toHaveLength(1);
    }
    expect(QV2B_R4_CHANGED_KEYS).toEqual([
      "taskGen.quarantine_drench_catch_up_redrench",
      "taskGen.quarantine_skin_repeat",
      "taskGen.quarantine_skin_repeat_late",
    ]);
    for (const key of QV2B_R4_CHANGED_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("Changed in quarantine-v2 round B's fourth repair"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("writes today's Telugu into the committed packet", () => {
    for (const key of [...QV2B_R4_NEW_KEYS, ...QV2B_R4_CHANGED_KEYS]) {
      const line = PACKET.split("\n").find((row) => row.startsWith(`| \`${key}\` |`));
      expect(line, key).toBeDefined();
      expect(line!, key).toContain(markdownCell(TE[key]!));
    }
  });
});
