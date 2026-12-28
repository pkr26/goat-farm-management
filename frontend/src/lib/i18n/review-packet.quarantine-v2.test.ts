/**
 * quarantine-v2 round A (QV-F09 part): the native-review packet carries every
 * Telugu string round A added or changed (the protocol v2's step titles, the
 * goat lists and the vet's looks, the quarantine step review's rows, the
 * seller's card, the one-vaccine ET + TT record, the two deferral reasons and
 * their guide bullets, the new refusals), each once with today's Telugu and a
 * quarantine-v2 flag; the v1 duties it removed have no row left.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  CHANGED_QV2,
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  NEW_QV2,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const ROWS = reviewSections().flatMap((section) => section.rows);

/** The protocol v2's duty titles round A added. */
const NEW_DUTY_KEYS: readonly MessageKey[] = [
  "taskGen.quarantine_arrival_long_hot_journey",
  "taskGen.quarantine_dung_sample",
  "taskGen.quarantine_et_dose1",
  "taskGen.quarantine_dung_counts",
  "taskGen.quarantine_hs_vaccine",
  "taskGen.quarantine_et_booster",
  "taskGen.quarantine_vet_visit",
  "taskGen.quarantine_fmd_booster",
  "taskGen.quarantine_hs_booster",
  "taskGen.quarantine_fluke_drench",
  "taskGen.quarantine_redrench",
  "taskGen.quarantine_drench_catch_up",
  "taskGen.quarantine_catch_up_ppr",
  "taskGen.quarantine_catch_up_goat_pox",
  "taskGen.quarantine_catch_up_fmd",
  "taskGen.quarantine_catch_up_fmd_booster",
  "taskGen.quarantine_catch_up_et",
  "taskGen.quarantine_catch_up_et_booster",
  "taskGen.quarantine_catch_up_hs",
  "taskGen.quarantine_tt_follow_up",
  "taskGen.quarantine_et_follow_up",
  "taskGen.quarantine_not_drinking_vet",
  "taskGen.quarantine_unplanned_dose_vet",
  "taskGen.programme.et_booster",
  "taskGen.programme.fmd_booster",
];

/** Round A's strings outside the duty titles and the refusals. */
const NEW_EXTRA_KEYS: readonly MessageKey[] = [
  "health.review.notListedHeading",
  "health.review.notListedBelowAge",
  "health.review.notListedNotApplicable",
  "health.review.notListedBelowDrenchAge",
  "health.review.notListedFullDrench",
  "health.review.notListedBoosterNotDue",
  "health.review.notListedNoFirstDose",
  "health.review.notListedCourseComplete",
  "health.review.notListedOther",
  "health.review.drenchMarked",
  "health.review.drenchMarkedProduct",
  "health.review.boosterMarked",
  "health.review.drenchLater",
  "health.form.sellerCardSeen",
  "health.form.sellerHistoryOnly",
  "health.form.componentsPartialHint",
  "health.validation.componentsOne",
  "health.deferral.quarantineDrench",
  "health.deferral.quarantineDrenchDose",
  "health.deferral.quarantineDrenchListed",
  "health.deferral.quarantineDrenchOwed",
  "health.deferral.releasedToday",
  "health.vaxGuide.reason.quarantineDrench",
  "health.vaxGuide.reason.releasedToday",
];

const NEW_REFUSAL_KEYS: readonly MessageKey[] = [
  "serverErrors.sellerCardScope",
  "serverErrors.drenchLaterScope",
  "serverErrors.drenchLaterNotListed",
  "serverErrors.quarantinePenVaccine",
  "serverErrors.quarantineAdditionNearDrench",
];

/** The strings round A rewrote. */
const CHANGED_KEYS: readonly MessageKey[] = [
  "taskGen.quarantine_arrival_inspection",
  "taskGen.quarantine_rest",
  "taskGen.quarantine_deworm",
  "taskGen.quarantine_ppr_vaccine",
  "taskGen.quarantine_goat_pox_vaccine",
  "taskGen.quarantine_fmd_vaccine",
  "purchases.dialog.createAnimalsHint",
  "health.form.givenBeforePurchaseHint",
  "health.vaxGuide.reason.notFit",
  "health.vaxGuide.step4",
  "health.vaxGuide.step5Live",
  "health.vaxGuide.step6",
  "health.vaxGuide.step8",
  "serverErrors.beforePurchaseNotBought",
];

describe("quarantine-v2 round A's rows of the Telugu review packet", () => {
  it("gives each new string one row with today's Telugu and a live quarantine-v2 flag", () => {
    for (const key of [...NEW_DUTY_KEYS, ...NEW_EXTRA_KEYS, ...NEW_REFUSAL_KEYS]) {
      const rows = ROWS.filter((row) => row.key === key);
      expect(rows, key).toHaveLength(1);
      expect(rows[0]!.te, key).toBe(TE[key]);
      expect(rows[0]!.te, key).not.toBe(EN[key]);
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(NEW_QV2));
      expect(flags.length, key).toBeGreaterThan(0);
      for (const flag of flags) {
        if (flag.watch !== undefined) expect(TE[key], key).toContain(flag.watch);
      }
    }
  });

  it("flags every rewritten string as changed by quarantine-v2", () => {
    for (const key of CHANGED_KEYS) {
      expect(ROWS.filter((row) => row.key === key), key).toHaveLength(1);
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes(CHANGED_QV2),
      );
      expect(flags.length, key).toBeGreaterThan(0);
    }
  });

  it("puts the extra keys before te-fu-03's tail and the refusals in their section", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    for (const key of NEW_EXTRA_KEYS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of NEW_REFUSAL_KEYS) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((refusal) => refusal === key), key).toHaveLength(1);
    }
  });

  it("leaves no row or flag for the v1 duties the protocol v2 removed", () => {
    for (const key of [
      "taskGen.quarantine_fecal_exam",
      "taskGen.quarantine_et_tetanus_vaccine",
      "taskGen.quarantine_prerelease_review",
    ]) {
      expect(Object.hasOwn(EN, key), key).toBe(false);
      expect(Object.hasOwn(TE, key), key).toBe(false);
      expect(ROWS.some((row) => row.key === key), key).toBe(false);
      expect(NATIVE_REVIEW_FLAGS.some((flag) => flag.key === key), key).toBe(false);
    }
  });
});
