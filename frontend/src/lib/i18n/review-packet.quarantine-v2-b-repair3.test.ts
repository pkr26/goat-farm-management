/**
 * quarantine-v2 round B, repair 3: the native-review packet carries the
 * Telugu strings the repair added (the hint under the arrival FAMACHA score,
 * the pooled dung sample's liver fluke note and its Fasciola count request),
 * each once and flagged as new, and the two it changed (the presumptive
 * fluke drench's clause, the meat sale's brucellosis wait), each flagged as
 * changed with a live watch, with today's Telugu in the committed packet.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  QV2B_R3_CHANGED_KEYS,
  QV2B_R3_EXTRA_KEYS,
  QV2B_R3_NEW_KEYS,
  REVIEW_PACKET_PATH,
  markdownCell,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const ROWS = reviewSections().flatMap((section) => section.rows);
const PACKET = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");

describe("quarantine-v2 round B, repair 3: the packet", () => {
  it("enters each new string once, with its Telugu, the extras before te-fu-03's tail", () => {
    expect(QV2B_R3_NEW_KEYS).toEqual([
      "quarantine.arrival.famachaHint",
      "labTest.page.poolNoFlukeCount",
      "labTest.page.fasciolaRequired",
    ]);
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of QV2B_R3_NEW_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
      expect(ROWS.find((row) => row.key === key)?.te, key).toBe(TE[key]);
    }
    for (const key of QV2B_R3_EXTRA_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
  });

  it("flags each new string as new in the third repair, and each changed one with a live watch", () => {
    for (const key of QV2B_R3_NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in quarantine-v2 round B's third repair"),
      );
      expect(flags, key).toHaveLength(1);
    }
    expect(QV2B_R3_CHANGED_KEYS).toEqual([
      "taskGen.quarantine_fluke_drench_baseline_missed",
      "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
    ]);
    for (const key of QV2B_R3_CHANGED_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("Changed in quarantine-v2 round B's third repair"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("writes today's Telugu into the committed packet", () => {
    for (const key of [...QV2B_R3_NEW_KEYS, ...QV2B_R3_CHANGED_KEYS]) {
      const line = PACKET.split("\n").find((row) => row.startsWith(`| \`${key}\` |`));
      expect(line, key).toBeDefined();
      expect(line!, key).toContain(markdownCell(TE[key]!));
    }
  });
});
