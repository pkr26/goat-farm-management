/**
 * platform-01, independent tester: the write-limit sentence and its
 * neighbours.
 *
 * - Every wait the server can name (1 to 60 minutes, the Retry-After of
 *   30 s to an hour rounded up) reads cleanly in English and Telugu: the
 *   number filled in, the singular only for one minute, and never words that
 *   send a feeding correction's reader to record the feed again.
 * - The neighbours keep their meaning: a genuine standing capacity (409
 *   STANDING_QUOTA_CONFLICT, such as the screening queue) still reads "a
 *   limit for this farm is full", and a 429 that names no reason (the edge's
 *   credential flood page, a sign-in throttle) still reads the generic
 *   "too many attempts".
 */

import { describe, expect, it } from "vitest";

import { readsAsNewEntry } from "@/app/(app)/feeding/save-messages";
import { translate, type MessageKey } from "@/lib/i18n";
import { mapServerError, mapWorkerServerError } from "@/lib/server-error-phrases";

type Language = "en" | "te";
const LANGUAGES: Language[] = ["en", "te"];
const MINUTE_WORD: Record<Language, { one: string; many: string }> = {
  en: { one: "minute", many: "minutes" },
  te: { one: "నిమిషం", many: "నిమిషాలు" },
};

function tIn(language: Language) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

function writeLimit(language: Language, minutes: number): string {
  return mapServerError(
    tIn(language),
    `This account made more than 2000 protected saves on this farm in the last hour; nothing was saved — retry in ${minutes} minutes`,
    429,
    "RATE_LIMITED",
    { reason: "TOO_MANY_SAVES", params: { minutes } },
  );
}

describe.each(LANGUAGES)("every wait the server can name (%s)", (language) => {
  it("fills in the minutes, singular only for one, and never says to record again", () => {
    const seen = new Set<string>();
    for (let minutes = 1; minutes <= 60; minutes++) {
      const sentence = writeLimit(language, minutes);
      expect(sentence).not.toMatch(/[{}]/);
      expect(sentence).toContain(
        `${minutes} ${minutes === 1 ? MINUTE_WORD[language].one : MINUTE_WORD[language].many}`,
      );
      if (minutes !== 1) expect(sentence).not.toContain(`${minutes} ${MINUTE_WORD[language].one} `);
      // A feeding correction passes this sentence through as its reason:
      // it must not read as an instruction to record a new entry.
      expect(readsAsNewEntry(sentence)).toBe(false);
      // Never the raw English detail on the Telugu page.
      if (language === "te") expect(sentence).not.toMatch(/protected saves|retry in/);
      seen.add(sentence);
    }
    // Sixty distinct sentences: each names its own wait.
    expect(seen.size).toBe(60);
  });

  it("the backstop's refusal (records still kept for replay) reads the same", () => {
    const t = tIn(language);
    expect(
      mapServerError(
        t,
        "This account holds more than 50000 protected saves on this farm still kept for replay; nothing was saved — retry in 60 minutes",
        429,
        "RATE_LIMITED",
        { reason: "TOO_MANY_SAVES", params: { minutes: 60 } },
      ),
    ).toBe(translate(language, "serverErrors.tooManySaves", { minutes: 60 }));
  });
});

describe.each(LANGUAGES)("the neighbours keep their meaning (%s)", (language) => {
  it("a genuine standing capacity still reads 'a limit for this farm is full'", () => {
    const t = tIn(language);
    expect(
      mapServerError(
        t,
        "Too many screening photos are already awaiting processing for this farm; wait for the queue to drain",
        409,
        "STANDING_QUOTA_CONFLICT",
        {},
      ),
    ).toBe(translate(language, "serverErrors.quotaExceeded"));
  });

  it("a 429 that names no reason still reads the generic sentence", () => {
    const t = tIn(language);
    const generic = translate(language, "serverErrors.tooManyAttempts");
    // The edge's own credential-flood page: plain text, no code.
    expect(mapServerError(t, "rate limited\n", 429, null, {})).toBe(generic);
    // A sign-in throttle: the status-derived code, no reason.
    expect(
      mapServerError(t, "Too many login attempts; try again later", 429, "RATE_LIMITED", {
        reason: null,
        params: null,
      }),
    ).toBe(generic);
    // An unknown reason falls back to the family, never to the write limit.
    expect(
      mapServerError(t, "Slow down", 429, "RATE_LIMITED", {
        reason: "SOMETHING_NEW",
        params: { minutes: 5 },
      }),
    ).toBe(generic);
  });

  it("the tablet's mapping gives the same write-limit sentence, never the English detail", () => {
    const sentence = mapWorkerServerError(
      tIn(language),
      "This account made more than 2000 protected saves on this farm in the last hour; nothing was saved — retry in 3 minutes",
      429,
      "RATE_LIMITED",
      { reason: "TOO_MANY_SAVES", params: { minutes: 3 } },
    );
    expect(sentence).toBe(translate(language, "serverErrors.tooManySaves", { minutes: 3 }));
  });
});
