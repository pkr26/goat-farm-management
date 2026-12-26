/**
 * herd-round-deferrals-and-spacing repair 1: the frontend matrix census
 * (RI8). Every frontend id of the approved test matrix and of the repair's is
 * named by a '// herd-round-deferrals-and-spacing matrix: HRDS-<id>[, ...]'
 * comment on the line directly above an it( or test( call (it.each and
 * test.each count; .skip and .todo do not). Ids match exactly, so HRDS-F1 is
 * never held by HRDS-F1-ANTHRAX; an unknown id fails.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const FRONTEND_IDS = [
  "F1", "F1-ANTHRAX", "F2", "F2-FEVER-TEMP", "F2-OPEN-MARKS", "F2-DUE", "F2-REFUSAL-MAPPING",
  "F3", "F3-DOSE-DAY", "F3-DEWORM-BODY", "F3-HERD-REVIEW", "F4", "F4-DOSE-DAY", "F5", "F5-PARTS",
  "F6", "F7", "F8", "FRONTEND-MATRIX-CENSUS",
  // verification round 2: what a skip does to a vaccine list's left-out goats.
  "F10-SKIP-HINT",
  // verification round 3 (RI12): a decision taken on another list says, on
  // each list it stopped, which vaccine it ended there (it replaces repair
  // 1's F9-OWED-ROUND-LISTS-HER refusal, which no longer exists).
  "F9-ENDED-ELSEWHERE",
  // verification round 5 (convergence): every route the cluster added or
  // changed, called from its surface through the real client wrapper, is
  // sent as the server publishes it (src/test/openapi-wire.ts), and the
  // guard itself refuses what the server refuses.
  "F11-WIRE-GUARD", "F11-WIRE-MARKS-LIST", "F11-WIRE-MARK", "F11-WIRE-MARK-VOID", "F11-WIRE-ROUND",
  "F11-WIRE-EXCLUSIONS", "F11-WIRE-TARGETS", "F11-WIRE-SKIP", "F11-WIRE-DEFERRAL-CHECK",
  "F11-WIRE-RECORD", "F11-WIRE-PREVIEW", "F11-WIRE-TABLET-DONE",
  // verification round 5 (R29's reach): a review's Not-fit panel lists the
  // open marks of the goats a mark left out, so a wrong goat's mark is voided
  // from the list that left her out.
  "F2-OPEN-MARKS-REVIEW",
] as const;

const MARKER = /^\s*\/\/ herd-round-deferrals-and-spacing matrix: (.+)$/;
const LIVE_TEST = /^\s*(?:it|test)(?:\.each\b[^(]*\([^)]*\))?\s*\(/;
const SKIPPED = /^\s*(?:it|test)\.(?:skip|todo)\b/;

function testFiles(dir: string): string[] {
  const found: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (name !== "node_modules" && name !== "generated") found.push(...testFiles(path));
    } else if (/\.test\.tsx?$/.test(name)) {
      found.push(path);
    }
  }
  return found;
}

export function heldIds(sources: readonly string[]): Map<string, number> {
  const held = new Map<string, number>();
  for (const source of sources) {
    const lines = source.split("\n");
    lines.forEach((line, index) => {
      const marker = MARKER.exec(line);
      if (marker === null) return;
      const next = lines[index + 1] ?? "";
      if (SKIPPED.test(next) || !LIVE_TEST.test(next)) return;
      for (const item of marker[1].split(",")) {
        const token = item.trim();
        const match = /^HRDS-([A-Z0-9][A-Z0-9-]*)$/.exec(token);
        if (match === null) throw new Error(`malformed matrix id ${token}`);
        held.set(match[1], (held.get(match[1]) ?? 0) + 1);
      }
    });
  }
  return held;
}

describe("the herd-round-deferrals-and-spacing frontend matrix", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-FRONTEND-MATRIX-CENSUS
  it("names every frontend id on a live test, exactly, and no unknown id", () => {
    const root = join(import.meta.dirname, "..");
    const sources = testFiles(root).map((path) => readFileSync(path, "utf-8"));
    const held = heldIds(sources);
    const missing = FRONTEND_IDS.filter((id) => !held.has(id));
    expect(missing).toEqual([]);
    const unknown = [...held.keys()].filter((id) => !(FRONTEND_IDS as readonly string[]).includes(id));
    expect(unknown).toEqual([]);
  });

  it("counts only a marker directly above a live it( or test(, matching ids exactly", () => {
    const held = heldIds([
      [
        "// herd-round-deferrals-and-spacing matrix: HRDS-F1-ANTHRAX",
        "it(\"a\", () => {});",
        "// herd-round-deferrals-and-spacing matrix: HRDS-F2",
        "it.skip(\"b\", () => {});",
        "// herd-round-deferrals-and-spacing matrix: HRDS-F3",
        "const helper = 1;",
        "// herd-round-deferrals-and-spacing matrix: HRDS-F4, HRDS-F5",
        "  it.each([1, 2])(\"c %s\", () => {});",
      ].join("\n"),
    ]);
    expect([...held.keys()].sort()).toEqual(["F1-ANTHRAX", "F4", "F5"]);
    expect(held.has("F1")).toBe(false);
  });
});
