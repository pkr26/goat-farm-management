/**
 * kidding-litter-and-colostrum: the duties a kidding puts on the board render
 * in both languages from their keys and args, a coccidiosis problem window's
 * 4-week check renders its toltrazuril variant, and the health form's
 * prefill reads each kidding vaccine duty by its key (a tag after the fixed
 * phrase, such as "TT-2", never makes a kid's ET a combined ET + TT dose).
 */

import { describe, expect, it } from "vitest";

import type { TaskOut } from "@/api/generated/models";
import {
  combinedDutyComponents,
  isCombinedProductDuty,
  taskPrefill,
} from "@/app/(app)/health/task-prefill";
import te from "@/lib/i18n/te";
import { resolveTaskTitle } from "@/lib/task-title";

const TELUGU = /[\u0C00-\u0C7F]/u;

describe("the kidding's duty titles", () => {
  it("renders a kid's early ET with the kid and its dam", () => {
    const task = {
      title: "fallback",
      title_key: "kid_early_et",
      title_args: { tag: "G-7-K1", dam_tag: "G-7", due_date: "2027-02-27" },
    };
    expect(resolveTaskTitle(task, "en")).toBe(
      "Early ET for a kid without colostral protection: G-7-K1 (G-7's litter), 7 days old — 2 ml under the skin; booster dated 28 days later",
    );
    const telugu = resolveTaskTitle(task, "te");
    expect(telugu).toMatch(TELUGU);
    expect(telugu).toContain("G-7-K1");
    expect(telugu).toContain("(G-7 పిల్ల)");
  });

  it("renders the quarantine booster with the first dose's date", () => {
    const task = {
      title: "fallback",
      title_key: "kid_early_et_booster",
      title_args: { tag: "K-1", dam_tag: "B3-01", dose_date: "2027-02-11", due_date: "2027-03-11" },
    };
    expect(resolveTaskTitle(task, "en")).toContain("first dose 11 Feb 2027");
    expect(resolveTaskTitle(task, "te")).toContain("మొదటి డోసు");
  });

  it("renders the doses a dam owes after kidding and her udder checks", () => {
    const args = { tag: "G-9", kidding_date: "2027-02-20", due_date: "2027-03-15" };
    expect(
      resolveTaskTitle({ title: "x", title_key: "post_kidding_et_tt", title_args: args }, "en"),
    ).toBe(
      "ET + TT after kidding: G-9 — her ET course is not complete: one ET + TT dose, 2 ml under the skin",
    );
    expect(
      resolveTaskTitle({ title: "x", title_key: "post_kidding_tt", title_args: args }, "te"),
    ).toContain("ధనుర్వాతం టాక్సాయిడ్");
    const udder = {
      title: "x",
      title_key: "dry_off_udder_check",
      title_args: { tag: "G-9", day: 3, days: 14, due_date: "2027-02-23" },
    };
    expect(resolveTaskTitle(udder, "en")).toContain("Drying-off udder check: G-9, day 3 of 14");
    expect(resolveTaskTitle(udder, "te")).toContain("14 రోజుల్లో 3వ రోజు");
  });

  // Re-baselined by the verification round 1 repair (register LITTER-CHECKS:
  // toltrazuril once, for kids up to 6 weeks and 20 kg not yet treated,
  // otherwise amprolium): the flagged check is per kid, never "every kid".
  it("renders the problem window's check with the per-kid toltrazuril", () => {
    const plain = {
      title: "x",
      title_key: "kid_coccidiosis_check",
      title_args: { tag: "G-7", due_date: "2027-03-20" },
    };
    const problem = { ...plain, title_args: { ...plain.title_args, toltrazuril: true } };
    expect(resolveTaskTitle(plain, "en")).toContain("watery/bloody scours");
    expect(resolveTaskTitle(plain, "en")).not.toContain("toltrazuril");
    expect(resolveTaskTitle(problem, "en")).toBe(
      "Kid coccidiosis check: G-7's litter at 4 weeks — problem window: toltrazuril 20 mg/kg once, kids to 6 weeks/20 kg not yet treated; pooled dung; scours: fluids, amprolium if no toltrazuril",
    );
    expect(resolveTaskTitle(problem, "te")).toContain(te["taskGen.kid_coccidiosis_check_problem_window"]!.slice(0, 20));
    expect(resolveTaskTitle(problem, "te")).not.toContain("true");
  });
});

function vaccineDuty(title_key: string, title: string): TaskOut {
  return {
    id: 5,
    title,
    title_key,
    title_args: {},
    category: "VACCINE",
    animal_id: 11,
    purchase_batch_id: null,
  } as unknown as TaskOut;
}

describe("the health form's prefill of a kidding vaccine duty", () => {
  it("prefills each duty's vaccine by its key", () => {
    expect(
      taskPrefill(
        vaccineDuty("kid_early_et", "Early ET for a kid without colostral protection: TT-2 (G-1's litter)"),
      ),
    ).toEqual({ disease_target: "Enterotoxaemia (ET)" });
    expect(taskPrefill(vaccineDuty("kid_early_et_booster", "Early ET booster: K"))).toEqual({
      disease_target: "Enterotoxaemia (ET)",
    });
    expect(taskPrefill(vaccineDuty("post_kidding_et_tt", "ET + TT after kidding: G-9"))).toEqual({
      disease_target: "Enterotoxaemia (ET) + Tetanus (TT)",
    });
    expect(taskPrefill(vaccineDuty("post_kidding_tt", "Tetanus (TT) after kidding: ET-4"))).toEqual({
      disease_target: "Tetanus (TT)",
    });
  });

  it("ticks both vaccines only for the dam's ET + TT, whatever a tag says", () => {
    const kid = vaccineDuty(
      "kid_early_et",
      "Early ET for a kid without colostral protection: TT-2 (G-1's litter)",
    );
    expect(isCombinedProductDuty(kid)).toBe(false);
    expect(combinedDutyComponents(kid)).toBeNull();
    expect(isCombinedProductDuty(vaccineDuty("post_kidding_tt", "Tetanus (TT) after kidding: ET-4"))).toBe(false);
    expect(isCombinedProductDuty(vaccineDuty("post_kidding_et_tt", "ET + TT after kidding: G-9"))).toBe(true);
  });
});
