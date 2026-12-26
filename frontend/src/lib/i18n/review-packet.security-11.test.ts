/**
 * security-11: the native-review packet carries the four Telugu strings the
 * cluster added (the farm picker's and the tablet setup's 'could not load
 * your farms', and the tablet's 'the farm did not load'), each flagged with
 * what the reviewer must check, before te-fu-03's tail.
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

const NEW_KEYS: readonly MessageKey[] = [
  "farmSelect.loadFailed.title",
  "farmSelect.loadFailed.description",
  "worker.farmUnavailable.title",
  "worker.farmUnavailable.description",
];

describe("the security-11 rows of the packet", () => {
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

  it("flags each one as new in security-11, with its watch words still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in security-11"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("never says the farms are gone, and keeps the person signed in with the buttons' own words", () => {
    // The failure is the list's, not the account's: never 'no farms'.
    expect(EN["farmSelect.loadFailed.title"]).not.toMatch(/no farms/i);
    expect(EN["farmSelect.loadFailed.description"]).toContain("does not mean you have no farms");
    expect(TE["farmSelect.loadFailed.title"]).not.toBe(TE["farmSelect.empty"]);
    expect(TE["worker.farmUnavailable.title"]).not.toBe(TE["worker.needFarm.title"]);
    for (const key of ["farmSelect.loadFailed.description", "worker.farmUnavailable.description"] as const) {
      expect(EN[key], key).toContain("still signed in");
      // The Retry the sentence names is the button's own label (common.retry).
      expect(TE[key], key).toContain(TE["common.retry"]!);
    }
    // The tablet's sentence names End shift in the button's own words.
    expect(EN["worker.farmUnavailable.description"]).toContain("End shift");
    expect(TE["worker.farmUnavailable.description"]).toContain(TE["worker.endShift"]!);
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
