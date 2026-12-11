/**
 * security-05 (be-auth-api-3): turning two-factor on and making new recovery
 * codes each mint ten Argon2 hashes, so an account may do it three times an
 * hour. The fourth is refused with 429, detail TOTP_ACTIVATION_LIMITED_DETAIL
 * and Retry-After 3600 (backend api/auth.py). The owner reads that the wait is
 * up to an hour, in their language, not the generic "wait a few minutes" 429.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";

import { mapServerError, TOTP_ACTIVATION_LIMITED_DETAIL } from "./server-error-phrases";

type Lang = "en" | "te";

function tFor(language: Lang) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

describe("security-05 recovery-code mint limit", () => {
  it("pins the backend's detail byte for byte", () => {
    expect(TOTP_ACTIVATION_LIMITED_DETAIL).toBe(
      "Two-factor was switched on or given new recovery codes too often. Try again in an hour.",
    );
  });

  it.each(["en", "te"] as const)("words the hourly limit in %s, ahead of the 429 family", (language) => {
    const t = tFor(language);
    const sentence = mapServerError(t, TOTP_ACTIVATION_LIMITED_DETAIL, 429, "RATE_LIMITED");
    expect(sentence).toBe(translate(language, "serverErrors.totpActivationLimited"));
    expect(sentence).not.toBe(translate(language, "serverErrors.tooManyAttempts"));
  });

  it("tells the owner the wait is an hour", () => {
    expect(translate("en", "serverErrors.totpActivationLimited")).toContain("in an hour");
    expect(translate("te", "serverErrors.totpActivationLimited")).toContain("ఒక గంట తర్వాత");
  });

  it.each(["en", "te"] as const)(
    "leaves the busy and ordinary 429s to the generic sentence in %s",
    (language) => {
      const t = tFor(language);
      for (const detail of [
        "Password service is busy — please retry shortly.",
        "Too many attempts — please try again later.",
      ]) {
        expect(mapServerError(t, detail, 429, "RATE_LIMITED")).toBe(
          translate(language, "serverErrors.tooManyAttempts"),
        );
      }
    },
  );
});
