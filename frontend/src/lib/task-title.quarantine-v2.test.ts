/**
 * quarantine-v2 round A (QV-F01 part): the protocol v2's duty titles. Every
 * step of the backend's QUARANTINE_STEPS (scheduled, made by a result, or a
 * goat list) leads with its batch label; a goat list names its goats from
 * title_args.tags; the arrival check after a long hot journey carries the
 * vet's two checks; the record form's args never reach the text; and the
 * vet's looks at one goat name her, not the batch.
 */

import { describe, expect, it } from "vitest";

import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { BATCH_DUTY_KEYS, GOAT_LIST_KEYS, resolveTaskTitle } from "./task-title";

const GOAT_LISTS = [
  "quarantine_drench_catch_up",
  "quarantine_catch_up_ppr",
  "quarantine_catch_up_goat_pox",
  "quarantine_catch_up_fmd",
  "quarantine_catch_up_fmd_booster",
  "quarantine_catch_up_et",
  "quarantine_catch_up_et_booster",
  "quarantine_catch_up_hs",
  "quarantine_tt_follow_up",
  "quarantine_et_follow_up",
  // quarantine-v2 round B: the goat-list steps the arrival check and results create.
  "quarantine_skin_repeat_late",
  "quarantine_skin_scraping",
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_blood_smear",
  "quarantine_tick_fever_treatment",
  "quarantine_redrench_counts",
  "quarantine_count_catch_up",
  "quarantine_resample",
  "quarantine_rescan",
  "quarantine_brucellosis_rbpt",
  "quarantine_brucellosis_confirm",
  "quarantine_brucellosis_reconfirm",
  "quarantine_brucellosis_retest",
  "quarantine_johnes_retest",
] as const;

function goatList(key: string, args: Record<string, unknown>) {
  return { title: `[Batch #7] fallback ${key}: G-1`, title_key: key, title_args: { batch_id: 7, day: 18, ...args } };
}

describe("the protocol v2's duty titles (quarantine-v2)", () => {
  it("labels every goat-list key with its batch and names every goat it lists", () => {
    expect([...GOAT_LIST_KEYS].sort()).toEqual([...GOAT_LISTS].sort());
    for (const key of GOAT_LISTS) {
      expect(BATCH_DUTY_KEYS.has(key), key).toBe(true);
      const duty = goatList(key, { animal_ids: [3, 9], tags: ["B7-03", "B7-09"] });
      const english = resolveTaskTitle(duty, "en");
      const telugu = resolveTaskTitle(duty, "te");
      expect(english.startsWith("[Batch #7] "), english).toBe(true);
      expect(english.endsWith(": B7-03, B7-09"), english).toBe(true);
      expect(telugu.startsWith("[బ్యాచ్ #7] "), telugu).toBe(true);
      expect(telugu.endsWith(": B7-03, B7-09"), telugu).toBe(true);
      for (const rendered of [english, telugu]) {
        expect(rendered, key).not.toMatch(/\{\w+\}|animal_ids|\[3, 9\]|3,9/);
      }
    }
  });

  it("renders a goat list without a list of tags as the payload's own title", () => {
    for (const tags of [undefined, null, 5, [1, 2], { tag: "B7-03" }]) {
      const duty = goatList("quarantine_catch_up_ppr", { tags });
      expect(resolveTaskTitle(duty, "te"), JSON.stringify(tags)).toBe(duty.title);
    }
  });

  it("never prints the record form's args", () => {
    const duty = {
      title: "fallback",
      title_key: "quarantine_drench_catch_up",
      title_args: {
        batch_id: 7,
        tags: ["B7-03"],
        animal_ids: [3],
        not_drinking_ids: [3],
        late_drench: true,
        drench_later_ids: [4],
      },
    };
    for (const language of ["en", "te"] as const) {
      const rendered = resolveTaskTitle(duty, language);
      expect(rendered).not.toMatch(/true|\[3\]|\[4\]|late_drench|not_drinking/);
    }
    const drench = {
      title: "fallback",
      title_key: "quarantine_deworm",
      title_args: { batch_id: 7, day: 4, drench_later_ids: [4, 5] },
    };
    expect(resolveTaskTitle(drench, "en")).toBe(`[Batch #7] ${en["taskGen.quarantine_deworm"]}`);
  });

  it("adds the vet's two checks to the arrival check after a long hot journey, inside the batch label", () => {
    const arrival = (args: Record<string, unknown>) => ({
      title: "fallback",
      title_key: "quarantine_arrival_inspection",
      title_args: { batch_id: 7, day: 1, ...args },
    });
    expect(resolveTaskTitle(arrival({ long_hot_journey: true }), "en")).toBe(
      `[Batch #7] ${en["taskGen.quarantine_arrival_inspection"]}${en["taskGen.quarantine_arrival_long_hot_journey"]}`,
    );
    expect(resolveTaskTitle(arrival({ long_hot_journey: true }), "te")).toBe(
      `[బ్యాచ్ #7] ${te["taskGen.quarantine_arrival_inspection"]}${te["taskGen.quarantine_arrival_long_hot_journey"]}`,
    );
    for (const value of [undefined, false, "true", 1]) {
      expect(resolveTaskTitle(arrival({ long_hot_journey: value }), "en"), String(value)).toBe(
        `[Batch #7] ${en["taskGen.quarantine_arrival_inspection"]}`,
      );
    }
    expect(en["taskGen.quarantine_arrival_long_hot_journey"]).toContain("days 4 and 11");
  });

  it("names the goat in the vet's looks, with no batch label, and each owed item in Telugu", () => {
    const notDrinking = {
      title: "fallback",
      title_key: "quarantine_not_drinking_vet",
      title_args: { tag: "B7-03", batch_id: 7, due_date: "2027-03-05" },
      purchase_batch_id: 7,
    };
    expect(BATCH_DUTY_KEYS.has("quarantine_not_drinking_vet")).toBe(false);
    expect(resolveTaskTitle(notDrinking, "en")).toBe(
      "Vet: B7-03 in quarantine has not drunk on two drench days — a hospital-pen case: see her today; she is drenched once she drinks",
    );
    const unplanned = {
      title: "fallback",
      title_key: "quarantine_unplanned_dose_vet",
      title_args: {
        tag: "B7-09",
        programmes: ["Enterotoxaemia (ET)", "ET booster", "FMD booster"],
        batch_id: 7,
        last_date: "2027-05-14",
        due_date: "2027-03-12",
      },
    };
    const telugu = resolveTaskTitle(unplanned, "te");
    expect(telugu).toContain(te["taskGen.programme.et"]!);
    expect(telugu).toContain(te["taskGen.programme.et_booster"]!);
    expect(telugu).toContain(te["taskGen.programme.fmd_booster"]!);
    expect(telugu).not.toMatch(/ET booster|FMD booster|\{\w+\}|2027-05-14|\[బ్యాచ్/);
    expect(resolveTaskTitle(unplanned, "en")).toBe(
      "Vet: B7-09 in quarantine owes Enterotoxaemia (ET), ET booster, FMD booster and no handling day by 14 May 2027 can give it — decide her doses",
    );
  });
});
