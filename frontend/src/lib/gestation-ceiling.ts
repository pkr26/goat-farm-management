/**
 * breeding-05: the last day a pregnancy check result or a pregnancy loss can
 * be dated.
 *
 * No goat carries longer than the species' longest gestation (200 days,
 * GOAT_PROFILE.max_gestation_days), so record_ultrasound_result() and
 * mark_aborted() (backend/app/services/breeding.py) refuse a date after the
 * recorded service date + 200, and the DB CHECKs
 * ck_breeding_records_result_within_max_gestation and
 * ck_breeding_loss_within_max_gestation hold the same line. A pregnancy
 * recorded from an off-farm or unrecorded service (breeding-01) is the one
 * exception, for its loss: its service date is only an estimate, so its
 * kidding window and, since breeding-fu-01, its loss window both run to 200
 * days after its confirmation (lossCeilingAnchor). A pregnancy check result
 * is never entered for such a record (it is created already confirmed).
 *
 * The dialogs default to, and cap their date at, the earlier of today and
 * that day. Call these on every render, not memoised on the day a dialog
 * opened: a dialog held open across midnight must move with the farm's day
 * (as RecordKiddingDialog does). backend-constants-parity.test.ts pins the
 * 200 days to the backend's.
 */

import { farmVocabulary } from "@/lib/farm-vocabulary";
import { addDays, farmToday } from "@/lib/format";
import { expectedKiddingFrom } from "@/lib/pregnancy-estimate";

/** The day a pregnancy's loss window counts from (breeding-fu-01): its
 * confirmation when the service date is an estimate (as record_kidding()
 * and mark_aborted() anchor it), otherwise the recorded service date. */
export function lossCeilingAnchor(record: {
  breeding_date: string;
  service_date_estimated?: boolean | null;
  ultrasound_result_date?: string | null;
}): string {
  return record.service_date_estimated && record.ultrasound_result_date
    ? record.ultrasound_result_date
    : record.breeding_date;
}

/** The recorded service date + the longest goat gestation (ISO dates). */
export function gestationCeiling(breedingDate: string): string {
  return addDays(breedingDate, farmVocabulary.facts.gestationWindowDays.max);
}

/** The latest day a result or loss of this service can be dated: today,
 * or the gestation ceiling once the pregnancy has run past it. */
export function latestPregnancyFactDate(breedingDate: string, today: string = farmToday()): string {
  const ceiling = gestationCeiling(breedingDate);
  return ceiling < today ? ceiling : today;
}

/** True once the farm's today is after the gestation ceiling, so the dialog
 * can no longer open on today and says why. */
export function pastGestationCeiling(breedingDate: string, today: string = farmToday()): boolean {
  return gestationCeiling(breedingDate) < today;
}

/**
 * The latest day a Pregnant scan result of this service can be dated.
 *
 * Up to the ceiling day it is latestPregnancyFactDate: she may still be
 * carrying (the server lets her kid up to the service + 200 days), so a
 * Pregnant answer dated today is what the worker saw today.
 *
 * Once the pregnancy has run past the ceiling she can no longer be carrying:
 * every answer is an old scan entered late, and the date box only holds the
 * last day a result can be dated. A Pregnant result is the floor of her
 * kidding (record_kidding() refuses a kidding before the confirmation), so
 * one dated on that placeholder, or on any day after her expected kidding
 * day (service + 150, GOAT_PROFILE.gestation_days), would leave her kidding
 * recordable only from that late day, and her kids' birth dates and every
 * date built on them late with it. So it stops at her expected kidding day,
 * and the worker enters the day she was really scanned.
 */
export function latestPregnantScanDate(
  breedingDate: string,
  today: string = farmToday(),
): string {
  return pastGestationCeiling(breedingDate, today)
    ? expectedKiddingFrom(breedingDate)
    : latestPregnancyFactDate(breedingDate, today);
}
