/**
 * kidding-litter-and-colostrum, the repair after verification round 1.
 *
 * R2-FE-01: the coccidiosis problem window's 4-week check is a per-kid
 * instruction (register LITTER-CHECKS: toltrazuril 20 mg/kg once for kids up
 * to 6 weeks and 20 kg, otherwise amprolium, for the window's remaining
 * litters), never "every kid today": a kid already given a coccidiosis drug
 * is not dosed again, and a scouring kid given no toltrazuril gets amprolium.
 * In Telugu it names a kidding season with a coccidiosis problem, never
 * "confirmed this season" (a flag from last year's case is not).
 *
 * R2-FE-05: the dam's tetanus after kidding says she had ET without tetanus
 * (her pre-kidding dose, or her ET-only answer after kidding).
 *
 * The English matches the server's stored titles
 * (services/kidding.coccidiosis_check_title, post_kidding_tt_title).
 */

import { describe, expect, it } from "vitest";

import { resolveTaskTitle } from "@/lib/task-title";

const plain = {
  title: "fallback",
  title_key: "kid_coccidiosis_check",
  title_args: { tag: "G-7", due_date: "2027-03-20" },
};
const flagged = { ...plain, title_args: { ...plain.title_args, toltrazuril: true } };

describe("the problem window's 4-week check", () => {
  it("is the server's per-kid title in English", () => {
    expect(resolveTaskTitle(flagged, "en")).toBe(
      "Kid coccidiosis check: G-7's litter at 4 weeks — problem window: toltrazuril 20 mg/kg once, kids to 6 weeks/20 kg not yet treated; pooled dung; scours: fluids, amprolium if no toltrazuril",
    );
    expect(resolveTaskTitle(plain, "en")).toBe(
      "Kid coccidiosis check: G-7's litter at 4 weeks — pooled kid dung for oocysts; watery/bloody scours: coccidiosis drug + fluids today; 5,000+/g, no scours: new bedding, recount in 7 days",
    );
  });

  it("names the per-kid rule and amprolium in Telugu, for any season with a problem", () => {
    const telugu = resolveTaskTitle(flagged, "te");
    for (const phrase of [
      "G-7",
      "టోల్ట్రాజురిల్",
      "ఒక్కసారి",
      "6 వారాల",
      "20 కిలోల",
      "ఇంకా కాక్సిడియోసిస్ మందు ఇవ్వని",
      "ఆంప్రోలియం",
      "కాక్సిడియోసిస్ సమస్య ఉన్న ప్రసవాల కాలం",
    ]) {
      expect(telugu).toContain(phrase);
    }
    expect(telugu).not.toContain("ఈ ప్రసవాల కాలంలో కాక్సిడియోసిస్ నిర్ధారణ అయింది");
  });

  it("never shows the flag or a placeholder", () => {
    for (const task of [plain, flagged]) {
      for (const language of ["en", "te"] as const) {
        const title = resolveTaskTitle(task, language);
        expect(title).not.toMatch(/\btrue\b|\bfalse\b|[{}]/);
      }
    }
  });
});

describe("the dam's tetanus after kidding", () => {
  const owed = {
    title: "fallback",
    title_key: "post_kidding_tt",
    title_args: { tag: "G-9", kidding_date: "2027-02-20", due_date: "2027-03-15" },
  };

  it("is the server's title in English", () => {
    expect(resolveTaskTitle(owed, "en")).toBe(
      "Tetanus (TT) after kidding: G-9 — she had ET without tetanus: tetanus toxoid if in stock, else her next ET + TT",
    );
  });

  it("says she had ET without tetanus in Telugu", () => {
    const telugu = resolveTaskTitle(owed, "te");
    expect(telugu).toContain("G-9");
    expect(telugu).toContain("ధనుర్వాతం టాక్సాయిడ్ ఉంటే అది వేయండి");
    expect(telugu).toContain("ET మాత్రమే పడింది");
  });
});
