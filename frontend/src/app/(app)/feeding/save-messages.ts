/**
 * What the feeding page says when a dispensing save does not go through
 * (feeding-fu-04): the one place that turns (new entry | correction) x
 * failure x surface (the dialog still open, or gone) into words.
 *
 * Three rules hold for a CORRECTION (cancel an entry and record what was
 * really fed instead, in one request):
 * 1. It never sends the reader to record. Until the correction saves, the
 *    entry being corrected is still recorded; a new entry beside it counts
 *    its feed twice and debits the stock twice. Its words come only from
 *    feeding.correct.* keys: the correction builders get `tc`, typed to
 *    CorrectionKey, never the page's `t`, so tsc refuses any other key. The
 *    server's own sentence reaches a correction only through reasonSlot,
 *    which drops one written for a new entry.
 * 2. An unknown outcome is never called unchanged. Only a definite refusal
 *    (400, 403, 422, 409 STANDING_QUOTA, 429 TOO_MANY_SAVES) or nothing sent
 *    reads "still recorded as it was"; no answer, 401, 404, 408, 425, any
 *    other 429, 5xx and 409 STALE_STATE read "may not have been saved".
 * 3. "Already cancelled" never claims the correction failed: the reader's
 *    own earlier correction, whose answer was lost, may be what cancelled it.
 *
 * A NEW entry keeps the base wording: the server's sentence, scoped to its
 * dispense; only its over-plan and farm-changed messages are its own.
 *
 * Pure: no React. Colocated with the page (like health/task-prefill.ts).
 */

import type { FeedingRecordOut } from "@/api/generated/models";
import { ApiError } from "@/lib/api-client";
import { formatDate } from "@/lib/format";
import type { MessageKey, TFn } from "@/lib/i18n";
import type { Language } from "@/lib/i18n/config";
import { formatPersistedKg, MIN_PERSISTED_KG } from "@/lib/persisted-numbers";
import {
  ACIDIFIER_FOR_DOES_DETAIL,
  FEEDING_ALREADY_VOIDED_DETAIL,
} from "@/lib/server-error-phrases";

/** What the save was: a new entry (Record dispensing), or a correction of
 *  `entry` (Correct: cancel it and record the replacement). */
export type SaveAction = { kind: "new" } | { kind: "correction"; entry: FeedingRecordOut };

/** Why nothing (or nothing known) was saved. `server` is the API's sentence
 *  in the reader's language (mapServerError); `sentence` the shortage's. */
export type SaveFailure =
  | { type: "overPlan"; key: string; plan: number; qty: number }
  | { type: "farmChanged" }
  | { type: "acidifier"; server: string }
  | { type: "shortage"; sentence: string }
  | { type: "alreadyCancelled"; server: string }
  | { type: "refused"; server: string }
  | { type: "unknown"; server: string };

export type SaveFailureType = SaveFailure["type"];

/** Where the message is shown: in the still-open dialog, or (dialog closed,
 *  page left) as a toast. */
export type Surface = "dialog" | "gone";

/** The only keys a correction's words may come from. */
export type CorrectionKey = Extract<MessageKey, `feeding.correct.${string}`>;

/** A translator limited to correction keys. */
export type CorrectionT = (key: CorrectionKey, vars?: Record<string, string | number>) => string;

/** The words, whether the toast carries the save's scope (an unscoped one
 *  survives a success elsewhere), and whether the farm's data is fetched
 *  again (the outcome is unknown, or the entry changed elsewhere). */
export type SaveMessage = { text: string; scoped: boolean; refetch: boolean };

export type MessageContext = {
  t: TFn;
  /** feeding.entry.summary of the typed entry (new entries). */
  typed: string;
  /** entryLabel of the entry being corrected; null for a new entry. */
  corrected: string | null;
  /** The pen's label (enumLabel). */
  bucket: string;
  /** common.somethingWentWrong. */
  fallback: string;
};

/** 409 code of a request refused because a standing capacity is full: it is
 *  checked before the change runs (backend app/schemas/common.py
 *  standing_quota). The idempotency store answered with it before
 *  platform-01; it now answers TOO_MANY_SAVES below. */
const STANDING_QUOTA_CONFLICT = "STANDING_QUOTA_CONFLICT";

/** 429 reason of a fresh keyed save refused by the account's write limit
 *  (backend app/schemas/common.py TOO_MANY_SAVES_REASON, platform-01). The
 *  refusal comes before the change runs and discards its claim, and a
 *  replay of a save that committed is never limited, so this request did
 *  not save. Any other 429 (an edge throttle may answer the replay of a
 *  committed send) stays unknown. */
const TOO_MANY_SAVES = "TOO_MANY_SAVES";

/** The ammonium-chloride refusal (422 ACIDIFIER_FOR_DOES_DETAIL): a doe pen
 *  given an acidifier ration without the acknowledgement. */
export function isAcidifierRefusal(err: unknown): boolean {
  return err instanceof ApiError && err.status === 422 && err.detail === ACIDIFIER_FOR_DOES_DETAIL;
}

/**
 * The outcome of a failed request, from the API's idempotency semantics
 * (api/feeding.py void_record and /dispense run inside execute_idempotent,
 * where an exception rolls the claim back; lib/idempotent-request replays
 * once after a network error and keeps a retry key for 2 minutes):
 * - a definite refusal of this request: 400 (FEED_SHORTAGE has its own
 *   type), 403, 422 (the acidifier 422 has its own type), 409
 *   STANDING_QUOTA_CONFLICT, 429 with the TOO_MANY_SAVES reason;
 * - 409 with the already-cancelled detail: the entry was cancelled before
 *   this request, maybe by the reader's own earlier correction;
 * - everything else is unknown: no answer, 401 (it may answer the replay of
 *   a committed send), 404, 408, 425, any other 429, 5xx, and any other 409
 *   (STALE_STATE: a reused key, an incomplete or older stored result).
 */
export function classifySaveError(
  err: unknown,
  server: string,
  shortage: string | null,
): SaveFailure {
  if (!(err instanceof ApiError)) return { type: "unknown", server };
  if (isAcidifierRefusal(err)) return { type: "acidifier", server };
  if (shortage !== null) return { type: "shortage", sentence: shortage };
  if (err.status === 409) {
    if (err.detail === FEEDING_ALREADY_VOIDED_DETAIL) return { type: "alreadyCancelled", server };
    if (err.code === STANDING_QUOTA_CONFLICT) return { type: "refused", server };
    return { type: "unknown", server };
  }
  if (err.status === 400 || err.status === 403 || err.status === 422) {
    return { type: "refused", server };
  }
  if (err.status === 429 && err.reason === TOO_MANY_SAVES) return { type: "refused", server };
  return { type: "unknown", server };
}

/** feeding.entry.summary's variables. */
export type EntryVars = { qty: string; mix: string; pen: string; shift: string };

/** How a correction names its entry: the summary, and its date when it is
 *  not today's (the same text as the history Correct button's name after
 *  "Correct: "). */
export function entryLabel(
  vars: EntryVars,
  date: string,
  today: string,
  t: TFn,
  language: Language,
): string {
  const summary = t("feeding.entry.summary", vars);
  return date === today ? summary : `${summary}, ${formatDate(date, language)}`;
}

/** Words that send the reader to record a (new) entry, in each language. A
 *  correction's message must match neither: server passthrough is English
 *  even on a Telugu page, so both are tested. */
export const NEW_ENTRY_INSTRUCTION: Readonly<Record<Language, RegExp>> = {
  en: /\b(?:record|enter|add|log)(?: it| this(?: feed)?| them)? (?:again|anyway)\b|\brecord (?:it|this|that|them|the|again)\b|\brecord \d|\brecord \{qty\}|\bkg more\b|\bnot recorded\b|\byes, record\b|\brecord dispensing\b/i,
  te: /నమోదు చేయ(?:ండి|ాలా|ాలంటే|ి)|నమోదు చేసి(?!న)|నమోదు కాలేదు|మళ్[లళ]ీ నమోదు|ఇంకా\s*[\d{]/u,
};

export function readsAsNewEntry(text: string): boolean {
  return NEW_ENTRY_INSTRUCTION.en.test(text) || NEW_ENTRY_INSTRUCTION.te.test(text);
}

/** `text` ending in a full stop, so the next sentence reads apart from it
 *  ("Something went wrong" carries none). */
export function asSentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?…]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/** The {reason} of a correction's refusal: the server's sentence, unless it
 *  is empty or written for a new entry (it would tell the reader to record),
 *  then the fallback. */
export function reasonSlot(server: string, fallback: string): string {
  const trimmed = server.trim();
  if (trimmed === "" || readsAsNewEntry(trimmed)) return asSentence(fallback);
  return asSentence(trimmed);
}

/** What the plan has left is at most the smallest stored amount: the
 *  shift's plan is recorded in full. One predicate for every Done form. */
function planDone(plan: number): boolean {
  return plan <= MIN_PERSISTED_KG;
}

type Builders<C> = {
  [T in SaveFailureType]: (
    failure: Extract<SaveFailure, { type: T }>,
    surface: Surface,
    c: C,
  ) => SaveMessage;
};

const scoped = (text: string): SaveMessage => ({ text, scoped: true, refetch: false });

/** A new entry: base wording (the server's sentence, the shortage's),
 *  scoped to its dispense, except the over-plan and farm-changed toasts. */
const NEW_ENTRY_MESSAGES: Builders<MessageContext> = {
  overPlan: (f, _surface, { t }) => {
    const qty = formatPersistedKg(f.qty);
    return scoped(
      planDone(f.plan)
        ? t("feeding.overPlan.notRecordedDone", { qty })
        : t("feeding.overPlan.notRecorded", { plan: formatPersistedKg(f.plan), qty }),
    );
  },
  farmChanged: (_f, _surface, { t, typed }) => ({
    text: t("feeding.dispense.notRecordedFarmChanged", { entry: typed }),
    scoped: false,
    refetch: false,
  }),
  acidifier: (f) => scoped(f.server),
  shortage: (f) => scoped(f.sentence),
  alreadyCancelled: (f) => scoped(f.server),
  refused: (f) => scoped(f.server),
  unknown: (f) => scoped(f.server),
};

type CorrectionContext = {
  tc: CorrectionT;
  entry: string;
  bucket: string;
  reason: (server: string) => string;
};

/** A correction: only feeding.correct.* (rule 1), its state told truthfully
 *  (rules 2 and 3), its next step by surface. */
const CORRECTION_MESSAGES: Builders<CorrectionContext> = {
  overPlan: (f, _surface, { tc, entry }) => {
    const qty = formatPersistedKg(f.qty);
    return scoped(
      planDone(f.plan)
        ? tc("feeding.correct.notSavedOverPlanDone", { entry, qty })
        : tc("feeding.correct.notSavedOverPlan", { entry, plan: formatPersistedKg(f.plan), qty }),
    );
  },
  farmChanged: (_f, _surface, { tc, entry }) => ({
    text: tc("feeding.correct.notSavedFarmChanged", { entry }),
    scoped: false,
    refetch: false,
  }),
  acidifier: (_f, surface, { tc, entry, bucket }) =>
    scoped(
      tc(
        surface === "dialog"
          ? "feeding.correct.notSavedAcidifierInDialog"
          : "feeding.correct.notSavedAcidifier",
        { entry, bucket },
      ),
    ),
  shortage: (f, surface, { tc, entry, reason }) =>
    scoped(
      tc(
        surface === "dialog"
          ? "feeding.correct.notSavedRefusedInDialog"
          : "feeding.correct.notSavedRefused",
        { entry, reason: reason(f.sentence) },
      ),
    ),
  refused: (f, surface, { tc, entry, reason }) =>
    scoped(
      tc(
        surface === "dialog"
          ? "feeding.correct.notSavedRefusedInDialog"
          : "feeding.correct.notSavedRefused",
        { entry, reason: reason(f.server) },
      ),
    ),
  alreadyCancelled: (_f, _surface, { tc, entry }) => ({
    text: tc("feeding.correct.alreadyCancelled", { entry }),
    scoped: true,
    refetch: true,
  }),
  unknown: (_f, surface, { tc, entry }) => ({
    text: tc(
      surface === "dialog" ? "feeding.correct.maybeNotSavedInDialog" : "feeding.correct.maybeNotSaved",
      { entry },
    ),
    scoped: true,
    refetch: true,
  }),
};

/** `t` narrowed to the correction keys. */
function correctionT(t: TFn): CorrectionT {
  return (key, vars) => t(key, vars);
}

function build<C>(builders: Builders<C>, failure: SaveFailure, surface: Surface, c: C): SaveMessage {
  // The mapped type pairs each builder with its own failure type.
  const builder = builders[failure.type] as (f: SaveFailure, s: Surface, c: C) => SaveMessage;
  return builder(failure, surface, c);
}

/** The message for a save that did not go through. */
export function saveFailureMessage(
  action: SaveAction,
  failure: SaveFailure,
  surface: Surface,
  ctx: MessageContext,
): SaveMessage {
  if (action.kind === "new") return build(NEW_ENTRY_MESSAGES, failure, surface, ctx);
  return build(CORRECTION_MESSAGES, failure, surface, {
    tc: correctionT(ctx.t),
    entry: ctx.corrected ?? ctx.typed,
    bucket: ctx.bucket,
    reason: (server: string) => reasonSlot(server, ctx.fallback),
  });
}

export type OverPlanQuestionText = { text: string; yes: string; change: string };

function correctionQuestion(tc: CorrectionT, plan: number, qty: string): { text: string; yes: string } {
  return {
    text: planDone(plan)
      ? tc("feeding.correct.overPlanConfirmDone", { qty })
      : tc("feeding.correct.overPlanConfirm", { plan: formatPersistedKg(plan), qty }),
    yes: tc("feeding.correct.overPlanYes", { qty }),
  };
}

/** The over-plan question in the open dialog, its Yes and its way back. A
 *  correction is asked to correct the entry to the amount, with {plan}
 *  leaving that entry out; never "Record" or "kg more". */
export function overPlanQuestion(
  action: SaveAction,
  plan: number,
  qty: number,
  t: TFn,
): OverPlanQuestionText {
  const kg = formatPersistedKg(qty);
  const asked =
    action.kind === "correction"
      ? correctionQuestion(correctionT(t), plan, kg)
      : {
          text: planDone(plan)
            ? t("feeding.overPlan.confirmDone", { qty: kg })
            : t("feeding.overPlan.confirm", { plan: formatPersistedKg(plan), qty: kg }),
          yes: t("feeding.overPlan.yes", { qty: kg }),
        };
  return { ...asked, change: t("feeding.overPlan.change") };
}

function correctionAck(tc: CorrectionT, bucket: string): { label: string; required: string } {
  return {
    label: tc("feeding.correct.acidifierAck", { bucket }),
    required: tc("feeding.correct.acidifierAckRequired"),
  };
}

/** The ammonium-chloride tick box's label and its required error. */
export function acidifierAckText(
  action: SaveAction,
  bucketLabel: string,
  t: TFn,
): { label: string; required: string } {
  if (action.kind === "correction") return correctionAck(correctionT(t), bucketLabel);
  return {
    label: t("feeding.dispense.acidifierAck", { bucket: bucketLabel }),
    required: t("feeding.dispense.acidifierAckRequired"),
  };
}

/** Every key a correction's words come from (feeding-fu-04). */
export const CORRECTION_KEYS = [
  "feeding.correct.overPlanConfirm",
  "feeding.correct.overPlanConfirmDone",
  "feeding.correct.overPlanYes",
  "feeding.correct.notSavedOverPlan",
  "feeding.correct.notSavedOverPlanDone",
  "feeding.correct.notSavedFarmChanged",
  "feeding.correct.acidifierAck",
  "feeding.correct.acidifierAckRequired",
  "feeding.correct.notSavedRefused",
  "feeding.correct.notSavedRefusedInDialog",
  "feeding.correct.notSavedAcidifier",
  "feeding.correct.notSavedAcidifierInDialog",
  "feeding.correct.maybeNotSaved",
  "feeding.correct.maybeNotSavedInDialog",
  "feeding.correct.alreadyCancelled",
] as const satisfies readonly CorrectionKey[];
