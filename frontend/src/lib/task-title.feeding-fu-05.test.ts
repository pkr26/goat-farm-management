/**
 * feeding-fu-05 (D2): a doe recorded in quarantine at gestation day 100 or
 * more is named on her batch's arrival-rest duty (days 1–3: dry roughage
 * only, zero grain) in `title_args.late_pregnant_tags`. The duty renders the
 * taskGen.quarantine_rest_late_pregnant clause after its title, inside the
 * batch label, in English and Telugu. The English `title` the server sends
 * stays the protocol's own text.
 */

import { describe, expect, it } from "vitest";

import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { latePregnantTags, resolveTaskTitle } from "./task-title";

// quarantine-v2 re-baseline (R6): the rest duty points to the feeding plan.
const REST_EN =
  "Days 1–3: rest — stover to appetite, electrolyte or jaggery water; feed what the feeding plan shows";

function restDuty(args: Record<string, unknown>) {
  return {
    title: `[Batch #12] ${REST_EN}`,
    title_key: "quarantine_rest",
    title_args: { batch_id: 12, day: 1, due_date: "2026-12-06", ...args },
    purchase_batch_id: 12,
  };
}

describe("feeding-fu-05: the arrival-rest duty names its late-pregnant does", () => {
  it("renders the clause after the title, inside the batch label, in English", () => {
    expect(en["taskGen.quarantine_rest_late_pregnant"]).toBe(
      " — late pregnant: {tags}; ask the vet about concentrate",
    );
    expect(resolveTaskTitle(restDuty({ late_pregnant_tags: ["B12-01", "B12-03"] }), "en")).toBe(
      `[Batch #12] ${REST_EN} — late pregnant: B12-01, B12-03; ask the vet about concentrate`,
    );
  });

  it("renders the clause in Telugu", () => {
    expect(te["taskGen.quarantine_rest_late_pregnant"]).toBe(
      " — చివరి దశ చూడి: {tags}; దాణా గురించి పశువైద్యుడిని అడగండి",
    );
    expect(resolveTaskTitle(restDuty({ late_pregnant_tags: ["B12-01"] }), "te")).toBe(
      `[బ్యాచ్ #12] ${te["taskGen.quarantine_rest"]} — చివరి దశ చూడి: B12-01; దాణా గురించి పశువైద్యుడిని అడగండి`,
    );
  });

  it("renders no clause without late-pregnant does", () => {
    for (const args of [{}, { late_pregnant_tags: [] }, { late_pregnant_tags: ["", "  "] }]) {
      expect(resolveTaskTitle(restDuty(args), "en")).toBe(`[Batch #12] ${REST_EN}`);
    }
    expect(resolveTaskTitle(restDuty({ late_pregnant_tags: "B12-01" }), "en")).toBe(
      `[Batch #12] ${REST_EN}`,
    );
  });

  it("names each doe once and skips what is not a tag", () => {
    expect(latePregnantTags({ late_pregnant_tags: ["B12-01", 7, " B12-01 ", null, "B12-02"] })).toEqual([
      "B12-01",
      "B12-02",
    ]);
    expect(latePregnantTags(undefined)).toBeUndefined();
    expect(latePregnantTags({ late_pregnant_tags: [] })).toBeUndefined();
  });

  it("adds the clause to the rest duty only", () => {
    const deworm = {
      title: "[Batch #12] Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
      title_key: "quarantine_deworm",
      title_args: { batch_id: 12, late_pregnant_tags: ["B12-01"] },
    };
    expect(resolveTaskTitle(deworm, "en")).not.toContain("late pregnant");
  });

  it("keeps the server's English fallback for an unknown key", () => {
    const unknown = { ...restDuty({ late_pregnant_tags: ["B12-01"] }), title_key: "future_key" };
    expect(resolveTaskTitle(unknown, "en")).toBe(unknown.title);
  });
});
