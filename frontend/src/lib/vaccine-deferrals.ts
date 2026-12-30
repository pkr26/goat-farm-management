/**
 * herd-round-deferrals-and-spacing: the words of the one deferral rule.
 *
 * The server (backend/app/services/vaccine_deferrals.py) decides which goats
 * a vaccine list leaves out on a day and from when each one's dose is owed;
 * every surface (a herd round's panel, a batch duty's review, an unlinked
 * pen review, the one-animal form) renders those deferrals through
 * `deferralText`, and the 'Before you vaccinate' procedure's step-1 bullets
 * (components/vaccination-guide.tsx) say the same reasons in the crew's
 * words. A reason a newer server sends that this client does not know reads
 * as the generic 'left out' line, never a wrong instruction.
 */

import type { VaccineDeferralOut } from "@/api/generated/models";
import type { Language, TFn } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { formatDate } from "@/lib/format";
import { programmeLabel } from "@/lib/task-title";

/** DeferralReason (backend models/enums.py), in the rule's precedence. */
export const DEFERRAL_REASONS = [
  "DISEASE_HOLD",
  "QUIET_PERIOD",
  "BAKRID_FMD",
  "BAKRID_VACCINE",
  "MARKET_READY_FMD",
  "PPR_LATE_PREGNANCY",
  "PPR_POSSIBLE_PREGNANCY",
  "LIVE_VACCINE_POSSIBLE_PREGNANCY",
  "PPR_PREGNANCY_DAY_UNKNOWN",
  "EARLY_PREGNANCY",
  "FMD_CLOSTRIDIAL_SPACING",
  "FITNESS",
  // dated-repeats-and-young-stock-guards: a second PPR or goat pox dose after
  // a juvenile one waits out June to September (repair 1: by the dose, on its
  // dose day, on every herd-type list).
  "JUVENILE_SECOND_DOSE_SEASON",
  // quarantine-v2 (H08-GAP, R11): a goat in batch quarantine gets no PPR,
  // goat pox, FMD, HS or CCPP within 7 days after a drench, while her
  // quarantine drench is owed, or in the week before a drench step listing her.
  "QUARANTINE_DRENCH_SPACING",
  // quarantine-v2 (OD-18 3.3, R32): no vaccine on the day she leaves quarantine.
  "RELEASED_TODAY",
] as const;
export type DeferralReasonCode = (typeof DEFERRAL_REASONS)[number];

/** The 'Before you vaccinate' step-1 bullet each reason is (one list of
 *  reasons for the crew: every reason has a bullet, every bullet a reason). */
export const REASON_BULLET: Readonly<Record<DeferralReasonCode, MessageKey>> = {
  DISEASE_HOLD: "health.vaxGuide.reason.diseaseHold",
  QUIET_PERIOD: "health.vaxGuide.reason.nearKidding",
  BAKRID_FMD: "health.vaxGuide.reason.bakridLot",
  BAKRID_VACCINE: "health.vaxGuide.reason.bakridLot",
  MARKET_READY_FMD: "health.vaxGuide.reason.marketReady",
  PPR_LATE_PREGNANCY: "health.vaxGuide.reason.mayBeInKid",
  PPR_POSSIBLE_PREGNANCY: "health.vaxGuide.reason.mayBeInKid",
  LIVE_VACCINE_POSSIBLE_PREGNANCY: "health.vaxGuide.reason.mayBeInKid",
  PPR_PREGNANCY_DAY_UNKNOWN: "health.vaxGuide.reason.mayBeInKid",
  EARLY_PREGNANCY: "health.vaxGuide.reason.earlyPregnancy",
  FMD_CLOSTRIDIAL_SPACING: "health.vaxGuide.reason.spacing",
  FITNESS: "health.vaxGuide.reason.notFit",
  JUVENILE_SECOND_DOSE_SEASON: "health.vaxGuide.reason.secondDoseSeason",
  QUARANTINE_DRENCH_SPACING: "health.vaxGuide.reason.quarantineDrench",
  RELEASED_TODAY: "health.vaxGuide.reason.releasedToday",
};

/** The step-1 bullets, in the procedure's order. */
export const REASON_BULLETS: readonly MessageKey[] = [
  "health.vaxGuide.reason.diseaseHold",
  "health.vaxGuide.reason.mayBeInKid",
  "health.vaxGuide.reason.nearKidding",
  "health.vaxGuide.reason.earlyPregnancy",
  "health.vaxGuide.reason.bakridLot",
  "health.vaxGuide.reason.spacing",
  "health.vaxGuide.reason.quarantineDrench",
  "health.vaxGuide.reason.releasedToday",
  "health.vaxGuide.reason.marketReady",
  "health.vaxGuide.reason.secondDoseSeason",
  "health.vaxGuide.reason.notFit",
];

/** Mirrors of the rule's constants (backend-constants-parity.test.ts). */
export const FEVER_THRESHOLD_C = 40.0;
export const FITNESS_FAMACHA_MIN = 4;
export const FITNESS_BCS_MIN = 2.0;
export const FITNESS_RECHECK_MIN_DAYS = 14;
export const BATCH_FEVER_RECHECK_DAYS = 7;

/** FitnessSign (backend models/enums.py), in the crew's order of looking. */
export const FITNESS_SIGNS = ["FAMACHA_4_5", "BOTTLE_JAW", "BCS_UNDER_2", "FEVER", "ILL"] as const;
export type FitnessSignCode = (typeof FITNESS_SIGNS)[number];
export const FITNESS_SIGN_LABEL: Readonly<Record<FitnessSignCode, MessageKey>> = {
  FAMACHA_4_5: "health.fitness.sign.FAMACHA_4_5",
  BOTTLE_JAW: "health.fitness.sign.BOTTLE_JAW",
  BCS_UNDER_2: "health.fitness.sign.BCS_UNDER_2",
  FEVER: "health.fitness.sign.FEVER",
  ILL: "health.fitness.sign.ILL",
};

/** The exclusion kinds a person may choose (LEFT_THE_HERD is the server's). */
export const EXCLUSION_KINDS = ["OTHER", "NOT_ELIGIBLE", "NO_DOSE_OWED"] as const;
export type ExclusionKindCode = (typeof EXCLUSION_KINDS)[number];
export const EXCLUSION_KIND_LABEL: Readonly<Record<string, MessageKey>> = {
  OTHER: "health.round.exclusionKind.OTHER",
  NOT_ELIGIBLE: "health.round.exclusionKind.NOT_ELIGIBLE",
  NO_DOSE_OWED: "health.round.exclusionKind.NO_DOSE_OWED",
  LEFT_THE_HERD: "health.round.exclusionKind.LEFT_THE_HERD",
};

/** The owed-doses round's title key (backend services/health.py
 *  OWED_DOSE_SESSION_ROUND_KEY). */
export const OWED_DOSE_SESSION_ROUND_KEY = "owed_vaccine_dose_session";

/** herd-vaccines-01-cadence: a farm's first PPR and Goat Pox rounds' title
 *  keys (backend services/herd_series.py FIRST_ROUND_KEYS). */
export const FIRST_ROUND_KEYS: ReadonlySet<string> = new Set([
  "ppr_first_round",
  "goat_pox_first_round",
]);

/** verification round 2 (P2 step 4): what skipping a herd-level vaccine list
 *  does to the goats it left out, said in the skip dialog before the owner
 *  confirms. A person's skip of an owed-doses list keeps its goats owed (they
 *  are listed again at the next 1st or 15th); of any other vaccine round, the
 *  herd skips that dose and the goats it left out are not asked again for it
 *  (backend services/health_rounds.owed_doses). A purchase batch's duty is
 *  never skippable by hand (taskSkipUnavailable) and a goat's own duty leaves
 *  nobody out, so neither gets a line. */
export function vaccineSkipHintKey(task: {
  category: string;
  animal_id: number | null;
  purchase_batch_id: number | null;
  title_key?: string | null;
}): MessageKey | null {
  if (task.category !== "VACCINE" || task.animal_id !== null || task.purchase_batch_id !== null) {
    return null;
  }
  if (task.title_key === OWED_DOSE_SESSION_ROUND_KEY) return "tasks.skip.owedRoundHint";
  // herd-vaccines-01-cadence: a skipped first round is put off, never ended.
  if (task.title_key && FIRST_ROUND_KEYS.has(task.title_key)) return "tasks.skip.firstRoundHint";
  return "tasks.skip.vaccineRoundHint";
}

function detailString(detail: VaccineDeferralOut["detail"], name: string): string | undefined {
  const value = detail?.[name];
  return typeof value === "string" && value !== "" ? value : undefined;
}

function detailNumber(detail: VaccineDeferralOut["detail"], name: string): number | undefined {
  const value = detail?.[name];
  return typeof value === "number" ? value : undefined;
}

function signsText(detail: VaccineDeferralOut["detail"], t: TFn): string {
  const signs = detail?.signs;
  if (!Array.isArray(signs)) return "";
  return signs
    .filter((sign): sign is FitnessSignCode => (FITNESS_SIGNS as readonly unknown[]).includes(sign))
    .map((sign) => t(FITNESS_SIGN_LABEL[sign]))
    .join(", ");
}

/** Why the list leaves her out, in the worker's language. */
export function deferralText(deferral: VaccineDeferralOut, t: TFn, language: Language): string {
  const detail = deferral.detail ?? {};
  const date = (name: string) => {
    const value = detailString(detail, name);
    return value ? formatDate(value, language) : "";
  };
  switch (deferral.reason) {
    case "DISEASE_HOLD": {
      if (detailString(detail, "variant") === "in_contact") return t("health.deferral.inContact");
      const disease = detailString(detail, "disease");
      const since = detailString(detail, "since");
      return disease && since
        ? t("health.deferral.diseaseHold", { disease, since: formatDate(since, language) })
        : t("health.deferral.diseaseHoldNoDetail");
    }
    case "QUIET_PERIOD":
      switch (detailString(detail, "variant")) {
        case "near_term":
          return t("health.deferral.nearTerm", { ekd: date("ekd") });
        case "kidded":
          return t("health.deferral.kidded", { on: date("on") });
        case "aborted":
          return t("health.deferral.aborted", { on: date("on") });
        default:
          return t("health.deferral.kiddingPen");
      }
    case "BAKRID_FMD":
      return t("health.deferral.bakridFmd", { festival: date("festival") });
    case "BAKRID_VACCINE":
      return t("health.deferral.bakridVaccine", { festival: date("festival") });
    case "MARKET_READY_FMD":
      return t("health.deferral.marketReady");
    case "PPR_LATE_PREGNANCY":
      // quarantine-v2 round B, repair 4: a doe the arrival check saw late in
      // pregnancy has no gestation day until her records settle it.
      return detailString(detail, "variant") === "arrival_look"
        ? t("health.deferral.pprLateLook", { on: date("on") })
        : t("health.deferral.pprLate", { day: detailNumber(detail, "gestation_day") ?? "" });
    case "PPR_POSSIBLE_PREGNANCY":
      return t("health.deferral.pprPossible");
    case "LIVE_VACCINE_POSSIBLE_PREGNANCY":
      // Repair 1: the line names the live vaccine (goat pox or anthrax).
      return deferral.programme == null
        ? t("health.deferral.livePossibleUnnamed")
        : t("health.deferral.livePossible", { programme: programmeLabel(deferral.programme, language) });
    case "PPR_PREGNANCY_DAY_UNKNOWN":
      return t("health.deferral.pprDayUnknown");
    case "EARLY_PREGNANCY":
      return t("health.deferral.early", { day: detailNumber(detail, "gestation_day") ?? "" });
    case "FMD_CLOSTRIDIAL_SPACING":
      // dated-repeats-and-young-stock-guards (register Q6): on a kids' or
      // booster list an ET step this month moves a kid's FMD to next month's
      // kids' round (month_dose, month_listed), and until that round's day no
      // list gives it (month_hold). Repair 1 (R37): a Bakrid sale male's FMD
      // goes first in the week before his 60 days without FMD, and his ET,
      // tetanus or Black Quarter dose waits for it (fmd_first_dose,
      // fmd_first_due: new detail keys, so an older bundle never misreads an
      // FMD date). A variant this client does not know reads as the generic
      // line, never a wrong instruction; a row with no variant (none the server
      // writes) keeps the reason's own 7-day line.
      switch (detailString(detail, "variant")) {
        case undefined:
        case "dose":
          return t("health.deferral.spacingDose", { on: date("on") });
        case "listed":
          return t("health.deferral.spacingListed", { due: date("due") });
        case "month_dose":
          return t("health.deferral.spacingMonthDose", { on: date("on") });
        case "month_listed":
          return t("health.deferral.spacingMonthListed", { due: date("due") });
        case "month_hold":
          return t("health.deferral.spacingMonthHold", { until: date("until") });
        case "fmd_first_dose":
          return t("health.deferral.spacingFmdFirstDose", { fmd_on: date("fmd_on") });
        case "fmd_first_due":
          return t("health.deferral.spacingFmdFirstDue", {
            fmd_due: date("fmd_due"),
            fmd_by: date("fmd_by"),
          });
        default:
          return t("health.deferral.unknown", { reason: deferral.reason });
      }
    case "QUARANTINE_DRENCH_SPACING":
      // quarantine-v2 (R11): after a drench (dose), before a drench step that
      // lists her (listed; overdue: its day has passed and it is still owed,
      // round B repair 6), or while her quarantine drench is owed (owed). A
      // variant this client does not know reads as the generic line.
      switch (detailString(detail, "variant")) {
        case undefined:
          return t("health.deferral.quarantineDrench");
        case "dose":
          return t("health.deferral.quarantineDrenchDose", { on: date("on") });
        case "listed":
          return t("health.deferral.quarantineDrenchListed", { due: date("due") });
        case "overdue":
          return t("health.deferral.quarantineDrenchOverdue", { due: date("due") });
        case "owed":
          return t("health.deferral.quarantineDrenchOwed", { since: date("since") });
        default:
          return t("health.deferral.unknown", { reason: deferral.reason });
      }
    case "RELEASED_TODAY":
      return t("health.deferral.releasedToday", { on: date("on") });
    case "FITNESS":
      return t("health.deferral.fitness", { marked_on: date("marked_on"), signs: signsText(detail, t) });
    case "JUVENILE_SECOND_DOSE_SEASON":
      // The rule judges PPR, goat pox and an unnamed vaccine (repair 1, R39);
      // a row without its vaccine names both live vaccines.
      return t("health.deferral.secondDoseSeason", {
        programme:
          deferral.programme == null
            ? ["PPR", "Goat Pox"].map((name) => programmeLabel(name, language)).join(", ")
            : programmeLabel(deferral.programme, language),
      });
    default:
      return t("health.deferral.unknown", { reason: deferral.reason });
  }
}

/** From when her dose is owed (estimated when the server projects it). */
export function owedText(deferral: VaccineDeferralOut, t: TFn, language: Language): string {
  if (!deferral.give_from) return t("health.deferral.owedWhenEnds");
  const date = formatDate(deferral.give_from, language);
  return deferral.give_from_estimated
    ? t("health.deferral.owedFromEstimated", { date })
    : t("health.deferral.owedFrom", { date });
}

/** One deferral as a list line: the goat, the vaccine, why, from when. */
export function deferralLine(deferral: VaccineDeferralOut, t: TFn, language: Language): string {
  return t("health.deferral.line", {
    tag: deferral.animal_tag ?? `#${deferral.animal_id}`,
    programme:
      deferral.programme == null ? t("health.deferral.anyVaccine") : programmeLabel(deferral.programme, language),
    text: deferralText(deferral, t, language),
    owed: owedText(deferral, t, language),
  });
}

/** The deferrals of a review grouped by goat, in the server's order. */
export function deferralsByAnimal(
  deferrals: readonly VaccineDeferralOut[],
): Map<number, VaccineDeferralOut[]> {
  const grouped = new Map<number, VaccineDeferralOut[]>();
  for (const deferral of deferrals) {
    const rows = grouped.get(deferral.animal_id) ?? [];
    rows.push(deferral);
    grouped.set(deferral.animal_id, rows);
  }
  return grouped;
}

/** A 'Not fit today' mark's id on a FITNESS deferral (to void it). */
export function fitnessMarkId(deferral: VaccineDeferralOut): number | null {
  if (deferral.reason !== "FITNESS") return null;
  const value = deferral.detail?.mark_id;
  return typeof value === "number" ? value : null;
}
