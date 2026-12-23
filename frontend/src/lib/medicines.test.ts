/**
 * The medicine register's client helpers (medicine-register): the record
 * types that pick products and of which kind, the labels of the server's
 * codes (an unknown code shows as sent), each caution's sentence, and the
 * answers the write takes (omitted_products for the record's own animals and
 * products only, the exact {kind, animal_id} acknowledgements).
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";

import {
  NO_MEDICINE_CHOICES,
  SUBSTANCE_CODES,
  acknowledgements,
  cautionKey,
  cautionSubstances,
  cautionText,
  doseText,
  omittedPairs,
  productKindFor,
  ruleLabel,
  substanceLabel,
} from "./medicines";

const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const day = (iso: string) => `[${iso}]`;

describe("the medicine helpers", () => {
  it("picks medicines on a dosing record and vaccines on a vaccination, nothing on an exam", () => {
    expect(["TREATMENT", "DEWORMING", "VITAMIN"].map(productKindFor)).toEqual(["MEDICINE", "MEDICINE", "MEDICINE"]);
    expect(productKindFor("VACCINE")).toBe("VACCINE");
    expect(productKindFor("EXAM")).toBeNull();
    expect(productKindFor("FOOTBATH")).toBeNull();
  });

  it("labels every reference code and shows an unknown one as sent", () => {
    for (const code of SUBSTANCE_CODES) {
      expect(substanceLabel(en, code), code).toBe(en(`medicine.substance.${code}` as never));
    }
    expect(substanceLabel(en, "newdrug")).toBe("newdrug");
    expect(ruleLabel(en, "OFF_LABEL")).toBe(en("medicine.rule.OFF_LABEL"));
    expect(ruleLabel(en, "SOMETHING")).toBe("");
  });

  it("writes each caution's sentence and names the drugs a caution is about", () => {
    expect(cautionText(en, { kind: "SALICYLANILIDE_REPEAT", animal_id: 1, params: {} }, day)).toBe(
      en("health.medicine.caution.salicylanilideTwice"),
    );
    expect(
      cautionText(en, { kind: "LEVAMISOLE_LATE_PREGNANCY", animal_id: 1, params: { gestation_day: 104 } }, day),
    ).toBe(en("health.medicine.caution.levamisoleLatePregnancy", { day: "104" }));
    expect(cautionText(en, { kind: "LEVAMISOLE_LATE_PREGNANCY", animal_id: 1 }, day)).toBe(
      en("health.medicine.caution.levamisoleLateBucket"),
    );
    expect(cautionText(en, { kind: "BAKRID_WITHDRAWAL", animal_id: 1, params: { festival: "2027-05-17" } }, day)).toBe(
      en("health.medicine.caution.bakridWithdrawal", { date: "[2027-05-17]" }),
    );
    expect(cautionText(en, { kind: "NEW_KIND", animal_id: 1 }, day)).toBe("NEW_KIND");
    expect(cautionSubstances("ALBENDAZOLE_FEMALE")).toEqual(["albendazole"]);
    expect(cautionSubstances("LEVAMISOLE_WITH_ORGANOPHOSPHATE")).toEqual(["levamisole", "tetramisole"]);
    expect(cautionSubstances("ORGANOPHOSPHATE")).toEqual([]);
    expect(cautionKey({ kind: "ORGANOPHOSPHATE", animal_id: null })).toBe("ORGANOPHOSPHATE:*");
  });

  it("writes a dose by its band or by the goat's own weight", () => {
    expect(
      doseText(en, { animal_id: 1, substance: "levamisole", mg: 268.8, ml: 8.96, weight_kg: 22.4, weight_date: "2027-01-19", own_weight: true }, day),
    ).toBe(
      en("health.medicine.dose.own", {
        substance: en("medicine.substance.levamisole"),
        ml: "8.96",
        mg: "268.8",
        weight: "22.4",
        date: "[2027-01-19]",
      }),
    );
    expect(doseText(en, { animal_id: 1, note: "NO_ALBENDAZOLE" }, day)).toBe(en("health.medicine.dose.noAlbendazole"));
  });

  it("sends omissions for the record's own animals and products, and the exact acknowledgements", () => {
    const choices = {
      ...NO_MEDICINE_CHOICES,
      productIds: [1, 2],
      omitted: { 11: [2, 9], 12: [1], 99: [2] },
      acknowledged: ["SALICYLANILIDE_REPEAT:11", "ORGANOPHOSPHATE:*"],
    };
    expect(omittedPairs(choices, [11, 12])).toEqual([
      { animal_id: 11, product_id: 2 },
      { animal_id: 12, product_id: 1 },
    ]);
    expect(acknowledgements(choices)).toEqual([
      { kind: "SALICYLANILIDE_REPEAT", animal_id: 11 },
      { kind: "ORGANOPHOSPHATE", animal_id: null },
    ]);
  });
});
