/**
 * security-01: the two refusals of POST /api/team/workers/{id}/reset-pin
 * (backend api/team.py PIN_RESET_INACTIVE_REASON and PIN_RESET_OWNER_REASON)
 * map byte-exactly to their own sentences, in English and Telugu, ahead of
 * the raw English detail a code-less 400 would otherwise pass through.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";

import {
  mapServerError,
  PIN_RESET_INACTIVE_DETAIL,
  PIN_RESET_OWNER_DETAIL,
} from "./server-error-phrases";

type Lang = "en" | "te";

function tFor(language: Lang) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const CASES: readonly [string, MessageKey][] = [
  [PIN_RESET_INACTIVE_DETAIL, "serverErrors.pinMembershipInactive"],
  [PIN_RESET_OWNER_DETAIL, "serverErrors.pinFarmOwner"],
];

describe("the tablet-PIN reset refusals (security-01)", () => {
  it("pins the backend's exact wording", () => {
    expect(PIN_RESET_INACTIVE_DETAIL).toBe(
      "Reactivate this membership before setting a tablet PIN.",
    );
    expect(PIN_RESET_OWNER_DETAIL).toBe("Farm owners cannot sign in with a tablet PIN.");
  });

  it.each(["en", "te"] as const)("maps each detail to its own sentence (%s)", (language) => {
    const t = tFor(language);
    for (const [detail, key] of CASES) {
      const mapped = mapServerError(t, detail, 400, null);
      expect(mapped, detail).toBe(translate(language, key));
      expect(mapped, detail).not.toBe(detail);
    }
    expect(translate(language, "serverErrors.pinMembershipInactive")).not.toBe(
      translate(language, "serverErrors.pinFarmOwner"),
    );
  });

  it("speaks Telugu on a Telugu screen", () => {
    const t = tFor("te");
    expect(mapServerError(t, PIN_RESET_INACTIVE_DETAIL, 400, null)).toBe(
      "ఈ కార్మికుని డీయాక్టివేట్ చేశారు. ముందు వారిని యాక్టివేట్ చేసి, తర్వాత టాబ్లెట్ పిన్ పెట్టండి.",
    );
    expect(mapServerError(t, PIN_RESET_OWNER_DETAIL, 400, null)).toBe(
      "ఫారం యజమాని పాస్‌వర్డ్‌తోనే ప్రవేశిస్తారు, టాబ్లెట్ పిన్‌తో కాదు.",
    );
  });

  it("names the button the owner taps to reactivate, in both languages", () => {
    // The refusal sends the owner to the row's Activate button.
    expect(translate("en", "serverErrors.pinMembershipInactive")).toContain("Activate them");
    expect(translate("te", "serverErrors.pinMembershipInactive")).toContain(
      translate("te", "team.actions.activate").replace(" చేయండి", ""),
    );
  });
});
