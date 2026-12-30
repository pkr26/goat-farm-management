/**
 * Pen codes never reach a duty title (frontend-01, UI-027): a `bucket` arg
 * renders through enumLabel in both languages, and the duties whose text
 * names a fixed destination pen render that pen's label, not "DELIVERY".
 */

import { describe, expect, it } from "vitest";

import { enumLabel } from "@/lib/enum-labels";
import en from "@/lib/i18n/en";

import { resolveTaskTitle } from "./task-title";

const BUCKET_CODES = [
  "QUARANTINE",
  "FOUNDATION",
  "BREEDING",
  "PREGNANCY_EARLY",
  "PREGNANCY_LATE",
  "DELIVERY",
  "RECOVERY",
  "RESTING",
  "MALE_KIDS",
  "FEMALE_KIDS",
] as const;
const RAW_PEN_CODE = new RegExp(`\\b(${BUCKET_CODES.join("|")})\\b`);
// Any SCREAMING_SNAKE wire code (FECAL_EXAM, PREGNANCY_LATE, …).
const RAW_SNAKE_CODE = /\b[A-Z]{2,}(?:_[A-Z]+)+\b/;

const LANGUAGES = ["en", "te"] as const;

describe("bucket args in generated duty titles", () => {
  it("renders title_args.bucket = 'MALE_KIDS' as the pen's label in en and te", () => {
    for (const language of LANGUAGES) {
      const rendered = resolveTaskTitle(
        {
          title: "Day 45: 10% zinc sulfate footbath → release to MALE_KIDS",
          title_key: "quarantine_release",
          title_args: { batch_id: 7, day: 45, bucket: "MALE_KIDS" },
        },
        language,
      );
      expect(rendered, language).toContain(enumLabel("bucket", "MALE_KIDS", language));
      expect(rendered, language).not.toContain("MALE_KIDS");
    }
    expect(
      resolveTaskTitle(
        { title: "fallback", title_key: "quarantine_release", title_args: { bucket: "MALE_KIDS" } },
        "en",
      ),
    ).toBe("Day 45: 10% zinc sulfate footbath → release to the Male kids pen");
    // The default destination, behind the batch label (frontend-04).
    // animals-01-fu re-baseline: the pen takes దొడ్డికి like the move duties,
    // never a loose 'కు' after its name ('మగ పిల్లలు కు').
    expect(
      resolveTaskTitle(
        { title: "fallback", title_key: "quarantine_release", title_args: { batch_id: 7 } },
        "te",
      ),
    ).toBe("[బ్యాచ్ #7] రోజు 45: 10% జింక్ సల్ఫేట్ పాద స్నానం → ఫౌండేషన్ దొడ్డికి విడుదల");
  });

  it("labels every pen code a bucket arg can carry", () => {
    for (const code of BUCKET_CODES) {
      for (const language of LANGUAGES) {
        const rendered = resolveTaskTitle(
          { title: "fallback", title_key: "move_to_resting", title_args: { tag: "G-7", bucket: code } },
          language,
        );
        expect(rendered, `${code} (${language})`).toContain(enumLabel("bucket", code, language));
        expect(rendered, `${code} (${language})`).not.toMatch(RAW_PEN_CODE);
      }
    }
  });

  it.each([
    ["move_to_delivery", "DELIVERY", "Move G-7 to Delivery (kidding in ~2 weeks)"],
    [
      "move_to_pregnancy_late",
      "PREGNANCY_LATE",
      "Move G-7 to Pregnancy B (gestation day 100 — ration step-up)",
    ],
    ["move_to_resting", "RESTING", "Move G-7 to Resting after postpartum recovery"],
    ["wean_kids", "RESTING", "Wean kids of G-7; doe → Resting"],
    [
      "quarantine_release",
      "FOUNDATION",
      // animals-fu-01 (rider 5): one English pattern for the release keys.
      "Day 45: 10% zinc sulfate footbath → release to the Foundation pen",
    ],
  ])("names %s's destination pen by its label when the payload carries none", (key, code, english) => {
    const source = { title: `fallback ${code}`, title_key: key, title_args: { tag: "G-7" } };
    expect(resolveTaskTitle(source, "en")).toBe(english);
    const telugu = resolveTaskTitle(source, "te");
    expect(telugu).toContain(enumLabel("bucket", code, "te"));
    expect(telugu).not.toMatch(RAW_PEN_CODE);
    expect(telugu).not.toContain("{bucket}");
  });

  it.each([null, "", "  "])("keeps a blank bucket arg (%j) on the duty's own destination pen", (bucket) => {
    expect(
      resolveTaskTitle(
        { title: "fallback", title_key: "move_to_delivery", title_args: { tag: "G-7", bucket } },
        "en",
      ),
    ).toBe("Move G-7 to Delivery (kidding in ~2 weeks)");
  });

  it("leaves duties without a fixed destination pen untouched", () => {
    // No {bucket} in the text and no default: a stray arg changes nothing.
    expect(
      resolveTaskTitle(
        { title: "fallback", title_key: "kidding_due", title_args: { tag: "G-7", bucket: "MALE_KIDS" } },
        "en",
      ),
    ).toBe("Kidding due: G-7");
  });

  it("never renders a raw pen or event code in any generated duty title", () => {
    const keys = Object.keys(en)
      .filter((key) => key.startsWith("taskGen."))
      .filter((key) => !key.startsWith("taskGen.month.") && !key.startsWith("taskGen.programme."))
      .map((key) => key.slice("taskGen.".length));
    expect(keys.length).toBeGreaterThan(40);
    const args = {
      tag: "G-7",
      batch_id: 7,
      day: 1,
      due_date: "2026-11-26",
      kidding_date: "2026-12-01",
      breeding_date: "2026-07-01",
      month: "November",
      year: 2026,
      age_months: 3,
      components: ["FMD", "PPR"],
      ingredient: "Maize",
      qty_on_hand: 10,
      reorder_level: 100,
      // feeding-05: the grouped feed reminder's only arg.
      count: 3,
      policy_number: "P-1",
      days_before: 3,
      // feeding-fu-05: the arrival-rest duty's late-pregnant clause
      // (taskGen.quarantine_rest_late_pregnant) is filled with the tags.
      tags: "G-7, G-8",
      // health-fu-03: the pre-kidding duty's ET clauses
      // (taskGen.pre_kidding_vaccine_batch_et / _recent_et) are filled with
      // a date.
      date: "2026-11-26",
      // health-fu-03 round 3: the vet's check of an ET dose already given
      // (taskGen.et_repeat_vet_check) names both dose dates.
      dose_date: "2026-11-26",
      other_date: "2026-11-21",
      // animals-fu-01: the release's exceptions clause
      // (taskGen.quarantine_release_exceptions) is filled with the rendered
      // list of tags and pen labels.
      list: "G-7 → Delivery",
      // kidding-litter-and-colostrum: a kid's early ET names its dam, and a
      // dam's drying-off udder check its number of days.
      dam_tag: "G-1",
      days: 14,
      // quarantine-v2: the vet's look at a quarantine goat whose owed dose no
      // handling day can give names the plan's last day.
      last_date: "2027-01-10",
      // herd-round-deferrals-and-spacing: an owed-doses round names its
      // session day and, for a long one, its part; the vet's fitness review
      // names the vaccines the goat failed the check for.
      session: "2026-12-15",
      part: 2,
      programmes: ["PPR", "Goat Pox"],
      // quarantine-v2 round B: the vet's look at a goat feverish on arrival
      // names her temperature.
      temperature: "40.5",
    };
    const problems: string[] = [];
    for (const key of keys) {
      for (const language of LANGUAGES) {
        const rendered = resolveTaskTitle(
          { title: `FALLBACK ${key}`, title_key: key, title_args: args },
          language,
        );
        if (RAW_SNAKE_CODE.test(rendered) || RAW_PEN_CODE.test(rendered) || /\{\w+\}/.test(rendered)) {
          problems.push(`${key} (${language}): ${rendered}`);
        }
      }
    }
    expect(problems).toEqual([]);
  });
});
