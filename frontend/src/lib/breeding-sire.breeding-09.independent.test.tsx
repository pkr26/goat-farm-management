/**
 * breeding-09 (fe-livestock-7), independent tester: sireDisplay over every
 * shape a breeding record can arrive in.
 *
 * The helper decides the register's sire text, whether it links an animal
 * profile, and whether a method chip shows. Whatever the method, the herd
 * buck's presence or the semen name's spacing, the label must never read
 * "null"/"undefined" or "#null", and only a real herd buck may link.
 */

import { describe, expect, it } from "vitest";

import type { BreedingRecordOut } from "@/api/generated/models";
import { translate, type Language, type TFn } from "@/lib/i18n";

import { semenSireName, sireDisplay, type SireFields } from "./breeding-sire";

function tFor(language: Language): TFn {
  return (key, vars) => translate(language, key, vars);
}

const METHODS: BreedingRecordOut["method"][] = ["NATURAL", "AI", "AI_SEXED"];
const BUCKS: Pick<SireFields, "buck_id" | "buck_tag">[] = [
  { buck_id: 20, buck_tag: "G-020" },
  { buck_id: 21, buck_tag: null },
  { buck_id: null, buck_tag: null },
];
const SEMEN_NAMES: (string | null)[] = [
  null,
  "",
  "   ",
  "\t\n ",
  "Boer straw 114",
  "  Boer straw 114  ",
];
const LANGUAGES: Language[] = ["en", "te"];

const CASES = METHODS.flatMap((method) =>
  BUCKS.flatMap((buck) =>
    SEMEN_NAMES.flatMap((semen_sire_name) =>
      LANGUAGES.map((language) => ({
        record: { ...buck, method, semen_sire_name } satisfies SireFields,
        language,
      })),
    ),
  ),
);

describe("sireDisplay over every record shape", () => {
  it.each(CASES)(
    "never reads null and links only a herd buck: %j",
    ({ record, language }) => {
      const sire = sireDisplay(record, tFor(language), language);

      expect(sire.label.trim()).not.toBe("");
      expect(sire.label).not.toMatch(/null|undefined/);

      if (record.buck_id !== null) {
        expect(sire.kind).toBe("herd");
        expect(sire.href).toBe(`/animals/${record.buck_id}`);
      } else {
        expect(sire.href).toBeNull();
        expect(sire.kind).toBe(record.method === "NATURAL" ? "offFarm" : "semen");
      }

      // The chip marks exactly the non-natural services.
      expect(sire.methodLabel === null).toBe(record.method === "NATURAL");

      // A semen buck is named by the recorded name, trimmed, when there is one.
      const trimmed = record.semen_sire_name?.trim() ?? "";
      if (sire.kind === "semen" && trimmed !== "") {
        expect(sire.label).toBe(trimmed);
      }
    },
  );
});

describe("sireDisplay labels", () => {
  it("says a sexed-semen service named no buck, in English and Telugu", () => {
    const record: SireFields = {
      buck_id: null,
      buck_tag: null,
      method: "AI_SEXED",
      semen_sire_name: "   ",
    };
    expect(sireDisplay(record, tFor("en"), "en")).toEqual({
      kind: "semen",
      label: "Semen buck not recorded",
      href: null,
      methodLabel: "AI (sexed)",
    });
    expect(sireDisplay(record, tFor("te"), "te")).toEqual({
      kind: "semen",
      label: "వీర్యం ఇచ్చిన మగ మేక పేరు నమోదు కాలేదు",
      href: null,
      methodLabel: "AI (సెక్స్డ్)",
    });
  });

  it("calls a natural service with no herd buck an off-farm buck, with no chip", () => {
    const record: SireFields = {
      buck_id: null,
      buck_tag: null,
      method: "NATURAL",
      semen_sire_name: null,
    };
    expect(sireDisplay(record, tFor("en"), "en")).toEqual({
      kind: "offFarm",
      label: "Off-farm buck",
      href: null,
      methodLabel: null,
    });
    expect(sireDisplay(record, tFor("te"), "te").label).toBe("బయటి మగ మేక");
  });

  it("falls back to the herd buck's number in the active language when his tag is missing", () => {
    const record: SireFields = { buck_id: 21, buck_tag: null, method: "AI", semen_sire_name: null };
    expect(sireDisplay(record, tFor("en"), "en")).toMatchObject({
      label: "Buck #21",
      href: "/animals/21",
      methodLabel: "AI",
    });
    expect(sireDisplay(record, tFor("te"), "te")).toMatchObject({
      label: "మగ మేక #21",
      href: "/animals/21",
      methodLabel: "AI",
    });
  });
});

describe("semenSireName", () => {
  it("trims a recorded name and treats blank or whitespace-only names as not recorded", () => {
    expect(semenSireName({ semen_sire_name: "  Boer straw 114  " })).toBe("Boer straw 114");
    expect(semenSireName({ semen_sire_name: "Boer straw 114" })).toBe("Boer straw 114");
    expect(semenSireName({ semen_sire_name: "" })).toBeNull();
    expect(semenSireName({ semen_sire_name: " \t\n " })).toBeNull();
    expect(semenSireName({ semen_sire_name: null })).toBeNull();
  });
});
