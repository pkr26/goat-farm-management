/**
 * Localized rendering for auto-generated duty titles.
 *
 * Task payloads carry `title_key` + `title_args` alongside the legacy English
 * `title` on TaskOut and QuarantineScheduleTaskOut. Manual duties have
 * title_key null. When the key
 * exists in the catalog, the title renders in the worker's language via
 * `taskGen.<key>` with argument interpolation; anything else — a missing
 * field, an unknown key, a manual duty — falls back to `task.title`
 * byte-for-byte, so older payloads and new duty types never render blank.
 *
 * Arg conventions from the contract:
 * - `*_date` values are ISO YYYY-MM-DD and render through the locale-aware
 *   formatDate (Telugu month names in te sessions).
 * - `{month}` arrives as an English month name (cadence rounds) and maps to
 *   the localized taskGen.month.* keys.
 * - `kidding_watch` carries `days_before`; 0 is the due-day labor watch with
 *   the dystocia escalation rule, rendered by the kidding_watch_due variant.
 * - `{components}` (young-stock vaccination rounds) is a list of seeded
 *   vaccine template names; each renders through taskGen.programme.* and
 *   the list is joined in the active language. An unknown name renders as
 *   sent, so a new backend programme never blanks the title.
 * - `{bucket}` is a pen code; it renders through enumLabel("bucket") in
 *   both languages, never as "MALE_KIDS". The duties whose text names a
 *   fixed destination pen (DESTINATION_BUCKETS) render that pen's label
 *   when the payload carries no `bucket` of its own.
 */

import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import en, { type MessageKey } from "@/lib/i18n/en";
import { translate, type Language } from "@/lib/i18n";

/** The wire shape the backend contract adds to TaskOut. Optional throughout:
 * older payloads may omit these fields. */
export interface TaskTitleSource {
  title: string;
  title_key?: string | null;
  title_args?: Record<string, unknown> | null;
}

const TASKGEN_PREFIX = "taskGen.";
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

const ENGLISH_MONTHS: Record<string, number> = {
  january: 1,
  february: 2,
  march: 3,
  april: 4,
  may: 5,
  june: 6,
  july: 7,
  august: 8,
  september: 9,
  october: 10,
  november: 11,
  december: 12,
};

/** Seeded vaccine template name → its localized programme label. */
const PROGRAMME_LABEL_KEYS: Readonly<Record<string, MessageKey>> = {
  FMD: "taskGen.programme.fmd",
  PPR: "taskGen.programme.ppr",
  "Goat Pox": "taskGen.programme.goat_pox",
  "Enterotoxaemia (ET)": "taskGen.programme.et",
  "Haemorrhagic Septicaemia (HS)": "taskGen.programme.hs",
  CCPP: "taskGen.programme.ccpp",
};

/** A seeded programme name in the worker's language (unknown names as sent). */
export function programmeLabel(name: string, language: Language): string {
  return Object.hasOwn(PROGRAMME_LABEL_KEYS, name)
    ? translate(language, PROGRAMME_LABEL_KEYS[name])
    : name;
}

/** Duty keys whose catalog text names one fixed destination pen. Their
 * `{bucket}` renders that pen's label when the payload carries no `bucket`
 * of its own; a payload's own pen (say, a release that sends males to
 * MALE_KIDS) always wins. */
const DESTINATION_BUCKETS: Readonly<Record<string, string>> = {
  move_to_delivery: "DELIVERY",
  move_to_pregnancy_late: "PREGNANCY_LATE",
  move_to_resting: "RESTING",
  wean_kids: "RESTING",
  quarantine_release: "FOUNDATION",
};

function destinationBucket(titleKey: string | null | undefined): string | undefined {
  return titleKey && Object.hasOwn(DESTINATION_BUCKETS, titleKey)
    ? DESTINATION_BUCKETS[titleKey]
    : undefined;
}

/** Month args (English name per the contract, numeric defensively) resolve
 * through the localized taskGen.month.* keys; pen codes through enumLabel. */
function localizedArg(
  name: string,
  value: unknown,
  language: Language,
): string {
  if (name === "bucket" && typeof value === "string" && value.trim() !== "") {
    return enumLabel("bucket", value.trim(), language);
  }
  if (name === "components" && Array.isArray(value)) {
    return value
      .map((item: unknown) => (typeof item === "string" ? programmeLabel(item, language) : String(item)))
      .join(", ");
  }
  if (name === "month") {
    const month =
      typeof value === "string" && /^\d+$/.test(value)
        ? Number(value)
        : typeof value === "string"
          ? ENGLISH_MONTHS[value.toLowerCase()]
          : value;
    if (typeof month === "number" && month >= 1 && month <= 12) {
      return translate(language, `taskGen.month.${month}` as MessageKey);
    }
  }
  if ((name === "date" || name.endsWith("_date")) && typeof value === "string" && ISO_DATE.test(value)) {
    return formatDate(value, language);
  }
  return String(value);
}

export function resolveTaskTitle(task: TaskTitleSource, language: Language): string {
  let key = task.title_key ? `${TASKGEN_PREFIX}${task.title_key}` : null;
  // Unknown keys (a backend ahead of this catalog) render the payload's own
  // title — the fallback chain is te → en → never the raw key.
  if (!key || !(key in en)) return task.title;
  try {
    if (task.title_key === "kidding_watch" && Number(task.title_args?.days_before) === 0) {
      key = `${TASKGEN_PREFIX}kidding_watch_due`;
    }
    const args: Record<string, string | number> = {};
    for (const [name, value] of Object.entries(task.title_args ?? {})) {
      if (value === null || value === undefined) continue;
      args[name] = localizedArg(name, value, language);
    }
    const destination = destinationBucket(task.title_key);
    if (destination !== undefined && String(args.bucket ?? "").trim() === "") {
      args.bucket = enumLabel("bucket", destination, language);
    }
    return translate(language, key as MessageKey, args);
  } catch {
    // Unknown JSON arguments can shadow toString with a non-callable value.
    // Keep the payload's usable duty label when they cannot become text.
    return task.title;
  }
}
