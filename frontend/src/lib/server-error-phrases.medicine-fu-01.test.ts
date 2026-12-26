/**
 * medicine-fu-01 (F11): the five new refusals in words, naming the drugs, the
 * goats and the dates; an unknown or malformed parameter falls back, never a
 * half-filled sentence.
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";

import { mapServerError } from "./server-error-phrases";

const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const te = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

function refusal(status: number, reason: string, params: Record<string, unknown>, detail = "server detail") {
  return { detail, status, reason, params } as const;
}

function map(t: typeof en, error: ReturnType<typeof refusal>): string {
  return mapServerError(t, error.detail, error.status, null, { reason: error.reason, params: error.params as never });
}

describe("the medicine-fu-01 refusals", () => {
  const oxy = en("medicine.substance.oxytetracycline");
  const enro = en("medicine.substance.enrofloxacin");

  it("names what each paperwork list is short of", () => {
    const only = (lists: Record<string, string[]>) =>
      refusal(409, "PRESCRIPTION_REQUIRED", { prescription_for: [], justification_for: [], culture_for: [], ...lists });
    expect(map(en, only({ prescription_for: ["oxytetracycline"] }))).toBe(
      en("serverErrors.prescriptionRequired", { drugs: oxy }),
    );
    expect(map(en, only({ justification_for: ["enrofloxacin"] }))).toBe(
      en("serverErrors.justificationRequired", { drugs: enro }),
    );
    expect(map(en, only({ culture_for: ["enrofloxacin"] }))).toBe(en("serverErrors.cultureRequired", { drugs: enro }));
    expect(
      map(en, only({ prescription_for: ["enrofloxacin"], justification_for: ["enrofloxacin"], culture_for: ["ceftiofur"] })),
    ).toBe(
      [
        en("serverErrors.prescriptionRequired", { drugs: enro }),
        en("serverErrors.justificationRequired", { drugs: enro }),
        en("serverErrors.cultureRequired", { drugs: en("medicine.substance.ceftiofur") }),
      ].join(" "),
    );
    expect(map(te, only({ prescription_for: ["oxytetracycline"] }))).toBe(
      te("serverErrors.prescriptionRequired", { drugs: te("medicine.substance.oxytetracycline") }),
    );
    // A malformed list falls back to the family sentence, never half filled.
    expect(map(en, refusal(409, "PRESCRIPTION_REQUIRED", { prescription_for: "oxytetracycline" }))).not.toContain(
      "{drugs}",
    );
  });

  it("words the tick question, the counted goats, the window and a failure's confirmation", () => {
    expect(map(en, refusal(422, "TICK_CHECK_REQUIRED", { substances: ["deltamethrin"] }))).toBe(
      en("serverErrors.tickCheckRequired", { drugs: en("medicine.substance.deltamethrin") }),
    );
    for (const problem of ["NOT_ON_RECORD", "LATE_PREGNANT", "RECENTLY_TREATED", "TOO_FEW", "NOT_MARKED", "MISSING", "DEPARTED"]) {
      expect(map(en, refusal(422, "TICK_CHECK_GOATS", { problem, tags: ["T-1", "T-2"] })), problem).toBe(
        en(`serverErrors.tickCheckGoats.${problem}` as never, { tags: "T-1, T-2" }),
      );
    }
    expect(map(en, refusal(422, "TICK_CHECK_GOATS", { problem: "SOMETHING_NEW", tags: ["T-1"] }))).not.toContain("{tags}");
    expect(map(en, refusal(422, "TICK_RECHECK_WINDOW", { from: "2027-04-15", to: "2027-04-17" }))).toBe(
      en("serverErrors.tickRecheckWindow", { from: "15 Apr 2027", to: "17 Apr 2027" }),
    );
    expect(
      map(en, refusal(409, "TICK_FAILURE_CONFIRM", { efficacy_percent: 62.5, ticks_before: 40, ticks_after: 15 })),
    ).toBe(en("serverErrors.tickFailureConfirm", { efficacy: "62.5", before: 40, after: 15 }));
    expect(map(en, refusal(409, "TICK_FAILURE_CONFIRM", { efficacy_percent: "lots" }))).not.toContain("{efficacy}");
  });
});
