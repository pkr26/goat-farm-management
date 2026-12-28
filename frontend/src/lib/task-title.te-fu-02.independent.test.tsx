/**
 * te-fu-02 independent verification: the deworming duty titles and the
 * Deworming programme label as the duty board and the worker tablet render
 * them, from backend-shaped payloads (title_key + title_args).
 *
 * Written by the cluster's independent tester from the spec. It checks the
 * glossary word in the rendered Telugu titles (the monthly round, the
 * quarantine day-4 dose and its day-13 check, the weaning parasite check),
 * that the English titles are byte-identical to the backend's own, that
 * programmeLabel maps only the exact seeded name (unknown or near-miss names
 * render as sent, never a wrong programme), and that every seeded programme
 * a round can ask for now has a Telugu label.
 */

import { describe, expect, it } from "vitest";

import te from "@/lib/i18n/te";
import { TE_CORE_TERMS } from "@/lib/i18n/te-glossary";
import { programmeLabel, resolveTaskTitle } from "@/lib/task-title";

const DEWORM = TE_CORE_TERMS.deworm.word;

describe("deworming duty titles in Telugu (te-fu-02, independent)", () => {
  it("titles the monthly deworming round with the glossary word and the Telugu month", () => {
    // health-08-worm-checks: the round is a worm check (register Q8,
    // CAL-DEWORMING); the glossary word names its drench only.
    const duty = {
      title: "Worm check (June 2027) — FAMACHA and Five Point Check, every goat from 1 month (list: 2 months+); one pooled dung sample per pen; deworm only by the rules: kid pens by the 3rd, all by the 5th",
      title_key: "deworming_round",
      title_args: { month: "June", year: 2027 },
    };
    expect(resolveTaskTitle(duty, "te")).toBe(
      `పురుగుల పరీక్ష (జూన్ 2027) — 1 నెల నిండిన ప్రతి మేకకు ఫామాచా, ఐదు అంశాల పరీక్ష (లిస్టులో 2 నెలలు నిండినవే); ఒక్కో దొడ్డికి ఒక కలిపిన పేడ నమూనా; నియమాలు ఎంచిన మేకలకు, దొడ్లకు మాత్రమే ${DEWORM}: పిల్లల దొడ్లకు 3వ తేదీ లోపు, మిగతావాటికి 5వ తేదీ లోపు`,
    );
    expect(resolveTaskTitle(duty, "en")).toBe(duty.title);
  });

  it("titles the quarantine day-4 drench and the day-18 counts behind the batch label", () => {
    // quarantine-v2 re-baseline: the four-drug quarantine drench by mouth,
    // and the day-18 dung counts (the day-13 fecal exam is gone).
    const deworm = {
      title: "[Batch #7] Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel",
      title_key: "quarantine_deworm",
      title_args: { batch_id: 7 },
    };
    expect(resolveTaskTitle(deworm, "te").startsWith(`[బ్యాచ్ #7] రోజు 4: క్వారంటైన్ ${DEWORM}`)).toBe(true);
    expect(resolveTaskTitle(deworm, "en")).toBe(
      "[Batch #7] Day 4: quarantine drench by each goat's own weight, by mouth, one drug after another, never mixed, no fasting: fenbendazole, levamisole, ivermectin, closantel (leave out a drug the app marks for a goat; no levamisole for a doe whose udder is filling)",
    );
    const counts = {
      title: "[Batch #7] Day 18: a dung sample from each goat drenched 14 or more days ago, in her own numbered pot, to the lab for a worm egg count",
      title_key: "quarantine_dung_counts",
      title_args: { batch_id: 7 },
    };
    expect(resolveTaskTitle(counts, "te")).toContain(`నులిపురుగుల మందు వేసిన ప్రతి మేక పేడ నమూనా`);
    expect(resolveTaskTitle(counts, "en")).toBe(counts.title);
  });

  it("keeps the weaning-day worm check a check, dosing only the kids the results or the vet call for", () => {
    const duty = {
      title: "x",
      title_key: "kid_weaning_parasite_check",
      title_args: { tag: "D-12" },
    };
    const rendered = resolveTaskTitle(duty, "te");
    expect(rendered.startsWith("పాలు మాన్పించే రోజు పురుగుల పరీక్ష: D-12 పిల్లలు")).toBe(true);
    // kidding-litter-and-colostrum re-baseline (register LITTER-CHECKS): the
    // litter is dewormed at 400 eggs per gram, otherwise only by FAMACHA.
    expect(rendered).toContain(`గ్రాముకు 400 లేదా ఎక్కువ గుడ్లు ఉంటే ప్రతి పిల్లకు ${DEWORM}`);
    expect(rendered).toContain("లేకపోతే ఫామాచా స్కోరు 3 లేదా ఎక్కువ ఉన్న పిల్లలకే");
  });

  it("names Deworming in Telugu inside a round's {components} list", () => {
    const duty = {
      title: "x",
      title_key: "young_stock_booster_round",
      title_args: { month: "July", year: 2027, components: ["FMD", "Deworming"] },
    };
    const rendered = resolveTaskTitle(duty, "te");
    expect(rendered).toContain(`: ${te["taskGen.programme.fmd"]}, ${DEWORM} — `);
    expect(rendered).not.toContain("Deworming");
    expect(resolveTaskTitle(duty, "en")).toContain(": FMD, Deworming — ");
  });
});

describe("programmeLabel maps the exact seeded name only (te-fu-02 D2)", () => {
  it("labels Deworming in Telugu and leaves English as sent", () => {
    expect(programmeLabel("Deworming", "te")).toBe(DEWORM);
    expect(programmeLabel("Deworming", "en")).toBe("Deworming");
  });

  it.each(["deworming", "DEWORMING", "Deworming ", "Deworming round"])(
    "renders the near-miss %j as sent, never as the dewormer",
    (name) => {
      expect(programmeLabel(name, "te")).toBe(name);
      expect(programmeLabel(name, "en")).toBe(name);
    },
  );

  // hfu-09 labels every seeded programme (a void can name any of them): the
  // anti-coccidial drench and the pre-kidding course get their own words,
  // never the dewormer's.
  it.each(["Anti-coccidial drench", "ET + TT pre-kidding"])(
    "labels the other programme %j by its own word, never as the dewormer",
    (name) => {
      expect(programmeLabel(name, "te")).not.toBe(DEWORM);
      expect(programmeLabel(name, "te")).not.toContain(DEWORM);
      expect(programmeLabel(name, "en")).toBe(name);
    },
  );

  it.each(["toString", "__proto__", "constructor", "hasOwnProperty"])(
    "does not resolve the object key %j to a label",
    (name) => {
      expect(programmeLabel(name, "te")).toBe(name);
    },
  );

  it("gives every programme a herd round can ask for a Telugu label", () => {
    const rounds: readonly [string, string][] = [
      ["FMD", "గాలికుంటు (FMD)"],
      ["Goat Pox", "మేకల మశూచి (గోట్ పాక్స్)"],
      ["Enterotoxaemia (ET)", "చిటుకు రోగం (ET)"],
      ["Haemorrhagic Septicaemia (HS)", "గొంతువాపు (HS)"],
      ["Deworming", DEWORM],
      // Acronyms the crew says as they are.
      ["PPR", "PPR"],
      ["CCPP", "CCPP"],
    ];
    for (const [name, label] of rounds) expect(programmeLabel(name, "te"), name).toBe(label);
  });
});
