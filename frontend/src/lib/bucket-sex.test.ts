/**
 * Sex-restricted bucket options match the backend animal constraint.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { BUCKET_REQUIRED_SEX } from "./bucket-sex";

const constraintSource = (() => {
  const source = readFileSync(
    join(process.cwd(), "..", "backend", "app", "models", "animals.py"),
    "utf8",
  );
  const match = source.match(/CheckConstraint\(([^]+?),\s*name="ck_animals_bucket_sex"/);
  if (!match) {
    throw new Error("ck_animals_bucket_sex not found in backend animals.py — update this test's anchor");
  }
  // The constraint is written as adjacent Python string literals; join them
  // into one logical expression before parsing.
  return match[1].replace(/"\s*"/g, "");
})();

/** Every bucket the constraint names, with the sex it requires. */
const backendRequiredSex: Record<string, string> = (() => {
  const out: Record<string, string> = {};
  // Single-bucket clauses: (current_bucket <> 'X' OR sex = 'M'|'F')
  for (const m of constraintSource.matchAll(
    /current_bucket\s*<>\s*'([A-Z_]+)'\s*OR\s*sex\s*=\s*'([MF])'/g,
  )) {
    out[m[1]] = m[2];
  }
  // The NOT IN list: (current_bucket NOT IN ('A','B',…) OR sex = 'M'|'F')
  for (const m of constraintSource.matchAll(
    /current_bucket\s*NOT IN\s*\(([^)]+)\)\s*OR\s*sex\s*=\s*'([MF])'/g,
  )) {
    for (const bucket of m[1].matchAll(/'([A-Z_]+)'/g)) {
      out[bucket[1]] = m[2];
    }
  }
  return out;
})();

/** Buckets the server closes to a new entrant of the other sex while the
 * CHECK cannot carry the rule yet, because rows from before it still stand
 * there. FOUNDATION (animals-01 / UI decision 7): males released into the
 * doelings' pen before release by sex stay until the owner moves them. When
 * a revision adds a bucket to ck_animals_bucket_sex, drop it from here. */
const ENTRY_ONLY_REQUIRED_SEX: Record<string, string> = { FOUNDATION: "F" };

const backendSource = (...parts: string[]) =>
  readFileSync(join(process.cwd(), "..", "backend", "app", ...parts), "utf8");

describe("BUCKET_REQUIRED_SEX mirrors ck_animals_bucket_sex", () => {
  it("the backend constraint was actually parsed (non-empty, sex-valued)", () => {
    expect(Object.keys(backendRequiredSex).length).toBeGreaterThanOrEqual(6);
    for (const sex of Object.values(backendRequiredSex)) {
      expect(["M", "F"]).toContain(sex);
    }
  });

  it("every restricted backend bucket is restricted here with the same sex", () => {
    expect(BUCKET_REQUIRED_SEX).toEqual({ ...backendRequiredSex, ...ENTRY_ONLY_REQUIRED_SEX });
  });

  it("an entry-only rule is the server's own: its create validator and move guard refuse it", () => {
    const createValidator = backendSource("schemas", "animals.py");
    const moveGuard = backendSource("services", "animals.py");
    for (const [bucket, sex] of Object.entries(ENTRY_ONLY_REQUIRED_SEX)) {
      // Not yet in the CHECK (else it belongs to the parsed constraint).
      expect(backendRequiredSex[bucket]).toBeUndefined();
      const refusal = `Only ${sex === "M" ? "male" : "female"} animals may enter ${bucket}`;
      expect(createValidator).toContain(refusal);
      expect(moveGuard).toContain(refusal);
    }
  });
});
