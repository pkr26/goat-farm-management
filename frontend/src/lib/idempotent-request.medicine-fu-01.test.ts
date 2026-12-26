/**
 * medicine-fu-01 (F15): a tick recount and its void close a duty and may
 * record a failure, so both posts carry an Idempotency-Key, and an ambiguous
 * network retry replays with the same key. Reading a check never does.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch, setAccessToken, setCurrentFarmId } from "./api-client";
import { clearIdempotencyRequestState, isIdempotencyProtectedMutation } from "./idempotent-request";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("the tick recheck routes' idempotency", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    window.sessionStorage.clear();
    setAccessToken("access-token");
    setCurrentFarmId("17");
    clearIdempotencyRequestState();
  });

  afterEach(async () => {
    clearIdempotencyRequestState();
    setAccessToken(null);
    setCurrentFarmId(null);
    fetchMock.mockReset();
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  it("protects the recount and its void, never a read or another path", () => {
    expect(isIdempotencyProtectedMutation("/api/health/tick-checks/12/recheck", "POST")).toBe(true);
    expect(isIdempotencyProtectedMutation("/api/health/tick-checks/12/recheck/void", "POST")).toBe(true);
    expect(isIdempotencyProtectedMutation("/api/health/tick-checks/12/recheck", "GET")).toBe(false);
    expect(isIdempotencyProtectedMutation("/api/health/tick-checks/12", "GET")).toBe(false);
    expect(isIdempotencyProtectedMutation("/api/health/tick-checks", "POST")).toBe(false);
    expect(isIdempotencyProtectedMutation("/api/health/tick-checks/abc/recheck", "POST")).toBe(false);
    expect(isIdempotencyProtectedMutation("/api/health/tick-checks/12/recheck/other", "POST")).toBe(false);
  });

  it("sends the key, and reuses it on the automatic retry of a network failure", async () => {
    const keys: string[] = [];
    fetchMock.mockImplementation(async (_input, init) => {
      keys.push(new Headers(init?.headers).get("Idempotency-Key") ?? "");
      if (keys.length === 1) throw new TypeError("connection reset");
      return jsonResponse(200, { id: 12 });
    });
    await apiFetch("/api/health/tick-checks/12/recheck", {
      method: "POST",
      body: JSON.stringify({ goats: [{ animal_id: 1, ticks: 0 }] }),
    });
    expect(keys).toHaveLength(2);
    expect(keys[0]).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
    expect(keys[1]).toBe(keys[0]);
  });
});
