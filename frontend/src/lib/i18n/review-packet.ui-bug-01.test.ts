/**
 * ui-bug-01 (F11): the native-review packet carries every new string of the
 * owner's Plan and Money notice, each flagged as new in ui-bug-01, and the
 * committed markdown is the fresh build (review-packet.test.ts checks the
 * whole file).
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, REVIEW_PACKET_PATH } from "./review-packet";
import te from "./te";

const NEW_KEYS: readonly MessageKey[] = [
  "team.roleChange.title",
  "team.roleChange.titlePlan",
  "team.roleChange.titleMoney",
  "team.roleChange.body",
  "team.roleChange.bodyPlan",
  "team.roleChange.bodyMoney",
  "team.roleChange.keep",
  "team.roleChange.giveBack",
  "team.roleChange.givenBack",
  "team.roleChange.kept",
  "serverErrors.roleChangeNoticeClosed",
  "serverErrors.roleChangeOwnerOnly",
];

describe("the ui-bug-01 rows of the packet (F11)", () => {
  it("lists exactly the twelve new keys of the notice", () => {
    const catalog = (Object.keys(en) as MessageKey[]).filter(
      (key) => key.startsWith("team.roleChange.") || key.startsWith("serverErrors.roleChange"),
    );
    expect([...catalog].sort()).toEqual([...NEW_KEYS].sort());
    for (const key of NEW_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS, key).toContain(key);
      expect((te as Partial<Record<MessageKey, string>>)[key], key).toBeTruthy();
    }
  });

  it("flags every new key as new in ui-bug-01, with its watch words still there", () => {
    for (const key of NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key);
      expect(
        flags.some((flag) => flag.note.includes("New in ui-bug-01")),
        key,
      ).toBe(true);
      for (const flag of flags) {
        if (flag.watch !== undefined) {
          expect((te as Partial<Record<MessageKey, string>>)[key], key).toContain(flag.watch);
        }
      }
    }
    const menu = NATIVE_REVIEW_FLAGS.filter((flag) => flag.watch === "మెనూలో").map((f) => f.key);
    expect(menu.sort()).toEqual(
      ["team.roleChange.body", "team.roleChange.bodyMoney", "team.roleChange.bodyPlan"].sort(),
    );
    const closed = NATIVE_REVIEW_FLAGS.find((flag) => flag.key === "serverErrors.roleChangeNoticeClosed");
    expect(closed?.note).toContain("సూచన");
  });

  it("puts the new keys in the committed packet", () => {
    const packet = readFileSync(
      join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH),
      "utf8",
    );
    for (const key of NEW_KEYS) expect(packet, key).toContain(`\`${key}\``);
    expect(packet).toContain("New in ui-bug-01");
  });
});
