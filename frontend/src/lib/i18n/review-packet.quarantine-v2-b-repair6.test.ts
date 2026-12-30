/**
 * quarantine-v2 round B, repair 6: the native-review packet carries every
 * Telugu string the repair added, once and flagged as new, and the two it
 * changed, each flagged with a live watch; the committed packet holds today's
 * Telugu. The list is read off the repair's own block of en.ts, so a string
 * added to the block cannot miss the review.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  QV2B_R6_CHANGED_KEYS,
  QV2B_R6_EXTRA_KEYS,
  QV2B_R6_NEW_KEYS,
  QV2B_R6_REFUSAL_KEYS,
  REVIEW_PACKET_PATH,
  markdownCell,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const ROWS = reviewSections().flatMap((section) => section.rows);
const PACKET = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");
const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((match) => match[1]).sort();

const START = "// ---------- quarantine-v2 round B, repair 6 ----------";
const END = "// ---------- quarantine-v2 round B, repair 5 ----------";

/** The keys of the repair's own block, which ends where repair 5's begins. */
function blockKeys(file: string): string[] {
  const source = readFileSync(join(import.meta.dirname, file), "utf8");
  const from = source.indexOf(START);
  const to = source.indexOf(END);
  expect(from).toBeGreaterThan(-1);
  expect(to).toBeGreaterThan(from);
  return [...source.slice(from, to).matchAll(/^ {2}"([\w.]+)":/gm)].map((match) => match[1]!);
}

describe("quarantine-v2 round B, repair 6: the packet", () => {
  it("lists every string of the repair's block, in both catalogs, and no other", () => {
    expect([...QV2B_R6_NEW_KEYS].sort()).toEqual([...blockKeys("en.ts")].sort());
    expect(blockKeys("te.ts")).toEqual(blockKeys("en.ts"));
  });

  it("enters each new string once, with its Telugu and the same placeholders", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of [...QV2B_R6_NEW_KEYS, ...QV2B_R6_CHANGED_KEYS]) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      expect(TE[key], key).toMatch(/[ఀ-౿]/u);
      expect(placeholders(TE[key]!), key).toEqual(placeholders(EN[key]));
    }
    for (const key of QV2B_R6_EXTRA_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeGreaterThan(-1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of QV2B_R6_REFUSAL_KEYS) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((refusal) => refusal === key), key).toHaveLength(1);
    }
  });

  it("flags each new string as new, and each changed one with a live watch", () => {
    const flagged = (key: MessageKey, words: string) =>
      NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(words));
    for (const key of QV2B_R6_NEW_KEYS) {
      expect(flagged(key, "New in quarantine-v2 round B's sixth repair"), key).toHaveLength(1);
    }
    expect(QV2B_R6_CHANGED_KEYS).toHaveLength(2);
    for (const key of QV2B_R6_CHANGED_KEYS) {
      const [flag, ...more] = flagged(key, "Changed in quarantine-v2 round B's sixth repair");
      expect(more, key).toHaveLength(0);
      expect(flag?.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flag!.watch!);
    }
  });

  it("writes today's Telugu into the committed packet", () => {
    for (const key of [...QV2B_R6_NEW_KEYS, ...QV2B_R6_CHANGED_KEYS]) {
      const line = PACKET.split("\n").find((row) => row.startsWith(`| \`${key}\` |`));
      expect(line, key).toBeDefined();
      expect(line!, key).toContain(markdownCell(TE[key]!));
    }
  });

  it("says what an empty day does at the first treatment and at the repeat, never 'not at all'", () => {
    // Finding 1 of the sixth verification: the dialog said an empty day means
    // 'not at all', and the shed's repeat asked for the goat again.
    expect(EN["quarantine.leaveOut.againOn"]).not.toMatch(/not at all/i);
    expect(TE["quarantine.leaveOut.againOn"]).not.toContain("అడగం");
    expect(EN["quarantine.leaveOut.repeatHint"]).toMatch(/asks about them again, 14 days after/);
    expect(TE["quarantine.leaveOut.repeatHint"]).toContain("14 రోజులకు");
    expect(EN["quarantine.leaveOut.neverHint"]).toMatch(/not treated for this finding/);
  });
});
