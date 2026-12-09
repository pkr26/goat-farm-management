/**
 * animals-fu-02, independent tester (round 1): the count sentence's singular
 * and the two lost-race 409s through every server-error mapper.
 *
 * Aimed at what the implementer's file leaves out: the singular is chosen by
 * the count, not by the noun the server used; the widened pattern stays
 * anchored (no near-miss shape is translated); the tablet's mapper gives the
 * race sentences instead of its "tell the manager" fallback; and a race
 * detail that is not byte-exact still falls to the family generic, never to
 * the wrong race sentence.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";

import {
  EAR_TAG_COUNT_PATTERN,
  EAR_TAG_RACE_DETAIL,
  GENERATED_TAG_RACE_DETAIL,
  mapServerError,
  mapWorkerServerError,
} from "./server-error-phrases";

type Lang = "en" | "te";

function tFor(language: Lang) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

describe("the count sentence's singular (animals-fu-02 independent)", () => {
  it.each(["en", "te"] as const)(
    "takes the singular from a count of one whichever noun the server used (%s)",
    (language) => {
      const t = tFor(language);
      const singular = translate(language, "purchases.earTags.countMismatch_one");
      expect(mapServerError(t, "Enter exactly 1 ear tags, one per goat — 3 given", 422)).toBe(
        singular,
      );
      expect(mapServerError(t, "Enter exactly 1 ear tag, one per goat — 0 given", 422)).toBe(
        singular,
      );
    },
  );

  it.each(["en", "te"] as const)(
    "keeps the plural, with both numbers, for a count above one in the singular noun (%s)",
    (language) => {
      const t = tFor(language);
      expect(mapServerError(t, "Enter exactly 2 ear tag, one per goat — 1 given", 422)).toBe(
        translate(language, "purchases.earTags.countMismatch", { count: "2", got: "1" }),
      );
      expect(mapServerError(t, "Enter exactly 11 ear tags, one per goat — 1 given", 422)).toBe(
        translate(language, "purchases.earTags.countMismatch", { count: "11", got: "1" }),
      );
    },
  );

  it("reads 11 and 10 as plural, not as a count that starts with 1", () => {
    const t = tFor("en");
    expect(mapServerError(t, "Enter exactly 10 ear tags, one per goat — 1 given", 422)).toBe(
      "Enter exactly 10 ear tags, one per goat — 1 given",
    );
    expect(mapServerError(t, "Enter exactly 11 ear tags, one per goat — 12 given", 422)).toBe(
      "Enter exactly 11 ear tags, one per goat — 12 given",
    );
  });

  it.each([
    "Enter exactly 1 ear tagss, one per goat — 2 given",
    "Enter exactly 1 ear, one per goat — 2 given",
    "Enter exactly 1 ear tag one per goat — 2 given",
    "Enter exactly 1 ear tag, one per goat — 2 given.",
    "xEnter exactly 1 ear tag, one per goat — 2 given",
  ])("stays anchored: %j is not translated", (detail) => {
    expect(EAR_TAG_COUNT_PATTERN.test(detail)).toBe(false);
    expect(mapServerError(tFor("te"), detail, 422)).toBe(detail);
  });
});

describe("the lost-race 409s (animals-fu-02 independent)", () => {
  const cases: ReadonlyArray<[string, MessageKey]> = [
    [EAR_TAG_RACE_DETAIL, "serverErrors.earTagRace"],
    [GENERATED_TAG_RACE_DETAIL, "serverErrors.generatedTagRace"],
  ];

  it.each(cases)("the tablet's mapper reads %j, not its E409 fallback", (detail, key) => {
    for (const language of ["en", "te"] as const) {
      expect(mapWorkerServerError(tFor(language), detail, 409, "LIFECYCLE_CONFLICT")).toBe(
        translate(language, key),
      );
    }
  });

  it.each(cases)("an unknown reason on %j still reads its race sentence", (detail, key) => {
    const t = tFor("te");
    expect(
      mapServerError(t, detail, 409, "LIFECYCLE_CONFLICT", { reason: "NOT_A_KNOWN_REASON" }),
    ).toBe(translate("te", key));
  });

  it("does not confuse the two races", () => {
    const t = tFor("en");
    expect(mapServerError(t, EAR_TAG_RACE_DETAIL, 409, "LIFECYCLE_CONFLICT")).not.toBe(
      mapServerError(t, GENERATED_TAG_RACE_DETAIL, 409, "LIFECYCLE_CONFLICT"),
    );
  });

  it("falls to the family generic, not a race sentence, for a near-miss detail", () => {
    const t = tFor("en");
    const nearMiss = `${EAR_TAG_RACE_DETAIL} `;
    const mapped = mapServerError(t, nearMiss, 409, "LIFECYCLE_CONFLICT");
    expect(mapped).not.toBe(translate("en", "serverErrors.earTagRace"));
    expect(mapped).not.toBe(translate("en", "serverErrors.generatedTagRace"));
  });

  it("keeps the Telugu catalog's own words for both, never the English", () => {
    expect(translate("te", "serverErrors.earTagRace")).toBe(
      "అదే సమయంలో మరో నమోదు ఈ చెవి ట్యాగ్ తీసుకుంది; ట్యాగ్‌లు సరిచూసి మళ్లీ సేవ్ చేయండి.",
    );
    expect(translate("te", "serverErrors.generatedTagRace")).toBe(
      "అదే సమయంలో మరో నమోదు ఈ బ్యాచ్ ట్యాగ్‌లు తీసుకుంది; మళ్లీ సేవ్ చేయండి.",
    );
    expect(translate("en", "serverErrors.earTagRace")).toBe(
      "Another save took this ear tag at the same moment; check the tags and save again.",
    );
    expect(translate("en", "serverErrors.generatedTagRace")).toBe(
      "Another save took these batch tags at the same moment; save again.",
    );
  });
});
