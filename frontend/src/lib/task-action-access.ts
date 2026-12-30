import { safeAppPath } from "@/lib/utils";

export type PermissionCheck = (permission: string) => boolean;

/** Subset of TaskOut consulted by the duty-board availability mirrors below. */
export interface TaskActionState {
  category: string;
  auto_generated: boolean;
  animal_id: number | null;
  purchase_batch_id: number | null;
  due_date: string;
  title_key?: string | null;
  title_args?: Record<string, unknown> | null;
}

/** quarantine-v2 round B, repair 5: who may skip a duty the quarantine made,
 * by the test it asks. Mirror of backend `services/tasks.py::skip_rule`
 * (tests/test_quarantine_v2_b_repair5_forms.py ties the two tables):
 * - NEVER: a scheduled step, a brucellosis or Johne's test, the vet's look a
 *   release waits for, a report to the veterinary officer;
 * - OWNER: every other step or duty the arrival check, the counts or the
 *   laboratory made. */
export type SkipRule = "OWNER" | "NEVER";

export const NEVER_SKIP_KEYS: ReadonlySet<string> = new Set([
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
  "quarantine_brucellosis_rbpt",
  "quarantine_brucellosis_confirm",
  "quarantine_brucellosis_reconfirm",
  "quarantine_brucellosis_retest",
  "quarantine_johnes_retest",
  "brucellosis_home_herd_test",
  "quarantine_finding_vet",
  "brucellosis_dvo_report",
  "johnes_report",
]);

export const OWNER_SKIP_KEYS: ReadonlySet<string> = new Set([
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
  "quarantine_skin_treatment",
  "quarantine_skin_repeat",
  "quarantine_skin_repeat_late",
  "quarantine_skin_scraping",
  "quarantine_mange_treatment",
  "quarantine_mange_repeat",
  "quarantine_blood_smear",
  "quarantine_tick_fever_treatment",
  "quarantine_footbath",
  "quarantine_redrench_counts",
  "quarantine_count_catch_up",
  "quarantine_rescan",
  "quarantine_fever_vet",
  "quarantine_kid_scours_vet",
  "quarantine_mange_vet_review",
  "quarantine_scan_review",
  "quarantine_record_pregnancy_owner",
  "quarantine_separate_male",
  "brucellosis_isolate",
  "johnes_segregate",
  "johnes_source_goats",
]);

const DISEASE_TESTS: ReadonlySet<string> = new Set([
  "RBPT",
  "IELISA",
  "CFT",
  "JOHNES_PCR",
  "JOHNES_ELISA",
]);

/** Who may skip a quarantine duty; null when it is none of the quarantine's
 * (the general rules below then decide). A herd goat's sample follows the step
 * it stands for, and a "sample again" the tests it takes again. */
export function taskSkipRule(task: TaskActionState): SkipRule | null {
  const args = task.title_args ?? {};
  const asked = task.title_key === "herd_test_sample" ? args.ask_key : task.title_key;
  if (typeof asked !== "string") return null;
  if (asked === "quarantine_resample") {
    const tests = Array.isArray(args.tests) ? args.tests : [];
    return tests.some((test) => typeof test === "string" && DISEASE_TESTS.has(test))
      ? "NEVER"
      : "OWNER";
  }
  if (NEVER_SKIP_KEYS.has(asked)) return "NEVER";
  return OWNER_SKIP_KEYS.has(asked) ? "OWNER" : null;
}

/** Repair 5 (R1): the results form of a finished sample duty. The laboratory
 * answers days after the samples closed it, and the batch's release waits for
 * the answer, so the row still leads to it. */
export function finishedSamplesPath(
  task: { status: string; action_url?: string | null; treatment_record_url?: string | null },
  can: PermissionCheck,
): string | null {
  if (task.status !== "DONE" && task.status !== "VERIFIED") return null;
  for (const link of [task.action_url, task.treatment_record_url]) {
    const path = permittedTaskActionPath(link, can);
    if (path !== null && path.startsWith("/health/samples?")) return path;
  }
  return null;
}

/** Mirror of the deterministic 409 gates in backend `api/tasks.py::skip`, so
 * the board never offers a Skip that the server is certain to reject:
 * - A duty the quarantine made follows `taskSkipRule` (repair 5): never, or
 *   the farm's owner alone (`isOwner`).
 * - Any other batch-linked generated duty is an auditable quarantine gate and
 *   refuses a manual skip while any goat of the batch is in quarantine. Once none
 *   is (the last one retired, or taken out by the owner's history correction)
 *   the backend closes those duties itself
 *   (`close_quarantine_protocol_if_unoccupied`, health-09), so a PENDING one
 *   on screen implies a batch still in quarantine — the skip can only 409.
 * - A generated WEANING duty, and a generated animal-linked BUCKET_MOVE duty,
 *   are each the only way out of the closed RECOVERY bucket for their doe/kids
 *   while pending (or the doe is inactive, which trips the linked-animal-
 *   active gate instead) — either branch is a guaranteed 409. BUCKET_MOVE also
 *   covers the pregnancy→DELIVERY move, which is legitimately skippable, but
 *   TaskOut carries no bucket state to tell the two flavors apart, and a
 *   guaranteed-409 dead click on the RECOVERY flavor is worse than graying out
 *   the rarer DELIVERY one, so both categories fail closed here.
 * - A generated animal-linked ULTRASOUND duty closes an open breeding service:
 *   while the linked service's outcome is still PENDING the skip can only 409
 *   (the doe would idle in the breeding pen with no prompt to resolve her),
 *   and the ultrasound form accepts a backdated result, so recording the scan
 *   is always available. TaskOut carries no breeding outcome, so an
 *   animal-linked generated row fails closed even though a terminal service
 *   would be skippable server-side — the same approximation BUCKET_MOVE uses. */
export function taskSkipUnavailable(task: TaskActionState, isOwner = false): boolean {
  if (!task.auto_generated) return false;
  const rule = taskSkipRule(task);
  if (rule !== null) return rule === "NEVER" || !isOwner;
  if (task.purchase_batch_id !== null) return true;
  if (task.category === "ULTRASOUND" && task.animal_id !== null) return true;
  return (
    (task.category === "WEANING" || task.category === "BUCKET_MOVE") && task.animal_id !== null
  );
}

/** Mirror of the linked-duty due-date guard in backend
 * `api/health.py::_record_event_mutation`: a linked event's date can never be
 * in the future and must not precede the duty's due date, so submitting the
 * form of a future-dated VACCINE/DEWORMING duty can only 409 ("not due yet")
 * until that day arrives. Ultrasound/kidding forms are exempt — recording an
 * early return-to-heat or an early kidding is legitimate. */
export function taskFormNotDueYet(task: TaskActionState, today: string): boolean {
  return (
    (task.category === "VACCINE" || task.category === "DEWORMING") &&
    task.due_date > today
  );
}

/** The parts of TaskOut that say whether a duty closes only through its form. */
export interface TaskFormState {
  requires_form?: boolean;
  action_url?: string | null;
}

/** duties-05: the duty closes only through its record form (a vaccination,
 * deworming, pregnancy scan or kidding), so `POST /api/tasks/{id}/complete`
 * refuses a bare Done for it with a 409. The server computes `requires_form`
 * with the very predicate that route refuses by (backend
 * `api/_shared.py::task_requires_form`), including a generated form duty that
 * lost its link; no board re-derives the rule from categories. A form link
 * counts on its own too: the server builds one only for such a duty, and an
 * answer from before the flag existed carries the link alone. */
export function taskRequiresForm(task: TaskFormState): boolean {
  return task.requires_form === true || Boolean(task.action_url);
}

/** Task action URLs are generated by the backend, but opening their target
 * form also requires that module's manage permission. Unknown paths fail
 * closed even when they are otherwise safe same-origin application paths. */
export function permittedTaskActionPath(
  actionUrl: string | null | undefined,
  can: PermissionCheck,
): string | null {
  const rawPath = safeAppPath(actionUrl);
  // Backend-generated actions never contain encoded path separators or dot
  // segments. Reject them before URL normalization so an attacker-controlled
  // `/breeding/%2e%2e/finance` cannot borrow breeding.manage for /finance.
  if (!rawPath || /%(?:2e|2f|5c)/i.test(rawPath)) return null;
  const url = new URL(rawPath, "https://goatfarm.invalid");
  const path = url.pathname;
  const normalized = `${path}${url.search}${url.hash}`;
  if (path === "/breeding" || path.startsWith("/breeding/")) {
    return can("breeding.manage") ? normalized : null;
  }
  if (path === "/kidding" || path.startsWith("/kidding/")) {
    return can("kidding.manage") ? normalized : null;
  }
  if (path === "/health" || path.startsWith("/health/")) {
    return can("health.manage") ? normalized : null;
  }
  return null;
}
