/**
 * frontend-02: ApiError carries the refusal's `reason` and `params` (the
 * backend's RFC 9457 extension members) next to `detail` and `code`, so the
 * error mapper can say why a sale or move was refused. Malformed members are
 * dropped rather than trusted: a reason is a non-empty string, and params keep
 * only string, finite-number and string-list values.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFetch, setAccessToken } from "./api-client";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText: `Status ${status}`,
    headers: { "Content-Type": "application/json" },
  });
}

async function refusal(body: unknown, status = 409): Promise<ApiError> {
  vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(status, body));
  const err = await apiFetch("/api/animals").catch((e: unknown) => e);
  expect(err).toBeInstanceOf(ApiError);
  return err as ApiError;
}

describe("ApiError reason and params", () => {
  beforeEach(() => {
    setAccessToken("session-token", 1);
    vi.stubGlobal("fetch", vi.fn());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("keeps the reason and its parameters beside the detail and code", async () => {
    const err = await refusal({
      detail: "Illegal lifecycle transition FOUNDATION → DELIVERY; use the required workflow",
      code: "LIFECYCLE_CONFLICT",
      reason: "ILLEGAL_MOVE",
      params: { from: "FOUNDATION", to: "DELIVERY", allowed: ["BREEDING"] },
    });
    expect(err.detail).toBe(
      "Illegal lifecycle transition FOUNDATION → DELIVERY; use the required workflow",
    );
    expect(err.code).toBe("LIFECYCLE_CONFLICT");
    expect(err.reason).toBe("ILLEGAL_MOVE");
    expect(err.params).toEqual({ from: "FOUNDATION", to: "DELIVERY", allowed: ["BREEDING"] });
  });

  it("keeps a 400 shortage's numbers", async () => {
    const err = await refusal(
      {
        detail: "MAINTENANCE_75_25: need 140.500 kg ready feed, have 3.000 kg",
        reason: "FEED_SHORTAGE",
        params: { recipe_code: "MAINTENANCE_75_25", needed_kg: 140.5, available_kg: 3 },
      },
      400,
    );
    expect(err.code).toBeNull();
    expect(err.reason).toBe("FEED_SHORTAGE");
    expect(err.params).toEqual({
      recipe_code: "MAINTENANCE_75_25",
      needed_kg: 140.5,
      available_kg: 3,
    });
  });

  it("is null for a body without them, as every old response is", async () => {
    const err = await refusal({ detail: "busy", code: "LIFECYCLE_CONFLICT" });
    expect(err.reason).toBeNull();
    expect(err.params).toBeNull();
  });

  it("drops a malformed reason and malformed parameter values", async () => {
    const empty = await refusal({ detail: "x", reason: "", params: { until: "2026-12-15" } });
    expect(empty.reason).toBeNull();
    expect(empty.params).toBeNull();

    const numeric = await refusal({ detail: "x", reason: 7 });
    expect(numeric.reason).toBeNull();

    const mixed = await refusal({
      detail: "x",
      reason: "WITHDRAWAL",
      params: {
        until: "2026-12-15",
        nested: { a: 1 },
        list: ["A", 2],
        nothing: null,
      },
    });
    expect(mixed.reason).toBe("WITHDRAWAL");
    expect(mixed.params).toEqual({ until: "2026-12-15" });

    const listParams = await refusal({ detail: "x", reason: "WITHDRAWAL", params: ["2026-12-15"] });
    expect(listParams.params).toBeNull();
  });
});
