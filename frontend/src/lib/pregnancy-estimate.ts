/**
 * breeding-01: the estimated service date of a pregnancy the farm did not see
 * start — a doe bought already in kid at the market, or covered by the
 * seller's or a neighbour's buck.
 *
 * The crew rarely knows the service date. They know one of four things, and
 * each gives the date the record needs (POST /api/breeding/unrecorded-service
 * takes `estimated_service_date`):
 *
 * - the service date itself (seen, or told by the seller);
 * - the seller's "she is N months pregnant", on the day it was confirmed;
 * - an expected kidding date (from a vet or a previous record);
 * - the foetal age a scan gave, on the day of the scan.
 *
 * Mirrors backend/app/services/breeding.py (pregnancy_bucket_for and the
 * record's validations) and backend/app/models/species.py (GOAT_PROFILE);
 * backend-constants-parity.test.ts pins the numbers.
 */

import { addDays, daysBetween } from "@/lib/format";

/** Goat gestation (GOAT_PROFILE.gestation_days): EKD = service + 150. */
export const GESTATION_DAYS = 150;
/** Gestation day of the PREGNANCY_EARLY -> PREGNANCY_LATE step-up
 * (GOAT_PROFILE.pregnancy_late_day). */
export const PREGNANCY_LATE_DAY = 100;
/** Days before the expected kidding a doe moves to DELIVERY
 * (GOAT_PROFILE.prepartum_move_lead_days); day 135 of gestation. */
export const PREPARTUM_MOVE_LEAD_DAYS = 15;
/** Longest goat gestation the app accepts (GOAT_PROFILE.max_gestation_days). */
export const MAX_GESTATION_DAYS = 200;
/** A pregnancy can be confirmed from about this day after the service
 * (services/breeding.py MIN_CONFIRMATION_GESTATION_DAYS). */
export const MIN_CONFIRMATION_GESTATION_DAYS = 25;
/** Average days in a month, for the seller's "N months pregnant". */
export const DAYS_PER_MONTH = 30.4;

export const ESTIMATE_MODES = [
  "serviceDate",
  "monthsPregnant",
  "expectedKidding",
  "foetalAge",
] as const;
export type EstimateMode = (typeof ESTIMATE_MODES)[number];

export interface EstimateInputs {
  /** The day the pregnancy was confirmed (YYYY-MM-DD). */
  confirmedOn: string;
  serviceDate?: string;
  /** The seller's months pregnant on the confirmation day (0.5 steps allowed). */
  monthsPregnant?: number | null;
  expectedKidding?: string;
  /** Foetal age in days on the confirmation (scan) day. */
  foetalAgeDays?: number | null;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function isIsoDate(value: string | undefined): value is string {
  return typeof value === "string" && ISO_DATE.test(value);
}

/** The estimated service date the inputs give, or null when the chosen
 * mode's input (or the confirmation day it counts back from) is missing. */
export function estimateServiceDate(mode: EstimateMode, inputs: EstimateInputs): string | null {
  switch (mode) {
    case "serviceDate":
      return isIsoDate(inputs.serviceDate) ? inputs.serviceDate : null;
    case "expectedKidding":
      return isIsoDate(inputs.expectedKidding)
        ? addDays(inputs.expectedKidding, -GESTATION_DAYS)
        : null;
    case "monthsPregnant": {
      const months = inputs.monthsPregnant;
      if (!isIsoDate(inputs.confirmedOn) || months === null || months === undefined) return null;
      if (!Number.isFinite(months) || months <= 0) return null;
      return addDays(inputs.confirmedOn, -Math.round(months * DAYS_PER_MONTH));
    }
    case "foetalAge": {
      const days = inputs.foetalAgeDays;
      if (!isIsoDate(inputs.confirmedOn) || days === null || days === undefined) return null;
      if (!Number.isInteger(days) || days <= 0) return null;
      return addDays(inputs.confirmedOn, -days);
    }
  }
}

/** Expected kidding date of a service on `serviceDate`. */
export function expectedKiddingFrom(serviceDate: string): string {
  return addDays(serviceDate, GESTATION_DAYS);
}

/** Gestation day on `onDate` of a service on `serviceDate`. */
export function gestationDayOn(serviceDate: string, onDate: string): number {
  return daysBetween(serviceDate, onDate);
}

export type PregnancyBucket = "PREGNANCY_EARLY" | "PREGNANCY_LATE" | "DELIVERY";

/** The pen a doe belongs in on gestation day `day` (backend
 * pregnancy_bucket_for): before day 100, 100 to 134, from day 135. */
export function pregnancyBucketFor(day: number): PregnancyBucket {
  if (day < PREGNANCY_LATE_DAY) return "PREGNANCY_EARLY";
  if (day < GESTATION_DAYS - PREPARTUM_MOVE_LEAD_DAYS) return "PREGNANCY_LATE";
  return "DELIVERY";
}

/** Why an estimate cannot be recorded, mirroring the server's checks, or null. */
export type EstimateProblem =
  | "afterConfirmation"
  | "tooSoonToConfirm"
  | "tooLongAgo"
  | "confirmedBeforePurchase"
  | "confirmedInFuture";

export function estimateProblem(
  estimate: string,
  confirmedOn: string,
  today: string,
  purchaseDate: string | null,
): EstimateProblem | null {
  if (confirmedOn > today) return "confirmedInFuture";
  if (estimate > confirmedOn) return "afterConfirmation";
  if (daysBetween(estimate, confirmedOn) < MIN_CONFIRMATION_GESTATION_DAYS) {
    return "tooSoonToConfirm";
  }
  if (daysBetween(estimate, today) > MAX_GESTATION_DAYS) return "tooLongAgo";
  if (purchaseDate !== null && confirmedOn < purchaseDate) return "confirmedBeforePurchase";
  return null;
}

/** A manager may record the pregnancy only for a doe bought already in kid:
 * an estimate before her recorded purchase date, with no herd buck named
 * (api/breeding.py). Everything else is the owner's decision. */
export function needsOwner(
  estimate: string | null,
  purchaseDate: string | null,
  namesHerdBuck: boolean,
): boolean {
  if (namesHerdBuck) return true;
  if (purchaseDate === null) return true;
  return estimate !== null && estimate >= purchaseDate;
}

/** breeding-fu-01: a doe under about this many months old on the estimated
 * service date is a doubtful estimate (or the wrong doe): the dialog asks the
 * owner to check before saving. A soft check, not a refusal: Osmanabadi
 * doelings can conceive young. */
export const YOUNG_DOE_CONFIRM_MONTHS = 5;

/** Whole months from `dob` to `onDate` (both YYYY-MM-DD), as the backend's
 * Animal.age_months_on counts them: a month completes on the birth day's
 * date. Never negative. */
export function wholeMonthsOn(dob: string, onDate: string): number {
  const [birthYear, birthMonth, birthDay] = dob.split("-").map(Number) as [number, number, number];
  const [year, month, day] = onDate.split("-").map(Number) as [number, number, number];
  let months = (year - birthYear) * 12 + (month - birthMonth);
  if (day < birthDay) months -= 1;
  return Math.max(months, 0);
}

/** How old the doe was on the estimated service date when that is under
 * YOUNG_DOE_CONFIRM_MONTHS, else null (or when her birth date is unknown, or
 * not before the estimate: the server refuses that). */
export function youngDoeMonthsOn(dob: string | null, estimate: string | null): number | null {
  if (dob === null || estimate === null) return null;
  if (!ISO_DATE.test(dob) || !ISO_DATE.test(estimate) || estimate <= dob) return null;
  const months = wholeMonthsOn(dob, estimate);
  return months < YOUNG_DOE_CONFIRM_MONTHS ? months : null;
}
