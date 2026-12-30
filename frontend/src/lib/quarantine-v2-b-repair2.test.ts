/**
 * quarantine-v2 round B, repair 2: the two new exit refusals of a goat whose
 * brucellosis tests are not finished (R40 (1)-(4), R35).
 *
 * - INVESTIGATION_OPEN: her own brucellosis case is open; she is never sold
 *   live (out of quarantine or from the herd pens) and leaves only to a
 *   licensed slaughterhouse with the reference, or put down.
 * - BRUCELLOSIS_PENDING: the meat-only sale out of quarantine waits for her
 *   result at the lab, a test still due for her, or a case open on a goat of
 *   her arrival group.
 *
 * mapServerError and the tablet's mapWorkerServerError name each with her
 * tag, in English and Telugu, never the server's English detail.
 */

import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api-client";
import { translate, type Language, type TFn } from "@/lib/i18n";
import { mapServerError, mapWorkerServerError } from "@/lib/server-error-phrases";

const LANGUAGES: readonly Language[] = ["en", "te"];

function tFor(language: Language): TFn {
  return ((key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
    translate(language, key, vars)) as TFn;
}

function refusal(params: Record<string, unknown>): ApiError {
  return new ApiError(
    409,
    "Some English detail the tablet must not show",
    [],
    "LIFECYCLE_CONFLICT",
    null,
    "SLAUGHTER_ONLY",
    params as never,
  );
}

describe("repair 2: a goat whose brucellosis tests are not finished", () => {
  it.each(LANGUAGES)("names the open case and the pending tests with her tag (%s)", (language) => {
    const t = tFor(language);
    for (const [problem, bar] of [
      ["INVESTIGATION_OPEN", "INVESTIGATION_OPEN"],
      ["BRUCELLOSIS_PENDING", "EGGS_AFTER_REDRENCH"],
    ] as const) {
      const error = refusal({ tag: "B7-01", bar, problem });
      const expected = translate(language, `serverErrors.slaughterOnly.${problem}`, { tag: "B7-01" });
      expect(expected).toContain("B7-01");
      for (const map of [mapServerError, mapWorkerServerError]) {
        const text = map(t, error.detail, error.status, error.code, error);
        expect(text, problem).toBe(expected);
        expect(text, problem).not.toContain("English detail");
      }
    }
  });

  it("keeps the Telugu apart from the English and the open case's words in both", () => {
    for (const problem of ["INVESTIGATION_OPEN", "BRUCELLOSIS_PENDING"] as const) {
      const key = `serverErrors.slaughterOnly.${problem}` as const;
      expect(translate("te", key, { tag: "G" })).not.toBe(translate("en", key, { tag: "G" }));
    }
    const open = translate("en", "serverErrors.slaughterOnly.INVESTIGATION_OPEN", { tag: "G" });
    expect(open).toContain("never sold live");
    expect(open).toContain("licensed slaughterhouse");
    expect(translate("te", "serverErrors.slaughterOnly.INVESTIGATION_OPEN", { tag: "G" })).toContain(
      "బ్రూసెల్లోసిస్",
    );
    expect(translate("te", "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING", { tag: "G" })).toContain(
      "బ్రూసెల్లోసిస్",
    );
  });
});
