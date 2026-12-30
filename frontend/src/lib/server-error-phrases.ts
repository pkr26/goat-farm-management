/**
 * Server-error mapping.
 *
 * Resolution order (mapServerError):
 *
 * 1. The refusal's `reason` and `params` (frontend-02, UI-025 / UI-017): RFC
 *    9457 extension members the backend sends on the refusals that name a
 *    specific cause — a medicine withdrawal and its last day, a movement
 *    restriction, a batch quarantine and its release date, a pregnancy-pen
 *    move without a pregnancy, an illegal pen move and the pens allowed, a
 *    ready-mix shortage and its kg, an owner's blocked account deletion, a
 *    tablet PIN shorter than the server's minimum and the lengths it takes, a
 *    save refused by the account's write limit and the minutes to wait. The
 *    sentence is the catalog's, with dates through the farm date formatter,
 *    pens through enumLabel and recipes through the caller's recipe label.
 * 2. The historically pinned byte-exact English phrases and the pinned
 *    sentence shapes (duty conflicts, PIN errors, …).
 * 3. The machine-readable `code`: the four status classes (401
 *    UNAUTHENTICATED, 403 PERMISSION_DENIED, 422 VALIDATION_ERROR, 429
 *    RATE_LIMITED) and the 409 conflict families (LIFECYCLE_CONFLICT,
 *    STANDING_QUOTA_CONFLICT, STALE_STATE_CONFLICT), each to its family
 *    sentence — the only answer for a refusal that names no reason.
 * 4. Status-shaped rules for code-less responses (proxies, older deploys).
 * 5. Anything still unmapped passes the server text through unchanged
 *    (mapWorkerServerError gives the worker tablet a localized sentence with
 *    a short code instead).
 *
 * When a pinned backend message changes wording, its mapping breaks loudly in
 * the suite below — update the entry and both catalogs in the same change.
 */

import { enumLabel } from "@/lib/enum-labels";
import { formatDate, formatNumber } from "@/lib/format";
import type { TFn } from "@/lib/i18n";
import type { MessageKey } from "@/lib/i18n/en";
import { WORKER_PIN_MAX_LENGTH } from "@/lib/capabilities";
import { substanceLabel, substanceList } from "@/lib/medicines";
import { formatPersistedKg } from "@/lib/persisted-numbers";
import { pinLengthMessage } from "@/lib/worker-pin";
import { REASON_BULLET } from "@/lib/vaccine-deferrals";

/** A refusal's parameters, as api-client's ApiError keeps them. */
export type ServerErrorParams = Readonly<Record<string, string | number | readonly string[]>>;

/** What a surface knows about a refusal beyond its detail, status and code. */
export interface ServerErrorContext {
  /** The backend's reason code (ApiError.reason). */
  reason?: string | null;
  /** The reason's parameters (ApiError.params). */
  params?: ServerErrorParams | null;
  /** A feed recipe's display name for its code (the feeding page's catalog);
   *  without one the code itself shows. */
  recipeLabel?: (code: string) => string;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** An ISO date parameter in the farm's date format, or null. */
function dateParam(params: ServerErrorParams | null | undefined, name: string): string | null {
  const value = params?.[name];
  if (typeof value !== "string" || !ISO_DATE.test(value)) return null;
  const formatted = formatDate(value);
  return formatted === "—" ? null : formatted;
}

function textParam(params: ServerErrorParams | null | undefined, name: string): string | null {
  const value = params?.[name];
  return typeof value === "string" && value.length > 0 ? value : null;
}

function kgParam(params: ServerErrorParams | null | undefined, name: string): number | null {
  const value = params?.[name];
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

/** A wait in whole minutes from 1 to 60 (the server's Retry-After, at most
 *  an hour, rounded up), or null. */
function minutesParam(params: ServerErrorParams | null | undefined, name: string): number | null {
  const value = params?.[name];
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 60
    ? value
    : null;
}

/** A PIN length parameter (a whole number of digits up to the longest PIN
 *  any server takes), or null. */
function pinLengthParam(params: ServerErrorParams | null | undefined, name: string): number | null {
  const value = params?.[name];
  return typeof value === "number" &&
    Number.isInteger(value) &&
    value >= 1 &&
    value <= WORKER_PIN_MAX_LENGTH
    ? value
    : null;
}

function listParam(
  params: ServerErrorParams | null | undefined,
  name: string,
): readonly string[] | null {
  const value = params?.[name];
  return Array.isArray(value) && value.every((item) => typeof item === "string") ? value : null;
}

/** medicine-fu-01: a finite number parameter (a percentage or a count), or null. */
function numberParam(params: ServerErrorParams | null | undefined, name: string): number | null {
  const value = params?.[name];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** medicine-fu-01: each TICK_CHECK_GOATS problem's sentence. */
const TICK_CHECK_GOATS_KEYS: Readonly<Record<string, MessageKey>> = {
  NOT_ON_RECORD: "serverErrors.tickCheckGoats.NOT_ON_RECORD",
  LATE_PREGNANT: "serverErrors.tickCheckGoats.LATE_PREGNANT",
  RECENTLY_TREATED: "serverErrors.tickCheckGoats.RECENTLY_TREATED",
  TOO_FEW: "serverErrors.tickCheckGoats.TOO_FEW",
  NOT_MARKED: "serverErrors.tickCheckGoats.NOT_MARKED",
  MISSING: "serverErrors.tickCheckGoats.MISSING",
  DEPARTED: "serverErrors.tickCheckGoats.DEPARTED",
};

/** The catalog sentence for a refusal's reason (frontend-02), or null when
 *  the reason is unknown or its parameters cannot fill the sentence: the
 *  caller then falls back to the phrases and the family code, never to a
 *  half-filled sentence. */
/** quarantine-v2 round B: why a goat is not bred (BREEDING_BARRED params.bar). */
const BREEDING_BAR_KEYS: Readonly<Record<string, MessageKey>> = {
  BRUCELLOSIS_POSITIVE: "quarantine.bar.BRUCELLOSIS_POSITIVE",
  JOHNES_POSITIVE: "quarantine.bar.JOHNES_POSITIVE",
  JOHNES_REACTOR: "quarantine.bar.JOHNES_REACTOR",
  CCPP_CARRIER: "quarantine.bar.CCPP_CARRIER",
  EGGS_AFTER_REDRENCH: "quarantine.bar.EGGS_AFTER_REDRENCH",
  MEAT_ONLY_LITTER: "quarantine.bar.MEAT_ONLY_LITTER",
  INVESTIGATION_OPEN: "quarantine.bar.INVESTIGATION_OPEN",
  SIRE_RBPT_REQUIRED: "quarantine.bar.SIRE_RBPT_REQUIRED",
  // Repair 5: the one exit rule's unfinished tests (services/exits).
  BRUCELLOSIS_PENDING: "quarantine.bar.BRUCELLOSIS_PENDING",
  GROUP_BRUCELLOSIS: "quarantine.bar.GROUP_BRUCELLOSIS",
  JOHNES_PENDING: "quarantine.bar.JOHNES_PENDING",
};

/** Repair 5 (design 7): why a cull is refused like the sale it would replace
 * (SLAUGHTER_ONLY with problem DESTINATION_REQUIRED; params.bar). */
const CULL_REFUSED_KEYS: Readonly<Record<string, MessageKey>> = {
  BRUCELLOSIS_PENDING: "serverErrors.cullRefused.BRUCELLOSIS_PENDING",
  GROUP_BRUCELLOSIS: "serverErrors.cullRefused.GROUP_BRUCELLOSIS",
  JOHNES_PENDING: "serverErrors.cullRefused.JOHNES_PENDING",
  PREGNANT: "serverErrors.cullRefused.PREGNANT",
  KID_UNDER_3_MONTHS: "serverErrors.cullRefused.KID_UNDER_3_MONTHS",
  OWN_AGE_UNDER_3_MONTHS: "serverErrors.cullRefused.OWN_AGE_UNDER_3_MONTHS",
  AGE_UNKNOWN: "serverErrors.cullRefused.AGE_UNKNOWN",
  POSSIBLY_PREGNANT: "serverErrors.cullRefused.POSSIBLY_PREGNANT",
};

/** Repair 5 (design 8): what a duty nobody may skip needs (params.instead). */
const SKIP_NEVER_KEYS: Readonly<Record<string, MessageKey>> = {
  TEST: "serverErrors.skipNever.TEST",
  CLEARANCE: "serverErrors.skipNever.CLEARANCE",
  REPORT: "serverErrors.skipNever.REPORT",
};

/** quarantine-v2 round B: a slaughter-only goat's refused exit (params.problem). */
const SLAUGHTER_PROBLEM_KEYS: Readonly<Record<string, MessageKey>> = {
  LIVE_SALE: "serverErrors.slaughterOnly.LIVE_SALE",
  DESTINATION_REQUIRED: "serverErrors.slaughterOnly.DESTINATION_REQUIRED",
  PREGNANT: "serverErrors.slaughterOnly.PREGNANT",
  KID_UNDER_3_MONTHS: "serverErrors.slaughterOnly.KID_UNDER_3_MONTHS",
  PUT_DOWN_PREGNANT: "serverErrors.slaughterOnly.PUT_DOWN_PREGNANT",
  PUT_DOWN_KID_UNDER_3_MONTHS: "serverErrors.slaughterOnly.PUT_DOWN_KID_UNDER_3_MONTHS",
  // Repair 1 (IR13): the lawful-slaughter reading (PCA Slaughter House Rules
  // 2001 r. 3(2)): her own age under 3 months, and the unknowns a vet's
  // certificate (removal_reference) lifts.
  OWN_AGE_UNDER_3_MONTHS: "serverErrors.slaughterOnly.OWN_AGE_UNDER_3_MONTHS",
  AGE_UNKNOWN: "serverErrors.slaughterOnly.AGE_UNKNOWN",
  POSSIBLY_PREGNANT: "serverErrors.slaughterOnly.POSSIBLY_PREGNANT",
  PUT_DOWN_OWN_AGE_UNDER_3_MONTHS: "serverErrors.slaughterOnly.PUT_DOWN_OWN_AGE_UNDER_3_MONTHS",
  PUT_DOWN_AGE_UNKNOWN: "serverErrors.slaughterOnly.PUT_DOWN_AGE_UNKNOWN",
  PUT_DOWN_POSSIBLY_PREGNANT: "serverErrors.slaughterOnly.PUT_DOWN_POSSIBLY_PREGNANT",
  // Repair 2 (R40, R35): a goat whose brucellosis case is open is never sold
  // live; a meat sale out of quarantine waits for hers and her group's tests.
  INVESTIGATION_OPEN: "serverErrors.slaughterOnly.INVESTIGATION_OPEN",
  BRUCELLOSIS_PENDING: "serverErrors.slaughterOnly.BRUCELLOSIS_PENDING",
  // Repair 4 (OD-19 parts 2 and 5): no goat is sold while a Johne's result of
  // hers is at the lab or a Johne's retest asks her.
  JOHNES_PENDING: "serverErrors.slaughterOnly.JOHNES_PENDING",
};

/** quarantine-v2 round B, repair 1 (IR9): what each goat a treatment step
 *  still lists needs (params.needs, aligned with params.tags). */
const TREATMENT_NEED_KEYS: Readonly<Record<string, MessageKey>> = {
  CLASS: "serverErrors.treatmentRecordRequiredClass",
  INJECTION: "serverErrors.treatmentRecordRequiredInjection",
  ROUTE_UNKNOWN: "serverErrors.treatmentRecordRequiredRouteUnknown",
  REPEAT_GAP: "serverErrors.treatmentRecordRequiredRepeat",
  ORGANISM: "serverErrors.treatmentRecordRequiredOrganism",
  // Repair 6: somebody left her out of the treatment before this one.
  LEFT_OUT_BEFORE: "serverErrors.treatmentRecordRequiredLeftOutBefore",
};

/** The goats a treatment step still lists, each with her need when any goat
 *  needs more than a record of the right medicine; null when the parameters
 *  cannot fill the sentence. */
function treatmentRecordSentence(t: TFn, params: ServerErrorParams | null | undefined): string | null {
  const tags = listParam(params, "tags");
  if (tags === null) return null;
  const more = typeof params?.more === "number" && params.more > 0 ? ` +${params.more}` : "";
  const needs = listParam(params, "needs");
  const needFrom = listParam(params, "need_from");
  // CLASS everywhere (or a server that sends no needs) keeps today's text.
  if (needs === null || needs.every((need) => need === "CLASS")) {
    return t("serverErrors.treatmentRecordRequired", {
      tags: (tags.filter((tag) => tag.length > 0).join(", ") || "—") + more,
    });
  }
  if (needs.length !== tags.length) return null;
  const items: string[] = [];
  for (const [index, tag] of tags.entries()) {
    const need = needs[index];
    const key = Object.hasOwn(TREATMENT_NEED_KEYS, need) ? TREATMENT_NEED_KEYS[need] : undefined;
    if (key === undefined) return null;
    let phrase: string;
    if (need === "REPEAT_GAP") {
      const raw = needFrom?.[index];
      const date = typeof raw === "string" && ISO_DATE.test(raw) ? formatDate(raw) : "—";
      if (date === "—") return null;
      phrase = t(key, { date });
    } else {
      phrase = t(key);
    }
    items.push(t("serverErrors.treatmentRecordRequiredItem", { tag: tag.length > 0 ? tag : "—", need: phrase }));
  }
  return t("serverErrors.treatmentRecordRequired", { tags: items.join("; ") + more });
}

/** Repair 1 (R4-MF1): the reference a far-off weight was checked against,
 *  in the form's own words; null for a kind the catalog does not name. */
const WEIGHT_REFERENCE_KIND_KEYS: Readonly<Record<string, MessageKey>> = {
  EARLIER_WEIGHT: "quarantine.arrival.referenceKind.EARLIER_WEIGHT",
  BATCH_AVERAGE: "quarantine.arrival.referenceKind.BATCH_AVERAGE",
  BREED_AGE: "quarantine.arrival.referenceKind.BREED_AGE",
};

/** The kind of reference a WEIGHT_CONFIRM_REQUIRED refusal names, as a
 *  catalog phrase, or null. */
export function weightReferenceKind(t: TFn, kind: unknown): string | null {
  return typeof kind === "string" && Object.hasOwn(WEIGHT_REFERENCE_KIND_KEYS, kind)
    ? t(WEIGHT_REFERENCE_KIND_KEYS[kind])
    : null;
}

function reasonSentence(t: TFn, context: ServerErrorContext): string | null {
  const { reason, params } = context;
  switch (reason) {
    case "WITHDRAWAL": {
      const until = dateParam(params, "until");
      return until === null ? null : t("serverErrors.withdrawal", { until });
    }
    case "MOVEMENT_RESTRICTED":
      return t("serverErrors.movementRestricted");
    case "IN_QUARANTINE": {
      const releaseDate = dateParam(params, "release_date");
      if (releaseDate !== null) return t("serverErrors.inQuarantine", { release_date: releaseDate });
      // No release date at all: a batchless animal in the quarantine pen
      // (backend api/animals.py _quarantine_sale_reason), moved out by hand.
      // A date that is there but unreadable is not that case.
      return params?.release_date === undefined ? t("serverErrors.inQuarantinePen") : null;
    }
    case "NOT_PREGNANT":
      return t("serverErrors.notPregnant");
    case "ILLEGAL_MOVE": {
      const from = textParam(params, "from");
      const to = textParam(params, "to");
      const allowed = listParam(params, "allowed");
      if (from === null || to === null || allowed === null) return null;
      const pens = { from: enumLabel("bucket", from), to: enumLabel("bucket", to) };
      if (allowed.length === 0) return t("serverErrors.illegalMoveNoneAllowed", pens);
      return t("serverErrors.illegalMove", {
        ...pens,
        allowed: allowed.map((pen) => enumLabel("bucket", pen)).join(", "),
      });
    }
    case "FEED_SHORTAGE": {
      const recipeCode = textParam(params, "recipe_code");
      const needed = kgParam(params, "needed_kg");
      const available = kgParam(params, "available_kg");
      if (recipeCode === null || needed === null || available === null) return null;
      return t("serverErrors.feedShortage", {
        mix: context.recipeLabel?.(recipeCode) ?? recipeCode,
        available: formatPersistedKg(available),
        needed: formatPersistedKg(needed),
      });
    }
    case "OWNER_DELETE_BLOCKED":
      return t("serverErrors.ownerDeleteBlocked");
    case "ET_REPEAT":
      return etRepeatSentence(t, params);
    // herd-round-deferrals-and-spacing: a vaccine record names goats the one
    // deferral rule leaves out on its dose day (params: aligned animal_ids,
    // tags, each one's first reason and owed-from day, and the count).
    case "VACCINE_DEFERRED": {
      const tags = listParam(params, "tags");
      const reasons = listParam(params, "reasons");
      const count = numberParam(params, "count");
      if (tags === null || reasons === null || tags.length === 0 || tags.length !== reasons.length) {
        return null;
      }
      if (tags.length === 1) {
        return t("serverErrors.vaccineDeferred", { tag: tags[0], reason: deferralReasonLabel(t, reasons[0]) });
      }
      return t("serverErrors.vaccineDeferredMany", { count: count ?? tags.length });
    }
    // breeding-fu-02: a dam that kidded in her purchase quarantine waits for
    // her batch's release (her weaning, its skip, a new pregnancy).
    case "AWAITS_QUARANTINE_RELEASE":
      return t("serverErrors.awaitsQuarantineRelease");
    // quarantine-v2 (R11): a quarantine goat added to a herd vaccine round
    // within a week of her quarantine drench, or while it is owed.
    case "QUARANTINE_ADDITION_NEAR_DRENCH":
      return t("serverErrors.quarantineAdditionNearDrench");
    // quarantine-v2 round B (R58, R59, R61): a treatment step's Done before a
    // live treatment of its drug class covers every goat it lists.
    // Repair 1 (IR9): with each goat's need (params.needs, need_from).
    case "TREATMENT_RECORD_REQUIRED":
      return treatmentRecordSentence(t, params);
    // quarantine-v2 round B, repair 1 (IR5): a sample before its floor (a
    // worm count 14 days after her drench, a confirmation after its anchor),
    // or a pooled sample after the first drench.
    case "SAMPLE_NOT_DUE": {
      const tag = textParam(params, "tag");
      if (tag === null) return null;
      if (params?.from === undefined) return t("serverErrors.sampleNotDueNoDate", { tag });
      const date = dateParam(params, "from");
      return date === null ? null : t("serverErrors.sampleNotDue", { tag, date });
    }
    case "SAMPLE_TOO_LATE": {
      const date = dateParam(params, "until");
      return date === null ? null : t("serverErrors.sampleTooLate", { date });
    }
    // Repair 1 (R4-MF1, IR14): a weight 3 times or a third of her reference,
    // until she is weighed again and it is confirmed; and a weight over the
    // credible cap, never stored.
    case "WEIGHT_CONFIRM_REQUIRED": {
      const tag = textParam(params, "tag");
      const weight = kgParam(params, "weight");
      const reference = kgParam(params, "reference");
      if (tag === null || weight === null || reference === null) return null;
      return t("serverErrors.weightConfirmRequired", {
        tag,
        weight: formatPersistedKg(weight),
        reference: formatPersistedKg(reference),
      });
    }
    case "WEIGHT_NOT_CREDIBLE": {
      const tag = textParam(params, "tag");
      const cap = kgParam(params, "cap");
      if (tag === null || cap === null) return null;
      return t("serverErrors.weightNotCredible", { tag, cap: formatNumber(cap, { maximumFractionDigits: 1 }) });
    }
    // quarantine-v2 round B (R44, R72): a barred goat, one under brucellosis
    // investigation, or a kept sire with no negative test, named for breeding.
    case "BREEDING_BARRED": {
      const tag = typeof params?.tag === "string" ? params.tag : null;
      const bar = typeof params?.bar === "string" ? params.bar : null;
      if (tag === null || bar === null) return null;
      const why = Object.hasOwn(BREEDING_BAR_KEYS, bar) ? BREEDING_BAR_KEYS[bar] : undefined;
      return why === undefined ? null : t("serverErrors.breedingBarred", { tag, why: t(why) });
    }
    // quarantine-v2 round B (R40 (3), R45 (1)): a slaughter-only goat's exit.
    case "SLAUGHTER_ONLY": {
      const tag = typeof params?.tag === "string" ? params.tag : null;
      const problem =
        typeof params?.problem === "string" && Object.hasOwn(SLAUGHTER_PROBLEM_KEYS, params.problem)
          ? SLAUGHTER_PROBLEM_KEYS[params.problem]
          : undefined;
      if (tag === null || problem === undefined) return null;
      const bar = typeof params?.bar === "string" ? params.bar : "";
      if (params?.problem === "DESTINATION_REQUIRED" && Object.hasOwn(CULL_REFUSED_KEYS, bar)) {
        const mates = (listParam(params, "mates") ?? []).filter((mate) => mate.length > 0);
        return t("serverErrors.cullRefused", {
          tag,
          why: t(CULL_REFUSED_KEYS[bar], { mates: mates.join(", ") || "—" }),
        });
      }
      return t(problem, { tag });
    }
    // Repair 5: a tick, mange or tick-fever treatment within 14 days of the
    // last of the same kind (params: aligned tags, last, next).
    case "RECENT_DOSE": {
      const tags = listParam(params, "tags");
      const next = listParam(params, "next");
      if (tags === null || next === null || tags.length === 0 || tags.length !== next.length) return null;
      const latest = [...next].sort().at(-1) ?? "";
      if (!ISO_DATE.test(latest)) return null;
      return t("serverErrors.recentTreatment", { tags: tags.join(", "), next: formatDate(latest) });
    }
    case "SAMPLE_LIST_CHANGED": {
      const tags = listParam(params, "tags");
      return tags === null ? null : t("serverErrors.sampleListChanged", { tags: tags.join(", ") || "—" });
    }
    case "POOL_BEFORE_DRENCH_REQUIRED":
      return t("serverErrors.poolBeforeDrenchRequired");
    case "QUARANTINE_LIST_CHANGED":
      return t("serverErrors.quarantineListChanged");
    case "SKIP_NEVER": {
      const instead = textParam(params, "instead");
      const key = instead !== null && Object.hasOwn(SKIP_NEVER_KEYS, instead) ? SKIP_NEVER_KEYS[instead] : undefined;
      return key === undefined ? null : t(key);
    }
    case "SKIP_OWNER_ONLY":
      return t("serverErrors.skipOwnerOnly");
    case "CULL_NOT_PRICED": {
      const tag = textParam(params, "tag");
      return tag === null ? null : t("serverErrors.cullNotPriced", { tag });
    }
    // security-04: a two-factor account's password change, deletion or farm
    // transfer sent without its authenticator (or recovery) code.
    case "SECOND_FACTOR_REQUIRED":
      return t("serverErrors.stepUpCodeRequired");
    // ui-bug-09: a tablet PIN shorter than the server's minimum (a new
    // worker or a PIN reset), answered with the length the server takes.
    case "PIN_LENGTH": {
      const min = pinLengthParam(params, "min");
      const max = pinLengthParam(params, "max");
      return min === null || max === null || min > max ? null : pinLengthMessage(t, { min, max });
    }
    // platform-01: a fresh save refused by the account's write limit (2,000
    // saves on a farm in an hour, or 50,000 kept for replay): a 429 with
    // Retry-After whose request never ran. params.minutes is the wait.
    case "TOO_MANY_SAVES": {
      const minutes = minutesParam(params, "minutes");
      if (minutes === null) return null;
      return minutes === 1
        ? t("serverErrors.tooManySaves_one")
        : t("serverErrors.tooManySaves", { minutes });
    }
    // medicine-register: a banned drug (FSSAI), named by its reference code.
    case "PROHIBITED_MEDICINE": {
      const substances = listParam(params, "substances");
      if (substances === null || substances.length === 0) return null;
      return t("serverErrors.prohibitedMedicine", { names: substanceList(t, substances) });
    }
    // medicine-register: a typed withdrawal date before the medicine's rule,
    // without the vet's authority.
    case "WITHDRAWAL_BELOW_RULE": {
      const until = dateParam(params, "until");
      return until === null ? null : t("serverErrors.withdrawalBelowRule", { until });
    }
    // medicine-register: a goat's medicine mark the request did not answer.
    case "MEDICINE_CAUTION": {
      const tags = listParam(params, "tags");
      if (tags === null) return null;
      const named = tags.filter((tag) => tag.length > 0);
      const more = typeof params?.more === "number" && params.more > 0 ? ` +${params.more}` : "";
      return t("serverErrors.medicineCaution", {
        animals: (named.length > 0 ? named.join(", ") : "—") + more,
      });
    }
    case "MEDICINE_CONTENTS_MISMATCH": {
      const substances = listParam(params, "substances");
      if (substances === null || substances.length === 0) return null;
      return t("serverErrors.medicineContentsMismatch", { names: substanceList(t, substances) });
    }
    // medicine-register (round-4 repair): a strength the label's own figure
    // contradicts; params.stated and params.mg_per_ml are aligned.
    case "STRENGTH_MISMATCH": {
      const substance = textParam(params, "substance");
      const typed = textParam(params, "typed");
      const stated = listParam(params, "stated");
      const mgPerMl = listParam(params, "mg_per_ml");
      if (
        substance === null ||
        typed === null ||
        stated === null ||
        mgPerMl === null ||
        stated.length === 0 ||
        stated.length !== mgPerMl.length
      ) {
        return null;
      }
      return t("serverErrors.strengthMismatch", {
        substance: substanceLabel(t, substance),
        typed,
        stated: stated.map((written, index) => `${written} (${mgPerMl[index]} mg/ml)`).join("; "),
      });
    }
    // medicine-fu-01 (pa-22): the record's paperwork. Each list names the
    // drugs short of one fact: the prescription (vet and reference), a reserve
    // antibiotic's justification, or a culture result where only one will do.
    case "PRESCRIPTION_REQUIRED": {
      const prescriptionFor = listParam(params, "prescription_for");
      const justificationFor = listParam(params, "justification_for");
      const cultureFor = listParam(params, "culture_for");
      if (prescriptionFor === null || justificationFor === null || cultureFor === null) return null;
      const sentences = [
        prescriptionFor.length > 0
          ? t("serverErrors.prescriptionRequired", { drugs: substanceList(t, prescriptionFor) })
          : null,
        justificationFor.length > 0
          ? t("serverErrors.justificationRequired", { drugs: substanceList(t, justificationFor) })
          : null,
        cultureFor.length > 0 ? t("serverErrors.cultureRequired", { drugs: substanceList(t, cultureFor) }) : null,
      ].filter((sentence): sentence is string => sentence !== null);
      return sentences.length > 0 ? sentences.join(" ") : null;
    }
    // medicine-fu-01 (pa-27 part 2): a pen's acaricide treatment with the
    // tick question unanswered.
    case "TICK_CHECK_REQUIRED": {
      const substances = listParam(params, "substances");
      if (substances === null || substances.length === 0) return null;
      return t("serverErrors.tickCheckRequired", { drugs: substanceList(t, substances) });
    }
    // medicine-fu-01: counted goats the record or the recheck may not count.
    case "TICK_CHECK_GOATS": {
      const problem = textParam(params, "problem");
      const tags = listParam(params, "tags");
      if (problem === null || tags === null) return null;
      const key = TICK_CHECK_GOATS_KEYS[problem];
      if (key === undefined) return null;
      return t(key, { tags: tags.filter((tag) => tag.length > 0).join(", ") || "—" });
    }
    // medicine-fu-01: a recount dated outside the recheck window.
    case "TICK_RECHECK_WINDOW": {
      const from = dateParam(params, "from");
      const to = dateParam(params, "to");
      return from === null || to === null ? null : t("serverErrors.tickRecheckWindow", { from, to });
    }
    // medicine-fu-01: counts that would record a failure, before they are
    // confirmed (the recheck page opens its confirmation for this one).
    case "TICK_FAILURE_CONFIRM": {
      const efficacy = numberParam(params, "efficacy_percent");
      const before = numberParam(params, "ticks_before");
      const after = numberParam(params, "ticks_after");
      if (efficacy === null || before === null || after === null) return null;
      return t("serverErrors.tickFailureConfirm", {
        efficacy: String(Number(efficacy.toFixed(1))),
        before,
        after,
      });
    }
    // medicine-register: each group's codes joined with ",".
    case "MEDICINE_ALTERNATIVES": {
      const groups = listParam(params, "groups");
      if (groups === null || groups.length === 0) return null;
      return t("serverErrors.medicineAlternatives", {
        groups: groups
          .map((group) =>
            group
              .split(",")
              .map((code) => substanceLabel(t, code))
              .join(" / "),
          )
          .join("; "),
      });
    }
    default:
      return null;
  }
}

/** herd-round-deferrals-and-spacing: a deferral reason in the worker's words
 *  (the 'Before you vaccinate' bullet it is), or the code when unknown. */
function deferralReasonLabel(t: TFn, reason: string): string {
  const bullet = (REASON_BULLET as Readonly<Record<string, MessageKey>>)[reason];
  return bullet === undefined ? reason : t(bullet).replace(/[;.]$/, "");
}

/** health-fu-03: the ET_REPEAT refusal's sentence. params.tags and
 *  params.dates are aligned (each animal's ET dose nearest the record's
 *  date), params.more counts the animals past the server's bound. One date
 *  for all reads "{tag} had an ET dose on {date}"; several list each animal
 *  with its own date. Null when the parameters cannot fill it. */
function etRepeatSentence(t: TFn, params: ServerErrorParams | null | undefined): string | null {
  const tags = listParam(params, "tags");
  const dates = listParam(params, "dates");
  if (tags === null || dates === null || tags.length === 0 || tags.length !== dates.length) {
    return null;
  }
  if (!dates.every((date) => ISO_DATE.test(date))) return null;
  const more = params?.more;
  const tail = typeof more === "number" && more > 0 ? ", …" : "";
  if (dates.every((date) => date === dates[0])) {
    return t("serverErrors.etRepeat", { tag: `${tags.join(", ")}${tail}`, date: formatDate(dates[0]) });
  }
  return t("serverErrors.etRepeatMany", {
    animals: `${tags.map((tag, index) => `${tag} (${formatDate(dates[index])})`).join(", ")}${tail}`,
  });
}

/** 409 from POST /api/health/events (backend api/health.py ET_REPEAT_DETAIL,
 *  health-fu-03): an ET-giving record for animals that had an ET dose within
 *  14 days of its date, without et_repeat_acknowledged. The detail names each
 *  animal and date ("B9-01 on 2026-05-10, B9-02 on 2026-05-11 and 3 more"); the
 *  reason ET_REPEAT carries them as params. The health page shows its box. */
export const ET_REPEAT_PATTERN =
  /^Already had an ET dose within 14 days of this date: (.+)\. Record it again with et_repeat_acknowledged only if the vet ordered another dose$/;

/** Whether a refusal is the ET-repeat 409 (by its reason, or its pinned
 *  detail from a server path that drops the reason). */
export function isEtRepeatRefusal(
  detail: string,
  status: number | undefined,
  context?: ServerErrorContext,
): boolean {
  return status === 409 && (context?.reason === "ET_REPEAT" || ET_REPEAT_PATTERN.test(detail));
}

/** The reason's sentence alone (frontend-02), or null: for a surface that
 *  shows a known refusal in place (the dispense dialog's shortage) and
 *  everything else its usual way. */
export function serverReasonMessage(t: TFn, context: ServerErrorContext): string | null {
  return context.reason ? reasonSentence(t, context) : null;
}

/** 409 from POST /api/health/rounds/{id}/targets (backend api/health.py
 *  QUARANTINE_ROUND_ADDITION_DETAIL, hfu-04): the picked animal is a purchase
 *  batch's animal still in quarantine, and the addition did not carry
 *  quarantine_acknowledged. The round panel shows its confirmation box on it. */
export const QUARANTINE_ROUND_ADDITION_DETAIL =
  "A selected animal is in purchase-batch quarantine and its batch schedule gives its vaccines and deworming; add it only if the vet ordered this dose during quarantine (quarantine_acknowledged)";

/** 422 from POST /api/health/events (backend api/health.py
 *  NOTHING_LEFT_TO_RECORD_DETAIL, hfu-17): every quarantine animal of the
 *  batch already had the linked duty's vaccine, so the empty record closes
 *  the duty and writes no event; a cost or a suspected disease has nothing
 *  to go on. */
const NOTHING_LEFT_TO_RECORD_DETAIL =
  "Every animal of this batch already had this dose: nothing new is recorded, so leave the cost and the suspected-disease box empty";

/** 422 from POST /api/health/events (backend services/health.py
 *  COMBINED_TARGET_UNREADABLE_DETAIL, health-06): a combined ET + Tetanus duty
 *  (the day-20 batch dose, the pre-kidding duties) recorded with a disease
 *  target the server cannot read (a dash, the name typed in Telugu) and
 *  without both vaccines confirmed. The health form ticks both and sends
 *  them, so it meets this only when its duty list and the server disagree. */
export const COMBINED_TARGET_UNREADABLE_DETAIL =
  "This duty's vaccine gives ET and Tetanus (TT) in one dose, and the disease target names neither: write both (for example 'ET + TT'), leave it blank, or confirm both in schedule_components";

/** 422 from POST /api/health/events (backend services/health.py
 *  SCHEDULE_COMPONENTS_PRODUCT_DETAIL, quarantine-v2 round A repair 3,
 *  H06-PARTIAL): a quarantine ET + TT step recorded with one vaccine ticked
 *  while its vaccine product gives or names the other (the combined ET + TT
 *  vial gives both). A dose counts only for what it contained, so the crew
 *  ticks both, or picks the product of the one vaccine given. */
export const SCHEDULE_COMPONENTS_PRODUCT_DETAIL =
  "The vaccine product gives other vaccines than schedule_components: confirm every vaccine it gives (the combined ET + TT vial gives both), or record the product of the one vaccine given";

/** 422 from POST /api/feeding/dispense and from a correction's replacement
 *  (backend services/feeding.py ACIDIFIER_FOR_DOES_DETAIL): an
 *  ammonium-chloride ration for a bucket that may hold pregnant or lactating
 *  does, without `acidifier_acknowledged`. The dispense dialog shows its
 *  confirmation box on it, even when the recipe catalog did not load. */
export const ACIDIFIER_FOR_DOES_DETAIL =
  "This ration contains ammonium chloride (a urine acidifier for male kids) and this bucket can hold pregnant or lactating does, who must not be fed it. If it was really fed, record it again with acidifier_acknowledged set to true.";

/** 403 from POST /api/feeding/inventory/{item_id}/add (backend api/feeding.py
 *  FEED_PRICE_NEEDS_FINANCE_DETAIL, ui-bug-03): a price on received stock books
 *  a FEED expense, and the caller cannot record money. */
const FEED_PRICE_NEEDS_FINANCE_DETAIL = "Only someone who records money can enter a feed price";

/** 403 / 409 from POST /api/feeding/records/{record_id}/void (backend
 *  api/feeding.py FEEDING_VOID_NOT_ALLOWED_DETAIL and
 *  FEEDING_ALREADY_VOIDED_DETAIL, ui-bug-04). */
const FEEDING_VOID_NOT_ALLOWED_DETAIL =
  "Only a manager can cancel another worker's feeding entry or one from an earlier day";
export const FEEDING_ALREADY_VOIDED_DETAIL = "This feeding entry was already cancelled";

/** 403 / 409 from POST /api/health/events/{event_id}/void and its preview
 *  (backend api/health.py WITHDRAWAL_VOID_ACK_DETAIL,
 *  HEALTH_ALREADY_VOIDED_DETAIL and HEALTH_VOID_OWNER_ONLY_DETAIL, hfu-09).
 *  The entry-unavailable 422 cannot be reached from the dialog (it offers
 *  the whole entry only for a record that has one) and falls back. */
export const WITHDRAWAL_VOID_ACK_DETAIL =
  "Voiding this record lifts a medicine withdrawal; confirm it to continue";
const HEALTH_ALREADY_VOIDED_DETAIL = "Health record is already voided";
const HEALTH_VOID_OWNER_ONLY_DETAIL = "Only the farm owner can void this health record";

/** 409 from POST /api/tasks/{task_id}/complete (backend api/tasks.py
 *  WEIGHING_NEEDS_WEIGHTS_DETAIL, duties-fu-01): the monthly weighing round
 *  (or, since duties-fu-03, a manual herd-level weighing duty) was closed with
 *  no weight recorded for it. Skip with a reason stays open. */
const WEIGHING_NEEDS_WEIGHTS_DETAIL =
  "Record the weights first (animal page › Record weight), or skip this round with a reason";

/** Whether a refusal is the weighing round's "no weights yet" 409
 *  (duties-fu-03). The worker tablet answers it with its own sentence
 *  (worker.weighingNeedsWeights: hand the weigh sheet to the manager), since
 *  it has no animal pages; the web board keeps serverErrors.weighingNeedsWeights
 *  and does not offer it as a retry. */
export function isWeighingNeedsWeightsRefusal(detail: string): boolean {
  return detail === WEIGHING_NEEDS_WEIGHTS_DETAIL;
}

/** 400s from POST /api/tasks (backend api/tasks.py ASSIGNMENT_REQUIRED_DETAIL
 *  and CANNOT_COMPLETE_DETAIL, duties-03): anyone but the owner names a role or
 *  a worker for a new duty, and that role (or the worker's) must be able to
 *  complete duties. The New-duty dialog shows the same sentences inline. */
const ASSIGNMENT_REQUIRED_DETAIL = "Choose a role or a worker for this duty";
const CANNOT_COMPLETE_DETAIL = "This role cannot complete duties";

/** 409 from POST /api/health/events/preview: a whole-bucket review of more
 *  than 250 animals. Since hfu-10 the health page asks for a pen-set review
 *  whenever a product is named, so it gets this only without one (old clients
 *  still get it for every pen above 250). */
export const BULK_BUCKET_SCOPE_CAP_DETAIL =
  "Bulk health scope exceeds 250 animals; split it into smaller reviewed sets";

/** 400 from POST /api/health/events/preview (backend api/health.py
 *  _bulk_target_snapshot): nobody in the scope matches. For the next set of a
 *  herd round's pen, every animal on the round's list there already has the
 *  component (or is excluded): the health page says the pen is done for it
 *  (hfu-12). */
export const NO_ANIMALS_MATCH_DETAIL = "No active animals match the given scope";

/** 409 from POST /api/health/events (backend api/health.py
 *  SAME_DAY_REPEAT_DETAIL, hfu-10): a target animal already has this product
 *  recorded for the same type and date, and the write did not say it is a
 *  second dose the same day. The health page clears the review on it. */
const SAME_DAY_REPEAT_DETAIL =
  "Some of these animals already have this product recorded for this date; review again";

/** 409 from POST /api/health/events (backend api/health.py RECENT_DOSE_DETAIL,
 *  health-fu-02): a target animal of an unlinked pen write has this product
 *  recorded (same type) within 7 days of the event date (before or after it:
 *  the crew's case is a dose in the last 7 days), and the write did
 *  not say the vet ordered the repeat (recent_dose_acknowledged). The health
 *  page clears the review on it, so the next one shows the flagged animals
 *  and the box. */
export const RECENT_DOSE_DETAIL =
  "Some of these animals already have this product recorded in the last 7 days; confirm the vet ordered a repeat";

/** 409 from POST /api/health/events/preview (backend api/health.py
 *  SAME_DAY_REPEAT_SCOPE_DETAIL, hfu-10): a "second dose the same day" review
 *  leaves nobody out, so it is one whole set of at most 250 animals. */
const SAME_DAY_REPEAT_SCOPE_DETAIL =
  "A second dose the same day can be reviewed for at most 250 animals of a pen at once";

/** 409 from POST /api/health/events (backend api/health.py
 *  NEXT_DUE_SHORT_GAP_DETAIL, hfu-16): a vaccine or deworming next-due date
 *  closer to the dose than the programme's earliest booster ask, without
 *  next_due_short_acknowledged. The health page shows its confirmation box on
 *  it. */
export const NEXT_DUE_SHORT_GAP_DETAIL =
  "The next-due date is very close to the dose date; confirm that the vet set it";

/** 422 from POST /api/health/events (backend services/chronology.py
 *  require_animal_event_chronology, hfu-16): a health event dated before the
 *  animal's purchase date, without given_before_purchase. The tag is
 *  interpolated, so the sentence's shape is pinned; health-fu-04 captures it
 *  (match[1]). mapServerError names the animal (serverErrors.healthBeforePurchaseOther);
 *  the health page says to check the date or tick its seller's box
 *  (serverErrors.healthBeforePurchase) where that box is offered. */
export const HEALTH_BEFORE_PURCHASE_PATTERN =
  /^Health event cannot predate (.+)'s recorded purchase date$/;

/** 422 from POST /api/health/events (backend schemas/health.py
 *  GIVEN_BEFORE_PURCHASE_DATE_DETAIL, health-fu-04): given_before_purchase on
 *  an animal with no purchase date (born on the farm), or (quarantine-v2,
 *  R9 (1)) on a dose dated after its purchase date. */
export const GIVEN_BEFORE_PURCHASE_DATE_DETAIL =
  "given_before_purchase applies only to a bought animal's dose dated on or before its purchase date";

/** quarantine-v2 422s and 409s from POST /api/health/events and the round
 *  targets route (backend schemas/health.py and api/health.py), byte-pinned:
 *  'card seen' without the seller's box (R9 (3)); 'Not drinking: drench
 *  later' off a quarantine drench step, or on a goat its list no longer has
 *  (R10); a vaccine recorded on the quarantine pen while it holds a batch's
 *  goats (R11); a quarantine goat added to a herd vaccine round within a
 *  week of her quarantine drench (R11, reason QUARANTINE_ADDITION_NEAR_DRENCH). */
export const SELLER_CARD_SEEN_SCOPE_DETAIL = "seller_card_seen applies only to a dose given before purchase";
export const DRENCH_LATER_SCOPE_DETAIL =
  "drench_later_ids applies only to a deworming record linked to a quarantine drench step";
export const DRENCH_LATER_NOT_LISTED_DETAIL =
  "drench_later_ids may name only goats this quarantine drench step lists today";
export const QUARANTINE_PEN_VACCINE_DETAIL =
  "The quarantine pen's bought goats take their vaccines from their batch's quarantine steps: record the dose through the step, or one goat at a time";
export const QUARANTINE_ADDITION_NEAR_DRENCH_DETAIL =
  "A selected goat is in purchase-batch quarantine within 7 days of her quarantine drench (or her drench is still owed): her protocol gives this vaccine after it";

/** 400 from POST /api/breeding (backend api/breeding.py create_breeding,
 *  breeding-02): the service is dated on or after the day its buck left the
 *  herd (sold, culled or died). The tag and the ISO date are interpolated. */
export const SIRE_LEFT_HERD_PATTERN =
  /^(.+) left the herd on (\d{4}-\d{2}-\d{2}) — only services dated before that can be recorded$/;

/** 409 from POST /api/breeding/unrecorded-service (backend services/breeding.py
 *  record_unrecorded_service_pregnancy, breeding-fu-01): the named herd buck
 *  was sold, culled or dead on or before the estimated service date. The tag
 *  is interpolated. */
export const SIRE_NOT_IN_HERD_PATTERN = /^(.+) was not in the herd on the estimated service date$/;

/** 422 from POST /api/animals, POST /api/kidding and POST /api/purchases/new
 *  (backend services/animals.py TAG_RESERVED_DETAIL, ui-bug-05): a typed tag
 *  in a purchase batch's B12-01 shape, which the batches number their goats
 *  with. Fixed wording, so a byte-exact pin beats the generic VALIDATION_ERROR
 *  sentence. */
export const TAG_RESERVED_DETAIL = "Tags like B12-01 are reserved for purchase batches";

/** 422s from POST /api/purchases/new (backend services/purchases.py
 *  normalise_batch_ear_tags and create_purchase_batch, ui-bug-05): the batch's
 *  ear tags are the wrong number, or one is entered twice or already on the
 *  farm. The count and the tag are interpolated, so the shapes are pinned.
 *  animals-fu-02: the count sentence is read as "ear tag" or "ear tags", and
 *  a batch of one goat answers in the singular. */
export const EAR_TAG_COUNT_PATTERN = /^Enter exactly (\d+) ear tags?, one per goat — (\d+) given$/;
export const EAR_TAG_TWICE_PATTERN = /^Ear tag '(.+)' is entered twice$/;
export const EAR_TAG_TAKEN_PATTERN = /^Ear tag '(.+)' already exists on this farm$/;

/** 409s from POST /api/purchases/new (backend api/purchases.py
 *  EAR_TAG_RACE_DETAIL and GENERATED_TAG_RACE_DETAIL, animals-fu-02): a tag
 *  the batch was writing was won by a concurrent save, its ear tags or its
 *  generated B12-01 numbers. Both carry the LIFECYCLE_CONFLICT family code,
 *  whose "refresh and try again" would not say which. */
export const EAR_TAG_RACE_DETAIL = "One of these ear tags was just used on this farm — please retry.";
export const GENERATED_TAG_RACE_DETAIL =
  "A generated animal tag already exists on this farm — please retry.";

/** 422 from PATCH /api/animals/{id} (backend api/animals.py
 *  RETAIN_AS_SIRE_NEEDS_MALE_DETAIL, decision-7-extras): a female cannot be
 *  kept for breeding. */
export const RETAIN_AS_SIRE_NEEDS_MALE_DETAIL = "Only a male can be kept for breeding.";

/** 422 from POST /api/purchases/new (backend schemas/purchases.py
 *  SIRE_PURPOSE_NEEDS_MALES_DETAIL, decision-7-extras): a female batch bought
 *  as breeding bucks. The schema's validator sends it inside the validation
 *  list, which api-client folds into "The server rejected these values (Value
 *  error, …)", so the sentence is matched wherever it stands. */
export const SIRE_PURPOSE_NEEDS_MALES_DETAIL =
  "Only a batch of males can be bought as breeding bucks.";
export const SIRE_PURPOSE_NEEDS_MALES_PATTERN =
  /(?:^|Value error, )Only a batch of males can be bought as breeding bucks\./;

/** 409s for a dam that kidded in her purchase quarantine, before her batch's
 *  release (breeding-fu-02): POST /api/tasks/{id}/complete on her weaning duty
 *  (backend services/tasks.py WEANING_AWAITS_QUARANTINE_RELEASE_DETAIL) and
 *  POST /api/tasks/{id}/skip on it (api/tasks.py). Both carry the reason
 *  AWAITS_QUARANTINE_RELEASE, which comes first; the details are pinned for a
 *  path that drops it. */
export const WEANING_AWAITS_QUARANTINE_RELEASE_DETAIL =
  "The dam is waiting for her batch's quarantine release; complete the release first";
const SKIP_AWAITS_QUARANTINE_RELEASE_DETAIL =
  "This duty moves the dam and her kids on after their quarantine release; complete it once they are released";

/** 409s from POST /api/breeding/unrecorded-service and POST /api/kidding
 *  (backend services/breeding.py record_unrecorded_service_pregnancy and
 *  services/kidding.py record_kidding, breeding-01): a doe in the quarantine
 *  pen with no purchase-batch release pending (a home-bred doe isolated
 *  there) is moved out before a pregnancy or a kidding is recorded for her.
 *  The tag is interpolated, so the shape is pinned (breeding-fu-02). */
export const QUARANTINE_NO_RELEASE_PATTERN =
  /^(.+) is in quarantine with no purchase-batch release pending — move her out of quarantine (?:first, then record the pregnancy|before recording the kidding)$/;

/** The refusals of the owner's role-change notice on the Team page (ui-bug-01):
 *  POST /api/team/role-changes/{notice_id}/dismiss answers 404 for a notice
 *  that is not this farm's open one, 409 (LIFECYCLE_CONFLICT) for one already
 *  answered or no longer applying, and 403 to anyone but the farm owner
 *  (backend api/team.py ROLE_CHANGE_NOTICE_NOT_FOUND,
 *  ROLE_CHANGE_NOTICE_SETTLED and ROLE_CHANGE_OWNER_ONLY_REASON). */
export const ROLE_CHANGE_NOTICE_NOT_FOUND_DETAIL = "Role-change notice not found.";
export const ROLE_CHANGE_NOTICE_SETTLED_DETAIL =
  "This role-change notice was already answered or no longer applies.";
export const ROLE_CHANGE_OWNER_ONLY_DETAIL = "Only the farm owner can answer role-change notices.";

/** 400s from POST /api/team/workers/{membership_id}/reset-pin (backend
 *  api/team.py PIN_RESET_INACTIVE_REASON and PIN_RESET_OWNER_REASON,
 *  security-01): a tablet PIN is set only on an active member who is not the
 *  farm owner. The Team page offers the PIN button only to such rows, so the
 *  owner meets these after a deactivation in another tab or by a manager. */
export const PIN_RESET_INACTIVE_DETAIL = "Reactivate this membership before setting a tablet PIN.";
export const PIN_RESET_OWNER_DETAIL = "Farm owners cannot sign in with a tablet PIN.";

/** 400 from POST /api/auth/change-password, DELETE /api/auth/account and
 *  POST /api/auth/farms/{id}/transfer-ownership (backend api/auth.py
 *  SECOND_FACTOR_REQUIRED_DETAIL, security-04): the account's two-factor is on
 *  and no code came. It carries the reason SECOND_FACTOR_REQUIRED, which comes
 *  first; the detail is pinned for a path that drops it. */
export const SECOND_FACTOR_REQUIRED_DETAIL = "Enter the code from your authenticator app.";

/** 400 from the TOTP routes and the three step-up routes above (backend
 *  api/auth.py TOTP_CODE_INVALID_DETAIL): a wrong, already used or malformed
 *  authenticator or recovery code. */
const TOTP_CODE_INVALID_DETAIL = "That code is not valid right now.";

/** 429 from POST /api/auth/totp/confirm and /totp/recovery/regenerate (backend
 *  api/auth.py TOTP_ACTIVATION_LIMITED_DETAIL, security-05): the account turned
 *  two-factor on or made new recovery codes three times within the hour. The
 *  wait is up to an hour (Retry-After 3600), so the generic "wait a few
 *  minutes" 429 sentence would send the owner back too soon. */
export const TOTP_ACTIVATION_LIMITED_DETAIL =
  "Two-factor was switched on or given new recovery codes too often. Try again in an hour.";

/** Whether a refusal asks for the second factor (security-04): the account and
 *  ownership-transfer dialogs then show their code field, even when the
 *  signed-in user's two-factor state was stale. */
export function isSecondFactorRequiredRefusal(
  detail: string,
  status: number | undefined,
  context?: ServerErrorContext,
): boolean {
  return (
    status === 400 &&
    (context?.reason === "SECOND_FACTOR_REQUIRED" || detail === SECOND_FACTOR_REQUIRED_DETAIL)
  );
}

/** 422 from POST /api/health/rounds/{id}/start (backend services/health_rounds.py
 *  ROUND_HAS_NO_MEMBERS_DETAIL): nobody the round's rule admits is on the farm. */
const ROUND_HAS_NO_MEMBERS_DETAIL =
  "No active animal outside batch quarantine can join this round; batch quarantine animals follow their quarantine protocol, and kids below a course programme's first-dose age follow the young-stock course";

// Backend error code → catalog key. Codes come from the backend's ERROR_CODES_BY_STATUS
// (401/403/422/429) and the RFC 9457-style 409 conflict families, all stable across
// detail-wording changes.
const CODES: Record<string, Parameters<TFn>[0]> = {
  UNAUTHENTICATED: "serverErrors.sessionExpired",
  PERMISSION_DENIED: "serverErrors.permissionDenied",
  VALIDATION_ERROR: "serverErrors.validationRejected",
  RATE_LIMITED: "serverErrors.tooManyAttempts",
  // 409 conflict families: one status, several failure classes — the backend
  // now attaches the family code so clients never parse English prose.
  LIFECYCLE_CONFLICT: "serverErrors.lifecycleConflict",
  STANDING_QUOTA_CONFLICT: "serverErrors.quotaExceeded",
  STALE_STATE_CONFLICT: "serverErrors.staleState",
};

// English detail (byte-exact) → catalog key.
const PHRASES: Record<string, Parameters<TFn>[0]> = {
  "Invalid PIN.": "serverErrors.invalidPin",
  // herd-round-deferrals-and-spacing: the one deferral rule's refusals
  // (backend schemas/health.py, byte-pinned).
  "vaccine_deferral_given_ids names a goat this record does not dose":
    "serverErrors.vaccineDeferralGivenNotTarget",
  "A fever is a rectal temperature of 40.0 °C or more: record the temperature you took, or leave the fever sign off":
    "serverErrors.fitnessFeverTemperature",
  "A temperature of 40.0 °C or more is a fever: tick the fever sign":
    "serverErrors.fitnessTemperatureIsFever",
  "Only the farm owner can leave a goat out as 'No dose owed'":
    "serverErrors.exclusionNoDoseOwedOwner",
  "Only a vaccination round takes 'Not eligible' or 'No dose owed'; leave a goat out of a worm check with a reason":
    "serverErrors.exclusionKindVaccineOnly",
  "An owed-doses round lists only the goats it was issued for; add nobody to it":
    "serverErrors.owedRoundAddition",
  "Only the farm owner, or whoever recorded this mark on the same farm day, can void it":
    "serverErrors.fitnessMarkVoidForbidden",
  "This fitness mark is already voided": "serverErrors.fitnessMarkAlreadyVoided",
  // medicine-register: the product list and the record route's details.
  "An active medicine with this name is already on the farm's list": "serverErrors.medicineDuplicate",
  "dosed_on must be after the record's date and at most 30 days after it":
    "serverErrors.dosedOnRange",
  "omitted_products must name animals and medicines of this record, and leave each animal at least one medicine (leave an animal that got none out of the record)":
    "serverErrors.omission",
  "prohibited_already_given applies only to a record naming a drug banned for food animals":
    "serverErrors.prohibitedFlag",
  // medicine-register repair (round 1): what a programme record must give,
  // the omissions it allows and what a vaccination counts for.
  "omitted_products does not apply to a vaccine record: record each vaccine on its own record, leaving out the animals that did not get it":
    "serverErrors.omissionVaccine",
  "omitted_products must leave each animal a medicine that gives the record's programme (a dewormer on a deworming record, a coccidiostat on the anti-coccidial drench)":
    "serverErrors.omissionProgramme",
  "A deworming record must give a dewormer, and none of the medicines it names is one: record any other medicine as a treatment or a vitamin":
    "serverErrors.programmeDewormer",
  "A seller's dose recorded as deworming must be a dewormer: record any other medicine on the seller's card as a treatment dated the purchase day":
    "serverErrors.programmeSellerDose",
  "The anti-coccidial drench must give a coccidiostat, and none of the medicines it names is one: record any other medicine as a treatment with no programme":
    "serverErrors.programmeCoccidiostat",
  "no_medicine_given does not apply to a treatment filed under a programme or to a coccidiosis treatment: name the medicine, or leave it unnamed":
    "serverErrors.noMedicineProgramme",
  "no_medicine_given applies only to a treatment that names no medicine and no withdrawal":
    "serverErrors.noMedicine",
  "A vaccine record cannot be a dose of a treatment programme (the anti-coccidial drench): record the medicine as a treatment":
    "serverErrors.vaccineTreatmentProgramme",
  "The vaccines chosen are not registered for every programme this record counts for: choose the vaccine for that disease, or correct the disease target":
    "serverErrors.vaccineProgrammeMismatch",
  // medicine-register repair (round 5): a bolus's, tablet's or powder's
  // label states no strength in mg per ml (services/medicines
  // SOLID_STRENGTH_DETAIL).
  "A bolus, tablet, capsule, powder, granules or paste has no strength in mg per ml: leave the strength empty (each goat's dose then shows in mg)":
    "serverErrors.solidStrength",
  "This duty is not assigned to you": "serverErrors.notAssigned",
  "Task is not pending": "serverErrors.taskNotPending",
  "Use the linked form to complete this duty": "serverErrors.useLinkedForm",
  "This duty is not due yet": "serverErrors.notDueYet",
  // 409 from a herd round's start, exclusion or linked record before its due date.
  "This linked health duty is not due yet": "serverErrors.notDueYet",
  "Current password is incorrect.": "serverErrors.currentPasswordIncorrect",
  // security-04: the second factor of a password change, an account deletion
  // or a farm transfer; also the TOTP dialogs' wrong-code answer, which the
  // login form already words the same way.
  [SECOND_FACTOR_REQUIRED_DETAIL]: "serverErrors.stepUpCodeRequired",
  [TOTP_CODE_INVALID_DETAIL]: "login.totpCodeInvalid",
  // security-05: the hourly limit on recovery-code mints (two-factor switched
  // on, or new recovery codes made).
  [TOTP_ACTIVATION_LIMITED_DETAIL]: "serverErrors.totpActivationLimited",
  "Idempotency-Key was already used with a different request":
    "serverErrors.idempotencyConflict",
  // Wrong-lifecycle answer the kidding router has answered with 409 since the A3
  // convention; the byte-exact detail has no tag interpolation, so a pinned phrase
  // covers it.
  "Kidding requires a confirmed pregnancy": "serverErrors.kiddingNeedsPregnancy",
  // 422 from POST /api/feeding/dispense (services/feeding.py
  // ACIDIFIER_FOR_DOES_DETAIL): an ammonium-chloride ration for a doe bucket
  // without the acknowledgement. Fixed wording, so a byte-exact pin beats the
  // generic VALIDATION_ERROR sentence and the Telugu crew reads why.
  [ACIDIFIER_FOR_DOES_DETAIL]: "serverErrors.acidifierForDoes",
  // hfu-04: the round panel's own sentences, in the worker's language.
  [QUARANTINE_ROUND_ADDITION_DETAIL]: "serverErrors.quarantineRoundAddition",
  [ROUND_HAS_NO_MEMBERS_DETAIL]: "health.round.nothingToStart",
  // hfu-17: the empty record that closes a batch duty every animal already
  // had carries no cost or suspected disease.
  [NOTHING_LEFT_TO_RECORD_DETAIL]: "serverErrors.nothingLeftToRecord",
  // health-06: a combined ET + Tetanus duty's dose needs both vaccines named
  // or ticked; the worker reads how, in their language.
  [COMBINED_TARGET_UNREADABLE_DETAIL]: "serverErrors.combinedTargetUnreadable",
  // quarantine-v2 (H06-PARTIAL): a one-vaccine ET + TT record with a product
  // that gives the other vaccine too (the combined vial).
  [SCHEDULE_COMPONENTS_PRODUCT_DETAIL]: "serverErrors.oneVaccineProduct",
  // ui-bug-03: beats the generic PERMISSION_DENIED sentence, so the worker
  // reads why the priced delivery was refused (nothing was added; it can be
  // sent again without the price).
  [FEED_PRICE_NEEDS_FINANCE_DETAIL]: "serverErrors.feedPriceNeedsFinance",
  // ui-bug-04: why an Undo or Correct was refused, in the worker's language.
  [FEEDING_VOID_NOT_ALLOWED_DETAIL]: "serverErrors.feedingVoidNotAllowed",
  [FEEDING_ALREADY_VOIDED_DETAIL]: "serverErrors.feedingAlreadyCancelled",
  // hfu-09: why a health-record void was refused, in the worker's language.
  [WITHDRAWAL_VOID_ACK_DETAIL]: "serverErrors.withdrawalVoidAck",
  [HEALTH_ALREADY_VOIDED_DETAIL]: "serverErrors.healthAlreadyVoided",
  [HEALTH_VOID_OWNER_ONLY_DETAIL]: "serverErrors.healthVoidOwnerOnly",
  // duties-fu-01: a bare Done on the weighing round says what to record
  // first, rather than the generic lifecycle sentence.
  [WEIGHING_NEEDS_WEIGHTS_DETAIL]: "serverErrors.weighingNeedsWeights",
  // duties-03: a new duty reaches someone who can close it.
  [ASSIGNMENT_REQUIRED_DETAIL]: "tasks.form.assignmentRequired",
  [CANNOT_COMPLETE_DETAIL]: "tasks.form.cannotComplete",
  // hfu-10: a pen above 250 is recorded in sets tracked by the product, so
  // the way forward is to name it, not "a limit for this farm is full".
  [BULK_BUCKET_SCOPE_CAP_DETAIL]: "health.validation.productForPenSets",
  [SAME_DAY_REPEAT_DETAIL]: "serverErrors.sameDayRepeat",
  [SAME_DAY_REPEAT_SCOPE_DETAIL]: "health.validation.repeatPenTooLarge",
  // health-fu-02: the set's animals had this medicine in the last 7 days.
  [RECENT_DOSE_DETAIL]: "serverErrors.recentDose",
  // hfu-16: the health form's next-due confirmation.
  [NEXT_DUE_SHORT_GAP_DETAIL]: "serverErrors.nextDueShortGap",
  // health-fu-04: the seller's box on a farm-born animal or a farm dose.
  [GIVEN_BEFORE_PURCHASE_DATE_DETAIL]: "serverErrors.beforePurchaseNotBought",
  // quarantine-v2: the seller's card, the drench-later ticks, the quarantine
  // pen's vaccines and a quarantine goat's round addition near her drench.
  [SELLER_CARD_SEEN_SCOPE_DETAIL]: "serverErrors.sellerCardScope",
  [DRENCH_LATER_SCOPE_DETAIL]: "serverErrors.drenchLaterScope",
  [DRENCH_LATER_NOT_LISTED_DETAIL]: "serverErrors.drenchLaterNotListed",
  [QUARANTINE_PEN_VACCINE_DETAIL]: "serverErrors.quarantinePenVaccine",
  [QUARANTINE_ADDITION_NEAR_DRENCH_DETAIL]: "serverErrors.quarantineAdditionNearDrench",
  // ui-bug-05: a typed tag in the batches' B12-01 shape, on the add-animal,
  // kidding and batch forms.
  [TAG_RESERVED_DETAIL]: "serverErrors.tagReserved",
  // animals-fu-02: a batch's tag won by a concurrent save.
  [EAR_TAG_RACE_DETAIL]: "serverErrors.earTagRace",
  [GENERATED_TAG_RACE_DETAIL]: "serverErrors.generatedTagRace",
  // decision-7-extras: only a male (or a batch of males) is kept for breeding.
  [RETAIN_AS_SIRE_NEEDS_MALE_DETAIL]: "serverErrors.retainAsSireMale",
  [SIRE_PURPOSE_NEEDS_MALES_DETAIL]: "serverErrors.sirePurposeMale",
  // ui-bug-01: the Team-page notice's refusals, in the owner's language.
  [ROLE_CHANGE_NOTICE_NOT_FOUND_DETAIL]: "serverErrors.roleChangeNoticeClosed",
  [ROLE_CHANGE_NOTICE_SETTLED_DETAIL]: "serverErrors.roleChangeNoticeClosed",
  [ROLE_CHANGE_OWNER_ONLY_DETAIL]: "serverErrors.roleChangeOwnerOnly",
  // security-01: the PIN dialog's refusals, in the owner's language.
  [PIN_RESET_INACTIVE_DETAIL]: "serverErrors.pinMembershipInactive",
  [PIN_RESET_OWNER_DETAIL]: "serverErrors.pinFarmOwner",
  // breeding-fu-02: the dam's weaning, or its skip, before her batch's release.
  [WEANING_AWAITS_QUARANTINE_RELEASE_DETAIL]: "serverErrors.awaitsQuarantineRelease",
  [SKIP_AWAITS_QUARANTINE_RELEASE_DETAIL]: "serverErrors.awaitsQuarantineRelease",
};

// Pinned sentence shapes that interpolate a value (an animal's tag), checked
// right after the byte-exact phrases and before the family code: they are as
// specific, and a 422 would otherwise read as the generic validation sentence.
const PATTERN_PHRASES: ReadonlyArray<{
  test: RegExp;
  key: Parameters<TFn>[0];
  /** The key for this match, when it depends on it (a count of one). */
  keyFor?: (match: RegExpExecArray) => Parameters<TFn>[0];
  /** Catalog values taken from the match (the tag, a date). */
  vars?: (match: RegExpExecArray) => Record<string, string>;
}> = [
  // hfu-16: a date before the animal's purchase. health-fu-04: named by its
  // tag, for a surface with no seller's box (the health page answers with
  // serverErrors.healthBeforePurchase where the box is offered).
  {
    test: HEALTH_BEFORE_PURCHASE_PATTERN,
    key: "serverErrors.healthBeforePurchaseOther",
    vars: (match) => ({ tag: match[1] }),
  },
  // breeding-02: the buck had left the herd by the service date.
  {
    test: SIRE_LEFT_HERD_PATTERN,
    key: "serverErrors.sireLeftHerd",
    vars: (match) => ({ tag: match[1], date: formatDate(match[2]) }),
  },
  // breeding-fu-01: the herd buck named for a pregnancy from an estimated
  // service date was not in the herd on that date.
  {
    test: SIRE_NOT_IN_HERD_PATTERN,
    key: "serverErrors.sireNotInHerd",
    vars: (match) => ({ tag: match[1] }),
  },
  // ui-bug-05: a batch's ear tags, refused with the count or the tag named.
  {
    test: EAR_TAG_COUNT_PATTERN,
    key: "purchases.earTags.countMismatch",
    // animals-fu-02: one goat reads "1 ear tag".
    keyFor: (match) =>
      Number(match[1]) === 1 ? "purchases.earTags.countMismatch_one" : "purchases.earTags.countMismatch",
    vars: (match) => ({ count: match[1], got: match[2] }),
  },
  {
    test: EAR_TAG_TWICE_PATTERN,
    key: "purchases.earTags.duplicate",
    vars: (match) => ({ tag: match[1] }),
  },
  {
    test: EAR_TAG_TAKEN_PATTERN,
    key: "purchases.earTags.taken",
    vars: (match) => ({ tag: match[1] }),
  },
  // decision-7-extras: the batch form's purpose, refused for a female batch.
  { test: SIRE_PURPOSE_NEEDS_MALES_PATTERN, key: "serverErrors.sirePurposeMale" },
  // breeding-fu-02: a doe in the quarantine pen with no release coming.
  {
    test: QUARANTINE_NO_RELEASE_PATTERN,
    key: "serverErrors.quarantineNoRelease",
    vars: (match) => ({ tag: match[1] }),
  },
  // health-fu-03: the ET-repeat refusal without its reason (the reason's
  // sentence comes first); the animals and their ISO dates as sent.
  {
    test: ET_REPEAT_PATTERN,
    key: "serverErrors.etRepeatMany",
    vars: (match) => ({ animals: match[1] }),
  },
];

// Status-shaped rules where the exact string is less stable than the shape.
// The backend code (checked first) covers every coded response; these catch
// code-less responses (proxies, older deploys) with matching text. Since the
// A3 convention every wrong-lifecycle answer is a 409 carrying the
// LIFECYCLE_CONFLICT family code, so its specific causes travel as reasons
// (frontend-02) rather than as rules here: an unmapped specific 409 with no
// code still passes through.
const STATUS_RULES: Array<{
  status: number;
  test: RegExp;
  key: Parameters<TFn>[0];
}> = [
  { status: 401, test: /session|token|sign in|Invalid or expired/i, key: "serverErrors.sessionExpired" },
  { status: 403, test: /owner|role|permission|not allow/i, key: "serverErrors.permissionDenied" },
  // Terminal-status replays interpolate the animal's tag, so a byte-exact
  // phrase cannot pin them: "D-123 is already sold." — match the shape.
  { status: 409, test: /is already (sold|dead|culled)/i, key: "serverErrors.alreadyTerminal" },
  { status: 429, test: /.*/, key: "serverErrors.tooManyAttempts" },
];

/** The specific answer: the reason, then the pinned phrases and shapes. */
function specificServerError(
  t: TFn,
  detail: string,
  context: ServerErrorContext | undefined,
): string | null {
  if (context?.reason) {
    const sentence = reasonSentence(t, context);
    if (sentence !== null) return sentence;
  }
  const exact = PHRASES[detail];
  if (exact !== undefined) return t(exact);
  for (const pattern of PATTERN_PHRASES) {
    const match = pattern.test.exec(detail);
    if (match) {
      const key = pattern.keyFor ? pattern.keyFor(match) : pattern.key;
      return pattern.vars ? t(key, pattern.vars(match)) : t(key);
    }
  }
  return null;
}

/** The family answer: the code's sentence, then the status-shaped rules.
 *  `lifecycleFamily: false` leaves out the LIFECYCLE_CONFLICT sentence
 *  ("refresh and try again"), which no worker can act on. */
function familyServerError(
  t: TFn,
  detail: string,
  status: number | undefined,
  code: string | null | undefined,
  lifecycleFamily = true,
): string | null {
  if (code !== undefined && code !== null && (lifecycleFamily || code !== "LIFECYCLE_CONFLICT")) {
    const byCode = CODES[code];
    if (byCode !== undefined) return t(byCode);
  }
  if (status !== undefined) {
    for (const rule of STATUS_RULES) {
      if (rule.status === status && rule.test.test(detail)) return t(rule.key);
    }
  }
  return null;
}

/** Translate one backend error into the active language, or pass it through.
 * Resolution order: the refusal's reason (frontend-02: a cause the server
 * named, with its parameters), then byte-pinned PHRASES (a specific,
 * actionable sentence like "Task is not pending" always beats its family
 * generic), then the pinned sentence shapes (PATTERN_PHRASES), then the
 * machine-readable code (family generic — stable across wording), then
 * status-shaped rules, then passthrough of the specific detail.
 *
 * Pass the ApiError itself as `context` (it carries `reason` and `params`),
 * or an object adding the page's `recipeLabel`. */
export function mapServerError(
  t: TFn,
  detail: string,
  status?: number,
  code?: string | null,
  context?: ServerErrorContext,
): string {
  return (
    specificServerError(t, detail, context) ?? familyServerError(t, detail, status, code) ?? detail
  );
}

/** The worker tablet's version (frontend-02, UI-025): the same specific
 * answers, but a refusal the board has no sentence for — an unknown detail,
 * or only the lifecycle family's "refresh and try again" — becomes the
 * localized "Not saved — tell the manager (E409)". The Telugu-first board
 * never shows the server's English; the raw detail stays on the review
 * receipt for the manager. */
export function mapWorkerServerError(
  t: TFn,
  detail: string,
  status: number,
  code?: string | null,
  context?: ServerErrorContext,
): string {
  return (
    specificServerError(t, detail, context) ??
    familyServerError(t, detail, status, code, false) ??
    t("worker.unknownError", { code: `E${status}` })
  );
}
