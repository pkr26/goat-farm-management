/**
 * feeding-fu-04: the feeding page's save messages (save-messages.ts).
 *
 * Rounds 3 and 4 of the parked work each fixed one exit and leaked new-entry
 * wording ("record it again", "kg more", "Record {qty} kg?") into the next
 * one: a correction that does not save leaves its entry recorded, so sending
 * the reader to Record dispensing counts that feed twice. These tests check
 * the BUILT message for every failure, surface, language and entry, and every
 * server sentence the API can put into one; and that the page builds none of
 * this wording itself.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api-client";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { interpolate, type MessageKey, type TFn } from "@/lib/i18n";
import type { Language } from "@/lib/i18n/config";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { ACIDIFIER_FOR_DOES_DETAIL } from "@/lib/server-error-phrases";

import {
  CORRECTION_KEYS,
  NEW_ENTRY_INSTRUCTION,
  acidifierAckText,
  asSentence,
  classifySaveError,
  entryLabel,
  isAcidifierRefusal,
  overPlanQuestion,
  readsAsNewEntry,
  reasonSlot,
  saveFailureMessage,
  type MessageContext,
  type SaveAction,
  type SaveFailure,
  type SaveFailureType,
  type Surface,
} from "./save-messages";

const CATALOG: Record<Language, Partial<Record<MessageKey, string>>> = { en, te };

/** The app's translator for `language`, without the provider. */
function tFor(language: Language): TFn {
  return (key, vars) => interpolate(CATALOG[language][key] ?? en[key], vars);
}

const LANGUAGES: Language[] = ["en", "te"];
const TODAY = "2026-12-08";
const YESTERDAY = "2026-12-07";

const ENTRY = {
  id: 1,
  date: TODAY,
  shift: "MORNING",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  qty_kg: 3,
  created_at: "2026-12-08T01:00:00",
  created_by_id: 1,
  voided_at: null,
  void_reason: null,
  replaced_by_id: null,
} as const;

const CORRECTION: SaveAction = { kind: "correction", entry: { ...ENTRY } };
const NEW: SaveAction = { kind: "new" };

const PEN: Record<Language, string> = {
  en: enumLabel("bucket", "BREEDING", "en"),
  te: enumLabel("bucket", "BREEDING", "te"),
};
const SHIFT: Record<Language, string> = {
  en: enumLabel("shift", "MORNING", "en"),
  te: enumLabel("shift", "MORNING", "te"),
};

function vars(language: Language) {
  return { qty: "3.0", mix: "Maintenance 75:25", pen: PEN[language], shift: SHIFT[language] };
}

function summary(language: Language): string {
  return tFor(language)("feeding.entry.summary", vars(language));
}

function context(language: Language, date = TODAY): MessageContext {
  const t = tFor(language);
  return {
    t,
    typed: t("feeding.entry.summary", { ...vars(language), qty: "8.0" }),
    corrected: entryLabel(vars(language), date, TODAY, t, language),
    bucket: PEN[language],
    fallback: t("common.somethingWentWrong"),
  };
}

const TYPES: SaveFailureType[] = [
  "overPlan",
  "farmChanged",
  "acidifier",
  "shortage",
  "alreadyCancelled",
  "refused",
  "unknown",
];
const SURFACES: Surface[] = ["dialog", "gone"];

function failureOf(type: SaveFailureType, server: string): SaveFailure {
  switch (type) {
    case "overPlan":
      return { type, key: "k", plan: 5, qty: 8 };
    case "farmChanged":
      return { type };
    case "shortage":
      return { type, sentence: server };
    default:
      return { type, server };
  }
}

const SENTINEL = "ZZREASONZZ";

const STATE: Record<"unchanged" | "alreadyCancelled" | "unknown", Record<Language, string>> = {
  unchanged: { en: "is still recorded as it was", te: "ముందు ఉన్నట్టే నమోదై ఉంది" },
  alreadyCancelled: { en: "was already cancelled", te: "ఇప్పటికే రద్దయింది" },
  unknown: { en: "may not have been saved", te: "సేవ్ అయ్యిందో లేదో తెలియలేదు" },
};

function stateOf(type: SaveFailureType): keyof typeof STATE {
  if (type === "alreadyCancelled") return "alreadyCancelled";
  if (type === "unknown") return "unknown";
  return "unchanged";
}

const PRESS_CORRECT: Record<Language, string> = {
  en: "press Correct on that entry again",
  te: "‘సరిచేయి’",
};

/** The next step each (type, surface) names (INV-4); null: no step at all. */
function stepOf(type: SaveFailureType, surface: Surface, language: Language): string | null {
  if (type === "farmChanged") return language === "en" ? "Open that farm again" : "ఆ ఫారం మళ్లీ తెరిచి";
  if (type === "alreadyCancelled") {
    return language === "en" ? "Check the feeding entries" : "మేత నమోదుల్లో చూడండి";
  }
  if (type === "unknown") {
    if (surface === "dialog") {
      return language === "en" ? "Press Save correction again" : "‘సవరణ సేవ్ చేయండి’ మళ్లీ నొక్కండి";
    }
    return language === "en" ? "Check the feeding entries" : "మేత నమోదులు చూడండి";
  }
  if (type === "overPlan") return PRESS_CORRECT[language];
  if (surface === "gone") return PRESS_CORRECT[language];
  if (type === "acidifier") {
    return language === "en"
      ? "tick the confirmation below and press Save correction"
      : "కింద నిర్ధారణ పెట్టెను టిక్ చేసి";
  }
  return null;
}

function count(text: string, phrase: string): number {
  return text.split(phrase).length - 1;
}

function apiError(
  status: number,
  detail: string,
  code: string | null = null,
  reason: string | null = null,
): ApiError {
  return new ApiError(status, detail, [], code, null, reason, null);
}

// ---------------------------------------------------------------------------
// U-1: the outcome of a failed request
// ---------------------------------------------------------------------------
describe("U-1 classifySaveError reads the outcome from the API's idempotency rules", () => {
  const STALE_DETAILS = [
    "Idempotency-Key was already used with a different request",
    "Idempotency result is incomplete; retry with a new key",
    "This Idempotency-Key recorded a response from an older API version; retry with a new key",
  ];
  const unknown: [string, unknown][] = [
    ["a network failure", new TypeError("Failed to fetch")],
    ["a timeout", new DOMException("timed out", "TimeoutError")],
    ["an abort", new DOMException("aborted", "AbortError")],
    ["nothing", undefined],
    ["401", apiError(401, "Not authenticated", "UNAUTHENTICATED")],
    ["404", apiError(404, "Feeding record not found")],
    ["408", apiError(408, "Request Timeout")],
    ...STALE_DETAILS.map(
      (detail): [string, unknown] => [`409 STALE ${detail}`, apiError(409, detail, "STALE_STATE_CONFLICT")],
    ),
    ["409 with no code", apiError(409, "Conflict")],
    ["425", apiError(425, "Too Early")],
    ["429", apiError(429, "Too many requests", "RATE_LIMITED")],
    ["500", apiError(500, "Internal Server Error")],
    ["502", apiError(502, "Bad Gateway")],
    ["503", apiError(503, "Service Unavailable")],
  ];
  it.each(unknown)("%s is unknown", (_name, err) => {
    expect(classifySaveError(err, "S", null)).toEqual({ type: "unknown", server: "S" });
  });

  const refused: [string, ApiError][] = [
    ["400 unknown recipe", apiError(400, "Unknown recipe X")],
    ["400 quantity", apiError(400, "Quantity must be at least 0.001 kg after rounding")],
    [
      "403 FEEDING_VOID_NOT_ALLOWED",
      apiError(403, "Only a manager can cancel another worker's feeding entry or one from an earlier day"),
    ],
    ["403 PERMISSION_DENIED", apiError(403, "Missing permission", "PERMISSION_DENIED")],
    ["422 VALIDATION_ERROR", apiError(422, "qty_kg: too large", "VALIDATION_ERROR")],
    ["409 STANDING_QUOTA_CONFLICT", apiError(
        409,
        "Too many idempotent mutations are still inside their retention window for this account — retry later as earlier records expire",
        "STANDING_QUOTA_CONFLICT",
      )],
  ];
  it.each(refused)("%s is a definite refusal", (_name, err) => {
    expect(classifySaveError(err, "S", null)).toEqual({ type: "refused", server: "S" });
  });

  it("the ammonium-chloride 422 is its own type, whatever the shortage", () => {
    const err = apiError(422, ACIDIFIER_FOR_DOES_DETAIL, "VALIDATION_ERROR");
    expect(isAcidifierRefusal(err)).toBe(true);
    expect(classifySaveError(err, "S", null)).toEqual({ type: "acidifier", server: "S" });
    expect(isAcidifierRefusal(apiError(422, "other", "VALIDATION_ERROR"))).toBe(false);
    expect(isAcidifierRefusal(new Error(ACIDIFIER_FOR_DOES_DETAIL))).toBe(false);
  });

  it("a FEED_SHORTAGE 400 is a shortage with its sentence", () => {
    const err = apiError(400, "need 8 kg, have 3", null, "FEED_SHORTAGE");
    expect(classifySaveError(err, "S", "Only 3.0 kg is mixed.")).toEqual({
      type: "shortage",
      sentence: "Only 3.0 kg is mixed.",
    });
  });

  it("409 already cancelled is its own type", () => {
    const err = apiError(409, "This feeding entry was already cancelled", "LIFECYCLE_CONFLICT");
    expect(classifySaveError(err, "S", null)).toEqual({ type: "alreadyCancelled", server: "S" });
  });
});

// ---------------------------------------------------------------------------
// U-2a: the structure of every correction message
// ---------------------------------------------------------------------------
describe("U-2a every correction message names its entry, one true state and its next step", () => {
  const cases = TYPES.flatMap((type) =>
    SURFACES.flatMap((surface) =>
      LANGUAGES.flatMap((language) =>
        [TODAY, YESTERDAY].map((date) => ({ type, surface, language, date })),
      ),
    ),
  );
  it.each(cases)("$type, $surface, $language, $date", ({ type, surface, language, date }) => {
    const ctx = context(language, date);
    const built = saveFailureMessage(CORRECTION, failureOf(type, SENTINEL), surface, ctx).text;
    const template = built.replace(`${SENTINEL}.`, "");
    const label =
      date === TODAY ? summary(language) : `${summary(language)}, ${formatDate(YESTERDAY, language)}`;
    expect(ctx.corrected).toBe(label);
    expect(template).toContain(label);
    const states = Object.values(STATE).reduce((sum, phrase) => sum + count(template, phrase[language]), 0);
    expect(states, template).toBe(1);
    expect(template).toContain(STATE[stateOf(type)][language]);
    const step = stepOf(type, surface, language);
    if (step === null) {
      expect(template).not.toContain(PRESS_CORRECT[language]);
      expect(template).not.toMatch(language === "en" ? /Save correction again/ : /మళ్లీ నొక్కండి/);
    } else {
      expect(template).toContain(step);
    }
    expect(readsAsNewEntry(template), template).toBe(false);
    if (type === "unknown") expect(template).not.toContain(STATE.unchanged[language]);
    if (type === "alreadyCancelled") {
      expect(template).not.toMatch(/Not corrected|still recorded/);
      expect(template).not.toContain("సవరణ సేవ్ కాలేదు");
    }
    if (type === "acidifier") expect(built).not.toContain(SENTINEL);
  });
});

// ---------------------------------------------------------------------------
// U-2b: every server sentence through every correction message
// ---------------------------------------------------------------------------
describe("U-2b no server sentence puts new-entry wording into a correction", () => {
  const serverSentences = [
    ...new Set([
      ...(Object.keys(en) as MessageKey[])
        .filter((key) => key.startsWith("serverErrors."))
        .flatMap((key) => [en[key], te[key]].filter((value): value is string => value !== undefined)),
      ACIDIFIER_FOR_DOES_DETAIL,
      "",
      "   ",
    ]),
  ];

  it("sweeps the catalogs (the detector has sentences to refuse)", () => {
    expect(serverSentences.length).toBeGreaterThan(100);
    expect(serverSentences.filter(readsAsNewEntry).length).toBeGreaterThan(3);
  });

  it("no built correction message reads as a new entry", () => {
    const leaks: string[] = [];
    for (const server of serverSentences) {
      for (const type of TYPES) {
        for (const surface of SURFACES) {
          for (const language of LANGUAGES) {
            for (const date of [TODAY, YESTERDAY]) {
              const text = saveFailureMessage(
                CORRECTION,
                failureOf(type, server),
                surface,
                context(language, date),
              ).text;
              if (readsAsNewEntry(text)) leaks.push(text);
            }
          }
        }
      }
    }
    expect(leaks).toEqual([]);
  });

  it("the {reason} is the server's sentence or the fallback, never anything else", () => {
    for (const language of LANGUAGES) {
      const fallback = tFor(language)("common.somethingWentWrong");
      for (const server of serverSentences) {
        const slot = reasonSlot(server, fallback);
        expect([asSentence(server.trim()), asSentence(fallback)]).toContain(slot);
      }
    }
    expect(asSentence(tFor("en")("common.somethingWentWrong"))).toBe("Something went wrong.");
    expect(asSentence(tFor("te")("common.somethingWentWrong"))).toBe("ఏదో తప్పు జరిగింది.");
  });
});

// ---------------------------------------------------------------------------
// U-3: reasonSlot on the sentences mapServerError builds
// ---------------------------------------------------------------------------
describe("U-3 reasonSlot", () => {
  const FALLBACK = "Something went wrong";
  it.each([
    en["serverErrors.acidifierForDoes"],
    te["serverErrors.acidifierForDoes"] as string,
    ACIDIFIER_FOR_DOES_DETAIL,
    "",
    "   ",
  ])("replaces a new-entry or empty sentence with the fallback: %s", (server) => {
    expect(reasonSlot(server, FALLBACK)).toBe("Something went wrong.");
  });

  const KEPT = [
    en["serverErrors.feedingVoidNotAllowed"],
    te["serverErrors.feedingVoidNotAllowed"] as string,
    en["serverErrors.permissionDenied"],
    en["serverErrors.validationRejected"],
    te["serverErrors.validationRejected"] as string,
    en["serverErrors.quotaExceeded"],
    interpolate(en["serverErrors.feedShortage"], { available: "3.0", mix: "Maintenance 75:25", needed: "8.0" }),
    interpolate(te["serverErrors.feedShortage"] as string, {
      available: "3.0",
      mix: "Maintenance 75:25",
      needed: "8.0",
    }),
    "Dry stover: need 3.000 kg, have 1.000 kg",
  ];
  it.each(KEPT)("keeps a reason the reader can act on: %s", (server) => {
    expect(reasonSlot(server, FALLBACK)).toBe(asSentence(server));
  });

  it("gives a bare reason its full stop", () => {
    expect(reasonSlot("Unknown recipe X", FALLBACK)).toBe("Unknown recipe X.");
    expect(reasonSlot("  Done!  ", FALLBACK)).toBe("Done!");
  });
});

// ---------------------------------------------------------------------------
// U-4: the new-entry detector is exact
// ---------------------------------------------------------------------------
describe("U-4 readsAsNewEntry", () => {
  it.each([
    "record it again",
    "Record 8.0 kg?",
    "Record 3.0 kg more?",
    "kg more",
    "Yes, record 8.0 kg",
    "Not recorded: x",
    "record it anyway",
    "to record this feed",
    "మళ్లీ నమోదు చేయండి",
    "మళ్లీ నమోదు చేసి",
    "నమోదు కాలేదు",
    "ఇంకా 3.0 కిలోలు",
    "ఇంకా {qty}",
    "నమోదు చేయాలా?",
    "నమోదు చేయాలంటే",
  ])("flags %s", (text) => {
    expect(readsAsNewEntry(text)).toBe(true);
  });

  it.each([
    "Recorded now: 3.0 kg",
    "is still recorded as it was",
    "Feeding record not found",
    "Quantity must be at least 0.001 kg after rounding",
    "Unknown recipe X",
    "నమోదు చేసిన సమాచారాన్ని",
    "ముందుగా ఇంకా కలపండి",
    "ముందు ఉన్నట్టే నమోదై ఉంది",
    "ఆ నమోదు దగ్గర మళ్లీ ‘సరిచేయి’",
    "This correction changed nothing",
    "ఈ సవరణతో ఏమీ మారలేదు",
    "Saving…",
  ])("passes %s", (text) => {
    expect(readsAsNewEntry(text)).toBe(false);
  });

  const NEW_ENTRY_KEYS: MessageKey[] = [
    "feeding.overPlan.confirm",
    "feeding.overPlan.confirmDone",
    "feeding.overPlan.yes",
    "feeding.overPlan.notRecorded",
    "feeding.overPlan.notRecordedDone",
    "feeding.dispense.acidifierAck",
    "feeding.dispense.acidifierAckRequired",
    "feeding.dispense.notRecordedFarmChanged",
    "serverErrors.acidifierForDoes",
  ];
  it.each(NEW_ENTRY_KEYS)("is not vacuous: each language's pattern catches %s", (key) => {
    expect(en[key]).toMatch(NEW_ENTRY_INSTRUCTION.en);
    expect(te[key]).toMatch(NEW_ENTRY_INSTRUCTION.te);
  });

  const REACHABLE: MessageKey[] = [
    "serverErrors.feedingVoidNotAllowed",
    "serverErrors.permissionDenied",
    "serverErrors.validationRejected",
    "serverErrors.quotaExceeded",
    "serverErrors.feedShortage",
    "serverErrors.feedingAlreadyCancelled",
    "feeding.correct.title",
    "feeding.correct.original",
    "feeding.correct.description",
    "feeding.correct.onlyCancel",
    "feeding.correct.submit",
    "feeding.saving",
  ];
  it.each(REACHABLE)("is not over-broad: %s passes in both languages", (key) => {
    expect(readsAsNewEntry(en[key])).toBe(false);
    expect(readsAsNewEntry(te[key] as string)).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// U-5: key hygiene
// ---------------------------------------------------------------------------
describe("U-5 the correction keys and the feeding keys that read as a new entry", () => {
  const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

  it.each([...CORRECTION_KEYS])("%s is a correction key in both catalogs, with no new-entry wording", (key) => {
    expect(key.startsWith("feeding.correct.")).toBe(true);
    expect(en[key]).toBeTruthy();
    expect(te[key]).toBeTruthy();
    expect(placeholders(te[key] as string)).toEqual(placeholders(en[key]));
    expect(readsAsNewEntry(en[key])).toBe(false);
    expect(readsAsNewEntry(te[key] as string)).toBe(false);
  });

  it("has 15 distinct correction keys", () => {
    expect(new Set(CORRECTION_KEYS).size).toBe(15);
  });

  it("the feeding keys that read as a new entry are exactly the new-entry ones", () => {
    const matching = (Object.keys(en) as MessageKey[])
      .filter((key) => key.startsWith("feeding."))
      .filter((key) => readsAsNewEntry(en[key]) || (te[key] !== undefined && readsAsNewEntry(te[key])))
      .sort();
    expect(matching).toEqual(
      [
        "feeding.overPlan.confirm",
        "feeding.overPlan.confirmDone",
        "feeding.overPlan.yes",
        "feeding.overPlan.notRecorded",
        "feeding.overPlan.notRecordedDone",
        "feeding.dispense.acidifierAck",
        "feeding.dispense.acidifierAckRequired",
        "feeding.dispense.notRecordedFarmChanged",
        "feeding.record",
        "feeding.recordDispensing",
        "feeding.history.empty.description",
      ].sort(),
    );
    for (const key of matching) expect((CORRECTION_KEYS as readonly string[]).includes(key)).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// U-6: the new-entry map keeps base behaviour
// ---------------------------------------------------------------------------
describe("U-6 a new entry's messages", () => {
  it.each(LANGUAGES)("passes the server's sentence through, scoped, in %s", (language) => {
    const ctx = context(language);
    for (const type of ["acidifier", "alreadyCancelled", "refused", "unknown"] as const) {
      for (const surface of SURFACES) {
        expect(saveFailureMessage(NEW, failureOf(type, "The server said so."), surface, ctx)).toEqual({
          text: "The server said so.",
          scoped: true,
          refetch: false,
        });
      }
    }
    expect(saveFailureMessage(NEW, { type: "shortage", sentence: "Mix more." }, "gone", ctx)).toEqual({
      text: "Mix more.",
      scoped: true,
      refetch: false,
    });
  });

  it("says what is left of the plan, or that the shift is recorded in full", () => {
    const ctx = context("en");
    const over = (plan: number) =>
      saveFailureMessage(NEW, { type: "overPlan", key: "k", plan, qty: 8 }, "gone", ctx);
    expect(over(5)).toEqual({
      text: "Not recorded: only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.",
      scoped: true,
      refetch: false,
    });
    for (const plan of [0, 0.0005]) {
      expect(over(plan).text).toBe(
        "Not recorded: this shift's plan is already recorded in full. If 8.0 kg more was really fed, record it again and choose Yes.",
      );
    }
    expect(over(0.001).text).toBe(
      "Not recorded: only 0.001 kg of this shift's plan is left. If 8.0 kg was really fed, record it again and choose Yes.",
    );
    expect(
      saveFailureMessage(NEW, { type: "overPlan", key: "k", plan: 0, qty: 3 }, "gone", context("te")).text,
    ).toBe(
      "నమోదు కాలేదు: ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. నిజంగానే ఇంకా 3.0 కిలోలు పెట్టి ఉంటే, మళ్లీ నమోదు చేసి ‘అవును’ నొక్కండి.",
    );
  });

  it("names the typed entry when the farm changed, unscoped", () => {
    expect(saveFailureMessage(NEW, { type: "farmChanged" }, "gone", context("en"))).toEqual({
      text: "Not recorded: 8.0 kg Maintenance 75:25 → Breeding, Morning. The farm changed (or you signed out) before it was saved. Open that farm again and record it there.",
      scoped: false,
      refetch: false,
    });
  });
});

// ---------------------------------------------------------------------------
// U-7: the correction map, word for word
// ---------------------------------------------------------------------------
describe("U-7 a correction's messages, word for word", () => {
  const E = "3.0 kg Maintenance 75:25 → Breeding, Morning";
  const R = "Only a manager can cancel another worker's entry or one from an earlier day.";
  const ctx = context("en");
  const msg = (failure: SaveFailure, surface: Surface) =>
    saveFailureMessage(CORRECTION, failure, surface, ctx);

  it("in English", () => {
    expect(msg({ type: "overPlan", key: "k", plan: 5, qty: 8 }, "gone")).toEqual({
      text: `Not corrected: ${E} is still recorded as it was. Leaving it out, only 5.0 kg of this shift's plan is left. If 8.0 kg was really fed instead, press Correct on that entry again and choose Yes.`,
      scoped: true,
      refetch: false,
    });
    expect(msg({ type: "overPlan", key: "k", plan: 0, qty: 8 }, "dialog").text).toBe(
      `Not corrected: ${E} is still recorded as it was. Leaving it out, this shift's plan is already recorded in full. If 8.0 kg was really fed instead, press Correct on that entry again and choose Yes.`,
    );
    expect(msg({ type: "farmChanged" }, "gone")).toEqual({
      text: `Not corrected: ${E} is still recorded as it was. The farm changed (or you signed out) before the correction was saved. Open that farm again and correct it there.`,
      scoped: false,
      refetch: false,
    });
    expect(msg({ type: "acidifier", server: "x" }, "gone").text).toBe(
      `Not corrected: ${E} is still recorded as it was. The new ration contains ammonium chloride, and Breeding can hold pregnant or nursing does. If it was really fed, press Correct on that entry again and tick the confirmation.`,
    );
    expect(msg({ type: "acidifier", server: "x" }, "dialog").text).toBe(
      `Not corrected: ${E} is still recorded as it was. The new ration contains ammonium chloride, and Breeding can hold pregnant or nursing does. If it was really fed, tick the confirmation below and press Save correction.`,
    );
    expect(msg({ type: "refused", server: R }, "gone")).toEqual({
      text: `Not corrected: ${E} is still recorded as it was. ${R} To correct it, press Correct on that entry again.`,
      scoped: true,
      refetch: false,
    });
    expect(msg({ type: "refused", server: R }, "dialog").text).toBe(
      `Not corrected: ${E} is still recorded as it was. ${R}`,
    );
    expect(msg({ type: "shortage", sentence: "Mix more first." }, "dialog").text).toBe(
      `Not corrected: ${E} is still recorded as it was. Mix more first.`,
    );
    const cancelled = `This correction changed nothing: ${E} was already cancelled, perhaps by an earlier correction of yours that was saved. Check the feeding entries to see what is recorded now.`;
    for (const surface of SURFACES) {
      expect(msg({ type: "alreadyCancelled", server: "x" }, surface)).toEqual({
        text: cancelled,
        scoped: true,
        refetch: true,
      });
    }
    expect(msg({ type: "unknown", server: "x" }, "gone")).toEqual({
      text: `The correction may not have been saved: ${E}. Check the feeding entries: if it still shows as it was, press Correct on it again.`,
      scoped: true,
      refetch: true,
    });
    expect(msg({ type: "unknown", server: "x" }, "dialog").text).toBe(
      `The correction may not have been saved: ${E}. Press Save correction again: if it was saved, it is not saved twice.`,
    );
  });

  it("in Telugu", () => {
    const tctx = context("te");
    const E_TE = summary("te");
    const tmsg = (failure: SaveFailure, surface: Surface) =>
      saveFailureMessage(CORRECTION, failure, surface, tctx).text;
    expect(tmsg({ type: "acidifier", server: "x" }, "gone")).toBe(
      `సవరణ సేవ్ కాలేదు: ${E_TE} ముందు ఉన్నట్టే నమోదై ఉంది. కొత్త మేతలో అమ్మోనియం క్లోరైడ్ ఉంది, ${PEN.te} దొడ్డిలో చూడి మేకలు లేదా పాలిచ్చే మేకలు ఉండొచ్చు. నిజంగానే అదే పెట్టి ఉంటే, ఆ నమోదు దగ్గర మళ్లీ ‘సరిచేయి’ నొక్కి నిర్ధారణ పెట్టెను టిక్ చేయండి.`,
    );
    expect(tmsg({ type: "alreadyCancelled", server: "x" }, "gone")).toBe(
      `ఈ సవరణతో ఏమీ మారలేదు: ${E_TE} ఇప్పటికే రద్దయింది — మీరు ఇంతకు ముందు చేసిన సవరణ సేవ్ అయి ఉండొచ్చు. ఇప్పుడు ఏమి నమోదై ఉందో మేత నమోదుల్లో చూడండి.`,
    );
    expect(tmsg({ type: "unknown", server: "x" }, "dialog")).toBe(
      `సవరణ సేవ్ అయ్యిందో లేదో తెలియలేదు: ${E_TE}. ‘సవరణ సేవ్ చేయండి’ మళ్లీ నొక్కండి: ఇది ఇప్పటికే సేవ్ అయి ఉంటే, రెండోసారి సేవ్ కాదు.`,
    );
    expect(tmsg({ type: "overPlan", key: "k", plan: 0, qty: 4 }, "gone")).toBe(
      `సవరణ సేవ్ కాలేదు: ${E_TE} ముందు ఉన్నట్టే నమోదై ఉంది. దాన్ని లెక్కలోకి తీసుకోకుండానే ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. దానికి బదులు నిజంగా 4.0 కిలోలు పెట్టి ఉంటే, ఆ నమోదు దగ్గర మళ్లీ ‘సరిచేయి’ నొక్కి ‘అవును’ నొక్కండి.`,
    );
  });
});

// ---------------------------------------------------------------------------
// U-8: the entry label
// ---------------------------------------------------------------------------
describe("U-8 entryLabel", () => {
  it.each(LANGUAGES)("today's entry is its summary; an earlier one adds its date (%s)", (language) => {
    const t = tFor(language);
    expect(entryLabel(vars(language), TODAY, TODAY, t, language)).toBe(summary(language));
    expect(entryLabel(vars(language), YESTERDAY, TODAY, t, language)).toBe(
      `${summary(language)}, ${formatDate(YESTERDAY, language)}`,
    );
  });
});

// ---------------------------------------------------------------------------
// U-9: the question, its Yes, and the tick box
// ---------------------------------------------------------------------------
describe("U-9 overPlanQuestion and acidifierAckText", () => {
  it("asks a new entry to record, and a correction to correct", () => {
    const t = tFor("en");
    expect(overPlanQuestion(NEW, 20, 31, t)).toEqual({
      text: "Only 20.0 kg of this shift's plan is left. Record 31.0 kg?",
      yes: "Yes, record 31.0 kg",
      change: "Change the amount",
    });
    expect(overPlanQuestion(NEW, 0, 4, t).text).toBe(
      "This shift's plan is already recorded in full. Record 4.0 kg more?",
    );
    expect(overPlanQuestion(NEW, 0.001, 4, t).text).toBe(
      "Only 0.001 kg of this shift's plan is left. Record 4.0 kg?",
    );
    expect(overPlanQuestion(CORRECTION, 20, 31, t)).toEqual({
      text: "Leaving this entry out, only 20.0 kg of this shift's plan is left. Correct it to 31.0 kg?",
      yes: "Yes, correct it to 31.0 kg",
      change: "Change the amount",
    });
    expect(overPlanQuestion(CORRECTION, 0, 4, t).text).toBe(
      "Leaving this entry out, this shift's plan is already recorded in full. Correct it to 4.0 kg?",
    );
    expect(overPlanQuestion(CORRECTION, 0.001, 4, t).text).toBe(
      "Leaving this entry out, only 0.001 kg of this shift's plan is left. Correct it to 4.0 kg?",
    );
  });

  it("in Telugu", () => {
    const t = tFor("te");
    expect(overPlanQuestion(CORRECTION, 20, 31, t)).toEqual({
      text: "ఈ నమోదును లెక్కలోకి తీసుకోకుండా, ఈ షిఫ్ట్ ప్రణాళికలో 20.0 కిలోలు మాత్రమే మిగిలాయి. దీన్ని 31.0 కిలోలుగా సరిచేయాలా?",
      yes: "అవును, 31.0 కిలోలుగా సరిచేయండి",
      change: "పరిమాణం మార్చండి",
    });
    expect(overPlanQuestion(NEW, 0, 4, t).text).toBe(
      "ఈ షిఫ్ట్ ప్రణాళిక మొత్తం ఇప్పటికే నమోదైంది. ఇంకా 4.0 కిలోలు నమోదు చేయాలా?",
    );
  });

  it("no correction question, Yes or tick text reads as a new entry", () => {
    for (const language of LANGUAGES) {
      const t = tFor(language);
      for (const plan of [20, 0, 0.001]) {
        const asked = overPlanQuestion(CORRECTION, plan, 31, t);
        expect(readsAsNewEntry(asked.text)).toBe(false);
        expect(readsAsNewEntry(asked.yes)).toBe(false);
        expect(readsAsNewEntry(asked.change)).toBe(false);
      }
      const ack = acidifierAckText(CORRECTION, PEN[language], t);
      expect(readsAsNewEntry(ack.label)).toBe(false);
      expect(readsAsNewEntry(ack.required)).toBe(false);
    }
  });

  it("the tick box per kind", () => {
    const t = tFor("en");
    expect(acidifierAckText(NEW, "Breeding", t)).toEqual({
      label: "It was really fed to Breeding: record it anyway.",
      required: "Tick the confirmation to record this feed.",
    });
    expect(acidifierAckText(CORRECTION, "Breeding", t)).toEqual({
      label: "It was really fed to Breeding: save the correction anyway.",
      required: "Tick the confirmation to save this correction.",
    });
    expect(acidifierAckText(CORRECTION, PEN.te, tFor("te"))).toEqual({
      label: `ఇది నిజంగానే ${PEN.te} దొడ్డికి పెట్టాం: అయినా సవరణ సేవ్ చేయండి.`,
      required: "ఈ సవరణ సేవ్ చేయాలంటే నిర్ధారణ పెట్టెను టిక్ చేయండి.",
    });
  });
});

// ---------------------------------------------------------------------------
// U-10: the page builds none of this itself
// ---------------------------------------------------------------------------
describe("U-10 the page's save wording and dialog-or-toast choice live in one place", () => {
  const source = readFileSync(join(process.cwd(), "src", "app", "(app)", "feeding", "page.tsx"), "utf8");

  /** The text of `function name(` up to the next top-level-indented `}`. */
  function body(name: string): string {
    const start = source.indexOf(`function ${name}(`);
    expect(start, name).toBeGreaterThan(-1);
    const indent = /\n( *)[^\n]*$/.exec(source.slice(0, start))?.[1] ?? "";
    const end = source.indexOf(`\n${indent}}\n`, start);
    expect(end, name).toBeGreaterThan(start);
    return source.slice(start, end);
  }

  it("imports the map", () => {
    expect(source).toMatch(/from "\.\/save-messages";/);
  });

  it("names no save-message key itself", () => {
    for (const banned of [
      /"feeding\.overPlan\./,
      /"feeding\.dispense\.acidifierAck/,
      /"feeding\.dispense\.notRecordedFarmChanged"/,
      /"feeding\.correct\.notSaved/,
      /"feeding\.correct\.maybeNotSaved/,
      /"feeding\.correct\.alreadyCancelled"/,
      /"feeding\.correct\.overPlan/,
      /"feeding\.correct\.acidifierAck/,
      /"serverErrors\.acidifierForDoes"/,
    ]) {
      expect(source).not.toMatch(banned);
    }
  });

  it("raises the question and the shortage box only in reportSaveFailure", () => {
    const reporter = body("reportSaveFailure");
    expect(source.match(/setOverPlan\((?!null\))/g)).toHaveLength(1);
    expect(reporter.match(/setOverPlan\((?!null\))/g)).toHaveLength(1);
    expect(source.match(/setDispenseShortage\((?!null\))/g)).toHaveLength(1);
    expect(reporter.match(/setDispenseShortage\((?!null\))/g)).toHaveLength(1);
    expect(source.match(/overPlanQuestionRef\.current = (?!null)/g)).toHaveLength(1);
    expect(reporter.match(/overPlanQuestionRef\.current = (?!null)/g)).toHaveLength(1);
  });

  it("the abandon check reads the question's ref, never the render's question", () => {
    expect(body("abandonOverPlanQuestion")).not.toContain("overPlanShown");
  });

  it("onDispense reports through the reporter only", () => {
    const dispense = body("onDispense");
    expect(dispense).not.toContain("toast.error(");
    expect(dispense).not.toContain("voidErrorToast(");
    expect(dispense).toContain("reportSaveFailure(");
  });
});
