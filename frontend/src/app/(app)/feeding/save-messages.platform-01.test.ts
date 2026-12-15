/**
 * platform-01: a feeding save refused by the account's write limit is a
 * definite refusal.
 *
 * The idempotency store used to refuse with 409 STANDING_QUOTA_CONFLICT,
 * which the feeding page reads as "not corrected: still recorded as it
 * was". It now answers 429 with the reason TOO_MANY_SAVES: the server
 * refuses before anything runs and discards the claim, and a replay of a
 * save that committed is never limited, so the reader is still told the
 * entry is unchanged, with the wait, and never sent to record it again.
 * Any other 429 (an edge throttle may answer the replay of a committed
 * send) stays an unknown outcome.
 */

import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api-client";
import { enumLabel } from "@/lib/enum-labels";
import { interpolate, type MessageKey, type TFn } from "@/lib/i18n";
import type { Language } from "@/lib/i18n/config";
import en from "@/lib/i18n/en";
import te from "@/lib/i18n/te";
import { mapServerError } from "@/lib/server-error-phrases";

import {
  classifySaveError,
  entryLabel,
  readsAsNewEntry,
  saveFailureMessage,
  type MessageContext,
  type SaveAction,
} from "./save-messages";

const CATALOG: Record<Language, Partial<Record<MessageKey, string>>> = { en, te };
const LANGUAGES: Language[] = ["en", "te"];
const TODAY = "2026-12-12";
const DETAIL =
  "This account made more than 2000 protected saves on this farm in the last hour; nothing was saved — retry in 9 minutes";

function tFor(language: Language): TFn {
  return (key, vars) => interpolate(CATALOG[language][key] ?? en[key], vars);
}

function throttled(reason: string | null = "TOO_MANY_SAVES"): ApiError {
  return new ApiError(429, DETAIL, [], "RATE_LIMITED", 540, reason, reason ? { minutes: 9 } : null);
}

const ENTRY = {
  id: 1,
  date: TODAY,
  shift: "MORNING",
  bucket: "BREEDING",
  recipe_code: "MAINTENANCE_75_25",
  qty_kg: 3,
  created_at: "2026-12-12T01:00:00",
  created_by_id: 1,
  voided_at: null,
  void_reason: null,
  replaced_by_id: null,
} as const;

function context(language: Language): MessageContext {
  const t = tFor(language);
  const vars = {
    qty: "3.0",
    mix: "Maintenance 75:25",
    pen: enumLabel("bucket", "BREEDING", language),
    shift: enumLabel("shift", "MORNING", language),
  };
  return {
    t,
    typed: t("feeding.entry.summary", { ...vars, qty: "8.0" }),
    corrected: entryLabel(vars, TODAY, TODAY, t, language),
    bucket: vars.pen,
    fallback: t("common.somethingWentWrong"),
  };
}

const UNCHANGED: Record<Language, string> = {
  en: "is still recorded as it was",
  te: "ముందు ఉన్నట్టే నమోదై ఉంది",
};

describe("the write-limit 429 on a feeding save", () => {
  it("is a definite refusal; a 429 without the reason stays unknown", () => {
    expect(classifySaveError(throttled(), "S", null)).toEqual({ type: "refused", server: "S" });
    expect(classifySaveError(throttled(null), "S", null)).toEqual({ type: "unknown", server: "S" });
    expect(classifySaveError(throttled("SOMETHING_ELSE"), "S", null)).toEqual({
      type: "unknown",
      server: "S",
    });
  });

  it.each(LANGUAGES)(
    "a throttled correction reads 'still recorded as it was' with the wait, never 'record it' (%s)",
    (language) => {
      const t = tFor(language);
      const err = throttled();
      const server = mapServerError(t, err.detail, err.status, err.code, err);
      expect(server).toBe(interpolate(CATALOG[language]["serverErrors.tooManySaves"] ?? "", { minutes: 9 }));
      const correction: SaveAction = { kind: "correction", entry: { ...ENTRY } };
      for (const surface of ["dialog", "gone"] as const) {
        const message = saveFailureMessage(
          correction,
          classifySaveError(err, server, null),
          surface,
          context(language),
        );
        expect(message.text).toContain(UNCHANGED[language]);
        expect(message.text).toContain(server);
        expect(readsAsNewEntry(message.text)).toBe(false);
      }
      const fresh = saveFailureMessage({ kind: "new" }, classifySaveError(err, server, null), "gone", context(language));
      expect(fresh.text).toBe(server);
      expect(readsAsNewEntry(fresh.text)).toBe(false);
    },
  );
});
