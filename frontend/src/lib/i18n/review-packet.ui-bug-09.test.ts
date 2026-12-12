/**
 * ui-bug-09: the native-review packet carries every Telugu string the
 * cluster added or changed (what a server with a feature off says, the
 * tablet's empty name list, the Team page's PIN lines at the server's
 * length), each flagged with what the reviewer must check, before
 * te-fu-03's tail. review-packet.test.ts checks the whole committed file.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH } from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;

const NEW_KEYS: readonly MessageKey[] = [
  "screening.notAvailable",
  "team.sms.notAvailable",
  "worker.roster.disabled",
  "worker.roster.empty",
  "team.pin.validationExact",
];
const CHANGED_KEYS: readonly MessageKey[] = [
  "team.pin.validation",
  "team.pin.help",
  "team.pin.generate",
];

describe("the ui-bug-09 rows of the packet", () => {
  it("enters each new or changed string once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe((en as Record<MessageKey, string>)[key]);
    }
  });

  it("flags each one as new or changed in ui-bug-09, with its watch words still in the Telugu", () => {
    for (const [keys, label] of [
      [NEW_KEYS, "New in ui-bug-09"],
      [CHANGED_KEYS, "Changed in ui-bug-09"],
    ] as const) {
      for (const key of keys) {
        const flags = NATIVE_REVIEW_FLAGS.filter(
          (flag) => flag.key === key && flag.note.includes(label),
        );
        expect(flags, key).toHaveLength(1);
        expect(flags[0]!.watch, key).toBeTruthy();
        expect(TE[key], key).toContain(flags[0]!.watch);
      }
    }
  });

  it("names the Team page with the menu's own word and drops the fixed PIN lengths", () => {
    expect(TE["worker.roster.empty"]).toContain(TE["nav.team"]);
    expect(TE["team.pin.help"]).not.toMatch(/4–12|12 అంకె/);
    expect(en["team.pin.help"]).not.toMatch(/4–12|12 digits/);
    expect(TE["team.pin.generate"]).toContain("{n}");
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
