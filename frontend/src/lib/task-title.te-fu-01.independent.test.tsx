/**
 * te-fu-01 independent verification (round 1): the duty titles a worker acts
 * on, rendered through resolveTaskTitle from the payloads the backend sends
 * (services/breeding.py, services/health.py).
 *
 * The Farm Manager packs the birthing kit from its title, so the scissors
 * must read as disinfected, not merely cleaned. The day-100 pen move raises
 * the concentrate share (PREGNANCY_LATE feeds LACTATING_60_40), so it is more
 * దాణా, not more fodder. A kid too young for its first doses may wait
 * several months, so the round says later months, not next month, for every
 * month and age the sweep can send. The kidding-watch heading is the same on
 * both watch duties, so one change renames both.
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import { translate } from "@/lib/i18n";

import { programmeLabel, resolveTaskTitle, type TaskTitleSource } from "./task-title";

const TAG = "NZB-031";
const KIDDING_DATE = "2027-03-14";

const BIRTHING_KIT: TaskTitleSource = {
  title: `Birthing kit check: ${TAG} due 14-03 — 7% iodine+cup, towels, disinfected scissors, lubricant, gloves, lamp, thermometer, tube+syringe, colostrum+electrolytes, weigh sling, ear tags+applicator`,
  title_key: "birthing_kit_check",
  title_args: { tag: TAG, kidding_date: KIDDING_DATE, due_date: "2027-03-07" },
};

const PREGNANCY_LATE: TaskTitleSource = {
  title: `Move ${TAG} to PREGNANCY_LATE (gestation day 100 — ration step-up)`,
  title_key: "move_to_pregnancy_late",
  title_args: { tag: TAG, due_date: "2027-01-23" },
};

function kiddingWatch(daysBefore: number): TaskTitleSource {
  return {
    title: `Kidding watch: ${TAG} (due 14-03) — check udder fill, tail-head ligaments, vulva discharge`,
    title_key: "kidding_watch",
    title_args: {
      tag: TAG,
      kidding_date: KIDDING_DATE,
      days_before: daysBefore,
      due_date: "2027-03-10",
    },
  };
}

function firstDose(ageMonths: number, month: string, components: string[]): TaskTitleSource {
  return {
    title: `Kids' first vaccinations at ${ageMonths} months (${month} 2027): ${components.join(", ")}`,
    title_key: "young_stock_first_dose_round",
    title_args: { age_months: ageMonths, month, year: 2027, components },
  };
}

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

describe("the birthing kit the Farm Manager packs", () => {
  it("asks for disinfected scissors in Telugu, as the English does", () => {
    const telugu = resolveTaskTitle(BIRTHING_KIT, "te");
    expect(resolveTaskTitle(BIRTHING_KIT, "en")).toContain("disinfected scissors");
    expect(telugu).toContain("క్రిమిసంహారక మందుతో శుభ్రం చేసిన కత్తెర");
    // The scissors are not merely 'cleaned' any more.
    expect(telugu).not.toMatch(/, శుభ్రం చేసిన కత్తెర/);
    // The kit still lists every item, with the tag and the kidding date filled in.
    expect(telugu).toContain(TAG);
    expect(telugu).not.toMatch(/\{[a-z_]+\}/);
    const items = (title: string) => title.slice(title.indexOf("7%")).split(", ").length;
    expect(items(telugu)).toBe(items(resolveTaskTitle(BIRTHING_KIT, "en")));
    expect(items(telugu)).toBe(11);
  });

  it("uses the same disinfect word as the stall and shed duties", () => {
    const word = "క్రిమిసంహార";
    expect(resolveTaskTitle(BIRTHING_KIT, "te")).toContain(word);
    expect(translate("te", "taskGen.kidding_stall_cleanout", { tag: TAG })).toContain(word);
    expect(translate("te", "taskGen.shed_disinfection_round")).toContain(word);
  });
});

describe("the day-100 move to the late-pregnancy pen", () => {
  it("calls the step-up more concentrate, with the pen named in words", () => {
    const telugu = resolveTaskTitle(PREGNANCY_LATE, "te");
    expect(telugu).toBe(
      `${TAG} ను ${enumLabel("bucket", "PREGNANCY_LATE", "te")} దొడ్డికి మార్చండి (గర్భం 100వ రోజు — దాణా పెంపు)`,
    );
    expect(telugu).not.toContain("పశుగ్రాసం");
    expect(resolveTaskTitle(PREGNANCY_LATE, "en")).toBe(
      `Move ${TAG} to Pregnancy B (gestation day 100 — ration step-up)`,
    );
  });

  it("names concentrate with the same word the ration screens use", () => {
    // దాణా is concentrate throughout the feeding copy (frontend-01 glossary).
    expect(translate("te", "taskGen.move_to_pregnancy_late", { tag: TAG, bucket: "x" })).toContain(
      "దాణా",
    );
    // quarantine-v2 re-baseline (R6): the rest duty no longer names
    // concentrate (it points to the feeding plan); its late-pregnant clause
    // still does, in the same word.
    expect(translate("te", "taskGen.quarantine_rest", { tag: TAG })).toContain("మేత ప్రణాళికలో");
    expect(translate("te", "taskGen.quarantine_rest_late_pregnant", { tags: TAG })).toContain("దాణా");
  });
});

describe("the kids' first-dose round", () => {
  it.each(MONTHS)("sends a too-young kid to a later month's round in %s", (month) => {
    for (const age of [3, 4]) {
      const telugu = resolveTaskTitle(firstDose(age, month, ["FMD", "PPR", "Goat Pox"]), "te");
      expect(telugu).toContain("తర్వాతి నెలల రౌండ్లలో వేస్తారు");
      expect(telugu).not.toContain("తర్వాతి నెల రౌండ్‌లో");
      expect(telugu).toContain(`${age} నెలల మొదటి టీకాలు`);
      expect(telugu).not.toContain(month);
      expect(telugu).not.toMatch(/\{[a-z_]+\}/);
    }
  });

  it("names Goat Pox as మేకల మశూచి on the round and in the purchase batch hint", () => {
    const telugu = resolveTaskTitle(firstDose(3, "May", ["Goat Pox"]), "te");
    expect(programmeLabel("Goat Pox", "te")).toContain("మేకల మశూచి");
    expect(telugu).toContain(programmeLabel("Goat Pox", "te"));
    const hint = translate("te", "purchases.dialog.createAnimalsHint");
    expect(hint).toContain("మేకల మశూచి");
    expect(hint).not.toContain("మచ్చలు");
    // The protocol keeps its eleven steps in the same order as the English.
    const steps = (text: string) => text.split("→").length;
    expect(steps(hint)).toBe(steps(translate("en", "purchases.dialog.createAnimalsHint")));
    expect(hint.indexOf("ET+TT")).toBeLessThan(hint.indexOf("మేకల మశూచి"));
    expect(hint.indexOf("మేకల మశూచి")).toBeLessThan(hint.indexOf("FMD"));
  });
});

describe("the kidding-watch duties", () => {
  it("head the daily watch and the due-day watch with the same words, so they change together", () => {
    const daily = resolveTaskTitle(kiddingWatch(3), "te");
    const dueDay = resolveTaskTitle(kiddingWatch(0), "te");
    expect(daily).not.toBe(dueDay);
    const heading = (title: string) => title.slice(0, title.indexOf(":"));
    expect(heading(daily)).toBe(heading(dueDay));
    expect(heading(daily)).toBe("పిల్లల గమనింపు");
    // The duty chip is still the paired label the packet flags.
    expect(enumLabel("taskCategory", "KIDDING_WATCH", "te")).toBe("పిల్లల కోసం గమనింపు");
  });
});
