/**
 * quarantine-v2 round B: the words for quarantine samples, tests, results,
 * arrival findings and signs, and breeding bars (backend
 * models/quarantine_results; the pages under /health/samples and
 * /health/quarantine read them). A code this catalog does not know renders as
 * the code itself, never a raw key.
 */

import type { MessageKey } from "@/lib/i18n/en";
import type { TFn } from "@/lib/i18n";

export const SAMPLE_KIND_KEYS: Readonly<Record<string, MessageKey>> = {
  FEC_POOLED: "labTest.kind.FEC_POOLED",
  FEC: "labTest.kind.FEC",
  SERUM: "labTest.kind.SERUM",
  JOHNES_FAECES: "labTest.kind.JOHNES_FAECES",
  BLOOD_SMEAR: "labTest.kind.BLOOD_SMEAR",
  SKIN_SCRAPING: "labTest.kind.SKIN_SCRAPING",
  PREGNANCY_SCAN: "labTest.kind.PREGNANCY_SCAN",
};

export const TEST_KEYS: Readonly<Record<string, MessageKey>> = {
  FEC: "labTest.test.FEC",
  RBPT: "labTest.test.RBPT",
  IELISA: "labTest.test.IELISA",
  CFT: "labTest.test.CFT",
  JOHNES_PCR: "labTest.test.JOHNES_PCR",
  JOHNES_ELISA: "labTest.test.JOHNES_ELISA",
  BLOOD_SMEAR: "labTest.test.BLOOD_SMEAR",
  SKIN_SCRAPING: "labTest.test.SKIN_SCRAPING",
  PREGNANCY_SCAN: "labTest.test.PREGNANCY_SCAN",
};

export const RESULT_KEYS: Readonly<Record<string, MessageKey>> = {
  POSITIVE: "labTest.result.POSITIVE",
  NEGATIVE: "labTest.result.NEGATIVE",
  INCONCLUSIVE: "labTest.result.INCONCLUSIVE",
  SAMPLE_FAILED: "labTest.result.SAMPLE_FAILED",
  PREGNANT: "labTest.result.PREGNANT",
  OPEN: "labTest.result.OPEN",
  NOT_SURE: "labTest.result.NOT_SURE",
};

export const ROUTE_KEYS: Readonly<Record<string, MessageKey>> = {
  TRANSRECTAL: "labTest.route.TRANSRECTAL",
  TRANSABDOMINAL: "labTest.route.TRANSABDOMINAL",
};

export const METHOD_KEYS: Readonly<Record<string, MessageKey>> = {
  MCMASTER: "labTest.method.MCMASTER",
  MINI_FLOTAC: "labTest.method.MINI_FLOTAC",
  FLOTAC: "labTest.method.FLOTAC",
  WISCONSIN: "labTest.method.WISCONSIN",
};

export const FINDING_KEYS: Readonly<Record<string, MessageKey>> = {
  ORF: "quarantine.finding.ORF",
  ABSCESS: "quarantine.finding.ABSCESS",
  LAMENESS: "quarantine.finding.LAMENESS",
  FOOT_ROT: "quarantine.finding.FOOT_ROT",
  ITCHY_CRUSTED: "quarantine.finding.ITCHY_CRUSTED",
  TICKS: "quarantine.finding.TICKS",
  LICE: "quarantine.finding.LICE",
  PALE: "quarantine.finding.PALE",
  ORCHITIS: "quarantine.finding.ORCHITIS",
  // Repair 5: the server writes it from the arrival check's tick.
  LATE_PREGNANT: "quarantine.finding.LATE_PREGNANT",
};

export const SIGN_KEYS: Readonly<Record<string, MessageKey>> = {
  COUGH: "quarantine.sign.COUGH",
  FAST_BREATHING: "quarantine.sign.FAST_BREATHING",
  NASAL_DISCHARGE: "quarantine.sign.NASAL_DISCHARGE",
  EYE_DISCHARGE: "quarantine.sign.EYE_DISCHARGE",
  MOUTH_SORES: "quarantine.sign.MOUTH_SORES",
  DIARRHOEA: "quarantine.sign.DIARRHOEA",
  POX_LESIONS: "quarantine.sign.POX_LESIONS",
  FOOT_BLISTERS: "quarantine.sign.FOOT_BLISTERS",
};

export const BAR_KEYS: Readonly<Record<string, MessageKey>> = {
  BRUCELLOSIS_POSITIVE: "quarantine.bar.BRUCELLOSIS_POSITIVE",
  JOHNES_POSITIVE: "quarantine.bar.JOHNES_POSITIVE",
  JOHNES_REACTOR: "quarantine.bar.JOHNES_REACTOR",
  CCPP_CARRIER: "quarantine.bar.CCPP_CARRIER",
  EGGS_AFTER_REDRENCH: "quarantine.bar.EGGS_AFTER_REDRENCH",
  MEAT_ONLY_LITTER: "quarantine.bar.MEAT_ONLY_LITTER",
};

export const CLEARANCE_KEYS: Readonly<Record<string, MessageKey>> = {
  VET_NOTE: "quarantine.clearance.VET_NOTE",
  LAB_RESULT: "quarantine.clearance.LAB_RESULT",
  AHD_NOTE: "quarantine.clearance.AHD_NOTE",
};

/** What the arrival form may tick (GoatArrivalIn.findings); a late pregnancy has
 * its own tick there. */
export const FINDING_CODES = Object.keys(FINDING_KEYS).filter((code) => code !== "LATE_PREGNANT");
export const SIGN_CODES = Object.keys(SIGN_KEYS);
export const FEC_METHOD_CODES = Object.keys(METHOD_KEYS);
export const SCAN_ROUTE_CODES = Object.keys(ROUTE_KEYS);
export const CLEARANCE_CODES = Object.keys(CLEARANCE_KEYS);

/** The results a test can take (the backend's ck_animal_test_results_result). */
export function resultsFor(test: string): string[] {
  if (test === "PREGNANCY_SCAN") return ["PREGNANT", "OPEN", "NOT_SURE"];
  if (test === "FEC") return ["NEGATIVE", "POSITIVE", "SAMPLE_FAILED"];
  return ["NEGATIVE", "POSITIVE", "INCONCLUSIVE", "SAMPLE_FAILED"];
}

/** A code's words through ``keys`` (the code itself when unknown). */
export function codeLabel(t: TFn, keys: Readonly<Record<string, MessageKey>>, code: string): string {
  return Object.hasOwn(keys, code) ? t(keys[code]) : code;
}

/** Several codes' words, joined. */
export function codeList(
  t: TFn,
  keys: Readonly<Record<string, MessageKey>>,
  codes: readonly string[] | null | undefined,
): string {
  return (codes ?? []).map((code) => codeLabel(t, keys, code)).join(", ");
}

/** A whole number typed in a field, or null (blank or not a number). */
export function wholeNumber(raw: string): number | null {
  const text = raw.trim();
  if (!/^\d+$/.test(text)) return null;
  const value = Number(text);
  return Number.isSafeInteger(value) ? value : null;
}

/** quarantine-v2 round B, repair 1 (IR14): a typed count. */
export type ParsedCount = { kind: "blank" } | { kind: "ok"; value: number } | { kind: "invalid" };

// Plain digits; Western grouping (1-3 digits, not starting with 0, then
// groups of 3: 1,200); Indian grouping (1-2 digits, not starting with 0, then
// groups of 2, then a final group of 3: 1,20,000 and 12,34,567).
const PLAIN = /^\d+$/;
const WESTERN = /^[1-9]\d{0,2}(,\d{3})+$/;
const INDIAN = /^[1-9]\d{0,1}(,\d{2})+,\d{3}$/;

/** A typed egg count (or factor, eggs counted, gestation day, kid count): a
 * blank field, a whole number (lab slips write 1,200 and 1,20,000), or
 * unreadable ('40 epg', '12.5', '1,2000', '0,500'): an unreadable field
 * blocks Save, it is never dropped. */
export function parseCount(raw: string): ParsedCount {
  const text = raw.trim();
  if (text === "") return { kind: "blank" };
  if (!(PLAIN.test(text) || WESTERN.test(text) || INDIAN.test(text))) return { kind: "invalid" };
  const value = Number(text.replaceAll(",", ""));
  return Number.isSafeInteger(value) ? { kind: "ok", value } : { kind: "invalid" };
}

/** Whether a typed count is filled but unreadable. */
export function countInvalid(raw: string): boolean {
  return parseCount(raw).kind === "invalid";
}

/** R61, DAHD SVTG 4.2: the organism a positive blood smear shows. */
export const ORGANISM_KEYS: Readonly<Record<string, MessageKey>> = {
  THEILERIA: "labTest.organism.THEILERIA",
  BABESIA: "labTest.organism.BABESIA",
  ANAPLASMA: "labTest.organism.ANAPLASMA",
  OTHER: "labTest.organism.OTHER",
};
export const ORGANISM_CODES = Object.keys(ORGANISM_KEYS);
