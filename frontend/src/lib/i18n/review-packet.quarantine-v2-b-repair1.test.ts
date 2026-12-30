/**
 * quarantine-v2 round B, repair 1 (RF-10, RF-11): the native-review packet
 * carries every Telugu string the repair added (the count fields and sample
 * floors, a sample's void, the smear's organism, the arrival check's Yes/No
 * answers and weight question, the reactor label, a finding awaiting the
 * vet's clearance, the day-30 visit's void, the dose line's weight source,
 * the re-weighed tick, the meat sale's certificate, the duty-text variants
 * and the new refusals), each once and flagged as new; and the four strings
 * it changed (the OPG rule, the arrival check's temperature and sexes-apart
 * labels, the brucellosis isolation duty), each flagged as changed, with
 * today's Telugu in the committed packet.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  QV2B_R1_EXTRA_KEYS,
  QV2B_R1_NEW_KEYS,
  REVIEW_PACKET_PATH,
  markdownCell,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const ROWS = reviewSections().flatMap((section) => section.rows);
const PACKET = readFileSync(join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH), "utf8");

const CHANGED: readonly MessageKey[] = [
  "labTest.page.opgRule",
  "quarantine.arrival.temperature",
  "quarantine.arrival.sexesApart",
  "taskGen.brucellosis_isolate",
];

describe("quarantine-v2 round B, repair 1: the packet", () => {
  it("enters each new string once, with its Telugu, and the extras before te-fu-03's tail", () => {
    expect(QV2B_R1_NEW_KEYS.length).toBeGreaterThan(50);
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of QV2B_R1_NEW_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      expect(TE[key], key).toBeTruthy();
      expect(ROWS.find((row) => row.key === key)?.te, key).toBe(TE[key]);
      expect(EN[key], key).toBeTruthy();
    }
    for (const key of QV2B_R1_EXTRA_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of QV2B_R1_NEW_KEYS.filter((item) => item.startsWith("serverErrors."))) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((refusal) => refusal === key), key).toHaveLength(1);
    }
  });

  it("flags each new string as new in the repair, and each changed one as changed with a live watch", () => {
    for (const key of QV2B_R1_NEW_KEYS) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in quarantine-v2 round B's repair"),
      );
      expect(flags, key).toHaveLength(1);
    }
    for (const key of CHANGED) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("Changed in quarantine-v2 round B's repair"),
      );
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("holds the corrected Telugu (RF-11)", () => {
    expect(TE["quarantine.arrival.temperature"]).toBe("ఉష్ణోగ్రత (°C)");
    expect(TE["quarantine.arrival.sexesApart"]).toContain("ఆడ మేకల నుండి వేరుగా");
    expect(TE["taskGen.brucellosis_isolate"]).toContain("గర్భిణీ స్త్రీలు");
    // The OPG rule names the drugs, never the vet's choice.
    expect(TE["labTest.page.opgRule"]).toContain("టోల్ట్రాజురిల్");
    expect(TE["labTest.page.opgRule"]).toContain("ఆంప్రోలియం");
    expect(EN["labTest.page.opgRule"].toLowerCase()).not.toContain("the vet names");
  });

  it("writes today's Telugu into the committed packet", () => {
    for (const key of [...QV2B_R1_NEW_KEYS, ...CHANGED]) {
      const line = PACKET.split("\n").find((row) => row.startsWith(`| \`${key}\` |`));
      expect(line, key).toBeDefined();
      expect(line!, key).toContain(markdownCell(TE[key]!));
    }
  });
});
