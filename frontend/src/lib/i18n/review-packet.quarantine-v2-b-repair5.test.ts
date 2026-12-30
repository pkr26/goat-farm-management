/**
 * quarantine-v2 round B, repair 5: the native-review packet carries every
 * Telugu string the repair added, once and flagged as new, and the five it
 * changed, each flagged with a live watch; the committed packet holds today's
 * Telugu. The list is read off the catalogs, so a string added to the repair's
 * block cannot miss the review.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_FLAGS,
  QV2B_R5_CHANGED_KEYS,
  QV2B_R5_EXTRA_KEYS,
  QV2B_R5_NEW_KEYS,
  QV2B_R5_REFUSAL_KEYS,
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_REFUSAL_KEYS,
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

/** The keys of the repair's own block at the end of en.ts. */
function blockKeys(): string[] {
  const source = readFileSync(join(import.meta.dirname, "en.ts"), "utf8");
  const block = source.slice(source.indexOf("// ---------- quarantine-v2 round B, repair 5 ----------"));
  return [...block.matchAll(/^ {2}"([\w.]+)":/gm)].map((match) => match[1]!);
}

describe("quarantine-v2 round B, repair 5: the packet", () => {
  it("lists every string of the repair's block, and no other", () => {
    const keys = blockKeys();
    expect(keys.length).toBeGreaterThan(100);
    expect([...QV2B_R5_NEW_KEYS].sort()).toEqual([...keys].sort());
  });

  it("enters each new string once, with its Telugu", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of QV2B_R5_NEW_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      expect(TE[key], key).toMatch(/[ఀ-౿]/u);
      expect(placeholders(TE[key]!), key).toEqual(placeholders(EN[key]));
    }
    for (const key of QV2B_R5_EXTRA_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of QV2B_R5_REFUSAL_KEYS) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((refusal) => refusal === key), key).toHaveLength(1);
    }
  });

  it("flags each new string as new, and each changed one with a live watch", () => {
    const flagged = (key: MessageKey, words: string) =>
      NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(words));
    for (const key of QV2B_R5_NEW_KEYS) {
      expect(flagged(key, "New in quarantine-v2 round B's fifth repair"), key).toHaveLength(1);
    }
    expect(QV2B_R5_CHANGED_KEYS).toHaveLength(5);
    for (const key of QV2B_R5_CHANGED_KEYS) {
      const [flag, ...more] = flagged(key, "Changed in quarantine-v2 round B's fifth repair");
      expect(more, key).toHaveLength(0);
      expect(flag?.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flag!.watch!);
    }
  });

  it("writes today's Telugu into the committed packet", () => {
    for (const key of [...QV2B_R5_NEW_KEYS, ...QV2B_R5_CHANGED_KEYS]) {
      const line = PACKET.split("\n").find((row) => row.startsWith(`| \`${key}\` |`));
      expect(line, key).toBeDefined();
      expect(line!, key).toContain(markdownCell(TE[key]!));
    }
  });
});
