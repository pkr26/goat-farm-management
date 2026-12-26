/**
 * Frontend mirrors of backend constants must match their source definitions.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { REFRESH_TIMING_MS } from "./api-client";
import { MAX_PAGE_OFFSET } from "./use-url-state";
import { farmVocabulary } from "./farm-vocabulary";
import {
  GESTATION_DAYS,
  MAX_GESTATION_DAYS,
  MIN_CONFIRMATION_GESTATION_DAYS,
  PREGNANCY_LATE_DAY,
  PREPARTUM_MOVE_LEAD_DAYS,
} from "./pregnancy-estimate";
import { RECHECK_DEFAULT_DAYS, RECHECK_LATEST_GESTATION_DAY } from "./pregnancy-recheck";
import {
  BATCH_FEVER_RECHECK_DAYS,
  FEVER_THRESHOLD_C,
  FITNESS_BCS_MIN,
  FITNESS_FAMACHA_MIN,
  FITNESS_RECHECK_MIN_DAYS,
} from "./vaccine-deferrals";

const backendConstant = (file: string, name: string): number => {
  const source = readFileSync(
    join(process.cwd(), "..", "backend", "app", ...file.split("/")),
    "utf8",
  );
  // Indifferent to indentation (species-profile kwargs) and to Python's
  // digit separators (10_000), anchored to the constant's own name.
  const match = source.match(new RegExp(`^\\s*${name}\\s*=\\s*([\\d_]+)`, "m"));
  if (!match) {
    throw new Error(`${name} not found in backend ${file} — update this test's anchor`);
  }
  return Number(match[1].replace(/_/g, ""));
};

describe("frontend mirrors of backend constants", () => {
  it("MAX_PAGE_OFFSET matches backend schemas/common.py", () => {
    expect(MAX_PAGE_OFFSET).toBe(backendConstant("schemas/common.py", "MAX_PAGE_OFFSET"));
  });

  it("the minimum breeding age matches the species profile", () => {
    // P2-17: the client gate and operator copy said 10 months while the
    // backend enforces 12 — a 10-11-month doe passed client validation and
    // 422'd on submit.
    expect(farmVocabulary.facts.minBreedingAgeMonths).toBe(
      backendConstant("models/species.py", "min_breeding_age_months"),
    );
  });

  it("the pregnancy estimate helper's numbers match the species profile (breeding-01)", () => {
    expect(GESTATION_DAYS).toBe(backendConstant("models/species.py", "gestation_days"));
    expect(MAX_GESTATION_DAYS).toBe(backendConstant("models/species.py", "max_gestation_days"));
    expect(PREGNANCY_LATE_DAY).toBe(backendConstant("models/species.py", "pregnancy_late_day"));
    expect(PREPARTUM_MOVE_LEAD_DAYS).toBe(
      backendConstant("models/species.py", "prepartum_move_lead_days"),
    );
    expect(MIN_CONFIRMATION_GESTATION_DAYS).toBe(
      backendConstant("services/breeding.py", "MIN_CONFIRMATION_GESTATION_DAYS"),
    );
  });

  it("the gestation window matches the species profile (breeding-05)", () => {
    // The scan and loss dialogs stop at the service + max (gestation-ceiling.ts)
    // and the kidding dialog at min/max, as record_ultrasound_result(),
    // mark_aborted() and record_kidding() do on the server.
    expect(farmVocabulary.facts.gestationWindowDays.min).toBe(
      backendConstant("models/species.py", "min_gestation_days"),
    );
    expect(farmVocabulary.facts.gestationWindowDays.max).toBe(
      backendConstant("models/species.py", "max_gestation_days"),
    );
    // The DB CHECKs spell the same ceiling out as a literal.
    const model = readFileSync(
      join(process.cwd(), "..", "backend", "app", "models", "breeding.py"),
      "utf8",
    );
    const max = farmVocabulary.facts.gestationWindowDays.max;
    expect(model).toContain(`loss_date <= breeding_date + ${max}`);
    expect(model).toContain(`ultrasound_result_date <= breeding_date + ${max}`);
  });

  it("the planned pregnancy check day matches the species profile (breeding-04)", () => {
    // firstPlannedCheckDate() floors Pregnant and Not sure at this day, as
    // first_planned_check_date() does on the server.
    expect(farmVocabulary.facts.pregnancyCheckDays).toBe(
      backendConstant("models/species.py", "pregnancy_check_after_service_days"),
    );
  });

  it("the pregnancy recheck's numbers match the breeding service (breeding-04)", () => {
    expect(RECHECK_DEFAULT_DAYS).toBe(
      backendConstant("services/breeding.py", "RECHECK_DEFAULT_DAYS"),
    );
    expect(RECHECK_LATEST_GESTATION_DAY).toBe(
      backendConstant("services/breeding.py", "RECHECK_LATEST_GESTATION_DAY"),
    );
  });

  // herd-round-deferrals-and-spacing matrix: HRDS-F6
  it("the Not-fit panel's numbers match the one deferral rule (herd-round-deferrals-and-spacing)", () => {
    const rule = "services/vaccine_deferrals.py";
    expect(FEVER_THRESHOLD_C).toBe(backendConstant(rule, "FEVER_THRESHOLD_C"));
    expect(FITNESS_FAMACHA_MIN).toBe(backendConstant(rule, "FITNESS_FAMACHA_MIN"));
    expect(FITNESS_BCS_MIN).toBe(backendConstant(rule, "FITNESS_BCS_MIN"));
    expect(FITNESS_RECHECK_MIN_DAYS).toBe(backendConstant(rule, "FITNESS_RECHECK_MIN_DAYS"));
    expect(BATCH_FEVER_RECHECK_DAYS).toBe(backendConstant(rule, "BATCH_FEVER_RECHECK_DAYS"));
    // The backend states the decimals; the regex reads the whole part only.
    const source = readFileSync(
      join(process.cwd(), "..", "backend", "app", "services", "vaccine_deferrals.py"),
      "utf8",
    );
    expect(source).toMatch(/^FEVER_THRESHOLD_C = 40\.0$/m);
    expect(source).toMatch(/^FITNESS_BCS_MIN = 2\.0$/m);
  });

  it("a refresh's flight under the cookie lock fits the server's default replay grace (security-12)", () => {
    const config = readFileSync(
      join(process.cwd(), "..", "backend", "app", "core", "config.py"),
      "utf8",
    );
    const match = config.match(
      /^\s*refresh_reuse_grace_seconds:\s*int\s*=\s*Field\(default=(\d+)/m,
    );
    if (!match) {
      throw new Error(
        "refresh_reuse_grace_seconds not found in backend core/config.py — update this test's anchor",
      );
    }
    const graceMs = Number(match[1]) * 1000;
    // The re-present goes out by the request's hard cap after the first
    // request was sent, which is no earlier than the server's rotation, so
    // it reaches the server inside the grace.
    expect(REFRESH_TIMING_MS.requestHardCap).toBeLessThan(graceMs);
    // The whole flight lets the lock go no later than requestHardCap +
    // representHardCap after its first send, which is within the grace
    // counted from the server's rotation. This is a ceiling, not a margin:
    // only the in-lock re-present is sure to reach the server inside the
    // grace; a cookie presented after the flight (both answers lost) can
    // arrive past it and end the session, as before security-12 (accepted by
    // the plan).
    expect(
      REFRESH_TIMING_MS.requestHardCap + REFRESH_TIMING_MS.representHardCap,
    ).toBeLessThanOrEqual(graceMs);
    // The caller's deadline comes first: it never waits on the network cap.
    expect(REFRESH_TIMING_MS.callerDeadline).toBeLessThan(REFRESH_TIMING_MS.requestHardCap);
  });
});
