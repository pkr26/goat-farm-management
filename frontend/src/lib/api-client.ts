/**
 * Central fetch wrapper: approved same-origin backend calls (proxied to
 * FastAPI by next.config rewrites), bearer-token auth, X-Farm-Id injection,
 * and a single 401 → /api/auth/refresh retry.
 *
 * The access token lives in memory only (module store) — never localStorage.
 */

import type { TokenOut, UserOut } from "@/api/generated/models";
import {
  isIdempotencyProtectedMutation,
  runIdempotencyProtectedRequest,
} from "@/lib/idempotent-request";
import {
  beginPendingRevocationAttempt,
  clearPendingRevocation,
  readPendingRevocation,
} from "@/lib/pending-revocation";

let accessToken: string | null = null;
let accessTokenActorScope: string | null = null;
let authSessionEpoch = 0;
let teardownClearedEmptyToken = false;
let currentFarmId: string | null = null;
let farmScopeEpoch = 0;
let onAuthFailure: (() => void) | null = null;
const authFailureRegistrations: Array<{ handler: () => void }> = [];
export type RefreshSessionResult = Pick<TokenOut, "access_token" | "user">;

function parseRefreshSessionResult(body: unknown): RefreshSessionResult | null {
  if (typeof body !== "object" || body === null) return null;
  const candidate = body as {
    access_token?: unknown;
    user?: { id?: unknown; email?: unknown; name?: unknown } | null;
  };
  const user = candidate.user;
  if (
    typeof candidate.access_token !== "string" ||
    candidate.access_token.length === 0 ||
    /\s/.test(candidate.access_token) ||
    typeof user !== "object" ||
    user === null ||
    typeof user.id !== "number" ||
    !Number.isSafeInteger(user.id) ||
    user.id <= 0 ||
    typeof user.email !== "string" ||
    (user.name !== null && typeof user.name !== "string")
  ) {
    return null;
  }
  return { access_token: candidate.access_token, user: user as UserOut };
}

let refreshFlight: RefreshFlight | null = null;

/** A JWT's claims, decoded WITHOUT verification: only for local
 *  bookkeeping, never for an authority decision the server does not repeat. */
function unverifiedJwtClaims(token: unknown): Record<string, unknown> | null {
  if (typeof token !== "string" || token === "" || typeof globalThis.atob !== "function") {
    return null;
  }
  const payload = token.split(".")[1];
  if (!payload) return null;
  try {
    const padded = payload.replace(/-/g, "+").replace(/_/g, "/").padEnd(
      Math.ceil(payload.length / 4) * 4,
      "=",
    );
    const parsed: unknown = JSON.parse(globalThis.atob(padded));
    return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

function tokenActorScope(token: string | null): string | null {
  const parsed = unverifiedJwtClaims(token);
  if (parsed === null) return null;
  return typeof parsed.sub === "string" || typeof parsed.sub === "number"
    ? String(parsed.sub)
    : null;
}

export function setAccessToken(
  token: string | null,
  actorScope?: string | number | null,
): void {
  // External token installation/teardown marks a new authenticated session.
  // Same-session refresh writes the rotated token internally without bumping.
  // Even an already signed-out exit supersedes a pending bootstrap refresh.
  const changed = token !== accessToken || token === null;
  teardownClearedEmptyToken = token === null && accessToken === null;
  if (changed) authSessionEpoch += 1;
  accessToken = token;
  const parsedActor =
    actorScope === undefined
      ? tokenActorScope(token)
      : actorScope === null
        ? null
        : String(actorScope);
  // Auth bootstrap deliberately re-applies the token returned by refresh.
  // Preserve refresh's trusted UserOut fallback when an opaque token has no
  // decodable JWT subject and the token itself did not change.
  if (changed || actorScope !== undefined || parsedActor !== null || token === null) {
    accessTokenActorScope = parsedActor;
  }
}

export function setCurrentFarmId(farmId: string | null): void {
  if (farmId !== currentFarmId) farmScopeEpoch += 1;
  currentFarmId = farmId;
}

/** Monotonic ownership boundary for async UI continuations. Requests already
 * on the wire retain their captured X-Farm-Id, but a success callback must not
 * navigate or rewrite UI after the operator has moved to another farm (even
 * if they switch back before the response arrives). */
export function farmScopeEpochValue(): number {
  return farmScopeEpoch;
}

export function setOnAuthFailure(handler: (() => void) | null): () => void {
  if (handler === null) {
    authFailureRegistrations.length = 0;
    onAuthFailure = null;
    return () => {};
  }
  const registration = { handler };
  authFailureRegistrations.push(registration);
  onAuthFailure = handler;
  // Providers can briefly overlap during a root replacement. Removing either
  // registration must leave the newest still-mounted provider active; if the
  // newer tree goes away first, restore the older tree's handler.
  return () => {
    const index = authFailureRegistrations.indexOf(registration);
    if (index === -1) return;
    authFailureRegistrations.splice(index, 1);
    onAuthFailure = authFailureRegistrations.at(-1)?.handler ?? null;
  };
}

/** How long a refresh may take (security-12).
 *
 * POST /api/auth/refresh rotates a one-time cookie. Once the server has
 * rotated it, the old cookie is consumed: presented again after the server's
 * grace (GOATFARM_REFRESH_REUSE_GRACE_SECONDS, 30 s) it revokes the whole
 * session and raises the stolen-session alarm. So a refresh this tab stops
 * listening to may cost the session: if the answer's Set-Cookie arrives after
 * the request was aborted, the browser drops it and keeps the consumed
 * cookie. The caller's wait and the request's lifetime are therefore apart:
 *
 * - callerDeadline: a caller hears "unavailable" this long after the later
 *   of the cookie-lock grant and its own call, if no answer came (10 s, the
 *   old request timeout).
 * - requestHardCap: the request itself runs on, still holding the cookie
 *   lock, until it is answered or this cap aborts it (20 s). A late answer
 *   lands its cookie before any other caller in this tab, or any other tab,
 *   can present the old one (a reload abandons the request; only the
 *   server's grace covers that), and a caller who asks meanwhile waits for
 *   it instead of sending another.
 * - representHardCap: a request never answered (the cap's abort, or a
 *   network error, not a 5xx) is presented again at once, once, still inside
 *   the lock; inside the grace a consumed cookie whose successor is unused
 *   gets that same successor back. The re-present has this cap (10 s).
 *
 * The lock is held about 30 s at most, inside every waiter's 62 s budget,
 * and never longer, even if a fetch ignores its abort. Every request queued
 * behind the flight starts its own lifetime only when it holds the lock
 * (rawFetch's execute, requestLifetimeMs), so a sign-out's logout still gets
 * its full 15 s. The flight sends nothing again once a sign-out is pending.
 * It lets the lock go within the grace counted from its first send; a
 * cookie presented after that, with both answers lost, can already be past
 * the server's grace. A black-holed refresh must not stall this tab, or
 * through the lock every other tab, for ever. A timed-out waiter fails
 * transiently; it never bypasses a holder to race a login or logout
 * response for the shared cookie jar. */
export const REFRESH_TIMING_MS = Object.freeze({
  callerDeadline: 10_000,
  requestHardCap: 20_000,
  representHardCap: 10_000,
});
const AUTH_COOKIE_LOCK_NAME = "goatfarm-auth-refresh";
const AUTH_COOKIE_MUTATION_LOCK_WAIT_TIMEOUT_MS = 62_000;
const REFRESH_LOCK_WAIT_TIMEOUT_MS = AUTH_COOKIE_MUTATION_LOCK_WAIT_TIMEOUT_MS;

/** Requests that can SET the refresh cookie (sign-in, registration, the TOTP
 * exchange, password change, refresh rotation). A cookie-only revocation
 * must never run after one of them has replaced the cookie it means to
 * revoke: it would end the new session instead (security-07). */
let cookieWritesInFlight = 0;
let cookieWritesSettled = 0;

class AuthCookieCoordinationError extends Error {
  constructor(
    message = "Another authentication change is still finishing. Try again shortly.",
  ) {
    super(message);
    this.name = "AuthCookieCoordinationError";
  }
}

// Browsers without Web Locks still need same-realm ordering. Each ticket's
// gate is chained behind its predecessor, while a timed-out ticket releases
// only its own gate; later callers therefore continue waiting for the actual
// holder instead of accidentally entering the critical section beside it.
let localAuthCookieLockTail: Promise<void> = Promise.resolve();

async function waitForAuthCookieTurn(
  turn: Promise<void>,
  timeoutMs: number,
): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([
      turn,
      new Promise<never>((_resolve, reject) => {
        timer = setTimeout(() => reject(new AuthCookieCoordinationError()), timeoutMs);
      }),
    ]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

async function withLocalAuthCookieLock<T>(
  operation: () => Promise<T>,
  timeoutMs: number,
): Promise<T> {
  const predecessor = localAuthCookieLockTail.catch(() => undefined);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  localAuthCookieLockTail = predecessor.then(() => gate);
  try {
    await waitForAuthCookieTurn(predecessor, timeoutMs);
    return await operation();
  } finally {
    release();
  }
}

/** Serialize every response that can set/delete the origin-wide refresh
 * cookie. Holding the lock until fetch resolves is sufficient: response
 * headers (including Set-Cookie) have been processed at that point; body
 * parsing can proceed without owning the cookie critical section.
 *
 * Every participant starts its own request lifetime only once granted
 * (rawFetch's execute, the cookie-only revocation's callback, the refresh
 * flight's caps); the wait itself is bounded by timeoutMs (security-12). */
async function withAuthCookieLock<T>(
  operation: () => Promise<T>,
  timeoutMs: number,
): Promise<T> {
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  if (locks) {
    const waitTimeout = new AbortController();
    const waitTimer = setTimeout(() => waitTimeout.abort(), timeoutMs);
    let granted = false;
    try {
      return await locks.request(
        AUTH_COOKIE_LOCK_NAME,
        { signal: waitTimeout.signal },
        () => {
          granted = true;
          clearTimeout(waitTimer);
          return operation();
        },
      );
    } catch (error) {
      if (granted) throw error;
      if (waitTimeout.signal.aborted) throw new AuthCookieCoordinationError();
      // If the API exists, another tab may already hold this Web Lock. Falling
      // back to an unrelated mutex after a pre-grant rejection would bypass
      // that exclusion and recreate the response-order cookie race. Fail
      // closed; the caller gets a bounded, actionable retry error.
      throw new AuthCookieCoordinationError(
        "Secure authentication coordination is temporarily unavailable. Try again shortly.",
      );
    } finally {
      clearTimeout(waitTimer);
    }
  }
  // FE-1: no Web Locks — the realm-only chain orders this tab, and a pre-Web-Lock
  // BROWSER (pre-2022 Safari) can still race a second tab into replaying the same
  // cookie, which the backend's family revocation answers by killing both sessions. A
  // localStorage polling tier was evaluated and rejected: its wall-clock polling is
  // incompatible with the suite's fake-timer lock tests, and the product's support
  // matrix (evergreen Android Chrome / recent Safari) makes the affected population
  // negligible. Backend replay grace remains the bounded mitigation.
  return withLocalAuthCookieLock(operation, timeoutMs);
}

/** Why a refresh did not produce a session.
 *
 *  "rejected" is the server's authoritative answer — the refresh cookie is
 *  expired, revoked, replayed, or describes a different actor — and is the
 *  only outcome that may destroy local session state. "unavailable" means we
 *  never got that answer (transport failure, timeout, 5xx during a rolling
 *  deploy, or a newer local session superseded this refresh mid-flight — a
 *  destructive reaction there belongs to the newer session's owner, so the
 *  verdict must stay distinguishable from the server's). Collapsing the two
 *  logged the operator out of a session the server still considers valid for
 *  the rest of the refresh cookie's 14-day life, discarding the query cache,
 *  the farm selection and any unsaved dialog state — on one dropped request. */
type RefreshOutcome =
  | { kind: "session"; body: RefreshSessionResult }
  | { kind: "rejected" }
  | { kind: "unavailable" };

/** 408/429 and 5xx are "the server could not answer right now", not "your
 *  session is invalid". Every other non-2xx is treated as authoritative. */
function isTransientRefreshStatus(status: number): boolean {
  return status >= 500 || status === 408 || status === 429;
}

/** One caller waiting on a refresh flight: it hears the flight's answer, or
 *  "unavailable" at its own deadline (REFRESH_TIMING_MS.callerDeadline). */
interface RefreshWaiter {
  timer: ReturnType<typeof setTimeout> | undefined;
  resolve: (outcome: RefreshOutcome) => void;
  reject: (error: unknown) => void;
}

/** One coordinated refresh of a session (security-12): the cookie lock, the
 *  request and at most one re-present, and every caller in this realm that
 *  waits for its answer. The flight outlives a caller who stopped waiting,
 *  so a rotated cookie that arrives late still lands under the lock, and a
 *  caller who asks meanwhile joins it instead of presenting the old cookie. */
interface RefreshFlight {
  readonly epoch: number;
  readonly actorScope: string | null;
  readonly waiters: Set<RefreshWaiter>;
  /** The cookie lock was granted: a waiter's deadline runs from now on. */
  granted: boolean;
  /** The answer is decided: its waiters hear it, and a caller in the same
   *  task shares it instead of waiting. */
  decided: boolean;
  /** What a caller may act on, once the flight has let the lock go. */
  outcome: Promise<RefreshOutcome> | null;
}

/** What one POST /api/auth/refresh came back with. "unanswered": no answer
 *  at all (a network error, or the hard cap's abort), so the server may have
 *  rotated the cookie without this browser storing the new one. */
type RefreshAnswer =
  | { kind: "unanswered" }
  | { kind: "answered"; body: RefreshSessionResult }
  | { kind: "rejected" }
  | { kind: "unavailable" };

type SettledRefreshAnswer = Exclude<RefreshAnswer, { kind: "unanswered" }>;

function armRefreshWaiter(flight: RefreshFlight, waiter: RefreshWaiter): void {
  waiter.timer = setTimeout(() => {
    // Not the server's answer, so "unavailable": the caller keeps its token
    // and reports a transient error. The request runs on under the lock.
    flight.waiters.delete(waiter);
    waiter.resolve({ kind: "unavailable" });
  }, REFRESH_TIMING_MS.callerDeadline);
}

function joinRefreshFlight(flight: RefreshFlight): Promise<RefreshOutcome> {
  // Within the task that decided it, a caller shares the decided answer.
  if (flight.decided && flight.outcome !== null) return flight.outcome;
  return new Promise<RefreshOutcome>((resolve, reject) => {
    const waiter: RefreshWaiter = { timer: undefined, resolve, reject };
    flight.waiters.add(waiter);
    if (flight.granted) armRefreshWaiter(flight, waiter);
  });
}

/** One POST /api/auth/refresh presenting the jar's cookie, aborted at
 *  `hardCapMs`. Its answer is applied later, by decideRefresh. */
async function presentRefreshCookie(
  flight: RefreshFlight,
  hardCapMs: number,
): Promise<RefreshAnswer> {
  // A purely local supersession (new sign-in / clearSession landed mid-flight)
  // is not the server's answer. Report "unavailable" so "rejected" stays
  // exclusively authoritative and no consumer can mistake a newer session's
  // takeover for a verdict it may destroy state on.
  if (authSessionEpoch !== flight.epoch) return { kind: "unavailable" };
  // security-07: a sign-out the server has not heard yet. The cookie in the
  // jar belongs to the account that signed out; refreshing it would sign
  // that account back in. Only the cookie-only revocation may present it.
  // Checked inside the cookie lock, before every request including the
  // re-present, so a refresh queued behind a sign-out that has just failed
  // is refused too. Not the server's verdict, so not "rejected".
  if (readPendingRevocation() !== null) return { kind: "unavailable" };
  const abort = new AbortController();
  let capTimer: ReturnType<typeof setTimeout> | undefined;
  // The cap also ends the wait for a fetch that ignores its abort signal, so
  // no request can keep the cookie lock past it.
  const cap = new Promise<never>((_resolve, reject) => {
    capTimer = setTimeout(() => {
      abort.abort();
      reject(new Error("The refresh request reached its hard cap."));
    }, hardCapMs);
  });
  try {
    let resp: Response;
    try {
      resp = await Promise.race([
        fetch("/api/auth/refresh", {
          method: "POST",
          credentials: "include",
          signal: abort.signal,
        }),
        cap,
      ]);
    } catch {
      // A network error or the cap's abort: the server never answered, or
      // its answer was lost on the way back.
      return { kind: "unanswered" };
    } finally {
      cookieWritesSettled += 1;
    }
    if (!resp.ok) {
      if (isTransientRefreshStatus(resp.status)) return { kind: "unavailable" };
      // FE-2: a non-transient status counts as the server's authoritative "rejected"
      // unless the response announces itself as something other than this API's JSON
      // envelope. Injected captive- portal/proxy pages carry text/html and must not
      // destroy a session the backend still considers valid — those stay "unavailable"
      // (retryable, non-destructive). A bare status with NO content-type (some API
      // gateways) stays authoritative, matching the backend's own minimal 401/403
      // answers.
      const contentType = (resp.headers.get("content-type") ?? "").toLowerCase();
      if (contentType !== "" && !contentType.startsWith("application/json")) {
        return { kind: "unavailable" };
      }
      return { kind: "rejected" };
    }
    // The answer's headers, Set-Cookie included, have landed: a body that
    // never completes (the cap, a dropped stream) is not a lost rotation, so
    // it is "unavailable" below, never re-presented.
    const body = parseRefreshSessionResult(await Promise.race([resp.json(), cap]));
    if (!body) return { kind: "rejected" };
    return { kind: "answered", body };
  } catch {
    // The server's answer could not be read. That is not evidence the
    // session ended, so the caller keeps the installed token.
    return { kind: "unavailable" };
  } finally {
    clearTimeout(capTimer);
  }
}

/** A rotated session answered while a caller still waits: applied exactly as
 *  before security-12. */
function installRefreshedSession(
  flight: RefreshFlight,
  body: RefreshSessionResult,
): RefreshOutcome {
  // Same local-supersession rule as before the request, re-checked now that
  // the body has landed: the rotated token answers a session this caller no
  // longer owns.
  if (authSessionEpoch !== flight.epoch) return { kind: "unavailable" };
  const tokenScope = tokenActorScope(body.access_token);
  const userScope = String(body.user.id);
  if (tokenScope !== null && tokenScope !== userScope) {
    // A refresh response must describe the same actor as the signed token.
    // Otherwise the UI identity and every authenticated API request would
    // immediately diverge even during a signed-out bootstrap.
    setAccessToken(null);
    onAuthFailure?.();
    return { kind: "rejected" };
  }
  const refreshedActorScope = tokenScope ?? userScope;
  if (flight.actorScope !== null && refreshedActorScope !== flight.actorScope) {
    // Another tab replaced the origin-wide refresh cookie with a different
    // account. Never replay the caller's request under that actor while the
    // current React tree still displays the old identity.
    setAccessToken(null);
    onAuthFailure?.();
    return { kind: "rejected" };
  }
  accessToken = body.access_token;
  accessTokenActorScope = refreshedActorScope;
  return { kind: "session", body };
}

/** A rotated session answered after every caller stopped waiting. Its cookie
 *  has landed, which is what holding the lock was for. Its token goes only
 *  into the very session that asked: same epoch and actor, still signed in,
 *  no sign-out waiting to reach the server. Anything else is dropped and
 *  never acted on (no sign-out, no other account): the next refresh hears
 *  the server for itself. */
function installLateSession(
  flight: RefreshFlight,
  body: RefreshSessionResult,
): RefreshOutcome {
  if (
    authSessionEpoch !== flight.epoch ||
    accessToken === null ||
    accessTokenActorScope !== flight.actorScope ||
    readPendingRevocation() !== null
  ) {
    return { kind: "unavailable" };
  }
  const tokenScope = tokenActorScope(body.access_token);
  const userScope = String(body.user.id);
  const refreshedActorScope = tokenScope ?? userScope;
  if (
    (tokenScope !== null && tokenScope !== userScope) ||
    (flight.actorScope !== null && refreshedActorScope !== flight.actorScope)
  ) {
    return { kind: "unavailable" };
  }
  accessToken = body.access_token;
  accessTokenActorScope = refreshedActorScope;
  return { kind: "session", body };
}

/** Decide the flight's answer, once, still inside the lock. Whoever still
 *  waits hears it (their deadlines are disarmed here, synchronously, so none
 *  can fire in between); with nobody waiting it is a late answer. */
function decideRefresh(
  flight: RefreshFlight,
  answer: SettledRefreshAnswer,
): RefreshOutcome {
  flight.decided = true;
  const heard = flight.waiters.size > 0;
  for (const waiter of flight.waiters) clearTimeout(waiter.timer);
  if (answer.kind !== "answered") {
    // A late refusal is nobody's to act on: the next refresh hears it.
    return heard ? answer : { kind: "unavailable" };
  }
  try {
    return heard
      ? installRefreshedSession(flight, answer.body)
      : installLateSession(flight, answer.body);
  } catch {
    // A failing auth-failure handler is not the server's verdict.
    return { kind: "unavailable" };
  }
}

/** The flight under the cookie lock: the request and, if it was never
 *  answered, one re-present. */
async function flyRefresh(flight: RefreshFlight): Promise<RefreshOutcome> {
  let answer = await presentRefreshCookie(flight, REFRESH_TIMING_MS.requestHardCap);
  if (answer.kind === "unanswered") {
    // Never answered: the server may have rotated the cookie while its
    // Set-Cookie was lost with the answer. Present the same cookie again at
    // once, once, still holding the lock: inside the server's grace a
    // consumed cookie whose successor is unused gets that successor back,
    // where a replay after the grace would revoke the session as stolen.
    answer = await presentRefreshCookie(flight, REFRESH_TIMING_MS.representHardCap);
  }
  return decideRefresh(
    flight,
    answer.kind === "unanswered" ? { kind: "unavailable" } : answer,
  );
}

function launchRefreshFlight(flight: RefreshFlight): void {
  // Web Locks coordinates all same-origin tabs/windows. Waiting tabs begin
  // their fetch only after this flight has let the lock go, by which time
  // the rotated httpOnly cookie (if any) has landed, so they present the
  // current cookie rather than replaying the old one. The backend's 30 s
  // replay grace remains the fallback for browsers without Web Locks and
  // for network-level races.
  cookieWritesInFlight += 1;
  const held = withAuthCookieLock(() => {
    flight.granted = true;
    for (const waiter of flight.waiters) armRefreshWaiter(flight, waiter);
    return flyRefresh(flight);
  }, REFRESH_LOCK_WAIT_TIMEOUT_MS);
  const deliver = (hear: (waiter: RefreshWaiter) => void) => {
    cookieWritesInFlight -= 1;
    flight.decided = true;
    for (const waiter of flight.waiters) {
      clearTimeout(waiter.timer);
      hear(waiter);
    }
    flight.waiters.clear();
    // Keep the decided answer for callers in this same task, then free the
    // slot. A newer session's flight in the slot is not this one's to free.
    setTimeout(() => {
      if (refreshFlight === flight) refreshFlight = null;
    }, 0);
  };
  const outcome = held.then(
    (answer) => {
      deliver((waiter) => waiter.resolve(answer));
      return answer;
    },
    (error: unknown): RefreshOutcome => {
      if (error instanceof AuthCookieCoordinationError) {
        // The lock was never granted (a holder past the wait, or no usable
        // lock): not the server's answer.
        const unavailable: RefreshOutcome = { kind: "unavailable" };
        deliver((waiter) => waiter.resolve(unavailable));
        return unavailable;
      }
      // A failure after the grant is a defect, not "try again shortly".
      deliver((waiter) => waiter.reject(error));
      throw error;
    },
  );
  flight.outcome = outcome;
  // Unlike an ignored finally() chain, the two-branch handler cannot mint a
  // second rejected promise if an unexpected lock implementation rejects;
  // a caller who joins in this task still hears the rejection.
  void outcome.then(
    () => undefined,
    () => undefined,
  );
}

/** Shared single-flight refresh, reporting WHY it did not produce a session. */
function refreshSessionOutcome(): Promise<RefreshOutcome> {
  // De-duplicate React/query concurrency inside this JavaScript realm too:
  // every caller of this session waits on its one flight, including a caller
  // who asks after an earlier one's deadline while the request is still out.
  const expectedEpoch = authSessionEpoch;
  const current = refreshFlight;
  if (current !== null && current.epoch === expectedEpoch) {
    return joinRefreshFlight(current);
  }
  const flight: RefreshFlight = {
    epoch: expectedEpoch,
    actorScope: accessTokenActorScope,
    waiters: new Set(),
    granted: false,
    decided: false,
    outcome: null,
  };
  refreshFlight = flight;
  // The first caller waits before the lock is even asked for.
  const joined = joinRefreshFlight(flight);
  launchRefreshFlight(flight);
  return joined;
}

/** Public bootstrap/reauth entry point: the session, or null if there is none.
 *  This collapses "rejected" and "unavailable" together, so a caller that
 *  destroys session state on null would do so on one dropped request. Callers
 *  that act destructively must use refreshSessionDetailed instead. */
export async function refreshSession(): Promise<RefreshSessionResult | null> {
  const outcome = await refreshSessionOutcome();
  return outcome.kind === "session" ? outcome.body : null;
}

export type { RefreshOutcome };

/** Same single-flight refresh, but preserving WHY it produced no session.
 *  Only "rejected" is the server's authoritative "this session is over"; a
 *  caller must never sign the operator out on "unavailable". */
export function refreshSessionDetailed(): Promise<RefreshOutcome> {
  return refreshSessionOutcome();
}

/** The current authenticated-session epoch. Callers that stage a token and
 *  then await a follow-up request compare this before reacting to a failure:
 *  a newer sign-in owns the teardown, so the loser must not run one. */
export function authSessionEpochValue(): number {
  return authSessionEpoch;
}

/** Identity and selection at the point a device write is accepted. Epochs
 * also fence signing back in as the same actor or leaving and returning to
 * the same farm while an asynchronous replay is preparing its request. */
export type RequestScope = {
  actorScope: string;
  farmScope: string;
  sessionEpoch: number;
  farmEpoch: number;
};

export function currentRequestScope(): RequestScope | null {
  if (accessTokenActorScope === null || currentFarmId === null) return null;
  return {
    actorScope: accessTokenActorScope,
    farmScope: currentFarmId,
    sessionEpoch: authSessionEpoch,
    farmEpoch: farmScopeEpoch,
  };
}

/** Cancel an abandoned cookie-free setup grant without altering the current
 * browser session. The bearer may belong to an older response. */
export async function revokeTabletSetupSession(token: string): Promise<void> {
  await fetch("/api/auth/logout-session", {
    method: "POST", credentials: "omit",
    headers: { Authorization: `Bearer ${token}` },
    signal: composeRequestSignal(undefined, REQUEST_TIMEOUT_MS),
  });
}

function assertRequestScope(scope: RequestScope | undefined): void {
  if (scope === undefined) return;
  const live = currentRequestScope();
  if (live === null || Object.keys(scope).some(
    (key) => live[key as keyof RequestScope] !== scope[key as keyof RequestScope],
  )) {
    throw new DOMException("The worker or farm changed before this request.", "AbortError");
  }
}

/** Delta-seconds `Retry-After` parsing (the only form the backend and edge
 * emit). HTTP-date forms and junk answer null — callers fall back to their
 * own cadence rather than blocking forever on an unparseable hint. */
function parseRetryAfterSeconds(value: string | null): number | null {
  if (value === null) return null;
  const seconds = Number(value);
  return Number.isFinite(seconds) && seconds >= 0 ? Math.min(seconds, 3600) : null;
}

/** The values a refusal's sentence needs (frontend-02): ISO dates, pen
 *  codes, kg. Only strings, finite numbers and string lists survive. */
export type ApiErrorParams = Readonly<Record<string, string | number | readonly string[]>>;

export class ApiError extends Error {
  status: number;
  detail: string;
  /** Machine-readable error code: the status-derived classes (401/403/422/
   *  429) and the 409 conflict families (LIFECYCLE_CONFLICT,
   *  STANDING_QUOTA_CONFLICT, STALE_STATE_CONFLICT) — see
   *  server-error-phrases; null when the response carried none (other
   *  statuses, proxy pages). */
  readonly code: string | null;
  /** Why the server refused (frontend-02): a stable reason code such as
   *  WITHDRAWAL or FEED_SHORTAGE, sent only by the refusals that name one;
   *  null otherwise. server-error-phrases turns it into a sentence. */
  readonly reason: string | null;
  /** The reason's parameters (the withdrawal's last day, the pens, the kg);
   *  null when the response carried none. */
  readonly params: ApiErrorParams | null;
  /** Structured FastAPI 422 issues, preserved next to the flattened
   *  `detail` sentence so form surfaces can map them onto their inputs.
   *  Empty for every other error shape/status. */
  readonly validationIssues: ApiValidationIssue[];
  /** Parsed `Retry-After` (delta-seconds form) when the server sent one —
   *  the backend's 429 convention always does. Null otherwise. The offline
   *  queue's drain uses it to back off instead of hammering the throttle
   *  at its fixed cadence. */
  readonly retryAfterSeconds: number | null;

  constructor(
    status: number,
    detail: string,
    validationIssues: ApiValidationIssue[] = [],
    code: string | null = null,
    retryAfterSeconds: number | null = null,
    reason: string | null = null,
    params: ApiErrorParams | null = null,
  ) {
    super(detail);
    this.status = status;
    this.detail = detail;
    this.validationIssues = validationIssues;
    this.code = code;
    this.retryAfterSeconds = retryAfterSeconds;
    this.reason = reason;
    this.params = params;
  }
}

/** The backend's stable error `code` field (string), when present. */
function extractErrorCode(body: unknown): string | null {
  if (body && typeof body === "object" && "code" in body) {
    const code = (body as { code: unknown }).code;
    if (typeof code === "string" && code.length > 0) return code;
  }
  return null;
}

/** The refusal's `reason` member (frontend-02), when it is a non-empty string. */
function extractErrorReason(body: unknown): string | null {
  if (body && typeof body === "object" && "reason" in body) {
    const reason = (body as { reason: unknown }).reason;
    if (typeof reason === "string" && reason.length > 0) return reason;
  }
  return null;
}

/** The refusal's `params` member (frontend-02): an object whose string,
 *  finite-number and string-list values are kept; anything else is dropped,
 *  and an object with nothing left is null. */
function extractErrorParams(body: unknown): ApiErrorParams | null {
  if (!body || typeof body !== "object" || !("params" in body)) return null;
  const raw = (body as { params: unknown }).params;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const params: Record<string, string | number | readonly string[]> = {};
  for (const [name, value] of Object.entries(raw as Record<string, unknown>)) {
    if (name === "__proto__" || name === "constructor" || name === "prototype") continue;
    if (typeof value === "string" || (typeof value === "number" && Number.isFinite(value))) {
      params[name] = value;
    } else if (Array.isArray(value) && value.every((item) => typeof item === "string")) {
      params[name] = [...(value as string[])];
    }
  }
  return Object.keys(params).length > 0 ? params : null;
}

/** One FastAPI validation error entry: `loc` is the JSON path of the
 *  offending value (["body", "field", …] — numeric array indices are
 *  stringified) and `msg` the validator's message. */
export interface ApiValidationIssue {
  loc: string[];
  msg: string;
}

/** Extracts the structured detail array FastAPI attaches to 422s; anything
 *  else (string detail, malformed body) yields an empty list. */
/** Exported for direct 422-shape testing (string details, malformed
 * entries, numeric loc segments). */
export function extractValidationIssues(body: unknown): ApiValidationIssue[] {
  if (!body || typeof body !== "object" || !("detail" in body)) return [];
  const detail = (body as { detail: unknown }).detail;
  if (!Array.isArray(detail)) return [];
  const issues: ApiValidationIssue[] = [];
  for (const entry of detail) {
    if (entry && typeof entry === "object" && "msg" in entry && "loc" in entry) {
      const loc = (entry as { loc: unknown }).loc;
      const msg = (entry as { msg: unknown }).msg;
      // Pydantic emits numeric segments for array indices; the field mapper
      // works in dotted strings, so adopt them as strings here.
      if (
        Array.isArray(loc) &&
        loc.every((part) => typeof part === "string" || typeof part === "number") &&
        typeof msg === "string"
      ) {
        issues.push({ loc: loc.map(String), msg });
      }
    }
  }
  return issues;
}

/** Structured view of a 422's field issues (empty for any other error),
 *  for surfaces that render errors inline per input instead of one banner. */
export function apiValidationErrors(err: unknown): ApiValidationIssue[] {
  return err instanceof ApiError ? err.validationIssues : [];
}

/** Maps FastAPI 422 issues onto react-hook-form fields and returns the
 *  remainder that did NOT match a known field (those still need a banner).
 *
 * `loc` tails skip the synthetic "body" root FastAPI prefixes request-body
 *  paths with; the rest is joined in RHF's dot notation. An issue maps when
 *  the full dotted path — or, failing that, its root segment — is one of
 *  `fields` (the form's registered top-level names). Unknown fields fall
 *  through so contract drift surfaces in the toast instead of silently
 *  vanishing. */
export function applyApiValidationToForm(
  err: unknown,
  setError: (field: string, message: string) => void,
  fields: readonly string[],
): ApiValidationIssue[] {
  const known = new Set(fields);
  const unmapped: ApiValidationIssue[] = [];
  for (const issue of apiValidationErrors(err)) {
    const path = issue.loc[0] === "body" ? issue.loc.slice(1) : issue.loc;
    const dotted = path.join(".");
    const root = path[0] ?? "";
    if (dotted !== "" && known.has(dotted)) {
      setError(dotted, issue.msg);
    } else if (isKnownField(root, known)) {
      setError(root, issue.msg);
    } else {
      unmapped.push(issue);
    }
  }
  return unmapped;
}

function isKnownField(root: string, known: ReadonlySet<string>): boolean {
  return root !== "" && known.has(root);
}

function assertSafeApiPath(path: string): void {
  const validationOrigin = "https://goatfarm.invalid";
  let parsed: URL;
  try {
    parsed = new URL(path, validationOrigin);
  } catch {
    parsed = new URL("/invalid", validationOrigin);
  }
  const rawPathname = path.split(/[?#]/, 1)[0];
  // The OpenAPI document exposes the two unauthenticated service probes at
  // the origin root; every application endpoint remains under /api/. Keep
  // this allowlist exact so the generated probe clients work without
  // weakening the same-origin credential boundary for arbitrary root paths.
  const isAllowedPath =
    (path.startsWith("/api/") && parsed.pathname.startsWith("/api/")) ||
    rawPathname === "/healthz" ||
    rawPathname === "/readyz";
  if (
    !isAllowedPath ||
    parsed.origin !== validationOrigin ||
    parsed.pathname !== rawPathname ||
    path.includes("#") ||
    rawPathname.includes("%")
  ) {
    const error = new Error("API requests must use an approved same-origin backend path.");
    error.name = "UnsafeApiPathError";
    throw error;
  }
}

function assertAuthSession(expectedEpoch: number): void {
  if (authSessionEpoch === expectedEpoch) return;
  const error = new Error(
    "Your authenticated session changed while this request was in progress. The request was not replayed.",
  );
  error.name = "AuthSessionChangedError";
  throw error;
}

/** The epoch asserts guard the RESOLVED path, but a transport-layer rejection
 *  (dropped connection, DNS failure, timeout abort) escapes the await before
 *  the next assert ever runs. A superseded caller then sees a bare TypeError
 *  and cannot tell "my request failed" from "a newer session replaced mine" —
 *  and callers such as AuthProvider.establishSession react to the former by
 *  tearing down the session, which by then belongs to somebody else. Re-check
 *  the epoch on the failure path too: a session change outranks the transport
 *  error, because the request is no longer this caller's to report on. */
async function runScopedToAuthSession<T>(
  operation: () => Promise<T>,
  expectedEpoch: number,
): Promise<T> {
  try {
    return await operation();
  } catch (error) {
    assertAuthSession(expectedEpoch);
    throw error;
  }
}

/** FastAPI error bodies are {detail: string} or {detail: [{loc, msg}, ...]}. */
function extractDetail(body: unknown, fallback: string, status?: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      // 422s are schema-drift/typo territory: lead with a plain-language
      // sentence instead of surfacing pydantic internals ("Input should be
      // 'QUARANTINE'…") verbatim to operators, but keep the specifics for
      // the disclosure-minded.
      const specifics = detail
        .map((e) => {
          if (e && typeof e === "object" && "msg" in e && "loc" in e) {
            const loc = Array.isArray((e as { loc: unknown }).loc)
              ? (e as { loc: unknown[] }).loc.filter((p) => p !== "body").join(".")
              : "";
            return loc ? `${loc}: ${String((e as { msg: unknown }).msg)}` : String((e as { msg: unknown }).msg);
          }
          return String(e);
        })
        .join("; ");
      if (status !== 422) return specifics;
      if (!specifics) return "The server rejected these values. Check the entered data and try again.";
      return `The server rejected these values (${specifics}). Check the entered data and try again.`;
    }
    return String(detail);
  }
  return fallback;
}

/** Mutations carry no caller signal (TanStack Query supplies one to queries
 *  only), so before this bound they could stay pending forever behind a wedged
 *  proxy or captive portal. Any dialog that disables its own dismissal while a
 *  write is pending then became genuinely unclosable. Deliberately far longer
 *  than the refresh budget: a herd-wide health event or dispense legitimately
 *  takes seconds, and abandoning a write that may already have committed is
 *  worse than waiting. */
const REQUEST_TIMEOUT_MS = 60_000;
/** Monte-Carlo + sensitivity + optimization runs and the daily-ops engine
 * legitimately exceed the shared budget; aborting at 60 s stranded heavy runs
 * client-side while the server kept computing (and the run budget stayed
 * charged). Server-bound compute gets a longer leash (M-6). */
const SIMULATION_RUN_TIMEOUT_MS = 300_000;
const SIMULATION_RUN_PATH = /^\/api\/(simulation\/(run|scenarios\/\d+\/run)|ops-sim\/run)$/;
/** A revocation (POST /api/auth/logout) holds the shared cookie lock while it
 * is on the wire, so it gets a shorter leash: a black-holed one must not keep
 * the next worker's PIN sign-in queued behind it for a minute. Like every
 * request lifetime it starts when the request is sent, after the cookie lock
 * is granted, never at the click; a refresh may hold the lock for 20-30 s
 * first (security-12). */
const REVOCATION_REQUEST_TIMEOUT_MS = 15_000;
const REFRESH_COOKIE_POST_ROUTES = new Set([
  "/api/auth/register",
  "/api/auth/login",
  "/api/auth/refresh",
  "/api/auth/logout",
  "/api/auth/change-password",
  // The TOTP challenge exchange mints a fresh refresh family (Set-Cookie) on success,
  // so it belongs under the cross-tab auth-cookie lock like every other cookie-bearing
  // auth response.
  "/api/auth/totp/challenge",
  // Worker PIN sign-in also mints a refresh family via _issue_tokens; omitting it here
  // re-opened the response-order cookie race.
  "/api/auth/worker-login",
]);

function isRefreshCookieMutation(path: string, method?: string): boolean {
  const requestPath = path.split(/[?#]/, 1)[0];
  const route =
    requestPath.length > 1 && requestPath.endsWith("/")
      ? requestPath.slice(0, -1)
      : requestPath;
  const verb = (method ?? "GET").toUpperCase();
  return (
    (verb === "POST" && REFRESH_COOKIE_POST_ROUTES.has(route)) ||
    (verb === "DELETE" && route === "/api/auth/account")
  );
}

function isLogoutRoute(path: string, method?: string): boolean {
  const requestPath = path.split(/[?#]/, 1)[0];
  const route = requestPath.length > 1 && requestPath.endsWith("/") ? requestPath.slice(0, -1) : requestPath;
  return (method ?? "GET").toUpperCase() === "POST" && route === "/api/auth/logout";
}

/** The one table of request lifetimes. rawFetch starts the lifetime only
 * when the request may go: for a cookie route, once the auth-cookie lock is
 * granted. A caller's init.signal is cancellation only: a timeout signal
 * built before a lock wait spends its budget queuing (security-12: a
 * sign-out queued behind a slow refresh was never sent). */
function requestLifetimeMs(path: string, method?: string): number {
  const pathname = path.split(/[?#]/, 1)[0];
  if (SIMULATION_RUN_PATH.test(pathname)) return SIMULATION_RUN_TIMEOUT_MS;
  if (isLogoutRoute(path, method)) return REVOCATION_REQUEST_TIMEOUT_MS;
  return REQUEST_TIMEOUT_MS;
}

/** A request's JSON body, or null when it is not readable JSON text. */
function requestJsonBody(init: RequestInit): Record<string, unknown> | null {
  if (typeof init.body !== "string") return null;
  try {
    const parsed: unknown = JSON.parse(init.body);
    return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/** security-07: did this answered sign-in REPLACE the refresh cookie in the
 * jar? Asked only while a sign-out is still owed, inside the cookie lock, so
 * that sign-out's revocation is superseded before any queued or later
 * cookie-only revocation (this tab's or another tab's) could present the NEW
 * cookie and end the session that has just been opened. Waiting for
 * signIn() left a window between this answer and the form's signIn() call.
 *
 * True only for this API's own JSON answer carrying a fresh access token
 * from a route that sets the cookie along with it. The cookie-free tablet
 * setup (its password step, tablet_setup=true, and its TOTP exchange, whose
 * challenge carries the same claim) and a login answered with a TOTP
 * challenge set none. Anything unexpected is "no": the marker then waits
 * for signIn() as before, and a sign-in that failed after its cookie landed
 * leaves that orphaned cookie owed a revocation, which is the safe side. */
async function replacedRefreshCookie(
  path: string,
  init: RequestInit,
  resp: Response,
): Promise<boolean> {
  try {
    if (!resp.ok || resp.redirected) return false;
    const contentType = (resp.headers.get("content-type") ?? "").toLowerCase();
    if (!contentType.startsWith("application/json")) return false;
    const requestPath = path.split(/[?#]/, 1)[0];
    const route =
      requestPath.length > 1 && requestPath.endsWith("/") ? requestPath.slice(0, -1) : requestPath;
    switch (route) {
      case "/api/auth/worker-login":
      case "/api/auth/register":
      case "/api/auth/change-password":
        break;
      case "/api/auth/login": {
        const request = requestJsonBody(init);
        // Only a plainly cookie-issuing login counts: anything the server
        // might read as tablet_setup leaves the marker owed.
        if (request === null) return false;
        if (request.tablet_setup !== undefined && request.tablet_setup !== false) return false;
        break;
      }
      case "/api/auth/totp/challenge": {
        const claims = unverifiedJwtClaims(requestJsonBody(init)?.mfa_token);
        // The server reads a missing claim as false (a cookie sign-in).
        if (claims === null) return false;
        if (claims.tablet_setup !== undefined && claims.tablet_setup !== false) return false;
        break;
      }
      default:
        return false;
    }
    // Read from a copy, still inside the lock (the request's own timeout
    // bounds it): a token answer is a few hundred bytes, and only the whole
    // answer proves a session was minted rather than a TOTP challenge.
    const body: unknown = await resp.clone().json();
    if (body === null || typeof body !== "object") return false;
    const token = (body as { access_token?: unknown }).access_token;
    return typeof token === "string" && token !== "";
  } catch {
    return false;
  }
}

/** The value a request-timeout abort rejects fetch with. AbortSignal.timeout
 *  produces a DOMException named "TimeoutError"; the manual fallback below
 *  must produce the same shape so the offline queue classifies a timed-out
 *  completion identically on old and new browsers. */
function timeoutAbortReason(): unknown {
  if (typeof DOMException === "function") {
    return new DOMException("The operation timed out.", "TimeoutError");
  }
  const error = new Error("The operation timed out.");
  error.name = "TimeoutError";
  return error;
}

/** Compose the caller's cancellation with the bounded request lifetime.
 *
 * AbortSignal.any (Safari 17.4+ / Chrome 116+ / Firefox 124+) and
 * AbortSignal.timeout used to be hard dependencies — unlike the Web Locks
 * path above, which degrades for pre-Web-Lock browsers — so a pre-17.4
 * Safari threw "AbortSignal.any is not a function" synchronously inside
 * rawFetch for EVERY apiFetch. Worse, that TypeError is exactly what the
 * offline queue classifies as queueable, so each worker completion showed
 * "Saved — will send when online" for a request that never left the device.
 * Mirror the Web-Locks fallback pattern: feature-detect and degrade to a
 * manual AbortController composition that preserves BOTH semantics — the
 * caller's cancellation and the bounded lifetime, timeout reason included
 * for every browser that implements abort(reason) (Safari 15.4+; all
 * browsers with AbortSignal.any have it). On the truly ancient remainder
 * the reason is dropped and a timeout surfaces as a plain AbortError —
 * classified non-queueable, so the failure is a visible toast instead of a
 * false "Saved": fail-visible degradation, never silent misclassification. */
export function composeRequestSignal(
  callerSignal: AbortSignal | null | undefined,
  timeoutMs: number,
): AbortSignal {
  const hasNativeTimeout =
    typeof AbortSignal === "function" && typeof AbortSignal.timeout === "function";
  const hasNativeAny =
    typeof AbortSignal === "function" && typeof AbortSignal.any === "function";
  if (hasNativeTimeout && hasNativeAny) {
    const timeoutSignal = AbortSignal.timeout(timeoutMs);
    return callerSignal ? AbortSignal.any([callerSignal, timeoutSignal]) : timeoutSignal;
  }
  if (hasNativeTimeout && !callerSignal) {
    // Native timeout without a caller signal needs no composition at all.
    return AbortSignal.timeout(timeoutMs);
  }
  const controller = new AbortController();
  // Like the native signal, the timer is never cancelled on settle: it fires
  // once and aborting an already-settled request is a no-op for the promise,
  // while a still-streaming body keeps the same bounded lifetime the native
  // path enforces.
  const timer = setTimeout(() => controller.abort(timeoutAbortReason()), timeoutMs);
  if (callerSignal) {
    if (callerSignal.aborted) {
      clearTimeout(timer);
      controller.abort(callerSignal.reason);
    } else {
      callerSignal.addEventListener(
        "abort",
        () => controller.abort(callerSignal.reason),
        { once: true },
      );
    }
  }
  return controller.signal;
}

async function rawFetch(
  path: string,
  init: RequestInit = {},
  farmScope: string | null = currentFarmId,
  sessionScope: number = authSessionEpoch,
  requiredScope?: RequestScope,
): Promise<Response> {
  const headers = new Headers(init.headers);
  const requestAccessToken = accessToken;
  if (requestAccessToken) headers.set("Authorization", `Bearer ${requestAccessToken}`);
  if (farmScope) headers.set("X-Farm-Id", farmScope);
  if (typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  // Never override a caller's signal: the idempotency registry treats it as
  // cancellation-ownership identity, and TanStack Query already aborts its own
  // queries on unmount and farm switch. A timeout here aborts, which
  // idempotent-request classifies as non-retryable while RETAINING the logical
  // key, so an explicit retry replays the same Idempotency-Key rather than
  // committing twice.
  const cookieMutation = isRefreshCookieMutation(path, init.method);
  const cookieWrite = cookieMutation && !isLogoutRoute(path, init.method);
  const execute = () => {
    assertRequestScope(requiredScope);
    // Start an internally owned request timeout only after a queued cookie
    // mutation acquires its lock. Otherwise most of its budget could expire
    // while another tab is legitimately finishing the preceding response.
    // So a caller of a cookie route must never pre-build a timed signal:
    // its lifetime comes from requestLifetimeMs, here (security-12).
    const requestPathname = path.split(/[?#]/, 1)[0];
    const timeoutMs = requestLifetimeMs(path, init.method);
    // Compose, never replace: a caller signal (TanStack Query unmount/farm switch, the
    // idempotency registry) used to disable the timeout entirely — an unbounded fetch
    // on a dropped connection left the query pending forever. The composed signal
    // aborts when EITHER source fires, so caller cancellation semantics are unchanged
    // and the bounded lifetime still applies.
    const signal = composeRequestSignal(init.signal, timeoutMs);
    const sessionLogout = (init.method ?? "GET").toUpperCase() === "POST" &&
      requestPathname.replace(/\/$/, "") === "/api/auth/logout-session";
    const preparedInit: RequestInit = {
      ...init, headers, credentials: sessionLogout ? "omit" : "include", signal,
    };
    // RequestInit getters can change ownership while options are prepared.
    // Fence the fully materialized request immediately before native fetch.
    assertRequestScope(requiredScope);
    if (authSessionEpoch !== sessionScope) {
      // AuthProvider intentionally starts logout, then clears local state
      // before a queued fetch gets the lock. Permit exactly that one explicit
      // teardown transition. Any installed replacement token,
      // or any additional epoch transition, means this queued request belongs
      // to a superseded session and must never touch the shared cookie jar.
      const intentionalLogoutTeardown =
        cookieMutation && isLogoutRoute(path, preparedInit.method) &&
        // A no-bearer request predating a newly refreshed grant does not own
        // that grant's cookie. An already-empty explicit exit can still retry.
        (requestAccessToken !== null || teardownClearedEmptyToken) &&
        accessToken === null &&
        authSessionEpoch === sessionScope + 1;
      if (!intentionalLogoutTeardown) assertAuthSession(sessionScope);
    }
    return fetch(path, preparedInit);
  };
  if (!cookieMutation) return execute();
  if (cookieWrite) cookieWritesInFlight += 1;
  try {
    return await withAuthCookieLock(
      cookieWrite
        ? async () => {
          // security-07: the sign-out still owed when this request is sent.
          // Its revocation targets the cookie this request may replace.
          const owed = readPendingRevocation();
          try {
            const resp = await execute();
            // A sign-in whose cookie replaced the owed one supersedes the
            // owed revocation here, before the lock is released: a
            // revocation queued behind this request (or fired by 'online'
            // before the form reaches signIn()) must find nothing to revoke
            // rather than the new session's cookie. Compare-and-clear, so a
            // newer sign-out's marker is left to its own attempt.
            if (owed !== null && (await replacedRefreshCookie(path, init, resp))) {
              clearPendingRevocation(owed);
            }
            return resp;
          } finally {
            // Still inside the lock: the response's Set-Cookie (if any)
            // has been applied by the time a queued revocation runs.
            cookieWritesSettled += 1;
          }
        }
        : execute,
      AUTH_COOKIE_MUTATION_LOCK_WAIT_TIMEOUT_MS,
    );
  } catch (error) {
    // Direct auth forms already surface ApiError.detail. Preserve the
    // actionable coordination message instead of misreporting a busy cookie
    // critical section as a generic backend/network failure.
    if (error instanceof AuthCookieCoordinationError) {
      throw new ApiError(429, error.message);
    }
    throw error;
  } finally {
    if (cookieWrite) cookieWritesInFlight -= 1;
  }
}

/** How a sign-out's logout was answered (security-07).
 *
 * "definitive": the server answered (2xx, or a 4xx such as 401/403 that a
 * retry would only repeat); the refresh cookie is revoked and deleted, or
 * is not this browser's to revoke. "transient": the server never answered
 * (network error, timeout, 5xx, 408, 429, or a captive portal's or proxy's
 * page instead of this API's answer); the cookie may still be live, so the
 * pending revocation is kept. "superseded": a newer session replaced this
 * one before the request was sent, so it was not sent. */
export type RevocationOutcome = "definitive" | "transient" | "superseded";

function classifyRevocationAnswer(resp: Response): "definitive" | "transient" {
  // A redirect or a non-JSON page was not answered by this API (a captive
  // portal's login page, a proxy's error page). The backend's own answers
  // are 204 with no body or a JSON error.
  if (resp.redirected) return "transient";
  const contentType = (resp.headers.get("content-type") ?? "").toLowerCase();
  const foreign = contentType !== "" && !contentType.startsWith("application/json");
  if (foreign) return "transient";
  if (resp.ok) return "definitive";
  return isTransientRefreshStatus(resp.status) ? "transient" : "definitive";
}

function isAuthSessionChangedError(error: unknown): boolean {
  return error instanceof Error && error.name === "AuthSessionChangedError";
}

/** signOut's revocation: POST /api/auth/logout with the installed bearer and
 * the cookie, classified. Call it synchronously BEFORE the local teardown:
 * the bearer is captured at call time, exactly as apiFetch did, and the
 * request keeps rawFetch's fence (it is sent after the teardown only as that
 * teardown's own logout, never once a newer session is installed).
 *
 * Its 15 s (REVOCATION_REQUEST_TIMEOUT_MS, chosen by requestLifetimeMs)
 * starts once the cookie lock is granted. Queued behind a slow refresh (this
 * tab's or another's), another tab's sign-in or this tab's password change,
 * it waits within the 62 s lock wait, then is sent with whatever cookie the
 * jar holds at that moment: the rotated one if it landed, the consumed one
 * if not (the server's logout ends the whole session from either), or the
 * cookie a write queued ahead of it left there, whose session it then ends
 * too (security-07: a sign-out signs the whole browser out). It is never
 * skipped because such a write landed. signOut never waits for it. The
 * bearer and the session epoch are still captured synchronously at call
 * time.
 *
 * "cookie-mismatch": the server refused the pair because the cookie in the
 * jar names another session than the bearer (its only 401 here), and
 * revoked nothing. The signed-out device still holds that cookie, so the
 * caller finishes with a cookie-only revocation. */
export async function logoutCurrentSession(): Promise<RevocationOutcome | "cookie-mismatch"> {
  let resp: Response;
  try {
    resp = await rawFetch("/api/auth/logout", { method: "POST" });
  } catch (error) {
    return isAuthSessionChangedError(error) ? "superseded" : "transient";
  }
  const outcome = classifyRevocationAnswer(resp);
  return outcome === "definitive" && resp.status === 401 ? "cookie-mismatch" : outcome;
}

let cookieOnlyRevocation: Promise<RevocationOutcome | "none"> | null = null;

async function performCookieOnlyRevocation(
  settledAtCall: number,
): Promise<RevocationOutcome | "none"> {
  const endAttempt = beginPendingRevocationAttempt();
  try {
    return await withAuthCookieLock(async () => {
      const marker = readPendingRevocation();
      if (marker === null) return "none";
      // A sign-in that finished while this waited for the lock replaced the
      // cookie: revoking now would end that new session.
      if (cookieWritesSettled !== settledAtCall) return "superseded";
      let resp: Response;
      try {
        resp = await fetch("/api/auth/logout", {
          method: "POST",
          // No Authorization and no X-Farm-Id: the cookie alone names the
          // family. An installed cookie-free tablet-setup bearer must never
          // ride along: the server refuses a cookie and bearer of different
          // accounts (401) and would revoke nothing.
          credentials: "include",
          signal: composeRequestSignal(undefined, REVOCATION_REQUEST_TIMEOUT_MS),
        });
      } catch {
        return "transient";
      }
      const outcome = classifyRevocationAnswer(resp);
      if (outcome === "definitive") clearPendingRevocation(marker);
      return outcome;
    }, AUTH_COOKIE_MUTATION_LOCK_WAIT_TIMEOUT_MS);
  } catch {
    // The cookie lock could not be had: try again later.
    return "transient";
  } finally {
    endAttempt();
  }
}

/** Finish a pending sign-out (security-07): a bearer-less, cookie-bearing
 * POST /api/auth/logout under the auth-cookie lock. The server revokes the
 * cookie's whole family, PIN families included, and deletes the cookie. The
 * marker is cleared only on a definitive answer. "none": nothing was
 * pending. "superseded": a sign-in is replacing the cookie, so nothing was
 * sent. Concurrent callers share one flight. */
export function revokeRefreshCookieOnly(): Promise<RevocationOutcome | "none"> {
  if (cookieOnlyRevocation !== null) return cookieOnlyRevocation;
  if (readPendingRevocation() === null) return Promise.resolve("none");
  // A sign-in already on its way holds (or waits for) the cookie lock ahead
  // of this request; its new cookie must not be the one revoked.
  if (cookieWritesInFlight > 0) return Promise.resolve("superseded");
  const flight = performCookieOnlyRevocation(cookieWritesSettled);
  cookieOnlyRevocation = flight;
  const release = () => {
    if (cookieOnlyRevocation === flight) cookieOnlyRevocation = null;
  };
  void flight.then(release, release);
  return flight;
}

/** How long a sign-in form waits for a pending revocation before posting
 * its credentials anyway. */
export const SETTLE_PENDING_REVOCATION_BUDGET_MS = 4_000;

/** Best-effort, bounded: called by every sign-in form before it posts
 * credentials, so the old worker's family is revoked on the server before
 * the new sign-in's cookie replaces it in the jar. Never throws and never
 * blocks the sign-in beyond its budget; "pending" means it gave up waiting
 * (the attempt may still finish in the background, ahead of the sign-in in
 * the cookie lock). */
export async function settlePendingRevocation(
  budgetMs: number = SETTLE_PENDING_REVOCATION_BUDGET_MS,
): Promise<RevocationOutcome | "none" | "pending"> {
  if (readPendingRevocation() === null) return "none";
  if (typeof navigator !== "undefined" && navigator.onLine === false) return "pending";
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      revokeRefreshCookieOnly(),
      new Promise<"pending">((resolve) => {
        timer = setTimeout(() => resolve("pending"), budgetMs);
      }),
    ]);
  } catch {
    return "pending";
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, requiredScope?: RequestScope): Promise<T> {
  assertRequestScope(requiredScope);
  const sessionScope = authSessionEpoch;
  const resp = await apiResponse(path, init, requiredScope);
  assertAuthSession(sessionScope);
  if (resp.status === 204) return undefined as T;
  // Response bodies are asynchronous streams. The actor can change after
  // headers arrive but before JSON parsing finishes, so guard both edges —
  // including the edge where the stream itself fails.
  const data = await runScopedToAuthSession(
    () => resp.json() as Promise<T>,
    sessionScope,
  );
  assertAuthSession(sessionScope);
  return data;
}

/** apiFetch variant for non-JSON success bodies (the planner DPR endpoint
 *  serves text/markdown): identical auth/farm/timeout scaffolding and error
 *  mapping, but the body is read as text. */
export async function apiFetchText(path: string, init: RequestInit = {}): Promise<string> {
  const sessionScope = authSessionEpoch;
  const resp = await apiResponse(path, init);
  assertAuthSession(sessionScope);
  const data = await runScopedToAuthSession(() => resp.text(), sessionScope);
  assertAuthSession(sessionScope);
  return data;
}

/** The only /api/auth/* paths exempt from the 401→refresh retry: a 401 there
 *  IS the answer (bad credentials / no refresh cookie), and retrying
 *  /api/auth/refresh itself would recurse. Every other path — including
 *  /api/auth/farms and /api/auth/me — gets one refresh + retry. */
const NO_REFRESH_PATHS = new Set([
  "/api/auth/login",
  "/api/auth/register",
  "/api/auth/refresh",
  "/api/auth/logout",
  // This bearer revokes its exact family. A rejected old grant must never
  // refresh, alter a replacement session or participate in cookie locking.
  "/api/auth/logout-session",
  // A 401 from the TOTP challenge IS the answer (wrong/expired code), same class as
  // login's bad credentials — triggering the refresh machinery here would rotate a live
  // session token just to re-fail the code entry.
  "/api/auth/totp/challenge",
  // A 401 from worker-login IS the answer ("Invalid PIN."). On a signed-out tablet the
  // refresh attempt can only fail, and its rejection ran the auth-failure path —
  // ejecting the worker to /login — while with a live cookie the retry double-charged
  // the server's PIN lockout budget.
  "/api/auth/worker-login",
]);

/** Shared core: fetch with at most one 401→refresh retry, then map any
 *  remaining error to ApiError. Resolves to the raw (ok) Response. */
async function apiResponseOnce(
  path: string,
  init: RequestInit,
  farmScope: string | null,
  sessionScope: number,
  bufferSuccess: boolean,
  requiredScope?: RequestScope,
): Promise<Response> {
  assertAuthSession(sessionScope);
  let resp = await runScopedToAuthSession(
    () => rawFetch(path, init, farmScope, sessionScope, requiredScope),
    sessionScope,
  );
  assertAuthSession(sessionScope);
  let responseSessionScope = sessionScope;
  const requestPath = path.split("?", 1)[0];
  const authRoute =
    requestPath.length > 1 && requestPath.endsWith("/")
      ? requestPath.slice(0, -1)
      : requestPath;
  if (resp.status === 401 && !NO_REFRESH_PATHS.has(authRoute)) {
    const outcome = await refreshSessionOutcome();
    assertAuthSession(sessionScope);
    if (outcome.kind === "session") {
      resp = await runScopedToAuthSession(
        () => rawFetch(path, init, farmScope, sessionScope, requiredScope),
        sessionScope,
      );
      assertAuthSession(sessionScope);
    } else if (outcome.kind === "rejected") {
      // The server answered: this session is over.
      setAccessToken(null);
      // The request is allowed to report its original 401 after performing
      // its own teardown, but not after a subsequent login has installed a
      // different actor while that error body is still streaming.
      responseSessionScope = authSessionEpoch;
      onAuthFailure?.();
    }
    // "unavailable": we never reached the server, so the still-installed token
    // and the httpOnly refresh cookie stay put and the caller sees the
    // original 401 as a transient error. A later request (or the user's next
    // action) retries once the network is back, instead of the operator being
    // thrown to /login mid-task with the query cache and farm selection gone.
  }
  if (!resp.ok) {
    let body: unknown = null;
    try {
      body = await resp.json();
    } catch {
      /* non-JSON error body */
    }
    // A failed refresh deliberately ended this request's own session, so its
    // post-clear epoch is the valid boundary for the original 401. A newer
    // login during delayed body parsing still supersedes it.
    assertAuthSession(responseSessionScope);
    throw new ApiError(
      resp.status,
      // resp.statusText is always "" over HTTP/2 (and for proxies' synthesized HTML
      // error pages, which also fail the json() parse above) — without this fallback
      // the alert/toast renders an empty string exactly when guidance matters most:
      // infrastructure failures.
      extractDetail(body, resp.statusText || `Request failed (${resp.status}).`, resp.status),
      // Only 422s carry the per-field array the form mapper consumes.
      resp.status === 422 ? extractValidationIssues(body) : [],
      extractErrorCode(body),
      parseRetryAfterSeconds(resp.headers.get("Retry-After")),
      extractErrorReason(body),
      // Parameters mean something only beside the reason they fill in.
      extractErrorReason(body) === null ? null : extractErrorParams(body),
    );
  }
  // Fully consume and validate protected successful JSON bodies before their
  // logical request is marked complete. A connection that drops after headers
  // or a proxy-corrupted JSON body is still ambiguous and must retry with the
  // same key rather than discarding it before apiFetch parses the response.
  if (!bufferSuccess || resp.status === 204) return resp;
  await resp.clone().json();
  return resp;
}

async function apiResponse(path: string, init: RequestInit = {}, requiredScope?: RequestScope): Promise<Response> {
  assertRequestScope(requiredScope);
  assertSafeApiPath(path);
  // A farm switch must not move a 401/network replay into a different tenant.
  // Farm creation is the one actor-scoped protected mutation: it deliberately
  // neither sends nor hashes a stale selected-farm ID, so a lost response can
  // be recovered before the actor has any farm at all (or after switching).
  const farmScope =
    path.split("?", 1)[0] === "/api/auth/farms" ? null : currentFarmId;
  const sessionScope = authSessionEpoch;
  const actorScope = accessTokenActorScope;
  const protectedMutation = isIdempotencyProtectedMutation(path, init.method);
  return runIdempotencyProtectedRequest({
    url: path,
    init,
    farmScope,
    sessionScope,
    actorScope,
    execute: (preparedInit) =>
      apiResponseOnce(path, preparedInit, farmScope, sessionScope, protectedMutation, requiredScope),
    assertRequestScope: () => { assertAuthSession(sessionScope); assertRequestScope(requiredScope); },
    // The registry owns the untouched canonical response. Every concurrent
    // consumer gets an independent body stream.
    cloneResult: (response) => response.clone(),
  });
}

/** apiFetch variant that keeps the real status and headers — the orval
 *  custom instance wraps every generated call in this {data, status,
 *  headers} envelope, and pages branch on the status. */
export async function apiFetchEnvelope<T>(
  path: string,
  init: RequestInit = {},
): Promise<{ data: T; status: number; headers: Headers }> {
  const sessionScope = authSessionEpoch;
  const resp = await apiResponse(path, init);
  assertAuthSession(sessionScope);
  const data =
    resp.status === 204
      ? undefined
      : await runScopedToAuthSession(() => resp.json(), sessionScope);
  assertAuthSession(sessionScope);
  return { data: data as T, status: resp.status, headers: resp.headers };
}
