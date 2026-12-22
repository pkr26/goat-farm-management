/**
 * kidding-litter-and-colostrum independent verification (tester, round 1).
 *
 * Every string this cluster added or changed must carry, in Telugu, the same
 * placeholders and the same clinical figures as the English (a dose of
 * 20 mg/kg, 5,000 oocysts, 400 eggs, 7 and 28 days, 2 ml): a worker reading
 * the Telugu tablet acts on those numbers. The duty titles render from their
 * keys in both languages without leaking a raw argument (the problem window's
 * `toltrazuril` flag), and a date argument is a date in the reader's language.
 */

import { describe, expect, it } from "vitest";

import { formatDate } from "@/lib/format";
import en, { type MessageKey } from "@/lib/i18n/en";
import te from "@/lib/i18n/te";

import { resolveTaskTitle } from "./task-title";

const TELUGU = /[\u0C00-\u0C7F]/u;
const TE = te as Partial<Record<MessageKey, string>>;

/** Every catalog key kidding-litter-and-colostrum added or reworded. */
const CLUSTER_KEYS: readonly MessageKey[] = [
  "taskGen.kid_coccidiosis_check",
  "taskGen.kid_coccidiosis_check_problem_window",
  "taskGen.kid_weaning_parasite_check",
  "taskGen.kid_early_et",
  "taskGen.kid_early_et_booster",
  "taskGen.post_kidding_et_tt",
  "taskGen.post_kidding_tt",
  "taskGen.dry_off_udder_check",
  "health.form.kidEarlyEtNextDueHint",
  "kidding.history.damEtBoosted",
  "kidding.history.damEtNotBoosted",
  "kidding.history.damTtBoosted",
  "kidding.history.damTtNotBoosted",
  "kidding.history.etProtected",
  "kidding.history.etUnprotected",
  "kidding.history.coccidiosisConfirmed",
  "kidding.coccidiosis.open",
  "kidding.coccidiosis.title",
  "kidding.coccidiosis.description",
  "kidding.coccidiosis.dateLabel",
  "kidding.coccidiosis.save",
  "kidding.coccidiosis.withdraw",
  "kidding.coccidiosis.withdrawHint",
  "kidding.coccidiosis.saved",
  "kidding.coccidiosis.withdrawn",
  "kidding.coccidiosis.validation.required",
  "kidding.coccidiosis.validation.beforeBirth",
  "kidding.coccidiosis.validation.future",
  "kidding.dialog.colostrumHint",
];

function placeholders(text: string): string[] {
  return [...text.matchAll(/\{([a-zA-Z_]+)\}/g)].map((match) => match[1]).sort();
}

/** The figures a string states (5,000 stays one figure). */
function figures(text: string): string[] {
  const withoutPlaceholders = text.replace(/\{[a-zA-Z_]+\}/g, "");
  return [...withoutPlaceholders.matchAll(/\d+(?:,\d{3})*/g)].map((match) => match[0]).sort();
}

describe("the cluster's Telugu strings say what the English says", () => {
  it.each(CLUSTER_KEYS)("%s is in Telugu, with the English placeholders and figures", (key) => {
    const english = en[key];
    const telugu = TE[key];
    expect(telugu, key).toBeDefined();
    expect(telugu).toMatch(TELUGU);
    expect(placeholders(telugu as string)).toEqual(placeholders(english));
    expect(figures(telugu as string)).toEqual(figures(english));
  });
});

describe("the kidding's duty titles from their keys", () => {
  it("a check outside a problem window renders the sample rule, never the flag", () => {
    const task = {
      title: "fallback",
      title_key: "kid_coccidiosis_check",
      title_args: { tag: "G-7", due_date: "2027-03-29", toltrazuril: false },
    };
    const english = resolveTaskTitle(task, "en");
    expect(english).toBe(en["taskGen.kid_coccidiosis_check"].replace("{tag}", "G-7"));
    expect(english).not.toMatch(/false|toltrazuril/);
    const telugu = resolveTaskTitle(task, "te");
    expect(telugu).toBe((TE["taskGen.kid_coccidiosis_check"] as string).replace("{tag}", "G-7"));
    expect(telugu).not.toMatch(/false|toltrazuril/i);
  });

  it("the problem window's check states the toltrazuril dose in both languages", () => {
    const task = {
      title: "fallback",
      title_key: "kid_coccidiosis_check",
      title_args: { tag: "G-9", due_date: "2027-03-29", toltrazuril: true },
    };
    const english = resolveTaskTitle(task, "en");
    expect(english).toContain("G-9's litter at 4 weeks");
    // Re-baselined by the verification round 1 repair (register
    // LITTER-CHECKS: toltrazuril once, for kids up to 6 weeks and 20 kg).
    expect(english).toContain("toltrazuril 20 mg/kg once, kids to 6 weeks/20 kg");
    const telugu = resolveTaskTitle(task, "te");
    expect(telugu).toContain("G-9");
    expect(telugu).toContain("టోల్ట్రాజురిల్");
    expect(telugu).toContain("20");
    expect(telugu).not.toMatch(/\{|\}|true/);
  });

  it("the quarantine booster names its first dose's date in the reader's language", () => {
    const task = {
      title: "fallback",
      title_key: "kid_early_et_booster",
      title_args: {
        tag: "B3-01-K1",
        dam_tag: "B3-01",
        dose_date: "2027-02-17",
        due_date: "2027-03-17",
      },
    };
    expect(resolveTaskTitle(task, "en")).toBe(
      `Early ET booster for a kid in quarantine: B3-01-K1 (B3-01's litter), first dose ${formatDate("2027-02-17", "en")} — 2 ml under the skin`,
    );
    const telugu = resolveTaskTitle(task, "te");
    expect(telugu).toContain(formatDate("2027-02-17", "te"));
    expect(telugu).not.toContain("2027-02-17");
  });

  it("a dam's owed doses and udder checks keep their tags and day counts in Telugu", () => {
    const owed = {
      title: "fallback",
      title_key: "post_kidding_et_tt",
      title_args: { tag: "G-11", kidding_date: "2027-03-01", due_date: "2027-03-15" },
    };
    const telugu = resolveTaskTitle(owed, "te");
    expect(telugu).toContain("G-11");
    expect(telugu).toContain("ET + TT");
    expect(telugu).not.toMatch(/\{|\}/);
    const udder = {
      title: "fallback",
      title_key: "dry_off_udder_check",
      title_args: { tag: "G-11", day: 14, days: 14, due_date: "2027-03-15" },
    };
    expect(resolveTaskTitle(udder, "en")).toContain("day 14 of 14");
    expect(resolveTaskTitle(udder, "te")).toContain("14 రోజుల్లో 14వ రోజు");
  });
});
