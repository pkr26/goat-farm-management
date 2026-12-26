/**
 * medicine-register, round-4 repair: a strength is the label's own figure.
 *
 * - percentWv puts the label's % w/v beside a strength in mg per ml (1% w/v is
 *   10 mg per ml, the backend's PERCENT_W_V_MG_PER_ML), so a 3 typed for a
 *   label's "3% w/v" reads 0.3% w/v against the label.
 * - The register's STRENGTH_MISMATCH refusal (a strength that matches none of
 *   the figures the name or composition gives) reads in the worker's words,
 *   naming each figure and its mg per ml; parameters that cannot fill the
 *   sentence fall back to the server's words, never a sentence with a hole.
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";

import { PERCENT_W_V_MG_PER_ML, percentWv } from "./medicines";
import { mapServerError, type ServerErrorParams } from "./server-error-phrases";

const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const te = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const DETAIL =
  "The strength entered for levamisole (3 mg per ml) is not the label's " +
  "(3% w/v = 30 mg per ml): enter the strength in mg per ml (1% w/v is 10 mg per ml)";

describe("a strength beside the label's % w/v", () => {
  it("divides mg per ml by 10", () => {
    expect(PERCENT_W_V_MG_PER_ML).toBe(10);
    expect(percentWv(30)).toBe("3");
    expect(percentWv(3)).toBe("0.3");
    expect(percentWv(25)).toBe("2.5");
    expect(percentWv(0.8)).toBe("0.08");
    expect(percentWv(33.333)).toBe("3.3333");
    expect(percentWv("50")).toBe("5");
    expect(percentWv(" 12.5 ")).toBe("1.25");
  });

  it("says nothing for an empty, zero or unreadable strength", () => {
    for (const value of [null, undefined, "", " ", "abc", 0, -3, "0", Number.NaN]) {
      expect(percentWv(value), String(value)).toBeNull();
    }
  });
});

describe("the STRENGTH_MISMATCH refusal", () => {
  const context = {
    reason: "STRENGTH_MISMATCH",
    params: { substance: "levamisole", typed: "3", stated: ["3% w/v"], mg_per_ml: ["30"] },
  };

  it("names the strength typed and each figure the label gives, in English and Telugu", () => {
    expect(mapServerError(en, DETAIL, 422, "VALIDATION_ERROR", context)).toBe(
      en("serverErrors.strengthMismatch", {
        substance: en("medicine.substance.levamisole"),
        typed: "3",
        stated: "3% w/v (30 mg/ml)",
      }),
    );
    expect(mapServerError(te, DETAIL, 422, "VALIDATION_ERROR", context)).toBe(
      te("serverErrors.strengthMismatch", {
        substance: te("medicine.substance.levamisole"),
        typed: "3",
        stated: "3% w/v (30 mg/ml)",
      }),
    );
    expect(en("serverErrors.strengthMismatch", { substance: "x", typed: "3", stated: "y" })).toContain(
      "1% w/v is 10 mg per ml",
    );
  });

  it("lists salt and base figures each with its mg per ml", () => {
    expect(
      mapServerError(en, DETAIL, 422, "VALIDATION_ERROR", {
        reason: "STRENGTH_MISMATCH",
        params: {
          substance: "levamisole",
          typed: "2.5",
          stated: ["3% w/v", "2.5% w/v"],
          mg_per_ml: ["30", "25"],
        },
      }),
    ).toBe(
      en("serverErrors.strengthMismatch", {
        substance: en("medicine.substance.levamisole"),
        typed: "2.5",
        stated: "3% w/v (30 mg/ml); 2.5% w/v (25 mg/ml)",
      }),
    );
  });

  it("falls back to the server's words when the parameters cannot fill the sentence", () => {
    const malformed: ServerErrorParams[] = [
      {},
      { substance: "levamisole", typed: "3", stated: ["3% w/v"] },
      { substance: "levamisole", typed: "3", stated: ["3% w/v"], mg_per_ml: ["30", "25"] },
      { substance: "levamisole", typed: 3, stated: ["3% w/v"], mg_per_ml: ["30"] },
      { substance: "levamisole", typed: "3", stated: [], mg_per_ml: [] },
    ];
    for (const params of malformed) {
      const sentence = mapServerError(en, DETAIL, 422, "VALIDATION_ERROR", {
        reason: "STRENGTH_MISMATCH",
        params,
      });
      expect(sentence, JSON.stringify(params)).not.toContain("{");
      expect(sentence, JSON.stringify(params)).not.toBe(
        en("serverErrors.strengthMismatch", { substance: "", typed: "", stated: "" }),
      );
    }
  });
});
