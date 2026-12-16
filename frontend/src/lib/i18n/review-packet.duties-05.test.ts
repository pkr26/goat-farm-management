/**
 * duties-05: the native-review packet carries every Telugu string the cluster
 * added (the tablet's job-named Record buttons, its refusal to save a Done for
 * a form duty, and the sentence for a form duty with no link), each flagged
 * with what the reviewer must check, plus the fallback button whose English
 * changed, before te-fu-03's tail. review-packet.test.ts checks the whole
 * committed file.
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
  "worker.recordVaccination",
  "worker.recordDeworming",
  "worker.recordScan",
  "worker.recordKidding",
  "worker.formRequired",
  "tasks.formNoLink",
];
const CHANGED_KEYS: readonly MessageKey[] = ["worker.openForm"];

describe("the duties-05 rows of the packet", () => {
  it("enters each new or changed string once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one, with its watch words still in the Telugu", () => {
    for (const [keys, marker] of [
      [NEW_KEYS, "New in duties-05"],
      [CHANGED_KEYS, "Changed in duties-05"],
    ] as const) {
      for (const key of keys) {
        const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(marker));
        expect(flags, key).toHaveLength(1);
        expect(flags[0]!.watch, key).toBeTruthy();
        expect(TE[key], key).toContain(flags[0]!.watch);
      }
    }
  });

  it("uses the spec's words, the glossary's deworming word and its record-details action", () => {
    expect(EN["worker.recordVaccination"]).toBe("Record vaccination");
    expect(EN["worker.recordDeworming"]).toBe("Record deworming");
    expect(EN["worker.recordScan"]).toBe("Record scan result");
    expect(EN["worker.recordKidding"]).toBe("Record kidding");
    expect(EN["worker.openForm"]).toBe("Record details");
    expect(EN["worker.formRequired"]).toBe("Use the Record button for this duty.");
    expect(TE["worker.recordVaccination"]).toBe("టీకా నమోదు చేయండి");
    // UI-012's draft 'నట్టల మందు' predates te-fu-02's glossary word.
    expect(TE["worker.recordDeworming"]).toBe(`${TE_CORE_TERMS.deworm.word} నమోదు చేయండి`);
    expect(TE["worker.recordDeworming"]).not.toContain(TE_CORE_TERMS.deworm.alternative);
    expect(TE["worker.recordScan"]).toBe("స్కాన్ ఫలితం నమోదు చేయండి");
    expect(TE["worker.recordKidding"]).toBe("ఈత నమోదు చేయండి");
    expect(TE["worker.recordKidding"]).toBe(TE["kidding.header.record"]);
    expect(TE["worker.openForm"]).toBe(TE_CORE_TERMS.recordDetails.word);
    expect(TE["worker.formRequired"]).toBe("ఈ పనికి నమోదు బటన్ వాడండి.");
    // Every one is an action with the record word, never ఫారం (farm).
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      expect(TE[key], key).toContain("నమోదు");
      expect(TE[key], key).not.toMatch(/ఫార/u);
    }
  });

  it("puts the rows in the committed packet", () => {
    const packet = readFileSync(
      join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH),
      "utf8",
    );
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      expect(packet, key).toContain(`| \`${key}\` |`);
    }
  });
});
