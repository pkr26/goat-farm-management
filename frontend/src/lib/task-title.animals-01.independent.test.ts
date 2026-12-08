/**
 * animals-01 / animals-01-fu independent verification (round 1): the day-45
 * release duty's title, from every payload shape the board can receive.
 *
 * The release moves a bought male to Male kids and a bought female to
 * Foundation. Whatever the payload (the new read-time `destinations`, a
 * stored key with no pens, a malformed or unexpected pen list, an older
 * `bucket` arg), the tablet must never tell the crew a pen the release will
 * not use, never show a raw pen code, and in Telugu always take the pen word
 * after the pen label (దొడ్డికి), never a loose 'కు'.
 */

import { describe, expect, it } from "vitest";

import { TE_PEN } from "@/lib/i18n/te-glossary";

import { releasePens, resolveTaskTitle, type TaskTitleSource } from "./task-title";

type ReleaseKey = "quarantine_release" | "quarantine_release_males";

function duty(titleKey: ReleaseKey, args: Record<string, unknown>, title?: string): TaskTitleSource {
  return {
    title: title ?? "[Batch #12] Day 45: 10% zinc sulfate footbath → release to FOUNDATION",
    title_key: titleKey,
    title_args: { batch_id: 12, day: 45, due_date: "2030-01-30", ...args },
    purchase_batch_id: 12,
  };
}

// animals-fu-01 (rider 5): one English pattern for the release keys, 'release
// to the {bucket} pen'.
const EN_FEMALE = "[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Foundation pen";
const EN_MALE = "[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Male kids pen";
const EN_MIXED =
  "[Batch #12] Day 45: 10% zinc sulfate footbath → females to the Foundation pen, " +
  "males to the Male kids pen";
const TE_STEP = "[బ్యాచ్ #12] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ";
const TE_FEMALE = `${TE_STEP}ఫౌండేషన్ ${TE_PEN.to} విడుదల`;
const TE_MALE = `${TE_STEP}మగ పిల్లల ${TE_PEN.to} విడుదల`;
const TE_MIXED = `${TE_STEP}ఆడ మేకలు ఫౌండేషన్ ${TE_PEN.to}, మగ మేకలు మగ పిల్లలు ${TE_PEN.to} విడుదల`;

const RAW_PEN_CODE = /\b(FOUNDATION|MALE_KIDS|FEMALE_KIDS|RECOVERY|QUARANTINE)\b/;

function expectWellFormedTelugu(rendered: string) {
  expect(rendered).toContain(TE_PEN.to);
  expect(rendered).not.toMatch(/ కు( |$)/);
  expect(rendered).not.toContain(`${TE_PEN.one} ${TE_PEN.to}`);
  expect(rendered).not.toMatch(/[{}]/);
  expect(rendered).not.toMatch(RAW_PEN_CODE);
}

describe("release duty titles from every payload shape (animals-01 independent)", () => {
  it.each<[string, TaskTitleSource, string, string]>([
    [
      "a male key with no read-time pens (older backend, or nobody left in quarantine)",
      duty("quarantine_release_males", {}),
      EN_MALE,
      TE_MALE,
    ],
    [
      "a female key whose batch now holds only males (sex corrected after purchase)",
      duty("quarantine_release", { destinations: ["MALE_KIDS"] }),
      EN_MALE,
      TE_MALE,
    ],
    [
      "a male key whose batch now holds only females",
      duty("quarantine_release_males", { destinations: ["FOUNDATION"] }),
      EN_FEMALE,
      TE_FEMALE,
    ],
    [
      "pens listed in either order",
      duty("quarantine_release", { destinations: ["MALE_KIDS", "FOUNDATION"] }),
      EN_MIXED,
      TE_MIXED,
    ],
    [
      "a pen listed twice",
      duty("quarantine_release", { destinations: ["MALE_KIDS", "MALE_KIDS"] }),
      EN_MALE,
      TE_MALE,
    ],
  ])("renders %s", (_case, task, english, telugu) => {
    expect(resolveTaskTitle(task, "en")).toBe(english);
    expect(resolveTaskTitle(task, "te")).toBe(telugu);
    expectWellFormedTelugu(resolveTaskTitle(task, "te"));
    expect(resolveTaskTitle(task, "en")).not.toMatch(RAW_PEN_CODE);
  });

  it.each<[string, unknown]>([
    // animals-fu-01: Recovery, Delivery and the pregnancy and kid pens are
    // release pens now (a dam that kidded in quarantine, a doe in kid);
    // Breeding never is.
    ["an unknown pen", ["BREEDING"]],
    ["a known pen next to an unknown one", ["MALE_KIDS", "QUARANTINE"]],
    ["a bare string", "MALE_KIDS"],
    ["an empty list", []],
    ["a list of non-strings", [null, 3]],
  ])("falls back to the key's own pen for %s, never inventing one", (_case, destinations) => {
    const male = duty("quarantine_release_males", { destinations });
    const female = duty("quarantine_release", { destinations });
    expect(resolveTaskTitle(male, "en")).toBe(EN_MALE);
    expect(resolveTaskTitle(male, "te")).toBe(TE_MALE);
    expect(resolveTaskTitle(female, "en")).toBe(EN_FEMALE);
    expect(resolveTaskTitle(female, "te")).toBe(TE_FEMALE);
    expect(releasePens(male)).toEqual(["MALE_KIDS"]);
    expect(releasePens(female)).toEqual(["FOUNDATION"]);
  });

  it("names the batch from the duty's link when its args do not", () => {
    const task: TaskTitleSource = {
      title: "Day 45: 10% zinc sulfate footbath → release to MALE_KIDS",
      title_key: "quarantine_release_males",
      title_args: { destinations: ["MALE_KIDS"] },
      purchase_batch_id: 12,
    };
    expect(resolveTaskTitle(task, "en")).toBe(EN_MALE);
    expect(resolveTaskTitle(task, "te")).toBe(TE_MALE);
  });

  it("keeps an older payload's own pen and still reads naturally in Telugu", () => {
    const legacy = duty("quarantine_release", { bucket: "MALE_KIDS" });
    expect(resolveTaskTitle(legacy, "en")).toBe(
      "[Batch #12] Day 45: 10% zinc sulfate footbath → release to the Male kids pen",
    );
    const telugu = resolveTaskTitle(legacy, "te");
    expect(telugu).toBe(`${TE_STEP}మగ పిల్లలు ${TE_PEN.to} విడుదల`);
    expectWellFormedTelugu(telugu);
  });

  it("orders the pens the batch detail lists, whatever order the payload sent", () => {
    expect(
      releasePens(duty("quarantine_release_males", { destinations: ["MALE_KIDS", "FOUNDATION"] })),
    ).toEqual(["FOUNDATION", "MALE_KIDS"]);
    expect(releasePens({ title_key: "quarantine_release", title_args: null })).toEqual([
      "FOUNDATION",
    ]);
  });

  it("shows a keyless legacy release exactly as the server titled it", () => {
    const keyless: TaskTitleSource = {
      title: "[Batch #12] Day 45: 10% zinc sulfate footbath → release to MALE_KIDS",
      title_key: null,
      title_args: {},
      purchase_batch_id: 12,
    };
    // The client cannot know the pens of a keyless duty: whatever the server
    // writes in its title is what the crew reads, in both languages.
    expect(resolveTaskTitle(keyless, "en")).toBe(keyless.title);
    expect(resolveTaskTitle(keyless, "te")).toBe(keyless.title);
  });
});
