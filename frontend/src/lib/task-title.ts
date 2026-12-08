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
 * - `feed_reorder_group` carries `count` (how many ingredients are below
 *   their alert level); a count of 1 renders the feed_reorder_group_one
 *   variant. No quantities ride in the title: the stock page shows them.
 * - `{components}` (young-stock vaccination rounds and a purchase batch's
 *   quarantine catch-up round) is a list of seeded
 *   vaccine template names; each renders through taskGen.programme.* and
 *   the list is joined in the active language. An unknown name renders as
 *   sent, so a new backend programme never blanks the title.
 * - `{bucket}` is a pen code; it renders through enumLabel("bucket") in
 *   both languages, never as "MALE_KIDS". The duties whose text names a
 *   fixed destination pen (DESTINATION_BUCKETS) render that pen's label
 *   when the payload carries no `bucket` of its own.
 * - The day-45 release (`quarantine_release`, and `quarantine_release_males`
 *   for a male batch; animals-01 / UI decision 7) carries `destinations`,
 *   the pens its batch's quarantined goats go to by sex, read by the server
 *   when the duty is read: ["FOUNDATION"] renders the female text,
 *   ["MALE_KIDS"] the male text and both together the
 *   quarantine_release_mixed variant ("females to Foundation, males to Male
 *   kids"). A payload without them (an older backend, or a batch with nobody
 *   left in quarantine) renders the key's own pen.
 * - `batch_id` names the purchase batch of the eleven quarantine protocol
 *   duties (BATCH_DUTY_KEYS). Two batches in the ward share each day's text,
 *   so the title leads with the batch label (tasks.batchDutyTitle,
 *   "[Batch #12] Day 4: …", the same prefix as the backend's English title).
 *   A payload without the arg uses the duty's `purchase_batch_id`; with
 *   neither, the protocol text renders alone, as it did before. The
 *   herd-level catch-up round a batch's release issues (hfu-02,
 *   quarantine_release_catch_up_round) is not a protocol duty: its own text
 *   names the batch ("batch #12"), so it takes no prefix.
 * - The arrival-rest duty (`quarantine_rest`) may carry
 *   `late_pregnant_tags` (feeding-fu-05): the ear tags of the does recorded
 *   there at gestation day 100 or more. A non-empty list renders
 *   taskGen.quarantine_rest_late_pregnant after the title (" — late
 *   pregnant: G-1, G-2; ask the vet about concentrate"), before the batch
 *   label wraps it.
 * - The pre-kidding ET + TT duty and its booster (`pre_kidding_vaccine`,
 *   `pre_kidding_vaccine_booster`) may carry one of `batch_et_due` or
 *   `recent_et_dose` (health-fu-03), ISO dates: her batch's day-20
 *   ET + Tetanus falls within 14 days of this dose (render
 *   taskGen.pre_kidding_vaccine_batch_et, "give one dose"), or she had an ET
 *   dose within 14 days of it (taskGen.pre_kidding_vaccine_recent_et, "ask the
 *   vet first"). The server rewrites them whenever an ET dose is recorded for
 *   her, so a dose given after the duty was created is named too. A value
 *   that is not an ISO date renders nothing.
 * - The vet's check of an ET dose recorded as already given
 *   (`et_repeat_vet_check`, health-fu-03) carries `dose_date` and
 *   `other_date`, rendered as dates like every `*_date`.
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
  /** TaskOut's batch link; names a quarantine duty's batch when its
   * title_args do not (QuarantineScheduleTaskOut omits it). */
  purchase_batch_id?: number | null;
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

/** Seeded vaccine template name → its localized programme label. The herd
 * round panel names its components through this too, Deworming among them
 * (te-fu-02: its option, coverage lines and double-dose marker were English). */
const PROGRAMME_LABEL_KEYS: Readonly<Record<string, MessageKey>> = {
  FMD: "taskGen.programme.fmd",
  PPR: "taskGen.programme.ppr",
  "Goat Pox": "taskGen.programme.goat_pox",
  "Enterotoxaemia (ET)": "taskGen.programme.et",
  "Haemorrhagic Septicaemia (HS)": "taskGen.programme.hs",
  CCPP: "taskGen.programme.ccpp",
  Deworming: "taskGen.programme.deworming",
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
  quarantine_release_males: "MALE_KIDS",
};

/** The day-45 release keys (backend models/constants.py
 * QUARANTINE_RELEASE_TITLE_KEYS). */
export const RELEASE_DUTY_KEYS: ReadonlySet<string> = new Set([
  "quarantine_release",
  "quarantine_release_males",
]);
const RELEASE_FEMALE_PEN = "FOUNDATION";
/** The arrival-rest duty (backend models/constants.py QUARANTINE_REST_TITLE_KEY). */
const QUARANTINE_REST_KEY = "quarantine_rest";
/** The pre-kidding ET + TT duty and its booster (backend services/breeding.py). */
const PRE_KIDDING_KEYS: ReadonlySet<string> = new Set([
  "pre_kidding_vaccine",
  "pre_kidding_vaccine_booster",
]);
/** health-fu-03: the args that name a pre-kidding duty's ET overlap. */
const PRE_KIDDING_ET_ARGS: readonly string[] = ["batch_et_due", "recent_et_dose"];
const RELEASE_MALE_PEN = "MALE_KIDS";

/** The pens a release duty's payload names, or undefined when it names
 * none this catalog knows (sorted, FOUNDATION and/or MALE_KIDS only). */
export function releaseDestinations(
  args: Record<string, unknown> | null | undefined,
): string[] | undefined {
  const raw = args?.destinations;
  if (!Array.isArray(raw) || raw.length === 0) return undefined;
  const pens = new Set<string>();
  for (const pen of raw) {
    if (pen !== RELEASE_FEMALE_PEN && pen !== RELEASE_MALE_PEN) return undefined;
    pens.add(pen);
  }
  return [...pens].sort();
}

/** The pens a release duty sends its goats to: its payload's destinations,
 * else the key's own pen (a male batch's MALE_KIDS, otherwise FOUNDATION). */
export function releasePens(task: Pick<TaskTitleSource, "title_key" | "title_args">): string[] {
  return (
    releaseDestinations(task.title_args) ?? [
      task.title_key === "quarantine_release_males" ? RELEASE_MALE_PEN : RELEASE_FEMALE_PEN,
    ]
  );
}

/** The late-pregnant does an arrival-rest duty names (feeding-fu-05): its
 * payload's non-blank tags, deduplicated in order, or undefined when none. */
export function latePregnantTags(
  args: Record<string, unknown> | null | undefined,
): string[] | undefined {
  const raw = args?.late_pregnant_tags;
  if (!Array.isArray(raw)) return undefined;
  const tags = [
    ...new Set(
      raw.filter((tag): tag is string => typeof tag === "string").map((tag) => tag.trim()),
    ),
  ].filter((tag) => tag !== "");
  return tags.length > 0 ? tags : undefined;
}

/** health-fu-03: the clause a pre-kidding ET + TT duty renders after its
 * title: her batch's ET + Tetanus date (batch_et_due) wins over a recent ET
 * dose (recent_et_dose); "" when it carries neither as an ISO date. */
export function preKiddingEtClause(
  task: Pick<TaskTitleSource, "title_key" | "title_args">,
  language: Language,
): string {
  if (!task.title_key || !PRE_KIDDING_KEYS.has(task.title_key)) return "";
  const batchDue = task.title_args?.batch_et_due;
  if (typeof batchDue === "string" && ISO_DATE.test(batchDue)) {
    return translate(language, "taskGen.pre_kidding_vaccine_batch_et", {
      date: formatDate(batchDue, language),
    });
  }
  const recent = task.title_args?.recent_et_dose;
  if (typeof recent === "string" && ISO_DATE.test(recent)) {
    return translate(language, "taskGen.pre_kidding_vaccine_recent_et", {
      date: formatDate(recent, language),
    });
  }
  return "";
}

function destinationBucket(titleKey: string | null | undefined): string | undefined {
  return titleKey && Object.hasOwn(DESTINATION_BUCKETS, titleKey)
    ? DESTINATION_BUCKETS[titleKey]
    : undefined;
}

/** The purchase-batch quarantine protocol (models/helpers.py
 * _QUARANTINE_PROTOCOL). Every batch gets the same eleven duties, so their
 * text alone cannot say which group in the quarantine ward is on which day;
 * each renders behind its batch label. */
export const BATCH_DUTY_KEYS: ReadonlySet<string> = new Set([
  "quarantine_arrival_inspection",
  "quarantine_rest",
  "quarantine_deworm",
  "quarantine_liver_tonic",
  "quarantine_ppr_vaccine",
  "quarantine_fecal_exam",
  "quarantine_et_tetanus_vaccine",
  "quarantine_goat_pox_vaccine",
  "quarantine_prerelease_review",
  "quarantine_fmd_vaccine",
  "quarantine_release",
  "quarantine_release_males",
]);

/** A batch id as text, or undefined unless it is a positive whole id
 * (a JSON number, or its digits as a string). */
function batchIdText(value: unknown): string | undefined {
  if (typeof value === "number") {
    return Number.isSafeInteger(value) && value > 0 ? String(value) : undefined;
  }
  if (typeof value === "string" && /^[1-9]\d*$/.test(value.trim())) return value.trim();
  return undefined;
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
    // The grouped feed reminder (feeding-05) names how many items are low;
    // one item reads in the singular.
    if (task.title_key === "feed_reorder_group" && Number(task.title_args?.count) === 1) {
      key = `${TASKGEN_PREFIX}feed_reorder_group_one`;
    }
    const args: Record<string, string | number> = {};
    for (const [name, value] of Object.entries(task.title_args ?? {})) {
      if (
        value === null ||
        value === undefined ||
        name === "destinations" ||
        name === "late_pregnant_tags" ||
        PRE_KIDDING_ET_ARGS.includes(name)
      ) {
        continue;
      }
      args[name] = localizedArg(name, value, language);
    }
    // animals-01-fu: a release names the pens its goats go to by sex. A
    // payload's own `bucket` (an older shape) still wins.
    const releaseTo =
      task.title_key && RELEASE_DUTY_KEYS.has(task.title_key) && String(args.bucket ?? "").trim() === ""
        ? releaseDestinations(task.title_args)
        : undefined;
    if (releaseTo !== undefined) {
      if (releaseTo.length === 2) {
        key = `${TASKGEN_PREFIX}quarantine_release_mixed`;
      } else if (releaseTo[0] === RELEASE_MALE_PEN) {
        key = `${TASKGEN_PREFIX}quarantine_release_males`;
      } else {
        key = `${TASKGEN_PREFIX}quarantine_release`;
        args.bucket = enumLabel("bucket", RELEASE_FEMALE_PEN, language);
      }
    }
    if (key === `${TASKGEN_PREFIX}quarantine_release_mixed`) {
      args.female_bucket = enumLabel("bucket", RELEASE_FEMALE_PEN, language);
      args.male_bucket = enumLabel("bucket", RELEASE_MALE_PEN, language);
    }
    const destination = destinationBucket(task.title_key);
    if (destination !== undefined && String(args.bucket ?? "").trim() === "") {
      args.bucket = enumLabel("bucket", destination, language);
    }
    const lateTags =
      task.title_key === QUARANTINE_REST_KEY ? latePregnantTags(task.title_args) : undefined;
    const rendered =
      translate(language, key as MessageKey, args) +
      (lateTags === undefined
        ? ""
        : translate(language, "taskGen.quarantine_rest_late_pregnant", {
            tags: lateTags.join(", "),
          })) +
      preKiddingEtClause(task, language);
    if (!task.title_key || !BATCH_DUTY_KEYS.has(task.title_key)) return rendered;
    // The args name the batch the backend titled the duty with; older
    // payloads without the arg fall back to the duty's own batch link.
    const batchId = batchIdText(task.title_args?.batch_id) ?? batchIdText(task.purchase_batch_id);
    return batchId === undefined
      ? rendered
      : translate(language, "tasks.batchDutyTitle", { batch_id: batchId, title: rendered });
  } catch {
    // Unknown JSON arguments can shadow toString with a non-callable value.
    // Keep the payload's usable duty label when they cannot become text.
    return task.title;
  }
}
