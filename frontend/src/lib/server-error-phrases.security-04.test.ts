/**
 * security-04 (be-auth-api-2): a two-factor account's password change, account
 * deletion or farm transfer sent without the authenticator (or recovery) code
 * is refused with 400, detail "Enter the code from your authenticator app."
 * and reason SECOND_FACTOR_REQUIRED (backend api/auth.py). The owner reads it
 * in their language, by the reason or by the pinned detail, and the dialogs
 * recognise it to show their code field. A wrong code's detail reads like the
 * login form's.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";

import {
  isSecondFactorRequiredRefusal,
  mapServerError,
  SECOND_FACTOR_REQUIRED_DETAIL,
} from "./server-error-phrases";
import { STEP_UP_CODE_PATTERN, stepUpCode } from "./step-up-code";

type Lang = "en" | "te";

function tFor(language: Lang) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

describe("security-04 second-factor refusals", () => {
  it.each(["en", "te"] as const)("words the missing code in %s, by reason or by detail", (language) => {
    const t = tFor(language);
    const expected = translate(language, "serverErrors.stepUpCodeRequired");
    expect(
      mapServerError(t, SECOND_FACTOR_REQUIRED_DETAIL, 400, null, {
        reason: "SECOND_FACTOR_REQUIRED",
      }),
    ).toBe(expected);
    // A path that drops the reason still has the pinned detail.
    expect(mapServerError(t, SECOND_FACTOR_REQUIRED_DETAIL, 400, null)).toBe(expected);
    // The reason alone decides, whatever the wording.
    expect(
      mapServerError(t, "Second factor needed.", 400, null, { reason: "SECOND_FACTOR_REQUIRED" }),
    ).toBe(expected);
  });

  it.each(["en", "te"] as const)("words a wrong code like the login form in %s", (language) => {
    expect(mapServerError(tFor(language), "That code is not valid right now.", 400, null)).toBe(
      translate(language, "login.totpCodeInvalid"),
    );
  });

  it("recognises the refusal only on a 400 with its reason or detail", () => {
    expect(isSecondFactorRequiredRefusal(SECOND_FACTOR_REQUIRED_DETAIL, 400)).toBe(true);
    expect(
      isSecondFactorRequiredRefusal("anything", 400, { reason: "SECOND_FACTOR_REQUIRED" }),
    ).toBe(true);
    expect(isSecondFactorRequiredRefusal(SECOND_FACTOR_REQUIRED_DETAIL, 409)).toBe(false);
    expect(isSecondFactorRequiredRefusal("Current password is incorrect.", 400)).toBe(false);
    expect(isSecondFactorRequiredRefusal("That code is not valid right now.", 400)).toBe(false);
  });

  it("takes the login challenge's code shapes: six digits or a recovery code", () => {
    expect(stepUpCode("123456")).toBe("123456");
    expect(stepUpCode(" abcde-fghjk ")).toBe("abcde-fghjk");
    for (const bad of ["", "12345", "1234567", "abcdef", "ABCDE-FGHI", "ABCDE FGHJK", "١٢٣٤٥٦"]) {
      expect(stepUpCode(bad), bad).toBeNull();
    }
    // The backend's StepUpCode pattern (schemas/auth.py), byte for byte.
    expect(STEP_UP_CODE_PATTERN.source).toBe("^([0-9]{6}|[A-Za-z0-9]{5}-[A-Za-z0-9]{5})$");
  });
});
