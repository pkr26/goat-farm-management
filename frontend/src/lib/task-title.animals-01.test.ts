/**
 * animals-01 / UI decision 7 and animals-01-fu: the day-45 release duty names
 * the pens its batch goes to by sex.
 *
 * The release moves a bought male to Male kids and a bought female to
 * Foundation. The server reads the pens from the batch's goats still in
 * quarantine when the duty is read (title_args.destinations); the tablet
 * must say the same, or the crew pens the males with the doelings while the
 * records put them in Male kids. Telugu takes the pen word (దొడ్డికి) after
 * every pen label, never a loose 'కు' ('మగ పిల్లలు కు').
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";

import { releasePens, resolveTaskTitle, type TaskTitleSource } from "./task-title";

const PENS = ["FOUNDATION", "MALE_KIDS"] as const;
const STEP = "Day 45: 10% zinc sulfate footbath → ";

/** The duty as GET /api/tasks returns it (backend api/_shared
 * release_duty_display): the stored key, the batch, and the read-time pens
 * with the English title that names them. */
function releaseDuty(
  titleKey: "quarantine_release" | "quarantine_release_males",
  destinations: readonly string[] | undefined,
  backendPhrase: string,
): TaskTitleSource {
  return {
    title: `[Batch #12] ${STEP}${backendPhrase}`,
    title_key: titleKey,
    title_args: {
      batch_id: 12,
      day: 45,
      due_date: "2026-12-30",
      ...(destinations ? { destinations: [...destinations] } : {}),
    },
    purchase_batch_id: 12,
  };
}

const MIXED = releaseDuty(
  "quarantine_release_males",
  ["FOUNDATION", "MALE_KIDS"],
  "females to FOUNDATION, males to MALE_KIDS",
);
const MALES = releaseDuty("quarantine_release_males", ["MALE_KIDS"], "release to MALE_KIDS");
const FEMALES = releaseDuty("quarantine_release", ["FOUNDATION"], "release to FOUNDATION");

/** The pens a rendered title names, by their label in that language. The
 * male batch's own Telugu text writes the pen out in the genitive, 'మగ
 * పిల్లల దొడ్డి' (the spec's wording), rather than the label 'మగ పిల్లలు'. */
function pensNamed(rendered: string, language: "en" | "te"): string[] {
  return PENS.filter(
    (pen) =>
      rendered.includes(enumLabel("bucket", pen, language)) ||
      (language === "te" && pen === "MALE_KIDS" && rendered.includes("మగ పిల్లల దొడ్డి")),
  );
}

/** The pens the backend's English title names, by code. */
function pensInBackendTitle(title: string): string[] {
  return PENS.filter((pen) => new RegExp(`\\b${pen}\\b`).test(title));
}

describe("the day-45 release names the pens its batch goes to", () => {
  it("names both pens for a batch with females and males, in English and Telugu", () => {
    expect(resolveTaskTitle(MIXED, "en")).toBe(
      "[Batch #12] Day 45: 10% zinc sulfate footbath → females to the Foundation pen, " +
        "males to the Male kids pen",
    );
    expect(resolveTaskTitle(MIXED, "te")).toBe(
      "[బ్యాచ్ #12] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఆడ మేకలు ఫౌండేషన్ దొడ్డికి, " +
        "మగ మేకలు మగ పిల్లలు దొడ్డికి విడుదల",
    );
  });

  it("names Male kids for a batch of males and Foundation for a batch of females", () => {
    expect(resolveTaskTitle(MALES, "en")).toBe(
      "[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Male kids pen",
    );
    expect(resolveTaskTitle(MALES, "te")).toBe(
      "[బ్యాచ్ #12] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → మగ పిల్లల దొడ్డికి విడుదల",
    );
    expect(resolveTaskTitle(FEMALES, "en")).toBe(
      "[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Foundation pen",
    );
    expect(resolveTaskTitle(FEMALES, "te")).toBe(
      "[బ్యాచ్ #12] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ దొడ్డికి విడుదల",
    );
    for (const language of ["en", "te"] as const) {
      expect(pensNamed(resolveTaskTitle(MALES, language), language)).toEqual(["MALE_KIDS"]);
      expect(pensNamed(resolveTaskTitle(FEMALES, language), language)).toEqual(["FOUNDATION"]);
    }
  });

  it("follows the read-time pens whatever key the duty was stored with", () => {
    // A male batch whose stubs were all corrected to female, and a female
    // batch with a male among them: the pens win over the stored key.
    const relabelled = releaseDuty("quarantine_release_males", ["FOUNDATION"], "release to FOUNDATION");
    expect(pensNamed(resolveTaskTitle(relabelled, "en"), "en")).toEqual(["FOUNDATION"]);
    const withAMale = releaseDuty(
      "quarantine_release",
      ["MALE_KIDS", "FOUNDATION"],
      "females to FOUNDATION, males to MALE_KIDS",
    );
    expect(pensNamed(resolveTaskTitle(withAMale, "te"), "te")).toEqual(["FOUNDATION", "MALE_KIDS"]);
  });

  it("agrees with the backend's English title on the pens it names", () => {
    for (const duty of [MIXED, MALES, FEMALES]) {
      const backend = pensInBackendTitle(duty.title);
      for (const language of ["en", "te"] as const) {
        expect(pensNamed(resolveTaskTitle(duty, language), language), duty.title).toEqual(backend);
      }
      expect(releasePens(duty)).toEqual(backend);
    }
  });

  it("puts the pen word after every pen label in Telugu, never a loose 'కు'", () => {
    const legacyFemale = releaseDuty("quarantine_release", undefined, "release to FOUNDATION");
    const legacyMale = releaseDuty("quarantine_release_males", undefined, "release to MALE_KIDS");
    for (const duty of [MIXED, MALES, FEMALES, legacyFemale, legacyMale]) {
      const telugu = resolveTaskTitle(duty, "te");
      expect(telugu, duty.title).toContain("దొడ్డికి");
      expect(telugu, duty.title).not.toContain(" కు");
      for (const pen of PENS) {
        expect(telugu).not.toContain(`${enumLabel("bucket", pen, "te")} కు`);
      }
    }
  });

  it("falls back to the stored key's pen for a payload without destinations", () => {
    // An older backend, or a batch with nobody left in quarantine.
    expect(
      resolveTaskTitle(releaseDuty("quarantine_release_males", undefined, "release to MALE_KIDS"), "en"),
    ).toBe("[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Male kids pen");
    expect(
      resolveTaskTitle(releaseDuty("quarantine_release", undefined, "release to FOUNDATION"), "en"),
    ).toBe("[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Foundation pen");
    // Pens this client does not know are not guessed at.
    const unknown = releaseDuty("quarantine_release", ["BREEDING"], "release to FOUNDATION");
    expect(resolveTaskTitle(unknown, "en")).toBe(
      "[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Foundation pen",
    );
    expect(releasePens(unknown)).toEqual(["FOUNDATION"]);
    expect(releasePens({ title_key: "quarantine_release_males", title_args: {} })).toEqual([
      "MALE_KIDS",
    ]);
  });

  it("never shows a raw pen code or placeholder", () => {
    for (const duty of [MIXED, MALES, FEMALES]) {
      for (const language of ["en", "te"] as const) {
        const rendered = resolveTaskTitle(duty, language);
        expect(rendered).not.toMatch(/\b(FOUNDATION|MALE_KIDS)\b/);
        expect(rendered).not.toMatch(/\{\w+\}/);
      }
    }
  });
});
