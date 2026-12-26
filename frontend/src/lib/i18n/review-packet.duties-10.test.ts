/**
 * duties-10 (fe-worker-offline-8): the native-review packet carries the three
 * Telugu strings the cluster added to the tablet's saved-duties panel (the
 * label over the saved duties that wait to send or need review, the label
 * over the accepted receipts, and the button that shows every accepted one),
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
  "worker.receipts.needsAction",
  "worker.receipts.acceptedList",
  "worker.receipts.showAllAccepted",
];

const flagsOf = (key: MessageKey) =>
  NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes("New in duties-10"));

describe("the duties-10 rows of the packet", () => {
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

  it("flags each one as new in duties-10, with its watch words still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = flagsOf(key);
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("names only keys the catalogs hold", () => {
    for (const key of NEW_KEYS) {
      for (const [named] of flagsOf(key)[0]!.note.matchAll(/\b(?:worker|tasks|feedingInventory)\.[\w.]+\w/g)) {
        expect(KEYS, `${key}: ${named}`).toContain(named);
      }
    }
  });

  it("keeps the panel's words: the Clear question's two lists, the accepted word, and the count", () => {
    // The first list's label is the Clear question's own words for what it keeps.
    expect(TE["worker.receipts.clearAcceptedDescription"]).toContain(TE["worker.receipts.needsAction"]);
    expect(EN["worker.receipts.needsAction"]).toBe("Waiting to send or needing review");
    // The accepted list and its button say accepted as Clear accepted does.
    expect(TE["worker.receipts.clearAccepted"]).toContain("ఆమోదించిన రసీదు");
    expect(TE["worker.receipts.acceptedList"]).toContain("ఆమోదించిన రసీదు");
    expect(TE["worker.receipts.showAllAccepted"]).toContain("ఆమోదించిన");
    // Never the verifier's check word.
    for (const key of NEW_KEYS) expect(TE[key], key).not.toContain("ధృవీకర");
    expect(EN["worker.receipts.showAllAccepted"]).toContain("{count}");
    expect(TE["worker.receipts.showAllAccepted"]).toContain("{count}");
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
