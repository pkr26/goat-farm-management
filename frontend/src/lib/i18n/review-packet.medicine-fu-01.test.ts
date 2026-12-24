/**
 * medicine-fu-01 (F12): the native-review packet carries every Telugu string
 * this cluster added, each once and flagged as new in medicine-fu-01, and
 * flags every string whose text it changed; the new strings keep the farm's
 * words (ticks గోమార్లు, gloves చేతి తొడుగులు, the pyrethroid spelling
 * పైరెథ్రాయిడ్). review-packet.test.ts checks that the committed markdown is
 * the fresh build; glossary.test.ts that no value uses పెన్ or the bare
 * insecticide word.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  MEDICINE_FU_01_CHANGED_KEYS,
  MEDICINE_FU_01_NEW_KEYS,
  NATIVE_REVIEW_FLAGS,
  reviewSections,
} from "./review-packet";
import te from "./te";

const EN = en as Readonly<Record<MessageKey, string>>;
const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const ROWS = reviewSections().flatMap((section) => section.rows.map((row) => row.key));

describe("medicine-fu-01's rows of the packet", () => {
  it("enters each new string once, in Telugu, flagged as new", () => {
    expect(MEDICINE_FU_01_NEW_KEYS.length).toBeGreaterThan(150);
    expect(new Set(MEDICINE_FU_01_NEW_KEYS).size).toBe(MEDICINE_FU_01_NEW_KEYS.length);
    for (const key of MEDICINE_FU_01_NEW_KEYS) {
      expect(ROWS.filter((row) => row === key), key).toHaveLength(1);
      expect(TE[key], key).toBeTruthy();
      expect(TE[key], key).not.toBe(EN[key]);
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("New in medicine-fu-01"),
      );
      expect(flags, key).toHaveLength(1);
    }
  });

  it("flags each string it changed", () => {
    for (const key of MEDICINE_FU_01_CHANGED_KEYS) {
      expect(ROWS, key).toContain(key);
      const flags = NATIVE_REVIEW_FLAGS.filter(
        (flag) => flag.key === key && flag.note.includes("Changed in medicine-fu-01"),
      );
      expect(flags, key).toHaveLength(1);
    }
    expect(MEDICINE_FU_01_CHANGED_KEYS).toEqual(
      expect.arrayContaining([
        "health.medicine.procedure.step10",
        "health.medicine.acaricide.step8",
        "health.medicine.caution.bakridWithdrawal",
        "taskGen.ectoparasite_check_round",
      ]),
    );
  });

  it("keeps the farm's words for ticks, gloves and pyrethroids", () => {
    const keys = [...MEDICINE_FU_01_NEW_KEYS, ...MEDICINE_FU_01_CHANGED_KEYS];
    const ticks = keys.filter((key) => /\bticks\b|\btick (recheck|drug|count|fever|question|treatment)/i.test(EN[key]));
    expect(ticks.length).toBeGreaterThan(30);
    for (const key of ticks) expect(TE[key], key).toMatch(/గోమార/u);
    const gloves = keys.filter((key) => /\bgloves\b/i.test(EN[key]));
    expect(gloves.length).toBeGreaterThanOrEqual(3);
    for (const key of gloves) expect(TE[key], key).toContain("చేతి తొడుగులు");
    for (const key of keys.filter((k) => /pyrethroid/i.test(EN[k]))) {
      expect(TE[key], key).toContain("పైరెథ్రాయిడ్");
    }
    for (const value of Object.values(TE)) expect(value).not.toMatch(/పైరిత్రా/u);
    // The prescription's own word, and the form labels the steps quote.
    expect(TE["health.medicine.procedure.step2"]).toContain("మందుల చీటీ (ప్రిస్క్రిప్షన్)");
    for (const label of ["health.form.vetLabel", "health.form.diseaseTargetLabel", "health.form.doseLabel"] as const) {
      expect(TE["health.medicine.procedure.step2"], label).toContain(`'${TE[label]}'`);
    }
    expect(TE["health.medicine.procedure.step2"]).toContain(`'${TE["health.medicine.prescriptionRef"]}'`);
    expect(TE["health.medicine.procedure.step3"]).toContain(`'${TE["health.medicine.prescriptionMissing"]}'`);
    expect(TE["health.medicine.prohibited.step3"]).toContain(`'${TE["health.medicine.prohibitedGiven"]}'`);
    expect(TE["health.medicine.acaricide.step4"]).toContain(`'${TE["health.medicine.tick.answer.TEST_DIP"]}'`);
    expect(TE["health.medicine.procedure.step10"]).toContain(`'${TE["health.medicine.authority"]}'`);
  });
});
