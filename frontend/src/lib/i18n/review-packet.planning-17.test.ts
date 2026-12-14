/**
 * planning-17: the native-review packet carries the Telugu strings the male
 * weight curve fix added or changed (the editor's adult buck floor, the
 * calibration's evidence line and the premium's help), each flagged with what
 * the reviewer must check, before te-fu-03's tail. review-packet.test.ts
 * checks the whole committed file.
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
  "simulation.validation.adultMaleWeight",
  "simulation.evidence.method.adultMaleWeightFloor",
];
const CHANGED_KEYS: readonly MessageKey[] = ["simulation.help.field.growth.young_male_weight_premium"];
const KEYS = [...NEW_KEYS, ...CHANGED_KEYS];

describe("the planning-17 rows of the packet", () => {
  it("enters each string once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new or changed in planning-17, with its watch words still in the Telugu", () => {
    for (const key of KEYS) {
      const marker = NEW_KEYS.includes(key) ? "New in planning-17" : "Changed in planning-17";
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(marker));
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("keeps the placeholders and one word for the young-male premium", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    for (const key of KEYS) expect(placeholders(TE[key] ?? ""), key).toEqual(placeholders(EN[key]));
    const premium = "మగ పిల్లల అదనపు బరువు వాటా";
    for (const key of KEYS) expect(TE[key], key).toContain(premium);
    // The help says the premium stops at 12 months.
    expect(TE["simulation.help.field.growth.young_male_weight_premium"]).toContain("12 నెలల వరకు");
  });

  it("puts the rows in the committed packet", () => {
    const packet = readFileSync(
      join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH),
      "utf8",
    );
    for (const key of KEYS) expect(packet, key).toContain(`| \`${key}\` |`);
  });
});
