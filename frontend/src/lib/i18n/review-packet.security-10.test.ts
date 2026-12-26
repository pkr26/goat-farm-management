/**
 * security-10: the native-review packet carries the three Telugu strings the
 * cluster added (the End shift question when the tablet could not check its
 * saved duties, and the alert when it could not read them), each flagged with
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
  "worker.endShiftConfirm.title_unknown",
  "worker.endShiftConfirm.description_unknown",
  "worker.outboxUnreadable",
];

describe("the security-10 rows of the packet", () => {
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

  it("flags each one as new in security-10, with its watch words still in the Telugu", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in security-10"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("never says the queue is full, and promises only that ending the shift deletes no saved duty", () => {
    for (const key of NEW_KEYS) {
      expect(EN[key], key).not.toMatch(/too many|full/i);
      expect(TE[key], key).not.toContain("చాలా ఉన్నాయి");
    }
    expect(EN["worker.endShiftConfirm.description_unknown"]).toContain("could not check");
    expect(EN["worker.endShiftConfirm.description_unknown"]).toContain(
      "will not delete any duties saved on this tablet",
    );
    expect(EN["worker.outboxUnreadable"]).toContain("tell the manager");
    // The End shift question keeps the shift words of the button it answers.
    expect(TE["worker.endShiftConfirm.title_unknown"]).toContain("షిఫ్ట్ ముగించ");
    expect(TE["worker.endShiftConfirm.description_unknown"]).toContain("షిఫ్ట్ ముగించ");
    expect(TE["worker.outboxUnreadable"]).toContain("మేనేజర్‌కు చెప్పండి");
    // The full-queue sentence keeps its own meaning for a queue that is full.
    expect(EN["worker.queueFull"]).toBe("Too many saved duties — reconnect before saving more.");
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
