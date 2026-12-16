/**
 * grp-duties-1 (duties-07 and duties-09, UI-053): the native-review packet
 * carries the five Telugu strings the cluster added to the tablet's duty card
 * and offline page (the 'Sent back' badge and note, and the card's saved,
 * needs-checking and sent states), each flagged with what the reviewer must
 * check, before te-fu-03's tail. review-packet.test.ts checks the whole
 * committed file.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH } from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;

const NEW_KEYS: readonly MessageKey[] = [
  "worker.card.sentBack",
  "worker.card.sentBackNote",
  "worker.card.saved",
  "worker.card.needsReview",
  "worker.card.sent",
];

describe("the grp-duties-1 rows of the packet", () => {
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

  it("flags each one as new in duties-07 and duties-09, with its watch words still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in duties-07 and duties-09"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("keeps the verifier's note in both catalogs, and the tablet's own words for its states", () => {
    expect(EN["worker.card.sentBackNote"]).toBe("Sent back: {note}");
    expect(TE["worker.card.sentBackNote"]).toContain("{note}");
    // The badge and the note open with the same words.
    expect(TE["worker.card.sentBackNote"]!.startsWith(TE["worker.card.sentBack"]!)).toBe(true);
    // 'Saved on tablet' names the tablet, as the other saved-duty lines do.
    expect(TE["worker.card.saved"]).toContain("టాబ్లెట్");
    expect(TE["worker.card.saved"]).toContain("సేవ్");
    // A saved duty is never called sent, and a sent one never saved.
    expect(TE["worker.card.saved"]).not.toContain("పంప");
    expect(TE["worker.card.sent"]).not.toContain("సేవ్");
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
