/**
 * herd-round-deferrals-and-spacing (F7): the one deferral rule's refusals
 * read in the worker's language. VACCINE_DEFERRED is mapped reason-first from
 * its string params (one goat: her tag and the reason's 'Before you
 * vaccinate' bullet; several: the count); the other refusals by their
 * byte-pinned details (backend schemas/health.py), which this test reads from
 * the backend source so a reworded detail fails here.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { mapServerError } from "./server-error-phrases";

const enT = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("en", key, vars);
const teT = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate("te", key, vars);

const SCHEMAS = readFileSync(
  join(import.meta.dirname, "..", "..", "..", "backend", "app", "schemas", "health.py"),
  "utf8",
);

/** A detail constant's text from schemas/health.py (one or more literals). */
function detail(name: string): string {
  const body = SCHEMAS.split(`\n${name} = `)[1]?.split(/\n[A-Za-z_][A-Za-z0-9_]* = |\nclass |\n\n/)[0];
  if (!body) throw new Error(`${name} not found in backend schemas/health.py`);
  return [...body.matchAll(/"((?:[^"\\]|\\.)*)"/g)].map((match) => JSON.parse(`"${match[1]}"`)).join("");
}

const DEFERRED = "Some of these goats are left out of this vaccine today (D-7 (QUIET_PERIOD)); …";

describe("VACCINE_DEFERRED", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F7
  it("names one goat and her reason in the crew's words", () => {
    const context = {
      reason: "VACCINE_DEFERRED",
      params: { animal_ids: ["7"], tags: ["D-7"], reasons: ["QUIET_PERIOD"], give_from: ["2027-01-01"], count: 1 },
    };
    expect(mapServerError(enT, DEFERRED, 409, "LIFECYCLE_CONFLICT", context)).toBe(
      "D-7 is left out of this vaccine today (any doe from 2 weeks before kidding to 2 weeks after "
        + "(no vaccine at all)). Leave her out, or tick 'Vaccinated anyway' if she was already given it.",
    );
    const telugu = mapServerError(teT, DEFERRED, 409, "LIFECYCLE_CONFLICT", context);
    expect(telugu).toContain("D-7");
    expect(telugu).toContain("'అయినా టీకా వేశారు'");
    expect(telugu).not.toContain("Leave her out");
  });

  it("counts several goats, and keeps the server's code for a reason it does not know", () => {
    expect(
      mapServerError(enT, DEFERRED, 409, "LIFECYCLE_CONFLICT", {
        reason: "VACCINE_DEFERRED",
        params: { animal_ids: ["7", "8"], tags: ["D-7", "D-8"], reasons: ["QUIET_PERIOD", "FITNESS"],
          give_from: ["", ""], count: 2 },
      }),
    ).toBe(
      "2 goats are left out of this vaccine today. Review again: leave them out, or tick "
        + "'Vaccinated anyway' for each one already given it.",
    );
    expect(
      mapServerError(enT, DEFERRED, 409, "LIFECYCLE_CONFLICT", {
        reason: "VACCINE_DEFERRED",
        params: { animal_ids: ["7"], tags: ["D-7"], reasons: ["NEW_REASON"], give_from: [""], count: 1 },
      }),
    ).toContain("(NEW_REASON)");
  });
});

describe("the deferral rule's other refusals", () => {
  const cases: [string, keyof typeof en, number][] = [
    ["VACCINE_DEFERRAL_GIVEN_NOT_TARGET_DETAIL", "serverErrors.vaccineDeferralGivenNotTarget", 422],
    ["FITNESS_FEVER_TEMPERATURE_DETAIL", "serverErrors.fitnessFeverTemperature", 422],
    ["FITNESS_TEMPERATURE_IS_FEVER_DETAIL", "serverErrors.fitnessTemperatureIsFever", 422],
    ["EXCLUSION_NO_DOSE_OWED_OWNER_DETAIL", "serverErrors.exclusionNoDoseOwedOwner", 403],
    ["EXCLUSION_KIND_VACCINE_ONLY_DETAIL", "serverErrors.exclusionKindVaccineOnly", 422],
    ["OWED_ROUND_ADDITION_DETAIL", "serverErrors.owedRoundAddition", 409],
    ["FITNESS_MARK_VOID_FORBIDDEN_DETAIL", "serverErrors.fitnessMarkVoidForbidden", 403],
    ["FITNESS_MARK_ALREADY_VOIDED_DETAIL", "serverErrors.fitnessMarkAlreadyVoided", 409],
  ];

  it.each(cases)("maps %s in both languages", (constant, key, status) => {
    const text = detail(constant);
    expect(text.length).toBeGreaterThan(10);
    expect(mapServerError(enT, text, status, null, undefined)).toBe(en[key]);
    expect(mapServerError(teT, text, status, null, undefined)).toBe(te[key]);
  });
});
