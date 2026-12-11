/**
 * feeding-fu-04-port, independent tester round 1: save-messages.ts.
 *
 * Checks written from the spec and the plan's invariants, not from the
 * implementer's tests:
 * - every button a message tells the reader to press is named as the page
 *   names it (Correct, Save correction, Yes), in English and Telugu;
 * - the outcome table at its edges (a shortage without its numbers, the
 *   already-cancelled detail on another status, a 422 that is not the
 *   acidifier, a 409 with no code);
 * - every built message fills every placeholder, opens with the one state
 *   its outcome proves, and (for a correction) never reads as a new entry,
 *   with every server sentence the void route can carry;
 * - one Done rule for the question and both toasts, at 0, 0.0005, 0.001;
 * - a new entry keeps the server's own sentence byte for byte.
 */

import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api-client";
import { formatDate } from "@/lib/format";
import { interpolate, type MessageKey, type TFn } from "@/lib/i18n";
import type { Language } from "@/lib/i18n/config";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { ACIDIFIER_FOR_DOES_DETAIL } from "@/lib/server-error-phrases";

import {
  CORRECTION_KEYS,
  classifySaveError,
  entryLabel,
  overPlanQuestion,
  readsAsNewEntry,
  saveFailureMessage,
  type MessageContext,
  type SaveAction,
  type SaveFailure,
  type Surface,
} from "./save-messages";

const CATALOG: Record<Language, Partial<Record<MessageKey, string>>> = { en, te };

function tFor(language: Language): TFn {
  return (key, vars) => interpolate(CATALOG[language][key] ?? en[key], vars);
}

const LANGUAGES: Language[] = ["en", "te"];
const SURFACES: Surface[] = ["dialog", "gone"];
const TODAY = "2026-12-09";
const EARLIER = "2026-11-30";

const CORRECTED = {
  id: 7,
  date: TODAY,
  shift: "NIGHT",
  bucket: "RECOVERY",
  recipe_code: "LACTATING_60_40",
  qty_kg: 4.25,
  created_at: "2026-12-09T14:00:00",
  created_by_id: 1,
  voided_at: null,
  void_reason: null,
  replaced_by_id: null,
} as const;
const CORRECTION: SaveAction = { kind: "correction", entry: { ...CORRECTED } };
const NEW: SaveAction = { kind: "new" };

function context(language: Language, date = TODAY): MessageContext {
  const t = tFor(language);
  const vars = { qty: "4.3", mix: "Lactating 60:40", pen: "Recovery", shift: "Night" };
  return {
    t,
    typed: t("feeding.entry.summary", vars),
    corrected: entryLabel(vars, date, TODAY, t, language),
    bucket: language === "te" ? "బాలింత దొడ్డి" : "Recovery",
    fallback: t("common.somethingWentWrong"),
  };
}

/** The opening of each correction outcome: the one state it proves. */
const STATE_OPENING: Record<Language, Record<SaveFailure["type"], string>> = {
  en: {
    overPlan: "Not corrected: ",
    farmChanged: "Not corrected: ",
    acidifier: "Not corrected: ",
    shortage: "Not corrected: ",
    refused: "Not corrected: ",
    alreadyCancelled: "This correction changed nothing: ",
    unknown: "The correction may not have been saved: ",
  },
  te: {
    overPlan: "సవరణ సేవ్ కాలేదు: ",
    farmChanged: "సవరణ సేవ్ కాలేదు: ",
    acidifier: "సవరణ సేవ్ కాలేదు: ",
    shortage: "సవరణ సేవ్ కాలేదు: ",
    refused: "సవరణ సేవ్ కాలేదు: ",
    alreadyCancelled: "ఈ సవరణతో ఏమీ మారలేదు: ",
    unknown: "సవరణ సేవ్ అయ్యిందో లేదో తెలియలేదు: ",
  },
};

/** What the void route can answer, as the client words it or raw. */
function voidRouteSentences(): string[] {
  const serverErrors = (catalog: Partial<Record<MessageKey, string>>) =>
    Object.entries(catalog)
      .filter(([key]) => key.startsWith("serverErrors."))
      // As the client builds them: every placeholder filled.
      .map(([, value]) => String(value).replace(/\{[a-z_]+\}/gi, "X"));
  return [
    ...serverErrors(en),
    ...serverErrors(te),
    ACIDIFIER_FOR_DOES_DETAIL,
    "Unknown recipe CREEP_OLD",
    "Quantity must be at least 0.001 kg after rounding",
    "Quantity must be a positive finite number",
    "Feeding record not found",
    "Feeding record is already cancelled",
    "This feeding entry was already cancelled",
    "MAINTENANCE_75_25: need 8.000 kg ready feed, have 3.000 kg",
    "Dry jowar stover: need 3.000 kg, have 1.000 kg",
    en["common.somethingWentWrong"],
    te["common.somethingWentWrong"] ?? "",
    "",
    "  ",
  ];
}

function failures(server: string): SaveFailure[] {
  return [
    { type: "overPlan", key: "k", plan: 2.5, qty: 9 },
    { type: "overPlan", key: "k", plan: 0, qty: 9 },
    { type: "farmChanged" },
    { type: "acidifier", server },
    { type: "shortage", sentence: server },
    { type: "alreadyCancelled", server },
    { type: "refused", server },
    { type: "unknown", server },
  ];
}

describe("the buttons a message names are the page's buttons", () => {
  it("English: Correct, Save correction and Yes", () => {
    expect(en["feeding.entry.correct"]).toBe("Correct");
    expect(en["feeding.correct.submit"]).toBe("Save correction");
    expect(en["feeding.correct.overPlanYes"]).toMatch(/^Yes, /);
    expect(en["feeding.overPlan.yes"]).toMatch(/^Yes, /);
    for (const key of CORRECTION_KEYS) {
      const text = en[key];
      if (/press Correct/.test(text)) expect(text).toMatch(/press Correct on (that entry|it) again/);
      if (/Save correction/.test(text)) expect(text).toMatch(/[Pp]ress Save correction/);
    }
  });

  it("Telugu: every quoted button is the label the page shows", () => {
    const quoted = /‘([^’]+)’/g;
    const labels = new Set([
      te["feeding.entry.correct"],
      te["feeding.correct.submit"],
      te["feeding.correct.overPlanYes"]?.split(",")[0],
      te["feeding.overPlan.yes"]?.split(",")[0],
    ]);
    expect(te["feeding.entry.correct"]).toBe("సరిచేయి");
    expect(te["feeding.correct.submit"]).toBe("సవరణ సేవ్ చేయండి");
    const keys: MessageKey[] = [
      ...CORRECTION_KEYS,
      "feeding.overPlan.notRecorded",
      "feeding.overPlan.notRecordedDone",
    ];
    let seen = 0;
    for (const key of keys) {
      for (const match of (te[key] ?? "").matchAll(quoted)) {
        seen += 1;
        expect(labels, `${key}: ${match[1]}`).toContain(match[1]);
      }
    }
    expect(seen).toBeGreaterThan(5);
  });
});

describe("the outcome table at its edges", () => {
  const server = "x";
  it.each<[string, unknown, string | null, SaveFailure["type"]]>([
    [
      "400 FEED_SHORTAGE without its numbers (dry stover): a refusal, not the shortage box",
      new ApiError(400, "Dry jowar stover: need 3.000 kg, have 1.000 kg", [], null, null, "FEED_SHORTAGE"),
      null,
      "refused",
    ],
    [
      "400 FEED_SHORTAGE with its sentence",
      new ApiError(400, "need", [], null, null, "FEED_SHORTAGE"),
      "Only 3.0 kg of Maintenance 75:25 is mixed; this needs 8.0 kg. Mix more first.",
      "shortage",
    ],
    [
      "the already-cancelled detail on a 400 (the service's own ValueError): a refusal",
      new ApiError(400, "This feeding entry was already cancelled"),
      null,
      "refused",
    ],
    [
      "409 LIFECYCLE_CONFLICT with another detail: unknown",
      new ApiError(409, "Something else changed", [], "LIFECYCLE_CONFLICT"),
      null,
      "unknown",
    ],
    ["409 with no code and no detail: unknown", new ApiError(409, ""), null, "unknown"],
    [
      "409 STANDING_QUOTA: a refusal",
      new ApiError(409, "quota", [], "STANDING_QUOTA_CONFLICT"),
      null,
      "refused",
    ],
    [
      "the acidifier detail on a 400: not the acidifier refusal",
      new ApiError(400, ACIDIFIER_FOR_DOES_DETAIL),
      null,
      "refused",
    ],
    [
      "422 with the acidifier detail: the acidifier",
      new ApiError(422, ACIDIFIER_FOR_DOES_DETAIL, [], "VALIDATION_ERROR"),
      null,
      "acidifier",
    ],
    ["422 validation: a refusal", new ApiError(422, "bad", [], "VALIDATION_ERROR"), null, "refused"],
    ["403: a refusal", new ApiError(403, "no", [], "PERMISSION_DENIED"), null, "refused"],
    ["401: unknown", new ApiError(401, "Not authenticated"), null, "unknown"],
    ["404: unknown", new ApiError(404, "Feeding record not found"), null, "unknown"],
    ["429: unknown", new ApiError(429, "slow down", [], "RATE_LIMITED", 1), null, "unknown"],
    ["504 from a proxy: unknown", new ApiError(504, "Gateway Timeout"), null, "unknown"],
    ["a status 0 ApiError: unknown", new ApiError(0, ""), null, "unknown"],
    ["a plain Error: unknown", new Error("boom"), null, "unknown"],
    ["a string thrown: unknown", "boom", null, "unknown"],
    ["null thrown: unknown", null, null, "unknown"],
  ])("%s", (_name, err, shortage, expected) => {
    const failure = classifySaveError(err, server, shortage);
    expect(failure.type).toBe(expected);
    if (failure.type === "shortage") expect(failure.sentence).toBe(shortage);
  });
});

describe("every built correction message", () => {
  for (const language of LANGUAGES) {
    for (const date of [TODAY, EARLIER]) {
      it(`${language}, entry dated ${date}: placeholders filled, one state, never a new entry`, () => {
        const ctx = context(language, date);
        const label = ctx.corrected ?? "";
        if (date === EARLIER) expect(label).toContain(formatDate(EARLIER, language));
        else expect(label).not.toContain(",  ");
        for (const server of voidRouteSentences()) {
          for (const failure of failures(server)) {
            for (const surface of SURFACES) {
              const message = saveFailureMessage(CORRECTION, failure, surface, ctx);
              const where = `${failure.type}/${surface}/${JSON.stringify(server)}`;
              expect(message.text, where).not.toMatch(/[{}]/);
              expect(message.text.startsWith(STATE_OPENING[language][failure.type]), where).toBe(
                true,
              );
              expect(message.text, where).toContain(label);
              expect(readsAsNewEntry(message.text), `${where}: ${message.text}`).toBe(false);
              expect(message.scoped, where).toBe(failure.type !== "farmChanged");
              expect(message.refetch, where).toBe(
                failure.type === "unknown" || failure.type === "alreadyCancelled",
              );
              if (failure.type === "acidifier") expect(message.text).not.toContain(server.trim() || "ZZ-no-server-ZZ");
            }
          }
        }
      });
    }
  }

  it("the inline shortage box and a refusal in the open dialog tell no step to take", () => {
    for (const language of LANGUAGES) {
      const ctx = context(language);
      for (const failure of [
        { type: "shortage", sentence: "Only 3.0 kg of X is mixed; this needs 8.0 kg. Mix more first." },
        { type: "refused", server: "Only a manager can cancel another worker's entry." },
      ] satisfies SaveFailure[]) {
        const text = saveFailureMessage(CORRECTION, failure, "dialog", ctx).text;
        expect(text).not.toMatch(/press Correct|Save correction again|‘సరిచేయి’ నొక్కండి/);
      }
    }
  });
});

describe("one Done rule for the question and both toasts", () => {
  it.each([
    [0, true],
    [0.0005, true],
    [0.001, false],
    [5, false],
  ])("%s kg left: Done is %s, for a new entry and a correction, en and te", (plan, done) => {
    for (const language of LANGUAGES) {
      const t = tFor(language);
      const ctx = context(language);
      const full = language === "en" ? /recorded in full/ : /మొత్తం ఇప్పటికే నమోదైంది/;
      for (const action of [NEW, CORRECTION]) {
        const question = overPlanQuestion(action, plan, 9, t).text;
        const failure: SaveFailure = { type: "overPlan", key: "k", plan, qty: 9 };
        const gone = saveFailureMessage(action, failure, "gone", ctx).text;
        const dialog = saveFailureMessage(action, failure, "dialog", ctx).text;
        for (const text of [question, gone, dialog]) {
          expect(full.test(text), `${language} ${action.kind}: ${text}`).toBe(done);
          if (!done && language === "en") expect(text).toMatch(/\b[Oo]nly (5\.0|0\.001) kg\b/);
        }
      }
    }
  });
});

describe("a new entry keeps the base wording", () => {
  it("refused, unknown, already cancelled and the acidifier show the server's sentence as is", () => {
    for (const language of LANGUAGES) {
      const ctx = context(language);
      for (const server of voidRouteSentences().filter((s) => s.trim() !== "")) {
        for (const failure of failures(server)) {
          if (failure.type === "overPlan" || failure.type === "farmChanged") continue;
          for (const surface of SURFACES) {
            const message = saveFailureMessage(NEW, failure, surface, ctx);
            expect(message).toEqual({ text: server, scoped: true, refetch: false });
          }
        }
      }
    }
  });

  it("the farm-changed toast names the typed entry and is unscoped", () => {
    const ctx = context("en");
    const message = saveFailureMessage(NEW, { type: "farmChanged" }, "gone", ctx);
    expect(message).toEqual({
      text: `Not recorded: ${ctx.typed}. The farm changed (or you signed out) before it was saved. Open that farm again and record it there.`,
      scoped: false,
      refetch: false,
    });
  });
});
