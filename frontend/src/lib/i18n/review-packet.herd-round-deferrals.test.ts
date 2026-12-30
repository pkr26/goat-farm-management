/**
 * herd-round-deferrals-and-spacing: the native-review packet carries every
 * Telugu string the one deferral rule added (the 'Before you vaccinate' steps,
 * the reason and owed day beside each goat left out of a vaccine, the 'Not fit
 * today' panel, the review's left-out list and its 'Vaccinated anyway' tick, the
 * herd-round panel's leave-out reasons, the owed-doses and vet duties, and the
 * refusals, and the skip dialog's line on what a skip does to a vaccine list's
 * left-out goats) and the four drench-gap warnings whose camp sentence it rewrote,
 * each flagged with what the reviewer must check. review-packet.test.ts checks
 * the whole committed file.
 */

import { describe, expect, it } from "vitest";

import en, { type MessageKey } from "./en";
import {
  NATIVE_REVIEW_EXTRA_KEYS,
  NATIVE_REVIEW_FLAGS,
  NATIVE_REVIEW_REFUSAL_KEYS,
  reviewSections,
} from "./review-packet";
import te from "./te";

const TE = te as Readonly<Partial<Record<MessageKey, string>>>;
const EN = en as Readonly<Record<MessageKey, string>>;
const KEYS = Object.keys(en) as MessageKey[];

const NEW_PREFIXES = ["health.vaxGuide.", "health.deferral.", "health.fitness."] as const;
const NEW_ROUND_KEYS: readonly MessageKey[] = [
  "health.round.progressDeferred",
  "health.round.progressDeferredOne",
  "health.round.exclusionKind",
  "health.round.exclusionKind.OTHER",
  "health.round.exclusionKind.NOT_ELIGIBLE",
  "health.round.exclusionKind.NO_DOSE_OWED",
  "health.round.exclusionKind.LEFT_THE_HERD",
  "health.round.exclusionKindSickHint",
  "health.round.owedExcludeHint",
  "health.round.owedNoAdd",
  // Verification round 3 (RI12): a dose a decision on another list ended.
  "health.round.endedElsewhere",
  "health.round.openHolds",
  "health.round.openHoldsOne",
];
const NEW_FORM_KEYS: readonly MessageKey[] = [
  "health.form.deferredHeading",
  "health.form.vaccinatedAnyway",
  "health.form.vaccinatedAnywayHint",
  "health.form.vaccineDeferralWarning",
  "health.form.alreadyDosedOrDeferredAll",
];
const NEW_DUTY_KEYS: readonly MessageKey[] = [
  "taskGen.owed_vaccine_dose_session",
  "taskGen.owed_vaccine_dose_session_part",
  "taskGen.vaccine_fitness_vet_review",
];
const NEW_REFUSAL_KEYS: readonly MessageKey[] = [
  "serverErrors.vaccineDeferred",
  "serverErrors.vaccineDeferredMany",
  "serverErrors.vaccineDeferralGivenNotTarget",
  "serverErrors.fitnessFeverTemperature",
  "serverErrors.fitnessTemperatureIsFever",
  "serverErrors.exclusionNoDoseOwedOwner",
  "serverErrors.exclusionKindVaccineOnly",
  "serverErrors.owedRoundAddition",
  "serverErrors.fitnessMarkVoidForbidden",
  "serverErrors.fitnessMarkAlreadyVoided",
];
// Verification round 2 (P2 step 4): the duty board's skip dialog says what
// skipping a vaccine list does to the goats it left out.
const NEW_SKIP_KEYS: readonly MessageKey[] = [
  "tasks.skip.vaccineRoundHint",
  "tasks.skip.owedRoundHint",
];
// Rewritten here, listed in health-08-worm-checks' rows: flagged, not re-listed.
const CHANGED_ELSEWHERE: readonly MessageKey[] = [
  "health.form.drenchGapVaccineWarning",
  "health.form.drenchGapVaccineWarningOne",
  "health.form.drenchGapAnimalDrench",
  "health.form.drenchGapAnimalDrenchNoProduct",
];
// Only placeholders and punctuation: the Telugu may equal the English.
const PLACEHOLDER_ONLY = new Set<MessageKey>(["health.deferral.line"]);

// dated-repeats-and-young-stock-guards re-baseline: the deferral strings it
// added under these prefixes carry its own flags (review-packet.dated-repeats
// .test.ts; its repair 1's two, review-packet.dated-repeats-repair1.test.ts),
// not this cluster's.
const DATED_REPEATS_KEYS: ReadonlySet<string> = new Set([
  "health.vaxGuide.reason.secondDoseSeason",
  "health.deferral.spacingMonthDose",
  "health.deferral.spacingMonthListed",
  "health.deferral.spacingMonthHold",
  "health.deferral.secondDoseSeason",
  "health.deferral.spacingFmdFirstDose",
  "health.deferral.spacingFmdFirstDue",
]);
// herd-vaccines-01-cadence re-baseline: the guide keys it added carry its own
// flags (review-packet.herd-vaccines-01.test.ts), not this cluster's.
const HERD_VACCINES_01_KEYS: ReadonlySet<string> = new Set([
  "health.vaxGuide.step5Cold",
  "health.vaxGuide.step5Live",
  "health.vaxGuide.step5Needle",
  "health.vaxGuide.step5Site",
  "health.vaxGuide.step5Dose",
  "health.vaxGuide.step5Sharps",
  "health.vaxGuide.step5NeedleStick",
  "health.vaxGuide.step7",
  "health.vaxGuide.step8",
  "health.vaxGuide.reminder",
]);
// quarantine-v2 re-baseline: the two deferral reasons it added (the
// quarantine drench spacing and the release day), their lines and guide
// bullets carry its own flags (review-packet.quarantine-v2.test.ts), and so
// does the line its round B's repair 4 added for a doe that looked late in
// pregnancy at arrival (review-packet.quarantine-v2-b-repair4.test.ts), and the
// one its repair 6 added for a quarantine drench whose day has passed
// (review-packet.quarantine-v2-b-repair6.test.ts).
const QUARANTINE_V2_KEYS: ReadonlySet<string> = new Set([
  "health.deferral.pprLateLook",
  "health.deferral.quarantineDrenchOverdue",
  "health.vaxGuide.reason.quarantineDrench",
  "health.vaxGuide.reason.releasedToday",
  "health.deferral.quarantineDrench",
  "health.deferral.quarantineDrenchDose",
  "health.deferral.quarantineDrenchListed",
  "health.deferral.quarantineDrenchOwed",
  "health.deferral.releasedToday",
]);
const PREFIXED = KEYS.filter(
  (key) =>
    NEW_PREFIXES.some((prefix) => key.startsWith(prefix)) &&
    !DATED_REPEATS_KEYS.has(key) &&
    !HERD_VACCINES_01_KEYS.has(key) &&
    !QUARANTINE_V2_KEYS.has(key),
);
const EXTRA_ROWS = [...PREFIXED, ...NEW_FORM_KEYS, ...NEW_SKIP_KEYS];
const NEW_KEYS = [...EXTRA_ROWS, ...NEW_ROUND_KEYS, ...NEW_DUTY_KEYS, ...NEW_REFUSAL_KEYS];
const ROWS = new Map(reviewSections().flatMap((section) => section.rows).map((row) => [row.key, row]));

describe("the herd-round-deferrals-and-spacing rows of the packet", () => {
  // herd-round-deferrals-and-spacing matrix: HRDS-F6
  it("adds the guide, the reasons, the Not-fit panel and the review's strings before te-fu-03's tail", () => {
    expect(PREFIXED.length).toBeGreaterThan(55);
    const tail = NATIVE_REVIEW_EXTRA_KEYS.indexOf("team.notifications.class.kidding_watch");
    expect(tail).toBeGreaterThan(-1);
    for (const key of EXTRA_ROWS) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
      expect(NATIVE_REVIEW_EXTRA_KEYS.indexOf(key), key).toBeLessThan(tail);
    }
    for (const key of NEW_REFUSAL_KEYS) {
      expect(NATIVE_REVIEW_REFUSAL_KEYS.filter((refusal) => refusal === key), key).toHaveLength(1);
    }
    for (const key of CHANGED_ELSEWHERE) {
      expect(NATIVE_REVIEW_EXTRA_KEYS.filter((extra) => extra === key), key).toHaveLength(1);
    }
  });

  it("shows each new or rewritten string once, with its own Telugu", () => {
    for (const key of [...NEW_KEYS, ...CHANGED_ELSEWHERE]) {
      const row = ROWS.get(key);
      expect(row, key).toBeDefined();
      expect(row!.te, key).toBeTruthy();
      if (!PLACEHOLDER_ONLY.has(key)) expect(row!.te, key).not.toBe(EN[key]);
    }
  });

  it("flags each one as new or changed here, with its watch words still in the Telugu", () => {
    for (const key of [...NEW_KEYS, ...CHANGED_ELSEWHERE]) {
      const marker = CHANGED_ELSEWHERE.includes(key)
        ? "Changed in herd-round-deferrals-and-spacing"
        : "New in herd-round-deferrals-and-spacing";
      const flags = NATIVE_REVIEW_FLAGS.filter((flag) => flag.key === key && flag.note.includes(marker));
      expect(flags, key).toHaveLength(1);
      if (PLACEHOLDER_ONLY.has(key)) continue;
      expect(flags[0]!.watch, key).toBeTruthy();
      expect(TE[key], key).toContain(flags[0]!.watch);
    }
  });

  it("keeps the Telugu's numbers and placeholders the English states", () => {
    const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    const numbers = (text: string) =>
      [...text.replace(/\{\w+\}/g, "").matchAll(/\d+(?:\.\d+)?/g)].map((m) => m[0]).sort();
    for (const key of [...NEW_KEYS, ...CHANGED_ELSEWHERE]) {
      expect(placeholders(TE[key]!), key).toEqual(placeholders(EN[key]));
      expect(numbers(TE[key]!), key).toEqual(numbers(EN[key]));
    }
  });

  it("uses one phrase for 'Not fit today' and one for 'Vaccinated anyway' wherever they are named", () => {
    const notFit = TE["health.fitness.mark"]!;
    expect(TE["health.fitness.legend"]).toBe(notFit);
    for (const key of [
      "health.vaxGuide.reason.notFit",
      "health.vaxGuide.step4",
      "health.round.exclusionKindSickHint",
      "health.fitness.markCount",
      "health.fitness.markCountOne",
    ] as const) {
      expect(TE[key], key).toContain(notFit);
    }
    const anyway = TE["health.form.vaccinatedAnyway"]!.split(" (")[0]!;
    // herd-vaccines-01-cadence re-baseline: the tick moved with the camp
    // sentence from step 6 to step 8.
    for (const key of ["health.vaxGuide.step8", "serverErrors.vaccineDeferred", "serverErrors.vaccineDeferredMany"] as const) {
      expect(TE[key], key).toContain(anyway);
    }
  });
});
