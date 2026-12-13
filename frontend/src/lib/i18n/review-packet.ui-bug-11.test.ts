/**
 * ui-bug-11: the native-review packet carries every Telugu string the
 * Planner's replace confirm and "Use farm records" summary added, each flagged
 * with what the reviewer must check, before te-fu-03's tail.
 * review-packet.test.ts checks the whole committed file.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH } from "./review-packet";
import te from "./te";
import { TE_CORE_TERMS } from "./te-glossary";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;

const NEW_KEYS: readonly MessageKey[] = [
  "planner.basis.replaceConfirm.title",
  "planner.basis.replaceConfirm.body",
  "planner.basis.replaceConfirm.replace",
  "planner.basis.replaceConfirm.keep",
  "planner.calibration.summary",
  "planner.calibration.warningsTitle",
];

describe("the ui-bug-11 rows of the packet", () => {
  it("enters each new string once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of NEW_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new in ui-bug-11, with its watch words still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in ui-bug-11"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("keeps the placeholders and the glossary's herd word", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    for (const key of NEW_KEYS) {
      expect(placeholders(TE[key] ?? ""), key).toEqual(placeholders(EN[key]));
    }
    expect(TE["planner.basis.replaceConfirm.body"]).toContain(`${TE_CORE_TERMS.herd.word} సంఖ్యలు`);
    // The confirm's buttons are the two choices its body names.
    expect(TE["planner.basis.replaceConfirm.title"]).toContain("మార్చ");
    expect(TE["planner.basis.replaceConfirm.replace"]).toContain("మార్చ");
    expect(TE["planner.basis.replaceConfirm.keep"]).toContain("ఉంచు");
  });

  it("puts the rows in the committed packet", () => {
    const packet = readFileSync(
      join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH),
      "utf8",
    );
    for (const key of NEW_KEYS) {
      expect(packet, key).toContain(`| \`${key}\` |`);
    }
  });
});
