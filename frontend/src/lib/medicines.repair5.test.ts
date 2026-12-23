/**
 * medicine-register, verification round 5 repair: a goat's doses are counted
 * per source, so the server cautions one drug given twice (DOUBLE_DOSE: two
 * of the medicines picked for her give it, or levamisole on a day she already
 * had it, its params naming the drugs and that day) and its dose lines show
 * each drug once (a DOUBLE_DOSE line has no dose). The worker reads both in
 * English and Telugu, the health log names the stored mark, 'Gave the rest'
 * leaves out every medicine giving the drug (tetramisole is levamisole), and
 * a strength typed for a bolus, tablet or powder is refused in words.
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";
import { mapServerError } from "@/lib/server-error-phrases";

import { cautionSubstances, cautionText, doseText, SAME_DRUG_GROUPS } from "./medicines";

type Vars = Record<string, string | number>;
const en = (key: Parameters<typeof translate>[1], vars?: Vars) => translate("en", key, vars);
const te = (key: Parameters<typeof translate>[1], vars?: Vars) => translate("te", key, vars);
const day = (iso: string) => `[${iso}]`;

describe("one drug given twice (repair, round 5)", () => {
  it("names the drugs two medicines picked for the goat both give, in English and Telugu", () => {
    const twice = { kind: "DOUBLE_DOSE", animal_id: 1, params: { substances: "levamisole,tetramisole" } };
    const drugs = `${en("medicine.substance.levamisole")}, ${en("medicine.substance.tetramisole")}`;
    expect(cautionText(en, twice, day)).toBe(en("health.medicine.caution.doubleDose", { drugs }));
    expect(cautionText(en, twice, day)).toContain("twice");
    const teDrugs = `${te("medicine.substance.levamisole")}, ${te("medicine.substance.tetramisole")}`;
    expect(cautionText(te, twice, day)).toBe(te("health.medicine.caution.doubleDose", { drugs: teDrugs }));
    expect(cautionText(te, twice, day)).not.toBe(cautionText(en, twice, day));
  });

  it("names the day she already had levamisole when another record gave it", () => {
    const again = {
      kind: "DOUBLE_DOSE",
      animal_id: 1,
      params: { substances: "levamisole", date: "2027-03-01", earlier: "levamisole" },
    };
    expect(cautionText(en, again, day)).toBe(
      en("health.medicine.caution.doubleDoseDay", {
        drugs: en("medicine.substance.levamisole"),
        date: "[2027-03-01]",
      }),
    );
    expect(cautionText(en, again, day)).toContain("[2027-03-01]");
    expect(cautionText(te, again, day)).toContain("[2027-03-01]");
  });

  it("names both when a drug is twice in the record and levamisole came earlier that day", () => {
    const both = {
      kind: "DOUBLE_DOSE",
      animal_id: 1,
      params: { substances: "fenbendazole,levamisole", date: "2027-03-01", earlier: "levamisole" },
    };
    expect(cautionText(en, both, day)).toBe(
      `${en("health.medicine.caution.doubleDoseDay", {
        drugs: en("medicine.substance.levamisole"),
        date: "[2027-03-01]",
      })} ${en("health.medicine.caution.doubleDose", { drugs: en("medicine.substance.fenbendazole") })}`,
    );
  });

  it("leaves out every medicine giving the drug, tetramisole with levamisole", () => {
    expect(cautionSubstances("DOUBLE_DOSE", { substances: "levamisole" })).toEqual(["levamisole", "tetramisole"]);
    expect(cautionSubstances("DOUBLE_DOSE", { substances: "tetramisole" })).toEqual(["levamisole", "tetramisole"]);
    expect(cautionSubstances("DOUBLE_DOSE", { substances: "fenbendazole,levamisole" })).toEqual([
      "fenbendazole",
      "levamisole",
      "tetramisole",
    ]);
    expect(cautionSubstances("DOUBLE_DOSE", {})).toEqual([]);
    expect(cautionSubstances("DOUBLE_DOSE")).toEqual([]);
    // The other kinds read as before.
    expect(cautionSubstances("ALBENDAZOLE_FEMALE")).toEqual(["albendazole"]);
    expect(SAME_DRUG_GROUPS).toEqual([["levamisole", "tetramisole"]]);
  });

  it("shows no dose on the line of a medicine that would give the drug a second time", () => {
    const line = { animal_id: 1, product_id: 2, substance: "closantel", note: "DOUBLE_DOSE" };
    expect(doseText(en, line, day)).toBe(
      en("health.medicine.dose.doubleDose", { substance: en("medicine.substance.closantel") }),
    );
    expect(doseText(en, line, day)).not.toContain(" ml");
    expect(doseText(te, line, day)).toBe(
      te("health.medicine.dose.doubleDose", { substance: te("medicine.substance.closantel") }),
    );
  });

  it("shows no dose for levamisole another record already gave on the day", () => {
    const line = { animal_id: 1, product_id: 2, substance: "levamisole", note: "GIVEN_EARLIER" };
    expect(doseText(en, line, day)).toBe(
      en("health.medicine.dose.givenEarlier", { substance: en("medicine.substance.levamisole") }),
    );
    expect(doseText(te, line, day)).toBe(
      te("health.medicine.dose.givenEarlier", { substance: te("medicine.substance.levamisole") }),
    );
  });

  it("words the stored mark in the health log", () => {
    expect(en("health.log.markKind.DOUBLE_DOSE")).toBe("a drug given twice");
    expect(te("health.log.markKind.DOUBLE_DOSE")).not.toBe(en("health.log.markKind.DOUBLE_DOSE"));
  });
});

describe("a strength typed for a solid dose form (repair, round 5)", () => {
  it("is refused in the worker's words", () => {
    const detail =
      "A bolus, tablet, capsule, powder, granules or paste has no strength in mg per ml: leave the strength empty (each goat's dose then shows in mg)";
    expect(mapServerError(en, detail, 422)).toBe(en("serverErrors.solidStrength"));
    expect(mapServerError(te, detail, 422)).toBe(te("serverErrors.solidStrength"));
    expect(en("serverErrors.solidStrength")).toContain("leave the strength empty");
  });
});
