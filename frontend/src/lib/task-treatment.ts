/**
 * medicine-fu-01 (G3): the hint under a duty's 'Record a treatment' link, on
 * the worker board and the manager board alike. The external-parasite check
 * and the tick re-treat duty ask the crew to note 5 goats' ear tags and count
 * their live ticks before a pen is treated (the acaricide procedure's step 5),
 * because the pen's record asks for those counts; every other treatment duty
 * keeps the plain hint.
 */

import type { MessageKey } from "@/lib/i18n/en";

/** The SPRAYING duties whose treatment record asks the tick question. */
export const TICK_HINT_TITLE_KEYS: ReadonlySet<string> = new Set([
  "ectoparasite_check_round",
  "tick_retreat",
]);

export function treatmentHintKey(task: {
  category: string;
  title_key?: string | null;
  treatment_record_url?: string | null;
}): MessageKey {
  const form = recordFormKind(task.treatment_record_url);
  if (form === "samples") return "tasks.recordSamplesHint";
  if (form === "arrival") return "tasks.recordArrivalHint";
  if (form === "goat") return "tasks.openGoatHint";
  if (form === "pregnancy") return "tasks.recordPregnancyHint";
  if (task.title_key != null && SKIN_REPEAT_KEYS.has(task.title_key)) {
    return "tasks.recordTreatmentHintSkinRepeat";
  }
  if (task.title_key != null && QUARANTINE_TREATMENT_KEYS.has(task.title_key)) {
    return "tasks.recordTreatmentHintQuarantine";
  }
  return task.category === "SPRAYING" && task.title_key != null && TICK_HINT_TITLE_KEYS.has(task.title_key)
    ? "tasks.recordTreatmentHintTicks"
    : "tasks.recordTreatmentHint";
}

/** quarantine-v2 round B: the treatment steps whose Done needs a treatment
 * record for every goat they list (the backend's TREATMENT_RECORD_REQUIRED). */
export const QUARANTINE_TREATMENT_KEYS: ReadonlySet<string> = new Set([
  "quarantine_skin_treatment",
  "quarantine_skin_repeat",
  "quarantine_skin_repeat_late",
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_tick_fever_treatment",
]);

/** Repair 5 (R58; the dipping procedure): the shed's second treatments. A dip
 * is tried on 5 to 10 goats first and the rest are dipped the next day. */
const SKIN_REPEAT_KEYS: ReadonlySet<string> = new Set([
  "quarantine_skin_repeat",
  "quarantine_skin_repeat_late",
]);

/** Repair 5: a repeat treatment counts only 14 days after the last one, so its
 * record opens on its due day and never before it. */
export function treatmentNotDueYet(
  task: { title_key?: string | null; due_date: string },
  today: string,
): boolean {
  return (
    task.title_key != null &&
    (SKIN_REPEAT_KEYS.has(task.title_key) || task.title_key === "quarantine_mange_repeat") &&
    task.due_date > today
  );
}

export type RecordFormKind = "samples" | "arrival" | "goat" | "pregnancy";

/** quarantine-v2 round B: a duty's record link that opens a form rather than
 * the treatment record: the samples and results page, or the arrival check
 * (the scheduled day-1, day-18 and day-30 steps keep their Done in round B
 * and link their form here); repair 5: the goat on her batch's page (the vet's
 * look, a scouring kid, a pregnancy review), or the pregnancy record. */
export function recordFormKind(url: string | null | undefined): RecordFormKind | null {
  if (typeof url !== "string") return null;
  if (url.startsWith("/health/samples")) return "samples";
  if (/^\/health\/quarantine\/\d+\/arrival(\?|$)/.test(url)) return "arrival";
  if (/^\/health\/quarantine\/\d+(\?|$)/.test(url)) return "goat";
  if (/^\/breeding\?record_pregnancy=\d+/.test(url)) return "pregnancy";
  return null;
}

/** The link's label on the manager board ("tasks") or the tablet ("worker"). */
export function recordLinkLabelKey(
  url: string | null | undefined,
  board: "tasks" | "worker",
): MessageKey {
  const form = recordFormKind(url);
  if (form === "samples") return board === "tasks" ? "tasks.recordSamples" : "worker.recordSamples";
  if (form === "arrival") {
    return board === "tasks" ? "tasks.recordArrivalCheck" : "worker.recordArrivalCheck";
  }
  if (form === "goat") return "tasks.openGoat";
  if (form === "pregnancy") return "tasks.recordPregnancy";
  return board === "tasks" ? "tasks.recordTreatment" : "worker.recordTreatment";
}
