/**
 * medicine-fu-01 (pa-22, pa-27): the medicine helpers' new rules.
 *
 * - F01: the Bakrid caution words a drench, an antibiotic and any other
 *   medicine apart (an antibiotic is never swapped to shorten the hold), in
 *   both languages; a typed hold keeps its own sentence.
 * - F02: the tick-state cautions (a failed drug with the farm's next one,
 *   the non-pyrethroid sentence by the farm's drug, every organophosphate),
 *   imidocarb the same day as levamisole, tick fever in pregnancy, a drug
 *   that kills goats; the drugs each per-goat caution leaves out; every new
 *   substance, class and mark label in both languages.
 * - F05: each crew procedure's step count is one constant, and the catalog
 *   holds no step past it.
 * - F14: the write sends the prescription facts and the tick answer only
 *   while the ready check asks for them, the escape only while a needed fact
 *   is empty, and the stamps lapse (W) or keep (T) the answers as specified.
 */

import { describe, expect, it } from "vitest";

import type { MedicineCheckOut, PrescriptionAskOut, TickCheckAskOut } from "@/api/generated/models";
import en from "@/lib/i18n/en";
import { translate } from "@/lib/i18n";

import {
  ACARICIDE_PROCEDURE_STEPS,
  MEDICINE_PROCEDURE_STEPS,
  NO_MEDICINE_CHOICES,
  PROHIBITED_PROCEDURE_STEPS,
  SUBSTANCE_CLASSES,
  SUBSTANCE_CODES,
  TICK_RECHECK_PROCEDURE_STEPS,
  cautionSubstances,
  cautionText,
  classLabel,
  currentMedicineChoices,
  fromView,
  medicineRequestFields,
  prescriptionGaps,
  procedureSteps,
  stampMedicineChoices,
  substanceLabel,
  tickMarked,
  type MedicineChoices,
  type MedicineQuestion,
} from "./medicines";

const enT = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const teT = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);
const day = (iso: string) => `[${iso}]`;
const CATALOG = en as Readonly<Record<string, string>>;

describe("F01: the Bakrid caution by medicine", () => {
  const caution = (params: Record<string, string>) => ({
    kind: "BAKRID_WITHDRAWAL",
    animal_id: 7,
    params: { festival: "2027-05-17", ...params },
  });

  it("never advises a shorter hold on an antibiotic, and only for a drench", () => {
    const antibiotic = cautionText(enT, caution({ medicine: "ANTIBIOTIC" }), day);
    expect(antibiotic).toBe(enT("health.medicine.caution.bakridAntibiotic", { date: "[2027-05-17]" }));
    expect(antibiotic).toContain("never a reserve antibiotic");
    expect(antibiotic).not.toContain("shorter hold");
    const drench = cautionText(enT, caution({ medicine: "DRENCH" }), day);
    expect(drench).toBe(enT("health.medicine.caution.bakridDrench", { date: "[2027-05-17]" }));
    expect(drench).toContain("a drench with a shorter hold");
    for (const other of [caution({ medicine: "OTHER" }), caution({})]) {
      const neutral = cautionText(enT, other, day);
      expect(neutral).toBe(enT("health.medicine.caution.bakridWithdrawal", { date: "[2027-05-17]" }));
      expect(neutral).not.toContain("shorter hold");
    }
    expect(cautionText(enT, caution({ medicine: "ANTIBIOTIC", hold: "typed" }), day)).toBe(
      enT("health.medicine.caution.bakridTypedHold", { date: "[2027-05-17]" }),
    );
  });

  it("renders each variant in Telugu", () => {
    for (const [medicine, key] of [
      ["ANTIBIOTIC", "health.medicine.caution.bakridAntibiotic"],
      ["DRENCH", "health.medicine.caution.bakridDrench"],
      ["OTHER", "health.medicine.caution.bakridWithdrawal"],
    ] as const) {
      const text = cautionText(teT, caution({ medicine }), day);
      expect(text).toBe(teT(key, { date: "[2027-05-17]" }));
      expect(text).not.toBe(enT(key, { date: "[2027-05-17]" }));
      expect(text).toContain("[2027-05-17]");
    }
  });
});

describe("F02: the tick state, tick fever and goat-fatal cautions", () => {
  const failures = "deltamethrin:2027-02-08,amitraz:2027-03-01";

  it("names each failure and the farm's next drug", () => {
    const listed = `${enT("health.medicine.caution.tickFailure", {
      drug: enT("medicine.substance.deltamethrin"),
      date: "[2027-02-08]",
    })}, ${enT("health.medicine.caution.tickFailure", { drug: enT("medicine.substance.amitraz"), date: "[2027-03-01]" })}`;
    for (const [next, key] of [
      ["PYRETHROID", "health.medicine.caution.acaricideFailedPyrethroid"],
      ["AMITRAZ", "health.medicine.caution.acaricideFailed"],
      ["VET", "health.medicine.caution.acaricideFailedVet"],
    ] as const) {
      const text = cautionText(
        enT,
        { kind: "ACARICIDE_FAILED", animal_id: null, params: { substances: "deltamethrin", failures, next } },
        day,
      );
      expect(text).toBe(enT(key, { failures: listed }));
      expect(text).toContain("[2027-02-08]");
    }
  });

  it("words the non-pyrethroid caution by the farm's drug, and never says pyrethroids only once they failed", () => {
    const plain = cautionText(
      enT,
      { kind: "NON_PYRETHROID_ACARICIDE", animal_id: null, params: { substance: "amitraz" } },
      day,
    );
    expect(plain).toBe(enT("health.medicine.caution.nonPyrethroid", { drugs: enT("medicine.substance.amitraz") }));
    const amitrazState = cautionText(
      enT,
      {
        kind: "NON_PYRETHROID_ACARICIDE",
        animal_id: null,
        params: { substance: "fipronil", farm_drug: "AMITRAZ" },
      },
      day,
    );
    expect(amitrazState).toBe(
      enT("health.medicine.caution.nonPyrethroidAmitraz", { drugs: enT("medicine.substance.fipronil") }),
    );
    expect(amitrazState).not.toMatch(/pyrethroids only/i);
    const organophosphates = cautionText(
      enT,
      {
        kind: "ORGANOPHOSPHATE",
        animal_id: null,
        params: { substance: "chlorpyrifos", substances: "chlorpyrifos,diazinon" },
      },
      day,
    );
    expect(organophosphates).toBe(
      enT("health.medicine.caution.organophosphate", {
        drugs: `${enT("medicine.substance.chlorpyrifos")}, ${enT("medicine.substance.diazinon")}`,
      }),
    );
    expect(organophosphates).not.toMatch(/pyrethroids only/i);
  });

  it("words imidocarb the same day, tick fever in pregnancy and a goat-fatal drug", () => {
    expect(
      cautionText(
        enT,
        { kind: "IMIDOCARB_SAME_DAY", animal_id: 3, params: { with: "levamisole,chlorpyrifos", leave: "levamisole" } },
        day,
      ),
    ).toBe(
      enT("health.medicine.caution.imidocarbSameDay", {
        drugs: `${enT("medicine.substance.levamisole")}, ${enT("medicine.substance.chlorpyrifos")}`,
      }),
    );
    expect(
      cautionText(
        enT,
        { kind: "TICK_FEVER_PREGNANCY", animal_id: 3, params: { substance: "imidocarb", gestation_day: 80 } },
        day,
      ),
    ).toBe(enT("health.medicine.caution.tickFeverPregnancy", { day: "80", drug: enT("medicine.substance.imidocarb") }));
    expect(
      cautionText(enT, { kind: "GOAT_FATAL", animal_id: null, params: { substances: "tilmicosin" } }, day),
    ).toBe(enT("health.medicine.caution.goatFatal", { drugs: enT("medicine.substance.tilmicosin") }));
  });

  it("leaves out only the row's own partners of imidocarb, and the tick fever drug in pregnancy", () => {
    expect(cautionSubstances("IMIDOCARB_SAME_DAY", { with: "levamisole,chlorpyrifos", leave: "levamisole" })).toEqual([
      "levamisole",
    ]);
    expect(cautionSubstances("IMIDOCARB_SAME_DAY", { with: "levamisole" })).toEqual([]);
    expect(cautionSubstances("TICK_FEVER_PREGNANCY", { substance: "buparvaquone", gestation_day: 60 })).toEqual([
      "buparvaquone",
    ]);
    expect(cautionSubstances("GOAT_FATAL", { substances: "tilmicosin" })).toEqual([]);
    expect(cautionSubstances("ACARICIDE_FAILED", { substances: "deltamethrin" })).toEqual([]);
  });

  it("labels every substance, class and mark in both languages", () => {
    for (const code of SUBSTANCE_CODES) {
      expect(substanceLabel(enT, code), code).toBe(enT(`medicine.substance.${code}` as never));
      expect(CATALOG[`medicine.substance.${code}`], code).toBeTruthy();
      expect(teT(`medicine.substance.${code}` as never), code).not.toBe(enT(`medicine.substance.${code}` as never));
    }
    for (const cls of ["TICK_FEVER", "BETA_LACTAMASE_INHIBITOR", "PHENYLPYRAZOLE"]) {
      expect(classLabel(enT, cls)).toBe(enT(`medicine.class.${cls}` as never));
      expect(classLabel(teT, cls)).not.toBe(classLabel(enT, cls));
    }
    expect(SUBSTANCE_CLASSES.imidocarb).toEqual(["TICK_FEVER"]);
    expect(SUBSTANCE_CLASSES.diclofenac).toEqual(["PROHIBITED"]);
    for (const kind of ["ACARICIDE_FAILED", "IMIDOCARB_SAME_DAY", "TICK_FEVER_PREGNANCY", "GOAT_FATAL"]) {
      const key = `health.log.markKind.${kind}` as never;
      expect(CATALOG[key], kind).toBeTruthy();
      expect(teT(key)).not.toBe(enT(key));
    }
  });
});

describe("F05: one step count per procedure", () => {
  it("holds exactly the constant's steps for P2, P4, P5 and P8", () => {
    for (const [prefix, count] of [
      ["health.medicine.procedure", MEDICINE_PROCEDURE_STEPS],
      ["health.medicine.prohibited", PROHIBITED_PROCEDURE_STEPS],
      ["health.medicine.acaricide", ACARICIDE_PROCEDURE_STEPS],
      ["tickCheck.procedure", TICK_RECHECK_PROCEDURE_STEPS],
    ] as const) {
      expect(procedureSteps(enT, prefix, count)).toEqual(
        Array.from({ length: count }, (_, index) => CATALOG[`${prefix}.step${index + 1}`]),
      );
      expect(CATALOG[`${prefix}.step${count + 1}`], `${prefix}.step${count + 1}`).toBeUndefined();
      for (const step of procedureSteps(teT, prefix, count)) expect(Object.values(CATALOG)).not.toContain(step);
    }
    expect([MEDICINE_PROCEDURE_STEPS, ACARICIDE_PROCEDURE_STEPS, TICK_RECHECK_PROCEDURE_STEPS]).toEqual([13, 11, 5]);
    // The prescription block's hint is P2 step 2; the tick block's, P5 step 5.
    expect(CATALOG["health.medicine.procedure.step2"]).toContain("'Prescription number or date'");
    expect(CATALOG["health.medicine.acaricide.step5"]).toContain("Enter the counts on the pen's record");
  });
});

// ---------------------------------------------------------------------------
// F14: the request fields and the stamps
// ---------------------------------------------------------------------------
const TODAY = "2027-04-10";

function question(patch: Partial<MedicineQuestion> = {}): MedicineQuestion {
  return {
    type: "TREATMENT",
    scope: "bucket",
    recordDate: "",
    today: TODAY,
    productName: "",
    diseaseTarget: "",
    withdrawalUntil: "",
    sellerDose: false,
    templateName: "",
    treatmentProgrammeNames: [],
    animalIds: [11, 12, 13, 14, 15, 16],
    bucket: "FOUNDATION",
    purchaseBatchId: null,
    vetName: "Dr Rao",
    ...patch,
  };
}

function choices(patch: Partial<MedicineChoices> = {}): MedicineChoices {
  return { ...NO_MEDICINE_CHOICES, ...patch };
}

/** A setter as the record form runs it (page.tsx changeMedicine). */
function set(
  stored: MedicineChoices,
  q: MedicineQuestion,
  patch: (view: MedicineChoices) => Partial<MedicineChoices>,
): MedicineChoices {
  const view = currentMedicineChoices(stored, q, null);
  const next = { ...view, ...patch(view) };
  return stampMedicineChoices(fromView(stored, view, next, q), view, q, null);
}

const RX: PrescriptionAskOut = { substances: ["oxytetracycline"], reserve: [], category: "D", culture_only: false };
const RESERVE: PrescriptionAskOut = {
  substances: ["enrofloxacin"],
  reserve: ["enrofloxacin"],
  category: "B",
  culture_only: false,
};
const TICK: TickCheckAskOut = {
  asked: true,
  reason: "ASK",
  treated_on: TODAY,
  recheck_from: "2027-04-15",
  recheck_to: "2027-04-17",
  substances: ["deltamethrin"],
  classes: ["PYRETHROID"],
  count_goats: 5,
  max_ticks: 999,
  min_ticks_before: 20,
  eligible_animal_ids: [11, 12, 13, 14, 15, 16],
  ineligible: [],
};
const ready = (patch: Partial<MedicineCheckOut>): Pick<MedicineCheckOut, "prescription" | "tick_check"> => ({
  prescription: null,
  tick_check: null,
  ...patch,
});

describe("F14: the facts are sent only while the ready check asks", () => {
  it("sends the prescription's reference and the justification only while asked, and never to the check", () => {
    const q = question({ productName: "Oxytetracycline LA", scope: "animal", animalIds: [11] });
    const stored = set(choices(), q, () => ({ prescriptionRef: "Rx 7" }));
    const current = currentMedicineChoices(stored, q, null);
    expect(medicineRequestFields(q, current, "check", ready({ prescription: RX }))).not.toHaveProperty(
      "prescription_ref",
    );
    expect(medicineRequestFields(q, current, "write", ready({ prescription: RX }))).toMatchObject({
      prescription_ref: "Rx 7",
    });
    // The same reference after a switch to fenbendazole: the check asks for no
    // paperwork, so none is sent.
    const fen = question({ productName: "Fenbendazole", scope: "animal", animalIds: [11] });
    const afterSwitch = currentMedicineChoices(stored, fen, null);
    expect(medicineRequestFields(fen, afterSwitch, "write", ready({}))).not.toHaveProperty("prescription_ref");
    // A failed or loading check (no ready answer) sends none either.
    expect(medicineRequestFields(q, current, "write", null)).not.toHaveProperty("prescription_ref");
    // A reserve antibiotic's justification: only a whole pair, only while asked.
    const reserve = set(stored, q, () => ({ justificationKind: "VET_REASON", justification: "  No response  " }));
    const withReserve = medicineRequestFields(q, currentMedicineChoices(reserve, q, null), "write", ready({ prescription: RESERVE }));
    expect(withReserve).toMatchObject({ reserve_justification_kind: "VET_REASON", reserve_justification: "No response" });
    const halfPair = set(stored, q, () => ({ justificationKind: "CULTURE", justification: " " }));
    expect(
      medicineRequestFields(q, currentMedicineChoices(halfPair, q, null), "write", ready({ prescription: RESERVE })),
    ).not.toHaveProperty("reserve_justification_kind");
    expect(
      medicineRequestFields(q, currentMedicineChoices(reserve, q, null), "write", ready({ prescription: RX })),
    ).not.toHaveProperty("reserve_justification_kind");
    // Only a culture result where only one will do.
    expect(
      medicineRequestFields(
        q,
        currentMedicineChoices(reserve, q, null),
        "write",
        ready({ prescription: { ...RESERVE, culture_only: true, culture_reason: "BAKRID_LOT" } }),
      ),
    ).not.toHaveProperty("reserve_justification_kind");
  });

  it("sends the escape only while a needed fact is empty, and lets it lapse with the medicines (stamp W)", () => {
    const q = question({ productName: "Oxytetracycline LA", scope: "animal", animalIds: [11], vetName: "" });
    const escaped = set(choices(), q, () => ({ prescriptionMissing: true }));
    expect(escaped.prescriptionMissingFor).not.toBe("");
    const current = currentMedicineChoices(escaped, q, null);
    expect(medicineRequestFields(q, current, "write", ready({ prescription: RX }))).toMatchObject({
      prescription_missing: true,
    });
    expect(prescriptionGaps(RX, current, "")).toBe(true);
    // Every fact given: the escape is not sent (the server would refuse it).
    const complete = question({ productName: "Oxytetracycline LA", scope: "animal", animalIds: [11] });
    const withRef = set(escaped, complete, () => ({ prescriptionRef: "Rx 8" }));
    expect(
      medicineRequestFields(complete, currentMedicineChoices(withRef, complete, null), "write", ready({ prescription: RX })),
    ).not.toHaveProperty("prescription_missing");
    // A banned drug already given is MISSING by itself: no escape sent.
    const banned = set(escaped, q, () => ({ prohibitedGiven: true }));
    expect(
      medicineRequestFields(q, currentMedicineChoices(banned, q, null), "write", ready({ prescription: RX })),
    ).not.toHaveProperty("prescription_missing");
    // Another medicine: the stamp lapses, and the stale escape is never sent.
    const other = question({ productName: "Tylosin", scope: "animal", animalIds: [11], vetName: "" });
    const lapsed = currentMedicineChoices(escaped, other, null);
    expect(lapsed.prescriptionMissing).toBe(false);
    expect(
      medicineRequestFields(other, lapsed, "write", ready({ prescription: { ...RX, substances: ["tylosin"] } })),
    ).not.toHaveProperty("prescription_missing");
  });

  it("keeps the tick answer across a goat left out, dropping only her row (stamp T)", () => {
    const q = question({ productName: "Deltamethrin" });
    const rows = [11, 12, 13, 14, 15].map((animalId, index) => ({ animalId, ticks: String(30 + index) }));
    const answered = set(choices(), q, () => ({ tickAnswer: "COUNTED", tickRows: rows }));
    const write = medicineRequestFields(q, currentMedicineChoices(answered, q, null), "write", ready({ tick_check: TICK }));
    expect(write.tick_check).toEqual({
      answer: "COUNTED",
      marked: rows.map((row) => ({ animal_id: row.animalId, ticks: Number(row.ticks) })),
    });
    expect(medicineRequestFields(q, currentMedicineChoices(answered, q, null), "check", ready({ tick_check: TICK }))).not.toHaveProperty(
      "tick_check",
    );
    // Goat 13 left out of the record: the answer stands, only her row goes.
    const leftOut = set(answered, q, () => ({ leftOut: [13] }));
    const view = currentMedicineChoices(leftOut, q, null);
    expect(view.tickAnswer).toBe("COUNTED");
    expect(view.tickRows.map((row) => row.animalId)).toEqual([11, 12, 14, 15]);
    const four = { ...TICK, count_goats: 5, eligible_animal_ids: [11, 12, 14, 15, 16] };
    expect(tickMarked(view.tickRows, four)).toHaveLength(4);
    // Another product: the treatment changed, so the answer lapses.
    const otherProduct = question({ productName: "Amitraz" });
    const lapsed = currentMedicineChoices(answered, otherProduct, null);
    expect(lapsed.tickAnswer).toBe("");
    expect(lapsed.tickRows).toEqual([]);
    expect(medicineRequestFields(otherProduct, lapsed, "write", ready({ tick_check: TICK }))).not.toHaveProperty("tick_check");
    // Another pen: lapses too.
    expect(currentMedicineChoices(answered, question({ productName: "Deltamethrin", bucket: "BREEDING" }), null).tickAnswer).toBe("");
  });

  it("sends the other answers with no goats, and nothing while the check does not ask", () => {
    const q = question({ productName: "Deltamethrin" });
    for (const answer of ["NO_TICKS", "TEST_DIP", "NOT_COUNTED"] as const) {
      const stored = set(choices(), q, () => ({
        tickAnswer: answer,
        tickRows: [{ animalId: 11, ticks: "40" }],
      }));
      const write = medicineRequestFields(q, currentMedicineChoices(stored, q, null), "write", ready({ tick_check: TICK }));
      expect(write.tick_check).toEqual({ answer, marked: [] });
    }
    const stored = set(choices(), q, () => ({ tickAnswer: "COUNTED" }));
    for (const reason of ["LATE", "SAME_TREATMENT", "SPOT_ONLY_PEN"] as const) {
      expect(
        medicineRequestFields(
          q,
          currentMedicineChoices(stored, q, null),
          "write",
          ready({ tick_check: { ...TICK, asked: false, reason } }),
        ),
      ).not.toHaveProperty("tick_check");
    }
    // A single goat's record never asks.
    const single = question({ productName: "Deltamethrin", scope: "animal", animalIds: [11] });
    expect(
      medicineRequestFields(single, currentMedicineChoices(stored, single, null), "write", ready({ tick_check: TICK })),
    ).not.toHaveProperty("tick_check");
  });

  it("counts only eligible goats, each once, with a count from 1 to the check's largest", () => {
    const rows = [
      { animalId: 11, ticks: "12" },
      { animalId: 11, ticks: "15" },
      { animalId: 99, ticks: "20" },
      { animalId: 12, ticks: "0" },
      { animalId: 13, ticks: "1000" },
      { animalId: null, ticks: "8" },
      { animalId: 14, ticks: "7" },
    ];
    expect(tickMarked(rows, TICK)).toEqual([
      { animal_id: 11, ticks: 12 },
      { animal_id: 14, ticks: 7 },
    ]);
  });
});
