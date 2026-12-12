/**
 * What a failed read of the tablet's name list means (security-02, UI-047).
 *
 * Each failure gets its own words on the tap-your-name screen:
 * - "disabled": the server has tablet sign-in off (ui-bug-09's FEATURE_DISABLED
 *   404). No retry or saved list helps; the screen says so.
 * - "rateLimited": a 429. The wait comes from Retry-After (whole minutes,
 *   rounded up); the saved names show if the tablet has them.
 * - "offline": the request never got an answer (no signal, a timeout), the
 *   server failed (5xx), or the read is waiting for the signal (the browser
 *   knows it is offline). The saved names show, or the screen says they will
 *   load once the tablet is back online.
 * - "other": anything else keeps the generic message with Retry.
 */

import type { FetchStatus } from "@tanstack/react-query";

import { ApiError } from "@/lib/api-client";
import { isFeatureDisabledError } from "@/lib/capabilities";

export type RosterFailure =
  | { kind: "disabled" }
  | { kind: "rateLimited"; minutes: number }
  | { kind: "offline" }
  | { kind: "other" };

/** The server's auth window (300 s) when a 429 carries no usable Retry-After:
 * the edge's own 429 also says 300. */
const DEFAULT_WAIT_MINUTES = 5;

export function retryAfterMinutes(seconds: number | null): number {
  if (seconds === null || !Number.isFinite(seconds) || seconds <= 0) return DEFAULT_WAIT_MINUTES;
  return Math.max(1, Math.ceil(seconds / 60));
}

export function classifyRosterFailure(error: unknown): RosterFailure {
  if (isFeatureDisabledError(error)) return { kind: "disabled" };
  if (error instanceof ApiError) {
    if (error.status === 429) {
      return { kind: "rateLimited", minutes: retryAfterMinutes(error.retryAfterSeconds) };
    }
    return error.status >= 500 ? { kind: "offline" } : { kind: "other" };
  }
  // A TypeError (no network), an AbortError (the request timed out): the
  // request never reached the server.
  return { kind: "offline" };
}

/** The name list's read as TanStack Query reports it. */
export type RosterRead = {
  isError: boolean;
  error: unknown;
  isPending: boolean;
  fetchStatus: FetchStatus;
};

/**
 * Why a read with no names in hand has none to show, or null while it is on
 * its way. A read that waits for the signal counts as no signal. With the
 * browser offline, TanStack Query pauses the read (or its retry) instead of
 * failing it, and resumes it by itself once the signal is back: a paused
 * read is pending with no error, so on its own it would read as "Loading…"
 * for as long as the signal is gone. A shed tablet that lost its signal and
 * came back to the names after End shift is in exactly that state. The
 * worker board treats a paused read the same way (use-permissions
 * waitingForNetwork, ui-bug-02-fu).
 */
export function rosterReadFailure(read: RosterRead): RosterFailure | null {
  if (read.isError) return classifyRosterFailure(read.error);
  return read.isPending && read.fetchStatus === "paused" ? { kind: "offline" } : null;
}

/** The same words on screen: the same kind and, for a 429, the same wait. */
export function sameRosterFailure(a: RosterFailure, b: RosterFailure): boolean {
  if (a.kind !== b.kind) return false;
  return a.kind !== "rateLimited" || (b.kind === "rateLimited" && a.minutes === b.minutes);
}
