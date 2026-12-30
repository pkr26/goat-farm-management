/**
 * quarantine-v2 round B, repair 6: the words of two refusals.
 *
 * - Done of the shed's repeat while a goat left out of the first treatment is
 *   neither treated nor left out of this one: the refusal says both ways out.
 * - A live vaccine while her fluke drench or re-drench is overdue (R11, I5): the
 *   reason names the day that was missed, and that the drench or the owner's
 *   skip ends the wait.
 */

import { describe, expect, it } from "vitest";

import type { VaccineDeferralOut } from "@/api/generated/models";
import { ApiError } from "@/lib/api-client";
import { translate, type TFn } from "@/lib/i18n";

import { mapServerError } from "./server-error-phrases";
import { deferralLine, deferralText } from "./vaccine-deferrals";

const tFor = (language: "en" | "te"): TFn => ((key, params) => translate(language, key, params)) as TFn;

function refusal(params: Record<string, unknown>): ApiError {
  return new ApiError(
    409,
    "Record each goat's treatment first",
    [],
    "LIFECYCLE_CONFLICT",
    null,
    "TREATMENT_RECORD_REQUIRED",
    params as ApiError["params"],
  );
}

describe("repair 6: Done of the repeat with a goat left out last time", () => {
  it.each(["en", "te"] as const)("says to treat her or to leave her out of this one too (%s)", (language) => {
    const t = tFor(language);
    const error = refusal({
      tags: ["B1-03", "B1-04"],
      needs: ["LEFT_OUT_BEFORE", "CLASS"],
      need_from: ["2027-03-15", "2027-03-15"],
      more: 0,
    });
    const said = mapServerError(t, error.detail, error.status, error.code, error);
    expect(said).toContain("B1-03");
    expect(said).toContain("B1-04");
    expect(said).toContain(translate(language, "serverErrors.treatmentRecordRequiredLeftOutBefore"));
    expect(said).toContain(translate(language, "serverErrors.treatmentRecordRequiredClass"));
  });
});

describe("repair 6: a vaccine while a quarantine drench is overdue", () => {
  const held: VaccineDeferralOut = {
    animal_id: 3,
    animal_tag: "B7-03",
    programme: "PPR",
    reason: "QUARANTINE_DRENCH_SPACING",
    give_from: "2027-04-05",
    give_from_estimated: true,
    stored: false,
    deferred_on: null,
    detail: { variant: "overdue", due: "2027-03-25" },
  };

  it("names the day that was missed and what ends the wait", () => {
    const text = deferralText(held, tFor("en"), "en");
    expect(text).toMatch(/drench of 25 Mar(ch)?( 2027)? is not given yet/);
    expect(text).toMatch(/give it first, or the owner skips/);
    expect(deferralLine(held, tFor("en"), "en")).toContain(text);
  });

  it("reads in Telugu, apart from one still to come", () => {
    const te = tFor("te");
    const text = deferralText(held, te, "te");
    expect(text).toMatch(/[ఀ-౿]/u);
    expect(text).not.toMatch(/\{|\}/);
    const coming = { ...held, detail: { variant: "listed", due: "2027-03-25" } };
    expect(deferralText(coming, te, "te")).not.toBe(text);
  });
});
