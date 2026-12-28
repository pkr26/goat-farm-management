/**
 * quarantine-v2 round A: the independent tester's checks of how the health
 * form reads a quarantine step from its key (task-prefill.ts).
 *
 * - A goat-list step's title ends in tags; a tag that spells a vaccine
 *   ("ET-4", "TT-2", "PPR-9") never changes what the step gives.
 * - Only the four quarantine ET + TT steps are one combined vial (and take a
 *   one-vaccine record); the tetanus and ET follow-ups are one vaccine each.
 * - A drench step prefills no product (the four drugs are chosen at record
 *   time) and names Deworming.
 */

import { describe, expect, it } from "vitest";

import type { TaskOut } from "@/api/generated/models";

import {
  QUARANTINE_BOOSTER_STEP_KEYS,
  QUARANTINE_DRENCH_STEP_KEYS,
  QUARANTINE_PARTIAL_ET_TT_KEYS,
  QUARANTINE_STEP_TARGETS,
  combinedDutyComponents,
  isCombinedProductDuty,
  taskPrefill,
} from "./task-prefill";

function step(key: string, title: string, category: TaskOut["category"]): TaskOut {
  return {
    id: 9, title, title_key: key, title_args: { batch_id: 3, tags: ["ET-4", "TT-2", "PPR-9"] },
    due_date: "2027-03-18", status: "PENDING", category, auto_generated: true, animal_id: null,
    purchase_batch_id: 3, breeding_record_id: null, assigned_role_id: null, assigned_user_id: null,
    recur_days: null, recurring_series_id: null, completed_by_id: null, completed_at: null,
    verified_by_id: null, verified_at: null, verification_note: null, skipped_by_id: null,
    skipped_at: null, skip_reason: null, rejected_by_id: null, rejected_at: null,
    created_at: "2027-03-01T00:00:00Z", created_by_id: null,
    action_url: "/health/new?task_id=9&purchase_batch_id=3",
  };
}

describe("a quarantine step is read by its key (quarantine-v2)", () => {
  it("never reads a vaccine out of a goat list's tags", () => {
    const ppr = step(
      "quarantine_catch_up_ppr",
      "[Batch #3] PPR catch-up in quarantine (live, 1 ml under the skin): ET-4, TT-2, PPR-9",
      "VACCINE",
    );
    expect(isCombinedProductDuty(ppr)).toBe(false);
    expect(combinedDutyComponents(ppr)).toBeNull();
    expect(taskPrefill(ppr).disease_target).toBe("PPR");
    const tetanus = step(
      "quarantine_tt_follow_up",
      "[Batch #3] Tetanus (TT) follow-up in quarantine (her last dose had no tetanus): ET-4, TT-2",
      "VACCINE",
    );
    expect(isCombinedProductDuty(tetanus)).toBe(false);
    expect(taskPrefill(tetanus).disease_target).toBe("Tetanus (TT)");
    const et = step(
      "quarantine_et_follow_up",
      "[Batch #3] ET follow-up in quarantine (her last dose had no ET): TT-2",
      "VACCINE",
    );
    expect(isCombinedProductDuty(et)).toBe(false);
    expect(taskPrefill(et).disease_target).toBe("Enterotoxaemia (ET)");
  });

  it("makes only the four ET + TT steps one combined vial", () => {
    for (const [key, target] of Object.entries(QUARANTINE_STEP_TARGETS)) {
      const duty = step(key, `[Batch #3] step ${key}: G-1`, key.includes("deworm") || key.includes("drench") ? "DEWORMING" : "VACCINE");
      expect(isCombinedProductDuty(duty), key).toBe(QUARANTINE_PARTIAL_ET_TT_KEYS.has(key));
      if (QUARANTINE_PARTIAL_ET_TT_KEYS.has(key)) {
        expect(target, key).toBe("Enterotoxaemia (ET) + Tetanus (TT)");
        expect(combinedDutyComponents(duty), key).not.toBeNull();
      }
    }
    expect([...QUARANTINE_PARTIAL_ET_TT_KEYS].sort()).toEqual([
      "quarantine_catch_up_et",
      "quarantine_catch_up_et_booster",
      "quarantine_et_booster",
      "quarantine_et_dose1",
    ]);
  });

  it("prefills no drench product and names Deworming on every drench step", () => {
    for (const key of QUARANTINE_DRENCH_STEP_KEYS) {
      const prefill = taskPrefill(step(key, `[Batch #3] Day 4: fenbendazole, levamisole: ${key}`, "DEWORMING"));
      expect(prefill.disease_target, key).toBe("Deworming");
      expect(prefill.product_name, key).toBeUndefined();
      expect(QUARANTINE_STEP_TARGETS[key], key).toBe("Deworming");
    }
    for (const key of QUARANTINE_BOOSTER_STEP_KEYS) {
      expect(Object.hasOwn(QUARANTINE_STEP_TARGETS, key), key).toBe(true);
      expect(QUARANTINE_DRENCH_STEP_KEYS.has(key), key).toBe(false);
    }
  });
});
