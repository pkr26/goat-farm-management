/**
 * health-03 independent verification: young-stock round and litter-check
 * titles. The English catalog must reproduce the backend's fallback titles
 * byte for byte (services/cadence.py and services/kidding.py), and the Telugu
 * rendering must localize every programme name and the month.
 */

// dated-repeats-and-young-stock-guards re-baseline: the booster round is the
// 'Booster and repeat round' (register KNOWN-GAP: it also lists dated repeats).

import { describe, expect, it } from "vitest";

import { programmeLabel, resolveTaskTitle } from "./task-title";

const TELUGU = /[ఀ-౿]/;

function firstDose(components: string[], ageMonths: number, month: string, year: number) {
  return {
    title: `Kids' first vaccinations at ${ageMonths} months (${month} ${year}): ${components.join(", ")} — listed kids only (younger kids get theirs in a later month's round)`,
    title_key: "young_stock_first_dose_round",
    title_args: {
      components,
      age_months: ageMonths,
      month,
      year,
      due_date: `${year}-01-01`,
    },
  };
}

function booster(component: string, month: string, year: number) {
  return {
    title: `Booster and repeat round (${month} ${year}): ${component} — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)`,
    title_key: "young_stock_booster_round",
    title_args: { components: [component], month, year, due_date: `${year}-01-01` },
  };
}

describe("young-stock round titles (independent)", () => {
  it("matches the backend's English fallback for every seeded course step", () => {
    const tasks = [
      firstDose(["FMD", "PPR", "Goat Pox"], 3, "December", 2025),
      firstDose(["Enterotoxaemia (ET)"], 4, "January", 2026),
      booster("FMD", "January", 2026),
      booster("Goat Pox", "January", 2026),
      booster("Enterotoxaemia (ET)", "February", 2026),
    ];
    for (const task of tasks) {
      expect(resolveTaskTitle(task, "en")).toBe(task.title);
    }
  });

  it("renders the 4-month ET round and each booster fully in Telugu", () => {
    expect(resolveTaskTitle(firstDose(["Enterotoxaemia (ET)"], 4, "January", 2026), "te")).toBe(
      "మేక పిల్లలకు 4 నెలల మొదటి టీకాలు (జనవరి 2026): చిటుకు రోగం (ET) — లిస్టులో ఉన్న పిల్లలకు మాత్రమే (ఇంకా వయసు రాని పిల్లలకు తర్వాతి నెలల రౌండ్లలో వేస్తారు)",
    );
    expect(resolveTaskTitle(booster("Goat Pox", "January", 2026), "te")).toBe(
      "బూస్టర్, మళ్లీ వేసే టీకాల రౌండ్ (జనవరి 2026): మేకల మశూచి (గోట్ పాక్స్) — లిస్టులో ఉన్న మేకలకు మాత్రమే (వాటికి రెండో డోసు లేదా తేదీ ప్రకారం మళ్లీ వేసే డోసు సమయం వచ్చింది; ఈ మధ్యే మొదటి డోసు పడిన మేకలకు ఇంకా సమయం రాలేదు)",
    );
    const fmd = resolveTaskTitle(booster("FMD", "March", 2026), "te");
    expect(fmd).toContain("గాలికుంటు (FMD)");
    expect(fmd).toContain("మార్చి");
    expect(fmd).not.toMatch(/March|Booster round|second dose/);
  });

  it("gives every seeded programme a Telugu label and keeps acronyms the worker knows", () => {
    for (const name of ["FMD", "Goat Pox", "Enterotoxaemia (ET)", "Haemorrhagic Septicaemia (HS)"]) {
      const label = programmeLabel(name, "te");
      expect(label).toMatch(TELUGU);
      expect(programmeLabel(name, "en")).toBe(name);
    }
    // Acronyms are what the department camps and the vet use in both languages.
    expect(programmeLabel("PPR", "te")).toBe("PPR");
    expect(programmeLabel("CCPP", "te")).toBe("CCPP");
    // Lookup is exact and own-key only: no prototype names, no case folding.
    expect(programmeLabel("fmd", "te")).toBe("fmd");
    expect(programmeLabel("constructor", "te")).toBe("constructor");
    expect(programmeLabel("hasOwnProperty", "en")).toBe("hasOwnProperty");
  });

  it("joins a multi-programme list in order and never shows the raw array", () => {
    const rendered = resolveTaskTitle(firstDose(["Goat Pox", "FMD", "PPR"], 3, "May", 2026), "te");
    expect(rendered).toBe(
      "మేక పిల్లలకు 3 నెలల మొదటి టీకాలు (మే 2026): మేకల మశూచి (గోట్ పాక్స్), గాలికుంటు (FMD), PPR — లిస్టులో ఉన్న పిల్లలకు మాత్రమే (ఇంకా వయసు రాని పిల్లలకు తర్వాతి నెలల రౌండ్లలో వేస్తారు)",
    );
    expect(rendered).not.toContain("[");
    expect(rendered).not.toContain('"');
  });

  it("accepts a numeric month defensively in both languages", () => {
    const task = { ...booster("FMD", "December", 2025), title_args: { components: ["FMD"], month: "12", year: 2025 } };
    expect(resolveTaskTitle(task, "en")).toBe(
      "Booster and repeat round (December 2025): FMD — listed animals only (their second dose or a dated repeat is due; animals first dosed in the last few weeks are not due yet)",
    );
    expect(resolveTaskTitle(task, "te")).toContain("డిసెంబర్ 2025");
  });
});

describe("litter parasite-check titles (independent)", () => {
  const args = { tag: "NZB-2026-014", due_date: "2026-09-20" };

  // kidding-litter-and-colostrum re-baseline (register LITTER-CHECKS): the
  // checks state the decided rules instead of "as the vet plan says".
  it("reproduces the backend English titles exactly", () => {
    expect(
      resolveTaskTitle({ title: "x", title_key: "kid_coccidiosis_check", title_args: args }, "en"),
    ).toBe(
      "Kid coccidiosis check: NZB-2026-014's litter at 4 weeks — pooled kid dung for oocysts; watery/bloody scours: coccidiosis drug + fluids today; 5,000+/g, no scours: new bedding, recount in 7 days",
    );
    expect(
      resolveTaskTitle({ title: "x", title_key: "kid_weaning_parasite_check", title_args: args }, "en"),
    ).toBe(
      "Weaning parasite check: NZB-2026-014's kids — FAMACHA every kid, pooled dung sample for worm eggs and coccidia; 400+ eggs/g: deworm every kid, else only FAMACHA 3+; coccidia as at 4 weeks",
    );
  });

  it("renders both checks in Telugu with the dam's tag and no English instructions", () => {
    for (const key of ["kid_coccidiosis_check", "kid_weaning_parasite_check"]) {
      const te = resolveTaskTitle({ title: "x", title_key: key, title_args: args }, "te");
      expect(te).toContain("NZB-2026-014");
      expect(te).toMatch(TELUGU);
      expect(te).not.toMatch(/scours|dung|deworm|vet plan|FAMACHA/);
    }
    // Diagnosis first: outside a problem window the coccidiosis drug goes
    // only to a scouring kid, so a worker is not told to dose the whole
    // litter by calendar (kidding-litter-and-colostrum: the register's rule,
    // in place of "only as the vet says").
    expect(
      resolveTaskTitle({ title: "x", title_key: "kid_coccidiosis_check", title_args: args }, "te"),
    ).toContain("నీళ్ల విరేచనాలు లేదా రక్త విరేచనాలు ఉన్న పిల్లకు ఈ రోజే కాక్సిడియోసిస్ మందు");
    // te-fu-02: the glossary's deworming word (పురుగుల మందు is insecticide),
    // for every kid only at 400 eggs per gram, else by FAMACHA.
    const weaning = resolveTaskTitle(
      { title: "x", title_key: "kid_weaning_parasite_check", title_args: args },
      "te",
    );
    expect(weaning).toContain("గ్రాముకు 400 లేదా ఎక్కువ గుడ్లు ఉంటే ప్రతి పిల్లకు నులిపురుగుల మందు");
    expect(weaning).toContain("ఫామాచా స్కోరు 3 లేదా ఎక్కువ ఉన్న పిల్లలకే");
  });
});

describe("booster round duty names who to dose (independent, round 4)", () => {
  // The kids' 3-month round and the booster rounds are declared on the same
  // 1st and share the kids' pens. Kids dosed by the 3-month round "have had
  // one" dose a day later, yet their booster is weeks away and the booster
  // round does not list them. Verification round 3 retitled the whole-herd
  // duties "listed animals only" so nobody doses a whole pen; the booster
  // duty must say the same in both languages, or a worker following its
  // title gives a second dose days after the first, which the schedule then
  // counts as the booster.
  it("tells the worker to dose the listed animals only, in English", () => {
    const title = resolveTaskTitle(booster("FMD", "March", 2026), "en");
    expect(title).toContain("listed animals only");
  });

  it("tells the worker to dose the listed animals only, in Telugu", () => {
    const title = resolveTaskTitle(booster("Goat Pox", "March", 2026), "te");
    // The same phrase the retitled whole-herd duties use.
    expect(title).toContain("లిస్టులో ఉన్న మేకలకు మాత్రమే");
  });
});
