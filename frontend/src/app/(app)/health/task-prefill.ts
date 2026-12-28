import type { TaskOut } from "@/api/generated/models";
import { WORM_CHECK_ROUND_KEYS } from "@/components/worm-check-guide";

/** Product/disease hints parsed from a linked duty's title, so recorded
 * events match the vaccination templates instead of leaving both blank. */
/** kidding-litter-and-colostrum: the vaccine duties a kidding puts on the
 * board (backend services/health.py KID_EARLY_ET_KEY, KID_EARLY_ET_BOOSTER_KEY,
 * POST_KIDDING_ET_TT_KEY, POST_KIDDING_TT_KEY) and the vaccine each one's
 * record names. Their titles carry tags after the fixed phrase, so the title
 * is never scanned for them. A kid's early ET and its booster are ET doses
 * (an ET-only vial closes them; with the farm's ET + TT vial, write "ET + TT"
 * so the kid's tetanus row moves too); the dam's ET + TT after kidding is one
 * combined vial; her tetanus after kidding a tetanus dose. */
export const KIDDING_VACCINE_DUTY_TARGETS: Readonly<Record<string, string>> = {
  kid_early_et: "Enterotoxaemia (ET)",
  kid_early_et_booster: "Enterotoxaemia (ET)",
  post_kidding_et_tt: "Enterotoxaemia (ET) + Tetanus (TT)",
  post_kidding_tt: "Tetanus (TT)",
};

/** The duty a kid's early ET dose is recorded from: its record's next-due
 * date is the booster's, set by the server when left empty. */
export const KID_EARLY_ET_KEY = "kid_early_et";

/** quarantine-v2: a purchase batch's quarantine steps that record a dose
 * (backend models/helpers.py QUARANTINE_STEPS) and the target each one's
 * record names, the server's canonical target for it
 * (services/health.py canonical_target_for_task). Their titles are
 * instructions, and a goat list's ends in tags (a tag such as "ET-5" is no
 * vaccine), so they are read by key, never scanned. */
export const QUARANTINE_STEP_TARGETS: Readonly<Record<string, string>> = {
  quarantine_deworm: "Deworming",
  quarantine_drench_catch_up: "Deworming",
  quarantine_redrench: "Deworming",
  quarantine_fluke_drench: "Deworming",
  quarantine_et_dose1: "Enterotoxaemia (ET) + Tetanus (TT)",
  quarantine_et_booster: "Enterotoxaemia (ET) + Tetanus (TT)",
  quarantine_catch_up_et: "Enterotoxaemia (ET) + Tetanus (TT)",
  quarantine_catch_up_et_booster: "Enterotoxaemia (ET) + Tetanus (TT)",
  quarantine_ppr_vaccine: "PPR",
  quarantine_catch_up_ppr: "PPR",
  quarantine_goat_pox_vaccine: "Goat Pox",
  quarantine_catch_up_goat_pox: "Goat Pox",
  quarantine_fmd_vaccine: "FMD",
  quarantine_fmd_booster: "FMD",
  quarantine_catch_up_fmd: "FMD",
  quarantine_catch_up_fmd_booster: "FMD",
  quarantine_hs_vaccine: "Haemorrhagic Septicaemia (HS)",
  quarantine_hs_booster: "Haemorrhagic Septicaemia (HS)",
  quarantine_catch_up_hs: "Haemorrhagic Septicaemia (HS)",
  quarantine_tt_follow_up: "Tetanus (TT)",
  quarantine_et_follow_up: "Enterotoxaemia (ET)",
};

/** quarantine-v2 (R10): the quarantine drench steps, whose review ticks a
 * goat not drinking today ('Not drinking: drench later', drench_later_ids). */
export const QUARANTINE_DRENCH_STEP_KEYS: ReadonlySet<string> = new Set([
  "quarantine_deworm",
  "quarantine_drench_catch_up",
  "quarantine_redrench",
  "quarantine_fluke_drench",
]);

/** quarantine-v2 (H06-PARTIAL, R24; backend api/health.py
 * PARTIAL_ET_TT_STEP_KEYS): the quarantine ET + TT steps a record giving one
 * of the two vaccines may close; the app then lists the goats for the other. */
export const QUARANTINE_PARTIAL_ET_TT_KEYS: ReadonlySet<string> = new Set([
  "quarantine_et_dose1",
  "quarantine_et_booster",
  "quarantine_catch_up_et",
  "quarantine_catch_up_et_booster",
]);

/** quarantine-v2: the quarantine booster steps, whose list marks a goat
 * whose earlier dose of the course came from another list. */
export const QUARANTINE_BOOSTER_STEP_KEYS: ReadonlySet<string> = new Set([
  "quarantine_et_booster",
  "quarantine_fmd_booster",
  "quarantine_hs_booster",
  "quarantine_catch_up_et_booster",
  "quarantine_catch_up_fmd_booster",
]);

export function taskPrefill(task: TaskOut): {
  product_name?: string;
  disease_target?: string;
} {
  if (
    task.category === "VACCINE" &&
    task.title_key &&
    Object.hasOwn(KIDDING_VACCINE_DUTY_TARGETS, task.title_key)
  ) {
    return { disease_target: KIDDING_VACCINE_DUTY_TARGETS[task.title_key] };
  }
  if (task.title_key && Object.hasOwn(QUARANTINE_STEP_TARGETS, task.title_key)) {
    // quarantine-v2: no product is prefilled for a drench (the four drugs are
    // chosen at record time), and a vaccine step names its programme.
    const target = QUARANTINE_STEP_TARGETS[task.title_key];
    return target === "Deworming"
      ? { product_name: undefined, disease_target: target }
      : { disease_target: target };
  }
  // Strip auto-task scaffolding: "[Supplier #3] Day 4: …" → "…", and a
  // trailing ": <animal tag>" ("Pre-kidding ET+TT vaccine: G-ABC12").
  let title = task.title.replace(/^\[[^\]]*\]\s*/, "");
  title = title.replace(/^Days?\s*\d+(?:[–—-]\d+)?:\s*/i, "");
  if (task.animal_tag && title.endsWith(`: ${task.animal_tag}`)) {
    title = title.slice(0, -`: ${task.animal_tag}`.length);
  }
  if (task.category === "DEWORMING") {
    // health-08-worm-checks round 3: a worm check's title gives the check's
    // own instructions after its dash ("FAMACHA and Five Point Check, …"),
    // never a drug. The drug is chosen at record time by the guide's pairs,
    // so no product is prefilled: the instructions are no product, and at
    // over the product box's 120 characters they refused every pen review.
    if (task.title_key && WORM_CHECK_ROUND_KEYS.has(task.title_key)) {
      return { product_name: undefined, disease_target: "Deworming" };
    }
    const drug = title.split("—")[1]?.trim();
    return { product_name: drug || undefined, disease_target: "Deworming" };
  }
  if (task.category === "VACCINE") {
    const vaccinated = /vaccinate\s+(.+?)\s*(?:\(|$)/i.exec(title);
    if (vaccinated) return { disease_target: vaccinated[1].trim() };
    if (/et\s*\+\s*tt/i.test(title)) return { disease_target: "ET + TT pre-kidding" };
    if (title.trim()) return { disease_target: title.trim() };
  }
  return {};
}

/** The two vaccines of the combined ET + Tetanus product, as the server's
 * programme names them (backend services/health.py ET_TEMPLATE and
 * TETANUS_TEMPLATE). */
export const COMBINED_ET_TT_COMPONENTS: readonly string[] = [
  "Enterotoxaemia (ET)",
  "Tetanus (TT)",
];

/** The generated pre-kidding duty's fixed title phrase (backend
 * services/health.py PRE_KIDDING_VACCINE_TITLE): the doe's tag after it is
 * display text. */
const PRE_KIDDING_VACCINE_TITLE = "Pre-kidding ET+TT vaccine";
const ET_WORDS: ReadonlySet<string> = new Set(["et", "enterotoxaemia", "enterotoxemia"]);
const TT_WORDS: ReadonlySet<string> = new Set(["tt", "tetanus"]);

/** The operator-free part of a generated duty title (backend
 * services/health.py protocol_phrase_of): a quarantine duty's "[Batch #N] "
 * prefix ends at the last "]", and a pre-kidding duty is its fixed phrase
 * whatever tag follows it. */
function protocolPhrase(title: string): string {
  let phrase = title;
  if (phrase.startsWith("[")) {
    const closing = phrase.lastIndexOf("]");
    if (closing !== -1) phrase = phrase.slice(closing + 1);
  }
  phrase = phrase.trim();
  return phrase.startsWith(PRE_KIDDING_VACCINE_TITLE) ? PRE_KIDDING_VACCINE_TITLE : phrase;
}

/** health-06: the vaccines one dose of a combined-product duty administers,
 * or null. A goat's or a batch's VACCINE duty whose title names both ET and
 * tetanus (quarantine-v2: the quarantine's ET + TT steps, read by key; the
 * pre-kidding "ET+TT" duty and its booster) is one combined vial, read as the server reads
 * it (services/health.py combined_product_components). The form ticks both
 * vaccines and sends them as schedule_components, so a disease target typed
 * in Telugu still records the whole combined dose; the duty closes only when
 * both were given. A herd round is never read this way: it records one
 * vaccine per entry. This lists the vaccines in the vial, not what the record
 * counts for on the goat's schedule: that is the server's evidence rule
 * (services/health.py programmes_given_by_task), ET and TT for a quarantine
 * ET + TT dose and the pre-kidding course only for a pre-kidding dose (vet
 * sign-off Q4). With one vaccine given, a quarantine ET + TT step is recorded
 * with the one ticked (H06-PARTIAL: the app lists the goats for the other
 * tomorrow); any other duty cannot be recorded: the form says so
 * (health.validation.componentsBoth) and docs/field-workflows.md says what
 * follows for each duty. */
export function combinedDutyComponents(task: TaskOut): readonly string[] | null {
  return isCombinedProductDuty(task) ? COMBINED_ET_TT_COMPONENTS : null;
}

/** Whether the duty is one combined ET + Tetanus dose
 * (combinedDutyComponents). */
export function isCombinedProductDuty(task: TaskOut): boolean {
  if (task.category !== "VACCINE") return false;
  if (task.animal_id == null && task.purchase_batch_id == null) return false;
  // kidding-litter-and-colostrum: a kidding's vaccine duty is read by its key
  // (a tag after its fixed phrase, such as "TT-2", is no vaccine).
  if (task.title_key && Object.hasOwn(KIDDING_VACCINE_DUTY_TARGETS, task.title_key)) {
    return task.title_key === "post_kidding_et_tt";
  }
  // quarantine-v2: a quarantine step by its key (a goat list's tags are no
  // vaccine).
  if (task.title_key && Object.hasOwn(QUARANTINE_STEP_TARGETS, task.title_key)) {
    return QUARANTINE_PARTIAL_ET_TT_KEYS.has(task.title_key);
  }
  const words = protocolPhrase(task.title).toLowerCase().match(/[a-z0-9]+/g) ?? [];
  return words.some((word) => ET_WORDS.has(word)) && words.some((word) => TT_WORDS.has(word));
}

/** A programme name as a test hook and element id: "Tetanus (TT)" →
 * "tetanus-tt". */
export function componentSlug(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/** health-06: how the server keeps a linked record's disease target it could
 * not read (a dash, or the name typed in Telugu) in the record's notes, one
 * line of its own (backend api/health.py _record_event_mutation); the record
 * itself carries the duty's canonical target. */
export const TARGET_AS_ENTERED_PREFIX = "Target as entered: ";
