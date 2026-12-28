/**
 * health-fu-03: a pregnant arrival's pre-kidding ET + TT duty (and its
 * booster) says when her batch's day-20 ET + Tetanus falls within 14 days of
 * it (title_args.batch_et_due: give one dose), or when she had an ET dose in
 * the 14 days before it (title_args.recent_et_dose: ask the vet first).
 */

import { describe, expect, it } from "vitest";

import { formatDate } from "@/lib/format";
import te from "@/lib/i18n/te";

import { preKiddingEtClause, resolveTaskTitle } from "./task-title";

function fill(template: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce(
    (text, [key, value]) => text.split(`{${key}}`).join(String(value)),
    template,
  );
}

const BATCH_DUE = "2026-05-20";
const RECENT = "2026-05-15";

function preKidding(args: Record<string, unknown>, key = "pre_kidding_vaccine") {
  return {
    title: "Pre-kidding ET+TT vaccine: B12-03",
    title_key: key,
    title_args: { tag: "B12-03", due_date: "2026-05-21", ...args },
  };
}

describe("the pre-kidding ET + TT duty's ET clause (health-fu-03)", () => {
  it("names the batch's ET + Tetanus date, in English", () => {
    expect(resolveTaskTitle(preKidding({ batch_et_due: BATCH_DUE }), "en")).toBe(
      `Pre-kidding ET+TT vaccine: B12-03 (her batch's ET + Tetanus is due ${formatDate(BATCH_DUE, "en")}: give one dose)`,
    );
    expect(
      resolveTaskTitle(preKidding({ batch_et_due: BATCH_DUE }, "pre_kidding_vaccine_booster"), "en"),
    ).toBe(
      `Pre-kidding ET+TT vaccine booster: B12-03 (her batch's ET + Tetanus is due ${formatDate(BATCH_DUE, "en")}: give one dose)`,
    );
  });

  it("names it in Telugu", () => {
    expect(resolveTaskTitle(preKidding({ batch_et_due: BATCH_DUE }), "te")).toBe(
      fill(te["taskGen.pre_kidding_vaccine"] ?? "", { tag: "B12-03" })
        + fill(te["taskGen.pre_kidding_vaccine_batch_et"] ?? "", { date: formatDate(BATCH_DUE, "te") }),
    );
  });

  it("names a recent ET dose, in both languages", () => {
    expect(resolveTaskTitle(preKidding({ recent_et_dose: RECENT }), "en")).toBe(
      `Pre-kidding ET+TT vaccine: B12-03 (had ET on ${formatDate(RECENT, "en")}: ask the vet first)`,
    );
    expect(resolveTaskTitle(preKidding({ recent_et_dose: RECENT }), "te")).toBe(
      fill(te["taskGen.pre_kidding_vaccine"] ?? "", { tag: "B12-03" })
        + fill(te["taskGen.pre_kidding_vaccine_recent_et"] ?? "", { date: formatDate(RECENT, "te") }),
    );
  });

  it("lets the batch's date win and ignores anything but an ISO date", () => {
    expect(preKiddingEtClause(preKidding({ batch_et_due: BATCH_DUE, recent_et_dose: RECENT }), "en"))
      .toContain("her batch's ET + Tetanus");
    expect(resolveTaskTitle(preKidding({ batch_et_due: "soon" }), "en")).toBe(
      "Pre-kidding ET+TT vaccine: B12-03",
    );
    expect(resolveTaskTitle(preKidding({}), "en")).toBe("Pre-kidding ET+TT vaccine: B12-03");
  });

  it("is only for the pre-kidding duties", () => {
    expect(
      preKiddingEtClause(
        // quarantine-v2 re-baseline: the batch's ET + TT dose 1 step.
        { title_key: "quarantine_et_dose1", title_args: { batch_et_due: BATCH_DUE } },
        "en",
      ),
    ).toBe("");
  });
});
