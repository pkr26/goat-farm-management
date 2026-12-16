/**
 * duties-06 (UI-030): the native-review packet carries the five Telugu back
 * link strings the cluster added (the duty board, the pens, a purchase batch,
 * another animal, and any other page), each flagged with what the reviewer
 * must check, before te-fu-03's tail. review-packet.test.ts checks the whole
 * committed file.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH } from "./review-packet";
import te from "./te";
import { TE_CORE_TERMS, TE_PEN } from "./te-glossary";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;

const NEW_KEYS: readonly MessageKey[] = [
  "nav.back.duties",
  "nav.back.pens",
  "nav.back.batch",
  "nav.back.animal",
  "nav.back.previous",
];

describe("the duties-06 rows of the packet", () => {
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

  it("flags each one as new in duties-06, with its watch words still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in duties-06"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("uses the glossary's duty and pen words, and keeps every placeholder", () => {
    // Duties are పనులు (never విధులు), as the manager board's back link says.
    expect(TE["nav.back.duties"]).toContain(TE_CORE_TERMS.duty.oblique);
    expect(TE["nav.back.duties"]).toBe(TE["animalDetail.back.tasks"]);
    // 'To the pens' in the glossary's own form.
    expect(TE["nav.back.pens"]).toContain(TE_PEN.toMany);
    // The batch is named as the batch dialog's title names it.
    expect(TE["nav.back.batch"]).toContain(TE["purchases.detail.title"]!);
    expect(EN["nav.back.batch"]).toContain("{id}");
    expect(EN["nav.back.animal"]).toContain("{tag}");
    expect(TE["nav.back.animal"]).toContain("{tag}");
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
