/**
 * What a read of the tablet's name list says when it has no names to show
 * (security-02, UI-047).
 *
 * A read that waits for the signal is no signal: with the browser offline
 * TanStack Query pauses the read instead of failing it, so it is pending with
 * no error. Without this rule the screen said "Loading…" for as long as the
 * signal was gone.
 */

import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api-client";
import {
  classifyRosterFailure,
  rosterReadFailure,
  sameRosterFailure,
  type RosterFailure,
  type RosterRead,
} from "@/lib/roster-failure";

const pending = (fetchStatus: RosterRead["fetchStatus"]): RosterRead => ({
  isError: false,
  error: null,
  isPending: true,
  fetchStatus,
});

describe("rosterReadFailure", () => {
  it("reads a read waiting for the signal as no signal", () => {
    expect(rosterReadFailure(pending("paused"))).toEqual({ kind: "offline" });
  });

  it("has nothing to say while the read is on its way or has not started", () => {
    expect(rosterReadFailure(pending("fetching"))).toBeNull();
    // A tablet with no farm keeps the read switched off.
    expect(rosterReadFailure(pending("idle"))).toBeNull();
  });

  it("classifies a failed read the way classifyRosterFailure does", () => {
    const cases: unknown[] = [
      new TypeError("Failed to fetch"),
      new ApiError(503, "Service unavailable"),
      new ApiError(429, "Too many attempts", [], "RATE_LIMITED", 61),
      new ApiError(404, "Worker roster is disabled.", [], "FEATURE_DISABLED"),
      new ApiError(400, "Bad request"),
    ];
    for (const error of cases) {
      expect(
        rosterReadFailure({ isError: true, error, isPending: false, fetchStatus: "idle" }),
      ).toEqual(classifyRosterFailure(error));
    }
    expect(
      rosterReadFailure({
        isError: true,
        error: new ApiError(429, "Too many attempts", [], "RATE_LIMITED", 61),
        isPending: false,
        fetchStatus: "idle",
      }),
    ).toEqual({ kind: "rateLimited", minutes: 2 });
  });
});

describe("sameRosterFailure", () => {
  const offline: RosterFailure = { kind: "offline" };
  const waitTwo: RosterFailure = { kind: "rateLimited", minutes: 2 };

  it("matches the same words on screen", () => {
    expect(sameRosterFailure(offline, { kind: "offline" })).toBe(true);
    expect(sameRosterFailure(waitTwo, { kind: "rateLimited", minutes: 2 })).toBe(true);
    expect(sameRosterFailure({ kind: "disabled" }, { kind: "disabled" })).toBe(true);
  });

  it("tells a different kind or a different wait apart", () => {
    expect(sameRosterFailure(offline, waitTwo)).toBe(false);
    expect(sameRosterFailure(waitTwo, offline)).toBe(false);
    expect(sameRosterFailure(waitTwo, { kind: "rateLimited", minutes: 5 })).toBe(false);
    expect(sameRosterFailure(offline, { kind: "other" })).toBe(false);
  });
});
