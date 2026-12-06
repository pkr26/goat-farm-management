/**
 * frontend-02 (UI-025, UI-017): a refusal's reason code and parameters
 * become the catalog sentence, in English and Telugu.
 *
 * Every herd refusal arrives as 409 LIFECYCLE_CONFLICT, and the family code
 * mapped to "refresh and try again": a sale blocked by a medicine withdrawal
 * lost its date and its cause, and the owner retried a sale that could never
 * succeed. The backend now sends RFC 9457 extension members `reason` and
 * `params` beside `code`; mapServerError reads the reason first (dates through
 * the farm date formatter, pens through enumLabel, recipes through the page's
 * recipe label), then the pinned phrases, then the family code.
 *
 * WCAG 2.2 SC 3.3.1 (Error Identification) and SC 3.3.3 (Error Suggestion).
 */

import { afterEach, describe, expect, it } from "vitest";

import { getActiveLanguage, setActiveLanguage } from "@/lib/active-language";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { translate, type MessageKey } from "@/lib/i18n";
import { formatPersistedKg } from "@/lib/persisted-numbers";
import { mapServerError, mapWorkerServerError } from "@/lib/server-error-phrases";

type Language = "en" | "te";

function inLanguage(language: Language) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const initialLanguage = getActiveLanguage();

afterEach(() => {
  setActiveLanguage(initialLanguage);
});

const WITHDRAWAL_DETAIL = "Sale/cull is blocked by medicine withdrawal through 2026-12-15";
const LANGUAGES: Language[] = ["en", "te"];

describe.each(LANGUAGES)("reason codes in %s", (language) => {
  const t = inLanguage(language);

  it("WITHDRAWAL names the last withdrawal day through the farm date formatter", () => {
    setActiveLanguage(language);
    const mapped = mapServerError(t, WITHDRAWAL_DETAIL, 409, "LIFECYCLE_CONFLICT", {
      reason: "WITHDRAWAL",
      params: { until: "2026-12-15" },
    });
    expect(mapped).toBe(
      translate(language, "serverErrors.withdrawal", { until: formatDate("2026-12-15", language) }),
    );
    expect(mapped).toContain(formatDate("2026-12-15", language));
    expect(mapped).not.toBe(translate(language, "serverErrors.lifecycleConflict"));
    expect(mapped).not.toMatch(/[{}]|2026-12-15|Sale\/cull/);
  });

  it("MOVEMENT_RESTRICTED says to record a health clearance first", () => {
    setActiveLanguage(language);
    expect(
      mapServerError(t, "anything", 409, "LIFECYCLE_CONFLICT", { reason: "MOVEMENT_RESTRICTED" }),
    ).toBe(translate(language, "serverErrors.movementRestricted"));
  });

  it("IN_QUARANTINE names the batch release date", () => {
    setActiveLanguage(language);
    const mapped = mapServerError(t, "anything", 409, "LIFECYCLE_CONFLICT", {
      reason: "IN_QUARANTINE",
      params: { release_date: "2027-01-19" },
    });
    expect(mapped).toBe(
      translate(language, "serverErrors.inQuarantine", {
        release_date: formatDate("2027-01-19", language),
      }),
    );
    expect(mapped).not.toMatch(/[{}]|2027-01-19/);
  });

  it("IN_QUARANTINE without a date says to move the goat out of quarantine first", () => {
    setActiveLanguage(language);
    expect(
      mapServerError(t, "anything", 409, "LIFECYCLE_CONFLICT", { reason: "IN_QUARANTINE" }),
    ).toBe(translate(language, "serverErrors.inQuarantinePen"));
  });

  it("NOT_PREGNANT says the doe has no live pregnancy", () => {
    setActiveLanguage(language);
    expect(
      mapServerError(t, "Pregnancy movement requires a live pregnancy", 409, "LIFECYCLE_CONFLICT", {
        reason: "NOT_PREGNANT",
      }),
    ).toBe(translate(language, "serverErrors.notPregnant"));
  });

  it("ILLEGAL_MOVE names the pens through enumLabel and lists the allowed ones", () => {
    setActiveLanguage(language);
    const mapped = mapServerError(t, "Illegal lifecycle transition", 409, "LIFECYCLE_CONFLICT", {
      reason: "ILLEGAL_MOVE",
      params: { from: "QUARANTINE", to: "DELIVERY", allowed: ["FOUNDATION", "FEMALE_KIDS"] },
    });
    expect(mapped).toBe(
      translate(language, "serverErrors.illegalMove", {
        from: enumLabel("bucket", "QUARANTINE", language),
        to: enumLabel("bucket", "DELIVERY", language),
        allowed: [
          enumLabel("bucket", "FOUNDATION", language),
          enumLabel("bucket", "FEMALE_KIDS", language),
        ].join(", "),
      }),
    );
    expect(mapped).not.toMatch(/[{}]|QUARANTINE|FEMALE_KIDS/);
  });

  it("ILLEGAL_MOVE with no pen reachable by hand says so instead of an empty list", () => {
    setActiveLanguage(language);
    const mapped = mapServerError(t, "Illegal lifecycle transition", 409, "LIFECYCLE_CONFLICT", {
      reason: "ILLEGAL_MOVE",
      params: { from: "DELIVERY", to: "BREEDING", allowed: [] },
    });
    expect(mapped).toBe(
      translate(language, "serverErrors.illegalMoveNoneAllowed", {
        from: enumLabel("bucket", "DELIVERY", language),
        to: enumLabel("bucket", "BREEDING", language),
      }),
    );
  });

  it("FEED_SHORTAGE names the mix through the recipe label and both kg", () => {
    setActiveLanguage(language);
    const mapped = mapServerError(
      t,
      "MAINTENANCE_75_25: need 140.500 kg ready feed, have 3.000 kg",
      400,
      null,
      {
        reason: "FEED_SHORTAGE",
        params: { recipe_code: "MAINTENANCE_75_25", needed_kg: 140.5, available_kg: 3 },
        recipeLabel: (code) => (code === "MAINTENANCE_75_25" ? "Maintenance 75:25" : code),
      },
    );
    expect(mapped).toBe(
      translate(language, "serverErrors.feedShortage", {
        mix: "Maintenance 75:25",
        available: formatPersistedKg(3),
        needed: formatPersistedKg(140.5),
      }),
    );
    expect(mapped).not.toMatch(/[{}]|MAINTENANCE_75_25|ready feed/);
  });

  it("OWNER_DELETE_BLOCKED says to transfer ownership first", () => {
    setActiveLanguage(language);
    expect(
      mapServerError(
        t,
        "Account deletion is unavailable while this account owns a farm; transfer ownership to a password-enabled active team member first.",
        409,
        "LIFECYCLE_CONFLICT",
        { reason: "OWNER_DELETE_BLOCKED" },
      ),
    ).toBe(translate(language, "serverErrors.ownerDeleteBlocked"));
  });

  it("an unknown reason falls back to the family message", () => {
    setActiveLanguage(language);
    expect(
      mapServerError(t, "Weaning is blocked by a movement hold", 409, "LIFECYCLE_CONFLICT", {
        reason: "SOME_FUTURE_REASON",
        params: { x: "1" },
      }),
    ).toBe(translate(language, "serverErrors.lifecycleConflict"));
  });
});

describe("reason parameters the sentence cannot use", () => {
  it.each([
    ["a missing date", { reason: "WITHDRAWAL", params: null }],
    ["a malformed date", { reason: "WITHDRAWAL", params: { until: "15-12-2026" } }],
    ["a number for the date", { reason: "WITHDRAWAL", params: { until: 20261215 } }],
    ["a missing pen", { reason: "ILLEGAL_MOVE", params: { to: "DELIVERY", allowed: [] } }],
    ["a missing kg", { reason: "FEED_SHORTAGE", params: { recipe_code: "X", needed_kg: 3 } }],
  ])("%s falls back to the family message, never a broken sentence", (_label, context) => {
    setActiveLanguage("en");
    const mapped = mapServerError(inLanguage("en"), "some detail", 409, "LIFECYCLE_CONFLICT", context);
    expect(mapped).toBe(translate("en", "serverErrors.lifecycleConflict"));
  });

  it("a reason beats a byte-pinned phrase and the code", () => {
    // A pinned phrase would otherwise win: the reason is the more specific
    // answer, since the server chose it for this refusal.
    expect(
      mapServerError((key) => key, "Task is not pending", 409, "LIFECYCLE_CONFLICT", {
        reason: "MOVEMENT_RESTRICTED",
      }),
    ).toBe("serverErrors.movementRestricted");
  });

  it("without a reason every existing mapping is unchanged", () => {
    expect(mapServerError((key) => key, "Task is not pending", 409, "LIFECYCLE_CONFLICT")).toBe(
      "serverErrors.taskNotPending",
    );
    expect(mapServerError((key) => key, "Weaning blocked", 409, "LIFECYCLE_CONFLICT", {})).toBe(
      "serverErrors.lifecycleConflict",
    );
    expect(mapServerError((key) => key, "Completely unmapped", 500, undefined)).toBe(
      "Completely unmapped",
    );
  });

  it("the real owner-deletion body maps to the transfer sentence (fe-auth-pages-shell-2)", () => {
    // The old fixture had no code and other wording, so it passed while the
    // real {detail, code} body showed "refresh and try again".
    expect(
      mapServerError(
        (key) => key,
        "Account deletion is unavailable while this account owns a farm; transfer ownership to a password-enabled active team member first.",
        409,
        "LIFECYCLE_CONFLICT",
        { reason: "OWNER_DELETE_BLOCKED" },
      ),
    ).toBe("serverErrors.ownerDeleteBlocked");
  });
});

describe.each(LANGUAGES)("the worker board's refusal sentence in %s", (language) => {
  const t = inLanguage(language);

  it("an unknown 409 detail is the localized sentence with E409, never the English", () => {
    setActiveLanguage(language);
    const mapped = mapWorkerServerError(
      t,
      "Weaning is blocked by a movement hold",
      409,
      "LIFECYCLE_CONFLICT",
    );
    expect(mapped).toBe(translate(language, "worker.unknownError", { code: "E409" }));
    expect(mapped).not.toContain("Weaning");
    expect(mapped).not.toBe(translate(language, "serverErrors.lifecycleConflict"));
  });

  it("an unknown code-less 400 detail carries E400", () => {
    setActiveLanguage(language);
    expect(mapWorkerServerError(t, "skip_reason is too long", 400, null)).toBe(
      translate(language, "worker.unknownError", { code: "E400" }),
    );
  });

  it("known sentences, reasons and non-lifecycle family codes keep their own words", () => {
    setActiveLanguage(language);
    expect(mapWorkerServerError(t, "Task is not pending", 409, "LIFECYCLE_CONFLICT")).toBe(
      translate(language, "serverErrors.taskNotPending"),
    );
    expect(
      mapWorkerServerError(t, "x", 409, "LIFECYCLE_CONFLICT", { reason: "MOVEMENT_RESTRICTED" }),
    ).toBe(translate(language, "serverErrors.movementRestricted"));
    expect(mapWorkerServerError(t, "Not allowed", 403, "PERMISSION_DENIED")).toBe(
      translate(language, "serverErrors.permissionDenied"),
    );
    expect(mapWorkerServerError(t, "D-12 is already sold.", 409, "LIFECYCLE_CONFLICT")).toBe(
      translate(language, "serverErrors.alreadyTerminal"),
    );
  });
});
