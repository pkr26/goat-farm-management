/**
 * medicine-register: the record route's and the product list's refusals
 * (backend services/medicines.py) read in the worker's language: a banned
 * drug, a hold typed before the medicine's rule without the vet's authority,
 * unanswered medicine marks, a composition naming an unticked ingredient,
 * alternatives not yet answered, a duplicate product, the dose day, the
 * omissions and an 'already given' tick on a drug that is not banned. A reason whose parameters cannot fill the sentence falls back
 * to the server's words, never to a sentence with a hole.
 */

import { describe, expect, it } from "vitest";

import { formatDate } from "@/lib/format";
import { translate } from "@/lib/i18n";

import { mapServerError } from "./server-error-phrases";

const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const te = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const PROHIBITED =
  "Banned for food animals (FSSAI): chloramphenicol. Do not give it; if it was already given, " +
  "record it with prohibited_already_given";
const BELOW_RULE =
  "The meat withdrawal date is before the medicine's rule (2027-01-19): a shorter withdrawal " +
  "needs the vet's authority (withdrawal_authority)";
const CAUTION =
  "Medicine cautions for: B1-01 (ALBENDAZOLE_FEMALE). Leave the medicine out for these animals, " +
  "leave them out of the record, or confirm each one (medicine_cautions_acknowledged)";
const ALTERNATIVES =
  "The product names alternatives (albendazole or closantel): say which was given (alternatives_given)";

describe("the medicine refusals (medicine-register)", () => {
  it("names a banned drug in the worker's words, in English and Telugu", () => {
    const context = { reason: "PROHIBITED_MEDICINE", params: { substances: ["chloramphenicol", "colistin"] } };
    expect(mapServerError(en, PROHIBITED, 422, "VALIDATION_ERROR", context)).toBe(
      en("serverErrors.prohibitedMedicine", {
        names: `${en("medicine.substance.chloramphenicol")}, ${en("medicine.substance.colistin")}`,
      }),
    );
    expect(mapServerError(te, PROHIBITED, 422, "VALIDATION_ERROR", context)).toBe(
      te("serverErrors.prohibitedMedicine", {
        names: `${te("medicine.substance.chloramphenicol")}, ${te("medicine.substance.colistin")}`,
      }),
    );
  });

  it("gives the rule's date of a hold typed too short", () => {
    const context = { reason: "WITHDRAWAL_BELOW_RULE", params: { until: "2027-01-19" } };
    expect(mapServerError(en, BELOW_RULE, 422, "VALIDATION_ERROR", context)).toBe(
      en("serverErrors.withdrawalBelowRule", { until: formatDate("2027-01-19") }),
    );
  });

  it("names the marked goats, with the count past the listed ones", () => {
    expect(
      mapServerError(en, CAUTION, 409, "LIFECYCLE_CONFLICT", {
        reason: "MEDICINE_CAUTION",
        params: { tags: ["B1-01", "B1-02"], kinds: ["ALBENDAZOLE_FEMALE", "ALBENDAZOLE_FEMALE"], more: 3 },
      }),
    ).toBe(en("serverErrors.medicineCaution", { animals: "B1-01, B1-02 +3" }));
    expect(
      mapServerError(te, CAUTION, 409, "LIFECYCLE_CONFLICT", {
        reason: "MEDICINE_CAUTION",
        params: { tags: ["B1-01"], kinds: ["ALBENDAZOLE_FEMALE"], more: 0 },
      }),
    ).toBe(te("serverErrors.medicineCaution", { animals: "B1-01" }));
  });

  it("names the unticked ingredient and the alternatives to choose from", () => {
    expect(
      mapServerError(en, "x", 422, "VALIDATION_ERROR", {
        reason: "MEDICINE_CONTENTS_MISMATCH",
        params: { substances: ["closantel"] },
      }),
    ).toBe(en("serverErrors.medicineContentsMismatch", { names: en("medicine.substance.closantel") }));
    expect(
      mapServerError(en, ALTERNATIVES, 422, "VALIDATION_ERROR", {
        reason: "MEDICINE_ALTERNATIVES",
        params: { groups: ["albendazole,closantel"] },
      }),
    ).toBe(
      en("serverErrors.medicineAlternatives", {
        groups: `${en("medicine.substance.albendazole")} / ${en("medicine.substance.closantel")}`,
      }),
    );
  });

  it("falls back to the server's words when the parameters cannot fill the sentence", () => {
    expect(
      mapServerError(en, PROHIBITED, 422, "VALIDATION_ERROR", { reason: "PROHIBITED_MEDICINE", params: {} }),
    ).not.toContain("{names}");
    expect(
      mapServerError(en, BELOW_RULE, 422, "VALIDATION_ERROR", {
        reason: "WITHDRAWAL_BELOW_RULE",
        params: { until: "not a date" },
      }),
    ).not.toContain("{until}");
  });

  it("maps the product list's and the record route's details byte-exact", () => {
    expect(
      mapServerError(en, "An active medicine with this name is already on the farm's list", 409, "CONFLICT"),
    ).toBe(en("serverErrors.medicineDuplicate"));
    expect(
      mapServerError(
        te,
        "dosed_on must be after the record's date and at most 30 days after it",
        422,
        "VALIDATION_ERROR",
      ),
    ).toBe(te("serverErrors.dosedOnRange"));
    expect(
      mapServerError(
        en,
        "omitted_products must name animals and medicines of this record, and leave each animal at least one medicine (leave an animal that got none out of the record)",
        422,
        "VALIDATION_ERROR",
      ),
    ).toBe(en("serverErrors.omission"));
    expect(
      mapServerError(
        te,
        "prohibited_already_given applies only to a record naming a drug banned for food animals",
        422,
        "VALIDATION_ERROR",
      ),
    ).toBe(te("serverErrors.prohibitedFlag"));
  });
});

// The record route's and the medicine check's refusals the repair added
// (backend services/medicines.py; byte-pinned there, and a backend test holds
// this map to them): what a programme record must give, the omissions it
// allows, and what a vaccination counts for.
const REPAIR_REFUSALS: readonly (readonly [string, Parameters<typeof translate>[1]])[] = [
  [
    "omitted_products does not apply to a vaccine record: record each vaccine on its own record, leaving out the animals that did not get it",
    "serverErrors.omissionVaccine",
  ],
  [
    "omitted_products must leave each animal a medicine that gives the record's programme (a dewormer on a deworming record, a coccidiostat on the anti-coccidial drench)",
    "serverErrors.omissionProgramme",
  ],
  [
    "A deworming record must give a dewormer, and none of the medicines it names is one: record any other medicine as a treatment or a vitamin",
    "serverErrors.programmeDewormer",
  ],
  [
    "A seller's dose recorded as deworming must be a dewormer: record any other medicine on the seller's card as a treatment dated the purchase day",
    "serverErrors.programmeSellerDose",
  ],
  [
    "The anti-coccidial drench must give a coccidiostat, and none of the medicines it names is one: record any other medicine as a treatment with no programme",
    "serverErrors.programmeCoccidiostat",
  ],
  [
    "no_medicine_given does not apply to a treatment filed under a programme or to a coccidiosis treatment: name the medicine, or leave it unnamed",
    "serverErrors.noMedicineProgramme",
  ],
  [
    "no_medicine_given applies only to a treatment that names no medicine and no withdrawal",
    "serverErrors.noMedicine",
  ],
  [
    "A vaccine record cannot be a dose of a treatment programme (the anti-coccidial drench): record the medicine as a treatment",
    "serverErrors.vaccineTreatmentProgramme",
  ],
  [
    "The vaccines chosen are not registered for every programme this record counts for: choose the vaccine for that disease, or correct the disease target",
    "serverErrors.vaccineProgrammeMismatch",
  ],
];

describe("the medicine register repair's refusals (M-F23)", () => {
  it("reads each in the worker's words, in English and Telugu", () => {
    for (const [detail, key] of REPAIR_REFUSALS) {
      expect(mapServerError(en, detail, 422, "VALIDATION_ERROR"), key).toBe(en(key));
      expect(mapServerError(te, detail, 422, "VALIDATION_ERROR"), key).toBe(te(key));
      expect(te(key), key).not.toBe(en(key));
    }
  });

  it("tells the crew where to clear the drench's programme, in both languages", () => {
    expect(en("serverErrors.programmeCoccidiostat")).toContain(en("health.form.templateLabel"));
    expect(en("serverErrors.programmeCoccidiostat")).toContain(en("health.form.advancedTitle"));
    expect(te("serverErrors.programmeCoccidiostat")).toContain(te("health.form.templateLabel"));
    expect(te("serverErrors.programmeCoccidiostat")).toContain(te("health.form.advancedTitle"));
  });

  it("falls back to the family sentence for a detail it does not know", () => {
    expect(mapServerError(en, "A deworming record must give something else", 422, "VALIDATION_ERROR")).toBe(
      en("serverErrors.validationRejected"),
    );
  });
});
