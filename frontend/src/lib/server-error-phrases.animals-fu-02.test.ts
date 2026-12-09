/**
 * animals-fu-02: POST /api/purchases/new's ear-tag sentences.
 *
 * - A batch of one goat refused for its tag count reads "1 ear tag" (the
 *   server says "1 ear tags"; the pattern takes either).
 * - The two 409s of a tag won by a concurrent save (backend api/purchases.py
 *   EAR_TAG_RACE_DETAIL and GENERATED_TAG_RACE_DETAIL, pinned there by
 *   tests/test_animals_fu_02_batch_order.py) read in the worker's language
 *   ahead of the generic lifecycle sentence.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";
import {
  EAR_TAG_COUNT_PATTERN,
  EAR_TAG_RACE_DETAIL,
  GENERATED_TAG_RACE_DETAIL,
  mapServerError,
} from "@/lib/server-error-phrases";

const EAR_TAG_RACE = "One of these ear tags was just used on this farm — please retry.";
const GENERATED_TAG_RACE = "A generated animal tag already exists on this farm — please retry.";

function inLanguage(language: "en" | "te") {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

describe("a batch of one goat's tag count (animals-fu-02)", () => {
  it("accepts 'ear tag' as well as 'ear tags'", () => {
    expect(EAR_TAG_COUNT_PATTERN.test("Enter exactly 1 ear tags, one per goat — 2 given")).toBe(true);
    expect(EAR_TAG_COUNT_PATTERN.test("Enter exactly 1 ear tag, one per goat — 2 given")).toBe(true);
    expect(EAR_TAG_COUNT_PATTERN.test("Enter exactly 3 ear tags, one per goat — 2 given")).toBe(true);
    expect(EAR_TAG_COUNT_PATTERN.test("Enter exactly 3 ear tagz, one per goat — 2 given")).toBe(false);
  });

  it.each([
    "Enter exactly 1 ear tags, one per goat — 2 given",
    "Enter exactly 1 ear tag, one per goat — 2 given",
  ])("reads %j in the singular, in both languages", (detail) => {
    expect(mapServerError((k) => k, detail, 422, "VALIDATION_ERROR")).toBe(
      "purchases.earTags.countMismatch_one",
    );
    expect(mapServerError(inLanguage("en"), detail, 422, "VALIDATION_ERROR")).toBe(
      "Enter exactly 1 ear tag, one per goat.",
    );
    expect(mapServerError(inLanguage("te"), detail, 422, "VALIDATION_ERROR")).toBe(
      "సరిగ్గా 1 చెవి ట్యాగ్ రాయండి, ఒక్కో మేకకు ఒకటి.",
    );
  });

  it("keeps the plural sentence, with the count given, for more goats", () => {
    expect(
      mapServerError(inLanguage("en"), "Enter exactly 3 ear tags, one per goat — 2 given", 422),
    ).toBe("Enter exactly 3 ear tags, one per goat — 2 given");
    expect(
      mapServerError(inLanguage("te"), "Enter exactly 3 ear tags, one per goat — 2 given", 422),
    ).toBe("సరిగ్గా 3 చెవి ట్యాగ్‌లు ఇవ్వండి (ఒక్కో మేకకు ఒకటి) — 2 ఇచ్చారు");
  });
});

describe("a lost ear-tag race (animals-fu-02)", () => {
  it("pins the backend wording", () => {
    expect(EAR_TAG_RACE_DETAIL).toBe(EAR_TAG_RACE);
    expect(GENERATED_TAG_RACE_DETAIL).toBe(GENERATED_TAG_RACE);
  });

  it.each([
    [EAR_TAG_RACE, "serverErrors.earTagRace"],
    [GENERATED_TAG_RACE, "serverErrors.generatedTagRace"],
  ])("maps %j ahead of the lifecycle family sentence", (detail, key) => {
    expect(mapServerError((k) => k, detail, 409, "LIFECYCLE_CONFLICT")).toBe(key);
    expect(mapServerError((k) => k, detail, 409)).toBe(key);
  });

  it("reads both in Telugu", () => {
    const te = inLanguage("te");
    expect(mapServerError(te, EAR_TAG_RACE, 409, "LIFECYCLE_CONFLICT")).toBe(
      "అదే సమయంలో మరో నమోదు ఈ చెవి ట్యాగ్ తీసుకుంది; ట్యాగ్‌లు సరిచూసి మళ్లీ సేవ్ చేయండి.",
    );
    expect(mapServerError(te, GENERATED_TAG_RACE, 409, "LIFECYCLE_CONFLICT")).toBe(
      "అదే సమయంలో మరో నమోదు ఈ బ్యాచ్ ట్యాగ్‌లు తీసుకుంది; మళ్లీ సేవ్ చేయండి.",
    );
  });

  it("reads both in English", () => {
    const en = inLanguage("en");
    expect(mapServerError(en, EAR_TAG_RACE, 409, "LIFECYCLE_CONFLICT")).toBe(
      "Another save took this ear tag at the same moment; check the tags and save again.",
    );
    expect(mapServerError(en, GENERATED_TAG_RACE, 409, "LIFECYCLE_CONFLICT")).toBe(
      "Another save took these batch tags at the same moment; save again.",
    );
  });
});
