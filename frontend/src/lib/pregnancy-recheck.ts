/**
 * breeding-04: a pregnancy check that could not tell ("Not sure — check
 * again") plans the next check. Mirrors backend/app/services/breeding.py
 * (RECHECK_DEFAULT_DAYS, RECHECK_LATEST_GESTATION_DAY, default_recheck_date,
 * first_planned_check_date); backend-constants-parity.test.ts pins the
 * numbers to the backend's.
 *
 * Both recheck numbers are domain choices awaiting the vet's sign-off
 * (docs/clinical-signoff.md, Q15).
 */

import { farmVocabulary } from "@/lib/farm-vocabulary";
import { addDays } from "@/lib/format";

/** The next check is due this many days after the scan that could not tell. */
export const RECHECK_DEFAULT_DAYS = 14;
/** …and never after this gestation day: by then a scan can tell. */
export const RECHECK_LATEST_GESTATION_DAY = 60;

/** The last day a recheck may be planned for (ISO dates). */
export function latestRecheckDate(breedingDate: string): string {
  return addDays(breedingDate, RECHECK_LATEST_GESTATION_DAY);
}

/** RECHECK_DEFAULT_DAYS after the scan, capped at latestRecheckDate. */
export function defaultRecheckDate(breedingDate: string, scanDate: string): string {
  const usual = addDays(scanDate, RECHECK_DEFAULT_DAYS);
  const latest = latestRecheckDate(breedingDate);
  return usual < latest ? usual : latest;
}

/** The check every service is planned with: day 32 after the service
 * (planned_ultrasound_date, backend/app/models/helpers.py). */
export function plannedCheckDate(breedingDate: string): string {
  return addDays(breedingDate, farmVocabulary.facts.pregnancyCheckDays);
}

/**
 * The service's first planned pregnancy check. A "not sure" recheck only
 * ever moves the record's ultrasound_date later than the day-32 check, so
 * the earlier of the two is the check the service was first planned for.
 * It is the earliest day a scan may answer Pregnant (or Not sure): before it
 * no scan can see a pregnancy, and the planned check is itself the next look.
 * Null for a legacy record with no planned check, as on the server
 * (first_planned_check_date).
 */
export function firstPlannedCheckDate(record: {
  breeding_date: string;
  ultrasound_date: string | null;
}): string | null {
  if (record.ultrasound_date === null) return null;
  const planned = plannedCheckDate(record.breeding_date);
  return record.ultrasound_date < planned ? record.ultrasound_date : planned;
}
