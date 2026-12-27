/**
 * herd-vaccines-01-cadence (HV-F05): the native-review packet carries every
 * Telugu string the cluster added (step 5's seven bullets, steps 7 and 8, the
 * reminder, each programme note, the first rounds' titles and the round
 * panel's note line) once each, before te-fu-03's tail where they are extra
 * keys, flagged new with a watch word the Telugu still holds; the guide's
 * steps 2, 3, 5 and 6 and the May, PPR and goat pox titles are flagged
 * changed (step 8 as moved from step 6), never listed twice.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  CHANGED_HV01,
  NEW_HV01,
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;

const NOTES: readonly MessageKey[] = [
  "health.programmeNote.fmd",
  "health.programmeNote.ppr",
  "health.programmeNote.enterotoxaemia_et",
  "health.programmeNote.haemorrhagic_septicaemia_hs",
  "health.programmeNote.goat_pox",
  "health.programmeNote.black_quarter",
  "health.programmeNote.johne_s_disease",
  "health.programmeNote.anthrax",
  "health.programmeNote.ccpp",
  "health.programmeNote.tetanus_tt",
  "health.programmeNote.et_tt_pre_kidding",
  "health.programmeNote.deworming",
  "health.programmeNote.anti_coccidial_drench",
];
const NEW_EXTRA: readonly MessageKey[] = [
  "health.vaxGuide.step5Cold",
  "health.vaxGuide.step5Live",
  "health.vaxGuide.step5Needle",
  "health.vaxGuide.step5Site",
  "health.vaxGuide.step5Dose",
  "health.vaxGuide.step5Sharps",
  "health.vaxGuide.step5NeedleStick",
  "health.vaxGuide.step7",
  "health.vaxGuide.reminder",
  "tasks.skip.firstRoundHint",
  ...NOTES,
];
const NEW_ELSEWHERE: readonly MessageKey[] = [
  "taskGen.ppr_first_round",
  "taskGen.goat_pox_first_round",
  "health.round.programmeNote",
  // Verification round 1 (HV-R1-F3): the 'Not eligible' hint, in the herd
  // rounds' section (health.round.*).
  "health.round.exclusionKindNotEligibleHint",
];
const CHANGED: readonly MessageKey[] = [
  "health.vaxGuide.step2",
  "health.vaxGuide.step3",
  "health.vaxGuide.step5",
  "health.vaxGuide.step6",
  "health.vaxGuide.step8",
  "taskGen.et_hs_premonsoon_round",
  "taskGen.ppr_vaccination_round",
  "taskGen.goat_pox_round",
];
const ROWS = new Map(reviewSections().flatMap((section) => section.rows).map((row) => [row.key, row]));

describe("the herd-vaccines-01-cadence rows of the packet", () => {
  it("lists the new extra strings before te-fu-03's tail, once each, and re-lists no changed key", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of [...NEW_EXTRA, "health.vaxGuide.step8" as MessageKey]) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of ["health.vaxGuide.step2", "health.vaxGuide.step5", "health.vaxGuide.step6"] as const) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
    }
  });

  it("shows each one once, with its own Telugu", () => {
    for (const key of [...NEW_EXTRA, ...NEW_ELSEWHERE, ...CHANGED]) {
      const row = ROWS.get(key);
      expect(row, key).toBeDefined();
      expect(row!.te, key).toBeTruthy();
      expect(row!.te, key).not.toBe(EN[key]);
    }
  });

  it("flags each as new or changed here, with its watch word still in the Telugu", () => {
    for (const key of [...NEW_EXTRA, ...NEW_ELSEWHERE, ...CHANGED]) {
      const marker = CHANGED.includes(key) ? CHANGED_HV01 : NEW_HV01;
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(marker));
      expect(flags, key).toHaveLength(1);
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
    const moved = NATIVE_REVIEW_FLAGS.find(
      (flag) => flag.key === "health.vaxGuide.step8" && flag.note.includes(CHANGED_HV01),
    );
    expect(moved?.note).toContain("earlier step 6 (moved)");
  });

  it("says, in the first-round skip line's note, what a person's decision keeps (HV-R1-F3)", () => {
    const flag = NATIVE_REVIEW_FLAGS.find(
      (item) => item.key === "tasks.skip.firstRoundHint" && item.note.includes(NEW_HV01),
    );
    expect(flag?.note).toContain("'Not eligible' or 'No dose owed'");
    expect(flag?.note).toContain("verification round 1 repair");
    // Verification round 2: the line's remedies are the app's own (an open
    // first round, or the vet's dose on her own record), and the note names
    // the catalog words the new Telugu follows.
    expect(flag?.note).toContain("verification round 2 repair");
    expect(flag?.note).toContain("the vet's dose on her own record");
    expect(flag?.note).toContain("'తెరిచి ఉన్న'");
    expect(flag?.note).toContain("'ఆమె సొంత నమోదులో'");
    expect(TE["health.round.quarantineNote"]).toContain("ఇంకా తెరిచి ఉంటే");
    expect(TE["health.vaxGuide.step4Drench"]).toContain("ఆమె సొంత నమోదులో");
  });

  it("keeps the Telugu's numbers and placeholders the English states", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    const numbers = (text: string) =>
      [...text.replace(/\{\w+\}/g, "").matchAll(/\d+(?:\.\d+)?/g)].map((m) => m[0]).sort();
    for (const key of [...NEW_EXTRA, ...NEW_ELSEWHERE, ...CHANGED]) {
      expect(placeholders(TE[key]!), key).toEqual(placeholders(EN[key]));
      expect(numbers(TE[key]!), key).toEqual(numbers(EN[key]));
    }
  });
});
