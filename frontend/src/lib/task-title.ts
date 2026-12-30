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
 *   the pens its text names, read by the server when the duty is read (and
 *   kept on the row once done): ["FOUNDATION"] renders the female text,
 *   ["MALE_KIDS"] the male text and both together the
 *   quarantine_release_mixed variant ("females to the Foundation pen, males
 *   to the Male kids pen"). animals-fu-01: when nobody goes by sex (a batch
 *   of one doe bought in kid) it is the one pen the batch goes to, rendered
 *   through quarantine_release's {bucket}. A payload without them (an older
 *   backend, or a batch with nobody left in quarantine) renders the key's
 *   own pen.
 * - animals-fu-01: the release also carries `exceptions`, [{tag, bucket}]
 *   for every goat placed outside the pens its text names (a doe bought in
 *   kid by gestation day, a dam that kidded in quarantine and her kids in
 *   Recovery, an orphaned doeling in Female kids). The server sends every
 *   one, never a count: a goat the tablet does not name is penned by the
 *   main text while her records and feed line go to her own pen (only the
 *   backend's English `title`, a 200-character column, may end "+3 more").
 *   They render after the pens as taskGen.quarantine_release_exceptions
 *   ("; except: B12-02 → Delivery, K-7 → Recovery"), each pen through
 *   enumLabel, before the batch label wraps the title.
 * - `batch_id` names the purchase batch of a quarantine protocol step
 *   (quarantine-v2: every key of the backend's QUARANTINE_STEPS,
 *   BATCH_DUTY_KEYS). Two batches in the ward share each day's text, so the
 *   title leads with the batch label (tasks.batchDutyTitle,
 *   "[Batch #12] Day 4: …", the same prefix as the backend's English title).
 *   A payload without the arg uses the duty's `purchase_batch_id`; with
 *   neither, the protocol text renders alone, as it did before. The
 *   herd-level catch-up round a batch's release issues (hfu-02,
 *   quarantine_release_catch_up_round) is not a protocol duty: its own text
 *   names the batch ("batch #12"), so it takes no prefix, and neither do the
 *   vet's looks at one quarantine goat (quarantine_not_drinking_vet,
 *   quarantine_unplanned_dose_vet), which name her by `tag`.
 * - quarantine-v2: a goat-list step (GOAT_LIST_KEYS: a catch-up, the drench
 *   catch-up, a TT or ET follow-up) names its goats in `tags`, every one of
 *   them, joined in the text's `{tags}`; a payload without a list of tags
 *   renders its own title. Its `animal_ids`, a drench step's
 *   `drench_later_ids` and `not_drinking_ids`, and the drench catch-up's
 *   `late_drench` are for the record form, never the text. The arrival check
 *   carries `long_hot_journey: true` after a journey over 6 hours in
 *   April-June; it renders taskGen.quarantine_arrival_long_hot_journey after
 *   the title (" — a long hot journey: the vet checks the batch on days 4
 *   and 11").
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
 * - kidding-litter-and-colostrum: a litter's 4-week coccidiosis check
 *   (`kid_coccidiosis_check`) carries `toltrazuril: true` when another
 *   litter's coccidiosis was confirmed in its kidding window this year or
 *   last and it was young enough for toltrazuril when judged; it renders the
 *   kid_coccidiosis_check_problem_window variant (toltrazuril 20 mg/kg once
 *   for each kid up to 6 weeks and 20 kg not yet treated; amprolium for a
 *   scouring kid given none). A kid's early ET (`kid_early_et`, and
 *   `kid_early_et_booster` with its first dose's `dose_date`) names the kid
 *   as `tag` and its dam as `dam_tag`; a dam's drying-off udder check
 *   (`dry_off_udder_check`) its `day` of `days`.
 */

import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import en, { type MessageKey } from "@/lib/i18n/en";
import { translate, type Language } from "@/lib/i18n";
import { substanceList } from "@/lib/medicines";
import { QUARANTINE_TREATMENT_KEYS } from "@/lib/task-treatment";

/** The wire shape the backend contract adds to TaskOut. Optional throughout:
 * older payloads may omit these fields. */
export interface TaskTitleSource {
  title: string;
  title_key?: string | null;
  title_args?: Record<string, unknown> | null;
  /** TaskOut's batch link; names a quarantine duty's batch when its
   * title_args do not (QuarantineScheduleTaskOut omits it). */
  purchase_batch_id?: number | null;
  /** The duty's status: only an open one says that it waits for its Done. */
  status?: string;
}

const TASKGEN_PREFIX = "taskGen.";
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
/** A `{name}` token interpolation left in place (lib/i18n interpolate keeps
 * an unknown token verbatim). */
const UNFILLED_PLACEHOLDER = /\{[a-z_]+\}/;
/** herd-vaccines-01-cadence: the calendar round keys whose catalog strings
 * gained the round's month; a row from before (an anniversary PPR round
 * carries a year but no month) renders its own English title instead of a
 * raw `{month}`. Every other key keeps an unfilled placeholder visible
 * (task-title.nulls.test.ts). */
const MONTHED_ROUND_KEYS: ReadonlySet<string> = new Set([
  "ppr_vaccination_round",
  "goat_pox_round",
]);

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
  // hfu-09: every seeded programme, so a void's catch-up round and its
  // unasked lines never name one in English (a combined ET + TT record
  // gives tetanus; the pre-kidding course, the annual Black Quarter,
  // Johne's and Anthrax vaccines and the anti-coccidial drench can be
  // voided too).
  "Tetanus (TT)": "taskGen.programme.tt",
  "ET + TT pre-kidding": "taskGen.programme.pre_kidding",
  "Black Quarter": "taskGen.programme.black_quarter",
  "Johne's Disease": "taskGen.programme.johnes",
  Anthrax: "taskGen.programme.anthrax",
  "Anti-coccidial drench": "taskGen.programme.anti_coccidial",
};

/** quarantine-v2: the catch-up planner's course boosters (backend
 * services/quarantine_plan PLAN_ORDER), which only a duty's `programmes`
 * names: no record takes them as its programme, so programmeLabel leaves a
 * typed "FMD booster" as typed. */
const PLAN_ITEM_LABEL_KEYS: Readonly<Record<string, MessageKey>> = {
  "ET booster": "taskGen.programme.et_booster",
  "FMD booster": "taskGen.programme.fmd_booster",
};

/** A seeded programme name in the worker's language (unknown names as
 * sent). A combined round target whose " + "-separated parts are all
 * programmes ("Enterotoxaemia (ET) + Tetanus (TT)", hfu-09) renders part by
 * part. */
export function programmeLabel(name: string, language: Language): string {
  if (Object.hasOwn(PROGRAMME_LABEL_KEYS, name)) {
    return translate(language, PROGRAMME_LABEL_KEYS[name]);
  }
  const parts = name.split(" + ");
  if (parts.length > 1 && parts.every((part) => Object.hasOwn(PROGRAMME_LABEL_KEYS, part))) {
    return parts.map((part) => translate(language, PROGRAMME_LABEL_KEYS[part])).join(" + ");
  }
  return name;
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
 * QUARANTINE_RELEASE_TITLE_KEY and QUARANTINE_RELEASE_MALES_TITLE_KEY). The
 * server recognises the duty by its shape, not its key
 * (Task.is_quarantine_release_duty): an auto-generated, batch-linked
 * BUCKET_MOVE, so a release from before title keys has none (see
 * isReleaseDuty). */
export const RELEASE_DUTY_KEYS: ReadonlySet<string> = new Set([
  "quarantine_release",
  "quarantine_release_males",
]);
const RELEASE_FEMALE_PEN = "FOUNDATION";
/** animals-fu-01: every pen the release can put a goat in (backend
 * services/tasks.py plan_quarantine_release): by sex, by gestation day,
 * Recovery after a kidding in quarantine, and the kid pens. */
const RELEASE_PENS: ReadonlySet<string> = new Set([
  "FOUNDATION",
  "MALE_KIDS",
  "PREGNANCY_EARLY",
  "PREGNANCY_LATE",
  "DELIVERY",
  "RECOVERY",
  "FEMALE_KIDS",
]);
/** The arrival-rest duty (backend models/constants.py QUARANTINE_REST_TITLE_KEY). */
const QUARANTINE_REST_KEY = "quarantine_rest";
/** The pre-kidding ET + TT duty and its booster (backend services/breeding.py). */
const PRE_KIDDING_KEYS: ReadonlySet<string> = new Set([
  "pre_kidding_vaccine",
  "pre_kidding_vaccine_booster",
]);
/** kidding-litter-and-colostrum: the litter's 4-week coccidiosis check
 * (backend services/kidding.py KID_COCCIDIOSIS_CHECK_KEY). */
const COCCIDIOSIS_CHECK_KEY = "kid_coccidiosis_check";
/** health-fu-03: the args that name a pre-kidding duty's ET overlap. */
const PRE_KIDDING_ET_ARGS: readonly string[] = ["batch_et_due", "recent_et_dose"];
const RELEASE_MALE_PEN = "MALE_KIDS";

/** The pens a release duty's payload names, sorted, or undefined when it
 * names none this catalog can render: one release pen (RELEASE_PENS), or
 * FOUNDATION and MALE_KIDS together (the mixed text). */
export function releaseDestinations(
  args: Record<string, unknown> | null | undefined,
): string[] | undefined {
  const raw = args?.destinations;
  if (!Array.isArray(raw) || raw.length === 0) return undefined;
  const pens = new Set<string>();
  for (const pen of raw) {
    if (typeof pen !== "string" || !RELEASE_PENS.has(pen)) return undefined;
    pens.add(pen);
  }
  const sorted = [...pens].sort();
  if (sorted.length === 1) return sorted;
  return sorted.length === 2 && sorted[0] === RELEASE_FEMALE_PEN && sorted[1] === RELEASE_MALE_PEN
    ? sorted
    : undefined;
}

/** One goat the release places outside the pens its text names. */
export interface ReleaseException {
  tag: string;
  bucket: string;
}

/** animals-fu-01: the goats a release duty's payload names on their own,
 * in the server's order (well-formed items only: a non-blank tag and pen),
 * or undefined when it names none. */
export function releaseExceptions(
  args: Record<string, unknown> | null | undefined,
): ReleaseException[] | undefined {
  const raw = args?.exceptions;
  const items: ReleaseException[] = [];
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (item === null || typeof item !== "object") continue;
      const { tag, bucket } = item as Record<string, unknown>;
      if (typeof tag !== "string" || typeof bucket !== "string") continue;
      if (tag.trim() === "" || bucket.trim() === "") continue;
      items.push({ tag: tag.trim(), bucket: bucket.trim() });
    }
  }
  return items.length > 0 ? items : undefined;
}

/** The list a release duty's exceptions render as, in ``language``:
 * "B12-02 → Delivery, K-7 → Recovery" ("" for none). */
export function releaseExceptionsList(
  args: Record<string, unknown> | null | undefined,
  language: Language,
): string {
  return (releaseExceptions(args) ?? [])
    .map((item) => `${item.tag} → ${enumLabel("bucket", item.bucket, language)}`)
    .join(", ");
}

/** The day-45 release, keyed or not (backend Task.is_quarantine_release_duty):
 * a release key, or a keyless generated BUCKET_MOVE of a purchase batch. A
 * payload without `auto_generated` or `purchase_batch_id` (the batch
 * detail's schedule rows, all of that batch) counts as generated and linked. */
export function isReleaseDuty(task: {
  title_key?: string | null;
  category?: string | null;
  auto_generated?: boolean | null;
  purchase_batch_id?: number | null;
}): boolean {
  if (task.title_key) return RELEASE_DUTY_KEYS.has(task.title_key);
  return (
    task.category === "BUCKET_MOVE" &&
    task.auto_generated !== false &&
    task.purchase_batch_id !== null
  );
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

/** The purchase-batch quarantine protocol (quarantine-v2: every step of
 * models/helpers.py QUARANTINE_STEPS, scheduled, created by a result, or a
 * goat list). Every batch gets the same scheduled steps, so their text alone
 * cannot say which group in the quarantine ward is on which day; each renders
 * behind its batch label. */
export const BATCH_DUTY_KEYS: ReadonlySet<string> = new Set([
  "quarantine_arrival_inspection",
  "quarantine_dung_sample",
  "quarantine_rest",
  "quarantine_deworm",
  "quarantine_et_dose1",
  "quarantine_liver_tonic",
  "quarantine_ppr_vaccine",
  "quarantine_goat_pox_vaccine",
  "quarantine_fmd_vaccine",
  "quarantine_dung_counts",
  "quarantine_hs_vaccine",
  "quarantine_et_booster",
  "quarantine_vet_visit",
  "quarantine_fmd_booster",
  "quarantine_hs_booster",
  "quarantine_release",
  "quarantine_release_males",
  "quarantine_fluke_drench",
  "quarantine_redrench",
  "quarantine_drench_catch_up",
  "quarantine_catch_up_ppr",
  "quarantine_catch_up_goat_pox",
  "quarantine_catch_up_fmd",
  "quarantine_catch_up_fmd_booster",
  "quarantine_catch_up_et",
  "quarantine_catch_up_et_booster",
  "quarantine_catch_up_hs",
  "quarantine_tt_follow_up",
  "quarantine_et_follow_up",
  // quarantine-v2 round B: the steps the arrival check and results create.
  "quarantine_skin_treatment",
  "quarantine_skin_repeat",
  "quarantine_skin_repeat_late",
  "quarantine_skin_scraping",
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_blood_smear",
  "quarantine_tick_fever_treatment",
  "quarantine_redrench_counts",
  "quarantine_count_catch_up",
  "quarantine_resample",
  "quarantine_rescan",
  "quarantine_brucellosis_rbpt",
  "quarantine_brucellosis_confirm",
  "quarantine_brucellosis_reconfirm",
  "quarantine_brucellosis_retest",
  "quarantine_johnes_retest",
  // Repair 5: the footbath the arrival check said was not done.
  "quarantine_footbath",
]);

/** quarantine-v2: the goat-list steps, whose text names their goats
 * (`{tags}`, from title_args.tags). */
export const GOAT_LIST_KEYS: ReadonlySet<string> = new Set([
  "quarantine_drench_catch_up",
  "quarantine_catch_up_ppr",
  "quarantine_catch_up_goat_pox",
  "quarantine_catch_up_fmd",
  "quarantine_catch_up_fmd_booster",
  "quarantine_catch_up_et",
  "quarantine_catch_up_et_booster",
  "quarantine_catch_up_hs",
  "quarantine_tt_follow_up",
  "quarantine_et_follow_up",
  "quarantine_skin_repeat_late",
  "quarantine_skin_scraping",
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_blood_smear",
  "quarantine_tick_fever_treatment",
  "quarantine_redrench_counts",
  "quarantine_count_catch_up",
  "quarantine_resample",
  "quarantine_rescan",
  "quarantine_brucellosis_rbpt",
  "quarantine_brucellosis_confirm",
  "quarantine_brucellosis_reconfirm",
  "quarantine_brucellosis_retest",
  "quarantine_johnes_retest",
]);

/** quarantine-v2: the record form's args on a quarantine step, never text
 * (round B: what a step was made from, the goats it leaves out, a repeat's
 * last treatment day, the samples it asks). */
const QUARANTINE_FORM_ARGS: ReadonlySet<string> = new Set([
  "drench_later_ids",
  "not_drinking_ids",
  "late_drench",
  "long_hot_journey",
  "source",
  "left_out",
  "treated_after",
  "first_treatment_task_id",
  "investigation_id",
  "kind",
  "tests",
  "with_elisa",
  "from_stored",
  "after_redrench",
  "recheck",
  "cohort",
  "treatment",
  "reactor_tag",
  "dedupe",
  "findings",
  "problem",
  "reason",
  // quarantine-v2 round B, repair 1: provenance, floors, windows and
  // variants (rendered through their own keys, never as text).
  "sources",
  "trigger_on",
  "not_before",
  "not_after",
  "treat_from",
  "redrench",
  "fluke",
  "oxyclozanide",
  "baseline_missed",
  "ask_key",
  "case_goat",
  "confirm",
  "optional",
  "organism",
  "suspect",
  "system_note",
  "closure",
  // Repair 5: which goats a shed treatment is for and from when each one's
  // dose counts, what a sample duty stands for, the home herd's window, and the
  // flags whose text is a variant of its own.
  "counts_from",
  "asked_from",
  "round",
  "some_goats",
  "missed",
  "first_sample",
  "sample_id",
  "reason_code",
  "age_unknown",
  "pen",
  "read_on",
  "bled_from",
  "recorded_on",
  "moved",
  // Repair 6: the goats an earlier treatment left out (a clause of its own).
  "left_out_before",
  // Repair 7: the goats of it already treated, and the drug the ticks survived
  // with the farm's next one (rendered by tickDrugArgs or medicineDutyArgs).
  "treated_ids",
  "failed",
  "failed_on",
  "next",
  "retreat",
]);

/** quarantine-v2 round B: the duties whose text takes a localized variant or
 * list (the vet's fever look with the signs it saw, a finding's vet look, a
 * Johne's reactor's segregation, the scan review's problem, a herd test's
 * tests, a Johne's source's other goats). */
const FINDING_LABEL_KEYS: Readonly<Record<string, MessageKey>> = {
  ORF: "quarantine.finding.ORF",
  ABSCESS: "quarantine.finding.ABSCESS",
  LAMENESS: "quarantine.finding.LAMENESS",
  FOOT_ROT: "quarantine.finding.FOOT_ROT",
  ITCHY_CRUSTED: "quarantine.finding.ITCHY_CRUSTED",
  TICKS: "quarantine.finding.TICKS",
  LICE: "quarantine.finding.LICE",
  PALE: "quarantine.finding.PALE",
  ORCHITIS: "quarantine.finding.ORCHITIS",
};
const HOLD_SIGN_LABEL_KEYS: Readonly<Record<string, MessageKey>> = {
  COUGH: "quarantine.sign.COUGH",
  FAST_BREATHING: "quarantine.sign.FAST_BREATHING",
  NASAL_DISCHARGE: "quarantine.sign.NASAL_DISCHARGE",
  EYE_DISCHARGE: "quarantine.sign.EYE_DISCHARGE",
  MOUTH_SORES: "quarantine.sign.MOUTH_SORES",
  DIARRHOEA: "quarantine.sign.DIARRHOEA",
  POX_LESIONS: "quarantine.sign.POX_LESIONS",
  FOOT_BLISTERS: "quarantine.sign.FOOT_BLISTERS",
};
const TEST_LABEL_KEYS: Readonly<Record<string, MessageKey>> = {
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
const SCAN_REVIEW_KEYS: Readonly<Record<string, string>> = {
  OPEN_BUT_RECORDED_PREGNANT: "quarantine_scan_review_open",
  OPEN_BUT_ARRIVAL_LATE_PREGNANT: "quarantine_scan_review_arrival",
  // Repair 4: ticked visibly late pregnant at arrival, no pregnancy recorded.
  ARRIVAL_LATE_PREGNANT: "quarantine_scan_review_looks_pregnant",
  SCAN_MUCH_EARLIER: "quarantine_scan_review_much_earlier",
  RECORDS_CONFLICT: "quarantine_scan_review_conflict",
};
/** Repair 5: why a goat of the herd is sampled (title_args.reason_code). */
const ASK_REASON_KEYS: Readonly<Record<string, MessageKey>> = {
  NOT_SURE: "quarantine.askReason.NOT_SURE",
  MISSED: "quarantine.askReason.MISSED",
  UNREADABLE: "quarantine.askReason.UNREADABLE",
  VOIDED: "quarantine.askReason.VOIDED",
  ELISA_POSITIVE: "quarantine.askReason.ELISA_POSITIVE",
  ELISA_POSITIVE_PCR_NEGATIVE: "quarantine.askReason.ELISA_POSITIVE_PCR_NEGATIVE",
  POOL_POSITIVE: "quarantine.askReason.POOL_POSITIVE",
  POOL_UNREADABLE: "quarantine.askReason.POOL_UNREADABLE",
  POOL_VOIDED: "quarantine.askReason.POOL_VOIDED",
  SUSPECT_SIX_MONTHS: "quarantine.askReason.SUSPECT_SIX_MONTHS",
  COHORT_RETEST: "quarantine.askReason.COHORT_RETEST",
  KEPT_FOR_BREEDING: "quarantine.askReason.KEPT_FOR_BREEDING",
  BEFORE_BREEDING: "quarantine.askReason.BEFORE_BREEDING",
  AFTER_KIDDING: "quarantine.askReason.AFTER_KIDDING",
  AFTER_A_MATING: "quarantine.askReason.AFTER_A_MATING",
};

/** quarantine-v2 round B: the steps whose text varies with a flag of their
 * args: a drench catch-up's re-drench or fluke variant and the second
 * brucellosis test (repair 1, D5, IR14); and (repair 5) a shed treatment for
 * some goats only, a day-18 count moved to another day, a scan nobody took, a
 * kept buck's first dung sample, an Anaplasma-positive goat's drug, and a
 * scouring kid of unknown age or one of two or more. */
const QUARANTINE_VARIANTS: Readonly<
  Record<string, readonly (readonly [(args: Record<string, unknown>) => boolean, string])[]>
> = {
  quarantine_drench_catch_up: [
    [(args) => args.fluke === true, "quarantine_drench_catch_up_fluke"],
    [(args) => args.redrench === true, "quarantine_drench_catch_up_redrench"],
  ],
  quarantine_brucellosis_rbpt: [
    [(args) => args.confirm === true, "quarantine_brucellosis_rbpt_confirm"],
  ],
  quarantine_skin_treatment: [
    [(args) => args.some_goats === true, "quarantine_some_skin_treatment"],
  ],
  quarantine_skin_repeat: [[(args) => args.some_goats === true, "quarantine_some_skin_repeat"]],
  quarantine_dung_counts: [[(args) => args.moved === true, "quarantine_dung_counts_moved"]],
  quarantine_rescan: [[(args) => args.missed === true, "quarantine_rescan_missed"]],
  quarantine_resample: [[(args) => args.first_sample === true, "quarantine_resample_first_dung"]],
  quarantine_tick_fever_treatment: [
    [(args) => args.organism === "ANAPLASMA", "quarantine_tick_fever_treatment_anaplasma"],
  ],
  quarantine_kid_scours_vet: [
    [(args) => args.age_unknown === true, "quarantine_kid_scours_vet_age_unknown"],
    [(args) => args.pen === true, "quarantine_kid_scours_vet_pen"],
  ],
};

/** The shed's treatments, whose duty for a goat of the herd isolated there
 * (no batch) names her alone. */
const ONE_GOAT_VARIANTS: Readonly<Record<string, string>> = {
  quarantine_skin_treatment: "quarantine_one_skin_treatment",
  quarantine_skin_repeat: "quarantine_one_skin_repeat",
};

/** Repair 7 (R60): one of them asked again because a tick recheck found the
 * ticks alive after it (``retreat``): one text, whichever treatment it was. */
function retreatVariantKey(args: Record<string, unknown>): string {
  if (typeof args.tag === "string") return "quarantine_one_skin_retreat";
  return args.some_goats === true ? "quarantine_some_skin_retreat" : "quarantine_skin_retreat";
}

function quarantineVariantKey(task: TaskTitleSource): string | undefined {
  const titleKey = task.title_key ?? "";
  const args = task.title_args ?? {};
  if (Object.hasOwn(ONE_GOAT_VARIANTS, titleKey) && args.retreat === true) return retreatVariantKey(args);
  if (Object.hasOwn(ONE_GOAT_VARIANTS, titleKey) && typeof args.tag === "string") {
    return ONE_GOAT_VARIANTS[titleKey];
  }
  if (!Object.hasOwn(QUARANTINE_VARIANTS, titleKey)) return undefined;
  return QUARANTINE_VARIANTS[titleKey].find(([applies]) => applies(args))?.[1];
}

/** Repair 7: the texts that name the drug the ticks survived; no duty has one of
 * them for its key. */
const TICK_DRUG_TEXTS: ReadonlySet<string> = new Set([
  "quarantine_skin_retreat",
  "quarantine_some_skin_retreat",
  "quarantine_one_skin_retreat",
  "quarantine_tick_drug",
]);

/** The variants that name their goats although their step does not. */
const TAGGED_VARIANTS: ReadonlySet<string> = new Set([
  "quarantine_some_skin_treatment",
  "quarantine_some_skin_repeat",
  "quarantine_some_skin_retreat",
]);

/** Repair 6: the ids and tags of a treatment duty's goats that a person left
 * out of it for good (``left_out`` with no day to ask them again), or out of the
 * treatment before it (``left_out_before``). */
function leftOutGoats(raw: unknown): Map<number, string> {
  const out = new Map<number, string>();
  for (const item of Array.isArray(raw) ? raw : []) {
    const row = item as Record<string, unknown> | null;
    if (row === null || typeof row !== "object" || typeof row.animal_id !== "number") continue;
    if (row.again_on) continue;
    out.set(row.animal_id, typeof row.tag === "string" && row.tag !== "" ? row.tag : `#${row.animal_id}`);
  }
  return out;
}

/** Repair 7: the goats of an open treatment duty whose treatment is recorded
 * (``treated_ids``): nobody treats them again. */
function treatedGoatIds(args: Record<string, unknown> | null | undefined): ReadonlySet<unknown> {
  return new Set(Array.isArray(args?.treated_ids) ? args.treated_ids : []);
}

/** The ids and tags a treatment duty still asks for: those it names, less the
 * ones left out of it and the ones already treated. */
function namedGoats(args: Record<string, unknown>): { id: unknown; tag: string }[] {
  const ids = Array.isArray(args.animal_ids) ? args.animal_ids : [];
  const tags = Array.isArray(args.tags) ? args.tags : [];
  return ids.map((id: unknown, index) => ({ id, tag: typeof tags[index] === "string" ? tags[index] : "" }));
}

/** The shed's treatments: a text for every goat in the shed names those left
 * out of it, and any text those left out of the treatment before it, whom
 * this one asks about again. */
const SHED_TREATMENT_KEYS: ReadonlySet<string> = new Set([
  "quarantine_skin_treatment",
  "quarantine_skin_repeat",
  "quarantine_skin_repeat_late",
]);

function clause(language: Language, key: MessageKey, params: Record<string, string>): string {
  return ` — ${translate(language, key, params)}`;
}

/** What a treatment duty says of the goats it does not treat (repairs 6 and 7):
 * who was left out of it, unless its text names only the others; whom the shed's
 * repeat asks the manager about first; and, once every goat of it is recorded,
 * that only its Done is missing. */
function leaveOutClause(task: TaskTitleSource, args: Record<string, unknown>, language: Language): string {
  const titleKey = task.title_key ?? "";
  const out = leftOutGoats(args.left_out);
  if (titleKey === "tick_retreat") {
    const all = (Array.isArray(args.left_out) ? args.left_out : []).map((row: Record<string, unknown> | null) =>
      typeof row?.tag === "string" ? row.tag : "",
    );
    const tags = all.filter((tag) => tag !== "").join(", ");
    return tags === "" ? "" : clause(language, "taskGen.quarantine_leave_out", { tags });
  }
  if (!QUARANTINE_TREATMENT_KEYS.has(titleKey)) return "";
  const treated = treatedGoatIds(args);
  const goats = namedGoats(args);
  const asked = goats.filter(({ id }) => !out.has(id as number) && !treated.has(id));
  const named = GOAT_LIST_KEYS.has(titleKey) || args.some_goats === true || typeof args.tag === "string";
  const everyoneOut = goats.length > 0 && goats.every(({ id }) => out.has(id as number));
  const before = SHED_TREATMENT_KEYS.has(titleKey) ? [...leftOutGoats(args.left_out_before).values()] : [];
  const open = task.status === undefined || task.status === "PENDING";
  return [
    out.size > 0 && (!named || everyoneOut)
      ? clause(language, "taskGen.quarantine_leave_out", { tags: [...out.values()].join(", ") })
      : "",
    before.length > 0 ? clause(language, "taskGen.quarantine_ask_first", { tags: before.join(", ") }) : "",
    open && goats.length > 0 && asked.length === 0 && !everyoneOut
      ? clause(language, "taskGen.quarantine_recorded", {})
      : "",
  ].join("");
}

/** The drug the ticks survived and the farm's next one, on a skin treatment duty
 * of the shed (R60), or undefined for a payload this catalog cannot say. */
function tickDrugArgs(
  args: Record<string, unknown>,
  language: Language,
): Record<"failed" | "failed_on" | "next", string> | undefined {
  const codes = args.failed;
  const next = typeof args.next === "string" ? TICK_NEXT_KEYS[args.next] : undefined;
  if (!Array.isArray(codes) || !codes.every((code) => typeof code === "string") || next === undefined) {
    return undefined;
  }
  if (typeof args.failed_on !== "string" || !ISO_DATE.test(args.failed_on)) return undefined;
  return {
    failed: substanceList((key, params) => translate(language, key, params), codes as string[]),
    failed_on: formatDate(args.failed_on, language),
    next: translate(language, next),
  };
}

function quarantineClause(task: TaskTitleSource, language: Language): string {
  const titleKey = task.title_key;
  const args = task.title_args;
  if (!titleKey || !args) return "";
  const leaveOut = leaveOutClause(task, args, language);
  // Repair 7: which drug the ticks survived here, and the one to use instead; the
  // treatment asked again because of it says so in its own text.
  const drug =
    SHED_TREATMENT_KEYS.has(titleKey) && args.next !== undefined && args.retreat !== true
      ? tickDrugArgs(args, language)
      : undefined;
  if (leaveOut !== "" || drug !== undefined) {
    return leaveOut + (drug === undefined ? "" : clause(language, "taskGen.quarantine_tick_drug", drug));
  }
  if (
    (titleKey === "quarantine_redrench" ||
      (titleKey === "quarantine_drench_catch_up" && args.redrench === true)) &&
    args.oxyclozanide === true
  ) {
    return ` — ${translate(language, "taskGen.quarantine_redrench_oxyclozanide")}`;
  }
  if (titleKey === "quarantine_fluke_drench" && args.baseline_missed === true) {
    return ` — ${translate(language, "taskGen.quarantine_fluke_drench_baseline_missed")}`;
  }
  return "";
}

function labelList(
  value: unknown,
  labels: Readonly<Record<string, MessageKey>>,
  language: Language,
): string | undefined {
  if (!Array.isArray(value) || !value.every((item) => typeof item === "string")) return undefined;
  const items = value as string[];
  if (!items.every((item) => Object.hasOwn(labels, item))) return undefined;
  return items.map((item) => translate(language, labels[item])).join(", ");
}

/** The round-B duty's variant key and list args, or undefined when a value
 * has an unexpected shape (the payload's own title then renders). */
function roundBDutyArgs(
  titleKey: string,
  titleArgs: Record<string, unknown>,
  language: Language,
): { key?: string; args: Record<string, string> } | undefined {
  if (titleKey === "quarantine_fever_vet" || titleKey === "quarantine_fever_vet_signs") {
    const signs = titleArgs.signs;
    if (signs === undefined || (Array.isArray(signs) && signs.length === 0)) {
      // The variant names its signs: a payload without them renders its own title.
      return titleKey === "quarantine_fever_vet" ? { args: {} } : undefined;
    }
    const list = labelList(signs, HOLD_SIGN_LABEL_KEYS, language);
    return list === undefined ? undefined : { key: "quarantine_fever_vet_signs", args: { signs: list } };
  }
  if (titleKey === "quarantine_finding_vet") {
    const list = labelList(titleArgs.findings, FINDING_LABEL_KEYS, language);
    return list === undefined ? undefined : { args: { findings: list } };
  }
  if (titleKey === "johnes_segregate") {
    return titleArgs.kind === "reactor" ? { key: "johnes_segregate_reactor", args: {} } : { args: {} };
  }
  if (titleKey === "quarantine_scan_review") {
    const variant = typeof titleArgs.problem === "string" ? SCAN_REVIEW_KEYS[titleArgs.problem] : undefined;
    return variant === undefined ? undefined : { key: variant, args: {} };
  }
  if (titleKey === "herd_test_sample_why") {
    // The variant names its tests and why: never a stored key of its own.
    return undefined;
  }
  if (titleKey === "herd_test_sample") {
    const list = labelList(titleArgs.tests, TEST_LABEL_KEYS, language);
    if (list === undefined) return undefined;
    const code = titleArgs.reason_code;
    if (typeof code !== "string" || code === "") return { args: { tests: list } };
    // A reason this catalog does not know renders the payload's own title.
    if (!Object.hasOwn(ASK_REASON_KEYS, code)) return undefined;
    return {
      key: "herd_test_sample_why",
      args: { tests: list, why: translate(language, ASK_REASON_KEYS[code]) },
    };
  }
  if (titleKey === "johnes_source_goats") {
    const tags = goatListTags(titleArgs);
    return tags === undefined ? undefined : { args: { tags } };
  }
  return { args: {} };
}

const ROUND_B_DUTY_KEYS: ReadonlySet<string> = new Set([
  "quarantine_fever_vet",
  "quarantine_fever_vet_signs",
  "quarantine_finding_vet",
  "johnes_segregate",
  "quarantine_scan_review",
  "herd_test_sample",
  "herd_test_sample_why",
  "johnes_source_goats",
]);

/** A goat-list step's tags (every non-blank one, in order; repairs 6 and 7: less
 * the goats left out of it for good and those already treated, while any other is
 * left), or undefined when its payload carries no list of tags. */
function goatListTags(args: Record<string, unknown> | null | undefined): string | undefined {
  const raw = args?.tags;
  if (!Array.isArray(raw) || !raw.every((tag) => typeof tag === "string")) return undefined;
  const ids = Array.isArray(args?.animal_ids) ? args.animal_ids : [];
  const out = leftOutGoats(args?.left_out);
  const treated = treatedGoatIds(args);
  const tags = (raw as string[]).map((tag) => tag.trim());
  const kept = tags.filter((_tag, index) => !out.has(ids[index]));
  const asked = tags.filter((_tag, index) => !out.has(ids[index]) && !treated.has(ids[index]));
  const shown = [asked, kept, tags].find((list) => list.length > 0) ?? tags;
  return shown.filter((tag) => tag !== "").join(", ");
}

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
  if ((name === "components" || name === "programmes") && Array.isArray(value)) {
    // herd-round-deferrals-and-spacing: the vet review names the vaccines a
    // goat failed the check for (programmes), as the rounds name theirs.
    return value
      .map((item: unknown) =>
        typeof item !== "string"
          ? String(item)
          : name === "programmes" && Object.hasOwn(PLAN_ITEM_LABEL_KEYS, item)
            ? translate(language, PLAN_ITEM_LABEL_KEYS[item])
            : programmeLabel(item, language),
      )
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
  if (
    (name === "date" || name === "session" || name === "since" || name.endsWith("_date"))
    && typeof value === "string"
    && ISO_DATE.test(value)
  ) {
    return formatDate(value, language);
  }
  return String(value);
}

/** medicine-fu-01: the farm's next tick drug a re-treat duty names. */
const TICK_NEXT_KEYS: Readonly<Record<string, MessageKey>> = {
  PYRETHROID: "taskGen.tick_next.PYRETHROID",
  AMITRAZ: "taskGen.tick_next.AMITRAZ",
  VET: "taskGen.tick_next.VET",
};

/** medicine-fu-01: the external-parasite check's title in the farm's tick
 *  state (title_args.acaricide; absent: the pyrethroid base title). */
const ECTOPARASITE_VARIANTS: Readonly<Record<string, string>> = {
  AMITRAZ: "ectoparasite_check_round_amitraz",
  VET: "ectoparasite_check_round_vet",
};

/** medicine-fu-01: the tick and prescription duties' args the generic
 *  interpolation would print raw (lists of tags or drug codes, the pen or
 *  batch, the next drug), localized; undefined when a value has an
 *  unexpected shape (the payload's own title then renders). */
function medicineDutyArgs(
  titleKey: string,
  titleArgs: Record<string, unknown>,
  language: Language,
): Record<string, string> | undefined {
  const tr = (key: MessageKey, params?: Record<string, string | number>) => translate(language, key, params);
  const strings = (value: unknown): string[] | undefined =>
    Array.isArray(value) && value.every((item) => typeof item === "string") ? (value as string[]) : undefined;
  const out: Record<string, string> = {};
  if ("tags" in titleArgs) {
    const tags = strings(titleArgs.tags);
    if (tags === undefined) return undefined;
    const more = typeof titleArgs.more === "number" && titleArgs.more > 0 ? ` +${titleArgs.more}` : "";
    out.tags = `${tags.filter((tag) => tag !== "").join(", ")}${more}`;
  }
  for (const name of ["failed", "drugs"] as const) {
    if (!(name in titleArgs)) continue;
    const codes = strings(titleArgs[name]);
    if (codes === undefined) return undefined;
    out[name] = substanceList(tr, codes);
  }
  if (titleKey === "tick_recheck" || titleKey === "tick_recheck_uncounted" || titleKey === "tick_retreat") {
    const batch = batchIdText(titleArgs.batch);
    const bucket = titleArgs.bucket;
    if (batch !== undefined) out.pen = tr("tickCheck.batch", { id: batch });
    else if (typeof bucket === "string" && bucket.trim() !== "") out.pen = enumLabel("bucket", bucket.trim(), language);
    else return undefined;
  }
  if (titleKey === "tick_retreat") {
    const next = typeof titleArgs.next === "string" ? TICK_NEXT_KEYS[titleArgs.next] : undefined;
    if (next === undefined) return undefined;
    out.next = tr(next);
  }
  return out;
}

const MEDICINE_DUTY_KEYS: ReadonlySet<string> = new Set([
  "tick_recheck",
  "tick_recheck_uncounted",
  "tick_retreat",
  "buy_tick_drug",
  "prescription_review",
]);

export function resolveTaskTitle(task: TaskTitleSource, language: Language): string {
  let key = task.title_key ? `${TASKGEN_PREFIX}${task.title_key}` : null;
  // Unknown keys (a backend ahead of this catalog) render the payload's own
  // title — the fallback chain is te → en → never the raw key.
  if (!key || !(key in en)) return task.title;
  // medicine-fu-01: the external-parasite check names the farm's tick drug;
  // an acaricide this catalog does not know renders the payload's title.
  if (task.title_key === "ectoparasite_check_round") {
    const acaricide = task.title_args?.acaricide;
    if (acaricide !== undefined && acaricide !== null) {
      const variant = typeof acaricide === "string" ? ECTOPARASITE_VARIANTS[acaricide] : undefined;
      if (variant === undefined) return task.title;
      key = `${TASKGEN_PREFIX}${variant}`;
    }
  }
  // quarantine-v2 round B: a variant key or a localized list.
  let roundBArgs: Record<string, string> | undefined;
  if (task.title_key && ROUND_B_DUTY_KEYS.has(task.title_key)) {
    const shaped = roundBDutyArgs(task.title_key, task.title_args ?? {}, language);
    if (shaped === undefined) return task.title;
    if (shaped.key !== undefined) key = `${TASKGEN_PREFIX}${shaped.key}`;
    roundBArgs = shaped.args;
  }
  let medicineArgs: Record<string, string> | undefined;
  if (task.title_key && MEDICINE_DUTY_KEYS.has(task.title_key)) {
    medicineArgs = medicineDutyArgs(task.title_key, task.title_args ?? {}, language);
    if (medicineArgs === undefined) return task.title;
    if (task.title_key === "tick_recheck" && task.title_args?.counted === false) {
      key = `${TASKGEN_PREFIX}tick_recheck_uncounted`;
    }
  }
  try {
    if (task.title_key === "kidding_watch" && Number(task.title_args?.days_before) === 0) {
      key = `${TASKGEN_PREFIX}kidding_watch_due`;
    }
    // The grouped feed reminder (feeding-05) names how many items are low;
    // one item reads in the singular.
    if (task.title_key === "feed_reorder_group" && Number(task.title_args?.count) === 1) {
      key = `${TASKGEN_PREFIX}feed_reorder_group_one`;
    }
    // kidding-litter-and-colostrum: a coccidiosis problem window's check.
    if (task.title_key === COCCIDIOSIS_CHECK_KEY && task.title_args?.toltrazuril === true) {
      key = `${TASKGEN_PREFIX}kid_coccidiosis_check_problem_window`;
    }
    // quarantine-v2 round B: a quarantine step's variant text.
    const variant = quarantineVariantKey(task);
    if (variant !== undefined) key = `${TASKGEN_PREFIX}${variant}`;
    // Repair 7: a treatment the ticks survived names the drug; a payload this
    // catalog cannot say renders its own title.
    const again = task.title_args?.retreat === true && ONE_GOAT_VARIANTS[task.title_key ?? ""] !== undefined;
    const drugArgs = again ? tickDrugArgs(task.title_args ?? {}, language) : undefined;
    if (again && drugArgs === undefined) return task.title;
    // herd-round-deferrals-and-spacing: an owed-doses session too long for
    // one list is issued in parts; part 1 of one reads as the list itself.
    // herd-round-deferrals-and-spacing repair 1 (O-PARTS): a session issued
    // in parts names its part on every part, part 1 included (title_args
    // parts); an older server's single part shows no suffix.
    if (task.title_key === "owed_vaccine_dose_session"
      && (Number(task.title_args?.part) > 1 || Number(task.title_args?.parts) > 1)) {
      key = `${TASKGEN_PREFIX}owed_vaccine_dose_session_part`;
    }
    const args: Record<string, string | number> = {};
    for (const [name, value] of Object.entries(task.title_args ?? {})) {
      if (
        value === null ||
        value === undefined ||
        name === "destinations" ||
        name === "exceptions" ||
        name === "late_pregnant_tags" ||
        name === "toltrazuril" ||
        name === "animal_ids" ||
        name === "signs" ||
        QUARANTINE_FORM_ARGS.has(name) ||
        PRE_KIDDING_ET_ARGS.includes(name)
      ) {
        continue;
      }
      args[name] = localizedArg(name, value, language);
    }
    if (medicineArgs !== undefined) Object.assign(args, medicineArgs);
    if (roundBArgs !== undefined) Object.assign(args, roundBArgs);
    if (drugArgs !== undefined) Object.assign(args, drugArgs);
    if (
      (task.title_key && GOAT_LIST_KEYS.has(task.title_key)) ||
      (variant !== undefined && TAGGED_VARIANTS.has(variant))
    ) {
      const tags = goatListTags(task.title_args);
      if (tags === undefined) return task.title;
      args.tags = tags;
    }
    // animals-01-fu: a release names the pens its goats go to by sex
    // (animals-fu-01: or the one pen a batch nobody leaves by sex goes to).
    // A payload's own `bucket` (an older shape) still wins.
    const isRelease = Boolean(task.title_key && RELEASE_DUTY_KEYS.has(task.title_key));
    const releaseTo =
      isRelease && String(args.bucket ?? "").trim() === ""
        ? releaseDestinations(task.title_args)
        : undefined;
    if (releaseTo !== undefined) {
      if (releaseTo.length === 2) {
        key = `${TASKGEN_PREFIX}quarantine_release_mixed`;
      } else if (releaseTo[0] === RELEASE_MALE_PEN) {
        key = `${TASKGEN_PREFIX}quarantine_release_males`;
      } else {
        key = `${TASKGEN_PREFIX}quarantine_release`;
        args.bucket = enumLabel("bucket", releaseTo[0], language);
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
    // animals-fu-01: the goats the release places outside those pens.
    const exceptions = isRelease ? releaseExceptionsList(task.title_args, language) : "";
    // herd-vaccines-01-cadence: a calendar round whose catalog string gained
    // the month, on a row without it (a PPR round from the anniversary rule),
    // renders the payload's own English title, never raw braces.
    const main = translate(language, key as MessageKey, args);
    // Repair 5: so does a doe's way out of a pregnancy pen without its pen, and
    // (repair 7) a tick text without the drug that failed.
    if (
      task.title_key
      && (MONTHED_ROUND_KEYS.has(task.title_key)
        || task.title_key === "leave_pregnancy_pen"
        || TICK_DRUG_TEXTS.has(task.title_key))
      && UNFILLED_PLACEHOLDER.test(main)
    ) {
      return task.title;
    }
    const rendered =
      main +
      (exceptions === ""
        ? ""
        : translate(language, "taskGen.quarantine_release_exceptions", { list: exceptions })) +
      (lateTags === undefined
        ? ""
        : translate(language, "taskGen.quarantine_rest_late_pregnant", {
            tags: lateTags.join(", "),
          })) +
      (task.title_key === "quarantine_arrival_inspection" && task.title_args?.long_hot_journey === true
        ? translate(language, "taskGen.quarantine_arrival_long_hot_journey")
        : "") +
      quarantineClause(task, language) +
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
