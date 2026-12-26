/**
 * dated-repeats-and-young-stock-guards: the native-review packet carries
 * every Telugu string the cluster added or changed (the booster round's new
 * name with its dated repeats, the kids' second PPR and goat pox round, the
 * second-dose season's reason bullet and deferral line, and a kid's FMD
 * moved to next month's kids' round by an ET step), each once, with its own
 * Telugu, flagged new or changed here with a watch word the Telugu still
 * holds. review-packet.test.ts checks the whole committed file.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import { NATIVE_REVIEW_EXTRA_KEYS, NATIVE_REVIEW_FLAGS, reviewSections } from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;

const NEW_TITLES: readonly MessageKey[] = ["taskGen.young_stock_second_dose_round"];
const NEW_EXTRA: readonly MessageKey[] = [
  "health.vaxGuide.reason.secondDoseSeason",
  "health.deferral.spacingMonthDose",
  "health.deferral.spacingMonthListed",
  "health.deferral.spacingMonthHold",
  "health.deferral.secondDoseSeason",
  "health.form.etProtocolNextDueHintFinisher",
  "health.form.etProtocolNextDueHintGrower",
  "health.form.etProtocolNextDueHintEarlyCourse",
  "health.form.etProtocolNextDuePenHint",
  "health.form.firstDoseRoundNextDueWarning",
  "health.form.fmdNearClostridialOne",
  "health.form.fmdNearClostridialPen",
  "health.form.fmdNearClostridialPenOne",
  "health.log.nextDueAuthority.finisherEt",
  "health.log.nextDueAuthority.growerEt",
  "health.log.nextDueAuthority.kidEarlyEt",
];
const CHANGED: readonly MessageKey[] = [
  "taskGen.young_stock_booster_round",
  "health.vaxGuide.reason.spacing",
  "health.form.nextDueShortWarning",
  "health.form.nextDueShortWarningOne",
  "health.vaxGuide.step3",
];
// The one timing sentence (plan REQ-21): docs/field-workflows.md and
// docs/domain.md repeat the English word for word (backend
// tests/test_dated_repeats_rules.py), and both booster warnings carry it in
// English and in Telugu.
const TIMING_EN =
  "The booster and repeat round of that date's month lists the animal (the next month's round if the date is after the 8th), never sooner than two weeks after the dose.";
const TIMING_TE =
  "ఆ తేదీ ఉన్న నెల బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్ ఈ మేకను లిస్టులో చూపిస్తుంది (తేదీ 8వ తారీఖు తర్వాత అయితే వచ్చే నెల రౌండ్), కానీ డోసు పడిన రెండు వారాల లోపు ఎప్పుడూ చూపించదు.";
const ALL = [...NEW_TITLES, ...NEW_EXTRA, ...CHANGED];
const ROWS = new Map(reviewSections().flatMap((section) => section.rows).map((row) => [row.key, row]));

describe("the dated-repeats-and-young-stock-guards rows of the packet", () => {
  it("lists the new strings outside the duty titles before te-fu-03's tail, once each", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of NEW_EXTRA) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
  });

  it("shows each one once, with its own Telugu", () => {
    for (const key of ALL) {
      const row = ROWS.get(key);
      expect(row, key).toBeDefined();
      expect(row!.te, key).toBeTruthy();
      expect(row!.te, key).not.toBe(EN[key]);
    }
  });

  it("flags each as new or changed here, with its watch word still in the Telugu", () => {
    for (const key of ALL) {
      const marker = CHANGED.includes(key)
        ? "Changed in dated-repeats-and-young-stock-guards"
        : "New in dated-repeats-and-young-stock-guards";
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(marker));
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("gives both booster warnings the one timing sentence in English and Telugu", () => {
    for (const key of [
      "health.form.nextDueShortWarning",
      "health.form.nextDueShortWarningOne",
    ] as const) {
      expect(EN[key], key).toContain(TIMING_EN);
      expect(TE[key], key).toContain(TIMING_TE);
      expect(EN[key], key).not.toContain("from a week before that date");
    }
    // The round's name in the sentence is its duty title's.
    expect(TE["taskGen.young_stock_booster_round"]).toContain("బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్");
    expect(EN["taskGen.young_stock_booster_round"]).toContain("Booster and repeat round");
  });

  it("keeps the Telugu's numbers and placeholders the English states", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    const numbers = (text: string) =>
      [...text.replace(/\{\w+\}/g, "").matchAll(/\d+(?:\.\d+)?/g)].map((m) => m[0]).sort();
    // hfu-16's Telugu says the one day in words ('ఒక్క రోజుకే'); its other
    // numbers (the 8th) are checked.
    const inWords: Partial<Record<MessageKey, readonly string[]>> = {
      "health.form.nextDueShortWarningOne": ["1"],
    };
    for (const key of ALL) {
      expect(placeholders(TE[key]!), key).toEqual(placeholders(EN[key]));
      const spelled = inWords[key] ?? [];
      expect(numbers(TE[key]!), key).toEqual(
        numbers(EN[key]).filter((number) => !spelled.includes(number)),
      );
    }
  });
});
