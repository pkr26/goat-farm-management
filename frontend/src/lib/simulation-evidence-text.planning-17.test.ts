/**
 * planning-17: when the farm calibration lifts the adult buck to the male
 * yearling weight (the heaviest calibrated yearling weight plus the young-male
 * premium), its evidence line reads in Telugu, not as an untranslated method.
 * The English sentence is the backend's _MALE_ADULT_WEIGHT_FLOOR_METHOD, read
 * from the source so the two cannot drift apart.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import type { CalibrationEvidence } from "@/api/generated/models";
import { translate, type TFn } from "@/lib/i18n";

import { calibrationEvidenceText } from "./simulation-evidence-text";

const te: TFn = (key, vars) => translate("te", key, vars);
const en: TFn = (key, vars) => translate("en", key, vars);

/** The backend constant, its adjacent string literals joined as Python does. */
function backendMethod(): string {
  const source = readFileSync(
    join(import.meta.dirname, "..", "..", "..", "backend", "app", "services", "simulation_calibration.py"),
    "utf8",
  );
  const match = /_MALE_ADULT_WEIGHT_FLOOR_METHOD = \(\s*((?:"[^"]*"\s*)+)\)/.exec(source);
  expect(match).not.toBeNull();
  return [...match![1].matchAll(/"([^"]*)"/g)].map((literal) => literal[1]).join("");
}

function evidence(method: string): CalibrationEvidence {
  return {
    path: "growth.adult_weight_buck_kg",
    previous_value: 35,
    calibrated_value: 35.2,
    sample_size: 5,
    confidence: "low",
    method,
    source: "weight_records",
    period_start: "2024-12-13",
    period_end: "2026-12-13",
  };
}

describe("the adult male weight floor's evidence line", () => {
  it("maps the backend's exact sentence to its Telugu", () => {
    const method = backendMethod();
    expect(method).toBe(
      "Raised to the heaviest calibrated yearling weight plus the young-male weight premium, " +
        "so an adult male never weighs less than a young male",
    );
    const text = calibrationEvidenceText(evidence(method), te, "te");
    expect(text.method).toBe(translate("te", "simulation.evidence.method.adultMaleWeightFloor"));
    expect(text.method).toMatch(/[ఀ-౿]/);
    expect(text.method).not.toContain(translate("te", "simulation.evidence.method.unknown"));
    expect(text.source).toContain("(weight_records)");
  });

  it("keeps the server's English verbatim", () => {
    const item = evidence(backendMethod());
    expect(calibrationEvidenceText(item, en, "en")).toEqual({ source: item.source, method: item.method });
  });

  it("is a different sentence from the doe's floor", () => {
    expect(translate("te", "simulation.evidence.method.adultMaleWeightFloor")).not.toBe(
      translate("te", "simulation.evidence.method.adultWeightFloor"),
    );
  });
});
