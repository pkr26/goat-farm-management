/**
 * planning-01: the native-review packet carries every Telugu string the
 * Bakrid-calendar change added or rewrote (the editor's festival months, the
 * Planner's Bakrid-months line, the report's calendar-month sentences), each
 * flagged with what the reviewer must check, before te-fu-03's tail.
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
  "simulation.festivalMonths.auto",
  "simulation.festivalMonths.autoMonths",
  "simulation.festivalMonths.autoHelp",
  "simulation.festivalMonths.customize",
  "simulation.festivalMonths.reset",
  "simulation.festivalMonths.calendar",
  "simulation.festivalMonths.pastHorizon",
  "simulation.festivalMonths.fromDates",
  "simulation.narrative.festivalMonth",
  "simulation.narrative.festivalCustom",
  "planner.festivalMonths",
  "planner.festivalMonthsNone",
];
const CHANGED_KEYS: readonly MessageKey[] = [
  "simulation.validation.festivalMonths",
  "simulation.help.field.meta.start_year_month",
  "simulation.help.field.sales.festival_sale_months",
  "simulation.narrative.festivalNoSales",
  "simulation.narrative.festivalSales",
];

describe("the planning-01 rows of the packet", () => {
  it("enters each new or changed string once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new or changed in planning-01, with its watch words still in the Telugu", () => {
    for (const [keys, marker] of [
      [NEW_KEYS, "New in planning-01"],
      [CHANGED_KEYS, "Changed in planning-01"],
    ] as const) {
      for (const key of keys) {
        const flags = NATIVE_REVIEW_FLAGS.filter(
          (flag) => flag.key === key && flag.note.includes(marker),
        );
        expect(flags, key).toHaveLength(1);
        expect(flags[0]!.watch, key).toBeTruthy();
        expect(TE[key], key).toContain(flags[0]!.watch);
      }
    }
  });

  it("keeps the placeholders and the farm words the screens rely on", () => {
    for (const key of [...NEW_KEYS, ...CHANGED_KEYS]) {
      const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
      expect(placeholders(TE[key] ?? ""), key).toEqual(placeholders(EN[key]));
    }
    // One word for the Bakrid calendar on the chip, its reset and the report.
    for (const key of [
      "simulation.festivalMonths.auto",
      "simulation.festivalMonths.reset",
      "simulation.festivalMonths.autoMonths",
      "planner.festivalMonths",
    ] as const)
      expect(TE[key], key).toContain("బక్రీద్");
    // The help quotes the Customize button exactly.
    expect(TE["simulation.help.field.sales.festival_sale_months"]).toContain(
      TE["simulation.festivalMonths.customize"],
    );
    // The validation no longer names the horizon (months past it are left
    // out of the run, not refused).
    expect(EN["simulation.validation.festivalMonths"]).not.toContain("{horizon}");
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
