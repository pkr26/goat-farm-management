/**
 * quarantine-v2 round B, repair 7: the native-review packet carries every Telugu
 * string the repair added, once and flagged as new; the committed packet holds
 * today's Telugu. The list is read off the repair's own block of en.ts, so a
 * string added to the block cannot miss the review.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  QV2B_R7_EXTRA_KEYS,
  QV2B_R7_NEW_KEYS,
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

const START = "// ---------- quarantine-v2 round B, repair 7 ----------";
const END = "// ---------- quarantine-v2 round B, repair 6 ----------";

/** The keys of the repair's own block, which ends where repair 6's begins. */
function blockKeys(file: string): string[] {
  const source = readFileSync(join(import.meta.dirname, file), "utf8");
  const from = source.indexOf(START);
  const to = source.indexOf(END);
  expect(from).toBeGreaterThan(-1);
  expect(to).toBeGreaterThan(from);
  return [...source.slice(from, to).matchAll(/^ {2}"([\w.]+)":/gm)].map((match) => match[1]!);
}

describe("quarantine-v2 round B, repair 7: the packet", () => {
  it("lists every string of the repair's block, in both catalogs, and no other", () => {
    expect([...QV2B_R7_NEW_KEYS].sort()).toEqual([...blockKeys("en.ts")].sort());
    expect(blockKeys("te.ts")).toEqual(blockKeys("en.ts"));
  });

  it("enters each new string once, with its Telugu and the same placeholders", () => {
    for (const key of QV2B_R7_NEW_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      expect(TE[key], key).toMatch(/[ఀ-౿]/u);
      expect(placeholders(TE[key]!), key).toEqual(placeholders(EN[key]));
    }
    for (const key of QV2B_R7_EXTRA_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
    }
  });

  it("flags each new string as new", () => {
    for (const key of QV2B_R7_NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in quarantine-v2 round B's seventh repair"),
      );
      expect(flags, key).toHaveLength(1);
    }
  });

  it("writes today's Telugu into the committed packet", () => {
    for (const key of QV2B_R7_NEW_KEYS) {
      const line = PACKET.split("\n").find((row) => row.startsWith(`| \`${key}\` |`));
      expect(line, key).toBeDefined();
      expect(line!, key).toContain(markdownCell(TE[key]!));
    }
  });

  it("names the drug that failed, the day and the next one in every text of the re-treat", () => {
    for (const key of [
      "taskGen.quarantine_skin_retreat",
      "taskGen.quarantine_some_skin_retreat",
      "taskGen.quarantine_one_skin_retreat",
      "taskGen.quarantine_tick_drug",
    ] as const) {
      for (const text of [EN[key], TE[key]!]) {
        for (const name of ["{failed}", "{failed_on}", "{next}"]) expect(text, key).toContain(name);
      }
    }
  });
});
