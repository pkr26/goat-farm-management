/**
 * medicine-register, verification round 1 repair: the record form's medicine
 * answers stay bound to the question each one answered (repair I23), the
 * dose-day question has one owner (I24), and the client's mirrors of the
 * programme rules read as the server's (I17, I18, I28; the backend's
 * tests/test_medicine_register_repair.py runs the reference on the two case
 * tables below, so both sides answer them alike).
 */

import { describe, expect, it } from "vitest";

import type { MedicineCheckOut } from "@/api/generated/models";
import { translate } from "@/lib/i18n";

import {
  ANTI_COCCIDIAL_PROGRAMME,
  NO_MEDICINE_CHOICES,
  NO_REMEMBERED_CHECK,
  classesOf,
  coccidiosisTarget,
  committedMedicineChoices,
  currentMedicineChoices,
  cautionText,
  doseDayState,
  fromView,
  isLinkedBatchDuty,
  isTreatmentProgramme,
  medicineRequestFields,
  medicineRuleKey,
  noMedicineOffered,
  normalizeProgrammeName,
  omissionsAllowed,
  programmeClassesFor,
  programmeGiverIds,
  rememberCheck,
  rememberedFor,
  stampMedicineChoices,
  writtenAnimalIds,
  type MedicineChoices,
  type MedicineQuestion,
} from "./medicines";

const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);

/** The coccidiosis words (medicine_reference.coccidiosis_target). */
const COCCIDIOSIS_CASES: readonly (readonly [string, boolean])[] = [
  ["Coccidiosis", true],
  ["2coccidiosis", true],
  ["anti-coccidial", true],
  ["anticoccidial", true],
  ["Anticoccidial drench", true],
  ["Coccidosis", true],
  ["Coccidia check", true],
  ["Eimeria", true],
  ["కాక్సిడియోసిస్", true],
  ["Streptococcal abscess", false],
  ["Staphylococci", false],
  ["Hoof trim", false],
];

/** A treatment's schedule name read as the drench (services/health._normalize). */
const PROGRAMME_NAME_CASES: readonly (readonly [string, boolean])[] = [
  ["anti-coccidial drench", true],
  ["Anti-Coccidial Drench", true],
  ["Anti-coccidial  drench", true],
  ["Anticoccidial drench", false],
];

const TODAY = "2027-04-10";

function question(patch: Partial<MedicineQuestion> = {}): MedicineQuestion {
  return {
    type: "DEWORMING",
    scope: "bucket",
    recordDate: "",
    today: TODAY,
    productName: "",
    diseaseTarget: "",
    withdrawalUntil: "",
    sellerDose: false,
    templateName: "",
    treatmentProgrammeNames: [],
    animalIds: [11, 12, 13],
    ...patch,
  };
}

function choices(patch: Partial<MedicineChoices> = {}): MedicineChoices {
  return { ...NO_MEDICINE_CHOICES, ...patch };
}

/** A setter as the record form runs it: the panel's next answers merged back
 *  and stamped (page.tsx changeMedicine). */
function set(
  stored: MedicineChoices,
  q: MedicineQuestion,
  ruleKey: string | null,
  patch: (view: MedicineChoices) => Partial<MedicineChoices>,
): MedicineChoices {
  const view = currentMedicineChoices(stored, q, ruleKey);
  const next = { ...view, ...patch(view) };
  return stampMedicineChoices(fromView(stored, view, next, q), view, q, ruleKey);
}

describe("the programme mirrors", () => {
  it("reads coccidiosis in any spelling, the genus and the Telugu word, never streptococcal", () => {
    for (const [text, expected] of COCCIDIOSIS_CASES) {
      expect(coccidiosisTarget(text), text).toBe(expected);
    }
    expect(coccidiosisTarget("")).toBe(false);
    expect(coccidiosisTarget(null)).toBe(false);
  });

  it("normalises a programme name as the dose readers do", () => {
    for (const [name, expected] of PROGRAMME_NAME_CASES) {
      expect(normalizeProgrammeName(name) === normalizeProgrammeName(ANTI_COCCIDIAL_PROGRAMME), name).toBe(
        expected,
      );
    }
    expect(isTreatmentProgramme("fluke  TREATMENT", ["Fluke treatment"])).toBe(true);
    expect(isTreatmentProgramme("Vet follow-up", ["Fluke treatment"])).toBe(false);
    expect(isTreatmentProgramme("", [])).toBe(false);
  });

  it("gives a deworming record the drench groups and the drench a coccidiostat", () => {
    expect(programmeClassesFor("DEWORMING", "")).toEqual([
      "BENZIMIDAZOLE",
      "IMIDAZOTHIAZOLE",
      "MACROCYCLIC_LACTONE",
      "SALICYLANILIDE",
    ]);
    expect(programmeClassesFor("TREATMENT", "anti-coccidial drench")).toEqual(["COCCIDIOSTAT"]);
    expect(programmeClassesFor("TREATMENT", "Vet follow-up")).toEqual([]);
    expect(programmeClassesFor("VITAMIN", ANTI_COCCIDIAL_PROGRAMME)).toEqual([]);
    expect(programmeClassesFor("VACCINE", ANTI_COCCIDIAL_PROGRAMME)).toEqual([]);
  });

  it("derives a product's classes from its substances, as the server does (verifier MF5)", () => {
    const fen = { id: 1, substances: ["fenbendazole"], classes: [] };
    const tonic = { id: 2, substances: [], classes: [] };
    const oxy = { id: 3, substances: ["oxytetracycline"], classes: [] };
    expect(classesOf(fen)).toEqual(["BENZIMIDAZOLE"]);
    const deworming = programmeClassesFor("DEWORMING", "");
    expect(programmeGiverIds([fen, tonic, oxy], deworming)).toEqual([1]);
    // No product of the classes: those the reference cannot read may give it.
    expect(programmeGiverIds([tonic, oxy], deworming)).toEqual([2]);
    expect(programmeGiverIds([oxy], deworming)).toEqual([]);
    // No programme: no giver rule.
    expect(programmeGiverIds([oxy], [])).toBeNull();
  });

  it("offers omissions on a pen's dosing record of two or more medicines only", () => {
    expect(omissionsAllowed({ scope: "bucket", type: "DEWORMING" }, 2)).toBe(true);
    expect(omissionsAllowed({ scope: "batch", type: "TREATMENT" }, 3)).toBe(true);
    expect(omissionsAllowed({ scope: "bucket", type: "VACCINE" }, 2)).toBe(false);
    expect(omissionsAllowed({ scope: "bucket", type: "FOOTBATH" }, 2)).toBe(false);
    expect(omissionsAllowed({ scope: "animal", type: "DEWORMING" }, 2)).toBe(false);
    expect(omissionsAllowed({ scope: "bucket", type: "DEWORMING" }, 1)).toBe(false);
  });

  it("calls only a linked purchase-batch duty a batch duty (M-F38)", () => {
    expect(isLinkedBatchDuty({ purchase_batch_id: 7 })).toBe(true);
    // A herd round and an animal's duty name no batch.
    expect(isLinkedBatchDuty({ purchase_batch_id: null })).toBe(false);
    expect(isLinkedBatchDuty({})).toBe(false);
    expect(isLinkedBatchDuty(undefined)).toBe(false);
  });
});

describe("'No medicine was given' (I19)", () => {
  const treatment = (patch: Partial<MedicineQuestion> = {}) =>
    question({ type: "TREATMENT", scope: "animal", animalIds: [3], ...patch });

  it("is offered only on a treatment naming nothing, under no programme and for no coccidiosis", () => {
    expect(noMedicineOffered(treatment(), choices())).toBe(true);
    expect(noMedicineOffered(treatment({ type: "VITAMIN" }), choices())).toBe(false);
    expect(noMedicineOffered(treatment(), choices({ productIds: [4] }))).toBe(false);
    expect(noMedicineOffered(treatment({ productName: "Oxytetracycline" }), choices())).toBe(false);
    expect(noMedicineOffered(treatment({ withdrawalUntil: "2027-05-01" }), choices())).toBe(false);
    expect(noMedicineOffered(treatment(), choices({ courseDays: "3" }))).toBe(false);
    expect(noMedicineOffered(treatment(), choices({ courseDays: "1" }))).toBe(true);
    for (const templateName of ["Anti-coccidial drench", "anti-coccidial drench", "Anticoccidial drench"]) {
      expect(noMedicineOffered(treatment({ templateName }), choices()), templateName).toBe(false);
    }
    expect(
      noMedicineOffered(treatment({ templateName: "fluke treatment", treatmentProgrammeNames: ["Fluke treatment"] }), choices()),
    ).toBe(false);
    for (const diseaseTarget of ["Coccidiosis", "Anticoccidial", "కాక్సిడియోసిస్"]) {
      expect(noMedicineOffered(treatment({ diseaseTarget }), choices()), diseaseTarget).toBe(false);
    }
    // A target naming a drug is the server's to refuse (NO_MEDICINE_DETAIL).
    expect(noMedicineOffered(treatment({ diseaseTarget: "Oxytetracycline" }), choices())).toBe(true);
  });

  it("lapses when it is no longer offered, and is committed cleared", () => {
    const q = treatment();
    const ticked = set(choices(), q, null, () => ({ noMedicine: true }));
    expect(currentMedicineChoices(ticked, q, null).noMedicine).toBe(true);
    const named = treatment({ productName: "Oxytetracycline LA" });
    expect(currentMedicineChoices(ticked, named, null).noMedicine).toBe(false);
    const committed = committedMedicineChoices(ticked, named, null);
    expect(committed.noMedicine).toBe(false);
    // Back to no name: shown unticked.
    expect(currentMedicineChoices(committed, q, null).noMedicine).toBe(false);
  });
});

describe("answers bound to their questions (I23)", () => {
  it("returns the stored object itself when nothing lapses, so the commit effect cannot loop", () => {
    const q = question({ productName: "Fenbendazole" });
    const stored = set(choices(), q, "K", () => ({ acknowledged: ["SALICYLANILIDE_REPEAT:11"] }));
    expect(committedMedicineChoices(stored, q, "K")).toBe(stored);
    expect(currentMedicineChoices(stored, q, "K")).toBe(stored);
    expect(committedMedicineChoices(NO_MEDICINE_CHOICES, q, null)).toBe(NO_MEDICINE_CHOICES);
  });

  it("lets the vet's authority stand only for the check body it answered", () => {
    const q = question({ scope: "animal", animalIds: [3], productName: "Oxytetracycline LA" });
    const body = { type: "TREATMENT", animal_ids: [3], product_name: "Oxytetracycline LA" };
    const key = medicineRuleKey(body);
    expect(key).toBe(medicineRuleKey({ product_name: "Oxytetracycline LA", animal_ids: [3], type: "TREATMENT" }));
    const stored = set(choices(), q, key, () => ({ authority: "Dr Rao, Rx 4" }));
    expect(currentMedicineChoices(stored, q, key).authority).toBe("Dr Rao, Rx 4");
    for (const changed of [
      { ...body, product_name: "Closantel" },
      { ...body, course_days: 5 },
      { ...body, dosed_on: TODAY },
      { ...body, withdrawal_until: "2027-05-01" },
    ]) {
      const other = medicineRuleKey(changed);
      expect(currentMedicineChoices(stored, q, other).authority, JSON.stringify(changed)).toBe("");
      expect(committedMedicineChoices(stored, q, other).authority).toBe("");
    }
    // The pre-view (no body key yet) keeps it.
    expect(currentMedicineChoices(stored, q, undefined).authority).toBe("Dr Rao, Rx 4");
  });

  it("lapses 'It was already given' with the record it answered: name, target, type, goats", () => {
    const q = question({ type: "TREATMENT", scope: "animal", animalIds: [3], productName: "Chloramphenicol" });
    const stored = set(choices(), q, null, () => ({ prohibitedGiven: true }));
    expect(currentMedicineChoices(stored, q, null).prohibitedGiven).toBe(true);
    for (const patch of [
      { productName: "Chloramphenicol 250" },
      { diseaseTarget: "Pneumonia" },
      { type: "EXAM" },
      { scope: "bucket" as const, animalIds: [11, 12] },
      { animalIds: [4] },
    ]) {
      expect(currentMedicineChoices(stored, { ...q, ...patch }, null).prohibitedGiven, JSON.stringify(patch)).toBe(
        false,
      );
    }
  });

  it("lapses an alternatives answer with its text and type, the dose day with its date", () => {
    const q = question({ productName: "Albendazole/Closantel oral + Ivermectin SC" });
    const answered = set(choices(), q, null, () => ({ alternatives: ["closantel"] }));
    expect(currentMedicineChoices(answered, q, null).alternatives).toEqual(["closantel"]);
    expect(currentMedicineChoices(answered, { ...q, productName: `${q.productName}.` }, null).alternatives).toEqual([]);
    expect(currentMedicineChoices(answered, { ...q, type: "VACCINE" }, null).alternatives).toEqual([]);
    const dated = question({ recordDate: "2027-04-07" });
    const onDate = set(choices(), dated, null, () => ({ doseDay: "record" }));
    const moved = { ...dated, recordDate: "2027-04-08" };
    const committed = committedMedicineChoices(onDate, moved, null);
    expect(committed.doseDay).toBe("");
    // Back to the first date: asked again, unanswered.
    expect(currentMedicineChoices(committed, dated, null).doseDay).toBe("");
  });

  it("lapses 'Given anyway' and the goats left out when the picks, the text or the date change", () => {
    const q = question({ productName: "" });
    const picked = set(choices(), q, null, () => ({ productIds: [1, 2] }));
    const acked = set(picked, q, null, () => ({
      acknowledged: ["SALICYLANILIDE_REPEAT:11"],
      leftOut: [12],
      leftOutMarks: { 12: ["closantel"] },
    }));
    expect(currentMedicineChoices(acked, q, null).acknowledged).toEqual(["SALICYLANILIDE_REPEAT:11"]);
    const unpicked = set(acked, q, null, () => ({ productIds: [1] }));
    expect(currentMedicineChoices(unpicked, q, null).acknowledged).toEqual([]);
    expect(currentMedicineChoices(unpicked, q, null).leftOut).toEqual([]);
    expect(currentMedicineChoices(acked, { ...q, recordDate: "2027-04-08" }, null).acknowledged).toEqual([]);
    // A deworming changed to a treatment reads the same medicines: kept.
    expect(currentMedicineChoices(acked, { ...q, type: "TREATMENT" }, null).acknowledged).toEqual([
      "SALICYLANILIDE_REPEAT:11",
    ]);
    expect(writtenAnimalIds(currentMedicineChoices(acked, q, null), q)).toEqual([11, 13]);
  });

  it("drops the picks of another kind, and holds the omissions back without erasing them (edge MF3)", () => {
    const q = question();
    const picked = set(choices(), q, null, () => ({ productIds: [1, 2] }));
    const omitted = set(picked, q, null, () => ({ omitted: { 11: [2] } }));
    expect(currentMedicineChoices(omitted, q, null).omitted).toEqual({ 11: [2] });
    const vaccine = question({ type: "VACCINE" });
    const view = currentMedicineChoices(omitted, vaccine, null);
    expect(view.productIds).toEqual([]);
    expect(view.omitted).toEqual({});
    // The kind change is committed for the picks, never for the omissions.
    const committed = committedMedicineChoices(omitted, vaccine, null);
    expect(committed.productIds).toEqual([]);
    expect(committed.omitted).toEqual({ 11: [2] });
    // Back on a deworming, picking the same medicines again brings it back.
    const repicked = set(committed, q, null, () => ({ productIds: [1, 2] }));
    expect(currentMedicineChoices(repicked, q, null).omitted).toEqual({ 11: [2] });
  });

  it("changes only the omission pairs the view shows (verifier MF7)", () => {
    const q = question();
    const stored = set(set(choices(), q, null, () => ({ productIds: [1, 2, 3] })), q, null, () => ({
      omitted: { 11: [2] },
    }));
    // One goat: no pair is shown, so a pick change there erases none.
    const oneGoat = question({ scope: "animal", animalIds: [11] });
    const unpicked = set(stored, oneGoat, null, () => ({ productIds: [1, 2] }));
    expect(unpicked.omitted).toEqual({ 11: [2] });
    expect(currentMedicineChoices(unpicked, q, null).omitted).toEqual({ 11: [2] });
    // Unpicking the left-out medicine holds the pair back; picking it again
    // shows it.
    const without = set(stored, q, null, () => ({ productIds: [1, 3] }));
    expect(currentMedicineChoices(without, q, null).omitted).toEqual({});
    expect(without.omitted).toEqual({ 11: [2] });
    const back = set(without, q, null, () => ({ productIds: [1, 3, 2] }));
    expect(currentMedicineChoices(back, q, null).omitted).toEqual({ 11: [2] });
  });

  it("holds the course back off the dosing types and brings it back unedited", () => {
    const q = question();
    const stored = set(choices(), q, null, () => ({ courseDays: "3" }));
    const vaccine = question({ type: "VACCINE" });
    expect(currentMedicineChoices(stored, vaccine, null).courseDays).toBe("");
    const acked = set(stored, vaccine, null, () => ({ acknowledged: ["BAKRID_WITHDRAWAL:11"] }));
    expect(acked.courseDays).toBe("3");
    expect(currentMedicineChoices(acked, q, null).courseDays).toBe("3");
  });

  it("builds the check's and the write's medicine fields alike, from the answers that apply", () => {
    const q = question({ recordDate: "2027-04-07", productName: "" });
    const stored = set(
      set(set(choices(), q, null, () => ({ productIds: [1, 2] })), q, null, () => ({
        omitted: { 11: [2] },
        doseDay: "today",
        courseDays: "2",
      })),
      q,
      null,
      () => ({ acknowledged: ["SALICYLANILIDE_REPEAT:13"], authority: "Dr Rao" }),
    );
    const view = currentMedicineChoices(stored, q, null);
    const check = medicineRequestFields(q, view, "check");
    const write = medicineRequestFields(q, view, "write");
    expect(check).toEqual({
      product_ids: [1, 2],
      course_days: 2,
      dosed_on: TODAY,
      omitted_products: [{ animal_id: 11, product_id: 2 }],
    });
    expect(write).toEqual({
      ...check,
      product_name: null,
      withdrawal_authority: "Dr Rao",
      medicine_cautions_acknowledged: [{ kind: "SALICYLANILIDE_REPEAT", animal_id: 13 }],
    });
    // A seller's dose and a banned drug already given take no dose day; an
    // exam takes none of these fields.
    expect(medicineRequestFields({ ...q, sellerDose: true }, view, "write")).not.toHaveProperty("dosed_on");
    expect(medicineRequestFields({ ...q, type: "EXAM" }, currentMedicineChoices(stored, { ...q, type: "EXAM" }, null), "write")).toEqual({});
    // 'Today' only within the lag of the record's date.
    const old = question({ recordDate: "2027-02-20" });
    expect(medicineRequestFields(old, { ...view, doseDay: "today" }, "check")).not.toHaveProperty("dosed_on");
  });

  it("remembers the last answer's groups and names for the question they answered", () => {
    const q = question({ productName: "Fenbendazole or Oxytetracycline" });
    const answer: MedicineCheckOut = { applies: true, alternatives: [["fenbendazole", "oxytetracycline"]], prohibited: [] };
    const remembered = rememberCheck(NO_REMEMBERED_CHECK, answer, q, choices());
    expect(rememberedFor(remembered, q, choices()).alternatives).toEqual([["fenbendazole", "oxytetracycline"]]);
    expect(rememberCheck(remembered, answer, q, choices())).toBe(remembered);
    expect(rememberedFor(remembered, { ...q, productName: "Fenbendazole" }, choices()).alternatives).toEqual([]);
    expect(rememberCheck(remembered, undefined, q, choices())).toBe(remembered);
  });
});

describe("the dose-day question's one owner (I24)", () => {
  const base = {
    type: "DEWORMING",
    recordDate: "2027-04-07",
    today: TODAY,
    exempt: false,
    choices: choices(),
    typedName: "Fenbendazole",
    typedDate: "",
    status: "loading" as const,
    check: undefined,
  };

  it("asks a likely record at once and waits for any record it may matter for", () => {
    expect(doseDayState(base)).toEqual({ asked: true, blocks: true, todayAllowed: true });
    expect(doseDayState({ ...base, choices: choices({ doseDay: "today" }) })).toMatchObject({
      asked: true,
      blocks: false,
    });
    // A vaccination naming its vaccine by text: waits, not asked yet.
    expect(doseDayState({ ...base, type: "VACCINE", typedName: "Raksha PPR" })).toMatchObject({
      asked: false,
      blocks: true,
    });
    // A picked vaccine is likely.
    expect(doseDayState({ ...base, type: "VACCINE", choices: choices({ productIds: [5] }) })).toMatchObject({
      asked: true,
      blocks: true,
    });
    expect(doseDayState({ ...base, type: "FOOTBATH", typedName: "" })).toMatchObject({ asked: false, blocks: false });
    expect(doseDayState({ ...base, type: "FOOTBATH", typedName: "Cypermethrin dip" })).toMatchObject({
      asked: false,
      blocks: true,
    });
    // Today's record is never asked.
    expect(doseDayState({ ...base, recordDate: "" })).toMatchObject({ asked: false, blocks: false });
  });

  it("follows the answered check, and after a failure asks a likely record or a named vaccine", () => {
    const answered = { ...base, status: "ready" as const };
    expect(doseDayState({ ...answered, check: { applies: true, dose_day_matters: false } })).toMatchObject({
      asked: false,
      blocks: false,
    });
    expect(doseDayState({ ...answered, check: { applies: true, dose_day_matters: true } })).toMatchObject({
      asked: true,
      blocks: true,
    });
    const failed = { ...base, status: "error" as const };
    expect(doseDayState(failed)).toMatchObject({ asked: true, blocks: true });
    expect(doseDayState({ ...failed, type: "VACCINE", typedName: "Oil HS vaccine" })).toMatchObject({ asked: true });
    expect(doseDayState({ ...failed, type: "VACCINE", typedName: "" })).toMatchObject({ asked: false, blocks: false });
    expect(doseDayState({ ...failed, choices: choices({ noMedicine: true }), type: "TREATMENT" })).toMatchObject({
      asked: false,
      blocks: false,
    });
  });

  it("is hidden, even answered, for a seller's dose or a banned drug already given", () => {
    expect(doseDayState({ ...base, exempt: true, choices: choices({ doseDay: "today" }) })).toEqual({
      asked: false,
      blocks: false,
      todayAllowed: true,
    });
  });

  it("offers 'Today' only within the lag of the record's date", () => {
    expect(doseDayState({ ...base, recordDate: "2027-03-01" }).todayAllowed).toBe(false);
    expect(doseDayState({ ...base, recordDate: "2027-03-11" }).todayAllowed).toBe(true);
  });
});

describe("the Bakrid caution of a typed hold (I20)", () => {
  it("says the date typed keeps him from the Bakrid sale", () => {
    const date = (iso: string) => `[${iso}]`;
    expect(
      cautionText(en, { kind: "BAKRID_WITHDRAWAL", animal_id: 11, params: { festival: "2027-05-17", hold: "typed" } }, date),
    ).toBe(en("health.medicine.caution.bakridTypedHold", { date: "[2027-05-17]" }));
    expect(
      cautionText(en, { kind: "BAKRID_WITHDRAWAL", animal_id: 11, params: { festival: "2027-05-17" } }, date),
    ).toBe(en("health.medicine.caution.bakridWithdrawal", { date: "[2027-05-17]" }));
  });
});
