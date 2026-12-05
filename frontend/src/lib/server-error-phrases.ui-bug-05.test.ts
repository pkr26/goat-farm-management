/**
 * ui-bug-05: the server refuses a typed tag in the purchase batches' B12-01
 * shape (Add animal, a kid's tag, a batch's ear tags) and a batch's ear tags
 * of the wrong count, entered twice or already on the farm. Every one is a
 * 422, which would otherwise read as the generic "the server rejected these
 * values" sentence: the worker must read which tag, in their language.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";
import {
  EAR_TAG_COUNT_PATTERN,
  EAR_TAG_TAKEN_PATTERN,
  EAR_TAG_TWICE_PATTERN,
  TAG_RESERVED_DETAIL,
  mapServerError,
} from "@/lib/server-error-phrases";

// Byte-exact backend details (backend services/animals.py TAG_RESERVED_DETAIL
// and services/purchases.py; backend/tests/test_ui_bug_05_batch_tags.py pins
// the same bytes).
const RESERVED = "Tags like B12-01 are reserved for purchase batches";
const COUNT = "Enter exactly 20 ear tags, one per goat — 19 given";
const TWICE = "Ear tag 'osm-7' is entered twice";
const TAKEN = "Ear tag 'TG 55' already exists on this farm";

function inLanguage(language: "en" | "te") {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

describe("tag refusals (ui-bug-05)", () => {
  it("pins the backend wording", () => {
    expect(TAG_RESERVED_DETAIL).toBe(RESERVED);
    expect(EAR_TAG_COUNT_PATTERN.test(COUNT)).toBe(true);
    expect(EAR_TAG_TWICE_PATTERN.test(TWICE)).toBe(true);
    expect(EAR_TAG_TAKEN_PATTERN.test(TAKEN)).toBe(true);
  });

  it("maps the reserved shape ahead of the generic validation sentence, in both languages", () => {
    expect(mapServerError((k) => k, RESERVED, 422, "VALIDATION_ERROR")).toBe(
      "serverErrors.tagReserved",
    );
    expect(mapServerError(inLanguage("en"), RESERVED, 422, "VALIDATION_ERROR")).toBe(
      "Tags like B12-01 are reserved for purchase batches.",
    );
    expect(mapServerError(inLanguage("te"), RESERVED, 422, "VALIDATION_ERROR")).toBe(
      "B12-01 లాంటి ట్యాగ్‌లు కొనుగోలు బ్యాచ్‌లకు మాత్రమే.",
    );
  });

  it("names the count and the tag of a batch's ear-tag refusals", () => {
    expect(mapServerError(inLanguage("en"), COUNT, 422, "VALIDATION_ERROR")).toBe(
      "Enter exactly 20 ear tags, one per goat — 19 given",
    );
    expect(mapServerError(inLanguage("te"), COUNT, 422, "VALIDATION_ERROR")).toBe(
      "సరిగ్గా 20 చెవి ట్యాగ్‌లు ఇవ్వండి (ఒక్కో మేకకు ఒకటి) — 19 ఇచ్చారు",
    );
    expect(mapServerError(inLanguage("en"), TWICE, 422, "VALIDATION_ERROR")).toBe(
      "Ear tag osm-7 is entered twice. Each goat needs its own tag.",
    );
    expect(mapServerError(inLanguage("te"), TWICE, 422, "VALIDATION_ERROR")).toBe(
      "చెవి ట్యాగ్ osm-7 రెండుసార్లు రాశారు. ఒక్కో మేకకు వేరే ట్యాగ్ ఉండాలి.",
    );
    expect(mapServerError(inLanguage("en"), TAKEN, 422, "VALIDATION_ERROR")).toBe(
      "Ear tag TG 55 is already on a goat of this farm. Check the tag.",
    );
    expect(mapServerError(inLanguage("te"), TAKEN, 422, "VALIDATION_ERROR")).toBe(
      "చెవి ట్యాగ్ TG 55 ఈ ఫారంలో ఇప్పటికే ఒక మేకకు ఉంది. ట్యాగ్ సరిచూడండి.",
    );
  });

  it("does not match a near-miss wording", () => {
    expect(mapServerError((k) => k, "Tags like B12-01 are reserved", 422)).toBe(
      "Tags like B12-01 are reserved",
    );
    expect(mapServerError((k) => k, "Enter exactly 3 weights, one per goat — 2 given", 422)).toBe(
      "Enter exactly 3 weights, one per goat — 2 given",
    );
  });
});
