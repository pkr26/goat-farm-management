/**
 * breeding-05 (fe-livestock-5), independent tests, round 3: the strings the
 * cluster added, read from the catalogs and from the committed native review
 * packet (docs/i18n/telugu-review-packet.md) the owner's reviewer reads.
 * (breeding-fu-01 removed the seventh, breeding.loss.ceilingHintEstimated:
 * an estimated pregnancy's loss now ends with its kidding window, so "she may
 * yet kid" can no longer be shown; breeding.loss.estimatedWindow replaced it.)
 *
 * Each must have a Telugu text that is not the English one, carry no English
 * word a worker would have to read, interpolate the same values as the English,
 * stand in the packet with that Telugu text, and be flagged for the reviewer.
 * The day counts are written as values ({days}, {dueDay}, {max}), never as
 * digits, so a change to the species profile cannot leave the Telugu wrong.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS } from "./review-packet";
import te from "./te";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;

const REPO = join(import.meta.dirname, "..", "..", "..", "..");
const PACKET_TEXT = readFileSync(join(REPO, "docs", "i18n", "telugu-review-packet.md"), "utf8");

const BREEDING_05_KEYS = [
  "breeding.ultrasound.validation.afterCeiling",
  "breeding.ultrasound.ceilingHint",
  "breeding.ultrasound.validation.pregnantAfterDue",
  "breeding.ultrasound.ceilingHintPregnant",
  "breeding.loss.validation.afterCeiling",
  "breeding.loss.ceilingHint",
] as const satisfies readonly MessageKey[];

function placeholders(text: string): string[] {
  return [...new Set([...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]!))].sort();
}

function withoutPlaceholders(text: string): string {
  return text.replace(/\{\w+\}/g, "");
}

/** The packet's markdown-cell form of a text (pipes escaped). */
function cell(text: string): string {
  return text.replace(/\|/g, "\\|");
}

describe("breeding-05 independent r3: the day-200 strings in both catalogs", () => {
  it.each(BREEDING_05_KEYS)("%s has its own Telugu with the English values", (key) => {
    const english = EN[key];
    const telugu = TE[key];
    expect(english, `${key} is missing from en.ts`).toBeTruthy();
    expect(telugu, `${key} is missing from te.ts`).toBeTruthy();
    expect(telugu).not.toBe(english);
    expect(placeholders(telugu as string)).toEqual(placeholders(english));
    // No Latin letters outside the {placeholders}: nothing left in English.
    expect(withoutPlaceholders(telugu as string)).not.toMatch(/[A-Za-z]/);
    // Telugu script carries the sentence.
    expect(telugu as string).toMatch(/[ఀ-౿]/);
    // The day counts come from the species profile, never typed as digits.
    expect(withoutPlaceholders(english)).not.toMatch(/\b(150|200)\b/);
    expect(withoutPlaceholders(telugu as string)).not.toMatch(/(150|200)/);
  });
});

describe("breeding-05 independent r3: the day-200 strings reach the native reviewer", () => {
  it.each(BREEDING_05_KEYS)("%s is entered in the packet with its Telugu, and flagged", (key) => {
    expect(NATIVE_REVIEW_EXTRA_KEYS).toContain(key);
    expect(NATIVE_REVIEW_FLAGS.some((flag) => flag.key === key)).toBe(true);
    const row = PACKET_TEXT.split("\n").find((line) => line.startsWith(`| \`${key}\` |`));
    expect(row, `${key} has no row in docs/i18n/telugu-review-packet.md`).toBeDefined();
    expect(row).toContain(cell(TE[key] as string));
    expect(row).toContain(cell(EN[key]));
    expect(row).toContain("breeding-05");
  });
});
