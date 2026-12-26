/**
 * medicine-register, verification round 3 repair: a course recorded once with
 * 'Days given' is a dose on each of its days, so the server cautions it on
 * every one (register Q14, Q18, H07-VALUES, CAL-DEWORMING) and says so in the
 * caution's params: course_days on a closantel-type drug given on more than
 * one day, and on levamisole whose course runs into gestation day 100 (its
 * gestation_day is the course's last dose day's). The sentence names the
 * course; a dated earlier dose still names its date first.
 */

import { describe, expect, it } from "vitest";

import { translate } from "@/lib/i18n";

import { cautionText } from "./medicines";

type Vars = Record<string, string | number>;
const en = (key: Parameters<typeof translate>[1], vars?: Vars) => translate("en", key, vars);
const te = (key: Parameters<typeof translate>[1], vars?: Vars) => translate("te", key, vars);
const day = (iso: string) => `[${iso}]`;

describe("a course's cautions (repair, round 3)", () => {
  it("names a closantel-type drug given for several days as a course, in English and Telugu", () => {
    const course = { kind: "SALICYLANILIDE_REPEAT", animal_id: 1, params: { course_days: 4 } };
    expect(cautionText(en, course, day)).toBe(en("health.medicine.caution.salicylanilideCourse", { days: "4" }));
    expect(cautionText(en, course, day)).toContain("4 days");
    expect(cautionText(te, course, day)).toBe(te("health.medicine.caution.salicylanilideCourse", { days: "4" }));
    expect(cautionText(te, course, day)).not.toBe(cautionText(en, course, day));
    // An earlier dose's date is named first; two drugs in one record keep their sentence.
    expect(
      cautionText(en, { ...course, params: { course_days: 2, date: "2027-03-01" } }, day),
    ).toBe(en("health.medicine.caution.salicylanilideRepeat", { date: "[2027-03-01]" }));
    expect(cautionText(en, { ...course, params: {} }, day)).toBe(
      en("health.medicine.caution.salicylanilideTwice"),
    );
  });

  it("names the gestation day a levamisole course reaches on its last dose", () => {
    const course = {
      kind: "LEVAMISOLE_LATE_PREGNANCY",
      animal_id: 2,
      params: { gestation_day: 100, course_days: 3 },
    };
    expect(cautionText(en, course, day)).toBe(en("health.medicine.caution.levamisoleLateCourse", { day: "100" }));
    expect(cautionText(en, course, day)).toContain("day 100");
    expect(cautionText(te, course, day)).toBe(te("health.medicine.caution.levamisoleLateCourse", { day: "100" }));
    expect(cautionText(te, course, day)).not.toBe(cautionText(en, course, day));
    // One dose keeps the day sentence, a pen with no gestation the pen sentence.
    expect(cautionText(en, { ...course, params: { gestation_day: 104 } }, day)).toBe(
      en("health.medicine.caution.levamisoleLatePregnancy", { day: "104" }),
    );
    expect(cautionText(en, { ...course, params: { course_days: 3 } }, day)).toBe(
      en("health.medicine.caution.levamisoleLateBucket"),
    );
  });
});
