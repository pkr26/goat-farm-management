/**
 * hfu-02: the catch-up round a purchase batch's release issues renders in
 * the worker's language, names its batch inline the way the backend's
 * English title does, and its vaccines through the programme glossary.
 */

import { describe, expect, it } from "vitest";

import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { BATCH_DUTY_KEYS, programmeLabel, resolveTaskTitle } from "@/lib/task-title";

const catchUp = {
  title:
    "Catch-up after quarantine (batch #12): CCPP, Haemorrhagic Septicaemia (HS) — the herd had " +
    "this vaccine while the batch was in quarantine; listed animals only",
  title_key: "quarantine_release_catch_up_round",
  title_args: {
    batch_id: 12,
    components: ["CCPP", "Haemorrhagic Septicaemia (HS)"],
    min_age_months: null,
    source_task_ids: [3, 9],
    due_date: "2026-02-03",
  },
  purchase_batch_id: null,
};

describe("quarantine catch-up round title (hfu-02)", () => {
  it("renders the backend's English title from the catalog", () => {
    expect(resolveTaskTitle(catchUp, "en")).toBe(catchUp.title);
  });

  it("renders in Telugu with the batch number and the glossary's vaccine names", () => {
    const rendered = resolveTaskTitle(catchUp, "te");
    expect(rendered).not.toBe(catchUp.title);
    expect(rendered).toContain("(బ్యాచ్ #12)");
    expect(rendered).toContain(`CCPP, ${programmeLabel("Haemorrhagic Septicaemia (HS)", "te")}`);
    expect(rendered).toContain("గొంతువాపు (HS)");
    expect(rendered).toContain("మందకు");
    expect(rendered).toContain("లిస్టులోని మేకలకు మాత్రమే");
    expect(rendered).not.toMatch(/\{[a-z_]+\}/);
  });

  it("is not a protocol duty, so it takes no second batch prefix", () => {
    expect(BATCH_DUTY_KEYS.has("quarantine_release_catch_up_round")).toBe(false);
    expect(resolveTaskTitle(catchUp, "en").startsWith("[")).toBe(false);
    expect(resolveTaskTitle(catchUp, "te").startsWith("[")).toBe(false);
  });

  it("keeps its placeholders in both catalogs", () => {
    const english = en["taskGen.quarantine_release_catch_up_round"];
    const telugu = te["taskGen.quarantine_release_catch_up_round"] ?? "";
    for (const placeholder of ["{batch_id}", "{components}"]) {
      expect(english).toContain(placeholder);
      expect(telugu).toContain(placeholder);
    }
  });
});
