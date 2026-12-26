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

export function treatmentHintKey(task: { category: string; title_key?: string | null }): MessageKey {
  return task.category === "SPRAYING" && task.title_key != null && TICK_HINT_TITLE_KEYS.has(task.title_key)
    ? "tasks.recordTreatmentHintTicks"
    : "tasks.recordTreatmentHint";
}
