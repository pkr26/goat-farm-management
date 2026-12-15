/**
 * platform-01: a save refused by the account's write limit names the wait.
 *
 * The server answers a fresh keyed save past 2,000 saves an hour on a farm
 * (or 50,000 kept for replay) with 429, code RATE_LIMITED, reason
 * TOO_MANY_SAVES, params.minutes and Retry-After. It used to answer 409
 * STANDING_QUOTA_CONFLICT, which read "A limit for this farm is full — finish
 * or clear existing items first", with nothing to clear. The sentence now
 * says the save did not go through and how many minutes to wait; a body
 * whose minutes cannot be used falls back to the 429 family sentence.
 */

import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it } from "vitest";

import { getActiveLanguage, setActiveLanguage } from "@/lib/active-language";
import { ApiError, apiFetch, setAccessToken } from "@/lib/api-client";
import { translate, type MessageKey } from "@/lib/i18n";
import {
  mapServerError,
  mapWorkerServerError,
  serverReasonMessage,
  type ServerErrorParams,
} from "@/lib/server-error-phrases";
import { server } from "@/test/msw-server";

type Language = "en" | "te";
const LANGUAGES: Language[] = ["en", "te"];
const DETAIL =
  "This account made more than 2000 protected saves on this farm in the last hour; nothing was saved — retry in 12 minutes";

function inLanguage(language: Language) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const initialLanguage = getActiveLanguage();
afterEach(() => {
  setActiveLanguage(initialLanguage);
  setAccessToken(null);
});

describe.each(LANGUAGES)("the write-limit refusal (%s)", (language) => {
  const t = inLanguage(language);
  const map = (params: ServerErrorParams | null) =>
    mapServerError(t, DETAIL, 429, "RATE_LIMITED", { reason: "TOO_MANY_SAVES", params });

  it("names the minutes to wait, and the single minute in the singular", () => {
    setActiveLanguage(language);
    expect(map({ minutes: 12 })).toBe(translate(language, "serverErrors.tooManySaves", { minutes: 12 }));
    expect(map({ minutes: 60 })).toBe(translate(language, "serverErrors.tooManySaves", { minutes: 60 }));
    expect(map({ minutes: 1 })).toBe(translate(language, "serverErrors.tooManySaves_one"));
    for (const sentence of [map({ minutes: 12 }), map({ minutes: 1 })]) {
      expect(sentence).not.toMatch(/[{}]/);
      expect(sentence).not.toBe(DETAIL);
      // Never the old advice to clear items that do not exist.
      expect(sentence).not.toBe(translate(language, "serverErrors.quotaExceeded"));
    }
  });

  it("a wait it cannot use falls back to the 429 family sentence", () => {
    setActiveLanguage(language);
    const family = translate(language, "serverErrors.tooManyAttempts");
    for (const params of [null, {}, { minutes: 0 }, { minutes: 61 }, { minutes: 2.5 }, { minutes: "5" }]) {
      expect(map(params as ServerErrorParams | null)).toBe(family);
      expect(serverReasonMessage(t, { reason: "TOO_MANY_SAVES", params: params as ServerErrorParams })).toBeNull();
    }
  });

  it("the worker variant gives the same sentence", () => {
    setActiveLanguage(language);
    expect(
      mapWorkerServerError(t, DETAIL, 429, "RATE_LIMITED", {
        reason: "TOO_MANY_SAVES",
        params: { minutes: 7 },
      }),
    ).toBe(translate(language, "serverErrors.tooManySaves", { minutes: 7 }));
  });

  it("reaches the reader from the backend's exact 429 body", async () => {
    setActiveLanguage(language);
    setAccessToken("owner-token", 1);
    server.use(
      http.post("/api/finance/new", () =>
        HttpResponse.json(
          {
            detail: DETAIL,
            code: "RATE_LIMITED",
            reason: "TOO_MANY_SAVES",
            params: { minutes: 12 },
          },
          { status: 429, headers: { "Retry-After": "690" } },
        ),
      ),
    );
    const error = await apiFetch("/api/finance/new", {
      method: "POST",
      body: "{}",
      headers: { "Idempotency-Key": "write-limit" },
    }).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    const refused = error as ApiError;
    expect(refused.status).toBe(429);
    expect(refused.retryAfterSeconds).toBe(690);
    expect(mapServerError(t, refused.detail, refused.status, refused.code, refused)).toBe(
      translate(language, "serverErrors.tooManySaves", { minutes: 12 }),
    );
  });
});
