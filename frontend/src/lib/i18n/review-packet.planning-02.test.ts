/**
 * planning-02: the native-review packet carries the Telugu strings the
 * Qurbani-age change added or changed (the dashboard's Bakrid advice, the
 * Simulation editor's two festival fields with their options, unit and label
 * word, the uplift and hold help, the calibration's evidence lines, the
 * report's eligibility phrases and warnings), each flagged with what the
 * reviewer must check, before te-fu-03's tail. The report's festival
 * sentences stay in planning-01's rows and the hold's help in te-fu-02's, each
 * flagged again. review-packet.test.ts checks the whole committed file.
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
  "dashboard.advisory.bakridHold_one",
  "dashboard.advisory.bakridTooYoung",
  "dashboard.advisory.bakridTooYoung_one",
  "simulation.help.field.sales.festival_min_age_months",
  "simulation.help.field.sales.festival_uplift_scope",
  "simulation.option.festivalScopeMales",
  "simulation.option.festivalScopeAll",
  "simulation.unit.monthsZeroAnyAge",
  "simulation.token.scope",
  "simulation.narrative.eligibleMales",
  "simulation.narrative.eligibleAnimals",
  "simulation.narrative.eligibleMalesAnyAge",
  "simulation.narrative.eligibleAnimalsAnyAge",
  "simulation.narrative.festivalNoEligible",
  "simulation.narrative.festivalShortHold",
];
const CHANGED_KEYS: readonly MessageKey[] = [
  "dashboard.advisory.bakridHold",
  "simulation.help.field.sales.eid_price_uplift",
  "simulation.evidence.method.salePrice",
  "simulation.evidence.method.cullPrice",
];
// Changed here, listed in an earlier cluster's rows: flagged, not re-listed.
const CHANGED_ELSEWHERE: readonly MessageKey[] = [
  "simulation.help.field.sales.festival_hold_months",
  "simulation.narrative.festivalSales",
  "simulation.narrative.festivalNoSales",
];
const OWN_ROWS = [...NEW_KEYS, ...CHANGED_KEYS];
const ALL = [...OWN_ROWS, ...CHANGED_ELSEWHERE];

describe("the planning-02 rows of the packet", () => {
  it("enters each of its strings once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of OWN_ROWS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    // The strings an earlier cluster listed keep their one row.
    for (const key of CHANGED_ELSEWHERE) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
    }
    for (const key of ALL) {
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new or changed in planning-02, with its watch words still in the Telugu", () => {
    for (const key of ALL) {
      const marker = NEW_KEYS.includes(key) ? "New in planning-02" : "Changed in planning-02";
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(marker));
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("keeps the placeholders, the Qurbani word and the hold word", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    for (const key of ALL) expect(placeholders(TE[key] ?? ""), key).toEqual(placeholders(EN[key]));
    for (const key of [
      "dashboard.advisory.bakridHold",
      "dashboard.advisory.bakridHold_one",
      "dashboard.advisory.bakridTooYoung",
      "dashboard.advisory.bakridTooYoung_one",
      "simulation.help.field.sales.eid_price_uplift",
      "simulation.help.field.sales.festival_min_age_months",
    ] as const) {
      expect(TE[key], key).toContain("ఖుర్బానీ");
    }
    // 'Do not hold them' uses the hold word the old advice and the editor use.
    expect(TE["dashboard.advisory.bakridTooYoung"]).toContain("ఆపి ఉంచకుండా");
    expect(TE["simulation.token.hold"]).toBe("ఆపి ఉంచడం");
    // The old 'hold for the festival price' line is gone from the advice.
    expect(TE["dashboard.advisory.bakridHold"]).not.toContain("పండుగ ధర కోసం ఆపి ఉంచండి");
  });

  it("puts the rows in the committed packet", () => {
    const packet = readFileSync(
      join(import.meta.dirname, "..", "..", "..", "..", REVIEW_PACKET_PATH),
      "utf8",
    );
    for (const key of ALL) expect(packet, key).toContain(`| \`${key}\` |`);
  });
});
