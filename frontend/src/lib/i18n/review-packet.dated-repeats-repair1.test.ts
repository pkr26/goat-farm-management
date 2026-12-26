/**
 * dated-repeats-and-young-stock-guards repair 1 (RT-24): the native-review
 * packet carries every Telugu string the repair added or changed, each once
 * among the extra keys (before te-fu-03's tail) or in its own section, with
 * its own Telugu, flagged with a watch word the Telugu still holds; the
 * Telugu keeps the English's placeholders and numbers. review-packet.test.ts
 * checks the committed file against the builder.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, reviewSections } from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;

const NEW_KEYS: readonly MessageKey[] = [
  "health.deferral.spacingFmdFirstDose",
  "health.deferral.spacingFmdFirstDue",
  "health.form.clostridialAfterFmdOne",
  "health.form.clostridialAfterFmdPen",
  "health.form.clostridialAfterFmdPenOne",
  "health.form.liveDoseNearOne",
  "health.form.liveDoseNearPen",
  "health.form.liveDoseNearPenOne",
];
// Changed by the repair: the first five keep this cluster's own flag (its
// note now says what repair 1 changed), the young-stock notes get one.
const CHANGED_KEYS: readonly MessageKey[] = [
  "health.deferral.secondDoseSeason",
  "health.vaxGuide.reason.spacing",
  "health.vaxGuide.reason.secondDoseSeason",
  "health.form.fmdNearClostridialOne",
  "health.form.fmdNearClostridialPen",
  "health.form.fmdNearClostridialPenOne",
  "health.round.youngStockNote",
  "health.round.youngStockNoteOne",
];
const ROWS = new Map(reviewSections().flatMap((section) => section.rows).map((row) => [row.key, row]));

describe("the dated-repeats-and-young-stock-guards repair 1 rows of the packet", () => {
  it("lists the new strings among the extra keys before te-fu-03's tail, once each", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of NEW_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
  });

  it("shows each new and changed string once, with its own Telugu", () => {
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      const row = ROWS.get(key);
      expect(row, key).toBeDefined();
      expect(row!.te, key).toBeTruthy();
      expect(row!.te, key).not.toBe(EN[key]);
    }
  });

  it("flags each, with its watch word still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) =>
          flag.key === key && flag.note.includes("New in dated-repeats-and-young-stock-guards repair 1"),
      );
      expect(flags, key).toHaveLength(1);
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
    for (const key of CHANGED_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) =>
          flag.key === key &&
          (flag.note.includes("repair 1") || flag.note.includes("Repair 1") || flag.note.includes("Black Quarter")),
      );
      expect(flags.length, key).toBeGreaterThan(0);
      for (const flag of flags) expect(TE[key], key).toContain(flag.watch);
    }
  });

  it("keeps the Telugu's placeholders and numbers the English states", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    const numbers = (text: string) =>
      [...text.replace(/\{\w+\}/g, "").matchAll(/\d+(?:\.\d+)?/g)].map((m) => m[0]).sort();
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      expect(placeholders(TE[key]!), key).toEqual(placeholders(EN[key]));
      expect(numbers(TE[key]!), key).toEqual(numbers(EN[key]));
    }
  });

  it("names Black Quarter beside ET and tetanus in every FMD-clostridial warning", () => {
    for (const key of [
      "health.form.fmdNearClostridialOne",
      "health.form.fmdNearClostridialPen",
      "health.form.fmdNearClostridialPenOne",
      "health.form.clostridialAfterFmdOne",
      "health.form.clostridialAfterFmdPen",
      "health.form.clostridialAfterFmdPenOne",
    ] as const) {
      expect(EN[key], key).toContain("Black Quarter");
      expect(TE[key], key).toContain("జబ్బవాపు");
    }
  });
});
