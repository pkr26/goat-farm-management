/**
 * duties-11 (fe-worker-offline-9): the native-review packet carries the Telugu
 * strings the cluster added to the tablet's saved-duties panel (the Done and
 * Skip lines, the due date, the time recorded, the animal, the offline mark
 * and the offline draft's help line) and the Dismiss question it rewrote,
 * each flagged with what the reviewer must check, before te-fu-03's tail.
 * review-packet.test.ts checks the whole committed file.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH } from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const KEYS = new Set<string>(Object.keys(en));

const NEW_KEYS: readonly MessageKey[] = [
  "worker.receipts.completedLine",
  "worker.receipts.skippedLine",
  "worker.receipts.due",
  "worker.receipts.recordedAt",
  "worker.receipts.animal",
  "worker.receipts.recordedOffline",
  "worker.receipts.offlineHelp",
];
const CHANGED_KEYS: readonly MessageKey[] = ["worker.receipts.dismissDescription"];
const ALL_KEYS = [...NEW_KEYS, ...CHANGED_KEYS];

const flagsOf = (key: MessageKey) =>
  NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && /(?:New|Rewritten) in duties-11/.test(flag.note));

describe("the duties-11 rows of the packet", () => {
  it("enters each new or changed string once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of ALL_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new or rewritten in duties-11, with its watch words still in the Telugu", () => {
    for (const key of ALL_KEYS) {
      const flags = flagsOf(key);
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("names only keys the catalogs hold", () => {
    for (const key of ALL_KEYS) {
      for (const [named] of flagsOf(key)[0]!.note.matchAll(/\b(?:worker|tasks|dashboard)\.[\w.]+\w/g)) {
        expect(KEYS, `${key}: ${named}`).toContain(named);
      }
    }
  });

  it("keeps the placeholders and the board's own words", () => {
    for (const key of ["worker.receipts.completedLine", "worker.receipts.skippedLine"] as const) {
      expect(EN[key], key).toContain("{title}");
      expect(TE[key], key).toContain("{title}");
    }
    expect(TE["worker.receipts.due"]).toContain("{date}");
    expect(TE["worker.receipts.recordedAt"]).toContain("{time}");
    expect(TE["worker.receipts.animal"]).toContain("{tag}");
    // The Done line says what the Done button says.
    expect(TE["worker.receipts.completedLine"]).toContain(TE["worker.complete"]);
    // The Dismiss question no longer names a task number: the duty is shown above it.
    expect(EN["worker.receipts.dismissDescription"]).not.toContain("{id}");
    expect(TE["worker.receipts.dismissDescription"]).not.toContain("{id}");
    // Never the verifier's check word.
    for (const key of ALL_KEYS) expect(TE[key], key).not.toContain("ధృవీకర");
  });

  it("puts the rows in the committed packet", () => {
    const packet = readFileSync(
      join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH),
      "utf8",
    );
    for (const key of ALL_KEYS) {
      expect(packet, key).toContain(`| \`${key}\` |`);
    }
  });
});
