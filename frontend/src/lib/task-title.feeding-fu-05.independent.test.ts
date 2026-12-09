/**
 * feeding-fu-05 (D2), independent verification of the arrival-rest duty's
 * late-pregnant clause (taskGen.quarantine_rest_late_pregnant).
 *
 * - A payload without a batch arg falls back to the duty's own batch link
 *   and still carries the clause.
 * - The tags are never interpolated into the title itself, and a tag that
 *   looks like a placeholder renders as text.
 * - The list never leaks into another duty's args (no "late_pregnant_tags"
 *   text, no "[object" or comma-joined array dump).
 * - Exactly one clause, in the duty's own language, never mixed.
 */

import { describe, expect, it } from "vitest";

import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { resolveTaskTitle } from "./task-title";

const REST_EN = en["taskGen.quarantine_rest"];
const REST_TE = te["taskGen.quarantine_rest"] ?? "";

function restDuty(args: Record<string, unknown>, purchaseBatchId: number | null = 7) {
  return {
    title: `[Batch #7] ${REST_EN}`,
    title_key: "quarantine_rest",
    title_args: { day: 1, ...args },
    purchase_batch_id: purchaseBatchId,
  };
}

describe("feeding-fu-05 (independent): the rest duty's late-pregnant clause", () => {
  it("falls back to the duty's own batch link and keeps the clause", () => {
    expect(resolveTaskTitle(restDuty({ late_pregnant_tags: ["B7-02"] }), "en")).toBe(
      `[Batch #7] ${REST_EN} — late pregnant: B7-02; ask the vet about concentrate`,
    );
  });

  it("renders the clause without a batch at all", () => {
    expect(resolveTaskTitle(restDuty({ late_pregnant_tags: ["G-9"] }, null), "en")).toBe(
      `${REST_EN} — late pregnant: G-9; ask the vet about concentrate`,
    );
  });

  it("renders exactly one clause, in Telugu only, for a Telugu reader", () => {
    const title = resolveTaskTitle(
      restDuty({ batch_id: 7, late_pregnant_tags: ["B7-01", "B7-04", "B7-09"] }),
      "te",
    );
    expect(title).toBe(
      `[బ్యాచ్ #7] ${REST_TE} — చివరి దశ చూడి: B7-01, B7-04, B7-09; దాణా గురించి పశువైద్యుడిని అడగండి`,
    );
    expect(title.split("చివరి దశ చూడి")).toHaveLength(2);
    expect(title).not.toMatch(/late pregnant|concentrate|\{tags\}/);
  });

  it("renders a placeholder-looking tag as text", () => {
    const title = resolveTaskTitle(
      restDuty({ batch_id: 7, late_pregnant_tags: ["{batch_id}"] }),
      "en",
    );
    expect(title).toContain("late pregnant: {batch_id}; ask the vet");
    expect(title.startsWith("[Batch #7] ")).toBe(true);
  });

  it("never dumps the list into another duty's title", () => {
    const inspection = {
      title: `[Batch #7] ${en["taskGen.quarantine_arrival_inspection"]}`,
      title_key: "quarantine_arrival_inspection",
      title_args: { batch_id: 7, late_pregnant_tags: ["B7-01", "B7-02"] },
      purchase_batch_id: 7,
    };
    for (const language of ["en", "te"] as const) {
      const title = resolveTaskTitle(inspection, language);
      expect(title).not.toMatch(/B7-01|late_pregnant|\[object|చివరి దశ చూడి|late pregnant/);
    }
  });

  it("ignores a list of non-strings or an object in place of the list", () => {
    for (const late_pregnant_tags of [[1, 2], [{ tag: "B7-01" }], { 0: "B7-01" }, null]) {
      const title = resolveTaskTitle(restDuty({ batch_id: 7, late_pregnant_tags }), "en");
      expect(title).toBe(`[Batch #7] ${REST_EN}`);
    }
  });
});
