/**
 * medicine-register: the native-review packet carries every Telugu string
 * the medicine register added (the record form's medicine panel and its
 * procedures, the Medicines page, the substance, class and rule names, the
 * log's medicine lines, the sale holds on the profile, the duty boards'
 * 'Record a treatment' link and the medicine refusals), each once, before
 * te-fu-03's tail, flagged as new in medicine-register; and it flags the
 * pen-set date hint the cluster changed. review-packet.test.ts checks the
 * whole committed file.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  MEDICINE_FU_01_NEW_KEYS,
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  QV2B_R4_NEW_KEYS,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const CATALOG = Object.keys(en) as MessageKey[];

/** The key families the medicine register owns outright. */
const FAMILIES = ["health.medicine.", "medicine.", "medicines.", "health.log.markKind."];
/** Its strings inside other families. */
const SINGLES: readonly MessageKey[] = [
  "animalDetail.statusDialog.saleHolds.step1",
  "animalDetail.statusDialog.saleHolds.step2",
  "animalDetail.statusDialog.saleHolds.step3",
  "animalDetail.statusDialog.saleHolds.step4",
  "animalDetail.statusDialog.withdrawalHold",
  "animalDetail.statusDialog.fmdBlemish",
  "animalDetail.statusDialog.saleHoldsTitle",
  // repair (round 6): the sale facts' checking and failed lines.
  "animalDetail.statusDialog.saleCheckLoading",
  "animalDetail.statusDialog.saleCheckFailed",
  "tasks.recordTreatment",
  "tasks.recordTreatmentHint",
  "worker.recordTreatment",
  "health.log.authority",
  "health.log.course",
  "health.log.dosedOn",
  "health.log.manure",
  "health.log.productsGiven",
  "health.log.productsLeftOut",
  "health.log.noMedicine",
  "health.log.marks",
  "doc.title.medicines",
];
const REFUSALS: readonly MessageKey[] = [
  "serverErrors.prohibitedMedicine",
  "serverErrors.withdrawalBelowRule",
  "serverErrors.medicineCaution",
  "serverErrors.medicineContentsMismatch",
  "serverErrors.medicineAlternatives",
  "serverErrors.medicineDuplicate",
  "serverErrors.dosedOnRange",
  "serverErrors.omission",
  "serverErrors.prohibitedFlag",
  // repair (round 1): the programme rule, the omissions and a vaccination's credit.
  "serverErrors.omissionVaccine",
  "serverErrors.omissionProgramme",
  "serverErrors.programmeDewormer",
  "serverErrors.programmeSellerDose",
  "serverErrors.programmeCoccidiostat",
  "serverErrors.noMedicineProgramme",
  "serverErrors.noMedicine",
  "serverErrors.vaccineTreatmentProgramme",
  "serverErrors.vaccineProgrammeMismatch",
  // repair (round 4): a strength the label's own figure contradicts.
  "serverErrors.strengthMismatch",
  // repair (round 5): a strength typed for a bolus, tablet or powder.
  "serverErrors.solidStrength",
];
// medicine-fu-01 added keys to these families; review-packet.medicine-fu-01.test.ts
// holds them to their own rows and flags. So did quarantine-v2 round B's repair 4
// (review-packet.quarantine-v2-b-repair4.test.ts).
const LATER = new Set<string>([...MEDICINE_FU_01_NEW_KEYS, ...QV2B_R4_NEW_KEYS]);
const OWN: readonly MessageKey[] = [
  ...CATALOG.filter((key) => FAMILIES.some((family) => key.startsWith(family)) && !LATER.has(key)),
  ...SINGLES,
];

describe("the medicine-register rows of the packet", () => {
  it("enters each of its strings once, before te-fu-03's tail", () => {
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    expect(OWN.length).toBeGreaterThan(200);
    for (const key of OWN) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of REFUSALS) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((refusal) => refusal === key), key).toHaveLength(1);
    }
  });

  it("has a Telugu string for each one, never the English left in place", () => {
    for (const key of [...OWN, ...REFUSALS]) {
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new in medicine-register, and the changed date hint as changed", () => {
    for (const key of [...OWN, ...REFUSALS]) {
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in medicine-register"),
      );
      expect(flags, key).toHaveLength(1);
    }
    const changed = NATIVE_REVIEW_FLAGS.filter(
      (flag) => flag.key === "health.form.useRecentDateHint" && flag.note.includes("Changed in medicine-register"),
    );
    expect(changed).toHaveLength(1);
    expect(TE["health.form.useRecentDateHint"]).toContain(changed[0]!.watch);
    // The withdrawal word follows the glossary in the changed hint.
    expect(TE["health.form.useRecentDateHint"]).toContain("మందు అవశేష కాలం");
  });
});
