/**
 * quarantine-v2 round B: an independent tester's census (verification round 5).
 *
 * Every write route the round added has a screen that calls it. A route with
 * none leaves its rule out of the crew's reach: a kid too young for the drug
 * label is left out of the shed's skin treatment through
 * POST /api/quarantine/steps/{id}/leave-out ('leave her out and note why',
 * R58 and the crew's procedure P13), and the treatment duty's Done is refused
 * until every goat it lists has a treatment record or that note.
 */

import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = join(import.meta.dirname, "..");

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return entry.name === "generated" ? [] : sources(path);
    return /\.tsx?$/.test(entry.name) && !entry.name.includes(".test.") ? [path] : [];
  });
}

describe("quarantine-v2 round B: every write route has a screen", () => {
  it("calls each samples, results and quarantine route from the app", () => {
    const generated = readFileSync(join(SRC, "api", "generated", "endpoints.ts"), "utf8");
    const hooks = [
      ...new Set(
        [...generated.matchAll(/export const (use\w+Api(?:Quarantine|HealthTestResults)\w*Post)\b/g)].map(
          (found) => found[1],
        ),
      ),
    ].sort();
    // The arrival check and its void, a visit's void, a finding's clearance, a
    // step's leave-out; the samples form, its void, the results and theirs.
    expect(hooks.length).toBeGreaterThanOrEqual(9);
    const app = sources(SRC).map((path) => readFileSync(path, "utf8"));
    const unused = hooks.filter((hook) => !app.some((text) => new RegExp(`\\b${hook}\\b`).test(text)));
    expect(unused, "a route no screen calls").toEqual([]);
  });
});
