/**
 * ui-bug-01 (F8): the refusals of the owner's Team-page notice read in the
 * owner's language. Each byte-exact detail from POST
 * /api/team/role-changes/{notice_id}/dismiss (backend api/team.py) maps to
 * its own sentence and beats the generic 404, 403 and LIFECYCLE_CONFLICT
 * answers; Give back's stale 409 keeps the stale-state sentence.
 */

import { describe, expect, it } from "vitest";

import { translate, type MessageKey } from "@/lib/i18n";

import {
  mapServerError,
  ROLE_CHANGE_NOTICE_NOT_FOUND_DETAIL,
  ROLE_CHANGE_NOTICE_SETTLED_DETAIL,
  ROLE_CHANGE_OWNER_ONLY_DETAIL,
} from "./server-error-phrases";

type Lang = "en" | "te";

function tFor(language: Lang) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const CASES: readonly [string, number, string | null, MessageKey, MessageKey][] = [
  [
    ROLE_CHANGE_NOTICE_NOT_FOUND_DETAIL,
    404,
    null,
    "serverErrors.roleChangeNoticeClosed",
    "common.somethingWentWrong",
  ],
  [
    ROLE_CHANGE_NOTICE_SETTLED_DETAIL,
    409,
    "LIFECYCLE_CONFLICT",
    "serverErrors.roleChangeNoticeClosed",
    "serverErrors.lifecycleConflict",
  ],
  [
    ROLE_CHANGE_OWNER_ONLY_DETAIL,
    403,
    "PERMISSION_DENIED",
    "serverErrors.roleChangeOwnerOnly",
    "serverErrors.permissionDenied",
  ],
];

describe("the role-change notice's refusals (ui-bug-01)", () => {
  it("pins the backend's exact wording", () => {
    expect(ROLE_CHANGE_NOTICE_NOT_FOUND_DETAIL).toBe("Role-change notice not found.");
    expect(ROLE_CHANGE_NOTICE_SETTLED_DETAIL).toBe(
      "This role-change notice was already answered or no longer applies.",
    );
    expect(ROLE_CHANGE_OWNER_ONLY_DETAIL).toBe(
      "Only the farm owner can answer role-change notices.",
    );
  });

  it.each(["en", "te"] as const)("maps each detail to its own sentence (%s)", (language) => {
    const t = tFor(language);
    for (const [detail, status, code, key, generic] of CASES) {
      const mapped = mapServerError(t, detail, status, code);
      expect(mapped, detail).toBe(translate(language, key));
      expect(mapped, detail).not.toBe(translate(language, generic));
      expect(mapped, detail).not.toBe(detail);
    }
  });

  it("speaks Telugu on a Telugu screen", () => {
    const t = tFor("te");
    expect(mapServerError(t, ROLE_CHANGE_NOTICE_SETTLED_DETAIL, 409, "LIFECYCLE_CONFLICT")).toBe(
      "ఈ పాత్ర మార్పుపై ఇప్పటికే నిర్ణయం తీసుకున్నారు, లేదా అది ఇక వర్తించదు. పాత్ర ఇప్పుడు ఎలా ఉందో పేజీ చూపిస్తుంది.",
    );
    expect(mapServerError(t, ROLE_CHANGE_OWNER_ONLY_DETAIL, 403, "PERMISSION_DENIED")).toBe(
      "ఈ పాత్ర మార్పుపై ఫారం యజమాని మాత్రమే నిర్ణయం తీసుకోగలరు.",
    );
  });

  it("keeps Give back's stale 409 on the stale-state sentence", () => {
    for (const language of ["en", "te"] as const) {
      expect(
        mapServerError(
          tFor(language),
          "This role changed since you opened it; refresh before saving.",
          409,
          "STALE_STATE_CONFLICT",
        ),
      ).toBe(translate(language, "serverErrors.staleState"));
    }
  });
});
