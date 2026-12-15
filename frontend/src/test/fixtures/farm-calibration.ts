/**
 * Schema-valid GET /api/simulation/calibration answers (FarmCalibrationOut)
 * for page tests. The Planner renders the answer's evidence summary and
 * warnings (ui-bug-11), so a test body must carry real evidence rows, not
 * placeholders.
 */

import type { CalibrationEvidence, FarmCalibrationOut } from "@/api/generated/models";

/** Evidence rows the server could send, one assumption each, in the server's
 * order of areas (herd, growth, reproduction, ...). */
const ROWS: readonly Pick<CalibrationEvidence, "path" | "source" | "method">[] = [
  {
    path: "herd.does",
    source: "animals",
    method: "Exact ACTIVE-animal cohort count on the reference date",
  },
  {
    path: "growth.birth_weight_kg",
    source: "kid_entries",
    method: "Median recorded live-born kid birth weight",
  },
  {
    path: "reproduction.litter_size",
    source: "kidding_records",
    method: "Mean total kids recorded per kidding",
  },
  {
    path: "reproduction.conception_rate",
    source: "breeding_records",
    method: "Pregnant-or-aborted services divided by assessed services",
  },
  {
    path: "mortality.kid_pre_weaning",
    source: "animals",
    method:
      "Dependent-kid deaths as the observed whole-phase pre-weaning fraction, counting only kids born early enough to have completed it and deaths reported within that three-month window",
  },
];

/** The first `count` evidence rows, all of `confidence` unless a row's own
 * confidence is given in `confidences`. */
export function calibrationEvidence(
  count: number,
  confidences: readonly CalibrationEvidence["confidence"][] = [],
): CalibrationEvidence[] {
  return ROWS.slice(0, count).map((row, index) => ({
    ...row,
    previous_value: 1,
    calibrated_value: 1.2,
    sample_size: confidences[index] === "low" ? 4 : 40,
    confidence: confidences[index] ?? "high",
    period_start: "2024-12-01",
    period_end: "2026-12-01",
  }));
}

/** A whole calibration answer around `assumptions`. */
export function farmCalibration(
  assumptions: unknown,
  overrides: Partial<Omit<FarmCalibrationOut, "assumptions">> = {},
): FarmCalibrationOut {
  const evidence = overrides.evidence ?? calibrationEvidence(3);
  return {
    assumptions: assumptions as FarmCalibrationOut["assumptions"],
    evidence,
    warnings: [],
    coverage_score: new Set(evidence.map((item) => item.path.split(".", 1)[0])).size / 7,
    reference_date: "2026-12-01",
    lookback_months: 24,
    ...overrides,
  };
}
