/**
 * frontend-02, independent tester: the refusal reason reaches the user as a
 * whole, correct sentence or not at all.
 *
 * The implementer's suite pins one well-formed body per reason. These cases
 * aim at what it leaves open:
 * - the real wire path (apiFetch → ApiError → mapServerError) for the
 *   backend's exact bodies, in English and Telugu;
 * - a parameter the sentence cannot use (an impossible date, a non-string
 *   pen, a negative or string kg) falls back to the family sentence and
 *   never shows a half-filled sentence or the "move it out by hand" variant;
 * - no reason sentence ever leaves a {placeholder} unfilled;
 * - the worker variant never answers with "refresh and try again" or the
 *   server's English, and keeps every family sentence it can act on.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getActiveLanguage, setActiveLanguage } from "@/lib/active-language";
import { ApiError, apiFetch, setAccessToken } from "@/lib/api-client";
import { enumLabel } from "@/lib/enum-labels";
import { formatDate } from "@/lib/format";
import { translate, type MessageKey } from "@/lib/i18n";
import { formatPersistedKg } from "@/lib/persisted-numbers";
import {
  mapServerError,
  mapWorkerServerError,
  serverReasonMessage,
  type ServerErrorParams,
} from "@/lib/server-error-phrases";

type Language = "en" | "te";
const LANGUAGES: Language[] = ["en", "te"];

function inLanguage(language: Language) {
  return (key: MessageKey, vars?: Record<string, string | number>) =>
    translate(language, key, vars);
}

const initialLanguage = getActiveLanguage();

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText: `Status ${status}`,
    headers: { "Content-Type": "application/json" },
  });
}

async function refusal(body: unknown, status: number): Promise<ApiError> {
  vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(status, body));
  const err = await apiFetch("/api/animals/7/status", { method: "POST", body: "{}" }).catch(
    (e: unknown) => e,
  );
  expect(err).toBeInstanceOf(ApiError);
  return err as ApiError;
}

beforeEach(() => {
  setAccessToken("session-token", 1);
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
  setActiveLanguage(initialLanguage);
});

describe.each(LANGUAGES)("the backend's exact bodies through apiFetch (%s)", (language) => {
  const t = inLanguage(language);

  it("a sale inside withdrawal names the localized last day, not the family sentence", async () => {
    setActiveLanguage(language);
    const err = await refusal(
      {
        detail: "Sale/cull is blocked by medicine withdrawal through 2026-12-03",
        code: "LIFECYCLE_CONFLICT",
        reason: "WITHDRAWAL",
        params: { until: "2026-12-03" },
      },
      409,
    );
    const mapped = mapServerError(t, err.detail, err.status, err.code, err);
    expect(mapped).toBe(
      translate(language, "serverErrors.withdrawal", { until: formatDate("2026-12-03", language) }),
    );
    expect(mapped).not.toContain("2026-12-03");
    expect(mapped).not.toBe(translate(language, "serverErrors.lifecycleConflict"));
  });

  it("a shortage 400 (no family code) names the mix and both kg", async () => {
    setActiveLanguage(language);
    const err = await refusal(
      {
        detail: "MAINTENANCE_75_25: need 12.125 kg ready feed, have 10.250 kg",
        reason: "FEED_SHORTAGE",
        params: { recipe_code: "MAINTENANCE_75_25", needed_kg: 12.125, available_kg: 10.25 },
      },
      400,
    );
    expect(err.code).toBeNull();
    const recipeLabel = (code: string) => (code === "MAINTENANCE_75_25" ? "Maintenance 75:25" : code);
    const mapped = mapServerError(t, err.detail, err.status, err.code, {
      reason: err.reason,
      params: err.params,
      recipeLabel,
    });
    expect(mapped).toBe(
      translate(language, "serverErrors.feedShortage", {
        mix: "Maintenance 75:25",
        available: formatPersistedKg(10.25),
        needed: formatPersistedKg(12.125),
      }),
    );
    expect(mapped).not.toMatch(/MAINTENANCE_75_25|ready feed/);
  });

  it("an illegal move from a pen with no manual exit says so, with localized pens", async () => {
    setActiveLanguage(language);
    const err = await refusal(
      {
        detail:
          "Illegal lifecycle transition RECOVERY → BREEDING; use the required breeding, health, kidding or quarantine workflow",
        code: "LIFECYCLE_CONFLICT",
        reason: "ILLEGAL_MOVE",
        params: { from: "RECOVERY", to: "BREEDING", allowed: [] },
      },
      409,
    );
    // An empty allowed list is still a list: the client keeps it.
    expect(err.params).toEqual({ from: "RECOVERY", to: "BREEDING", allowed: [] });
    const mapped = mapServerError(t, err.detail, err.status, err.code, err);
    expect(mapped).toBe(
      translate(language, "serverErrors.illegalMoveNoneAllowed", {
        from: enumLabel("bucket", "RECOVERY", language),
        to: enumLabel("bucket", "BREEDING", language),
      }),
    );
    expect(mapped).not.toMatch(/Allowed: \.|అనుమతించినవి: \./);
  });

  it("two allowed pens are both named, localized, in the server's order", async () => {
    setActiveLanguage(language);
    const err = await refusal(
      {
        detail: "Illegal lifecycle transition FEMALE_KIDS → RESTING; use the required workflow",
        code: "LIFECYCLE_CONFLICT",
        reason: "ILLEGAL_MOVE",
        params: { from: "FEMALE_KIDS", to: "RESTING", allowed: ["FOUNDATION", "BREEDING"] },
      },
      409,
    );
    expect(mapServerError(t, err.detail, err.status, err.code, err)).toBe(
      translate(language, "serverErrors.illegalMove", {
        from: enumLabel("bucket", "FEMALE_KIDS", language),
        to: enumLabel("bucket", "RESTING", language),
        allowed: [
          enumLabel("bucket", "FOUNDATION", language),
          enumLabel("bucket", "BREEDING", language),
        ].join(", "),
      }),
    );
  });

  it("the owner's blocked deletion says to transfer the farm first", async () => {
    setActiveLanguage(language);
    const err = await refusal(
      {
        detail:
          "Account deletion is unavailable while this account owns a farm; transfer ownership to a password-enabled active team member first.",
        code: "LIFECYCLE_CONFLICT",
        reason: "OWNER_DELETE_BLOCKED",
      },
      409,
    );
    expect(mapServerError(t, err.detail, err.status, err.code, err)).toBe(
      translate(language, "serverErrors.ownerDeleteBlocked"),
    );
  });
});

describe.each(LANGUAGES)("parameters a sentence cannot use fall back (%s)", (language) => {
  const t = inLanguage(language);
  const family = translate(language, "serverErrors.lifecycleConflict");
  const map = (reason: string, params: ServerErrorParams | null) =>
    mapServerError(t, "some English detail", 409, "LIFECYCLE_CONFLICT", { reason, params });

  it("an impossible or non-ISO withdrawal date gives the family sentence", () => {
    setActiveLanguage(language);
    expect(map("WITHDRAWAL", { until: "2026-02-30" })).toBe(family);
    expect(map("WITHDRAWAL", { until: "15 Dec" })).toBe(family);
    expect(map("WITHDRAWAL", { until: 20261215 })).toBe(family);
    expect(map("WITHDRAWAL", null)).toBe(family);
  });

  it("an unreadable release date is not taken for the batchless 'move it out' case", () => {
    setActiveLanguage(language);
    const moveOut = translate(language, "serverErrors.inQuarantinePen");
    for (const params of [{ release_date: "2026-13-01" }, { release_date: "" }, { release_date: 7 }]) {
      const mapped = map("IN_QUARANTINE", params);
      expect(mapped).toBe(family);
      expect(mapped).not.toBe(moveOut);
    }
    // A body with no release date at all is the batchless goat.
    expect(map("IN_QUARANTINE", null)).toBe(moveOut);
  });

  it("an illegal move with a missing pen or a non-list allowed gives the family sentence", () => {
    setActiveLanguage(language);
    expect(map("ILLEGAL_MOVE", { to: "DELIVERY", allowed: ["BREEDING"] })).toBe(family);
    expect(map("ILLEGAL_MOVE", { from: "", to: "DELIVERY", allowed: ["BREEDING"] })).toBe(family);
    expect(map("ILLEGAL_MOVE", { from: "FOUNDATION", to: "DELIVERY", allowed: "BREEDING" })).toBe(
      family,
    );
    expect(map("ILLEGAL_MOVE", { from: "FOUNDATION", to: "DELIVERY" })).toBe(family);
  });

  it("a shortage with a negative, string or missing kg is no shortage sentence", () => {
    setActiveLanguage(language);
    const shortage = (params: ServerErrorParams) =>
      serverReasonMessage(t, { reason: "FEED_SHORTAGE", params });
    expect(shortage({ recipe_code: "X", needed_kg: -1, available_kg: 0 })).toBeNull();
    expect(shortage({ recipe_code: "X", needed_kg: "14", available_kg: 3 })).toBeNull();
    expect(shortage({ recipe_code: "X", available_kg: 3 })).toBeNull();
    expect(shortage({ recipe_code: "", needed_kg: 14, available_kg: 3 })).toBeNull();
    // Without the page's recipe catalog the code itself names the mix.
    expect(shortage({ recipe_code: "GROWER_X", needed_kg: 14, available_kg: 0 })).toBe(
      translate(language, "serverErrors.feedShortage", {
        mix: "GROWER_X",
        available: formatPersistedKg(0),
        needed: formatPersistedKg(14),
      }),
    );
  });

  it("serverReasonMessage is null without a reason or for an unknown one", () => {
    setActiveLanguage(language);
    expect(serverReasonMessage(t, {})).toBeNull();
    expect(serverReasonMessage(t, { reason: null, params: { until: "2026-12-15" } })).toBeNull();
    expect(serverReasonMessage(t, { reason: "CLOSE_KIN" })).toBeNull();
  });
});

describe.each(LANGUAGES)("every reason sentence is whole (%s)", (language) => {
  const t = inLanguage(language);
  const bodies: Array<{ reason: string; params?: ServerErrorParams }> = [
    { reason: "WITHDRAWAL", params: { until: "2026-12-15" } },
    { reason: "MOVEMENT_RESTRICTED" },
    { reason: "IN_QUARANTINE", params: { release_date: "2027-01-14" } },
    { reason: "IN_QUARANTINE" },
    { reason: "NOT_PREGNANT" },
    { reason: "ILLEGAL_MOVE", params: { from: "FOUNDATION", to: "DELIVERY", allowed: ["BREEDING"] } },
    { reason: "ILLEGAL_MOVE", params: { from: "DELIVERY", to: "BREEDING", allowed: [] } },
    {
      reason: "FEED_SHORTAGE",
      params: { recipe_code: "MAINTENANCE_75_25", needed_kg: 14, available_kg: 3 },
    },
    { reason: "OWNER_DELETE_BLOCKED" },
  ];

  it.each(bodies.map((body) => [body.reason, body] as const))(
    "%s leaves no placeholder, raw code or ISO date and is not the family sentence",
    (_name, body) => {
      setActiveLanguage(language);
      const mapped = mapServerError(t, "English detail", 409, "LIFECYCLE_CONFLICT", body);
      expect(mapped).not.toMatch(/[{}]/);
      expect(mapped).not.toMatch(/\d{4}-\d{2}-\d{2}/);
      expect(mapped).not.toMatch(/\b(FOUNDATION|DELIVERY|BREEDING|PREGNANCY_LATE|QUARANTINE)\b/);
      expect(mapped).not.toBe(translate(language, "serverErrors.lifecycleConflict"));
      expect(mapped).not.toBe("English detail");
    },
  );
});

describe.each(LANGUAGES)("the worker board's sentence (%s)", (language) => {
  const t = inLanguage(language);

  it("a reason whose parameters cannot be used is E409, never 'refresh and try again'", () => {
    setActiveLanguage(language);
    const mapped = mapWorkerServerError(t, "Sale/cull is blocked by medicine withdrawal through ?", 409, "LIFECYCLE_CONFLICT", {
      reason: "WITHDRAWAL",
      params: { until: "soon" },
    });
    expect(mapped).toBe(translate(language, "worker.unknownError", { code: "E409" }));
    expect(mapped).not.toBe(translate(language, "serverErrors.lifecycleConflict"));
    expect(mapped).not.toContain("Sale/cull");
  });

  it("a code-less 404 shows E404, never the English", () => {
    setActiveLanguage(language);
    const mapped = mapWorkerServerError(t, "Task not found", 404, null);
    expect(mapped).toBe(translate(language, "worker.unknownError", { code: "E404" }));
    expect(mapped).not.toContain("Task not found");
  });

  it("the family sentences a worker can act on are kept", () => {
    setActiveLanguage(language);
    expect(mapWorkerServerError(t, "bad", 422, "VALIDATION_ERROR")).toBe(
      translate(language, "serverErrors.validationRejected"),
    );
    expect(mapWorkerServerError(t, "changed", 409, "STALE_STATE_CONFLICT")).toBe(
      translate(language, "serverErrors.staleState"),
    );
    expect(mapWorkerServerError(t, "full", 409, "STANDING_QUOTA_CONFLICT")).toBe(
      translate(language, "serverErrors.quotaExceeded"),
    );
    expect(
      mapWorkerServerError(
        t,
        "Idempotency-Key was already used with a different request",
        409,
        "STALE_STATE_CONFLICT",
      ),
    ).toBe(translate(language, "serverErrors.idempotencyConflict"));
    expect(mapWorkerServerError(t, "This duty is not due yet", 409, "LIFECYCLE_CONFLICT")).toBe(
      translate(language, "serverErrors.notDueYet"),
    );
  });

  it("the manager-side mapper still gives the family sentence where the worker gets E409", () => {
    setActiveLanguage(language);
    expect(mapServerError(t, "Unmapped refusal", 409, "LIFECYCLE_CONFLICT")).toBe(
      translate(language, "serverErrors.lifecycleConflict"),
    );
    // A code-less unknown 409 still passes through on the manager side.
    expect(mapServerError(t, "Unmapped refusal", 409, null)).toBe("Unmapped refusal");
  });
});
